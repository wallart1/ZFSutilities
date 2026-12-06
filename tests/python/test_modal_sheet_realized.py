"""Realized-window check for the modal darkening sheet.

Spawns ``modal_sheet_realized_check.py`` as a child process and asserts it
passed.  The child builds real GTK 3 windows — a main window with
clickable widgets, a hidden sibling and dialogs — and drives
``gui_helpers.run_dialog`` / ``_push_modal_dim`` / ``_pop_modal_dim`` with
a timer inside the main loop, asserting on the real widget tree that the
sheet is a layer INSIDE the dimmed window (its content widget wrapped in
a Gtk.Overlay; no window added to the screen), fills the window while the
window keeps its size, lets no click through while the modal runs (after
a positive control proves the synthesized click registers without a
modal) and lets clicks through again afterwards, puts the very same
content widget back on close with its hidden child still hidden, covers
and restores a hidden window, dims the parent dialog for a nested dialog
and restores in stack order, and leaves no state behind when a target is
destroyed while dimmed; the child-process boundary keeps the pytest
interpreter's mock-bound GUI module caches untouched for the other
suites.  The window-manager side of the contract (stacking, workspaces,
input under Muffin) is judged by the j28-gui-modal-sheet ITF journey.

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
    os.path.dirname(os.path.abspath(__file__)), "modal_sheet_realized_check.py"
)
_SKIP_RC = 3
_TIMEOUT_SECONDS = 120


class TestModalSheetRealized(unittest.TestCase):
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

    def test_realized_modal_sheet_check(self):
        proc = self._run_check()
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        self.assertIn("MODAL-SHEET-REALIZED-OK", proc.stdout)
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
