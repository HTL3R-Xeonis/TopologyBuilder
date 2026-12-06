# Mjonyr (repository TopologyBuilder)

**Mjonyr is the deploy and orchestration library and command-line tool of [Ginnungagap](https://github.com/HTL3R-Xeonis/Ginnungagap-Appliance).**
"Ginnungagap" is the name of the whole product; Mjonyr is the code name of this component. The repository keeps its
name TopologyBuilder; the Python distribution `topologybuilder`, the import root `src`, the `topologybuilder`
console command and the markers it writes on ESXi and GNS3 objects (`topologybuilder-image:...`) keep their names on
purpose. Its web app is [Igdrasyl (formerly TopologyOperator)](https://github.com/HTL3R-Xeonis/Igdrasyl).

Build and deploy network topologies to GNS3 and ESXi from a YAML topology
file. Nodes in the topology file can be either GNS3-simulated devices
(routers, switches, PCs) or full VMs deployed directly onto an ESXi host;
the two are bridged together at the network layer so the whole topology
behaves as one connected lab.

## How to Download

```bash
git clone https://github.com/HTL3R-Xeonis/TopologyBuilder.git
cd TopologyBuilder
```

## How to Setup (Debian-based systems)

A virtual environment is strongly recommended, since `requirements.txt` was
frozen from a specific development machine and may pull in more than a
system Python wants:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

This installs the pinned dependencies (from `pyproject.toml`) and registers
a `topologybuilder` console command in the venv, so you can run
`topologybuilder deploy ...` directly instead of `python main.py deploy
...` for the rest of this README - both work identically, since the console
command goes through the same `main()` entry point (logging setup
included). If you only want the dependencies without the console command,
`pip install -r requirements.txt` works too.

## Prerequisites

- Network access to the ESXi host and the GNS3 VM's management network.
- An ESXi host with a GNS3 VM already running, with a VLAN trunk NIC wired
  to a dedicated port group (see `esxi.trunk_port_group` below).
- The ESXi/GNS3 Template-API services this project queries for available
  image names (see `api.esxi_template_server_url`/`gns3_template_server_url`
  below) - or set `LITERAL_API_VALUES=true` to use the hardcoded template
  lists in `src/settings/settings.py` instead, for offline testing.

## Configuration

Two optional, git-ignored files let you avoid retyping the same values on
every invocation:

**`.env`** - copy [`.env.example`](.env.example) to `.env` and fill in
`ESXI_PASSWORD`/`GNS3_PASSWORD`. Loaded automatically via `python-dotenv`,
no flag needed. CLI flags (`--esxi_password`/`--gns3_password`) always take
precedence if both are given. The four service URLs can also be set here (or as plain
environment variables): `ESXI_TEMPLATE_SERVER_URL`, `GNS3_TEMPLATE_SERVER_URL`,
`TOPOLOGY_GENERATOR_URL`, `OVA_BASE_URL` (the HTTP server the ESXi hosts download
the template OVAs from, see below) - order of precedence: the `settings.yml`
`api:` section, then these variables, then the built-in lab addresses (an empty value counts as
unset, a trailing `/` is dropped). That is how a deployment that runs all services together points
every host at one place without touching any settings file.
`OVA_DEPLOY_PARALLEL` (or `api.ova_deploy_parallel`) sets how many OVA pull imports run at the same time onto one ESXi host:
default 3, at most 8, `1` imports one VM after the other.

**`settings.yml`** - copy [`settings.example.yml`](settings.example.yml) to
`settings.yml` and override whichever keys you need (ESXi host/datastore/
trunk port group, GNS3 project name, Template-API URLs, etc. - see the
example file for the full list). Load it with `--settings settings.yml` (or
`-s settings.yml`). Only the keys you actually list get overridden; anything
you omit keeps its built-in default. **Passwords are not supported in this
file** - `initialise_settings()` refuses to load one containing a `password`
key, so a secret never ends up sitting in a file on disk; use `.env` or the
CLI password flags instead.

Every value can also just be passed as a CLI flag on the command that needs
it (see `topologybuilder <command> --help`) - `.env`/`settings.yml` exist
purely for convenience when a value would otherwise be retyped constantly.

## ESXi VM/Port Group Cleanup

VM actions prefer the exact topology name. If ESXi has assigned a numeric
suffix such as `PC4 (10)` or `PC4_1`, they also recognize a unique matching
VM tagged `topologybuilder-image:...`. Untagged aliases are ignored, and
multiple managed aliases produce an error instead of selecting a VM.
`ESXiConnection.get_vm` reads name, power state and annotation of every VM
in one PropertyCollector call (`vm_table`) and applies that rule to it;
`get_vms(names)` resolves several names from the same single read, power
state included. Reading `vm.name` per VM had cost one round trip per VM,
twice per lookup: 108 ms per `get_vm` with six VMs on .204, now 44 ms, and
Igdrasyl's node status list went from 536 ms to 58 ms (measured 2026-12-02).
After an OVA import, tagging and power-on use the VM reference returned by
the importer, so a changed inventory name cannot break that step.

A non-incremental `deploy` resets the ESXi vSwitch before wiring up the new
topology, which involves deleting port groups and (see below) VMs left over
from earlier deploys. Two safety mechanisms keep this from ever touching
anything this tool didn't create:

- **Port groups**: `esxi.trunk_port_group` and ESXi's own built-in `VM
  Network`/`Management Network` port groups are always protected from
  deletion, regardless of `esxi.ignore_port_groups`. Add any other port
  group you need preserved (e.g. a management NIC's port group) to
  `ignore_port_groups` in `settings.yml` - see
  [`settings.example.yml`](settings.example.yml) for a real example
  (`PG-MGMT`).
- **VMs**: every VM this tool imports is tagged with a
  `topologybuilder-image:<image>` annotation on creation. When
  `esxi.delete_unused_vms` is true (the default), a non-incremental `deploy`
  deletes any *tagged* VM that's no longer part of the current topology -
  cleaning up leftovers from an earlier deploy of a *different* topology,
  which would otherwise sit there indefinitely and could even block a
  port-group reset outright (ESXi refuses to delete a port group a VM's NIC
  is still attached to). The GNS3 VM is always auto-detected (any VM whose
  name contains `gns`, case-insensitive, whose guest OS is Ubuntu Linux
  (64-bit); the timestamped `-backup-<14 digits>` VMs a GNS3 VM redeploy
  leaves behind don't count) and is never deleted, no matter what
  `esxi.gns3_vm_name` is set to. A VM without the annotation -
  i.e. anything not created by this tool - is never touched, so this is safe
  to run on a shared ESXi host. Set `delete_unused_vms: false` in
  `settings.yml` to disable this cleanup entirely.

Both cleanup steps (and the vSwitch reset itself) are skipped entirely in
`--incremental` mode, which never removes anything.

Port groups are not left behind by a live delete either: `TopologyBackend.remove_node` deletes the port groups of
the removed ESXi VM, including the one the last removed end of a direct link sat on (read from the VM's adapters
before the VM is deleted), as long as nothing else uses them. `delete_orphans` deletes the port groups a deleted
orphan VM leaves unused (only those that were in use before, never an unrelated unused group). Port groups on the tool's vSwitch that no adapter uses and that the topology does not describe
(leftovers of earlier deletes or of a deployment torn down by hand) are found as orphans of the type
`esxi_port_group`.

An incremental deploy keeps the VLAN id of every link that already exists:
the ids are numbered by position in the topology file, so a link added in
the middle would otherwise shift the ids of all later ones, while their port
groups stay on ESXi. The deploy reads the ids of the existing port groups and
reuses them; a new link gets the lowest id no port group on the vSwitch uses.
If two port groups of the topology already share one id (left by a deploy
from before this fix), the deploy stops before changing anything and names
them; `verify` reports them too and `verify --fix` re-tags the conflicting
port group. A new link on an ESXi VM that already has a Cloud node in GNS3
adds a port for it to that node (existing ports and their links stay); if
GNS3 refuses the update, the deploy stops with an actionable message.
GNS3 2.2.61 rejects port changes while a Cloud has existing links, including
when the Cloud is stopped. For a NEW port (a new interface, or a second link
of a VM that already has one) the incremental deploy therefore deletes that
Cloud's links, sets the ports and creates the links again in the same deploy
(they are gone for a moment); if GNS3 still refuses, the deploy says so and
the next deploy creates the links again. A port whose interface has left the
graph (`remove_interface`, `remove_link`) and that has no link is removed from
the Cloud node (before 2026-12-05 it stayed, and a later interface that took
over its VLAN id left two ports on one host interface); removing unused ports
alone never detaches links - if GNS3 refuses, that is only logged.

Both mechanisms above only ever run as part of a non-incremental `deploy`.
For a live, one-node/one-link-at-a-time consumer of this library (like
Igdrasyl, formerly TopologyOperator), a delete can partially fail - e.g. the GNS3 side is
removed but the matching ESXi VM delete times out, or vice versa - leaving
a real, live resource with nothing in the topology file describing it
anymore. Run `topologybuilder orphans` at any time (no deploy needed) to
find exactly that kind of leftover, or `orphans --fix` to delete it. See
the command table below.

## Library use: `TopologyBackend`

[Igdrasyl](https://github.com/HTL3R-Xeonis/Igdrasyl) uses this project as a library, not through the
CLI. `src.backend.TopologyBackend` is the stable surface for operating an already deployed topology one step at a
time, keeping the topology YAML in sync - a change is deployed live first and written to the file only once that
succeeded, so a failure leaves the file describing what is really there:

| Method | Purpose |
|---|---|
| `deploy_topology(file, yaml_text)` | Validate, then deploy a whole topology (incremental per `Settings.INCREMENTAL_DEPLOY`) |
| `add_node` / `remove_node` | Deploy / delete one node live and update the file. `remove_node` also deletes the removed ESXi VM's port groups and afterwards rewrites the GNS3 VM's boot-time VLAN service |
| `add_interface(file, node, interface)` / `remove_interface(file, node, interface)` | Give an ESXi VM a network interface without a link / remove one again, while the VM keeps running (a vmxnet3 adapter is hot-added / hot-removed, on its own isolated port group `<node>_<interface>`; the VM's Cloud node on GNS3 gets / loses a port for it). Such interfaces are stored under `extra_interfaces` in the topology file (see below), written only after the deploy succeeded. A link to the interface can be added later with `add_link`. `add_interface` refuses an invalid or already used name and more than 10 adapters per VM; `remove_interface` refuses an interface an edge still uses (remove the link first) and the last interface of a VM |
| `add_link` / `remove_link(file, node1, node2, if1=None, if2=None)` | Connect / disconnect two nodes live and update the file. Two nodes can be linked more than once over different interfaces (`Graph.edges`, `Interface.peer`): `if1`/`if2` pick the link to remove (the live link is also found when GNS3's port name is written differently: same name ignoring case, the node's only port, or the one port with the same trailing number), without them every edge between the two leaves the file and the first live link goes; the GNS3 VM's boot-time VLAN service is rewritten afterwards |
| `verify(file, fix=False, fix_vlan_subinterfaces=False)` | The `verify` checks; with `fix=True` first the low-risk repairs. Returns `(repairs, [(passed, description)])`; includes the GNS3 VM VLAN subinterface check and the boot-time VLAN service check (`fix=True` writes that service). Re-creating missing subinterfaces is NOT part of `fix`, only `fix_vlan_subinterfaces=True` does it (see the warning below) |
| `repair_vlan_subinterfaces(file)` | Only the subinterface repair (re-create missing ones, restart the ESXi VMs' Cloud nodes); returns what was done, empty if nothing was missing |
| `find_orphans(file)` / `delete_orphans(file, orphans)` | Live resources no node in the file describes (and their permanent deletion). Each entry has the type `gns3_node`, `esxi_vm` or `esxi_port_group`; after a delete the GNS3 VM's boot-time VLAN service is rewritten for the topology |

## GNS3 VM Deploy (used by Igdrasyl, not the CLI)

`src.gns3_vm_deploy.deploy_fresh_gns3_vm` replaces the configured GNS3 VM
with a freshly imported one from its own OVA - no CLI command calls this
directly (it's exposed as a GUI action and startup auto-recovery in
[Igdrasyl](https://github.com/HTL3R-Xeonis/Igdrasyl)),
but the settings it reads live here: `esxi.gns3_vm_ova_path`,
`esxi.gns3_vm_mgmt_network`, and optionally `esxi.gns3_vm_mac_range`
(`[start_mac, end_mac]` - pins a freshly deployed GNS3 VM's MAC to that
range instead of inheriting the old VM's own, e.g. so a DHCP server can
be set up to only hand out addresses in that range; the old VM's MAC is
kept as-is if it's already in range). Not yet in this repo's own
[`settings.example.yml`](settings.example.yml) since the CLI never reads
them - see Igdrasyl's own `settings.example.yml` and README for
the full picture, including the GUI's delete-old-VM option. A freshly deployed
GNS3 VM always gets **8 vCPUs and 16 GB RAM** (at most as many vCPUs as the host has logical processors, at most half of the host's memory) (the stock OVA's 1 vCPU / 2 GB is far
too little for a few IOSv nodes); `deploy_fresh_gns3_vm` takes `cpus` and
`memory_mb` to choose otherwise.

## Topology Config File

The topology itself (what `validate`/`visualize`/`deploy` operate on) is a
separate YAML file with two top-level keys, `nodes` and `edges` - see
[`topology_example.yaml`](topology_example.yaml) for a full example.

`nodes` is a list of node groups, each sharing one image/role:

```yaml
nodes:
  - image: Cisco IOSv 15.6(1)T   # must match a GNS3 or ESXi template name
    role: ROUTER                 # one of: PC, VM, ROUTER, SWITCH, FW
    names:
      - ISP1-BB1
      - ISP1-BB2
```

`image` determines where the node ends up: an image found among the GNS3
server's own templates deploys as a GNS3 node; an image found among the ESXi
template catalog deploys as a full ESXi VM (`role: VM` is the natural choice
for these, but any role works - it's the image, not the role, that decides
the environment). The same image name may not exist on both catalogs at
once. Matching is case/whitespace-insensitive.

`edges` is a flat list of 4-element connections, `[node_a, interface_a,
node_b, interface_b]`:

```yaml
edges:
  - [ISP1-BB1, gi0/0, ISP1-BB2, gi0/0]
```

Optionally, a third top-level key `extra_interfaces` gives ESXi VMs interfaces that no edge uses (each becomes a
vmxnet3 adapter on its own port group, without a link; this is what `add_interface` writes):

```yaml
extra_interfaces:
  <node name>:
    - <interface name>
```

Only ESXi-hosted nodes may appear there; a name must be a printable string without leading/trailing whitespace, at
most 32 characters, unique per node and not used by an edge of that node (also not through the same port group name,
`gi0/1` and `gi0-1` collide); edges and extra interfaces of one VM together may not exceed 10 adapters. Other
top-level keys (for example `positions`, which Igdrasyl stores) are kept unchanged when the file is saved.

An edge between two GNS3-hosted nodes becomes a direct GNS3 link. An edge
touching an ESXi-hosted node gets bridged through a GNS3 Cloud node bound to
a VLAN subinterface on the GNS3 VM. An edge between two ESXi-hosted nodes
needs no GNS3-side wiring at all - both VMs' vNICs are placed on the same
VLAN-tagged port group.

An ESXi-hosted node's vNICs are wired to its topology interfaces by name, one
port group per edge touching it. The OVA is not uploaded through this
machine: the ESXi host pulls it itself over HTTP (pull import, ESXi 6.7 or
newer) from `<api.ova_base_url>/<source dir>/<file>`, where the source dir and
the file name come from the ESXi Template-API. This project only reads the
OVF descriptor out of the OVA (HTTP range requests), builds the import
specification and replaces the VM's NIC list entirely from the topology -
however many networks the OVA template itself declares, the resulting VM
always ends up with exactly as many vmxnet3 adapters as the topology defines.
The OVA server must serve the files with `Content-Length` and range support
(`Accept-Ranges: bytes`) and the ESXi hosts must be able to reach it. Before
the first pull on a host the `httpClient` firewall ruleset of that host is
enabled through the host API with the login the tool already uses; if that
fails the error names the manual command
`esxcli network firewall ruleset set -r httpClient -e true`. A full deploy
first checks that every needed OVA is readable at its URL, before anything is
removed.

A pull import that fails or is aborted (error, timeout, Ctrl-C) cleans up after
itself, but only what that import created: after the lease is aborted, the VM
of that name is destroyed if it did not exist before, and the datastore folder
`<vm name>` (or the numbered `<vm name>_<n>` ESXi picks when the name is taken)
is deleted if it did not exist before and no registered VM lives in it. A
failing cleanup step only logs a warning with the manual hint and never
replaces the original error. The error text of a failed pull task includes the
whole ESXi fault (type, message, HTTP status code, nested causes). A pull is given up when the host reports no
progress for `Settings.API.OVA_DEPLOY_STALL_SECONDS` (600 s), so a big OVA on a slow disk that keeps progressing is
not cut off by a fixed time; `OVA_DEPLOY_TIMEOUT_SECONDS` (4 hours) stays as an upper bound whatever the progress.
Both are `Settings.API` attributes, not keys of `settings.yml`. Open: once,
right after an aborted import, the next import of the same name failed with an
HTTP 403 reported by the pull task that a retry did not repeat; the cause is
not known.

## Usage

Every command below can be run either as `topologybuilder <command> ...` (if
you installed with `pip install -e .`, see Setup above) or as `python
main.py <command> ...` - both invoke the exact same code path, so pick
whichever is available in your environment.

| Command | Purpose |
|---|---|
| `topologybuilder generate "<prompt>" [--output PATH]` | Generates a topology file from a natural-language prompt via the Mimyr (topology generator) API, writes it to `--output` (defaults to `--topology`'s current value), validates it, and prints the resulting graph. Retries generation up to `generate_max_retries` (settings.yml, default 3) times if a result fails validation, then errors out. Does not deploy. |
| `topologybuilder validate` | Validate the topology file without building or deploying anything. |
| `topologybuilder visualize [--detail \| --tree]` | Build the topology graph and print a force-directed ASCII diagram; `--tree` prints a colored tree of each device's exact interface-to-interface connections instead, and `--detail` prints the full internal representation. |
| `topologybuilder deploy --address ... --esxi_username ... [--dry_run] [--incremental] [--only_on_gns3 \| --only_on_esxi]` | Validate, build, and deploy the topology to GNS3/ESXi. `--dry_run` prints what would happen without changing anything. `--incremental` reuses existing port groups/VMs/GNS3 project/nodes/links instead of recreating them - never removes anything dropped from the topology file. |
| `topologybuilder generate-deploy "<prompt>" --address ... --esxi_username ... [--output PATH] [same deploy options as above]` | Generates a topology from a prompt exactly like `generate` (including its retry/validation behaviour), then immediately deploys it exactly like `deploy` - only if a valid topology was generated. |
| `topologybuilder destroy --address ... --esxi_username ...` | Tear down a previously deployed topology: deletes its ESXi-hosted VMs/port groups and its GNS3 project entirely (not just its nodes). |
| `topologybuilder verify --address ... --esxi_username ... [--fix]` | Structural health check against a deployed topology (GNS3 nodes started, ESXi VMs powered on, trunk NIC wiring, trunk port group security policy - promiscuous mode, MAC address changes and forged transmits must be accepted -, port groups present, the "GNS3 Cloud node ports" check (one line per ESXi VM with a Cloud node: it has a port for every interface that needs one, each port points at the interface's VLAN subinterface, no two ports share a host interface, no port of a removed interface still carries a link; an unused port without a link is only noted, read only, the next deploy or interface change adjusts the ports), and the "GNS3 VM VLAN subinterfaces" check: the `ip link` VLAN subinterfaces on the GNS3 VM vanish when that VM reboots, which silently cuts every link between a GNS3 node and an ESXi VM. Every `deploy` (and every node or link added or removed through the backend, and every `delete_orphans`) therefore also writes a managed boot-time service on the GNS3 VM (`/usr/local/sbin/topologybuilder-vlan-subinterfaces.sh` plus a systemd oneshot unit ordered before `gns3.service`), generated from the deployed topology and fully rewritten on each deploy, so it always matches the current VLANs and stale ones disappear; the "boot-time VLAN service" check compares it with the topology, and `--fix` (re)writes it, touching no running link; its SSH login uses `Settings.GNS3.USERNAME` / `GNS3_PASSWORD`). Not a ping test - this project never assigns IP addresses to nodes, so there's no address to ping; an ESXi VM's IP (if VMware Tools reports one) is shown for information only and never fails the check, since topology VLANs have no DHCP server. `--fix` applies a curated, low-risk set of automatic repairs first (power on a stopped ESXi VM, start a stopped GNS3 node, create a missing port group, re-tag a port group whose VLAN id differs from the topology's (`verify` reports such a port group, and two port groups sharing one id), set a deviating trunk port group's security policy to Accept) and re-checks afterward - never redeploys a genuinely missing VM/node, use `deploy --incremental` for that. **`--fix-vlan-subinterfaces`** additionally re-creates the missing VLAN subinterfaces on the GNS3 VM and restarts the Cloud nodes of the ESXi VMs so they bind to them again - **warning: on the project's lab this step twice took the ESXi host's network (and the GNS3 VM) down within seconds, the cause is not understood yet; only run it with someone ready to restart the blade**. |
| `topologybuilder orphans --address ... --esxi_username ... [--fix]` | Lists live GNS3 nodes, tool-created ESXi VMs and unused ESXi port groups (type `esxi_port_group`: no adapter on them, not part of the topology) that don't correspond to anything in the topology file - typically left behind when a live node/link delete (as used by Igdrasyl) partially fails, e.g. the GNS3 side deletes but the following ESXi VM delete times out, or vice versa, before the topology file itself is updated. `--fix` permanently deletes everything found instead of only listing it. Exits non-zero if any orphans remain, so it's safe to run unattended as a periodic health check. |
| `topologybuilder doctor --address ... --esxi_username ...` | Read-only preflight check against real infrastructure: vSwitch/trunk port group existence (or whether a deploy would auto-create them), which datastore would be used, GNS3 VM reachability, and Template-API reachability. Never mutates anything. No topology file needed. |
| `topologybuilder status --address ... --esxi_username ...` | Check connectivity to the ESXi host and GNS3 VM, and list GNS3 projects with each one's node/started counts. No topology file needed. |
| `topologybuilder templates` | List available ESXi and GNS3 template names - valid values for a node's `image` field. |
| `topologybuilder portgroups --address ... --esxi_username ...` | List the port groups configured on the ESXi host's vSwitch. |
| `topologybuilder logs [--lines N]` | Show the last `N` (default 50) lines of the log file. |

Global options (`--verbosity`/`-v`, `--settings`/`-s`, `--topology`/`-t`,
`--literal_api_values`/`-l`) go **before** the subcommand name:
`topologybuilder -v d -t ./my_topology.yaml deploy ...`. Run
`topologybuilder <command> --help` for a command's full option list.

By default, the GNS3 project a `deploy`/`destroy`/`verify`/`generate-deploy`
works on is named after the topology file's own stem (e.g.
`my_lab.yaml` -> project `my_lab`; `generate-deploy` uses its `--output`
file for this, not `--topology`) - set `gns3.project_name` in
`settings.yml` for a fixed name instead.

A typical first deploy, with nothing set in `.env`/`settings.yml`:

```bash
topologybuilder --topology ./topology_example.yaml deploy \
  --address 10.20.20.202 \
  --esxi_username root \
  --esxi_password '...'
```

## Testing

```bash
LITERAL_API_VALUES=true pytest tests
```

Last measured run (v1.1.0, 2026-12-06): 561 passed.

`LITERAL_API_VALUES=true` makes template-lookup calls return the hardcoded
literal set (see `src/settings/settings.py`) instead of hitting the real
template-listing services, so the suite runs without network access.

## License

GNU GPLv3 - see [LICENSE](LICENSE).
