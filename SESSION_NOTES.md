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
- A comment inside a single-quoted script chunk ends the quote at its
  first apostrophe (ShellCheck SC1011); the suite stayed green only
  because `_source_survey` evaluates `"$*"` (2026-12-06 wrap-up).

## Active / parked threads

(2026-11-17 cycle prune: the 0.142.0 campaigns — concurrency collisions
(five fixes A-E), the campaign wrap-up pass, and the mint ITF template —
are committed as 654d776; their thread entries were removed. Design lives
in docs/ (concurrency-collisions, lock-manager, integrated-testing,
itf-coverage, data-structures) and the gotchas in agent memory
($$-in-subshell, process-substitution array appends, ScrubQueue's locked
constructor load, the mint initrd/provision-boot laws).)

- **Migrate… dataset scope (2026-11-30, done, uncommitted).** The Migrate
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

- **Dependency graph for GitHub (2026-11-30, uncommitted).** `requirements-dev.txt`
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

- **PREEXISTING resolution pass (2026-11-30, uncommitted).** Every entry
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

(pub2 lane history block, unioned at the 0.145.0 pub2-lane merge (2e18a13) — pruned at the next release prune. PREEXISTING retirements at this merge, each verified in the merged tree first: checkagainst print-once markers (moved to ZFSUTILITIES_CHECKAGAINST_MARKER_DIR in pub b7065f0), realized-check Xvfb race (tests/python/private_xvfb.py in pub b7065f0), snapshot-dialog tooltip flake (per-worker xdist lock dirs in pub b7065f0), stewie desktop menu entry (already retired in pub b7065f0), SC2129 in test-itf-survey-journey (already fixed in pub2's wrap-up — shellcheck -S style clean), and ITF pool staging apt refresh (apt-get update -qq present in tests/integrated/journeys/common.sh).)

## 2026-11-30 (pub2) — Settings backup: pool copy fails on stewie; offline-pool line to DEBUG (uncommitted)

- Symptom: the nightly `backup-settings` (0.144.0 on stewie since
  2026-11-25) skipped every online pool at the pool copy and ended in
  the FATAL; no backup has ever been written there. The copy step
  discarded `cp`'s own error, so the log could not say why.
- Proven: plain `cp -f` from `/tmp` onto the same datasets works on
  stewie (`export-iscsi-state`), so `cp -a`'s preserve-everything is
  what fails.
- Proven in the lab: the unmodified script succeeds on a
  same-generation guest (PVE template: kernel 7.0.14-pve, ZFS
  2.4.4-pve1, coreutils 9.7, tmpfs `/tmp`, `acltype=off`) —
  interactive, under the real cron daemon, two-node, kernels -22 and
  -28, stewie-like modes/timestamps/sizes. That repro missed the one
  variable that matters: it staged a `config.json` WITHOUT an ACL.
- Trigger (verified read-only on stewie 2026-11-30; the pub3 lane's
  notes pointed at it first): `/var/lib/zfsutilities/config.json`
  carries an extended ACL (`user:dan:r--`, xattr `system.posix_acl_access`
  — the `+` in `ls -l`); it is the only settings file that does. The old
  installer's `cp -f -p` copied that ACL onto the staged file, and the
  old pool write's `cp -a` then tried to set it on a dataset mounted
  `noacl` (`acltype=off`, the Proxmox default). ZFS refuses; `cp -a`
  treats the refusal as fatal; every pool is skipped. `export-iscsi-state`
  works on the same datasets because its `cp -f` preserves nothing.
- OVERLAP with the pub3 lane: per its notes it has coded its own fix for
  this same failure (tar pipe / `cp --preserve=ownership,timestamps` +
  `chmod --reference`, plus temporary mounts for unmounted datasets) and
  its own `survey_recipe_backup_settings`. Both lanes now touch
  `bin/backup-settings`, that recipe name, the universe row, and several
  of the same doc pages — the owner: the lane merge sorts it out.
- Fix, independent of which attribute fails: `install_settings_file` =
  `cp -f` content → `chmod --reference` (required) → `touch -r`
  (optional; a VERB line on refusal) → `mv`; `copy_settings_tree`
  drives the pool write and the same-second refresh through it; every
  WARN on the path carries the tool's error text. Ownership and xattrs
  are no longer carried (every settings file is root:root on both nodes
  — no visible change).
- `log_debug` added to bashinit (sibling of `log_verb`; shown only
  under a `DEBUG` gate). The offline-pool line uses it. The sibling
  "no usable mountpoint" INFO in `lib/iscsi-lib.sh` is untouched — user:
  postpone, the pub3 lane works on a related issue.
- Tests: test-backup-settings (the new tests red-proven on the old
  script; the umask test is the green guard for the explicit mode step),
  test-logging (`log_debug` + the bare-DEBUG law), test-itf-survey-journey
  (the new recipe's verdicts). The survey leg `cli-backup-settings` is
  bespoke now: a real backup on the lab pools. It ran `--list` only,
  with no assertion — why the write path reached production unexercised.
- Verified in the lab, all on a stewie-generation guest (PVE template,
  kernel 7.0.14-pve, ZFS 2.4.4-pve1, dataset mounted `noacl`), with the
  production ACL shape written onto `config.json`:
  - controlled 2×2 — the committed code fails only with the ACL (rc 1,
    nothing written; `WARN: Could not copy settings into … — pool
    skipped` and the FATAL, the production lines number-for-number) and
    succeeds without it; the fixed code writes in both cases;
  - the tool's own text, replayed by hand on the staged set:
    `cp: preserving permissions for '…/config.json': Operation not
    supported`;
  - restore round trip with the fixed installer: content and modes back,
    rollback copy kept, no leftovers;
  - under the real cron daemon (two-node, one offline pool): `✓ Settings
    backup written to 1 pool(s)`, the DEBUG line out of cron.log and in
    the session log, exact modes on the pool.
- Survey recipe, real function against a real storage-template guest
  (three RAIDZ1 test pools): pass — an entry on each pool with
  `config=600 profile=664 manifest=yes`, three `--list` rows, the created
  datasets destroyed by the convergence. The j22 journey itself went red
  at the lab's pool-staging stage before any item ran (PREEXISTING:
  "ITF pool staging installs parted without refreshing apt"); that stage
  was completed by hand in the kept guest. A single-item replay IS
  accepted by the journey: `ITF_SURVEY_ARCHIVE=<archive>` with `format
  1`, `world {"variant": "thin"}`, `items` = `cli-backup-settings` (a
  universe-digest mismatch is informational). No guest remains.
- Lab hazard learned: `itf-template-pve` bakes `vmbr0 … static
  10.0.0.154/16` into `/etc/network/interfaces`, so concurrent clones of
  it share one address. That (not DHCP) put my guest and the pub3 lab's
  compute guest on the same address; one batch of mine ran on their
  guest and failed on every step (no paths there). The safe shape is a
  clone with no NIC, driven through `qm guest exec` (harness memory).
- Post-deploy watch (owner's cue): the 00:17 run on stewie should log
  `✓ Settings backup written to 3 pool(s)` (threeamigos, NVME1, temp; 4
  if fivebays is mounted). If a pool is still skipped, its WARN now
  names the tool's error.
- Seen in the cron log, not defects: `root-backup-dailybackup2 rc=255`
  on 2026-11-26 12:00 = three rsync pulls from the guest `rocky`, which
  was unreachable (ssh's exit code); `fivebays ... no usable
  mountpoint` since 2026-11-29 = the pool was rotated out 2026-11-28
  20:29 and re-imported with its datasets unmounted. `node.conf` on
  stewie still lists `z22tb`, which is not imported (the node's other
  imported pool is `z40tb`).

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
