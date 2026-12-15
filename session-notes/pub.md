# Session notes: pub lane

Session notes, progress notes, and notes to myself for the pub lane. Per
the root `AGENTS.md` Hard Rules, notes never go in AGENTS.md, which is
user-owned. Each lane keeps its working notes in its own file under
`session-notes/`, and only the pub lane writes this file.

The publication pass reads every lane's working file after the lane
merges. The pass moves undocumented gotchas and open threads into
`SESSION_NOTES.md`, then clears the working files. Cleared notes remain
recoverable from git. Durable knowledge belongs in `docs/` or
PREEXISTING.md, not here.

## Working notes

- 2026-12-09: this folder replaced the lane blocks that each lane added
  to `SESSION_NOTES.md`. That file had a textual conflict in all 29 lane
  merges so far. Follow-ups for the owner:
  - Apply the new wording for rule 65 of the root `AGENTS.md`.
  - The publish prompt's notes step now folds `session-notes/*.md` into
    `SESSION_NOTES.md`.
  - The first lane merge after this change can still conflict once in
    `SESSION_NOTES.md`. The other lanes follow the old rule until they
    are fast-forwarded.
- 2026-12-09, full-suite gate for this change: two one-off failures, and
  both suites passed on a standalone rerun.
  - `test-zfshold` lost its mock state directory during a parallel run.
    The cause is not established. The entry is in PREEXISTING.md.
  - The realized check `tests/python/disks_dialogs_realized_check.py`
    failed its dataset-list sizing assertion once, with the message
    "75px of rows in 35px". If this recurs, file it in PREEXISTING.md
    with that message. The check's failure report also hides the real
    assertion: line 357 reads `dataset_rows` from an outcome that a
    failed measurement never fills, so the report shows a `KeyError`.
- 2026-12-09: the `spikes/` folder is gone. It held three charting
  proof scripts that no product code or test ran. The charting decision
  record (`docs/docs/developer-guide/charting.md`) now describes their
  findings as history and names the tests that hold the same checks. The
  scripts' own techniques, such as the headless run command and the
  non-blank-render proofs, were saved to the agent's memory notes.
  - Follow-up for the publication pass: the changelog entry that names
    the blocksize-ladder spike describes a past release and was left as
    written.
- 2026-12-09: `autoproceed` is now an Advanced option on the Backup,
  Offsite and Restore tabs (config generation 35; seeds Y, Y and N, the
  values that were fixed in code). In `zfs-send-receive` it gates only
  the one confirmation after the dataset list; the engine then sets it to
  `Y`. A dry run no longer asks "Should a full copy be done instead?" for
  a snapshot-less source (a real run creates the snapshot first, so it
  never asked). Changelog entry is for the publication pass.
- 2026-12-09: Rewrite Data now hands off to the Migrate copy-and-swap
  where `zfs rewrite` cannot run (new `python/rewrite_handoff.py`).
  - `profile_dialogs` cannot import `rewrite_handoff` (circular through
    `dataset_migrate_dialogs` and `datasets_page`), so the Datasets-page
    handler passes it in as `fallback` with a function-level import.
  - Found and fixed on the way: `show_swap_gate` and
    `show_recovery_dialog` unpacked `create_dialog()` as a pair, but it
    returns the dialog alone. Both raised `ValueError` on a real GTK; the
    tests hid it by mocking a pair. Found with a private Xvfb probe.
  - Not run: a Migrate through the hand-off on production data. The GUI
    is judged on production.
  - Changelog entry is for the publication pass.
