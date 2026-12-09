# Developer Guide

This guide covers the architecture, conventions, and internal design decisions
relevant to developers working on ZFS Utilities.

## Contents

| Page                                                 | Description                                                         |
| ---------------------------------------------------- | ------------------------------------------------------------------- |
| [Architecture](architecture.md)                      | Overall design, script patterns, data flow                          |
| [GUI Charting](charting.md)                          | Chart rendering in the GTK3 GUI (matplotlib embed, fallback, deployment) |
| [Conventions](conventions.md)                        | Coding standards and patterns used throughout                       |
| [Coding Policies](coding-policies.md)                | Project coding policies for Bash and Python                         |
| [Bash Logging Exceptions](bash-logging-exceptions.md)| Scripts and output patterns exempt from the `log_msg` requirement   |
| [Testing](testing.md)                                | Automated test harness, mock infrastructure, and writing new suites |
| [Dependency Graph](dependency-graph.md)              | Where each dependency is declared and how GitHub's dependency graph learns it |
| [Lock Manager](lock-manager.md)                      | The interlock system for preventing conflicting operations          |
| [Two-Node Configuration](two-node-config.md)         | Centralised config for storage host / compute host scripts          |
| [Documentation Server](doc-server.md)                | MkDocs configuration and edit-in-MarkText integration               |

## Repository Structure

| Directory               | Contents                            |
| ----------------------- | ----------------------------------- |
| `/` (root)  | Project root (`bin/`, `lib/`, `python/`, `docs/`, `share/`, `tests/`, `session-notes/`, `spikes/`) |
| `bin/`      | Executable bash scripts                                             |
| `lib/`      | Sourced shell libraries                                             |
| `python/`   | GTK GUI frontend and Python helpers                                 |
| `docs/`     | This documentation                                                  |
| `share/`    | Static resources, templates, and sample configurations              |
| `tests/`    | Bash and Python test suites                                         |
| `session-notes/` | Each lane's working notes |
| `spikes/` | Charting proof-of-concept scripts (see [GUI Charting](charting.md)) |

## Key Dependencies

### Core runtime

- `bashinit` — session logging and `$mydir` setup. For development, symlink
  from the repo: `ln -sfn /path/to/repo/bin/bashinit ~`. `/root/bashinit`
  is auto-managed as a symlink by `deploy-version` and `switch-version`.
- `pv` — progress visualization for large transfers (`sudo apt install pv`)
- `python3` — runs the GUI and the transfer-rate pacer `lib/pace_stream.py`
  (a core prerequisite; `sudo apt install python3`)
- `zfsutils-linux` — ZFS userspace utilities (`sudo apt install zfsutils-linux`);
  on Debian this package is in the `contrib` archive — enable `contrib` in
  `/etc/apt/sources.list` (or the equivalent `.sources` file) if `apt` reports
  no installation candidate. On Debian the ZFS kernel module is built by
  `zfs-dkms` and needs the kernel headers; the prerequisite checker
  probes for the built module and remediates with the
  `linux-headers-<architecture>` meta package, which tracks every new
  kernel so routine upgrades keep rebuilding the module
- `rsync` — file synchronization (`sudo apt install rsync`)
- `python3` — required by config helpers, iSCSI scripts, and the GUI

### Two-node / iSCSI (only if using two-node mode)

- `openssh-client` (`ssh`, `scp`) — remote deployment and two-node host
  delegation
- `targetcli` (`rtslib-fb-targetctl`) — iSCSI target management on the storage
  host
- `open-iscsi` (`iscsiadm`) — iSCSI initiator on the compute host
- `qm` — Proxmox VE VM management tools (required on the two-node compute
  node; optional on a single node that uses VM features)

### GUI

The GUI is an optional way to use the utilities, but its packages are
required: `bin/check-prerequisites` fails without every one of them and the
installers offer to install them.

- `python3-gi`, `python3-gi-cairo`, `gir1.2-gtk-3.0` — GTK bindings
- `gir1.2-webkit2-4.1`, `libwebkit2gtk-4.1-0` — embedded documentation viewer

### Development / diagnostics

- `lsof` — used by `switch-version` and `zfs-diagnose-busy`

[Dependency Graph](dependency-graph.md) lists where each dependency is
declared and how GitHub's dependency graph learns it.

## Testing

The automated test framework lives in `tests/` and is run with `tests/run-tests`.
See the [Testing](testing.md) page for the full guide, including how to write
new suites and use the mock infrastructure.
