"""
Tests to validate functionality of src/connections/esxi_connection.py
"""

__license__ = "GNU GPLv3"

from unittest.mock import MagicMock, patch

import allure
import pytest

from src.connections.esxi_connection import ESXiConnection
from src.settings import Settings


def _make_esxi_connection() -> ESXiConnection:
    conn = ESXiConnection.__new__(ESXiConnection)
    conn.view_manager = MagicMock()
    return conn


def _reset_settings() -> None:
    Settings.ONLY_ON_GNS3 = False
    Settings.ONLY_ON_ESXI = False
    Settings.IS_DRY_RUN = False
    Settings.ESXI.TASK_TIMEOUT_SECONDS = 1800
    Settings.ESXI.HTTP_TIMEOUT_SECONDS = 60


@allure.title(
    "ensure_bridging_security_policy aktiviert promiscuous mode und forged transmits"
)
@allure.description(
    "Überprüft, dass ensure_bridging_security_policy UpdatePortGroup mit "
    "einer Security-Policy aufruft, die promiscuous mode, MAC changes und "
    "forged transmits aktiviert, wenn die Port-Group das noch nicht tut"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_000() -> None:
    _reset_settings()
    conn = _make_esxi_connection()

    port_group = MagicMock()
    port_group.spec.name = "PG_GNS3_TRUNK"
    port_group.spec.policy = None

    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = [port_group]
    conn._get_object_by_name = MagicMock(return_value=host_system)

    conn.ensure_bridging_security_policy("PG_GNS3_TRUNK")

    network_system = host_system.configManager.networkSystem
    network_system.UpdatePortGroup.assert_called_once()
    _, kwargs = network_system.UpdatePortGroup.call_args
    assert kwargs["pgName"] == "PG_GNS3_TRUNK"
    spec = kwargs["portgrp"]
    assert spec.policy.security.allowPromiscuous is True
    assert spec.policy.security.macChanges is True
    assert spec.policy.security.forgedTransmits is True


@allure.title(
    "ensure_bridging_security_policy ist ein No-Op, wenn bereits korrekt gesetzt"
)
@allure.description(
    "Überprüft, dass ensure_bridging_security_policy UpdatePortGroup nicht "
    "erneut aufruft, wenn die Port-Group bereits promiscuous mode, MAC "
    "changes und forged transmits akzeptiert"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_001() -> None:
    from pyVmomi import vim

    _reset_settings()
    conn = _make_esxi_connection()

    security = vim.host.NetworkPolicy.SecurityPolicy()
    security.allowPromiscuous = True
    security.macChanges = True
    security.forgedTransmits = True
    policy = vim.host.NetworkPolicy()
    policy.security = security

    port_group = MagicMock()
    port_group.spec.name = "PG_GNS3_TRUNK"
    port_group.spec.policy = policy

    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = [port_group]
    conn._get_object_by_name = MagicMock(return_value=host_system)

    conn.ensure_bridging_security_policy("PG_GNS3_TRUNK")

    host_system.configManager.networkSystem.UpdatePortGroup.assert_not_called()


@allure.title("ensure_bridging_security_policy überspringt alles im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass ensure_bridging_security_policy im Dry-Run-Modus keine "
    "ESXi-API aufruft"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_002() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    conn = _make_esxi_connection()
    conn._get_object_by_name = MagicMock()

    try:
        conn.ensure_bridging_security_policy("PG_GNS3_TRUNK")
    finally:
        _reset_settings()

    conn._get_object_by_name.assert_not_called()


@allure.title(
    "ensure_bridging_security_policy wirft einen Fehler, wenn die Port-Group nicht existiert"
)
@allure.description(
    "Überprüft, dass ensure_bridging_security_policy einen RuntimeError "
    "wirft, wenn keine Port-Group mit dem gesuchten Namen existiert"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_003() -> None:
    _reset_settings()
    conn = _make_esxi_connection()

    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = []
    conn._get_object_by_name = MagicMock(return_value=host_system)

    with pytest.raises(RuntimeError, match=r"Port group PG_GNS3_TRUNK not found"):
        conn.ensure_bridging_security_policy("PG_GNS3_TRUNK")


@allure.title("find_datastore findet ein Datastore anhand des Namens")
@allure.description(
    "Überprüft, dass find_datastore das Datastore mit passendem Namen zurückgibt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_004() -> None:
    conn = _make_esxi_connection()
    datastore = MagicMock()
    conn._get_object_by_name = MagicMock(return_value=datastore)

    assert conn.find_datastore("datastore1") is datastore


@allure.title("find_datastore wirft einen Fehler, wenn kein Datastore passt")
@allure.description(
    "Überprüft, dass find_datastore einen ValueError wirft, wenn kein "
    "Datastore mit dem gesuchten Namen existiert"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_005() -> None:
    conn = _make_esxi_connection()
    conn._get_object_by_name = MagicMock(return_value=None)

    with pytest.raises(ValueError, match=r"Datastore 'datastore1' not found"):
        conn.find_datastore("datastore1")


@allure.title("find_network findet ein Netzwerk anhand des Namens")
@allure.description(
    "Überprüft, dass find_network das Netzwerk/die Port-Group mit "
    "passendem Namen zurückgibt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_006() -> None:
    conn = _make_esxi_connection()
    network = MagicMock()
    conn._get_object_by_name = MagicMock(return_value=network)

    assert conn.find_network("PG-GNS3-TRUNK") is network


@allure.title("find_network wirft einen Fehler, wenn kein Netzwerk passt")
@allure.description(
    "Überprüft, dass find_network einen ValueError wirft, wenn kein "
    "Netzwerk/keine Port-Group mit dem gesuchten Namen existiert"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_007() -> None:
    conn = _make_esxi_connection()
    conn._get_object_by_name = MagicMock(return_value=None)

    with pytest.raises(
        ValueError, match=r"Network/port group 'PG-GNS3-TRUNK' not found"
    ):
        conn.find_network("PG-GNS3-TRUNK")


@allure.title("power_on_vm schaltet eine ausgeschaltete VM ein")
@allure.description(
    "Überprüft, dass power_on_vm PowerOnVM_Task aufruft, wenn die VM nicht "
    "bereits eingeschaltet ist"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_008() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    vm = MagicMock()
    vm.runtime.powerState = vim.VirtualMachine.PowerState.poweredOff
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    vm.PowerOnVM_Task.return_value = task

    conn.power_on_vm(vm)

    vm.PowerOnVM_Task.assert_called_once()


@allure.title("power_on_vm lässt eine bereits eingeschaltete VM unangetastet")
@allure.description(
    "Überprüft, dass power_on_vm PowerOnVM_Task nicht aufruft, wenn die VM "
    "bereits eingeschaltet ist"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_009() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    vm = MagicMock()
    vm.runtime.powerState = vim.VirtualMachine.PowerState.poweredOn

    conn.power_on_vm(vm)

    vm.PowerOnVM_Task.assert_not_called()


@allure.title("_wait_for_task wirft einen Fehler, wenn der Task fehlschlägt")
@allure.description(
    "Überprüft, dass _wait_for_task einen RuntimeError wirft, wenn der "
    "vSphere-Task im Fehlerzustand endet"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_010() -> None:
    from pyVmomi import vim

    task = MagicMock()
    task.info.state = vim.TaskInfo.State.error
    task.info.error = "boom"

    with pytest.raises(RuntimeError, match=r"vSphere task failed: boom"):
        ESXiConnection._wait_for_task(task)


@allure.title(
    "deploy_virtual_machine löst die OVA-URL auf, lässt den Host sie ziehen "
    "und schaltet die VM ein"
)
@allure.description(
    "Überprüft, dass deploy_virtual_machine im Normalbetrieb die OVA-URL "
    "über APIHandler.find_esxi_template_url auflöst, sie über "
    "PullImporter.import_ova mit den VLAN-Port-Groups in Adapter-Reihenfolge "
    "importiert und die neue VM danach taggt und einschaltet"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_011() -> None:
    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    conn = _make_esxi_connection()
    conn._ip_address = "10.20.20.202"
    conn._port = 443
    conn._username = "root"
    conn._password = "host-password"

    node = GenericNode("Ubuntu-Server", "VM", "VM1")
    interface = node.add_interface("ens160")
    interface.vlan = VirtualLan("VM1", "ens160")

    fake_vm = MagicMock()
    with (
        patch(
            "src.connections.esxi_connection.APIHandler.find_esxi_template_url",
            return_value="http://ova.example/ubuntu-server.ova",
        ) as mock_find_url,
        patch("src.pull_importer.PullImporter") as mock_importer,
        patch.object(conn, "get_vm", side_effect=AssertionError("Use imported VM")),
        patch.object(conn, "set_vm_annotation") as mock_set_annotation,
        patch.object(conn, "power_on_vm") as mock_power_on,
    ):
        mock_importer.return_value.import_ova.return_value = fake_vm
        conn.deploy_virtual_machine(node, "datastore1")

    mock_find_url.assert_called_once_with("Ubuntu-Server")
    mock_importer.assert_called_once_with(conn)
    mock_importer.return_value.import_ova.assert_called_once_with(
        "http://ova.example/ubuntu-server.ova",
        "VM1",
        "datastore1",
        [interface.vlan.name],
    )
    mock_set_annotation.assert_called_once_with(
        fake_vm, "topologybuilder-image:Ubuntu-Server"
    )
    mock_power_on.assert_called_once_with(fake_vm)


@allure.title("deploy_virtual_machine wirft RuntimeError ohne VM-Referenz vom Importer")
@allure.description(
    "Überprüft, dass deploy_virtual_machine einen RuntimeError wirft, wenn "
    "PullImporter.import_ova ohne VM-Referenz zurückkehrt"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_012() -> None:
    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    conn = _make_esxi_connection()
    conn._ip_address = "10.20.20.202"
    conn._port = 443

    node = GenericNode("Ubuntu-Server", "VM", "VM1")
    interface = node.add_interface("ens160")
    interface.vlan = VirtualLan("VM1", "ens160")

    with (
        patch(
            "src.connections.esxi_connection.APIHandler.find_esxi_template_url",
            return_value="http://ova.example/ubuntu-server.ova",
        ),
        patch("src.pull_importer.PullImporter.import_ova", return_value=None),
        pytest.raises(RuntimeError),
    ):
        conn.deploy_virtual_machine(node, "datastore1")


@allure.title("deploy_virtual_machine überspringt alles im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass deploy_virtual_machine im Dry-Run-Modus die OVA-Datei "
    "weder auflöst noch importiert"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_013() -> None:
    from src.graph.blocks.generic_node import GenericNode

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    Settings.IS_DRY_RUN = True
    conn = _make_esxi_connection()
    node = GenericNode("Ubuntu-Server", "VM", "VM1")
    node.add_interface("ens160")

    try:
        with patch(
            "src.connections.esxi_connection.APIHandler.find_esxi_template_url"
        ) as mock_find_file:
            conn.deploy_virtual_machine(node, "datastore1")
    finally:
        _reset_settings()

    mock_find_file.assert_not_called()


@allure.title(
    "find_vms_matching findet exakte Treffer und automatisch umbenannte Duplikate"
)
@allure.description(
    "Überprüft, dass find_vms_matching sowohl die exakt benannte VM als "
    "auch von ESXi bei Namenskollisionen automatisch umbenannte Duplikate "
    "(z.B. 'PC4_1', 'PC4 (1)') findet, aber keine unverwandten VMs mit "
    "ähnlichem Namen wie 'PC40' oder 'MyPC4'"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_014() -> None:
    conn = _make_esxi_connection()
    conn.content = MagicMock()

    vms = []
    for name in ["PC4", "PC4_1", "PC4 (1)", "PC40", "MyPC4", "PC5"]:
        vm = MagicMock()
        vm.name = name
        vms.append(vm)

    container_view = MagicMock()
    container_view.view = vms
    conn.view_manager.CreateContainerView.return_value = container_view

    matches = {vm.name for vm in conn.find_vms_matching("PC4")}
    assert matches == {"PC4", "PC4_1", "PC4 (1)"}


@allure.title("delete_vm fährt eine laufende VM herunter und zerstört sie danach")
@allure.description(
    "Überprüft, dass delete_vm eine laufende VM zuerst über PowerOffVM_Task "
    "herunterfährt und danach über Destroy_Task entfernt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_015() -> None:
    from pyVmomi import vim

    _reset_settings()
    conn = _make_esxi_connection()

    vm = MagicMock()
    vm.name = "PC4"
    vm.runtime.powerState = vim.VirtualMachine.PowerState.poweredOn
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    vm.PowerOffVM_Task.return_value = task
    vm.Destroy_Task.return_value = task

    conn.delete_vm(vm)

    vm.PowerOffVM_Task.assert_called_once()
    vm.Destroy_Task.assert_called_once()


@allure.title("delete_vm überspringt alles im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass delete_vm im Dry-Run-Modus weder PowerOffVM_Task noch "
    "Destroy_Task aufruft"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_016() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    conn = _make_esxi_connection()
    vm = MagicMock()
    vm.name = "PC4"

    try:
        conn.delete_vm(vm)
    finally:
        _reset_settings()

    vm.PowerOffVM_Task.assert_not_called()
    vm.Destroy_Task.assert_not_called()


@allure.title("delete_port_group löscht eine vorhandene Port-Group")
@allure.description(
    "Überprüft, dass delete_port_group eine vorhandene Port-Group über "
    "RemovePortGroup entfernt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_017() -> None:
    _reset_settings()
    conn = _make_esxi_connection()

    existing = MagicMock()
    existing.spec.name = "VM1_ens160"
    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = [existing]
    conn._get_object_by_name = MagicMock(return_value=host_system)

    conn.delete_port_group("VM1_ens160")

    host_system.configManager.networkSystem.RemovePortGroup.assert_called_once_with(
        pgName="VM1_ens160"
    )


@allure.title("delete_port_group ist ein No-Op, wenn die Port-Group nicht existiert")
@allure.description(
    "Überprüft, dass delete_port_group keine Löschanfrage sendet, wenn die "
    "Port-Group nicht existiert"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_018() -> None:
    _reset_settings()
    conn = _make_esxi_connection()

    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = []
    conn._get_object_by_name = MagicMock(return_value=host_system)

    conn.delete_port_group("VM1_ens160")

    host_system.configManager.networkSystem.RemovePortGroup.assert_not_called()


@allure.title("list_port_groups gibt Name, VLAN-ID und vSwitch jeder Port-Group zurück")
@allure.description(
    "Überprüft, dass list_port_groups für jede Port-Group auf dem "
    "konfigurierten vSwitch ein {'name', 'vlan_id', 'vswitch'} Dict "
    "zurückgibt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_019() -> None:
    conn = _make_esxi_connection()

    pg1 = MagicMock()
    pg1.spec.name = "PG-MGMT"
    pg1.spec.vlanId = 0
    pg2 = MagicMock()
    pg2.spec.name = "VM1_ens160"
    pg2.spec.vlanId = 2
    conn._get_port_groups = MagicMock(return_value=[pg1, pg2])

    result = conn.list_port_groups()

    assert result == [
        {"name": "PG-MGMT", "vlan_id": 0, "vswitch": Settings.ESXI.VIRTUAL_SWITCH},
        {"name": "VM1_ens160", "vlan_id": 2, "vswitch": Settings.ESXI.VIRTUAL_SWITCH},
    ]


@allure.title("_add_port_group ist ein No-Op, wenn die Port-Group bereits existiert")
@allure.description(
    "Überprüft, dass _add_port_group AddPortGroup nicht aufruft, wenn "
    "bereits eine Port-Group mit dem VLAN-Namen existiert - Voraussetzung "
    "dafür, dass ein incremental-Deploy auf denselben Port-Groups erneut "
    "laufen kann, ohne einen Fehler zu werfen"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_020() -> None:
    from src.graph.blocks.vlan import VirtualLan

    _reset_settings()
    conn = _make_esxi_connection()

    vlan = VirtualLan("VM1", "ens160")
    existing = MagicMock()
    existing.spec.name = "VM1_ens160"
    existing.spec.vlanId = vlan.id
    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = [existing]
    conn._get_object_by_name = MagicMock(return_value=host_system)

    conn._add_port_group(vlan)

    host_system.configManager.networkSystem.AddPortGroup.assert_not_called()


@allure.title("_add_port_group erstellt eine fehlende Port-Group")
@allure.description(
    "Überprüft, dass _add_port_group AddPortGroup aufruft, wenn noch keine "
    "Port-Group mit dem VLAN-Namen existiert"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_021() -> None:
    from src.graph.blocks.vlan import VirtualLan

    _reset_settings()
    conn = _make_esxi_connection()

    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = []
    conn._get_object_by_name = MagicMock(return_value=host_system)

    vlan = VirtualLan("VM1", "ens160")
    conn._add_port_group(vlan)

    host_system.configManager.networkSystem.AddPortGroup.assert_called_once()


@allure.title(
    "deploy_virtual_machine überspringt den OVA-Import einer bereits "
    "existierenden VM im incremental-Modus, deren Netzwerkadapter schon "
    "vollständig sind"
)
@allure.description(
    "Überprüft, dass deploy_virtual_machine im incremental-Modus die "
    "OVA-Datei weder auflöst noch importiert, wenn bereits eine VM mit dem "
    "Node-Namen existiert, und auch kein ReconfigVM_Task ausgelöst wird, "
    "wenn diese VM bereits einen Adapter für jedes Interface hat"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_022() -> None:
    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    conn = _make_esxi_connection()

    existing_vm = MagicMock()
    existing_vm.name = "VM1"
    existing_vm.config.hardware.device = []
    conn.find_vms_matching = MagicMock(return_value=[existing_vm])
    conn.get_vm_network_names = MagicMock(return_value=["VM1_ens160"])

    node = GenericNode("Ubuntu-Server", "VM", "VM1")
    interface = node.add_interface("ens160")
    interface.vlan = VirtualLan("VM1", "ens160")

    with patch(
        "src.connections.esxi_connection.APIHandler.find_esxi_template_url"
    ) as mock_find_file:
        conn.deploy_virtual_machine(node, "datastore1", incremental=True)

    mock_find_file.assert_not_called()
    existing_vm.ReconfigVM_Task.assert_not_called()


@allure.title(
    "deploy_virtual_machine hängt bei einer bereits existierenden VM im "
    "incremental-Modus einen fehlenden Netzwerkadapter nach"
)
@allure.description(
    "Real bug gefunden live: deploy_virtual_machine übersprang eine "
    "bereits existierende VM im incremental-Modus komplett, sodass ein "
    "später über den incremental add_link-Flow hinzugefügtes Interface "
    "nie tatsächlich an die VM-Hardware angeschlossen wurde - die VM "
    "hatte danach im Gast keinen einzigen funktionierenden Netzwerk-"
    "adapter, auch nach einem Reboot nicht. Überprüft, dass "
    "deploy_virtual_machine jetzt für jedes Interface ohne passenden "
    "Adapter einen vmxnet3-Adapter per ReconfigVM_Task an die richtige "
    "Port-Group anhängt, statt einfach nichts zu tun"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_052() -> None:
    from pyVmomi import vim

    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    conn = _make_esxi_connection()

    existing_vm = MagicMock()
    existing_vm.name = "VM1"
    existing_vm.config.hardware.device = []
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    existing_vm.ReconfigVM_Task.return_value = task
    conn.find_vms_matching = MagicMock(return_value=[existing_vm])
    conn.get_vm_network_names = MagicMock(return_value=[])

    node = GenericNode("Ubuntu-Server", "VM", "VM1")
    interface = node.add_interface("ens160")
    interface.vlan = VirtualLan("VM1", "ens160")

    with patch(
        "src.connections.esxi_connection.APIHandler.find_esxi_template_url"
    ) as mock_find_file:
        conn.deploy_virtual_machine(node, "datastore1", incremental=True)

    mock_find_file.assert_not_called()
    existing_vm.ReconfigVM_Task.assert_called_once()
    spec = existing_vm.ReconfigVM_Task.call_args.kwargs["spec"]
    assert len(spec.deviceChange) == 1
    change = spec.deviceChange[0]
    assert change.operation == vim.vm.device.VirtualDeviceSpec.Operation.add
    assert isinstance(change.device, vim.vm.device.VirtualVmxnet3)
    assert change.device.backing.deviceName == "VM1_ens160"


@allure.title(
    "deploy_virtual_machine wirft ValueError, wenn einem Interface einer "
    "bereits existierenden VM im incremental-Modus kein VLAN zugewiesen ist"
)
@allure.description(
    "Überprüft, dass die Netzwerkadapter-Abgleichslogik für eine bereits "
    "existierende VM denselben Fehler wirft wie der normale (nicht-"
    "incremental) Deploy-Pfad, statt das fehlende VLAN stillschweigend zu "
    "überspringen"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_053() -> None:
    from src.graph.blocks.generic_node import GenericNode

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    conn = _make_esxi_connection()

    existing_vm = MagicMock()
    existing_vm.name = "VM1"
    conn.find_vms_matching = MagicMock(return_value=[existing_vm])
    conn.get_vm_network_names = MagicMock(return_value=[])

    node = GenericNode("Ubuntu-Server", "VM", "VM1")
    node.add_interface("ens160")  # vlan left unset on purpose

    with pytest.raises(ValueError):
        conn.deploy_virtual_machine(node, "datastore1", incremental=True)

    existing_vm.ReconfigVM_Task.assert_not_called()


@allure.title("is_vm_powered_on erkennt eine eingeschaltete VM")
@allure.description(
    "Überprüft, dass is_vm_powered_on True zurückgibt, wenn "
    "vm.runtime.powerState 'poweredOn' ist"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_023() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    vm = MagicMock()
    vm.runtime.powerState = vim.VirtualMachine.PowerState.poweredOn

    assert conn.is_vm_powered_on(vm) is True


@allure.title("is_vm_powered_on erkennt eine ausgeschaltete VM")
@allure.description(
    "Überprüft, dass is_vm_powered_on False zurückgibt, wenn "
    "vm.runtime.powerState nicht 'poweredOn' ist"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_024() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    vm = MagicMock()
    vm.runtime.powerState = vim.VirtualMachine.PowerState.poweredOff

    assert conn.is_vm_powered_on(vm) is False


@allure.title("get_vm_network_names liefert die Port-Group jedes Ethernet-Adapters")
@allure.description(
    "Überprüft, dass get_vm_network_names für jedes "
    "VirtualEthernetCard-Gerät den Namen der verbundenen Port-Group "
    "zurückgibt und andere Gerätetypen überspringt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_025() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    disk = MagicMock()
    disk.__class__ = vim.vm.device.VirtualDisk
    nic = MagicMock()
    nic.__class__ = vim.vm.device.VirtualEthernetCard
    nic.backing.deviceName = "PG-GNS3-TRUNK"
    vm = MagicMock()
    vm.config.hardware.device = [disk, nic]

    assert conn.get_vm_network_names(vm) == ["PG-GNS3-TRUNK"]


@allure.title("get_all_vms liefert jede registrierte VM")
@allure.description(
    "Überprüft, dass get_all_vms alle VMs aus der ContainerView zurückgibt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_026() -> None:
    conn = _make_esxi_connection()
    conn.content = MagicMock()

    vms = [MagicMock(), MagicMock()]
    container_view = MagicMock()
    container_view.view = vms
    conn.view_manager.CreateContainerView.return_value = container_view

    assert conn.get_all_vms() == vms
    container_view.Destroy.assert_called_once()


@allure.title("find_gns3_vm findet die einzige Ubuntu-64-bit-VM mit 'gns' im Namen")
@allure.description(
    "Überprüft, dass find_gns3_vm die einzige VM zurückgibt, deren Name "
    "'gns' enthält (Groß-/Kleinschreibung wird ignoriert) und deren "
    "Gast-OS Ubuntu Linux (64-bit) ist, und andere VMs ignoriert"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_027() -> None:
    conn = _make_esxi_connection()
    conn.content = MagicMock()

    gns3_vm = MagicMock()
    gns3_vm.name = "GNS3-VM (1)"
    gns3_vm.config.guestId = "ubuntu64Guest"
    other_vm = MagicMock()
    other_vm.name = "PC4"
    other_vm.config.guestId = "ubuntu64Guest"
    container_view = MagicMock()
    container_view.view = [other_vm, gns3_vm]
    conn.view_manager.CreateContainerView.return_value = container_view

    assert conn.find_gns3_vm() is gns3_vm


@allure.title("find_gns3_vm gibt None zurück, wenn keine VM passt")
@allure.description(
    "Überprüft, dass find_gns3_vm None zurückgibt, wenn keine VM 'gns' im Namen enthält"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_028() -> None:
    conn = _make_esxi_connection()
    conn.content = MagicMock()

    other_vm = MagicMock()
    other_vm.name = "PC4"
    container_view = MagicMock()
    container_view.view = [other_vm]
    conn.view_manager.CreateContainerView.return_value = container_view

    assert conn.find_gns3_vm() is None


@allure.title("find_gns3_vm wirft einen Fehler bei mehreren passenden VMs")
@allure.description(
    "Überprüft, dass find_gns3_vm einen ValueError wirft, wenn mehr als "
    "eine Ubuntu-64-bit-VM 'gns' im Namen enthält, da dann nicht sicher "
    "geraten werden kann, welche die echte GNS3-VM ist"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_029() -> None:
    conn = _make_esxi_connection()
    conn.content = MagicMock()

    vm_a = MagicMock()
    vm_a.name = "GNS3-VM (1)"
    vm_a.config.guestId = "ubuntu64Guest"
    vm_b = MagicMock()
    vm_b.name = "GNS3-VM-backup"
    vm_b.config.guestId = "ubuntu64Guest"
    container_view = MagicMock()
    container_view.view = [vm_a, vm_b]
    conn.view_manager.CreateContainerView.return_value = container_view

    with pytest.raises(ValueError, match="Multiple VMs look like a GNS3 VM"):
        conn.find_gns3_vm()


@allure.title("set_vm_annotation setzt das Annotation-Feld über ReconfigVM_Task")
@allure.description(
    "Überprüft, dass set_vm_annotation ReconfigVM_Task mit einem ConfigSpec "
    "aufruft, dessen annotation-Feld den übergebenen Text trägt, und auf "
    "den Task wartet"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_030() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    vm = MagicMock()
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    vm.ReconfigVM_Task.return_value = task

    conn.set_vm_annotation(vm, "topologybuilder-image:Ubuntu-Server")

    vm.ReconfigVM_Task.assert_called_once()
    spec = vm.ReconfigVM_Task.call_args.kwargs["spec"]
    assert spec.annotation == "topologybuilder-image:Ubuntu-Server"


@allure.title("ensure_virtual_switch_exists erstellt eine fehlende vSwitch intern")
@allure.description(
    "Überprüft, dass ensure_virtual_switch_exists AddVirtualSwitch mit "
    "einer reinen internen Spec aufruft (kein physisches Uplink-NIC), "
    "wenn die konfigurierte vSwitch noch nicht existiert"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_033() -> None:
    _reset_settings()
    conn = _make_esxi_connection()
    conn.find_virtual_switch = MagicMock(return_value=None)

    host_system = MagicMock()
    conn._get_object_by_name = MagicMock(return_value=host_system)

    conn.ensure_virtual_switch_exists()

    network_system = host_system.configManager.networkSystem
    network_system.AddVirtualSwitch.assert_called_once()
    _, kwargs = network_system.AddVirtualSwitch.call_args
    assert kwargs["vswitchName"] == Settings.ESXI.VIRTUAL_SWITCH
    assert not hasattr(kwargs["spec"], "bridge") or kwargs["spec"].bridge is None


@allure.title("ensure_virtual_switch_exists ist ein No-Op, wenn die vSwitch existiert")
@allure.description(
    "Überprüft, dass ensure_virtual_switch_exists AddVirtualSwitch nicht "
    "aufruft, wenn die konfigurierte vSwitch bereits existiert"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_034() -> None:
    _reset_settings()
    conn = _make_esxi_connection()
    conn.find_virtual_switch = MagicMock(return_value=MagicMock())
    conn._get_object_by_name = MagicMock()

    conn.ensure_virtual_switch_exists()

    conn._get_object_by_name.assert_not_called()


@allure.title("ensure_virtual_switch_exists überspringt alles im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass ensure_virtual_switch_exists im Dry-Run-Modus keine "
    "ESXi-API aufruft, wenn die vSwitch fehlt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_035() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    conn = _make_esxi_connection()
    conn.find_virtual_switch = MagicMock(return_value=None)
    conn._get_object_by_name = MagicMock()

    try:
        conn.ensure_virtual_switch_exists()
    finally:
        _reset_settings()

    conn._get_object_by_name.assert_not_called()


@allure.title("find_biggest_datastore wählt das Datastore mit dem meisten freien Platz")
@allure.description(
    "Überprüft, dass find_biggest_datastore aus allen Datastores das mit "
    "dem größten summary.freeSpace zurückgibt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_036() -> None:
    conn = _make_esxi_connection()

    small = MagicMock()
    small.summary.freeSpace = 100 * 1024**3
    big = MagicMock()
    big.summary.freeSpace = 3000 * 1024**3
    conn.get_all_datastores = MagicMock(return_value=[small, big])

    assert conn.find_biggest_datastore() is big


@allure.title(
    "find_biggest_datastore wirft einen Fehler, wenn kein Datastore existiert"
)
@allure.description(
    "Überprüft, dass find_biggest_datastore einen ValueError wirft, wenn "
    "der Host gar kein Datastore hat"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_037() -> None:
    conn = _make_esxi_connection()
    conn._ip_address = "10.20.20.202"
    conn.get_all_datastores = MagicMock(return_value=[])

    with pytest.raises(ValueError, match="No datastore found"):
        conn.find_biggest_datastore()


@allure.title("ensure_trunk_port_group_exists erstellt eine fehlende Trunk-Port-Group")
@allure.description(
    "Überprüft, dass ensure_trunk_port_group_exists AddPortGroup mit VLAN "
    "4095 (pass-all-tags) aufruft, wenn die konfigurierte Trunk-Port-Group "
    "noch nicht existiert, und danach die Bridging-Security-Policy setzt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_038() -> None:
    _reset_settings()
    conn = _make_esxi_connection()

    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = []
    conn._get_object_by_name = MagicMock(return_value=host_system)
    conn.ensure_bridging_security_policy = MagicMock()

    conn.ensure_trunk_port_group_exists()

    network_system = host_system.configManager.networkSystem
    network_system.AddPortGroup.assert_called_once()
    spec = network_system.AddPortGroup.call_args.args[0]
    assert spec.name == Settings.ESXI.TRUNK_PORT_GROUP
    assert spec.vlanId == 4095
    conn.ensure_bridging_security_policy.assert_called_once_with(
        Settings.ESXI.TRUNK_PORT_GROUP
    )


@allure.title(
    "ensure_trunk_port_group_exists setzt nur die Policy, wenn die Trunk-Port-Group existiert"
)
@allure.description(
    "Überprüft, dass ensure_trunk_port_group_exists AddPortGroup nicht "
    "aufruft, wenn die Trunk-Port-Group bereits existiert, aber "
    "ensure_bridging_security_policy trotzdem aufruft"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_039() -> None:
    _reset_settings()
    conn = _make_esxi_connection()

    existing = MagicMock()
    existing.spec.name = Settings.ESXI.TRUNK_PORT_GROUP
    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = [existing]
    conn._get_object_by_name = MagicMock(return_value=host_system)
    conn.ensure_bridging_security_policy = MagicMock()

    conn.ensure_trunk_port_group_exists()

    host_system.configManager.networkSystem.AddPortGroup.assert_not_called()
    conn.ensure_bridging_security_policy.assert_called_once_with(
        Settings.ESXI.TRUNK_PORT_GROUP
    )


@allure.title("find_vm_nic_mac_by_port_group findet die MAC des richtigen Adapters")
@allure.description(
    "Überprüft, dass find_vm_nic_mac_by_port_group die MAC-Adresse des "
    "Ethernet-Adapters zurückgibt, der mit der gesuchten Port-Group "
    "verbunden ist, und andere Adapter/Gerätetypen ignoriert"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_040() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    disk = MagicMock()
    disk.__class__ = vim.vm.device.VirtualDisk
    other_nic = MagicMock()
    other_nic.__class__ = vim.vm.device.VirtualEthernetCard
    other_nic.backing.deviceName = "PG-MGMT"
    other_nic.macAddress = "00:0c:29:00:00:01"
    trunk_nic = MagicMock()
    trunk_nic.__class__ = vim.vm.device.VirtualEthernetCard
    trunk_nic.backing.deviceName = "PG-GNS3-TRUNK"
    trunk_nic.macAddress = "00:0c:29:00:00:02"
    vm = MagicMock()
    vm.config.hardware.device = [disk, other_nic, trunk_nic]

    assert (
        conn.find_vm_nic_mac_by_port_group(vm, "PG-GNS3-TRUNK") == "00:0c:29:00:00:02"
    )


@allure.title("find_vm_nic_mac_by_port_group gibt None zurück, wenn kein Adapter passt")
@allure.description(
    "Überprüft, dass find_vm_nic_mac_by_port_group None zurückgibt, wenn "
    "kein Ethernet-Adapter mit der gesuchten Port-Group verbunden ist"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_041() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    nic = MagicMock()
    nic.__class__ = vim.vm.device.VirtualEthernetCard
    nic.backing.deviceName = "PG-MGMT"
    vm = MagicMock()
    vm.config.hardware.device = [nic]

    assert conn.find_vm_nic_mac_by_port_group(vm, "PG-GNS3-TRUNK") is None


@allure.title("initialize_virtual_switch dedupliziert geteilte VLAN-Objekte")
@allure.description(
    "Überprüft, dass initialize_virtual_switch _add_port_group nur einmal "
    "pro eindeutiger VLAN-ID aufruft - ein direkter ESXi-zu-ESXi-Link teilt "
    "sich dasselbe VirtualLan-Objekt zwischen beiden Interfaces (siehe "
    "Graph._assign_vlans), und ohne diese Deduplizierung würde ein Dry-Run "
    "dieselbe 'would add portgroup'-Zeile zweimal ausgeben"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_042() -> None:
    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    conn = _make_esxi_connection()
    conn._add_port_group = MagicMock()
    conn.ensure_trunk_port_group_exists = MagicMock()

    node_a = GenericNode("Ubuntu-Server", "VM", "VM_A")
    interface_a = node_a.add_interface("ens160")
    shared_vlan = VirtualLan("VM_A", "ens160")
    interface_a.vlan = shared_vlan

    node_b = GenericNode("Ubuntu-Server", "VM", "VM_B")
    interface_b = node_b.add_interface("ens160")
    interface_b.vlan = shared_vlan

    graph = MagicMock()
    graph.nodes = {"VM_A": node_a, "VM_B": node_b}

    conn.initialize_virtual_switch(graph)

    conn._add_port_group.assert_called_once_with(shared_vlan)


@allure.title(
    "reset_virtual_switch schützt Trunk-, Ignore- und reservierte Port-Groups"
)
@allure.description(
    "Überprüft, dass reset_virtual_switch (via _remove_port_groups) den "
    "konfigurierten Trunk-Port-Group, alles in IGNORE_PORT_GROUPS und "
    "ESXis eigene reservierte Port-Groups (RESERVED_PORT_GROUPS) niemals "
    "löscht, aber jede andere Port-Group entfernt - deckt die real "
    "gefundene Regression ab, bei der ein falsch benannter Trunk-Port-"
    "Group nicht vor der Löschung geschützt war"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_043() -> None:
    _reset_settings()
    original_trunk = Settings.ESXI.TRUNK_PORT_GROUP
    original_ignore = Settings.ESXI.IGNORE_PORT_GROUPS
    original_reserved = Settings.ESXI.RESERVED_PORT_GROUPS
    try:
        Settings.ESXI.TRUNK_PORT_GROUP = "PG-GNS3-TRUNK"
        Settings.ESXI.IGNORE_PORT_GROUPS = {"PG-MGMT"}

        conn = _make_esxi_connection()

        def _pg(name: str) -> MagicMock:
            pg = MagicMock()
            pg.spec.name = name
            return pg

        port_groups = [
            _pg("PG-GNS3-TRUNK"),  # configured trunk group - protected
            _pg("PG-MGMT"),  # explicitly ignored - protected
            _pg("VM Network"),  # ESXi built-in - always protected
            _pg("Management Network"),  # ESXi built-in - always protected
            _pg("PG-VLAN-10"),  # a topology port group - should be removed
        ]
        conn._get_port_groups = MagicMock(return_value=port_groups)
        conn._remove_port_group = MagicMock()

        conn.reset_virtual_switch()

        conn._remove_port_group.assert_called_once_with("PG-VLAN-10")
    finally:
        Settings.ESXI.TRUNK_PORT_GROUP = original_trunk
        Settings.ESXI.IGNORE_PORT_GROUPS = original_ignore
        Settings.ESXI.RESERVED_PORT_GROUPS = original_reserved


@allure.title("reset_vm setzt eine laufende VM über ResetVM_Task zurück")
@allure.description(
    "Überprüft, dass reset_vm bei einer laufenden VM ResetVM_Task aufruft"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_044() -> None:
    from pyVmomi import vim

    _reset_settings()
    conn = _make_esxi_connection()

    vm = MagicMock()
    vm.runtime.powerState = vim.VirtualMachine.PowerState.poweredOn
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    vm.ResetVM_Task.return_value = task

    conn.reset_vm(vm)

    vm.ResetVM_Task.assert_called_once()


@allure.title("reset_vm tut nichts, wenn die VM bereits ausgeschaltet ist")
@allure.description(
    "Überprüft, dass reset_vm ResetVM_Task nicht aufruft, wenn die VM "
    "bereits ausgeschaltet ist - ein Reset ergibt in diesem Zustand keinen Sinn"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_045() -> None:
    from pyVmomi import vim

    _reset_settings()
    conn = _make_esxi_connection()

    vm = MagicMock()
    vm.runtime.powerState = vim.VirtualMachine.PowerState.poweredOff

    conn.reset_vm(vm)

    vm.ResetVM_Task.assert_not_called()


@allure.title(
    "_call_with_reconnect reconnected und wiederholt fn() einmal nach einem transienten Fehler"
)
@allure.description(
    "Überprüft, dass _call_with_reconnect nach einem ersten fehlgeschlagenen "
    "Aufruf mit einem transienten Verbindungsfehler (z.B. ConnectionError) "
    "_reconnect() aufruft und fn() genau einmal erneut versucht - simuliert "
    "das reale, mehrfach beobachtete Problem einer über die Zeit ungültig "
    "gewordenen pyvmomi/SOAP-Session"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_046() -> None:
    conn = _make_esxi_connection()
    conn._reconnect = MagicMock()
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("Remote end closed connection without response")
        return "ok"

    result = conn._call_with_reconnect(flaky)

    assert result == "ok"
    assert calls["n"] == 2
    conn._reconnect.assert_called_once()


@allure.title(
    "_call_with_reconnect gibt den zweiten Fehler weiter, wenn auch der Retry fehlschlägt"
)
@allure.description(
    "Überprüft, dass _call_with_reconnect nicht endlos wiederholt - schlägt "
    "fn() auch nach dem einmaligen Reconnect erneut fehl, wird dieser zweite "
    "Fehler unverändert weitergegeben statt verschluckt"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_047() -> None:
    conn = _make_esxi_connection()
    conn._reconnect = MagicMock()

    def always_fails():
        raise ConnectionError("still broken")

    with pytest.raises(ConnectionError, match="still broken"):
        conn._call_with_reconnect(always_fails)

    conn._reconnect.assert_called_once()


@allure.title(
    "_call_with_reconnect reconnected nicht, wenn fn() sofort erfolgreich ist"
)
@allure.description(
    "Überprüft, dass _call_with_reconnect _reconnect() nicht aufruft, wenn "
    "der erste Aufruf von fn() bereits erfolgreich ist - der Normalfall bei "
    "einer gesunden Session"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_048() -> None:
    conn = _make_esxi_connection()
    conn._reconnect = MagicMock()

    result = conn._call_with_reconnect(lambda: "fine")

    assert result == "fine"
    conn._reconnect.assert_not_called()


@allure.title(
    "_reconnect baut die Session neu auf und aktualisiert content/view_manager"
)
@allure.description(
    "Überprüft, dass _reconnect() connect() erneut aufruft und die daraus "
    "abgeleiteten content- und view_manager-Handles auf die frische Session "
    "aktualisiert, statt die veralteten Handles der alten Session zu behalten"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_049() -> None:
    conn = _make_esxi_connection()
    conn._ip_address = "10.20.20.202"

    new_instance = MagicMock()
    new_content = MagicMock()
    new_content.viewManager = MagicMock()
    new_instance.RetrieveContent.return_value = new_content
    conn.connect = MagicMock(return_value=new_instance)

    conn._reconnect()

    conn.connect.assert_called_once()
    assert conn._connection is new_instance
    assert conn.content is new_content
    assert conn.view_manager is new_content.viewManager


@allure.title(
    "_reconnect wirft RuntimeError, wenn die frische Session keinen ViewManager hat"
)
@allure.description(
    "Überprüft, dass _reconnect() einen RuntimeError wirft, wenn die neu "
    "aufgebaute Session keinen ViewManager liefert - dieselbe Prüfung, die "
    "__init__ bereits beim allerersten Verbindungsaufbau macht"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_050() -> None:
    conn = _make_esxi_connection()
    conn._ip_address = "10.20.20.202"

    new_instance = MagicMock()
    new_content = MagicMock()
    new_content.viewManager = None
    new_instance.RetrieveContent.return_value = new_content
    conn.connect = MagicMock(return_value=new_instance)

    with pytest.raises(RuntimeError, match="ViewManager"):
        conn._reconnect()


@allure.title(
    "_get_object_by_name reconnected und findet das Objekt trotzdem, wenn die erste CreateContainerView stale war"
)
@allure.description(
    "End-to-end-Test des realen, in Produktion beobachteten Fehlers: "
    "CreateContainerView schlägt beim ersten Versuch mit vmodl.RuntimeFault "
    "fehl (abgelaufene Session), _get_object_by_name reconnected über "
    "_call_with_reconnect und findet das gesuchte Objekt beim zweiten "
    "Versuch trotzdem - kein RuntimeError mehr für eine bloß veraltete "
    "Session"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_051() -> None:
    from pyVmomi import vim, vmodl

    conn = _make_esxi_connection()
    conn.content = MagicMock()
    conn._reconnect = MagicMock()

    node = MagicMock()
    node.name = "dw"
    good_view = MagicMock()
    good_view.view = [node]

    conn.view_manager.CreateContainerView.side_effect = [
        vmodl.RuntimeFault(),
        good_view,
    ]

    result = conn._get_object_by_name(vim.VirtualMachine, "dw")

    assert result is node
    conn._reconnect.assert_called_once()


@allure.title("rename_vm benennt die VM über Rename_Task um")
@allure.description(
    "Überprüft, dass rename_vm Rename_Task mit dem neuen Namen aufruft "
    "und auf dessen Abschluss wartet"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_058() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    vm = MagicMock()
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    vm.Rename_Task.return_value = task

    conn.rename_vm(vm, "GNS3-backup-20260924120000")

    vm.Rename_Task.assert_called_once_with(newName="GNS3-backup-20260924120000")


@allure.title("get_vm_mac_address liefert die MAC des ersten Ethernet-Adapters")
@allure.description(
    "Überprüft, dass get_vm_mac_address die MAC-Adresse des ersten "
    "VirtualEthernetCard-Geräts zurückgibt und andere Gerätetypen "
    "überspringt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_059() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    disk = MagicMock()
    disk.__class__ = vim.vm.device.VirtualDisk
    nic = MagicMock()
    nic.__class__ = vim.vm.device.VirtualEthernetCard
    nic.macAddress = "00:11:22:33:44:55"
    vm = MagicMock()
    vm.config.hardware.device = [disk, nic]

    assert conn.get_vm_mac_address(vm) == "00:11:22:33:44:55"


@allure.title("get_vm_mac_address liefert None ohne Ethernet-Adapter")
@allure.description(
    "Überprüft, dass get_vm_mac_address None zurückgibt, wenn die VM "
    "kein VirtualEthernetCard-Gerät hat"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_054() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    disk = MagicMock()
    disk.__class__ = vim.vm.device.VirtualDisk
    vm = MagicMock()
    vm.config.hardware.device = [disk]

    assert conn.get_vm_mac_address(vm) is None


@allure.title("set_vm_mac_address setzt eine feste MAC über ReconfigVM_Task")
@allure.description(
    "Überprüft, dass set_vm_mac_address die MAC-Adresse des ersten "
    "Ethernet-Adapters auf einen manuellen, festen Wert setzt und "
    "ReconfigVM_Task aufruft"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_055() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    nic = MagicMock()
    nic.__class__ = vim.vm.device.VirtualEthernetCard
    vm = MagicMock()
    vm.config.hardware.device = [nic]
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    vm.ReconfigVM_Task.return_value = task

    conn.set_vm_mac_address(vm, "00:11:22:33:44:55")

    assert nic.macAddress == "00:11:22:33:44:55"
    assert nic.addressType == "manual"
    vm.ReconfigVM_Task.assert_called_once()
    _, kwargs = vm.ReconfigVM_Task.call_args
    assert kwargs["spec"].deviceChange[0].device is nic


@allure.title("set_vm_mac_address wirft einen Fehler ohne Ethernet-Adapter")
@allure.description(
    "Überprüft, dass set_vm_mac_address einen ValueError wirft, wenn "
    "die VM kein VirtualEthernetCard-Gerät hat, auf dem eine MAC "
    "gesetzt werden könnte"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_056() -> None:
    conn = _make_esxi_connection()
    vm = MagicMock()
    vm.config.hardware.device = []

    with pytest.raises(ValueError, match="no network adapter"):
        conn.set_vm_mac_address(vm, "00:11:22:33:44:55")


@allure.title("set_vm_resources setzt vCPUs und RAM über ReconfigVM_Task")
@allure.description(
    "Überprüft, dass set_vm_resources die Anzahl der vCPUs und den "
    "Arbeitsspeicher in einer ConfigSpec an ReconfigVM_Task übergibt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_063() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    vm = MagicMock()
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    vm.ReconfigVM_Task.return_value = task

    conn.set_vm_resources(vm, 4, 8192)

    _, kwargs = vm.ReconfigVM_Task.call_args
    assert kwargs["spec"].numCPUs == 4
    assert kwargs["spec"].memoryMB == 8192


@allure.title(
    "add_vm_network_adapters fügt für jeden Netzwerknamen einen Adapter hinzu"
)
@allure.description(
    "Überprüft, dass add_vm_network_adapters einen ReconfigVM_Task mit "
    "einem neuen VirtualVmxnet3-Gerät pro gegebenem Port-Group-Namen "
    "aufruft, verbunden mit dem jeweils passenden Netzwerk"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_057() -> None:
    from pyVmomi import vim

    conn = _make_esxi_connection()
    vm = MagicMock()
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    vm.ReconfigVM_Task.return_value = task
    network = MagicMock()
    network.__class__ = vim.Network
    conn.find_network = MagicMock(return_value=network)

    conn.add_vm_network_adapters(vm, ["PG-MGMT", "PG_GNS3_TRUNK"])

    vm.ReconfigVM_Task.assert_called_once()
    _, kwargs = vm.ReconfigVM_Task.call_args
    device_changes = kwargs["spec"].deviceChange
    assert len(device_changes) == 2
    for change in device_changes:
        assert isinstance(change.device, vim.vm.device.VirtualVmxnet3)
        assert change.operation == vim.vm.device.VirtualDeviceSpec.Operation.add
    assert conn.find_network.call_args_list == [
        (("PG-MGMT",),),
        (("PG_GNS3_TRUNK",),),
    ]


@allure.title("find_gns3_vm findet eine VM wie 'GNS-VM-1' ohne '3' im Namen")
@allure.description(
    "Überprüft, dass find_gns3_vm eine echte VM mit dem Namen 'GNS-VM-1' "
    "findet - der Name enthält 'gns', aber nicht 'gns3'"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_060() -> None:
    conn = _make_esxi_connection()
    conn.content = MagicMock()

    gns3_vm = MagicMock()
    gns3_vm.name = "GNS-VM-1"
    gns3_vm.config.guestId = "ubuntu64Guest"
    container_view = MagicMock()
    container_view.view = [gns3_vm]
    conn.view_manager.CreateContainerView.return_value = container_view

    assert conn.find_gns3_vm() is gns3_vm


@allure.title(
    "find_gns3_vm ignoriert VMs mit 'gns' im Namen, die kein Ubuntu 64-bit sind"
)
@allure.description(
    "Überprüft, dass find_gns3_vm eine VM mit passendem Namen, aber einem "
    "anderen Gast-OS (oder gar keiner lesbaren Konfiguration), nicht als "
    "GNS3-VM behandelt"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_061() -> None:
    conn = _make_esxi_connection()
    conn.content = MagicMock()

    wrong_os = MagicMock()
    wrong_os.name = "GNS-Windows"
    wrong_os.config.guestId = "windows9Server64Guest"
    unreadable = MagicMock()
    unreadable.name = "GNS-orphaned"
    unreadable.config = None
    container_view = MagicMock()
    container_view.view = [wrong_os, unreadable]
    conn.view_manager.CreateContainerView.return_value = container_view

    assert conn.find_gns3_vm() is None


@allure.title("find_gns3_vm ignoriert das Backup einer neu deployten GNS3-VM")
@allure.description(
    "Überprüft, dass find_gns3_vm das nach einem GNS3-VM-Redeploy "
    "zurückbleibende Backup ('<name>-backup-<Zeitstempel>') nicht als "
    "zweiten Treffer zählt, sondern nur die echte VM zurückgibt, statt "
    "einen ValueError zu werfen"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_062() -> None:
    conn = _make_esxi_connection()
    conn.content = MagicMock()

    live = MagicMock()
    live.name = "GNS-VM-1"
    live.config.guestId = "ubuntu64Guest"
    backup = MagicMock()
    backup.name = "GNS-VM-1-backup-20260929150338"
    backup.config.guestId = "ubuntu64Guest"
    container_view = MagicMock()
    container_view.view = [backup, live]
    conn.view_manager.CreateContainerView.return_value = container_view

    assert conn.find_gns3_vm() is live


def _autostart_vm(defaults_enabled: bool) -> tuple[MagicMock, MagicMock]:
    vm = MagicMock()
    vm.name = "GNS-VM-1"
    manager = vm.runtime.host.configManager.autoStartManager
    manager.config.defaults.enabled = defaults_enabled
    manager.config.defaults.startDelay = 120
    manager.config.defaults.stopDelay = 120
    manager.config.defaults.waitForHeartbeat = False
    manager.config.defaults.stopAction = "powerOff"
    return vm, manager


@allure.title("set_vm_autostart lässt die VM mit dem ESXi-Host starten")
@allure.description(
    "Überprüft, dass set_vm_autostart(enabled=True) die VM als erste per powerOn "
    "mit dem Host starten lässt und den Autostart des Hosts einschaltet, wenn er "
    "aus war, ohne dessen Verzögerungen zu ändern"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_067() -> None:
    conn = _make_esxi_connection()
    vm, manager = _autostart_vm(defaults_enabled=False)

    with patch("src.connections.esxi_connection.vim") as fake_vim:
        conn.set_vm_autostart(vm, True)

    autostart = fake_vim.host.AutoStartManager
    defaults_kwargs = autostart.SystemDefaults.call_args.kwargs
    assert defaults_kwargs["enabled"] is True
    assert (defaults_kwargs["startDelay"], defaults_kwargs["stopDelay"]) == (120, 120)
    info_kwargs = autostart.AutoPowerInfo.call_args.kwargs
    assert info_kwargs["key"] is vm
    assert (
        info_kwargs["startAction"],
        info_kwargs["startOrder"],
        info_kwargs["stopAction"],
    ) == ("powerOn", 1, "guestShutdown")
    spec = autostart.Config.return_value
    assert spec.defaults is autostart.SystemDefaults.return_value
    assert spec.powerInfo == [autostart.AutoPowerInfo.return_value]
    manager.ReconfigureAutostart.assert_called_once_with(spec)


@allure.title(
    "set_vm_autostart lässt die Host-Einstellung in Ruhe, wenn sie schon an ist"
)
@allure.description(
    "Überprüft, dass set_vm_autostart(enabled=True) die Standardwerte des Hosts "
    "nicht neu schreibt, wenn sein Autostart schon eingeschaltet ist"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_068() -> None:
    conn = _make_esxi_connection()
    vm, manager = _autostart_vm(defaults_enabled=True)

    with patch("src.connections.esxi_connection.vim") as fake_vim:
        conn.set_vm_autostart(vm, True)

    fake_vim.host.AutoStartManager.SystemDefaults.assert_not_called()
    manager.ReconfigureAutostart.assert_called_once()


@allure.title("set_vm_autostart nimmt der VM den Autostart wieder weg")
@allure.description(
    "Überprüft, dass set_vm_autostart(enabled=False) die VM auf startAction 'none' "
    "setzt, damit z. B. ein Backup nicht neben der neuen VM startet"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_069() -> None:
    conn = _make_esxi_connection()
    vm, manager = _autostart_vm(defaults_enabled=True)

    with patch("src.connections.esxi_connection.vim") as fake_vim:
        conn.set_vm_autostart(vm, False)

    info_kwargs = fake_vim.host.AutoStartManager.AutoPowerInfo.call_args.kwargs
    assert info_kwargs["startAction"] == "none"
    manager.ReconfigureAutostart.assert_called_once()


@allure.title("set_vm_autostart wirft einen Fehler, wenn die VM auf keinem Host liegt")
@allure.description(
    "Überprüft, dass set_vm_autostart eine RuntimeError wirft, wenn die VM keinem "
    "Host zugeordnet ist"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_070() -> None:
    conn = _make_esxi_connection()
    vm = MagicMock()
    vm.runtime.host = None

    with pytest.raises(RuntimeError):
        conn.set_vm_autostart(vm, True)


@allure.title(
    "_wait_for_task wirft TimeoutError, wenn der Task nie success/error erreicht"
)
@allure.description(
    "Überprüft, dass _wait_for_task aufgibt, sobald Settings.ESXI."
    "TASK_TIMEOUT_SECONDS überschritten ist, statt für immer auf einen "
    "serverseitig feststeckenden Task zu warten (live beobachtet: ein "
    "gelöschter MT1 wurde nie neu angelegt, weil genau diese Schleife "
    "stundenlang blockierte)"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_071() -> None:
    from pyVmomi import vim

    _reset_settings()
    Settings.ESXI.TASK_TIMEOUT_SECONDS = 10

    task = MagicMock()
    task.info.state = vim.TaskInfo.State.running

    with (
        patch("src.connections.esxi_connection.time.sleep"),
        patch("src.connections.esxi_connection.time.monotonic", side_effect=[0, 11]),
        pytest.raises(TimeoutError, match=r"did not finish within 10s"),
    ):
        ESXiConnection._wait_for_task(task)


@allure.title("connect übergibt Settings.ESXI.HTTP_TIMEOUT_SECONDS an SmartConnect")
@allure.description(
    "Überprüft, dass connect() den konfigurierten Socket-Timeout an "
    "SmartConnect weiterreicht, statt sich auf pyVmomis eigenen Default "
    "(kein Timeout) zu verlassen - sonst kann ein einzelner vSphere-Aufruf "
    "bei einer still gestorbenen Verbindung für immer blockieren"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_072() -> None:
    _reset_settings()
    Settings.ESXI.HTTP_TIMEOUT_SECONDS = 42

    conn = ESXiConnection.__new__(ESXiConnection)
    conn._ip_address = "10.20.20.202"
    conn._port = 443
    conn._username = "root"
    conn._password = "secret"

    with patch("src.connections.esxi_connection.SmartConnect") as smart_connect:
        conn.connect()

    assert smart_connect.call_args.kwargs["httpConnectionTimeout"] == 42


@allure.title("Pro ESXi-Host gilt ein gemeinsames Limit für gleichzeitige OVA-Importe")
@allure.description(
    "Zwei Verbindungen zum selben Host teilen sich dieselben Slots, ein anderer Host hat eigene; die Zahl der Slots ist "
    "OVA_DEPLOY_PARALLEL begrenzt auf 1 bis 8"
)
@allure.tag("positiv-test", "esxi-connection", "parallel")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_parallel_001() -> None:
    from src.connections import esxi_connection as module

    module._HOST_DEPLOY_SLOTS.clear()
    Settings.API.OVA_DEPLOY_PARALLEL = 2
    try:
        slots = module._deploy_slots(("10.0.0.1", 443))
        assert module._deploy_slots(("10.0.0.1", 443)) is slots
        assert module._deploy_slots(("10.0.0.2", 443)) is not slots
        assert slots.acquire(blocking=False) and slots.acquire(blocking=False)
        assert not slots.acquire(blocking=False)  # the third import has to wait
    finally:
        module._HOST_DEPLOY_SLOTS.clear()
        Settings.API.OVA_DEPLOY_PARALLEL = 2


@allure.title("Die pyvmomi-Sperre ist während des OVA-Uploads frei")
@allure.description(
    "Der lange Upload (ein HTTP-Request an den Deploy-Dienst) läuft ohne die gemeinsame pyvmomi-Sperre, sonst gäbe es keine "
    "Parallelität; Annotation und Einschalten laufen danach unter der Sperre"
)
@allure.tag("positiv-test", "esxi-connection", "parallel")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_parallel_002() -> None:
    import threading

    from src.connections import esxi_connection as module
    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    module._HOST_DEPLOY_SLOTS.clear()
    conn = _make_esxi_connection()
    conn._ip_address = "10.20.20.202"
    conn._port = 443
    conn._username = "root"
    conn._password = "pw"
    node = GenericNode("Ubuntu-Server", "VM", "VM1")
    interface = node.add_interface("ens160")
    interface.vlan = VirtualLan("VM1", "ens160")

    in_upload = threading.Event()
    release = threading.Event()
    lock_free_during_upload: list[bool] = []

    def blocking_upload(*args, **kwargs):
        in_upload.set()
        # another thread must be able to take the pyvmomi lock while this upload runs
        free = []

        def try_lock():
            got = module._PYVMOMI_LOCK.acquire(blocking=False)
            free.append(got)
            if got:
                module._PYVMOMI_LOCK.release()

        probe = threading.Thread(target=try_lock)
        probe.start()
        probe.join()
        lock_free_during_upload.extend(free)
        release.wait(5)
        return fake_vm

    fake_vm = MagicMock()
    with (
        patch(
            "src.connections.esxi_connection.APIHandler.find_esxi_template_url",
            return_value="http://ova.example/ubuntu-server.ova",
        ),
        patch(
            "src.pull_importer.PullImporter.import_ova",
            side_effect=blocking_upload,
        ),
        patch.object(conn, "get_vm", return_value=fake_vm),
        patch.object(conn, "set_vm_annotation"),
        patch.object(conn, "power_on_vm"),
    ):
        worker = threading.Thread(
            target=conn.deploy_virtual_machine, args=(node, "datastore1")
        )
        worker.start()
        assert in_upload.wait(5)
        release.set()
        worker.join(5)

    module._HOST_DEPLOY_SLOTS.clear()
    assert lock_free_during_upload == [True]


def _host_with_port_groups(*groups: tuple[str, int]) -> MagicMock:
    existing = []
    for name, vlan_id in groups:
        port_group = MagicMock()
        port_group.spec.name = name
        port_group.spec.vlanId = vlan_id
        existing.append(port_group)
    host_system = MagicMock()
    host_system.configManager.networkSystem.networkInfo.portgroup = existing
    return host_system


@allure.title(
    "_ensure_port_group meldet eine bestehende Port-Group mit anderer VLAN-Id"
)
@allure.description(
    "Design 10.3, H1: eine bestehende Port-Group mit anderer Id wurde still übernommen, der Link lag auf "
    "dem falschen VLAN. Jetzt: RuntimeError mit beiden Ids, nichts wird angelegt oder geändert."
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_073() -> None:
    _reset_settings()
    conn = _make_esxi_connection()
    host_system = _host_with_port_groups(("PC2_eth0", 3))
    conn._get_object_by_name = MagicMock(return_value=host_system)

    with pytest.raises(RuntimeError, match=r"PC2_eth0.*VLAN id 3.*VLAN id 4"):
        conn._ensure_port_group("PC2_eth0", 4)

    network_system = host_system.configManager.networkSystem
    network_system.AddPortGroup.assert_not_called()
    network_system.UpdatePortGroup.assert_not_called()


@allure.title("_ensure_port_group mit fix_vlan setzt die erwartete VLAN-Id")
@allure.description(
    "Mit der Reparatur-Option wird die bestehende Port-Group mit der erwarteten Id neu getaggt, "
    "ihre übrige Spec (Policy, vSwitch) bleibt, es wird keine zweite angelegt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_074() -> None:
    _reset_settings()
    conn = _make_esxi_connection()
    host_system = _host_with_port_groups(("PC2_eth0", 3))
    conn._get_object_by_name = MagicMock(return_value=host_system)

    conn._ensure_port_group("PC2_eth0", 4, fix_vlan=True)

    network_system = host_system.configManager.networkSystem
    network_system.AddPortGroup.assert_not_called()
    network_system.UpdatePortGroup.assert_called_once()
    kwargs = network_system.UpdatePortGroup.call_args.kwargs
    assert kwargs["pgName"] == "PC2_eth0"
    assert kwargs["portgrp"].vlanId == 4


@allure.title("_ensure_port_group lässt eine Port-Group mit passender Id unangetastet")
@allure.description("Gleiche Id: kein Fehler, kein Add, kein Update (wie bisher)")
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_075() -> None:
    _reset_settings()
    conn = _make_esxi_connection()
    host_system = _host_with_port_groups(("PC2_eth0", 4))
    conn._get_object_by_name = MagicMock(return_value=host_system)

    conn._ensure_port_group("PC2_eth0", 4)
    conn._ensure_port_group("PC2_eth0", 4, fix_vlan=True)

    network_system = host_system.configManager.networkSystem
    network_system.AddPortGroup.assert_not_called()
    network_system.UpdatePortGroup.assert_not_called()


@allure.title(
    "ensure_trunk_port_group_exists bricht bei abweichender Trunk-Id nicht ab"
)
@allure.description(
    "Die Trunk-Port-Group hängt nicht von der Topologie ab; eine abweichende Id war bisher kein Fehler "
    "und bleibt es (nur eine Warnung), damit bestehende Deploys weiterlaufen"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_076() -> None:
    _reset_settings()
    conn = _make_esxi_connection()
    host_system = _host_with_port_groups((Settings.ESXI.TRUNK_PORT_GROUP, 0))
    conn._get_object_by_name = MagicMock(return_value=host_system)
    conn.ensure_bridging_security_policy = MagicMock()

    conn.ensure_trunk_port_group_exists()

    host_system.configManager.networkSystem.AddPortGroup.assert_not_called()
    conn.ensure_bridging_security_policy.assert_called_once()


@allure.title("set_port_group_vlan_id meldet eine fehlende Port-Group lesbar")
@allure.description(
    "Eine nicht vorhandene Port-Group kann nicht neu getaggt werden: RuntimeError"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_077() -> None:
    _reset_settings()
    conn = _make_esxi_connection()
    host_system = _host_with_port_groups()
    conn._get_object_by_name = MagicMock(return_value=host_system)

    with pytest.raises(RuntimeError, match="not found"):
        conn.set_port_group_vlan_id("PC9_eth0", 7)

    host_system.configManager.networkSystem.UpdatePortGroup.assert_not_called()


def _row(name, annotation="topologybuilder-image:Rocky 9.2", power="poweredOn"):
    from src.connections.esxi_connection import VmRow

    return VmRow(
        vm=MagicMock(name=f"vm-{name}"),
        name=name,
        power_state=power,
        annotation=annotation,
    )


@allure.title("get_vm bevorzugt den exakten Namen vor nummerierten VMs")
@allure.feature("esxi_connection")
def esxi_connection_078() -> None:
    conn = _make_esxi_connection()
    exact = _row("PC4", annotation=None)
    conn.vm_table = MagicMock(return_value=[_row("PC4 (1)"), exact])

    assert conn.get_vm("PC4") is exact.vm
    conn.vm_table.assert_called_once()


@allure.title("get_vm findet eindeutig nummerierte, verwaltete VMs")
@allure.feature("esxi_connection")
@pytest.mark.parametrize("alias", ["PC4 (10)", "PC4_1", "PC4 2"])
def esxi_connection_079(alias: str) -> None:
    conn = _make_esxi_connection()
    managed = _row(alias)
    conn.vm_table = MagicMock(return_value=[managed, _row("PC40")])

    assert conn.get_vm("PC4") is managed.vm


@allure.title("get_vm übernimmt keine fremden oder unlesbaren nummerierten VMs")
@allure.feature("esxi_connection")
@pytest.mark.parametrize("annotation", [None, "", "someone else's VM"])
def esxi_connection_080(annotation: str | None) -> None:
    conn = _make_esxi_connection()
    conn.vm_table = MagicMock(return_value=[_row("PC4 (1)", annotation=annotation)])

    assert conn.get_vm("PC4") is None


@allure.title("get_vm verweigert eine mehrdeutige Zuordnung nummerierter VMs")
@allure.feature("esxi_connection")
def esxi_connection_081() -> None:
    conn = _make_esxi_connection()
    conn.vm_table = MagicMock(return_value=[_row("PC4 (1)"), _row("PC4 (10)")])

    with pytest.raises(RuntimeError, match="Multiple managed ESXi VMs match 'PC4'"):
        conn.get_vm("PC4")


def _property_result(rows, token=None):
    """A RetrievePropertiesEx answer as pyVmomi returns it: objects with a propSet of name/val pairs."""
    objects = []
    for vm, props in rows:
        content = MagicMock()
        content.obj = vm
        content.propSet = [MagicMock(val=val) for val in props.values()]
        for prop, name in zip(content.propSet, props, strict=True):
            prop.name = name
        objects.append(content)
    result = MagicMock()
    result.objects = objects
    result.token = token
    return result


@allure.title(
    "vm_table liest Name, Power-State und Annotation aller VMs in einer Abfrage, auch über Folgeseiten"
)
@allure.description(
    "F56: get_vm las vm.name je VM einzeln (ein Round-Trip pro VM, zweimal je Suche). vm_table holt alles mit einem "
    "RetrievePropertiesEx (plus Folgeseiten über das Token) und zerstört die ContainerView danach."
)
@allure.feature("esxi_connection")
def esxi_connection_090() -> None:
    conn = _make_esxi_connection()
    conn.content = MagicMock()
    vm_a, vm_b, vm_c = MagicMock(), MagicMock(), MagicMock()
    collector = conn.content.propertyCollector
    collector.RetrievePropertiesEx.return_value = _property_result(
        [
            (
                vm_a,
                {
                    "name": "PC4 (10)",
                    "runtime.powerState": "poweredOn",
                    "config.annotation": "topologybuilder-image:x",
                },
            ),
            (vm_b, {"name": "gns3vm", "runtime.powerState": "poweredOff"}),
        ],
        token="next",
    )
    collector.ContinueRetrievePropertiesEx.return_value = _property_result(
        [
            (
                vm_c,
                {
                    "name": "VM1 (1)",
                    "runtime.powerState": "suspended",
                    "config.annotation": "",
                },
            )
        ]
    )
    view = conn.view_manager.CreateContainerView.return_value

    with patch("src.connections.esxi_connection._vm_table_filter_spec") as spec:
        rows = conn.vm_table()
    spec.assert_called_once_with(view)

    assert [(r.vm, r.name, r.power_state, r.annotation) for r in rows] == [
        (vm_a, "PC4 (10)", "poweredOn", "topologybuilder-image:x"),
        (vm_b, "gns3vm", "poweredOff", None),
        (vm_c, "VM1 (1)", "suspended", ""),
    ]
    collector.RetrievePropertiesEx.assert_called_once()
    collector.ContinueRetrievePropertiesEx.assert_called_once_with("next")
    view.Destroy.assert_called_once()


@allure.title("get_vms löst mehrere Namen aus einer einzigen vm_table-Abfrage auf")
@allure.feature("esxi_connection")
def esxi_connection_091() -> None:
    conn = _make_esxi_connection()
    pc4, pc5, other = (
        _row("PC4 (10)"),
        _row("PC5", annotation=None, power="poweredOff"),
        _row("gns3vm", None),
    )
    conn.vm_table = MagicMock(return_value=[pc4, pc5, other])

    found = conn.get_vms(["PC4", "PC5", "PC9"])

    assert found == {"PC4": pc4, "PC5": pc5, "PC9": None}
    assert found["PC5"].power_state == "poweredOff"
    conn.vm_table.assert_called_once()


@allure.title("vm_table verbindet sich bei einer veralteten Sitzung einmal neu")
@allure.feature("esxi_connection")
def esxi_connection_092() -> None:
    from pyVmomi import vmodl

    conn = _make_esxi_connection()
    conn.content = MagicMock()
    conn.content.propertyCollector.RetrievePropertiesEx.return_value = _property_result(
        []
    )
    conn.view_manager.CreateContainerView.side_effect = [
        vmodl.RuntimeFault(),
        MagicMock(),
    ]
    conn._reconnect = MagicMock()

    with patch("src.connections.esxi_connection._vm_table_filter_spec"):
        assert conn.vm_table() == []
    conn._reconnect.assert_called_once()


@allure.title(
    "vm_table baut eine echte PropertyCollector-Abfrage über die ContainerView"
)
@allure.feature("esxi_connection")
def esxi_connection_093() -> None:
    from pyVmomi import vim

    from src.connections.esxi_connection import _vm_table_filter_spec

    view = vim.view.ContainerView("session[test]view-1")
    spec = _vm_table_filter_spec(view)

    assert spec.objectSet[0].obj is view
    assert spec.objectSet[0].selectSet[0].path == "view"
    assert spec.propSet[0].type is vim.VirtualMachine
    assert list(spec.propSet[0].pathSet) == [
        "name",
        "runtime.powerState",
        "config.annotation",
    ]


def _nic(name: str, port_group: str):
    """A real vmxnet3 adapter object wired to ``port_group``, as it appears in ``vm.config.hardware.device``."""
    from pyVmomi import vim

    nic = vim.vm.device.VirtualVmxnet3()
    nic.backing = vim.vm.device.VirtualEthernetCard.NetworkBackingInfo(
        deviceName=port_group
    )
    nic.macAddress = name
    return nic


def _vm_with_nics(*port_groups: str):
    """A mocked VM whose ReconfigVM_Task succeeds and that has one adapter per port group."""
    from pyVmomi import vim

    vm = MagicMock()
    vm.name = "VM1"
    vm.config.hardware.device = [
        _nic(f"mac{index}", port_group) for index, port_group in enumerate(port_groups)
    ]
    task = MagicMock()
    task.info.state = vim.TaskInfo.State.success
    vm.ReconfigVM_Task.return_value = task
    return vm


def _ensure(conn, vm, node) -> None:
    conn.get_vm_network_names = MagicMock(
        return_value=[device.backing.deviceName for device in vm.config.hardware.device]
    )
    conn.delete_port_group = MagicMock()
    conn._ensure_vm_nics(vm, node)


@allure.title(
    "_ensure_vm_nics hängt die Karte einer Schnittstelle ohne Link um, statt eine zweite anzulegen"
)
@allure.description(
    "Überprüft, dass bei einem direkten ESXi-ESXi-Link auf eine Schnittstelle ohne Link (deren Karte auf der "
    "eigenen Port-Group <Knoten>_<Schnittstelle> hängt, während die gemeinsame VLAN anders heißt) die vorhandene "
    "Karte per edit auf die gemeinsame Port-Group gesetzt wird (keine add-Operation, die MAC bleibt), und die "
    "dann unbenutzte eigene Port-Group gelöscht wird"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_082() -> None:
    from pyVmomi import vim

    from src.graph import Graph

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    conn = _make_esxi_connection()
    nodes = [{"image": "Ubuntu-Server", "role": "VM", "names": ["VM1", "VM2"]}]
    # VM1 comes first, so the shared VLAN is called VM1_eth1; VM2 only has its lone adapter on VM2_eth1
    graph = Graph(nodes, [["VM1", "eth1", "VM2", "eth1"]])
    assert graph.nodes["VM2"].interfaces["eth1"].vlan.name == "VM1_eth1"
    vm = _vm_with_nics("VM2_eth1")

    _ensure(conn, vm, graph.nodes["VM2"])

    spec = vm.ReconfigVM_Task.call_args.kwargs["spec"]
    assert len(spec.deviceChange) == 1
    change = spec.deviceChange[0]
    assert change.operation == vim.vm.device.VirtualDeviceSpec.Operation.edit
    assert change.device.backing.deviceName == "VM1_eth1"
    assert change.device.macAddress == "mac0"
    conn.delete_port_group.assert_called_once_with("VM2_eth1")


@allure.title(
    "_ensure_vm_nics hängt nichts um, wenn keine Karte auf der eigenen Port-Group existiert"
)
@allure.description(
    "Überprüft, dass bei einem direkten ESXi-ESXi-Link, dessen Schnittstelle noch keine Karte auf der eigenen "
    "Port-Group <Knoten>_<Schnittstelle> hat, eine neue Karte hinzugefügt wird (add) und eine fremde Karte der "
    "VM (hier auf VM2_eth2, die zu einer anderen Schnittstelle gehört) weder umgehängt noch ihre Port-Group "
    "gelöscht wird"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_083() -> None:
    from pyVmomi import vim

    from src.graph import Graph

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    conn = _make_esxi_connection()
    nodes = [{"image": "Ubuntu-Server", "role": "VM", "names": ["VM1", "VM2"]}]
    graph = Graph(nodes, [["VM1", "eth1", "VM2", "eth1"]], {"VM2": ["eth2"]})
    vm = _vm_with_nics("VM2_eth2")

    _ensure(conn, vm, graph.nodes["VM2"])

    spec = vm.ReconfigVM_Task.call_args.kwargs["spec"]
    assert [c.operation for c in spec.deviceChange] == [
        vim.vm.device.VirtualDeviceSpec.Operation.add
    ]
    assert spec.deviceChange[0].device.backing.deviceName == "VM1_eth1"
    conn.delete_port_group.assert_not_called()


@allure.title(
    "_ensure_vm_nics fügt für eine neue Schnittstelle ohne Link eine Karte auf der eigenen Port-Group hinzu"
)
@allure.description(
    "Überprüft, dass eine in extra_interfaces neu deklarierte Schnittstelle einer laufenden VM genau eine "
    "add-Operation (vmxnet3 auf <Knoten>_<Schnittstelle>) auslöst, ohne die vorhandene Karte anzufassen und "
    "ohne die VM auszuschalten"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_084() -> None:
    from pyVmomi import vim

    from src.graph import Graph

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    conn = _make_esxi_connection()
    nodes = [
        {"image": "Ubuntu-Server", "role": "VM", "names": ["VM1"]},
        {"image": "VPCS", "role": "PC", "names": ["PC1"]},
    ]
    graph = Graph(nodes, [["VM1", "ens160", "PC1", "eth0"]], {"VM1": ["eth1"]})
    vm = _vm_with_nics("VM1_ens160")
    conn.power_off_vm = MagicMock()

    _ensure(conn, vm, graph.nodes["VM1"])

    spec = vm.ReconfigVM_Task.call_args.kwargs["spec"]
    assert len(spec.deviceChange) == 1
    assert (
        spec.deviceChange[0].operation == vim.vm.device.VirtualDeviceSpec.Operation.add
    )
    assert isinstance(spec.deviceChange[0].device, vim.vm.device.VirtualVmxnet3)
    assert spec.deviceChange[0].device.backing.deviceName == "VM1_eth1"
    conn.power_off_vm.assert_not_called()
    vm.PowerOffVM_Task.assert_not_called()


@allure.title(
    "_ensure_vm_nics lässt eine nicht löschbare Port-Group den Deploy nicht scheitern"
)
@allure.description(
    "Überprüft, dass ein Fehler beim Löschen der nach dem Umhängen unbenutzten Port-Group nur protokolliert wird"
)
@allure.tag("negativ-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_085() -> None:
    from src.graph import Graph

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True
    conn = _make_esxi_connection()
    nodes = [{"image": "Ubuntu-Server", "role": "VM", "names": ["VM1", "VM2"]}]
    graph = Graph(nodes, [["VM1", "eth1", "VM2", "eth1"]])
    vm = _vm_with_nics("VM2_eth1")

    conn.get_vm_network_names = MagicMock(return_value=["VM2_eth1"])
    conn.delete_port_group = MagicMock(side_effect=RuntimeError("in use"))
    conn._ensure_vm_nics(vm, graph.nodes["VM2"])

    vm.ReconfigVM_Task.assert_called_once()


@allure.title(
    "remove_vm_network_adapters entfernt nur Karten der genannten Port-Groups"
)
@allure.description(
    "Überprüft, dass genau die Karten auf den genannten Port-Groups per remove-Operation und einem einzigen "
    "ReconfigVM_Task entfernt werden, andere Karten unberührt bleiben, eine unbekannte Port-Group übersprungen "
    "wird und ohne passende Karte gar kein Task läuft"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_086() -> None:
    from pyVmomi import vim

    _reset_settings()
    conn = _make_esxi_connection()
    vm = _vm_with_nics("VM1_ens160", "VM1_eth1", "VM1_eth2")

    removed = conn.remove_vm_network_adapters(vm, ["VM1_eth1", "VM1_gone"])

    assert removed == 1
    spec = vm.ReconfigVM_Task.call_args.kwargs["spec"]
    assert len(spec.deviceChange) == 1
    change = spec.deviceChange[0]
    assert change.operation == vim.vm.device.VirtualDeviceSpec.Operation.remove
    assert change.device.backing.deviceName == "VM1_eth1"

    vm.ReconfigVM_Task.reset_mock()
    assert conn.remove_vm_network_adapters(vm, ["VM1_gone"]) == 0
    vm.ReconfigVM_Task.assert_not_called()


@allure.title("remove_vm_network_adapters ändert im Dry-Run nichts")
@allure.description(
    "Überprüft, dass im Dry-Run (und bei ONLY_ON_GNS3) kein ReconfigVM_Task ausgelöst wird"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_087() -> None:
    _reset_settings()
    conn = _make_esxi_connection()
    vm = _vm_with_nics("VM1_eth1")

    Settings.IS_DRY_RUN = True
    assert conn.remove_vm_network_adapters(vm, ["VM1_eth1"]) == 0
    Settings.IS_DRY_RUN = False
    Settings.ONLY_ON_GNS3 = True
    assert conn.remove_vm_network_adapters(vm, ["VM1_eth1"]) == 0
    _reset_settings()

    vm.ReconfigVM_Task.assert_not_called()


@allure.title(
    "find_unused_port_groups meldet nur Port-Groups ohne Netzwerkkarte, Port, Trunk und Topologie"
)
@allure.description(
    "Überprüft, dass eine Port-Group nur dann als unbenutzt gemeldet wird, wenn keine VM (auch keine "
    "ausgeschaltete) eine Karte darauf hat, kein Host-Port daran hängt, sie nicht die Trunk-Port-Group ist und "
    "nicht zu den übergebenen Namen der Topologie gehört; die Liste ist nach Namen sortiert"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.CRITICAL)
def esxi_connection_088() -> None:
    from pyVmomi import vim

    _reset_settings()
    conn = _make_esxi_connection()

    def group(name: str, vlan: int, ports: list | None = None) -> MagicMock:
        pg = MagicMock()
        pg.spec.name = name
        pg.spec.vlanId = vlan
        pg.port = ports or []
        return pg

    conn._get_port_groups = MagicMock(
        return_value=[
            group("zz-b_eth0", 5),
            group("zz-a_eth1", 4),
            group("VM1_eth0", 2),  # a VM has an adapter on it
            group("PC4_eth0", 3),  # in the topology
            group(Settings.ESXI.TRUNK_PORT_GROUP, 4095),
            group("live_eth0", 6, ports=[MagicMock()]),  # a host port is connected
        ]
    )
    card = MagicMock(spec=vim.vm.device.VirtualVmxnet3)
    card.backing = MagicMock()
    card.backing.deviceName = "VM1_eth0"
    vm = MagicMock()
    vm.config.hardware.device = [card, MagicMock()]
    no_config = MagicMock()
    no_config.config = None
    conn.get_all_vms = MagicMock(return_value=[vm, no_config])

    result = conn.find_unused_port_groups({"PC4_eth0"})

    assert result == [
        {"name": "zz-a_eth1", "vlan_id": 4},
        {"name": "zz-b_eth0", "vlan_id": 5},
    ]
    Settings.ONLY_ON_GNS3 = True
    assert conn.find_unused_port_groups() == []
    _reset_settings()


@allure.title("vm_port_group_names nennt die Port-Groups der Netzwerkkarten einer VM")
@allure.description(
    "Überprüft, dass vm_port_group_names die Port-Group-Namen der Ethernet-Karten in Kartenreihenfolge liefert "
    "und Geräte ohne Ethernet-Typ oder ohne Namen überspringt"
)
@allure.tag("positiv-test", "esxi-connection")
@allure.feature("esxi_connection")
@allure.severity(allure.severity_level.NORMAL)
def esxi_connection_089() -> None:
    from pyVmomi import vim

    def card(name):
        device = MagicMock(spec=vim.vm.device.VirtualVmxnet3)
        device.backing = MagicMock()
        device.backing.deviceName = name
        return device

    vm = MagicMock()
    vm.config.hardware.device = [
        card("zz-a_eth0"),
        MagicMock(),
        card(None),
        card("PG_X"),
    ]

    assert ESXiConnection.vm_port_group_names(vm) == ["zz-a_eth0", "PG_X"]
