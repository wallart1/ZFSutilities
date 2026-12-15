# Testing

ZFS Utilities has a two-layer test framework:

- **Bash suites** in `tests/` — test bash scripts with mock `zfs` / `zpool` overrides.
- **Python suites** in `tests/python/` — test Python modules (`backup_config.py`,
  `command_builders.py`, GUI helpers, etc.) with `unittest` and `MagicMock`.

Both layers are run automatically by `tests/run-tests`.

---

## Running Tests

```bash
# All suites (bash + Python)
tests/run-tests

# Single bash suite
tests/run-tests test-zfsretain

# Single Python suite
tests/run-tests test_backup_config

# Quiet — summary only
tests/run-tests -q

# Failures only
tests/run-tests --failures-only

# Include the *-soak timing suites (see "Soak suites" below)
tests/run-tests --with-soak

# List live per-suite test counts (--count is an alias for --list). Bash
# suites run quietly once so the counts are executed totals, not estimates;
# Python suites are counted by pytest collection, which runs no tests.
tests/run-tests --list

# Bash suites: limit parallelism (default is one below nproc, min 2)
tests/run-tests --jobs 4

# Bash suites: serial debug mode (same results, no parallelism)
tests/run-tests --jobs 1

# Show the 10 slowest bash suites at the end (N optional, default 10)
tests/run-tests --slowest 10

# Persist the full console stream to a file (overwrites any previous file)
tests/run-tests --log /tmp/zfs-run.log

# Runner usage — prints the flag list and exits without running anything
# (-h works too, anywhere in the argument list)
tests/run-tests --help
```

The `--log` option captures the harness's own console output, including
failing-suite dumps and the overall summary; it pairs with the
redirect-and-read pattern in `tests/AGENTS.md` so a truncated interactive
console never forces a full-suite rerun.

Test counts are intentionally not maintained in documentation — use
`--list` whenever a current number is needed.

The `tests/run-tests` harness detects whether a name starts with `test_` (Python) or
`test-` (bash) and routes it to the correct runner.

When an ambient X display exists, the Python batch fences itself onto a
private Xvfb (`tests/python/conftest.py` starts one for the whole run before
the pytest-xdist workers spawn, so every worker — including the one real-GTK
suite that would otherwise open the operator's display and flash its
client-leader window — inherits it; display numbers 89..80 stay clear of the
realized check's own 99..90). Headless runs (no `DISPLAY`) and environments
without `/usr/bin/Xvfb` keep the previous behavior; the fence names itself
via the `ZFSUTILITIES_TEST_DISPLAY=private` marker.

Both starters — this one and the one every realized-check child uses —
go through `tests/python/private_xvfb.py`, and a socket alone is never
trusted: the display number is claimed under a machine-global `flock` per
number, and the starter returns a display only when its own Xvfb is still
running and is the PID named in `/tmp/.X<n>-lock`. A socket-only pick let
concurrent starters adopt one server and lose it when the owner
terminated it; a mismatch now moves the starter on to the next number.
`test_alignment_realized.py` holds a five-starter probe against that race;
the probe draws on display numbers of its own (69..60), so a parallel run
cannot starve it.

Every realized check stops its server through one teardown
(`alignment_realized_check._release_display()`: SIGTERM and a wait, then
SIGKILL and a reap for a server that ignores it). `test_private_xvfb.py`
pins the teardown and that no check terminates a server on its own.

A realized check measures geometry only after the layout settles. GTK sizes
widgets on the window's frame clock (the per-window schedule for resize and
paint work), so draining pending events can return while a resize is still
queued. Under a loaded full run, a newly shown widget is then read at its
provisional size, and the check fails only there. Therefore request a frame
with `get_frame_clock().request_phase(Gdk.FrameClockPhase.PAINT)` and pump
until the allocation stops changing. Then assert the widget's own scroll
state — its adjustment fits its page — instead of a pixel count predicted
from the font height. The `_settle` helper in
`disks_dialogs_realized_check.py` shows the pattern.

### Full runs take the machine-wide run lock

A run that names no suite takes a machine-wide run lock before anything
starts. The lock lets one full run at a time use the dev host. It covers
the default run and `--list`/`--count`, which execute the bash suites.
The parallel repo lanes share the machine's cores and memory. Started
together, two full runs would each take the whole budget and can exhaust
memory and swap.

- A second full run waits for the active one and prints heartbeats. Its
  waiting lines name the lane, pid and start time of the holder. The run
  starts the moment the lock frees.
- The lock lasts exactly as long as the harness process. An interrupt, a
  crash or a reboot releases it at once, so nothing needs cleaning up.
- A run that names suites takes no lock. Iterating on one suite is never
  blocked by another lane's full run.
- The lock is separate from the itf run lock. A journey is light on the
  dev host, so neither waits for the other.

| Knob | Meaning | Default |
| --- | --- | --- |
| `ZFSUTILITIES_RUN_LOCK` | Lock file | `/tmp/zfsutilities-run-tests.lock` |
| `ZFSUTILITIES_RUNLOCK_WAIT` | Seconds to wait for the active run; `0` refuses at once | `3600` |
| `ZFSUTILITIES_RUNLOCK_HEARTBEAT` | Seconds between heartbeat lines | `30` |

A refusal is not a test failure: the harness exits 2 and no test runs. A
direct `python3 -m pytest tests/python -n N` call bypasses the harness
and takes no lock, so start full runs through `tests/run-tests`.

### Parallel bash runs and per-suite timing

Bash suites run in parallel by default (`--jobs N`; default `nproc - 1`, min 2,
leaving one core for the system). Suites are self-contained — mocked `zfs`/`zpool`,
own `mktemp` state, per-suite lock dirs — so parallel runs are safe; `--jobs 1` is
the serial debug mode and produces identical pass/fail results.

The Python batch binds `ZFSUTILITIES_LOCK_DIR` and `ZFSLOCK_DIR` to a
temporary directory too, and each pytest-xdist worker makes its own: a test
that reaches the lock manager without stubbing it takes a real dataset lock
on its fixture name, and workers sharing one directory contend on those
names under load. An explicitly exported directory is respected for
debugging, but neither binding is ever the host's real lock directory.
`test_lock_isolation.py` pins the bindings.

Each test's captured output travels with its report from the worker to the
controller, and a report of 2 GiB or more cannot make that trip: the worker
dies, the run ends red, and the message of the test that failed is lost.
The Python bootstrap (`tests/python/conftest.py`) therefore cuts every
captured-output section to its first megabyte and ends it with a line that
counts what was left out. A test that prints without end fails by itself
and its failure stays readable. `test_capture_cap.py` pins the cut and its
place ahead of the sender.

Per-suite wall time is always recorded. At the end of every run:

- `--slowest N` prints the N slowest bash suites with their durations.
- A soft budget warns (never fails) about non-soak suites that take longer
  than their budget, listed in an `Over budget` section. The budget is 5
  seconds unless the suite states its own in its header, on one line, with
  the reason beside it:

  ```bash
  # test-budget: 30s   # real child processes and a bounded stop
  ```

  State a budget only for a suite that cannot be faster (real processes,
  bounded waits). Otherwise keep the suite under the default using the
  env-overridable timing knobs (see "Soak suites" below), never by deleting
  coverage.

### Soak suites

Bash suites whose name ends in `-soak` contain randomized, time-dependent
timing-conflict coverage (for example `test-zfslockmanager-soak`). They run at
realistic timings — seconds, not milliseconds — so they are excluded from default
runs: `tests/run-tests` reports them as `SKIPPED (soak suite)` and they do not
affect the exit code. Run them on demand or nightly, either by naming the suite
explicitly (`tests/run-tests test-zfslockmanager-soak`) or with `--with-soak`.

