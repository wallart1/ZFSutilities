# Concepts and Terminology

This page introduces the ZFS concepts and project-specific terminology you
need to operate ZFS Utilities effectively. If you are already familiar with
ZFS, skim the headings and focus on the project-specific sections.

---

## ZFS Data Model

### Pools

A **pool** (`zpool`) is a storage unit built from one or more physical drives.
It manages the raw storage and provides redundancy (mirroring, RAID-Z) if
multiple drives are present. All data in ZFS lives inside a pool.

This documentation uses the following pools as examples:

| Pool          | Role                           | Typical redundancy |
| ------------- | ------------------------------ | ------------------ |
| `NVME1`       | Primary fast storage           | Single NVMe drive  |
| `threeamigos` | Primary storage — applications | 5-drive RAID-Z2    |
| `fivebays`    | Local backup destination       | 5-drive RAID-Z2    |
| `temp`        | Miscellaneous / staging        | 2-drive stripe     |
| `z22tb`       | Offsite backup (removable)     | 2-drive stripe     |

### Datasets

A **dataset** is a named filesystem that lives inside a pool. Datasets are
arranged in a tree rooted at the pool:

```
threeamigos
├── data
│   ├── dataset-a
│   ├── dataset-b
│   └── dataset-c
└── archive
```

A dataset's full name is its path from the pool root, separated by `/` (no leading slash):

```
threeamigos/data/dataset-a
```

Datasets can be nested to any depth. Each dataset has its own properties
(quota, compression, mountpoint, etc.) and can be snapshotted independently.

### Dataset Types

ZFS provides several dataset types:

