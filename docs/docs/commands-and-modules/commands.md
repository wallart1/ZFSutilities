# Commands

Scripts intended to be customized by the user and run directly from the shell (as root).

!!! note "Scripts are on PATH after deployment"
    After running [`deploy-version`](two-node.md#deploy-version-repo-root) and `switch-version`,
    scripts are available on `PATH` via `/usr/local/lib/zfsutilities/bin`.
    Run them by name (e.g., `sudo zfsdailybackup`). Use `./scriptname`
    only when running directly from a repository.

Cross-references: globals mentioned per entry are documented in full on the
[Global Variables](../developer-guide/global-variables.md) page; shared
arrays and on-disk tables are on [Data Structures](../developer-guide/data-structures.md).

## Jump to

- [`backup-settings`](#backup-settings)
- [`check-prerequisites`](#check-prerequisites)
- [`cleanup-zfsutilities-legacy`](#cleanup-zfsutilities-legacy)
- [`deploy-version`](#deploy-version)
- [`enroll-proxmox-pool`](#enroll-proxmox-pool)
- [`ensure-restored-vm-iscsi`](#ensure-restored-vm-iscsi)
- [`git-release`](#git-release)
- [`install-single-node`](#install-single-node)
- [`install-two-node`](#install-two-node)
- [`archive-vm`](#archive-vm)
- [`remove-vm`](#remove-vm)
- [`rename-vm-disk`](#rename-vm-disk)
- [`run-tests`](#run-tests)
- [`startdocserver`](#startdocserver)
- [`switch-version`](#switch-version)
- [`uninstall-version`](#uninstall-version)
- [`uninstall-some-versions`](#uninstall-some-versions)
- [`uninstall-zfsutilities`](#uninstall-zfsutilities)
- [`unarchive-vm`](#unarchive-vm)
- [`unroot`](#unroot)
- [`upgrade-zfsutilities`](#upgrade-zfsutilities)
- [`watchall`](#watchall)
- [`watchit`](#watchit)
- [`zfsaddisk`](#zfsaddisk)
- [`zfsallthepools`](#zfsallthepools)
- [`zfsauditholds`](#zfsauditholds)
- [`zfscleanup`](#zfscleanup)
- [`zfsdailybackup`](#zfsdailybackup)
- [`zfsdelallsnaps`](#zfsdelallsnaps)
- [`zfsdelfs`](#zfsdelfs)
- [`zfsdelholds`](#zfsdelholds)
- [`zfsgetashift`](#zfsgetashift)
- [`zfsgetsendsize`](#zfsgetsendsize)
- [`zfsgetsnapage`](#zfsgetsnapage)
- [`zfsholds`](#zfsholds)
- [`zfslistkeys`](#zfslistkeys)
- [`zfslockctl`](#zfslockctl)
- [`zfsmassdelsnaps`](#zfsmassdelsnaps)
- [`zfs-migrate-send`](#zfs-migrate-send)
- [`zfsmount`](#zfsmount)
- [`zfsmountsnapshot`](#zfsmountsnapshot)
- [`zfsoffsiteretain`](#zfsoffsiteretain)
- [`zfsreadthru`](#zfsreadthru)
- [`zfsrecurse`](#zfsrecurse)
- [`zfsreplayprops`](#zfsreplayprops)
- [`zfsrestore`](#zfsrestore)
- [`zfsrestoresendstream`](#zfsrestoresendstream)
- [`zfsresume`](#zfsresume)
- [`zfsscruball`](#zfsscruball)
- [`zfssend`](#zfssend)
- [`zfssendoffsite`](#zfssendoffsite)
- [`zfssendrepo`](#zfssendrepo)
- [`zfssetarcsize`](#zfssetarcsize)
- [`zfsshowbigstuff`](#zfsshowbigstuff)
- [`zfsshowholds`](#zfsshowholds)
- [`zfsshowtuneables`](#zfsshowtuneables)
- [`zfsshowzpooldevices`](#zfsshowzpooldevices)
- [`zfsstatus`](#zfsstatus)
- [`zfsunmount`](#zfsunmount)
- [`zfswatcharc`](#zfswatcharc)
- [`zfswipe`](#zfswipe)

---

### `backup-settings`

Copy every ZFSutilities settings file into dated, pool-resident backups.

```bash
sudo backup-settings [--list] [--restore <timestamp>]
```

**Arguments:**

| Argument              | Description                                                            |
| --------------------- | ---------------------------------------------------------------------- |
| *(none)*              | Back up the settings set to every online pool and prune old entries   |
| `--list`              | Print available backups as `timestamp\|pool\|file-count`, newest first |
| `--restore <timestamp>` | Restore that backup from the first pool holding it                  |

**Globals:** none. The retention comes from the config's
`settings_backup.retention_days` key (default 35); the environment variable
`SETTINGS_BACKUP_RETENTION_DAYS` overrides it for tests and hosts without
a config.

The settings live on the OS disk: `config.json` and the profiles under
`/var/lib/zfsutilities`, plus `node.conf`, `deploy.conf`,
`iscsi-encrypted-luns.conf`, and `smtp-credentials.json` under
`/etc/zfsutilities`. An OS-disk loss takes them all while the pools survive.
This script copies the whole set, once per run, into
`<pool>/zfsutilities/settings-backups/<timestamp>/` on every online pool —
the same dataset family the iSCSI state map uses, created on first use.
Each backup carries a `manifest.json` recording the host, the node mode, the
retention, and every file with its mode and size. Every file is copied for
its content and then given its original mode, so the 0600 of
`smtp-credentials.json` stays root-only. Timestamps travel when the pool
accepts them. Ownership, access-control lists, and extended attributes do
not travel: a pool dataset with ACLs disabled refuses an ACL, and a restore
does not recreate one. A short `flock` serializes backup and restore runs
against each other.

Every pool-resident access — the backup, `--list`, and `--restore` alike —
opens `<pool>/zfsutilities` the same three ways before a file is read or
written:

- **Lock.** The script takes the dataset's write lock without waiting. A
  conflict skips the pool for this run, and the `WARN` names the holder.
- **Mount.** A dataset that is mounted stays as it is. One that is not
  mounted is mounted for the run only and unmounted at the end. A
  mountpoint directory the mount had to create is removed again; one that
  was already there stays.
- **Path.** The mountpoint path must lead to the mounted dataset itself
  (`findmnt`, from util-linux). A leftover directory or a shadowed mount is
  refused with a `WARN`.

`--list` and `--restore` never create the dataset. Because they mount an
unmounted dataset for the moment, a backup written to a pool that was later
unmounted still appears in the Restore dialog and restores normally.

Two-node hosts write to the configured pools (`POOL_TARGET`), exactly where
`export-iscsi-state` writes the state map. Single-node hosts write to every
online pool, because no `POOL_TARGET` exists there. An offline pool is
skipped with a debug note: a rotation pool spends most of its time offline,
and the remaining pools still receive the copy. The note stays out of the
cron log unless `ZFSUTILITIES_MSG_LEVEL=DEBUG` is set; the session log
keeps it.

Every run prunes backup entries older than the retention. A daily line in
`/etc/cron.d/zfsutilities` runs the backup once a night (default 00:17, off
the top of the hour so profile schedules never collide); the GUI's
Settings menu offers the same backup and the restore on demand.

`--restore` first stages the *current* live settings into
`/var/lib/zfsutilities/settings-pre-restore/<run-timestamp>/`, then copies
the chosen backup's files back to their live locations. Restored profiles
merge into the profiles directory: same-name files are replaced, newer
additions stay. The pre-restore copies are kept for the same retention.
The iSCSI state map is deliberately **not** part of the set: it carries its
own freshness machinery, and restoring an old LUN map over a newer one
would destroy the recovery authority that `export-iscsi-state` guards.

**Called modules:**

| Module / Script | Purpose in this command |
| --- | --- |
| [node-lib.sh](modules.md#node-libsh) | Resolves the node configuration; `is_single_node` and `pool_list` select the target pools |
| [iscsi-lib.sh](modules.md#iscsi-libsh) | `state_dataset_mount` and `state_dataset_finish`: open each `<pool>/zfsutilities` dataset and close it again |
| [zfslockmanager](modules.md#zfslockmanager) | The write lock on every `<pool>/zfsutilities` dataset the script opens |

**Data structures consumed / produced:** reads the settings files listed
above; writes the
[settings backups](../developer-guide/data-structures.md#settings-backups)
layout on every online pool and the pre-restore staging directory.

**Return codes:**

| Code | Meaning                                                       |
| ---- | ------------------------------------------------------------- |
| `0`  | Backup written to at least one pool, or restore completed     |
| `1`  | Nothing to back up, no pool took the backup, unknown restore timestamp, another run holds the `flock`, or the lock manager is unavailable |

---

### `check-prerequisites`

Validate that the host environment meets ZFSutilities requirements.

```bash
sudo check-prerequisites [--single-node|--two-node] [--list-failures | --list-prerequisites]
```

The `--list-prerequisites` mode needs no `sudo`.

**Arguments:**

| Argument          | Description                                                  |
| ----------------- | ------------------------------------------------------------ |
| `--single-node`   | Check only prerequisites needed for single-node operation    |
| `--two-node`      | Check prerequisites for two-node (storage+compute) operation |
| `--list-failures` | Print machine-readable failures and exit                     |
| `--list-prerequisites` | Print every prerequisite the installers look for, one `category\|kind\|name\|package` line each, and exit without probing the host; needs no root. Combine with `--two-node` to include the two-node prerequisites. Cannot be combined with `--list-failures` |

**Globals:** none.

Checks the following categories: core ZFS utilities (`bash`, `zfs`, `zpool`,
`pv`, `python3` for transfer pacing via `lib/pace_stream.py`, `rsync`,
`smartctl`), optional Proxmox VE, GTK GUI packages, two-node
tools (`ssh`, `scp`, `targetcli`, `rtslib-fb-targetctl`, `iscsiadm`), and
documentation tools. In `--two-node` mode the check also runs the read-only
post-restore iSCSI detection (`lib/iscsi-lib.sh`, sourced without the
session machinery): `saveconfig.json`/manifest mtimes are compared against
the newest VM zvol's creation and manifest entries against existing zvols,
with findings reported as informational warnings — the gate stays read-only,
and findings never fail it. `pip3` is required;
`mkdocs` and `mkdocs-material` are pip-installed by the installer's doc-server
step, so their absence is reported as a warning, not a failure. The GUI
section also requires the chart renderer. A `python3 -c "import
matplotlib"` probe must succeed: absence fails the check (exit 1, with a
`gui` row in `--list-failures`) naming the system package
`python3-matplotlib`, so the installers' remediation offer installs it.
The GUI still runs without it — the Performance page falls back to its
built-in Cairo renderer — but the system package installs everywhere apt
does, so it is the required form (a pip `--user` install is invisible to
the root-run GUI). The GUI section also checks the cairo binding itself: a
`python3 -c "import cairo"` probe (the memory and alignment pages import
cairo at module level, so the GUI cannot start without it) plus the
`python3-gi-cairo` package, whose GI bridge marshals `cairo.Context` in
draw callbacks — a bare PyCairo install imports cleanly but leaves every
fallback-chart draw failing. MkDocs 2.x is
incompatible with this project; the prerequisite checker fails when `mkdocs`
>= 2 is installed. When the ZFS tools are missing and apt has no installation
candidate for `zfsutils-linux` (probed at runtime), the core section appends a
note that Debian carries the package in the `contrib` archive. A functional
probe (`modinfo zfs`) also verifies the ZFS kernel module is built — on Debian
`zfs-dkms` builds it only when the matching kernel headers are installed, so a
missing module is remediated with the `linux-headers-<architecture>` meta
package, which tracks every new kernel.

`--list-prerequisites` answers a different question: not "what is missing
here" but "what do the installers look for". The listing probes no
root-only state and needs no root; it is the same on every host except the
kernel-headers package, which carries the host's dpkg architecture.
`.github/workflows/dependency-graph.yml` feeds it to GitHub's dependency
graph through `share/dev/dependency-graph-snapshot.py`;
the developer guide's [Dependency Graph](../developer-guide/dependency-graph.md)
page describes the route.

**Called modules:** `lib/iscsi-lib.sh` — only its read-only restore-time
detectors, and only in `--two-node` mode (sourced with
`ISCSI_LIB_NO_BOOTSTRAP=1`; every detector skips quietly when its inputs
are absent).

**Data structures consumed / produced:** reads
`/etc/rtslib-fb-target/saveconfig.json` mtimes and the
[expected-backstores manifest](../developer-guide/data-structures.md#iscsi-expected-backstores-manifest)
(`--two-node` detection only); writes nothing.

**Return codes:**

| Code | Meaning                                        |
| ---- | ---------------------------------------------- |
| `0`  | All required prerequisites are present         |
| `1`  | One or more required prerequisites are missing |

---

### `cleanup-zfsutilities-legacy`

Remove backward-compatibility symlinks left by the FHS-aligned migration, and
optionally uninstall old deployed versions that do not understand the new path
layout.

```bash
sudo cleanup-zfsutilities-legacy [OPTIONS]
```

**Arguments:**

| Argument                 | Description                                            |
| ------------------------ | ------------------------------------------------------ |
| `--symlinks-only`        | Remove only legacy symlinks (default)                  |
| `--remove-versions V...` | Uninstall the specified deployed versions              |
| `--remove-older-than V`  | Uninstall all deployed versions older than *V*         |
| `--all-orphaned`         | Uninstall every deployed version except the active one |
| `--yes`, `-y`            | Skip interactive confirmations                         |
| `--dry-run`              | Print actions without executing them                   |
| `--help`, `-h`           | Show help and exit                                     |

**Globals:**

| Variable                        | Role                                                              | Reference                                                               |
| ------------------------------- | ----------------------------------------------------------------- | ----------------------------------------------------------------------- |
| `ZFSUTILITIES_VERSION_BASE`     | Base directory for deployed versions                              | [Infrastructure](../developer-guide/global-variables.md#infrastructure) |
| `ZFSUTILITIES_*` path overrides | Override default FHS-aligned paths in tests/non-standard installs | [Path layout](../index.md#path-layout-and-migration)                    |

The currently active version is never removed. Legacy paths are removed only if
they are symlinks; regular files or directories are left in place with a
warning.

**Called modules:**

| Module                   | Purpose                                         |
| ------------------------| ----------------------------------------------- |
| [paths.sh](modules.md#pathssh)| FHS-aligned path variables and migration helper |
| [bashinit](modules.md#bashinit) / [rootcheck](modules.md#rootcheck)| Standard initialization and root check          |

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                   |
| ---- | ------------------------- |
| `0`  | Success (or cancellation) |
| `1`  | A fatal error occurred    |

---

### `deploy-version`

Deploys the current repository state as a new versioned installation under
`/usr/local/lib/zfsutilities/versions/<version>/`. Does not activate the
version; use [`switch-version`](#switch-version) for that.

```bash
sudo ./bin/deploy-version [version] [group ...]
```

**Arguments:**

| Argument  | Default                   | Description                                                 |
| --------- | ------------------------- | ----------------------------------------------------------- |
| `version` | contents of `./VERSION`   | Version string to deploy                                    |
| `group`   | all groups in deploy.conf | Deployment group names from `/etc/zfsutilities/deploy.conf` (legacy `/etc/zfsutilities-deploy.conf` honored) |

**Globals:**

| Variable                                    | Role                                                   | Reference                                                                       |
| ------------------------------------------- | ------------------------------------------------------ | ------------------------------------------------------------------------------- |
| `NODE_MODE`, `STORAGE_HOST`, `COMPUTE_HOST` | Remote-host fallback when no deploy.conf exists (modern `node.conf` first, then the legacy flat files — resolved like `node-lib.sh`) | [Node Configuration](../developer-guide/global-variables.md#node-configuration) |

**Called modules:**

| Script| Purpose                                                      |
| -----------------| ------------------------------------------------------------ |
| [node-lib.sh](modules.md#node-libsh)| Two-node host/target resolution (for legacy remote fallback) |

**Data structures consumed / produced:**

| Structure                                         | Role                         | Reference                                                                                            |
| ------------------------------------------------- | ---------------------------- | ---------------------------------------------------------------------------------------------------- |
| `/etc/zfsutilities/deploy.conf` (legacy `/etc/zfsutilities-deploy.conf`) | Deployment group definitions | [Deploy config](../developer-guide/two-node-config.md#config-file-etczfsutilitiesdeployconf) |
| Node config                                       | Remote host list (modern `node.conf`, then legacy flat files) | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |
| `/usr/local/lib/zfsutilities/versions/<version>/` | Deployed version directory   | —                                                                                                    |

**Internal flow:**

1. Parse arguments; read `./VERSION` if no version is supplied.
2. Load deployment groups from `/etc/zfsutilities/deploy.conf` (legacy `/etc/zfsutilities-deploy.conf` honored as a fallback), or fall back to the node config for remote hosts.
3. Build the version directory and copy `bin/`, `lib/`, `python/`, `docs/`,
   and `share/` from the repository.
4. Rebuild the static docs.
5. Verify that critical scripts are present in the deployed `bin/` directory.
6. `rsync` the version directory to each remote host in the selected groups.

**Return codes:**

| Code | Meaning                                                             |
| ---- | ------------------------------------------------------------------- |
| `0`  | Deployment completed                                                |
| `1`  | Fatal error (wrong directory, missing version, unknown group, etc.) |

---

### `enroll-proxmox-pool`

Registers a ZFS pool as a Proxmox VE storage (Datacenter → Storage) so VM
disks on it can be managed from the Proxmox GUI. Mode-aware:

- **Single-node:** adds a `zfspool` storage on this host via `pvesm`, backed
  by the pool's `<pool>/proxmox` VM-disk dataset (created when missing), with
  content `images,rootdir` and sparse volumes. Default storage ID: the pool
  name.
- **Two-node (run on the storage host):** adds an `iscsi` storage on the
  compute host over SSH, using the pool's iSCSI target — portal from
  `STORAGE_IP`, IQN from `IQN_PREFIX` plus the `POOL_TARGET` short name — with
  content `images`. Default storage ID: `iscsi-<short name>`. The pool's
  `<pool>/proxmox` VM-disk dataset is created when missing (same contract as
  single-node). The pool must
  already be enrolled via
  [`enroll-iscsi-pool`](two-node.md#enroll-iscsi-pool-storage-node), because
  registering an iSCSI storage probes its target.

Idempotent — a storage ID that already exists in `pvesm status` is left
unchanged. The GUI offers this automatically after Create Pool (both modes)
and after Migrate Pool cutover; the Disks page's **Enroll in Proxmox…**
button invokes it any time.

```bash
sudo enroll-proxmox-pool [--dry-run] <pool> [storage-id]
```

**Prerequisites:** Proxmox VE — `pvesm` on this host (single-node) or on the
compute host (two-node). Non-Proxmox hypervisors are not supported.

**Arguments:**

| Argument       | Description                                                                                                                        |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `<pool>`       | Pool name to register                                                                                                              |
| `[storage-id]` | Proxmox storage ID; derived when omitted (the pool name in single-node mode, `iscsi-<short name>` in two-node mode)                |

**Options:** `--dry-run` — print each planned action without changing
anything.

**Called modules:**

| Module / Script                                       | Purpose                          |
| ----------------------------------------------------- | -------------------------------- |
| [node-lib.sh](modules.md#node-libsh)                  | Mode/hosts/target resolution     |
| [rootcheck](modules.md#rootcheck)                     | Verify root privileges           |

**Data structures consumed / produced:** reads `node.conf` (`NODE_MODE`,
`STORAGE_HOST`, `COMPUTE_HOST`, `STORAGE_IP`, `IQN_PREFIX`, `POOL_TARGET`)
read-only; produces a `/etc/pve/storage.cfg` entry via `pvesm` (on the compute
host in two-node mode) and the `<pool>/proxmox` dataset (both modes; created
when missing).

**Return codes:**

| Code | Meaning                                                                                                 |
| ---- | ------------------------------------------------------------------------------------------------------- |
| `0`  | Success, or the storage is already registered                                                           |
| `1`  | Usage error, missing Proxmox VE, wrong host, unknown pool, pool not enrolled in iSCSI, or `pvesm` failed |

---

### `ensure-restored-vm-iscsi`

Ensures restored Proxmox VM disk zvols are exported as iSCSI LUNs with the
same LUN indexes they had before the restore. Two-node only; in single-node
mode the script is a no-op.

```bash
sudo ensure-restored-vm-iscsi <zvol>...
```

**Prerequisites:** The storage host must have `targetcli` and the
`rtslib-fb-targetctl` systemd service installed (Debian/Ubuntu package
`targetcli-fb`). This script does **not** require Proxmox VE on the host where it
is invoked; it reads Proxmox VM configs remotely from the compute host and
delegates storage-side work via SSH.

**Arguments:**

| Argument    | Description                                                                                                                  |
| ----------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `<zvol>...` | One or more ZFS zvol paths backing Proxmox VM disks. Only paths whose basename matches `vm-<vmid>-disk-<num>` are processed. |

**Globals / environment:**

| Variable               | Role                                          | Reference |
| ---------------------- | --------------------------------------------- | --------- |
| `PVE_CONF_DIR`         | Directory containing Proxmox VM configs       | —         |
| `ISCSI_MANIFEST`       | Backstore manifest path on the storage host   | —         |
| `ISCSI_ENCRYPTED_CONF` | Encrypted-LUN config path on the storage host | —         |

For each supplied zvol, the script reads the matching Proxmox VM config on the
compute host, extracts the existing LUN number from the disk's by-path entry,
and ensures the backstore and LUN mapping exist on the storage host. EFI disks
are matched to the `efidisk0:` config entry by their 4 MiB size, independent of
the zvol disk number.

**Called modules:**

| Module / Script                   | Purpose                               |
| ---------------------------------| ------------------------------------- |
| [node-lib.sh](modules.md#node-libsh)| Two-node host/target resolution       |
| [rootcheck](modules.md#rootcheck)| Verify root privileges                |
| [safe-iscsi-save](two-node.md#safe-iscsi-save-storage-node)| Persist iSCSI target configuration    |
| [rescan-storage](two-node.md#rescan-storage-both)| Rescan iSCSI LUNs on the compute host |

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                                          |
| ---- | ------------------------------------------------ |
| `0`  | Success, or no VM disk zvols required processing |
| `1`  | Usage error (no zvol arguments supplied)         |

---

### `git-release`

Bumps `VERSION`, commits all staged changes, and creates a git tag. Must be
run from a git repository.

```bash
./bin/git-release <version> <commit-message>
```

**Arguments:**

| Argument         | Description                                            |
| ---------------- | ------------------------------------------------------ |
| `version`        | New version string (e.g. `1.2.0`)                      |
| `commit-message` | Message used for both the commit and the annotated tag |

**Globals:** none.

The script writes the new version to the `VERSION` file, runs `git add -A`,
`git commit`, and `git tag -a v<version>`. Pushing the result is left to the
caller.

**Called modules:** none.

**Data structures consumed / produced:**

| Structure      | Role                                 |
| -------------- | ------------------------------------ |
| `VERSION`      | Updated with the new release version |
| Git repository | Commit and annotated tag are created |

**Return codes:**

| Code | Meaning                                      |
| ---- | -------------------------------------------- |
| `0`  | Version bumped, committed, and tagged        |
| `1`  | Not a git repository or git operation failed |

---

### `install-single-node`

Interactive installer for single-node ZFS Utilities operation. Run as root from
a repository checkout.

```bash
sudo ./bin/install-single-node
```

**Arguments:** none (fully interactive).

**Globals:** none.

The installer:

1. Checks prerequisites interactively (`check-prerequisites --single-node`).
2. Ensures MkDocs and the documentation server are installed.
3. Generates `/etc/zfsutilities/node.conf` for `NODE_MODE=single-node`.
4. Runs `deploy-version` and `switch-version` to install and activate the
   versioned deployment.
5. Initializes the JSON config retention section with only the `default`
   policy on a fresh install.

Can also re-run on an existing two-node host to switch it to single-node mode.

**Environment:**

| Variable                          | Meaning                                                        |
| --------------------------------- | -------------------------------------------------------------- |
| `INSTALL_SINGLE_NODE_TEST_NO_ROOT`| Test hook: skip the root check when set (execution harness)     |

**Called modules:**

| Module                 | Purpose                                                   |
| ----------------------| --------------------------------------------------------- |
| [installer-lib.sh](modules.md#installer-libsh)| Shared installer helpers (prereq checks, retention setup) |

**Data structures consumed / produced:**

| Structure                           | Role                            |
| ----------------------------------- | ------------------------------- |
| `/etc/zfsutilities/node.conf`       | Single-node node configuration  |
| `/var/lib/zfsutilities/config.json` | Retention policy initialization |

**Return codes:**

| Code     | Meaning                                  |
| -------- | ---------------------------------------- |
| `0`      | Installation completed                   |
| non-zero | Prerequisite failure or deployment error |

---

### `install-two-node`

Interactive installer for two-node ZFS Utilities operation (storage host +
compute host). Run as root on the storage host from a repository checkout.

```bash
sudo ./bin/install-two-node
```

**Arguments:** none (fully interactive).

**Globals:** none.

The installer:

1. Checks prerequisites interactively (`check-prerequisites --two-node`).
2. Ensures MkDocs and the documentation server are installed.
3. Prompts for storage host, compute host, storage-network IP, IQN prefix, and
   pool-to-target mappings.
4. Generates `/etc/zfsutilities/node.conf` and `/etc/zfsutilities/deploy.conf`.
5. Verifies bidirectional root SSH between the nodes.
6. Ensures the iSCSI target/initiator packages are present.
7. Deploys and activates the versioned installation on both nodes.
8. Installs systemd drop-ins and the encrypted-LUNs config.
9. Patches the Proxmox iSCSI rescan rate limit on the compute host.

Can also re-run on an existing single-node host to switch it to two-node mode.

**Environment:**

| Variable                        | Meaning                                                          |
| ------------------------------- | ---------------------------------------------------------------- |
| `INSTALL_TWO_NODE_TEST_NO_ROOT` | Test hook: skip the root check when set (execution harness)       |
| `ZFSUTILITIES_ETC_PREFIX`       | Fixture root for the systemd drop-in/artifact paths (tests)       |

**Called modules:**

| Module                    | Purpose                                      |
| -------------------------| -------------------------------------------- |
| [installer-lib.sh](modules.md#installer-libsh)| Shared installer helpers                     |
| [setup-iscsi-targets](two-node.md#setup-iscsi-targets-storage-node)| Creates initial iSCSI targets (when present) |

**Data structures consumed / produced:**

| Structure                                            | Role                         |
| ---------------------------------------------------- | ---------------------------- |
| `/etc/zfsutilities/node.conf`                        | Two-node node configuration  |
| `/etc/zfsutilities/deploy.conf`                      | Deployment group definitions |
| `/etc/zfsutilities/iscsi-encrypted-luns.conf`        | Encrypted-LUN mappings       |
| `/etc/systemd/system/rtslib-fb-targetctl.service.d/` | systemd drop-ins             |

**Return codes:**

| Code     | Meaning                                                |
| -------- | ------------------------------------------------------ |
| `0`      | Installation completed                                 |
| non-zero | Prerequisite failure, SSH failure, or deployment error |

---

### `run-tests`

Discovers and executes the bash test suites in `tests/` and the Python test
suites in `tests/python/`.  The unified harness is `tests/run-tests`.

```bash
tests/run-tests [-q|--quiet] [--failures-only] [suite-name ...]
```

**Arguments:**

| Argument          | Description                                                             |
| ----------------- | ----------------------------------------------------------------------- |
| `-q` / `--quiet`  | Suppress PASS/SKIP lines; show summaries only                           |
| `--failures-only` | Show only failing output and the overall summary                        |
| `suite-name`      | One or more suites to run (e.g. `test-zfsretain`, `test_backup_config`) |

**Globals / environment:**

No globals are set by the caller.  The runner internally exports these flags
for bash suites when the corresponding option is used:

| Variable                             | Meaning                         |
| ------------------------------------ | ------------------------------- |
| `ZFSUTILITIES_TESTS_QUIET=1`         | Equivalent to `-q`              |
| `ZFSUTILITIES_TESTS_FAILURES_ONLY=1` | Equivalent to `--failures-only` |

**Called modules:**

| Module                   | Purpose                              |
| ------------------------| ------------------------------------ |
| [run-tests](commands.md#run-tests)| Unified bash + Python test harness   |
| [runner.py](../developer-guide/testing.md)| Deprecated shim forwarding to pytest |

**Data structures consumed / produced:**

| Structure                | Role                                                              |
| ------------------------ | ----------------------------------------------------------------- |
| `tests/test-*`           | Bash test suite files discovered and executed                     |
| `tests/python/test_*.py` | Python test suite files discovered and executed                   |
| per-suite stdout         | Captured in a temporary file and parsed for the aggregate summary |
| overall summary          | Printed to stdout                                                 |

**Internal flow:**

1. Invoke `tests/run-tests` with the supplied arguments.
2. Partition arguments into bash suite names, Python suite names, and
   output-reduction flags.
3. If no suite names are given, discover all `tests/test-*` files and run all
   Python suites.
4. Run each bash suite as a separate `bash` process, capturing stdout/stderr.
   Parse `Total:`/`Passed:`/`Failed:` lines for aggregation.
5. Run Python suites through `python3 -m pytest tests/python -n auto -q`,
   similarly parsing its final summary line.
6. Print an overall pass/fail summary and exit with the overall result.

**Return codes:**

| Code | Meaning                                                      |
| ---- | ------------------------------------------------------------ |
| `0`  | All tests passed                                             |
| `1`  | One or more tests failed                                     |
| `2`  | Unified runner executable not found (repo-root wrapper only) |

---

### `startdocserver`

Starts the documentation server on port `8000`. Before the server starts,
the static site in `docs/site/` is refreshed with `mkdocs build --clean` so
the embedded and standalone viewers show current content; then the MkDocs
live-reload site is served. MkDocs is required.

```bash
./startdocserver [--restart] [path]
```

**Arguments:**

| Argument    | Description                                           |
| ----------- | ----------------------------------------------------- |
| `--restart` | Stop any existing server on port 8000 and start fresh |
| `path`      | Accepted for compatibility; ignored by the server     |

**Globals:** none.

**Called modules:**

| Module     | Purpose                                    |
| ----------| ------------------------------------------ |
| [bashinit](modules.md#bashinit)| Session log setup and `calledbybash` guard |

**Data structures consumed / produced:**

| Structure               | Role                                              |
| ----------------------- | ------------------------------------------------- |
| `~/docserver.log`       | Server stdout/stderr                              |
| `~/docserver-build.log` | Static-site (`mkdocs build`) output               |
| `docs/site/`            | Built static documentation site (refreshed at each server start) |
| `http://localhost:8000` | Documentation URL                                 |

**Internal flow:**

1. Locate the docs directory relative to the script (`docs` or `../docs`).
2. Probe `localhost:8000` to see if a server is already running.
3. If the running server serves the wrong directory, stop it.
4. Refresh `docs/site/` with `mkdocs build --clean` (failure logs a WARN and
   does not block the server).
5. Start `mkdocs serve --livereload`.

**Return codes:**

| Code | Meaning                                            |
| ---- | -------------------------------------------------- |
| `0`  | Server started or already running                  |
| `1`  | Docs directory not found or server could not start |

---

### `switch-version`

Activates a deployed version by updating production wiring: symlinks, `PATH`,
sudoers, `/root/bashinit`, library links, and desktop shortcuts.

Before any wiring changes, a config-generation gate compares the target
release's `CONFIG_VERSION` against the saved config's generation. On a
downgrade it restores the archived config of the target generation
(see `config-archive/` beside `config.json`, written by the GUI's config
loader before each forward migration), so a rollback never pairs an older
build with a newer config. With no archived config of the target
generation the switch refuses; `ZFSUTILITIES_ALLOW_CONFIG_DOWNGRADE=1`
archives the newer config aside and starts the older release from
default settings instead.

```bash
sudo switch-version <version>|previous|--list|--uninstall
```

**Arguments:**

| Argument      | Description                                |
| ------------- | ------------------------------------------ |
| `version`     | Version string to activate                 |
| `previous`    | Roll back to the previously active version |
| `--list`      | List installed versions                    |
| `--uninstall` | Remove this version's production wiring    |

**Globals:**

| Variable                         | Role                                                      |
| -------------------------------- | --------------------------------------------------------- |
| `ZFSUTILITIES_VERSION_BASE`      | Override `/usr/local/lib/zfsutilities` (used by tests)    |
| `ZFSUTILITIES_BASHINIT_LINK`     | Override `/root/bashinit` target (used by tests)          |
| `ZFSUTILITIES_PROFILE_FILE`      | Override `/etc/profile.d/zfsutilities.sh` (used by tests) |
| `ZFSUTILITIES_SUDOERS_FILE`      | Override `/etc/sudoers.d/zfsutilities` (used by tests)    |
| `ZFSUTILITIES_NODE_LIB_LINK`     | Override `/usr/local/lib/node-lib.sh` (used by tests)     |
| `ZFSUTILITIES_TWO_NODE_LIB_LINK` | Override `/usr/local/lib/two-node-lib.sh` (used by tests) |
| `ZFSUTILITIES_ISCSI_LIB_LINK`    | Override `/usr/local/lib/iscsi-lib.sh` (used by tests)    |
| `ZFSUTILITIES_ROOTCHECK_LINK`    | Override `/usr/local/lib/rootcheck` (used by tests)       |
| `ZFSUTILITIES_LOCAL_BIN_DIR`     | Override `/usr/local/bin` (used by tests)                 |
| `ZFSUTILITIES_CONFIG_PATH`       | Override the saved config location (used by tests)        |
| `ZFSUTILITIES_ALLOW_CONFIG_DOWNGRADE` | Set to `1` to allow a downgrade with no archived config: the newer config is archived aside and the older release starts from defaults |

**Called modules:**

| Module / Script                   | Purpose                  |
| ---------------------------------| ------------------------ |
| [rootcheck](modules.md#rootcheck)| Verify root privileges   |
| [desktop-launcher-lib.sh](modules.md#desktop-launcher-libsh)| Desktop shortcut helpers |

**Data structures consumed / produced:**

| Structure                              | Role                                             |
| -------------------------------------- | ------------------------------------------------ |
| `/usr/local/lib/zfsutilities/current`  | Symlink to the active version                    |
| `/usr/local/lib/zfsutilities/previous` | Symlink to the prior version for rollback        |
| `/root/bashinit`                       | Symlink to the active version's `bashinit`       |
| `/etc/profile.d/zfsutilities.sh`       | Adds the versioned `bin/` to `PATH`              |
| `/etc/sudoers.d/zfsutilities`          | Adds the versioned `bin/` to `secure_path`       |
| `/usr/local/lib/node-lib.sh`           | Symlink to the active version's node library     |
| `/usr/local/lib/two-node-lib.sh`       | Compatibility symlink to the node library        |
| `/usr/local/lib/iscsi-lib.sh`          | Symlink to the active version's iSCSI library    |
| `/usr/local/lib/rootcheck`             | Symlink to the active version's rootcheck helper |
| `config-archive/config.v<N>.json`      | Per-generation archived configs beside `config.json`; the downgrade gate restores these |

**Internal flow:**

1. Parse the subcommand (`version`, `previous`, `--list`, `--uninstall`).
2. For `--list`, print installed versions and exit.
3. For `--uninstall`, remove wiring symlinks and desktop shortcuts.
4. For a version switch, call the prior version's `switch-version --uninstall`,
   record the current version as `previous`, and update the `current` symlink.
5. Re-execute the target version's `switch-version` so it installs its own wiring.
6. `install_wiring()` creates `bin/`, `PATH`, sudoers, `bashinit`, library, and desktop shortcuts.

**Return codes:**

| Code | Meaning                                                      |
| ---- | ------------------------------------------------------------ |
| `0`  | Version activated, listed, or unwired                        |
| `1`  | Version not found, missing previous version, or wiring error |

---

### `uninstall-version`

Removes a deployed version directory. Refuses to remove the currently active version.

```bash
sudo uninstall-version [-y|--yes] <version>
```

**Arguments:**

| Argument  | Default | Description                  |
| --------- | ------- | ---------------------------- |
| `-y`      | off     | Skip the confirmation prompt |
| `--yes`   | off     | Skip the confirmation prompt |
| `version` | —       | Version string to remove     |

**Globals:** none.

**Called modules:** none.

**Data structures consumed / produced:**

| Structure                                         | Role                                           |
| ------------------------------------------------- | ---------------------------------------------- |
| `/usr/local/lib/zfsutilities/versions/<version>/` | Removed if not the active version              |
| `/usr/local/lib/zfsutilities/current`             | Checked to prevent removing the active version |

**Internal flow:**

1. Validate root privileges and the version argument.
2. Refuse if the requested version is the current active version.
3. If `-y`/`--yes` was not given, prompt for confirmation.
4. `rm -rf` the version directory.

**Return codes:**

| Code | Meaning                                                   |
| ---- | --------------------------------------------------------- |
| `0`  | Version removed or operation aborted                      |
| `1`  | Missing argument, version not found, or version is active |

---

### `uninstall-some-versions`

Bulk-removes deployed versions listed in a plain-text file. Each listed version
is passed to `uninstall-version -y`, so the helper is non-interactive and
refuses to remove the active version.

```bash
sudo uninstall-some-versions [listfile]
```

**Arguments:**

| Argument   | Default                   | Description                           |
| ---------- | ------------------------- | ------------------------------------- |
| `listfile` | `./someinstalledversions` | Plain-text list of versions to remove |

**Globals:**

| Variable                    | Role                                                |
| --------------------------- | --------------------------------------------------- |
| `ZFSUTILITIES_VERSION_BASE` | Optional override for `/usr/local/lib/zfsutilities` |

**Called modules:** `uninstall-version`

**Data structures consumed / produced:**

| Structure                                         | Role                                                                               |
| ------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `listfile`                                        | Plain-text list of versions to remove (leading whitespace and blank lines ignored) |
| `/usr/local/lib/zfsutilities/versions/<version>/` | Removed for each listed version                                                    |

**Internal flow:**

1. Resolve `listfile` (argument or `./someinstalledversions`).
2. Trim leading whitespace and drop blank lines.
3. Invoke `uninstall-version -y <version>` for each entry.

**Return codes:**

| Code     | Meaning                                                                        |
| -------- | ------------------------------------------------------------------------------ |
| `0`      | All listed versions removed                                                    |
| `1`      | Missing/too many arguments, or help requested                                  |
| non-zero | `uninstall-version` failed for at least one entry, or the list file is missing |

---

### `uninstall-zfsutilities`

Completely removes ZFS Utilities from the current host. By default it removes
only the deployed software and production wiring, preserving configuration,
logs, and history. Use `--purge` to remove those remnants as well. In two-node
mode, `--all-nodes` runs the same uninstall on the peer host.

```bash
sudo uninstall-zfsutilities [OPTIONS]
```

**The peer's run.** With `--all-nodes`, the uninstall on the peer starts
detached and this script follows its log:

- The peer's run is a session of its own with its output in a file under
  `/var/tmp/zfsu-uninstall-<time>-<pid>/`, together with a status file that
  holds its exit code. Ending this script (Ctrl-C, a closed terminal, a lost
  connection) leaves the peer's run to finish. A run tied to the connection
  would stop at its next message, once the connection's output pipe closed,
  and leave the peer half uninstalled.
- It runs the peer's own deployed `uninstall-zfsutilities` when there is one.
  Otherwise this script ships itself, with `bashinit`, `rootcheck`,
  `paths.sh` and the desktop launcher library, to a temp directory on the
  peer and runs from there. The copy is gathered before the local uninstall
  removes anything, because the local uninstall removes the version this
  script runs from; a missing file stops the run while nothing has changed.
- The peer's run takes `--yes`, because the choices were confirmed here.
  `--dry-run` only names the command it would run and starts nothing.
- A finished run removes its directory. A failed run keeps it, and the
  message names the log. A run that could not be followed to its end (three
  lost looks in a row, or the wait ran out) is not stopped: the message
  names its log, and its status file appears when it ends.

**Arguments:**

| Argument       | Description                                                                   |
| -------------- | ----------------------------------------------------------------------------- |
| `--purge`      | Also remove configs, logs, history, cron, systemd integration, and cache-warm |
| `--all-nodes`  | In two-node mode, also run the uninstall on the peer host                     |
| `--yes`, `-y`  | Skip interactive confirmation prompts                                         |
| `--dry-run`    | Print actions without executing them                                          |
| `--help`, `-h` | Show help and exit                                                            |

**Globals / environment:**

All default paths can be overridden via `ZFSUTILITIES_*` environment variables
(used primarily by tests):

| Variable                         | Default                          | Role                                 |
| -------------------------------- | -------------------------------- | ------------------------------------ |
| `ZFSUTILITIES_VERSION_BASE`      | `/usr/local/lib/zfsutilities`    | Deployed versions directory          |
| `ZFSUTILITIES_BASHINIT_LINK`     | `/root/bashinit`                 | bashinit symlink                     |
| `ZFSUTILITIES_NODE_LIB_LINK`     | `/usr/local/lib/node-lib.sh`     | node-lib symlink                     |
| `ZFSUTILITIES_TWO_NODE_LIB_LINK` | `/usr/local/lib/two-node-lib.sh` | two-node-lib symlink                 |
| `ZFSUTILITIES_ISCSI_LIB_LINK`    | `/usr/local/lib/iscsi-lib.sh`    | iscsi-lib symlink                    |
| `ZFSUTILITIES_ROOTCHECK_LINK`    | `/usr/local/lib/rootcheck`       | rootcheck symlink                    |
| `ZFSUTILITIES_PROFILE_FILE`      | `/etc/profile.d/zfsutilities.sh` | PATH drop-in                         |
| `ZFSUTILITIES_SUDOERS_FILE`      | `/etc/sudoers.d/zfsutilities`    | sudoers drop-in                      |
| `ZFSUTILITIES_LOCAL_BIN_DIR`     | `/usr/local/bin`                 | Local bin dir for cache-warm scripts |
| `ZFSUTILITIES_SYSTEM_CONFIG_DIR` | `/etc/zfsutilities`              | System config directory              |
| `ZFSUTILITIES_STATE_DIR`         | `/var/lib/zfsutilities`          | State directory                      |
| `ZFSUTILITIES_LOG_DIR`           | `/var/log/zfsutilities`          | Log directory                        |
| `ZFSUTILITIES_CRON_FILE`         | `/etc/cron.d/zfsutilities`       | Cron drop-in                         |
| `ZFSUTILITIES_SYSTEMD_DIR`       | `/etc/systemd/system`            | systemd unit directory               |
| `ZFSU_UNINSTALL_PEER_WAIT`       | `1800`                           | Seconds to follow the peer's run     |
| `ZFSU_UNINSTALL_PEER_POLL`       | `2`                              | Seconds between two looks at its log |

**Called modules:**

| Module                        | Purpose                  |
| -----------------------------| ------------------------ |
| [desktop-launcher-lib.sh](modules.md#desktop-launcher-libsh)| Remove desktop shortcuts |

**Data structures consumed / produced:**

| Structure                                            | Role                        |
| ---------------------------------------------------- | --------------------------- |
| `/usr/local/lib/zfsutilities/`                       | Removed (deployed versions) |
| `/etc/zfsutilities/`                                 | Preserved unless `--purge`  |
| `/var/lib/zfsutilities/`                             | Preserved unless `--purge`  |
| `/var/log/zfsutilities/`                             | Preserved unless `--purge`  |
| `/etc/cron.d/zfsutilities`                           | Removed                     |
| `/etc/systemd/system/rtslib-fb-targetctl.service.d/` | Removed                     |

**Return codes:**

| Code | Meaning                                              |
| ---- | ---------------------------------------------------- |
| `0`  | Uninstall completed or cancelled                     |
| `1`  | Fatal error (missing bashinit, invalid option, etc.); also a peer run that failed or could not be followed to its end |

---

### `unroot`

Relinquishes root privileges by switching to a normal user.

```bash
unroot username
```

**Arguments:**

| Argument | Default   | Description       |
| -------- | --------- | ----------------- |
| `$1`     | `$suuser` | User to switch to |

**Globals:**

| Variable  | Role                                 |
| --------- | ------------------------------------ |
| `$suuser` | Default user if `$1` is not provided |

Has no effect if not currently running as root.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `upgrade-zfsutilities`

Upgrades the deployed installation to the latest GitHub release. After the
release is downloaded and staged, this host is checked against the **incoming
release's** `check-prerequisites` (mode follows the node configuration:
`--single-node`/`--two-node`); anything missing is offered for interactive
remediation exactly as during installation, and the upgrade aborts before
touching anything if the check cannot pass. Before
anything is replaced, every host the release will be deployed to (this host
plus every host in the deployment groups) is scanned for files that were
modified, added, or removed since their version was installed; the changes
are listed — modified files with unified diffs against the original release —
and explicit approval is required. Approved changes are archived on their
host under `salvaged-changes/` before being superseded, so an upgrade never
destroys local edits. The upgrade ends by running
[deploy-version](#deploy-version) from the downloaded release tree, so the
new version is copied to every deployment target, and stops there.
**Nothing is activated** — the running system is untouched until the
operator runs [switch-version](#switch-version); the exact command is
printed for every host, including this one.

```bash
sudo upgrade-zfsutilities
```

**Arguments:** none.

**Globals:**

| Variable | Role |
| -------- | ---- |
| `ZFSUTILITIES_VERSION_BASE` | Local deployment root (default `/usr/local/lib/zfsutilities`) |
| `ZFSUTILITIES_REMOTE_VERSION_BASE` | Deployment root assumed on remote targets (default `/usr/local/lib/zfsutilities`) |
| `ZFSUTILITIES_RELEASE_API` | GitHub latest-release API URL |
| `ZFSUTILITIES_TAG_TARBALL_URL` | Release-tarball URL template (`%s` = version) |
| `ZFSUTILITIES_SYSTEM_CONFIG_DIR` | Deploy-group configuration directory |
| `ZFSUTILITIES_SSH_CONTROL_PATH` | Shared ssh ControlPath template (`%s` = host); also honored by deploy-version |

**Called modules:**

| Module | Role |
| ------ | ---- |
| `upgrade-lib.sh` | Manifests, change scanning, salvaging, tarball fetching, target enumeration |
| `installer-lib.sh` | Shared interactive prerequisite remediation flow (`run_interactive_prerequisites`) |
| `check-prerequisites` (staged release) | The incoming release's requirement list; the deployed tree's checker is the fallback |
| `rootcheck` | Root gate |
| `deploy-version` (downloaded release) | Copies the new version to every deployment target |

**Data structures consumed / produced:**

| Structure | Role |
| --------- | ---- |
| `versions/<version>/MANIFEST.sha256` | Per-file hashes recorded at deploy time; the change-scan baseline |
| `versions/<v>/salvaged-changes/` | Archive of approved local modifications, with a provenance README |
| `/tmp` staging directory | Downloaded release tree, pristine baselines, rendered diffs (removed on exit) |

**Internal flow:**

1. Read the active version from the `current` symlink; die with installer guidance if none.
2. Query GitHub for the latest release; exit cleanly when the active version is not older.
3. After consent, download and stage the release tarball.
4. Run the staged release's `check-prerequisites` on this host (node-configured mode) through the shared interactive remediation flow; abort with nothing changed when it cannot pass (falls back to the deployed checker when the release predates it).
5. Enumerate deployment targets (deploy groups, legacy node-config fallback) and open one ssh control master per remote host (ssh prompts for passwords itself; all later connections reuse the master).
6. Scan each target — locally in-process, remotely by piping `upgrade-lib.sh` to `ssh … bash -s` — classifying modified/added/removed files against the manifest or the release tarball of that host's active version.
7. Report every change with unified diffs before touching anything; on approval, archive modified and added files on their host.
8. Run `deploy-version <version>` from the staged tree (copies to all targets through the same ssh masters) and stop. Print the activation command for every host; activate nothing.

**Interrupting a run.** The three steps that run on a remote host before any
deployment (the scan, the baseline manifest, the copy of locally modified
files) are short, and an interrupt of the upgrade does not stop them on the
host. None of them leaves a result that matters when it is cut short. The
scan changes nothing. The baseline manifest is written under a temporary name
and renamed at the end. The copy of modified files only adds files under
`salvaged-changes/<version>/<timestamp>/`, with the originals untouched, and
the next upgrade copies them again under a new timestamp.

**Return codes:**

| Code | Meaning |
| ---- | --------- |
| `0`  | Deployed, up to date, or aborted by the user (nothing changed) |
| `1`  | Prerequisite check failed (remediation declined or unsuccessful) |
| `8`+ | Fatal: no active version, GitHub unreachable, download failed, scan/salvage/deploy failure |

---

### `watchall`

Curses-based command repeater with scrolling output, similar to the standard
Linux `watch` utility. Displays the output of a command and refreshes it at a
configurable interval; arrow keys and Page Up/Page Down scroll long output.

```bash
sudo watchall [-d] [-n <interval>] [-m <max-lines>] <command> [args...]
```

**Arguments:**

| Argument    | Default | Description                                           |
| ----------- | ------- | ----------------------------------------------------- |
| `-d`        | off     | Highlight differences between refreshes               |
| `-n`        | `2`     | Refresh interval in seconds                           |
| `-m`        | `200`   | Maximum number of lines to keep in the scrollback pad |
| `<command>` | —       | Command to run and display                            |
| `[args...]` | —       | Arguments passed to `<command>`                       |

**Globals:** none.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Exited normally                   |
| non-zero | Subcommand failed or curses error |

---

### `watchit`

Displays a periodically-refreshing terminal-based view of ZFS pool and dataset status for a
given subtree. Refreshes every 30 seconds.

```bash
watchit pool-or-dataset
```

**Arguments:**

| Argument | Description              |
| -------- | ------------------------ |
| `$1`     | Pool or dataset to watch |

**Globals:** none.

Uses `bin/watchall` with `zpool list` and `zfs list` output.

**Called modules:**

| Script| Purpose                                  |
| --------------| ---------------------------------------- |
| [watchall](commands.md#watchall)| Periodically display pool/dataset status |

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `zfsaddisk`

Adds a virtual disk to a Proxmox VM. This script sets the scsi index
explicitly rather than relying on the Proxmox GUI's auto-assigned disk number;
the script header describes that as occasionally assigning the wrong disk
number in some situations. The chosen disk number becomes part of the
underlying zvol name (`vm-<vmid>-disk-<N>`), so picking it explicitly keeps
that name predictable.

```bash
sudo zfsaddisk <vmid> <disk-number> <storage-name> <size-GiB>
```

**Arguments:**

| Argument | Description                                                          |
| -------- | -------------------------------------------------------------------- |
| `$1`     | Proxmox VM ID (numeric)                                              |
| `$2`     | Disk number for the new disk (must be higher than any existing disk) |
| `$3`     | Proxmox storage name where the disk will reside                      |
| `$4`     | Size of the new disk in GiB                                          |

**Globals:** none.

**Prerequisites:** Proxmox VE must be installed (`qm` command present). On a
non-Proxmox host the script exits with a fatal message.

All four arguments are validated before anything is constructed: a wrong
argument count prints the usage screen, and a missing or non-numeric VM ID,
disk number, or size — or an empty storage name — exits with the script's
own fatal message instead of handing a malformed `qm set` to Proxmox.

Prompts for confirmation before issuing the `qm set` command.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Preventing incorrect disk numbers:**

- Always choose the disk number explicitly (as this script does) rather than
  letting the GUI auto-pick one.
- Pick a number higher than every existing disk in the VM so the new
  `vm-<vmid>-disk-<N>` zvol does not collide with or reuse an index that is
  already in use.
- Keep disk indexes contiguous when possible, and remove stale `unusedX:`
  entries from the VM configuration so the next free slot is unambiguous.

**Internal flow:**

1. Verify Proxmox VE is available (`qm` command exists).
2. Build the command `qm set <vmid> --scsi<disk-number> <storage>:<size-GiB>`
   and log it.
3. Prompt for confirmation.
4. Run the `qm set` command.

**Return codes:**

| Code | Meaning                                |
| ---- | -------------------------------------- |
| `0`  | Completed successfully.                |
| `1`  | Proxmox VE not present (`qm` missing). |

---

### `zfsallthepools`

Compatibility shim that fills `$zfspoolarray` from the JSON config. New scripts
should source `zfsconfig` directly and call `poolarray()`.

```bash
source zfsallthepools
# $zfspoolarray is now populated
```

**Arguments:** none.

**Globals:** none.

**Called modules:**

| Module                            | Purpose                                 |
| ---------------------------------| --------------------------------------- |
| [zfsconfig](modules.md#zfsconfig)| Read the pool list from the JSON config |

**Data structures produced:**

| Structure       | Reference                                                           |
| --------------- | ------------------------------------------------------------------- |
| `$zfspoolarray` | [$zfspoolarray](../developer-guide/data-structures.md#zfspoolarray) |

**Return codes:**

| Code | Meaning                        |
| ---- | ------------------------------ |
| `0`  | Pool array loaded successfully |

---

### `zfsauditholds`

Audits and optionally repairs `offsite-*` ZFS snapshot holds across online
pools so every hold matches reality.

```bash
sudo zfsauditholds [--fix] [--yes] [--dry-run] [pool ...]
```

**Arguments:**

| Argument      | Description                                                                                     |
| ------------- | ----------------------------------------------------------------------------------------------- |
| `--fix`       | Apply missing holds and release stale holds (asks for confirmation interactively unless `--yes`) |
| `-y`, `--yes` | Skip the interactive confirmation prompt with `--fix`                                           |
| `--dry-run`   | Report findings without modifying any holds (overrides `--fix`)                                 |
| `[pool ...]`  | Optional pool names to scope the audit; defaults to all online pools                            |

**What it checks:**

- **Missing holds:** when both pools in an `offsite` checkagainst relationship
  are online and carry the same `@offsite-*` snapshot (matching GUID), the
  expected `offsite-<counterpart_pool>` hold must be present.
- **Stale holds:** when a snapshot carries `offsite-<pool>` and that pool is
  online, the counterpart snapshot must truly exist there (matching GUID);
  otherwise the hold is flagged as stale. Self-referencing holds are also
  flagged as stale.
- **Offline pools:** holds naming a pool that is currently offline are never
  flagged or removed; those pools are listed in the summary as skipped.

**Globals:**

| Variable       | Role                                              | Reference                                                                     |
| -------------- | ------------------------------------------------- | ----------------------------------------------------------------------------- |
| `$dryrun`      | `'Y'` forces report-only mode                     | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$autoproceed` | `'Y'` skips interactive confirmation with `--fix` | [Execution Control](../developer-guide/global-variables.md#execution-control) |

**Called modules:**

| Module                                  | Purpose                                                 |
| --------------------------------------- | ------------------------------------------------------- |
| [`bashinit`](modules.md#bashinit)       | Logging and `$mydir` initialization                     |
| [`rootcheck`](modules.md#rootcheck)     | Enforce root privileges when `--fix` mutates holds      |
| [`zfsconfig`](modules.md#zfsconfig)     | Read `offsite` checkagainst rows and offsite candidates |
| [`zfslockmanager`](modules.md#zfslockmanager) | Per-dataset write locks during `--fix` repairs    |

**Return codes:**

| Code | Meaning                                                                   |
| ---- | ------------------------------------------------------------------------- |
| `0`  | Clean (no missing or stale holds), or all findings repaired successfully  |
| `1`  | Findings present (audit-only / `--dry-run`), repair declined, or failures |
| `8`  | Fatal usage or runtime error                                              |

Also usable as a sourceable helper module — see
[`zfsauditholds` in Modules](modules.md#zfsauditholds).

---

### `zfscleanup`

Applies retention policies to one pool, to the pools registered in the JSON
config, or — when no pools are configured — to all online pools.

```bash
sudo zfscleanup <pool> only <label> [overrides]
```

**Arguments:**

| Argument | Default                                                   | Description                                                     |
| -------- | --------------------------------------------------------- | --------------------------------------------------------------- |
| `$1`     | pools from JSON config, or all online pools if none exist | Pool or subtree to clean up                                     |
| `$2`     | recurse                                                   | `'only'` = do not recurse                                       |
| `$3`     | —                                                         | Snapshot label that must match (required)                       |
| `$4`     | —                                                         | Override string (see [`zfsoverrides`](modules.md#zfsoverrides)) |

**Behavior:**

- If `$1` is given, only that pool/subtree is processed.
- Otherwise, `zfscleanup` reads `config.pools` via [`poolarray`](modules.md#zfsconfig).
  If the configured pool list is empty, it falls back to `zpool list -Ho name`
  so retention is not silently skipped.
- Pools in the list that are not currently online are skipped.
- The optional dataset selection globals (`$includes`, `$excludes`,
  `$startwith`, `$endwith`) are forwarded to `zfsbuildfsarray`, so callers can
  prune only the datasets a backup visited. There are no built-in exclusions;
  callers pass any dataset-specific exclusions explicitly.
- When `$prune_datasets` is set and non-empty, `zfscleanup` prunes exactly
  those datasets (typically the source datasets and destination names derived
  from a backup run) and skips pool discovery, `zpool list` checks, and
  `buildfsarray` entirely. When it is unset or empty, the pool behavior above
  applies.
- If `retain` returns a non-zero code for a dataset (lock conflict, missing
  policy, or other error), `zfscleanup` logs a warning and continues with the
  next dataset/pool instead of aborting the run.

**Globals:**

| Variable             | Role                                                        | Reference                                                                          |
| -------------------- | ----------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `$autoproceed`       | `'Y'` = skip prompts                                        | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$dryrun`            | `'Y'` = report without deleting                             | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$releaseholds`      | `'Y'` = release matching holds before deletion              | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$releaseholds_tags` | Array of hold tag patterns to release (default `offsite-*`) | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$includes`          | Dataset substrings to prune (prefix `=` for exact match)    | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$excludes`          | Dataset substrings to skip (prefix `=` for exact match)     | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$startwith`         | Skip datasets before the first match                        | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$endwith`           | Stop after the first match                                  | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$prune_datasets`    | Explicit dataset list; skips pool discovery (see Behavior)  | —                                                                                  |

Calls [`zfsretain`](modules.md#zfsretain) for each pool.

**Called modules:**

| Module                                        | Purpose in this command                 |
| ---------------------------------------------| --------------------------------------- |
| [zfsconfig](modules.md#zfsconfig)| Read registered pools via `poolarray()` |
| [zfsbuildfsarray](modules.md#zfsbuildfsarray)| Build the per-pool dataset list         |
| [zfsretain](modules.md#zfsretain)| Apply retention policy to each dataset  |
| [zfsoverrides](modules.md#zfsoverrides)| Apply command-line parameter overrides  |
| [zfslockmanager](modules.md#zfslockmanager)| Acquire per-dataset locks               |
| [rootcheck](modules.md#rootcheck)| Verify root privileges                  |

**Data structures consumed / produced:**

| Structure                  | Role                      | Reference                                                                                     |
| -------------------------- | ------------------------- | --------------------------------------------------------------------------------------------- |
| `$zfspoolarray`            | Pool names to process     | [$zfspoolarray](../developer-guide/data-structures.md#zfspoolarray)                           |
| `$fsarray` / `$fsarraylen` | Datasets within each pool | [$fsarray](../developer-guide/data-structures.md#fsarray-fsarraylen)                          |
| JSON config `pools`        | Source for `poolarray()`  | [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson) |

**Internal flow:**

1. Apply defaults for `$autoproceed`, `$dryrun`, `$releaseholds`, and
   `$releaseholds_tags` (`offsite-*`).
2. If `$1` is given, use it as the only pool; otherwise call `poolarray()` to read `config.pools`.
3. If the configured pool list is empty, fall back to `zpool list -Ho name` so retention is not silently skipped.
4. For each online pool, build `fsarray` and call `retain` for every dataset.
5. Pools that are not online are skipped.

**Return codes:**

| Code | Meaning                        |
| ---- | ------------------------------ |
| `0`  | Completed normally.            |
| `8`  | No label was provided in `$3`. |

---

### `zfsdailybackup`

Main daily backup orchestrator. Runs the full backup sequence:

1. Pull rsync backups from remote hosts (`rocky`, `$compute_host`, `$storage_host`)
2. Snapshot `threeamigos/proxmox` and copy to `fivebays`
3. Snapshot `NVME1` and copy to `fivebays`
4. Apply retention policies to all affected pools

```bash
sudo zfsdailybackup [overrides]
```

**Arguments:**

| Argument | Description                                                                                                     |
| -------- | --------------------------------------------------------------------------------------------------------------- |
| `$1`     | Optional override string passed to [`zfsoverrides`](modules.md#zfsoverrides) as `name='value'; name='value'; …` |

**In-script defaults (overridable):**

| Variable                     | Default | Purpose                                                          |
| ---------------------------- | ------- | ---------------------------------------------------------------- |
| `pull_rocky`                 | `'Y'`   | Pull rsync backup from host `rocky`                              |
| `pull_tweety`                | `'Y'`   | Pull rsync backup from `$compute_host` (two-node only)           |
| `pull_stewie`                | `'Y'`   | Pull rsync backup from `$storage_host`                           |
| `backup_threeamigos_proxmox` | `'Y'`   | Snapshot and copy `threeamigos/proxmox` → `fivebays`             |
| `backup_NVME1`               | `'Y'`   | Snapshot and copy `NVME1` → `fivebays`                           |
| `prune`                      | `'Y'`   | Run retention via `zfscleanup` on affected pools after the sends |
| `autoresume`                 | `'Y'`   | Allow resumable-receive tokens to be picked up                   |
| `receive_F_option`           | `'F'`   | Force rollback of destination modifications on receive           |
| `pre_backup_script_enabled`  | `'N'`   | Enable a pre-backup command                                      |
| `pre_backup_script`          | `''`    | Command to run before backup steps (when enabled)                |

**Global variables read:**

| Variable                                    | Role                                                                               | Reference                                                                          |
| ------------------------------------------- | ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `$dryrun`                                   | `'Y'` = simulate without writing (skips rsync, sends, prune, and snapfile cleanup) | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$nextsnap`                                 | Generated by `zfssnapbuild` at start of run; shared across all sends               | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$releaseholds`                             | Passed to `zfscleanup` during prune                                                | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$releaseholds_tags`                        | Hold tag patterns passed to `zfscleanup` during prune (default `offsite-*`)        | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$includes`, `$excludes`, `$startwith`      | Dataset filters forwarded to `zfs-send-receive`                                    | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$property_manifest`                        | Engine default `'Y'`: each transferred dataset's local properties are captured into a manifest under the backup root for later replay | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `node_mode`, `compute_host`, `storage_host` | Lowercase node-lib copies that gate the two-node rsync-pull steps                  | [Node Configuration](../developer-guide/global-variables.md#node-configuration)    |

Example overrides:

```bash
sudo zfsdailybackup "backup_NVME1='N'; prune='N'"
sudo zfsdailybackup "dryrun='Y'"
```

**Called modules:**

| Module / Script                                 | Purpose in this command                                          |
| -----------------------------------------------| ---------------------------------------------------------------- |
| [zfssnapbuild](modules.md#zfssnapbuild)| Generate the shared snapshot name `$nextsnap`                    |
| [zfs-send-receive](modules.md#zfs-send-receive)| Copy `threeamigos/proxmox` → `fivebays` and `NVME1` → `fivebays` |
| [zfsoverrides](modules.md#zfsoverrides)| Apply command-line parameter overrides                           |
| [zfscleanup](commands.md#zfscleanup)| Prune snapshots after sends                                      |
| [rsync-dailybackup](modules.md#rsync-dailybackup)| Perform rsync pulls from remote/local hosts                      |
| [node-lib.sh](modules.md#node-libsh)| Resolve the node configuration and the storage/compute host pair  |

**Data structures consumed / produced:**

| Structure                      | Role                                          | Reference                                                                                            |
| ------------------------------ | --------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `$nextsnap`                    | Shared snapshot name used for both send steps | [$nextsnap](../developer-guide/global-variables.md#zfs-sendreceive)                                  |
| `/run/zfsutilities/nextsnap_*` | Persisted snapshot name, reused if run again  | [snapfile](../developer-guide/data-structures.md#snapshot-name-persistence)                          |
| JSON config `backup`           | Source of override values from the GUI        | [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson)        |
| Node config                    | Resolves the host pair and gates two-node rsync pulls | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |

**Internal flow:**

1. Load the node configuration through `node-lib.sh`. A missing or incomplete configuration aborts the run.
2. Generate `$nextsnap` via `zfssnapbuild`.
3. Apply overrides from `$1`.
4. Optionally pull rsync backups from `rocky`, `$compute_host` (two-node only), and `$storage_host`.
5. Snapshot and copy `threeamigos/proxmox` → `fivebays`.
6. Snapshot and copy `NVME1` → `fivebays`.
7. Remove the snapfile unless in dry-run mode.
8. If `$prune='Y'`, run `cleanup '' '' 'dailybackup'` to apply retention policies.

The orchestrator runs without strict mode (the template exemption in the
[developer guide](../developer-guide/coding-policies.md)). The shipped
[`rsync-dailybackup`](modules.md#rsync-dailybackup) template turns strict mode
on when it is sourced, so the orchestrator restores its own mode right after
that source and again before the prune leg. The prune's exit codes 5, 6, and
7 are outcomes the caller reads, not errors.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| `1`      | The node configuration is missing or incomplete. |
| non-zero | Invalid input or command failure. |

---

### `zfsdelallsnaps`

Deletes all snapshots of a dataset, with safety checks via [`zfsdelsnap`](modules.md#zfsdelsnap).

```bash
sudo zfsdelallsnaps <dataset> [overrides]
```

**Arguments:**

| Argument | Description                                            |
| -------- | ------------------------------------------------------ |
| `$1`     | Dataset (or subtree) whose snapshots should be deleted |
| `$2`     | Optional override string                               |

**Globals:**

| Variable                           | Role                                                                | Reference                                                                          |
| ---------------------------------- | ------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `$includes`, `$excludes`, `$depth` | Forwarded to `zfsbuildfsarray` (with `buildfsarraytype='snapshot'`) | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$releaseholds`                    | `'Y'` = release matching holds before deletion                      | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$releaseholds_tags`               | Array of hold tag patterns to release (default `offsite-*`)         | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$autoproceed`                     | `'Y'` = skip per-deletion prompts                                   | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$dryrun`                          | `'Y'` = report without deleting                                     | [Execution Control](../developer-guide/global-variables.md#execution-control)      |

Each snapshot is individually verified via [`zfscheckagainst`](modules.md#zfscheckagainst)
before deletion.

If a snapshot cannot be destroyed, [`zfs-diagnose-busy`](modules.md#zfs-diagnose-busy)
is automatically called to diagnose the specific cause.

**Return code:**

- `0` — all snapshots were deleted successfully, or there were no snapshots to delete.
- `1` — one or more snapshots could not be deleted.

**Called modules:**

| Module                                  | Purpose in this command                 |
| ---------------------------------------| --------------------------------------- |
| [zfsdelsnap](modules.md#zfsdelsnap)| Delete each snapshot with safety checks |
| [zfsoverrides](modules.md#zfsoverrides)| Apply command-line parameter overrides  |

**Data structures consumed / produced:**

| Structure    | Role                                     | Reference                                                                            |
| ------------ | ---------------------------------------- | ------------------------------------------------------------------------------------ |
| `$snaparray` | Local snapshot list built by this script | [$snaparray](../developer-guide/data-structures.md#snaparray-bktsnaparray-zfsretain) |

**Internal flow:**

1. Build a local `$snaparray` from `zfs list -t snapshot` for the target dataset.
2. Optionally filter by the substring in `$2`.
3. List each snapshot with its age, then prompt for confirmation. `$autoproceed='Y'` skips both the listing and the prompt; the preceding summary still states the snapshot count and the hold policy.
4. Call `delsnap` for each snapshot, passing `minage=0` and `'nocheckagainst'` so the explicit deletion is not blocked by age or counterpart checks.

**Return codes:**

| Code | Meaning                                     |
| ---- | ------------------------------------------- |
| `0`  | All snapshots deleted, or none existed.     |
| `1`  | One or more snapshots could not be deleted. |

---

### `zfsdelfs`

Deletes a ZFS dataset (or a filtered subtree of datasets) along with all of its
snapshots and holds.

```bash
sudo zfsdelfs <subtree> [includes] [excludes] [startwith] [overrides]
```

For ordinary filesystems the operation is a straightforward `zfs destroy`. The
iSCSI handling described below only applies to zvols that follow the
`vm-<N>-disk-<N>` naming convention in a two-node configuration.

**Arguments:**

| Argument | Description                                   |
| -------- | --------------------------------------------- |
| `$1`     | Subtree to delete                             |
| `$2`     | Optional includes filter (sets `$includes`)   |
| `$3`     | Optional excludes filter (sets `$excludes`)   |
| `$4`     | Optional startwith filter (sets `$startwith`) |
| `$5`     | Optional overrides                            |

**Globals:**

| Variable                               | Role                                                                                   | Reference                                                                          |
| -------------------------------------- | -------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `$includes`, `$excludes`, `$startwith` | Forwarded to `zfsbuildfsarray`; `$depth` is reset internally and not forwarded         | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$autoproceed`                         | `'Y'` skips the pre-deletion confirmation prompt                                       | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$node_mode`, `$compute_host`          | Determines whether iSCSI teardown/rebuild is attempted, and how `qm status` is queried | [Node Configuration](../developer-guide/global-variables.md#node-configuration)    |

**Called modules:**

| Module                                            | Purpose in this command                             |
| -------------------------------------------------| --------------------------------------------------- |
| [zfsbuildfsarray](modules.md#zfsbuildfsarray)| Build bottom-up dataset list for deletion           |
| [zfsdelallsnaps](commands.md#zfsdelallsnaps)| Remove all snapshots before destroying each dataset |
| [zfsoverrides](modules.md#zfsoverrides)| Apply command-line parameter overrides              |
| [zfs-diagnose-busy](modules.md#zfs-diagnose-busy)| Diagnose `zfs destroy` failures                     |
| [node-lib.sh](modules.md#node-libsh)| Two-node host/target resolution                     |
| [iscsi-lib.sh](modules.md#iscsi-libsh)| Shared iSCSI teardown/rebuild helpers               |
| [zfslockmanager](modules.md#zfslockmanager)| Acquire per-dataset destroy locks                   |

**Behavior:**

- **Filter handling:** Before parsing its own arguments, `zfsdelfs` saves the
caller's `$includes`, `$excludes`, `$startwith`, and `$endwith` arrays, then
restores them on exit. This prevents a called `delfs` from clobbering the
caller's selection state. `$depth` is reset internally and is not forwarded.

- **Interactive confirmation (unless `$autoproceed='Y'`):** Before deleting
anything, `zfsdelfs` lists every selected dataset and annotates each line with:

  - `[ZFS clone dependents — cannot delete]` if any snapshot of the dataset has
    clone dependents.
  - `[iSCSI LUN — will be removed from targetcli]` for `vm-<N>-disk-<N>` zvols
    that have a matching targetcli backstore (two-node only).

  If any dataset has clone dependents, the command aborts before any `zfs`
  commands are issued. Run
  `sever-vm-clone` on a dependent VM first to cut the dependency, then retry.

- **Locking:** `zfsdelfs` acquires an exclusive destroy lock (`x`) on the
source subtree before modifying anything. If the lock cannot be acquired, it
exits with code `8`.

- **Per-dataset deletion:** For each dataset in the bottom-up list:

    1. Re-check for clone dependents and abort if any are found.
    2. In two-node mode, tear down the matching iSCSI LUN/backstore for
       `vm-<N>-disk-<N>` zvols and record the teardown in `iscsi_teardown`.
       This includes removing the backstore from
       `/etc/rtslib-fb-target/expected-backstores.txt` and, if the backstore was
       listed in the encrypted-LUNs config, from
       `/etc/zfsutilities/iscsi-encrypted-luns.conf`.
    3. Call `delallsnaps` in `releaseholds` mode so matching holds are released
       and all snapshots are removed.
    4. Run `zfs destroy`. On failure, call `diagnose_dataset_busy` and exit with
       code `8`.

  The `iscsi_teardown` record is later consumed by `zfs-send-receive` so it can
  rebuild the iSCSI LUNs after a replacement `zfs receive`.

- **Destroy diagnostics:** If `zfs destroy` fails (e.g. "dataset is busy"),
`zfsdelfs` automatically calls
[`zfs-diagnose-busy`](modules.md#zfs-diagnose-busy) to report the specific
cause — holds, open files, iSCSI LUNs, running VMs, etc.

**Data structures consumed / produced:**

| Structure                  | Role                                                                | Reference                                                                                            |
| -------------------------- | ------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `$fsarray` / `$fsarraylen` | Datasets selected for deletion                                      | [$fsarray](../developer-guide/data-structures.md#fsarray-fsarraylen)                                 |
| `iscsi_teardown`           | Records iSCSI LUNs torn down so `zfs-send-receive` can rebuild them | [iscsi_teardown](../developer-guide/data-structures.md#iscsi_teardown-associative-array)             |
| Node config                | Determines single-node vs two-node iSCSI behavior                   | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |

**Return codes:**

| Code | Meaning                                                            |
| ---- | ------------------------------------------------------------------ |
| `0`  | All datasets deleted successfully.                                 |
| `4`  | No qualifying datasets found.                                      |
| `8`  | Missing subtree, clone dependents, running VM, lock failure, or destroy failure. |

---

### `zfsdelholds`

Releases ZFS snapshot holds matching an optional pattern across a subtree.

```bash
sudo zfsdelholds <subtree> [snap-prefix] [depth]
```

**Arguments:**

| Argument | Description                                            |
| -------- | ------------------------------------------------------ |
| `$1`     | Subtree to process                                     |
| `$2`     | Optional leading substring of snapshot names to filter |
| `$3`     | Optional recursion depth (overrides `$depth`)          |

**Globals:**

| Variable       | Role                                            | Reference                                                                          |
| -------------- | ----------------------------------------------- | ---------------------------------------------------------------------------------- |
| `$depth`       | Default recursion depth if `$3` is not supplied | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$autoproceed` | `'Y'` = skip per-hold prompts                   | [Execution Control](../developer-guide/global-variables.md#execution-control)      |

**Called modules:**

| Module                                      | Purpose in this command         |
| -------------------------------------------| ------------------------------- |
| [zfsdelallholds](modules.md#zfsdelallholds)| Release all holds on a snapshot |

**Data structures consumed / produced:**

| Structure    | Role                | Reference                                                                            |
| ------------ | ------------------- | ------------------------------------------------------------------------------------ |
| `$snaparray` | Local snapshot list | [$snaparray](../developer-guide/data-structures.md#snaparray-bktsnaparray-zfsretain) |

**Internal flow:**

1. Build `$snaparray` from `zfs list -rt snapshot` for the subtree.
2. Optionally filter snapshots whose names start with `$2`.
3. Call `delallholds` for each matching snapshot.

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `zfsgetashift`

Displays the ashift value and corresponding block size for a disk partition.

```bash
sudo zfsgetashift /dev/sdd1
```

**Arguments:**

| Argument | Description                |
| -------- | -------------------------- |
| `$1`     | Disk partition device path |

**Globals:** none.

| ashift | Block size |
| ------ | ---------- |
| 9      | 512 B      |
| 12     | 4 KiB      |
| 13     | 8 KiB      |

Useful when creating a new pool. `ashift` is the power of 2 that will be the pool's basic block size. (2^ashift)

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Validate that `$1` is a block device path.
2. Run `zdb -l <device>` to read the vdev label.
3. Extract the `ashift` value and print it with the corresponding block size.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfsgetsnapage`

Returns the age of a ZFS snapshot in days.

```bash
zfsgetsnapage pool/dataset@snapshot
```

**Arguments:**

| Argument | Description   |
| -------- | ------------- |
| `$1`     | Snapshot name |

**Globals:** none.

Uses `zfs get creation` (epoch seconds) and calculates the difference from
the current time. Can be sourced by other scripts (`source $mydir/zfsgetsnapage`)
and called as `getsnapage <snapshot>`.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Parse the snapshot name from `$1`.
2. Query `zfs get creation -Hp <snapshot>` for the creation epoch.
3. Compute the difference from the current time and print the age in days.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfsgetsendsize`

Calculates the size of a ZFS send stream for a given snapshot.

```bash
zfsgetsendsize pool/dataset@snapshot
```

**Arguments:**

| Argument | Description   |
| -------- | ------------- |
| `$1`     | Snapshot name |

**Globals:** none.

Outputs both raw bytes and human-readable size (e.g., `8925341712 8.3G`).
Returns an empty string if the size cannot be determined.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Run `zfs send -nPc <snapshot>` to request the send size.
2. Parse the raw byte count from the dry-run output.
3. Print the raw size and a human-readable equivalent.

**Return codes:**

| Code     | Meaning                                  |
| -------- | ---------------------------------------- |
| `0`      | Size printed successfully.               |
| non-zero | `zfs send` failed or snapshot not found. |

---

### `zfsholds`

Lists all snapshot holds in a subtree.

```bash
zfsholds <subtree>
```

**Arguments:**

| Argument | Description        |
| -------- | ------------------ |
| `$1`     | Subtree to inspect |

**Globals:** none.

See also: [`zfsshowholds`](#zfsshowholds) for a simpler version.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Run `zfs list -rt snapshot <subtree>` to enumerate snapshots.
2. Pipe the snapshot names through `xargs zfs holds -H`.
3. Print the resulting hold tags.

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `zfslistkeys`

Lists ZFS datasets with available encryption keys (keystatus = available,
keylocation != prompt).

```bash
sudo zfslistkeys [dataset]
```

**Arguments:**

| Argument | Description                                |
| -------- | ------------------------------------------ |
| `$1`     | Optional dataset or pool to limit the scan |

**Globals:** none. If `$1` is omitted, iterates over all imported pools.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. If `$1` is supplied, scan only that dataset or pool.
2. Otherwise iterate over every imported pool.
3. List datasets whose `keystatus` is `available` and whose `keylocation` is not `prompt`.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfslockctl`

Command-line tool for inspecting and managing ZFS dataset locks.

```bash
sudo zfslockctl <command> [args]
```

**Subcommands:**

| Command   | Arguments          | Description                                        |
| --------- | ------------------ | -------------------------------------------------- |
| `list`    | `[dataset]`        | List active locks (optionally filtered by dataset) |
| `status`  | `<dataset>`        | Check lock status for a dataset                    |
| `release` | `<lock-id>`        | Force-release a lock                               |
| `cleanup` | —                  | Remove stale locks (held by dead processes)        |
| `wait`    | `<dataset> <type>` | Wait until a dataset becomes available             |

Lock types: `r` (shared read), `w` (exclusive write), `x` (exclusive destroy).

`list` prints a `CALLER` column and `status` a `Caller:` line for a lock that
records the job it was taken for. A lock records a caller when a profile run
or a GUI job started the process that holds it. See
[Lock Caller](../developer-guide/lock-manager.md#lock-caller).

`wait` polls for availability every `ZFSLOCK_WAIT_INTERVAL` seconds (default
30). Positive fractional values are accepted; invalid or non-positive values
fall back to 1 second. See
[Lock manager](../developer-guide/lock-manager.md#timing-knobs-environment-overrides) for the full knob
semantics.

**Globals:** none.

**Data structures:**

| Structure                                                      | Reference                                  |
| -------------------------------------------------------------- | ------------------------------------------ |
| [Lock files](../developer-guide/data-structures.md#lock-files) | Read from `/run/lock/zfsutilities/.locks/` |

See also: [`zfslockmanager`](modules.md#zfslockmanager).

**Called modules:**

| Module                                      | Purpose in this command                         |
| -------------------------------------------| ----------------------------------------------- |
| [zfslockmanager](modules.md#zfslockmanager)| Acquire, release, and inspect ZFS dataset locks |

**Data structures consumed / produced:**

| Structure  | Role                                                         | Reference                                                      |
| ---------- | ------------------------------------------------------------ | -------------------------------------------------------------- |
| Lock files | Read from and removed under `/run/lock/zfsutilities/.locks/` | [Lock files](../developer-guide/data-structures.md#lock-files) |

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `zfsmassdelsnaps`

Mass-delete snapshots across one or more pools. This is the backend used by
the Retention tab's **Prune** button when **Ignore retention policies** is
checked; it can also be run directly from the command line.

```bash
sudo zfsmassdelsnaps <pool> [pool ...]
```

**Arguments:**

| Argument | Description            |
| -------- | ---------------------- |
| `$1 ...` | One or more pool names |

**Globals:**

| Variable                    | Role                                                                                                                        | Reference                                                                          |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `snapshot_label`            | Snapshot label that must match (required)                                                                                   | —                                                                                  |
| `includes[]`                | Optional dataset include filters                                                                                            | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `excludes[]`                | Optional dataset exclude filters                                                                                            | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `startwith`                 | Optional dataset start-with filter                                                                                          | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `endwith`                   | Optional dataset end-with filter                                                                                            | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `snapshot_has`              | Optional substring that must appear in the full snapshot name                                                               | —                                                                                  |
| `ignore_retention_policies` | `'Y'` = delete all matching snapshots regardless of retention policy                                                        | —                                                                                  |
| `releaseholds`              | `'Y'` = release holds before deletion (ignore mode only)                                                                    | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `dryrun`                    | `'Y'` = report without deleting                                                                                             | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `autoproceed`               | `'Y'` = skip per-snapshot hold-release prompts (ignore mode) and approval prompts in underlying `zfscleanup` (respect mode) | [Execution Control](../developer-guide/global-variables.md#execution-control)      |

**Modes:**

- **Ignore retention policies** (`ignore_retention_policies='Y'`) — Lists every
  snapshot whose label matches `snapshot_label` and any include/exclude/startwith/endwith
  filters, optionally filtered by `snapshot_has`. The list is followed by an
  estimate of the disk space that would be freed (sum of each snapshot's `used`
  property). After approval, each snapshot is destroyed with
  `zfsdelsnap ... nocheckagainst`, bypassing the usual `zfscheckagainst` safety
  check. This mode is dangerous: it can delete the last common snapshot needed
  for an incremental backup. Holds are released automatically when
  `releaseholds='Y'` is set, without a prompt per snapshot.
- **Respect retention policies** (`ignore_retention_policies='N'`, the default) —
  Runs `zfscleanup` in dry-run mode for each pool, parses the candidate list,
  prints a space estimate, asks for approval, then runs `zfscleanup` for real.
  Because the preview runs the deletion-time safety gates read-only (via
  `zfsretain`'s `_delsnap_preview_gate`), a snapshot those gates would keep —
  last remaining common snapshot, offline counterpart pool, holds, clone
  dependents — is already excluded from the parsed candidate list, so the
  approval list matches what the real run deletes. This is equivalent to a
  normal prune, just batched across the selected pools.

In both modes, **Dry Run** lists the affected snapshots and the estimated space
without deleting them.

**Called modules:**

| Module                                        | Purpose in this command                    |
| ---------------------------------------------| ------------------------------------------ |
| [zfsbuildfsarray](modules.md#zfsbuildfsarray)| Build the per-pool dataset list            |
| [zfsdelsnap](modules.md#zfsdelsnap)| Delete individual snapshots in ignore mode |
| [zfscleanup](commands.md#zfscleanup)| Apply retention policy in respect mode     |

**Return codes:**

| Code | Meaning                                                        |
| ---- | -------------------------------------------------------------- |
| `0`  | Completed successfully, was cancelled, or no snapshots matched |
| `8`  | Fatal error (no pool or no label specified)                    |

---

### `zfs-migrate-send`

One-shot replication copy for the Migrate Pool data-transfer steps (see the
[GTK GUI Migrate](../user-guide/gtk-gui.md#migrate-pool) reference, Whole pool scope). Sends
one pre-created migration snapshot as a single `zfs send -Rw` stream and
receives it with `zfs receive -u -F -s -v`, resuming from a receive resume
token when the destination already has one. `-v` logs each dataset as it is
received so progress through the tree is visible in the session log. The
Python GUI invokes it through a `bash -c` wrapper built by
`build_migration_send_receive_command()`. The destination pool must already
exist — the wizard creates it in a separate `zpool create` step before the
first receive; this script never creates pools or datasets itself.

```bash
sourcefs=temp/proxmox destfs=temp_mig/proxmox snapname=migrate-… \
    transfer_rate_limit=100m zfs-migrate-send
```

With `$fromsnap` set (the cutover catch-up path), the send is incremental
instead: `zfs send -Rw -I <source>@<fromsnap> <source>@<snapname>`
replicates everything between the two snapshots, so the destination only
receives the writes made while the initial copy ran. The size estimate uses
the incremental pair (`zfs send -nPRw -I`) as well.

**Arguments:** none (variables are assigned by the caller).

**Globals:**

| Variable         | Role                                                    |
| ---------------- | ------------------------------------------------------- |
| `$sourcefs`      | Source dataset (required)                               |
| `$destfs`        | Destination dataset (required)                          |
| `$snapname`      | Bare migration snapshot name, no leading `@` (required) |
| `$fromsnap`      | Optional bare earlier snapshot to send incrementally    |
|                  | from (`-Rw -I`); empty = full `-Rw` replication         |
| `$transfer_rate_limit` | Optional rate limit (e.g. `100m`); empty = unlimited  |
| `$resume_live_receive_wait_seconds` | How long to wait for a receive already writing the destination when it refuses the resume; `0` = do not wait. Default 120 |
| `$resume_live_receive_poll_seconds` | Pause between the checks of that wait. Default 5 |

**Behavior:**

- If the destination dataset exists and has a `receive_resume_token`, the
  token is validated (`zfs send -nP -t`). Valid → the remaining byte count is
  logged and the transfer resumes with `zfs send -t <token> | pv | zfs
  receive -v <dest>` (verbose, but no `-u`/`-F`/`-s` — the token encodes the
  destination state). Stale (`transfer_resume_token_stale`) or unexpectedly
  invalid → the token is aborted with `zfs receive -A` and a fresh send runs.
- A resume that ZFS refuses to start is classified by the receive's own error
  text. A receive still writing the destination is waited for
  (`$resume_live_receive_wait_seconds`, at most twice), and the resume is
  attempted again when it ends. When it keeps running, the script exits 8 and
  keeps the token. A token the destination cannot resume from is discarded
  (`zfs receive -A`), and the fresh send below takes over. A discard that
  fails is logged as a WARN, and the fresh send below decides the outcome.
  Any other failure keeps the token and exits 8.
- Fresh send: stream-size estimate (`zfs send -nPRw` without `$fromsnap`,
  `zfs send -nPRw -I <source>@<fromsnap> <source>@<snapname>` with it; WARN
  and continue when unavailable), destination free-space WARN check (never
  aborts), then `zfs send -Rw <source>@<snap> | pv … | zfs receive -u -F -s
  -v <dest>` — or `zfs send -Rw -I <source>@<fromsnap> <source>@<snap> |
  pv … | zfs receive -u -F -s -v <dest>` on the catch-up path.
- `pv` appears in the pipeline when stderr is a terminal or the GUI runner
  captures output (`ZFSUTILITIES_LOG_INHERIT=Y`); a rate limit adds the
  `lib/pace_stream.py` pacer stage between send and pv (headless runs pace
  with no pv at all).
- No locking: the migration executor already holds a pool write lock for the
  whole run.

**Called modules:**

| Module                                       | Purpose in this command                                    |
| --------------------------------------------| ---------------------------------------------------------- |
| [bashinit](modules.md#bashinit)| Logging and `$mydir` initialization                        |
| [rootcheck](modules.md#rootcheck)| Verify root privileges                                     |
| [transfer-lib.sh](modules.md#transfer-libsh)| Shared resume-token, pv, pipeline, and space-check helpers |

**Return codes:**

| Code | Meaning                                                                       |
| ---- | ----------------------------------------------------------------------------- |
| `0`  | Transfer (or resume) completed successfully                                   |
| `8`  | Transfer failed, or a receive still writing the destination outlasted the wait — re-run the calling operation (`$restart_hint`: Migrate Pool from the wizard, sever-vm-clone for severance) to resume from the receive resume token |

---

### `zfs-migrate-dataset`

Dataset-scope engine for the Migrate dialog (see the
[GTK GUI Migrate](../user-guide/gtk-gui.md#selected-datasets) reference,
Selected datasets scope). It rewrites one dataset — a volume or a
filesystem — so a dataset profile applies to the data itself. `zfs set`
governs future writes only, `zfs send`/`receive` carries existing blocks
unchanged, and `zfs rewrite` keeps every block's size. Putting existing
data into a new `volblocksize` or `recordsize` therefore means a freshly
created dataset plus a copy. The Python GUI invokes it through a `bash -c`
wrapper built by `build_dataset_migrate_command()`; each action runs as its
own step and takes its own dataset locks.

```bash
sourcefs=tank/proxmox/vm-100-disk-0 destfs=tank/proxmox/vm-100-disk-0-migrating \
    snapname=migrate-… migrate_action=build blocksize=64K zfs-migrate-dataset
```

**Actions (`$migrate_action`):**

| Action     | What it does                                                                                                                                                                                                                                                      |
| ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `build`    | Snapshot the source, create the copy with the profile applied (target block size, replayed local properties, profile properties), copy, and verify. Nothing destructive runs. A volume is device-copied from the snapshot device and sha256-verified; a filesystem is copied file by file from its `.zfs/snapshot` directory and checksum-verified. |
| `swap`     | In place: replace the original with the verified copy. The original is destroyed or renamed to the kept name.                                                                                                                                                    |
| `rebuild`  | Via a holding pool: remove the original, send the verified staging copy back into the freed space, and clean up.                                                                                                                                                  |
| `discard`  | Remove the copy and the migration snapshot. The original is untouched, and a swap that stopped after taking it out of service is undone (the LUN is re-exported, the filesystem remounted). Refused once the original was removed.                             |
| `rollback` | Put a kept pre-migrate copy back under the original name and remove the rewrite.                                                                                                                                                                                  |

Two routes fit the copy. **In place** builds the replacement beside the
original in the same pool, which needs room for both. **Via a holding pool**
builds the staging copy on another pool; once that copy is verified, the
original is removed and the staging copy returns by a normal, resumable
`zfs send | zfs receive`. The pre-migrate copy (`$old_policy`) is discarded
after the swap or kept: in place it is renamed to `<dataset>-replaced`; via
a holding pool the original is first replicated to
`<holding>/migrate_<pool>_datasets/<dataset path>-replaced`, snapshots
included.

**Temporary mounts of the file copy.** A filesystem is copied from its
snapshot through the source's `.zfs/snapshot` directory. The engine mounts
the source for the copy when it was not mounted, and it mounts the copy at
a temporary directory while `rsync` delivers into it. Each mount goes away
when its step ends. A refused unmount leaves the dataset mounted and logs a
WARN that carries `zfs unmount`'s own error and names the Datasets page.
The copy's temporary directory is removed with `rmdir` after the unmount,
never while the copy is still mounted there.

Before any teardown the engine writes a state file for the dataset under
`ZFSUTILITIES_STATE_DIR/migrate-dataset/`. It records the phase — `building`,
`staged`, `tearing_down`, `source_removed`, `swapped` — and a migration that
stopped resumes from it when the dialog's Migrate action runs again:

- **Finish** is possible from the `staged` phase on. A copy still being
  built is not verified and can only be discarded.
- A copy-back from a holding pool that was interrupted leaves an incomplete
  dataset carrying a receive resume token; the re-run resumes that receive.
  Once the copy-back is complete only the finishing steps remain, and the
  re-run sends no data again.
- **Discard** is possible only while the original dataset is intact, and
  only when a complete copy would remain. Once the original was removed the
  copy is the data, and the ways on are Finish or Roll back.
- **Roll back** needs a kept pre-migrate copy.

A rewrite carries no snapshot history: snapshots survive only on a kept
pre-migrate copy. Encrypted datasets are supported — the copy is created
encrypted, so a device copy writes ciphertext as it lands. A build judges
the room for a copy by its data (or its reservation when that is larger)
plus ten percent headroom, the same margin the dialog judges by.

**Arguments:** none (variables are assigned by the caller).

**Globals:**

| Variable                | Role                                                                                     |
| ----------------------- | ---------------------------------------------------------------------------------------- |
| `$sourcefs`             | Dataset to migrate (required; a volume or filesystem without children)                   |
| `$migrate_action`       | One of the actions above (required)                                                      |
| `$destfs`               | The replacement (`<sourcefs>-migrating`) or the staging copy on the holding pool         |
| `$snapname`             | Bare migration snapshot name, no leading `@` (required)                                  |
| `$blocksize`            | Target `volblocksize` or `recordsize` a build writes (required for `build`)              |
| `$profile_props`        | Space-separated `property=value` words applied to the copy before its data is written     |
| `$old_policy`           | `discard` (default) or `keep` — what happens to the pre-migrate copy                    |
| `$keptfs`               | Where the pre-migrate copy ends under `keep`                                             |
| `$holding_pool`         | Empty = in place; otherwise the holding pool name                                        |
| `$transfer_rate_limit`  | Optional rate limit (e.g. `100m`); empty = unlimited                                     |
| `$restart_hint`         | Operation named in the copy-back's remediation text                                      |
| `$discard_kept`         | `discard` only: `Y` also removes the kept copy                                           |

**Return codes:**

| Code | Meaning                                                                                                   |
| ---- | --------------------------------------------------------------------------------------------------------- |
| `0`  | Action completed successfully                                                                             |
| `1`  | Refused or failed; nothing destructive ran (the copy, when one exists, is left for the recovery dialog)    |
| `2`  | Stopped mid-swap; the state file is kept — re-run the dialog's Migrate action to finish, discard, or roll back |

---

### `zfsmount`

Mounts or unmounts all filesystems in a subtree.

```bash
sudo zfsmount <mount|unmount> <subtree>
```

**Arguments:**

| Argument | Description          |
| -------- | -------------------- |
| `$1`     | `mount` or `unmount` |
| `$2`     | Subtree to process   |

**Globals:**

| Variable       | Role                            | Reference                                                                     |
| -------------- | ------------------------------- | ----------------------------------------------------------------------------- |
| `$autoproceed` | `'Y'` = skip per-dataset prompt | [Execution Control](../developer-guide/global-variables.md#execution-control) |

When mounting: targets unmounted (`mounted=no`) filesystems.
When unmounting: targets mounted filesystems and volumes.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Build a list of filesystems (or volumes) in the subtree via `zfs list`.
2. For `mount`, target datasets with `mounted=no`.
3. For `unmount`, target datasets with `mounted=yes` and volumes.

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `zfsmountsnapshot`

Example transcript showing how to browse ZFS snapshots through a dataset's `.zfs/snapshot` directory. This file is **not an executable command**; it is included as documentation.

```bash
cat /usr/local/lib/zfsutilities/current/bin/zfsmountsnapshot
```

**Arguments:** none.

**Globals:** none.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:** not applicable.

---

### `zfsreadthru`

Reads all snapshots in a dataset tree, forcing ZFS to verify every block.
Useful for locating unrecovered data errors when `zpool status -v` is
uninformative. Both read passes are paced at the dataset's pool's
per-enclosure cap when one is configured (resolved once per run through
[`enclosure_rate.py`](modules.md#enclosure_ratepy); fail-open — a resolver
failure WARNs and reads unpaced).

```bash
sudo zfsreadthru <dataset> [overrides] [first-snapshot] [last-snapshot]
```

**Arguments:**

| Argument | Description                                                     |
| -------- | --------------------------------------------------------------- |
| `$1`     | Head of tree to read (required)                                 |
| `$2`     | Override string (see [`zfsoverrides`](modules.md#zfsoverrides)) |
| `$3`     | First snapshot to read (default: oldest)                        |
| `$4`     | Last snapshot to read (default: newest)                         |

**Globals:**

| Variable                                                     | Role                           | Reference                                                                          |
| ------------------------------------------------------------ | ------------------------------ | ---------------------------------------------------------------------------------- |
| `$includes`, `$excludes`, `$startwith`, `$endwith`, `$depth` | Forwarded to `zfsbuildfsarray` | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |

**Called modules:**

| Module                                        | Purpose in this command                |
| ---------------------------------------------| -------------------------------------- |
| [zfsbuildfsarray](modules.md#zfsbuildfsarray)| Build ordered snapshot list            |
| [zfsoverrides](modules.md#zfsoverrides)| Apply command-line parameter overrides |

**Data structures consumed / produced:**

| Structure                  | Role                          | Reference                                                            |
| -------------------------- | ----------------------------- | -------------------------------------------------------------------- |
| `$fsarray` / `$fsarraylen` | Snapshots ordered by creation | [$fsarray](../developer-guide/data-structures.md#fsarray-fsarraylen) |

**Internal flow:**

1. Set `buildfsarraytype='snapshot'` and `sortby='creation'`.
2. Build `fsarray` for the requested dataset tree.
3. Determine `$firstsnap` (oldest) and `$lastsnap` (newest).
4. Part 1: full `zfs send -wc $firstsnap | pv | cat > /dev/null`.
5. Part 2: incremental `zfs send -wc -I $firstsnap $lastsnap | pv | cat > /dev/null`.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfsrecurse`

Runs any ZFS command recursively over a dataset tree. **Work in progress —
exits immediately with an error message if run.**

**Called modules:** (intended) `zfsbuildfsarray`.

**Data structures consumed / produced:** none — script is a stub.

**Internal flow:**

Exits immediately with an error message. The intended implementation would build a dataset list with `zfsbuildfsarray` and run the supplied ZFS command for each dataset.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfsreplayprops`

Replays captured [property manifests](../user-guide/restore.md#what-a-restore-preserves)
onto restored datasets: each dataset's locally-set properties, recorded next
to the backup when its transfer verified, are re-applied with `zfs set` so
the restore wears the source's settings instead of the destination's
inherited defaults. Callable and sourceable (the `zfssend` pattern):
`zfsrestore` and the GUI restore payload call its `replayprops_datasets`
entry with the fsarray they already built.

```bash
sudo zfsreplayprops [overrides]
```

**Arguments:**

| Argument | Description                                    |
| -------- | ---------------------------------------------- |
| `$1`     | Optional override string (zfsrestore's shape) |

**Overrides:**

| Override                     | Role                                                |
| ---------------------------- | --------------------------------------------------- |
| `$restoresourcefs`           | Backup-copy subtree to replay (required)            |
| `$sourcefsremovequalifiers`  | Leading qualifiers to strip (`0` default)           |
| `$destfs`                    | Pool/subpool to prepend after stripping (required) |
| `$depth`, `$label`, `$includes`, `$excludes`, `$startwith`, `$endwith` | Dataset selection for the backup-copy walk |

The lookup uses the mirrored-chain shape every fleet chain has: the
manifest store is the backup copy's first two components plus
`zfsutilities-manifests`, and the dataset key is the name minus its first
component. The exact generation is the backup copy's newest snapshot; a
miss falls back to the newest available manifest for that dataset with a
WARN, and no manifest at all (pre-feature backups) WARNs and leaves the
inherited defaults. `keylocation` is set and then loaded best-effort —
non-interactively, and only for `file://` locations. Every failure is a
WARN; a replay problem never fails a restore.

**Called modules:**

| Module                                                              | Purpose in this command                                        |
| ------------------------------------------------------------------- | -------------------------------------------------------------- |
| [zfsbuildfsarray](modules.md#zfsbuildfsarray)| Build the backup-copy dataset list from `$restoresourcefs`      |
| [zfsoverrides](modules.md#zfsoverrides)| Apply the override string                                       |
| [zfsremoveleadingqualifiers](modules.md#zfsremoveleadingqualifiers)| Map each backup copy to its restored destination               |
| [property-manifest-lib.sh](modules.md#property-manifest-libsh)| Manifest lookup, verification, and the `zfs set` replay         |

**Return codes:**

| Code     | Meaning                                                      |
| -------- | ------------------------------------------------------------ |
| `0`      | Completed (individual failures are WARNs, never exit codes). |
| `8`      | `$restoresourcefs` or `$destfs` missing.                      |

---

### `zfsrestore`

Interactive two-step full dataset restore. Configured by editing variables
inside the script.

```bash
sudo zfsrestore [overrides]
```

**Arguments:**

| Argument | Description                                                                       |
| -------- | --------------------------------------------------------------------------------- |
| `$1`     | Optional override string applied before the restore                               |
| `$2`     | Optional additional override string (legacy Part 2 overrides, applied after `$1`) |

**In-script variables** (edit before running):

| Variable                    | Role                                                                      | Reference                                                                          |
| --------------------------- | ------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `$restoresourcefs`          | Source dataset (backup location)                                          | —                                                                                  |
| `$sourcefsremovequalifiers` | Leading qualifiers to strip                                               | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$destfs`                   | Pool/subpool to prepend after stripping leading qualifiers.               | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$label`                    | Snapshot label to restore                                                 | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$depth`                    | Recursion depth (`''` = full subtree, `0` = named dataset only)           | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$includes`, `$excludes`    | Dataset filters                                                           | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$nextsnap`                 | Snapshot name limit (optional; `'notneeded'` to look up newest on source) | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$property_manifest`        | Set to `'N'`: restore targets must not grow manifest stores; replaying captured manifests is a separate step | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$replay_properties`        | `'Y'` (default) replays each restored dataset's captured property manifest after the transfer; `'N'` skips | [`zfsreplayprops`](#zfsreplayprops)                                                |
| `$dointermediates`          | `'Y'` (set by the script) sends every snapshot; override with `'N'` to restore only the newest | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |

The restore sends the oldest source snapshot as a full stream, then sends
an incremental stream with intermediates to catch up to the newest source
snapshot. Both steps are performed inside a single `zfs-send-receive`
invocation. By default the dataset list is built with unlimited recursion,
so the named dataset and all of its descendants are restored. Set `depth=0`
to restore only the named dataset. Destination hold tags are preserved by
`zfs-send-receive` itself during the full copy (`$preserve_target_holds`,
default `'Y'`). Property-manifest capture is deliberately off here
(`$property_manifest='N'`): the restore destination should receive only
what was asked for. The captured manifests are instead replayed onto the
restored datasets by [`zfsreplayprops`](#zfsreplayprops) after the
transfer (`$replay_properties`, default `'Y'`).

**Called modules:**

| Module                                                              | Purpose in this command                                                     |
| -------------------------------------------------------------------| --------------------------------------------------------------------------- |
| [zfssnapbuild](modules.md#zfssnapbuild)| Inhibited (`$nextsnap='notneeded'`)                                         |
| [zfs-send-receive](modules.md#zfs-send-receive)| Perform full then incremental copy, preserving destination holds            |
| [zfsoverrides](modules.md#zfsoverrides)| Apply override string(s)                                                    |
| [zfsremoveleadingqualifiers](modules.md#zfsremoveleadingqualifiers)| Strip leading qualifiers when building destination zvol paths               |
| [`zfsreplayprops`](#zfsreplayprops)| Replay captured property manifests onto the restored datasets (after the send-receive, before the iSCSI helper) |
| [`ensure-restored-vm-iscsi`](#ensure-restored-vm-iscsi) (two-node)| Re-export restored VM disk zvols as iSCSI LUNs after the final send-receive |

**Data structures consumed / produced:**

| Structure   | Role                                                               | Reference                                                           |
| ----------- | ------------------------------------------------------------------ | ------------------------------------------------------------------- |
| `$nextsnap` | Set to `'notneeded'` so `zfs-send-receive` uses existing snapshots | [$nextsnap](../developer-guide/global-variables.md#zfs-sendreceive) |

**Internal flow:**

1. Apply overrides from `$1` and `$2`.
2. Set full-copy parameters (`doincrementals='N'`, `dointermediates='Y'`,
   `force='Y'`, `releaseholds='Y'`, `releaseholds_tags=('offsite-*')`,
   `commsnap_mostrecent='OLDEST'`).
3. Call `send-receive` once. `zfs-send-receive` performs the full copy of the
   oldest snapshot and the incremental catch-up to the target internally —
   including preservation of destination hold tags.
4. Replay property manifests (`zfsreplayprops`'s `replayprops_datasets`
   with the fsarray `zfs-send-receive` built) unless
   `$replay_properties='N'`. Fail-open: WARNs never fail the restore.
5. In two-node mode, call `ensure-restored-vm-iscsi` after the replay
   to recreate missing iSCSI LUNs for restored VM disk zvols.  EFI disks are matched
   to the `efidisk0:` entry by their 4 MiB size, independent of the zvol disk number.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfsrestoresendstream`

Restores a ZFS dataset from a send stream saved to disk (a `.zfssendstream`
file). Configured by editing variables inside the script.

**Arguments:** none (in-script variables).

**In-script variables:**

| Variable     | Role                                              |
| ------------ | ------------------------------------------------- |
| `$vm`        | Proxmox VM ID string (e.g., `vm-205`)             |
| `$vmname`    | VM name (used to construct source directory path) |
| `$destfs`    | Destination dataset                               |
| `$sourcedir` | Directory containing the `.zfssendstream` files   |

**Globals:**

| Variable       | Role                                       | Reference                                                                     |
| -------------- | ------------------------------------------ | ----------------------------------------------------------------------------- |
| `$force`       | `'Y'` = destroy destination before receive | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$autoproceed` | `'Y'` = skip confirmations                 | [Execution Control](../developer-guide/global-variables.md#execution-control) |

**Called modules:**

| Module                                                              | Purpose in this command                                        |
| ------------------------------------------------------------------- | -------------------------------------------------------------- |
| [property-manifest-lib.sh](modules.md#property-manifest-libsh)| Replay a `.props` sibling onto the received dataset, when present |

**Data structures consumed / produced:** none.

**Internal flow:**

1. Locate `.zfssendstream` files matching `$filepattern` in `$sourcedir`.
2. Resolve the destination pool's per-enclosure rate cap once for the run
   (fail-open: a resolver failure WARNs and restores unpaced).
3. Optionally destroy the destination if `$force='Y'`.
4. Pipe each stream through `pv` and (when a cap resolved) the
   [`pace_stream.py`](modules.md#pace_streampy) pacer into `zfs receive`.
5. After each receive, replay a `<name>.props` sibling when one sits next
   to the `.zfssendstream` file (consumption support only — no in-tree
   producer writes these). Same manifest format and WARN-only contract as
   the engine-captured manifests.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfsresume`

Resumes an interrupted ZFS receive that has a `receive_resume_token`.

```bash
sudo zfsresume <destination-dataset>
```

**Arguments:**

| Argument | Description                                           |
| -------- | ----------------------------------------------------- |
| `$1`     | Destination dataset carrying a `receive_resume_token` |

**Globals:** none.

Retrieves the resume token, validates it, and either reports that the token
is stale (and clears it with `zfs receive -A`) or that it seems valid; a
probe failure that matches no stale pattern and decodes no contents is
reported as an unexpected error. This
command is token validation only — it runs no transfer pipeline and
therefore has no rate pacing of its own; the actual resumed transfer is
performed (and paced, activity limit and enclosure caps alike) by the
send/receive engines that own the token.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Validate that `$1` names a dataset.
2. Extract the `receive_resume_token` from the destination dataset.
3. Run `zfs send -nP -t <token>` to validate the token; the dry-run's exit status is stack-dependent, so decoded contents are the validity signal.
4. If validation fails with `no longer exists`, `@--head--`, or `Invalid argument`, clear the stale token with `zfs receive -A`.
5. Otherwise report that the token appears valid when contents were decoded, or an unexpected error when the probe failed without contents.

**Return codes:**

| Code | Meaning                                             |
| ---- | --------------------------------------------------- |
| `0`  | Token validated or cleared.                         |
| `8`  | Missing dataset argument or token retrieval failed. |

---

### `zfsscruball`

Scrubs all known ZFS pools. Supports pause and resume.

```bash
sudo zfsscruball [start|pause|resume]
```

**Arguments:**

| Argument | Default | Description                                                  |
| -------- | ------- | ------------------------------------------------------------ |
| `$1`     | `start` | `start` / `pause` / `resume`, or a space-separated pool list |

**Globals:**

| Variable                                        | Role                                      |
| ----------------------------------------------- | ----------------------------------------- |
| `STATEFILE` / `ZFSUTILITIES_SCRUBALL_STATEFILE` | Override the pause/resume state file path |

State is tracked in `/run/zfsutilities/zfsscruball.state` during a run.

**Called modules:**

| Module                                              | Purpose in this command                           |
| ---------------------------------------------------| ------------------------------------------------- |
| [zfsoverrides](modules.md#zfsoverrides)| Apply command-line parameter overrides            |
| [zfsfindoffsitepool](modules.md#zfsfindoffsitepool)| Include the online offsite pool in the scrub list |

**Data structures consumed / produced:**

| Structure                             | Role                                 | Reference                                                                        |
| ------------------------------------- | ------------------------------------ | -------------------------------------------------------------------------------- |
| `/run/zfsutilities/zfsscruball.state` | Tracks completed pools during resume | [scrub state file](../developer-guide/data-structures.md#zfsscruball-state-file) |

**Internal flow:**

1. Parse mode (`start`, `pause`, `resume`) or an explicit pool list.
2. **start**: clear state file, build pool list from `zpool list` plus offsite pool, run up to `$parallel` scrubs concurrently.
3. **pause**: run `zpool scrub -p` on every pool with a scrub in progress.
4. **resume**: load completed pools from state file, prioritize paused scrubs, then scrub remaining pools while skipping completed ones.

**Return codes:**

| Code | Meaning       |
| ---- | ------------- |
| `0`  | Mode handled. |

---

### `zfssend`

Snapshots and copies a dataset. Configured by editing variables inside the
script. Primarily used for ad-hoc sends during development and testing.

**Arguments:** none (in-script variables).

**In-script variables:**

| Variable          | Role                                   | Reference                                                                     |
| ----------------- | -------------------------------------- | ----------------------------------------------------------------------------- |
| `$sourcefs`       | Source dataset                         | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)        |
| `$destfs`         | Destination pool                       | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)        |
| `$doincrementals` | `'Y'` = incremental, `'N'` = full copy | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)        |
| `$dointermediates` | `'N'` (set by the script): intermediate snapshots are skipped, so a full copy sends only the newest snapshot whose label matches `nextsnap` | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)    |
| `$autoproceed`    | `'Y'` = no prompts                     | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$property_manifest` | Engine default `'Y'`: captures each transferred dataset's local properties next to the backup (set `'N'` to skip) | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)    |

**Called modules:**

| Module                                          | Purpose in this command                |
| -----------------------------------------------| -------------------------------------- |
| [zfssnapbuild](modules.md#zfssnapbuild)| Generate the snapshot name to send     |
| [zfs-send-receive](modules.md#zfs-send-receive)| Perform the actual copy                |
| [zfsoverrides](modules.md#zfsoverrides)| Apply command-line parameter overrides |

**Data structures consumed / produced:**

| Structure   | Role                             | Reference                                                           |
| ----------- | -------------------------------- | ------------------------------------------------------------------- |
| `$nextsnap` | New snapshot created before send | [$nextsnap](../developer-guide/global-variables.md#zfs-sendreceive) |

**Internal flow:**

1. Generate `$nextsnap` via `zfssnapbuild`.
2. Apply overrides from `$1`.
3. Call `send-receive` to copy `$sourcefs` to `$destfs`.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfssendoffsite`

Copies datasets to the currently-online offsite pool.
Runs multiple steps depending on configuration.

```bash
sudo zfssendoffsite [overrides]
```

**Arguments:**

| Argument | Description                                                              |
| -------- | ------------------------------------------------------------------------ |
| `$1`     | Optional override string (see [`zfsoverrides`](modules.md#zfsoverrides)) |

**In-script defaults (overridable):**

| Variable     | Default | Purpose                                      |
| ------------ | ------- | -------------------------------------------- |
| `step1`      | `'Y'`   | Copy `temp` → offsite                        |
| `step2`      | `'Y'`   | Copy `threeamigos` → `fivebays`              |
| `step3`      | `'Y'`   | Copy `NVME1` → `fivebays`                    |
| `step4`      | `'Y'`   | Copy `fivebays` → offsite                    |
| `applyholds` | `'Y'`   | Apply `offsite-<pool>` holds after each step |

**Globals:**

| Variable                            | Role                               | Reference                                                                     |
| ----------------------------------- | ---------------------------------- | ----------------------------------------------------------------------------- |
| `$autoproceed`, `$dryrun`, `$force` | Forwarded to `zfs-send-receive`    | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$label`                            | Set to `offsite` for this workflow | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)        |
| `$property_manifest`                | Engine default `'Y'` for steps 1–3 (the capture points); step 4 sets `'N'` and instead includes the `zfsutilities-manifests` datasets so the captured manifests travel onward as ordinary datasets | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)        |

| Step | Source        | Destination |
| ---- | ------------- | ----------- |
| 1    | `temp`        | `<offsite>` |
| 2    | `threeamigos` | `fivebays`  |
| 3    | `NVME1`       | `fivebays`  |
| 4    | `fivebays`    | `<offsite>` |

After each step, applies named holds to source and destination snapshots to help
prevent accidental deletion. A snapshot is held only when the other pool has it
too ([zfshold](modules.md#zfshold)'s counterpart argument), so the holds cover
exactly what the step copied.

When `$dryrun='Y'`, send/receive is simulated and no holds are applied: the
script logs the holds it would add.

```bash
sudo zfssendoffsite "dryrun='Y'"
```

**Called modules:**

| Module                                              | Purpose in this command                      |
| ---------------------------------------------------| -------------------------------------------- |
| [zfshold](modules.md#zfshold)| Apply source/destination snapshot holds      |
| [zfs-send-receive](modules.md#zfs-send-receive)| Copy datasets across the backup chain        |
| [zfssnapbuild](modules.md#zfssnapbuild)| Generate the shared `@offsite` snapshot name |
| [zfsoverrides](modules.md#zfsoverrides)| Apply command-line parameter overrides       |
| [zfsfindoffsitepool](modules.md#zfsfindoffsitepool)| Determine which offsite pool is online       |

**Data structures consumed / produced:**

| Structure                      | Role                                               | Reference                                                                   |
| ------------------------------ | -------------------------------------------------- | --------------------------------------------------------------------------- |
| `$nextsnap`                    | Shared `@offsite` snapshot name                    | [$nextsnap](../developer-guide/global-variables.md#zfs-sendreceive)         |
| `$fsarray` / `$fsarraylen`     | Datasets copied in each step, used by `applyholds` | [$fsarray](../developer-guide/data-structures.md#fsarray-fsarraylen)        |
| `/run/zfsutilities/nextsnap_*` | Persisted snapshot name for reruns                 | [snapfile](../developer-guide/data-structures.md#snapshot-name-persistence) |

**Internal flow:**

1. Set `label='@offsite'` and generate `$nextsnap`.
2. Call `findoffsitepool` to select `z22tb` or `z40tb`.
3. Apply overrides from `$1`.
4. Execute enabled steps:
   
    - Step 1: `temp` → `<offsite>`
   
    - Step 2: `threeamigos` → `fivebays` (filtered to `proxmox`)
   
    - Step 3: `NVME1` → `fivebays`
   
    - Step 4: `fivebays` → `<offsite>` (filtered to `threeamigos/proxmox` and `NVME1/proxmox`)
5. After each successful step, call `applyholds` to place `offsite-<pool>` holds on source and destination snapshots.

**Return codes:**

| Code | Meaning                    |
| ---- | -------------------------- |
| `0`  | Completed.                 |
| `8`  | No offsite pool is online. |

---

### `zfsoffsiteretain`

Prunes `@offsite` snapshots from source pools, respecting retention policies
and protecting snapshots that offline offsite pools still need as incremental
bases.

```bash
sudo zfsoffsiteretain [overrides]
```

**Arguments:**

| Argument | Description              |
| -------- | ------------------------ |
| `$1`     | Optional override string |

**Globals:**

| Variable             | Role                                                   | Reference                                                                     |
| -------------------- | ------------------------------------------------------ | ----------------------------------------------------------------------------- |
| `$dryrun`            | `'Y'` = report only                                    | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$autoproceed`       | `'Y'` = skip prompts                                   | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$releaseholds`      | Set to `'Y'` internally when invoking `zfscleanup`     | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$releaseholds_tags` | Defaults to `('offsite-*')`; forwarded to `zfscleanup` | [Execution Control](../developer-guide/global-variables.md#execution-control) |

Dynamically discovers all online pools that contain `@offsite` snapshots,
then runs `zfscleanup` with label `offsite`, `releaseholds='Y'`, and
`releaseholds_tags=('offsite-*')` against each one. No pool names are hardcoded — any pool with offsite snapshots is
included automatically.

Safety is provided by [`zfscheckagainst`](modules.md#zfscheckagainst): when a
counterpart pool is offline, hold-tag verification determines whether
deletion is safe. Retention counts come from each pool's retention policy
(`s` bucket) in the JSON config. Supports a dry run:

```bash
sudo zfsoffsiteretain "dryrun='Y'"
```

**Called modules:**

| Module                                  | Purpose in this command                |
| ---------------------------------------| -------------------------------------- |
| [zfscleanup](commands.md#zfscleanup)| Prune `@offsite` snapshots per pool    |
| [zfsoverrides](modules.md#zfsoverrides)| Apply command-line parameter overrides |

**Data structures consumed / produced:**

| Structure               | Role                                                    | Reference                                                                                     |
| ----------------------- | ------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `$offsite_pools`        | Online pools discovered to contain `@offsite` snapshots | —                                                                                             |
| JSON config `retention` | Per-pool `s` bucket policy used by `zfscleanup`         | [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson) |

**Internal flow:**

1. Set `$releaseholds='Y'` and `$releaseholds_tags=('offsite-*')` by default.
2. Discover all online pools that contain snapshots matching `@offsite-*`.
3. For each such pool, call `cleanup '<pool>' '' 'offsite'`.
4. Offline pools are logged and skipped.

---

### `zfssendrepo`

Example script that `rsync`s the local repository to a remote host. Edit the default paths inside the script or pass them on the command line.

```bash
./zfssendrepo <host> [<source-dir> [<dest-dir>]]
```

**Arguments:**

| Argument     | Default                       | Description                      |
| ------------ | ----------------------------- | -------------------------------- |
| `host`       | —                             | Remote host to receive the rsync |
| `source-dir` | `/path/to/local/zfsutilities` | Local repository path            |
| `dest-dir`   | `/home/admin/ZFSutilities`    | Remote destination path          |

**Globals:** none.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:**

| Code     | Meaning                      |
| -------- | ---------------------------- |
| `0`      | Rsync completed successfully |
| non-zero | `rsync` exit code on failure |

---

### `zfssetarcsize`

Sets the ZFS ARC maximum size both immediately (sysfs) and persistently
(`/etc/modprobe.d/zfs.conf` + `update-initramfs`). Edit the `GiB` variable
inside the script before running.

**Arguments:** none (in-script variable).

**In-script variables:**

| Variable | Role                      |
| -------- | ------------------------- |
| `$GiB`   | ARC max size in gibibytes |

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Validate that the `GiB` variable is set.
2. Write the ARC max size in bytes to `/sys/module/zfs/parameters/zfs_arc_max`.
3. Persist the setting in `/etc/modprobe.d/zfs.conf`.
4. Run `update-initramfs` so the limit applies at boot.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfsshowbigstuff`

Shows the largest (or smallest) datasets within a pool or dataset, sorted by
multiple metrics. Also accessible from the GUI **Datasets** tab via the
**Show Big Stuff** action button.

```bash
zfsshowbigstuff <pool-or-dataset> [largest|smallest] [count]
```

**Arguments:**

| Argument | Default   | Description                |
| -------- | --------- | -------------------------- |
| `$1`     | —         | Pool or dataset to inspect |
| `$2`     | `largest` | `largest` or `smallest`    |
| `$3`     | `5`       | Number of results to show  |

**Globals:** none.

Sorts by: `used`, `usedds`, `usedsnap`, `written`, `quota`, `refer`,
`refquota`, `reservation`.

Before the sort sections, an **oldest-snapshots section** lists the
`count` oldest snapshots under the target (recursive, oldest first)
with `name`, `creation`, and `used` — the default `count` of 5 shows
the five oldest.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Run `zfs list` for the target pool or dataset.
2. List the `count` oldest snapshots under the target, oldest first.
3. For each dataset, read `used`, `usedds`, `usedsnap`, `written`, `quota`,
   `refer`, `refquota`, and `reservation`.
4. Sort by each property and report the largest or smallest datasets.

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `zfsreapplyholds`

Capture, release, and reapply ZFS snapshot holds for a dataset subtree. This is used
automatically by [`zfsrestore`](#zfsrestore),
[`zfsfullcopy`](modules.md#zfsfullcopy), and Migrate Pool (via
`build_capture_holds_command` / `build_release_holds_command` /
`build_apply_holds_command` in
[python-modules](python-modules.md#zfs_repositorypy)) to preserve snapshot holds
across a restore or migration, and can be run standalone when you need to
manage the steps yourself.

```bash
sudo zfsreapplyholds [--dry-run] --capture <dataset> [output-file]
sudo zfsreapplyholds [--dry-run] --release <dataset>
sudo zfsreapplyholds [--dry-run] --apply <dataset> [input-file]
```

**Arguments:**

| Argument    | Description                                                                     |
| ----------- | ------------------------------------------------------------------------------- |
| `--capture` | Capture all holds under `<dataset>` and write them as TSV (`snapshot<tab>tag`). |
| `--release` | Release every hold under `<dataset>` (Migrate Pool uses this after capture, before destroying the source pool — held snapshots cannot be destroyed). |
| `--apply`   | Read a TSV file and apply each hold to the named snapshot.                      |
| `--dry-run` | Log what would be done without changing holds.                                  |
| `<dataset>` | Root dataset or subtree to lock and operate on.                                 |
| `[file]`    | File to write (`--capture`) or read (`--apply`). Omit/`"-"` for stdout/stdin. Not accepted with `--release`. |

**Globals:** none.

Snapshots that no longer exist when `--apply` runs are skipped with a warning.
A tag already present on the snapshot is counted as already present rather
than failed: a restore rerun whose destructive pass was skipped by the
verified-lineage gate never removed the destination's holds, so finding them
in place is the desired end state. Existing holds on the destination are
captured before `zfsrestore` destroys it, so tags that belong to the target
(for example `offsite-<pool>` receipts) are not lost.

When sourced, this script defines `reapplyholds_capture()`,
`reapplyholds_release()`, and `reapplyholds_apply()`. Each accepts a trailing
optional **no_lock** argument (`"Y"` skips the zfslockmanager locking). Pass it
only when the caller already holds the dataset locks — the Migrate Pool
executor holds a pool write lock for the whole migration run, so its holds
steps run with no_lock `Y`; taking a second lock from a headless step would
abort on the conflict.

**Called modules:**

| Module                                      | Purpose in this command                    |
| -------------------------------------------| ------------------------------------------ |
| [zfslockmanager](modules.md#zfslockmanager)| Lock the dataset root during capture/release/apply (skipped with no_lock) |

**Data structures consumed / produced:** none.

**Internal flow:**

1. Acquire a read lock (`--capture`) or write lock (`--release`/`--apply`) on the dataset root.
2. List snapshots recursively and query `zfs holds -H` for each one.
3. For capture, write each `<snapshot><tab><tag>` pair to the output.
4. For release, run `zfs release <tag> <snapshot>` for each hold found.
5. For apply, read each TSV line and run `zfs hold <tag> <snapshot>` for existing snapshots.
6. Release the lock and report applied/released/skipped counts.

**Return codes:**

| Code     | Meaning                                                          |
| -------- | ---------------------------------------------------------------- |
| `0`      | Completed successfully (individual holds may have been skipped). |
| `8`      | Invalid arguments.                                               |
| non-zero | Lock acquisition or other failure.                               |

---

### `zfsshowholds`

Lists all snapshot holds for a dataset or subtree.

```bash
zfsshowholds <dataset>
```

**Arguments:**

| Argument | Description        |
| -------- | ------------------ |
| `$1`     | Dataset or subtree |

**Globals:** none.

Simple wrapper around `zfs list ... | xargs zfs holds`.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

Simple wrapper: `zfs list -rt snapshot <dataset> | xargs zfs holds -H`.

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `zfsshowtuneables`

Verifies that `/etc/modprobe.d/zfs.conf` is present, correctly formatted, and
embedded in the initramfs. Shows current ZFS module parameters.

```bash
zfsshowtuneables
```

**Arguments:** none.

**Globals:** none.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Verify that `/etc/modprobe.d/zfs.conf` exists and is non-empty.
2. Confirm the file is embedded in the initramfs.
3. Display current ZFS module parameters from `/sys/module/zfs/parameters/`.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfsshowzpooldevices`

Lists the physical devices in a ZFS pool with vendor, model, size, and serial
number.

```bash
sudo zfsshowzpooldevices <pool>
```

**Arguments:**

| Argument | Description |
| -------- | ----------- |
| `$1`     | Pool name   |

**Globals:** none.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. Validate that `$1` names an imported pool.
2. Run `zpool status -LPs <pool>` to list physical devices.
3. Print vendor, model, size, and serial number for each device.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfsstatus`

Auto-refreshing ZFS status display (pool list + pool status). Refreshes
every 60 seconds. Implemented as a one-liner that calls `bin/watchall`.

```bash
zfsstatus
```

**Arguments:** none.

**Globals:** none.

**Called modules:**

| Script| Purpose                           |
| --------------| --------------------------------- |
| [watchall](commands.md#watchall)| Auto-refresh pool list and status |

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `zfsunmount`

Unmounts all filesystems in a subtree.

```bash
zfsunmount <subtree>
```

**Arguments:**

| Argument | Description        |
| -------- | ------------------ |
| `$1`     | Subtree to unmount |

**Globals:** none.

Simpler than `zfsmount unmount` — no interactivity.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

1. List filesystems under the given subtree with `zfs list`.
2. Run `zfs unmount` on each mounted filesystem.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfswipe`

Wipes disk labels and signatures from an **inactive** disk so it can be
reused as a pool device. This is the script behind the Disks page **Wipe
Labels…** action; it can also be run standalone. A device qualifies as
inactive only when neither it, nor any partition of its backing disk, is a
member of an imported pool, and nothing on the backing disk is mounted or in
use as swap — the boot disk can never be wiped by mistake.

The wipe uses a fallback ladder that stops as soon as the device probes
clean (`wipefs` signature listing):

1. `zpool labelclear -f` on the device and each of its partitions — removes
   ZFS labels and persistent-L2ARC headers only.
2. `wipefs -a` — removes every visible signature including the partition
   table and tells the kernel.
3. `dd` — zeroes the first and last 1 MiB of the device and of each
   partition (512-byte-accurate tail offsets). This is blind: it destroys
   whatever sits in those ranges. Not a secure erase — data between the
   wiped ranges survives.

After whichever step did the wiping, Linux is told the device changed: the
partition table is re-read (`partprobe`, else `blockdev --rereadpt`) so
stale partition nodes drop, then a uevent is triggered and udev settles so
`/dev/disk/by-id` and `lsblk`'s udev-backed columns reflect the clean device
before the script exits. A failed `dd` triggers the same best-effort
notification — earlier steps may already have erased signatures, so the
kernel should re-read the device even though the wipe failed.

```bash
sudo zfswipe <device> [--confirmed]
```

**Arguments:**

| Argument      | Description                                                                                          |
| ------------- | ---------------------------------------------------------------------------------------------------- |
| `$1`          | Device path (`/dev/sdb`, `/dev/nvme0n1p2`, `/dev/disk/by-id/...`)                                    |
| `--confirmed` | Skip the interactive typed confirmation (the GUI passes this after collecting its own typed dialog) |

**Globals:** none.

**Prerequisites:** `zpool` must be available (the inactivity check depends
on it). `wipefs` and the notification tools (`partprobe`, `blockdev`,
`udevadm`) are probed at runtime; missing ones degrade the wipe, never
abort it — `dd` always works, and a failed partition-table re-read is a
WARN, not a failure.

Prompts for the device name to be typed exactly before wiping, unless
`--confirmed` is given.

**Called modules:** [rootcheck](modules.md#rootcheck).

**Data structures consumed / produced:** none.

**Internal flow:**

1. Resolve the device, verify it is a block device, and verify root.
2. Refuse when the backing disk is not inactive (pool-membership scan over
   `zpool status`, mount/swap scan over `lsblk`).
3. Log the wipe plan, collect the typed confirmation, and short-circuit
   when no signatures are detectable.
4. Run the ladder with a re-probe after each step; after whichever step
   wipes, re-read the partition table and settle udev so the system sees
   the clean device.

**Return codes:**

| Code | Meaning                                                   |
| ---- | --------------------------------------------------------- |
| `0`  | Device verified clean (or nothing to do / cancelled).     |
| `8`  | Refused (not inactive, bad arguments) or the wipe failed. |

---

### `zfswatcharc`

Monitors ZFS ARC statistics with hit rates and throughput, updated at a
configurable interval.

```bash
zfswatcharc [interval-seconds]
```

**Arguments:**

| Argument | Default | Description                 |
| -------- | ------- | --------------------------- |
| `$1`     | `2`     | Refresh interval in seconds |

**Globals:** none.

Displays ARC size, target, hit rate, miss rate, and hits/misses per second.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow:**

Reads `/proc/spl/kstat/zfs/arcstats` at the configured interval and prints ARC size, target, hit rate, miss rate, and hits/misses per second.

**Return codes:**

| Code | Meaning                 |
| ---- | ----------------------- |
| `0`  | Completed successfully. |

---

### `archive-vm`

Archives a VM before destruction. Discovers clone dependencies, optionally
severs them, archives zvols and Proxmox config, verifies archive integrity,
and optionally removes the VM. Runs wherever it was invoked — storage-side
work executes locally on the storage host and compute-side work on the
compute host (via the `on_storage`/`on_compute` transports), with no
delegate-to-compute bounce. Re-runs are idempotent: disks whose archives
already carry the post-verification `@archive` snapshot are skipped, and
unverified leftovers from an interrupted run are removed and re-made.

```bash
sudo archive-vm <vmid>
```

**Arguments:**

| Argument | Description                         |
| -------- | ----------------------------------- |
| `$1`     | VM ID of the template VM to archive |

**Flow:**

1. **Verify VM stopped** — Refuses to run if the VM is running; the script never
   stops the VM itself. Stop the VM first, then re-run
2. **Discover clones** — Finds all VMs whose zvols depend on snapshots of the VM's zvols
3. **Sever clones** — If any clones exist, reports the identity of the disks with
   dependent clones and asks whether the script should sever them (calls
   `sever-vm-clone`), cutting the dependency so the VM can be removed
4. **Discover referenced zvols** — Reads `/etc/pve/qemu-server/<vmid>.conf` and resolves each
   referenced disk to its zvol. In single-node mode this parses the local ZFS disk lines; in
   two-node mode it resolves iSCSI target/LUN pairs on the storage host. Any orphaned zvols
   that match the VM ID but are not referenced in the config are noted at gated `VERB` level
   (off the terminal unless `ZFSUTILITIES_MSG_LEVEL=VERB` is set; always in the session log)
   and are not archived.
5. **Archive zvols** — Prompts for a transfer rate limit. Enter accepts the
   saved default: the rate in the JSON config key `archive_rate_limit`
   (shared with `unarchive-vm`), or unlimited when the key holds no rate.
   The prompt says which. A typed rate such as `100M` runs at that rate,
   and `none` (or `unlimited`) runs with no limit. Every answer becomes
   the saved default: a typed rate is saved as typed, and `none` removes
   the saved rate, so the next prompt offers Enter = unlimited.
   When set, every data movement — device copy, hash verification, raw
   send/receive — passes through the deadline pacer `lib/pace_stream.py`,
   which caps the stream flat (a stalled pipeline forfeits the missed
   budget instead of buying a later burst), so an archive run cannot
   saturate a small storage host; the device copy always writes through
   `dd conv=sparse` to keep zero blocks unallocated. For each referenced
   disk, archives into a new dataset under the
   archive base using the shared transfer engine (`lib/archive-engine.sh`), which both node
   modes run identically. Unencrypted zvols are archived by device copy: the archive zvol is
   created thin at `volblocksize=1M` and the snapshot device is copied onto it
   (the source is hashed in flight — the copy stream is teed to a background
   `sha256sum`, so the source device is read exactly once — and the destination
   is read back after the copy and compared; a plain `dd` reader replaces `pv`
   when unlimited) — the
   reblock-for-space-efficiency mechanism,
   since volblocksize always travels in a stream and can never be overridden at receive
   time. Encrypted zvols are archived by raw `zfs send -cw` into a plain receive (a device
   copy would read plaintext); they keep their original `volblocksize`. Saves the original
   `volblocksize` to a `.original_volblocksize` sidecar, and the archive method
   (`METHOD=copy|raw`) plus the disk's Proxmox config info (disk key, LUN, target) to a
   `.disk_info` sidecar. A failed run destroys exactly the intermediate datasets it created;
   an interrupted run's unverified leftovers are destroyed and re-made on re-run, while
   verified archives (dataset + `@archive` snapshot + matching volblocksize) are skipped.
   Every data movement shows a live progress line on the terminal: a bar,
   percent done, elapsed time, estimated time remaining, transfer rate, and
   bytes moved. The line updates in place and comes from a display-only `pv`
   stage, so progress never enters the session log. A run without a terminal
   (cron, redirected stderr) shows no progress line; `ARCHIVE_PROGRESS_MODE`
   can force it on (`force`), pin it (`tty`), or suppress it (`off`).
6. **Archive config** — Copies `/etc/pve/qemu-server/<vmid>.conf` into the archive mount
7. **Verify** — Confirms all archived datasets and the config file exist and have expected
   sizes, and that each archived zvol's `volblocksize` matches what its method implies
   (1M for copy archives, the sidecar original for raw archives); each per-disk
   verification line states the size, the archive method (device copy or raw
   send/receive), and the `volblocksize`
8. **Remove VM** — Asks whether to remove the VM; if yes, removes each referenced zvol
   and — only when every disk is gone — the Proxmox config. Two-node mode delegates each
   disk to `remove-vm-disk --from-archive` over a query-only ssh: the caller already
   verified the VM is stopped and holds the operator's single confirmation, so the
   delegated run asks nothing (per-disk rescans are suppressed in favor of one
   compute-host rescan after the loop) and each removal is verified by outcome — the
   zvol must actually be gone — since a remote run can exit 0 without finishing.
   Single-node mode destroys via `zfsdelfs` (snapshot children and holds included).
   During the archive and removal steps the child scripts log only warnings and
   failures on the terminal; `archive-vm` itself narrates the run. If any disk
   survives, the Proxmox config is kept, the survivors are listed with the exact
   `remove-vm-disk` commands to finish, and the script exits non-zero without a
   success summary.

**Globals:**

| Variable                                   | Role                                                                     |
| ------------------------------------------ | ------------------------------------------------------------------------ |
| Node-config globals                        | See [Two-Node Infrastructure Commands](two-node.md)                      |
| `PVE_CONF_DIR`                             | Directory containing Proxmox VM configs (default `/etc/pve/qemu-server`) |
| `JSON_CONFIG` / `ZFSUTILITIES_CONFIG_PATH` | Path to the JSON config file                                             |
| `transfer_rate_limit`                      | Transfer rate limit (enforced by `lib/pace_stream.py`); empty = unlimited |
| `archive_progress_mode`                    | Progress display mode for the engine: `tty`, `force`, or empty (off)     |
| `ARCHIVE_PROGRESS_MODE`                    | Overrides display detection: `tty`, `force`, or `off` (default: auto)   |
| `ARCHIVE_VM_TEST_NO_ROOT`                  | Test hook: skip root check when set                                      |
| `ZFSU_LEFTOVER_WAIT` / `ZFSU_LEFTOVER_POLL` | Seconds to retry removing a busy leftover (default 30) / between tries (default 1) |
| `ZFSU_REAP_GRACE`                          | Seconds between TERM and KILL when an interrupt stops the storage-host run (default 10) |

**Called modules:**

| Script| Purpose in this command                       |
| ------------------------------------------------- | --------------------------------------------- |
| sever-vm-clone| Sever clone dependencies before removal       |
| [remove-vm-disk](two-node.md#remove-vm-disk-both)| Remove VM disks in two-node mode              |
| [zfsdelfs](#zfsdelfs)| Destroy zvols (with snapshot children and holds) in single-node mode |
| rescan-storage| Refresh the compute-host iSCSI view after removal (two-node) |

**Data structures consumed / produced:**

| Structure                          | Role                                              | Reference                                                                                            |
| ---------------------------------- | ------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Node config                        | Determines single-node vs two-node paths          | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |
| JSON config `archive_path`         | Default archive base                              | [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson)        |
| JSON config `archive_rate_limit`   | Default transfer rate limit                       | [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson)        |
| `@archive` snapshot + `.disk_info` / `.original_volblocksize` sidecars | Re-run completion evidence: skip verified, redo unverified | — |
| `/etc/pve/qemu-server/<vmid>.conf` | Proxmox VM config archived and optionally removed | —                                                                                                    |

**Internal flow:**

1. Verify the VM is stopped; terminate with instructions if it is running
   (the script never stops the VM itself).
2. Discover VMs whose zvols depend on snapshots of the target VM's zvols,
   report the disks with dependent clones, and prompt whether the script
   should sever the dependent clones.
3. Read `/etc/pve/qemu-server/<vmid>.conf` and resolve only the referenced disks to zvols,
   noting any orphaned zvols that are skipped at gated `VERB` level.
4. Archive each referenced zvol via the shared transfer engine: unencrypted zvols are
   device-copied onto a thin archive zvol created at `volblocksize=1M` (sha256-verified);
   encrypted zvols use raw `zfs send -cw` received as-is, keeping their original
   `volblocksize`. Sidecars record the original `volblocksize` and the archive method.
   A re-run removes an unverified leftover first; if the leftover is still open
   (a just-interrupted copy can hold it for a moment) the removal retries for up to
   30 seconds, then stops with the dataset, the host, and a pointer to
   `zfs-diagnose-busy`. In two-node mode, Ctrl-C (or a dropped connection) stops
   the storage-host copy too: the local script signals every process the run
   started there, TERM first and KILL after 10 seconds, and warns if the storage
   host cannot be reached.
   The live progress line (bar, percent, ETA, rate) also shows in two-node mode: the
   storage-host copy forces `pv` to draw, and the line updates in place on your terminal.
5. Copy the Proxmox config into the archive.
6. Verify archive integrity.
7. Optionally remove the VM: per-disk `remove-vm-disk --from-archive` delegation with
   outcome verification (two-node), `zfsdelfs` destroy
   (single-node); the Proxmox config is removed only when every disk is gone,
   then one compute-host rescan runs (two-node).

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `unarchive-vm`

Restores an archived VM from archive: recreates zvols with their original
`volblocksize`, rebuilds iSCSI infrastructure (two-node), and restores the Proxmox
config with updated disk lines. Runs wherever it was invoked (storage-side and
compute-side work route through the `on_storage`/`on_compute` transports; no
delegate-to-compute bounce). Prompts for a transfer rate limit with the
same prompt as `archive-vm`: Enter accepts the saved default (shared JSON
key `archive_rate_limit`), `none` runs unlimited, and every answer becomes
the saved default. The pacer `lib/pace_stream.py` enforces the rate, so a
restore cannot saturate a small storage host. Re-runs are idempotent: restored disks carry a `RESTORED_AS`
completion marker in their `.disk_info` sidecar, so a re-run skips verified
disks, offers a confirmed destroy-and-redo for unmarked leftovers, and exits
cleanly when the whole restore is already complete. Every data movement
shows the same live progress line as `archive-vm` — a bar, percent,
elapsed, ETA, rate, bytes — drawn on the terminal by a display-only `pv`
stage; progress never enters the session log, and a run without a terminal
shows no progress line.

```bash
sudo unarchive-vm <vmid> [archive_base] [--new-vmid <new_vmid>]
sudo unarchive-vm --list [archive_base]
```

**Arguments:**

| Argument       | Description                                                                       |
| -------------- | --------------------------------------------------------------------------------- |
| `vmid`         | VM ID of the archived VM to restore                                               |
| `archive_base` | Optional ZFS dataset that contains the archive (defaults to JSON-configured path) |
| `--new-vmid`   | Optional new VM ID to use for restored zvols, iSCSI resources, and Proxmox config |
| `--list`       | List the archived VMs the archive holds and exit (restores nothing)               |

**Listing the archive:** `--list` answers "what is in the archive?" before you
commit to a restore. It prints one block per archived VM:

- The VM ID, the `name` from its archived Proxmox config, the disk count, and
  the summed `volsize` (an unreportable size shows as `unknown`).
- One line per disk with its original zvol path and `volsize`; a disk without
  a `.disk_info` sidecar is flagged `[no sidecar]`.
- The restore state recorded in the sidecars: `restored as: <vmid>` when
  every disk carries a `RESTORED_AS` marker, `partially restored as: <vmid>`
  when only some do. A VM whose disks all lack sidecars is a pre-sidecar
  archive, flagged for the manual restore procedure.

The listing is read-only: it never prompts for a transfer rate and never
writes the JSON config. In two-node mode it runs on the storage host through
`on_storage` (the shared engine's listing function, the same code both node
modes run). An empty archive reports `No archived VMs` and exits `0`.

**Flow:**

1. **Discover archive** — Finds archived zvol datasets and the Proxmox config under the archive base
2. **Validate** — Requires the `.disk_info` sidecar (load-bearing for
   config/iSCSI rebuild) and warns about a missing `.original_volblocksize`
   sidecar, which is informational for raw-method restores and only required
   for copy-method ones. If the original `vmid` is already in use and
   `--new-vmid` was not supplied, the script prompts for a new VM ID or lets
   you cancel. A vmid counts as in use only when a Proxmox config for it
   exists on the compute host — zvols elsewhere on the storage host that
   merely carry the VM-disk naming (backup-chain copies, for example) never
   block a restore, because the restore would not touch them. Existing
   destination zvols are classified: a `RESTORED_AS`
   marker for this VM ID means already restored (skipped); an existing zvol
   without the marker is an interrupted run's leftover or a foreign orphan
   and is only destroyed after an explicit confirmation. A destination
   config with every disk marked means the restore already completed — the
   script says so and exits.
3. **Restore zvols** — Branches on the archive's recorded method. `METHOD=copy` archives
   are restored by creating the destination zvol thin at the sidecar's original
   `volblocksize` and device-copying the archive snapshot onto it (sha256-verified);
   `METHOD=raw` and unmarked legacy archives are restored by raw `zfs send -cw` into a
   plain receive (the stream carries volblocksize). When `--new-vmid` is used, the
   destination zvol path uses the new VM ID.
4. **Rebuild iSCSI** (two-node) — Creates backstores and LUNs for each restored zvol using the
   chosen VM ID, updates the expected-backstores manifest and encrypted-luns config
5. **Restore config** — Copies the archived Proxmox config to `/etc/pve/qemu-server/<vmid>.conf`
   (or `<new_vmid>.conf` when applicable). In two-node mode, rewrites each disk line with the new
   LUN number using the `.disk_info` sidecar mapping. When restoring under a new VM ID, single-node
   disk lines are rewritten to reference the new VM ID and `vmgenid`/`smbios1` UUIDs are regenerated
   to avoid duplicate identifiers.
6. **Rescan** (two-node) — Triggers iSCSI rescan on the compute host

!!! warning "Pre-sidecar archives cannot be restored by unarchive-vm"
    Archives made before the sidecar format carry no `.disk_info` files and no
    archived Proxmox config, so the validation step FATALs and there is nothing
    to rebuild config or iSCSI from. Restoring such an archive is a manual
    procedure: `zfs send`/`receive` (or `zfs clone`) the archived dataset to a
    destination zvol of the right `volblocksize` under the target pool's VM
    dataset naming, hand-build the `/etc/pve/qemu-server/<vmid>.conf` disk
    lines (device, storage, size), re-create the iSCSI backstore/LUN by hand
    (two-node), and rescan. Re-archiving the VM with the current archive-vm
    replaces the legacy archive with a sidecar-complete one.

**Globals:**

| Variable                                   | Role                                                                     |
| ------------------------------------------ | ------------------------------------------------------------------------ |
| Node-config globals                        | See [Two-Node Infrastructure Commands](two-node.md)                      |
| `PVE_CONF_DIR`                             | Directory containing Proxmox VM configs (default `/etc/pve/qemu-server`) |
| `JSON_CONFIG` / `ZFSUTILITIES_CONFIG_PATH` | Path to the JSON config file                                             |
| `archive_progress_mode`                    | Progress display mode for the engine: `tty`, `force`, or empty (off)     |
| `ARCHIVE_PROGRESS_MODE`                    | Overrides display detection: `tty`, `force`, or `off` (default: auto)   |
| `UNARCHIVE_VM_TEST_NO_ROOT`                | Test hook: skip root check when set                                      |

**Called modules:**

| Script| Purpose in this command              |
| -----------------| ------------------------------------ |
| [rescan-storage](two-node.md#rescan-storage-both)| Trigger compute-host iSCSI rescan    |
| [safe-iscsi-save](two-node.md#safe-iscsi-save-storage-node)| Persist restored iSCSI configuration |

**Data structures consumed / produced:**

| Structure                                       | Role                                                                                   | Reference                                                                                                |
| ----------------------------------------------- | -------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| Node config                                     | Determines two-node iSCSI behavior                                                     | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf)     |
| JSON config `archive_path`                      | Default archive base                                                                   | [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson)            |
| `/etc/rtslib-fb-target/expected-backstores.txt` | Updated with restored backstores                                                       | [expected-backstores manifest](../developer-guide/data-structures.md#iscsi-expected-backstores-manifest) |
| `/etc/zfsutilities/iscsi-encrypted-luns.conf`   | Updated for restored encrypted LUNs (legacy `/etc/iscsi-encrypted-luns.conf` fallback) | [encrypted-LUNs config](../developer-guide/data-structures.md#iscsi-encrypted-luns-config)               |

**Internal flow:**

1. Discover archived zvol datasets and Proxmox config under the archive base.
2. Validate that destination zvols/config do not already exist; read sidecars.
3. Restore each archived zvol per its method: copy archives reblock back to the sidecar's
   original `volblocksize` via device copy; raw/legacy archives use plain send/receive.
4. In two-node mode, recreate backstores/LUNs and update iSCSI manifests.
5. Restore/rewrite Proxmox config with updated disk lines.
6. Trigger iSCSI rescan on the compute host.

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

### `remove-vm`

Removes a VM's referenced zvols and Proxmox config without archiving. Reads the
VM config to find the zvols that actually belong to the VM, then scans all
pools for additional zvols named `vm-<vmid>-disk-*` and classifies them. The
zvols referenced by the VM config are listed along with any iSCSI target/LUN
mappings, the VM is stopped if it is running, confirmation is requested, and
each selected zvol is destroyed using `zfsdelfs`. Finally the Proxmox VM
definition is removed.

Matching zvols that are referenced by a *different* VM (for example a disk
moved or attached to another VM without renaming the underlying zvol) are
reported as reassigned and are **never** destroyed. Matching zvols not
referenced by any VM config (detached/orphaned disks) are reported as orphaned
and are destroyed only when `--cleanup-orphans` is passed. This protects other
VMs from accidental data loss while still allowing leftover disks to be
cleaned up on request.

Only zvols at exactly `<pool>/proxmox/vm-<vmid>-disk-<N>` count as matching.
A replicated backup copy nested deeper on another pool (for example
`<backup-pool>/<pool>/proxmox/vm-<vmid>-disk-<N>`) carries the same name but
belongs to the backup system. `remove-vm` never lists such a copy and never
destroys it, with or without `--cleanup-orphans`.

```bash
sudo remove-vm [--cleanup-orphans] <vmid>
```

**Arguments:**

| Argument            | Description                                                                        |
| ------------------- | ---------------------------------------------------------------------------------- |
| `$1`                | VM ID to remove                                                                    |
| `--cleanup-orphans` | Also destroy matching zvols that are not referenced by any VM config               |

**Flow:**

1. **Discover referenced zvols** — Reads `/etc/pve/qemu-server/<vmid>.conf` and
   resolves each referenced disk to its zvol. In single-node mode this parses
   the local ZFS disk lines; in two-node mode it resolves iSCSI target/LUN
   pairs on the storage host.
2. **Scan all pools** — Scans all pools for zvols at exactly
   `<pool>/proxmox/vm-<vmid>-disk-<N>`. Replicated backup copies nested deeper
   are skipped. In two-node mode the scan runs on the storage host.
3. **Classify** — Compares every matching zvol against all VM configs. Zvols
   referenced by the target VM are selected for removal; zvols referenced by
   another VM are reported as reassigned and skipped; zvols referenced by no
   config are reported as orphaned and skipped unless `--cleanup-orphans` is
   set.
4. **Collect iSCSI info** (two-node) — Looks up the target and LUN for each
   backstore derived from the selected zvol names.
5. **Stop VM** — If a Proxmox config exists and the VM is running, it is stopped.
6. **Confirm** — Lists the selected zvols (with sizes and iSCSI info) plus any
   reassigned/orphaned zvols, and asks whether to proceed.
7. **Destroy zvols** — Calls `zfsdelfs` on each selected zvol with
   `autoproceed='Y'` so only one confirmation is required. `zfsdelfs` handles
   snapshots, holds, clone dependents, and iSCSI teardown.
8. **Save iSCSI config / rescan** (two-node) — Persists the updated targetcli
   configuration and rescans the compute host.
9. **Remove config** — Deletes `/etc/pve/qemu-server/<vmid>.conf`.

**Globals:**

| Variable                 | Role                                                                     |
| ------------------------ | ------------------------------------------------------------------------ |
| Node-config globals      | See [Two-Node Infrastructure Commands](two-node.md)                      |
| `PVE_CONF_DIR`           | Directory containing Proxmox VM configs (default `/etc/pve/qemu-server`) |
| `REMOVE_VM_TEST_NO_ROOT` | Test hook: skip root check when set                                      |

**Called modules:**

| Script| Purpose in this command                                            |
| ----------------------------| ------------------------------------------------------------------ |
| [zfsdelfs](commands.md#zfsdelfs)| Destroy each selected zvol and its snapshots/holds, handling iSCSI teardown |
| [safe-iscsi-save](two-node.md#safe-iscsi-save-storage-node) (two-node)| Persist iSCSI configuration after teardown                         |
| [rescan-storage](two-node.md#rescan-storage-both) (two-node)| Refresh compute-host device view                                   |

**Data structures consumed / produced:**

| Structure                          | Role                                     | Reference                                                                                            |
| ---------------------------------- | ---------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Node config                        | Determines single-node vs two-node paths | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |
| `/etc/pve/qemu-server/<vmid>.conf` | Source of referenced-disk truth; removed if present | —                                                                    |

**Return codes:**

| Code     | Meaning                                        |
| -------- | ---------------------------------------------- |
| `0`      | Completed successfully (or nothing to remove). |
| non-zero | Invalid input or command failure.              |

---

### `rename-vm-disk`

Renames a ZFS zvol while preserving any Proxmox VM and iSCSI wiring. The new
path must be under the same ZFS pool as the old path, but anything after the
pool name may be changed.

```bash
sudo rename-vm-disk <old-zvol-path> <new-zvol-path>
```

**Arguments:**

| Argument        | Description                                                               |
| --------------- | ------------------------------------------------------------------------- |
| `old-zvol-path` | Full path of the existing zvol (e.g. `threeamigos/proxmox/vm-100-disk-0`) |
| `new-zvol-path` | Desired full path under the **same** pool                                 |

**Examples:**

```bash
# Change a VM disk number
sudo rename-vm-disk threeamigos/proxmox/vm-100-disk-0 threeamigos/proxmox/vm-100-disk-1

# Change a parent dataset
sudo rename-vm-disk threeamigos/oldparent/vm-100-disk-0 threeamigos/newparent/vm-100-disk-0

# Arbitrary rename under the same pool
sudo rename-vm-disk threeamigos/proxmox/old-name threeamigos/proxmox/new-name
```

**Behavior:**

1. Validates that both paths are under the same pool, the source zvol exists,
   the destination does not exist, and the destination parent dataset exists.
2. Discovers whether the zvol is exported as an iSCSI LUN on the storage host
   (two-node only).
3. Scans **all** Proxmox VM configs to find references to the old zvol. The
   VMID embedded in the zvol basename is **not** assumed to match the VM using
   the disk.
4. Refuses to proceed if any VM referencing the disk is running.
5. Tears down and recreates the iSCSI backstore/LUN, preserving the original
   LUN number whenever possible (two-node only).
6. Renames the zvol with `zfs rename`.
7. Updates each Proxmox config that references the disk:
   
    - **Single-node:** rewrites the `pool:<old-basename>` reference to
      `pool:<new-basename>`.
   
    - **Two-node:** no change is needed unless the storage host had to assign a
      new LUN number.
8. Triggers an iSCSI rescan on the compute host (two-node only).

Detached/orphaned zvols (not referenced by any VM config) can also be renamed.
In two-node mode, an existing iSCSI export is preserved; in single-node mode,
only the `zfs rename` is performed.

**Globals:**

| Variable            | Role                                                                     |
| ------------------- | ------------------------------------------------------------------------ |
| Node-config globals | See [Two-Node Infrastructure Commands](two-node.md)                      |
| `PVE_CONF_DIR`      | Directory containing Proxmox VM configs (default `/etc/pve/qemu-server`) |

**Called modules:**

| Script| Purpose in this command                              |
| ----------------------------| ---------------------------------------------------- |
| [node-lib.sh](modules.md#node-libsh)| Single-node / two-node detection and host resolution |
| [rootcheck](modules.md#rootcheck)| Verify root privileges                               |
| [safe-iscsi-save](two-node.md#safe-iscsi-save-storage-node) (two-node)| Persist iSCSI configuration after rebuild            |
| [rescan-storage](two-node.md#rescan-storage-both) (two-node)| Refresh compute-host device view                     |

**Data structures consumed / produced:**

| Structure                                       | Role                                         | Reference                                                                                            |
| ----------------------------------------------- | -------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Node config                                     | Determines single-node vs two-node paths     | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |
| `/etc/pve/qemu-server/<vmid>.conf`              | Updated when the zvol is referenced by a VM  | —                                                                                                    |
| `/etc/rtslib-fb-target/expected-backstores.txt` | Backstore manifest updated on storage host   | —                                                                                                    |
| `/etc/zfsutilities/iscsi-encrypted-luns.conf`   | Encrypted-LUN config updated on storage host | —                                                                                                    |

**Return codes:**

| Code | Meaning                                                   |
| ---- | --------------------------------------------------------- |
| `0`  | Rename completed successfully.                            |
| `1`  | Invalid input, missing prerequisites, or command failure. |
