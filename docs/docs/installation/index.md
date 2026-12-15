# Installation

ZFSutilities supports two deployment modes:

- **Single-node** — All ZFS pools are local to this host. No iSCSI, no
  separate storage server. Proxmox VE is optional; it is only needed if you
  want VM disk lifecycle management. This is the default for new installations.
- **Two-node** — A dedicated storage host exports zvols via iSCSI to a
  separate compute host running Proxmox VE VMs. The storage host does not need
  Proxmox VE.

For an overview of all documentation sections, return to the
[ZFS Utilities home page](../index.md).

## Capabilities by Deployment Mode

The table below summarizes what works where, before you choose between the
modes described above. The columns mirror the deployment situations this
guide uses throughout: the two single-node variants (Proxmox VE installed
or not) and the two two-node host roles. An em-dash (—) means the
capability does not apply in that situation. Two rules of thumb underlie
every row:

- **Core backup features follow the pools** — they run wherever the ZFS
  pools live: a single-node host or the two-node storage host.
- **VM disk and iSCSI features follow the VMs** — VM disk lifecycle
  requires Proxmox VE on the host running the VMs, and iSCSI tooling
  exists only in two-node mode.

| Capability                                                                              | Single-node (no Proxmox VE) | Single-node (with Proxmox VE) | Two-node storage host | Two-node compute host |
| --------------------------------------------------------------------------------------- | --------------------------- | ----------------------------- | --------------------- | --------------------- |
| [Snapshots and retention policies](../user-guide/retention.md)                          | Yes                         | Yes                           | Yes                   | —                     |
| [Daily backup](../user-guide/daily-backup.md)                                           | Yes                         | Yes                           | Yes                   | —                     |
| [Offsite backup and rotation](../user-guide/offsite-backup.md)                          | Yes                         | Yes                           | Yes                   | —                     |
| [Restore](../user-guide/restore.md)                                                     | Yes                         | Yes                           | Yes                   | —                     |
| Pool creation, health, and scrubbing                                                    | Yes                         | Yes                           | Yes                   | —                     |
| [GTK GUI](../user-guide/gtk-gui.md), documentation viewer, profiles, and scheduling     | Yes                         | Yes                           | Yes                   | Yes                   |
| [VM disk lifecycle](../user-guide/proxmox-integration.md)                               | —                           | Yes                           | Yes                   | Yes                   |
| VM archive and unarchive ([archive-vm](../commands-and-modules/commands.md#archive-vm)) | —                           | Yes                           | Yes                   | Yes                   |
| iSCSI target setup and LUN export/repair                                                | —                           | —                             | Yes                   | —                     |
| [Encrypted LUN workflow](zfs-keys.md)                                                   | —                           | —                             | Yes                   | —                     |
| iSCSI LUN mapping and initiator-side repair                                             | —                           | —                             | —                     | Yes                   |

On the two-node compute host the GUI is installed and runs, but the
ZFSutilities-managed pools are on the storage host, so its day-to-day role
there is the Dashboard — which in two-node mode adds the
[iSCSI issues panel](../commands-and-modules/two-node.md#dashboard-iscsi-issues-two-node-gui)
— and log browsing. The VM lifecycle scripts marked *both* in the
[two-node reference](../commands-and-modules/two-node.md) run on either
host and delegate over SSH as appropriate.

The Proxmox VE requirements behind these columns are detailed under
[Prerequisites](#prerequisites) below.

## Prerequisites

### Required

- **Debian-based Linux** (e.g., Linux Mint, Ubuntu, Proxmox VE)

- **ZFS pools already created** (`zpool create`) — or create one afterward
  from the GUI's Disks page wizard (storage host)

- **Root access**

- **Python 3** (for the GTK GUI)

- **WebKit2** — `apt install gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0` (required
     for the embedded documentation viewer)

!!! warning "ZFS root filesystem not tested"
    ZFS Utilities has **not been tested** on systems where the Linux root filesystem
    (`/`) is stored on a ZFS dataset (root-on-ZFS). Pool operations, snapshot
    retention, and iSCSI lifecycle scripts may interact with the root pool in
    unexpected ways. Proceed at your own risk.

!!! note "ZFS bookmarks"
    ZFSutilities never creates, destroys, sends, or makes decisions from ZFS
    bookmarks — they are tolerated but never acted upon. Bookmarks present in
    backup or destination pools are **untested** — ZFSutilities never replicates
    bookmarks, so any found there were created by other tooling.

### OpenZFS Version Requirements

An OpenZFS
2.1 baseline is assumed: core backups, snapshots, retention, restores, and
the read-only views work on any 2.1-or-newer installation. Operations that
need newer OpenZFS features are individually gated — before the GUI offers
or starts one, it checks the running version and refuses with a WARN when
the feature is not available. Nothing runs half-supported: an action either
passes its gate or is aborted up front.

The gates read `zfs version`, which prints two versions — the userland
tools (`zfs-2.2.2`) and the loaded kernel module (`zfs-kmod-2.2.2`). Every
feature decision uses the **kernel-module** version, because that is the
code that actually implements the feature. The two can differ after a
partial upgrade (new tools with an old module, or the reverse);
ZFSutilities warns when they don't match. Patch levels matter — the
minimums below are exact `major.minor.patch` versions:

| Capability             | Minimum OpenZFS | What it gates                                                                                                                                                                                                                               |
| ---------------------- | --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `draid`                | 2.1             | dRAID vdev topologies — reserved (no gated action yet)                                                                                                                                                                                      |
| `json_output`          | 2.3             | JSON output from `zfs`/`zpool` commands — reserved                                                                                                                                                                                          |
| `zfs_rewrite`          | 2.3.4           | Datasets page **Rewrite Data** action — `zfs rewrite -P` rewrites a filesystem's existing blocks in place so changed properties (compression, checksum, copies) apply to already-written data, without a full copy. It never changes a block size: **Migrate…** (Selected datasets scope) does. Where `zfs rewrite` is missing, Rewrite Data offers the Migrate copy-and-swap instead. Shipped in 2.3.4, not 2.3.0 |
| `raidz_expansion`      | 2.3             | RAID-Z expansion in the pool-growth dialogs — attaching disks to an existing raidz group; unsupported raidz rows grey out with the required version                                                                                         |
| `fast_dedup`           | 2.3             | the fast dedup implementation — reserved                                                                                                                                                                                                    |
| `direct_io`            | 2.3             | direct I/O on zvols — reserved                                                                                                                                                                                                              |
| `ssb_on_zvols`         | 2.4             | `special_small_blocks` on volumes — reserved                                                                                                                                                                                                |
| `ssb_non_power_of_two` | 2.4             | `special_small_blocks` with non-power-of-two recordsize values — reserved                                                                                                                                                                   |

Keys marked *reserved* are recognized by the capability layer so there is
one authoritative minimum per feature, but no ZFSutilities action is gated
on them yet — today only **Rewrite Data** (`zfs_rewrite`) and RAID-Z
expansion (`raidz_expansion`) enforce their gates. Rewrite Data's gate does
not refuse: where it fails, the action offers the Migrate copy-and-swap.

A version gate is necessary but not always sufficient. Features that change
on-disk state also need the pool itself to carry the matching feature flag.
**Rewrite Data** additionally checks the pool's `physical_rewrite` flag and
names the command that enables it
(`zpool set feature@physical_rewrite=enabled <pool>`) among its reasons for
offering the Migrate copy-and-swap. This covers the case
where the kernel module is new enough but a particular pool — created
earlier, or constrained by a pool compatibility setting — does not have the
feature enabled (`zpool get feature@physical_rewrite <pool>` shows its
state).

To see what you are running:

```bash
zfs version
```

The GUI's Performance tab also shows the detected kernel-module version
next to the ARC header. The module-level reference is
[`zfs_capabilities.py`](../commands-and-modules/python-modules.md#zfs_capabilitiespy).

### Proxmox VE (optional on single node and storage node)

Proxmox VE is **required** on a two-node compute host and on a single-node host
that runs VMs. It is **optional** on a single-node host that only needs ZFS
backup, snapshot, and retention features and on a two-node storage host.

- **Single node without VMs/iSCSI**: Proxmox VE is not required.
- **Compute node or single node with VMs**: Proxmox VE 8.x or 9.x is required
  for VM disk lifecycle integration.
- **Two-node storage node**: Proxmox VE is not required. The storage host is a
  plain Debian-based ZFS/iSCSI server.

!!! warning "Non-Proxmox hypervisors are unsupported"
    ZFSutilities VM disk lifecycle scripts are tightly coupled to Proxmox VE
    (`qm`, `/etc/pve/qemu-server/`, PVE config formats). Running these scripts
    against other hypervisors is unsupported and may damage VM configurations and data.

### GUI Desktop Environment

The GTK GUI requires a **GTK3-capable desktop environment or window manager**
with X11 or Wayland. Cinnamon is the tested and reference environment, but
GNOME, XFCE, and others may also work.

### Two-node Additional Prerequisites

For two-node mode, root SSH key trust must be established **in both
directions** between the storage host and compute host **before** running
the installer. The installer will verify this and fail early if either
direction is not working.

If root does not have an SSH key yet on a host, create one first. Accept
the default file location, and leave the passphrase empty so unattended
connections keep working:

```bash
sudo ssh-keygen -t ed25519
```

The `sudo` in these commands matters: the key that gets copied must be
root's, because the ZFSutilities tooling runs as root.

On the **storage host**:

```bash
sudo ssh-copy-id root@<compute-host>
```

On the **compute host**:

```bash
sudo ssh-copy-id root@<storage-host>
```

The storage and compute hosts also need a **high-speed IP network connection**
between them. VM disk traffic and runs over
this link, so its bandwidth and latency directly affect VM performance.
How to provide that connection (dedicated NICs, VLAN, bonded
links, etc.) is outside the scope of ZFSutilities.

The installer will also check for and offer to install the following iSCSI
packages if they are missing:

- **Storage host:** `targetcli-fb` (provides `targetcli` and the
  `rtslib-fb-targetctl` systemd service)
- **Compute host:** `open-iscsi` (provides the `iscsiadm` initiator tool and
  the socket-activated `iscsid` daemon)

## Quick Start

### Single-node (recommended for new installs)

```bash
sudo /path/to/zfsutilities-repo/bin/install-single-node
```

The installer will:

1. Check that required single-node prerequisites are present
2. Explain any missing prerequisites and offer to install them automatically
3. Install the documentation server (MkDocs) and explain what it provides
4. Prompt for your hostname (default: current hostname)
5. Generate the installation configuration file `/etc/zfsutilities/node.conf`
   (legacy `/etc/zfsutilities-node.conf` also works)
6. Deploy scripts as a **versioned installation** to `/usr/local/lib/zfsutilities/versions/<version>/`
7. Activate the version and wire it into active production:
    - Configure `PATH` in `/etc/profile.d` and `/etc/sudoers.d`
    - Create the `/root/bashinit` symlink
    - Create the `/usr/local/lib/zfsutilities/bin` symlink and library symlinks
    - Create links for the GUI and standalone documentation viewer in the installing user's
      home directory:
      **ZFSutilities GUI** and **ZFSutilities Documentation**

### Two-node

Run on the **storage host** (the machine with the ZFS pools):

```bash
sudo /path/to/zfsutilities-repo/bin/install-two-node
```

The installer will:

1. Check that required two-node prerequisites are present
2. Explain any missing prerequisites and offer to install them automatically
3. Install the documentation server (MkDocs)
4. Verify/offer to install the iSCSI target stack (`targetcli-fb`) on the
   storage host and the iSCSI initiator (`open-iscsi`) on the compute host
5. Prompt for storage host, compute host, storage network IP, iSCSI IQN
   prefix, and pool-to-target mappings
6. Generate the installation configuration file `/etc/zfsutilities/node.conf`
   (legacy `/etc/zfsutilities-node.conf` also works)
7. **Add iSCSI targets** on the storage host
8. Deploy scripts as a **versioned installation** on both hosts via SSH
9. Activate the version on both hosts and wire it into active production:
    - Configure `PATH` in `/etc/profile.d` and `/etc/sudoers.d`
    - Create the `/root/bashinit` symlink
    - Create the `/usr/local/lib/zfsutilities/bin` symlink and library symlinks
    - Create links in the installing user's home directory:
      **ZFSutilities GUI** and **ZFSutilities Documentation**
10. Verify SSH key authorization between hosts (each check retries for up
    to a minute, so a peer host that is still booting does not fail the
    verification; a failure that survives the retries stops the installer
    with the key-setup fix)
11. **Patch PVE's iSCSI rescan rate limit** on the compute host when PVE is
    detected — limits automatic `iscsiadm --rescan` to once per day, which
    eliminates repetitive kernel log spam on the storage host. If PVE is not
    detected, the installer prints a reminder that Proxmox VE is required on
    the compute host but does not fail.

The installer asks for an **iSCSI Qualified Name (IQN) prefix** when
configuring pool-to-target mappings. This becomes part of every iSCSI target's
persistent on-disk name and is baked in when the LUN is first created. Changing
it later requires recreating Proxmox iSCSI storage entries and re-mapping LUNs,
so accept the generated default unless your site already uses a registered
naming convention. See [Two-node configuration](../developer-guide/two-node-config.md)
for details.

See [Next Steps](#next-steps) for what to do after installation.

## How to Upgrade

### Upgrading with upgrade-zfsutilities (recommended)

Run the self-upgrade command on the host you want to upgrade:

```bash
sudo upgrade-zfsutilities
```

It performs a guarded, full-site upgrade:

1. **Checks GitHub** for the latest release and compares it with the active
   deployed version. When there is nothing newer, it says so and exits.
2. **Downloads the release** after asking you to confirm the upgrade.
3. **Checks this host against the incoming release's prerequisites**: the
   staged release's own `check-prerequisites` runs with the node's
   configured mode (`--single-node`/`--two-node`), anything missing is
   offered for interactive installation exactly as during a fresh install,
   and the upgrade aborts — with nothing changed — if the check cannot
   pass. (A release that predates the checker falls back to the deployed
   one.)
4. **Scans every host the release will be deployed to** — this host plus
   every host in the deployment groups — for files that were modified,
   added, or removed since their version was installed. Hosts may run
   different active versions; each is compared against its own baseline
   (the `MANIFEST.sha256` recorded at deploy time, or the matching release
   tarball for trees deployed before manifests existed).
5. **Shows the changes before touching anything**: per-host listings plus
   unified diffs of every modified file against the original release, then
   asks for approval.
6. **Archives approved changes on their host** under
   `salvaged-changes/<old-version>/<timestamp>/` (with a provenance README
   and a combined diff), so nothing is ever destroyed by an upgrade.
   Re-apply any change you still want, then re-deploy.
7. **Deploys via deploy-version** from the downloaded release tree, which
   copies the new version to every deployment-group host, and **stops
   there — nothing is activated**. The running system keeps its current
   version until you run switch-version yourself; the exact activation
   command is printed for every host, including the local one
   (`/usr/local/lib/zfsutilities/bin/switch-version <version>`, and
   `ssh root@<host> /usr/local/lib/zfsutilities/bin/switch-version <version>`
   for each remote — absolute paths, because a command handed to ssh runs
   in a non-login shell that never loads the product's PATH wiring). On
   two-node sites, run `sudo upgrade-zfsutilities` on each node.
   Activation also refreshes the `rtslib-fb-targetctl` systemd drop-ins on
   the storage host from the newly deployed version, so a release carrying
   drop-in changes (such as the encrypted-LUN boot restore hook) takes
   effect as soon as you activate it — no manual drop-in re-install.

Remote targets require root SSH access. Password authentication is fine:
ssh prompts for the password itself, and every connection in the upgrade
(including deploy-version's sync) multiplexes through one control master
per host — one password prompt per host. The host running the upgrade
needs `curl` and `mkdocs` (the same prerequisites deploy-version has).

### Why not install over the deployed code

Never hand-copy files into the active version tree or re-run
`deploy-version` over the version that is currently active. Unrecorded
local edits are destroyed with no archive and no prompt — and a plain
`rsync --delete` cannot warn you, because it does not know what the files
should contain. `upgrade-zfsutilities` exists precisely to catch and
preserve those edits: every deployment records a `MANIFEST.sha256` of the
files it installs, and the upgrade compares every deployment target
against that baseline before replacing anything.

### Manual upgrade (development checkouts)

For deploying uncommitted work from a repository checkout, use the manual
flow. Clone the release you want into a fresh directory (do not reuse an
old directory that may have local changes):

```bash
git clone https://github.com/wallart1/ZFSutilities.git \<target-directory\>
cd \<target-directory\>
```

Deploy it with [deploy-version](../commands-and-modules/two-node.md#deploy-version-repo-root)
from that directory. This copies the repository into a new version directory without touching the
running system:

```bash
sudo ./bin/deploy-version
sudo switch-version --list
sudo switch-version \<version\>
```

- [deploy-version](../commands-and-modules/two-node.md#deploy-version-repo-root) copies the current
  repo state into a new version directory without touching active production
- [switch-version](../commands-and-modules/two-node.md#switch-version-any-host) wires a deployed
  version into active production by updating the `current` symlink, refreshing `PATH` configuration,
  library symlinks, and desktop shortcuts
  + Roll back instantly: `sudo switch-version previous`
  + List deployed versions: `sudo switch-version --list`
  + Remove a version's wiring: `sudo switch-version --uninstall`

The versioned deployment model is described in the
[Architecture](../developer-guide/architecture.md) page.

### Node follow-up tasks after activating 0.145.3

The 0.145.3 release replaced the two-node lock transport and, during
its development, brought three pieces of node state to light that the
release does not set itself. One script shipped with the version checks a
node for all four tasks below and repairs what it finds. Run it on each node after
`switch-version`, first as a dry run:

```bash
sudo /usr/local/lib/zfsutilities/current/share/maintenance/node-fixups-0.145.3 --dry-run --acl-user <account>
```

A dry run lists what the node holds and what the script would do; it
changes nothing. To apply, leave out `--dry-run`. The script then lists
the same findings and asks before it changes anything; add `--yes` to
skip the question:

```bash
sudo /usr/local/lib/zfsutilities/current/share/maintenance/node-fixups-0.145.3 --acl-user <account>
```

| Task | Runs on | What it repairs |
| --- | --- | --- |
| `locks` | Both nodes | Lock-holder processes left behind by the earlier lock transport: a holder agent whose SSH session is gone, a lock feeder or SSH client whose job is gone. It then removes the locks of dead holders (`zfslockctl cleanup`). A process whose job is alive is never touched. |
| `mirror` | A node with the guest-config mirror | A `pve-guest-config-mirror.service` that predates the unit documented above, which builds each copy in a staging directory. The script rewrites only the `ExecStart` line, and reads the node and the reader account from the installed unit files. |
| `log-acl` | Any node | The ACL entries of one account under the log directory: the default entry, which every new log inherits and which denies the account the file, and the entries already on the log files. An entry on a directory itself is left alone. |
| `lvm-filter` | A node whose root filesystem is on a logical volume | The LVM device filter in `/etc/lvm/lvm.conf`, set to an allow-list: the devices that back the active volumes of the root filesystem's group are admitted and every other device is rejected, so the host's LVM no longer scans the volume groups inside VM disks. The initramfs copies of the file are refreshed. On any other node the task reports nothing to do. |

- `<account>` is the non-root account the log entries belong to; the
  `log-acl` task refuses to run without it.
- `--only <task>` runs one of the four.
- Each task is refused on its own, with the reason, and the others still
  run. The script exits `1` when anything was refused or failed; the
  refused and failed items are the `WARN` and `ERROR` lines.
- The mirror task does not install the mirror. On a node without it the
  task reports nothing to do; the setup block above installs it.
- A rewritten mirror unit that fails its check or its first run is
  restored at once. A successful rewrite keeps the previous unit beside
  it, as `pve-guest-config-mirror.service.bak-<date>`.
- The `locks` task is for holders left by 0.145.2 and earlier. From
  0.145.3 on, a forwarded lock cannot outlive the job that took it.
- The `lvm-filter` task proves its candidate filter with LVM before it
  writes anything: with the filter in force, the scan lists exactly the
  root's devices, the root's group stays whole and no duplicate-group
  warning remains. It refuses, and leaves the file as it is, when a
  volume group the filter would hide is active on the host, or when the
  file sets the filter more than once.
- The task takes the root's devices from the kernel's own list of what
  each volume is built on, so a root volume inside a thin pool is
  followed to the pool's devices.
- A filter names devices by their kernel names. On a node where the
  root's disk has a name the kernel gives in the order it finds the
  disks (`/dev/sda`, `/dev/sdb`, …), or an NVMe name beside a second
  NVMe controller, the task refuses: such a name can belong to another
  disk after a boot, and a filter that then misses the root's disk
  leaves the node unbootable. Set the filter there by hand, or leave it
  as it is.
- A filter that LVM refuses, a failed image rebuild or an image whose
  copy of the file was not refreshed restores the previous
  `lvm.conf` and rebuilds the images from it. The previous file is
  kept beside the new one, as `lvm.conf.bak-<date>`.
- The `lvm-filter` task does not reboot. Reboot the node in a window
  afterwards, so the boot path is proven with the new filter.

## Switching Modes

To switch from single-node to two-node, run `install-two-node`. It detects
the existing single-node config and prompts for the additional two-node
settings.

To switch from two-node to single-node, run `install-single-node`. It
rewrites the config for single-node mode. iSCSI scripts remain installed
but their operations are skipped.

The install scripts assume that storage devices and ZFS pools are *already active* on the new system
configuration. The install scripts themselves do not assist with this. After installation, the GUI's
Disks page wizard can create pools from unused disks on the storage host.

Run the install scripts at the node which has the storage pools.

## Uninstalling ZFSutilities

A dedicated `uninstall-zfsutilities` script is installed alongside the other
tools. Run it as `root` to remove the software from the current host:

```bash
sudo uninstall-zfsutilities
```

The script is interactive: it shows what is installed, explains the available
choices, and asks what you want to remove.

### Default uninstall

Removes the deployed software and production wiring:

- Versioned deployment under `/usr/local/lib/zfsutilities/`
- `/root/bashinit`, `/usr/local/lib/node-lib.sh`, and related symlinks
- `/etc/profile.d/zfsutilities.sh` and `/etc/sudoers.d/zfsutilities`
- Desktop shortcuts (`ZFSutilities GUI`, `ZFSutilities Documentation`)
- `/etc/cron.d/zfsutilities`
- systemd service/drop-in files installed by ZFSutilities

Your downloaded repository directories, configuration, logs, and history are preserved.

### Purge mode

Add `--purge` to also remove user data and system-integration remnants:

```bash
sudo uninstall-zfsutilities --purge
```

This also removes:

- `/etc/zfsutilities/node.conf`, `/etc/zfsutilities/two-node.conf`, and `/etc/zfsutilities/deploy.conf`
- `/etc/zfsutilities/iscsi-encrypted-luns.conf`
- `/var/lib/zfsutilities/config.json`, `/var/lib/zfsutilities/history.json`,
  `/var/lib/zfsutilities/profiles/`, `/var/lib/zfsutilities/scrub_state.json`,
  `/var/lib/zfsutilities/nextsnap`, and `/var/lib/zfsutilities/nextsnap_offsite`
- `/root/.cache/zfsutilities/`
- `/var/log/zfsutilities/` (session logs, cron log, rsync-backup log)
- Scripts, service, and logs from `share/cache-warm/`

### Two-node deployments

Run the uninstall on the storage host. To clean up the compute host as well,
add `--all-nodes`:

```bash
sudo uninstall-zfsutilities --purge --all-nodes
```

The script reads `/etc/zfsutilities/node.conf` (falling back to the legacy `/etc/zfsutilities-node.conf`), determines the peer host, and
runs the same uninstall command on it via SSH. If the peer is unreachable, the
local uninstall continues and a warning is printed so you can rerun with
`--all-nodes` later.

The peer's uninstall runs detached, and the script follows its log. If you
interrupt the script, or the connection drops, the peer's uninstall still runs
to its end; its log and status file are in `/var/tmp/zfsu-uninstall-*/` on the
peer, and the message names them. A peer that has no deployed uninstaller gets a
copy of the script to run from that directory. A finished run removes the
directory; a failed one keeps it.

### Non-interactive and dry-run use

- `--yes` / `-y` — skip all confirmation prompts
- `--dry-run` — print every action without modifying the system

```bash
sudo uninstall-zfsutilities --purge --yes
sudo uninstall-zfsutilities --purge --dry-run
```

### What is not removed

The uninstaller intentionally does **not** touch:

- ZFS pools, datasets, snapshots, or iSCSI targets/LUNs
- The Proxmox iSCSI rescan-rate patch on the compute host
  (`/usr/share/perl5/PVE/Storage/ISCSIPlugin.pm`)
- Packages that may be used by other software (e.g., MkDocs, mkdocs-material)
- A pre-existing `/root/bashinit.bak`

### Restartability and installer integration

The uninstall script is idempotent: if a previous run was interrupted, you can
rerun it safely. The install scripts (`install-single-node` and
`install-two-node`) detect remnants of a partial uninstall and offer to run
`uninstall-zfsutilities` first.

## Configuration Files

ZFSutilities uses two configuration files with different purposes.
The node configuration is not versioned; the runtime configuration
contains an internal schema version. Both files persist across version switches.

### Node Configuration (`/etc/zfsutilities/node.conf`)

System-wide settings generated by the installer. Contains node mode
(`single-node` or `two-node`), hostnames, storage-network IP, iSCSI IQN
prefix, and pool-to-target mappings. The legacy path `/etc/zfsutilities-node.conf`
is still recognized as a fallback.
See [Two-Node Configuration](../developer-guide/two-node-config.md) for
the full reference.

### Runtime Configuration (`/var/lib/zfsutilities/config.json`)

A shared JSON config read by both the GTK GUI and the bash scripts.
Contains the pool registry, retention policies, backup/offsite/restore
steps, checkagainst mappings, and GUI settings. It is created and
maintained by the application; the installer scripts do not populate it.

The file includes a `config_version` field that tracks the schema of the
JSON config independently of the software release version. When the
config structure changes, the GUI migrates the file automatically on
first access.

## What Gets Installed

### Versioned Scripts

Scripts are installed under `/usr/local/lib/zfsutilities/versions/<version>/`
and activated via symlink:

| Location                                              | Contents                                |
| ----------------------------------------------------- | --------------------------------------- |
| `/usr/local/lib/zfsutilities/versions/<version>/bin/` | All executable scripts                  |
| `/usr/local/lib/zfsutilities/versions/<version>/lib/` | `node-lib.sh`, `two-node-lib.sh`        |
| `/usr/local/lib/zfsutilities/versions/<version>/`     | Full project (docs, GUI, subdirs)       |
| `/usr/local/lib/zfsutilities/current`                 | Symlink → active version                |
| `/usr/local/lib/zfsutilities/bin`                     | Symlink → `current/bin/` (in `PATH`)    |
| `/usr/local/lib/zfsutilities/current/bin/zfsutilities-gui` | Symlink → `../python/zfsutilities_gui.py` |
| `/usr/local/lib/zfsutilities/current/bin/zfsutilities-docs` | Symlink → `../python/docs_viewer.py` |
| `/usr/local/lib/node-lib.sh`                          | Symlink → `.../current/lib/node-lib.sh` |
| `/usr/local/lib/rootcheck`                            | Symlink → `.../current/bin/rootcheck`   |

### Install Configuration

| Location                         | Contents                              |
| -------------------------------- | ------------------------------------- |
| `/etc/zfsutilities/node.conf`    | Node configuration                    |
| `/usr/local/lib/two-node-lib.sh` | Compatibility symlink → `node-lib.sh` |

### Two-node only (storage host)

| Location                                             | Contents                               |
| ---------------------------------------------------- | -------------------------------------- |
| `/etc/systemd/system/rtslib-fb-targetctl.service.d/` | systemd drop-ins for boot config       |
| `/etc/zfsutilities/iscsi-encrypted-luns.conf`        | Encrypted LUN registry (if applicable) |

See [ZFS Key Handling](zfs-keys.md) for the manual encrypted-zvol workflow.

### Two-node only (compute host)

| Location                                             | Contents                                    |
| ---------------------------------------------------- | ------------------------------------------- |
| `/etc/zfsutilities/node.conf`                        | Node configuration (copy)                   |
| `/etc/systemd/system/pve-guest-config-mirror.*`      | Optional guest-config mirror units (below)  |
| `/var/local/pve-guest-configs`                       | Optional mirror of `qemu-server/*.conf`     |
| `/var/local/pve-guest-configs.staging`               | Where a mirror run builds its copy         |

#### Guest-config mirror for non-root diagnostics (optional)

The PVE VM configs under `/etc/pve/nodes/<node>/qemu-server/` are the
ground truth for guest-disk questions (agent settings, disk buses,
serials), but a non-root account on the compute node cannot read them —
and unlike a normal filesystem, this cannot be fixed with `chmod`.
`/etc/pve` is **pmxcfs**, a FUSE filesystem whose permissions are fixed
and path-based by design: `chmod`/`chown` are rejected with
`Operation not permitted` **even for root**. The other apparent route —
adding the diagnostic account to the `www-data` group, which holds
group-read on the configs — must be avoided: PVE keeps its web UI
private key (`pve-www.key`), credential hashes (`user.cfg`), node TLS
keys, and storage credentials in that same group.

The workaround is a root-side mirror: a small systemd trio that copies
the live configs to a directory the diagnostic account can read,
re-run on every config change plus an hourly safety refresh (inotify
through FUSE is not something to bet on). Each run builds the new copy in
a staging directory and replaces the mirror only after every config was
copied, so removed VMs disappear and new ones appear automatically, and a
run that finds nothing to copy leaves the mirror as it was. That last
case is real: when `pve-cluster` restarts (a cluster restart or an
upgrade), the path unit can fire while `/etc/pve` is not yet populated.
First deployed on a PVE 9.2 two-node install; not part of the installer
— apply it per site when a non-root account needs config read access.
Substitute `<node>` and `<reader>` (the diagnostic account) below:

```bash
sudo bash <<'SETUP'
cat >/etc/systemd/system/pve-guest-config-mirror.service <<'EOF'
[Unit]
Description=Mirror PVE guest configs to a <reader>-readable directory

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'umask 027; src=/etc/pve/nodes/<node>/qemu-server; dst=/var/local/pve-guest-configs; stage=/var/local/pve-guest-configs.staging; mkdir -p "$$dst" "$$stage" && chown root:<reader> "$$dst" && chmod 750 "$$dst" && [ -d "$$src" ] && rm -f "$$stage"/*.conf && for f in "$$src"/*.conf; do [ -e "$$f" ] || continue; install -m 0640 -o root -g <reader> "$$f" "$$stage/" || exit 1; done && rm -f "$$dst"/*.conf && for f in "$$stage"/*.conf; do [ -e "$$f" ] || continue; mv "$$f" "$$dst/"; done'
EOF

cat >/etc/systemd/system/pve-guest-config-mirror.path <<'EOF'
[Unit]
Description=Watch PVE guest configs for changes

[Path]
PathModified=/etc/pve/nodes/<node>/qemu-server
PathChanged=/etc/pve/nodes/<node>/qemu-server

[Install]
WantedBy=multi-user.target
EOF

cat >/etc/systemd/system/pve-guest-config-mirror.timer <<'EOF'
[Unit]
Description=Hourly safety refresh of the PVE guest config mirror

[Timer]
OnCalendar=hourly
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now pve-guest-config-mirror.path pve-guest-config-mirror.timer
systemctl start pve-guest-config-mirror.service
SETUP
```

Read the mirror as the diagnostic account at
`/var/local/pve-guest-configs/<vmid>.conf`. The mirror is a copy, not a
live view — bounded by the trigger (seconds on a config change, an hour
at worst). A run that finds the source missing keeps the previous copy
and ends failed; the next trigger refills the mirror. Rollback:

```bash
sudo systemctl disable --now pve-guest-config-mirror.path pve-guest-config-mirror.timer
sudo rm -rf /var/local/pve-guest-configs /var/local/pve-guest-configs.staging /etc/systemd/system/pve-guest-config-mirror.*
```

## Editing Documentation

MkDocs and the Material theme are **required** for a complete installation.
The installer installs them automatically; they are used to build the static
`site/` directory consumed by the GUI documentation viewer and to run the live
documentation server.

With MkDocs installed, `mkdocs serve` will auto-rebuild the site when you
edit `.md` files.

## Invoking Scripts and the GUI

All scripts are available via `PATH` through `/usr/local/lib/zfsutilities/bin`
and can be run from any directory:

```bash
sudo move-vm-disk 100 scsi1 200
sudo switch-version --list
sudo new-vm-disk threeamigos 300 0 50G
```

The GTK GUI and standalone documentation viewer are also on `PATH` after
installation:

```bash
sudo zfsutilities-gui
zfsutilities-docs
```

The installer creates links in the installing user's home directory:

- **ZFSutilities GUI** → `/usr/local/lib/zfsutilities/current/bin/zfsutilities-gui`
- **ZFSutilities Documentation** → `/usr/local/lib/zfsutilities/current/bin/zfsutilities-docs`

You can run these links directly, add them to a panel or start menu, or
invoke the underlying Python scripts from a checkout during development:

```bash
sudo python3 '/path/to/zfsutilities-repo/python/zfsutilities_gui.py'
sudo python3 '/path/to/zfsutilities-repo/python/docs_viewer.py'
```

## Next Steps

After installation:

- **Single-node**:
  - Read [Concepts and Terminology](../user-guide/concepts.md) for the snapshot,
    retention, and backup-chain vocabulary used throughout this documentation.
  - Configure the [GTK GUI](../user-guide/gtk-gui.md) for backup and retention management.
  - Browse the [Commands & Modules Reference](../commands-and-modules/index.md) for the
    command-line side of every script.
- **Two-node**:
  - If you have encrypted zvols, read [ZFS Key Handling](zfs-keys.md) for the manual workflow.
  - Run [safe-iscsi-save](../commands-and-modules/two-node.md#safe-iscsi-save-storage-node) to generate the boot config.
  - See [Proxmox Integration](../user-guide/proxmox-integration.md).
- Configure the [GTK GUI](../user-guide/gtk-gui.md) for backup and
  retention management
