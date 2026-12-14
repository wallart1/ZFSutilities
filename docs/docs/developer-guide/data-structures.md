# Data Structures

This page documents the non-trivial shared data structures — arrays,
associative arrays, and the on-disk JSON config — that carry state between
scripts. Scalars (plain global variables) are on the
[Global Variables](global-variables.md) page.

## `$fsarray` / `$fsarraylen`

Output of [`zfsbuildfsarray`](../commands-and-modules/modules.md#zfsbuildfsarray).
A plain indexed bash array of fully-qualified dataset names (or snapshots, or
pools — depends on `$buildfsarraytype`) that survived the include/exclude/
startwith/endwith filters.

| Part          | Type    | Purpose                                                  |
| ------------- | ------- | -------------------------------------------------------- |
| `$fsarray[i]` | string  | Dataset name at index `i`                                |
| `$fsarraylen` | integer | Final length of the array (set at end of `buildfsarray`) |

Consumers iterate with `for ((i=0; i<fsarraylen; i++))`. The array persists
after `buildfsarray` returns because scripts are sourced, not forked.

## `$zfspoolarray`

Output of `poolarray` (from [`zfsconfig`](../commands-and-modules/modules.md#zfsconfig)).
Plain indexed array of pool names as configured in the JSON config's `pools`
key. This is a registry — it does not reflect import state; use `zpool list`
output for that.

## Snapshot name persistence

[`zfssnapbuild`](../commands-and-modules/modules.md#zfssnapbuild) writes the generated
snapshot name to a per-caller file under `/run/zfsutilities/` so that the same
name can be reused if the calling script is rerun. This keeps incremental
replication chains stable across multiple invocations.

| File pattern | Writer | Consumers | Purpose |
| ------------ | ------ | --------- | ------- |
| `/run/zfsutilities/nextsnap_<caller>` | `zfssnapbuild` | `zfs-send-receive`, `zfssendoffsite`, `zfssend`, `zfsdailybackup` | Reuse the same snapshot name on rerun |

`removesnapfile` (called by orchestrators such as `zfsdailybackup`) deletes the
snapfile at the end of a successful run. In dry-run mode the snapfile is left in
place.

## Snapshot-name reservation

To keep two concurrent jobs from generating a snapshot name at the exact
same instant, both name builders take a brief global lock:
`/run/lock/zfsutilities/.snapname.lock`. The builders are `zfssnapbuild`
and `feature_config.generate_snapshot_name()`. While holding the lock, each
also records the name in a one-minute reservation file:
`/run/lock/zfsutilities/.snapname.reserved`.

The reservation stores the most recently issued name for each label/bucket
with a timestamp. Stale entries expire after 60 seconds. The lock is
released immediately after the reservation is written.

## `fss` table (in-memory rows from [zfscheckagainst](../commands-and-modules/modules.md#zfscheckagainst) JSON)

The fss table maps a snapshot to the counterpart dataset that must still
share a common snapshot with it before deletion is safe.
[`zfscheckagainst`](../commands-and-modules/modules.md#zfscheckagainst)
loads the rows from
[`zfsconfig_get_checkagainst`](../commands-and-modules/modules.md#zfsconfig)
when it runs. At runtime each row has three functional
whitespace-separated fields. An optional fourth `comment` field is stored
in the JSON config and ignored by the bash consumer:

| Field | Variable name in script | Purpose                                                          |
| ----- | ----------------------- | ---------------------------------------------------------------- |
| 1     | source root (`$fs`)     | Matches the source dataset tree. May contain `<offsite>`; expanded per offsite-candidate pool at run-time |
| 2     | destination root        | Destination dataset tree. The counterpart is built by replacing the source-root prefix of the snapshot's dataset with this value. May contain `<offsite>`; expanded at run-time |
| 3     | label                   | Snapshot label this row applies to (`dailybackup`, `offsite`, …) |
| 4     | comment                 | Optional UI-only note (JSON-only, not emitted by `zfsconfig_get_checkagainst`) |

See [`zfscheckagainst` → The fss table](../commands-and-modules/modules.md#the-fss-table)
for the matching algorithm and a worked example.

### On-disk nested schema

In `/var/lib/zfsutilities/config.json` the `checkagainst` key is a nested
object rather than a flat list:

```json
"checkagainst": {
  "backup_derived_active": true,
  "offsite_derived_active": true,
  "backup_derived": [...],
  "offsite_derived": [...],
  "user_entries": [...]
}
```

Each row object contains `source_root`, `dest_root`, `label`, and optional
`comment`; derived manifest-store rows carry `expect_absent: true` (the
counterpart dataset is never expected to exist, so its absence logs at
`VERB` instead of `INFO`).

The three sub-lists are merged by `zfsconfig_get_checkagainst` /
`feature_config.merge_checkagainst_entries()` into the flat runtime table
used by `zfscheckagainst`:

1. Start with active `backup_derived` rows if `backup_derived_active` is
   `true`.
2. Overlay active `offsite_derived` rows if `offsite_derived_active` is
   `true`, keyed by `(source_root, label)`.
3. Overlay `user_entries`, keyed by `(source_root, label)`.
4. A merged row whose exact `(source_root, dest_root, label)` triple
   matches a derived `expect_absent` store row keeps the flag — a manual
   entry that duplicates a store row names the same never-existing
   counterpart.

Precedence is therefore `user_entries` > `offsite_derived` >
`backup_derived` for the same `(source_root, label)` pair. Inactive derived
sections are omitted entirely from the runtime rows.

The GUI's Checkagainst tab refreshes the derived lists manually via
**Get Entries**, and a successful run seeds them automatically. The bottom
section remains your editable `user_entries` table.

Derived rows are also refreshed automatically when the Backup or Offsite
configuration is saved, so they stay in sync with the current send/receive
steps.

A Backup send/receive step derives a third row, beyond the forward and
reverse rows, when its destination root does not cover the step's
property-manifest store — typically when the destination names a pool. The
store row lets a scheduled or GUI prune delete the store's snapshots instead
of stopping for a confirmation.
[Deriving entries from Backup/Offsite steps](../commands-and-modules/modules.md#deriving-entries-from-backupoffsite-steps)
describes the rows. Offsite steps derive only the forward and reverse rows.

!!! note "Destination root with `<offsite>`"
    A destination of just `<offsite>` is treated as an offsite pool root.
    The source path is appended to it (e.g. `source=fivebays`,
    `dest=<offsite>` becomes `<offsite>/fivebays`).  Only when the
    destination already ends with a real common suffix is the destination
    used as-is.

### Legacy format (`zfscheckagainst.conf`)

Before the JSON config, the fss table was stored in a plain text file at the
project root:

```
# zfscheckagainst.conf
# Format: <source_root> <dest_root> <label> [<comment>]
threeamigos            fivebays/threeamigos dailybackup
fivebays/threeamigos   threeamigos          dailybackup
```

This file is **deprecated**. The GUI imports it into the JSON config
automatically on first run. After import, the standalone file can be removed.

## Retention policy arrays (`$bktname` / `$bktretain` / `$minage`)

Produced by `zfsconfig_get_retention <pool>` as a sourceable bash fragment.
After `eval "$(zfsconfig_get_retention <pool>)"`, three parallel indexed
arrays hold the policy:

| Array           | Purpose                                                                      |
| --------------- | ---------------------------------------------------------------------------- |
| `$bktname[i]`   | Bucket letter (`d`, `w`, `m`, `s`)                                           |
| `$bktretain[i]` | Number of snapshots to keep in that bucket                                   |
| `$minage[i]`    | Minimum age (days) before a snapshot in that bucket is eligible for deletion |

`bktlen=${#bktname[@]}` gives the count. [zfsretain](../commands-and-modules/modules.md#zfsretain) iterates these arrays
in Phase 2 to decide which snapshots exceed their bucket's cap. Order
follows the JSON config entry order (typically `d, w, m, s`).

## `snaparray` / `bktsnaparray` (zfsretain)

Two arrays built inside [`zfsretain`](../commands-and-modules/modules.md#zfsretain):

| Array             | Contents                                                                                   | Used by                                                  |
| ----------------- | ------------------------------------------------------------------------------------------ | -------------------------------------------------------- |
| `$snaparray[]`    | `zfs list -Ht snapshot -o name,creation -s creation` output (name + creation date per row) | Phase 0 offsite same-month prune, Phase 1 same-day dedup |
| `$bktsnaparray[]` | `zfs list -Ht snapshot -o name -s creation` (names only)                                   | Phase 2 bucket assignment                                |

Phase 2 also builds per-bucket arrays via indirect references:

```
snapbucket_d[0..n]     snapbucketlen_d
snapbucket_w[0..n]     snapbucketlen_w
snapbucket_m[0..n]     snapbucketlen_m
snapbucket_s[0..n]     snapbucketlen_s
```

These are populated with `declare` using computed variable names
(`snapbucket_${bktname[$i]}[$l]`) because bash has no true nested arrays.

## `iscsi_teardown` (associative array)

Used by [`zfsdelfs`](../commands-and-modules/commands.md#zfsdelfs) to bridge
teardown → rebuild across a zfs destroy/receive cycle. In single-node mode
this stays empty.

```
iscsi_teardown[<dataset>]="<target>:<lun_num>:<backstore_name>:<encrypted_flag>"
```

| Key                                                      | Value                                                                                                     |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| Dataset name (e.g., `threeamigos/proxmox/vm-101-disk-0`) | Colon-separated quadruple: iSCSI target IQN, LUN number, backstore name, `Y` if the backstore was encrypted |

`iscsi_teardown_zvol` populates the array before `zfs destroy`. After the
replacement `zfs receive` completes, `iscsi_rebuild_torn_down` (called from
[`zfs-send-receive`](../commands-and-modules/modules.md#zfs-send-receive))
consumes the array and re-adds each LUN at its original LUN number. By-path
device symlinks on the compute node therefore remain stable.

## `POOL_TARGET` (associative array)

Set in `/etc/zfsutilities/node.conf` on two-node systems. Maps ZFS pool
names to iSCSI target short names.

```bash
declare -A POOL_TARGET=(
    [threeamigos]="threeamigos"
    [NVME1]="nvme1"
)
```

| Key           | Value                                                                  |
| ------------- | ---------------------------------------------------------------------- |
| ZFS pool name | Short name used as the IQN target suffix (`<IQN_PREFIX>:<short-name>`) |

Read by `node-lib.sh` via `pool_to_target`, `pool_list`, and `is_known_pool`.
Only pools listed here are managed by two-node iSCSI scripts. In single-node
mode, this array is empty and the helpers are no-ops.

## Node configuration file (`/etc/zfsutilities/node.conf`)

Sourceable bash. Read by `node-lib.sh` and by repo-root scripts, falling back to
`/etc/zfsutilities/two-node.conf` and then the legacy `/etc/zfsutilities-node.conf`.
See [Node Configuration](two-node-config.md) for the full field list.

| Variable       | Mode        | Purpose                                  |
| -------------- | ----------- | ---------------------------------------- |
| `NODE_MODE`    | both        | `single-node` or `two-node`              |
| `THIS_HOST`    | single-node | Short hostname of this node              |
| `STORAGE_HOST` | two-node    | Storage node short hostname              |
| `COMPUTE_HOST` | two-node    | Compute node short hostname              |
| `STORAGE_IP`   | two-node    | Storage network IP of the storage node   |
| `IQN_PREFIX`   | two-node    | IQN prefix for iSCSI targets             |
| `POOL_TARGET`  | two-node    | Pool → target short-name map (see above) |

## JSON config (`/var/lib/zfsutilities/config.json`)

Shared by the GTK Python layer (`config_core.py` / `feature_config.py`) and
the bash scripts ([`zfsconfig`](../commands-and-modules/modules.md#zfsconfig)).
Top-level keys:

| Key                                                                   | Type                                 | Contents                                                                                                             |
| --------------------------------------------------------------------- | ------------------------------------ | -------------------------------------------------------------------------------------------------------------------- |
| `pools`                                                               | array of strings or objects          | Registered pool names. String entries are supported for backward compatibility; v14 migrates them to `{"name", "offsite_candidate"}` objects |
| [zfscheckagainst](../commands-and-modules/modules.md#zfscheckagainst) | object                               | Nested fss table: `backup_derived_active`, `offsite_derived_active`, `backup_derived`, `offsite_derived`, `user_entries`. Each row contains `source_root`, `dest_root`, `label`, optional `comment`; derived manifest-store rows add `expect_absent` |
| `retention`                                                           | object keyed by pool name | Per-pool retention policy. Each value is an array of `{name, retain, minage}` entries. Key `default` is the fallback; the special key `<offsite>` applies to pools marked `offsite_candidate` (see [retention.md](../user-guide/retention.md)) |
| `workload_profiles`                                                   | object keyed by profile name | Pre-defined and user-defined workload profiles used by the Datasets tab Apply Profile action. Each value follows the profile schema below |
| `prune_label`                                                         | string                    | Default snapshot label used by the Retention tab prune runner (default `dailybackup`)                                |
| `prune_pools_order`                                                   | array of strings          | Persisted order of pools in the Retention tab Prune list                                                             |
| `retention_mass_delete`                                               | object                    | Settings for the Retention tab Advanced Prune Options card (`includes`, `excludes`, `startwith`, `endwith`, `snapshot_has`, `releaseholds`, `allow_offline_counterpart`, `ignore_retention_policies`) |
| `backup`                                                              | object                    | GUI Backup tab settings (see below)                                                                                  |
| `offsite`                                                             | object                    | GUI Offsite tab settings                                                                                             |
| `restore`                                                             | object                    | GUI Restore tab settings                                                                                             |
| `memory`                                                              | object                    | GUI Performance tab settings (see below)                                                                             |
| `msg_level`                                                           | string                    | Deprecated. Kept for backward compatibility.                                           |
| `history_retention_days`                                              | integer                   | How many days of backup log history entries to keep (default `90`)                                                   |
| `ui_state`                                                            | object                    | Saved GUI window geometry, pop-out state, TreeView column widths, and paned divider positions (see below)            |
| `archive_rate_limit`                                                  | string                    | Default transfer rate limit for archive-vm/unarchive-vm (rate value, e.g. `100M`; empty or absent = unlimited; every prompt answer is saved here and answering `none` removes the key; seeded by migration v28) |
| `transfer_rate_limit` (variables)                                     | string                    | GUI profile/backup-offsite-restore rate-limit variable (renamed from `pv_rate_limit` by migration v29; enforced by `lib/pace_stream.py` — directly on send/receive transfers, and through `lib/rsync-paced-rsh` inside rsync's connection on the backup's rsync pull steps and ZFS keys copy) |
| `enclosures`                                                          | object                    | Per-enclosure settings keyed by discovery id (see below; seeded empty by migration v30)                                                                                |
| `notifications`                                                       | object                    | Desktop/email run-completion notification settings (see below; absent until first configured — both channels default off)              |
| `paths`                                                               | object                    | Installation-specific file paths (see below); seeded from the centralized path layer on first access                  |
| `settings_backup`                                                     | object                    | Pool-resident settings backups: retention and the nightly run (see below; seeded by migration v33)                     |
| `config_version`                                                      | integer                   | Config schema version (see migrations below)                                                                         |

All sections default to empty on first run — the user populates them through
the GUI. Override the path in the environment with `$ZFSCONFIG_PATH`.

### `pools` key (the pool registry)

The `pools` key is the registry, and it sets the GUI's pool scope.
Everywhere except the Pool Registry table on the Pools page, the GUI
lists and acts on **managed pools** only — pools that are both
registered (in this key) and online (imported, any health). Unregistered
pools appear nowhere else and are never touched. The scope helpers live
in `feature_config.py`: `get_managed_pool_names(config, online_names)`
intersects the registry with imported pool names, and
`non_managed_pool_names(names, config, online_names)` powers the save and
run gates. Placeholder tokens (`<offsite>`, retention `default`) are not
pools and pass the gates.

### `notifications` object

Written by the Settings → **Notifications…** dialog and read by
`python/notifications.py` when a run finishes (scheduled profile, Run Now,
or interactive GUI run). No migration seeds the section: the key is absent
until the dialog is first saved, and absence means both channels off with
every run-type toggle enabled. The SMTP password is deliberately NOT stored here
— it lives in the root-only file `/etc/zfsutilities/smtp-credentials.json`
(mode `0600`).

| Key                        | Type                 | Contents                                                                                     |
| -------------------------- | -------------------- | -------------------------------------------------------------------------------------------- |
| `desktop.mode`             | string               | `off`, `failures`, or `all`                                                                   |
| `desktop.types`            | object of booleans   | Per-run-type toggles (`backup`, `offsite`, `restore`, `retention`, `scrub`, `dataset`); missing keys read as enabled |
| `email.mode`               | string               | `off`, `failures`, or `all`                                                                   |
| `email.types`              | object of booleans   | Per-run-type toggles, as above                                                                |
| `email.smtp_host`          | string               | SMTP server hostname                                                                          |
| `email.smtp_port`          | integer              | SMTP port (default `587`)                                                                     |
| `email.smtp_security`      | string               | `starttls`, `ssl`, or `none`                                                                  |
| `email.smtp_username`      | string               | SMTP login user; blank skips authentication                                                    |
| `email.smtp_from`          | string               | Envelope sender; blank defaults to the username, then `zfsutilities@<hostname>`               |
| `email.smtp_to`            | array of strings     | Recipient addresses (dialog accepts comma-separated input)                                    |

A channel notifies only when its mode matches the result **and** the run
type's toggle is on. `failures` covers result `failed`; `all` also covers
`success` and `cancelled`. No-op skips (duplicate invocation, weekday
ordinal) never notify.

### `ui_state` object

Persisted by `UIStateManager` in `python/gui_helpers.py`.

| Key                  | Type    | Contents                                                                                            |
| -------------------- | ------- | --------------------------------------------------------------------------------------------------- |
| `main_window`        | object  | `width`, `height`, `x`, `y`, `maximized`, `vpaned_position`                                         |
| `log_window`         | object  | `popped_out`, `width`, `height`, `x`, `y` for the bottom-panel info pop-out                         |
| `logs_log_window`    | object  | `popped_out`, `width`, `height`, `x`, `y` for the Logs tab viewer pop-out                           |
| `docs_viewer`        | object  | `width`, `height`, `x`, `y`, `maximized`, `zoom`, `theme`                                           |
| `treeview_columns`   | object  | Map of TreeView state key to `{column_title: width}` dicts                                          |
| `paned_positions`    | object  | Map of paned state key to divider position (integer pixels)                                         |
| `font_sizes`         | object  | Map of log-widget state key (`info_log`, `logs_viewer`) to the saved relative font step count       |

### `paths` object

Installation-specific file paths live here rather than hard-coded in the
modules that use them. The v27 migration seeds the section, and v32 adds
the `rewrite_data_log` and `rsync_pull_log` keys.

At runtime, missing keys are seeded on first access from the centralized
path layer (`paths.py`) and persisted by the GUI. The path layer honours
`ZFSUTILITIES_*` environment overrides, and user-set values always win.
Headless readers derive without writing.

| Key                  | Type   | Contents                                                                                          |
| -------------------- | ------ | ------------------------------------------------------------------------------------------------- |
| `cron_log`           | string | Persistent cron output log (default `/var/log/zfsutilities/cron.log`); embedded in the generated cron lines |
| `scrub_manager_log`  | string | Scrub-manager event log (default `/var/log/zfsutilities/scrub-manager.log`)                       |
| `rsync_pull_log`     | string | Pull-step rsync output log on the source host (default `/var/log/zfsutilities/rsync-pull.log`); truncated once per day by the offsite pull step |
| `rewrite_data_log`   | string | Rewrite Data file-list log (default `/var/log/zfsutilities/rewrite-data.log`); one header-plus-list block per dataset rewrite, rotated weekly by logrotate |
| `logrotate_file`     | string | Logrotate drop-in managed for the cron, scrub-manager, and rewrite-data logs above (rsync-pull self-truncates daily) (default `/etc/logrotate.d/zfsutilities`) |

### Python access

The Python config API is split across two modules:

- `config_core.load_config()` / `save_config()` — read/write the whole JSON file
- `config_core.get_ui_state()` / `save_ui_state()` — main/docs/log window geometry
- `config_core.get_paths_config()` — installation-specific file paths (`paths` object above)
- `config_core.get_dashboard_config()` / `save_dashboard_config()` — dashboard thresholds
- `config_core.get_log_retention_days()` / `save_log_retention_days()` — session log pruning
- `config_core.get_history_retention_days()` / `save_history_retention_days()` — history pruning
- `feature_config.get_backup_config()` / `save_backup_config()` — Backup tab state
- `feature_config.get_offsite_config()` / `save_offsite_config()` — Offsite tab state
- `feature_config.get_restore_config()` / `save_restore_config()` — Restore tab state
- `feature_config.get_retention()` / `save_retention()` — per-pool retention policies
- `feature_config.get_prune_label()` / `save_prune_label()` — retention prune label
- `feature_config.get_prune_pools_order()` / `save_prune_pools_order()` — retention Prune list order
- `feature_config.get_retention_mass_delete_config()` / `save_retention_mass_delete_config()` — Advanced Prune Options card settings
- `feature_config.get_pools()` / `save_pools()` — registered pool list
- `feature_config.get_checkagainst()` / `save_checkagainst()` — fss table
- `feature_config.generate_snapshot_name()` / `generate_offsite_snapshot_name()` — snapshot naming
- `feature_config.get_workload_profiles()` / `save_workload_profiles()` / `delete_workload_profile()` / `reset_workload_profiles()` — workload profile config
- `feature_config.get_enclosures_config()` / `save_enclosures_config()` — per-enclosure names and rate caps
- `feature_config.get_notifications_config()` / `save_notifications_config()` — notification channels, modes, run-type toggles, and SMTP settings

`backup_config.py` still re-exports all of these for backward compatibility.

### `workload_profiles` object

Persisted by the Datasets tab Apply Profile workflow and seeded by migration v25.
Each profile has this schema:

| Key           | Type                      | Purpose                                                                           |
| ------------- | ------------------------- | --------------------------------------------------------------------------------- |
| `description` | string                    | Short human-readable description of the workload                                  |
| `applies_to`  | array of strings          | One or both of `filesystem` and `volume`                                          |
| `properties`  | object                    | ZFS property values to apply, keyed by property name                              |
| `notes`       | string                    | Context or warning text shown when the profile is selected                        |

Properties are divided into two groups:

- **Live properties** can be changed with `zfs set`: `recordsize`, `compression`, `atime`, `logbias`, `sync`, `primarycache`, `special_small_blocks`.
- **Creation-only properties** are display-only and cannot be changed after dataset creation: `volblocksize`, `ashift`.

The pure-logic helpers in `python/workload_profiles.py` decide which
properties apply to a given dataset type and build the preview plan:
`properties_for_profile`, `match_profile`, `build_apply_plan`,
`build_zfs_set_commands`, `profile_has_warning`, `warning_text`. The Disks
tab **Advanced: Manage Profiles…** dialog edits this object directly.
Changes are persisted immediately through
`feature_config.save_workload_profiles()`.

### `pool_profiles` object

Persisted by the Disks tab pool wizards (Create Pool, Migrate Pool) and seeded
by migration v26. The pool-scope counterpart of `workload_profiles`: it bundles
the settings that shape a pool at creation. Each profile has this schema:

| Key                      | Type   | Purpose                                                                                        |
| ------------------------ | ------ | ---------------------------------------------------------------------------------------------- |
| `description`            | string | Short human-readable description of the pool workload                                          |
| `blocksize`              | string | `recommended` (resolve through the ashift engine at create time), `auto`, or a label (`512 bytes`, `4096 bytes`, `8192 bytes`) |
| `pool_properties`        | object | Curated pool properties written as `-o` at `zpool create`, keyed by property name              |
| `filesystem_properties`  | object | Root filesystem properties written as `-O`, keyed by property name (workload-profile vocabulary) |
| `notes`                  | string | Context or warning text shown when the profile is selected                                     |

The curated pool properties are `autotrim`, `autoexpand`, `autoreplace`,
`failmode`, `multihost`, `listsnapshots`, `delegation` — written explicitly so
pools never depend on `zpool create` defaults that drift between releases.
Blocksize (`ashift`) is creation-only: it can only be chosen at create
(Create Pool) or when the pool is rebuilt (Migrate Pool). That is why it
lives here rather than in a workload profile.

The pure-logic helpers in `python/pool_profiles.py` resolve the blocksize,
build the ordered `-o`/`-O` option pairs, validate profiles, and derive the
"Match origin pool" pseudo-profile. The pseudo-profile is never saved — it
is built from the origin pool's ashift, curated pool properties, and root
live properties each time Migrate Pool opens. The Disks tab **Advanced:
Manage Pool Profiles…** dialog edits this object directly. Changes are
persisted immediately through `feature_config.save_pool_profiles()`.

### `enclosures` object

Per-enclosure settings for I/O rate governance, seeded empty by migration
v30 and read/written through `feature_config.get_enclosures_config()` /
`save_enclosures_config()`. Keys are enclosure ids produced by
`python/enclosure_inventory.py`: a 10-hex-character SHA-256 prefix of the
sorted member-disk WWNs, stable across replug and port moves. Each value:

| Key        | Type   | Purpose                                                                    |
| ---------- | ------ | -------------------------------------------------------------------------- |
| `name`     | string | User-set display name (empty = the id is shown)                             |
| `max_rate` | string | Max transfer rate cap for the enclosure (rate value, e.g. `100M`; empty = unlimited) |

Discovery is independent of this section. An enclosure with no entry is
simply uncapped, and a config entry whose enclosure is unplugged is inert.

The rate resolver below reads this section, and every transfer pipeline
consults it at transfer time:

- `lib/transfer-lib.sh` resolves per `transfer_do` from the send/receive
  targets.
- `lib/archive-engine.sh` resolves once per archived/restored zvol.
- The `zfsrestoresendstream` / `zfsreadthru` pacer stages resolve per run.

With the section empty, every transfer runs uncapped.

### Enclosure rate resolution

`lib/enclosure_rate.py` is the single point of per-enclosure rate
governance. One transfer's effective rate is the minimum of the per-activity
rate limit and every configured cap of every enclosure touched by the source
or destination pool. Lower wins because an enclosure may hold disks of
several pools, and a pool may span several enclosures.

Two entry points share one implementation, so the GUI and CLI pipelines can
never disagree:

- **Bash:** the CLI `enclosure_rate.py [--min-with <rate>] <pool-or-dataset>...`
  prints the effective rate (the winning value's original string; empty
  output = unlimited). Each argument is a pool or dataset — the pool is the
  first path component and a snapshot suffix is ignored. Exit codes: `0`
  success (including empty output), `2` usage error (no targets, unknown
  option, non-grammar `--min-with`), `1` resolver failure.
- **Python:** `ZfsRepository.effective_transfer_rate(pools, activity_rate)`
  is the routed-through-the-repository seam for GUI callers, returning the
  same effective-rate string (`""` = unlimited).

Rate grammar and comparison: values use the pacer grammar from
`lib/pace_stream.py` — digits plus an optional `k`/`m`/`g`/`t`/`p`/`e`
multiplier with optional `i`/`b`, 1024-based. Bare digits are bytes per
second. A rate of zero is refused everywhere, because the pacer divides by
the rate.

Comparison is numeric through `pace_stream.parse_rate`, so the grammar
cannot drift from the pacer. `zfs_repository.valid_rate_limit` stays the
GUI-side validator of values before they reach the config. A zero cap saved
by an older version is non-grammar and fails open like any other
non-grammar cap.

Fail-open policy: a resolver failure never blocks a transfer. On a nonzero
exit, the bash caller runs at its own activity limit and logs loudly; the
Python seam logs a `WARN` and returns the activity rate unchanged. A
non-grammar cap in the config fails open the same way. One failure stays
hard: a configured rate with the pacer itself missing is a loud FATAL.

### `backup` object

Persisted by the GUI Backup tab and read by [zfsdailybackup](../commands-and-modules/commands.md#zfsdailybackup) (via overrides).

| Key                         | Type                              | Purpose                                                                                                                                                                                                                                |
| --------------------------- | --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `variables`                 | object                            | Bash variable overrides: `label`, `autoresume`, `autoproceed`, `doincrementals`, `dointermediates`, `allow_destructive`, `receive_F_option`, `releaseholds`, `verify_after_transfer`, `transfer_rate_limit`, `includes`, `excludes`, `startwith`, `endwith` |
| `pull_steps`                | array of `{active, source, dest}` | Rsync pull operations                                                                                                                                                                                                                  |
| `send_receive_steps`        | array of `{active, source, dest}` | ZFS send/receive operations                                                                                                                                                                                                            |
| `post_steps`                | object                            | `remove_snapfile` (bool), `run_retention` (bool)                                                                                                                                                                                       |
| `pre_backup_script_enabled` | bool                              | Whether to run the pre-backup command                                                                                                                                                                                                  |
| `pre_backup_script`         | string                            | Bash command to run before all backup steps                                                                                                                                                                                            |
| `post_backup_script_enabled`| bool                              | Whether to run the post-backup command                                                                                                                                                                                                 |
| `post_backup_script`        | string                            | Bash command to run after all backup steps (even on fatal error)                                                                                                                                                                       |

### `memory` object

Persisted by the GUI Performance tab.

| Key              | Type    | Purpose                                                       |
| ---------------- | ------- | ------------------------------------------------------------- |
| `refresh_seconds`| integer | Performance-tab sampling interval (the timer runs for the GUI's whole lifetime; default `5`) |

### `settings_backup` object

Seeded by the v33 migration and read by
[`backup-settings`](../commands-and-modules/commands.md#backup-settings) and
by the scheduler (`cron_manager.py`). The GUI has no page for this section;
the keys live in the main config file.

| Key              | Type    | Contents                                                                                   |
| ---------------- | ------- | ------------------------------------------------------------------------------------------ |
| `retention_days` | integer | Days a pool-resident settings backup is kept before a run prunes it (default `35`; any value below `1`, and any non-integer, fall back to the default) |
| `daily`          | bool    | Whether the scheduler's cron drop-in carries the nightly `backup-settings` line (default `true`) |
| `daily_hour`     | integer | Hour of the nightly run, 0–23 (default `0`)                                                |
| `daily_minute`   | integer | Minute of the nightly run, 0–59 (default `17`)                                             |

A retention of 35 days covers a monthly offsite rotation plus one week. The
nightly time defaults to 00:17, off the top of the hour, so it never
collides with profile schedules. An hour or minute outside its range, or a
value that is not a number, logs a WARN and runs the line at 00:17.

### Config migrations

The `config_version` key tracks the schema of the JSON config independently of
the software release version. When the config structure changes, bump
`CONFIG_VERSION` in `config_migrations.py` and add a migration function.

**Migration chain** (`config_migrations.py`):

```python
CONFIG_VERSION = 36

MIGRATIONS = [
    _migrate_1_to_2,
    _migrate_2_to_3,
    _migrate_3_to_4,
    _migrate_4_to_5,
    _migrate_5_to_6,
    _migrate_6_to_7,
    _migrate_7_to_8,
    _migrate_8_to_9,
    _migrate_9_to_10,
    _migrate_10_to_11,
    _migrate_11_to_12,
    _migrate_12_to_13,
    _migrate_13_to_14,
    _migrate_14_to_15,
    _migrate_15_to_16,
    _migrate_16_to_17,
    _migrate_17_to_18,
    _migrate_18_to_19,
    _migrate_19_to_20,
    _migrate_20_to_21,
    _migrate_21_to_22,
    _migrate_22_to_23,
    _migrate_23_to_24,
    _migrate_24_to_25,
    _migrate_25_to_26,
    _migrate_26_to_27,
    _migrate_27_to_28,
    _migrate_28_to_29,
    _migrate_29_to_30,
    _migrate_30_to_31,
    _migrate_31_to_32,
    _migrate_32_to_33,
    _migrate_33_to_34,
    _migrate_34_to_35,
    _migrate_35_to_36,
]
```

Each migration function upgrades the config by one version:

```python
def _migrate_14_to_15(config):
    for entry in config.get("checkagainst", []):
        if "comment" not in entry:
            entry["comment"] = ""
    config["config_version"] = 15
    return config
```

**How it works at runtime:**

1. `load_config()` reads the file
2. If `config_version` is missing, backfill to current `CONFIG_VERSION`
3. If `config_version < CONFIG_VERSION`, run `run_migrations(config, save_config)` —
   each function in `MIGRATIONS` is called in turn, saving after every step
4. If `config_version > CONFIG_VERSION`, a warning is printed (config is
   newer than the software) but execution continues

Adding a new migration:

1. Write the migration function
2. Append it to `MIGRATIONS`
3. Bump `CONFIG_VERSION`
4. Test the function against a malformed config

!!! note "A migration must never raise"
    `load_config()` calls `run_migrations()` with no exception handling. The
    GUI, the profile runner, and logging all load the config through it, so a
    migration that raises keeps every one of them from starting. Treat a
    section of the wrong type as empty: a `null` where a list belongs, or a
    row that is not an object.

## Settings backups

Dated copies of the settings files, written by
[`backup-settings`](../commands-and-modules/commands.md#backup-settings)
onto every online pool so an OS-disk loss cannot lose them. The layout
lives inside the same `<pool>/zfsutilities` dataset family as the iSCSI
state map:

```text
<pool>/zfsutilities/
├── iscsi-state.json                 ← written by export-iscsi-state
├── node.conf                        ← written by export-iscsi-state
└── settings-backups/
    └── <YYYYmmddTHHMMSS>/           ← one directory per backup
        ├── manifest.json            ← host, node mode, retention, file list
        ├── config.json              ← from /var/lib/zfsutilities
        ├── profiles/                ← from /var/lib/zfsutilities/profiles
        │   └── *.json
        ├── node.conf                ┐
        ├── deploy.conf              │
        ├── iscsi-encrypted-luns.conf│← from /etc/zfsutilities, each
        └── smtp-credentials.json    ┘   present only when the source is
```

Rules that hold across the layout:

- The timestamp directory name is local time, the format the writer and
  the prune both parse. Directories with any other name are left
  untouched.
- Every pool-resident access — the backup, `--list`, and `--restore` —
  opens `<pool>/zfsutilities` under its dataset lock. A dataset that is not
  mounted is mounted for the run only and unmounted afterwards; a
  mountpoint directory the mount had to create is removed again, one that
  was already there stays. The mountpoint path must lead to the dataset
  itself. Readers never create the dataset.
- `manifest.json` records `version`, `generated`, `host`, `node_mode`,
  `retention_days`, and a `files` array of `{name, mode, bytes}`. Each file
  is copied for its content and given its original mode. Timestamps travel
  when the pool accepts them; ownership, POSIX ACLs, and extended attributes
  are not carried (a pool dataset with ACLs disabled refuses an ACL, and a
  restore does not recreate one). The manifest only records the mode.
  A restore does not compare files against the manifest. The manifest's
  presence is what marks a timestamp directory as a complete backup, which
  is why `--restore` requires it.
- Every backup run prunes entries older than
  `settings_backup.retention_days` days (config key, default 35). The
  same pruning sweeps `/var/lib/zfsutilities/settings-pre-restore/`,
  where `--restore` stages the displaced current settings before
  overwriting them.
- Restores write to the modern canonical paths. Every loader prefers the
  modern path, so a restored file immediately shadows a stale legacy copy.
- The iSCSI state map never appears in a backup: it has its own freshness
  machinery, and restoring an old map over a newer one would destroy the
  recovery authority.

## Python command and I/O structures

These dataclasses live in `python/` and carry state between the GUI,
the command builders, and the runners.

### `BashStep` (`command_builders.py`)

A single step in a backup, offsite, restore, or retention run.

| Attribute | Type | Purpose |
| --------- | ---- | ------- |
| `command` | `List[str]` | Arguments for `subprocess` (`["bash", "-c", "..."]` for bash steps) |
| `description` | `str` | Human-readable step description shown in the UI and logs |
| `is_rsync` | `bool` | True for rsync transfers (uses rsync log parsing) |
| `fatal` | `bool` | True if a non-zero return code should abort the run |

### `AppContext` (`app_context.py`)

Cross-cutting, non-GTK state passed to GUI pages and action handlers.

| Attribute | Type | Purpose |
| --------- | ---- | ------- |
| `config` | `dict` | Loaded JSON configuration dict (mutated in place by savers) |
| `script_dir` | `str` | Directory containing the Python GUI modules |
| `parent_dir` | `str` | Directory containing the bash scripts (deployed `bin/` or repo root) |
| `version` | `str` | Deployed/repository version string |
| `is_new_install` | `bool` | `True` when the config file was created fresh this session; used by the Retention tab to clear legacy pool-specific policies |
| `zfs_repository` | `ZfsRepository` | Repository for ZFS/zpool I/O |
| `disk_repository` | `DiskRepository` | Repository for lsblk/by-id/smartctl I/O |
| `zfs_caps` | `ZfsCapabilities` | Runtime OpenZFS capability gating built from `zfs_repository` |

### `DiskRepository` dataclasses (`disk_repository.py`)

| Class | Fields | Purpose |
| ----- | ------ | ------- |
| `DiskInfo` | `name`, `path`, `by_id`, `model`, `serial`, `size_bytes`, `size_human`, `disk_type`, `logical_sector`, `physical_sector`, `transport`, `pools`, `smart_health`, `parent_path` | One physical block device or partition from `lsblk`; partitions have `disk_type="part"` and `parent_path` set to the whole-disk device |
| `DiskInventory` | `disks`, `by_path` | Full disk inventory plus a path -> `DiskInfo` index |

### `ZfsRepository` dataclasses (`zfs_repository.py`)

Read methods return typed rows instead of raw tab-separated strings.

| Class | Fields | Source command |
| ----- | ------ | -------------- |
| `PoolRow` | `name`, `health`, `size`, `alloc`, `free`, `cap`, `ckpoint` | `zpool list -H -o name,health,size,alloc,free,cap,ckpoint` |
| `DatasetRow` | `name`, `creation`, `ds_type`, `used`, `avail`, `refer`, `origin`, `clones`, `mounted` | `zfs list -H -o name,creation,type,used,avail,refer,origin,clones,mounted` |
| `SnapshotRow` | `name`, `creation`, `ds_type`, `used`, `avail`, `refer`, `origin`, `clones` | `zfs list -t snapshot -H -o name,creation,type,used,avail,refer,origin,clones` |
| `HoldRow` | `snapshot`, `tag`, `date` | `zfs holds -H <snapshot>` |
| `AshiftInfo` | `configured`, `effective` | Configured and effective pool ashift values |
| `TopologyNode` | `name`, `vdev_type`, `state`, `read`, `write`, `cksum`, `ashift`, `children` | One node in a `zpool status -P` vdev topology tree; rows that print a bare state with no READ/WRITE/CKSUM counters (hot spares: `AVAIL`/`INUSE`) parse with zeroed counters instead of being dropped |

Additional `ZfsRepository` methods:

| Method | Return | Purpose |
| ------ | ------ | ------- |
| `get_property(dataset, prop)` | `str` | Value of a single ZFS property |
| `get_properties(dataset, props)` | `dict[str, str]` | Values for a list of ZFS properties; missing properties are returned as `"-"` |
| `get_all_properties(dataset)` | `dict[str, str]` | All ZFS properties for *dataset* |
| `set_property(dataset, prop, value)` | `bool` | Run `zfs set <prop>=<value> <dataset>`; returns success/failure |
| `pool_properties_with_source(pool)` | `dict[str, tuple[str, str]]` | Every pool property as `{property: (value, source)}` from `zpool get -H -o property,value,source all`. Migrate Pool filters the result with `pool_profiles.replayable_pool_properties()` to find the locally set properties to replay on the migrated pool |
| `pool_status_errors(pool)` | `dict` | Parses `zpool status <pool>` and returns `has_errors` (`bool`), `errors_summary` (`str`), `data_errors` (`list` of paths), and `vdev_errors` (`list` of `{name, read, write, cksum}` dicts). Used by the Dashboard and Pools tab to color the **Errors** column. |
| `version_output()` | `str` | Raw `zfs version` text (empty on failure) |
| `zdb_pool_config(pool)` | `str` | Raw `zdb -C <pool>` text (empty on failure) |
| `get_ashift(pool)` | `AshiftInfo` | Configured and effective ashift for *pool* |
| `pool_topology(pool)` | `TopologyNode` or `None` | Parsed `zpool status -P <pool>` vdev topology tree |

### Scrub state (`scrub_manager.py`)

`ScrubState` is an enum and `ScrubInfo` is a dataclass produced by
`scrub_manager.parse_scrub_status()` from raw `zpool status` output. They are
consumed by the Pools tab, Dashboard, and `ScrubQueue`.

| Enum value | Meaning |
| ---------- | ------- |
| `NONE` | No scrub requested |
| `PENDING` | Queued but not yet started by the manager |
| `SCANNING` | Scrub in progress |
| `PAUSED` | Scrub paused |
| `FINISHED` | Scrub completed |
| `CANCELED` | Scrub canceled |
| `UNKNOWN` | Could not determine state |

| `ScrubInfo` field | Type | Purpose |
| ----------------- | ---- | ------- |
| `state` | `ScrubState` | Current scrub state |
| `progress_percent` | `float` or `None` | Percentage done when scanning/paused |
| `scan_line` | `str` | Raw scan lines from `zpool status` |
| `as_of` | `str` | Timestamp ZFS attaches to the current scan line (in-progress-since / paused-since / finished-on / canceled-on / resilvered-on); empty when none |
| `errors` | `int` | Error count from finished/canceled scrubs |
| `remaining_seconds` | `int` or `None` | Seconds remaining when `zpool status` reports `HH:MM:SS to go` (or `N days HH:MM:SS to go`) |
| `eta` | `str` or `None` | Estimated completion timestamp (`YYYY-MM-DD HH:MM`) computed from `remaining_seconds` |

`ScrubQueue` persists the pending/active/paused/finished/paused_by_user
pool sets and a concurrency target to
`/var/lib/zfsutilities/scrub_state.json`. Its rules:

- **Transactional state changes.** Every mutator (`add_pending`,
  `remove_pools`, `pause_pools`, `resume_pools`, `set_order`,
  `set_target`) and every driver tick runs as one transactional
  reload-mutate-save cycle under the state file's flock
  (`ScrubQueue.transaction()`). A change made by one process (the
  GUI, a headless scrub profile) can therefore never be overwritten
  by a stale in-memory copy in another.
- **Authoritative target.** An explicit `target` passed to the constructor
  overrides the persisted value and is re-persisted. The GUI's scrub-config
  setting and a scrub profile's `simultaneous` setting therefore always take
  effect; omitting `target` keeps the persisted value.
- **Disjoint buckets.** A pool appears in at most one of
  pending/active/paused/finished. `add_pending()` removes a re-queued pool
  from `finished`, and `tick()` drops `finished` entries for pools that no
  longer exist.
- **Missing pools are evicted slowly.** A pool absent from the live pool
  list (offline, exported, or a transient `zpool list` failure in that
  process) is dropped from the `active`/`paused`/`finished` buckets only
  after `MAX_POOL_MISSING_TICKS` (3) consecutive ticks. A single missed
  observation therefore cannot evict a scrubbing pool from the persisted
  state.
- **Paused means user-intentional.** The `paused` bucket holds only
  Pause-button, external `zpool scrub -p`, and backup-step-hold pauses.
  When active scrubs exceed the target, `tick()` pauses the live scrub of
  the lowest-priority pool and requeues it as `pending`. A scrub that is
  merely waiting for a slot is displayed and persisted as pending and
  resumes from its existing progress once a slot frees. For the same
  reason, `tick()` migrates any legacy non-user `paused` entry back to
  `pending`. `tick()` also heals stale `paused_by_user` entries: pools in
  `paused_by_user` must still be in `paused`.
- **Persistent event log.** Every message `scrub_manager` issues — queue
  transitions, control commands, backup-coordinated holds — is appended to
  the persistent event log (default
  `/var/log/zfsutilities/scrub-manager.log`, path from the
  [`paths` object](#paths-object)) regardless of which process (GUI, scrub
  profile, backup) produced it.
- **Give-up guard.** A queued pool whose scrub fails to start or resume is
  retried a few times and then dropped to the in-memory `given_up` set after
  `MAX_SCRUB_START_FAILURES` (3) consecutive failures. A profile therefore
  cannot spin forever on a pool that refuses to start.
- **Cross-process reload.** Long-lived instances (GUI Pools tab, Dashboard,
  and the headless scrub-profile polling loop) drive each cycle as one
  transactional reload+tick, picking up changes written by other
  processes, such as a headless scrub profile.

### Memory samples (`memory_stats.py`)

Dataclasses behind the Performance tab. `collect_memory_sample()` probes
three independent sources: `/proc/spl/kstat/zfs/arcstats`,
`/proc/spl/kstat/zfs/zil`, and `zpool iostat -v -y 1 1`. Each source
degrades on its own — an unavailable source clears its `*_available` flag
and leaves the rest of the sample intact — because ZFS/OS releases vary in
what they expose (Proxmox, older OpenZFS, containers). Parsed kstat dicts
contain only the fields the running kernel actually exposes; the UI renders
absent fields as "—".

| Field | Type | Purpose |
| ----- | ---- | ------- |
| `MemorySample.monotonic` | `float` | `time.monotonic()` of the collection |
| `MemorySample.arc` | `dict[str, int]` | arcstats counters present on this host |
| `MemorySample.zil` | `dict[str, int]` | zil kstat counters (SLOG write path) |
| `MemorySample.vdevs` | `list[VdevSample]` | vdev rows from interval-mode `zpool iostat -v`: `logs`/`cache` rows plus the data section's leaf disks (group rows like `raidz*`/`mirror*` excluded by name shape) |
| `MemorySample.arcstats_available` / `zil_available` / `iostat_available` | `bool` | Per-source probe results |
| `VdevSample.pool` / `vdev` / `section` | `str` | Pool name, vdev name, `"data"` (leaves only), `"logs"`, or `"cache"` |
| `VdevSample.alloc` / `free` | `int` or `None` | Capacity bytes; `None` when the cell is `-` (leaf devices under a mirror) |
| `VdevSample.reads_ps` / `writes_ps` / `read_bps` / `write_bps` | `float` | Per-second averages over the iostat report's 1-second window (not cumulative counters) |

`compute_rates(prev, cur)` derives `MemoryRates` (ARC hits/s and misses/s,
L2ARC read/write B/s, SLOG commits/s, writes/s, write B/s, per-vdev
`VdevRates`, and interval hit rates). The kstat fields come from counter
deltas between two samples. A counter that resets (reboot, module reload)
is larger in the new sample's past, so the rate for that interval is `None`
and the UI shows "—" rather than a bogus negative. `VdevRates` pass through
the current sample's iostat window directly — no deltas, so they are live
on the first sample too.

`rollup_enclosure_rates(rows, membership)` sums the data-section leaf rows
into per-enclosure `EnclosureRates` (read/write B/s). The membership
argument maps leaf vdev names to enclosure ids; the Performance page builds
it from the shared enclosure discovery and disk inventory, which spell each
member as kernel and by-id names, whole disks and partitions. A mapped
enclosure with no leaf row in the report is absent from the result — the
enclosure's rates are unknown, not zero.

### Alignment samples (`alignment_stats.py`)

Dataclasses behind the Alignment view of the Performance tab.
`collect_alignment_sample()` probes independent sources, and each one
degrades on its own exactly like the memory samples above:

- `zpool list` / `get_ashift` / pool topology
- `lsblk` sector geometry
- dataset block properties
- `zpool iostat -r` histograms
- the arcstats/zfetchstats kstat files
- per-dataset objset kstats
- PVE VM configs (`/etc/pve/qemu-server` locally, or fetched from the
  compute node over ssh on two-node installs)
- guest filesystem blocksizes through the QEMU guest agent
  (`alignment_guestfs`)

| Field | Type | Purpose |
| ----- | ---- | ------- |
| `AlignmentSample.monotonic` | `float` | `time.monotonic()` of the collection |
| `AlignmentSample.pools` | `list[PoolAlignment]` | One entry per pool: name, `ashift_configured` (zfs-get string), `ashift_effective` (resolved power-of-two or `None`), `members`, `has_cache`, and `topology`. `topology` is the typed `TopologyNode` vdev tree from `zpool status -P` with the effective ashift annotated on its root, or `None` when that pool's status read failed. The Alignment view renders the tree's classes and members and names failed pools in its availability note |
| `PoolAlignment.members` | `list[MemberDisk]` | Member leaf paths with `logical_sector` / `physical_sector` bytes from `lsblk` (`None` when unreported) |
| `AlignmentSample.datasets` | `list[DatasetBlocks]` | One entry per filesystem/volume: `name`, `kind`, `recordsize`/`volblocksize` (zfs-get strings) with per-property `source`, and `volsize` (volume byte size; feeds the guest prober's volsize disk matching) |
| `AlignmentSample.dataset_read_failures` | `list[str]` | Pools whose per-pool dataset-property read failed this collection. Dataset properties are read per pool, so a transient zfs failure costs only that pool's dataset rows; the others keep theirs |
| `AlignmentSample.histograms` | `dict[str, ReqHistogram]` | Since-boot request-size histogram per pool from `zpool iostat -r` |
| `ReqHistogram.buckets` | `dict[int, dict[str, dict[str, int]]]` | `{bucket bytes: {"ind"/"agg": {column: op count}}}`; helpers `ops()`, `dominant_bucket()`, `top_buckets()` take column/kind filters |
| `AlignmentSample.objset` | `dict[str, dict[str, int]]` | Since-boot per-dataset counters from `/proc/spl/kstat/zfs/<pool>/objset-*` (OpenZFS 2.2+; each file self-identifies via its `dataset_name` row): `nread`/`nwritten`/`reads`/`writes` plus the per-dataset ZIL counters |
| `AlignmentSample.vm_disks` | `dict[str, VMOption]` | `{zvol short name: VMOption(vmid, disknum, bus, options, agent)}` from PVE VM configs — the local directory when this host runs PVE, otherwise the compute-node fetch. `agent` records the config's `agent:` switch (guest probing names the not-configured condition from PVE's own die string when it pings). Two-node by-path disk lines resolve to their short names through the storage host's LIO LUN map (`lun_backstore_map` / `resolve_bypath_disks`) |
| `AlignmentSample.pve_applicable` | `bool` | False when no PVE source can exist at this site — a single-node host with no local `/etc/pve/qemu-server` and no compute node. The VM layer is absent by design, not a probe failure: the availability note, VM-row details, and findings stay silent about PVE instead of reporting it unavailable |
| `AlignmentSample.pve_failure` | `str` | Why the PVE source came back empty (ssh exit/stderr, timeout, nothing parsed, no applicable source); empty when configs were read — consumers surface it when the VM layers are missing instead of guessing |
| `AlignmentSample.pve_bypath_dropped` | `list[str]` | By-path disk devices the local LIO LUN map could not resolve to a zvol short name (recorded, never dropped silently) |
| `AlignmentSample.guest_fs` | `dict[str, list[GuestFsEntry]]` | Probed guest filesystems per zvol short name: `GuestFsEntry(mount, fstype, blocksize)` from `alignment_guestfs.GuestFsProber` (QEMU guest agent on the compute node). Each volume's guest disk is identified by the deterministic chain: pinned `serial=`, then UUID/PARTUUID signature intersection with the zvol's own partitions, then size+bus position for blank zvols |
| `AlignmentSample.guest_fs_failures` | `dict[str, str]` | Per-volume probe degrades (short name → reason). `qm guest` failures are classified against PVE's die strings: guest agent not configured in VM options, guest agent not running, agent error with the underlying description, VM not running. Further reasons: disk not matched, clone-identical signatures, non-Linux guest. Probing never fails the sample that carries it |
| `AlignmentSample.arc` / `prefetch` | `dict[str, int]` | arcstats / zfetchstats counters exposed by this host |
| `AlignmentSample.*_available` | `bool` | Per-source probe results (`pools`, `datasets`, `iostat_r`, `arcstats`, `prefetch`, `objset`, `pve`, `guest_fs_probed`) |

`compute_objset_rates(prev, cur)` deltas two samples' objset counters into
`ObjsetRates` per dataset: reads/writes per second, read/write bytes per
second, and the average read/write request size over the interval (Δbytes /
Δops, the dataset-granularity counterpart of the pool-level `-r`
histogram). The same reset/churn rules as `compute_rates` apply: a counter
that moved backwards (re-import) yields `None` for that interval, and a
dataset missing from either sample has no delta. `average_request_sizes()`
gives the same averages directly from one sample's since-boot counters.

`alignment_analysis.analyse()` consumes a sample (plus the survey,
workload profiles, and optionally the previous refresh's sample) and
produces `Finding(layer, subject, severity, message, recommendation, key)`
rows. Severity is one of `OK` / `info` / `WARN`. `key` is the emitting
rule's stable identity; the Alignment view pairs it with the subject to
reconcile findings rows in place across refreshes (message numbers drift;
identity must not). `classify_workload()` produces `WorkloadVerdict(label,
prefetch_rate, sync_share, confidence)`. Analysis thresholds are named
module constants in `alignment_analysis.py`.

The per-dataset observed request sizes prefer the interval between
*prev_sample* and *sample*: Δbytes/Δops via `compute_objset_rates`, gated
by `OBSERVATION_MIN_DATASET_OPS` operations in the window. They fall back
to the since-boot averages (`average_request_sizes`, same floor). When the
objset kstats are unavailable, the histogram rules stay per-pool (subjects
name pools, not datasets) and an `objset-unavailable` finding states that
limit.

Mixed member geometry is judged per vdev group when
`PoolAlignment.topology` is present — via `alignment_analysis.vdev_groups`
and `alignment_stats.topology_leaf_paths`. When the tree is missing, the
analysis falls back to a pool-wide range finding.

`alignment_analysis.blocksize_ladder()` derives the Alignment view's
visual from the same sample: one `LadderPool(pool, ashift, block, bars)`
per pool. `block` is the effective-ashift block in bytes — the dashed
reference line, `None` when unresolved. Each pool carries `LadderBar(layer,
label, size, state)` rungs: device physical sectors, the ashift block,
dataset `recordsize`/`volblocksize` groups, VM guest sectors, and the
probed guest filesystem blocksizes. Rungs are grouped by size (labels
carry ×counts), in stack order.

Guest-filesystem rungs get one rung per distinct `(fstype, blocksize)`,
judged against the volume's `volblocksize` — a guest fs block below the
volblock is the partial-block hazard. Several volumes under one rung
render at the worst verdict earned.

Rung `state` reuses the Finding severity ladder, and the ladder renderers
map it to their shared colour vocabulary. Per-source degrade mirrors the
tables: a failed source drops its rungs, and an unresolved ashift drops
the reference rung and downgrades the pool's rungs to `info`.

The survey itself lives in the JSON config as
`alignment_survey: {dataset: workload-profile name}` (see the
[feature config helpers](../commands-and-modules/python-modules.md#feature_configpy));
the selected Performance view persists in the UI-state config as
`performance_view.view` (`"charts"` or `"alignment"`).

## iSCSI expected-backstores manifest

Plain-text file, one backstore name per line:

```
/etc/rtslib-fb-target/expected-backstores.txt
```

Authoritative source of truth for [`safe-iscsi-save`](../commands-and-modules/two-node.md#safe-iscsi-save-storage-node).
Each line names a backstore that should be active in the iSCSI target:

```
# /etc/rtslib-fb-target/expected-backstores.txt
vm-101-disk-0
vm-102-disk-0
vm-103-disk-1
```

[safe-iscsi-save](../commands-and-modules/two-node.md#safe-iscsi-save-storage-node) counts entries in this manifest and compares against the
number of active block backstores in `targetcli`. If fewer backstores are
active than expected, the save is aborted to prevent overwriting
`saveconfig.json` with a degraded (partial) configuration.

Comments (`#`) and blank lines are ignored. The manifest is kept in sync
with creation and removal:

- **Adds:** [new-vm-disk](../commands-and-modules/two-node.md#new-vm-disk-both),
  [unarchive-vm](../commands-and-modules/two-node.md#unarchive-vm-both)
  (adds restored backstores), and the `zfs-send-receive` rebuild path
  (re-adds after a torn-down destination is re-created).
- **Removes:** [remove-vm-disk](../commands-and-modules/two-node.md#remove-vm-disk-both),
  [detach-vm-disk](../commands-and-modules/two-node.md#detach-vm-disk-both),
  [move-vm-disk](../commands-and-modules/two-node.md#move-vm-disk-both)
  source side, and [zfsdelfs](../commands-and-modules/commands.md#zfsdelfs)
  iSCSI teardown.

[repair-iscsi-luns](../commands-and-modules/two-node.md#repair-iscsi-luns-storage-node)
regenerates the entire manifest from the current targetcli backstore list.
[reconcile-iscsi-state](../commands-and-modules/two-node.md#reconcile-iscsi-state-storage-node)
regenerates it from the ensured set of the pool state map, so a
post-restore reconcile cannot be blocked by the regressed manifest.
[safe-iscsi-save](../commands-and-modules/two-node.md#safe-iscsi-save-storage-node)
regenerates it after every successful save, so the manifest stays
authoritative when LUNs are moved or added.

## iSCSI encrypted-LUNs config

```
/etc/zfsutilities/iscsi-encrypted-luns.conf
```

Lists backstore names whose backing zvols are encrypted. Format:

```
# /etc/zfsutilities/iscsi-encrypted-luns.conf
# Format: backstore_name:device_path:target_short_name
vm-101-disk-1:/dev/zvol/threeamigos/proxmox/vm-101-disk-1:threeamigos
vm-202-disk-5:/dev/zvol/threeamigos/proxmox/vm-202-disk-5:threeamigos
```

Consumed by [iscsi-add-encrypted-luns](../commands-and-modules/two-node.md#iscsi-add-encrypted-luns-storage-node) after keys are loaded, and by
[safe-iscsi-save](../commands-and-modules/two-node.md#safe-iscsi-save-storage-node) to generate the boot-safe config. Maintained by
`new-vm-disk --encrypted` (adds) and [remove-vm-disk](../commands-and-modules/two-node.md#remove-vm-disk-both) (removes).
[reconcile-iscsi-state](../commands-and-modules/two-node.md#reconcile-iscsi-state-storage-node) re-flags ensured
backstores whose zvol is encrypted after a restore — the conf lives on the OS
disk and regresses with it.

Legacy installs may still use `/etc/iscsi-encrypted-luns.conf`; current scripts
fall back to that path when the modern path does not exist.

See [ZFS Key Handling](../installation/zfs-keys.md) for the manual key-store
workflow.

## iSCSI pool-resident state map

JSON file written on every online pool by
[export-iscsi-state](../commands-and-modules/two-node.md#export-iscsi-state-storage-node):

```
<pool>/zfsutilities/iscsi-state.json
```

Records the live iSCSI LUN topology so it survives an OS-disk loss on the
storage host — a bare-metal restore regresses both `saveconfig.json` and the
[expected-backstores manifest](#iscsi-expected-backstores-manifest) together,
leaving nothing on the OS disk that can reconstruct LUNs created after the
backup point. A copy of the active
[node.conf](#node-configuration-file-etczfsutilitiesnodeconf) is written
beside the map so the pool-resident pair is self-contained for recovery.

```json
{
  "version": 2,
  "generated": "2026-10-23T14:00:00-04:00",
  "host": "stewie",
  "iqn_prefix": "iqn.2026-02.local.stewie",
  "storage_ip": "192.168.100.1",
  "pools": {
    "threeamigos": "4338716537971988948"
  },
  "targets": {
    "iqn.2026-02.local.stewie:threeamigos": {
      "acls": {
        "iqn.2026-02.local.tweety": { "0": 0, "19": 19 },
        "iqn.2026-02.local.dummy": { "8": 0 }
      },
      "luns": { "0": "vm-101-disk-0", "19": "vm-207-disk-2" }
    }
  },
  "backstores": {
    "vm-101-disk-0": {
      "dev": "/dev/zvol/threeamigos/proxmox/vm-101-disk-0",
      "target": "iqn.2026-02.local.stewie:threeamigos",
      "lun": 0
    }
  }
}
```

| Key | Type | Description |
| --- | ---- | ----------- |
| `version` | number | Map schema version (currently `2`) |
| `generated` | string | `date -Iseconds` timestamp of the export |
| `host` | string | Short hostname of the storage host that wrote the map |
| `iqn_prefix` / `storage_ip` | string | Node identity at export time (drift in these is reported by `--check`) |
| `pools.<name>` | string | Pool GUID at export time — the pool-identity fence (a renamed or replaced pool reuses a name but never a GUID). Covers every configured pool plus any attached pool marked as an offsite candidate in the GUI config, so rotation pools stay fenced while connected. Additive key: maps written before it simply omit it |
| `targets.<iqn>.luns` | object | LUN number (string key) → backstore name for that target |
| `targets.<iqn>.acls` | object | Initiator IQN → its recorded grant pairs: `mapped_lun` (string key) → `tpg_lun` (number), exactly as the initiator holds them live. A non-identity pair (`"8": 0` above — the initiator sees TPG LUN 0 at mapped LUN 8) is what the grants dimension exists for: identity rebuilds cannot express it. Maps written before version 2 carry a bare initiator-name array instead. Readers accept both shapes and treat the legacy list as names with unrecorded grants |
| `backstores.<name>.dev` | string | Zvol device path backing the backstore |
| `backstores.<name>.target` / `.lun` | string / number | Owning target IQN and LUN index; omitted when a loaded backstore has no LUN mapping |

Semantics:

- **Authoritative for recovery.** The map is written by `export-iscsi-state`
  to every online pool in the node config (the `zfsutilities` dataset is
  created on first use and mounted for the run when it is not mounted;
  offline pools are skipped with an informational note). It is
  installed atomically — temp file + `mv` in the destination directory —
  and refreshed by
  [safe-iscsi-save](../commands-and-modules/two-node.md#safe-iscsi-save-storage-node)
  after every successful save, so it is as fresh as the last LUN change.
  Any surviving pool can serve recovery.
- **History from pool policies.** Pool-wide snapshot/retention policies
  without explicit includes pick up the `zfsutilities` dataset automatically,
  giving the map point-in-time history on each pool.
- **Never regressed by a degraded export.** `export-iscsi-state` refuses to
  record a live state with fewer active backstores than the manifest (or
  the newest map, when no manifest exists) expects, unless `--force` is
  given. A half-restored LIO tree must not overwrite the recovery
  authority.
- **Deterministic content.** Sections are sorted, so repeated exports of
  an unchanged topology differ only in `generated`. `--check` compares
  the recorded map with live state and reports `DRIFT:` lines for manual
  `targetcli` edits. Grant-pair drift is included: a moved or deleted
  MappedLUN is a `DRIFT:` line once the map records pairs. Against a
  legacy name-list map the grants comparison stays silent, since that map
  carries no pairs to compare.
- **Recovery consumer.**
  [reconcile-iscsi-state](../commands-and-modules/two-node.md#reconcile-iscsi-state-storage-node)
  reads the newest map across online pools (or an explicit snapshot via
  `--from`) and recreates the recorded backstores/LUNs/ACLs create-only.
- **Grant pairs are recreated exactly.** An initiator whose record carries
  a non-identity `mapped_lun 8 → tpg_lun 0` grant gets the grant back as
  recorded, in either TPG mode. A demo-mode login self-generates identity
  grants only, so the node is rebuilt for the pair. A pair already present
  but mapping a different TPG LUN is refused, never remapped. Legacy
  name-list records keep the identity-grant rebuild.
- **Partial reconcile preserves the map.** After a partial reconcile
  (refused, skipped, or failed entries) the map refresh is suppressed, so
  entries whose zvols are still missing survive in it.
- **Encrypted-LUN recovery reads it too.**
  [iscsi-recover-encrypted-luns](../commands-and-modules/two-node.md#iscsi-recover-encrypted-luns-storage-node)
  also reads the newest map as its fallback LUN-index source when
  `saveconfig.json` records no index for the backstore. Its ACL grant heal
  uses the same recorded pairs: an initiator whose recorded grant set does
  not include the LUN is left ungranted rather than blanket-granted at
  identity. A map generated on another host is never consulted for it.
- **Pool identity, compared and never rewritten.** The `pools` GUIDs are
  recorded at export and compared by `export-iscsi-state --check` (a GUID
  change is a `DRIFT:` line), by the `detect_pool_identity` detector
  ([check-prerequisites](../commands-and-modules/commands.md#check-prerequisites)
  `--two-node` and
  [setup-iscsi-targets](../commands-and-modules/two-node.md#setup-iscsi-targets-storage-node)),
  and by the Dashboard. No tool ever renames, re-creates, or rewrites a
  pool identity automatically; a finding is human-resolved evidence.

## Session log index (`/var/log/zfsutilities/sessions/.log_index.json`)

A JSON cache maintained by `log_index.py` so the Logs tab does not need to
re-read every historical session log file on refresh. The top-level object maps
log filenames (e.g. `2026-06-22_07-00-00_backup_gui.log`) to entry dicts.

Each entry has this schema:

| Key                 | Type    | Description                                                            |
| ------------------- | ------- | ---------------------------------------------------------------------- |
| `size`              | integer | Last-known file size in bytes                                          |
| `mtime`             | float   | Last-known file modification time (Unix epoch seconds)                 |
| `status`            | string  | `Done`, `Failed`, `Cancelled`, or `Running`                            |
| `duration`          | float   | Elapsed time in seconds from the trailer                               |
| `bytes_transferred` | integer | Bytes transferred from the trailer (may be `null`)                     |
| `highest_level`     | string  | Highest `log_msg` level seen: `DEBUG`, `VERB`, `INFO`, `WARN`, `FATAL` (may be `null`) |
| `has_trailer`       | boolean | Whether the trailer has been parsed                                    |

**Lifecycle:**

- `BackupRunner._write_session_trailer()` and `profile_runner._write_session_trailer()`
  create or update an entry with the final status, duration, and bytes after
  writing the trailer.
- `logs_page._scan_logs()` scans any log that has no entry or is newer than its
  cached `size`/`mtime`, removes entries for files that no longer exist, and
  persists the index.
- `logs_page._tail_log_file()` updates the current log's entry incrementally
  while the log is open in the viewer.
- Deleting a log via the Logs tab removes its entry from the index.

A log file can contain more than one `# END` trailer — for example when
the file was reused or appended. The index treats the **last** trailer and
the highest message level found anywhere in the file as authoritative. This
keeps the Logs tab in sync with the final run rather than an earlier one.

If the index file is missing or unreadable, the Logs tab scans log files
directly and rebuilds the index. The file is written atomically (temp + rename)
and ignored by log pruning.

## iSCSI boot-safe config

```
/etc/rtslib-fb-target/saveconfig-boot.json
```

A copy of `saveconfig.json` with encrypted backstores stripped out.
Generated automatically by [safe-iscsi-save](../commands-and-modules/two-node.md#safe-iscsi-save-storage-node) every time the full config
is saved.

At boot, the systemd drop-in for `rtslib-fb-targetctl.service` restores
from this file instead of the full config. This prevents `targetctl restore`
from failing when encrypted zvol device nodes don't exist yet because
keys haven't been loaded.

## Backup history (`/var/lib/zfsutilities/history.json`)

A separate JSON file (not part of the main config) that stores per-run metrics
for every backup, offsite, restore, and prune operation. It is append-only:
new entries are inserted at the front, and old entries are pruned automatically
based on `history_retention_days`.

Each entry is a dict with this schema:

| Key                 | Type    | Description                                         |
| ------------------- | ------- | --------------------------------------------------- |
| `timestamp`         | string  | ISO-8601 datetime when the run finished             |
| `type`              | string  | `backup`, `offsite`, `restore`, `prune`, or `dataset` |
| `name`              | string  | GUI label or profile name (e.g. `Backup`, `Daily`)  |
| `duration`          | float   | Elapsed time in seconds                             |
| `result`            | string  | `success`, `failed`, or `cancelled`                 |
| `bytes_transferred` | integer | Total bytes received across all `zfs receive` steps |

The file is written atomically (temp + rename) to avoid corruption.

**Consumers:**

- `backup_runner.py` — creates an entry when a GUI run finishes
- `profile_runner.py` — creates an entry when a scheduled/cron run finishes
- `logs_page.py` — reads the file to compute and display the success-rate summary

## zfsscruball state file

[`zfsscruball`](../commands-and-modules/commands.md#zfsscruball) uses a temporary
state file to remember which pools have already finished when resuming a paused
or interrupted scrub run.

```
/run/zfsutilities/zfsscruball.state
```

**Format:** one finished pool name per line.

**Lifecycle:**

- `do_start` truncates the file at the beginning of a new run.
- Each parallel scrub worker appends its pool name on successful completion.
- `do_resume` reads the file and skips any pool listed there.
- `do_scrubs` removes the file after all pools finish.

Because the file lives on `tmpfs`, it is cleared on reboot and a resume after
reboot starts fresh.

## Snapshot-device exposure record (`/var/lib/zfsutilities/snapshot_device_exposures.json`)

`python/zvol_snapshot_devices.py` records each volume whose snapshot devices
it exposed so that a snapshot could be mounted from the Datasets page.

```json
{
  "volumes": {
    "pool/vm-100-disk-0": {"value": "hidden", "source": "default"}
  }
}
```

**Lifecycle:**

- `expose_volume_snapshots()` writes a volume's own `snapdev` value and source
  before it sets the property to `visible`.
- `release_volume_snapshots()` restores the recorded setting once no snapshot
  of the volume is attached to a loop device, and removes the entry.
- The first tree refresh of each GUI start releases every recorded volume with
  no snapshot attached. A GUI that crashed with a snapshot mounted therefore
  cannot leave a volume exposed. Each release runs under the volume's dataset
  write lock; a volume whose lock is held stays recorded for the next start.
- A mount of a volume snapshot that fails after the devices were exposed
  restores the recorded setting at once, so nothing stays exposed.
- A missing or malformed file reads as an empty record.

The file is written whole and renamed into place. Every change runs under the
volume's dataset write lock, so the file has no `flock` of its own.

## Lock files

Written by [`zfslockmanager`](../commands-and-modules/modules.md#zfslockmanager)
under `/run/lock/zfsutilities/.locks/`:

```
<url-encoded-dataset>.lock
```

Each file holds one JSON object. It names the dataset, the lock type, the
holder's pid and script, the job the lock was taken for (`caller`, when the
launcher named one), the acquired timestamp, and a description. See
[Lock File Structure](lock-manager.md#lock-file-structure).

Cleared automatically at reboot (tmpfs). Path separators and special
characters in dataset names are URL-encoded (`%2F` for `/`, `%40` for `@`).

A same-process acquire of a stronger lock type converts the held lock in
place (`r` → `w` → `x`): the lock file is rewritten atomically with the new
type, description, and acquired timestamp (the holder's pid, script, and
caller are kept), after the normal conflict check runs against every other
holder. A
weaker same-process request keeps the stronger held type. This is what lets
`zfs-send-receive` hold its destination lock through `zfsdelfs`'s destroy
acquisition with no release/re-acquire window.

## File locks

Shared data files outside the dataset-lock tree serialize with advisory
`flock` locks under `/run/lock/zfsutilities/`. Bash callers use the system
`flock` command and Python callers use `python/file_locking.py` on the same
lock files, so both sides interoperate:

| Lock file | Protects |
|-----------|----------|
| `.config.lock` | `config.json` read-modify-write |
| `.history.lock` | `history.json` |
| `.log_index.lock` | the session-log index |
| `.scrub_state.lock` | `scrub_state.json` — every `ScrubQueue` mutation runs as a transactional reload-mutate-save under this lock |
| `.surface_test_state.lock` | the disk surface-test state |
| `.snapname.lock` | snapshot-name generation (brief, global) |
| `.iscsi_manifest.lock` | `expected-backstores.txt` appends, removals, and regenerations |
| `.encrypted_luns.lock` | `iscsi-encrypted-luns.conf` appends and removals |
| `.rsync_log.lock` | `rsync-backup.log` — shared while an append handle is open, exclusive for the daily truncate |

The rsync-pull wrapper built by `python/command_builders.py` uses a
co-located `<log>.lock` file on the host where `rsync-pull.log` lives, with
the same shared-append / exclusive-truncate split.
