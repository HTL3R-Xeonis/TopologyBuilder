"""
Tests to validate functionality of src/connections/gns3_connection.py
"""

__license__ = "GNU GPLv3"

from unittest.mock import MagicMock, patch

import allure
import pytest
import requests

from src.connections.gns3_connection import (
    _NODE_START_TIMEOUT_SECONDS,
    GNS3Connection,
)
from src.settings import Settings


def _reset_settings() -> None:
    Settings.ONLY_ON_GNS3 = False
    Settings.ONLY_ON_ESXI = False
    Settings.IS_DRY_RUN = False


@allure.title("_init_project löscht und erstellt das Projekt im Normalbetrieb neu")
@allure.description(
    "Überprüft, dass _init_project ein bestehendes Projekt löscht und neu "
    "erstellt, wenn Settings.IS_DRY_RUN nicht gesetzt ist"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_000() -> None:
    _reset_settings()
    with (
        patch.object(
            GNS3Connection,
            "get",
            return_value=[{"name": "lab", "project_id": "old-id"}],
        ),
        patch.object(GNS3Connection, "delete") as mock_delete,
        patch.object(
            GNS3Connection, "post", return_value={"name": "lab", "project_id": "new-id"}
        ) as mock_post,
    ):
        conn = GNS3Connection("10.20.20.231", 80, "lab")

    mock_delete.assert_called_once_with(
        f"{conn.url}/v2/projects/old-id", timeout=_NODE_START_TIMEOUT_SECONDS
    )
    mock_post.assert_called_once()
    assert conn.project == {"name": "lab", "project_id": "new-id"}


@allure.title(
    "_init_project lässt ein bestehendes Projekt im Dry-Run-Modus unangetastet"
)
@allure.description(
    "Überprüft, dass _init_project im Dry-Run-Modus weder delete noch post "
    "aufruft, sondern das bestehende Projekt read-only zurückgibt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_001() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    try:
        with (
            patch.object(
                GNS3Connection,
                "get",
                return_value=[{"name": "lab", "project_id": "old-id"}],
            ),
            patch.object(GNS3Connection, "delete") as mock_delete,
            patch.object(GNS3Connection, "post") as mock_post,
        ):
            conn = GNS3Connection("10.20.20.231", 80, "lab")
    finally:
        _reset_settings()

    mock_delete.assert_not_called()
    mock_post.assert_not_called()
    assert conn.project == {"name": "lab", "project_id": "old-id"}


@allure.title(
    "_init_project erstellt nichts im Dry-Run-Modus, wenn kein Projekt existiert"
)
@allure.description(
    "Überprüft, dass _init_project im Dry-Run-Modus None zurückgibt, statt "
    "ein neues Projekt anzulegen, wenn noch keines mit dem Namen existiert"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_002() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    try:
        with (
            patch.object(GNS3Connection, "get", return_value=[]),
            patch.object(GNS3Connection, "post") as mock_post,
        ):
            conn = GNS3Connection("10.20.20.231", 80, "lab")
    finally:
        _reset_settings()

    mock_post.assert_not_called()
    assert conn.project is None


@allure.title("start_all_nodes startet jeden Node im Projekt")
@allure.description(
    "Überprüft, dass start_all_nodes für jeden Node im Projekt einen "
    "POST-Request an dessen /start Endpunkt schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_003() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value=[]),
        patch.object(GNS3Connection, "post"),
    ):
        conn = GNS3Connection("10.20.20.231", 80, "lab")
        conn.project = {"project_id": "p1"}

    nodes = [
        {"node_id": "n1", "name": "R1"},
        {"node_id": "n2", "name": "R2"},
    ]
    with (
        patch.object(GNS3Connection, "get", return_value=nodes),
        patch.object(GNS3Connection, "post") as mock_post,
    ):
        conn.start_all_nodes()

    assert mock_post.call_count == 2
    called_urls = {call.args[0] for call in mock_post.call_args_list}
    assert called_urls == {
        f"{conn.url}/v2/projects/p1/nodes/n1/start",
        f"{conn.url}/v2/projects/p1/nodes/n2/start",
    }
    assert all(
        call.kwargs.get("timeout") == 300 for call in mock_post.call_args_list
    ), (
        "node start must use a longer timeout than ordinary metadata POSTs - GNS3 blocks until the node has actually booted"
    )


@allure.title("start_all_nodes überspringt alles im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass start_all_nodes im Dry-Run-Modus keine ESXi/GNS3-API aufruft"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_004() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value=[]),
        patch.object(GNS3Connection, "post"),
    ):
        conn = GNS3Connection("10.20.20.231", 80, "lab")
        conn.project = {"project_id": "p1"}

    Settings.IS_DRY_RUN = True
    try:
        with patch.object(GNS3Connection, "get") as mock_get:
            conn.start_all_nodes()
    finally:
        _reset_settings()

    mock_get.assert_not_called()


@allure.title("get_version fragt die Versions-Info ohne Projekt-Kontext ab")
@allure.description(
    "Überprüft, dass get_version einen reinen Read-Only-GET an /v2/version "
    "sendet, ohne ein GNS3Connection-Objekt (und damit ohne dessen "
    "Projekt-Init-Nebeneffekt) zu benötigen"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_005() -> None:
    with patch.object(
        GNS3Connection, "get", return_value={"version": "2.2.61"}
    ) as mock_get:
        version = GNS3Connection.get_version("10.20.20.231", 80)

    mock_get.assert_called_once_with("http://10.20.20.231:80/v2/version")
    assert version == {"version": "2.2.61"}


@allure.title("list_all_projects listet alle Projekte ohne Projekt-Kontext")
@allure.description(
    "Überprüft, dass list_all_projects einen reinen Read-Only-GET an "
    "/v2/projects sendet"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_006() -> None:
    projects = [{"project_id": "p1", "name": "lab"}]
    with patch.object(GNS3Connection, "get", return_value=projects) as mock_get:
        result = GNS3Connection.list_all_projects("10.20.20.231", 80)

    mock_get.assert_called_once_with("http://10.20.20.231:80/v2/projects")
    assert result == projects


@allure.title("list_project_nodes listet die Nodes eines Projekts")
@allure.description(
    "Überprüft, dass list_project_nodes einen reinen Read-Only-GET an "
    "/v2/projects/{id}/nodes sendet"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_007() -> None:
    nodes = [{"node_id": "n1", "name": "R1", "status": "started"}]
    with patch.object(GNS3Connection, "get", return_value=nodes) as mock_get:
        result = GNS3Connection.list_project_nodes("10.20.20.231", 80, "p1")

    mock_get.assert_called_once_with("http://10.20.20.231:80/v2/projects/p1/nodes")
    assert result == nodes


@allure.title("list_project_links listet die Links eines Projekts")
@allure.description(
    "Überprüft, dass list_project_links einen reinen Read-Only-GET an "
    "/v2/projects/{id}/links sendet"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_008() -> None:
    links = [{"nodes": [{"node_id": "n1"}, {"node_id": "n2"}]}]
    with patch.object(GNS3Connection, "get", return_value=links) as mock_get:
        result = GNS3Connection.list_project_links("10.20.20.231", 80, "p1")

    mock_get.assert_called_once_with("http://10.20.20.231:80/v2/projects/p1/links")
    assert result == links


def _make_incremental_connection(
    existing_project, existing_nodes, existing_links
) -> GNS3Connection:
    """
    Constructs a real GNS3Connection in incremental mode, with 'get' mocked
    to serve the given existing project/nodes/links.
    """

    def fake_get(url: str, *args, **kwargs):
        if url.endswith("/v2/projects"):
            return [existing_project] if existing_project else []
        if url.endswith("/nodes"):
            return existing_nodes
        if url.endswith("/links"):
            return existing_links
        raise AssertionError(f"unexpected GET {url}")

    with patch.object(GNS3Connection, "get", side_effect=fake_get):
        return GNS3Connection("10.20.20.231", 80, "lab", incremental=True)


@allure.title(
    "Incremental GNS3Connection reused ein bestehendes Projekt ohne es zu löschen"
)
@allure.description(
    "Überprüft, dass ein im incremental-Modus konstruiertes GNS3Connection "
    "ein bestehendes, bereits geöffnetes Projekt unverändert übernimmt, "
    "ohne delete oder post aufzurufen"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_009() -> None:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    with (
        patch.object(GNS3Connection, "delete") as mock_delete,
        patch.object(GNS3Connection, "post") as mock_post,
    ):
        conn = _make_incremental_connection(existing_project, [], [])

    mock_delete.assert_not_called()
    mock_post.assert_not_called()
    assert conn.project == existing_project


@allure.title(
    "create_node reused einen bereits existierenden GNS3-Node im incremental-Modus"
)
@allure.description(
    "Überprüft, dass create_node im incremental-Modus einen bereits "
    "existierenden Node (gleicher Name) unverändert zurückgibt, statt "
    "einen zweiten, doppelten Node anzulegen"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_010() -> None:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    existing_node = {"node_id": "n1", "name": "R1", "status": "started"}
    with (
        patch.object(GNS3Connection, "delete"),
        patch.object(GNS3Connection, "post") as mock_post,
    ):
        conn = _make_incremental_connection(existing_project, [existing_node], [])

    node = MagicMock()
    node.name = "R1"

    result = conn.create_node(node)

    mock_post.assert_not_called()
    assert result == existing_node
    assert node.gns3_node_info == existing_node


@allure.title(
    "connect_nodes überspringt einen bereits bestehenden Link im incremental-Modus"
)
@allure.description(
    "Überprüft, dass connect_nodes im incremental-Modus keinen neuen Link "
    "anlegt, wenn zwischen den beiden Node-IDs bereits ein Link existiert"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_011() -> None:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    existing_link = {"nodes": [{"node_id": "n1"}, {"node_id": "n2"}]}
    with (
        patch.object(GNS3Connection, "delete"),
        patch.object(GNS3Connection, "post") as mock_post,
    ):
        conn = _make_incremental_connection(existing_project, [], [existing_link])

    node_1 = MagicMock()
    node_1.name = "R1"
    node_1.gns3_node_info = {"node_id": "n1"}
    node_2 = MagicMock()
    node_2.name = "R2"
    node_2.gns3_node_info = {"node_id": "n2"}
    node_1.get_interface.return_value = MagicMock(name="gi0/0")
    node_2.get_interface.return_value = MagicMock(name="gi0/0")

    result = conn.connect_nodes(node_1, node_2)

    mock_post.assert_not_called()
    assert result is None


@allure.title("set_node_positions gibt jedem Node im Graph eine eigene Position")
@allure.description(
    "Überprüft, dass set_node_positions für jeden Node im Graph eine "
    "eigene (x, y)-Position berechnet (über das Force-Directed-Layout aus "
    "src.graph.layout), statt dass alle Nodes im GNS3 Web UI übereinander "
    "landen, und dass _position_for diese Positionen danach zurückgibt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_012() -> None:
    from src.graph import Graph

    Settings.API.LITERAL_API_VALUES = True
    graph = Graph(
        [{"image": "VPCS", "role": "ROUTER", "names": ["R1", "R2", "R3"]}],
        [["R1", "gi0/0", "R2", "gi0/0"], ["R2", "gi0/1", "R3", "gi0/0"]],
    )

    conn = GNS3Connection.__new__(GNS3Connection)
    conn.set_node_positions(graph)

    positions = [conn._position_for(name) for name in ("R1", "R2", "R3")]
    assert len(set(positions)) == 3


@allure.title(
    "_position_for fällt auf (0, 0) zurück, wenn keine Position berechnet wurde"
)
@allure.description(
    "Überprüft, dass _position_for (0, 0) zurückgibt, wenn "
    "set_node_positions nie aufgerufen wurde oder der Node nicht im "
    "verwendeten Graph war"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_013() -> None:
    conn = GNS3Connection.__new__(GNS3Connection)
    assert conn._position_for("R1") == (0, 0)


def _make_node_info(name: str, port_names: list[str]) -> dict:
    return {
        "name": name,
        "ports": [{"name": port_name} for port_name in port_names],
    }


def _make_interface(name: str, parent_name: str = "R1") -> MagicMock:
    intf = MagicMock()
    intf.name = name
    intf.parent.name = parent_name
    return intf


@allure.title("_get_adapter findet einen exakten Namens-Match")
@allure.description(
    "Überprüft, dass _get_adapter bei einer Namensübereinstimmung "
    "(Groß-/Kleinschreibung egal) diesen Port zurückgibt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_014() -> None:
    node_info = _make_node_info("R1", ["Gi0/0", "Gi0/1"])
    adapter = GNS3Connection._get_adapter(node_info, _make_interface("gi0/1"))
    assert adapter["name"] == "Gi0/1"


@allure.title("_get_adapter fällt auf den einzigen Port zurück")
@allure.description(
    "Überprüft, dass _get_adapter bei einem Node mit genau einem Port "
    "diesen zurückgibt, auch wenn sein Name nicht mit der Topology-"
    "Config übereinstimmt (z.B. VPCS' 'Ethernet0' vs. 'gi0/0')"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_015() -> None:
    node_info = _make_node_info("PC1", ["Ethernet0"])
    adapter = GNS3Connection._get_adapter(node_info, _make_interface("gi0/0", "PC1"))
    assert adapter["name"] == "Ethernet0"


@allure.title("_get_adapter fällt auf eine eindeutige Portnummer zurück")
@allure.description(
    "Überprüft, dass _get_adapter bei mehreren Ports ohne Namens-Match "
    "einen Port über die übereinstimmende, eindeutige Trailing-Portnummer "
    "findet (z.B. Config 'gi0/2' vs. Template-Port 'Ethernet2'); die "
    "automatische Korrektur wird in der übergebenen Warnungsliste vermerkt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_016() -> None:
    node_info = _make_node_info("R1", ["Ethernet0", "Ethernet1", "Ethernet2"])
    warnings: list[str] = []
    adapter = GNS3Connection._get_adapter(node_info, _make_interface("gi0/2"), warnings)
    assert adapter["name"] == "Ethernet2"
    assert len(warnings) == 1
    assert "gi0/2" in warnings[0] and "Ethernet2" in warnings[0]


@allure.title("_get_adapter wirft einen Fehler, wenn kein Port zugeordnet werden kann")
@allure.description(
    "Überprüft, dass _get_adapter einen ValueError wirft, wenn weder ein "
    "Namens-Match noch ein eindeutiger Portnummer-Match möglich ist"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_017() -> None:
    node_info = _make_node_info("R1", ["Ethernet0", "Ethernet1"])
    with pytest.raises(ValueError, match="gi0/5"):
        GNS3Connection._get_adapter(node_info, _make_interface("gi0/5"))


@allure.title("start_all_nodes versucht jeden Node, auch nach einem fehlgeschlagenen")
@allure.description(
    "Überprüft, dass start_all_nodes bei einem fehlschlagenden Node "
    "trotzdem weiterhin versucht, jeden übrigen Node zu starten, statt "
    "beim ersten Fehler komplett abzubrechen, und am Ende einen "
    "RuntimeError mit genau den fehlgeschlagenen Namen wirft"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_018() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value=[]),
        patch.object(GNS3Connection, "post"),
    ):
        conn = GNS3Connection("10.20.20.231", 80, "lab")
        conn.project = {"project_id": "p1"}

    nodes = [
        {"node_id": "n1", "name": "R1"},
        {"node_id": "n2", "name": "R2"},
        {"node_id": "n3", "name": "R3"},
    ]

    def fake_post(url, *args, **kwargs):
        if "n2" in url:
            raise requests.exceptions.HTTPError("500 server error")
        return {}

    with (
        patch.object(GNS3Connection, "get", return_value=nodes),
        patch.object(GNS3Connection, "post", side_effect=fake_post) as mock_post,
        pytest.raises(RuntimeError, match=r"Failed to start 1/3 node\(s\)"),
    ):
        conn.start_all_nodes()

    assert mock_post.call_count == 3
    started_urls = {call.args[0] for call in mock_post.call_args_list}
    assert started_urls == {
        f"{conn.url}/v2/projects/p1/nodes/n1/start",
        f"{conn.url}/v2/projects/p1/nodes/n2/start",
        f"{conn.url}/v2/projects/p1/nodes/n3/start",
    }


@allure.title(
    "start_all_nodes wiederholt einen Node-Start nach einer Console-Port-Kollision"
)
@allure.description(
    "Überprüft, dass start_all_nodes bei einem Fehler, der wie eine "
    "Console-Port-Kollision aussieht (z.B. 'address already in use'), "
    "den Node-Start einmal nach kurzer Wartezeit wiederholt, und den "
    "Node bei Erfolg des zweiten Versuchs NICHT als fehlgeschlagen zählt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_019() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value=[]),
        patch.object(GNS3Connection, "post"),
    ):
        conn = GNS3Connection("10.20.20.231", 80, "lab")
        conn.project = {"project_id": "p1"}

    nodes = [{"node_id": "n1", "name": "R1"}]
    responses = [requests.exceptions.HTTPError("address already in use"), {}]

    with (
        patch.object(GNS3Connection, "get", return_value=nodes),
        patch.object(GNS3Connection, "post", side_effect=responses) as mock_post,
        patch("src.connections.gns3_connection.time.sleep") as mock_sleep,
    ):
        conn.start_all_nodes()

    assert mock_post.call_count == 2
    mock_sleep.assert_called_once()


@allure.title("is_console_port_collision_error erkennt die bekannten Fehlersignaturen")
@allure.description(
    "Überprüft, dass is_console_port_collision_error True für Fehler mit "
    "'already in use' oder 'errno 98' liefert (Groß-/Kleinschreibung "
    "egal), und False für andere Fehler"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_020() -> None:
    from src.connections.gns3_connection import is_console_port_collision_error

    assert is_console_port_collision_error(Exception("Address already in use"))
    assert is_console_port_collision_error(Exception("[Errno 98] ..."))
    assert not is_console_port_collision_error(Exception("500 server error"))


@allure.title(
    "_create_ports_mapping schließt Interfaces auf einem direkten ESXi-ESXi-Link aus"
)
@allure.description(
    "Überprüft, dass _create_ports_mapping ein Interface, dessen Nachbar "
    "ebenfalls auf ESXi läuft (direkter ESXi-zu-ESXi-Link, siehe "
    "Graph._assign_vlans), nicht in die Ports-Mapping aufnimmt - diese "
    "VLAN wird nie über die GNS3-VM geroutet, braucht also keinen Port auf "
    "dem Cloud-Node"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_021() -> None:
    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    Settings.API.LITERAL_API_VALUES = True

    node_a = GenericNode("Ubuntu-Server", "VM", "VM_A")
    interface_a = node_a.add_interface("ens160")
    shared_vlan = VirtualLan("VM_A", "ens160")
    interface_a.vlan = shared_vlan

    node_b = GenericNode("Ubuntu-Server", "VM", "VM_B")
    interface_b = node_b.add_interface("ens160")
    interface_b.vlan = shared_vlan

    interface_a.connect_to(node_b)
    interface_b.connect_to(node_a)

    assert GNS3Connection._create_ports_mapping(node_a) == []


@allure.title(
    "_create_ports_mapping behält Interfaces auf einem ESXi-GNS3-Link, auch bei gemischten Nodes"
)
@allure.description(
    "Überprüft, dass ein ESXi-Node mit zwei Interfaces - eines auf einem "
    "direkten ESXi-ESXi-Link, eines auf einem Link zu einem GNS3-Node - nur "
    "das zweite Interface in die Ports-Mapping aufnimmt, statt beide oder "
    "keines"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_022() -> None:
    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    Settings.API.LITERAL_API_VALUES = True

    esxi_node = GenericNode("Ubuntu-Server", "VM", "PC4")
    direct_interface = esxi_node.add_interface("gi0/0")
    direct_vlan = VirtualLan("PC4", "gi0/0")
    direct_interface.vlan = direct_vlan

    other_esxi_node = GenericNode("Ubuntu-Server", "VM", "PC5")
    other_interface = other_esxi_node.add_interface("gi0/0")
    other_interface.vlan = direct_vlan
    direct_interface.connect_to(other_esxi_node)
    other_interface.connect_to(esxi_node)

    bridged_interface = esxi_node.add_interface("gi0/1")
    bridged_interface.vlan = VirtualLan("PC4", "gi0/1")
    gns3_node = GenericNode("Cisco IOSv 15.6(1)T", "ROUTER", "R1")
    bridged_interface.connect_to(gns3_node)

    ports_mapping = GNS3Connection._create_ports_mapping(esxi_node)

    assert [port["name"] for port in ports_mapping] == ["gi0/1"]
    assert ports_mapping[0]["port_number"] == 0


@allure.title(
    "create_node erstellt keinen Cloud-Node, wenn alle Edges eines ESXi-Nodes direkte ESXi-ESXi-Links sind"
)
@allure.description(
    "Überprüft, dass create_node None zurückgibt und keinen POST-Request "
    "schickt, wenn ein ESXi-Node ausschließlich direkte ESXi-ESXi-Links "
    "hat - er braucht dann gar keinen Cloud-Node in GNS3"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_023() -> None:
    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    _reset_settings()
    Settings.API.LITERAL_API_VALUES = True

    node_a = GenericNode("Ubuntu-Server", "VM", "VM_A")
    interface_a = node_a.add_interface("ens160")
    shared_vlan = VirtualLan("VM_A", "ens160")
    interface_a.vlan = shared_vlan

    node_b = GenericNode("Ubuntu-Server", "VM", "VM_B")
    interface_b = node_b.add_interface("ens160")
    interface_b.vlan = shared_vlan
    interface_a.connect_to(node_b)
    interface_b.connect_to(node_a)

    conn = GNS3Connection.__new__(GNS3Connection)
    conn.incremental = False

    with patch.object(GNS3Connection, "post") as mock_post:
        result = conn.create_node(node_a)

    mock_post.assert_not_called()
    assert result is None


@allure.title(
    "_get_template findet ein Template trotz Groß-/Kleinschreibung und Leerzeichen"
)
@allure.description(
    "Überprüft, dass _get_template Templates case- und whitespace-"
    "unabhängig matcht (siehe normalize_template_name) - genauso wie "
    "Environment.get_environment es bereits bei der Validierung tut, "
    "damit ein Image, das die Validierung passiert hat, hier nicht an "
    "einem exakten String-Vergleich scheitert"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_024() -> None:
    conn = GNS3Connection.__new__(GNS3Connection)
    conn.url = "http://10.20.20.231:80"
    conn.ip = "10.20.20.231"

    templates = [
        {"name": "Cisco IOSv 15.6(1) T", "template_id": "t1", "builtin": False}
    ]
    with patch.object(GNS3Connection, "get", return_value=templates):
        result = conn._get_template("Cisco IOSv 15.6(1)T")

    assert result["template_id"] == "t1"


@allure.title("_get_template wirft ValueError, wenn kein Template passt")
@allure.description(
    "Überprüft, dass _get_template weiterhin einen ValueError wirft, "
    "wenn selbst nach der whitespace/case-toleranten Normalisierung kein "
    "Template-Name übereinstimmt"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_025() -> None:
    conn = GNS3Connection.__new__(GNS3Connection)
    conn.url = "http://10.20.20.231:80"
    conn.ip = "10.20.20.231"

    templates = [{"name": "VPCS", "template_id": "t1", "builtin": True}]
    with (
        patch.object(GNS3Connection, "get", return_value=templates),
        pytest.raises(ValueError),
    ):
        conn._get_template("Nonexistent Template")


@allure.title("delete_project löscht ein existierendes Projekt")
@allure.description(
    "Überprüft, dass delete_project das Projekt per Namen findet und "
    "einen DELETE-Request an dessen project_id schickt, statt es (wie "
    "GNS3Connection's Konstruktor) nur zu leeren und neu anzulegen"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_026() -> None:
    _reset_settings()
    projects = [{"name": "lab", "project_id": "p1"}]
    with (
        patch.object(GNS3Connection, "get", return_value=projects),
        patch.object(GNS3Connection, "delete") as mock_delete,
    ):
        result = GNS3Connection.delete_project("10.20.20.231", 80, "lab")

    # deleting a project stops its running nodes first: the long timeout, not the 5 s default
    mock_delete.assert_called_once_with(
        "http://10.20.20.231:80/v2/projects/p1", timeout=_NODE_START_TIMEOUT_SECONDS
    )
    assert result is True


@allure.title("delete_project ist ein No-Op, wenn kein Projekt mit dem Namen existiert")
@allure.description(
    "Überprüft, dass delete_project False zurückgibt und keinen "
    "DELETE-Request schickt, wenn kein Projekt mit dem gesuchten Namen "
    "existiert"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_027() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value=[]),
        patch.object(GNS3Connection, "delete") as mock_delete,
    ):
        result = GNS3Connection.delete_project("10.20.20.231", 80, "lab")

    mock_delete.assert_not_called()
    assert result is False


@allure.title("delete_project löscht nichts im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass delete_project im Dry-Run-Modus keinen DELETE-Request "
    "schickt, obwohl ein passendes Projekt existiert"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_028() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    projects = [{"name": "lab", "project_id": "p1"}]
    try:
        with (
            patch.object(GNS3Connection, "get", return_value=projects),
            patch.object(GNS3Connection, "delete") as mock_delete,
        ):
            result = GNS3Connection.delete_project("10.20.20.231", 80, "lab")
    finally:
        _reset_settings()

    mock_delete.assert_not_called()
    assert result is True


@allure.title("delete_node schickt einen DELETE-Request an den richtigen Node-Endpoint")
@allure.description(
    "Überprüft, dass delete_node() ein DELETE an "
    "/v2/projects/{project_id}/nodes/{node_id} schickt, ohne das Projekt "
    "oder andere Nodes zu berühren"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_029() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "delete") as mock_delete,
    ):
        GNS3Connection.delete_node("10.20.20.231", 80, "proj-1", "node-1")

    mock_delete.assert_called_once_with(
        "http://10.20.20.231:80/v2/projects/proj-1/nodes/node-1",
        timeout=_NODE_START_TIMEOUT_SECONDS,
    )


@allure.title("delete_node löscht nichts im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass delete_node im Dry-Run-Modus keinen DELETE-Request schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_030() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    try:
        with patch.object(GNS3Connection, "delete") as mock_delete:
            GNS3Connection.delete_node("10.20.20.231", 80, "proj-1", "node-1")
    finally:
        _reset_settings()

    mock_delete.assert_not_called()


@allure.title("delete_node wirft RuntimeError, wenn der DELETE-Request fehlschlägt")
@allure.description(
    "Überprüft, dass ein HTTPError von delete() als RuntimeError "
    "weitergegeben wird, statt unbehandelt durchzuschlagen"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_031() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(
            GNS3Connection, "delete", side_effect=requests.exceptions.HTTPError()
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.delete_node("10.20.20.231", 80, "proj-1", "node-1")


@allure.title("delete_link schickt einen DELETE-Request an den richtigen Link-Endpoint")
@allure.description(
    "Überprüft, dass delete_link() ein DELETE an "
    "/v2/projects/{project_id}/links/{link_id} schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_032() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "delete") as mock_delete,
    ):
        GNS3Connection.delete_link("10.20.20.231", 80, "proj-1", "link-1")

    mock_delete.assert_called_once_with(
        "http://10.20.20.231:80/v2/projects/proj-1/links/link-1"
    )


@allure.title("delete_link löscht nichts im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass delete_link im Dry-Run-Modus keinen DELETE-Request schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_033() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    try:
        with patch.object(GNS3Connection, "delete") as mock_delete:
            GNS3Connection.delete_link("10.20.20.231", 80, "proj-1", "link-1")
    finally:
        _reset_settings()

    mock_delete.assert_not_called()


@allure.title("start_node schickt einen POST-Request an den richtigen Start-Endpoint")
@allure.description(
    "Überprüft, dass start_node() ein POST an "
    "/v2/projects/{project_id}/nodes/{node_id}/start schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_034() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "post") as mock_post,
    ):
        GNS3Connection.start_node("10.20.20.231", 80, "proj-1", "node-1")

    mock_post.assert_called_once_with(
        "http://10.20.20.231:80/v2/projects/proj-1/nodes/node-1/start",
        timeout=_NODE_START_TIMEOUT_SECONDS,
    )


@allure.title("start_node startet nichts im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass start_node im Dry-Run-Modus keinen POST-Request schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_035() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    try:
        with patch.object(GNS3Connection, "post") as mock_post:
            GNS3Connection.start_node("10.20.20.231", 80, "proj-1", "node-1")
    finally:
        _reset_settings()

    mock_post.assert_not_called()


@allure.title("start_node wirft RuntimeError, wenn der POST-Request fehlschlägt")
@allure.description(
    "Überprüft, dass ein HTTPError von post() als RuntimeError "
    "weitergegeben wird, statt unbehandelt durchzuschlagen"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_036() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(
            GNS3Connection, "post", side_effect=requests.exceptions.HTTPError()
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.start_node("10.20.20.231", 80, "proj-1", "node-1")


@allure.title("stop_node schickt einen POST-Request an den richtigen Stop-Endpoint")
@allure.description(
    "Überprüft, dass stop_node() ein POST an "
    "/v2/projects/{project_id}/nodes/{node_id}/stop schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_037() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "post") as mock_post,
    ):
        GNS3Connection.stop_node("10.20.20.231", 80, "proj-1", "node-1")

    mock_post.assert_called_once_with(
        "http://10.20.20.231:80/v2/projects/proj-1/nodes/node-1/stop"
    )


@allure.title("stop_node stoppt nichts im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass stop_node im Dry-Run-Modus keinen POST-Request schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_038() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    try:
        with patch.object(GNS3Connection, "post") as mock_post:
            GNS3Connection.stop_node("10.20.20.231", 80, "proj-1", "node-1")
    finally:
        _reset_settings()

    mock_post.assert_not_called()


@allure.title("stop_node wirft RuntimeError, wenn der POST-Request fehlschlägt")
@allure.description(
    "Überprüft, dass ein HTTPError von post() als RuntimeError "
    "weitergegeben wird, statt unbehandelt durchzuschlagen"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_039() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(
            GNS3Connection, "post", side_effect=requests.exceptions.HTTPError()
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.stop_node("10.20.20.231", 80, "proj-1", "node-1")


@allure.title("reload_node schickt einen POST-Request an den richtigen Reload-Endpoint")
@allure.description(
    "Überprüft, dass reload_node() ein POST an "
    "/v2/projects/{project_id}/nodes/{node_id}/reload schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_040() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "post") as mock_post,
    ):
        GNS3Connection.reload_node("10.20.20.231", 80, "proj-1", "node-1")

    mock_post.assert_called_once_with(
        "http://10.20.20.231:80/v2/projects/proj-1/nodes/node-1/reload",
        timeout=_NODE_START_TIMEOUT_SECONDS,
    )


@allure.title("reload_node lädt nichts neu im Dry-Run-Modus")
@allure.description(
    "Überprüft, dass reload_node im Dry-Run-Modus keinen POST-Request schickt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_041() -> None:
    _reset_settings()
    Settings.IS_DRY_RUN = True
    try:
        with patch.object(GNS3Connection, "post") as mock_post:
            GNS3Connection.reload_node("10.20.20.231", 80, "proj-1", "node-1")
    finally:
        _reset_settings()

    mock_post.assert_not_called()


@allure.title("reload_node wirft RuntimeError, wenn der POST-Request fehlschlägt")
@allure.description(
    "Überprüft, dass ein HTTPError von post() als RuntimeError "
    "weitergegeben wird, statt unbehandelt durchzuschlagen"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_042() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(
            GNS3Connection, "post", side_effect=requests.exceptions.HTTPError()
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.reload_node("10.20.20.231", 80, "proj-1", "node-1")


@allure.title("ensure_project_open reopens a closed project before a mutating call")
@allure.description(
    "Überprüft, dass ensure_project_open() das Projekt per POST /open "
    "neu öffnet, wenn GET den Status 'closed' meldet"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_043() -> None:
    _reset_settings()
    with (
        patch.object(
            GNS3Connection, "get", return_value={"status": "closed"}
        ) as mock_get,
        patch.object(GNS3Connection, "post") as mock_post,
    ):
        GNS3Connection.ensure_project_open("10.20.20.231", 80, "proj-1")

    mock_get.assert_called_once_with("http://10.20.20.231:80/v2/projects/proj-1")
    mock_post.assert_called_once_with("http://10.20.20.231:80/v2/projects/proj-1/open")


@allure.title("ensure_project_open does nothing when the project is already open")
@allure.description(
    "Überprüft, dass ensure_project_open() keinen POST /open schickt, "
    "wenn GET den Status 'opened' meldet"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_044() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "post") as mock_post,
    ):
        GNS3Connection.ensure_project_open("10.20.20.231", 80, "proj-1")

    mock_post.assert_not_called()


@allure.title("delete_node reopens the project first if it was closed")
@allure.description(
    "End-to-end-Test des real beobachteten Fehlers: delete_node() ruft "
    "ensure_project_open() auf, bevor es den eigentlichen DELETE-Request "
    "schickt - ein geschlossenes Projekt wird transparent neu geöffnet "
    "statt mit 403 'The project is not opened' fehlzuschlagen"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_045() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "closed"}),
        patch.object(GNS3Connection, "post") as mock_post,
        patch.object(GNS3Connection, "delete") as mock_delete,
    ):
        GNS3Connection.delete_node("10.20.20.231", 80, "proj-1", "node-1")

    mock_post.assert_called_once_with("http://10.20.20.231:80/v2/projects/proj-1/open")
    mock_delete.assert_called_once_with(
        "http://10.20.20.231:80/v2/projects/proj-1/nodes/node-1",
        timeout=_NODE_START_TIMEOUT_SECONDS,
    )


@allure.title("ensure_project_open raises RuntimeError when the status check fails")
@allure.description(
    "Überprüft, dass ein HTTPError von get() als RuntimeError "
    "weitergegeben wird, statt unbehandelt durchzuschlagen"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_046() -> None:
    _reset_settings()
    with (
        patch.object(
            GNS3Connection, "get", side_effect=requests.exceptions.HTTPError()
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.ensure_project_open("10.20.20.231", 80, "proj-1")


@allure.title("ensure_project_open raises RuntimeError when reopening fails")
@allure.description(
    "Überprüft, dass ein HTTPError von post() beim erneuten Öffnen als "
    "RuntimeError weitergegeben wird, statt unbehandelt durchzuschlagen"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_047() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "closed"}),
        patch.object(
            GNS3Connection, "post", side_effect=requests.exceptions.HTTPError()
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.ensure_project_open("10.20.20.231", 80, "proj-1")


@allure.title(
    "delete_node passes a generous timeout, not APIHandler.delete's default 5s"
)
@allure.description(
    "Regression test: delete_node used to send its DELETE request with "
    "no timeout override at all, hitting APIHandler.delete's hardcoded "
    "5s default - real infrastructure confirmed GNS3 can genuinely take "
    "much longer than that to delete a node (it has to stop the node's "
    "live process first, the same kind of wait start_node/reload_node "
    "already account for), causing a real TimeoutError/502 even though "
    "the delete had actually succeeded server-side moments later. "
    "Überprüft, dass delete_node jetzt denselben großzügigen Timeout wie "
    "start_node/reload_node übergibt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_048() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "delete") as mock_delete,
    ):
        GNS3Connection.delete_node("10.20.20.231", 80, "proj-1", "node-1")

    _, kwargs = mock_delete.call_args
    assert kwargs["timeout"] == _NODE_START_TIMEOUT_SECONDS


@allure.title(
    "delete_node's TimeoutError still propagates if it's ever genuinely exceeded"
)
@allure.description(
    "Überprüft, dass ein TimeoutError von delete() weiterhin unverändert "
    "durchschlägt (delete_node wickelt nur HTTPError in RuntimeError ein, "
    "dasselbe Verhalten wie start_node/reload_node schon immer hatten) - "
    "TopologyOperator's eigene main.py fängt TimeoutError bereits auf "
    "Endpoint-Ebene ab, dieselbe bewusste Aufgabenteilung bleibt hier "
    "unverändert"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_049() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "delete", side_effect=TimeoutError()),
        pytest.raises(TimeoutError),
    ):
        GNS3Connection.delete_node("10.20.20.231", 80, "proj-1", "node-1")


def _nodes_with_ports():
    ports = [
        {"name": "Gi0/0", "adapter_number": 0, "port_number": 0},
        {"name": "Gi0/1", "adapter_number": 1, "port_number": 0},
    ]
    node_1 = MagicMock()
    node_1.name = "R1"
    node_1.gns3_node_info = {"node_id": "n1", "name": "R1", "ports": ports}
    node_2 = MagicMock()
    node_2.name = "R2"
    node_2.gns3_node_info = {"node_id": "n2", "name": "R2", "ports": ports}
    return node_1, node_2


def _interface(name: str) -> MagicMock:
    interface = MagicMock()
    interface.name = name
    return interface


@allure.title(
    "connect_nodes legt im incremental-Modus einen zweiten, parallelen Link an"
)
@allure.description(
    "Überprüft, dass connect_nodes im incremental-Modus den Link über Gi0/1 anlegt, obwohl zwischen "
    "denselben beiden Nodes schon ein Link über Gi0/0 existiert - früher wurde jeder weitere Link "
    "zwischen zwei Nodes übersprungen, so dass er zwar in der YAML stand, aber nie in GNS3 entstand"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_050() -> None:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    existing_link = {
        "nodes": [
            {"node_id": "n1", "adapter_number": 0, "port_number": 0},
            {"node_id": "n2", "adapter_number": 0, "port_number": 0},
        ]
    }
    with patch.object(GNS3Connection, "delete"), patch.object(GNS3Connection, "post"):
        conn = _make_incremental_connection(existing_project, [], [existing_link])
    node_1, node_2 = _nodes_with_ports()

    with patch.object(
        GNS3Connection, "post", return_value={"link_id": "new"}
    ) as mock_post:
        parallel = conn.connect_nodes(
            node_1, node_2, _interface("Gi0/1"), _interface("Gi0/1")
        )
        existing = conn.connect_nodes(
            node_1, node_2, _interface("Gi0/0"), _interface("Gi0/0")
        )

    assert parallel == {"link_id": "new"}
    payload = mock_post.call_args.kwargs["json"]["nodes"]
    assert [(n["adapter_number"], n["port_number"]) for n in payload] == [
        (1, 0),
        (1, 0),
    ]
    assert existing is None  # the link over Gi0/0 is already there
    mock_post.assert_called_once()


@allure.title(
    "_link_exists unterscheidet mehrere Links zwischen denselben Nodes nach den Ports"
)
@allure.description(
    "Überprüft, dass _link_exists ohne Ports wie bisher jeden Link des Paars zählt, mit Ports nur den "
    "Link, der genau diese Ports benutzt, und bei Links ohne Port-Angabe weiterhin pro Paar entscheidet"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_051() -> None:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    with_ports = {
        "nodes": [
            {"node_id": "n1", "adapter_number": 0, "port_number": 0},
            {"node_id": "n2", "adapter_number": 0, "port_number": 0},
        ]
    }
    with patch.object(GNS3Connection, "delete"), patch.object(GNS3Connection, "post"):
        conn = _make_incremental_connection(existing_project, [], [with_ports])

    assert conn._link_exists("n1", "n2")
    assert conn._link_exists("n2", "n1", (0, 0), (0, 0))
    assert not conn._link_exists("n1", "n2", (1, 0), (1, 0))
    assert not conn._link_exists("n1", "n3")

    without_ports = {"nodes": [{"node_id": "n1"}, {"node_id": "n2"}]}
    with patch.object(GNS3Connection, "delete"), patch.object(GNS3Connection, "post"):
        conn = _make_incremental_connection(existing_project, [], [without_ports])
    assert conn._link_exists(
        "n1", "n2", (1, 0), (1, 0)
    )  # nothing to tell links apart: one per pair


def _get_side_effect(project_status: str, listing: list[dict]):
    """GNS3Connection.get's URL tells ensure_project_open's own probe apart from the gone-check's own listing call."""

    def fake_get(url: str, *args, **kwargs):
        if url.endswith(("/nodes", "/links")):
            return listing
        return {"status": project_status}

    return fake_get


@allure.title(
    "delete_node tolerates an error GNS3 answers for a delete it processed anyway"
)
@allure.description(
    "Real bug found live: GNS3 can answer an error to a delete request it "
    "processed regardless (e.g. a concurrent request on the same project at "
    "that moment) - confirming the node is really gone must not still raise"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_052() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", side_effect=_get_side_effect("opened", [])),
        patch.object(
            GNS3Connection, "delete", side_effect=requests.exceptions.HTTPError()
        ),
    ):
        GNS3Connection.delete_node("10.20.20.231", 80, "proj-1", "node-1")


@allure.title("delete_node still raises when the node genuinely is not gone")
@allure.description(
    "The tolerance added for the case above must not swallow a real failure - "
    "if the node is still listed, the original RuntimeError still propagates"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_053() -> None:
    _reset_settings()
    with (
        patch.object(
            GNS3Connection,
            "get",
            side_effect=_get_side_effect("opened", [{"node_id": "node-1"}]),
        ),
        patch.object(
            GNS3Connection, "delete", side_effect=requests.exceptions.HTTPError()
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.delete_node("10.20.20.231", 80, "proj-1", "node-1")


@allure.title(
    "delete_link tolerates an error GNS3 answers for a delete it processed anyway"
)
@allure.description(
    "Same reasoning as delete_node's own tolerance, for a link instead of a node"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_054() -> None:
    _reset_settings()
    with (
        patch.object(GNS3Connection, "get", side_effect=_get_side_effect("opened", [])),
        patch.object(
            GNS3Connection, "delete", side_effect=requests.exceptions.HTTPError()
        ),
    ):
        GNS3Connection.delete_link("10.20.20.231", 80, "proj-1", "link-1")


@allure.title("delete_link still raises when the link genuinely is not gone")
@allure.description(
    "Same reasoning as delete_node's own regression guard, for a link instead of a node"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_055() -> None:
    _reset_settings()
    with (
        patch.object(
            GNS3Connection,
            "get",
            side_effect=_get_side_effect("opened", [{"link_id": "link-1"}]),
        ),
        patch.object(
            GNS3Connection, "delete", side_effect=requests.exceptions.HTTPError()
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.delete_link("10.20.20.231", 80, "proj-1", "link-1")


class _FakeGns3Api:
    """
    Fake of the GNS3 nodes API for the Cloud port tests. Like GNS3 it derives the node's ``ports`` from
    ``properties.ports_mapping`` on every update (adapter 0, port_number and name per entry).
    """

    def __init__(self, nodes: list[dict], refuse_status: int | None = None) -> None:
        self.nodes = {n["node_id"]: n for n in nodes}
        self.refuse_status = refuse_status
        self.puts: list[tuple[str, dict]] = []
        self.regenerate_ports_on_put = True

    @staticmethod
    def ports_of(mapping: list[dict]) -> list[dict]:
        return [
            {
                "adapter_number": 0,
                "port_number": port["port_number"],
                "name": port["name"],
                "link_type": "ethernet",
            }
            for port in mapping
        ]

    def put(self, url: str, json: dict | None = None, **kwargs):
        self.puts.append((url, json))
        if self.refuse_status is not None:
            response = requests.Response()
            response.status_code = self.refuse_status
            raise requests.exceptions.HTTPError(response=response)
        node = self.nodes[url.rsplit("/", 1)[1]]
        node["properties"] = {**node["properties"], **json["properties"]}
        if self.regenerate_ports_on_put:
            node["ports"] = self.ports_of(node["properties"]["ports_mapping"])
        return dict(node)

    def get(self, url: str, *args, **kwargs):
        return dict(self.nodes[url.rsplit("/", 1)[1]])


def _cloud_node(name: str, mapping: list[dict], status: str = "started") -> dict:
    return {
        "node_id": f"id-{name}",
        "name": name,
        "node_type": "cloud",
        "status": status,
        "properties": {"ports_mapping": mapping},
        "ports": _FakeGns3Api.ports_of(mapping),
    }


def _esxi_node_with_links(name: str, *interfaces: tuple[str, int]):
    """An ESXi node whose interfaces (name, vlan id) are all linked to a GNS3 router, so each needs a Cloud port."""
    from src.graph.blocks.generic_node import GenericNode
    from src.graph.blocks.vlan import VirtualLan

    router = MagicMock()
    router.env = "gns3"
    node = GenericNode("Ubuntu-Server", "VM", name)
    for if_name, vlan_id in interfaces:
        interface = node.add_interface(if_name)
        interface.vlan = VirtualLan(name, if_name)
        interface.vlan.id = vlan_id
        interface.connect_to(router, MagicMock())
    return node


def _connection_with_cloud(cloud: dict, api: _FakeGns3Api) -> GNS3Connection:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    with patch.object(GNS3Connection, "delete"), patch.object(GNS3Connection, "post"):
        conn = _make_incremental_connection(existing_project, [cloud], [])
    return conn


def _port(number: int, name: str, vlan_id: int) -> dict:
    return {
        "interface": f"vlan{vlan_id}",
        "name": name,
        "port_number": number,
        "type": "ethernet",
    }


@allure.title(
    "create_node ergänzt einem bestehenden Cloud-Node mit einem Port den Port des neuen Links"
)
@allure.description(
    "Design 10.3, H2: der Cloud-Node der VM hatte einen Port, ein zweiter Link kam hinzu. Früher fiel "
    "_get_adapter auf den einzigen Port zurück (falsches VLAN). Jetzt wird per Node-Update ein zweiter Port "
    "angehängt, der erste bleibt mit Nummer, Name und Interface unverändert."
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_056() -> None:
    _reset_settings()
    api = _FakeGns3Api([_cloud_node("PC1", [_port(0, "eth0", 2)])])
    conn = _connection_with_cloud(api.nodes["id-PC1"], api)
    node = _esxi_node_with_links("PC1", ("eth0", 2), ("eth1", 5))

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
    ):
        result = conn.create_node(node)

    assert len(api.puts) == 1
    url, payload = api.puts[0]
    assert url == f"{conn.url}/v2/projects/p1/nodes/id-PC1"
    assert payload == {
        "properties": {
            "ports_mapping": [_port(0, "eth0", 2), _port(1, "eth1", 5)],
        }
    }
    assert result["ports"] == node.gns3_node_info["ports"]
    adapter = GNS3Connection._get_adapter(result, node.interfaces["eth1"])
    assert (adapter["adapter_number"], adapter["port_number"]) == (0, 1)
    assert conn._existing_nodes_by_name["PC1"] is result


@allure.title(
    "create_node hängt an einen Cloud-Node mit mehreren Ports nur den fehlenden an"
)
@allure.description(
    "Mit zwei bestehenden Ports hätte _get_adapter einen ValueError geworfen. Der neue Port bekommt die "
    "nächste freie Nummer, auch wenn die bestehenden nicht lückenlos nummeriert sind; bestehende Ports "
    "(und damit ihre Links) bleiben"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_057() -> None:
    _reset_settings()
    existing = [_port(0, "eth0", 2), _port(3, "eth2", 4)]
    api = _FakeGns3Api([_cloud_node("PC1", existing)])
    conn = _connection_with_cloud(api.nodes["id-PC1"], api)
    node = _esxi_node_with_links("PC1", ("eth0", 2), ("eth2", 4), ("eth1", 7))

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
    ):
        result = conn.create_node(node)

    mapping = api.puts[0][1]["properties"]["ports_mapping"]
    assert mapping == [*existing, _port(4, "eth1", 7)]
    for if_name, number in (("eth0", 0), ("eth2", 3), ("eth1", 4)):
        adapter = GNS3Connection._get_adapter(result, node.interfaces[if_name])
        assert adapter["port_number"] == number


@allure.title("create_node ändert einen Cloud-Node nicht, dessen Ports schon stimmen")
@allure.description(
    "Kein Node-Update, wenn jede Schnittstelle schon einen Port mit dem richtigen Interface hat"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_058() -> None:
    _reset_settings()
    cloud = _cloud_node("PC1", [_port(0, "eth0", 2), _port(1, "eth1", 5)])
    api = _FakeGns3Api([cloud])
    conn = _connection_with_cloud(cloud, api)
    node = _esxi_node_with_links("PC1", ("eth0", 2), ("eth1", 5))

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
    ):
        result = conn.create_node(node)

    assert api.puts == []
    assert result is cloud
    assert node.gns3_node_info is cloud


@allure.title("create_node bindet einen bestehenden Port an das neue VLAN-Interface")
@allure.description(
    "Wurde die VLAN-Id eines Ports repariert (verify --fix), zeigt der Port des Cloud-Nodes noch auf das "
    "alte vlan<id>. Der Port behält Nummer und Namen, nur das Interface wird ersetzt."
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_059() -> None:
    _reset_settings()
    api = _FakeGns3Api([_cloud_node("PC1", [_port(0, "eth0", 3), _port(1, "eth1", 5)])])
    conn = _connection_with_cloud(api.nodes["id-PC1"], api)
    node = _esxi_node_with_links("PC1", ("eth0", 8), ("eth1", 5))

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
    ):
        conn.create_node(node)

    assert api.puts[0][1]["properties"]["ports_mapping"] == [
        _port(0, "eth0", 8),
        _port(1, "eth1", 5),
    ]


@allure.title("create_node meldet lesbar, wenn GNS3 das Hinzufügen eines Ports ablehnt")
@allure.description(
    "GNS3 lehnt Portänderungen an verbundenen Cloud-Nodes mit HTTP 409 ab. Die Meldung nennt das Entfernen "
    "der Links oder einen vollständigen Deploy. Andere HTTP-Fehler behalten ihren allgemeinen Hinweis."
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
@pytest.mark.parametrize(
    ("status", "advice"),
    [(409, "Detach its existing links"), (500, "stop the Cloud node")],
)
def gns3_connection_060(status: int, advice: str) -> None:
    _reset_settings()
    api = _FakeGns3Api(
        [_cloud_node("PC1", [_port(0, "eth0", 2)])], refuse_status=status
    )
    conn = _connection_with_cloud(api.nodes["id-PC1"], api)
    node = _esxi_node_with_links("PC1", ("eth0", 2), ("eth1", 5))

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        pytest.raises(RuntimeError, match=rf"'PC1'.*eth1.*{status}.*{advice}"),
    ):
        conn.create_node(node)


@allure.title(
    "create_node prüft nach dem Update, dass die neuen Ports in der Port-Liste stehen"
)
@allure.description(
    "Antwortet GNS3 auf das Update ohne neue Port-Liste, wird der Node nachgeladen; fehlt der Port auch dort, "
    "wird ein lesbarer Fehler gemeldet statt später den falschen Port zu verbinden"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_061() -> None:
    _reset_settings()
    api = _FakeGns3Api([_cloud_node("PC1", [_port(0, "eth0", 2)])])
    api.regenerate_ports_on_put = False
    conn = _connection_with_cloud(api.nodes["id-PC1"], api)
    node = _esxi_node_with_links("PC1", ("eth0", 2), ("eth1", 5))

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
        pytest.raises(RuntimeError, match=r"does not contain \['eth1'\]"),
    ):
        conn.create_node(node)

    # a node that does update its ports on the next read is accepted
    api2 = _FakeGns3Api([_cloud_node("PC2", [_port(0, "eth0", 2)])])
    api2.regenerate_ports_on_put = False
    conn2 = _connection_with_cloud(api2.nodes["id-PC2"], api2)
    node2 = _esxi_node_with_links("PC2", ("eth0", 2), ("eth1", 5))

    def get_after_refresh(url: str, *args, **kwargs):
        stored = api2.nodes["id-PC2"]
        stored["ports"] = _FakeGns3Api.ports_of(stored["properties"]["ports_mapping"])
        return dict(stored)

    with (
        patch.object(GNS3Connection, "put", side_effect=api2.put),
        patch.object(GNS3Connection, "get", side_effect=get_after_refresh),
    ):
        result = conn2.create_node(node2)

    assert [p["name"] for p in result["ports"]] == ["eth0", "eth1"]


@allure.title(
    "create_node legt für einen neuen Cloud-Node (Vollbetrieb) unverändert an"
)
@allure.description(
    "Ohne incremental gibt es nichts zu reusen: der Node wird mit dem vollständigen ports_mapping angelegt, "
    "es gibt kein Node-Update"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_062() -> None:
    _reset_settings()
    node = _esxi_node_with_links("PC1", ("eth0", 2), ("eth1", 5))
    with (
        patch.object(GNS3Connection, "get", return_value=[]),
        patch.object(GNS3Connection, "post", return_value={"project_id": "p1"}),
    ):
        conn = GNS3Connection("10.20.20.231", 80, "lab")
    template = {"template_type": "cloud", "builtin": True, "name": "Cloud"}
    with (
        patch.object(GNS3Connection, "_get_template", return_value=template),
        patch.object(
            GNS3Connection, "post", return_value={"node_id": "n1", "ports": []}
        ) as mock_post,
        patch.object(GNS3Connection, "put") as mock_put,
    ):
        conn.create_node(node)

    mock_put.assert_not_called()
    payload = mock_post.call_args.kwargs["json"]
    assert payload["properties"]["ports_mapping"] == [
        _port(0, "eth0", 2),
        _port(1, "eth1", 5),
    ]


@allure.title(
    "close_project schickt einen POST an den Close-Endpoint und tut im Dry-Run nichts"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_063() -> None:
    _reset_settings()
    with patch.object(GNS3Connection, "post") as mock_post:
        GNS3Connection.close_project("10.20.20.231", 80, "proj-1")
    mock_post.assert_called_once_with("http://10.20.20.231:80/v2/projects/proj-1/close")

    with (
        patch.object(
            GNS3Connection, "post", side_effect=requests.exceptions.HTTPError()
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.close_project("10.20.20.231", 80, "proj-1")

    Settings.IS_DRY_RUN = True
    try:
        with patch.object(GNS3Connection, "post") as mock_post:
            GNS3Connection.close_project("10.20.20.231", 80, "proj-1")
        mock_post.assert_not_called()
    finally:
        Settings.IS_DRY_RUN = False


@allure.title(
    "delete_link wertet eine Fehlerantwort als gelöscht, wenn der Link weg ist"
)
@allure.description(
    "Bei toter Cloud-Bindung antwortet GNS3 beim Löschen mit 409, obwohl der Link entfernt wurde (gemessen am "
    "2026-11-20): delete_link prüft dann die Link-Liste und meldet nur dann einen Fehler, wenn der Link noch da ist"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_064() -> None:
    _reset_settings()
    error = requests.exceptions.HTTPError()
    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "delete", side_effect=error),
        patch.object(GNS3Connection, "list_project_links", return_value=[]),
    ):
        GNS3Connection.delete_link("10.20.20.231", 80, "proj-1", "link-1")

    with (
        patch.object(GNS3Connection, "get", return_value={"status": "opened"}),
        patch.object(GNS3Connection, "delete", side_effect=error),
        patch.object(
            GNS3Connection, "list_project_links", return_value=[{"link_id": "link-1"}]
        ),
        pytest.raises(RuntimeError),
    ):
        GNS3Connection.delete_link("10.20.20.231", 80, "proj-1", "link-1")


@allure.title(
    "connect_nodes meldet im incremental-Modus einen Interface-Namen ohne passenden Port, statt Erfolg vorzutäuschen"
)
@allure.description(
    "Überprüft, dass connect_nodes bei einem schon bestehenden Link zwischen denselben Nodes einen Interface-Namen, "
    'der zu keinem Port passt, als ValueError meldet - früher kam hier None zurück ("Link existiert schon"), so dass '
    "ein falsch benannter zweiter Link weder angelegt noch gemeldet wurde"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_065() -> None:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    existing_link = {
        "nodes": [
            {"node_id": "n1", "adapter_number": 0, "port_number": 0},
            {"node_id": "n2", "adapter_number": 0, "port_number": 0},
        ]
    }
    with patch.object(GNS3Connection, "delete"), patch.object(GNS3Connection, "post"):
        conn = _make_incremental_connection(existing_project, [], [existing_link])
    node_1, node_2 = _nodes_with_ports()

    with (
        patch.object(GNS3Connection, "post") as mock_post,
        pytest.raises(ValueError, match="cannot be associated to any adapter"),
    ):
        conn.connect_nodes(
            node_1, node_2, _interface("Serial9/9"), _interface("Serial9/9")
        )

    mock_post.assert_not_called()


@allure.title(
    "connect_nodes meldet im incremental-Modus eine fehlende Port-Liste von GNS3"
)
@allure.description(
    "Überprüft, dass eine GNS3-Node-Info ohne 'ports' im incremental-Modus als RuntimeError mit den Node-Namen "
    "gemeldet wird, statt den Link stillschweigend zu überspringen"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_066() -> None:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    existing_link = {
        "nodes": [
            {"node_id": "n1", "adapter_number": 0, "port_number": 0},
            {"node_id": "n2", "adapter_number": 0, "port_number": 0},
        ]
    }
    with patch.object(GNS3Connection, "delete"), patch.object(GNS3Connection, "post"):
        conn = _make_incremental_connection(existing_project, [], [existing_link])
    node_1, node_2 = _nodes_with_ports()
    node_1.gns3_node_info = {"node_id": "n1", "name": "R1"}  # no "ports"

    with pytest.raises(RuntimeError, match="gave no port list for R1 or R2"):
        conn.connect_nodes(node_1, node_2, _interface("Gi0/1"), _interface("Gi0/1"))


@allure.title(
    "connect_nodes meldet im Nicht-incremental-Modus einen Interface-Namen ohne passenden Port"
)
@allure.description(
    "Überprüft, dass connect_nodes bei mehreren Ports und einem Interface-Namen, der weder dem Namen noch einer "
    "eindeutigen Portnummer entspricht, einen ValueError mit Node, Interface und den vorhandenen Port-Namen wirft "
    "und keinen Link anlegt"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_067() -> None:
    conn = GNS3Connection.__new__(GNS3Connection)
    conn.incremental = False
    conn.url = "http://10.20.20.231:80"
    conn.project = {"project_id": "p1"}
    conn.warnings = []
    node_1, node_2 = _nodes_with_ports()

    with (
        patch.object(GNS3Connection, "post") as mock_post,
        pytest.raises(ValueError, match=r"Available ports: Gi0/0, Gi0/1") as error,
    ):
        conn.connect_nodes(node_1, node_2, _interface("uplink"), _interface("Gi0/1"))

    assert "uplink" in str(error.value)
    assert "R1" in str(error.value)
    mock_post.assert_not_called()
    assert conn.take_warnings() == []


@allure.title(
    "connect_nodes merkt sich den Fallback auf den einzigen Port in take_warnings"
)
@allure.description(
    "Überprüft, dass ein Node mit genau einem Port bei nicht passendem Interface-Namen weiterhin verbunden wird, die "
    "Ersetzung aber zusätzlich zum Log-Eintrag in der Warnungsliste der Connection landet und take_warnings sie "
    "einmal zurückgibt und danach leert"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_068() -> None:
    conn = GNS3Connection.__new__(GNS3Connection)
    conn.incremental = False
    conn.url = "http://10.20.20.231:80"
    conn.project = {"project_id": "p1"}
    conn.warnings = []
    node_1, node_2 = _nodes_with_ports()
    node_1.gns3_node_info["ports"] = [
        {"name": "Ethernet0", "adapter_number": 0, "port_number": 0}
    ]

    with patch.object(GNS3Connection, "post", return_value={"link_id": "l1"}) as post:
        conn.connect_nodes(node_1, node_2, _interface("gi0/0"), _interface("Gi0/1"))

    payload = post.call_args.kwargs["json"]
    assert payload["nodes"][0]["adapter_number"] == 0
    warnings = conn.take_warnings()
    assert len(warnings) == 1
    assert "R1" in warnings[0]
    assert "gi0/0" in warnings[0]
    assert "Ethernet0" in warnings[0]
    assert conn.take_warnings() == []


@allure.title(
    "_get_adapter trägt den Fallback auf den einzigen Port nur einmal in die Warnungsliste ein"
)
@allure.description(
    "Überprüft, dass _get_adapter die übergebene Warnungsliste nur beim Fallback auf den einzigen Port füllt, bei "
    "einem exakten Namens-Match leer lässt und dieselbe Meldung bei wiederholtem Aufruf nicht doppelt einträgt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_069() -> None:
    warnings: list[str] = []
    GNS3Connection._get_adapter(
        _make_node_info("R1", ["Gi0/0", "Gi0/1"]), _make_interface("gi0/1"), warnings
    )
    assert warnings == []

    single = _make_node_info("PC1", ["Ethernet0"])
    GNS3Connection._get_adapter(single, _make_interface("gi0/0", "PC1"), warnings)
    GNS3Connection._get_adapter(single, _make_interface("gi0/0", "PC1"), warnings)
    assert len(warnings) == 1


@allure.title(
    "connect_nodes behandelt einen bestehenden Link ohne Port-Angaben weiterhin als verbunden"
)
@allure.description(
    "Überprüft den Legacy-Fall im incremental-Modus: Trägt ein bestehender Link zwischen denselben Nodes keine "
    "Adapter-/Portnummern, gilt er als schon verbunden (None, kein Link, keine Namensprüfung), auch wenn der "
    "Interface-Name zu keinem Port passt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_070() -> None:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    legacy_link = {"nodes": [{"node_id": "n1"}, {"node_id": "n2"}]}
    with patch.object(GNS3Connection, "delete"), patch.object(GNS3Connection, "post"):
        conn = _make_incremental_connection(existing_project, [], [legacy_link])
    node_1, node_2 = _nodes_with_ports()

    with patch.object(GNS3Connection, "post") as mock_post:
        result = conn.connect_nodes(
            node_1, node_2, _interface("Serial9/9"), _interface("Serial9/9")
        )

    assert result is None
    mock_post.assert_not_called()
    assert conn.take_warnings() == []


@allure.title(
    "take_warnings gibt die Warnungen zurück und leert die Liste auch ohne __init__"
)
@allure.description(
    "Überprüft, dass take_warnings die gesammelten Meldungen in der Reihenfolge des Eintrags zurückgibt, die Liste "
    "danach leer ist und eine ohne __init__ gebaute Connection mit einer leeren Liste startet"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.MINOR)
def gns3_connection_071() -> None:
    conn = GNS3Connection.__new__(GNS3Connection)
    assert conn.take_warnings() == []
    conn.warnings = ["a", "b"]
    assert conn.take_warnings() == ["a", "b"]
    assert conn.warnings == []


@allure.title(
    "connect_nodes korrigiert einen Interface-Namen über die Portnummer und vermerkt es in take_warnings"
)
@allure.description(
    "Überprüft, dass connect_nodes einen Namen wie 'Ethernet1' gegen die Template-Ports 'Gi0/0', 'Gi0/1' über die "
    "eindeutige Portnummer automatisch dem Port 'Gi0/1' zuordnet (kein Fehler) und die Korrektur in take_warnings "
    "einmal zurückgibt"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_072() -> None:
    conn = GNS3Connection.__new__(GNS3Connection)
    conn.incremental = False
    conn.url = "http://10.20.20.231:80"
    conn.project = {"project_id": "p1"}
    conn.warnings = []
    node_1, node_2 = _nodes_with_ports()

    with patch.object(GNS3Connection, "post", return_value={"link_id": "l1"}) as post:
        conn.connect_nodes(node_1, node_2, _interface("Ethernet1"), _interface("Gi0/1"))

    payload = post.call_args.kwargs["json"]
    assert payload["nodes"][0]["adapter_number"] == 1
    warnings = conn.take_warnings()
    assert len(warnings) == 1
    assert "Ethernet1" in warnings[0] and "Gi0/1" in warnings[0]
    assert conn.take_warnings() == []


def _connection_with_cloud_and_links(cloud: dict, links: list[dict]) -> GNS3Connection:
    existing_project = {"project_id": "p1", "name": "lab", "status": "opened"}
    with patch.object(GNS3Connection, "delete"), patch.object(GNS3Connection, "post"):
        return _make_incremental_connection(existing_project, [cloud], links)


def _link_to_port(cloud: dict, port_number: int) -> dict:
    return {
        "link_id": f"l{port_number}",
        "nodes": [
            {
                "node_id": cloud["node_id"],
                "adapter_number": 0,
                "port_number": port_number,
            },
            {"node_id": "router", "adapter_number": 0, "port_number": 0},
        ],
    }


@allure.title(
    "create_node entfernt den Port einer entfernten Schnittstelle vom Cloud-Node"
)
@allure.description(
    "Live auf .204 gefunden (05.12.2026): nach remove_interface blieb der Cloud-Port stehen, und die nächste "
    "Schnittstelle bekam dieselbe VLAN-Id: zwei Ports desselben Cloud-Nodes auf vlan5. Der inkrementelle Deploy "
    "entfernt jetzt einen Port ohne GNS3-Link, dessen Schnittstelle nicht mehr im Graphen ist; die Nummern der "
    "übrigen Ports bleiben, neue Ports bekommen eine neue (nicht wiederverwendete) Nummer."
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_073() -> None:
    _reset_settings()
    cloud = _cloud_node("PC1", [_port(0, "eth0", 4), _port(1, "eth1", 5)])
    api = _FakeGns3Api([cloud])
    conn = _connection_with_cloud_and_links(cloud, [_link_to_port(cloud, 0)])
    # eth1 was removed, eth2 took over its VLAN id 5
    node = _esxi_node_with_links("PC1", ("eth0", 4), ("eth2", 5))

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
    ):
        conn.create_node(node)

    mapping = api.puts[0][1]["properties"]["ports_mapping"]
    assert mapping == [_port(0, "eth0", 4), _port(2, "eth2", 5)]
    assert [p["interface"] for p in mapping].count("vlan5") == 1


@allure.title("create_node entfernt einen verwaisten Cloud-Port auch ohne neuen Port")
@allure.feature("gns3_connection")
@allure.tag("positiv-test", "gns3-connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_074() -> None:
    _reset_settings()
    cloud = _cloud_node("PC1", [_port(0, "eth0", 4), _port(1, "eth1", 5)])
    api = _FakeGns3Api([cloud])
    conn = _connection_with_cloud_and_links(cloud, [_link_to_port(cloud, 0)])
    node = _esxi_node_with_links("PC1", ("eth0", 4))

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
    ):
        result = conn.create_node(node)

    assert api.puts[0][1]["properties"]["ports_mapping"] == [_port(0, "eth0", 4)]
    assert [port["name"] for port in result["ports"]] == ["eth0"]


@allure.title("create_node lässt einen Cloud-Port mit GNS3-Link unangetastet")
@allure.description(
    "Ein Port, an dem noch ein Link hängt, wird nie entfernt, auch wenn seine Schnittstelle nicht (mehr) "
    "im Graphen steht"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_075() -> None:
    _reset_settings()
    cloud = _cloud_node("PC1", [_port(0, "eth0", 4), _port(1, "eth1", 5)])
    api = _FakeGns3Api([cloud])
    conn = _connection_with_cloud_and_links(
        cloud, [_link_to_port(cloud, 0), _link_to_port(cloud, 1)]
    )
    node = _esxi_node_with_links("PC1", ("eth0", 4))

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
    ):
        result = conn.create_node(node)

    assert api.puts == []
    assert result is cloud


@allure.title("create_node lässt einem Cloud-Node nie alle Ports wegnehmen")
@allure.feature("gns3_connection")
@allure.tag("positiv-test", "gns3-connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_076() -> None:
    _reset_settings()
    cloud = _cloud_node("PC1", [_port(0, "eth0", 4)])
    api = _FakeGns3Api([cloud])
    conn = _connection_with_cloud_and_links(cloud, [])
    node = _esxi_node_with_links("PC1")  # no interface needs a port any more

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
    ):
        result = conn.create_node(node)

    assert api.puts == []
    assert result is cloud


@allure.title("create_node: lehnt GNS3 nur das Aufräumen ab, läuft der Deploy weiter")
@allure.description(
    "Das Entfernen unbenutzter Ports ist Aufräumarbeit: eine Ablehnung (HTTP 409/500) wird nur gewarnt, und "
    "dafür werden nie Links gelöst. Gehört zum Update auch ein neuer Port, bleibt die Fehlermeldung wie bisher "
    "(bei 409 mit dem Hinweis, dass die Links gelöst waren)"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
@pytest.mark.parametrize("status", [409, 500])
def gns3_connection_077(status: int) -> None:
    _reset_settings()
    cloud = _cloud_node("PC1", [_port(0, "eth0", 4), _port(1, "eth1", 5)])
    api = _FakeGns3Api([cloud], refuse_status=status)
    conn = _connection_with_cloud_and_links(cloud, [_link_to_port(cloud, 0)])

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
        patch.object(GNS3Connection, "delete_link") as delete_link,
    ):
        only_cleanup = conn.create_node(_esxi_node_with_links("PC1", ("eth0", 4)))
        assert only_cleanup is cloud  # carried on, nothing raised
        delete_link.assert_not_called()  # housekeeping never detaches links
        with pytest.raises(RuntimeError) as raised:
            conn.create_node(_esxi_node_with_links("PC1", ("eth0", 4), ("eth2", 6)))

    assert delete_link.call_count == (1 if status == 409 else 0)
    assert ("even after its links were detached" in str(raised.value)) == (
        status == 409
    )


class _LinkedCloudApi(_FakeGns3Api):
    """Like GNS3 2.2.61: a port change of a Cloud node is refused (409) while a link is attached to it."""

    def __init__(self, nodes: list[dict]) -> None:
        super().__init__(nodes)
        self.linked = True

    def put(self, url: str, json: dict | None = None, **kwargs):
        if self.linked:
            response = requests.Response()
            response.status_code = 409
            self.puts.append((url, json))
            raise requests.exceptions.HTTPError(response=response)
        return super().put(url, json=json, **kwargs)


@allure.title(
    "create_node löst die Links eines verbundenen Cloud-Nodes, setzt den neuen Port und gibt die Links frei"
)
@allure.description(
    "Live auf .204 gefunden (05.12.2026): ein zweiter Port (neues Interface oder zweiter Link) an einer VM, deren "
    "Cloud-Node schon einen Link hat, scheiterte mit HTTP 409 (GNS3 2.2.61). Jetzt werden die Links dieses "
    "Cloud-Nodes gelöst, die Ports gesetzt, und die Links stehen nicht mehr im Bestand: connect_nodes legt sie im "
    "selben Deploy neu an."
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.CRITICAL)
def gns3_connection_078() -> None:
    _reset_settings()
    cloud = _cloud_node("PC1", [_port(0, "eth0", 4)])
    api = _LinkedCloudApi([cloud])
    link = _link_to_port(cloud, 0)
    unrelated = {
        "link_id": "other",
        "nodes": [
            {"node_id": "a", "adapter_number": 0, "port_number": 0},
            {"node_id": "b", "adapter_number": 0, "port_number": 0},
        ],
    }
    conn = _connection_with_cloud_and_links(cloud, [link, unrelated])
    node = _esxi_node_with_links("PC1", ("eth0", 4), ("eth1", 5))

    def delete_link(ip, port, project_id, link_id):
        assert (ip, port, project_id, link_id) == ("10.20.20.231", 80, "p1", "l0")
        api.linked = False

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
        patch.object(GNS3Connection, "delete_link", side_effect=delete_link) as deleted,
    ):
        result = conn.create_node(node)

    deleted.assert_called_once()
    assert len(api.puts) == 2  # refused, then accepted after the detach
    assert [p["name"] for p in result["ports"]] == ["eth0", "eth1"]
    # the detached link is "missing" again for connect_nodes, the unrelated one is untouched
    assert conn._existing_links == [unrelated]
    assert not conn._link_exists(cloud["node_id"], "router")


@allure.title("create_node löst bei 409 keine Links, wenn der Cloud-Node keine hat")
@allure.description(
    "Ein 409 aus einem anderen Grund bleibt ein Fehler mit der bisherigen Meldung"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_079() -> None:
    _reset_settings()
    cloud = _cloud_node("PC1", [_port(0, "eth0", 4)])
    api = _FakeGns3Api([cloud], refuse_status=409)
    conn = _connection_with_cloud_and_links(cloud, [])

    with (
        patch.object(GNS3Connection, "put", side_effect=api.put),
        patch.object(GNS3Connection, "get", side_effect=api.get),
        patch.object(GNS3Connection, "delete_link") as deleted,
        pytest.raises(RuntimeError, match="Detach its existing links"),
    ):
        conn.create_node(_esxi_node_with_links("PC1", ("eth0", 4), ("eth1", 5)))

    deleted.assert_not_called()


def _link_to_port(cloud: dict, port_number: int) -> dict:
    return {
        "link_id": f"l{port_number}",
        "nodes": [
            {
                "node_id": cloud["node_id"],
                "adapter_number": 0,
                "port_number": port_number,
            },
            {"node_id": "id-router", "adapter_number": 0, "port_number": 0},
        ],
    }


@allure.title("cloud_port_problems: Ports passen zur Topologie, keine Befunde")
@allure.description(
    "Gesundheitsprüfung: Ein Cloud-Node mit genau den Ports, die die Topologie braucht (Name und VLAN-Subinterface), meldet weder Probleme noch Hinweise"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_080() -> None:
    cloud = _cloud_node("PC1", [_port(0, "eth0", 2), _port(1, "eth1", 5)])
    node = _esxi_node_with_links("PC1", ("eth0", 2), ("eth1", 5))

    assert GNS3Connection.cloud_port_problems(node, cloud, []) == ([], [])


@allure.title(
    "cloud_port_problems: fehlender Port und falsches Interface sind Probleme"
)
@allure.description(
    "Der Cloud-Node kennt eth1 nicht (ein Link dorthin hätte keinen Anschluss), und eth0 zeigt auf das VLAN 9 statt 2"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_081() -> None:
    cloud = _cloud_node("PC1", [_port(0, "eth0", 9)])
    node = _esxi_node_with_links("PC1", ("eth0", 2), ("eth1", 5))

    problems, notes = GNS3Connection.cloud_port_problems(node, cloud, [])

    assert notes == []
    assert len(problems) == 2
    assert any("points at 'vlan9'" in p and "'vlan2'" in p for p in problems)
    assert any("no port for interface 'eth1'" in p for p in problems)


@allure.title(
    "cloud_port_problems: zwei Ports mit demselben Host-Interface sind ein Problem"
)
@allure.description(
    "Der Fehler vom 05.12.2026 auf .204: nach einem entfernten Interface übernahm ein neues dessen VLAN-ID, zwei Ports nannten dasselbe vlan-Interface"
)
@allure.tag("negativ-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_082() -> None:
    cloud = _cloud_node(
        "PC1", [_port(0, "eth0", 2), _port(1, "eth1", 5), _port(2, "eth2", 5)]
    )
    node = _esxi_node_with_links("PC1", ("eth0", 2), ("eth1", 5))

    problems, _ = GNS3Connection.cloud_port_problems(node, cloud, [])

    assert any("both use 'vlan5'" in p for p in problems)


@allure.title(
    "cloud_port_problems: ungenutzter Port ist ein Hinweis, Port mit Link ist ein Problem"
)
@allure.description(
    "Ein Port ohne Interface in der Topologie und ohne Link bleibt bis zur nächsten Port-Änderung (bekanntes, harmloses Verhalten, nur Hinweis); trägt er noch einen GNS3-Link, ist es ein Problem"
)
@allure.tag("positiv-test", "gns3-connection")
@allure.feature("gns3_connection")
@allure.severity(allure.severity_level.NORMAL)
def gns3_connection_083() -> None:
    cloud = _cloud_node("PC1", [_port(0, "eth0", 2), _port(1, "eth1", 5)])
    node = _esxi_node_with_links("PC1", ("eth0", 2))

    problems, notes = GNS3Connection.cloud_port_problems(node, cloud, [])
    assert problems == []
    assert len(notes) == 1 and "eth1" in notes[0]

    problems, notes = GNS3Connection.cloud_port_problems(
        node, cloud, [_link_to_port(cloud, 1)]
    )
    assert notes == []
    assert len(problems) == 1 and "'eth1' has a GNS3 link" in problems[0]
