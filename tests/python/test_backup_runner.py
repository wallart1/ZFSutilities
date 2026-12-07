"""Tests for backup_runner.py — session logging and byte counting."""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch


@contextmanager
def _patch_log_dirs(tmpdir):
    """Patch session_log and log_index to use tmpdir as SESSION_LOG_DIR.

    The runner's rsync log lives under /var/log/zfsutilities, which the
    unprivileged CI runner user cannot create; redirect it into tmpdir so
    start()'s truncate-and-append path stays hermetic (on a dev host the
    root-owned directory already exists and masks the permission failure).
    """
    lock_path = os.path.join(tmpdir, ".log_index.lock")
    rsync_dir = os.path.join(tmpdir, "rsync-logs")
    with (
        patch("session_log.SESSION_LOG_DIR", tmpdir),
        patch("log_index.SESSION_LOG_DIR", tmpdir),
        patch("file_locking.LOG_INDEX_LOCK_PATH", lock_path),
        patch.object(br, "RSYNC_LOG_DIR", rsync_dir),
        patch.object(br, "RSYNC_LOG_FILE", os.path.join(rsync_dir, "rsync-backup.log")),
    ):
        yield


REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

# Mock GTK/WebKit so gi.repository imports succeed without a display.
# The runner module is imported once per session and never replaced:
# this suite patches it by object (br.…), and by name (patch("backup_runner.…")
# resolves it from sys.modules), which agree only while both mean the same
# module. So nothing evicts it: the suites that drive the real engine
# (test_offsite_e2e, the ITF guest driver) bind the real GLib for their own
# runs instead (e2e_support.real_glib_bound), whatever copy is cached here.
import log_index as li
import process_control as pc
from logging_config import get_log_hostname
from test_support import (
    capture_logs,
    kill_marked,
    marked_names,
    marked_pids,
    mock_gtk,
    reaped_pid,
    temp_config_dir,
)

with mock_gtk():
    import backup_runner as br
    from command_builders import BashStep


class TestPrepareSessionLog(unittest.TestCase):
    """prepare_session_log() creates the file and manages the environment."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def test_creates_file_and_sets_env(self):
        runner = self._runner()
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("session_log.SESSION_LOG_DIR", tmpdir):
                runner.prepare_session_log()
                self.assertIsNotNone(runner._session_log_file)
                self.assertTrue(os.path.isfile(runner._session_log_file))
                self.assertEqual(
                    os.environ.get("ZFSUTILITIES_LOG_FILE"),
                    runner._session_log_file,
                )

    def test_idempotent(self):
        runner = self._runner()
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("session_log.SESSION_LOG_DIR", tmpdir):
                runner.prepare_session_log()
                first_file = runner._session_log_file
                runner.prepare_session_log()
                self.assertEqual(runner._session_log_file, first_file)

    def test_preserves_previous_log_file(self):
        runner = self._runner()
        previous = os.path.join(tempfile.gettempdir(), "previous.log")
        os.environ["ZFSUTILITIES_LOG_FILE"] = previous
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                with _patch_log_dirs(tmpdir):
                    runner.prepare_session_log()
                    self.assertEqual(runner._session_log_prev[0], previous)
                    runner.cancel()
                    self.assertEqual(os.environ.get("ZFSUTILITIES_LOG_FILE"), previous)
        finally:
            if "ZFSUTILITIES_LOG_FILE" in os.environ:
                del os.environ["ZFSUTILITIES_LOG_FILE"]
            if "ZFSUTILITIES_LOG_INHERIT" in os.environ:
                del os.environ["ZFSUTILITIES_LOG_INHERIT"]

    def test_runner_log_uses_own_session_log(self):
        """_runner_log writes to the runner's file even if env points elsewhere."""
        runner = self._runner()
        other_log = os.path.join(tempfile.gettempdir(), "other-runner.log")
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                with _patch_log_dirs(tmpdir):
                    runner.prepare_session_log()
                    own_log = runner._session_log_file
                    os.environ["ZFSUTILITIES_LOG_FILE"] = other_log
                    runner._runner_log("INFO: own-log message")
                    with open(own_log) as fh:
                        self.assertIn("own-log message", fh.read())
        finally:
            if os.path.isfile(other_log):
                os.unlink(other_log)
            if "ZFSUTILITIES_LOG_FILE" in os.environ:
                del os.environ["ZFSUTILITIES_LOG_FILE"]
            if "ZFSUTILITIES_LOG_INHERIT" in os.environ:
                del os.environ["ZFSUTILITIES_LOG_INHERIT"]

    def test_runner_log_forwards_caller_location(self):
        """_runner_log passes caller_file/caller_line through to log_msg."""
        runner = self._runner()
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                with _patch_log_dirs(tmpdir):
                    runner.prepare_session_log()
                    own_log = runner._session_log_file
                    runner._runner_log(
                        "INFO: remote message",
                        caller_file="/other/module.py",
                        caller_line=42,
                    )
                    with open(own_log) as fh:
                        content = fh.read()
                    self.assertIn("remote message", content)
                    self.assertIn("/other/module.py:42:", content)
        finally:
            if "ZFSUTILITIES_LOG_FILE" in os.environ:
                del os.environ["ZFSUTILITIES_LOG_FILE"]
            if "ZFSUTILITIES_LOG_INHERIT" in os.environ:
                del os.environ["ZFSUTILITIES_LOG_INHERIT"]


class TestGetTabType(unittest.TestCase):
    """Runner label maps to the correct session-log/history type."""

    def _runner(self, label):
        return br.BackupRunner(MagicMock(), MagicMock(), label=label)

    def test_backup_label_returns_backup(self):
        self.assertEqual(self._runner("Backup")._get_tab_type(), "backup")

    def test_offsite_label_returns_offsite(self):
        self.assertEqual(self._runner("Offsite backup")._get_tab_type(), "offsite")

    def test_restore_label_returns_restore(self):
        self.assertEqual(self._runner("Restore")._get_tab_type(), "restore")

    def test_prune_label_returns_prune(self):
        self.assertEqual(self._runner("Prune")._get_tab_type(), "prune")

    def test_retention_label_returns_prune(self):
        self.assertEqual(self._runner("Retention")._get_tab_type(), "prune")

    def test_dataset_action_label_returns_dataset(self):
        self.assertEqual(self._runner("Dataset action")._get_tab_type(), "dataset")


class TestSpawnFailureAsStepFailure(unittest.TestCase):
    """A step whose process never launches must fail the run.

    The old behaviour silently skipped the step and finished rc=0 — an
    operation could report success having done none of its work (the
    Rewrite Data "complete with no rewrite" defect class).
    """

    def _runner(self, finally_step=None):
        runner = br.BackupRunner(MagicMock(), MagicMock(), label="Dataset action")
        post = MagicMock()
        runner.set_steps(
            [BashStep(["true"], "step one", is_rsync=False, fatal=False, post_callback=post)]
        )
        if finally_step is not None:
            runner.set_finally_step(finally_step)
        return runner, post

    def test_spawn_failure_fails_the_run(self):
        runner, post = self._runner()
        completed = []
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            _patch_log_dirs(tmpdir),
            patch.object(runner, "_spawn_process", return_value=False),
            patch.object(br, "build_entry", MagicMock()),
            patch.object(br, "add_history_entry", MagicMock()),
            capture_logs() as logs,
        ):
            runner.start(on_complete=lambda **kwargs: completed.append(kwargs))
        self.assertEqual(completed, [{"cancelled": False, "rc": 1}])
        self.assertFalse(runner.running)
        # The post-callback assumes the step's work happened; a step that
        # never launched must not run it.
        post.assert_not_called()
        self.assertTrue(
            any("FATAL: Could not launch step: step one" in line for line in logs), logs
        )

    def test_spawn_failure_runs_the_finally_step_then_fails(self):
        finally_post = MagicMock()
        finally_step = BashStep(["true"], "post step", is_rsync=False, post_callback=finally_post)
        runner, _post = self._runner(finally_step=finally_step)
        completed = []
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            _patch_log_dirs(tmpdir),
            patch.object(runner, "_spawn_process", return_value=False),
            patch.object(br, "build_entry", MagicMock()),
            patch.object(br, "add_history_entry", MagicMock()),
            patch.object(br.GLib, "idle_add", side_effect=lambda fn, *a: (fn(*a), False)[1]),
            capture_logs() as logs,
        ):
            runner.start(on_complete=lambda **kwargs: completed.append(kwargs))
        self.assertEqual(completed, [{"cancelled": False, "rc": 1}])
        self.assertTrue(runner._finally_ran, "the finally step must still run before finishing")
        self.assertTrue(
            any("FATAL: Could not launch step: step one" in line for line in logs), logs
        )


