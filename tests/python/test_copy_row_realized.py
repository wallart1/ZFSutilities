"""Realized-window check for the right-click Copy menu.

Spawns ``copy_row_realized_check.py`` as a child process and asserts it
passed.  The child builds real GTK 3 tables in a realized window — each
shaped like one the GUI ships, with hidden store columns after the shown
ones, before them, and a hidden trailing flag — reads the Copy menu's
clipboard text back, and asserts that Copy row holds exactly the cells the
table shows and that a cell given Pango markup copies as the text it
displays.  Real cells matter: the markup goes through the real Pango
parser, which the shared mock stands in for with an object that cannot
answer.  The child-process boundary keeps the pytest interpreter's
mock-bound GUI module caches untouched for the other suites.

The child needs a display, and it must be one it made itself: the check
starts a private Xvfb and never touches the ambient display, skipping when
no private display is possible.  The suite is listed in
tests/requirements.manifest (capability ``gi``).
"""

import os
import re
import subprocess
import sys
import unittest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))

from test_support import requires_gi

pytestmark = requires_gi

_CHECK_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "copy_row_realized_check.py"
)
_SKIP_RC = 3
_TIMEOUT_SECONDS = 120


class TestCopyRowRealized(unittest.TestCase):
    def _run_check(self):
        return subprocess.run(
            [sys.executable, _CHECK_SCRIPT],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            cwd=REPO_ROOT,
            check=False,
        )

    def test_realized_copy_menu_check(self):
        proc = self._run_check()
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        self.assertIn("COPY-ROW-REALIZED-OK", proc.stdout)
        self.assertIn("PASS markup cell copies as its text", proc.stdout)
        self.assertIn("PASS trailing hidden columns are not copied", proc.stdout)
        self.assertIn("PASS leading hidden column is not copied", proc.stdout)
        self.assertIn("PASS trailing hidden flag is not copied", proc.stdout)

    def test_realized_check_never_uses_the_ambient_display(self):
        proc = self._run_check()
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        # The check must name the display it drove, and that display must
        # be a private one: when an ambient DISPLAY is inherited, the
        # realized window may never land on it.
        match = re.search(r"^REALIZED-DISPLAY: (\S+)", proc.stdout, re.MULTILINE)
        self.assertIsNotNone(match, f"check did not name its display:\n{output}")
        used = match.group(1)
        self.assertTrue(used.startswith(":"), f"not a display name: {used}")
        ambient = os.environ.get("DISPLAY", "")
        if ambient:
            self.assertNotEqual(used, ambient, "realized window opened on the ambient display")


if __name__ == "__main__":
    unittest.main()
