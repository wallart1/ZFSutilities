"""Shared mock infrastructure and helpers for ZFS Utilities Python tests."""

import contextlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

# Disable the automatic Step-5 migration so tests do not touch production
# paths.  Set outright, not with setdefault: an inherited empty value (or
# "0") leaves the migration on for this process and for every subprocess a
# test launches with a copy of its environment.
os.environ["ZFSUTILITIES_DISABLE_MIGRATION"] = "1"

# Ensure the Python source directory is on the path.
REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)


def normalize_repo_root(text):
    """Replace this checkout's absolute path with the literal ``REPO_ROOT``.

    Golden files use ``REPO_ROOT`` so they are machine-independent, but the
    sourced wrapper paths are shlex-quoted only when the checkout path
    needs it. Canonicalize to the always-quoted form so goldens match on any
    checkout path (with or without spaces).
    """
    for name in ("zfs-migrate-send", "zfsreapplyholds"):
        script = os.path.join(REPO_ROOT, "bin", name)
        text = text.replace(f"'{script}'", "\x00SCRIPT\x00")
        text = text.replace(script, "\x00SCRIPT\x00")
        text = text.replace("\x00SCRIPT\x00", f"'REPO_ROOT/bin/{name}'")
    return text


@contextlib.contextmanager
def temp_user_config_dir():
    """Redirect the per-user config directory (``XDG_CONFIG_HOME``) to a temp dir.

    Docs-viewer state and anything else under ``~/.config`` then cannot
    read or write the developer's real home directory during a test. Use
    around GUI-object construction that loads saved per-user UI state.
    """
    with (
        tempfile.TemporaryDirectory() as tmpdir,
        patch.dict(os.environ, {"XDG_CONFIG_HOME": tmpdir}),
    ):
        yield tmpdir


import backup_config
import config_core
import cron_manager
import feature_config
import file_locking
import log_index

# ---------------------------------------------------------------------------
# Documentation helpers
# ---------------------------------------------------------------------------

DOCS_DIR = os.path.join(REPO_ROOT, "docs", "docs")
MKDOCS_YML = os.path.join(REPO_ROOT, "docs", "mkdocs.yml")


def try_load_mkdocs_yml():
    """Parse mkdocs.yml and return the config dict, or None if pyyaml missing."""
    try:
        import yaml

        with open(MKDOCS_YML) as f:
            return yaml.safe_load(f)
    except ImportError:
        return None


def extract_markdown_links(filepath):
    """Extract all [text](url) links from a markdown file."""
    links = []
    with open(filepath) as f:
        for line in f:
            for m in re.finditer(r"\[([^\]]+)\]\(([^)]+)\)", line):
                links.append(m.group(2))
    return links


def extract_markdown_headers(filepath):
    """Extract all header anchors from a markdown file."""
    headers = []
    with open(filepath) as f:
        for line in f:
            m = re.match(r"^(#{1,6})\s+(.+)$", line)
            if m:
                text = m.group(2).strip()
                # Strip inline markdown links and formatting
                text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
                # Remove asterisks and backticks (not underscores)
                text = text.replace("*", "").replace("`", "")
                anchor = re.sub(r"[^\w\s-]", "", text).lower().strip()
                anchor = re.sub(r"[\s]+", "-", anchor)
                headers.append(anchor)
    return headers


def resolve_relative_link(source_dir, source_file, link):
    """Resolve a relative markdown link against its source file."""
    if "://" in link or link.startswith("/"):
        return None  # external or absolute
    base = link.split("#")[0]
    if not base:
        return source_file  # same-page anchor
    path = os.path.normpath(os.path.join(source_dir, base))
    return path


def collect_nav_files(nav, results=None):
    """Recursively collect all .md file paths from mkdocs nav structure."""
    if results is None:
        results = []
    if isinstance(nav, list):
        for item in nav:
            collect_nav_files(item, results)
    elif isinstance(nav, dict):
        for val in nav.values():
            if isinstance(val, str) and val.endswith(".md"):
                results.append(val)
            else:
                collect_nav_files(val, results)
    return results


