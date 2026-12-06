"""Tests for profile_run.py — the GUI's supervisor for a Run Now child."""

import os
import sys
import unittest
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from profile_run import ProfileRun


class _Recorder:
    """The three callbacks a ProfileRun is given, captured in lists."""

    def __init__(self):
        self.lines = []
        self.events = []
        self.logs = []

    def on_line(self, line):
        self.lines.append(line)

    def input_event(self, run, kind, uuid, text):
        self.events.append((kind, uuid, text))

    def log(self, msg):
        self.logs.append(msg)


def _live_process():
    process = MagicMock()
    process.poll.return_value = None
    return process


def _run(process=None, master_fd=None, prefix=None):
    rec = _Recorder()
    run = ProfileRun(
        "nightly",
        _live_process() if process is None else process,
        master_fd,
        on_line=rec.on_line,
        input_event=rec.input_event,
        log_func=rec.log,
        prefix=prefix,
    )
    return run, rec


@contextmanager
def _pipe_master():
    """A write-only stand-in for the terminal's master end."""
    read_fd, write_fd = os.pipe()
    try:
        yield write_fd, read_fd
    finally:
        for fd in (read_fd, write_fd):
            try:
                os.close(fd)
            except OSError:
                pass


STDOUT = 10
STDERR = 11


class TestOutputRelay(unittest.TestCase):
    """Output streams are reassembled into lines; markers leave the stream."""

    def _feed(self, run, fd, *chunks):
        """Answer successive reads on *fd* with *chunks*; return the last verdict."""
        verdict = None
        for chunk in chunks:
            with patch("profile_run.os.read", return_value=chunk):
                verdict = run.read_output(fd, True)
        return verdict

    def test_whole_lines_relay_in_order(self):
        run, rec = _run()
        kept = self._feed(run, STDOUT, b"INFO: start\n\nWARN: slow\r\n")
        self.assertTrue(kept)
        self.assertEqual(rec.lines, ["INFO: start", "WARN: slow"])

    def test_line_split_across_reads_relays_once(self):
        run, rec = _run()
        self._feed(run, STDOUT, b"INFO: sen")
        self.assertEqual(rec.lines, [])
        self._feed(run, STDOUT, b"ding\n")
        self.assertEqual(rec.lines, ["INFO: sending"])

    def test_marker_split_across_reads_parses_once(self):
        run, rec = _run()
        self._feed(run, STDERR, b"ZFSU-INPUT-REQ|u1|Choi", b"ce [W/S/A/F]: \n")
        # The prompt reaches the GUI trimmed, as a tab job's prompt does.
        self.assertEqual(rec.events, [("req", "u1", "Choice [W/S/A/F]:")])
        self.assertEqual(rec.lines, [])

    def test_markers_become_input_events_not_log_lines(self):
        run, rec = _run()
        self._feed(
            run,
            STDERR,
            b"ZFSU-INPUT-REQ|u1|Proceed? (y/N): \n"
            b"INFO: plain output\n"
            b"ZFSU-INPUT-ACK|u2|unanswered\n"
            b"ZFSU-INPUT-ACK|u1\n",
        )
        self.assertEqual(
            rec.events,
            [
                ("req", "u1", "Proceed? (y/N):"),
                ("ack", "u2", "unanswered"),
                ("ack", "u1", None),
            ],
        )
        self.assertEqual(rec.lines, ["INFO: plain output"])

    def test_prompt_may_contain_the_field_separator(self):
        run, rec = _run()
        self._feed(run, STDERR, b"ZFSU-INPUT-REQ|u1|Pick a|b|c: \n")
        self.assertEqual(rec.events, [("req", "u1", "Pick a|b|c:")])

    def test_multibyte_character_split_across_reads(self):
        run, rec = _run()
        text = "INFO: sending café\n".encode()
        cut = text.index(b"\xc3") + 1
        self._feed(run, STDOUT, text[:cut], text[cut:])
        self.assertEqual(rec.lines, ["INFO: sending café"])

    def test_streams_are_reassembled_separately(self):
        run, rec = _run()
        self._feed(run, STDOUT, b"INFO: out par")
        self._feed(run, STDERR, b"WARN: err\n")
        self.assertEqual(rec.lines, ["WARN: err"])
        self._feed(run, STDOUT, b"tial\n")
        self.assertEqual(rec.lines, ["WARN: err", "INFO: out partial"])

    def test_trailing_fragment_relayed_at_stream_end(self):
        run, rec = _run()
        self.assertTrue(self._feed(run, STDOUT, b"INFO: last line"))
        self.assertEqual(rec.lines, [])
        self.assertFalse(run.read_output(STDOUT, False))
        self.assertEqual(rec.lines, ["INFO: last line"])
        # The stream is gone: nothing is held for it any more.
        self.assertFalse(run.read_output(STDOUT, False))
        self.assertEqual(rec.lines, ["INFO: last line"])

    def test_stream_end_without_fragment(self):
        run, rec = _run()
        self.assertFalse(run.read_output(STDOUT, False))
        self.assertEqual(rec.lines, [])

    def test_ended_stream_stops_watching(self):
        run, rec = _run()
        self._feed(run, STDOUT, b"INFO: start\n")
        self.assertFalse(self._feed(run, STDOUT, b""))
        with patch("profile_run.os.read", side_effect=OSError("stream closed")):
            self.assertFalse(run.read_output(STDOUT, True))
        self.assertEqual(rec.lines, ["INFO: start"])


