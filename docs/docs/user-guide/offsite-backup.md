# Offsite Backup

[`zfssendoffsite`](../commands-and-modules/commands.md#zfssendoffsite) copies
datasets to a removable pool that can be taken off-site for disaster recovery.

Like `zfsdailybackup`, this script is intended as a template. Review and
customize it to match your pools and offsite targets, or use the GUI's Offsite
tab to configure the equivalent workflow.

## Running the Offsite Backup

1. Import the offsite pool:
   
   ```bash
   sudo zpool import <pool>
   ```

2. Run the offsite backup:
   
   ```bash
   sudo zfssendoffsite
   ```
   
   Offsite backups are not globally serialized with daily backups or restores.
   Multiple operations can run concurrently when they operate on disjoint
   dataset trees; per-dataset locks still prevent collisions on the same datasets although some operations may be delayed or terminated.

3. Export and remove the pool:
   
   ```bash
   sudo zpool export <pool>
   ```

## What Gets Copied

The backup chain (for example):

```
temp ──────────────────────────────────────→ <offsite>
                                               ▲
threeamigos/proxmox ──→ fivebays ──────────────┘
                         ▲
NVME1 ───────────────────┘
```

| Step | Source        | Destination | Notes                                          |
| ---- | ------------- | ----------- | ---------------------------------------------- |
| 1    | `temp`        | `<offsite>` | Excludes `temp/temp`                           |
| 2    | `threeamigos` | `fivebays`  | `proxmox` subtree only                         |
| 3    | `NVME1`       | `fivebays`  | All datasets                                   |
| 4    | `fivebays`    | `<offsite>` | `threeamigos/proxmox`, `NVME1/proxmox`, and their `zfsutilities-manifests` datasets |

The `<offsite>` token is replaced at run time with the first online offsite
pool marked as an offsite candidate in the pool registry.  When the
destination is just `<offsite>`, the source dataset tree is appended under that pool. For example, 

- `temp`→`<offsite>` becomes `temp`→`z22tb/temp` and 

- `fivebays`→`<offsite>` becomes `fivebays`→`z22tb/fivebays`

The offsite copies are data-only streams (`zfs send -cw`), just like the
daily backup: snapshot data and encryption travel, dataset settings do not.
The dataset settings travel separately, as [property
manifests](restore.md#what-a-restore-preserves): steps 2 and 3 capture them
on `fivebays`, and step 4 carries the manifest datasets onward to the
offsite pool as ordinary datasets (it copies copies, which hold no local
properties, so it captures nothing itself).  A restore from the offsite
pool finds the traveled manifests and replays them.
See [What a Restore Preserves](restore.md#what-a-restore-preserves) for
details.

### Scope alignment with daily backup

An offsite step must snapshot the same source tree that the daily backup sends
to the same destination.  If the offsite job snapshots only `NVME1/proxmox`
while the daily backup sends all of `NVME1` to `fivebays`, the destination
`fivebays/NVME1` receives `@offsite` snapshots that the source lacks.  The next
daily backup must roll those `@offsite` snapshots back, which is logged as a
"scope mismatch" warning.

This is also the key to running daily and offsite backups concurrently.  When
scopes are aligned, both jobs create `@offsite` and `@dailybackup` snapshots on
the same source datasets, so the common snapshot (identified by GUID) is always the
newest snapshot on the destination and no rollback is needed.  Per-dataset
locks in `zfs-send-receive` serialize access to shared datasets, so the two
jobs take turns on overlapping datasets rather than corrupting snapshot
histories.

Configure the offsite source and includes to match the daily backup source, or
narrow the daily backup to the same subtree as the offsite backups.

## Snapshot Label and Holds

Offsite snapshots use the label `offsite` and bucket `s`
(e.g., `@offsite-2026-02-21T15:00Z-s`).

Holds named `offsite-<counterpart_pool>` are placed on both source and
destination snapshots to prevent accidental deletion. These holds also act as
**receipts** that help retention safety checks work while an offsite pool is
offline (see [Hold Tags as Receipts](#hold-tags-as-receipts)).

## Skipping Steps

```bash
sudo ./zfssendoffsite "step1='N'"
sudo ./zfssendoffsite "step2='N'; step3='N'"
```

See the [`zfssendoffsite` command reference](../commands-and-modules/commands.md#zfssendoffsite)
for the full list of step flags.

## Dry Run

To simulate the offsite backup without making changes:

```bash
sudo ./zfssendoffsite "dryrun='Y'"
```

In dry-run mode, the script logs what it would send but does not create
snapshots, transfer data, or apply holds. The Python/profile layer and the
bash `zfssendoffsite` script both skip the holds in a dry run.

## Interrupted Transfers

A large offsite step can be interrupted: a cancelled run, a lost connection,
or a destination pool that filled up. ZFS keeps what it received and records a
resume token on the destination dataset. The next run reads that token and
continues the transfer from where it stopped, instead of sending the whole
dataset again.

Sometimes the next run finds that an earlier receive is **still running** on
that dataset, for example a receive that a cancelled run left behind. ZFS
refuses to start a second receive on the same dataset, and the session log
shows:

```
WARN: Resume of <dataset> refused; a receive is still running (pid 1234 (2h18m): zfs receive -s -u <dataset>).
INFO: Waiting up to 120s for it to finish.
```

The warning names the receive's process, its running time, and its command
line, so a receive that should not be running can be recognized and stopped.

What happens next:

- The run waits up to two minutes for the earlier receive to end. When it ends
  in time, the dataset is processed again and the transfer resumes.
- When the receive is still running after the wait, the log shows
  `WARN: Skipping <dataset>; a receive is still running`. The run goes on with
  the remaining datasets and steps, and the next run resumes that dataset from
  its token.
- A dataset is never discarded while a receive is running on it, so no
  received data is lost.

A skipped dataset keeps its source snapshot, but the offsite pool has no
matching snapshot yet. Run the offsite backup again once the earlier receive
has ended, and the dataset finishes.

## Pause Scrubs During Send/Receive

The Offsite tab in the GUI has an option to **pause scrubs on the source and destination
pools while each offsite step is running**. This reduces I/O contention during
the offsite copy and resumes scrubs automatically when the step finishes.

- Enable it in the Offsite tab → **Advanced** →
  **Pause scrubs on source/destination pools during each step**.
- Only the pools used by the current step are paused.
- Pools whose scrub has already finished or that are not online are ignored and scrubs are not paused or resumed.
- In dry-run mode the option logs what it would pause/resume but does not
  change scrub state.
- When a step finishes, ZFSutilities attempts to resume any scrub it paused. If
  the scrub was already resumed by another process or finished on its own, the
  session log records that fact instead of silently doing nothing.

## Hold Tags as Receipts

When `zfssendoffsite` copies a snapshot, it places a hold on both the source
and destination snapshots. The hold tag encodes the counterpart pool:

| Snapshot location          | Hold tag           | Meaning                    |
| -------------------------- | ------------------ | -------------------------- |
| `fivebays/...@offsite-...` | `offsite-z22tb`    | z22tb has this snapshot    |
| `z22tb/...@offsite-...`    | `offsite-fivebays` | fivebays has this snapshot |

These holds serve as **receipts** — proof that the counterpart pool has the
snapshot. This is critical for safe retention when offsite pools are offline.

When an offsite pool is offline, retention cannot confirm a common snapshot by
checking the pool directly. Instead, it looks for another `@offsite` snapshot on
the same source dataset that carries the hold tag `offsite-<counterpart_pool>`.
If such a snapshot exists, the counterpart received it too, so the current
snapshot is safe to delete. If no such hold exists, deletion is blocked until
the offsite pool comes back online.

A hold is applied only when both pools have the snapshot. A dataset that a
run skipped or [set aside](#interrupted-transfers) keeps its source snapshot
but gets no hold, so the receipt never claims a copy that is missing.

### Keeping Holds Truthful on Deletion

When you delete a snapshot that carries an `offsite-<counterpart_pool>` hold,
ZFSutilities keeps the counterpart pool's receipt in sync:

- **Counterpart pool online:** after the local snapshot is destroyed,
  ZFSutilities releases the reciprocal `offsite-<local_pool>` hold on the
  counterpart snapshot. If destruction fails, the counterpart hold stays
  untouched.
- **Counterpart pool offline during normal retention pruning:**
  [`zfscheckagainst`](../commands-and-modules/modules.md#zfscheckagainst)
  already verifies that another snapshot carries the offline pool's receipt so
  the incremental chain stays intact. Deletion proceeds and logs an `INFO`
  note that the reciprocal hold on the offline pool can be reconciled with
  [`zfsauditholds`](../commands-and-modules/commands.md#zfsauditholds) once
  the pool returns online.
- **Counterpart pool offline when `zfscheckagainst` is bypassed**
  (`nocheckagainst`, `zfsdelallsnaps`, `zfsmassdelsnaps` ignore-retention
  mode, `zfsdelfs`, `zfs-send-receive` rollbacks, or the GUI Datasets tab's
  **Delete**): nothing verified that another common snapshot remains, so
  ZFSutilities refuses deletion by default unless overridden:
  - CLI / scripts: set `allow_offline_counterpart='Y'` (for example via
    `overrides`, or pass `allowoffline` as the fifth argument to `delsnap`).
  - GUI Retention tab (ignore-retention mode): set
    **allow_offline_counterpart** to `Y` in **Advanced Prune Options**.
  - GUI Datasets tab: confirm the offline-counterpart override dialog
    (**Delete Anyway (Override)**).

Whenever an `offsite-*` snapshot is deleted while its counterpart pool is
offline, run
[`zfsauditholds`](../commands-and-modules/commands.md#zfsauditholds) (or the
Offsite tab's **Audit Holds** button) once that pool comes back online to
clear any stale reciprocal holds.

### Auditing and Repairing Offsite Holds

Use [`zfsauditholds`](../commands-and-modules/commands.md#zfsauditholds) — or
click **Audit Holds** on the GUI's **Offsite** tab — to verify that every
`offsite-*` hold across online pools matches reality:

- **Missing holds:** both pools in an `offsite` checkagainst relationship are
  online and hold the same `@offsite-*` snapshot, but the `offsite-<counterpart>`
  hold is absent.
- **Stale holds:** a snapshot carries `offsite-<pool>`, that pool is online,
  and the counterpart snapshot is truly absent (or has a different GUID).
- **Offline pools:** holds pointing at an offline pool cannot be verified, so
  the audit skips them and lists those pools in its summary rather than
  removing valid receipts.

```bash
# Read-only audit (exits 0 if clean, 1 if findings exist)
sudo zfsauditholds

# Audit and repair interactively (prompts before changing holds)
sudo zfsauditholds --fix
```

For the full algorithm, see the
[`zfscheckagainst` module reference](../commands-and-modules/modules.md#zfscheckagainst)
and [`zfsauditholds`](../commands-and-modules/modules.md#zfsauditholds).

## Cleaning Up Old Offsite Snapshots

### Automated: [`zfsoffsiteretain`](../commands-and-modules/commands.md#zfsoffsiteretain)

The recommended way to prune offsite snapshots:

```bash
sudo ./zfsoffsiteretain
```

This discovers all online pools that contain `@offsite` snapshots and runs
retention against each one using that pool's retention policy (`s` bucket
counts). The same safety checks apply as when pruning from the GUI.

### GUI: Retention Tab

Use the **Retention** tab in the GUI to prune `@offsite` snapshots. Select the
pool whose retention policy you want to apply and click **Prune**. This runs the
retention policy against all filesystems and volumes on that pool.

- Dry-run mode is respected if the **Dry Run** toggle is active.
- The **Prune** button is disabled while a retention job is running.

### Manual: [`zfscleanup`](../commands-and-modules/commands.md#zfscleanup)

You can also prune offsite snapshots per-pool manually:

```bash
sudo ./zfscleanup '<poolname>' '' 'offsite'
```

This removes `offsite`-labeled snapshots beyond the retention count for that
pool's policy. The same safety checks apply.

All three routes prune the `zfsutilities-manifests` datasets in lockstep with
the data: the stores snapshot themselves under the same generation snapnames,
so the ordinary label-based walk treats them like any other dataset — no
separate retention policy is needed.
