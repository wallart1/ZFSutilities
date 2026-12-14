# Changelog

## 0.146.0

*Released 2026-12-13*

### Added

- **Mount volume snapshots safely on the Datasets page.** A volume
  snapshot can now be mounted read-only through its own snapshot device
  (`/dev/zvol/<volume>@<snapshot>`). `python/zvol_snapshot_devices.py`
  sets `snapdev=visible` only while a snapshot of that volume is
  loop-attached, records the volume's own setting to
  `snapshot_device_exposures.json` before changing anything, restores
  the setting when the last snapshot detaches, and reconciles leftovers
  from a crashed session on the next GUI start. Delete and rollback
  refuse any volume snapshot that is still attached.
- **Live-VM disk protection and mount diagnostics.** Clicking **Mount**
  on the live disk of a running VM refuses to attach the live volume
  and offers to mount its newest snapshot — or take one and mount it —
  instead. `python/mount_diagnostics.py` mounts journaled filesystems
  without replaying their journals (`noload` for ext3/ext4, `norecovery`
  for xfs/f2fs), explains non-filesystem signatures (swap, LVM, LUKS,
  RAID, ZFS members), explains kernel mount refusals, and reviews kernel
  errors logged during a loop attach (`journalctl -k`, bounded by a
  15-second timeout).
- **Rewrite Data hand-off to Migrate.** When `zfs rewrite` cannot run
  (a volume, OpenZFS older than 2.3.4, or a pool without
  `physical_rewrite`), Rewrite Data hands the selection to
  `python/rewrite_handoff.py` to copy and swap through the Migrate
  engine with preset options (Match origin dataset, Rewrite data,
  discard pre-migrate copy, no bandwidth limit).
- **`autoproceed` setting on the Backup, Offsite, and Restore tabs.**
  Added under **Advanced** (config generation 35; defaults to `Y` for
  Backup and Offsite, `N` for Restore). In `zfs-send-receive` it gates
  the confirmation after the dataset list and then switches to `Y` for
  the rest of the run.
- **Daily log maintenance for CLI-only hosts.** New
  `python/log_maintenance.py` prunes old session logs and converges the
  logrotate drop-in. `bin/bashinit` runs it as root at most once a day
  via a `.log-maintenance` stamp in the log directory, skipped under
  `ZFSUTILITIES_DISABLE_MIGRATION` and inherited sessions.
  `converge_scheduler_files` now creates the logrotate drop-in whenever
  the log directory exists.
- **Loop-device detection and remedy in `zfs-diagnose-busy`.** Reports
  loop devices attached to a volume or any of its snapshots and offers
  to unmount their partitions (including btrfs subvolume and bind
  mounts) and detach each loop device independently.
- **Machine-wide full-suite run lock and ITF lock timeline.**
  `tests/run-tests` serializes full runs through a machine-wide `flock`
  (named-suite runs stay unfenced) and closes fd 9 for all children and
  workers. `tests/integrated/lib/lockprobe-lib.sh` records run-lock
  timelines for ITF runs, and `tests/integrated/journeys/j31-zvol-snapshot-mount.journey`
  proves volume and snapshot mounts end to end on real ZFS pools.
- **Glossary order enforcement and per-lane working notes.**
  `tests/python/test_docs_integrity.py` checks that `GLOSSARY.md`
  headings stand in alphabetical order across the whole list, and each
  development lane now keeps in-cycle notes in `session-notes/<lane>.md`.
- **Audit and repair `offsite-*` holds across online pools.** The new
  `zfsauditholds` command (and the Offsite tab's **Audit Holds** button)
  verifies that every `offsite-*` hold across online pools matches reality.
  It flags missing holds when both sides of an `offsite` checkagainst
  relationship are online and carry the same `@offsite-*` snapshot, and
  flags stale holds when an online peer lacks the matching snapshot (absent,
  different GUID, or self-referencing). Holds pointing at an offline pool
  are skipped and listed in the summary instead of being removed. Use
  `--dry-run` (or the GUI **Dry Run** toggle) to report without changes, and
  `--fix` (with optional `--yes`) to apply missing holds and release stale
  holds under per-dataset write locks.
- **Explicit override for deleting snapshots whose offsite peer is
  offline.** `$allow_offline_counterpart` (default `'N'`), the fifth
  positional argument `'allowoffline'` to `delsnap`, the Retention tab's
  **allow_offline_counterpart** setting in **Advanced Prune Options**
  (active in ignore-retention mode), and the Datasets tab's **Delete Anyway
  (Override)** dialog let an operator override the default offline-peer
  refusal when needed.

### Changed

- **Snapshotless dry runs plan a full copy without prompting.**
  `zfs-send-receive` in dry-run mode now treats a source dataset with no
  snapshots as a full copy (matching what a real run does after taking
  its snapshot) instead of asking "Should a full copy be done instead?".
- **Mock state directories locked by `flock` instead of PID probes.**
  `tests/test-lib.sh` holds an `flock` on a per-directory lock file for
  the life of each suite so the source-time orphan sweep never removes a
  live suite's directory, and retained-log stamps now identify their
  script and PID.
- **Integrated test framework (ITF) waiter visibility and j22 GUI survey
  readiness.** `itf status` now lists runs waiting on the active-run lock
  (with stale-PID pruning by process start ticks). The j22 GUI survey probe
  now targets primary tables on multi-view pages, waits boundedly for async
  page refreshes, and seeds missing rows through page controls and state
  helpers so GUI items exercise live rows instead of blocking on empty
  stores.
- **Deleting an `offsite-*` snapshot keeps reciprocal holds in sync.**
  `zfsdelsnap`, `zfs-send-receive` rollbacks, and the Datasets tab's
  **Delete** action now release the reciprocal `offsite-<local_pool>` hold
  on any online counterpart snapshot once local destruction succeeds. If
  destruction fails, the counterpart hold stays untouched; if an online
  counterpart dataset is locked, deletion is refused (exit 6) and names the
  lock holder. When the peer pool is offline, normal
  `zfscheckagainst`-verified retention pruning proceeds (another receipt
  keeps the chain intact) and logs an `INFO` reminder to run `zfsauditholds`
  after import; bypassed-checkagainst deletions (`nocheckagainst`,
  ignore-retention mass delete, `zfsdelallsnaps`, `zfsdelfs`,
  `zfs-send-receive` rollbacks, and Datasets **Delete**) refuse by default
  unless overridden.
- **Disks tab action bar follows the Disk Inventory selection.** The six
  pool-action buttons (**Add Data Vdev…**, **Expand Vdev…**, **Replace…**,
  **Detach…**, **Add Infra Vdev…**, and **Migrate…**) now follow the pool
  selector like **Enroll in Proxmox…**: selecting a disk that belongs to no
  pool clears the selector and disables the family with tooltips naming what
  re-enables them, and picking a pool re-enables them. **Create Pool…**
  disables on rows that already belong to a pool, **SMART Details** disables
  on partition rows (SMART data pertains to physical devices only) and empty
  selections, and the pool-growth tooltips name the selected pool.
- **Expected property-manifest store absences log at `VERB` (config schema
  version 36).** `derive_checkagainst_entries` flags derived
  `zfsutilities-manifests` store rows with `expect_absent` (preserved when
  shadowed by an identical manual user entry), and
  `zfsconfig_get_checkagainst` emits `expect_absent` as a fourth field.
  `zfscheckagainst` logs those expected store-row absences and
  all-expected-absent rc-4 verdicts at `VERB` instead of `INFO`, keeping
  `INFO` for genuine counterpart disappearances. Config migration 35→36
  refreshes stored derived rows automatically on load.
- **Dialog buttons carry plain labels.** The deprecated GTK stock button
  constants (`Gtk.STOCK_CANCEL`, `Gtk.STOCK_CLOSE`, `Gtk.STOCK_OK` and
  the rest) are gone from the GUI. Every dialog button sets its own
  label, as the newer dialogs already did, so those buttons show no
  stock icon and no mnemonic underline. The GUI survey probe reads
  Cancel and Close buttons correctly as a result: a stock id never
  matched its negative-label pattern.

### Fixed

- **Prevented Bash 5.2 subshells from firing parent `EXIT` traps.**
  `bin/bashinit`'s `_run_exit_traps` now verifies `$BASHPID` against the
  arming shell's PID before running handlers, stopping a race where a
  SIGTERM sent to a freshly forked background subshell (such as
  `zfshold`'s detached timer) ran the parent shell's cleanup handlers
  mid-run. `tests/test-lib.sh`'s `_test_lib_cleanup` carries the same
  guard.
- **Matched attached loop devices by device ID.**
  `ZfsRepository.loop_attached_backing_ids()` matches by `st_rdev`
  rather than path name (fixing util-linux 2.40+ listing `/dev/zdN`
  for `/dev/zvol/...` mounts) and returns `None` on `losetup` failure
  so safety checks distinguish an unreadable listing from "nothing
  attached".
- **Parsed human-scaled `zpool list -H` sizes in migration planners.**
  `rewrite_handoff.py` and `pool_migrate_dialogs.py` now parse pool
  `alloc` and `free` strings via `parse_zfs_bytes()` instead of `int()`,
  restoring free-space gating on real pools.
- **Handled deferred recovery and destroyed volumes cleanly.**
  Deferring the interrupted-migration dialog in `rewrite_handoff.py`
  drops deferred datasets from the selection instead of reporting
  "No longer found", and `zvol_snapshot_devices.py` drops stale
  exposure records for destroyed volumes even when other loop devices
  are attached.
- **Fixed `create_dialog()` unpacking in `dataset_migrate_dialogs.py`.**
  `show_swap_gate` and `show_recovery_dialog` no longer unpack the
  single dialog returned by `create_dialog()` as a two-tuple.
- **Guarded `zfshold` against an unreadable clock.** Non-interactive
  slow-hold waits now log a `FATAL` naming the unreadable clock instead
  of aborting with a bash arithmetic syntax error.
- **Hardened `bashinit`, `zfs-diagnose-busy`, `run-tests`, and ITF
  lock helpers.** Fixed `set -u` unset `ZFSUTILITIES_LOG_DIR` and
  missing-helper stamp/log leaks in `bashinit`; fixed per-loop detach
  isolation and btrfs subvolume mount matching in `zfs-diagnose-busy`;
  fixed wait-step clamping, leading-zero inputs, and fd-9 closure in
  `tests/run-tests`; fixed sampler cleanup, cross-user `/proc` checks,
  and token-boundary `itf` matching in `lockprobe-lib.sh` and
  `runlock-lib.sh`; sorted three misplaced entries in `GLOSSARY.md`;
  isolated `test_offsite_e2e`'s driver-accounting and direct-`bashinit`
  mechanics tests from the host's `~/bashinit` symlink; and fixed
  pytest-xdist captured-output capping and process-group helper
  portability.
- **Interrupted two-node `archive-vm` and `unarchive-vm` runs stop cleanly.**
  Interrupting a shipped payload over SSH used to leave the storage-node
  copy running with its zvols still open, causing a re-run's cleanup to fail
  with `dataset is busy`. Shipped payloads now carry a per-run tag so an
  interrupt signals and stops the remote process tree, and leftover dataset
  removal retries bounded `dataset is busy` refusals before failing with a
  clear message. In two-node runs, terminal progress mode also forces `pv`
  output over the SSH pipe so live progress remains visible.
- **`clone-vm` recovers from failed copies and `set -e` option capture.**
  `transfer_do` no longer aborts silently under `set -e` when `shopt -p`
  reports disabled glob options. When a clone copy fails mid-transfer,
  `clone-vm` removes the run's snapshot and partial destination, releases
  its advisory locks, and removes stale leftover snapshots on retry.
- **Scrub manager respects user-paused scrubs and gathers state inside the lock.**
  An operator pause on the Pools tab no longer trips the scrub profile's
  ten-minute idle timeout (which previously exited with status 0 and
  dropped the Dashboard task). Unowned idle-timeout exits now return status
  1 instead of reporting success. `ScrubQueue.tick_locked` now gathers live
  pool scrub states inside the lock transaction so a contending ticker
  cannot reconcile against a pre-lock snapshot.
- **Cron log short-prefix rendering keeps blank separator lines on their own
  line.** `format_log_text_short` now takes each line's newline from the
  source line rather than the stripped body, so timestamp-only separator
  lines no longer glue onto the following timestamp (for example
  `00:17:0100:17:01  INFO:`).
- **Property-manifest store close reports unmount failures and lock
  refusals.** `propmanifest_finish` no longer swallows unmount errors or
  lock refusals silently: a failed unmount logs a `WARN` carrying `zfs
  unmount`'s error text (`not currently mounted` stays quiet; clean unmounts
  log `VERB`), and a refused store write lock logs a `WARN` naming the lock
  holder.
- **A volume snapshot's row tells the truth, and a failed mount leaves
  nothing behind.** A volume snapshot row is drawn mounted by its own
  loop device from the first load of the tree; the mount listing used to
  decide, and it knows nothing of loop devices. Mount and Unmount on a
  volume row or a volume-snapshot row ask the loop-device listing
  themselves, so a row that is out of date after a detach outside the
  page never makes the action do nothing. A mount that fails after the
  snapshot devices were exposed restores the volume's `snapdev` setting
  at once. The wait for the snapshot's device is bounded at ten seconds,
  because the action runs on the GUI's main thread. The reconcile at a
  GUI start runs under each volume's dataset lock; a volume whose lock
  is held stays recorded.
- **Interrupting a VM-disk or iSCSI script stops its storage-side run.**
  The worker payloads of `attach-vm-disk`, `clone-vm`, `zfsclone-vm`,
  `sever-vm-clone`, `move-vm-disk`, `rename-vm-disk`, `remove-vm`,
  `repair-iscsi-luns` and `ensure-restored-vm-iscsi` ship through
  `node_ssh_bash_s` (`lib/node-lib.sh`), the shape of a raw
  `ssh … bash -s` here-document with a run tag. An interrupt of the
  script stops the payload on the node. A run shipped from a subshell (a
  command substitution, a background subshell) has a detached watcher:
  on a hangup, bash now and then kills the subshell and the script's
  shell both without running either exit trap. `uninstall-zfsutilities`
  and the three bookkeeping legs of `upgrade-zfsutilities` still send
  plain `ssh … bash -s`; none is a worker, and each is better finished
  than stopped half-written.
- **`zfs-migrate-dataset` keeps its copy and reports a refused unmount.**
  A source, or a copy, that was mounted only for the file copy and will
  not unmount is left mounted with a `WARN` carrying the unmount's own
  error. The copy's temporary directory goes with `rmdir` after the
  unmount, never while the copy is mounted there: `rm -rf` would have
  deleted the copy's files through the mount.
- **A recycled PID cannot inherit `zfscheckagainst`'s print-once
  markers.** The markers are keyed on the caller's PID and its process
  start time (`checkagainst_run_key`, `bin/bashinit`), so a new sweep
  is not silenced by the markers of an earlier process that had the
  same PID.
- **A failed hold, release, or loop remedy names the tool's error.**
  `zfsauditholds` reports a failed `zfs hold` or `zfs release` with the
  command's own error, in the deletion preflight and under `--fix`.
  `zfs-diagnose-busy` reports a refused unmount or a failed detach of a
  loop device the same way. These steps, the leftover removal of
  `archive-vm` and `unarchive-vm`, the manifest store close, and the
  release step of `zfs-migrate-dataset` still run and still report when
  no temporary file for the error text can be had.

### Removed

- **Retired `spikes/` charting proof scripts.** Removed the three
  throwaway charting spike scripts now that `docs/docs/developer-guide/charting.md`
  and the realized GUI suites cover those findings.

### Tests

- **The function survey runs every CLI item with its drawn profile.**
  The j22 selection list keeps an empty column's place when it is read,
  so an item never inherits the previous item's response profile. The
  `zfssend` recipe clears an earlier item's `nextsnap_*` file first and
  passes a busy world's holder-named lock refusal only.
- **`test-zfs-migrate-dataset` puts the engine's exit-trap list back at
  every test reset.** One test's cleanup stayed armed for the rest of
  the suite and fired at suite exit, after the mock world was gone, so
  every run left a retained log full of false "Left … mounted" warnings.
- **`test-deploy-version` reads the critical-script list from the
  script.** A hand copy in the suite had drifted from `deploy-version`
  and asserted a `WARNING:` line the script never prints. The suite runs
  the real `validate_critical_scripts` over the list read from the
  script.
- **Event-driven waits and error-text checks.** The headless-wait test
  of `test-zfshold` and the waiter-list test of `test-itf-driver` no
  longer sleep; `test-itf-driver` also checks that waiting runs are
  listed by arrival. `test-zfsauditholds` and `test-zfs-diagnose-busy`
  assert that a failed command's own error reaches its warning.
  `test-archive-engine`, `test-property-manifest-lib` and
  `test-zfs-migrate-dataset` cover the step that finds no temporary file
  for the error text, and `test_dataset_actions` the dialog that is
  destroyed when showing it fails.
- **Smaller repairs.** The realized Migrate-dialog check waits for a
  laid-out frame before it measures, and reports its own assertion when
  a measurement fails. The enroll suite's dialog tests stand in for the
  lock manager, so they also pass outside the pytest harness. The
  cron-log test pins the migration switch instead of inheriting it. The
  page viewports and the Retention pool box are checked for a missing
  child.

### Documentation

- **Exit and return, by context.** The "Exit and Return Handling"
  section of the developer conventions agrees with the coding policies
  again: `return` inside a function, `exit` at the top level of an
  executed script, `bashreturn` at the top level of a dual-mode script,
  and `bashfatal` or `die` from a sourced helper where a code is
  impractical.
- **Messages and modules of this release.** The message index carries
  the rows of the run-tag messages, the audit repair failures and the
  refused unmounts of the migrate engine, and its rows say when a
  message carries a command's own error. The module pages describe
  `node_ssh_bash_s`, `node_reap_remote_run`, `reconcile_volume_snapshots`
  and `loop_mounted_key`, and the two-node guide lists the critical
  scripts `deploy-version` validates.
- **Mounting a volume snapshot.** The GUI guide describes the read-only
  mount, the failed mount that restores the volume at once, the bounded
  device wait, and rows that ask the loop-device listing. The
  integrated-testing guide and the journeys README record how the survey
  keeps a CLI item's drawn profile.
- **Coverage table and glossary.** The per-suite coverage rows follow
  the suites this release changed, and the Bash tips explain why a suite
  that sources an engine with exit traps restores the handler list. The
  glossary gained `critical script`, `exit trap` and `run tag`, and the
  `print-once marker` entry describes the new key.

## 0.145.3

*Released 2026-12-06*

### Fixed

- **A lock one node forwards to the other stays held (F-056).** In a
  two-node install, a dataset lock the compute node forwarded to the
  storage node was released the moment it was taken. The hold ran
  through `ssh -n`, which closes the session's input at once, and the
  storage node's agent read that as the end of the hold. It had been so
  since the forwarding arrived in 0.87.0. The hold now runs over a
  session of its own whose input stays open for as long as the
  lock-taking process lives, so a forwarded lock ends only with a
  release or with that process. While it holds, the storage node's agent
  writes a keepalive line, every `ZFSLOCK_REMOTE_HOLD_KEEPALIVE`
  seconds (30 by default): a session that is gone ends the hold instead
  of waiting forever. A release can no longer fail a script that runs
  under `set -euo pipefail`.

- **A lock reaches the other node at all (F-057).** The lock manager
  could not read the pool map in the form the installer writes it
  (`declare -A POOL_TARGET=( ... )`), so the map stayed empty and every
  lock was taken on the local node. No job on one node ever saw a job's
  lock on the other. Both forms of the map are read now, and a reload of
  `node.conf` reflects the file. Jobs on the two nodes therefore block
  each other on datasets of the mapped pools from this release on.

- **A cancelled transfer stops with its cancel.** A step is a shell plus
  every process the shell started, a `zfs send`, pacer and
  `zfs receive` pipeline included. A cancel or a quit used to end the
  shell alone, and the pipeline ran on with no owner and no dataset
  lock: a cancelled offsite receive kept writing to the production
  storage node for more than two hours. Each step now runs as its own
  process group and a cancel signals the whole group, under a bounded
  wait. SIGKILL follows a group still alive after ten seconds. Each
  process still alive after fifteen is named in a WARN with its state
  and kernel wait, and the run ends.

- **Quitting the GUI stops what its dialog promises.** The quit dialog
  says "Running tasks will be aborted", but quitting only closed the
  window. A confirmed quit now cancels every abortable task through the
  Dashboard's own cancel path, waits for them under a **Please wait**
  dialog that dims the other windows, and kills by force a step that
  outlives the wait.

- **A cancel that lands between two steps runs no after-step
  callback.** The callback belonged to a step that never started.

- **A resumed transfer keeps its progress when it is cancelled again
  (F-055).** A receive resumed from a resume token dropped the resumable
  flag, so a second interruption destroyed the partial dataset and the
  next run started that dataset over.

- **Two jobs can share a property-manifest store (F-058).** The job that
  mounted the store unmounted it at its end with no lock, and took it
  away from a second job between that job's check and its write. The
  dataset then restored with an older generation's properties, or none.
  Every read, write and unmount of the store now happens under the
  store's write lock. An operator who skips the store's lock at the
  prompt is told apart from a lock conflict in the log.

- **`list-vm-disks` finishes its two-node report.** The report ended
  with `fields[6]: unbound variable` at the first LUN whose zvol is
  neither a clone nor cloned from, which is every VM disk of a
  production pool. A record's last column is empty in that case, and
  `read -a` drops a trailing empty field. Every column is read in
  defaulting form now, in this script and wherever else the pattern
  occurred.

- **The optional VM-config mirror keeps its copy.** The
  `pve-guest-config-mirror` unit of the installation guide removed the
  mirrored files before it copied, so a run that fired while
  `pve-cluster` was restarting left the mirror empty, and an empty
  mirror read as "no VMs". The documented command now builds each copy
  in a staging directory and replaces the mirror only after every
  config was copied. A unit installed from the earlier text needs the
  new command applied by hand.

- **A snapshot kept by its minimum age no longer raises a warning.**
  `zfsdelsnap` reported a snapshot that is younger than the minimum age
  as `WARN`, although keeping it is the expected outcome of the policy.
  The line is now `VERB`: it is kept in the session log and is shown in
  the GUI log viewers, but it stays off the terminal unless the message
  gate is `VERB` or `DEBUG`. The snapshot is still kept.

- **A held question is now shown above the Input box.** The strip that
  lists the waiting questions was never drawn. Since 0.116.0 a held
  question produced no entry in it, although the question could still be
  read in the log and answered. The strip now shows each held question
  with its action number and the name of the job or profile that asked.
  It grows with the questions it holds, up to about four rows, and
  scrolls inside.

- **A Run Now run keeps its record when the GUI goes away.** If the GUI
  was killed or crashed during a Run Now run, the rest of that run left
  no log lines, no end marker, and no history entry. The runner now
  notices once that the GUI is gone and keeps writing the session log to
  the end. A question that was waiting can no longer be answered, so the
  run ends as failed (rc 9). The step's cleanup has run by then:
  nothing is left running or locked.

- **A dry run over a resume token ends.** A dry run of a dataset that
  carries a resume token repeated the same step forever. It logs the step
  once and moves on to the next dataset.

- **A token that cannot be discarded no longer repeats forever.** When
  ZFS refused to discard a partial receive, a live `zfs-send-receive` run
  looked at the same dataset again and met the same refusal without end.
  The run now ends with exit 8 and keeps the token.

- **Mount checks for mounted children again under its locks.** A Mount
  that waited for another operation's lock could miss a child that the
  operation mounted meanwhile. The check now repeats once the locks are
  held, before the first mount.

- **The Datasets banner reads correctly for one finding.** The warning
  above the dataset tree said "their mountpoint paths" when a single
  dataset was affected.

- **Copy on the Enclosures table copies the right cells.** Right-click
  **Copy** and **Copy row** on the Enclosures table were off by one
  column, because the table's unrendered id column shifted the lookup.
  They now copy the cell under the pointer and the row's visible cells.

- **Copy on every table gives plain text, and only what the table
  shows.** A cell drawn with formatting (a color, bold text) was copied
  with its formatting characters. **Copy row** also appended the
  table's internal columns, which no visible column shows. The copied
  text is now plain and ends with the row's last visible cell.

- **The cache-warm helper scripts lint clean.** `identify-hot-vms.sh`
  printed its suggested `HOT_VMS` setting on one line; it now prints it
  as the multi-line block it shows in the script. `cache-status.sh`
  passes its line count to `tail` as one argument, and the scripts no
  longer declare and assign a variable in one step where that could hide
  a failed command's status.

- **An ancestor that never mounts no longer stops a destination.** The
  check of a destination's mount chain counted every dataset above the
  destination that was not mounted, including ones set never to mount
  (`canmount=off`). Such a dataset is stepped over now, and the mount
  points are based on the deepest ancestor that is mounted.

### Added

- **A lock names the job it was taken for.** A lock record carries a
  `caller` beside the script that holds it: the profile run or the GUI
  job. The Dashboard's **Active Locks** table has a **Held by** column,
  `zfslockctl list` and `status` show the caller, and so do the
  conflict prompt and the headless conflict log lines. A script run on
  its own records its script alone.

- **A hold that stalls is named and resolved.** A `zfs hold` can sit for
  minutes inside the kernel while another transfer or a scrub loads the
  pool. After `ZFSHOLD_RESOLVE_AFTER_SECONDS` (60 by default), `zfshold`
  shows what is loading the pool: a running `zfs send` or
  `zfs receive`, the `scan:` line of `zpool status`, or else the hold
  process itself with its state and kernel wait. It then resolves the
  wait the way the lock manager resolves a conflict. On a terminal, a
  `W` / `S` / `A` prompt. In a headless run, one wait of
  `ZFSLOCK_HEADLESS_WAIT_SECONDS`, then an abort.

- **The archive rate prompt takes Enter.** `archive-vm` and
  `unarchive-vm` prompt for a transfer rate limit. Enter accepts the
  saved rate, or unlimited when none is saved. `none` runs unlimited and
  clears the saved rate. A typed rate runs at that rate and is saved as
  typed.

- **Lint is a CI job.** `.github/workflows/tests.yml` runs
  `ruff check .`, `ruff format --check .` and the ShellCheck command of
  the coding policies on every push and pull request. `ruff` is declared
  in `requirements-dev.txt` and pinned exactly, so CI judges a change by
  the same format rules as the machine that wrote it.

- **Two integrated journeys.** `j27-test-gate-in-guest` runs the whole
  test suite in a disposable guest, as root with the test pools, on the
  current tree and then on a pristine clone after the packaged install.
  `j30-two-node-forwarded-lock` proves a forwarded lock between two
  guests: taken through the installed product, read held on the storage
  guest, refused to a second ask, and free after a release that leaves
  nothing behind.

- **Run Now can ask you questions.** A profile started with **Run Now** on
  the Schedule tab always ran unattended. A dataset lock held by another
  job ended the run after a fixed wait, and a step's question was never
  shown. Run Now now gives the run the same numbered-question channel as
  the tab's Run buttons. The question appears in the strip above the
  **Input** box under the profile's name; answer it there as `N answer`,
  for example `1 S`. The session log records that the run waited and
  when it was answered. A profile started by hand from a terminal asks on
  that terminal.

- **An unanswered question does not hold a Run Now run forever.** After
  ten minutes without an answer the question is released with a warning.
  The run then carries on the way a scheduled run would, for the rest of
  that run. A dataset lock conflict waits its bounded time and then
  aborts; a yes/no question takes its default answer. To change the wait,
  set `ZFSUTILITIES_INPUT_HOLD_TIMEOUT` (seconds) in the environment the
  GUI is started from. `0` waits without limit.

- **Enclosure names and rate caps edit in place.** On the Disks tab's
  Enclosures table, the **Name** and **Max I/O Rate** cells open an editor
  on a click. Enter or Tab saves, and Esc or a click outside the table
  discards. A refused rate explains itself in an error dialog and saves
  nothing. On a two-node compute host the cells are read-only, because the
  settings are made on the storage host.

- **The Dashboard reports an unmounted parent.** A dataset that is not
  mounted while its children are mounted beneath it is the state that
  precedes a shadowed mount. The Dashboard lists it in **Warnings** with
  its children, and **Repair Mount Order** fixes it: the children are
  unmounted, the dataset is mounted first, and the children are mounted
  again on top. A dataset with `canmount=off` is never reported, because
  ZFS cannot mount it.

- **A node task sets the LVM device filter.** `node-fixups-0.145.3`
  gains the `lvm-filter` task, for a compute node whose root
  filesystem is on a logical volume. It sets the LVM device filter in
  `/etc/lvm/lvm.conf` to an allow-list of the devices behind the root
  volume group, so the host's LVM stops reading the volume groups
  inside VM disks. The task proves the new filter with LVM before it
  writes, refreshes every initramfs image, and restores the previous
  file when a step fails. It refuses on a node where the root's disk
  has a name that can belong to another disk after a boot. It has
  nothing to do on any other node. See
  the installation guide, *Node follow-up tasks after activating
  0.145.3*.

- **Two settings bound the wait for a running receive.**
  `$resume_live_receive_wait_seconds` (default 120) is how long a resumed
  transfer waits for a receive that is still writing the destination, and
  `$resume_live_receive_poll_seconds` (default 5) is the pause between
  its checks.

### Changed

- **A skipped scenario fails the end-to-end driver (test
  framework).** `payload-e2e-driver.py` records a scenario that could
  not run as skipped, names it in its summary, and exits 1. The journeys
  that read its exit code no longer go green with part of the matrix
  unexercised.

- **A bash suite can state its own time budget (test framework).** A
  `# test-budget: <n>s` header line states the budget, with its reason
  beside it. The harness lists non-soak suites over their budget at the
  end of a run, as a report that never fails the run.

- **The strict-mode suite guards one more pattern (test framework).** A
  bare indexed read of an array a bash file fills with `read -a` fails
  the suite.

- **Other windows darken differently while a dialog is open.** The GUI
  used to fade every other window to a see-through look; it now lays a
  dark, translucent sheet over each window's contents. The window's
  title bar keeps its normal appearance. The sheet is part of the window
  itself, so it cannot cover the dialog, take the mouse away from it,
  follow you to another workspace, or stay behind after the dialog
  closes or the GUI exits. The windows are still blocked until the
  dialog closes. Without desktop compositing the sheet shows as a flat
  dark tint instead of a see-through one.

- **A run without an answer channel cannot wait on input.** A profile run
  that nobody can answer (from cron, or with input redirected) gave its
  steps the runner's own stdin to read. Those steps now get nothing to
  wait on, so a question takes its unattended answer at once. A run with
  an answer channel (Run Now, or a terminal) keeps it.

- **A full copy honors `dointermediates`.** With `'N'` on the Backup or
  Offsite page, a dataset's first copy still brought every intermediate
  snapshot, because the full-copy path always sent the oldest snapshot
  and everything up to the target. A full copy with `'N'` is now one full
  stream of the target snapshot: the newest snapshot whose label matches
  `nextsnap`, with no base snapshot and no intermediates. With `'Y'`
  (the engine default) the two-step transfer is unchanged, and
  `zfsrestore`, `zfsfullcopy`, and the GUI's restore ask for `'Y'` so a
  restore keeps its complete history.

- **A refused resume does not abort the run.** When an earlier receive
  was still running on the destination, ZFS refused to start the resumed
  transfer and the script stopped with exit 8. The remaining datasets of
  that step and its holds never ran. The engine now names the running
  receive (its pid, running time, and command line), waits for it, and
  processes the dataset again when it ends. If the receive keeps running,
  the dataset is set aside with its token and the run goes on; the next
  run resumes it. A token the destination cannot resume from is discarded
  and the dataset restarted. `zfs-migrate-send` moves one dataset, so it
  exits 8 and keeps the token. Any other failure of a resumed transfer
  still exits 8 with the token kept. When ZFS cannot discard a token, the
  same two rules apply: `zfs-send-receive` ends the run with exit 8, and
  `zfs-migrate-send` logs the failure and lets its fresh send decide.

- **A hold is a receipt for a copy that exists.** `zfshold` holds a
  snapshot only when the other pool has the same snapshot. A dataset that
  a run skipped or set aside no longer wears a hold that claims its copy
  exists. The GUI's offsite steps and `zfssendoffsite` both pass the
  counterpart subtree.

- **Mount and Rewrite Data refuse to cover mounted children.** Mounting a
  dataset that is not mounted while its children are mounted beneath it
  covers every child. **Mount** and **Rewrite Data** now refuse such a
  dataset, name the children, and point at the Dashboard's **Repair Mount
  Order**. An rsync destination beneath it is refused with the same
  pointer. When the dataset's `canmount` cannot be read, that warning
  says so and names the `zfs get` check to make.

### Developer

- New developer test `j28-gui-modal-sheet`: runs the installed GUI in a
  real Cinnamon session and checks the modal dialog from outside the
  process (windows owned, keyboard and mouse, workspace switch, nothing
  left behind, clean exit). Anything the window manager can see should
  pass this journey; the Xvfb checks cannot see window stacking.
- New realized-window check for the modal sheet (private Xvfb): the
  sheet is a layer inside the window, fills it without resizing it,
  blocks no input on its own, and the original content widget is
  restored on close.
- New developer test `j29-gui-run-now-interactive`: shares j28's real
  Cinnamon desktop and starts a profile with Run Now against a held
  dataset lock. It checks that a typed answer reaches the question, that
  an unanswered question is released at its bound, and that killing the
  GUI while a question waits leaves a complete record and nothing
  running.
- New realized-window check for a Run Now question (private Xvfb): the
  product's own bottom panel holds, draws, and releases a question
  through the real Schedule-page launch, and the strip grows to its cap.
- New modules `python/input_channel.py` (the prompt protocol's shared
  transport) and `python/profile_run.py` (the GUI's supervisor for a
  Run Now process). `BackupRunner` and `profile_runner` share its marker
  regex and line assembler, and both open the job's pseudo-terminal
  through `input_channel.open_silent_pty()`.
- `bashinit` has one test for "can anyone answer?", `stdin_is_interactive`;
  the prompt helpers, the lock manager's conflict menu, and the
  send/receive decision gates all use it. A held question is bounded by
  `ZFSUTILITIES_INPUT_HOLD_TIMEOUT`, marks its run unattended through
  `ZFSUTILITIES_UNATTENDED_MARKER` when the bound runs out, and ends the
  job (exit 9) when its answer channel closes.
- New payload e2e scenarios for a Run Now step at a dataset lock
  conflict, answered and unanswered (`lock-conflict-*`, real pools), with
  pool-free twins of the lock manager's menu (`lock-menu-*`).
- New test suites `test_input_channel`, `test_profile_run`, and
  `test_run_now_input_realized`.
- The documented ShellCheck command also lints the staging and
  GUI-driver scripts under `tests/integrated/survey/`.
- The prompt that `zfshold` shows for a stalled hold is written through
  `log_msg` like the lock manager's conflict menu: the stall is a
  `WARN` line, the findings and the choices are `INFO` lines, and an
  unrecognized answer is a `WARN` line that asks again.
- `profile_runner` uses the line-end marker that `input_channel`
  defines, instead of a copy of its own. An unused remote-exec setting
  is removed from `zfslockmanager`.

### Tests

- **An unfinished test fails its suite (test framework).** A bash test
  that began but reached none of pass, fail, or skip counted in neither
  tally, and its suite passed with one test fewer. The suite summary now
  names it (*Started but never finished*) and fails the suite. Its
  `Failed` count includes those tests and the defined-but-never-run ones.

- **The survey's send and restore recipes judge what lands (test
  framework).** The `zfssend` and `zfsrestore` recipes passed without
  checking a result. Each stages its own snapshots now and compares the
  destination's snapshot set with what the command must deliver.

