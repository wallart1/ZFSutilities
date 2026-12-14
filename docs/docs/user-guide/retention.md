# Retention Policies

Retention policies control how long snapshots are kept. Use the zfscleanup command to run an independent snapshot cleanup. The retention policies are applied by[`zfsretain`](../commands-and-modules/modules.md#zfsretain), which is called from [`zfsdailybackup`](../commands-and-modules/commands.md#zfsdailybackup) (and others) and can also be run manually or from the GUI.

## How Retention Works

Pruning happens in three phases:

1. **Offsite same-month pruning** (`@offsite` label only) — keeps only the most
   recent offsite snapshot per month for each dataset.
2. **Same-day pruning** — keeps only the most recent snapshot per day within
   each bucket. Older snapshots from the same day are removed. This applies to
   every bucket (`d`, `w`, `m`, `s`) and ignores snapshots of other labels that
   happen to sit between same-day duplicates; it never merges snapshots from
   different buckets, and it is not subject to `minage`.
3. **Bucket count limits** — for the buckets `d`, `w`, `m`, `s`, keeps only
   the N most recent snapshots as specified in the pool's retention policy. When a bucket overflows, the oldest snapshots are deleted first. The most recent snapshot in each bucket is protected so it can serve as the base for the next incremental backup, unless the bucket is configured with `retain=0`.

Clone snapshots (`c` bucket) are **never touched** by retention.

For the complete algorithm, see the
[`zfsretain` module reference](../commands-and-modules/modules.md#zfsretain).

## Policy Parameters

Each bucket in a retention policy has two parameters:

- **`retain`** — how many snapshots of this bucket are kept in phase 3. When a bucket has
  more than this many snapshots, the oldest snapshots are deleted first. The
  most recent snapshot in each bucket is protected so it can serve as the base
  for the next incremental backup, unless `retain=0`.
- **`minage`** — the minimum age, in days, before a snapshot in this bucket is
  allowed to be deleted in phase 3. It is **not** a maximum age: setting `minage=65` does
  not mean snapshots are deleted after 65 days; it means they cannot be deleted
  until they are at least 65 days old. A snapshot older than `minage` is still
  kept if it is within the `retain` count (or is the most recent snapshot and
  `retain > 0`). With `retain=0` no snapshot is kept by count, and `minage`
  still applies: each snapshot of the bucket is deleted only once it is that
  old.

For example, an offsite (`s`) bucket configured as `retain=4 minage=65` keeps
up to four offsite snapshots and never deletes any of them until it is at
least 65 days old. A snapshot that is 80 days old will be kept if it is one of
the four newest offsite snapshots for that dataset.

## Editing Retention Policies

The easiest way to edit policies is the GUI's **Retention** tab. You can also
edit the JSON config with a text editor if you are comfortable doing so.

### Fresh Install Behavior

On a new installation, the installers create exactly one retention policy — the
`default` policy — and do not install pool-specific sample policies. If you
re-run the installer on a system where you have already added per-pool policies,
those policies are left untouched.

### Example: Default Policy

Typically configured as:

- 3 daily, 2 weekly, 2 monthly

### Example: Offsite Pool Policy

Offsite pools often have fewer copies due to storage constraints:

- 2 offsite (`s` bucket) snapshots

### Special `<offsite>` Policy

If you have more than one offsite-candidate pool (for example, rotated removable
pools such as `z22tb` and `z40tb`), you can create a single retention policy
keyed as `<offsite>` instead of adding a separate policy for each pool. At prune
time, the `<offsite>` entry expands to every offsite-candidate pool that is
currently online, and each online pool is pruned using the same buckets.

The GUI Retention tab's **Prune** pool list shows each online pool by name, with
no `<offsite>` row. Pruning an online offsite-candidate pool automatically
applies the `<offsite>` policy. Scheduled retention profiles and the batch
`profile_runner.py` keep full `<offsite>` support: a profile saved earlier may
still list it, and it expands to the online offsite pools at run time.

This avoids keeping separate per-pool policies for removable pools that are frequently
offline and ensures pruning still runs against whichever offsite pool happens to
be connected.

## Snapshot Buckets

| Bucket | Label   | When created                  |
| ------ | ------- | ----------------------------- |
| `d`    | daily   | Every run of `zfsdailybackup` |
| `w`    | weekly  | Every weekly run              |
| `m`    | monthly | Every monthly run             |
| `s`    | offsite | Every run of `zfssendoffsite` |

## Running Retention Manually (Pruning)

When called directly, `zfsretain` defaults to **dry-run mode** — it reports
what would be deleted without deleting anything. To actually delete, you must
explicitly set `dryrun='N'`.

```bash
# Dry run (default): shows what would be deleted
sudo ./zfsretain fivebays dailybackup

# Live run: actually deletes
export dryrun='N'
sudo -E ./zfsretain fivebays dailybackup
unset dryrun
```

`zfsdailybackup` calls retention via `zfscleanup`, which defaults to live mode.
The dry-run default only applies when calling `zfsretain` directly.

A dry run evaluates the same read-only gates a real run applies before it
deletes anything:

- the counterpart check;
- snapshot holds;
- clone dependents;
- the minimum age.

Three things stay outside the preview:

- lock contention at deletion time;
- destroy failures;
- the confirmation a real run asks for when no fss entry matches a snapshot.

A real run can therefore keep a snapshot that the preview listed for removal.

When `zfscleanup` is invoked without a specific pool, it processes the pools
registered in the JSON config. If the config pool list is empty, it falls back
to all online pools so retention is not silently skipped.

## Held and Busy Snapshots

By default, `zfsretain` sets `$skipbusy='Y'`, meaning if a snapshot has a ZFS
hold (or is otherwise busy) and cannot be deleted, a warning is logged and
pruning continues with the next snapshot.

When a destroy fails, `zfsdelsnap` automatically runs
[`zfs-diagnose-busy`](../commands-and-modules/modules.md#zfs-diagnose-busy)
to check all known causes — holds, clone dependents, mounted snapshots, open
files, active sends/receives, iSCSI LUNs, running workloads, and
NFS/SMB shares — and prints specific guidance for whatever it finds.

If `zfs-diagnose-busy` is missing from the deployment, `zfsdelsnap` logs a
fatal error and exits immediately rather than silently skipping snapshots.

To restore the old fatal behavior (set `$skipbusy='N'`), pass an override:

```bash
./zfsdailybackup "skipbusy='N'"
```

## Safety Checks During Pruning

Before deleting any snapshot, `zfsdelsnap` calls
[`zfscheckagainst`](../commands-and-modules/modules.md#zfscheckagainst) to
verify the snapshot is not the last common snapshot shared with a counterpart
dataset. This prevents losing the ability to do incremental backups.

If the counterpart pool is offline, `zfscheckagainst` uses hold tags to
determine safety. `zfssendoffsite` places a hold named
`offsite-<counterpart_pool>` on each source and destination snapshot it
successfully replicates. These serve as receipts.

For deletion to be safe, the incremental chain must remain intact: there must
be another snapshot that both the source and the destination datasets share. If the
offsite pool is offline and no other snapshot of the source dataset has the appropriate hold tag, deletion is blocked:

```
WARN: Cannot verify counterpart - pool(s) offline: z22tb
Deletion blocked for safety. Bring the counterpart pool(s) online to verify.
```

A counterpart can also be **absent**: its pool is online but the dataset does
not exist. No incremental chain can run through a missing dataset, so an
absent counterpart never blocks deletion. This is the normal verdict for
the property-manifest store, whose snapshots ride the backup chain while
the store itself exists only at the destination; the store's checkagainst
row is flagged for that expected absence. When every matched entry
is absent, the snapshot is safe to delete. An absence that is expected
(the flagged store rows) is recorded at `VERB`; a genuine disappearance —
a source removed by archiving, a destroyed dataset — is reported once per
run at `INFO`.

If no fss entry matches a snapshot at all, deletion needs a person's answer:
an interactive run asks for confirmation, while a scheduled or GUI prune
keeps the snapshot. The warning that explains this logs once per dataset
per run, not once per snapshot.

When deleting a snapshot that carries an `offsite-<counterpart_pool>` hold
(`releaseholds='Y'`), `zfsdelsnap` also synchronizes the counterpart snapshot's
reciprocal hold:

- When the counterpart pool is **online**, `zfsdelsnap` releases
  `offsite-<local_pool>` on the counterpart snapshot once local destruction
  succeeds.
- When the counterpart pool is **offline** during normal retention pruning,
  `zfscheckagainst` has already verified that another receipt protects the
  incremental chain, so deletion proceeds and logs an `INFO` note reminding
  you to run [`zfsauditholds`](../commands-and-modules/commands.md#zfsauditholds)
  after importing the offline pool.
- When `zfscheckagainst` is **bypassed** (ignore-retention mode,
  `zfsdelallsnaps`, `zfsdelfs`, or `delsnap ... nocheckagainst`), an offline
  counterpart pool refuses deletion (exit code 6) unless
  `allow_offline_counterpart='Y'` is set.

For the full safety-check algorithm, see the
[`zfscheckagainst` module reference](../commands-and-modules/modules.md#zfscheckagainst).

## Verbose Retention Decisions

The Retention tab's **Prune Snapshots** section has an optional checkbox:

> **Verbose retention decisions (logs why each snapshot is kept)**

When enabled, each normal prune run (i.e. when **Ignore retention policies** is
*not* checked) emits `VERB:`-level messages explaining why individual snapshots
were **not** selected for deletion. This toggle has no effect when **Ignore
retention policies** is checked, because ignore mode does not evaluate retention
policies. Examples include:

- `Keeping pool/fs@dailybackup-...-d — bucket 'd' count (2) is within retention limit (3).`
- `Keeping pool/fs@dailybackup-...-d — most recent snapshot in bucket 'd' is protected as incremental base.`
- `Keeping pool/fs@weeklybackup-...-w — label 'weeklybackup' does not match target label 'dailybackup'.`
- `Keeping pool/fs@offsite-...-s — most recent offsite snapshot for 2026-May (replaces pool/fs@offsite-...-s).`

These messages are filtered by the GUI log viewer unless the viewer's message
level is set to **VERB** or lower. The checkbox is off by default so normal
prune runs stay quiet. It only affects GUI-initiated prune operations; headless
runs of `zfscleanup` can opt in by setting `retain_verb='Y'`:

```bash
export retain_verb='Y'
sudo -E ./zfscleanup fivebays '' dailybackup
```

## Advanced Prune Options

The Retention tab provides an **Advanced Prune Options** card for fine-tuning
what the **Prune** button deletes. The card is built around the **Ignore
retention policies** toggle at the top:

- **Unchecked** (default) — **Prune** runs `zfscleanup` for each selected pool
  and applies the configured retention policies. Only the **Release Holds**
  setting from the card is used in this mode.
- **Checked** — **Prune** instead runs `zfsmassdelsnaps` and deletes every
  matching snapshot regardless of retention counts, restricted by the **Mass
  Delete Filters** frame below the toggle.

A caption under the toggle restates this, and the filter fields are greyed out
while the toggle is unchecked, so the card explains itself without this manual.

!!! warning "Ignore retention policies can break incremental chains"
    When **Ignore retention policies** is enabled, snapshots are deleted without
    consulting `zfscheckagainst`. This can remove the last common snapshot shared
    with an offsite or backup pool and break future incremental backups. Use this
    mode only when you are certain the snapshots are no longer needed.

### Mass Delete Filters frame

The red **Mass Delete Filters - Danger Zone** frame contains the filter fields
used by the ignore-retention prune:

| Field             | Purpose                                                                              |
| ----------------- | ------------------------------------------------------------------------------------ |
| **Includes**      | Space-separated dataset name substrings to include                                   |
| **Excludes**      | Space-separated dataset name substrings to exclude                                   |
| **Start With**    | Skip datasets until this substring is seen                                           |
| **End With**      | Stop processing datasets after this substring                                        |
| **Snapshot Has**  | Only consider snapshots whose full name contains this substring                      |
| **Release Holds** | Release ZFS holds before deleting; applies in both normal and ignore-retention prune |

These fields have no effect on a normal (respect-policies) prune except
**Release Holds**.

### Modes

- **Respect retention policies** (default) — **Prune** runs `zfscleanup` for
  each selected pool, using the configured retention policies. Dry Run shows the
  candidates that `zfscleanup` would remove.
- **Ignore retention policies** — **Prune** lists every matching snapshot and
  deletes them after confirmation, bypassing retention counts, `minage`, and
  `zfscheckagainst`. This is the fastest way to free space, but it is also the
  most destructive.

Before either mode deletes anything, the candidate list is followed by an
**estimated disk space** message. The estimate is the sum of each snapshot's
`used` property (space unique to that snapshot). If **Release Holds** is enabled,
holds are released automatically without an additional confirmation per snapshot.

### Command-line equivalent

When **Ignore retention policies** is checked, the GUI invokes
[`zfsmassdelsnaps`](../commands-and-modules/commands.md#zfsmassdelsnaps):

```bash
# Ignore retention policies and delete all matching dailybackup snapshots
export snapshot_label="dailybackup" ignore_retention_policies="Y"
sudo -E ./zfsmassdelsnaps fivebays
```

## Default Retention Policy File

The repository ships a legacy-style default retention policy in
`share/retention/zfsretainpol-default` (also copied to `bin/zfsretainpol-default`
for deployment). It defines the `default` retention policy used when the JSON
config does not yet contain a `retention` section:

| Bucket | Name | Retain | Min age (days) | Purpose           |
| ------ | ---- | ------ | -------------- | ----------------- |
| 0      | `d`  | 3      | 0              | Daily snapshots   |
| 1      | `w`  | 2      | 0              | Weekly snapshots  |
| 2      | `m`  | 2      | 0              | Monthly snapshots |
| 3      | `s`  | 4      | 65             | Offsite snapshots |

On a fresh install, `install-single-node` and `install-two-node` import this
policy into `/var/lib/zfsutilities/config.json` as the `default` retention
policy. Per-pool policies can be added later in the GUI Retention tab.