New tests must not use real `sleep` calls to probe timing behavior — use the
env-overridable timing knobs the product exposes (for the lock manager see
[lock-manager.md](lock-manager.md#timing-knobs-environment-overrides)) and keep
genuinely time-dependent conflict scenarios in a `-soak` suite.

### Environment preflight and skips

A red suite must always mean a real problem, so `tests/run-tests` detects the
environment up front — GTK (`gi`), `pv`, `zfs`/`zpool`, root, and the
integration test pools — and compares it against the requirements declared in
`tests/requirements.manifest` (one `capability path` line per suite).

Suites whose requirements are missing are reported as
`SKIPPED (missing: <caps>)` with the reason stated, are not executed, and never
affect the exit code; when skips are the only non-passes the run still exits 0.
The first line of a normal run summarizes the detection:

```text
Environment: gi=present pv=present zfs=present root=MISSING test-pools=MISSING
```

Python suites that use GTK-dependent modules without `mock_gtk()` declare the
dependency in `tests/requirements.manifest` and guard it, so direct
`pytest tests/python/...` invocations skip identically:

- Module-level imports of GTK-dependent modules go through
  `test_support.import_or_skip_gi("<module>")` (so collection survives
  without gi), paired with `pytestmark = requires_gi` (so a mock-bound
  module already in the `sys.modules` cache cannot let tests run against
  mocks).
- GTK used only inside test bodies — `@patch` decorators on GUI modules, or
  runtime GUI imports outside a `mock_gtk()` context — is covered by
  `pytestmark = requires_gi` alone.

A consistency check in `test_gui_infrastructure.py` enforces both rules and
that the manifest matches the guarded suites. Skipped Python tests are
counted separately in the overall summary (`Python tests skipped`).

The upshot: in a bare container (no GTK/ZFS/pv) the harness runs every
environment-independent suite green and lists every skipped suite with its
reason — nothing red that is not a real regression. Unexpected skips on a
development machine are environment problems to report, never to work around.

A dev host whose sudo demands a password shows the same shape for the
root-gated surface. An unattended run cannot elevate there, so the preflight
reports `root=MISSING test-pools=MISSING`: the rootcheck suite skips its
root branch, and the payload e2e suites skip their pool scenarios with the
stated reason. These skips are designed behavior, not environment problems —
the e2e matrix's other contexts (the dev container and the `j11-payload-e2e`
journey) carry the coverage
([integrated-testing.md](integrated-testing.md#gui-payload-e2e-matrix)).
An operator can still run the pool scenarios directly under `sudo`.

### CI and dev container

One canonical test environment is defined in code and used by both CI and the
dev container. `share/dev/install-test-deps.sh` installs every system and
Python dependency the suite needs (Debian/Ubuntu); it is the single source of
truth, consumed by both of the following. Its pip half is
`requirements-dev.txt`, which names every Python package the project installs
with pip. That file includes matplotlib so the realized Performance-page check
exercises the production matplotlib renderer on CI, not just the Cairo
fallback a bare runner would select. [Dependency Graph](dependency-graph.md)
describes how the file and the installer prerequisites reach GitHub.

`.devcontainer/` builds an Ubuntu 24.04 image with all dependencies. To run
the suite in it from a repo checkout:

```bash
docker build -f .devcontainer/Dockerfile -t zfsutilities-dev .
docker run --rm --init -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/workspace" -w /workspace zfsutilities-dev xvfb-run -a bash tests/run-tests
```

Rebuild the image whenever `share/dev/install-test-deps.sh` or
`requirements-dev.txt` changes — dependencies are baked in at build time, so a
stale image keeps failing even after the fix lands in the repo (an image built
before the `python3-gi-cairo` addition fails every GUI-importing suite with
`ModuleNotFoundError`, the same failure CI hit on v0.112.0).

CI runs on that same system. Every job of `.github/workflows/tests.yml`
(`lint`, `test`, and `soak`) is pinned to GitHub's `ubuntu-24.04` runner
image, so a run judges each change on the system that wrote it. The
workflow does not use `ubuntu-latest`: that label moves to a newer image on
its own, and a run can then turn red or green with no change in the
repository. Move the three `runs-on` pins together when the dev container
moves to a newer system.

The GUI suites instantiate real GTK widgets, so the container (which has no
display) runs the suite under `xvfb-run`. `--init` gives the container a real
init process (`xvfb-run` waits on a signal from `Xvfb` and misbehaves as PID
1), and invoking the suite through `bash` keeps the command identical on any
volume/filesystem. `PYTHONDONTWRITEBYTECODE=1` keeps the run from leaving
root-owned `__pycache__` directories throughout the user-owned checkout.
Inside the container the run is
green; the only skips are the soak suite (excluded from default runs), the
integration suite (no test pools in a container), and the payload e2e
suites' pool-touching scenarios (see below). A few individual tests that
inject failures through filesystem permissions also skip themselves when the
suite runs as root (the container does), since root ignores mode bits.

The GUI payload e2e suites (`tests/python/test_offsite_e2e.py`,
`tests/python/test_backup_payload_e2e.py`) exercise the real payload
builders and the real BackupRunner against real pools; their scenario
levels and contexts are documented in the integrated-testing guide's
"GUI payload e2e matrix" section. For the read-only layer (dry-run
payloads plus the runner mechanics), run them in the dev container with
the ZFS control device passed through — `share/dev/run-e2e-container`
wraps exactly that (unprivileged `--device /dev/zfs` run; every
dataset-mutating ioctl needs `CAP_SYS_ADMIN`, so mutating scenarios
self-skip and the script verifies the host pool set is unchanged). The
full matrix runs in the ITF guest via the `j11-payload-e2e` journey.

The `lock-` scenarios cover a Run Now step that meets a dataset lock
conflict. `lock-conflict-held-prompt` and `lock-conflict-unattended` send
a real backup payload at a lock held by a background holder
(`e2e_support.LockBlocker`); their pool-free twins `lock-menu-held-prompt`
and `lock-menu-unanswered` drive the lock manager's menu alone and run in
every context. All four run on the launch shape Run Now gives a step
(`e2e_support.AttachedRun`: the prompt protocol, the question bound, the
unattended marker, a short headless lock wait) through the pty executor,
whichever executor the front end supplies — the tab runner is not this
family's production engine. Payload text opens with `source ~/bashinit`,
so on a host with several checkouts the helper library is whichever one
the home-folder link names.

A scenario that asserts on a `log_verb` line (a VERB line the product keeps
off the terminal by default) runs its step with `msg_level="VERB"`; the
harness exports `ZFSUTILITIES_MSG_LEVEL` for that step alone, the way an
operator would. Every other scenario runs with the product's default level,
so its output shows what an operator sees.

The pytest front ends run their payloads hermetically: each test pins
`ZFSCONFIG_PATH` at a harness-owned config (the three test pools, the
product's default retention buckets, and no checkagainst rows covering
the test pools) and `ZFSUTILITIES_RUN_NEXTSNAP_PREFIX` at a per-test
state directory. Scenario outcomes therefore never depend on the
operator GUI's live config or on leftover run-level state — the same
premise the ITF guest's fresh-install config provides, which is why the
standalone guest driver (`tests/integrated/e2e/payload-e2e-driver.py`)
needs no pinning of its own.

`.github/workflows/tests.yml` runs on every push and pull request: a lint
job (`ruff check .`, `ruff format --check .`, and the ShellCheck command of
the coding policies), then the test job — install dependencies, run the
suite under `xvfb-run -a`, then run the documentation-integrity suite. A
scheduled nightly job runs `tests/run-tests --with-soak`.

---

## Bash Test Suites

| Suite | What it covers |
|-------|----------------|
| `test-archive-vm` | `archive-vm` retire-snapshot selection, two-node target/LUN resolution encoding (separate ssh argv entries, since IQNs contain colons), and invocation (single-node, two-node, and invoked-on-storage with the transfer running locally — no compute bounce); the shared transfer library's copy path (thin `create -V` at 1M, snapshot-device copy with in-flight source hashing and a separate destination read-back verify, `@archive` snapshot, snapdev expose/revert), the encrypted raw path, hash-mismatch and in-flight source-hash-failure aborts with parent-chain rollback, the in-flight hash read pattern (source hashed from the stream, never re-read as a file; the only file-argument hash names the destination), the base64 config-content handoff to the storage-side payload, rate limiting (paced copy via the `pace_stream.py` pacer and `dd conv=sparse`, a single paced destination read-back with the source device read exactly once, the paced raw send/receive running through a standalone pacer segment paced-only and with the progress display, unlimited runs keeping the unpaced dd pipeline, prompt save/forward via `transfer_rate_limit`), re-run idempotency (`@archive`-snapshot skip, interrupted-leftover destroy-and-redo, payload completion probe), the refusal to run unlimited when a rate is set but the pacer cannot be resolved, a static no-`receive -o volblocksize` guard, and Step-4 removal (the `ssh -t` + input-hold + `--skip-rescan` delegation argv, single-rescan behavior, and the outcome-verified failure gates: a declined remote confirm exits 0 yet keeps the Proxmox config, fails the run, and prints no success summary — as does a failed remote or `zfsdelfs` destroy), and the progress display (no `pv` stage when headless; a forced display arming `pv` as its own pipeline segment in the paced copy, unlimited copy, read-back verify, and raw send paths with the byte total from the parsable `volsize` or the send dry-run; the display mode reaching the storage-side payload both locally and in the ssh argv); the suite's `python3` stub enforces `pace_stream.py`'s real CLI (`<rate> [--] [file]` only — a pipeline that splices the next stage's words onto the pacer fails the run, as in production) |
| `test-archive-engine` | `archive-engine.sh` progress display options (`archive_pv_args`): off with no display mode, an unrecognized mode, or `pv` absent; `tty` vs `force` flag sets; `-s` armed only when the total is known; display flags only, never a rate limit; the transfer rate prompt (`archive_ask_rate`): Enter takes the saved rate, `none` and `unlimited` (any case) run unlimited and `none` clears the saved rate, a typed rate is saved as typed while a case change is not a save, an invalid answer and a failed read or save return 1; `archive_destroy_leftover`: a leftover destroyed on the first try, a busy dataset that clears within the wait, one that never clears fails naming the diagnosis action, any other refusal fails at once with the ZFS text, and a refusal still fails at once when the text cannot be kept |
| `test-attach-vm-disk` | `attach-vm-disk` zvol-path parsing and validation; node-aware zvol validation (two-node compute-host SSH round trip, storage-host delegation, single-node local check); single-node attach reaching the config write — the disk line is built and appended to the stub VM config, key auto-detect picking the next free slot |
| `test-backup-settings` | `backup-settings` pool-resident settings backups: the settings set written to every online pool (two-node: the configured pools; single-node: every online pool), dataset creation on first use, offline-pool skip (a `DEBUG` line: off the terminal by default, kept in the session log, shown under a `DEBUG` gate), the pool write independent of `cp` attribute preservation (including a pool that refuses ACL preservation), a failed pool copy naming the tool's own error and skipping only that pool, timestamps optional, file modes exact under a restrictive umask, the `--list` contract (rows newest first, online pools only, refused together with `--restore`), retention from the config and from the environment override, pruning of entries older than the retention (whole timestamp names only), restore (the current settings staged aside first, profile merge, malformed and unknown timestamps refused before anything is touched, an empty backup refused), optional files with their modes preserved, unusable profile names skipped, same-second refresh in place, the sweep of a stale staging directory, the pool-resident dataset access on a faithful mount-table mock (a dataset unmounted at runtime mounted for the run and unmounted after, one mounted at runtime left alone, a leftover directory never taking the backup, a path that leads elsewhere refused, a refused mount reported with the tool's error text, a locked dataset skipped naming the holder, a mount beneath the dataset keeping it mounted, the EXIT-trap backstop armed once across a remount, `--list` and `--restore` reaching an unmounted dataset without ever creating one), the open's refusals (no dataset opened without the lock manager, an unverifiable lock, a refused dataset creation, a `legacy`, `none`, or unset mountpoint, and a silent `findmnt` — each reported with one message and each releasing its lock), the close's outcomes (a failed unmount keeps the dataset mounted and frees the lock; zfs answering "not currently mounted" is the goal state), and a run that fails closed when the lock manager cannot start; each failed step of the file installer (copy, mode, install) names the tool's own error, and the temporary-mount unmount note is a `VERB` line |
| `test-bashinit` | `bashinit` helpers: `log_msg` survives a `cd` after relative-path invocation; session-log selection when the log file is writable vs unwritable; daily log maintenance (once-a-day stamp, `ZFSUTILITIES_DISABLE_MIGRATION` and `ZFSUTILITIES_LOG_INHERIT` gates, strict-mode unset log dir, missing helper leaves no stamp and logs no `WARN`, failing helper stays non-fatal); `append_exit_trap` handlers run only in the arming shell and never fire in a killed subshell; input-hold marker emission and uuid reuse for `ask_yn`/`ask_line`; `input_hold_env_prefix` expansion for `ssh -t` delegation; a held question's two rules under the input-hold protocol — a time limit that releases it as `unanswered` and marks the run unattended (later questions of that run are not asked), and a closed answer channel that ends the job with exit 9 while a typed end-of-file is an empty answer; a bound that is not a positive whole number leaves the question waiting; `stdin_is_interactive` (a terminal on stdin and no unattended marker) |
| `test-check-prerequisites` | `check-prerequisites` tool version checks (mkdocs major-version gating, the required matplotlib module check with its python3-matplotlib remediation row); the `--list-prerequisites` mode (listing grammar and line counts with and without `--two-node`, no host tool consulted besides dpkg — the kernel-headers package carries the architecture dpkg names and the listing refuses when it cannot — a remediation row without dpkg shows a placeholder rather than a guessed architecture, no root needed, the other modes still requiring root, the `--list-failures` conflict, the help text) |
| `test-check-vm-disk-paths` | `check-vm-disk-paths` compute-host iSCSI fence: reference gathering, healthy tick, missing-path detection (exit 1, report-only), and the `--recover` flow — local rescan fixes, storage-host reconcile over ssh, identity conflicts reported only |
| `test-cleanup-zfsutilities-legacy` | `cleanup-zfsutilities-legacy` prompt, `--yes`, `--dry-run`, and non-symlink guards |
| `test-clone-vm` | `clone-vm` storage heredoc bootstrap and lock sourcing |
| `test-deploy-version` | Root-level script selection, exclusions, retention-policy file filtering, critical-script validation (the real `validate_critical_scripts` run against the list read from the script, `zfsauditholds` among them), no production wiring, and VERSION-file casing; shared upgrade-lib units (deploy-conf resolution modern/legacy, group lines, ssh control-path template, node-conf resolution modern-first with node-lib back-compat); real script execution through the non-root hatch against an ssh/rsync shim (modern and legacy deploy confs, shared ControlPath socket, MANIFEST.sha256 write/verify, mkdocs-build-failure FATAL exiting cleanly through `bin/bashfatal`) |
| `test-detach-vm-disk` | `detach-vm-disk` iSCSI manifest removal |
| `test-enroll-efi-keys-vm` | `enroll-efi-keys-vm` EFI-disk and iSCSI by-path parsing for Secure Boot enrollment |
| `test-enroll-iscsi-pool` | `enroll-iscsi-pool` POOL_TARGET insertion (multi-line/single-line/no declaration), idempotence, peer-first ordering, storage-host gating, dry-run, single-node no-op |
| `test-enroll-proxmox-pool` | `enroll-proxmox-pool` storage-ID derivation/validation, pvesm-status parsing, single-node zfspool path (dataset creation, idempotence, missing-pvesm guard), two-node iscsi path (compute-host SSH delegation, iSCSI-enrollment prerequisite), dry-run |
| `test-export-iscsi-state` | `export-iscsi-state` pool-resident iSCSI state map: newest-map resolution across online pools, degraded-state refusal with manifest/map fallbacks, `--check` drift reporting, the read-only `--print-map` dump (newest-wins, no targetcli dependency, mutual exclusion with `--check`), and the pool-resident dataset access on a faithful mount-table mock — a dataset unmounted at runtime mounted for the run and unmounted after, one mounted at runtime left alone, a leftover directory at an unmounted dataset's path never taking the map, a path that leads elsewhere refused, a refused mount reported with zfs's error text, a locked dataset skipped with the holder named, a mount beneath the dataset keeping it mounted, a run that fails closed when the lock manager cannot start, and a failed install reported with cp's error text |
| `test-ensure-restored-vm-iscsi` | `ensure-restored-vm-iscsi` parsing: zvol basename/pool extraction, by-path LUN extraction, VM-config LUN lookup, EFI disk detection by size, fallback LUN assignment when zvol disk numbers do not match config slots, and storage-side script forwarding; `run_on_storage` forwards through `node_ssh_bash_s` with the ssh options and the payload's arguments intact |
| `test-findoffsitepool` | `findoffsitepool` online-candidate selection |
| `test-installer-checks` | Installer prerequisite checks and desktop-launcher helper functions |
| `test-installer-flows` | Execution harness for the installers' interactive flows: `install-single-node` and `install-two-node` run end to end as a non-root user (a mirror tree redirects `script_dir` at stub `check-prerequisites`/`deploy-version`/`switch-version`/`setup-iscsi-targets` while `lib/` and `share/` stay the repository copies; ssh/scp/systemctl/sudo/targetcli/findmnt/hostname/mkdocs are recorded shell functions; answers are piped on stdin; the retention helper runs for real against a fixture config). Covers fresh installs (config generation and template substitution, deploy/activate, systemd drop-ins, encrypted-luns conf, node.conf copy to the compute host, PVE rescan patch applied/skipped), keep-existing-config paths (regression fence for the lowercase-host refresh that used to die at the storage-host check), mode switches declined/accepted, storage-host and SSH-prerequisite fatals, legacy conf notices, partial-uninstall remnants, obsolete systemd-artifact removal, and input validation (empty compute host, non-numeric LUN count, zero pools) |
| `test-installer-retention` | Installer default retention profile initialization and preservation of existing user profiles |
| `test-installer-structure` | Installer layout structural checks (F-002 guard: `bin/` scripts must resolve every library they load from the shipped repository layout — installer-lib path resolution, `bin/`→`lib/` file existence) |
| `test-iscsi-add-encrypted-luns` | Encrypted-LUN config path resolution (modern + legacy fallback), target-scoped LUN-index lookup, and conditional persistence (save only when a backstore was added) |
| `test-iscsi-fresh-install-guards` | Structural guards for the defects a fresh two-node install hits on its first VM-disk operation: safe-iscsi-save exit status checked by every persisting caller (F-016), expected-backstores manifest grown even when absent — the fresh-install state (F-016b), and fresh-TPG initiator access (ACL enablement, F-017) |
| `test-iscsi-recover-encrypted-luns` | Post-key-load encrypted-LUN recovery: recorded LUN indexes scoped to the configured target (orphan-target indexes ignored), refusal to auto-assign, idempotency, and persistence/rescan triggers |
| `test-iscsi-restore-luns` | `iscsi-restore-luns` idempotent full restore from `saveconfig.json`: backstores, TPG LUN mappings at their recorded indexes, ACL nodes, and ACL MappedLUN grants (including non-identity mappings); a second run with everything present creates nothing; an unavailable device is skipped with a WARN; the `safe-iscsi-save` refusal passes through (WARN, rescan still runs, rc 1); a concurrent LIO mutator is refused by name with zero mutations |
| `test-itf-base-guard` | itf `lib/base-lib.sh`: the confinement guard every base-host access passes through — allow-listed commands only, no escape hatches |
| `test-itf-config` | itf `lib/config-lib.sh`: site-configuration loading and fail-closed validation |
| `test-itf-driver` | itf driver dispatch under strict mode: subcommand routing, journey validation and registration, `--rerun` preparation, `itf status` (its list of waiting runs ordered by arrival), run-lock serialization — holder record, wait/heartbeat/refuse, passed-lock status check with `/proc` fallback and token-boundary `itf` matching — lock-timeline diagnostics (`lockprobe-lib.sh`: held/free snapshots, anomaly counting, sampler running without fd 9 and leaving no orphan `sleep` on stop or restart, `INTERVAL=0.0`, octal `MAX`), and the acquire-time orphan fence over interrupted runs' guests (rerun exemptions, fail-closed base checks, no base contact on the healthy path) |
| `test-itf-lab-stages` | itf lab-layer builders in `journeys/common.sh` + `lib/vmos-lib.sh`: the shared test-pools stage, the single-node lab (`--template` and `--base` need a value), the profile-placement resolver (template, base host, and product per profile; an unknown profile is refused by name), the VM-OS image build/dump/self-verify orchestration, the agent-channel workload helpers and stall-gap parser, the reboot stage with DHCP address rediscovery, and the LUKS keystore helpers — including that the passphrase only ever travels via stdin and the encrypted lab tail stays off without its flag |
| `test-itf-report` | itf `lib/report-lib.sh`: progressive PASS/FAIL/SKIP run reports and run-state derivation |
| `test-itf-ssh` | itf `lib/ssh-lib.sh`: the dev-side HTTP preseed server lifecycle — a silently dead server would turn an unattended guest install into an interactive hang |
| `test-itf-survey-journey` | j22 function-survey library (`tests/integrated/journeys/survey-lib.sh`): selection, archiving, replay, and `--rerun` list reuse; CLI item verdicts (profile feeds, expected rcs, assert patterns, compute routing) and placeholder resolution; the wrap-up residue gate; the guest clock-control helpers and guest address discovery (the site's P2P pair never wins the pick); world staging (thin dispatches the playground, busy and unknown variants are refused, lived-in runs the plan, clock walk, and verification); config rows and the site-adapted daily-backup pair per lab shape; the bespoke recipes' verdicts (the real-pool `backup-settings` leg among them; the `zfssend` and `zfsrestore` recipes' snapshot-set verdicts, green and red); the world checkpoint, restore, and deterministic restage; and the stage-F full-function legs, run only for the commands the draw selected; stage I hands every CLI item the response profile its archive drew (an empty `page` column keeps its place), the `zfssend` recipe clears an earlier item's nextsnap file first, and that recipe passes a busy world's holder-named lock refusal only |
| `test-itf-template` | itf `lib/template-lib.sh`: post-install baseline templates — stamp, name resolution, clone, freshness |
| `test-itf-watch` | itf `watch` target resolution (`itf_watch_resolve` on top of run state) |
| `test-list-vm-disks` | `list-vm-disks` VM disk maps: configs, LUN/host-device maps, running VMs, guest-agent queries, table rendering; the two-node report and the VM-record parser under the script's own strict mode (a LUN with an empty Clone column, short records) |
| `test-lock-coverage` | Static checks that locked scripts source zfslockmanager, initialize it, and acquire locks |
| `test-logging` | `log_msg` writes all messages to the session log file and ignores `msg_level`; unset `ZFSUTILITIES_LOG_FILE` handling; the message-level gate (below the gate hidden, an invalid value gates nothing, the session log unaffected); `with_msg_level`, `log_verb`, and `log_debug` (off the terminal by default yet logged; an explicit gate wins); `ask_yn`, `warn`, and `die` helpers |
| `test-migration` | One-time migration of config/history/profiles/system files with legacy symlinks |
| `test-module-dependencies` | Static analysis: root-level bash modules source the modules whose functions they call; no stale legacy directory literals anywhere in the script set — `*.sh`/`*.py` plus the extensionless `bin/` scripts, `tests/test-*` suites, and harness runners (fixture data excluded) |
| `test-move-vm-disk` | `move-vm-disk` helper functions: disk-key parsing, manifest add/remove, validation helpers, state round-trip, heredoc bootstrap |
| `test-new-vm-disk` | `new-vm-disk` EFI disk-line building with `ms-cert` gating |
| `test-node-fixups-0.145.3` | `share/maintenance/node-fixups-0.145.3`, the node tasks that follow the 0.145.3 deploy, run as a subprocess with stand-ins on PATH for `systemctl`, `systemd-analyze`, `setfacl`, `ps` and `getfacl`: the command line (usage, an unknown option, an unknown task, the root gate for an applying run, the terminal the confirmation needs); the locks task (a dry run names only the processes whose job is gone and reports a live holder agent as left alone, a leftover process is really ended, the lock cleanup runs when a lock is held and a failed cleanup fails the run); the mirror task (an absent unit, a unit that already matches the guide, a dry run, the rewrite with the installed node and reader and the installed Description kept, the backup, a unit that cannot be read with certainty, and the restore after a failed verify, a failed start and a result other than success); the log-acl task (the inherited entry and the entries on files are named and removed, the entry on a directory stays, other accounts are never named, a missing or malformed account is refused); and a pin that the service line the script writes is the installation guide's, word for word; the lvm-filter task (a root filesystem that is not on a logical volume is nothing to do, a dry run names the groups and devices the candidate filter would hide, states that the candidate is proven with LVM (and stays silent about that when a proof fails) and names the images it would rebuild, applying rewrites the setting and refreshes every image, a file without the setting gets its line in the devices section, and the refusals — a filter set twice, a hidden group that is active, a filtered scan that lists more than the root's devices, a root group left partial, a duplicate-group warning that remains, a root volume whose devices the kernel does not list, a root disk named in the order the kernel finds the disks, an NVMe name beside a second controller — each leave the file as it is; a file LVM refuses, a failed rebuild and an image that was not refreshed each restore the previous file) with stand-ins for `findmnt`, `lvs`, `pvs`, `vgs`, `lvmconfig`, `update-initramfs` and `unmkinitramfs`, the kernel's device list modelled in a temporary sysfs tree (a root volume inside a thin pool is followed to the pool's devices); a hidden group that carries the root's own name is left to the proofs, since its volumes could not be told from the root's |
| `test-node-lib` | node-lib helpers: config loading, `find_zfsutility_script` search paths, remote script resolution, `on_storage`/`on_compute` transports (local subshell with inherited functions and args vs ssh with the `transfer_rate_limit` prefix), JSON-config readers/writers, MAC generation; `node_ssh_bash_s` ships a here-document tagged and refuses any other command line; a run shipped from a subshell is left alone once seen back, a hangup of the script still stops it, and a killed local ssh client stops the run at once |
| `test-no-debug-hooks` | Static guard: no shipped `bin/` or `lib/` script enables the `bashdebug` traps or xtrace (`setx`); both modules remain available for manual interactive use |
| `test-paths` | `paths.sh` defaults, composed paths, legacy paths, and environment overrides |
| `test-property-manifest-lib` | `lib/property-manifest-lib.sh` capture half: manifest dataset derivation and lifecycle, property capture with the exclusion set, `%2F` file naming, atomic writes with the sha256 header, generation-snapshot idempotence, mount/unmount trap hygiene (including `propmanifest_finish` unmount-failure WARN, the unmount still attempted and announced when the error text cannot be kept, already-unmounted quiet handling, and lock-refusal WARN naming the conflict holder), and the file sweep that removes manifest files whose generation snapshot is gone (dry-run, a failed listing, an unmountable store, a refused removal) |
| `test-proxmox-required-guards` | Proxmox scripts fail fast when `qm`/`pct` are absent |
| `test-remove-vm` | `remove-vm` VMID validation, config-referenced/orphan/reassigned zvol classification, `--cleanup-orphans`, and user confirmation; the storage payloads ship through `node_ssh_bash_s` (the ssh stand-in reads the run tag and `bash -s` as one word behind the ssh options) |
| `test-remove-vm-disk` | `remove-vm-disk` storage-side teardown (LUN, backstore, expected-backstores manifest, encrypted-LUNs config) against a state-mutating targetcli mock; destroy routed through `zfsdelfs autoproceed='Y'` with the mock `zfs destroy` refusing child-snapshot datasets (real-ZFS semantics); decline-exits-0 with no teardown; rerun after the LUN is already gone; and the compute-host wrapper's `ssh -t` + input-hold + `--skip-rescan` delegation and rescan-even-on-failure |
| `test-rename-vm-disk` | `rename-vm-disk` VM-config reference discovery (single- and two-node) |
| `test-reconcile-iscsi-state` | `reconcile-iscsi-state` map-driven LUN reconcile: backstore rebuild at the recorded LUNs, per-item refusal of identity conflicts, manifest/saveconfig/pool-map refresh, and the compute-host rescan |
| `test-repair-iscsi-luns` | `repair-iscsi-luns` backstore/target parsing and zvol discovery |
| `test-repair-vm-disk-refs` | `repair-vm-disk-refs` compute-host VM-config repair: the identity chain (config slot → map backstore → live slot), by-path rewrite with options preserved byte-for-byte, per-item refusals with evidence (no map entry, cross-VM backstore, not exported live, running/unknown VM, two refs to one backstore), map sanity gates (host/IQN-prefix/storage-IP), dry-run, the two-round-trip storage-host fetch, and post-apply device verification with rescan |
| `test-repair-vm-disk-sizes` | `repair-vm-disk-sizes` size byte-to-human conversion, by-path/storage-ref size resolution, config line repair, dry-run |
| `test-rootcheck` | `rootcheck` guard terminates the process (exit 1) when not root and returns cleanly when root — each branch skipped when the suite runs as the other uid |
| `test-rsync-dailybackup` | `rsync-dailybackup` site-specific rsync helper: job execution with exclude patterns, malformed-job skip, node-config resolution (FHS conf first, legacy fallback), missing-config non-fatal, the lowercase host pair resolved in both node modes |
| `test-rsync-paced-rsh` | `lib/rsync-paced-rsh`, rsync's remote shell with the pacer spliced into both directions: usage errors and a missing pacer exit 2 before any byte moves, the transport's exit status becomes the helper's own, rsync reports a failing remote shell as rc 255, the local transport lands byte-identical copies (including a destination with spaces and parentheses, which a bare exec would miss), a few bytes at `1K` finish at once, a paced copy takes at least as long as its cap allows, and no pacer process outlives the rsync that started it; transfer checks drive the real rsync through the helper's local transport and skip when rsync is absent |
| `test-rescan-storage` | `rescan-storage` low-device-count warning against the optional `EXPECTED_ISCSI_DEVICES` minimum (set/empty/non-numeric/zero) |
| `test-restart-iscsi-services` | VM running-state detection before iSCSI target restart and main() helper invocation |
| `test-run-tests-preflight` | Harness self-test: run-tests environment preflight, manifest requirement skips, soak-suite gating, the pytest exit-5 rule, and the full-run lock (a free lock taken, a refusal that names the holder, the wait bound with non-multiple step clamping, leading-zero inputs, fd 9 closed on refusal/timeout, missing `flock` refusal, a wait that ends in a start, the lock released although a suite left a child behind, named runs unfenced) |
| `test-sever-vm-clone` | `sever-vm-clone` severance cycle on a file-backed mock ZFS: argument/qm guards, two-phase cutover with pre/post GUID verifies, origin gates (phase 1 refuses a staged copy that is still a clone with nothing destroyed; post-swap backstop fails a still-clone swap), phase-1 engine failure (the parent reaches its rc handler: resume guidance prints, nothing destructive ran, no scratch results file leaks), children-first snapshot sweep (the mock `zfs destroy` refuses datasets with child snapshots), holds lifecycle, name-preserving swap, `--continue` recovery from each crash phase, `--rollback` (impossible after origin destroy), holding-pool mode with space-feasibility gates, two-node storage-entry delegation; the mock `zfs send` enforces argv fidelity (no `-i`/`-I`/`-t` inside option clusters); the storage payloads ship through `node_ssh_bash_s` (the ssh stand-in reads the run tag and `bash -s` as one word behind the ssh options) |
| `test-safe-iscsi-save` | Degraded-config guard for iSCSI saveconfig and encrypted-backstore boot-config stripping |
| `test-setup-iscsi-targets` | `setup-iscsi-targets` initial target setup plus the post-restore detection signature (evidence printed) and the reconcile offer — declined leaves the system untouched, accepted runs the reconcile; a fresh install still detects clean |
| `test-snapshot-names` | Static checks pinning every snapshot-name producer to the canonical UTC helper, plus a cross-implementation consistency matrix against the Python `snapshot_naming` module |
| `test-startdocserver` | Server health checks, PID discovery, CWD mismatch, restart logic, static-site refresh on start |
| `test-strict-mode` | Static guard: the migrated orchestrators keep `set -euo pipefail` (new strict-mode scripts register here); every read of a `ZFSUTILITIES_*` or `ZFSLOCK_*` environment variable that no bash file assigns carries a default; every indexed read of an array a bash file fills with `read -a` carries one too |
| `test-switch-version` | Version switching, production wiring, prior-version uninstall, rollback, `--uninstall`, `--list`, and obsolete systemd artifact cleanup — including the iSCSI fence-unit gate (single-node skip, fresh two-node compute deploy with no node config yet) |
| `test-test-lib` | Harness assertion helpers: pass/fail/skip counter semantics and golden assertions; per-PID `/tmp` artifact lifecycle (green suites remove log, state dir and
its lock file, failed suites retain only the log, exit status survives the cleanup trap); the source-time sweep of mock state dirs, which reads liveness from the lock a suite
holds and never from the pid (a live suite's directory survives a sweep whose pid probe says it is gone; a signal-killed suite's directory, lock and empty log are reaped by
the next source; a lockless directory goes only after an idle hour; a suite starts with an empty directory; a name another process holds gets a private one; a subshell that
re-sources keeps the directory; sourcing under `set -euo pipefail` tolerates live locks); the `zfs` mock's dataset-listing semantics (root filtering, unknown-root failure, the existence-model and receive-record root proofs, destroy
purging receive records, flat unrooted listings); `test_summary` fails a suite whose defined `test_*` function never ran, and one where a started test ends without a verdict
(abandoned mid-test, also as the last test); the mock `log_msg` stamps each line with a real date |
| `test-unarchive-vm` | `unarchive-vm` `--new-vmid` rewriting, UUID regeneration, conflict handling; METHOD-branching restores (copy reblock via sidecar volblocksize vs raw/legacy plain receive), sidecar policy (missing `.disk_info` fatal, missing volblocksize sidecar warn for raw / fatal for copy), unknown-method rejection; rate-limited restore copy (pacer pacing, dd conv=sparse, a single paced destination read-back with the source device read exactly once) and the paced raw restore running through a standalone pacer segment, paced-only and with the progress display (the `python3` stub enforces `pace_stream.py`'s real CLI, as in `test-archive-vm`), in-flight source-hash coverage (hash read pattern, source-hash-failure abort with rollback); re-run idempotency (`RESTORED_AS` marker skip, unmarked-destination confirm/decline gates, completed-run clean exit); two-node restore staging (bash-format node conf, both hosts on the stub hostname so payloads take the local branches, ssh/targetcli mocks): Step-2 pool→target mapping via `pool_to_target` across two mapped pools and Step-3 by-path disk-line LUN rewrites; static payload-routing checks (on_storage/on_compute, no compute bounce); and the progress display (no `pv` stage when headless; a forced display arming `pv` in the restore copy, read-back verify, and raw restore paths; the display mode reaching the two-node restore payload) |
| `test-uninstall-some-versions` | Bulk version uninstall from an explicit list file |
| `test-uninstall-version` | Single-version uninstall prompting with `-y`/`--yes` |
| `test-uninstall-zfsutilities` | Full uninstall: preserve-by-default, `--purge`, `--dry-run`, the interactive menu, restartability, and the peer leg of `--all-nodes` against a stand-in peer that runs the remote commands on the test host with its `/var/tmp` mapped to a test directory: the run starts detached in a session of its own and is followed once through its log and status file (`--yes` and `--purge` passed on), a failed run is reported with its log and keeps its directory, a command that cannot start still ends in a status file, three lost looks or an exhausted wait end the follow while the run goes on, stopping the follower with TERM leaves the run to finish, a peer with no deployed uninstaller runs a shipped copy (with a control that the old `bash -s` shape stops at its first line under `set -u`), a missing file of the copy refuses before any ssh, the peer commands are plain POSIX shell with round-tripping quoting, and a dry run makes no ssh call |
| `test-upgrade-zfsutilities` | `upgrade-zfsutilities` end-to-end against a file:// fake GitHub (release tarballs, latest.json) with transport-only ssh/rsync shims that re-execute the real piped library against per-host fake version bases: up-to-date/no-op paths, both consent declines, happy paths clean and with local changes (modification listing, unified diffs, per-host salvage, combined diff), manifest baseline and tarball fallback, untagged no-diff and unverifiable-host consent flow, ssh-failure abort, multi-host deploy groups, and modern node.conf target enumeration with no deploy.conf; switch-version is asserted never executed |
| `test-validate-guestfs-probe` | `share/dev/validate-guestfs-probe.sh` execution harness: the `--self-check` probe chain (scripted qm runner, no host/root/zfs) passes against the repository python tree — fencing the validator against drift in the `alignment_guestfs` probe internals it consumes — plus `-h` usage (including the live-verdict wording: non-zero exit with reasons when any source comes back empty) and the non-root refusal of a bare run; the root+zfs live path itself is fenced end to end by the itf j06-guest-probe-validator journey |
| `test-vm-disk-two-node-gate` | Structural checks on the Proxmox (`qm`) gate of the vm-disk family: two-node storage-role exemption, `qm` still demanded elsewhere, `my_host` assigned once before the gate, storage delegation present |
| `test-zfs-diagnose-busy` | Diagnostic output from `zfs-diagnose-busy` — busy dataset causes (including a loop device on a volume or its snapshot) and the interactive remedy ladder (including loop-device unmount and detach, per-loop failure isolation, `losetup -d` failure, a refused unmount and a failed detach each naming the tool's own error, unmounted loop detach, and real `busy_loop_mounts` matching btrfs subvolume, space-bearing, and sibling-prefix paths) |
| `test-zfs-send-receive-dryrun` | Dry-run logging, `autoproceed` gating only the dataset-list confirmation before flipping to `Y`, space checks, resume-token helpers (including non-existent destination), clone messages, the pacer stage in headless rate-
limited mode, full-copy lock hand-off, two-step and single-stream full transfers chosen by `dointermediates`, snapshotless sources in dry-run (planned as full copy without prompting) and non-dry-run modes, pool-root full-copy fallback; the rollback and resume-token gates
are wired to `stdin_is_interactive` (no bare terminal test) |
| `integration/test-zfs-send-receive-pools` | Real-pool integration tests for `zfs-send-receive`: full copy with/without intermediates, incremental with/without intermediates,
rollback, resume token, space-check skip, clone copy. Requires root and the local test pools described below. |
| `test-zfsaddisk` | `zfsaddisk` argument validation (no arguments, empty or garbage VMID, non-numeric disk number, empty storage name, non-numeric size — each refused before any `qm` call) and the constructed explicit-slot `qm set` command through a stubbed transport |
| `test-zfsbuildfsarray` | Dataset array building with includes/excludes/depth/sorting |
| `test-zfscheckagainst` | `zfscheckagainst` snapshot verification against backup/offsite counterparts (online, hold-tag, and absent-counterpart paths); once-per-run logging of the no-entry warning and the all-absent verdict; the derived manifest-store row's rc-4 verdict (`expect_absent` rows log absence and rc-4 verdicts at `VERB` only, while genuine absences keep `INFO`); the print-once markers land under the run dir (never `/tmp`), and a marker planted in `/tmp` cannot silence the WARN or the table; the marker key is the caller's PID and process start time, and a marker left under a bare PID cannot silence a later run's WARN |
| `test-zfscheckrunningvms` | `zfscheckrunningvms` exit codes when `qm`/`pct` are missing |
| `test-zfscleanup` | Pool selection: config pools, explicit argument, fallback to online pools, offline skip; releaseholds tag defaults; a strict-mode caller survives an unset tag array |
| `test-zfscommsnap` | Common snapshot detection by GUID, most-recent/oldest modes |
| `test-zfsconfig` | `zfsconfig` pool-entry emission (string, dict, and mixed forms), `zfsconfig_get_checkagainst` (nested merge precedence, active flags, flat-list fallback, and `expect_absent` 4th-field emission surviving user shadowing), and retention policy resolution |
| `test-zfsdailybackup` | `zfsdailybackup` pull/push failure WARN-and-continue and dry-run logging; node.conf resolution (the FHS conf preferred over the legacy paths; the two-node host pair resolves at the pull banner) |
| `test-zfsauditholds` | `zfsauditholds` counterpart mapping (literal, reverse, nested, `<offsite>` expansion), deletion preflight/release/cleanup (online counterpart release, offline refusal when checkagainst is bypassed, checkagainst-verified offline allow + online cleanup, `$allow_offline_counterpart` override, locked counterpart refusal naming the holder via `zfslock_conflict_holder`, destroy-failure lock cleanup, release-failure WARN naming the command's own error + unlock, strict-mode caller with glob hold tags), and `audit_offsite_holds` / CLI (clean state, missing holds, stale holds incl. absent counterpart / GUID mismatch / self-hold, offline pools skipped, unconfigured online pools via GUID, `--dry-run`, `--fix --yes`, interactive confirmation, pool scope filter, unknown CLI option `rc=8`, repair-failure reporting naming the command's own error + unlock) |
| `test-zfsdelallholds` | Selective hold release by tag patterns |
| `test-zfsdelallsnaps` | Return-code behavior and lock acquisition around snapshot deletion |
| `test-zfsdelfs` | iSCSI teardown/rebuild manifest cleanup for `zfsdelfs` |
| `test-zfsdelsnap` | Snapshot deletion safety checks, hold release, `zfscheckagainst` dependency sourcing, user-hold blocking (including mixed user + `offsite-*` holds touching neither local nor counterpart holds), online counterpart hold release after destroy, checkagainst-verified offline counterpart allow with `INFO` reconciliation note, bypassed-checkagainst offline counterpart refusal (`rc=6`) and override (`$allow_offline_counterpart='Y'` / `$5='allowoffline'`), locked counterpart refusal, destroy-failure counterpart hold preservation; `_delsnap_preview_gate` (the read-only dry-run mirror of the gates): checkagainst rc matrix incl. exit-8 subshell containment and context folding, minimum-age keep and unknown-age fall-through, holds held/remaining/releasable classification (incl. offline receipt after checkagainst rc 0), clone dependents; a strict-mode caller (`set -u`) gets the function's own defaults — an unset hold-tag list defaults to `offsite-*` and a missing minimum age is the documented FATAL; the exit trap that sweeps every checkagainst print-once marker |
| `test-zfsfullcopy` | `zfsfullcopy` full-copy wrapper: overrides, required parameters, single `send-receive` invocation, parameter forwarding (including `dointermediates='Y'`,
which selects the two-step full copy) |
| `test-zfslockctl` | `zfslockctl cmd_wait` availability and interval validation: fractional `ZFSLOCK_WAIT_INTERVAL`, invalid/zero fallback, no-sleep fast path; the holder's
caller in `cmd_list` (a `CALLER` column after `SCRIPT`) and `cmd_status` (a `Caller:` line only when the lock records one); the remote agent's path quoted for the storage
node's shell |
| `test-zfslockmanager` | Lock acquire/release, conflict detection, hierarchy, stale cleanup, headless abort, multi-lock acquisition, timing-knob sanitization, `source_helper`
| `test-zfslockmanager-remote` | Remote lock hold/check/conflict protocol against the real agent, including the caller: recorded from the fourth `hold` argument, absent without
one, last on the `CONFLICT` line (a job name keeps its spaces), present in the `check` and `list` JSON (one object per line), and kept by `convert`; the keepalive interval, an
invalid value included |
| `test-zfslockmanager-soak` | Randomized timing-conflict scenarios for the lock manager at realistic timings — including wait/retry loops and headless timed waits (skipped by
default; see "Soak suites") |
| `test-zfsmassdelsnaps` | Mass snapshot deletion: ignore/respect retention, dry-run, approval, releaseholds forwarding; gate-reason "Would: Keep" preview lines stay out of the
parsed candidate list and space estimate; a strict-mode caller releases holds without a preset tag list |
| `test-zfsmount` | Lock acquisition before mount/unmount per dataset |
| `test-zfshold` | `zfshold` hold helper: duplicate-tag detection as `VERB` (including a nested dataset re-found through a parent-subtree hold), real hold failures surfaced
loudly, no-match exit 0, missing pattern rejected, the counterpart argument (a snapshot the other pool lacks gets no hold, from the source and the destination side, with and
without trailing slashes; a bare call still holds every match; each counterpart snapshot is looked up once across a parent's subtree call and the nested dataset's own call); a
slow hold is resolved like a lock conflict (the cause named, the interactive wait/skip/abort choices, the non-interactive bounded wait and abort, and an unreadable or non-numeric clock — at start or mid-wait — ending the wait with a `FATAL` instead of a shell error), a fast hold logs nothing and
is not delayed; and a hold that stalls: the prompt's lines are operator messages (the stall as `WARN`, the findings and the options as `INFO`), an unrecognized answer asks again, and the answers wait, skip the hold and abort the call |
| `test-zfsreadthru` | `zfsreadthru` forensic snapshot read-through pipelines (the full and the incremental part): unpaced when no enclosure cap applies, paced at the enclosure cap of the dataset's pool, and a failing resolver that WARNs and reads unpaced |
| `test-zfsreapplyholds` | Capture/release/apply snapshot holds, no-lock opt-out, CLI argument parsing, dry-run apply/release; an already-held tag counts as present (lineage-skipped restore) while a genuine hold failure still WARNs |
| `test-zfsreplayprops` | the replay half of `lib/property-manifest-lib.sh` and the `zfsreplayprops` wrapper: store and key derivation, exact-generation lookup with the newest-available fallback, header and sha256 verification, per-property set with skip+WARN, exclusion-set refusal, and keylocation handling (a `file://` key is set and loaded, a load failure WARNs, a non-file location is set but never loaded) |
| `test-zfs-send-receive-encrecv` | `zfs-send-receive` receive-as-encrypted contract: with `receive_encryption='Y'` the step-1 receive of a full copy carries the `-o encryption` options and its send drops `-cw`; an encrypted destination, a raw-stream source, incremental passes, the default, and dry-run carry none; an invalid keylocation is FATAL before any transfer |
| `test-zfs-send-receive-holds` | `zfs-send-receive` destination hold preservation: capture/reapply ordering on full copies, skip on plain incrementals, dry-run, and `preserve_target_holds='N'`; capture failure aborts before any transfer; a user hold on the destination aborts the destructive full copy with no reapply; rollback counterpart-hold preflight (refuses offline counterpart even if caller sets `offsite_hold_checkagainst_verified='Y'`, honors `$allow_offline_counterpart='Y'` override, and releases online reciprocal hold after `zfs rollback -r`) |
| `test-zfs-send-receive-manifest` | `zfs-send-receive` property-manifest capture hook: `propmanifest_capture` after each transferred dataset (incremental and full-copy paths) and `propmanifest_finish` once per run; `property_manifest='N'` skips both; a failing capture WARNs and never aborts the run |
| `test-zfs-send-receive-resume` | `zfs-send-receive` interrupted-restore resume: the `restore_resume` lineage gate (GUID-verified destinations skip the destructive full copy), the gate's absence for normal backups and incremental passes, valid resume tokens resumed then caught up, stale tokens aborted and reprocessed, dry-run lineage reporting, a resumed transfer that ZFS refuses to start (a receive still running on the destination: bounded wait, dataset set aside while the run continues, wait bound per dataset; an unusable token discarded and the dataset restarted; other failures still exit 8 with the token kept), a dry run over a token moving on to the next dataset, a failed token discard (stale or unusable) ending the run with exit 8 and no retry |
| `test-zfsrestore` | `zfsrestore` full-copy wrapper: overrides, legacy second overrides, required parameters, single `send-receive` invocation, parameter forwarding (including `dointermediates='Y'`, which selects the two-step full copy) |
| `test-zfsrestoresendstream` | Lock acquisition before each zfs receive destination |
| `test-zfsresume` | Lock acquisition before reading resume token |
| `test-zfs-migrate-send` | `zfs-migrate-send` fresh-send pipeline (`-Rw`/`-u -F -s -v`), `-nPRw` size estimate (incl. zero-byte vs missing-estimate), incremental catch-up send
(`-Rw -I` with `$fromsnap`, incl. incremental estimate and rc 8), clone-source copies (origin-free plain full of the oldest snapshot plus `-w -I`, never `-R`; single-snapshot,
catch-up, re-run skip when `@oldest` is already staged, local-compression receive override), resume via `zfs send -t <token>` (received `-v`), stale/unexpected token abort +
fresh retry, a refused resume (a receive still running: waited then resumed, still running at the bound → rc 8 naming the receive, wait bound, unusable token discarded then a
fresh send; a mid-resume failure keeps the token; a failed token discard is logged and the fresh send decides), failure re-run hint (rc 8), pv progress and pacer rate-limit
plumbing; the zfs send mock rejects option clusters containing `-i`/`-I`/`-t` |
| `test-zfs-migrate-dataset` | `zfs-migrate-dataset` — validation and pre-flight refusals (bad names, child datasets, a running or unverifiable VM, a loop-attached volume,
leftovers of an earlier attempt, space with ten percent headroom); the volume and filesystem builds (property replay and its order, encryption, hash and rsync verification,
rollback of a failed build); the swap (mount settings and the deferred `canmount`, LUN teardown and re-export, a filesystem that will not unmount, resume after every
interruption point); the holding-pool route (pinned properties, the exact space check, the kept replica with its holds, an interrupted copy-back resumed from its receive resume
token, a failed tail finished without sending data again); discard (refused once the original was removed, allowed only while a complete copy would remain, undoing a teardown
that stopped); rollback on both routes (a failed removal of the original says so and remounts); the volume copy's rate limit reaching the rate resolver; the keep route putting
the original's released holds back after a failed removal; the state directory under `ZFSUTILITIES_STATE_DIR`; a source mounted only for the copy that will not unmount is left mounted with a WARN (also when the unmount's error text cannot be kept), an unmounted source releases silently, and a copy that will not unmount keeps its directory and files; every test reset restores the engine's exit-trap list, so no test's cleanup outlives it |
| `test-transfer-lib` | `transfer-lib.sh` pv-arg construction (tty/LOG_INHERIT/headless), pacer-stage construction and ordering (pacer before pv; headless paces without pv),
the unresolvable-pacer failure mode (pace args empty, `transfer_do` FATALs before any pipeline stage runs), resume-token validation and stale-string classification, token abort
(live + dry-run; a failed discard returns the ZFS exit status), refusal classification (a receive still running, an unusable token), the live-receive probe (process-table
parsing and label), the bounded wait (ends, times out, zero wait, bad values, leading zeros and fractional bounds read as seconds), `transfer_do` caller-classifies mode
(receive stderr captured and replayed; nothing on success), space-check math and WARN text, `transfer_do` pipeline argv (incl. the `-I` second-target incremental form) and
FATAL rc |
| `test-zfsretain` | Retention policy phases (offsite dedup, same-day dedup, oldest-first bucket pruning, empty logging, retain=0); dry-run wiring of `_delsnap_preview_gate`
(per-phase Keep downgrades with phase context, forwarded minage/releaseholds/context argv, no delsnap calls, caveat naming only the unmodelable residuals); a strict-mode caller
with unset scalars and no tag list runs to completion (the tag list defaults to `offsite-*`); the dry-run banner stays gone; the dry-run exit trap sweeps every checkagainst
print-once marker |
| `test-zfsretain-debug` | `zfsretain` sources cleanly and defines the retain function |
| `test-zfsscruball` | `zfsscruball` state file, `zpool scrub -w` invocation, completed-pool skip, and the DEBUG gate (command lines hidden by default, emitted under a DEBUG
gate) |
| `test-zfssend` | `zfssend` defines a send function after sourcing, and hands the engine an incremental send without intermediates or force |
| `test-zfsshowbigstuff` | `zfsshowbigstuff` usage errors and sort-option handling |
| `test-zfssnapbuild` | Snapshot name generation, bucket logic, snapfile handling |
| `test-zfswipe` | `zfswipe` inactive-disk label wipe: argument/inactive-disk guards, typed confirmation, already-clean short circuit, `zpool labelclear` before `wipefs`, dd fallback math and residue failure, dd-failure kernel notification, partition-table targets |
| `test-zfsunmount` | Lock acquisition before unmount per dataset |

Bash tests run without a real ZFS pool — commands are intercepted with bash
function overrides so every suite can execute as a normal user.

### Writing a New Bash Suite

1. Create `tests/test-<scriptname>` (executable, no extension).
2. Source `test-lib.sh` at the top.
3. Define test functions that call `test_start` plus any assertion helpers.
4. Call `test_summary` at the end.  It also fails the suite when a `test_*`
   function the suite defines never ran — a typo in the call list cannot
   silently drop a test from a passing suite.  It fails the suite too when a
   started test ends without `test_pass`, `test_fail` or `test_skip`: a test
   function abandoned by an expansion error, a stray `return`, or an exit
   path in a helper is reported as *Started but never finished*.  The
   suite's `/tmp` artifacts are cleaned up automatically at exit (failed
   suites keep their log for post-mortem).
   If the suite needs its own exit cleanup, register it with
   `append_exit_trap` rather than a bare `trap ... EXIT`.

