# ZFS Lock Manager

## Overview

A hierarchical dataset lock manager for ZFS utilities that prevents conflicting operations on datasets, with support for multiple lock types, stale lock detection, and interactive conflict resolution.

## Design Points

- **Lock storage**: `/run/lock/zfsutilities/` (cleared on reboot)

- **Stale detection**: PID-based (check if process exists) + EXIT traps

- **CLI tool**: [zfslockctl](file:///NFS1/dan(NFS1)/zfsutilities-pub/docs/docs/commands-and-modules/commands.md#zfslockctl) for manual lock management

- **Chain awareness**: Independent (no checkagainst integration)

## Lock Types

| Type | Code | Description | Conflicts With |
| - | - | - | - |
| Shared Read | `r` | Reading metadata, listing | `w`, `x` |
| Exclusive Write | `w` | Creating/modifying snapshots, send/receive | `r`, `w`, `x` |
| Exclusive Destroy | `x` | Destroying datasets/snapshots | All types |


## Hierarchical Rules

When acquiring a lock on `/pool/parent/child`:

1. Check ancestors (`/pool`, `/pool/parent`) for conflicting locks

2. Check descendants (`/pool/parent/child/*`) for conflicting locks

**Conflict matrix:**

- `x` (destroy) on parent → conflicts with ANY lock on descendants

- `w` (write) on parent → conflicts with `w`, `x` on descendants

- `r` (read) on parent → conflicts with `x` on descendants

- Any lock on child → blocks `x` on ancestors

## Lock File Structure

```
/run/lock/zfsutilities/
├── .locks/                    # Lock data files
│   ├── pool.lock
│   ├── pool%2Fdataset.lock    # URL-encoded paths
│   └── pool%2Fparent%2Fchild.lock
└── .pids/                     # PID tracking for stale detection
    └── <pid>                  # Contains list of locks held by this PID
```

**Lock file format (JSON):**

```
{
  "dataset": "pool/parent/child",
  "type": "w",
  "pid": 12345,
  "script": "zfs-send-receive",
  "caller": "nightly-backup",
  "acquired": "2026-01-10T14:30:00-05:00",
  "description": "send-receive to fivebays"
}
```

`caller` is optional. A lock records it only when the process that took the
lock names the job it runs for (see [Lock Caller](#lock-caller)).

### Lock Caller

A lock records two names. `script` names the code that holds the lock.
`caller` names the job the lock was taken for. The job name is what an
operator needs: `zfs-send-receive` takes locks for a profile run or a GUI
job, and `caller` says which one.

The launcher supplies the job name in the `ZFSLOCK_CALLER` environment
variable, and every child process inherits it:

- The profile runner sets it to the profile name.
- The GUI job runner sets it to the job's name in the Dashboard's Running
  Tasks list, such as `Backup` or `Offsite backup`.
- A script run on its own sets nothing. Its locks carry `script` alone.

The lock manager normalizes the value before it writes the lock file. The
result is one line of at most 80 bytes, without backslashes or double
quotes, and it never ends inside a UTF-8 character.

Surfaces that name a holder show the caller:

| Surface | What the caller adds |
| - | - |
| Dashboard, **Active Locks** | The **Held by** column shows the caller. A lock without one shows its script |
| `zfslockctl list` and `status` | A `CALLER` column and a `Caller:` line, when the lock records one |
| Interactive conflict prompt | A `Caller:` line, when the lock records one |
| Headless conflict log lines | `caller='…'` after `script='…'` |
| `zfslock_conflict_holder` | The caller in place of the script |
| Python refusal messages | `caller='…'` after `script='…'` |

## Lock Manager Scripts

### zfslockmanager

#### Core lock management functions (sourced by other scripts)

##### Lock acquisition

`zfslock_acquire <dataset> <type> [description]`

- Returns: 0=success, 1=conflict, 2=error

- Sets: $zfslock\_id on success

##### Lock release

`zfslock_release <lock_id>`

`zfslock_release_all`

- Release all locks held by current PID

All lock functions are safe to call from `set -e` shells — notably the two-node remote heredocs, which run the lock manager under `set -e` on the storage node. Releasing the last lock held by a process and removing the first stale lock are internally guarded so a failing intermediate command cannot silently abort the caller mid-operation.

The functions also tolerate `set -u` callers. Each optional environment variable is read with a default, so a strict orchestrator can call them whether or not the variable is set.

##### Conflict checking

`zfslock_check <dataset> <type>`

- Returns: 0=no conflict, 1=conflict exists

- Sets: $zfslock\_conflict\_info

##### Interactive conflict resolution

`zfslock_wait_or_resolve <dataset> <type> [description]`

- Returns: 0=acquired, 1=user aborted, 2=user skipped

The function prompts only when someone can answer. Two conditions must both hold:

- stdin is a terminal, and

- `ZFSUTILITIES_HEADLESS` is not `Y`.

A command typed in a terminal meets both conditions. So does a job run by the GUI's job runner: the runner gives each step a pseudo-terminal (PTY) on stdin and holds the question in the GUI input-hold panel. The Interactive Conflict Resolution example later on this page shows the prompt and its choices.

Otherwise the function does not prompt. By default it logs a `FATAL:` message and returns 1 immediately. This prevents cron or headless profile runs from hanging indefinitely. `profile_runner.py` exports `ZFSUTILITIES_HEADLESS=Y` for all bash steps it invokes, which keeps profile runs headless even when a terminal is attached.

If `ZFSLOCK_HEADLESS_WAIT_SECONDS` is set to a positive number, the function will wait up to that many seconds for the lock to become free before logging `FATAL:` and returning 1.  Between attempts it sleeps for `ZFSLOCK_WAIT_INTERVAL` seconds (default 30).  `profile_runner.py` exports this variable for all bash steps it invokes.

Headless conflicts log the blocking holder(s) so an aborted run identifies its blocker in its own session log: one `INFO:` detail line per holder when the wait starts (the run may still succeed after waiting) and one `WARN:` detail line per holder immediately before the `FATAL:` abort (the holder may have changed during the wait). Each line carries the holder's dataset, type, pid, script, caller (when the lock records one), acquired timestamp, and description. Local acquisitions walk the full hierarchy and name *every* blocking lock; remote (storage-node) conflicts report the single conflict the agent returned, tagged with `host=` and without `acquired`/`description` (the agent's `CONFLICT` wire line carries only dataset, type, pid, script, and caller).

The conflict-resolution loop also throttles repeated acquisition attempts with a short backoff when a conflict persists, so a closed stdin or an invalid choice cannot spin the CPU.

Before prompting, the conflicting lock file is explicitly checked for staleness. If it is stale, it is removed and acquisition is retried automatically.

##### Stale detection

`zfslock_is_stale <lock_file>` `zfslock_cleanup_stale`

### zfslockctl

##### Standalone CLI tool:

```
zfslockctl list [dataset]           List active locks
zfslockctl status <dataset>         Check lock status
zfslockctl release <lock_id>        Force release a lock
zfslockctl cleanup                  Remove stale locks
zfslockctl wait <dataset> <type>    Wait for lock availability
```

In two-node mode, `status`, `wait`, `release`, and `cleanup` forward to the storage node when the dataset is storage-owned.

`zfslockctl wait` polls every `ZFSLOCK_WAIT_INTERVAL` seconds (default 30) using the same `_zfslock_sanitize_interval` rules as the library: positive fractional values are accepted, and invalid or non-positive values fall back to `1` second.

### Python client

`python/zfs_lock_manager.py` provides `list_active_locks()`, which returns all currently active (non-stale) locks as a list of dicts with `dataset`, `type`, `pid`, `script`, `caller`, `acquired`, `description`, and `host` keys. `caller` is an empty string for a lock that records none. The Dashboard uses this to populate its **Active Locks** section.

## Key Implementation Details

### EXIT Trap for Automatic Cleanup

```
_zfslock_cleanup_trap() {
    zfslock_release_all
}
trap _zfslock_cleanup_trap EXIT
```

### Stale Lock Detection

A lock is stale if:

1. The PID in the lock file no longer exists (`kill -0 $pid` fails)

2. The PID exists but is a different process (check `/proc/$pid/cmdline`)

A live process may have an empty `/proc/$pid/cmdline` briefly after `fork()` before the new program's `argv` is visible.  An empty cmdline is treated as inconclusive, so the lock is left in place rather than removed prematurely.

### Atomic Lock File Creation

Lock files are written to a temporary file in the same directory and renamed into place.  Other processes therefore never see a partially-written or truncated lock file, even if the writer is interrupted between `open()` and `close()`.

### Same-PID Lock Conversion

A process that already holds a lock and asks for a **stronger** type (`r` → `w` → `x`) gets the lock converted in place. The manager first runs the normal conflict check against every *other* holder; if nothing conflicts, it rewrites the lock file with the new type, description, and acquired timestamp. The holder's pid, script, and caller stay, so stale detection keeps matching.

A weaker request never weakens the held lock. The lock keeps its stronger type and the acquire returns as a re-entry.

This closes the release/re-acquire window: `zfs-send-receive` holds its destination `w` lock through `zfsdelfs`, whose `x` acquisition converts it, so no second job can slip between a release and a re-acquisition.

The Python client follows the same rule for local locks. For a forwarded (two-node) lock, the compute side asks the storage-side agent to convert it; an agent older than this feature keeps the held, weaker type and the compute side logs a VERB note. The fence never drops — it stays at the previous strength until both nodes run this version.

### Interactive Conflict Resolution

When conflict is detected, options are offered:

```
CONFLICT: A lock could not be acquired for 'fivebays/NVME1' because another task is using the dataset or a related dataset.
  Locked dataset: fivebays/NVME1
  Script: zfs-send-receive (PID 12345)
  Caller: nightly-backup
  Type: write
  Since: 2026-01-10 14:30:00 (2 hours ago)
  Description: send-receive to z22tb

Options:
  [W] Wait and retry (checks every 30 seconds)
  [R] Retry now (re-check immediately)
  [S] Skip this dataset and continue
  [A] Abort entire operation
  [F] Force release lock (DANGEROUS)

Choice [W/R/S/A/F]:
```

**Wait (`W`)** keeps checking the lock every `ZFSLOCK_WAIT_INTERVAL` seconds and retries automatically as soon as the lock is free. Press `Ctrl+C` to stop waiting and return to the choice prompt. Positive fractional values (for example `0.5`) are accepted; non-numeric or non-positive values are clamped to `1` second to avoid busy-waiting. Pressing Enter at the choice prompt selects Wait.

### Slow Holds

A hold (`zfs hold`) can sit for minutes inside the kernel while another job's
transfer or a scrub loads the pool. `zfshold` waits for each hold directly, so a
fast hold costs no extra time. When one hold has not completed after
`ZFSHOLD_RESOLVE_AFTER_SECONDS` (60 by default), the helper resolves the wait
by the rules above. No lock is in question: the subtree's write lock is already
held.

- **Named cause.** The helper first gathers what is loading the pool. Each
  finding carries a PID: a running `zfs send` or `zfs receive` that names the
  pool, or the `scan:` line of `zpool status`. With neither found, the finding
  is the hold process itself: its state and kernel wait channel.
- **Interactive** (same test as a lock conflict; the GUI's job runner
  qualifies). A `WARN` names the snapshot and the elapsed time, and the lines
  under it give the tag and each finding, all through `log_msg`. The choice is `W` (wait and keep checking), `S` (stop
  waiting for this hold; the call returns 1), or `A` (abort the operation).
  An answer that is none of the three is refused, and the question is asked
  again. There is no retry-now and no force-release: neither applies to a
  hold.
- **Non-interactive.** The helper waits up to `ZFSLOCK_HEADLESS_WAIT_SECONDS`,
  the lock manager's own knob, in one window per hold that starts when the
  first check finds the hold waiting, and logs the findings at `INFO` when
  the wait starts. If the hold still has not completed, it logs the findings
  again at `WARN`, then `FATAL`, and aborts. With the knob at its default of
  `0`, the abort comes at once. A clock that cannot be read ends the wait the
  same way: with no way to bound it, the helper logs the findings, a `FATAL`
  that names the clock, and aborts.

```
WARN: A hold on 'fivebays/NVME1@dailybackup-2026-12-05' has not completed after 60s.
INFO:   Hold tag: offsite-dest
INFO:   Transfer: zfs receive -u -s fivebays/NVME1 (PID 12345)
INFO: Options:
    [W] Wait and keep checking (checks every 30 seconds)
    [S] Stop waiting for this hold and continue
    [A] Abort entire operation

Choice [W/S/A]:
```

`zfshold` signals a hold it stopped waiting for, as a best effort. A hold stuck
in the kernel ignores the signal.

### Timing Knobs (Environment Overrides)

All lock-manager timings are overridable via environment variables, using the usual `${VAR:-default}` convention. Production defaults are unchanged when the variables are unset. The knobs exist so test suites can run at millisecond scale without real waiting; the `tests/test-zfslockmanager-soak` suite uses realistic timings instead and is excluded from default test runs.

| Variable | Default | Granularity | Purpose |
| - | - | - | - |
| `ZFSLOCK_WAIT_INTERVAL` | 30 | fractional seconds allowed | Interval between lock-availability re-checks in wait loops (interactive `W` choice and headless timed waits). |
| `ZFSLOCK_RETRY_THROTTLE` | 1 | fractional seconds allowed | Delay between re-acquisition attempts when the conflict prompt loops (prevents CPU spinning on a closed stdin or a rapidly re-acquired lock). |
| `ZFSLOCK_HEADLESS_WAIT_SECONDS` | 0 | **integer seconds only** | How long `zfslock_wait_or_resolve`, and a slow hold in `zfshold`, keep waiting in non-interactive mode before aborting; `0` (the default) preserves the legacy immediate abort. |
| `ZFSLOCK_REMOTE_POLL_INTERVAL` | 0.1 | fractional seconds allowed | Poll interval while waiting for the remote lock agent's response during a remote (two-node) acquire. |
| `ZFSLOCK_REMOTE_HOLD_KEEPALIVE` | 30 | fractional seconds allowed | Interval between the remote agent's keepalive lines while it holds a lock for a compute-side session (two-node; see [Remote lock agent](#remote-lock-agent)). |


For `ZFSLOCK_WAIT_INTERVAL` and `ZFSLOCK_RETRY_THROTTLE`, invalid or non-positive values fall back to `1` second. `ZFSLOCK_HEADLESS_WAIT_SECONDS` must be a whole number; anything else is treated as `0`. `ZFSLOCK_REMOTE_POLL_INTERVAL` falls back to `0.1` when invalid. `ZFSLOCK_REMOTE_HOLD_KEEPALIVE` falls back to `30` when invalid or zero.

**Retry now (`R`)** immediately re-checks whether the lock can be acquired. This is useful when you have resolved the conflict externally (for example, by stopping the holding process) and want to retry without waiting for the next poll interval. If the lock is still held, the prompt is shown again.

**Skip (`S`)** skips only the current dataset and continues with the next one.

**Abort (`A`)** returns 1 to the caller. Scripts such as `zfs-send-receive` treat this as a request to abort the entire operation.

### Hierarchy Checking Algorithm

```
zfslock_check_hierarchy() {
    local dataset="$1"
    local type="$2"

    # Check ancestors
    local parent="$dataset"
    while [[ "$parent" == */* ]]; do
        parent="${parent%/*}"
        if zfslock_conflicts "$parent" "$type" "ancestor"; then
            return 1
        fi
    done

    # Check descendants (glob lock files matching prefix)
    for lockfile in /run/lock/zfsutilities/.locks/"${dataset_encoded}"*; do
        if zfslock_conflicts "$lockfile" "$type" "descendant"; then
            return 1
        fi
    done

    return 0
}
```

### Acquiring Multiple Locks

When a script needs to lock several datasets at once, it must acquire them in a deterministic order to avoid deadlocks. Use:

```
zfslock_acquire_multiple <type> <dataset> [<dataset> ...]
```

- `<type>` is one of `r`, `w`, or `x`.

- Returns `0` on success, `1` on conflict, and `2` on error.

- On success, the global array `zfslock_ids` contains the acquired lock file paths.

- If any individual lock cannot be acquired, all locks acquired during the call are released before returning, so the caller never holds a partial set.

### Ordering rule

1. Sort requested datasets by path depth (shallowest first), then lexicographically within the same depth.

2. Remove duplicates.

3. If one requested path is an ancestor of another requested path, keep only the most specific (deepest) path. A lock on the deepest dataset blocks the same conflicting operations on its ancestors through the hierarchical rules, so the broader lock is redundant.

4. Acquire the remaining locks in sorted order.

Example:

```
zfslock_acquire_multiple w "pool/a" "pool/b/child" "pool/a/grandchild"
# Acquires only "pool/a/grandchild" and "pool/b/child", in that order.
```

## Path Encoding

Dataset paths are URL-encoded for safe filenames:

- `/` → `%2F`

- `@` → `%40` (for snapshots)

## Two-Node Operation

In a two-node configuration, all ZFS dataset locks are held on the storage node. The compute node forwards lock operations for storage-owned datasets to the storage node over the existing root-SSH path.

### How dataset ownership is decided

The lock manager reads `/etc/zfsutilities/node.conf` (with legacy fallbacks) and compares the local short hostname with the configured `STORAGE_HOST`. If the local host is the compute node and the dataset's pool appears in `POOL_TARGET`, the lock is forwarded to `STORAGE_HOST`.

The pool map is read by bash, in the form the installer writes it: the `declare -A POOL_TARGET=( ... )` block ([Data Structures](data-structures.md#pool_target-associative-array)). A legacy per-line `POOL_TARGET[pool]="target"` form is read as well. Every read starts from an empty map, so a reload reflects the file and no pool of an earlier read survives. Until 0.145.3 the scan could not see one entry of the declared block, and a lock taken on a compute node was never forwarded.

### Remote lock agent

`bin/zfslockmanager-remote` runs on the storage node and provides the subcommands used by the compute side:

- `hold <dataset> <type> [description] [caller]` — acquire the lock, print the lock file path, then sleep until the SSH session ends. The optional `[caller]` names the job the lock is taken for, and the lock file records it. An agent that runs a version without the caller ignores the extra argument, and the lock then records the script alone. While it waits, the agent writes a keepalive line (a single dot) every `ZFSLOCK_REMOTE_HOLD_KEEPALIVE` seconds. The line is its probe of the session: a write that fails means the session is gone, and the hold ends there instead of waiting for a stdin that will never close.

- `check <dataset> <type>` — return JSON indicating whether the lock is available.

- `list` — return a JSON array of active locks. Each object carries `caller` when the lock records one.

- `release <lockfile>` — force-remove a lock file.

- `cleanup` — remove stale locks.

- `convert <lockfile> <type> [description]` — rewrite a lock held by a live agent process to a strictly stronger type (`r` \< `w` \< `x`); prints `CONVERTED <lockfile>`. The lock file must sit inside the lock directory, and the conversion never weakens a held lock.

### Compute-side forwarding

- `zfslock_acquire` spawns `zfslockmanager-remote hold ...` via SSH, records the SSH session PID, and returns a `REMOTE:<lockfile>` lock id.

- The hold runs over an SSH session of its own, started by `_zfslock_remote_spawn`. The session's stdin is a pipe that nothing ever writes to, and the pipe's write end belongs to a small feeder process that exits when the lock-taking process dies. A closed stdin is therefore the end-of-hold signal, and a forwarded lock never outlives the process that took it, whatever its exit. (From v0.87.0 to 0.145.2 the hold ran with `ssh -n`, which closes stdin at once: every forwarded lock was released the moment it was taken.)

- Every other remote command (`check`, `list`, `release`, `cleanup`, `convert`) is a one-shot and runs with `ssh -n`. It must never read the caller's stdin: a terminal's keyboard, or the answer channel the GUI runner keeps open for its prompts.

- The agent's path is quoted for the storage node's shell (`_zfslock_remote_agent_cmd`), as each command's arguments are, so an installation directory with a space in it does not split the command line. `zfslockctl` builds its remote commands the same way.

- The job name from `ZFSLOCK_CALLER` travels as the `hold` command's fourth argument, so a forwarded lock records its caller on the storage node.

- A same-PID request for a stronger type on a forwarded lock asks the agent to `convert` it, keeping the SSH-held lock continuous on the storage node. An older agent refuses; the compute side keeps the held, weaker type and notes it at VERB.

- `zfslock_release` terminates the SSH session and also sends a `release` command to the storage node to ensure the lock file is removed. The stop cannot fail the caller: the feeder goes first, the session gets a bounded time to end and then SIGKILL, and every outcome is absorbed. A job that runs under `set -euo pipefail` therefore releases its forwarded lock and carries on. `zfslock_release_all` ends forwarded locks too. They never enter the pid file, so it runs for a run that took only those.

- `zfslock_check` runs the remote `check` command and converts a conflict into a local temporary lock file so the existing interactive prompt can display it.

- `zfslock_wait_or_resolve` polls the remote lock authority; force-release of a remote lock is forwarded to the storage node.

The Python client (`python/zfs_lock_manager.py`) uses the same SSH-based remote agent. Remote holds are kept alive by a `subprocess.Popen` instance; an `atexit` handler terminates them when the Python process exits.

### Environment overrides (for tests and non-standard installs)

| Variable | Purpose |
| - | - |
| `ZFSLOCK_REMOTE_DISABLED=1` | Force local-only locking. |
| `ZFSLOCK_REMOTE_HOST` | Override the storage hostname. |
| `ZFSLOCK_REMOTE_POOLS` | Space-separated list of pools to treat as remote. |
| `ZFSLOCK_REMOTE_BIN` | Override the remote `bin/` directory. |
| `ZFSLOCK_THIS_HOST` | Override the local hostname. |
| `ZFSUTILITIES_NODE_CONF` | Path to the node configuration file. |


### Dashboard

The Dashboard's **Active Locks** list includes a `Host` column. In two-node mode, `list_active_locks()` merges local locks with locks queried from the storage node, so the Dashboard shows cluster-wide locks.

## Integration Points

Scripts and modules that have lock integration:

| Script / module | Lock Type | Dataset(s) / pools |
| - | - | - |
| zfs-send-receive | `w` | source, destination |
| zfsrestoresendstream | `w` | destination dataset per receive |
| zfsmount | `w` | each dataset being mounted/unmounted |
| zfsunmount | `w` | each dataset being unmounted |
| export-iscsi-state | `w` | each `<pool>/zfsutilities` dataset written (non-blocking; busy → pool skipped with a WARN naming the holder; via `state_dataset_mount`) |
| backup-settings | `w` | each `<pool>/zfsutilities` dataset opened by the backup, `--list`, or `--restore` (non-blocking; busy → pool skipped; via `state_dataset_mount`) |
| zfsretain | `w` | filesystem being retained |
| zfscleanup | `w` | per dataset (via `zfsretain`) |
| zfsdelsnap | `w` | snapshot's parent dataset |
| zfscheckagainst | `r` | candidate dataset and each counterpart it reads (non-blocking; busy → deletion blocked) |
| zfsdelallsnaps | `w` | parent dataset (via `zfsdelsnap`) |
| zfsmassdelsnaps | `w` | each parent dataset |
| zfsdelfs | `x` | top-level dataset being destroyed |
| clone-vm / zfsclone-vm | `w` | source and destination zvols |
| move-vm-disk | `x`/`w` | source and destination zvols |
| rename-vm-disk | `w` | affected zvol |
| remove-vm-disk | via `zfsdelfs` | affected zvol (`x`, taken by `zfsdelfs` itself — remove-vm-disk holds no outer lock, which would deadlock the child) |
| resize-vm-disk | `w` | affected zvol / pool |
| new-vm-disk | `w` | affected zvol / pool |
| sever-vm-clone | `w`/`x` | severed zvol, fresh copy, temp-namespace parent, origin snapshot's dataset (release offer) |
| archive-vm | `w` | each zvol while its auto-snapshot is taken (the device copy itself runs unlocked) |
| unarchive-vm | `w` | the new zvol while the copy runs |
| [zfs-migrate-dataset](../commands-and-modules/commands.md#zfs-migrate-dataset) | `w` / `x` | `w` on source and copy for a build; `x` on source, copy, and kept name for a swap, rebuild, discard, or rollback (each action locks for itself; the exit release is armed by an explicit `zfslock_init`) |
| zfshold / zfsholds | `w`/`r` | affected datasets |
| zfsdelallholds\* | `w` | parent dataset of the snapshot |
| zfsresume | `w` | resumable destination |
| dataset\_actions.py | `w` / `x` | `w` on the dataset for snapshot/hold/rollback/umount; an `x` pre-check (check only) before delete |
| retention\_actions.py | `w` | pool-level pre-flight check before prune |
| zfsdailybackup |  | orchestrates other scripts |
| zfssendoffsite |  | orchestrates other scripts |
