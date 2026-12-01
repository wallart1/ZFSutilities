# This file is maintained by AI coding agents. It contains open pre-existing (out-of-scope) items that it discovers in the course of other development activies.

---

## The dataset-migration resume scenario has not run on real ZFS

`tests/python/e2e_support.py` gained `migrate-volume-holding-resume` in the
0.145.0 wrap-up. It builds the state a `rebuild` leaves when its copy-back is
interrupted (the original removed, phase `source_removed`, a truncated
resumable receive of the staging copy's completion snapshot) and runs the
engine's `rebuild`, expecting the receive to resume and the migration to
finish.

The engine fix it proves (`bin/zfs-migrate-dataset` resumes an incomplete
copy-back from its receive resume token, finishes a complete copy-back's tail
without re-sending, and refuses a discard once the original is gone) is
pinned by unit tests against a mock that now leaves the incomplete dataset
(`tests/test-zfs-migrate-dataset`). The scenario itself has run nowhere: it
needs root and the `zfstest` pools, so the dev-host run skips it.

Run it once before relying on the resume path on a production pool:

    tests/integrated/itf journey run j11-payload-e2e --template storage

or, under sudo on the dev host:

    python3 -m pytest tests/python/test_backup_payload_e2e.py -q -k migrate

---
## Bare `DEBUG:` lines print to the terminal by default

Three scripts log their debug lines through a bare
`log_msg "DEBUG: ..."`: `bin/zfscheckrunningvms` (Proxmox tools not
found), `bin/zfsscruball` (both "issuing zpool scrub command" lines),
and `bin/zfs-send-receive` (Proxmox tools not available). The bash gate
is "unset = print every message", so those lines reach the terminal and
the cron log of every run. A `VERB:` line routed through `log_verb`
stays off the terminal, and the GUI viewers' default threshold is
`INFO`.

`bashinit` has `log_debug` for exactly this case: the sibling of
`log_verb`, kept in the session log and shown only under a `DEBUG` gate.
`tests/test-logging` covers the helper itself.

Fix shape: route the lines through `log_debug` and pin each script's
output with a test.

Found 2026-11-30 while adding `log_debug` for the settings-backup pool
copy fix; outside that fix's scope.

---

## backup-settings logs its VERB lines bare, so they reach the cron log

`bin/backup-settings` emits three `VERB:` messages through a bare
`log_msg`: the optional-file skip, the missing-profiles-directory skip,
and the prune record. The bash gate prints every message when no level is
set, so `VERB: smtp-credentials.json not present — skipped` appears in the
nightly cron log of every host without that file. `log_verb` exists for
exactly this purpose. Fix shape: route the three calls through `log_verb`
and pin the default-off behavior in `tests/test-backup-settings`.

Found 2026-11-30 while moving the offline-pool line to `DEBUG`; not part
of that request.

---
## Seven survey rows pass without checking anything

`tests/integrated/survey/universe.tsv` has seven `deep` rows that name an
invoke but `-` for both `rcs` and `assert`:
`cli-check-prerequisites`, `cli-zfslockctl`, `cli-zfsreapplyholds`,
`cli-zfsscruball`, `cli-zfsshowbigstuff`, `cli-zfsunmount`, and
`cli-iscsi-add-encrypted-luns`. The generic executor
(`itf_survey_run_cli_item`, `tests/integrated/journeys/survey-lib.sh`)
passes such a row on any exit code and any output, so only a timeout or a
crash can fail it. `cli-backup-settings` was the eighth; it became a
bespoke recipe (`survey_recipe_backup_settings`) on 2026-11-30.

What exists: the library's comment warns about the vacuous-pass shape,
and `tests/python/test_survey_sample.py` validates each row's shape —
eleven fields and a legal depth — but not that a non-bespoke row expects
a result.

Fix shape: give each row an expected exit code and an `assert` regex on a
line the command prints on success, or a bespoke recipe where the command
needs setup first. Read one retained `items/<id>.log` under
`tests/integrated/results/` per row to pick that line.

Red-proof: a static check in `tests/python/test_survey_sample.py` that
fails for any non-bespoke row with `-` in both `rcs` and `assert`.

Found 2026-11-30 during the pool-resident temporary-mount work.

---

## Lab: the compute guest refuses ssh for about 45 seconds after `restart-iscsi-services`

In survey run `run-20261130-115530-j22-function-survey`, the four items
that ran on the compute guest right after `cli-restart-iscsi-services`
failed: `cli-unarchive-vm` ("System is going down", then
`cd: /root/ZFSutilities: No such file or directory`), `cli-zfsaddisk`
(connection refused), `cli-remove-vm` and `cli-enroll-efi-keys-vm`
(connection timed out). The guest was up the whole time (booted 16:58,
never rebooted) and answered again about 45 seconds later. The same four
items passed in the two runs of the same day with the same product tree,
so this is a race, not a product regression.

Suspect, not verified: the restart item stops or restarts something on
the compute guest (an sshd or session manager restart that briefly leaves
`/etc/nologin` in place, or a PVE firewall reload).

Fix shape: read `tests/integrated/journeys/survey-lib.sh`'s
`cli-restart-iscsi-services` row and the command it runs; wait in the
survey for the compute guest's ssh to answer again before the next item.

Red-proof: run the two items back to back ten times against a kept lab.

Found 2026-11-30 during the pool-resident temporary-mount work.

---

## `tests/test-zfs-migrate-send`: `_mock_zfs_snapshots` is not declared associative (two clone tests abort on division by 0)

`tests/test-zfs-migrate-send` resets `_mock_zfs_snapshots=()` inside
`reset_state()` without a `declare -gA _mock_zfs_snapshots=()` declaration
anywhere in the suite or `tests/test-lib.sh`. Bash therefore creates an
indexed array. In `test_clone_source_two_step_copy` (Test 11) and
`test_clone_full_step_skipped_when_dest_has_oldest` (Test 14),
`_mock_zfs_snapshots[pool/src/ds]="migrate-0 migrate-1"` evaluates
`pool/src/ds` as an integer arithmetic expression (`0 / 0 / 0`), prints
`pool/src/ds: division by 0 (error token is "src/ds")`, and aborts both
test functions immediately before `zfs_migrate_send` or any assertion
executes. Because neither `test_pass` nor `test_fail` runs, `test_summary`
reports 0 failures and the suite passes silently.

Fix shape: declare `declare -gA _mock_zfs_snapshots=()` at top level in
`tests/test-zfs-migrate-send` (and re-clear with `declare -gA
_mock_zfs_snapshots=()` in `reset_state`), quote the dataset key
(`["pool/src/ds"]`), and verify both tests run their assertions and fail
when broken.

Found 2026-12-01 while auditing the full `--with-soak` test log during the
0.145.0 wrap-up.

---
