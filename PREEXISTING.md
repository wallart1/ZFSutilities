# This file is maintained by AI coding agents. It contains open pre-existing (out-of-scope) items that it discovers in the course of other development activies.

---

## No real-GTK test pins the log-search resync fix

The log-search resync fix of 2026-11-24 has mock-level tests only. The
fix has three parts: `ZFSUtilitiesWindow._render_info_panel`
(`python/zfsutilities_gui.py`) re-runs `TextViewSearch.refresh()` after
it rebuilds the panel; `TextViewSearch.refresh()`
(`python/gui_helpers.py`) reports zero matches; and `_tail_log_file`
(`python/logs_page.py`) forces a resync after its 2 MB buffer trim.

What exists:

- `tests/python/test_zfsutilities_gui.py` asserts that `refresh()` is
  called after a re-render and is not called for an empty query — against
  a `MagicMock` buffer.
- `tests/python/test_gui_helpers.py` asserts the zero-match counter text
  — against `_FakeTextBuffer`, which records tag operations as
  `(tag, start, end)` tuples and models no text or tag lifecycle.
- `tests/python/test_logs_page.py` asserts that a trim forces a refresh —
  under `mock_gtk`.

Those tests prove the resync call is made. None can show that the
highlights then land on real occurrences, or that the counter and the
current-match tag agree with the text. Stale offsets are the whole defect,
and only a real `Gtk.TextBuffer` has them. The fix was verified once by a
hand-run real-GTK probe under a private Xvfb (2026-11-24); no part of
that probe is in the tree, and no existing realized check touches
`TextViewSearch`, the info panel, or the Logs-tab viewer.

Fix shape: a realized check in the existing pattern — a
`tests/python/<name>_realized_check.py` child, a
`test_<name>_realized.py` wrapper, a `gi` row in
`tests/requirements.manifest`, and a row in testing.md. Inside it, with
real GTK:

1. Build a `Gtk.TextView` with the real `TextViewSearch`, insert lines,
   and search.
2. Rebuild the buffer with changed prefix lengths and run the real
   `_render_info_panel` (the Short Prefix toggle and the level filter).
3. Read the truth from the buffer: walk `has_tag(tag_highlight)` per
   character offset. Every tagged range must read as the query, the
   counter must read `n / n`, and `tag_current` must sit on one tagged
   range.
4. Cover the toggle that leaves no match (`0 matches`, no tagged range)
   and the buffer-trim resync the same way.

Red-proof: remove the `search.refresh()` call from `_render_info_panel`
and the check must fail.

Sequencing: every realized check starts its display through the shared
`_start_xvfb()` in `tests/python/alignment_realized_check.py`, which
carries the adoption race described in the entry "Full-suite load
failure: realized-check children race for a private Xvfb display" below.
A new child adds one more starter to that race, so fix the race first or
in the same change.

Not added in the 0.144.0 wrap-up for that reason; filed afterwards on the
user's instruction.

---

## checkagainst print-once markers sit in world-writable `/tmp` under guessable names

`bin/zfscheckagainst` keys its once-per-run log markers on the caller's
`$PPID`: `/tmp/fssalreadyprinted.<pid>`, `/tmp/caabsentprinted.<pid>`,
`/tmp/canoentryprinted.<pid>`, and `/tmp/caallabsentprinted.<pid>`. The
process runs as root, `/tmp` is writable by every local user, and the name
is guessable, so a local user can plant a file at the name a root run will
pick up:

- a regular file holding a dataset name silences that dataset's WARN/INFO
  line in the root run (`grep -qFx` finds the key);
- a FIFO at the name blocks root's `grep` forever — the prune hangs while
  holding its dataset locks;
- a file that is already there is appended to by root.

Symlink planting is blocked by `fs.protected_symlinks=1`; file and FIFO
planting are not. Found in the 0.144.0 wrap-up review (2026-11-24). The two
newest markers arrived in that cycle; the pattern is older.

Fix shape: the project already has a root-owned scratch area,
`ZFSUTILITIES_RUN_DIR` (`lib/paths.sh`, default `/run/zfsutilities`; every
writer creates it on demand). Move the markers to
`${ZFSUTILITIES_RUN_DIR}/checkagainst/<name>.<pid>` and pin that directory in
the suites. Give the marker list one owner at the same time: the sweep is
spelled out separately in `bin/zfsdelsnap`, `bin/zfsretain`, and
`tests/test-zfscheckagainst`, so each new marker needs three edits.

---

## Full-suite load failure: realized-check children race for a private Xvfb display

`tests/python/test_alignment_realized.py::TestAlignmentScrollRealized::test_realized_check_is_immune_to_ambient_font_scaling`
failed the 2026-11-24 full run-tests gate (xdist gw1): the spawned
`alignment_realized_check.py` child exited 1 with EMPTY stdout and stderr
— no traceback, not even its own `REALIZED-DISPLAY:` line. The suite passed
solo right after, and the check never touches the code changed that day
(the Disks-page section order).