class TestReceivedByteCounting(unittest.TestCase):
    """Byte counting works from stderr, stdout, and drain_remaining."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def test_on_stderr_parses_received_line(self):
        runner = self._runner()
        runner._total_bytes_received = 0
        with patch("os.read", return_value=b"received 312B stream in 0.12 seconds\n"):
            result = runner._on_stderr(0, br.GLib.IOCondition.IN)
        self.assertEqual(runner._total_bytes_received, 312)
        self.assertTrue(result)

    def test_on_stderr_parses_gib_size(self):
        runner = self._runner()
        runner._total_bytes_received = 0
        with patch("os.read", return_value=b"received 2GiB stream in 5.00 seconds\n"):
            runner._on_stderr(0, br.GLib.IOCondition.IN)
        self.assertEqual(runner._total_bytes_received, 2 * 1024**3)

    def test_on_stderr_parses_bare_m_size(self):
        """Bare 'M' suffix from zfs receive must be counted (regression)."""
        runner = self._runner()
        runner._total_bytes_received = 0
        with patch("os.read", return_value=b"received 319M stream in 8.46 seconds\n"):
            runner._on_stderr(0, br.GLib.IOCondition.IN)
        self.assertEqual(runner._total_bytes_received, 319 * 1000**2)

    def test_on_stdout_parses_received_line(self):
        runner = self._runner()
        runner._total_bytes_received = 0
        with patch("os.read", return_value=b"received 1MiB stream in 1.00 seconds\n"):
            runner._on_stdout(0, br.GLib.IOCondition.IN)
        self.assertEqual(runner._total_bytes_received, 1024 * 1024)

    def test_drain_remaining_parses_received_line(self):
        runner = self._runner()
        runner._total_bytes_received = 0
        runner.steps = [BashStep([], "step", is_rsync=False, fatal=False)]
        fake_process = MagicMock()
        fake_process.stdout.fileno.return_value = 3
        fake_process.stdout.closed = False
        fake_process.stderr.fileno.return_value = 4
        fake_process.stderr.closed = False
        runner.process = fake_process

        stderr_calls = [0]

        def fake_read(fd, _size):
            if fd == 3:
                return b""
            if fd == 4:
                stderr_calls[0] += 1
                if stderr_calls[0] == 1:
                    return b"received 500B stream in 0.50 seconds"
                return b""
            return b""

        with patch("os.read", side_effect=fake_read):
            runner._drain_remaining()
        self.assertEqual(runner._total_bytes_received, 500)

    def test_pv_rate_lines_not_counted(self):
        runner = self._runner()
        runner._total_bytes_received = 0
        pv_line = b" 100MiB 0:00:05 [20MiB/s] [===================>] 100%"
        with patch("os.read", return_value=pv_line):
            runner._on_stderr(0, br.GLib.IOCondition.IN)
        self.assertEqual(runner._total_bytes_received, 0)


class TestSubprocessOutputLogging(unittest.TestCase):
    """Subprocess output is displayed in the GUI and written once to the log."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def test_on_stderr_writes_subprocess_line_once(self):
        """Regression: subprocess output appeared twice in the session log."""
        runner = self._runner()
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            log_path = runner._session_log_file
            line = "INFO: Processing threeamigos/proxmox."

            def fake_read(fd, _size):
                if fd == 0:
                    return (line + "\n").encode()
                return b""

            with patch("os.read", side_effect=fake_read):
                runner._on_stderr(0, br.GLib.IOCondition.IN)

            with open(log_path) as fh:
                content = fh.read()
        self.assertEqual(content.count(line), 1)
        runner.log.assert_called_once_with(line)

    def test_drain_remaining_writes_subprocess_line_once(self):
        """Regression: drain_remaining also duplicated subprocess output."""
        runner = self._runner()
        runner.steps = [BashStep([], "step", is_rsync=False, fatal=False)]
        fake_process = MagicMock()
        fake_process.stdout.fileno.return_value = 3
        fake_process.stdout.closed = False
        fake_process.stderr.fileno.return_value = 4
        fake_process.stderr.closed = False
        runner.process = fake_process

        line = "received 500B stream in 0.50 seconds"
        calls = [0]

        def fake_read(fd, _size):
            if fd == 3:
                return b""
            if fd == 4:
                calls[0] += 1
                if calls[0] == 1:
                    return line.encode()
                return b""
            return b""

        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            log_path = runner._session_log_file
            with patch("os.read", side_effect=fake_read):
                runner._drain_remaining()

            with open(log_path) as fh:
                content = fh.read()
        self.assertEqual(content.count(line), 1)
        runner.log.assert_called_once_with(line)

    def test_on_stdout_writes_subprocess_line_once(self):
        """Regression: merged stdout output also duplicated subprocess output."""
        runner = self._runner()
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            log_path = runner._session_log_file
            line = "INFO: Processing threeamigos/proxmox."

            def fake_read(fd, _size):
                if fd == 0:
                    return (line + "\n").encode()
                return b""

            with patch("os.read", side_effect=fake_read):
                runner._on_stdout(0, br.GLib.IOCondition.IN)

            with open(log_path) as fh:
                content = fh.read()
        self.assertEqual(content.count(line), 1)
        runner.log.assert_called_once_with(line)

    def test_on_rsync_stderr_writes_subprocess_line_once(self):
        """Regression: rsync stderr output also duplicated subprocess output."""
        runner = self._runner()
        runner._current_desc = "pull"
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            log_path = runner._session_log_file
            line = "rsync warning message"
            formatted = "pull: rsync warning message"

            def fake_read(fd, _size):
                if fd == 0:
                    return (line + "\n").encode()
                return b""

            with patch("os.read", side_effect=fake_read):
                runner._on_rsync_stderr(0, br.GLib.IOCondition.IN)

            with open(log_path) as fh:
                content = fh.read()
        self.assertEqual(content.count(formatted), 1)
        runner.log.assert_called_once_with(formatted)


class TestRsyncLogPointer(unittest.TestCase):
    """A finished rsync step points at its log, naming the host it lives on."""

    def test_rsync_step_logs_verb_pointer_with_hostname(self):
        runner = br.BackupRunner(MagicMock(), MagicMock())
        runner.running = True
        runner.steps = [
            BashStep([], "rsync step", is_rsync=True, fatal=False),
            BashStep([], "step2", is_rsync=False, fatal=False),
        ]
        runner.current_step = 0
        runner._finally_step = None
        runner._session_start_time = time.time()
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()

            fake_process = MagicMock()
            fake_process.poll.return_value = 0
            fake_process.stdout.fileno.return_value = 3
            fake_process.stdout.closed = True
            fake_process.stderr.fileno.return_value = 4
            fake_process.stderr.closed = True
            runner.process = fake_process

            with patch.object(runner, "_log") as mock_log:
                runner._check_process()
            expected = f"VERB: Rsync log on {br._get_local_hostname()}: {br.RSYNC_LOG_FILE}"

        mock_log.assert_any_call(expected)
        self.assertFalse(
            any("INFO: Rsync log" in str(c) for c in mock_log.call_args_list),
            "the rsync log pointer must not stay at INFO",
        )