- 2026-12-09: session logs piled up on a node that runs only the bash CLI
  tools (tweety held logs back to July: nothing there ever pruned).
  - Pruning ran only from the profile runner and the GUI Logs page, and the
    logrotate drop-in was created only with an active profile.
  - New `python/log_maintenance.py` (prune + converge). `bashinit` runs it
    at most once a day, root only, via a stamp `.log-maintenance` in the log
    dir; skipped under `ZFSUTILITIES_DISABLE_MIGRATION`.
    `ZFSUTILITIES_LOG_MAINTENANCE_ALLOW_NONROOT=1` is the test hook.
  - `converge_scheduler_files` now creates the logrotate drop-in when the
    log directory exists.
  - Checked and left alone: `rsync-pull.log` is reset daily by
    `_rsync_log_setup_script`, so it needs no stanza. stewie's cron and
    scrub logs rotate correctly.
  - Changelog entry is for the publication pass.
- 2026-12-12: a full `tests/run-tests` run takes a machine-wide run lock
  before anything starts (`run_lock_acquire` in the harness; default lock
  file `/tmp/zfsutilities-run-tests.lock`). The dev host had to be
  rebooted after memory and swap ran out. Stacked full runs from several
  lanes each took the whole core and memory budget.
  - Children start with fd 9 closed. Without that, a process a suite
    leaves behind keeps the lock after the harness exits (red-proven).
  - Not fenced: direct `pytest tests/python -n N` full runs and the
    deprecated `tests/run-python-tests` shim.
  - The previous boot's journal records no memory kill for this
    incident. The two recorded kills (Dec 8) were each one `python3`
    process at 14 GB.
  - Follow-up for the owner: `tests/AGENTS.md` is user-owned, so rule 4
    was not edited. Proposed sentence: "Full runs take a machine-wide
    run lock; a second full run from any lane waits with heartbeats
    (`ZFSUTILITIES_RUNLOCK_WAIT=0` refuses)."
  - Changelog entry is for the publication pass.
- 2026-12-12: the Datasets page mounts a volume snapshot through a temporary
  exposure of the volume's snapshot devices, and no longer attaches the live
  disk of a running VM (the Dec-9 incident: a live ext4 refused a plain
  read-only mount, a live btrfs was read inconsistently).
  - New `python/zvol_snapshot_devices.py`: `snapdev=visible` for the mount,
    the volume's own setting recorded first and restored when the last
    attached snapshot detaches; the first tree refresh of a GUI start
    releases what a crashed session left.
  - New `python/mount_diagnostics.py`: read-only mount options per
    filesystem (`ext4` with `noload`, `xfs` and `f2fs` with `norecovery`),
    signatures that are not a filesystem, and the explanations of kernel
    messages for a refused mount and for the errors of an attach.
  - Measured on live hosts (new journey `j31-zvol-snapshot-mount`; three red
    runs, each a real defect a mock had hidden): `journalctl` has no
    `--kernel` option (it is `-k`); a `ro,noload` view shows the last
    checkpointed state, not the last seconds of use; `losetup` on
    util-linux 2.40 and later lists the resolved `/dev/zdN` device for a
    backing file attached through a `/dev/zvol` path.
  - The last one also fixed a defect that predates this change: the tree's
    loop-attach state matched listed names, so on such hosts a mounted
    volume's row read as unattached. Loop devices are matched by device id
    now (`ZfsRepository.loop_attached_backing_ids()`).
  - Not run: the GUI itself on a production node. The journey drives the
    repository and exposure code on real pools; the tree, the buttons and
    the dialog were checked on a private display. The GUI is judged on
    production.
  - Changelog entry is for the publication pass.
