"""Tests for scrub_manager.py — scrub parsing, queue logic, system timers."""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import feature_config
import file_locking
import scrub_manager as sm
from test_support import capture_logs, import_gui_fresh, temp_config_dir


class TestScrubControlStateChecking(unittest.TestCase):
    """Scrub control functions use live zpool status, not dataset locks."""

    def _info(self, state):
        """Build a ScrubInfo with the given state."""
        return sm.ScrubInfo(state=state)

    def test_start_scrub_succeeds_when_none(self):
        repo = MagicMock()
        repo.start_scrub.return_value = True
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.NONE)):
            self.assertTrue(sm.start_scrub("tank", repo=repo))
        repo.start_scrub.assert_called_once_with("tank", timeout=30)

    def test_start_scrub_skips_when_scanning(self):
        repo = MagicMock()
        with patch.object(
            sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.SCANNING)
        ):
            self.assertFalse(sm.start_scrub("tank", repo=repo))
        repo.start_scrub.assert_not_called()

    def test_start_scrub_skips_when_paused(self):
        repo = MagicMock()
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.PAUSED)):
            self.assertFalse(sm.start_scrub("tank", repo=repo))
        repo.start_scrub.assert_not_called()

    def test_start_scrub_returns_false_on_repo_failure(self):
        repo = MagicMock()
        repo.start_scrub.return_value = False
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.NONE)):
            self.assertFalse(sm.start_scrub("tank", repo=repo))

    def test_start_scrub_returns_false_on_exception(self):
        repo = MagicMock()
        repo.start_scrub.side_effect = OSError("no zpool")
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.NONE)):
            self.assertFalse(sm.start_scrub("tank", repo=repo))

    def test_pause_scrub_succeeds_when_scanning(self):
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        with patch.object(
            sm,
            "get_pool_scrub_info",
            side_effect=[
                self._info(sm.ScrubState.SCANNING),
                self._info(sm.ScrubState.PAUSED),
            ],
        ):
            self.assertTrue(sm.pause_scrub("tank", repo=repo))
        repo.pause_scrub.assert_called_once_with("tank", timeout=30)

    def test_pause_scrub_skips_when_none(self):
        repo = MagicMock()
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.NONE)):
            self.assertFalse(sm.pause_scrub("tank", repo=repo))
        repo.pause_scrub.assert_not_called()

    def test_pause_scrub_skips_when_paused(self):
        repo = MagicMock()
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.PAUSED)):
            self.assertFalse(sm.pause_scrub("tank", repo=repo))
        repo.pause_scrub.assert_not_called()

    def test_pause_scrub_skips_when_finished(self):
        repo = MagicMock()
        info = self._info(sm.ScrubState.FINISHED)
        with patch.object(sm, "get_pool_scrub_info", return_value=info):
            self.assertFalse(sm.pause_scrub("tank", repo=repo))
        repo.pause_scrub.assert_not_called()

    def test_pause_scrub_skips_when_canceled(self):
        repo = MagicMock()
        info = self._info(sm.ScrubState.CANCELED)
        with patch.object(sm, "get_pool_scrub_info", return_value=info):
            self.assertFalse(sm.pause_scrub("tank", repo=repo))
        repo.pause_scrub.assert_not_called()

    def test_pause_scrub_skips_when_unknown(self):
        repo = MagicMock()
        info = self._info(sm.ScrubState.UNKNOWN)
        with patch.object(sm, "get_pool_scrub_info", return_value=info):
            self.assertFalse(sm.pause_scrub("tank", repo=repo))
        repo.pause_scrub.assert_not_called()

    @patch.object(sm.time, "sleep")
    def test_pause_scrub_returns_false_on_repo_failure(self, _mock_sleep):
        """A failed command whose state never confirms paused is a failure."""
        repo = MagicMock()
        repo.pause_scrub.return_value = False
        with patch.object(
            sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.SCANNING)
        ):
            self.assertFalse(sm.pause_scrub("tank", repo=repo))

    @patch.object(sm.time, "sleep")
    def test_pause_scrub_returns_false_on_exception(self, _mock_sleep):
        """A command exception whose state never confirms paused is a failure."""
        repo = MagicMock()
        repo.pause_scrub.side_effect = OSError("no zpool")
        with patch.object(
            sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.SCANNING)
        ):
            self.assertFalse(sm.pause_scrub("tank", repo=repo))

    def test_pause_scrub_succeeds_when_command_times_out_but_state_confirms(self):
        """The pause ioctl can outlive its 30s client timeout (production
        2026-11-16: pause landed ~43s in). The pool state, not the command's
        return, judges the outcome."""
        repo = MagicMock()
        repo.pause_scrub.side_effect = subprocess.TimeoutExpired("zpool scrub -p", 30)
        with patch.object(
            sm,
            "get_pool_scrub_info",
            side_effect=[
                self._info(sm.ScrubState.SCANNING),
                self._info(sm.ScrubState.PAUSED),
            ],
        ):
            self.assertTrue(sm.pause_scrub("tank", repo=repo))
        repo.pause_scrub.assert_called_once_with("tank", timeout=sm.SCRUB_ACTION_COMMAND_TIMEOUT)

    def test_resume_scrub_succeeds_when_paused(self):
        repo = MagicMock()
        repo.resume_scrub.return_value = True
        with patch.object(
            sm,
            "get_pool_scrub_info",
            side_effect=[
                self._info(sm.ScrubState.PAUSED),
                self._info(sm.ScrubState.SCANNING),
            ],
        ):
            self.assertTrue(sm.resume_scrub("tank", repo=repo))
        repo.resume_scrub.assert_called_once_with("tank", timeout=30)

    def test_resume_scrub_skips_when_none(self):
        repo = MagicMock()
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.NONE)):
            self.assertFalse(sm.resume_scrub("tank", repo=repo))
        repo.resume_scrub.assert_not_called()

    def test_resume_scrub_skips_when_scanning(self):
        repo = MagicMock()
        with patch.object(
            sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.SCANNING)
        ):
            self.assertFalse(sm.resume_scrub("tank", repo=repo))
        repo.resume_scrub.assert_not_called()

    def test_resume_scrub_skips_when_finished(self):
        repo = MagicMock()
        info = self._info(sm.ScrubState.FINISHED)
        with patch.object(sm, "get_pool_scrub_info", return_value=info):
            self.assertFalse(sm.resume_scrub("tank", repo=repo))
        repo.resume_scrub.assert_not_called()

    @patch.object(sm.time, "sleep")
    def test_resume_scrub_returns_false_on_repo_failure(self, _mock_sleep):
        """A failed command whose state never confirms scanning is a failure."""
        repo = MagicMock()
        repo.resume_scrub.return_value = False
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.PAUSED)):
            self.assertFalse(sm.resume_scrub("tank", repo=repo))

    @patch.object(sm.time, "sleep")
    def test_resume_scrub_returns_false_on_exception(self, _mock_sleep):
        """A command exception whose state never confirms scanning is a failure."""
        repo = MagicMock()
        repo.resume_scrub.side_effect = OSError("no zpool")
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.PAUSED)):
            self.assertFalse(sm.resume_scrub("tank", repo=repo))

    def test_resume_scrub_succeeds_when_command_times_out_but_state_confirms(self):
        """A resume client killed at its timeout can still have resumed the
        scrub in-kernel; the state poll judges the outcome."""
        repo = MagicMock()
        repo.resume_scrub.side_effect = subprocess.TimeoutExpired("zpool scrub", 30)
        with patch.object(
            sm,
            "get_pool_scrub_info",
            side_effect=[
                self._info(sm.ScrubState.PAUSED),
                self._info(sm.ScrubState.SCANNING),
            ],
        ):
            self.assertTrue(sm.resume_scrub("tank", repo=repo))
        repo.resume_scrub.assert_called_once_with("tank", timeout=sm.SCRUB_ACTION_COMMAND_TIMEOUT)

    def test_stop_scrub_succeeds_when_scanning(self):
        repo = MagicMock()
        repo.stop_scrub.return_value = True
        with patch.object(
            sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.SCANNING)
        ):
            self.assertTrue(sm.stop_scrub("tank", repo=repo))
        repo.stop_scrub.assert_called_once_with("tank", timeout=30)

    def test_stop_scrub_succeeds_when_paused(self):
        repo = MagicMock()
        repo.stop_scrub.return_value = True
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.PAUSED)):
            self.assertTrue(sm.stop_scrub("tank", repo=repo))
        repo.stop_scrub.assert_called_once_with("tank", timeout=30)

    def test_stop_scrub_skips_when_none(self):
        repo = MagicMock()
        with patch.object(sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.NONE)):
            self.assertFalse(sm.stop_scrub("tank", repo=repo))
        repo.stop_scrub.assert_not_called()

    def test_stop_scrub_skips_when_finished(self):
        repo = MagicMock()
        info = self._info(sm.ScrubState.FINISHED)
        with patch.object(sm, "get_pool_scrub_info", return_value=info):
            self.assertFalse(sm.stop_scrub("tank", repo=repo))
        repo.stop_scrub.assert_not_called()

    def test_stop_scrub_returns_false_on_repo_failure(self):
        repo = MagicMock()
        repo.stop_scrub.return_value = False
        with patch.object(
            sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.SCANNING)
        ):
            self.assertFalse(sm.stop_scrub("tank", repo=repo))

    def test_stop_scrub_returns_false_on_exception(self):
        repo = MagicMock()
        repo.stop_scrub.side_effect = OSError("no zpool")
        with patch.object(
            sm, "get_pool_scrub_info", return_value=self._info(sm.ScrubState.SCANNING)
        ):
            self.assertFalse(sm.stop_scrub("tank", repo=repo))


