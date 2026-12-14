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