- **New real-pool scenarios (test framework).** The payload e2e matrix
  gains a first copy that must arrive as a single snapshot and a resume
  refused while a receive is still live. The pools suite gains the full
  copy with and without intermediates. A realized-window check drives the
  in-place enclosure editing on a private display.

- **The payload e2e suites name the tree they skip for (test
  framework).** Every payload starts with `source ~/bashinit`. When
  that link serves another checkout than the tree under test, the
  scenarios now skip with a reason that names both trees, and the
  end-to-end driver refuses the same way. The `j11-payload-e2e`
  journey links `~/bashinit` to the tree under test before the matrix
  runs, and runs the real-pool integration suite in its guest
  afterwards.

- A realized-window check for the treeview **Copy** menu drives the
  copy on real GTK: formatted text is copied plain, and the table's
  internal columns stay out of the copied row.
- Lines over 100 characters in files outside this release's changes are
  wrapped; the text each one produces is unchanged, the captured
  command output in the fixtures included. `test-backup-settings` no
  longer prints a `find` error for a pool that took no backup.

### Documentation

- **Two dry-run notes were wrong.** The command reference and the Offsite
  Backup guide said `zfssendoffsite` applies holds in a dry run. It skips
  them and logs the holds it would add.

- **The engine's variable table named the wrong default.** The
  `zfs-send-receive` reference listed `dointermediates` with a default of
  `'N'`. The default is `'Y'`.

## 0.145.2

*Released 2026-12-01*

### Fixed

- **A limited pull step no longer dies when its receiver pauses.** The
  first production runs of 0.145.0 and 0.145.1 broke a `/home` pull
  mid-stream with `error in socket I/O` (rc 10) or `error in rsync
  protocol data stream` (rc 12). rsync starts its remote shell with a
  non-blocking stdout, and the pacer took the "would block" that a busy
  receiver produces as an error. The pacer now waits for room and resumes
  where it stopped. A pull from a source that changes while it is read
  may still end with `Source files vanished during transfer` (rc 24);
  that is the source, not the transfer.

- **A failed pull shows the transport's own line.** The failure tail
  held only the last fifteen output lines, which buried the cause under
  rsync's follow-on errors. Every `pace_stream:` and `rsync-paced-rsh:`
  line now follows the tail with its position in the complete output,
  and the step's warning reads `The paced transport failed: ...`.

- **A pull source typed as `root@host:/path` runs.** The product adds
  `root@` itself, so the typed prefix produced `root@root@host` and the
  step failed with a silent `ssh` exit 255 and a warning about host
  reachability. The prefix is now accepted as the same endpoint. Any
  other user is refused before anything runs, with a warning that names
  the field and shows the accepted form; the run then finishes with
  rc=11 like any other refused step, and a dry run shows the same
  warning.

- **A volume migration obeys the typed rate limit.** In the Migrate
  dialog, a transfer rate limit reached the copy of a filesystem but
  was silently dropped for a volume, so only enclosure caps applied.

- **Cancelling a dataset migration stops the whole chain.** A cancel
  during one dataset's build or swap let the migration continue with the
  next selected datasets. It now ends at the cancelled dataset, logs
  which datasets were not touched, and leaves a partial copy for the
  next Migrate on that dataset to discard.

- **A failed removal keeps the original's holds.** On a migration
  through a holding pool with a kept copy, a failed removal of the
  original re-applied the holds to the kept copy instead of back onto
  the original. The holds now return to the original, and the message
  says that the original is kept instead of "nothing was changed".

- **A rollback that stops says why.** Two rollback paths returned with
  only the raw `zfs` error and could leave a filesystem unmounted. They
  now log the cause and the next step, and remount where they can.

- **The holding-pool space check no longer over-refuses.** With the
  default policy, copies are built one at a time, so only the largest
  has to fit. The check demanded the sum of all of them.

- **An enclosure's rate cap applies on a root-on-ZFS system.** A pool
  whose filesystem is mounted at `/` was invisible to the cap resolver,
  so a pull step landing there ran without the cap.

- **Migrate… from a selection of root-pool datasets gives the real
  reason.** It said the pool has no datasets; it now says the pool hosts
  the root filesystem and cannot be exported.

### Changed

- **The pacer never waits forever.** A connected peer that neither sends
  nor closes now fails the pacer after an hour of silence, with a
  `pace_stream:` line. `PACE_STREAM_MAX_IDLE_SECONDS` raises the bound
  for a source known to pause long.

- **The Migrate dialog opens faster on a large pool.** It read the
  dataset properties one command per dataset; it now reads them in one
  command, and a run with nothing to change is refused up front.

- **Test harness (test framework).** The mock `log_msg` wrote `Y-` in
  place of the year in every retained suite log; a real-rsync test
  could wait forever; a journey step that failed inside a command
  substitution moved no failure count. Each is fixed and pinned. The
  new journey `j26-paced-pull-live-source` proves the paced pull against
  a live-changing source and a paused receiver.

## 0.145.1

*Released 2026-12-01*

### Fixed

- **Exporting a backup pool no longer freezes the window.** Export on the
  Pools tab froze the GUI for minutes on a pool that holds replicated
  copies of VM disks, and the freeze came back after a restart. The
  holder check now reads the whole pool in a few commands instead of one
  command per dataset, and it runs in the background, so the window
  answers while the pool is prepared and exported. The **Export** button
  stays disabled until the export finishes, and the log reports
  `Preparing export of ...` at once.

- **A backup copy is not a live holder.** Replicated VM disks on a
  backup pool were mistaken for the production iSCSI LUNs and running
  VMs they are named after, because a holder was matched by name. An
  iSCSI backstore now counts only when its device is the dataset's own
  `/dev/zvol/...` path, and a running VM counts only when its
  configuration names the dataset. Approving a removal can therefore
  never reach a production LUN. The Migrate Pool running-VM warning is
  matched the same way.

- **No empty "Pool export blocked" dialog.** When a pool was exported
  from the command line while the GUI was preparing it, the GUI showed a
  blocker dialog with an empty list. It now reports that the pool is
  already exported and refreshes the table. A real failure with no
  specific holder shows its error instead of a blank list.

- **Only export blockers block an export.** The check no longer stops on
  a clone or on a dormant receive-resume token; those block a destroy,
  not an export. An active `zfs send` or `zfs receive` still does.

- **`zfs-diagnose-busy` finds backstores without `targetcli`.** The
  fallback that reads the kernel's configfs looked one directory level
  too shallow and found nothing on a real host. It now reads
  `iblock_*/<name>/udev_path`.

- **Two clone tests in the migrate-send suite ran no assertions.** A
  snapshot fixture was an indexed array, so the two tests aborted before
  their first assertion and the suite still passed. The fixture is an
  associative array, and both tests now fail when the send is wrong.

### Changed

- **`VERB:` and `DEBUG:` lines stay off the terminal.** Twenty-one
  `VERB:` lines in eight scripts and four `DEBUG:` lines in three scripts
  reached the terminal and the cron log of every run, because they were
  logged without a level gate. They now go through `log_verb` and
  `log_debug`: off the terminal by default, kept in the session log, and
  shown in the GUI log viewers under the level filter. Set
  `ZFSUTILITIES_MSG_LEVEL` to `VERB` or `DEBUG` to see them in a
  terminal.

- **The function survey's rows each check a result (test framework).**
  Seven survey rows passed on any exit code and any output. Each now
  expects an exit code and, where the command prints one, an output
  line; a `*=N` wildcard covers the profiles a row does not name. A
  check in `test_survey_sample.py` rejects a row that expects nothing.
  After `restart-iscsi-services` the survey waits for the compute guest
  to answer SSH again before the next item.

## 0.145.0

*Released 2026-11-30*

### Added

- **Migrate… rewrites one dataset.** A dataset profile changes only
  future writes: `zfs set` never rewrites existing blocks, and no send
  stream changes a block size. The Migrate dialog has a new **Selected
  datasets** scope. For each ticked dataset it builds a verified copy
  with the profile applied to the data itself, then swaps the copy in
  under the original name. A volume is copied device to device and
  verified by checksum; a filesystem is copied file by file from the
  read-only migration snapshot. Open it with **Migrate…** on the Datasets
  tab, or from the Disks tab's **Migrate…** by switching scope.

- **Two routes fit the copy.** **In place** builds the copy beside the
  original, so the pool needs room for both until the swap. **Via a
  holding pool** builds the copy on another pool; once the copy is
  verified, the original is removed and the copy returns into the freed
  space by a resumable `zfs send | zfs receive`. The pre-migrate copy is
  discarded by default, snapshots included, or kept — renamed beside the
  rewritten dataset, or replicated to the holding pool with its snapshots
  and holds.

- **Recovery of an interrupted migration.** Every migration records its
  phase in a state file before anything destructive runs. The next
  Migrate on the pool reports the unfinished migration and the state it
  stopped in, then offers what that state allows: **Finish** once the
  copy is verified, **Discard…** only while the original dataset is
  intact, and **Roll back** to a kept pre-migrate copy.

- **Prerequisite listing and the GitHub dependency graph.**
  `check-prerequisites --list-prerequisites` prints the installers'
  prerequisites one per line. A new workflow submits them to GitHub's
  dependency graph on every push to `main`. Dependabot now proposes
  version updates for pip packages and workflow actions; MkDocs stays
  below version 2. The developer guide's Dependency Graph page describes
  the route.

- **Dataset migrations in the test matrix (test framework).** The payload
  e2e matrix gains the dataset-migration scenarios: both routes, a kept
  or discarded pre-migrate copy, encrypted datasets, and an interrupted
  copy-back with its resume. Journey j21 measures five more ZFS
  behaviours that the engine's design rests on.

- **Rate-limited pull steps.** A backup's rsync steps — the pull list
  and the ZFS keys copy — now honor the profile's transfer rate limit.
  Each step resolves the limit against the rate caps of the enclosures
  its pools sit in, the same way a send/receive does, and runs at the
  effective rate. The new `rsync-paced-rsh` helper places the pacer in
  both directions of the rsync connection, so a pull keeps the hard
  cap the ZFS transfers keep: it never runs above the rate by more
  than two pacer chunks, and a stall never buys a burst. A step whose
  two endpoints are both on other hosts keeps rsync's own average
  limiter, because this host carries none of its data; the session log
  says so.

- **A limited step never runs unlimited.** A rate the parser rejects,
  or a rate-limited step on a host where `rsync-paced-rsh` is missing,
  skips that step with a `WARN` that names the step and the cause. An
  invalid rate reaches no transfer: rsync would read `0` as "no
  limit".

- **`log_debug` (bash).** The sibling of `log_verb` one level down: a
  `DEBUG:` line that stays off the terminal unless the message gate is
  lowered to `DEBUG`, and is kept in the session log either way.

### Changed

- **The Disks tab's button is Migrate…** It was "Migrate Pool…". The
  dialog opens on the Whole pool scope as before; the Datasets tab's
  **Migrate…** opens it on the Selected datasets scope with the selection
  ticked.

- **The way to a new block size is named.** `volblocksize` and
  `recordsize` are fixed at creation. The Alignment view and the property
  editor now point at Migrate… instead of at `move-vm-disk`, which only
  renames.

- **The GUI prerequisites are not optional.** `check-prerequisites`
  fails without them, and the developer guide's heading now says so.

- **Faster pacing.** The pacer is a transparent relay: each read
  forwards what has arrived as soon as it arrives, in units of one
  pipe buffer, instead of waiting to fill a chunk. A request/response
  stream such as rsync's is no longer held back, and high-rate
  transfers no longer lose throughput to oversized read requests.

- **Pool-resident writes reach pools that are not mounted.**
  `export-iscsi-state` and `backup-settings` used to skip a state dataset
  (`<pool>/zfsutilities`) that was not mounted. Both scripts now open it
  through `state_dataset_mount` (`lib/iscsi-lib.sh`). A dataset that is
  not mounted is mounted for the run, used, and unmounted at the end; a
  mountpoint directory the temporary mount had to create is removed again,
  while one that was already there stays. A dataset that is already
  mounted is used as it is. `backup-settings --list` and `--restore` open
  the dataset the same way and never create one, so a backup on a pool
  that was unmounted afterwards still appears in the Restore dialog and
  restores normally.

- **Every pool-resident access holds a dataset lock.** Each open takes the
  dataset's write lock without waiting. A conflict skips the pool, and
  the `WARN` names the holder through the new `zfslock_conflict_holder`.
  Without the lock manager no dataset is opened: the scripts fail closed.
  A temporary mount stays when a mounted descendant sits beneath it
  (reported with a `WARN`), and a state dataset with a `legacy`, `none`,
  or unset mountpoint is now reported as a `WARN` naming the value.

- **`profile_runner` logs "Removed snapshot file" at `DEBUG`.** The line
  was `INFO`.

- **The function survey's `backup-settings` row checks a result (test
  framework).** The row ran `--list` and accepted any exit code and any
  output. It is now a bespoke recipe exercising a real backup on the pools
  the node writes to, the temporary mount of an unmounted dataset, and
  `--list` and `--restore` over a planted leftover directory.

### Fixed

- **An interrupted copy-back could not be resumed.** Through a holding
  pool, a copy-back that stopped leaves an incomplete dataset carrying a
  receive resume token. The engine refused that state as unverified and
  advised a discard. A discard at that point would have destroyed the
  only complete copy. The rebuild now resumes the receive, finishes
  without sending data again once the copy-back is complete, and refuses
  a discard after the original is gone.

- **A discard left the original out of service.** When a swap stopped
  after it unplugged a VM disk's LUN or unmounted a filesystem, a discard
  removed the state file without putting the original back. The discard
  now re-exports the LUN and remounts the filesystem.

- **Migrate… from the Datasets tab could be vetoed by the Disks tab.**
  With the Disks tab's pool selector on the root pool or an empty pool,
  Migrate… on a selected dataset refused with "Pool cannot be migrated"
  for a pool that was never chosen. The selected datasets' pool is the
  source.

- **The recovery dialog offered Finish for an unverified copy.** A copy
  still being built cannot be finished. The button now follows the
  engine's recorded phase.

- **A failed mount restore ended a swap silently.** The swap stopped
  with no message. It now reports what it could not restore and returns
  the resumable status.

- **Two library defects.** `iscsi_rebuild_torn_down` split an export
  record on colons although a target IQN always contains colons, so the
  LUN came back under a scrambled name. `archive_create_parents` could
  not hand its result to a caller variable named `created_root`, so the
  parent rollback never fired.

- **Print-once markers moved out of /tmp.** `zfscheckagainst` remembers
  its once-per-run notes under the run directory now, where only root can
  write, and the scripts that run it sweep the markers at exit.

- **A typo in a suite's call list passed silently (test framework).** The
  bash harness now fails a suite when a defined test never ran. Each
  pytest-xdist worker also gets its own lock directory, and every private
  Xvfb claims its display number under a lock, so parallel runs no longer
  adopt each other's display or contend on fixture names.

- **The prerequisite listing no longer guesses an architecture.** Without
  dpkg the listing refuses, and a remediation row shows a placeholder
  instead of `amd64`.

- **Settings backups on pools that refuse attribute preservation.**
  `backup-settings` copied files with `cp -p` and `cp -a`, which carry a
  POSIX ACL along; a pool dataset with ACLs disabled refused the copy and
  every pool was skipped. A settings file is now installed by its content,
  with its mode and optional timestamps applied one by one, never carrying
  an ACL, and every refused `zfs`, `cp`, or `mv` step reports the tool's
  own error text. The nightly log no longer carries the offline-pool line
  of each deliberately offline pool.

- **A pool-resident write could land on the boot disk.** The state
  dataset's mountpoint was accepted whenever a directory existed at its
  path, so an unmounted dataset with a leftover directory took the write.
  Every open now checks with `findmnt` that the path leads to the mounted
  dataset itself; a leftover directory or a shadowed mount is refused with
  a `WARN`. The EXIT-trap cleanup backstop for temporary mounts is armed
  once per process.

- **Lab pool staging refreshes the package lists (test framework).** The
  staging script installed `parted` without `apt-get update`; stale
  template lists now refresh before installing.

## 0.144.0

*Released 2026-11-24*

### Added

- **Busy survey world (test framework).** The function survey's `busy`
  world variant stages the same aged, populated world as `lived-in`
  and then runs one bounded real operation in the background while
  the randomly drawn actions land: a paced `zfsdailybackup` full send
  into a survey-owned receive tree (rate-limited through the product's
  own transfer pacing, so the lock-held window lasts seconds to about
  a minute), falling back to a scrub when the backup cannot hold. The
  operation starts after the world and the GUI environment are staged
  and is joined or killed before the wrap-up, so items meet real
  dataset locks — the contention surface a sequential survey cannot
  reach.