class TestParseScrubStatus(unittest.TestCase):
    def test_none_requested(self):
        raw = "  scan: none requested\n"
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.state, sm.ScrubState.NONE)

    def test_in_progress(self):
        raw = (
            "  scan: scrub in progress since Sun May 10 00:24:03 2026\n"
            "    1.23T scanned at 123M/s, 456G issued at 45M/s\n"
            "    0B repaired, 12.34% done, 01:23:45 to go\n"
        )
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.state, sm.ScrubState.SCANNING)
        self.assertAlmostEqual(info.progress_percent, 12.34)
        self.assertEqual(info.as_of, "Sun May 10 00:24:03 2026")

    def test_paused(self):
        raw = (
            "  scan: scrub paused since Sun May 10 00:24:03 2026\n"
            "    1.23T scanned at 123M/s, 456G issued at 45M/s\n"
            "    0B repaired, 50.00% done\n"
        )
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.state, sm.ScrubState.PAUSED)
        self.assertAlmostEqual(info.progress_percent, 50.0)
        self.assertEqual(info.as_of, "Sun May 10 00:24:03 2026")

    def test_finished(self):
        raw = "  scan: scrub repaired 0B in 00:00:02 with 0 errors on Sun May 10 00:24:03 2026\n"
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.state, sm.ScrubState.FINISHED)
        self.assertEqual(info.errors, 0)
        self.assertEqual(info.as_of, "Sun May 10 00:24:03 2026")

    def test_canceled(self):
        raw = "  scan: scrub canceled on Sun May 10 00:24:03 2026\n"
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.state, sm.ScrubState.CANCELED)
        self.assertEqual(info.as_of, "Sun May 10 00:24:03 2026")

    def test_resilver_treated_as_finished(self):
        raw = "  scan: resilvered 10G in 01:23:45 with 0 errors on Mon Jan  1 12:00:00 2026\n"
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.state, sm.ScrubState.FINISHED)

    def test_empty_raw(self):
        info = sm.parse_scrub_status("")
        self.assertEqual(info.state, sm.ScrubState.UNKNOWN)

    def test_finished_with_days_duration(self):
        raw = (
            "  scan: scrub repaired 0B in 1 days 01:35:48 with 0 errors on "
            "Wed Jun  3 20:50:19 2026\n"
        )
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.state, sm.ScrubState.FINISHED)
        self.assertEqual(info.errors, 0)
        self.assertEqual(info.as_of, "Wed Jun  3 20:50:19 2026")

    def test_in_progress_remaining_seconds(self):
        raw = (
            "  scan: scrub in progress since Sun May 10 00:24:03 2026\n"
            "    1.23T scanned at 123M/s, 456G issued at 45M/s\n"
            "    0B repaired, 12.34% done, 01:23:45 to go\n"
        )
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.remaining_seconds, 5025)

    def test_in_progress_remaining_seconds_with_days(self):
        raw = (
            "  scan: scrub in progress since Sun May 10 00:24:03 2026\n"
            "    1.23T scanned at 123M/s, 456G issued at 45M/s\n"
            "    0B repaired, 12.34% done, 1 days 01:23:45 to go\n"
        )
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.remaining_seconds, 86400 + 5025)

    def test_in_progress_no_remaining(self):
        raw = (
            "  scan: scrub in progress since Sun May 10 00:24:03 2026\n"
            "    1.23T scanned at 123M/s, 456G issued at 45M/s\n"
            "    0B repaired, 12.34% done\n"
        )
        info = sm.parse_scrub_status(raw)
        self.assertIsNone(info.remaining_seconds)
        self.assertIsNone(info.eta)

    def test_in_progress_eta_computed(self):
        from datetime import datetime, timedelta

        raw = (
            "  scan: scrub in progress since Sun May 10 00:24:03 2026\n"
            "    1.23T scanned at 123M/s, 456G issued at 45M/s\n"
            "    0B repaired, 12.34% done, 01:23:45 to go\n"
        )
        fixed_now = datetime(2026, 6, 28, 10, 30, 0)
        with patch.object(sm, "datetime") as mock_datetime:
            mock_datetime.now.return_value = fixed_now
            mock_datetime.timedelta = timedelta
            info = sm.parse_scrub_status(raw)
        self.assertEqual(info.eta, fixed_now + timedelta(seconds=5025))


class TestParsePoolOperations(unittest.TestCase):
    """parse_pool_operations: resilver / RAIDZ expand / vdev removal detection."""

    def test_resilver_in_progress(self):
        raw = (
            "  scan: resilver in progress since Thu Sep 10 22:00:00 2026\n"
            "    45.20% done, 0 days 02:10:00 to go\n"
        )
        op = sm.parse_pool_operations("tank", raw)
        self.assertIsNotNone(op)
        self.assertEqual(op.pool, "tank")
        self.assertEqual(op.kind, "resilver")
        self.assertEqual(op.subject, "")
        self.assertAlmostEqual(op.progress_percent, 45.2)

    def test_expand_with_vdev_and_percent(self):
        raw = (
            "  expand: expansion of raidz1-0 in progress since Thu Sep 10 22:00:00 2026\n"
            "    12.30% done\n"
        )
        op = sm.parse_pool_operations("tank", raw)
        self.assertIsNotNone(op)
        self.assertEqual(op.kind, "expand")
        self.assertEqual(op.subject, "raidz1-0")
        self.assertAlmostEqual(op.progress_percent, 12.3)

    def test_remove_with_vdev_number(self):
        raw = "  remove: Removal of vdev 3 copied 12.5G in 0h5m, 42.50% done, 0B memory used\n"
        op = sm.parse_pool_operations("tank", raw)
        self.assertIsNotNone(op)
        self.assertEqual(op.kind, "remove")
        self.assertEqual(op.subject, "3")
        self.assertAlmostEqual(op.progress_percent, 42.5)

    def test_scrub_in_progress_returns_none(self):
        raw = (
            "  scan: scrub in progress since Sun May 10 00:24:03 2026\n"
            "    0B repaired, 12.34% done, 01:23:45 to go\n"
        )
        self.assertIsNone(sm.parse_pool_operations("tank", raw))

    def test_clean_pool_returns_none(self):
        raw = "  scan: scrub repaired 0B in 00:00:02 with 0 errors on Sun May 10 00:24:03 2026\n"
        self.assertIsNone(sm.parse_pool_operations("tank", raw))

    def test_empty_text_returns_none(self):
        self.assertIsNone(sm.parse_pool_operations("tank", ""))

    def test_missing_percent_yields_none_progress(self):
        raw = "  expand: expansion of raidz1-0 in progress since Thu Sep 10 22:00:00 2026\n"
        op = sm.parse_pool_operations("tank", raw)
        self.assertIsNotNone(op)
        self.assertEqual(op.kind, "expand")
        self.assertIsNone(op.progress_percent)

    def test_resilver_in_progress_still_unknown_to_scrub_parser(self):
        """Regression: ScrubQueue reconciliation must not mistake a resilver for a scrub."""
        raw = (
            "  scan: resilver in progress since Thu Sep 10 22:00:00 2026\n"
            "    45.20% done, 0 days 02:10:00 to go\n"
        )
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.state, sm.ScrubState.UNKNOWN)


