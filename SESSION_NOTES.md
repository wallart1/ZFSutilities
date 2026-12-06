# SESSION_NOTES.md

Session notes, progress notes, and notes to myself. Per the root `AGENTS.md`
Hard Rules, these live here — never in AGENTS.md (which is user-owned). I
maintain this file and remove obsolete entries as work evolves: an entry is
obsolete once its cycle is committed, durable knowledge belongs in `docs/`
or PREEXISTING.md, and only undocumented gotchas and active threads are kept
here. Pruned history remains recoverable from git.

(2026-10-15 prune: everything through Release 0.125.0 is committed and
documented — the itf campaign, releases 0.114.0–0.125.0, and every wrap-up
entry were removed; recoverable via `git log`.)
(2026-10-16 prune: the Performance-page/alignment plan run, the blocksize
ladder, the scroll-stability work, and the zfswipe notification rework are
committed with Release 0.126.0 — their entries were removed; recoverable
via `git log`.)
(2026-10-22 prune: the 0.126.1 revert-and-redo campaign through Release
0.126.3 is committed, pushed, and released — the restore/rework/wrap-up
entries were removed; recoverable via `git log`. Live items condensed into
the threads below.)
(2026-10-22 release prune: the 0.126.3 follow-up campaign — wrap-up
usability fixes, upgrade prereq gate, rsync failure tails, CI red,
PREEXISTING resolution pass — is committed as 1e5d92e, pushed, and
released as 0.127.0; those entries were removed, recoverable via
`git log`.)
(2026-10-23 release prune: the 0.128.0 and 0.129.0 campaigns — the
unarchive-vm live-tree iSCSI rebuild + F-020..F-024 lifecycle fixes,
canmount profiles, probe-target dedupe, FHS conf precedence, both
wrap-up review passes, and the zfstestvm lun-32/33 + cron.log threads —
are committed as 3713eff/a964289, pushed, and released as v0.129.0;
those entries were removed, recoverable via `git log`. Live items
condensed into the threads below.)
(2026-10-24 release prune: the 0.130.0 combined-release campaigns — the
itf fast-re-verification + j08/j09 journeys (pub lane, 94558b8), the
iSCSI-resilience M1/M2 state map + reconcile engine with the
safe-iscsi-save hook and shared iscsi-lib parsers (pub2 lane, 5395aff),
both lane wrap-ups, the lane merge ad27709, and the parallel-repo
infrastructure notes — are committed, pushed, and released as v0.130.0;
those entries were removed, recoverable via `git log`. The lane workflow
and the same-version merge rule live in the shared agent memory and the
owner's guide.)

(2026-10-25 release prune: the 0.132.0 combined release — pub's
strict-mode campaign with the declare -gA law, the offsite hotfixes
(zfshold per-snapshot contract, j07's zfsdelfs/mydir fix), the j10
journey + F-025 baseline capture, the GUI payload e2e matrix, both
7-step wrap-ups, and (via the pub2 lane merge 6a3c26b) 0.131.0's iSCSI
resilience M3+M4 with activation wiring, the pub3 Dashboard/GUI work,
the lane merges, and the pub3-lane infrastructure notes — are
committed, pushed to origin main, tagged v0.132.0, and released; those
entries were removed, recoverable via `git log`.)

(2026-10-26 release prune: the 0.133.0 combined release — pub's
per-enclosure rate governance campaign (P1-P3) with the j12
interrupted-upgrade journey and the wrap-up fixes, and via the lane
merges pub2's iSCSI resilience M5+M6 (repair-vm-disk-refs,
export-iscsi-state --print-map, j13/j14, the F-026 fence gate fix)
with the itf run lock and orphan fence, and pub3's scheduler
%-escape fix, checkagainst ui_state resurrection fix, unsaved-changes
quit guard, cron breadcrumbs, Performance fixes, README screenshots,
and the changelog archive split — are committed (3187f7e, d7a8b38,
0111e0f), pushed to origin main, tagged v0.133.0, and released; those
entries were removed, recoverable via `git log`.)

(2026-10-31 release prune: the 0.134.0–0.136.0 releases — pub's
enclosure P4/P5 GUI, the iSCSI boot-incident hardening (0.135.0), the ITF
recovery campaign G0–G5 with repair plans 022–024, pub2's shadowed-mount
fence/cancel/mount-order work and 0.136.0's restore resume + Logs
Miscellaneous list + sidebar tab-red, pub3's Datasets Show Details work
and 0.136.0's notifications, and both lane-merge turn records — are
committed, pushed to origin main (0111e0f..55d4c3d), and released as
v0.136.0 (0.134.0/0.135.0 shipped untagged inside the same push); those
entries were removed, recoverable via `git log`.)

(2026-11-02 release prune: the 0.137.0 combined release — pub's
storage-IP portal binding and state-map ACL grants dimension (repair
plans 025/026) with the CI TTL-cache follow-ons, pub2's
config-downgrade safety, natural table sizing, oldest-snapshots
section, and j19 journey, pub3's tooltips campaign, offsite-pool
exemption, idempotent unmount, root-cache redirect, and input-prompt
tint, the second wrap-up (name-based fence ownership, offsite identity
exemption, SIGTERM budget), and both lane merges — is committed
(0f02c90..8cf365f), pushed to origin main, tagged v0.137.0, and
released; those entries were removed, recoverable via `git log`. The
Zensical-evaluation thread was retired by the 2026-10-26
no-upstream-watching decision and removed.)

(2026-11-03 campaign prune: the backup property fidelity campaign,
phases P0–P6, is committed — 8cf365f for the base, then 1c06aea,
6507911, 53f50aa, 7f3f81e, e623395, 0389018 — and its design and
behavior live in docs/ (restore.md, offsite-backup.md, daily-backup.md,
gtk-gui.md, global-variables.md, modules.md, python-modules.md,
commands.md, messages, itf-coverage.md). The per-phase entries were
condensed into the campaign summary below; full detail is recoverable
via git log.)
(2026-11-03 release prune: the 0.138.0 combined release — pub's backup
property fidelity campaign P0-P7 with journeys j20/j21 and the F-045/F-046
finds+fixes, the merged-tree wrap-up, pub2's guest-agent probe fix,
batched SSH probes, mount-refusal visibility, Survey preload, and
hold-reapply idempotence, pub3's rolling charts, required matplotlib,
zero-rate refusal, and R-08's encrypted-aware boot verdict (repair plan
027), and both lane merges — is committed (bd4f2b3..5586740), pushed to
origin main, tagged v0.138.0, and released; the cycle entries and both
lanes' history blocks were removed, recoverable via `git log`.)

(2026-11-05 release prune: the 0.139.0 release — the j22 function
survey (journey + survey/ engine + both test suites, proven green in
all three modes: fresh draw, --rerun list replay, release mode against
v0.138.0), the ITF verdict-time guest teardown + `itf guest sweep`,
the j05 same-IP staging collision convergence, the zfsaddisk argument
validation, the j06/j07/j14 four-field record reads, the template
leftover-clean run-tag match, the two post-0.138.0 CI commits
(a8263d2/f1b5495), the wrap-up review pass, and the docs/glossary
updates — is committed in the 0.139.0 release commit on pub main;
push/tag/release follow at the owner's cue. Design and behavior live
in docs/ (integrated-testing.md, journeys/README, commands.md,
coding-policies.md) and GLOSSARY.md. F-047 (cairo missing from the
gui prereq set) remains the open product finding in FINDINGS.md,
awaiting a repair-plan decision. The cycle entries were removed,
recoverable via `git log`.)

(2026-11-10 release prune: the 0.140.0 cycle — the loop-mounted-zvol
unmount rewrite (device-keyed unmount, zlm fences, idempotent no-ops,
holder diagnostics; 2026-11-09 entry), the 0.139.0 lane-merge/j11/
wrap-up-rerun entry (committed at 0871a06), and the wrap-up additions
below — is committed in the 0.140.0 release commit; recoverable via
`git log`. Design and behavior live in docs/ (commands.md, modules.md,
python-modules.md, two-node.md, architecture.md, conventions.md,
coding-policies.md, gtk-gui.md, proxmox-integration.md, messages) and
GLOSSARY.md. The alignment out-data decode thread (pub3's, rode
0.139.0) is condensed to its live remainder below. NOTE: the two
older "lane history block" markers (0.138.0/0.139.0 pub2 merges) still
delimit accumulated cross-lane history whose boundaries are not
cleanly separable from interleaved pub-main entries — a dedicated
  SESSION_NOTES maintenance pass should remove them wholesale; left
  intact here rather than risk cutting pub-main's own history on a
  release commit.)

(2026-11-10 publication pass: 0.139.0 and 0.140.0 are committed,
pushed to origin main, tagged v0.140.0 (tip-tag precedent; 0.139.0
ships untagged inside the push, the standing untagged-intermediate
pattern), and released on GitHub. The dedicated maintenance pass
happened: the j23 journey entry, the 0.140.0 wrap-up entry, and
everything below the live-threads section — both accumulated
lane-history blocks and the 0.138.0-cycle entries — were removed
wholesale, recoverable via `git log`. Same pass: repair plans 026
and 027 pruned (both verified by the user-cued j16/j15 reruns of
2026-11-04); F-048/F-049 pruned from FINDINGS.md; R-08 pruned from
REQUIREMENTS.md; results/ run dirs cleared except F-047's evidence
run (one j11 dir stuck behind NFS silly-rename files held open from
another host — remove when free); the three ITF baseline templates
apt-upgraded in place via maintenance run
run-20261110-201017-template-apt, preserving the deliberately stale
0.118.0 storage product. Unresolved register rewritten in the user's
plan dir.)

(2026-11-12 publication pass: 0.141.0 is committed (the three-lane
release + merges + wrap-up `6a33526`), pushed to origin main, tagged
v0.141.0 (tip-tag precedent), and released on GitHub. Same pass:
F-047 and F-050 pruned from FINDINGS.md (both verified and shipped in
0.141.0 — the table is empty); the results/ run dirs cleared,
including the NFS-stuck j11 dir once it freed; REQUIREMENTS.md and
repair-plans/ carried nothing published to prune; the Unresolved
register rewritten in the user's plan dir; memory purged with backup.
The ITF template apt refresh was skipped at the user's request this
cycle — templates remain as refreshed 2026-11-10.)

(2026-11-17 publication pass: 0.142.0 is committed (pub 654d776 + the
release-gate wrap-up through 6042728, the three-lane merges 5b3c7bc /
a06f1bf, follow-up 14aa645), pushed to origin main (6a33526..6042728),
tagged v0.142.0, and released on GitHub. Same pass: the 0.142.0 thread
entries — pub's mint survey leg and release-gate wrap-up (binding
fences + export-stall recovery), pub2's partition-row pools,
scrub-pause verification, and the three docs rewrites
(integrated-testing, data-structures, architecture C4), pub3's
managed-pool scope, natural dialog sizing, and Detach gate — were
removed, recoverable via `git log`; the Alignment out-data live
remainder closed (proof confirmed 2026-11-12, evidence screenshot
gone). Published-entry pruning of repair-plans / FINDINGS / results /
REQUIREMENTS, the memory purge with backup, the ITF template apt
refresh (zfstestvm1, zfstestvm2), and the Unresolved register rewrite
in the user's plan dir rode the same pass.)

(2026-11-23 publication pass: 0.143.0 is committed (release c80ea85 +
the lane merges 02417e7 / 75ff153 + the j22 follow-up 23770ae), pushed
to origin main (6042728..23770ae), tagged v0.143.0, and released on
GitHub (body = the changelog entry, Released line stripped, Full
Changelog link appended). Same pass: the 0.143.0 thread entries — the
J22 world-enrichment phases 1-3, the cycle wrap-up, and the merged-tree
j22 survey (F-052) — plus both accumulated lane-history blocks (pub2's
0.142.0/0.143.0 entries, pub3's likewise) were removed, recoverable via
`git log`; published-entry pruning of repair-plans / FINDINGS / results
/ REQUIREMENTS, the memory purge, the ITF base-VM apt refresh
(zfstestvm1, zfstestvm2), and the Unresolved register rewrite in the
user's plan dir rode the same pass. Follow-ups, same cycle: the CI
repair commits f3492b5/54cd0c0 (durable laws in agent memory,
deferred-work note) were tagged v0.143.1 at 54cd0c0 and released with
generated notes (no changelog entry — test-only point release); pub2
and pub3 fast-forwarded to 54cd0c0. 0.143.0 was deployed and activated
on both nodes by the owner (current → versions/0.143.0 verified on
stewie and tweety 2026-11-24; owner reports no problems so far).)

(2026-11-25 publication pass: 0.144.0 is committed (pub's release b01909d
+ wrap-up c0b673c, pub2's lane wrap-up a2bb0f7 + release 86131bd, pub3's
full-function/settings work 9b9b3ff + 9f4bb5a + lane wrap-up 036b764 +
release 2ce6383, the PREEXISTING filing d428b91, both lane merges 78dc4e3 /
9f4885f, and the merge follow-up 475ccbb), pushed to origin main
(54cd0c0..475ccbb), tagged v0.144.0, and released on GitHub (body = the
changelog entry, Released line stripped, Full Changelog link appended).
Same pass: the 0.144.0 thread entries — the three-lane merge + wrap-up
continuation, the J22 world-enrichment phases 2-5, and the merged-tree j22
surveys — plus every re-arrived lane-history block (pub2's and pub3's
0.142.0/0.143.0/0.144.0 unions) and the 0.142.0/0.143.0 cycle entries that
rode them back in were removed, recoverable via `git log`;
published-entry pruning of repair-plans (nothing open) / FINDINGS (F-053,
F-054) / results (6 run dirs) / REQUIREMENTS (nothing published), the
memory purge, the ITF base-VM apt refresh (zfstestvm1, zfstestvm2), and
the Unresolved register rewrite in the user's plan dir rode the same
pass.)

(2026-12-06 lane wrap-up prune: the 2026-11-30 lane-history blocks (the
settings-backup copy fix, paced pull steps, temporary mounts — published
with 0.145.2) and the 2026-12-05 modal-dark-sheet and first 0.145.3
wrap-up entries (committed fdba97b) were removed, recoverable via
`git log`. Still-undocumented gotchas moved to "Persistent gotchas"; the
open items are under "Active / parked threads". The interactive Run Now
entry at the end is committed with this notes change and goes at the
next release prune.)

## Persistent gotchas (not documented in docs/)

- Guest-agent probe: invalid ping argv was the root cause (2026-11-02):
  the Blocksize Alignment note's uniform "guest agent unavailable" came
  from the prober sending `qm guest ping <vmid>` — PVE 9's `qm guest`
  map has only cmd/passwd/exec/exec-status, so EVERY ping died at CLI
  usage-parse (usage text contains "guest", which the old substring
  classifier collapsed to one label) regardless of VM state; no exec
  ever ran and PVE's agent machinery was never invoked (zero
  Monitor.pm syslog failures all day confirmed it). Fixed to the
  canonical `qm guest cmd <vmid> ping` (the `qm agent <vmid> ping`
  alias is upstream-deprecated; ITF's vmos-lib uses the alias and HAD
  live-verified "no qm guest ping on PVE 9" — the knowledge never
  reached the product). Complementary hardening from the same day:
  classify_agent_failure now matches PVE's die strings specific-first
  (not-configured / not-running / VM-not-running /
  agent-error-with-description), GuestFsProber._run WARN-logs the raw
  stderr, and validate-guestfs-probe's self-check dispatch pins the
  EXACT ping argv (a substring match is what blessed the invented form
  — mock-fidelity lesson: scripted runners must assert wire shapes, not
  keywords). Fact source: tweety's /etc/pve guest configs are now
  dan-readable via a root-side systemd mirror (/var/local/
  pve-guest-configs, pve-guest-config-mirror.{service,path,timer};
  pmxcfs permissions are FIXED by design — chmod EPERM even as root,
  and www-data group membership would expose pve-www.key/user.cfg/
  pve-ssl.key — documented in the Installation manual; ALL 12 real VMs
  have `agent: 1`, only 999.conf lacks it). Other tweety facts: VMs
  launch as `/usr/bin/kvm` (a `qemu-system` ps grep finds NOTHING —
  grep `kvm -id` instead); failed qga/qmp commands are syslog'd by
  Monitor.pm — "journalctl | grep 'command failed'" is the agent
  observability channel. The recorded-but-unused `VMOption.agent` flag
  (alignment_stats parses the config switch; nothing consumes it) is an
  acknowledged gap, left unwired per plan scope. All 12 tweety VM
  configs read `agent: 1` via the dan-readable mirror.

- Logs tab two-list structure (2026-10-30): the main list keeps
  `_LOG_FILENAME_RE` (core types only, unchanged); everything
  session-shaped with a non-core type routes to the collapsed
  "Miscellaneous Logs" treeview via `_MISC_LOG_FILENAME_RE` (type class
  excludes `_` so the type/name split falls on the first underscore —
  do NOT widen it to `[A-Za-z0-9_-]` or names containing underscores
  split wrong). Both lists share ONE LogIndex pass
  (`_scan_session_dir` returns both row sets and the index
  `remove_missing` runs on the union — splitting the pass into two
  scans would purge the other list's index entries every refresh).
  Shared viewer + Delete button: `_on_selection_changed` takes the
  source view and mutually clears the other list under
  `app._logs_clearing_other_view` (re-entrancy guard); the delete
  button sensitivity and `_on_delete_selected` union both views.
  Persistent-log rows (cron in main; scrub/rsync in misc) come from
  `paths` config keys via `_scan_log_and_rotations` — add new
  persistent logs to `_PERSISTENT_LOG_SPECS`, not ad hoc scans.
  Production facts that motivated this (stewie 2026-10-30): 264 of 294
  session files were `cli`; sessions dir holds nothing older than
  2026-10-21 (retention 30, prune mtime-based — the Oct 21–22 bare-metal
  OS restore is the likely history loss point, not a pruning bug).

- MagicMock dialog suites vs refresh_*_page sections (2026-10-26
  enclosure work): anything refreshed from a refresh_*_page helper must
  tuple-guard its selection reads (see disks_page._repopulate_enclosures)
  — four dialog suites drive refresh_disks_page with MagicMock apps
  whose selections answer non-tuples, and an unguarded unpack takes them
  all down.

- `source_helper` scoping law (vm-205 incident, 2026-10-16): bashinit's
  `source_helper` is a function, so a library sourced through it runs inside
  the helper's frame — every top-level `declare` (incl. `declare -A` maps
  declared by a sourced node.conf) becomes function-local and **vanishes when
  source_helper returns**, while functions and plain assignments survive
  globally. Any library state that must outlive the source needs `declare -g`
  / `-gA` (now done in node-lib, iscsi-lib, zfslockmanager — keep it that
  way for future libs). Symptom signature: a lookup helper works when its
  orchestrator sourced the lib at top level (storage-host runs inherit the
  populated globals; the `declare -f` guards skip source_helper) but returns
  empty-map failures only in ssh-shipped payloads running in fresh shells.

- Strict-mode (`set -euo pipefail`) flip idioms (2026-10-16 wrap-up, 13
  orchestrators migrated): (1) a function whose last statement is
  `[[ cond ]] && assign` returns 1 when the condition is false — close
  with an `if` or an explicit `return 0` or callers under `-e` abort
  (discover_iscsi_state class); (2) inside `while IFS= read -r` loops
  use `[[ -n "$x" ]] || continue`, never `[[ -n "$x" ]] && append` —
  a blank input line would otherwise make the loop itself the failing
  command; (3) associative-array reads on possibly-missing keys need
  `:-` guards even inside `[[ ... ]]` — `-u` fires at expansion time;
  (4) every `$(cmd | grep | head)` whose empty result is legitimate
  (LUN "not mapped", candidate "none found", sidecar "key absent")
  needs a trailing `|| true` — under pipefail the mid-pipeline grep
  fails the substitution and `-e` turns an empty answer into an abort;
  (5) `((++var))` is safe, `((var++))` is not (returns the old value);
  (6) child-engine heredocs are non-interactive — they get the full
  trio too, while sourced libraries must never set shell options.
  Sourced bashinit/node-lib/paths run under `-u` safely (all vars have
  defaults); on_storage/on_compute's `rc=$?` capture only works because
  every caller invokes them in an `if`/`||` context (errexit is
  suppressed inside functions called from conditions).

- Backslash line-joins keep the continuation line's indent, so
  `"arg-part-a" \` + indented `"part-b"` becomes **two arguments**, not
  one concatenated string — for one-argument payloads (ssh command
  strings, sed programs) build them in a variable with `+=`.  Inside
  unquoted heredocs, `\`+newline joins with the indent intact, so
  source-wrapping payload lines only ever changes inter-word spaces.
  When verifying a heredoc edit by extraction, aim at the RIGHT block
  (files can hold several with the same marker) and keep `<<MARKER` in
  the opener, or the "payload" executes as live script (a `cd /root` +
  `set -e` block aborts harmlessly as non-root, but the check is
  vacuous — 0 rendered lines means the check proved nothing).
- The bash test harness (`tests/run-tests`) runs suites **without pipefail**,
  so a failure branch that depends on a pipeline's non-zero exit code cannot
  fire under the harness (e.g. the dry-run estimate-failure branch of
  `zfs-migrate-send`). Tests assert the reachable path instead (the
  "Unable to get stream size estimate" message).
- `tests/test-archive-vm`: `ask_yn` cannot be mocked — sourcing `archive-vm`
  re-runs bashinit via `~/bashinit`, which unconditionally redefines it — so
  dialog answers are fed via stdin in prompt order. With dependent clones
  present, the severance question is the first stdin consumer, before
  the archive-base prompt.
- `docs/docs/commands-and-modules/modules.md`: nested (lettered) sub-lists
  need 4-space indentation; at 3 spaces Python-Markdown flattens the nested
  list, which `test_docs_integrity` rejects.
- `tests/python/test_gui_infrastructure.py` `TestPageAnchorMapping` audits
  `_PAGE_ANCHORS` against the **locally built docs site**
  (`docs/site/…/gtk-gui/index.html`, untracked). Adding a page or changing
  docs anchors requires BOTH updating that test's `expected_pages` set and
  rebuilding the site (`cd docs && mkdocs build`), or the full suite fails.
- bash EXIT traps under `set -e`: any failing statement inside an EXIT-trap
  handler aborts the rest of the handler (run-tests' kill_pytest_tree had to
  `|| true` the kill/wait pair). `append_exit_trap` in `bin/bashinit` is the
  registry to use — never a bare `trap ... EXIT` (it silently clobbers any
  earlier one). Also: bash 5.2 does not fire an EXIT trap armed inside a
  bare `while read` loop that is itself a pipeline segment, and a `&`-
  launched script is SIGINT-immune (POSIX async-subshell SIG_IGN) — use
  SIGTERM to test interruption paths.
- GTK dialog modules: `gi.require_version("Gtk", "3.0")` must run BEFORE
  `from gi.repository import Gtk` — importing Gtk first pins Gdk 4.0 and
  then `gui_helpers`' `gi.require_version("Gdk", "3.0")` raises. Every
  dialog module follows the `import gi` → `require_version` → imports
  order; new ones must too.
- New gi-guarded python suites must be added to `tests/requirements.manifest`
  (`gi tests/python/<suite>.py`) — `test_gui_infrastructure` audits manifest
  ↔ guarded-suite equality and the FULL suite fails otherwise (affected
  suites alone stay green).
- Overriding a **sourced library function** in a test (e.g. `transfer_pacer`)
  and then `unset -f`-ing it DELETES the function — unlike external
  commands there is no PATH fallback. Save and restore with
  `_orig=$(declare -f fn)` … `eval "$_orig"` (0.125.0 cycle: `unset -f
  transfer_pacer` broke the two paced tests that ran after it).
- Pipeline child **startup** order is not guaranteed by bash — the scheduler
  can run any subshell first. Tests that assert stage order must record
  data-dependent markers (a downstream stage writes only after draining the
  upstream's EOF), never echo-at-entry (0.125.0 cycle: the pacer-before-pv
  order test failed ~1 run in 6 under load).
- test-lib.sh redirects `log_msg` into `$_TEST_LOG_FILE`; a `get_log()`
  helper is NOT provided by test-lib — it is defined per-suite
  (test-transfer-lib, test-zfs-migrate-send). In suites without it, assert
  against `cat "${_TEST_LOG_FILE}"`.
- Docs viewer: it picks its site ONCE at window construction — rebuilding
  the repo site does not fix an already-open window; the browser/
  desktop-handler openmd flow still receives paths baked at `mkdocs build`
  time (edit_links.py unchanged — relative baking would break the handler).
  Deployed launches resolve through `current`, so a versions/<v>-baked URL
  re-anchors to `current` and survives version switches.

- `tests/test-module-dependencies` now scans `bin/` and `lib/` too (was
  repo-root-only, i.e. vacuous — the repo root has no loose scripts). New
  scripts must resolve every called function through a direct `source`,
  `source_helper`, a `find_zfsutility_script` reference, or a variable
  assignment feeding `source "$var"`; `declare -f <fn>` guards mark a
  function as an optional caller-provided dependency (the
  zfslockmanager→node-lib pattern). The scanner masks multi-line quoted
  strings and comment tails, so python `-c` payloads and `# ... (send base)`
  comments are not mistaken for bash calls.
- Realized-geometry bounds are PIXEL-domain (2026-11-02, CI red on the
  published v0.137.0 while the dev host stayed green): the natural-table
  slack over the rows is a stable ~50-54 px block; in row units it reads
  ~2.57 rows at the dev host's 21 px fonts and ~2.63 at CI's theme-less
  19 px fonts, and the released rows+2.6 bound sat between them.
  `assert_twenty_rows` short/empty branch now bounds `height <= header +
  rows*row_h + 60`; derive geometry tolerances from the implementation's
  pixel constants, never one host's row height.
- Any edit under `bin/` or `lib/*.sh` puts `tests/run-tests
  test-strict-mode` in the affected set. Its "optional environment knobs
  are never read without a default" test is a TEXT scan (`${VAR:-}` forms
  for names no bash file assigns): a bare read hidden behind a
  short-circuited test passes every behaviour suite and fails only there.
  The documented whole-set ShellCheck command takes minutes on the NFS
  mount — lint the touched files while iterating, the whole set once.