class TestAbortHandling(unittest.TestCase):
    """Operation-abort exit code (9) stops the runner cleanly."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def test_rc_nine_aborts_operation(self):
        runner = self._runner()
        on_complete = MagicMock()
        runner._on_complete = on_complete
        runner.running = True
        runner.steps = [BashStep([], "step1", is_rsync=False, fatal=False)]
        runner._finally_step = None
        runner._session_start_time = time.time()
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()

            fake_process = MagicMock()
            fake_process.poll.return_value = 9
            fake_process.stdout.fileno.return_value = 3
            fake_process.stdout.closed = True
            fake_process.stderr.fileno.return_value = 4
            fake_process.stderr.closed = True
            runner.process = fake_process

            runner._check_process()

        self.assertFalse(runner.running)
        on_complete.assert_called_once_with(cancelled=True)

    def test_rc_nine_calls_post_callback(self):
        runner = self._runner()
        runner.running = True
        post = MagicMock()
        runner.steps = [BashStep([], "step1", is_rsync=False, fatal=False, post_callback=post)]
        runner.current_step = 0
        runner._finally_step = None
        runner._session_start_time = time.time()
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()

            fake_process = MagicMock()
            fake_process.poll.return_value = 9
            fake_process.stdout.fileno.return_value = 3
            fake_process.stdout.closed = True
            fake_process.stderr.fileno.return_value = 4
            fake_process.stderr.closed = True
            runner.process = fake_process

            runner._check_process()

        post.assert_called_once_with()

    def test_cancel_sends_sigint_during_lock_wait(self):
        runner = self._runner()
        runner.running = True
        runner._in_lock_wait = True
        fake_process = MagicMock()
        fake_process.poll.return_value = None
        runner.process = fake_process
        runner.cancel()
        fake_process.send_signal.assert_called_once_with(signal.SIGINT)
        fake_process.terminate.assert_not_called()
        self.assertTrue(runner.running)

    def test_cancel_terminates_when_not_in_lock_wait(self):
        """A step that leads no process group is stopped on its own, at once."""
        runner = self._runner()
        on_complete = MagicMock()
        runner._on_complete = on_complete
        runner.running = True
        runner._in_lock_wait = False
        fake_process = MagicMock()
        fake_process.pid = reaped_pid()
        fake_process.poll.return_value = None
        runner.process = fake_process
        runner.cancel()
        fake_process.terminate.assert_called_once()
        fake_process.send_signal.assert_not_called()
        self.assertFalse(runner.running)
        on_complete.assert_called_once_with(cancelled=True)

    @patch("backup_runner.add_history_entry")
    def test_fatal_pre_backup_command_logs_abort_message(self, _mock_add):
        runner = self._runner()
        runner.label = "Backup"
        runner.running = True
        runner.current_step = 0
        runner._session_start_time = time.time()
        runner.steps = [BashStep([], "Pre-backup command", is_rsync=False, fatal=True)]
        runner._on_complete = MagicMock()
        fake_process = MagicMock()
        fake_process.poll.return_value = 1
        fake_process.stdout.fileno.return_value = 3
        fake_process.stdout.closed = True
        fake_process.stderr.fileno.return_value = 4
        fake_process.stderr.closed = True
        runner.process = fake_process

        with patch.object(runner, "_log") as mock_log:
            runner._check_process()

        mock_log.assert_any_call("FATAL: Aborting backup because step failed")


class TestCancelStopsProcessGroup(unittest.TestCase):
    """Cancel ends the step shell and every process it started.

    Regression (2026-12-04): cancel signalled the step shell alone,
    so an offsite ``zfs send | pace_stream | zfs receive`` outlived its cancel
    for hours and kept writing to the pool with the dataset lock gone.

    Each test spawns a real step whose members block without sleeping (a
    ``tail -f`` on a file nothing appends to) and carry a unique argv marker,
    so a survivor can be told from every other process on the host.  Every
    wait on a real process has a deadline; none of them needs a tenth of it.
    """

    WAIT_SECONDS = 10.0

    # Step scripts.  ``{marker}`` and ``{blocker}`` are filled in per runner.
    # HOLD blocks until signalled; STUBBORN does too and ignores SIGTERM;
    # PIPELINE is a transfer's shape (send, pacer, receive) in a subshell.
    HOLD = "exec -a {marker} tail -f {blocker}"
    STUBBORN = "trap '' TERM; exec -a {marker} tail -f {blocker}"
    PIPELINE = (
        "exec -a {marker}-send tail -f {blocker}"
        " | exec -a {marker}-pace cat | exec -a {marker}-recv cat"
    )

    # Survivors as group_members() reports them, for the bounded-stop test.
    SURVIVORS = ((4101, "zfs", "D", "arc_wait_for_evict"), (4102, "python3", "S", "pipe_read"))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.blocker = os.path.join(tmp.name, "blocker")
        Path(self.blocker).touch()
        log_dirs = _patch_log_dirs(tmp.name)
        log_dirs.__enter__()
        self.addCleanup(log_dirs.__exit__, None, None, None)
        for target in ("add_history_entry", "notify_run_finished"):
            stopped = patch.object(br, target).start()
            self.addCleanup(stopped.stop)
        # One sink for both kinds of output: the step's lines (self.log) and
        # the runner's own messages (log_msg).
        self.lines = []
        self.on_complete = MagicMock()
        logged = patch.object(
            br, "log_msg", side_effect=lambda msg, **_where: self.lines.append(msg)
        )
        logged.start()
        self.addCleanup(logged.stop)
        # The runner whose 250 ms check _until() runs.
        self._running = None

    def _until(self, condition, what):
        """Run the runner's own 250 ms check until *condition* holds."""
        deadline = time.monotonic() + self.WAIT_SECONDS
        while time.monotonic() < deadline:
            if self._running is not None:
                self._running._check_process()
            if condition():
                return
            time.sleep(0.01)
        self.fail(f"{what}: did not happen within {self.WAIT_SECONDS:g}s")

    def _cancel_and_wait(self, runner):
        """Cancel *runner* and run its check until the stop has ended."""
        runner.cancel()
        self._until(lambda: runner._stop_pgid is None, "the stop to finish")

    def _start(self, template, is_rsync=False, names=("tail",)):
        """Run *template* as a real step; return (runner, marker, Popen).

        The step gets a marker of its own and is given until the deadline to
        show exactly the programs in *names*, so no test cancels before the
        processes it means to stop exist: until bash runs its exec, a marked
        command line still belongs to bash, without the program's traits.
        """
        marker = f"zfsu-cancel-{uuid.uuid4().hex}"
        self.addCleanup(kill_marked, marker)
        script = template.format(marker=marker, blocker=self.blocker)
        runner = br.BackupRunner(self.lines.append, MagicMock())
        runner.set_steps([BashStep(["bash", "-c", script], "step", is_rsync=is_rsync, fatal=False)])
        runner.running = True
        runner._session_start_time = time.time()
        runner._on_complete = self.on_complete
        runner.prepare_session_log()
        step = runner.steps[0]
        self.assertTrue(runner._spawn_process(step.description, step.command, is_rsync))
        self._running = runner
        self._until(
            lambda: marked_names(marker) == set(names),
            "the step to start",
        )
        return runner, marker, runner.process

    def test_step_leads_its_own_process_group(self):
        """The step shell's pid names a group of its own, in both step kinds."""
        for is_rsync in (False, True):
            with self.subTest(is_rsync=is_rsync):
                runner, _marker, process = self._start(self.HOLD, is_rsync=is_rsync)
                self.assertEqual(os.getpgid(process.pid), process.pid)
                self.assertEqual(os.getsid(process.pid), process.pid)
                self._cancel_and_wait(runner)

    def test_cancel_ends_the_shell_and_its_whole_pipeline(self):
        runner, marker, process = self._start(self.PIPELINE, names=("bash", "tail", "cat"))
        log_path = runner._session_log_file
        runner.cancel()
        # The stop is watched, never waited for: the caller gets control back.
        self.assertFalse(runner.running)
        self.on_complete.assert_not_called()
        self._until(lambda: runner._stop_pgid is None, "the stop to finish")
        self.assertEqual(marked_pids(marker), [])
        self.assertEqual(pc.group_members(process.pid), [])
        self.on_complete.assert_called_once_with(cancelled=True)
        with open(log_path) as fh:
            self.assertIn("# END: cancelled", fh.read())

    def test_cancel_keeps_the_step_output_not_yet_read(self):
        runner, _marker, _process = self._start("echo last words; " + self.HOLD)
        runner.cancel()
        self._until(lambda: runner._stop_pgid is None, "the stop to finish")
        self.assertIn("last words", self.lines)

    def test_a_refused_group_signal_is_named_and_the_watch_carries_on(self):
        """A signal the kernel refuses is a WARN naming the host; the stop
        is still watched, and ends when the group is really gone."""
        runner, marker, _process = self._start(self.HOLD)
        refused = PermissionError(13, "Operation not permitted")
        with patch.object(pc, "signal_group", side_effect=refused):
            runner.cancel()
        self.assertIn(
            f"WARN: Could not signal the step processes on {get_log_hostname()}: {refused}",
            self.lines,
        )
        self.assertIsNotNone(runner._stop_pgid)
        self.on_complete.assert_not_called()
        # Nothing was signalled: the step is whole, and the watch ends it.
        self.assertEqual(len(marked_pids(marker)), 1)
        self.assertTrue(pc.signal_group(runner._stop_pgid, signal.SIGTERM))
        self._until(lambda: runner._stop_pgid is None, "the stop to finish")
        self.assertEqual(marked_pids(marker), [])
        self.on_complete.assert_called_once_with(cancelled=True)

    def test_a_group_already_gone_ends_the_cancel_at_once(self):
        """Nothing left to signal: the cancel finishes now, with no watch."""
        runner, marker, process = self._start(self.HOLD)
        with patch.object(pc, "signal_group", return_value=False) as signalled:
            runner.cancel()
        signalled.assert_called_once_with(process.pid, signal.SIGTERM)
        self.assertIsNone(runner._stop_pgid)
        self.assertFalse(runner.running)
        self.on_complete.assert_called_once_with(cancelled=True)
        # The stand-in sent nothing: the step is ended here instead.
        kill_marked(marker)
        process.wait(timeout=5)

    def test_member_ignoring_sigterm_is_killed_at_the_kill_bound(self):
        runner, marker, _process = self._start(self.STUBBORN)
        runner.cancel()
        # Before the bound the step only gets the SIGTERM it ignores.
        self.assertTrue(runner._check_process())
        self.assertEqual(len(marked_pids(marker)), 1)
        self.assertFalse(runner._kill_sent)
        # Ten seconds on, the next tick escalates.
        runner._stop_started -= pc.KILL_AFTER_SECONDS + 1
        self._until(lambda: runner._stop_pgid is None, "the forced stop to finish")
        self.assertTrue(runner._kill_sent)
        self.assertEqual(marked_pids(marker), [])
        self.assertIn(pc.kill_warning(get_log_hostname()), self.lines)

    def test_survivors_outliving_the_bound_are_named_and_left(self):
        runner, _marker, _process = self._start(self.PIPELINE, names=("bash", "tail", "cat"))
        runner.cancel()
        with patch.object(pc, "group_members", return_value=self.SURVIVORS):
            runner._stop_started -= pc.BOUND_SECONDS + 1
            self.assertFalse(runner._check_process())
        # The run ends at the bound, and the log says what is still alive.
        self.assertIsNone(runner._stop_pgid)
        self.on_complete.assert_called_once_with(cancelled=True)
        host = get_log_hostname()
        for line in [pc.kill_warning(host), *pc.survivor_warnings(host, self.SURVIVORS)]:
            self.assertIn(line, self.lines)
        self.assertIn(f"WARN: {host}: pid 4101 (zfs) state D, wait arc_wait_for_evict", self.lines)

    def test_start_during_a_stop_runs_after_the_stop_ends(self):
        runner, marker, first = self._start(self.PIPELINE, names=("bash", "tail", "cat"))
        runner.cancel()
        second_marker = f"zfsu-cancel-{uuid.uuid4().hex}"
        self.addCleanup(kill_marked, second_marker)
        script = self.HOLD.format(marker=second_marker, blocker=self.blocker)
        runner.set_steps([BashStep(["bash", "-c", script], "second", is_rsync=False, fatal=False)])
        runner.start(on_complete=self.on_complete)
        # Nothing new is spawned while the old step is still stopping.
        self.assertIs(runner.process, first)
        self.assertFalse(runner.running)
        self._until(
            lambda: runner.running and runner.process is not first,
            "the queued start to run",
        )
        # The old run closed out first, with its own cancelled ending, and
        # every process of it is gone before the new one starts.
        self.on_complete.assert_called_once_with(cancelled=True)
        self.assertEqual(marked_pids(marker), [])
        self.assertTrue(runner._check_process())
        runner.cancel()
        self._until(lambda: runner._stop_pgid is None, "the stop to finish")
        self.assertEqual(marked_pids(second_marker), [])

    def test_cancel_during_a_stop_withdraws_the_queued_start(self):
        runner, _marker, first = self._start(self.PIPELINE, names=("bash", "tail", "cat"))
        runner.cancel()
        runner.start(on_complete=self.on_complete)
        runner.cancel()
        self._until(lambda: runner._stop_pgid is None, "the stop to finish")
        self.assertFalse(runner.running)
        self.assertIs(runner.process, first)
        self.on_complete.assert_called_once_with(cancelled=True)

    def test_a_second_queued_start_replaces_the_first_and_says_so(self):
        # Two starts inside one stop: one run begins, the newer start's, and
        # the log names the start that was dropped for it.
        runner = br.BackupRunner(self.lines.append, MagicMock())
        runner._stop_pgid = 4242
        first, second = MagicMock(), MagicMock()
        runner.start(on_complete=first)
        self.assertNotIn("Replacing a queued start", " ".join(self.lines))
        runner.start(on_complete=second)
        self.assertIs(runner._pending_start, second)
        self.assertIn("INFO: Replacing a queued start that had not begun", self.lines)


