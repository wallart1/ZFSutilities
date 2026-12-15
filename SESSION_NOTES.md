# SESSION_NOTES.md

Notes that outlive one development cycle: the publication-pass records,
undocumented gotchas, and active or parked threads. Each lane keeps its
session and progress notes in its own working file under `session-notes/`.
The publication pass folds those files into this one. Per the root
`AGENTS.md` Hard Rules, notes never go in AGENTS.md, which is user-owned.

I maintain this file and remove obsolete entries as work evolves. An entry
is obsolete once its cycle is committed. Durable knowledge belongs in
`docs/` or PREEXISTING.md, and only undocumented gotchas and active threads
are kept here. Pruned history remains recoverable from git.

## Publication passes (condensed 2026-12-09; each pass pruned that cycle's entries)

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
  to prune; results/ run dirs cleared. The owner deployed 0.145.2 to both
  nodes during the pass.
- 2026-12-09 → **0.145.3** (16a14b4; the pub2 and pub3 lanes were merged
  into pub on 2026-12-08). Pushed `b4f9c07..16a14b4`, tagged v0.145.3 on
  the tip, released with the changelog entry as body. Same pass: the
  0.145.3 cycle entries — the pub lane wrap-up (F-056 to F-058), the
  archive rate prompt, the lock caller, the GUI cancel and quit fix, the
  lane-merge record, and the dated pub2 and pub3 lane blocks that rode the
  merges back in (interactive Run Now, paced pull steps, pool-resident
  writes, `dointermediates`, the refused resume, in-place enclosure
  editing, unmounted parents) — were removed, recoverable via `git log`;
  still-undocumented gotchas moved into the gotcha list below and open
  items into "Active / parked threads". Repair plan 055 and F-055 to
  F-058 were pruned; REQUIREMENTS.md carried nothing published to prune;
  results/ run dirs cleared; the ITF base VMs were refreshed with apt
  (zfstestvm1, zfstestvm2); the Unresolved register was rewritten in the
  user's plan dir. The three owner items of the 0.145.2 pass are closed:
  pub2 and pub3 stand at 16a14b4, and the GitHub dependency graph lists
  the 0.145.0 manifest (read 2026-12-09). CI was red on the release push;
  two repairs on the same day made it green again (see the gotchas below).
  PREEXISTING.md keeps two entries: the tweety LVM filter, whose apply and
  reboot are the operator's, and the runner image the CI test jobs follow
  (an owner decision).
- 2026-12-14 → **0.146.0** (fb9bbdd; the pub2 and pub3 lanes were merged
  into pub on 2026-12-13, and the pub wrap-up is 1f58b16). Pushed
  `5b0cee8..fb9bbdd`, tagged v0.146.0 (annotated), released with the
  changelog entry as body and the compare link from v0.145.3. Same pass:
  the three lane working files were folded in and cleared; their
  undocumented gotchas moved into the gotcha list below and their open
  threads into "Active / parked threads". results/: superseded j31 and j24
  run dirs removed (newest per journey kept, plus the j22 and preflight
  references). repair-plans/, FINDINGS.md and REQUIREMENTS.md carried
  nothing published to prune. The ITF base VMs were refreshed with apt, and
  the Unresolved register was rewritten in the user's plan dir.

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
- The compute and ubuntu templates carry no `pv` and the ubuntu template
  no rsync (j26 installs it). A hand-run of a paced transfer there stops
  at `pv: command not found`. `zfs unmount` hides a dataset's files — a
  scenario that writes into a mounted filesystem removes them BEFORE it
  unmounts.
- Never put an apostrophe in a comment inside a `bash -c '...'` block: the
  quote ends at its first apostrophe (ShellCheck SC1011), and a suite that
  evaluates `"$*"` stays green over it.
- An Edit `old_string` typed with too little leading whitespace matches as
  a substring and silently dedents the replaced lines — anchor at a line
  start, review `git diff` + ruff after each batch.
- `getattr(src, "read1", src.read)` evaluates the default eagerly — use
  `hasattr`. `test_gui_infrastructure`'s import guard is full-suite-only:
  no bare in-function GUI import in a test body.
- Lint the files you touch while iterating and run the documented
  whole-set ShellCheck command once, through its `xargs -P` — one process
  for the whole list takes many minutes on the NFS mount.
