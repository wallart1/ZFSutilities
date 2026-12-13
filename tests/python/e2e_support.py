"""e2e_support — shared machinery for GUI-payload end-to-end exercises.

Two frontends drive the same scenario matrix against real ZFS pools:

- ``tests/python/test_offsite_e2e.py`` and ``tests/python/test_backup_payload_e2e.py``
  run scenarios through the REAL BackupRunner (GLib main loop, pty stdin,
  input-hold protocol) — the exact engine the GUI uses.
- ``tests/integrated/e2e/payload-e2e-driver.py`` is a stdlib-only driver run
  inside ITF guests through PtyExecutor, which replicates BackupRunner's
  documented spawn semantics (pty stdin with echo off, merged
  stdout/stderr pipes, ``ZFSUTILITIES_LOG_INHERIT``/``ZFSUTILITIES_INPUT_HOLD``
  environment, marker interception).  Unprivileged containers cannot mutate
  ZFS (all dataset ioctls need CAP_SYS_ADMIN), so the guest is the
  full-matrix context; the container covers the dry-run and mechanics layer.

This module must stay stdlib-only so the guest driver can import it.
The scenario names and their capability level (``none`` / ``read`` /
``mutation``) are the single source of truth for both frontends.

Safety: scenarios only ever create and destroy datasets whose names start
with the per-run ``test-e2e`` prefix inside the allow-listed test pools
(zfstest1/2/3).  Pool structure and every pre-existing dataset are
untouched, and each scenario verifies it left nothing behind.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import os
import pty
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time
import uuid as uuidlib
from dataclasses import dataclass, field

import process_control
import session_log

# ---------------------------------------------------------------------------
# Repo layout (works from pytest and from the guest driver alike)
# ---------------------------------------------------------------------------

E2E_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.realpath(os.path.join(E2E_DIR, "..", ".."))
PYTHON_DIR = os.path.join(REPO_ROOT, "python")
BIN_DIR = os.path.join(REPO_ROOT, "bin")

if PYTHON_DIR not in sys.path:
    sys.path.insert(0, PYTHON_DIR)

# Repo modules used to build payloads.  The whole import chain of these
# four is stdlib-only, which is what lets the guest driver import them.
import command_builders
import offsite_runner
import restore_runner
from command_builders import BashStep

TEST_POOLS = ("zfstest1", "zfstest2", "zfstest3")
DATASET_PREFIX = "test-e2e"

# The config premise the payload scenarios assert, written once per
# process and pointed at by ZFSCONFIG_PATH (zfsconfig's documented
# override).  The payload side (zfscleanup/zfsretain/zfscheckagainst
# &c.) otherwise reads the live GUI config, so the scenarios would
# silently inherit whatever the operator's GUI last saved there —
# derived checkagainst rows from real backup steps once flipped the
# prune gate from prompting to silent on the dev host.  Pinned instead:
# the three test pools, the product's default retention buckets, and no
# checkagainst rows covering the test pools (the merged mapping is
# empty, so zfscheckagainst's legacy fallback — which names only
# production pools — applies and the test pools stay unmapped).
_payload_config_file = None


def payload_config_path():
    """Return the path of the harness-owned payload config, writing it
    on first use."""
    global _payload_config_file
    if _payload_config_file is None:
        import atexit
        import json
        import tempfile

        import config_migrations
        import feature_config

        fixture = {
            "config_version": config_migrations.CONFIG_VERSION,
            "pools": [
                {"name": pool, "offsite_candidate": pool == TEST_POOLS[-1]} for pool in TEST_POOLS
            ],
            "retention": {
                "default": [dict(b) for b in feature_config.DEFAULT_RETENTION],
            },
        }
        fd, _payload_config_file = tempfile.mkstemp(
            prefix="zfsu-e2e-payload-config-", suffix=".json"
        )
        with os.fdopen(fd, "w") as f:
            json.dump(fixture, f, indent=1)
        atexit.register(os.unlink, _payload_config_file)
    return _payload_config_file


def pin_payload_config(monkeypatch):
    """Run this test's payload children against the harness-owned config."""
    monkeypatch.setenv("ZFSCONFIG_PATH", payload_config_path())


def pin_payload_env(monkeypatch, tmp_path):
    """Isolate the payload children's ambient host state for one test.

    Extends pin_payload_config with the run-level state a payload reads:
    zfssnapbuild's per-caller nextsnap cache.  Unpinned, a leftover (the
    operator's GUI run, or an earlier scenario) makes the orchestrator
    payloads ask a "prior nextsnap was found" question, and the
    scenarios' single-prefeed prompt contracts time out.  The prefix
    env is zfssnapbuild's documented override for exactly this."""
    pin_payload_config(monkeypatch)
    monkeypatch.setenv("ZFSUTILITIES_RUN_NEXTSNAP_PREFIX", str(tmp_path / "nextsnap-"))


# Signatures that must never appear in a payload run: each is either a
# strict-mode abort, a missing helper, or a bash-level failure that the
# orchestrators are supposed to catch and report as clean FATALs instead.
STRICT_SIGNATURES = (
    "unbound variable",
    "unboundVariable",
    "command not found",
    "syntax error",
    "not found (program not found)",
    "No such file or directory",
)

# Input-hold protocol marker lines emitted by GUI bash payloads when
# ZFSUTILITIES_INPUT_HOLD=Y (see PtyExecutor's docstring): the payload
# prints "ZFSU-INPUT-REQ|<prompt>|[detail]" when it needs input and
# "ZFSU-INPUT-ACK|<prompt>|[detail]" once the reply is consumed.  The
# pattern anchors on the literal "ZFSU-INPUT-" prefix, captures the kind
# (REQ or ACK), then the pipe-delimited prompt id ([^|]+ so the id can
# never swallow a delimiter), then an optional third field (.*, free
# text, possibly empty).  Used with .search(), not .match(): a raw
# `read -rp` prompt prints without a trailing newline, so a marker can
# arrive glued to preceding prompt text on the same line.
_INPUT_MARKER_RE = re.compile(r"ZFSU-INPUT-(REQ|ACK)\|([^|]+)(?:\|(.*))?")


class E2EError(AssertionError):
    """Scenario assertion failure; the message is the report line."""


class BashinitMismatch(RuntimeError):
    """`~/bashinit` does not serve this checkout's helper functions."""


# ---------------------------------------------------------------------------
# Process helpers (thin subprocess wrappers, always captured)
# ---------------------------------------------------------------------------


def _run(cmd, check=True, timeout=120):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise E2EError(f"{shlex.join(cmd)} could not run: {exc}") from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise E2EError(f"{shlex.join(cmd)} failed rc={proc.returncode}: {detail[:500]}")
    return proc


def zfs(*args, check=True, timeout=120):
    return _run(["zfs", *args], check=check, timeout=timeout)


def zpool(*args, check=True, timeout=120):
    return _run(["zpool", *args], check=check, timeout=timeout)


def _stop_process_group(proc, timeout=30):
    """End a process started with its own session, children included, and
    reap it: TERM first, KILL if it has not exited after *timeout*."""
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=timeout)


@contextlib.contextmanager
def _payload_env(**variables):
    """Extra environment variables for the payload steps run inside the block.

    The engines read their tuning knobs as shell variables, so an exported
    name reaches them exactly as an operator's setting would.  Everything is
    restored on exit, an assertion failure included.
    """
    saved = {name: os.environ.get(name) for name in variables}
    os.environ.update(variables)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


# ---------------------------------------------------------------------------
# Capability detection
# ---------------------------------------------------------------------------


def euid_is_root():
    return os.geteuid() == 0


def zfs_tools_available():
    return bool(shutil.which("zfs")) and bool(shutil.which("zpool"))


def pools_online(names=TEST_POOLS):
    if not zfs_tools_available():
        return False
    proc = zpool("list", "-H", "-o", "name", check=False)
    if proc.returncode != 0:
        return False
    online = set(proc.stdout.split())
    return all(name in online for name in names)


_read_capable_cache = None
_mutation_capable_cache = None


def read_capable():
    """Root + zfs + the three test pools online (payload rootcheck needs root)."""
    global _read_capable_cache
    if _read_capable_cache is None:
        _read_capable_cache = euid_is_root() and pools_online()
    return _read_capable_cache


def mutation_capable():
    """True when dataset mutations are permitted (privileged context).

    Probed once by creating and destroying a canmount=off dataset inside
    zfstest1.  In an unprivileged container the create fails cleanly with
    EPERM and nothing is left behind.
    """
    global _mutation_capable_cache
    if _mutation_capable_cache is not None:
        return _mutation_capable_cache
    _mutation_capable_cache = False
    if not read_capable():
        return False
    probe = f"{TEST_POOLS[0]}/{DATASET_PREFIX}-cap-{os.getpid()}-{uuidlib.uuid4().hex[:6]}"
    if zfs("list", "-H", "-o", "name", probe, check=False).returncode == 0:
        return False  # name collision should be impossible; refuse to touch it
    if zfs("create", "-o", "canmount=off", probe, check=False).returncode != 0:
        return False
    _mutation_capable_cache = zfs("destroy", "-r", probe, check=False).returncode == 0
    return _mutation_capable_cache


# ---------------------------------------------------------------------------
# Dataset registry — every dataset a scenario touches is registered here
# ---------------------------------------------------------------------------


class DatasetRegistry:
    """Creates and tracks test datasets; cleanup destroys in reverse order."""

    def __init__(self, run_id=None):
        self.run_id = run_id or "{}-{}-{}".format(
            time.strftime("%Y%m%d%H%M%S"), os.getpid(), uuidlib.uuid4().hex[:6]
        )
        self._created = []  # creation order
        self._destroyed = False

    # -- naming ----------------------------------------------------------

    def name(self, pool, *parts):
        if pool not in TEST_POOLS:
            raise E2EError(f"pool {pool!r} is not in the e2e allow-list {TEST_POOLS}")
        return "/".join((pool, DATASET_PREFIX + "-" + self.run_id, *parts))

    # -- creation ----------------------------------------------------------

    def create(self, pool, *parts):
        """Create pool/test-e2e-<run>/parts with canmount=off (never mounts).

        ``-p`` creates the run's parent dataset too; the property applies
        to every level, so nothing in the fixture ever mounts.
        """
        name = self.name(pool, *parts)
        if zfs("list", "-H", "-o", "name", name, check=False).returncode == 0:
            raise E2EError(f"refusing to create: {name} already exists")
        zfs("create", "-p", "-o", "canmount=off", name)
        self._created.append(name)
        return name

    def create_volume(self, pool, *parts, size="16M"):
        """Create a test zvol (real block device, never needs a mount)."""
        name = self.name(pool, *parts)
        if zfs("list", "-H", "-o", "name", name, check=False).returncode == 0:
            raise E2EError(f"refusing to create: {name} already exists")
        zfs("create", "-p", "-V", size, name)
        self._created.append(name)
        return name

    def register(self, name):
        """Track a dataset the payload itself will create, for cleanup."""
        if name not in self._created:
            self._created.append(name)
        return name

    def snapshot(self, dataset, snap):
        zfs("snapshot", f"{dataset}@{snap.lstrip('@')}")

    def hold(self, snapshot, tag):
        zfs("hold", tag, snapshot)

    # -- teardown ----------------------------------------------------------

    @staticmethod
    def _release_holds(dataset):
        """Release every hold under *dataset* (test datasets only).

        The payloads protect snapshots with offsite-* holds; a plain
        ``zfs destroy -r`` fails with "dataset is busy" while they exist.
        """
        proc = zfs(
            "list",
            "-t",
            "snapshot",
            "-H",
            "-o",
            "name",
            "-r",
            dataset,
            check=False,
        )
        for snap in proc.stdout.split():
            holds = zfs("holds", "-H", snap, check=False)
            if holds.returncode != 0:
                continue
            for line in holds.stdout.splitlines():
                fields = line.split()
                if len(fields) >= 2:
                    zfs("release", fields[1], snap, check=False)

    def cleanup(self):
        if self._destroyed:
            return []
        self._destroyed = True
        leftovers = []

        def _destroy(name):
            """Release holds under *name* and destroy it.

            One retry for transient busy states. Returns an empty string
            when the dataset is gone afterwards (a parent's -r may already
            have taken a registered child — that is success, not failure);
            otherwise a short reason for the report.
            """
            self._release_holds(name)
            proc = zfs("destroy", "-r", name, check=False)
            if proc.returncode != 0 and dataset_exists(name):
                time.sleep(2)
                self._release_holds(name)
                proc = zfs("destroy", "-r", name, check=False)
            if not dataset_exists(name):
                return ""
            return (proc.stderr or proc.stdout or "").strip()[:120]

        for name in reversed(self._created):
            reason = _destroy(name)
            if reason:
                leftovers.append(f"{name} ({reason})")
        # Anything the payload created that the scenario forgot to register
        # still carries the run's unique prefix — find and destroy it too.
        # Deepest first, so parents never fail on surviving children.
        for name in sorted(self.residual_datasets(), key=lambda n: -n.count("/")):
            reason = _destroy(name)
            if reason:
                leftovers.append(f"{name} ({reason})")
        return leftovers

    def residual_datasets(self):
        """All datasets on the test pools carrying this run's prefix."""
        proc = zfs("list", "-H", "-o", "name", "-r", *TEST_POOLS, check=False)
        if proc.returncode != 0:
            return []
        prefix = f"/{DATASET_PREFIX}-{self.run_id}"
        return [line for line in proc.stdout.split() if prefix in line]


def assert_no_residuals(registry):
    residual = registry.residual_datasets()
    if residual:
        raise E2EError(f"datasets left behind: {', '.join(residual)}")


# ---------------------------------------------------------------------------
# ZFS assertions
# ---------------------------------------------------------------------------


def snapshot_exists(snapshot):
    return zfs("list", "-t", "snapshot", "-H", "-o", "name", snapshot, check=False).returncode == 0


def dataset_exists(dataset):
    return zfs("list", "-H", "-o", "name", dataset, check=False).returncode == 0


def holds_of(snapshot):
    proc = zfs("holds", "-H", snapshot, check=False)
    if proc.returncode != 0:
        return []
    return [line.split()[1] for line in proc.stdout.splitlines() if line.strip()]


def guid_of(snapshot):
    proc = zfs("get", "-Hpo", "value", "guid", snapshot, check=False)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def assert_snapshot(snapshot):
    if not snapshot_exists(snapshot):
        raise E2EError(f"expected snapshot {snapshot} does not exist")


def assert_no_snapshot(snapshot):
    if snapshot_exists(snapshot):
        raise E2EError(f"snapshot {snapshot} exists but must not")


def assert_dataset(dataset):
    if not dataset_exists(dataset):
        raise E2EError(f"expected dataset {dataset} does not exist")


def assert_hold(snapshot, tag):
    found = holds_of(snapshot)
    if tag not in found:
        raise E2EError(f"hold {tag!r} missing on {snapshot} (found: {found})")


def assert_no_hold(snapshot, tag):
    found = holds_of(snapshot)
    if tag in found:
        raise E2EError(f"hold {tag!r} unexpectedly present on {snapshot}")