class TestFinishProgress(unittest.TestCase):
    """_finish clears the status bar instead of leaving completion text."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    @patch("backup_runner.add_history_entry")
    def test_finish_clears_status_bar(self, _mock_add):
        runner = self._runner()
        runner.label = "Backup"
        runner._total_bytes_received = 0
        runner._session_start_time = time.time()
        runner.progress = MagicMock()
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            runner._finish(rc=0)
        runner.progress.assert_called_once_with(None, None)


class TestFinishResultReporting(unittest.TestCase):
    """_finish reports success/failure and hands the rc to on_complete."""

    def _runner(self):
        runner = br.BackupRunner(MagicMock(), MagicMock())
        runner.label = "Dataset action"
        runner._total_bytes_received = 0
        runner._session_start_time = time.time()
        runner._session_log_file = None
        return runner

    @patch("backup_runner.add_history_entry")
    def test_finish_logs_complete_on_rc_zero(self, _mock_add):
        runner = self._runner()
        with patch.object(runner, "_log") as mock_log:
            runner._finish(rc=0)
        mock_log.assert_any_call("INFO: Dataset action complete")

    @patch("backup_runner.add_history_entry")
    def test_finish_logs_failed_on_nonzero_rc(self, _mock_add):
        runner = self._runner()
        with patch.object(runner, "_log") as mock_log:
            runner._finish(rc=2)
        mock_log.assert_any_call("WARN: Dataset action failed (rc=2)")

    @patch("backup_runner.add_history_entry")
    def test_finish_passes_rc_to_on_complete(self, _mock_add):
        runner = self._runner()
        runner._on_complete = MagicMock()
        runner._finish(rc=2)
        runner._on_complete.assert_called_once_with(cancelled=False, rc=2)

    @patch("backup_runner.add_history_entry")
    def test_fatal_step_failure_reaches_on_complete_with_rc(self, _mock_add):
        runner = self._runner()
        runner.running = True
        runner.current_step = 0
        runner.steps = [BashStep([], "step1", is_rsync=False, fatal=True)]
        runner._on_complete = MagicMock()
        fake_process = MagicMock()
        fake_process.poll.return_value = 2
        fake_process.stdout.fileno.return_value = 3
        fake_process.stdout.closed = True
        fake_process.stderr.fileno.return_value = 4
        fake_process.stderr.closed = True
        runner.process = fake_process

        with patch.object(runner, "_log"):
            runner._check_process()

        runner._on_complete.assert_called_once_with(cancelled=False, rc=2)


class TestRunNotifications(unittest.TestCase):
    """_finish and cancel report outcomes through notify_run_finished."""

    def _runner(self, label="Backup"):
        runner = br.BackupRunner(MagicMock(), MagicMock())
        runner.label = label
        runner._total_bytes_received = 0
        runner._session_start_time = time.time()
        runner._session_log_file = None
        return runner

    @patch("backup_runner.add_history_entry")
    def test_finish_success_notifies(self, _mock_add):
        runner = self._runner()
        with patch("backup_runner.notify_run_finished") as mock_notify:
            runner._finish(rc=0)
        mock_notify.assert_called_once()
        kwargs = mock_notify.call_args.kwargs
        self.assertEqual(kwargs.get("result"), "success")
        self.assertEqual(kwargs.get("name"), "Backup")
        self.assertEqual(kwargs.get("run_type"), "backup")
        self.assertEqual(kwargs.get("rc"), 0)

    @patch("backup_runner.add_history_entry")
    def test_finish_failure_notifies_with_rc(self, _mock_add):
        runner = self._runner("Offsite backup")
        with patch("backup_runner.notify_run_finished") as mock_notify:
            runner._finish(rc=9)
        kwargs = mock_notify.call_args.kwargs
        self.assertEqual(kwargs.get("result"), "failed")
        self.assertEqual(kwargs.get("run_type"), "offsite")
        self.assertEqual(kwargs.get("rc"), 9)

    @patch("backup_runner.add_history_entry")
    def test_finish_prune_run_type_passed_through(self, _mock_add):
        runner = self._runner("Prune")
        with patch("backup_runner.notify_run_finished") as mock_notify:
            runner._finish(rc=0)
        self.assertEqual(mock_notify.call_args.kwargs.get("run_type"), "prune")

    @patch("backup_runner.add_history_entry")
    def test_cancel_notifies_cancelled_without_rc(self, _mock_add):
        runner = self._runner()
        with patch("backup_runner.notify_run_finished") as mock_notify:
            runner.cancel()
        mock_notify.assert_called_once()
        kwargs = mock_notify.call_args.kwargs
        self.assertEqual(kwargs.get("result"), "cancelled")
        self.assertIsNone(kwargs.get("rc"))


class TestHistoryEntry(unittest.TestCase):
    """History entries record the session log path."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    @patch("backup_runner.add_history_entry")
    def test_finish_includes_log_file(self, mock_add):
        runner = self._runner()
        runner.label = "Backup"
        runner._total_bytes_received = 0
        runner._session_start_time = time.time()
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            log_path = runner._session_log_file
            runner._finish(rc=0)
        mock_add.assert_called_once()
        entry = mock_add.call_args[0][0]
        self.assertEqual(entry.get("log_file"), log_path)

    @patch("backup_runner.add_history_entry")
    def test_finish_omits_log_file_when_unset(self, mock_add):
        runner = self._runner()
        runner.label = "Backup"
        runner._total_bytes_received = 0
        runner._session_start_time = time.time()
        runner._session_log_file = None
        runner._finish(rc=0)
        mock_add.assert_called_once()
        entry = mock_add.call_args[0][0]
        self.assertNotIn("log_file", entry)

    @patch("backup_runner.add_history_entry")
    def test_finish_names_entry_by_operation_detail(self, mock_add):
        runner = self._runner()
        runner.label = "Dataset action"
        runner.operation_detail = "Rewrite Data: tank/data"
        runner._total_bytes_received = 0
        runner._session_start_time = time.time()
        runner._session_log_file = None
        runner._finish(rc=0)
        entry = mock_add.call_args[0][0]
        self.assertEqual(entry["name"], "Rewrite Data: tank/data")
        self.assertEqual(entry["type"], "dataset")


class TestCancelledHistory(unittest.TestCase):
    """Both cancellation endings record the run as a cancelled history entry.

    The Dashboard Tasks list draws its finished rows from history, so a
    cancelled run that skips history vanishes from the list.
    """

    def _runner(self, label="Dataset action", detail=None):
        runner = br.BackupRunner(MagicMock(), MagicMock(), label=label)
        runner.operation_detail = detail
        runner.running = True
        runner.steps = [BashStep([], "step1", is_rsync=False, fatal=False)]
        runner._session_start_time = time.time()
        return runner

    def _exit_rc_nine(self, runner):
        fake_process = MagicMock()
        fake_process.poll.return_value = 9
        fake_process.stdout.fileno.return_value = 3
        fake_process.stdout.closed = True
        fake_process.stderr.fileno.return_value = 4
        fake_process.stderr.closed = True
        runner.process = fake_process
        runner._check_process()

    def test_cancel_records_cancelled_entry_with_log_file(self):
        runner = self._runner(detail="Rewrite Data: tank/data")
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            _patch_log_dirs(tmpdir),
            patch.object(br, "add_history_entry") as mock_add,
        ):
            runner.prepare_session_log()
            log_path = runner._session_log_file
            runner.cancel()
        mock_add.assert_called_once()
        entry = mock_add.call_args[0][0]
        self.assertEqual(entry["result"], "cancelled")
        self.assertEqual(entry["name"], "Rewrite Data: tank/data")
        self.assertEqual(entry["type"], "dataset")
        self.assertEqual(entry["log_file"], log_path)

    def test_cancel_names_entry_by_label_without_detail(self):
        runner = self._runner(label="Backup")
        with patch.object(br, "add_history_entry") as mock_add:
            runner.cancel()
        entry = mock_add.call_args[0][0]
        self.assertEqual(entry["name"], "Backup")
        self.assertEqual(entry["result"], "cancelled")

    def test_lock_wait_interrupt_records_no_history(self):
        runner = self._runner()
        runner._in_lock_wait = True
        fake_process = MagicMock()
        fake_process.poll.return_value = None
        runner.process = fake_process
        with patch.object(br, "add_history_entry") as mock_add:
            runner.cancel()
        mock_add.assert_not_called()
        self.assertTrue(runner.running)

    def test_rc_nine_records_cancelled_entry_trailer_and_notification(self):
        runner = self._runner(detail="Rewrite Data: tank/data")
        on_complete = MagicMock()
        runner._on_complete = on_complete
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            _patch_log_dirs(tmpdir),
            patch.object(br, "add_history_entry") as mock_add,
            patch.object(br, "notify_run_finished") as mock_notify,
        ):
            runner.prepare_session_log()
            log_path = runner._session_log_file
            self._exit_rc_nine(runner)
            with open(log_path) as fh:
                content = fh.read()
        mock_add.assert_called_once()
        entry = mock_add.call_args[0][0]
        self.assertEqual(entry["result"], "cancelled")
        self.assertEqual(entry["name"], "Rewrite Data: tank/data")
        self.assertEqual(entry["log_file"], log_path)
        self.assertIn("# END: cancelled", content)
        self.assertNotIn("# END: rc=9", content)
        mock_notify.assert_called_once()
        self.assertEqual(mock_notify.call_args.kwargs.get("result"), "cancelled")
        self.assertIsNone(mock_notify.call_args.kwargs.get("rc"))
        on_complete.assert_called_once_with(cancelled=True)
        self.assertFalse(runner.running)