| Type              | Description                                                                                                                                                        | Typical use                                                   |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------- |
| **Filesystem**    | A mounted directory tree with files and subdirectories. This is the default dataset type.                                                                          | General data storage, application data, user home directories |
| **Volume (zvol)** | A block device rather than a filesystem. Colloquially called a **zvol** (from "ZFS volume"). It is not mounted; instead it appears as a device under `/dev/zvol/`. | VM disk images, swap space, iSCSI LUN backstores              |
| **Snapshot**      | A read-only, point-in-time copy of a filesystem or volume. See [Snapshots](#snapshots) below.                                                                      | Backup base, clone origin, rollback target                    |
| **Clone**         | A writable dataset created from a snapshot. Initially shares all blocks with its source; diverges as writes occur. See [ZFS Clones](#zfs-clones) below.            | Rapid VM provisioning from a template, test environments      |

A **zvol** is the term the ZFS community uses for a ZFS volume. In this
documentation, "zvol" and "volume" are used interchangeably.

### Backup Datasets in ZFS Utilities

When a dataset is copied to another pool, the destination pool name is
prepended to the source dataset's full name. For example, `threeamigos/data`
becomes `fivebays/threeamigos/data` when copied to the `fivebays` pool. As
datasets are copied through multiple tiers, the leading pool names stack up.

Restoring conventionally strips those leading qualifiers back off, so the
dataset returns to its original location. The original name is not required,
though. The GUI's Restore tab computes the conventional destination with
**Auto-determine destination**, and it also accepts any typed destination.
A destination that does not end with the source's own path restores the
dataset under the new name (a rename). See
[Where a Restore Lands](restore.md#where-a-restore-lands).

### Snapshots

A **ZFS snapshot** is a read-only, point-in-time copy of a dataset. Snapshots:

- Are created instantly (they are copy-on-write references, not full copies)
- Consume no extra space at creation — storage is only used as the live
  dataset diverges from the snapshot
- Are named with an `@` separator appended to the dataset name:

```
threeamigos/data@dailybackup-2026-02-21T07:00Z-d
```

Snapshots can be listed with:

```bash
zfs list -t snapshot -r threeamigos/data
```

---

## Snapshot Naming Convention

This project uses a structured naming format for all snapshots:

```
@<label>-<yyyy-mm-dd>T<hh:mm>Z-<bucket>
```

| Component    | Example       | Meaning                                                                                           |
| ------------ | ------------- | ------------------------------------------------------------------------------------------------- |
| `label`      | `dailybackup` | User-defined purpose for the snapshot. Reserved labels are `dailybackup`, `offsite`, and `clone`. |
| `yyyy-mm-dd` | `2026-02-21`  | Date when the ZFSutilities job was run.                                                           |
| `T<hh:mm>`   | `T07:00`      | Time when the ZFSutilities job was run. This may differ from the ZFS dataset creation time.       |
| `Z`          | `Z`           | The timestamp is UTC ("Zulu").                                                                    |
| `bucket`     | `d`           | Retention bucket (see below).                                                                     |

**Full example:** `@dailybackup-2026-02-21T07:00Z-d`

The name's timestamp is UTC so the same run produces the same name on hosts
in any timezone — a requirement for two-node operations, where the compute
and storage nodes may sit in different zones. The `Z` suffix is also a
legality matter: `+` is not allowed in ZFS snapshot names, so the
`+HH:MM` offsets ISO timestamps would emit east of UTC cannot be used.

Snapshots created by earlier releases carry a local UTC offset instead
(`@dailybackup-2026-02-21T02:00-05:00-d`). Both forms are valid and every
consumer parses both; a mixed population of old- and new-format names on
one pool is expected for years. Nothing ever renames an existing snapshot —
destroying and recreating one to change its name would lose its identity.

The GUI stays on your local clock: the Creation column and the Schedule page
show local times, and UTC appears only where it changes an outcome (the
snapshot name itself, and the Schedule page's bucket/edge indicators
described in the GTK GUI guide).

You can use custom labels for snapshots you create manually. Custom labels are
generally ignored by automated retention and backup scripts, with the exception
that deleting a dataset also deletes all of its snapshots, including custom
ones. Custom labels are not fully tested in all workflows.

### Retention Buckets

The trailing letter groups snapshots for retention purposes:

| Bucket | Label       | Kept by                                                                         |
| ------ | ----------- | ------------------------------------------------------------------------------- |
| `d`    | dailybackup | Daily backup                                                                    |
| `w`    | dailybackup | When a daily backup's UTC instant falls on a Sunday<br/>Overrides "d"           |
| `m`    | dailybackup | When a daily backup's UTC instant falls on the first day of a month<br/>Overrides "d" and "w" |
| `s`    | offsite     | Set by offsite backup scripts when creating an offsite backup                   |
| `c`    | clone       | Set when creating a ZFS clone. Not subject to retention policies.               |

The bucket letter follows the UTC instant encoded in the name — one clock.
For runs scheduled within the offset hours around local midnight, that can
differ from the local calendar day: a Saturday 23:30 America/New_York run is
already Sunday UTC, so its snapshot is dated Sunday and lands in the
weekly bucket. Daytime runs (for example 06:00 local) are unaffected.

### How Retention Works

Retention policies are **per-pool**. Every pool has its own list of buckets,
plus a `default` policy that is used when a pool has no explicit entry.

For each bucket, two numbers control pruning:

- **Retain Count** — how many snapshots to keep. When a bucket grows larger
  than this number, older snapshots become candidates for deletion.
- **Min Age (days)** — the minimum age a snapshot must reach before it can be
  pruned, even if the bucket is over its Retain Count. `0` means no minimum age.

ZFS Utilities prunes in three phases: offsite same-month deduplication
(`@offsite` only), same-day deduplication within each bucket, and bucket-count
enforcement. The most recent snapshot in each bucket is protected so it can
serve as the base for the next incremental backup. Clone snapshots (`c` bucket)
are never touched.

For the complete pruning algorithm, see
[Retention Policies](retention.md) and the
[`zfsretain` module reference](../commands-and-modules/modules.md#zfsretain).

---

## ZFS Send and Receive

ZFS send/receive is the mechanism used to copy datasets.

### Full Copy

A **full copy** transfers an entire dataset from scratch, using a single
snapshot as the source. In ZFSutilities, the destination dataset is destroyed
and recreated.

ZFSutilities does a full copy when:

- No common snapshot exists between source and destination, preventing incremental copies
- Restoring a dataset from a backup

### Incremental Copy

An **incremental copy** transfers only the data that changed between two
snapshots — a `from` snapshot and a later `to` snapshot. This is usually much
faster than a full copy.

Incremental copies require a **common snapshot**: a snapshot that exists on
both source and destination with the same GUID. If no common snapshot is found,
the incremental fails and a full copy must be performed instead.

### Intermediate Snapshots

When copying incrementally, ZFSutilities can transfer all snapshots between
the common one and a later one. This is called **intermediate snapshot** mode.
It ensures the destination has a complete snapshot history, not just the most
recent state.

The setting is `dointermediates`. With `'Y'`, an incremental send carries
them, and a full copy carries every snapshot up to the target. With `'N'`, an
incremental send carries only the latest snapshot, and a full copy sends only
the latest snapshot as one full stream.

### The Two-Step Restore

ZFSutilities restores a dataset by performing:

1. **Full copy** from the oldest available snapshot
2. **Incremental copy** with intermediates to bring the destination up to date

[`zfs-send-receive`](../commands-and-modules/modules.md#zfs-send-receive) performs
both steps automatically whenever a full copy is requested with
`dointermediates='Y'` — the engine's default, and the value the restore scripts
set. With `dointermediates='N'`, a full copy sends only the target snapshot.
[`zfsrestore`](../commands-and-modules/commands.md#zfsrestore) and [`zfsfullcopy`](../commands-and-modules/modules.md#zfsfullcopy) make a single call to `zfs-send-receive` with the appropriate full-copy parameters. For the internal details, see the
[Architecture - Restore Flow](../developer-guide/architecture.md#restore-flow).

### Transfer Rate Limits and Enclosure Caps

Two kinds of rate limits can govern one transfer, and **the lower always
wins**:

- A **per-activity rate limit** — the transfer rate limit of a backup step
  (`transfer_rate_limit`), the prompted archive/restore rate, or a
  Migrate Pool rate. It applies to that one operation.
- A **per-enclosure cap** (`max_rate` in the config's `enclosures`
  section; see
  [data structures](../developer-guide/data-structures.md#enclosures-object))
  — a ceiling for every streamed transfer that touches the enclosure's
  pool on the source *or* the destination side. An enclosure may hold
  disks of several pools and a pool may span several enclosures, so a
  transfer runs at the minimum of its own limit and every cap of every
  enclosure it touches.

Every streaming operation consults both: send/receive backup steps and
resume-token continuations, Migrate Pool copies (including the
sever-vm-clone transfers that drive the same engine, which historically
ran unlimited), archive-vm / unarchive-vm device copies, raw
send/receives, and hash verification passes, clone-vm full-copy clones,
`zfsrestoresendstream` restores, and `zfsreadthru` forensic read-throughs.
An enclosure cap applies even when the operation itself has no rate
configured. With no cap configured, every transfer behaves exactly as it
did before caps existed.

Backup pull steps (rsync) follow the same rule. A pull consults the caps of
the pools its local endpoints sit on — the destination of a pull, the source
of a push — and the pacer enforces the result inside rsync's connection, in
both directions. See
[Daily Backup — Rate Limiting Pull Steps](daily-backup.md#rate-limiting-pull-steps).

Known limitations:

- **ZFSutilities does not have a way to control the absolute I/O rate to any
  device.** These limits control only the rate at which ZFSutilities scripts
  issue I/Os at the program level.
- **An rsync step between two other hosts is not paced.** When both endpoints
  sit on remote hosts, this host only starts rsync on the source host and
  carries none of the data. rsync's own `--bwlimit` applies there. That
  limiter keeps an average rate with block-sized writes, so short bursts
  above the limit can occur, and it cannot pace below 1 KiB/s. The session log
  names such a step.
- **Scrubs, resilvers, and destroys are monitored only.** Their I/O is
  kernel-driven on OpenZFS and cannot be throttled from userland; scrubs
  keep their `ionice -c3` idle-class priority and the pause controls. The
  Performance tab is where enclosure I/O from these operations is visible.
- **Caps apply on the node that streams the data.** A cap discovered on the
  storage host governs transfers executing there; a transfer streaming on
  another node consults that node's enclosures.
- **Fail-open.** If the enclosure scan or the config read fails at
  transfer time, the transfer is never blocked: it runs at its own rate
  limit (or unlimited) and a loud `WARN: Enclosure rate resolution
  failed` names the reason.
- **An HBA presenting disks over SATA looks like one eSATA enclosure.**
  Grouping is by PCI controller; disks behind the same controller card
  (not the motherboard's internal ports) form one group together.

`zfsresume` validates or discards receive resume tokens only — it runs no
transfer pipeline, so it has no pacing; the actual resumed transfer is
performed (and paced) by the send/receive engines above.

---

## The Backup Chain

Data flows through backup tiers. For example:

```
  Primary                    Local backup      Offsite
  threeamigos/data     ──┐
  NVME1                  ├──→  fivebays  ───→  z22tb
                         ┘               ───→  z40tb
  temp                   |──────────────────→  z22tb
  temp                   |──────────────────→  z40tb
```

| Tier         | Pools                | Updated by              | Frequency         |
| ------------ | -------------------- | ----------------------- | ----------------- |
| Primary      | `threeamigos, NVME1` | Applications, workloads | Continuously      |
| Primary      | `temp`               | Various                 | As needed         |
| Local backup | `fivebays`           | Daily backup            | Daily             |
| Offsite      | `z22tb`, `z40tb`     | Offsite backup          | Manually, rotated |

The offsite pools are manually **rotated**: one is kept offsite while the other
is connected for an update run, then swapped. This maintains two independent
offsite copies at different points in time.

Because each tier serves as a true backup of the previous tier, the same
snapshots should exist in all tiers. ZFS Utilities can drop non-offsite
snapshots from the offsite tier, but adding extra snapshots to a destination
tier is not supported and may cause failures.

---

## Holds

A **hold** is a special tag applied to a ZFS snapshot that prevents it from
being deleted. ZFSutilities uses holds to protect offsite snapshots from
accidental deletion until their pools have been successfully rotated back from
offsite storage.

List holds on a snapshot:

```bash
zfs holds pool/dataset@snapshot
```

Release a hold (not recommended; allow ZFSutilities to do this for you):

```bash
zfs release <holdname> pool/dataset@snapshot
```

---

## ZFS Clones

### What Is a ZFS Clone?

A **ZFS clone** is a writable dataset created from a snapshot of another
dataset. Like a snapshot, a clone is instantaneous and initially consumes no
extra storage — it shares all blocks with its source. As the clone diverges
(because it receives writes), only the new and changed blocks consume
additional space. This is called **copy-on-write (COW)**.

Clones are used to create new writable datasets rapidly and space-efficiently
from a template snapshot.

```
source-dataset
    ├── @clone-2026-03-04T10:00-05:00-c   (clone origin snapshot, legacy name)
    │       └── clone-a   (clone — new dataset)
    └── @clone-2026-03-05T15:00Z-c        (another clone origin snapshot)
            └── clone-b   (another new dataset)
```

### Clone Origin Snapshot

When a clone is created, a snapshot of the source dataset is taken and named
with the label `clone` and bucket `c`:

```
@clone-<yyyy-mm-dd>T<hh:mm>Z-c
```

This snapshot is the **clone origin** — it is the point in time when the clone
was created. ZFS prevents deletion while any clone created from it still
exists. ZFSutilities ignores `@clone-...-c` snapshots during retention; an
origin snapshot becomes deletable only after every dependent clone has been
destroyed or severed from it (see [Severing a Clone](#severing-a-clone)).

### Clone Dependencies

ZFS tracks the relationship between a clone and its origin snapshot. You can
inspect these relationships with:

```bash
# See what a clone was created from:
zfs get origin pool/dataset/clone-a

# See what clones depend on a snapshot:
zfs list -t snapshot -o name,clones -r pool/dataset/source-dataset
```

A snapshot that has clone dependents **cannot be destroyed** until those
dependents are removed or severed from it (see
[Severing a Clone](#severing-a-clone)). `zfsdelfs` detects this condition and
aborts before touching anything, with a clear error message.

If a destroy fails for any reason — clone dependents, holds, open files,
active sends/receives, iSCSI LUNs, running workloads, or shares —
[`zfs-diagnose-busy`](../commands-and-modules/modules.md#zfs-diagnose-busy) is
automatically invoked to report the specific cause and suggest the fix.

### Clones and Backup/Restore

Clones are backed up as regular datasets. Each clone is sent independently,
and at the destination it becomes a normal dataset containing the clone's full
state. It is **not** received as a clone.

This is correct because a clone's own snapshots are in the clone's dataset
lineage, not the origin's. ZFS cannot receive a clone's incremental snapshots
into a clone relationship because the snapshot histories diverge.

**Space implication:** If both the dataset and its clones are backed up, the
shared blocks exist twice on the backup pool. This is the cost of making each
dataset independently restorable.

**Restore behavior:** Restoring a clone produces a regular dataset. It contains
all data and is fully functional, but it no longer shares blocks with its
former origin. This is expected.

**Do not skip clones from backup.** Clones are writable datasets with their own
unique data; excluding them causes data loss. Only exclude transient test
clones you genuinely don't need to back up.

For the module-level details, see
[`zfs-send-receive`](../commands-and-modules/modules.md#zfs-send-receive).

### Severing a Clone

Over time, you may want to destroy the original dataset, or simply reclaim the
space its snapshots hold. You cannot do either while clones still depend on
its snapshots. The ZFS command that looks like the answer, `zfs promote`, does
not sever anything:

**`zfs promote`** inverts the parent-child relationship between a clone and
its origin rather than severing it. After promotion the pair stays entangled:

- The clone-origin snapshot survives — it merely moves from the original
  dataset to the promoted clone.
- Any other clones that happen to share the same origin snapshot re-parent
  automatically onto the promoted clone.
- The space the origin snapshot pins stays allocated for as long as any
  dataset still references it.

ZFSutilities severs a clone by **full copy** instead. `sever-vm-clone`
replicates each of a VM's clone zvols into a fresh zvol with no origin, then
swaps the fresh copy in under the original name — so Proxmox VM configurations
and iSCSI references keep working unchanged. After the swap the old clone zvol
is destroyed and the origin snapshot becomes deletable; its space is released
only at that point, never before. `sever-vm-clone` re-checks every origin
snapshot after the cutover and offers to destroy the ones that are no longer
cloned and no longer held (typed confirmation); snapshots that are still
cloned or held are only reported.

The full copy briefly needs room for one disk at a time alongside the
original. When the source pool cannot spare even that, `sever-vm-clone` can
route the copy through an intermediate holding pool and pull it back after
the old zvol is destroyed.

!!! note "Every dependent must be severed or destroyed"
    An origin snapshot becomes deletable only when no dataset depends on it
    any more. If several clones share one origin snapshot, each of them must
    be severed (or destroyed) before the snapshot's space is released.

---

## Rewriting a Dataset

Some settings cannot change data that is already written. `zfs set` governs
future writes only: a new `recordsize` never reaches existing files, and a
volume's `volblocksize` is fixed at creation. `zfs send` and `zfs receive`
copy blocks as they are, and `zfs rewrite` gives every new block the size
of the block it replaces. Changing a block size therefore means rewriting
the data into new blocks.

The Migrate action's Selected datasets scope does that with a dataset
profile. For each ticked dataset it builds a copy with the profile applied,
verifies the copy, and swaps it in under the original name:

- **In place** the copy is built beside the original. The pool needs room
  for both until the swap.
- **Via a holding pool** the copy is built on another pool. Once verified,
  the original is removed and the copy is sent back into the freed space.

Three consequences follow from the copy. Snapshots do not travel, so they
survive only on a kept pre-migrate copy. The dataset must stay out of use
from the migration snapshot until the swap, because the copy cannot pick up
writes made afterwards. The rewritten dataset has no snapshot history, so
its next backup is a full copy. An interrupted migration leaves a state
file, and the next Migrate on the pool offers to finish, discard, or roll
back — finishing from the moment the copy is verified, discarding only
while the original dataset is intact.

---

## Glossary

| Term                       | Meaning                                                                                                                                                              |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **pool**                   | A ZFS storage unit made from one or more drives                                                                                                                      |
| **dataset**                | A named node inside a pool. May be a filesystem, a volume (zvol), a snapshot, or a clone.                                                                            |
| **snapshot**               | A read-only point-in-time state of a dataset. It contains the exact data in the dataset at the time the snapshot was created.                                        |
| **send/receive**           | ZFS mechanism to copy datasets between pools. Send and receive are two separate commands.                                                                            |
| **common snapshot**        | A snapshot with the same identification (not just the name) on both source and destination, used as the base for incremental transfers                               |
| **full copy**              | Transfer of an entire dataset from scratch                                                                                                                           |
| **incremental copy**       | Transfer of only changes since a certain (usually the last) common snapshot                                                                                          |
| **intermediate snapshots** | All snapshots between a common one and a later one, transferred in order. By default ZFS does not copy intermediate snapshots. ZFSutilities includes this function.  |
| **bucket**                 | ZFSutilities retention category: `d` daily, `w` weekly, `m` monthly, `s` offsite, `c` clone origin                                                                   |
| **hold**                   | A ZFS tag on a snapshot that prevents its deletion                                                                                                                   |
| **retention policy**       | Rules in ZFSutilities specifying how many snapshots to keep per bucket per pool                                                                                      |
| **label**                  | The name component of a ZFSutilities snapshot (e.g., `dailybackup`, `offsite`, `clone`)                                                                              |
| **clone**                  | A writable ZFS dataset created from a snapshot. Initially shares all blocks with its source (COW); diverges as writes occur                                          |
| **clone origin**           | The snapshot from which a clone was created. Cannot be deleted while any clone still depends on it                                                                   |
| **copy-on-write (COW)**    | ZFS storage strategy: shared blocks are only duplicated when one copy is modified, so clones start at zero extra storage. (This is a simplification of the concept.) |
| **severing a clone**       | Cutting a clone off its origin by full copy: `sever-vm-clone` replicates the clone zvol into a fresh, origin-free zvol swapped in under the same name                |