- GTK `show_all()` stops at a `set_no_show_all(True)` container and never
  reaches what it holds, so the builder of such a container shows the
  children itself. A mapped frame proves nothing (an empty frame is
  mapped too): real-window checks assert allocations.
- Driving the desktop in the j28/j29 guests: `xdotool key --window` is
  XSendEvent and GTK ignores it (activate the window, then key); `timeout`
  cannot wrap a shell function (it runs programs); `wmctrl -m` prints
  `Name:`; a cold Cinnamon start on the software-rendered VM takes more
  than 60 s; the client area starts below the title bar (xwininfo
  absolute Y).
- `itf-template-pve` bakes a static `vmbr0` address into
  `/etc/network/interfaces`, so concurrent clones of it share one
  address. The safe scratch-guest shape is a clone with no NIC, driven
  through `qm guest exec`.

## Active / parked threads

(2026-11-17 cycle prune: the 0.142.0 campaigns — concurrency collisions
(five fixes A-E), the campaign wrap-up pass, and the mint ITF template —
are committed as 654d776; their thread entries were removed. Design lives
in docs/ (concurrency-collisions, lock-manager, integrated-testing,
itf-coverage, data-structures) and the gotchas in agent memory
($$-in-subshell, process-substitution array appends, ScrubQueue's locked
constructor load, the mint initrd/provision-boot laws).)