def list_all_md_files():
    """Return all .md files under DOCS_DIR, relative to DOCS_DIR."""
    md_files = []
    for root, _dirs, files in os.walk(DOCS_DIR):
        for f in files:
            if f.endswith(".md"):
                rel = os.path.relpath(os.path.join(root, f), DOCS_DIR)
                md_files.append(rel)
    return md_files


def extract_python_module_names(filepath):
    """Extract module file names documented as ### `module.py` headers."""
    modules = []
    with open(filepath) as f:
        for line in f:
            m = re.match(r"^###\s+`([a-zA-Z0-9_]+\.py)`\s*$", line)
            if m:
                modules.append(m.group(1))
    return modules


def extract_command_script_names(filepath):
    """Extract script names documented as ### `scriptname` headers in commands.md.

    Headers that contain a parenthetical annotation (e.g. ``(Archived)``) are
    ignored so intentionally stale or cross-referenced entries do not fail the
    existence check.
    """
    scripts = []
    with open(filepath) as f:
        for line in f:
            m = re.match(r"^###\s+`([a-zA-Z0-9_-]+)`\s*(?:\(|$)", line)
            if m:
                scripts.append(m.group(1))
    return scripts


def check_pyyaml():
    """Return True if pyyaml is installed, else raise SkipTest with install instructions."""
    try:
        import yaml  # noqa: F401

        return True
    except ImportError:
        raise unittest.SkipTest(
            "pyyaml is required for documentation integrity tests. "
            "Install it with: python3 -m pip install pyyaml"
        )


def strip_html_tags(text):
    """Remove simple HTML tags from text for validation."""
    return re.sub(r"<[^>]+>", "", text)


def has_unclosed_html_tags(text):
    """Check for common unclosed tags (b, i, tt, span, br). Returns True if any found."""
    for tag in ("b", "i", "tt", "span"):
        open_count = len(re.findall(rf"<{tag}(?:\s+[^>]*)?>", text, re.IGNORECASE))
        close_count = len(re.findall(rf"</{tag}>", text, re.IGNORECASE))
        if open_count != close_count:
            return True
    return False


# ---------------------------------------------------------------------------
# startdocserver bash helpers
# ---------------------------------------------------------------------------

STARTDOCSERVER_PATH = os.path.join(REPO_ROOT, "startdocserver")


