"""
ZFS Scrub Manager — core logic for tracking and controlling pool scrubs.

Provides:
- Parsing of zpool status for scrub state/progress
- Subprocess wrappers for start / pause / resume / stop
- A persistent ScrubQueue that manages pending/active/paused/finished buckets
- Helpers for the pre-installed systemd scrub timers
"""

import fcntl
import inspect
import os
import re
import subprocess
import time
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

import feature_config
import file_locking
import session_log
from backup_config import log_msg as _base_log_msg
from config_core import get_paths_config, load_config
from file_locking import file_lock, scrub_state_lock_write
from logging_config import parse_msg_level
from zfs_repository import get_default_repository

# ---------------------------------------------------------------------------
# Persistent scrub-manager event log
# ---------------------------------------------------------------------------

# Whether the one-time WARN for an unwritable event-log directory has been
# issued in this process (repeating it on every message would spam the sink).
_scrub_event_log_warned = False

# Event-log path resolved once per process from the main configuration file
# (get_paths_config), so the writer here and the logrotate stanza that
# rotates the file can never diverge. Tests reset the cache to pick up
# environment overrides.
_event_log_path: str | None = None


def _get_event_log_path() -> str:
    """Return the configured scrub-manager event-log path.

    Headless derivation (``persist=False``): readers never write the
    configuration file; the GUI persists the seeded section when the cron
    schedule is saved.
    """
    global _event_log_path
    if _event_log_path is None:
        _event_log_path = get_paths_config(load_config(), persist=False)["scrub_manager_log"]
    return _event_log_path


def _append_scrub_event_log(message: str) -> None:
    """Append a scrub-engine message to the persistent event log.

    Only INFO and above are kept.  DEBUG and VERB lines reach the session
    log that produced them, but every backup step emits a few ("scrub on
    'tank' is finished; not pausing"), and each one re-dated the event log
    on the Logs page while the viewer, at its default level, showed none of
    them: a scrub log stamped today with nothing in it.

    Best effort: when the log directory cannot be created, a WARN is issued
    once per process and the message is dropped from the event log (the
    active sink still received it). Write errors inside ``write_raw_line``
    are swallowed there.
    """
    global _scrub_event_log_warned
    if parse_msg_level(message) in ("DEBUG", "VERB"):
        return
    path = _get_event_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError as exc:
        if not _scrub_event_log_warned:
            _scrub_event_log_warned = True
            _base_log_msg(f"WARN: Could not create scrub manager log directory: {exc}")
        return
    session_log.write_raw_line(path, message)


def log_msg(*parts, **kwargs) -> None:
    """Emit a scrub-engine message to the active sink and the event log.

    Module-level wrapper around the shared ``log_msg``: every message issued
    by scrub_manager is also appended to the persistent scrub-manager event
    log, so scrub-queue events can be reconstructed after the fact
    regardless of which process (GUI, headless profile, backup
    coordination) produced them.
    """
    _base_log_msg(*parts, **kwargs)
    _append_scrub_event_log(" ".join(str(p) for p in parts))


# ---------------------------------------------------------------------------
# Scrub state enum + info dataclass
# ---------------------------------------------------------------------------


class ScrubState(Enum):
    NONE = "none"
    PENDING = "pending"
    SCANNING = "scanning"
    PAUSED = "paused"
    FINISHED = "finished"
    CANCELED = "canceled"
    UNKNOWN = "unknown"


@dataclass
class ScrubInfo:
    state: ScrubState = ScrubState.UNKNOWN
    progress_percent: float | None = None
    scan_line: str = ""
    # Timestamp ZFS attaches to the current scan line (in-progress-since /
    # paused-since / finished-on / canceled-on / resilvered-on); empty when none.
    as_of: str = ""
    errors: int = 0
    remaining_seconds: int | None = None
    eta: datetime | None = None


@dataclass
class PoolOperation:
    """An in-progress ZFS-native operation on a pool (not a scrub)."""

    pool: str
    kind: str  # "resilver" | "expand" | "remove"
    subject: str = ""  # vdev name/number for expand/remove, "" otherwise
    progress_percent: float | None = None


# ---------------------------------------------------------------------------
# Regexes for zpool status parsing
# ---------------------------------------------------------------------------

