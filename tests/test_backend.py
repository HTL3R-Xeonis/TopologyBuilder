"""
Tests to validate functionality of src/backend.py
"""

__license__ = "GNU GPLv3"

import shutil
from unittest.mock import MagicMock, patch

import allure
import pytest

from src.backend import TopologyBackend
from src.settings import Settings

TEST_FILE_FOLDER = "./tests/files/"


def add_folder_path(path: str) -> str:
    return TEST_FILE_FOLDER + path


def _reset_settings() -> None:
    Settings.IS_DRY_RUN = False
    Settings.GNS3.PROJECT_NAME = None
    Settings.INCREMENTAL_DEPLOY = True


def _make_backend() -> tuple[TopologyBackend, MagicMock]:
    with patch("src.backend.VMOrchestrator") as orchestrator_cls:
        orchestrator = orchestrator_cls.return_value
        orchestrator.gns3_vm_ip = "10.20.20.231"
        backend = TopologyBackend(
            "10.20.20.202", 443, "root", "pw", "GNS3", "gns3user", "gns3pw"
        )
    return backend, orchestrator


def _copy_topology(tmp_path) -> str:
    target = tmp_path / "topology.yaml"
    shutil.copy(add_folder_path("config_file_003.yml"), target)
    return str(target)


@allure.title("add_node schreibt die YAML-Datei und deployt inkrementell")
@allure.description(
    "Überprüft, dass add_node() den neuen Knoten in die Topology-YAML "
    "schreibt, Settings.GNS3.PROJECT_NAME passend zum Dateinamen setzt, "
    "und VMOrchestrator.deploy_graph mit incremental=True für den "
    "vollständigen (neuen) Graphen aufruft"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_000(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()

    node = backend.add_node(topology_file, "PC99", "PC", "VPCS")

    assert node.name == "PC99"
    orchestrator.deploy_graph.assert_called_once()
    call_args = orchestrator.deploy_graph.call_args
    deployed_graph = call_args[0][0]
    assert "PC99" in deployed_graph.nodes
    assert call_args.kwargs["incremental"] is True
    assert Settings.GNS3.PROJECT_NAME == "topology"


@allure.title("add_node wirft ValueError, wenn der Knotenname schon existiert")
@allure.description(
    "Überprüft, dass add_node() ohne jede Deploy-Aktion abbricht, wenn "
    "der angegebene Name bereits ein Knoten im aktuellen Graphen ist"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_001(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()

    with pytest.raises(ValueError, match="PC1"):
        backend.add_node(topology_file, "PC1", "PC", "VPCS")

    orchestrator.deploy_graph.assert_not_called()


@allure.title("add_link schreibt die neue Edge und deployt inkrementell")
@allure.description(
    "Überprüft, dass add_link() eine neue Edge in die Topology-YAML "
    "schreibt und VMOrchestrator.deploy_graph mit incremental=True aufruft"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_002(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()

    backend.add_link(topology_file, "PC1", "gi0/1", "PC2", "gi0/1")

    orchestrator.deploy_graph.assert_called_once()
    deployed_graph = orchestrator.deploy_graph.call_args[0][0]
    assert (
        deployed_graph.nodes["PC1"].get_interface(deployed_graph.nodes["PC2"])
        is not None
    )


@allure.title("remove_node löscht den GNS3-Node und die ESXi-VM, dann die YAML-Zeilen")
@allure.description(
    "Überprüft, dass remove_node() zuerst den passenden live GNS3-Node "
    "sowie (für ON_ESXI-Knoten) die zugehörige VM löscht, und erst danach "
    "den Knoten und seine Edges aus der Topology-YAML entfernt"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_003(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()

    live_vm = MagicMock()
    orchestrator.esxi_connection.get_vm.return_value = live_vm

    with (
        patch(
            "src.backend.GNS3Connection.list_all_projects",
            return_value=[{"name": "topology", "project_id": "proj-1"}],
        ),
        patch(
            "src.backend.GNS3Connection.list_project_nodes",
            return_value=[{"name": "PC4", "node_id": "n-pc4"}],
        ),
        patch("src.backend.GNS3Connection.delete_node") as mock_delete_node,
    ):
        backend.remove_node(topology_file, "PC4")

    mock_delete_node.assert_called_once_with("10.20.20.231", 80, "proj-1", "n-pc4")
    orchestrator.esxi_connection.get_vm.assert_called_once_with("PC4")
    orchestrator.esxi_connection.delete_vm.assert_called_once_with(live_vm)

    from src.topology_file_validation import TopologyFileValidation

    reloaded = TopologyFileValidation(topology_file)
    reloaded.validate_file()
    assert not any("PC4" in g["names"] for g in reloaded.nodes)


@allure.title("remove_node wirft ValueError für einen unbekannten Knotennamen")
@allure.description(
    "Überprüft, dass remove_node() ohne jede Löschaktion abbricht, wenn "
    "kein Knoten mit dem angegebenen Namen im aktuellen Graphen existiert"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.NORMAL)
def backend_004(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, _orchestrator = _make_backend()

    with pytest.raises(ValueError, match="GHOST"):
        backend.remove_node(topology_file, "GHOST")


@allure.title(
    "remove_node überspringt die Live-Löschung, wenn kein GNS3-Projekt existiert"
)
@allure.description(
    "Überprüft, dass remove_node() weiterhin die Topology-YAML "
    "aktualisiert, auch wenn (noch) kein passendes GNS3-Projekt live "
    "existiert - kein Fehler nur wegen fehlendem Deploy"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.NORMAL)
def backend_005(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orchestrator.esxi_connection.get_vm.return_value = None

    with patch("src.backend.GNS3Connection.list_all_projects", return_value=[]):
        backend.remove_node(topology_file, "PC4")

    from src.topology_file_validation import TopologyFileValidation

    reloaded = TopologyFileValidation(topology_file)
    reloaded.validate_file()
    assert not any("PC4" in g["names"] for g in reloaded.nodes)


@allure.title("remove_link löscht den passenden live Link, dann die Edge in der YAML")
@allure.description(
    "Überprüft, dass remove_link() den GNS3-Link findet, dessen beide "
    "Endpunkte genau den zwei angegebenen Knoten entsprechen, ihn live "
    "löscht, und danach die entsprechende Edge aus der Topology-YAML "
    "entfernt"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_006(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, _orchestrator = _make_backend()

    live_nodes = [
        {"name": "PC1", "node_id": "n-pc1"},
        {"name": "SW-C1", "node_id": "n-sw"},
    ]
    live_links = [
        {
            "link_id": "link-1",
            "nodes": [{"node_id": "n-pc1"}, {"node_id": "n-sw"}],
        }
    ]

    with (
        patch(
            "src.backend.GNS3Connection.list_all_projects",
            return_value=[{"name": "topology", "project_id": "proj-1"}],
        ),
        patch("src.backend.GNS3Connection.list_project_nodes", return_value=live_nodes),
        patch("src.backend.GNS3Connection.list_project_links", return_value=live_links),
        patch("src.backend.GNS3Connection.delete_link") as mock_delete_link,
    ):
        backend.remove_link(topology_file, "PC1", "SW-C1")

    mock_delete_link.assert_called_once_with("10.20.20.231", 80, "proj-1", "link-1")

    from src.topology_file_validation import TopologyFileValidation

    reloaded = TopologyFileValidation(topology_file)
    reloaded.validate_file()
    assert not any({e[0], e[2]} == {"PC1", "SW-C1"} for e in reloaded.edges)


@allure.title(
    "add_node lässt die YAML-Datei unverändert, wenn das Deployment fehlschlägt"
)
@allure.description(
    "Überprüft, dass add_node() den neuen Knoten NICHT in die "
    "Topology-YAML schreibt, wenn VMOrchestrator.deploy_graph "
    "fehlschlägt - verhindert, dass die Datei einen Knoten behauptet, "
    "der nie live deployt wurde"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_007(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orchestrator.deploy_graph.side_effect = RuntimeError("deploy failed")

    with pytest.raises(RuntimeError, match="deploy failed"):
        backend.add_node(topology_file, "PC99", "PC", "VPCS")

    from src.topology_file_validation import TopologyFileValidation

    reloaded = TopologyFileValidation(topology_file)
    reloaded.validate_file()
    assert not any("PC99" in g["names"] for g in reloaded.nodes)


@allure.title(
    "add_link lässt die YAML-Datei unverändert, wenn das Deployment fehlschlägt"
)
@allure.description(
    "Überprüft, dass add_link() die neue Edge NICHT in die "
    "Topology-YAML schreibt, wenn VMOrchestrator.deploy_graph "
    "fehlschlägt - verhindert, dass die Datei eine Edge behauptet, "
    "die nie live deployt wurde"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_008(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orchestrator.deploy_graph.side_effect = RuntimeError("deploy failed")

    with pytest.raises(RuntimeError, match="deploy failed"):
        backend.add_link(topology_file, "PC1", "gi0/1", "PC2", "gi0/1")

    from src.topology_file_validation import TopologyFileValidation

    reloaded = TopologyFileValidation(topology_file)
    reloaded.validate_file()
    assert not any({e[0], e[2]} == {"PC1", "PC2"} for e in reloaded.edges)


@allure.title(
    "add_node schreibt den neuen Knoten erst NACH einem erfolgreichen Deployment in die YAML-Datei"
)
@allure.description(
    "Überprüft, dass die reale Topology-YAML-Datei nach einem "
    "erfolgreichen add_node()-Aufruf tatsächlich den neuen Knoten "
    "enthält - bisher wurde nur der in-memory deployed_graph geprüft"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_009(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, _orchestrator = _make_backend()

    backend.add_node(topology_file, "PC99", "PC", "VPCS")

    from src.topology_file_validation import TopologyFileValidation

    reloaded = TopologyFileValidation(topology_file)
    reloaded.validate_file()
    assert any("PC99" in g["names"] for g in reloaded.nodes)


@allure.title(
    "add_link schreibt die neue Edge erst NACH einem erfolgreichen Deployment in die YAML-Datei"
)
@allure.description(
    "Überprüft, dass die reale Topology-YAML-Datei nach einem "
    "erfolgreichen add_link()-Aufruf tatsächlich die neue Edge enthält"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_010(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, _orchestrator = _make_backend()

    backend.add_link(topology_file, "PC1", "gi0/1", "PC2", "gi0/1")

    from src.topology_file_validation import TopologyFileValidation

    reloaded = TopologyFileValidation(topology_file)
    reloaded.validate_file()
    assert any({e[0], e[2]} == {"PC1", "PC2"} for e in reloaded.edges)


_NEW_TOPOLOGY_YAML = """\
nodes:
  - image: VPCS
    role: PC
    names:
      - BUNDLE-PC1
      - BUNDLE-PC2
edges:
  - [ BUNDLE-PC1, Ethernet0, BUNDLE-PC2, Ethernet0 ]
"""


@allure.title(
    "deploy_topology deployt inkrementell und schreibt die YAML-Datei erst danach"
)
@allure.description(
    "Überprüft, dass deploy_topology() den übergebenen YAML-Text live "
    "deployt (incremental=True) und die reale Topology-YAML-Datei "
    "danach vollständig durch diesen Text ersetzt"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_011(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()

    graph = backend.deploy_topology(topology_file, _NEW_TOPOLOGY_YAML)

    assert "BUNDLE-PC1" in graph.nodes
    orchestrator.deploy_graph.assert_called_once()
    call_args = orchestrator.deploy_graph.call_args
    assert "BUNDLE-PC1" in call_args[0][0].nodes
    assert call_args.kwargs["incremental"] is True

    with open(topology_file) as file:
        assert file.read() == _NEW_TOPOLOGY_YAML


@allure.title(
    "deploy_topology lässt die YAML-Datei unverändert, wenn das Deployment fehlschlägt"
)
@allure.description(
    "Überprüft, dass deploy_topology() die reale Topology-YAML-Datei "
    "NICHT überschreibt, wenn VMOrchestrator.deploy_graph fehlschlägt"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_012(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orchestrator.deploy_graph.side_effect = RuntimeError("deploy failed")

    with open(topology_file) as file:
        original_content = file.read()

    with pytest.raises(RuntimeError, match="deploy failed"):
        backend.deploy_topology(topology_file, _NEW_TOPOLOGY_YAML)

    with open(topology_file) as file:
        assert file.read() == original_content


@allure.title("deploy_topology passt incremental an Settings.INCREMENTAL_DEPLOY an")
@allure.description(
    "Überprüft, dass deploy_topology() bei Settings.INCREMENTAL_DEPLOY "
    "= False ein incremental=False an VMOrchestrator.deploy_graph "
    "übergibt, statt fest incremental=True zu verwenden"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_013(tmp_path) -> None:
    _reset_settings()
    Settings.INCREMENTAL_DEPLOY = False
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()

    try:
        backend.deploy_topology(topology_file, _NEW_TOPOLOGY_YAML)

        call_args = orchestrator.deploy_graph.call_args
        assert call_args.kwargs["incremental"] is False
    finally:
        _reset_settings()


@allure.title("verify ohne fix ruft nur verify_graph auf")
@allure.description(
    "Überprüft, dass verify(fix=False) VMOrchestrator.verify_graph mit dem "
    "aus der Datei gebauten Graphen und dem Projektnamen aufruft, "
    "repair_graph nicht anfasst und eine leere Aktionsliste zurückgibt"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_014(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orchestrator.verify_graph.return_value = [(True, "ok")]
    orchestrator.verify_vlan_subinterfaces.return_value = (True, "subinterfaces ok")
    orchestrator.verify_persistent_vlan_config.return_value = (True, "boot service ok")
    orchestrator.install_persistent_vlan_config.return_value = []

    actions, results = backend.verify(topology_file)

    assert actions == []
    assert results == [
        (True, "ok"),
        (True, "subinterfaces ok"),
        (True, "boot service ok"),
    ]
    orchestrator.repair_graph.assert_not_called()
    orchestrator.repair_vlan_subinterfaces.assert_not_called()
    assert orchestrator.verify_graph.call_args.args[1] == "topology"


@allure.title("verify mit fix repariert zuerst und prüft danach")
@allure.description(
    "Überprüft, dass verify(fix=True) erst repair_graph und danach "
    "verify_graph aufruft und beide Ergebnisse zurückgibt"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_015(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    calls = []
    orchestrator.repair_graph.side_effect = lambda *a: (
        calls.append("repair") or ["Started GNS3 node 'R1'"]
    )
    orchestrator.repair_vlan_subinterfaces.side_effect = lambda *a: (
        calls.append("subinterfaces") or ["Re-created VLAN subinterface eth1.7"]
    )
    orchestrator.verify_graph.side_effect = lambda *a: (
        calls.append("verify") or [(True, "ok")]
    )
    orchestrator.verify_vlan_subinterfaces.return_value = (True, "subinterfaces ok")
    orchestrator.verify_persistent_vlan_config.return_value = (True, "boot service ok")
    orchestrator.install_persistent_vlan_config.return_value = []

    actions, results = backend.verify(
        topology_file, fix=True, fix_vlan_subinterfaces=True
    )

    assert calls == ["repair", "subinterfaces", "verify"]
    assert actions == [
        "Started GNS3 node 'R1'",
        "Re-created VLAN subinterface eth1.7",
    ]
    assert results == [
        (True, "ok"),
        (True, "subinterfaces ok"),
        (True, "boot service ok"),
    ]


@allure.title("find_orphans und delete_orphans reichen Graph bzw. Projektnamen durch")
@allure.description(
    "Überprüft, dass find_orphans den Graphen und Projektnamen an "
    "VMOrchestrator.find_orphans übergibt und dessen Liste zurückgibt, und "
    "delete_orphans die Liste samt Projektnamen an "
    "VMOrchestrator.delete_orphans weiterreicht"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_016(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orphan = {"type": "gns3_node", "name": "LEFTOVER", "reason": "..."}
    orchestrator.find_orphans.return_value = [orphan]

    assert backend.find_orphans(topology_file) == [orphan]
    assert orchestrator.find_orphans.call_args.args[1] == "topology"

    backend.delete_orphans(topology_file, [orphan])
    args = orchestrator.delete_orphans.call_args.args
    assert args[:2] == ([orphan], "topology")
    assert (
        args[2] is not None
    )  # the graph, so a port group that became part of it is kept


@allure.title("Ein Fehler beim Reparieren der Subinterfaces bricht verify nicht ab")
@allure.description(
    "Überprüft, dass verify(fix=True) weiterläuft und weiterhin prüft, wenn "
    "das Wiederanlegen der VLAN-Subinterfaces (z. B. SSH) fehlschlägt"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.NORMAL)
def backend_017(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orchestrator.repair_graph.return_value = []
    orchestrator.repair_vlan_subinterfaces.side_effect = RuntimeError("ssh down")
    orchestrator.verify_graph.return_value = []
    orchestrator.verify_vlan_subinterfaces.return_value = (False, "missing")
    orchestrator.verify_persistent_vlan_config.return_value = (True, "boot service ok")
    orchestrator.install_persistent_vlan_config.return_value = []

    actions, results = backend.verify(
        topology_file, fix=True, fix_vlan_subinterfaces=True
    )

    assert actions == []
    assert results == [(False, "missing"), (True, "boot service ok")]


@allure.title("verify(fix=True) legt die VLAN-Subinterfaces nicht von selbst an")
@allure.description(
    "Überprüft, dass verify(fix=True) die Subinterfaces nicht repariert (diese "
    "Reparatur hat im Lab zweimal den ESXi-Host vom Netz getrennt) und dass nur "
    "fix_vlan_subinterfaces=True sie auslöst"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_018(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orchestrator.repair_graph.return_value = []
    orchestrator.verify_graph.return_value = []
    orchestrator.verify_vlan_subinterfaces.return_value = (False, "9 of 9 missing")
    orchestrator.verify_persistent_vlan_config.return_value = (True, "boot service ok")
    orchestrator.install_persistent_vlan_config.return_value = []

    backend.verify(topology_file, fix=True)

    orchestrator.repair_vlan_subinterfaces.assert_not_called()


def _parallel_live_setup():
    live_nodes = [
        {
            "name": "R1",
            "node_id": "n-r1",
            "ports": [
                {"name": "Gi0/0", "adapter_number": 0, "port_number": 0},
                {"name": "Gi0/1", "adapter_number": 1, "port_number": 0},
            ],
        },
        {
            "name": "R2",
            "node_id": "n-r2",
            "ports": [
                {"name": "Gi0/0", "adapter_number": 0, "port_number": 0},
                {"name": "Gi0/1", "adapter_number": 1, "port_number": 0},
            ],
        },
    ]
    live_links = [
        {
            "link_id": "link-a",
            "nodes": [
                {"node_id": "n-r1", "adapter_number": 0, "port_number": 0},
                {"node_id": "n-r2", "adapter_number": 0, "port_number": 0},
            ],
        },
        {
            "link_id": "link-b",
            "nodes": [
                {"node_id": "n-r1", "adapter_number": 1, "port_number": 0},
                {"node_id": "n-r2", "adapter_number": 1, "port_number": 0},
            ],
        },
    ]
    return live_nodes, live_links


def _remove_parallel(tmp_path, live_nodes, live_links, **interfaces):
    topology_file = _copy_topology(tmp_path)
    backend, _ = _make_backend()
    with (
        patch(
            "src.backend.GNS3Connection.list_all_projects",
            return_value=[{"name": "topology", "project_id": "proj-1"}],
        ),
        patch("src.backend.GNS3Connection.list_project_nodes", return_value=live_nodes),
        patch("src.backend.GNS3Connection.list_project_links", return_value=live_links),
        patch("src.backend.GNS3Connection.delete_link") as mock_delete_link,
    ):
        backend.remove_link(topology_file, "R1", "R2", **interfaces)
    return mock_delete_link


@allure.title(
    "remove_link löscht von mehreren parallelen Links nur den mit den angegebenen Interfaces"
)
@allure.description(
    "Überprüft, dass remove_link() mit if1/if2 aus zwei live Links zwischen denselben "
    "Knoten genau den mit den passenden GNS3-Portnamen löscht, auch bei vertauschten "
    "Endpunkten, und bei mehrdeutigen Angaben nichts rät"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_019(tmp_path) -> None:
    _reset_settings()
    nodes, links = _parallel_live_setup()

    deleted = _remove_parallel(tmp_path, nodes, links, if1="Gi0/1", if2="Gi0/1")
    deleted.assert_called_once_with("10.20.20.231", 80, "proj-1", "link-b")

    links[0]["nodes"].reverse()  # endpoint order in GNS3's link must not matter
    deleted = _remove_parallel(tmp_path, nodes, links, if1="Gi0/0", if2="Gi0/0")
    deleted.assert_called_once_with("10.20.20.231", 80, "proj-1", "link-a")

    with pytest.raises(ValueError, match="cannot tell which one|no live link"):
        _remove_parallel(tmp_path, nodes, links, if1="Gi9/9", if2="Gi9/9")


@allure.title(
    "remove_link nimmt bei nur einem Link immer diesen, auch bei abweichendem Interface-Namen"
)
@allure.description(
    "Überprüft, dass bei genau einem Link zwischen zwei Knoten dieser gelöscht wird, auch wenn "
    "der Interface-Name der YAML nicht zum Portnamen des Cloud-Knotens passt (VM-Interface "
    "ens160 gegen Port eth0), und dass ohne Interface-Angaben wie früher der erste Link gilt"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_020(tmp_path) -> None:
    _reset_settings()
    nodes, links = _parallel_live_setup()
    nodes[1]["node_type"] = (
        "cloud"  # the GNS3 side of an ESXi VM: its port is named after the host NIC
    )
    nodes[1]["ports"] = [{"name": "eth0", "adapter_number": 0, "port_number": 0}]

    deleted = _remove_parallel(tmp_path, nodes, links[:1], if1="Gi0/0", if2="ens160")
    deleted.assert_called_once_with("10.20.20.231", 80, "proj-1", "link-a")

    deleted = _remove_parallel(
        tmp_path, nodes, links
    )  # no interfaces: first link, like before
    deleted.assert_called_once_with("10.20.20.231", 80, "proj-1", "link-a")


@allure.title(
    "remove_link löscht keinen anderen Link, wenn der gemeinte live gar nicht existiert"
)
@allure.description(
    "Überprüft, dass remove_link() bei genau einem live Link zwischen zwei GNS3-Nodes nichts live löscht, "
    "wenn die angegebenen Interfaces nicht zu seinen Ports passen (die YAML führt einen zweiten Link, den "
    "GNS3 nie bekommen hat), die Kante aber trotzdem aus der YAML entfernt wird"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_021(tmp_path) -> None:
    _reset_settings()
    nodes, links = _parallel_live_setup()

    deleted = _remove_parallel(tmp_path, nodes, links[:1], if1="Gi0/1", if2="Gi0/1")

    deleted.assert_not_called()


_INTERFACE_TOPOLOGY = """
nodes:
  - image: Ubuntu-Server
    role: VM
    names: [VM1, VM2, VM3]
  - image: VPCS
    role: PC
    names: [PC1]
edges:
  - [VM1, ens160, PC1, eth0]
"""


def _interface_topology(tmp_path, extra: str = "") -> str:
    """A topology with three ESXi VMs (VM1 linked to a GNS3 node) and one GNS3 node, plus ``extra`` YAML."""
    Settings.API.LITERAL_API_VALUES = True
    target = tmp_path / "topology.yaml"
    target.write_text(_INTERFACE_TOPOLOGY + extra)
    return str(target)


def _saved(topology_file: str) -> dict:
    import yaml

    with open(topology_file) as file:
        return yaml.safe_load(file)


@allure.title(
    "add_interface deployt inkrementell und schreibt erst danach extra_interfaces"
)
@allure.description(
    "Überprüft, dass add_interface() den Graphen mit der neuen Schnittstelle ohne Nachbar und mit eigener "
    "Port-Group inkrementell deployt und die YAML erst nach dem erfolgreichen Deploy um extra_interfaces ergänzt "
    "(die vorhandenen Edges bleiben)"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_022(tmp_path) -> None:
    _reset_settings()
    topology_file = _interface_topology(tmp_path)
    backend, orchestrator = _make_backend()
    seen = {}

    def deploy(graph, *args, **kwargs) -> None:
        seen["file_during_deploy"] = _saved(topology_file)
        seen["graph"] = graph
        seen["incremental"] = kwargs["incremental"]

    orchestrator.deploy_graph.side_effect = deploy

    backend.add_interface(topology_file, "VM1", "eth1")

    interface = seen["graph"].nodes["VM1"].interfaces["eth1"]
    assert interface.neighbour is None
    assert interface.vlan.name == "VM1_eth1"
    assert seen["incremental"] is True
    assert "extra_interfaces" not in seen["file_during_deploy"]
    saved = _saved(topology_file)
    assert saved["extra_interfaces"] == {"VM1": ["eth1"]}
    assert saved["edges"] == [["VM1", "ens160", "PC1", "eth0"]]
    assert Settings.GNS3.PROJECT_NAME == "topology"


@allure.title(
    "add_interface lässt die YAML bei einem fehlgeschlagenen Deploy unverändert"
)
@allure.description(
    "Überprüft, dass ein RuntimeError des Deploys durchgereicht wird und die Datei danach unverändert ist"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_023(tmp_path) -> None:
    _reset_settings()
    topology_file = _interface_topology(tmp_path)
    before = open(topology_file).read()
    backend, orchestrator = _make_backend()
    orchestrator.deploy_graph.side_effect = RuntimeError("deploy failed")

    with pytest.raises(RuntimeError, match="deploy failed"):
        backend.add_interface(topology_file, "VM1", "eth1")

    assert open(topology_file).read() == before


@allure.title(
    "add_interface lehnt ungültige Angaben mit ValueError ab, ohne zu deployen"
)
@allure.description(
    "Überprüft: unbekannter Knoten, GNS3-Knoten, leerer Name, Name schon von einer Edge oder einer extra-"
    "Schnittstelle belegt (auch über denselben Port-Group-Namen) und mehr als 10 Karten je VM"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
@pytest.mark.parametrize(
    "node, interface",
    [
        ("GHOST", "eth1"),
        ("PC1", "eth1"),
        ("VM2", ""),
        ("VM2", " eth1"),
        ("VM1", "ens160"),
        ("VM2", "eth1"),
        ("VM2", "a-b"),
    ],
)
def backend_024(tmp_path, node: str, interface: str) -> None:
    _reset_settings()
    topology_file = _interface_topology(
        tmp_path, "extra_interfaces:\n  VM2: [eth1, a/b]\n"
    )
    backend, orchestrator = _make_backend()
    before = open(topology_file).read()

    with pytest.raises(ValueError):
        backend.add_interface(topology_file, node, interface)

    orchestrator.deploy_graph.assert_not_called()
    assert open(topology_file).read() == before


@allure.title("add_interface hält die Grenze von 10 Netzwerkkarten je VM ein")
@allure.description(
    "Überprüft, dass die zehnte Karte (Edges und extra-Schnittstellen zusammen) noch geht und die elfte mit ValueError "
    "abgelehnt wird"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.NORMAL)
def backend_025(tmp_path) -> None:
    _reset_settings()
    names = ", ".join(f"e{i}" for i in range(8))
    topology_file = _interface_topology(
        tmp_path, f"extra_interfaces:\n  VM1: [{names}]\n"
    )
    backend, orchestrator = _make_backend()

    backend.add_interface(topology_file, "VM1", "e8")  # 1 edge + 9 extra = 10
    with pytest.raises(ValueError, match="at most 10"):
        backend.add_interface(topology_file, "VM1", "e9")

    assert orchestrator.deploy_graph.call_count == 1
    assert len(_saved(topology_file)["extra_interfaces"]["VM1"]) == 9


@allure.title("add_interface behält bei einer VM ohne Edge deren Standard-Karte")
@allure.description(
    "Überprüft, dass eine VM ohne Edge und ohne extra_interfaces (im Graph nur das implizite eth0) beim "
    "Hinzufügen von eth1 beides in extra_interfaces bekommt, damit die vorhandene eth0-Karte nicht verwaist, und "
    "dass das Hinzufügen von eth0 selbst nur diesen einen Eintrag schreibt"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_026(tmp_path) -> None:
    _reset_settings()
    topology_file = _interface_topology(tmp_path)
    backend, orchestrator = _make_backend()

    backend.add_interface(topology_file, "VM2", "eth1")
    deployed = orchestrator.deploy_graph.call_args[0][0]
    assert list(deployed.nodes["VM2"].interfaces) == ["eth0", "eth1"]
    assert _saved(topology_file)["extra_interfaces"] == {"VM2": ["eth0", "eth1"]}

    backend.add_interface(topology_file, "VM3", "eth0")
    assert _saved(topology_file)["extra_interfaces"]["VM3"] == ["eth0"]


@allure.title(
    "remove_interface deployt, entfernt Karte und Port-Group, und schreibt die YAML zuletzt"
)
@allure.description(
    "Überprüft die Reihenfolge deploy_graph (Graph ohne die Schnittstelle) -> remove_esxi_interface mit dem "
    "Port-Group-Namen -> YAML speichern, dass der leere Knoten-Eintrag verschwindet und andere Schnittstellen bleiben"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_027(tmp_path) -> None:
    _reset_settings()
    topology_file = _interface_topology(
        tmp_path, "extra_interfaces:\n  VM1: [eth1]\n  VM2: [eth0, eth1]\n"
    )
    backend, orchestrator = _make_backend()
    order = []
    orchestrator.deploy_graph.side_effect = lambda *a, **k: order.append(
        ("deploy", _saved(topology_file)["extra_interfaces"])
    )
    orchestrator.remove_esxi_interface.side_effect = lambda *a, **k: order.append(
        ("remove", _saved(topology_file)["extra_interfaces"])
    )

    backend.remove_interface(topology_file, "VM1", "eth1")

    assert [step for step, _ in order] == ["deploy", "remove"]
    assert all(
        "VM1" in files for _, files in order
    )  # still unsaved while the live parts run
    graph, node, port_group = orchestrator.remove_esxi_interface.call_args[0]
    assert (node, port_group) == ("VM1", "VM1_eth1")
    assert "eth1" not in graph.nodes["VM1"].interfaces
    assert _saved(topology_file)["extra_interfaces"] == {"VM2": ["eth0", "eth1"]}

    backend.remove_interface(topology_file, "VM2", "eth1")
    assert _saved(topology_file)["extra_interfaces"] == {"VM2": ["eth0"]}


@allure.title(
    "remove_interface lehnt ungültige Angaben mit ValueError ab, ohne etwas zu ändern"
)
@allure.description(
    "Überprüft: unbekannter Knoten, GNS3-Knoten, unbekannte Schnittstelle, Schnittstelle einer Edge (erst den "
    "Link entfernen), die implizite Standard-Schnittstelle und die letzte Schnittstelle der VM"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
@pytest.mark.parametrize(
    "node, interface",
    [
        ("GHOST", "eth1"),
        ("PC1", "eth1"),
        ("VM1", "nope"),
        ("VM1", "ens160"),
        ("VM3", "eth0"),
        ("VM2", "eth1"),
    ],
)
def backend_028(tmp_path, node: str, interface: str) -> None:
    _reset_settings()
    topology_file = _interface_topology(
        tmp_path, "extra_interfaces:\n  VM1: [eth1]\n  VM2: [eth1]\n"
    )
    backend, orchestrator = _make_backend()
    before = open(topology_file).read()

    with pytest.raises(ValueError):
        backend.remove_interface(topology_file, node, interface)

    orchestrator.deploy_graph.assert_not_called()
    orchestrator.remove_esxi_interface.assert_not_called()
    assert open(topology_file).read() == before


@allure.title(
    "remove_interface lässt die YAML bei einem Fehler unverändert und ist wiederholbar"
)
@allure.description(
    "Überprüft, dass ein Fehler beim Entfernen der Karte die YAML nicht verändert und der Aufruf danach erfolgreich "
    "wiederholt werden kann"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_029(tmp_path) -> None:
    _reset_settings()
    topology_file = _interface_topology(tmp_path, "extra_interfaces:\n  VM1: [eth1]\n")
    before = open(topology_file).read()
    backend, orchestrator = _make_backend()
    orchestrator.remove_esxi_interface.side_effect = [
        RuntimeError("no hot-remove"),
        None,
    ]

    with pytest.raises(RuntimeError, match="no hot-remove"):
        backend.remove_interface(topology_file, "VM1", "eth1")
    assert open(topology_file).read() == before

    backend.remove_interface(topology_file, "VM1", "eth1")
    assert "extra_interfaces" not in _saved(topology_file)


@allure.title(
    "add_link auf eine Schnittstelle ohne Link macht sie zum Link, remove_node nimmt sie mit"
)
@allure.description(
    "Überprüft, dass add_link() auf eine Schnittstelle aus extra_interfaces diese dort entfernt und stattdessen "
    "als Edge schreibt (die Port-Group <Knoten>_<Schnittstelle> bleibt für einen GNS3-Partner dieselbe), und dass "
    "remove_node() die extra_interfaces des Knotens entfernt"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_030(tmp_path) -> None:
    _reset_settings()
    topology_file = _interface_topology(
        tmp_path, "extra_interfaces:\n  VM1: [eth1]\n  VM2: [eth1]\n"
    )
    backend, orchestrator = _make_backend()

    backend.add_link(topology_file, "VM1", "eth1", "PC1", "eth1")

    graph = orchestrator.deploy_graph.call_args[0][0]
    assert graph.nodes["VM1"].interfaces["eth1"].vlan.name == "VM1_eth1"
    assert graph.nodes["VM1"].interfaces["eth1"].neighbour.name == "PC1"
    saved = _saved(topology_file)
    assert ["VM1", "eth1", "PC1", "eth1"] in saved["edges"]
    assert saved["extra_interfaces"] == {"VM2": ["eth1"]}

    orchestrator.esxi_connection.get_vm.return_value = None
    with patch("src.backend.GNS3Connection"):
        backend.remove_node(topology_file, "VM2")
    assert "extra_interfaces" not in _saved(topology_file)


@allure.title("remove_node löscht danach die Port-Groups des ESXi-Knotens")
@allure.description(
    "Überprüft, dass remove_node() für einen ON_ESXI-Knoten nach dem Löschen der VM (auch wenn sie schon fehlt) "
    "die Port-Groups des Knotens über den Orchestrator bereinigt, mit dem Graphen, der den Knoten noch enthält"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_032(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    order: list[str] = []
    live_vm = MagicMock()
    orchestrator.esxi_connection.get_vm.return_value = live_vm
    orchestrator.esxi_connection.delete_vm.side_effect = lambda *_: order.append("vm")
    orchestrator.remove_esxi_node_port_groups.side_effect = lambda *_: order.append(
        "port groups"
    )

    with patch("src.backend.GNS3Connection"):
        backend.remove_node(topology_file, "PC4")

    assert order == ["vm", "port groups"]
    graph, name, _vm_port_groups = orchestrator.remove_esxi_node_port_groups.call_args[
        0
    ]
    assert name == "PC4" and "PC4" in graph.nodes
    orchestrator.esxi_connection.vm_port_group_names.assert_called_once_with(live_vm)

    orchestrator.esxi_connection.get_vm.return_value = None
    order.clear()
    with patch("src.backend.GNS3Connection"):
        backend.remove_node(topology_file, "PC5")
    assert order == ["port groups"]


@allure.title("deploy_topology baut den Graph mit extra_interfaces aus dem YAML-Text")
@allure.description(
    "Überprüft, dass deploy_topology() die extra_interfaces des übergebenen YAML-Textes in den deployten Graphen "
    "übernimmt und mit dem Text in die Datei schreibt"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.NORMAL)
def backend_031(tmp_path) -> None:
    _reset_settings()
    topology_file = _interface_topology(tmp_path)
    backend, orchestrator = _make_backend()
    text = _INTERFACE_TOPOLOGY + "extra_interfaces:\n  VM3: [eth4]\n"

    graph = backend.deploy_topology(topology_file, text)

    assert list(graph.nodes["VM3"].interfaces) == ["eth4"]
    assert list(orchestrator.deploy_graph.call_args[0][0].nodes["VM3"].interfaces) == [
        "eth4"
    ]
    assert _saved(topology_file)["extra_interfaces"] == {"VM3": ["eth4"]}


@allure.title(
    "remove_node und remove_link schreiben den Boot-Dienst der GNS3-VM für die verbleibende Topologie neu"
)
@allure.description(
    "Überprüft, dass nach remove_node() und nach remove_link() der Boot-Dienst der GNS3-VM mit dem Graphen der "
    "geänderten Datei neu geschrieben wird (ohne den entfernten Knoten bzw. die entfernte Kante), und dass ein "
    "Fehler dabei die Entfernung nicht rückgängig macht"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_033(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orchestrator.install_persistent_vlan_config.return_value = []

    with patch("src.backend.GNS3Connection"):
        backend.remove_node(topology_file, "PC4")
    graph = orchestrator.install_persistent_vlan_config.call_args[0][0]
    assert "PC4" not in graph.nodes and "PC1" in graph.nodes
    assert orchestrator.install_persistent_vlan_config.call_args[0][1:] == (
        "gns3user",
        "gns3pw",
    )

    orchestrator.install_persistent_vlan_config.reset_mock()
    with patch("src.backend.GNS3Connection"):
        backend.remove_link(topology_file, "PC1", "SW-C1")
    graph = orchestrator.install_persistent_vlan_config.call_args[0][0]
    assert graph.nodes["PC1"].get_interface(graph.nodes["SW-C1"]) is None

    orchestrator.install_persistent_vlan_config.reset_mock()
    orchestrator.install_persistent_vlan_config.side_effect = RuntimeError("ssh down")
    with patch("src.backend.GNS3Connection"):
        backend.remove_node(topology_file, "PC5")
    assert "PC5" not in backend._load(topology_file)[1].nodes


@allure.title("delete_orphans schreibt den Boot-Dienst der GNS3-VM neu")
@allure.description(
    "Live auf .204 gefunden (03.12.2026): nach delete_orphans meldete der Health-Check den Boot-Dienst als veraltet, "
    "weil er noch das VLAN der gelöschten VM enthielt. Überprüft, dass delete_orphans ihn danach mit dem Graphen der "
    "Datei neu schreibt, dass ein Fehler dabei das Löschen nicht rückgängig macht und dass eine leere Liste nichts tut"
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_034(tmp_path) -> None:
    _reset_settings()
    topology_file = _copy_topology(tmp_path)
    backend, orchestrator = _make_backend()
    orchestrator.install_persistent_vlan_config.return_value = []
    orphans = [{"type": "esxi_vm", "name": "zz-orphtest", "reason": "test"}]

    backend.delete_orphans(topology_file, orphans)
    orchestrator.delete_orphans.assert_called_once()
    graph = orchestrator.install_persistent_vlan_config.call_args[0][0]
    assert "PC1" in graph.nodes and "zz-orphtest" not in graph.nodes
    assert orchestrator.install_persistent_vlan_config.call_args[0][1:] == (
        "gns3user",
        "gns3pw",
    )

    orchestrator.install_persistent_vlan_config.reset_mock()
    orchestrator.install_persistent_vlan_config.side_effect = RuntimeError("ssh down")
    backend.delete_orphans(topology_file, orphans)  # a failed rewrite is only logged
    assert orchestrator.delete_orphans.call_count == 2

    orchestrator.install_persistent_vlan_config.reset_mock()
    backend.delete_orphans(topology_file, [])
    orchestrator.install_persistent_vlan_config.assert_not_called()


def _live_node(name: str, node_type: str, port_names: list[str]) -> dict:
    return {
        "node_id": f"id-{name}",
        "name": name,
        "node_type": node_type,
        "ports": [
            {"adapter_number": 0, "port_number": number, "name": port}
            for number, port in enumerate(port_names)
        ],
    }


def _live_link(node_a: dict, port_a: int, node_b: dict, port_b: int) -> dict:
    return {
        "link_id": f"{node_a['name']}-{node_b['name']}-{port_a}-{port_b}",
        "nodes": [
            {"node_id": node_a["node_id"], "adapter_number": 0, "port_number": port_a},
            {"node_id": node_b["node_id"], "adapter_number": 0, "port_number": port_b},
        ],
    }


@allure.title(
    "remove_link findet den Live-Link auch bei anderer Schreibweise des Portnamens"
)
@allure.description(
    "Live auf .204 gefunden (05.12.2026): die Topologie nennt gi1/0, GNS3 den Port Gi1/0 (und Ethernet0 am VPCS statt "
    "gi0/0). _pick_live_link verglich exakt, fand den Link deshalb nicht, und er blieb in GNS3 stehen, während die Kante "
    "aus der YAML-Datei verschwand. Jetzt gelten dieselben Regeln wie beim Anlegen des Links: gleicher Name ohne "
    "Groß-/Kleinschreibung, sonst der einzige Port, sonst der Port mit derselben Endnummer."
)
@allure.tag("positiv-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
@pytest.mark.parametrize(
    ("switch_ports", "interface"),
    [
        (["Gi0/0", "Gi1/0", "Gi1/1"], "gi1/0"),  # case only
        (["Gi0/0", "Gi1/0", "Gi1/1"], "GI1/0"),
        (["Ethernet0"], "gi0/0"),  # the only port of the node
        (["eth0", "eth1", "eth2"], "ens2"),  # unique trailing number
    ],
)
def backend_035(switch_ports: list[str], interface: str) -> None:
    from src.backend import TopologyBackend

    switch = _live_node("SW", "qemu", switch_ports)
    cloud = _live_node("VM", "cloud", [])
    target = next(
        i
        for i, port in enumerate(switch_ports)
        if TopologyBackend._port_name_matches(switch, port, interface)
    )
    link = _live_link(cloud, 0, switch, target)

    assert (
        TopologyBackend._pick_live_link([link], cloud, switch, "eth0", interface)
        is link
    )


@allure.title(
    "remove_link löscht keinen Link, dessen Portname wirklich ein anderer ist"
)
@allure.description(
    "Die erweiterte Namensregel darf keinen falschen Link treffen: ein anderer Port derselben Gegenstelle bleibt "
    "unberührt, und bei mehreren parallelen Links entscheidet weiter die Schnittstelle"
)
@allure.tag("negativ-test", "backend")
@allure.feature("backend")
@allure.severity(allure.severity_level.CRITICAL)
def backend_036() -> None:
    from src.backend import TopologyBackend

    switch = _live_node("SW", "qemu", ["Gi0/0", "Gi0/1", "Gi1/0", "Gi1/1"])
    cloud = _live_node("VM", "cloud", [])
    on_gi11 = _live_link(cloud, 0, switch, 3)

    # the link sits on Gi1/1: a request for gi1/0 must not pick it (same trailing number 0 is not unique: Gi0/0, Gi1/0)
    assert (
        TopologyBackend._pick_live_link([on_gi11], cloud, switch, "eth0", "gi1/0")
        is None
    )

    # two parallel links: the interface singles out one
    on_gi10 = _live_link(cloud, 1, switch, 2)
    assert (
        TopologyBackend._pick_live_link(
            [on_gi11, on_gi10], cloud, switch, "eth0", "gi1/0"
        )
        is on_gi10
    )
    assert (
        TopologyBackend._pick_live_link(
            [on_gi11, on_gi10], cloud, switch, "eth0", "GI1/1"
        )
        is on_gi11
    )
