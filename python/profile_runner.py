#!/usr/bin/env python3
"""Profile runner: runs one saved profile step by step.

Usage:
    python3 profile_runner.py run <profile_name> [--ignore-schedule]

cron starts scheduled runs; the GUI's Run Now button and operators add
--ignore-schedule.  A run is interactive when it has an answer channel (the
GUI's numbered-prompt protocol, or a terminal on stdin) and headless
otherwise; see _run_is_interactive.
"""

import codecs
import fcntl
import json
import os
import re
import select
import selectors
import shlex
import signal
import subprocess
import sys
import time
import traceback
from contextlib import nullcontext
from datetime import datetime, timezone

import paths

_script_dir = os.path.dirname(os.path.abspath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

import process_control
import session_log
from backup_history import _parse_human_size, add_history_entry, build_entry
from command_builders import (
    _PV_RATE_RE,
    BashStep,
    _diagnose_rsync_failure,
    _dryrun_assignments,
)
from command_builders import (
    build_backup_prune_command as _build_backup_prune_command,
)
from command_builders import (
    build_post_backup_command as _build_post_backup_command,
)
from command_builders import (
    build_pre_backup_command as _build_pre_backup_command,
)
from command_builders import (
    build_rsync_command as _build_rsync_command,
)
from command_builders import (
    build_send_receive_command as _build_send_receive_command,
)
from command_builders import (
    parse_rsync_endpoint as _parse_rsync_endpoint,
)
from command_builders import (
    prepare_rsync_destination as _prepare_rsync_destination,
)
from command_builders import (
    resolve_rsync_rate as _resolve_rsync_rate,
)
from command_builders import (
    rsync_endpoint_problem as _rsync_endpoint_problem,
)
from config_core import get_paths_config, load_config, prune_old_logs
from cron_manager import _match_weekday_ordinal, _parse_weekday, converge_scheduler_files
from feature_config import (
    generate_offsite_snapshot_name,
    generate_snapshot_name,
    get_managed_pool_names,
    get_offsite_candidate_names,
    pool_name_from_endpoint,
    remove_snapfile,
)
from input_channel import ACK_REASON_UNANSWERED, LINE_END_RE, REQ, parse_marker
from logging_config import get_log_hostname, log_msg, session_log_context
from notifications import notify_run_finished
from offsite_runner import build_offsite_step_command, detect_offsite_pool, detect_offsite_pools
from profile_manager import list_profiles, load_profile
from profile_validation import validate_profiles
from restore_runner import build_restore_command, compute_restore_params
from scrub_manager import (
    ScrubQueue,
    attach_step_scrub_callbacks,
    get_all_pool_scrub_states,
)
from zfs_repository import ZfsRepository, is_dataset_encrypted

# Directory for per-profile advisory locks. Override for testing.
PROFILE_LOCK_DIR = os.environ.get("ZFSUTILITIES_PROFILE_LOCK_DIR", paths.get_profile_lock_dir())

# How long to wait for an already-running instance of the same profile before
# giving up. Overridable via environment so no host-specific value is hard-coded.
PROFILE_LOCK_TIMEOUT = float(os.environ.get("ZFSUTILITIES_PROFILE_LOCK_TIMEOUT", "600.0"))

# How long bash ZFS steps invoked by this runner should wait for a dataset lock
# in headless mode before aborting. Passed in every mode: an interactive run
# that stops being answered falls back to this wait for its lock conflicts.
HEADLESS_LOCK_WAIT_SECONDS = int(os.environ.get("ZFSUTILITIES_HEADLESS_LOCK_WAIT_SECONDS", "600"))


def _input_hold_timeout_from_env(default=600):
    """Seconds a held question waits before the run continues unattended.

    Read from ZFSUTILITIES_INPUT_HOLD_TIMEOUT so no site value is hard-coded.
    Zero, a negative number, or text that is not an integer leaves the held
    question unbounded.
    """
    raw = os.environ.get("ZFSUTILITIES_INPUT_HOLD_TIMEOUT")
    if raw is None:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


# Only GUI-attached runs (Run Now) carry this to their steps; the tab Run
# buttons leave it unset, so their held questions wait as before.
INPUT_HOLD_TIMEOUT = _input_hold_timeout_from_env()

# Exit code for a run cancelled by the operator (Dashboard Cancel, or
# SIGTERM/SIGINT to the runner). 125 sits outside rsync's 0-35 exit-code
# range, the bash tooling's codes, and the rc=9 headless lock-abort, so
# callers can tell a cancellation from a failure.
PROFILE_CANCELLED_RC = 125

# Set by the SIGTERM/SIGINT handler and observed between steps, in the
# profile-lock wait loop, and at run completion.
_cancel_requested = False

# The step subprocess currently running. Steps are spawned in their own
# process group so the cancel handler can terminate the wrapper and its
# pipeline children together.
_current_step_process = None

# Job name recorded as the caller of every dataset lock this run's steps
# take (ZFSLOCK_CALLER), so a held or blocking lock names the profile
# instead of the helper script that happened to take it. main() sets it
# once the profile is loaded; None outside a run.
_lock_caller = None

# When the cancel's SIGTERM went out (None until then), and whether its
# SIGKILL has followed.  _read_step_output watches the step from there.
_cancel_at = None
_kill_sent = False


def _handle_cancel_signal(signum, frame):
    """SIGTERM/SIGINT: request cancellation and stop the in-flight step."""
    global _cancel_requested, _cancel_at, _kill_sent
    _cancel_requested = True
    _cancel_at = time.monotonic()
    _kill_sent = False
    process = _current_step_process
    if process is not None:
        try:
            # The child is a session/group leader (start_new_session), so
            # its pid names the whole pipeline (bash + rsync/tee/zfs).
            process_control.signal_group(process.pid, signal.SIGTERM)
        except OSError:
            pass


def _read_step_output(process, step, session_log_file):
    """Relay a step's merged output until its pipe ends; bound a cancel's wait.

    Return the step's exit code and its rsync lines, or None for the code
    when processes outlived the stop bound.  Their pipe would never reach
    EOF, so the run reports them and lets them go instead of hanging.

    The pipe ends only when every process holding it has exited, so a plain
    read waits for a stuck zfs as long as the kernel does.  Each read is
    timed instead: after a cancel, the step's process group is checked on
    every wake-up, SIGKILL follows an ignored SIGTERM, and the run moves on
    at the bound.

    Every complete line is relayed to the launcher (see
    ``_relay_to_launcher``).  A line that is an input-hold marker is
    recorded in the session log in words (see ``_note_input_marker``) and
    is not written raw.
    """
    global _kill_sent
    host = get_log_hostname()
    step_lines = [] if step.is_rsync else None
    # Held questions of this step: a uuid maps to the time it was announced.
    held = {}
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    pending = ""
    fd = process.stdout.fileno()
    os.set_blocking(fd, False)

    def emit(line):
        global _last_log_size_check
        # Deliberate passthrough: the profile's step output goes to this
        # process's stderr, where the launcher's pipe reads it.  A Run Now
        # launcher reads it through the relay, which also survives a
        # launcher that went away.
        _relay_to_launcher(line)
        marker = parse_marker(line)
        if marker is not None:
            # The marker itself reached the launcher through the relay and
            # is not written to the session log; the plain-language line
            # that explains the wait or the answer is.
            _note_input_marker(*marker, session_log_file=session_log_file, held=held)
            return
        if step.is_rsync:
            step_lines.append(line)
        # pv progress lines update the GUI status bar via stderr but are
        # not written to the session log, avoiding one line per second in
        # the log file.
        if not _PV_RATE_RE.search(line):
            session_log.write_raw_line(session_log_file, line)
            _, _last_log_size_check = session_log.maybe_truncate_session_log(
                session_log_file,
                _last_log_size_check,
                interval=_PROFILE_LOG_SIZE_CHECK_INTERVAL,
            )

    with selectors.DefaultSelector() as readable:
        readable.register(process.stdout, selectors.EVENT_READ)
        while True:
            if _cancel_at is not None:
                elapsed = time.monotonic() - _cancel_at
                members = process_control.group_members(process.pid)
                if members and elapsed >= process_control.KILL_AFTER_SECONDS and not _kill_sent:
                    _kill_sent = True
                    log_msg(process_control.kill_warning(host))
                    try:
                        process_control.signal_group(process.pid, signal.SIGKILL)
                    except OSError:
                        pass
                if members and elapsed >= process_control.BOUND_SECONDS:
                    for line in process_control.survivor_warnings(host, members):
                        log_msg(line)
                    return None, step_lines
            if not readable.select(0.25):
                continue
            try:
                data = os.read(fd, 65536)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not data:
                break
            lines = LINE_END_RE.split(pending + decoder.decode(data))
            pending = lines.pop()
            for line in lines:
                emit(line)
    tail = pending + decoder.decode(b"", final=True)
    if tail:
        emit(tail)
    return process.wait(), step_lines


def _install_cancel_handlers():
    """Install the graceful-cancellation signal handlers."""
    signal.signal(signal.SIGTERM, _handle_cancel_signal)
    signal.signal(signal.SIGINT, _handle_cancel_signal)


# Regex: received\s+(\S+)\s+stream\s+in\s+([\d.]+)\s+seconds
# Purpose: Match the final summary line emitted by `zfs receive` on stderr,
#          which reports actual bytes received and elapsed time.
# Group 1: Human-readable size  e.g. "312B", "1.23GiB", "5.00M"
# Group 2: Elapsed seconds      e.g. "0.25", "1234.56"
# Examples:
#   "received 312B stream in 0.25 seconds (1.20K/sec)" -> match
#   "received 1.23GiB stream in 45.67 seconds" -> match
#   "sending tank/data@snap" -> no match
_ZFS_RECEIVED_RE = re.compile(r"received\s+(\S+)\s+stream\s+in\s+([\d.]+)\s+seconds")


def _parse_bytes_from_log(path):
    """Read a session log and sum all `zfs receive` byte counts.

    Returns total bytes as an int.  Returns 0 if the file is missing
    or unreadable.
    """
    if not path or not os.path.isfile(path):
        return 0
    total = 0
    try:
        with open(path, "r", errors="replace") as fh:
            for line in fh:
                m = _ZFS_RECEIVED_RE.search(line)
                if m:
                    total += _parse_human_size(m.group(1))
    except OSError:
        pass
    return total


def _check_weekday_ordinal(weekday_field):
    """Return True if today matches the weekday field, including any #n/#L suffix.

    Standard cron ignores weekday ordinals, so profile_runner.py applies this
    guard at runtime. A plain weekday value (no '#') always matches.
    """
    if "#" not in weekday_field:
        return True
    try:
        base, specs = _parse_weekday(weekday_field)
    except ValueError:
        return False
    today = datetime.now(tz=timezone.utc).astimezone()
    wd = today.weekday() + 1  # cron: 0=Sun, 1=Mon; python: 0=Mon
    if today.weekday() == 6:
        wd = 0
    if int(base) != wd:
        return False
    return _match_weekday_ordinal(today, wd, specs)


def acquire_profile_lock(profile_name, timeout=1.0, log_file=None):
    """Acquire an exclusive advisory lock for *profile_name*.

    Creates the lock directory and lock file if needed. Returns a tuple
    (fd, lock_path) on success, or (None, lock_path) if the lock is already
    held by another process and the timeout expires.

    While waiting, a sibling ``<profile>.waiting`` file is written so the
    Dashboard can show the profile as "Waiting for profile lock". The waiting
    file is removed as soon as the lock is acquired or the timeout expires.

    If *log_file* is provided, it is recorded in the lock metadata so the
    Dashboard can jump directly to the running profile's session log.
    """
    os.makedirs(PROFILE_LOCK_DIR, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", profile_name)
    lock_path = os.path.join(PROFILE_LOCK_DIR, f"{safe}.lock")
    waiting_path = os.path.join(PROFILE_LOCK_DIR, f"{safe}.waiting")
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    flags = fcntl.LOCK_EX | fcntl.LOCK_NB

    timestamp = datetime.now(tz=timezone.utc).astimezone().isoformat(timespec="seconds")
    metadata = {
        "profile": profile_name,
        "pid": os.getpid(),
        "started": timestamp,
    }
    if log_file:
        metadata["log_file"] = log_file

    def _write_waiting_file():
        try:
            with open(waiting_path, "w") as f:
                f.write(json.dumps(metadata) + "\n")
        except OSError:
            pass

    def _remove_waiting_file():
        try:
            os.unlink(waiting_path)
        except OSError:
            pass

    if timeout is None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError:
            os.close(fd)
            _remove_waiting_file()
            raise
        _remove_waiting_file()
        try:
            with open(lock_path, "w") as f:
                f.write(json.dumps(metadata) + "\n")
        except OSError:
            pass
        return fd, lock_path

    deadline = time.time() + max(0.0, float(timeout))
    acquired = False
    notified = False
    while True:
        try:
            fcntl.flock(fd, flags)
            acquired = True
            break
        except (BlockingIOError, OSError):
            if _cancel_requested:
                break
            if timeout > 0 and not notified:
                log_msg(
                    f"INFO: Profile '{profile_name}' is already running; "
                    "waiting for it to finish..."
                )
                _write_waiting_file()
                notified = True
            if time.time() >= deadline:
                break
            time.sleep(0.05)

    if not acquired:
        os.close(fd)
        _remove_waiting_file()
        return None, lock_path

    _remove_waiting_file()
    try:
        with open(lock_path, "w") as f:
            f.write(json.dumps(metadata) + "\n")
    except OSError:
        pass

    return fd, lock_path


def _other_profile_locks_held():
    """Return True when any OTHER process holds a profile lock.

    Probes every ``*.lock`` file in the profile lock directory with the
    same non-blocking flock idiom ``acquire_profile_lock`` uses: a probe
    that cannot take the lock means a live holder. Lock files whose
    metadata names THIS process are skipped (a probe of our own lock
    fails against our own holder). Anything unreadable counts as not
    held — the caller only uses this to keep waiting, and a wrong "not
    held" simply falls back to the ordinary idle timeout.
    """
    try:
        lock_files = [name for name in os.listdir(PROFILE_LOCK_DIR) if name.endswith(".lock")]
    except OSError:
        return False
    for name in lock_files:
        lock_path = os.path.join(PROFILE_LOCK_DIR, name)
        try:
            with open(lock_path) as fh:
                metadata = json.load(fh)
            if metadata.get("pid") == os.getpid():
                continue
        except (OSError, ValueError):
            pass
        try:
            fd = os.open(lock_path, os.O_RDWR)
        except OSError:
            continue
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            return True
        finally:
            os.close(fd)
    return False


def _unattended_marker_path(lock_path):
    """Return the unattended marker that belongs to the lock file *lock_path*.

    A sibling of the lock, like the ``.waiting`` file: its presence tells
    the step-side prompt helpers the operator stopped answering this run.
    """
    return f"{lock_path.removesuffix('.lock')}.unattended"


def _reset_unattended_marker(lock_path):
    """Remove a stale unattended marker for *lock_path* and return its path.

    A marker left by an interrupted earlier run would silence this run's
    questions from the first one, so it is cleared once the profile lock is
    ours and no other run can own it.
    """
    marker = _unattended_marker_path(lock_path)
    try:
        os.unlink(marker)
    except OSError:
        pass
    return marker


def release_profile_lock(fd, lock_path):
    """Release a profile lock and close its file descriptor."""
    if fd is None:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass
    # Best-effort cleanup of the lock file and of the unattended marker that
    # is its sibling; failure is harmless.
    for stale in (lock_path, _unattended_marker_path(lock_path)):
        try:
            if os.path.exists(stale):
                os.unlink(stale)
        except OSError:
            pass


_session_log_file = None
_session_start_time = None
_last_log_size_check = 0.0

# How often to check the session log size while a profile is running.
_PROFILE_LOG_SIZE_CHECK_INTERVAL = session_log._LOG_SIZE_CHECK_INTERVAL

# Log path used on the source host for pull-step rsync output in headless mode.
_REMOTE_RSYNC_LOG_PATH = paths.get_rsync_pull_log_path()

# Set by main() for a GUI-attached run: the per-run file whose presence tells
# the step-side prompt helpers that the operator stopped answering. None in
# every other launch, so only Run Now carries a bound on held questions.
_unattended_marker = None


def _run_is_attached():
    """Return True when the launcher attached the numbered-prompt protocol."""
    return os.environ.get("ZFSUTILITIES_INPUT_HOLD") == "Y"


def _run_is_interactive():
    """Return True when an operator can answer this run's questions.

    The answer channel is the GUI's (``ZFSUTILITIES_INPUT_HOLD=Y``: the
    numbered-prompt protocol on a pseudo-terminal it owns) or a real
    terminal on this process's own stdin.  Without either the run is
    headless: its steps get no stdin to wait on (see _run_command).
    """
    if _run_is_attached():
        return True
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError, OSError):
        # stdin exists but is closed or unusable: nobody can answer through it.
        return False


def _note_input_marker(kind, uuid, text, session_log_file, held):
    """Record a relayed input-hold marker in the session log.

    The marker itself has already gone to this process's stderr for the GUI
    to intercept and never reaches the session log.  These lines do, so the
    log explains a wait and its outcome without the side channel.  *held*
    maps a held question's uuid to the time it was announced.
    """
    if kind == REQ:
        held[uuid] = time.monotonic()
        session_log.write_raw_line(session_log_file, f"INFO: Waiting on the operator: {text or ''}")
        return
    since = held.pop(uuid, None)
    # An unanswered release is reported by the step's own WARN that follows.
    if text == ACK_REASON_UNANSWERED:
        return
    waited = f" after {int(time.monotonic() - since)}s" if since is not None else ""
    log_msg(f"VERB: Operator answered{waited}")


def _run_command(step, session_log_file=None):
    global _current_step_process
    if step.pre_callback is not None:
        try:
            step.pre_callback()
        except Exception as exc:
            log_msg(f"WARN: Pre-step callback failed: {exc}")
    try:
        log_msg(f"INFO: {step.description}")
        log_msg(f"DEBUG: {' '.join(shlex.quote(str(c)) for c in step.command)}")
        env = os.environ.copy()
        interactive = _run_is_interactive()
        if not interactive:
            env["ZFSUTILITIES_HEADLESS"] = "Y"
        env["ZFSLOCK_HEADLESS_WAIT_SECONDS"] = str(HEADLESS_LOCK_WAIT_SECONDS)
        if _lock_caller:
            env["ZFSLOCK_CALLER"] = _lock_caller
        if _unattended_marker:
            env["ZFSUTILITIES_INPUT_HOLD_TIMEOUT"] = str(INPUT_HOLD_TIMEOUT)
            env["ZFSUTILITIES_UNATTENDED_MARKER"] = _unattended_marker
        if session_log_file:
            env["ZFSUTILITIES_LOG_FILE"] = session_log_file
            env["ZFSUTILITIES_LOG_INHERIT"] = "Y"
        try:
            process = subprocess.Popen(
                step.command,
                # An interactive run passes its answer channel on by
                # inheritance; a headless run gives its step nothing to wait on.
                stdin=None if interactive else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                env=env,
                start_new_session=True,
            )
            _current_step_process = process
            # Collect merged stdout/stderr for rsync steps so we can diagnose
            # common failure modes (e.g., rc=24 "vanished source files").
            with process.stdout:
                returncode, step_lines = _read_step_output(process, step, session_log_file)
            if returncode is None:
                log_msg("WARN: Step cancelled with processes still running; moving on")
                return PROFILE_CANCELLED_RC
            if interactive and returncode == -signal.SIGHUP:
                # Every step is a session leader, so the terminal on its stdin
                # is its controlling terminal: when the launcher's end of that
                # terminal closes (the GUI died), the kernel hangs the step up
                # before any read can fail. The step's exit cleanup has run;
                # this is the closed answer channel, and the run says so.
                _launcher_went_away()
                log_msg("FATAL: Step ended on hangup; its terminal is gone")
                returncode = 9
            elif interactive and not _launcher_gone and _reader_is_gone(2):
                # The step ended without another line to relay, and nobody
                # reads this process's stderr any more.
                _launcher_went_away()
            if returncode != 0:
                if _cancel_requested:
                    log_msg(f"WARN: Step terminated by cancellation (rc={returncode})")
                else:
                    log_msg(f"WARN: Step exited with rc={returncode}")
                    if step.is_rsync:
                        diagnosis = _diagnose_rsync_failure(returncode, step_lines)
                        if diagnosis:
                            message = f"WARN: {step.description} failed: {diagnosis}"
                            # Log-wrapped steps ship their full output to the
                            # rsync log; name it so the operator knows where the
                            # complete transfer record lives (only when rsync ran
                            # and produced output — an empty capture means the
                            # setup ssh failed and the log got nothing).
                            location = (step.metadata or {}).get("rsync_output_location")
                            if location and step_lines:
                                message += f" (full rsync output: {location})"
                            log_msg(message)
            return returncode
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            log_msg(f"WARN: Error running step: {e}")
            return 1
        finally:
            _current_step_process = None
    finally:
        if step.post_callback is not None:
            try:
                step.post_callback()
            except Exception as exc:
                log_msg(f"WARN: Post-step callback failed: {exc}")


def _run_step_list(steps, session_log_file=None):
    max_rc = 0
    for step in steps:
        if _cancel_requested:
            log_msg("FATAL: Profile cancelled by operator — aborting before next step")
            return PROFILE_CANCELLED_RC
        rc = _run_command(step, session_log_file=session_log_file)
        if rc == 9:
            if _run_is_interactive():
                # The step's own FATAL or WARN line above says which: an
                # abort chosen at a prompt, or a prompt whose channel closed.
                log_msg("FATAL: Step aborted (operator choice or closed input channel; rc=9)")
            else:
                log_msg("FATAL: Operation aborted due to lock conflict in headless mode.")
            return rc
        if rc != 0:
            if step.fatal:
                log_msg("FATAL: Aborting run because step failed")
                return rc
            max_rc = max(max_rc, rc)
    return max_rc


def _log_scope_warnings(profile):
    """Validate the current profile against saved profiles and log warnings."""
    profile_name = profile.get("profile_name", "")
    try:
        profiles = list_profiles()
    except Exception as exc:
        log_msg(f"VERB: Could not list profiles for scope validation: {exc}")
        return
    names = {p.get("profile_name") for p in profiles}
    if profile_name and profile_name not in names:
        profiles.append(profile)
    for warning in validate_profiles(profiles):
        if profile_name and profile_name in warning:
            log_msg(f"WARN: {warning}")


def _managed_pools(config):
    """Managed pool names (registered AND online) for run-time gating.

    "Online" is the Pools tab's meaning: imported, any health. A listing
    failure degrades to no managed pools — items are then skipped, never
    run unverified.
    """
    online = []
    try:
        result = subprocess.run(
            ["zpool", "list", "-H", "-o", "name"],
            capture_output=True,
            text=True,
            errors="replace",
            check=True,
            timeout=30,
        )
        online = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    except (subprocess.SubprocessError, OSError) as e:
        log_msg(f"WARN: Could not list pools: {e}")
    return set(get_managed_pool_names(config, online))


def _endpoint_pool_unmanaged(endpoint, managed):
    """Return the endpoint's pool name when it is NOT managed, else None."""
    pool = pool_name_from_endpoint(endpoint)
    if pool and pool not in managed:
        return pool
    return None


def _skip_non_managed_step(source, dest, managed):
    """True (after WARN) when either step endpoint names a non-managed pool.

    Scheduled profiles give unregistered-or-offline pools the skip + WARN
    treatment; the rest of the profile still runs.
    """
    for endpoint in (source, dest):
        pool = _endpoint_pool_unmanaged(endpoint, managed)
        if pool:
            log_msg(f"WARN: Pool '{pool}' unregistered or offline — step skipped")
            return True
    return False


def run_backup_profile(profile, config, parent_dir, session_log_file=None):
    _log_scope_warnings(profile)
    cfg = profile["config"]
    dryrun = profile.get("dry_run", False)
    if dryrun:
        log_msg("INFO: Dry run mode enabled — no changes will be made")
    variables = cfg["variables"]
    label = variables.get("label", "dailybackup").strip() or "dailybackup"
    nextsnap = generate_snapshot_name(label)
    log_msg(f"INFO: Backup snapshot: {nextsnap}")
    steps = []

    if cfg.get("pre_backup_script_enabled", False):
        script = cfg.get("pre_backup_script", "").strip()
        if script:
            if dryrun:
                log_msg("INFO: Dry-run: Would run pre-backup command")
            else:
                steps.append(_build_pre_backup_command(script))

    if cfg.get("pull_steps_active", True):
        active_pulls = [
            (s["source"], s["dest"], s.get("excludes", []))
            for s in cfg.get("pull_steps", [])
            if s.get("active")
        ]
    else:
        active_pulls = []
        log_msg("INFO: Pull steps disabled by user; skipping")

    done_hosts = set()
    refused = False
    # One rate for every transfer in the job: each rsync step resolves it
    # against the enclosure caps of the pools it touches, and the
    # send/receive engine does the same for its own transfers.
    activity_rate = variables.get("transfer_rate_limit", "")
    repository = ZfsRepository()

    for source, dest, excludes in active_pulls:
        # Before the step is parsed or built: an endpoint naming a user the
        # step cannot connect as would otherwise fail inside ssh, silently.
        endpoint_problem = _rsync_endpoint_problem(source, dest)
        if endpoint_problem:
            log_msg(f"WARN: Skipping {source} -> {dest}: {endpoint_problem}")
            refused = True
            continue
        src_host, src_path = _parse_rsync_endpoint(source)
        if src_host is None and src_path.startswith("/mnt/"):
            mount_path = src_path.rstrip("/")
            if not os.path.ismount(mount_path):
                log_msg(f"WARN: Skipping {source} -> {dest}: {mount_path} is not mounted")
                continue
            try:
                os.listdir(mount_path)
            except OSError:
                log_msg(f"WARN: Skipping {source} -> {dest}: {mount_path} is not accessible")
                continue
        if not _prepare_rsync_destination(source, dest, dryrun):
            refused = True
            continue
        if dryrun:
            log_msg(f"INFO: Dry-run: Would rsync {source} -> {dest}")
            continue
        # None after the WARN that skips the step (an invalid rate).
        rate_limit = _resolve_rsync_rate(source, dest, activity_rate, repository)
        if rate_limit is None:
            refused = True
            continue
        steps.append(
            _build_rsync_command(
                source,
                dest,
                remote_log_path=_REMOTE_RSYNC_LOG_PATH,
                excludes=excludes,
                rate_limit=rate_limit,
            )
        )

    # Optional ZFS keys backup
    zfs_keys_path = cfg.get("zfs_keys_path", "").strip()
    zfs_keys_dest = cfg.get("zfs_keys_dest", "").strip()
    keys_endpoint_problem = (
        _rsync_endpoint_problem(zfs_keys_path, zfs_keys_dest)
        if zfs_keys_path and zfs_keys_dest
        else ""
    )
    if keys_endpoint_problem:
        log_msg(
            f"WARN: Skipping ZFS keys {zfs_keys_path} -> {zfs_keys_dest}: {keys_endpoint_problem}"
        )
        refused = True
    elif zfs_keys_path and zfs_keys_dest:
        keys_dest_ok = _prepare_rsync_destination(zfs_keys_path, zfs_keys_dest, dryrun)
        src_host, src_path = _parse_rsync_endpoint(zfs_keys_path)
        if src_host not in done_hosts:
            done_hosts.add(src_host)
        if src_host is None and src_path.startswith("/mnt/"):
            mount_path = src_path.rstrip("/")
            if not os.path.ismount(mount_path):
                log_msg(
                    f"WARN: Skipping ZFS keys {zfs_keys_path} -> {zfs_keys_dest}: "
                    f"{mount_path} is not mounted"
                )
            else:
                try:
                    os.listdir(mount_path)
                except OSError:
                    log_msg(
                        f"WARN: Skipping ZFS keys {zfs_keys_path} -> {zfs_keys_dest}: "
                        f"{mount_path} is not accessible"
                    )
                else:
                    if not is_dataset_encrypted(zfs_keys_dest):
                        log_msg(
                            "WARN: Skipping ZFS keys backup — destination is not "
                            "encrypted. Set zfs_keys_dest to an encrypted dataset."
                        )
                    elif not keys_dest_ok:
                        refused = True
                    elif dryrun:
                        log_msg(f"INFO: Dry-run: Would rsync {zfs_keys_path} -> {zfs_keys_dest}")
                    else:
                        # None after the WARN that skips the step (an invalid rate).
                        rate_limit = _resolve_rsync_rate(
                            zfs_keys_path, zfs_keys_dest, activity_rate, repository
                        )
                        if rate_limit is None:
                            refused = True
                        else:
                            steps.append(
                                _build_rsync_command(
                                    zfs_keys_path,
                                    zfs_keys_dest,
                                    remote_log_path=_REMOTE_RSYNC_LOG_PATH,
                                    rate_limit=rate_limit,
                                )
                            )
        else:
            if not is_dataset_encrypted(zfs_keys_dest):
                log_msg(
                    "WARN: Skipping ZFS keys backup — destination is not "
                    "encrypted. Set zfs_keys_dest to an encrypted dataset."
                )
            elif not keys_dest_ok:
                refused = True
            elif dryrun:
                log_msg(f"INFO: Dry-run: Would rsync {zfs_keys_path} -> {zfs_keys_dest}")
            else:
                # None after the WARN that skips the step (an invalid rate).
                rate_limit = _resolve_rsync_rate(
                    zfs_keys_path, zfs_keys_dest, activity_rate, repository
                )
                if rate_limit is None:
                    refused = True
                else:
                    steps.append(
                        _build_rsync_command(
                            zfs_keys_path,
                            zfs_keys_dest,
                            remote_log_path=_REMOTE_RSYNC_LOG_PATH,
                            rate_limit=rate_limit,
                        )
                    )

    pause_scrubs = cfg.get("pause_scrubs", False)
    managed = _managed_pools(config)
    ran_sr = []
    for step in cfg.get("send_receive_steps", []):
        if step.get("active"):
            if _skip_non_managed_step(step["source"], step["dest"], managed):
                continue
            sr_step = _build_send_receive_command(
                step["source"],
                step["dest"],
                variables,
                parent_dir,
                nextsnap,
                dryrun=dryrun,
            )
            attach_step_scrub_callbacks(
                sr_step,
                step["source"],
                step["dest"],
                enabled=pause_scrubs,
                dry_run=dryrun,
            )
            steps.append(sr_step)
            ran_sr.append((step["source"], step["dest"]))

    post = cfg.get("post_steps", {})
    if post.get("run_retention", False):
        # Prune only the pairs whose send/receive steps actually ran.
        active_sr = ran_sr
        if active_sr:
            log_msg(
                f"VERB: Prune step restricted to the {len(active_sr)} send/receive "
                "step(s)' source and destination datasets (derived at prune time)."
            )
            steps.append(
                _build_backup_prune_command(parent_dir, label, active_sr, variables, dryrun=dryrun)
            )
        else:
            log_msg(
                "INFO: No active send/receive steps; skipping prune step "
                "(no new snapshots to prune)."
            )

    if not steps:
        log_msg("FATAL: No active steps to run")
        return 1

    fatal_rc = _run_step_list(steps, session_log_file=session_log_file)
    if refused and fatal_rc == 0:
        # A fenced-out destination is the same failure class the rsync step
        # itself would have reported, so the run still counts as failed.
        fatal_rc = 11

    # If the only failures were non-fatal warnings, still remove snapfile.
    if post.get("remove_snapfile", True) and fatal_rc == 0:
        if dryrun:
            log_msg("INFO: Dry-run: Skipping snapfile cleanup (preserved for real run)")
        else:
            remove_snapfile()
            log_msg("DEBUG: Removed snapshot file")

    # Post-backup script (always runs if enabled, even after a fatal error)
    if cfg.get("post_backup_script_enabled", False):
        script = cfg.get("post_backup_script", "").strip()
        if script:
            if dryrun:
                log_msg("INFO: Dry-run: Would run post-backup command")
            else:
                rc = _run_command(
                    _build_post_backup_command(script),
                    session_log_file=session_log_file,
                )
                if rc != 0:
                    log_msg(f"WARN: Post-backup command exited with rc={rc}")

    return fatal_rc


def run_offsite_profile(profile, config, parent_dir, session_log_file=None):
    _log_scope_warnings(profile)
    cfg = profile["config"]
    dryrun = profile.get("dry_run", False)
    if dryrun:
        log_msg("INFO: Dry run mode enabled — no changes will be made")
    variables = cfg["variables"]
    nextsnap = generate_offsite_snapshot_name()
    log_msg(f"INFO: Offsite snapshot: {nextsnap}")
    candidates = get_offsite_candidate_names(config)
    offsite_pool = detect_offsite_pool(candidates)
    if offsite_pool is None:
        log_msg("FATAL: No offsite pool online.")
        return 1
    log_msg(f"INFO: Offsite pool: {offsite_pool}")
    steps = []

    pause_scrubs = cfg.get("pause_scrubs", False)
    managed = _managed_pools(config)
    for step in cfg.get("steps", []):
        if not step.get("active"):
            continue
        if _skip_non_managed_step(step["source"], step["dest"], managed):
            continue
        source = step["source"]
        dest = step["dest"].replace("<offsite>", offsite_pool)
        offsite_step = build_offsite_step_command(
            source,
            dest,
            variables,
            parent_dir,
            nextsnap,
            step.get("includes", ""),
            step.get("excludes", ""),
            dryrun=dryrun,
        )
        attach_step_scrub_callbacks(
            offsite_step,
            source,
            dest,
            enabled=pause_scrubs,
            dry_run=dryrun,
        )
        steps.append(offsite_step)

    if not steps:
        log_msg("FATAL: No active steps to run")
        return 1
    return _run_step_list(steps, session_log_file=session_log_file)


def run_restore_profile(profile, config, parent_dir, session_log_file=None):
    cfg = profile["config"]
    dryrun = profile.get("dry_run", False)
    if dryrun:
        log_msg("INFO: Dry run mode enabled — no changes will be made")
    source = cfg.get("source", "").strip()
    dest = cfg.get("dest", "").strip()
    if not source or not dest:
        log_msg("FATAL: Source and destination must be specified")
        return 1
    managed = _managed_pools(config)
    for endpoint in (source, dest):
        pool = _endpoint_pool_unmanaged(endpoint, managed)
        if pool:
            log_msg(f"WARN: Pool '{pool}' unregistered or offline — restore skipped")
            return 1
    removequalifiers, destfs = compute_restore_params(source, dest)
    restore_step = build_restore_command(
        source,
        removequalifiers,
        destfs,
        parent_dir,
        cfg.get("variables", {}),
        dryrun=dryrun,
        recursive=cfg.get("recursive", False),
    )
    attach_step_scrub_callbacks(
        restore_step,
        source,
        dest,
        enabled=cfg.get("pause_scrubs", False),
        dry_run=dryrun,
    )
    rc = _run_command(
        restore_step,
        session_log_file=session_log_file,
    )
    if rc != 0:
        log_msg("FATAL: Aborting restore because step failed")
    return rc


def run_retention_profile(profile, config, parent_dir, session_log_file=None):
    cfg = profile["config"]
    dryrun = profile.get("dry_run", False)
    if dryrun:
        log_msg("INFO: Dry run mode enabled — no changes will be made")
    label = cfg.get("prune_label", "dailybackup").strip() or "dailybackup"
    pools = cfg.get("prune_pools", [])
    if not pools:
        log_msg("FATAL: No pools selected for pruning")
        return 1

    # Expand <offsite> to all online offsite-candidate pools.
    expanded = []
    seen = set()
    offsite_pools = None
    for pool in pools:
        if pool == "<offsite>":
            if offsite_pools is None:
                offsite_pools = detect_offsite_pools(get_offsite_candidate_names(config))
            for op in offsite_pools:
                if op not in seen:
                    expanded.append(op)
                    seen.add(op)
            if not offsite_pools:
                log_msg("WARN: <offsite> selected but no offsite pool is online")
        elif pool not in seen:
            expanded.append(pool)
            seen.add(pool)
    pools = expanded
    if not pools:
        log_msg("FATAL: No pools selected for pruning after resolving <offsite>")
        return 1
    managed = _managed_pools(config)
    for pool in list(pools):
        if pool not in managed:
            log_msg(f"WARN: Pool '{pool}' unregistered or offline — skipped")
            pools.remove(pool)
    if not pools:
        log_msg("FATAL: No managed pools to prune")
        return 1

    fatal_rc = 0
    for pool in pools:
        bash_cmd = (
            f'source ~/bashinit; bashinit; mydir="{parent_dir}"; '
            f'source "$mydir/zfscleanup"; '
            f"{_dryrun_assignments(dryrun)}"
            f'autoproceed="Y"; '
            f'releaseholds="Y"; '
            f'releaseholds_tags=("offsite-*"); '
            f'cleanup "{pool}" "" "{label}"'
        )
        rc = _run_command(
            BashStep(
                ["bash", "-c", bash_cmd],
                f"Prune {pool} (label={label})",
                is_rsync=False,
                fatal=True,
            ),
            session_log_file=session_log_file,
        )
        if rc != 0:
            log_msg(f"FATAL: Prune of {pool} failed (rc={rc})")
            fatal_rc = rc
    return fatal_rc


def run_scrub_profile(profile, config, parent_dir, session_log_file=None):
    """Run a scrub profile: start scrubs on specified pools and poll until done."""
    cfg = profile["config"]
    pool_names = cfg.get("pools", [])
    simultaneous = cfg.get("simultaneous", 1)
    if not pool_names:
        log_msg("FATAL: No pools specified for scrub profile")
        return 1

    def _scrub_log(msg):
        # log_msg alone writes the session log exactly once, with the
        # standard file:line prefix: the explicit session_log_file target
        # matches the one session_log_context already points the run's
        # ZFSUTILITIES_LOG_FILE at, and log_msg writes a single target.
        # A second raw write here used to duplicate every line without
        # the prefix.
        log_msg(msg, session_log_file=session_log_file)

    managed = _managed_pools(config)
    for pool in pool_names:
        if pool not in managed:
            _scrub_log(f"WARN: Pool '{pool}' unregistered or offline — not queued")
    pool_names = [pool for pool in pool_names if pool in managed]
    if not pool_names:
        _scrub_log("FATAL: No managed pools to scrub")
        return 1
    queue = ScrubQueue(target=simultaneous)
    queue.add_pending(pool_names)
    _scrub_log(f"INFO: Scrub profile started on {len(pool_names)} pool(s), target={simultaneous}")

    max_idle_ticks = 60  # ~10 minutes at 10s interval before giving up
    idle_ticks = 0
    last_summary = None
    wait_reason = None
    timed_out = False

    while True:
        # Long-lived queue instances reload+tick as one transaction (same as
        # the GUI Pools tab / Dashboard) so changes made by another process
        # are reflected instead of being overwritten by a stale in-memory
        # copy, and this loop's own saves cannot overwrite them either. The
        # states are gathered inside the transaction: a contending ticker
        # whose verified transitions hold the lock cannot leave this call
        # reconciling against a pre-lock snapshot.
        queue.tick_locked(get_all_pool_scrub_states)
        summary = queue.summary()
        if summary != last_summary:
            _scrub_log(
                f"INFO: Scrub queue — active={summary['active']} "
                f"pending={summary['pending']} paused={summary['paused']} "
                f"finished={summary['finished']}"
            )
            last_summary = summary

        if summary["active"] == 0 and summary["pending"] == 0:
            if summary["paused"] > 0:
                # All remaining are paused, and every pause the queue
                # records is owned: another running profile (a backup's
                # scrub-pause window) resumes its own, and an operator
                # pause (Pools tab Pause button, external `zpool scrub
                # -p`) is resumed by the person who made it — production
                # 2026-12-13: the manager exited ten minutes into an
                # operator pause and the Dashboard lost its task. Keep
                # waiting without spending the idle budget; only a paused
                # entry nobody marks stays on the idle clock.
                if _other_profile_locks_held():
                    reason = "profile"
                elif queue.paused_by_user:
                    reason = "user"
                else:
                    reason = None
                if reason is not None:
                    idle_ticks = 0
                    if wait_reason != reason:
                        if reason == "profile":
                            _scrub_log("INFO: Waiting on paused scrubs; another profile running")
                        else:
                            _scrub_log(
                                "INFO: Waiting on user-paused scrubs; resume them from "
                                "the Pools tab"
                            )
                        wait_reason = reason
                else:
                    idle_ticks += 1
                    if idle_ticks >= max_idle_ticks:
                        paused_names = ", ".join(sorted(queue.paused))
                        _scrub_log(f"WARN: Scrub profile timed out; still paused: {paused_names}")
                        timed_out = True
                        break
            else:
                # All done
                break
        else:
            idle_ticks = 0
            wait_reason = None

        import time

        time.sleep(10)

    if queue.given_up:
        _scrub_log("FATAL: Scrub profile gave up on: " + ", ".join(sorted(queue.given_up)))
        return 1
    if timed_out:
        # The manager stopped waiting with scrubs still paused: the run
        # ends failed, not successful — history and notifications must
        # not label an abandoned queue "success" (production 2026-12-13
        # recorded rc=0 for exactly this exit). No "complete" line: it
        # would contradict the timeout WARN right above.
        return 1
    _scrub_log("INFO: Scrub profile complete")
    return 0


def _stdout_targets_cron_log(cron_log):
    """Return True when fd 1 points at the cron log itself.

    Pre-fence cron lines redirect the runner's merged output straight into
    the cron log (``>> cron.log 2>&1``) with no FROM_CRON marker; resolving
    /proc/self/fd/1 identifies that layout so a stale drop-in cannot keep
    flooding the log after an upgrade.  Pipes and terminals (GUI "Run Now",
    manual runs) never match.
    """
    try:
        target = os.readlink("/proc/self/fd/1")
    except OSError:
        return False
    return os.path.realpath(target) == os.path.realpath(cron_log)


# True once this process's output streams were fenced because the launcher
# that read them went away (the runner runs one profile per process).
_launcher_gone = False


def _fence_output_streams():
    """Send this process's stdout and stderr to /dev/null, at the file-descriptor level.

    No writer can re-open them afterwards: not the step-output relay, not a
    ``log_msg`` echo, not a print. Used when nothing reads the streams any
    more — a from-cron run once its session log exists, or a launcher that
    went away.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            pass
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
    finally:
        os.close(devnull)


def _reader_is_gone(fd):
    """True when nothing reads the other end of the pipe on *fd* any more."""
    poller = select.poll()
    try:
        poller.register(fd, select.POLLOUT)
        events = poller.poll(0)
    except (OSError, ValueError):
        return False
    return bool(events) and bool(events[0][1] & (select.POLLERR | select.POLLHUP))


def _launcher_went_away():
    """The launcher that read this process's streams is gone: say so and go quiet.

    From here on the session log is the run's only record. The streams are
    fenced so that no later write fails on them — the step-output relay, a
    ``log_msg`` echo, the interpreter's last flush at exit — and the WARN is
    written once per run.
    """
    global _launcher_gone
    _fence_output_streams()
    if not _launcher_gone:
        _launcher_gone = True
        log_msg("WARN: The GUI that launched this run is gone")


def _relay_to_launcher(line):
    """Copy one step line to this process's stderr, where the launcher reads it.

    The GUI shows a Run Now run through this relay and intercepts the
    input-hold markers in it. When the launcher has gone away its end of the
    pipe is closed and the write fails: the streams are then fenced (see
    ``_launcher_went_away``) and the step keeps being drained into the log.
    """
    try:
        print(line, file=sys.stderr)
    except OSError:
        _launcher_went_away()


def _silence_cron_output(session_log_file, cron_log=None):
    """Silence this process's stdout/stderr for the rest of a from-cron run.

    Cron job lines (cron_manager.generate_cron_line) launch the runner with
    ZFSUTILITIES_FROM_CRON=Y and pipe its merged output into the persistent
    cron log, whose documented purpose is failures from before the session
    log exists. Once the session log is created it is the run's record, so
    the runner stops emitting to its output streams entirely — at the file
    descriptor level, so no writer (the step-output mirror, log_msg echoes,
    future print calls) can re-open the firehose. Without the marker (GUI
    "Run Now", manual terminal runs) or without a session log (creation
    failed — keep the cron log as the fallback record), nothing is silenced.

    A pre-fence cron line carries no marker but redirects fd 1 into the
    cron log itself; when *cron_log* names that file, the redirect identifies
    the launch as a cron one and the fence engages the same way.

    Returns True when the streams were silenced.
    """
    if not session_log_file:
        return False
    if os.environ.get("ZFSUTILITIES_FROM_CRON") != "Y" and (
        not cron_log or not _stdout_targets_cron_log(cron_log)
    ):
        return False
    _fence_output_streams()
    return True


def _write_cron_breadcrumb(cron_log, message):
    """Append one timestamped audit line for a cron-launched run to *cron_log*.

    The cron job line fences this process's output streams once the session
    log exists, so healthy runs leave the cron log empty by design.  These
    breadcrumbs (one at start, one with the exit code at finish) give the
    cron log a minimal scheduler audit trail: a schedule that stops firing
    shows up as missing breadcrumb lines in the Logs tab instead of an
    innocent-looking empty log.  Best effort — an unwritable cron log never
    fails the run.
    """
    if not cron_log:
        return
    stamp = datetime.now(tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(cron_log, "a") as fh:
            fh.write(f"{stamp} [{get_log_hostname()}] INFO: {message}\n")
    except OSError:
        pass


def main():
    args = sys.argv[1:]
    if (
        args[:1] != ["run"]
        or len(args) not in (2, 3)
        or (len(args) == 3 and args[2] != "--ignore-schedule")
    ):
        print("Usage: profile_runner.py run <profile_name> [--ignore-schedule]", file=sys.stderr)
        sys.exit(1)

    profile_name = args[1]
    # --ignore-schedule bypasses the weekday-ordinal guard: cron cannot express
    # #n/#L ordinals, so cron-triggered runs need the guard, but immediate runs
    # (GUI Run Now, manual CLI) must execute regardless of the day.
    ignore_schedule = len(args) == 3

    # From here on, SIGTERM/SIGINT cancel the run gracefully: the in-flight
    # step's process group is terminated and no further steps start.
    _install_cancel_handlers()

    # Load the profile early so the session log filename can reflect the tab
    # type. Reading the profile JSON does not require the execution lock.
    profile = load_profile(profile_name)
    tab_type = profile.get("tab_type", "backup") if profile else "backup"

    global _session_log_file, _session_start_time, _last_log_size_check
    global _lock_caller, _unattended_marker
    # Reset the session log global so a patched/failed log creation does not
    # inherit a stale path from a previous invocation (e.g., in tests).
    _session_log_file = None
    _session_start_time = time.time()
    _last_log_size_check = time.time()
    # Every lock this run's steps take names the profile (a missing profile
    # runs no steps, so the name is harmless there).
    _lock_caller = profile_name
    # Likewise for the unattended marker: only this run's own lock decides it.
    _unattended_marker = None
    # Converge the scheduler drop-ins before the run proper: a pre-fence
    # cron line (no FROM_CRON marker) would otherwise keep flooding the
    # cron log for this run and every later one.  Placed ahead of the
    # session log and the profile lock so missing profiles, lock contention,
    # and schedule guards heal an unattended host just the same.  Best
    # effort — a non-root manual run must not fail here.
    cron_log = None
    try:
        config = load_config()
        converge_scheduler_files(config)
        cron_log = get_paths_config(config, persist=False)["cron_log"]
    except OSError as e:
        log_msg(f"WARN: Scheduler drop-in convergence skipped: {e}")
    _session_log_file = session_log.create_session_log_file(tab_type, profile_name)
    from_cron = os.environ.get("ZFSUTILITIES_FROM_CRON") == "Y"
    if from_cron:
        _write_cron_breadcrumb(cron_log, f"Scheduled run started (cron): {profile_name}")
    # From-cron runs go quiet on their output streams from here on: the cron
    # log keeps only pre-session-log failures, and the session log (created
    # just above) is the record for the rest of the run.
    _silence_cron_output(_session_log_file, cron_log)

    ctx = session_log_context(_session_log_file) if _session_log_file else nullcontext()
    with ctx:
        lock_fd, lock_path = None, None
        try:
            if profile is None:
                log_msg(f"FATAL: Profile not found: {profile_name}")
                notify_run_finished(
                    result="failed",
                    name=profile_name,
                    run_type=tab_type,
                    rc=1,
                    duration=time.time() - _session_start_time if _session_start_time else None,
                    log_file=_session_log_file,
                    session_log_file=_session_log_file,
                )
                session_log.write_session_trailer(_session_log_file, _session_start_time, rc=1)
                sys.exit(1)

            lock_fd, lock_path = acquire_profile_lock(
                profile_name, timeout=PROFILE_LOCK_TIMEOUT, log_file=_session_log_file
            )
            if lock_fd is None:
                if _cancel_requested:
                    log_msg(
                        f"INFO: Profile '{profile_name}' cancelled while waiting "
                        "for the profile lock"
                    )
                    notify_run_finished(
                        result="cancelled",
                        name=profile_name,
                        run_type=tab_type,
                        rc=PROFILE_CANCELLED_RC,
                        duration=time.time() - _session_start_time if _session_start_time else None,
                        log_file=_session_log_file,
                        session_log_file=_session_log_file,
                    )
                    session_log.write_session_trailer(
                        _session_log_file,
                        _session_start_time,
                        rc=PROFILE_CANCELLED_RC,
                        cancelled=True,
                    )
                    sys.exit(PROFILE_CANCELLED_RC)
                if PROFILE_LOCK_TIMEOUT > 0:
                    log_msg(
                        f"WARN: Profile '{profile_name}' is already running and did not "
                        f"finish within {int(PROFILE_LOCK_TIMEOUT)} seconds; "
                        "skipping duplicate invocation"
                    )
                else:
                    log_msg(
                        f"INFO: Profile '{profile_name}' is already running; "
                        "skipping duplicate invocation"
                    )
                session_log.write_session_trailer(_session_log_file, _session_start_time, rc=0)
                sys.exit(0)

            if _run_is_attached():
                # Only a GUI-attached run's questions are bounded, and the
                # marker that switches an unanswered run to unattended is
                # this run's alone: a stale one is cleared under the lock.
                _unattended_marker = _reset_unattended_marker(lock_path)

            config = load_config()
            prune_old_logs(config.get("log_retention_days", 30))

            script_dir = os.path.dirname(os.path.realpath(__file__))
            version_root = os.path.dirname(script_dir)
            bin_dir = os.path.join(version_root, "bin")
            parent_dir = (
                bin_dir if os.path.isfile(os.path.join(bin_dir, "zfsdailybackup")) else version_root
            )

            log_msg(f"INFO: Running profile: {profile_name} (type={tab_type})")

            weekday_field = profile.get("cron", {}).get("weekday", "*")
            if ignore_schedule:
                if "#" in weekday_field:
                    log_msg(
                        f"VERB: Ignoring weekday ordinal '{weekday_field}' for profile "
                        f"{profile_name} (--ignore-schedule)"
                    )
            elif not _check_weekday_ordinal(weekday_field):
                log_msg(
                    f"INFO: Skipping profile {profile_name}: today does not match "
                    f"weekday ordinal '{weekday_field}'"
                )
                session_log.write_session_trailer(_session_log_file, _session_start_time, rc=0)
                sys.exit(0)

            runners = {
                "backup": run_backup_profile,
                "offsite": run_offsite_profile,
                "restore": run_restore_profile,
                "retention": run_retention_profile,
                "scrub": run_scrub_profile,
            }
            runner = runners.get(tab_type)
            if runner is None:
                log_msg(f"FATAL: Unknown tab type: {tab_type}")
                rc = 1
            else:
                rc = runner(profile, config, parent_dir, _session_log_file)

            cancelled = _cancel_requested
            if cancelled:
                rc = PROFILE_CANCELLED_RC
                log_msg(f"INFO: Profile {profile_name} cancelled by operator (rc={rc})")
            else:
                log_msg(f"INFO: Profile {profile_name} finished (rc={rc})")
            _, _last_log_size_check = session_log.maybe_truncate_session_log(
                _session_log_file,
                _last_log_size_check,
                interval=_PROFILE_LOG_SIZE_CHECK_INTERVAL,
            )
            bytes_transferred = _parse_bytes_from_log(_session_log_file)
            duration = time.time() - _session_start_time if _session_start_time else 0.0
            result = "cancelled" if cancelled else ("success" if rc == 0 else "failed")
            entry = build_entry(
                timestamp=datetime.now(tz=timezone.utc).astimezone().isoformat(),
                run_type=tab_type if tab_type else "backup",
                name=profile_name,
                duration=duration,
                result=result,
                bytes_transferred=bytes_transferred,
                log_file=_session_log_file,
            )
            add_history_entry(entry)
            notify_run_finished(
                result=result,
                name=profile_name,
                run_type=tab_type,
                rc=rc,
                duration=duration,
                bytes_transferred=bytes_transferred,
                log_file=_session_log_file,
                session_log_file=_session_log_file,
            )
            session_log.write_session_trailer(
                _session_log_file,
                _session_start_time,
                rc=rc,
                bytes_transferred=bytes_transferred,
                cancelled=cancelled,
            )
            sys.exit(rc)
        except SystemExit as exc:
            # Every normal exit path above is a sys.exit; record the audit
            # breadcrumb with the real exit code before it propagates.
            exit_rc = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
            if from_cron:
                _write_cron_breadcrumb(
                    cron_log, f"Scheduled run finished (cron): {profile_name} rc={exit_rc}"
                )
            raise
        except Exception:
            # With the from-cron streams fenced, the session log is the only
            # record left; an unhandled crash must land there (traceback plus
            # a failed trailer so the Logs tab shows the run as failed) rather
            # than vanishing into /dev/null.
            log_msg(f"FATAL: Unhandled exception in profile runner:\n{traceback.format_exc()}")
            if from_cron:
                _write_cron_breadcrumb(
                    cron_log, f"Scheduled run finished (cron): {profile_name} rc=1"
                )
            notify_run_finished(
                result="failed",
                name=profile_name,
                run_type=tab_type,
                rc=1,
                duration=time.time() - _session_start_time if _session_start_time else None,
                log_file=_session_log_file,
                session_log_file=_session_log_file,
            )
            session_log.write_session_trailer(_session_log_file, _session_start_time, rc=1)
            sys.exit(1)
        finally:
            release_profile_lock(lock_fd, lock_path)


if __name__ == "__main__":
    main()
