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
