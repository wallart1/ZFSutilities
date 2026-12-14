"""Tests for logging_config.py — message levels, GUI sink, and session log env."""

import io
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from logging_config import (
    DEFAULT_MAX_SESSION_LOG_BYTES,
    DEFAULT_SESSION_LOG_START_BYTES,
    DEFAULT_SESSION_LOG_TAIL_BYTES,
    MSG_LEVELS,
    NONE_LEVEL,
    format_log_line_short,
    format_log_text_short,
    get_log_hostname,
    get_log_sink,
    log_msg,
    parse_msg_level,
    restore_session_log,
    session_log_context,
    set_log_sink,
    set_session_log,
    truncate_session_log,
    viewer_should_show,
)


class TestSessionLogHelpers(unittest.TestCase):
    """set_session_log / restore_session_log manage environment variables."""

    def setUp(self):
        for key in ("ZFSUTILITIES_LOG_FILE", "ZFSUTILITIES_LOG_INHERIT"):
            if key in os.environ:
                del os.environ[key]

    def tearDown(self):
        for key in ("ZFSUTILITIES_LOG_FILE", "ZFSUTILITIES_LOG_INHERIT"):
            if key in os.environ:
                del os.environ[key]

    def test_set_session_log_sets_both_vars(self):
        previous = set_session_log("/tmp/session.log")
        self.assertEqual(previous, (None, None))
        self.assertEqual(os.environ["ZFSUTILITIES_LOG_FILE"], "/tmp/session.log")
        self.assertEqual(os.environ["ZFSUTILITIES_LOG_INHERIT"], "Y")

    def test_restore_session_log_unsets_when_previously_unset(self):
        set_session_log("/tmp/session.log")
        restore_session_log((None, None))
        self.assertNotIn("ZFSUTILITIES_LOG_FILE", os.environ)
        self.assertNotIn("ZFSUTILITIES_LOG_INHERIT", os.environ)

    def test_restore_session_log_preserves_previous_values(self):
        os.environ["ZFSUTILITIES_LOG_FILE"] = "/tmp/old.log"
        os.environ["ZFSUTILITIES_LOG_INHERIT"] = "N"
        previous = set_session_log("/tmp/new.log")
        self.assertEqual(previous, ("/tmp/old.log", "N"))
        restore_session_log(previous)
        self.assertEqual(os.environ["ZFSUTILITIES_LOG_FILE"], "/tmp/old.log")
        self.assertEqual(os.environ["ZFSUTILITIES_LOG_INHERIT"], "N")

    def test_session_log_context_restores_on_success(self):
        os.environ["ZFSUTILITIES_LOG_FILE"] = "/tmp/prior.log"
        with session_log_context("/tmp/inner.log"):
            self.assertEqual(os.environ["ZFSUTILITIES_LOG_FILE"], "/tmp/inner.log")
            self.assertEqual(os.environ["ZFSUTILITIES_LOG_INHERIT"], "Y")
        self.assertEqual(os.environ["ZFSUTILITIES_LOG_FILE"], "/tmp/prior.log")
        self.assertNotIn("ZFSUTILITIES_LOG_INHERIT", os.environ)

    def test_session_log_context_restores_on_exception(self):
        previous = "/tmp/prior.log"
        os.environ["ZFSUTILITIES_LOG_FILE"] = previous
        with self.assertRaises(RuntimeError):
            with session_log_context("/tmp/inner.log"):
                self.assertEqual(os.environ["ZFSUTILITIES_LOG_FILE"], "/tmp/inner.log")
                raise RuntimeError("boom")
        self.assertEqual(os.environ["ZFSUTILITIES_LOG_FILE"], previous)


class _DeadStderr(io.StringIO):
    """A stderr whose reader is gone: every write fails as on a closed pipe."""

    def write(self, text):
        raise BrokenPipeError(32, "Broken pipe")