- bash 5.2 traps from the forwarded-lock work: `"$var">&-` does not close
  a variable fd — it closes stdout; use `{var}>&-`. A backgrounded
  function's `$!` is a wrapper subshell, so `exec` the program to make
  the recorded PID the one a release signals. `kill -0` sees zombies;
  liveness reads `/proc/<pid>/stat`. `pkill -f`/`pgrep -f` inside a guest
  command matches the ssh shell running it — bracket one character of
  the pattern. An `ssh` command line carries a `%q`-quoted remote
  command, so match it with a space-free pattern.
- A stand-in for the ssh client (`tests/test-zfslockmanager-remote`,
  `_setup_ssh_stand_in`) must run the remote command under `env -i`: in
  the caller's environment the stand-in's own agent forwards again,
  without end.
- `bin/bashinit` keeps a `PATHS_LIB` the caller assigned or the
  environment supplied, and re-resolves its own when a newer `bashinit`
  is sourced after an older `~/bashinit`.
- An xdist worker's command line is rewritten to
  `[pytest-xdist running] <node id>` on pytest 7.4 and left as
  `python -c ...` on pytest 8.3. A fabricated lock's `script` must come
  from `zlm._script_name()`, never from the test file's name: the stale
  check deletes what it cannot see in the command line.
- `bashinit` derives every `ZFSUTILITIES_*` path from the paths library
  on each call, so a test that unsets one only sends the run to the
  default. To reproduce "the library defines no such path", point
  `PATHS_LIB` at an empty file for the pass, and judge a path test as
  root before trusting it.
- Lane merges (2026-12-08):
  - When both lanes insert scenarios at one anchor, git interleaves the
    two insertions line by line (`e2e_support.py`). Take each lane's
    scenarios whole from its own commit, then compare each scenario's
    text with its commit.
  - A lane that branched before a rule changed cannot update its document.
    At a merge, compare the documented ShellCheck command with the lint
    job's command word for word.
  - In the test catalog, when both lanes extended one row, pub's row takes
    pub's position and the other lane's clause goes where that lane put
    it.
  - GLOSSARY.md can lose its sort order in one lane alone; check adjacent
    pairs at every wrap-up, not only after a merge.
  - A parenthesized `global` statement is not Python: a long one is two
    statements.
- `--rerun` needs a kept guest: after a green verdict run fresh, or the
  harness stops with "run fresh (no --rerun)".
- A DEBUG-trap loop guard needs `set -o functrace`, or it never fires
  inside a function. The send/receive engine re-sources
  `transfer-lib.sh` on every call, so a suite must re-install its library
  stubs from its own `source()` override.
- The agent tool shell's `grep` is a `ugrep -G` wrapper (basic regex) —
  use `command grep` or `grep -E` for ad-hoc checks.
- The ITF driver selects its baseline with the `--template
  storage|compute|ubuntu|mint` FLAG; an exported `ITF_JOURNEY_TEMPLATE` is
  silently ignored. A fresh ubuntu guest holds the dpkg lock for
  unattended-upgrade for a few minutes after boot.
- Never source a test suite's preamble from outside `tests/`. With the
  suite's variables unset, `md_reset` in `tests/test-zfs-migrate-dataset`
  expands its `rm -rf` list to `/tmp` and `/dev` (it did, on 2026-11-30).
  Debug a single test with a scratch copy INSIDE `tests/` (delete it
  after) or with `bash -x tests/<suite>` into a log file.
- checkagainst print-once markers live under
  `ZFSUTILITIES_RUN_DIR/checkagainst` (`ZFSUTILITIES_CHECKAGAINST_MARKER_DIR`
  in `lib/paths.sh`); the sweeper and the marker-name list are in
  `bin/bashinit`. checkagainst keys a marker on its own `$PPID`; `$$` and
  `$PPID` do not change in a subshell, so the sweeper removes `$PPID`
  and `$$` to cover a child process too.
- Every private Xvfb goes through `tests/python/private_xvfb.py`. The
  harness draws on 89..80, the realized checks on 99..90, the starter
  probe on 69..60.
- A bash script that captures a tool's stderr in nested command
  substitutions loses mock state set there: in the `backup-settings`
  suites, mount state and created datasets live on the FILESYSTEM
  (a `.ds/` registry and `.mounts/` markers) and the fake ZFS hides a
  dataset's files while it is unmounted.
- `zfs unmount` does not remove the mountpoint directory (measured on the
  lab guest, ZFS 2.3.9).
- Never start a test's helper process on `/dev/zero`: `tail -f /dev/zero`
  never sees a line end, so it keeps everything it reads (about a gigabyte
  of memory a second on Ubuntu 24.04) or writes it out (newer coreutils).
  A helper that only has to stay alive follows `/dev/null`.
