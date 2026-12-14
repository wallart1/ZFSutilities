# SESSION_NOTES.md

Session notes, progress notes, and notes to myself. Per the root `AGENTS.md`
Hard Rules, these live here — never in AGENTS.md (which is user-owned). I
maintain this file and remove obsolete entries as work evolves: an entry is
obsolete once its cycle is committed, durable knowledge belongs in `docs/`
or PREEXISTING.md, and only undocumented gotchas and active threads are kept
here. Pruned history remains recoverable from git.

## Publication passes (condensed 2026-12-01; each pass pruned that cycle's entries)

- 2026-10-15 → 0.125.0; 2026-10-16 → 0.126.0; 2026-10-22 → 0.126.3 and
  0.127.0 (1e5d92e); 2026-10-23 → 0.128.0/0.129.0 (3713eff/a964289);
  2026-10-24 → 0.130.0 (two lanes, merge ad27709).
- 2026-10-25 → 0.131.0/0.132.0 (merge 6a3c26b); 2026-10-26 → 0.133.0
  (3187f7e, d7b7a38, 0111e0f); 2026-10-31 → 0.134.0–0.136.0 (0111e0f..
  55d4c3d, repair plans 022–024); 2026-11-02 → 0.137.0 (0f02c90..8cf365f,
  plans 025/026).
