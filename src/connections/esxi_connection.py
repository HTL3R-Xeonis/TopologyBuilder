from __future__ import annotations

import atexit
import re
import ssl
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, NamedTuple, TypeVar

import pyVmomi
from loguru import logger
from pyVim.connect import Disconnect, SmartConnect
from pyVmomi import vim, vmodl

from .api_handler import APIHandler
from .generic_connection import GenericConnection

if TYPE_CHECKING:
    from src.graph import Graph
    from src.graph.blocks import GenericNode
    from src.graph.blocks.vlan import VirtualLan

from src.settings import Settings, Verbosity
from src.settings.settings import clamp_ova_deploy_parallel

T = TypeVar("T")

# Parallel OVA deploys (see VMOrchestrator.deploy_graph): the long part of deploying a VM is the upload, which is one blocking
# HTTP request to the OVA-deploy service - the service logs in to ESXi with its OWN session, so it does not touch ours. Everything
# else deploy_virtual_machine does (finding the VM, annotating it, powering it on, fixing its NICs) goes through the shared
# pyvmomi session, whose views and property collectors are not safe to use from several threads at once - those short parts
# run under this one lock, the upload runs outside of it.
_PYVMOMI_LOCK = threading.RLock()

# At most Settings.API.OVA_DEPLOY_PARALLEL uploads at the same time per ESXi host, counted over EVERY caller in this process
# (several graphs, the live canvas' add node), not just one deploy_graph call.
_HOST_DEPLOY_SLOTS: dict[tuple[str, int], threading.BoundedSemaphore] = {}
_HOST_DEPLOY_SLOTS_LOCK = threading.Lock()


def _deploy_slots(host: tuple[str, int]) -> threading.BoundedSemaphore:
    with _HOST_DEPLOY_SLOTS_LOCK:
        slots = _HOST_DEPLOY_SLOTS.get(host)
        if slots is None:
            slots = threading.BoundedSemaphore(
                clamp_ova_deploy_parallel(Settings.API.OVA_DEPLOY_PARALLEL)
            )
            _HOST_DEPLOY_SLOTS[host] = slots
        return slots


# A long-lived ESXiConnection's underlying pyvmomi/SOAP session can go
# stale with no warning - observed twice in production against the same
# real root cause: once as CreateContainerView raising vmodl.RuntimeFault
# (see _get_object_by_name's own pre-existing except clause, which only
# ever caught this one), and separately as a raw
# http.client.RemoteDisconnected (a ConnectionError subclass) propagating
# completely unwrapped since nothing caught it at all. ssl.SSLError is
# included defensively for the same dead-socket root cause, since
# connect() negotiates its own SSL context. See
# ESXiConnection._call_with_reconnect's own docstring for how these are
# used - never added to newly, speculatively guard against anything that
# hasn't actually happened here yet.
_TRANSIENT_ESXI_ERRORS: tuple[type[BaseException], ...] = (
    vmodl.RuntimeFault,
    ConnectionError,
    ssl.SSLError,
)


# See ESXiConnection.find_gns3_vm. The backup pattern matches the name
# src.gns3_vm_deploy gives the VM it replaces ('<name>-backup-<timestamp>').
_GNS3_VM_NAME_FRAGMENT = "gns"
_GNS3_VM_GUEST_ID = "ubuntu64Guest"
_BACKUP_VM_NAME_PATTERN = re.compile(r"-backup-\d{14}")


# The annotation TopologyBuilder writes into every VM it imports - what makes a numbered alias "managed" (see get_vm).
_MANAGED_VM_ANNOTATION_PREFIX = "topologybuilder-image:"


def _vm_alias_pattern(name: str) -> re.Pattern[str]:
    """``name`` itself or an auto-renamed duplicate of it (ESXi appends '_1', ' 2' or ' (1)' on a name collision)."""
    return re.compile(rf"^{re.escape(name)}([ _]\(?\d+\)?)?$")


def _vm_table_filter_spec(
    view: vim.view.ContainerView,
) -> vmodl.query.PropertyCollector.FilterSpec:
    """What vm_table asks the PropertyCollector for: name, power state and annotation of every VM in ``view``."""
    query = vmodl.query.PropertyCollector
    return query.FilterSpec(
        objectSet=[
            query.ObjectSpec(
                obj=view,
                skip=True,
                selectSet=[
                    query.TraversalSpec(
                        name="view",
                        path="view",
                        skip=False,
                        type=vim.view.ContainerView,
                    )
                ],
            )
        ],
        propSet=[
            query.PropertySpec(
                type=vim.VirtualMachine,
                pathSet=["name", "runtime.powerState", "config.annotation"],
            )
        ],
    )


class VmRow(NamedTuple):
    """One VM as vm_table reads it: the managed object plus the properties fetched with it."""

    vm: vim.VirtualMachine
    name: str | None
    power_state: str | None
    annotation: str | None


