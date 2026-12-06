from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any

import requests

from ..settings import Settings, Verbosity

if TYPE_CHECKING:
    from src.graph import Graph
    from src.graph.blocks import GenericNode, Interface

from loguru import logger

from src.graph.environment import normalize_template_name
from src.graph.layout import compute_node_positions

from .api_handler import APIHandler

# GNS3 itself waits for the node to actually finish booting before this
# call returns - well beyond the 30s default APIHandler.post uses for
# ordinary metadata calls (project/node/link creation). Comfortably above
# GNS3's own ~240s internal per-node timeout (see the "GNS3 node-start
# batch timeout" project notes) so a legitimately slow QEMU boot doesn't
# get mistaken for a hang. Also reused by delete_node - deleting a live
# node needs GNS3 to stop its process first, the same kind of
# potentially-slow wait as starting one (confirmed live: the default
# APIHandler.delete timeout of 5s is nowhere near enough for that,
# causing a real TimeoutError/502 even though the delete had actually
# succeeded server-side moments later). Deleting a whole
# project with running nodes needs the same stop-first wait: an import that
# replaced a 12-node project failed with "DELETE request timed out" after 5s
# although GNS3 finished deleting it moments later.
_NODE_START_TIMEOUT_SECONDS = 300

# Matches the error GNS3 raises when a node's console TCP port is already
# bound by another process - most likely an orphaned QEMU process from an
# earlier delete not yet finished releasing the port. Retried once in
# start_all_nodes since the port often frees itself within a few seconds.
_CONSOLE_PORT_COLLISION_PATTERN = re.compile(r"already in use|errno 98", re.IGNORECASE)
_CONSOLE_PORT_COLLISION_RETRY_BACKOFF_SECONDS = 5


def is_console_port_collision_error(error: BaseException) -> bool:
    """
    True if the given exception's message matches the known console-port-
    collision signature a GNS3 node-start failure can carry. Exposed at
    module level (not just used internally by start_all_nodes) so
    VMOrchestrator can recognize the same failure and capture SSH
    diagnostics when start_all_nodes' own retry doesn't resolve it.
    :param error: the exception raised by a failed node-start
    :return: True if it matches the console-port-collision signature
    """
    return bool(_CONSOLE_PORT_COLLISION_PATTERN.search(str(error)))


