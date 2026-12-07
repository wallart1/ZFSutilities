"""Integration tests for concurrent profile execution.

These tests verify that the Phase 0--5 locking pieces cooperate when two
profile_runner.py executions overlap.  They run each profile in a separate
subprocess so the dataset lock manager sees different PIDs, just like real
concurrent cron jobs or GUI runs.
"""

import multiprocessing
import os
import queue
import re
import sys
import time
import unittest
from unittest.mock import patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import profile_runner
import zfs_lock_manager as zlm
from test_support import temp_config_dir, temp_lock_dir

# ---------------------------------------------------------------------------
# Bash-script parsing helpers for the mock Popen implementation.
# ---------------------------------------------------------------------------


def _extract_send_receive_datasets(script):
    """Return (sourcefs, destfs) from a send-receive bash script, or (None, None)."""
    source_match = re.search(r'sourcefs="([^"]+)"', script)
    dest_match = re.search(r'destfs="([^"]+)"', script)
    if source_match and dest_match:
        return source_match.group(1), dest_match.group(1)
    return None, None


def _extract_cleanup_pool(script):
    """Return the pool name being pruned by a cleanup script, or None."""
    # Direct: cleanup "pool" "" "label"
    m = re.search(r'cleanup\s+"([^"]+)"\s+""', script)
    if m:
        return m.group(1)
    # Loop: for pool in "tank" "archive"; do cleanup "$pool" ...
    m = re.search(r"for pool in ([^;]+); do", script)
    if m:
        first = m.group(1).split()[0]
        return first.strip('"')
    return None


# ---------------------------------------------------------------------------
# Mock Popen that simulates per-dataset locking inside bash steps.
# ---------------------------------------------------------------------------


class _LockingPopen:
    """Popen stand-in that acquires zfs_lock_manager locks while "running".

    The lock type and datasets are inferred from the bash script content so
    the test exercises the same hierarchical conflict rules used by the real
    bash scripts.
    """

    def __init__(self, delay=1.0):
        self.delay = delay

    def __call__(self, cmd, **kwargs):
        if not (isinstance(cmd, list) and len(cmd) >= 3 and cmd[0] == "bash" and cmd[1] == "-c"):
            return self._completed("", rc=0)

        script = cmd[2]
        datasets = []

        source, dest = _extract_send_receive_datasets(script)
        if source and dest:
            datasets.extend([source, dest])

        pool = _extract_cleanup_pool(script)
        if pool:
            datasets.append(pool)

        if not datasets:
            # Pre/post scripts or other non-ZFS steps succeed immediately.
            return self._completed("", rc=0)

        # Acquire locks in deterministic order to avoid deadlocks.
        datasets = sorted(set(datasets))
        lock_ids = []
        try:
            for ds in datasets:
                lock_id = zlm.acquire(ds, "w", f"mock step for {ds}")
                lock_ids.append(lock_id)
        except RuntimeError as exc:
            for lock_id in lock_ids:
                zlm.release(lock_id)
            return self._completed(str(exc), rc=1)

        # Hold the locks for the simulated duration of the step.
        time.sleep(self.delay)

        for lock_id in lock_ids:
            zlm.release(lock_id)

        return self._completed("", rc=0)

    @staticmethod
    def _completed(stdout, rc=0):
        class _MockProc:
            def __init__(self, stdout, rc):
                # A real pipe, already at EOF: profile_runner reads a step's
                # output with timed reads on the file descriptor, and closes
                # the pipe when the step is done (`with process.stdout:`).
                read_fd, write_fd = os.pipe()
                os.write(write_fd, stdout.encode())
                os.close(write_fd)
                self.stdout = os.fdopen(read_fd, "r")
                self.returncode = rc

            def wait(self):
                return self.returncode

        return _MockProc(stdout, rc)


# ---------------------------------------------------------------------------
# Profile fixtures.
# ---------------------------------------------------------------------------


def _backup_profile(source, dest, label="dailybackup"):
    return {
        "config": {
            "variables": {"label": label},
            "pull_steps": [],
            "send_receive_steps": [
                {"source": source, "dest": dest, "active": True},
            ],
            "post_steps": {"run_retention": False, "remove_snapfile": False},
            "pre_backup_script_enabled": False,
            "post_backup_script_enabled": False,
        }
    }


def _retention_profile(pool, label="dailybackup"):
    return {
        "config": {
            "prune_label": label,
            "prune_pools": [pool],
        }
    }


# ---------------------------------------------------------------------------
# Subprocess worker.
# ---------------------------------------------------------------------------


def _run_profile_worker(profile, runner_name, result_queue):
    """Run a profile in a child process and report the result.

    The temp directory overrides from the parent process are inherited via
    fork, so the child uses the same isolated lock/config directories.
    """
    # After fork(), the child inherits a copy of the parent's lock refcount
    # table. Start with a clean slate so stale entries from earlier tests do
    # not confuse the lock manager inside this worker.
    zlm._lock_refcounts.clear()
    runner = getattr(profile_runner, runner_name)
    # profile_runner.subprocess IS the global subprocess module, so patching
    # profile_runner.subprocess.Popen would replace Popen process-wide in
    # this forked child and break the child's own subprocess.run users (e.g.
    # node_config.load_node_config during zlm.acquire). Give profile_runner a
    # shim namespace that delegates everything to the real module except
    # Popen.
    import subprocess as _real_subprocess
    import types

    shim = types.SimpleNamespace(**vars(_real_subprocess))
    shim.Popen = _LockingPopen()
    # Managed-pool scope: the fixtures' pools count as managed; the child
    # has no usable zpool as the unprivileged test user.
    with patch.object(profile_runner, "subprocess", shim):
        with patch.object(
            profile_runner, "_managed_pools", return_value={"tank", "backup", "archive"}
        ):
            rc = runner(profile, {}, "/bin")
    result_queue.put(rc)