def assert_guid_match(src_ds, dst_ds, snap):
    src_guid = guid_of(f"{src_ds}{snap}")
    dst_guid = guid_of(f"{dst_ds}{snap}")
    if not src_guid or src_guid != dst_guid:
        raise E2EError(f"GUID mismatch for {snap}: src={src_guid} dst={dst_guid}")


# ---------------------------------------------------------------------------
# Strict-signature scanner
# ---------------------------------------------------------------------------


def find_strict_signatures(output):
    found = []
    for signature in STRICT_SIGNATURES:
        if signature in output:
            found.append(signature)
    return found


# ---------------------------------------------------------------------------
# Step execution — StepResult + PtyExecutor
# ---------------------------------------------------------------------------


@dataclass
class StepResult:
    rc: int | None
    output: str
    cancelled: bool = False
    timed_out: bool = False
    prompts: list = field(default_factory=list)
    acks: list = field(default_factory=list)  # (request uuid, release reason or "")
    duration: float = 0.0
    # The step's process group id (RunnerExecutor only), for survivor checks.
    pgid: int | None = None

    def tail(self, lines=25):
        return "\n".join(self.output.splitlines()[-lines:])


class PtyExecutor:
    """Runs a BashStep with BackupRunner's documented spawn semantics.

    Mirrors ``BackupRunner._spawn_process``: the child is spawned as
    ``Popen(step.command, stdin=pty_slave, stdout=PIPE, stderr=STDOUT)`` with
    echo disabled on the pty and an environment carrying
    ``ZFSUTILITIES_LOG_INHERIT=Y``, ``PYTHONPATH`` plus the repo python dir,
    and — in GUI mode — ``ZFSUTILITIES_INPUT_HOLD=Y``.  ``ZFSU-INPUT-*``
    marker lines are intercepted (never recorded as output); every REQ is
    answered with the configured reply written to the pty master, exactly
    like the GUI's send_input.  ``answer=None`` answers nothing, so a held
    question runs out its time limit; ``extra_env`` adds to the step's
    environment (an attached profile run's bound and unattended marker).

    A scenario that asserts on a ``log_verb`` line passes
    ``msg_level="VERB"``: the product keeps VERB lines off the terminal
    unless ``ZFSUTILITIES_MSG_LEVEL`` asks for them, so the harness opts
    in the way an operator would.

    Two engine modes, each production-faithful for its scenario family:

    - ``input_hold=True`` (GUI payloads): the numbered-prompt protocol is
      on, matching the GUI runner.
    - ``input_hold=False`` (CLI orchestrators): the protocol is off, as in
      cron/terminal runs; prompts go to the pty directly and known ones are
      answered via *prefeed*.  A blocking prompt then hits the watchdog —
      the correct failure for an autoproceed flow that should not ask.

    Deviation from the GUI, by design: the child gets its own session so a
    hung step can be killed process-group-wide by the watchdog instead of
    wedging the driver.
    """

    def __init__(
        self,
        python_dir=PYTHON_DIR,
        timeout=300,
        answer="n",
        input_hold=True,
        extra_env=None,
    ):
        self.python_dir = python_dir
        self.timeout = timeout
        self.answer = answer
        self.input_hold = input_hold
        self.extra_env = dict(extra_env or {})
        # The run's unattended marker when the step's environment names one.
        self.marker_file = self.extra_env.get("ZFSUTILITIES_UNATTENDED_MARKER")

    # -- environment -------------------------------------------------------

    @staticmethod
    def ensure_bashinit():
        """The GUI payloads open with `source ~/bashinit`; make sure it exists
        and serves this checkout's helpers.

        A missing link is created here. One whose file is not this checkout's
        ``bin/bashinit`` raises `BashinitMismatch` instead of running: the
        payload would run this checkout's scripts with another checkout's
        helper functions, and its verdict would belong to neither tree.
        """
        link = os.path.expanduser("~/bashinit")
        here = os.path.join(BIN_DIR, "bashinit")
        if not os.path.lexists(link):
            os.symlink(here, link)
            return
        problem = bashinit_link_problem(link, here)
        if problem:
            raise BashinitMismatch(problem)

    def _child_env(self, msg_level=None):
        env = os.environ.copy()
        env["ZFSUTILITIES_LOG_INHERIT"] = "Y"
        if msg_level:
            env["ZFSUTILITIES_MSG_LEVEL"] = msg_level
        if self.input_hold:
            env["ZFSUTILITIES_INPUT_HOLD"] = "Y"
        else:
            env.pop("ZFSUTILITIES_INPUT_HOLD", None)
        if msg_level:
            env["ZFSUTILITIES_MSG_LEVEL"] = msg_level
        prior = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = os.pathsep.join([self.python_dir, prior]) if prior else self.python_dir
        env.update(self.extra_env)
        return env

    # -- execution ---------------------------------------------------------

    def run_step(self, step, timeout=None, prefeed="", msg_level=None):
        """Run *step*; *msg_level* opens the child's stderr message-level
        gate (ZFSUTILITIES_MSG_LEVEL) for the run, so a line the product
        logs below the default WARN floor reaches the output."""
        self.ensure_bashinit()
        timeout = timeout or self.timeout

        # BackupRunner runs step callbacks around the process; so does the
        # driver (the scrub-pause wrapper depends on them).
        callback_warnings = []
        if getattr(step, "pre_callback", None) is not None:
            try:
                step.pre_callback()
            except Exception as exc:
                callback_warnings.append(f"WARN: Pre-step callback failed: {exc}")

        master_fd, slave_fd = pty.openpty()
        try:
            attrs = termios.tcgetattr(master_fd)
            attrs[3] &= ~termios.ECHO
            termios.tcsetattr(master_fd, termios.TCSANOW, attrs)
        except termios.error:
            pass
        try:
            proc = subprocess.Popen(
                step.command,
                stdin=slave_fd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self._child_env(msg_level),
                start_new_session=True,
            )
        finally:
            os.close(slave_fd)

        if prefeed:
            try:
                os.write(
                    master_fd,
                    prefeed.encode() if prefeed.endswith("\n") else (prefeed + "\n").encode(),
                )
            except OSError:
                pass

        started = time.monotonic()
        deadline = started + timeout
        out_lines = []
        prompts = []
        acks = []
        buf = ""
        timed_out = False
        stdout_fd = proc.stdout.fileno()

        def _consume_line(line):
            # A raw `read -rp` prompt prints without a newline, so a marker
            # can arrive glued to prompt text; search anywhere in the line.
            marker = _INPUT_MARKER_RE.search(line)
            if marker:
                if marker.group(1) == "REQ":
                    prompts.append((marker.group(2), marker.group(3) or ""))
                    if self.answer is not None:
                        try:
                            os.write(master_fd, (self.answer + "\n").encode())
                        except OSError:
                            pass
                else:
                    acks.append((marker.group(2), marker.group(3) or ""))
                prefix = line[: marker.start()]
                if prefix:
                    out_lines.append(prefix)
                return
            out_lines.append(line)

        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                ready, _, _ = select.select([stdout_fd], [], [], min(0.2, remaining))
                if not ready:
                    if proc.poll() is not None:
                        continue  # drain buffered data until EOF below
                    continue
                chunk = os.read(stdout_fd, 8192)
                if not chunk:
                    break
                buf += chunk.decode("utf-8", errors="replace")
                *complete, buf = buf.split("\n")
                for line in complete:
                    _consume_line(line.rstrip("\r"))
            if buf:
                _consume_line(buf.rstrip("\r"))

            if timed_out:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    proc.kill()
            try:
                rc = proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                rc = proc.wait()
        finally:
            try:
                os.close(master_fd)
            except OSError:
                pass
            proc.stdout.close()

        if getattr(step, "post_callback", None) is not None:
            try:
                step.post_callback()
            except Exception as exc:
                callback_warnings.append(f"WARN: Post-step callback failed: {exc}")

        output = "\n".join(out_lines)
        if callback_warnings:
            output = "\n".join(callback_warnings) + "\n" + output
        return StepResult(
            rc=rc,
            output=output,
            timed_out=timed_out,
            prompts=prompts,
            acks=acks,
            duration=time.monotonic() - started,
        )


# ---------------------------------------------------------------------------
# The real-engine executor: the GUI's own BackupRunner
# ---------------------------------------------------------------------------


class SkipScenario(Exception):
    """A scenario cannot run in this context; the matrix records a SKIP."""


@contextlib.contextmanager
def real_glib_bound():
    """Yield the BackupRunner module with the real GLib bound, for one run.

    Needs no display, only the GLib binding: GLib.timeout_add drives the
    step watcher.  The module is the one every suite shares — ``br`` to
    test_backup_runner, ``backup_runner`` to the suites that patch it by
    name — and it is never replaced.  A copy imported under another
    suite's mock_gtk carries a mock GLib, so the real binding is swapped
    in here and the previous one restored after the run.  (Evicting and
    re-importing the module instead left every earlier holder referring to
    another object: a patch applied by name then never reached the code
    under test.)
    """
    try:
        import gi

        gi.require_version("GLib", "2.0")
        from gi.repository import GLib
    except (ImportError, ValueError) as exc:
        raise SkipScenario(f"the GLib binding is unavailable ({exc})") from exc
    backup_runner = importlib.import_module("backup_runner")
    previous = backup_runner.GLib
    backup_runner.GLib = GLib
    try:
        yield backup_runner, GLib
    finally:
        backup_runner.GLib = previous


class RunnerExecutor:
    """Runs one BashStep through the real BackupRunner, headless.

    The GUI's exact execution semantics: GLib main loop, pty stdin with echo
    off, the input-hold protocol, rc propagation, the 250 ms step check.
    Only this executor can exercise a GUI cancel, so every cancel scenario
    runs on it.  Every input-hold REQ is answered with the configured reply
    and recorded, exactly like an operator's dialog.
    """

    def __init__(self, label="Offsite backup", timeout=300, answer="n"):
        self.label = label
        self.timeout = timeout
        self.answer = answer

    def run_step(self, step, timeout=None, prefeed="", msg_level=None):
        """Run *step*; cancel the run once the output satisfies step.cancel_when.

        ``step.cancel_when(lines)`` is called with the output lines so far
        after each new line; its first True cancels the run the way the
        GUI's Cancel button does.  With ``step.cancel_delay`` (seconds) the
        cancel lands that long after the trigger line instead. The result
        carries the step's process group id as ``pgid`` for the survivor
        checks. *msg_level* opens the child's stderr message-level gate
        (ZFSUTILITIES_MSG_LEVEL) for the run; the step inherits this
        process's environment, so the gate is set here and restored after.
        """
        with real_glib_bound() as (backup_runner, GLib):
            return self._run(backup_runner, GLib, step, timeout, prefeed, msg_level)

    def _run(self, backup_runner, GLib, step, timeout, prefeed, msg_level):
        timeout = timeout or self.timeout
        cancel_when = getattr(step, "cancel_when", None)
        cancel_delay = getattr(step, "cancel_delay", 0.0)
        captured = []
        prompts = []
        done = {}
        watchdog = {"hit": False}
        pgid = {}
        armed = {}

        def cancel_now():
            if done:
                return
            pgid.setdefault("value", runner.process.pid if runner.process else None)
            runner.cancel()

        def on_input_event(runner, event, uuid, text=None):
            if str(event).lower() == "req":
                prompts.append((uuid, text or ""))
                runner.send_input(self.answer)

        runner = backup_runner.BackupRunner(
            log_func=captured.append,
            set_stdin_enabled_func=lambda enabled: None,
            label=self.label,
            input_event_func=on_input_event,
        )
        runner.set_steps([step])
        # Session logs go to a scratch directory and the rsync-log truncate
        # stays off: a run must not add to the host's own log set, and the
        # truncate is not what these scenarios test.
        log_dir = tempfile.mkdtemp(prefix="e2e-runner-")

        def _create_session_log_file():
            runner._session_log_file = session_log.create_session_log_file(
                runner._get_tab_type(), session_log_dir=log_dir
            )
            return runner._session_log_file

        runner._create_session_log_file = _create_session_log_file

        def _no_truncate():
            return None

        # start() calls the module's own truncate, not a method on the
        # runner: the name is replaced for exactly that call, and put back.
        saved_truncate = backup_runner._truncate_rsync_log
        backup_runner._truncate_rsync_log = _no_truncate

        def on_line(line):
            captured.append(line)
            if cancel_when is not None and not done and not armed and cancel_when(list(captured)):
                if cancel_delay <= 0:
                    cancel_now()
                else:
                    armed["at"] = time.monotonic()

        def on_cancel_tick():
            # A delayed cancel lands a fixed time after its trigger line, so
            # it hits a transfer that prints no progress of its own.
            if "at" in armed and time.monotonic() - armed["at"] >= cancel_delay:
                cancel_now()
                return False
            return True

        loop = GLib.MainLoop()

        def on_complete(cancelled=False, rc=None):
            done.update(cancelled=cancelled, rc=rc)
            if loop.is_running():
                loop.quit()

        def on_timeout():
            if not done:
                watchdog["hit"] = True
                cancel_now()
            return False

        started = time.monotonic()
        GLib.timeout_add(int(timeout * 1000), on_timeout)
        GLib.timeout_add(250, on_cancel_tick)
        runner.log = on_line
        runner.prepare_session_log()
        # The runner drops the path when the run ends; keep it for the log.
        log_path = runner._session_log_file
        had_gate = "ZFSUTILITIES_MSG_LEVEL" in os.environ
        saved_gate = os.environ.get("ZFSUTILITIES_MSG_LEVEL")
        if msg_level:
            os.environ["ZFSUTILITIES_MSG_LEVEL"] = msg_level
        try:
            runner.start(on_complete=on_complete)
            if prefeed:
                runner.send_input(prefeed.strip())
            if not done:
                loop.run()
        finally:
            backup_runner._truncate_rsync_log = saved_truncate
            if msg_level:
                if had_gate:
                    os.environ["ZFSUTILITIES_MSG_LEVEL"] = saved_gate
                else:
                    os.environ.pop("ZFSUTILITIES_MSG_LEVEL", None)
            if log_path and os.path.exists(log_path):
                with open(log_path) as fh:
                    captured.append(fh.read())
            shutil.rmtree(log_dir, ignore_errors=True)
        return StepResult(
            rc=done.get("rc"),
            output="\n".join(captured),
            cancelled=bool(done.get("cancelled")),
            timed_out=watchdog["hit"],
            prompts=prompts,
            duration=time.monotonic() - started,
            pgid=pgid.get("value"),
        )


# ---------------------------------------------------------------------------
# Payload helpers
# ---------------------------------------------------------------------------


def ensure_bashinit():
    PtyExecutor.ensure_bashinit()


