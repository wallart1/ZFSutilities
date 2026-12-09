"""Realized-window scroll check for the Alignment view.

Spawns ``alignment_realized_check.py`` as a child process and asserts it
passed.  The child builds the real Performance page (GTK 3) in a realized
window and drives the GTK main loop — the level at which the
jump-on-refresh defect was measured — while the child-process boundary
keeps the pytest interpreter's mock-bound GUI module caches and the
matplotlib backend selection untouched for the other suites.

The child needs a display, and it must be one it made itself: the check
starts a private Xvfb and never touches the ambient display (a realized
window flashing on the operator's desktop mid-suite is the leak this
fences), skipping when no private display is possible.  The suite is
listed in tests/requirements.manifest (capability ``gi``).
"""

import contextlib
import json
import os
import re
import subprocess
import sys
import unittest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))

from test_support import requires_gi

pytestmark = requires_gi

_CHECK_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "alignment_realized_check.py"
)
_SKIP_RC = 3
_TIMEOUT_SECONDS = 120


class TestAlignmentScrollRealized(unittest.TestCase):
    def _run_check(self, renderer=None, extra_env=None):
        env = dict(os.environ)
        if renderer is not None:
            env["REALIZED_CHART_RENDERER"] = renderer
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

    def test_realized_window_scroll_check(self):
        proc = self._run_check()
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        self.assertIn("ALIGNMENT-REALIZED-OK", proc.stdout)
        self.assertIn("PASS findings change", proc.stdout)
        self.assertIn("PASS per-pool failure", proc.stdout)

    def test_realized_geometry_check_under_both_renderers(self):
        """The Performance-page geometry locks must hold for the matplotlib
        ladder and the Cairo fallback alike: fixed 20-row table windows,
        per-table horizontal scrollbars with the page itself never
        scrolling sideways, honest far-right columns, and the ladder
        keeping its content-derived minimum (the mid-width clamp defect
        was reproduced with the Cairo renderer)."""
        expected = {
            "matplotlib": "REALIZED-RENDERER: MatplotlibBlocksizeLadder",
            "cairo": "REALIZED-RENDERER: BlocksizeLadder",
        }
        for renderer, renderer_line in expected.items():
            with self.subTest(renderer=renderer):
                proc = self._run_check(renderer=renderer)
                output = proc.stdout + proc.stderr
                if proc.returncode == _SKIP_RC:
                    self.skipTest(output.strip() or "realized check skipped (no display)")
                self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
                self.assertIn(renderer_line, proc.stdout)
                for pass_line in (
                    "PASS geometry: 20-row tables",
                    "PASS geometry: ladder keeps its content minimum",
                    "PASS geometry: empty tables keep their 20-row windows",
                ):
                    self.assertIn(pass_line, proc.stdout)

    def test_realized_check_is_immune_to_ambient_font_scaling(self):
        """A private Xvfb fences the display but not the inherited
        environment: GDK scaling variables (and, over the ambient session
        bus, the desktop's text-scaling-factor) change the font metrics
        the geometry findings measure.  The check scrubs those channels
        before Gtk binds, so a hostile environment must not change its
        verdict."""
        proc = self._run_check(extra_env={"GDK_DPI_SCALE": "2"})
        output = proc.stdout + proc.stderr
        if proc.returncode == _SKIP_RC:
            self.skipTest(output.strip() or "realized check skipped (no display)")
        self.assertEqual(proc.returncode, 0, f"realized check failed:\n{output}")
        self.assertIn("ALIGNMENT-REALIZED-OK", proc.stdout)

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


# The concurrent-starter probe (below) runs this in one child per starter.
# Each child claims a private display through the shared starter, reports
# the server PID and display it got, holds the server until the parent
# releases it, and then reports whether the server is STILL alive — the
# property the socket-only starter lost when a borrower outlived the
# winner that owned "its" display.
_PROBE_CHILD = r"""
import json
import sys

sys.path.insert(0, sys.argv[1])
from private_xvfb import _display_owner, start_private_xvfb, stop_private_xvfb

# A range of the probe's own: the realized checks draw on 99..90 and the
# pytest harness on 89..80, so a parallel run can never starve this probe.
proc, display = start_private_xvfb(range(69, 59, -1))
if proc is None:
    print(json.dumps({"failed": True}), flush=True)
    sys.exit(0)
number = int(display[1:])
print(
    json.dumps(
        {
            "pid": proc.pid,
            "display": display,
            "owns_lock": _display_owner(number) == proc.pid,
        }
    ),
    flush=True,
)
sys.stdin.readline()
print(json.dumps({"alive": proc.poll() is None}), flush=True)
stop_private_xvfb(proc)
"""


class TestPrivateXvfbStarter(unittest.TestCase):
    """The shared private-Xvfb starter hands out a display its caller owns
    even when several starters run at one instant."""

    _STARTERS = 5

    def test_concurrent_starters_each_own_a_live_server(self):
        """Five children call the starter at the same moment (the full-run
        collision between realized-check children). Every child must get a
        distinct display whose lock names its OWN Xvfb, and every server
        must still be alive after the parent releases all children at
        once — nobody adopted a foreign server that a sibling then
        terminated."""
        if not os.path.exists("/usr/bin/Xvfb"):
            self.skipTest("Xvfb not installed")
        env = dict(os.environ)
        env.pop("DISPLAY", None)
        children = [
            subprocess.Popen(
                [sys.executable, "-c", _PROBE_CHILD, os.path.dirname(os.path.abspath(__file__))],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                cwd=REPO_ROOT,
            )
            for _ in range(self._STARTERS)
        ]
        try:
            claims = [json.loads(child.stdout.readline()) for child in children]
            # One starter per display: with ten numbers and five starters
            # nobody may fail to get one.
            self.assertFalse(
                any(claim.get("failed") for claim in claims),
                f"a starter got no display: {claims}",
            )
            displays = [claim["display"] for claim in claims]
            self.assertEqual(
                len(set(displays)),
                len(displays),
                f"starters adopted one display: {claims}",
            )
            for claim in claims:
                self.assertTrue(
                    claim["owns_lock"],
                    f"display {claim['display']} is not locked by the starter's own server: "
                    f"{claim}",
                )
            # Release every child at once: each terminates its own server
            # and then reports whether it was alive just before.
            for child in children:
                child.stdin.write("\n")
                child.stdin.flush()
            verdicts = [json.loads(child.stdout.readline()) for child in children]
            for claim, verdict in zip(claims, verdicts):
                self.assertTrue(
                    verdict.get("alive"),
                    f"server {claim['pid']} on {claim['display']} died while its "
                    f"starter still held it (adopted display): {claims}",
                )
        finally:
            for child in children:
                with contextlib.suppress(Exception):
                    child.kill()
                    child.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