class TestSessionTrailer(unittest.TestCase):
    """Trailer lines are written to the session log file."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def test_trailer_includes_bytes(self):
        runner = self._runner()
        with temp_config_dir():
            runner.prepare_session_log()
            runner._session_start_time = time.time()
            runner._write_session_trailer(rc=0, bytes_transferred=1234)
            with open(runner._session_log_file) as fh:
                content = fh.read()
        self.assertIn("# END: rc=0", content)
        self.assertIn("bytes=1234", content)

    def test_trailer_omits_bytes_when_zero(self):
        runner = self._runner()
        with temp_config_dir():
            runner.prepare_session_log()
            runner._session_start_time = time.time()
            runner._write_session_trailer(rc=0, bytes_transferred=0)
            with open(runner._session_log_file) as fh:
                content = fh.read()
        self.assertIn("# END: rc=0", content)
        self.assertNotIn("bytes=", content)

    def test_trailer_persists_done_to_log_index(self):
        runner = self._runner()
        with temp_config_dir():
            runner.prepare_session_log()
            runner._session_start_time = time.time()
            runner._write_session_trailer(rc=0, bytes_transferred=1234)

            import log_index as li

            index = li.LogIndex.load()
            entry = index.get(runner._session_log_file)

        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "Done")
        self.assertEqual(entry["bytes_transferred"], 1234)
        self.assertIsNotNone(entry["duration"])

    def test_trailer_persists_failed_to_log_index(self):
        runner = self._runner()
        with temp_config_dir():
            runner.prepare_session_log()
            runner._session_start_time = time.time()
            runner._write_session_trailer(rc=1)

            import log_index as li

            index = li.LogIndex.load()
            entry = index.get(runner._session_log_file)

        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "Failed")

    def test_trailer_persists_cancelled_to_log_index(self):
        runner = self._runner()
        with temp_config_dir():
            runner.prepare_session_log()
            runner._session_start_time = time.time()
            runner._write_session_trailer(rc=None, cancelled=True)

            import log_index as li

            index = li.LogIndex.load()
            entry = index.get(runner._session_log_file)

        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "Cancelled")


class TestSessionLogReuse(unittest.TestCase):
    """Each run must get its own session log file."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    @patch("backup_runner.add_history_entry")
    @patch("session_log.datetime")
    def test_finish_resets_session_log_file(self, mock_datetime, _mock_add):
        from datetime import datetime as _datetime

        call_times = [
            _datetime(2026, 6, 27, 22, 22, 41),
            _datetime(2026, 6, 27, 22, 26, 35),
        ]
        mock_datetime.now.side_effect = call_times

        runner = self._runner()
        runner.label = "Prune"
        runner._total_bytes_received = 0
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            first_path = runner._session_log_file
            runner._session_start_time = time.time()
            runner._finish(rc=0)

            # After _finish the runner should be ready for a new run.
            self.assertIsNone(runner._session_log_file)
            self.assertIsNone(runner._session_start_time)

            runner.prepare_session_log()
            second_path = runner._session_log_file

            self.assertIsNotNone(first_path)
            self.assertIsNotNone(second_path)
            self.assertNotEqual(first_path, second_path)

            # The first run's file has its END trailer; the second file
            # was created fresh and has not been finished yet.
            with open(first_path, "r", encoding="utf-8") as fh:
                first_content = fh.read()
            with open(second_path, "r", encoding="utf-8") as fh:
                second_content = fh.read()
            self.assertEqual(first_content.count("# END:"), 1)
            self.assertEqual(second_content.count("# END:"), 0)

    @patch("session_log.datetime")
    def test_cancel_clears_session_log_file(self, mock_datetime):
        from datetime import datetime as _datetime

        mock_datetime.now.side_effect = [
            _datetime(2026, 6, 27, 22, 30, 0),
            _datetime(2026, 6, 27, 22, 30, 0),
            _datetime(2026, 6, 27, 22, 31, 0),
        ]

        runner = self._runner()
        runner.label = "Backup"
        runner.running = True
        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            first_path = runner._session_log_file
            runner.cancel()

            self.assertIsNone(runner._session_log_file)
            self.assertIsNone(runner._session_start_time)

            runner.running = True
            runner.prepare_session_log()
            second_path = runner._session_log_file

            self.assertIsNotNone(second_path)
            self.assertNotEqual(first_path, second_path)


class TestSessionLogSizeCap(unittest.TestCase):
    """_maybe_truncate_session_log caps the shared log and resets the index."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def test_noop_when_no_session_log(self):
        runner = self._runner()
        with patch("session_log.truncate_session_log") as mock_truncate:
            runner._maybe_truncate_session_log()
        mock_truncate.assert_not_called()

    def test_truncate_and_index_reset(self):
        runner = self._runner()
        with tempfile.TemporaryDirectory() as tmpdir:
            with _patch_log_dirs(tmpdir):
                runner.prepare_session_log()
                path = runner._session_log_file
                # Seed the index with an entry for this log.
                index = li.LogIndex.load()
                index.update(path)
                index.save()

                with patch("session_log.truncate_session_log", return_value=True) as mock_truncate:
                    runner._maybe_truncate_session_log()

                mock_truncate.assert_called_once_with(path)
                index2 = li.LogIndex.load()
                self.assertIsNone(index2.get(path))


class TestStepCallbacks(unittest.TestCase):
    """pre_callback / post_callback hooks run around each step."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def test_pre_called_and_post_skipped_when_spawn_fails(self):
        # A step that never launched is a failed step, not a skipped one:
        # pre_callback ran, post_callback must not (it assumes the step's
        # work happened), and the run finishes rc=1 instead of continuing.
        runner = self._runner()
        runner.running = True
        pre = MagicMock()
        post = MagicMock()
        runner.steps = [BashStep([], "step", pre_callback=pre, post_callback=post)]
        with (
            patch.object(runner, "_spawn_process", return_value=False),
            patch.object(runner, "_finish") as finish,
        ):
            runner._run_next_step()
        pre.assert_called_once_with()
        post.assert_not_called()
        finish.assert_called_once_with(rc=1)

    def test_post_callback_called_on_cancel(self):
        runner = self._runner()
        runner.running = True
        post = MagicMock()
        runner.steps = [BashStep([], "step", post_callback=post)]
        runner.current_step = 0
        runner.process = MagicMock()
        runner.process.pid = reaped_pid()
        runner.process.poll.return_value = None
        # The step at current_step launched and is still running.
        runner._step_started = True
        runner.cancel()
        post.assert_called_once_with()

    def test_post_callback_not_called_for_finally_step(self):
        runner = self._runner()
        runner.running = True
        post = MagicMock()
        runner._finally_step = BashStep([], "finally", post_callback=post)
        runner.current_step = 0
        runner.process = MagicMock()
        runner.process.pid = reaped_pid()
        runner.process.poll.return_value = None
        runner._is_finally = True
        runner.cancel()
        post.assert_not_called()

    def test_post_callback_skipped_when_cancel_lands_between_steps(self):
        # The idle moment after one step ended and before the next launched.
        # The next step's work never began, so its post-step callback, which
        # undoes that work's side effects, has nothing to undo.
        runner = self._runner()
        runner.running = True
        first_post, second_post = MagicMock(), MagicMock()
        runner.steps = [
            BashStep([], "first", post_callback=first_post),
            BashStep([], "second", post_callback=second_post),
        ]
        runner.current_step = 1
        runner.process = MagicMock()
        runner.process.poll.return_value = 0
        runner.cancel()
        second_post.assert_not_called()
        first_post.assert_not_called()

    def test_cancel_of_a_groupless_step_does_not_wait_for_its_output(self):
        # A process that leads no group is only sent SIGTERM; it may ignore
        # it, and nothing then reads its pipes to the end on this thread.
        runner = self._runner()
        runner.running = True
        runner.process = MagicMock()
        runner.process.pid = reaped_pid()
        runner.process.poll.return_value = None
        with patch.object(runner, "_drain_remaining") as drain:
            runner.cancel()
        runner.process.terminate.assert_called_once_with()
        drain.assert_not_called()


