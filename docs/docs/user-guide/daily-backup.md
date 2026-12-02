# Daily Backup

See [Concepts and Terminology](concepts.md) for background on pools, datasets,
snapshots, and the backup chain before reading this page.

The daily backup job ([`zfsdailybackup`](../commands-and-modules/commands.md#zfsdailybackup))
is the main ZFSutilities operation. It:

1. Pulls custom rsync backups from remote hosts
2. Snapshots datasets and copies them to their destination pools
3. Applies retention policies to prune old snapshots

`zfsdailybackup` is intended as a starting template. Sites customize it
to match their pools and hosts, or configure and run the equivalent workflow
from the GUI's Backup tab.

## Running the Daily Backup

```bash
sudo zfsdailybackup
```

The daily backup is not globally serialized with offsite or restore jobs.
Multiple operations can run at the same time when they operate on disjoint
datasets; per-dataset locks still prevent collisions on the same datasets.

## What the Backup Preserves

The send/receive steps copy snapshot **data**, not dataset settings: streams
are sent with `zfs send -cw`, so properties such as `compression`,
`recordsize`, and quotas do not travel, and destinations keep the settings
they inherit from their parent in the destination pool. Encrypted data stays
encrypted end to end (raw streams), and transfer verification compares
snapshot GUIDs. Locally-set properties are recorded separately, as property
manifests captured next to each backup copy after the transfer verifies; the
offsite job carries the manifest datasets onward, and retention prunes them
in lockstep with the data because they wear the same labels. For the full
picture — including how encrypted datasets come back and how block sizes
behave — see
[What a Restore Preserves](restore.md#what-a-restore-preserves).

## Step Failure Handling

Different steps have different consequences when they fail:

- **Pre-backup script** — fatal. The entire backup aborts immediately.

- **Pull steps (rsync)** — non-fatal. The failure is logged as a warning, but
  the backup continues with the remaining steps. This lets a single unreachable
  remote host prevent only its own pull rather than canceling the whole job.
  A failed pull is self-documenting in the session log: the last rsync output
  lines (the actual error text with file paths and errno) are recorded just
  above the diagnosis warning, followed by any line the rate pacer or its
  helper printed ([What the session log shows](#what-the-session-log-shows)),
  and the warning ends with a pointer to the
  complete daily rsync log, which lives on the pull source host at
  `/var/log/zfsutilities/rsync-pull.log` (truncated on first use each day).
  One warning needs no action: a source that deletes files while it is read
  (a live browser cache) ends its pull with rc=24, reported as
  `Source files vanished during transfer`. Those files no longer exist on the
  source.

- **ZFS keys backup (rsync)** — non-fatal. The failure is logged as a warning
  and the backup continues.

- **Send/receive steps** — behavior depends on the runner:

  - **GTK GUI / scheduled profiles:** fatal. A ZFS transfer failure aborts the
    remaining backup steps.
  - **Bash `zfsdailybackup` template:** not fatal. The template calls
    `zfs-send-receive` for each configured source/destination pair but does not
    stop on a non-zero return code, so a transfer failure is logged and the
    script continues with the next configured backup step and retention.

- **Snapshot retention/prune step** — non-fatal. A per-dataset pruning failure is logged
  as a warning and `zfscleanup` continues with the next dataset/pool. 
  ****In the GUI:**** When
  send/receive steps are active, the prune step derives the backup's dataset
  list — each step's source subtree filtered by the Backup tab's Advanced
  dataset-selection criteria (`includes`, `excludes`, `startwith`, `endwith`)
  — and prunes it on both sides: every source dataset and its mapped
  destination name. With no active send/receive steps the prune step is
  skipped — no new snapshots were created, so there is nothing to prune.

- The post-backup command, if enabled, always runs after the step list finishes,
  even when a fatal failure aborted the backup early.

## Pre-Backup Command

You can run a custom command before any backup steps begin. If the command fails,
the entire backup aborts immediately.

Enable and set it via override:

```bash
sudo ./zfsdailybackup "pre_backup_script_enabled='Y'; pre_backup_script='echo starting backup'"
```

Or configure it permanently in the GUI (Backup tab → **Pre-Backup**).

## Post-Backup Command (GUI / Profiles)

The GTK GUI and scheduled profiles can run a custom command after all backup
steps finish. Unlike the pre-backup command, the post-backup command executes
**even if a fatal error aborts the backup early** — for example, if the
pre-backup command fails or a ZFS send/receive step errors out. This makes it
useful for notifications, cleanup, or status reporting that must run regardless
of outcome.

The bash `zfsdailybackup` script does **not** implement a post-backup command;
configure it in the GUI (Backup tab → **Post-Backup Steps**) or in a profile.

## ZFS Keys Backup

!!! note "GUI / profiles only"
    The bash `zfsdailybackup` script does **not** copy ZFS keys. This step is
    implemented only by the GTK GUI and scheduled profiles.

The GTK GUI and scheduled profiles can optionally copy your ZFS encryption key
files to an encrypted destination dataset. This is configured in the GUI (Backup
tab → Advanced expander) or in the JSON config as `zfs_keys_path` (source) and
`zfs_keys_dest` (destination).

Both fields accept rsync endpoint syntax
([Writing an Endpoint](#writing-an-endpoint)):

- Local path: `/mnt/ZFSkeys/`
- Remote path: `storage-host:/backups/zfs-keys/`

If either field is empty, the keys backup step is skipped.

The destination dataset **must be encrypted**. If the destination is not
encrypted, the step is skipped with a warning.

### The Circular Dependency Problem

Because the keys backup destination is itself encrypted, the backed-up key
files cannot be accessed without the keys that unlock that destination. This
creates a circular dependency:

```
You need the ZFS keys → to unlock the destination dataset → to read the
backed-up keys
```

***Therefore, the ZFS keys backup is NOT a substitute for an independent,
offline copy of your encryption keys.***

### Recommended Key Storage

Keep at least two additional copies of your ZFS encryption keys **outside the
ZFS pools**:

- Store the keys on a **removable USB device**.
- Protect that device with **LUKS full-disk encryption**.
- The **LUKS password should exist only in your memory** — do not write it
  down on the device, on the host, or in any password manager that lives on
  systems protected by these same keys.

These offline copies ensure you can recover your data even if the backup
destination is inaccessible or the keys stored within it cannot be retrieved.

## Skipping Individual Steps

Pass a quoted override string to disable specific steps:

```bash
sudo ./zfsdailybackup "backup_NVME1='N'"
sudo ./zfsdailybackup "prune='N'"
sudo ./zfsdailybackup "backup_NVME1='N'; prune='N'"
```

Available overrides include: `backup_threeamigos`, `backup_NVME1`, `prune`,
and the rsync-pull flags for each configured host. See the
[`zfsdailybackup` command reference](../commands-and-modules/commands.md#zfsdailybackup)
for the full list.

To skip **all** pull steps at once (for example, when the remote hosts are
unreachable and you only want to run ZFS send/receive and retention), disable
each rsync-pull flag individually:

```bash
sudo ./zfsdailybackup "pull_rocky='N'; pull_tweety='N'; pull_stewie='N'"
```

The GUI uses a single **Active** checkbox to disable the entire pull-step group, and also an **Active** checkbox for each pull step;
these settings are applied by the Python/profile layer, not by `zfsdailybackup`.

## Writing an Endpoint

A pull step's **Source** and **Destination** fields, and the two ZFS keys
fields, take the same two forms:

- A local path, for example `/mnt/backup/`
- A remote path, for example `host:/path`, with the remote host's name or
  IP address

ZFSutilities connects to a remote host as `root`, using the SSH keys that
`root` has on this host. A leading `root@` is accepted and changes nothing:
`root@host:/path` and `host:/path` are the same endpoint. No other user can
be used. A field that names one, such as `user@host:/path`, is skipped with
a warning that names the field and shows the accepted form.

## Rsync Exclude Patterns

Each rsync pull step can have its own list of exclude patterns. In the GUI,
add them to the **Excludes** column of the **Pull Steps (rsync)** table. Enter
multiple patterns as a space-separated list:

```
*.tmp cache/ "name with space"
```

The patterns are passed directly to rsync as `--exclude=PATTERN` arguments, so
they use rsync's own include/exclude syntax, not the `zfsbuildfsarray`
substring syntax used elsewhere in ZFSutilities. Common examples:

- `*.tmp` — exclude all files ending in `.tmp`
- `cache/` — exclude any directory named `cache`
- `/absolute/path` — exclude a path relative to the transfer root
- `dir/**` — exclude everything under `dir`

Patterns containing spaces can be entered with shell-style quoting. The exclude list is saved per step
in the main JSON configuration (`backup.pull_steps[*].excludes`).

### Default Excludes

A few directories that are known to be unreadable by `root` over SSH are
excluded automatically. They are owned by user-session FUSE/portal filesystems
and contain no data that should be backed up:

- `**/.gvfs/` — GNOME Virtual File System mount point
- `**/.cache/doc/` — xdg-document-portal cache directory

These defaults are prepended to every rsync step. You can still supply your
own exclude patterns in the **Excludes** column; they are appended after the
defaults and add additional exclusions.

## Rate Limiting Pull Steps

Pull steps run at a limited rate when the backup has one configured. The
**Advanced** variable `transfer_rate_limit` sets that rate (for example
`100M` or `1G`; empty means no limit). The same variable limits the
send/receive steps, so one setting governs every transfer in the job.

Two limits can apply to one pull, and the lower one wins:

- **The backup's rate limit** — `transfer_rate_limit`.
- **Enclosure caps** — the **Max I/O Rate** set on the Disks tab for the
  enclosures that hold the pool a pull writes into. A cap applies even when
  the backup has no rate limit of its own.

A pull touches a local pool only at the endpoints that sit on this host: the
destination of a pull, the source of a push, or both ends of a local copy.
A step with both endpoints on other hosts gets the backup's rate limit alone,
because this host moves none of the data. See
[Transfer Rate Limits and Enclosure Caps](concepts.md#transfer-rate-limits-and-enclosure-caps).

### How the limit is enforced

The ZFSutilities pacer (`lib/pace_stream.py`) enforces the limit, exactly as
it does for send/receive steps. The helper `lib/rsync-paced-rsh` takes the
place of `ssh` as rsync's remote shell. It puts the pacer into both directions
of the connection, which gives pull steps a hard cap:

- Data never moves faster than the configured rate by more than two pacer
  chunks. A chunk is 1/25 of a second's worth of data.
- A stall never buys a burst. After a slow disk or a paused network, the
  transfer resumes at the cap instead of catching up.
- Any rate the pacer accepts is honored as typed, including rates below
  1 KiB/s.

Local copies are covered too. rsync offers no hook for them, so a limited
local copy is presented to rsync as a remote-style transfer through the same
helper on this host. The copy itself is unchanged: rsync still copies files
whole between local paths.

Nothing has to be installed on the remote host. For a pull, the data arrives
on this host's side of the connection, where the pacer waits.

### The one exception

A step with both endpoints on other hosts is not paced. This host only starts
rsync on the source host and carries none of the data. rsync's own
`--bwlimit` applies there instead. That limiter keeps an average rate by
writing a block and then sleeping, so short bursts above the limit can occur.
The session log names such a step. Its bounds differ from the pacer's:

- A rate below 1 KiB/s runs at 1 KiB/s, the slowest pace rsync supports.
- A rate of 2 TiB/s or above runs at that ceiling, the fastest limit rsync
  accepts.

### What the session log shows

Every step moving at a rate that was not typed announces the reason:

- `INFO: Enclosure rate cap applied: ...` — an enclosure cap lowered the rate.
- `INFO: Step streams between other hosts; rsync's average limiter applies
  the rate ...` — the step is the exception above.
- `INFO: Rate limit '...' is below rsync's 1K minimum; pulling at 1K` and
  `INFO: Rate limit '...' is above rsync's 2T ceiling; pulling at ...` — the
  exception's rate met one of rsync's bounds.

A rate that is not valid (for example `10oM`, or `0`, which rsync would read
as "no limit") skips that pull step with a warning that names the fix. The
same happens when `lib/rsync-paced-rsh` is not installed: a limited step
never runs without its limit. The other steps still run. In a scheduled
profile the run then finishes with rc=11, like any other refused pull.

A failed pull shows its cause in the session log. After the step's last
output lines, a `paced transport diagnostics` block lists every line the
pacer or the helper printed. Each line carries its position in the complete
rsync output. The step's warning quotes the cause as well: a failure inside the
pacer or the helper reads `The paced transport failed: ...`.

The `zfsdailybackup` script runs its own rsync jobs from the site-specific
`rsync-dailybackup` template. Those jobs do not use `transfer_rate_limit`.

## Dry Run

To simulate the entire backup without making changes:

```bash
sudo ./zfsdailybackup "dryrun='Y'"
```

In dry-run mode, the script logs what it would do but skips:

- Pre-backup script execution
- Remote rsync pulls
- ZFS snapshot creation and send/receive
- Snapfile cleanup
- Retention pruning

This is useful for verifying configuration and estimating transfer sizes before
a live run.

## Pause Scrubs During Send/Receive

ZFS scrubs and send/receive operations both read the same pool data, which can
compete for disk I/O. The Backup tab has an option to **pause scrubs on the
source and destination pools while each send/receive step is running**. Scrubs
resume automatically when the step finishes.

- The option is off by default; enable it in the Backup tab → **Advanced** →
  **Pause scrubs on source/destination pools during each step**.
- Only the pools used by the current step are paused, not every pool in the job.
- Any pool whose scrub has already finished or that are not online is skipped;
  it is not marked as paused.
- Pre/post scripts, rsync pulls, and retention are not affected.
- In dry-run mode the option logs what it would pause/resume but does not
  change scrub state.
- When a step finishes, the runner attempts to resume any scrub it paused. If
  the scrub was already resumed by another process or finished on its own, the
  session log records that fact instead of silently doing nothing.
- Pause and resume are judged by the pool's actual scrub state, not by whether
  the zpool command returned promptly. On a busy pool the transition can take
  tens of seconds to land, outliving the command's own wait; the runner keeps
  checking the pool state for up to two minutes, so a slow pause still counts
  and its scrub is still resumed when the step finishes.

## Common Issues

### "scope mismatch" warning during send/receive

A backup step reports that it must roll back destination snapshots that are not present among the snapshots in the source.  This happens when snapshots are added to a backup destination without first adding them to the source. The destination has snapshots that the backup source does
not.

**Cause**: The offsite profile snapshots a narrower subtree than the daily
backup sends.  For example, offsite snapshots only `NVME1/proxmox` while the
daily backup sends all of `NVME1`.

**Action**: Align the source scopes.  Either change the backup source to match
the offsite source/includes, or change the offsite job to cover the same tree
as the backup.  The GUI and the profile runner warn about this configuration
before the rollback occurs.

**Cause**: A snapshot was added to the destination without copying it from the source.

**Action**: Never add snapshots to datasets that are backup destinations. Always use a ZFSutilities backup or copy operation to propogate a snapshot from the head of a backup chain to each subsequent step in the chain in turn.

### "A common snapshot ... was NOT found"

The source and destination have no snapshot in common. This prevents an
incremental transfer. The script will ask whether to do a full copy.

**Cause**: The destination pool was incorrectly re-created, no backup has ever run, or a
required destination snapshot was deleted.

**Action**: If expected, answer `y` to proceed with a full copy. Be aware a
full copy can take hours for large datasets. There is no way to do an
incremental transfer without at least one common snapshot. Restoring
destination snapshots from another backup will probably not fix this.

### Permission denied on `.gvfs` or `.cache/doc`

If rsync reports errors like these:

```
rsync: [sender] readlink_stat("/home/dan/.gvfs") failed: Permission denied (13)
rsync: [sender] readlink_stat("/home/dan/.cache/doc") failed: Permission denied (13)
```

**Cause**: Those directories are GNOME/FUSE virtual filesystems owned by the
user desktop session. They are not readable by `root` when rsync connects over
SSH, so rsync exits with code 23.

**Action**: These paths are excluded automatically by default. If you are
running an older version, add them to the **Excludes** column for the affected
pull step until you can upgrade:

```text
dan/.gvfs/ dan/.cache/doc/
```

A single pull-step failure is non-fatal: the backup continues with the remaining
pull steps and send/receive steps. The overall job still returns the failing
pull's return code, so monitoring systems can flag it.

### Remote rsync SSH failure

If the job SSHes to a remote host and the known_hosts entry is stale:

```
Host key verification failed.
```

**Action**: On the backup host, run:

```bash
ssh-keygen -f "/root/.ssh/known_hosts" -R "<hostname>"
ssh-keyscan <hostname> >> /root/.ssh/known_hosts
```

A single pull-step failure is non-fatal: the backup continues with the remaining
pull steps and send/receive steps. The overall job still returns the failing
pull's return code, so monitoring systems can flag it.

## Rerunning After Failure

The daily backup is idempotent for the snapshot-and-copy steps (zfs-send-receive): if a snapshot
with today's name already exists, that step is skipped. You can safely rerun
the job using the same snapshot name after fixing a failure.

When a failed backup is rerun, the snapshot-name generator will ask whether to reuse the previous
name. Answer `y` to keep everything consistent.