- 2026-12-13: 0.146.0 three-lane merge (`pub2` then `pub3` into `pub`).
  - `CONFIG_VERSION` collision: `pub` kept `_migrate_34_to_35` (`autoproceed`),
    `pub3`'s `expect_absent` refresh was renumbered `_migrate_35_to_36`
    (`CONFIG_VERSION = 36`), and `test_config_migrations.py`,
    `data-structures.md`, `testing.md`, and `changelog.md` followed.
  - Both `pub2` and `pub3` still edited `SESSION_NOTES.md` (branched before
    `session-notes/` landed); `SESSION_NOTES.md` stayed pruned and each lane's
    in-cycle notes moved into `session-notes/pub2.md` and `session-notes/pub3.md`.
  - `j22-function-survey` with `ITF_SURVEY_WORLD=busy` and `ITF_SURVEY_SEED=7443`
    passed against the merged tree (`run-20261213-204825-j22-function-survey`);
    its draw replaced `tests/integrated/survey/archives/survey-archive.json`
    (universe digest `f21740e0839d59b1`, adding `cli-zfsauditholds` and
    `gui-b-offsite-Audit Holds`). The pre-existing `IFS=$'\t'` CLI-profile drop
    was visible in `steps.tsv` and stays tracked in `PREEXISTING.md`.
  - Follow-up: `~/bashinit` on the dev host still points at `pub2`; the five
    pool-free `test_backup_payload_e2e` scenarios skipped for that reason while
    the rest of the full suite ran green.
- 2026-12-13/14: the tracked issues of the merged tree were worked down to
  three. Two wait on the owner or the operator (the CI runner image, the
  tweety LVM filter). One was filed for the owner's decision.
  - Every worker payload of the VM-disk and iSCSI scripts ships through the
    new `node_ssh_bash_s` (`lib/node-lib.sh`), the shape of a raw
    `ssh … bash -s` here-document with a run tag. An interrupt of the script
    stops the payload on the node.
  - A run shipped from a subshell (a command substitution, a background
    subshell) has a detached watcher. Reason: on a hangup, bash now and then
    kills the subshell and the script's shell both without running either
    exit trap. Measured on bash 5.2.21 with plain bash, five of twenty runs.
    A killed local ssh client stops the run at once.
  - `uninstall-zfsutilities` and the three bookkeeping legs of
    `upgrade-zfsutilities` still send plain `ssh … bash -s`. None is a
    worker, and each is better finished than stopped half-written. The entry
    in `PREEXISTING.md` asks the owner whether an interrupt should stop them
    too.
  - Not run: an interrupt over a real ssh connection between the two nodes.
    The suites stand in for ssh.
  - The checkagainst print-once markers are keyed on the caller's PID and
    its process start time (`checkagainst_run_key`, `bin/bashinit`). A
    recycled PID cannot inherit the markers of a sweep that was missed.
  - `zfs-migrate-dataset` reports a refused unmount of its temporary mounts
    with a WARN that carries the unmount's own error. The copy's temporary
    directory goes with `rmdir` after the unmount, never while the copy is
    mounted there: `rm -rf` would delete the copy's files through the mount.
  - j22, stage I: the selection list keeps an empty column's place when it
    is read, so every CLI item runs with the response profile its archive
    drew. This closes the `IFS=$'\t'` drop named above. The `zfssend` recipe
    clears an earlier item's `nextsnap_*` file first and passes a busy
    world's holder-named lock refusal only.
  - Smaller items: the realized Migrate-dialog check waits for a laid-out
    frame before it measures and reports its own assertion when a
    measurement fails; the enroll suite's dialog tests stand in for the lock
    manager, so they also pass outside the pytest harness; the cron-log test
    pins the migration switch instead of inheriting it; the page viewports
    and the Retention pool box are checked for a missing child; seven
    over-long lines and ShellCheck's two info notes.
- 2026-12-14: review repairs to the volume-snapshot mount.
  - A volume snapshot row is drawn mounted by its own loop device from the
    first load of the tree. Before, the mount listing decided, and it knows
    nothing of loop devices.
  - Mount and Unmount on a volume row or a volume-snapshot row ask the
    loop-device listing themselves. A row that is out of date, after a
    detach outside the page, never makes the action do nothing.
  - A mount that fails after the snapshot devices were exposed restores the
    volume's `snapdev` setting at once. The wait for the snapshot's device
    is bounded at ten seconds, because the action runs on the GUI's main
    thread.
  - The reconcile at a GUI start runs under each volume's dataset lock
    (`reconcile_volume_snapshots(lock=...)`). A volume whose lock is held
    stays recorded.
  - `get_property_source` keeps an empty value empty. `save_exposures`
    accepts a bare file name.
