# Node Configuration

## Overview

ZFSutilities supports two deployment modes:

- **Single-node** — All ZFS pools are local to this host. No iSCSI, no
  separate storage server. Proxmox VE is optional; if present, zvols can be
  attached to local VMs. Zvols are accessed directly via `/dev/zvol/...`.
- **Two-node** — A dedicated storage host exports zvols via iSCSI to a
  separate compute host running Proxmox VE VMs. The storage host does not
  need Proxmox VE.

Both modes use the same scripts and the same config file format. The
`NODE_MODE` variable controls which code paths are active.

## Config File: `/etc/zfsutilities/node.conf`

A POSIX-shell sourceable file, installed by the interactive installers in
`bin/`. Site admins can edit this file directly.

### Single-node example

```bash
# /etc/zfsutilities/node.conf
NODE_MODE="single-node"
THIS_HOST="myhost"
```

### Two-node example

```bash
# /etc/zfsutilities/node.conf
NODE_MODE="two-node"

STORAGE_HOST="stewie"
COMPUTE_HOST="tweety"

STORAGE_IP="192.168.100.1"

IQN_PREFIX="iqn.2026-02.local.stewie"

# Optional: rescan-storage warns when fewer iSCSI devices than this are
# visible on the compute host. Unset or empty disables the warning.
EXPECTED_ISCSI_DEVICES="31"

declare -A POOL_TARGET=(
    [threeamigos]="threeamigos"
    [NVME1]="nvme1"
)
```

The `IQN_PREFIX` value contains the literal host string because it is part of
the standards-based iSCSI target's persistent name — renaming the host does **not**
rename the target.