- CI's `ubuntu-latest` runner is Ubuntu 26.04 (Python 3.14, a newer
  coreutils, a newer pytest); the development host and the dev container
  match Ubuntu 24.04 (Python 3.12, pytest 7.4). A test can pass here and
  fail there. To compare, install the CI's pytest into a scratch folder
  (`pip install --target`) and put that folder first on `PYTHONPATH`; a
  difference in a system tool such as `tail` can only be read from the
  CI log. A test helper that only has to stay alive follows a regular
  file, never standard input.
- Under pytest 9 every report carries the test's captured output, passing
  reports included, and pytest-xdist cannot send a report of 2 GiB or
  more: the worker dies and the run ends with an internal error that names
  the test whose report was lost, not the test that failed. The Python
  bootstrap caps each captured section at one megabyte, so the next CI run
  shows the real failure.

- **Bash exit-trap suites reset `_EXIT_TRAP_HANDLERS`.** A suite that
  sources an engine with exit traps must put `_EXIT_TRAP_HANDLERS` back in
  its reset; otherwise the leak fires at suite exit after the mock world
  is gone. `test-zfs-migrate-dataset` did this in 0.146.0.
- **Error text of a command that must run in the calling shell goes to a
  temporary file, never a command substitution** (`zfs destroy` under a
  wrapped `zfs`). The substitution runs the command in a subshell and its
  side effects vanish.
- **Shipped-from-subshell runs need a detached watcher.** A run started
  from a command substitution or background subshell can lose its exit
  trap on hangup (measured on bash 5.2.21: 5 of 20 runs). The
  `node_ssh_bash_s` helper in `lib/node-lib.sh` handles this.
- **Peer-copy fallback ships five files and runs from a temp directory.**
  A peer with no deployed copy cannot run a script sent to `bash -s`:
  `BASH_SOURCE[0]` is unbound under `set -u`.
- **Stale loop-device matching was fixed.** Loop devices are matched by
  device id (`ZfsRepository.loop_attached_backing_ids()`), not by listed
  name; `losetup` on util-linux 2.40 and later lists the resolved `/dev/zdN`.
- **`create_dialog()` returns the dialog alone.** Unpacking it as a pair
  raised `ValueError` on a real GTK; the tests hid it with a mocked pair.
  A private Xvfb probe found it.
- **`profile_dialogs` cannot import `rewrite_handoff` directly** (circular
  through `dataset_migrate_dialogs` and `datasets_page`); the Datasets-page
  handler passes it in as `fallback`.
- **Stale `temp/zfsutilities` on stewie** is a mount that predates the
  feature and keeps temporary mounts from ever unmounting. Operator's
  manual unmount ends it; nothing in the code will.
- **`~/bashinit` on the dev host** points at the lane whose gate ran last.
  CI's own repoint: `ln -sfn "$PWD/bin/bashinit" "$HOME/bashinit"`.
- **`run_lock`:** full runs take a machine-wide lock
  (`/tmp/zfsutilities-run-tests.lock`); children start with fd 9 closed,
  or a leftover process keeps the lock after the harness exits. Direct
  `pytest tests/python -n N` runs and the deprecated `tests/run-python-tests`
  shim are not fenced.

## Active / parked threads

- **0.145.3 is deployed on both nodes (2026-12-09; `current` read on
  stewie and tweety).**
  - Checked read-only on 2026-12-09: the first scheduled backup on 0.145.3
    (stewie, `root-backup-dailybackup`, 06:00) ended rc=0 with no WARN or
    FATAL line; the `root-backup-dailybackup2` pulls of 2026-12-08 ran
    through the paced transport at 150M and ended rc=0; the settings
    backup of 2026-12-09 wrote to four pools. Stewie `NVME1` is
    `canmount=on` and mounted, under its two children.
  - Tweety LVM filter: `node-fixups-0.145.3 --only lvm-filter` was right
    in the owner's dry run of 2026-12-09 and has never been applied on a
    real node. PREEXISTING.md holds the entry until the apply and the
    reboot that proves the boot path. Tweety also carries its
    reboot-required flag (running 7.0.14-26-pve).
  - The Enclosures table's in-place **Name** and **Max I/O Rate** editors
    show their result only on a desktop that lists enclosures (stewie
    lists four); the development host has none.
  - Two-node locking works for the first time in 0.145.3: a job on one
    node now blocks on the other node's lock. Before 0.145.3 a forwarded
    lock was released as soon as it was taken.
- **Held by column (Dashboard, Active Locks) — owner decision open.** The
  column defaults to 170 px, which moves the time part of **Acquired**
  out of view at the default window width. Widen the window, resize the
  column (remembered per title), or ask for a smaller default.
