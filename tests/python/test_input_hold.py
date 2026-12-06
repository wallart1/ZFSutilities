"""Tests for input_hold.py — the python input-hold prompt helpers."""

import io
import os
import pty
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import input_channel
import input_hold as ih

# The protocol's env, with a short bound on held questions: a test that
# forgets to write an answer then fails after five seconds instead of
# waiting forever.
HOLD_ENV = {"ZFSUTILITIES_INPUT_HOLD": "Y", "ZFSUTILITIES_INPUT_HOLD_TIMEOUT": "5"}


class _StderrCapture(io.StringIO):
    """StringIO that tolerates writes after close during teardown."""

    def write(self, s):
        return 0 if self.closed else super().write(s)


class _Channel:
    """A stand-in for sys.stdin whose file descriptor is a real pipe.

    *data* is what the launcher already wrote. The pipe's write end stays
    open unless *closed* is set, so an empty open pipe is a live channel
    that has not answered yet, and a closed one is a channel that is gone.
    """

    def __init__(self, data=b"", closed=False):
        self.read_fd, self.write_fd = os.pipe()
        if data:
            os.write(self.write_fd, data)
        if closed:
            os.close(self.write_fd)
            self.write_fd = None

    def stdin(self):
        return SimpleNamespace(fileno=lambda: self.read_fd)

    def close(self):
        for fd in (self.read_fd, self.write_fd):
            if fd is not None:
                os.close(fd)


@contextmanager
def marker_path():
    """Yield the path of an unattended marker that does not exist yet."""
    with tempfile.TemporaryDirectory() as tmp:
        yield os.path.join(tmp, "run.unattended")


def abort_code(call):
    """Run *call* and return the SystemExit code it must raise."""
    with unittest.TestCase().assertRaises(SystemExit) as raised:
        call()
    return raised.exception.code


class _Base(unittest.TestCase):
    def setUp(self):
        self.stderr = _StderrCapture()
        self.addCleanup(self.stderr.close)
        # Bytes left over from an earlier test's channel belong to nothing.
        ih._pending.clear()

    def with_channel(self, env, data, call, closed=False):
        """Run *call* with stdin a pipe holding *data* and the given env."""
        channel = _Channel(data, closed=closed)
        self.addCleanup(channel.close)
        with patch.dict(os.environ, env, clear=True), patch("sys.stdin", channel.stdin()):
            with patch("sys.stderr", self.stderr):
                return call()

    def with_terminal(self, answers, call):
        """Run *call* outside the protocol, feeding *answers* to input()."""
        inputs = iter(answers)
        with patch.dict(os.environ, {}, clear=True), patch("sys.stderr", self.stderr):
            with patch("builtins.input", side_effect=lambda _prompt="": next(inputs)):
                return call()


