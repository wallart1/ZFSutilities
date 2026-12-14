# Global Variables

ZFSutilities is bash-based. Scripts are generally `source`d rather than executed in
subshells, so the variables one script sets are visible to the scripts it
calls. This page documents the globals that are read by more than one
script, grouped by purpose.

Within a single script, conventions:

- A variable with no prefix is a global — any caller can set it before
  calling, and any sourced child script can read or modify it.
- Variables declared with `local` inside a function are scoped to that
  function and do not propagate.
- Callers that want to avoid being affected by a child's side effects
  typically save and restore the value themselves.

## Execution Control

| Variable        | Values        | Default                                                                                       | Purpose                                                                                                                                                                                                                                                                                                                                                               |
| --------------- | ------------- | --------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `$dryrun`       | `'Y'` / `'N'` | varies                                                                                        | When `'Y'`, the script reports what it would do without taking destructive action. [zfsretain](../commands-and-modules/modules.md#zfsretain) treats any value other than `'N'` as dry-run when called directly; [zfscleanup](../commands-and-modules/commands.md#zfscleanup) and [zfsdailybackup](../commands-and-modules/commands.md#zfsdailybackup) default to live |
| `$autoproceed`  | `'Y'` / `'N'` | `'N'`                                                                                         | When `'Y'`, suppresses the interactive "press enter" confirmations that gate destructive steps                                                                                                                                                                                                                                                                        |
| `$force`        | `'Y'` / `''`  | `''`                                                                                          | When `'Y'`, [zfs-send-receive](../commands-and-modules/modules.md#zfs-send-receive) destroys the destination dataset before a full copy (`doincrementals='N'`). Does not apply to incremental copies                                                                                                                                                                  |
| `$releaseholds`     | `'Y'` / `'N'` | `'N'`                         | When `'Y'`, [zfsdelsnap](../commands-and-modules/modules.md#zfsdelsnap) releases holds on a snapshot before destroying it rather than refusing. Also accepted as the literal string `'releaseholds'` at the third argument to `delsnap` |
| `$releaseholds_tags` | array of globs | `('offsite-*')` | Tags to release when `$releaseholds='Y'`. Bash glob patterns; only matching holds are released. User holds that do not match block the snapshot deletion but do not fail the whole job. Set to `('*')` to release all holds. |
| `$allow_offline_counterpart` | `'Y'` / `'N'` | `'N'` | When `'Y'`, overrides the default refusal when `zfscheckagainst` is bypassed ([zfsdelsnap](../commands-and-modules/modules.md#zfsdelsnap) `nocheckagainst`, `zfsdelallsnaps`, `zfsmassdelsnaps` ignore-retention, `zfsdelfs`, [zfs-send-receive](../commands-and-modules/modules.md#zfs-send-receive) rollback) and a snapshot's `offsite-*` hold names an offline counterpart pool. Normal `checkagainst`-verified pruning allows offline counterparts automatically when another receipt keeps the chain intact. Run [zfsauditholds](../commands-and-modules/commands.md#zfsauditholds) once the offline pool returns online. |
| `$skipbusy`     | `'Y'` / `'N'` | `'Y'` in [zfsretain](../commands-and-modules/modules.md#zfsretain), `'N'` in direct `delsnap` | When `'Y'`, a `zfs destroy` failure (e.g. snapshot is busy or held) is logged as `WARN` and the script continues. When `'N'`, the failure is fatal. In both cases the [busy resolver](../commands-and-modules/modules.md#zfs-diagnose-busy) runs first: findings are printed, a human-present session is offered a guided remedy, and a resolved holder is retried once |
| `$busyassist`   | `'N'` / unset | unset                                                                                          | When `'N'`, forces [zfs-diagnose-busy](../commands-and-modules/modules.md#zfs-diagnose-busy) into report-only mode everywhere (the automatic default for unattended runs such as cron backups and batch `ssh`). Unset, the guided remedy is offered whenever a terminal or the GUI input-hold panel can answer |
| `$ZFSUTILITIES_HEADLESS` | `'Y'` / unset | unset | When `'Y'`, [zfslockmanager](../commands-and-modules/modules.md#zfslockmanager) never prompts on a lock conflict, even on a terminal: it aborts, or first waits when `$ZFSLOCK_HEADLESS_WAIT_SECONDS` is set. The profile runner sets it for every bash step it invokes. Unset, a conflict prompts whenever stdin is a terminal, which includes jobs run from the GUI |
| `$ZFSLOCK_CALLER` | job name / unset | unset | Job name recorded as `caller` in every dataset lock the process takes ([Lock Caller](lock-manager.md#lock-caller)). The profile runner sets it to the profile name and the GUI job runner to the job's name, for the steps they invoke. Unset, a lock records only its script |

## Dataset and Snapshot Selection

These drive [`zfsbuildfsarray`](../commands-and-modules/modules.md#zfsbuildfsarray),
which is used by virtually every multi-dataset command.

| Variable            | Type          | Purpose                                                                                                                 |
| ------------------- | ------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `$includes`         | array         | Substrings dataset names must contain to be kept. Prefix `=` for exact match. Empty array = keep all                         |
| `$excludes`         | array         | Substrings that cause datasets to be dropped. Prefix `=` for exact match                                                |
| `$startwith`        | string        | Trim datasets from the front until one matches. Prefix `=` for exact match                                              |
| `$endwith`          | string        | Trim datasets from the back after the first match (inclusive). Prefix `=` for exact match                               |
| `$depth`            | integer       | Recursion depth passed to `zfs list -d`. `0` = root only, `""` = unlimited                                              |
| `$bottomup`         | `'Y'` / `'N'` | When `'Y'`, sort the dataset list descending                                                                            |
| `$buildfsarraytype` | string        | Dataset types to include. Default `filesystem,volume`. Any combination of `filesystem`, `volume`, `snapshot`, or `pool` |
| `$sortby`           | string        | ZFS property to sort by. Default `name`; `creation` is the other common choice                                          |

## ZFS Send/Receive

These drive [`zfs-send-receive`](../commands-and-modules/modules.md#zfs-send-receive)
and its wrappers ([`zfsdailybackup`](../commands-and-modules/commands.md#zfsdailybackup), [zfssendoffsite](../commands-and-modules/commands.md#zfssendoffsite), [zfsrestore](../commands-and-modules/commands.md#zfsrestore),
[`zfsfullcopy`](../commands-and-modules/modules.md#zfsfullcopy)).

| Variable                        | Purpose                                                                                                                                                                                                                                                                                                                |
| ------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `$sourcefs`                     | Source dataset (typically a pool or top-level dataset)                                                                                                                                                                                                                                                                 |
| `$destfs`                       | Destination pool or dataset                                                                                                                                                                                                                                                                                            |
| `$sourcefsremovequalifiers`     | Number of leading path components to strip from the source when constructing the destination path                                                                                                                                                                                                                      |
| `$doincrementals`               | `'Y'` = send incrementally from the most recent common snapshot; `'N'` = full send                                                                                                                                                                                                                                     |
| `$dointermediates`              | `'Y'` = include all intermediate snapshots: an incremental send uses `-I`, and a full copy is the two-step transfer (the oldest snapshot, then every snapshot up to the target). `'N'` = skip them: an incremental send uses `-i`, and a full copy is one full stream of the target snapshot. Default `'Y'` |
| `$commsnap_mostrecent`          | `'OLDEST'` = use the oldest snapshot on the source as the incremental base (destination is ignored); otherwise use the most recent common snapshot                                                                                                                                                                                                                     |
| `$preserve_target_holds`        | `'Y'` = before a full copy (`doincrementals='N'`, or `force='Y'`), capture existing holds on the destination and reapply them after the transfer. Implemented in [zfs-send-receive](../commands-and-modules/modules.md#zfs-send-receive), so direct calls get it too; no-op on plain incremental runs and in dry-run mode. Default `'Y'` |
| `$restore_resume`               | `'Y'` = in a destructive full-copy pass (`doincrementals='N'` and `force='Y'`), skip datasets whose destination already holds a GUID-verified snapshot lineage with the source — interrupted restores are caught up incrementally instead of destroyed and re-copied. Default `'N'` (normal backup semantics destroy as before). Set by the GUI/scheduled restore payload |
| `$verify_after_transfer`        | `'Y'` = after each successful receive, compare destination snapshot GUID with source; treat mismatch as fatal                                                                                                                                                                                                          |
| `$property_manifest`            | `'Y'` (default) = after each dataset's transfer completes, capture its locally-set properties into a manifest file on the destination pool (see [property-manifest-lib.sh](../commands-and-modules/modules.md#property-manifest-libsh)) so a restore can replay them; `'N'` skips. Excludes the encryption properties and `volblocksize` (the raw stream carries them); `keylocation` is kept. Manifest failures only WARN — the backup itself is never affected. Restore flows ([`zfsrestore`](../commands-and-modules/commands.md#zfsrestore)) set `'N'` |
| `$receive_encryption`           | `'N'` (default) = receive plainly. `'Y'` = receive the step-1 (initial) full-copy stream as encrypted (`-o encryption=on -o keyformat=raw -o keylocation=$receive_keylocation`) — the destination is created by the receive itself, and encrypted (raw-stream) sources keep their own encryption (raw streams refuse the overrides). Step-2/incremental/resume receives are never touched. Set by the GUI restore payload (the Restore tab's *Receive as encrypted* option) |
| `$receive_keylocation`          | `file://` path to the 32-byte raw key file used when `$receive_encryption='Y'`. Validated at entry: anything other than `file:///<non-empty path>` is FATAL before any transfer runs |
| `$propmanifest_skip_keylocation` | `'Y'` = during property-manifest replay, skip the captured `keylocation` line with a WARN instead of setting it. Set by the GUI restore payload when receiving as encrypted — those datasets wear the restore key, and the source's keylocation would repoint `load-key` at the wrong key file. Default unset/`'N'` replays the keylocation from the property manifest. |
| `$nextsnap`                     | Name of the new snapshot to create before sending. The literal `'notneeded'` tells [zfs-send-receive](../commands-and-modules/modules.md#zfs-send-receive) to look up the most recent existing snapshot on the source instead of creating one (used by [`zfsrestore`](../commands-and-modules/commands.md#zfsrestore)) |
| `$label`                        | Snapshot label (e.g., `dailybackup`, `offsite`) used for matching and for bucket assignment                                                                                                                                                                                                                            |
| `$originlabel` / `$targetlabel` | Override the label used on the source and destination sides independently                                                                                                                                                                                                                                              |
| `$receive_s_option`             | Set to `'s'` to enable resumable receives (`zfs receive -s`)                                                                                                                                                                                                                                                           |
| `$resumablethreshold`           | Size in bytes above which resumable receives are used. Default 50 GB                                                                                                                                                                                                                                                   |
| `$maxcommsnapperiod`            | Maximum age (days) of an acceptable common snapshot. Default `130`                                                                                                                                                                                                                                                     |
| `$transfer_rate_limit`          | Maximum transfer rate enforced by the pacer `lib/pace_stream.py` (e.g. `200M`, `1G`). Leave empty to disable rate limiting. The effective rate is the minimum of this and every per-enclosure cap of the transfer's endpoint pools (see [`enclosure_rate.py`](../commands-and-modules/modules.md#enclosure_ratepy)).                                                                                                                                          |
| `$pvthreshold`                  | Size in bytes above which `pv` progress display is used. Default 300 MB                                                                                                                                                                                                                                                |
| `$space_check_min_buffer`       | Minimum destination free-space buffer (bytes) required before a send. Default 1 GiB; set to `0` for small test pools                                                                                                                                                                                             |
| `$resume_live_receive_wait_seconds` | How long to wait for a receive that is already writing the destination when it refuses a resumed transfer. Read by [zfs-send-receive](../commands-and-modules/modules.md#zfs-send-receive) and [zfs-migrate-send](../commands-and-modules/commands.md#zfs-migrate-send) through [transfer-lib.sh](../commands-and-modules/modules.md#transfer-libsh). Fractional seconds allowed; `0` = do not wait. Default `120` |
| `$resume_live_receive_poll_seconds` | Pause between the checks of that wait. Fractional seconds allowed; must be greater than 0. Default `5`                                                                                                                                                                                                            |

## Retention

Set by [`zfsretain`](../commands-and-modules/modules.md#zfsretain) after
reading a policy via `zfsconfig_get_retention`:

| Variable                     | Type    | Purpose                                                                                                                                                     |
| ---------------------------- | ------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `$bktname[i]`                | string  | Bucket letter (`d`, `w`, `m`, `s`)                                                                                                                          |
| `$bktretain[i]`              | integer | Number of snapshots to keep in that bucket                                                                                                                  |
| `$minage[i]`                 | integer | Minimum age (days) before a snapshot in that bucket is eligible for deletion                                                                                |

## Node Configuration

Sourced from `/etc/zfsutilities/node.conf` (falling back to legacy
`/etc/zfsutilities-node.conf`, then `/etc/two-node.conf`) by `node-lib.sh`
and other scripts. The uppercase
names below are the ones that appear in the config file. After sourcing,
`node-lib.sh` exposes lowercase working copies — `node_mode`, `this_host`,
`storage_host`, `compute_host`, `storage_ip`, `iqn_prefix`,
`expected_iscsi_devices`, and the `pool_target` associative array — and
scripts use the lowercase names.

| Variable       | Purpose                                                                                                                                           |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `NODE_MODE`    | `single-node` or `two-node`                                                                                                                       |
| `THIS_HOST`    | Short hostname of the current node (single-node)                                                                                                  |
| `STORAGE_HOST` | Short hostname of the storage node (two-node). In single-node mode set to `$THIS_HOST`                                                            |
| `COMPUTE_HOST` | Short hostname of the compute node (two-node). In single-node mode set to `$THIS_HOST`                                                            |
| `STORAGE_IP`   | IP address of the storage network interface on the storage node (two-node)                                                                        |
| `IQN_PREFIX`   | iSCSI IQN prefix for targets on the storage node (two-node)                                                                                       |
| `POOL_TARGET`  | Associative array mapping pool name → iSCSI target short name (two-node). See [Data Structures](data-structures.md#pool_target-associative-array) |
| `EXPECTED_ISCSI_DEVICES` | Optional minimum iSCSI device (LUN) count; `rescan-storage` warns below it (two-node). Unset or empty disables the warning              |

## Infrastructure

| Variable                | Set by     | Purpose                                                                                                      |
| ----------------------- | ---------- | ------------------------------------------------------------------------------------------------------------ |
| `$mydir`                | `bashinit` | Directory of the currently-running script. Used by `find_zfsutility_script` and `source_helper` to locate sibling scripts and libraries |
| `$PATHS_LIB`            | `bashinit` | Path of `paths.sh`, resolved on every `bashinit` call and not only the first: a shell that sources `bashinit` again from another installation directory gets that directory's library. A value the environment or the caller supplied is an explicit choice, and is kept |
| `$ZFSCONFIG_PATH`       | caller env | Override the JSON config path (`/var/lib/zfsutilities/config.json` by default). Useful for testing             |
| `$ZFSCONFIG_LEGACY_DIR` | caller env | Directory searched for legacy `zfsretainpol-*` files when the JSON config has no retention data              |