# ---------------------------------------------------------------------------
# Test cases.
# ---------------------------------------------------------------------------


class TestConcurrentProfiles(unittest.TestCase):
    """Concurrent profile execution scenarios using separate subprocesses."""

    def setUp(self):
        """Start each test with a clean lock refcount table."""
        zlm._lock_refcounts.clear()

    @staticmethod
    def _wait_for_lock(dataset, locked=True, timeout=10.0):
        """Poll until *dataset* is locked or unlocked.

        Uses zfs_lock_manager.check, which returns False when a w lock is
        already held.  This avoids timing races when coordinating processes.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            can_acquire = zlm.check(dataset, "w")
            if locked:
                if not can_acquire:
                    return
            else:
                if can_acquire:
                    return
            time.sleep(0.01)
        # On timeout, dump the current lock directory contents for diagnosis.
        lock_dir = zlm.ZFSLOCK_LOCKS_DIR
        try:
            lock_files = os.listdir(lock_dir) if os.path.isdir(lock_dir) else []
        except OSError:
            lock_files = []
        raise RuntimeError(
            f"timed out waiting for {dataset} lock state locked={locked}; "
            f"lock files in {lock_dir}: {lock_files}"
        )

    def _run_two_profiles(self, profile_a, profile_b, runner_a, runner_b, wait_dataset=None):
        """Run two profiles in separate processes and return (rc_a, rc_b).

        If *wait_dataset* is set, process B is not started until process A has
        acquired a w lock on that dataset.
        """
        ctx = multiprocessing.get_context("fork")
        result_a = ctx.Queue()
        result_b = ctx.Queue()

        p1 = ctx.Process(
            target=_run_profile_worker,
            args=(profile_a, runner_a, result_a),
        )
        p1.start()
        if wait_dataset:
            self._wait_for_lock(wait_dataset, locked=True)
        p2 = ctx.Process(
            target=_run_profile_worker,
            args=(profile_b, runner_b, result_b),
        )
        p2.start()

        p1.join(timeout=15)
        p2.join(timeout=15)

        # Use a generous timeout for the result queue; the background feeder
        # thread can be delayed under heavy load even though join() returned.
        try:
            rc_a = result_a.get(timeout=5) if p1.exitcode == 0 else p1.exitcode
            rc_b = result_b.get(timeout=5) if p2.exitcode == 0 else p2.exitcode
        except queue.Empty as exc:
            raise RuntimeError(
                f"result queue timeout: p1.exitcode={p1.exitcode}, "
                f"p1.is_alive()={p1.is_alive()}, p2.exitcode={p2.exitcode}, "
                f"p2.is_alive()={p2.is_alive()}"
            ) from exc

        if p1.is_alive():
            p1.terminate()
            p1.join()
        if p2.is_alive():
            p2.terminate()
            p2.join()

        return rc_a, rc_b

    def test_disjoint_datasets_both_succeed(self):
        """Two profiles touching disjoint datasets run to completion."""
        with temp_config_dir(), temp_lock_dir():
            profile_a = _backup_profile("tank/a", "backup/a")
            profile_b = _backup_profile("tank/b", "backup/b")

            rc_a, rc_b = self._run_two_profiles(
                profile_a,
                profile_b,
                "run_backup_profile",
                "run_backup_profile",
            )

        self.assertEqual(rc_a, 0, f"profile A failed with rc={rc_a}")
        self.assertEqual(rc_b, 0, f"profile B failed with rc={rc_b}")

    def test_same_dataset_one_blocked(self):
        """Two profiles targeting the same dataset cannot both hold the lock."""
        with temp_config_dir(), temp_lock_dir():
            # Use different labels so snapshot-name generation does not
            # serialize the two profiles before the dataset lock test.
            profile_a = _backup_profile("tank/share", "backup/share", label="dailybackup")
            profile_b = _backup_profile("tank/share", "backup/share", label="weeklybackup")

            rc_a, rc_b = self._run_two_profiles(
                profile_a,
                profile_b,
                "run_backup_profile",
                "run_backup_profile",
                wait_dataset="tank/share",
            )

        # Exactly one should succeed; the other must fail safely.
        self.assertIn(
            0,
            (rc_a, rc_b),
            f"expected one profile to succeed; rc_a={rc_a}, rc_b={rc_b}",
        )
        self.assertNotEqual(
            rc_a,
            rc_b,
            f"expected one profile to fail; rc_a={rc_a}, rc_b={rc_b}",
        )

    def test_backup_and_prune_serialize(self):
        """A prune step fails safely while a backup holds the dataset.

        The hierarchical lock rules block a w lock on pool "tank" when a
        descendant dataset "tank/share" is already locked for the backup.
        """
        with temp_config_dir(), temp_lock_dir():
            profile_backup = _backup_profile("tank/share", "backup/share")
            profile_prune = _retention_profile("tank")

            rc_backup, rc_prune = self._run_two_profiles(
                profile_backup,
                profile_prune,
                "run_backup_profile",
                "run_retention_profile",
                wait_dataset="tank/share",
            )

        # The backup should complete normally.
        self.assertEqual(rc_backup, 0, f"backup failed with rc={rc_backup}")
        # The prune must not corrupt anything; because headless mode aborts on
        # lock conflict, it fails safely with rc=1.
        self.assertEqual(rc_prune, 1, f"prune did not fail safely, rc={rc_prune}")


if __name__ == "__main__":
    unittest.main()