- **Acquire-or-refuse verdicts under load (test framework).** For the
  survey rows whose prey can meet the background operation's locks
  (and only in busy runs), the clean holder-naming lock refusal — the
  product's documented contract for contended datasets — counts as a
  pass. Every other row keeps its strict verdict.

- **End-of-run invariant sweep (test framework).** Every survey run
  now ends with a judged sweep of the whole lab, after the items and
  before the scratch world is torn down: all pools healthy, the pinned
  config still valid, the lock directory empty, no stray transfer
  holds or `/tmp` litter, and a recorded verdict for every drawn GUI
  item. Per-item verdicts say whether each action worked; the sweep
  says whether the actions together left the system intact — it is the
  oracle for cross-item damage, and its findings fail the run without
  ever skipping cleanup.

- **GUI-leg order safety and leak visibility (test framework).** When
  a row-needing widget interaction meets an empty store, the survey
  probe clicks the page's own Add control to create the row first
  (bounded to three creations per page per run, dialog answers
  unchanged) — pages whose rows come from config or system state keep
  their blocked verdict, because cold-start emptiness is coverage. The
  probe also samples its resident memory and open file-descriptor
  count across the run and reports the trajectory; growth is
  report-only and becomes a findings row, never a verdict.

- **Pool-resident settings backups.** The settings live on the OS disk:
  the main config, the backup profiles, and the administrator files
  under `/etc/zfsutilities`. An OS-disk loss takes them all while the
  pools survive. The new `backup-settings` command writes a dated copy
  of the whole set into `<pool>/zfsutilities/settings-backups/` on every
  online pool. That dataset family also holds the iSCSI state map.
  Two-node hosts write to the configured pools; single-node hosts to
  every online pool. An offline pool is skipped with a note, and a host
  with no online pool reports `FATAL` — backups are pool-resident.

- **Settings backups keep themselves current.** Each backup carries a
  `manifest.json`, and file modes survive the round trip, so the mail
  credentials file stays root-only. A short `flock` keeps backup and
  restore runs from interleaving. Entries older than the configured
  retention are pruned on every run (35 days by default).

- **Settings restore.** `backup-settings --list` prints the available
  backups as `timestamp|pool|file-count`, newest first.
  `backup-settings --restore <timestamp>` first stages the current
  settings aside under `settings-pre-restore/`, then copies the chosen
  backup back to its live locations. Profiles merge: a same-name file
  is replaced, the others stay. The iSCSI state map is deliberately
  not part of the set.

- **A nightly settings backup.** The scheduler's cron drop-in carries a
  daily `backup-settings` line (00:17 by default, off the top of the
  hour), written at GUI startup and at the start of every scheduled
  run. The new `settings_backup` config section holds the retention
  and the nightly time; the GUI has no page for it.

- **GUI Settings menu: Backup Settings... and Restore Settings...** The
  same backup on demand, and a restore with a picker and a confirmation.
  After a successful restore the GUI reloads its configuration; restart
  it to refresh every page.

- **Function-survey full-function legs (test framework).** The survey's
  default world is `lived-in`. `zfscleanup` and `zfsdailybackup` also
  run a leg with no overrides. `zfscleanup` really deletes under
  retention over the aged ladder. `zfsdailybackup` runs the
  site-adapted daily-backup pair end to end: snapshot, pulls, send,
  prune. A `world-staged` checkpoint reverts the world after each leg;
  a failed revert builds the identical world again.

### Fixed
- **The Pools page's Export action now prepares a pool before touching
  it.** Export used to run `zpool export` bare and engage the blocker
  machinery only after the attempt failed. Every export now goes
  through the same proactive gate the Migrate Pool cutover has:
  filesystems that are safe to unmount are unmounted, removable
  holders (running VMs, iSCSI LUN exports, NFS/SMB shares, busy
  processes) are offered the per-holder removal approvals up front,
  and a pool that is still held is refused with a dialog naming each
  blocker — a bare export is never attempted. The reactive diagnosis
  and recovery remain as the backstop for holders that appear or hide
  between the gate and the export itself.


- **The Ctrl-click wiring suite runs hermetically on CI.** The suite
  added in 0.143.0 failed on builders without the production state
  directory (a `PermissionError` at import) and passed on dev hosts
  only because the real profiles directory supplied a same-type
  profile. Its state directory is now fenced to a private temp dir
  with the profile list seeded per test — order-independent under
  parallel workers. (Shipped first as the `v0.143.1` CI-repair point
  tag; recorded here because that tag carried no changelog entry.)


- **Test-load flake fences.** The zlm suite's fabricated lock holders
  now wait for the holder process's exec on every site that stages
  one (three sites skipped the wait — under full-suite parallel load
  the stale-lock reaper could momentarily see the parent's command
  line and reap a lock the test had just written); the migrate-holds
  fixture's `mkstemp` redirect is scoped to the product's own
  `migrate-holds-` staging so the lock manager's lock staging is never
  redirected into a directory the fixture deletes; and the logging
  suite's older tests source the repository's own `bashinit` instead
  of whichever lane the home-directory link points at.


- **Manifest stores no longer stall pruning.** A Backup step that sends
  part of a pool to another pool keeps its property-manifest store beside
  the mapped datasets, where no Checkagainst row reached it. Its
  snapshots then met the interactive confirmation, which scheduled and
  GUI prunes answer by keeping them, so the store's snapshots were never
  pruned. Such a step now derives a Checkagainst row for its store. The
  store's counterpart never exists on the source side, which settles the
  check as "not common", and the snapshots are pruned by policy like any
  other dataset's. Pool-level steps, and steps whose destination names
  the full mapped path, need no extra row.


- **Checkagainst logging repeats once per dataset, not once per
  snapshot.** The no-entry warning, its "enteries" spelling corrected,
  and the "all matched counterparts absent" verdict now log once per
  dataset per run. The repeats appear only with verbose logging. A
  cleanup of several hundred store snapshots used to print the absent
  verdict for each one.


- **The bottom log panel's search survives a re-render.** Toggling Short
  Prefix or changing the level filter rebuilds every line. The active
  search now re-marks its matches at their new positions, so the
  highlights, the counter, and Previous/Next agree with the text. The
  Logs-tab search likewise resynchronizes when a long-running log forces
  the viewer to trim its oldest text.


- **Disks tab tints land on the member's own row.** A partition member
  of a pool or vdev tints its partition row, and a whole-disk member
  tints its disk row — the row that carries the pool name in the Pools
  column. A partition used to tint its parent disk. The enclosure tint
  still lands on whole disks.


- **Daily backups on two-node sites: the compute host was never
  resolved.** `zfsdailybackup` and the `rsync-dailybackup` template
  defined the storage and compute host names only in single-node mode.
  A two-node run left `compute_host` unset: a stock run degraded to a
  failed-pull warning, and a strict-mode site copy died "unbound
  variable". Both resolve the host pair in either node mode now.
  `zfsdailybackup` loads its node configuration through `node-lib.sh`,
  so a missing or incomplete configuration stops the run (exit 1) with
  the install hint.


- **The daily backup's prune step aborted under strict mode.** The
  shipped `rsync-dailybackup` template turns strict mode on when
  `zfsdailybackup` sources it. The prune chain then stopped with
  "unbound variable" before deleting anything. The orchestrator now
  restores its documented non-strict mode after that source and again
  before the prune leg. `zfscleanup`, `zfsretain`, `zfsdelsnap`, and
  `zfsmassdelsnaps` also tolerate a strict caller on their own.


- **Guest address discovery in two-node labs (test framework).** A
  rediscovery after a guest restart could return the lab's static
  point-to-point address, which the development host cannot route.
  Discovery skips that pair and returns the management address.


### Changed
- **Config schema version 33.** The config migrates from 32 to 33 on its
  first load, which adds the manifest-store rows to the stored
  Checkagainst table. The pre-migration copy is archived under
  `config-archive/`. Older releases warn on a version-33 config and load
  it anyway. A Backup or Offsite section of the wrong type in a
  hand-edited file — `null` where a list belongs, a row that is not an
  object — derives no rows instead of stopping the load.


- **The Disks tab reads Enclosures, Disk Inventory, Pool Topology.**
  The Enclosures section moved to the top. It still shows when no
  enclosure is present.


- **`zfsretain` dry runs no longer print a banner.** The line `INFO: Dry
  run: shows what a real run would delete.` is gone; it printed once per
  dataset. The Retention guide states what a dry run evaluates and what
  it cannot model.


- **The cron drop-in exists on hosts without schedules.** The scheduler
  creates `/etc/cron.d/zfsutilities` when an active profile exists or
  the nightly settings backup is on (the default). The file used to
  appear only with an active profile.


- **Config version 34.** The config migrates from 33 to 34 on its
  first load, which seeds the `settings_backup` section — retention and
  the nightly schedule, with user-set values preserved. An earlier
  build that reads the newer config warns, keeps an archived copy, and
  loads it.

- **`state_dataset_mountpoint` lives in `iscsi-lib.sh`.** The helper
  moved out of `export-iscsi-state`, so the state map export and the
  settings backup share one resolver.


- **Survey replay conflicts (test framework).** Only a world requested
  explicitly (`--world` or `ITF_SURVEY_WORLD`) can conflict with an
  archive. An unset setting takes the archive's world.


### Tests
- The Checkagainst row derivation tolerates a section, a list, or a row

  of the wrong type. The tolerance is pinned at three levels — the
  derivation, the 32→33 migration, and a real config load of a
  hand-damaged file — and each level fails against the previous code.


- The Python manifest-store row is checked against the bash

  `propmanifest_dataset` it mirrors, so the two cannot drift apart.


- The print-once marker sweep is pinned for both callers: a `zfsretain`

  dry run in a child process, and `zfsdelsnap` with every marker.


- The checkagainst suite gains the all-absent verdict with two

  counterparts and the once-per-dataset behavior of the no-entry warning
  and the all-absent verdict.


- New suites for `backup-settings` (shell) and the GUI's settings

  backup and restore handlers (Python). They cover the retention, the
  argument checks, the housekeeping step, the nightly cron line, and
  the config section's seeding and migration.


- Strict-caller regressions across the prune chain (`zfscleanup`,

  `zfsretain`, `zfsdelsnap`, `zfsmassdelsnaps`), and two-node host-pair
  resolution tests for `zfsdailybackup` and `rsync-dailybackup`.


- Survey journey suite: the world checkpoint, revert, and rebuild

  paths, and both full-function legs. The tracked sample archive is
  regenerated for the default world.


- The docs-integrity suite fails on an untracked, non-ignored entry

  directly under the repository root.


- The cron output-silencing tests opt their seeded config out of the

  nightly backup. The `zfsdailybackup` suite points its snapshot-name
  reservations at the suite's run directory.


### Documentation
- The messages catalog drops the row for the removed dry-run banner and

  notes the once-per-run logging of the rc 5 warning and the rc 4
  verdict.


- The bash modules guide documents the manifest-store row and when it is

  derived. The GUI guide's Checkagainst section describes the third row,
  and its Disks tab sections follow the new order and tint rule.


- The developer guide's data-structures page shows schema version 33,

  names the real migration function, and states that a migration must
  never raise. coding-policies.md carries the same rule.


- GLOSSARY gains *print-once marker* and extends *property manifest*.

- Commands guide: the `backup-settings` page, and `zfsdailybackup`'s

  flow, return codes, and node-configuration handling.


- GTK GUI guide: the Settings-menu pair, a "Settings backup and

  restore" section, and the nightly line in the schedule notes.


- Developer guide: the `settings_backup` config object and the settings

  backups layout; the scheduler's settings line; `node-lib.sh` in the
  bash modules guide and `state_dataset_mountpoint` under
  `iscsi-lib.sh`; the host-pair resolution on the two-node config page.


- Messages catalog: the `backup-settings`, Settings-menu, and scheduler

  rows, and `node-lib.sh`'s fatal lines under `zfsdailybackup`.


- Integrated-testing docs: campaign plans, the finding-to-repair loop

  as six steps, and the requirements-register seeding process; the
  survey's full-function legs and world lifecycle.


- Testing guide: the suite catalog lists every suite on disk.

- GLOSSARY gains *campaign*, *finding*, *journey*, *marker*, *repair

  plan*, *requirements register*, and *settings backup*.

## 0.143.0

*Released 2026-11-23*

### Added

- **Function-survey world variants (test framework).** The randomized
  function survey now names and seeds the guest state it surveys:
  `thin` (the cold-start scratch world every earlier run used) and the
  new `lived-in`. A lived-in run stages an aged, product-named snapshot
  ladder — over-retained snapshots, an offsite pair old enough to be
  removal-eligible, selective holds, a clone, and two real backup runs —
  by walking the lab guest's clock backward and forward, then seeds
  populated config rows (per-pool retention policies, backup and offsite
  steps, inactive schedule profiles) so the surveyed pages and commands
  meet real state instead of cold-start emptiness. The world is archived
  with its seed, staging date, and a digest over the plan; a replay
  rebuilds the identical world, a conflicting explicit variant is
  refused, and a digest the current planner cannot reproduce is refused
  as planner drift.

- **Deeper survey coverage for eight commands (test framework).**
  `zfsresume` validates a real resume token from a truncated receive,
  `zfsdelallsnaps` runs its hold-release flow against a held-and-cloned
  snapshot, the two-node VM-disk commands run full flows on lab scratch
  disks, and `zfscleanup` / `zfsdailybackup` run a real retention
  dry-run and a real send — where earlier surveys exercised only those
  commands' argument validation.

- **Migrate Pool cutover is verified, gated, and prepared.** The cutover
  now runs as three phases — copy, catch-up, destructive — and the
  destructive phase starts only after four gates in order: an enforced
  quiesce check (`written@cutover` per dataset; a pool still receiving
  writes is refused with a dialog naming each writer and amount, and an
  unreadable answer defers too), the running-VM warning, an explicit
  disruptive-steps confirmation that lists every remaining step, and a
  proactive export preparation that unmounts the pool's filesystems and
  refuses with a blocker dialog while anything still holds it. A bare
  export is never attempted.

- **Disks tab: one selection and enclosure correlation.** Selecting a
  row in any of the tab's three tables deselects the other two.
  Selecting an enclosure tints its member disks in the inventory and
  every topology device residing on them, and expands the pools holding
  them so no tinted row hides; emptying the selection restores the
  pool baseline.

- **Every table cell ellipsizes with a full-text tooltip.** All
  remaining tree views — pages and dialogs — now end-ellipsize their
  text cells and show the cell's full text on hover where it clips.
  Views whose visible column order differs from the store use a
  per-column map, and the apply-profile picker's deliberately wrapped
  Description column stays tooltip-free. Column-heading tooltips are
  now active across the full heading width (the heading button is armed
  when realized), not just the title text strip.

- **One-click Ctrl-click deselection.** Every table in the GUI needed two
  Ctrl-clicks to deselect a row: stock GTK 3 skips the selection toggle
  when the table does not already hold keyboard focus, and GTK only grabs
  focus after the first click. Every selectable table is now wired to
  grab focus on the press itself, so one Ctrl-click deselects
  immediately — everywhere: Datasets, Dashboard, Schedule, Pools and the
  Scrub Manager, Disks, Logs (both lists), Retention, Backup, Offsite,
  Checkagainst, and the picker dialogs. Two audits keep new tables from
  regressing, and a realized-window check would catch GTK itself
  changing this behavior.

- **Modal dialogs dim the rest of the GUI.** While a modal dialog is
  open, every other window the GUI is showing fades to mark it disabled,
  returning to normal when the dialog closes — including dialogs stacked
  on dialogs. The dimming relies on desktop compositing (on by default
  on most Linux desktops); without it the other windows simply keep
  their normal appearance and still cannot take input.

- **A mount-order warning on the Datasets page.** When mounted datasets
  cannot be reached through their mountpoint paths, the Datasets page
  now shows a warning banner above the tree stating how many datasets
  are affected and pointing at the Dashboard, whose Warnings list names
  each one and whose **Repair Mount Order** action fixes them. The
  banner re-checks on every refresh and disappears once the repair
  succeeds.

- **Every stored log line names the host that wrote it.** Lines in
  session logs, the cron log, and the rsync pull log now carry a
  `[hostname]` tag right after the timestamp, so on a two-node site a
  line read anywhere — GUI viewer, report, or paste — always says which
  node wrote it. Older log lines without the tag keep working
  everywhere.

### Fixed

- **Two-node installer SSH verification retries.** The installer's
  SSH-key verification between the storage and compute hosts now retries
  each probe for up to a minute, so a peer host that is still booting no
  longer fails the installation; a wiring failure that survives the
  window still stops the installer with the key-setup fix. The test
  framework's two-node lab wiring gained the same bounded retry for its
  first-connection step, which showed the same boot-readiness race
  under load.

- **Survey tooling fixes (test framework).** Dash-named commands'
  bespoke recipes dispatch now (their earlier green verdicts were
  vacuous); the GUI probe reads the editable-cell property through
  GTK's property interface and walks every view on stacked pages; the
  single-node survey journey sources its lab library again; and the
  survey sampler's default tree resolves to the repository root.

- **Absent counterparts no longer strand pruning.** A counterpart
  dataset missing on an online pool — a destination-only store, or a
  source removed by archiving — used to warn and fall through to the
  interactive-confirm verdict, which non-interactive prunes treat as
  keep: the manifest store's own pruning would have been stuck. An
  absent-only match set is now a firm "not common" verdict (see
  Changed), each absent dataset is logged once per run at `INFO`, and
  deletion proceeds.

- **Property replay picked the wrong snapshot family.** Choosing the
  newest snapshot by name is prefix-blind across families
  (`offsite-…` outranks `dailybackup-…` regardless of date); the exact
  generation is now the newest by creation time, and the newest
  manifest file is the one with the newest mtime (byte order only
  breaks ties).

- **Blocksize column read as sector sizes.** Pool rows in the Pool
  Topology now show the pool's ashift-based blocksize with its
  derivation (e.g. `4096 bytes (ashift 12)`), device rows show that
  disk's physical sector size, and group rows show `-`.

- **The Log Viewer's path line no longer highlights itself.** Stock GTK
  selects a selectable label's whole text when it gains focus; the
  focus-driven select-all is disabled app-wide, while click and drag
  copying still work.

- **Scrub profiles no longer give up while a backup holds its scrub
  pause window.** A backup pauses scrubs on its pools for the length of
  a copy step and resumes them afterwards; the scrub profile's
  ten-minute patience used to expire in the middle of that window and
  log a confusing timeout. The scrub profile now waits without limit
  while any other profile is running, and its timeout warning — when
  nothing else is running — names the pools that stay paused. Scrub
  profile messages are also no longer written twice into the session
  log, and a timeout no longer ends with a contradictory "complete"
  line.

- **Scrub and retention run logs are reachable from View Log.** Those
  scheduled runs' session logs were classified into the Logs tab's
  Miscellaneous list, which the Dashboard's **View Log** (main list
  only) could not search — the button answered "Log entry not found"
  although the file existed. Both types now appear in the main list.

- **Property-manifest stores are pruned like the datasets they
  describe.** The GUI/scheduler backup prune step never named the
  manifest store, so its generation snapshots accumulated forever, and
  nothing anywhere deleted stale manifest *files*. The prune step now
  adds each step's store to the prune list when it exists, and retention
  sweeps the store's files so a file lives exactly as long as its
  generation snapshot. Both self-heal existing backlog on the first run
  after the upgrade; a store whose snapshots are gone has its files
  cleaned up on the next retention pass.

- **Desktop notifications work from the normally-launched GUI and from
  scheduled runs.** The desktop user resolution only understood
  `SUDO_USER` (terminal sudo) and the X11 socket owner (dead where the
  display manager runs Xorg as root). Resolution now also reads
  `PKEXEC_UID` — set by the GUI's own pkexec launch path — and the
  active graphical session from `loginctl`, which covers scheduled root
  runs and Wayland sessions too.

- **The Alignment view no longer reports PVE as missing where no PVE
  can exist.** On a single-node site without Proxmox the VM layer is
  absent by design; the availability note, VM-row details, and findings
  now stay silent about PVE instead of calling it unavailable. While the
  (slow) alignment gather runs, the refresh indicator reads
  **Refreshing — Please be patient.**

- **The Dashboard pool list sorts alphabetically**, ignoring case, instead
  of showing `zpool list`'s uppercase-first order.

### Changed

- **`zfscheckagainst` exit code 4 broadened.** "Not common with any
  counterpart" now includes the case where every matched counterpart
  dataset is absent (missing on an online pool) — nothing protects the
  snapshot, so deletion may proceed. Callers that treat 0 and 4 alike
  (as `zfsdelsnap` and the Retention preview already do) need no
  change. An absent counterpart never overrides a different row's
  offline/locked verdict (6) or last-common verdict (7).

- **The holding pool is never exported during a migration cutover.**
  The plan's holding-pool export step is gone; the holding pool stays
  online for the whole cutover, so the VMs it serves keep running.

- The Miscellaneous Logs table carries no tooltips at all — not on its
  title bar, headings, or cells — except the hovered cell's own clipped
  text, like every other table.

- The Migrate Pool bandwidth-limit tooltip states the effective-cap
  rule (the minimum of the limit and the involved enclosure limits).

- Boot-disk hiding messages in the disk inventory moved from `VERB` to
  `DEBUG`.

- **The Datasets page no longer has a Repair Mount Order button.** The
  button asked the operator to decide that a subtree needs mount-order
  repair from a selection — knowledge the operator does not have — and
  the unmount/remount churn it caused was disconcerting. The Dashboard
  detects unreachable mounts itself and offers the repair; the new
  Datasets-page banner points there.

- **Scrub logging uses one vocabulary.** All scrub lifecycle lines now
  follow "Scrub \<verb\> on 'pool'" with a qualifier where needed
  (`(external)` for transitions the queue observed but did not perform,
  `(was paused)` for paused pools whose scrub ended), external
  transitions are logged at INFO instead of VERB so they are visible at
  the default level, and the stray word "pool" is gone from the
  queue's action lines.

- **The GUI's short-prefix log display shows the time only** — no date,
  host tag, or source location; the long form still shows everything.

### Tests

- Cutover gates scripted end to end: written-since refusal with
  Re-check/Defer, recheck passing after writers stop, unverifiable
  quiescence deferring, declined disruptive confirmation, and export
  preparation (clean pass, unmount sweep, failed unmount, surviving
  blockers); the three-phase step builder and the absent holding-pool
  export pinned in the plan suite and golden.

- Absent-counterpart trio in the checkagainst suite (absent-only
  verdict, `INFO` once then `VERB`, absent plus offline still blocks);
  replay-props exact-generation picks by creation time and manifest
  newest-file by mtime with byte-order tiebreak.

- Disks-page one-selection law and enclosure tint (deselection both
  panes, member tinting, multi-pool expansion, baseline restore,
  refresh re-tint); Blocksize rendering per row kind; column-map
  routing; heading-button realize wiring; the Miscellaneous-list
  no-tooltip guard; per-view ellipsis wiring across the affected
  suites; the realized check pins the migrate-picker geometry and the
  real Disks-page heading buttons.

### Documentation

- GTK GUI guide: the cutover gates in order (holding pool never
  exported), the Disks tab's one-selection law and enclosure
  correlation, the Blocksize column meaning, and the tooltip
  carve-outs for the Miscellaneous table.

- Messages catalog: the absent-counterpart `INFO` rows, the migration
  quiesce/export-preparation rows, and the restructured cutover
  section; the bash modules guide documents the absent-counterpart
  verdict and the broadened rc 4; the Python modules guide documents
  the three-phase migration and the quiesce-oracle repository methods.

- GLOSSARY gains *ashift*, *counterpart dataset*, *physical sector
  size*, and *quiesce*.

## 0.142.0

*Released 2026-11-17*

### Added

- **Same-PID lock conversion.** A process that already holds a dataset
  lock and asks for a stronger one (`r` → `w` → `x`) gets the lock
  upgraded in place: the lock file is rewritten after the normal
  conflict check, with no release and re-acquire in between. A weaker
  request keeps the stronger held lock. The two-node agent learns a
  `convert` subcommand so forwarded locks convert on the storage node
  too; while only one node runs this version, the lock simply keeps its
  previous strength (with a note in the log) instead of dropping.
- **iSCSI authority files are now lock-protected.** Every edit of
  `expected-backstores.txt` and `iscsi-encrypted-luns.conf` — by the
  VM-disk lifecycle commands, `safe-iscsi-save`, `repair-iscsi-luns`,
  `reconcile-iscsi-state`, or the GUI — runs under a shared file lock,
  so concurrent operations can no longer lose each other's entries.
  Regenerations re-list the live targetcli state inside the lock, and
  removals write through a temp file so readers never see a half-written
  file.
- **Checkagainst fences concurrent deletions.** `zfscheckagainst` takes
  short-lived shared read locks on the candidate snapshot's dataset and
  on every counterpart it consults. A dataset that is busy (locked by
  another operation) is treated exactly like an offline pool: the
  deletion is blocked for safety and the warning names the holder. The
  check never waits, so two prunes on mirrored trees can refuse each
  other but never deadlock; each catches up on its next run.
- **Transactional scrub-queue state.** Every scrub-queue change — from
  the GUI's Pools tab, the Dashboard, or a scheduled scrub profile —
  now runs as one locked reload-modify-save cycle on
  `scrub_state.json`. A change made in one place can no longer be
  overwritten by a stale copy in another. On the rare busy cycle the
  queue logs a warning and skips; state converges on the next refresh.
- **ITF mint template profile.** A fourth baseline template for the
  integrated test framework: Linux Mint 22.3 "Zena" Cinnamon, a plain
  desktop-OS leg with no product install, for journeys that exercise
  the GUI's first-time-user path. The ubiquity preseed rides a patched
  casper initrd (Mint never fetches network preseeds outside netboot),
  and because Mint's automatic installer finish never runs the
  post-install hook, provisioning happens in a serial-driven boot the
  driver fully controls. Opt-in via `ITF_MINT_ISO_URL` /
  `ITF_MINT_ISO_NAME` in the site config.

