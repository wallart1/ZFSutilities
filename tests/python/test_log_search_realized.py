"""Realized-window check for the log-search resync.

Spawns ``log_search_realized_check.py`` as a child process and asserts it
passed.  With a real ``Gtk.TextBuffer`` the child locks the property the
log-search resync fix restored: when viewed text is rebuilt in place — the
main window's info panel re-rendered under the Short Prefix toggle and
the level filter, and the Logs-tab viewer's buffer trimmed by the live
tail — an active search's highlights, its stored match offsets, and its
match counter all agree with the text actually in the buffer.  The truth
is read from the buffer (``has_tag`` per character offset), never from
the search object, so stale offsets cannot pass; the child-process
boundary keeps the pytest interpreter's mock-bound GUI module caches
untouched for the other suites.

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
    os.path.dirname(os.path.abspath(__file__)), "log_search_realized_check.py"
)
_SKIP_RC = 3
_TIMEOUT_SECONDS = 120


class TestLogSearchRealized(unittest.TestCase):
    def _run_check(self):
        return subprocess.run(
            [sys.executable, _CHECK_SCRIPT],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            cwd=REPO_ROOT,
            check=False,
            env=dict(os.environ),
        )

    def test_realized_log_search_check(self):
        proc = self._run_check()
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        self.assertIn("LOG-SEARCH-REALIZED-OK", proc.stdout)
        for pass_line in (
            "PASS info panel: search highlights the short-prefix render",
            "PASS info panel: search follows the full-prefix re-render",
            "PASS info panel: search follows the WARN-level re-render",
            "PASS info panel: search follows a combined toggle and filter re-render",
            "PASS info panel: a re-render with no occurrence clears highlights and reads 0 matches",
            "PASS viewer: search highlights the loaded log",
            "PASS viewer: search follows the buffer trim",
        ):
            self.assertIn(pass_line, proc.stdout)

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
            self.assertNotEqual(
                used,
                ambient,
                f"realized check drew on the ambient display ({ambient}) instead of a private Xvfb",
            )


if __name__ == "__main__":
    unittest.main()
