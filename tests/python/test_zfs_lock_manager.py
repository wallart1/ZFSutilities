"""Tests for python/zfs_lock_manager.py: two-node behavior, script naming, lock caller."""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import zfs_lock_manager as zlm

_TWO_NODE_CFG = {
    "mode": "two-node",
    "this_host": "tweety",
    "storage_host": "stewie",
    "compute_host": "tweety",
    "storage_ip": "10.0.0.1",
    "pools": {"threeamigos"},
}


class TestRemoteAcquire(unittest.TestCase):
    def setUp(self):
        self.lock_dir = tempfile.mkdtemp()
        self._orig_dir = zlm.ZFSLOCK_DIR
        zlm.ZFSLOCK_DIR = self.lock_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self.lock_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self.lock_dir, ".pids")
        os.makedirs(zlm.ZFSLOCK_LOCKS_DIR, exist_ok=True)
        os.makedirs(zlm.ZFSLOCK_PIDS_DIR, exist_ok=True)
        zlm._node_config_cache = _TWO_NODE_CFG
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def tearDown(self):
        zlm.ZFSLOCK_DIR = self._orig_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self._orig_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self._orig_dir, ".pids")
        zlm._node_config_cache = None
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def _make_popen(self, line="LOCKED /run/lock/zfsutilities/.locks/threeamigos%2Fpve.lock"):
        proc = MagicMock()
        proc.stdout.readline.return_value = line + "\n"
        proc.stdout.fileno.return_value = 3
        return proc

    @patch.dict(os.environ, {"ZFSLOCK_REMOTE_BIN": "/usr/local/lib/zfsutilities/current/bin"})
    def test_remote_acquire_returns_remote_id(self):
        proc = self._make_popen()
        with patch("zfs_lock_manager.subprocess.Popen", return_value=proc):
            with patch("zfs_lock_manager.select.select", return_value=([proc.stdout], [], [])):
                lock_id = zlm.acquire("threeamigos/pve", "w", "test")

        self.assertTrue(lock_id.startswith("REMOTE:"))
        self.assertIn("threeamigos%2Fpve.lock", lock_id)
        self.assertIn("/run/lock/zfsutilities/.locks/threeamigos%2Fpve.lock", zlm._remote_holds)

    @patch.dict(os.environ, {"ZFSLOCK_REMOTE_BIN": "/usr/local/lib/zfsutilities/current/bin"})
    def test_remote_acquire_conflict_raises(self):
        proc = self._make_popen("CONFLICT dataset=threeamigos/pve type=w pid=123 script=test")
        with patch("zfs_lock_manager.subprocess.Popen", return_value=proc):
            with patch("zfs_lock_manager.select.select", return_value=([proc.stdout], [], [])):
                with self.assertRaises(RuntimeError) as ctx:
                    zlm.acquire("threeamigos/pve", "w")
        self.assertIn(
            "CONFLICT dataset=threeamigos/pve type=w pid=123 script=test",
            str(ctx.exception),
        )
        proc.kill.assert_called()

    @patch.dict(os.environ, {"ZFSLOCK_REMOTE_BIN": "/usr/local/lib/zfsutilities/current/bin"})
    def test_remote_release_terminates_holder(self):
        proc = self._make_popen()
        with patch("zfs_lock_manager.subprocess.Popen", return_value=proc):
            with patch("zfs_lock_manager.select.select", return_value=([proc.stdout], [], [])):
                lock_id = zlm.acquire("threeamigos/pve", "w")
        self.assertTrue(zlm.release(lock_id))
        proc.terminate.assert_called()

    def _popen_command_for(self, **acquire_kwargs):
        """Run one patched remote acquire and return the lock id and the agent's arguments.

        The agent command is one shell-quoted string at the end of the SSH
        argument list; split it so the ``hold`` arguments can be compared.
        """
        proc = self._make_popen()
        with patch.dict(os.environ, {"ZFSLOCK_REMOTE_BIN": "/opt/zfsutilities/bin"}):
            with patch("zfs_lock_manager.subprocess.Popen", return_value=proc) as popen:
                with patch("zfs_lock_manager.select.select", return_value=([proc.stdout], [], [])):
                    lock_id = zlm.acquire("threeamigos/pve", "w", **acquire_kwargs)
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()
        agent_command = shlex.split(popen.call_args.args[0][-1])
        return lock_id, agent_command[1:]

    def test_remote_acquire_sends_the_caller_as_a_fourth_argument(self):
        lock_id, hold_args = self._popen_command_for(
            description="remote test", caller="root-backup-dailybackup"
        )
        self.assertTrue(lock_id.startswith("REMOTE:"))
        self.assertEqual(
            hold_args, ["hold", "threeamigos/pve", "w", "remote test", "root-backup-dailybackup"]
        )

    def test_remote_acquire_sends_no_fourth_argument_without_a_caller(self):
        with patch.dict(os.environ):
            os.environ.pop("ZFSLOCK_CALLER", None)
            _, hold_args = self._popen_command_for(description="remote test")
        self.assertEqual(hold_args, ["hold", "threeamigos/pve", "w", "remote test"])

    def test_remote_acquire_takes_the_caller_from_the_environment(self):
        with patch.dict(os.environ, {"ZFSLOCK_CALLER": "nightly-profile"}):
            _, hold_args = self._popen_command_for()
        self.assertEqual(hold_args, ["hold", "threeamigos/pve", "w", "", "nightly-profile"])


