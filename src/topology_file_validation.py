"""
Module which contains classes and functions to handle and validate the contents of the config file
"""

__autor__ = "Leon Eiböck"
__date__ = "15/07/2026"
__license__ = "GNU GPLv3"
__status__ = "In development"

from pathlib import Path
from typing import ClassVar

import yaml
from loguru import logger

from src.connections.api_handler import APIHandler
from src.graph.blocks.vlan import VirtualLan
from src.graph.environment import Environment

ESXI_MAX_ADAPTERS = 10
"""most network adapters VMware allows on one VM; edges and ``extra_interfaces`` of an ESXi VM together stay within it"""

MAX_INTERFACE_NAME_LENGTH = 32
"""longest accepted name of an interface that is declared without a link (``extra_interfaces``)"""

EXTRA_INTERFACES_KEY = "extra_interfaces"
"""optional top-level key of the topology file: {node name: [interface name, ...]} of ESXi VMs, for interfaces no edge uses"""


class TopologyFileValidation:
    """
    Class to handle and validate the contents of the config file
    """

    __VALID_ROLES: ClassVar[list[str]] = ["PC", "VM", "ROUTER", "SWITCH", "FW"]

    def __init__(self, path: str) -> None:
        """
        Initializes the ConfigFileHandler class
        :param path: Path to the YAML config-file

        :raises FileNotFoundError: Is thrown when the path does not exist.
        :raises TypeError: Is thrown when the path is not a string.
        :raises ValueError: Is thrown when the file is not a YAML file.
            May also be thrown when there is a template on GNS3 which has the same name as a template on ESXi and vice versa.
        :raises TimeoutError: Is thrown when a timeout occurs.
        """
        if not isinstance(path, str):
            logger.error(msg := f"Path must be a string. Current type: {type(path)}")
            raise TypeError(msg)
        if not Path(path).exists():
            logger.error(msg := f"File does not exists. Current path: {path}")
            raise FileNotFoundError(msg)
        if not Path(path).is_file() and not path.endswith((".yml", ".yaml")):
            logger.error(
                msg
                := f"Path does not link to *.yaml or *.yml file. Current path: {path}"
            )
            raise ValueError(msg)

        self.nodes: list[dict[str, str]] = []
        self.edges: list[list[str]] = []
        self.extra_interfaces: dict[str, list[str]] = {}
        """Interfaces of ESXi VMs that no edge uses (optional key ``extra_interfaces``): {node name: [interface name, ...]}."""
        self._other_content: dict = {}
        """Top-level keys of the file this class does not know (for example ``positions``); written back unchanged by ``save``."""

        self._path = Path(path)
        self.__node_names = set()
        """Variable to ensure node names are unique."""
        self.__node_images: dict[str, str] = {}
        """Image of every node name, to find out whether a node is hosted on ESXi."""
        self.__node_map = {}
        """Variable to ensure interfaces are not used twice per node."""
        self._available_templates = self.get_available_templates()

    @staticmethod
    def get_available_templates() -> set[str]:
        """
        Returns a set of all available templates which can be used as node images.
        Templates with same name on GNS3 and ESXi are not allowed, hence an ValueError will be raised.
        :return: Set of all available templates names.
        :raises TimeoutError: Is thrown when a timeout occurs.
        :raises ValueError: Is thrown when there is a template on GNS3 which has the same name as a template on ESXi and vice versa.
        """
        esxi_templates = APIHandler.get_esxi_template_names()
        gns3_templates = APIHandler.get_gns3_template_names()
        if esxi_templates & gns3_templates:
            logger.error(
                msg
                := f"Templates with the same name in GNS3 and ESXi are not allowed: {esxi_templates & gns3_templates}"
            )
            raise ValueError(msg)

        return esxi_templates | gns3_templates

    def read_file(self) -> dict:
        """
        Reads the contents of the YAML-file
        :return: The contents of the YAML-file as a dictionary
        :raises RuntimeError: Is thrown when an error occurs while trying to read the YAML-file.
        """
        try:
            with open(self._path, "r") as file:
                return yaml.safe_load(file)
        except Exception as e:
            logger.error(msg := f"Error reading file: {self._path}")
            raise RuntimeError(msg) from e

    def validate_file(self) -> None:
        """
        Validates the contents of the YAML-file as defined and makes nodes and edges available.
        :return:
        :raises KeyError: Is thrown when necessary keys are missing in the YAML-file.
        :raises TypeError: Is thrown when values are of the wrong type in the YAML-file.
        :raises ValueError: Is thrown when a value is not a valid option in the YAML-file or the format is incorrect.
        """
        content = self.read_file()
        if not {"edges", "nodes"} <= content.keys():
            logger.error(
                msg
                := f"Key 'edges' or 'nodes' not found in configuration file. Current keys: {list(content.keys())}"
            )
            raise KeyError(msg)

        self.nodes = content["nodes"]
        self.edges = content["edges"]

        if not isinstance(self.nodes, list):
            logger.error(
                msg := f"'nodes' must be of type list. Current type: {type(self.nodes)}"
            )
            raise TypeError(msg)
        if not isinstance(self.edges, list):
            logger.error(
                msg := f"'edges' must be of type list. Current type: {type(self.edges)}"
            )
            raise TypeError(msg)

        self.extra_interfaces = content.get(EXTRA_INTERFACES_KEY) or {}
        self._other_content = {
            key: value
            for key, value in content.items()
            if key not in ("nodes", "edges", EXTRA_INTERFACES_KEY)
        }

        for node_group in self.nodes:
            self.__validate_node_group(node_group)
        for edge in self.edges:
            self.__validate_edges(edge)
        self.__validate_extra_interfaces()

    def __validate_node_group(self, node_group: dict) -> None:
        """
        Helper-methode for validate_file. Validates the nodegroup of given node.
        :param node_group: Dictionary entry of nodes. Contains the image, role and names.
        :return:
        :raises KeyError: Is thrown when necessary keys are missing in the YAML-file.
        :raises TypeError: Is thrown when values are of the wrong type in the YAML-file.
        :raises ValueError: Is thrown when a value is not a valid option in the YAML-file or the format is incorrect.
        """
        if not isinstance(node_group, dict):
            logger.error(
                msg
                := f"Node group must be of type dict. Current type: {type(node_group)}"
            )
            raise TypeError(msg)
        if not {"image", "role", "names"} <= node_group.keys():
            logger.error(
                msg
                := f"Key 'image', 'role' or 'names' not found in configuration file under 'nodes'. Current keys: {node_group.keys()}"
            )
            raise KeyError(msg)
        if not isinstance(node_group["image"], str):
            logger.error(
                msg
                := f"Image must be of type string. Current type: {type(node_group['image'])}"
            )
            raise TypeError(msg)
        if (
            self._available_templates is not None
            and node_group["image"] not in self._available_templates
        ):
            logger.error(
                msg := f"Image {node_group['image']} not found on ESXi or GNS3"
            )
            raise ValueError(msg)

        if not isinstance(node_group["role"], str):
            logger.error(
                msg
                := f"Role must be of type string. Current type: {type(node_group['role'])}"
            )
            raise TypeError(msg)
        if node_group["role"] not in self.__VALID_ROLES:
            logger.error(
                msg
                := f"{node_group['role']} is not a valid role. Valid roles: {self.__VALID_ROLES}"
            )
            raise ValueError(msg)

        names = node_group["names"]
        if names is None:
            return
        if not isinstance(names, list):
            logger.error(
                msg
                := f"Names must be of type list or None. Current type: {type(names)}"
            )
            raise TypeError(msg)
        for name in names:
            if not isinstance(name, str):
                logger.error(
                    msg
                    := f"Entries of 'names' must be of type str. Current type: {type(name)}"
                )
                raise TypeError(msg)
        if len(names) != len(set(names)):
            logger.error(
                msg
                := f"Node names must be distinct. Not unique names: { {n for n in names if names.count(n) > 1} }"
            )
            raise ValueError(msg)
        if set(names) & self.__node_names:
            logger.error(
                msg
                := f"Node names must be distinct. Not unique names: {set(names) & self.__node_names}"
            )
            raise ValueError(msg)
        self.__node_names.update(names)
        for name in names:
            self.__node_images[name] = node_group["image"]

    def __validate_edges(self, edge: list) -> None:
        """
        Helper-methode for validate_file. Validates the entries of given edge.
        :param edge: List entry of edges. Contains the connections between the nodes.
        :return:
        :raises ValueError: Is thrown when a value is not a valid option in the YAML-file or the format is incorrect.
        """
        if len(edge) != 4:
            logger.error(msg := "List of 'edges' must be of length 4")
            raise ValueError(msg)
        if not all(isinstance(v, str) for v in edge):
            logger.error(msg := f"Contents of 'edge' must be of type str: {edge}")
            raise ValueError(msg)
        if not {edge[0], edge[2]} <= self.__node_names:
            logger.error(msg := f"Name not defined in 'nodes': {edge[0]}, {edge[2]}")
            raise ValueError(msg)

        intf_list_1 = self.__node_map.get(edge[0], [])
        intf_list_2 = self.__node_map.get(edge[2], [])
        if edge[1] in intf_list_1:
            logger.error(
                msg := f"Interface {edge[1]} is used twice in edges of {edge[0]} node"
            )
            raise ValueError(msg)
        if edge[3] in intf_list_2:
            logger.error(
                msg := f"Interface {edge[3]} is used twice in edges of {edge[2]} node"
            )
            raise ValueError(msg)

        intf_list_1.append(edge[1])
        intf_list_2.append(edge[3])
        self.__node_map[edge[0]] = intf_list_1
        self.__node_map[edge[2]] = intf_list_2

    @staticmethod
    def check_interface_name(name: object) -> None:
        """
        Checks the name of an interface that is declared without a link (free text, but it becomes part of an ESXi
        port group name and of a GNS3 port name).
        :param name: the name to check
        :return:
        :raises ValueError: Is thrown when the name is not a string, is empty, has leading or trailing whitespace,
            contains non-printable characters or is longer than ``MAX_INTERFACE_NAME_LENGTH``.
        """
        if not isinstance(name, str):
            raise ValueError(
                f"Interface name must be a string. Current type: {type(name)}"
            )
        if not name:
            raise ValueError("Interface name must not be empty")
        if name != name.strip():
            raise ValueError(
                f"Interface name must not start or end with whitespace: {name!r}"
            )
        if not name.isprintable():
            raise ValueError(
                f"Interface name contains unprintable characters: {name!r}"
            )
        if len(name) > MAX_INTERFACE_NAME_LENGTH:
            raise ValueError(
                f"Interface name is longer than {MAX_INTERFACE_NAME_LENGTH} characters: {name!r}"
            )

    def __validate_extra_interfaces(self) -> None:
        """
        Helper-methode for validate_file. Validates ``extra_interfaces``: a mapping of node name to a list of
        interface names, only for ESXi-hosted nodes, each name valid, unique per node and not used by an edge of that
        node (also not through the same port group, ``gi0/1`` and ``gi0-1`` collide), and together with the edges at
        most ``ESXI_MAX_ADAPTERS`` interfaces per node.
        :return:
        :raises TypeError: Is thrown when the key or one of its values has the wrong type.
        :raises ValueError: Is thrown when a node is unknown or not on ESXi, a name is invalid, used twice or the
            adapter limit is exceeded.
        """
        if not isinstance(self.extra_interfaces, dict):
            logger.error(
                msg
                := f"'{EXTRA_INTERFACES_KEY}' must be of type dict. Current type: {type(self.extra_interfaces)}"
            )
            raise TypeError(msg)

        for node, interfaces in self.extra_interfaces.items():
            if node not in self.__node_names:
                logger.error(
                    msg
                    := f"Node {node!r} in '{EXTRA_INTERFACES_KEY}' is not defined in 'nodes'"
                )
                raise ValueError(msg)
            if (
                Environment.get_environment(self.__node_images[node])
                != Environment.ON_ESXI
            ):
                logger.error(
                    msg
                    := f"Node {node!r} in '{EXTRA_INTERFACES_KEY}' is not hosted on ESXi, only ESXi VMs can have interfaces without a link"
                )
                raise ValueError(msg)
            if not isinstance(interfaces, list):
                logger.error(
                    msg
                    := f"'{EXTRA_INTERFACES_KEY}' of {node} must be of type list. Current type: {type(interfaces)}"
                )
                raise TypeError(msg)

            taken = {
                VirtualLan.port_group_name(node, used)
                for used in self.__node_map.get(node, [])
            }
            for interface in interfaces:
                try:
                    self.check_interface_name(interface)
                except ValueError as error:
                    logger.error(msg := f"'{EXTRA_INTERFACES_KEY}' of {node}: {error}")
                    raise ValueError(msg) from error
                port_group = VirtualLan.port_group_name(node, interface)
                if port_group in taken:
                    logger.error(
                        msg
                        := f"Interface {interface} of {node} is used twice (by an edge or in '{EXTRA_INTERFACES_KEY}')"
                    )
                    raise ValueError(msg)
                taken.add(port_group)

            total = len(self.__node_map.get(node, [])) + len(interfaces)
            if total > ESXI_MAX_ADAPTERS:
                logger.error(
                    msg
                    := f"{node} would have {total} interfaces, VMware allows at most {ESXI_MAX_ADAPTERS} network adapters per VM"
                )
                raise ValueError(msg)

    def add_node(self, name: str, role: str, image: str) -> None:
        """
        Adds a node to self.nodes - merged into an existing node group if
        one already has this exact role+image, otherwise added as a new
        group. Does not validate or save; call validate_file() and
        save() afterward.
        :param name: name of the new node
        :param role: role of the new node, e.g. "ROUTER"
        :param image: image/template name of the new node
        :return:
        """
        for node_group in self.nodes:
            if node_group["role"] == role and node_group["image"] == image:
                node_group["names"].append(name)
                return
        self.nodes.append({"names": [name], "role": role, "image": image})

    def remove_node(self, name: str) -> None:
        """
        Removes a node by name from its group (dropping the group
        entirely if it becomes empty) and drops any edge referencing it.
        Does not validate or save; call validate_file() and save()
        afterward if used on an already-validated instance.
        :param name: name of the node to remove
        :return:
        """
        for node_group in self.nodes:
            if node_group["names"] and name in node_group["names"]:
                node_group["names"].remove(name)
        self.nodes = [group for group in self.nodes if group["names"]]
        self.edges = [edge for edge in self.edges if name not in (edge[0], edge[2])]
        self.extra_interfaces.pop(name, None)

    def add_edge(self, node1: str, if1: str, node2: str, if2: str) -> None:
        """
        Adds an edge to self.edges. An interface of the edge that was declared without a link in ``extra_interfaces``
        is linked now and leaves ``extra_interfaces`` (an interface is either in an edge or in ``extra_interfaces``).
        Does not validate or save.
        """
        self.remove_extra_interface(node1, if1)
        self.remove_extra_interface(node2, if2)
        self.edges.append([node1, if1, node2, if2])

    def remove_edge(
        self,
        node1: str,
        node2: str,
        if1: str | None = None,
        if2: str | None = None,
    ) -> None:
        """
        Removes the edge(s) directly connecting node1 and node2 (regardless
        of which side is listed first). Without interfaces that is every
        edge between the two nodes; with ``if1`` (interface on node1) and/or
        ``if2`` (interface on node2) only the edge using exactly those
        interfaces, so one of several parallel links can be removed.
        Does not validate or save.
        """

        def matches(edge: list[str]) -> bool:
            if edge[0] == node1 and edge[2] == node2:
                near, far = edge[1], edge[3]
            elif edge[0] == node2 and edge[2] == node1:
                near, far = edge[3], edge[1]
            else:
                return False
            return (if1 is None or near == if1) and (if2 is None or far == if2)

        self.edges = [edge for edge in self.edges if not matches(edge)]

    def add_extra_interface(self, node: str, interface: str) -> None:
        """Adds an interface without a link to ``extra_interfaces``. Does not validate or save."""
        self.extra_interfaces.setdefault(node, []).append(interface)

    def remove_extra_interface(self, node: str, interface: str) -> None:
        """
        Removes an interface without a link from ``extra_interfaces`` (the node's entry is dropped when it becomes
        empty). Does not validate or save.
        """
        remaining = [
            name for name in self.extra_interfaces.get(node, []) if name != interface
        ]
        if remaining:
            self.extra_interfaces[node] = remaining
        else:
            self.extra_interfaces.pop(node, None)

    def as_dict(self) -> dict:
        """
        The content as it is written to a file: ``nodes`` and ``edges``, ``extra_interfaces`` only when there is any
        (a file without interfaces of that kind keeps exactly its old shape), then every other top-level key the file
        had, unchanged.
        :return: The content as a dictionary.
        """
        content: dict = {"nodes": self.nodes, "edges": self.edges}
        if self.extra_interfaces:
            content[EXTRA_INTERFACES_KEY] = self.extra_interfaces
        content.update(self._other_content)
        return content

    def save(self) -> None:
        """
        Writes the content back to this instance's own path, in the same shape read_file() reads: ``nodes`` and
        ``edges``, the optional ``extra_interfaces`` and every unknown top-level key the file had (see ``as_dict``).
        Overwrites the file in place.
        :return:
        :raises RuntimeError: Is thrown when an error occurs while trying to write the YAML-file.
        """
        try:
            with open(self._path, "w") as file:
                yaml.safe_dump(self.as_dict(), file, sort_keys=False)
        except Exception as e:
            logger.error(msg := f"Error writing file: {self._path}")
            raise RuntimeError(msg) from e