class TestScrubQueue(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.state_path = os.path.join(self.tmpdir.name, "scrub_state.json")
        self._orig_path = feature_config.SCRUB_STATE_PATH
        self._orig_lock = file_locking.SCRUB_STATE_LOCK_PATH
        feature_config.SCRUB_STATE_PATH = self.state_path
        file_locking.SCRUB_STATE_LOCK_PATH = os.path.join(self.tmpdir.name, ".scrub_state.lock")

    def tearDown(self):
        feature_config.SCRUB_STATE_PATH = self._orig_path
        file_locking.SCRUB_STATE_LOCK_PATH = self._orig_lock
        self.tmpdir.cleanup()

    def test_add_pending_and_target(self):
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        self.assertIn("tank", q.pending)
        self.assertEqual(q.target, 1)

    def test_stale_instance_cannot_overwrite_concurrent_change(self):
        """Two queue instances mutating in sequence lose no entry.

        The pre-transaction bug: instance two saved its stale in-memory copy
        and clobbered instance one's entry. Mutators now reload inside the
        lock, so both writes survive.
        """
        q1 = sm.ScrubQueue(target=1)
        q2 = sm.ScrubQueue(target=1)  # Loaded before q1 mutates — stale copy.
        q1.add_pending(["tank"])
        q2.add_pending(["data"])
        fresh = sm.ScrubQueue(target=1)
        self.assertIn("tank", fresh.pending)
        self.assertIn("data", fresh.pending)

    def test_tick_locked_skips_cycle_under_foreign_lock(self):
        """tick_locked returns (does not raise) when the lock is held."""
        import fcntl

        # Arrange before taking the lock: the constructor's own locked load
        # would otherwise wait on the foreign holder too.
        q = sm.ScrubQueue(target=1)
        q.pending.add("tank")
        q._save()
        lock_fd = os.open(file_locking.SCRUB_STATE_LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            # Contended: skips the cycle, gathers nothing, returns None.
            gathered = {"n": 0}

            def factory():
                gathered["n"] += 1
                return {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}

            result = q.tick_locked(factory, timeout_s=0.2)
            self.assertIsNone(result)
            self.assertEqual(gathered["n"], 0)
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            # Uncontended now: the same call reconciles and returns the
            # states it ticked with.
            states = {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}
            result = q.tick_locked(lambda: states)
            self.assertIs(result, states)
            self.assertIn("tank", q.active)
        finally:
            os.close(lock_fd)

    def test_tick_locked_gathers_states_under_the_lock(self):
        """The states factory runs only after the transaction lock is granted.

        A contending ticker can hold the scrub-state lock for minutes
        (verified scrub transitions run inside it). A tick that gathered
        pool states before waiting on the lock reconciled against a
        pre-lock snapshot and could record transitions the queue had
        already superseded (production 2026-12-13: a pool the queue had
        just resumed showed as paused). The factory form makes the gather
        part of the transaction.
        """
        import fcntl
        import threading

        q = sm.ScrubQueue(target=1)
        q.pending.add("tank")
        q._save()

        lock_fd = os.open(file_locking.SCRUB_STATE_LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)

            factory_called = threading.Event()
            tick_done = threading.Event()
            result_box = {}

            def factory():
                factory_called.set()
                return {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}

            def run_tick():
                result_box["result"] = q.tick_locked(factory, timeout_s=10.0)
                tick_done.set()

            thread = threading.Thread(target=run_tick, daemon=True)
            thread.start()
            # While the lock is held the tick must block without gathering.
            # Bounded so the test fails rather than hangs on a regression.
            self.assertFalse(factory_called.wait(0.5))
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            # Once the lock is granted the gather runs, the tick reconciles,
            # and the states it used come back to the caller.
            self.assertTrue(factory_called.wait(5.0))
            self.assertTrue(tick_done.wait(5.0))
            thread.join(5.0)
            self.assertIn("tank", result_box["result"])
            self.assertIn("tank", q.active)
        finally:
            os.close(lock_fd)

    def test_add_pending_moves_paused_to_pending(self):
        q = sm.ScrubQueue(target=1)
        q.paused.add("tank")
        q.paused_by_user.add("tank")
        q.add_pending(["tank"])
        self.assertIn("tank", q.pending)
        self.assertNotIn("tank", q.paused)
        self.assertNotIn("tank", q.paused_by_user)

    def test_add_pending_removes_finished(self):
        """Re-queued pools must leave the finished bucket so buckets stay disjoint."""
        q = sm.ScrubQueue(target=1)
        q.finished.add("tank")
        q.add_pending(["tank"])
        self.assertIn("tank", q.pending)
        self.assertNotIn("tank", q.finished)
        summary = q.summary()
        self.assertEqual(summary["pending"], 1)
        self.assertEqual(summary["finished"], 0)

    def test_tick_prunes_finished_for_missing_pool(self):
        """Finished entries for pools that no longer exist must not inflate counts."""
        q = sm.ScrubQueue(target=1)
        q.finished.add("ghost")
        for _ in range(sm.MAX_POOL_MISSING_TICKS):
            q.tick({})
        self.assertNotIn("ghost", q.finished)
        self.assertEqual(q.summary()["finished"], 0)

    def test_tick_keeps_active_pool_through_transient_listing_gap(self):
        """A single missed pool observation must not evict an active pool."""
        q = sm.ScrubQueue(target=1)
        scanning = {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}
        q.tick(scanning)
        self.assertIn("tank", q.active)
        q.tick({})  # transient zpool-list failure in this tick
        self.assertIn("tank", q.active)
        q.tick(scanning)  # pool reappears; miss counter resets
        self.assertIn("tank", q.active)
        q.tick({})
        q.tick({})
        self.assertIn("tank", q.active)

    def test_tick_drops_active_pool_after_consecutive_misses(self):
        """A pool missing for enough consecutive ticks is dropped from active."""
        q = sm.ScrubQueue(target=1)
        scanning = {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}
        q.tick(scanning)
        self.assertIn("tank", q.active)
        for _ in range(sm.MAX_POOL_MISSING_TICKS):
            q.tick({})
        self.assertNotIn("tank", q.active)

    def test_tick_keeps_paused_pool_through_transient_listing_gap(self):
        """A single missed pool observation must not evict a paused pool."""
        q = sm.ScrubQueue(target=1)
        q.paused.add("tank")
        q.paused_by_user.add("tank")
        q.tick({})
        self.assertIn("tank", q.paused)
        self.assertIn("tank", q.paused_by_user)

    def test_reload_picks_up_external_changes(self):
        """A long-lived instance must see state saved by another instance."""
        q1 = sm.ScrubQueue(target=1)
        q1.add_pending(["tank"])
        q2 = sm.ScrubQueue(target=1)
        q2.add_pending(["data"])
        self.assertNotIn("data", q1.pending)
        q1.reload()
        self.assertIn("data", q1.pending)
        self.assertIn("tank", q1.pending)

    def test_tick_prunes_stale_paused_by_user(self):
        """paused_by_user entries for pools not in paused are healed."""
        q = sm.ScrubQueue(target=1)
        q.paused_by_user.add("tank")
        q.tick({})
        self.assertNotIn("tank", q.paused_by_user)

    def test_tick_gives_up_after_repeated_start_failures(self):
        """A pending pool whose scrub never starts is dropped after N attempts."""
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.NONE)}
        with patch.object(sm, "start_scrub", return_value=False) as mock_start:
            for _ in range(sm.MAX_SCRUB_START_FAILURES):
                q.tick(states)
        self.assertEqual(mock_start.call_count, sm.MAX_SCRUB_START_FAILURES)
        self.assertNotIn("tank", q.pending)
        self.assertIn("tank", q.given_up)

    def test_start_failure_counter_resets_on_success(self):
        """A successful start clears the failure counter for the pool."""
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.NONE)}
        with patch.object(sm, "start_scrub", side_effect=[False, True]):
            q.tick(states)
            self.assertIn("tank", q.pending)
            self.assertNotIn("tank", q.given_up)
            q.tick(states)
        self.assertIn("tank", q.active)
        self.assertEqual(q._start_failures, {})

    def test_set_target(self):
        q = sm.ScrubQueue(target=1)
        q.set_target(3)
        self.assertEqual(q.target, 3)

    def test_ordered_names_sorts_by_persisted_order(self):
        q = sm.ScrubQueue(target=1)
        q.set_order(["gamma", "alpha", "beta"])
        ordered = q.ordered_names({"beta", "alpha", "gamma", "delta"})
        self.assertEqual(ordered, ["gamma", "alpha", "beta", "delta"])

    def test_ordered_names_appends_unknown_alphabetically(self):
        q = sm.ScrubQueue(target=1)
        q.set_order(["zulu"])
        ordered = q.ordered_names({"alpha", "zulu", "mike"})
        self.assertEqual(ordered, ["zulu", "alpha", "mike"])

    def test_set_order_removes_duplicates(self):
        q = sm.ScrubQueue(target=1)
        q.set_order(["a", "b", "a", "c", ""])
        self.assertEqual(q.order, ["a", "b", "c"])

    def test_order_persists(self):
        q = sm.ScrubQueue(target=1)
        q.set_order(["beta", "alpha"])

        q2 = sm.ScrubQueue(target=1)
        self.assertEqual(q2.order, ["beta", "alpha"])

    def test_tick_starts_pending_in_configured_order(self):
        q = sm.ScrubQueue(target=1)
        q.set_order(["second", "first"])
        q.add_pending(["first", "second"])
        states = {
            "first": sm.ScrubInfo(state=sm.ScrubState.NONE),
            "second": sm.ScrubInfo(state=sm.ScrubState.NONE),
        }
        started = []

        def fake_start(name):
            started.append(name)
            return True

        with patch.object(sm, "start_scrub", side_effect=fake_start):
            q.tick(states)

        self.assertEqual(started, ["second"])
        self.assertIn("second", q.active)
        self.assertIn("first", q.pending)

    def test_tick_moves_pending_to_active(self):
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.NONE)}
        with patch.object(sm, "start_scrub", return_value=True):
            q.tick(states)
        self.assertIn("tank", q.active)
        self.assertNotIn("tank", q.pending)

    def test_tick_starts_scrub_when_pending_state_is_finished(self):
        """A queued scrub must start even if zpool status shows a prior finished scrub."""
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.FINISHED)}
        with patch.object(sm, "start_scrub", return_value=True) as mock_start:
            q.tick(states)
        mock_start.assert_called_once_with("tank")
        self.assertIn("tank", q.active)
        self.assertNotIn("tank", q.pending)
        self.assertNotIn("tank", q.finished)

    def test_tick_detects_finished(self):
        q = sm.ScrubQueue(target=1)
        q.active.add("tank")
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.FINISHED)}
        q.tick(states)
        self.assertIn("tank", q.finished)
        self.assertNotIn("tank", q.active)

    def test_tick_detects_external_pause(self):
        q = sm.ScrubQueue(target=1)
        q.active.add("tank")
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.PAUSED)}
        q.tick(states)
        self.assertIn("tank", q.paused)
        self.assertIn("tank", q.paused_by_user)
        self.assertNotIn("tank", q.active)

    def test_tick_external_pause_not_auto_resumed(self):
        """An externally paused active scrub stays paused when a slot is free."""
        q = sm.ScrubQueue(target=1)
        q.active.add("tank")
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.PAUSED)}
        with patch.object(sm, "resume_scrub") as mock_resume:
            q.tick(states)
        self.assertIn("tank", q.paused)
        self.assertIn("tank", q.paused_by_user)
        mock_resume.assert_not_called()

    def _clobber_persisted_state(self):
        """Simulate another process saving queue state that lost all buckets."""
        feature_config.save_scrub_state(
            {"pending": [], "active": [], "paused": [], "finished": [], "target": 1}
        )

    @staticmethod
    def _external_scrub_reports(mock_log):
        return [
            call
            for call in mock_log.call_args_list
            if call.args and str(call.args[0]).find("Scrub started on 'tank' (external)") != -1
        ]

    def test_tick_external_scrub_logged_once(self):
        """An external scrub is reported once at INFO, even if persisted state is lost."""
        q = sm.ScrubQueue(target=1)
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}
        with patch.object(sm, "log_msg") as mock_log:
            q.tick(states)
            self._clobber_persisted_state()
            q.reload()
            q.tick(states)
        reports = self._external_scrub_reports(mock_log)
        self.assertEqual(len(reports), 1)
        self.assertTrue(str(reports[0].args[0]).startswith("INFO:"))
        self.assertIn("tank", q.active)

    def test_tick_external_scrub_on_unregistered_pool_not_adopted(self):
        """Managed-pool scope: with a registry callable, an external scrub on
        an unregistered pool is never adopted into the queue."""
        q = sm.ScrubQueue(target=1, registered_names=lambda: ["tank"])
        states = {
            "tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING),
            "bootpool": sm.ScrubInfo(state=sm.ScrubState.SCANNING),
        }
        with patch.object(sm, "log_msg"):
            q.tick(states)
        self.assertIn("tank", q.active)
        self.assertNotIn("bootpool", q.active | q.pending | q.paused | q.finished)

    def test_tick_external_scrub_reported_again_after_new_episode(self):
        """Once the external scrub ends, a new external scrub is reported again."""
        q = sm.ScrubQueue(target=1)
        scanning = {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}
        finished = {"tank": sm.ScrubInfo(state=sm.ScrubState.FINISHED)}
        with patch.object(sm, "log_msg") as mock_log:
            q.tick(scanning)
            self._clobber_persisted_state()
            q.reload()
            q.tick(finished)
            self._clobber_persisted_state()
            q.reload()
            q.tick(scanning)
        self.assertEqual(len(self._external_scrub_reports(mock_log)), 2)

    def test_tick_pending_pool_external_start_logged_once(self):
        """A pending pool externally started is reported once at VERB."""
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}
        with patch.object(sm, "log_msg") as mock_log:
            q.tick(states)
            q.pending.add("tank")
            q.tick(states)
        reports = self._external_scrub_reports(mock_log)
        self.assertEqual(len(reports), 1)
        self.assertTrue(str(reports[0].args[0]).startswith("INFO:"))
        self.assertIn("tank", q.active)

    def test_remove_pools(self):
        q = sm.ScrubQueue(target=1)
        q.pending.add("tank")
        q.active.add("data")
        q.remove_pools(["tank", "data"])
        self.assertNotIn("tank", q.pending)
        self.assertNotIn("data", q.active)

    def test_persistence(self):
        q = sm.ScrubQueue(target=2)
        q.add_pending(["tank", "data"])
        q._save()

        q2 = sm.ScrubQueue()
        self.assertEqual(q2.target, 2)
        self.assertIn("tank", q2.pending)
        self.assertIn("data", q2.pending)

    def test_explicit_target_overrides_persisted(self):
        """A caller-supplied target must win over the persisted value."""
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        q._save()

        q2 = sm.ScrubQueue(target=3)
        self.assertEqual(q2.target, 3)
        # The override is persisted so other instances agree on the limit.
        self.assertEqual(sm.ScrubQueue().target, 3)

    def test_save_creates_lock_file(self):
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        self.assertTrue(os.path.exists(file_locking.SCRUB_STATE_LOCK_PATH))

    def test_resume_pools(self):
        q = sm.ScrubQueue(target=1)
        q.paused.add("tank")
        q.paused_by_user.add("tank")
        # Mutators are transactional: they reload persisted state under the
        # lock, so the arrangement must be saved before the call.
        q._save()
        q.resume_pools(["tank"])
        self.assertIn("tank", q.pending)
        self.assertNotIn("tank", q.paused)
        self.assertNotIn("tank", q.paused_by_user)

    def test_pause_pools_marks_user_paused(self):
        q = sm.ScrubQueue(target=1)
        q.active.add("tank")
        q._save()
        q.pause_pools(["tank"])
        self.assertIn("tank", q.paused)
        self.assertIn("tank", q.paused_by_user)

    def test_user_paused_pool_not_auto_resumed(self):
        """A pool paused by the user must stay paused when below target."""
        q = sm.ScrubQueue(target=1)
        q.active.add("tank")
        q._save()
        q.pause_pools(["tank"])
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.PAUSED)}
        with patch.object(sm, "resume_scrub") as mock_resume:
            q.tick(states)
        self.assertIn("tank", q.paused)
        self.assertIn("tank", q.paused_by_user)
        mock_resume.assert_not_called()

    def test_target_displaced_pool_requeued_as_pending(self):
        """Exceeding the target pauses the live scrub and requeues as pending.

        A displaced scrub is waiting for a slot, not user-paused: it must land
        in the pending bucket (displayed as pending) and later be resumed from
        its existing progress, never restarted.
        """
        q = sm.ScrubQueue(target=2)
        q.active.add("tank")
        q.active.add("data")
        q._save()
        states = {
            "tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING),
            "data": sm.ScrubInfo(state=sm.ScrubState.SCANNING),
        }
        q.set_target(1)
        with patch.object(sm, "pause_scrub", return_value=True) as mock_pause:
            q.tick(states)
        self.assertEqual(mock_pause.call_count, 1)
        displaced = next(iter(q.pending))
        self.assertNotIn(displaced, q.paused)
        self.assertNotIn(displaced, q.paused_by_user)
        self.assertNotIn(displaced, q.active)

        q.set_target(2)
        states[displaced] = sm.ScrubInfo(state=sm.ScrubState.PAUSED)
        with patch.object(sm, "resume_scrub", return_value=True) as mock_resume:
            with patch.object(sm, "start_scrub") as mock_start:
                q.tick(states)
        self.assertIn(displaced, q.active)
        mock_resume.assert_called_once_with(displaced)
        mock_start.assert_not_called()

    def test_tick_migrates_non_user_paused_to_pending(self):
        """Legacy non-user paused entries are requeued as pending and resumed."""
        q = sm.ScrubQueue(target=1)
        q.paused.add("tank")  # queue-parked by an older release; no user flag
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.PAUSED)}
        with patch.object(sm, "resume_scrub", return_value=True) as mock_resume:
            q.tick(states)
        self.assertNotIn("tank", q.paused)
        self.assertNotIn("tank", q.paused_by_user)
        self.assertIn("tank", q.active)
        mock_resume.assert_called_once_with("tank")

    def test_tick_detects_external_scrub(self):
        q = sm.ScrubQueue(target=1)
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}
        q.tick(states)
        self.assertIn("tank", q.active)

    def test_tick_untracked_external_pause_not_auto_resumed(self):
        """An externally paused pool not tracked by the queue stays paused."""
        q = sm.ScrubQueue(target=1)
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.PAUSED)}
        with patch.object(sm, "resume_scrub") as mock_resume:
            q.tick(states)
        self.assertIn("tank", q.paused)
        self.assertIn("tank", q.paused_by_user)
        mock_resume.assert_not_called()

    def test_tick_grace_period_for_none(self):
        q = sm.ScrubQueue(target=1)
        q.active.add("tank")
        q._start_times["tank"] = sm.time.time()
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.NONE)}
        q.tick(states)
        self.assertIn("tank", q.active)
        # After grace period expires
        q._start_times["tank"] = sm.time.time() - 60
        q.tick(states)
        self.assertIn("tank", q.finished)
        self.assertNotIn("tank", q.active)

    def test_tick_pending_paused_resumes_when_room(self):
        """A pending pool that is still live-PAUSED is resumed when a slot is free."""
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.PAUSED)}
        with patch.object(sm, "resume_scrub", return_value=True) as mock_resume:
            q.tick(states)
        mock_resume.assert_called_once_with("tank")
        self.assertIn("tank", q.active)
        self.assertNotIn("tank", q.pending)

    def test_tick_pending_paused_stays_pending_when_target_full(self):
        """A pending live-PAUSED pool must not preempt an active scrub."""
        q = sm.ScrubQueue(target=1)
        q.active.add("other")
        q.add_pending(["tank"])
        states = {
            "other": sm.ScrubInfo(state=sm.ScrubState.SCANNING),
            "tank": sm.ScrubInfo(state=sm.ScrubState.PAUSED),
        }
        with patch.object(sm, "resume_scrub") as mock_resume:
            q.tick(states)
        mock_resume.assert_not_called()
        self.assertIn("tank", q.pending)
        self.assertNotIn("tank", q.active)