class TestHoldActive(unittest.TestCase):
    """The protocol is armed only by the GUI runner's env var."""

    def test_active_when_env_set(self):
        with patch.dict(os.environ, {"ZFSUTILITIES_INPUT_HOLD": "Y"}):
            self.assertTrue(ih.hold_active())

    def test_inactive_without_env(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(ih.hold_active())


class TestHoldTimeout(unittest.TestCase):
    """The bound comes from the environment; anything but a positive whole
    number leaves a held question waiting."""

    def test_hold_timeout_env_parsing(self):
        cases = [("30", 30), ("0", 0), ("-5", 0), ("soon", 0), (None, 0)]
        for raw, expected in cases:
            with self.subTest(raw=raw), patch.dict(os.environ):
                os.environ.pop("ZFSUTILITIES_INPUT_HOLD_TIMEOUT", None)
                if raw is not None:
                    os.environ["ZFSUTILITIES_INPUT_HOLD_TIMEOUT"] = raw
                self.assertEqual(ih._hold_timeout(), expected)


class TestAskYn(_Base):
    """ask_yn emits REQ/ACK markers under the protocol and stays silent otherwise."""

    @staticmethod
    def ask():
        return ih.ask_yn("Proceed with test?")

    def test_hold_mode_yes(self):
        result = self.with_channel(HOLD_ENV, b"y\n", self.ask)
        stderr = self.stderr.getvalue()
        self.assertTrue(result)
        self.assertEqual(stderr.count("ZFSU-INPUT-REQ|"), 1)
        self.assertEqual(stderr.count("ZFSU-INPUT-ACK|"), 1)
        self.assertIn("Proceed with test? [y/N]: ", stderr)
        # REQ and ACK share one uuid: the hold keeps its action number.
        req_id = stderr.split("|")[1]
        ack_id = stderr.split("ZFSU-INPUT-ACK|")[1].split("|")[0].strip()
        self.assertEqual(req_id, ack_id)
        # An answered question releases without a reason.
        self.assertNotIn("|unanswered", stderr)

    def test_hold_mode_invalid_then_no_reuses_uuid(self):
        result = self.with_channel(HOLD_ENV, b"x\nn\n", self.ask)
        stderr = self.stderr.getvalue()
        self.assertFalse(result)
        self.assertEqual(stderr.count("ZFSU-INPUT-REQ|"), 2)
        self.assertEqual(stderr.count("ZFSU-INPUT-ACK|"), 1)
        self.assertIn("Please answer y or n.", stderr)
        ids = {
            line.split("|", 2)[1]
            for line in stderr.splitlines()
            if line.startswith("ZFSU-INPUT-REQ|")
        }
        self.assertEqual(len(ids), 1)

    def test_terminal_mode_emits_no_markers(self):
        result = self.with_terminal(["y"], self.ask)
        self.assertTrue(result)
        self.assertEqual(self.stderr.getvalue(), "")

    def test_default_on_empty_answer(self):
        result = self.with_channel(HOLD_ENV, b"\n", self.ask)
        self.assertIs(result, False)  # default N

    def test_unanswered_question_takes_the_default_and_says_so(self):
        """A question that runs out of time is answered by the default."""
        with marker_path() as marker:
            env = {**HOLD_ENV, "ZFSUTILITIES_UNATTENDED_MARKER": marker}
            with patch("input_hold._hold_timeout", return_value=0.2):
                result = self.with_channel(env, b"", self.ask)
                self.assertTrue(os.path.exists(marker))
        self.assertIs(result, False)
        stderr = self.stderr.getvalue()
        self.assertIn("ZFSU-INPUT-ACK|", stderr)
        self.assertIn("|unanswered", stderr)
        self.assertIn("WARN: No answer within 0.2s; continuing unattended", stderr)

    def test_unattended_run_asks_nothing(self):
        """Once the run is marked unattended, the default answers at once."""
        with marker_path() as marker:
            Path(marker).touch()
            env = {**HOLD_ENV, "ZFSUTILITIES_UNATTENDED_MARKER": marker}
            self.assertIs(self.with_channel(env, b"", self.ask), False)
            result = self.with_channel(env, b"", lambda: ih.ask_yn("Go?", default=True))
            self.assertIs(result, True)
        self.assertEqual(self.stderr.getvalue(), "")

    def test_closed_channel_ends_the_job(self):
        """End of file on a held read aborts instead of taking the default."""
        code = self.with_channel(
            HOLD_ENV,
            b"",
            lambda: abort_code(lambda: ih.ask_yn("Proceed?", default=True)),
            closed=True,
        )
        self.assertEqual(code, ih._CHANNEL_CLOSED_RC)
        stderr = self.stderr.getvalue()
        self.assertIn("FATAL: Input channel closed at a prompt; aborting", stderr)
        self.assertNotIn("ZFSU-INPUT-ACK|", stderr)


class TestAskLine(_Base):
    """ask_line returns the answer verbatim with REQ/ACK around the read."""

    @staticmethod
    def ask():
        return ih.ask_line("Enter path:")

    def test_hold_mode_returns_answer_with_markers(self):
        got = self.with_channel(HOLD_ENV, b"/tank/key\n", self.ask)
        self.assertEqual(got, "/tank/key")
        stderr = self.stderr.getvalue()
        self.assertIn("ZFSU-INPUT-REQ|", stderr)
        self.assertIn("ZFSU-INPUT-ACK|", stderr)
        self.assertIn("Enter path:", stderr)

    def test_hold_mode_empty_answer_allowed(self):
        got = self.with_channel(HOLD_ENV, b"\n", self.ask)
        self.assertEqual(got, "")
        self.assertEqual(self.stderr.getvalue().count("ZFSU-INPUT-ACK|"), 1)

    def test_terminal_mode_no_markers(self):
        got = self.with_terminal(["/tank/key"], self.ask)
        self.assertEqual(got, "/tank/key")
        self.assertEqual(self.stderr.getvalue(), "")

    def test_uuids_differ_between_calls(self):
        def two():
            ih.ask_line("A?")
            ih.ask_line("B?")

        self.with_channel(HOLD_ENV, b"x\ny\n", two)
        ids = {
            line.split("|", 2)[1]
            for line in self.stderr.getvalue().splitlines()
            if line.startswith("ZFSU-INPUT-REQ|")
        }
        self.assertEqual(len(ids), 2)

    def test_unanswered_question_is_released_as_unanswered(self):
        """A question that runs out of time has the unanswered status."""

        def expect_eof():
            with self.assertRaises(EOFError):
                ih.ask_line("Press enter to continue.")

        with marker_path() as marker:
            env = {**HOLD_ENV, "ZFSUTILITIES_UNATTENDED_MARKER": marker}
            with patch("input_hold._hold_timeout", return_value=0.2):
                self.with_channel(env, b"", expect_eof)
                self.assertTrue(os.path.exists(marker))
        self.assertIn("|unanswered", self.stderr.getvalue())

    def test_unattended_run_asks_nothing(self):
        def expect_eof():
            with self.assertRaises(EOFError):
                ih.ask_line("Press enter to continue.")

        with marker_path() as marker:
            Path(marker).touch()
            env = {**HOLD_ENV, "ZFSUTILITIES_UNATTENDED_MARKER": marker}
            self.with_channel(env, b"", expect_eof)
        self.assertEqual(self.stderr.getvalue(), "")

    def test_closed_channel_ends_the_job(self):
        def expect_abort():
            with self.assertRaises(SystemExit) as raised:
                ih.ask_line("Choice [W/R/S/A/F]: ")
            return raised.exception.code

        code = self.with_channel(HOLD_ENV, b"", expect_abort, closed=True)
        self.assertEqual(code, ih._CHANNEL_CLOSED_RC)
        self.assertIn("FATAL: Input channel closed at a prompt", self.stderr.getvalue())


class TestClosedTerminal(unittest.TestCase):
    """The channel the GUI owns is a terminal; a closed one fails the read."""

    def test_terminal_whose_launcher_end_is_closed_ends_the_job(self):
        master_fd, slave_fd = pty.openpty()
        os.close(master_fd)  # the launcher is gone
        stderr = _StderrCapture()
        try:
            with (
                patch.dict(os.environ, HOLD_ENV, clear=True),
                patch("sys.stdin", SimpleNamespace(fileno=lambda: slave_fd)),
                patch("sys.stderr", stderr),
            ):
                code = abort_code(lambda: ih.ask_line("Choice: "))
            captured = stderr.getvalue()
        finally:
            os.close(slave_fd)
            stderr.close()
        self.assertEqual(code, ih._CHANNEL_CLOSED_RC)
        self.assertIn("FATAL: Input channel closed at a prompt", captured)


class TestTypedEndOfFile(unittest.TestCase):
    """An end-of-file typed on a live terminal is an empty answer, not a
    closed channel; the job goes on."""

    def _ask_after(self, typed):
        """Run ask_line on a live terminal after *typed* bytes; close all."""
        master_fd, slave_fd = pty.openpty()
        stderr = _StderrCapture()
        ih._pending.clear()
        try:
            with (
                patch.dict(os.environ, HOLD_ENV, clear=True),
                patch("sys.stdin", SimpleNamespace(fileno=lambda: slave_fd)),
                patch("sys.stderr", stderr),
            ):
                os.write(master_fd, typed)
                answer = ih.ask_line("Choice: ")
        finally:
            os.close(master_fd)
            os.close(slave_fd)
            ih._pending.clear()
        return answer, stderr.getvalue()

    def test_end_of_file_alone_is_an_empty_answer(self):
        answer, stderr = self._ask_after(b"\x04")
        self.assertEqual(answer, "")
        self.assertIn("ZFSU-INPUT-ACK|", stderr)
        self.assertNotIn("FATAL", stderr)

    def test_line_typed_right_after_end_of_file_is_the_answer(self):
        answer, stderr = self._ask_after(b"\x04skip\n")
        self.assertEqual(answer, "skip")
        self.assertNotIn("FATAL", stderr)


class TestMarkersParseWithTheSharedRegex(unittest.TestCase):
    """The helpers' markers parse with the one regex every launcher uses."""

    def test_ack_reason_rides_the_third_field(self):
        stderr = _StderrCapture()
        with patch.dict(os.environ, HOLD_ENV, clear=True), patch("sys.stderr", stderr):
            ih._emit_req("id-1", "Q: ")
            ih._emit_ack("id-1", ih.UNANSWERED)
            ih._emit_ack("id-2")
        lines = stderr.getvalue().splitlines()
        self.assertEqual(
            [input_channel.parse_marker(line) for line in lines],
            [("req", "id-1", "Q: "), ("ack", "id-1", "unanswered"), ("ack", "id-2", None)],
        )


if __name__ == "__main__":
    unittest.main()
