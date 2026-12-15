# Python Modules Reference

These modules make up the GTK GUI and command-orchestration layer of ZFS
Utilities. They read and write the shared JSON config, build `bash` commands,
run them through `subprocess`, and present the results in the GTK interface.

Most modules are in `python/`. They are grouped below by role:

- [Config and data](#config-and-data)
- [ZFS repository and info](#zfs-repository-and-info)
- [Command builders and runners](#command-builders-and-runners)
- [GUI pages and actions](#gui-pages-and-actions)
- [Managers and helpers](#managers-and-helpers)
- [Entry points](#entry-points)

Cross-references:

- Shared data structures are documented in full on
  [Data Structures](../developer-guide/data-structures.md).
- Bash commands and modules that the Python layer invokes are in
  [Commands](commands.md) and [Modules](modules.md).

---

## Config and data

### `config_core.py`

Low-level config I/O and small, cross-cutting configuration helpers.

**Key functions:**

| Function                                                         | Purpose                                                      |
| ---------------------------------------------------------------- | ------------------------------------------------------------ |
| `load_config()`                                                  | Read the JSON config from `CONFIG_PATH`, applying migrations |
| `save_config(config)`                                            | Atomically write the full config dict back to disk           |
| `run_migrations(config)`                                         | Apply pending migrations via `config_migrations.py`          |
| `get_ui_state()` / `save_ui_state()`                             | Load/save window geometry and paned positions                |
| `get_dashboard_config()` / `save_dashboard_config()`             | Dashboard threshold settings                                 |
| `get_log_retention_days()` / `save_log_retention_days()`         | Session-log retention days                                   |
| `get_history_retention_days()` / `save_history_retention_days()` | History retention days                                       |
| `get_session_log_max_bytes()` / `save_session_log_max_bytes()`   | Session-log size cap                                         |
| `get_paths_config(config, persist=True)`                         | Return the `paths` section, seeding missing keys             |
| `get_settings_backup_config(config, persist=True)`               | Return the `settings_backup` section, seeding missing keys   |
| `prune_old_logs(retention_days)`                                 | Delete session logs older than the retention setting         |

**Called modules / imported helpers:**

| Module              | Purpose of this module        |
| ------------------- | ----------------------------- |
| `config_migrations` | Run schema migrations on load |
| `logging_config`    | `log_msg` for warnings        |

**Data structures consumed / produced:**

| Structure                                         | Reference                   |
| ------------------------------------------------- | --------------------------- |
| JSON config (`/var/lib/zfsutilities/config.json`) | [JSON config][ds-json]      |
| Session log directory                             | [Session log index][ds-log] |

---

### `snapshot_naming.py`

The canonical snapshot-name rules, as the single Python source of truth —
the bash twin is `snapname_timestamp` in `bin/bashinit`, and
`tests/test-snapshot-names` plus `tests/python/test_snapshot_naming.py` pin
the two implementations to identical output.

Names embed the instant they were taken as UTC with a literal `Z` suffix
(`2026-10-07T01:46Z`): `+` is illegal in ZFS snapshot names, so the
`+HH:MM` offsets ISO timestamps emit east of UTC cannot be used. Legacy
names with a local offset parse alongside the canonical form everywhere.

**Key functions:**

| Function                    | Purpose                                                                       |
| --------------------------- | ----------------------------------------------------------------------------- |
| `snapshot_timestamp(when)`  | Render *when* (now if None) as the canonical `YYYY-MM-DDTHH:MMZ` UTC string    |
| `bucket_for(when, label)`   | Retention-bucket letter for the UTC instant: `s`/`m`/`w`/`d` precedence rules |

**Called modules / imported helpers:** none (pure).

---

### `feature_config.py`

Feature-specific getters and setters for the JSON config sections that back
the GUI tabs and the bash scripts.

**Key functions:**

| Function                                                                     | Purpose                                                         |
| ---------------------------------------------------------------------------- | --------------------------------------------------------------- |
| `get_backup_config()` / `save_backup_config()`                               | Backup tab state                                                |
| `get_offsite_config()` / `save_offsite_config()`                             | Offsite tab state                                               |
| `get_restore_config()` / `save_restore_config()`                             | Restore tab state                                               |
| `get_pools()` / `save_pools()`                                               | Registered pool list, including `offsite_candidate` flag        |
| `get_checkagainst()` / `save_checkagainst()`                                 | Nested checkagainst object (derived + user entries)             |
| `derive_checkagainst_entries()`                                              | Build forward, reverse, and manifest-store rows from active steps |
| `merge_checkagainst_entries()`                                               | Merge derived and user entries for `zfsconfig_get_checkagainst` |
| `add_checkagainst_entry()`                                                   | Append a row to `user_entries` if not already present           |
| `get_retention()` / `save_retention()`                                       | Per-pool retention policies                                     |
| `get_workload_profiles()` / `save_workload_profiles()`                       | Workload profile config                                         |
| `delete_workload_profile()` / `reset_workload_profiles()`                    | Remove/reset workload profiles                                  |
| `get_pool_profiles()` / `save_pool_profiles()`                               | Pool profile config (seeded on first read)                      |
| `delete_pool_profile()` / `reset_pool_profiles()`                            | Remove/reset pool profiles (built-ins guarded)                  |
| `get_alignment_survey()` / `save_alignment_survey()`                         | Alignment-view workload survey `{dataset: profile name}`        |
| `get_archive_path()` / `save_archive_path()`                                 | Offsite archive path                                            |
| `get_prune_label()` / `save_prune_label()`                                   | Global retention prune label                                    |
| `get_prune_pools_order()` / `save_prune_pools_order()`                       | Retention Prune pool order                                      |
| `get_retention_mass_delete_config()` / `save_retention_mass_delete_config()` | Retention tab Advanced Prune Options card settings              |
| `get_scrub_manager_config()` / `save_scrub_manager_config()`                 | Scrub queue settings                                            |
| `get_notifications_config()` / `save_notifications_config()`                 | Notification channels, modes, run-type toggles, SMTP settings   |
| `load_scrub_state()` / `save_scrub_state()`                                  | Scrub queue persistence                                         |
| `generate_snapshot_name()`                                                   | Generate a backup snapshot name and update the snapfile         |
| `generate_offsite_snapshot_name()`                                           | Generate an offsite snapshot name and update the snapfile       |
| `resolve_offsite_hold_counterparts()` / `fallback_offsite_hold_dataset()`    | Map a snapshot carrying an `offsite-*` hold to counterpart dataset paths on the peer pool |
| `import_legacy_retention()`                                                  | One-time scan of `zfsretainpol-*` files                         |

**Called modules / imported helpers:**

| Module            | Purpose of this module                              |
| ----------------- | --------------------------------------------------- |
| `config_core`     | `save_config`, `_deep_copy`, default constants      |
| `snapshot_naming` | Canonical UTC+Z timestamp and bucket-letter rules   |

**Data structures consumed / produced:**

| Structure                                            | Reference                                                                              |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------- |
| JSON config feature sections                         | [backup/offsite/restore/pools/retention/checkagainst/scrub/workload_profiles/pool_profiles][ds-json] |
| Snapshot name persistence and one-minute reservation | [Snapshot name persistence][ds-snapfile]                                               |

---

### `workload_profiles.py`

Pure-logic workload profile helpers used by the Datasets tab Apply Profile workflow.
Contains no GTK code and no direct subprocess calls; all ZFS I/O is delegated to
``ZfsRepository`` callers. Dataset-scope only — the pool-scope counterparts
(blocksize/ashift, curated pool properties, root `-O` properties) live in
`pool_profiles.py`.

**Key constants:**

| Constant                   | Purpose                                                         |
| -------------------------- | --------------------------------------------------------------- |
| `LIVE_PROPERTIES`          | Properties that can be changed with `zfs set`                   |
| `CREATION_ONLY_PROPERTIES` | Properties fixed at dataset creation (`volblocksize`, `ashift`) |
| `ALL_KNOWN_PROPERTIES`     | Union of the two groups                                         |

**Key functions:**

| Function                                                  | Purpose                                                                                                                                       |
| --------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `properties_for_profile(profile, ds_type)`                | Return the profile properties that apply to the dataset type                                                                                  |
| `match_profile(profiles, ds_type, live_props)`            | Find the first profile whose live properties match the dataset                                                                                |
| `build_apply_plan(profile, dataset, ds_type, live_props)` | Build a preview plan of property changes                                                                                                      |
| `build_zfs_set_commands(plan)`                            | Emit the `zfs set` commands for plan entries that will apply                                                                                  |
| `zfs_set_commands_with_entries(plan)`                     | Like `build_zfs_set_commands`, but pairs each command with its plan entry so callers can describe steps without re-parsing the command string |
| `profile_has_warning(name, profile, pool_has_special)`    | Whether the profile selection should show a warning                                                                                           |
| `warning_text(name, profile, pool_has_special)`           | Warning text, or `None` if no warning applies                                                                                                 |

**Called modules / imported helpers:**

| Module           | Purpose in this module   |
| ---------------- | ------------------------ |
| `feature_config` | Seed profile definitions |

**Data structures consumed / produced:**

| Structure                | Reference                        |
| ------------------------ | -------------------------------- |
| Workload profile objects | [workload_profiles][ds-workload] |

---

### `backup_config.py`

Backward-compatibility facade that re-exports the public API of
`config_core`, `feature_config`, and `logging_config`. Older modules import
from `backup_config`; newer code imports directly from the specialised module.

**Called modules / imported helpers:**

| Module           | Purpose of this module                                |
| ---------------- | ----------------------------------------------------- |
| `logging_config` | Re-export `log_msg`, message levels, log sink helpers |
| `config_core`    | Re-export config I/O and UI-state helpers             |
| `feature_config` | Re-export feature getters/setters and snapshot naming |

**Data structures consumed / produced:**

| Structure                                  | Reference              |
| ------------------------------------------ | ---------------------- |
| Same as `config_core` and `feature_config` | [JSON config][ds-json] |

---

### `config_migrations.py`

Config schema migrations. `CONFIG_VERSION` and the `MIGRATIONS` list are the
single source of truth for the JSON config format version.

**Key items:**

| Item                     | Purpose                                         |
| ------------------------ | ----------------------------------------------- |
| `CONFIG_VERSION`         | Current schema version                          |
| `MIGRATIONS`             | Ordered list of one-version migration functions |
| `run_migrations(config)` | Apply all pending migrations                    |

**Called modules / imported helpers:** none.

**Data structures consumed / produced:**

| Structure              | Reference                              |
| ---------------------- | -------------------------------------- |
| `config_version` field | [config_version][ds-config-migrations] |

---

### `paths.py`

Centralized path resolution for the Python layer. Mirrors the FHS-aligned
layout defined in `lib/paths.sh` and provides legacy-path helpers for migration
code.

**Key functions:**

| Function                           | Purpose                                                                        |
| ---------------------------------- | ------------------------------------------------------------------------------ |
| `get_system_config_dir()`          | System/admin configuration directory                                           |
| `get_config_dir()`                 | Runtime configuration directory                                                |
| `get_state_dir()`                  | Persistent runtime-state directory                                             |
| `get_log_dir()`                    | Log directory                                                                  |
| `get_run_dir()`                    | Transient runtime-state directory                                              |
| `get_lock_dir()`                   | Advisory-lock directory                                                        |
| `get_zvol_mount_dir()`             | Base directory for mounting zvol loop partitions (default `/mnt/zfsutilities`) |
| `get_config_path()`                | Main JSON config file path                                                     |
| `get_smtp_credentials_path()`      | Root-only SMTP password file path (0600 `smtp-credentials.json`)               |
| `get_profiles_dir()`               | Profile directory (created on demand)                                          |
| `get_history_path()`               | Backup-history JSON file path                                                  |
| `get_scrub_state_path()`           | Scrub-manager state file path                                                  |
| `get_snapshot_device_exposure_path()` | Record of the volumes whose snapshot devices are exposed for mounting            |
| `get_surface_test_state_path()`      | Disk surface-test state file path                                                |
| `get_snapfile_path(label)`         | Saved next-snapshot file path                                                  |
| `get_offsite_snapfile_path()`      | Saved offsite next-snapshot file path                                          |
| `get_run_snapfile_prefix()`        | Transient next-snapshot file prefix                                            |
| `get_pid_file_path()`              | GUI PID file path                                                              |
| `get_session_log_dir()`            | Per-session log directory                                                      |
| `get_log_index_path()`             | Session-log index file path                                                    |
| `get_cron_file_path()`             | Cron drop-in file path                                                         |
| `get_profile_lock_dir()`           | Per-profile advisory-lock directory                                            |
| `get_legacy_*()`                   | Legacy `/root/.config/` path helpers                                           |
| `get_legacy_system_config_paths()` | Mapping of new system-config paths to legacy paths                             |

**Called modules / imported helpers:** none.

**Data structures consumed / produced:**

| Structure              | Reference                                            |
| ---------------------- | ---------------------------------------------------- |
| All paths listed above | [Path layout](../index.md#path-layout-and-migration) |

---

### `migration.py`

One-time migration of ZFS Utilities state files to the FHS-aligned layout. The
migration is automatic, idempotent, and rollback-compatible: after moving a file
or directory from its legacy location, a symlink is left at the old path so
older deployed versions can still find their data.

The state-file sweep is fenced against redirected state directories: when
`ZFSUTILITIES_STATE_DIR` points anywhere other than the default
`/var/lib/zfsutilities`, `run_migration()` skips the sweep (moving the
operator's real home-directory legacy files into a scratch directory would be
data loss). Export `ZFSUTILITIES_ALLOW_REDIRECTED_MIGRATION=1` to run it
deliberately in such a setup. `lib/paths.sh`'s
`migrate_zfsutilities_state()` carries the same fence.

**Key functions:**

| Function                                            | Purpose                                              |
| --------------------------------------------------- | ---------------------------------------------------- |
| `run_migration()`                                   | Run the one-time migration if it has not already run |
| `migrate_state_files()`                             | Migrate Python-layer state files and directories     |
| `migrate_system_config_files()`                     | Migrate system administrator config files            |
| `_migrate_item(new_path, old_path, create_symlink)` | Move one item and leave a rollback symlink           |
| `get_migration_sentinel_path()`                     | Path to the migration sentinel file                  |

**Called modules / imported helpers:**

| Module           | Purpose                           |
| ---------------- | --------------------------------- |
| `paths`          | New and legacy path resolution    |
| `logging_config` | `log_msg` for warnings and status |

**Data structures consumed / produced:**

| Structure                                                                  | Reference                                                                                     |
| -------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| Migration sentinel (`${STATE_DIR}/.migration_complete`)                    | [Path layout](../index.md#path-layout-and-migration)                                          |
| State/config files under `/var/lib/zfsutilities/` and `/etc/zfsutilities/` | [JSON config][ds-json], [Session log index][ds-log], [Snapshot name persistence][ds-snapfile] |

---

## ZFS repository and info

### `zfs_repository.py`

Isolates all direct `zfs`/`zpool` subprocess calls. The repository returns
typed dataclasses instead of raw tab-separated strings, which makes the GUI
and tests easy to mock.

**Key classes:**

| Class           | Purpose                                                                                                 |
| --------------- | ------------------------------------------------------------------------------------------------------- |
| `PoolRow`       | One row from `zpool list -H -o name,health,size,alloc,free,cap,ckpoint`                                 |
| `DatasetRow`    | One row from `zfs list -H -o name,creation,type,used,avail,refer,origin,clones,mounted`                 |
| `SnapshotRow`   | One row from `zfs list -t snapshot -H -o ...`                                                           |
| `HoldRow`       | One row from `zfs holds -H <snapshot>`                                                                  |
| `DatasetBlockRow` | One row from `zfs get -H -r -t filesystem,volume recordsize,volblocksize` (name, property, value, source) |
| `LoopPartition` | One mountable entry on a loop device backing a zvol (partition or bare device, with/without filesystem) |
| `ZfsRepository` | Wraps all `zfs`/`zpool` subprocess commands                                                             |

**Key functions:**

| Function                                 | Purpose                                                                                                                                                |
| ---------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `get_default_repository()`               | Returns a module-level default `ZfsRepository` instance                                                                                                |
| `is_dataset_encrypted(path)`             | Return `True` if *path* resides on an encrypted ZFS dataset                                                                                            |
| `validate_dest_mount_chain(dest)`         | Validate that *dest* is reachable through its ZFS mount chain: every covering dataset `mounted=yes` and its path a real mountpoint; refuses unmounted, shadowed, and unverifiable destinations. A dataset ZFS can mount that is left unmounted while its children are mounted is named with a pointer at **Repair Mount Order** instead of "mount it". When its `canmount` cannot be read, the message says so and names the `zfs get canmount` check instead |
| `pool_covering_path(path)`               | Pool of the deepest mounted ZFS filesystem on a local path — the pool an rsync endpoint's files land on, fed to the rate resolver; `None` off ZFS or when the mount state cannot be listed |
| `find_unreachable_mounts(rows=None)`      | Mounted filesystems whose mountpoint path is unreachable (shadowed or orphaned), cause-agnostic; rows carry `kind="unreachable"`; `[]` when mount state cannot be queried |
| `find_unmounted_parents(rows=None)`       | Datasets ZFS can mount that are not mounted while reachable mounted datasets sit beneath their mountpoint; rows carry `kind="unmounted_parent"` and `children`; `[]` when mount state cannot be queried |
| `find_mount_order_problems(rows=None)`    | Every mount-order finding from one listing: `find_unreachable_mounts` rows, then `find_unmounted_parents` rows — what the Dashboard, the Datasets banner, and the repair plan read |
| `mountpoint_unreachable(mountpoint)`     | `True` when the path is missing or not a real mountpoint — the shadowed/orphaned test shared by the detector, the mount-chain check, Unmount, and the repair |
| `mounts_stacked_on(mountpoint)`          | `StackedMount` rows (mountpoint, fstype, source) attached on top of the topmost mount at *mountpoint*, read from `/proc/self/mountinfo` — what keeps a cover from detaching; `None` when the table cannot be read |
| `mount_order_property_fixes(rows)`        | `canmount=on` corrections for `noauto` ancestors of findings and for an unmounted parent itself, so boot mounts parents before children              |
| `mounted_beneath(mountpoint, rows=None, reachable_only=False)` | Mounted filesystems beneath *mountpoint* as `(name, mountpoint)` pairs, shallowest first; `reachable_only` drops unreachable mounts; `None` when mount state cannot be listed — the guard behind Mount, Rewrite Data, and the mount-chain check |
| `lies_beneath(path, mountpoint)`          | `True` when *path* sits strictly beneath *mountpoint*; nothing lies beneath `/`                                                                      |
| `describe_mounted_children(children)`     | `ChildrenText(subject, pronoun)` naming at most three children for a message ("tank/a and tank/b are", "it"/"them")                                  |
| `zvol_device_path(dataset)`              | Return the `/dev/zvol/…` block-device path for a ZFS volume                                                                                            |
| `get_property(dataset, prop)`            | Value of a single ZFS property                                                                                                                         |
| `get_properties(dataset, props)`         | Values for a list of ZFS properties; missing properties return `"-"`                                                                                   |
| `get_properties_recursive(pool, props)`  | The same properties for every dataset under a pool in one `zfs get -r` (dataset → property → value); the Migrate dialog's scope list reads them this way instead of one subprocess per dataset |
| `ZfsRepository.dataset_block_properties(pool)` | `recordsize`/`volblocksize` rows for every filesystem/volume under a pool (Alignment view)                                                        |
| `get_all_properties(dataset)`            | All ZFS properties for *dataset*                                                                                                                       |
| `set_property(dataset, prop, value)`     | Set a ZFS property; returns success/failure                                                                                                            |
| `get_property_source(dataset, prop)`       | Return `(value, source)` of a ZFS property; an empty value stays empty (only the line end is cut)                                                    |
| `inherit_property(dataset, prop)`          | Clear a local ZFS property so it follows its parent again; returns success/failure                                                                       |
| `export_pool_detailed(pool)`             | Export a pool, returning `(success, stderr)` so callers can diagnose failures                                                                          |
| `unmount_filesystem(dataset)`            | Unmount one filesystem, returning `(success, stderr)`                                                                                                  |
| `dataset_for_mountpoint(mountpoint)`     | Resolve the dataset mounted at *mountpoint* (`findmnt` with a `zfs list` fallback)                                                                     |
| `loop_attach(zvol_dev)`                  | Attach a zvol device to a new read-only, partition-scanned loop device (`losetup --find --show --partscan --read-only`), then wait for `udevadm settle` so filesystem types are known before partition listing; returns the `/dev/loopN` path |
| `loop_find(zvol_dev)`                    | Return the loop device currently attached to a zvol device, or `None`                                                                                  |
| `loop_detach(loop_dev)`                  | Detach a loop device (`losetup -d`); returns success/failure                                                                                           |
| `loop_partitions(loop_dev)`              | Parse `lsblk --json` into `LoopPartition` entries (partitions, or the bare device when there is no partition table)                                    |
| `wait_for_device(path, timeout_s=30.0)`    | Wait until a device path exists, or the timeout passes; returns success/failure                                                                          |
| `kernel_messages(since=None)`              | Return the current boot's kernel messages, oldest first (`journalctl`, 15 s timeout); an unreadable or timed-out journal gives an empty list             |
| `block_device_id(path)`                     | Return a block device's id (`st_rdev`), or `None` for a missing path or a plain file                                                                          |
| `loop_attached_backing_ids()`               | Return the device ids behind all attached loop devices, matched by id and never by the listed name (util-linux 2.40 and later list the resolved `/dev/zd` device); returns `None` when `losetup` fails so callers can distinguish a failed read from "nothing attached" |
| `device_mountpoint(device)`              | Return the mountpoint a block device is mounted at, or `None` (`findmnt`)                                                                              |
| `newest_snapshot(dataset)`                 | Return the short name of the dataset's newest snapshot, or `None` when it has none                                                                       |
| `build_create_pool_command()`            | Pure `zpool create` argv builder (by-id paths, topology minimums, ashift, `-O` dataset and `-o` pool options from a pool profile)                       |
| `build_add_vdev_command()`               | Pure `zpool add` argv builder for data and special/log/cache vdevs                                                                                     |
| `build_attach_command()`                 | Pure `zpool attach` argv builder (mirror grow / RAIDZ expansion)                                                                                       |
| `build_replace_command()`                | Pure `zpool replace` argv builder                                                                                                                      |
| `build_detach_command()`                 | Pure `zpool detach` argv builder                                                                                                                       |
| `build_recursive_snapshot_command()`     | Pure `zfs snapshot -r` argv builder for migration snapshots                                                                                            |
| `valid_rate_limit()`                     | Pure rate-grammar validator mirroring `lib/pace_stream.py` (digits plus an optional `k`/`m`/`g`/`t`/`p`/`e` multiplier with optional `i`/`b`); shared by the migration command builder and the Migrate Pool dialog so the GUI never refuses a value the pacer accepts                                                                                                            |
| `parse_rate_limit()`                     | Parse a pacer-grammar rate string into bytes/second through the shared resolver's `pace_stream` (`None` for empty or non-grammar); feeds the Performance tab's % of cap so the numeric view cannot drift from the pacer                                                                                                                        |
| `parse_zfs_bytes()`                      | Parse a `zfs list` human-size field ("0B", "72K", "1.50M") into bytes (`None` for anything else, e.g. `-` when a dataset lacks the snapshot)                                                                                                                               |
| `datasets_written_since(pool, snapshot_bare)` | Quiesce oracle behind the Migrate Pool cutover gate: bytes written per dataset since *snapshot_bare*, from one recursive `zfs list -o name,written@<snap>` query; a dataset without the snapshot maps to `None`; a failed query raises and the caller defers |
| `ZfsRepository.effective_transfer_rate(pools, activity_rate)` | Python seam of per-enclosure rate governance: delegates to the shared resolver `lib/enclosure_rate.py` (min of *activity_rate* and every enclosure cap touched by *pools*; `""` = unlimited; resolver failure fails open to *activity_rate* with a loud WARN). `resolve_rsync_rate` consults it for every backup rsync step                                                                                      |
| `build_migration_send_receive_command()` | Pure `bash -c` argv sourcing `zfs-migrate-send` for a resumable, pv-instrumented migration copy (optional `rate_limit` enforced by the pacer `lib/pace_stream.py`; optional `from_snap` switches the send to an incremental catch-up — `-Rw -I`, or plain `-w -I` when the source is a clone, whose streams must not reference the origin) |
| `build_dataset_migrate_command()` | Pure `bash -c` argv sourcing `zfs-migrate-dataset` for one dataset-migration engine step (`build`, `swap`, `rebuild`, `discard`, `rollback`); validates names, action, policy, and property values; the engine's protocol constants (`DATASET_MIGRATE_ACTIONS`, `DATASET_MIGRATE_OLD_POLICIES`) are defined here, beside the builder, and `dataset_migrate` imports them |
| `build_pool_export_command()`            | Pure `zpool export` argv builder                                                                                                                       |
| `build_pool_import_rename_command()`     | Pure `zpool import <temp> <name>` argv builder; the rename is permanent (written to the pool label), so later imports use the plain one-name form     |
| `build_pool_set_command()`               | Pure `zpool set` argv builder for one pool property (non-default property replay after a migration import-rename)                                      |
| `build_pool_destroy_command()`           | Pure `zpool destroy` argv builder (holding-mode migration only)                                                                                        |
| `build_destroy_dataset_command()`        | Pure `zfs destroy -r` argv builder for dropping migration copies                                                                                       |
| `build_capture_holds_command()`          | Pure `bash -c` argv sourcing `zfsreapplyholds` to capture all snapshot holds under a dataset to a TSV (runs no_lock — the executor holds the pool write lock) |
| `build_release_holds_command()`          | Pure `bash -c` argv sourcing `zfsreapplyholds` to release every hold under a dataset (no_lock), so `zpool destroy` cannot fail on a held snapshot     |
| `build_apply_holds_command()`            | Pure `bash -c` argv sourcing `zfsreapplyholds` to reapply captured holds from a TSV (no_lock)                                                          |

**Called modules / imported helpers:** none (uses `subprocess` directly).

**Data structures consumed / produced:**

| Structure                   | Reference                               |
| --------------------------- | --------------------------------------- |
| `ZfsRepository` dataclasses | [ZfsRepository dataclasses][ds-zfsrepo] |

---

### `disk_repository.py`

Isolates non-ZFS block-device commands used by the Disks tab: `lsblk`,
`/dev/disk/by-id` resolution, and `smartctl`. Methods return typed dataclasses
and degrade gracefully when `smartctl` is missing or a device does not support
SMART.

**Key classes:**

| Class            | Purpose                                                |
| ---------------- | ------------------------------------------------------ |
| `DiskInfo`       | One physical disk from `lsblk --json`                  |
| `DiskInventory`  | Full inventory plus a path -> `DiskInfo` index         |
| `DiskRepository` | Wraps `lsblk`, `find`, and `smartctl` subprocess calls |

**Key methods:**

| Method                | Purpose                                                                                                                                                                                      |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `list_disks()`        | Return disks and their partitions, excluding loops, zvols, and the system boot disk (plus its partitions)                                                                                    |
| `resolve_by_id()`     | Map kernel device paths to the best `/dev/disk/by-id` name                                                                                                                                   |
| `smart_health(path)`  | Return `PASSED`, `FAILED`, or `n/a` for a device (stdout is parsed even on a nonzero smartctl exit — the failing-disk bit accompanies the `FAILED!` verdict) |                                                                                                                                             |
| `smart_wear(path)`    | Return SSD/NVMe wear percentage (0-100) from `smartctl -j -A` JSON, or `None`                                                                                                                |
| `smart_details(path)` | Return `(report, rc)` from `smartctl -a`: the report whenever one was printed (a nonzero exit often *flags problems* in it), `n/a` only when nothing printed; `rc` is the exit status, `None` when smartctl did not run |                                                                                                                                                       |
| `disk_inventory()`    | Combine the above into a single inventory object; SSD/NVMe disks get one combined `smartctl -j -H -A` probe yielding both health and `DiskInfo.wear_percent`, HDDs keep the quick `-H` check. SMART data is probed only on physical devices — partition rows carry blank health and no wear |

**Module-level helper:** `smartctl_rc_reasons(rc)` decodes a smartctl
exit status into its set bits ("disk failing, error-log entries");
unknown bits are named by mask value. `disk_actions` uses it to word
the SMART Details warnings.

**Called modules / imported helpers:**

| Module          | Purpose in this module |
| --------------- | ---------------------- |
| `backup_config` | `log_msg` for warnings |

---

### `enclosure_inventory.py`

Discovers multi-bay disk enclosures as disk groups for per-enclosure rate
governance: USB disks group by the hub directly under a root USB hub, SATA
disks group by PCI controller with the boot disk's controller excluded
(internal boot storage is not an enclosure). Enclosure identity is a short
hash of the sorted member WWNs, so it survives replug and port moves even
though hub/bridge serials repeat across enclosures. Consumed by
[`lib/enclosure_rate.py`](modules.md#enclosure_ratepy), the shared resolver
behind every paced transfer; a direct run prints one line per enclosure for
diagnostics.

**Key classes:**

| Class                | Purpose                                                                                          |
| -------------------- | ------------------------------------------------------------------------------------------------ |
| `EnclosureInfo`      | One discovered enclosure (`id`, `kind` usb/esata, `location`, member disk names, member pools)   |
| `EnclosureInventory` | Thread-safe TTL-cached scan; every subprocess collector (lsblk, udevadm, zpool, boot-disk) injectable |

**Key methods:**

| Method        | Purpose                                                                                                    |
| ------------- | ---------------------------------------------------------------------------------------------------------- |
| `discover()`  | Return enclosures, rescanning only when the TTL (default 30 s) has expired                                 |
| `scan()`      | Discover now, bypassing the cache                                                                          |
| `invalidate()` | Force a fresh scan on the next `discover()` call                                                          |

**Called modules / imported helpers:**

| Module            | Purpose in this module                              |
| ----------------- | --------------------------------------------------- |
| `disk_repository` | Boot-disk resolution (findmnt + lsblk PKNAME chain) |
| `logging_config`  | `log_msg` for warnings                              |

---

### `zfs_capabilities.py`

Runtime OpenZFS release-variation layer. Parses both userland and kernel-module
versions from `zfs version`, gates features on the kernel-module version
(receive-family entries on the smaller of the two), and warns when the two
differ.

**Key classes:**

| Class             | Purpose                                                                                                                                                        |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ZfsVersion`      | Parsed `(major, minor, patch)` tuples for userland and kmod                                                                                                    |
| `ZfsCapabilities` | `supports(name)`, `requires(name)`, and `supports_pool_feature(pool, feature)` pool-feature cross-checks (whitespace-column parsing of `zpool get all` output) |

**Key constants:**

| Constant              | Purpose                                                                                                        |
| --------------------- | -------------------------------------------------------------------------------------------------------------- |
| `FEATURE_MIN_VERSION` | Mapping of feature name to minimum `(major, minor, patch)`; patch matters for `zfs_rewrite` (2.3.4, not 2.3.0); `recv_o_volblocksize` is the receive-family entry, pinned at 2.5.0 — measured absent through 2.4.4 on every j21 probe-matrix leg (Ubuntu 2.2.2, Debian 2.3.9, PVE 2.4.4-pve) |
| `RECEIVE_FAMILY`      | Entries whose `supports()` gate is `min(userland, kmod)` — `zfs receive` runs in userland while the effect lands in the kernel module (the live split stack: 2.3.9 userland over 2.4.4-pve kmod); all other entries stay kernel-module-gated |

**Called modules / imported helpers:**

| Module           | Purpose in this module                                |
| ---------------- | ----------------------------------------------------- |
| `backup_config`  | `log_msg` for warnings                                |
| `zfs_repository` | `ZfsRepository.version_output()` and `pool_get_all()` |

---

### `zfsinfo.py`

Small CLI helper that prints pool, dataset, and snapshot information. It is
the Python equivalent of a few ad-hoc `zpool list` / `zfs list` one-liners.

**Key functions:**

| Function                | Purpose                                     |
| ----------------------- | ------------------------------------------- |
| `get_pools()`           | Return pool health list via `ZfsRepository` |
| `get_datasets(pool)`    | Return dataset tree via `ZfsRepository`     |
| `get_snapshot_counts()` | Return snapshot count per dataset           |
| `print_summary()`       | Print aggregate statistics                  |
| `main()`                | CLI entry point                             |

**Called modules / imported helpers:**

| Module           | Purpose in this module                       |
| ---------------- | -------------------------------------------- |
| `zfs_repository` | `get_default_repository` and row dataclasses |
| `logging_config` | `log_msg`                                    |

**Data structures consumed / produced:**

| Structure                   | Reference                               |
| --------------------------- | --------------------------------------- |
| `ZfsRepository` dataclasses | [ZfsRepository dataclasses][ds-zfsrepo] |

---

### `diagnose_zfs_repository.py`

CLI diagnostic wrapper around `ZfsRepository`. Used to exercise repository
methods directly for troubleshooting.

**Called modules / imported helpers:**

| Module           | Purpose of this module |
| ---------------- | ---------------------- |
| `zfs_repository` | `ZfsRepository`        |

---

### `pool_create.py`

Pure logic for the Disks-page create-pool wizard (see
`pool_create_wizard.py` for the GTK half): disk eligibility and partition
policy, topology validation, pool-name validation, ashift suggestion, and the
RAIDZ capacity estimator. No GTK and no direct subprocess calls — ZFS I/O is
delegated to `zfs_repository` via the app context, and the actual `zpool
create` argv is built by `zfs_repository.build_create_pool_command()`.

**Key classes / constants:**

| Name                | Purpose                                                                                            |
| ------------------- | -------------------------------------------------------------------------------------------------- |
| `TopologySpec`      | One selectable topology (stripe, mirror, raidz1-3, draid, raid10): minimum disks, vdev-width rules |
| `TOPOLOGIES`        | Registry of selectable topology names to `TopologySpec`                                            |
| `EligibilityResult` | Why a disk or partition is usable or not (in-use pool match, partition policy)                     |
| `CapacityEstimate`  | Raw vs effective capacity result of `estimate_effective_capacity()`                                |
| `MAX_POOL_NAME_LEN` | Pool-name length limit (temp migration names append a suffix under it)                             |
| `SOLID_STATE_TYPES` | Disk rotational types that get the SSD/NVMe ashift suggestion                                      |

**Key functions:**

| Function                        | Purpose                                                                                                                                          |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `disk_eligibility()`            | Decide whether a disk/partition may be used for a new pool (in-use, boot-disk, alias matching)                                                   |
| `_apply_partition_policy()`     | Whole-disk vs partition usage rules for the selected disks                                                                                       |
| `validate_vdev_selection()`     | Topology-specific vdev composition checks (widths, mirrors, mixed sizes)                                                                         |
| `validate_raid10_count()`       | RAID10 requires an even disk count of at least four                                                                                              |
| `validate_pool_name()`          | Name syntax, reserved words, length, and collision checks                                                                                        |
| `recommend_ashift()`            | Recommended pool blocksize (ashift): defaults to 12 (4096 bytes); prior-pool label or reported-sector evidence can only raise it, never lower it |
| `estimate_effective_capacity()` | Effective capacity estimator for redundancy layouts                                                                                              |

**Called modules / imported helpers:**

| Module              | Purpose in this module                      |
| ------------------- | ------------------------------------------- |
| `disk_repository`   | `DiskInfo`                                  |

---

### `pool_growth.py`

Pure policy logic for the Disks-page pool-growth operations: attach,
replace, detach, and infrastructure-vdev additions. No GTK and no direct
subprocess calls — the only function that reads live ZFS state,
`scrub_blocks_pool_op`, takes the repository as a parameter (mirroring how
`pool_create.py` is pure logic). Complements the pure argv builders in
`zfs_repository` (`build_add_vdev_command`, `build_attach_command`,
`build_replace_command`, `build_detach_command`), which enforce by-id paths and
topology minimums.

**Key functions:**

| Function                    | Purpose                                                                               |
| --------------------------- | ------------------------------------------------------------------------------------- |
| `classify_attach_target()`  | Classify a topology-tree selection: stripe-to-mirror, mirror grow, or RAIDZ expansion |
| `classify_replace_source()` | Classify a topology-tree selection as a replaceable disk member                       |
| `assess_detach()`           | Mirror-leaf-only detach assessment with redundancy/irreversibility warnings           |
| `validate_replace_pair()`   | Replace validation; flags a smaller-than-source replacement                           |
| `validate_infra_vdev()`     | special/log/cache rules: special must be a mirror, cache cannot be                    |
| `scrub_blocks_pool_op()`    | Refuse a pool operation while the pool's scrub is SCANNING or PAUSED                  |
| `resolve_member_by_id()`    | Map a `zpool status -P` leaf path to its `/dev/disk/by-id` form                       |
| `mixed_size_warning()`      | Warn when vdev members differ in size                                                 |
| `infra_vdev_notes()`        | Tailored explainer lines per infrastructure vdev kind                                 |

**Called modules / imported helpers:**

| Module            | Purpose in this module                                      |
| ----------------- | ----------------------------------------------------------- |
| `pool_create`     | `TOPOLOGIES`, `validate_vdev_selection` (eligibility reuse) |
| `scrub_manager`   | Pool scrub state reads                                      |
| `zfs_repository`  | `TopologyNode`                                              |
| `disk_repository` | `DiskInfo`                                                  |
| `backup_config`   | `log_msg`                                                   |

---

### `pool_migrate.py`

Pure-logic helpers for copy-based pool migration (the Disks-page Migrate Pool
wizard's logic half). No GTK and no direct subprocess calls; command
construction is delegated to the migration argv builders in
`zfs_repository`. Migration exists because ZFS cannot change a vdev's
redundancy class in place (stripe to raidz, mirror to raidz, width or ashift
changes): snapshot the source pool, replicate every top-level dataset to a
destination (a new pool built on selected disks, or an existing holding pool
with enough free space), verify the copy, then cut over by exporting the
source pool and re-importing the migrated pool under the source pool's name —
a permanent rename written to the pool label, so every later import uses the
plain one-name form — so every `pool/dataset` path is preserved. A holding
pool is a temporary waystation, never consumed or renamed: only the reserved
`migrate_<source>` namespace inside it is destroyed at cutover. Before the
export, the plan takes a second, cutover snapshot (the migration snapshot's
name with a `-cutover` suffix) and sends one incremental `-Rw -I` stream per
top-level dataset from the migration snapshot to it, so writes made while
the copy ran are not lost. Snapshot holds
never travel in send streams, so the plan also captures the source pool's
holds after the outward verify step and reapplies them once the migrated pool
carries the source pool's name again; in holding mode a release step runs
after capture and before the source destroy (held snapshots cannot be
destroyed, so `zpool destroy` would fail while any hold remains). When the
user kept non-default pool properties checked, the plan also gains a
reapply step right after the import-rename that replays them with
`zpool set` (`STEP_REAPPLY_POOL_PROPS`).

**Key functions:**

| Function                         | Purpose                                                                                                                    |
| -------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `migration_snapshot_name()`      | Bucket-less `@migrate-<timestamp>` name (retention never prunes it)                                                        |
| `migration_snapshot_bare_name()` | Strip the leading `@` for the zfs argv builders                                                                            |
| `cutover_snapshot_name()`        | Cutover catch-up snapshot name: the migration snapshot's name with a `-cutover` suffix                                     |
| `vmids_from_zvols()`             | Map Proxmox zvol names (`vm-<id>-disk-<n>`) to `{vmid: zvols}` for the running-VM check                                    |
| `generate_temp_pool_name()`      | Valid unused temporary pool name (`<source>_mig`, `_mig2`, …)                                                              |
| `holding_migration_namespace()`  | Reserved holding-pool dataset namespace (`migrate_<source>`) so holding copies can never collide with backup/offsite paths |
| `plan_migration_steps()`         | Ordered `MigrationStep` plan for new-disks or holding-pool mode, including the cutover catch-up, hold capture/release/reapply, and pool-property replay steps |
| `check_destination_capacity()`   | Refuse/warn when destination free space is short of source allocated                                                       |
| `verify_trees_match()`           | Per-dataset `used`-bytes comparison between source and migrated trees                                                      |

**Called modules / imported helpers:**

| Module            | Purpose in this module                                           |
| ----------------- | ---------------------------------------------------------------- |
| `pool_create`     | `validate_pool_name`, `MAX_POOL_NAME_LEN` (temp-name generation) |
| `snapshot_naming` | Canonical UTC+Z timestamp for the migration snapshot name        |

---

### `pool_migrate_dialogs.py`

GTK dialog and execution handler for Migrate (see `pool_migrate.py`). A scope
choice at the top of the dialog switches between **Whole pool** — Migrate Pool,
the copy-based pool-expansion path described here — and **Selected datasets**
(see `dataset_migrate_dialogs.py`). The Datasets page's **Migrate…** button
opens the dialog on the Datasets scope with the selection ticked; Rewrite Data
reaches the same executor through `rewrite_handoff.py` when `zfs rewrite`
cannot run, and reuses `pending_migrations_for()` (the unfinished migrations
of a pool) from here. The pool
scope collects the source
pool and destination mode (new disks + topology, or an existing holding
pool), shows the full step plan, and gates the run behind typed confirmation
of the source pool name. Execution is three runner phases: the copy phase
(recursive migration snapshot, one resumable `zfs-migrate-send` step —
`zfs send -Rw` received with `zfs receive -u -F -s -v`, with `pv` in the
pipeline and an optional bandwidth limit — per top-level dataset, then
per-dataset tree verification), the catch-up phase (a recursive cutover
snapshot — migration snapshot name + `-cutover` — plus one incremental
`zfs send -Rw -I` per top-level dataset from the migration snapshot to it,
so writes made while the copy ran are not lost), and the destructive
phase (export the source pool — the only export; the holding pool stays
online for the whole cutover — then re-import the migrated pool under the
source pool's name (new disks) or destroy/rebuild/copy-back/swap (holding
pool)). The catch-up phase starts only after a second typed confirmation,
preceded by a layout re-check: the source pool's dataset layout is
re-read, and a change since the review aborts the cutover with the copy
left in place for a re-run. The destructive phase starts only after four
gates in order: the enforced quiesce gate (no dataset written since the
cutover snapshot — verified through `written@cutover`, not assumed; a
still-written dataset triggers a refusal dialog naming each writer and
amount, with Re-check to re-query and Defer to keep everything in place,
and an unverifiable query defers too, since an unreadable answer is not a
quiesced pool), the running-VM warning (the pool's zvols are scanned for
running Proxmox VMs — `qm status` locally, or on the compute host over
SSH in two-node mode; any running VM triggers a warning dialog listing
the VM IDs and their disks that must be declined until they are stopped),
the disruptive-steps confirmation (every remaining step listed verbatim;
downtime begins with them), and a proactive export preparation (mounted
filesystems unmounted, remaining blockers — busy processes, iSCSI LUNs,
shares — refused with a blocker dialog; a bare export is never
attempted). Only writes made after the cutover snapshot — the seconds
between it and the export — can be lost. In holding
mode the user chooses the rebuild disks: the source pool's data members
(pre-selected, since the cutover destroy frees them) plus any eligible
unused disks, so the new topology may use the old disks, new disks, or any
mix; former infra-vdev members are listed but start unchecked (each labeled
with the class it served), so one joins the data vdevs only by a deliberate
tick; disks left unselected simply stay free. Holding-mode
copies land under `<holding>/migrate_<source>/<dataset>` and the cutover
removes that namespace with a single destroy. Aborting before the cutover
loses nothing (the source pool is untouched); after the source destroy in
holding mode the verified copy remains on the holding pool and the resumable
copies can be re-run to finish. Before anything starts, the
handler re-reads the source pool's dataset layout and aborts with an
explanation when it changed after the review. The pool
hosting the root filesystem is never offered; every phase holds a `zlm`
write lock on the source pool.

Snapshot holds are preserved end to end. The executor creates a TSV
(`tempfile.mkstemp`) before the run; the copy phase ends by capturing every
hold on the source pool into it (`reapplyholds_capture`, run with locking
skipped since the executor already holds the pool write lock). Holding-mode
cutover releases all source holds after capture and before the destroy
(held snapshots cannot be destroyed); the last destructive step reapplies
the captured holds once the migrated pool has been imported under the
source pool's name, and a non-fatal step removes the TSV. The TSV is never
applied to the holding tree, so the namespace destroy cannot fail on a
hold. A copy-phase or catch-up failure or cancel discards the TSV (nothing
destructive ran); on destructive-phase failure or cancel the TSV is kept
and its path logged with the
manual `zfsreapplyholds --apply` command; holds placed on the source while a
migration is running (after the capture step) are not preserved.

Non-default pool properties survive the migration too. When the dialog
opens, the source pool's properties are read with their SOURCE column and
filtered (`pool_profiles.replayable_pool_properties`) down to the locally
set ones outside the curated profile set; the dialog shows each as a
checkbox (all checked by default), and the destructive phase replays the
checked subset with one non-fatal `zpool set` step per property, right
after the import-rename — by then the data is already migrated, so a
refused property is logged and skipped rather than failing the cutover.

**Key functions:**

| Function                     | Purpose                                                                                  |
| ---------------------------- | ---------------------------------------------------------------------------------------- |
| `show_migrate_dialog()`     | Run the dialog; returns a `MigrationRequest`, a `DatasetMigrationRequest`, or None |
| `build_request()`            | Build the execution request from a validated dialog state                                |
| `build_migration_steps()`    | Build the (copy, catch-up, destructive) `BashStep` lists for a request                    |
| `_apply_origin_defaults()`   | Derive the Match-origin pseudo-profile, data-vdev topology default, and replayable-property set from the source pool |
| `_source_layout_changed()`   | Compare the request's dataset list against a fresh pool listing; abort reason when stale (checked at start and again after the copy phase) |
| `_source_pool_data_member_disks()` | Source-pool data-vdev member disks only (infra-vdev leaves excluded; drives the holding-mode pre-selection) |
| `_running_vms_on_pool()`     | Map the pool's zvols to running Proxmox VMs (`qm status` locally or over SSH on the compute host; failures are non-fatal) |
| `running_vm_using_volume()` | Return the ID of the VM running on one volume, on the same evidence as `_running_vms_on_pool()`; the Datasets page refuses a running VM's live disk with it |
| `_show_running_vms_warning()` | y/n warning dialog listing running VMs and their disks; declines defer the cutover     |
| `_show_quiesce_refusal()`    | Quiesce-gate refusal dialog naming each dataset written since the cutover snapshot; Re-check re-queries, Defer preserves the migration state |
| `_prepare_pool_export()`     | Proactive export preparation: collect blockers, unmount safe filesystems, refuse with a blocker dialog when survivors remain (reuses the Pools-page export machinery) |
| `on_migrate()`               | Migrate handler (`preselected_datasets` = the Datasets page's selection, the user's pick: then the Disks-page selector is not consulted): gates, data gathering, unfinished-migration recovery, then the pool scope's three-phase runner execution |
| `on_datasets_migrate()`      | Datasets-page action: the selected dataset rows (one pool, or a refusal naming the pools) open the dialog on the Datasets scope |
| `on_combo_changed()`         | Combo handler shared with the Datasets scope: stores the active text on a named state attribute and refreshes the review |
| `_pending_migrations()`      | Migrations of the source pool that did not finish (state file or leftover copy); offered for recovery first and held back from the Datasets scope |
| `_on_scope_toggled()`        | Scope radio handler: records the scope and refreshes the review                        |

**Called modules / imported helpers:**

| Module                | Purpose in this module                                        |
| --------------------- | ------------------------------------------------------------- |
| `pool_migrate`        | Step planning, capacity checks, snapshot/temp-name generation |
| `dataset_migrate_dialogs` | The Datasets scope's widgets and the dataset-migration executor |
| `pool_growth_dialogs` | Shared disk picker and typed-entry handlers                   |
| `pool_profiles`       | Origin-derived defaults, blocksize labels, option builders    |
| `zfs_repository`      | Migration argv builders                                       |
| `zfs_lock_manager`    | Source-pool write lock across both phases                     |

---

### `pool_profiles.py`

Pure-logic pool-profile helpers — the pool-scope counterpart of
`workload_profiles.py`. A pool profile bundles the settings that shape a pool
at creation: the blocksize (`ashift`, creation-only), the curated settable
pool properties written explicitly as `-o` (so pools never depend on drifting
`zpool create` defaults), and the root filesystem's `-O` properties. Used by
the Create Pool wizard and Migrate Pool (where the default is the
origin-derived "Match origin pool" pseudo-profile). No GTK and no direct
subprocess calls.

**Key constants:**

| Constant               | Purpose                                                                                          |
| ---------------------- | ------------------------------------------------------------------------------------------------ |
| `POOL_PROPERTIES`      | The curated pool properties written as `-o` at create (autotrim, autoexpand, autoreplace, failmode, multihost, listsnapshots, delegation) |
| `POOL_PROPERTY_VALUES` | Allowed literal values per curated property (editors offer these as choices)                     |
| `BLOCKSIZE_CHOICES`    | Profile blocksize vocabulary: `recommended`, `auto`, `512 bytes`, `4096 bytes`, `8192 bytes`     |
| `ASHIFT_BY_LABEL` / `LABEL_BY_ASHIFT` | Translate between choice labels and ashift values (9/12/13)                      |
| `MATCH_ORIGIN_PROFILE` | Name of the Migrate Pool pseudo-profile (never saved; resolved from the origin pool at open)     |

**Key functions:**

| Function                             | Purpose                                                                                                          |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------------- |
| `pool_properties_for_profile()`      | Curated pool properties from a profile dict                                                                      |
| `pool_options_for_profile()`         | The same as ordered `-o` `(property, value)` pairs for `build_create_pool_command`                               |
| `filesystem_properties_for_profile()` / `filesystem_options_for_profile()` | Root `-O` properties, as dict / ordered pairs                                     |
| `resolve_blocksize()`                | Map a profile blocksize choice to an ashift (`recommended` resolves through `recommend_ashift`; `auto` stays unset so ZFS decides) |
| `blocksize_label_for_ashift()`       | Human label for an ashift (None → `auto`)                                                                        |
| `blocksize_below_recommendation()`   | Whether a chosen ashift is below the disk recommendation (drives the Migrate Pool warning)                       |
| `validate_profile()`                 | Structural validation of a profile dict (used by both wizards and the editor)                                    |
| `origin_profile()`                   | Build the "Match origin pool" pseudo-profile from the origin pool's ashift, curated pool properties, and root live properties |
| `infra_vdev_classes()`               | special/log/cache/spare classes in a topology tree (drives the not-recreated warning and post-cutover reminder)   |
| `data_vdev_leaves()`                 | Data-vdev leaf paths of a topology tree, infra classes excluded (drives the holding-mode pre-selection)          |
| `replayable_pool_properties()`       | Filter `zpool get all` `{prop: (value, source)}` results down to the locally set, non-curated properties Migrate Pool replays with `zpool set` |

**Called modules / imported helpers:** none (stdlib only).

**Data structures consumed / produced:**

| Structure         | Reference                          |
| ----------------- | ---------------------------------- |
| Pool profile objects | [pool_profiles][ds-poolprofiles] |

---

### `pool_profile_dialogs.py`

GTK manager and editor dialogs for pool profiles (Advanced: Manage Pool
Profiles on the Disks page), mirroring the workload-profile dialog idiom:
seeded built-ins are immutable (delete is refused; edits must be saved under
a new name or over an existing custom profile with a Yes/No confirm), and
Reset to Defaults discards custom profiles and restores the seeds. Pool
properties are picked from their allowed values plus "(not set)"; filesystem
properties are free text with the workload-profile vocabulary.

**Key functions:**

| Function                          | Purpose                                                    |
| --------------------------------- | ----------------------------------------------------------- |
| `show_manage_pool_profiles_dialog()` | Manager: list, add, edit, delete, reset                    |
| `show_pool_profile_editor_dialog()`  | Add/edit dialog with validation loop and overwrite confirm |

**Called modules / imported helpers:**

| Module            | Purpose in this module                          |
| ----------------- | ------------------------------------------------ |
| `feature_config`  | Pool-profile quintet (get/save/delete/reset)    |
| `pool_profiles`   | Property schema, blocksize choices, validation  |
| `workload_profiles` | `LIVE_PROPERTIES` for the root `-O` entries    |
| `gui_helpers`     | Dialog helpers                                  |
| `logging_config`  | `log_msg`                                       |

---

## Command builders and runners

### `command_builders.py`

Builds the `bash` command strings and `BashStep` objects used by the backup,
offsite, restore, and retention runners.

**Key class:**

| Class      | Purpose                                                                      |
| ---------- | ---------------------------------------------------------------------------- |
| `BashStep` | A single executable step: `command` list, `description`, `is_rsync`, `fatal` |

**Key functions:**

| Function                                                           | Purpose                                                                                                                                                                                                        |
| ------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `parse_rsync_endpoint(endpoint)`                                   | Split an rsync endpoint into host and path: `host:path` is remote, anything else a local path, and this host's own name means local. A leading `root@` is dropped, because the product connects as root and adds `root@` itself. Any other user raises `RsyncEndpointError`, because every connection a step makes runs as root |
| `rsync_endpoint_problem(source, dest)`                             | The WARN text for the first endpoint a step cannot serve — it names the field, the user, and the accepted form — or `""` when both can be served. The runners call it before a pull or the keys copy is parsed or built |
| `prepare_rsync_destination(source, dest, dryrun)`                  | Fence a local rsync destination: validate its ZFS mount chain (refusing shadowed/unmounted/unverifiable chains) and create a missing destination directory below the deepest dataset mountpoint (never in dry-run) |
| `resolve_rsync_rate(source, dest, activity_rate="", repository=None)` | Effective rate for an rsync step — the rsync side of "the lower wins": the minimum of the activity rate (the job's `transfer_rate_limit`) and the enclosure caps of the pools the step touches locally (destination of a pull, source of a push, both ends of a local copy), resolved through `ZfsRepository.effective_transfer_rate` and failing open the same way. Logs every rate the operator did not type (cap applied; for a remote→remote step also the average limiter and rsync's 1K floor or 2T ceiling). `None` after a WARN when the rate is outside the pacer grammar, or when `lib/rsync-paced-rsh` is missing for a shape that needs it — the step is then skipped |
| `rsync_bwlimit(rate)`                                              | Translate a pacer-grammar rate into rsync's `--bwlimit=<whole KiB>K`; the rate is parsed by the one parser the pipelines use and re-emitted in whole KiB because rsync's own grammar differs (bare digits are KiB/s there, `MB` is 1000-based, `E` is unknown). Floors between the bounds so a pull never runs above the configured rate; clamps to the bounds outside them; raises `ValueError` on invalid grammar (zero included — rsync reads 0 as "no limit"). Serves only the remote→remote shape, the one `lib/rsync-paced-rsh` cannot carry |
| `paced_rsh_path()`                                                 | Path of `lib/rsync-paced-rsh` (found with `path_utils.find_script` the way `zfs_repository` finds `enclosure_rate.py`), or `None` when it is not installed |
| `build_rsync_command(source, dest, remote_log_path=None, excludes=None, rate_limit="")` | Build an rsync pull/push command carrying the excludes and, when *rate_limit* is set, the paced transport `--rsh='<lib/rsync-paced-rsh> <rate>'` for every shape this host streams (a local copy is presented remote-style: `--local` transport, `localhost:` destination, `--whole-file`) and `--bwlimit` only for a remote→remote step; when a remote log is configured, the pipeline prefixes every appended line with the producing host's `[hostname]` tag                                                                                                                      |
| `build_send_receive_command(...)`                                  | Build the `bash` command for a ZFS send/receive step                                                                                                                                                           |
| `build_pre_backup_command(cmd)` / `build_post_backup_command(cmd)` | Wrap user pre/post commands                                                                                                                                                                                    |
| `build_backup_prune_command(...)`                                  | Build a non-fatal prune `BashStep` that prunes only the datasets the backup's active send/receive steps back up (destination names re-derived at prune time via `zfscleanup`'s explicit `prune_datasets` mode), plus each step's property-manifest store when it exists |

**Called modules / imported helpers:**

| Module           | Purpose in this module                                         |
| ---------------- | -------------------------------------------------------------- |
| `zfs_repository` | `validate_dest_mount_chain` behind `prepare_rsync_destination`; `parse_rate_limit`, `pool_covering_path`, and `ZfsRepository` behind `resolve_rsync_rate` and `rsync_bwlimit` |
| `path_utils`     | `find_script` locates `lib/rsync-paced-rsh` for the paced transport      |
| `logging_config` | `log_msg` for the fence's WARN/INFO messages and the rate announcements     |

**Data structures consumed / produced:**

| Structure  | Reference               |
| ---------- | ----------------------- |
| `BashStep` | [BashStep][ds-bashstep] |

---

### `session_log.py`

Low-level, stateless helpers for per-run session log files. Used by both the
GUI runner (`backup_runner.py`) and the headless profile runner
(`profile_runner.py`) so both paths create, append, and truncate logs the same
way.

**Key functions:**

| Function                                       | Purpose                                               |
| ---------------------------------------------- | ----------------------------------------------------- |
| `create_session_log_file(tab_type, name=None)` | Create a timestamped log file under `SESSION_LOG_DIR` |
| `write_raw_line(session_log_file, line)`       | Append a raw subprocess line with a timestamp and this host's `[hostname]` tag |
| `write_session_trailer(...)`                   | Write the `# END` trailer and update the log index    |
| `maybe_truncate_session_log(...)`              | Enforce the configured session-log size cap           |

**Called modules / imported helpers:**

| Module           | Purpose in this module             |
| ---------------- | ---------------------------------- |
| `config_core`    | `SESSION_LOG_DIR`                  |
| `log_index`      | `LogIndex` for cached log metadata |
| `logging_config` | `log_msg`, `truncate_session_log`  |

**Data structures consumed / produced:**

| Structure         | Reference                   |
| ----------------- | --------------------------- |
| Session log files | [Session log index][ds-log] |
| Session log index | [Session log index][ds-log] |

---

### `backup_runner.py`

Runs a list of `BashStep` objects asynchronously. Manages the session log,
progress parsing, cancellation, and final history/log-index entries.

**Key class:**

| Class          | Purpose                                                          |
| -------------- | ---------------------------------------------------------------- |
| `BackupRunner` | Async runner for GUI-initiated backup/offsite/restore operations |

**Internal flow:**

1. `prepare_session_log()` uses `session_log.create_session_log_file()` to
   create a timestamped log under `SESSION_LOG_DIR`.
2. `start()` spawns each step in a PTY so output can be streamed.
3. `_on_stdout()` / `_on_stderr()` parse `pv`/`zfs receive` progress and
   append raw lines to the log via `session_log.write_raw_line()`.
4. `_write_session_trailer()` uses `session_log.write_session_trailer()` to
   write the `# END` trailer and update the log index.
5. `_maybe_truncate_session_log()` uses `session_log.maybe_truncate_session_log()`
   to enforce the configured size cap.

**Completion contract:** the `on_complete` callback passed to `start()` is
invoked as `on_complete(cancelled=False, rc=<result code>)` when the run ends
on its own — `rc` is `0` on success, non-zero when a fatal step failed or the
runner aborted unexpectedly. Cancel/abort paths invoke it as
`on_complete(cancelled=True)` (`rc` defaults to `None`). `_finish()` logs
`INFO: <label> complete` only when `rc == 0` and `WARN: <label> failed (rc=N)`
otherwise, so completion messages in the log always reflect the real result.

**Input-hold protocol:** `_spawn_process()` arms the numbered input-hold
protocol for every job it launches (`ZFSUTILITIES_INPUT_HOLD=Y`, plus this
package on `PYTHONPATH` so Python jobs can `import input_hold`). The job
reads its answers from the pseudo-terminal that
`input_channel.open_silent_pty()` opens with echo off. The runner
intercepts `ZFSU-INPUT-REQ`/`ZFSU-INPUT-ACK` marker lines from the merged
output before display and session-log writes and forwards them to the GUI
through the optional `input_event_func` constructor callback; step exit,
cancel, and finish emit a `clear` event so no hold outlives its process.
`step_active` reports whether the current step subprocess is alive (the
routing backstop for prompts from jobs that do not use the helpers), and
`log_input()` writes an operator-input line to this runner's session log so
input exchanges are attributed to the runner being answered.

**Cancel stops the whole step:** each step is spawned as a session of its
own (`start_new_session=True`), so the step shell and every process it
started form one process group. A transfer pipeline (`zfs send`, the pacer,
`zfs receive`) belongs to that group. `cancel()` sends SIGTERM to the group
and returns at once; the runner's regular 250 ms check (`_check_stopping()`)
watches it. SIGKILL follows a group still alive after
`process_control.KILL_AFTER_SECONDS`, and the run ends at
`process_control.BOUND_SECONDS` at the latest. `process_control.py` holds
both bounds and names any process still alive at the bound. A `start()`
that arrives during a stop is queued and runs once the stop has ended.

**Called modules / imported helpers:**

| Module             | Purpose in this module                              |
| ------------------ | --------------------------------------------------- |
| `session_log`      | Create, append, truncate, and finalize session logs |
| `logging_config`   | Session log context, `log_msg`                      |
| `log_index`        | `LogIndex` for updating cached log metadata         |
| `backup_history`   | Build and append history entries                    |
| `command_builders` | `BashStep`                                          |
| `input_channel`    | Marker regex, line assembler, and the job's pseudo-terminal of the input-hold protocol |
| `process_control`  | Signal and inspect the step's process group         |

**Data structures consumed / produced:**

| Structure         | Reference                    |
| ----------------- | ---------------------------- |
| `BashStep`        | [BashStep][ds-bashstep]      |
| Session log files | [Session log index][ds-log]  |
| Session log index | [Session log index][ds-log]  |
| Backup history    | [Backup history][ds-history] |

---

### `process_control.py`

Stops the processes this application started, with a bound on every wait. A
step runs as its own process group (the shell plus every process it
started), and every stop here addresses the whole group: stopping the shell
alone leaves a transfer running with no owner and no lock.

**Key functions:**

| Function             | Purpose                                                                 |
| -------------------- | ----------------------------------------------------------------------- |
| `terminate_pid()`    | SIGTERM, wait up to a timeout, then SIGKILL; returns True once gone (the single-instance check in `main.py` uses it) |
| `step_group_id()`    | A pid's process group when the pid leads a group of its own, else `None` |
| `signal_group()`     | Send a signal to every process in a group; False when the group is gone |
| `group_members()`    | `(pid, name, state, wait channel)` for each live member; zombies count as gone |
| `kill_warning()`     | Log line for the moment SIGKILL follows an ignored SIGTERM |
| `survivor_warnings()`| Log lines naming each process still alive at the bound                |

**Constants:** `KILL_AFTER_SECONDS` (10) is how long a signalled group gets
to end on SIGTERM; `BOUND_SECONDS` (15) is when the caller stops waiting and
reports what is still alive.

**Called by:** `main.py`, `backup_runner.py`, `profile_runner.py`,
`zfsutilities_gui.py`. The group functions only signal and look, so a caller
that owns an event loop keeps the wait in its own periodic check.

---

### `input_channel.py`

Shared transport of the numbered-prompt (input-hold) protocol. The GUI
runner, the profile runner, and the Run Now supervisor all parse the same
marker lines, so the definitions live here. Dependency-free: the profile
runner runs on hosts without GTK and must be able to import it.

**Key functions / classes:**

| Name                    | Purpose                                                                                             |
| ----------------------- | --------------------------------------------------------------------------------------------------- |
| `INPUT_MARKER_RE`       | Matches one `ZFSU-INPUT-REQ` / `ZFSU-INPUT-ACK` marker line                                          |
| `parse_marker(line)`    | Splits a marker into `(kind, uuid, text)`; `None` for any other line                                |
| `LineAssembler`         | Reassembles a pipe's 8 KiB reads into whole lines, so a marker split across reads still parses      |
| `open_silent_pty()`     | Opens a pseudo-terminal pair for a job's stdin with echo off, for `BackupRunner` (a tab job) and the Schedule page (a Run Now child); raises `OSError` when none can be prepared |
| `ACK_REASON_UNANSWERED` | The reason an ACK carries when its question was released without an answer                           |

---

### `input_hold.py`

Python twin of the bash `ask_yn`/`ask_line` input-hold helpers in
`bashinit`, for jobs and user scripts the GUI launches. Dependency-free
(no GUI imports) so any Python child process can use it; when
`ZFSUTILITIES_INPUT_HOLD` is unset it prompts normally via `input()` and
emits nothing. Under the protocol it carries the same two rules as the bash
helpers ([conventions](../developer-guide/conventions.md#unanswered-questions-and-closed-channels)):
a held question is released as unanswered when
`ZFSUTILITIES_INPUT_HOLD_TIMEOUT` runs out, and a closed answer channel ends
the job with exit status 9.

**Key functions:**

| Function                    | Purpose                                                       |
| --------------------------- | ------------------------------------------------------------- |
| `hold_active()`             | True when running under the GUI input-hold protocol           |
| `unattended()`              | True once a question of this run ran out of time              |
| `ask_yn(prompt, default=..)`| Yes/no question; re-asks invalid answers under the same uuid  |
| `ask_line(prompt)`          | One free-text line, returned verbatim                         |

---

### `input_requests.py`

GUI-side registry of outstanding numbered input requests and the routing
ladder for operator replies (MVS console model). Pure logic, no GTK
imports, so the ladder is unit-testable with fake runners.

**Key class / functions:**

| Name                 | Purpose                                                        |
| -------------------- | -------------------------------------------------------------- |
| `InputRequestRegistry`| Assigns monotonic numbers, updates re-asked prompts in place, releases on ack/clear |
| `parse_user_input(text)` | Splits a reply into (number, answer); `"3 y"` → `(3, "y")`  |
| `sole_live_runner(runners)` | The single runner with a live step, or `None` when ambiguous |

---

### `offsite_runner.py`

Offsite-specific command building and pool detection.

**Key functions:**

| Function                          | Purpose                                                |
| --------------------------------- | ------------------------------------------------------ |
| `detect_offsite_pool(candidates)` | Find the first online pool in the candidate list       |
| `build_offsite_step_command(...)` | Build an offsite send/receive step with optional holds; with sibling-step context, an onward leg forces `property_manifest='N'` and adds the manifest datasets to the step's includes |
| `is_onward_leg(source, steps, backup_dests)` | True when a step's source is itself a configured backup destination (the zfssendoffsite step-4 shape) |
| `discover_manifest_stores(source)` | List the `zfsutilities-manifests` datasets that exist under a source (depth-2 listing) |
| `manifests_include_patterns(includes, stores, source)` | Pick which manifest datasets ride an onward leg (anchored includes name their pool; unanchored ones ride all stores) |

**Called modules / imported helpers:**

| Module             | Purpose in this module            |
| ------------------ | --------------------------------- |
| `command_builders` | `BashStep`, `_dryrun_assignments` |
| `logging_config`   | `log_msg`                         |

**Data structures consumed / produced:**

| Structure                                         | Reference               |
| ------------------------------------------------- | ----------------------- |
| `BashStep`                                        | [BashStep][ds-bashstep] |
| Offsite candidate pool list (JSON config `pools`) | [JSON config][ds-json]  |

---

### `restore_runner.py`

Computes restore destination paths and builds the restore `BashStep`. The
payload sources `zfsreplayprops` and — with the advanced `replay_properties`
variable, default `Y` — replays each restored dataset's captured property
manifest after Part 2, before the iSCSI helper; it also sets
`property_manifest='N'` so restore targets never grow manifest stores. With
the advanced `receive_encryption='Y'` (plus `receive_keylocation`), the
preamble opts the initial full-copy receives into encryption and sets
`propmanifest_skip_keylocation='Y'` so the replay never repoints those
datasets' keylocation away from the restore key.

**Key functions:**

| Function                                   | Purpose                                            |
| ------------------------------------------ | -------------------------------------------------- |
| `compute_auto_destination(...)`            | Derive default destination by stripping qualifiers |
| `compute_restore_params(sourcefs, destfs)` | Compute send/receive parameters for restore; a destination that shares no source-path suffix is a rename (every component stripped, destfs is the whole typed destination) |
| `build_restore_command(...)`               | Build the `bash` command for a restore operation   |

**Called modules / imported helpers:**

| Module             | Purpose in this module            |
| ------------------ | --------------------------------- |
| `command_builders` | `BashStep`, `_dryrun_assignments` |
| `logging_config`   | `log_msg`                         |

**Data structures consumed / produced:**

| Structure  | Reference               |
| ---------- | ----------------------- |
| `BashStep` | [BashStep][ds-bashstep] |

---

### `profile_runner.py`

Runs one saved profile from its JSON file, step by step. cron starts it for
scheduled runs; the Schedule tab's Run Now button and operators
(`--ignore-schedule`) start it for immediate runs. It reuses much of the same
logic as the GUI runners but writes its own session logs and history entries.

**Key functions:**

| Function                                                         | Purpose                                                                                                                                                                      |
| ---------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `run_backup_profile(profile)`                                    | Build and run a backup profile; every rsync step (pulls and the keys copy) is refused up front when an endpoint names a user other than root (`rsync_endpoint_problem`), gets its rate from `resolve_rsync_rate`, and a refused step marks the run rc=11 like any other refused pull |
| `run_offsite_profile(profile)`                                   | Build and run an offsite profile                                                                                                                                             |
| `run_restore_profile(profile)`                                   | Build and run a restore profile                                                                                                                                              |
| `run_retention_profile(profile)`                                 | Run retention/cleanup for configured pools                                                                                                                                   |
| `run_scrub_profile(profile)`                                     | Queue and poll scrubs for configured pools                                                                                                                                   |
| `_check_weekday_ordinal(weekday_field)`                          | Runtime guard for weekday ordinal expressions                                                                                                                                |
| `_run_is_interactive()`                                          | True when the run has an answer channel: `ZFSUTILITIES_INPUT_HOLD=Y` in the environment, or a terminal on the runner's stdin                                                 |
| `_run_command(step, session_log_file=None)`                      | Run one `BashStep`. A headless run stamps `ZFSUTILITIES_HEADLESS=Y` and gives the step `/dev/null` as stdin. An interactive run passes its answer channel on by inheritance; a step the hangup signal ended counts as a closed answer channel (rc 9) |
| `_relay_to_launcher(line)`                                       | Copy one step line to this process's stderr for the GUI; a broken pipe means the GUI is gone |
| `_launcher_went_away()` / `_fence_output_streams()`               | The launcher is gone: send the output streams to `/dev/null` at the file-descriptor level and say so once; the from-cron fence uses the same helper |
| `_note_input_marker(kind, uuid, text, ...)`                      | Record a relayed input-hold marker in the session log: `INFO: Waiting on the operator: …` for a held question, a `VERB` line when it is answered                            |
| `acquire_profile_lock(profile_name, timeout=1.0, log_file=None)` | Acquire the profile lock; wait for an existing run and suppress duplicates on timeout; a cancellation request breaks the wait immediately                     |
| `release_profile_lock(fd, lock_path)`                            | Release the profile lock and remove the lock file with its unattended marker                                                                                                 |
| `_reset_unattended_marker(lock_path)`                            | Clear a stale unattended marker for this run and return its path (GUI-attached runs)                                                                                        |
| `_silence_cron_output(session_log_file)`                         | From-cron stream fence: dup2 `/dev/null` onto fds 1 and 2 once the session log exists                                                                                       |
| `_write_cron_breadcrumb(cron_log, message)`                      | Append a stamped audit line (run started/finished) for a cron-launched run                                                                                                   |
| `main()`                                                         | CLI entry point: `run <name> [--ignore-schedule]`                                                                                                                            |

**Internal flow:**

1. Load the requested profile from disk to determine its tab type.
2. Create a session log with `session_log.create_session_log_file()` so that
   lock-skip messages and early errors are recorded. When launched by a
   generated cron job line (`ZFSUTILITIES_FROM_CRON=Y`) and the log was
   created, `_silence_cron_output()` fences stdout/stderr onto `/dev/null`
   from here on — the cron log keeps only pre-log failures, and the session
   log is the record for the rest of the run. The same launch first appends
   a stamped `Scheduled run started (cron)` breadcrumb to the cron log, and
   every exit path appends a `Scheduled run finished (cron) ... rc=N`
   breadcrumb, so the cron log audits each firing even though the fenced
   streams write nothing further.
3. Acquire a per-profile advisory lock so a duplicate cron invocation waits
   for the running instance (by default up to 10 minutes) and then exits
   cleanly instead of running the profile twice.
4. If the profile's cron weekday field contains an ordinal expression
   (`#1`–`#5` or `#L`), verify today matches it; otherwise skip the run.
   Immediate runs (`--ignore-schedule`, used by the GUI's Run Now button)
   bypass this check.
5. Generate snapshot names and build `BashStep` lists using the same helpers
   as the GUI pages.
6. Run each step, write the trailer, and append a history entry. A step is
   headless or interactive by the run's answer channel: a headless step
   gets `/dev/null` as stdin, an interactive one inherits the channel. An
   unhandled exception is caught at the top of the run: the traceback and a
   failed (`rc=1`) trailer are written to the session log before exiting 1,
   so a crash is never lost to the fenced streams.

The answer channel comes from the launcher. cron gives a run none. The GUI's
Run Now gives it a pseudo-terminal and sets `ZFSUTILITIES_INPUT_HOLD=Y`
(`profile_run.py` holds the other end); the runner then relays the step's
input-hold markers to its own stderr for the GUI and keeps them out of the
session log. A run started from a terminal uses that terminal. In an attached
run the bound and the unattended marker are passed on to every step
(`ZFSUTILITIES_INPUT_HOLD_TIMEOUT`, `ZFSUTILITIES_UNATTENDED_MARKER`), and a
step that ends with rc=9 — an operator's abort choice or a closed answer
channel — is logged as such. If the GUI goes away, the runner fences its
output streams, writes `WARN: The GUI that launched this run is gone`, and
keeps the session log current; a step the kernel hung up with its terminal
is logged and counted as that closed channel.

Failed rsync steps log the raw exit code and a human-readable diagnosis
(for example, `rc=24` is reported as "Source files vanished during transfer")
so cron logs and session logs explain the failure without looking up rsync
exit codes manually. A line from the paced transport's own processes
(`pace_stream:` or `rsync-paced-rsh:`) outranks every other diagnosis: that
line is the cause, and the broken-pipe and end-of-stream lines rsync prints
after it are fallout. Output the runner pipes into the persistent rsync log
goes through `_write_rsync_log_chunk`, which prefixes every line with this
host's `[hostname]` tag — a partial trailing line is carried until its
newline arrives so chunk boundaries never split a tag off its line.

SIGTERM/SIGINT cancel a run gracefully: the in-flight step's process group
is terminated, no further steps start, a lock wait aborts immediately, and
the run finishes with rc=125 (`PROFILE_CANCELLED_RC`), a `cancelled` history
entry, and a `# END: cancelled` session trailer — distinct from a failure.
Steps spawned by the runner run in their own session so the whole step
pipeline (bash + rsync/tee/zfs) is cancelled together.

**Called modules / imported helpers:**

| Module             | Purpose in this module                                     |
| ------------------ | ---------------------------------------------------------- |
| `command_builders` | Build rsync, send/receive, retention, pre/post `BashStep`s |
| `offsite_runner`   | Detect offsite pool and build offsite steps                |
| `restore_runner`   | Compute restore params                                     |
| `profile_manager`  | Load profile JSON                                          |
| `scrub_manager`    | Scrub queue operations                                     |
| `config_core`      | `load_config`, session log directory                       |
| `feature_config`   | Snapshot naming, pool names, snapfile removal, scrub state |
| `input_channel`    | Input-hold marker parsing for interactive runs            |
| `session_log`      | Create, append, truncate, and finalize session logs        |
| `logging_config`   | Session log context, `log_msg`, `get_log_hostname` (host tag on cron breadcrumbs and rsync log lines) |
| `log_index`        | Update log index entries                                   |
| `backup_history`   | Append history entries                                     |
| `zfs_repository`   | `is_dataset_encrypted` for ZFS keys destination checks     |

**Data structures consumed / produced:**

| Structure                  | Reference                    |
| -------------------------- | ---------------------------- |
| `BashStep`                 | [BashStep][ds-bashstep]      |
| JSON config                | [JSON config][ds-json]       |
| Session log files / index  | [Session log index][ds-log]  |
| Backup history             | [Backup history][ds-history] |
| Scrub state / `ScrubQueue` | [Scrub state][ds-scrub]      |

---

### `profile_run.py`

The GUI's supervisor for one Run Now child process. The Schedule tab's Run
Now starts `profile_runner.py` through this class so the run gets the
numbered-prompt channel the tab Run buttons give their jobs: a pseudo-terminal
on the child's stdin, and the hold marker in its environment. The class has
no GTK imports; the GUI hands it its callbacks.

**Key class:**

| Name          | Purpose                                                                                                                      |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `ProfileRun`  | Owns a Run Now child's terminal and output streams; presents the child to the GUI as a runner of the input-hold protocol |

**Runner face** (what `input_requests` and the main window read):

| Member          | Meaning                                                                                           |
| --------------- | ------------------------------------------------------------------------------------------------- |
| `label`         | The profile name, shown on the held message and in the log prefix                                 |
| `running`       | True from launch until the child exits                                                           |
| `step_active`   | True while the child is alive: a bare reply may be meant for it                                   |
| `send_input()`  | Write one answer line to the child's terminal                                                     |
| `log_input()`   | Log a prompt exchange under the profile's `[name]` prefix                                         |
| `read_output()` | GLib io-watch callback body: reassembles both output streams into lines, turns markers into input events, relays the rest |
| `finish()`      | The child exited: close the terminal and emit the `clear` event so no held message outlives the run |

A marker line never reaches the log; it becomes an input event (`req` or
`ack`) through the callback the GUI supplies. An `ack` whose reason is
`unanswered` is logged by the window as `VERB: [Input N] unanswered`.

---

### `profile_validation.py`

Scope-alignment validation for backup and offsite jobs.  Detects when backup
and offsite profiles send overlapping datasets to the same destination but
snap different subsets, which would force the daily backup to roll back
`@offsite` snapshots on the destination.

**Key functions:**

| Function                                         | Purpose                                                         |
| ------------------------------------------------ | --------------------------------------------------------------- |
| `validate_gui_settings(backup_cfg, offsite_cfg)` | Validate the current GUI Backup and Offsite tab settings        |
| `validate_profiles(profiles)`                    | Validate a list of saved profiles                               |
| `validate_effective_steps(items)`                | Validate a normalized list of backup/offsite send/receive steps |

**Called modules / imported helpers:** none (stdlib only: `fnmatch`, `shlex`).

**Data structures consumed / produced:**

| Structure                   | Reference               |
| --------------------------- | ----------------------- |
| Backup/offsite config dicts | [JSON config][ds-json]  |
| Profile dicts               | [Profiles][ds-profiles] |

---

### `runner_factory.py`

Creates `BackupRunner` instances pre-bound to the main window's log,
progress, and input-hold event callbacks (`input_event_func`). Also owns
the dataset-action runner tracker: every GUI dataset action gets its own
runner, and the dataset locks (`zfs_lock_manager`) — not a shared runner —
serialize the actions.

**Key class:**

| Class                 | Purpose                                                       |
| --------------------- | ------------------------------------------------------------- |
| `RunnerFactory`       | Factory for runners sharing the same GUI sink                 |
| `DatasetActionRunners`| Per-action runners for dataset actions; tracks live ones for the quit guard, stdin routing, and the Dashboard |

**Called modules / imported helpers:**

| Module          | Purpose in this module                        |
| --------------- | ---------------------------------------------- |
| `backup_runner` | `BackupRunner`                                 |
| `backup_config` | `log_msg` for the runner-not-available warning |

**Data structures consumed / produced:**

| Structure      | Reference               |
| -------------- | ----------------------- |
| `BackupRunner` | produced by this module |

---

### `backup_history.py`

Append-only history store for backup/offsite/restore/prune runs.

**Key functions:**

| Function                            | Purpose                                         |
| ----------------------------------- | ----------------------------------------------- |
| `load_history()` / `save_history()` | Read/write `/var/lib/zfsutilities/history.json` |
| `add_history_entry(entry)`          | Append a new entry and prune old ones           |
| `prune_history(history, days)`      | Remove entries older than `days`                |
| `get_success_rate(history, days)`   | Compute success percentage for recent entries   |
| `get_recent_entries(limit)`         | Return newest entries                           |
| `format_duration(seconds)`          | Format seconds as `HH:MM:SS`                    |
| `_parse_human_size(size)`           | Parse `pv` size strings to bytes                |
| `build_entry(...)`                  | Construct a standard history dict               |

**Called modules / imported helpers:** none (stdlib only).

**Data structures consumed / produced:**

| Structure      | Reference                    |
| -------------- | ---------------------------- |
| Backup history | [Backup history][ds-history] |

---

## GUI pages and actions

### `app_context.py`

Cross-cutting, non-GTK state container passed to GUI pages and action
handlers.

**Key class:**

| Class        | Purpose                                                                   |
| ------------ | ------------------------------------------------------------------------- |
| `AppContext` | Shared state: loaded config, script directories, version, `ZfsRepository` |

**Data structures consumed / produced:**

| Structure    | Reference               |
| ------------ | ----------------------- |
| `AppContext` | [AppContext][ds-appctx] |

---

### `disk_actions.py`

Action handlers for the **Disks** tab. Kept separate from `disks_page.py` so
page layout and action logic can be tested independently.

**Key functions:**

| Function                      | Purpose                                                 |
| ----------------------------- | ------------------------------------------------------- |
| `on_disks_smart_details(app)` | Dump `smartctl -a` for the selected disk to the GUI log |
| `on_disks_wipe_labels(app)`   | Wipe Labels handler: gates, typed-confirmation dialog, `zfswipe` runner step |

**Called modules / imported helpers:**

| Module             | Purpose in this module                                  |
| ------------------ | ------------------------------------------------------- |
| `disks_page`       | Column constants and selected-disk lookup               |
| `disk_wipe`        | Wipe eligibility, warnings, dialog, and command building |
| `command_builders` | `BashStep` for the `zfswipe` runner step                 |
| `zfs_lock_manager` | Device-keyed write lock while the wipe runs              |
| `pools_page`       | Post-wipe pools refresh                                  |
| `node_config`      | Storage-host gating on two-node systems                  |
| `logging_config`   | `log_msg`                                                |

---

### `disk_wipe.py`

Helpers and typed-confirmation dialog for the Disks page **Wipe Labels…**
action, which wraps the [`zfswipe`](commands.md#zfswipe) script
(`zpool labelclear` → `wipefs` → `dd`) that clears leftover signatures from
an inactive disk so it can be reused as a pool device. Decision logic lives
in pure helpers (testable without GTK); the module itself issues no log
messages — the handler in `disk_actions.py` logs the outcomes.

**Key functions:**

| Function                                         | Purpose                                                                   |
| ------------------------------------------------ | ------------------------------------------------------------------------- |
| `typed_target(disk)`                             | The exact text the user must type (kernel basename, e.g. `sdb`)           |
| `wipe_block_reason(disk, disks)`                 | None when wipe-eligible; otherwise why not (self/parent/sibling in pool)  |
| `wipe_warnings(disk, disks, importable_members)` | Dialog warning lines (importable-pool destruction, partitions, dd scope)  |
| `build_wipe_command(disk)`                       | `zfswipe <path> --confirmed` argv                                         |
| `show_wipe_dialog(app, disk, warnings)`          | Identity grid, warnings, exact command, typed entry gating the Wipe button |

**Called modules / imported helpers:**

| Module        | Purpose in this module                 |
| ------------- | --------------------------------------- |
| `gui_helpers` | `create_scrolled_dialog`                |
| `path_utils`  | `resolve_local_bin` to locate `zfswipe` |

The conservative wipe rule is shared with the script and the button
sensitivity check in `disks_page.py` (`_selected_disk_is_wipeable`): neither
the device nor anything else on its backing disk may belong to an imported
pool.

---

### `disk_surface_test.py`

Disk surface tester for HDDs. A surface test is a SMART self-test run by the
drive firmware (`smartctl -t short|long|conveyance`), so it runs
independently of the GUI, survives restarts, and supports concurrent tests
on different disks. Holds the state machine, the JSON state file
(`surface_test_state.json`, flock-protected like scrub state), Disk Inventory
cell-text formatting, and the start/cancel dialog.

**Key functions:**

| Function                                                                     | Purpose                                                               |
| ---------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| `load_surface_test_state()` / `save_surface_test_state()`                    | Flock-protected persistence of per-disk test entries                  |
| `build_entry()` / `update_entry_from_poll()` / `update_entries_from_polls()` | State machine: running → passed/failed/aborted, with progress and ETA |
| `surface_cell_text()` / `format_minutes()`                                   | Disk Inventory cell rendering (`42% (1h 23m)`, `Passed`, …)           |
| `start_surface_test()` / `cancel_surface_test()`                             | Start (`smartctl -t`) / cancel (`smartctl -X`) plus state updates     |
| `show_surface_test_dialog()`                                                 | Fast/Slow/Conveyance picker with per-mode estimated run times, or live status + Cancel Test when already running |

**Called modules / imported helpers:**

| Module            | Purpose in this module                                            |
| ----------------- | ----------------------------------------------------------------- |
| `disk_repository` | `classify_selftest_status` and the `smartctl` subprocess wrappers |
| `file_locking`    | Surface-state read/write locks                                    |
| `paths`           | State-file path                                                   |

The smartctl wrappers (`start_self_test`, `abort_self_test`,
`estimate_test_minutes`, `self_test_estimates`, `poll_self_test`) live on
`DiskRepository` next to the other smartctl methods. `poll_self_test` reads
`smartctl -c -l selftest` — the capabilities section reports the live
self-test execution status (the firmware updates it the moment a test
starts, before the log row appears), and the log section carries the final
statuses. The estimated run times come from the recommended polling times
`smartctl -c` prints; smartctl prints the conveyance pair only when the
device supports it, so its presence doubles as the support check. The text
parsers (`_parse_selftest_progress`, `_parse_test_minutes`,
`_parse_selftest_status`) are module-level pure functions in
`disk_repository.py`.

---

### `disks_page.py`

The **Disks** tab UI: the disk inventory TreeView, the Enclosures section
(enclosure rows whose Name and Max I/O Rate cells edit in place, plus the
Set Max I/O Rate dialog), pool selector, and vdev
topology TreeView. Slow block-device and ZFS calls are cached in a background
loader following the `ImportablePoolCache` pattern; the same cache attaches
enclosure membership (from `enclosure_inventory`) to each disk and carries the
discovered enclosure list.

**Key classes:**

| Class                | Purpose                                  |
| -------------------- | ---------------------------------------- |
| `DiskInventoryData`  | Snapshot returned by the cache           |
| `DiskInventoryCache` | Async TTL cache for inventory + topology (+ enclosures) |

**Key functions:**

| Function                                        | Purpose                                                              |
| ----------------------------------------------- | -------------------------------------------------------------------- |
| `create_disks_page(app)`                        | Build and return the Disks tab widget                                |
| `refresh_disks_page(app)`                       | Repopulate disk inventory, enclosures, and topology stores           |
| `on_disks_refresh(app)`                         | Invalidate cache and refresh the page                                |
| `on_disks_set_enclosure_rate(app)`              | Set Max I/O Rate… — name and rate cap dialog for the selected enclosure |
| `_on_enclosure_editing_started` / `_on_enclosure_edited` / `_on_enclosure_editing_canceled` | In-place edit of a Name or Max I/O Rate cell: the editor opens with the saved value, a commit saves a changed value (a refused rate raises the error dialog and saves nothing; an unchanged value leaves the configuration as it was, so an enclosure without an entry gets none), and the edit's end releases the table rebuild that waited for it |
| `_repopulate_enclosures(app)`                   | Refill the Enclosures table from the inventory cache and config; defers while an edit is open and restores selection and keyboard cursor |
| `enclosure_display_name(enclosure, name)`       | User-assigned enclosure name or `kind location` fallback             |
| `update_disks_button_sensitivity(app)`          | Enable/disable action buttons based on host role, runner state, and selection |

**Called modules / imported helpers:**

| Module               | Purpose in this module                                        |
| -------------------- | -------------------------------------------------------------- |
| `disk_repository`    | `DiskRepository`, `DiskInfo`                                  |
| `enclosure_inventory` | `EnclosureInfo`, `EnclosureInventory` (membership attach, display) |
| `feature_config`     | `get_enclosures_config`, `save_enclosures_config`              |
| `zfs_repository`     | `ZfsRepository`, `TopologyNode`, `valid_rate_limit`            |
| `gui_helpers`        | `bold_label`, `configure_treeview_column`, `create_dialog`, `setup_row_scroll`, `handle_editing_key_press` (Tab / Shift+Tab across the editable cells), `show_error` |
| `logging_config`     | `log_msg`                                                      |

---

### `profile_dialogs.py`

Workload-profile dialogs and execution, shared by page actions that operate
on a caller-supplied dataset list: the Apply Profile picker/preview, the
profile manager and editor, and Rewrite Data (`zfs rewrite -P`). Selection
collection and page refresh live with the calling page (the Datasets tab);
pool topology facts the dialog needs are passed in. Execution acquires one
`zlm` write lock per dataset and runs `zfs set` / `zfs rewrite` BashSteps
under the dataset runner.

**Key functions:**

| Function                                                                     | Purpose                                                                                     |
| ---------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `show_apply_profile_dialog(app, datasets, pool_has_special)`                 | Preview and confirm applying a workload profile; the picker lists only profiles applicable to the dataset's type            |
| `on_apply_profile(app, datasets, profile, refresh)`                          | Run the `zfs set` steps for the chosen profile (requires the dialog to have been confirmed) |
| `show_manage_profiles_dialog(app)` / `show_profile_editor_dialog(app, name)` | Workload profile manager and add/edit dialog                                                |
| `on_rewrite_data(app, datasets, refresh, fallback)`                          | Run `zfs rewrite -P -r -x -v` on filesystem datasets, one write lock each. Refuses a dataset that is not mounted while its children are mounted beneath it. When `zfs rewrite` cannot act on every dataset, calls `fallback(datasets, reasons)` (the Migrate hand-off); without a fallback it logs the first cause. A mixed selection is refused |
| `rewrite_blockers(app, datasets)` / `rewrite_blocker_reasons(app, blockers)` | Which datasets `zfs rewrite` cannot act on (`BLOCK_VOLUME`, `BLOCK_VERSION`, `BLOCK_FEATURE`) and one plain-language reason per cause; the pool feature is read once per pool |
| `_build_rewrite_command(ds_name, mountpoint, capture_path, results_path, rewrite_log)` | Bash script for one rewrite: mount-if-needed, rewrite with the `-v` file list appended to the Rewrite Data log and counted, restore prior mount state. Refuses to mount over children mounted beneath the mountpoint (FATAL, exit 1) |
| `_topology_has_special_vdev(topology)`                                       | Whether a pool topology tree contains a special vdev                                        |

**Called modules / imported helpers:**

| Module              | Purpose in this module                             |
| ------------------- | -------------------------------------------------- |
| `config_core`       | `get_paths_config` (Rewrite Data log path)         |
| `feature_config`    | Workload profile getters/setters                   |
| `workload_profiles` | Profile matching, apply plan, and command builders |
| `zfs_lock_manager`  | Advisory locks for dataset actions                 |
| `gui_helpers`       | `create_scrolled_dialog`, `configure_treeview_column` |

---

---

### `dataset_migrate.py`

Pure-logic helpers for the Migrate dialog's Datasets scope. No GTK and no
subprocess calls. The scope rewrites datasets with a dataset profile applied
to the data itself: `zfs set` governs future writes only and no send stream
or rewrite changes a block size, so a new block size means a freshly created
dataset plus a copy (`bin/zfs-migrate-dataset`). This module names the
datasets involved, decides what happens to each ticked dataset, and judges
whether the copies fit on the pools. The engine's protocol (its actions and
pre-migrate-copy policies) comes from `zfs_repository`, beside the argv
builder.

**Key functions:**

| Function                           | Purpose                                                                                                                    |
| ---------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `replacement_name()` / `kept_name()` | In-place names: `<dataset>-migrating` (the replacement) and `<dataset>-replaced` (the kept copy)                          |
| `staging_name()` / `replica_name()` | Holding-pool names under `<holding>/migrate_<pool>_datasets/<dataset path>` (the staging copy and the kept replica)     |
| `copy_names()`                     | `(copy, kept)` names for a dataset on a route                                                                             |
| `dataset_migrate_state_path()`     | The engine's state file for a dataset                                                                                     |
| `decide_method()`                  | `rewrite` or `properties` for one dataset under the dialog's Automatic / forced choice                                   |
| `target_blocksize()`               | The block size a rewrite writes: the profile's, else the source's current value                                         |
| `plan_dataset_migrations()`        | Per-dataset entries, plan lines, warnings, and blocking problems (children, stale selection, space) for the review     |
| `find_interrupted_migrations()`    | Migrations that did not finish, from the state file or a leftover copy; a finished migration leaves neither. Each is an `InterruptedMigration`: `can_finish` is true only from the verified phase on, `can_rollback` only with a kept copy, and `describe()` names the state in plain language |
| `PHASE_*` / `FINISHABLE_PHASES`    | The engine's state-file phases in order (`building`, `staged`, `tearing_down`, `source_removed`, `swapped`) and the ones the finish actions resume from |
| `recovery_action()`                | Engine action for a recovery choice (finish → `swap` or `rebuild`, discard, rollback)                                   |

**Called modules / imported helpers:**

| Module            | Purpose in this module                                      |
| ----------------- | ----------------------------------------------------------- |
| `alignment_stats` | `parse_zfs_size` for zfs block-size strings                 |
| `disk_repository` | `format_bytes` for the space messages                       |
| `paths`           | FHS state directory for the engine's state files            |
| `workload_profiles` | `build_apply_plan` for the properties a profile changes   |

---

### `dataset_migrate_dialogs.py`

GTK controls, execution, and recovery for the Migrate dialog's Datasets
scope (see `dataset_migrate.py` for the logic). The scope lists the source
pool's datasets in a checkbox picker and offers the dataset profile, the
transfer method (Automatic, Rewrite data, Properties only), the route (in
this pool, or via a holding pool), and the fate of the pre-migrate copy
(discard, or keep). Its review shows what happens to each ticked dataset
and blocks the run on any problem; a run that rewrites data needs the pool
name typed. Execution sets the profile's properties first under one write
lock per dataset, then takes each rewritten dataset in turn: a build step,
a gate on the verified copy (swap it in, keep it for later, or discard it),
and the swap. The engine does the safety checking and reports an
interruption with rc 2. Before the dialog opens, the handler offers a
migration of the pool that did not finish for recovery: finish it, discard
the copy (optionally with the kept copy), or roll back to the kept copy.

**Key functions:**

| Function                  | Purpose                                                                                                   |
| ------------------------- | --------------------------------------------------------------------------------------------------------- |
| `load_dataset_facts()`    | Read a pool's migratable datasets with their live properties for the scope's list                        |
| `DatasetScope`            | The scope's widgets; `refresh()` recomputes the review and gates the Migrate button, `build_request()` returns the confirmed request |
| `on_dataset_migrate()`    | Run a confirmed request: properties, then build → gate → swap per rewritten dataset                       |
| `show_swap_gate()`        | Ask what to do with a built, verified copy: swap in, later, or discard                                   |
| `show_recovery_dialog()`  | Ask how to continue an interrupted migration; finish, discard, or roll back                              |
| `run_recovery()`          | Run one recovery step and report the outcome                                                              |
| `on_combo_changed()`      | Combo handler (profile, holding pool): stores the active text on a named state attribute and refreshes the review |

**Called modules / imported helpers:**

| Module               | Purpose in this module                                            |
| -------------------- | ----------------------------------------------------------------- |
| `dataset_migrate`    | Names, method decision, planning, interrupted-migration detection |
| `zfs_repository`     | `build_dataset_migrate_command` engine argv                       |
| `zfs_lock_manager`   | One write lock per dataset for the `zfs set` work                 |
| `workload_profiles`  | `ZFS_GET_PROPERTIES` for the datasets' live values                |
| `runner_factory`     | The dataset-action runner                                         |

### `rewrite_handoff.py`

Rewrite Data's way out when `zfs rewrite` cannot run (a volume, OpenZFS
before 2.3.4, or a pool without `physical_rewrite`): the same job through the
Migrate engine with every option preset — no profile (Match origin dataset),
method Rewrite data, pre-migrate copy discarded, no bandwidth limit. Only the
route is asked, and only when more than one has room. `profile_dialogs`
cannot import this module (it would be circular through
`dataset_migrate_dialogs` and `datasets_page`), so the Datasets-page handler
passes it in as the `fallback` of `on_rewrite_data`.

**Key functions:**

| Function                                                                    | Purpose                                                                                                          |
| --------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `route_options(pool, facts, selected, holding_pools, pool_free, root_pool)` | The routes that can run — in the pool, then each holding pool — with their plans; when none can, the distinct problems. A parent with children is reported once |
| `confirm_handoff(app, pool, names, reasons, options)`                       | Say why `zfs rewrite` cannot be used and what happens instead; Cancel is the default; the route picker appears only for several routes; the pool name must be typed. Returns the chosen option or `None` |
| `on_rewrite_migrate_handoff(app, datasets, reasons)`                        | Refuse what Migrate cannot copy (several pools, a pool root, the root-filesystem pool, an unmanaged pool), offer recovery for an unfinished migration of a selected dataset (if deferred, hold that dataset back from the selection and warn when none remain), then confirm and hand a `DatasetMigrationRequest` to `on_dataset_migrate` |

**Called modules / imported helpers:**

| Module                    | Purpose in this module                                          |
| ------------------------- | --------------------------------------------------------------- |
| `dataset_migrate`         | `plan_dataset_migrations`, the request and the preset constants |
| `dataset_migrate_dialogs` | `load_dataset_facts`, `on_dataset_migrate`, the recovery dialog |
| `pool_migrate_dialogs`    | `pending_migrations_for`, the root-pool lookup                  |
| `disks_page`              | `managed_display_pool_names`                                    |
| `zfs_repository`          | `parse_zfs_bytes` for human-scaled pool free space              |

---

### `pool_growth_dialogs.py`

GTK dialogs and Disks-page execution handlers for the five Phase 4 pool-growth
operations: Add Data Vdev, Expand Vdev, Replace, Detach, and Add Infrastructure
Vdev. All dialogs share the `_ReviewScaffold` (exact-command preview, tailored
warnings, and a confirmation step matched to the danger: typed pool-name
confirmation, an acknowledgment checkbox, or a YES/NO question). Every
operation refuses to run while the pool's scrub is SCANNING or PAUSED, executes
as one session-logged `BashStep` through the Dataset action runner, and holds a
pool-scope `zlm` write lock until completion. Decision logic stays in pure,
unit-tested helpers; capability gating uses `ctx.zfs_caps` exclusively.

**Key functions:**

| Function                                                                                                                                    | Purpose                                                                                    |
| ------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `show_add_vdev_dialog()`                                                                                                                    | Add-Data-Vdev dialog: pool selector, disk picker, topology choice, typed confirmation      |
| `show_attach_dialog()`                                                                                                                      | Attach dialog: topology-tree target, per-kind warnings, RAIDZ-expansion gating             |
| `show_replace_dialog()`                                                                                                                     | Replace dialog: source member, eligible replacement, smaller-disk warning                  |
| `show_detach_dialog()`                                                                                                                      | Detach dialog: mirror-leaf-only target tree, typed confirmation                            |
| `show_add_infra_vdev_dialog()`                                                                                                              | Infra-vdev dialog: special/log/cache kind selector with per-kind confirmation              |
| `on_disks_add_vdev()` / `on_disks_attach_device()` / `on_disks_replace_device()` / `on_disks_detach_device()` / `on_disks_add_infra_vdev()` | Disks-page action handlers: guards, dialog, pool-scope lock, one fatal `BashStep`, refresh |
| `_ReviewScaffold`                                                                                                                           | Shared review area: command preview, warnings, typed entry, acknowledgment checkbox        |

**Called modules / imported helpers:**

| Module             | Purpose in this module                                |
| ------------------ | ----------------------------------------------------- |
| `pool_growth`      | Pure validation, classification, warnings, scrub gate |
| `pool_create`      | `TOPOLOGIES`, `disk_eligibility`                      |
| `zfs_repository`   | Pure argv builders, `TopologyNode`                    |
| `command_builders` | `BashStep`                                            |
| `zfs_lock_manager` | Pool-scope write locks                                |
| `disks_page`       | Page refresh and button sensitivity                   |
| `pools_page`       | Pools tab refresh                                     |
| `node_config`      | Two-node storage-host guard                           |
| `gui_helpers`      | `create_scrolled_dialog`, `configure_treeview_column` |
| `logging_config`   | `log_msg`                                             |

---

### `action_dispatch.py`

Central dispatch tables for the main-window action panel. Each page exports
button specifications; this module maps them to the correct handler function
and wraps handlers that need the `AppContext`.

**Key items:**

| Item              | Purpose                                                  |
| ----------------- | -------------------------------------------------------- |
| `PAGE_SPECS`      | List of page button specs used to build the action panel |
| `ACTION_HANDLERS` | Dictionary mapping action names to handler functions     |

**Called modules / imported helpers:**

| Module                                                        | Purpose in this module                                          |
| ------------------------------------------------------------- | --------------------------------------------------------------- |
| `backup_page`                                                 | Backup tab handlers                                             |
| `offsite_page`                                                | Offsite tab handlers                                            |
| `restore_page`                                                | Restore tab handlers                                            |
| `pools_page` / `pool_actions`                                 | Pool tab handlers                                               |
| `datasets_page` / `dataset_actions`                           | Datasets tab handlers                                           |
| `retention_page` / `retention_actions`                        | Retention tab handlers                                          |
| `disks_page` / `pool_growth_dialogs` / `pool_migrate_dialogs` | Disks tab handlers (SMART details, pool growth, pool migration) |
| `checkagainst_page`                                           | Checkagainst tab handlers                                       |
| `schedule_page`                                               | Schedule tab handlers                                           |
| `dashboard_page`                                              | Dashboard tab handlers                                          |
| `logs_page`                                                   | Logs tab handlers                                               |
| `profile_dialogs`                                             | Add/recall profile dialogs                                      |
| `backup_config`                                               | `log_msg`, scrub config helpers                                 |

---

### `backup_page.py`

Backup tab: UI for pull steps, send/receive steps, pre/post commands, and
snapshot-name generation.

**Key functions:**

| Function                                           | Purpose                                      |
| -------------------------------------------------- | -------------------------------------------- |
| `create_backup_page(ctx, ...)`                     | Build the Backup tab widget                  |
| `load_backup_config()` / `collect_backup_config()` | Move data between UI and config dict         |
| `check_backup_dirty()` / `mark_backup_clean()`     | Track unsaved changes                        |
| `on_backup_run()`                                  | Build `BashStep`s and start a `BackupRunner`; every rsync step (steps and keys) is refused up front when an endpoint names a user other than root (`rsync_endpoint_problem`), every local destination is fenced through `prepare_rsync_destination`, and each gets its rate from `resolve_rsync_rate` |
| `on_backup_cancel()`                               | Cancel the running backup                    |
| `on_backup_save()` / `on_backup_revert()`          | Persist or revert config                     |
| `backup_set_all_active()`                          | Toggle all step Active checkboxes            |

**Called modules / imported helpers:**

| Module             | Purpose in this module                      |
| ------------------ | ------------------------------------------- |
| `feature_config`   | Read/write backup config and snapshot names |
| `command_builders` | Build `BashStep`s                           |
| `backup_runner`    | Run the generated steps                     |
| `gui_helpers`      | Widget helpers, dirty tracking              |
| `profile_dialogs`  | Add/recall profile dialogs                  |

**Data structures consumed / produced:**

| Structure                 | Reference                                |
| ------------------------- | ---------------------------------------- |
| `backup` config object    | [backup object][ds-backup]               |
| `BashStep`                | [BashStep][ds-bashstep]                  |
| Snapshot name persistence | [Snapshot name persistence][ds-snapfile] |

---

### `offsite_page.py`

Offsite Backup tab: one or more offsite send/receive steps, offsite pool
detection, and snapshot-name generation.

**Key functions:**

| Function                                             | Purpose                               |
| ---------------------------------------------------- | ------------------------------------- |
| `create_offsite_page()`                              | Build the Offsite tab widget          |
| `collect_offsite_config()` / `load_offsite_config()` | UI ↔ config                           |
| `check_offsite_dirty()` / `mark_offsite_clean()`     | Dirty-state tracking                  |
| `do_detect_offsite_pool()`                           | Find an online offsite candidate pool |
| `on_offsite_run()` / `on_offsite_cancel()`           | Start/cancel an offsite run           |
| `on_offsite_audit_holds()`                           | Run `zfsauditholds` via the offsite runner (`--dry-run` or `--fix`) |
| `offsite_set_all_active()`                           | Toggle step Active checkboxes         |

**Called modules / imported helpers:**

| Module           | Purpose in this module               |
| ---------------- | ------------------------------------ |
| `feature_config` | Offsite config and snapshot names    |
| `offsite_runner` | Detect pool and build offsite steps  |
| `backup_runner`  | Run steps (via returned `BashStep`s) |
| `gui_helpers`    | Widget helpers                       |

**Data structures consumed / produced:**

| Structure               | Reference               |
| ----------------------- | ----------------------- |
| `offsite` config object | [JSON config][ds-json]  |
| `BashStep`              | [BashStep][ds-bashstep] |

---

### `restore_page.py`

Restore tab: choose a source snapshot, compute an auto-destination, and run
`zfs-send-receive` in restore mode. The Advanced expander includes the
`replay_properties` Y/N combo (default `Y`) alongside
`verify_after_transfer`, feeding `restore_runner`'s replay step, plus the
*Receive as encrypted* checkbox with its `receive_keylocation` entry
(editable only while checked; the run gate refuses a missing or non-
`file:///` key location before anything starts).

**Key functions:**

| Function                                             | Purpose                       |
| ---------------------------------------------------- | ----------------------------- |
| `create_restore_page()`                              | Build the Restore tab widget  |
| `collect_restore_config()` / `load_restore_config()` | UI ↔ config                   |
| `check_restore_dirty()` / `mark_restore_clean()`     | Dirty-state tracking          |
| `refresh_restore_destination()`                      | Recompute default destination |
| `on_restore_run()` / `on_restore_cancel()`           | Start/cancel a restore        |

**Called modules / imported helpers:**

| Module             | Purpose in this module                       |
| ------------------ | -------------------------------------------- |
| `feature_config`   | Pool list and restore config                 |
| `restore_runner`   | Destination computation and command building |
| `backup_runner`    | Run restore steps                            |
| `command_builders` | `BashStep`                                   |
| `gui_helpers`      | Widget helpers                               |

**Data structures consumed / produced:**

| Structure               | Reference               |
| ----------------------- | ----------------------- |
| `restore` config object | [JSON config][ds-json]  |
| `BashStep`              | [BashStep][ds-bashstep] |

---

### `retention_page.py`

Retention Policies tab: edit per-pool bucket policies and the prune pool
list.

**Key functions:**

| Function                                                                 | Purpose                                                         |
| ------------------------------------------------------------------------ | --------------------------------------------------------------- |
| `create_retention_page()`                                                | Build the Retention tab widget                                  |
| `collect_retention_profile_config()` / `load_retention_profile_config()` | Profile support                                                 |
| `refresh_prune_pools()`                                                  | Refresh the prune list with pools that `zfscleanup` would prune |
| `_on_ret_save()` / `_on_ret_revert()`                                    | Persist or revert policy changes                                |
| `_clear_non_default_policies_on_new_install()`                           | Fresh-install cleanup                                           |

**Called modules / imported helpers:**

| Module           | Purpose in this module                   |
| ---------------- | ---------------------------------------- |
| `feature_config` | Retention getters/setters, legacy import |
| `config_core`    | `save_config`                            |
| `gui_helpers`    | TreeView helpers                         |

**Data structures consumed / produced:**

| Structure                 | Reference              |
| ------------------------- | ---------------------- |
| `retention` config object | [JSON config][ds-json] |

---

### `checkagainst_page.py`

Checkagainst tab: edit the fss table that tells
[`zfscheckagainst`](modules.md#zfscheckagainst) which counterpart datasets must
share a common snapshot before a source snapshot can be deleted safely.

**Key functions:**

| Function                                              | Purpose                           |
| ----------------------------------------------------- | --------------------------------- |
| `create_checkagainst_page()`                          | Build the Checkagainst tab widget |
| `on_checkagainst_add()` / `on_checkagainst_remove()`  | Add/remove rows                   |
| `on_checkagainst_save()` / `on_checkagainst_revert()` | Persist or revert                 |
| `check_checkagainst_dirty()`                          | Highlight unsaved changes         |

**Called modules / imported helpers:**

| Module           | Purpose in this module |
| ---------------- | ---------------------- |
| `feature_config` | Read/write fss table   |
| `gui_helpers`    | TreeView column setup  |

**Data structures consumed / produced:**

| Structure                                 | Reference           |
| ----------------------------------------- | ------------------- |
| `zfscheckagainst` config rows / fss table | [fss table][ds-fss] |

---

### `datasets_page.py`

Datasets tab: a lazy-loading tree of datasets, snapshots, and holds. Each pool
is represented by its root dataset at the top level. Also hosts the
dataset-tuning actions: Apply Profile (one dialog for the whole multi-select),
Rewrite Data, and the workload profile manager — plus Sever Clone, which runs
`sever-vm-clone` on the selected clone dataset(s) only.

**Key functions:**

| Function                         | Purpose                                                                                                                  |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `create_datasets_page()`         | Build the Datasets tab widget                                                                                            |
| `refresh_datasets_page()`        | Refresh the tree, preserving expansion state; re-evaluates the mount-order warning banner                                |
| `_update_ds_mount_order_warning()` | Show/hide the banner that reports mount-order findings — unreachable mounts and unmounted parents — and points at the Dashboard repair (runs `find_mount_order_problems`) |
| `update_mounted_states()`        | Refresh only the mounted flag/color of visible rows after a mount or unmount                                             |
| `expand_selected_datasets()`     | Expand selected rows recursively                                                                                         |
| `update_ds_button_sensitivity()` | Enable/disable action buttons                                                                                            |
| `on_datasets_apply_profile()`    | Collect the single selected tunable dataset, show the profile picker (only profiles that apply to its type), and apply the chosen profile |
| `on_datasets_rewrite_data()`     | Rewrite the selected filesystem datasets in place (`zfs rewrite -P`)                                                     |
| `on_datasets_sever_clone()`      | Sever the selected clone dataset(s) from their origin snapshots: typed confirmation, then one `sever-vm-clone` runner step |
| `on_datasets_manage_profiles()`  | Open the workload profile manager                                                                                        |
| `loop_mounted_key(item)`         | Return the key a volume or volume-snapshot row has in the loop-attached map (the volume's name, or `<volume>@<snapshot>`), or `None` for any other row; the one test for a row that mounts through a loop device, used by Mount and Unmount |

**Called modules / imported helpers:**

| Module              | Purpose in this module                                               |
| ------------------- | -------------------------------------------------------------------- |
| `gui_helpers`       | Tree building, search, selection helpers                             |
| `profile_dialogs`   | Apply Profile / Rewrite Data / profile manager dialogs and execution |
| `workload_profiles` | Profile matching against live properties                             |
| `feature_config`    | Workload profile store                                               |
| `logging_config`    | `log_msg`                                                            |
| `zfs_repository`       | `zvol_device_path` for volume rows; `find_mount_order_problems` for the mount-order warning banner |
| `command_builders` | `BashStep` for the sever-vm-clone runner step                        |
| `path_utils`       | Resolve the sibling `sever-vm-clone` script                          |

**Data structures consumed / produced:**

| Structure                                          | Reference                               |
| -------------------------------------------------- | --------------------------------------- |
| `ZfsRepository` dataclasses (via helper functions) | [ZfsRepository dataclasses][ds-zfsrepo] |

---

### `dashboard_page.py`

Dashboard tab: pool health, the merged Tasks list (waiting / running /
completed), active locks, iSCSI issues, version comparison with a two-node
peer, and warnings — including unreachable (shadowed/orphaned) mounts, for
which the Dashboard enables the mount-order repair.

Expensive data gathering (pool queries, SSH version checks) runs in a
background thread by default so the GTK main loop stays responsive. On
two-node systems every per-host fact a refresh needs (deployed version, ZFS
version, OS detection, the TTL-cached fence check) is collected in one
batched, connection-reused SSH round-trip per remote host, so the automatic
refresh does not flood the peer's system journal with login noise.

**Key functions:**

| Function                                   | Purpose                                                                                                                    |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------- |
| `create_dashboard_page()`                  | Build the Dashboard tab widget                                                                                             |
| `refresh_dashboard_page(sync=False)`       | Re-gather all dashboard data asynchronously (`sync=True` to block)                                                         |
| `_probe_remote_host()`                     | One batched SSH round-trip per remote host; delimited sections feed the per-fact parsers                                    |
| `_get_pool_health()`                       | Query `zpool list` via `ZfsRepository`                                                                                     |
| `_get_warnings()`                          | Compile warning strings from all sources                                                                                   |
| `_mount_order_warning(row)`                 | One Warnings line for a mount-order finding: an unreachable mount, or a dataset not mounted while its children are (the children are named) |
| `_format_disk_wear_warnings()`             | Warning strings for SSD/NVMe disks at/above `DISK_WEAR_WARNING_THRESHOLD` (80%)                                            |
| `_get_disk_wear_warnings()`                | Wear warnings from `disk_repository.disk_inventory()`, TTL-cached 300 s so the 30 s refresh never re-runs a smartctl sweep |
| `_get_peer_host()` / `_get_host_version()` | Two-node peer version check                                                                                                |
| Dashboard action handlers                  | Refresh, fix locks, repair mount order, cancel tasks, remove completed tasks, view log                                                       |

**Called modules / imported helpers:**

| Module           | Purpose in this module              |
| ---------------- | ----------------------------------- |
| `zfs_repository` | Default repository for pool queries |
| `config_core`    | Dashboard config                    |
| `backup_history` | Completed task rows                  |
| `logs_page`      | Select log by path                  |
| `gui_helpers`    | TreeView helpers                    |
| `logging_config` | `log_msg`                           |

**Data structures consumed / produced:**

| Structure                   | Reference                               |
| --------------------------- | --------------------------------------- |
| `ZfsRepository` dataclasses | [ZfsRepository dataclasses][ds-zfsrepo] |
| Backup history              | [Backup history][ds-history]            |
| Session log index           | [Session log index][ds-log]             |
| Node configuration          | [Node configuration][ds-node]           |

---

### `pools_page.py`

Pools tab: registered pool list, health/capacity/errors table, offsite
candidate flags, and scrub state table.

**Key functions:**

| Function                    | Purpose                              |
| --------------------------- | ------------------------------------ |
| `create_pools_page()`       | Build the Pools tab widget           |
| `refresh_pools_page()`      | Refresh pool table from `zpool list` |
| `refresh_scrub_table()`     | Update scrub state table             |
| `get_selected_pool_names()` | Return selected pool names           |
| `_on_offsite_toggled()`     | Toggle `offsite_candidate` flag      |
| `_on_pools_drag_end()`      | Persist pool reordering              |

**Called modules / imported helpers:**

| Module           | Purpose in this module         |
| ---------------- | ------------------------------ |
| `feature_config` | Pool registry and scrub config |
| `scrub_manager`  | Scrub queue and state parsing  |
| `gui_helpers`    | TreeView helpers               |
| `logging_config` | `log_msg`                      |

**Data structures consumed / produced:**

| Structure                  | Reference               |
| -------------------------- | ----------------------- |
| `pools` config object      | [JSON config][ds-json]  |
| Scrub state / `ScrubQueue` | [Scrub state][ds-scrub] |

---

### `schedule_page.py`

Schedule tab: list saved profiles, edit cron lines, preview next run times,
and enable/disable scheduled entries.

Next-run computation is performed in a background thread and cached per
cron expression per minute so the UI remains responsive. For profiles that
create snapshots, the Next Run display appends — only when the UTC date
differs from the local date — a short local↔UTC translation hint, because
snapshot names follow the UTC calendar day (see `snapshot_naming.py`).

**Key functions:**

| Function                                                               | Purpose                                                         |
| ---------------------------------------------------------------------- | --------------------------------------------------------------- |
| `create_schedule_page()`                                               | Build the Schedule tab widget                                   |
| `refresh_schedule_page(sync=False)`                                    | Refresh the schedule list asynchronously (`sync=True` to block) |
| `collect_schedule_config()` / `load_schedule_config()`                 | UI ↔ cron dict                                                  |
| `_next_run_strings(cron, label)`                                       | Next-run display + sort strings, with UTC edge hint             |
| `_regenerate_cron()`                                                   | Rewrite the cron drop-in file                                   |
| `_refresh_profile_list()`                                              | Show all profiles of the current tab type                       |
| `_on_selection_changed()`                                              | Update the detail pane (cron entry + config summary)            |
| `on_schedule_save()` / `on_schedule_revert()` / `on_schedule_delete()` | Persist/revert/delete                                           |
| `_run_profile_now(app, profile_name)`                                   | Launch one profile through `profile_runner.py` with `--ignore-schedule` |

**Run Now:** `_run_profile_now()` opens a pseudo-terminal
(`input_channel.open_silent_pty()`) and gives it to the child as stdin, sets
`ZFSUTILITIES_INPUT_HOLD=Y`, and puts this package on `PYTHONPATH` — the same
channel `BackupRunner` gives a tab job. A `profile_run.ProfileRun` holds the
other end of the terminal; the child's output watches go through it, so a
step's question is held as a numbered message and an answer typed in the
Input entry reaches the step. The runs live in `app._profile_runs`, which the
main window counts among its runners. When no pseudo-terminal can be opened
the profile still runs, unattached and headless, and a `WARN` says so.

**Called modules / imported helpers:**

| Module            | Purpose in this module                          |
| ----------------- | ----------------------------------------------- |
| `profile_manager` | Profile CRUD                                    |
| `cron_manager`    | Cron line generation/interpretation             |
| `logrotate_manager` | Logrotate drop-in refresh on schedule save   |
| `snapshot_naming` | Bucket letter for the next run's UTC instant    |
| `profile_dialogs` | Add/recall profile dialogs                      |
| `profile_run`     | Run Now supervisor: terminal, output, input events |
| `input_channel`   | Pseudo-terminal for a Run Now child             |
| `gui_helpers`     | Widget helpers                                  |
| `logging_config`  | `log_msg`                                       |

---

### `logs_page.py`

Logs tab: scan session log files, show metadata, tail running logs, filter by
message level, and display the success-rate summary. The persistent cron log
and its logrotate copies (plain or gzip-compressed) are listed alongside
session logs as type `cron`; compressed rotations are decompressed directly
in the viewer.

**Key functions:**

| Function                       | Purpose                                      |
| ------------------------------ | -------------------------------------------- |
| `create_logs_page()`           | Build the Logs tab widget                    |
| `_sync_log_list()`             | Rescan `SESSION_LOG_DIR` and update the list |
| `_scan_cron_log_rows()`        | List the cron log and its rotations as `cron` rows |
| `_tail_log_file()`             | Append new lines from a running log; a buffer trim resyncs an active search |
| `_load_log_into_viewer()`      | Load selected log, tail-first if large       |
| `_load_gzip_into_viewer()`     | Decompress a `.gz` rotation into the viewer (bounded, tail-first past the threshold) |
| `_on_load_full_log_clicked()`  | Switch from tail to full-file mode           |
| `_on_prune_old()`              | Delete logs older than retention             |
| `_update_success_rate_label()` | Show recent success rate from history        |

**Called modules / imported helpers:**

| Module           | Purpose in this module              |
| ---------------- | ----------------------------------- |
| `log_index`      | Persistent log metadata             |
| `backup_history` | Success-rate calculation            |
| `config_core`    | Session log dir, retention settings, configured file paths |
| `logging_config` | Message levels and filtering        |
| `gui_helpers`    | Text-view search, popout window     |

**Data structures consumed / produced:**

| Structure                 | Reference                    |
| ------------------------- | ---------------------------- |
| Session log files / index | [Session log index][ds-log]  |
| Backup history            | [Backup history][ds-history] |

---

### `charting.py`

Chart renderers for the GTK3 GUI, implementing the charting decision
recorded in the developer note
([GUI Charting](../developer-guide/charting.md)):
high-quality charts render through matplotlib embedded via
`FigureCanvasGTK3Agg`, with the Cairo `RollingChart` (in `memory_page`)
as the fallback renderer when matplotlib is not installed. The rolling
chart vocabulary shared by both renderers — the sample window
(`CHART_MAX_SAMPLES`), series colours, the nice-ceiling ladder
(`nice_ceiling`), and age labels (`format_age`) — lives here.
`matplotlib_backend()` imports the backend lazily at chart-construction
time (never at module level, so the mock-GTK test suites stay mock-pure),
caches the outcome per module binding, and returns `None` on any
failure, which is what selects the fallback. The same selection rule and
vocabulary-sharing serve the Alignment view's blocksize ladder: row
geometry (`ladder_pixel_height`), the horizontal-scrollbar floor
(`ladder_minimum_width`), the log2 axis grammar
(`ladder_axis_range`), state colours, and the empty-height constant are
shared by the matplotlib ladder and the Cairo `BlocksizeLadder` fallback
in `alignment_page`, so both draw the same picture. Every renderer takes
its colours from one theme palette resolved here (`chart_palette` —
`theme_bg_color`/`theme_fg_color` through the widget's style context,
dark variant below a luminance of 0.5, `LIGHT_PALETTE` when nothing
resolves), so charts sit on the page's own background whatever the GTK
theme; `renderer_label()` names the active renderer for the page header.
`chart_font_scale(widget)` resolves the GUI base font size (through the
widget's style context, over a 10 pt reference) as the scale factor every
renderer's text sizes and the ladder width estimate follow — degrading to
the tuned 1.0 sizes when nothing resolves, the same contract as the palette.

**Key functions / classes:**

| Function / class             | Purpose                                                            |
| ---------------------------- | ------------------------------------------------------------------ |
| `create_rolling_chart(...)`  | Factory: `MatplotlibRollingChart` when the backend probe succeeds, else the Cairo `RollingChart`; both take the same arguments and expose the same interface |
| `create_blocksize_ladder(title)` | Factory for the Alignment view's blocksize ladder: `MatplotlibBlocksizeLadder` when the probe succeeds, else the Cairo `BlocksizeLadder` from `alignment_page`; both expose `widget`, `update(pools, unavailable=False)`, and `pools` |
| `MatplotlibRollingChart`     | Rolling time-series chart on a matplotlib GTK3-Agg canvas; appends update the line/fill/legend artists in place and schedule an idle canvas redraw; re-resolves the palette (rebuilding the legend) on `style-updated` |
| `MatplotlibBlocksizeLadder`  | Blocksize ladder (one rung per layer size, log2 X axis, dashed per-pool ashift reference lines, state colours, bold pool headers); `update()` rebuilds the axes and re-requests the widget size — content-minimum width, row-geometry height — only when either changes |
| `matplotlib_backend()`       | Lazy, cached probe for the matplotlib GTK3-Agg backend (`None` = unavailable) |
| `chart_palette(widget)` / `ChartPalette` / `LIGHT_PALETTE` / `dark_palette(bg, fg)` | The theme-following colour vocabulary shared by every renderer (background, foreground, muted, grid, spine, reference, series, ladder states, legend faces); unresolvable themes degrade to the light palette |
| `chart_font_scale(widget)`     | The GUI base font size as a text-scale factor (style-context font over a 10 pt reference); every renderer scales its font sites — and the ladder its width estimate — with it, degrading to 1.0 when unresolvable |
| `renderer_label()`           | One-line name of the active chart renderer (`"matplotlib"`, or a Cairo-fallback note naming the fix) for the Performance header |
| `nice_ceiling(value)`        | Smallest 1/2/5×10^k ceiling ≥ *value* (Y-axis scaling)             |
| `format_age(seconds)`        | Duration text for chart X-axis labels (e.g. `4m 59s`)              |
| `ladder_pixel_height(pools)` / `ladder_axis_range(pools)` | Shared ladder geometry: widget height from the row set; log2 `(x_min, x_max)` bounds and power-of-two ticks (floor one power below the smallest size, thinned on wide spans) |
| `ladder_minimum_width(pools, font_scale=1.0)` | The ladder canvas's minimum readable pixel width (label gutter + plot floor + legend; 0 when empty) — the request both renderers make (scaled by `chart_font_scale`) and the scrolled window floors its `max_content_width` at |

### `memory_page.py`

Performance tab: two views behind a **Live Charts / Blocksize Alignment** radio
switcher whose selection persists in the UI-state config
(`performance_view`). The saved view is re-asserted when the view stack is
mapped: `set_visible_child_name` on a stack that is not shown yet is
dropped by GTK (which then falls back to the first child while the restored
radio stays active), and this page is built at window construction but only
mapped when the sidebar selects it. The charts view holds the ARC / L2ARC / SLOG
monitors — value grids, per-device tables, and rolling
time-series charts built through `charting.create_rolling_chart`
(matplotlib renderer, with the Cairo `RollingChart` as the fallback) —
plus the **Enclosures** section (live per-enclosure read/write rates
against the configured caps, fed by the shared Disks-page inventory cache
and the iostat data-section leaf rows; its rolling chart is rebuilt when
the discovered enclosure set changes, since series names are fixed at
construction), and the alignment
view is built by `alignment_page`. Chart sizing lives in the pack layer,
not the drawing code: each chart's designed height is a size request on
the chart widget, and the vertical pack sites pack without
expand, so the charts fill the page width but never stretch when the
window grows tall. Samples are collected in a background
thread and applied on the main loop via `GLib.idle_add`;
`refresh_memory_page` dispatches to whichever view is visible. The page's
`Gtk.ScrolledWindow` is exposed as `app.performance_scrolled` so the
Alignment refresh path can save and restore the vertical offset around
each apply.

**Key functions:**

| Function                              | Purpose                                                            |
| ------------------------------------- | ------------------------------------------------------------------ |
| `create_memory_page(app)`             | Build the Performance tab widget: switcher, view stack, charts     |
| `refresh_memory_page(app)`            | Dispatch to the visible view's refresh (both run off-thread)       |
| `_apply_memory_sample(app, sample)`   | Synchronously apply a sample to labels, charts, and device tables  |
| `_apply_enclosure_sample(app, sample, charts=True)` | Reconcile the Enclosures table (and append its rolling chart) from a sample |
| `_on_memory_view_radio_toggled(radio, app)` | Switch the visible view and persist the selection            |
| `_on_memory_view_stack_mapped(stack, app)` | Re-assert the active radio's view when the stack is mapped (a no-op when they already agree) |
| `_on_memory_refresh_changed(spin, app)` | Persist the refresh interval and restart the timer               |

**Key class:**

| Class           | Purpose                                                                     |
| --------------- | --------------------------------------------------------------------------- |
| `RollingChart`  | Rolling time-series chart on a `Gtk.DrawingArea` — the Cairo fallback renderer (see `charting.create_rolling_chart`); 1–2 series, auto-scaled Y axis, optional reference line |

**Called modules / imported helpers:**

| Module           | Purpose in this module                       |
| ---------------- | -------------------------------------------- |
| `charting`       | Rolling-chart factory and shared chart vocabulary (renderer selection) |
| `memory_stats`   | Sample collection, rate computation, enclosure rollup, formats |
| `alignment_page` | The Alignment view child of the page's `Gtk.Stack` |
| `config_core`    | Memory refresh-interval config, view persistence |
| `disks_page`     | `enclosure_display_name` (config name or kind/location fallback) |
| `disk_repository`| `format_bytes`                               |
| `feature_config` | `get_enclosures_config` (caps and names)     |
| `gui_helpers`    | TreeView column setup, section headers, notes, row reconcile |
| `zfs_repository`| `parse_rate_limit` (cap strings → bytes/s for % of cap) |

**Data structures consumed / produced:**

| Structure      | Reference                        |
| -------------- | -------------------------------- |
| `MemorySample` / `MemoryRates` | [Memory samples][ds-memory] |

---

### `memory_stats.py`

Pure data layer (no GTK) for the Performance tab: parses the ARC/ZIL kstat
files and interval-mode `zpool iostat -v` output, collects
per-source-degrading samples, and computes per-interval rates — kstat
rates from cumulative-counter deltas, vdev rates direct from the iostat
window.

**Key functions:**

| Function                                    | Purpose                                                            |
| ------------------------------------------- | ------------------------------------------------------------------ |
| `parse_arcstats(text)` / `parse_zil_kstats(text)` | kstat body → `{name: value}` (only fields the kernel exposes) |
| `parse_zpool_iostat_v(text)`                | iostat output → `VdevSample` rows for `logs`/`cache` sections plus the data section's leaf disks (group rows excluded by name shape); the last report per vdev wins |
| `collect_memory_sample()`                   | Probe all three sources; each degrades independently (`-y` iostat with a no-`-y` fallback) |
| `compute_rates(prev, cur)`                  | Kstat counter deltas + vdev passthrough → `MemoryRates` (counter resets yield `None`) |
| `rollup_enclosure_rates(rows, membership)`  | Sum data-leaf read/write B/s per enclosure from a leaf-name → enclosure-id mapping |
| `format_rate` / `format_percent` / `format_per_second` | Display formatters ("—" for unknown)                     |

**Data structures consumed / produced:**

| Structure                    | Reference                        |
| ---------------------------- | -------------------------------- |
| `MemorySample` / `VdevSample` / `MemoryRates` / `EnclosureRates` | [Memory samples][ds-memory] |

---

### `alignment_stats.py`

Pure data layer (no GTK) for the Alignment view: parses `zpool iostat -r`
since-boot request-size histograms, reads the ARC/prefetcher kstats and the
per-dataset objset kstats, and collects one `AlignmentSample` covering
every layer of the blocksize chain — member-disk sector geometry, pool
`ashift` (configured and effective), dataset
`recordsize`/`volblocksize`/`volsize` properties, and PVE VM disk options
(read from `/etc/pve/qemu-server` locally, or fetched from the compute
node over ssh on two-node installs — the same read-only channel the
dashboard uses). Two-node disk lines are `/dev/disk/by-path` iSCSI
devices; they carry the target IQN and LUN on their `VMOption` and
resolve to zvol short names through the storage host's LIO saveconfig
(`lun_backstore_map` / `resolve_bypath_disks`), so the VM layers see
disks in the topology the two-node installer wires. A PVE fetch that
comes back empty records its cause (`sample.pve_failure`), and by-path
devices the local LIO map cannot resolve are listed
(`sample.pve_bypath_dropped`) instead of vanishing. Each
source degrades on its own, and dataset properties degrade per pool: a
failed read lands in `AlignmentSample.dataset_read_failures` while the
other pools keep their rows.

**Key functions:**

| Function                                    | Purpose                                                            |
| ------------------------------------------- | ------------------------------------------------------------------ |
| `parse_zpool_iostat_r(text)`                | `-r` histogram output → `{pool: ReqHistogram}` (structure-matched: pool header carries the fixed column set) |
| `parse_zfs_size(text)` / `parse_bucket_label(label)` | zfs-get size strings / bucket labels → bytes                |
| `parse_objset_kstat(text)` / `read_objset_kstats(kstat_dir)` | per-dataset objset kstat bodies (`/proc/spl/kstat/zfs/<pool>/objset-*`, OpenZFS 2.2+) → `{dataset_name: counters}` |
| `compute_objset_rates(prev, cur)` / `average_request_sizes(counters)` | objset counter deltas between two samples (or since-boot counters) → per-dataset `ObjsetRates`: rates plus average read/write request sizes |
| `parse_pve_vm_conf(text, vmid)` / `read_pve_vm_options(conf_dir)` | PVE VM config lines → `{zvol short name: VMOption}` (records the VM-level `agent:` switch too, so guest probing can say "agent disabled" rather than "unreachable"; by-path disk lines are keyed by device string with the target IQN/LUN recorded, pending LIO resolution) |
| `parse_pve_conf_dump(text)` / `fetch_pve_vm_options(host, ...)` | Marker-delimited config dump → `{short name: VMOption}` / one `ssh root@<compute>` round-trip producing that dump (BatchMode, bounded timeout, empty dict on any failure with the cause recorded through the optional `errors` out-param) |
| `read_pve_vm_configs(conf_dir, config)`     | PVE configs wherever they live: the local directory first, then the compute-node fetch on two-node installs; resolves by-path lines to zvol short names via the local LIO LUN map, recording unresolvable devices |
| `lun_backstore_map(path)`                   | The storage host's targetcli saveconfig → `{(target IQN, LUN index): zvol short name}`; `{}` when the file is missing or this host has no LIO (compute node, single-node installs) — malformed entries are skipped, not fatal |
| `resolve_bypath_disks(vm_disks, lun_map)`   | Re-key by-path `VMOption`s to their zvol short names through the LUN map; returns `(resolved, dropped)` so unresolvable devices surface instead of silently vanishing |
| `topology_leaf_paths(node)`                | Device paths of every disk leaf under a `TopologyNode` (used to flatten pools into members and by the analysis rules to judge vdev groups) |
| `collect_alignment_sample(zfs_repo, disk_repo, ...)` | Probe all sources (zfs/zpool, lsblk sectors, kstats, PVE conf, guest filesystems via `alignment_guestfs`) with per-source degrade flags; also sets `pve_applicable` — False on single-node sites without PVE, where the VM layer is absent by design rather than a failed probe |

**Data structures consumed / produced:**

| Structure                    | Reference                        |
| ---------------------------- | -------------------------------- |
| `AlignmentSample` / `PoolAlignment` / `DatasetBlocks` / `ReqHistogram` / `ObjsetRates` / `VMOption` | [Alignment samples][ds-alignment] |

---

### `alignment_guestfs.py`

Guest filesystem blocksize probing for VM volumes (no GTK): a zvol's
`volblocksize` only pays off when the filesystem the guest keeps on that
volume writes blocks the volblock can carry whole, and that geometry is
invisible from the storage host — so the prober asks the VM through the
QEMU guest agent. Every command runs as `qm guest cmd <vmid> ping` / `qm guest exec`
locally when this host is the compute node, or over `ssh root@<compute>`
on two-node installs. The zvol↔guest-disk mapping is a deterministic
chain (`match_volumes`): a pinned `serial=` on the PVE disk line first;
otherwise the UUID/PARTUUID signature intersection between the zvol's
own partitions (read on the storage host via `lsblk /dev/zvol/…` —
filesystem UUIDs, GPT GUIDs, and LVM PV UUIDs cross the VM boundary
unchanged, no LUNs, no root) and the guest device tree from one
`lsblk -bJ` round-trip (children included, so dm/LVM mounts attribute
to their disk); size+bus position remains the last resort for blank
zvols. Clone-shared signatures are refused rather than guessed.
Filesystem block sizes come from one batched `stat -f -c %S`. Results
cache per (vmid, volume, volsize) with a TTL, because guest geometry is
quasi-static and the page refreshes every 1-300 s. Guest stdout comes
back under the `out-data` key of PVE's exec-status result — the shape
PVE itself prints, verified against the installed `QemuServer/Agent.pm`
(an earlier decoder read an `out` key no PVE sends, and every scripted
fixture agreed with it, so live probes failed uniformly behind
"unexpected qm output" until a production screenshot exposed the
drift). Every failure degrades per volume with a short reason that
names the actual condition (`qm guest` failures are classified against
PVE's own die strings: guest agent not configured in VM options, guest
agent not running, agent error with the underlying description, VM not
running; then disk not matched, clone-identical signatures, non-Linux
guest). The raw stderr of a failed `qm` call — and the raw first line
of an exec result that exited 0 but did not parse — are logged as WARN
lines, since the short reason alone cannot be re-diagnosed after the
fact.
`share/dev/validate-guestfs-probe.sh` validates the deployed chain in
production (run as root on the storage host; everything it executes is
read-only) and carries a `--self-check` mode that proves the plumbing
against an inline scripted `qm` runner with no host access — fenced by
`tests/test-validate-guestfs-probe`.

**Key functions:**

| Function                                    | Purpose                                                            |
| ------------------------------------------- | ------------------------------------------------------------------ |
| `GuestFsProber(config, runner, now, ttl)`   | Probe a batch of `(vmid, short name, bus, volsize, serial, signatures)` volumes → `{short name: GuestFsProbe}` (entries, a reason, and the `match_method` tier that identified the disk), with the TTL cache |
| `parse_qm_exec_output(text)` / `parse_lsblk_json(text)` | The guest-side wire formats: qm's JSON result and the `lsblk -bJ` device tree (`GuestDisk` nodes with signatures and local mounts) |
| `collect_zvol_signatures(paths, runner)`    | Storage-host side of the chain: `lsblk /dev/zvol/<pool>/<ds>` → the zvol's UUID/PARTUUID signature set per path (empty for blank/missing zvols) |
| `match_volumes(disks, volumes)`             | The three-tier chain — pinned serial, signature intersection with cross-volume uniqueness (clones refused), size+bus fallback |

---

### `alignment_analysis.py`

Pure rules engine (no GTK, no subprocess) behind the Alignment view:
consumes an `AlignmentSample` plus the user's workload survey and emits
`Finding` rows. Thresholds are named module constants (a pattern borrowed
from `kstat-analyzer`); the recommendation basis pairs observation with
declaration — pool-level request-size histograms, per-dataset observed
request sizes from the objset kstats (averaged over the interval between
the last two samples when that window carried traffic, else since boot),
ARC/prefetcher counters, and the vdev topology on one side, the declared
survey on the other — and every finding is advisory only: no rule acts
or emits a command. Each `Finding` carries the emitting rule's stable
`key`, which the view pairs with the subject to identify a row across
refreshes (messages may drift as counters move; identity must not).

**Key functions:**

| Function                                    | Purpose                                                            |
| ------------------------------------------- | ------------------------------------------------------------------ |
| `analyse(sample, survey, profiles, prev_sample)` | Compose the per-layer rule set → `list[Finding]`; *prev_sample* (the previous refresh's sample, may be `None`) is the interval baseline for the per-dataset observed request sizes |
| `classify_workload(hist, prefetch_stats)`   | Histogram + prefetcher vote → `WorkloadVerdict` (sequential / random-sync / mixed / insufficient, with confidence) |
| `vdev_groups(root)`                         | Yield `(class label, group node)` for every vdev group of a topology tree in `zpool status` order — shared by the mixed-geometry rules here and the view's topology table |
| `arc_readouts(arc, has_l2arc)`              | Memory-tier observation values as `{label: value-or-None}`         |
| `blocksize_ladder(sample)`                  | Per-pool ladder data for the Alignment view's visual: `LadderPool` rows carrying `LadderBar` rungs (device physical sectors, the ashift block, dataset blocksize groups, VM guest sectors, and probed guest filesystem blocksizes judged against their zvol's volblocksize), grouped by size with ×counts, in stack order, with Finding-severity states; sources degrade per pool exactly like the tables |

**Data structures consumed / produced:**

| Structure                    | Reference                        |
| ---------------------------- | -------------------------------- |
| `Finding` / `WorkloadVerdict` | [Alignment findings][ds-alignment] |
| `LadderPool` / `LadderBar`   | [Alignment findings][ds-alignment] |

---

### `alignment_page.py`

The Alignment view child of the Performance page's view stack: memory-tier
observations grid, Blocksize scan table (device → pool → dataset → VM),
Blocksize ladder (the same chain drawn as a log₂-scale visual per pool,
built through `charting.create_blocksize_ladder` — matplotlib when
installed, the Cairo `BlocksizeLadder` here as the fallback renderer),
Pool topology table (each pool's vdev classes and their member disks with
the pool's effective `ashift`; a failed `zpool status` read for one pool
keeps its row with whatever `ashift` is known), Findings & Recommendations
table with severity markers, and the per-pool
Workload readout. Refreshes independently of the charts view with the
same off-thread collect / `GLib.idle_add` apply pattern and its own
pending-guard flag. Refreshes are scroll-stable: every apply saves the
page's vertical offset (via the `app.performance_scrolled` window
exposed by `memory_page`) and restores it clamped once GTK has allocated
the new rows — the datasets-page idiom — while all four tables
reconcile in place on stable keys (`_reconcile_rows`: the chain,
topology, and findings tables on hidden identity-key columns), so
surviving rows keep their positions even when their message numbers
drift, and a changed row shifts only the rows below it. The survey
dialog's save runs the same refresh path, so the page behind the dialog
holds its position too.

**Key functions / classes:**

| Function                              | Purpose                                                            |
| ----------------------                | ------------------------------------------------------------------ |
| `create_alignment_view(app)`          | Build the view box, ladder, tables (width-persisted; the chain, topology, and findings tables carry a hidden identity-key column), and value grid |
| `refresh_alignment_view(app)`         | Collect an alignment sample off-thread and update on idle          |
| `_apply_alignment_sample(app, sample)`| Synchronously apply a sample: readouts, chain, ladder, topology, findings, workload, then schedule the clamped scroll restore |
| `_reconcile_rows(store, rows, key_column)` | Ordered in-place reconcile: update survivors, remove vanished rows, insert new rows at their ordered position |
| `BlocksizeLadder`                     | Cairo-drawn blocksize ladder on a `Gtk.DrawingArea` — the fallback renderer (see `charting.create_blocksize_ladder`); same shared vocabulary, so the visual degrades in quality only, never in meaning |

**Called modules / imported helpers:**

| Module              | Purpose in this module                          |
| ------------------- | ----------------------------------------------- |
| `alignment_stats`   | Sample collection                               |
| `alignment_analysis`| Findings, workload verdicts, memory readouts, ladder data (`blocksize_ladder`), and the shared `vdev_groups` topology walk |
| `charting`          | Blocksize-ladder factory and shared ladder vocabulary (renderer selection) |
| `feature_config`    | Survey and workload-profile reads               |
| `gui_helpers`       | Section headers, notes, treeview column setup   |

---

### `alignment_dialogs.py`

The Survey… dialog (advisory input half of the Alignment view's
recommendation basis): pick a dataset from the last sample and a declared
workload profile — or "(not surveyed)" — and save. The dataset selected in
the Blocksize scan (a Dataset or VM row; Pool and Device rows name no
single dataset) is preloaded when the dialog opens. Registered as the
always-enabled Survey… button for the Performance page in
`action_dispatch` (`PAGE_SPECS["memory"]` / `ACTION_HANDLERS["memory"]`).

**Key functions:**

| Function                              | Purpose                                                            |
| ------------------------------------- | ------------------------------------------------------------------ |
| `open_alignment_survey(app)`          | Run the dialog; on OK persist via `save_alignment_survey`, log one INFO line, and refresh the Alignment view in place |

---

## Managers and helpers

### `path_utils.py`

Shared path-resolution helpers for the Python layer. Mirrors the Bash
`$mydir` / `find_zfsutility_script` / `remote_zfsutilities_bin` behavior so
the GTK GUI can locate sibling scripts, read the deployed version, resolve
the built docs path, and resolve remote SSH paths without hard-coding
installation locations. Remote SSH commands are multiplexed through
`ssh_command()` (ControlMaster/ControlPersist), so recurring callers such
as the Dashboard poll reuse one connection instead of logging in per call.

**Key functions:**

| Function                                   | Purpose                                            |
| ------------------------------------------ | -------------------------------------------------- |
| `get_script_dir(depth=1)`                  | Return the caller's source-file directory          |
| `find_script(name, script_dir=None)`       | Search candidate directories for a sibling script  |
| `resolve_local_bin(name, script_dir=None)` | Absolute path to a sibling executable, or `None`   |
| `is_deployed_layout(script_dir=None)`      | `True` if running inside a versioned deployment    |
| `get_version(script_dir=None)`             | Read the `VERSION` file for the current layout     |
| `get_docs_path(script_dir=None)`           | Path to built docs `index.html`, or `None`         |
| `get_profile_runner_path(script_dir=None)` | Path to `profile_runner.py` for cron / Run Now     |
| `ssh_command(host, remote_cmd)`            | Multiplexed ssh argv for a root command on a host  |
| `resolve_remote_bin(host, timeout=15)`     | Resolve remote active-version `bin/` over SSH      |
| `resolve_remote_script(host, name)`        | Remote path to a script, or just `name` on failure |
| `resolve_remote_version(host, timeout=15)` | Read remote `VERSION` file over SSH                |
| `remote_version_path()`                    | Remote `VERSION` path used by version probes       |

**Environment overrides:**

| Variable                      | Purpose                                                                          |
| ----------------------------- | -------------------------------------------------------------------------------- |
| `ZFSUTILITIES_VERSION_BASE`   | Base directory for versioned deployments (default `/usr/local/lib/zfsutilities`) |
| `ZFSUTILITIES_REMOTE_BIN`     | Remote `bin/` path used by `resolve_remote_bin`                                  |
| `ZFSUTILITIES_REMOTE_VERSION` | Remote `VERSION` path used by `resolve_remote_version`                           |

**Called modules / imported helpers:** none (stdlib only).

---

### `profile_manager.py`

CRUD for saved profile JSON files under the profiles directory.

**Key functions:**

| Function                                                                   | Purpose                                |
| -------------------------------------------------------------------------- | -------------------------------------- |
| `build_profile_name(user, tab, name)`                                      | Construct `<user>-<tab>-<name>`        |
| `create_profile(...)`                                                      | Save current tab settings as a profile |
| `load_profile(name)` / `save_profile(name, data)` / `delete_profile(name)` | Profile CRUD                           |
| `list_profiles()`                                                          | Return all profiles sorted by name     |
| `profile_exists(name)`                                                     | Check for duplicate names              |
| `validate_custom_name(name)`                                               | Reject illegal characters              |

**Called modules / imported helpers:**

| Module          | Purpose in this module           |
| --------------- | -------------------------------- |
| `backup_config` | Profiles directory and `log_msg` |

---

### `profile_dialogs.py` (schedule add/recall dialogs)

Simple GTK dialogs for adding a new profile and recalling an existing one.

**Key functions:**

| Function                          | Purpose                            |
| --------------------------------- | ---------------------------------- |
| `show_add_profile_dialog(...)`    | Prompt for a profile name and save |
| `show_recall_profile_dialog(...)` | List profiles of a given tab type  |

**Called modules / imported helpers:**

| Module            | Purpose in this module |
| ----------------- | ---------------------- |
| `profile_manager` | Profile CRUD           |
| `gui_helpers`     | Dialog helpers         |
| `logging_config`  | `log_msg`              |

---

### `notifications.py`

Desktop and email run-completion notifications. `notify_run_finished()` is
the single entry point, called from `profile_runner.main()` (scheduled and
Run-Now runs) and `BackupRunner._finish()`/`cancel()` (interactive GUI
runs); it gates each channel independently by mode (off / failures / all)
and per-run-type toggles, then delivers. Delivery is best effort: failures
WARN to the session log and never fail the run. On the GUI main thread the
actual delivery runs on a daemon thread (log lines hop back via
`GLib.idle_add`) so a slow SMTP server cannot freeze the interface;
headless callers run synchronously.

Desktop bubbles are delivered to the logged-in desktop session's
notification daemon — target user resolved, in order, from the
`ZFSUTILITIES_NOTIFICATION_DESKTOP_USER` override, `PKEXEC_UID` (set by
the pkexec elevation on the GUI's normal launch path), `SUDO_USER`, the
active graphical session reported by `loginctl` (covers scheduled root
runs and Wayland sessions), and finally the X11 socket owner —
preferring `notify-send` and falling back to `gdbus` (`dbus-send`
cannot express the `a{sv}` hints argument). Email goes through
user-configured SMTP via `smtplib`, so it works from root cron without a
local mail agent. GLib is loaded dynamically: importing this module never
requires `python3-gi`, keeping it safe for GUI-less hosts and outside the
test suite's GUI-module closure.

**Key functions:**

| Function                                                        | Purpose                                                                  |
| --------------------------------------------------------------- | ------------------------------------------------------------------------ |
| `notify_run_finished(result, name, run_type, rc, ...)`           | Gate and dispatch notifications for one finished run; never raises       |
| `send_desktop_notification(summary, body, icon, urgency, ...)`   | Deliver one desktop bubble; returns success                              |
| `send_email(subject, body, email_cfg, ...)`                      | Send one notification email; returns success                             |
| `send_desktop_test(...)` / `send_email_test(...)`                | Dialog test buttons; report via `on_done` callback                       |
| `load_smtp_password()` / `save_smtp_password(password)`          | Root-only 0600 credentials file (`smtp-credentials.json`); empty removes  |
| `normalize_run_type(run_type)` / `run_type_label(run_type)`      | Canonical type keys (`prune` → `retention`) and GUI labels               |

**Environment overrides:**

| Variable                                       | Purpose                                                       |
| ---------------------------------------------- | ------------------------------------------------------------- |
| `ZFSUTILITIES_NOTIFICATION_DESKTOP_TIMEOUT`    | Desktop delivery subprocess timeout in seconds (default `10`) |
| `ZFSUTILITIES_NOTIFICATION_EMAIL_TIMEOUT`      | SMTP timeout in seconds (default `30`)                        |
| `ZFSUTILITIES_NOTIFICATION_DESKTOP_USER`       | Force the desktop-notification target user                    |

**Called modules / imported helpers:**

| Module           | Purpose in this module                                  |
| ---------------- | ------------------------------------------------------- |
| `feature_config` | `get_notifications_config` for channel gating           |
| `config_core`    | `load_config` when no config is handed in               |
| `logging_config` | `log_msg`, `get_log_sink`                                |
| `backup_history` | `format_duration` for message bodies                    |
| `disk_repository`| `format_bytes` for message bodies                        |
| `paths`          | SMTP credentials file path                              |

**Data structures consumed / produced:**

| Structure              | Reference                                                        |
| ---------------------- | ---------------------------------------------------------------- |
| `notifications` config | [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson) |

---

### `notifications_dialog.py`

The Settings → **Notifications…** dialog: per-channel mode combo (Off / Failures
only / All runs), six run-type toggles per channel, SMTP connection fields
with a masked password entry, and **Show test notification** / **Send test
email** buttons that exercise the delivery code with the dialog's current
(unsaved) values. OK persists through `save_notifications_config` plus the
0600 credentials file; the password test uses a transient override so the
stored password is not needed to validate unsaved edits.

**Key functions / class:**

| Function / class                 | Purpose                                                        |
| -------------------------------- | -------------------------------------------------------------- |
| `NotificationsDialog(parent, config)` | Build and `run()` the dialog; saves on OK                 |

**Called modules / imported helpers:**

| Module             | Purpose in this module                    |
| ------------------ | ----------------------------------------- |
| `notifications`    | Delivery tests, password store, labels    |
| `feature_config`   | Config normalization and persistence      |
| `logging_config`   | `log_msg` for the save record             |

---

### `cron_manager.py`

Generates, interprets, and previews the cron drop-in file that schedules
profiles. Generated job lines launch the runner with `ZFSUTILITIES_FROM_CRON=Y`
and pipe its merged stdout/stderr through a line-buffered awk timestamp
stamper into the configured cron log, so every line that reaches it
(including pre-session-log tracebacks) carries its write time. The marker
lets `profile_runner.py` silence its own streams once its session log
exists, keeping the cron log limited to pre-log failures. Cron terminates a
job's command at the first unescaped `%` (crontab(5)), so the command
portion is emitted with every bare `%` backslash-escaped (`\%`) — stamper
format, profile names, paths, and user conditions alike — with cron
stripping the backslash before the shell runs the command. The drop-in and
its logrotate companion are persisted `/etc` state that a version upgrade
can outrun, so `converge_scheduler_files()` re-derives their expected
content at GUI startup and at the start of every scheduled run, rewriting
each only when it differs.

The drop-in also carries the nightly `backup-settings` line whenever the
config's `settings_backup.daily` key is on (the default). The line names the
script by its absolute path, because the drop-in's `PATH` lacks the
deployment's `bin` directory, and uses the same stamper and `%` escaping as
the profile lines. The time comes from `settings_backup.daily_hour` and
`daily_minute` (00:17 by default). The cron drop-in is created when an
active profile exists or this line is enabled; the logrotate drop-in only
when active profiles exist.

**Key functions:**

| Function                                       | Purpose                                                    |
| ---------------------------------------------- | ---------------------------------------------------------- |
| `build_cron_content(profiles, runner_path, cron_log[, settings_line])` | Render the full drop-in content for the given profiles, plus the optional settings-backup line |
| `write_cron_file(profiles, runner_path, cron_log[, settings_line])` | Regenerate the cron drop-in from scratch               |
| `build_settings_backup_line(config, cron_log)` | Build the nightly `backup-settings` line, or `None` when the daily backup is off or the script is not found |
| `converge_scheduler_files(config)`             | Rewrite the cron/logrotate drop-ins only when they differ from the generated content |
| `generate_cron_line(profile, runner_path, cron_log)` | Build one crontab line                                |
| `interpret_cron(expression)`                   | Human-readable description of a cron expression            |
| `next_run_times(expression, count)`            | Next `count` datetimes matching the expression             |
| `format_next_runs(expression)`                 | Formatted next-run preview                                 |
| `_parse_weekday(value)`                        | Parse weekday field with optional `#n`/`#L` ordinal suffix |
| `_match_weekday_ordinal(date, weekday, specs)` | Check whether `date` satisfies ordinal specs               |
| `_format_ordinal_specs(specs)`                 | Human-readable phrase for ordinal specs                    |

**Called modules / imported helpers:**

| Module          | Purpose in this module |
| --------------- | ---------------------- |
| `backup_config` | `log_msg`              |
| `config_core`   | `get_paths_config`, `get_settings_backup_config` |
| `logrotate_manager` | Drop-in content and writer for convergence          |
| `path_utils`    | `get_profile_runner_path`, `find_script` |
| `profile_manager` | `list_profiles` for convergence |

---

### `logrotate_manager.py`

Writes the logrotate drop-in that keeps the persistent logs bounded: the
cron log, the scrub-manager event log, and the Rewrite Data file-list log
are rotated weekly (eight generations, early rotation past a size guard) and
compressed. The cron and scrub-manager logs are recreated readable by
non-root users. The Rewrite Data log is rotated by `copytruncate` instead,
because a dataset rewrite keeps it open for hours. All paths come from the
`paths` section of the main configuration file; the drop-in is rewritten
whenever the cron schedule is saved, converged to the current format at GUI
startup, at the start of every scheduled run, and once a day from `bashinit`
(`cron_manager.converge_scheduler_files`), and removed by
`uninstall-zfsutilities`. A missing drop-in is created when a profile is
active or the log directory exists, so a host with no scheduled profile still
rotates its logs.

**Key functions:**

| Function                            | Purpose                                            |
| ----------------------------------- | -------------------------------------------------- |
| `build_logrotate_content(paths_cfg)` | Render the drop-in content from the paths section |
| `write_logrotate_file(paths_cfg)`   | Write (or refresh) the drop-in at the configured path |

**Called modules / imported helpers:**

| Module          | Purpose in this module |
| --------------- | ---------------------- |
| `backup_config` | `log_msg`              |

---

### `log_maintenance.py`

Daily log housekeeping for hosts where no scheduled runner or GUI runs.
Session-log pruning and the logrotate drop-in are otherwise driven only by the
scheduled profile runner and the GUI, so a host that runs just the bash
command-line tools never pruned its session logs. `bashinit` runs this module
at most once a day (stamp file `.log-maintenance` in the log directory) for a
root, directly-executed script. A retention of 0 keeps every session log.

**Key functions:**

| Function                      | Purpose                                                                  |
| ----------------------------- | ------------------------------------------------------------------------ |
| `run_log_maintenance(config)` | Prune session logs past `log_retention_days`, then converge the drop-ins; the drop-ins are converged only on a host with a deployed version (a directory under the version base), so a fresh install does not get cron and logrotate files before it runs |
| `main()`                      | CLI entry point used by `bashinit`; logs a `WARN` and returns 1 on error |

**Called modules / imported helpers:**

| Module           | Purpose in this module                                    |
| ---------------- | --------------------------------------------------------- |
| `config_core`    | `load_config`, `get_log_retention_days`, `prune_old_logs` |
| `cron_manager`   | `converge_scheduler_files`                                |
| `logging_config` | `log_msg` for failure warnings                            |

---

### `scrub_manager.py`

Scrub state parsing, queue management, and start/pause/resume/stop actions.

**Key classes:**

| Class        | Purpose                                                                                                                                                                                                         |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ScrubState` | Enum: `NONE`, `PENDING`, `SCANNING`, `PAUSED`, `FINISHED`, `CANCELED`, `UNKNOWN`                                                                                                                                |
| `ScrubInfo`  | Dataclass with state, progress, remaining time, ETA, errors                                                                                                                                                     |
| `ScrubQueue` | Persistent pending/active/paused/finished pool sets with concurrency target; an explicit constructor `target` overrides and re-persists the persisted value, buckets are disjoint, stale entries are pruned by `tick()` only after several consecutive misses, and `reload()` re-reads persisted state before each tick in long-lived instances (GUI Pools tab/Dashboard, headless scrub-profile loop). `paused` holds only user-intentional pauses — scrubs displaced by the target are paused live and requeued as `pending` |

**Key functions:**

| Function                                                              | Purpose                                            |
| --------------------------------------------------------------------- | -------------------------------------------------- |
| `parse_scrub_status(text)`                                            | Parse `zpool status` output into `ScrubInfo`       |
| `get_all_pool_scrub_states()`                                         | Map every online pool to its `ScrubInfo`           |
| `start_scrub()` / `pause_scrub()` / `resume_scrub()` / `stop_scrub()` | Scrub actions                                      |
| `sync_system_scrub_for_pools()`                                       | Enable/disable systemd weekly/monthly scrub timers |
| `load_scrub_state()` / `save_scrub_state()`                           | Persist queue state                                |

**Called modules / imported helpers:**

| Module             | Purpose in this module         |
| ------------------ | ------------------------------ |
| `zfs_repository`   | Pool status and scrub commands |
| `file_locking`     | `scrub_state_*` lock helpers   |
| `zfs_lock_manager` | Per-pool scrub locks           |
| `backup_config`    | `log_msg`                      |

**Data structures consumed / produced:**

| Structure                                | Reference               |
| ---------------------------------------- | ----------------------- |
| Scrub state / `ScrubInfo` / `ScrubQueue` | [Scrub state][ds-scrub] |

---

### `pool_watch.py`

Independent per-pool watch window that auto-refreshes a dataset tree for a
single pool.

**Key class:**

| Class             | Purpose                                   |
| ----------------- | ----------------------------------------- |
| `PoolWatchWindow` | Standalone window with auto-refresh timer |

**Called modules / imported helpers:**

| Module           | Purpose in this module |
| ---------------- | ---------------------- |
| `gui_helpers`    | Tree building helpers  |
| `logging_config` | `log_msg`              |

---

### `dataset_actions.py`

Action handlers for the Datasets tab: snapshot, delete, hold, rollback, browse,
show-big-stuff, mount, and unmount for filesystems, snapshots, and volume loop
devices. A volume mounts through its live device; a volume snapshot through a
read-only snapshot device.

**Key functions:**

| Function                                                     | Purpose                                   |
| ------------------------------------------------------------ | ----------------------------------------- |
| `on_datasets_snapshot()`                                     | Snapshot selected datasets                |
| `on_datasets_delete()`                                       | Delete selected datasets/snapshots/holds; snapshot deletions releasing `offsite-*` holds release online reciprocal holds after destroy and refuse offline counterpart pools unless overridden |
| `on_datasets_hold()`                                         | Place holds on selected snapshots         |
| `on_datasets_rollback()`                                     | Rollback a dataset to a selected snapshot; a volume snapshot attached to a loop device is refused until it is unmounted |
| `on_datasets_browse()`                                       | Open the selected filesystem or snapshot in the default file manager; refuses with a warning when the target is not mounted (or the snapshot's parent is not) or the mountpoint path is unreachable despite `mounted=yes` (orphaned/shadowed mount — the warning points at the Dashboard's Repair Mount Order) |
| `on_datasets_show_big_stuff()`                               | Run `zfsshowbigstuff` on the selected pool and log the output |
| `on_datasets_mount()`                                        | Mount selected filesystems/snapshots/volume loop devices (and volume partitions); unmounted ancestors are mounted first (root-first), skipping `canmount=off` ancestors; directly selected `canmount=off` filesystems are skipped the same way; for snapshots whose parent is unmounted, a dialog offers to mount the parent datasets root-first before the snapshots. A target, or an ancestor it would mount, that has reachable mounted children beneath it is refused — the reason names them and points at the Dashboard repair; the check runs before any lock or mount and again once the locks are held, so a child mounted while the locks were waited for is still caught. A selected volume snapshot attaches a read-only snapshot device; the live disk of a running VM is refused with an offer to mount a snapshot instead; on a volume or a volume-snapshot row the action asks the loop-device listing itself and ignores a stale mounted flag |
| `on_datasets_unmount()`                                      | Unmount selected filesystems/snapshots/volume loop devices (and volume partitions); mounted children are unmounted first (deepest-first), with automatic recovery of unreachable mounts (remount unmounted parents for orphaned mounts; lift covering ancestors and remount them afterwards for shadowed mounts); on a volume or a volume-snapshot row the action asks the loop-device listing itself and ignores a stale mounted flag |
| `run_mount_repair(app, scope=None)`                          | Plan a mount-order repair, confirm it with the operator, and execute it with verification; tri-state return (`None` clean, `False` cancelled/failed, `True` success). Called by the Dashboard's **Repair Mount Order** action (whole-system scope) |
| `_mount_one_volume_snapshot(item, repo, app)`                  | Expose a volume's snapshot devices, then attach one of its snapshots to a read-only loop device; a mount that fails after the exposure restores the volume's own `snapdev` setting at once, and the wait for the snapshot's device is bounded at ten seconds |
| `_refuse_live_disk(app, dataset, vmid)`                        | Refuse the live disk of a running VM and offer its newest snapshot instead |
| `_detach_loop_device(name, device, repo, app)`                 | Unmount every mounted partition of a loop device, then detach it (volume or volume snapshot) |

**Called modules / imported helpers:**

| Module             | Purpose in this module                  |
| ------------------ | --------------------------------------- |
| `gui_helpers`      | Dialogs, busy-process diagnosis         |
| `datasets_page`    | Refresh tree and button sensitivity; `loop_mounted_key` decides whether a row is mounted through a loop device |
| `command_builders` | `BashStep` for destructive operations   |
| `zfs_lock_manager` | Pre-flight lock checks and direct locks |
| `mount_diagnostics` | Read-only mount options, kernel-message explanations |
| `zvol_snapshot_devices` | Temporary exposure of a volume's snapshot devices |
| `zfs_repository`      | `find_mount_order_problems`, `mount_order_property_fixes`, `mounted_beneath`, `describe_mounted_children`, `lies_beneath` for mount-order detection, the mount guard, and repair planning |
| `backup_config`    | `log_msg`                               |

**Data structures consumed / produced:**

| Structure  | Reference               |
| ---------- | ----------------------- |
| `BashStep` | [BashStep][ds-bashstep] |

---

### `mount_diagnostics.py`

Read-only mounts for loop-attached volumes: the mount options per filesystem,
the signatures that are not a filesystem, and the explanations of kernel
messages. Pure functions only — no GTK, no subprocess; the kernel lines come
from `ZfsRepository.kernel_messages()`. A read-only mount never replays a
journal or log, and every message states what was observed, on which device.

**Key functions:**

| Function                                    | Purpose                                   |
| ------------------------------------------- | ----------------------------------------- |
| `readonly_mount_options(fstype)`            | Return the mount type and options for a read-only mount: `ext4` with `noload` for `ext3`/`ext4`, `norecovery` for `xfs` and `f2fs`, plain `ro` otherwise |
| `unmountable_signature(fstype)`             | Return what a blkid signature is in plain words (a swap area, an LVM physical volume, a LUKS-encrypted container, a RAID member, a ZFS pool member), or `None` for a filesystem |
| `classify_kernel_line(line)`                | Return a kernel message's family: `cleanup`, `journal`, `tree`, `io`, `superblock`, `unclassified`, or `None` for an informational line |
| `next_step_for(errors)`                     | Return the next step for a list of kernel error lines; the cause outranks its consequence |
| `explain_mount_failure(device, stderr, kernel_lines)` | Return a `MountFailure`: the headline, the next step, and the kernel lines that name the device |
| `kernel_error_review(loop_dev, kernel_lines)` | Return a `KernelErrorReview`: the errors and the cleanup lines logged for a loop device since its last attach, with the next step |

---

### `zvol_snapshot_devices.py`

Temporary exposure of a volume's snapshot devices, so a volume snapshot can
be mounted. A snapshot has no block device of its own while the volume's
`snapdev` property is `hidden` (ZFS's default). The module sets the property
to `visible` for as long as one of the volume's snapshots is loop-attached
and restores the volume's own setting when the last one detaches. It writes
the previous setting to `snapshot_device_exposures.json` in the state
directory before it changes anything, so a GUI crash cannot leave a
volume exposed. Setting `snapdev` creates and removes only the snapshot
devices, so the volume itself is untouched while it is in use. Callers hold
the volume's dataset write lock; the module has no lock of its own. Every
function returns a one-line reason instead of raising.

**Key functions:**

| Function                                    | Purpose                                   |
| ------------------------------------------- | ----------------------------------------- |
| `load_exposures(state_path=None)`           | Return `{volume: {value, source}}` from the state file; a missing or malformed file reads as empty |
| `save_exposures(exposures, state_path=None)` | Write the record whole and rename it into place, cleaning up the temp file on failure; returns success/failure |
| `snapshot_devices_attached(repo, volume)`   | Return `True` while a loop device is attached to a snapshot of the volume — matched by device id — or when that cannot be read (`None` or error); returns `False` if the volume no longer exists |
| `expose_volume_snapshots(repo, volume, state_path=None)` | Record the volume's `snapdev` setting, then set it to `visible`; a volume that is already visible is left alone and not recorded |
| `release_volume_snapshots(repo, volume, state_path=None)` | Restore the recorded setting when no snapshot of the volume is attached; drops stale records for destroyed or already-hidden volumes; a failed restore keeps the record |
| `reconcile_volume_snapshots(repo, state_path=None, lock=None)` | Release every recorded volume that has no snapshot attached — the GUI-crash path, run once per GUI start; `lock(volume)` is entered around each release, and a volume whose lock cannot be had stays recorded; returns `(volume, reason)` pairs |

**Called modules / imported helpers:**

| Module           | Purpose in this module                                      |
| ---------------- | ----------------------------------------------------------- |
| `zfs_repository` | `block_device_id` and `zvol_device_path` for device lookups |
| `paths`          | The state file's path                                       |
| `logging_config` | `log_msg`                                                   |

---

### `pool_actions.py`

Action handlers for the Pools tab: watch, details, import/export, add/remove
registry entries, and scrub queue operations.

**Key functions:**

| Function                                  | Purpose                                                                              |
| ----------------------------------------- | ------------------------------------------------------------------------------------ |
| `on_pools_watch()`                        | Open `PoolWatchWindow` for selected pools                                            |
| `on_pools_import()` / `on_pools_export()` | Import/export pools; every export runs preparation and `zpool export` in bounded worker threads while pumping GTK events so the window stays responsive (`_prepare_pools_page_export`: batched pool-wide blocker scan, safe unmounts, per-blocker approvals, externally-exported detection — a held pool is refused with a non-empty blocker dialog and never exported bare). Failures and stalls still get reactive diagnosis and per-blocker recovery before retrying |
| `on_pools_add()` / `on_pools_remove()`    | Modify the registered pool list                                                      |
| `on_pools_save()` / `on_pools_revert()`   | Persist/revert pool registry                                                         |
| Scrub action handlers                     | start, pause, resume, stop                                                           |

**Called modules / imported helpers:**

| Module          | Purpose in this module        |
| --------------- | ----------------------------- |
| `pools_page`    | Refresh and selection helpers |
| `scrub_manager` | Scrub queue actions           |
| `pool_watch`    | Watch window                  |
| `gui_helpers`   | Dialog helpers                |
| `backup_config` | Save pools, `log_msg`         |

**Data structures consumed / produced:**

| Structure                  | Reference               |
| -------------------------- | ----------------------- |
| `pools` config object      | [JSON config][ds-json]  |
| Scrub state / `ScrubQueue` | [Scrub state][ds-scrub] |

---

### `iscsi_enroll.py`

Two-node iSCSI enrollment offer for newly created or migrated pools. After
the Create Pool wizard creates a pool on the storage host in a two-node
configuration, this module asks whether to run the
[`enroll-iscsi-pool`](../commands-and-modules/two-node.md#enroll-iscsi-pool-storage-node)
script: it adds the pool to the `POOL_TARGET` map in `node.conf` on both
nodes, creates the pool's iSCSI target on the storage host, and rescans the
compute host. The Migrate Pool cutover also uses these helpers to decide
whether a chained `repair-iscsi-luns` step is needed. Decision logic is kept
in pure helpers (testable without GTK); the enrollment itself runs as a
non-fatal `BashStep` on the dataset runner so an enrollment failure does not
look like a pool-creation failure.

**Key functions:**

| Function                                               | Purpose                                                                                                           |
| ------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| `derive_target_short(pool_name)`                       | Derive the iSCSI target short name (lowercase, keeping only `[a-z0-9.-]`); mirrors the bash `derive_target_short` |
| `is_iscsi_managed_pool(pool_name, config)`             | True when the config is two-node and the pool has a `POOL_TARGET` entry                                           |
| `build_enroll_command(pool_name, short_name, dry_run)` | Pure `enroll-iscsi-pool` argv builder                                                                             |
| `log_manual_enrollment_steps(pool_name)`               | Log the three manual enrollment steps (used when the offer does not apply or is declined)                         |
| `offer_iscsi_enrollment(app, pool_name, on_done)`      | GTK offer dialog; hands the enrollment step to the dataset runner, or logs the manual steps and returns False     |

**Called modules / imported helpers:**

| Module                      | Purpose in this module                        |
| --------------------------- | --------------------------------------------- |
| `node_config`               | Two-node/host detection, `POOL_TARGET` lookup |
| `command_builders`          | `BashStep`                                    |
| `path_utils`                | `resolve_local_bin`                           |
| `disks_page` / `pools_page` | Post-enrollment refresh                       |
| `backup_config`             | `log_msg`                                     |

**Data structures consumed / produced:**

| Structure                     | Reference                                                                                            |
| ----------------------------- | ---------------------------------------------------------------------------------------------------- |
| `node.conf` `POOL_TARGET` map | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |
| `BashStep`                    | [BashStep][ds-bashstep]                                                                              |

---

### `proxmox_enroll.py`

Proxmox storage enrollment offer for newly created or migrated pools. A pool
is only visible to the Proxmox GUI once it is registered as a Proxmox storage
(Datacenter → Storage): a `zfspool` entry on the local host in single-node
mode, an `iscsi` entry on the compute host in two-node mode. After a pool is
created on the Disks page (chained after the iSCSI enrollment offer in
two-node mode), after a Migrate Pool cutover, or on demand from the Disks
page's **Enroll in Proxmox…** button, this module asks whether to run the
[`enroll-proxmox-pool`](commands.md#enroll-proxmox-pool) script to do that
automatically, and provides the pure helpers that decide whether the offer
applies at all. Decision logic is kept in pure helpers (testable without
GTK); the enrollment itself runs as a non-fatal `BashStep` on the dataset
runner so an enrollment failure does not look like a pool-creation failure.

**Key functions:**

| Function                                                    | Purpose                                                                                                    |
| ----------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `derive_storage_id(pool_name, two_node)`                    | Derive the default Proxmox storage ID (the pool name, or `iscsi-<short>` in two-node mode)                 |
| `storage_id_is_valid(text)`                                 | Validate a Proxmox storage ID (mirrors the bash check)                                                     |
| `parse_storage_ids(status_text)`                            | Extract storage IDs from `pvesm status` output                                                             |
| `pvesm_status_argv(config)` / `pvesm_presence_argv(config)` | Build the argv that lists storages / probes for `pvesm` (local in single-node mode, compute-host ssh in two-node mode) |
| `build_enroll_command(pool_name, storage_id, dry_run)`      | Pure `enroll-proxmox-pool` argv builder                                                                    |
| `query_storage_ids(config, run)`                            | Registered storage IDs, or None when `pvesm status` is unreadable                                          |
| `proxmox_present(config, run)`                              | True when the host that runs `pvesm` for the config has it                                                 |
| `log_manual_enrollment_steps(pool_name, include_iscsi)`     | Log the manual steps that register the pool with Proxmox                                                   |
| `offer_proxmox_enrollment(app, pool_name, on_done)`         | GTK offer dialog; hands the enrollment step to the dataset runner, or logs the manual steps and returns False |
| `on_disks_enroll_proxmox(app)`                              | Disks page action: enroll the pool selected in the pool drop-down                                          |

**Called modules / imported helpers:**

| Module                      | Purpose in this module                                                    |
| --------------------------- | ------------------------------------------------------------------------- |
| `node_config`               | Mode/host detection                                                       |
| `iscsi_enroll`              | `derive_target_short` and `is_iscsi_managed_pool` (two-node prerequisites) |
| `command_builders`          | `BashStep`                                                                |
| `path_utils`                | `resolve_local_bin`                                                       |
| `disks_page` / `pools_page` | Post-enrollment refresh and button sensitivity                            |
| `backup_config`             | `log_msg`                                                                 |

**Data structures consumed / produced:**

| Structure              | Reference                                                                                            |
| ---------------------- | ---------------------------------------------------------------------------------------------------- |
| `node.conf` mode/hosts | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |
| `BashStep`             | [BashStep][ds-bashstep]                                                                              |

---

### `retention_actions.py`

Action handlers for the Retention Policies tab: add/remove policies and
buckets, run prune, and dirty-state tracking.

**Key functions:**

| Function                                                     | Purpose                                                                                                                                       |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `on_retention_add_policy()` / `on_retention_remove_policy()` | Manage per-pool policies                                                                                                                      |
| `on_retention_add_bucket()` / `on_retention_remove_bucket()` | Manage buckets                                                                                                                                |
| `on_retention_prune()`                                       | Prune selected pools; respects retention policies by default, or deletes all matching snapshots when **Ignore retention policies** is checked |
| `on_retention_save()` / `on_retention_revert()`              | Persist/revert                                                                                                                                |
| `check_retention_dirty()`                                    | Highlight unsaved changes                                                                                                                     |

**Called modules / imported helpers:**

| Module             | Purpose in this module              |
| ------------------ | ----------------------------------- |
| `feature_config`   | Retention getters/setters, defaults |
| `retention_page`   | Page helpers and constants          |
| `command_builders` | Build retention `BashStep`          |
| `gui_helpers`      | Button markup helpers               |
| `zfs_lock_manager` | Pre-flight pool lock checks         |
| `logging_config`   | `log_msg`                           |

**Data structures consumed / produced:**

| Structure                 | Reference               |
| ------------------------- | ----------------------- |
| `retention` config object | [JSON config][ds-json]  |
| `BashStep`                | [BashStep][ds-bashstep] |

---

### `gui_helpers.py`

Reusable GTK helpers and utility functions used by nearly every page.

**Key classes:**

| Class              | Purpose                                                                                                                                                                                                                                                 |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `DirtyTracker`     | Generic save/revert dirty-state tracker                                                                                                                                                                                                                 |
| `EditableListView` | Reusable ListStore with Add/Remove/Move                                                                                                                                                                                                                 |
| `TreeSearch`       | Debounced search with prev/next for a `Gtk.TreeView`                                                                                                                                                                                                    |
| `TextViewSearch`   | Search/navigation for a `Gtk.TextView`; matches are stored as character offsets (not `Gtk.TextIter`s, which buffer edits invalidate) so prev/next keeps working as the buffer grows; `refresh()` re-runs the query against the current text — folding in new lines, or resyncing after a re-render or a trim — without scrolling, and reports `0 matches` when none remain |
| `LogPopoutWindow`  | Independent window for popping out the info panel                                                                                                                                                                                                       |
| `UIStateManager`   | Debounced save/restore of window geometry                                                                                                                                                                                                               |
| `LogFontController` | Relative font sizing for one log `Gtk.TextView` (±4 steps of 1.5 pt via a per-widget CSS class), persisted in `ui_state` under `font_sizes`                                                                                                             |

**Key functions:**

| Function                                                             | Purpose                                                                                                                       |
| -------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `build_full_dataset_name()`                                          | Walk tree parents to build the full ZFS name                                                                                  |
| Tree loading helpers                                                 | Load pools, datasets, and snapshots on demand                                                                                 |
| `get_busy_processes()` / `diagnose_dataset_busy()`                   | Find and explain why a dataset is busy                                                                                        |
| `collect_dataset_busy_reasons()` / `build_export_scan_cache()` / `BusyReason` | Structured, non-logging counterpart to `diagnose_dataset_busy`; returns categorized reasons (clone, hold, mounted, busy processes, receive token, active send/receive, iSCSI matched by `/dev/zvol/<dataset>` device path, VM verified against `qm config`, NFS/SMB). In export mode (`for_export=True`), skips destroy-only checks and reuses one pool-wide `ExportScanCache` |
| `create_scrolled_dialog()`                                           | Resizable dialog whose content area scrolls, with the default size capped to 90 % of the monitor workarea so large wizards never open off-screen |
| `get_mounted_snapshots()`                                            | Parse `mount -t zfs` output to detect explicitly mounted snapshots (the `.zfs/snapshot` directory alone is an automount stub) |
| `show_error_dialog()` / `show_warning_dialog()`                      | Modal error/warning message dialogs                                                                                           |
| `style_expander_label()`                                             | Color an Advanced expander label orange when any child value differs from its defaults                                        |
| `style_widget_value_nondefault()` / `style_var_widgets_nondefault()` | Color the non-default values themselves orange (via a `zfsu-nondefault` CSS class) in addition to the expander label          |
| `create_info_panel()`                                                | Build the shared log/info panel, including the strip of held input requests                                                   |
| `create_menu_bar()`                                                  | Build the application menu bar (includes the View-menu log font submenus)                                                     |
| `restore_log_font_scale()` / `get_log_font_controller()`             | Apply the saved relative font size to a log widget on creation; return the app's per-widget controller                        |
| `confirm_and_minimize_width()`                                       | Reset column widths and shrink window                                                                                         |
| `combo_text()` | A combo box's active text as a `str` (`''` when it is not one); every change handler reads the text through it |                                                                     |

**Called modules / imported helpers:**

| Module           | Purpose in this module              |
| ---------------- | ----------------------------------- |
| `logging_config` | `log_msg`, message levels, log sink |
| `zfs_repository` | Default repository, `DatasetRow`    |
| `backup_config`  | `log_msg` re-export (historical)    |

**Data structures consumed / produced:**

| Structure                   | Reference                               |
| --------------------------- | --------------------------------------- |
| `ZfsRepository` dataclasses | [ZfsRepository dataclasses][ds-zfsrepo] |

---

### `log_index.py`

Persistent index of session-log metadata so the Logs tab does not re-read
every log file on refresh.

**Key class:**

| Class      | Purpose                                                           |
| ---------- | ----------------------------------------------------------------- |
| `LogIndex` | Load/save/update `/var/log/zfsutilities/sessions/.log_index.json` |

**Key functions:**

| Function                                  | Purpose                                            |
| ----------------------------------------- | -------------------------------------------------- |
| `scan_file(path)`                         | Parse a log file and return a complete index entry |
| `update_entry_incrementally(entry, path)` | Update an entry with only newly appended bytes     |
| `_status_from_trailer()`                  | Map trailer return code to Done/Failed/Cancelled   |

**Called modules / imported helpers:**

| Module           | Purpose in this module           |
| ---------------- | -------------------------------- |
| `config_core`    | `SESSION_LOG_DIR`                |
| `logging_config` | Message-level parsing, `log_msg` |

**Data structures consumed / produced:**

| Structure         | Reference                   |
| ----------------- | --------------------------- |
| Session log index | [Session log index][ds-log] |

---

### `file_locking.py`

Advisory `flock` wrappers for the shared JSON and state files used by both
Python and bash code.

**Key functions / context managers:**

| Function                                               | Purpose                               |
| ------------------------------------------------------ | ------------------------------------- |
| `file_lock(path, lock_type, timeout=None)`             | Acquire `LOCK_SH`/`LOCK_EX` on `path` |
| `config_lock_read()` / `config_lock_write()`           | Lock the JSON config file             |
| `history_lock_read()` / `history_lock_write()`         | Lock the backup history file          |
| `log_index_lock_read()` / `log_index_lock_write()`     | Lock the session-log index            |
| `scrub_state_lock_read()` / `scrub_state_lock_write()` | Lock the scrub queue state            |

**Called modules / imported helpers:** none (stdlib only).

**Data structures consumed / produced:**

| Structure                                       | Reference                                                                                                  |
| ----------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| JSON config / history / log index / scrub state | [JSON config][ds-json], [Backup history][ds-history], [Session log index][ds-log], [Scrub state][ds-scrub] |

---

### `zfs_lock_manager.py`

Python client for the same advisory-lock scheme that `zfslockmanager` uses.
Python mutators use this module so they can interoperate with bash scripts
without conflicting on the same lock files.

Stale-lock cleanup verifies that the script recorded in each lock file still
appears in the holder's `/proc/<pid>/cmdline`. Locks recorded by a process
launched via `python -m <package>` are matched by package name, since
`argv[0]` in that case is the package's `__main__.py`, which never appears in
the process cmdline.

A lock's `caller` names the job it was taken for. `caller=None` takes the
`ZFSLOCK_CALLER` environment variable, and an empty value records the script
alone. See [Lock Caller](../developer-guide/lock-manager.md#lock-caller).

**Key functions / context managers:**

| Function                                                       | Purpose                                               |
| -------------------------------------------------------------- | ----------------------------------------------------- |
| `check(dataset, lock_type)`                                    | Return whether a lock can be acquired                 |
| `acquire(dataset, lock_type, description="", caller=None)`     | Acquire a lock and return a lock ID                   |
| `acquire_multiple(lock_type, datasets)`                        | Acquire several locks in deadlock-free order          |
| `release(lock_id)` / `release_all()`                           | Release one lock or all locks held by this process    |
| `lock(dataset, lock_type, description="", caller=None)`        | Context manager for a single lock                     |
| `locks(lock_type, datasets)`                                   | Context manager for multiple locks                    |
| `list_active_locks()`                                          | Return all currently active (non-stale) dataset locks |

**Called modules / imported helpers:** none (stdlib only).

**Data structures consumed / produced:**

| Structure  | Reference                                                      |
| ---------- | -------------------------------------------------------------- |
| Lock files | [Lock files](../developer-guide/data-structures.md#lock-files) |

---

### `logging_config.py`

Priority-based logging, session-log management, and GUI sink routing.

**Key functions:**

| Function                                      | Purpose                                                 |
| --------------------------------------------- | ------------------------------------------------------- |
| `log_msg(*args)`                              | Log with `file:line:` prefix, GUI sink, and session log (stored lines carry a `[hostname]` tag after the timestamp). The stderr echo is best effort: a closed pipe never costs the session-log line |
| `set_log_sink()` / `get_log_sink()`           | Route messages to the GUI info panel                    |
| `set_session_log()` / `restore_session_log()` | Manage `ZFSUTILITIES_LOG_FILE` env                      |
| `truncate_session_log()`                      | Enforce the 1 GB cap with tail retention                |
| `session_log_context()`                       | Context manager for session log env                     |
| `parse_msg_level()` / `viewer_should_show()`  | Message-level parsing and filtering                     |
| `format_log_line_short()` / `format_log_text_short()` | Short-prefix display: time only, host tag and location stripped |

**Called modules / imported helpers:** none.

**Data structures consumed / produced:**

| Structure         | Reference                   |
| ----------------- | --------------------------- |
| Session log files | [Session log index][ds-log] |

---

## Entry points

### `main.py`

Application entry point and single-instance guard.

**Key class:**

| Class             | Purpose                        |
| ----------------- | ------------------------------ |
| `ZFSUtilitiesApp` | GTK `Gtk.Application` subclass |

**Key functions:**

| Function                                     | Purpose                                           |
| -------------------------------------------- | ------------------------------------------------- |
| `_pid_file_status()`                         | Detect stale PID files                            |
| `_terminate_with_wait()`                     | Gracefully replace a stuck instance               |
| `_show_wait_dialog()` / `_pump_events_for()` | Transient wait dialog during instance replacement |
| `main()`                                     | Entry point                                       |

**Internal flow:**

1. Parse arguments.
2. Check the PID file; if another instance is running and healthy, raise it.
3. If the instance is stuck, show a wait dialog and terminate it.
4. Launch `ZFSUtilitiesWindow` from `zfsutilities_gui.py`.
5. Trigger the first asynchronous Dashboard refresh.

**Called modules / imported helpers:**

| Module           | Purpose in this module |
| ---------------- | ---------------------- |
| `logging_config` | `log_msg`              |

---

### `zfsutilities_gui.py`

Main application window. Builds the sidebar, stack of pages, action panel,
info panel, dry-run toggle, and startup checks.

**Key class:**

| Class                | Purpose         |
| -------------------- | --------------- |
| `ZFSUtilitiesWindow` | Main GTK window |

**Key functions:**

| Function                               | Purpose                                        |
| -------------------------------------- | ---------------------------------------------- |
| `_detect_parent_dir()`                 | Find the directory containing the bash scripts |
| `create_sidebar_and_stack()`           | Build the left sidebar and page stack          |
| `update_action_buttons()`              | Show the action buttons for the current page   |
| `log_message()` / `_update_progress()` | Feed the info panel                            |
| `_check_peer_version_async()`          | Two-node peer version comparison               |
| `on_backup_settings()` / `on_restore_settings()` | Settings-menu backup and restore of the pool-resident settings copies; the script's output is relayed to the info panel, and a restore reloads the config and refreshes the pages |

**Internal flow:**

1. Build an `AppContext` with config, directories, version, and repository.
2. Create each page and add it to the stack.
3. Connect the action panel to `action_dispatch.PAGE_SPECS` and
   `ACTION_HANDLERS`.
4. Start the per-tab refresh timers (dashboard, scrub, pools, disks, schedule).
5. On startup, compare versions with the peer node in a background thread.

**Called modules / imported helpers:**

| Module                                              | Purpose in this module          |
| --------------------------------------------------- | ------------------------------- |
| `app_context`                                       | `AppContext`                    |
| `action_dispatch`                                   | Page/action dispatch tables     |
| `backup_runner` / `runner_factory`                  | Run GUI-initiated operations    |
| `config_core` / `feature_config` / `logging_config` | Config and logging setup        |
| All page modules                                    | Build each tab                  |
| `docs_viewer`                                       | Standalone documentation window |
| `gui_helpers`                                       | Menu bar, info panel, UI state  |

**Data structures consumed / produced:**

| Structure    | Reference               |
| ------------ | ----------------------- |
| `AppContext` | [AppContext][ds-appctx] |
| JSON config  | [JSON config][ds-json]  |

---

### `docs_viewer.py`

Standalone documentation viewer. Serves the built MkDocs site from a local
HTTP server and renders it in a WebKit window.

**Key classes:**

| Class              | Purpose                                                    |
| ------------------ | ---------------------------------------------------------- |
| `_DocsServer`      | Tiny static-file server for the built docs                 |
| `DocsViewerWindow` | WebKit window with zoom, navigation, and state persistence |

**Key functions:**

| Function              | Purpose                                              |
| --------------------- | ---------------------------------------------------- |
| `resolve_docs_path()` | Locate `docs/site/index.html` or deployed equivalent |
| `main()`              | Launch the viewer                                    |

**Called modules / imported helpers:**

| Module                          | Purpose in this module           |
| ------------------------------- | -------------------------------- |
| `config_core` / `backup_config` | UI state, docs editor, `log_msg` |

---

### `legacy_retention.py`

One-time parser for legacy `zfsretainpol-<pool>` bash files.

**Key functions:**

| Function                                            | Purpose                              |
| --------------------------------------------------- | ------------------------------------ |
| `_parse_legacy_retention_file(path)`                | Parse a single legacy retention file |
| `scan_legacy_retention(parent_dir, retention_dict)` | Add missing pools from legacy files  |

**Called modules / imported helpers:** none.

**See also:**

- [`feature_config.import_legacy_retention()`](#feature_configpy) — the GUI hook
  that calls this scanner.
- Retention policy arrays in
  [Retention policy arrays][ds-retention].

[ds-json]: ../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson
[ds-log]: ../developer-guide/data-structures.md#session-log-index-varlogzfsutilitiessessionslog_indexjson
[ds-history]: ../developer-guide/data-structures.md#backup-history-varlibzfsutilitieshistoryjson
[ds-bashstep]: ../developer-guide/data-structures.md#bashstep-command_builderspy
[ds-appctx]: ../developer-guide/data-structures.md#appcontext-app_contextpy
[ds-zfsrepo]: ../developer-guide/data-structures.md#zfsrepository-dataclasses-zfs_repositorypy
[ds-scrub]: ../developer-guide/data-structures.md#scrub-state-scrub_managerpy
[ds-snapfile]: ../developer-guide/data-structures.md#snapshot-name-persistence
[ds-fss]: ../developer-guide/data-structures.md#fss-table-in-memory-rows-from-zfscheckagainst-json
[ds-node]: ../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf
[ds-profiles]: ../user-guide/profiles.md
[ds-backup]: ../developer-guide/data-structures.md#backup-object
[ds-config-migrations]: ../developer-guide/data-structures.md#config-migrations
[ds-retention]: ../developer-guide/data-structures.md#retention-policy-arrays-bktname-bktretain-minage
[ds-workload]: ../developer-guide/data-structures.md#workload_profiles-object
[ds-poolprofiles]: ../developer-guide/data-structures.md#pool_profiles-object
[ds-memory]: ../developer-guide/data-structures.md#memory-samples-memory_statspy
[ds-alignment]: ../developer-guide/data-structures.md#alignment-samples-alignment_statspy

---

### `installer_retention.py`

Initializes the shared JSON config retention section for the installers. On a
new install it ensures only the `default` retention policy exists, clearing any
pool-specific policies. On an existing install it leaves user-created per-pool
policies untouched and only adds a missing `default` policy.

**Key functions:**

| Function                                                     | Purpose                                                               |
| ------------------------------------------------------------ | --------------------------------------------------------------------- |
| `ensure_default_retention_profile(config_path, new_install)` | Load or create the JSON config and enforce the default retention rule |
| `main()`                                                     | CLI entry point used by `install-two-node` over SSH                   |

**Called modules / imported helpers:**

| Module           | Purpose in this module                      |
| ---------------- | ------------------------------------------- |
| `config_core`    | `load_config`, `save_config`, `CONFIG_PATH` |
| `feature_config` | `get_all_retention`                         |
| `logging_config` | `log_msg`                                   |

**Data structures consumed / produced:**

| Structure               | Reference                                                                                                         |
| ----------------------- | ----------------------------------------------------------------------------------------------------------------- |
| JSON config `retention` | [Retention policy arrays](../developer-guide/data-structures.md#retention-policy-arrays-bktname-bktretain-minage) |