class TestLogMsg(unittest.TestCase):
    """log_msg routes to sink, stderr, and file without priority filtering."""

    def setUp(self):
        # A GUI-suite test in the same xdist worker may have called
        # create_info_panel, whose set_log_sink lands on this same shared
        # logging_config module and silently diverts every stderr assertion
        # below (found live as a with-soak interleave flake); the class
        # asserts sink routing, so it controls the sink on entry too.
        set_log_sink(None)

    def tearDown(self):
        set_log_sink(None)
        os.environ.pop("ZFSUTILITIES_LOG_FILE", None)
        os.environ.pop("ZFSUTILITIES_LOG_INHERIT", None)
        os.environ.pop("msg_level", None)
        os.environ.pop("ZFSUTILITIES_MSG_LEVEL", None)

    def test_log_msg_emits_to_sink(self):
        sink = MagicMock()
        set_log_sink(sink)
        log_msg("INFO: hello world")
        self.assertTrue(any("hello world" in m for m in sink.call_args[0]))

    def test_log_msg_delivers_all_levels_to_sink(self):
        sink = MagicMock()
        set_log_sink(sink)
        os.environ["msg_level"] = "WARN"
        log_msg("INFO: hidden before, visible now")
        log_msg("WARN: visible")
        messages = [call[0][0] for call in sink.call_args_list]
        self.assertTrue(any("hidden before" in m for m in messages))
        self.assertTrue(any("visible" in m for m in messages))

    def test_log_msg_writes_to_file(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
        try:
            os.environ["ZFSUTILITIES_LOG_FILE"] = path
            log_msg("INFO: should appear")
            with open(path) as fh:
                content = fh.read()
            self.assertIn("should appear", content)
            self.assertIn("logging_config.py:", content)
            self.assertIn(f"[{get_log_hostname()}]", content)
        finally:
            os.unlink(path)

    def test_log_msg_session_line_grammar(self):
        """Stored lines are '{ts} [{host}]  {file}:{line}: {msg}'."""
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
        try:
            os.environ["ZFSUTILITIES_LOG_FILE"] = path
            log_msg("INFO: grammar check")
            with open(path) as fh:
                content = fh.read()
            self.assertRegex(
                content,
                r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} "
                r"\[\S+\]  \S*test_logging_config\.py:\d+: INFO: grammar check\n$",
            )
        finally:
            os.unlink(path)

    def test_log_msg_writes_all_levels_to_file(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
        try:
            os.environ["ZFSUTILITIES_LOG_FILE"] = path
            os.environ["msg_level"] = "WARN"
            log_msg("DEBUG: low")
            log_msg("INFO: mid")
            log_msg("WARN: high")
            with open(path) as fh:
                content = fh.read()
            self.assertIn("low", content)
            self.assertIn("mid", content)
            self.assertIn("high", content)
        finally:
            os.unlink(path)

    def test_log_msg_writes_to_file_when_inherit_set(self):
        """Python log_msg should write to file even when INHERIT is set."""
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
        try:
            os.environ["ZFSUTILITIES_LOG_FILE"] = path
            os.environ["ZFSUTILITIES_LOG_INHERIT"] = "Y"
            log_msg("INFO: should appear")
            with open(path) as fh:
                content = fh.read()
            self.assertIn("should appear", content)
        finally:
            os.unlink(path)

    def test_log_msg_session_log_file_kwarg(self):
        """log_msg(session_log_file=...) overrides the env log target."""
        sink = MagicMock()
        set_log_sink(sink)
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as env_f:
            env_path = env_f.name
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as explicit_f:
            explicit_path = explicit_f.name
        try:
            os.environ["ZFSUTILITIES_LOG_FILE"] = env_path
            log_msg("INFO: runner-local message", session_log_file=explicit_path)
            self.assertTrue(
                any(
                    "runner-local message" in m
                    for m in [call[0][0] for call in sink.call_args_list]
                )
            )
            with open(explicit_path) as fh:
                self.assertIn("runner-local message", fh.read())
            with open(env_path) as fh:
                self.assertNotIn("runner-local message", fh.read())
        finally:
            os.unlink(env_path)
            os.unlink(explicit_path)

    def test_log_msg_uses_supplied_caller_location(self):
        """caller_file/caller_line override the inspect-based prefix."""
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
        try:
            log_msg(
                "INFO: remote message",
                session_log_file=path,
                caller_file="/other/module.py",
                caller_line=42,
            )
            with open(path) as fh:
                content = fh.read()
            self.assertIn("remote message", content)
            self.assertIn("/other/module.py:42:", content)
            self.assertIn(f"[{get_log_hostname()}]", content)
            self.assertNotIn("logging_config.py", content)
        finally:
            os.unlink(path)

    def test_log_msg_returns_full_message(self):
        result = log_msg("INFO: return value")
        self.assertIsNotNone(result)
        self.assertIn("return value", result)

    @patch("logging_config._stderr_is_terminal")
    @patch("sys.stderr", new_callable=io.StringIO)
    def test_log_msg_short_prefix_in_terminal(self, mock_stderr, mock_terminal):
        """On a terminal, log_msg omits the file:line prefix by default."""
        mock_stderr.isatty = lambda: True
        mock_terminal.return_value = True
        log_msg("INFO: terminal message")
        self.assertEqual(mock_stderr.getvalue().strip(), "INFO: terminal message")

    @patch("logging_config._stderr_is_terminal")
    @patch("sys.stderr", new_callable=io.StringIO)
    def test_log_msg_long_prefix_flag_in_terminal(self, mock_stderr, mock_terminal):
        """--long-prefix forces the file:line prefix on a terminal."""
        mock_stderr.isatty = lambda: True
        mock_terminal.return_value = True
        log_msg("--long-prefix", "INFO: long message")
        output = mock_stderr.getvalue().strip()
        self.assertIn("INFO: long message", output)
        self.assertIn(": INFO: long message", output)

    @patch("logging_config._stderr_is_terminal")
    @patch("sys.stderr", new_callable=io.StringIO)
    def test_log_msg_long_prefix_kwarg_in_terminal(self, mock_stderr, mock_terminal):
        """long_prefix=True forces the file:line prefix on a terminal."""
        mock_stderr.isatty = lambda: True
        mock_terminal.return_value = True
        log_msg("INFO: kwarg message", long_prefix=True)
        output = mock_stderr.getvalue().strip()
        self.assertIn("INFO: kwarg message", output)
        self.assertIn(": INFO: kwarg message", output)

    @patch("logging_config._stderr_is_terminal")
    @patch("sys.stderr", new_callable=io.StringIO)
    def test_log_msg_long_prefix_off_terminal(self, mock_stderr, mock_terminal):
        """Non-terminal output keeps the file:line prefix."""
        mock_stderr.isatty = lambda: False
        mock_terminal.return_value = False
        log_msg("INFO: piped message")
        output = mock_stderr.getvalue().strip()
        self.assertIn("INFO: piped message", output)
        self.assertIn(": INFO: piped message", output)

    @patch("logging_config._stderr_is_terminal")
    def test_log_msg_log_file_always_long_prefix(self, mock_terminal):
        """Session log files always keep the file:line prefix."""
        mock_terminal.return_value = True
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
        try:
            os.environ["ZFSUTILITIES_LOG_FILE"] = path
            log_msg("INFO: logged message")
            with open(path) as fh:
                content = fh.read()
            self.assertIn("INFO: logged message", content)
            self.assertIn(": INFO: logged message", content)
            self.assertIn(f"[{get_log_hostname()}]", content)
        finally:
            os.unlink(path)

    def test_log_msg_gui_sink_always_long_prefix(self):
        """GUI sink output always keeps the file:line prefix."""
        sink = MagicMock()
        set_log_sink(sink)
        log_msg("INFO: gui message")
        output = sink.call_args[0][0]
        self.assertIn("INFO: gui message", output)
        self.assertIn(": INFO: gui message", output)

    @patch("logging_config._stderr_is_terminal")
    @patch("sys.stderr", new_callable=io.StringIO)
    def test_msg_level_gate_hides_below_gate_on_stderr(self, mock_stderr, mock_terminal):
        """ZFSUTILITIES_MSG_LEVEL=WARN hides lower levels on stderr only."""
        mock_terminal.return_value = False
        os.environ["ZFSUTILITIES_MSG_LEVEL"] = "WARN"
        log_msg("DEBUG: d")
        log_msg("VERB: v")
        log_msg("INFO: i")
        log_msg("WARN: w")
        log_msg("FATAL: f")
        log_msg("unlabelled")
        output = mock_stderr.getvalue()
        self.assertIn("WARN: w", output)
        self.assertIn("FATAL: f", output)
        self.assertIn("unlabelled", output)
        for hidden in ("DEBUG: d", "VERB: v", "INFO: i"):
            self.assertNotIn(hidden, output)

    @patch("logging_config._stderr_is_terminal")
    @patch("sys.stderr", new_callable=io.StringIO)
    def test_msg_level_gate_invalid_value_gates_nothing(self, mock_stderr, mock_terminal):
        """An unrecognized gate value leaves emission unchanged."""
        mock_terminal.return_value = False
        os.environ["ZFSUTILITIES_MSG_LEVEL"] = "BOGUS"
        log_msg("INFO: i")
        self.assertIn("INFO: i", mock_stderr.getvalue())

    @patch("logging_config._stderr_is_terminal")
    def test_msg_level_gate_keeps_session_log_and_sink(self, mock_terminal):
        """The gate touches stderr only; sink and session log keep all."""
        mock_terminal.return_value = False
        os.environ["ZFSUTILITIES_MSG_LEVEL"] = "WARN"
        sink = MagicMock()
        set_log_sink(sink)
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
        try:
            os.environ["ZFSUTILITIES_LOG_FILE"] = path
            log_msg("INFO: hidden on stderr, kept downstream")
            sink_messages = [call[0][0] for call in sink.call_args_list]
            self.assertTrue(any("hidden on stderr" in m for m in sink_messages))
            with open(path) as fh:
                content = fh.read()
            self.assertIn("INFO: hidden on stderr, kept downstream", content)
        finally:
            os.unlink(path)

    @patch("logging_config._stderr_is_terminal")
    @patch("sys.stderr", _DeadStderr())
    def test_dead_stderr_costs_neither_the_record_nor_the_call(self, mock_terminal):
        """The echo is best effort: a launcher that went away must not cost the line.

        The GUI reads a Run Now run through the runner's stderr; when the
        GUI dies the pipe is closed and the echo fails. The session log is
        the record and still receives the message, and the caller goes on.
        """
        mock_terminal.return_value = False
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
        try:
            returned = log_msg("WARN: recorded despite a dead stderr", session_log_file=path)
            self.assertIn("recorded despite a dead stderr", returned)
            with open(path) as fh:
                content = fh.read()
            self.assertIn("WARN: recorded despite a dead stderr", content)
        finally:
            os.unlink(path)

    def test_get_log_sink_returns_current_sink(self):
        sink = MagicMock()
        set_log_sink(sink)
        self.assertIs(get_log_sink(), sink)


class TestParseMsgLevel(unittest.TestCase):
    def test_parses_timestamped_line(self):
        line = "2026-06-21 13:00:00  /path/file:10: WARN: something"
        self.assertEqual(parse_msg_level(line), "WARN")

    def test_parses_host_tagged_line(self):
        line = "2026-06-21 13:00:00 [stewie]  /path/file:10: WARN: something"
        self.assertEqual(parse_msg_level(line), "WARN")

    def test_parses_host_tagged_line_without_location(self):
        line = "2026-06-21 06:00:00 [tweety] INFO: Scheduled run started (cron)"
        self.assertEqual(parse_msg_level(line), "INFO")

    def test_parses_non_timestamped_line(self):
        line = "/path/file:10: DEBUG: details"
        self.assertEqual(parse_msg_level(line), "DEBUG")

    def test_returns_none_for_trailer(self):
        line = "# END: rc=0, duration=1.2s"
        self.assertIsNone(parse_msg_level(line))

    def test_returns_none_for_raw_output(self):
        line = "sending incremental stream"
        self.assertIsNone(parse_msg_level(line))

    def test_returns_none_for_empty(self):
        self.assertIsNone(parse_msg_level(""))
        self.assertIsNone(parse_msg_level(None))

    def test_parses_nested_file_line_prefixes(self):
        line = (
            "2026-07-03 10:48:33 /usr/local/lib/zfsutilities/versions/0.59.4/"
            "python/backup_runner.py:208: /usr/local/lib/zfsutilities/"
            "versions/0.59.4/bin/zfs-send-receive:477: VERB: zfs send -cw -i ..."
        )
        self.assertEqual(parse_msg_level(line), "VERB")

    def test_parses_nested_prefixes_behind_host_tag(self):
        line = (
            "2026-07-03 10:48:33 [stewie] /usr/local/lib/zfsutilities/versions/0.59.4/"
            "python/backup_runner.py:208: /usr/local/lib/zfsutilities/"
            "versions/0.59.4/bin/zfs-send-receive:477: VERB: zfs send -cw -i ..."
        )
        self.assertEqual(parse_msg_level(line), "VERB")


class TestFormatLogLineShort(unittest.TestCase):
    def test_strips_single_file_line_prefix(self):
        result = format_log_line_short("2026-06-21 13:00:00", "/path/file:10: INFO: hello")
        self.assertEqual(result, "13:00:00  INFO: hello")

    def test_strips_nested_file_line_prefixes(self):
        message = (
            "/usr/local/lib/zfsutilities/versions/0.59.4/python/"
            "backup_runner.py:208: /usr/local/lib/zfsutilities/versions/0.59.4/"
            "bin/zfs-send-receive:477: VERB: details"
        )
        result = format_log_line_short("2026-06-21 13:00:00", message)
        self.assertEqual(result, "13:00:00  VERB: details")

    def test_strips_host_tag(self):
        result = format_log_line_short("2026-06-21 13:00:00", "[stewie] /path/file:10: INFO: hi")
        self.assertEqual(result, "13:00:00  INFO: hi")

    def test_leaves_raw_messages_unchanged(self):
        result = format_log_line_short("2026-06-21 13:00:00", "raw subprocess output")
        self.assertEqual(result, "13:00:00  raw subprocess output")

    def test_leaves_zfsutilities_prefix_unchanged(self):
        result = format_log_line_short("2026-06-21 13:00:00", "zfsutilities: marker text")
        self.assertEqual(result, "13:00:00  zfsutilities: marker text")


class TestFormatLogTextShort(unittest.TestCase):
    def test_strips_prefixes_from_timestamped_lines(self):
        text = "2026-06-21 10:00:00  /a:1: INFO: one\n2026-06-21 10:00:01  /b:2: WARN: two\n"
        result = format_log_text_short(text)
        self.assertEqual(result, "10:00:00  INFO: one\n10:00:01  WARN: two\n")

    def test_drops_date_and_host_tag(self):
        text = "2026-06-21 10:00:00 [stewie]  /a:1: INFO: one\n"
        result = format_log_text_short(text)
        self.assertEqual(result, "10:00:00  INFO: one\n")

    def test_preserves_untimestamped_host_tagged_lines(self):
        """rsync's own [host] lines keep their tag — it is the only location data."""
        text = "[tweety] rsync: sent 12 bytes\n"
        result = format_log_text_short(text)
        self.assertEqual(result, "[tweety] rsync: sent 12 bytes\n")

    def test_preserves_raw_lines_without_prefix(self):
        text = "2026-06-21 10:00:00  /a:1: INFO: one\n2026-06-21 10:00:01  raw subprocess output\n"
        result = format_log_text_short(text)
        self.assertIn("10:00:01  raw subprocess output", result)
        self.assertIn("10:00:00  INFO: one", result)

    def test_preserves_end_trailer(self):
        text = "2026-06-21 10:00:00  /a:1: INFO: one\n# END: rc=0, duration=1.0s\n"
        result = format_log_text_short(text)
        self.assertIn("10:00:00  INFO: one", result)
        self.assertIn("# END: rc=0, duration=1.0s", result)

    def test_timestamp_only_line_keeps_own_line_before_script_line(self):
        r"""A blank stamper line must not glue onto the following line.

        The cron log's awk stamper writes a timestamp plus a space for a
        blank separator line; the timestamp regex's trailing \s+ swallows
        that space and the newline, so the newline must come from the
        source line, not the stripped body.
        """
        text = (
            "2026-11-30 00:17:01 /usr/local/lib/zfsutilities/bin/"
            "backup-settings:619: INFO: === backup-settings ===\n"
            "2026-11-30 00:17:01 \n"
            "2026-11-30 00:17:01 /usr/local/lib/zfsutilities/bin/"
            "backup-settings:671: INFO: Staged 7 settings file(s)\n"
        )
        result = format_log_text_short(text)
        self.assertEqual(
            result,
            "00:17:01  INFO: === backup-settings ===\n"
            "00:17:01\n"
            "00:17:01  INFO: Staged 7 settings file(s)\n",
        )

    def test_timestamp_only_line_keeps_own_line_before_breadcrumb(self):
        """The blank-line-to-breadcrumb pair stays two lines as well."""
        text = (
            "2026-12-02 00:17:02 \n"
            "2026-12-02 06:00:01 [stewie] INFO: Scheduled run started (cron): "
            "root-backup-dailybackup\n"
        )
        result = format_log_text_short(text)
        self.assertEqual(
            result,
            "00:17:02\n06:00:01  INFO: Scheduled run started (cron): root-backup-dailybackup\n",
        )

    def test_final_line_without_newline_stays_newlineless(self):
        text = "2026-06-21 10:00:00  /a:1: INFO: one\n2026-06-21 10:00:01 raw tail"
        result = format_log_text_short(text)
        self.assertEqual(result, "10:00:00  INFO: one\n10:00:01  raw tail")


class TestViewerShouldShow(unittest.TestCase):
    def test_none_level_always_visible(self):
        for level in MSG_LEVELS:
            self.assertTrue(viewer_should_show(NONE_LEVEL, level))

    def test_level_filtering(self):
        self.assertTrue(viewer_should_show("WARN", "INFO"))
        self.assertFalse(viewer_should_show("INFO", "WARN"))
        self.assertTrue(viewer_should_show("INFO", "INFO"))
        self.assertTrue(viewer_should_show("DEBUG", "DEBUG"))
        self.assertFalse(viewer_should_show("VERB", "INFO"))

    def test_invalid_levels_are_visible(self):
        self.assertTrue(viewer_should_show("BOGUS", "INFO"))
        self.assertTrue(viewer_should_show("INFO", "BOGUS"))


class TestTruncateSessionLog(unittest.TestCase):
    """truncate_session_log caps log files while preserving start and tail."""

    def test_default_cap_is_10mb(self):
        self.assertEqual(DEFAULT_MAX_SESSION_LOG_BYTES, 10 * 1024 * 1024)
        self.assertEqual(DEFAULT_SESSION_LOG_TAIL_BYTES, 1 * 1024 * 1024)
        self.assertEqual(DEFAULT_SESSION_LOG_START_BYTES, 64 * 1024)

    def test_cap_is_read_from_config(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
            f.write("START\n")
            for i in range(200):
                f.write(f"middle line {i}\n")
            f.write("TAIL\n")
        try:
            custom_max = 500
            with patch(
                "config_core.load_config",
                return_value={
                    "session_log_max_bytes": custom_max,
                },
            ):
                self.assertTrue(truncate_session_log(path))
            with open(path) as fh:
                content = fh.read()
            self.assertIn("START", content)
            self.assertIn("TAIL", content)
            self.assertIn("bytes omitted by log size cap", content)
            self.assertIn(f"[{get_log_hostname()}]  zfsutilities:", content)
        finally:
            os.unlink(path)

    def test_small_file_not_truncated(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
            f.write("small log\n")
        try:
            self.assertFalse(truncate_session_log(path, max_bytes=100))
            with open(path) as fh:
                self.assertEqual(fh.read(), "small log\n")
        finally:
            os.unlink(path)

    def test_missing_file_returns_false(self):
        self.assertFalse(truncate_session_log("/nonexistent/path.log"))

    def test_truncation_keeps_start_and_tail(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
            f.write("START\n")
            for i in range(200):
                f.write(f"middle line {i}\n")
            f.write("TAIL\n")
        try:
            # cap below current size, keep tiny amounts for easy assertions
            self.assertTrue(
                truncate_session_log(
                    path,
                    max_bytes=100,
                    tail_bytes=30,
                    start_bytes=20,
                )
            )
            with open(path) as fh:
                content = fh.read()
            self.assertIn("START", content)
            self.assertIn("TAIL", content)
            self.assertNotIn("middle line 50", content)
            self.assertIn("bytes omitted by log size cap", content)
        finally:
            os.unlink(path)

    def test_truncation_rounds_to_whole_lines(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
            f.write("first partial")
            for i in range(50):
                f.write(f"line {i}\n")
            f.write("last line\n")
        try:
            self.assertTrue(
                truncate_session_log(
                    path,
                    max_bytes=50,
                    tail_bytes=40,
                    start_bytes=10,
                )
            )
            with open(path) as fh:
                content = fh.read()
            # Start prefix should not include the cut-off "first partial"
            self.assertNotIn("first partial", content)
            self.assertIn("last line", content)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
