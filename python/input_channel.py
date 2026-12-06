"""input_channel — the shared pieces of the input-hold protocol's transport.

The numbered-prompt protocol (see ``input_requests`` for the registry and
``bin/bashinit`` / ``input_hold`` for the prompt helpers) has three users
that must agree on its wire format: the GUI runner (``backup_runner``), the
headless profile runner (``profile_runner``, which relays step markers for a
GUI-attached run) and the Run Now supervisor (``profile_run``).
``backup_runner`` loads GTK at import, so anything the headless runner needs
lives here instead: this module is dependency-free.

    INPUT_MARKER_RE    one ZFSU-INPUT-REQ/ACK marker line
    parse_marker()     split a marker line into (kind, uuid, text)
    LineAssembler      reassemble a pipe's 8 KiB reads into whole lines
    open_silent_pty()  a pseudo-terminal with echo off, for a job's stdin
"""

import codecs
import os
import pty
import re
import termios
import time

# Marker kinds, named as the GUI's input-event callback dispatches on them.
REQ = "req"
ACK = "ack"

# Reason an ACK carries when its question was released without an answer:
# the held read ran out of time and the run continues unattended.
ACK_REASON_UNANSWERED = "unanswered"

# Regex: ^ZFSU-INPUT-(REQ|ACK)\|([^|]+)(?:\|(.*))?$
# Purpose: Intercept the input-hold side-channel markers emitted by the
#          prompt helpers in bin/bashinit and python/input_hold.py when the
#          launcher sets ZFSUTILITIES_INPUT_HOLD=Y.  REQ announces a prompt
#          the GUI must hold on screen with an action number; ACK announces
#          the read returned.  Never displayed or written to session logs.
# Group 1: Marker kind    e.g. "REQ", "ACK"
# Group 2: Request uuid   e.g. "inp-1234-29841-0"
# Group 3: Prompt text (REQ) or release reason (ACK); absent when empty
# Examples:
#   "ZFSU-INPUT-REQ|inp-1-2-3|Proceed? (y/N): " -> match
#   "ZFSU-INPUT-ACK|inp-1-2-3"                  -> match
#   "ZFSU-INPUT-ACK|inp-1-2-3|unanswered"       -> match
#   "INFO: sending tank/data@snap"              -> no match
INPUT_MARKER_RE = re.compile(r"^ZFSU-INPUT-(REQ|ACK)\|([^|]+)(?:\|(.*))?$")

# Regex: \r\n|\r|\n
# Purpose: Split step output into lines/segments at any line terminator; a
#          CRLF pair counts once, and a bare \r ends a pv progress update.
# Example: "a\r\nb\rc\nd" -> ["a", "b", "c", "d"]
LINE_END_RE = re.compile(r"\r\n|\r|\n")


def parse_marker(segment):
    """Return (kind, uuid, text) when *segment* is a marker line, else None.

    *kind* is ``"req"`` or ``"ack"``; *text* is the prompt of a REQ, the
    release reason of an ACK (``ACK_REASON_UNANSWERED``), or ``None``.
    """
    marker = INPUT_MARKER_RE.match(segment)
    if marker is None:
        return None
    return marker.group(1).lower(), marker.group(2), marker.group(3)


class LineAssembler:
    """Reassemble one output stream's 8 KiB reads into whole lines.

    Reads end wherever the pipe buffer did, not at line ends, so the text
    after a read's last terminator is held until the rest of its line
    arrives.  The UTF-8 decoder is incremental for the same reason: a
    multi-byte character can straddle two reads.
    """

    def __init__(self, handler):
        self.handler = handler
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._partial = ""
        self._last_data = 0.0

    def feed(self, data):
        """Return the whole lines completed by *data*; hold the remainder."""
        parts = LINE_END_RE.split(self._partial + self._decoder.decode(data))
        self._partial = parts.pop()
        self._last_data = time.monotonic()
        return parts

    def take_partial(self, max_age=None):
        """Return and clear the held fragment, or None.

        With *max_age*, the fragment is released only after the stream has
        been silent that long; without it, any held fragment is released.
        """
        if max_age is None:
            self._partial += self._decoder.decode(b"", final=True)
        if not self._partial:
            return None
        if max_age is not None and time.monotonic() - self._last_data < max_age:
            return None
        fragment, self._partial = self._partial, ""
        return fragment


def open_silent_pty():
    """Open a pseudo-terminal pair for a job's stdin, echo turned off.

    Returns ``(master_fd, slave_fd)``.  The job reads its answers from the
    slave; its launcher writes them to the master.  Echo is switched off so
    a typed answer is not reflected into the job's output.  Raises OSError
    when no pseudo-terminal can be prepared: the caller decides whether
    that is fatal (the GUI runner) or a reason to launch unattached (Run
    Now).
    """
    master_fd, slave_fd = pty.openpty()
    try:
        attrs = termios.tcgetattr(master_fd)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(master_fd, termios.TCSANOW, attrs)
    except OSError:
        os.close(master_fd)
        os.close(slave_fd)
        raise
    return master_fd, slave_fd