class TestRemoteCheckAndList(unittest.TestCase):
    def setUp(self):
        zlm._node_config_cache = _TWO_NODE_CFG
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def tearDown(self):
        zlm._node_config_cache = None
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def test_remote_check_returns_true_when_available(self):
        result = MagicMock()
        result.returncode = 0
        result.stdout = '{"available": true}\n'
        with patch("zfs_lock_manager.subprocess.run", return_value=result):
            self.assertTrue(zlm.check("threeamigos/pve", "w"))

    def test_remote_check_returns_false_when_locked(self):
        result = MagicMock()
        result.returncode = 0
        result.stdout = (
            '{"available": false, "conflict": {"dataset":"threeamigos/pve",'
            '"type":"w","pid":"123","script":"test","acquired":"","description":""}}\n'
        )
        with patch("zfs_lock_manager.subprocess.run", return_value=result):
            self.assertFalse(zlm.check("threeamigos/pve", "w"))

    def test_remote_list_merges_with_local(self):
        result = MagicMock()
        result.returncode = 0
        result.stdout = (
            '[\n  {"dataset":"threeamigos/pve","type":"w","pid":"123","script":"test",'
            '"acquired":"2026-01-01T00:00:00","description":""}\n]\n'
        )
        with patch("zfs_lock_manager.subprocess.run", return_value=result):
            locks = zlm.list_active_locks()

        datasets = {lock["dataset"] for lock in locks}
        self.assertIn("threeamigos/pve", datasets)
        remote_lock = next(lock for lock in locks if lock["dataset"] == "threeamigos/pve")
        self.assertEqual(remote_lock["host"], "stewie")
        # A lock that records no caller still carries the key, empty.
        self.assertEqual(remote_lock["caller"], "")

    def test_remote_list_includes_a_recorded_caller(self):
        result = MagicMock()
        result.returncode = 0
        result.stdout = (
            '[\n  {"dataset":"threeamigos/pve","type":"w","pid":"123",'
            '"script":"zfs-send-receive","caller":"root-backup-dailybackup",'
            '"acquired":"2026-01-01T00:00:00","description":""}\n]\n'
        )
        with patch("zfs_lock_manager.subprocess.run", return_value=result):
            locks = zlm.list_active_locks()

        remote_lock = next(lock for lock in locks if lock["dataset"] == "threeamigos/pve")
        self.assertEqual(remote_lock["script"], "zfs-send-receive")
        self.assertEqual(remote_lock["caller"], "root-backup-dailybackup")