# ---------------------------------------------------------------------------
# Config isolation
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def temp_config_dir():
    """Override config, state, log, and lock paths to a temporary directory.

    Uses the centralized path helpers in ``paths.py`` via environment
    overrides. Constants that were already computed at import time are
    patched so existing module bindings see the temporary locations.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        state_dir = os.path.join(tmpdir, "state")
        log_dir = os.path.join(tmpdir, "logs")
        lock_dir = os.path.join(tmpdir, "locks")
        profile_lock_dir = os.path.join(tmpdir, "profiles", "locks")
        os.makedirs(state_dir, exist_ok=True)
        os.makedirs(log_dir, exist_ok=True)
        os.makedirs(lock_dir, exist_ok=True)
        os.makedirs(profile_lock_dir, exist_ok=True)

        env_vars = {
            "ZFSUTILITIES_STATE_DIR": state_dir,
            "ZFSUTILITIES_LOG_DIR": log_dir,
            "ZFSUTILITIES_LOCK_DIR": lock_dir,
            "ZFSUTILITIES_CRON_FILE": os.path.join(tmpdir, "zfsutilities.cron"),
            "ZFSUTILITIES_LOGROTATE_FILE": os.path.join(tmpdir, "logrotate.d", "zfsutilities"),
            "ZFSUTILITIES_PROFILE_LOCK_DIR": profile_lock_dir,
            # Redirect per-user state (e.g. docs_viewer_state.json via
            # XDG_CONFIG_HOME) so tests never read or write the developer's
            # real home directory.
            "XDG_CONFIG_HOME": os.path.join(tmpdir, "xdg-config"),
        }
        orig_env = {k: os.environ.get(k) for k in env_vars}
        for k, v in env_vars.items():
            os.environ[k] = v

        # Import paths after setting overrides so the computed defaults use
        # the temporary directories.
        import paths

        # Compute concrete temporary paths through the centralized helpers.
        config_path = paths.get_config_path()
        snapfile = paths.get_snapfile_path()
        offsite_snapfile = paths.get_offsite_snapfile_path()
        snapname_lock = os.path.join(lock_dir, ".snapname.lock")
        snapname_reserved = os.path.join(lock_dir, ".snapname.reserved")

        # Patch already-imported modules whose constants were bound at import
        # time. Modules imported inside this context pick up the env overrides
        # automatically.
        orig_config_path = backup_config.CONFIG_PATH
        orig_core_config_path = config_core.CONFIG_PATH
        orig_session_log_dir = backup_config.SESSION_LOG_DIR
        orig_core_session_log_dir = config_core.SESSION_LOG_DIR
        import session_log as _session_log_module

        orig_session_log_session_log_dir = _session_log_module.SESSION_LOG_DIR
        orig_log_index_session_log_dir = log_index.SESSION_LOG_DIR
        orig_cron_file = cron_manager.CRON_FILE
        orig_cron_profile_lock_dir = cron_manager.PROFILE_LOCK_DIR
        orig_snapfile = backup_config.SNAPFILE
        orig_core_snapfile = feature_config.SNAPFILE
        orig_offsite_snapfile = backup_config.OFFSITE_SNAPFILE
        orig_core_offsite_snapfile = feature_config.OFFSITE_SNAPFILE
        orig_snapname_lock = backup_config.SNAPNAME_LOCK
        orig_core_snapname_lock = feature_config.SNAPNAME_LOCK
        orig_snapname_reserved = backup_config.SNAPNAME_RESERVED
        orig_core_snapname_reserved = feature_config.SNAPNAME_RESERVED
        orig_config_lock = file_locking.CONFIG_LOCK_PATH
        orig_history_lock = file_locking.HISTORY_LOCK_PATH
        orig_log_index_lock = file_locking.LOG_INDEX_LOCK_PATH
        orig_scrub_state_lock = file_locking.SCRUB_STATE_LOCK_PATH
        orig_surface_state_lock = file_locking.SURFACE_STATE_LOCK_PATH
        import profile_runner

        orig_profile_lock_dir = profile_runner.PROFILE_LOCK_DIR

        session_log_dir = paths.get_session_log_dir()
        backup_config.CONFIG_PATH = config_path
        config_core.CONFIG_PATH = config_path
        backup_config.SESSION_LOG_DIR = session_log_dir
        config_core.SESSION_LOG_DIR = session_log_dir
        _session_log_module.SESSION_LOG_DIR = session_log_dir
        log_index.SESSION_LOG_DIR = session_log_dir
        cron_manager.CRON_FILE = paths.get_cron_file_path()
        cron_manager.PROFILE_LOCK_DIR = paths.get_profile_lock_dir()
        backup_config.SNAPFILE = snapfile
        feature_config.SNAPFILE = snapfile
        backup_config.OFFSITE_SNAPFILE = offsite_snapfile
        feature_config.OFFSITE_SNAPFILE = offsite_snapfile
        backup_config.SNAPNAME_LOCK = snapname_lock
        feature_config.SNAPNAME_LOCK = snapname_lock
        backup_config.SNAPNAME_RESERVED = snapname_reserved
        feature_config.SNAPNAME_RESERVED = snapname_reserved
        file_locking.CONFIG_LOCK_PATH = os.path.join(lock_dir, ".config.lock")
        file_locking.HISTORY_LOCK_PATH = os.path.join(lock_dir, ".history.lock")
        file_locking.LOG_INDEX_LOCK_PATH = os.path.join(lock_dir, ".log_index.lock")
        file_locking.SCRUB_STATE_LOCK_PATH = os.path.join(lock_dir, ".scrub_state.lock")
        file_locking.SURFACE_STATE_LOCK_PATH = os.path.join(lock_dir, ".surface_test_state.lock")
        profile_runner.PROFILE_LOCK_DIR = paths.get_profile_lock_dir()

        try:
            yield tmpdir
        finally:
            backup_config.CONFIG_PATH = orig_config_path
            config_core.CONFIG_PATH = orig_core_config_path
            backup_config.SESSION_LOG_DIR = orig_session_log_dir
            config_core.SESSION_LOG_DIR = orig_core_session_log_dir
            _session_log_module.SESSION_LOG_DIR = orig_session_log_session_log_dir
            log_index.SESSION_LOG_DIR = orig_log_index_session_log_dir
            cron_manager.CRON_FILE = orig_cron_file
            cron_manager.PROFILE_LOCK_DIR = orig_cron_profile_lock_dir
            backup_config.SNAPFILE = orig_snapfile
            feature_config.SNAPFILE = orig_core_snapfile
            backup_config.OFFSITE_SNAPFILE = orig_offsite_snapfile
            feature_config.OFFSITE_SNAPFILE = orig_core_offsite_snapfile
            backup_config.SNAPNAME_LOCK = orig_snapname_lock
            feature_config.SNAPNAME_LOCK = orig_core_snapname_lock
            backup_config.SNAPNAME_RESERVED = orig_snapname_reserved
            feature_config.SNAPNAME_RESERVED = orig_core_snapname_reserved
            file_locking.CONFIG_LOCK_PATH = orig_config_lock
            file_locking.HISTORY_LOCK_PATH = orig_history_lock
            file_locking.LOG_INDEX_LOCK_PATH = orig_log_index_lock
            file_locking.SCRUB_STATE_LOCK_PATH = orig_scrub_state_lock
            file_locking.SURFACE_STATE_LOCK_PATH = orig_surface_state_lock
            profile_runner.PROFILE_LOCK_DIR = orig_profile_lock_dir
            for k, v in orig_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


@contextlib.contextmanager
def temp_lock_dir():
    """Route zfs_lock_manager lock files to a temporary directory."""
    import zfs_lock_manager

    with tempfile.TemporaryDirectory() as tmpdir:
        orig_dir = zfs_lock_manager.ZFSLOCK_DIR
        orig_locks = zfs_lock_manager.ZFSLOCK_LOCKS_DIR
        orig_pids = zfs_lock_manager.ZFSLOCK_PIDS_DIR
        zfs_lock_manager.ZFSLOCK_DIR = tmpdir
        zfs_lock_manager.ZFSLOCK_LOCKS_DIR = os.path.join(tmpdir, ".locks")
        zfs_lock_manager.ZFSLOCK_PIDS_DIR = os.path.join(tmpdir, ".pids")
        try:
            yield tmpdir
        finally:
            zfs_lock_manager.ZFSLOCK_DIR = orig_dir
            zfs_lock_manager.ZFSLOCK_LOCKS_DIR = orig_locks
            zfs_lock_manager.ZFSLOCK_PIDS_DIR = orig_pids


def write_config(data):
    """Write a config dict to the current CONFIG_PATH."""
    with open(backup_config.CONFIG_PATH, "w") as f:
        json.dump(data, f, indent=2)


def read_config():
    """Read the config dict from the current CONFIG_PATH."""
    with open(backup_config.CONFIG_PATH) as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Environment patching
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def patch_environ(**kwargs):
    """Temporarily set environment variables."""
    orig = {k: os.environ.get(k) for k in kwargs}
    for k, v in kwargs.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in orig.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ---------------------------------------------------------------------------
# Subprocess mocking
# ---------------------------------------------------------------------------


class MockSubprocess:
    """State container for mocked subprocess.run calls."""

    def __init__(self):
        self.calls = []
        self._zpool_list = []
        self._zfs_fs_list = []
        self._zfs_snap_list = {}
        self._zfs_props = {}
        self._command_handlers = {}

    def add_zpool_list(self, pools):
        """Set pools for 'zpool list -H -o name,health,size,alloc,free,cap,ckpoint,guid'."""
        self._zpool_list = pools

    def add_zfs_list(self, datasets):
        """Set datasets for 'zfs list -H -o ...'."""
        self._zfs_fs_list = datasets

    def add_zfs_snaps(self, dataset, lines):
        """Set snapshot lines for 'zfs list -t snapshot -r <dataset>'."""
        self._zfs_snap_list[dataset] = lines

    def add_zfs_prop(self, dataset, prop, value):
        self._zfs_props[f"{dataset}:{prop}"] = value

    def set_command_handler(self, cmd_pattern, handler):
        """Register a handler for commands matching a regex pattern."""
        self._command_handlers[cmd_pattern] = handler

    def run(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        if isinstance(cmd, str):
            cmd_str = cmd
            cmd_parts = cmd.split()
        else:
            cmd_str = " ".join(str(c) for c in cmd)
            cmd_parts = list(cmd)

        # Custom handlers first
        for pattern, handler in self._command_handlers.items():
            if re.search(pattern, cmd_str):
                return handler(cmd, **kwargs)

        # zpool list
        if cmd_parts and cmd_parts[0] == "zpool" and "list" in cmd_str:
            stdout = "\n".join(
                "\t".join(
                    [
                        p["name"],
                        p.get("health", "ONLINE"),
                        p.get("size", "1T"),
                        p.get("alloc", "100G"),
                        p.get("free", "900G"),
                        p.get("cap", "10%"),
                        p.get("ckpoint", "-"),
                        p.get("guid", "1234567890"),
                    ]
                )
                for p in self._zpool_list
            )
            return self._completed(stdout)

        # zfs list
        if cmd_parts and cmd_parts[0] == "zfs" and "list" in cmd_str:
            # Snapshot listing
            if "-t" in cmd_parts and "snapshot" in cmd_str:
                dataset = cmd_parts[-1] if cmd_parts[-1] != "snapshot" else None
                if dataset and dataset in self._zfs_snap_list:
                    return self._completed("\n".join(self._zfs_snap_list[dataset]))
                return self._completed("")
            # Dataset listing
            stdout = "\n".join(
                f"{d['name']}\t{d.get('used', '10G')}\t{d.get('avail', '100G')}\t"
                f"{d.get('refer', '5G')}\t{d.get('mountpoint', '/')}"
                for d in self._zfs_fs_list
            )
            return self._completed(stdout)

        # zfs get
        if cmd_parts and cmd_parts[0] == "zfs" and "get" in cmd_str:
            key = f"{cmd_parts[-1]}:{cmd_parts[-2]}"
            value = self._zfs_props.get(key, "-")
            return self._completed(f"{cmd_parts[-1]}\t{cmd_parts[-2]}\t{value}")

        # Default: success with empty output
        return self._completed("")

    @staticmethod
    def _completed(stdout, stderr="", rc=0):
        import subprocess

        return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)

    def popen(self, cmd, **kwargs):
        """Popen-compatible entry point used by streaming runners."""
        completed = self.run(cmd, **kwargs)
        return _MockPopen(completed)


class _MockPopen:
    """Minimal Popen stand-in returned by MockSubprocess.popen()."""

    def __init__(self, completed):
        self._completed = completed
        # A real pipe holding the output, already at EOF: runners read a
        # step's output with timed reads on the descriptor, as they do for a
        # live step, which an in-memory string cannot stand in for. The
        # runner closes it when it is done with the step (profile_runner
        # enters `with process.stdout:`); a mock whose runner did not is
        # closed together with the mock, when it is collected.
        read_fd, write_fd = os.pipe()
        os.write(write_fd, (completed.stdout or "").encode())
        os.close(write_fd)
        self.stdout = os.fdopen(read_fd, "r")
        self.returncode = None

    def wait(self):
        self.returncode = self._completed.returncode
        return self.returncode


@contextlib.contextmanager
def mock_subprocess():
    """Patch subprocess.run and subprocess.Popen with a MockSubprocess instance."""
    m = MockSubprocess()
    with patch("subprocess.run", side_effect=m.run), patch("subprocess.Popen", side_effect=m.popen):
        yield m


# ---------------------------------------------------------------------------
# Log capture
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def capture_logs():
    """Capture all log_msg output to a list of strings."""
    logs = []
    orig_sink = backup_config.get_log_sink()

    def _sink(msg):
        logs.append(msg)

    backup_config.set_log_sink(_sink)
    try:
        yield logs
    finally:
        backup_config.set_log_sink(orig_sink)


@contextlib.contextmanager
def capture_stderr():
    """Capture stderr output to a string."""
    old = sys.stderr
    buf = io.StringIO()
    sys.stderr = buf
    try:
        yield buf
    finally:
        sys.stderr = old


# ---------------------------------------------------------------------------
# Real processes, for the suites that stop step processes
# ---------------------------------------------------------------------------


def reaped_pid():
    """Return a pid no live process holds: one just spawned and reaped."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    pid = child.pid
    child.wait()
    return pid


