"""Logging configuration — message levels, GUI sink, and log output."""

import inspect
import os
import re
import socket
import sys
from contextlib import contextmanager
from datetime import datetime

MSG_LEVELS = ("DEBUG", "VERB", "INFO", "WARN", "FATAL")
DEFAULT_MSG_LEVEL = "INFO"

# Session log size cap defaults.  When a log exceeds the configured maximum
# it is rewritten as START context + marker + TAIL context.  These values
# bound the disk footprint of a runaway backup/offsite job while preserving
# enough recent output to be useful for debugging.  The maximum is read from
# the saved configuration; these constants are the fallback defaults.
DEFAULT_MAX_SESSION_LOG_BYTES = 10 * 1024 * 1024  # 10 MB
DEFAULT_SESSION_LOG_TAIL_BYTES = 1 * 1024 * 1024  # 1 MB
DEFAULT_SESSION_LOG_START_BYTES = 64 * 1024  # 64 KB


_MSG_PRIORITY = {
    "DEBUG": 0,
    "VERB": 1,
    "INFO": 2,
    "WARN": 3,
    "FATAL": 4,
}

# Implied level for messages/lines without a recognized LEVEL: prefix.
# It has the highest priority and is always displayed in viewers.
NONE_LEVEL = None
NONE_PRIORITY = 5

# Regex: ^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\s+
# Purpose: Match the leading timestamp written to session log files.
_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\s+")

# Regex: ^\[[^\]\s]+\]\s*
# Purpose: Match the bracketed hostname tag written between the timestamp
# and the file:line prefix of session log lines ("... [storagehost]  ...").
# Lines written before the tag existed carry no bracket, so this match is
# always optional. rsync's own persistent-log lines use the same tag.
_HOST_TAG_RE = re.compile(r"^\[[^\]\s]+\]\s*")

# Regex: ^(\s*(?:[^:\n]+:\d+):\s*)+
# Purpose: Match one or more leading file:line prefixes such as those
# produced by Python's inspect-based log_msg and bash's BASH_SOURCE log_msg.
_FILE_LINE_PREFIX_RE = re.compile(r"^(\s*(?:[^:\n]+:\d+):\s*)+")

_gui_log_sink = None


def get_log_hostname():
    """Return this host's name as written into session log lines.

    Every stored log line carries the appending host in a ``[hostname]`` tag
    right after the timestamp, so a line read anywhere (GUI viewer, two-node
    Logs page, pasted into a report) always names the host that wrote it.
    """
    return socket.gethostname()


def set_log_sink(sink):
    """Set a callable sink for log messages (e.g., app.log_message)."""
    global _gui_log_sink
    _gui_log_sink = sink


def get_log_sink():
    """Return the current log sink, or None."""
    return _gui_log_sink


def _restore_env(name, previous):
    """Restore an environment variable to its previous value (or unset it)."""
    if previous is not None:
        os.environ[name] = previous
    elif name in os.environ:
        del os.environ[name]


def set_session_log(path):
    """Set ZFSUTILITIES_LOG_FILE and ZFSUTILITIES_LOG_INHERIT, returning prior values.

    Returns a tuple (previous_log_file, previous_log_inherit) suitable for
    passing to restore_session_log().
    """
    previous = (
        os.environ.get("ZFSUTILITIES_LOG_FILE"),
        os.environ.get("ZFSUTILITIES_LOG_INHERIT"),
    )
    os.environ["ZFSUTILITIES_LOG_FILE"] = path
    os.environ["ZFSUTILITIES_LOG_INHERIT"] = "Y"
    return previous


def restore_session_log(previous):
    """Restore session-log environment variables from a set_session_log() tuple."""
    prev_file, prev_inherit = previous
    _restore_env("ZFSUTILITIES_LOG_FILE", prev_file)
    _restore_env("ZFSUTILITIES_LOG_INHERIT", prev_inherit)


def _get_session_log_cap():
    """Return the effective session-log cap (max, tail, start) bytes.

    Reads the cap from the saved configuration when available, otherwise
    returns the module defaults.
    """
    try:
        from config_core import (
            DEFAULT_SESSION_LOG_START_BYTES,
            DEFAULT_SESSION_LOG_TAIL_BYTES,
            get_session_log_max_bytes,
            load_config,
        )

        config = load_config()
        max_bytes = get_session_log_max_bytes(config)
    except Exception:
        max_bytes = DEFAULT_MAX_SESSION_LOG_BYTES
    return (
        max_bytes,
        DEFAULT_SESSION_LOG_TAIL_BYTES,
        DEFAULT_SESSION_LOG_START_BYTES,
    )


