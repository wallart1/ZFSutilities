"""Tests for input_channel.py — the prompt protocol's shared transport."""

import os
import re
import sys
import termios
import unittest
from unittest.mock import patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import input_hold
from input_channel import (
    ACK,
    ACK_REASON_UNANSWERED,
    REQ,
    LineAssembler,
    open_silent_pty,
    parse_marker,
)


class TestParseMarker(unittest.TestCase):
    """A marker line splits into its kind, request id, and text."""

    def test_request_carries_its_prompt(self):
        self.assertEqual(
            parse_marker("ZFSU-INPUT-REQ|inp-1-2-3|Proceed? (y/N): "),
            (REQ, "inp-1-2-3", "Proceed? (y/N): "),
        )

    def test_acknowledgement_without_a_reason(self):
        self.assertEqual(parse_marker("ZFSU-INPUT-ACK|inp-1-2-3"), (ACK, "inp-1-2-3", None))

    def test_acknowledgement_with_the_unanswered_reason(self):
        parsed = parse_marker(f"ZFSU-INPUT-ACK|inp-1-2-3|{ACK_REASON_UNANSWERED}")
        self.assertEqual(parsed, (ACK, "inp-1-2-3", "unanswered"))

    def test_text_may_contain_the_field_separator(self):
        parsed = parse_marker("ZFSU-INPUT-REQ|inp-1|Pick a|b|c: ")
        self.assertEqual(parsed, (REQ, "inp-1", "Pick a|b|c: "))

    def test_request_with_an_empty_prompt_field(self):
        self.assertEqual(parse_marker("ZFSU-INPUT-REQ|inp-1|"), (REQ, "inp-1", ""))

    def test_only_a_whole_line_is_a_marker(self):
        for line in (
            "INFO: ZFSU-INPUT-REQ|inp-1|x",
            " ZFSU-INPUT-REQ|inp-1|x",
            "zfsu-input-req|inp-1|x",
            "ZFSU-INPUT-REQ||x",
            "ZFSU-INPUT-REQ|",
            "ZFSU-INPUT-SET|inp-1|x",
            "INFO: sending tank/data@snap",
        ):
            with self.subTest(line=line):
                self.assertIsNone(parse_marker(line))


class TestReleaseReasonWord(unittest.TestCase):
    """One word for a question released unanswered, in bash and in Python."""

    def test_bash_helper_uses_the_shared_word(self):
        with open(os.path.join(REPO_ROOT, "bin", "bashinit"), encoding="utf-8") as source:
            # Regex: ^_input_hold_unanswered=(\S+)$
            # Purpose: Read the reason word straight from the bash helper's own
            #          assignment line, so the two helpers cannot drift apart.
            # Group 1: The word, e.g. "unanswered"
            # Example: "_input_hold_unanswered=unanswered" -> match; a line that
            #          only mentions the name -> no match (MULTILINE: ^ and $ are
            #          line ends)
            match = re.search(r"^_input_hold_unanswered=(\S+)$", source.read(), re.MULTILINE)
        self.assertIsNotNone(match, "bashinit no longer defines _input_hold_unanswered")
        self.assertEqual(match.group(1), ACK_REASON_UNANSWERED)

    def test_python_helper_uses_the_shared_word(self):
        self.assertEqual(input_hold.UNANSWERED, ACK_REASON_UNANSWERED)