def marked_pids(marker):
    """Pids whose command line carries *marker* (this process left out)."""
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == os.getpid():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as fh:
                cmdline = fh.read()
        except OSError:
            continue
        if marker.encode() in cmdline:
            pids.append(int(entry))
    return pids


def marked_names(marker):
    """Process names (/proc/<pid>/comm) of the processes carrying *marker*."""
    names = set()
    for pid in marked_pids(marker):
        try:
            with open(f"/proc/{pid}/comm") as fh:
                names.add(fh.read().strip())
        except OSError:
            continue
    return names


def kill_marked(marker):
    """SIGKILL whatever still carries *marker*: the tests' safety net."""
    for pid in marked_pids(marker):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# GTK mocking
# ---------------------------------------------------------------------------


def _gui_module_names():
    """Return the names of python/ modules that import gi, as a sorted tuple.

    These are the modules that can be imported under ``mock_gtk()``; they form
    a closed import graph (no non-GUI module imports one of them), so evicting
    exactly this set from ``sys.modules`` re-imports the whole GUI layer
    consistently.
    """
    names = []
    for fname in sorted(os.listdir(PYTHON_SRC)):
        if not fname.endswith(".py"):
            continue
        path = os.path.join(PYTHON_SRC, fname)
        try:
            with open(path, encoding="utf-8") as fh:
                head = fh.read(4096)
        except OSError:
            continue
        if re.search(r"^\s*(import gi\b|from gi\b)", head, re.MULTILINE):
            names.append(fname[:-3])
    return tuple(names)


