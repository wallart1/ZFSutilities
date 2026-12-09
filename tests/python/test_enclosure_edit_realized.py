"""Realized-window check for the Disks page's in-place enclosure editing.

Spawns ``enclosure_edit_realized_check.py`` as a child process and asserts
it passed.  The child builds the real Disks page (GTK 3) inside a realized
window — three seeded enclosures, a stubbed inventory cache, the config
write captured, the error dialog recorded — and drives the Enclosures
table's Name and Max I/O Rate cells with synthesized clicks and keys
(``Gdk.EventButton``/``Gdk.EventKey`` put on the widgets' own windows):
the editor opens by GTK's own click rule holding the saved value, Enter and
Tab save, Esc and a focus loss discard, a refused rate raises the error
dialog and saves nothing, a page refresh during an edit leaves the editor
alone (with the control that shows GTK cancelling the edit when the table
is rebuilt without that guard), the right-click Copy menu copies the
visible cells, and the cells are read-only on a two-node compute host.

The edit rules live in GTK widget code, so a synthesized event reaches the
exact decision path a real click or key reaches; the child-process
boundary keeps the pytest interpreter's mock-bound GUI module caches
untouched for the other suites.

The child needs a display, and it must be one it made itself: the check
starts a private Xvfb and never touches the ambient display (a realized
window flashing on the operator's desktop mid-suite is the leak this
fences), skipping when no private display is possible.  GTK criticals are
fatal in the child, so a widget call that GTK rejects fails the check
instead of printing a warning and limping on.  The suite is listed in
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
    os.path.dirname(os.path.abspath(__file__)), "enclosure_edit_realized_check.py"
)
_SKIP_RC = 3
_TIMEOUT_SECONDS = 180


class TestEnclosureEditRealized(unittest.TestCase):
    def _run_check(self):
        return subprocess.run(
            [sys.executable, _CHECK_SCRIPT],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            cwd=REPO_ROOT,
            check=False,
            env=dict(os.environ, G_DEBUG="fatal-criticals"),
        )

    def test_realized_enclosure_edit_check(self):
        proc = self._run_check()
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        self.assertIn("ENCLOSURE-EDIT-REALIZED-OK", proc.stdout)
        for pass_line in (
            "PASS Name and Max I/O Rate cells are editable, the other three are not",
            "PASS a click on a row that is not keyboard-current only selects it",
            "PASS the next click on the Name cell opens the editor",
            "PASS an unnamed enclosure opens blank with its generated name as placeholder",
            "PASS the editor carries the field's tooltip",
            "PASS Enter saves the name and the cell shows it",
            "PASS the save's refresh kept the keyboard cursor on the row and its column",
            "PASS one click reopens the editor on the selected row (cursor restored)",
            "PASS Tab saves the rate and moves to the next row's Name cell",
            "PASS Shift+Tab moves back to the rate cell",
            "PASS a refused rate is not saved and the cell keeps its value",
            "PASS the refused rate raised the error dialog with the reason",
            "PASS Esc discards the edit",
            "PASS a click outside the table discards the edit (GTK's rule)",
            "PASS a click elsewhere in the table saves the edit",
            "PASS a click on the same row's other editable cell saves and opens that cell",
            "PASS a page refresh during an edit leaves the editor and its text alone",
            "PASS the refresh's table rebuild waits for the edit",
            "PASS Enter still saves, and the waiting rebuild ran after the edit",
            "PASS control: a rebuild without the guard cancels the edit (GTK)",
            "PASS Ctrl-click never opens the editor",
            "PASS the Copy menu copies the visible cells, not the hidden id",
            "PASS on a compute host the cells are read-only",
        ):
            self.assertIn(pass_line, proc.stdout)
        # Every scenario must have run green: no FAIL line and no scenario
        # lost to an aborted child.
        self.assertNotIn("FAIL ", proc.stdout)
        self.assertNotIn("CRITICAL", output)

    def test_realized_check_never_uses_the_ambient_display(self):
        proc = self._run_check()
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        # The check must name the display it drove, and that display must
        # be a private one: when an ambient DISPLAY is inherited, the
        # realized window may never land on it.
        # Regex: ^REALIZED-DISPLAY: (\S+)
        # Purpose: Read the display name the check printed on its own line.
        # Group 1: the display name, e.g. ":99".
        # Examples: "REALIZED-DISPLAY: :99" -> ":99"; "PASS ..." -> no match.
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