class TestScriptName(unittest.TestCase):
    """_script_name() must produce a name that appears in /proc cmdlines."""

    def test_plain_script_returns_basename(self):
        with patch.object(sys, "argv", ["/usr/local/lib/zfsutilities/current/bin/zfsdailybackup"]):
            self.assertEqual(zlm._script_name(), "zfsdailybackup")

    def test_python_dash_m_package_returns_package_name(self):
        # python -m pytest sets argv[0] to .../pytest/__main__.py, which
        # never appears in the process cmdline; the package name does.
        spec = MagicMock()
        spec.name = "pytest.__main__"
        main = sys.modules["__main__"]
        with patch.object(sys, "argv", ["/usr/lib/python3/dist-packages/pytest/__main__.py"]):
            with patch.object(main, "__spec__", spec, create=True):
                self.assertEqual(zlm._script_name(), "pytest")

    def test_python_dash_m_without_spec_falls_back_to_basename(self):
        main = sys.modules["__main__"]
        with patch.object(sys, "argv", ["/opt/somepkg/__main__.py"]):
            with patch.object(main, "__spec__", None, create=True):
                self.assertEqual(zlm._script_name(), "__main__.py")

    def test_empty_argv_returns_python(self):
        with patch.object(sys, "argv", []):
            self.assertEqual(zlm._script_name(), "python")

    def test_python_dash_c_returns_none(self):
        # pytest-xdist workers start as "python -c ..." and rewrite their own
        # cmdline to "[pytest-xdist running] ...", so "-c" can never be
        # matched against /proc/<pid>/cmdline. None tells stale-lock
        # detection to leave such locks alone instead of deleting live ones.
        with patch.object(sys, "argv", ["-c"]):
            self.assertIsNone(zlm._script_name())