def truncate_session_log(path, max_bytes=None, tail_bytes=None, start_bytes=None):
    """Truncate a session log to keep opening context plus recent tail.

    If the file at *path* is larger than *max_bytes*, rewrite it as:
      - the first *start_bytes* (rounded down to the last complete line),
      - a marker line showing how many bytes were omitted,
      - the last *tail_bytes* (rounded up by discarding the partial first line).

    When *max_bytes* is None, the value is read from the saved configuration
    (defaulting to 10 MB).

    Returns True if truncation occurred, False otherwise (including when the
    file is missing or already within the cap).
    """
    if max_bytes is None or tail_bytes is None or start_bytes is None:
        cfg_max, cfg_tail, cfg_start = _get_session_log_cap()
        if max_bytes is None:
            max_bytes = cfg_max
        if tail_bytes is None:
            tail_bytes = cfg_tail
        if start_bytes is None:
            start_bytes = cfg_start

    try:
        size = os.path.getsize(path)
    except OSError:
        return False

    if size <= max_bytes:
        return False

    try:
        with open(path, "r+b") as fh:
            # Prefix: opening context, rounded down to a whole line.
            fh.seek(0)
            prefix = fh.read(start_bytes)
            last_nl = prefix.rfind(b"\n")
            if last_nl != -1:
                prefix = prefix[: last_nl + 1]
            else:
                prefix = b""

            # Suffix: recent tail, rounded up by dropping the partial first line.
            fh.seek(max(0, size - tail_bytes))
            fh.readline()
            suffix = fh.read()

            omitted = size - len(prefix) - len(suffix)
            marker = (
                f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} "
                f"[{get_log_hostname()}]  "
                f"zfsutilities: [... {omitted} bytes omitted by log size cap ...]\n"
            ).encode("utf-8", errors="replace")

            fh.seek(0)
            fh.write(prefix + marker + suffix)
            fh.truncate()
        return True
    except OSError:
        return False


@contextmanager
def session_log_context(path):
    """Context manager that sets/restores ZFSUTILITIES_LOG_FILE and _LOG_INHERIT."""
    previous = set_session_log(path)
    try:
        yield
    finally:
        restore_session_log(previous)


def get_msg_level(config):
    level = config.get("msg_level")
    return level if level in MSG_LEVELS else DEFAULT_MSG_LEVEL


def _strip_log_prefixes(text):
    """Strip the leading timestamp, host tag, and any leading file:line prefixes.

    Returns a tuple (timestamp_prefix, stripped_body).  If no timestamp is
    present, *timestamp_prefix* is an empty string.  The bracketed hostname
    tag between timestamp and file:line prefixes is stripped with the
    prefixes; lines written before the tag existed simply lack it.  This
    helper is shared by the message-level parser and the short-prefix
    formatter.
    """
    ts_match = _TIMESTAMP_RE.match(text)
    if ts_match:
        timestamp_prefix = ts_match.group(0)
        rest = text[ts_match.end() :]
    else:
        timestamp_prefix = ""
        rest = text
    rest = _HOST_TAG_RE.sub("", rest, count=1)
    rest = _FILE_LINE_PREFIX_RE.sub("", rest)
    return timestamp_prefix, rest


def parse_msg_level(text):
    """Return the level token at the start of *text*, or None.

    The expected format is an optional timestamp, followed by one or more
    file:line prefixes (Python callers may wrap bash subprocess output that
    already has its own prefix), and finally "LEVEL: ". Lines without a
    recognized level are treated as the implied "(none)" level (highest
    priority, always displayed in viewers).
    """
    if not text:
        return NONE_LEVEL
    _timestamp, stripped = _strip_log_prefixes(text)
    m = re.match(r"(DEBUG|VERB|INFO|WARN|FATAL):", stripped)
    if m:
        return m.group(1)
    return NONE_LEVEL


def format_log_line_short(timestamp, message):
    """Return a display line containing only the time + message body.

    The date part of *timestamp* and any leading file:line or hostname-tag
    prefixes in the body are removed, so the viewer shows the time and the
    message content — not the date, the host, or the source location.
    """
    _prefix, body = _strip_log_prefixes(message)
    time_only = timestamp.split(" ", 1)[-1] if " " in timestamp else timestamp
    return f"{time_only}  {body}"


def format_log_text_short(text):
    """Return *text* reduced to time + message body on timestamped lines.

    Each timestamped line keeps only the time part of its timestamp, with the
    date, the bracketed hostname tag, and any file:line prefixes removed; the
    time and body are always joined by two spaces regardless of the source
    line's separators.  A timestamp-only (blank message) line keeps its own
    line, showing just the time.  Lines without a timestamp (e.g. rsync's own
    ``[host] rsync …`` output) are returned unchanged so their host stays
    visible.
    """
    lines = text.splitlines(keepends=True)
    out = []
    for line in lines:
        ts_match = _TIMESTAMP_RE.match(line)
        if ts_match:
            time_only = ts_match.group(0)[11:].strip()
            rest = line[ts_match.end() :]
            rest = _HOST_TAG_RE.sub("", rest, count=1)
            rest = _FILE_LINE_PREFIX_RE.sub("", rest)
            # The line's own ending decides the newline: the timestamp regex's
            # trailing \s+ swallows the newline of a timestamp-only (blank
            # message) line, so deriving it from *rest* would glue that line
            # onto the next one.
            body = rest.removesuffix("\n")
            eol = "\n" if line.endswith("\n") else ""
            out.append(f"{time_only}  {body}{eol}" if body else f"{time_only}{eol}")
        else:
            out.append(line)
    return "".join(out)


