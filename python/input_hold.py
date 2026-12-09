"""input_hold — numbered input-hold prompts for jobs launched by the GUI.

This is the Python twin of the bash input-hold helpers in bin/bashinit.
The GUI runner sets ZFSUTILITIES_INPUT_HOLD=Y for the jobs it launches and
intercepts two side-channel marker lines from the merged output stream:

    ZFSU-INPUT-REQ|<uuid>|<prompt text>   a prompt is now waiting for input
    ZFSU-INPUT-ACK|<uuid>[|<reason>]      the read returned; release the hold

The GUI holds each request on screen with an action number and routes the
operator reply "N answer" to the exact process that asked.  When the env
var is unset (plain terminal, cron) the helpers prompt normally via input()
and never emit markers.

Two rules apply to every held question; the bash helpers carry the same:

- Bound: when the launcher sets ZFSUTILITIES_INPUT_HOLD_TIMEOUT (whole
  seconds), a question that gets no answer in time is released with the
  reason "unanswered" and answered the way an unanswered question is. The
  run is then marked unattended (the ZFSUTILITIES_UNATTENDED_MARKER file)
  and asks nothing more.
- Closed channel: a held read that finds the launcher gone (its end of the
  channel closed) ends the job with a FATAL line and exit status 9. Nothing
  will answer. An end-of-file typed on a live channel is different: it is an
  empty answer.

This module runs inside child processes, not the GUI: it must stay
dependency-free (no gi, no zfsutilities package imports) so any Python
script the GUI launches can use it after `import input_hold`.
"""

import builtins
import os
import select
import sys
import time
import uuid as _uuid

_REQ = "ZFSU-INPUT-REQ|{id}|{prompt}\n"
_ACK = "ZFSU-INPUT-ACK|{id}{reason}\n"

# Reason an ACK carries when its question was released without an answer.
UNANSWERED = "unanswered"

# Exit status of a job whose held question lost its answer channel. It is
# the lock-abort code, so the launcher records the job the same way it
# records an abort chosen at a prompt.
_CHANNEL_CLOSED_RC = 9

# Bytes read per call from the answer channel.
_READ_UNIT = 4096

# Seconds a read waits to tell a typed end-of-file (an empty answer on a
# live channel) from a launcher that closed its end.
_EOF_PROBE_SECONDS = 0.2

# Bytes read from the channel past the end of the last answer line. A pipe
# delivers every waiting line in one read; the lines after the first belong
# to the questions that follow, so they are kept for them.
_pending = bytearray()


def hold_active():
    """Return True when running under the GUI input-hold protocol."""
    return os.environ.get("ZFSUTILITIES_INPUT_HOLD", "") == "Y"


def unattended():
    """Return True when the operator stopped answering this run."""
    marker = os.environ.get("ZFSUTILITIES_UNATTENDED_MARKER")
    return bool(marker) and os.path.exists(marker)


def _hold_timeout():
    """Whole seconds a held question may wait; 0 leaves it unbounded."""
    try:
        return max(0, int(os.environ.get("ZFSUTILITIES_INPUT_HOLD_TIMEOUT", "0")))
    except ValueError:
        return 0


def _mark_unattended():
    marker = os.environ.get("ZFSUTILITIES_UNATTENDED_MARKER")
    if not marker:
        return
    try:
        with open(marker, "a"):
            pass
    except OSError:
        pass


def _emit_req(request_id, prompt):
    if not hold_active():
        return
    sys.stderr.write(_REQ.format(id=request_id, prompt=prompt))
    sys.stderr.flush()


def _emit_ack(request_id, reason=""):
    if not hold_active():
        return
    suffix = f"|{reason}" if reason else ""
    sys.stderr.write(_ACK.format(id=request_id, reason=suffix))
    sys.stderr.flush()


def _read_line(timeout):
    """Read one answer line from the channel; None when *timeout* ran out.

    The bound covers the whole line, not only its first byte. Raises
    EOFError when the channel is closed: end of file on a pipe, or the I/O
    error a terminal gives once the launcher closed its end.
    """
    fd = sys.stdin.fileno()
    deadline = time.monotonic() + timeout if timeout > 0 else None
    while True:
        if b"\n" in _pending:
            line, _, rest = _pending.partition(b"\n")
            del _pending[:]
            _pending.extend(rest)
            return line.decode("utf-8", errors="replace").rstrip("\r")
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            return None
        if not select.select([fd], [], [], remaining)[0]:
            continue  # the deadline passed; the next pass reports it
        try:
            chunk = os.read(fd, _READ_UNIT)
        except OSError as exc:
            # The I/O error a terminal gives once the launcher closed its end.
            raise EOFError from exc
        if not chunk:
            # No bytes: either an end-of-file typed on a live channel (an
            # empty answer) or the launcher gone. A live channel stays silent
            # for a short wait; a closed one reports readable again at once.
            if not select.select([fd], [], [], _EOF_PROBE_SECONDS)[0]:
                return ""
            try:
                chunk = os.read(fd, _READ_UNIT)
            except OSError as exc:
                raise EOFError from exc
            if not chunk:
                raise EOFError
        _pending.extend(chunk)


def _held_answer():
    """Return (answer, reason) for one held question.

    *answer* is None when the question ran out of time. A closed channel
    never returns: it ends the job here.
    """
    try:
        answer = _read_line(_hold_timeout())
    except EOFError:
        sys.stderr.write("FATAL: Input channel closed at a prompt; aborting\n")
        sys.stderr.flush()
        sys.exit(_CHANNEL_CLOSED_RC)
    if answer is None:
        # A half-typed answer is not carried into the next question.
        _pending.clear()
        _mark_unattended()
        sys.stderr.write(
            f"WARN: No answer within {_hold_timeout()}s; "
            "continuing unattended like a scheduled run\n"
        )
        sys.stderr.flush()
        return None, UNANSWERED
    return answer, ""


def ask_yn(prompt, default=False):
    """Ask a yes/no question; return True for yes, False for no.

    Mirrors bash ask_yn: invalid answers re-ask (the held message keeps its
    action number), Enter selects *default*, and an unattended run returns
    *default* without asking.
    """
    suffix = " [Y/n]: " if default else " [y/N]: "
    display = f"{prompt}{suffix}"
    request_id = str(_uuid.uuid4())
    while True:
        if hold_active() and unattended():
            return default
        _emit_req(request_id, display)
        if hold_active():
            answer, reason = _held_answer()
            if answer is None:
                answer = ""
        else:
            answer = builtins.input(display)
            reason = ""
        if answer == "":
            answer = "Y" if default else "N"
        lowered = answer.lower()
        if lowered in ("y", "yes"):
            _emit_ack(request_id, reason)
            return True
        if lowered in ("n", "no"):
            _emit_ack(request_id, reason)
            return False
        sys.stderr.write("  Please answer y or n.\n")


def ask_line(prompt):
    """Ask one free-text question and return the answer line.

    Mirrors bash ask_line: the answer is returned verbatim (no stripping).
    An unattended run, or a question that ran out of time, raises EOFError,
    the status an unanswered question has.
    """
    request_id = str(_uuid.uuid4())
    if hold_active() and unattended():
        raise EOFError
    _emit_req(request_id, prompt)
    if hold_active():
        answer, reason = _held_answer()
        if answer is None:
            _emit_ack(request_id, reason)
            raise EOFError
    else:
        answer = builtins.input(prompt)
    _emit_ack(request_id)
    return answer
