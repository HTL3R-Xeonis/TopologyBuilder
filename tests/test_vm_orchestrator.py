"""
Tests to validate functionality of src/vm_orchestrator/vm_orchestrator.py
"""

__license__ = "GNU GPLv3"

from unittest.mock import MagicMock, patch

import allure
import pytest

from src.connections.gns3_connection import GNS3Connection
from src.graph import Graph
from src.graph.blocks.generic_node import GenericNode
from src.graph.blocks.vlan import VirtualLan
from src.settings import Settings
from src.vm_orchestrator.vm_orchestrator import VMOrchestrator


def _make_orchestrator() -> tuple[VMOrchestrator, MagicMock]:
    # Set explicitly (rather than the real None default) so tests that
    # don't care about it don't trip _resolve_gns3_parent_interface's
    # MAC-detection path, which needs more specific SSH/vNIC mocking -
    # see vm_orchestrator_022+ for that path's own dedicated tests.
    Settings.GNS3.PARENT_INTERFACE = "eth1"
    with patch("src.vm_orchestrator.vm_orchestrator.ESXiConnection") as esxi_cls:
        esxi_connection = esxi_cls.return_value
        esxi_connection.get_vm_ip_address.return_value = "10.20.20.231"
        orchestrator = VMOrchestrator("10.20.20.202", 443, "root", "pw", "GNS3")
    return orchestrator, esxi_connection


