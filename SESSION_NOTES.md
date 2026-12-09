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

- **Node follow-up script for 0.145.3 (2026-12-08, uncommitted).**
  `share/maintenance/node-fixups-0.145.3` with `tests/test-node-fixups-0.145.3`
  performs the three post-deploy node tasks (`locks`, `mirror`, `log-acl`);
  the installation guide documents it ("Node follow-up tasks after activating
  0.145.3"). The script's service-line template is pinned to the guide's
  `ExecStart` line by a test, so the two cannot drift apart: change both
  together. `share/maintenance` is in the documented ShellCheck command and
  the CI lint job. The two node entries in PREEXISTING.md stay until the
  nodes have been checked after the deploy. The script has not been run on
  either node.