class TestStdoutStderrMerging(unittest.TestCase):
    """Non-rsync steps merge stdout into stderr to preserve line ordering."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    @patch("backup_runner.os.close")
    @patch("backup_runner.pty.openpty")
    @patch("backup_runner.termios.tcgetattr")
    @patch("backup_runner.termios.tcsetattr")
    @patch("backup_runner.os.set_blocking")
    @patch("backup_runner.GLib.io_add_watch")
    @patch("backup_runner.GLib.timeout_add")
    @patch("backup_runner.subprocess.Popen")
    def test_non_rsync_merges_stderr_into_stdout(
        self,
        mock_popen,
        _mock_timeout,
        mock_io_add_watch,
        _mock_set_blocking,
        _mock_tcsetattr,
        _mock_tcgetattr,
        _mock_openpty,
        _mock_close,
    ):
        fake_process = MagicMock()
        fake_process.stdout.fileno.return_value = 3
        fake_process.stderr = None
        mock_popen.return_value = fake_process
        fake_master_fd = 5
        fake_slave_fd = 6
        _mock_openpty.return_value = (fake_master_fd, fake_slave_fd)

        runner = self._runner()
        runner.steps = [BashStep(["zfs-send-receive"], "zfs step", is_rsync=False)]
        runner.current_step = 0

        result = runner._spawn_process("zfs step", ["zfs-send-receive"], is_rsync=False)

        self.assertTrue(result)
        mock_popen.assert_called_once()
        _, kwargs = mock_popen.call_args
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
        mock_io_add_watch.assert_called_once()
        args = mock_io_add_watch.call_args[0]
        self.assertEqual(args[0], 3)
        self.assertEqual(args[3], runner._on_stderr)

    @patch("backup_runner.os.close")
    @patch("backup_runner.pty.openpty")
    @patch("backup_runner.termios.tcgetattr")
    @patch("backup_runner.termios.tcsetattr")
    @patch("backup_runner.os.set_blocking")
    @patch("backup_runner.GLib.io_add_watch")
    @patch("backup_runner.GLib.timeout_add")
    @patch("backup_runner.subprocess.Popen")
    def test_rsync_keeps_separate_stdout_and_stderr(
        self,
        mock_popen,
        _mock_timeout,
        mock_io_add_watch,
        _mock_set_blocking,
        _mock_tcsetattr,
        _mock_tcgetattr,
        _mock_openpty,
        _mock_close,
    ):
        fake_process = MagicMock()
        fake_process.stdout.fileno.return_value = 3
        fake_process.stderr.fileno.return_value = 4
        mock_popen.return_value = fake_process
        fake_master_fd = 5
        fake_slave_fd = 6
        _mock_openpty.return_value = (fake_master_fd, fake_slave_fd)

        runner = self._runner()
        runner.steps = [BashStep(["rsync"], "rsync step", is_rsync=True)]
        runner.current_step = 0
        # The spawn opens the real rsync log handle; release its shared lock
        # whatever this test concludes, or the worker keeps it for good.
        self.addCleanup(br._close_rsync_log_handle, runner)

        result = runner._spawn_process("rsync step", ["rsync"], is_rsync=True)

        self.assertTrue(result)
        _, kwargs = mock_popen.call_args
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.PIPE)
        self.assertEqual(mock_io_add_watch.call_count, 2)

    def test_merged_output_preserves_input_order(self):
        """Regression: lines from the merged stream keep their original order."""
        runner = self._runner()
        runner._total_bytes_received = 0
        with patch(
            "os.read",
            return_value=b"separator\nINFO: Processing ds.\nreceived 1GiB stream in 1.00 seconds\n",
        ):
            runner._on_stderr(0, br.GLib.IOCondition.IN)
        self.assertEqual(runner._total_bytes_received, 1024**3)


class TestLineReassembly(unittest.TestCase):
    """Output lines split across 8 KiB reads are logged whole, exactly once.

    Regression: a stewie Rewrite Data session log held dozens of path
    fragments — each read was split into lines on its own, so a line
    crossing a read boundary became two broken lines.
    """

    def _runner(self):
        runner = br.BackupRunner(MagicMock(), MagicMock(), progress_func=MagicMock())
        runner.steps = [BashStep([], "step", is_rsync=False, fatal=False)]
        return runner

    def _feed(self, callback, chunks, fd=0):
        reads = iter(chunks)
        with patch("os.read", side_effect=lambda _fd, _size: next(reads)):
            for _ in chunks:
                callback(fd, br.GLib.IOCondition.IN)

    def _logged(self, runner):
        return [c.args[0] for c in runner.log.call_args_list]

    def test_merged_stream_line_split_across_reads(self):
        runner = self._runner()
        self._feed(runner._on_stderr, [b"INFO: first\n/pool/da", b"ta/file1\nINFO: last\n"])
        self.assertEqual(self._logged(runner), ["INFO: first", "/pool/data/file1", "INFO: last"])

    def test_stdout_line_split_across_reads(self):
        runner = self._runner()
        self._feed(runner._on_stdout, [b"alpha\nbe", b"ta\n"])
        self.assertEqual(self._logged(runner), ["alpha", "beta"])

    def test_rsync_stderr_line_split_across_reads(self):
        runner = self._runner()
        runner._current_desc = "pull"
        self._feed(runner._on_rsync_stderr, [b"rsync: link_stat fai", b"led\n"])
        self.assertEqual(self._logged(runner), ["pull: rsync: link_stat failed"])
        self.assertEqual(runner._current_rsync_stderr, ["rsync: link_stat failed"])

    def test_multibyte_character_split_across_reads(self):
        runner = self._runner()
        self._feed(runner._on_stderr, [b"caf\xc3", b"\xa9\n"])
        self.assertEqual(self._logged(runner), ["café"])

    def test_marker_split_across_reads_is_intercepted(self):
        runner = self._runner()
        with patch.object(runner, "_emit_input_event") as emit:
            self._feed(runner._on_stderr, [b"ZFSU-INPUT-REQ|inp-1|Proc", b"eed? (y/N): \n"])
        emit.assert_called_once_with("req", "inp-1", "Proceed? (y/N):")
        runner.log.assert_not_called()

    def test_unterminated_fragment_waits_then_tick_flushes_it(self):
        runner = self._runner()
        clock = [100.0]
        with patch.object(br.time, "monotonic", side_effect=lambda: clock[0]):
            self._feed(runner._on_stderr, [b"Continue? [y/N] "])
            runner.log.assert_not_called()
            # A fragment younger than the flush age stays buffered...
            runner._flush_partial_lines(br._PARTIAL_LINE_FLUSH_SECONDS)
            runner.log.assert_not_called()
            # ...and is shown as-is once the writer has paused long enough.
            clock[0] += br._PARTIAL_LINE_FLUSH_SECONDS
            runner._flush_partial_lines(br._PARTIAL_LINE_FLUSH_SECONDS)
        self.assertEqual(self._logged(runner), ["Continue? [y/N]"])

    def test_check_process_tick_flushes_paused_fragment(self):
        runner = self._runner()
        runner.running = True
        runner.process = MagicMock()
        runner.process.poll.return_value = None
        with patch.object(runner, "_flush_partial_lines") as flush:
            self.assertTrue(runner._check_process())
        flush.assert_called_once_with(br._PARTIAL_LINE_FLUSH_SECONDS)

    def test_pv_carriage_return_updates_still_drive_progress(self):
        runner = self._runner()
        pv = b" 100MiB 0:00:05 [20MiB/s] [====>] 50%"
        self._feed(runner._on_stderr, [b"\r" + pv + b"\r" + pv.replace(b"50%", b"60%")])
        # The completed update drives progress at once and is not logged.
        runner.progress.assert_called()
        self.assertIn("50%", runner.progress.call_args.args[1])
        runner.log.assert_not_called()
        # The newest, still-unterminated update arrives with the tick flush.
        runner._flush_partial_lines(0)
        self.assertIn("60%", runner.progress.call_args.args[1])
        runner.log.assert_not_called()

    def test_exit_drain_flushes_buffered_remainder_once(self):
        runner = self._runner()
        fake_process = MagicMock()
        fake_process.stdout.fileno.return_value = 0
        fake_process.stdout.closed = False
        fake_process.stderr = None
        runner.process = fake_process
        self._feed(runner._on_stderr, [b"INFO: done\ntail without newl"])
        drain_reads = iter([b"ine", b""])
        with patch("os.read", side_effect=lambda _fd, _size: next(drain_reads)):
            runner._drain_remaining()
        self.assertEqual(self._logged(runner), ["INFO: done", "tail without newline"])

    def test_cancel_flushes_buffered_fragment(self):
        runner = self._runner()
        runner.running = True
        self._feed(runner._on_stderr, [b"partial before cancel"])
        with patch.object(br, "add_history_entry"):
            runner.cancel()
        self.assertIn("partial before cancel", self._logged(runner))


class TestLockWaitStartedTimestamp(unittest.TestCase):
    """_lock_wait_started tracks when the current lock wait began.

    The Dashboard's merged Tasks list renders it as "Waiting since <time>".
    """

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def test_initially_none(self):
        runner = self._runner()
        self.assertFalse(runner._in_lock_wait)
        self.assertIsNone(runner._lock_wait_started)

    def test_start_resets_wait_state(self):
        runner = self._runner()
        runner._session_log_file = "/tmp/test-session.log"
        runner._session_log_prev = object()
        runner._in_lock_wait = True
        runner._lock_wait_started = 123.0
        with (
            patch.object(runner, "_log"),
            patch.object(runner, "_update_progress"),
            patch.object(runner, "_run_next_step"),
            patch("backup_runner._truncate_rsync_log"),
        ):
            runner.start()
        self.assertFalse(runner._in_lock_wait)
        self.assertIsNone(runner._lock_wait_started)

    def test_stderr_wait_line_sets_wait_started(self):
        runner = self._runner()
        before = time.time()
        with patch("os.read", return_value=b"WAIT: Waiting for lock on tank/data\n"):
            runner._on_stderr(0, br.GLib.IOCondition.IN)
        self.assertTrue(runner._in_lock_wait)
        self.assertIsNotNone(runner._lock_wait_started)
        self.assertGreaterEqual(runner._lock_wait_started, before)

    def test_stderr_lock_available_clears_wait_started(self):
        runner = self._runner()
        runner._in_lock_wait = True
        runner._lock_wait_started = 123.0
        with patch("os.read", return_value=b"INFO: Lock is now available\n"):
            runner._on_stderr(0, br.GLib.IOCondition.IN)
        self.assertFalse(runner._in_lock_wait)
        self.assertIsNone(runner._lock_wait_started)

    def test_stdout_wait_line_sets_wait_started(self):
        runner = self._runner()
        before = time.time()
        with patch("os.read", return_value=b"WAIT: Waiting for lock\n"):
            runner._on_stdout(0, br.GLib.IOCondition.IN)
        self.assertTrue(runner._in_lock_wait)
        self.assertGreaterEqual(runner._lock_wait_started, before)


class TestRsyncLogDailyRotation(unittest.TestCase):
    """_truncate_rsync_log rotates the rsync log once per day."""

    def _patch_rsync_log(self, tmpdir):
        # The lock goes into the test's own directory too: the worker's real
        # lock file is shared with every runner the worker has spawned.
        log_dir = os.path.join(tmpdir, "rsync-logs")
        log_file = os.path.join(log_dir, "rsync-backup.log")
        lock_path = os.path.join(tmpdir, "rsync-log.lock")
        return (
            patch("backup_runner.RSYNC_LOG_DIR", log_dir),
            patch("backup_runner.RSYNC_LOG_FILE", log_file),
            patch("backup_runner.RSYNC_LOG_LOCK_PATH", lock_path),
        )

    def _write_yesterday_log(self):
        os.makedirs(br.RSYNC_LOG_DIR, exist_ok=True)
        with open(br.RSYNC_LOG_FILE, "w") as fh:
            fh.write("yesterday\n")
        yesterday = time.time() - 24 * 3600
        os.utime(br.RSYNC_LOG_FILE, (yesterday, yesterday))

    def test_gives_up_when_lock_stays_held(self):
        # A handle left open holds the shared lock forever; the truncate must
        # not wait forever with it — the backup starts instead, and the WARN
        # names the lock on this host.
        import fcntl

        with tempfile.TemporaryDirectory() as tmpdir:
            dir_patch, file_patch, lock_patch = self._patch_rsync_log(tmpdir)
            with dir_patch, file_patch, lock_patch:
                self._write_yesterday_log()
                lock_fd = os.open(br.RSYNC_LOG_LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o644)
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_SH)
                    with patch("backup_runner.log_msg") as mock_log_msg:
                        started = time.monotonic()
                        br._truncate_rsync_log()
                        elapsed = time.monotonic() - started
                finally:
                    os.close(lock_fd)

                self.assertLess(elapsed, br.RSYNC_LOG_LOCK_WAIT_SECONDS + 5)
                with open(br.RSYNC_LOG_FILE, "r") as fh:
                    self.assertEqual(fh.read(), "yesterday\n")
                warning = " ".join(str(call.args[0]) for call in mock_log_msg.call_args_list)
                self.assertIn("WARN", warning)
                self.assertIn(br.RSYNC_LOG_LOCK_PATH, warning)
                self.assertIn(br.get_log_hostname(), warning)

    def test_noop_when_file_mtime_is_today(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            dir_patch, file_patch, lock_patch = self._patch_rsync_log(tmpdir)
            with dir_patch, file_patch, lock_patch:
                os.makedirs(br.RSYNC_LOG_DIR, exist_ok=True)
                with open(br.RSYNC_LOG_FILE, "w") as fh:
                    fh.write("earlier-today\n")
                now = time.time()
                os.utime(br.RSYNC_LOG_FILE, (now, now))

                br._truncate_rsync_log()

                with open(br.RSYNC_LOG_FILE, "r") as fh:
                    self.assertEqual(fh.read(), "earlier-today\n")

    def test_truncates_when_file_mtime_is_yesterday(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            dir_patch, file_patch, lock_patch = self._patch_rsync_log(tmpdir)
            with dir_patch, file_patch, lock_patch:
                self._write_yesterday_log()

                br._truncate_rsync_log()

                self.assertEqual(os.path.getsize(br.RSYNC_LOG_FILE), 0)

    def test_noop_when_file_missing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            dir_patch, file_patch, lock_patch = self._patch_rsync_log(tmpdir)
            with dir_patch, file_patch, lock_patch:
                br._truncate_rsync_log()

                self.assertTrue(os.path.isdir(br.RSYNC_LOG_DIR))
                self.assertFalse(os.path.exists(br.RSYNC_LOG_FILE))

    def test_truncate_waits_for_live_appender(self):
        # The daily truncate takes the exclusive lock; a live appender
        # holding the shared lock must hold the truncate off — the
        # midnight-boundary race the file lock exists to close.
        import fcntl
        import threading

        with tempfile.TemporaryDirectory() as tmpdir:
            dir_patch, file_patch, lock_patch = self._patch_rsync_log(tmpdir)
            with dir_patch, file_patch, lock_patch:
                self._write_yesterday_log()
                lock_fd = os.open(br.RSYNC_LOG_LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o644)
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_SH)
                    worker = threading.Thread(target=br._truncate_rsync_log)
                    worker.start()
                    worker.join(0.5)
                    self.assertTrue(
                        worker.is_alive(), "truncate finished while an appender held the lock"
                    )
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    worker.join(5)
                    self.assertFalse(worker.is_alive())
                    self.assertEqual(os.path.getsize(br.RSYNC_LOG_FILE), 0)
                finally:
                    os.close(lock_fd)
                    if worker.is_alive():
                        worker.join(5)


class TestSourceCleanup(unittest.TestCase):
    """Non-rsync source IDs are cleared correctly to avoid GLib warnings."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def test_on_stderr_hup_clears_stdout_source(self):
        """When the merged stdout stream ends, _stdout_source is cleared."""
        runner = self._runner()
        runner._stdout_source = 12345
        runner._stderr_source = None
        with patch("os.read", side_effect=OSError):
            result = runner._on_stderr(0, br.GLib.IOCondition.HUP)
        self.assertFalse(result)
        self.assertIsNone(runner._stdout_source)

    def test_cleanup_io_skips_already_removed_sources(self):
        """Defensive: _cleanup_io does not warn when a source is already gone."""
        runner = self._runner()
        runner._stdout_source = 111
        runner._stderr_source = 222
        runner.process = MagicMock()
        runner.process.stdout = MagicMock()
        runner.process.stderr = MagicMock()

        ctx = MagicMock()
        ctx.find_source_by_id.side_effect = lambda sid: None if sid == 111 else MagicMock()

        with (
            patch.object(br.GLib, "MainContext") as mock_mc,
            patch.object(br.GLib, "source_remove") as mock_remove,
        ):
            mock_mc.default.return_value = ctx
            runner._cleanup_io()

        mock_remove.assert_called_once_with(222)
        self.assertIsNone(runner._stdout_source)
        self.assertIsNone(runner._stderr_source)

    def test_cleanup_io_uses_real_glib_api(self):
        """Regression: _cleanup_io uses GLib.MainContext.default(), not get_default()."""
        runner = self._runner()
        runner._stdout_source = None
        runner._stderr_source = None
        runner.process = MagicMock()
        runner.process.stdout = MagicMock()
        runner.process.stderr = MagicMock()

        # This must not raise AttributeError, and the step's pipes close.
        runner._cleanup_io()
        runner.process.stdout.close.assert_called_once_with()
        runner.process.stderr.close.assert_called_once_with()