- **Managed-pool scope (GUI).** Every page except the Pool Registry table
  on the Pools tab now lists and acts on **managed pools** only — pools
  that are both **registered** (in the pool registry) and **online**
  (imported, whatever their health: a DEGRADED pool counts, IMPORTABLE
  and OFFLINE do not). Unregistered pools appear nowhere else: pickers
  never offer them, the Dashboard reports them as counts pointing at the
  Pools tab instead of naming them, and the Scrub Manager never adopts
  an externally started scrub on one. Saving a config or profile that
  names an unregistered or offline pool is refused with the pool named;
  at run time, scheduled profiles skip the affected steps or pools with
  a `WARN` naming the pool and run the rest. The wipe safety fence still
  reads full pool membership, so the filtered display never weakens it.

### Fixed

- **Restores hold the destination lock through the destroy.** A forced
  full copy used to release its destination write lock around the
  destructive preparation and re-acquire it afterward. The lock is now
  held continuously — the destroy step's lock converts the write lock
  in place — so a second restore targeting the same destination can no
  longer slip a destroy in between. Two restores still serialize on the
  one lock.
- **The rsync log's daily reset no longer lands under a live run.** The
  once-per-day truncate of `rsync-backup.log` takes an exclusive lock,
  and every append (including the bash-side `rsync-pull.log` twins,
  local and over ssh) holds the shared lock for its append window. A
  midnight reset now waits for running backups instead of erasing their
  in-flight output.
- **Checkagainst's busy-counterpart report.** The accumulation of
  locked counterpart datasets in the refusal warning never executed
  (a broken line continuation made bash treat the text as a command);
  it is fixed and now covered by a regression test. A follow-up repair
  fixes the list's duplicate check: counterpart names that prefix one
  another (`pool/data` and `pool/data2`) are now all named instead of
  the shorter one being swallowed.
- **Scrub pause and resume are judged by the pool's state, not the
  zpool client's return.** The pause and resume ioctls can block
  in-kernel for tens of seconds under load and still complete after the
  client gives up; a timed-out pause used to go uncounted, so the
  post-step resume never ran and the scrub stayed stranded at its pause
  point. The manager now polls the live scrub state for up to two
  minutes after issuing the command: a slow transition still counts,
  and a client that timed out while the state landed logs a note
  instead of a failure.
- **Partitioned disks no longer borrow their partitions' pools.** A
  disk with partitions is never itself a pool member: the partition
  rows carry the pool names and the disk's own row stays pool-less.
  Selecting such a disk row no longer tints pool topology; the wipe
  fence still reads the partitions and refuses while any sibling is in
  use.

- **DEGRADED pools were missing from the Retention prune list** — only
  pools with health exactly `ONLINE` counted as online. Rows now carry
  the pool's live health from `zpool list`.
- **Disks-page dialog tables stretched and crushed.** A short picker
  table expanded to fill an enlarged dialog window, and short scrolled
  dialogs crushed their capped tables toward the cap floor instead of
  scrolling. Tables now hug their rows (up to the twenty-row cap, then
  scroll inside), the window carries the overflow, and the Manage Pool
  Profiles dialog became a scrolled window.
- **The Detach button was enabled for nodes that cannot be detached.**
  It now greys out with an explanatory tooltip unless the topology
  selection is a mirror vdev, one of its members, or empty (the dialog
  is the picker); the dialog's own checks are unchanged.

### Changed

- **`zfscheckagainst` exit code 6 broadened.** "Deletion blocked for
  safety" now covers a counterpart that is locked by another operation
  in addition to a counterpart pool that is offline. The accompanying
  warning names which datasets are locked and who holds them, and
  `zfsdelsnap`'s summary line reads "counterpart unavailable (offline
  or locked)". Callers that treat rc 6 as retry-later need no change.
- **Scrub-queue mutators reload persisted state.** Every mutator
  re-reads `scrub_state.json` under the lock before mutating, so
  programmatic arrangements made only in memory are replaced by what is
  on disk. The GUI and profile loops drive the queue through one
  transactional reload+tick cycle.
- **GUI reads of the iSCSI manifest and encrypted-LUN config take the
  shared file lock**, so the Dashboard never observes a mid-rewrite
  state of either file.

- The Retention prune list with an **empty registry now lists nothing**
  — the old fallback to all online pools is gone (the `zfscleanup`
  command keeps its own fallback).
- Dashboard pool-identity warnings no longer name pools that are not in
  the registry; count-based warning rows point at the Pools tab instead.
- The create-pool wizard's name-collision check also covers registered
  (possibly offline) pool names, so a registered name cannot be shadowed
  by a freshly created pool.
- Several warnings reworded for the scope policy (`No managed pools to
  grow/maintain/migrate`, scrub-button refusals, `not imported — cannot
  watch` for IMPORTABLE/OFFLINE watch rows).

### Tests

- Same-PID conversion matrix in the bash and Python lock-manager
  suites; the remote agent's `convert` subcommand (strengthen, refuse
  weakening, refuse stale, refuse paths outside the lock directory);
  the full-copy destination lock held continuously through the destroy.
- Checkagainst lock refusals (busy source, busy counterpart, multiple
  busy counterparts, another row verifying); lock-before-enumeration
  ordering in `zfsretain`; the iSCSI lib helpers serialize, block while
  the lock is held elsewhere, and lose no concurrent appends; the
  truncate-waits-for-appender race in the backup runner; scrub-queue
  transactions lose no entry and skip cleanly on contention. Nine
  command-builder goldens regenerated for the rsync lock wrappers.
- ITF mint coverage: site-config validation, driver selectors, the
  mint boot flow (no HTTP seed, real VGA device, patched initrd), the
  provision-boot gates, the template stamp/freshness/build threading,
  and the Cinnamon boot gate.
- Scrub pause/resume judged by state poll: timeout-but-confirmed cases
  for the wrapper and the coordinated paths, plus the slow-flip window;
  Disks-page partition rows keep their pool names and the wipe fence
  refuses on a partitioned disk; the ubuntu and mint baseline template
  names join the itf guard's protected set.

- Managed-scope coverage across the GUI suites: the scope helpers and
  endpoint parsing (placeholders, remotes, absolute paths), the shared
  refusal gate including its fail-safe direction when the pool listing
  fails, per-page save/run refusals, the count-based Dashboard identity
  warnings, the managed health grid, registry-gated scrub adoption, the
  watch-window not-imported skip, and the profile-runner skip+WARN plus
  fail-closed pool listing.
- New realized-sizing suite (child process on a private Xvfb display)
  locking dialog-table geometry: row-hugging pickers, the twenty-row
  cap, and windows that scroll; the shared dialog factory's NATURAL
  vscroll policy asserted directly.
- Detach mirror-membership gate truth table, including compute-host-gate
  precedence.
- The new Backup save-gate test caught the gate reading the collected
  dict-shaped steps as list rows — a `KeyError` on every Backup save
  with send/receive steps — fixed before release.

### Documentation

- *Concurrency and Collision Risks* rewritten: every scenario now
  states its fence, the severity table is green across the board, and
  the old "do not run X while Y" workaround guidance is replaced by
  operational guidance for the three warnings an operator may actually
  see. The lock-manager guide gains a Same-PID Lock Conversion section
  and the remote agent's `convert` subcommand; the file-lock table in
  the data-structures guide lists the three new lock files.
- GLOSSARY gains *casper*, *ubiquity*, *dataset lock conversion*,
  *worktree*, *Wayland*, *Product*, *Lane*, and *Tree*; the profile
  guide documents that running `zfsscruball` alongside managed scrubs
  is safe.
- The data-structures and integrated-testing guides were rewritten to
  the documentation writing rules with every claim re-verified against
  the tree; the architecture guide gained five C4 diagrams (system
  context, containers, components, deployment) under C4-ordered
  sections.

- GTK GUI guide: a new **Pool scope** section plus per-page scope notes,
  the universal table rule for Disks-page dialogs, and the Detach
  button-gating paragraph.
- Data-structures guide: the `pools` key (the pool registry) policy;
  architecture guide: the `feature_config` scope helpers row; testing
  guide rows for every extended suite.
- Messages catalog rows for each new or reworded `WARN`/`FATAL`; three
  glossary entries (managed pool, online, registered).

## 0.141.0

*Released 2026-11-11*

### Added

- **ITF live run reports.** Every `report.md` line now carries a UTC
  timestamp, and long activities — a guest install, a serial-console
  watch, a poll loop, an upgrade run — open with a `**START**` line the
  moment they begin. A journey watched mid-flight now shows what is
  running right now, not just what already finished. START lines are
  annotations only: they never land in `steps.tsv` and never move the
  pass/fail counters, so `itf watch` and the guest-sweep verdict keep
  their one-row-per-completed-step contract. Helper live-reports only
  inside a run and keep stdout clean for callers that capture a VMID or
  an address.
- **`log_verb` (bashinit).** The single-message mirror of
  `with_msg_level`: a `VERB:`-level detail that stays off the terminal
  by default while the session log keeps it. An explicitly chosen
  `ZFSUTILITIES_MSG_LEVEL` always wins — `VERB`/`DEBUG` reveal the
  message, `INFO`/`WARN`/`FATAL` hide it, and an unset or invalid gate
  never gates.
- **`smartctl_rc_reasons` (disk_repository).** Decodes smartctl's
  exit-status bitmask into its set bits ("disk failing, error-log
  entries"); unknown bits are named by mask value so the phrase never
  hides information. The GUI's SMART Details warnings use it to say
  *why* smartctl flagged a disk or produced no report.

- **Dashboard Tasks: live rows pinned at top, never dropped mid-run.**
  Running and waiting tasks always sit above the completed ones, sorted
  ascending by start time (longest-running first), while completed rows
  stay newest-first below. A live task the collectors momentarily stop
  reporting keeps its last-known row for up to two consecutive missed
  refreshes and is dropped the moment its completed entry appears, so a
  refresh landing in a collector's blind window no longer erases a task
  that is still running.
- **`tests/pty_run.py`.** A test helper that runs a child with a
  pseudo-terminal on stdin and plays a scripted conversation against it
  (expect/send/end-of-input steps, bounded by a timeout). Terminal-gated
  code (`[[ -t 0 ]]`) was invisible to every suite — their stdin is a
  pipe — and can now be exercised in `gui` shape (PTY stdin, piped
  output, like the GUI's job runner) or `terminal` shape (all descriptors
  on the PTY).

- **Conveyance self-test (Disk Inventory → Surface Test).** A third
  surface-test type, offered only when the drive's firmware supports
  it: `smartctl -c` prints the conveyance recommended polling time only
  for supporting drives, so its presence doubles as the support check.
  The rebuilt dialog shows each type's description together with the
  drive's own estimated run time (from those recommended polling
  times), wraps its text at a fixed width, and caps the dialog at
  560 px.
- **GUI Settings menu.** The menu bar now runs File, View, Settings,
  Help. Settings holds **Notifications…** (moved from File) and
  **Documentation Editor...** (moved from Help, where it was "Set
  Documentation Editor..."); File is Quit only. Handlers are unchanged.
- **ITF linked clones.** Journey guests clone from the post-install
  baseline template as LVM-thin snapshots — metadata-only and instant
  instead of an allocated-block copy. `ITF_CLONE_MODE=full` in the site
  config opts back into copies for guest storages without linked-clone
  support. The link is not tracked in volume IDs, and a thin snapshot
  keeps its blocks after the template's base volume is destroyed, so
  template rebuilds still cannot break a running journey's guest.

### Fixed

- **Failing disks no longer masquerade as `n/a`.** smartctl's exit
  status is a bitmask, and the bits that matter most — failing health,
  prefail attributes, error-log entries, self-test errors — accompany a
  *full report*. The old `rc != 0 → n/a` gates threw away exactly those
  reports: a failing disk showed blank health and an empty details
  dump. Health, wear, and details are now parsed whenever smartctl
  printed output; the `FAILED!` verdict's trailing bang is treated as
  punctuation. In the GUI, a WARN naming the flags precedes the dump of
  a flagged report, and a missing report produces a WARN that names the
  exit reason (`device open failed`, `SMART command failed`) instead of
  a bare "unavailable".
- **Squeezed charts after window resize.** `tight_layout` margins are
  figure-fraction coordinates solved at one canvas size, and the GTK3
  canvas resizes its figure on every `size-allocate` — so a layout
  solved before mapping scaled into dead bands above, below, and left
  of a squeezed plot. Both matplotlib renderers (the Performance
  rolling chart and the blocksize ladder) re-solve the layout when the
  allocation size changes, deduped on the last-seen size: re-solves
  happen only on reallocation, never per draw
  (`constrained_layout` stays banned).
- **Prerequisite remediation survives kernel upgrades.** A missing
  `zfs-kernel-module` now remediates with the architecture headers
  *meta* package (`linux-headers-amd64`) instead of the running
  kernel's concrete headers. The meta tracks every future kernel, so a
  routine `apt full-upgrade` lands the new kernel's headers and
  `zfs-dkms` rebuilds the module unattended — proven live on the ITF
  storage template, where a 6.12.111 → 6.12.116 upgrade had rebooted
  with "Module zfs not found".
- **zlm test flake under xdist.** The conflict-message tests fabricated
  a lock held by a freshly spawned `sleep`, but between fork and exec
  the child's `/proc/<pid>/cmdline` still shows the pytest worker's
  argv — stale-lock detection read that argv, reaped the fabricated
  lock, and the expected conflict error never raised. The tests now
  wait for the holder's exec to complete before fabricating the lock
  (the product behavior is correct: a real holder records its own
  script only once it is running that script).

- **Lock-conflict prompt no longer aborts strict callers.** A GUI backup
  that hit a lock conflict died at `ZFSUTILITIES_HEADLESS: unbound
  variable`: the GUI runner gives every step a terminal on stdin, the
  terminal check passed, and an unset-variable read fired under the
  strict backup payload — three independent test masks had hidden it.
  Every optional environment knob read in the bash tree now carries a
  default, the conflict prompt's holder-field reads are fenced (a lock
  released mid-prompt no longer kills the caller), end of input at
  either prompt reads as pressing Enter, and the Wait choice restores
  the caller's Ctrl+C handler, which the old code left disarmed.
- **Property manifests survive a guarded backup root.** A pool root
  with `readonly=on` (an offsite rotation pool experiment) was inherited
  by the manifest store, which then mounted read-only and failed every
  manifest write. The store is now created with `readonly=off` pinned,
  capture self-heals an already-guarded store under its write lock
  (replay stays read-only and untouched), and a failed write names the
  real reason (e.g. `Read-only file system`) instead of just `failed`.
- **Attached offsite rotation pools are no longer flagged "unexpected."**
  A pool marked as an offsite candidate in the Pools tab is exempt from
  both pool-identity set-difference warnings — missing while rotated
  offsite and imported-but-not-configured while attached — in the
  Dashboard, `setup-iscsi-targets`, and the post-restore gate; the GUID
  identity check still applies, and the iSCSI state map now records an
  attached rotation pool's GUID so a reused pool name is still caught.
  The warning text now says what to do ("add it to the node config or
  export it").
- **Disks page: topology tint lands on the disk row.** Selecting a
  Pool Topology row whose members are partitions tinted the partition
  row in the Disk Inventory. Every member now resolves to its backing
  physical disk, so the tint marks disk rows — for device, vdev, and
  pool-wide selections alike.

- **A running surface test read as "Aborted" (or "Failed") moments
  after it started.** The poll read only the self-test log, but the
  running-progress text was parsed from the capabilities section the
  log never contains; every poll concluded no test was running, and the
  first poll finalized the entry from the stale newest log row while
  the firmware kept testing. The poll is now one
  `smartctl -c -l selftest` call — the capabilities section carries the
  live execution status (updated the moment a test starts, closing the
  start-gap) and the log rows carry the final statuses — and the
  log-row running form is parsed as a fallback.
- **Surface-test estimates showed "~unknown".** smartctl prints each
  routine's name and its recommended polling time on two lines; the
  parsers matched only the one-line form, so every estimate was unknown
  since 0.103.0.
- **The Set Max I/O Rate modal opened far too wide.** A wrapping
  label's natural width is its full unwrapped line, so the long
  rate-syntax text pinned the dialog at that width. The dialog is
  capped at 560 px and its wrapping labels at 56 characters — the same
  treatment the surface-test dialog received.
- **`sever-vm-clone` left its transfer scratch in /tmp.** The scratch
  file moves to the family run dir (`ZFSUTILITIES_RUN_DIR`, created on
  demand): a crash-leaked file vanishes at reboot instead of littering
  /tmp, and a host running concurrent sever invocations never counts a
  sibling's in-flight scratch as its own.
- **`upgrade-zfsutilities` printed activation commands that failed over
  ssh.** The hints now print absolute `switch-version` paths — the ssh
  command runs in a non-login shell without the profile PATH, where the
  bare name is not found. A failed baseline capture also degrades to
  the historical no-baseline warning instead of aborting the scan.
- **ITF journey robustness.** j05's lease re-acquire rewrites the role
  record; j13 reads the 4-field records; the stage-B dev-tarball fetch
  retries a transient listener loss.

### Changed

- **Orphaned-zvol notices in `archive-vm` demoted to gated `VERB`.** An
  orphan at `<pool>/proxmox/vm-<vmid>-disk-<n>` that the VM config does
  not reference is advisory — the run proceeds and the orphan is
  neither archived nor touched. The notice now stays off the terminal
  (session log keeps it; `ZFSUTILITIES_MSG_LEVEL=VERB` reveals it)
  instead of training operators to ignore warnings.
- **Lock-abort wording in `zfs-send-receive`.** "Backup operation
  aborted by user due to lock conflict" lost "by user": the abort is
  not necessarily a human choice — holder-name resolution can abort a
  run unattended.
- **Datasets page count label removed.** The "N datasets" summary label
  is gone; the summary row keeps only the unmounted-dataset color
  legend. The tree itself carries the count.
- **`smart_details` returns `(report, rc)`.** The Python repository
  method now returns the smartctl exit status alongside the report
  (`rc` is `None` when smartctl could not run at all), so callers can
  explain a report instead of guessing at it.

- **Restore documentation rewritten for destination freedom.** The
  restore guides no longer describe name-derived destinations as a
  requirement: stripping the source qualifiers is the conventional
  shape, any destination is accepted, and a new "Where a Restore Lands"
  section (with worked examples) covers both the GUI's auto-determine
  and free-form manual behavior.

- **Prune Snapshots lists real pool names only.** The `<offsite>`
  placeholder row duplicated the real offsite pool's own row (two rows,
  one pool); it is gone. The `<offsite>` **policy** is untouched — an
  online offsite-candidate pool picks it up automatically at prune
  time, and stored profiles keep full `<offsite>` support. Recalling a
  profile whose saved prune list names a pool with no current row (an
  `<offsite>` entry, a detached pool) now WARNs, so a recall→re-save
  cannot silently drop a pool.
- **The prune lock refusal names its holders.** "cannot prune …: pool
  is locked by another operation" now carries the blocking lock holders
  in parentheses, per the holder-naming convention.
- **Log Viewer toolbar moved to the bottom.** The Level dropdown,
  Short-prefix toggle, Search bar, and Pop Out/dock button form the
  bottom bar of the viewer pane — embedded in the Logs tab and popped
  out alike; the path line stays on top.
- **"Copied log path to clipboard" demoted INFO → VERB** (Logs tab
  context menu) — a confirmation, not an event.

### Tests

- Direct unit tests for `smartctl_rc_reasons` (bit combos, the
  unknown-bits mask, `0`/`None`); the unknown-bits test exposed and
  fixed dead code — a `& 0xFF` mask made the documented branch
  unreachable.
- ITF report suite covers START lines (report.md-only, no counter
  movement, refused before `itf_report_init`) and UTC-stamped step and
  ARTIFACT lines; driver/lab-stage stubs gained `itf_step_start`.
- archive-vm suite: orphan notices asserted hidden by default and shown
  under `ZFSUTILITIES_MSG_LEVEL=VERB` in both single-node and two-node
  runs, plus a fence that the enclosure resolver's VERB chatter never
  reaches the terminal (gate-faithful fake).
- Charting suite: resize re-layout asserted for the rolling chart, the
  filled ladder (deduped, pre-map 1×1 ignored), and the empty
  placeholder; the blocksize-ladder spike fills after window map and
  fences the axes margins against the squeezed-ladder defect.
- ITF ledger maintenance with the 0.140.0 release: FINDINGS pruned
  F-048/F-049 (F-047 the only open row), repair-plans 026/027 removed,
  R-08 closed with 0.138.0, and requirement R-10 opened for the
  compute-host GUI coverage gap.

- Strict-caller prompt coverage via the PTY helper: each conflict choice
  (GUI and terminal shapes), end of input at both prompts, a lock
  released between conflict and prompt, interrupt-handler restoration
  after a wait, and the headless decision with the variable unset and
  set; the headless variable's test-suite mask was removed.
- `test-strict-mode` gained a static guard: no bare read of a
  `ZFSUTILITIES_*` or `ZFSLOCK_*` environment variable that no bash
  file assigns — red-proven against the pre-fix files.
- New coverage for the Dashboard Tasks ordering and miss-carry (survive,
  drop limit, completion swap, count reset), the Disks backing-disk
  resolution (by-id, vdev node, kernel path, unknown-device fail-open,
  pool-wide tint), the offsite-candidate exemption in both identity
  detectors plus the state-map GUID recording, and the manifest-store
  readonly self-heal with its reason-bearing WARN.

### Documentation

- Installation guide: create **root's** SSH key for the two-node link
  (`sudo ssh-keygen` / `sudo ssh-copy-id`) — the tooling runs as root,
  so the copied key must be root's.
- `log_verb` documented in the bashinit module table and the
  architecture gate section; `smart_details`'s tuple return and the
  smartctl exit-bit law in the Python module reference; a glossary
  entry for smartctl exit-status bits.
- ITF docs: START lines and timestamps in the README and the developer
  guide; the roadmap row for GUI automation and the OS matrix aligned
  with the standing parked policy; the coverage map points at R-10.
- GTK GUI guide: the Migrate Pool section restructured into scannable
  subsections; SMART Details documents the flags-WARN behavior.
- Messages catalog: the orphan-zvol VERB row, the lock-abort wording,
  and the two SMART Details WARN shapes.

- **Architecture guide reworked.** Answers the question asked with no
  historical narration; new "Why two steps?" answer for the Restore Flow
  and a "Destination hold preservation" subsection stating the full
  capture/release/reapply contract with its when-not side. One factual
  correction: the terminal message-level gate covers the archive engine
  calls only, not `remove-vm-disk --from-archive`.
- **Strict-caller rules documented.** The lock-manager page states the
  two prompting conditions (terminal stdin, not headless) and the GUI's
  PTY arrangement; `$ZFSUTILITIES_HEADLESS` joined the global-variables
  reference; the coding policies gained the terminal-check rule (default
  every read behind `[[ -t 0 ]]`); the testing guide documents
  `tests/pty_run.py` and the new suite coverage.

## 0.140.0

*Released 2026-11-10*

### Added

- **`unarchive-vm --list`.** A read-only answer to "what is in the
  archive?" before committing to a restore. The listing prints one block
  per archived VM: the VM ID, the `name` from its archived Proxmox
  config, the disk count, and the summed `volsize`; one line per disk
  with its original zvol path and size; and the restore state recorded
  in the `.disk_info` sidecars (`restored as:` / `partially restored
  as:` / a pre-sidecar-archive flag for the manual-restore era). It
  never prompts and never writes the JSON config; in two-node mode the
  same listing code runs on the storage host through `on_storage`.
- **Terminal message-level gate.** A driving script can set
  `ZFSUTILITIES_MSG_LEVEL` so its children show only messages at or
  above one level on the terminal; the session log and the GUI log sink
  keep every message. The gate never applies to messages without a
  `LEVEL:` prefix, and an unset or unrecognized value gates nothing.
  Both `log_msg` implementations (bash, Python) apply the same rule.
  `with_msg_level` (bashinit) scopes the gate to one call and restores
  the caller's value afterward, running in the current shell so state
  and exit traps stay with the caller.