When you create a new pool that should export VM disks over iSCSI, add its
`POOL_TARGET` entry with `sudo enroll-iscsi-pool <pool>` (or accept the Create
Pool wizard's enrollment offer) instead of editing this file by hand — it
updates the map on both nodes, creates the target, and rescans the compute
host. See [`enroll-iscsi-pool`](../commands-and-modules/two-node.md#enroll-iscsi-pool-storage-node).
To then register the pool as a Proxmox storage on the compute host, run
`sudo enroll-proxmox-pool <pool>` (also offered automatically right after
iSCSI enrollment). See
[`enroll-proxmox-pool`](../commands-and-modules/commands.md#enroll-proxmox-pool).

## Config File: `/etc/zfsutilities/deploy.conf`

A separate, optional configuration file used by [`deploy-version`](../commands-and-modules/two-node.md#deploy-version-repo-root) to determine which remote hosts receive a deployment.

**Why it exists:** The local node's configuration (e.g. a single-node test system or a developer workstation) may differ from the production deployment targets. Keeping deployment groups in their own file lets you deploy to `stewie` and `tweety` from a laptop that is neither.

**Format:**

```bash
# /etc/zfsutilities/deploy.conf
DEPLOY_GROUP_production="stewie tweety"
DEPLOY_GROUP_staging="staging-host"
```

Each `DEPLOY_GROUP_<name>` variable is a space-separated list of host short names. Pass the group name(s) to `deploy-version` to deploy only to those hosts:

```bash
sudo ./bin/deploy-version 1.2.0 production
```

If no groups are specified, `deploy-version` deploys to all defined groups plus the local host.

**Legacy fallback:** If `/etc/zfsutilities/deploy.conf` does not exist, `deploy-version` falls back to the node configuration (`/etc/zfsutilities/node.conf`, `/etc/zfsutilities/two-node.conf`, or the legacy `/etc/zfsutilities-node.conf` / `/etc/two-node.conf`) and deploys to `STORAGE_HOST` and `COMPUTE_HOST` when `NODE_MODE="two-node"`.

**Installation:** `install-two-node` generates this file from `share/installer/deploy.conf.template`, substituting the hostnames you enter during setup. The installer **never overwrites** an existing file, so manual edits are safe across re-runs.

## Helper Library: `node-lib.sh`

Installed to `/usr/local/lib/node-lib.sh` on all hosts (also reachable via
`find_zfsutility_script node-lib.sh` when running from the repo).

All scripts in `bin/` use this header:

```bash
source ~/bashinit
bashinit
NODE_LIB="${NODE_LIB:-$(find_zfsutility_script node-lib.sh)}"
source "$NODE_LIB"
source "$(find_zfsutility_script rootcheck)"
rootcheck
```

The library:

1. Sources `/etc/zfsutilities/node.conf` (falling back to `/etc/zfsutilities/two-node.conf`, then legacy `/etc/zfsutilities-node.conf` / `/etc/two-node.conf`)
2. In single-node mode: sets `storage_host=compute_host=$this_host` (lowercase
   working copies of the config's `STORAGE_HOST`/`COMPUTE_HOST`/`THIS_HOST`),
   leaves iSCSI variables empty
3. Provides helper functions:

```bash
is_single_node()        # returns 0 if node_mode == "single-node"
is_two_node()           # returns 0 if node_mode == "two-node"
pool_to_target()        # echoes full IQN for a pool (two-node only)
pool_list()             # echoes pool names from pool_target (two-node only)
is_known_pool()         # returns 0 if pool is in pool_target (two-node only)
find_zfsutility_script()# locates a sibling script across repo/deployed layouts
remote_zfsutilities_bin()   # resolves active bin/ directory on a remote host
remote_zfsutility_script()  # full path to a script on a remote host
node_ssh_bash_s()       # a payload on stdin, run on a host like `ssh … bash -s`
```

`node_ssh_bash_s` gives each payload a run tag. An interrupt of the sending
script, or a local ssh client that was killed, stops the payload on the node.
The library's [module reference](../commands-and-modules/modules.md#node-libsh)
describes the mechanism under "Interrupts of shipped payloads".

In single-node mode, `pool_to_target`, `pool_list`, and `is_known_pool`
return errors — scripts use `zpool list -H -o name` for pool validation
instead.

`find_zfsutility_script` is also provided by `bashinit`; `node-lib.sh` keeps
a fallback definition so it can be located before `bashinit` is loaded in
unusual layouts. The absolute deployment directories can be overridden with
`ZFSUTILITIES_BIN_DIR`, `ZFSUTILITIES_CURRENT_BIN_DIR`, and
`ZFSUTILITIES_SYSTEM_LIB_DIR` for testing or non-standard installs.
`remote_zfsutility_script` is used when delegating work to the peer node over
SSH so the remote side resolves its own active deployed version rather than
relying on a hard-coded path.

## Version Consistency

Both nodes in a two-node deployment should run the same ZFSutilities version.
The GTK GUI checks the peer node's version at startup by reading
`/usr/local/lib/zfsutilities/current/VERSION` via SSH as `root`. It logs an
INFO message when the versions match and a WARN message when they differ or
the peer cannot be reached. The check is asynchronous and does not block GUI
startup.

Use [`deploy-version`](../commands-and-modules/two-node.md#deploy-version-repo-root)
and [`switch-version`](../commands-and-modules/two-node.md#switch-version-any-host)
to keep the nodes in sync.

## How Scripts Use Mode

### SSH delegation pattern

Many scripts delegate to the other host as needed.

### iSCSI operations

iSCSI operations (targetcli, backstore, LUN, rescan) are wrapped in
`is_two_node` checks. In single-node mode, zvols are accessed directly
via `/dev/zvol/...` — no iSCSI layer:

```bash
if is_two_node; then
    target=$(pool_to_target "$pool") || exit 1
    targetcli /backstores/block create "$backstore_name" "$zvol_dev"
    targetcli "/iscsi/${target}/tpg1/luns" create "/backstores/block/${backstore_name}"
    safe-iscsi-save
    ssh root@"$compute_host" rescan-storage
fi
```

### Pool validation

```bash
# Two-node: validates against pool_target
if is_two_node; then
    is_known_pool "$pool" || die "Unknown pool: $pool ..."
fi

# Single-node: validates against live zpool list
if is_single_node; then
    zpool list -H -o name | grep -qx "$pool" || die "Pool $pool not found"
fi
```

### iSCSI-only scripts

Scripts that are entirely iSCSI-specific exit immediately in single-node
mode:

```bash
is_single_node && { echo "Not applicable in single-node mode."; exit 0; }
```

This applies to: [rescan-storage](../commands-and-modules/two-node.md#rescan-storage-both), [show-lun-map](../commands-and-modules/two-node.md#show-lun-map-compute-node), [safe-iscsi-save](../commands-and-modules/two-node.md#safe-iscsi-save-storage-node),
[restart-iscsi-services](../commands-and-modules/two-node.md#restart-iscsi-services-storage-node), [iscsi-add-encrypted-luns](../commands-and-modules/two-node.md#iscsi-add-encrypted-luns-storage-node),
[repair-iscsi-luns](../commands-and-modules/two-node.md#repair-iscsi-luns-storage-node).

## Repo-Root Scripts

[zfsdailybackup](../commands-and-modules/commands.md#zfsdailybackup) resolves
its node configuration through `node-lib.sh`, like every other node-aware
script. [zfsdelfs](../commands-and-modules/commands.md#zfsdelfs) and
[rsync-dailybackup](../commands-and-modules/modules.md#rsync-dailybackup)
source the config directly instead when they run from the ZFSutilities project
tree (not from the versioned installation PATH). Running from the repo root is
supported only in a development environment. Both resolve the config with
node-lib's precedence — the current FHS conf first, then the two legacy paths,
honoring the `ZFSUTILITIES_*` environment overrides — and keep the config
file's uppercase names at source time:

```bash
: "${NODE_CONF:=${ZFSUTILITIES_SYSTEM_CONFIG_DIR:-/etc/zfsutilities}/node.conf"
if [[ ! -r "$NODE_CONF" ]]; then
    if [[ -r "${ZFSUTILITIES_LEGACY_NODE_CONF:-/etc/zfsutilities-node.conf}" ]]; then
        NODE_CONF="${ZFSUTILITIES_LEGACY_NODE_CONF:-/etc/zfsutilities-node.conf}"
    elif [[ -r "${ZFSUTILITIES_LEGACY_TWO_NODE_CONF:-/etc/two-node.conf}" ]]; then
        NODE_CONF="${ZFSUTILITIES_LEGACY_TWO_NODE_CONF:-/etc/two-node.conf}"
    else
        # Per-script failure: zfsdelfs aborts the run; rsync-dailybackup
        # logs a WARN and skips its pulls.
        :
    fi
fi
source "$NODE_CONF"
```

Each script then derives the lowercase working copies (`node_mode`,
`storage_host`, `compute_host`) in its own way. `rsync-dailybackup` derives
the host pair in both node modes; an unset name falls back to the local
hostname:

```bash
node_mode="${NODE_MODE:-two-node}"
this_host=$(hostname -s)
storage_host="${STORAGE_HOST:-$this_host}"
compute_host="${COMPUTE_HOST:-$storage_host}"
```

`zfsdelfs` fills the single-node pair itself and then sources `node-lib.sh`,
which validates a two-node configuration:

```bash
: "${NODE_MODE:=two-node}"
if [[ "$NODE_MODE" == "single-node" ]]; then
    STORAGE_HOST="${THIS_HOST:-$(hostname -s)}"
    COMPUTE_HOST="$STORAGE_HOST"
fi
```

### Cross-host conf delivery for `rsync-dailybackup`

`rsync-dailybackup` gets `scp`'d to remote hosts and runs there. The
config must be present on every host that runs the script:

| Host              | How the config arrives                                                                                                               |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| Storage host      | `bin/install-single-node` or `bin/install-two-node`                                                                            |
| Compute host      | `install-two-node` SSHes in and installs the config                                                                                  |
| Other rsync hosts | [zfsdailybackup](../commands-and-modules/commands.md#zfsdailybackup)'s `push_rsync_scripts()` `scp`s the config alongside the script |

## Installers

### `bin/install-single-node`

Interactive installer for single-node mode:

1. Installs MkDocs (for documentation editing)
2. Prompts for hostname (default: `$(hostname -s)`)
3. Generates `/etc/zfsutilities/node.conf`
4. Installs `node-lib.sh` and compatibility symlink locally
5. Deploys VM disk management and clone scripts to the versioned installation
6. Does NOT install iSCSI-only scripts or systemd drop-ins

### `bin/install-two-node`

Interactive installer for two-node mode:

1. Installs MkDocs (for documentation editing)
2. Prompts for storage host, compute host, storage IP, IQN prefix,
   pool-to-target mappings (auto-detects online pools), and the optional
   expected iSCSI device count for `rescan-storage`'s low-count warning
3. Generates `/etc/zfsutilities/node.conf`
4. Installs scripts on both hosts via SSH
5. Activates the deployed version on both hosts; activation (see
   [`switch-version`](../commands-and-modules/two-node.md#switch-version-any-host))
   also installs the systemd drop-ins (`boot-config.conf` and
   `pre-start-backup.conf`) from the deployed version's `share/two-node/`
   on the storage host, and installs the encrypted-LUNs registry
6. Verifies SSH key authorization between hosts
7. If PVE is present on the compute host, patches
   `/usr/share/perl5/PVE/Storage/ISCSIPlugin.pm` to limit automatic iSCSI
   rescans to once per day (eliminates kernel log spam on the storage host)

See [ZFS Key Handling](../installation/zfs-keys.md) for the full key-handling
workflow.

### Mode switching

Either installer detects an existing config and handles mode switching:

- **Single to two-node**: `install-two-node` detects `NODE_MODE=single-node`
  and prompts for the additional two-node settings.
- **Two to single-node**: `install-single-node` detects `NODE_MODE=two-node`,
  warns that iSCSI scripts remain installed but operations will be skipped,
  and rewrites the config.

Both installers assume that ZFS pools are already installed and active on the single node (for single-node mode) and on the storage node (for two-node mode). When switching modes, please move the storage beforehand. 

## systemd Drop-ins

Two-node mode installs two systemd drop-ins for
`rtslib-fb-targetctl.service` under
`/etc/systemd/system/rtslib-fb-targetctl.service.d/`. They are (re-)installed
from the activated version's `share/two-node/` by `switch-version` on every
activation — installing a new release and activating it also refreshes the
drop-ins, so a release carrying drop-in changes takes effect without any
manual step.

Both drop-ins carry `bash -c` scripts inside their `Exec…=` lines. systemd
parses those lines before bash does and expands a single `$` against its own
(empty) environment, so every dollar sign bash must see is written `$$`; a
structural test in `test-switch-version` rejects any shipped `Exec` line that
still reaches systemd with an unescaped `$` (the 2026-10-27 boot incident's
pre-start backup landed at `/.pre-start` before this rule existed).

### `boot-config.conf`

Restores from `saveconfig-boot.json` (encrypted backstores excluded) instead
of the full `saveconfig.json`. Without this, `targetctl restore` would fail
at boot when encrypted zvol device nodes don't exist yet.

If `saveconfig-boot.json` doesn't exist yet, falls back to the default
`saveconfig.json`.

The drop-in's `[Unit]` section orders the service
`After=zfs-import-cache.service zfs-import.target zfs-volume.service` with
`Wants=zfs-import.target`: USB enclosures can finish enumerating after
`zfs-import-cache.service` has completed (observed on the 2026-10-27 boot),
and the restore needs the zvol device nodes to exist. Units that are absent
on a host are ignored by systemd, so the ordering stays harmless where they
are missing.

An `ExecStartPost` hook then runs `iscsi-add-encrypted-luns`, which adds the
encrypted LUNs back when their keys are available at boot (e.g.
`keylocation=file://` on a non-encrypted filesystem, or a separate
key-loading unit). When keys are not loaded the helper skips silently — its
conf entries name device nodes that do not exist yet — so the boot is not
noisy and nothing is re-saved. Keys loaded later, after login, are handled by
[`iscsi-recover-encrypted-luns`](../commands-and-modules/two-node.md#iscsi-recover-encrypted-luns-storage-node).

A second `ExecStartPost` runs
[`export-iscsi-state --check`](../commands-and-modules/two-node.md#export-iscsi-state-storage-node)
after the encrypted-LUN helper: the live LUN topology is compared against
the pool-resident state map and the verdict lands in the boot journal.
This is what the 2026-10-27 boot lacked: a restore that brought back 3 of
33 LUN mappings looked healthy because nothing compared live state to the
map. Three verdicts:

- `post-restore verification OK — live LUNs match the pool map` (check
  exit 0).
- `post-restore verification PENDING — encrypted LUN(s) await key load
  (see DRIFT lines); do NOT save config until reconciled` (check exit 3):
  every missing LUN traces to a dataset whose `keystatus` is
  `unavailable` — the expected shape of a keys-absent boot until
  `load-keys` + `iscsi-recover-encrypted-luns` complete. The verdict is
  deliberately distinct from FAILED: an every-boot *expected* FAILED
  trained operators to ignore the verifier exactly when unexpected drift
  arrives. The do-not-save guidance stays, and `safe-iscsi-save`'s gate
  would refuse such a save anyway.
- `post-restore verification FAILED — live LUNs differ from the pool map;
  do NOT save config until reconciled` (any other check exit): unexpected
  drift, with the check's DRIFT detail lines beneath it. Drift that only
  looks keys-pending — keys already loaded, an unencrypted dataset, an
  unreadable dataset, or any moved/extra/renamed object — lands here
  (fail closed).

An older drop-in that predates the PENDING branch maps exit 3 to this
FAILED line during a version skew — the conservative behavior, never a
false OK. The wrapper captures the check's output, is bounded by
`timeout(1)`, and always exits 0, so a wedged `targetcli` can neither hang
nor fail the unit.

### `pre-start-backup.conf`

Backs up `saveconfig.json` to `saveconfig.json.pre-start` (beside it, in
`/etc/rtslib-fb-target/`) before each restore. If something later saves a
degraded config, the last-known-good copy is always available.

Installations that ran an earlier revision of this drop-in may carry a stray
root-level `/.pre-start` file — the wrong-path backup that revision wrote —
which can be deleted.

The older `wait-for-zfs-keys.conf` drop-in and the `zfs-keys-unlock.service`
unit have been removed. Encrypted LUNs are re-added after the key store is
unlocked — automatically at boot when keys are available, otherwise with
`iscsi-recover-encrypted-luns`; see
[ZFS Key Handling](../installation/zfs-keys.md).

## Script-by-Script Mode Behavior

| Script                                                                              | Single-node                        | Two-node                                       |
| ----------------------------------------------------------------------------------- | ---------------------------------- | ---------------------------------------------- |
| [new-vm-disk](../commands-and-modules/two-node.md#new-vm-disk-both)                 | Creates zvol only                  | Creates zvol + iSCSI backstore/LUN + rescan    |
| [remove-vm-disk](../commands-and-modules/two-node.md#remove-vm-disk-both)           | Destroys zvol only                 | Removes LUN/backstore + destroys zvol + rescan |
| [resize-vm-disk](../commands-and-modules/two-node.md#resize-vm-disk-both)           | Grows zvol only                    | Grows zvol + rescan                            |
| [list-vm-disks](../commands-and-modules/two-node.md#list-vm-disks-both)             | Lists zvols from all pools         | Lists iSCSI LUN mappings                       |
| [clone-vm](../commands-and-modules/two-node.md#clone-vm-both)                       | Local `zfs send/receive`           | SSH delegation + iSCSI LUN setup               |
| [zfsclone-vm](../commands-and-modules/two-node.md#zfsclone-vm-both)                 | Local ZFS snapshot + clone         | SSH delegation + iSCSI LUN setup               |
| [sever-vm-clone](../commands-and-modules/two-node.md#sever-vm-clone-both)           | Local full-copy severance         | Storage-host calls delegate to compute host; cutover runs on storage host over SSH, re-exporting the iSCSI LUN at the same LUN id + rescan |
| [rescan-storage](../commands-and-modules/two-node.md#rescan-storage-both)           | N/A (exits)                        | Rescans iSCSI sessions                         |
| [enroll-iscsi-pool](../commands-and-modules/two-node.md#enroll-iscsi-pool-storage-node) | N/A (exits)                   | POOL_TARGET on both nodes + target + rescan    |
| [enroll-proxmox-pool](../commands-and-modules/commands.md#enroll-proxmox-pool) | Adds local `zfspool` storage     | Adds `iscsi` storage on compute host via SSH    |
| [show-lun-map](../commands-and-modules/two-node.md#show-lun-map-compute-node)       | N/A (exits)                        | Shows LUN-to-device mapping                    |
| [safe-iscsi-save](../commands-and-modules/two-node.md#safe-iscsi-save-storage-node) | N/A (exits)                        | Saves targetcli config with safety check       |
| [zfsdailybackup](../commands-and-modules/commands.md#zfsdailybackup)                | Skips compute-host pull            | Full cross-host backup                         |
| [zfsdelfs](../commands-and-modules/commands.md#zfsdelfs)                            | Skips iSCSI teardown/rebuild       | Full iSCSI lifecycle management                |
| `rsync-dailybackup`                                                                 | Local rsync or SSH to storage host | Same                                           |

## Variable Reference

The names below are the ones used in the config file. After `node-lib.sh` (or
the repo-root pattern above) processes the config, scripts read the lowercase
working copies (`node_mode`, `this_host`, `storage_host`, `compute_host`,
`storage_ip`, `iqn_prefix`, `pool_target`, `expected_iscsi_devices`).

### Single-node variables

| Variable       | Source  | Description                        |
| -------------- | ------- | ---------------------------------- |
| `NODE_MODE`    | Config  | Always `"single-node"`             |
| `THIS_HOST`    | Config  | Short hostname (`hostname -s`)     |
| `STORAGE_HOST` | Derived | Set to `$THIS_HOST` by lib/scripts (lowercase `storage_host`) |
| `COMPUTE_HOST` | Derived | Set to `$THIS_HOST` by lib/scripts (lowercase `compute_host`) |

### Two-node variables

| Variable       | Source | Description                                       |
| -------------- | ------ | ------------------------------------------------- |
| `NODE_MODE`    | Config | Always `"two-node"`                               |
| `STORAGE_HOST` | Config | Storage host short name                           |
| `COMPUTE_HOST` | Config | Compute host short name                           |
| `STORAGE_IP`   | Config | iSCSI portal IP                                   |
| `IQN_PREFIX`   | Config | iSCSI IQN prefix                                  |
| `POOL_TARGET`  | Config | Associative array: pool name -> target short name |
| `EXPECTED_ISCSI_DEVICES` | Config (optional) | Minimum iSCSI device (LUN) count; `rescan-storage` warns below it. Unset or empty disables the warning |

## Notable Design Decisions

- **Variable names describe roles, not hostnames.** `STORAGE_HOST` and
  `COMPUTE_HOST` remain correct after a host rename — only the config
  file values change.
- **[zfsdailybackup](../commands-and-modules/commands.md#zfsdailybackup) override flags** (`pull_tweety`, `pull_stewie`) retain
  their literal-hostname names because they are part of the user-facing
  override interface (`./zfsdailybackup "pull_tweety='N'"`). This script is intended to be lightly modified to meet your specific needs.
- **iSCSI target discovery at runtime.** The VM clone scripts in `bin/`
  query `targetcli` to find the current target for a given LUN rather than
  building the IQN from config. This survives any IQN rename.