class TestScrubEventLog(unittest.TestCase):
    """Scrub Manager messages persist to the scrub-manager event log file."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.log_dir = os.path.join(self.tmpdir.name, "logs")
        os.makedirs(self.log_dir)
        self._orig_env = os.environ.get("ZFSUTILITIES_LOG_DIR")
        os.environ["ZFSUTILITIES_LOG_DIR"] = self.log_dir
        self._orig_path = feature_config.SCRUB_STATE_PATH
        self._orig_lock = file_locking.SCRUB_STATE_LOCK_PATH
        feature_config.SCRUB_STATE_PATH = os.path.join(self.tmpdir.name, "scrub_state.json")
        file_locking.SCRUB_STATE_LOCK_PATH = os.path.join(self.tmpdir.name, ".scrub_state.lock")
        import config_core

        self._orig_config_path = config_core.CONFIG_PATH
        config_core.CONFIG_PATH = os.path.join(self.tmpdir.name, "config.json")
        self._orig_event_path = sm._event_log_path
        sm._event_log_path = None
        sm._scrub_event_log_warned = False

    def tearDown(self):
        if self._orig_env is None:
            del os.environ["ZFSUTILITIES_LOG_DIR"]
        else:
            os.environ["ZFSUTILITIES_LOG_DIR"] = self._orig_env
        feature_config.SCRUB_STATE_PATH = self._orig_path
        file_locking.SCRUB_STATE_LOCK_PATH = self._orig_lock
        import config_core

        config_core.CONFIG_PATH = self._orig_config_path
        sm._event_log_path = self._orig_event_path
        self.tmpdir.cleanup()

    def _log_text(self):
        with open(sm._get_event_log_path()) as fh:
            return fh.read()

    def test_control_wrapper_line_persists(self):
        repo = MagicMock()
        repo.start_scrub.return_value = True
        info = sm.ScrubInfo(state=sm.ScrubState.NONE)
        with patch.object(sm, "get_pool_scrub_info", return_value=info):
            self.assertTrue(sm.start_scrub("tank", repo=repo))
        text = self._log_text()
        self.assertIn("INFO: Starting scrub on 'tank'", text)
        self.assertIn("INFO: Scrub started on 'tank'", text)

    def test_queue_mutator_lines_persist(self):
        q = sm.ScrubQueue(target=1)
        q.add_pending(["tank"])
        q.pause_pools(["tank"])
        q.resume_pools(["tank"])
        text = self._log_text()
        self.assertIn("INFO: Pools added to scrub queue: tank", text)
        self.assertIn("INFO: Scrubs paused: tank", text)
        self.assertIn("INFO: Scrubs resumed: tank", text)

    def test_tick_transition_lines_persist(self):
        q = sm.ScrubQueue(target=1)
        q.active.add("tank")
        q.tick({"tank": sm.ScrubInfo(state=sm.ScrubState.FINISHED)})
        self.assertIn("INFO: Scrub finished on 'tank'", self._log_text())

    def test_debug_and_verb_lines_stay_out(self):
        """Only INFO and above reach the event log, through both writers.

        Regression: every backup step's DEBUG "not pausing" lines landed in
        the event log and re-dated it, so the Logs page showed a scrub log
        stamped today whose entries the default viewer level never shows.
        """
        sm.log_msg("DEBUG: Scrub on 'tank' is finished; not pausing")
        sm.log_msg("VERB: Paused pools: tank")
        sm.log_msg("INFO: Scrubs resumed: tank")
        sm._emit(sm._base_log_msg, "DEBUG: Emitted debug line")
        sm._emit(sm._base_log_msg, "WARN: Emitted warning line")
        text = self._log_text()
        self.assertNotIn("DEBUG:", text)
        self.assertNotIn("VERB:", text)
        self.assertIn("INFO: Scrubs resumed: tank", text)
        self.assertIn("WARN: Emitted warning line", text)

    def test_tick_active_none_logs_finished(self):
        """Active pool whose scrub vanished without a record logs 'finished'."""
        q = sm.ScrubQueue(target=1)
        q.active.add("tank")
        q.tick({"tank": sm.ScrubInfo(state=sm.ScrubState.NONE)})
        text = self._log_text()
        self.assertIn("INFO: Scrub finished on 'tank'", text)
        self.assertNotIn("Scrub completed on", text)

    def test_tick_paused_finished_logs_was_paused(self):
        """A paused pool completing logs the finished verb with the qualifier."""
        q = sm.ScrubQueue(target=1)
        q.paused.add("tank")
        q.paused_by_user.add("tank")
        q.tick({"tank": sm.ScrubInfo(state=sm.ScrubState.FINISHED)})
        self.assertIn("INFO: Scrub finished on 'tank' (was paused)", self._log_text())

    def test_tick_paused_none_logs_ended(self):
        """A paused pool whose scrub vanished without a record still logs a line."""
        q = sm.ScrubQueue(target=1)
        q.paused.add("tank")
        q.paused_by_user.add("tank")
        q.tick({"tank": sm.ScrubInfo(state=sm.ScrubState.NONE)})
        self.assertIn("INFO: Scrub ended on 'tank' (was paused)", self._log_text())

    def test_tick_finished_rescan_logs_external_start(self):
        """A finished-bucket pool scanning again logs the external start."""
        q = sm.ScrubQueue(target=1)
        q.finished.add("tank")
        q.tick({"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)})
        self.assertIn("INFO: Scrub started on 'tank' (external)", self._log_text())

    def test_displacement_line_persists(self):
        q = sm.ScrubQueue(target=2)
        q.active.add("tank")
        q.active.add("data")
        states = {
            "tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING),
            "data": sm.ScrubInfo(state=sm.ScrubState.SCANNING),
        }
        q.set_target(1)
        with patch.object(sm, "pause_scrub", return_value=True):
            q.tick(states)
        self.assertIn("paused and requeued as pending", self._log_text())

    def test_external_pause_adoption_line_persists(self):
        q = sm.ScrubQueue(target=1)
        q.active.add("tank")
        q.tick({"tank": sm.ScrubInfo(state=sm.ScrubState.PAUSED)})
        self.assertIn("INFO: Scrub paused on 'tank' (external)", self._log_text())

    def test_external_resume_line_persists(self):
        q = sm.ScrubQueue(target=1)
        q.paused.add("tank")
        q.paused_by_user.add("tank")
        q.tick({"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)})
        self.assertIn("INFO: Scrub resumed on 'tank' (external)", self._log_text())

    def test_backup_coordinated_lines_persist(self):
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        states = {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}
        sink = []
        with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
            with patch.object(sm, "get_default_repository", return_value=repo):
                with patch.object(
                    sm,
                    "_wait_for_scrub_state",
                    return_value=sm.ScrubInfo(state=sm.ScrubState.PAUSED),
                ):
                    paused = sm.pause_scrubs_for_pools(
                        ["tank"], log_func=lambda m, **k: sink.append(m)
                    )
        self.assertEqual(paused, ["tank"])
        text = self._log_text()
        self.assertIn("INFO: Pausing scrub on 'tank'", text)
        self.assertIn("INFO: Scrub paused on 'tank'", text)
        self.assertIn("INFO: Scrubs paused: tank", text)

    def test_unwritable_log_dir_warns_once_and_does_not_raise(self):
        # A file where the log directory should be: directory creation fails.
        blocker = os.path.join(self.tmpdir.name, "blocker")
        open(blocker, "w").close()
        with patch.dict(os.environ, {"ZFSUTILITIES_LOG_DIR": blocker}):
            sm._event_log_path = None  # re-resolve against the blocking env
            with capture_logs() as logs:
                sm.log_msg("INFO: still emits")
                sm.log_msg("INFO: second line")
            sm._event_log_path = None
        warns = [m for m in logs if "WARN: Could not create scrub manager log" in m]
        self.assertEqual(len(warns), 1)
        self.assertTrue(any("INFO: still emits" in m for m in logs))
        self.assertTrue(any("INFO: second line" in m for m in logs))


class TestParseScrubStatusMixed(unittest.TestCase):
    def test_scan_line_drops_stale_paused_when_scanning(self):
        """A resumed scrub can briefly emit both 'in progress' and 'paused' lines."""
        raw = (
            "  scan: scrub in progress since Sun May 10 00:24:03 2026\n"
            "    scrub paused since Sun May 10 00:24:03 2026\n"
            "    scrub started on Sun May 10 00:00:00 2026\n"
            "    1.23T scanned at 123M/s, 456G issued at 45M/s\n"
            "    0B repaired, 12.34% done, 01:23:45 to go\n"
        )
        info = sm.parse_scrub_status(raw)
        self.assertEqual(info.state, sm.ScrubState.SCANNING)
        self.assertAlmostEqual(info.progress_percent, 12.34)
        self.assertNotIn("scrub paused", info.scan_line)
        self.assertIn("scrub in progress", info.scan_line)
        self.assertIn("12.34% done", info.scan_line)


class TestPoolActionsScrub(unittest.TestCase):
    def test_on_scrub_resume_queues_paused_pools_without_direct_resume(self):
        """on_scrub_resume moves paused pools to pending without issuing zpool scrub."""
        from test_support import mock_gtk

        with mock_gtk():
            pool_actions = import_gui_fresh("pool_actions")
            pools_page = import_gui_fresh("pools_page")

        app = MagicMock()
        app.config = {"pools": [{"name": "tank", "offsite_candidate": False}]}
        app.scrub_queue.paused = {"tank"}

        with (
            patch.object(pool_actions, "get_selected_pool_names", return_value=["tank", "data"]),
            patch.object(pools_page, "refresh_scrub_table") as mock_refresh,
        ):
            with patch.object(pools_page, "schedule_scrub_refresh_burst") as mock_burst:
                pool_actions.on_scrub_resume(app)

        app.scrub_queue.resume_pools.assert_called_once_with(["tank"])
        mock_refresh.assert_called_once_with(app)
        mock_burst.assert_called_once_with(app)

    def test_on_scrub_start_schedules_refresh_burst(self):
        """Start handler adds pools to queue and schedules a refresh burst."""
        from test_support import mock_gtk

        with mock_gtk():
            pool_actions = import_gui_fresh("pool_actions")
            pools_page = import_gui_fresh("pools_page")

        app = MagicMock()
        app.config = {"pools": [{"name": "tank", "offsite_candidate": False}]}
        with (
            patch.object(pool_actions, "get_selected_pool_names", return_value=["tank"]),
            patch.object(pools_page, "refresh_scrub_table") as mock_refresh,
        ):
            with patch.object(pools_page, "schedule_scrub_refresh_burst") as mock_burst:
                pool_actions.on_scrub_start(app)

        app.scrub_queue.add_pending.assert_called_once_with(["tank"])
        mock_refresh.assert_called_once_with(app)
        mock_burst.assert_called_once_with(app)

    def test_on_scrub_start_requeues_paused_pool(self):
        """Start Scrub on a paused pool moves it back to pending."""
        from test_support import mock_gtk

        with mock_gtk():
            pool_actions = import_gui_fresh("pool_actions")
            pools_page = import_gui_fresh("pools_page")

        app = MagicMock()
        app.config = {"pools": [{"name": "tank", "offsite_candidate": False}]}
        app.scrub_queue.paused = {"tank"}
        with (
            patch.object(pool_actions, "get_selected_pool_names", return_value=["tank"]),
            patch.object(pools_page, "refresh_scrub_table"),
        ):
            with patch.object(pools_page, "schedule_scrub_refresh_burst"):
                pool_actions.on_scrub_start(app)

        app.scrub_queue.add_pending.assert_called_once_with(["tank"])

    def test_on_scrub_pause_schedules_refresh_burst(self):
        """Pause handler pauses pools and schedules a refresh burst."""
        from test_support import mock_gtk

        with mock_gtk():
            pool_actions = import_gui_fresh("pool_actions")
            pools_page = import_gui_fresh("pools_page")

        app = MagicMock()
        app.config = {"pools": [{"name": "tank", "offsite_candidate": False}]}
        with (
            patch.object(pool_actions, "get_selected_pool_names", return_value=["tank"]),
            patch.object(pool_actions, "pause_scrub"),
        ):
            with patch.object(pools_page, "refresh_scrub_table") as mock_refresh:
                with patch.object(pools_page, "schedule_scrub_refresh_burst") as mock_burst:
                    pool_actions.on_scrub_pause(app)

        app.scrub_queue.pause_pools.assert_called_once_with(["tank"])
        mock_refresh.assert_called_once_with(app)
        mock_burst.assert_called_once_with(app)

    def test_on_scrub_pause_does_not_log_success_for_finished_pool(self):
        """Pause handler must not claim a finished scrub was paused."""
        from test_support import mock_gtk

        with mock_gtk():
            pool_actions = import_gui_fresh("pool_actions")
            pools_page = import_gui_fresh("pools_page")

        app = MagicMock()
        app.config = {"pools": [{"name": "tank", "offsite_candidate": False}]}
        app.scrub_queue.paused = set()
        with (
            patch.object(pool_actions, "get_selected_pool_names", return_value=["tank"]),
            patch.object(pools_page, "refresh_scrub_table"),
        ):
            with patch.object(pools_page, "schedule_scrub_refresh_burst"):
                with patch.object(
                    sm,
                    "get_pool_scrub_info",
                    return_value=sm.ScrubInfo(state=sm.ScrubState.FINISHED),
                ):
                    with capture_logs() as logs:
                        pool_actions.on_scrub_pause(app)

        log_text = "\n".join(logs)
        self.assertNotIn("Scrub paused", log_text)
        self.assertIn("Skipping scrub action", log_text)

    def test_on_scrub_stop_schedules_refresh_burst(self):
        """Stop handler stops scrubs and schedules a refresh burst."""
        from test_support import mock_gtk

        with mock_gtk():
            pool_actions = import_gui_fresh("pool_actions")
            pools_page = import_gui_fresh("pools_page")

        app = MagicMock()
        app.config = {"pools": [{"name": "tank", "offsite_candidate": False}]}
        with (
            patch.object(pool_actions, "get_selected_pool_names", return_value=["tank"]),
            patch.object(pool_actions, "stop_scrub"),
        ):
            with patch.object(pools_page, "refresh_scrub_table") as mock_refresh:
                with patch.object(pools_page, "schedule_scrub_refresh_burst") as mock_burst:
                    pool_actions.on_scrub_stop(app)

        app.scrub_queue.remove_pools.assert_called_once_with(["tank"])
        mock_refresh.assert_called_once_with(app)
        mock_burst.assert_called_once_with(app)

    def test_on_scrub_start_refuses_unregistered_pool(self):
        """Managed-pool scope: an unregistered selection is refused by name."""
        from test_support import mock_gtk

        with mock_gtk():
            pool_actions = import_gui_fresh("pool_actions")

        app = MagicMock()
        app.config = {"pools": [{"name": "tank", "offsite_candidate": False}]}

        with (
            patch.object(pool_actions, "get_selected_pool_names", return_value=["bootpool"]),
            patch.object(pool_actions, "log_msg") as mock_log,
        ):
            pool_actions.on_scrub_start(app)

        app.scrub_queue.add_pending.assert_not_called()
        warning = " ".join(c[0][0] for c in mock_log.call_args_list)
        self.assertIn("bootpool", warning)
        self.assertIn("not registered", warning)


class TestPoolsWatchImportableSkip(unittest.TestCase):
    """Watch windows need a managed (imported) registry row."""

    def test_importable_and_offline_rows_skipped(self):
        from test_support import mock_gtk

        with mock_gtk():
            pool_actions = import_gui_fresh("pool_actions")

        app = MagicMock()
        app.known_pools = [
            {"name": "tank"},
            {"name": "ghost"},
            {"name": "zeta"},
        ]
        app._watch_windows = {}
        rows = [("tank", "ONLINE"), ("ghost", "IMPORTABLE"), ("zeta", "OFFLINE")]
        with (
            patch.object(pool_actions, "_get_selected_rows", return_value=rows),
            patch.object(pool_actions, "PoolWatchWindow") as win_cls,
            patch.object(pool_actions, "log_msg") as mock_log,
        ):
            pool_actions.on_pools_watch(app)

        # Only the imported pool opens a window; the not-imported rows are
        # refused by name and never touch the window machinery.
        win_cls.assert_called_once()
        self.assertEqual(win_cls.call_args[0][0], "tank")
        warnings = [c[0][0] for c in mock_log.call_args_list if "cannot watch" in c[0][0]]
        self.assertEqual(len(warnings), 2)
        self.assertTrue(all("not imported" in w for w in warnings))
        self.assertTrue(
            any("Opened watch window(s) for 1 pool(s)" in c[0][0] for c in mock_log.call_args_list)
        )


class TestScheduleScrubRefreshBurst(unittest.TestCase):
    def test_schedules_initial_timeout(self):
        """schedule_scrub_refresh_burst schedules the first timeout."""
        from test_support import mock_gtk

        with mock_gtk():
            pools_page = import_gui_fresh("pools_page")

        app = MagicMock()
        with patch.object(pools_page.GLib, "timeout_add_seconds") as mock_timeout:
            pools_page.schedule_scrub_refresh_burst(app, count=3, interval=2)

        self.assertEqual(mock_timeout.call_count, 1)
        args, _kwargs = mock_timeout.call_args
        self.assertEqual(args[0], 2)
        self.assertTrue(callable(args[1]))
        self.assertEqual(args[2], 3)


class TestBackupRestoreScrubCoordination(unittest.TestCase):
    """pause_scrubs_for_pools / resume_scrubs_for_pools helpers."""

    def _state(self, state):
        return sm.ScrubInfo(state=state)

    def _state_path(self, tmpdir):
        path = os.path.join(tmpdir, "scrub_state.json")
        with open(path, "w") as fh:
            fh.write("{}")
        return path

    def test_pool_from_dataset_returns_first_component(self):
        self.assertEqual(sm._pool_from_dataset("tank/data@snap"), "tank")
        self.assertEqual(sm._pool_from_dataset("tank/data"), "tank")

    def test_pool_from_dataset_ignores_remote_and_paths(self):
        self.assertIsNone(sm._pool_from_dataset("host:/path"))
        self.assertIsNone(sm._pool_from_dataset("/mnt/backup"))
        self.assertIsNone(sm._pool_from_dataset(""))

    def test_pause_scrubs_for_pools_only_pauses_scanning(self):
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        states = {
            "src": self._state(sm.ScrubState.SCANNING),
            "dst": self._state(sm.ScrubState.PAUSED),
        }
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.PAUSED),
                    ):
                        paused = sm.pause_scrubs_for_pools(["src", "dst"], repo=repo, dry_run=False)
                self.assertEqual(paused, ["src"])
                repo.pause_scrub.assert_called_once_with("src", timeout=30)

                queue = sm.ScrubQueue()
                self.assertIn("src", queue.paused_by_user)
                # dst is already live-paused; we do not mark it user-paused
                # because no ZFS pause was issued for it.
                self.assertNotIn("dst", queue.paused_by_user)

    def test_pause_scrubs_for_pools_skips_finished_pools(self):
        """Finished pools are not moved to paused or marked user-paused."""
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        states = {
            "finished": self._state(sm.ScrubState.FINISHED),
            "scanning": self._state(sm.ScrubState.SCANNING),
        }
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.PAUSED),
                    ):
                        paused = sm.pause_scrubs_for_pools(
                            ["finished", "scanning"], repo=repo, dry_run=False
                        )
                self.assertEqual(paused, ["scanning"])
                repo.pause_scrub.assert_called_once_with("scanning", timeout=30)

                # Re-load the persisted queue to verify disk state.
                queue = sm.ScrubQueue()
                self.assertIn("scanning", queue.paused)
                self.assertIn("scanning", queue.paused_by_user)
                self.assertNotIn("finished", queue.paused)
                self.assertNotIn("finished", queue.paused_by_user)

    def test_pause_scrubs_for_pools_dry_run_does_not_call_repo(self):
        repo = MagicMock()
        states = {"src": self._state(sm.ScrubState.SCANNING)}
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    paused = sm.pause_scrubs_for_pools(["src"], repo=repo, dry_run=True)
                self.assertEqual(paused, ["src"])
                repo.pause_scrub.assert_not_called()
                queue = sm.ScrubQueue()
                self.assertEqual(len(queue.paused), 0)
                self.assertEqual(len(queue.paused_by_user), 0)

    def test_resume_scrubs_for_pools_only_resumes_paused(self):
        repo = MagicMock()
        repo.resume_scrub.return_value = True
        states = {
            "src": self._state(sm.ScrubState.PAUSED),
            "dst": self._state(sm.ScrubState.SCANNING),
        }
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.SCANNING),
                    ):
                        sm.resume_scrubs_for_pools(["src", "dst"], repo=repo, dry_run=False)
                repo.resume_scrub.assert_called_once_with("src", timeout=30)

    def test_attach_step_scrub_callbacks_sets_callbacks(self):
        from command_builders import BashStep

        step = BashStep([], "send")
        sm.attach_step_scrub_callbacks(step, "src/a", "dst/b", enabled=True, dry_run=False)
        self.assertIsNotNone(step.pre_callback)
        self.assertIsNotNone(step.post_callback)

    def test_attach_step_scrub_callbacks_noop_when_disabled(self):
        from command_builders import BashStep

        step = BashStep([], "send")
        sm.attach_step_scrub_callbacks(step, "src/a", "dst/b", enabled=False, dry_run=False)
        self.assertIsNone(step.pre_callback)
        self.assertIsNone(step.post_callback)

    def test_attach_step_scrub_callbacks_noop_for_remote_endpoints(self):
        from command_builders import BashStep

        step = BashStep([], "send")
        sm.attach_step_scrub_callbacks(step, "host:/path", "/mnt/path", enabled=True, dry_run=False)
        self.assertIsNone(step.pre_callback)
        self.assertIsNone(step.post_callback)

    def test_attach_step_scrub_callbacks_do_not_resume_pre_existing_paused_scrub(self):
        """If the pool was already paused, the callback must not resume it."""
        from command_builders import BashStep

        step = BashStep([], "send")
        sm.attach_step_scrub_callbacks(step, "src/a", "dst/b", enabled=True, dry_run=False)
        with (
            patch.object(sm, "pause_scrubs_for_pools", return_value=[]) as mock_pause,
            patch.object(sm, "resume_scrubs_for_pools") as mock_resume,
        ):
            step.pre_callback()
            mock_pause.assert_called_once()
            step.post_callback()
            mock_resume.assert_not_called()

    def test_pause_scrubs_for_pools_uses_custom_log_func(self):
        """pause_scrubs_for_pools routes messages through log_func when given."""
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        states = {"src": self._state(sm.ScrubState.SCANNING)}
        custom_log = MagicMock()
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.PAUSED),
                    ):
                        paused = sm.pause_scrubs_for_pools(
                            ["src"], repo=repo, dry_run=False, log_func=custom_log
                        )
                self.assertEqual(paused, ["src"])
                self.assertTrue(
                    any("INFO: Pausing scrub" in call[0][0] for call in custom_log.call_args_list)
                )
                self.assertTrue(
                    any("INFO: Scrub paused" in call[0][0] for call in custom_log.call_args_list)
                )
                # Caller location should be passed through so log_msg can
                # attribute the message to scrub_manager, not the wrapper.
                self.assertTrue(
                    any(
                        call.kwargs.get("caller_file") is not None
                        for call in custom_log.call_args_list
                    )
                )

    def test_resume_scrubs_for_pools_uses_custom_log_func(self):
        """resume_scrubs_for_pools routes messages through log_func when given."""
        repo = MagicMock()
        repo.resume_scrub.return_value = True
        states = {"src": self._state(sm.ScrubState.PAUSED)}
        custom_log = MagicMock()
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.SCANNING),
                    ):
                        sm.resume_scrubs_for_pools(
                            ["src"], repo=repo, dry_run=False, log_func=custom_log
                        )
                self.assertTrue(
                    any("INFO: Resuming scrub" in call[0][0] for call in custom_log.call_args_list)
                )
                self.assertTrue(
                    any("INFO: Scrub resumed" in call[0][0] for call in custom_log.call_args_list)
                )
                self.assertTrue(
                    any(
                        call.kwargs.get("caller_file") is not None
                        for call in custom_log.call_args_list
                    )
                )

    def test_attach_step_scrub_callbacks_passes_log_func_to_callbacks(self):
        """Callbacks created by attach_step_scrub_callbacks use the supplied log_func."""
        from command_builders import BashStep

        step = BashStep([], "send")
        custom_log = MagicMock()
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        states = {"src": self._state(sm.ScrubState.SCANNING)}
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.PAUSED),
                    ):
                        sm.attach_step_scrub_callbacks(
                            step, "src/a", "src/b", enabled=True, dry_run=False, log_func=custom_log
                        )
                        step.pre_callback()
        self.assertTrue(
            any("INFO: Pausing scrub" in call[0][0] for call in custom_log.call_args_list)
        )

    @patch.object(sm.time, "sleep")
    def test_pause_scrubs_for_pools_warns_when_state_does_not_change(self, _mock_sleep):
        """If zpool scrub -p succeeds but state is not PAUSED, log a warning."""
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        repo.pool_status.return_value = "scan: scrub in progress since Wed"
        states = {"src": self._state(sm.ScrubState.SCANNING)}
        custom_log = MagicMock()
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.SCANNING),
                    ):
                        paused = sm.pause_scrubs_for_pools(
                            ["src"], repo=repo, dry_run=False, log_func=custom_log
                        )
                self.assertEqual(paused, [])
                queue = sm.ScrubQueue()
                self.assertNotIn("src", queue.paused)
                self.assertNotIn("src", queue.paused_by_user)
                self.assertTrue(
                    any("did not pause" in call[0][0] for call in custom_log.call_args_list)
                )

    @patch.object(sm.time, "sleep")
    def test_resume_scrubs_for_pools_warns_when_state_does_not_change(self, _mock_sleep):
        """If zpool scrub succeeds but state is not SCANNING, log a warning."""
        repo = MagicMock()
        repo.resume_scrub.return_value = True
        repo.pool_status.return_value = "scan: scrub paused since Wed"
        states = {"src": self._state(sm.ScrubState.PAUSED)}
        custom_log = MagicMock()
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                # Pre-populate the queue as if pause_scrubs_for_pools() had
                # previously paused this pool.
                queue = sm.ScrubQueue()
                queue.paused.add("src")
                queue.paused_by_user.add("src")
                queue._save()

                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.PAUSED),
                    ):
                        sm.resume_scrubs_for_pools(
                            ["src"], repo=repo, dry_run=False, log_func=custom_log
                        )
                queue = sm.ScrubQueue()
                self.assertIn("src", queue.paused)
                self.assertIn("src", queue.paused_by_user)
                self.assertTrue(
                    any("did not resume" in call[0][0] for call in custom_log.call_args_list)
                )

    def test_pause_scrubs_for_pools_polls_until_paused(self):
        """If zpool status flips to paused shortly after the command, record it."""
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        states = {"src": self._state(sm.ScrubState.SCANNING)}
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        side_effect=[
                            self._state(sm.ScrubState.SCANNING),
                            self._state(sm.ScrubState.PAUSED),
                        ],
                    ):
                        paused = sm.pause_scrubs_for_pools(["src"], repo=repo, dry_run=False)
                self.assertEqual(paused, ["src"])
                repo.pause_scrub.assert_called_once_with("src", timeout=30)
                queue = sm.ScrubQueue()
                self.assertIn("src", queue.paused)
                self.assertIn("src", queue.paused_by_user)

    @patch.object(sm.time, "sleep")
    def test_pause_scrubs_for_pools_warns_when_never_paused(self, _mock_sleep):
        """A pool whose state never flips to paused is not recorded."""
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        repo.pool_status.return_value = "scan: scrub in progress since Mon"
        states = {"src": self._state(sm.ScrubState.SCANNING)}
        custom_log = MagicMock()
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.SCANNING),
                    ):
                        paused = sm.pause_scrubs_for_pools(
                            ["src"], repo=repo, dry_run=False, log_func=custom_log
                        )
                self.assertEqual(paused, [])
                self.assertTrue(
                    any("did not pause" in call[0][0] for call in custom_log.call_args_list)
                )
                queue = sm.ScrubQueue()
                self.assertNotIn("src", queue.paused)
                self.assertNotIn("src", queue.paused_by_user)

    def test_pause_scrubs_for_pools_confirms_pause_after_command_timeout(self):
        """A pause command killed at its timeout can land anyway (production
        2026-11-16): the state poll must record the pause so the post-step
        resume runs, instead of stranding the scrub paused."""
        repo = MagicMock()
        repo.pause_scrub.side_effect = subprocess.TimeoutExpired("zpool scrub -p", 30)
        states = {"src": self._state(sm.ScrubState.SCANNING)}
        custom_log = MagicMock()
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.PAUSED),
                    ):
                        paused = sm.pause_scrubs_for_pools(
                            ["src"], repo=repo, dry_run=False, log_func=custom_log
                        )
                self.assertEqual(paused, ["src"])
                repo.pause_scrub.assert_called_once_with(
                    "src", timeout=sm.SCRUB_ACTION_COMMAND_TIMEOUT
                )
                # Honest VERB about the timed-out command; no failure WARN.
                self.assertTrue(
                    any(
                        "state poll confirms paused" in call[0][0]
                        for call in custom_log.call_args_list
                    )
                )
                self.assertFalse(
                    any("did not pause" in call[0][0] for call in custom_log.call_args_list)
                )
                queue = sm.ScrubQueue()
                self.assertIn("src", queue.paused)
                self.assertIn("src", queue.paused_by_user)

    @patch.object(sm.time, "sleep")
    def test_pause_scrubs_for_pools_waits_out_slow_pause(self, _mock_sleep):
        """A pause that takes longer than the old 5s confirmation window
        still counts: the poll keeps trying for the full verify window."""
        repo = MagicMock()
        repo.pause_scrub.return_value = True
        states = {"src": self._state(sm.ScrubState.SCANNING)}
        # 40 non-matching polls exceed the previous 25-attempt (5s/0.2s)
        # window; the widened window must still confirm the pause.
        slow_flip = [self._state(sm.ScrubState.SCANNING)] * 40 + [self._state(sm.ScrubState.PAUSED)]
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(sm, "get_pool_scrub_info", side_effect=slow_flip):
                        paused = sm.pause_scrubs_for_pools(["src"], repo=repo, dry_run=False)
                self.assertEqual(paused, ["src"])
                queue = sm.ScrubQueue()
                self.assertIn("src", queue.paused)
                self.assertIn("src", queue.paused_by_user)

    def test_resume_scrubs_for_pools_clears_queue_when_already_running(self):
        """If a paused scrub resumed externally, log it and clean the queue."""
        repo = MagicMock()
        repo.resume_scrub.return_value = True
        states = {"src": self._state(sm.ScrubState.SCANNING)}
        custom_log = MagicMock()
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                queue = sm.ScrubQueue()
                queue.paused.add("src")
                queue.paused_by_user.add("src")
                queue._save()

                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    sm.resume_scrubs_for_pools(
                        ["src"], repo=repo, dry_run=False, log_func=custom_log
                    )

                repo.resume_scrub.assert_not_called()
                self.assertTrue(
                    any("already running" in call[0][0] for call in custom_log.call_args_list)
                )
                queue = sm.ScrubQueue()
                self.assertNotIn("src", queue.paused)
                self.assertNotIn("src", queue.paused_by_user)

    def test_resume_scrubs_for_pools_clears_queue_when_finished(self):
        """If a paused scrub finished on its own, log it and clean the queue."""
        repo = MagicMock()
        repo.resume_scrub.return_value = True
        states = {"src": self._state(sm.ScrubState.FINISHED)}
        custom_log = MagicMock()
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                queue = sm.ScrubQueue()
                queue.paused.add("src")
                queue.paused_by_user.add("src")
                queue._save()

                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    sm.resume_scrubs_for_pools(
                        ["src"], repo=repo, dry_run=False, log_func=custom_log
                    )

                repo.resume_scrub.assert_not_called()
                self.assertTrue(
                    any("finished while paused" in call[0][0] for call in custom_log.call_args_list)
                )
                queue = sm.ScrubQueue()
                self.assertNotIn("src", queue.paused)
                self.assertNotIn("src", queue.paused_by_user)

    def test_resume_scrubs_for_pools_polls_until_scanning(self):
        """resume_scrubs_for_pools waits for the state to flip to scanning."""
        repo = MagicMock()
        repo.resume_scrub.return_value = True
        states = {"src": self._state(sm.ScrubState.PAUSED)}
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        side_effect=[
                            self._state(sm.ScrubState.PAUSED),
                            self._state(sm.ScrubState.SCANNING),
                        ],
                    ):
                        sm.resume_scrubs_for_pools(["src"], repo=repo)
                repo.resume_scrub.assert_called_once_with("src", timeout=30)
                queue = sm.ScrubQueue()
                self.assertNotIn("src", queue.paused)
                self.assertNotIn("src", queue.paused_by_user)

    def test_resume_scrubs_for_pools_confirms_resume_after_command_timeout(self):
        """A resume command killed at its timeout can land anyway; the state
        poll must record the resume and clear the queue, not leave the pool
        marked user-paused."""
        repo = MagicMock()
        repo.resume_scrub.side_effect = subprocess.TimeoutExpired("zpool scrub", 30)
        states = {"src": self._state(sm.ScrubState.PAUSED)}
        custom_log = MagicMock()
        with temp_config_dir() as tmpdir:
            state_path = self._state_path(tmpdir)
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                queue = sm.ScrubQueue()
                queue.paused.add("src")
                queue.paused_by_user.add("src")
                queue._save()

                with patch.object(sm, "get_all_pool_scrub_states", return_value=states):
                    with patch.object(
                        sm,
                        "get_pool_scrub_info",
                        return_value=self._state(sm.ScrubState.SCANNING),
                    ):
                        sm.resume_scrubs_for_pools(
                            ["src"], repo=repo, dry_run=False, log_func=custom_log
                        )
                repo.resume_scrub.assert_called_once_with(
                    "src", timeout=sm.SCRUB_ACTION_COMMAND_TIMEOUT
                )
                self.assertTrue(
                    any(
                        "state poll confirms scanning" in call[0][0]
                        for call in custom_log.call_args_list
                    )
                )
                self.assertFalse(
                    any("did not resume" in call[0][0] for call in custom_log.call_args_list)
                )
                queue = sm.ScrubQueue()
                self.assertNotIn("src", queue.paused)
                self.assertNotIn("src", queue.paused_by_user)


class TestSystemScrubHelpers(unittest.TestCase):
    def test_set_system_scrub_enabled(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
            ok = sm.set_system_scrub_enabled("tank", weekly=True, monthly=False)
        self.assertTrue(ok)
        calls = [c[0][0] for c in mock_run.call_args_list]
        cmd_strs = [" ".join(str(a) for a in c) for c in calls]
        self.assertTrue(any("enable" in s and "weekly" in s for s in cmd_strs))
        self.assertTrue(any("disable" in s and "monthly" in s for s in cmd_strs))


if __name__ == "__main__":
    unittest.main()