If the suite genuinely needs a system binary that other suites mock (rather
than overriding the command the way `test-lib.sh` mocks do), declare the
requirement with a `capability tests/test-<scriptname>` line in
`tests/requirements.manifest` so the harness skips it cleanly where the binary
is absent.

A suite that sources a strict script (`set -euo pipefail`) and then relaxes
strict mode, so that a failing test reports instead of aborting the suite,
cannot see that script die of an unbound variable: the relaxed shell reads
the unset value as empty. Where the bug class matters, run the function under
test in a subshell with strict mode back on and judge its exit status;
`strict_run` in `tests/test-list-vm-disks` is the pattern.

Minimal example:

```bash
#!/usr/bin/bash
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-lib.sh"

test_example() {
    test_start "Addition works"
    local result=$(( 2 + 2 ))
    assert_equals "4" "$result"
}

test_example
test_summary
```

### Bash Assertion Helpers

| Helper | Usage |
|--------|-------|
| `assert_equals expected actual` | Pass if strings match |
| `assert_contains haystack needle` | Pass if haystack contains needle |
| `assert_rc expected actual` | Pass if return codes match |
| `assert_array_len expected "${arr[@]}"` | Pass if array length matches |
| `assert_golden name actual` | Compare against `tests/golden/<suite>/<name>.golden` (see below) |