@allure.title("delete_stale_esxi_resources löscht VMs und Port-Groups jedes ESXi-Nodes")
@allure.description(
    "Überprüft, dass delete_stale_esxi_resources für jede ESXi-gehostete "
    "Node alle namensgleichen VMs sowie die Port-Group jedes adressierten "
    "Interfaces löscht, GNS3-gehostete Nodes aber überspringt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_000() -> None:
    orchestrator, esxi_connection = _make_orchestrator()

    vm = GenericNode("Ubuntu-Server", "VM", "VM1")
    interface = vm.add_interface("ens160")
    interface.vlan = VirtualLan("VM1", "ens160")
    router = GenericNode("VPCS", "ROUTER", "R1")
    router.add_interface("gi0/0")

    graph = MagicMock()
    graph.nodes = {"VM1": vm, "R1": router}

    stale_vm = MagicMock()
    esxi_connection.find_vms_matching.return_value = [stale_vm]

    orchestrator.delete_stale_esxi_resources(graph)

    esxi_connection.find_vms_matching.assert_called_once_with("VM1")
    esxi_connection.delete_vm.assert_called_once_with(stale_vm)
    esxi_connection.delete_port_group.assert_called_once_with(interface.vlan.name)


@allure.title("destroy_graph löscht ESXi-Ressourcen und das GNS3-Projekt selbst")
@allure.description(
    "Überprüft, dass destroy_graph zuerst delete_stale_esxi_resources "
    "aufruft und dann GNS3Connection.delete_project mit dem Projektnamen "
    "- das Projekt existiert danach nicht mehr, statt nur geleert und neu "
    "angelegt zu werden"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_001() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.find_vms_matching.return_value = []

    graph = MagicMock()
    graph.nodes = {}

    with patch.object(GNS3Connection, "delete_project") as mock_delete_project:
        orchestrator.destroy_graph(graph, "lab")

    mock_delete_project.assert_called_once_with(
        orchestrator.gns3_vm_ip, Settings.GNS3.PORT, "lab"
    )


@allure.title("deploy_graph überspringt reset_virtual_switch im incremental-Modus")
@allure.description(
    "Überprüft, dass deploy_graph im incremental-Modus "
    "esxi_connection.reset_virtual_switch nicht aufruft, initialize_virtual_switch "
    "aber weiterhin, und GNS3Connection sowie deploy_virtual_machine mit "
    "incremental=True aufgerufen werden"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_002() -> None:
    orchestrator, esxi_connection = _make_orchestrator()

    graph = MagicMock()
    graph.nodes = {}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch(
            "src.vm_orchestrator.vm_orchestrator.GNS3Connection"
        ) as gns3_connection_cls,
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw", incremental=True)

    esxi_connection.reset_virtual_switch.assert_not_called()
    esxi_connection.initialize_virtual_switch.assert_called_once_with(graph)
    gns3_connection_cls.assert_called_once_with(
        orchestrator.gns3_vm_ip,
        Settings.GNS3.PORT,
        Settings.GNS3.PROJECT_NAME,
        incremental=True,
    )


@allure.title("deploy_graph reset das vSwitch im Normalbetrieb")
@allure.description(
    "Überprüft, dass deploy_graph ohne incremental "
    "esxi_connection.reset_virtual_switch aufruft und GNS3Connection mit "
    "incremental=False konstruiert"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_003() -> None:
    orchestrator, esxi_connection = _make_orchestrator()

    graph = MagicMock()
    graph.nodes = {}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch(
            "src.vm_orchestrator.vm_orchestrator.GNS3Connection"
        ) as gns3_connection_cls,
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw")

    esxi_connection.reset_virtual_switch.assert_called_once()
    gns3_connection_cls.assert_called_once_with(
        orchestrator.gns3_vm_ip,
        Settings.GNS3.PORT,
        Settings.GNS3.PROJECT_NAME,
        incremental=False,
    )


@allure.title("verify_graph meldet eine nicht gefundene ESXi-VM als fehlgeschlagen")
@allure.description(
    "Überprüft, dass verify_graph einen fehlgeschlagenen Check meldet, "
    "wenn die erwartete ESXi-VM nicht gefunden wird"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_004() -> None:
    Settings.API.LITERAL_API_VALUES = True
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.list_port_groups.return_value = []
    esxi_connection.get_vm.return_value = None

    graph = Graph([{"image": "Ubuntu-Server", "role": "VM", "names": ["VM1"]}], [])

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        results = orchestrator.verify_graph(graph, "lab")

    assert any(not ok and "VM1" in d and "not found" in d for ok, d in results)


@allure.title(
    "verify_graph erkennt eine fehlende Port-Group bei einem direkten ESXi-Link"
)
@allure.description(
    "Überprüft, dass verify_graph einen fehlgeschlagenen Check meldet, "
    "wenn die von beiden Seiten einer direkten ESXi-ESXi-Verbindung "
    "geteilte Port-Group auf dem ESXi-Host nicht existiert. Main's "
    "Graph._assign_vlans lässt beide Interfaces exakt dieselbe VirtualLan "
    "teilen, es gibt also nur eine Port-Group zu prüfen, keine zwei "
    "potenziell divergierenden."
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_005() -> None:
    Settings.API.LITERAL_API_VALUES = True
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.is_vm_powered_on.return_value = True
    esxi_connection.get_vm_ip_address.return_value = "10.0.0.1"
    esxi_connection.list_port_groups.return_value = []

    graph = Graph(
        [
            {"image": "Ubuntu-Server", "role": "VM", "names": ["VM1"]},
            {"image": "Rocky 9.2", "role": "VM", "names": ["VM2"]},
        ],
        [["VM1", "ens160", "VM2", "ens160"]],
    )
    assert (
        graph.nodes["VM1"].interfaces["ens160"].vlan
        is graph.nodes["VM2"].interfaces["ens160"].vlan
    )

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        results = orchestrator.verify_graph(graph, "lab")

    assert any(not ok and "port group" in d and "missing" in d for ok, d in results)


@allure.title(
    "verify_graph bestätigt eine ESXi<->GNS3-Bridge, wenn der gleichnamige Cloud-Node existiert"
)
@allure.description(
    "Überprüft, dass verify_graph einen bestandenen Check meldet, wenn für "
    "eine ESXi<->GNS3-Kante ein GNS3-Node mit dem Namen der ESXi-Node "
    "existiert (main's create_node benennt den Cloud-Node genauso wie die "
    "ESXi-Node, die er bridged)"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_006() -> None:
    Settings.API.LITERAL_API_VALUES = True
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.list_port_groups.return_value = []
    esxi_connection.get_vm.return_value = None

    graph = Graph(
        [
            {"image": "VPCS", "role": "ROUTER", "names": ["R1"]},
            {"image": "Ubuntu-Server", "role": "VM", "names": ["VM1"]},
        ],
        [["R1", "gi0/0", "VM1", "ens160"]],
    )

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = [{"project_id": "p1", "name": "lab"}]
        gns3_cls.list_project_nodes.return_value = [
            {"node_id": "n1", "name": "R1", "status": "started"},
            {"node_id": "c1", "name": "VM1", "status": "started"},
        ]
        gns3_cls.list_project_links.return_value = []
        results = orchestrator.verify_graph(graph, "lab")

    assert any(ok and "bridged via Cloud node 'VM1'" in d for ok, d in results)


@allure.title("verify_graph bestätigt einen bestehenden GNS3-internen Link")
@allure.description(
    "Überprüft, dass verify_graph einen bestandenen Check meldet, wenn "
    "zwischen zwei rein GNS3-gehosteten Nodes tatsächlich ein Link mit den "
    "erwarteten Node-IDs existiert"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_007() -> None:
    Settings.API.LITERAL_API_VALUES = True
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.list_port_groups.return_value = []
    esxi_connection.get_vm.return_value = None

    graph = Graph(
        [{"image": "VPCS", "role": "ROUTER", "names": ["R1", "R2"]}],
        [["R1", "gi0/0", "R2", "gi0/0"]],
    )

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = [{"project_id": "p1", "name": "lab"}]
        gns3_cls.list_project_nodes.return_value = [
            {"node_id": "n1", "name": "R1", "status": "started"},
            {"node_id": "n2", "name": "R2", "status": "started"},
        ]
        gns3_cls.list_project_links.return_value = [
            {"nodes": [{"node_id": "n1"}, {"node_id": "n2"}]}
        ]
        results = orchestrator.verify_graph(graph, "lab")

    assert any(ok and "R1:gi0/0 <-> R2:gi0/0: linked" in d for ok, d in results)


@allure.title("delete_unused_vms löscht getaggte, nicht mehr im Graph vorkommende VMs")
@allure.description(
    "Überprüft, dass delete_unused_vms nur VMs löscht, die (a) eine "
    "'topologybuilder-image:'-Annotation tragen, (b) nicht die per "
    "find_gns3_vm gefundene GNS3-VM sind, und (c) nicht (auch nicht als "
    "umbenanntes Duplikat) im aktuellen Graph vorkommen - Annotation-lose "
    "VMs wie fremde, nicht von diesem Tool erstellte VMs bleiben immer "
    "unangetastet"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_008() -> None:
    Settings.API.LITERAL_API_VALUES = True
    Settings.ESXI.DELETE_UNUSED_VMS = True
    orchestrator, esxi_connection = _make_orchestrator()

    current_node = GenericNode("Ubuntu-Server", "VM", "PC4")
    graph = MagicMock()
    graph.nodes = {"PC4": current_node}

    gns3_vm = MagicMock()
    gns3_vm.name = "GNS3-VM (1)"
    gns3_vm.config.annotation = "topologybuilder-image:Ubuntu-Server"
    esxi_connection.find_gns3_vm.return_value = gns3_vm

    stale_vm = MagicMock()
    stale_vm.name = "VM1"
    stale_vm.config.annotation = "topologybuilder-image:Ubuntu-Server"

    current_vm = MagicMock()
    current_vm.name = "PC4 (1)"
    current_vm.config.annotation = "topologybuilder-image:Ubuntu-Server"

    untagged_vm = MagicMock()
    untagged_vm.name = "U_U (1)"
    untagged_vm.config.annotation = "user: root"

    esxi_connection.get_all_vms.return_value = [
        gns3_vm,
        stale_vm,
        current_vm,
        untagged_vm,
    ]

    orchestrator.delete_unused_vms(graph)

    esxi_connection.delete_vm.assert_called_once_with(stale_vm)


@allure.title("delete_unused_vms ist ein No-Op, wenn DELETE_UNUSED_VMS deaktiviert ist")
@allure.description(
    "Überprüft, dass delete_unused_vms bei Settings.ESXI.DELETE_UNUSED_VMS "
    "= False weder VMs auflistet noch löscht"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_009() -> None:
    Settings.ESXI.DELETE_UNUSED_VMS = False
    orchestrator, esxi_connection = _make_orchestrator()

    graph = MagicMock()
    graph.nodes = {}

    try:
        orchestrator.delete_unused_vms(graph)
    finally:
        Settings.ESXI.DELETE_UNUSED_VMS = True

    esxi_connection.get_all_vms.assert_not_called()
    esxi_connection.delete_vm.assert_not_called()


@allure.title("deploy_graph räumt unused VMs vor dem vSwitch-Reset auf")
@allure.description(
    "Überprüft, dass deploy_graph im Normalbetrieb delete_unused_vms mit "
    "dem Graph aufruft, bevor es fortfährt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_010() -> None:
    orchestrator, _esxi_connection = _make_orchestrator()
    graph = MagicMock()
    graph.nodes = {}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
        patch.object(orchestrator, "delete_unused_vms") as mock_delete_unused,
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw")

    mock_delete_unused.assert_called_once_with(graph)


@allure.title("deploy_graph überspringt delete_unused_vms im incremental-Modus")
@allure.description(
    "Überprüft, dass deploy_graph im incremental-Modus delete_unused_vms "
    "nicht aufruft, aus demselben Grund wie reset_virtual_switch"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_011() -> None:
    orchestrator, _esxi_connection = _make_orchestrator()
    graph = MagicMock()
    graph.nodes = {}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
        patch.object(orchestrator, "delete_unused_vms") as mock_delete_unused,
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw", incremental=True)

    mock_delete_unused.assert_not_called()


@allure.title(
    "deploy_graph räumt VMs von einer früheren Deploy derselben Topologie auf"
)
@allure.description(
    "Überprüft, dass deploy_graph im Normalbetrieb delete_stale_esxi_"
    "resources mit dem Graph aufruft, bevor es fortfährt - ohne das würde "
    "eine zweite non-incremental Deploy derselben Topologie an der "
    "Port-Group der ersten Deploy scheitern, da deren VM-NIC noch daran "
    "hängt (delete_unused_vms allein greift hier nicht, da diese VM "
    "namentlich zur aktuellen Topologie gehört)"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_012() -> None:
    orchestrator, _esxi_connection = _make_orchestrator()
    graph = MagicMock()
    graph.nodes = {}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
        patch.object(orchestrator, "delete_unused_vms"),
        patch.object(orchestrator, "delete_stale_esxi_resources") as mock_delete_stale,
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw")

    mock_delete_stale.assert_called_once_with(graph)


@allure.title(
    "deploy_graph überspringt delete_stale_esxi_resources im incremental-Modus"
)
@allure.description(
    "Überprüft, dass deploy_graph im incremental-Modus delete_stale_esxi_"
    "resources nicht aufruft, aus demselben Grund wie reset_virtual_switch"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_013() -> None:
    orchestrator, _esxi_connection = _make_orchestrator()
    graph = MagicMock()
    graph.nodes = {}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
        patch.object(orchestrator, "delete_unused_vms"),
        patch.object(orchestrator, "delete_stale_esxi_resources") as mock_delete_stale,
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw", incremental=True)

    mock_delete_stale.assert_not_called()


@allure.title("deploy_graph erfasst SSH-Diagnostik bei einer Console-Port-Kollision")
@allure.description(
    "Überprüft, dass deploy_graph _log_console_port_collision_diagnostics "
    "aufruft, wenn gns3_conn.start_all_nodes mit einem Fehler scheitert, "
    "der wie eine Console-Port-Kollision aussieht, und den Fehler danach "
    "trotzdem weiterwirft"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_014() -> None:
    orchestrator, _esxi_connection = _make_orchestrator()
    graph = MagicMock()
    graph.nodes = {}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch(
            "src.vm_orchestrator.vm_orchestrator.GNS3Connection"
        ) as gns3_connection_cls,
        patch.object(orchestrator, "delete_unused_vms"),
        patch.object(orchestrator, "delete_stale_esxi_resources"),
        patch.object(
            orchestrator, "_log_console_port_collision_diagnostics"
        ) as mock_diagnostics,
    ):
        gns3_connection_cls.return_value.start_all_nodes.side_effect = RuntimeError(
            "Failed to start 1/3 node(s): ['R1']. Errors: ['address already in use']"
        )
        with pytest.raises(RuntimeError):
            orchestrator.deploy_graph(graph, "gns3", "gns3pw")

    mock_diagnostics.assert_called_once_with("gns3", "gns3pw")


@allure.title(
    "deploy_graph erfasst keine SSH-Diagnostik bei einem anderen Node-Start-Fehler"
)
@allure.description(
    "Überprüft, dass deploy_graph _log_console_port_collision_diagnostics "
    "NICHT aufruft, wenn gns3_conn.start_all_nodes mit einem Fehler ohne "
    "Console-Port-Kollisions-Signatur scheitert"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_015() -> None:
    orchestrator, _esxi_connection = _make_orchestrator()
    graph = MagicMock()
    graph.nodes = {}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch(
            "src.vm_orchestrator.vm_orchestrator.GNS3Connection"
        ) as gns3_connection_cls,
        patch.object(orchestrator, "delete_unused_vms"),
        patch.object(orchestrator, "delete_stale_esxi_resources"),
        patch.object(
            orchestrator, "_log_console_port_collision_diagnostics"
        ) as mock_diagnostics,
    ):
        gns3_connection_cls.return_value.start_all_nodes.side_effect = RuntimeError(
            "Failed to start 1/3 node(s): ['R1']. Errors: ['500 server error']"
        )
        with pytest.raises(RuntimeError):
            orchestrator.deploy_graph(graph, "gns3", "gns3pw")

    mock_diagnostics.assert_not_called()


@allure.title("_partially_link_gns3_nodes überspringt eine direkte ESXi-ESXi-Kante")
@allure.description(
    "Überprüft, dass _partially_link_gns3_nodes connect_nodes NICHT "
    "aufruft, wenn beide Enden einer Kante ESXi-gehostet sind - beide VMs "
    "teilen sich bereits direkt eine Port-Group auf ESXi-Ebene "
    "(Graph._assign_vlans), ein GNS3-Link zwischen ihren Cloud-Nodes wäre "
    "redundant und wird von GNS3 ohnehin mit 409 Conflict abgelehnt"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_016() -> None:
    Settings.API.LITERAL_API_VALUES = True
    vm_a = GenericNode("Ubuntu-Server", "VM", "VM-A")
    vm_b = GenericNode("Ubuntu-Server", "VM", "VM-B")
    if_a = vm_a.add_interface("gi0/0")
    if_b = vm_b.add_interface("gi0/0")
    if_a.connect_to(vm_b)
    if_b.connect_to(vm_a)
    vm_a.gns3_node_info = {"node_id": "cloud-a"}
    vm_b.gns3_node_info = {"node_id": "cloud-b"}

    gns3_connection = MagicMock()
    VMOrchestrator._partially_link_gns3_nodes(gns3_connection, vm_a)

    gns3_connection.connect_nodes.assert_not_called()


@allure.title("_partially_link_gns3_nodes verlinkt weiterhin eine ESXi-GNS3-Brücke")
@allure.description(
    "Überprüft, dass _partially_link_gns3_nodes connect_nodes weiterhin "
    "aufruft, wenn eine Kante ein ESXi-gehostetes Node mit einem "
    "GNS3-gehosteten Node verbindet - nur die reine ESXi-ESXi-Kante wird "
    "übersprungen, die Cloud-Node-Brücke wird weiterhin verlinkt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_017() -> None:
    Settings.API.LITERAL_API_VALUES = True
    esxi_node = GenericNode("Ubuntu-Server", "VM", "VM-A")
    gns3_node = GenericNode("VPCS", "ROUTER", "R1")
    esxi_if = esxi_node.add_interface("gi0/0")
    gns3_if = gns3_node.add_interface("gi0/0")
    esxi_if.connect_to(gns3_node)
    gns3_if.connect_to(esxi_node)
    esxi_node.gns3_node_info = {"node_id": "cloud-a"}
    gns3_node.gns3_node_info = {"node_id": "r1"}

    gns3_connection = MagicMock()
    VMOrchestrator._partially_link_gns3_nodes(gns3_connection, esxi_node)

    gns3_connection.connect_nodes.assert_called_once_with(
        esxi_node, gns3_node, esxi_if, None
    )


@allure.title("deploy_graph stellt die vSwitch in beiden Modi sicher")
@allure.description(
    "Überprüft, dass deploy_graph esxi_connection.ensure_virtual_switch_exists "
    "unconditional aufruft, sowohl im normalen als auch im incremental-Modus - "
    "eine fehlende vSwitch muss vor reset_virtual_switch existieren, sonst "
    "würde dessen eigener vSwitch-Lookup fehlschlagen bevor die "
    "Auto-Erstellung je zum Zug kommt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_018() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    graph = MagicMock()
    graph.nodes = {}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw", incremental=True)

    esxi_connection.ensure_virtual_switch_exists.assert_called_once()


@allure.title(
    "deploy_graph wählt das Datastore automatisch, wenn keins konfiguriert ist"
)
@allure.description(
    "Überprüft, dass deploy_graph esxi_connection.find_biggest_datastore "
    "aufruft und dessen Namen an deploy_virtual_machine übergibt, wenn "
    "Settings.ESXI.DATASTORE None ist und der Graph einen ESXi-Node hat"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_019() -> None:
    Settings.API.LITERAL_API_VALUES = True
    Settings.ESXI.DATASTORE = None
    orchestrator, esxi_connection = _make_orchestrator()

    node = GenericNode("Ubuntu-Server", "VM", "VM1")
    node.add_interface("ens160")
    graph = MagicMock()
    graph.nodes = {"VM1": node}

    biggest = MagicMock()
    biggest.name = "big-datastore"
    biggest.summary.freeSpace = 500 * 1024**3
    esxi_connection.find_biggest_datastore.return_value = biggest

    try:
        with (
            patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
            patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
            patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
        ):
            orchestrator.deploy_graph(graph, "gns3", "gns3pw", incremental=True)
    finally:
        Settings.ESXI.DATASTORE = None

    esxi_connection.find_biggest_datastore.assert_called_once()
    esxi_connection.deploy_virtual_machine.assert_called_once_with(
        node=node, datastore="big-datastore", incremental=True
    )


@allure.title("deploy_graph nutzt das konfigurierte Datastore ohne Auto-Pick")
@allure.description(
    "Überprüft, dass deploy_graph find_biggest_datastore NICHT aufruft, "
    "wenn Settings.ESXI.DATASTORE bereits gesetzt ist"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_020() -> None:
    Settings.API.LITERAL_API_VALUES = True
    Settings.ESXI.DATASTORE = "configured-datastore"
    orchestrator, esxi_connection = _make_orchestrator()

    node = GenericNode("Ubuntu-Server", "VM", "VM1")
    node.add_interface("ens160")
    graph = MagicMock()
    graph.nodes = {"VM1": node}

    try:
        with (
            patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
            patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
            patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
        ):
            orchestrator.deploy_graph(graph, "gns3", "gns3pw", incremental=True)
    finally:
        Settings.ESXI.DATASTORE = None

    esxi_connection.find_biggest_datastore.assert_not_called()
    esxi_connection.deploy_virtual_machine.assert_called_once_with(
        node=node, datastore="configured-datastore", incremental=True
    )


@allure.title(
    "deploy_graph überspringt die Datastore-Auswahl für rein GNS3-gehostete Graphen"
)
@allure.description(
    "Überprüft, dass deploy_graph find_biggest_datastore NICHT aufruft, "
    "wenn der Graph gar keinen ESXi-Node hat, auch wenn Settings.ESXI."
    "DATASTORE None ist"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_021() -> None:
    Settings.API.LITERAL_API_VALUES = True
    Settings.ESXI.DATASTORE = None
    orchestrator, esxi_connection = _make_orchestrator()

    node = GenericNode("VPCS", "ROUTER", "R1")
    node.add_interface("gi0/0")
    graph = MagicMock()
    graph.nodes = {"R1": node}

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw", incremental=True)

    esxi_connection.find_biggest_datastore.assert_not_called()


def _make_exec_command_result(output: str) -> tuple:
    stdout = MagicMock()
    stdout.read.return_value = output.encode()
    return (MagicMock(), stdout, MagicMock())


@allure.title(
    "_resolve_gns3_parent_interface gibt den konfigurierten Wert unverändert zurück"
)
@allure.description(
    "Überprüft, dass _resolve_gns3_parent_interface den konfigurierten "
    "Wert direkt zurückgibt, ohne eine Auto-Erkennung zu versuchen, wenn "
    "Settings.GNS3.PARENT_INTERFACE explizit gesetzt ist"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_022() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    Settings.GNS3.PARENT_INTERFACE = "ens192"
    gns3_ssh_connection = MagicMock()

    try:
        result = orchestrator._resolve_gns3_parent_interface(gns3_ssh_connection)
    finally:
        Settings.GNS3.PARENT_INTERFACE = "eth1"

    assert result == "ens192"
    esxi_connection.get_vm.assert_not_called()
    gns3_ssh_connection.exec_command.assert_not_called()


@allure.title("_resolve_gns3_parent_interface erkennt das Interface über die MAC")
@allure.description(
    "Überprüft, dass _resolve_gns3_parent_interface bei "
    "Settings.GNS3.PARENT_INTERFACE = None die MAC der Trunk-NIC auf "
    "ESXi-Seite nachschlägt und über SSH das passende Guest-OS-Interface "
    "findet"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_023() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    Settings.GNS3.PARENT_INTERFACE = None
    gns3_vm = MagicMock()
    esxi_connection.get_vm.return_value = gns3_vm
    esxi_connection.find_vm_nic_mac_by_port_group.return_value = "00:0c:29:00:00:02"
    gns3_ssh_connection = MagicMock()
    gns3_ssh_connection.exec_command.return_value = _make_exec_command_result("eth1\n")

    try:
        result = orchestrator._resolve_gns3_parent_interface(gns3_ssh_connection)
    finally:
        Settings.GNS3.PARENT_INTERFACE = "eth1"

    assert result == "eth1"
    esxi_connection.get_vm.assert_called_once_with(orchestrator.gns3_vm_name)
    esxi_connection.find_vm_nic_mac_by_port_group.assert_called_once_with(
        gns3_vm, Settings.ESXI.TRUNK_PORT_GROUP
    )


@allure.title(
    "_resolve_gns3_parent_interface wirft einen Fehler ohne passende Trunk-NIC"
)
@allure.description(
    "Überprüft, dass _resolve_gns3_parent_interface einen RuntimeError "
    "wirft, wenn keine vNIC der GNS3-VM mit der Trunk-Port-Group "
    "verbunden ist"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_024() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    Settings.GNS3.PARENT_INTERFACE = None
    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.find_vm_nic_mac_by_port_group.return_value = None
    gns3_ssh_connection = MagicMock()

    try:
        with pytest.raises(RuntimeError, match="Could not auto-detect"):
            orchestrator._resolve_gns3_parent_interface(gns3_ssh_connection)
    finally:
        Settings.GNS3.PARENT_INTERFACE = "eth1"

    gns3_ssh_connection.exec_command.assert_not_called()


@allure.title(
    "_resolve_gns3_parent_interface wirft einen Fehler ohne passendes Guest-Interface"
)
@allure.description(
    "Überprüft, dass _resolve_gns3_parent_interface einen RuntimeError "
    "wirft, wenn kein Guest-OS-Interface mit der gesuchten MAC gefunden "
    "wird (leere SSH-Ausgabe)"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_025() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    Settings.GNS3.PARENT_INTERFACE = None
    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.find_vm_nic_mac_by_port_group.return_value = "00:0c:29:00:00:02"
    gns3_ssh_connection = MagicMock()
    gns3_ssh_connection.exec_command.return_value = _make_exec_command_result("")

    try:
        with pytest.raises(RuntimeError, match="Could not auto-detect"):
            orchestrator._resolve_gns3_parent_interface(gns3_ssh_connection)
    finally:
        Settings.GNS3.PARENT_INTERFACE = "eth1"


@allure.title(
    "_resolve_gns3_parent_interface schließt VLAN-Subinterfaces aus der Suche aus"
)
@allure.description(
    "Überprüft, dass die an SSH gesendete Suche '@'-suffixierte Namen "
    "(VLAN-Subinterfaces, z.B. 'PC4_gi0-0@eth1') explizit ausschließt - "
    "eine Subinterface erbt standardmäßig die MAC ihres Parent-"
    "Interfaces, sodass eine leftover Subinterface von einem früheren "
    "Deploy sonst fälschlich mitgematcht würde"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_026() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    Settings.GNS3.PARENT_INTERFACE = None
    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.find_vm_nic_mac_by_port_group.return_value = "00:0c:29:5c:ed:bd"
    gns3_ssh_connection = MagicMock()
    gns3_ssh_connection.exec_command.return_value = _make_exec_command_result("eth1\n")

    try:
        result = orchestrator._resolve_gns3_parent_interface(gns3_ssh_connection)
    finally:
        Settings.GNS3.PARENT_INTERFACE = "eth1"

    assert result == "eth1"
    command = gns3_ssh_connection.exec_command.call_args.args[0]
    assert "@" in command


@allure.title(
    "_resolve_gns3_parent_interface wirft einen Fehler bei mehreren MAC-Treffern"
)
@allure.description(
    "Überprüft, dass _resolve_gns3_parent_interface einen klaren "
    "RuntimeError wirft, statt eine mehrzeilige, kaputte 'Interface-"
    "Name'-Zeichenkette zurückzugeben, falls die SSH-Ausgabe trotz des "
    "'@'-Ausschlussfilters mehr als eine Zeile enthält - genau das hat "
    "live das nachfolgende SSH-Skript mit einem Bash-Syntaxfehler zum "
    "Absturz gebracht, bevor dieser Fix eingebaut wurde"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_027() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    Settings.GNS3.PARENT_INTERFACE = None
    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.find_vm_nic_mac_by_port_group.return_value = "00:0c:29:5c:ed:bd"
    gns3_ssh_connection = MagicMock()
    gns3_ssh_connection.exec_command.return_value = _make_exec_command_result(
        "eth1\neth2\n"
    )

    try:
        with pytest.raises(RuntimeError, match="expected exactly one"):
            orchestrator._resolve_gns3_parent_interface(gns3_ssh_connection)
    finally:
        Settings.GNS3.PARENT_INTERFACE = "eth1"


@allure.title(
    "check_prerequisites meldet alle Checks als bestanden, wenn alles bereit ist"
)
@allure.description(
    "Überprüft, dass check_prerequisites 5 (passed, description)-Tupel "
    "zurückgibt, die alle True sind, wenn vSwitch/Trunk-Port-Group/"
    "Datastore/GNS3-VM/Template-APIs alle vorhanden bzw. erreichbar sind"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_028() -> None:
    Settings.API.LITERAL_API_VALUES = True
    Settings.ESXI.DATASTORE = "my-datastore"
    orchestrator, esxi_connection = _make_orchestrator()

    esxi_connection.find_virtual_switch.return_value = MagicMock()
    esxi_connection.find_port_group.return_value = MagicMock()
    esxi_connection.bridging_security_policy_ok.return_value = True
    datastore = MagicMock()
    datastore.summary.freeSpace = 500 * 1024**3
    esxi_connection.find_datastore.return_value = datastore
    esxi_connection.get_vm_ip_address.return_value = "10.20.20.231"

    try:
        with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
            gns3_cls.get_version.return_value = {"version": "2.2.61"}
            results = orchestrator.check_prerequisites()
    finally:
        Settings.ESXI.DATASTORE = None

    assert len(results) == 5
    assert all(ok for ok, _ in results)


@allure.title(
    "check_prerequisites meldet eine fehlende vSwitch/Trunk-Port-Group als bestanden"
)
@allure.description(
    "Überprüft, dass check_prerequisites eine fehlende vSwitch oder "
    "Trunk-Port-Group als bestandenen Check meldet ('würde automatisch "
    "erstellt'), da ein Deploy das selbst heilt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_029() -> None:
    Settings.API.LITERAL_API_VALUES = True
    Settings.ESXI.DATASTORE = "my-datastore"
    orchestrator, esxi_connection = _make_orchestrator()

    esxi_connection.find_virtual_switch.return_value = None
    esxi_connection.find_port_group.return_value = None
    datastore = MagicMock()
    datastore.summary.freeSpace = 500 * 1024**3
    esxi_connection.find_datastore.return_value = datastore
    esxi_connection.get_vm_ip_address.return_value = "10.20.20.231"

    try:
        with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
            gns3_cls.get_version.return_value = {"version": "2.2.61"}
            results = orchestrator.check_prerequisites()
    finally:
        Settings.ESXI.DATASTORE = None

    assert results[0] == (True, results[0][1])
    assert "would be auto-created" in results[0][1]
    assert results[1] == (True, results[1][1])
    assert "would be auto-created" in results[1][1]


@allure.title("check_prerequisites meldet unabhängige Fehler, ohne früh abzubrechen")
@allure.description(
    "Überprüft, dass check_prerequisites bei einer Trunk-Port-Group mit "
    "falscher Policy und einer nicht gefundenen GNS3-VM trotzdem alle 5 "
    "Checks zurückgibt (nicht nur den ersten Fehler), mit den jeweils "
    "korrekten pass/fail-Werten"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_030() -> None:
    Settings.API.LITERAL_API_VALUES = True
    Settings.ESXI.DATASTORE = "my-datastore"
    orchestrator, esxi_connection = _make_orchestrator()

    esxi_connection.find_virtual_switch.return_value = MagicMock()
    esxi_connection.find_port_group.return_value = MagicMock()
    esxi_connection.bridging_security_policy_ok.return_value = False
    datastore = MagicMock()
    datastore.summary.freeSpace = 500 * 1024**3
    esxi_connection.find_datastore.return_value = datastore
    esxi_connection.get_vm_ip_address.return_value = None

    try:
        results = orchestrator.check_prerequisites()
    finally:
        Settings.ESXI.DATASTORE = None

    assert len(results) == 5
    passed = [ok for ok, _ in results]
    assert passed == [True, False, True, False, True]


@allure.title(
    "delete_stale_esxi_resources dedupliziert eine geteilte Port-Group über mehrere Nodes hinweg"
)
@allure.description(
    "Überprüft, dass delete_stale_esxi_resources delete_port_group nur "
    "einmal aufruft, wenn zwei ESXi-Nodes über einen direkten ESXi-ESXi-"
    "Link dieselbe Port-Group (dasselbe VirtualLan-Objekt, siehe "
    "Graph._assign_vlans) teilen, statt sie zweimal - einmal pro Node - "
    "zum Löschen anzufragen"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_031() -> None:
    orchestrator, esxi_connection = _make_orchestrator()

    vm_a = GenericNode("Ubuntu-Server", "VM", "VM_A")
    interface_a = vm_a.add_interface("ens160")
    shared_vlan = VirtualLan("VM_A", "ens160")
    interface_a.vlan = shared_vlan

    vm_b = GenericNode("Ubuntu-Server", "VM", "VM_B")
    interface_b = vm_b.add_interface("ens160")
    interface_b.vlan = shared_vlan

    graph = MagicMock()
    graph.nodes = {"VM_A": vm_a, "VM_B": vm_b}

    esxi_connection.find_vms_matching.return_value = []

    orchestrator.delete_stale_esxi_resources(graph)

    esxi_connection.delete_port_group.assert_called_once_with(shared_vlan.name)


@allure.title("verify_graph meldet eine fehlende IP als bestanden, nicht als Fehler")
@allure.description(
    "Überprüft, dass verify_graph eine powered-on ESXi-VM ohne gemeldete "
    "IP als bestandenen (informativen) Check meldet statt als Fehler - "
    "Topologie-VLANs haben keinen DHCP-Server, daher ist eine fehlende IP "
    "der Normalfall, kein Anzeichen für ein Deploy-Problem"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_032() -> None:
    Settings.API.LITERAL_API_VALUES = True
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.list_port_groups.return_value = []
    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.is_vm_powered_on.return_value = True
    esxi_connection.get_vm_ip_address.return_value = None

    graph = Graph([{"image": "Ubuntu-Server", "role": "VM", "names": ["VM1"]}], [])

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        results = orchestrator.verify_graph(graph, "lab")

    assert any(ok and "VM1" in d and "no IP reported" in d for ok, d in results)


@allure.title("find_orphans findet einen GNS3-Node ohne passende Topologie-Node")
@allure.description(
    "Überprüft, dass find_orphans einen live GNS3-Node meldet, dessen "
    "Name in keiner aktuellen Graph-Node vorkommt - der Zustand, den ein "
    "teilweise fehlgeschlagenes live Delete hinterlassen kann"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_033() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.find_gns3_vm.return_value = None
    esxi_connection.get_all_vms.return_value = []

    graph = MagicMock()
    graph.nodes = {"R1": MagicMock()}

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = [{"project_id": "p1", "name": "lab"}]
        gns3_cls.list_project_nodes.return_value = [
            {"node_id": "n1", "name": "R1", "status": "started"},
            {"node_id": "n2", "name": "LEFTOVER", "status": "started"},
        ]
        found = orchestrator.find_orphans(graph, "lab")

    assert len(found) == 1
    assert found[0]["type"] == "gns3_node"
    assert found[0]["name"] == "LEFTOVER"


@allure.title("find_orphans findet eine getaggte ESXi-VM ohne passende Topologie-Node")
@allure.description(
    "Überprüft, dass find_orphans eine ESXi-VM mit "
    "'topologybuilder-image:'-Annotation meldet, deren (um eine "
    "Auto-Rename-Nummer bereinigter) Name in keiner aktuellen Graph-Node "
    "vorkommt, die GNS3-VM selbst aber niemals als Orphan gemeldet wird"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_034() -> None:
    orchestrator, esxi_connection = _make_orchestrator()

    gns3_vm = MagicMock()
    gns3_vm.name = "GNS3"
    esxi_connection.find_gns3_vm.return_value = gns3_vm

    leftover_vm = MagicMock()
    leftover_vm.name = "VM1_1"
    leftover_vm.config.annotation = "topologybuilder-image:Ubuntu-Server"

    untagged_vm = MagicMock()
    untagged_vm.name = "SomeoneElsesVM"
    untagged_vm.config.annotation = ""

    esxi_connection.get_all_vms.return_value = [gns3_vm, leftover_vm, untagged_vm]

    graph = MagicMock()
    graph.nodes = {}

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        found = orchestrator.find_orphans(graph, "lab")

    assert len(found) == 1
    assert found[0]["type"] == "esxi_vm"
    assert found[0]["name"] == "VM1_1"


@allure.title("delete_orphans löscht sowohl GNS3-Node- als auch ESXi-VM-Orphans")
@allure.description(
    "Überprüft, dass delete_orphans für einen gns3_node-Orphan "
    "GNS3Connection.delete_node mit der live aufgelösten Node-ID aufruft, "
    "und für einen esxi_vm-Orphan esxi_connection.delete_vm mit dem "
    "passenden VM-Objekt - und dabei live erneut auflöst statt der vom "
    "Aufrufer übergebenen Liste blind zu vertrauen"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_035() -> None:
    orchestrator, esxi_connection = _make_orchestrator()

    leftover_vm = MagicMock()
    leftover_vm.name = "LEFTOVER_VM"
    esxi_connection.get_all_vms.return_value = [leftover_vm]

    orphans = [
        {"type": "gns3_node", "name": "LEFTOVER", "reason": "..."},
        {"type": "esxi_vm", "name": "LEFTOVER_VM", "reason": "..."},
    ]

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = [{"project_id": "p1", "name": "lab"}]
        gns3_cls.list_project_nodes.return_value = [
            {"node_id": "n2", "name": "LEFTOVER", "status": "started"},
        ]
        orchestrator.delete_orphans(orphans, "lab")

        gns3_cls.delete_node.assert_called_once_with(
            orchestrator.gns3_vm_ip, Settings.GNS3.PORT, "p1", "n2"
        )
    esxi_connection.delete_vm.assert_called_once_with(leftover_vm)


@allure.title(
    "repair_graph startet einen gestoppten GNS3-Node und schaltet eine ausgeschaltete ESXi-VM ein"
)
@allure.description(
    "Überprüft, dass repair_graph für einen live existierenden, aber "
    "nicht gestarteten GNS3-Node GNS3Connection.start_node aufruft, und "
    "für eine live existierende, aber nicht eingeschaltete ESXi-VM "
    "esxi_connection.power_on_vm - und jede angewendete Reparatur als "
    "menschenlesbaren String zurückgibt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_036() -> None:
    orchestrator, esxi_connection = _make_orchestrator()

    vm = MagicMock()
    esxi_connection.get_vm.return_value = vm
    esxi_connection.is_vm_powered_on.return_value = False
    esxi_connection.find_port_group.return_value = MagicMock()

    graph = Graph(
        [
            {"image": "VPCS", "role": "ROUTER", "names": ["R1"]},
            {"image": "Ubuntu-Server", "role": "VM", "names": ["VM1"]},
        ],
        [],
    )

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = [{"project_id": "p1", "name": "lab"}]
        gns3_cls.list_project_nodes.return_value = [
            {"node_id": "n1", "name": "R1", "status": "stopped"},
        ]
        actions = orchestrator.repair_graph(graph, "lab")

        gns3_cls.start_node.assert_called_once_with(
            orchestrator.gns3_vm_ip, Settings.GNS3.PORT, "p1", "n1"
        )
    esxi_connection.power_on_vm.assert_called_once_with(vm)
    assert any("Started GNS3 node 'R1'" in a for a in actions)
    assert any("Powered on ESXi VM 'VM1'" in a for a in actions)


@allure.title("repair_graph erstellt eine fehlende Port-Group für ein VLAN")
@allure.description(
    "Überprüft, dass repair_graph für ein Interface, dessen VLAN noch "
    "keine Port-Group auf dem ESXi-Host hat, esxi_connection._add_port_group "
    "aufruft und die Aktion im Ergebnis meldet"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_037() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.get_vm.return_value = None
    esxi_connection.find_port_group.return_value = None

    graph = Graph(
        [
            {"image": "Ubuntu-Server", "role": "VM", "names": ["VM1"]},
            {"image": "Rocky 9.2", "role": "VM", "names": ["VM2"]},
        ],
        [["VM1", "ens160", "VM2", "ens160"]],
    )

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        actions = orchestrator.repair_graph(graph, "lab")

    esxi_connection._add_port_group.assert_called_once()
    assert any("Created missing port group" in a for a in actions)


def _graph_with_one_esxi_bridge():
    from src.graph import Environment

    VirtualLan.reset()
    node = GenericNode("Ubuntu-Server", "VM", "PC_A")
    node.add_interface("ens160").vlan = VirtualLan("PC_A", "ens160")
    node._env = Environment.ON_ESXI
    graph = MagicMock()
    graph.nodes = {"PC_A": node}
    return graph, node.interfaces["ens160"].vlan.subinterface_name


@allure.title(
    "verify_vlan_subinterfaces meldet fehlende VLAN-Subinterfaces der GNS3-VM"
)
@allure.description(
    "Überprüft, dass verify_vlan_subinterfaces fehlschlägt und die fehlenden "
    "Subinterfaces nennt, bestanden meldet wenn alle da sind, und bei einem "
    "SSH-Fehler nicht abstürzt sondern 'could not be checked' meldet"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_038() -> None:
    Settings.ONLY_ON_ESXI = False
    orchestrator, _ = _make_orchestrator()
    graph, name = _graph_with_one_esxi_bridge()

    setup = MagicMock()
    setup.expected_subinterfaces.return_value = {name: 7}
    setup.missing_subinterfaces.return_value = {name: 7}
    with patch.object(orchestrator, "_open_gns3_interface_setup", return_value=setup):
        ok, text = orchestrator.verify_vlan_subinterfaces(graph, "u", "p")
        assert not ok and name in text and "no traffic" in text

        setup.missing_subinterfaces.return_value = {}
        ok, text = orchestrator.verify_vlan_subinterfaces(graph, "u", "p")
        assert ok and "all 1 present" in text

    with patch.object(
        orchestrator, "_open_gns3_interface_setup", side_effect=RuntimeError("ssh down")
    ):
        ok, text = orchestrator.verify_vlan_subinterfaces(graph, "u", "p")
        assert not ok and "could not be checked" in text and "ssh down" in text


@allure.title(
    "repair_vlan_subinterfaces legt Fehlendes an und startet die Cloud-Nodes neu"
)
@allure.description(
    "Überprüft, dass repair_vlan_subinterfaces die fehlenden Subinterfaces "
    "anlegt und danach genau die Cloud-Nodes der ESXi-VMs stoppt und startet "
    "(sie binden das Interface beim Start), und bei nichts Fehlendem nichts tut"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_039() -> None:
    Settings.ONLY_ON_ESXI = False
    orchestrator, _ = _make_orchestrator()
    graph, name = _graph_with_one_esxi_bridge()
    setup = MagicMock()

    with (
        patch.object(orchestrator, "_open_gns3_interface_setup", return_value=setup),
        patch.object(
            GNS3Connection,
            "list_all_projects",
            return_value=[{"name": "proj", "project_id": "p1"}],
        ),
        patch.object(
            GNS3Connection,
            "list_project_nodes",
            return_value=[
                {"name": "PC_A", "node_id": "n1", "node_type": "cloud"},
                {"name": "SW", "node_id": "n2", "node_type": "qemu"},
            ],
        ),
        patch.object(GNS3Connection, "stop_node") as stop,
        patch.object(GNS3Connection, "start_node") as start,
    ):
        setup.create_missing_subinterfaces.return_value = []
        assert orchestrator.repair_vlan_subinterfaces(graph, "proj", "u", "p") == []
        stop.assert_not_called()

        setup.create_missing_subinterfaces.return_value = [name]
        actions = orchestrator.repair_vlan_subinterfaces(graph, "proj", "u", "p")

    assert actions == [
        f"Re-created VLAN subinterface {name} on the GNS3 VM",
        "Restarted the Cloud node of 'PC_A'",
    ]
    assert stop.call_args.args[3] == "n1" and start.call_args.args[3] == "n1"


@allure.title(
    "_verify_trunk_security_policy prüft die Sicherheitsrichtlinie der Trunk-Port-Gruppe"
)
@allure.description(
    "Überprüft, dass die Prüfung bestanden meldet, wenn die Richtlinie stimmt, "
    "fehlschlägt, wenn sie abweicht oder die Port-Gruppe fehlt, bei einem Fehler "
    "der ESXi-Abfrage nicht abstürzt und mit ONLY_ON_GNS3 übersprungen wird"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_040(monkeypatch) -> None:
    monkeypatch.setattr(Settings, "ONLY_ON_GNS3", False)
    orchestrator, esxi = _make_orchestrator()

    esxi.find_port_group.return_value = MagicMock()
    esxi.bridging_security_policy_ok.return_value = True
    ok, text = orchestrator._verify_trunk_security_policy()
    assert ok and "accepted" in text

    esxi.bridging_security_policy_ok.return_value = False
    ok, text = orchestrator._verify_trunk_security_policy()
    assert not ok and "dropped" in text

    esxi.find_port_group.return_value = None
    ok, text = orchestrator._verify_trunk_security_policy()
    assert not ok and "does not exist" in text

    esxi.find_port_group.side_effect = RuntimeError("session gone")
    ok, text = orchestrator._verify_trunk_security_policy()
    assert not ok and "could not be checked" in text and "session gone" in text

    monkeypatch.setattr(Settings, "ONLY_ON_GNS3", True)
    assert orchestrator._verify_trunk_security_policy() is None


@allure.title("verify_graph nimmt die Trunk-Richtlinie in die Ergebnisse auf")
@allure.description(
    "Überprüft, dass verify_graph die Trunk-Port-Gruppen-Prüfung als Ergebnis "
    "liefert und ein Verstoß als fehlgeschlagener Check erscheint"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_041(monkeypatch) -> None:
    monkeypatch.setattr(Settings, "ONLY_ON_GNS3", False)
    orchestrator, esxi = _make_orchestrator()
    esxi.list_port_groups.return_value = []
    esxi.get_vm.return_value = None
    esxi.find_port_group.return_value = MagicMock()
    esxi.bridging_security_policy_ok.return_value = False

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        results = orchestrator.verify_graph(Graph([], []), "lab")

    assert any(not ok and "security policy rejects" in text for ok, text in results)


@allure.title("repair_graph korrigiert die Sicherheitsrichtlinie der Trunk-Port-Gruppe")
@allure.description(
    "Überprüft, dass repair_graph die Richtlinie nur setzt, wenn die Port-Gruppe "
    "existiert und abweicht - nicht bei korrekter Richtlinie, fehlender "
    "Port-Gruppe, Dry-Run oder ONLY_ON_GNS3 - und einen ESXi-Fehler schluckt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_042(monkeypatch) -> None:
    monkeypatch.setattr(Settings, "ONLY_ON_GNS3", False)
    monkeypatch.setattr(Settings, "IS_DRY_RUN", False)
    orchestrator, esxi = _make_orchestrator()
    name = Settings.ESXI.TRUNK_PORT_GROUP

    esxi.find_port_group.return_value = MagicMock()
    esxi.bridging_security_policy_ok.return_value = False
    actions = orchestrator._repair_trunk_security_policy()
    esxi.ensure_bridging_security_policy.assert_called_once_with(name)
    assert len(actions) == 1 and name in actions[0]

    esxi.reset_mock()
    esxi.bridging_security_policy_ok.return_value = True
    assert orchestrator._repair_trunk_security_policy() == []
    esxi.ensure_bridging_security_policy.assert_not_called()

    esxi.bridging_security_policy_ok.return_value = False
    esxi.find_port_group.return_value = None
    assert orchestrator._repair_trunk_security_policy() == []
    esxi.ensure_bridging_security_policy.assert_not_called()

    esxi.find_port_group.return_value = MagicMock()
    monkeypatch.setattr(Settings, "IS_DRY_RUN", True)
    assert orchestrator._repair_trunk_security_policy() == []
    monkeypatch.setattr(Settings, "IS_DRY_RUN", False)
    monkeypatch.setattr(Settings, "ONLY_ON_GNS3", True)
    assert orchestrator._repair_trunk_security_policy() == []
    esxi.ensure_bridging_security_policy.assert_not_called()

    monkeypatch.setattr(Settings, "ONLY_ON_GNS3", False)
    esxi.ensure_bridging_security_policy.side_effect = RuntimeError("boom")
    assert orchestrator._repair_trunk_security_policy() == []


@allure.title("repair_graph führt die Trunk-Reparatur am Ende mit aus")
@allure.description(
    "Überprüft, dass repair_graph die Aktion der Trunk-Richtlinien-Reparatur "
    "in seine Ergebnisliste übernimmt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_043(monkeypatch) -> None:
    monkeypatch.setattr(Settings, "ONLY_ON_GNS3", False)
    monkeypatch.setattr(Settings, "IS_DRY_RUN", False)
    orchestrator, esxi = _make_orchestrator()
    esxi.get_vm.return_value = None
    esxi.find_port_group.return_value = MagicMock()
    esxi.bridging_security_policy_ok.return_value = False

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        actions = orchestrator.repair_graph(Graph([], []), "lab")

    assert any("security policy of trunk port group" in a for a in actions)


@allure.title(
    "VLAN-Subinterfaces: nichts Erwartetes bedeutet kein SSH, Dry-Run startet nichts neu"
)
@allure.description(
    "Überprüft, dass verify_/repair_vlan_subinterfaces ohne erwartete "
    "Subinterfaces gar nicht erst per SSH auf die GNS3-VM gehen, dass ein Dry-Run "
    "nur 'Would re-create' meldet und keine Cloud-Nodes neu startet, und dass ein "
    "hängender Cloud-Node die übrigen Aktionen nicht verschluckt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_044(monkeypatch) -> None:
    monkeypatch.setattr(Settings, "ONLY_ON_ESXI", False)
    monkeypatch.setattr(Settings, "IS_DRY_RUN", False)
    orchestrator, _ = _make_orchestrator()

    with patch.object(orchestrator, "_open_gns3_interface_setup") as opener:
        empty = Graph([], [])
        ok, text = orchestrator.verify_vlan_subinterfaces(empty, "u", None)
        assert ok and "none needed" in text
        assert orchestrator.repair_vlan_subinterfaces(empty, "lab", "u", None) == []
        opener.assert_not_called()

    graph, name = _graph_with_one_esxi_bridge()
    setup = MagicMock()
    setup.create_missing_subinterfaces.return_value = [name]
    with (
        patch.object(orchestrator, "_open_gns3_interface_setup", return_value=setup),
        patch.object(
            GNS3Connection,
            "list_all_projects",
            return_value=[{"name": "lab", "project_id": "p1"}],
        ),
        patch.object(
            GNS3Connection,
            "list_project_nodes",
            return_value=[{"name": "PC_A", "node_id": "n1", "node_type": "cloud"}],
        ),
        patch.object(GNS3Connection, "stop_node", side_effect=RuntimeError("busy")),
        patch.object(GNS3Connection, "start_node") as start,
    ):
        monkeypatch.setattr(Settings, "IS_DRY_RUN", True)
        actions = orchestrator.repair_vlan_subinterfaces(graph, "lab", "u", None)
        assert actions == [f"Would re-create VLAN subinterface {name} on the GNS3 VM"]
        start.assert_not_called()

        monkeypatch.setattr(Settings, "IS_DRY_RUN", False)
        actions = orchestrator.repair_vlan_subinterfaces(graph, "lab", "u", None)

    assert actions[0] == f"Re-created VLAN subinterface {name} on the GNS3 VM"
    assert actions[1].startswith("Could not restart the Cloud node of 'PC_A'")


@allure.title("Das Boot-Dienst-Prüfen und -Schreiben läuft über das Interface-Setup")
@allure.description(
    "Überprüft, dass verify_persistent_vlan_config den Befund des Interface-Setups "
    "als Check meldet (auch bei SSH-Fehler), und dass install_persistent_vlan_config "
    "nur dann eine Aktion meldet, wenn wirklich etwas geschrieben wurde"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_045(monkeypatch) -> None:
    monkeypatch.setattr(Settings, "ONLY_ON_ESXI", False)
    orchestrator, _ = _make_orchestrator()
    graph = Graph([], [])
    setup = MagicMock()

    with patch.object(orchestrator, "_open_gns3_interface_setup", return_value=setup):
        setup.persistent_config_problem.return_value = None
        ok, text = orchestrator.verify_persistent_vlan_config(graph, "u", None)
        assert ok and "up to date" in text

        setup.persistent_config_problem.return_value = "not installed"
        ok, text = orchestrator.verify_persistent_vlan_config(graph, "u", None)
        assert not ok and "not installed" in text and "--fix" in text

        setup.persistent_config_problem.side_effect = RuntimeError("ssh down")
        ok, text = orchestrator.verify_persistent_vlan_config(graph, "u", None)
        assert not ok and "could not be checked" in text

        setup.install_persistent_config.return_value = True
        assert orchestrator.install_persistent_vlan_config(graph, "u", None) == [
            "Wrote the boot-time VLAN subinterface service on the GNS3 VM"
        ]
        setup.install_persistent_config.return_value = False
        assert orchestrator.install_persistent_vlan_config(graph, "u", None) == []

    monkeypatch.setattr(Settings, "ONLY_ON_ESXI", True)
    assert orchestrator.install_persistent_vlan_config(graph, "u", None) == []
    assert orchestrator.verify_persistent_vlan_config(graph, "u", None)[0]


@allure.title(
    "_partially_link_gns3_nodes verlinkt jede parallele Kante mit ihren eigenen Interfaces"
)
@allure.description(
    "Überprüft, dass bei zwei Kanten zwischen denselben Nodes connect_nodes zweimal mit den jeweils "
    "richtigen Interface-Paaren aufgerufen wird (nicht zweimal mit dem ersten Interface)"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_046() -> None:
    Settings.API.LITERAL_API_VALUES = True
    graph = Graph(
        [{"image": "VPCS", "role": "ROUTER", "names": ["R1", "R2"]}],
        [["R1", "gi0/0", "R2", "gi0/0"], ["R1", "gi0/1", "R2", "gi0/1"]],
    )
    r1, r2 = graph.nodes["R1"], graph.nodes["R2"]
    r1.gns3_node_info = {"node_id": "n1"}
    r2.gns3_node_info = {"node_id": "n2"}
    gns3_connection = MagicMock()

    VMOrchestrator._partially_link_gns3_nodes(gns3_connection, r2)

    calls = gns3_connection.connect_nodes.call_args_list
    assert [(c.args[2].name, c.args[3].name) for c in calls] == [
        ("gi0/0", "gi0/0"),
        ("gi0/1", "gi0/1"),
    ]
    assert calls[1].args[3] is r1.interfaces["gi0/1"]


@allure.title("_wanted_link_ports findet die Endpunkte eines Links über die Portnamen")
@allure.description(
    "Überprüft, dass die verify-Hilfsfunktion für zwei Interfaces die (node_id, adapter, port)-Endpunkte "
    "über die GNS3-Portnamen bestimmt, ohne Beachtung der Groß-/Kleinschreibung, und None liefert, wenn "
    "ein Port nicht über den Namen zu finden ist"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_047() -> None:
    ports = [
        {"name": "Gi0/0", "adapter_number": 0, "port_number": 0},
        {"name": "Gi0/1", "adapter_number": 1, "port_number": 0},
    ]
    a = {"node_id": "n1", "ports": ports}
    b = {"node_id": "n2", "ports": ports}

    assert VMOrchestrator._wanted_link_ports(a, "gi0/1", b, "Gi0/1") == {
        ("n1", 1, 0),
        ("n2", 1, 0),
    }
    assert (
        VMOrchestrator._wanted_link_ports(a, "gi0/1", {"node_id": "n2"}, "eth0") is None
    )


def _esxi_node(name: str, image: str) -> MagicMock:
    from src.graph import Environment

    node = MagicMock()
    node.name = name
    node.image = image
    node.env = Environment.ON_ESXI
    return node


@allure.title("deploy_graph bricht vor dem Löschen ab, wenn eine OVA nicht lesbar ist")
@allure.description(
    "Überprüft, dass ein vollständiger Deploy mit einer nicht lesbaren Template-Datei "
    "mit RuntimeError abbricht, bevor delete_unused_vms, der vSwitch-Reset oder "
    "irgendeine Änderung stattfinden"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_048() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    graph = MagicMock()
    graph.nodes = {"U": _esxi_node("UBUNTU1", "Ubuntu-Server")}

    with (
        patch(
            "src.vm_orchestrator.vm_orchestrator.APIHandler.find_esxi_template_url",
            return_value="http://ova.example/ubuntu.ova",
        ),
        patch(
            "src.vm_orchestrator.vm_orchestrator.check_ova_readable",
            side_effect=RuntimeError("can not be read"),
        ),
        patch.object(orchestrator, "delete_unused_vms") as delete_unused_vms,
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls,
        pytest.raises(RuntimeError, match="Nothing was changed"),
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw")

    delete_unused_vms.assert_not_called()
    esxi_connection.reset_virtual_switch.assert_not_called()
    esxi_connection.initialize_virtual_switch.assert_not_called()
    gns3_cls.assert_not_called()


@allure.title(
    "check_templates_readable prüft jedes Image nur einmal und nur ESXi-Nodes"
)
@allure.description(
    "Überprüft, dass zwei Nodes mit demselben Image eine Prüfung auslösen und ein "
    "GNS3-Node keine"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_049() -> None:
    from src.graph import Environment

    gns3_node = MagicMock()
    gns3_node.image = "Cisco IOSv"
    gns3_node.env = Environment.ON_GNS3
    graph = MagicMock()
    graph.nodes = {
        "a": _esxi_node("A", "debian"),
        "b": _esxi_node("B", "debian"),
        "c": gns3_node,
    }

    with (
        patch(
            "src.vm_orchestrator.vm_orchestrator.APIHandler.find_esxi_template_url",
            return_value="http://ova.example/debian.ova",
        ) as find_url,
        patch("src.vm_orchestrator.vm_orchestrator.check_ova_readable") as check,
    ):
        VMOrchestrator.check_templates_readable(graph)

    find_url.assert_called_once_with("debian")
    check.assert_called_once_with("http://ova.example/debian.ova")


# --- parallele OVA-Importe (OVA_DEPLOY_PARALLEL) -----------------------------------------------------------------------


class _FakeNode:
    def __init__(self, name: str, env) -> None:
        self.name = name
        self.env = env
        self.interfaces: dict = {}
        self.gns3_node_info = None


def _graph_with(esxi_names: list[str], gns3_names: tuple[str, ...] = ()):
    from src.graph import Environment

    graph = MagicMock()
    nodes = [_FakeNode(n, Environment.ON_ESXI) for n in esxi_names]
    nodes += [_FakeNode(n, Environment.ON_GNS3) for n in gns3_names]
    graph.nodes = {n.name: n for n in nodes}
    return graph


def _deploy(orchestrator, graph, parallel: int, **kwargs):
    Settings.API.OVA_DEPLOY_PARALLEL = parallel
    Settings.IS_DRY_RUN = False
    Settings.ONLY_ON_GNS3 = False
    Settings.ESXI.DATASTORE = "datastore1"
    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch(
            "src.vm_orchestrator.vm_orchestrator.GNS3Connection"
        ) as gns3_connection_cls,
    ):
        try:
            orchestrator.deploy_graph(
                graph, "gns3", "gns3pw", incremental=True, **kwargs
            )
        finally:
            Settings.API.OVA_DEPLOY_PARALLEL = 2
        return gns3_connection_cls.return_value


@allure.title("deploy_graph importiert höchstens OVA_DEPLOY_PARALLEL VMs gleichzeitig")
@allure.description(
    "Sechs ESXi-Nodes mit Limit 3: nie mehr als drei Importe gleichzeitig, aber mehr als einer, jede Node genau einmal"
)
@allure.tag("positiv-test", "vm-orchestrator", "parallel")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_050() -> None:
    import threading
    import time

    orchestrator, esxi_connection = _make_orchestrator()
    running = 0
    peak = 0
    deployed: list[str] = []
    lock = threading.Lock()

    def fake_deploy(node, datastore, incremental=False):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
            deployed.append(node.name)

    esxi_connection.deploy_virtual_machine.side_effect = fake_deploy
    names = [f"VM{i}" for i in range(6)]
    _deploy(orchestrator, _graph_with(names), parallel=3)

    assert sorted(deployed) == names
    assert 1 < peak <= 3


@allure.title("deploy_graph legt GNS3-Nodes nach den Importen in Graph-Reihenfolge an")
@allure.description(
    "Auch wenn die Importe in beliebiger Reihenfolge fertig werden, bleibt die GNS3-Seite streng nacheinander in der "
    "Reihenfolge des Graphen"
)
@allure.tag("positiv-test", "vm-orchestrator", "parallel")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_051() -> None:
    import time

    orchestrator, esxi_connection = _make_orchestrator()
    delays = {"A": 0.15, "B": 0.0, "C": 0.08}
    esxi_connection.deploy_virtual_machine.side_effect = (
        lambda node, datastore, incremental=False: time.sleep(delays[node.name])
    )
    gns3 = _deploy(orchestrator, _graph_with(["A", "B", "C"], ("G",)), parallel=3)

    created = [call.args[0].name for call in gns3.create_node.call_args_list]
    assert created == ["A", "B", "C", "G"]


@allure.title("Ein fehlgeschlagener Import verliert die anderen nicht")
@allure.description(
    "Ein VM-Import schlägt fehl: alle anderen laufen zu Ende, die Fehlermeldung nennt die fertigen VMs und die fehlgeschlagene "
    "mit ihrem Fehler, es werden keine GNS3-Nodes angelegt"
)
@allure.tag("negativ-test", "vm-orchestrator", "parallel")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_052() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    called: list[str] = []

    def fake_deploy(node, datastore, incremental=False):
        called.append(node.name)
        if node.name == "B":
            raise RuntimeError("the OVA service answered HTTP 500")

    esxi_connection.deploy_virtual_machine.side_effect = fake_deploy
    graph = _graph_with(["A", "B", "C", "D"])
    with pytest.raises(RuntimeError) as raised:
        _deploy(orchestrator, graph, parallel=2)

    assert sorted(called) == ["A", "B", "C", "D"]
    text = str(raised.value)
    assert "3 of 4 ESXi VM(s) deployed (A, C, D)" in text
    assert "B: RuntimeError: the OVA service answered HTTP 500" in text


@allure.title("OVA_DEPLOY_PARALLEL=1 verhält sich exakt wie vorher")
@allure.description(
    "Mit Limit 1 wird jede VM direkt vor ihrer GNS3-Node importiert: Import A, Node A, Import B, Node B"
)
@allure.tag("positiv-test", "vm-orchestrator", "parallel")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_053() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    events: list[str] = []
    esxi_connection.deploy_virtual_machine.side_effect = (
        lambda node, datastore, incremental=False: events.append(f"import {node.name}")
    )
    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.return_value.create_node.side_effect = lambda node: events.append(
            f"node {node.name}"
        )
        with (
            patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
            patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        ):
            Settings.API.OVA_DEPLOY_PARALLEL = 1
            Settings.IS_DRY_RUN = False
            Settings.ONLY_ON_GNS3 = False
            Settings.ESXI.DATASTORE = "datastore1"
            try:
                orchestrator.deploy_graph(
                    _graph_with(["A", "B"]), "gns3", "gns3pw", incremental=True
                )
            finally:
                Settings.API.OVA_DEPLOY_PARALLEL = 2

    assert events == ["import A", "node A", "import B", "node B"]


@allure.title("Eine einzelne ESXi-Node und ein Trockenlauf bleiben sequentiell")
@allure.description(
    "Die Parallelphase startet nur bei mindestens zwei ESXi-Nodes und nicht im Trockenlauf"
)
@allure.tag("positiv-test", "vm-orchestrator", "parallel")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_054() -> None:
    orchestrator, _ = _make_orchestrator()
    Settings.API.OVA_DEPLOY_PARALLEL = 4
    try:
        Settings.IS_DRY_RUN = False
        Settings.ONLY_ON_GNS3 = False
        assert (
            orchestrator._deploy_esxi_nodes_in_parallel(
                _graph_with(["A"]), "ds", True, None
            )
            is False
        )
        Settings.IS_DRY_RUN = True
        try:
            assert (
                orchestrator._deploy_esxi_nodes_in_parallel(
                    _graph_with(["A", "B"]), "ds", True, None
                )
                is False
            )
        finally:
            Settings.IS_DRY_RUN = False
    finally:
        Settings.API.OVA_DEPLOY_PARALLEL = 2


@allure.title(
    "Fortschritt: eine Zeile pro fertiger VM, ein kaputter Callback stört nicht"
)
@allure.description(
    "on_progress bekommt je VM eine Textzeile mit Position und Dauer; wirft der Callback, läuft der Deploy weiter"
)
@allure.tag("positiv-test", "vm-orchestrator", "parallel")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_055() -> None:
    orchestrator, _ = _make_orchestrator()
    lines: list[str] = []
    _deploy(orchestrator, _graph_with(["A", "B"]), parallel=2, on_progress=lines.append)
    assert len(lines) == 2
    assert all("deployed (" in line and " of 2, " in line for line in lines)

    def broken(_line: str) -> None:
        raise ValueError("sink is broken")

    _deploy(orchestrator, _graph_with(["A", "B"]), parallel=2, on_progress=broken)


_STABLE_NODES = [
    {"image": "Ubuntu-Server", "role": "VM", "names": ["PC1", "PC2", "PC3"]},
    {"image": "VPCS", "role": "ROUTER", "names": ["R1"]},
]
# PC1:eth1 - R1:gi0/2 was added in the middle of the file after the first deploy
_STABLE_EDGES = [
    ["PC1", "eth0", "R1", "gi0/0"],
    ["PC1", "eth1", "R1", "gi0/2"],
    ["PC2", "eth0", "PC3", "eth0"],
    ["PC3", "eth1", "R1", "gi0/1"],
]


def _port_groups(**ids: int) -> list[dict]:
    return [
        {"name": name, "vlan_id": vlan_id, "vswitch": "internal_network"}
        for name, vlan_id in ids.items()
    ]


def _stable_graph() -> Graph:
    Settings.API.LITERAL_API_VALUES = True
    return Graph(_STABLE_NODES, _STABLE_EDGES)


def _vlan_ids(graph: Graph) -> dict[str, int]:
    return {vlan.name: vlan.id for vlan in graph.vlans()}


@allure.title("incremental deploy_graph behält die VLAN-Ids bestehender Port-Groups")
@allure.description(
    "Design 10.3, H1: ein eingefügter Link verschob die positionsbasierten Ids. Die Ids werden vor allem "
    "anderen (Subinterfaces, Port-Groups, Cloud-Ports) von den Port-Groups auf ESXi übernommen, der neue "
    "Link bekommt eine freie Id."
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_056() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.list_port_groups.return_value = _port_groups(
        PC1_eth0=2, PC2_eth0=3, PC3_eth1=4, PG_GNS3_TRUNK=4095
    )
    graph = _stable_graph()
    seen: dict[str, int] = {}

    Settings.API.OVA_DEPLOY_PARALLEL = 1
    Settings.IS_DRY_RUN = False
    Settings.ONLY_ON_GNS3 = False
    Settings.ESXI.DATASTORE = "datastore1"
    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup") as setup_cls,
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
    ):
        setup_cls.return_value.initialize_commands.side_effect = lambda g: seen.update(
            _vlan_ids(g)
        )
        orchestrator.deploy_graph(graph, "gns3", "gns3pw", incremental=True)

    expected = {"PC1_eth0": 2, "PC2_eth0": 3, "PC3_eth1": 4, "PC1_eth1": 5}
    assert seen == expected  # already when the GNS3 VM's subinterfaces are built
    assert _vlan_ids(graph) == expected


@allure.title("deploy_graph liest im Vollbetrieb keine bestehenden VLAN-Ids")
@allure.description(
    "Ein nicht-incremental Deploy räumt den vSwitch ab und nummeriert wie bisher nach Position; die "
    "Port-Groups werden dafür nicht gelesen"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_057() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.list_port_groups.return_value = _port_groups(PC1_eth0=7)
    graph = _stable_graph()
    positional = _vlan_ids(graph)

    Settings.API.OVA_DEPLOY_PARALLEL = 1
    Settings.IS_DRY_RUN = False
    Settings.ONLY_ON_GNS3 = False
    Settings.ESXI.DATASTORE = "datastore1"
    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection"),
        patch.object(VMOrchestrator, "check_templates_readable"),
        patch.object(VMOrchestrator, "delete_unused_vms"),
        patch.object(VMOrchestrator, "delete_stale_esxi_resources"),
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw")

    esxi_connection.list_port_groups.assert_not_called()
    assert _vlan_ids(graph) == positional
    esxi_connection.reset_virtual_switch.assert_called_once()


@allure.title(
    "incremental deploy_graph bricht bei doppelter VLAN-Id vor jeder Änderung ab"
)
@allure.description(
    "Zwei Port-Groups der Topologie teilen sich eine Id (Rest eines verschobenen Deploys): der Deploy "
    "nennt beide und verweist auf verify --fix, bevor Subinterfaces oder Port-Groups angefasst werden"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_058() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.list_port_groups.return_value = _port_groups(
        PC1_eth0=2, PC1_eth1=3, PC2_eth0=3, PC3_eth1=4
    )
    graph = _stable_graph()

    with (
        patch("src.vm_orchestrator.vm_orchestrator.SSHConnection"),
        patch("src.vm_orchestrator.vm_orchestrator.GNS3VMInterfaceSetup") as setup_cls,
        patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls,
        pytest.raises(RuntimeError, match=r"PC2_eth0.*VLAN id 3.*verify --fix"),
    ):
        orchestrator.deploy_graph(graph, "gns3", "gns3pw", incremental=True)

    setup_cls.assert_not_called()
    gns3_cls.assert_not_called()
    esxi_connection.initialize_virtual_switch.assert_not_called()


@allure.title("verify_graph meldet abweichende und doppelte VLAN-Ids von Port-Groups")
@allure.description(
    "PC1_eth1 und PC2_eth0 haben auf ESXi beide Id 3 (Design 10.3, H1): zwei Checks schlagen fehl, "
    "einer für die Id, die der Graph anders erwartet, einer für die geteilte Id"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_059() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.is_vm_powered_on.return_value = True
    esxi_connection.get_vm_ip_address.return_value = "10.0.0.1"
    esxi_connection.list_port_groups.return_value = _port_groups(
        PC1_eth0=2, PC1_eth1=3, PC2_eth0=3, PC3_eth1=4
    )
    graph = _stable_graph()

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        results = orchestrator.verify_graph(graph, "lab")

    failures = [description for ok, description in results if not ok]
    assert any(
        "'PC2_eth0'" in text and "VLAN id 3" in text and "expects" in text
        for text in failures
    )
    assert any("share VLAN id 3" in text for text in failures)


@allure.title("verify_graph fügt bei stabilen VLAN-Ids keine Zeile hinzu")
@allure.description(
    "Ids der Port-Groups entsprechen dem Graphen (auch nach einem eingefügten Link): kein fehlgeschlagener "
    "VLAN-Id-Check"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_060() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.is_vm_powered_on.return_value = True
    esxi_connection.get_vm_ip_address.return_value = "10.0.0.1"
    esxi_connection.list_port_groups.return_value = _port_groups(
        PC1_eth0=2, PC2_eth0=3, PC3_eth1=4, PC1_eth1=5
    )
    graph = _stable_graph()

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        results = orchestrator.verify_graph(graph, "lab")

    assert not [d for ok, d in results if "VLAN id" in d and not ok]
    assert _vlan_ids(graph)["PC3_eth1"] == 4


@allure.title("repair_graph setzt die erwartete VLAN-Id einer abweichenden Port-Group")
@allure.description(
    "Bei doppelter Id wird die Port-Group, die der Graph auf eine freie Id verschoben hat, mit "
    "fix_vlan neu getaggt; die übrigen bleiben unberührt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_061() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.is_vm_powered_on.return_value = True
    esxi_connection.find_port_group.return_value = MagicMock()
    esxi_connection.list_port_groups.return_value = _port_groups(
        PC1_eth0=2, PC1_eth1=3, PC2_eth0=3, PC3_eth1=4
    )
    esxi_connection._ensure_trunk_policy = MagicMock()
    graph = _stable_graph()

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        actions = orchestrator.repair_graph(graph, "lab")

    new_id = _vlan_ids(graph)["PC2_eth0"]
    assert new_id not in (2, 3, 4)
    esxi_connection._add_port_group.assert_called_once()
    (vlan,), kwargs = esxi_connection._add_port_group.call_args
    assert (vlan.name, vlan.id, kwargs) == ("PC2_eth0", new_id, {"fix_vlan": True})
    assert any(
        "Re-tagged port group 'PC2_eth0' from VLAN 3" in action for action in actions
    )


@allure.title(
    "repair_vlan_subinterfaces öffnet das Projekt neu, wenn eine Cloud noch läuft"
)
@allure.description(
    "Eine Cloud, die lief, während ihre Subinterface fehlte, behält ihren ubridge-Prozess und damit die tote Bindung: "
    "Stop und Start hilft nicht (gemessen am 2026-11-20). Dann wird das Projekt geschlossen und geöffnet und jeder vorher "
    "laufende Node wieder gestartet, die Clouds zuerst; der Text nennt, dass auch andere Nodes neu gestartet werden"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_062() -> None:
    Settings.ONLY_ON_ESXI = False
    orchestrator, _ = _make_orchestrator()
    graph, name = _graph_with_one_esxi_bridge()
    setup = MagicMock()
    setup.create_missing_subinterfaces.return_value = [name]
    order: list[str] = []

    with (
        patch.object(orchestrator, "_open_gns3_interface_setup", return_value=setup),
        patch.object(
            GNS3Connection,
            "list_all_projects",
            return_value=[{"name": "proj", "project_id": "p1"}],
        ),
        patch.object(
            GNS3Connection,
            "list_project_nodes",
            return_value=[
                {
                    "name": "SW",
                    "node_id": "n2",
                    "node_type": "qemu",
                    "status": "started",
                },
                {
                    "name": "PC_A",
                    "node_id": "n1",
                    "node_type": "cloud",
                    "status": "started",
                },
                {
                    "name": "OFF",
                    "node_id": "n3",
                    "node_type": "qemu",
                    "status": "stopped",
                },
            ],
        ),
        patch.object(
            GNS3Connection,
            "close_project",
            side_effect=lambda *a: order.append("close"),
        ),
        patch.object(
            GNS3Connection,
            "ensure_project_open",
            side_effect=lambda *a: order.append("open"),
        ),
        patch.object(
            GNS3Connection,
            "start_node",
            side_effect=lambda ip, port, project, node: order.append(f"start {node}"),
        ),
        patch.object(GNS3Connection, "stop_node") as stop,
    ):
        actions = orchestrator.repair_vlan_subinterfaces(graph, "proj", "u", "p")

    assert order == ["close", "open", "start n1", "start n2"]
    stop.assert_not_called()
    assert actions[0] == f"Re-created VLAN subinterface {name} on the GNS3 VM"
    assert "Re-opened the GNS3 project" in actions[1]
    assert "stopped 2 running node(s)" in actions[1] and "'PC_A'" in actions[1]


@allure.title("Schlägt das Neu-Öffnen fehl, wird es gemeldet statt abzustürzen")
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_063() -> None:
    Settings.ONLY_ON_ESXI = False
    orchestrator, _ = _make_orchestrator()
    graph, name = _graph_with_one_esxi_bridge()
    setup = MagicMock()
    setup.create_missing_subinterfaces.return_value = [name]

    with (
        patch.object(orchestrator, "_open_gns3_interface_setup", return_value=setup),
        patch.object(
            GNS3Connection,
            "list_all_projects",
            return_value=[{"name": "proj", "project_id": "p1"}],
        ),
        patch.object(
            GNS3Connection,
            "list_project_nodes",
            return_value=[
                {
                    "name": "PC_A",
                    "node_id": "n1",
                    "node_type": "cloud",
                    "status": "started",
                }
            ],
        ),
        patch.object(
            GNS3Connection, "close_project", side_effect=RuntimeError("gns3 down")
        ),
        patch.object(GNS3Connection, "start_node") as start,
    ):
        actions = orchestrator.repair_vlan_subinterfaces(graph, "proj", "u", "p")

    start.assert_not_called()
    assert "Could not re-open the GNS3 project" in actions[1]
    assert "gns3 down" in actions[1]


def _graph_with_vm(*extra: str) -> Graph:
    Settings.API.LITERAL_API_VALUES = True
    return Graph(
        [{"image": "Ubuntu-Server", "role": "VM", "names": ["VM1"]}],
        [],
        {"VM1": list(extra)} if extra else None,
    )


@allure.title(
    "remove_esxi_interface entfernt die Karte der VM und löscht die Port-Group"
)
@allure.description(
    "Überprüft, dass für eine aus dem Graph verschwundene Schnittstelle zuerst die Netzwerkkarte auf deren "
    "Port-Group von der VM entfernt und danach die Port-Group gelöscht wird"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_064() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    vm = MagicMock()
    esxi_connection.get_vm.return_value = vm
    graph = _graph_with_vm("eth0")

    orchestrator.remove_esxi_interface(graph, "VM1", "VM1_eth1")

    esxi_connection.remove_vm_network_adapters.assert_called_once_with(vm, ["VM1_eth1"])
    esxi_connection.delete_port_group.assert_called_once_with("VM1_eth1")


@allure.title(
    "remove_esxi_interface rührt keine Karte an, deren Port-Group im Graph noch vorkommt"
)
@allure.description(
    "Überprüft, dass nichts entfernt und nichts gelöscht wird, wenn der Port-Group-Name noch zu einer "
    "Schnittstelle des übergebenen Graphen gehört"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_065() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    graph = _graph_with_vm("eth0", "eth1")

    orchestrator.remove_esxi_interface(graph, "VM1", "VM1_eth1")

    esxi_connection.get_vm.assert_not_called()
    esxi_connection.remove_vm_network_adapters.assert_not_called()
    esxi_connection.delete_port_group.assert_not_called()


@allure.title(
    "remove_esxi_interface ist wiederholbar und verträgt eine nicht löschbare Port-Group"
)
@allure.description(
    "Überprüft, dass eine fehlende VM kein Fehler ist (nur die Port-Group wird bereinigt), und dass ein Fehler "
    "beim Löschen der Port-Group nur protokolliert wird, ein Fehler beim Entfernen der Karte aber nicht"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_066() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    graph = _graph_with_vm("eth0")

    esxi_connection.get_vm.return_value = None
    orchestrator.remove_esxi_interface(graph, "VM1", "VM1_eth1")
    esxi_connection.remove_vm_network_adapters.assert_not_called()
    esxi_connection.delete_port_group.assert_called_once_with("VM1_eth1")

    esxi_connection.get_vm.return_value = MagicMock()
    esxi_connection.delete_port_group.side_effect = RuntimeError("in use")
    orchestrator.remove_esxi_interface(graph, "VM1", "VM1_eth1")  # only logged

    esxi_connection.remove_vm_network_adapters.side_effect = RuntimeError(
        "no hot-remove"
    )
    with pytest.raises(RuntimeError, match="no hot-remove"):
        orchestrator.remove_esxi_interface(graph, "VM1", "VM1_eth1")


@allure.title(
    "remove_esxi_node_port_groups löscht die Port-Groups des Knotens, auch die ohne Link"
)
@allure.description(
    "Überprüft, dass nach dem Löschen einer ESXi-VM alle Port-Groups ihrer Schnittstellen (auch aus "
    "extra_interfaces) gelöscht werden, und dass ein unbekannter Knoten nichts löscht"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_067() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    graph = _graph_with_vm("eth0", "eth1")

    orchestrator.remove_esxi_node_port_groups(graph, "VM1")

    deleted = sorted(
        c.args[0] for c in esxi_connection.delete_port_group.call_args_list
    )
    assert deleted == ["VM1_eth0", "VM1_eth1"]

    esxi_connection.delete_port_group.reset_mock()
    orchestrator.remove_esxi_node_port_groups(graph, "GHOST")
    esxi_connection.delete_port_group.assert_not_called()


@allure.title(
    "remove_esxi_node_port_groups behält eine Port-Group, die der Partner mitbenutzt"
)
@allure.description(
    "Überprüft, dass die gemeinsame Port-Group einer direkten ESXi-zu-ESXi-Verbindung nicht gelöscht wird "
    "(die Karte des anderen Endes hängt noch daran), die übrigen Gruppen des Knotens aber schon, und dass ein "
    "Fehler beim Löschen nur protokolliert wird"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_068() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    Settings.API.LITERAL_API_VALUES = True
    graph = Graph(
        [{"image": "Ubuntu-Server", "role": "VM", "names": ["VM1", "VM2"]}],
        [["VM1", "eth0", "VM2", "eth0"]],
        {"VM1": ["eth1"]},
    )

    orchestrator.remove_esxi_node_port_groups(graph, "VM1")
    deleted = [c.args[0] for c in esxi_connection.delete_port_group.call_args_list]
    assert deleted == ["VM1_eth1"]  # VM1_eth0 is shared with VM2

    esxi_connection.delete_port_group.side_effect = RuntimeError("in use")
    orchestrator.remove_esxi_node_port_groups(graph, "VM1")  # only logged


@allure.title(
    "find_orphans meldet unbenutzte Port-Groups als esxi_port_group, ohne die der Topologie"
)
@allure.description(
    "Überprüft, dass find_orphans die von der ESXi-Verbindung gemeldeten unbenutzten Port-Groups als Orphans "
    "vom Typ esxi_port_group mit VLAN im Text liefert und dabei die Port-Group-Namen des Graphen als "
    "zu behaltend übergibt"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_069() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.get_all_vms.return_value = []
    esxi_connection.find_gns3_vm.return_value = None
    esxi_connection.find_unused_port_groups.return_value = [
        {"name": "zz-a_eth1", "vlan_id": 4}
    ]
    graph = _graph_with_vm("eth0")

    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        found = orchestrator.find_orphans(graph, "lab")

    assert [(o["type"], o["name"]) for o in found] == [("esxi_port_group", "zz-a_eth1")]
    assert "VLAN 4" in found[0]["reason"]
    assert esxi_connection.find_unused_port_groups.call_args.args[0] == {"VM1_eth0"}


@allure.title(
    "delete_orphans löscht einen gemeldeten Port-Group-Orphan nur, wenn er noch unbenutzt ist"
)
@allure.description(
    "Überprüft, dass delete_orphans die Port-Group erneut gegen den Live-Zustand prüft: gelöscht wird nur, was "
    "weiterhin unbenutzt gemeldet wird; eine inzwischen benutzte oder zum Graphen gehörende Port-Group bleibt"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_070() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    esxi_connection.find_unused_port_groups.return_value = [
        {"name": "zz-a_eth1", "vlan_id": 4}
    ]
    orphans = [
        {"type": "esxi_port_group", "name": "zz-a_eth1", "reason": "..."},
        {"type": "esxi_port_group", "name": "now-used", "reason": "..."},
    ]

    orchestrator.delete_orphans(orphans, "lab", _graph_with_vm("eth0"))

    esxi_connection.delete_port_group.assert_called_once_with("zz-a_eth1")
    assert esxi_connection.find_unused_port_groups.call_args.args[0] == {"VM1_eth0"}


@allure.title(
    "delete_orphans nimmt die Port-Groups einer gelöschten ESXi-VM mit, aber keine fremden unbenutzten"
)
@allure.description(
    "Überprüft, dass nach dem Löschen eines esxi_vm-Orphans die Port-Groups, die dadurch unbenutzt wurden, "
    "gelöscht werden, eine schon vorher unbenutzte Port-Group, nach der niemand gefragt hat, aber stehen bleibt; "
    "ohne VM-Orphan wird dagegen nichts zusätzlich gelöscht"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_071() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    old_vm = MagicMock()
    old_vm.name = "DHCP1 (1)"
    esxi_connection.get_all_vms.return_value = [old_vm]
    unrelated = {"name": "unrelated_eth0", "vlan_id": 9}
    freed = {"name": "DHCP1_eth0", "vlan_id": 6}
    # before the deletion only the unrelated group is unused, afterwards the VM's group is too
    esxi_connection.find_unused_port_groups.side_effect = [
        [unrelated],
        [unrelated, freed],
    ]

    orchestrator.delete_orphans(
        [{"type": "esxi_vm", "name": "DHCP1 (1)", "reason": "..."}], "lab"
    )

    esxi_connection.delete_vm.assert_called_once_with(old_vm)
    esxi_connection.delete_port_group.assert_called_once_with("DHCP1_eth0")

    esxi_connection.delete_vm.reset_mock()
    esxi_connection.delete_port_group.reset_mock()
    esxi_connection.find_unused_port_groups.side_effect = None
    esxi_connection.find_unused_port_groups.return_value = [unrelated]
    with patch("src.vm_orchestrator.vm_orchestrator.GNS3Connection") as gns3_cls:
        gns3_cls.list_all_projects.return_value = []
        orchestrator.delete_orphans(
            [{"type": "gns3_node", "name": "LEFTOVER", "reason": "..."}], "lab"
        )
    esxi_connection.delete_port_group.assert_not_called()


@allure.title(
    "remove_esxi_node_port_groups nimmt die Gruppe des zuletzt entfernten Link-Endes mit"
)
@allure.description(
    "Überprüft, dass die Port-Group, auf der die Karte der VM hing (benannt nach dem zuerst entfernten Ende einer "
    "direkten ESXi-Verbindung), mitgelöscht wird, wenn sie nach dem Löschen unbenutzt ist, aber keine Gruppe "
    "eines anderen Knotens oder eine noch benutzte"
)
@allure.tag("positiv-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.CRITICAL)
def vm_orchestrator_072() -> None:
    orchestrator, esxi_connection = _make_orchestrator()
    graph = _graph_with_vm(
        "eth0"
    )  # VM1 has its own group VM1_eth0, the adapter was on "VM0_eth0"
    esxi_connection.find_unused_port_groups.return_value = [
        {"name": "VM0_eth0", "vlan_id": 5}
    ]

    orchestrator.remove_esxi_node_port_groups(graph, "VM1", ["VM0_eth0", "VM Network"])

    deleted = sorted(
        c.args[0] for c in esxi_connection.delete_port_group.call_args_list
    )
    assert deleted == [
        "VM0_eth0",
        "VM1_eth0",
    ]  # "VM Network" is not reported unused, so it stays

    esxi_connection.delete_port_group.reset_mock()
    esxi_connection.find_unused_port_groups.side_effect = RuntimeError("no host")
    orchestrator.remove_esxi_node_port_groups(graph, "VM1", ["VM0_eth0"])  # only logged


def _esxi_graph_node(name: str, *interfaces: tuple[str, int]):
    router = MagicMock()
    router.env = "gns3"
    node = GenericNode("Ubuntu-Server", "VM", name)
    for if_name, vlan_id in interfaces:
        interface = node.add_interface(if_name)
        interface.vlan = VirtualLan(name, if_name)
        interface.vlan.id = vlan_id
        interface.connect_to(router, MagicMock())
    return node


def _cloud(name: str, *ports: tuple[str, int]) -> dict:
    return {
        "node_id": f"id-{name}",
        "name": name,
        "node_type": "cloud",
        "properties": {
            "ports_mapping": [
                {
                    "interface": f"vlan{vlan}",
                    "name": n,
                    "port_number": i,
                    "type": "ethernet",
                }
                for i, (n, vlan) in enumerate(ports)
            ]
        },
    }


@allure.title(
    "_verify_cloud_ports meldet passende und abweichende Cloud-Ports je ESXi-VM"
)
@allure.description(
    "Gesundheitsprüfung der Cloud-Ports: eine Zeile je ESXi-VM mit Cloud-Node; passende Ports sind grün, ein fehlender Port rot mit Hinweis auf die Reparatur; Knoten ohne Cloud-Node oder von anderem Typ werden übersprungen"
)
@allure.tag("positiv-test", "negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_073() -> None:
    good = _esxi_graph_node("PC1", ("eth0", 2))
    bad = _esxi_graph_node("PC2", ("eth0", 3), ("eth1", 4))
    other = _esxi_graph_node("PC3", ("eth0", 6))
    graph = MagicMock()
    graph.nodes = {"PC1": good, "PC2": bad, "PC3": other, "PC4": MagicMock(env="gns3")}
    nodes = {
        "PC1": _cloud("PC1", ("eth0", 2)),
        "PC2": _cloud("PC2", ("eth0", 3)),
        "PC3": {"node_id": "id-PC3", "name": "PC3", "node_type": "vpcs"},
    }

    results = VMOrchestrator._verify_cloud_ports(graph, nodes, [])

    assert len(results) == 2
    assert results[0] == (True, "GNS3 Cloud node 'PC1': ports match the topology")
    ok, text = results[1]
    assert not ok
    assert (
        "'PC2'" in text
        and "no port for interface 'eth1'" in text
        and "next deploy" in text
    )


@allure.title(
    "_verify_cloud_ports meldet unbrauchbare Interfaces als Ergebnis statt abzustürzen"
)
@allure.description(
    "Fehlt einem Interface das VLAN, ist die Port-Liste nicht berechenbar; das ist eine fehlgeschlagene Zeile, kein Abbruch der ganzen Prüfung"
)
@allure.tag("negativ-test", "vm-orchestrator")
@allure.feature("vm_orchestrator")
@allure.severity(allure.severity_level.NORMAL)
def vm_orchestrator_074() -> None:
    broken = _esxi_graph_node("PC1", ("eth0", 2))
    broken.interfaces["eth0"].vlan = None
    graph = MagicMock()
    graph.nodes = {"PC1": broken}

    results = VMOrchestrator._verify_cloud_ports(
        graph, {"PC1": _cloud("PC1", ("eth0", 2))}, []
    )

    assert len(results) == 1
    ok, text = results[0]
    assert not ok and "could not be checked" in text