def bashinit_link_problem(link=None, here=None):
    """Return why `~/bashinit` cannot serve this checkout's helpers, or None.

    The link is compared with this checkout's ``bin/bashinit`` by content,
    not by the name it points at: an installed copy of the same file serves
    a payload as well as the checkout does (the ITF guest runs one).
    """
    link = link or os.path.expanduser("~/bashinit")
    here = here or os.path.join(BIN_DIR, "bashinit")
    try:
        with open(link, "rb") as link_file, open(here, "rb") as here_file:
            served = link_file.read()
            expected = here_file.read()
    except OSError as exc:
        return f"~/bashinit cannot be compared with {here}: {exc}"
    if served == expected:
        return None
    return (
        f"~/bashinit serves {os.path.realpath(link)}, which differs from this "
        f"checkout's {here}; point the link at this checkout's bin/bashinit"
    )


def payload_skip_reason():
    """Return why the payload scenarios cannot be trusted here, else None.

    They need root and the three test pools, and their payloads open with
    ``source ~/bashinit``: when that link serves another checkout's helpers,
    a run mixes two trees and its verdict belongs to neither, so the suite
    is skipped rather than run.
    """
    if not read_capable():
        return "needs root + zfstest1/2/3 online (dev container or sudo)"
    return bashinit_link_problem()


def offsite_variables(**overrides):
    """OFFSITE_DEFAULTS variables, exactly as the GUI loads them."""
    from feature_config import OFFSITE_DEFAULTS

    variables = dict(OFFSITE_DEFAULTS["variables"])
    variables.update(overrides)
    return variables


def backup_variables(**overrides):
    """Backup-page variable set for build_send_receive_command."""
    variables = {
        "doincrementals": "Y",
        "dointermediates": "Y",
        "allow_destructive": "N",
        "receive_F_option": "F",
        "releaseholds": "N",
        "releaseholds_tags": "offsite-*",
        "autoresume": "Y",
        "verify_after_transfer": "Y",
        "transfer_rate_limit": "",
        "includes": "",
        "excludes": "",
        "startwith": "",
        "endwith": "",
        "label": "dailybackup",
    }
    variables.update(overrides)
    return variables


def restore_variables(**overrides):
    """RESTORE_DEFAULTS variables, exactly as the GUI loads them."""
    from feature_config import RESTORE_DEFAULTS

    variables = dict(RESTORE_DEFAULTS["variables"])
    variables.update(overrides)
    return variables


_ISSUED_SNAPS = set()


def fresh_snap(label="offsite"):
    """Real GUI snapshot-name generator, leaving the snapfile untouched.

    generate_offsite_snapshot_name() persists the name for the next GUI
    session; the e2e runs must not disturb that file on a dev host, so the
    previous content is saved and restored around the call.  In a fresh
    container the state/lock directories may not exist yet (the first
    payload's bashinit creates them); create them so the real generator —
    not the fallback — runs everywhere.

    The generator is minute-resolution; a scenario that generates several
    names within one minute would collide (the GUI never does — it
    generates once per run).  De-duplicate with a suffix that keeps the
    label prefix intact: commsnap matches by name, retention by label.
    """
    try:
        from paths import get_lock_dir, get_state_dir

        for directory in (get_lock_dir(), get_state_dir()):
            os.makedirs(directory, exist_ok=True)
    except (ImportError, OSError):
        pass
    try:
        from feature_config import OFFSITE_SNAPFILE, generate_offsite_snapshot_name
    except ImportError:
        name = _local_snap_name(label)
    else:
        saved = None
        had_file = os.path.exists(OFFSITE_SNAPFILE)
        if had_file:
            try:
                with open(OFFSITE_SNAPFILE, "rb") as fh:
                    saved = fh.read()
            except OSError:
                saved = None
                had_file = False
        try:
            name = generate_offsite_snapshot_name()
        except OSError:
            name = _local_snap_name(label)
        finally:
            try:
                if had_file and saved is not None:
                    with open(OFFSITE_SNAPFILE, "wb") as fh:
                        fh.write(saved)
                elif not had_file and os.path.exists(OFFSITE_SNAPFILE):
                    os.unlink(OFFSITE_SNAPFILE)
            except OSError:
                pass
    if name in _ISSUED_SNAPS:
        base = name
        n = 2
        while f"{base}-e2e{n}" in _ISSUED_SNAPS:
            n += 1
        name = f"{base}-e2e{n}"
    _ISSUED_SNAPS.add(name)
    return name


def _local_snap_name(label):
    from datetime import datetime, timezone

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    return f"@{label}-{ts}-s"


def build_offsite_step(
    source,
    dest,
    variables,
    nextsnap,
    includes="",
    excludes="",
    dryrun=False,
    sibling_steps=None,
    backup_dests=(),
):
    """The exact step object on_offsite_run builds for one GUI step."""
    return offsite_runner.build_offsite_step_command(
        source,
        dest,
        variables,
        BIN_DIR,
        nextsnap,
        includes,
        excludes,
        dryrun=dryrun,
        sibling_steps=sibling_steps,
        backup_dests=backup_dests,
    )


def build_backup_step(source, dest, variables, nextsnap, dryrun=False):
    """The exact step object the Backup page builds for one send/receive step."""
    return command_builders.build_send_receive_command(
        source, dest, variables, BIN_DIR, nextsnap, dryrun=dryrun
    )


def build_restore_step(source, dest, variables, dryrun=False, recursive=False):
    """The exact step object the Restore page's on_restore_run builds.

    The removequalifiers/destfs pair is computed the same way the page
    computes it (compute_restore_params over the chosen destination), so
    the payload under test is byte-for-byte the GUI's."""
    removequalifiers, destfs = restore_runner.compute_restore_params(source, dest)
    return restore_runner.build_restore_command(
        source,
        removequalifiers,
        destfs,
        BIN_DIR,
        variables,
        dryrun=dryrun,
        recursive=recursive,
    )


def build_prune_step(label, sr_steps, variables, dryrun=False):
    return command_builders.build_backup_prune_command(
        BIN_DIR, label, sr_steps, variables, dryrun=dryrun
    )


def build_rsync_step(source, dest, remote_log_path=None, excludes=None, rate_limit=""):
    return command_builders.build_rsync_command(
        source,
        dest,
        remote_log_path=remote_log_path,
        excludes=excludes,
        rate_limit=rate_limit,
    )


def _orchestrator_step(script, body, description, source_args=""):
    """Payload shape used for sourceable orchestrators (zfssend &c.).

    The double-quoted ``$mydir`` mirrors the GUI builders' payload text;
    *source_args* is appended to the source line for script-level
    orchestrators (zfsrestore) that parse their overrides from $1.
    """
    bash_script = (
        f'source ~/bashinit; bashinit; mydir="{BIN_DIR}"; '
        f'source "$mydir/{script}"' + (f" {source_args}" if source_args else "") + f"; {body}"
    )
    return BashStep(
        ["bash", "-c", bash_script],
        description,
        is_rsync=False,
        fatal=True,
    )


def dest_path_for(destfs, source_dataset):
    """send-receive's destination mapping (sourcefsremovequalifiers=0)."""
    return f"{destfs}/{source_dataset}"


# ---------------------------------------------------------------------------
# Harness — one per scenario
# ---------------------------------------------------------------------------


class Harness:
    """Bundles executor + registry + the assertion policy every scenario shares."""

    def __init__(self, executor, registry):
        self.executor = executor
        self.registry = registry
        self.last_output = ""

    def run(self, step, expect_rc=0, timeout=None, prefeed="", allow_prompts=False, msg_level=None):
        return self.run_with(
            self.executor, step, expect_rc, timeout, prefeed, allow_prompts, msg_level
        )

    def run_with(
        self,
        executor,
        step,
        expect_rc=0,
        timeout=None,
        prefeed="",
        allow_prompts=False,
        msg_level=None,
    ):
        """Run *step* through *executor* under the shared assertion policy.

        For a scenario whose production engine is not the frontend's: the
        lock-conflict scenarios run on the launch shape Run Now gives a
        step (``attached_executor``), whoever the frontend's executor is.
        *msg_level* opens the step's stderr message-level gate for the run:
        a scenario asserting on a line the product logs at VERB names
        ``"VERB"``, because the default gate keeps that line off the
        terminal (the session log always keeps it).
        """
        result = executor.run_step(step, timeout=timeout, prefeed=prefeed, msg_level=msg_level)
        self.last_output = result.output
        if result.timed_out:
            raise E2EError(f"step timed out (watchdog kill); output tail:\n{result.tail()}")
        if result.cancelled:
            raise E2EError(
                f"step ended cancelled (rc=9 lock-abort path); output tail:\n{result.tail()}"
            )
        if result.rc != expect_rc:
            raise E2EError(
                f"step rc={result.rc}, expected {expect_rc}; output tail:\n{result.tail()}"
            )
        signatures = find_strict_signatures(result.output)
        if signatures:
            raise E2EError(
                f"strict-mode signatures in output: {signatures}; output tail:\n{result.tail()}"
            )
        if result.prompts and not allow_prompts:
            raise E2EError(
                f"unexpected interactive prompt(s): {result.prompts}; output tail:\n{result.tail()}"
            )
        return result

    def require_output(self, result, needle):
        if needle not in result.output:
            raise E2EError(f"expected output to contain {needle!r}; output tail:\n{result.tail()}")


# ---------------------------------------------------------------------------
# Attached profile runs — the launch shape Run Now gives a step
# ---------------------------------------------------------------------------

# What profile_runner._run_command adds for a Run Now run: the bound on a
# held question and the file that marks the run unattended.  The values are
# short so a scenario stays brief; the two ZFSLOCK knobs shorten the lock
# manager's headless wait the same way tests/test-zfslockmanager does.
ATTACHED_BOUND_SECONDS = "2"
ATTACHED_HEADLESS_WAIT_SECONDS = "2"


class AttachedRun:
    """Context manager: an executor for one step launched as Run Now launches it.

    The step gets the input-hold protocol, the question bound, the unattended
    marker (a file in a private directory, removed afterwards), and a short
    headless lock wait.  *answer* is the reply written to every held question;
    ``None`` answers nothing, so a question runs out its bound.

    The frontend's executor is bypassed on purpose: the production engine of
    this family is the profile runner's launch (a pty and this environment),
    which the pty executor reproduces, not the tab runner.
    """

    def __init__(self, answer):
        self.answer = answer
        self.marker_file = None
        self._tmpdir = None

    def __enter__(self):
        self._tmpdir = tempfile.mkdtemp(prefix="zfsu-e2e-attached-")
        self.marker_file = os.path.join(self._tmpdir, "run.unattended")
        env = {
            "ZFSUTILITIES_INPUT_HOLD_TIMEOUT": ATTACHED_BOUND_SECONDS,
            "ZFSUTILITIES_UNATTENDED_MARKER": self.marker_file,
            "ZFSLOCK_HEADLESS_WAIT_SECONDS": ATTACHED_HEADLESS_WAIT_SECONDS,
            "ZFSLOCK_WAIT_INTERVAL": "0.5",
        }
        return PtyExecutor(answer=self.answer, input_hold=True, extra_env=env)

    def __exit__(self, *_exc):
        shutil.rmtree(self._tmpdir, ignore_errors=True)
        return False


def _lock_manager_env():
    """A child's environment for the bash lock plumbing: the payload's,
    minus the prompt protocol (a holder asks nothing)."""
    env = PtyExecutor()._child_env()
    env.pop("ZFSUTILITIES_INPUT_HOLD", None)
    for knob in ("ZFSUTILITIES_INPUT_HOLD_TIMEOUT", "ZFSUTILITIES_UNATTENDED_MARKER"):
        env.pop(knob, None)
    return env


_LOCK_MANAGER_PREAMBLE = (
    f"source {shlex.quote(os.path.join(BIN_DIR, 'bashinit'))}; bashinit; "
    f"source {shlex.quote(os.path.join(BIN_DIR, 'zfslockmanager'))}; "
    'mkdir -p "$zfslock_locks_dir" "$zfslock_pids_dir"'
)


