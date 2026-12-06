"""Realized-window check for an interactive Run Now question.

Spawns ``run_now_input_realized_check.py`` as a child process and asserts
it passed.  The child builds a real GTK window around the product's own
bottom panel (``gui_helpers.create_info_panel``) with the main window's
real input methods bound to it, and starts Run Now children through the
real Schedule page launch while a stand-in profile runner asks a question
through ``input_hold``.  On the real widget tree, inside the real GLib
main loop, it asserts that the question arrives as a held message (a
strip row naming the profile, the row drawn at full height inside the
shown strip frame, the Input entry made sensitive and given the focus),
that ``1 S`` entered and confirmed reaches the child, that the exchange
is logged under the profile's prefix with no protocol marker, that the
hold is released and the entry goes idle when the child exits, that a
question nobody answers is released when its bound runs out and logged
as ``unanswered``, and that the strip grows with the questions it holds
up to its cap and then scrolls inside it while the Input row stays inside
the panel.
The child-process boundary keeps the pytest interpreter's mock-bound GUI
module caches untouched for the other suites.  Focus, stacking and typed
input under a window manager are judged by the j29 ITF journey.

The child needs a display, and it must be one it made itself: the check
starts a private Xvfb and never touches the ambient display (a realized
window flashing on the operator's desktop mid-suite is the leak this
fences), skipping when no private display is possible.  The suite is
listed in tests/requirements.manifest (capability ``gi``).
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
    os.path.dirname(os.path.abspath(__file__)), "run_now_input_realized_check.py"
)
_SKIP_RC = 3
_TIMEOUT_SECONDS = 120


class TestRunNowInputRealized(unittest.TestCase):
    def _run_check(self, extra_env=None):
        env = dict(os.environ)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, _CHECK_SCRIPT],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            cwd=REPO_ROOT,
            check=False,
            env=env,
        )

    def test_realized_run_now_input_check(self):
        proc = self._run_check()
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        self.assertIn("RUN-NOW-INPUT-REALIZED-OK", proc.stdout)
        self.assertNotIn("FAIL", proc.stdout)

    def test_realized_check_never_uses_the_ambient_display(self):
        proc = self._run_check()
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        # The check must name the display it drove, and that display must
        # be a private one: when an ambient DISPLAY is inherited, the
        # realized window may never land on it.
        #
        # Regex: ^REALIZED-DISPLAY: (\S+)
        # Purpose: Read the display name the check reports on a line of its own.
        # Group 1: The display name, e.g. ":99"
        # Example: "REALIZED-DISPLAY: :99" -> match; "REALIZED-DISPLAY:" -> no
        #          match (MULTILINE: ^ is a line start)
        match = re.search(r"^REALIZED-DISPLAY: (\S+)", proc.stdout, re.MULTILINE)
        self.assertIsNotNone(match, f"check did not name its display:\n{output}")
        used = match.group(1)
        self.assertTrue(used.startswith(":"), f"not a display name: {used}")
        ambient = os.environ.get("DISPLAY", "")
        if ambient:
            self.assertNotEqual(
                used,
                ambient,
                f"realized check drew on the ambient display ({ambient}) instead of a private Xvfb",
            )


if __name__ == "__main__":
    unittest.main()
