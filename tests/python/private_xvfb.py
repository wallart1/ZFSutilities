"""Private Xvfb starter shared by the realized checks and the pytest harness.

One owner for the display-number claim. Picking "the first number whose
socket does not exist" and then starting Xvfb is a race: two starters in
the same ~100 ms window both pick :99, one Xvfb binds and the other dies
with "Server already active", and the loser then adopts the winner's
socket — until the winner finishes, terminates ITS server, and every
borrower loses its display mid-check (observed as a realized-check child
exiting 1 with no output at all, in the 2026-11-24 full run).

The claim is made under a machine-global ``flock`` per display number
(runlock-lib.sh's pattern), held across choose → start → socket appears,
and the socket alone is never trusted: the starter also requires its own
Xvfb to still be running and to be the PID named in ``/tmp/.X<n>-lock``.
On a mismatch it terminates the server and tries the next number.

Imports nothing from gi: the pytest harness (conftest) and the realized
check children both load it before any GTK binding.
"""

import contextlib
import fcntl
import os
import subprocess
import time

XVFB_BINARY = "/usr/bin/Xvfb"
_X_LOCK_DIR = "/tmp"
READY_TIMEOUT = 5.0


def _display_owner(number):
    """Return the PID in /tmp/.X<n>-lock, or None when it cannot be read."""
    try:
        with open(f"{_X_LOCK_DIR}/.X{number}-lock", encoding="ascii", errors="replace") as fh:
            first = fh.readline().strip()
    except OSError:
        return None
    return int(first) if first.isdigit() else None


class _Claim:
    """The per-number machine-global lock; used as a context manager."""

    def __init__(self, number):
        self.path = os.path.join(_X_LOCK_DIR, f"zfsutilities-xvfb-{number}.lock")
        self.fd = None

    def __enter__(self):
        # Every local user must be able to open the claim file: concurrent
        # gates can run under different IDs (the sudo legs).
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o666)
            os.fchmod(self.fd, 0o666)
            fcntl.flock(self.fd, fcntl.LOCK_EX)
        except OSError:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
        return self.fd is not None

    def __exit__(self, *_exc):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None
        return False


def start_private_xvfb(numbers, ready_timeout=READY_TIMEOUT):
    """Start a private Xvfb on the first free number; (proc, ":n") or (None, None).

    *numbers* is the iterable of candidate display numbers, tried in order.
    When no claim can be made and verified the result is (None, None) and
    the caller decides whether that is a skip or a fallback.
    """
    if not os.path.exists(XVFB_BINARY):
        return None, None
    for number in numbers:
        socket_path = f"{_X_LOCK_DIR}/.X11-unix/X{number}"
        with _Claim(number) as claimed:
            if not claimed:
                continue
            if os.path.exists(socket_path):
                continue
            try:
                proc = subprocess.Popen(
                    [
                        XVFB_BINARY,
                        f":{number}",
                        "-nolisten",
                        "tcp",
                        "-screen",
                        "0",
                        "1024x768x24",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                return None, None
            deadline = time.monotonic() + ready_timeout
            while time.monotonic() < deadline and not os.path.exists(socket_path):
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
            # Ownership, not socket presence: another starter that raced
            # this one before the claim existed, or a server left behind by
            # a dead gate, can own the socket this process just saw appear.
            # The server writes its lock just before the socket; give that
            # ordering a moment rather than read a half-written file.
            owner_deadline = time.monotonic() + 1.0
            while time.monotonic() < owner_deadline:
                if proc.poll() is not None:
                    break
                if _display_owner(number) == proc.pid:
                    return proc, f":{number}"
                time.sleep(0.05)
            _terminate(proc)
    return None, None


def stop_private_xvfb(proc):
    """Terminate a starter-owned Xvfb; never raises."""
    _terminate(proc)


def _terminate(proc):
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        # A server that ignored SIGTERM: SIGKILL it, and reap it so no
        # zombie is left behind for the parent's exit.
        with contextlib.suppress(Exception):
            proc.kill()
            proc.wait(timeout=5)