class GNS3Connection(APIHandler):
    """
    Object which provides methods regarding the GNS3 API
    """

    _LAYOUT_WIDTH = 2000.0
    _LAYOUT_HEIGHT = 1000.0

    def set_node_positions(self, graph: Graph) -> None:
        """
        Precomputes a force-directed canvas layout for every node in the
        graph, so create_node/_create_builtin_nodes can place each node
        sensibly relative to its neighbours instead of everything landing
        on the same hardcoded coordinate and piling up in the GNS3 Web UI.
        Positions are shifted so the layout is centered on GNS3's own
        canvas origin (0, 0) rather than starting at it - GNS3's default
        view is centered on the origin, so an uncentered [0, width] x
        [0, height] layout renders shifted entirely into one corner
        instead of filling the visible canvas. Call this once, right
        after construction, before creating any nodes.
        :param graph: the topology about to be deployed
        :return:
        """
        raw_positions = compute_node_positions(
            graph.nodes, self._LAYOUT_WIDTH, self._LAYOUT_HEIGHT
        )
        x_offset = int(self._LAYOUT_WIDTH / 2)
        y_offset = int(self._LAYOUT_HEIGHT / 2)
        self._positions = {
            name: (int(x) - x_offset, int(y) - y_offset)
            for name, (x, y) in raw_positions.items()
        }

    def _position_for(self, node_name: str) -> tuple[int, int]:
        """
        Returns the precomputed canvas position for a node, or a fallback
        if set_node_positions was never called (e.g. in tests) or the
        node wasn't part of the graph it was computed from.
        :param node_name: name of the node to position
        :return: (x, y) canvas coordinates
        """
        return getattr(self, "_positions", {}).get(node_name, (0, 0))

    def __init__(
        self, ip: str, port: int, project_name: str, incremental: bool = False
    ) -> None:
        """
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_name: Name of the GNS3 project to work on
        :param incremental: if True, an existing project is reused as-is
            instead of being deleted and recreated, and create_node/
            connect_nodes skip anything that already exists by name/
            endpoint instead of creating a duplicate. Never removes a node
            dropped from the graph - use a full (non-incremental) deploy or
            destroy for that.
        :raises ValueError: Is thrown when the IPv4 address is not a public, private or loopback address.
        :raises TypeError: Is thrown when the parameters are of the wrong types.
        """

        super().__init__(ip, port)
        self.url = f"http://{ip}:{port}"
        self.incremental = incremental
        self._positions: dict[str, tuple[int, int]] = {}
        # Notes about interface names that did not match a port and were corrected by an unambiguous rule (only port, same port number).
        self.warnings: list[str] = []

        self.project_name = project_name
        self.project = self._init_project(project_name)

        self._existing_nodes_by_name: dict[str, dict[str, Any]] = {}
        self._existing_links: list[dict[str, Any]] = []
        if incremental and self.project is not None and not Settings.IS_DRY_RUN:
            self._existing_nodes_by_name = {
                node["name"]: node
                for node in GNS3Connection.list_project_nodes(
                    ip, port, self.project["project_id"]
                )
            }
            self._existing_links = GNS3Connection.list_project_links(
                ip, port, self.project["project_id"]
            )

    @staticmethod
    def get_version(ip: str, port: int) -> dict[str, Any]:
        """
        Returns the GNS3 server's own version/edition info. Purely
        read-only, side-effect-free reachability check - unlike
        constructing a GNS3Connection, this never touches a project.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :return: dict with at least a 'version' key
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        """
        return GNS3Connection.get(f"http://{ip}:{port}/v2/version")

    @staticmethod
    def list_all_projects(ip: str, port: int) -> list[dict[str, Any]]:
        """
        Lists every project on the given GNS3 server, open or not. Purely
        read-only - unlike constructing a GNS3Connection for one named
        project, this never creates or deletes anything.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :return: list of project dicts, each with at least 'project_id' and 'name'
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        """
        return GNS3Connection.get(f"http://{ip}:{port}/v2/projects")

    @staticmethod
    def list_project_nodes(ip: str, port: int, project_id: str) -> list[dict[str, Any]]:
        """
        Lists every node currently in the given project. Purely read-only.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_id: the project to list nodes for
        :return: list of node dicts, each with at least 'node_id', 'name', and 'status'
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        """
        return GNS3Connection.get(f"http://{ip}:{port}/v2/projects/{project_id}/nodes")

    @staticmethod
    def list_project_links(ip: str, port: int, project_id: str) -> list[dict[str, Any]]:
        """
        Lists every link currently in the given project. Purely read-only.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_id: the project to list links for
        :return: list of link dicts, each with a 'nodes' list of
            {'node_id', 'adapter_number', 'port_number'} for both endpoints
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        """
        return GNS3Connection.get(f"http://{ip}:{port}/v2/projects/{project_id}/links")

    @staticmethod
    def delete_project(ip: str, port: int, project_name: str) -> bool:
        """
        Deletes the named GNS3 project entirely if it exists. Unlike
        constructing a GNS3Connection for it (which deletes an existing
        project only to immediately recreate an empty one with the same
        name), this leaves nothing behind - used by destroy_graph so a
        destroyed topology's project doesn't linger as an empty shell on
        the GNS3 server.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_name: name of the project to delete
        :return: True if a matching project was found and deleted, False
            if no project with that name existed
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when it fails to collect project information, or when deletion fails.
        """
        project = next(
            (
                p
                for p in GNS3Connection.list_all_projects(ip, port)
                if p.get("name") == project_name
            ),
            None,
        )
        if project is None:
            return False

        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Would delete GNS3 project {project_name}"
            )
            return True
        Verbosity.volumatic_print(
            Verbosity.NORMAL, f"Deletes GNS3 project {project_name}"
        )

        try:
            GNS3Connection.delete(
                f"http://{ip}:{port}/v2/projects/{project['project_id']}",
                timeout=_NODE_START_TIMEOUT_SECONDS,
            )
        except requests.exceptions.HTTPError as exc:
            logger.error(
                msg
                := f"Something went wrong with the deletion of GNS3 project '{project_name}' on {ip}"
            )
            raise RuntimeError(msg) from exc
        return True

    @staticmethod
    def ensure_project_open(ip: str, port: int, project_id: str) -> None:
        """
        Reopens the given GNS3 project if the controller's own in-memory
        state currently has it closed. Confirmed happening live during a
        long-running TopologyOperator session: GNS3's own project
        `status` can silently go from "opened" back to "closed"
        independently of whether the project's nodes are still actually
        running - every mutating per-node/per-link call below then fails
        outright with a real `403 Forbidden`/`"The project is not
        opened"` from GNS3 itself (confirmed via a direct API probe, not
        guessed). `_init_project` already does this same check once, up
        front, for a full `deploy_graph` call (add_node/add_link/
        deploy_topology all go through it); this is the same check for
        the standalone per-node/per-link mutations below, which never go
        through `_init_project` at all - a no-op if the project is
        already open, the common case, at the cost of one extra GET
        before each mutating call.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_id: the project to ensure is open
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when checking or reopening the project fails.
        """
        try:
            project = GNS3Connection.get(f"http://{ip}:{port}/v2/projects/{project_id}")
        except requests.exceptions.HTTPError as exc:
            logger.error(
                msg := f"Failed to check GNS3 project '{project_id}' status on {ip}"
            )
            raise RuntimeError(msg) from exc
        if project.get("status") == "opened":
            return
        Verbosity.volumatic_print(
            Verbosity.NORMAL, f"Reopens GNS3 project {project_id}"
        )
        try:
            GNS3Connection.post(f"http://{ip}:{port}/v2/projects/{project_id}/open")
        except requests.exceptions.HTTPError as exc:
            logger.error(msg := f"Failed to reopen GNS3 project '{project_id}' on {ip}")
            raise RuntimeError(msg) from exc

    @staticmethod
    def close_project(ip: str, port: int, project_id: str) -> None:
        """
        Closes a project: GNS3 stops every node of it and ends its helper processes (ubridge), so that the nodes
        that are started afterwards bind to their host interfaces afresh. ``ensure_project_open`` opens it again.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_id: the project to close
        :return:
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when closing the project fails.
        """
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Would close GNS3 project {project_id}"
            )
            return
        Verbosity.volumatic_print(Verbosity.NORMAL, f"Closes GNS3 project {project_id}")
        try:
            GNS3Connection.post(f"http://{ip}:{port}/v2/projects/{project_id}/close")
        except requests.exceptions.HTTPError as exc:
            logger.error(msg := f"Failed to close GNS3 project '{project_id}' on {ip}")
            raise RuntimeError(msg) from exc

    @staticmethod
    def delete_node(ip: str, port: int, project_id: str, node_id: str) -> None:
        """
        Deletes a single node from a project, leaving every other node
        and link untouched. Unlike delete_project, does not touch the
        project itself.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_id: the project the node belongs to
        :param node_id: the node to delete
        :return:
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when deletion fails.
        """
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(Verbosity.NORMAL, f"Would delete node {node_id}")
            return
        GNS3Connection.ensure_project_open(ip, port, project_id)
        Verbosity.volumatic_print(Verbosity.NORMAL, f"Deletes node {node_id}")
        try:
            GNS3Connection.delete(
                f"http://{ip}:{port}/v2/projects/{project_id}/nodes/{node_id}",
                timeout=_NODE_START_TIMEOUT_SECONDS,
            )
        except requests.exceptions.HTTPError as exc:
            if GNS3Connection._node_is_gone(ip, port, project_id, node_id):
                logger.warning(
                    f"GNS3 answered an error deleting node '{node_id}' on {ip}, but "
                    f"the node is already gone - treating it as deleted."
                )
                return
            logger.error(
                msg := f"Something went wrong deleting node '{node_id}' on {ip}"
            )
            raise RuntimeError(msg) from exc

    @staticmethod
    def _node_is_gone(ip: str, port: int, project_id: str, node_id: str) -> bool:
        """
        Confirms a node is really gone after GNS3 answered an error to its own delete call - seen live: GNS3's
        controller can return an error for a delete it processed anyway (e.g. a concurrent request on the same
        project at that moment), which would otherwise make a caller believe the delete never happened. A failed
        re-check (GNS3 unreachable right now) is NOT treated as "gone" - the original error still gets raised then,
        same as before this check existed.
        """
        try:
            nodes = GNS3Connection.list_project_nodes(ip, port, project_id)
            return not any(node.get("node_id") == node_id for node in nodes)
        except Exception:  # noqa: BLE001 - any problem re-checking just falls back to the original error
            return False

    @staticmethod
    def delete_link(ip: str, port: int, project_id: str, link_id: str) -> None:
        """
        Deletes a single link from a project. See delete_node - same
        shape, one level down (a link between two nodes' ports rather
        than a node itself).
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_id: the project the link belongs to
        :param link_id: the link to delete
        :return:
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when deletion fails.
        """
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(Verbosity.NORMAL, f"Would delete link {link_id}")
            return
        GNS3Connection.ensure_project_open(ip, port, project_id)
        Verbosity.volumatic_print(Verbosity.NORMAL, f"Deletes link {link_id}")
        try:
            GNS3Connection.delete(
                f"http://{ip}:{port}/v2/projects/{project_id}/links/{link_id}"
            )
        except requests.exceptions.HTTPError as exc:
            if GNS3Connection._link_is_gone(ip, port, project_id, link_id):
                logger.warning(
                    f"GNS3 answered an error deleting link '{link_id}' on {ip}, but "
                    f"the link is already gone - treating it as deleted."
                )
                return
            logger.error(
                msg := f"Something went wrong deleting link '{link_id}' on {ip}"
            )
            raise RuntimeError(msg) from exc

    @staticmethod
    def _link_is_gone(ip: str, port: int, project_id: str, link_id: str) -> bool:
        """Same reasoning as _node_is_gone, for a link instead of a node."""
        try:
            links = GNS3Connection.list_project_links(ip, port, project_id)
            return not any(link.get("link_id") == link_id for link in links)
        except Exception:  # noqa: BLE001 - any problem re-checking just falls back to the original error
            return False

    @staticmethod
    def start_node(ip: str, port: int, project_id: str, node_id: str) -> None:
        """
        Starts a single already-created node. Unlike start_all_nodes, does
        not iterate a whole project - for live operators like
        TopologyOperator that need to control one node at a time.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_id: the project the node belongs to
        :param node_id: the node to start
        :return:
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when starting the node fails.
        """
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(Verbosity.NORMAL, f"Would start node {node_id}")
            return
        GNS3Connection.ensure_project_open(ip, port, project_id)
        Verbosity.volumatic_print(Verbosity.NORMAL, f"Starts node {node_id}")
        try:
            GNS3Connection.post(
                f"http://{ip}:{port}/v2/projects/{project_id}/nodes/{node_id}/start",
                timeout=_NODE_START_TIMEOUT_SECONDS,
            )
        except requests.exceptions.HTTPError as exc:
            logger.error(
                msg := f"Something went wrong starting node '{node_id}' on {ip}"
            )
            raise RuntimeError(msg) from exc

    @staticmethod
    def stop_node(ip: str, port: int, project_id: str, node_id: str) -> None:
        """
        Stops a single node. See start_node - same shape, opposite action.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_id: the project the node belongs to
        :param node_id: the node to stop
        :return:
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when stopping the node fails.
        """
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(Verbosity.NORMAL, f"Would stop node {node_id}")
            return
        GNS3Connection.ensure_project_open(ip, port, project_id)
        Verbosity.volumatic_print(Verbosity.NORMAL, f"Stops node {node_id}")
        try:
            GNS3Connection.post(
                f"http://{ip}:{port}/v2/projects/{project_id}/nodes/{node_id}/stop"
            )
        except requests.exceptions.HTTPError as exc:
            logger.error(
                msg := f"Something went wrong stopping node '{node_id}' on {ip}"
            )
            raise RuntimeError(msg) from exc

    @staticmethod
    def reload_node(ip: str, port: int, project_id: str, node_id: str) -> None:
        """
        Reloads (restarts from scratch) a single node. See start_node -
        same shape.
        :param ip: GNS3 IP address
        :param port: GNS3 API port
        :param project_id: the project the node belongs to
        :param node_id: the node to reload
        :return:
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when reloading the node fails.
        """
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(Verbosity.NORMAL, f"Would reload node {node_id}")
            return
        GNS3Connection.ensure_project_open(ip, port, project_id)
        Verbosity.volumatic_print(Verbosity.NORMAL, f"Reloads node {node_id}")
        try:
            GNS3Connection.post(
                f"http://{ip}:{port}/v2/projects/{project_id}/nodes/{node_id}/reload",
                timeout=_NODE_START_TIMEOUT_SECONDS,
            )
        except requests.exceptions.HTTPError as exc:
            logger.error(
                msg := f"Something went wrong reloading node '{node_id}' on {ip}"
            )
            raise RuntimeError(msg) from exc

    def _init_project(self, name: str) -> dict[str, Any] | None:
        """
        Create a new GNS3 project. If project already exists, it is deleted
        first - unless ``self.incremental`` is set, in which case an
        existing project is reused as-is instead. Under
        ``Settings.IS_DRY_RUN``, neither deletes nor creates anything -
        returns the existing project's info read-only (or None if it
        doesn't exist yet), so dry-run stays genuinely side-effect-free.
        :param name: Name of the GNS3 project.
        :return: Returns the newly generated GNS3 project information. Returns ``None`` if the ``Settings.ONLY_ON_ESXI`` is ``True``.
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when the creation or deletion of an existing project fails. May also be thrown if it fails to collect project information.
        """
        if Settings.ONLY_ON_ESXI:
            return None
        try:
            projects = self.get(f"{self.url}/v2/projects")
        except requests.exceptions.HTTPError as exc:
            logger.error(msg := "Failed to collect GNS3 project information.")
            raise RuntimeError(msg) from exc

        project = next((p for p in projects if p["name"] == name), None)

        # ----------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            if project is None:
                Verbosity.volumatic_print(
                    Verbosity.NORMAL, f"Would create GNS3 project {name}"
                )
            else:
                Verbosity.volumatic_print(
                    Verbosity.NORMAL,
                    f"Would delete and recreate existing GNS3 project {name}",
                )
            return project
        # ----------------------------------------------------------------------------------------------------------

        if self.incremental:
            if project is None:
                return self._create_new_project(name)
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"GNS3 project {name} already exists, reusing it"
            )
            if project.get("status") != "opened":
                project = self.post(
                    f"{self.url}/v2/projects/{project['project_id']}/open"
                )
            return project

        if project is None:
            return self._create_new_project(name)
        else:
            self._remove_project(project["project_id"])
            return self._create_new_project(name)

    def _remove_project(self, project_id: str) -> None:
        """
        Removes the gns3 project from the GNS3 instance.
        :param project_id: Name of the GNS3 project.
        :return:
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when the project does not exist on the GNS3 instance.
        """
        try:
            self.delete(
                f"{self.url}/v2/projects/{project_id}",
                timeout=_NODE_START_TIMEOUT_SECONDS,
            )
        except requests.exceptions.HTTPError as exc:
            if getattr(exc.response, "status_code", None) == 404:
                logger.error(
                    msg := f"GNS3 project {project_id} does not exist on {self.ip}"
                )
                raise RuntimeError(msg) from exc
            raise RuntimeError(
                f"Something went wrong with the deletion of a GNS3 project on {self.ip}"
            ) from exc

    def _create_new_project(self, name) -> dict[str, Any]:
        """
        Creates a new GNS3 project on the GNS3 instance.
        :param name: Name of the GNS3 project.
        :return: Returns the newly generated GNS3 project information.
        :raises RuntimeError: Is thrown when the project already exists on the GNS3 instance.
        May also be thrown if some other HTTPError occurs.
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        """
        try:
            response = self.post(f"{self.url}/v2/projects", json={"name": name})
            return response
        except requests.exceptions.HTTPError as exc:
            if getattr(exc.response, "status_code", None) == 409:
                logger.error(msg := f"GNS3 project {name} already exists on {self.ip}")
                raise RuntimeError(msg) from exc
            raise RuntimeError(
                f"Something went wrong with the creation of the GNS3 project {name} on {self.ip}"
            ) from exc

    @staticmethod
    def _create_ports_mapping(node: GenericNode) -> list[dict[str, str]]:
        """
        Creates a ports mapping for GNS3 to specify the ports for the Cloud
        node. Interfaces on a direct ESXi-to-ESXi edge are excluded - both
        VMs' vNICs already share one port group directly at the ESXi layer
        (see Graph._assign_vlans), so that VLAN needs no presence on the
        GNS3 VM's trunk NIC/Cloud-node bridge at all.
        :param node: Node to create this mapping for.
        :return: Returns a list of dictionaries where each dictionary represents an interface on the Cloud.
        :raises RuntimeError: Is thrown when a vlan, which should exist, does not exist on the corresponding interface in the graph.
        """
        from src.graph import Environment

        ports_mapping = []
        for interface in node.interfaces.values():
            neighbour = interface.neighbour
            if neighbour is not None and neighbour.env == Environment.ON_ESXI:
                continue

            vlan = interface.vlan
            if vlan is None:
                logger.error(
                    msg
                    := f"Something went wrong with the graph initialization. Needed VLAN does not exist on {node.name}.{interface.name}"
                )
                raise RuntimeError(msg)

            ports_mapping.append(
                {
                    "interface": vlan.subinterface_name,
                    "name": interface.name,
                    "port_number": len(ports_mapping),
                    "type": "ethernet",
                }
            )
        return ports_mapping

    def create_node(self, node: GenericNode) -> dict[str, Any] | None:
        """
        Creates a new GNS3 node on the GNS3 project.
        :param node: Node to be generated.
        :return: Returns the newly generated GNS3 node information. ``None`` is returned, if the ``Settings.IS_DRY_RUN`` or ``Settings.ONLY_ON_ESXI`` options are True.
        :raises ValueError: Is thrown when the image of the node does not exist on the GNS3 instance.
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when it fails to collect GNS3 template information. May also be thrown when it fails to create the node.
        """
        from src.graph import Environment

        if Settings.ONLY_ON_ESXI:
            return None

        if self.incremental:
            existing = self._existing_nodes_by_name.get(node.name)
            if existing is not None:
                Verbosity.volumatic_print(
                    Verbosity.NORMAL,
                    f"Node {node.name} already exists on GNS3, reusing it (incremental)",
                )
                if (
                    node.env == Environment.ON_ESXI
                    and existing.get("node_type") == "cloud"
                ):
                    existing = self._sync_cloud_ports(node, existing)
                node.gns3_node_info = existing
                return existing

        if node.env == Environment.ON_ESXI:
            ports_mapping = self._create_ports_mapping(node)
            if not ports_mapping:
                # Every edge of this node is a direct ESXi-to-ESXi link -
                # nothing needs bridging through GNS3 at all, so it gets
                # no Cloud node.
                return None
            return self._create_builtin_nodes(node, "Cloud", ports_mapping)

        template = self._get_template(node.image)

        # --------------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Would deploy {node.name} on GNS3. {node.image}"
            )
            return None
        Verbosity.volumatic_print(
            Verbosity.NORMAL, f"Deploys {node.name} on GNS3: {node.image}"
        )
        # --------------------------------------------------------------------------------------------------------------
        # If the template is a builtin (e.g.: VPC, Cloud or NAT) it requires special treatment
        if template["builtin"]:
            return self._create_builtin_nodes(node, template)

        x, y = self._position_for(node.name)
        payload = {"name": node.name, "x": x, "y": y}
        try:
            response = self.post(
                f"{self.url}/v2/projects/{self.project['project_id']}/templates/{template['template_id']}",
                json=payload,
            )
        except requests.exceptions.HTTPError as exc:
            if getattr(exc.response, "status_code", None) == 400:
                logger.error(msg := "Invalid GET request was made.")
                raise RuntimeError(msg) from exc
            raise RuntimeError(
                "Something went wrong with the creation of the node request."
            ) from exc

        node.gns3_node_info = response
        return response

    def _sync_cloud_ports(
        self, node: GenericNode, existing: dict[str, Any]
    ) -> dict[str, Any]:
        """
        Makes an already existing Cloud node of an ESXi VM have one port per link of the VM. A link added later
        (incremental deploy) needs a port that the Cloud node was not created with; without it ``_get_adapter``
        would use the wrong port (a Cloud with one port) or fail (two or more).
        Existing ports keep their number, name and link, a port is only appended for each interface that has
        none (matched by name, case-insensitive), and an existing port whose Linux interface (``vlan<id>``)
        differs from the interface's current VLAN gets the new interface. A port whose interface has left the
        graph (``remove_interface``, ``remove_link``) and that has no GNS3 link is removed: left in place it
        pointed at a VLAN subinterface that no longer exists, and when a later interface took over that VLAN id
        two ports of the Cloud node named the same host interface (found live on .204, 2026-12-05). A port with a
        link is never touched, and a Cloud node is never left without ports. GNS3 2.2.61 refuses port changes while
        a Cloud has links: for a NEW port the Cloud's links are then deleted, the ports set, and the links are created
        again by the same deploy (they are gone for a moment); removing unused ports alone never does that. The change is
        one GNS3 node update (``PUT /v2/projects/<id>/nodes/<node_id>`` with the whole ``ports_mapping``); GNS3
        then regenerates the node's ``ports``. Nothing is sent if the ports are already right.
        :param node: the ESXi node the Cloud node represents
        :param existing: the Cloud node as GNS3 returned it
        :return: the Cloud node with its up to date ports
        :raises RuntimeError: Is thrown when GNS3 refuses the update (a connected Cloud needs its links detached
            before ports can change) or the new ports do not show up afterwards.
        """
        wanted = self._create_ports_mapping(node)
        current_all = [
            dict(port)
            for port in (existing.get("properties") or {}).get("ports_mapping") or []
        ]
        # numbers of removed ports are not handed out again: a port number stays what it was in GNS3's eyes
        next_number = (
            max((int(port["port_number"]) for port in current_all), default=-1) + 1
        )
        wanted_names = {want["name"].lower() for want in wanted}
        linked = self._linked_cloud_ports(existing)
        stale = [
            port
            for port in current_all
            if str(port.get("name", "")).lower() not in wanted_names
            and int(port["port_number"]) not in linked
        ]
        if not wanted and len(stale) == len(current_all):
            stale = []  # nothing would be left: keep the unused ports rather than a Cloud node without any
        current = [port for port in current_all if port not in stale]
        by_name = {str(port.get("name", "")).lower(): port for port in current}
        removed = [str(port["name"]) for port in stale]
        added: list[str] = []
        retargeted: list[str] = []
        for want in wanted:
            port = by_name.get(want["name"].lower())
            if port is None:
                port = {**want, "port_number": next_number}
                next_number += 1
                current.append(port)
                by_name[want["name"].lower()] = port
                added.append(want["name"])
            elif port.get("interface") != want["interface"]:
                port["interface"] = want["interface"]
                retargeted.append(want["name"])
        if not added and not retargeted and not removed:
            return existing

        changes = ", ".join(
            [f"adds port {name}" for name in added]
            + [f"re-binds port {name}" for name in retargeted]
            + [f"removes unused port {name}" for name in removed]
        )
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Would update Cloud node {node.name}: {changes}"
            )
            return existing
        Verbosity.volumatic_print(
            Verbosity.NORMAL, f"Updates Cloud node {node.name}: {changes}"
        )

        node_url = (
            f"{self.url}/v2/projects/{self.project['project_id']}"
            f"/nodes/{existing['node_id']}"
        )

        def put_ports() -> dict[str, Any]:
            result = self.put(node_url, json={"properties": {"ports_mapping": current}})
            if not self._ports_present(result, added):
                result = self.get(node_url)
            return result

        detached = False
        try:
            try:
                updated = put_ports()
            except requests.exceptions.HTTPError as refused:
                # GNS3 2.2.61 refuses port changes while a Cloud has links (also a stopped one). A new port (a new
                # interface or link of a VM that already has a link) is worth detaching the links for: this deploy
                # creates them again in its link phase, they are only gone for a moment. Housekeeping alone (unused
                # ports) is not.
                attached = self._links_of_cloud(existing)
                if (
                    getattr(refused.response, "status_code", None) != 409
                    or (removed and not added and not retargeted)
                    or not attached
                ):
                    raise
                self._detach_cloud_links(node, attached)
                detached = True
                updated = put_ports()
        except requests.exceptions.HTTPError as exc:
            status = getattr(exc.response, "status_code", None)
            if removed and not added and not retargeted:
                # only housekeeping (unused ports): the deploy itself does not depend on it, so it carries on
                logger.warning(
                    f"GNS3 refused to remove the unused ports {removed} of the Cloud node '{node.name}' "
                    f"(HTTP {status}); they stay until the node's links are detached or a full deploy rebuilds it."
                )
                return existing
            if status == 409:
                raise RuntimeError(
                    f"GNS3 refused to update the ports of the Cloud node '{node.name}' ({changes}; HTTP 409)"
                    + (
                        " even after its links were detached - they are created again by the next deploy "
                        "(run it again, or do a full deploy to rebuild the Cloud node and its links)."
                        if detached
                        else ". Detach its existing links before changing its ports, or use a full deploy "
                        "to rebuild the Cloud node and its links."
                    )
                ) from exc
            raise RuntimeError(
                f"GNS3 refused to update the ports of the Cloud node '{node.name}' ({changes}; HTTP {status}). "
                "GNS3 may not allow changing a node's ports while it is running: stop the Cloud node "
                f"'{node.name}' and deploy again, or do a full deploy."
            ) from exc
        if not self._ports_present(updated, added):
            raise RuntimeError(
                f"GNS3 accepted the port update of the Cloud node '{node.name}' but its port list does not contain "
                f"{added} afterwards. Stop and start the node, or do a full deploy."
            )
        self._existing_nodes_by_name[node.name] = updated
        return updated

    def _links_of_cloud(self, existing: dict[str, Any]) -> list[dict[str, Any]]:
        """The GNS3 links (as of the connection's snapshot) that end at this Cloud node."""
        return [
            link
            for link in self._existing_links
            if any(
                endpoint.get("node_id") == existing.get("node_id")
                for endpoint in link.get("nodes", [])
            )
        ]

    def _detach_cloud_links(
        self, node: GenericNode, links: list[dict[str, Any]]
    ) -> None:
        """
        Deletes these links so GNS3 accepts a port change of the Cloud node, and forgets them in the snapshot of existing
        links: connect_nodes then sees them as missing and creates them again in the same deploy.
        :raises RuntimeError: Is thrown when a link cannot be deleted.
        """
        Verbosity.volumatic_print(
            Verbosity.NORMAL,
            f"Detaches {len(links)} link(s) of Cloud node {node.name} to change its ports (this deploy creates them again)",
        )
        for link in links:
            GNS3Connection.delete_link(
                self.ip, self.port, self.project["project_id"], link["link_id"]
            )
            self._existing_links = [
                other
                for other in self._existing_links
                if other.get("link_id") != link["link_id"]
            ]

    @classmethod
    def cloud_port_problems(
        cls,
        node: GenericNode,
        cloud: dict[str, Any],
        links: list[dict[str, Any]],
    ) -> tuple[list[str], list[str]]:
        """
        Compares the ports of an ESXi VM's GNS3 Cloud node with what the topology needs (one port per interface that
        is not on a direct ESXi-ESXi link, named like the interface, pointing at the interface's VLAN subinterface).
        Read only; the repair is the next deploy / port change (``_sync_cloud_ports``).
        :param node: the ESXi node the Cloud node represents
        :param cloud: the Cloud node as GNS3 returned it
        :param links: all GNS3 links of the project
        :return: (problems, notes). A problem is a port the topology needs but the Cloud lacks, a port that points at
            another interface than the topology's VLAN, two ports naming the same host interface, or a port of an
            interface that is gone but still carries a GNS3 link. A note is an unused port without a link: harmless,
            it stays until the next port change.
        """
        wanted = {
            want["name"].lower(): want for want in cls._create_ports_mapping(node)
        }
        ports = [
            port for port in (cloud.get("properties") or {}).get("ports_mapping") or []
        ]
        linked = {
            int(endpoint["port_number"])
            for link in links
            for endpoint in link.get("nodes", [])
            if endpoint.get("node_id") == cloud.get("node_id")
            and endpoint.get("port_number") is not None
        }
        problems: list[str] = []
        notes: list[str] = []
        by_name = {str(port.get("name", "")).lower(): port for port in ports}
        for name, want in wanted.items():
            port = by_name.get(name)
            if port is None:
                problems.append(
                    f"no port for interface '{want['name']}' (a link to it has nowhere to attach)"
                )
            elif port.get("interface") != want["interface"]:
                problems.append(
                    f"port '{port.get('name')}' points at '{port.get('interface')}', the topology needs '{want['interface']}'"
                )
        host_interfaces: dict[str, str] = {}
        for port in ports:
            host = str(port.get("interface", ""))
            if host in host_interfaces:
                problems.append(
                    f"ports '{host_interfaces[host]}' and '{port.get('name')}' both use '{host}'"
                )
            host_interfaces[host] = str(port.get("name", ""))
        for port in ports:
            if str(port.get("name", "")).lower() in wanted:
                continue
            if int(port.get("port_number", -1)) in linked:
                problems.append(
                    f"port '{port.get('name')}' has a GNS3 link but the topology has no such interface"
                )
            else:
                notes.append(
                    f"unused port '{port.get('name')}' (stays until the next port change)"
                )
        return problems, notes

    def _linked_cloud_ports(self, existing: dict[str, Any]) -> set[int]:
        """The port numbers of this Cloud node that a GNS3 link (as of the connection's snapshot) is attached to."""
        return {
            int(endpoint["port_number"])
            for link in self._existing_links
            for endpoint in link.get("nodes", [])
            if endpoint.get("node_id") == existing.get("node_id")
            and endpoint.get("port_number") is not None
        }

    @staticmethod
    def _ports_present(node_info: dict[str, Any] | None, names: list[str]) -> bool:
        """True if the GNS3 node's ``ports`` contain a port of each of the given names."""
        ports = (node_info or {}).get("ports") or []
        have = {str(port.get("name", "")).lower() for port in ports}
        return all(name.lower() in have for name in names)

    def _create_builtin_nodes(
        self,
        node: GenericNode,
        template: str | dict[str, Any],
        ports_mapping: list | None = None,
    ) -> dict[str, Any] | None:
        """
        Creates new GNS3 built-in nodes in the GNS3 project.
        :param node: Node to be generated.
        :param template: Name of the GNS3 template or already the GNS3 template.
        :param ports_mapping: Only used for nodes, whose environment is ``ON_ESXI`` and which are represented with the 'Cloud'-node,
        since this will alter the interface selection of the node. May not work with all node templates.
        :return: Returns the newly generated GNS3 node information. ``None`` is returned, when the IS_DRY_RUN option is set.
        :raises ValueError: Is thrown when the image of the node does not exist on the GNS3 instance.
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when it fails to collect GNS3 template information. May also be thrown when it fails to create the node.
        """
        if isinstance(template, str):
            # ----------------------------------------------------------------------------------------------------------
            if Settings.IS_DRY_RUN:
                Verbosity.volumatic_print(
                    Verbosity.NORMAL, f"Would deploy {node.name} on GNS3. {template}"
                )
                return None
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Deploys {node.name} on GNS3: {template}"
            )
            # ----------------------------------------------------------------------------------------------------------
            template = self._get_template(template)

        x, y = self._position_for(node.name)
        payload = {
            "name": node.name,
            "node_type": template["template_type"],
            "compute_id": "local",
            "x": x,
            "y": y,
        }

        if ports_mapping is not None:
            payload["properties"] = {"ports_mapping": ports_mapping}

        try:
            response = self.post(
                f"{self.url}/v2/projects/{self.project['project_id']}/nodes",
                json=payload,
            )
        except requests.exceptions.HTTPError as exc:
            if getattr(exc.response, "status_code", None) == 400:
                logger.error(msg := "Invalid GET request was made.")
                raise RuntimeError(msg) from exc
            raise RuntimeError(
                "Something went wrong with the creation of the node request."
            ) from exc

        node.gns3_node_info = response
        return response

    def _get_template(self, template_name: str) -> dict[str, Any]:
        """
        Gets the template information of a certain existing GNS3 template.
        :param template_name: Name of the GNS3 template to get the information.
        :return: Returns the information of the template.
        :raises ValueError: Is thrown when the template does not exist on the GNS3 instance.
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when it fails to collect GNS3 template information.
        """
        try:
            response = self.get(f"{self.url}/v2/templates")
        except requests.exceptions.HTTPError as exc:
            logger.error(
                msg := f"Could not collect GNS3 template information on host {self.ip}"
            )
            raise RuntimeError(msg) from exc

        # Matches leniently (case/whitespace-insensitive, see
        # normalize_template_name) for the same reason Environment.
        # get_environment does: real-world template names have been
        # observed to disagree with a topology config's image name on
        # whitespace, and a node's image already passed that same lenient
        # check during validation - an exact-match lookup here would
        # reject it again for no real reason.
        normalized_target = normalize_template_name(template_name)
        template = next(
            (
                t
                for t in response
                if normalize_template_name(t["name"]) == normalized_target
            ),
            None,
        )

        if template is None:
            raise ValueError(f"Template {template_name} does not exist on GNS3 VM")
        return template

    @staticmethod
    def _trailing_number(name: str) -> int | None:
        """
        Extracts the trailing digit run from a port name, e.g. 'gi0/2' ->
        2, 'Ethernet2' -> 2. Returns None if the name doesn't end in digits.
        """
        match = re.search(r"(\d+)$", name)
        return int(match.group(1)) if match else None

    def _warnings_list(self) -> list[str]:
        """The warnings list of this connection (created on demand for instances built without ``__init__``)."""
        if not hasattr(self, "warnings"):
            self.warnings = []
        return self.warnings

    def take_warnings(self) -> list[str]:
        """
        Returns the warnings collected so far (e.g. an interface name that matched no port and was wired to the only
        port of its node) and clears the list, so that a caller can show them once.
        :return: The collected warning messages, oldest first.
        """
        collected = list(self._warnings_list())
        self.warnings = []
        return collected

    @staticmethod
    def _get_adapter(
        gns3_node_info: dict[str, Any],
        intf: Interface,
        warnings: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        Looks for a GNS3 adapter matching the given interface. Tries, in
        order: exact name match (case-insensitive); if the node has
        exactly one port, that port regardless of name - single-port node
        types (e.g. VPCS's 'Ethernet0') often don't share the topology
        config's interface naming convention (e.g. 'gi0/0'), but there's
        no ambiguity when there's only one port; a port whose trailing
        number matches the requested name's trailing number, if exactly
        one candidate matches - different GNS3 templates have been
        observed to use different naming conventions entirely (e.g.
        'gi0/2' vs. plain 'Ethernet2'), but both still encode the same
        port index at the end. These are corrections of a name, not
        invented values, so they stay automatic; each one is logged and,
        if ``warnings`` is given, also appended to it (once per distinct
        message) so that a caller can show what was corrected.
        :param gns3_node_info: GNS3 node information.
        :param intf: Interface of the node.
        :param warnings: List that receives a message when a name was corrected by one of the two fallbacks (optional).
        :return: Returns the GNS3 adapter information.
        :raises ValueError: Is thrown when no adapter can be associated with the given interface.
        This may happen because the names are not the same.
        """
        ports = gns3_node_info["ports"]
        for adapter in ports:
            if adapter["name"].lower() == intf.name.lower():
                return adapter

        if len(ports) == 1:
            message = (
                f"Node '{gns3_node_info['name']}' has no port named "
                f"'{intf.name}', using its only port "
                f"'{ports[0].get('name')}' instead"
            )
            logger.warning(message)
            if warnings is not None and message not in warnings:
                warnings.append(message)
            return ports[0]

        requested_number = GNS3Connection._trailing_number(intf.name)
        if requested_number is not None:
            matches = [
                adapter
                for adapter in ports
                if GNS3Connection._trailing_number(adapter.get("name", ""))
                == requested_number
            ]
            if len(matches) == 1:
                message = (
                    f"Node '{gns3_node_info['name']}' has no port named "
                    f"'{intf.name}', using port '{matches[0].get('name')}' "
                    f"instead (matched by port number)"
                )
                logger.warning(message)
                if warnings is not None and message not in warnings:
                    warnings.append(message)
                return matches[0]

        available = ", ".join(str(port.get("name")) for port in ports) or "none"
        raise ValueError(
            f"Interface {intf.name} on {intf.parent.name} cannot be associated to any adapter of the {gns3_node_info['name']} template. "
            f"Available ports: {available}."
        )

    def _link_exists(
        self,
        node_id_a: str,
        node_id_b: str,
        port_a: tuple[int, int] | None = None,
        port_b: tuple[int, int] | None = None,
    ) -> bool:
        """
        Checks whether a link already exists between the two given nodes,
        based on the links collected at construction time (incremental
        mode only). Two nodes can be linked more than once over different
        ports: with ``port_a``/``port_b`` ((adapter_number, port_number) on
        each node) only a link using exactly those ports counts.
        :param node_id_a: GNS3 node_id of one endpoint
        :param node_id_b: GNS3 node_id of the other endpoint
        :param port_a: (adapter_number, port_number) on node a (optional)
        :param port_b: (adapter_number, port_number) on node b (optional)
        :return: True if a link between exactly these two nodes (and ports) already exists
        """
        wanted = {node_id_a, node_id_b}
        for link in self._existing_links:
            if {endpoint["node_id"] for endpoint in link["nodes"]} != wanted:
                continue
            if port_a is None or port_b is None:
                return True
            ports = {
                (
                    endpoint["node_id"],
                    endpoint.get("adapter_number"),
                    endpoint.get("port_number"),
                )
                for endpoint in link["nodes"]
            }
            if ports == {(node_id_a, *port_a), (node_id_b, *port_b)}:
                return True
            if any(
                endpoint.get("adapter_number") is None for endpoint in link["nodes"]
            ):
                return True  # no port information to tell links apart: same as before, one link per pair
        return False

    def _pair_link_without_port_information(
        self, node_id_a: str, node_id_b: str
    ) -> bool:
        """True if an existing link between exactly these two nodes carries no adapter/port numbers (so it is one per pair)."""
        wanted = {node_id_a, node_id_b}
        return any(
            {endpoint["node_id"] for endpoint in link["nodes"]} == wanted
            and any(
                endpoint.get("adapter_number") is None for endpoint in link["nodes"]
            )
            for link in self._existing_links
        )

    def connect_nodes(
        self,
        node_1: GenericNode,
        node_2: GenericNode,
        intf_1: Interface | None = None,
        intf_2: Interface | None = None,
    ) -> dict[str, Any] | None:
        """
        Connects two GNS3 nodes from the same GNS3 project together.
        Two nodes can be linked more than once over different interfaces: pass the interfaces of the
        link to create (``intf_1`` on ``node_1``, ``intf_2`` on ``node_2``). Without them the first interface
        of each node that leads to the other one is used.
        An interface name that matches no port is corrected when that is unambiguous (the only port of the node, or the one port with
        the same trailing number); the correction is logged and recorded in ``self.warnings`` (see ``take_warnings``), anything
        else is an error.
        :param node_1: Node to connect to ``node_2``.
        :param node_2: Node to connect to ``node_1``.
        :param intf_1: Interface of ``node_1`` of the link (optional)
        :param intf_2: Interface of ``node_2`` of the link (optional)
        :return: Returns the newly generated GNS3 link information. `None`` is returned, if the ``Settings.IS_DRY_RUN`` or ``Settings.ONLY_ON_ESXI`` options are True.
        :raises ValueError: Is thrown when no adapter can be associated with the given interface.
        This may happen because the names are not the same.
        :raises RuntimeError: Is thrown when both nodes have no connection in the graph to each other.
        May also be thrown when one of the nodes does not exist in GNS3.
        """
        if Settings.ONLY_ON_ESXI:
            return None
        intf_1 = intf_1 or node_1.get_interface(node_2)
        intf_2 = intf_2 or node_2.get_interface(node_1)

        if intf_1 is None or intf_2 is None:
            raise RuntimeError(
                f"Node {node_1.name} has no internal connection to {node_2.name}"
            )

        gns3_info_1 = node_1.gns3_node_info
        gns3_info_2 = node_2.gns3_node_info

        if gns3_info_1 is None:
            raise RuntimeError(f"Node {node_1.name} does not exist on GNS3.")
        if gns3_info_2 is None:
            raise RuntimeError(f"Node {node_2.name} does not exist on GNS3.")

        if self.incremental and self._link_exists(
            gns3_info_1["node_id"], gns3_info_2["node_id"]
        ):
            # Some link between the two exists. It is only THIS one if it uses the same ports; a
            # parallel link over other interfaces is still missing and has to be created.
            if self._pair_link_without_port_information(
                gns3_info_1["node_id"], gns3_info_2["node_id"]
            ):
                return None  # the existing link cannot be told apart by ports: one link per pair, as before
            # An interface name that matches no port is an error here exactly as it is when no link exists yet (see below):
            # answering "None" ("already linked") for it used to report success for a link that was never made.
            try:
                found_1 = self._get_adapter(gns3_info_1, intf_1, self._warnings_list())
                found_2 = self._get_adapter(gns3_info_2, intf_2, self._warnings_list())
            except KeyError as exc:
                raise RuntimeError(
                    f"GNS3 gave no port list for {node_1.name} or {node_2.name} (missing {exc}), "
                    f"so {intf_1.name}/{intf_2.name} cannot be matched to a port."
                ) from exc
            if self._link_exists(
                gns3_info_1["node_id"],
                gns3_info_2["node_id"],
                (found_1["adapter_number"], found_1["port_number"]),
                (found_2["adapter_number"], found_2["port_number"]),
            ):
                return None

        # --------------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(
                Verbosity.NORMAL,
                f"Would connect {node_1.name}[{intf_1.name}] to {node_2.name}[{intf_2.name}]",
            )
            return None
        Verbosity.volumatic_print(
            Verbosity.NORMAL,
            f"Connects {node_1.name}[{intf_1.name}] to {node_2.name}[{intf_2.name}]",
        )
        # --------------------------------------------------------------------------------------------------------------

        adapter_1 = self._get_adapter(gns3_info_1, intf_1, self._warnings_list())
        adapter_2 = self._get_adapter(gns3_info_2, intf_2, self._warnings_list())

        payload = {
            "nodes": [
                {
                    "adapter_number": adapter_1["adapter_number"],
                    "node_id": node_1.gns3_node_info["node_id"],
                    "port_number": adapter_1["port_number"],
                },
                {
                    "adapter_number": adapter_2["adapter_number"],
                    "node_id": node_2.gns3_node_info["node_id"],
                    "port_number": adapter_2["port_number"],
                },
            ]
        }
        try:
            return self.post(
                f"{self.url}/v2/projects/{self.project['project_id']}/links",
                json=payload,
            )
        except requests.exceptions.HTTPError as exc:
            if getattr(exc.response, "status_code", None) == 400:
                logger.error(msg := "Invalid GET request was made.")
                raise RuntimeError(msg) from exc
            raise RuntimeError(
                f"Something went wrong while linking two nodes on {self.ip}"
            )

    def start_all_nodes(self) -> None:
        """
        Starts every node currently in this GNS3 project, one at a time.
        GNS3 does not start a node automatically when it's created via
        the API - without this, deploy_graph would create and link every
        node but leave the whole topology powered off.

        Every node is attempted, even after an earlier one fails, so a
        single bad node doesn't leave the rest of an otherwise-successful
        topology unstarted. A failure matching the known console-port-
        collision signature (a leftover QEMU process from an earlier
        delete not yet finished releasing the port) gets one retry after
        a short backoff before being counted as failed. Any still-failing
        nodes are reported together at the end; nodes that did start are
        left running.
        :return: Returns ``None`` if the ``Settings.ONLY_ON_ESXI``/``Settings.IS_DRY_RUN`` options are True.
        :raises TimeoutError: Is thrown when it takes too long to receive a response.
        :raises RuntimeError: Is thrown when it fails to collect the project's nodes, or when starting one or more nodes fails.
        """
        if Settings.ONLY_ON_ESXI:
            return
        # --------------------------------------------------------------------------------------------------------------
        if Settings.IS_DRY_RUN:
            Verbosity.volumatic_print(Verbosity.NORMAL, "Would start all GNS3 nodes")
            return
        # --------------------------------------------------------------------------------------------------------------

        try:
            nodes = self.get(
                f"{self.url}/v2/projects/{self.project['project_id']}/nodes"
            )
        except requests.exceptions.HTTPError as exc:
            logger.error(msg := "Failed to collect GNS3 node information.")
            raise RuntimeError(msg) from exc

        failed_names = []
        failure_details = []
        for node in nodes:
            Verbosity.volumatic_print(
                Verbosity.NORMAL, f"Starts GNS3 node {node['name']}"
            )
            start_url = f"{self.url}/v2/projects/{self.project['project_id']}/nodes/{node['node_id']}/start"
            try:
                self.post(start_url, timeout=_NODE_START_TIMEOUT_SECONDS)
                continue
            except requests.exceptions.HTTPError as error:
                if is_console_port_collision_error(error):
                    logger.warning(
                        f"Node '{node['name']}' hit a console port collision "
                        f"on start, retrying once after "
                        f"{_CONSOLE_PORT_COLLISION_RETRY_BACKOFF_SECONDS}s"
                    )
                    time.sleep(_CONSOLE_PORT_COLLISION_RETRY_BACKOFF_SECONDS)
                    try:
                        self.post(start_url, timeout=_NODE_START_TIMEOUT_SECONDS)
                        continue
                    except requests.exceptions.HTTPError as retry_error:
                        error = retry_error

                failed_names.append(node["name"])
                failure_details.append(str(error))
                logger.error(f"Failed to start GNS3 node '{node['name']}': {error}")

        if failed_names:
            # failure_details is folded into the message (not just logged)
            # so a console-port-collision signature that survived the
            # retry above is still detectable by is_console_port_collision_
            # error on the raised exception itself, e.g. for
            # VMOrchestrator to decide whether to capture SSH diagnostics.
            raise RuntimeError(
                f"Failed to start {len(failed_names)}/{len(nodes)} node(s): "
                f"{failed_names}. The rest started successfully; check the "
                f"GNS3 Web UI, then rerun deploy if needed (redeploys are "
                f"idempotent). Errors: {failure_details}"
            )
