"""
A clean, library-level API for operating an already-deployed topology
one node/link at a time - as opposed to src/cli.py's deploy/destroy,
which always operate on a whole topology file at once. Built for
TopologyOperator (a separate project depending on this one as a
library) to add/remove nodes and links live, synced back into the
topology YAML, without reaching into ESXiConnection/GNS3Connection/
VMOrchestrator/Graph internals directly.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import yaml
from loguru import logger

from src.connections.gns3_connection import GNS3Connection
from src.graph import Environment, Graph
from src.graph.blocks.generic_node import GenericNode
from src.graph.blocks.vlan import VirtualLan
from src.graph.graph import DEFAULT_ESXI_INTERFACE
from src.settings import Settings
from src.topology_file_validation import ESXI_MAX_ADAPTERS, TopologyFileValidation
from src.vm_orchestrator.vm_orchestrator import VMOrchestrator


class TopologyBackend:
    """
    Wraps one VMOrchestrator (and the ESXi/GNS3 connections it holds) to
    add/remove nodes and links against an already-deployed topology,
    keeping the topology YAML file in sync with each change.
    """

    def __init__(
        self,
        esxi_host: str,
        esxi_port: int,
        esxi_username: str,
        esxi_password: str | None,
        gns3_vm_name: str,
        gns3_username: str,
        gns3_password: str | None = None,
        gns3_port: int = 80,
    ) -> None:
        """
        :param esxi_host: IPv4 address of the ESXi host.
        :param esxi_port: Port number of the ESXi host's API.
        :param esxi_username: ESXi username.
        :param esxi_password: ESXi password.
        :param gns3_vm_name: Name of the GNS3 VM on the ESXi host.
        :param gns3_username: Username for the GNS3 VM.
        :param gns3_password: Password for the GNS3 VM.
        :param gns3_port: Port of the GNS3 VM's API.
        :raises RuntimeError: Is thrown when the GNS3 VM is not found on the ESXi host.
        :raises ValueError: Is thrown when invalid credentials are provided.
        :raises TimeoutError: Is thrown when timeout occurs.
        :raises ConnectionError: Is thrown when the connection buildup fails.
        """
        self._orchestrator = VMOrchestrator(
            esxi_host, esxi_port, esxi_username, esxi_password, gns3_vm_name
        )
        self._gns3_username = gns3_username
        self._gns3_password = gns3_password
        self._gns3_port = gns3_port

    def take_warnings(self) -> list[str]:
        """
        Notes about interface names that were corrected automatically during the last deploy, add_node or add_link (for
        example 'gi0/2' wired to the port 'Ethernet2'). Returns them once and clears them, so a caller can show them to
        the user after the call.
        :return: The warning messages, oldest first.
        """
        return self._orchestrator.take_link_warnings()

    def _load(self, topology_file: str) -> tuple[TopologyFileValidation, Graph]:
        validator = TopologyFileValidation(topology_file)
        validator.validate_file()
        return validator, Graph(
            validator.nodes, validator.edges, validator.extra_interfaces
        )

    def _set_project_name(self, topology_file: str) -> str:
        """
        deploy_graph reads Settings.GNS3.PROJECT_NAME globally rather
        than taking it as a parameter (same as src/cli.py's own deploy
        command) - resolved fresh from topology_file's own stem every
        call (mirrors cli.py's private _resolve_project_name), not
        cached, so a backend instance can safely be reused across
        different topology files.
        """
        name = Settings.GNS3.PROJECT_NAME or Path(topology_file).stem
        Settings.GNS3.PROJECT_NAME = name
        return name

    def _resolve_live_project_id(self, project_name: str) -> str | None:
        projects = GNS3Connection.list_all_projects(
            self._orchestrator.gns3_vm_ip, self._gns3_port
        )
        project = next((p for p in projects if p["name"] == project_name), None)
        return project["project_id"] if project is not None else None

    def _validate_and_build_graph(self, validator: TopologyFileValidation) -> Graph:
        """
        Validates a validator's in-memory (not yet saved) nodes/edges
        and builds the resulting Graph - without ever touching the real
        topology file. TopologyFileValidation.validate_file() always
        re-reads from its own path on disk, so the only way to validate
        an in-memory change is to point a throwaway validator at a
        disposable temp file holding that same content. This lets
        add_node/add_link validate+deploy the new state before ever
        writing the real topology_file, so a failed deploy leaves it
        untouched (see add_node's own docstring).
        :raises ValueError: propagated from validate_file() - e.g. an invalid role or image.
        """
        fd, tmp_path = tempfile.mkstemp(suffix=".yaml")
        try:
            with os.fdopen(fd, "w") as file:
                yaml.safe_dump(validator.as_dict(), file, sort_keys=False)
            tmp_validator = TopologyFileValidation(tmp_path)
            tmp_validator.validate_file()
            return Graph(
                tmp_validator.nodes,
                tmp_validator.edges,
                tmp_validator.extra_interfaces,
            )
        finally:
            os.unlink(tmp_path)

    def deploy_topology(self, topology_file: str, topology_yaml_text: str) -> Graph:
        """
        Deploys every node/edge described by topology_yaml_text live,
        per Settings.INCREMENTAL_DEPLOY (default True - see add_node's
        own docstring for what incremental means and its VLAN-
        subinterface caveat): reuses anything already live by name,
        creates whatever's new, never removes anything already live
        that isn't in topology_yaml_text. Set Settings.INCREMENTAL_
        DEPLOY to False for a full deploy instead - resets the ESXi
        vSwitch and redeploys everything from scratch, even nodes that
        already exist by name (see VMOrchestrator.deploy_graph's own
        `incremental` parameter for the full behavioral difference).
        Only after a successful deploy does it overwrite topology_file
        with topology_yaml_text - a failed deploy leaves topology_file
        completely untouched, same guarantee add_node/add_link already
        give.
        :param topology_file: path to the topology YAML file to overwrite on success
        :param topology_yaml_text: the new topology's full YAML content (not yet on disk anywhere)
        :return: the freshly deployed Graph
        :raises ValueError: if topology_yaml_text itself is invalid (bad role/image/edge).
        :raises RuntimeError: propagated from VMOrchestrator.deploy_graph on deploy failure.
        """
        fd, tmp_path = tempfile.mkstemp(suffix=".yaml")
        try:
            with os.fdopen(fd, "w") as file:
                file.write(topology_yaml_text)
            tmp_validator = TopologyFileValidation(tmp_path)
            tmp_validator.validate_file()
            graph = Graph(
                tmp_validator.nodes,
                tmp_validator.edges,
                tmp_validator.extra_interfaces,
            )
        finally:
            os.unlink(tmp_path)

        self._set_project_name(topology_file)
        self._orchestrator.deploy_graph(
            graph,
            self._gns3_username,
            self._gns3_password,
            incremental=Settings.INCREMENTAL_DEPLOY,
        )

        with open(topology_file, "w") as file:
            file.write(topology_yaml_text)
        return graph

    def add_node(
        self, topology_file: str, name: str, role: str, image: str
    ) -> GenericNode:
        """
        Deploys a new node live (incrementally - existing nodes/links
        are left untouched, but see VMOrchestrator.deploy_graph's own
        docstring: every VLAN subinterface on the GNS3 VM's trunk NIC
        still gets briefly torn down and recreated on every call, even
        for one new node) and only then adds it to the topology YAML.
        Live deployment happens first, so a failure there leaves the
        YAML file unchanged rather than claiming a node exists that was
        never actually deployed.
        :param topology_file: path to the topology YAML file
        :param name: name of the new node
        :param role: role of the new node, e.g. "ROUTER"
        :param image: image/template name of the new node
        :return: the new node, as it exists in the freshly-built Graph
        :raises ValueError: if a node with this name already exists, or the image doesn't exist on GNS3/ESXi.
        :raises RuntimeError: propagated from VMOrchestrator.deploy_graph on deploy failure.
        """
        validator, graph = self._load(topology_file)
        if name in graph.nodes:
            raise ValueError(f"node {name!r} already exists in {topology_file}")

        validator.add_node(name, role, image)
        graph = self._validate_and_build_graph(validator)

        self._set_project_name(topology_file)
        self._orchestrator.deploy_graph(
            graph, self._gns3_username, self._gns3_password, incremental=True
        )

        validator.save()
        return graph.nodes[name]

    def add_link(
        self, topology_file: str, node1: str, if1: str, node2: str, if2: str
    ) -> None:
        """
        Connects two nodes live (incrementally - see add_node's
        docstring for the same VLAN-subinterface caveat) and only then
        adds the edge to the topology YAML. Live deployment happens
        first, so a failure there leaves the YAML file unchanged rather
        than claiming an edge exists that was never actually deployed.
        :param topology_file: path to the topology YAML file
        :param node1: name of the first node
        :param if1: interface name on the first node
        :param node2: name of the second node
        :param if2: interface name on the second node
        :return:
        :raises ValueError: if either node doesn't exist, or the interface is already in use.
        :raises RuntimeError: propagated from VMOrchestrator.deploy_graph on deploy failure.
        """
        validator, _ = self._load(topology_file)
        validator.add_edge(node1, if1, node2, if2)
        graph = self._validate_and_build_graph(validator)

        self._set_project_name(topology_file)
        self._orchestrator.deploy_graph(
            graph, self._gns3_username, self._gns3_password, incremental=True
        )

        validator.save()

    def _esxi_node(self, graph: Graph, node: str, topology_file: str) -> GenericNode:
        """
        :raises ValueError: if the node does not exist or is not an ESXi VM (only those can have interfaces without a link).
        """
        found = graph.nodes.get(node)
        if found is None:
            raise ValueError(f"no node named {node!r} in {topology_file}")
        if found.env != Environment.ON_ESXI:
            raise ValueError(
                f"node {node!r} is not an ESXi VM, only ESXi VMs can have an interface without a link"
            )
        return found

    @staticmethod
    def _edge_interfaces(validator: TopologyFileValidation, node: str) -> list[str]:
        """The interface names of ``node`` that an edge of the topology file uses."""
        names = []
        for edge in validator.edges:
            if edge[0] == node:
                names.append(edge[1])
            if edge[2] == node:
                names.append(edge[3])
        return names

    def add_interface(self, topology_file: str, node: str, interface: str) -> None:
        """
        Gives an ESXi VM a network interface that has no link (yet): a vmxnet3 adapter is hot-added to the VM (it keeps
        running, see ESXiConnection._ensure_vm_nics), connected to its own isolated port group ``<node>_<interface>``,
        and the VM's Cloud node on GNS3 gets a port for it like for any other unconnected ESXi interface. Only after a
        successful deploy the interface is written to ``extra_interfaces`` of the topology YAML (see add_link: a failed
        deploy leaves the file unchanged). A link to the interface can be added later with add_link.
        A VM that only has the implicit default interface (no edge, no extra interface: it shows up as ``eth0`` in the
        graph without being in the file) keeps that adapter: the default is written to ``extra_interfaces`` together
        with the new interface, because the graph no longer adds it once another interface exists.
        :param topology_file: path to the topology YAML file
        :param node: name of the ESXi VM
        :param interface: free text name of the new interface (see TopologyFileValidation.check_interface_name)
        :return:
        :raises ValueError: if the node does not exist or is not an ESXi VM, the name is empty or invalid, the name is
            already used (by an edge or an extra interface of the node, also through the same port group), or the VM would get more than
            10 network adapters.
        :raises RuntimeError: propagated from VMOrchestrator.deploy_graph on deploy failure.
        """
        validator, graph = self._load(topology_file)
        esxi_node = self._esxi_node(graph, node, topology_file)
        TopologyFileValidation.check_interface_name(interface)

        in_use = self._edge_interfaces(
            validator, node
        ) + validator.extra_interfaces.get(node, [])
        wanted = VirtualLan.port_group_name(node, interface)
        if any(VirtualLan.port_group_name(node, name) == wanted for name in in_use):
            raise ValueError(f"interface {interface!r} of {node!r} is already in use")

        implicit_default = not in_use and DEFAULT_ESXI_INTERFACE in esxi_node.interfaces
        adapters = len(in_use) + 1 + (1 if implicit_default else 0)
        if implicit_default and interface == DEFAULT_ESXI_INTERFACE:
            adapters -= 1
        if adapters > ESXI_MAX_ADAPTERS:
            raise ValueError(
                f"{node!r} would have {adapters} network adapters, VMware allows at most {ESXI_MAX_ADAPTERS} per VM"
            )

        if implicit_default and interface != DEFAULT_ESXI_INTERFACE:
            validator.add_extra_interface(node, DEFAULT_ESXI_INTERFACE)
        validator.add_extra_interface(node, interface)
        graph = self._validate_and_build_graph(validator)

        self._set_project_name(topology_file)
        self._orchestrator.deploy_graph(
            graph, self._gns3_username, self._gns3_password, incremental=True
        )

        validator.save()

    def remove_interface(self, topology_file: str, node: str, interface: str) -> None:
        """
        Removes an interface without a link from an ESXi VM: the incremental deploy of the graph without it runs first
        (the GNS3 VM's VLAN subinterface of that port group goes away, see add_node's docstring for that caveat), then the
        VM's network adapter is hot-removed (the VM keeps running) and the now unused port group ``<node>_<interface>`` is
        deleted (VMOrchestrator.remove_esxi_interface), and only then the interface leaves ``extra_interfaces`` of the
        topology YAML, so a failure leaves the file unchanged and the call can simply be repeated. The unused port of the
        VM's Cloud node in GNS3 goes with the incremental deploy (VMOrchestrator/GNS3Connection._sync_cloud_ports).
        :param topology_file: path to the topology YAML file
        :param node: name of the ESXi VM
        :param interface: name of the interface to remove
        :return:
        :raises ValueError: if the node does not exist or is not an ESXi VM, the interface is not an interface without a
            link of that node (not found, or an edge still uses it - remove the link with remove_link first), or the VM would be left without any interface.
        :raises RuntimeError: propagated from VMOrchestrator.deploy_graph on deploy failure, or when the adapter cannot be removed from the VM.
        """
        validator, graph = self._load(topology_file)
        esxi_node = self._esxi_node(graph, node, topology_file)

        if interface in self._edge_interfaces(validator, node):
            raise ValueError(
                f"interface {interface!r} of {node!r} is still used by a link, remove the link first"
            )
        extras = validator.extra_interfaces.get(node, [])
        if interface not in extras:
            raise ValueError(
                f"{node!r} has no interface {interface!r} without a link in {topology_file}"
            )
        if len(extras) + len(self._edge_interfaces(validator, node)) <= 1:
            raise ValueError(
                f"{interface!r} is the only interface of {node!r}, a VM keeps at least one network adapter"
            )

        port_group = esxi_node.interfaces[interface].vlan.name
        validator.remove_extra_interface(node, interface)
        graph = self._validate_and_build_graph(validator)

        self._set_project_name(topology_file)
        self._orchestrator.deploy_graph(
            graph, self._gns3_username, self._gns3_password, incremental=True
        )
        self._orchestrator.remove_esxi_interface(graph, node, port_group)

        validator.save()

    def remove_node(self, topology_file: str, name: str) -> None:
        """
        Deletes a node live (its GNS3 node if one exists, its ESXi VM if
        it's ON_ESXI) and removes it - and any edge referencing it -
        from the topology YAML. Live deletion happens first, so a
        failure there leaves the YAML still accurately describing what's
        actually deployed rather than claiming something's gone that
        isn't. Afterwards the GNS3 VM's boot-time VLAN service is written
        again for the remaining topology (see _refresh_persistent_vlan_config).
        :param topology_file: path to the topology YAML file
        :param name: name of the node to remove
        :return:
        :raises ValueError: if no node with this name exists in the topology file.
        :raises RuntimeError: propagated from GNS3Connection.delete_node on deletion failure.
        """
        validator, graph = self._load(topology_file)
        node = graph.nodes.get(name)
        if node is None:
            raise ValueError(f"no node named {name!r} in {topology_file}")

        project_name = self._set_project_name(topology_file)
        project_id = self._resolve_live_project_id(project_name)
        if project_id is not None:
            live_node = next(
                (
                    n
                    for n in GNS3Connection.list_project_nodes(
                        self._orchestrator.gns3_vm_ip, self._gns3_port, project_id
                    )
                    if n["name"] == name
                ),
                None,
            )
            if live_node is not None:
                GNS3Connection.delete_node(
                    self._orchestrator.gns3_vm_ip,
                    self._gns3_port,
                    project_id,
                    live_node["node_id"],
                )

        if node.env == Environment.ON_ESXI:
            esxi = self._orchestrator.esxi_connection
            vm = esxi.get_vm(name)
            vm_port_groups: list[str] = []
            if vm is not None:
                vm_port_groups = esxi.vm_port_group_names(vm)
                esxi.delete_vm(vm)
            # the VM's own port groups would stay on the host otherwise
            self._orchestrator.remove_esxi_node_port_groups(graph, name, vm_port_groups)

        validator.remove_node(name)
        validator.save()
        self._refresh_persistent_vlan_config(topology_file)

    def verify(
        self,
        topology_file: str,
        fix: bool = False,
        fix_vlan_subinterfaces: bool = False,
    ) -> tuple[list[str], list[tuple[bool, str]]]:
        """
        Runs VMOrchestrator.verify_graph against topology_file's graph and
        its GNS3 project. With fix=True, first applies
        VMOrchestrator.repair_graph's curated low-risk repairs (start a
        stopped GNS3 node, power on a stopped ESXi VM, create a missing
        port group, fix the trunk port group's security policy) and verifies
        afterwards, so the result reflects what's still wrong after the
        repairs. fix also writes the GNS3 VM's boot-time VLAN service (it
        touches no running link). Re-creating the GNS3 VM's lost VLAN subinterfaces is NOT
        part of fix: on the project's lab that step (it also restarts the
        Cloud nodes) twice took the ESXi host's network down within seconds,
        so it only runs when asked for with fix_vlan_subinterfaces.
        :param topology_file: path to the topology YAML file
        :param fix: apply the automatic repairs before verifying
        :param fix_vlan_subinterfaces: additionally re-create the lost VLAN subinterfaces (see above)
        :return: (descriptions of the repairs applied - empty unless fix, [(passed, description), ...])
        """
        _, graph = self._load(topology_file)
        project_name = self._set_project_name(topology_file)
        actions = self._orchestrator.repair_graph(graph, project_name) if fix else []
        if fix:
            actions += self._install_persistent_vlan_config(graph)
        if fix_vlan_subinterfaces:
            actions += self._repair_vlan_subinterfaces(graph, project_name)
        results = self._orchestrator.verify_graph(graph, project_name)
        results.append(
            self._orchestrator.verify_vlan_subinterfaces(
                graph, self._gns3_username, self._gns3_password
            )
        )
        results.append(
            self._orchestrator.verify_persistent_vlan_config(
                graph, self._gns3_username, self._gns3_password
            )
        )
        return actions, results

    def _refresh_persistent_vlan_config(self, topology_file: str) -> None:
        """
        Writes the GNS3 VM's boot-time VLAN service again for the topology as it is NOW, after a node or link was removed:
        only a deploy wrote it before, so it kept the VLAN of what had just gone and the health check reported it as
        outdated. Touches no running link; best effort, a failure is only logged (the removal itself already happened).
        """
        try:
            _, graph = self._load(topology_file)
        except Exception as exc:  # noqa: BLE001 - best effort: the removal is done, a broken file is reported elsewhere
            logger.warning(
                f"Could not refresh the GNS3 VM's boot-time VLAN service: {exc}"
            )
            return
        self._install_persistent_vlan_config(graph)

    def _install_persistent_vlan_config(self, graph) -> list[str]:
        try:
            return self._orchestrator.install_persistent_vlan_config(
                graph, self._gns3_username, self._gns3_password
            )
        except Exception as exc:  # noqa: BLE001 - best effort: reported as a warning, the caller carries on
            logger.warning(
                f"Could not write the GNS3 VM's boot-time VLAN service: {exc}"
            )
            return []

    def _repair_vlan_subinterfaces(self, graph, project_name: str) -> list[str]:
        try:
            return self._orchestrator.repair_vlan_subinterfaces(
                graph, project_name, self._gns3_username, self._gns3_password
            )
        except Exception as exc:  # noqa: BLE001 - best effort: reported as a warning, the caller carries on
            logger.warning(f"Could not repair the GNS3 VM's VLAN subinterfaces: {exc}")
            return []

    def repair_vlan_subinterfaces(self, topology_file: str) -> list[str]:
        """
        Re-creates the VLAN subinterfaces a rebooted GNS3 VM lost, and re-binds the Cloud
        nodes. Never run it unattended: on the project's lab it twice took the ESXi
        host's network down within seconds (cause not yet understood).
        :return: what was done, empty if nothing was missing
        """
        _, graph = self._load(topology_file)
        project_name = self._set_project_name(topology_file)
        return self._orchestrator.repair_vlan_subinterfaces(
            graph, project_name, self._gns3_username, self._gns3_password
        )

    def find_orphans(self, topology_file: str) -> list[dict[str, str]]:
        """
        Live GNS3 nodes / tool-created ESXi VMs with no matching node in
        topology_file - see VMOrchestrator.find_orphans.
        :param topology_file: path to the topology YAML file
        :return: [{"type": "gns3_node" | "esxi_vm" | "esxi_port_group", "name": ..., "reason": ...}, ...]
        """
        _, graph = self._load(topology_file)
        project_name = self._set_project_name(topology_file)
        return self._orchestrator.find_orphans(graph, project_name)

    def delete_orphans(self, topology_file: str, orphans: list[dict[str, str]]) -> None:
        """
        Permanently deletes the given orphans (as returned by
        find_orphans) - see VMOrchestrator.delete_orphans, which
        re-resolves live state itself. Afterwards the GNS3 VM's boot-time VLAN service is written again for the
        topology (best effort, as after remove_node).
        :param topology_file: path to the topology YAML file (only used to resolve the GNS3 project name)
        :param orphans: orphans to delete
        """
        _, graph = self._load(topology_file)
        project_name = self._set_project_name(topology_file)
        self._orchestrator.delete_orphans(orphans, project_name, graph)
        # the boot-time service still names the VLANs of what was just deleted (live test on .204, 2026-12-03: the
        # health check reported it as outdated afterwards) - written again for the topology as it is
        if any(
            o.get("type") in ("esxi_vm", "gns3_node", "esxi_port_group")
            for o in orphans
        ):
            self._install_persistent_vlan_config(graph)

    def remove_link(
        self,
        topology_file: str,
        node1: str,
        node2: str,
        if1: str | None = None,
        if2: str | None = None,
    ) -> None:
        """
        Deletes the live GNS3 link directly connecting node1 and node2
        (if one exists) and removes the corresponding edge from the
        topology YAML. See remove_node - live deletion happens first.
        Two nodes can be linked more than once over different interfaces:
        ``if1``/``if2`` (the interface on node1/node2) pick which one. Without
        them every edge between the two nodes leaves the YAML and the first
        live link is deleted, as before. Afterwards the GNS3 VM's boot-time
        VLAN service is written again for the remaining topology.
        :param topology_file: path to the topology YAML file
        :param node1: name of one endpoint node
        :param node2: name of the other endpoint node
        :param if1: interface of node1 of the link to remove (optional)
        :param if2: interface of node2 of the link to remove (optional)
        :return:
        :raises RuntimeError: propagated from GNS3Connection.delete_link on deletion failure.
        :raises ValueError: if several live links connect the two nodes and the interfaces do not single out one.
        """
        validator, _ = self._load(topology_file)

        project_name = self._set_project_name(topology_file)
        project_id = self._resolve_live_project_id(project_name)
        if project_id is not None:
            gns3_vm_ip = self._orchestrator.gns3_vm_ip
            live_nodes = GNS3Connection.list_project_nodes(
                gns3_vm_ip, self._gns3_port, project_id
            )
            wanted_nodes = {
                n["name"]: n for n in live_nodes if n["name"] in (node1, node2)
            }
            if node1 in wanted_nodes and node2 in wanted_nodes:
                wanted = {
                    wanted_nodes[node1]["node_id"],
                    wanted_nodes[node2]["node_id"],
                }
                live_links = GNS3Connection.list_project_links(
                    gns3_vm_ip, self._gns3_port, project_id
                )
                candidates = [
                    candidate
                    for candidate in live_links
                    if {endpoint["node_id"] for endpoint in candidate["nodes"]}
                    == wanted
                ]
                link = self._pick_live_link(
                    candidates, wanted_nodes[node1], wanted_nodes[node2], if1, if2
                )
                if link is not None:
                    GNS3Connection.delete_link(
                        gns3_vm_ip, self._gns3_port, project_id, link["link_id"]
                    )

        validator.remove_edge(node1, node2, if1, if2)
        validator.save()
        self._refresh_persistent_vlan_config(topology_file)

    @staticmethod
    def _port_name_matches(node: dict, port_name: str, interface: str) -> bool:
        """
        Whether GNS3's port ``port_name`` of ``node`` is the port the topology calls ``interface`` - the same rules
        GNS3Connection._get_adapter uses when it creates the link: the same name ignoring case (``Gi1/0`` for ``gi1/0``),
        else the only port of the node (a VPCS ``Ethernet0`` for ``gi0/0``), else the one port with the same trailing
        number. Before 2026-12-05 only an exactly equal name counted, so a link whose names differ only like that was
        never found and stayed in GNS3 while its edge left the topology file.
        """
        if port_name.lower() == interface.lower():
            return True
        ports = node.get("ports") or []
        if len(ports) == 1:
            return True
        number = GNS3Connection._trailing_number(interface)
        if number is None:
            return False
        same_number = [
            port
            for port in ports
            if GNS3Connection._trailing_number(str(port.get("name", ""))) == number
        ]
        return len(same_number) == 1 and same_number[0].get("name") == port_name

    @staticmethod
    def _pick_live_link(
        candidates: list[dict],
        node1: dict,
        node2: dict,
        if1: str | None,
        if2: str | None,
    ) -> dict | None:
        """
        The live link between two nodes that uses the given interfaces (by GNS3 port name).
        A node without port names (or an interface not given) does not narrow the choice down.
        :raises ValueError: if more than one link remains and nothing singles one out, so a
            parallel link is never deleted by guesswork.
        """
        if not candidates:
            return None

        def port_name(node: dict, endpoint: dict) -> str | None:
            for port in node.get("ports", []):
                if port.get("adapter_number") == endpoint.get(
                    "adapter_number"
                ) and port.get("port_number") == endpoint.get("port_number"):
                    return port.get("name")
            return None

        def uses(link: dict, node: dict, interface: str | None) -> bool:
            # A Cloud node (the GNS3 side of an ESXi VM) names its port like the host NIC, not like the
            # VM's interface in the topology file, so its port name says nothing about the interface.
            if interface is None or node.get("node_type") == "cloud":
                return True
            for endpoint in link["nodes"]:
                if endpoint["node_id"] == node["node_id"]:
                    name = port_name(node, endpoint)
                    return name is None or TopologyBackend._port_name_matches(
                        node, name, interface
                    )
            return False

        if len(candidates) == 1:
            # Nothing to tell apart - but only if it really is the link asked for: a topology file can
            # list a second link over other interfaces that GNS3 never got, and deleting the one live
            # link for it would take down the wrong one.
            only = candidates[0]
            return only if uses(only, node1, if1) and uses(only, node2, if2) else None

        narrowed = [
            link
            for link in candidates
            if uses(link, node1, if1) and uses(link, node2, if2)
        ]
        if len(narrowed) == 1:
            return narrowed[0]
        if not narrowed:
            raise ValueError(
                f"no live link between '{node1['name']}' and '{node2['name']}' uses the interfaces "
                f"{if1 or '*'} and {if2 or '*'}"
            )
        if if1 is None and if2 is None:
            return narrowed[0]
        raise ValueError(
            f"{len(narrowed)} live links between '{node1['name']}' and '{node2['name']}' match the interfaces "
            f"{if1 or '*'} and {if2 or '*'}; cannot tell which one to delete"
        )