class TestStaleLockUnverifiableScript(unittest.TestCase):
    """Locks with an unverifiable holder script must survive stale cleanup."""

    def setUp(self):
        self.lock_dir = tempfile.mkdtemp()
        self._orig_dir = zlm.ZFSLOCK_DIR
        zlm.ZFSLOCK_DIR = self.lock_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self.lock_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self.lock_dir, ".pids")
        os.makedirs(zlm.ZFSLOCK_LOCKS_DIR, exist_ok=True)
        os.makedirs(zlm.ZFSLOCK_PIDS_DIR, exist_ok=True)
        zlm._node_config_cache = None
        zlm._lock_refcounts.clear()

    def tearDown(self):
        zlm.ZFSLOCK_DIR = self._orig_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self._orig_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self._orig_dir, ".pids")
        zlm._node_config_cache = None
        zlm._lock_refcounts.clear()

    def _write_lock(self, dataset, script):
        lockfile = zlm._lock_file(dataset)
        data = {"dataset": dataset, "type": "w", "pid": os.getpid(), "script": script}
        with open(lockfile, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return lockfile

    def test_null_script_with_live_pid_is_not_stale(self):
        # "script": null means the holder's cmdline could never be verified
        # (python -c launcher); stale detection must not touch a live lock.
        lockfile = self._write_lock("pool/nullscript", None)
        self.assertFalse(zlm._is_stale(lockfile))
        self.assertEqual(zlm._cleanup_stale(), 0)
        self.assertTrue(os.path.isfile(lockfile))

    def test_missing_script_field_with_live_pid_is_not_stale(self):
        lockfile = self._write_lock("pool/nofield", None)
        data = {"dataset": "pool/nofield", "type": "w", "pid": os.getpid()}
        with open(lockfile, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertFalse(zlm._is_stale(lockfile))
        self.assertEqual(zlm._cleanup_stale(), 0)
        self.assertTrue(os.path.isfile(lockfile))

    @patch.dict(os.environ, {"ZFSLOCK_REMOTE_DISABLED": "1"})
    def test_acquire_under_python_dash_c_round_trips_null_script(self):
        # Real round-trip: acquiring while argv looks like "python -c ..."
        # records "script": null in the lock JSON, and stale cleanup then
        # leaves the (live) lock alone.
        with patch.object(sys, "argv", ["-c"]):
            lock_id = zlm.acquire("pool/dashc", "w")
        try:
            with open(lock_id, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.assertIsNone(data["script"])
            self.assertFalse(zlm._is_stale(lock_id))
            self.assertEqual(zlm._cleanup_stale(), 0)
            self.assertTrue(os.path.isfile(lock_id))
        finally:
            zlm.release(lock_id)


def _wait_holder_execed(pid, script="sleep", timeout=5.0):
    """Block until /proc/<pid>/cmdline shows *script* (the exec completed).

    Between fork and exec the child's cmdline still shows the PARENT's argv
    (the pytest worker). zlm's stale-lock detection reads that argv, finds
    the recorded script absent from a non-empty cmdline, and reaps the
    fabricated lock — the acquire() below then succeeds instead of raising,
    the xdist flake this wait removes (the window widens under full-suite
    load). Real holders never hit this: a process records its own script
    only after it is running that script.
    """
    deadline = time.monotonic() + timeout
    path = f"/proc/{pid}/cmdline"
    while time.monotonic() < deadline:
        try:
            with open(path, "rb") as f:
                cmdline = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            cmdline = ""
        if script in cmdline:
            return
        time.sleep(0.01)
    raise AssertionError(f"holder pid {pid} never showed {script!r} in its cmdline")


class TestLocalConflictDetails(unittest.TestCase):
    """A local conflict error must name the blocking holder(s)."""

    def setUp(self):
        self.lock_dir = tempfile.mkdtemp()
        self._orig_dir = zlm.ZFSLOCK_DIR
        zlm.ZFSLOCK_DIR = self.lock_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self.lock_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self.lock_dir, ".pids")
        os.makedirs(zlm.ZFSLOCK_LOCKS_DIR, exist_ok=True)
        os.makedirs(zlm.ZFSLOCK_PIDS_DIR, exist_ok=True)
        # localpool is not a storage-owned pool, so the lock stays local.
        zlm._node_config_cache = _TWO_NODE_CFG
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def tearDown(self):
        zlm.ZFSLOCK_DIR = self._orig_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self._orig_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self._orig_dir, ".pids")
        zlm._node_config_cache = None
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def test_local_conflict_message_names_holder(self):
        # A live holder whose script appears in its cmdline, so stale
        # cleanup keeps the fabricated lock in place.
        holder = subprocess.Popen(["sleep", "60"])
        _wait_holder_execed(holder.pid)
        # Cleanups run LIFO: wait must be registered first so terminate
        # fires before it — the reverse order waits out the holder's full
        # natural lifetime (60s per test).
        self.addCleanup(holder.wait)
        self.addCleanup(holder.terminate)
        lockfile = zlm._lock_file("localpool/fs")
        data = {
            "dataset": "localpool/fs",
            "type": "w",
            "pid": holder.pid,
            "script": "sleep",
            "acquired": "2026-10-06T00:25:37-04:00",
            "description": "holder desc",
        }
        with open(lockfile, "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.write("\n")

        with self.assertRaises(RuntimeError) as ctx:
            zlm.acquire("localpool/fs", "w", "contender")
        msg = str(ctx.exception)
        self.assertIn("cannot acquire w lock on localpool/fs", msg)
        self.assertIn("held by dataset='localpool/fs'", msg)
        self.assertIn("type=write", msg)
        self.assertIn(f"pid={holder.pid}", msg)
        self.assertIn("script='sleep'", msg)
        self.assertIn("description='holder desc'", msg)

    def test_local_conflict_message_names_every_holder(self):
        holders = [subprocess.Popen(["sleep", "60"]) for _ in range(2)]
        for proc in holders:
            _wait_holder_execed(proc.pid)
            # LIFO cleanups: wait registered before terminate (see above).
            self.addCleanup(proc.wait)
            self.addCleanup(proc.terminate)
        # One ancestor and one descendant lock both block a write on the
        # requested dataset in between.
        blocking = (
            ("localpool/parent", holders[0]),
            ("localpool/parent/mid/leaf", holders[1]),
        )
        for dataset, proc in blocking:
            data = {
                "dataset": dataset,
                "type": "w",
                "pid": proc.pid,
                "script": "sleep",
                "acquired": "2026-10-06T00:25:37-04:00",
                "description": f"{dataset} holder",
            }
            with open(zlm._lock_file(dataset), "w", encoding="utf-8") as f:
                json.dump(data, f)
                f.write("\n")

        with self.assertRaises(RuntimeError) as ctx:
            zlm.acquire("localpool/parent/mid", "w", "contender")
        msg = str(ctx.exception)
        self.assertIn("dataset='localpool/parent'", msg)
        self.assertIn("dataset='localpool/parent/mid/leaf'", msg)


class TestCheckLocal(unittest.TestCase):
    """check_local answers from local lock files and never goes remote."""

    def setUp(self):
        self.lock_dir = tempfile.mkdtemp()
        self._orig_dir = zlm.ZFSLOCK_DIR
        zlm.ZFSLOCK_DIR = self.lock_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self.lock_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self.lock_dir, ".pids")
        os.makedirs(zlm.ZFSLOCK_LOCKS_DIR, exist_ok=True)
        os.makedirs(zlm.ZFSLOCK_PIDS_DIR, exist_ok=True)
        # localpool is not a storage-owned pool, so the lock stays local;
        # threeamigos is storage-owned per _TWO_NODE_CFG (remote from tweety).
        zlm._node_config_cache = _TWO_NODE_CFG
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def tearDown(self):
        zlm.ZFSLOCK_DIR = self._orig_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self._orig_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self._orig_dir, ".pids")
        zlm._node_config_cache = None
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def _write_w_lock(self, dataset, pid, description="holder desc"):
        data = {
            "dataset": dataset,
            "type": "w",
            "pid": pid,
            "script": "sleep",
            "acquired": "2026-10-06T00:25:37-04:00",
            "description": description,
        }
        with open(zlm._lock_file(dataset), "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.write("\n")

    def test_no_locks_means_acquirable(self):
        self.assertTrue(zlm.check_local("localpool/fs", "w"))

    def test_pool_root_w_lock_blocks_descendant(self):
        # The Oct 29 production shape: an offsite send-receive held a write
        # lock on the destination pool root, fencing every dataset below it.
        holder = subprocess.Popen(["sleep", "60"])
        _wait_holder_execed(holder.pid)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.terminate)
        self._write_w_lock("localpool", holder.pid, "send-receive dest: temp -> localpool")

        self.assertFalse(zlm.check_local("localpool/fs", "w"))
        # The pool root is both the deepest ancestor and the explicit pool
        # candidate; it must be listed as a holder exactly once.
        holders = zlm.conflicting_lock_holders("localpool/fs", "w")
        self.assertEqual(len(holders), 1)
        self.assertEqual(holders[0]["dataset"], "localpool")
        self.assertEqual(holders[0]["type"], "write")
        self.assertEqual(holders[0]["description"], "send-receive dest: temp -> localpool")

    def test_never_contacts_remote_authority(self):
        with patch.object(zlm, "_check_remote", return_value=True) as mock_remote:
            # check() consults the remote authority for a storage-owned pool...
            self.assertTrue(zlm.check("threeamigos/pve", "w"))
            mock_remote.assert_called_once_with("threeamigos/pve", "w")
            # ...while check_local answers from local files only.
            self.assertTrue(zlm.check_local("threeamigos/pve", "w"))
            mock_remote.assert_called_once()

    def test_check_local_reads_local_holder_lock(self):
        holder = subprocess.Popen(["sleep", "60"])
        _wait_holder_execed(holder.pid)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.terminate)
        # A local lock file for a remote-authority dataset is unusual but
        # readable; check_local still reports it.
        self._write_w_lock("threeamigos/pve", holder.pid)
        self.assertFalse(zlm.check_local("threeamigos/pve", "w"))