- 2026-12-14: the deprecated `Gtk.STOCK_*` button constants are gone from the
  GUI. Dialog buttons carry plain labels, as the newer dialogs already did.
  - Visible effect: those buttons show no stock icon and no mnemonic
    underline.
  - The survey probe reads Cancel and Close buttons correctly from now on. A
    stock id never matched its negative-label pattern.
  - Not run: the GUI on a production node. The button labels, the snapshot
    row state and the failed-mount release are judged there.
- 2026-12-14: nine-step wrap-up of the merged tree under 0.146.0, on
  `afb941f` (the change set is everything since the 0.145.3 publication
  tip `5b0cee8`, committed and working tree). The full gate's result and
  the commit are in the turn report.
  - A suite that sources an engine with exit traps must put
    `_EXIT_TRAP_HANDLERS` back in its reset. `test-zfs-migrate-dataset`
    did not: the leak fired only at suite exit, after the mock world was
    gone, and left one retained log per run. The Bash tips in
    `developer-guide/testing.md` say so now.
  - A command's error text goes to a temporary file, never into a command
    substitution, when the command must run in the calling shell (`zfs
    destroy` under a wrapped `zfs`). Without a file the step still runs
    and still reports; the suites cover that case.
  - `test-deploy-version` held a hand copy of the critical-script list,
    and it had drifted from the script. The suite reads the list from the
    script and runs the real function.
  - `conventions.md` said the opposite of the coding policies on `exit`
    and `return`. The section is written by context now and links to the
    policies.
  - Not run: the GUI on a production node; an interrupt over a real ssh
    connection between the two nodes.
- 2026-12-14, later: the owner chose to pin the `test` and `soak` jobs of
  `.github/workflows/tests.yml` to `ubuntu-24.04`, with `lint`.
  - All three `runs-on` pins move together when the dev container moves.
    The rule stands in `developer-guide/testing.md` ("CI and dev
    container") and in a comment above the workflow's `jobs:`.
  - The entry left `PREEXISTING.md`.
  - Not run: the workflow itself. Its first proof is the next CI run
    after a push.
- 2026-12-14, later: the installer flows' raw `ssh … bash -s` entry is
  resolved, in two parts.
  - `upgrade-zfsutilities`: the three remote steps stay as they are, and
    the docs say an interrupt does not stop them and why that is safe.
  - `uninstall-zfsutilities --all-nodes`: the peer's run now starts
    detached (`setsid`, output in a file, exit code in a status file under
    `/var/tmp/zfsu-uninstall-*`) and the script follows the log. Reason,
    measured: an attached run dies of SIGPIPE (rc 141) at its next message
    once the reader goes away, which leaves the peer half uninstalled.
  - Found on the way: the old fallback for a peer with no deployed copy
    could never start. Sent to `bash -s` on stdin, the script stops at its
    first line under `set -u` (`BASH_SOURCE[0]` is unbound). It ships a
    five-file copy now (script, `bashinit`, `rootcheck`, `paths.sh`, the
    launcher library) and runs it from a temp directory on the peer.
  - Tests stand in for the peer by running the remote commands on the test
    host with its `/var/tmp` mapped to a test directory, so the real start,
    look and status commands run. Waits are a FIFO and `tail --pid`, never a
    sleep. The detached run in a test is a child process: it needs the
    mocked `rootcheck` exported and a `systemctl` stub on `PATH`, or the real
    `systemctl` is reached.
  - Not run: the journey stage. `j24` takes `ITF_J24_HIDE_PEER_COPY=1` to
    run the shipped-copy leg on real guests; it waits for the user's cue.
- Changelog entries are for the publication pass.