- **ITF legs not run.** j07 with the archive rate prompt (Enter accepts
  the saved rate) — on the user's cue.
- **Interactive runs do not prompt on a running receive.** A resumed
  transfer whose receive is still writing waits, then sets the dataset
  aside, the same in an interactive run as in a scheduled one (as the
  approved plan specified).
- **Logs page seen empty once (2026-12-04, user report).** After the
  11:04 GUI restart on stewie the Logs page showed nothing although every
  file was present: no traceback in `.xsession-errors` and no code path
  yields an empty list. Needs a recurrence. An "Interrupted" status for
  logs without an end marker is not built.
- **`bin/zfsdailybackup` and `bin/rsync-dailybackup` carry no rate
  limit.** They are the site's own pull templates; the backup engine's
  pull steps are limited, these two are not.
- **Stewie, 2026-12-04 offsite run.** The `dailybackup-…-w/-m/-d`
  snapshots that run planted on `z22tb` are untouched by the 0.145.3
  change to full copies.
- **Site observations on stewie (2026-11-30, read-only; not product
  defects).** `node.conf` still lists `z22tb`, which was not imported at
  the time (the node's other imported pool is `z40tb`);
  `root-backup-dailybackup2` rc=255 on 2026-11-26 was three rsync pulls
  from the unreachable guest `rocky` (ssh's exit code).
- **Pyright (not a project gate) reports optional-access findings in
  untouched code.** ruff is the gate; revisit only if Pyright becomes one.
- **ITF: unbind the journeys from the OSs (2026-11-30, user-requested
  deferred work item — plan first, on the user's cue; not started).**
  The user's words: "It's the only way we will get a true test matrix."
  Most journeys clone the storage template: j02, j03, j10, j12, and j19
  directly, j04 and j20 through the shared lab builder's default, and
  j05 hardcodes one storage guest and one compute guest. Only j11 and
  j21 take the baseline as a `--template` parameter (through
  `itf_journey_profile_placement` in `journeys/common.sh`), plus j22's
  mint leg. A "profile" fuses two axes — the OS (Debian, Ubuntu, Mint,
  Proxmox) and the role (storage node, compute node). A second binding:
  every payload step reads the installed product's `node.conf`, and only
  the storage template carries an install — the compute and ubuntu
  templates have no `current` link, no `node.conf`, and no `pv`.
  Direction: every journey takes its baseline from the one resolver
  (profile → template, base host, installed or bare); a journey that
  exercises the product gains an install stage for bare baselines (j22's
  `--bare-baseline` path is the precedent); a journey that cannot run on
  a baseline refuses instead of silently cloning the storage template;
  the run record names the baseline; the journey table in
  `developer-guide/testing.md` becomes journey × baseline.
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
- **Decisions made at the 0.145.3 lane merge (2026-12-08), for the
  record.** The quit path stops Run Now children through the Dashboard's
  cancel path, which stops each step's whole process group.
  `profile_runner`'s step reader is pub's cancel-aware one with pub2's
  launcher relay inside it. `zfshold` decides whether a snapshot is held
  by pub3's counterpart check, under pub's slow-hold resolution.
- **0.146.0 is published (2026-12-14), not yet verified on the nodes.**
  The owner's deploy order applies. Node-only proofs still open: the GUI
  volume-snapshot Mount and Unmount, the Migrate hand-off from Rewrite
  Data, the Disks action bar, and the stock-button labels.
- **Interrupt over a real ssh connection** between the two nodes is not
  proven; the suites stand in for ssh. The installer-flow decisions are in
  the 0.146.0 changelog.
- **j24 shipped-copy leg** on real guests waits for the owner's cue
  (`ITF_J24_HIDE_PEER_COPY=1`).
- **Owner decision, tests/AGENTS.md (user-owned, not edited):** proposed
  run-lock sentence: "Full runs take a machine-wide run lock; a second full
  run from any lane waits with heartbeats (`ZFSUTILITIES_RUNLOCK_WAIT=0`
  refuses)."
- **Watch for one-off flakes** (file if they recur): `test-zfshold` mock
  state directory lost in a parallel run (cause not established); the
  realized Disks dialog check's dataset-list sizing ("75px of rows in
  35px"); the alignment cairo leg; dryrun Test 32.
- **Changelog wording:** the blocksize-ladder spike entry names a past
  spike and was left as written.
- **Dependabot #15 and #17** were reimplemented in 0.146.0; they should
  self-close on main. Confirm.
