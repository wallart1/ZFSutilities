# This file is maintained by AI coding agents. It contains open pre-existing (out-of-scope) items that it discovers in the course of other development activies.

---

## Min Age is enforced on a Retain Count of 0

The Retention tab's status line warns "Bucket 'd': Min Age 30d has no effect
when Retain Count is 0." (`python/retention_page.py`,
`_update_ret_status`), and `docs/docs/user-guide/gtk-gui.md` says the same
under the editor table's Min Age bullet. The code disagrees: `bin/zfsretain`
Phase 2 hands the bucket's `minage` to `delsnap` whatever the retain count
is, and `bin/zfsdelsnap` keeps any snapshot younger than that minimum. A
zero-retention bucket with a minimum age therefore keeps its young snapshots
until they age out.

Verified 2026-12-05 against the unit harness: a `d` bucket with
`retain=0`, `minage=30` selects its snapshot and passes `30` to `delsnap`.

Decide which side is right: correct the status line and the guide to match
the code (a minimum age delays a zero-retention deletion), or make
`retain=0` bypass the age gate. Not changed here — unrelated to the task
that found it.

---
## The pools-suite full-copy scenarios have not run on real ZFS

`tests/integration/test-zfs-send-receive-pools` carries
`test_full_copy_without_intermediates` and `test_full_copy_with_intermediates`
for the `dointermediates='N'` full-copy fix. They need root and the
`zfstest` pools, so the dev-host run skips them, and no ITF journey runs
that suite. The engine change is pinned by unit tests against the mock
(`tests/test-zfs-send-receive-dryrun`), and both forms are proven on real
pools elsewhere: the payload e2e scenario
`offsite-first-copy-single-snapshot` (the `j11-payload-e2e` journey) and
the j22 `zfssend` / `zfsrestore` recipes (single snapshot; whole history).

Run them once before relying on the single-stream form on a production
pool, under sudo on the dev host:

    sudo tests/integration/test-zfs-send-receive-pools

---
## The refused-resume change has not run on real ZFS

A run now waits for a receive that is still writing the destination when
ZFS refuses to start a resume, sets that dataset aside, and keeps going
(`lib/transfer-lib.sh`, both engines); `zfshold` holds a snapshot only
when the other pool has it (its fourth argument). Unit tests pin all of
it against the mock `zfs` (`tests/test-transfer-lib`,
`tests/test-zfs-send-receive-resume`, `tests/test-zfs-migrate-send`,
`tests/test-zfshold`, `tests/python/test_offsite_runner.py`), but the
proofs that need real ZFS have not run:

- `offsite-resume-refused-while-receive-live`
  (`tests/python/e2e_support.py`): a real receive left running, the run
  waiting it out, the holds that follow the data, and the next run
  resuming from the token.
- The hold scenarios that go through `zfshold` with its fourth argument
  (`holds-roundtrip` and the offsite chain steps).

Both belong to the full scenario set of the `j11-payload-e2e` journey;
that journey has not run since the change. On the dev host the same
scenarios run under sudo:

    sudo tests/python/test_offsite_e2e.py

The unit harness refuses a resume by text, so only a real kernel EBUSY
shows whether the classification and the process-table probe see what
production saw on 2026-12-04.

---
## Copy row includes hidden trailing columns on two tables

Right-click **Copy row** copies every store column from the first rendered
one to the end of the store. Hidden columns that lead are skipped through
the `offset` argument of `append_treeview_copy_items`
(`python/gui_helpers.py`; the Enclosures table passes `offset=1`). Hidden
columns that trail are copied:

- The Dashboard's Tasks table (`python/dashboard_page.py`): the copied row
  ends with the hidden state, task key, log file, and completed key, and
  its Status cell copies the Pango markup rather than the text shown.
- The Disks tab's Disk Inventory (`python/disks_page.py`): the copied row
  ends with the hidden selection-highlight flag (`True`/`False`).

Read from the code 2026-12-05: both stores hold one or more columns more
than their views render, and no argument stops the row before them. The
Datasets tree alone is cut by hand (`n_cols = min(n_cols, 7)` in the same
helper).

Fix: derive the copied range in `append_treeview_copy_items` from the
columns the view renders (the first and last store column any renderer
reads), so no caller passes column bookkeeping; that also retires the
  hand-written 7 and the Enclosures table's `offset=1`. Not changed here:
  the task that found it fixed the Enclosures table only.

---
## `Gtk.Window.get_opacity` / `set_opacity` are deprecated

`python/gui_helpers.py`, where a modal dialog dims its sibling windows
(`_dim_priors[window] = window.get_opacity()` and
`window.set_opacity(MODAL_DIM_OPACITY)`): PyGObject raises
`DeprecationWarning: Gtk.Window.get_opacity is deprecated`, and the same
for `set_opacity`, whenever a modal dialog runs (seen in the
`test_zfsutilities_gui` output). Both calls have been deprecated since
GTK 3.8; `Gtk.Widget.set_opacity` is the supported call.