- 2026-11-03 → 0.138.0 (bd4f2b3..5586740, plans 027, F-045/F-046);
  2026-11-05 → 0.139.0 (j22 survey); 2026-11-10 → 0.140.0 (tag v0.140.0,
  0.139.0 untagged in the same push; plans 026/027, F-048/F-049, R-08
  pruned; template apt refresh kept the storage template's 0.118.0).
- 2026-11-12 → 0.141.0 (6a33526; F-047/F-050 pruned; template refresh
  skipped by user request); 2026-11-17 → 0.142.0 (6042728; base-VM apt
  refresh ritual began); 2026-11-23 → 0.143.0 (23770ae; F-052) and
  v0.143.1 (54cd0c0, CI repairs, generated notes).
- 2026-11-25 → 0.144.0 (475ccbb; F-053/F-054 pruned).
- 2026-12-01 → **0.145.2** (df53107; 0.145.0 and 0.145.1 rode the same
  push untagged, per the standing untagged-intermediate pattern). Pushed
  `1d2cf89..df53107`, tagged v0.145.2, released with the changelog entry
  as body. Same pass: the three-lane 0.145.0 merge and wrap-up entries, the
  Migrate… dataset-scope thread, the dependency-graph thread, the
  PREEXISTING resolution pass, the pub2 and pub3 lane-history blocks and
  their dated entries, and the 2026-12-01 paced-pull incident entry were
  removed, recoverable via `git log`; the cycle's still-undocumented
  gotchas moved into the gotcha list below. PREEXISTING.md is empty.
  repair-plans/, FINDINGS.md and REQUIREMENTS.md carried nothing published
  to prune; results/ run dirs cleared. Owner items left open after this
  pass: read the next scheduled `root-backup-dailybackup2` on stewie (the
  owner deployed 0.145.2 to both nodes during the pass); fast-forward
  pub2/pub3 to df53107; confirm the GitHub dependency graph lists the 0.145.0
  manifest (six pip packages, 15 single-node and 4 two-node OS packages,
  `actions/checkout`).

(pub2 lane history block — unioned at the 0.145.3 lane merge of pub2 into pub on 2026-12-08; prune it at the next release prune.)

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

## Gotchas from the 0.145.x cycles (kept; not documented in docs/)

- `local x` starts UNSET in bash — it does not copy the global's value; a
  function that must read a caller's global of the same name reads it into
  another local first (the migrate engine's volume rate limit was lost this
  way).
- A journey step that fails inside `$(...)` moves no failure counter and
  prints no console line (`itf_step fail` in a resolver): set a variable,
  read it in the caller.
- Any journey that depends on a background actor must assert that actor's
  own count, never only the outcome (j26 reads its mutator's
  `mutations: N` line and fails below `ITF_J26_MIN_MUTATIONS` or on a
  traceback — a first run passed with a crashed mutator).
- Never retry a `BufferedWriter.write()` that raised `BlockingIOError`:
  retrying the write duplicated bytes, retrying only the flush lost bytes.
  Write real output through the descriptor (`os.write` loop).
- A pull-step failure tail is `tail -n 15` of a `--progress` stream; any
  single-line cause gets buried under fallout lines — echo the transport's
  own lines with their positions.
- Real-rsync tests: the pull shape (`localhost:<src> <local dst>`) is the
  one whose pacer writes a non-blocking pipe; watch bytes under the
  destination DIRECTORY (rsync writes a temp name); freezing the receiver
  halts the chain only in the pull shape.
- Export-scan tests that need the VM check patch `gui_helpers.shutil.which`
  (the cache asks for `qm` first). The mock `log_msg` timestamp format is
  pinned by `test_mock_log_line_starts_with_a_four_digit_year`.
- The compute and ubuntu templates carry no `pv`; the ubuntu template
  carries no rsync (j26 installs it). `zfs unmount` hides a dataset's
  files — a scenario that writes into a mounted filesystem removes them
  BEFORE it unmounts.
- Never put an apostrophe in a comment inside a `bash -c '...'` block.
- An Edit `old_string` typed with too little leading whitespace matches as
  a substring and silently dedents the replaced lines — anchor at a line
  start, review `git diff` + ruff after each batch.
- `getattr(src, "read1", src.read)` evaluates the default eagerly — use
  `hasattr`. `test_gui_infrastructure`'s import guard is full-suite-only:
  no bare in-function GUI import in a test body.
- Running shellcheck over the whole documented file list takes many
  minutes — lint only the files touched.

- A comment inside a single-quoted script chunk ends the quote at its
  first apostrophe (ShellCheck SC1011); the suite stayed green only
  because `_source_survey` evaluates `"$*"` (2026-12-06 wrap-up).


## Active / parked threads

- **0.145.3 wrap-up (2026-12-06, in the tree).** Step 1 resolved every
  entry PREEXISTING.md carried; two proofs were still owed afterwards.
  - F-056 (found in the release review, fixed): every forwarded two-node
    lock was released the moment it was taken, from v0.87.0 to 0.145.2 —
    `_zfslock_remote_spawn` ran `hold` under `ssh -n`, whose null stdin
    ends the agent's wait at once (measured on the lab base host: 0.49 s).
    The hold now runs on a session that reads a pipe nobody writes to; a
    feeder (`tail --pid=$$ -f /dev/null`) owns the write end and exits
    when the holder dies. `ssh -n` remains for one-shot commands.
    `bin/zfslockmanager-remote hold` writes one keepalive byte per
    `ZFSLOCK_REMOTE_HOLD_KEEPALIVE` (30 s) so a session whose client
    vanished without closing ends by itself; PIPE is trapped.
  - Traps met (bash 5.2): `"$var">&-` does not close a variable fd — it
    closes stdout; use `{var}>&-`. A backgrounded function's `$!` is a
    wrapper subshell, so the spawn `exec`s ssh (exec mode) to make the
    recorded PID the one a release signals. `kill -0` sees zombies;
    liveness reads `/proc/<pid>/stat`. `pkill -f`/`pgrep -f` inside a
    guest command matches the ssh shell running it — bracket one
    character of the pattern. An `ssh` command line carries a `%q`-quoted
    remote command with backslashes between the words: match it with a
    space-free pattern (`hold.zfstest1/dataset`).
  - A stand-in for the ssh client (`tests/test-zfslockmanager-remote`,
    `_setup_ssh_stand_in`) models the two behaviours a hold depends on
    and must run the remote command under `env -i`: in the caller's
    environment the stand-in's own agent forwards again, without end.
  - `bin/bashinit` keeps a `PATHS_LIB` the caller assigned or the
    environment supplied, and re-resolves its own when a newer `bashinit`
    is sourced after an older `~/bashinit` (the lab's `zfscheckagainst`
    `: line N:` errors). `zfscheckagainst` falls back to a per-user
    marker directory when the state directory cannot be written.
  - Tests: the lock suites leak no holders; `tests/run-tests` reads
    `# test-budget: <n>s` from a suite's header (soft budget, 5 s
    otherwise); the e2e support binds real GLib per run
    (`e2e_support.real_glib_bound`) and `msg_level=` opens the VERB gate
    for one step; the runner module is never evicted from `sys.modules`.
  - F-057 (found by j30's first run, 2026-12-06, fixed): the bash lock
    manager read the node.conf pool map one line at a time and understood
    only a legacy `POOL_TARGET[pool]=target` line; the installer writes a
    `declare -A POOL_TARGET=( ... )` block, so the map was empty and no
    lock ever left the compute node. Bash now reads the declared map in a
    child shell (as `python/node_config.py` and `enroll-iscsi-pool` do).
    Two-node locking therefore works for the first time in 0.145.3: a job
    on one node now really blocks on the other node's lock.
  - Verified between two real guests by `j30-two-node-forwarded-lock`
    (run 093229 of 2026-12-06): taken, held, refused, released, and freed
    by a killed holder. Its negative control is the journey's own
    discriminator: the released transport's `ssh -n` shape loses the lock
    at once. Journey numbers j28 and j29 belong to other lanes.
  - Proofs done in the lab on 2026-12-06: the payload matrix (j11), the
    forwarded lock between two guests (j30), and the whole gate as root
    with the test pools (`j27-test-gate-in-guest`, gate leg, run 110706).
    `PREEXISTING.md` keeps one entry, a stewie permissions item only root
    on that node can change.
  - F-058 (found by the root gate, run 094558 of 2026-12-06, fixed): the
    property-manifest store is mounted by the first job that needs it and
    used by every job that finds it mounted, but the mounting job
    unmounted it at its end and at exit with no lock — a second job lost
    the mount between its check and its write (`No such file or
    directory`). Every use and every unmount of the store now happens
    under the store's write lock; the EXIT trap asks for that lock once
    and never waits; replay reads under it; a second store puts the first
    away before it is locked. A mount costs about 20 ms and an unmount
    60–230 ms, so one mount per job stays.
  - Test trap: an xdist worker's command line is rewritten to
    `[pytest-xdist running] <node id>` on pytest 7.4 (the development
    host) and left as `python -c ...` on pytest 8.3 (the lab guest). A
    fabricated lock's `script` must come from `zlm._script_name()`, never
    from the test file's name: the stale check deletes what it cannot see
    in the command line. Reproduce with
    `python3 -c "import pytest, sys; sys.exit(pytest.main([...]))"`.
  - A `declare -f <name>` probe in a library marks that function optional
    for `test-module-dependencies`; call a caller-provided function only
    behind its probe.
  - Test trap: `bashinit` derives every `ZFSUTILITIES_*` path from the
    paths library on each call, so a test that unsets one (the
    checkagainst marker directory) only sends the run to the default —
    unwritable as a user (the test passed by accident), writable as root
    (the guest failed, in the host's real `/run/zfsutilities`). To
    reproduce "the library defines no such path", point `PATHS_LIB` at
    an empty file for the pass. Judge a path test as root before trusting
    it.

- **Archive/unarchive rate prompt (in the tree 2026-12-05, uncommitted, not
  deployed).** The prompt gave Enter two meanings ("empty = unlimited"
  beside a `[50M]` default), and a saved rate could not be left behind at
  the prompt. `archive_ask_rate` in `lib/archive-engine.sh` now owns the
  prompt for both scripts: Enter accepts the saved default (the saved rate,
  or unlimited when none is saved), `none` or `unlimited` runs unlimited,
  and every answer becomes the saved default — unlimited removes the key.
  `unarchive-vm` thereby gains the case-insensitive compare `archive-vm`
  already had. The prompt text is asserted at unit level (a `read -p`
  prompt prints only on a terminal); for a look at the real message, run
  the helper under `tests/pty_run.py --shape terminal`.
  - Not run: the ITF legs — j07 feeds an empty rate with no saved default,
    a path this change leaves unchanged — on the user's cue.

- **Lock caller on the Dashboard (in the tree 2026-12-05, uncommitted, not
  deployed).** A lock can record `caller`, the job it was taken for, beside
  `script`; the Dashboard's Active Locks column **Held by** shows the caller
  and falls back to the script. Launchers supply it through
  `ZFSLOCK_CALLER` (profile runner: the profile name; GUI job runner: the
  job's Running Tasks name). The same caller appears in `zfslockctl
  list`/`status`, the conflict prompt, the headless conflict lines,
  `zfslock_conflict_holder`, and the Python refusal details; the two-node
  wire carries it as the fourth `hold` argument (an older agent ignores it).
  - `script` cannot be replaced: stale detection matches it against the
    holder's command line. Both clients normalize the caller the same way
    (one line, no backslash or double quote, an 80-byte UTF-8-safe cap).
  - Owner decision open: the column defaults to 170 px (a 23-character
    profile name measures 155 px on the development host), which moves the
    time part of **Acquired** out of view at the default window width.
    Widen the window, resize the column (remembered per title), or ask for
    a smaller default.
  - Not run: the ITF legs (j11 with the new pool-free scenario
    `runner-lock-caller`; j27 as root) — on the user's cue.

- **GUI cancel and quit now stop the whole step (fixed in the tree
  2026-12-05, uncommitted; diagnosed from the 2026-12-04 stewie offsite
  logs).** Root cause: `BackupRunner.cancel()` signalled the `bash -c` step
  shell only, so `zfs send | pace_stream | zfs receive` outlived the cancel
  with no zlm lock (the lock dies with the shell); the GUI quit path only
  quit. The fix: steps spawn with `start_new_session=True`; the new
  `python/process_control.py` holds the group operations and the two bounds
  (SIGKILL after 10 s, run ends after 15 s, survivors named with state and
  kernel wait); `cancel()` signals the group and the runner's regular check
  watches it (a `start()` during a stop is queued); a confirmed quit cancels
  every abortable task through `_cancel_task`, waits bounded, and kills
  leftovers; `profile_runner` reads each step with timed reads for the same
  bound; a slow hold in `bin/zfshold` is resolved like a lock conflict
  (below); the scrub event log keeps DEBUG/VERB out. Red-proof: the deployed 0.145.2 runner leaves 3 of 4 pipeline
  processes alive after a cancel; the tree leaves none.
  - Tests: new real-process cancel tests in `test_backup_runner`,
    `test_profile_runner`, `test_zfsutilities_gui`, `test_process_control`;
    scenario engine `runner` (`e2e.RunnerExecutor`, the GUI's own runner)
    with `runner-cancel-stops-pipeline` (pool-free) and
    `offsite-gui-cancel-stops-transfer` (paced resume cancelled, then
    resumed).
  - ITF lab leg DONE (j11, runs 164708 / 170637 / 172427 / 173350 of
    2026-12-05; lab destroyed after post-mortem): both cancel scenarios pass
    in the guest — a blocked pipeline, and a paced first offsite transfer
    cancelled from the real GUI runner (no survivors, token kept, rerun
    resumed). The journey then stayed red on four unrelated scenarios
    (`backup-prune`, `restore-manifest-replay`,
    `restore-receive-encrypted`, `holds-roundtrip`); they are fixed in the
    tree (2026-12-06, the 0.145.3 wrap-up) and j11 is green.
  - F-055 FIXED the same day on the user's instruction (plan
    `repair-plans/055-resumed-receive-not-resumable.md`): the resume branch
    of `zfs-send-receive` now runs `zfs receive -u -s` unconditionally, so a
    RESUMED transfer that is interrupted keeps its token (before, ZFS
    discarded the partial dataset about two seconds later). Lab-verified:
    `offsite-gui-cancel-stops-resumed-transfer` passes (j11 run 182531).
  - `zfshold`'s stall watchdog is REPLACED (user corrections 2026-12-05):
    the first WARN said "pool busy, lock held", which was wrong — holds are
    per snapshot, and no lock conflict can exist after the subtree write lock
    is acquired. The user then rejected a WARN-only design outright: a
    message with no cause and no action is not acceptable. A hold that has
    not completed after `ZFSHOLD_RESOLVE_AFTER_SECONDS` (60) is now resolved
    by the lock manager's own procedure (`zfslock_wait_or_resolve`):
      - cause gathered first — a running `zfs send`/`receive` on that pool
        with PID and command, the `zpool status` scan line, or else the hold
        process's state and kernel wait;
      - interactive: a `STALL:` block with the findings and `W`/`S`/`A`
        (no retry-now or force: neither applies to a hold);
      - non-interactive: wait up to `ZFSLOCK_HEADLESS_WAIT_SECONDS` (INFO
        findings at the start, WARN findings at the end), then FATAL abort;
      - the patience timer is a builtin `read` on a pipe, so killing it
        leaves no `sleep` behind.
    Laws: a WARN states what was observed, never a guessed cause; never the
    word "lock" where no lock is in question; every stall message carries a
    cause and an action.
  - Lab traps: the run lock is shared with the pub2 lane (wait bounded, one
    check a minute); `pkill -f <pattern>` inside a guest command kills the
    ssh shell running it — signal a `setsid` group instead; the full-copy
    path prints `INFO: Doing a full copy`, only the resume path prints a
    `zfs receive` line.
  - Traps met: `wait -n` on a pid already reaped waits for the other pid
    (the hold watchdog sat 60 s) — wait on the hold itself and let a
    watchdog subshell speak; a `trap` inside a pipeline element is not a
    reliable way to make members ignore SIGTERM; `test_support._MockPopen`
    and `_mock_popen_process` now use a real pipe (timed reads need a
    descriptor); `log_msg` takes kwargs, so `side_effect=list.append`
    fails in mocks.
  - Still open from the incident: the user saw the Logs page empty after
    the 11:04 GUI restart — all files present, no traceback in
    `.xsession-errors`, no code path yields an empty list; needs a
    recurrence. "Interrupted" status for trailer-less logs not built.

- **Quit path vs Run Now children — decided at the lane merge
  (2026-12-08).** pub2's quit path did not stop Run Now children; pub's
  does, and pub's path is the merged one. A Run Now child is a
  `profile_runner.py` process the GUI started, so the Dashboard lists it
  with its PID and the quit path sends it SIGTERM through the Dashboard's
  cancel path; the merged runner turns that into a stop of the step's
  whole process group. `profile_runner`'s step reader is pub's
  cancel-aware one, with pub2's launcher relay and question-marker
  handling inside it.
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
(pub2 lane history block — unioned at the 0.145.3 lane merge of pub2 into pub on 2026-12-08; prune it at the next release prune.)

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

- **Node follow-up script for 0.145.3 (2026-12-08, committed in 82873d3).**
  `share/maintenance/node-fixups-0.145.3` with `tests/test-node-fixups-0.145.3`
  performs the three post-deploy node tasks (`locks`, `mirror`, `log-acl`);
  the installation guide documents it ("Node follow-up tasks after activating
  0.145.3"). The script's service-line template is pinned to the guide's
  `ExecStart` line by a test, so the two cannot drift apart: change both
  together. `share/maintenance` is in the documented ShellCheck command and
  the CI lint job. The two node entries in PREEXISTING.md stay until the
  nodes have been checked after the deploy. The script has not been run on
  either node.
  - Before that commit: the new line of the CI lint step sat at the wrong
    indentation inside its `run: |` block, so the workflow file did not
    parse. Parse `.github/workflows/*.yml` with PyYAML after editing one.

- **0.145.3 lane merge (2026-12-08; pub2 then pub3 into pub).**
  - `profile_runner`'s step reader is pub's cancel-aware one; pub2's
    launcher relay and question-marker handling run inside it, and pub2's
    hangup checks follow the exit code it returns.
  - `zfshold`: pub3's counterpart check decides whether a snapshot is held;
    pub's `_zfshold_one` then applies it under the slow-hold resolution.
  - `e2e_support.py`: both lanes added `msg_level` and inserted scenarios
    at one anchor, and git interleaved the two insertions line by line.
    Take each lane's scenarios whole from its own commit, then prove the
    result by comparing each scenario's text with its commit.
  - A lane that branched before the CI lint job existed cannot update it.
    At a lane merge, compare the documented ShellCheck command with the
    lint job's command word for word (pub2 had added
    `tests/integrated/survey/*.sh` to the documentation only).
  - The test catalog (`developer-guide/testing.md`): when both lanes
    extended one row, pub's row takes pub's position and the other lane's
    clause goes where that lane put it. A row one lane added is kept.
  - GLOSSARY.md had six entries out of the file's sort order in pub alone
    (both lanes were in order); they were moved, wording unchanged. Check
    adjacent pairs at every wrap-up, not only after a merge.
  - A parenthesized `global` statement is not Python: a long one is two
    statements.
  - j22 with the busy world was green on the merged tree; its archive is
    the tracked reference now. A random draw does not reach every changed
    command: name the ones it missed in the report.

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

(pub3 lane history block — unioned at the 0.145.3 lane merge of pub3 into pub on 2026-12-08; prune it at the next release prune.)

## 2026-11-30 (pub2) — Backup rate limit governs pull steps: the pacer inside rsync's transport (uncommitted)

- User question: does the Backup page's rate limit apply to pull steps? It
  did not, on either run path — `build_rsync_command` took no rate, and
  the enclosure caps never reached pulls. Proven on stewie (read-only):
  the 12:00 `root-backup-dailybackup2` session logged pull commands with
  no limit beside a send/receive carrying `transfer_rate_limit="150M"`.
- First cut used rsync's `--bwlimit`. User requirement (same day):
  `--bwlimit` is an average, not a hard cap — "It needs to be a hard cap",
  the pacer's. Measured at the stream (tap, 4 MiB/s cap, 32 MiB):
  `--bwlimit` put 480 KiB on the wire in under 2 ms; neither limiter
  caught up after a 3 s sender stall (bwlimit: 4.25 MiB in the first
  resumed second), so the difference is burst size, not catch-up.
- Three facts the design rests on (all measured before planning):
  - The pacer was NOT a transparent relay: `src.read(chunk)` blocks for a
    full chunk (64 KiB–16 MiB), so a 5-byte message arrived only at EOF —
    harmless for a continuous `zfs send`, fatal for rsync's protocol.
  - A remote-shell script that WAITS on the stdin-side limiter deadlocks
    at teardown: rsync waits for its rsh child, the limiter waits for
    rsync. The transport must be the process rsync sees.
  - A pull needs nothing on the remote host: the data arrives on this
    host's `ssh` stdout.
- `lib/pace_stream.py` is a transparent relay now: `read1` (fallback
  `read`), at most 64 KiB per read, each read charged its own bytes, and
  a sleep only when the lead is ≥ 5 ms. `chunk_size_for` is unchanged
  (burst bound and forfeit window). Read-request size is what cost
  throughput: 16 MiB requests allocate a fresh 16 MiB buffer per ~64 KiB
  pipe read. Spot-check on the final code, 1 GiB stream: 100M → both
  loops 99.7 MiB/s; 1G → 548 (old) vs 669 MiB/s (new); unpaced ceiling
  617 vs 853 MiB/s (a busier machine than the investigation's 575 → 1460);
  less CPU in every case.
- New `lib/rsync-paced-rsh`: rsync's remote shell. Two pacers as side
  processes (process substitution), then `exec` replaces the helper with
  the transport (`ssh`, or a shell in `--local` mode). `--local` must run
  the server command through `bash -c "exec $*"`: rsync protects remote
  arguments with backslashes (`dan\(NFS1\)`) that a remote login shell
  strips and a bare exec does not. No `bashinit` (a directly executed
  script would open a session log per step). Deployed by the `lib/` copy.
- `build_rsync_command`: `--rsh='<helper> [--local] <rate>'` for pull,
  push, local, and log-wrapped shapes; a local copy is presented
  remote-style (`localhost:` destination + `--whole-file`). Remote→remote
  (rsync runs on the source host; this host streams nothing) keeps
  `--bwlimit` through `rsync_bwlimit`, with an INFO line; its 1K floor and
  2T ceiling lines apply only there. `resolve_rsync_rate` skips a limited
  step with a WARN when the helper is missing — never silently unlimited.
- User decisions kept: a rate below 1 KiB/s is never a reason to skip
  (the pacer honors it exactly); an invalid-grammar rate (including `0`)
  skips that pull with a WARN and a profile run reports rc=11.
- Validated read-only against stewie during the investigation (real sshd,
  rsync 3.5.0): 607 KB at 300K in 2.04 s; ssh failure still 255. Both
  cancel paths unwind (scheduled runner: group SIGTERM; GUI runner:
  terminate rsync only) — rc 20, no survivors, no partial file.
- Tests: `test_pace_stream` relay contract (incl. five bytes on an open
  pipe), `test_command_builders`, `test_profile_runner`, new bash suite
  `tests/test-rsync-paced-rsh` (red-proven: with the committed pacer
  swapped in, the tiny-copy check stalls to its timeout), and
  `test_rsync_paced_rsh_real.py` (replaces the morning's bwlimit suite).
  Neither needs a manifest capability; both skip without rsync.
- Gotchas this session: (1) an Edit `old_string` typed with too little
  leading whitespace still matches as a substring and silently dedents
  the replaced lines — anchor at a line start, review `git diff` + ruff
  after each batch; (2) `getattr(src, "read1", src.read)` evaluates the
  default eagerly — use `hasattr`; (3) `test_gui_infrastructure`'s import
  guard is full-suite-only — no bare in-function GUI import in a test
  body, hand the module back from a helper under `mock_gtk`; (4) running
  shellcheck over the whole documented file list takes many minutes —
  lint only the files touched.
- Not touched: `bin/zfsdailybackup` / `bin/rsync-dailybackup` (site-owned
  CLI template pulls). Pyright (not a project gate) still reports nine
  optional-access findings in untouched code.
- After deploy, stewie's pull commands should carry
  `--rsh='…/lib/rsync-paced-rsh' 100M` for the `100M` profile (the
  activity limit wins there — the threeamigos cap is 175M) and `… 150M`
  for the `150M` one; the four `stewie:` rows take the `--local` transport.

(pub3 lane history block, unioned at the 0.145.0 pub3-lane merge (1557651) — pruned at the next release prune. PREEXISTING retirements at this merge, each verified in the merged tree first: realized-check Xvfb race (tests/python/private_xvfb.py in pub b7065f0), snapshot-dialog tooltip flake (per-worker xdist lock dirs in pub b7065f0), and stewie desktop menu entry (already retired in pub b7065f0). Reconciliation: bin/backup-settings keeps pub2's content-copy install_settings_file / copy_settings_tree + log_debug offline-pool skip together with pub3's state_dataset_mount / state_dataset_finish temporary-mount and lock open/close; survey-lib.sh keeps pub3's 3-leg survey_recipe_backup_settings.)

## 2026-11-30 (pub3) — Pool-resident writes: temporary mounts + the nightly backup failure

User cue: "Does ZFSutilities now require all pools to be mounted?" — the
settings backup had failed on stewie every night since the 11-26 deploy.
User decisions: temporary mounts, and only for datasets unmounted at
runtime; the restore side (`--list`/`--restore`) included; a dan-side copy
reproduction inside /temp/extrabackups authorized.

- Root cause of the nightly failure (reproduced as dan on stewie):
  /var/lib/zfsutilities/config.json carries a POSIX ACL (`user:dan:r--`,
  set outside the product — the product has no ACL code). cp's mode
  preservation (-p, -a) carries the ACL along, and the pool datasets are
  `acltype=off`: "preserving permissions … Operation not supported", on
  that one file, in every preserve variant.
- Copy fix: the tree copy is a tar pipe (tar stores an ACL only with
  --acls); single-file copies are `cp --preserve=ownership,timestamps` +
  `chmod --reference`. A pool copy carries content, mode, owner, and
  timestamps — never an ACL; a restore does not recreate one (documented).
- Second defect (the user's real question): state_dataset_mountpoint
  tested only `-d` on the mountpoint path — an unmounted dataset with a
  leftover directory would take the write and be reported as written.
- lib/iscsi-lib.sh: state_dataset_mount <pool> [nocreate] /
  state_dataset_finish replace it. Sequence: non-blocking `w` lock on the
  dataset (WARN names the holder through the new
  zfslock_conflict_holder), create on first use (never for readers),
  temporary mount when unmounted at runtime (INFO line, EXIT-trap
  backstop via append_exit_trap), findmnt path verification (leftover
  directory / shadowed mount refused), unmount guard (zfs unmount
  cascades — a mount beneath keeps the dataset mounted). zfs unmount does
  NOT remove the mountpoint directory (measured on the lab guest, ZFS
  2.3.9, and visible as stewie's residual zfsutilities-manifests dirs), so
  the unmount rmdir's a directory the mount itself created and leaves one
  that was already there. Fail closed when
  the lock manager is not loaded. Direct calls only — both scripts stopped
  calling through `$(...)`.
- backup-settings: --list/--restore open datasets the same way and never
  create one; `_settings_existing_mountpoint` gone; every cp/mv/zfs
  failure logs the tool's error text (the old WARNs discarded it — which
  is why the nightly cause was invisible).
- Harness law (both bash suites): the script now captures tool stderr in
  nested command substitutions, so mock state set there is lost — mount
  state and created datasets live on the FILESYSTEM (`.ds/` registry +
  `.mounts/` markers) and the fake ZFS hides a dataset's files while it is
  unmounted. Red-proofs via a swap-and-restore driver (/tmp): reverting
  each behavior alone fails exactly its own tests (copy, temp mount, path
  check, lock, unmount guard).
- Survey: the `cli-backup-settings` row was a vacuous pass (`--list`, any
  rc, no assert). Now bespoke — survey_recipe_backup_settings: a real
  backup on the pools the node writes to, the temporary-mount leg,
  --list/--restore from the unmounted dataset (over a planted leftover
  directory, left as found); destroys only what it created and puts
  pre-existing datasets back as found. Live-proven on the two-node lab:
  the journey is green with it (run-20261130-121056).
- ITF harness fix (outside the plan, it blocked the journey): the pool
  staging script installed parted without `apt-get update`; the template's
  lists had gone stale and the mirror answered 404
  (run-20261130-105346). The refresh is now part of the step.
- Docs: commands.md, two-node.md, modules.md (iscsi-lib.sh + the
  zfslockmanager row), messages/index.md (new refusal rows, plus three
  WARNs that had no row), data-structures.md (also corrects "offline
  pools are skipped with a warning" to the informational note),
  lock-manager.md + concurrency-collisions.md (both scripts listed),
  testing.md, integrated-testing.md, gtk-gui.md, GLOSSARY (`state
  dataset`, `temporary mount`), journeys/README.md.
- Open for the owner: deploy, then check the next nightly log on stewie —
  fivebays should show "Mounted fivebays/zfsutilities temporarily" and be
  `mounted=no` again afterwards.

## 2026-12-05 (pub3) — dointermediates=N governs full copies (uncommitted)

User cue: "Intermediate snapshots should not be sent because dointermediates=N
is specified in Offsite page -> Advanced", with the 2026-12-04 stewie
offsite session log. Correction during planning: the prune half of the
report ("For offsite pools the policy is to retain nothing in buckets d, w
and m. However, it is not removing any snapshots in those buckets.") was
withdrawn — "Do not prune anything regardless of the label. That report was
my blunder." Retention code is untouched and stays label-scoped.

- Root cause (session log + config, read-only on stewie): the four datasets
  on the `fivebays -> z22tb` leg with no common snapshot took the full-copy
  path, whose step 2 hard-coded `-I`; every `dailybackup-…-w/-m/-d` between
  the oldest snapshot and the target came along.
- Contract change in bin/zfs-send-receive: `dointermediates='N'` makes a
  full copy one full stream of the target — no oldest-snapshot base, no
  intermediates. `'Y'` (the engine default) keeps the two-step transfer.
  `zfsrestore`, `zfsfullcopy`, and restore_runner Part 1 ask for `'Y'`.
- Why not two-step with `-i`: it would still plant the source's oldest
  snapshot, often a `dailybackup` one, on the offsite pool, where the
  label-scoped prune would never remove it.
- Docs: the engine's variable table in modules.md said `$dointermediates`
  defaults to `'N'`; the engine default is `'Y'` (corrected, disclosed).
  architecture.md's Send/Receive Decision Flow forks its full-copy branch
  on `dointermediates` at the size estimate and at the transfer; rendered
  and geometry-checked on the built page.
- ITF `j11-payload-e2e` (user go: "Please wait up to 60 minutes for the
  ITF to become available"): first run red on two scenarios not touched by
  this work — restore-receive-encrypted and holds-roundtrip assert on lines
  that 0.145.1 switched to log_verb (off the terminal by default). Test-side
  fix: Harness.run / run_step take msg_level; those two scenarios opt into
  VERB (e2e_support.py, test_offsite_e2e.py). Rerun green; lab torn down.
- Still not run on real ZFS: the two pools-suite full-copy scenarios —
  see PREEXISTING.md.
- j22 (user: "Use ITF journey j22 and make sure the suite you want is in
  the test sample and run"; chose "Harden j22 recipes"): j22 samples
  functions, not suites. Both send-copy recipes had been passing vacuously
  — zfssend fed source=/dest= (it reads sourcefs/destfs; copied
  "notgiven"), zfsrestore fed source= (it reads restoresourcefs; FATAL).
  Recipes now stage their own snapshots and judge what lands
  (survey-lib.sh); unit test test_recipe_sendcopy carries red cases.
  Seed 5 draws both. First run red on cli-zfssend only (ran before the
  override-name fix); rerun green: zfssend lands 1 snapshot, zfsrestore
  the whole history. Labs destroyed at verdict.
- Still not run on real ZFS: the two pools-suite full-copy scenarios —
  see PREEXISTING.md.
- Existing `dailybackup-…` snapshots on z22tb from the 12-04 run are
  untouched by this change.

## 2026-12-05 (pub3) — A refused resume never aborts the operation (uncommitted)

User cue: "Refer to this log: /var/log/zfsutilities/sessions/
2026-12-04_08-57-34_offsite_gui.log I expected it to either resume the
transfer or restart it. There was no need to abort the operation at this
point."

- Root cause (session log + OpenZFS 2.2.2 source, read-only): step 5/5
  `fivebays -> z22tb`, `vm-202-disk-5`. The resume was refused with
  `cannot receive resume stream: destination … contains partially-complete
  state` — the kernel's EBUSY from `dmu_recv_resume_begin_check`, returned
  in one case only: a receive that still owns the dataset. The Dec 3 23:16
  receive was still running (the 08:40 GUI cancel did not stop it — pub
  lane's fix). The resume branch validated the token on the send side and
  had nothing for a receive that refused to start: FATAL, exit 8; the
  leg's remaining datasets and its holds step never ran.
- The daily backup (09:05:30 log) was fine by contrast: its interrupted
  stream was not resumable, ZFS rolled it back, no token, plain re-send.
- Behavior, both engines (`lib/transfer-lib.sh` shared): a resumed
  transfer that fails is classified by the receive's own stderr
  (`transfer_do` caller-classifies mode, `$transfer_stderr_capture_file`).
  A receive still running → WARN naming pid, running time, command; wait
  (`$resume_live_receive_wait_seconds` 120, `$resume_live_receive_poll_seconds`
  5); re-process when it ends; still running → zfs-send-receive sets the
  dataset aside and the run continues (token kept; at most two waits per
  dataset per run), zfs-migrate-send exits 8 and keeps the token. An
  unusable token (stale patterns + `resume token is corrupt`) → discard,
  restart the dataset. Anything else → exit 8, token kept.
- Why wait, not restart: `zfs receive -A` is a plain destroy and is
  refused while the receive is live (`dsl_destroy_head_check_impl` counts
  the receive's long hold).
- Receipts found while reviewing the set-aside outcome: the holds step
  runs after rc 0 over `$fsarray`, and `zfshold` matches recursively, so
  a set-aside dataset's source snapshot would have worn
  `offsite-<pool>` — a receipt for a copy the offsite pool lacks (the
  same already held for the older skip-after-snapshot paths). Fix:
  `zfshold` takes the counterpart subtree as an optional `$4` and holds a
  snapshot only when the same snapshot exists there; both callers pass it
  (offsite_runner.py's step payload, bin/zfssendoffsite's `applyholds`).
  `$fsarray` itself is unchanged — restore_runner's Part 2 reuses it as
  the selection to catch up. Skipped snapshots get a VERB line only.
- Fixed in passing: a dry-run over a dataset with a resume token looped
  forever (the resume branch always decremented the loop counter).
- Tests: refusals staged through `$_mock_zfs_state_dir/refused-resumes`
  (tests/test-lib.sh `mock_zfs_refuse_resume`); coverage added to
  test-transfer-lib, test-zfs-send-receive-resume, test-zfs-migrate-send,
  test-zfshold and test_offsite_runner; red-proof by swap-and-restore
  against HEAD. NOT yet run on real ZFS:
  `offsite-resume-refused-while-receive-live` (tests/python/e2e_support.py,
  now also asserting the receipts follow the data) — ITF on the user's cue
  (`j11-payload-e2e`, or the guest driver with
  `--scenarios offsite-resume-refused`). j07 (holds on real ZFS) not rerun
  either.
- Lane facts: the cancel/quit fix and F-055 (`-u -s` on a resumed
  receive) are uncommitted in pub and absent here. bin/zfs-send-receive
  also carries this lane's dointermediates change (separate regions; both
  intact — a swap-and-restore red-proof must verify the working file still
  equals its backup before swapping).
- Gotchas: a DEBUG-trap loop guard needs `set -o functrace` or it never
  fires inside functions; the engine re-sources transfer-lib.sh on every
  `send-receive` call, so a suite must re-install its library stubs from
  its `source()` override; the agent tool shell's `grep` is a ugrep `-G`
  (basic-regex) wrapper — `command grep` or `grep -E` for ad-hoc checks.
- Stall-message law applied: the WARN names pid, running time and command
  (`transfer_live_receive_label`), and the set-aside INFO carries the
  operator's next step.
- Open for the user: interactive runs do not prompt on a live receive
  (they wait and set aside like non-interactive ones, as the approved plan
  specified).

## 2026-12-05 (pub3) — Disks tab, Enclosures pane: Name and Max I/O Rate cells edit in place (uncommitted)

User cue: "Disks page -> Enclosures: Make the Name and Max I/O Rate cells
editable." Decisions: a refused rate opens the standard error dialog; a
click outside the table discards (GTK's rule, as the other editable
tables); the table's Copy menu was fixed in the same change.

- Product (`python/disks_page.py`): both renderers are editable off a
  compute host. `editing-started` loads the SAVED value (the cells show
  display text), a placeholder naming the generated name or `unlimited`,
  the dialog's field tip as tooltip, and `handle_editing_key_press` for
  Tab / Shift+Tab. `edited` saves a changed value through
  `save_enclosures_config`, logs (`VERB: enclosure <kind location> named
  '<name>'`, `... name cleared`, or the existing rate line), writes the
  cell in place, and queues `refresh_disks_page` from an idle; a refused
  rate saves nothing and raises `show_error` from an idle.
  `_repopulate_enclosures` defers while an edit is open
  (`app._disks_enclosure_editing` plus a pending flag) and restores the
  selection AND the keyboard cursor's column.
- Copy fix: `enable_treeview_copy` / `append_treeview_copy_items` take an
  `offset` (leading unrendered store columns); the Enclosures table
  passes 1.
- GTK 3.24 laws behind it (probed on a private Xvfb, 3.24.41; the
  cell-editing source is identical in 3.24.38 / 3.24.49, the versions on
  tweety / stewie):
  - A press starts editing only on the keyboard-cursor row with no
    modifier held; any other press just moves the cursor/selection. Enter
    on the focused view starts editing too; F2 does nothing; Ctrl-click
    never edits.
  - Enter, Up/Down, Tab (through the app helper) and a press inside the
    tree view COMMIT; Escape, focus-out, any row deletion, or a
    row-changed on the cursor row CANCEL. `edited` fires on every commit,
    changed or not, and GTK never writes the store itself.
  - Never clear+refill the store inside `edited` while a click is
    committing: GTK is still in its button-press handler, finds the rows
    gone, and the clicked row is NOT selected. Write the cell in place
    and rebuild only from an idle. Deferring the cell write itself to an
    idle is harmful too (it lands under the next editor and cancels it).
  - After a rebuild use `set_cursor(path, focused_column, False)`, not
    only `select_path`, or the next click needs two presses again.
- Tests: unit coverage in test_disks_page and test_gui_helpers; the real
  behavior is locked by `tests/python/enclosure_edit_realized_check.py`
  (wrapper `test_enclosure_edit_realized.py`: child process, private
  Xvfb, GTK criticals fatal; events are `Gdk.EventButton.new().put()` on
  the bin window, clicks spaced past the double-click time).
- Not done here: the dev host has no enclosures, so the visible result is
  judged on the user's desktop after deploy (stewie lists four). No j28
  needed: no window is created or stacked, and the error dialog is the
  existing `show_error` path.
- Found on the way (filed in PREEXISTING.md): Copy row copies hidden
  TRAILING columns on the Dashboard Tasks table and the Disk Inventory;
  `n_cols = min(n_cols, 7)` is a hand-written cut for the Datasets tree.

## 2026-12-06 (pub3) — Mount-order governance: unmounted parents (uncommitted)

User cue: "Datasets page: NVME1 shows as unmounted, but NVME1/proxmox
and NVME1/zfsutilities show as mounted. The Dashboard page shows nothing
about mount order problems."

- Production facts (stewie, read-only): `NVME1` is `canmount=noauto`
  (local), `mounted=no`, its own data 24K; both children `canmount=on`,
  mounted, reachable — each a real mountpoint over a directory of the
  boot disk. The other pool roots are `canmount=on` and mounted. No
  unreachable mount anywhere. `fivebays` carried the same `noauto` root
  until Repair Mount Order set it to `on` (2026-11-08 session log).
- The Dashboard's only test was "mounted but unreachable", so this state
  — the precondition of a shadowed mount — went unreported. Now a second
  finding kind, `unmounted_parent`: a dataset ZFS can mount, not mounted,
  with a reachable mounted dataset beneath its mountpoint
  (`zfs_repository.find_unmounted_parents`; one listing serves both
  detectors through `find_mount_order_problems`).
- Rules: a child that is itself unreachable does not count (an orphan's
  recovery is remounting the parent); `canmount=off` never counts; a
  dataset mounted at `/` never counts (the PVE root-pool shape — mounting
  over `/` must stay out of the repair).
- Repair plan: the parent's mounted children (and their name ancestors)
  join the affected set; unmount/remount order follows MOUNTPOINT depth,
  not name depth; the parent's own `noauto` is a property fix. Execute:
  members that are reachable and cover nothing hidden unmount first, so
  exposing a hidden orphan cannot cover a reachable sibling. Red-proof
  with the old ordering put back: the mixed-state run ends incomplete on
  a FATAL, so it needed two runs. A reachable cover keeps its place
  behind its hidden members — "reachable first" alone would detach the
  pool root before its shadowed children.
- Guards: Mount (and the snapshot-parent offer) refuses a target, or an
  ancestor it would mount, that has reachable mounted children beneath
  it. Rewrite Data refuses the same in the dialog path and again inside
  the generated script right before `zfs mount`: the dialog can sit open
  while a background run mounts a state dataset, and the script's
  recursive `zfs unmount` would take the children down. The destination
  gate points at Repair Mount Order for a MOUNTABLE unmounted dataset;
  `canmount=off` keeps the plain refusal (PREEXISTING.md).
- Tests: detector, plan, execution (gap, mixed), unmount order, Mount
  guard, rewrite guard (the generated script executed against a stub
  `zfs`), banner wording per kind, Dashboard warnings; the realized banner
  check covers the new kind under a private Xvfb. Lint clean. No ITF run
  and no j28 (no windowing change) — by the approved plan.
- Gotchas: the cover-lift test patches `_mount_hidden` to a constant, so
  an ordering that separates reachable from hidden is invisible there —
  the mixed-state test supplies a live `mounted` state instead. A test
  NAME carrying "container" breaks the container word law too — renamed.
  `describe_mounted_children` needed its own three-child case: the first
  version repeated the last name ("a, b, c and c are").
- Found on the way (filed in PREEXISTING.md): the destination gate
  refuses a destination under a `canmount=off` dataset with advice that
  cannot be followed; `tests/python/e2e_support.py` has one ruff-format
  hunk in this lane's uncommitted changes.
- Open for the user: after deploy, Repair Mount Order on stewie makes
  NVME1 `canmount=on` and mounted, with its children on top; the alternative
  is `zfs set canmount=off NVME1` to keep it never mounted (the warning
  clears, NVME1 stays teal, Mount stays disabled for it).

## 2026-12-13 (pub3) — Cron log: short-prefix viewer glued blank lines (uncommitted)

User cue: a raw cron log and its short-prefix rendering were compared;
the short-prefix rendering showed jammed stamps like `00:17:0100:17:01  INFO:`.

- The cron log's awk stamper writes a blank separator line (backup-settings
  emits them after its header and final summary) as `date time ` + newline.
  In `format_log_text_short` (python/logging_config.py), the shared
  `_TIMESTAMP_RE` ends in `\s+`, which on those timestamp-only lines swallows
  the trailing space AND the newline; the emitted short line then carried no
  newline and the next line glued onto it. All three viewer paths (live
  tail, gzip load, chunk read) and the search refresh route through this one
  function — single fix point.
- Fix: the line's own ending decides the newline (`eol` from `line`, body
  via `rest.removesuffix("\n")`), never from `rest`, whose newline the regex
  may have eaten. A timestamp-only line now renders as its own `HH:MM:SS`
  line, matching the long-format file. The shared regex and
  `parse_msg_level`/`format_log_line_short` are untouched.
- Tests: three cases in TestFormatLogTextShort (blank-before-script-line,
  blank-before-breadcrumb, newline-less tail). Ruff clean. Affected suites
  then the full Python suite green. Docs re-checked — the Short prefix
  passages stay accurate, no edits.
- The investigation's production-log samples were deleted after the fix,
  along with every reference to them.

## 2026-12-13 (pub3) — Temporary mounts after backups: stale node state + two silent leak paths (uncommitted)

User cue: "temporary mounts are not getting unmounted" after backups run.

- Node forensics (stewie, read-only): the 0.145.3 state-dataset close works —
  the 00:17 backup-settings mounted threeamigos/NVME1/fivebays `zfsutilities`
  temporarily and unmounted all three (VERB lines prove it). The one leftover
  is `temp/zfsutilities`: mounted since before Dec 9 (predates the feature),
  so every run uses it as-is and nothing will ever unmount it. The other
  three were unmounted externally on Dec 12 (no zfsutilities log lines —
  manual node work); temp was missed. One manual unmount (user's; agent is
  read-only on nodes) ends the symptom permanently.
- Do not re-investigate: no snapshot automounts existed on either node; the
  rc=11 cron failures (Dec 12 12:00, Dec 13 06:00) were the destination
  fence refusing unmounted `threeamigos/proxmox/{Stewie,Tweety}` — operator
  mounted them back on Dec 13 morning; runs then green.
- Real gap fixed: `propmanifest_finish` (lib/property-manifest-lib.sh) had
  two SILENT leak paths — `zfs unmount ... 2>/dev/null || true` and the
  lock-refusal early return. Both now WARN in the `_state_ds_unmount`
  wording family (`Left ... mounted — unmount failed (...)` /
  `— could not lock it to unmount (locked by ...)`); `not currently
  mounted` stays quiet; success VERBs like the state-dataset close.
- Harness law rediscovered the hard way: capture stderr via a temp file,
  never `uerr=$(zfs unmount ... 2>&1)` — the command substitution runs the
  stateful zfs test double in a subshell and its `mounted=no` side effect
  evaporates (broke the two-store and prune-state tests until reworked).
- Tests: three in test-property-manifest-lib (failing unmount WARNs and
  clears the record; not-currently-mounted quiet; refused lock WARNs naming
  the holder) — two red on the pristine lib, all green after. Mock gained
  `_pmock_unmount_rc`/`_pmock_unmount_err`. Shellcheck clean; docs
  messages/index.md gained VERB + two WARN rows; PREEXISTING.md gained the
  zfs-migrate-dataset silent-unmount entry (Migrate flow, out of thread).


## 2026-12-13 (pub3) — checkagainst: by-design store absence logs at VERB, not INFO (uncommitted)

- User reported the absent-counterpart INFO pair as alarming recurring
  noise (stewie, 0.145.2). Verdict from code + live node state: normal by
  design — the derived store row's counterpart (`<pool>/zfsutilities-manifests`
  on the source side) never exists; the INFO pair was the audit trail of the
  rc-4 auto-delete verdict, once per dataset per run. Nothing was wrong.
- The same two lines are the only audit when a counterpart is GONE for real
  (archived VM, destroyed dataset), so global removal or WARN would both be
  wrong. Fix: derived store rows carry `expect_absent`; their absence (and an
  all-expect-absent rc-4) logs at VERB; genuine absences keep INFO; verdicts
  unchanged.
- Plumbing: flag emitted in `derive_checkagainst_entries`; `merge_checkagainst_entries`
  stamps it onto any merged row whose exact (source_root, dest_root, label)
  triple matches a flagged derived row — stewie's manual duplicate user
  entries (added in the 0.143.0 era) shadow the derived row by precedence,
  so without the stamp they would keep logging INFO. `zfsconfig_get_checkagainst`
  prints it as a 4th field; `zfscheckagainst` parses it and splits genuine
  vs expect absents. Migration 34→35 refreshes stored rows (bash reads
  STORED rows — derivation change always needs a migration). Verified
  end-to-end with the exact embedded-python emission on a stewie-shaped
  config: the user-won row still prints `expect_absent`.
- Dedupe law holds: the flagged store row (emitted with the first sub-pool
  step) survives over the unflagged reverse row of an explicit
  `threeamigos/zfsutilities-manifests -> fivebays` step — pinned by a test.
- Node deployment note: nodes keep printing the pair until the version
  carrying this ships; after deploy it appears only for genuine absences.
  The config load runs migration 34→35 on its own.
- Tests: test-zfscheckagainst +2 (flagged row VERB-only rc-4 with no INFO;
  mixed flagged+genuine keeps INFO naming the genuine one), the unflagged
  store-row test now documents the pre-flag/manual shape; derivation tests
  updated for the flag +2 new; merge stamping +2; migrations +2 (34→35
  flags store rows, idempotent). test-zfsdelsnap/test-zfsretain green as
  callers. Shellcheck (xargs -P), ruff check/format clean; docs validation
  pair green (27 integrity + mkdocs build).
- Docs: messages/index.md rows split expected-vs-genuine; retention.md
  absent paragraph; modules.md field table (field 4 expect_absent, comment
  moved to a JSON-only row), store-row example, merge step 4, absent
  section, zfsconfig_get_checkagainst output shape.
- PREEXISTING.md: +1 — the PPID-keyed print-once markers can be seeded by
  an unrelated recycled-PID process and demote a later run's INFO to VERB
  (observed 2026-12-13: threeamigos store silent, NVME1 store logged, same
  run). Cosmetic; verdicts unaffected.

## 2026-12-13 (pub3) — Disks tab: action bar follows the Disk Inventory selection (uncommitted)

- Defect (user report): selecting a non-ZFS disk (/dev/sda on stewie, bare
  SSD, no pool) left the six pool-action buttons enabled — Add Data Vdev,
  Expand Vdev, Replace, Detach, Add Infra Vdev, Migrate — while Enroll in
  Proxmox correctly greyed out (the pool selector clears for a no-pool row).
  Selecting a pool-member partition likewise left Create Pool enabled
  (already a member) and SMART Details enabled (partition rows never carry
  SMART data, the page's own column law).
- Design (user picked from three options): pool-context gating — the six
  pool-action buttons follow the pool selector exactly like Enroll. Enabled
  when a pool is in context (member row selected, pool picked by hand,
  nothing selected → selector defaults to first pool); disabled with family
  tooltips ("Select a pool to grow/maintain/migrate") when the selected disk
  belongs to no pool. Create Pool refuses a member row ("The selected device
  already belongs to a pool"); SMART Details refuses a partition row
  ("SMART data never pertains to a partition — select the physical disk") and
  gained the missing no-selection tooltip. Detach: host → no-pool → mirror
  reason precedence. Handlers untouched — dialogs stay the real fences.
- `_on_pool_selector_changed` now re-runs `update_disks_button_sensitivity`
  (a hand-picked pool re-enables the family). `_selected_disk_is_partition`
  and `_selected_disk_is_pool_member` helpers read the store, same shape as
  `_selected_disk_is_hdd`. Member check is display-scope (managed pools) by
  design: the wizard's eligibility stays the fence.
- Four static tooltips reworded in action_dispatch.py — they promised
  "the selected disks" as material the dialogs never consumed; now they name
  the selected pool (pinned strings updated in test_action_dispatch.py).
- Tests: growth-buttons +5 (no-pool disables all six with family tooltips,
  pool enables, compute-host reason wins, detach no-pool vs mirror matrix),
  red-proofed 7 assertions failing on HEAD; disks-page +8 (Create Pool
  member/free/none/partition-in-no-pool, SMART partition/physical/none,
  selector change re-gates), red-proofed 5 failing on HEAD. Full affected
  set green: test_disks_page (143), test_disks_page_growth_buttons (26),
  test_action_dispatch + test_pool_create_wizard (147), test_docs_integrity
  (27). Ruff clean.
- Docs: gtk-gui.md Actions section — new paragraph on the action bar
  following the selection; per-bullet "needs a pool in context"; Create Pool
  and SMART Details bullets; Detach section notes the pool-context gate.
- PREEXISTING.md: +1 — five TestOfferDialog tests in test_proxmox_enroll
  fail when invoked outside the harness as non-root (zlm.acquire writes a
  real lock under /run/lock/zfsutilities, root-owned; verified identical on
  HEAD code; the pytest conftest isolates lock dirs, so `tests/run-tests`
  is green — entry scope corrected after the full run).
- Full suite (2026-12-13, after the user's go): `tests/run-tests` (default,
  soaks skipped) — ALL GREEN: 119 suites, 7949 passed, 0 failed, 1 bash
  suite + 36 Python tests skipped by environment preflight (root/pool
  gates). Moving-tree check clean: only __pycache__/.pytest_cache newer
  than the gate marker. ~/bashinit still points at pub2; the three
  by-design lane failures did NOT appear this time (both lanes' bashinit
  currently agree).
