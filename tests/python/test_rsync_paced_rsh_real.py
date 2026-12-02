"""Real-rsync checks for the paced transport ``lib/rsync-paced-rsh`` (no mocks).

Every limited rsync step this host streams runs through
``lib/rsync-paced-rsh``, which splices the pacer (``lib/pace_stream.py``) into
both directions of rsync's transport.  The unit tests pin the command shapes;
this suite runs the real helper, the real pacer, and the real rsync binary to
pin the behaviors those shapes rely on:

* the pacer is a transparent relay — a few bytes at ``1K`` finish at once,
  where a pacer that read a full chunk before writing would stall the
  protocol handshake for good;
* the cap holds — a paced copy takes at least as long as its rate allows —
  and the copy is byte-identical;
* nothing outlives the rsync that started it;
* the command ``build_rsync_command`` builds runs end to end;
* the one shape left on rsync's own limiter, remote-to-remote, still sees
  its ``--bwlimit`` forwarded to the remote side.

Skips when rsync is not installed.  Nothing here touches the network or
anything outside a temporary directory: the "remote" side is the helper's
local transport, except in the forwarding check, where a no-op remote shell
exits before a single byte moves.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import command_builders

_TIMEOUT_SECONDS = 120
# How long the paused-receiver check holds its stopped rsync client.
_PAUSE_SECONDS = float(os.environ.get("ZFSU_TEST_PACED_PAUSE_SECONDS", "1.0"))
# A rate nothing else in a parallel test run is likely to pace at, so the
# leftover check finds this suite's pacers alone.
_MARK_RATE = "9876543"


def _rsync(args, timeout=_TIMEOUT_SECONDS):
    return subprocess.run(
        ["rsync", *args],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=timeout,
    )


class TestPacedRshReal(unittest.TestCase):
    def setUp(self):
        if shutil.which("rsync") is None:
            self.skipTest("rsync is not installed")
        helper = command_builders.paced_rsh_path()
        if helper is None:
            self.skipTest("lib/rsync-paced-rsh is not installed beside python/")
        self.helper = helper
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = os.path.join(tmp.name, "src")
        self.dst = os.path.join(tmp.name, "dst")
        os.mkdir(self.src)
        os.mkdir(self.dst)

    def _write(self, name, size):
        path = os.path.join(self.src, name)
        with open(path, "wb") as fh:
            fh.write(os.urandom(size))
        return path

    def _local_rsh(self, rate):
        return f"--rsh={self.helper} --local {rate}"

    def _paced_pacers(self):
        out = subprocess.run(
            ["pgrep", "-f", f"pace_stream[.]py {_MARK_RATE}"],
            capture_output=True,
            text=True,
            check=False,
        )
        return [line for line in out.stdout.split() if line]

    def test_tiny_copy_finishes_at_once(self):
        # Three bytes at 1K: the handshake itself must pass through the
        # pacers. A pacer that waited for a full 64 KiB chunk would hold it
        # until rsync gave up (the timeout below), which is rc 124.
        path = self._write("three", 3)
        started = time.monotonic()
        result = _rsync(["-a", self._local_rsh("1K"), path, f"localhost:{self.dst}/"], timeout=30)
        elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(elapsed, 15.0, "the protocol handshake was held back")
        with open(path, "rb") as src_fh, open(os.path.join(self.dst, "three"), "rb") as dst_fh:
            self.assertEqual(dst_fh.read(), src_fh.read())

    def test_paced_copy_meets_its_cap_and_stays_identical(self):
        # 256 KiB at 100K: the first 64 KiB chunk goes out at once, the
        # remaining 192 KiB take 1.875 s at 102400 bytes/s.
        path = self._write("payload", 256 * 1024)
        started = time.monotonic()
        result = _rsync(["-a", self._local_rsh("100K"), path, f"localhost:{self.dst}/"])
        elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(elapsed, 1.6, "the copy ran faster than its cap allows")
        with open(path, "rb") as src_fh, open(os.path.join(self.dst, "payload"), "rb") as dst_fh:
            self.assertEqual(dst_fh.read(), src_fh.read())

    def test_nothing_outlives_the_rsync_that_started_it(self):
        path = self._write("marked", 64 * 1024)
        result = _rsync(["-a", self._local_rsh(_MARK_RATE), path, f"localhost:{self.dst}/"])
        self.assertEqual(result.returncode, 0, result.stderr)
        deadline = time.monotonic() + 5.0
        while self._paced_pacers() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(self._paced_pacers(), [])

    def test_a_paused_receiver_does_not_break_the_transport(self):
        # rsync hands its remote shell a NON-BLOCKING stdout (its own comment:
        # "ssh relies on stdout being non-blocking"), and the stdout-side
        # pacer inherits it. A receiver that stops reading mid-file — busy
        # with the filesystem, the way a /home full of live browser cache
        # keeps it — fills the socket, and the pacer's next write would
        # block. It must wait, not die. (2026-12-01: it died, and two
        # production /home pulls went with it.)
        import signal

        # The pull shape: the remote side sends, this host receives. (A push
        # paces the other direction, whose pacer writes a blocking pipe.)
        path = self._write("paused", 48 * 1024 * 1024)
        dest_file = os.path.join(self.dst, "paused")
        proc = subprocess.Popen(
            ["rsync", "-a", self._local_rsh("32M"), f"localhost:{path}", f"{self.dst}/"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        try:
            # rsync writes under a temporary name and renames at the end, so
            # progress shows as bytes under the destination directory, not
            # as the final file.
            def bytes_landed():
                try:
                    return any(entry.stat().st_size > 0 for entry in os.scandir(self.dst))
                except OSError:
                    return False

            deadline = time.monotonic() + 30.0
            while not bytes_landed():
                if proc.poll() is not None or time.monotonic() > deadline:
                    self.fail("the copy never started: " + proc.communicate(timeout=10)[1])
                time.sleep(0.005)
            os.kill(proc.pid, signal.SIGSTOP)
            # The stopped receiver stops draining; at 32M the socket and the
            # pipe between the sender and it fill within milliseconds. The
            # hold leaves the pacer waiting on the would-block long enough
            # to be seen.
            time.sleep(_PAUSE_SECONDS)
        finally:
            if proc.poll() is None:
                os.kill(proc.pid, signal.SIGCONT)
        out, err = proc.communicate(timeout=_TIMEOUT_SECONDS)
        self.assertEqual(proc.returncode, 0, out + err)
        with open(path, "rb") as src_fh, open(dest_file, "rb") as dst_fh:
            self.assertEqual(dst_fh.read(), src_fh.read())

    def test_built_command_runs_end_to_end(self):
        # The command build_rsync_command builds for a local copy — helper
        # path, --local transport, localhost destination, --whole-file —
        # is runnable as is.
        path = self._write("built", 96 * 1024)
        # Source spelled with its trailing slash: the directory's contents
        # land in the destination, as the backup's local pull steps do.
        step = command_builders.build_rsync_command(self.src + os.sep, self.dst, rate_limit="400K")
        result = subprocess.run(
            step.command,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=_TIMEOUT_SECONDS,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(path, "rb") as src_fh, open(os.path.join(self.dst, "built"), "rb") as dst_fh:
            self.assertEqual(dst_fh.read(), src_fh.read())

    def test_bwlimit_is_still_forwarded_for_the_remote_to_remote_shape(self):
        # The shape rsync-paced-rsh cannot reach keeps rsync's own limiter;
        # -vvv makes rsync print the server command line it would run, and
        # the no-op remote shell (--rsh=true) exits before any transfer.
        argument = command_builders.rsync_bwlimit("100M")
        self.assertEqual(argument, "--bwlimit=102400K")
        path = self._write("probe", 16)
        proc = _rsync(
            ["-ravvv", argument, "--rsh=true", path, "localhost:/nowhere/probe"],
        )
        lines = (proc.stdout + proc.stderr).splitlines()
        opened = [line for line in lines if "opening connection using:" in line]
        if not opened:
            self.skipTest("this rsync does not print the server command line")
        self.assertEqual(len(opened), 1, proc.stdout + proc.stderr)
        # Re-serialized as a whole KiB/s count on the remote command line
        # (100M = 102400 KiB/s), which the remote rsync reads as KiB/s.
        self.assertIn(" --bwlimit=102400 ", opened[0])


if __name__ == "__main__":
    unittest.main()