Fix: dim through the widget-level opacity or through a layer inside the
window (a `Gtk.Overlay` sheet), and drop the window-level pair. The
agent memory index records that the pub2 lane replaced this fade with an
overlay in its 0.145.3 commit (unpublished); should that change merge
first, this entry resolves with it. Not changed here: unrelated to the
task that found it.

---
## The backup destination gate refuses paths under a never-mounted dataset

`validate_dest_mount_chain` (`python/zfs_repository.py`) refuses an rsync
destination whenever a dataset whose mountpoint lies on the destination
path reports `mounted=no`. A dataset with `canmount=off` is never mounted
by design, so every destination beneath it is skipped, and the message
says "mount it before writing", which cannot be done. The files would
have landed on the next mounted dataset up, or in the mounted child
dataset.

Reproduced 2026-12-06 on the unit harness: `tank` mounted, `tank/media`
canmount=off and unmounted, `tank/media/x` mounted. The destination
`/tank/media/x/backup` answers `(False, 'dataset tank/media covers
/tank/media but is not mounted; mount it before writing to
/tank/media/x/backup', None)`. stewie has no `canmount=off` dataset, so
nothing is affected there.

Decide: let the gate skip `canmount=off` datasets — ZFS can never mount
them, so they can never cover anything — and take the next mounted
dataset up as the base, or keep the refusal and reword the message.
Either way `docs/docs/user-guide/profiles.md` ("A dataset on the
destination path that is unmounted … refuses that step") follows. Not
changed here: the mount-order work only adds a Repair Mount Order pointer
for datasets ZFS can mount, and left this refusal as it was.

---
## Thirteen lines over the 100-character limit sit in files this cycle touched

The coding policies limit a line to 100 characters
(`docs/docs/developer-guide/coding-policies.md`). The lines below were
already over the limit at the last release; the 0.145.3 wrap-up found them
while checking the files this cycle changed and left them alone, since
they are not new code. All are string literals that no tool rewraps:
`ruff format` never splits a string, `ruff check` does not select the
line-length rule, and no linter measures the bash test files.

- `bin/zfssendoffsite` (1 line): the `includes=(...)` list of step 4.
- `python/backup_page.py` (3 lines): the `startwith`, `autoresume` and
  `receive_F_option` entries of `_BACKUP_VAR_TOOLTIPS`.
- `python/offsite_page.py` (2 lines): the `startwith` and `receive_F_option`
  entries of `_OFFSITE_VAR_TOOLTIPS`.
- `python/datasets_page.py` (1 line): the lock-conflict WARN in
  `on_datasets_sever_clone`.
- `python/disks_page.py` (1 line): the "SMART overall-health verdict" header
  tip of the Disk Inventory in `create_disks_page`.
- `python/gui_helpers.py` (1 line): the resume-token reason in
  `collect_dataset_busy_reasons`.
- `python/profile_dialogs.py` (1 line): the "nothing to rewrite" log line
  in `_build_rewrite_command`.
- `tests/test-zfs-send-receive-dryrun` (3 lines): the manifest dry-run
  assertion and the two `sed -n` function extracts.

The same class exists code-wide: at the last release, 142 lines in 73 files
under `bin/`, `lib/`, `python/` and `tests/` were over the limit (counted by
characters, 2026-12-06). Fix: wrap each by hand — an implicit string
concatenation in Python, a backslash continuation in bash. The
`bin/zfssendoffsite` line belongs to the site-owned orchestrator, so the
site wraps it.

---
## Two test files fail when they share one pytest process

`tests/python/test_backup_page.py` followed by `tests/python/test_datasets_page.py`
in ONE pytest process fails
`TestCreateDatasetsPage::test_search_controls_carry_tooltips` with
`AttributeError: 'function' object has no attribute 'call_args_list'`: the
Datasets page's search widgets are then built with a `Gtk` that is no
longer the shared mock, so `set_tooltip_text` is a real method. Each file
passes alone, and `tests/run-tests`, which gives each suite its own
process, is unaffected.

Reproduced 2026-12-06 on a clean export of b96d9e2 (0.145.1), so it
predates the 0.145.3 work. Same class as the ordering flakes fixed in
0.135.0: every GUI context in `test_backup_page.py` uses
`mock_gtk(fresh=True)`, and the later file imports its page under the
shared `with mock_gtk():`. The context in `test_backup_page.py` that
leaves the binding behind was not isolated.

Fix: find that context, or import `datasets_page` under
`mock_gtk(fresh=True)` as the 0.135.0 fix does; the proof is the two files
green in one process, in that order.

---
## Two style drifts in the resume-token prompt of zfs-send-receive

In the A/S/Q prompt of the resume-token block of `bin/zfs-send-receive`
(a token that fails validation with an unexpected error), two lines sit at
the wrong indentation — `zfslock_release "$lock_dest"` and `continue 2`
under the "No interactive input" WARN — and the retry line is a bare
`echo "Please enter A, S, or Q."`. Both predate 0.145.3 (present at
b96d9e2). The retry line is a message for the operator, and
`docs/docs/developer-guide/bash-logging-exceptions.md` exempts neither it
nor the script, so it belongs in `log_msg`. Fix: indent the two lines to
their block and route the retry line through `log_msg`.

---

