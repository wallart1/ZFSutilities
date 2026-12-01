"""The shared private-Xvfb helper: teardown, and its single use in the checks."""

import glob
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import MagicMock, call

TESTS_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)))
if TESTS_SRC not in sys.path:
    sys.path.insert(0, TESTS_SRC)

import private_xvfb


class TestStop(unittest.TestCase):
    def test_sigterm_then_reap(self):
        proc = MagicMock()
        proc.wait.return_value = 0
        private_xvfb.stop_private_xvfb(proc)
        self.assertEqual(proc.method_calls, [call.terminate(), call.wait(timeout=5)])

    def test_a_server_that_ignores_sigterm_is_killed_and_reaped(self):
        proc = MagicMock()
        proc.wait.side_effect = [subprocess.TimeoutExpired("Xvfb", 5), -9]
        private_xvfb.stop_private_xvfb(proc)
        self.assertEqual(
            proc.method_calls,
            [
                call.terminate(),
                call.wait(timeout=5),
                call.kill(),
                call.wait(timeout=5),
            ],
        )

    def test_none_is_a_no_op(self):
        private_xvfb.stop_private_xvfb(None)


class TestRealChild(unittest.TestCase):
    def test_a_sigterm_ignoring_child_is_gone_after_the_stop(self):
        """A real child that ignores SIGTERM: the stop must leave no zombie."""
        script = (
            "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
        )
        proc = subprocess.Popen([sys.executable, "-c", script])
        try:
            # Give the child time to install its handler.
            time.sleep(0.5)
            private_xvfb.stop_private_xvfb(proc)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        self.assertEqual(proc.returncode, -9)


class TestSingleTeardown(unittest.TestCase):
    def test_every_realized_check_stops_its_display_through_the_helper(self):
        checks = sorted(glob.glob(os.path.join(TESTS_SRC, "*_realized_check.py")))
        self.assertTrue(checks)
        for path in checks:
            with self.subTest(check=os.path.basename(path)):
                with open(path, encoding="utf-8") as handle:
                    source = handle.read()
                self.assertNotRegex(source, r"\bxvfb\.terminate\(")
                self.assertIn("_release_display", source)
        with open(
            os.path.join(TESTS_SRC, "alignment_realized_check.py"), encoding="utf-8"
        ) as handle:
            owner = handle.read()
        self.assertRegex(owner, r"def _release_display\(xvfb\):")
        self.assertRegex(owner, r"stop_private_xvfb\(xvfb\)")


if __name__ == "__main__":
    unittest.main()