_SCAN_NONE_RE = re.compile(r"scan:\s*none\s*requested", re.IGNORECASE)
_SCAN_PROGRESS_RE = re.compile(r"scan:\s*scrub\s+in\s+progress\s+since\s+(.+)$", re.MULTILINE)
_SCAN_PAUSED_RE = re.compile(r"scan:\s*scrub\s+paused\s+since\s+(.+)$", re.MULTILINE)
_SCAN_FINISHED_RE = re.compile(
    r"scan:\s*scrub\s+repaired\s+\S+\s+in\s+(.+?)\s+with\s+(\d+)\s+errors?\s+on\s+(.+)$",
    re.MULTILINE,
)
_SCAN_CANCELED_RE = re.compile(r"scan:\s*scrub\s+canceled\s+on\s+(.+)$", re.MULTILINE)
_SCAN_PERCENT_RE = re.compile(r"(\d+\.?\d*)%\s+done")
_SCAN_RESILVER_RE = re.compile(
    r"scan:\s*resilvered\s+\S+\s+in\s+(.+?)\s+with\s+(\d+)\s+errors?\s+on\s+(.+)$",
    re.MULTILINE,
)
# Stale paused summary that can appear as a continuation line after a resume.
_STALE_PAUSED_RE = re.compile(r"^scrub\s+paused\b", re.IGNORECASE)
# In-progress ZFS-native operations reported by `zpool status` (OpenZFS):
#   scan: resilver in progress since <date>
#   expand: expansion of raidz1-0 in progress since <date>   (OpenZFS 2.3+)
#   remove: Removal of vdev 3 copied ..., 45.2% done, ...
_RESILVER_PROGRESS_RE = re.compile(r"scan:\s*resilver\s+in\s+progress\s+since\s+", re.IGNORECASE)
_EXPAND_PROGRESS_RE = re.compile(
    r"expand:\s*expansion\s+of\s+(\S+)\s+in\s+progress\s+since\s+", re.IGNORECASE
)
_REMOVE_PROGRESS_RE = re.compile(r"remove:\s*Removal\s+of\s+vdev\s+(\S+)", re.IGNORECASE)
# Remaining time reported on an in-progress scrub, e.g.
#   "01:23:45 to go" or "1 days 01:23:45 to go"
_SCAN_REMAINING_RE = re.compile(
    r"(?:(\d+)\s+days?\s+)?(\d+):(\d{2}):(\d{2})\s+to\s+go",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Low-level zpool status parsing
# ---------------------------------------------------------------------------


def parse_scrub_status(raw: str) -> ScrubInfo:
    """Parse zpool status text and return ScrubInfo."""
    info = ScrubInfo()
    if not raw:
        return info

    # Look for the scan line(s) — usually 1-3 lines under "scan:"
    lines = raw.splitlines()
    scan_lines = []
    in_scan = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("scan:"):
            in_scan = True
            scan_lines.append(stripped)
        elif in_scan:
            if stripped == "" or stripped.startswith(("config:", "pool:")):
                break
            scan_lines.append(stripped)

    # Determine state before finalizing scan_line so we can drop stale
    # continuation lines that do not match the resolved state.
    if _SCAN_NONE_RE.search(raw):
        info.state = ScrubState.NONE
        info.scan_line = " ".join(scan_lines)
        return info

    m = _SCAN_PROGRESS_RE.search(raw)
    if m:
        info.state = ScrubState.SCANNING
        info.as_of = m.group(1).strip()
        info.progress_percent = _extract_percent(raw)
        info.remaining_seconds = _extract_remaining_seconds(raw)
        if info.remaining_seconds is not None:
            info.eta = datetime.now() + timedelta(seconds=info.remaining_seconds)
        scan_lines = [line for line in scan_lines if not _STALE_PAUSED_RE.match(line)]
        info.scan_line = " ".join(scan_lines)
        return info

    m = _SCAN_PAUSED_RE.search(raw)
    if m:
        info.state = ScrubState.PAUSED
        info.as_of = m.group(1).strip()
        info.progress_percent = _extract_percent(raw)
        info.scan_line = " ".join(scan_lines)
        return info

    m = _SCAN_FINISHED_RE.search(raw)
    if m:
        info.state = ScrubState.FINISHED
        info.errors = int(m.group(2))
        info.as_of = m.group(3).strip()
        info.scan_line = " ".join(scan_lines)
        return info

    m = _SCAN_CANCELED_RE.search(raw)
    if m:
        info.state = ScrubState.CANCELED
        info.as_of = m.group(1).strip()
        info.scan_line = " ".join(scan_lines)
        return info

    m = _SCAN_RESILVER_RE.search(raw)
    if m:
        # Treat resilver similarly to a finished scrub for dashboard purposes
        info.state = ScrubState.FINISHED
        info.errors = int(m.group(2))
        info.as_of = m.group(3).strip()
        info.scan_line = " ".join(scan_lines)
        return info

    info.state = ScrubState.UNKNOWN
    info.scan_line = " ".join(scan_lines)
    return info


def _extract_percent(raw: str) -> float | None:
    m = _SCAN_PERCENT_RE.search(raw)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    return None


def _extract_remaining_seconds(raw: str) -> int | None:
    """Return seconds remaining from a 'zpool status' 'to go' line, or None."""
    m = _SCAN_REMAINING_RE.search(raw)
    if not m:
        return None
    days_str, hours_str, minutes_str, seconds_str = m.groups()
    try:
        days = int(days_str) if days_str else 0
        hours = int(hours_str)
        minutes = int(minutes_str)
        seconds = int(seconds_str)
        return (days * 24 * 3600) + (hours * 3600) + (minutes * 60) + seconds
    except (ValueError, TypeError):
        return None


def parse_pool_operations(pool_name: str, status_text: str) -> PoolOperation | None:
    """Parse one pool's `zpool status` text for an in-progress ZFS-native operation.

    Detects resilver, RAIDZ expansion, and vdev removal.  Scrub-in-progress is
    deliberately NOT returned: scrubs already have queue-based Dashboard tasks,
    and `parse_scrub_status` must keep mapping them without confusion.
    Returns None when no such operation is in progress or the text is empty.
    """
    if not status_text:
        return None

    m = _RESILVER_PROGRESS_RE.search(status_text)
    if m:
        return PoolOperation(pool_name, "resilver", progress_percent=_extract_percent(status_text))

    m = _EXPAND_PROGRESS_RE.search(status_text)
    if m:
        return PoolOperation(
            pool_name,
            "expand",
            subject=m.group(1),
            progress_percent=_extract_percent(status_text),
        )

    m = _REMOVE_PROGRESS_RE.search(status_text)
    if m:
        return PoolOperation(
            pool_name,
            "remove",
            subject=m.group(1),
            progress_percent=_extract_percent(status_text),
        )

    return None


def get_pool_scrub_info(pool_name: str, repo=None) -> ScrubInfo:
    """Return ScrubInfo for a single pool."""
    repo = repo or get_default_repository()
    raw = repo.pool_status(pool_name, timeout=15)
    return parse_scrub_status(raw)


def get_all_pool_scrub_states(repo=None) -> dict[str, ScrubInfo]:
    """Return a dict mapping pool name -> ScrubInfo for all online pools."""
    repo = repo or get_default_repository()
    states: dict[str, ScrubInfo] = {}
    try:
        for row in repo.list_pools():
            states[row.name] = get_pool_scrub_info(row.name, repo=repo)
    except (subprocess.CalledProcessError, FileNotFoundError, OSError) as e:
        log_msg(f"WARN: Could not list pools for scrub status: {e}")
    return states


# ---------------------------------------------------------------------------
# Scrub control commands
# ---------------------------------------------------------------------------

# Scrub actions do not coordinate through the hierarchical dataset lock manager.
# A scrub is a pool-maintenance operation, not a dataset mutation, so it has no
# dependency on backup/restore/prune jobs.  Each action consults the live scrub
# state from zpool status and skips itself when the requested transition is
# invalid.  ZFS is the final authority; these checks just avoid noisy failures.


def _scrub_action_allowed(
    pool_name: str,
    allowed_states: set[ScrubState],
    repo=None,
) -> bool:
    """Return True if the pool's current scrub state permits the action."""
    info = get_pool_scrub_info(pool_name, repo=repo)
    if info.state in allowed_states:
        return True
    allowed = ", ".join(sorted(s.value for s in allowed_states))
    log_msg(
        f"INFO: Skipping scrub action on '{pool_name}': "
        f"current state is {info.state.value}, allowed states are {allowed}"
    )
    return False


def start_scrub(pool_name: str, repo=None) -> bool:
    """Start a scrub. Returns True on success."""
    repo = repo or get_default_repository()
    if not _scrub_action_allowed(
        pool_name,
        {ScrubState.NONE, ScrubState.FINISHED, ScrubState.CANCELED, ScrubState.UNKNOWN},
        repo=repo,
    ):
        return False
    log_msg(f"INFO: Starting scrub on '{pool_name}'")
    try:
        if repo.start_scrub(pool_name, timeout=30):
            log_msg(f"INFO: Scrub started on '{pool_name}'")
            return True
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as exc:
        log_msg(f"WARN: cannot start scrub on '{pool_name}': {exc}")
        return False
    log_msg(f"WARN: Failed to start scrub on '{pool_name}'")
    return False


def pause_scrub(pool_name: str, repo=None) -> bool:
    """Pause a scrub. Returns True when the pool state confirms the pause."""
    repo = repo or get_default_repository()
    if not _scrub_action_allowed(
        pool_name,
        {ScrubState.SCANNING},
        repo=repo,
    ):
        return False
    log_msg(f"INFO: Pausing scrub on '{pool_name}'")
    if _transition_scrub_verified(pool_name, "pause", repo, log_msg):
        log_msg(f"INFO: Scrub paused on '{pool_name}'")
        return True
    return False


def resume_scrub(pool_name: str, repo=None) -> bool:
    """Resume a scrub. Returns True when the pool state confirms the resume."""
    repo = repo or get_default_repository()
    if not _scrub_action_allowed(
        pool_name,
        {ScrubState.PAUSED},
        repo=repo,
    ):
        return False
    log_msg(f"INFO: Resuming scrub on '{pool_name}'")
    if _transition_scrub_verified(pool_name, "resume", repo, log_msg):
        log_msg(f"INFO: Scrub resumed on '{pool_name}'")
        return True
    return False


def stop_scrub(pool_name: str, repo=None) -> bool:
    """Stop a scrub. Returns True on success."""
    repo = repo or get_default_repository()
    if not _scrub_action_allowed(
        pool_name,
        {ScrubState.SCANNING, ScrubState.PAUSED},
        repo=repo,
    ):
        return False
    log_msg(f"INFO: Stopping scrub on '{pool_name}'")
    try:
        if repo.stop_scrub(pool_name, timeout=30):
            log_msg(f"INFO: Scrub stopped on '{pool_name}'")
            return True
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as exc:
        log_msg(f"WARN: cannot stop scrub on '{pool_name}': {exc}")
        return False
    log_msg(f"WARN: Failed to stop scrub on '{pool_name}'")
    return False


# ---------------------------------------------------------------------------
# Backup / restore scrub coordination
# ---------------------------------------------------------------------------


def _pool_from_dataset(dataset: str) -> str | None:
    """Return the pool name for a local ZFS dataset path.

    Remote endpoints (host:path) and non-dataset paths are ignored.
    """
    if not dataset:
        return None
    if ":" in dataset and not dataset.startswith("/"):
        return None
    name = dataset.split("/", 1)[0].strip()
    return name or None


def _emit(log_func, msg):
    """Pass *msg* to *log_func* while preserving the scrub_manager caller location.

    If the caller location cannot be determined, *msg* is passed through
    without caller metadata. The message is also appended to the persistent
    event log unless *log_func* is the module ``log_msg`` wrapper, which
    already appended it.
    """
    if log_func is not log_msg:
        _append_scrub_event_log(msg)
    frame = inspect.currentframe().f_back
    try:
        caller_file = inspect.getfile(frame)
        caller_line = frame.f_lineno
    except (TypeError, OSError):
        log_func(msg)
    else:
        log_func(msg, caller_file=caller_file, caller_line=caller_line)


def _wait_for_scrub_state(
    pool_name: str,
    desired_state: ScrubState,
    repo=None,
    timeout: float = 5.0,
    interval: float = 0.2,
) -> ScrubInfo:
    """Poll *pool_name* until its scrub state reaches *desired_state*.

    Returns the last ScrubInfo observed.  The poll is bounded by
    ``timeout / interval`` attempts (each attempt costs one zpool status
    call plus *interval* seconds of sleep) so it cannot hang forever when
    ZFS does not make the expected transition.  Attempt-bounding rather
    than wall-clock-bounding keeps the loop finite when sleep is mocked
    in tests.
    """
    repo = repo or get_default_repository()
    attempts = max(1, int(timeout / interval))
    info = get_pool_scrub_info(pool_name, repo=repo)
    for _ in range(attempts):
        if info.state == desired_state:
            return info
        time.sleep(interval)
        info = get_pool_scrub_info(pool_name, repo=repo)
    return info


# Client-side wait for the zpool scrub pause/resume command.  The pause and
# resume ioctls are synchronous and can block in-kernel for tens of seconds
# under load (production 2026-11-16: the pause landed ~43 s after issue on a
# busy pool).  The client is abandoned at this bound, but the kernel finishes
# the transition anyway, so the state poll below — not the command's return —
# judges the outcome.
SCRUB_ACTION_COMMAND_TIMEOUT = 30

# How long the state poll waits for the transition to show in zpool status:
# ~3x the worst pause latency observed in production.
SCRUB_STATE_VERIFY_TIMEOUT = 120.0

# Sleep between state-poll attempts (one zpool status call per attempt).
SCRUB_STATE_VERIFY_INTERVAL = 1.0


def _transition_scrub_verified(
    pool_name: str,
    action: str,
    repo,
    emit: Callable[[str], None],
) -> bool:
    """Issue a zpool scrub pause/resume and judge it by the pool's state.

    *action* is ``"pause"`` or ``"resume"``; *emit* receives the log lines.
    The command runs with ``SCRUB_ACTION_COMMAND_TIMEOUT``; the transition is
    then confirmed by polling zpool status for ``SCRUB_STATE_VERIFY_TIMEOUT``
    regardless of how the command returned.  A timed-out or failed client does
    not mean the transition failed — the kernel completes it without the
    client — and a zero exit does not mean the state is visible yet.  Returns
    True only when the live scrub state reaches the desired state.
    """
    command = repo.pause_scrub if action == "pause" else repo.resume_scrub
    desired_state = ScrubState.PAUSED if action == "pause" else ScrubState.SCANNING
    command_problem = None
    try:
        if not command(pool_name, timeout=SCRUB_ACTION_COMMAND_TIMEOUT):
            command_problem = "failed"
    except subprocess.TimeoutExpired:
        command_problem = "timed out"
    except (FileNotFoundError, OSError):
        command_problem = "failed"
    info = _wait_for_scrub_state(
        pool_name,
        desired_state,
        repo=repo,
        timeout=SCRUB_STATE_VERIFY_TIMEOUT,
        interval=SCRUB_STATE_VERIFY_INTERVAL,
    )
    if info.state == desired_state:
        if command_problem is not None:
            emit(
                f"VERB: {action} command {command_problem} on '{pool_name}'; "
                f"state poll confirms {desired_state.value}"
            )
        return True
    raw = repo.pool_status(pool_name, timeout=15)
    emit(
        f"WARN: Scrub on '{pool_name}' did not {action} "
        f"(state: {info.state.value}); "
        f"scan line: {info.scan_line!r}; "
        f"raw status:\n{raw}"
    )
    return False


def pause_scrubs_for_pools(
    pool_names: list[str], repo=None, dry_run: bool = False, log_func: Callable | None = None
) -> list[str]:
    """Pause any running scrubs on *pool_names* and mark them user-paused.

    Returns the list of pools whose scrubs were actually paused (only pools
    that were scanning are paused). In dry-run mode no system state is changed
    and the returned list contains the pools that would have been paused.

    If *log_func* is provided, it is used instead of the global ``log_msg``
    for all messages produced by this call, but the file:line prefix in the
    log line still points to the code in this module that issued the message.
    """
    repo = repo or get_default_repository()
    _log = log_func or log_msg
    names = [n for n in pool_names if n]
    if not names:
        return []

    states = get_all_pool_scrub_states(repo=repo)

    paused = []
    for name in names:
        info = states.get(name)
        if info is None:
            _emit(_log, f"DEBUG: Pool '{name}' is not online; skipping scrub pause")
            continue
        if info.state != ScrubState.SCANNING:
            _emit(_log, f"DEBUG: Scrub on '{name}' is {info.state.value}; not pausing")
            continue
        if dry_run:
            _emit(_log, f"INFO: Dry-run: would pause scrub on '{name}'")
            paused.append(name)
            continue
        _emit(_log, f"INFO: Pausing scrub on '{name}'")
        if _transition_scrub_verified(name, "pause", repo, lambda msg: _emit(_log, msg)):
            _emit(_log, f"INFO: Scrub paused on '{name}'")
            paused.append(name)

    if not dry_run and paused:
        with scrub_state_lock_write():
            queue = ScrubQueue(load_locked=False, save_locked=False)
            for name in paused:
                queue.active.discard(name)
                queue.pending.discard(name)
                queue.paused.add(name)
                queue.paused_by_user.add(name)
            _emit(_log, f"INFO: Scrubs paused: {', '.join(sorted(paused))}")
            queue._save()

    return paused


def resume_scrubs_for_pools(
    pool_names: list[str], repo=None, dry_run: bool = False, log_func: Callable | None = None
) -> None:
    """Resume scrubs that were paused by pause_scrubs_for_pools().

    Pools that are no longer paused (e.g., externally resumed, finished, or
    offline) are removed from the queue and logged so the session log always
    shows a clear outcome.  In dry-run mode no system state is changed.

    If *log_func* is provided, it is used instead of the global ``log_msg``
    for all messages produced by this call, but the file:line prefix in the
    log line still points to the code in this module that issued the message.
    """
    repo = repo or get_default_repository()
    _log = log_func or log_msg
    names = [n for n in pool_names if n]
    if not names:
        return

    states = get_all_pool_scrub_states(repo=repo)
    resumed = []
    already_running = []
    finished_while_paused = []
    offline_or_unknown = []

    for name in names:
        info = states.get(name)
        if info is None:
            _emit(_log, f"DEBUG: Pool '{name}' is not online; skipping scrub resume")
            offline_or_unknown.append(name)
            continue
        if dry_run:
            if info.state == ScrubState.PAUSED:
                _emit(_log, f"INFO: Dry-run: would resume scrub on '{name}'")
                resumed.append(name)
            else:
                _emit(
                    _log, f"DEBUG: Dry-run: scrub on '{name}' is {info.state.value}; not resuming"
                )
            continue
        if info.state == ScrubState.PAUSED:
            _emit(_log, f"INFO: Resuming scrub on '{name}'")
            if _transition_scrub_verified(name, "resume", repo, lambda msg: _emit(_log, msg)):
                _emit(_log, f"INFO: Scrub resumed on '{name}'")
                resumed.append(name)
        elif info.state == ScrubState.SCANNING:
            _emit(_log, f"VERB: Scrub on '{name}' is already running; no resume needed")
            already_running.append(name)
        elif info.state in (ScrubState.FINISHED, ScrubState.NONE):
            _emit(_log, f"INFO: Scrub on '{name}' finished while paused; no resume needed")
            finished_while_paused.append(name)
        else:
            _emit(
                _log,
                f"WARN: Scrub on '{name}' is in unexpected state "
                f"{info.state.value}; leaving it alone",
            )
            offline_or_unknown.append(name)

    if dry_run:
        return

    cleared = resumed + already_running + finished_while_paused + offline_or_unknown
    if not cleared:
        return

    with scrub_state_lock_write():
        queue = ScrubQueue(load_locked=False, save_locked=False)
        for name in cleared:
            queue.paused.discard(name)
            queue.paused_by_user.discard(name)
            queue.pending.discard(name)
        if resumed:
            _emit(_log, f"INFO: Scrubs resumed: {', '.join(sorted(resumed))}")
        elif already_running or finished_while_paused:
            _emit(
                _log,
                "INFO: No paused scrubs required resuming "
                f"(handled: {', '.join(sorted(already_running + finished_while_paused))})",
            )
        queue._save()


def attach_step_scrub_callbacks(
    step,
    source: str,
    dest: str,
    enabled: bool,
    dry_run: bool = False,
    log_func: Callable | None = None,
) -> None:
    """Attach pre/post callbacks to a BashStep to pause/resume scrubs.

    The callbacks pause scrubs on the pools referenced by *source* and *dest*
    immediately before the step runs and resume them after the step finishes.
    If *enabled* is False, or if no local pools are found, the callbacks are
    left unset.

    If *log_func* is provided, scrub pause/resume messages are routed through
    it instead of the global ``log_msg``. The file:line prefix written to the
    log still points to the code in this module that issued each message.
    """
    if not enabled:
        return
    pools = sorted({p for p in (_pool_from_dataset(source), _pool_from_dataset(dest)) if p})
    if not pools:
        return

    paused_pools: list[str] = []

    def pre_callback():
        nonlocal paused_pools
        paused_pools = pause_scrubs_for_pools(pools, dry_run=dry_run, log_func=log_func)

    def post_callback():
        nonlocal paused_pools
        if paused_pools:
            resume_scrubs_for_pools(paused_pools, dry_run=dry_run, log_func=log_func)
            paused_pools = []

    step.pre_callback = pre_callback
    step.post_callback = post_callback


# ---------------------------------------------------------------------------
# ScrubQueue — manages pending / active / paused / finished buckets
# ---------------------------------------------------------------------------

# Consecutive failed start/resume attempts on a queued pool before the queue
# gives up on that pool (tick() runs every ~10 s in profile_runner).
MAX_SCRUB_START_FAILURES = 3

# Consecutive ticks a pool may be absent from the live pool list before the
# queue drops it from a bucket.  A single missed observation (e.g. a transient
# zpool-list failure in a concurrent process) must not evict an actively
# scrubbing pool from the persisted state.
MAX_POOL_MISSING_TICKS = 3


class ScrubQueue:
    """Manages a queue of pool scrubs with a concurrency target.

    The queue is persisted to disk so it survives GUI restarts. An explicit
    *target* argument is authoritative: it overrides and re-persists the
    persisted target (the GUI seeds it from the scrub config, scrub profiles
    from their ``simultaneous`` setting), so a stale persisted target can
    never silently ignore the caller's setting. When *target* is omitted,
    the persisted target is kept.

    The ``paused`` bucket holds only user-intentional pauses (Pause button,
    external ``zpool scrub -p``, backup step holds); a scrub displaced to
    honor the target is parked in ``pending`` with its live scrub paused,
    so anything waiting for a slot is displayed as pending.
    """

    # -- Persistence --

    def _load(self):
        data = feature_config.load_scrub_state(locked=self._load_locked)
        self.pending = set(data.get("pending", []))
        self.active = set(data.get("active", []))
        self.paused = set(data.get("paused", []))
        self.finished = set(data.get("finished", []))
        self.paused_by_user = set(data.get("paused_by_user", []))
        self.target = max(1, int(data.get("target", 1)))
        self.order = list(data.get("order", []))

    def _save(self):
        feature_config.save_scrub_state(
            {
                "pending": sorted(self.pending),
                "active": sorted(self.active),
                "paused": sorted(self.paused),
                "finished": sorted(self.finished),
                "paused_by_user": sorted(self.paused_by_user),
                "target": self.target,
                "order": list(self.order),
            },
            locked=self._save_locked,
        )

    # -- Public API --

    @contextmanager
    def transaction(self, timeout_s: float | None = None):
        """Hold the scrub-state write lock across a reload-mutate-save cycle.

        Serializes this queue's read-modify-write against other processes
        (a headless scrub profile, another GUI instance) so one side's
        change cannot be overwritten by a stale copy. Inside the
        transaction, _load()/_save() skip their own locking: re-locking on
        a second fd would self-deadlock under flock. Must not be nested.
        Raises TimeoutError when *timeout_s* elapses before the lock is
        granted.
        """
        with file_lock(file_locking.SCRUB_STATE_LOCK_PATH, fcntl.LOCK_EX, timeout=timeout_s):
            prev_load, prev_save = self._load_locked, self._save_locked
            self._load_locked = False
            self._save_locked = False
            try:
                yield self
            finally:
                self._load_locked = prev_load
                self._save_locked = prev_save

    def _locked_mutate(self, description: str, mutate: Callable[[], bool]):
        """Reload-mutate-save under the transaction lock.

        *mutate* runs against freshly loaded state and returns True when
        something changed and the result must be saved. On lock contention
        the mutation is skipped with a WARN (fail-safe: the user's intent
        is not half-applied) — the other holder finishes in milliseconds.
        """
        try:
            with self.transaction(timeout_s=10.0):
                self._load()
                if mutate():
                    self._save()
        except TimeoutError:
            log_msg(f"WARN: scrub queue busy — {description} skipped this cycle")

    def tick_locked(self, states_factory, timeout_s: float = 5.0):
        """reload()+tick() as one transaction, skipping on contention.

        *states_factory* is a zero-argument callable returning the live
        pool states; it runs only after the lock is granted, so this call
        never reconciles against a snapshot gathered before a contending
        ticker's writes (verified scrub transitions hold the lock for up
        to ~2 minutes a pool). Returns the states dict the tick used, or
        None when the lock was not granted in time and the cycle was
        skipped (with a WARN) — state converges on the next cycle from
        live zpool status. The queue's zpool start/pause calls also run
        inside the lock; they are sub-second.
        """
        try:
            with self.transaction(timeout_s=timeout_s):
                self.reload()
                states = states_factory()
                self.tick(states)
            return states
        except TimeoutError:
            log_msg("WARN: scrub queue state busy — skipping this tick cycle")
            return None

    def reload(self):
        """Re-read the persisted queue state from disk.

        Long-lived instances (the GUI Pools tab, the Dashboard) call this before
        each tick so that changes made by another process (e.g., a headless
        scrub profile) are reflected instead of being overwritten by a stale
        in-memory copy on the next save.
        """
        self._load()

    def set_target(self, n: int):
        """Set the desired number of simultaneous scrubs."""

        def mutate() -> bool:
            old = self.target
            self.target = max(1, n)
            if self.target != old:
                log_msg(f"INFO: Scrub target changed from {old} to {self.target}")
                return True
            return False

        self._locked_mutate("target change", mutate)

    def ordered_names(self, names: set[str]) -> list[str]:
        """Return *names* ordered by the user's scrub priority.

        Names that have never been ordered are appended alphabetically.
        """
        order_index = {name: idx for idx, name in enumerate(self.order)}
        known = sorted(n for n in names if n in order_index)
        known.sort(key=lambda n: order_index[n])
        unknown = sorted(n for n in names if n not in order_index)
        return known + unknown

    def set_order(self, pool_names: list[str]):
        """Persist a new scrub-queue priority order."""

        def mutate() -> bool:
            seen = set()
            new_order = []
            for name in pool_names:
                if name and name not in seen:
                    new_order.append(name)
                    seen.add(name)
            if new_order != self.order:
                self.order = new_order
                log_msg("INFO: Scrub queue order updated")
                return True
            return False

        self._locked_mutate("order update", mutate)

    def add_pending(self, pool_names: list[str]):
        """Add pools to the pending queue.

        Active pools are left alone. Pools that are currently paused are moved
        back to pending (re-queued) so Start Scrub can restart them. Pools that
        finished a previous scrub are removed from the finished bucket so the
        buckets stay disjoint and the summary does not double-count them.
        """

        def mutate() -> bool:
            added = []
            for name in pool_names:
                if name in self.active:
                    continue
                self.finished.discard(name)
                if name in self.paused:
                    self.paused.discard(name)
                    self.paused_by_user.discard(name)
                    self.pending.add(name)
                    added.append(name)
                elif name not in self.pending:
                    self.pending.add(name)
                    added.append(name)
            if added:
                log_msg(f"INFO: Pools added to scrub queue: {', '.join(added)}")
                return True
            return False

        self._locked_mutate(f"adding {', '.join(pool_names)}", mutate)

    def remove_pools(self, pool_names: list[str]):
        """Remove pools from all buckets."""

        def mutate() -> bool:
            names = set(pool_names)
            for bucket in (self.pending, self.active, self.paused, self.finished):
                bucket -= names
            self.paused_by_user -= names
            if names:
                log_msg(f"INFO: Pools removed from scrub queue: {', '.join(sorted(names))}")
                return True
            return False

        self._locked_mutate(f"removing {', '.join(pool_names)}", mutate)

    def pause_pools(self, pool_names: list[str]):
        """Move specified active/pending pools to paused (user-initiated)."""

        def mutate() -> bool:
            names = set(pool_names)
            to_pause = names & (self.active | self.pending)
            for name in to_pause:
                self.active.discard(name)
                self.pending.discard(name)
                self.paused.add(name)
                self.paused_by_user.add(name)
            if to_pause:
                log_msg(f"INFO: Scrubs paused: {', '.join(sorted(to_pause))}")
                return True
            return False

        self._locked_mutate(f"pausing {', '.join(pool_names)}", mutate)

    def resume_pools(self, pool_names: list[str]):
        """Move specified paused pools to pending so tick() will restart them."""

        def mutate() -> bool:
            names = set(pool_names)
            to_resume = names & self.paused
            for name in to_resume:
                self.paused.discard(name)
                self.paused_by_user.discard(name)
                self.pending.add(name)
            if to_resume:
                log_msg(f"INFO: Scrubs resumed: {', '.join(sorted(to_resume))}")
                return True
            return False

        self._locked_mutate(f"resuming {', '.join(pool_names)}", mutate)

    def _record_start_failure(self, pool_name: str) -> bool:
        """Record a failed start/resume attempt for a queued pool.

        Returns True when the pool has exhausted MAX_SCRUB_START_FAILURES
        consecutive attempts and is dropped from the queue (added to
        ``given_up``); the caller must not re-queue it.
        """
        count = self._start_failures.get(pool_name, 0) + 1
        if count >= MAX_SCRUB_START_FAILURES:
            self._start_failures.pop(pool_name, None)
            self.given_up.add(pool_name)
            log_msg(
                f"WARN: Giving up on scrub for '{pool_name}' after {count} failed start attempts"
            )
            return True
        self._start_failures[pool_name] = count
        return False

    def _record_missing(self, pool_name: str) -> bool:
        """Count consecutive ticks where the pool is absent from the live list.

        Returns True once the pool has been missing for
        ``MAX_POOL_MISSING_TICKS`` consecutive ticks, telling the caller it may
        drop the pool from its bucket.  The counter is in-memory only, so it
        survives ``reload()``, and a pool that reappears resets its count.
        """
        count = self._missing_counts.get(pool_name, 0) + 1
        if count >= MAX_POOL_MISSING_TICKS:
            self._missing_counts.pop(pool_name, None)
            return True
        self._missing_counts[pool_name] = count
        return False

    def _report_external_scrub(self, pool_name: str):
        """Log an externally-started scrub once per episode, at INFO level.

        The flag is in-memory only: it must survive ``reload()`` and disk-state
        clobbering by other ScrubQueue instances within this process's lifetime,
        which would otherwise re-issue the message on every tick.
        """
        if pool_name in self._external_reported:
            return
        self._external_reported.add(pool_name)
        log_msg(f"INFO: Scrub started on '{pool_name}' (external)")

    def tick(self, states: dict[str, ScrubInfo]):
        """Reconcile queue against live zpool status and target.

        Call this on every refresh cycle.
        """
        # 1. Reconcile active / paused / finished against live states
        for pool_name in list(self.active):
            info = states.get(pool_name)
            if info is None:
                # Pool offline — drop from active only after several
                # consecutive misses so a transient listing gap cannot evict
                # a scrubbing pool from the persisted state.
                if self._record_missing(pool_name):
                    self.active.discard(pool_name)
                continue
            self._missing_counts.pop(pool_name, None)
            if info.state == ScrubState.FINISHED:
                log_msg(f"INFO: Scrub finished on '{pool_name}'")
                self.active.discard(pool_name)
                self.finished.add(pool_name)
            elif info.state == ScrubState.CANCELED:
                log_msg(f"INFO: Scrub canceled on '{pool_name}'")
                self.active.discard(pool_name)
                self.finished.add(pool_name)
            elif info.state == ScrubState.PAUSED:
                # External pause detected (e.g., user ran zpool scrub -p).
                # Treat it like a user-initiated pause so the queue does not
                # auto-resume it.
                log_msg(f"INFO: Scrub paused on '{pool_name}' (external)")
                self.active.discard(pool_name)
                self.paused.add(pool_name)
                self.paused_by_user.add(pool_name)
            elif info.state == ScrubState.NONE:
                # Scrub finished or was reset
                started_at = self._start_times.get(pool_name)
                if started_at and time.time() - started_at < 30:
                    continue  # Grace period — don't transition yet
                log_msg(f"INFO: Scrub finished on '{pool_name}'")
                self.active.discard(pool_name)
                self.finished.add(pool_name)

        for pool_name in list(self.paused):
            info = states.get(pool_name)
            if info is None:
                # Pool offline — drop only after several consecutive misses
                # (same protection as the active bucket above).
                if self._record_missing(pool_name):
                    self.paused.discard(pool_name)
                    self.paused_by_user.discard(pool_name)
                continue
            self._missing_counts.pop(pool_name, None)
            if info.state == ScrubState.FINISHED:
                log_msg(f"INFO: Scrub finished on '{pool_name}' (was paused)")
                self.paused.discard(pool_name)
                self.paused_by_user.discard(pool_name)
                self.finished.add(pool_name)
            elif info.state == ScrubState.CANCELED:
                log_msg(f"INFO: Scrub canceled on '{pool_name}' (was paused)")
                self.paused.discard(pool_name)
                self.paused_by_user.discard(pool_name)
                self.finished.add(pool_name)
            elif info.state == ScrubState.NONE:
                # The scrub went away without a completion record (stopped
                # while paused, or the pool's scan line was reset).  Same
                # bucket move as the finished/canceled cases, and it must be
                # logged like them — a silent transition reads as a hang.
                log_msg(f"INFO: Scrub ended on '{pool_name}' (was paused)")
                self.paused.discard(pool_name)
                self.paused_by_user.discard(pool_name)
                self.finished.add(pool_name)
            elif info.state == ScrubState.SCANNING:
                # Externally resumed
                log_msg(f"INFO: Scrub resumed on '{pool_name}' (external)")
                self.paused.discard(pool_name)
                self.paused_by_user.discard(pool_name)
                self.active.add(pool_name)

        for pool_name in list(self.pending):
            info = states.get(pool_name)
            if info is None:
                # Pool offline — keep pending; will start when back online
                continue
            if info.state == ScrubState.SCANNING:
                # Externally started while pending
                self.pending.discard(pool_name)
                self.active.add(pool_name)
                self._report_external_scrub(pool_name)

        # Detect externally-started scrubs on pools not yet in any bucket
        tracked = self.pending | self.active | self.paused | self.finished
        registered = None
        if self._registered_names is not None:
            try:
                registered = set(self._registered_names() or ())
            except Exception as exc:  # pragma: no cover - defensive
                log_msg(f"WARN: Could not read pool registry: {exc}")
        for pool_name, info in states.items():
            if pool_name in tracked:
                continue
            if registered is not None and pool_name not in registered:
                # Unregistered pool: never adopted, never touched.
                continue
            if info.state == ScrubState.SCANNING:
                self.active.add(pool_name)
                self._report_external_scrub(pool_name)
            elif info.state == ScrubState.PAUSED:
                # Externally paused pool that the queue was not tracking.
                # Treat it as user-paused so it stays paused.
                log_msg(f"INFO: Scrub paused on '{pool_name}' (external)")
                self.paused.add(pool_name)
                self.paused_by_user.add(pool_name)
            elif info.state in (ScrubState.FINISHED, ScrubState.CANCELED):
                self.finished.add(pool_name)

        # End external-scrub reporting episodes: once the pool is no longer
        # scanning (or paused mid-scrub), a future externally-started scrub is
        # a new episode and must be reported again.
        for pool_name in list(self._external_reported):
            info = states.get(pool_name)
            if info is None or info.state not in (ScrubState.SCANNING, ScrubState.PAUSED):
                self._external_reported.discard(pool_name)

        # Migrate legacy non-user paused entries to pending before adjusting
        # the active count: a scrub the queue itself parked (target management
        # in older releases) is waiting for a slot, not user-paused, and must
        # be eligible for resume in this same tick.
        queue_parked = self.paused - self.paused_by_user
        if queue_parked:
            self.paused -= queue_parked
            self.pending |= queue_parked

        # 2. Adjust active count toward target
        active_count = len(self.active)

        if active_count < self.target:
            # Start pending first; this includes live-paused pools requeued by
            # displacement or Resume, which are resumed (not restarted).
            for candidate in self.ordered_names(self.pending):
                if len(self.active) >= self.target:
                    break
                info = states.get(candidate)
                if info is None:
                    # Pool offline — leave in pending
                    continue
                if info.state == ScrubState.SCANNING:
                    # Already running externally
                    self.pending.discard(candidate)
                    self.active.add(candidate)
                elif info.state == ScrubState.PAUSED:
                    # Pool is queued but still live-paused. Resume it only when
                    # a scrub slot is available; do not preempt active scrubs.
                    self.pending.discard(candidate)
                    if resume_scrub(candidate):
                        self.active.add(candidate)
                        self._start_failures.pop(candidate, None)
                    elif self._record_start_failure(candidate):
                        continue  # Given up — the slot stays free for the next candidate
                    else:
                        self.pending.add(candidate)
                        break
                elif info.state in (
                    ScrubState.NONE,
                    ScrubState.FINISHED,
                    ScrubState.CANCELED,
                    ScrubState.UNKNOWN,
                ):
                    # No live scrub (or only a prior finished/canceled scrub).
                    # Start a fresh scrub for this queued request.
                    self.pending.discard(candidate)
                    if start_scrub(candidate):
                        self.active.add(candidate)
                        self._start_failures.pop(candidate, None)
                    elif self._record_start_failure(candidate):
                        continue  # Given up — the slot stays free for the next candidate
                    else:
                        # Failed to start — put back in pending for retry
                        self.pending.add(candidate)
                        break
                else:
                    # Unexpected state — leave in pending
                    continue

        elif active_count > self.target:
            # Displace the lowest-priority active scrubs: pause the live scrub
            # and requeue the pool as pending so it resumes (from its existing
            # progress) when a slot frees. The paused bucket is reserved for
            # user-intentional pauses and must not be used here.
            to_pause = self.ordered_names(self.active)[self.target :]
            for candidate in to_pause:
                info = states.get(candidate)
                if info and info.state == ScrubState.SCANNING:
                    if pause_scrub(candidate):
                        self.active.discard(candidate)
                        self.pending.add(candidate)
                        log_msg(
                            f"INFO: Scrub on '{candidate}' paused and requeued as pending "
                            "(active scrubs at target)"
                        )
                    else:
                        # Leave in active if pause failed
                        pass
                else:
                    self.active.discard(candidate)
                    self.pending.add(candidate)

        # 3. Prune finished entries that are no longer in any interesting state
        for pool_name in list(self.finished):
            info = states.get(pool_name)
            if info is None:
                # Pool no longer exists (or is not reported by zpool list) —
                # drop the stale finished entry so it does not inflate counts,
                # but only after several consecutive misses.
                if self._record_missing(pool_name):
                    self.finished.discard(pool_name)
                continue
            self._missing_counts.pop(pool_name, None)
            if info.state == ScrubState.SCANNING:
                # A new scrub was started on this pool
                self.finished.discard(pool_name)
                self.active.add(pool_name)
                log_msg(f"INFO: Scrub started on '{pool_name}' (external)")

        # Heal stale paused_by_user entries (e.g., left behind when a pool was
        # re-queued or finished without clearing the user-pause flag).
        stale_user_pause = self.paused_by_user - self.paused
        if stale_user_pause:
            self.paused_by_user -= stale_user_pause

        # Synchronize start times with active set
        for pool_name in list(self._start_times):
            if pool_name not in self.active:
                self._start_times.pop(pool_name, None)
        for pool_name in self.active:
            if pool_name not in self._start_times:
                self._start_times[pool_name] = time.time()

        if self._changed_since_save():
            self._save()

    def __init__(
        self,
        target: int | None = None,
        *,
        load_locked: bool = True,
        save_locked: bool = True,
        registered_names: Callable[[], Iterable[str]] | None = None,
    ):
        self.pending: set[str] = set()
        self.active: set[str] = set()
        self.paused: set[str] = set()
        self.finished: set[str] = set()
        self.paused_by_user: set[str] = set()
        self.given_up: set[str] = set()
        self._start_failures: dict[str, int] = {}
        self._missing_counts: dict[str, int] = {}
        self._external_reported: set[str] = set()
        self.target = 1
        self.order: list[str] = []
        self._start_times: dict[str, float] = {}
        self._last_saved_state: dict | None = None
        self._load_locked = load_locked
        self._save_locked = save_locked
        # Managed-pool scope: optional callable returning the currently
        # registered pool names. When set, externally-started scrubs on
        # unregistered pools are never adopted into the queue — the Pool
        # Registry is the only surface for unregistered pools.
        self._registered_names = registered_names
        had_state = os.path.exists(feature_config.SCRUB_STATE_PATH)
        self._load()
        if target is not None and max(1, target) != self.target:
            self.set_target(target)
        elif not had_state:
            # No prior state — persist the freshly initialized queue
            self._save()

    def _changed_since_save(self) -> bool:
        current = {
            "pending": sorted(self.pending),
            "active": sorted(self.active),
            "paused": sorted(self.paused),
            "finished": sorted(self.finished),
            "paused_by_user": sorted(self.paused_by_user),
            "target": self.target,
            "order": list(self.order),
        }
        if current != getattr(self, "_last_saved_state", None):
            self._last_saved_state = current
            return True
        return False

    def summary(self) -> dict[str, int]:
        return {
            "pending": len(self.pending),
            "active": len(self.active),
            "paused": len(self.paused),
            "finished": len(self.finished),
            "target": self.target,
        }

    def state_for_pool(self, pool_name: str) -> ScrubState:
        if pool_name in self.active:
            return ScrubState.SCANNING
        if pool_name in self.pending:
            return ScrubState.PENDING
        if pool_name in self.paused:
            return ScrubState.PAUSED
        if pool_name in self.finished:
            return ScrubState.FINISHED
        return ScrubState.NONE


# ---------------------------------------------------------------------------
# System scrub schedule helpers (systemd timers)
# ---------------------------------------------------------------------------


def set_system_scrub_enabled(pool_name: str, weekly: bool, monthly: bool) -> bool:
    """Enable or disable systemd scrub timers for a pool. Returns True on success."""
    ok = True
    for timer, desired in (
        ("zfs-scrub-weekly", weekly),
        ("zfs-scrub-monthly", monthly),
    ):
        unit = f"{timer}@{pool_name}.timer"
        action = "enable" if desired else "disable"
        try:
            proc = subprocess.run(
                ["systemctl", action, "--now", unit],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
                timeout=15,
            )
            if proc.returncode != 0:
                err = proc.stderr.strip() or proc.stdout.strip()
                log_msg(f"WARN: systemctl {action} {unit} failed: {err}")
                ok = False
            else:
                log_msg(f"INFO: {unit} {action}d")
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
            log_msg(f"WARN: systemctl {action} {unit} error: {e}")
            ok = False
    return ok


def sync_system_scrub_for_pools(pool_names: list[str], weekly: bool, monthly: bool):
    """Apply weekly/monthly settings to a list of pools."""
    for pool_name in pool_names:
        set_system_scrub_enabled(pool_name, weekly, monthly)