GUI_MODULES = _gui_module_names()


def _detect_gi():
    """Probe for importable GTK bindings (gi) without requiring a display."""
    try:
        import gi  # noqa: F401
    except ImportError:
        return False
    return True


# Module-level skip mark for suites that use GTK only inside test bodies —
# via @patch decorators targeting GUI modules, or code paths that import a
# GUI module at runtime outside a mock_gtk() context. Suites that import
# GTK-dependent modules at module level must instead use import_or_skip_gi so
# collection survives without gi. Both are listed in
# tests/requirements.manifest (enforced by test_gui_infrastructure.py).
requires_gi = pytest.mark.skipif(
    not _detect_gi(),
    reason="GTK bindings (gi) not available",
)


def import_gui_fresh(name):
    """Import GUI module *name* bound to the caller's active mock_gtk context.

    Call inside a ``mock_gtk()`` context. Pops *name* and every module in
    ``GUI_MODULES`` from ``sys.modules`` first, so the import re-executes and
    the module plus its whole GUI closure bind to THIS context's mocks —
    never a stale copy cached by another suite (mock- or real-bound), which
    produced cross-suite flakes under xdist. The closure is restored to its
    prior bindings afterwards (only *name* keeps the fresh binding), so
    sticky-binding suites that cached their module at collection time — for
    example a suite whose @patch decorators resolve that module — are not
    disturbed.
    """
    import importlib

    saved = {n: sys.modules[n] for n in GUI_MODULES if n in sys.modules}
    sys.modules.pop(name, None)
    try:
        for module_name in GUI_MODULES:
            sys.modules.pop(module_name, None)
        return importlib.import_module(name)
    finally:
        for module_name, module in saved.items():
            if module_name != name:
                sys.modules[module_name] = module


