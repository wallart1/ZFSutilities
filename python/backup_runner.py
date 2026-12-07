"""
BackupRunner — async subprocess execution for backup operations.

Runs sequential steps (rsync pulls, zfs send/receive, post-backup) via
subprocess.Popen with non-blocking I/O integrated into the GTK main loop.
"""

import codecs
import fcntl
import inspect
import os
import pty
import re
import signal
import subprocess
import termios
import time
import traceback
import warnings
from datetime import datetime

import process_control
import session_log
from backup_history import _parse_human_size, add_history_entry, build_entry
from command_builders import _PV_RATE_RE, _diagnose_rsync_failure, _get_local_hostname
from file_locking import RSYNC_LOG_LOCK_PATH, file_lock
from gi.repository import GLib
from logging_config import get_log_hostname, log_msg, restore_session_log, set_session_log
from notifications import notify_run_finished

RSYNC_LOG_DIR = "/var/log/zfsutilities"
RSYNC_LOG_FILE = os.path.join(RSYNC_LOG_DIR, "rsync-backup.log")

# How often to check the session log size while a runner is active.
_SESSION_LOG_SIZE_CHECK_INTERVAL = 5  # seconds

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

# Regex: ^ZFSU-INPUT-(REQ|ACK)\|([^|]+)(?:\|(.*))?$
# Purpose: Intercept the input-hold side-channel markers emitted by the
#          prompt helpers in bin/bashinit and python/input_hold.py when the
#          runner sets ZFSUTILITIES_INPUT_HOLD=Y.  REQ announces a prompt
#          the GUI must hold on screen with an action number; ACK announces
#          the read returned.  Never displayed or written to session logs.
# Group 1: Marker kind    e.g. "REQ", "ACK"
# Group 2: Request uuid   e.g. "inp-1234-29841-0"
# Group 3: Prompt text (REQ only), remainder after the second pipe
# Examples:
#   "ZFSU-INPUT-REQ|inp-1-2-3|Proceed? (y/N): " -> match
#   "ZFSU-INPUT-ACK|inp-1-2-3"                  -> match
#   "INFO: sending tank/data@snap"              -> no match
_INPUT_MARKER_RE = re.compile(r"^ZFSU-INPUT-(REQ|ACK)\|([^|]+)(?:\|(.*))?$")

# Regex: \r\n|\r|\n
# Purpose: Split step output into lines/segments at any line terminator; a
#          CRLF pair counts once, and a bare \r ends a pv progress update.
# Example: "a\r\nb\rc\nd" -> ["a", "b", "c", "d"]
_LINE_END_RE = re.compile(r"\r\n|\r|\n")

# How long the daily rsync-log truncate waits for the exclusive lock.  A
# handle left open holds the shared lock for good; the backup must not wait
# with it — past this bound the truncate is skipped and the run starts.
RSYNC_LOG_LOCK_WAIT_SECONDS = 5.0

# How long a stream must stay silent before an unterminated fragment (a
# prompt without a newline, the newest pv update) is shown as-is.  Shorter
# than the 250 ms process-poll tick, so one tick always flushes it.
_PARTIAL_LINE_FLUSH_SECONDS = 0.2


class _LineAssembler:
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
        parts = _LINE_END_RE.split(self._partial + self._decoder.decode(data))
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


def _ensure_rsync_log_dir():
    os.makedirs(RSYNC_LOG_DIR, exist_ok=True)


def _truncate_rsync_log():
    """Clear the rsync log only when its mtime is from a previous day.

    This keeps one day of rsync output appended together; the first backup
    run of the day truncates the file, and later runs append. The exclusive
    file lock serializes against live appenders (which hold the shared lock
    for their handle's lifetime), so a midnight truncate can never land
    under a run that is still appending.

    The wait for that lock is bounded: a handle left open would otherwise
    hold the start of the next backup forever. When the lock is still held
    at the bound, today's truncate is skipped with a WARN and the run
    starts; the next run truncates instead.
    """
    _ensure_rsync_log_dir()
    try:
        if os.path.exists(RSYNC_LOG_FILE):
            try:
                with file_lock(
                    RSYNC_LOG_LOCK_PATH, fcntl.LOCK_EX, timeout=RSYNC_LOG_LOCK_WAIT_SECONDS
                ):
                    mtime_date = datetime.fromtimestamp(os.path.getmtime(RSYNC_LOG_FILE)).date()
                    today_date = datetime.now().date()
                    if mtime_date < today_date:
                        os.truncate(RSYNC_LOG_FILE, 0)
            except TimeoutError:
                log_msg(
                    f"WARN: Rsync log not cleared today on {get_log_hostname()}: "
                    f"{RSYNC_LOG_LOCK_PATH} stayed in use for "
                    f"{RSYNC_LOG_LOCK_WAIT_SECONDS:g}s"
                )
    except OSError:
        pass