class TestSamePidConversion(unittest.TestCase):
    """Same-PID acquire strengthens a held lock in place, never weakens it."""

    def setUp(self):
        self.lock_dir = tempfile.mkdtemp()
        self._orig_dir = zlm.ZFSLOCK_DIR
        zlm.ZFSLOCK_DIR = self.lock_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self.lock_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self.lock_dir, ".pids")
        os.makedirs(zlm.ZFSLOCK_LOCKS_DIR, exist_ok=True)
        os.makedirs(zlm.ZFSLOCK_PIDS_DIR, exist_ok=True)
        zlm._node_config_cache = _TWO_NODE_CFG
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def tearDown(self):
        zlm.ZFSLOCK_DIR = self._orig_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self._orig_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self._orig_dir, ".pids")
        zlm._node_config_cache = None
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def _read_lock(self, dataset):
        with open(zlm._lock_file(dataset), encoding="utf-8") as f:
            return json.load(f)

    def test_stronger_acquire_converts_in_place(self):
        lock_w = zlm.acquire("localpool/fs", "w", "initial write")
        self.assertTrue(os.path.isfile(lock_w))
        pid_before = self._read_lock("localpool/fs")["pid"]

        lock_x = zlm.acquire("localpool/fs", "x", "destroy upgrade")
        self.assertEqual(lock_x, lock_w)
        data = self._read_lock("localpool/fs")
        self.assertEqual(data["type"], "x")
        self.assertEqual(data["description"], "destroy upgrade")
        self.assertEqual(data["pid"], pid_before)
        self.assertEqual(data["dataset"], "localpool/fs")

        # Two acquisitions, two releases; the file survives the first.
        self.assertTrue(zlm.release(lock_x))
        self.assertTrue(os.path.isfile(lock_x))
        self.assertTrue(zlm.release(lock_x))
        self.assertFalse(os.path.isfile(lock_x))

    def test_weaker_acquire_keeps_stronger_type(self):
        lock_x = zlm.acquire("localpool/fs", "x", "held destroy")
        lock_w = zlm.acquire("localpool/fs", "w", "weaker request")
        self.assertEqual(lock_w, lock_x)
        self.assertEqual(self._read_lock("localpool/fs")["type"], "x")
        zlm.release(lock_w)
        zlm.release(lock_x)

    def test_equal_acquire_keeps_description(self):
        zlm.acquire("localpool/fs", "w", "first desc")
        zlm.acquire("localpool/fs", "w", "second desc")
        self.assertEqual(self._read_lock("localpool/fs")["description"], "first desc")
        zlm.release("localpool/fs")
        zlm.release("localpool/fs")

    def test_foreign_descendant_read_blocks_conversion(self):
        zlm.acquire("localpool/fs", "w", "initial write")
        holder = subprocess.Popen(["sleep", "60"])
        _wait_holder_execed(holder.pid)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.terminate)
        self._write_foreign_lock("localpool/fs/child", "r", holder.pid)

        with self.assertRaises(RuntimeError) as ctx:
            zlm.acquire("localpool/fs", "x", "blocked upgrade")
        self.assertIn("cannot convert", str(ctx.exception))
        # The held lock is untouched by the refusal.
        self.assertEqual(self._read_lock("localpool/fs")["type"], "w")
        zlm.release("localpool/fs")

    def _write_foreign_lock(self, dataset, lock_type, pid):
        data = {
            "dataset": dataset,
            "type": lock_type,
            "pid": pid,
            "script": "sleep",
            "acquired": "2026-11-16T00:00:00-05:00",
            "description": "foreign reader",
        }
        with open(zlm._lock_file(dataset), "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.write("\n")


class TestLockCaller(unittest.TestCase):
    """A lock records the job it was taken for; listings and refusals show it."""

    @staticmethod
    def _live_script():
        """Return the script name the product records for a lock taken here.

        The test file's name under a serial run. ``None`` under a parallel
        worker whose command line stays the ``python -c`` launcher (newer
        pytest versions do not rewrite it): the product records nothing it
        could not verify, and the stale check leaves such a lock alone.
        """
        return zlm._script_name()

    def setUp(self):
        self.lock_dir = tempfile.mkdtemp()
        self._orig_dir = zlm.ZFSLOCK_DIR
        zlm.ZFSLOCK_DIR = self.lock_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self.lock_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self.lock_dir, ".pids")
        os.makedirs(zlm.ZFSLOCK_LOCKS_DIR, exist_ok=True)
        os.makedirs(zlm.ZFSLOCK_PIDS_DIR, exist_ok=True)
        # Single-node: every lock, and the listing, stay local.
        zlm._node_config_cache = {"mode": "single-node", "this_host": "local"}
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ZFSLOCK_CALLER", None)

    def tearDown(self):
        zlm.ZFSLOCK_DIR = self._orig_dir
        zlm.ZFSLOCK_LOCKS_DIR = os.path.join(self._orig_dir, ".locks")
        zlm.ZFSLOCK_PIDS_DIR = os.path.join(self._orig_dir, ".pids")
        zlm._node_config_cache = None
        zlm._remote_holds.clear()
        zlm._lock_refcounts.clear()

    def _read_lock(self, dataset):
        with open(zlm._lock_file(dataset), encoding="utf-8") as f:
            return json.load(f)

    def _write_pool_holder(self, **fields):
        """Write a live pool-level lock held by this process with *fields*."""
        data = {
            "dataset": "localpool",
            "type": "w",
            "pid": os.getpid(),
            "script": self._live_script(),
            "acquired": "2026-12-05T00:17:01-05:00",
            "description": "send-receive source: localpool -> backup/localpool",
        }
        data.update(fields)
        with open(zlm._lock_file("localpool"), "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.write("\n")

    def test_acquire_records_the_caller_argument(self):
        lock = zlm.acquire(
            "localpool/fs", "w", "send-receive source", caller="root-backup-dailybackup"
        )
        data = self._read_lock("localpool/fs")
        self.assertEqual(data["caller"], "root-backup-dailybackup")
        # The script stays in the record beside the caller. Its value is
        # whatever the client can verify against the holder's command line:
        # None where that can never be checked (a pytest-xdist worker).
        self.assertEqual(data["script"], zlm._script_name())
        zlm.release(lock)

    def test_acquire_takes_the_caller_from_the_environment(self):
        os.environ["ZFSLOCK_CALLER"] = "nightly-profile"
        zlm.acquire("localpool/fs", "w")
        self.assertEqual(self._read_lock("localpool/fs")["caller"], "nightly-profile")

    def test_an_explicit_caller_wins_over_the_environment(self):
        os.environ["ZFSLOCK_CALLER"] = "outer job"
        zlm.acquire("localpool/fs", "w", caller="inner job")
        self.assertEqual(self._read_lock("localpool/fs")["caller"], "inner job")

    def test_acquire_without_a_caller_records_no_field(self):
        zlm.acquire("localpool/fs", "w")
        self.assertNotIn("caller", self._read_lock("localpool/fs"))

    def test_an_empty_caller_argument_overrides_the_environment(self):
        os.environ["ZFSLOCK_CALLER"] = "outer job"
        zlm.acquire("localpool/fs", "w", caller="")
        self.assertNotIn("caller", self._read_lock("localpool/fs"))

    def test_the_lock_context_manager_passes_the_caller(self):
        with zlm.lock("localpool/fs", "w", "snapshot", caller="Datasets page"):
            self.assertEqual(self._read_lock("localpool/fs")["caller"], "Datasets page")
        self.assertFalse(os.path.exists(zlm._lock_file("localpool/fs")))

    def test_the_caller_is_normalized_like_the_bash_lock_manager(self):
        cases = [
            # Control characters become spaces; quotes cannot break the JSON.
            ('  Dan\'s \t"nightly"\n(pool/data)  run  ', "Dan's 'nightly' (pool/data) run"),
            # An 80-byte cap.
            ("a" * 90, "a" * 80),
            # The cap lands inside a two-byte character: back off, never split.
            ("a" * 79 + "üü tail", "a" * 79),
        ]
        for supplied, expected in cases:
            with self.subTest(supplied=supplied[:12]):
                self.assertEqual(zlm._normalize_caller(supplied), expected)

    def test_an_empty_or_unprintable_caller_normalizes_to_nothing(self):
        for value in (None, "", "  \t\n ", "\x00\x1f"):
            with self.subTest(value=value):
                self.assertEqual(zlm._normalize_caller(value), "")

    def test_quotes_and_backslashes_cannot_survive_normalization_intact(self):
        # A double quote would end the JSON string the bash writer emits.
        for supplied, expected in (('"\\', "'"), ('a\\b"c', "ab'c")):
            with self.subTest(supplied=supplied):
                self.assertEqual(zlm._normalize_caller(supplied), expected)

    def test_a_stronger_acquire_keeps_the_lock_caller(self):
        lock_w = zlm.acquire("localpool/fs", "w", "initial write", caller="root-backup-dailybackup")
        lock_x = zlm.acquire("localpool/fs", "x", "destroy upgrade")
        self.assertEqual(lock_x, lock_w)
        data = self._read_lock("localpool/fs")
        self.assertEqual(data["type"], "x")
        self.assertEqual(data["caller"], "root-backup-dailybackup")
        zlm.release(lock_x)
        zlm.release(lock_x)

    def test_list_active_locks_reports_the_caller(self):
        with_caller = zlm.acquire("localpool/with", "w", "send", caller="root-backup-dailybackup")
        without = zlm.acquire("localpool/without", "w", "prune")
        locks = {lock["dataset"]: lock for lock in zlm.list_active_locks()}
        self.assertEqual(locks["localpool/with"]["caller"], "root-backup-dailybackup")
        self.assertEqual(locks["localpool/with"]["script"], zlm._script_name())
        # A lock that records no caller still carries the key, empty.
        self.assertEqual(locks["localpool/without"]["caller"], "")
        zlm.release(with_caller)
        zlm.release(without)

    def test_refusal_details_name_the_caller(self):
        self._write_pool_holder(caller="root-backup-dailybackup")
        holders = zlm.conflicting_lock_holders("localpool/fs", "w")
        self.assertEqual([holder["caller"] for holder in holders], ["root-backup-dailybackup"])
        detail = zlm.format_lock_holders(holders)
        # The refusal shows the script a lock recorded. One taken where the
        # name cannot be verified records none, and the refusal shows none.
        if self._live_script():
            self.assertIn(f"script='{self._live_script()}'", detail)
        else:
            self.assertNotIn("script=", detail)
        self.assertIn("caller='root-backup-dailybackup'", detail)

    def test_a_local_conflict_error_names_the_caller(self):
        self._write_pool_holder(caller="root-backup-dailybackup")
        with self.assertRaises(RuntimeError) as ctx:
            zlm.acquire("localpool/fs", "w", "contender")
        self.assertIn("caller='root-backup-dailybackup'", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
