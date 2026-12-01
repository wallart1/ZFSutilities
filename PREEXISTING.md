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
