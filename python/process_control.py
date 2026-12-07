"""Stop processes this application started, with a bound on every wait.

A step runs as its own process group: the step shell plus every process it
started, a ``zfs send | pace_stream | zfs receive`` pipeline included.
Stopping the shell alone leaves the rest running unsupervised, so every stop
here addresses the whole group.

Two wait shapes serve the callers.  ``terminate_pid`` blocks, for a caller
that can afford to wait.  The group functions only signal and look, so a
caller that owns an event loop keeps the wait in its own periodic check and
stays responsive.
"""

import os
import signal
import time

# How long a signalled group gets to end on SIGTERM before SIGKILL follows,
# and when the caller stops waiting and reports what is still alive.
KILL_AFTER_SECONDS = 10.0
BOUND_SECONDS = 15.0

# Pause between liveness checks in the blocking wait.
_POLL_INTERVAL = 0.1


def is_pid_alive(pid):
    """Return True while /proc lists *pid* (a zombie included)."""
    return os.path.isdir(f"/proc/{pid}")


def terminate_pid(pid, timeout=5.0, sleep_fn=None, is_alive=None):
    """Send SIGTERM, wait up to *timeout*, then SIGKILL. Return True if gone.

    *sleep_fn* lets a caller that owns an event loop pump it instead of
    sleeping.  *is_alive* lets a caller keep its own rule for "alive".
    """
    if sleep_fn is None:
        sleep_fn = time.sleep
    if is_alive is None:
        is_alive = is_pid_alive
    if not is_alive(pid):
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except OSError:
        pass

    waited = 0.0
    interval = _POLL_INTERVAL
    while is_alive(pid) and waited < timeout:
        sleep_fn(interval)
        waited += interval

    if is_alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            return True
        except OSError:
            pass
        sleep_fn(_POLL_INTERVAL)

    return not is_alive(pid)


def step_group_id(pid):
    """Return *pid*'s process group when the group is its own, else None.

    A process that leads no group shares one with its parent — possibly the
    caller's own — so it is never signalled as a group.
    """
    try:
        pgid = os.getpgid(pid)
    except OSError:
        return None
    if pgid != pid or pgid == os.getpgrp():
        return None
    return pgid


def signal_group(pgid, sig):
    """Send *sig* to every process in group *pgid*.

    Return False when no such group exists, so nothing was left to signal.
    Any other failure propagates: the caller names the run that could not
    stop.
    """
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        return False
    return True


def group_members(pgid):
    """Describe every live process in group *pgid*.

    Return ``(pid, name, state, wait_channel)`` tuples.  A zombie counts as
    gone: it holds no file, lock or device, no signal can reach it, and it
    only waits to be reaped by its parent.
    """
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return []
    except OSError:
        pass  # A member of another user blocks the probe, not the listing.
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    members = []
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "rb") as fh:
                data = fh.read()
        except OSError:
            continue  # Exited since the listing.
        # comm may hold spaces and parentheses; the state follows the last.
        end = data.rfind(b")")
        if end == -1:
            continue
        fields = data[end + 1 :].split()
        # fields: state, ppid, pgrp, session, ...
        if len(fields) < 4:
            continue
        try:
            if int(fields[2]) != pgid:
                continue
        except ValueError:
            continue
        state = fields[0].decode("ascii", "replace")
        if state == "Z":
            continue
        name = data[data.find(b"(") + 1 : end].decode("ascii", "replace")
        members.append((int(entry), name, state, _wait_channel(entry)))
    return members


def _wait_channel(pid):
    """Return where the kernel has *pid* waiting, or "unknown"."""
    try:
        with open(f"/proc/{pid}/wchan", "r") as fh:
            return fh.read().strip() or "unknown"
    except OSError:
        return "unknown"


def kill_warning(host):
    """Return the log line for the moment SIGKILL follows an ignored SIGTERM."""
    return (
        f"WARN: Step processes did not stop on {host} "
        f"after {KILL_AFTER_SECONDS:g}s; sending SIGKILL"
    )


def survivor_warnings(host, members):
    """Return the log lines naming the processes a stop could not end."""
    names = ", ".join(f"{pid} {name}" for pid, name, _state, _wait in members)
    lines = [f"WARN: Step processes still stopping on {host} after {BOUND_SECONDS:g}s: {names}"]
    for pid, name, state, wait_channel in members:
        lines.append(f"WARN: {host}: pid {pid} ({name}) state {state}, wait {wait_channel}")
    return lines