def viewer_should_show(level, min_level):
    """Return True if *level* should be visible when *min_level* is selected.

    The implied "(none)" level (None) is always visible. Otherwise the level
    must have priority >= min_level.
    """
    if level is NONE_LEVEL:
        return True
    if level not in _MSG_PRIORITY or min_level not in _MSG_PRIORITY:
        return True
    return _MSG_PRIORITY[level] >= _MSG_PRIORITY[min_level]


def _stderr_is_terminal():
    """Return True when stderr is connected to a real terminal."""
    _term = os.environ.get("TERM", "")
    return hasattr(sys.stderr, "isatty") and sys.stderr.isatty() and _term != "dumb"


def _msg_level_gated(msg):
    """Return True when the ZFSUTILITIES_MSG_LEVEL gate suppresses *msg*.

    Driven flows (e.g. archive-vm's child helpers) set the env so only
    messages at or above the gate reach the terminal. The gate applies to
    stderr emission only: the GUI sink and the session log always receive
    every message. An unset or invalid gate, or a message without a
    recognized LEVEL: prefix, is never gated (the implied-NONE law the GUI
    viewers apply).
    """
    gate = os.environ.get("ZFSUTILITIES_MSG_LEVEL", "")
    if gate not in _MSG_PRIORITY:
        return False
    level = parse_msg_level(msg)
    if level is NONE_LEVEL:
        return False
    return _MSG_PRIORITY[level] < _MSG_PRIORITY[gate]


def log_msg(
    *parts,
    long_prefix=False,
    session_log_file=None,
    caller_file=None,
    caller_line=None,
):
    """Log a message with file:line prefix, GUI sink, and session log file.

    All messages go to the GUI sink (when set) and to the session log file
    when one is configured; stderr emission can be suppressed by the
    ZFSUTILITIES_MSG_LEVEL gate (see _msg_level_gated; unset by default, so
    every message is emitted). Viewing-time filtering by message level is
    performed by the GUI log viewers.

    By default, when stderr is a terminal the message is emitted without the
    file:line prefix. Pass ``--long-prefix`` as the first positional argument,
    or ``long_prefix=True`` as a keyword argument, to force the file:line
    prefix. Non-terminal output and session log files always use the long
    file:line prefix. Session log lines carry the appending host in a
    ``[{hostname}]`` tag right after the timestamp, so every stored line
    names the host that wrote it; the short-prefix display strips the tag.

    If *session_log_file* is provided, it is used as the session log target
    instead of the ``ZFSUTILITIES_LOG_FILE`` environment variable. This lets
    concurrent runners keep their Python-level messages in their own logs.

    If *caller_file* and *caller_line* are provided, they are used as the
    file:line prefix instead of inspecting the immediate caller. This lets a
    logging wrapper preserve the location of the original message issuer while
    remaining the single writer to the log.
    """
    if parts and parts[0] == "--long-prefix":
        long_prefix = True
        parts = parts[1:]

    msg = " ".join(str(p) for p in parts)

    if caller_file is not None and caller_line is not None:
        try:
            long_prefix_str = f"{os.path.realpath(caller_file)}:{caller_line}:"
        except (TypeError, OSError):
            long_prefix_str = "zfsutilities:"
    else:
        frame = inspect.currentframe().f_back
        try:
            while frame is not None:
                frame_file = inspect.getfile(frame)
                if os.path.basename(frame_file) != "logging_config.py":
                    break
                frame = frame.f_back
            if frame is not None:
                long_prefix_str = f"{os.path.realpath(inspect.getfile(frame))}:{frame.f_lineno}:"
            else:
                long_prefix_str = "zfsutilities:"
        except (TypeError, OSError):
            long_prefix_str = "zfsutilities:"
        finally:
            del frame

    use_long_prefix = long_prefix or _gui_log_sink is not None or not _stderr_is_terminal()
    prefix = long_prefix_str if use_long_prefix else ""
    full = f"{prefix}{' ' if prefix else ''}{msg}"

    if _gui_log_sink is not None:
        _gui_log_sink(full)
    elif not _msg_level_gated(msg):
        # The echo reaches whoever launched this process. When that reader
        # is gone (a closed pipe) the write fails; the session log below is
        # the record and must still receive the message.
        try:
            if _stderr_is_terminal():
                if msg.startswith("WARN:"):
                    print(f"\033[38;5;208m{full}\033[0m", file=sys.stderr)
                elif msg.startswith("FATAL:"):
                    print(f"\033[1;31m{full}\033[0m", file=sys.stderr)
                else:
                    print(full, file=sys.stderr)
            else:
                print(full, file=sys.stderr)
        except OSError:
            pass

    log_file = (
        session_log_file
        if session_log_file is not None
        else os.environ.get("ZFSUTILITIES_LOG_FILE")
    )
    if log_file:
        try:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            long_full = f"{long_prefix_str} {msg}"
            with open(log_file, "a") as fh:
                fh.write(f"{ts} [{get_log_hostname()}]  {long_full}\n")
        except OSError:
            pass

    return full