def import_or_skip_gi(name):
    """Import *name*, skipping the whole calling suite if GTK (gi) is missing.

    Use at module level in suites that import GTK-dependent modules without
    ``mock_gtk()`` (see ``tests/requirements.manifest``). Only an ImportError
    chain rooted at gi produces a skip; any other import failure is re-raised
    so real regressions stay red.

    Pair with ``pytestmark = requires_gi``: if another suite already imported
    *name* under ``mock_gtk()``, the sys.modules cache holds a mock-bound
    module and this guard cannot detect the missing gi — the skipif marker
    then keeps the suite's tests from running against mocks.
    """
    import importlib

    try:
        return importlib.import_module(name)
    except ImportError as exc:
        if (getattr(exc, "name", "") or "").split(".")[0] == "gi":
            import pytest

            pytest.skip(
                "GTK bindings (gi) not available; skipping GUI-dependent suite",
                allow_module_level=True,
            )
        raise


@contextlib.contextmanager
def mock_gtk(fresh=False):
    """Patch gi.repository so GUI modules can be imported without a display.

    When *fresh* is True, every loaded GUI module (see ``GUI_MODULES``) is
    first evicted from ``sys.modules`` and restored on exit, so imports inside
    the context bind this context's ``Gtk`` mock and shared ``MagicMock``
    return-value call history does not accumulate across tests. Without
    *fresh*, the first context that imported a GUI module keeps winning for
    the rest of the session (its bound mocks are the ones the module uses).
    """
    gi_mock = MagicMock()
    gtk_mock = MagicMock()
    pango_mock = MagicMock()
    gdk_mock = MagicMock()
    gobject_mock = MagicMock()

    gi_mock.require_version = MagicMock()

    # FakeWindow allows subclasses to set real attributes on self
    class FakeWindow:
        def __init__(self, *args, **kwargs):
            pass

        def __getattr__(self, name):
            return MagicMock()

    gtk_mock.Window = FakeWindow
    gtk_mock.Box = MagicMock()
    gtk_mock.Label = MagicMock()
    gtk_mock.Entry = MagicMock()
    gtk_mock.Button = MagicMock()
    gtk_mock.TreeView = MagicMock()
    gtk_mock.TreeStore = MagicMock()
    gtk_mock.ScrolledWindow = MagicMock()
    gtk_mock.MessageDialog = MagicMock()
    gtk_mock.Menu = MagicMock()
    gtk_mock.MenuItem = MagicMock()
    gtk_mock.Clipboard = MagicMock()
    gtk_mock.Image = MagicMock()
    gtk_mock.ResponseType = MagicMock()
    gtk_mock.ResponseType.CANCEL = 0
    gtk_mock.ResponseType.OK = 1
    gtk_mock.ResponseType.YES = 2
    gtk_mock.ResponseType.NO = 3
    gtk_mock.SelectionMode = MagicMock()
    gtk_mock.SelectionMode.SINGLE = 0
    gtk_mock.SelectionMode.MULTIPLE = 1
    gtk_mock.MessageType = MagicMock()
    gtk_mock.MessageType.WARNING = 1
    gtk_mock.ButtonsType = MagicMock()
    gtk_mock.ButtonsType.YES_NO = 1
    gtk_mock.Orientation = MagicMock()
    gtk_mock.Orientation.HORIZONTAL = 1
    gtk_mock.Orientation.VERTICAL = 2
    gtk_mock.Align = MagicMock()
    gtk_mock.Align.START = 1
    gtk_mock.PolicyType = MagicMock()
    gtk_mock.PolicyType.AUTOMATIC = 1
    gtk_mock.IconSize = MagicMock()
    gtk_mock.IconSize.BUTTON = 1
    gtk_mock.TreeViewGridLines = MagicMock()
    gtk_mock.TreeViewGridLines.HORIZONTAL = 1
    gtk_mock.Pango = pango_mock
    gtk_mock.Pango.Weight = MagicMock()
    gtk_mock.Pango.Weight.NORMAL = 400
    gtk_mock.Pango.Style = MagicMock()
    gtk_mock.Pango.Style.NORMAL = 0
    gtk_mock.Pango.Style.ITALIC = 2

    # WebKit2 mock
    webkit_mock = MagicMock()
    webkit_mock.WebView = MagicMock()
    webkit_mock.WebView.new_with_user_content_manager = MagicMock()
    webkit_mock.WebView.evaluate_javascript = MagicMock()
    webkit_mock.WebView.evaluate_javascript_finish = MagicMock()
    webkit_mock.WebView.return_value.get_settings.return_value = MagicMock()
    webkit_mock.WebView.return_value.evaluate_javascript = MagicMock()
    webkit_mock.WebView.return_value.evaluate_javascript_finish = MagicMock()
    webkit_mock.NavigationPolicyDecision = MagicMock()
    webkit_mock.NavigationPolicyDecision.get_navigation_action = MagicMock(
        return_value=MagicMock(get_request=MagicMock(return_value=MagicMock(get_uri=MagicMock())))
    )
    webkit_mock.PolicyDecisionType = MagicMock()
    webkit_mock.PolicyDecisionType.NAVIGATION_ACTION = 0
    webkit_mock.PolicyDecisionType.NEW_WINDOW_ACTION = 1
    webkit_mock.PolicyDecisionType.RESPONSE = 2
    webkit_mock.LoadEvent = MagicMock()
    webkit_mock.LoadEvent.STARTED = 0
    webkit_mock.LoadEvent.COMMITTED = 1
    webkit_mock.LoadEvent.FINISHED = 2
    webkit_mock.LoadEvent.REDIRECTED = 3
    webkit_mock.UserContentManager = MagicMock()
    webkit_mock.UserStyleSheet = MagicMock()
    webkit_mock.UserStyleSheet.new = MagicMock()
    webkit_mock.UserScript = MagicMock()
    webkit_mock.UserScript.new = MagicMock()
    webkit_mock.UserContentInjectedFrames = MagicMock()
    webkit_mock.UserContentInjectedFrames.ALL_FRAMES = 0
    webkit_mock.UserStyleLevel = MagicMock()
    webkit_mock.UserStyleLevel.USER = 0
    webkit_mock.UserScriptInjectionTime = MagicMock()
    webkit_mock.UserScriptInjectionTime.START = 0
    webkit_mock.UserScriptInjectionTime.END = 1

    # GLib mock: markup escaping is REAL so markup-composing helpers
    # (gui_helpers.section_header / show_note) render actual strings under
    # the mocks and note/header assertions see text, not MagicMock reprs.
    # Everything else (idle_add, timeout_add, ...) stays auto-mocked.
    def _markup_escape_text(text):
        # Same character set as GLib.markup_escape_text; & must go first.
        return (
            str(text)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("'", "&apos;")
            .replace('"', "&quot;")
        )

    glib_mock = MagicMock()
    glib_mock.markup_escape_text = _markup_escape_text

    modules = {
        "gi": gi_mock,
        "gi.repository": gi_mock.repository,
        "gi.repository.Gtk": gtk_mock,
        "gi.repository.Pango": pango_mock,
        "gi.repository.Gdk": gdk_mock,
        "gi.repository.GObject": gobject_mock,
        "gi.repository.GLib": glib_mock,
        "gi.repository.WebKit2": webkit_mock,
    }

    # Build the nested module structure
    gi_mock.repository.Gtk = gtk_mock
    gi_mock.repository.Pango = pango_mock
    gi_mock.repository.Gdk = gdk_mock
    gi_mock.repository.GObject = gobject_mock
    gi_mock.repository.GLib = glib_mock
    gi_mock.repository.WebKit2 = webkit_mock

    # Fresh mode: evict GUI modules so imports inside the context re-bind to
    # this context's mocks. Previously loaded objects are restored on exit so
    # the rest of the session keeps consistent cross-module references.
    evicted = {}
    if fresh:
        for name in GUI_MODULES:
            if name in sys.modules:
                evicted[name] = sys.modules.pop(name)

    orig_modules = dict(sys.modules)
    for name, mod in modules.items():
        sys.modules[name] = mod

    try:
        yield gtk_mock
    finally:
        # Restore only the modules we replaced
        for name in modules:
            if name in orig_modules:
                sys.modules[name] = orig_modules[name]
            else:
                sys.modules.pop(name, None)
        # Restore GUI modules evicted for freshness
        for name, mod in evicted.items():
            sys.modules[name] = mod
