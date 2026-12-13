# Test Workflow

1.  Iterate small: run only the affected suites, never the full suite.
    - Bash: `tests/run-tests test-<name>`
    - Python: `pytest tests/python/test_<name>.py -x --tb=short`
2.  Never debug against a full-suite run. Reproduce the failure with the
    single failing suite first.
3.  Run the full `tests/run-tests` once, at the end, before responding.
4.  Full runs take a machine-wide run lock; a second full run from any lane waits with heartbeats
    (ZFSUTILITIES_RUNLOCK_WAIT=0 refuses).
5.  Full-suite runs: always capture the log first, then read selectively:
    tests/run-tests --log /tmp/zfs-run.log
># find failures
>grep -n "SUITE FAILED\|  FAIL" /tmp/zfs-run.log
># read the failing suite block by name
>sed -n '/Running: <suite-name>/,/^==========/p' /tmp/zfs-run.log
    NEVER rerun the full suite to "capture more output."
    If the failure isn't in the log, rerun only the affected single suite.
6.  Environment-caused failures (GTK/gi, pv, ZFS, root, test pools) are
    environment issues: say so and skip; never "fix" product code for them.
7.  No real `sleep` in new tests; use the env-overridable timing knobs.
    Soak suites are excluded from default runs.
8.  When a refactor legitimately changes expected output, regenerate golden
    files and review the diff; do not hand-repair assertions.
9.  Do not make any code changes while tests are running in the current development lane.
    If you do, cancel the tests that were running and rerun them after you've finished changing the        code.
10. Sleep for a maximum of 60 seconds. After a sleep, report the status and go back to
    sleep for up to 60 seconds and repeat as long as you have nothing to do at the moment.

## Integrated end-to-end validation (itf)

When a change affects the installer, upgrade flow, or any behavior best
judged through the real user surface, run a journey in
`tests/integrated` in addition to the unit suites — do not hand-build
scratch VMs or reason from unit mocks alone.

- `tests/integrated/itf journey list` — available journeys (fresh install,
  uninstall/reinstall, leftovers, baseline, two-node, guest-probe,
  unarchive iSCSI rebuild, prereq decline, apt failure, release upgrade,
  GUI payload e2e matrix, iSCSI storage-restore reconcile, iSCSI fence
  auto-recover).
- `tests/integrated/itf journey run <name>` — full run; clone-start
  journeys reach the post-install point in minutes (no OS reinstall).
- `tests/integrated/itf journey run <name> --rerun` — re-verify a fix on
  the previous run's guests (rollback to the staging checkpoint —
  `as-cloned` for clone-start journeys, `os-installed` for install-start
  ones; the clone/install is skipped).
- Launch long runs detached (`setsid nohup … &`), watch with
  `itf watch`, and never open a guest console while a run is active.
  Runs serialize themselves: the driver takes a machine-wide run lock
  (`journey run`, `template build`), so a concurrent second run — from
  any repo lane — waits with heartbeats instead of colliding on the
  shared HTTP port/base hosts. Check `itf status` (`== run lock ==`)
  before wondering why a launch is quiet; `ITF_RUNLOCK_WAIT=0` refuses
  instantly instead of waiting. A start also refuses (rc 2) while
  guests recorded by an INTERRUPTED run still exist on a base (a dev
  restart frees the lock but not the guests) — recover exactly as the
  refusal says: `journey run <same> --rerun` to reuse them, or
  `itf guest destroy` per leftover.
- Product defects found through journeys go to `tests/integrated/FINDINGS.md`
  with a repair-plan proposal — never fixed inside a guest.
- Overview and safety model: `tests/integrated/README.md` and
  `docs/docs/developer-guide/integrated-testing.md`.

## GUI payload e2e matrix

Payload-level changes (anything the GUI drives through
`offsite_runner`/`command_builders`/BackupRunner, or the strict-mode
orchestrators) get exercised by the payload e2e matrix instead of hand
smoke tests — real builders, real runner, real pools:

- Dev container (read-only layer): `share/dev/run-e2e-container`
- Dev host under sudo: `tests/python/test_offsite_e2e.py` +
  `tests/python/test_backup_payload_e2e.py` (full matrix on the host's
  zfstest pools)
- ITF guest (full matrix, disposable): journey `j11-payload-e2e`
- Scenarios live once in `tests/python/e2e_support.py`; add new payload
  behaviors there with the right level (`none`/`read`/`mutation`) and
  engine (`gui` input-hold protocol / `cli` protocol-off).