### Golden Files

Command-construction tests compare against golden files instead of
per-argument assertion clusters. `assert_golden <name> <actual>` (bash) and
`golden.check(testcase, actual)` (Python) compare against
`tests/golden/<suite>/<name>.golden` in canonical form: exactly one trailing
newline, and argv lists serialized one element per line so diffs read
per-argument.

After a legitimate refactor, run `UPDATE_GOLDEN=1 tests/run-tests <suite>`,
then `git diff` the goldens and review them like code. Update mode rewrites
only goldens whose content actually changed (an update run with no product
change produces an empty `git diff`), and marks those tests "updated" (bash:
the `Updated:` summary line; Python: skips) rather than passed. Missing
goldens fail with the command that creates them. Regeneration runs should
target single suites (they run serially through `run-tests`); update mode
under a parallel full run is not the documented path.

### Testing Code Behind a Terminal Check

The suites feed stdin from a pipe, so a branch gated on `[[ -t 0 ]]` never
runs in an ordinary test. `tests/pty_run.py` runs a child with a
pseudo-terminal (PTY) on stdin and plays a scripted conversation against it.
The helper offers two shapes:

- `gui` — stdin is the PTY, and stdout and stderr share one pipe. The GUI's
  job runner arranges each step this way.
- `terminal` — stdin, stdout, and stderr are all the PTY, as in a terminal
  window.

Steps run in the order given:

- `--expect TEXT` waits for the text in the child's output.
- `--send TEXT` types a line.
- `--send-eof` ends the input.
- `--run COMMAND` runs a shell command between steps.

The helper prints the child's output, then a `PTYRUN-RC=<status>` line. It
stops the child at `--timeout`, so a stuck prompt cannot hang a suite.

```bash
python3 tests/pty_run.py --shape gui \
    --expect "Choice [W/R/S/A/F]: " --send a -- bash "$child_script"
```

`test-zfslockmanager` uses the helper to run the lock-conflict prompt under a
strict caller.

### Bash Mock Infrastructure

`test-lib.sh` overrides `zfs()`, `zpool()`, `delsnap()`, `ask_yn()`, `date()`, and
`log_msg()` (redirected to a per-test log file).
Because scripts are *sourced* into the test shell, these overrides intercept
`$(zfs ...)` and pipeline invocations automatically — no `PATH` manipulation is
needed.

#### Common Mock State Variables

| Variable | Purpose |
|----------|---------|
| `_mock_zfs_fs_list` | Rows for general `zfs list` dataset listings (rooted listings filter to the requested root and its descendants) |
| `_mock_zfs_snap_lists[<dataset>]` | Snapshot names per dataset (for `zfs list -t snap`) |
| `_mock_zfs_guid_lists[<dataset>]` | GUID list per dataset (for `zfs list -o guid`) |
| `_mock_zfs_props[<dataset>:<property>]` | Property values returned by `zfs get` |
| `_mock_zfs_snaps[<snapshot>]` | Snapshot existence flag (for `zfs list -t snapshot <snap>`) |
| `_mock_zfs_datasets[<dataset>]` | Dataset existence flag (for `zfs list <dataset>`) |
| `_mock_zfs_send_size` | Byte size returned by `zfs send -nP` |
| `_mock_zpool_list` | Output for `zpool list -Ho name` |

Rooted listings follow real-ZFS semantics: a `zfs list ... <root>` returns
only the root and its descendants (a dataset from elsewhere in the mock
world never leaks in) and fails when the root exists nowhere. A root is
known when it has an `fs_list` row, an existence flag, a receive record,
or listed descendants; a `NAME`-first-field row embedded in the list is a
non-`-H` listing's header and passes through above the rows, where real
zfs prints it. Pipelined receives (`zfs send | zfs receive`) run
the mock in a subshell, so their dataset registrations die with the
pipeline — a successful receive instead appends to a per-suite
`received-datasets` state file, and that record is what later existence
probes (plain and rooted) consult; `zfs destroy` purges the destroyed
dataset's records (and its descendants' under `-r`) so a destroy cannot
resurrect through a stale record. Suites that model fresh worlds per
test clear the file in their `reset_mocks`.

#### Setting Up Mocks

```bash
# Dataset listing
mock_zfs_fs_list "pool/src/data\npool/src/vm"

# Snapshots for a specific dataset
mock_zfs_snap_list_for "pool/src" "pool/src@snap1\npool/src@snap2"

# Property lookup
mock_zfs_prop "pool/src" "available" "10000000000"
mock_zfs_prop "pool/src@snap1" "type" "snapshot"
```

---

## Python Test Suites