class TestRunnerRobustness(unittest.TestCase):
    """BackupRunner recovers from unexpected internal errors."""

    def _runner(self):
        return br.BackupRunner(MagicMock(), MagicMock())

    def _fake_process(self, rc=0):
        fake = MagicMock()
        fake.poll.return_value = rc
        fake.stdout.fileno.return_value = 3
        fake.stdout.closed = True
        fake.stderr.fileno.return_value = 4
        fake.stderr.closed = True
        return fake

    def test_check_process_returns_false_when_not_running(self):
        """_check_process returns False immediately if the runner is stopped."""
        runner = self._runner()
        runner.running = False
        runner.process = self._fake_process(rc=0)

        result = runner._check_process()

        self.assertFalse(result)
        runner.process.poll.assert_not_called()

    @patch("backup_runner.add_history_entry")
    def test_check_process_exception_finishes_runner(self, _mock_add):
        """If _check_process raises, the runner still calls _finish."""
        runner = self._runner()
        runner.running = True
        runner.current_step = 0
        runner.steps = [BashStep([], "step1", is_rsync=False, fatal=False)]
        runner._session_start_time = time.time()
        runner.process = self._fake_process(rc=0)
        runner.process.poll.side_effect = RuntimeError("poll exploded")

        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            runner._check_process()

        self.assertFalse(runner.running)

    @patch("backup_runner.add_history_entry")
    def test_run_next_step_exception_finishes_runner(self, _mock_add):
        """If _run_next_step raises, the runner still calls _finish."""
        runner = self._runner()
        runner.running = True
        runner.current_step = 0
        runner.steps = [BashStep([], "step1", is_rsync=False, fatal=False)]
        runner._session_start_time = time.time()

        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            with patch.object(runner, "_spawn_process", side_effect=RuntimeError("spawn exploded")):
                runner._run_next_step()

        self.assertFalse(runner.running)

    @patch("backup_runner.restore_session_log")
    @patch("backup_runner.add_history_entry")
    def test_finish_recovers_from_cleanup_exceptions(self, mock_add, _mock_restore):
        """If cleanup steps in _finish raise, the runner still completes."""
        runner = self._runner()
        runner.label = "Backup"
        runner._session_start_time = time.time()
        runner._total_bytes_received = 1234
        runner._on_complete = MagicMock(side_effect=RuntimeError("complete exploded"))
        runner.set_stdin_enabled = MagicMock(side_effect=RuntimeError("stdin exploded"))
        runner.progress = MagicMock(side_effect=RuntimeError("progress exploded"))
        runner._write_session_trailer = MagicMock(side_effect=RuntimeError("trailer exploded"))
        mock_add.side_effect = RuntimeError("history exploded")

        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            runner._finish(rc=0)

        self.assertFalse(runner.running)
        self.assertIsNone(runner._session_log_file)
        self.assertIsNone(runner._session_log_prev)

    @patch("backup_runner.add_history_entry")
    def test_successful_step_advances_to_next_step(self, _mock_add):
        """When step 0 exits 0, the runner schedules step 1."""
        runner = self._runner()
        runner.running = True
        runner.current_step = 0
        runner.steps = [
            BashStep([], "step1", is_rsync=False, fatal=False),
            BashStep([], "step2", is_rsync=False, fatal=False),
        ]
        runner._session_start_time = time.time()
        runner.process = self._fake_process(rc=0)

        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            with patch.object(br.GLib, "idle_add") as mock_idle:
                runner._check_process()
                mock_idle.assert_called_once_with(runner._run_next_step)

        self.assertEqual(runner.current_step, 1)


class TestLogAttribution(unittest.TestCase):
    """Runner messages carry the issuer's file:line, not the wrapper's."""

    def test_issuer_log_location_skips_wrapper_frames(self):
        here = sys._getframe().f_lineno
        caller_file, caller_line = br._issuer_log_location()
        self.assertEqual(os.path.basename(caller_file), "test_backup_runner.py")
        self.assertEqual(caller_line, here + 1)

    def test_runner_log_resolves_issuer_when_not_forwarded(self):
        runner = br.BackupRunner(MagicMock(), MagicMock())
        here = sys._getframe().f_lineno
        with patch.object(br, "log_msg") as mock_log:
            runner._log("WARN: Step exited with rc=2")
        kwargs = mock_log.call_args.kwargs
        self.assertEqual(os.path.basename(kwargs["caller_file"]), "test_backup_runner.py")
        self.assertEqual(kwargs["caller_line"], here + 2)

    def test_runner_log_explicit_caller_wins(self):
        runner = br.BackupRunner(MagicMock(), MagicMock())
        with patch.object(br, "log_msg") as mock_log:
            runner._runner_log("FATAL: x", caller_file="/some/where.py", caller_line=99)
        kwargs = mock_log.call_args.kwargs
        self.assertEqual(kwargs["caller_file"], "/some/where.py")
        self.assertEqual(kwargs["caller_line"], 99)