def _close_rsync_log_handle(runner):
    """Close the runner's rsync log handle and release its shared lock.

    Module-level helper so both the step-exit path and abnormal-end cleanup
    can call it with the same semantics; safe when nothing is open.
    """
    if runner._rsync_log_lock_fd is not None:
        try:
            fcntl.flock(runner._rsync_log_lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(runner._rsync_log_lock_fd)
        except OSError:
            pass
        runner._rsync_log_lock_fd = None
    if runner._rsync_log_fh:
        if runner._rsync_log_carry:
            # A final line without its trailing newline still gets its tag.
            try:
                runner._rsync_log_fh.write(f"[{get_log_hostname()}] {runner._rsync_log_carry}\n")
            except OSError:
                pass
            runner._rsync_log_carry = ""
        try:
            runner._rsync_log_fh.close()
        except OSError:
            pass
        runner._rsync_log_fh = None


def _issuer_log_location(
    wrapper_names=("_log", "_runner_log", "_issuer_log_location", "log_input"),
):
    """Return (file, line) of the nearest caller outside the logging wrappers.

    log_msg()'s own caller detection stops at the first frame outside
    logging_config.py, which for runner messages is the _runner_log wrapper
    itself — every message would be prefixed with the wrapper's log_msg()
    call line instead of the code that actually issued the message.
    """
    frame = inspect.currentframe()
    try:
        while frame is not None:
            filename = os.path.basename(frame.f_code.co_filename)
            if filename != "logging_config.py" and frame.f_code.co_name not in wrapper_names:
                return frame.f_code.co_filename, frame.f_lineno
            frame = frame.f_back
        return None, None
    finally:
        del frame


class BackupRunner:
    """Runs a sequence of backup steps asynchronously."""

    def __init__(
        self,
        log_func,
        set_stdin_enabled_func,
        progress_func=None,
        label="Backup",
        on_start=None,
        input_event_func=None,
    ):
        self.log = log_func
        self.set_stdin_enabled = set_stdin_enabled_func
        self.progress = progress_func
        self.input_event = input_event_func
        self.label = label
        self.on_start = on_start
        self.steps = []
        self.current_step = 0
        self.process = None
        self.running = False
        # Display-only per-operation name set by dialogs before start();
        # never used for session-log categorization (that uses self.label).
        self.operation_detail = None
        self._stdout_source = None
        self._stderr_source = None
        self._on_complete = None
        self._rsync_log_fh = None
        # Partial rsync line carried until its remainder arrives, so the
        # host tag lands on every complete line even across chunk splits.
        self._rsync_log_carry = ""
        # fd holding the shared rsync-log lock while _rsync_log_fh is open.
        self._rsync_log_lock_fd = None
        self._current_pv_text = ""
        self._pty_master_fd = None
        self._session_log_file = None
        self._session_log_prev = None
        self._session_start_time = None
        self._finally_step = None
        self._finally_ran = False
        self._fatal_rc = None
        self._is_finally = False
        self._total_bytes_received = 0
        self._in_lock_wait = False
        # Epoch when the current lock wait began (None while not waiting),
        # shown by the Dashboard as "Waiting since <time>".
        self._lock_wait_started = None
        # The process group cancel() is stopping (None while none is), when
        # its SIGTERM went out, and whether SIGKILL has followed.
        self._stop_pgid = None
        self._stop_started = 0.0
        self._kill_sent = False
        # A start() that arrived while a stop was still in progress; it runs
        # once the stopped step's processes have ended.
        self._pending_start = None
        # True from the moment the step at current_step launched until the
        # step is left behind (current_step moves on). A cancel in between
        # owes that step its post-step callback; one outside it owes the
        # next step nothing, its work never having begun.
        self._step_started = False
        self._last_log_size_check = 0.0
        self._current_rsync_stderr = []
        # Per-stream (pipe fd) line reassembly for the current step.
        self._line_assemblers = {}

    def set_steps(self, steps):
        """Set the list of steps as BashStep objects."""
        self.steps = steps

    def set_finally_step(self, step):
        """Set a BashStep that runs even if a fatal step fails."""
        self._finally_step = step

    def prepare_session_log(self):
        """Create the session log file early so pre-run messages are captured.

        Idempotent: safe to call multiple times. Sets ZFSUTILITIES_LOG_FILE
        in the environment so that Python log_msg() writes to the session log.
        """
        if not self._session_log_file:
            self._create_session_log_file()
        if self._session_log_file and self._session_log_prev is None:
            self._session_log_prev = set_session_log(self._session_log_file)

    def _get_tab_type(self):
        """Map runner label to a clean tab type string."""
        label_lower = self.label.lower()
        if "offsite" in label_lower:
            return "offsite"
        elif "restore" in label_lower:
            return "restore"
        elif "prune" in label_lower or "retention" in label_lower:
            return "prune"
        elif "dataset" in label_lower:
            return "dataset"
        return "backup"

    def _create_session_log_file(self):
        path = session_log.create_session_log_file(self._get_tab_type())
        self._session_log_file = path
        return path

    def _write_raw_line(self, line):
        """Append a raw subprocess line to the session log file."""
        session_log.write_raw_line(self._session_log_file, line)

    def _write_session_trailer(self, rc=None, cancelled=False, bytes_transferred=0):
        session_log.write_session_trailer(
            self._session_log_file,
            self._session_start_time,
            rc=rc,
            cancelled=cancelled,
            bytes_transferred=bytes_transferred,
        )

    def _maybe_truncate_session_log(self):
        """Truncate the session log if it has grown beyond the cap.

        Called periodically while a runner is active.  Bash subprocesses share
        the same log file, so this also caps output written by child shells.
        After truncation the persistent index entry is removed so the Logs tab
        rescans the smaller file.
        """
        _, self._last_log_size_check = session_log.maybe_truncate_session_log(
            self._session_log_file,
            self._last_log_size_check,
            interval=_SESSION_LOG_SIZE_CHECK_INTERVAL,
        )

    def _log(self, msg):
        """Log to the GUI panel and session log file."""
        self._runner_log(msg)

    def _runner_log(self, msg, caller_file=None, caller_line=None):
        """Log *msg* to the GUI sink and this runner's session log.

        Uses the runner's own session log file so concurrent runners do not
        write Python-level messages into each other's logs.

        If *caller_file* and *caller_line* are provided, they are forwarded to
        log_msg() so the file:line prefix reflects the original message issuer
        rather than this wrapper. When they are not provided, the wrapper
        frames are skipped so the prefix still names the original issuer.
        """
        if caller_file is None or caller_line is None:
            caller_file, caller_line = _issuer_log_location()
        log_msg(
            msg,
            session_log_file=self._session_log_file,
            caller_file=caller_file,
            caller_line=caller_line,
        )

    def start(self, on_complete=None):
        if self.running:
            return
        if self._stop_pgid is not None:
            # The previous run's step is still stopping, at most until the
            # stop's bound.  Begin once it has ended, so a new step never
            # shares the runner with the old one's processes.
            if self._pending_start is not None:
                # One run begins, and it is the newer start that describes
                # it (its steps, its label); the earlier caller is not told
                # of an ending that is not its run's.
                self._log("INFO: Replacing a queued start that had not begun")
            self._pending_start = on_complete
            return
        if self.on_start:
            self.on_start()
        self.running = True
        self.current_step = 0
        self._step_started = False
        self._on_complete = on_complete
        self._session_start_time = time.time()
        self._in_lock_wait = False
        self._lock_wait_started = None
        self._finally_ran = False
        self._fatal_rc = None
        self._is_finally = False
        self._total_bytes_received = 0
        self._last_log_size_check = time.time()
        if not self._session_log_file:
            self._create_session_log_file()
        if self._session_log_file and self._session_log_prev is None:
            self._session_log_prev = set_session_log(self._session_log_file)
        _truncate_rsync_log()
        self._log(f"INFO: Starting {self.label.lower()}: {len(self.steps)} step(s)")
        self._update_progress(f"Starting {self.label.lower()}: {len(self.steps)} step(s)")
        self._run_next_step()

    def cancel(self):
        """Stop the run, the current step's whole process group included.

        A step's pipeline (``zfs send | pace_stream | zfs receive``) must not
        outlive its cancel: an orphaned receive keeps writing to the pool
        after the dataset lock has gone with its shell.  The group gets
        SIGTERM here and the regular process check watches it end
        (_check_stopping), so the GUI never blocks on a slow exit.
        """
        if self._stop_pgid is not None:
            # Already stopping; a start queued behind the stop is withdrawn.
            self._pending_start = None
            return
        process = self.process
        alive = process is not None and process.poll() is None
        if alive and self._in_lock_wait:
            # Only the lock wait ends; the step itself carries on.
            self._log("INFO: Interrupting lock wait")
            process.send_signal(signal.SIGINT)
            return
        self.running = False
        if alive and self._begin_stop(process):
            return
        if alive:
            # A step that leads no group of its own (never one this runner
            # spawned) is stopped on its own, unwatched: nothing then waits
            # for it to go, nor for the last of its output.
            process.terminate()
        self._finish_cancel(abandoned=alive)

    def _begin_stop(self, process):
        """SIGTERM the step's process group and hand it to the process check.

        Return True once the group is being watched.  Return False when
        *process* leads no group of its own, so there is no group to stop.
        """
        pgid = process_control.step_group_id(process.pid)
        if pgid is None:
            return False
        self._stop_pgid = pgid
        self._stop_started = time.monotonic()
        self._kill_sent = False
        self._log(f"INFO: Stopping {self.label.lower()}...")
        if not self._signal_stop_group(signal.SIGTERM):
            self._finish_cancel()
        return True

    def _signal_stop_group(self, sig):
        """Signal the group being stopped; return True while any of it exists."""
        try:
            return process_control.signal_group(self._stop_pgid, sig)
        except OSError as exc:
            self._log(f"WARN: Could not signal the step processes on {get_log_hostname()}: {exc}")
            return True

    def _check_stopping(self):
        """One tick of the stop cancel() began; True keeps the watch going.

        SIGKILL follows a group that outlives the first bound.  At the second
        the run ends regardless: what is still alive is named in a WARN, with
        the kernel wait that holds it, and left to die on its own.
        """
        try:
            elapsed = time.monotonic() - self._stop_started
            # Reap the step shell first: until then it still counts as a member.
            self.process.poll()
            members = process_control.group_members(self._stop_pgid)
            host = get_log_hostname()
            if members and elapsed >= process_control.KILL_AFTER_SECONDS and not self._kill_sent:
                self._kill_sent = True
                self._log(process_control.kill_warning(host))
                self._signal_stop_group(signal.SIGKILL)
            if not members:
                self._finish_cancel()
                return False
            if elapsed >= process_control.BOUND_SECONDS:
                for line in process_control.survivor_warnings(host, members):
                    self._log(line)
                self._finish_cancel(abandoned=True)
                return False
            return True
        except Exception as exc:
            self._log(f"WARN: Unexpected error while stopping step: {exc}")
            for line in traceback.format_exc().splitlines():
                self._log(f"WARN: {line}")
            self._finish_cancel(abandoned=True)
            return False

    def _finish_cancel(self, abandoned=False):
        """Close out a cancelled step once its processes have ended.

        With *abandoned*, processes outlived the stop's bound: what they
        still write is no longer collected, and nothing waits for them.
        """
        self._stop_pgid = None
        if not abandoned:
            # Every writer has ended, so the pipes read to EOF: keep the
            # step's last output.
            self._drain_remaining()
        # Keep the step's last unterminated output in the log.
        self._flush_partial_lines()
        self._line_assemblers = {}
        if not self._is_finally and self._step_started:
            step = self.steps[self.current_step]
            if step.post_callback is not None:
                try:
                    step.post_callback()
                except Exception as exc:
                    self._log(f"WARN: Post-step callback failed during cancel: {exc}")
        self._cleanup_io()
        self._end_cancelled()
        pending, self._pending_start = self._pending_start, None
        if pending is not None:
            self.start(on_complete=pending)

    def _end_cancelled(self):
        """Close out a run the operator cancelled.

        Shared by cancel() and the rc=9 user-abort exit so both endings
        leave the same record: a cancelled session-log trailer, a cancelled
        history entry (the Dashboard Tasks list draws finished rows from
        history), and a cancelled run notification.  The caller has already
        stopped the step process and released its I/O.
        """
        self.running = False
        self._write_raw_line(f"INFO: {self.label} cancelled")
        self._log(f"INFO: {self.label} cancelled")
        self._clear_input_events()
        self.set_stdin_enabled(False)
        if self.progress:
            self.progress(None, None)
        duration = time.time() - self._session_start_time if self._session_start_time else None
        self._write_session_trailer(cancelled=True)
        self._record_history("cancelled", duration or 0.0)
        notify_run_finished(
            result="cancelled",
            name=self.label,
            run_type=self._get_tab_type(),
            rc=None,
            duration=duration,
            bytes_transferred=self._total_bytes_received,
            log_file=self._session_log_file,
            session_log_file=self._session_log_file,
        )
        # Drop this run's session-log state so the next run prepares a fresh log.
        if self._session_log_prev is not None:
            restore_session_log(self._session_log_prev)
            self._session_log_prev = None
        self._session_log_file = None
        self._session_start_time = None
        if self._on_complete:
            self._on_complete(cancelled=True)

    def _record_history(self, result, duration):
        """Append this run's history entry, named as the Dashboard showed it live.

        ``operation_detail`` (e.g. "Rewrite Data: pool/ds") names the entry
        when a dialog set one; the type still comes from the runner label.
        """
        try:
            entry = build_entry(
                timestamp=datetime.now().isoformat(),
                run_type=self._get_tab_type(),
                name=self.operation_detail or self.label,
                duration=duration,
                result=result,
                bytes_transferred=self._total_bytes_received,
                log_file=self._session_log_file,
            )
            add_history_entry(entry)
        except Exception as exc:
            self._log(f"WARN: Could not add history entry: {exc}")

    def send_input(self, text):
        if self._pty_master_fd is not None:
            try:
                os.write(self._pty_master_fd, (text + "\n").encode())
            except (BrokenPipeError, OSError):
                pass

    @property
    def step_active(self):
        """True while this runner's current step subprocess is alive."""
        return bool(self.running) and self.process is not None and self.process.poll() is None

    def _emit_input_event(self, event, uuid=None, text=None):
        """Forward an input-hold protocol event to the GUI, if wired."""
        if self.input_event:
            self.input_event(self, event, uuid, text)

    def _clear_input_events(self):
        """Tell the GUI to drop every hold owned by this runner."""
        self._emit_input_event("clear")

    def log_input(self, msg):
        """Log an operator-input line to this runner's session log and panel.

        Used by the GUI for input-hold exchanges ("VERB: > 3 y" and
        friends) so they are attributed to the runner the operator is
        answering, not to whichever session log happens to be current.
        """
        self._runner_log(msg)

    def _update_progress(self, text=None):
        if not self.progress:
            return
        total = len(self.steps)
        if self._finally_step:
            total += 1
        if total == 0:
            return
        fraction = self.current_step / total
        self.progress(fraction, text or "")

    def _step_progress_text(self, text):
        total = max(len(self.steps), self.current_step + 1)
        return f"[{self.current_step + 1}/{total}] {text}"

    def _spawn_process(self, desc, cmd, is_rsync):
        """Spawn a subprocess with PTY and wire up I/O watchers."""
        self._current_desc = desc
        self._current_pv_text = ""
        # A new process brings new pipes; fd numbers may be reused.
        self._line_assemblers = {}
        if is_rsync:
            self._current_rsync_stderr = []
        self._log(f"INFO: {self._step_progress_text(desc)}")
        self._update_progress(self._step_progress_text(desc))

        master_fd, slave_fd = pty.openpty()
        attrs = termios.tcgetattr(master_fd)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(master_fd, termios.TCSANOW, attrs)
        self._pty_master_fd = master_fd

        try:
            child_env = os.environ.copy()
            if self._session_log_file:
                child_env["ZFSUTILITIES_LOG_INHERIT"] = "Y"
            # Arm the input-hold protocol for this job: its prompt helpers
            # (bash ask_yn/ask_line, python input_hold) announce questions
            # as ZFSU-INPUT-* markers this runner intercepts.  Put this
            # package on PYTHONPATH so python jobs can `import input_hold`.
            child_env["ZFSUTILITIES_INPUT_HOLD"] = "Y"
            # Locks this job's steps take name the job (the name the
            # Dashboard's Running Tasks list shows), not the helper script.
            child_env["ZFSLOCK_CALLER"] = self.operation_detail or self.label
            package_dir = os.path.dirname(os.path.abspath(__file__))
            prior = child_env.get("PYTHONPATH")
            child_env["PYTHONPATH"] = f"{package_dir}{os.pathsep}{prior}" if prior else package_dir
            # For ZFS steps, merge stdout into stderr so that bash stdout
            # (echo separators) and stderr (log_msg / zfs output) keep their
            # original order in the captured session log. Rsync steps keep
            # separate streams because rsync stdout is written to a dedicated
            # log file.
            # The step leads its own process group in both cases, so cancel()
            # stops the shell and every process it started as one.
            if is_rsync:
                self.process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=slave_fd,
                    env=child_env,
                    start_new_session=True,
                )
            else:
                self.process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=slave_fd,
                    env=child_env,
                    start_new_session=True,
                )
        except (OSError, FileNotFoundError) as e:
            os.close(master_fd)
            os.close(slave_fd)
            self._pty_master_fd = None
            self._log(f"WARN: Error launching: {e}")
            return False
        finally:
            os.close(slave_fd)

        self.set_stdin_enabled(True)

        os.set_blocking(self.process.stdout.fileno(), False)
        if self.process.stderr is not None:
            os.set_blocking(self.process.stderr.fileno(), False)

        if is_rsync:
            try:
                _ensure_rsync_log_dir()
                self._rsync_log_fh = open(RSYNC_LOG_FILE, "a")  # noqa: SIM115
                # Shared lock for the handle's lifetime: concurrent runners
                # append side by side, while the exclusive daily truncate
                # waits for every appender to close first. Fail-open —
                # losing the lock must not lose the log output.
                try:
                    lock_dir = os.path.dirname(RSYNC_LOG_LOCK_PATH)
                    if lock_dir:
                        os.makedirs(lock_dir, exist_ok=True)
                    self._rsync_log_lock_fd = os.open(
                        RSYNC_LOG_LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o644
                    )
                    fcntl.flock(self._rsync_log_lock_fd, fcntl.LOCK_SH)
                except OSError:
                    if self._rsync_log_lock_fd is not None:
                        try:
                            os.close(self._rsync_log_lock_fd)
                        except OSError:
                            pass
                    self._rsync_log_lock_fd = None
                self._rsync_log_fh.write(f"\n{'=' * 60}\n{desc}\n{'=' * 60}\n")
            except OSError:
                self._rsync_log_fh = None

        if is_rsync:
            out_cb = self._on_rsync_stdout
            err_cb = self._on_rsync_stderr
            self._stdout_source = GLib.io_add_watch(
                self.process.stdout.fileno(),
                GLib.PRIORITY_DEFAULT,
                GLib.IOCondition.IN | GLib.IOCondition.HUP,
                out_cb,
            )
            self._stderr_source = GLib.io_add_watch(
                self.process.stderr.fileno(),
                GLib.PRIORITY_DEFAULT,
                GLib.IOCondition.IN | GLib.IOCondition.HUP,
                err_cb,
            )
        else:
            # Merged output: everything arrives via stdout.
            self._stdout_source = GLib.io_add_watch(
                self.process.stdout.fileno(),
                GLib.PRIORITY_DEFAULT,
                GLib.IOCondition.IN | GLib.IOCondition.HUP,
                self._on_stderr,
            )
        GLib.timeout_add(250, self._check_process)
        self._step_started = True
        return True

    def _run_next_step(self):
        try:
            if not self.running or self.current_step >= len(self.steps):
                if self._finally_step and not self._finally_ran:
                    self._run_finally_step()
                    return
                self._finish()
                return
            step = self.steps[self.current_step]
            self._log(f"DEBUG: Starting step {self.current_step}: {step.description}")
            if step.pre_callback is not None:
                try:
                    step.pre_callback()
                except Exception as exc:
                    self._log(f"WARN: Pre-step callback failed: {exc}")
            if not self._spawn_process(step.description, step.command, step.is_rsync):
                # A step that never launched must not be reported as
                # success: _spawn_process already logged its launch error;
                # treat the step as failed (post_callback stays unrun — it
                # assumes the step's work happened) and finish rc=1, with
                # the finally step (if any) still running first.
                self._log(f"FATAL: Could not launch step: {step.description}")
                self._cleanup_io()
                self.set_stdin_enabled(False)
                if self._finally_step and not self._finally_ran:
                    self._fatal_rc = 1
                    GLib.idle_add(self._run_finally_step)
                else:
                    self._finish(rc=1)
                return
        except Exception as exc:
            self._log(f"WARN: Unexpected error while starting next step: {exc}")
            for line in traceback.format_exc().splitlines():
                self._log(f"WARN: {line}")
            self._cleanup_io()
            self.set_stdin_enabled(False)
            self._finish(rc=1)

    def _run_finally_step(self):
        if self._finally_ran or not self._finally_step:
            self._finish(rc=self._fatal_rc if self._fatal_rc is not None else 0)
            return
        self._finally_ran = True
        self._is_finally = True
        self.current_step = len(self.steps)
        step = self._finally_step
        if not self._spawn_process(step.description, step.command, step.is_rsync):
            self._finish(rc=self._fatal_rc if self._fatal_rc is not None else 0)

    def _on_stdout(self, fd, condition):
        if condition & GLib.IOCondition.IN:
            try:
                data = os.read(fd, 8192)
                if data:
                    assembler = self._line_assembler(fd, self._handle_stdout_line)
                    for line in assembler.feed(data):
                        self._handle_stdout_line(line)
                    return True
            except OSError:
                pass
        self._stdout_source = None
        return False

    def _handle_stdout_line(self, line):
        """Process one whole line from a separate (unmerged) stdout stream."""
        received_match = _ZFS_RECEIVED_RE.search(line)
        if received_match:
            self._total_bytes_received += _parse_human_size(received_match.group(1))
        if "Waiting for lock" in line:
            self._in_lock_wait = True
            self._lock_wait_started = time.time()
        elif "Lock is now available" in line or "Wait interrupted" in line:
            self._in_lock_wait = False
            self._lock_wait_started = None
        self.log(line)
        self._write_raw_line(line)

    def _on_stderr(self, fd, condition):
        if condition & GLib.IOCondition.IN:
            try:
                data = os.read(fd, 8192)
                if data:
                    assembler = self._line_assembler(fd, self._handle_output_segment)
                    for segment in assembler.feed(data):
                        self._handle_output_segment(segment)
                    return True
            except OSError:
                pass
        # This callback is registered on the merged stdout source for
        # non-rsync steps, so clear the stdout source ID when the stream ends.
        self._stdout_source = None
        return False

    def _handle_output_segment(self, segment):
        """Process one whole segment of a merged (or stderr) output stream.

        Segments are the pieces between ``\\r``/``\\n`` terminators, so each
        pv carriage-return update arrives as its own segment.
        """
        segment = segment.strip()
        if not segment:
            return
        marker = _INPUT_MARKER_RE.match(segment)
        if marker:
            kind = marker.group(1).lower()
            self._emit_input_event(kind, marker.group(2), marker.group(3))
            return
        if _PV_RATE_RE.search(segment):
            self._current_pv_text = segment
            self._update_progress(self._step_progress_text(segment))
            return
        # Regex: INFO: Processing\s+(.+?)\.\s*$
        # Purpose: Extract the dataset name from a log line announcing
        #          the start of a new send/receive step.
        # Group 1: dataset name  e.g. "threeamigos/proxmox"
        # Example: "INFO: Processing threeamigos/proxmox. " -> match
        #          "INFO: sending threeamigos/proxmox@snap" -> no match
        processing_match = re.search(r"INFO: Processing\s+(.+?)\.\s*$", segment)
        if processing_match:
            self._current_pv_text = ""
            self._update_progress(self._step_progress_text(processing_match.group(1)))
        received_match = _ZFS_RECEIVED_RE.search(segment)
        if received_match:
            self._total_bytes_received += _parse_human_size(received_match.group(1))
        if "Waiting for lock" in segment:
            self._in_lock_wait = True
            self._lock_wait_started = time.time()
        elif "Lock is now available" in segment or "Wait interrupted" in segment:
            self._in_lock_wait = False
            self._lock_wait_started = None
        self.log(segment)
        self._write_raw_line(segment)

    def _write_rsync_log_chunk(self, text):
        """Append rsync output to the persistent log with a host tag per line.

        Every stored rsync-pull.log line starts with ``[hostname]`` so lines
        read anywhere name the host that produced them. Chunks can split a
        line mid-way, so a partial trailing line is carried until its
        remainder arrives; rsync's piped output is newline-delimited.
        """
        if not self._rsync_log_fh:
            return
        lines = (self._rsync_log_carry + text).split("\n")
        self._rsync_log_carry = lines.pop()
        tag = f"[{get_log_hostname()}] "
        out = "".join(tag + line + "\n" for line in lines)
        if out:
            self._rsync_log_fh.write(out)
            self._rsync_log_fh.flush()

    def _on_rsync_stdout(self, fd, condition):
        if condition & GLib.IOCondition.IN:
            try:
                data = os.read(fd, 8192)
                if data and self._rsync_log_fh:
                    self._write_rsync_log_chunk(data.decode("utf-8", errors="replace"))
                    return True
            except OSError:
                pass
        self._stdout_source = None
        return False

    def _on_rsync_stderr(self, fd, condition):
        if condition & GLib.IOCondition.IN:
            try:
                data = os.read(fd, 8192)
                if data:
                    assembler = self._line_assembler(fd, self._handle_rsync_stderr_line)
                    for line in assembler.feed(data):
                        self._handle_rsync_stderr_line(line)
                    return True
            except OSError:
                pass
        self._stderr_source = None
        return False

    def _handle_rsync_stderr_line(self, line):
        """Process one whole rsync stderr line: keep it for diagnosis, log it."""
        stripped = line.strip()
        if stripped:
            desc = getattr(self, "_current_desc", "rsync")
            self._current_rsync_stderr.append(stripped)
            formatted = f"{desc}: {line}"
            self.log(formatted)
            self._write_raw_line(formatted)

    def _check_process(self):
        if self.process is None:
            return False
        if self._stop_pgid is not None:
            return self._check_stopping()
        if not self.running:
            return False
        self._maybe_truncate_session_log()
        try:
            rc = self.process.poll()
            if rc is None:
                # Show a fragment the step left unterminated (a prompt, the
                # newest pv update) once its stream has paused.
                self._flush_partial_lines(_PARTIAL_LINE_FLUSH_SECONDS)
            if rc is not None:
                self._log(f"DEBUG: Step {self.current_step} process exited rc={rc}")
                self._drain_remaining()
                # Any hold registered from drain-tail markers belongs to a
                # dead process; release this runner's holds after the drain.
                self._clear_input_events()

                if not self._is_finally and self.current_step < len(self.steps):
                    step = self.steps[self.current_step]
                    if step.post_callback is not None:
                        try:
                            step.post_callback()
                        except Exception as exc:
                            self._log(f"WARN: Post-step callback failed: {exc}")

                if getattr(self, "_is_finally", False):
                    if rc != 0:
                        self._log(f"WARN: Post-backup script exited with rc={rc}")
                    self._cleanup_io()
                    self.set_stdin_enabled(False)
                    self._finish(rc=self._fatal_rc if self._fatal_rc is not None else 0)
                    return False

                step = self.steps[self.current_step]
                if step.is_rsync:
                    desc = step.description
                    self._log(f"INFO: {desc} ... done (rc={rc})")
                    self._log(f"VERB: Rsync log on {_get_local_hostname()}: {RSYNC_LOG_FILE}")
                    _close_rsync_log_handle(self)
                if rc != 0:
                    self._log(f"WARN: Step exited with rc={rc}")
                    if step.is_rsync:
                        diagnosis = _diagnose_rsync_failure(rc, self._current_rsync_stderr)
                        if diagnosis:
                            self._log(f"WARN: {desc} failed: {diagnosis}")
                            self._current_rsync_stderr = []
                    if rc == 9:
                        self._log(f"INFO: {self.label} aborted by user")
                        self._cleanup_io()
                        self._end_cancelled()
                        return False
                    if step.fatal:
                        self._log(f"FATAL: Aborting {self.label.lower()} because step failed")
                        self._cleanup_io()
                        self.set_stdin_enabled(False)
                        if self._finally_step and not self._finally_ran:
                            self._fatal_rc = rc
                            GLib.idle_add(self._run_finally_step)
                            return False
                        self._finish(rc=rc)
                        return False
                self._cleanup_io()
                self.set_stdin_enabled(False)

                self.current_step += 1
                self._step_started = False
                GLib.idle_add(self._run_next_step)
                return False
            return True
        except Exception as exc:
            self._log(f"WARN: Unexpected error while checking process: {exc}")
            for line in traceback.format_exc().splitlines():
                self._log(f"WARN: {line}")
            self._cleanup_io()
            self.set_stdin_enabled(False)
            self._finish(rc=1)
            return False

    def _drain_remaining(self):
        """Read what the exited step left in its pipes, then flush every fragment.

        Lines go through the same per-stream handler as the live callbacks,
        so the tail of a step is treated exactly like the rest of its output;
        a fragment still buffered at exit is the step's last, unterminated
        line and is emitted as-is.
        """
        if self.process is None:
            return
        is_rsync = (
            self.steps[self.current_step].is_rsync if self.current_step < len(self.steps) else False
        )
        for pipe, is_err in [(self.process.stdout, False), (self.process.stderr, True)]:
            if pipe is None or pipe.closed:
                continue
            try:
                fd = pipe.fileno()
                if is_rsync and not is_err:
                    while True:
                        data = os.read(fd, 8192)
                        if not data:
                            break
                        self._write_rsync_log_chunk(data.decode("utf-8", errors="replace"))
                    continue
                handler = (
                    self._handle_rsync_stderr_line if is_rsync else self._handle_output_segment
                )
                assembler = self._line_assembler(fd, handler)
                while True:
                    data = os.read(fd, 8192)
                    if not data:
                        break
                    for line in assembler.feed(data):
                        assembler.handler(line)
            except (OSError, ValueError):
                pass
        self._flush_partial_lines()
        self._line_assemblers = {}

    def _line_assembler(self, fd, handler):
        """Return the line assembler for output stream *fd*, creating it if new."""
        assembler = self._line_assemblers.get(fd)
        if assembler is None:
            assembler = _LineAssembler(handler)
            self._line_assemblers[fd] = assembler
        return assembler

    def _flush_partial_lines(self, max_age=None):
        """Emit buffered unterminated fragments through their stream handlers.

        With *max_age*, only fragments whose stream has been silent at least
        that long are emitted — a prompt without a newline or the newest pv
        update.  Without it (step exit, cancel) every fragment is emitted.
        """
        for assembler in list(self._line_assemblers.values()):
            fragment = assembler.take_partial(max_age)
            if fragment is not None:
                assembler.handler(fragment)

    def _cleanup_io(self):
        try:
            ctx = GLib.MainContext.default()
            if self._stdout_source is not None:
                try:
                    if ctx.find_source_by_id(self._stdout_source) is not None:
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            GLib.source_remove(self._stdout_source)
                except Exception as exc:
                    self._log(f"DEBUG: Could not remove stdout source: {exc}")
                self._stdout_source = None
            if self._stderr_source is not None:
                try:
                    if ctx.find_source_by_id(self._stderr_source) is not None:
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            GLib.source_remove(self._stderr_source)
                except Exception as exc:
                    self._log(f"DEBUG: Could not remove stderr source: {exc}")
                self._stderr_source = None
        except Exception as exc:
            self._log(f"DEBUG: Could not access main context for cleanup: {exc}")
        if self._pty_master_fd is not None:
            try:
                os.close(self._pty_master_fd)
            except OSError:
                pass
            self._pty_master_fd = None
        if self.process:
            for pipe in (self.process.stdout, self.process.stderr):
                if pipe:
                    try:
                        pipe.close()
                    except OSError:
                        pass
        # Release the rsync log handle (and its shared lock) on abnormal
        # ends; the normal step-exit path closes it after "done".
        _close_rsync_log_handle(self)

    def _finish(self, rc=0):
        self.running = False
        try:
            self._clear_input_events()
            self.set_stdin_enabled(False)
            if self.progress:
                self.progress(None, None)
            if rc:
                self._log(f"WARN: {self.label} failed (rc={rc})")
            else:
                self._log(f"INFO: {self.label} complete")
        except Exception as exc:
            self._log(f"WARN: Error during finish UI cleanup: {exc}")

        duration = time.time() - self._session_start_time if self._session_start_time else 0.0
        result = "success" if rc == 0 else "failed"
        self._record_history(result, duration)

        # Pass the session-log path explicitly: delivery may continue on a
        # daemon thread after this runner has cleared its own references.
        notify_run_finished(
            result=result,
            name=self.label,
            run_type=self._get_tab_type(),
            rc=rc,
            duration=duration,
            bytes_transferred=self._total_bytes_received,
            log_file=self._session_log_file,
            session_log_file=self._session_log_file,
        )

        try:
            self._write_session_trailer(rc=rc, bytes_transferred=self._total_bytes_received)
        except Exception as exc:
            self._log(f"WARN: Could not write session trailer: {exc}")

        # Drop this run's session-log state so the next run prepares a fresh log.
        if self._session_log_prev is not None:
            try:
                restore_session_log(self._session_log_prev)
            except Exception as exc:
                self._log(f"WARN: Could not restore previous session log: {exc}")
            self._session_log_prev = None
        self._session_log_file = None
        self._session_start_time = None
        if self._on_complete:
            try:
                self._on_complete(cancelled=False, rc=rc)
            except Exception as exc:
                self._log(f"WARN: on_complete callback failed: {exc}")