class TestLineAssembler(unittest.TestCase):
    """Reads that end mid-line are joined before their lines are handed over."""

    def _lines(self, assembler, *chunks):
        lines = []
        for chunk in chunks:
            lines.extend(assembler.feed(chunk))
        return lines

    def test_every_line_terminator_ends_a_line(self):
        assembler = LineAssembler(lambda line: None)
        self.assertEqual(self._lines(assembler, b"a\r\nb\rc\nd"), ["a", "b", "c"])
        self.assertEqual(assembler.take_partial(), "d")

    def test_split_line_joins(self):
        assembler = LineAssembler(lambda line: None)
        self.assertEqual(self._lines(assembler, b"hel", b"lo\nwo", b"rld\n"), ["hello", "world"])
        self.assertIsNone(assembler.take_partial())

    def test_multibyte_character_split_across_reads(self):
        assembler = LineAssembler(lambda line: None)
        text = "café\n".encode()
        cut = text.index(b"\xc3") + 1
        self.assertEqual(self._lines(assembler, text[:cut], text[cut:]), ["café"])

    def test_undecodable_bytes_are_replaced(self):
        assembler = LineAssembler(lambda line: None)
        self.assertEqual(self._lines(assembler, b"\xffx\n"), ["\ufffdx"])

    def test_partial_waits_for_the_quiet_period(self):
        assembler = LineAssembler(lambda line: None)
        clock = [100.0]
        with patch("input_channel.time.monotonic", side_effect=lambda: clock[0]):
            self._lines(assembler, b"pv update")
            self.assertIsNone(assembler.take_partial(5))
            clock[0] += 4.9
            self.assertIsNone(assembler.take_partial(5))
            clock[0] += 0.2
            self.assertEqual(assembler.take_partial(5), "pv update")
        self.assertIsNone(assembler.take_partial(5))

    def test_nothing_held(self):
        assembler = LineAssembler(lambda line: None)
        self.assertIsNone(assembler.take_partial())
        self._lines(assembler, b"done\n")
        self.assertIsNone(assembler.take_partial())

    def test_handler_is_kept_for_the_consumer(self):
        """feed() returns lines; the consumer decides what calls the handler."""
        seen = []
        assembler = LineAssembler(seen.append)
        self.assertEqual(self._lines(assembler, b"one\ntwo\n"), ["one", "two"])
        self.assertEqual(seen, [])
        assembler.handler("flushed")
        self.assertEqual(seen, ["flushed"])


class TestOpenSilentPty(unittest.TestCase):
    """The job's terminal carries answers one way: launcher to job."""

    def test_pair_is_open_and_distinct(self):
        master_fd, slave_fd = open_silent_pty()
        self.addCleanup(os.close, master_fd)
        self.addCleanup(os.close, slave_fd)
        self.assertNotEqual(master_fd, slave_fd)
        os.fstat(master_fd)
        os.fstat(slave_fd)

    def test_echo_is_off(self):
        master_fd, slave_fd = open_silent_pty()
        self.addCleanup(os.close, master_fd)
        self.addCleanup(os.close, slave_fd)
        self.assertEqual(termios.tcgetattr(master_fd)[3] & termios.ECHO, 0)

    def test_what_the_launcher_writes_the_job_reads(self):
        master_fd, slave_fd = open_silent_pty()
        self.addCleanup(os.close, master_fd)
        self.addCleanup(os.close, slave_fd)
        os.set_blocking(slave_fd, False)
        os.set_blocking(master_fd, False)
        os.write(master_fd, b"S\n")
        self.assertEqual(os.read(slave_fd, 16), b"S\n")
        # Echo being off, the answer is not reflected into the job's output.
        with self.assertRaises(BlockingIOError):
            os.read(master_fd, 16)

    def test_failure_closes_both_ends(self):
        read_fd, write_fd = os.pipe()

        def _close(fd):
            try:
                os.close(fd)
            except OSError:
                pass

        self.addCleanup(_close, read_fd)
        self.addCleanup(_close, write_fd)
        with (
            patch("input_channel.pty.openpty", return_value=(read_fd, write_fd)) as mock_open,
            patch("input_channel.termios.tcgetattr", side_effect=OSError("not a terminal")),
            self.assertRaises(OSError),
        ):
            open_silent_pty()
        # The pair was closed by the failed attempt.
        for fd in (read_fd, write_fd):
            with self.assertRaises(OSError):
                os.fstat(fd)
        mock_open.assert_called_once()


if __name__ == "__main__":
    unittest.main()