class TestAnswerChannel(unittest.TestCase):
    """Answers are written to the child's terminal as whole lines."""

    def test_send_input_writes_one_line(self):
        with _pipe_master() as (master_fd, read_fd):
            run, _ = _run(master_fd=master_fd)
            run.send_input("S")
            self.assertEqual(os.read(read_fd, 64), b"S\n")

    def test_send_input_after_the_child_closed_its_end(self):
        with _pipe_master() as (master_fd, read_fd):
            os.close(read_fd)
            run, _ = _run(master_fd=master_fd)
            run.send_input("S")
            run.finish()

    def test_send_input_without_a_terminal(self):
        run, _ = _run(master_fd=None)
        run.send_input("S")

    def test_step_active_while_the_child_is_alive(self):
        process = _live_process()
        run, _ = _run(process=process)
        self.assertTrue(run.step_active)
        process.poll.return_value = 0
        self.assertFalse(run.step_active)

    def test_step_active_ends_with_the_run(self):
        run, _ = _run()
        run.running = False
        self.assertFalse(run.step_active)

    def test_log_input_carries_the_prefix(self):
        run, rec = _run()
        run.log_input("VERB: > 1 S")
        self.assertEqual(rec.logs, ["[nightly] VERB: > 1 S"])

    def test_prefix_may_be_given(self):
        run, rec = _run(prefix="[custom] ")
        run.log_input("VERB: > 1 S")
        self.assertEqual(rec.logs, ["[custom] VERB: > 1 S"])


class TestFinish(unittest.TestCase):
    """Finish closes the terminal once and withdraws what is still held."""

    def test_finish_closes_terminal_and_withdraws_holds(self):
        with _pipe_master() as (master_fd, _):
            run, rec = _run(master_fd=master_fd)
            run.finish()
            self.assertFalse(run.running)
            with self.assertRaises(OSError):
                os.fstat(master_fd)
            self.assertEqual(rec.events, [("clear", None, None)])

    def test_finish_announces_once(self):
        run, rec = _run()
        run.finish()
        run.finish()
        self.assertEqual(rec.events, [("clear", None, None)])

    def test_finish_drops_an_unterminated_fragment(self):
        run, rec = _run()
        with patch("profile_run.os.read", return_value=b"INFO: par"):
            run.read_output(STDOUT, True)
        run.finish()
        self.assertFalse(run.read_output(STDOUT, False))
        self.assertEqual(rec.lines, [])

    def test_finish_without_a_terminal(self):
        run, rec = _run(master_fd=None)
        run.finish()
        self.assertEqual(rec.events, [("clear", None, None)])


if __name__ == "__main__":
    unittest.main()