def lock_is_free(dataset, lock_type="w"):
    """Ask the lock manager whether *dataset* can be locked now."""
    proc = subprocess.run(
        [
            "bash",
            "-c",
            (
                f"{_LOCK_MANAGER_PREAMBLE}; zfslock_init; "
                f"zfslock_check {shlex.quote(dataset)} {shlex.quote(lock_type)}"
            ),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        env=_lock_manager_env(),
        check=False,
    )
    return proc.returncode == 0


def _children_of(pid):
    """PIDs of *pid*'s direct children (Linux procfs); empty if it is gone."""
    try:
        with open(f"/proc/{pid}/task/{pid}/children") as fh:
            return [int(token) for token in fh.read().split()]
    except (OSError, ValueError):
        return []


class LockBlocker:
    """A background process holding one dataset's lock until released.

    It takes the lock the way a job does — bashinit's lock plumbing and the
    lock manager's own acquire — so a contender meets a real conflict with a
    live holder.  The holder's life is bounded; ``release()`` ends it sooner
    by ending its sleep, after which the lock manager's exit trap removes
    the lock.  Usable as a context manager: ``with LockBlocker(ds) as blocker:
    blocker.hold()``.
    """

    def __init__(self, dataset, lock_type="w", description="e2e lock blocker", lifetime=600):
        self.dataset = dataset
        # The trailing echo keeps the sleep a child of the holder, so the
        # sleep alone can be signalled and the holder then exits on its own.
        script = (
            f"{_LOCK_MANAGER_PREAMBLE}; zfslock_init; "
            f"zfslock_acquire {shlex.quote(dataset)} {shlex.quote(lock_type)} "
            f'{shlex.quote(description)}; rc=$?; echo "BLOCKER-RC=$rc"; '
            f"[[ $rc -eq 0 ]] && sleep {int(lifetime)}; echo BLOCKER-DONE"
        )
        self.proc = subprocess.Popen(
            ["bash", "-c", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=_lock_manager_env(),
            start_new_session=True,
        )

    def hold(self):
        """Wait (bounded) for the holder's report; fail unless it got the lock."""
        deadline = time.monotonic() + 15
        seen = b""
        fd = self.proc.stdout.fileno()
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.2)
            if not ready:
                if self.proc.poll() is not None:
                    break
                continue
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            seen += chunk
            # Regex: BLOCKER-RC=(\d+)
            # Purpose: Find the holder's acquisition report, the one line the
            #          blocker script prints after zfslock_acquire returns.
            # Group 1: Acquire status; 0 means the holder owns the lock
            # Examples:
            #   b"BLOCKER-RC=0"  -> match
            #   b"HOLDER-RC=0"   -> no match
            match = re.search(rb"BLOCKER-RC=(\d+)", seen)
            if match:
                rc = int(match.group(1))
                if rc != 0:
                    raise E2EError(
                        f"lock blocker could not take '{self.dataset}' (rc={rc}): "
                        f"{seen.decode(errors='replace')[-400:]}"
                    )
                return
        raise E2EError(
            f"lock blocker gave no acquisition report for '{self.dataset}': "
            f"{seen.decode(errors='replace')[-400:]}"
        )

    def release(self):
        """End the holder's sleep and wait (bounded) for its exit and release."""
        if self.proc.poll() is None:
            for child in _children_of(self.proc.pid):
                try:
                    os.kill(child, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait(timeout=15)
            raise E2EError(f"lock blocker for '{self.dataset}' would not exit")
        finally:
            self.proc.stdout.close()

    def __enter__(self):
        self.hold()
        return self

    def __exit__(self, *_exc):
        self.release()
        return False


# ---------------------------------------------------------------------------
# Scenario registry
# ---------------------------------------------------------------------------

# Entry: (name, function, level, engine)
#   level  — capability the scenario needs: "none" | "read" | "mutation"
#   engine — production-faithful execution mode: "gui" (input-hold protocol
#            on, like the GUI runner) | "cli" (protocol off, like cron/terminal)
SCENARIOS = []


def scenario(name, level="mutation", engine="gui"):
    if level not in ("none", "read", "mutation"):
        raise ValueError(f"bad scenario level: {level}")
    if engine not in ("gui", "cli", "runner"):
        raise ValueError(f"bad scenario engine: {engine}")

    def decorator(fn):
        SCENARIOS.append((name, fn, level, engine))
        return fn

    return decorator


def scenarios_matching(prefixes=None, level=None):
    matched = []
    for name, fn, lvl, engine in SCENARIOS:
        if prefixes and not name.startswith(tuple(prefixes)):
            continue
        if level and lvl != level:
            continue
        matched.append((name, fn, lvl, engine))
    return matched


def run_matrix(executor_factory, prefixes=None, levels=("none", "read", "mutation"), log=print):
    """Run the matrix through a fresh executor per scenario (driver entry).

    *executor_factory* is called with the scenario's engine name.
    """
    results = []
    for name, fn, level, engine in scenarios_matching(prefixes):
        if level not in levels:
            log(f"SKIP  {name} (level={level} not selected)")
            continue
        registry = DatasetRegistry()
        started = time.monotonic()
        try:
            fn(Harness(executor_factory(engine), registry))
            leftovers = registry.cleanup()
            if leftovers:
                raise E2EError(f"cleanup could not destroy: {leftovers}")
            assert_no_residuals(registry)
            log(f"PASS  {name} ({time.monotonic() - started:.1f}s)")
            results.append((name, True, ""))
        except E2EError as exc:
            registry.cleanup()
            log(f"FAIL  {name} ({time.monotonic() - started:.1f}s): {exc}")
            results.append((name, False, str(exc)))
        except SkipScenario as exc:
            registry.cleanup()
            log(f"SKIP  {name} (runner engine unavailable: {exc})")
            results.append((name, None, str(exc)))
        except Exception as exc:  # unexpected harness error — still a failure
            registry.cleanup()
            log(f"FAIL  {name} (harness error {type(exc).__name__}): {exc}")
            results.append((name, False, f"{type(exc).__name__}: {exc}"))
    failed = [name for name, ok, _ in results if ok is False]
    return results, failed


# ===========================================================================
# Scenarios — offsite GUI payload (the smoke-test reproduction matrix)
# ===========================================================================


@scenario("offsite-chain-step1-full-copy")
def offsite_chain_step1(h):
    """GUI offsite step 1: full copy with nested datasets and holds applied.

    This is the zfstest1->zfstest2 smoke-test step: nested datasets make the
    holds loop hit parent-and-child duplication (the 2026-10-24 hotfix shape).
    """
    src_parent = h.registry.create("zfstest1", "src")
    src_child = h.registry.create("zfstest1", "src", "child")
    snap = fresh_snap()

    step = build_offsite_step(src_parent, "zfstest2", offsite_variables(), snap)
    h.run(step)

    dst_parent = h.registry.register(dest_path_for("zfstest2", src_parent))
    dst_child = h.registry.register(dest_path_for("zfstest2", src_child))
    for src_ds, dst_ds in ((src_parent, dst_parent), (src_child, dst_child)):
        assert_snapshot(f"{src_ds}{snap}")
        assert_snapshot(f"{dst_ds}{snap}")
        assert_guid_match(src_ds, dst_ds, snap)
        # Payload convention: source snaps are held for the DEST pool,
        # dest snaps for the SOURCE pool.
        assert_hold(f"{src_ds}{snap}", "offsite-zfstest2")
        assert_hold(f"{dst_ds}{snap}", "offsite-zfstest1")


@scenario("offsite-first-copy-single-snapshot")
def offsite_first_copy_single_snapshot(h):
    """Offsite first copy: dointermediates='N' arrives as one snapshot.

    The source already carries an older dailybackup snapshot when the offsite
    step first copies it. No common snapshot exists, so the payload falls
    back to a full copy; that copy must bring the offsite snapshot alone —
    no oldest-snapshot base and no intermediates.
    """
    src = h.registry.create("zfstest1", "firstcopy")
    older = "dailybackup-2020-01-01T00:00Z-d"
    h.registry.snapshot(src, older)
    snap = fresh_snap()

    step = build_offsite_step(src, "zfstest2", offsite_variables(dointermediates="N"), snap)
    h.run(step)

    dst = h.registry.register(dest_path_for("zfstest2", src))
    assert_snapshot(f"{dst}{snap}")
    assert_guid_match(src, dst, snap)
    assert_hold(f"{dst}{snap}", "offsite-zfstest1")
    assert_no_snapshot(f"{dst}@{older}")


@scenario("offsite-chain-step2-held-source")
def offsite_chain_step2(h):
    """GUI offsite step 2: the zfstest2->zfstest3 chain shape.

    The source datasets are the previous step's DESTINATION, so they already
    carry offsite-* holds when the second step re-holds them for zfstest3 —
    the exact state in which the duplicate-hold hotfix was found.
    """
    src_parent = h.registry.create("zfstest1", "src")
    h.registry.create("zfstest1", "src", "child")
    snap1 = fresh_snap()

    step1 = build_offsite_step(src_parent, "zfstest2", offsite_variables(), snap1)
    h.run(step1)
    step1_dest_root = h.registry.register(dest_path_for("zfstest2", src_parent))

    snap2 = fresh_snap()
    # Step 2 sources the previous step's destination subtree (carries holds).
    step2 = build_offsite_step(step1_dest_root, "zfstest3", offsite_variables(), snap2)
    h.run(step2)

    dst_parent = h.registry.register(dest_path_for("zfstest3", step1_dest_root))
    dst_child = h.registry.register(dest_path_for("zfstest3", step1_dest_root) + "/child")
    for ds in (dst_parent, dst_child):
        assert_snapshot(f"{ds}{snap2}")
    # Step 2's source datasets were step 1's DESTINATION: their snap1
    # snapshots carry step 1's dest-side tag (offsite-zfstest1), and the
    # newly created snap2 gets step 2's source-side tag (offsite-zfstest3);
    # step 2's destination carries offsite-zfstest2.
    assert_hold(f"{step1_dest_root}{snap1}", "offsite-zfstest1")
    assert_hold(f"{step1_dest_root}{snap2}", "offsite-zfstest3")
    assert_hold(f"{dst_parent}{snap2}", "offsite-zfstest2")
    assert_guid_match(step1_dest_root, dst_parent, snap2)


@scenario("offsite-onward-leg-manifest-travel")
def offsite_onward_manifest_travel(h):
    """GUI onward leg: the zfssendoffsite step-4 shape.

    A step whose source is another step's destination must set
    property_manifest='N' (copies hold no local properties) and carry the
    existing zfsutilities-manifests dataset along as an ordinary dataset —
    holds included — while the destination grows NO capture store of its
    own.
    """
    # The step sources the backup ROOT itself, so the root is a real
    # registry dataset (first live exercise of this mutation scenario
    # caught the hole: a literal unprefixed root never exists — every
    # registry name carries the run's unique prefix).
    root = h.registry.create("zfstest1", "onward")
    live = h.registry.create("zfstest1", "onward", "live")
    h.registry.create("zfstest1", "onward", "live", "data")
    store = h.registry.create("zfstest1", "onward", "live", "zfsutilities-manifests")
    snap = fresh_snap()

    # The config says an earlier step wrote live's backups under root, so
    # this step hops root's copies onward to zfstest2.
    siblings = [{"active": True, "source": live, "dest": root}]
    step = build_offsite_step(
        root,
        "zfstest2",
        offsite_variables(),
        snap,
        includes="live/data",
        sibling_steps=siblings,
    )
    result = h.run(step)
    h.require_output(result, "property manifests travel via live/zfsutilities-manifests")

    dst_data = h.registry.register(dest_path_for("zfstest2", f"{root}/live/data"))
    dst_store = h.registry.register(dest_path_for("zfstest2", store))
    for src_ds, dst_ds in ((f"{root}/live/data", dst_data), (store, dst_store)):
        assert_snapshot(f"{src_ds}{snap}")
        assert_snapshot(f"{dst_ds}{snap}")
        assert_guid_match(src_ds, dst_ds, snap)
        assert_hold(f"{src_ds}{snap}", "offsite-zfstest2")
        assert_hold(f"{dst_ds}{snap}", "offsite-zfstest1")
    # The onward destination must not grow a capture store of its own:
    # capture would place it at <dest>/<source's first component>/
    # zfsutilities-manifests — the run-prefix component of the source.
    dest_capture_store = f"zfstest2/{root.split('/')[1]}/zfsutilities-manifests"
    if dataset_exists(dest_capture_store):
        raise E2EError(f"onward leg captured manifests ({dest_capture_store})")


@scenario("offsite-onward-dryrun", level="read")
def offsite_onward_dryrun(h):
    """Dry-run onward leg: capture disabled even with nothing to carry.

    The onward flag comes from the sibling-step shape alone, so this runs
    in read-only contexts: the payload must log the disabled-capture line
    and never log a Would-capture (property_manifest='N').
    """
    snap = fresh_snap()
    step = build_offsite_step(
        "zfstest1",
        "zfstest2",
        offsite_variables(),
        snap,
        dryrun=True,
        sibling_steps=[{"active": True, "source": "somewhere", "dest": "zfstest1"}],
    )
    result = h.run(step, allow_prompts=True)
    h.require_output(result, "property manifest capture disabled")
    if "Would capture" in result.output:
        raise E2EError("onward dry-run must not plan manifest capture")
    assert_no_snapshot(f"zfstest1{snap}")


@scenario("offsite-incremental-rerun")
def offsite_incremental(h):
    """Second GUI run with a fresh snapshot: incremental from the common snap."""
    src = h.registry.create("zfstest1", "inc")
    snap1 = fresh_snap()
    h.run(build_offsite_step(src, "zfstest2", offsite_variables(), snap1))
    dst = h.registry.register(dest_path_for("zfstest2", src))

    snap2 = fresh_snap()
    h.run(build_offsite_step(src, "zfstest2", offsite_variables(), snap2))
    assert_snapshot(f"{dst}{snap2}")
    assert_guid_match(src, dst, snap2)


@scenario("offsite-same-nextsnap-rerun")
def offsite_same_nextsnap(h):
    """Re-running a step with the same nextsnap: the skip path must be clean.

    The holds loop still runs and re-applies the same tags — the duplicate
    hold must be an INFO (rc 0), not an abort (the 2026-10-24 hotfix).
    """
    src = h.registry.create("zfstest1", "same")
    snap = fresh_snap()
    step = build_offsite_step(src, "zfstest2", offsite_variables(), snap)
    h.run(step)
    h.registry.register(dest_path_for("zfstest2", src))

    result = h.run(step)
    h.require_output(result, "already exists")
    assert_hold(f"{src}{snap}", "offsite-zfstest2")


def cancel_scrub_if_active(pool):
    """Best-effort scrub cancel so a scenario never leaves one running."""
    status = zpool("status", pool, check=False).stdout
    if "scrub in progress" in status or "scrub paused" in status:
        zpool("scrub", "-c", pool, check=False)


@scenario("offsite-dryrun", level="read")
def offsite_dryrun(h):
    """Dry-run mode against the zfstest1 pool root (read-only context).

    The pool root's snapshot state is whatever the operator's smoke runs
    left behind: with a common snapshot present the engine plans an
    incremental would-send; for a dataset with no snapshot at all the dry
    run plans the full copy a real run would make, without asking (the
    snapshot a real run creates is not there to be found).
    Both shapes must run clean with zero pool mutations — and this
    exercises the full sourcing chain under strict mode either way.
    """
    snap = fresh_snap()
    step = build_offsite_step("zfstest1", "zfstest2", offsite_variables(), snap, dryrun=True)
    result = h.run(step, allow_prompts=True)
    h.require_output(result, "Dry-run: Would create snapshot")
    h.require_output(result, "Dry-run: Would apply holds")
    if "Dry-run: Would send" not in result.output and "Skipping zfstest1" not in result.output:
        raise E2EError(
            f"unexpected dry-run shape (neither would-send nor decline-skip); "
            f"output tail:\n{result.tail()}"
        )
    # Whatever the pool root contains (operator leftovers included), a
    # dry run leaves no snapshot behind.
    assert_no_snapshot(f"zfstest1{snap}")


@scenario("offsite-rollback-scope-mismatch")
def offsite_rollback(h):
    """Destination ahead of source (scope mismatch): autoproceed rollback path.

    Exercises the rc=16 branch: offsite-* holds on the newer destination
    snapshots must be released, the destination rolled back, and the new
    snapshot transferred.
    """
    src = h.registry.create("zfstest1", "rb")
    snap1 = fresh_snap()
    h.run(build_offsite_step(src, "zfstest2", offsite_variables(), snap1))
    dst = h.registry.register(dest_path_for("zfstest2", src))

    # Destination-only newer snapshot with a foreign label, plus a hold that
    # the rollback must release before destroying it.
    extra = "@dailybackup-2020-01-01T00:00Z-d"
    h.registry.snapshot(dst, extra.lstrip("@"))
    h.registry.hold(f"{dst}{extra}", "offsite-zfstest1")

    snap2 = fresh_snap()
    result = h.run(build_offsite_step(src, "zfstest2", offsite_variables(), snap2))
    h.require_output(result, "rolling back")
    assert_no_snapshot(f"{dst}{extra}")
    assert_snapshot(f"{dst}{snap2}")
    assert_guid_match(src, dst, snap2)


@scenario("offsite-includes-excludes")
def offsite_includes_excludes(h):
    """Per-step dataset selection: only included datasets are copied."""
    root = h.registry.create("zfstest1", "sel")
    keep = h.registry.create("zfstest1", "sel", "keepme")
    drop = h.registry.create("zfstest1", "sel", "skipme")
    snap = fresh_snap()

    step = build_offsite_step(root, "zfstest2", offsite_variables(), snap, includes="keepme")
    h.run(step)

    dst_keep = h.registry.register(dest_path_for("zfstest2", keep))
    dst_drop = dest_path_for("zfstest2", drop)
    assert_snapshot(f"{dst_keep}{snap}")
    assert_no_snapshot(f"{dst_drop}{snap}")


@scenario("offsite-scrub-pause")
def offsite_scrub_pause(h):
    """pause_scrubs wrapper with a live scrub: pause before, resume after."""
    from scrub_manager import attach_step_scrub_callbacks

    src = h.registry.create("zfstest1", "scrub")
    snap = fresh_snap()
    step = build_offsite_step(src, "zfstest2", offsite_variables(), snap)
    messages = []
    attach_step_scrub_callbacks(
        step,
        src,
        "zfstest2",
        enabled=True,
        dry_run=False,
        log_func=lambda msg, **_kw: messages.append(msg),
    )

    zpool("scrub", "zfstest1")
    try:
        h.run(step)
    finally:
        # Never leave a scrub running or paused on the shared pool.
        cancel_scrub_if_active("zfstest1")
    joined = "\n".join(messages)
    if "Pausing scrub on 'zfstest1'" not in joined:
        raise E2EError(f"scrub pause did not run; callback messages: {joined}")
    dst = h.registry.register(dest_path_for("zfstest2", src))
    assert_snapshot(f"{dst}{snap}")
    # The resumed scrub must settle on the tiny pool within the poll budget.
    # A COMPLETED scan line still says "scrub repaired ...", so the exit
    # condition is the absence of in-progress/paused, not of "scrub".
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        scan_line = zpool("status", "zfstest1").stdout.split("scan:", 1)[-1].split("\n", 1)[0]
        if "scrub in progress" not in scan_line and "scrub paused" not in scan_line:
            break
        time.sleep(2)
    else:
        raise E2EError("scrub did not settle after resume within 120s")


@scenario("offsite-scrub-pause-dryrun", level="read")
def offsite_scrub_pause_dryrun(h):
    """Dry-run chain with the scrub-pause wrapper attached (read-only context).

    With no scrub running the callbacks take their not-scanning branch, so
    this proves the wrapper wiring never breaks the step in the same
    configuration the GUI runs it in.
    """
    from scrub_manager import attach_step_scrub_callbacks

    snap = fresh_snap()
    step = build_offsite_step("zfstest1", "zfstest2", offsite_variables(), snap, dryrun=True)
    attach_step_scrub_callbacks(
        step,
        "zfstest1",
        "zfstest2",
        enabled=True,
        dry_run=True,
        log_func=lambda msg, **_kw: None,
    )
    result = h.run(step, allow_prompts=True)
    h.require_output(result, "Dry-run: Would apply holds")


@scenario("offsite-resume-token")
def offsite_resume_token(h):
    """Partial receive leaves a resume token; the payload must resume it.

    The source is a zvol with real allocated blocks: a sparse or empty
    dataset's send stream is only a few hundred bytes, so the truncated
    prefix would land mid-header and fail before creating the destination.
    """
    src = h.registry.create_volume("zfstest1", "resume", size="16M")
    voldev = f"/dev/zvol/{src}"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not os.path.exists(voldev):
        time.sleep(0.5)
    if not os.path.exists(voldev):
        raise E2EError(f"zvol device {voldev} did not appear")
    _run(["dd", "if=/dev/urandom", f"of={voldev}", "bs=1M", "count=4"])

    base_snap = "@offsite-2020-01-01T00:00Z-s"
    h.registry.snapshot(src, base_snap.lstrip("@"))
    target = fresh_snap()
    h.registry.snapshot(src, target.lstrip("@"))
    dst = h.registry.register(dest_path_for("zfstest2", src))
    # The partial receive creates the leaf dataset; its parents must exist.
    dst_parent = dst.rsplit("/", 1)[0]
    zfs("create", "-p", "-o", "canmount=off", dst_parent)
    h.registry.register(dst_parent)

    # Partial receive: a deliberately truncated stream prefix into a
    # RESUMABLE receive (-s) leaves receive_resume_token on the destination.
    # Shell pipeline (the integration-suite pattern) so the sender dies on
    # SIGPIPE when head closes — no Python-side pipe management to deadlock.
    # The prefix must clear the stream header (a 200-byte cut fails before
    # the dataset is created; 64 KiB is mid-data for the 4 MiB zvol).
    _run(
        [
            "bash",
            "-c",
            "zfs send -cw {snap} | head -c 65536 | zfs receive -s -u {dst}".format(
                snap=shlex.quote(f"{src}{base_snap}"), dst=shlex.quote(dst)
            ),
        ],
        check=False,
    )
    token = zfs("get", "-Hpo", "value", "receive_resume_token", dst).stdout.strip()
    if not token or token == "-":
        raise E2EError("no resume token after partial receive")

    result = h.run(build_offsite_step(src, "zfstest2", offsite_variables(), target))
    h.require_output(result, "resume token")
    assert_snapshot(f"{dst}{target}")
    assert_guid_match(src, dst, target)


def _marked_by(marker):
    """Pids whose command line carries *marker* (this process left out)."""
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == os.getpid():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as fh:
                if marker.encode() in fh.read():
                    pids.append(int(entry))
        except OSError:
            continue
    return pids


def _cancel_left_nothing(h, result, what):
    """Assert a cancelled step left no process behind, in its group or out."""
    if not result.cancelled:
        raise E2EError(f"{what}: the run did not end as cancelled: {result.tail()}")
    if result.timed_out:
        raise E2EError(f"{what}: the cancel never ended the run (watchdog): {result.tail()}")
    if result.pgid is None:
        raise E2EError(f"{what}: the step's process group was never identified")
    members = process_control.group_members(result.pgid)
    if members:
        raise E2EError(f"{what}: processes outlived the cancel: {members}")
    if "# END: cancelled" not in result.output:
        raise E2EError(f"{what}: the session log has no cancelled trailer")


@scenario("runner-cancel-stops-pipeline", level="none", engine="runner")
def runner_cancel_stops_pipeline(h):
    """A GUI cancel ends the step shell and every process it started.

    No pools needed: a three-member pipeline in a transfer's shape (send,
    pacer, receive) blocks on an empty file, each member marked in argv.
    A 2026-12-04 production incident in miniature: cancel used to end the
    shell alone and leave the pipeline running.
    """
    marker = f"e2e-cancel-{uuidlib.uuid4().hex}"
    blocker = os.path.join(tempfile.mkdtemp(prefix="e2e-blocker-"), "blocker")
    with open(blocker, "w"):
        pass
    script = (
        f"echo pipeline-start; exec -a {marker}-send tail -f '{blocker}'"
        f" | exec -a {marker}-pace cat | exec -a {marker}-recv cat"
    )
    step = BashStep(["bash", "-c", script], "cancel: blocked pipeline")
    step.cancel_when = lambda lines: "pipeline-start" in lines
    # Harness.run treats a cancelled run as a failure; here it is the subject.
    result = h.executor.run_step(step)
    h.last_output = result.output
    try:
        _cancel_left_nothing(h, result, "cancel of a blocked pipeline")
        if _marked_by(marker):
            raise E2EError("pipeline members survived the cancel")
    finally:
        for pid in _marked_by(marker):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        shutil.rmtree(os.path.dirname(blocker), ignore_errors=True)


@scenario("runner-lock-caller", level="none", engine="runner")
def runner_lock_caller(h):
    """A step's dataset lock names the job that ran the step.

    No pools needed: a plain bash step sources the real lock manager, takes
    one lock in a private lock directory and prints the lock file it wrote.
    The real BackupRunner launched the step, so the file must carry the
    runner's job name as ``caller`` — the name the Dashboard's Held by
    column shows — beside the script name stale detection matches.
    """
    lock_root = tempfile.mkdtemp(prefix="e2e-lock-caller-")
    try:
        script = (
            # A private lock directory and local-only locking keep the
            # host's real locks and node configuration out of the exercise.
            f"export ZFSLOCK_DIR='{lock_root}' ZFSLOCK_REMOTE_DISABLED=1; "
            f'mydir="{BIN_DIR}"; source "$mydir/bashinit"; bashinit; '
            "source_helper zfslockmanager; "
            "zfslock_init && "
            'zfslock_acquire "e2e/runner-lock-caller" w "e2e caller check" && '
            'cat -- "$zfslock_id"'
        )
        step = BashStep(["bash", "-c", script], "lock caller: the job name in the lock file")
        result = h.run(step)
        record = next((line for line in result.output.splitlines() if '"caller"' in line), "")
        if not record:
            raise E2EError(f"no lock record in the step's output; {result.tail()}")
        data = json.loads(record)
        if data.get("caller") != h.executor.label:
            raise E2EError(
                f"lock caller is {data.get('caller')!r}, expected {h.executor.label!r}; "
                f"record: {record}"
            )
        # The script name stays in the record: stale detection matches it.
        if not data.get("script"):
            raise E2EError(f"lock record lost its script name: {record}")
    finally:
        shutil.rmtree(lock_root, ignore_errors=True)


@scenario("offsite-gui-cancel-stops-transfer", engine="runner")
def offsite_gui_cancel_stops_transfer(h):
    """Cancelling a GUI offsite mid-transfer stops zfs send, pacer and receive.

    A 2026-12-04 production incident: a cancelled offsite kept receiving for
    hours with the dataset lock gone.  Here a first, resumable transfer is
    paced slowly and cancelled from the GUI runner ten seconds in.  It must
    leave no process and a live resume token, and the rerun must resume the
    interrupted receive to completion.  (A resumed transfer cancelled again
    is F-055: the payload resumes without the resumable flag.)
    """
    src = h.registry.create_volume("zfstest1", "cancel", size="16M")
    voldev = f"/dev/zvol/{src}"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not os.path.exists(voldev):
        time.sleep(0.5)
    if not os.path.exists(voldev):
        raise E2EError(f"zvol device {voldev} did not appear")
    _run(["dd", "if=/dev/urandom", f"of={voldev}", "bs=1M", "count=4"])
    target = fresh_snap()
    h.registry.snapshot(src, target.lstrip("@"))
    dst = h.registry.register(dest_path_for("zfstest2", src))
    dst_parent = dst.rsplit("/", 1)[0]
    zfs("create", "-p", "-o", "canmount=off", dst_parent)
    h.registry.register(dst_parent)

    # 64 KiB/s paces the 4 MiB stream over about a minute, so a cancel ten
    # seconds after the transfer's announcement lands mid-stream: the
    # transfer prints no progress lines of its own.
    slow = offsite_variables(transfer_rate_limit="64K")
    step = build_offsite_step(src, "zfstest2", slow, target)
    # The full-copy path announces "Doing a full copy"; only the resume
    # path prints a "zfs receive" line.
    step.cancel_when = lambda lines: any(
        "INFO: zfs receive " in line or "INFO: Doing a full copy" in line for line in lines
    )
    step.cancel_delay = 10
    result = h.executor.run_step(step, timeout=120)
    h.last_output = result.output
    _cancel_left_nothing(h, result, "cancel of a paced offsite transfer")
    if _marked_by("pace_stream.py"):
        raise E2EError("a pacer survived the cancel")
    token = zfs("get", "-Hpo", "value", "receive_resume_token", dst).stdout.strip()
    if not token or token == "-":
        raise E2EError("the cancelled receive left no resume token")
    if dataset_exists(f"{dst}{target}"):
        raise E2EError("the cancelled transfer completed its snapshot anyway")

    # The rerun resumes the interrupted receive to a complete copy.
    rerun = h.run(build_offsite_step(src, "zfstest2", offsite_variables(), target))
    h.require_output(rerun, "resume token")
    assert_snapshot(f"{dst}{target}")
    assert_guid_match(src, dst, target)


@scenario("offsite-gui-cancel-stops-resumed-transfer", engine="runner")
def offsite_gui_cancel_stops_resumed_transfer(h):
    """A cancelled RESUMED transfer keeps its partial receive (F-055).

    The payload used to resume without the resumable flag, so an interrupted
    resume lost the whole partial dataset seconds later.  A partial receive
    is seeded, the resumed transfer is paced and cancelled ten seconds in,
    and the token must survive for the rerun to resume to completion.
    """
    src = h.registry.create_volume("zfstest1", "rcancel", size="16M")
    voldev = f"/dev/zvol/{src}"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not os.path.exists(voldev):
        time.sleep(0.5)
    if not os.path.exists(voldev):
        raise E2EError(f"zvol device {voldev} did not appear")
    _run(["dd", "if=/dev/urandom", f"of={voldev}", "bs=1M", "count=4"])
    base_snap = "@offsite-2020-01-01T00:00Z-s"
    h.registry.snapshot(src, base_snap.lstrip("@"))
    target = fresh_snap()
    h.registry.snapshot(src, target.lstrip("@"))
    dst = h.registry.register(dest_path_for("zfstest2", src))
    dst_parent = dst.rsplit("/", 1)[0]
    zfs("create", "-p", "-o", "canmount=off", dst_parent)
    h.registry.register(dst_parent)
    _run(
        [
            "bash",
            "-c",
            "zfs send -cw {snap} | head -c 65536 | zfs receive -s -u {dst}".format(
                snap=shlex.quote(f"{src}{base_snap}"), dst=shlex.quote(dst)
            ),
        ],
        check=False,
    )
    token = zfs("get", "-Hpo", "value", "receive_resume_token", dst).stdout.strip()
    if not token or token == "-":
        raise E2EError("no resume token after partial receive")

    slow = offsite_variables(transfer_rate_limit="64K")
    step = build_offsite_step(src, "zfstest2", slow, target)
    step.cancel_when = lambda lines: any("INFO: zfs receive -u" in line for line in lines)
    step.cancel_delay = 10
    result = h.executor.run_step(step, timeout=120)
    h.last_output = result.output
    _cancel_left_nothing(h, result, "cancel of a paced resumed transfer")
    # ZFS discards a non-resumable interrupted resume about two seconds
    # later; give it that long to prove the dataset is here to stay.
    time.sleep(3)
    token_after = zfs("get", "-Hpo", "value", "receive_resume_token", dst).stdout.strip()
    if not token_after or token_after == "-":
        raise E2EError("the cancelled resumed transfer lost its partial receive")
    if dataset_exists(f"{dst}{target}"):
        raise E2EError("the cancelled resumed transfer completed its snapshot anyway")
    rerun = h.run(build_offsite_step(src, "zfstest2", offsite_variables(), target))
    h.require_output(rerun, "resume token")
    assert_snapshot(f"{dst}{target}")
    assert_guid_match(src, dst, target)


# A resumed receive started OUTSIDE the payload and kept deliberately slow,
# standing in for the one an earlier run left behind.  argv: resume token,
# destination, rate in bytes per second, marker file.  The marker appears
# once the receiver has been handed the stream's first record — by then ZFS
# owns the destination, which is the state the scenario needs.
_LIVE_RECEIVE_PUMP = r"""
import os
import subprocess
import sys
import time

token, dst, rate, marker = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4]
sender = subprocess.Popen(["zfs", "send", "-t", token], stdout=subprocess.PIPE)
receiver = subprocess.Popen(["zfs", "receive", "-s", "-u", dst], stdin=subprocess.PIPE)
first = True
while True:
    data = os.read(sender.stdout.fileno(), 16384)
    if not data:
        break
    receiver.stdin.write(data)
    receiver.stdin.flush()
    if first:
        time.sleep(2)
        with open(marker, "w") as handle:
            handle.write("started\n")
        first = False
    time.sleep(len(data) / rate)
receiver.stdin.close()
sender.wait()
receiver.wait()
"""


@contextlib.contextmanager
def _live_receive(token, dst):
    """Yield the running slow resumed receive; end it on every exit.

    Yielded: the pump process — ``poll()`` tells whether it is still live.
    The rate leaves the 4 MiB fixture about four minutes from finishing, so
    the receive cannot complete under a scenario that runs for seconds.
    """
    scratch = tempfile.mkdtemp(prefix="e2e-live-receive-")
    marker = os.path.join(scratch, "started")
    pump_log = os.path.join(scratch, "pump.log")
    pump = None
    try:
        with open(pump_log, "w") as handle:
            pump = subprocess.Popen(
                [sys.executable, "-c", _LIVE_RECEIVE_PUMP, token, dst, "16384", marker],
                stdout=handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not os.path.exists(marker):
            if pump.poll() is not None:
                break
            time.sleep(0.5)
        if not os.path.exists(marker):
            with open(pump_log) as handle:
                detail = handle.read()[-500:]
            raise E2EError(f"the live receive did not start; pump output:\n{detail}")
        yield pump
    finally:
        _stop_process_group(pump)
        shutil.rmtree(scratch, ignore_errors=True)


@scenario("offsite-resume-refused-while-receive-live")
def offsite_resume_refused_while_receive_live(h):
    """A resume refused because a receive is still running is waited out.

    The shape of the December 2026 incident: an earlier receive never
    stopped, so ZFS refuses to start a second one on the same destination.
    The run must say so, wait a bounded time, set that dataset aside and
    finish the rest of the leg; once the receive is gone, the next run
    resumes and lands the snapshot.  Also asserts the ZFS facts the engine
    and the holds step lean on: the partial cannot be discarded while the
    receive is live, the dataset keeps its resume token throughout, and a
    hold (a receipt that the other pool has the snapshot) follows the data.
    """
    leg = h.registry.create("zfstest1", "leg")
    busy = h.registry.create_volume("zfstest1", "leg", "busy")
    later = h.registry.create_volume("zfstest1", "leg", "later")
    voldev = f"/dev/zvol/{busy}"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not os.path.exists(voldev):
        time.sleep(0.5)
    if not os.path.exists(voldev):
        raise E2EError(f"zvol device {voldev} did not appear")
    _run(["dd", "if=/dev/urandom", f"of={voldev}", "bs=1M", "count=4"])

    base_snap = "@offsite-2020-01-01T00:00Z-s"
    target = fresh_snap()
    h.registry.snapshot(busy, base_snap.lstrip("@"))
    h.registry.snapshot(busy, target.lstrip("@"))
    h.registry.snapshot(later, target.lstrip("@"))
    dst_busy = h.registry.register(dest_path_for("zfstest2", busy))
    dst_later = h.registry.register(dest_path_for("zfstest2", later))
    # The partial receive creates the leaf dataset; its parents must exist.
    # The step's includes select the two volumes only, so this parent is
    # never a destination the payload itself walks.
    dst_parent = dst_busy.rsplit("/", 1)[0]
    zfs("create", "-p", "-o", "canmount=off", dst_parent)
    h.registry.register(dst_parent)

    # The offsite-resume-token technique: a truncated stream prefix into a
    # resumable receive leaves receive_resume_token on the destination.
    _run(
        [
            "bash",
            "-c",
            "zfs send -cw {snap} | head -c 65536 | zfs receive -s -u {dst}".format(
                snap=shlex.quote(f"{busy}{base_snap}"), dst=shlex.quote(dst_busy)
            ),
        ],
        check=False,
    )
    token = zfs("get", "-Hpo", "value", "receive_resume_token", dst_busy).stdout.strip()
    if not token or token == "-":
        raise E2EError("no resume token after partial receive")

    step = build_offsite_step(leg, "zfstest2", offsite_variables(), target, includes="busy later")
    with (
        _live_receive(token, dst_busy) as pump,
        _payload_env(resume_live_receive_wait_seconds="6", resume_live_receive_poll_seconds="1"),
    ):
        result = h.run(step, timeout=120)
        h.require_output(result, f"WARN: Resume of {dst_busy} refused; a receive is still running")
        # Regex: a receive is still running \(pid \d+ \(
        # Purpose: The refusal names the running receive — the word "pid", a
        #          number, then the running time in parentheses (the label the
        #          engine builds from the process table).
        # Examples: "a receive is still running (pid 4242 (2h17m): zfs ..."
        #           -> match; "a receive is still running." -> no match.
        if not re.search(r"a receive is still running \(pid \d+ \(", result.output):
            raise E2EError(
                f"the refusal does not name the running receive; output tail:\n{result.tail()}"
            )
        h.require_output(result, "INFO: Waiting up to 6s for it to finish.")
        h.require_output(result, f"WARN: Skipping {dst_busy}; a receive is still running")
        h.require_output(result, "INFO: A later run resumes it from its token;")
        if pump.poll() is not None:
            raise E2EError("the live receive ended during the run; nothing was live to wait for")
        # Set aside, not failed: the rest of the leg landed, this one did not.
        assert_snapshot(f"{dst_later}{target}")
        assert_no_snapshot(f"{dst_busy}{base_snap}")
        assert_no_snapshot(f"{dst_busy}{target}")
        # Receipts follow the data: the copied dataset wears both holds, the
        # set-aside one none (retention reads a hold as "the other pool has
        # this snapshot").
        assert_hold(f"{later}{target}", "offsite-zfstest2")
        assert_hold(f"{dst_later}{target}", "offsite-zfstest1")
        assert_no_hold(f"{busy}{target}", "offsite-zfstest2")
        if _zfs_value(dst_busy, "receive_resume_token") in ("", "-"):
            raise E2EError("the set-aside dataset lost its resume token")
        # Restarting could not even start: the partial is busy while live.
        if zfs("receive", "-A", dst_busy, check=False).returncode == 0:
            raise E2EError("discarding the partial succeeded while a receive was live")
        if _zfs_value(dst_busy, "receive_resume_token") in ("", "-"):
            raise E2EError("the refused discard still removed the resume token")

        # The receive ends (killed, as an operator's cancel would end it):
        # the next run resumes what it left and lands the snapshot.
        _stop_process_group(pump)
        result = h.run(step, timeout=120)
    h.require_output(result, "resume token")
    assert_snapshot(f"{dst_busy}{base_snap}")
    assert_snapshot(f"{dst_busy}{target}")
    assert_guid_match(busy, dst_busy, target)
    assert_hold(f"{busy}{target}", "offsite-zfstest2")
    assert_hold(f"{dst_busy}{target}", "offsite-zfstest1")
    if _zfs_value(dst_busy, "receive_resume_token") != "-":
        raise E2EError("the resumed dataset still carries its resume token")


@scenario("offsite-negative-control", level="none")
def offsite_negative_control(h):
    """Harness red-proof: a deliberately broken payload must be caught."""
    broken = BashStep(
        ["bash", "-c", 'set -u; echo "value=${E2E_BUG_UNSET_VARIABLE}"'],
        "negative control: unbound variable",
        is_rsync=False,
        fatal=True,
    )
    result = h.executor.run_step(broken)
    if result.rc == 0:
        raise E2EError("negative control unexpectedly succeeded (rc=0)")
    if find_strict_signatures(result.output):
        return  # scanner caught it — the harness works
    raise E2EError(
        f"strict-signature scanner missed the unbound variable; output was:\n{result.tail()}"
    )


# ===========================================================================
# Scenarios — backup GUI payload + prune + rsync + strict-mode leaf scripts
# ===========================================================================


@scenario("backup-full-copy")
def backup_full_copy(h):
    """Backup-page payload: two-step full copy with verify."""
    src = h.registry.create("zfstest1", "bkfull")
    snap = fresh_snap()
    step = build_backup_step(src, "zfstest2", backup_variables(doincrementals="N"), snap)
    h.run(step)
    dst = h.registry.register(dest_path_for("zfstest2", src))
    assert_snapshot(f"{dst}{snap}")
    assert_guid_match(src, dst, snap)


@scenario("backup-incremental")
def backup_incremental(h):
    """Backup-page payload: incremental run off the common snapshot."""
    src = h.registry.create("zfstest1", "bkinc")
    snap1 = fresh_snap()
    h.run(build_backup_step(src, "zfstest2", backup_variables(), snap1))
    dst = h.registry.register(dest_path_for("zfstest2", src))

    snap2 = fresh_snap()
    h.run(build_backup_step(src, "zfstest2", backup_variables(), snap2))
    assert_snapshot(f"{dst}{snap2}")
    assert_guid_match(src, dst, snap2)


@scenario("backup-destructive-hold-preservation")
def backup_destructive(h):
    """allow_destructive full copy vs holds — both designed behaviors.

    1. A USER hold on the destination blocks destructive preparation
       (rc 8, WARN, destination left intact) — user holds are protection.
    2. A system-shaped offsite-* tag is released for the re-copy and then
       REAPPLIED by preserve_target_holds (capture/reapply) afterwards.
    """
    src = h.registry.create("zfstest1", "bkdest")
    snap1 = fresh_snap()
    h.run(build_backup_step(src, "zfstest2", backup_variables(doincrementals="N"), snap1))
    dst = h.registry.register(dest_path_for("zfstest2", src))

    user_tag = "e2e-user-hold"
    h.registry.hold(f"{dst}{snap1}", user_tag)
    snap2 = fresh_snap()
    h.registry.snapshot(src, snap2.lstrip("@"))
    step = build_backup_step(
        src,
        "zfstest2",
        backup_variables(doincrementals="N", allow_destructive="Y"),
        snap2,
    )

    # 1. The user hold must block the destructive re-copy.
    result = h.run(step, expect_rc=8)
    h.require_output(result, "still has holds")
    assert_snapshot(f"{dst}{snap1}")

    # 2. A system-shaped tag rides the capture/reapply path instead.
    zfs("release", user_tag, f"{dst}{snap1}")
    system_tag = "offsite-zfstest9"
    h.registry.hold(f"{dst}{snap1}", system_tag)
    h.run(step)
    assert_snapshot(f"{dst}{snap2}")
    assert_guid_match(src, dst, snap2)
    # The two-step full copy recreates snap1 (oldest as the base), and the
    # preserved tag must be back on it.
    assert_snapshot(f"{dst}{snap1}")
    assert_hold(f"{dst}{snap1}", system_tag)


@scenario("backup-prune")
def backup_prune(h):
    """Prune payload: zfscleanup over the backup's datasets, both sides.

    The checkagainst safety gate prompts before deleting snapshots whose
    pools are not in the (site-specific) checkagainst mapping — the test
    pools are unmapped by design, so the scenario answers "y" and asserts
    the gate actually fired before allowing the removals.
    """
    src = h.registry.create("zfstest1", "prune")
    snap = fresh_snap()
    h.run(build_backup_step(src, "zfstest2", backup_variables(doincrementals="N"), snap))
    dst = h.registry.register(dest_path_for("zfstest2", src))

    dated = [f"dailybackup-2020-01-0{day}T00:00Z-d" for day in (1, 2, 3, 4)]
    for ds in (src, dst):
        for day_snap in dated:
            h.registry.snapshot(ds, day_snap)

    h.executor.answer = "y"
    try:
        step = build_prune_step("dailybackup", [(src, "zfstest2")], backup_variables())
        result = h.run(step, allow_prompts=True)
    finally:
        h.executor.answer = "n"
    h.require_output(result, "retention")
    if not result.prompts:
        raise E2EError(
            "expected the checkagainst removal gate to prompt for the "
            "unmapped test pools; it never asked"
        )
    # With the gate answered, same-day dedup must have removed at least one
    # dated snapshot (they share a creation day) ...
    survivors = [d for d in dated if snapshot_exists(f"{src}@{d}")]
    if len(survivors) == len(dated):
        raise E2EError("no dated snapshot was pruned on the source")
    # ... while the offsite-labeled snapshot is untouched by the
    # dailybackup prune.
    assert_snapshot(f"{src}{snap}")


def _require_lock_released(h, dataset):
    """Post-condition of every blocker scenario: the holder's lock is gone."""
    if not lock_is_free(dataset):
        raise E2EError(f"the lock blocker left '{dataset}' locked")


def _lock_menu_step():
    """A bare lock-manager contender for one dataset; no pool is needed.

    The step prints the contender's return code: 2 when the menu's answer
    skipped the dataset, 1 when the conflict aborted it.  It sources this
    tree's bashinit by name (not the home-folder link), like the blocker,
    so the two always share one helper library.
    """
    dataset = f"zfstest1/{DATASET_PREFIX}-menu-{os.getpid()}-{uuidlib.uuid4().hex[:6]}"
    bashinit = shlex.quote(os.path.join(BIN_DIR, "bashinit"))
    body = (
        f"source {bashinit}; bashinit; "
        f'mydir="{BIN_DIR}"; source "$mydir/zfslockmanager"; zfslock_init; rc=0; '
        f'zfslock_wait_or_resolve "{dataset}" "w" "e2e menu contender" || rc=$?; '
        'echo "CONTENDER-RC=$rc"'
    )
    step = BashStep(["bash", "-c", body], "e2e: lock conflict menu", is_rsync=False, fatal=True)
    return step, dataset


def _one_menu_question(result):
    """Fail unless exactly the lock conflict menu was held; return its request id."""
    if len(result.prompts) != 1 or "Choice [W/R/S/A/F]" not in result.prompts[0][1]:
        raise E2EError(f"expected the lock conflict menu as the one question: {result.prompts}")
    return result.prompts[0][0]


@scenario("lock-menu-held-prompt", level="none")
def lock_menu_held_prompt(h):
    """The lock manager's conflict menu as one held question, answered `S`.

    Pool-free twin of lock-conflict-held-prompt: the launch shape is Run
    Now's, the menu arrives as a single held question, the reply `S` makes
    the contender report a skip, and the run stays attended.
    """
    step, dataset = _lock_menu_step()
    with LockBlocker(dataset, description="e2e menu holder"):
        with AttachedRun(answer="S") as executor:
            result = h.run_with(executor, step, timeout=60, allow_prompts=True)
            marked = os.path.exists(executor.marker_file)
    request_id = _one_menu_question(result)
    if result.acks != [(request_id, "")]:
        raise E2EError(f"question not released as answered: {result.acks}")
    h.require_output(result, "CONTENDER-RC=2")
    h.require_output(result, "e2e menu holder")
    if "No answer within" in result.output:
        raise E2EError(f"an answered question was reported unanswered:\n{result.tail()}")
    if marked:
        raise E2EError("an answered question marked the run unattended")


@scenario("lock-menu-unanswered", level="none")
def lock_menu_unanswered(h):
    """The same menu with nobody answering: the run goes on unattended.

    Pool-free twin of lock-conflict-unattended: the question runs out its
    bound and is released as `unanswered`, the marker is written, the
    lock manager waits its bounded headless wait, and the contender reports
    an abort.
    """
    step, dataset = _lock_menu_step()
    started = time.monotonic()
    with LockBlocker(dataset, description="e2e menu holder"):
        with AttachedRun(answer=None) as executor:
            result = h.run_with(executor, step, timeout=60, allow_prompts=True)
            # Read before the context ends: it owns the marker's directory.
            marked = os.path.isfile(executor.marker_file)
    elapsed = time.monotonic() - started
    request_id = _one_menu_question(result)
    if result.acks != [(request_id, "unanswered")]:
        raise E2EError(f"question not released as unanswered: {result.acks}")
    h.require_output(result, f"No answer within {ATTACHED_BOUND_SECONDS}s; continuing unattended")
    if not marked:
        raise E2EError("an unanswered question wrote no unattended marker")
    h.require_output(result, "CONTENDER-RC=1")
    h.require_output(result, f"waited {ATTACHED_HEADLESS_WAIT_SECONDS}s")
    # Bound, then headless wait: not sooner, and never unbounded.
    least = int(ATTACHED_BOUND_SECONDS) + int(ATTACHED_HEADLESS_WAIT_SECONDS)
    if elapsed < least or elapsed > 30:
        raise E2EError(f"run took {elapsed:.1f}s; expected {least}s or a little more")


def _conflicting_backup_step(h):
    """A backup send/receive step whose source dataset is locked by a holder.

    Returns (step, source dataset, blocker). The lock manager meets the
    conflict on the source lock, before anything is sent.
    """
    src = h.registry.create("zfstest1", "lkconf")
    step = build_backup_step(src, "zfstest2", backup_variables(doincrementals="N"), fresh_snap())
    blocker = LockBlocker(src, description="e2e holder of the source lock")
    blocker.hold()
    return step, src, blocker


@scenario("lock-conflict-held-prompt")
def lock_conflict_held_prompt(h):
    """A Run Now step meets a lock conflict and its question is answered.

    The launch shape is Run Now's (pty, prompt protocol, question bound).
    The lock manager's menu arrives as one held question carrying the choice
    prompt; the reply `S` skips the dataset, nothing is sent, and the step
    ends rc=0. The run stays attended: no unattended marker is written.
    """
    step, src, blocker = _conflicting_backup_step(h)
    try:
        with AttachedRun(answer="S") as executor:
            result = h.run_with(executor, step, timeout=90, allow_prompts=True)
            # Read before the context ends: it owns the marker's directory.
            marked = os.path.exists(executor.marker_file)
    finally:
        blocker.release()
    _require_lock_released(h, src)
    if len(result.prompts) != 1:
        raise E2EError(f"expected one held question, got {result.prompts}")
    if "Choice [W/R/S/A/F]" not in result.prompts[0][1]:
        raise E2EError(f"held question is not the lock conflict menu: {result.prompts[0]!r}")
    if result.acks != [(result.prompts[0][0], "")]:
        raise E2EError(f"question not released as answered: {result.acks}")
    h.require_output(result, f"Skipping dataset {src} (lock conflict on source)")
    h.require_output(result, "e2e holder of the source lock")
    if "No answer within" in result.output:
        raise E2EError(f"an answered question was reported unanswered:\n{result.tail()}")
    if marked:
        raise E2EError("an answered question marked the run unattended")
    dest = dest_path_for("zfstest2", src)
    if zfs("list", "-H", "-o", "name", dest, check=False).returncode == 0:
        h.registry.register(dest)
        raise E2EError(f"a skipped dataset was still sent to {dest}")


@scenario("lock-conflict-unattended")
def lock_conflict_unattended(h):
    """The same conflict with nobody answering: the run goes on unattended.

    The held question runs out its short bound: the helper releases it with
    the reason `unanswered`, writes the unattended marker, and says so with
    a WARN. The lock manager then takes its bounded headless wait instead of
    the menu's unbounded one, and the step ends with the lock-abort code (9).
    """
    step, src, blocker = _conflicting_backup_step(h)
    started = time.monotonic()
    try:
        with AttachedRun(answer=None) as executor:
            result = h.run_with(executor, step, expect_rc=9, timeout=90, allow_prompts=True)
            # Read before the context ends: it owns the marker's directory.
            marked = os.path.isfile(executor.marker_file)
    finally:
        blocker.release()
    elapsed = time.monotonic() - started
    _require_lock_released(h, src)
    if len(result.prompts) != 1 or "Choice [W/R/S/A/F]" not in result.prompts[0][1]:
        raise E2EError(f"expected the lock conflict menu as the one question: {result.prompts}")
    if result.acks != [(result.prompts[0][0], "unanswered")]:
        raise E2EError(f"question not released as unanswered: {result.acks}")
    h.require_output(result, f"No answer within {ATTACHED_BOUND_SECONDS}s; continuing unattended")
    if not marked:
        raise E2EError("an unanswered question wrote no unattended marker")
    h.require_output(result, "Backup operation aborted due to lock conflict on source")
    h.require_output(
        result,
        f"waited {ATTACHED_HEADLESS_WAIT_SECONDS}s",
    )
    # Bound, then headless wait: not sooner, and never unbounded.
    least = int(ATTACHED_BOUND_SECONDS) + int(ATTACHED_HEADLESS_WAIT_SECONDS)
    if elapsed < least or elapsed > 60:
        raise E2EError(f"run took {elapsed:.1f}s; expected {least}s or a little more")
    dest = dest_path_for("zfstest2", src)
    if zfs("list", "-H", "-o", "name", dest, check=False).returncode == 0:
        h.registry.register(dest)
        raise E2EError(f"an aborted dataset was still sent to {dest}")


@scenario("restore-manifest-replay")
def restore_manifest_replay(h):
    """Restore-page payload: the backup's manifest replays onto the copy.

    A Backup-page step captures the source's local settings into the
    manifest store; the Restore tab's payload (the exact step
    on_restore_run builds) must receive the copy and then replay every
    captured setting — the replay step inside the same GUI payload,
    after Part 2's transfer.
    """
    src = h.registry.create("zfstest1", "restmr")
    zfs("set", "compression=lz4", "com.e2e:prop=marker", src)
    snap = fresh_snap()
    h.run(build_backup_step(src, "zfstest2", backup_variables(doincrementals="N"), snap))
    copy = h.registry.register(dest_path_for("zfstest2", src))

    dst = f"zfstest3/{src.split('/')[-1]}"
    step = build_restore_step(copy, dst, restore_variables())
    # Part 1 of the restore payload runs autoproceed="N" — the GUI's
    # deliberate operator gate before the destructive full copy; the
    # scenario answers it like the GUI runner would. The replay line is a
    # VERB one, off the terminal under the default gate.
    result = h.run(step, allow_prompts=True, msg_level="VERB")
    h.require_output(result, "VERB: Replayed")
    restored = h.registry.register(dst)
    assert_snapshot(f"{restored}{snap}")
    for prop, want in (("compression", "lz4"), ("com.e2e:prop", "marker")):
        got = zfs("get", "-Hpo", "value", "-s", "local", prop, restored).stdout.strip()
        if got != want:
            raise E2EError(f"{restored} {prop}={got} after replay (wanted {want})")


@scenario("restore-receive-encrypted")
def restore_receive_encrypted(h):
    """Restore-page payload: Receive as encrypted end to end.

    The payload must carry receive_encryption/receive_keylocation (and
    propmanifest_skip_keylocation, with replay on) so the initial
    receive creates the destination as an encrypted dataset wearing the
    restore key — loaded by the receive itself — while the captured
    properties still replay onto it.
    """
    src = h.registry.create("zfstest1", "restenc")
    zfs("set", "compression=gzip", "com.e2e:prop=marker", src)
    snap = fresh_snap()
    h.run(build_backup_step(src, "zfstest2", backup_variables(doincrementals="N"), snap))
    copy = h.registry.register(dest_path_for("zfstest2", src))

    dst = f"zfstest3/{src.split('/')[-1]}"
    key_path = f"/tmp/{dst.replace('/', '-')}.key"
    with open(key_path, "wb") as fh:
        fh.write(os.urandom(32))
    try:
        step = build_restore_step(
            copy,
            dst,
            restore_variables(
                receive_encryption="Y",
                receive_keylocation=f"file://{key_path}",
            ),
        )
        # The receive's -o options are a log_verb line: opt into VERB to see it.
        result = h.run(step, allow_prompts=True, msg_level="VERB")
    finally:
        os.unlink(key_path)
    h.require_output(result, "receive -o encryption=on -o keyformat=raw")
    restored = h.registry.register(dst)
    assert_snapshot(f"{restored}{snap}")
    got = zfs("get", "-Hpo", "value", "encryption", restored).stdout.strip()
    if got in ("off", "-", ""):
        raise E2EError(f"{restored} encryption={got} — the receive was not encrypted")
    got = zfs("get", "-Hpo", "value", "keystatus", restored).stdout.strip()
    if got != "available":
        raise E2EError(f"{restored} keystatus={got} (the receive must load the key)")
    for prop, want in (("compression", "gzip"), ("com.e2e:prop", "marker")):
        got = zfs("get", "-Hpo", "value", "-s", "local", prop, restored).stdout.strip()
        if got != want:
            raise E2EError(f"{restored} {prop}={got} after replay (wanted {want})")


@scenario("rsync-local-step", level="none")
def rsync_local_step(h, tmp_root=None):
    """rsync step wrapper local->local: log setup, transfer, failure tail."""
    import tempfile

    tmp_root = tmp_root or tempfile.mkdtemp(prefix="e2e-rsync-")
    src_dir = os.path.join(tmp_root, "src")
    dst_dir = os.path.join(tmp_root, "dst")
    log_path = os.path.join(tmp_root, "rsync.log")
    os.makedirs(src_dir)
    os.makedirs(dst_dir)
    with open(os.path.join(src_dir, "marker.txt"), "w") as fh:
        fh.write("e2e-rsync\n")

    step = build_rsync_step(src_dir, dst_dir, remote_log_path=log_path)
    h.run(step)
    # GUI semantics: rsync copies the source directory INTO the destination.
    copied = os.path.join(dst_dir, "src", "marker.txt")
    if not os.path.exists(copied):
        raise E2EError(f"rsync did not copy src/marker.txt into {dst_dir}")
    if not os.path.exists(log_path):
        raise E2EError(f"rsync log was not created at {log_path}")


@scenario("orch-zfssend", engine="cli")
def orch_zfssend(h):
    """zfssend orchestrator live (strict-mode flipped leaf script)."""
    src = h.registry.create("zfstest1", "send")
    overrides = f"sourcefs={src}; destfs=zfstest2; autoproceed='Y'"
    body = f"send {shlex.quote(overrides)}"
    step = _orchestrator_step("zfssend", body, "orchestrator: zfssend")
    # zfssend prompts once with a raw `read -rp` before its overrides apply;
    # exactly one pre-fed newline answers it (stale input would poison the
    # input-hold reads that follow).
    result = h.run(step, prefeed="\n")
    if "Copy completed" not in result.output:
        raise E2EError(f"zfssend did not complete; output tail:\n{result.tail()}")
    # zfssend derives its own nextsnap via zfssnapbuild; assert the newest
    # source snapshot landed on the destination.
    newest = zfs(
        "list", "-t", "snap", "-H", "-o", "name", "-S", "createtxg", "-d", "1", src
    ).stdout.splitlines()[0]
    snap = newest[newest.index("@") :]
    dst = h.registry.register(dest_path_for("zfstest2", src))
    assert_snapshot(f"{dst}{snap}")
    assert_guid_match(src, dst, snap)


@scenario("orch-zfsfullcopy", engine="cli")
def orch_zfsfullcopy(h):
    """zfsfullcopy orchestrator live: two-step full copy restore helper."""
    src = h.registry.create("zfstest1", "fc")
    for day in (1, 2):
        h.registry.snapshot(src, f"offsite-2020-01-0{day}T00:00Z-s")

    overrides = f"restoresourcefs={src}; destfs=zfstest2"
    body = f"zfsfullcopy {shlex.quote(overrides)}"
    step = _orchestrator_step("zfsfullcopy", body, "orchestrator: zfsfullcopy")
    h.run(step)
    # Mapping: destfs + '/' + restoresourcefs (qualifiers default 0).
    dst_mapped = h.registry.register(dest_path_for("zfstest2", src))
    for day in (1, 2):
        assert_snapshot(f"{dst_mapped}@offsite-2020-01-0{day}T00:00Z-s")


@scenario("orch-zfsrestore", engine="cli")
def orch_zfsrestore(h):
    """zfsrestore orchestrator live: full-copy restore with hold release."""
    src = h.registry.create("zfstest1", "restore")
    for day in (1, 2):
        h.registry.snapshot(src, f"offsite-2020-01-0{day}T00:00Z-s")
    # An offsite hold on the source snaps must be released by the restore
    # flow (releaseholds=Y, tags offsite-*).
    h.registry.hold(f"{src}@offsite-2020-01-01T00:00Z-s", "offsite-zfstest1")

    overrides = (
        f"restoresourcefs={src}; sourcefsremovequalifiers='0'; destfs='zfstest3'; autoproceed='Y'"
    )
    # zfsrestore runs at source time (script-level flow), so its overrides
    # travel as the source arguments, not as a separate body.
    step = _orchestrator_step(
        "zfsrestore",
        "",
        "orchestrator: zfsrestore",
        source_args=shlex.quote(overrides),
    )
    h.run(step)
    dst_mapped = h.registry.register(dest_path_for("zfstest3", src))
    assert_snapshot(f"{dst_mapped}@offsite-2020-01-02T00:00Z-s")


@scenario("holds-roundtrip", engine="cli")
def holds_roundtrip(h):
    """zfshold live: duplicate-hold tolerance + holds listing + release."""
    ds = h.registry.create("zfstest1", "holds")
    snap = "@e2e-hold-check"
    h.registry.snapshot(ds, snap.lstrip("@"))
    tag = "offsite-zfstest2"

    body = (
        f"zfshold {shlex.quote(tag)} {shlex.quote(ds)} {shlex.quote(snap)}; "
        f"rc1=$?; zfshold {shlex.quote(tag)} {shlex.quote(ds)} {shlex.quote(snap)}; rc2=$?; "
        f"holds {shlex.quote(ds)} 1; exit $(( rc1 || rc2 ))"
    )
    step = _orchestrator_step("zfshold", "source_helper zfsholds; " + body, "holds roundtrip")
    # NOTE: zfshold must be sourced first (it is a library, not a runner):
    # _orchestrator_step sources "$mydir/zfshold" via the script literal.
    # "Hold ... already present" is a log_verb line: opt into VERB to see it.
    result = h.run(step, msg_level="VERB")
    h.require_output(result, "already present")
    assert_hold(f"{ds}{snap}", tag)
    zfs("release", tag, f"{ds}{snap}")
    assert_no_hold(f"{ds}{snap}", tag)


# ===========================================================================
# Scenarios — Migrate dialog, Datasets scope (bin/zfs-migrate-dataset)
# ===========================================================================
# The engine rewrites one dataset with a profile applied to the data.
# Each scenario builds the exact step the dialog builds (the real argv
# builder) and runs it through the same executor as the other payloads,
# on real pools: the block size, the bytes, and the leftovers are
# asserted, per route.  Dataset names avoid the vm-<id>-disk-<n> shape:
# a storage guest without Proxmox tools cannot vouch for a VM disk.)


def _migrate_step(action, source, dest, snap, **kwargs):
    """The exact step object the Datasets scope builds for one engine action."""
    from zfs_repository import build_dataset_migrate_command

    return BashStep(
        build_dataset_migrate_command(action, source, dest, snap, **kwargs),
        f"{action} {source}",
        is_rsync=False,
        fatal=True,
    )


def _wait_block(device, tries=80):
    for _ in range(tries):
        if os.path.exists(device):
            return
        time.sleep(0.25)
    raise E2EError(f"block device never appeared: {device}")


def _digest(path):
    """sha256 of a file or block device, read in 1 MiB chunks."""
    digest = hashlib.sha256()
    with open(path, "rb", buffering=0) as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _volume_fixture(h, pool, blocksize, size="16M", leaf="datavol", extra=()):
    """A written zvol below the run's prefix; returns (dataset, device)."""
    parent = h.registry.create(pool, "migrate")
    source = f"{parent}/{leaf}"
    zfs("create", "-s", "-V", size, "-o", f"volblocksize={blocksize}", *extra, source)
    h.registry.register(source)
    device = f"/dev/zvol/{source}"
    _wait_block(device)
    _run(
        [
            "dd",
            "if=/dev/urandom",
            f"of={device}",
            "bs=1M",
            "count=8",
            "status=none",
        ]
    )
    return source, device


def _zfs_value(dataset, prop):
    return zfs("get", "-H", "-o", "value", prop, dataset).stdout.strip()


def _assert_gone(dataset):
    if dataset_exists(dataset):
        raise E2EError(f"dataset still exists: {dataset}")


@scenario("migrate-volume-discard")
def migrate_volume_discard(h):
    """In place, volume, pre-migrate copy discarded: 16K → 64K, bytes kept."""
    import dataset_migrate as dm

    source, device = _volume_fixture(h, "zfstest1", "16K")
    before = _digest(device)
    snap = f"migrate-{h.registry.run_id}"
    dest, kept = dm.copy_names(source, dm.ROUTE_IN_PLACE)
    common = {"keptfs": kept, "old_policy": dm.OLD_DISCARD}

    result = h.run(
        _migrate_step("build", source, dest, snap, blocksize="64K", **common), timeout=300
    )
    h.require_output(result, "Copy built and verified")
    if _zfs_value(dest, "volblocksize") != "64K":
        raise E2EError(f"replacement volblocksize={_zfs_value(dest, 'volblocksize')}")
    _wait_block(f"/dev/zvol/{dest}")
    if _digest(f"/dev/zvol/{dest}") != before:
        raise E2EError("replacement bytes differ from the source")

    h.run(_migrate_step("swap", source, dest, snap, **common), timeout=300)
    if _zfs_value(source, "volblocksize") != "64K":
        raise E2EError(f"swapped-in volblocksize={_zfs_value(source, 'volblocksize')}")
    if _digest(device) != before:
        raise E2EError("swapped-in bytes differ from the original")
    _assert_gone(dest)
    assert_no_snapshot(f"{source}@{snap}")
    _assert_gone(kept)


@scenario("migrate-volume-keep-rollback")
def migrate_volume_keep_rollback(h):
    """In place, volume, kept: the original is renamed; rollback restores it."""
    import dataset_migrate as dm

    source, device = _volume_fixture(h, "zfstest1", "16K")
    before = _digest(device)
    snap = f"migrate-{h.registry.run_id}"
    dest, kept = dm.copy_names(source, dm.ROUTE_IN_PLACE)
    common = {"keptfs": kept, "old_policy": dm.OLD_KEEP}

    h.run(_migrate_step("build", source, dest, snap, blocksize="64K", **common), timeout=300)
    h.run(_migrate_step("swap", source, dest, snap, **common), timeout=300)
    if _zfs_value(kept, "volblocksize") != "16K":
        raise E2EError("the kept copy does not keep the original block size")
    assert_snapshot(f"{kept}@{snap}")  # the kept copy keeps its snapshots
    if _zfs_value(source, "volblocksize") != "64K":
        raise E2EError("the swapped-in copy is not the rewrite")

    h.run(_migrate_step("rollback", source, dest, snap, **common), timeout=300)
    if _zfs_value(source, "volblocksize") != "16K":
        raise E2EError("rollback did not restore the original block size")
    if _digest(device) != before:
        raise E2EError("rollback did not restore the original bytes")
    _assert_gone(kept)
    assert_no_snapshot(f"{source}@{snap}")


@scenario("migrate-volume-discard-copy")
def migrate_volume_discard_copy(h):
    """A built copy can be discarded: the original is untouched, no snapshot stays."""
    import dataset_migrate as dm

    source, device = _volume_fixture(h, "zfstest1", "16K")
    before = _digest(device)
    snap = f"migrate-{h.registry.run_id}"
    dest, kept = dm.copy_names(source, dm.ROUTE_IN_PLACE)

    h.run(
        _migrate_step("build", source, dest, snap, blocksize="64K", keptfs=kept),
        timeout=300,
    )
    assert_snapshot(f"{source}@{snap}")
    h.run(_migrate_step("discard", source, dest, snap, keptfs=kept), timeout=120)
    _assert_gone(dest)
    assert_no_snapshot(f"{source}@{snap}")
    if _zfs_value(source, "volblocksize") != "16K" or _digest(device) != before:
        raise E2EError("discard changed the original")


@scenario("migrate-volume-holding")
def migrate_volume_holding(h):
    """Via a holding pool: the copy is built there and sent back after the
    original is removed."""
    import dataset_migrate as dm

    source, device = _volume_fixture(h, "zfstest1", "16K")
    before = _digest(device)
    snap = f"migrate-{h.registry.run_id}"
    # The staging namespace carries no run prefix: register it for cleanup.
    h.registry.register("zfstest2/migrate_zfstest1_datasets")
    dest, kept = dm.copy_names(source, dm.ROUTE_HOLDING, "zfstest2")
    common = {"keptfs": kept, "old_policy": dm.OLD_DISCARD, "holding_pool": "zfstest2"}

    h.run(_migrate_step("build", source, dest, snap, blocksize="64K", **common), timeout=600)
    if _zfs_value(dest, "volblocksize") != "64K":
        raise E2EError("the staging copy does not carry the target block size")
    h.run(_migrate_step("rebuild", source, dest, snap, **common), timeout=600)
    if _zfs_value(source, "volblocksize") != "64K":
        raise E2EError(f"copied-back volblocksize={_zfs_value(source, 'volblocksize')}")
    if _digest(device) != before:
        raise E2EError("copied-back bytes differ from the original")
    _assert_gone(dest)
    assert_no_snapshot(f"{source}@{snap}")


@scenario("migrate-volume-holding-resume")
def migrate_volume_holding_resume(h):
    """Via a holding pool: a copy-back that was interrupted leaves an
    incomplete dataset carrying a receive resume token, and the next rebuild
    resumes it — it neither refuses nor sends everything again."""
    import dataset_migrate as dm

    source, device = _volume_fixture(h, "zfstest1", "16K")
    before = _digest(device)
    snap = f"migrate-{h.registry.run_id}"
    h.registry.register("zfstest2/migrate_zfstest1_datasets")
    dest, kept = dm.copy_names(source, dm.ROUTE_HOLDING, "zfstest2")
    common = {"keptfs": kept, "old_policy": dm.OLD_DISCARD, "holding_pool": "zfstest2"}
    h.run(_migrate_step("build", source, dest, snap, blocksize="64K", **common), timeout=600)

    # The state a rebuild leaves when its copy-back is interrupted: the
    # original removed, phase source_removed, and the partial receive of the
    # staging copy's completion snapshot under the original's name. A
    # truncated stream prefix into a resumable receive (-s) builds that
    # partial dataset (the offsite-resume-token technique); 64 KiB is
    # mid-data for the 8 MiB the fixture wrote.
    zfs("destroy", "-r", source)
    state_path = dm.dataset_migrate_state_path(source)
    with open(state_path, encoding="utf-8") as handle:
        lines = handle.read().splitlines(keepends=True)
    with open(state_path, "w", encoding="utf-8") as handle:
        handle.writelines(
            "phase=source_removed\n" if line.startswith("phase=") else line for line in lines
        )
    staged = f"{dest}@{snap}-staged"
    _run(
        [
            "bash",
            "-c",
            (
                f"zfs send {shlex.quote(staged)} | head -c 65536 | "
                f"zfs receive -s -u {shlex.quote(source)}"
            ),
        ],
        check=False,
    )
    token = _zfs_value(source, "receive_resume_token")
    if not token or token == "-":
        raise E2EError("no resume token after the interrupted copy-back")

    result = h.run(_migrate_step("rebuild", source, dest, snap, **common), timeout=600)
    h.require_output(result, "resume token")
    if _zfs_value(source, "volblocksize") != "64K":
        raise E2EError(f"resumed volblocksize={_zfs_value(source, 'volblocksize')}")
    if _zfs_value(source, "receive_resume_token") != "-":
        raise E2EError("the resumed dataset still carries its resume token")
    _wait_block(device)
    if _digest(device) != before:
        raise E2EError("resumed bytes differ from the original")
    _assert_gone(dest)
    assert_no_snapshot(f"{source}@{snap}")
    if os.path.exists(state_path):
        raise E2EError("the engine's state file survived the finished migration")


@scenario("migrate-filesystem-discard")
def migrate_filesystem_discard(h):
    """In place, filesystem: a file copy from .zfs/snapshot, mountpoint kept."""
    import dataset_migrate as dm

    parent = h.registry.create("zfstest1", "migrate")
    source = f"{parent}/datafs"
    mountpoint = f"/tmp/e2e-migrate-{h.registry.run_id}"
    zfs(
        "create",
        "-o",
        "recordsize=16K",
        "-o",
        f"mountpoint={mountpoint}",
        "-o",
        "canmount=on",
        source,
    )
    h.registry.register(source)
    os.makedirs(f"{mountpoint}/sub", exist_ok=True)
    with open(f"{mountpoint}/sub/f", "wb") as handle:
        handle.write(os.urandom(3 * 1024 * 1024))
    expected = _digest(f"{mountpoint}/sub/f")
    snap = f"migrate-{h.registry.run_id}"
    dest, kept = dm.copy_names(source, dm.ROUTE_IN_PLACE)
    common = {"keptfs": kept, "old_policy": dm.OLD_DISCARD}

    result = h.run(
        _migrate_step("build", source, dest, snap, blocksize="64K", **common), timeout=300
    )
    h.require_output(result, "Copy built and verified")
    h.run(_migrate_step("swap", source, dest, snap, **common), timeout=300)
    if _zfs_value(source, "recordsize") != "64K":
        raise E2EError(f"recordsize={_zfs_value(source, 'recordsize')}")
    if _zfs_value(source, "mountpoint") != mountpoint:
        raise E2EError("the mountpoint was not restored")
    if _zfs_value(source, "mounted") != "yes" or _digest(f"{mountpoint}/sub/f") != expected:
        raise E2EError("the rewritten filesystem is not mounted with its files")
    _assert_gone(dest)
    # The files live inside the dataset, so they go before the unmount; ZFS itself
    # removes an empty mountpoint directory when it unmounts.
    os.remove(f"{mountpoint}/sub/f")
    os.rmdir(f"{mountpoint}/sub")
    zfs("unmount", source, check=False)
    if os.path.isdir(mountpoint):
        os.rmdir(mountpoint)


@contextlib.contextmanager
def _migrate_key(h):
    """Yield the path of a fresh raw key file; remove it on every exit."""
    key_dir = tempfile.mkdtemp(prefix="e2e-migrate-key-")
    key = os.path.join(key_dir, "key")
    try:
        with open(key, "wb") as handle:
            handle.write(os.urandom(32))
        os.chmod(key, 0o600)
        yield key
    finally:
        shutil.rmtree(key_dir, ignore_errors=True)


@scenario("migrate-volume-encrypted")
def migrate_volume_encrypted(h):
    """An own-root encrypted zvol is rewritten encrypted with the same key."""
    import dataset_migrate as dm

    with _migrate_key(h) as key:
        source, device = _volume_fixture(
            h,
            "zfstest1",
            "16K",
            extra=(
                "-o",
                "encryption=aes-256-gcm",
                "-o",
                "keyformat=raw",
                "-o",
                f"keylocation=file://{key}",
            ),
        )
        before = _digest(device)
        snap = f"migrate-{h.registry.run_id}"
        dest, kept = dm.copy_names(source, dm.ROUTE_IN_PLACE)
        common = {"keptfs": kept, "old_policy": dm.OLD_DISCARD}

        h.run(_migrate_step("build", source, dest, snap, blocksize="64K", **common), timeout=300)
        if _zfs_value(dest, "keystatus") != "available":
            raise E2EError("the encrypted replacement's key did not load")
        h.run(_migrate_step("swap", source, dest, snap, **common), timeout=300)
        for prop, want in (
            ("volblocksize", "64K"),
            ("encryption", "aes-256-gcm"),
            ("keystatus", "available"),
            ("keylocation", f"file://{key}"),
        ):
            got = _zfs_value(source, prop)
            if got != want:
                raise E2EError(f"{prop}={got} after the swap (wanted {want})")
        if _digest(device) != before:
            raise E2EError("the rewritten encrypted zvol reads differently")


@scenario("migrate-volume-encrypted-holding")
def migrate_volume_encrypted_holding(h):
    """Encrypted own-root zvol via a holding pool: the raw copy-back arrives
    locked, the key is restored, and the block size and bytes survive."""
    import dataset_migrate as dm

    with _migrate_key(h) as key:
        source, device = _volume_fixture(
            h,
            "zfstest1",
            "16K",
            extra=(
                "-o",
                "encryption=aes-256-gcm",
                "-o",
                "keyformat=raw",
                "-o",
                f"keylocation=file://{key}",
            ),
        )
        before = _digest(device)
        snap = f"migrate-{h.registry.run_id}"
        h.registry.register("zfstest2/migrate_zfstest1_datasets")
        dest, kept = dm.copy_names(source, dm.ROUTE_HOLDING, "zfstest2")
        common = {"keptfs": kept, "old_policy": dm.OLD_DISCARD, "holding_pool": "zfstest2"}

        h.run(_migrate_step("build", source, dest, snap, blocksize="64K", **common), timeout=600)
        for prop, want in (("volblocksize", "64K"), ("keystatus", "available")):
            got = _zfs_value(dest, prop)
            if got != want:
                raise E2EError(f"staging copy {prop}={got} (wanted {want})")
        h.run(_migrate_step("rebuild", source, dest, snap, **common), timeout=600)
        for prop, want in (
            ("volblocksize", "64K"),
            ("encryption", "aes-256-gcm"),
            ("keystatus", "available"),
            ("keylocation", f"file://{key}"),
        ):
            got = _zfs_value(source, prop)
            if got != want:
                raise E2EError(f"{prop}={got} after the copy-back (wanted {want})")
        if _digest(device) != before:
            raise E2EError("the copied-back encrypted zvol reads differently")
        _assert_gone(dest)
        assert_no_snapshot(f"{source}@{snap}")