- **remove-vm-disk `--from-archive`.** Driven by `archive-vm`: the flag
  skips the two confirm prompts (the caller verified the VM is stopped
  and holds the operator's single confirmation) and gates the run's
  informational lines off the terminal. The flag and the gate ride
  along the storage-host delegation.
- **Logs tab: Log Viewer path line.** A line above the viewer toolbar
  shows the full path of the loaded log, shortened from the left so the
  file name stays visible; the text is selectable for copying. While
  the viewer is popped out, the window title carries the loaded log's
  file name so the detached window stays identifiable.
- **`mounts_stacked_on` (zfs_repository).** Reads `/proc/self/mountinfo`
  and returns the mounts attached on top of the topmost mount at a path
  — the evidence for why a cover cannot be detached. Handles the
  kernel's octal escapes; returns `None` when the table cannot be read.
- **Live progress for `archive-vm` and `unarchive-vm`.** Every data
  movement — device copy, sha256 read-back, raw send/receive — shows a
  one-line progress display on the terminal: bar, percent, elapsed time,
  ETA, rate, and bytes. The display is a display-only `pv` stage in the
  shared engine (`lib/archive-engine.sh`), under the same rule as
  `transfer-lib.sh`: natural display when stderr is a terminal, forced
  output when a capturing parent set `ZFSUTILITIES_LOG_INHERIT=Y`, and no
  stage otherwise. `pv` writes to stderr only, so progress never enters
  the session log. The invoking script decides the mode once and carries
  it to the storage-side payload as an argument, so two-node runs show
  the same line. `ARCHIVE_PROGRESS_MODE` (`tty`, `force`, `off`)
  overrides the detection. A missing `pv` binary drops the display and
  never fails a transfer.
- **Rewrite Data file-list log.** `zfs rewrite -v` prints one line per
  rewritten file — tens of thousands on a large dataset — and that list
  flooded the Messages panel and pushed the run's own summary out of the
  capped session log. The list now goes to its own persistent log
  (`paths.rewrite_data_log`, default
  `/var/log/zfsutilities/rewrite-data.log`), one header-plus-list block
  per dataset; the session log keeps a single pointer line. The log
  appears in the Logs tab under Miscellaneous (type `rewrite`) and is
  rotated weekly by logrotate with `copytruncate`, because a rewrite
  holds the log open for hours.
- **ITF journeys j23/j24/j25 — the last coverage-map gap rows.** j23
  walks the two-node release upgrade end to end (remote scan, salvage,
  baseline capture over per-host SSH masters, per-host activation);
  j24 uninstalls both hosts with live LUNs — the site (pools, targets,
  session, VM disk, a data marker) survives byte-for-byte, then the
  reinstall over the live tree holds the IQN recurrence fence; j25
  kills a two-node upgrade three ways while encryption keys are
  pending and proves the recovery, the activation, and the key
  ceremony on the upgraded tree. New shared stages in
  `common.sh`: the relabel upgrade mode, the per-host modification
  set, and the through-the-LUN data markers.
### Fixed

- **`remove-vm` no longer treats replicated backup copies as VM disks.**
  Candidate matching at all three sites (single-node scan, two-node
  storage-host scan, config-reference resolution) now accepts only the
  exact `<pool>/proxmox/vm-<vmid>-disk-<n>` shape. Replicated backup
  copies nested deeper on other pools (for example
  `<backup-pool>/<pool>/proxmox/vm-<vmid>-disk-<n>`) share the name but
  belong to the backup system: they are never listed, and `--cleanup-
  orphans` can no longer destroy them. `archive-vm`'s discovery scans
  carry the same shape law (referenced-disk resolution constructs the
  path directly; orphan scans match the exact shape), so both VM-removal
  tools agree with `discover_zvols`.
- **`unarchive-vm --list` no longer aborts on zfs sizes with leading-
  zero decimals.** `zfs get volsize` prints values such as `1.08G` and
  `2.05T`; the size parser's bare arithmetic read `08` as an invalid
  octal literal and killed the listing. The math is now explicitly
  base-10. Found and red-proofed while unit-testing the parser.
- **safe-iscsi-save no longer misreports an in-flight removal.** A
  permitted manifest loss whose zvol still exists draws the stale-
  manifest WARN — unless the caller names the device in
  `SAFE_ISCSI_SAVE_PENDING_DESTROY` (a destruction scheduled right
  after the save), which `remove-vm-disk` now does.
- **Rate-limited archive and restore of encrypted VM disks always
  failed.** Encrypted zvols travel by raw send/receive, and with a rate
  in force — a prompted rate or a per-enclosure cap — the engine handed
  the pacer the receiver's command words. The pacer's command line
  accepts a rate and an optional file only, so it exited with a usage
  error, the pipeline failed, and the run rolled back with
  `FATAL: Failed to archive ... (raw send/receive)`. Present since
  0.123.0 in both `archive-vm` and `unarchive-vm`; unencrypted disks
  (device copy) and unlimited runs were never affected. The pacer now
  stands as its own pipeline segment between send and receive.
- **Cancelled runs vanished from the Dashboard Tasks list.** The list
  draws finished rows from run history, and a cancel wrote none. Both
  cancellation endings — the Cancel button and a step's user abort
  (rc=9) — now leave the same record: a cancelled session-log trailer, a
  cancelled history entry, and a cancelled notification. The row stays
  in the list with **View Log**, and a cancelled outcome is shown as
  cancelled whatever message levels its log reached. A user abort no
  longer reads as Failed on the Logs tab.
- **Browse logged "Opened" while no file manager window appeared.** A
  dataset can report `mounted=yes` while its mountpoint path does not
  resolve (an orphaned or shadowed mount). Browse now refuses with a
  reason: the item is not mounted, the snapshot's parent is not mounted,
  or the path is unreachable — the last pointing at Repair Mount Order.
- **Step output split mid-line.** The runner logged each pipe read as it
  arrived, so a line that straddled two reads appeared as two lines, and
  a multi-byte character could be cut in half. Output is now reassembled
  per stream into whole lines. A fragment left without a line end — a
  prompt, the newest progress update — is shown once its stream pauses.
- **Pools tab: the scrub queue showed two rows.** Both tables on the
  Pools tab now size to their rows up to 20 and scroll inside beyond
  that. The Pools, Datasets, and Restore pages scroll as a whole when
  the window is shorter than the page instead of squeezing their tables.
- **The interactive uninstall menu could never be answered.** Without
  `--yes`, `uninstall-zfsutilities` printed its 1/2/c menu and then
  aborted with "not a valid identifier": the prompt was split across
  two quoted arguments, so bash parsed the second half as a variable
  name. Every `--yes` path skipped the menu, which is why only a
  two-node journey caught it (F-049).
- **A two-node upgrade under piped input aborted with "Nothing was
  changed."** Opening the per-host SSH control connection drained the
  script's standard input, so the "Archive the changes?" question read
  end-of-file and declined by default (F-048). Terminal use was never
  affected; the connection is now established with its stdin on
  /dev/null.
### Changed

- **`archive-vm` narrates its own run; child scripts speak only when
  something is wrong.** The transfer engine and the driven
  `remove-vm-disk` run under a `WARN` message gate, per-disk lines
  state what happened (`✓ Archived`, the archive method on the
  verification line, `✓ Removed disk`), and `dd` runs quiet. The
  enclosure rate-cap notice always shows on the terminal — the run is
  about to move at a rate the operator did not type. The two-node
  disk-removal hop drops its TTY allocation (the driven run prompts
  nothing). Rate-limit changes compare case-insensitively, so re-typing
  `50M` against a saved `50m` no longer announces or re-saves.
- **Loop-volume unmount rewritten around the device, not the
  mountpoint.** `umount` now names the device, so exactly that device's
  mount comes off — a foreign mount stacked on the partition's
  mountpoint is never touched, and a device mounted more than once is
  fully unmounted, one layer per round, bounded loudly. Both unmount
  paths hold the volume's dataset write lock (with holder-naming
  refusal); a request with nothing to do (no loop device attached,
  partition already unmounted) is an idempotent success that refreshes
  the row; a failed detach names the partitions still mounted or a
  process holding the loop device itself open. Busy partitions are
  detected before anything is unmounted, so a busy volume is never left
  half-unmounted.
- **Unreachable mounts are detected by path, not by error text.** A
  dataset the kernel reports as mounted can have nothing at its path
  (`no such pool or dataset`) or a leftover empty directory under a
  cover (`unmount failed`); both stderr shapes were sniffed before.
  Unmount and the repair engine now test the mountpoint itself (the
  Dashboard's reachability test), the cover-lift failure names what
  holds the cover (mounts stacked on top, processes in use), and the
  no-liftable-cover case says so instead of offering advice that cannot
  work. **Repair Mount Order** verifies its result with the same test:
  a mid-repair failure whose parents-first remount leaves every member
  reachable now reports success instead of demanding another pass, and
  the incomplete FATAL lists exactly what is still wrong plus the next
  step.
- **The IQN drift fence warns only on proven drift.** `pool_to_target`
  no longer warns whenever a constructed target is absent from the live
  LIO tree; it warns only when a live target carries the same short
  name under a different prefix. Pools that deliberately run no iSCSI
  target (every pool `export-iscsi-state` writes its map to) stay
  silent, and the warning names the live target it found.
- **VM-state findings stay out of the log.** The Alignment guest probe
  no longer WARN-logs `qm guest` failures that describe the VM's own
  state (not running, agent not configured, agent not running) —
  whether a VM runs is the operator's business; the per-volume reasons
  still report them. Genuine failures (unreachable node, unrecognized
  errors, guest `Agent error:`) keep their WARN with the raw stderr.
- **Two standing conditions demoted WARN → INFO in
  `export-iscsi-state`.** A configured pool that is offline (rotation/
  backup pool) and a state dataset that is not mounted draw an
  informational note; the map still reaches every pool that can take
  it. `remove-vm-disk`'s targetcli deletes print their output only on
  failure, with a FATAL naming what targetcli said.
- **`zfsdelallsnaps` skips the per-snapshot listing under
  autoproceed.** The listing exists to inform the press-enter prompt,
  which autoproceed already skips; the plan summary (count + hold
  policy) still prints.
- **Repair Mount Order asks before it disrupts.** The confirmation
  dialog now opens with a plain statement that the listed filesystems
  are unmounted and remounted and are briefly inaccessible. It is a
  warning dialog with Yes/No buttons and No as the default, so an
  accidental Enter cancels. Both buttons' tooltips say the same.
- **Configuration version 32.** The migration seeds
  `paths.rewrite_data_log` and fills `paths.rsync_pull_log` for
  configurations that predate that key. User-set paths are preserved.
- **Dataset actions keep their operation name in history.** A completed
  dataset action is recorded under the name its running row showed (for
  example *Rewrite Data: tank/data*) instead of the generic runner
  label, and the Tasks list's completed rows gain the `dataset` type.
- **Rewrite Data counts only rewritten files.** `zfs rewrite` error
  lines are no longer merged into the counted file list; they stay in
  the session log.
- **Rsync log pointer.** `INFO: Rsync log: <file>` is now
  `VERB: Rsync log on <host>: <file>`, naming the host that stores the
  log.
- **`zfsretain` dry-run banner.** The 40-word preview caveat is now
  `INFO: Dry run: shows what a real run would delete.` The detail moved
  to the messages manual.
### Tests

- `remove-vm` gains replica-coverage tests in all three match shapes:
  replicated backup copies are not candidates, survive `--cleanup-
  orphans`, are never resolved from a config reference, and the
  two-node storage-host scan payload itself (extracted and run against
  a `zfs` stub) ignores them. All four fail against the pre-fix scan.
- The size parser/humanizer behind `unarchive-vm --list` gained a
  table-driven unit suite (leading-zero decimals, mixed case, suffix
  family, unparseable values, the 64-bit wraparound guard, tenths
  truncation).
- The `export-iscsi-state` skip lines are pinned at INFO (offline pool,
  unmounted state dataset); the quiet `dd` device-copy write is pinned
  to its exact argv; the bash gate suite covers `with_msg_level`
  scope/restore/exit-status and unlabelled-message passthrough; the
  Python gate suite covers stderr suppression, invalid-gate no-op, and
  session-log/sink completeness.
- The loop-volume unmount suites pin by-device layer unmounting,
  multi-mount drain to the round bound, lock refusal with holder
  naming, idempotent no-ops, detach diagnostics, and the repair
  engine's verified-despite-failure success; `zfs_repository` suites
  pin `mountpoint_unreachable` and `mounts_stacked_on` (octal escapes,
  top-layer selection, unreadable table).
- The pacer stub in `test-archive-vm` and `test-unarchive-vm` enforces
  `pace_stream.py`'s real command line. The old stub passed its input
  through and ignored extra words, which is how the paced raw defect
  stayed green. New tests cover the paced raw path in both directions,
  paced-only and with the progress display.
- New suite `test-archive-engine` for the progress display options;
  progress sections in `test-archive-vm` and `test-unarchive-vm`.
- The harness `zfs` mock answers parsable (`-p`) size queries in exact
  bytes and recognizes a dry-run flag inside an option cluster.
- Python suites cover line reassembly, both cancellation endings, the
  Browse refusals, the repair confirmation, the Rewrite Data script and
  log, the logrotate stanza, the version 32 migration, and the page
  scrolling. A shared fixture points run history at a per-test file, so
  no test writes the host's history.
- Journey assertions hardened after a code-review pass, re-verified
  live: j23's declined-upgrade and pass-1 "deployed" checks ride the
  deployed MANIFEST's recorded timestamps; j24's timer check is an
  exact string test, its peer proof is the binding summary line, the
  dry-run untouched check includes the compute deployment, the
  pool-resident state map is hash-compared across the purge, the
  reinstall is checked with `export-iscsi-state --check`, and the LUN
  map proves the second disk took LUN 1; j25 waits out the fence tick
  that activation's timer restart fires before judging the posture
  (the tick really fires the same second — journal-verified), with the
  absent-link shape tolerating the tick's documented saveconfig
  re-save.
- Unit regression tests for both fixes above, each red-proofed: the
  uninstall menu is driven through the real read builtin (a mocked
  read hid the malformed prompt), and the upgrade suite's ssh shim now
  models OpenSSH's stdin drain so the multi-host flow catches a
  regression of the `</dev/null` fence.
- Two never-invoked tests were registered and pass: zfsscruball's
  default STATEFILE, and the user-hold-blocks-destructive-copy safety
  in the send-receive-holds suite.
### Documentation

- New **Terminal message-level gate** section in the architecture guide;
  the `bashinit` reference documents `with_msg_level` and
  `ZFSUTILITIES_MSG_LEVEL`; the `log_msg` behavior notes in the
  conventions and coding-policy pages no longer claim unconditional
  terminal emission.
- `unarchive-vm --list` documented across the command reference,
  two-node guide, and Proxmox integration guide; `remove-vm-disk`
  options table and driven-delegation flow updated.
- The `remove-vm` reference states the exact-shape candidate law and
  what it protects; the messages manual rows follow every changed or
  added message (archive narrative lines, listing block, loop-unmount
  FATALs, repair-verification outcomes, VM-state suppression, INFO
  demotions, pending-destroy WARN, proven-drift wording).
- GTK guide: Log Viewer path line, loop-volume unmount semantics,
  Repair Mount Order verification behavior, the unreachable-mounts note
  (both stderr shapes, path-based decision), and the Alignment VM-state
  note. GLOSSARY gained "loop device" and "message-level gate" entries.
- `commands.md`, `modules.md`, and `proxmox-integration.md` describe the
  progress display; `modules.md` also states the pacer's command line
  and that it must stand as its own pipeline segment.
- `gtk-gui.md`, the messages manual, `data-structures.md`,
  `python-modules.md`, and `testing.md` follow the changes above.
- `GLOSSARY.md` gains `pv` and `full gate`.

## 0.139.0

*Released 2026-11-05*

### Added

- **Function survey (ITF journey j22).** A randomized sweep over the
  end-user-visible functions: every run draws a seeded sample of at
  least half the sampling universe (every documented CLI command minus
  the two recorded exclusion tables, plus the GUI surface enumerated
  at run time from the tree under test — action buttons,
  central-content widget interactions, multi-widget composites),
  shuffles the order, archives the list, and executes each item under
  a drawn response profile (accept / decline / cancel / invalid) so
  prompts and dialogs exercise varied scenarios. The sample archive
  makes any run exactly repeatable (`ITF_SURVEY_ARCHIVE=`), `--rerun`
  reuses the previous run's list, and the software under test can be
  the working tree or any of the five most recent published releases
  — a survey of an older release samples that release's real surface,
  with findings fixed forward in the dev tree and verified by
  replaying the same archive. GUI items run the real window under a
  private in-guest Xvfb; CLI items run from the staged tree against
  survey-owned scratch state.
- **ITF guest lifecycle: verdict-time teardown and the sweep.** A
  green journey verdict now destroys the run's own guests and removes
  their records — finished labs no longer accumulate on the base
  hosts. Ownership is name-verified against each base's own `qm list`
  (the orphan fence's law: a live VMID carrying a different name is
  another run's guest and is never touched); a red verdict always
  keeps the lab for post-mortem and `--rerun`, `--keep`
  (or `ITF_KEEP_GUESTS=1`) retains a green lab for the rerun loop,
  and `itf guest sweep [--apply] [--force] [--age H]` settles the
  backlog (plan-only until `--apply`, serialized against live
  journeys by the machine-global run lock).
- **Same-IP staging collision convergence (j05).** The compute
  template's static management address can be DHCP-leased to the
  storage clone while the compute clone is still booting; j05's
  hostname gate now detects the collision and converges through one
  bounded storage-side re-lease (guest-agent bounce, a different
  address required, guest record rewritten) instead of failing the
  staging.
- **Assisted "dataset is busy" resolution.** When `zfs destroy` refuses a
  dataset or snapshot, the deleting commands (`zfsdelfs`, `zfsdelsnap`,
  `clone-vm`, `sever-vm-clone`) now run the rewritten `zfs-diagnose-busy`
  engine instead of printing a bare diagnosis. Holders are found from
  authoritative live evidence — hold tags (with `.send-*`
  cancelled-transfer leftovers classified apart from deliberate holds),
  running send/receive processes and interrupted-receive resume tokens,
  this-namespace mounts with `PID:command` holders, other-namespace
  container mounts via `/proc/*/mounts`, automounted snapshot folders,
  and the LIO export matched by device with per-VM run state read from
  the compute host's VM configs (a backstore's name is a birth label,
  never usage truth). A human-present session is offered one
  plain-language remedy at a time up a least-intrusive ladder — ending,
  for a disk attached to a running VM, in a three-way menu (unplug now /
  shut the VM down for me first / do nothing). Unattended runs (cron
  backups, scheduled retention, batch `ssh`) automatically get the
  report only, and `busyassist=N` forces report-only everywhere. A
  resolved holder retries the destroy exactly once; product hold tags
  are never released automatically and nothing is ever killed.
- **`iscsi-lib.sh` unplug helpers.** `iscsi_unplug_export` (LUN +
  backstore + manifest/encrypted-conf removal, shared with
  `iscsi_teardown_zvol`), `vm_config_remove_disk_key` (`qm set
  --delete` over ssh), and `vm_shutdown_wait` (clean shutdown + poll,
  never a force stop).
- **Concurrent dataset actions.** The GUI-global "a dataset action is
  already running" gate is gone: every dataset action (destroy, show big
  stuff, sever clone, rewrite data, apply profile, create/grow/maintain/
  migrate a pool, wipe labels, iSCSI/Proxmox enrollment) runs on its own
  runner and several may be in flight at once — the hierarchical dataset
  locks are the only fence, exactly as they already were for the CLI.
  Each action keeps its own session log and its own Dashboard
  running-tasks row with a working Cancel button; chained phases (a
  migration's copy → cutover, enrollment after pool creation) keep their
  runner across the chain.
- **Holder-naming refusals.** When a dataset action collides with another
  operation, its confirmation is refused with a WARN naming every
  blocking lock holder (dataset, lock type, pid, script, description).
  Pool growth, creation, migration, and profile handlers previously
  raised the lock conflict into the GTK callback as an invisible
  traceback. The enrollment offers take a write lock on the pool root
  and, on conflict, skip with the manual-steps INFO.
- **Overwrite picker in Add Profile to Schedule.** The dialog lists the
  existing profiles of that tab type with their cron schedules; click a
  row to copy its name into the Name field and confirm the overwrite,
  instead of retyping (and misspelling) it.
- **`-h`/`--help` for the test runners.** `tests/run-tests` and
  `tests/run-python-tests` print their flag list and exit without
  running anything.

### Fixed

- **`zfsaddisk` validates its arguments.** A missing or non-numeric
  VM ID, disk number, or size — or an empty storage name — now exits
  with the script's own fatal message (or the usage screen) before
  any `qm` command is constructed, instead of handing Proxmox a
  malformed `qm set` that fails with a 400 (found live by the j22
  release survey). The script also runs under `set -euo pipefail`.
- **j06/j07/j14 read the four-field guest records.** The journeys'
  coordinate reads consumed three fields, so the record's guest-name
  field bled into the IP and killed the first ssh — the same record
  format change j15 was fixed for.
- **Template-build leftover clean sees run-tagged build VMs.** The
  pre-build scan for an interrupted build's leftover VM matched a bare
  name that has not existed since guests got run-tagged names; it now
  matches the run-tagged prefix and destroys through the standard
  guest-destroy transport.
- **CI on Python 3.14.** The schedule viewport test imports under a
  fresh `mock_gtk` like the other viewport tests, and `list_profiles`
  is patched on the freshly imported schedule module so the real
  profile reader cannot run on the non-root CI runner.
- **Repair Mount Order could never lift a covering pool root.** `zfs
  unmount <name>` is recursive in OpenZFS 2.4.4 — it walks every mounted
  descendant and aborts at the first shadowed one, so a shadowed mount's
  cover was never detached and the repair died with "cannot unmount … no
  such pool or dataset" (the 2026-11-09 stewie incident). Covers are now
  detached with a plain `umount` of exactly that mount layer — unrelated
  mounted children stay mounted — and the orphan-recovery restore path
  uses the same exact-layer umount; lift candidates without a usable
  mountpoint path (e.g. legacy) are skipped with a WARN.
- **Alignment guest-filesystem probes failed for every running VM.**
  PVE 9 prints `qm guest exec` guest stdout under the `out-data` key; the
  decoder read an invented `out` key that every scripted fixture agreed
  with, so live probes failed uniformly behind "unexpected qm output".
  The decoder reads the real wire shape, an exec result that exits 0 but
  does not parse WARN-logs its raw first line, and the availability note
  counts unprobed volumes per reason (each volume's own reason stays in
  its VM row) instead of enumerating every volume.
- **Declining an enrollment offer stranded the pool lock.** The iSCSI and
  Proxmox enrollment offers take the pool root's write lock before their
  dialog; answering No returned without releasing it, leaving the pool
  locked for the rest of the GUI session. The decline path now releases
  the lock.
- **Cross-process test holders could deadlock CI.** The lock holder in
  the file-locking, profile-concurrency, and backup-history suites was a
  multiprocessing fork of the pytest-xdist worker; a forked child of a
  loaded worker can deadlock in inherited locks before its first
  handshake (CI red on consecutive days after the runner image drifted).
  Holders now run as fresh interpreters (`tests/python/lock_child.py`)
  with marker-file handshakes, and a dead child fails in ~0 s instead of
  after a 300 s timeout.

### Changed

- **Restore destination rename freedom.** A manually typed restore
  destination no longer has to end with a suffix of the source path —
  the old refusal is gone. A non-suffix destination is a rename: the
  source is received exactly as the typed name, and with recursive
  restore enabled its descendants land beneath the new name. The
  confirm dialog says so before the transfer starts.
- **Disks inventory: SMART data on physical rows only.** Partition rows
  no longer inherit the parent disk's SMART verdict or wear/surface-test
  status — both cells are blank on partitions (SMART data never
  pertains to a partition; probing of physical devices is unchanged).
- **Performance tab: counted Refreshing indicator.** The Refreshing
  label next to the refresh spinner now tracks every in-flight refresh
  at once, so with the Blocksize Alignment view visible it stays up for
  the whole (slower) alignment gather instead of flickering off when
  the quick charts sample finishes; a failed sample no longer strands
  the indicator or the refresh cycle.
- Disks-page pool and disk actions (Create Pool, growth, maintenance,
  migration, wipe, enrollment) are no longer disabled while another
  dataset action runs; a genuine lock conflict refuses at confirmation
  time with the holder named, and operations on other pools proceed.
- Snapshot-name log lines on the Backup and Offsite tabs (previous name
  found / new name generated) are VERB instead of INFO.

### Tests

- The Schedule-page saved-state suite no longer depends on session
  import order: its two page-build tests import the module fresh with
  their own mocks, so an earlier suite's page build can no longer leak
  into their call-count assertions (an intermittent full-gate failure).
- The `zfsdelfs` autoproceed subprocess test now exercises the real
  per-dataset loop (the `zfs` stub rides PATH, the dataset list crosses
  the exec boundary as a file) and asserts the positive deletion line —
  the previous rc=0/no-prompt assertion also passed on a silently-empty
  run. Red-proofed: the old runner shape fails the strengthened test.
- The five released suites carrying over-100-column lines (long
  assertions, JSON payloads, journal fixtures) were reflowed to the
  100-column policy; the bytes every fixture delivers are unchanged.

## 0.138.0

*Released 2026-11-03*

### Added

- **Backup property fidelity: the property manifest.** Backups send
  property-less `-cw` streams by design, so a restored dataset wore the
  destination hierarchy's inherited defaults instead of the source's
  compression, recordsize, `keylocation`, and user properties. After
  each verified transfer the engine now captures the dataset's
  locally-set properties (`zfs get -s local`, minus what raw streams
  already carry) into a dedicated
  `<destfs>/<source pool>/zfsutilities-manifests` filesystem — one
  checksummed file per dataset per generation, written under the same
  `w`-lock discipline as every other mutation, mounted only while
  writing, and fail-open throughout (a refused store WARNs once and
  the backup still flows). The store snapshots under the same
  generation snapname as the data, so existing retention prunes it in
  lockstep, and offsite onward legs carry it to the offsite pool as an
  ordinary dataset (capture off — copies hold no local properties).
  On by default (`property_manifest='Y'`); nothing to enable.
- **Property replay at restore.** Restores re-apply each dataset's
  captured manifest after the transfer: `zfsreplayprops` (new shared
  engine entry) verifies the header and checksum and re-applies each
  property with `zfs set`; a `file://` keylocation additionally gets a
  best-effort non-interactive `zfs load-key`. Wired into `zfsrestore`
  (`replay_properties='Y'` default), the GUI restore payload (the
  Restore tab's new *Replay properties* toggle), and
  `zfsrestoresendstream`, which consumes a stream file's `.props`
  sibling when one sits beside it. Replay finds traveled stores by
  probing the deeper offsite-hop shape before the direct backup root.
  Everything about replay is WARN-only — a missing, stale, or corrupt
  manifest never fails a restore.
- **Receive-as-encrypted restores.** The Restore tab's new *Receive as
  encrypted* option (engine: `receive_encryption='Y'` with
  `receive_keylocation=file://…`) receives each plain backup dataset
  into a dataset created encrypted by the receive itself — its own
  encryption root wearing the given raw key. Only the initial receive
  carries the encryption `-o` options; a non-`file://` keylocation is
  FATAL before any transfer; already-encrypted (raw-stream) sources
  are skipped automatically. Works on every OpenZFS release in the
  fleet, so no capability gate is needed.
- **ZFS capability layer grown from measurement.** The j21 probe
  matrix measured the receive-family behaviors the engine's design
  rests on across the fleet's OpenZFS releases (Ubuntu LTS 2.2.2,
  Debian 2.3.9, PVE 2.4.4): `zfs receive -o volblocksize` is refused
  through 2.4.4, so its capability entry is pinned at 2.5.0, and
  receive-family entries now gate on the smaller of the userland and
  kernel-module versions (`RECEIVE_FAMILY` in
  `python/zfs_capabilities.py`). A new ubuntu baseline template
  profile joins the ITF's template set (it installs by direct kernel
  boot — the ISO's grub handoff dies on the serial-only guest).
- **ITF coverage for the campaign.** Journey j20 (backup property
  fidelity) exercises manifest capture, offsite travel, replay
  through the GUI payload, `.props`-sibling consumption, standalone
  replay over a replay-skipped restore, the receive-as-encrypted
  mixed-tree restore, and the FATAL keylocation guard; journey j21
  runs the probe matrix per baseline template; the GUI payload e2e
  matrix gained restore-manifest-replay and receive-as-encrypted
  scenarios.

- **Batched, connection-reused SSH probes (Dashboard).** On two-node
  systems each Dashboard refresh now gathers every per-host fact it needs
  — deployed version, ZFS version, OS detection, and (when the TTL cache
  expires) the iSCSI fence state — in one SSH round-trip per remote host,
  with each fact emitted between delimiters that the existing parsers
  consume unchanged. Every Python-side root SSH command now goes through
  `path_utils.ssh_command()`, which carries
  `ControlMaster`/`ControlPersist` (600 s, private control-socket
  directory with a plain-ssh fallback), so recurring callers ride one
  reused connection instead of logging in per fact: the automatic
  refresh no longer floods the compute node's system journal with login
  noise (~14,000 lines/hour at the 30 s default cadence).
- **Datasets mount-refusal visibility.** A refused Mount now surfaces in
  one warning dialog naming the blocking dataset-lock holder(s) —
  dataset, lock type, and description; pid/script noise stays in the log
  line — instead of failing silently behind the enforcing lock fence. A
  selected row whose live state is already mounted refreshes the stale
  row, and the Mount button disables with an explanatory tooltip while a
  running operation (backup, offsite transfer, or send/receive) holds a
  conflicting dataset lock. `zfs_lock_manager` gained `check_local()`
  (the lock walk over local files only — never the remote authority, so
  it is safe for button sensitivity) and a public
  `conflicting_lock_holders()` for refusal messages; a pool-root lock is
  listed exactly once as a holder.
- **Survey… selection preload (Blocksize Alignment).** The workload
  survey dialog preloads the dataset named by the selected Blocksize-scan
  row (Dataset and VM rows key the full dataset name; Pool and Device
  rows, an empty selection, and stale keys fall back to the first entry
  as before).
- **Guest-config mirror procedure (Installation manual).** An optional,
  per-site systemd trio (service + path + timer) that mirrors the PVE
  guest configs to a directory a non-root diagnostic account can read —
  pmxcfs permissions are fixed by design (chmod fails even for root) and
  the www-data group route would expose PVE's private keys and
  credential hashes.

- **Encrypted-aware boot verification (R-08).** `export-iscsi-state
  --check` now speaks a three-verdict protocol: exit 0 on match, exit 3
  when every drift line is keys-pending — each missing-live LUN/backstore/
  grant traces to a map backstore whose dataset reports `keystatus
  unavailable` (the expected keys-absent-boot shape; the keystatus probe
  stays in bash) — and exit 1 on any other drift, fail-closed when keys
  are already loaded, the dataset is unencrypted, or it cannot be read.
  The boot drop-in journals exit 3 as `post-restore verification PENDING`
  and reserves FAILED for unexpected drift: an every-boot *expected*
  FAILED trained operators to ignore the verifier exactly when real
  drift arrives. Older deployed drop-ins conservatively map exit 3 to
  FAILED during a version skew — never a false OK. The j15/j18 journey
  oracles expect PENDING and the boot-journal parser gained a `pending`
  mode.
- **Rolling-chart X ticks and doubled height.** The Performance rolling
  charts share one X-tick grammar (`charting.rolling_tick_count`: two
  ticks on a narrow window, three from a 12 s span, five from a minute)
  drawn identically by both renderers — the Cairo fallback now draws
  tick marks with age labels between the ends, thinning interior labels
  that would collide at their measured font width. Every rolling chart
  is twice as tall (`ROLLING_CHART_HEIGHT` = 220 px in both renderers).

### Fixed

- **Receive-as-encrypted transfers could never run.** `zfs receive -o
  encryption=on` refuses embedded-data (`-c`) streams, and the engine
  sent every stream `-cw`. Sends for an encrypted receive now go
  plain — the initial receive and every later receive into the
  destination it created (the destination-encryption probe re-runs
  per transfer step, because step 1 is what creates the destination);
  encrypted sources keep their raw `-cw` path. Property fidelity for
  these transfers is the manifest replay's job, which is exactly what
  it is for.
- **Unpaced restore/read-through pipelines never transferred.** With
  no enclosure rate cap applied, `zfsrestoresendstream` and
  `zfsreadthru` ran an empty pacer-array expansion as a pipeline
  segment — a null command that swallows the stream (bash 5.2), so
  the restore read instant EOF and the read-through silently stopped
  reading. Both scripts now compose the pipeline by branch
  (paced/unpaced), the same four-shape composition the transfer
  engine uses. A regression of the 0.133.0 rate-governance rework,
  hidden from unit mocks and caught by journey j20.
- **CI dependency install on the Ubuntu 26 runner.** Distro Python
  packages without pip metadata (Pygments, requests) aborted the
  whole install when a requirement resolved a newer version; pip's
  own copies are installed first with `--ignore-installed`.
- **A unit test depended on the runner's ZFS state.** The backup-rsync
  page-runner case called the real destination mount-chain fence (a
  live `zfs list`), so on a runner where that query fails the step
  was refused and the assertion failed. The fence is now mocked and
  the case is hermetic.

- **Guest-agent probe argv (Blocksize Alignment).** The prober sent the
  invented `qm guest ping <vmid>` form, which PVE 9 rejects as an
  unknown subcommand — every VM therefore reported "guest agent
  unavailable" regardless of its actual state. The probe now sends the
  canonical `qm guest cmd <vmid> ping`; failures are classified
  specific-first against PVE's own die strings (agent not configured in
  VM options, agent not running, VM not running, agent error with the
  underlying description; unknown shapes keep the generic label plus a
  short excerpt), and the raw stderr of a failed `qm` call is WARN-logged
  so a mislabel can be re-diagnosed after the fact.
  `validate-guestfs-probe`'s self-check now pins the exact ping argv.
