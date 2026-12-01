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