class ESXiConnection(GenericConnection):
    """
    Object which manages the communication between APIs regarding ESXi.
    """

    def __init__(self, ip: str, port: int, username: str, password: str | None):
        """
        :param ip: IP address of the ESXi host.
        :param port: Port number of the ESXi host, where the API requests are expected.
        :param username: ESXi username.
        :param password: ESXi password. Set to ``None`` if no password is set.
        :raises RuntimeError: Is thrown when no ViewManager is available on the ESXi host.
        :raises ValueError: Is thrown when invalid credentials are provided or the IPv4 address is not a public, private or loopback address.
        :raises TimeoutError: Is thrown when timeout occurs.
        :raises ConnectionError: Is thrown when the connection buildup fails.
        :raises TypeError: Is thrown when the parameters are of the wrong types.
        """
        if password is None:
            password = ""
        super().__init__(ip, port, username, password)

        self.content: vim.ServiceInstanceContent = self.connection.RetrieveContent()

        view_manager = self.content.viewManager
        if view_manager is None:
            raise RuntimeError("vSphere ViewManager is not available.")
        self.view_manager = view_manager

    def connect(self) -> vim.ServiceInstance:
        """
        Connect to the ESXi API.
        :return: Returns the client
        :raises ValueError: Is thrown when invalid credentials are provided.
        :raises TimeoutError: Is thrown when timeout occurs.
        :raises ConnectionError: Is thrown when the connection buildup fails.
        """
        try:
            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE

            instance = SmartConnect(
                httpConnectionTimeout=Settings.ESXI.HTTP_TIMEOUT_SECONDS,
                host=self.ip,
                user=self.username,
                pwd=self.password,
                port=self.port,
                sslContext=ssl_context,
            )

            atexit.register(Disconnect, instance)
        except vim.fault.InvalidLogin as exc:
            logger.error(
                msg
                := "Invalid ESXi credentials. If more than 5 invalid attempts were made, the user enters in a lockout-state."
            )
            raise ValueError(msg) from exc
        except TimeoutError as err:
            logger.error(msg := "Connection timed out. Try again later.")
            raise TimeoutError(msg) from err
        except Exception as exc:
            logger.error(msg := f"Could not connect to ESXi host: {self.ip}.")
            raise ConnectionError(msg) from exc
        return instance

    def _reconnect(self) -> None:
        """
        Re-establishes the ESXi session and refreshes the ``content``/
        ``view_manager`` handles derived from it. Only ever called by
        _call_with_reconnect, after a first attempt already failed with a
        transient connection-level error - vSphere gives no way to check
        staleness ahead of time, so this is never called proactively.
        :raises ValueError/TimeoutError/ConnectionError: propagated from connect() if the reconnect attempt itself fails.
        :raises RuntimeError: Is thrown when no ViewManager is available after reconnecting.
        """
        logger.warning(f"ESXi session to {self.ip} looks stale - reconnecting.")
        self._connection = self.connect()
        self.content = self.connection.RetrieveContent()
        view_manager = self.content.viewManager
        if view_manager is None:
            raise RuntimeError("vSphere ViewManager is not available.")
        self.view_manager = view_manager

    def _call_with_reconnect(self, fn: Callable[[], T]) -> T:
        """
        Calls ``fn()``, reconnecting and retrying exactly once if the
        first attempt fails with a transient connection-level error (see
        _TRANSIENT_ESXI_ERRORS's own comment for the real incidents this
        fixes). A second failure after the retry is left to propagate
        normally - it's a real error, not staleness.

        Deliberately only used for read-only vSphere calls
        (CreateContainerView lookups) - a write/task-launching call
        (power on/off, delete, reconfigure, ...) isn't safe to blindly
        retry after a transport error, since the original request may
        have already landed server-side before the response was lost;
        those are left uncovered on purpose, not missed.
        :raises: whatever fn() raises, if it still fails after one reconnect+retry.
        """
        try:
            return fn()
        except _TRANSIENT_ESXI_ERRORS:
            self._reconnect()
            return fn()

    def _get_object_by_name(
        self, vim_type: type[T], name: str | None = None
    ) -> T | None:
        """
        Finds the object on the ServiceInstance by type and name.
        :param vim_type: Specifies the type of the object to look for. Should be a type of the pyVmomi library.
        :param name: Name of the object to look for. If this is set to None, the first object will be returned.
        :return: Returns the pyVmomi object or None.
        :raises RuntimeError: Is thrown when no ContainerView can be created (even after a reconnect attempt).
        """
        try:
            view = self._call_with_reconnect(
                lambda: self.view_manager.CreateContainerView(
                    self.content.rootFolder, [vim_type], True
                )
            )
        except vmodl.RuntimeFault as fault:
            logger.error(msg := "Failed to create container view.")
            raise RuntimeError(msg) from fault

        try:
            for obj in view.view:
                if name is None:
                    return obj
                if obj.name == name:
                    return obj
            return None
        finally:
            view.Destroy()

    def get_host_system(self) -> vim.HostSystem:
        """
        Returns the ESXi host system. Assumes a standalone host connection
        (one datacenter, one compute resource, one host), which is what
        SmartConnect gives us when connecting directly to an ESXi host
        rather than through vCenter.
        :return: the ESXi HostSystem
        """
        return self._get_object_by_name(vim.HostSystem)

    def find_datastore(self, name: str) -> vim.Datastore:
        """
        Finds a datastore by name.
        :param name: name of the datastore
        :return: the matching Datastore
        :raises ValueError: Is thrown when no datastore with the given name is found.
        """
        datastore = self._get_object_by_name(vim.Datastore, name)
        if datastore is None:
            logger.error(msg := f"Datastore '{name}' not found")
            raise ValueError(msg)
        return datastore

    def get_all_datastores(self) -> list[vim.Datastore]:
        """
        Returns every datastore registered on the host.
        :return: list of all datastores
        """
        view = self._call_with_reconnect(
            lambda: self.view_manager.CreateContainerView(
                self.content.rootFolder, [vim.Datastore], True
            )
        )
        try:
            return list(view.view)
        finally:
            view.Destroy()

    def find_biggest_datastore(self) -> vim.Datastore:
        """
        Finds the datastore with the most free space - used to auto-pick
        a datastore when ``Settings.ESXI.DATASTORE`` is left unset.
        :return: the datastore with the largest summary.freeSpace
        :raises ValueError: Is thrown when no datastore exists on the host.
        """
        datastores = self.get_all_datastores()
        if not datastores:
            logger.error(msg := f"No datastore found on host: {self.ip}")
            raise ValueError(msg)
        return max(datastores, key=lambda datastore: datastore.summary.freeSpace)

    def find_network(self, name: str) -> vim.Network:
        """
        Finds a network (port group) by name.
        :param name: name of the port group
        :return: the matching Network
        :raises ValueError: Is thrown when no network/port group with the given name is found.
        """
        network = self._get_object_by_name(vim.Network, name)
        if network is None:
            logger.error(msg := f"Network/port group '{name}' not found")
            raise ValueError(msg)
        return network

    def vm_table(self) -> list[VmRow]:
        """
        Name, power state and annotation of every VM on the host, read in ONE PropertyCollector round trip (plus the
        container view's create/destroy). Reading ``vm.name`` per VM over a container view costs one round trip per VM
        - get_vm did that twice (exact name, then aliases): ~108 ms per lookup with six VMs on .204, and Igdrasyl's
        /nodes did it once per ESXi node (~0.5 s; finding F56, measured 2026-12-02). This read took ~45 ms there.
        A VM whose config cannot be read (orphaned, inaccessible) comes back with ``annotation`` None.
        :raises RuntimeError: Is thrown when no ContainerView can be created (even after a reconnect attempt).
        """

        try:
            return self._call_with_reconnect(self._read_vm_table)
        except vmodl.RuntimeFault as fault:
            logger.error(msg := "Failed to read the VM list.")
            raise RuntimeError(msg) from fault

    def _read_vm_table(self) -> list[VmRow]:
        """One vm_table read (no retry - vm_table wraps it in _call_with_reconnect)."""
        view = self.view_manager.CreateContainerView(
            self.content.rootFolder, [vim.VirtualMachine], True
        )
        try:
            collector = self.content.propertyCollector
            rows: list[VmRow] = []
            result = collector.RetrievePropertiesEx(
                [_vm_table_filter_spec(view)],
                vmodl.query.PropertyCollector.RetrieveOptions(),
            )
            while result is not None:
                for content in result.objects or []:
                    props = {prop.name: prop.val for prop in content.propSet or []}
                    power = props.get("runtime.powerState")
                    rows.append(
                        VmRow(
                            vm=content.obj,
                            name=props.get("name"),
                            power_state=str(power) if power is not None else None,
                            annotation=props.get("config.annotation"),
                        )
                    )
                token = getattr(result, "token", None)
                result = (
                    collector.ContinueRetrievePropertiesEx(token) if token else None
                )
            return rows
        finally:
            view.Destroy()

    @staticmethod
    def resolve_vm_row(vm_name: str, table: list[VmRow]) -> VmRow | None:
        """
        The rule of get_vm, on an already read vm_table: the VM with exactly this name; otherwise the one managed,
        numbered alias ESXi made of it on an import collision ('PC4 (1)', 'PC4_1', 'PC4 2'), managed meaning its
        annotation starts with 'topologybuilder-image:'. A foreign or unreadable alias is never taken.
        :raises RuntimeError: Is thrown when more than one managed alias matches (no safe choice).
        """
        for row in table:
            if row.name == vm_name:
                return row
        pattern = _vm_alias_pattern(vm_name)
        matches = [
            row
            for row in table
            if row.name is not None
            and pattern.match(row.name)
            and (row.annotation or "").startswith(_MANAGED_VM_ANNOTATION_PREFIX)
        ]
        if len(matches) > 1:
            names = sorted(row.name for row in matches)
            raise RuntimeError(
                f"Multiple managed ESXi VMs match {vm_name!r}: {names}. "
                "Cannot safely choose a VM; resolve the duplicate names first."
            )
        return matches[0] if matches else None

    def get_vm(self, vm_name: str) -> vim.ManagedEntity | None:
        """
        Searches for an exact name, then a unique managed, numbered alias (see resolve_vm_row).
        :param vm_name: Name of VM to look for.
        :return: Returns Virtual Machine if found, else None.
        """
        row = self.resolve_vm_row(vm_name, self.vm_table())
        return row.vm if row is not None else None

    def get_vms(self, vm_names: list[str]) -> dict[str, VmRow | None]:
        """
        get_vm for several names from ONE vm_table read - with each VM's power state already in the answer, so a
        status list needs no further round trip per VM.
        :raises RuntimeError: as resolve_vm_row, for the first ambiguous name.
        """
        table = self.vm_table()
        return {name: self.resolve_vm_row(name, table) for name in vm_names}

    def get_all_vms(self) -> list[vim.VirtualMachine]:
        """
        Returns every VM registered on the host.
        :return: list of all VMs
        """
        view = self._call_with_reconnect(
            lambda: self.view_manager.CreateContainerView(
                self.content.rootFolder, [vim.VirtualMachine], True
            )
        )
        try:
            return list(view.view)
        finally:
            view.Destroy()

    def find_gns3_vm(self) -> vim.VirtualMachine | None:
        """
        Searches for the GNS3 VM: a VM whose name contains 'gns'
        (case-insensitive - the real one is called e.g. 'GNS-VM-1') AND
        whose guest OS is Ubuntu Linux (64-bit), excluding the powered-off
        backups a GNS3 VM redeploy leaves behind ('<name>-backup-<14-digit
        timestamp>'). Used to auto-detect the GNS3 VM without relying on
        ``Settings.ESXI.GNS3_VM_NAME`` being exactly right, since a stale
        or misconfigured name there must never cause the real GNS3 VM to
        be auto-deleted as an 'unused' leftover by delete_unused_vms.
        Same rule as the template collector in Docker-Server-Files.
        :return: the matching VM if exactly one was found, else None
        :raises ValueError: Is thrown when more than one VM matches, since it's then not safe to guess which one is the real GNS3 VM.
        """
        matches = [vm for vm in self.get_all_vms() if self._is_gns3_vm_candidate(vm)]
        if len(matches) > 1:
            names = [vm.name for vm in matches]
            logger.error(
                msg := f"Multiple VMs look like a GNS3 VM: {names}. Cannot "
                f"safely auto-detect which one to protect from deletion."
            )
            raise ValueError(msg)
        return matches[0] if matches else None

    @staticmethod
    def _is_gns3_vm_candidate(vm: vim.VirtualMachine) -> bool:
        """
        True if the VM's name contains 'gns' (case-insensitive), it isn't a
        timestamped redeploy backup, and ESXi reports its guest OS as
        Ubuntu Linux (64-bit). ``vm.config`` is None for a VM whose config
        can't be read (e.g. an orphaned one), which never matches.
        """
        if _GNS3_VM_NAME_FRAGMENT not in vm.name.lower():
            return False
        if _BACKUP_VM_NAME_PATTERN.search(vm.name):
            return False
        config = vm.config
        return config is not None and config.guestId == _GNS3_VM_GUEST_ID

    def set_vm_annotation(self, vm: vim.VirtualMachine, annotation: str) -> None:
        """
        Sets the VM's annotation/notes field. Used to tag every VM this
        tool imports with 'topologybuilder-image:<image>', so
        delete_unused_vms can later tell which VMs it's safe to clean up
        automatically versus VMs it never created.
        :param vm: the VM to tag
        :param annotation: the annotation text to set
        :return:
        """
        self._wait_for_task(
            vm.ReconfigVM_Task(spec=vim.vm.ConfigSpec(annotation=annotation))
        )

    def find_vms_matching(self, name: str) -> list[vim.ManagedEntity]:
        """
        Finds every VM whose name exactly matches ``name``, or looks like an
        auto-renamed duplicate of it (ESXi appends e.g. '_1' or ' (1)' when
        an import collides with an existing VM's name). Used to clean up
        VMs left over from an earlier deploy of a topology node before
        redeploying or destroying it, so redeploys don't accumulate
        duplicates.
        :param name: the node name to match against
        :return: list of matching VMs
        """
        pattern = _vm_alias_pattern(name)
        view = self._call_with_reconnect(
            lambda: self.view_manager.CreateContainerView(
                self.content.rootFolder, [vim.VirtualMachine], True
            )
        )
        try:
            return [vm for vm in view.view if pattern.match(vm.name)]
        finally:
            view.Destroy()

    def get_vm_ip_address(self, vm_name: str) -> str | None:
        """
        Returns the first IPv4 Address it finds on the VM with given name.
        Ignores loopback, link locals and multicast addresses.
        :param vm_name: Name of VM to look on.
        :return: Returns a IPv4 address if a valid one was found, else None
        """
        vm = self.get_vm(vm_name)
        for nic in [] if vm is None else vm.guest.net:
            for address in nic.ipAddress or []:
                if self.is_valid_ipv4_address(address):
                    return address
        return None

    def is_vm_powered_on(self, vm: vim.VirtualMachine) -> bool:
        """
        Checks whether the given VM is currently powered on.
        :param vm: the VM to check
        :return: True if powered on
        """
        return vm.runtime.powerState == vim.VirtualMachine.PowerState.poweredOn

    def get_vm_network_names(self, vm: vim.VirtualMachine) -> list[str]:
        """
        Returns the ESXi port group name each of the VM's Ethernet network
        adapters is currently connected to, in device order. Used to
        verify a NIC is actually wired to an expected port group before
        trusting traffic sent to it - ESXi gives no error or warning for a
        NIC left connected to the wrong port group, it just silently
        doesn't carry the traffic anyone expects it to.
        :param vm: the VM to inspect
        :return: list of port group names, one per Ethernet adapter
        """
        names = []
        for device in vm.config.hardware.device:
            if isinstance(device, vim.vm.device.VirtualEthernetCard):
                names.append(getattr(device.backing, "deviceName", None))
        return names

    def find_vm_nic_mac_by_port_group(
        self, vm: vim.VirtualMachine, port_group_name: str
    ) -> str | None:
        """
        Finds the MAC address of the VM's Ethernet adapter connected to
        the given port group. Used to correlate an ESXi-side port group
        with a guest-OS network interface by MAC, since the guest-OS
        interface name isn't guaranteed to match any particular
        convention (see VMOrchestrator._resolve_gns3_parent_interface).
        :param vm: the VM to inspect
        :param port_group_name: name of the port group to look for
        :return: the matching adapter's MAC address, or None if no adapter is connected to that port group
        """
        for device in vm.config.hardware.device:
            if (
                isinstance(device, vim.vm.device.VirtualEthernetCard)
                and getattr(device.backing, "deviceName", None) == port_group_name
            ):
                return device.macAddress
        return None

    def find_virtual_switch(self) -> vim.host.VirtualSwitch | None:
        """
        Looks for a virtual Switch with the name, specified in ``Settings.Esxi.VIRTUAL_SWITCH``, on the ESXi Host.
        :return: the virtual Switch if found, else None.
        """
        host = self._get_object_by_name(vim.HostSystem)
        config = getattr(host, "config", vim.host.ConfigInfo)
        vswitches = getattr(config.network, "vswitch", [])

        for vswitch in vswitches:
            if vswitch.name == Settings.ESXI.VIRTUAL_SWITCH:
                return vswitch
        return None

    def _get_virtual_switch(self) -> vim.host.VirtualSwitch:
        """
        Looks for a virtual Switch with the name, specified in ``Settings.Esxi.VIRTUAL_SWITCH``, on the ESXi Host.
        :return: Returns the virtual Switch if found.
        :raises ValueError: Is thrown when no fitting virtual Switch was found.
        """
        vswitch = self.find_virtual_switch()
        if vswitch is None:
            logger.error(
                msg
                := f"virtual switch {Settings.ESXI.VIRTUAL_SWITCH} not found on host: {self.ip}"
            )
            raise ValueError(msg)
        return vswitch

    def ensure_virtual_switch_exists(self) -> None:
        """
        Creates ``Settings.ESXI.VIRTUAL_SWITCH`` if it doesn't already
        exist, as a plain internal-only vSwitch (no physical uplink NIC
        attached) - isolated topology traffic never needs to leave the
        host, and guessing which physical NIC to bind as an uplink would
        be unsafe on infra this tool doesn't otherwise know about. A
        no-op if the vSwitch already exists.
        :return:
        :raises RuntimeError: Is thrown when no host-system or network-system was found on the ESXi host, or when creation fails.
        """
        if Settings.ONLY_ON_GNS3:
            return
        if self.find_virtual_switch() is not None:
            return
        # ----------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL,
                f"Would create vSwitch {Settings.ESXI.VIRTUAL_SWITCH}",
            )
            return
        Verbosity.volumatic_print(
            Verbosity.NORMAL, f"Creates vSwitch {Settings.ESXI.VIRTUAL_SWITCH}"
        )
        # ----------------------------------------------------------------------------------------------------------

        host_system = self._get_object_by_name(vim.HostSystem)
        if host_system is None:
            logger.error(msg := "No host system found on ESXi.")
            raise RuntimeError(msg)
        network_system = host_system.configManager.networkSystem
        if network_system is None:
            logger.error(msg := "No network system found on ESXi.")
            raise RuntimeError(msg)

        spec = vim.host.VirtualSwitch.Specification()
        spec.numPorts = 128
        try:
            network_system.AddVirtualSwitch(
                vswitchName=Settings.ESXI.VIRTUAL_SWITCH, spec=spec
            )
        except Exception as exc:
            logger.error(
                msg
                := f"Something went wrong while creating vSwitch {Settings.ESXI.VIRTUAL_SWITCH}."
            )
            raise RuntimeError(msg) from exc
        logger.info(f"Created vSwitch '{Settings.ESXI.VIRTUAL_SWITCH}'")

    def _add_port_group(self, vlan: VirtualLan, fix_vlan: bool = False) -> None:
        """
        Ensures a port group for the given ``vlan`` exists on the virtual
        switch, creating it if it's missing.
        :param vlan: VLAN Object of the ``graph.blocks.Interface`` to create the port group
        :param fix_vlan: re-tag an existing port group that has another VLAN id instead of raising (see ``_ensure_port_group``)
        :return:
        :raises RuntimeError: Is thrown when no host-system or network-system was found on the ESXi host.
        """
        self._ensure_port_group(vlan.name, vlan.id, fix_vlan=fix_vlan)

    def _ensure_port_group(
        self,
        name: str,
        vlan_id: int,
        fix_vlan: bool = False,
        strict: bool = True,
    ) -> None:
        """
        Ensures a port group with the given ``name``/``vlan_id`` exists on
        the virtual switch, creating it if it's missing. AddPortGroup itself has no
        "create if missing" mode, so the existing-names check happens here
        instead, which is what lets a redeployed/incremental topology
        reuse port groups from an earlier deploy instead of erroring out.
        An existing port group is reused only if it carries the expected VLAN id: with another id the link
        would silently be on the wrong VLAN (or share a VLAN with a different link), so that is an error,
        unless ``fix_vlan`` re-tags the port group with the expected id.
        The policies are inherited from the virtual Switch on ESXi.
        :param name: name of the port group
        :param vlan_id: VLAN ID to tag the port group with
        :param fix_vlan: re-tag an existing port group that has another VLAN id instead of raising
        :param strict: False only logs a warning for a VLAN id mismatch (used for the trunk port group, whose
            id never depended on the topology)
        :return:
        :raises RuntimeError: Is thrown when no host-system or network-system was found on the ESXi host,
            or when an existing port group has another VLAN id than expected (and ``fix_vlan`` is not set).
        """
        if Settings.ONLY_ON_GNS3:
            return
        # ----------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(Verbosity.NORMAL, f"Would add portgroup {name}")
            return
        # ----------------------------------------------------------------------------------------------------------

        host_system = self._get_object_by_name(vim.HostSystem)
        if host_system is None:
            logger.error(msg := "No host system found on ESXi.")
            raise RuntimeError(msg)
        network_system = host_system.configManager.networkSystem
        if network_system is None:
            logger.error(msg := "No network system found on ESXi.")
            raise RuntimeError(msg)

        existing = {
            portgroup.spec.name: portgroup.spec.vlanId
            for portgroup in network_system.networkInfo.portgroup
        }
        if name in existing:
            actual = existing[name]
            if actual == vlan_id:
                return
            if fix_vlan:
                self.set_port_group_vlan_id(name, vlan_id)
                return
            message = (
                f"Port group '{name}' already exists with VLAN id {actual}, but the topology expects VLAN id {vlan_id}. "
                "Reusing it would put the link on the wrong VLAN. Run 'verify --fix' to re-tag it, or do a full deploy."
            )
            if not strict:
                logger.warning(message)
                return
            logger.error(message)
            raise RuntimeError(message)

        Verbosity.volumatic_print(Verbosity.NORMAL, f"Adds portgroup {name}")
        spec = vim.host.PortGroup.Specification()
        spec.name = name
        spec.vswitchName = Settings.ESXI.VIRTUAL_SWITCH
        spec.vlanId = vlan_id
        spec.policy = vim.host.NetworkPolicy()

        try:
            network_system.AddPortGroup(spec)
        except Exception as exc:
            logger.error(msg := f"Something went wrong while adding port group {name}.")
            raise RuntimeError(msg) from exc

    def set_port_group_vlan_id(self, name: str, vlan_id: int) -> None:
        """
        Re-tags an existing port group with another VLAN id, keeping the rest of its spec (policy, vSwitch).
        VMs attached to it stay attached, their traffic is tagged with the new id from now on.
        :param name: name of the existing port group
        :param vlan_id: new VLAN id
        :return:
        :raises RuntimeError: Is thrown when the port group does not exist, when no host-system or network-system
            was found on the ESXi host or when the update fails.
        """
        if Settings.ONLY_ON_GNS3:
            return
        # ----------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Would set VLAN id {vlan_id} on portgroup {name}"
            )
            return
        Verbosity.volumatic_print(
            Verbosity.NORMAL, f"Sets VLAN id {vlan_id} on portgroup {name}"
        )
        # ----------------------------------------------------------------------------------------------------------

        host_system = self._get_object_by_name(vim.HostSystem)
        if host_system is None:
            logger.error(msg := "No host system found on ESXi.")
            raise RuntimeError(msg)
        network_system = host_system.configManager.networkSystem
        if network_system is None:
            logger.error(msg := "No network system found on ESXi.")
            raise RuntimeError(msg)

        port_group = next(
            (pg for pg in network_system.networkInfo.portgroup if pg.spec.name == name),
            None,
        )
        if port_group is None:
            logger.error(msg := f"Port group {name} not found on ESXi.")
            raise RuntimeError(msg)

        spec = port_group.spec
        spec.vlanId = vlan_id
        try:
            network_system.UpdatePortGroup(pgName=name, portgrp=spec)
        except Exception as exc:
            logger.error(
                msg
                := f"Something went wrong while setting VLAN id {vlan_id} on port group {name}."
            )
            raise RuntimeError(msg) from exc

    def ensure_trunk_port_group_exists(self) -> None:
        """
        Ensures ``Settings.ESXI.TRUNK_PORT_GROUP`` exists (VLAN 4095 -
        pass-all-tags/VGT mode, the standard convention for a trunk port
        group carrying every VLAN through to the GNS3 VM), creating it if
        missing, then ensures it accepts promiscuous mode/MAC changes/
        forged transmits either way.
        :return:
        :raises RuntimeError: Is thrown when no host-system or network-system was found on the ESXi host, or when creation fails.
        """
        self._ensure_port_group(Settings.ESXI.TRUNK_PORT_GROUP, 4095, strict=False)
        self.ensure_bridging_security_policy(Settings.ESXI.TRUNK_PORT_GROUP)

    @staticmethod
    def vm_port_group_names(vm: vim.VirtualMachine) -> list[str]:
        """
        The names of the port groups the VM's Ethernet adapters are connected to, in adapter order.
        :param vm: the VM to inspect
        :return: port group names (adapters without a named backing are skipped)
        """
        names: list[str] = []
        for device in vm.config.hardware.device:
            if isinstance(device, vim.vm.device.VirtualEthernetCard):
                name = getattr(device.backing, "deviceName", None)
                if name:
                    names.append(name)
        return names

    def find_unused_port_groups(
        self, keep_names: set[str] | None = None
    ) -> list[dict[str, str | int]]:
        """
        Port groups on the tool's virtual switch that nothing uses any more: no VM has a network adapter on them (a
        powered-off or parked VM counts, its adapter still names the group), no port of the host is connected to them,
        they are not the trunk port group and not in ``keep_names``. What ``TopologyBackend.remove_node`` did not clean
        up before it deleted a node's port groups itself stays behind this way, and so do the groups of a deployment
        that was torn down by hand. Read-only.
        :param keep_names: port group names that must not be reported (the ones the topology file describes)
        :return: list of {"name", "vlan_id"} dicts, sorted by name
        :raises ValueError: Is thrown when no virtual Switch was found.
        """
        if Settings.ONLY_ON_GNS3:
            return []
        keep = set(keep_names or ()) | {Settings.ESXI.TRUNK_PORT_GROUP}
        used: set[str] = set()
        for vm in self.get_all_vms():
            config = getattr(vm, "config", None)
            if config is None:  # a VM that is being created or deleted has no config
                continue
            for device in config.hardware.device:
                if isinstance(device, vim.vm.device.VirtualEthernetCard):
                    name = getattr(device.backing, "deviceName", None)
                    if name:
                        used.add(name)
        found: list[dict[str, str | int]] = []
        for port_group in self._get_port_groups():
            name = port_group.spec.name
            if name in keep or name in used or getattr(port_group, "port", None):
                continue
            found.append({"name": name, "vlan_id": port_group.spec.vlanId})
        return sorted(found, key=lambda item: str(item["name"]))

    def _get_port_groups(self) -> list[pyVmomi.vim.host.PortGroup]:
        """
        Returns a list of all port groups connected to the virtual switch.
        :return: A list of port groups or empty list.
        :raises ValueError: Is thrown when no virtual Switch was found.
        """
        virtual_switch = self._get_virtual_switch()
        host = self._get_object_by_name(vim.HostSystem)

        return [
            port_group
            for port_group in host.config.network.portgroup
            if port_group.key in virtual_switch.portgroup
        ]

    def list_port_groups(self) -> list[dict[str, str | int]]:
        """
        Lists the port groups configured on the ESXi host's vSwitch.
        :return: list of {"name", "vlan_id", "vswitch"} dicts
        :raises ValueError: Is thrown when no virtual Switch was found.
        """
        return [
            {
                "name": port_group.spec.name,
                "vlan_id": port_group.spec.vlanId,
                "vswitch": Settings.ESXI.VIRTUAL_SWITCH,
            }
            for port_group in self._get_port_groups()
        ]

    def _remove_port_group(self, port_group_name: str) -> None:
        """
        Removes the port group, on the virtual switch.
        :param port_group_name: Name of the port group.
        :return:
        :raises RuntimeError: Is thrown when the portgroup does not exist, is currently in use or some other Exception occurs.
        """
        if Settings.ONLY_ON_GNS3:
            return
        # ----------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Would remove portgroup {port_group_name}"
            )
            return
        Verbosity.volumatic_print(
            Verbosity.NORMAL, f"Removes portgroup {port_group_name}"
        )
        # ----------------------------------------------------------------------------------------------------------

        host = self._get_object_by_name(vim.HostSystem)
        network = host.configManager.networkSystem
        try:
            network.RemovePortGroup(pgName=port_group_name)
        except vim.fault.NotFound as fault:
            logger.error(
                msg := f"Port group {port_group_name} not found on host: {self.ip}"
            )
            raise RuntimeError(msg) from fault
        except vim.fault.ResourceInUse as fault:
            logger.error(msg := f"Port group is currently in use on host: {self.ip}")
            raise RuntimeError(msg) from fault
        except Exception as exc:
            logger.error(
                msg
                := f"Something went wrong while removing port group {port_group_name} on host: {self.ip}"
            )
            raise RuntimeError(msg) from exc

    def _remove_port_groups(self) -> None:
        """
        Deletes all port groups from the virtual switch, except for those
        specified in ``Settings.ESXI.IGNORE_PORT_GROUPS``,
        ``Settings.ESXI.TRUNK_PORT_GROUP``, and
        ``Settings.ESXI.RESERVED_PORT_GROUPS`` - the trunk port group and
        ESXi's own built-in port groups are always protected regardless of
        IGNORE_PORT_GROUPS' contents, since deleting the former would break
        the GNS3 VM's own network bridge, and deleting the latter can sever
        the host's own management access.
        :return:
        :raises ValueError: Is thrown when no virtual Switch was found.
        :raises RuntimeError: Is thrown when there are issues with removing the port group, like it does not exist, or it is currently in use.
        """
        port_groups = self._get_port_groups()
        protected = (
            Settings.ESXI.IGNORE_PORT_GROUPS
            | {Settings.ESXI.TRUNK_PORT_GROUP}
            | Settings.ESXI.RESERVED_PORT_GROUPS
        )
        for pg in port_groups:
            if pg.spec.name in protected:
                continue
            self._remove_port_group(pg.spec.name)

    def reset_virtual_switch(self) -> None:
        """
        Removes every port group on the configured vSwitch except the
        trunk port group, ESXi's own built-in port groups, and anything
        listed in ``Settings.ESXI.IGNORE_PORT_GROUPS`` (see
        ``_remove_port_groups``) - a clean slate for a non-incremental
        deploy to recreate the topology's port groups on, without
        touching the GNS3 VM's own bridge or the host's management NIC.
        :return:
        :raises ValueError: Is thrown when no virtual Switch was found.
        :raises RuntimeError: Is thrown when there are issues with removing the port group, like it does not exist, or it is currently in use.
        """
        self._remove_port_groups()

    def initialize_virtual_switch(self, graph: Graph) -> None:
        """
        Creates the needed port groups on the virtual switch, then ensures
        the trunk port group (``Settings.ESXI.TRUNK_PORT_GROUP``) exists
        (creating it if missing) and accepts promiscuous mode/MAC changes/
        forged transmits - required for GNS3's Cloud nodes to bridge in
        topology devices' own MACs through it. ESXi's default security
        policy silently drops that traffic otherwise, with no error on
        either side. Deduped by VLAN ID so a direct ESXi-to-ESXi link's two
        interfaces - which share the exact same VirtualLan object, see
        Graph._assign_vlans - only get one ``_add_port_group`` call
        instead of two (harmless in a real deploy since that call is
        idempotent, but a dry run would otherwise print the same "would
        add" line twice for what is really one port group).
        :param graph: Port groups are based of the VLANs on each ``Interface`` of each ``Node`` in given ``graph``.
        :return:
        :raises RuntimeError: Is thrown when a portgroup already exists  on the ESXi host.
        May also be thrown when no host-system or network-system was found on the ESXi host.
        """
        seen_vlan_ids: set[int] = set()
        for node in graph.nodes.values():
            for interface in node.interfaces.values():
                vlan = interface.vlan
                if vlan is None or vlan.id in seen_vlan_ids:
                    continue
                seen_vlan_ids.add(vlan.id)
                self._add_port_group(vlan)

        self.ensure_trunk_port_group_exists()

    def find_port_group(self, port_group_name: str) -> vim.host.PortGroup | None:
        """
        Finds a port group by name on the ESXi host, read-only. Unlike
        ``_get_port_groups``, doesn't require the configured vSwitch to
        exist - used by read-only checks (e.g. ``doctor``) that need to
        report "missing" rather than raise.
        :param port_group_name: name of the port group to look for
        :return: the matching port group, or None if not found (including
            if no host/network system is available at all)
        """
        host_system = self._get_object_by_name(vim.HostSystem)
        if host_system is None:
            return None
        network_system = host_system.configManager.networkSystem
        if network_system is None:
            return None
        return next(
            (
                pg
                for pg in network_system.networkInfo.portgroup
                if pg.spec.name == port_group_name
            ),
            None,
        )

    @staticmethod
    def bridging_security_policy_ok(port_group: vim.host.PortGroup) -> bool:
        """
        Read-only check for whether a port group already accepts
        promiscuous mode, MAC address changes, and forged transmits.
        :param port_group: the port group to check
        :return: True if all three are already accepted
        """
        security = getattr(getattr(port_group.spec, "policy", None), "security", None)
        if security is None:
            return False
        return bool(
            security.allowPromiscuous
            and security.macChanges
            and security.forgedTransmits
        )

    def ensure_bridging_security_policy(self, port_group_name: str) -> None:
        """
        Ensures an existing port group accepts promiscuous mode, MAC address
        changes, and forged transmits - required for a port group whose VM
        relays traffic for MAC addresses other than its own vNIC's, e.g. the
        GNS3 VM's trunk NIC, which GNS3's Cloud nodes use to bridge in
        arbitrary topology devices' own MACs. ESXi's default security policy
        rejects promiscuous mode and forged transmits, which silently drops
        all such relayed traffic without any visible error on either side.
        :param port_group_name: name of an existing port group to update
        :return:
        :raises RuntimeError: Is thrown when the port group does not exist,
            or when no host-system or network-system was found on the ESXi host.
        """
        if Settings.ONLY_ON_GNS3:
            return
        # ----------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL,
                f"Would ensure bridging security policy on {port_group_name}",
            )
            return
        Verbosity.volumatic_print(
            Verbosity.NORMAL, f"Ensures bridging security policy on {port_group_name}"
        )
        # ----------------------------------------------------------------------------------------------------------

        host_system = self._get_object_by_name(vim.HostSystem)
        if host_system is None:
            logger.error(msg := "No host system found on ESXi.")
            raise RuntimeError(msg)
        network_system = host_system.configManager.networkSystem
        if network_system is None:
            logger.error(msg := "No network system found on ESXi.")
            raise RuntimeError(msg)

        port_group = next(
            (
                pg
                for pg in network_system.networkInfo.portgroup
                if pg.spec.name == port_group_name
            ),
            None,
        )
        if port_group is None:
            logger.error(msg := f"Port group {port_group_name} not found on ESXi.")
            raise RuntimeError(msg)

        spec = port_group.spec
        spec.policy = spec.policy or vim.host.NetworkPolicy()
        security = spec.policy.security or vim.host.NetworkPolicy.SecurityPolicy()
        if (
            security.allowPromiscuous
            and security.macChanges
            and security.forgedTransmits
        ):
            return

        security.allowPromiscuous = True
        security.macChanges = True
        security.forgedTransmits = True
        spec.policy.security = security

        network_system.UpdatePortGroup(pgName=port_group_name, portgrp=spec)

    def deploy_virtual_machine(
        self, node: GenericNode, datastore: str, incremental: bool = False
    ) -> None:
        """
        Deploys the virtual machine on the ESXi host: resolves the node's
        image to the URL of its OVA, then has the ESXi host pull that OVA
        itself (pull mode), with its network adapters wired to the VLAN
        port groups initialize_virtual_switch already set up, then powers
        it on.
        :param node: Node which represents the virtual machine to be deployed.
        :param datastore: Name of the datastore, to store the virtual machine on.
        :param incremental: if True, skips (re-)deploying a node whose VM
            already exists (matched by name) instead of importing a second,
            auto-renamed duplicate.
        :return:
        :raises TimeoutError: Is thrown when it took too long to receive a response.
        :raises RuntimeError: Is thrown when the OVA deploy fails, or the
            resulting VM cannot be found afterwards.
        :raises ValueError: Is thrown when a vlan, which should exist, does not exist on a corresponding interface.
        """
        if Settings.ONLY_ON_GNS3:
            return
        if incremental:
            with _PYVMOMI_LOCK:
                existing = self.find_vms_matching(node.name)
                if existing:
                    Verbosity.volumatic_print(
                        Verbosity.NORMAL,
                        f"ESXi VM {node.name} already exists, skipping OVA "
                        f"import (incremental)",
                    )
                    vm = next((v for v in existing if v.name == node.name), existing[0])
                    self._ensure_vm_nics(vm, node)
                    return
        # --------------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Would deploy {node.name} on ESXi: {node.image}"
            )
            return
        Verbosity.volumatic_print(
            Verbosity.NORMAL, f"Deploys {node.name} on ESXi: {node.image}"
        )
        # --------------------------------------------------------------------------------------------------------------

        network_mapping = {}
        for interface in node.interfaces.values():
            if interface.vlan is None:
                logger.error(
                    msg
                    := f"Something went wrong with the graph initialization. Needed VLAN does not exist on {node.name}.{interface.name}"
                )
                raise ValueError(msg)
            network_mapping[interface.name] = interface.vlan.name

        from src.pull_importer import PullImporter

        url = APIHandler.find_esxi_template_url(node.image)
        with _deploy_slots((self.ip, self.port)):
            vm = PullImporter(self).import_ova(
                url, node.name, datastore, list(network_mapping.values())
            )

        with _PYVMOMI_LOCK:
            if vm is None:
                logger.error(
                    msg := f"OVA deploy for {node.name} reported success, but no "
                    f"VM reference was returned by the importer."
                )
                raise RuntimeError(msg)

            self.set_vm_annotation(vm, f"topologybuilder-image:{node.image}")
            self.power_on_vm(vm)

    def _ensure_vm_nics(self, vm: vim.VirtualMachine, node: GenericNode) -> None:
        """
        Attaches a network adapter for any of ``node``'s interfaces that
        isn't already wired to its VLAN's port group on ``vm``. Real bug
        found live: deploy_virtual_machine's incremental branch used to
        skip an already-existing VM entirely, so a link added later via
        the incremental add_link flow (TopologyBackend.add_link) never
        actually attached anything - the VM's network adapters are only
        ever set up from ``node.interfaces`` during the original OVA
        import, and nothing revisited them afterwards. Confirmed live:
        a VM linked in after its own initial deploy had zero non-
        loopback interfaces in the guest, even across a reboot.
        An interface that had no link (``extra_interfaces``) has its adapter on its own port group ``<node>_<interface>``.
        When a direct ESXi-to-ESXi link gives it the VLAN of the other end, that adapter is edited to the shared port group
        (``ReconfigVM_Task`` with ``edit``, the MAC and the guest's link stay) instead of a second adapter being added
        and the first one left behind; the then unused port group is deleted afterwards (best effort).
        Adds a vmxnet3 adapter per missing interface via ReconfigVM_Task
        - the guest needs VMware Tools (already a hard requirement for
        this project's guest-ops config-push) to recognize a hot-added
        NIC; if it doesn't appear on its own, a guest-side PCI rescan
        (``echo 1 > /sys/bus/pci/rescan`` as root) picks it up
        immediately without a reboot.
        :param vm: the already-deployed VM to reconcile
        :param node: the node describing what interfaces/VLANs it should have
        :return:
        :raises ValueError: if an interface has no VLAN assigned (a graph-construction bug)
        :raises RuntimeError: if the reconfigure task fails
        """
        from src.graph.blocks.vlan import VirtualLan

        already_wired = set(self.get_vm_network_names(vm))
        wanted_names = {
            interface.vlan.name
            for interface in node.interfaces.values()
            if interface.vlan is not None
        }
        device_changes = []
        added = 0
        repointed: list[str] = []
        for interface in node.interfaces.values():
            if interface.vlan is None:
                logger.error(
                    msg := f"Something went wrong with the graph initialization. "
                    f"Needed VLAN does not exist on {node.name}.{interface.name}"
                )
                raise ValueError(msg)
            if interface.vlan.name in already_wired:
                continue

            # An interface that had no link has an adapter on its own port group "<node>_<interface>". A direct
            # ESXi-to-ESXi link then gives it the VLAN of the other end, so the adapter has to be moved over instead of a
            # second one being added next to the lone one.
            own_name = VirtualLan.port_group_name(node.name, interface.name)
            lone_device = (
                self._find_vm_nic(vm, own_name)
                if own_name != interface.vlan.name
                and own_name in already_wired
                and own_name not in wanted_names
                and own_name not in repointed
                else None
            )
            if lone_device is not None:
                lone_device.backing = (
                    vim.vm.device.VirtualEthernetCard.NetworkBackingInfo(
                        deviceName=interface.vlan.name
                    )
                )
                device_changes.append(
                    vim.vm.device.VirtualDeviceSpec(
                        operation=vim.vm.device.VirtualDeviceSpec.Operation.edit,
                        device=lone_device,
                    )
                )
                repointed.append(own_name)
                continue

            nic = vim.vm.device.VirtualVmxnet3()
            nic.backing = vim.vm.device.VirtualEthernetCard.NetworkBackingInfo(
                deviceName=interface.vlan.name
            )
            nic.addressType = "generated"
            nic.connectable = vim.vm.device.VirtualDevice.ConnectInfo(
                startConnected=True, allowGuestControl=True, connected=True
            )
            device_changes.append(
                vim.vm.device.VirtualDeviceSpec(
                    operation=vim.vm.device.VirtualDeviceSpec.Operation.add,
                    device=nic,
                )
            )
            added += 1

        if not device_changes:
            return

        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL,
                f"Would attach {added} missing and move {len(repointed)} network "
                f"adapter(s) of existing VM {node.name}",
            )
            return

        Verbosity.volumatic_print(
            Verbosity.NORMAL,
            f"Attaches {added} missing and moves {len(repointed)} network "
            f"adapter(s) of existing VM {node.name}",
        )
        spec = vim.vm.ConfigSpec(deviceChange=device_changes)
        self._wait_for_task(vm.ReconfigVM_Task(spec=spec))

        for name in repointed:
            # the port group of the moved adapter is unused now; it is only housekeeping, a failure must not fail the deploy
            try:
                self.delete_port_group(name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Could not delete the unused port group {name}: {exc}")

    @staticmethod
    def _find_vm_nic(
        vm: vim.VirtualMachine, port_group_name: str
    ) -> vim.vm.device.VirtualEthernetCard | None:
        """
        The VM's Ethernet adapter that is connected to the given port group.
        :param vm: the VM to inspect
        :param port_group_name: name of the port group
        :return: the adapter, None if the VM has none on that port group
        """
        for device in vm.config.hardware.device:
            if (
                isinstance(device, vim.vm.device.VirtualEthernetCard)
                and getattr(device.backing, "deviceName", None) == port_group_name
            ):
                return device
        return None

    def remove_vm_network_adapters(
        self, vm: vim.VirtualMachine, port_group_names: list[str]
    ) -> int:
        """
        Removes the VM's Ethernet adapters that are connected to one of the given port groups, with one
        ``ReconfigVM_Task``. VMware allows this while the VM runs (hot-remove of a vmxnet3 adapter); without VMware Tools
        or ACPI hot-plug support in the guest it can fail, which then surfaces as a RuntimeError. Adapters on other port
        groups are never touched, and a port group the VM has no adapter on is skipped.
        :param vm: the VM to remove adapters from
        :param port_group_names: port group names whose adapters are removed
        :return: the number of adapters removed (0 in a dry run)
        :raises RuntimeError: Is thrown when the reconfigure task fails.
        """
        if Settings.ONLY_ON_GNS3:
            return 0
        device_changes = []
        for name in port_group_names:
            device = self._find_vm_nic(vm, name)
            if device is None:
                continue
            device_changes.append(
                vim.vm.device.VirtualDeviceSpec(
                    operation=vim.vm.device.VirtualDeviceSpec.Operation.remove,
                    device=device,
                )
            )
        if not device_changes:
            return 0
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL,
                f"Would remove {len(device_changes)} network adapter(s) of VM {vm.name}",
            )
            return 0
        Verbosity.volumatic_print(
            Verbosity.NORMAL,
            f"Removes {len(device_changes)} network adapter(s) of VM {vm.name}",
        )
        self._wait_for_task(
            vm.ReconfigVM_Task(spec=vim.vm.ConfigSpec(deviceChange=device_changes))
        )
        return len(device_changes)

    @staticmethod
    def _wait_for_task(task: vim.Task) -> None:
        """
        Blocks until the given vSphere task finishes, raising if it errors
        out or if it is still neither successful nor errored after
        Settings.ESXI.TASK_TIMEOUT_SECONDS - a task that is itself stuck
        server-side (e.g. a VM clone the host never finishes) would
        otherwise loop here forever, exactly like a dead connection would
        without Settings.ESXI.HTTP_TIMEOUT_SECONDS (see that setting's own
        docstring for the real incident both of these fix).
        :param task: the task to wait for
        :return:
        :raises RuntimeError: Is thrown when the task fails.
        :raises TimeoutError: Is thrown when the task neither succeeds nor
            fails within Settings.ESXI.TASK_TIMEOUT_SECONDS.
        """
        started = time.monotonic()
        while task.info.state not in (
            vim.TaskInfo.State.success,
            vim.TaskInfo.State.error,
        ):
            if time.monotonic() - started > Settings.ESXI.TASK_TIMEOUT_SECONDS:
                logger.error(
                    msg := (
                        f"vSphere task did not finish within "
                        f"{Settings.ESXI.TASK_TIMEOUT_SECONDS:.0f}s "
                        f"(still '{task.info.state}') - giving up"
                    )
                )
                raise TimeoutError(msg)
            time.sleep(0.5)
        if task.info.state == vim.TaskInfo.State.error:
            logger.error(msg := f"vSphere task failed: {task.info.error}")
            raise RuntimeError(msg)

    def power_on_vm(self, vm: vim.VirtualMachine) -> None:
        """
        Powers on the given VM, if it isn't already.
        :param vm: the VM to power on
        :return:
        """
        if vm.runtime.powerState != vim.VirtualMachine.PowerState.poweredOn:
            self._wait_for_task(vm.PowerOnVM_Task())

    def power_off_vm(self, vm: vim.VirtualMachine) -> None:
        """
        Powers off the given VM, if it isn't already.
        :param vm: the VM to power off
        :return:
        """
        if vm.runtime.powerState != vim.VirtualMachine.PowerState.poweredOff:
            self._wait_for_task(vm.PowerOffVM_Task())

    def reset_vm(self, vm: vim.VirtualMachine) -> None:
        """
        Resets (a hard restart, not a graceful guest reboot) the given VM,
        if it's currently powered on - a no-op otherwise, since resetting
        an already-off VM doesn't mean anything.
        :param vm: the VM to reset
        :return:
        """
        if vm.runtime.powerState == vim.VirtualMachine.PowerState.poweredOn:
            self._wait_for_task(vm.ResetVM_Task())

    def set_vm_autostart(self, vm: vim.VirtualMachine, enabled: bool) -> None:
        """
        Makes the ESXi host power the given VM on when the host itself starts (and shut it down gracefully when the host
        stops), or takes that away again. Nothing comes back by itself after a host restart otherwise. Switching it on also
        switches the host's autostart service on if it was off; the host's own delays stay as they are.
        :param vm: the VM to configure
        :param enabled: True = start with the host (first in order), False = do not start with the host
        :raises RuntimeError: if the VM is not placed on a host
        """
        host = vm.runtime.host
        if host is None:
            raise RuntimeError(f"VM '{vm.name}' is not placed on an ESXi host")
        manager = host.configManager.autoStartManager
        spec = vim.host.AutoStartManager.Config()
        defaults = manager.config.defaults
        if enabled and not defaults.enabled:
            spec.defaults = vim.host.AutoStartManager.SystemDefaults(
                enabled=True,
                startDelay=defaults.startDelay,
                stopDelay=defaults.stopDelay,
                waitForHeartbeat=defaults.waitForHeartbeat,
                stopAction=defaults.stopAction,
            )
        spec.powerInfo = [
            vim.host.AutoStartManager.AutoPowerInfo(
                key=vm,
                startAction="powerOn" if enabled else "none",
                startOrder=1 if enabled else -1,
                startDelay=-1,
                waitForHeartbeat="systemDefault",
                stopAction="guestShutdown" if enabled else "systemDefault",
                stopDelay=-1,
            )
        ]
        manager.ReconfigureAutostart(spec)

    def delete_vm(self, vm: vim.VirtualMachine) -> None:
        """
        Powers off (if needed) and permanently deletes the given VM. Used
        to clean up a VM left over from an earlier deploy, e.g. before
        redeploying or destroying a topology.
        :param vm: the VM to delete
        :return:
        """
        if Settings.ONLY_ON_GNS3:
            return
        # --------------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(Verbosity.NORMAL, f"Would delete VM {vm.name}")
            return
        Verbosity.volumatic_print(Verbosity.NORMAL, f"Deletes VM {vm.name}")
        # --------------------------------------------------------------------------------------------------------------
        self.power_off_vm(vm)
        self._wait_for_task(vm.Destroy_Task())

    def rename_vm(self, vm: vim.VirtualMachine, new_name: str) -> None:
        """
        Renames the given VM.
        :param vm: the VM to rename
        :param new_name: new name for the VM
        :return:
        """
        self._wait_for_task(vm.Rename_Task(newName=new_name))

    def get_vm_mac_address(self, vm: vim.VirtualMachine) -> str | None:
        """
        Returns the MAC address of the VM's first Ethernet network adapter.
        :param vm: the VM to inspect
        :return: MAC address string, or None if it has no network adapter
        """
        for device in vm.config.hardware.device:
            if isinstance(device, vim.vm.device.VirtualEthernetCard):
                return device.macAddress
        return None

    def set_vm_mac_address(self, vm: vim.VirtualMachine, mac_address: str) -> None:
        """
        Sets the MAC address of the VM's first Ethernet network adapter to a
        fixed, manually-assigned value.
        :param vm: the VM to reconfigure
        :param mac_address: MAC address to assign
        :return:
        :raises ValueError: if the VM has no network adapter at all
        """
        for device in vm.config.hardware.device:
            if isinstance(device, vim.vm.device.VirtualEthernetCard):
                device.macAddress = mac_address
                device.addressType = "manual"
                device_spec = vim.vm.device.VirtualDeviceSpec(
                    operation=vim.vm.device.VirtualDeviceSpec.Operation.edit,
                    device=device,
                )
                config_spec = vim.vm.ConfigSpec(deviceChange=[device_spec])
                self._wait_for_task(vm.ReconfigVM_Task(spec=config_spec))
                return
        logger.error(msg := f"VM '{vm.name}' has no network adapter to set a MAC on")
        raise ValueError(msg)

    def set_vm_resources(
        self, vm: vim.VirtualMachine, cpus: int, memory_mb: int
    ) -> None:
        """
        Sets the VM's number of virtual CPUs and its memory. The VM has to be
        powered off (ESXi refuses the change on a running one).
        :param vm: the VM to reconfigure
        :param cpus: number of virtual CPUs
        :param memory_mb: memory in MB
        """
        config_spec = vim.vm.ConfigSpec(numCPUs=cpus, memoryMB=memory_mb)
        self._wait_for_task(vm.ReconfigVM_Task(spec=config_spec))

    def add_vm_network_adapters(
        self, vm: vim.VirtualMachine, network_names: list[str]
    ) -> None:
        """
        Adds a new network adapter to the VM for each given port group, in
        order. Used when an OVA declares fewer networks than the VM
        ultimately needs, e.g. a single-NIC GNS3 OVA that still needs a
        second, trunk NIC added on top after import.
        :param vm: the VM to add adapters to
        :param network_names: ESXi port group name for each adapter to add, in order
        :return:
        """
        device_changes = []
        for network_name in network_names:
            device = vim.vm.device.VirtualVmxnet3()
            device.backing = vim.vm.device.VirtualEthernetCard.NetworkBackingInfo(
                network=self.find_network(network_name), deviceName=network_name
            )
            device.connectable = vim.vm.device.VirtualDevice.ConnectInfo(
                startConnected=True, connected=True, allowGuestControl=True
            )
            device_changes.append(
                vim.vm.device.VirtualDeviceSpec(
                    operation=vim.vm.device.VirtualDeviceSpec.Operation.add,
                    device=device,
                )
            )

        config_spec = vim.vm.ConfigSpec(deviceChange=device_changes)
        self._wait_for_task(vm.ReconfigVM_Task(spec=config_spec))
        logger.info(f"Added network adapter(s) to VM '{vm.name}' for: {network_names}")

    def delete_port_group(self, name: str) -> None:
        """
        Deletes the named port group if it exists. Requires no VM to still
        be using the port group.
        :param name: name of the port group to delete
        :return:
        """
        if Settings.ONLY_ON_GNS3:
            return
        # --------------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Would delete portgroup {name}"
            )
            return
        # --------------------------------------------------------------------------------------------------------------

        host_system = self._get_object_by_name(vim.HostSystem)
        network_system = host_system.configManager.networkSystem
        existing_names = {
            portgroup.spec.name for portgroup in network_system.networkInfo.portgroup
        }
        if name not in existing_names:
            return

        Verbosity.volumatic_print(Verbosity.NORMAL, f"Deletes portgroup {name}")
        network_system.RemovePortGroup(pgName=name)