- **Quit path vs Run Now children — open for the lane merge (pub2).**
  pub2's quit path does not stop Run Now children (the quit dialog only
  warns); pub's uncommitted lane does. `gtk-gui.md` describes a killed or
  crashed GUI only, so it stays true under either lane; the merge decides.
- **Site observations on stewie (2026-11-30, read-only; not product
  defects).** `node.conf` still lists `z22tb`, which is not imported (the
  node's other imported pool is `z40tb`); `root-backup-dailybackup2
  rc=255` on 2026-11-26 was three rsync pulls from the unreachable guest
  `rocky` (ssh's exit code).
- **Pyright (not a project gate) reports optional-access findings in
  untouched code.** ruff is the gate; revisit only if Pyright becomes one.

- **Migrate… dataset scope (2026-11-30, published in 0.145.0).** The Migrate
  action grew a Datasets scope that rewrites one dataset with a profile
  applied to the data itself (a new volblocksize/recordsize, recompression)
  — in place, or through a holding pool that lends its space; the
  pre-migrate copy is discarded (default) or kept. Pieces:
  `bin/zfs-migrate-dataset` (a sourceable engine — actions build, swap,
  rebuild, discard, rollback; its state file under
  `<state dir>/migrate-dataset/` is written before any teardown so an
  interrupted swap can be finished; device copies reuse the archive
  engine's copy and hash helpers; filesystem copies read the dataset's
  `.zfs/snapshot/<snap>` directory), `python/dataset_migrate.py`
  (planning), `python/dataset_migrate_dialogs.py` (scope controls, review,
  recovery dialog), the scope radio in `show_migrate_dialog`, the
  Datasets-page **Migrate…** button, and the registrations (strict mode,
  lock coverage, survey universe, requirements manifest, docs). Two
  pre-existing library defects were fixed because the engine depends on
  them: `iscsi_rebuild_torn_down` split its export record on colons
  although a target IQN always contains colons (the LUN came back under a
  scrambled name; every other suite stubs that function), and
  `archive_create_parents` could not hand its result to a caller variable
  named `created_root` (the archive/unarchive parent rollback never
  fired). Test knobs: `ZFSUTILITIES_ZVOL_DEV_PREFIX` (iscsi-lib),
  `ZFSUTILITIES_MIGRATE_STATE_DIR`, `MIGRATE_DATASET_DEV_POLL_INTERVAL` and
  `MIGRATE_DATASET_DEV_POLLS` (engine).
  - Measured on real ZFS (j21 probes p8–p12 on 2.2.2, 2.3.9 and 2.4.4;
    the `migrate-*` payload scenarios through j11 on 2.3.9 and by hand in
    the bare compute and ubuntu guests on 2.4.4 and 2.2.2): `zfs get` takes several
    properties as ONE comma-separated word — space-separated, it reads the
    first and treats the rest as dataset names (the holding-route property
    pin gave up silently until fixed; the bash mock now enforces the real
    grammar); `zfs rename` of a dataset with a dependent clone succeeds and
    the clone's origin follows, while `zfs destroy -r` is refused until the
    clone is gone; a clone must live on the origin snapshot's pool; a raw
    copy's `keylocation` follows the stream form (`-Rw` keeps the source's,
    a plain `-w` lands on `prompt`), so the engine sets it before
    `load-key`; a raw receive keeps volblocksize.
  - Traps worth keeping: `zfs unmount` hides a dataset's files — a payload
    scenario that writes into a mounted filesystem removes them BEFORE it
    unmounts; the ITF driver selects the baseline with the
    `--template storage|compute|ubuntu|mint` FLAG (an exported
    `ITF_JOURNEY_TEMPLATE` is silently ignored — two chain-2 "ubuntu"
    reruns were storage guests); a stale guest apt index fails the lab
    pool stage (`journeys/common.sh` now refreshes it first); the compute
    and ubuntu templates carry no `pv`, so a hand-run of a paced transfer
    there stops at `pv: command not found` (the engine reports it as a
    resumable interruption and keeps the staging copy) — install `pv`
    first; a fresh ubuntu guest holds the dpkg lock for
    unattended-upgrade for a few minutes after boot.

- **ITF: unbind the journeys from the OSs (2026-11-30, user-requested
  deferred work item — plan first, on the user's cue; not started).**
  The user's words: "It's the only way we will get a true test matrix."
  Today a journey and an OS baseline are one thing. Most journeys clone
  the storage template — j02, j03, j10, j12, and j19 directly, j04 and
  j20 through the shared lab builder's default — and j05 hardcodes one
  storage guest and one compute guest. Only j11 and j21 take the baseline
  as a `--template` parameter (j11 since 2026-11-30, through the shared
  resolver `itf_journey_profile_placement` in `journeys/common.sh`), plus
  j22's mint leg. A "profile" also fuses two axes — the OS (Debian,
  Ubuntu, Mint, Proxmox) and the role (storage node, compute node) —
  because each template is one OS × role pair. A second, deeper binding
  (measured 2026-11-30): every payload step reads the installed product's
  `node.conf`, and only the storage template carries an install — the
  compute and ubuntu templates have no `current` link, no `node.conf`,
  and no `pv`. j11 therefore refuses a bare baseline by name (the
  resolver's third field, installed or bare). Direction: every journey
  takes its baseline from the one resolver (profile → template, base
  host, installed or bare); a journey that exercises the product gains an
  install stage for bare baselines (j22's `--bare-baseline` path is the
  precedent); a journey that cannot run on a baseline refuses instead of
  silently cloning the storage template; the run record names the
  baseline; the journey table in `developer-guide/testing.md` becomes
  journey × baseline.

- **Dependency graph for GitHub (2026-11-30, published in 0.145.0).** `requirements-dev.txt`
  is the complete pip manifest; `bin/check-prerequisites
  --list-prerequisites` prints the installer prerequisites;
  `share/dev/dependency-graph-snapshot.py` turns them into a dependency
  snapshot; `.github/workflows/dependency-graph.yml` submits it on every push
  to `main`; `.github/dependabot.yml` schedules version updates (pip and
  actions) and ignores `mkdocs` `>=2`. The snapshot format is proven: it
  was submitted once to a private throwaway repository on 2026-11-30 (HTTP
  201; all 19 OS packages read back under `debian`), so a red submission
  workflow on `main` means the workflow step, not the format. After
  publication the
  graph should list six pip packages, 15 single-node and 4 two-node OS
  packages, and `actions/checkout`. The live graph's copy of
  `requirements-dev.txt` predates 0.127.0 (no `matplotlib`); the manifest edit
  triggers a reread, or the gear menu on Security → Dependabot forces one.
  `developer-guide/index.md` says "GUI (optional)" while the checker fails
  without those packages — filed in PREEXISTING.md (resolved 2026-11-30,
  heading corrected).

- **PREEXISTING resolution pass (2026-11-30, committed in 0.145.0).** Every entry
  is resolved and the file is empty, including the last two of the 0.145.0
  wrap-up: the bash harness now fails a suite whose defined `test_*`
  function never ran, and each pytest-xdist worker makes its own lock
  directory. Gotchas worth keeping:
  - checkagainst print-once markers live under
    `ZFSUTILITIES_RUN_DIR/checkagainst` (`ZFSUTILITIES_CHECKAGAINST_MARKER_DIR`
    in `lib/paths.sh`); the sweeper and the marker-name list are in
    `bin/bashinit` (`checkagainst_sweep_print_once_markers`).
    checkagainst keys a marker on its own `$PPID`; `$$` and `$PPID` do not
    change in a subshell, so the sweeper removes `$PPID` and `$$` to cover
    a child process too. Never put an apostrophe in a comment inside a
    `bash -c '...'` block.
  - Every private Xvfb goes through `tests/python/private_xvfb.py`:
    per-number `flock` plus ownership check against `/tmp/.X<n>-lock`;
    every realized check stops it through
    `alignment_realized_check._release_display()`. The harness draws on
    89..80, the realized checks on 99..90, the starter probe on 69..60.
  - An interrupted `zfs receive -s` leaves an INCOMPLETE dataset under the
    destination's name, carrying a resume token. A mock that returns 8
    without creating it hides real failures: `bin/zfs-migrate-dataset`'s
    `rebuild` once refused that state ("not verified — discard it and
    build again"), and a discard there would have destroyed the only
    complete copy. The suite's mock now leaves the incomplete dataset
    (measured facts in docs/docs/commands-and-modules/commands.md).
  - Never source a test suite's preamble from outside `tests/`. With the
    suite's variables unset, `md_reset` in `tests/test-zfs-migrate-dataset`
    expands its `rm -rf` list to `/tmp` and `/dev` (it did, on 2026-11-30:
    every dan-owned file directly under `/tmp` was deleted). Debug a single
    test with a scratch copy INSIDE `tests/` (delete it after) or with
    `bash -x tests/<suite>` into a log file.

- **Guest-probe future work (validation COMPLETE 2026-10-23):** surface
  sample.pve_failure inside the Alignment view when VM layers are
  missing.

- **0.126.1-revert residue (user decisions pending).** /var/lib/zfsutilities
  holds pool_activity.json + scrub_state.json.20261020T163711.bak from the
  brief repo-GUI run — the scrub queue comes up empty until the .bak is
  restored; two dangling ~/.config symlinks from the migration-sweep
  incident remain. The aborted pool-activity campaign lives only on branch
  `archive/pre-revert-20261020` (07010d6).

- **Zvol-snapshot-mount plan v3 (2026-10-01) — parked, NOT approved.** Plan
  written next to v1/v2 in
  `/NFS1/dan(NFS1)/zfsutilities-plan/Plans in abeyance/Zvol-snapshot-mount/`.
  Base is v2's architecture plus four fixes: (1) the archive-vm guard must
  scan raw discovery output (Pass 1 drops the archived VM's own clones — the
  natural browse-then-archive case); (2) promote-vm-clone marker skip in all
  four awk blocks; (3) migration pre-flight on source AND destination pools
  (receive uses -F); (4) reuse the shipped `parent_type` field + refreshed
  line numbers. Implementation notes: dataset-component-only marker test in
  buildfsarray; wait for the clone's /dev/zvol node before loop_attach.
  Shipped behavior until approved: volume-snapshot mounts rejected with WARN
  + disabled Mount button; no clone-based volume-snapshot mounting (user
  decision).

- **Backup bottom-edge tooltip flicker (2026-11-02, parked on user
  report, unreproduced app-side):** the widget-anchored FLIP_Y placement
  is verified stable (borderline sweep included), so the working theory
  is a client-side compositing artifact. If it recurs: a realized-window
  probe of the running instance with the user's explicit go-ahead, or a
  set-text-once query-tooltip handler as churn mitigation.
- **remove-vm-disk/detach-vm-disk map-keyed refactor — parked (2026-11-04,
  user cue).** Both commands carry their own copy of the LUN + backstore +
  manifest + encrypted-conf teardown and derive the backstore from the
  vm-<id>-disk-<n> name convention instead of the live LUN map and the
  backstore's device. The busy-resolver campaign's resolver is map-keyed
  (VM config target+LUN → LUN map → backstore → device) and shares the
  extracted `iscsi_unplug_export`; folding both commands onto the same
  helpers awaits the user's cue. Behavior of both commands is unchanged
  until then.
- **GUI Wayland-session support — parked (2026-11-14, user cue).** GTK3
  draws under either display protocol and the docs already promise it
  (README: "X11 or Wayland"), but the plumbing around the GUI is
  X11-shaped: run-completion notifications resolve the desktop user from
  the owner of the /tmp/.X11-unix socket when no override or SUDO_USER
  is present (python/notifications.py, python/docs_viewer.py,
  lib/desktop-launcher-lib.sh) — a Wayland-only session has no X
  socket, so that leg returns None and notifications are silently
  skipped; check-prerequisites gates on DISPLAY alone (the WARN text
  itself says "X11 or Wayland") and never checks WAYLAND_DISPLAY, so a
  session without XWayland warns spuriously; and main.py's
  xdotool/xwininfo window-visibility chain (_get_display_env →
  _has_visible_window) has no live caller today — Wayland offers no
  global window query, so revive-vs-remove lands with this item. The
  pkexec relaunch already preserves WAYLAND_DISPLAY, so launching is
  not the gap. Testing direction (user, 2026-11-14, verbatim): "We will
  support Wayland-based testing at some point. And, I do intend to take
  GUI testing further that we have so far." Headless Wayland compositors
  (Weston headless backend, wlroots compositors under
  WLR_BACKENDS=headless, cage) are the Xvfb analogs. The fence that
  carries over is private displays only — never the live session — not
  the X11 protocol.

## 2026-12-05 (pub2) — Interactive Run Now (wrapped up 2026-12-06; prune at the next release prune)

- Question first (same day): a profile can already tell cron from Run Now
  (`ZFSUTILITIES_FROM_CRON=Y` vs `--ignore-schedule`); Run Now was forced
  headless. One rule now: a run is interactive when it has an answer channel
  (the GUI's PTY with the input-hold protocol, or a real terminal on stdin);
  otherwise headless, and headless steps get `/dev/null` as stdin.
- User decisions: a held question unanswered for the bound (600 s,
  `ZFSUTILITIES_INPUT_HOLD_TIMEOUT`) → the run continues unattended like a
  scheduled run (sticky: `<profile>.unattended` marker beside the profile
  lock); the bound covers Run Now only; manual terminal runs are interactive;
  ITF leg included (`j29-gui-run-now-interactive`); lane overlap left to the
  merge ("no need, now, to coordinate lanes").
- New pieces: `python/input_channel.py` (dependency-free marker regex, line
  assembler, PTY open — `profile_runner` cannot import `backup_runner`, which
  loads GTK), `python/profile_run.py` (the runner face for Run Now
  processes), `bashinit` `stdin_is_interactive` (one predicate for every
  "can anyone answer" decision), ACK markers may carry a reason.
- Closed-channel rule (shared helpers, so it also covers tab-run jobs on an
  abnormal GUI death): a failed held read ends the job, FATAL + exit 9.
- Steps 1–3 landed 2026-12-05: runner rule, prompt helpers (bound, unattended
  switch, closed channel), GUI attach. Run Now (`schedule_page._run_profile_now`)
  opens the PTY, sets the hold marker and the package path, registers a
  `profile_run.ProfileRun` in `app._profile_runs`; `_all_runners()` counts
  them, so the Input entry, bare-text routing, and quit guard cover Run Now.
  No PTY → the old unattached launch plus a WARN.
- `ProfileRun` strips a marker line before parsing (as `BackupRunner` does),
  so a held prompt shows trimmed: `Choice [W/S/A/F]:`, trailing space gone.
  Unit tests pin that.
- PREEXISTING.md (pub2) held one entry from the question (restore profile
  could stall at a hidden "Press enter" when the GUI was started from a
  terminal); retired with Step 3 — the file is empty (0 entries).
- Open for the merge (pub lane): pub's quit path stops Run Now tasks; pub2's
  does not (the quit dialog only warns). `gtk-gui.md` Run Now text describes
  a killed/crashed GUI only, so it stays true under either lane.
- Step 4 landed 2026-12-06: payload e2e scenarios `lock-conflict-held-prompt`
  and `lock-conflict-unattended` with pool-free twins (`lock-menu-*`); the
  real-window check `tests/python/run_now_input_realized_check.py` with its
  wrapper and manifest row. Found on the way: payload steps source
  `~/bashinit`, which can name another checkout's helpers, so the pool-free
  step sources this tree's copy by name and PREEXISTING.md holds that entry
  (1). Fixed in-thread: the bash ACK reason word said `unattended` where
  Python and the GUI say `unanswered` (cross-language pin added).
- Step 6 ran before Step 5's full gate, so the one full gate follows the
  last edit; every step of the plan is still done. j29 runs 1 and 2 were
  red (driver row offset; leg 3 left no record), run 3 GREEN on Cinnamon
  with the run's own record; the lab is destroyed at a green verdict.
- Lost-GUI fix (from j29 leg 3): a Run Now step is a session leader, so the
  terminal on its stdin is its controlling terminal. The GUI dying hangs
  the step up (SIGHUP) before any read can fail. The runner now records
  `WARN: The GUI that launched this run is gone` (once) and `FATAL: Step
  ended on hangup; its terminal is gone`, rc 9. It points fds 1 and 2 at
  `/dev/null` when the launcher's pipe breaks (relay failure, step hangup,
  or stderr error at step end), and `log_msg`'s stderr echo is best-effort
  so the session log still gets the line.
- Held-message strip fix (from the run-3 screenshots): the strip's row was
  never drawn. `create_info_panel`'s strip frame is no-show-all (hidden
  while nothing is held), so `window.show_all()` stopped at the frame and
  the scroll inside was never shown; the row existed in the widget tree
  only. Deployed 0.143.0 and 0.145.2 carry the same code. The panel builder
  now shows the strip's scroll and sets `propagate_natural_height` (without
  it the strip is a constant 48 px whatever it holds). The real-window
  check builds the product's own panel and asserts drawn rows, growth to
  the cap, and the Input row inside the panel.
- GTK law learned: an ancestor's `show_all()` never reaches the children of
  a no-show-all container, and a mapped frame proves nothing (an empty
  frame is mapped too). Real-window checks assert allocations.
- The j29 journey carried the payload-e2e stage twice (before and after
  the driver's verdicts, and the first copy could return early); repaired
  to verdicts first, then the payload stage once, failures counted.
- j29 after the strip fix: GREEN on Cinnamon (2026-12-06 10:50 EST); the
  screenshots show the numbered row drawn in the strip, and the lab is
  destroyed at the verdict. `--rerun` needs a kept guest: after a green
  verdict run fresh, or the harness stops with "run fresh (no --rerun)"
  (one such record is in `tests/integrated/results/`).
- Step 5 on 2026-12-06: ruff, the 100-column pass, the documented
  ShellCheck set, the docs build, and the docs integrity suite are green.
- Full gate run 1 was red on one suite only: `test-strict-mode` found two
  bare reads of `ZFSUTILITIES_UNATTENDED_MARKER` in `bashinit` (Step 2
  code; the knob is now read once per function, defaulted). Lesson: any
  edit under `bin/` or `lib/*.sh` puts `test-strict-mode` in the affected
  set; its knob fence is text-level and no behavior test trips it.
- Lane wrap-up 2026-12-06 — review repairs: the bash closed-channel exit
  goes through `bashfatal` (the coding-policies form for a function);
  `BackupRunner` uses `input_channel.open_silent_pty()` instead of its
  own copy; the e2e context manager is `e2e_support.AttachedRun`; the
  quiet-step test drives `cat` (no real sleep); both send/receive gates'
  wiring to `stdin_is_interactive` is pinned. The full gate's result
  belongs to that turn's report, not here.
