"""Tests for log_maintenance.py — daily housekeeping for CLI-only hosts."""

import os
import tempfile
import time
import unittest
from unittest.mock import patch

import config_core
import log_maintenance
import path_utils
from test_support import capture_logs


def _touch(path, age_days):
    with open(path, "w"):
        pass
    stamp = time.time() - age_days * 86400
    os.utime(path, (stamp, stamp))


class TestRunLogMaintenance(unittest.TestCase):
    def _run(self, config, deployed=True):
        with tempfile.TemporaryDirectory() as session_dir, tempfile.TemporaryDirectory() as base:
            if deployed:
                os.makedirs(os.path.join(base, "versions"))
            old = os.path.join(session_dir, "old.log")
            fresh = os.path.join(session_dir, "fresh.log")
            _touch(old, 90)
            _touch(fresh, 1)
            with (
                patch.object(config_core, "SESSION_LOG_DIR", session_dir),
                patch.object(path_utils, "_DEPLOYMENT_BASE", base),
                patch.object(log_maintenance, "converge_scheduler_files") as converge,
            ):
                removed = log_maintenance.run_log_maintenance(config)
            return removed, os.path.exists(old), os.path.exists(fresh), converge

    def test_host_without_a_deployed_version_prunes_but_writes_no_drop_ins(self):
        removed, old_left, fresh_left, converge = self._run(
            {"log_retention_days": 30}, deployed=False
        )
        self.assertEqual(removed, 1)
        self.assertFalse(old_left)
        self.assertTrue(fresh_left)
        converge.assert_not_called()

    def test_prunes_old_session_logs_and_converges(self):
        removed, old_left, fresh_left, converge = self._run({"log_retention_days": 30})
        self.assertEqual(removed, 1)
        self.assertFalse(old_left)
        self.assertTrue(fresh_left)
        converge.assert_called_once()

    def test_zero_retention_keeps_every_log_but_still_converges(self):
        removed, old_left, fresh_left, converge = self._run({"log_retention_days": 0})
        self.assertEqual(removed, 0)
        self.assertTrue(old_left)
        self.assertTrue(fresh_left)
        converge.assert_called_once()

    def test_main_returns_one_when_housekeeping_cannot_write(self):
        with (
            patch.object(log_maintenance, "load_config", return_value={}),
            patch.object(log_maintenance, "run_log_maintenance", side_effect=OSError("denied")),
            capture_logs() as logs,
        ):
            self.assertEqual(log_maintenance.main(), 1)
        self.assertTrue(any("WARN: Log maintenance failed: denied" in line for line in logs), logs)

    def test_main_catches_non_oserror_and_logs_warn(self):
        with (
            patch.object(log_maintenance, "load_config", side_effect=ValueError("corrupt")),
            capture_logs() as logs,
        ):
            self.assertEqual(log_maintenance.main(), 1)
        self.assertTrue(any("WARN: Log maintenance failed: corrupt" in line for line in logs), logs)

        with (
            patch.object(log_maintenance, "load_config", return_value={}),
            patch.object(log_maintenance, "run_log_maintenance", side_effect=RuntimeError("boom")),
            capture_logs() as logs,
        ):
            self.assertEqual(log_maintenance.main(), 1)
        self.assertTrue(any("WARN: Log maintenance failed: boom" in line for line in logs), logs)

    def test_main_returns_zero_on_success(self):
        with (
            patch.object(log_maintenance, "load_config", return_value={}),
            patch.object(log_maintenance, "run_log_maintenance", return_value=0),
        ):
            self.assertEqual(log_maintenance.main(), 0)


if __name__ == "__main__":
    unittest.main()