Root cause, reproduced deterministically: `_start_xvfb()` in
`tests/python/alignment_realized_check.py` — the one private-display starter
shared by every realized check (`_ensure_display` is imported by the backup,
rolling, ctrl-click, datasets-banner, and disks-dialogs checks) — picks the
first display number in 99..90 whose socket does not exist, starts Xvfb on
it, and returns as soon as the socket APPEARS. It never checks that the
server behind the socket is the one it started. When two children start in
the same ~100 ms window, both pick :99; one Xvfb binds and the others die
silently ("Server already active", stderr is DEVNULL), after which every
loser adopts the winner's socket. The winner finishes and terminates ITS
Xvfb; each borrower still running loses its display and dies hard — exit 1,
buffered output lost. Probe (removed): five processes calling
`_start_xvfb()` at one instant → three or four adopted a foreign server, in
every round.

The pytest harness's own starter, `conftest._start_private_xvfb` (numbers
89..80), carries the same socket-exists logic but runs once per gate, so it
races only against a concurrent gate from another session or lane.

Fix shape: claim the display before trusting the socket. Hold a
machine-global `flock` (the runlock-lib.sh pattern) across
choose-number → start Xvfb → socket appears, then require the Xvfb still to
be alive (`proc.poll() is None`), or better compare its PID against the PID
in `/tmp/.X<n>-lock`; on a mismatch terminate and try the next number.
Apply the same ownership check to the conftest copy. Until then treat a
single full-run failure of ANY realized check whose child exited 1 with no
output as this offender (rerun solo to confirm).

## Full-suite load failure: snapshot-dialog tooltip test (repeat offender)

`tests/python/test_dataset_actions.py::TestSnapshot::test_snapshot_dialog_entry_carries_tooltip`
fails with `AttributeError` at `mock_dialog.call_args.kwargs` (call_args is
None → `_input_dialog` was never reached inside `on_datasets_snapshot`)
in FULL-suite runs only — twice in a row (2026-11-16 and 2026-11-17 full
runs, both 480 s under parallel load), while passing solo and with its
own suite every time (140 pass in ~5 s). Load/order-sensitive, not
random: something inside `on_datasets_snapshot` bails before the dialog
only when the whole suite runs concurrently (suspects: the `da.zlm`
patch interplay or a strict-caller gate, both touched by 0.141.0).
Fix: reproduce under `-n` parallel load, find the bail path, and fence
the test or the gate; until then treat a single full-run failure of this
one test as the known offender (rerun solo to confirm).

## stewie: desktop menu entry points at a nonexistent launcher

`/usr/share/applications/zfsutilities.desktop` on stewie has
`Exec=/usr/local/bin/zfsutilities-gui`, which does not exist there
(verified 2026-11-17; the dev host's entry points at
`/usr/local/lib/zfsutilities/bin/zfsutilities-gui`, which does exist).
The GUI is still reachable on stewie via the home-directory
`ZFSutilities GUI` link. The repo does not install or manage
`.desktop` files, so this is site state, not a repo bug. Discovered
during the desktop-notification resolution fix (2026-11-17).
Re-verified unchanged 2026-11-24 (0.144.0 wrap-up): the launcher
path is still absent and the entry still names it; fixing it needs
root on stewie (edit the root-owned `.desktop` to
`Exec=/usr/local/lib/zfsutilities/current/bin/zfsutilities-gui`).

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

## shellcheck SC2129: consecutive appends in the survey journey suite

`tests/test-itf-survey-journey` (the survey-items fixture that writes the
`cli-zfsholds` row) appends three rows to `survey-items.tsv` with three
separate `>>` redirects; shellcheck reports SC2129 (style). Fix shape: one
braced group — `{ printf ...; printf ...; printf ...; } >> file`.

Context, not a separate item: the test tree carries info-level SC2016
notes wherever a test hands an expanded path into the library's
single-quoted eval string (`'...'"$run"'...'`). That is the established
idiom of these suites, and it is why a default-settings shellcheck run
over `tests/` reports notes in many files.

Found 2026-11-30 during the settings-backup pool copy fix (the suite
gained a `backup-settings` recipe test in the same file).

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

## ITF pool staging installs `parted` without refreshing apt

`itf_journey_stage_test_pools` (`tests/integrated/journeys/common.sh`)
writes a guest script whose first real step is
`apt-get install -y parted zfsutils-linux`, run against the package lists
baked into the baseline templates. Trixie has superseded `parted 3.6-5`
(and `libparted2t64 3.6-5`), so the fetch returns 404 and every journey
that builds test pools goes red at "test pools created", before any item
runs (j22, `run-20261130-123801-j22-function-survey`, 2026-11-30).

Fix shape: `apt-get update` immediately before the install in the
generated script. The pub3 lane carries this fix in its working tree (per
its notes); this lane leaves the generator untouched so the fix arrives
once, at the lane merge.

Found 2026-11-30 while verifying the new `backup-settings` survey recipe.

---