| Suite | What it covers |
|-------|----------------|
| `test_action_dispatch` | Page button specs, action dispatch table, Logs tab button wiring, Disks tab pool-growth button wiring and tooltips, and Offsite tab **Audit Holds** button wiring |
| `test_alignment_analysis` | `alignment_analysis.py` — analysis rules (ashift vs member sectors, recordsize/volblocksize vs ashift block, survey mismatch, observation-gated advice with traffic thresholds), per-dataset objset observed-size rules (interval vs since-boot basis selection, per-dataset op floor, zvol partial-block advice, survey-declaration citation, per-pool fallback plus the stated-limit finding when objset kstats are missing), topology-aware mixed-geometry findings (per-vdev-group naming, cross-group silence, pool-wide fallback without a tree), workload classifier, ARC readouts, `blocksize_ladder` data inputs (stack order, size grouping with ×counts, rung states, per-source and per-pool degrade, non-power-of-two sizes), degrade paths, stable per-rule finding keys and per-pool dataset-read-failure findings |
| `test_alignment_guestfs` | `alignment_guestfs.py` — the guest-agent probe against a scripted runner (no real ssh/qm: every guest round-trip asserted by argv shape — `qm guest cmd <vmid> ping` availability, the single `lsblk -bJ` device-tree exec, the batched `stat -f -c %S`), the zvol↔guest-disk match chain per tier (pinned serial wins, UUID/PARTUUID signature intersection with cross-volume clone refusal, size+bus fallback with the bus-letter mapping), wire-format parsing (qm-exec JSON, lsblk trees incl. dm/LVM mount attribution and `\xNN` escape decoding, storage-side zvol signature reads), ssh-channel selection per node config, the TTL cache (window, volsize keying), and the per-volume degrade reasons (agent not configured/not running, agent error with the underlying description, VM stopped, timeout, command failure, no mounts, unsafe mount paths, stat garbage) |
| `test_alignment_page` | Alignment view: Performance view switcher (radios, stack children, persistence, the map-time re-assert of a pre-realization restore that GTK dropped, dispatcher routing), sample application to chain/topology/findings/workload stores and memory-tier readouts (topology rows cover vdev classes, group names, members, ashift-known-but-status-failed degrade, and in-place reconcile across ashift drift; findings cover the per-dataset observed-size rows, the interval-basis handoff between two applies, and the objset entry of the degrade note), the blocksize-ladder section (factory fallback selection under mocks, apply path feeding per-pool rungs, per-source degrade, Cairo draw smoke), table ergonomics (every table in its own fixed twenty-line window — longer tables scroll inside it, shorter or empty ones keep the full height; scan columns sortable with the hidden identity key excluded; ellipsizing cells with hover tooltips that fire only where the text actually truncates; one non-last expand column per table), the datasets-page scroll save/restore idiom around every apply (including the refresh chain and the survey dialog's in-place refresh), ordered in-place row reconciliation on hidden key columns (ordered and sorted-store paths), degrade notes (including per-pool dataset-read failures and per-volume guest-probe failures), probed-guest-filesystem detail cells, workload-survey dialog save/cancel/hint paths and Blocksize-scan selection preload (Dataset/VM rows, Pool/Device and stale-key fallbacks) |
| `test_alignment_realized` | Realized-window scroll and geometry check: spawns `alignment_realized_check.py`, which builds the real Performance page in a realized `Gtk.Window` (a private Xvfb — never the ambient display, so nothing can flash on the operator's desktop mid-suite; the check skips when no private display is possible and names the display it drove on stdout, which the suite asserts is not the inherited one) and drives the GTK main loop — asserting the vertical offset holds across a findings change and a transient per-pool dataset failure while content above the viewport stays put, the topology table keeps its row identities, and the blocksize ladder keeps its per-pool rungs (dropping dataset/VM rungs with the per-pool failure, via whichever renderer the factory selected under real GTK) (the sample's pools carry vdev topologies and its datasets carry objset counters, so the new finding rows render and reconcile in the realized window too). A second geometry pass locks the Performance page's widget geometry in realized windows at several widths — every table window keeps its fixed twenty-line height whatever its row count (empty tables included), each table whose columns overflow shows its own live horizontal scrollbar while the page itself never scrolls sideways (so each table's vertical scrollbar sits inside the visible width), the far-right column renders its configured fixed width with the designated expand column absorbing slack, and the ladder canvas never drops below its content-derived minimum with its own live horizontal scrollbar at a mid-width window (the reproduced `max_content_width` clamp) — and at a deliberately narrow window (400 px, overridable via `REALIZED_NARROW_W` for threshold experiments) the page itself must stay non-scrolling horizontally in both views, locking the ellipsized section headers and value-grid captions (an unellipsized header pins the page minimum at its full natural text width and grows a page-level scrollbar that only ever carries label text) — and the suite runs that pass under both chart renderers (`REALIZED_CHART_RENDERER=cairo` flips the check to the Cairo fallbacks before any page builds; the check names the selected ladder class on stdout, which the suite asserts); runs as a child process so real-GTK bindings and the warmed matplotlib backend cannot poison the mock-bound module caches |
| `test_alignment_stats` | `alignment_stats.py` — `zpool iostat -r` parser (captured multi-pool output), zfs-size/bucket-label parsers, per-dataset objset-kstat parser (captured 2.2/2.4 bodies) with delta rates and average request sizes, PVE VM-config parsing (the VM-level `agent:` switch, the marker-delimited compute-node dump, the ssh fetch and its local-wins / two-node-fallback / single-node-never-fetches selection), guest-probe target assembly (serial + storage-side signatures) and probe results flowing into the sample, sample collection with fake repos, per-source degrade, and per-pool dataset-read degrade |
| `test_app_context` | Shared operational state (app context) helpers for GUI pages |
| `test_backup_config` | Config load/save, defaults, pools, retention, UI state, snapshot name generation, log pruning, message level |
| `test_backup_history` | History entry schema, load/save/prune, success-rate calculation, human-size parsing, duration formatting |
| `test_backup_page` | Backup tab UI labels (including pre/post command labels), config load/collect helpers, frame header widget support, static tooltips on the non-var-row widgets (the ZFS keys labels carry their entries' field descriptions, not the Advanced expander's generic one), the natural-sizing scaffold (page viewport's NATURAL vscroll policy, step tables packed non-expanding), the run dialog's rsync-step gates (a pull step or the keys copy whose endpoint names a user other than root is skipped with the field-naming WARN before the destination fence and the rate resolver; a source spelled `root@host:/path` reaches the builder), and the managed-pool save/run gates (send/receive endpoints; the collected dict-shaped steps read as such) |
| `test_backup_realized` | Realized-window natural-sizing check: spawns `backup_realized_check.py`, which builds the real Backup page in a realized `Gtk.Window` with eleven pull steps and a window shorter than the page's natural height — the geometry where the Pull Steps table used to be crushed to a few visible rows behind its own scrollbar — (a private Xvfb, never the ambient display; skips when no private display is possible and names the display it drove, which the suite asserts is not the inherited one) and asserts the pull table keeps every row visible inside a pixel-bounded window (header + rows + slack, never row-unit bounds), its own vertical adjustment does not scroll, and the page-level scrollbar carries the overflow; the page's snapshot-name file and lock are redirected to scratch so the check runs as any user; runs as a child process so real-GTK bindings cannot poison the mock-bound module caches |
| `test_modal_sheet_realized` | Realized-window check for the modal darkening sheet: spawns `modal_sheet_realized_check.py`, which builds real GTK 3 windows on a private Xvfb (never the ambient display; same skip/named-display contract) — a main window with clickable widgets and a deliberately hidden one, a hidden sibling, and dialogs — and drives `gui_helpers.run_dialog`/`_push_modal_dim`/`_pop_modal_dim` with a timer inside the main loop, asserting on the real widget tree that the sheet is a layer INSIDE the dimmed window (content widget wrapped in a `Gtk.Overlay`; no window added to the screen), fills the window while the window keeps its size, lets no click through while the modal runs — after a positive control proves the synthesized click registers without a modal, because a click aimed at the top-level window reaches no GTK widget — and lets clicks through again after the dialog is destroyed (the app's own `run_dialog`-then-`destroy` sequence), puts the very same content widget back on close with its hidden child still hidden, covers and restores a hidden window, dims the parent dialog for a nested dialog and restores in stack order, and leaves no state behind when a target is destroyed while dimmed; runs as a child process so real-GTK bindings cannot poison the mock-bound module caches. The window-manager half of the contract (stacking, workspaces, input under Muffin) belongs to the j28-gui-modal-sheet ITF journey — Xvfb runs no window manager |
| `test_rolling_realized` | Realized-window check for the Performance page's rolling charts: spawns `rolling_realized_check.py`, which builds the real Performance page in a realized `Gtk.Window` (a private Xvfb, never the ambient display; same skip/named-display contract), drives the rolling charts with synthetic samples across a wide window and a simulated sampling stall, and locks what the user judges under both renderers (`REALIZED_CHART_RENDERER=cairo` forces the Cairo fallback before any page builds; the check names the selected chart class on stdout): every chart realizes exactly the shared doubled height (`ROLLING_CHART_HEIGHT`), the shared X-tick grammar draws five ticks on a wide window and thins to the edge-aligned ends on a narrow one (the Cairo path measured against the real font), and a post-stall sample re-baselines — the rate chart drops the point, the size gauge keeps plotting, the interval-rate labels show "—", and sampling resumes normally afterwards; runs as a child process so real-GTK bindings and the warmed matplotlib backend cannot poison the mock-bound module caches |
| `test_backup_runner` | Session log creation, subprocess output parsing, byte counting, trailer formatting, completion-callback rc/failure reporting, fatal step messages, log size cap, and spawn-failure-as-step-failure (a step that never launches finishes rc=1, skips its post-callback, and still runs the finally step first), and the lock caller handed to every spawned step (`ZFSLOCK_CALLER`: the job's operation detail, else its label) |
| `test_run_now_input_realized` | Realized-window check for an interactive Run Now question: spawns `run_now_input_realized_check.py`, which builds the product's own bottom panel (`gui_helpers.create_info_panel`) in a real GTK window on a private Xvfb, shows it the way the main window is shown, binds the main window's input methods to it, and starts Run Now children through the real Schedule page launch while a stand-in profile runner asks a question through `input_hold` — asserting on the real widget tree, inside the real GLib main loop, that the question is held and drawn (a strip row naming the profile, the row mapped at full height inside the shown frame, the Input entry made sensitive and given the focus), that `1 S` reaches the child and the exchange is logged under the profile's prefix with no protocol marker, that the hold is released and the entry goes idle when the child exits, that a question nobody answers is released at its bound and logged `unanswered`, and that the strip grows with the questions it holds up to its cap and then scrolls inside it while the Input row stays inside the panel; runs as a child process so real-GTK bindings cannot poison the mock-bound module caches. Focus, stacking and typed input under a window manager belong to the j29 ITF journey — Xvfb runs no window manager |
| `test_copy_row_realized` | Realized-window check for the treeview Copy menu: spawns `copy_row_realized_check.py`, which builds real `Gtk.TreeView`s with markup-rendered cells and with store columns no view column renders (a private Xvfb, as `test_alignment_realized` uses) and asserts on real GTK that the copied text carries the markup as plain text, stops at the view's last column, and still skips a leading hidden column when the caller passes the offset; skips when no private display is possible |
| `test_ctrl_click_realized` | Realized-window check for one-click Ctrl-click deselection: spawns `ctrl_click_realized_check.py`, which builds real GTK 3 TreeViews in a realized `Gtk.Window` (a private Xvfb, never the ambient display; same skip/named-display contract) — one wired through `gui_helpers.enable_ctrl_click_deselect` in MULTIPLE mode, one unwired in MULTIPLE mode, one wired in SINGLE mode — puts keyboard focus on an unrelated button, selects a row in each view, and sends ONE synthesized Ctrl+click per view (`Gdk.EventButton.put` on the view's bin window; GTK's ctrl-click toggle gate lives in widget code, so a synthesized event drives the exact decision path a real click reaches), asserting the wired views deselect in one click while the unwired control view keeps its selection on the first click and deselects on the second — the unwired view doubles as a sentinel, so a GTK behavior change (a GTK4 migration, say) fails the check instead of silently stranding the workaround; runs as a child process so real-GTK bindings cannot poison the mock-bound module caches |
| `test_ctrl_click_wiring` | Wiring sweep for one-click Ctrl-click deselection: runtime builds of the pages whose full create path runs under plain mocks (datasets, dashboard, schedule, disks, memory, alignment) plus the shared builders (`EditableListView`, the checkagainst read-only view) and the lighter dialog builders, each under a fresh `mock_gtk` context whose `Gtk.TreeView` hands out distinct mock instances so every created view's `button-press-event` connect is asserted on its own mock; an AST audit of every `Gtk.TreeView(` assignment in `python/` requires an `enable_ctrl_click_deselect(<target>)` call in the same scope (scopes that set selection mode NONE are exempt — with no selection there is nothing to deselect), covering the pages whose create path trips pre-existing mock-fitness walls (pools, retention, offsite, logs, checkagainst — `set_button_markup` runs `isinstance()` against the mock `Gtk.Label` class) |
| `test_capture_cap` | The pytest bootstrap's captured-output cap: a section longer than one megabyte keeps its head and ends with a line counting the rest, a report without capture is left alone, and the cap is called before pytest-xdist sends the report |
| `test_charting` | `charting.py` — shared rolling-chart vocabulary (nice-ceiling ladder, age labels, the X-tick grammar `rolling_tick_count`, the doubled height constant `ROLLING_CHART_HEIGHT`), the theme palette (light/dark resolution from style-context colours, the LIGHT_PALETTE degrade, dark state re-mapping), the GUI-base-font scale (`chart_font_scale`: theme-font resolution with its degrade-to-1.0 paths, and every text site plus the ladder width floor scaling with it in both matplotlib renderers), the lazy backend probe (unavailable under mock_gtk), factory fallback selection for both chart kinds, the matplotlib rolling chart against a fake backend (artist updates, scaling, legend, reference line, five X ticks on a wide window, one-shot layout, legend rebuild on style-updated so theme flips recolour immediately), and the matplotlib blocksize ladder (bar positions/widths/colours per rung, per-pool dashed reference lines, log2 axis with power-of-two ticks, bold pool headers, legend patches, the content-minimum-only canvas width request (the retired followed-width API stays retired), the ladder text sizes, height/layout following the row set only, empty/unavailable placeholders) |
| `test_checkagainst_derivation` | Checkagainst derived-row generation (forward, reverse, and `expect_absent` manifest-store rows — the store row pinned against bash `propmanifest_dataset`, dedupe preserving the flag over a reverse row), merge (preserving `expect_absent` when shadowed by an identical user entry, non-list derived tolerance), source/dest-root helpers, and `resolve_offsite_hold_counterparts` / `fallback_offsite_hold_dataset` (literal, `<offsite>` candidate gating and fallback); a section or row of the wrong type reads as no steps |
| `test_checkagainst_page` | Checkagainst tab table editing and config persistence, including the managed-pool save gate and managed completion names |
| `test_pace_stream` | `lib/pace_stream.py` pacer: rate grammar matrix, chunk clamps, deadline/forfeit arithmetic (injectable clock), CLI passthrough (file/stdin, short final chunk), rate-bounded elapsed time, SIGPIPE rc 141; the transparent-relay contract (a small message goes out before the next read, 64 KiB read unit, charge by actual bytes, the two-chunk bound under variable-size reads and stalls, and five bytes on an open pipe forwarded end to end); non-blocking descriptors waited out, never failed (a non-blocking stdout with a stalled consumer delivers every byte exactly once, a non-blocking stdin is not read as end of stream); the idle bound (a descriptor silent past `MAX_IDLE` fails the pacer with the reason instead of waiting forever; a ready descriptor returns at once) |
| `test_command_builders` | Rsync/ZFS command builders (including `autoproceed` forwarding and blank/`None`/whitespace normalization), retention step descriptions, endpoint parsing (`host:path` versus a local path, a leading `root@` dropped, any other user refused with the accepted form, and the step-level WARN text `rsync_endpoint_problem` builds from it; the same pull built from `root@host:/path` and `host:/path`), dry-run assignments, host detection; the paced transport in every command shape this host streams (`--rsh`, the `--local` transport with its `localhost:` destination and `--whole-file` for local copies, a quoted helper path, missing helper refused), `--bwlimit` kept only for the remote-to-remote shape (`rsync_bwlimit`: whole-KiB output, floor and ceiling clamps, invalid grammar refused), and `resolve_rsync_rate` (local endpoint pools, cap and exception announcements, fail-open, invalid-rate and missing-helper skips); the log wrappers' failure output (rc preserved, the tail, and the pacer's or helper's own lines echoed with their position in the capture) and the rsync failure diagnoses (the paced transport's line named ahead of rsync's fallout) |
| `test_config_core` | JSON config load/save and generic state helpers; an older config with a malformed section still loads and migrates; the `get_paths_config` and `get_settings_backup_config` section seeding (user values win, `persist=False` leaves the file untouched, a non-dict section is replaced) |
| `test_config_migrations` | The schema migration chain end to end and the individual migrations, idempotency, missing migration errors; the 32→33 derivation of manifest-store rows and its tolerance of a malformed config; the 33→34 seeding of the settings_backup section; the 34→35 seeding of `autoproceed` per tab and its tolerance of malformed sections; the 35→36 refresh flagging manifest-store rows `expect_absent` (idempotency and malformed-section tolerance) |
| `test_cron_manager` | Cron line generation, condition support, configured cron-log path, timestamp-stamped sink, human-readable interpretation, next-run computation; the daily `backup-settings` line (default 00:17, a configured time, disabled, non-numeric and out-of-range fallbacks, a missing script, `%` escaping); startup convergence of the cron and logrotate drop-ins (the cron drop-in is created for the daily line alone) |
| `test_dashboard_page` | Dashboard layout (the section tables in their own capped scrolled windows, the page viewport sizing content by natural height), task handling,
pool/VM/scrub/history queries, warning indicators (incl. SSD/NVMe wear), surface-test running-task cancel, async refresh loading state, managed-pool scoping (health grid, task
rows, identity warnings counting unregistered pools instead of naming them), two-node remote facts from one batched, connection-reused SSH probe per host (script sections,
round-trip parsing, unreachable-host fallback, OS-detection precedence, the gather wiring that feeds the Configuration card and the TTL-cached fence check), the mount-order
warnings and Repair Mount Order button for unreachable mounts and unmounted parents, and the Active Locks **Held by** column (the lock's caller when recorded, the script
otherwise, the header tooltip) |
| `test_dataset_actions` | Datasets tab actions (mount/unmount/destroy/holds) driven through BackupRunner; refused mounts surface in one warning dialog naming the blocking lock
holders (already-mounted stale rows refresh instead); the mount-order repair engine (plan, unmount order, verification, a hidden orphan beside a reachable sibling); Mount
refused over children already mounted beneath a dataset, with the check repeated once the locks are held; volume and volume-snapshot loop
mounts (snapshot-device exposure before the attach, the kernel review at detach, read-only mount options per filesystem, kernel-explained mount
refusals, the running-VM refusal that offers a snapshot and destroys its dialog in `finally`, snapshot unmount lock conflicts and failed detaches, and the delete and rollback gates including unreadable loop state); snapshot deletion releasing `offsite-*` holds releases online reciprocal holds after destroy (locking both parent datasets, warning on release failure, preserving counterpart holds when destroy fails) and refuses offline counterpart pools unless overridden via `_confirm_offline_counterpart_override` (Cancel default; the dialog is destroyed even when showing it fails); a failed mount of a volume snapshot restores the volume's `snapdev` setting, the device wait is bounded, and Mount and Unmount on a volume or a volume-snapshot row ignore a stale mounted flag |
| `test_mount_diagnostics` | `mount_diagnostics.py` — read-only mount options per filesystem, the signatures that are not a filesystem, kernel-message families, the
explanation of a refused mount, and the kernel-error review of a loop device's attach (time window, partitions, cleanup lines kept apart) |
| `test_zvol_snapshot_devices` | `zvol_snapshot_devices.py` — the exposure record (round trip, malformed and unwritable file, temp-file cleanup on replace failure), record-before-set on expose, restore by
value or by inherit on release, release held while a snapshot is attached or `losetup` returns `None`, stale-record cleanup for destroyed or hand-restored volumes, and the reconcile after a GUI crash; the reconcile holds a given lock around each release and keeps a volume whose lock cannot be had |
| `test_datasets_banner_realized` | Realized-window check for the Datasets page mount-order warning banner: spawns `datasets_banner_realized_check.py`, which builds the real
Datasets page in a realized window (a private Xvfb, never the ambient display) and asserts the banner contract — hidden when the mount state is clean, visible with the affected
count and the Dashboard pointer, for unreachable mounts and for unmounted parents alike; runs as a child process so real-GTK bindings cannot poison the mock-bound module caches
|
| `test_log_search_realized` | Realized-window check for the log-search resync: spawns `log_search_realized_check.py`, which drives real `Gtk.TextBuffer`s (a private Xvfb,
never the ambient display; same skip/named-display contract) and reads the truth from the buffer — `has_tag` per character offset — rather than from the search object: an
active `TextViewSearch` query on the main window's info panel stays truthful (every highlighted range reads as the query, the stored offsets equal the highlighted ranges, the
counter reads `n / n`, the current-match tag sits on one highlighted range) through the real `_render_info_panel` under the Short Prefix toggle, the level filter, both at once,
and a re-render that leaves no occurrence (`0 matches`, nothing tagged); and the Logs-tab viewer's search stays truthful through the live tail's buffer trim when the appended
text carries no occurrence — the case the forced resync exists for; runs as a child process so real-GTK bindings cannot poison the mock-bound module caches |
| `test_datasets_page` | Datasets tab UI, dataset tree, and mounted-state refresh; Mount-button sensitivity fenced by local dataset locks (tooltip precedence behind
canmount=off); the top level lists managed pools only; the mount-order banner wording for each combination of finding kinds, singular and plural; the Migrate action's
sensitivity (one eligible dataset enables it, a snapshot alone does not); Mount/Unmount/Browse sensitivity and mounted-state refresh for volume
snapshots (skipping hold rows in `device_mountpoint` probes and handling `None` loop listings); Rewrite Data fallback delegation; the one-time release of snapshot devices an earlier GUI session left exposed, run through the module's reconcile under the lock manager's lock with each reason logged for its volume |
| `test_datasets_tree` | Lazy dataset-tree loading in `gui_helpers`, including a volume row matched to its loop device by device id (and graceful fallback on `losetup` failure), the loop partitions and holds of a mounted volume snapshot, and their selection items |
| `test_dependency_graph` | `share/dev/dependency-graph-snapshot.py` (listing parsing and its refusals, package URL mapping per prerequisite kind, duplicate collapse, the single-node and two-node manifests, run identity from the workflow environment, the command line); repository fences — the checker's real listing equals the expected installer inventory and builds the expected package sets, `requirements-dev.txt` names exactly the expected pip packages with plain resolvable lines, `share/dev/install-test-deps.sh` installs pip packages only through the manifest, `mkdocs` stays below 2 (manifest pin, checker listing, Dependabot `ignore` rule), and the submission workflow and `dependabot.yml` match their contracts |
| `test_diagnose_zfs_repository` | `diagnose_zfs_repository.py` — diagnostic main() output for pools, datasets, snapshots, and error paths |
| `test_disk_actions` | `disk_actions.py` — Disks tab SMART-details action and selected-disk path resolution (name/by-id fallback) |
| `test_disk_repository` | `disk_repository.py` — lsblk, by-id, and smartctl subprocess isolation, wear/self-test parsing, boot-disk filtering |
| `test_disk_surface_test` | `disk_surface_test.py` — SMART self-test state machine, JSON persistence under flock, cell-text formatting, start/cancel dialog, Disks-page sensitivity gating and dashboard cancel dispatch |
| `test_disk_wipe` | `disk_wipe.py` — wipe helpers (typed-confirmation target, wipe-block reasons for pool members and their partitions, importable-pool and on-disk-partition warnings, wipe-command construction, the wipe dialog and its disclosures) and the handler flow in `disk_actions` |
| `test_disks_dialogs_realized` | Realized-window checks for the Disks-page dialogs and panes: spawns `disks_dialogs_realized_check.py`, which builds the real disk picker shared by the pool-growth dialogs inside a realized `create_scrolled_dialog` window (a private Xvfb, never the ambient display) with a short 6-disk inventory and an overflowing 30-disk one — asserting the picker hugs its rows below the 20-row cap, scrolls inside beyond it, and the dialog window carries the overflow; the real Migrate Pool dialog resized short keeps its picker at natural height and scrolls instead of squeezing it; and the real Disks page's three panes END-ellipsize every renderer, carry the cell-tooltip window, arm every full-width header button with the heading tooltip, and stack the sections Enclosures first, above the Disk Inventory and the Pool Topology; runs as a child process so real-GTK bindings cannot poison the mock-bound module caches, and the suite asserts the check names a private display; the Migrate-dialog measurement waits for a laid-out frame before it measures, and a failed measurement reports its own assertion |
| `test_disks_page` | Disks tab UI, including the Enclosures-first section order, topology-selection highlighting in the inventory, and the managed-pool Pools-cell scope (the wipe fence keeps full membership on both sides); selection-kind button gating (Create Pool disabled on pool-member rows, SMART Details disabled on partition rows and empty selections, pool-selector changes re-gating the pool-action family); the Enclosures table's in-place editing — Name and Max I/O Rate cells editable on the storage host and read-only on a compute host, the editor loaded with the saved value, a commit saving a changed value (written into the cell in place, the page refresh queued from an idle), an unchanged or refused value saving nothing (the refusal raising the standard error dialog), and the table rebuild deferring while an edit is open, then restoring selection and keyboard cursor |
| `test_profile_dialogs` | Apply Profile picker treeview/dialog/execution, Rewrite Data gating (including the causes that keep `zfs rewrite` from running, the fallback to the Migrate hand-off, and the refusal of a mixed selection, plus a dataset left unmounted while its children are mounted) plus its truthful completion summary (results-file capture/count plumbing, the rc=0 matrix — files-rewritten count, rewrote-nothing, summary-unavailable/incomplete, datasets missing a summary — and results/capture cleanup), the generated rewrite script really executed against a stub `zfs` (count, no-op, rc propagation, mount/unmount, the mount guard over children already mounted beneath the dataset), workload profile manager/editor (driven from the Datasets page); Add/Recall schedule-profile dialogs and duplicate-name overwrite handling |
| `test_disks_page_growth_buttons` | Disks tab pool-growth button sensitivity gating (Add Data Vdev, Expand Vdev, Replace, Detach, Add Infra Vdev, Migrate Pool): compute-host, pool-context (all six disabled with family tooltips when the pool selector is cleared, re-enabled when a pool is selected, compute-host precedence), runner-busy, tooltip precedence; Detach's mirror-vdev selection gate (no-pool beats mirror selection; enabled for a mirror member/group or no selection with a pool, disabled otherwise) |
| `test_docs_integrity` | MkDocs nav consistency, orphan-file detection, internal link resolution, anchor existence, hook importability; AGENTS.md repo-relative path and `Branch:` reference validation; `GLOSSARY.md` entries in alphabetical order (every term against every later one, lower-cased); repository-root litter detection (untracked, non-ignored entries directly under the root) |
| `test_docs_viewer` | Standalone documentation viewer launcher |
| `test_enclosure_edit_realized` | Realized-window check for the Enclosures table's in-place editing: spawns `enclosure_edit_realized_check.py`, which builds the real Disks page in a realized `Gtk.Window` (a private Xvfb, never the ambient display; same skip/named-display contract; GTK criticals fatal) with three seeded enclosures, a stubbed inventory cache, the config write captured, and the error dialog recorded, and drives the Name and Max I/O Rate cells with synthesized clicks and keys (`Gdk.EventButton`/`Gdk.EventKey` put on the widgets' own windows, so a synthesized event reaches the exact decision path a real one reaches): the two cells are editable and the other three are not; a click on a row that is not keyboard-current only selects it, and the next click opens the editor; the editor holds the saved value (blank with a placeholder for an unnamed or uncapped enclosure) and carries the field's tooltip; Enter saves and the cell shows it in place, the keyboard cursor stays on the row and column, and one click reopens the editor; Tab saves and moves to the next row's Name cell, Shift+Tab moves back; a refused rate saves nothing and raises the error dialog; Esc and a focus loss discard while a click elsewhere in the table saves (a click on the same row's other editable cell then opens that cell); a page refresh during an edit leaves the editor alone and its rebuild runs when the edit ends, with the control that shows GTK cancelling the edit when the table is rebuilt without that guard; Ctrl-click never opens the editor; the right-click Copy menu copies the visible cells; the cells are read-only on a two-node compute host; runs as a child process so real-GTK bindings cannot poison the mock-bound module caches, and the suite asserts the check names a private display |
| `test_enclosure_inventory` | `enclosure_inventory.py` — enclosure grouping and identity (USB hubs, eSATA and PCI controllers, WWN normalization, the sha256 enclosure id), the pool join, boot-disk handling, and the inventory cache (a probe failure fails open) |
| `test_enclosure_rate` | `lib/enclosure_rate.py` — CLI target reduction (pool = first path component), the smallest-cap rule compared numerically through the pacer grammar (the lowest cap across every touched enclosure wins over the activity limit), `main()` exit codes and stdout contract, and the fail-open policy when discovery fails |
| `test_feature_config` | Per-feature config getters/setters, snapshot name generation, checkagainst entry merge, workload and pool profile quintets/immutability, and the managed-pool scope helpers with endpoint parsing (placeholders, remotes, absolute paths) |
| `test_file_locking` | Advisory flock helpers |
| `test_golden` | `golden.py` golden-file helper — canonical serialization, compare/update modes, missing-golden errors |
| `test_gui_helpers` | `gui_helpers` utilities, including menu bar composition (the Settings menu's settings backup/restore pair), mounted-snapshot detection via `mount -t zfs`, orange non-default expander labels, log font scaling (CSS steps, persistence, restore, View menu wiring), Pango-escaping in section headers / notes, and the capped table-window helper (natural height up to the cap by default with the empty-table floor, the fixed-window branch pinned to the cap, row-target scaling, and the cap following the measured row height); `TextViewSearch.refresh()` reporting zero matches once the text no longer holds the query; the treeview Copy menu's leading-hidden-column offset (the Enclosures table copies its visible cells, never the unrendered id; `enable_treeview_copy` passes the offset to the menu builder on right-click); the Copy menu's cell text: markup in a rendered cell is copied as plain text, and the store columns past the view's columns (a trailing column no view column renders) are not copied; `load_dataset_children` draws a volume's snapshot rows mounted by their own loop device (a device-id match) and a filesystem's snapshot rows by the mount listing |
| `test_gui_infrastructure` | GTK mock setup, GUI module imports, docs viewer zoom/navigation/state persistence, anchor scrolling, and the shared managed-pool refusal gate (WARN wording, fail-safe on pool-listing failure) |
| `test_input_channel` | `input_channel.py` — the input-hold protocol's shared transport: marker parsing (kinds, ids, prompts containing the field separator, non-markers), line reassembly across read boundaries (split lines, multi-byte characters, quiet-period release of an unterminated fragment), and the silent pseudo-terminal (echo off, launcher-to-job delivery, cleanup when preparation fails) |
| `test_input_hold` | `input_hold.py` — the Python input-hold prompt helpers: activation by environment, hold mode (markers, a fresh UUID per call, invalid-then-valid answers, empty answers) and terminal mode (no markers); the bound's environment parsing (anything but a positive whole number leaves a question waiting); under a time limit an unanswered question is released as `unanswered` and the run goes unattended; a closed answer channel ends the job with exit 9 while a typed end-of-file is an empty answer |
| `test_input_requests` | `input_requests.py` — the numbered input-hold registry: numbers start at one and are never reused, per-runner release, in-place update of a repeated UUID, and the question/answer rendering when one or several requests are held |
| `test_installer_retention` | Installer retention profile initialization: default-only on new install and preservation of existing profiles |
| `test_iscsi_enroll` | `iscsi_enroll.py` — derive_target_short, is_iscsi_managed_pool, enroll argv building, post-create enrollment offer (two-node gating, decline/failure paths) |
| `test_proxmox_enroll` | `proxmox_enroll.py` — storage-ID derivation/validation, pvesm argv building and status parsing, post-create Proxmox offer (mode gating, iSCSI prerequisite, already-registered skip, decline/failure paths), Disks-page action guards; the offer's dialog tests stand in for the lock manager, so the suite also passes outside the pytest harness |
| `test_legacy_retention` | Legacy `zfsretainpol-*` file parsing and pool scanning |
| `test_log_index` | Persistent session-log metadata index |
| `test_log_maintenance` | `log_maintenance.py` — session-log pruning (positive and zero retention), drop-in convergence only on a host with a deployed version (none written on a host without one), logrotate convergence, and `main()` exit codes and `WARN` logging on `OSError` and non-`OSError` failures |
| `test_logging_config` | Message levels, GUI sink, session log env helpers, session log truncation, and `format_log_text_short` (including timestamp-only blank separator lines and newline-less tails) |
| `test_lock_isolation` | The pytest bootstrap's lock-directory isolation: neither binding is ever the host's real directory, the harness makes a private one, and each pytest-xdist worker owns its own |
| `test_logrotate_manager` | Logrotate drop-in content (per-log stanzas, rotation policy, configured paths) and write behaviour incl. FATAL-on-failure |
| `test_logs_page` | Log list scanning, filtering, deletion, status parsing, cron-log rows incl. rotated copies, gzip decompression in the viewer, tail-only viewer for large files, column-header label tooltips, saved font-scale restore, pop-out reparenting, and the viewer search resync forced by a buffer trim |
| `test_main` | GUI entry point: PID-file single-instance, auto-replace, transient wait dialog, event pumping, retry-after-remote registration, pkexec logic, initial dashboard refresh |
| `test_memory_page` | Performance tab: Live Charts / Blocksize Alignment view switcher, charts value grids/notes/charts, every table window sized naturally up to the twenty-row cap (both views), the ladder window's page-width floor wiring, device-table column-width persistence binding, the exposed page ScrolledWindow (`performance_scrolled`), refresh-interval persistence, fixed chart heights at the pack sites (the shared doubled constant), the Cairo fallback's X-tick layout (shared tick grammar, edge-aligned end labels, collision thinning against measured widths), continuous sampling (`on_memory_timer_tick` samples the charts on every tick with the Alignment view refreshing only while visible; the Refresh entry dispatches by visible view), the post-stall re-baseline (rates "—" and the rate charts skip the point; unavailable values append None, never a drawn zero) |
| `test_memory_stats` | `memory_stats.py` — ARC/L2ARC/SLOG data collection: the arcstats and ZIL kstat parsers (malformed lines skipped, reduced field sets), the `zpool iostat` parser, per-enclosure rollups (data leaves kept, group rows and pool infrastructure excluded, the last report per pool wins), rate computation, sample collection, and formatters |
| `test_modal_dim` | Modal-dialog dimming state machine (`gui_helpers.run_dialog`/`dimmed_modal`), driven under `mock_gtk` with fake toplevel windows and a fake sheet factory so the cover/uncover traffic is observable without a display: sibling windows get one sheet each (darkness constant `MODAL_DIM_DARKNESS`) and lose it on close, the running dialog is never dimmed, nested dialogs dim the parent and restore in stack order (the outer modal's sheet is kept, not replaced), an exception inside `run()` still restores, the `dimmed_modal` context restores on block exit and on error, an unlistable toplevel set degrades to a clean passthrough (the stock-mock contract every other dialog suite rides), a window the sheet factory cannot cover is skipped without stranding the others, a sheet that breaks on close cannot strand the others, the REAL factory answers "not covered" (never an exception) for a window whose widget tree misbehaves, the real factory degrades without real GTK widgets, and a stray pop is a no-op |
| `test_modal_dim_wiring` | AST audit holding every dialog display to the dimming contract: apart from `subprocess.run` calls, `app.run(None)` in `main.py` (the application main loop), and the single `.run()` passthrough inside `gui_helpers.run_dialog`, no `.run(` call may appear anywhere in `python/` — a dialog shown by calling `.run()` at the call site bypasses the dimming — and any module calling `run_dialog` must import it from `gui_helpers` |
| `test_migration` | One-time state-file migration helper |
| `test_node_config` | Two-node configuration loading and resolution |
| `test_notifications` | `notifications.py` — run-completion notifications: mode × result × run-type channel gating, dispatch and daemon-thread delivery from the GUI main thread, message text, the desktop command (notify-send with the gdbus fallback), the desktop-user resolution cascade (override, `PKEXEC_UID`, `SUDO_USER`, the loginctl graphical session, the X11 socket owner), email delivery per security mode, and the root-only SMTP credentials file |
| `test_notifications_dialog` | `notifications_dialog.py` — the Settings → Notifications… dialog: load/collect of widget state (out-of-range combos fall back to off), the desktop and email test buttons (email tests use the unsaved dialog values), the password visibility toggle, save persistence, and the OK/cancel run paths |
| `test_offsite_page` | Offsite tab UI, offsite pool detection, config helpers, the managed-pool save/run gates, and `on_offsite_audit_holds` (`--dry-run` vs `--fix`, busy-runner refusal, unavailable-runner WARN) |
| `test_offsite_e2e` | GUI payload e2e (offsite family): real BackupRunner driven headless through a GLib main loop — pty stdin, input-hold REQ/ACK round trip, rc propagation —
plus the offsite scenario matrix from `e2e_support` (chain steps with holds, incrementals, rollback, resume tokens, scrub pause, dry-run, a first copy that arrives as a single
snapshot, a resume refused while a receive is still live on the destination) against the zfstest pools; mutating scenarios self-skip where dataset mutations are unavailable;
the cancel scenarios — a blocked pipeline, and a paced resumable offsite transfer cancelled from the runner and then resumed — run on the shared real-runner executor
(`RunnerExecutor`, scenario engine `runner`), which the ITF guest driver uses too; and the matrix's accounting, where a skipped scenario is neither a pass nor a failure but
fails the guest driver's run; the matrix accounts for the `~/bashinit` link precondition — a link that serves another checkout skips the scenarios with a reason naming both trees, a matching link runs them, a missing link does not skip, the driver returns exit 2 on mismatch, and the pure accounting and direct-`bashinit` mechanics tests are isolated from the ambient `~/bashinit` link |
| `test_offsite_runner` | Offsite run command builders (including `autoproceed` forwarding and normalization) and pool detection |
| `test_backup_payload_e2e` | GUI payload e2e (backup family): the backup send/receive payloads (full, incremental, destructive with hold preservation), the prune payload, the
rsync wrapper, and the strict-mode-flipped leaf orchestrators (zfssend, zfsfullcopy, zfsrestore) plus the zfshold round trip — CLI orchestrators run protocol-off through the
pty executor, as cron/terminal would; the Migrate dialog's Datasets-scope payloads (the dataset-migration engine: in-place discard and keep with rollback, discarding a built
copy, holding-pool copy-back including resume after an interrupted receive, a filesystem, and an own-root encrypted volume); and the pool-free scenarios through the real
BackupRunner: the cancel scenario (`runner-cancel-stops-pipeline`) and the lock-caller scenario (`runner-lock-caller`: a step's lock file names the job that ran the step), and
the `lock-` scenarios: a Run Now step at a dataset lock conflict, answered and unanswered, with pool-free twins of the lock manager's menu; the pool-free scenarios carry the same `~/bashinit` link gate |
| `test_page_runners` | Backup/offsite/restore run handlers, session log preparation, auto-destination, pull-step activation; each pull's rate resolved against the configured limit (the resolver's answer reaches the builder, an invalid rate skips the step, the ZFS keys copy is limited the same way) |
| `test_path_utils` | Shared path helpers mirroring bash `$mydir` / `find_zfsutility_script` behavior, plus the multiplexed `ssh_command` argv (private control-socket dir selection, plain-ssh fallback when no dir is creatable) |
| `test_paths` | Centralized path-resolution module (local and remote deployed layouts) |
| `test_pool_actions` | Pool registry add/remove/save/revert action handlers; the pool export flow (blocker dialog never empty, an already-exported pool logs INFO without a modal, the re-entrancy guard, bounded GTK event pumping while a bounded export waits, scan and unmount timeouts refusing with a message, the import state distinguishing missing from unverifiable) |
| `test_pool_create` | `pool_create.py` — disk eligibility and partition policy, vdev separation, pool-name validation, ashift suggestion, RAIDZ capacity estimator, RAID10 count validation, pool-profile `-o`/`-O` option builders |
| `test_pool_create_wizard` | `pool_create_wizard.py` — wizard page gating, exact command building (incl. RAID10 mirror pairs and profile-driven `-o`/`-O` flags), handler guards, Create Pool button sensitivity, blocksize/profile interplay, scripted end-to-end flow with lock acquire/release and registry offer |
| `test_pool_growth` | `pool_growth.py` — attach/replace/detach classification, replace-pair and infra-vdev validation, scrub-block check |
| `test_pool_growth_dialogs` | `pool_growth_dialogs.py` — Add Vdev/Attach/Replace/Detach/Infra-Vdev pure helpers, handler guards, and dialog flows (managed-pool pickers, non-expanding dialog tables) |
| `test_pool_migrate` | `pool_migrate.py` — migration snapshot/temp-pool naming, cutover snapshot naming, zvol-to-VMID mapping, step planning (incl. cutover catch-up placement), capacity checks, tree verification, migration argv builders |
| `test_pool_migrate_dialogs` | `pool_migrate_dialogs.py` — Migrate Pool dialog problems/warnings/plan, origin-derived new-pool settings (Match origin pool defaults, blocksize, infra-vdev warning), scrub-block gate, handler guards (managed sources/holding pools), two-phase copy/cutover execution (incl. cutover catch-up steps, cutover-time layout abort, and the running-VM gate), iSCSI repair chaining; the two-scope Migrate entry (a dataset selection opens the Datasets scope without the scrub gate and never reads the Disks-page selector, the pool scope still refuses a root-pool selector, an interrupted migration is offered recovery first); human-scaled pool `alloc`/`free` parsing (`parse_zfs_bytes`); the single-volume running-VM check behind the Datasets page's live-disk refusal |
| `test_dataset_migrate` | `dataset_migrate.py` — names per route, the method decision, planning (children, unknown datasets, space per route), and interrupted-migration detection: Finish only from a verified copy, Roll back only with a kept copy, each phase's plain-language line; the space law per route (the largest copy, the sum with keep, ten percent headroom, an unknown free space blocks nothing) and a run with nothing to change refused |
| `test_dataset_migrate_dialogs` | `dataset_migrate_dialogs.py` — the scope's list and review with the typed-pool gate, the change handlers, the swap gate and the recovery dialog (buttons follow what is possible), the engine argv per action, the execution chain (properties, build, gate, swap), recovery runs, and the Datasets-page entry refusals; a cancel ends the chain, and the dataset properties come from one batched read with a per-dataset fallback |
| `test_pool_profiles` | `pool_profiles.py` — schema constants, profile property filtering and canonical `-o`/`-O` ordering, blocksize resolution/labels/below-recommendation, profile validation, origin pseudo-profile derivation, infra-vdev classification |
| `test_pool_profile_dialogs` | `pool_profile_dialogs.py` — pool profile manager (list, add, edit, builtin delete guard, reset) and editor (add/edit, builtin save-as-new, overwrite confirm/decline, validation), Disks-page action wiring |
| `test_pool_watch` | Per-pool dataset watch window |
| `test_pools_page` | Pools tab registry UI |
| `test_profile_integration` | Concurrent profile execution: disjoint datasets, same-dataset conflict, backup+prune serialization |
| `test_profile_manager` | Profile CRUD, update, name validation, listing, existence checks, lifecycle logging, condition defaults |
| `test_process_control` | `process_control.py` — the step-group helpers: a session leader names its own group, a process in another group is never a target, group members carry name/state/kernel wait, a vanished group has none, SIGTERM ends a whole group, and the stop-bound WARN lines |
| `test_profile_run` | `profile_run.py` — the GUI's supervisor for a Run Now child: output reassembly per stream (lines and markers split across reads), prompt markers become input events and never log lines, answers are written to the child's terminal as whole lines, and finishing closes the terminal once and withdraws held questions |
| `test_profile_runner` | Backup/offsite/restore/retention profile step building, the backup profile's rsync-step gates (a pull or the keys copy whose endpoint names a user
other than root is skipped with the field-naming WARN and fails the run rc=11, a dry run shows the same WARN, and `root@host:/path` runs as `host:/path`), rsync failure
diagnosis in headless runs, and the managed-pool run gates (step skip+WARN, restore abort, retention/scrub filtering, fail-closed pool listing); scrub-profile polling behavior
— the paused-only give-up WARN (pool names, rc=0), the wait deferral while another profile lock is held (`_other_profile_locks_held` flock probe, production 2026-11-15: the
06:00 backup's scrub-pause window outlasted the ten-minute patience), the single-write session-log regression for `_scrub_log`, and the lock-probe truth table
(held/free/stale/self-pid); the run's answer channel (headless, GUI-attached, and terminal runs: step stdin and environment, the unattended marker's lifecycle, marker relay and
its session-log lines) with a subprocess proof on a real pseudo-terminal that an attached step reads its answer from the channel while a headless step has none; the run's
record survives a launcher that goes away — a dead stderr pipe, a GUI killed while a question is held (the step's hangup is recognized and the run ends rc 9 with its log
lines), and a GUI lost while a quiet step ends; the lock caller every step environment carries (`ZFSLOCK_CALLER`, set by `main()` to the profile name; none outside a run) |
| `test_profile_runner_concurrency` | Per-profile advisory locks, duplicate-invocation suppression, and metadata |
| `test_profile_validation` | Backup/offsite profile scope-alignment checks |
| `test_private_xvfb` | `private_xvfb.py` teardown (SIGTERM and a reap; SIGKILL and a reap for a server that ignores it, proven on a real child), and that every realized check stops its display through the one helper |
| `test_restore_page` | Restore tab UI widgets, config load/collect (including `autoproceed` defaulting to `N` even when unanswered), auto-destination (managed pools only), advanced variables, and the managed-pool run gate |
| `test_restore_runner` | Restore destination computation and zfs-send-receive parameter mapping, including `autoproceed` reaching part one only (with blank/`None`/whitespace normalization) and both restore parts requesting intermediate snapshots |
| `test_retention_actions` | Retention tab action handlers, including the managed prune-pool defense-in-depth skip and `allow_offline_counterpart` propagation in ignore-retention prune only; a pool box without its text entry closes the Add Policy dialog without running it |
| `test_retention_page` | Retention Policies tab UI, the managed prune list (live health per row), the managed save gate, and the Advanced Prune Options `allow_offline_counterpart` control (tooltip, sensitivity gated on Ignore Retention Policies, dirty detection, save, and revert); a policy with Min Age set on a Retain Count of 0 raises no warning (the engine honors Min Age for that bucket) |
| `test_rewrite_handoff` | `rewrite_handoff.py` — the route list (the pool first, then each holding pool; only the routes with room; human-scaled `zpool list -H` free-space strings; every problem when none has; a parent reported once), the confirm dialog (Cancel is the default, the route picker only for several routes, the typed pool name enables Continue), and the hand-off's refusals (several pools, a pool root, the root-filesystem pool, an unmanaged pool, no route), recovery or deferral of a selected dataset's unfinished migration (single- and multi-dataset), and the request handed to the Migrate executor with every preset option |
| `test_rsync_paced_rsh_real` | Real-rsync checks of the paced transport `lib/rsync-paced-rsh` (real helper, real pacer, no mocks; skips when rsync is absent): a few bytes at `1K` finish at once (a pacer that waited for a full chunk would stall the protocol handshake), a paced copy meets an elapsed lower bound and stays byte-identical, nothing outlives the rsync that started it, the command `build_rsync_command` builds runs end to end, and the remote-to-remote shape still sees its `--bwlimit` forwarded on the server command line; a pull whose receiving rsync is stopped mid-file resumes intact (rsync hands its remote shell a non-blocking stdout, so the pacer must wait out the full socket, not die); nothing touches the network or anything outside a temporary directory — the real ssh leg is the ITF journey `j26-paced-pull-live-source` |
| `test_runner_factory` | Runner factory wiring for page runners |
| `test_runner_shim` | `runner.py` deprecation shim — legacy argument translation to pytest and deprecation notice |
| `test_schedule_page` | Schedule page path resolution, dirty tracking, condition field, the Run Now launch (the child's pseudo-terminal, hold marker, and package path; the unattached fallback and its WARN; a held question relayed through the run and the answer written to the terminal; child-watch handling and release of the run), fatal-fallback logging, async refresh, and next-run caching |
| `test_scrub_manager` | Scrub state parsing, queue/target management, priority ordering, tick logic, systemd timers, ZFS-native in-progress operation parsing, persistent event log (config-driven path), registry-gated external-scrub adoption, and the pool_actions scrub-button registry refusals plus the watch-window not-imported skip |
| `test_scrub_page` | Scrub page store schema, flicker-free refresh logic, drag-and-drop priority ordering, the Scan Line cell's `scan:`-label handling, and the managed-pool scrub-table scope |
| `test_session_log` | Per-run session log helpers (create, append, trailer, size cap) |
| `test_settings_actions` | Settings-menu backup/restore handlers in `zfsutilities_gui`: Backup Settings confirm, cancel, missing script, failure, launch failure, and timeout reporting; the `backup-settings` call contract (captured text decoded with `errors="replace"`, bounded by a timeout, exit code left to the caller) and the relay of both output streams without blank lines; Restore Settings list, pick, confirm, reload, and refresh — picker entries stay aligned with the well-formed listing lines, a listing failure or no backups warns, and a failed restore never reloads the config |
| `test_snapshot_naming` | `snapshot_naming.py` — the canonical UTC `Z` snapshot-name rules (aware, UTC, and naive datetimes; monthly, weekly, and daily buckets; the offsite label; ZFS-legal output) and the Python helper pinned against its bash twin (`snapname_timestamp` in `bin/bashinit`) on an epoch matrix |
| `test_survey_gui_probe` | the j22 GUI-leg probe (`tests/integrated/survey/gui_probe.py`) under bare-instance fakes: primary-view targeting across multi-table pages, bounded async-refresh waiting, catalog-driven role and composite dispatch, action/page/state ensure-preconditions (including accept-profile setup, multi-row targets, caps, artifact cleanup, and blocked-verdict fallthroughs), and resource-envelope sampling records — `mock_gtk` does not fit the probe's direct `self.Gtk` binding, so the suite fakes it |
| `test_survey_sample` | j22 function-survey sampler (`tests/integrated/survey`): the CLI universe manifest checked against `bin/` and the documented command set in both directions (stable ids, exact column counts), determinism, the at-least-half floor and fraction refusal, the response profiles, archive round-trip and drift reporting, GUI catalog view-target and ensure-precondition schema validation, the world axis (the closed variant list, default `lived-in`, an unset knob never conflicts on replay), and release-mode refusals |
| `test_survey_world` | j22 world planner (`tests/integrated/survey/world.py`): the lived-in ladder's determinism per (variant, seed, anchor), the digest document (thin keeps its formula), the product's bucket rules and over-retention prey clusters, the aged offsite pair clearing the minimum age across seed and anchor corners, and the pinned digest — a valid plan's digest never moves |
| `test_workload_profiles` | Workload profile property filtering, profile matching, apply plan, `zfs set` command building, warnings |
| `test_zfs_capabilities` | OpenZFS release-variation gating (incl. patch-level minimums such as `zfs_rewrite` at 2.3.4), receive-family min(userland, kmod) gating (the split-stack shapes), pool-feature cross-check parsing |
| `test_zfs_diagnostics` | `gui_helpers.diagnose_dataset_busy` — detects each known cause via mocked `subprocess.run`; the export scan (a backup zvol never matches a live LUN
or a running VM: matched by full `/dev/zvol` device path and `qm config` through the zfspool map, never by basename; clones and dormant resume tokens skipped, an active receive
caught; the batched targetcli scan cache, the nested-tree LUN map, and each VM's answer kept under its own ID through the cache) |
| `test_zfs_lock_manager` | `zfs_lock_manager` two-node lock behavior and stale-lock cleanup (including unverifiable holder scripts), the local-only `check_local` walk (never
the remote authority), holder listing for refusal messages, and the lock caller (the `caller` argument and its `ZFSLOCK_CALLER` default, normalization shared with the bash lock
manager, survival across a same-PID conversion, `list_active_locks`, refusal details, and the fourth `hold` argument of a forwarded lock) |
| `test_zfs_repository` | `zfs_repository.py` — ZFS/zpool subprocess isolation, importable-pool config parsing, zvol listing, `zpool create` (incl. RAID10 mirror pairs) and
pool-growth/migration command building (incl. incremental `from_snap`) and execution, the mount-order detectors (unreachable mounts, unmounted parents) with the destination
mount-chain gate, including its message for a dataset whose `canmount` cannot be read; `pool_covering_path` (deepest mounted dataset wins, a root-mounted pool covers every
path, an unmounted or off-ZFS path names no pool), `list_export_dataset_props`, and `get_properties_recursive`; property source and inherit,
device wait, kernel-message reading (15 s timeout, `TimeoutExpired` fallback, and its option list run past the installed `journalctl`), a dataset's newest snapshot, and the loop listing matched by device id (`None` on `losetup` error); `get_property_source` keeps an empty value empty |
| `test_zfsinfo` | Pool/dataset/snapshot info gathering with mocked `subprocess` |
| `test_zfsutilities_gui` | Main GUI window behavior, dashboard/scrub/pools/disks timer lifecycle, the Performance sampling timer's lifetime arming (never stopped on page changes; re-armed on interval change; removed at destroy; the tick samples on every page; switching to Performance refreshes once), log-font handler dispatch, and the info-panel search resync after a re-render (with its empty-query guard) |

Most Python suites are standard `unittest.TestCase` classes executed by
[pytest](https://docs.pytest.org/) with
[pytest-xdist](https://pytest-xdist.readthedocs.io/) parallelism — assertion failures get pytest's expected-vs-actual
diff output. A few suites (for example `test_golden`) use pytest fixtures
directly. `tests/run-tests` remains the single entry point for both
layers; `tests/python/runner.py` is a deprecated shim that forwards to
pytest for older invocations.

### Python Dependencies

- `pytest` and `pytest-xdist` — the test runner. Both are declared in
  `requirements-dev.txt`; install everything it lists with
  `python3 -m pip install -r requirements-dev.txt`.
- `pyyaml` — required only for `test_docs_integrity` (parses `mkdocs.yml`).
  It is declared in the same file.
- `git` — required only for `test_docs_integrity` (branch lookups, ignore
  checks, and the repository-root litter guard).
- `gi` — the GTK tests mock `gi.repository` so no display server is needed.

### Running Python Suites Directly

```bash
# All Python suites, parallel across CPUs (worker count auto-capped by
# available memory — each xdist worker peaks at ~600-900 MB; override with
# ZFSUTILITIES_PYTEST_JOBS=N)
python3 -m pytest tests/python -n auto -q

# Specific suite (fail-fast, short tracebacks)
python3 -m pytest tests/python/test_backup_config.py -x --tb=short

# Single-process run (definition order; useful for order-dependence checks)
python3 -m pytest tests/python -q

# Legacy entry points still work (runner.py prints a deprecation notice)
./tests/run-python-tests
./tests/run-python-tests test_backup_config

# Wrapper usage — answered by the wrapper itself, before the shim or pytest
./tests/run-python-tests --help
```

`--failures-only` has no exact pytest equivalent; it maps to `-q`, which
prints only failures plus the final summary.

GUI suites import their modules under `test_support.mock_gtk()`. Without
options, the first `mock_gtk()` context that imports a GUI module wins: the
module keeps that context's `Gtk`/`GLib` mocks for the rest of the session,
and each `Gtk.Widget()` returns one shared per-class mock whose call history
accumulates across every test that ran before. Tests must therefore not rely
on unittest's alphabetical method ordering and must not assert per-test call
counts on shared widget mocks without resetting them first; likewise, patch
attributes on the module object the code under test actually imported (e.g.
patch `gui_helpers.Gtk.MessageDialog` — via a module reference bound at the
test file's own import — not a re-imported copy).

For per-test module freshness, pass `fresh=True`: every loaded GUI module
(see `test_support.GUI_MODULES`) is evicted from `sys.modules` for the
duration of the context and restored on exit, so imports inside the context
bind the current context's mocks and call history starts empty — without
leaking a different module object to the rest of the session. Use it whenever
a test asserts on widget call counts or needs to patch a GUI module it did
not itself import. Helpers that re-import a GUI module (the `_import_*`
helpers several suites use) must always request freshness in one of two ways:
otherwise a GUI dependency cached with real bindings — for example
`gui_helpers` imported at collection time by a suite that uses real GTK —
leaks real Gtk into the re-imported module and crashes tests that hand mock
windows to real dialog constructors (`TypeError: could not convert value for
property 'transient_for' from MagicMock to GtkWindow`), or fails
mock-internals assertions outright (`Gtk.Entry.return_value` on the real
class). The two ways: whole-context `fresh=True`, or — when the helper needs
exactly one module fresh and the GUI import graph is cyclic (for example
`pools_page` ↔ `pool_actions`) — `import_gui_fresh("module")` inside a plain
`mock_gtk()` context, which evicts the closure for the import and restores
every other binding afterwards; wholesale `fresh=True` re-executes the whole
graph on every helper call and can trip over those cycles.

One binding-shape rule prevents the cross-suite flakes that only appear under
`pytest -n auto`: an in-function import of a GUI module must never run bare.
Inside a test or helper, either import under a `mock_gtk()` context (the
suite's own first import establishes the sticky binding), evict the module
with `sys.modules.pop` first, or use `import_gui_fresh`. A bare import binds
whatever the `sys.modules` cache happens to hold — real classes cached by
another suite's decorator-driven import, or a mock copy from another context
— and mixing the two fails in bizarre ways (`AttributeError: Attempting to
set unsupported magic method '__init__'`, `TypeError: isinstance() arg 2
must be a type`). `TestGiImportGuards` in `test_gui_infrastructure.py`
enforces this statically.

### Writing a New Python Suite

1. Create `tests/python/test_<modulename>.py`.
2. Import `unittest` and helpers from `test_support.py`.
3. Define `unittest.TestCase` subclasses.
4. Use `test_support` fixtures for config isolation, log capture, subprocess
   mocking, and GTK mocking.
5. If the suite uses a GTK-dependent module from `python/` without
   `mock_gtk()`, declare it in `tests/requirements.manifest` and guard it:
   `test_support.import_or_skip_gi("<module>")` (with
   `pytestmark = requires_gi`) for module-level imports, or
   `pytestmark = requires_gi` alone for GTK used only inside test bodies.
   A consistency check in `test_gui_infrastructure.py` enforces this.

Minimal example:

```python
import unittest
from test_support import temp_config_dir, capture_logs

import config_core


class TestMyFeature(unittest.TestCase):
    def test_loads_default(self):
        with temp_config_dir():
            cfg = config_core.load_config()
            self.assertIn("pools", cfg)


if __name__ == "__main__":
    unittest.main()
```

### Python Golden Files

The `golden` module (`tests/python/golden.py`) is the Python half of the
golden-file workflow (see "Golden Files" above):

```python
import golden

golden.check(self, step.command)  # list: one element per line
```

`golden.check(testcase, actual, name=None)` resolves the golden as
`tests/golden/<module>/<Class>.<test>.golden` (an explicit `name` overrides
the default) and raises `AssertionError` with a unified diff on mismatch.
With `UPDATE_GOLDEN=1` a differing golden is rewritten and the test is
skipped; identical content passes and leaves the file untouched.

In update mode, updated tests appear as skips; the harness 'skipped' total
then includes golden updates in addition to any environment skips.
Compare-mode skips are environment or marker skips only.

### Python Test Support Fixtures

`tests/python/test_support.py` provides shared infrastructure:

| Fixture | Purpose |
|---------|---------|
| `temp_config_dir()` | Overrides `CONFIG_PATH`, `CRON_FILE`, `SNAPFILE`, `OFFSITE_SNAPFILE`, `SESSION_LOG_DIR`, and advisory-lock paths to a temp directory |
| `mock_subprocess()` | Patches `subprocess.run` with a stateful mock that handles `zfs`, `zpool`, `rsync`, and `ssh` commands |
| `capture_logs()` | Captures `log_msg` output to a list for assertions |
| `capture_stderr()` | Captures `sys.stderr` to a string |
| `mock_gtk()` | Patches `gi.repository` with `MagicMock` so GUI modules import without a display |
| `import_gui_fresh(name)` | Inside a `mock_gtk()` context: evicts *name* and the whole GUI closure from `sys.modules`, then imports — guarantees the module binds to the *current* context's mocks instead of a stale copy cached by another suite |
| `import_or_skip_gi(name)` | Imports a GTK-dependent module at module level, skipping the whole suite cleanly when `gi` is unavailable |
| `requires_gi` | Module-level `pytest.mark.skipif` for suites that use GTK only inside test bodies |
| `check_pyyaml()` | Skips the current test if `pyyaml` is not installed |

### Dashboard Refresh-Thread Drain

`tests/python/conftest.py` installs an autouse fixture that wraps
`dashboard_page._dashboard_refresh_worker` so every refresh thread is
tracked, and after each test joins any still-running worker and resets
the iscsi/fence/pool-identity TTL caches to cold. A real-GUI test can
launch the real asynchronous dashboard refresh (the page-switch handler
does), and on hosts where the gather's ssh/zpool subprocesses time out
instead of failing fast, that worker's cache writes can land inside
later tests. The drain — not per-suite discipline — is what makes the
TTL-cache suites deterministic; the TTL suites additionally patch in a
private cache dict and a controlled `monotonic()` clock per test, so
their assertions depend on neither wall-clock time nor any shared
module state at all.

### Python Mock Subprocess

The `MockSubprocess` class tracks every call and returns canned output:

```python
from test_support import mock_subprocess

with mock_subprocess() as m:
    m.add_zpool_list([{"name": "tank", "health": "ONLINE"}])
    m.add_zfs_list([{"name": "tank/data", "used": "10G"}])
    # ... code that calls subprocess.run(...) ...
    self.assertEqual(len(m.calls), 2)
```

---

## Integration Tests with Real Pools

In addition to the mock-based bash and Python suites, the repository contains a
small real-pool integration suite:

```
tests/integration/test-zfs-send-receive-pools
```

This suite exercises `bin/zfs-send-receive` against actual ZFS pools. It is kept
separate from `tests/run-tests` because it requires root privileges and
dedicated test pools.

### Required Test Pools

The suite expects two local test pools. Defaults:

- Source: `zfstest1`
- Destination: `zfstest2`

Pool names are configurable via environment variables:

```bash
export ZFSUTILITIES_TEST_SRC_POOL=zfstest1
export ZFSUTILITIES_TEST_DST_POOL=zfstest2
sudo tests/integration/test-zfs-send-receive-pools
```

Only pools in the suite's explicit allow-list (`zfstest1`, `zfstest2`,
`zfstest3`) may be used. The suite refuses to run if a configured pool is not
in the allow-list or is not online.

### Creating Local Test Pools

On the development VM, `/dev/sdb` is a 75 GiB empty virtual disk. It can be
partitioned and used to create three small RAIDZ1 test pools:

```bash
# parted/partprobe are not part of a base Debian install.
apt-get install -y parted

# Create a GPT label and 15 ~5 GiB partitions.
parted -s /dev/sdb mklabel gpt
for i in {1..15}; do
    if [[ $i -eq 1 ]]; then
        start="1MiB"
    else
        start="$(( (i-1)*5120 ))MiB"
    fi
    if [[ $i -eq 15 ]]; then
        end="100%"
    else
        end="$(( i*5120 ))MiB"
    fi
    parted -a optimal -s /dev/sdb mkpart primary "${start}" "${end}"
done
partprobe /dev/sdb

# Create three RAIDZ1 pools.
zpool create -f zfstest1 raidz1 /dev/sdb1 /dev/sdb2 /dev/sdb3 /dev/sdb4 /dev/sdb5
zpool create -f zfstest2 raidz1 /dev/sdb6 /dev/sdb7 /dev/sdb8 /dev/sdb9 /dev/sdb10
zpool create -f zfstest3 raidz1 /dev/sdb11 /dev/sdb12 /dev/sdb13 /dev/sdb14 /dev/sdb15
```

Each pool reports roughly 24.5 GiB of raw space, yielding about 20 GiB of
usable space after RAIDZ1 parity. The integration suite still sets
`space_check_min_buffer=0` for its normal scenarios to keep the existing small-
transfer logic path. The space-check scenario itself verifies the skip behavior
by setting an artificially large buffer.

### Running the Integration Suite

```bash
sudo tests/integration/test-zfs-send-receive-pools
```

The suite skips cleanly with a stated reason when named via the harness on a
machine that lacks root or the test pools:

```bash
tests/run-tests tests/integration/test-zfs-send-receive-pools
# SKIPPED (missing: root test-pools) (test-zfs-send-receive-pools)
```

The suite:

- Skips cleanly with a message if not run as root.
- Validates pool names against the allow-list.
- Creates uniquely named test datasets for each scenario.
- Uses `trap` to destroy all test datasets on success and on failure.

After a run, verify that no test datasets remain:

```bash
zfs list -r zfstest1 zfstest2
```

### Scenarios Covered

| Scenario | What it exercises |
|----------|-------------------|
| Full copy to empty destination | `doincrementals='N'` two-step transfer: full copy of oldest snapshot + incremental catch-up to target |
| Full copy without intermediates | `doincrementals='N'` with `dointermediates='N'`: one full stream of the target; an older source snapshot stays behind |
| Full copy with intermediates | `doincrementals='N'` with `dointermediates='Y'`: the older source snapshot arrives with the target |
| Incremental copy with common snapshot | `doincrementals='Y'` with `dointermediates='Y'` |
| Incremental copy without intermediates | `doincrementals='Y'` with `dointermediates='N'` |
| Destination rollback | `handle_commsnap_rc` rc=16 with `autoproceed='Y'` |
| Resume token handling | Partial receive leaves a token; re-run resumes and completes |
| Space check skip | Large `space_check_min_buffer` causes skip |
| Clone dataset copy | Clone replicates as an independent dataset |

## Integrated End-User Testing

Beyond the mock-based suites and the real-pool integration suite above,
the repository includes an orchestrator (`tests/integrated/itf`) that
exercises the product as a first-time end user on disposable nested
guests in the base Proxmox test VMs — fresh install from a release or
dev tarball, install-over-leftovers, uninstall/reinstall, the two-node
install across a storage guest and a PVE-from-ISO compute guest on
separate base hosts, and installer failure paths (declined
prerequisite remediation, apt breaking mid-remediation) — under a
strict confinement guard for the base hosts, with `journey run
--rerun` replaying on the previous run's guests for fast re-verify
loops.  See
[Integrated Testing](integrated-testing.md) and
`tests/integrated/README.md`.

## Tips and Gotchas

### Bash

* **Log redirection** — `log_msg` output is redirected to a per-test log file by
`test-lib.sh` so the harness stays quiet.  Tests that need to assert on
`log_msg` output should read the file returned by `get_test_log_file()` (or
use `get_stderr_log()` from `test-zfs-send-receive-dryrun`).
* **Automatic `/tmp` cleanup** — every suite's per-PID artifacts
  (`/tmp/zfsutilities-test-<pid>.log`, `/tmp/mock_zfs_state_<pid>` and its lock
  file `/tmp/.mock_zfs_state_<pid>.lock`) are removed by an exit trap when the
  suite process ends.  A suite that failed or crashed keeps its log for
  post-mortem (the path is printed on stderr when it is retained, and the log's
  last line names the script and pid); green runs leave nothing behind.  A suite
  killed through an untrapped signal cannot run its exit trap, so sourcing
  `test-lib.sh` also sweeps away the mock state directories no suite uses.
  Liveness is read from the lock: the suite's own shell holds an `flock` on the
  lock file for its whole run, and the sweep removes a directory only while it
  holds that lock — never because a pid probe says the owner is gone.  A
  directory without a lock file (from before the lock existed, or one whose
  creation was interrupted) goes once it has stood unchanged for an hour.  A
  test that starts a child suite in order to make it fail reaps the child's
  log itself, as `test-test-lib` does.
* **Exit cleanup composes** — suites or scripts that need their own exit-time
cleanup must register it with `append_exit_trap '<command>'` (from
`bashinit`), never a bare `trap '<command>' EXIT`, which would silently
  discard everything registered earlier in the same shell.  `zfslock_init`
  already registers its lock release this way.
* **Exit traps of a sourced engine** — a suite that sources a script which
  arms exit cleanup with `append_exit_trap` (for example
  `archive-engine.sh`, sourced by `test-zfs-migrate-dataset`) must put the
  handler list back in its per-test reset:
  `_EXIT_TRAP_HANDLERS=("${saved_handlers[@]}")`, with the copy taken before
  the first reset.  Without it every test adds its cleanup to the same list,
  and the whole list fires at suite exit, after the mock world is gone.
* **Root check** — [rootcheck](../commands-and-modules/modules.md#rootcheck) is mocked to a no-op.  Any future suite that
legitimately requires root should check `$EUID` and call `test_skip` when
non-root.
* **Inner functions** — Functions defined *inside* another function (e.g.
`check_space_available` inside `send-receive`) become available for direct
testing **after** the outer function has been executed once.
* **Bash array scope** — Always declare and assign arrays on one line:
  `local arr=($@)`.  Splitting `arr=($@); local arr` can create an empty
array in bash 5.2.
* **Snapshot existence** — The `zfs list -t snapshot <name@snap>` mock returns
exit code 1 when the snapshot is not present in `_mock_zfs_snaps`, so scripts
that test existence with `! zfs list ...` work correctly.
* **Combined short options** — The mock parses `-Hp` as combined flags, so
  `zfs get -Hp -o value available pool` resolves the property and dataset
  correctly.
* **Status after assignment, never `|| rc=$?`** — a subshell on the left of
  `||` runs with errexit ignored, so `out="$(set -e; …)" || rc=$?` cannot
  observe an abort inside it — and a failing `read` in a loop then spins
  forever.  Assign first, read `$?` after:
  `out="$(set -e; …)"; rc=$?` (test-uninstall-zfsutilities carries the
  pattern).
* **Interactive prompts need the real `read` at least once** — mocking
  `read` as a function hides malformed prompt lines: F-049's prompt, split
  across two quoted arguments, aborted only under the real builtin
  ("not a valid identifier"), which the mocked tests never saw.  Cover
  each interactive prompt once through the real builtin over here-string
  stdin (`present_interactive_dialog <<< "2"` under `set -e`).
* **Transport mocks must model stdin behavior** — real ssh drains the
  invoking shell's stdin while the remote command runs, so the upgrade
  suite's ssh shim does `cat > /dev/null` on the connection establishment
  leg; without it the multi-host tests cannot see a regression of the
  `</dev/null` fence around that call (F-048).

### Python

- **Root runs cache bytecode outside the checkout.** On a workstation the
GUI and the sudo pytest legs run as root over a user-owned checkout, and a
root import with a missing or stale `.pyc` used to leave root-owned
`__pycache__` files behind — unwritable for the user and recurring after
every sweep. Both entry points redirect root bytecode caching to
`/var/cache/zfsutilities/pycache` when the process runs as root (the GUI
entry `python/zfsutilities_gui.py` via `_redirect_root_pycache()`, the
pytest bootstrap `tests/python/conftest.py` at import time), so root-owned
cache files do not appear in the tree. Override the location with
`ZFSUTILITIES_PYCACHE_DIR`; an interpreter-level `PYTHONPYCACHEPREFIX` is
respected and left alone (the container run keeps its own
`PYTHONDONTWRITEBYTECODE=1` setting). One residual: pytest writes
conftest's own rewritten `.pyc` before the conftest body runs, so a sudo
pytest leg that is the first import after a conftest.py edit can still
leave one root-owned `conftest...pyc` — remove it by hand.
- **Clear stale bytecode as a wrap-up practice.** `__pycache__` directories
are gitignored artifacts that Python regenerates on demand, but stale `.pyc`
files (for example a cache left behind by a renamed or deleted suite) can
cause phantom import or test behavior. Periodically removing all
`__pycache__` directories — a good development-cycle wrap-up step before the
final full test run — keeps the caches honest; the suite run regenerates only
what it needs.
* **Config isolation** — Always wrap config-mutating tests in
`temp_config_dir()` so they do not touch the real `/var/lib/zfsutilities/config.json`.
* **GTK mocking** — Use `mock_gtk()` as a context manager when importing any
module that touches `gi.repository.Gtk`. The mock provides enough structure
for `Window` subclasses to instantiate without a display.
* **Memory footprint** — Each pytest-xdist worker peaks at roughly 600-900 MB
(the full serial layer peaks under 1 GB). `tests/run-tests` caps the worker
count by `MemAvailable` (banner line `pytest-workers=N`; override with
`ZFSUTILITIES_PYTEST_JOBS=N`) so a full run cannot crowd a desktop browser
into an OOM kill. The count is taken after the
[run lock](#full-runs-take-the-machine-wide-run-lock), once the previous
full run has released its memory. If a run dies to the OOM killer anyway, check for leftover
trees first: interrupting the harness terminates its pytest tree, but runs
started directly with `pytest -n` leave nothing to clean up either — an
`execnet` worker exits when its controller dies.
* **Subprocess in background** — Some code spawns subprocesses with `&`.
Capturing output from a mock requires writing to a temp file from the mock
function and calling `wait` before reading it back.
* **Log capture** — `capture_logs()` intercepts `backup_config.log_msg()`
output. It works for both Python modules and bash scripts invoked via
`subprocess.run` because the bash `log_msg` writes to stderr, which can be
captured separately with `capture_stderr()`.
* **Linting** — Run `ruff check .` from the repository root before committing
Python changes. The Ruff configuration is in `pyproject.toml`.