class TestRsyncFailureLoggingInBackupRunner(unittest.TestCase):
    """BackupRunner writes rsync failure diagnoses into the session log."""

    def test_check_process_logs_rsync_diagnosis(self):
        """A failed rsync step writes the diagnosis into the session log."""
        runner = br.BackupRunner(MagicMock(), MagicMock())
        runner.label = "Backup"
        runner.running = True
        runner.current_step = 0
        runner._session_start_time = time.time()
        runner.steps = [BashStep([], "rsync pull", is_rsync=True, fatal=False)]
        runner._current_rsync_stderr = [
            "ssh: connect to host tweety port 22: Connection refused",
        ]
        runner._on_complete = MagicMock()
        fake_process = MagicMock()
        fake_process.poll.return_value = 255
        fake_process.stdout.fileno.return_value = 3
        fake_process.stdout.closed = True
        fake_process.stderr.fileno.return_value = 4
        fake_process.stderr.closed = True
        runner.process = fake_process

        with tempfile.TemporaryDirectory() as tmpdir, _patch_log_dirs(tmpdir):
            runner.prepare_session_log()
            log_path = runner._session_log_file
            runner._check_process()
            with open(log_path) as fh:
                content = fh.read()

        self.assertIn("connection refused", content.lower())
        self.assertIn("failed:", content.lower())


class TestInputHoldProtocol(unittest.TestCase):
    """ZFSU-INPUT-* markers become GUI events, never display or log lines."""

    def _make_runner(self):
        events = []
        runner = br.BackupRunner(
            MagicMock(),
            MagicMock(),
            input_event_func=lambda r, e, u, t: events.append((e, u, t)),
        )
        return runner, events

    def _feed(self, runner, data):
        with patch("os.read", return_value=data):
            runner._on_stderr(0, br.GLib.IOCondition.IN)

    def test_req_marker_becomes_event_not_log_line(self):
        runner, events = self._make_runner()
        with patch("session_log.write_raw_line") as mock_raw:
            self._feed(runner, b"ZFSU-INPUT-REQ|inp-1-2-3|Proceed? (y/N): \n")
        self.assertEqual(events, [("req", "inp-1-2-3", "Proceed? (y/N):")])
        runner.log.assert_not_called()
        mock_raw.assert_not_called()

    def test_ack_marker_becomes_event_not_log_line(self):
        runner, events = self._make_runner()
        with patch("session_log.write_raw_line") as mock_raw:
            self._feed(runner, b"ZFSU-INPUT-ACK|inp-1-2-3\n")
        self.assertEqual(events, [("ack", "inp-1-2-3", None)])
        runner.log.assert_not_called()
        mock_raw.assert_not_called()

    def test_marker_and_line_in_one_chunk(self):
        runner, events = self._make_runner()
        with patch("session_log.write_raw_line"):
            self._feed(
                runner,
                b"INFO: before\nZFSU-INPUT-REQ|u1|Go?\nINFO: after\n",
            )
        self.assertEqual(events, [("req", "u1", "Go?")])
        logged = [call.args[0] for call in runner.log.call_args_list]
        self.assertEqual(logged, ["INFO: before", "INFO: after"])

    def test_plain_lines_produce_no_events(self):
        runner, events = self._make_runner()
        with patch("session_log.write_raw_line"):
            self._feed(runner, b"INFO: ordinary line\n")
        self.assertEqual(events, [])
        runner.log.assert_called_once_with("INFO: ordinary line")

    def test_finish_emits_clear(self):
        runner, events = self._make_runner()
        with patch("backup_runner.log_msg"):
            runner._finish(rc=0)
        self.assertIn(("clear", None, None), events)

    def test_step_exit_emits_clear_after_drain(self):
        runner, events = self._make_runner()
        runner.running = True
        runner.steps = [BashStep(["true"], "step", is_rsync=False, fatal=False)]
        runner.current_step = 0
        fake_process = MagicMock()
        fake_process.poll.return_value = 0
        fake_process.stdout.fileno.return_value = 3
        fake_process.stdout.closed = True
        fake_process.stderr.fileno.return_value = 4
        fake_process.stderr.closed = True
        runner.process = fake_process
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            _patch_log_dirs(tmpdir),
            patch("backup_runner.GLib.idle_add"),
        ):
            runner.prepare_session_log()
            runner._check_process()
        self.assertIn(("clear", None, None), events)

    def test_cancel_emits_clear(self):
        runner, events = self._make_runner()
        runner.steps = [BashStep(["true"], "step", is_rsync=False, fatal=False)]
        runner.current_step = 0
        runner.process = None
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            _patch_log_dirs(tmpdir),
            patch("backup_runner.log_msg"),
        ):
            runner.prepare_session_log()
            runner.cancel()
        self.assertIn(("clear", None, None), events)

    def test_step_active_reflects_live_process(self):
        runner, _ = self._make_runner()
        self.assertFalse(runner.step_active)
        runner.running = True
        self.assertFalse(runner.step_active)  # no process yet
        fake_process = MagicMock()
        fake_process.poll.return_value = None
        runner.process = fake_process
        self.assertTrue(runner.step_active)
        fake_process.poll.return_value = 0
        self.assertFalse(runner.step_active)
        runner.running = False
        self.assertFalse(runner.step_active)

    def test_spawn_arms_protocol_and_pythonpath(self):
        runner, _ = self._make_runner()
        runner.steps = [BashStep(["true"], "step", is_rsync=False, fatal=False)]
        captured = {}

        def fake_popen(_cmd, **kwargs):
            captured.update(kwargs)
            fake = MagicMock()
            fake.stdout.fileno.return_value = 3
            fake.stderr.fileno.return_value = 4
            return fake

        with (
            patch("backup_runner.pty.openpty", return_value=(10, 11)),
            patch("backup_runner.termios.tcgetattr", return_value=[0, 1, 2, 0]),
            patch("backup_runner.termios.tcsetattr"),
            patch("backup_runner.subprocess.Popen", side_effect=fake_popen),
            patch("backup_runner.os.close"),
            patch("backup_runner.os.set_blocking"),
        ):
            self.assertTrue(runner._spawn_process("desc", ["true"], is_rsync=False))
        child_env = captured["env"]
        self.assertEqual(child_env["ZFSUTILITIES_INPUT_HOLD"], "Y")
        self.assertIn(
            os.path.realpath(os.path.join(os.path.dirname(br.__file__))),
            [os.path.realpath(p) for p in child_env["PYTHONPATH"].split(os.pathsep)],
        )

    def _spawn_env(self, runner):
        """Run one trivial non-rsync step and return the env its process got."""
        captured = {}

        def fake_popen(_cmd, **kwargs):
            captured.update(kwargs)
            fake = MagicMock()
            fake.stdout.fileno.return_value = 3
            fake.stderr.fileno.return_value = 4
            return fake

        with (
            patch("backup_runner.pty.openpty", return_value=(10, 11)),
            patch("backup_runner.termios.tcgetattr", return_value=[0, 1, 2, 0]),
            patch("backup_runner.termios.tcsetattr"),
            patch("backup_runner.subprocess.Popen", side_effect=fake_popen),
            patch("backup_runner.os.close"),
            patch("backup_runner.os.set_blocking"),
        ):
            self.assertTrue(runner._spawn_process("desc", ["true"], is_rsync=False))
        return captured["env"]

    def test_spawn_names_the_job_as_the_lock_caller(self):
        """Steps take their dataset locks in the job's name (Running Tasks name)."""
        cases = (
            (None, "Backup"),
            ("Migrate dataset: tank/fs (copy)", "Migrate dataset: tank/fs (copy)"),
        )
        for operation_detail, expected in cases:
            with self.subTest(operation_detail=operation_detail):
                runner, _ = self._make_runner()
                runner.label = "Backup"
                runner.operation_detail = operation_detail
                self.assertEqual(self._spawn_env(runner)["ZFSLOCK_CALLER"], expected)

    def test_log_input_uses_runner_session_log(self):
        runner, _ = self._make_runner()
        with patch("backup_runner.log_msg") as mock_log_msg:
            runner.log_input("VERB: > 3 y")
        mock_log_msg.assert_called_once()
        self.assertEqual(mock_log_msg.call_args.args[0], "VERB: > 3 y")


class TestWriteRsyncLogChunk(unittest.TestCase):
    """The persistent rsync log tags every line with this host."""

    def _make_runner(self, tmpdir):
        runner = br.BackupRunner.__new__(br.BackupRunner)
        path = os.path.join(tmpdir, "rsync-pull.log")
        # Persistent handle by design: the runner owns it for the run's
        # lifetime (mirrors BackupRunner's own noqa'd open).
        runner._rsync_log_fh = open(path, "a")  # noqa: SIM115
        runner._rsync_log_carry = ""
        return runner, path

    def test_tags_every_line_across_chunk_splits(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            runner, path = self._make_runner(tmpdir)
            runner._write_rsync_log_chunk("line one\nline tw")
            runner._write_rsync_log_chunk("o\nline three\n")
            runner._rsync_log_fh.close()
            with open(path) as fh:
                content = fh.read()
            host = br.get_log_hostname()
            self.assertEqual(
                content,
                f"[{host}] line one\n[{host}] line two\n[{host}] line three\n",
            )
            self.assertEqual(runner._rsync_log_carry, "")

    def test_close_flushes_carried_partial_line_with_tag(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            runner, path = self._make_runner(tmpdir)
            runner._write_rsync_log_chunk("partial line without newline")
            runner._rsync_log_lock_fd = None
            br._close_rsync_log_handle(runner)
            with open(path) as fh:
                content = fh.read()
            host = br.get_log_hostname()
            self.assertEqual(content, f"[{host}] partial line without newline\n")
            self.assertEqual(runner._rsync_log_carry, "")
            self.assertIsNone(runner._rsync_log_fh)


if __name__ == "__main__":
    unittest.main()