- **Hold reapply after lineage-skipped restores.** `zfsreapplyholds`
  treated an already-held tag as a failure, so a restore whose
  destructive pass was skipped by the verified-lineage gate ended with a
  wall of "Failed to apply hold" WARNs over holds that were never
  removed. An already-present tag is now reported as the desired end
  state (VERB line, counted in the summary as "N already present");
  genuine hold failures still WARN. The Bash test mocks were made
  faithful to real zfs: `zfs hold` refuses duplicate tags, `zfs destroy`
  drops the destroyed subtree's holds, and a forced-failure knob
  exercises callers' genuine-failure branches.
- **Scrub Manager Scan Line cell.** The cell drops zpool's redundant
  `scan:` field label (the column header already says Scan Line); the
  raw record is kept in `ScrubInfo` and in diagnostic logs.

- **Backup page step tables were crushed at short window heights.** The
  Pull Steps table showed only a few of its rows behind its own
  scrollbar; the page now sizes naturally (NATURAL vscroll policy,
  non-expanding tables) so every step row stays visible and the
  page-level scrollbar carries the overflow — the same behavior as the
  other tabs' tables. The ZFS keys labels also carry their entries'
  tooltips now instead of falling through to the Advanced expander's
  generic one.
- **Performance charts drew straight interpolation lines across dark
  periods.** Sampling only ran while the tab was visible, so the window
  held samples hours apart. Sampling is now continuous for the GUI's
  whole lifetime; a genuine stall (a gap beyond three intervals, floor
  60 s — a suspended host) re-baselines interval rates to "—" and the
  rate charts skip the point instead of averaging across the gap, and
  unmeasured values no longer draw as zeros.

### Changed

- Sends into an encrypted destination from an unencrypted source are
  plain instead of `-cw` (see the receive-as-encrypted fix above);
  every captured setting still comes back through property replay.

- **Blocksize ladder readability.** Ladder rows are deliberately
  double-height in both renderers (matplotlib and the Cairo fallback
  share `LADDER_ROW_HEIGHT`), with somewhat smaller row/Y-axis labels
  (matplotlib 11 → 9.5; Cairo keeps 13 px ticks/legend with 11.5 px row
  labels, the gutter re-measured at the label size).

- **`python3-matplotlib` is a required GUI prerequisite.** The
  Performance page's high-quality renderer is offered by the installers
  and the upgrade prerequisite gate (one apt package); a pip `--user`
  install under a home directory remains invisible to the root-run GUI.
  The built-in Cairo fallback still takes over at runtime when the
  import fails, so the GUI keeps working either way.
- **A rate of zero is refused everywhere.** The pacer divides by the
  rate, so zero cannot be paced: `parse_rate` raises, the bash and GUI
  validators refuse it, and the Set Max I/O Rate dialog shows the full
  syntax (bare digits are bytes per second, suffixes are 1024-based)
  with a zero-specific refusal line. A zero cap saved by an older
  version fails open like any other non-grammar value.
- **`export-iscsi-state --check` exit codes are part of the contract**
  (0 / 3 / 1 as above) — wrappers that branch on its rc should treat 3
  as the expected keys-absent-boot verdict.

### Tests

- New suites for the manifest library, the replay entry, and the
  engine's manifest integration; the receive-as-encrypted suite pins
  the plain-send law (step-1 plain, plain catch-up into the created
  destination, encrypted sources keep `-cw`); the restore-stream
  suite guards the branch-composed pipeline shapes at the source
  level; the page-runner backup case no longer shells out to the
  host's ZFS.

- Dashboard: gather-level pin that the batched probe result feeds the
  Configuration card and the TTL-cached fence check (red-proofed by
  dropping the call-site arguments); probe suites (script sections,
  round-trip parsing, unreachable-host fallback, OS-detection precedence,
  no per-command ssh when the probe map is passed).
- `path_utils`: `ssh_command` argv (private control-socket dir selection,
  plain-ssh fallback when no dir is creatable).
- `zfs_lock_manager`: `check_local` walk (pool-root fence, never the
  remote authority) and holder listing for refusal messages.
- Datasets: mount-refusal dialog cases (holder naming, exception
  fallback, already-mounted refresh, mixed batch, canmount=off batch,
  refused parent-mount batch) and Mount-button lock-fence sensitivity
  with tooltip precedence.
- Alignment: the guestfs classifier against PVE's die strings including
  the exact ping argv pin and raw-stderr WARN line; Survey preload cases
  (Dataset/VM rows, Pool/Device, empty, stale keys); ladder font-size
  assertions for both renderers.
- Bash: faithful hold/destroy mocks, already-present tolerated vs
  genuine-failure WARNed reapply tests, and a user-hold aborts the
  destructive full copy.

- New realized-window suites `test_backup_realized` and
  `test_rolling_realized` (with their child-process checks and manifest
  rows): the real Backup and Performance pages built in realized
  windows on a private Xvfb — never the ambient display — locking the
  pull table's natural sizing and, under both chart renderers, the
  doubled height, the shared tick grammar, and the post-stall
  re-baseline.
- The `--check` verdict matrix (keys-pending exit 3, loaded/unencrypted/
  unreadable fail-closed, mixed drift), the drop-in design test now
  requires the PENDING branch and the FAILED fallback, the required-
  matplotlib failure tests replaced the optional-warn ones, the
  memory-timer lifetime tests replaced the start/stop ones, zero-rate
  cases across all four grammar mirrors.

### Documentation

- User guide: restore (property replay, receiving a restore as
  encrypted, the plain-transfer behavior), daily backup, offsite
  backup (manifest travel and lockstep retention), and the GTK GUI
  page (Restore-tab toggles); messages-manual rows for every manifest
  and replay message; developer guides (global variables, command and
  module pages, integrated testing, ITF coverage); GLOSSARY entries
  for property manifest, receive as encrypted, receive family, and
  probe.

- Messages manual: reapplyholds already-present row and new summary
  format; Datasets mount lock-refusal WARN row and dialog notes.
- User guide: Dashboard batched-probe note, Survey preload section and
  button row, Mount row lock-fence description; Scrub Scan Line wording
  stays accurate.
- Developer guide: python-modules rows (`_probe_remote_host`,
  `ssh_command`, `remote_version_path`, classifier, Survey preload);
  charting ladder vocabulary; data-structures `vm_disks` /
  `guest_fs_failures` rows; installation guest-config mirror procedure;
  testing per-suite coverage rows refreshed.
- GLOSSARY: dataset lock, guest agent, SSH connection reuse
  (ControlMaster).

- Two-node guide: the `--check` exit codes; two-node-config: the three
  boot verdicts and the version-skew behavior; messages manual: the
  keys-pending WARN, the PENDING journal row, reworded DRIFT/FAILED
  rows, and the removed stale optional-matplotlib warn row. GUI guide:
  Performance continuous sampling, stall re-baseline, X ticks, required
  matplotlib note; Backup natural sizing and keys hover; the enclosure
  rate dialog's zero refusal and syntax. Charting note: continuous
  sampling, tick grammar, required-prerequisite status. Concepts: the
  absolute-I/O limitation spelled out. Data structures: `refresh_seconds`
  semantics and the zero-rate grammar. Integrated testing: j15/j18
  PENDING oracles. Testing guide: new suite rows. Prerequisites:
  matplotlib moved to System Prerequisites. README screenshots
  refreshed; `GLOSSARY.md` gains ACL, DEL, and related entries.

## 0.137.0

*Released 2026-11-01*

### Added

- **Storage-IP portal binding on fresh installs.** LIO portals are
  host-level sockets: while any TPG on the host rides the default
  `0.0.0.0:3260` wildcard, no specific `:3260` portal can be created
  anywhere (live-verified — a per-target create-then-replace is
  impossible). `setup-iscsi-targets` therefore binds portals in a
  post-loop pass: on an all-fresh install (every target created this
  run) it purges the wildcard from every TPG and binds the configured
  storage IP on each, so the dedicated storage network is the
  isolation boundary from the first boot; on a host with any
  pre-existing target nothing is purged (removing a wildcard an
  established target rides would drop live sessions) — only the
  per-target specific add is attempted, with an honest WARN when the
  host-wide wildcard blocks it. A failed specific bind rolls the
  wildcard back so no TPG is left serving-less, and a TPG that cannot
  get any portal back is a FATAL (the never-strand-a-TPG law). Portal
  creation uses the two-argument `portals create <ip> <port>` form.
- **State-map ACL grants dimension (map version 2).** The pool state
  map now records, per ACL initiator, the exact `mapped_lun ->
  tpg_lun` pairs the initiator holds — the shape a total-loss rebuild
  needs, because a non-identity grant (the initiator sees TPG LUN 0 at
  mapped LUN 8) dissolves to identity on every identity-based rebuild.
  `export-iscsi-state` writes `version: 2` maps with the pairs and its
  `--check` reports moved, missing, or unrecorded grant pairs as
  drift. `reconcile-iscsi-state` recreates recorded pairs exactly — in
  either TPG mode, since a demo-mode login can only self-generate
  identity grants — and a pair already present but mapping a different
  TPG LUN is refused (FATAL), never remapped. The ACL grant heal in
  `iscsi-recover-encrypted-luns` and `iscsi-add-encrypted-luns`
  recreates recorded pairs and leaves an initiator whose recorded set
  does not include the LUN ungranted instead of blanket-granting
  identity over the record. Maps written before version 2 carry the
  old initiator-name list; readers accept both shapes, legacy maps
  keep today's identity-grant behavior, and a legacy map is refreshed
  to version 2 at its next save. A map generated on another host never
  supplies grants. Any failed apply action now blocks the map refresh,
  so a failed grant cannot let the refresh overwrite the recorded
  authority.
- **Contribution guide.** `CONTRIBUTING.md` and a README Contributing
  section document how outside contributions are processed: issues
  first for anything substantial, small rebased-on-`main` pull
  requests, honest statements of what was tested, manual review of
  every submission (nothing merges automatically), and the AGENTS.md
  coding contract; `VERSION` and the change log stay maintainer-only.

- **Config-generation downgrade safety.** Switching back to an older
  release can no longer leave a newer config paired with older software.
  The GUI's config loader now archives the exact loaded config, keyed by
  generation, to `config-archive/config.v<N>.json` beside `config.json` —
  before every forward migration and, pristine, whenever a build reads a
  config written by a newer release (that WARN now names the cause and
  the remedy). `switch-version` gained a config-generation gate that runs
  before any wiring change: a downgrade restores the target generation's
  archived config (the newer one is preserved for the switch back), and
  with no archived config of the target generation the switch refuses
  outright — `ZFSUTILITIES_ALLOW_CONFIG_DOWNGRADE=1` archives the newer
  config aside and starts the older release from default settings
  instead. Unknown target generations (pre-schema releases) and missing
  saved configs skip the gate.
- **Oldest-snapshots section in `zfsshowbigstuff`.** A new section
  between the recordsize block and the sort sections lists the `count`
  (default 5) oldest snapshots under the target — recursive, oldest
  first, with name, creation, and used. The usage line now documents
  that `count` applies to every section, not only the smallest datasets.
- **`j19-baseline-capture` upgrade journey.** The trust-on-first-upgrade
  path (F-025): when an old tree has no deployment manifest and no
  obtainable release tarball, `upgrade-zfsutilities` captures a baseline
  manifest from the active tree and scans against it on every later
  upgrade. j19 provisions no pristine scan source (new
  `ITF_UPGRADE_BASELINE=none` staging knob) and walks the full contract
  live — pre-capture modifications absorbed into the baseline, a second
  upgrade detecting modified, added, and removed files (the removal
  classification's first journey exercise) with local-content salvage,
  then switch-version and wiring verification. With j10 and j12 this
  completes the single-node upgrade coverage; the two-node remote-target
  surface is recorded as a gap row in the ITF coverage map.
- **`GLOSSARY.md`** at the repository root: plain-language definitions of
  project terms (CI, controlled reboot, green, mock, shape, suite, TTL,
  config version, drift, …) with project-specific anchors, maintained
  proactively as jargon surfaces.

- **Tooltips across the GUI.** Nearly everything explains itself on hover:
  every column heading, entry field, and clickable widget on the nine tab
  pages, and every dialog opened from them — including the Logs tab's
  tables. A disabled action button shows the reason it is unavailable
  (and the static description returns when the reason clears); entries
  that ask you to type a pool or disk name to confirm a destructive
  operation explain that rule on the entry itself; sortable column
  headings note that clicking them sorts the table; table cells whose
  text is clipped with an ellipsis show their full text on hover.

### Fixed

- **`targetcli ... | grep -q` presence-probe race.** Under
  `set -o pipefail`, a piped `grep -q` flips a FOUND object to
  "missing" when grep exits on the match while targetcli is still
  writing (SIGPIPE -> 141 -> pipeline failed) — live-proven by a
  reconcile run refusing a live target whose iSCSI sessions stayed up
  throughout. Every presence probe across the iSCSI family now
  captures the listing once and greps the captured variable:
  setup-iscsi-targets (target, ACL, and portal probes), reconcile,
  iscsi-restore-luns, iscsi-recover/add-encrypted-luns, the vm-disk
  attach/detach/remove/new/rename/move family, clone-vm, zfsclone-vm,
  sever-vm-clone, unarchive-vm, zfsdelfs, zfs-diagnose-busy,
  restart-iscsi-services, ensure-restored-vm-iscsi, and
  `iscsi_grant_lun_to_acls` in iscsi-lib.
- **Cross-file test pollution (restore -> checkagainst).** Running the
  restore-page and checkagainst-page suites in one pytest process
  failed checkagainst dialog assertions that pass per-file; both
  suites' module-level GUI mock contexts are now fresh, so each file
  binds its own mocks.

- **Cross-suite test-order pollution retired.** GUI test suites evict
  previously imported real-GTK module bindings before their mock import,
  and the restore/checkagainst suites use fresh per-suite mock contexts,
  so a page module can never stay bound to another suite's
  `gui_helpers` nor accumulate shared mock history — fixing the
  recorded restore-then-checkagainst pytest ordering failure class for
  good.

- **Offsite pools are no longer flagged as missing.** The Dashboard's
  pool-identity warning exempts pools marked as offsite candidates in the
  Pools tab from the "configured but not imported" shape — an offsite
  rotation pool is routinely disconnected by design. The other identity
  shapes still fire for offsite pools: an offsite pool that is imported
  under a known name with a changed GUID still warns.
- **Root runs stop leaving root-owned `__pycache__` behind.** The GUI
  entry and the sudo pytest legs redirect root bytecode caching to
  `/var/cache/zfsutilities/pycache` (override with the
  `ZFSUTILITIES_PYCACHE_DIR` environment variable; an interpreter-level
  `PYTHONPYCACHEPREFIX` is respected and left alone), so root-owned cache
  files stop reappearing in user-owned checkouts. One residual: the first
  sudo pytest import after a `conftest.py` edit can still leave one
  root-owned `conftest...pyc`.
- **Unmounting after a failed pool export is idempotent.** A failed
  `zpool export` has usually already unmounted the pool's datasets as
  part of its attempt, so the follow-up unmount no longer reports failure
  on a target the kernel answers "not currently mounted": the repository
  layer treats that answer as success, and the Datasets page skips the
  call entirely when its live listing already shows the selection
  unmounted (a stale page row). New `INFO`/`VERB` messages document the
  mount state on that path, and the Datasets page re-reads its tree on
  every switch to the tab so externally-changed mount state cannot
  linger.

### Changed

- **All tables size to their rows.** Every treeview in the GUI — the
  nine tab pages, dialogs and wizards, the editable variable lists, and
  the pool watch window — now grows with its content up to a 20-row cap
  and scrolls inside beyond it, instead of keeping a fixed-height
  window; a short or empty table keeps a compact window. The page
  viewports size their content by natural height, so small windows no
  longer crush both tables of a two-table page (the page scrollbar
  engages instead). The Dashboard Tasks table's former constant ten-row
  window follows the same uniform rule now, and the Pools page's
  top/bottom divider defaults on first map to the pool table's natural
  height (a saved divider position still wins). Callers of
  `gui_helpers.capped_treeview_scroll` that want the old fixed-window
  behavior pass `fixed_rows=True` explicitly.

- **Numbered input prompts are tinted bright blue.** The log panel colors
  the `INFO: [Input N][label]` questions the GUI is waiting on you to
  answer, so they stand out while reviewing the log.

### Tests

- Portal unit mock rebuilt to model host-level sockets — shared
  `ip:port` references and an ANY-bind blocking specifics — replacing
  the per-TPG mock that let units stay green against an impossible
  mechanism; the demo-mode guard audit tracks the captured-probe
  shape. Grants-dimension suites across export (golden regenerated,
  legacy no-false-drift), reconcile (pairs rebuilt on demo TPGs,
  mismatch refused, refresh gate), and the encrypted-LUN heal paths.
- Dashboard refresh-thread drain in the shared conftest plus per-test
  private TTL caches and a controlled clock for the three dashboard
  cache suites — the CI failures these fix were observed on the
  published 0.136.0 tree, not locally reproducible. Executed repair
  plans pruned from the registry; the findings register keeps its open
  rows only.

- New coverage: config archiving (migration, newer-than-build with
  remedy WARN, no-archive-on-match, freshest-wins) and the
  switch-version gate (restore, refuse-without-mutation, override,
  upgrade-untouched, skip cases; the suite's environment now redirects
  the config path away from the host's real config);
  `zfsshowbigstuff` oldest-snapshots section (default five, count
  honored, ordering); the pools-page first-map divider default; the
  j19 journey registered in the ITF driver. j10, j12 (X2 kill-race
  fixed to wait for the version directory), and j19 ran green on the
  release tree.

- Per-surface tooltip assertion suites across the tab pages, dialogs, and
  shared helpers (header labels, stored static action tooltips with
  runtime disabled-state reasons, clipped-cell hover behavior); dashboard
  pool-identity exemption (offsite exempt, sibling non-offsite still
  warns, GUID mismatch still warns); unmount idempotence at the
  repository layer and the stale-row skip on the Datasets page; root
  bytecode redirect (env override, interpreter prefix respected, non-root
  no-op); input-prompt tint tag.

### Documentation

- Two-node guide: portal-binding pass and the recorded-grant behavior
  of every rebuild/heal flow; data-structures: the version-2 map schema
  and its legacy shape; messages manual: the new portal-binding and
  grant messages; restore guide: why backups are not reblocked to the
  largest block size; integrated-testing: the j05/j16 journey updates;
  README: Contributing section.

- `switch-version` gate semantics, environment-variable and
  data-structure rows; `zfsshowbigstuff` oldest-snapshots section and
  flow; message-manual rows for the new gate WARN/FATAL/INFO lines, the
  reworded config-version WARN, the archive-failure WARN, and the
  oldest-snapshots header; GUI guide table passages rewritten for the
  natural sizing; testing-guide suite descriptions; path-layout row for
  `config-archive/`; integrated-testing j19 section and ITF coverage-map
  gap row; new `GLOSSARY.md`.

- New **Tooltips** section in the GTK GUI guide; the Dashboard's
  Warnings list now enumerates the pool-identity warnings including the
  offsite-candidate exemption; the input-prompt tint is described with
  the log panel. The messages reference documents the new export/unmount
  `INFO`/`VERB` messages. The developer testing guide documents the root
  bytecode cache redirect and its residual.

## 0.136.0

*Released 2026-10-30*

### Added

- **Interrupted restores resume.** A restore that is cancelled or
  interrupted — GUI closed, host rebooted, SSH drop — can simply be run
  again: the rerun analyzes each destination dataset and completes only
  what is missing. A destination whose snapshots GUID-match the source
  already holds completed restore work, so the destructive full-copy pass
  skips it and the incremental pass catches the remaining snapshots up; an
  interrupted resumable receive continues from its resume token (a stale
  token is discarded and the dataset continues down the same checks); only
  a destination without a verified lineage is destroyed and fully
  re-copied, as a first-run restore would be. The analysis is per dataset,
  so a run interrupted mid-way resumes correctly in one pass, and both the
  GUI's Run Restore and scheduled restore profiles use this behavior. In
  `zfs-send-receive` the new `$restore_resume='Y'` parameter gates the
  lineage skip (default `'N'` keeps normal backup semantics — a verified
  common lineage is still destroyed and re-copied there); dry-runs report
  the would-skip per dataset. Resume tokens left by interrupted receives
  are honored on every pass regardless of the flag.
- **Miscellaneous Logs section on the Logs tab.** A collapsed second
  list between the main list and the viewer holds the high-volume logs
  that are not runner output: one session log per directly-executed CLI
  script (type `cli`, the script's name in the Name column; any future
  writer type outside the core set lands here too) and the persistent
  scrub-manager and pull-step rsync logs with their rotations (types
  `scrub` and `rsync`). The main list stays focused on the core runner
  types plus the cron log. Both lists share one indexing pass — entries
  are never dropped for files owned by the other list — and feed the
  same log viewer; selecting in either list clears the other so the
  viewer always has a single source, right-click delete and **Delete
  Selected** act on rows selected in either list, and the section title
  shows the current row count. The retention setting prunes `cli`
  session logs exactly like the main list's; the persistent logs are
  managed by logrotate (`scrub`) or daily self-truncation (`rsync`), like
  the cron log. The rsync log's location is now a `rsync_pull_log` key in
  the paths configuration (default `/var/log/zfsutilities/rsync-pull.log`)
  instead of a hard-coded constant.

- **Concurrent LIO mutator fence.** The two scripts that rewrite the
  iSCSI target configuration — `reconcile-iscsi-state` and
  `iscsi-restore-luns` — hold a refuse-never-wait lock
  (`zfslock_acquire_lio_mutator` in `zfslockmanager`) across their
  mutate-and-rescan window, so two mutators can never interleave
  writes to the target configuration; the refusal names the holding
  script, and a lock-manager error fails closed. Apply summaries are
  apply-truthful — "N of M planned" per dimension — instead of
  counting planned work as done.

- **Run-completion notifications: desktop and email.** Every finished
  run — scheduled profile, Run Now, or a tab's interactive run — can
  notify through two independent channels. Each channel picks a mode
  (Off — the default, Failures only, All runs) and a per-run-type toggle
  set (Backup, Offsite backup, Restore, Retention prune, Scrub, Dataset
  action; the GUI's prune runs report as retention), so email can carry
  only backup and scrub results while the desktop shows every failure of
  every type. Failures-only reports failed runs; cancellations report in
  All-runs mode only; no-op skips (duplicate invocation, unmatched
  weekday ordinal) never notify. Delivery is best effort — a
  notification problem WARNs to the session log and never affects the
  run it reports on.
- **File → Notifications… dialog.** Modes, toggles, and the SMTP
  connection (server, port, STARTTLS/SSL/none security, username,
  password, From address, comma-separated recipients) with a masked
  password entry; **Show test notification** and **Send test email**
  exercise the delivery path with the dialog's current — including
  unsaved — values, reporting the outcome next to the button. The SMTP
  password is stored in a root-only `0600` file
  (`/etc/zfsutilities/smtp-credentials.json`), separate from the shared
  config; an empty password on save removes the file so no stale secret
  survives disabling SMTP authentication.
- **Delivery plumbing.** Desktop bubbles go to the logged-in desktop
  session's notification daemon — target user resolved from `SUDO_USER`
  (or the `ZFSUTILITIES_NOTIFICATION_DESKTOP_USER` override), then the
  X11 socket owner — preferring `notify-send` and falling back to
  `gdbus` (`dbus-send` cannot express the `a{sv}` hints argument); email
  goes through user-configured SMTP via `smtplib`, so it works from root
  cron without a local mail agent. On the GUI main thread delivery runs
  on a daemon thread and log lines hop back via `GLib.idle_add`, so a
  slow SMTP server can never freeze the interface; headless callers run
  synchronously. GLib is imported dynamically, so importing the module
  never requires `python3-gi` on GUI-less hosts. Delivery timeouts are
  environment-tunable (`ZFSUTILITIES_NOTIFICATION_DESKTOP_TIMEOUT`,
  `ZFSUTILITIES_NOTIFICATION_EMAIL_TIMEOUT`).

### Fixed

- **Encrypted-LUN recovery re-queries before failing.** A mapping
  create that reports the mapping already present no longer jumps to
  FATAL on the first refusal: the script re-reads the target's LUN
  list and fails only when the mapping is genuinely absent, closing
  a live-observed window where one incomplete `luns-ls` read wrongly
  blamed a foreign holder for the LUN index.

### Changed

- **The Restore tab always runs both parts.** The Part 1 / Part 2
  checkboxes are gone — every restore runs the full-copy pass from the
  oldest snapshot and then the incremental catch-up pass, which is what
  the resume behavior above needs to finish interrupted work. The
  confirmation dialog now always carries the destructive warning and
  spells out the resume behavior; saved profiles keep working unchanged
  (a configuration migration removes the stale per-part keys). The
  generated payload also cleans up its dataset-list temp file on every
  exit path, including a GUI cancel mid-run.
- **Unsaved changes are visible from the sidebar.** While a page with a
  Save button has unsaved edits (Backup, Offsite, Restore, Schedule,
  Pools, Checkagainst, Retention), the page's tab label in the sidebar
  turns red alongside the Save button, so pending work is visible without
  switching tabs; Checkagainst's tab also turns red while its derived
  entries are stale. Each **Add Profile to Schedule** button mirrors the
  Save button's red state too. The sidebar itself was rebuilt as a
  custom list (the stock GTK widget's row labels cannot be restyled from
  outside); its behavior is unchanged.
- **`zfshold` already-present notices demoted to `VERB`.** A hold tag
  already present on a snapshot — the designed outcome when nested
  datasets are matched by both their own call and their parent subtree
  call — no longer pollutes default-level logs; it is still visible in
  the GUI log viewers at the `VERB`/`DEBUG` filter and still counts as
  success.
- **Dashboard Tasks Date/Time tooltip.** The column header explains that
  waiting/running tasks show their start time while completed tasks show
  their finish time.

### Tests

- New `test-zfs-send-receive-resume` suite: the lineage gate skips
  GUID-verified destinations in the full-copy pass, unrelated
  destinations are still fully re-copied, the gate stays off for normal
  backups (no `restore_resume`) and for incremental passes, valid resume
  tokens are resumed and the dataset then caught up rather than
  re-copied, stale tokens are aborted with the dataset reprocessed, and
  dry-runs report the would-skip. The shared zfs mock models real-ZFS
  resume-token semantics (a completed receive consumes the token; a stale
  token fails the send), so token-retry loops terminate in tests as they
  do in production.
- The restore payload is asserted to enable `restore_resume`, always run
  both passes regardless of stale saved keys, carry the iSCSI ensure
  step, and remove its temp file on every exit path. Migration coverage
  drops the per-part keys (including a missing restore section); profile
  and config defaults no longer carry them.
- The Logs tab coverage spans both lists: type routing (core types main,
  `cli` and unknown types misc), persistent rows with rotations outside
  the session index, index entries kept for both lists, the expander
  count, cross-list selection clearing without viewer reloads, and
  delete acting on selections from either list.
- Sidebar attention is covered at the logic level (per-page cause OR,
  no-op on unchanged state, unknown pages tolerated), the window level
  (labeled rows, row activation, stack↔sidebar sync, red markup on
  dirty), and per page (dirty styling of Save plus the mirrored Add
  Profile button, tab red on dirty and clean restore, Checkagainst's
  stale cause, tolerance of missing buttons). The Dashboard tooltip and
  the registered action-button attributes have dedicated assertions.

- New suites cover the gating matrix (mode × result × run type), dispatch
  routing and never-raises semantics, message building, desktop command
  construction (notify-send / gdbus / neither), desktop-user resolution,
  both channels' best-effort paths, and the `0600` credentials file.
  GUI-thread safety is exercised directly: daemon-thread delivery off the
  main thread with the completion callback marshalled through
  `idle_add`, the thread-local log hop, and the GLib/log-sink guards.
- The profile runner's four notification exits — completed run, missing
  profile, cancellation while waiting for the profile lock, unhandled
  exception — and its silent skip paths (duplicate invocation, unmatched
  weekday ordinal) have dedicated tests, as do BackupRunner's finish and
  cancel hooks. The config layer gains a normalization suite (defaults,
  coercion, comma-splitting recipients, save round trip), the menu bar
  gains a Notifications-before-Quit ordering test, and the dialog suite
  covers load, collect, save, run/cancel, and both test buttons with
  unsaved values.

### Documentation

- User guide: new "Interrupted Restores" section in the restore guide;
  the GUI guide's Restore tab drops the per-part checkboxes for the
  two-phase + resume description, documents the Miscellaneous Logs
  section, the red sidebar tab labels, the mirrored red action buttons,
  the Checkagainst stale-tab red, the Pools tab red, and the main log
  list's full core type set.
- Reference: `$restore_resume` in the global-variables table and the
  `zfs-send-receive` module page (usage block and parameter table); the
  `zfshold` VERB semantics; `rsync_pull_log` in the data-structures
  paths table; the new test suite in the developer testing catalog.
- Messages manual: the removed "At least one restore part must be
  selected" row, the rewritten part-one/part-two phase markers, the two
  new lineage-skip INFO rows, and the `VERB:` hold row.

- User guide: the File-menu row and a Notifications dialog section; the
  profiles guide explains what notifies and what never does. The Python
  module reference covers both new modules including the environment
  overrides; the data-structures guide documents the `notifications`
  config object and the credentials file; the messages manual gains the
  delivery and dialog rows.

## 0.135.0

*Released 2026-10-28*

### Added

- **Post-restore boot verification.** A second `ExecStartPost` in the
  shipped `rtslib-fb-targetctl` boot drop-in runs
  `export-iscsi-state --check` after every boot restore and lands the
  result in the journal: `post-restore verification OK` when the live
  LUN topology matches the pool-resident state map, or `FAILED` with
  the check's drift detail beneath it. This is what the 2026-10-27
  boot incident lacked — a boot that restored 3 of 33 LUN mappings
  looked healthy. A normal boot shows `FAILED` while encrypted LUN
  keys are not yet loaded (the map records those mappings and live
  state does not); the line's own guidance — do not save config until
  reconciled — is correct in that window. The wrapper is bounded by a
  timeout and always exits 0, so a wedged `targetcli` can neither hang
  nor fail the unit.
- **Degradation on the Dashboard.** LUN shortfall detection now also
  reads the live iSCSI target tree and flags expected, loaded, but
  unmapped backstores — the incident's exact shape, previously rendered
  as "All VM disks are exported" — as warning rows with the existing
  Fix This action. A peer fence-failure warning reports a failed
  `zfsutilities-iscsi-fence.service` on the other node (silent when the
  peer is unreachable or the service is merely inactive between ticks).
- **Pool identity fence.** The exported iSCSI state map now records
  every configured pool's GUID next to its name, and identity changes
  surface wherever the map is read: `check-prerequisites --two-node`
  runs identity as its own detection pass, `setup-iscsi-targets`
  prints identity findings in their own warning block, and the
  Dashboard lists not-imported, not-configured, and GUID-changed pools.
  This is the silent-corruption class behind the
  `zpool import threeamigos fivebays` rename: identities are compared
  and reported, never rewritten, and reconcile is deliberately not
  offered for them.

### Fixed

- **Degraded-state gates counted backstores, not LUN mappings.** All
  three gates passed "33/33" while 3 LUN mappings were gone, letting
  the degradation persist into every saved config. `safe-iscsi-save`
  now stages the live config and refuses **before any write** when a
  still-expected TPG LUN mapping or ACL MappedLUN grant would be lost
  (atomic install only on pass; a loss whose backstore left the
  expected-backstores manifest is permitted with a WARN when the zvol
  survives — the stale-manifest signal). `export-iscsi-state` refuses
  to refresh a pool-resident map over a recorded mapping loss, and
  `reconcile-iscsi-state` runs the VM cross-check before the map
  refresh and names every blocking reason.
- **Boot drop-ins shipped a systemd escaping bug and no ZFS ordering.**
  A single `$` in an `Exec` line is expanded against systemd's own
  empty environment before bash parses the script, so the pre-start
  backup copied to a relative destination and landed at `/.pre-start`;
  every dollar is now `$$`-escaped, the boot restore is ordered after
  the ZFS import and zvol units (USB enclosures can enumerate after
  import-cache completes), and a structural test keeps every shipped
  `Exec` line free of unescaped dollars.
- **Encrypted-LUN recovery never restored ACL grants.**
  `iscsi-recover-encrypted-luns` rebuilt TPG LUNs but no MappedLUN
  grants, so initiators could not see the LUNs. Every path that
  (re)creates a LUN — recover (both loop paths), the boot-time add
  hook, `iscsi-restore-luns`, and reconcile — now grants the LUN at its
  index to every existing ACL initiator (idempotent). Reconcile's own
  grant command was syntactically rejected by targetcli all along and
  its `|| true` hid it; failures are now FATAL. `iscsi-restore-luns`
  additionally restores ACL nodes and grants exactly as recorded
  (non-identity mappings faithful; a present-but-wrong grant is
  reported, never remapped), and its record delimiter changed from `:`
  to `|` — IQNs contain colons, so the LUN-restore loop could never
  have parsed production data.
- **`check-vm-disk-paths` conflated ssh failure with reported
  problems.** An ssh exit of 255 to the storage host (or an
  unresolvable reconcile script path, previously a silent no-op
  returning 0) now draws its own warning naming the failure instead of
  the misleading "reported problems".
- **`sever-vm-clone` cutover state files are pid-qualified.** Two
  instances severing the same VM id within the same second shared one
  `/tmp` state file and destroyed each other's recovery state; the
  name now embeds the creating process's pid.
- **Test harness: failed suites' retained logs could vanish.** A
  subshell re-source of the test library truncated the owning suite's
  log mid-run, and an empty retained log was reaped by the next
  suite's sweep; retention now stamps the log non-empty and only the
  top-level suite shell may truncate it.

### Changed

- **`iscsi-add-encrypted-luns` no longer auto-assigns LUN indexes.**
  A manifest entry without a recorded index is skipped with a WARN
  (previously the next free index was silently assigned), so entries
  never leave unmapped backstores behind. A `safe-iscsi-save` refusal
  during the boot hook warns and still exits 0 — an `ExecStartPost`
  must not fail the unit — while `iscsi-restore-luns` propagates it as
  exit 1 after the iSCSI rescan.
- `safe-iscsi-save` can now refuse to write at all (see above); the
  state map's JSON gains a top-level `pools` object mapping pool names
  to GUIDs (additive; older maps remain valid).

### Tests

- New suite for `iscsi-restore-luns` (full four-dimension restore,
  non-identity grants, idempotent re-run, save refusal with rescan,
  unavailable-device skip, wrong-grant no-remap); the safe-iscsi-save,
  export, reconcile, add/recover, check-prerequisites,
  check-vm-disk-paths, setup-iscsi-targets, and switch-version suites
  gained the incident-shape, drop-in structural, identity, and warning
  coverage; the sever-vm-clone recovery tests take the exact state-file
  path from the product's own guidance (no `/tmp` globbing, so
  concurrent suite runs and stale residue cannot collide) with a
  name-shape pin; the Backup-page GUI contexts rebind the whole GUI
  layer per test, fixing cross-file pytest pollution where real
  widgets were constructed under a mocked `gi.repository` and every
  later real-gi call in the process died with `SystemError`.

### Documentation

- `two-node.md` covers the new gate semantics, recovery flows, the
  boot drop-ins and their expected `FAILED`-while-keys-pend line, the
  Dashboard warning surfaces, and the pid-qualified state-file name;
  the developer guide documents the `pools` map key ("pool identity,
  compared and never rewritten") and the drop-in design rules
  (`$$` escaping, ZFS ordering, the verifier); the messages manual
  carries every new INFO/WARN/FATAL line and the drop-in journal
  section; the Proxmox guide's manual recovery equivalent gains the
  ACL grant step.

## 0.134.0

*Released 2026-10-26*

### Added

- **Enclosure management on the Disks tab.** A new Enclosures section
  lists every discovered multi-bay USB/eSATA enclosure (name,
  kind/location, disk count, pools, max I/O rate), and the disk
  inventory gains an Enclosure column showing the configured name or a
  self-describing fallback — blank for internal disks, with partitions
  following their parent disk. **Set Max I/O Rate…** names an enclosure
  and sets its transfer-rate cap in the pacer grammar (blank =
  unlimited; invalid input re-prompts with the exact accepted grammar),
  storage host only on two-node systems, and stays available while a
  dataset action runs because it edits configuration only. The cap
  reaches every transfer the enforcement core (0.133.0) already paces;
  a change applies to transfers started after the save. Enclosure
  discovery failure fails open: the disk list is never blanked, tags
  and rows simply wait for the next refresh.
- **Live enclosure rates on the Performance tab.** The Live Charts view
  gains an "Enclosures — USB/eSATA Traffic" section: read/write rates
  summed over each enclosure's member disks over the iostat window,
  the configured cap, and % of cap computed on the busier direction (a
  paced transfer loads one direction at a time). Every leaf spelling
  `zpool iostat -v` prints — kernel and by-id names, whole disks and
  partitions — rolls up to its enclosure; an enclosure with no member
  in the report shows "—" rather than a possibly-wrong zero. One
  rolling chart tracks a read/write series pair per enclosure, rebuilt
  when the discovered set changes. This is also where I/O the caps
  cannot govern is visible: the rates are all enclosure traffic as ZFS
  reports it, including kernel-driven scrub, resilver, and destroy
  I/O. The section shares the Disks tab's inventory cache without
  blocking on it.

- **Rsync destination mount-chain fence.** Every local rsync
  destination — backup pull steps and the ZFS keys copy, in both the
  GUI Backup tab and the headless profile runner — is validated before
  the step runs: each filesystem dataset whose mountpoint prefixes the
  destination must be `mounted=yes` with a path that resolves to a
  real mountpoint, so an unmounted or shadowed destination (a later
  mount covering an ancestor — typically a pool root with
  `canmount=noauto` mounted after its children) refuses the step with
  a `WARN` naming the dataset instead of failing with a bare rsync
  mkdir error or, worse, writing into the covering filesystem. An
  unverifiable mount state refuses too — a destination that cannot be
  verified is never written to. A refused destination fails the run
  with `rc=11` even when every executed step succeeded, and `rc=11`
  with the mkdir-ENOENT signature is diagnosed as an
  unmounted/shadowed destination rather than a bare file-I/O error. On
  a clean chain, a missing destination directory below the deepest
  dataset mountpoint is created automatically (dry-runs log it
  instead), so a fresh destination needs no manual setup.
- **Graceful profile cancellation.** SIGTERM or SIGINT to the profile
  runner terminates the in-flight step's whole process group (steps
  now run in their own session, so the bash wrapper and its
  rsync/tee/zfs pipeline die together), starts no further steps, and
  aborts a profile-lock wait immediately. A cancelled run finishes
  with exit code 125 (`PROFILE_CANCELLED_RC`, outside rsync's 0–35
  and the tooling's other codes), a `cancelled` history entry shown
  with an amber marker on the Dashboard, and a `# END: cancelled`
  session trailer — distinct from a failure. The Dashboard's Cancel
  action now really cancels profiles: the profile branch sends
  SIGTERM to the runner's PID (it previously only logged advice
  pointing at other buttons), and a waiting profile cancels the same
  way.
- **Mount-order governance.** Unreachable mounts — datasets the kernel
  lists as mounted whose mountpoint path is missing or not a real
  mountpoint, whether shadowed by a covering ancestor or orphaned
  under an unmounted one — are detected and repaired as a maintained
  product invariant. The Dashboard lists every finding in **Warnings**
  and enables a contextual **Repair Mount Order** action for all of
  them; the Datasets tab offers the same repair scoped to a single
  selected filesystem or pool. The approval dialog renders the exact
  plan: which filesystems are unmounted (shadowed covers lifted as
  needed), the parents-first remount order, and the `canmount=on`
  corrections for erroneous `noauto` ancestors — applied first, so
  even an interrupted repair converges to the correct order at the
  next boot. A busy gate aborts before any unmount, every remount is
  verified to be a real mountpoint, and a mid-repair failure remounts
  everything parents-first with a message naming what to do next.
  **Unmount** also recovers unreachable mounts in place: orphaned
  mounts remount their unmounted parents (as before), and shadowed
  mounts lift the covering ancestor — busy-checked, shallowest first —
  then retry and remount what was lifted; the old "reboot required"
  advice is gone because no reboot is needed.

- **Datasets page: "Show Details in Log" button.** The context menu's
  *Send details to log* action — every ZFS property of the selected
  item streamed to the bottom log panel — is now also a toolbar button
  next to *Show Big Stuff*, for discoverability. It enables for exactly
  one selected pool, dataset, snapshot, or hold; volume partitions are
  not ZFS datasets and keep it disabled. Holds log their tag,
  snapshot, and dataset; everything else answers `zfs get all` on the
  full name.

### Fixed

- **`sever-vm-clone`: a failed phase-1 transfer now says so.** The
  transfer worker's exit was captured with a bare `rc=$?` while the
  script runs strict, so a failed worker killed the parent shell
  silently: the scripted recovery advice ("beyond the `@sever-*`
  snapshots no source data was touched — re-run sever-vm-clone to
  resume from the receive resume token") never printed, and the run's
  scratch results file leaked into `/tmp` (two files per failed run,
  growing without bound). The worker's rc now reaches the handler —
  the guidance prints, nothing destructive has run, and the scratch
  file is removed on every exit path (the `--continue` state file is
  deliberately kept).

### Changed

- `parse_zpool_iostat_v` now also returns the data section's leaf disk
  rows (group rows — `raidz*`, `mirror*`, `spare*`, `replacing*`,
  `draid*` — are excluded by name shape so leaf traffic is never
  double-counted); `logs`/`cache` rows are unchanged, and the L2ARC and
  SLOG tables filter by section as before. A new
  `parse_rate_limit` turns a cap string into bytes/second through the
  pacer's own parser, so the % of cap readout can never drift from what
  the pacer enforces.
- **`check-vm-disk-paths` runs strict** (`set -euo pipefail`), closing
  the last non-strict leaf in the bin/ family — the script was born in
  a parallel lane hours after the strict-mode campaign's tree was
  drawn and simply never saw it. Unexpected command failures now abort
  the fence run instead of continuing.

### Tests

- Suites for the cache attach (whole-disk and partition inheritance,
  fail-open discovery), the Enclosures section (config-name join,
  fallback display, selection preserved across refreshes), the rate
  dialog and save handler, button sensitivity including
  stays-enabled-while-a-dataset-action-runs, the parser's data-leaf
  semantics against a fixture covering every group shape, the
  enclosure rollup (absent vs idle-zero enclosures, unmapped and
  non-data rows), the Performance section and its chart rebuild, and
  the action-dispatch wiring for the new button and handler.

- New suites cover the mount-chain validator (clean, shadowed,
  unmounted, unverifiable, non-ZFS, and empty destinations), the
  shared destination fence (refusals, clean-chain directory creation,
  dry-run, remote passthrough), and both fenced-run shapes: pull steps
  and the ZFS keys copy each refuse and fail the run with `rc=11`
  while no rsync command is ever built.
- Cancellation is tested at three levels: flag semantics between
  steps and before the first step, cancelled-step output never
  diagnosed as an rsync failure, and real-subprocess SIGTERM journeys
  for both a running profile and one waiting on the profile lock —
  each asserting exit code 125, the `# END: cancelled` trailer, and
  lock release.
- Shadow-aware unmount and the repair engine are covered end to end:
  cover-lifting with restore, selection-scoped lifting, refusal when
  the cover is busy or unliftable, plan computation (orders, scope
  limiting, `canmount` fixes, clean-state triage), the approval gate,
  busy refusal running nothing, and failure-path parents-first
  remount. Dashboard coverage includes findings-driven button
  sensitivity, the full-scope handler, unreachable-mount warning rows,
  and the SIGTERM cancel branch for running profiles.
- Test files that had grown classes past their
  `if __name__ == "__main__"` guard were reordered so the guard sits
  at the end of the file; the sanctioned pytest runners are unchanged.

- New `test-sever-vm-clone` regression test for the transfer-failure
  path: the parent must reach its rc handler (resume guidance present,
  no silent death), no destructive operation may have run, and no
  scratch results file may leak. Red-proven against the reverted
  capture fix.
- `test-check-vm-disk-paths` restores the harness's own shell options
  after evaluating the (now strict) script text, and the script joined
  `test-strict-mode`'s strict family list.

### Documentation

- User guide: the Enclosures pane, the Set Max I/O Rate… button, the
  disk inventory's Enclosure column, and the Live enclosure rates
  section (with the monitored-not-capped story for kernel-driven I/O);
  the Python module reference documents the new functions and the
  shared-cache wiring; the data-structures guide covers the
  `VdevSample` section semantics, `EnclosureRates`, and the rollup;
  the messages manual gains the two new GUI message rows.

- The GUI guide documents both **Repair Mount Order** actions, the
  rewritten unreachable-mounts note (both shapes, lift-and-restore,
  the Dashboard flow, and the `canmount` rationale — no more "reboot
  required"), and the Profile cancel row's graceful path. The profiles
  guide explains the destination fence, the `rc=11` refusal, the
  auto-created destination directories, and the `rc=125` cancelled
  semantics. The messages manual carries the new fence, cancellation,
  and repair rows; the Python module reference documents the new
  public functions and the corrected import facts.

- gtk-gui.md: the new button's row in the Datasets actions table, and
  a note in the tree conventions that a top-level "pool" row on the
  Datasets page is the pool's **root filesystem dataset** — the pool
  object itself (live `zpool list` status, registry, scrub manager)
  lives on the Pools page.
- Developer testing guide: the real-pool integration table drops a
  scenario row that was never implemented (the suite has had seven
  scenarios since birth), and the `test-sever-vm-clone` catalog row
  records the new transfer-failure coverage.

## 0.133.0

*Released 2026-10-26*

### Added

- **Per-enclosure transfer-rate governance.** Enclosure discovery
  (`python/enclosure_inventory.py`) groups disks into multi-bay
  enclosures — USB disks by the hub directly under a root USB hub,
  SATA disks by PCI controller with the boot disk's controller
  excluded — with identity as a short hash of the sorted member WWNs,
  so it survives replug and port moves. The shared resolver
  (`lib/enclosure_rate.py`) computes the effective rate for a
  transfer: the minimum of the operation's own rate limit and every
  configured cap of every enclosure touched by the transfer's source
  and destination pools; one CLI serves the bash pipelines and one
  in-process seam (`ZfsRepository.effective_transfer_rate`) serves the
  GUI, so the two can never disagree. Caps live in the configuration's
  new `enclosures` section (`{id: {name, max_rate}}`; configuration
  version 30 migrates in place, an empty section changing nothing).
  Enforcement is wired through the shared engines: the transfer
  library resolves per send/receive endpoint pair, the archive engine
  resolves per archived/restored zvol, and clone-vm (both copy paths),
  `zfsrestoresendstream`, `zfsreadthru`, and the Migrate Pool resume
  path all pace through the same seam — operations that historically
  ran unlimited are capped too. Resolver failures fail open: a loud
  `WARN` and the operation's own rate as before caps existed, never a
  blocked transfer; with no cap configured every pipeline is
  byte-identical to its pre-cap form. Scrubs, resilvers, and destroys
  remain monitored only (kernel-driven I/O cannot be throttled from
  userland).
- **`j12-interrupted-upgrade` journey.** Kills a real
  `upgrade-zfsutilities` run twice — SIGTERM during the early phase
  (the EXIT trap must clean staging and nothing may be deployed,
  salvaged, or activated) and SIGKILL of the whole process group the
  moment the transcript shows the deploy marker (a partial
  `versions/<v>` dir without `MANIFEST.sha256` beside the killed run's
  salvage archive, current symlink untouched) — then proves the
  product's promise that re-running the same upgrade is the whole
  recovery. j10's upgrade staging is factored into the shared
  `itf_journey_stage_upgrade_env` (journeys/common.sh).

- **`repair-vm-disk-refs`** — the compute-host half of bare-metal-restore
  recovery (the mirror of `reconcile-iscsi-state`): re-points regressed
  VM-config disk references at the correct iSCSI LUNs by disk identity,
  never by LUN number. Each reference is resolved through the storage
  host's pool-resident state map to the backstore its (target, LUN) slot
  held at map time, then through the live topology to where that
  backstore sits now; only the by-path volume of the disk line is
  rewritten (`qm set`), with every option preserved byte-for-byte.
  Everything ambiguous is refused with evidence while the run continues
  with the rest: no map entry, a backstore that now belongs to another
  VM, not exported live (reconcile pointer), a running or unverifiable
  VM, two references resolving to one backstore. Map sanity gates refuse
  a map generated on another host or recording a different IQN
  prefix/storage IP; `--dry-run` reports without editing; every applied
  rewrite is verified against a live device, with an automatic iSCSI
  session rescan first.
- **`export-iscsi-state --print-map`** — read-only dump of the newest
  pool-resident state map as pure JSON on stdout: the compute host's
  recovery fetch path. Collects no live state, writes nothing, and
  needs no `targetcli`; mutually exclusive with `--check`.
- **Bare-Metal Restore Runbook (two-node)** in the docs: scenario A —
  storage host restored (fence/reconcile), scenario B — compute host
  restored (`repair-vm-disk-refs`), scenario C — both. Identity during
  recovery is the backstore name, never the LUN number.
- **Journeys `j13-iscsi-storage-restore` and `j14-iscsi-fence-recover`**
  — the iSCSI resilience campaign's end-to-end verification on the
  two-node lab: the 2026-10 incident shape staged honestly (LIO
  saveconfig and manifest regressed to a backup point with mtimes
  preserved, the post-backup LUN created through the product), the
  detector WARN, the map-driven reconcile rebuilding the backstore at
  the exact recorded LUN with LUN 0 untouched, the compute-host by-path
  link back, and the VM boot proof; then the compute half — fence units
  installed and enabled by activation, the manual detection tick with
  full identity, recovery through the installed systemd unit (real ssh
  reconcile), and the healthy tick after.
- **ITF run lock and acquire-time orphan fence** — `itf journey run` and
  `itf template build` serialize on a machine-global kernel lock
  (flock): a concurrent starter from any repo lane waits with
  heartbeats (or refuses instantly with `ITF_RUNLOCK_WAIT=0`), the
  holder is named across lanes to waiting starters and `itf status`,
  and the lock dies with its process (no stale-lock state, no cleanup
  verb). Because run guests outlive a dev-host restart, each start also
  refuses while guests recorded by an interrupted run still exist on
  their base — `--rerun` exempts exactly its takeover guests, and an
  unreachable base fails closed.

- **Unsaved-changes quit guard.** Closing the GUI while a tab with a
  **Save** button has unsaved edits now warns and lists the affected
  tabs (Backup, Offsite, Restore, Schedule, Pools, Checkagainst,
  Retention) in the same dialog as the existing running-tasks warning,
  so an unsaved deletion can no longer be silently discarded. Deleting
  rows without clicking **Save** counts as an unsaved change.
- **Cron log breadcrumbs.** Every cron firing appends two stamped
  lines directly to the cron log — `Scheduled run started (cron)` and
  `Scheduled run finished (cron) ... rc=N` — written past the fenced
  output streams. A schedule that stops firing now shows up as missing
  breadcrumb lines instead of an innocent-looking empty log.
- **Performance "Refreshing" indicator.** A small indicator next to
  the refresh-interval spinner is visible exactly while a refresh of
  the visible view is in flight — auto-refresh timer, toolbar Refresh
  button, and the Survey dialog's re-collect alike.
- **Changelog Archive.** Release history 0.46.1–0.129.0 moved
  verbatim to a dedicated archive page; the main changelog keeps the
  live series. A release series moves to the archive once a newer
  series begins.

### Fixed

- **Messages-manual enclosure rows.** The rate-governance message
  rows were pasted twice into the shared transfer section and
  archive-vm's own section kept its outdated row; the shared section
  now carries one current set and archive-vm its own.

- **Fresh two-node installs never got the iSCSI fence (F-026, found
  live by j14).** `install-two-node` activates the compute host before
  copying `node.conf` to it, and `switch-version`'s fence gate treated
  "no node config anywhere" as single-node and skipped silently. The
  gate now installs whenever `qm` is present and no config explicitly
  says single-node — a genuine single-node host always has `node.conf`
  at activation.

- **Silently dead scheduler — unescaped `%` in generated cron lines.**
  cron terminates a job's command at the first unescaped `%`
  (crontab(5)), so the timestamp stamper's `strftime` format and user
  conditions such as `date +%d` killed every scheduled run with an
  unterminated-quote shell error that `MAILTO=""` discarded — zero
  output, zero session logs. The generated command field now
  backslash-escapes every bare `%` (an already-escaped `\%` is left
  untouched); the Schedule tab's crontab preview shows the escaped
  literal file form, and the live drop-in converges to the fixed
  content at the next GUI start or scheduled run.
- **Checkagainst "User entries" resurrection.** Automatic UI-state
  saves (window geometry, column widths, view choices) rewrote the
  entire configuration file from the session's in-memory snapshot, so
  a session still holding deleted rows wrote them back to disk. UI
  state is now saved by re-reading the file under the config write
  lock and merging only the `ui_state` section — UI trivia can never
  clobber data sections again on any page (a whole-file write happens
  only when no readable file exists, e.g. the first launch write).
- **Performance page long-note layout.** Availability note labels did
  not wrap, and an unwrapped label's minimum width is its full text
  width, so a long degraded-host note pinned the page's minimum at
  that width and gave the page itself a horizontal scrollbar that
  shadowed every table's own. Note labels now wrap; each section keeps
  its own scrollbar and the ladder keeps its content-minimum floor.

### Tests

- Suites for the resolver (pure + CLI + fail-open), the inventory
  (grouping, identity, injectable collectors), the migration
  (29→30 seeding/preservation/idempotence), the config helpers, the
  repository seam, and per-script pacing for every newly wired
  consumer, including the restoresendstream fail-open path.
- Test-suite /tmp litter eliminated: rootcheck stub dirs
  (zfsshowbigstuff, zfswipe, list-vm-disks) are exit-trap cleaned, and
  the check-vm-disk-paths rescan-mock leak (a command-substitution
  array append that never reached the cleanup loop) is fixed.

- New `test-repair-vm-disk-refs` suite: the identity chain, options
  preserved byte-for-byte, every refusal class, the map sanity gates
  (host, IQN prefix, storage IP), dry-run, the two-round-trip fetch,
  and post-apply verification with rescan recovery.
- `test-export-iscsi-state` covers `--print-map` (newest-wins,
  read-only proof, the no-targetcli path, `--check` exclusion); the
  `test-switch-version` fence expectation flipped to require
  install+enable on a no-config compute host; `test-itf-driver` covers
  the run lock (holder record, wait/refuse, status section) and the
  orphan fence (refusals naming both recoveries, rerun exemptions,
  fail-closed bases, driver-level refusals).

- Cron `%` escaping fenced at the generator, the written drop-in, and
  the Schedule preview; breadcrumbs exercised through the real runner
  in a subprocess (from-cron pair with exit code, manual run silent,
  unusable cron log never fails the run); `save_ui_state` covered for
  external disk changes, disk `ui_state` merge, corrupt-file fallback,
  and first-write fallback; quit-guard dialog wording for tasks-only,
  changes-only, both, and clean close, plus the page predicates
  themselves; note-label wrapping and a long-note geometry scenario in
  the alignment realized check; the Refreshing indicator on both
  refresh paths and under the pending guard.

### Documentation

- two-node.md: the `repair-vm-disk-refs` section, `--print-map`
  synopsis/flow/return codes, the Bare-Metal Restore Runbook, and the
  switch-version fence row's new semantics; messages-manual rows for
  the new tool and flag; the integrated-testing guide documents the run
  lock and orphan fence; the developer testing catalog now lists every
  suite, the itf cluster and the iSCSI trio among them.

- User guide (closing the GUI, schedule condition field, cron log,
  Performance refresh control), developer guide (scheduler `%` law and
  breadcrumb audit trail), the messages manual (breadcrumb rows), and
  the Python module reference (`_write_cron_breadcrumb`) updated for
  the above; mkdocs nav gains the Changelog Archive page.

### Changed

- **README refreshed.** The current GUI screenshots are wired in
  (both previous image links had been broken since 0.128.0), the
  Highlights list names the twelve tabs in sidebar order, the MkDocs
  install line pins `mkdocs<2` (the project's prerequisite check
  rejects MkDocs 2.x), and the launcher sentence now says links in the
  installing user's home folder.

## 0.132.0

*Released 2026-10-25*

### Added

- **GUI payload e2e matrix.** One scenario matrix
  (`tests/python/e2e_support.py`) exercising the real payload builders
  and the real `BackupRunner` against the zfstest pools, driven from
  three contexts: the unprivileged dev container
  (`share/dev/run-e2e-container`, read-only `/dev/zfs` pass-through —
  every dataset-mutating scenario self-skips with a stated reason and
  the runner verifies the host pool set is unchanged), the dev host
  under sudo (`test_offsite_e2e.py` / `test_backup_payload_e2e.py` —
  headless runs through a GLib main loop with pty stdin and the
  input-hold REQ/ACK protocol), and the ITF guest (journey
  `j11-payload-e2e`, full mutating matrix). Scenarios carry a level
  (`none`/`read`/`mutation`) and an engine (`gui` protocol-on /
  `cli` protocol-off, as cron/terminal would run them); the matrix
  covers the offsite chain steps with holds, incremental and
  same-nextsnap reruns, dry-run, rollback, includes/excludes, live
  scrub pause/resume, resume-token recovery, backup
  full/incremental/destructive with hold preservation, prune, the
  rsync wrapper, the strict-mode leaf orchestrators, and a zfshold
  round trip.
- **`j10-release-upgrade` journey.** Exercises the release-upgrade
  path from a deliberately stale storage template (the old-version
  carrier), failing fast if the premise breaks; validated the
  pre-0.125.0 upgrader shape (no `upgrade-zfsutilities` on PATH — the
  upgrader runs from the downloaded tree) end to end.
- **`itf_guest_get`** (itf ssh helper): guest→dev file pull,
  mirroring `guest_put`.

### Changed

- **Strict-mode campaign — 33 orchestrators now run under `set -euo
  pipefail`**: the 29-script iSCSI/two-node family plus
  `zfssend`/`zfssendoffsite`/`zfsfullcopy`/`zfsrestore` (they source
  `zfs-send-receive`, whose strict line reaches them at the source
  point). Shared helper libraries deliberately carry no `set` line —
  strictness belongs to the orchestrator — and were made
  strict-caller-tolerant instead; the rules are codified in the
  developer guide's coding policies, including the `declare -gA
  name=()` initializer requirement for library global arrays.
- **`zfshold` holds each matching snapshot individually.** A tag
  already present on a snapshot is logged at INFO and treated as
  success (nested datasets are matched by both their own call and
  their parent subtree call, so duplicates are a designed outcome);
  any other hold failure is logged at WARN and fails the call — real
  failures are now loud instead of silently discarded. An empty match
  still returns 0.
- **`upgrade-zfsutilities` captures a trust-on-first-upgrade
  baseline.** When a host's active version has no deployment
  manifest and no release tarball is obtainable (pre-manifest
  versions, untagged releases), the change scan captures a manifest
  of the current tree on that host — local and remote — instead of
  leaving the host unverifiable; every future upgrade scans against
  the captured baseline.

### Fixed

- **GUI offsite runs aborted after verified transfers (strict-mode
  hotfixes, found live 2026-10-24).** Two latent defects surfaced by
  the strict flip: a bare `declare -gA` executed in
  `source_helper`'s function frame left library arrays that `set -u`
  shells cannot length-check — `iscsi_teardown` died mid-rebuild
  (`iscsi-lib.sh`, plus the same landmine fenced in
  `installer-lib.sh`); and the old `zfshold` pipeline aborted the
  payload shell on the first duplicate hold (`xargs` rc 123 under
  `set -e`) after both transfers had already succeeded.
- **Standalone `zfsdelfs` died under strict mode (`mydir: unbound
  variable`).** `zfsdelfs` defers its `bashinit` call for library
  use but resolved sibling helpers at file scope;
  `find_zfsutility_script` now tolerates an unset `mydir` (falling
  through to the deployed directories — the historical working
  behavior) and `zfsdelfs` seeds `mydir` from its own location when
  unset. Found live by the j07 archive run.
- **`new-vm-disk` single-node success runs exited 1** — the final
  summary statement was an unfenced `&&` chain whose false left side
  became the exit code under `set -e`.
- **The `zfs-send-receive` rollback holds-remaining guard never
  fired** — it read the upper-case variable name while
  `zfsdelallholds` sets the lower-case one; the guard is now live
  and pinned by a contract test.

### Tests

- New `test-zfshold` suite pins the hold contract: duplicate tag →
  INFO + rc 0 (including the exact parent-subtree + nested call
  shape from the live failure), real failure → WARN + rc 1, empty
  match → rc 0, missing pattern → rc 1.
- `test-strict-mode` guards the strict family (46 scripts), the
  library-array `declare -gA` law (static + live under `set -u`),
  the unset-`mydir` lookup, and a new exit-safety fence: a strict
  script's final statement may not be an unfenced `&&` chain (the
  `new-vm-disk` bug class; red-proven against the bug shape).
- Ten suites that source or eval now-strict scripts restore the
  harness's own shell options after the source point; the upgrade
  suite pins local and remote baseline capture; the payload e2e
  suites are registered in the requirements manifest.

### Documentation

- zfshold's messages-manual rows (duplicate-hold INFO, failure WARN)
  and its module section's behavior line and return-code table now
  match the per-snapshot implementation; the upgrade messages
  section documents the baseline-capture notice; coding policies
  codify the strict-mode laws and the shellcheck command now covers
  `share/dev/*`; the testing and integrated-testing guides document
  the payload e2e matrix and its three contexts.

## 0.131.0

*Released 2026-10-24*

### Added

- **Restore-time iSCSI detection (iSCSI resilience M3).** Three
  read-only detectors in `lib/iscsi-lib.sh` recognize the
  bare-metal-restore signature from live state: (a)
  `saveconfig.json`/expected-backstores manifest older than the newest
  VM zvol, (b) compute-host VM disk references (including efidisk)
  whose target/LUN is absent from the live LIO tree, and (c) manifest
  entries with no zvol. `check-prerequisites --two-node` reports
  findings as informational warnings — the gate stays read-only and
  findings never fail it — and `setup-iscsi-targets` prints the
  evidence after target setup and offers `reconcile-iscsi-state` with
  the same verified-evidence + `y/N` pattern as orphan-target
  deletion: declining leaves the system untouched, an accepted
  reconcile runs interactively under its own plan+confirm gate, and a
  failed one exits 1. Every detector skips quietly when its inputs are
  absent, so a pre-install or fresh-install host reports nothing.
- **Compute-host iSCSI fence — `check-vm-disk-paths` (iSCSI resilience
  M4).** Verifies that every VM-config disk reference (including
  efidisk) has its `/dev/disk/by-path/ip-…-iscsi-…-lun-N` link on the
  compute host; with `--recover`, a local `rescan-storage` first, then
  exactly one ssh running `reconcile-iscsi-state --yes` on the storage
  host, re-checking after each stage. A refused reconcile stays
  report-only — the fence never retries, guesses, or remaps. Runs from
  the new `zfsutilities-iscsi-fence.timer` (every 5 minutes, boot
  settle of 2 minutes; ticks stay journal-only via
  `ZFSUTILITIES_LOG_INHERIT=Y` so no per-tick session logs are
  created), installed and enabled by `switch-version` activation on
  two-node compute hosts (gated on `qm` presence and the node config)
  from the activated version's `share/two-node/` tree — idempotent,
  refreshed on every activation, self-healing re-enable. A healthy
  tick is entirely local: no ssh, one summary line. `install-two-node`
  names the fence in its completion summary, and
  `uninstall-zfsutilities` stops, disables, and removes both units
  symmetrically.
- **Merged Dashboard Tasks list.** The Dashboard's Recent Operations
  and Running Tasks sections are replaced by one **Tasks** list — tasks
  waiting for a lock, tasks running right now, and the ten most recent
  completed operations, in reverse chronological order (rows whose
  start time cannot be determined sort to the top). Each row shows the
  task's start time and state: `Waiting since <time>`, `Running since
  <start>` with progress where one exists (`Step N/M`, scrub
  `% complete (ETA …)`, ZFS-native `% done`, surface-test `%`), or the
  completed operation's highest message level. Start times come from
  the runner sessions, `zpool status` scan lines, and `ps lstart=`;
  the table keeps a constant ten-row window with its own scrollbar
  when the list is longer.
- **Remove Selected action (Dashboard).** Completed rows can be
  removed from the Tasks list; removed rows stay hidden across
  refreshes, and dismissal keys prune themselves once their entries
  fall out of the ten-entry window. Removal only dismisses the row —
  the history entry and its session log are kept, so the Logs tab's
  success-rate metrics are unaffected.
- **Waiting tasks are cancellable.** Cancel Selected Tasks now works
  on waiting rows: a GUI runner's lock wait is interrupted (SIGINT),
  and a waiting scheduled profile is stopped with SIGTERM after a
  click-time re-check of the live PID (an entry that vanished since
  the click warns instead of signalling).

### Changed

- **Performance tab last in the sidebar.** The Performance page moves
  to the bottom of the navigation column, below Disks, Pools, and
  Datasets; its persisted settings are unchanged.
- **Next Run column drops the retention-bucket word.** The
  parenthesized bucket suffix (`(weekly)` and friends) read as a run
  frequency and is removed; the conditional UTC-edge translation hint
  (`23:30 Sat = 03:30 Sun UTC — names dated Sun`) remains for
  snapshot-creating profiles.

### Tests

- `check-vm-disk-paths` covered end to end (healthy local-only tick,
  report-only missing, rescan-suffices, single reconcile ssh with the
  exact remote command, refused-reconcile report-only) and
  `setup-iscsi-targets` detection covered across all three signatures,
  the decline/accept/failure offer paths, and the fresh-install
  no-false-positive proof. Uninstall now asserts the fence units are
  removed with the timer stopped and disabled first, and a lone fence
  timer alone marks systemd integration for removal; the shipped fence
  units carry a structural guard (stable-path `ExecStart` with
  `--recover`, journal-only environment, 5-minute cadence).

### Documentation

- New `check-vm-disk-paths` section in the two-node command reference
  (arguments, called modules, flow, return codes) plus TOC entry;
  `setup-iscsi-targets` documents the detection step and the reconcile
  offer; `switch-version` documents the fence activation wiring;
  `check-prerequisites` documents the two-node detection; the message
  reference gained the fence and detection message rows.

## 0.130.0

*Released 2026-10-24*

### Added

- **Pool-resident iSCSI state map — `export-iscsi-state` (iSCSI
  resilience M1).** A storage-host bare-metal restore regresses
  `saveconfig.json` and the expected-backstores manifest together
  (both live on the OS disk) while the pools re-import current, so
  LUNs created after the backup point were unrecoverable. The new
  storage-host command records the live LUN topology — per-target
  LUN → backstore, per-backstore zvol device, ACL initiators, plus a
  copy of `node.conf` — as deterministic JSON
  (`<pool>/zfsutilities/iscsi-state.json`) on every online pool, so
  any surviving pool can serve recovery. The dataset is created on
  first use, writes are atomic, offline pools are skipped with a
  warning, and a degraded-state fence refuses to shrink the map
  (expected count from the manifest, or the newest map when the
  manifest regressed with the OS disk) unless `--force` is given.
  `--check` reports drift (manual `targetcli` edits) against the
  newest map and never writes.
- **Map-driven post-restore recovery — `reconcile-iscsi-state`
  (iSCSI resilience M2).** Companion storage-host command that
  rebuilds the LUN topology from the pool map after a restore:
  create-only — every map backstore whose zvol still exists gets its
  backstore (`emulate_tpu=1`), its LUN at the recorded number, and
  its explicit-mode ACL bindings; identity is the backstore/zvol name
  at the recorded LUN, so conflicts (different device, different
  target/LUN, slot held by another backstore, missing target) are
  refused per item with evidence and never auto-remapped; zvol-gone
  entries are skipped with the pool map left unchanged so they
  survive for when the zvol returns. Finishers re-flag encrypted
  backstores into `iscsi-encrypted-luns.conf`, regenerate the
  manifest from the ensured set, run `safe-iscsi-save` (map hook
  suppressed), refresh the pool map only after a complete reconcile,
  and rescan the compute host. A VM-config cross-check over ssh
  reports still-missing disk references with their map identity and
  lists candidate unexported zvols (never guessed). Supports
  `--dry-run`, `--yes`, and `--from <map snapshot>`.
- **Fast re-verification for install-start journeys.** `itf journey
  run NAME --rerun` now replays on the previous run's guests for
  install-start journeys too: each recorded guest is rolled back to
  its `os-installed` checkpoint (via `qm rollback`, a guarded verb),
  restarted, and re-discovered instead of a full Debian preseed
  reinstall — the fix-verify loop for j01/j08/j09 staging drops from
  minutes to seconds. A rolled-back guest is a clean Debian with the
  prerequisites genuinely missing, so failure-path coverage is
  unchanged; deeper checkpoints (`pools-created`) are deliberately
  never rerun sources (a pre-installed lab would route the installer
  into its upgrade branch). The rollback restores the checkpoint's
  VM config, so the installer-time CPU freeze is cleared between the
  rollback and the start.
- **Installer failure-path journeys.** `j08-prereq-decline`: a
  first-time user declines prerequisite remediation — the installer
  aborts gracefully with re-run instructions and the guest stays a
  clean Debian (no deployment, no node.conf, no PATH wiring).
  `j09-prereq-apt-failure`: apt breaks behind the user (a dead
  HTTP-proxy drop-in, the misconfigured-site shape) before both
  remediation prompts are accepted — the installer surfaces the apt
  failure cleanly, nothing half-deploys, and removing the drop-in
  surgically restores apt. Both assert the installer's exit code and
  its user-facing message separately.
- **Journey staging helpers.** `itf_journey_stage_prepare_install` is
  the shared prefix of every installer journey (download tooling, the
  user's download, the expected-to-fail prerequisite check) for
  failure-path journeys that drive the installer with their own
  feeds; `itf_journey_run_installer` takes an optional expected exit
  code so a graceful installer abort can be asserted as a pass.

### Changed

- **`safe-iscsi-save` refreshes the pool LUN map.** After every
  successful save it invokes `export-iscsi-state` (best-effort — a
  failure warns and never fails the save), keeping the map as fresh
  as the last LUN change. Callers that own the refresh decision
  (`reconcile-iscsi-state`) suppress the hook with
  `SAFE_ISCSI_SAVE_SKIP_EXPORT_ISCSI_STATE=1` so a partial reconcile
  cannot overwrite the recovery authority.
- **Shared iSCSI discovery in `lib/iscsi-lib.sh`.** The targetcli/zvol
  parsers (`parse_backstores`, `parse_target_luns`, `discover_zvols`)
  moved out of `repair-iscsi-luns` into the shared library (behavior
  unchanged), joined by a new `parse_target_acls` and the pool-map
  locator (`newest_iscsi_state_map`), so repair, export, and
  reconcile read live LIO state identically. Dependency loading is
  now guarded on node-lib's `pool_to_target`, so contexts that have
  already loaded bashinit/node-lib no longer re-run the session-log
  setup (which also clobbered unit-test mocks).

### Fixed

- **`--rerun` source resolution never saw a usable prior run.** The
  just-created run directory matched the source glob and read as
  still active (its own pid alive, no `finished:` yet), so every
  rerun could refuse on its own run; the driver now excludes the new
  run from candidates.
- **Rerun checkpoint detection missed real `qm listsnapshot`
  output.** The `as-cloned` presence check parsed the snapshot name
  from the first field, but real output puts the tree arrow there;
  both checkpoint checks now pin the real shape.
- **Stale snapshots collided with the replay.** Snapshots newer than
  the staging checkpoint survive a rollback on this stack but go
  stale, and the replay re-snapshots the same names; both rerun
  branches now remove them first (recorded as explicit steps).
- **`reconcile-iscsi-state` fails when the config save fails.** A
  `safe-iscsi-save` failure logged FATAL but still exited 0; the run
  now exits 1 so scripted callers cannot mistake an unpersisted
  rebuild for a completed recovery.

### Tests

- itf driver suites pin the rerun contracts end to end: dispatch and
  every refusal shape against planted run directories, the
  rollback-instead-of-clone and rollback-instead-of-install branches
  in-process with stubbed transports, the rollback → freeze-clear →
  start ordering law, and the fresh-run paths still cloning and
  installing. The installer-runner's expected-exit-code contract and
  the shared staging prefix's tolerance of the expected prerequisite
  failure are pinned in-process; the journey list can no longer
  silently drift as journeys are added.

### Documentation

- New "Fast re-verification" section in the developer guide's
  integrated-testing page; the itf usage blocks, journey tables, and
  roadmap phases refreshed (two-node complete, fast re-verification +
  failure paths complete); the testing overview's orchestrator
  paragraph now describes the real coverage; `tests/AGENTS.md` gained
  the integrated-validation guidance section.

