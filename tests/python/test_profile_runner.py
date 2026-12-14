"""Tests for profile_runner.py — profile step building with mocked subprocess."""

import io
import json
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import uuid
from contextlib import ExitStack, redirect_stderr
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import process_control
from test_support import (
    capture_logs,
    kill_marked,
    marked_pids,
    mock_subprocess,
    temp_config_dir,
)


def _mock_popen_process(stdout="", stderr="", rc=0):
    """Return a MagicMock that behaves like Popen with merged stdout/stderr."""
    # A real pipe, already at EOF: _read_step_output reads the step's output
    # with timed reads on the file descriptor, as it does for a live step.
    read_fd, write_fd = os.pipe()
    os.write(write_fd, ((stdout or "") + (stderr or "")).encode())
    os.close(write_fd)
    proc = MagicMock()
    proc.stdout = os.fdopen(read_fd, "r")
    proc.wait.return_value = rc
    return proc


import command_builders
import feature_config
import input_channel
import log_index
import offsite_runner
import profile_runner
import restore_runner
import scrub_manager as sm
import session_log
from command_builders import BashStep

# Managed-pool scope: profile run gates skip pools that are unregistered or
# offline. The runner tests treat every fixture pool as managed; dedicated
# gate tests below patch this set per-case.
MANAGED_FIXTURE_POOLS = frozenset(
    {
        "tank",
        "fivebays",
        "threeamigos",
        "z22tb",
        "z40tb",
        "backup",
        "z1",
        "z2",
        "NVME1",
        "archive",
        "src",
        "dst",
        "data",
    }
)


class TestComputeRestoreParams(unittest.TestCase):
    def test_common_prefix_removed(self):
        rq, destfs = restore_runner.compute_restore_params("tank/vm/100", "backup/vm/100")
        self.assertEqual(rq, 1)
        self.assertEqual(destfs, "backup")

    def test_no_common_prefix_is_a_rename(self):
        rq, destfs = restore_runner.compute_restore_params("a/b", "c/d")
        self.assertEqual(rq, 2)
        self.assertEqual(destfs, "c/d")

    def test_identical_paths(self):
        rq, destfs = restore_runner.compute_restore_params("tank/data", "tank/data")
        self.assertEqual(rq, 1)
        self.assertEqual(destfs, "tank")


class TestBuildOffsiteStepCommand(unittest.TestCase):
    def test_includes_offsite_label(self):
        variables = {"doincrementals": "Y", "dointermediates": "N", "applyholds": "Y"}
        step = offsite_runner.build_offsite_step_command(
            "tank/src",
            "offsite/dst",
            variables,
            "/bin",
            "@offsite-2025-01-01T00:00-04:00-s",
            "",
            "",
        )
        self.assertIsInstance(step, BashStep)
        self.assertEqual(step.command[0], "bash")
        script = step.command[2]
        self.assertIn('label="@offsite"', script)
        self.assertIn("zfshold", script)

    def test_includes_and_excludes(self):
        variables = {"doincrementals": "Y", "dointermediates": "N", "applyholds": "N"}
        step = offsite_runner.build_offsite_step_command(
            "src", "dst", variables, "/bin", "@snap", "foo bar", "temp"
        )
        script = step.command[2]
        self.assertIn('includes=("foo" "bar")', script)
        self.assertIn('excludes=("temp")', script)


class TestBuildRestoreCommand(unittest.TestCase):
    def test_part1_only(self):
        variables = {
            "depth": "",
            "label": "",
            "includes": "",
            "excludes": "",
            "startwith": "",
            "endwith": "",
        }
        step = restore_runner.build_restore_command("tank/src", 0, "tank/dst", "/bin", variables)
        self.assertIsInstance(step, BashStep)
        script = step.command[2]
        # The payload always runs both passes: the destructive full-copy
        # pass (lineage-gated via restore_resume) and the incremental one.
        self.assertIn('restore_resume="Y"', script)
        self.assertIn('doincrementals="N"', script)
        self.assertIn('doincrementals="Y"', script)
        self.assertIn("(full copy + incremental)", step.description)


class TestDetectOffsitePool(unittest.TestCase):
    def test_finds_online_pool(self):
        with mock_subprocess() as m:
            m.add_zpool_list(
                [
                    {"name": "z40tb", "health": "ONLINE"},
                    {"name": "z22tb", "health": "OFFLINE"},
                ]
            )
            pool = offsite_runner.detect_offsite_pool(["z22tb", "z40tb"])
        self.assertEqual(pool, "z40tb")

    def test_none_online(self):
        with mock_subprocess() as m:
            m.add_zpool_list(
                [
                    {"name": "z40tb", "health": "OFFLINE"},
                ]
            )
            pool = offsite_runner.detect_offsite_pool(["z40tb"])
        self.assertIsNone(pool)


class TestCancelStopsStep(unittest.TestCase):
    """The SIGTERM handler ends the step and every process it started.

    Each test runs a real step whose members block without sleeping and
    carry a unique argv marker, so a survivor can be told from every other
    process on the host.
    """

    WAIT_SECONDS = 10.0
    PIPELINE = "exec -a {m}-send tail -f {b} | exec -a {m}-pace cat | exec -a {m}-recv cat"

    def setUp(self):
        names = ("_cancel_requested", "_cancel_at", "_kill_sent", "_current_step_process")
        saved = {name: getattr(profile_runner, name) for name in names}

        def _restore():
            # Each module attribute returns to the value it had, whatever
            # that was (the step process is None outside a run, not False).
            for name, value in saved.items():
                setattr(profile_runner, name, value)

        self.addCleanup(_restore)
        self._reset_cancel_state()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.blocker = os.path.join(tmp.name, "blocker")
        open(self.blocker, "w").close()
        self.marker = f"zfsu-headless-{uuid.uuid4().hex}"
        self.addCleanup(kill_marked, self.marker)
        self.logs = io.StringIO()
        stderr = patch("sys.stderr", new=self.logs)
        stderr.start()
        self.addCleanup(stderr.stop)

    def _reset_cancel_state(self):
        profile_runner._cancel_requested = False
        profile_runner._cancel_at = None
        profile_runner._kill_sent = False
        profile_runner._current_step_process = None

    def _script(self, template=None):
        return (template or self.PIPELINE).format(m=self.marker, b=self.blocker)

    def _run_in_thread(self, step):
        """Start _run_command off-thread; return (thread, result box)."""
        box = {}

        def target():
            try:
                box["rc"] = profile_runner._run_command(step, session_log_file=None)
            except BaseException as exc:  # surfaced by the test
                box["error"] = exc

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread, box

    def _wait_for(self, condition, what):
        deadline = time.monotonic() + self.WAIT_SECONDS
        while time.monotonic() < deadline and not condition():
            time.sleep(0.01)
        if not condition():
            self.fail(f"{what}: did not happen within {self.WAIT_SECONDS:g}s")

    def _cancel_when_running(self, script):
        """Run *script* as a step and request the cancel once it is live."""
        thread, box = self._run_in_thread(BashStep(["bash", "-c", script], "step"))
        self._wait_for(lambda: len(marked_pids(self.marker)) >= 3, "the pipeline to start")
        profile_runner._handle_cancel_signal(signal.SIGTERM, None)
        return thread, box

    def test_cancel_ends_the_step_and_its_whole_pipeline(self):
        thread, box = self._cancel_when_running(self._script())
        thread.join(self.WAIT_SECONDS)
        self.assertFalse(thread.is_alive())
        self.assertEqual(marked_pids(self.marker), [])
        self.assertIsNotNone(box.get("rc"))
        self.assertNotIn("error", box)

    def test_member_ignoring_sigterm_is_killed_at_the_kill_bound(self):
        stubborn = "trap '' TERM; exec -a {m} tail -f {b}"
        thread, box = self._run_in_thread(BashStep(["bash", "-c", self._script(stubborn)], "step"))
        self._wait_for(lambda: len(marked_pids(self.marker)) >= 1, "the step to start")
        with patch.object(process_control, "KILL_AFTER_SECONDS", 0.0):
            profile_runner._handle_cancel_signal(signal.SIGTERM, None)
            thread.join(self.WAIT_SECONDS)
        self.assertFalse(thread.is_alive())
        self.assertEqual(marked_pids(self.marker), [])
        self.assertNotEqual(box.get("rc"), 0)
        self.assertNotIn("error", box)

    def test_survivors_outliving_the_bound_end_the_run(self):
        """Processes that outlive the bound are named, and the run moves on."""
        thread, box = self._run_in_thread(BashStep(["bash", "-c", self._script()], "step"))
        self._wait_for(lambda: len(marked_pids(self.marker)) >= 3, "the pipeline to start")
        # No signal reaches the group: it stands in for one stuck in the
        # kernel, and the real member listing is what gets reported.
        with (
            patch.object(process_control, "signal_group", return_value=True),
            patch.object(process_control, "KILL_AFTER_SECONDS", 0.0),
            patch.object(process_control, "BOUND_SECONDS", 0.0),
        ):
            profile_runner._handle_cancel_signal(signal.SIGTERM, None)
            thread.join(self.WAIT_SECONDS)
            kill_warning = process_control.kill_warning(profile_runner.get_log_hostname())
        self.assertFalse(thread.is_alive())
        self.assertEqual(box.get("rc"), profile_runner.PROFILE_CANCELLED_RC)
        self.assertNotIn("error", box)
        output = self.logs.getvalue()
        host = profile_runner.get_log_hostname()
        self.assertIn(kill_warning, output)
        self.assertIn(f"WARN: Step processes still stopping on {host} after 0s:", output)
        self.assertIn("WARN: Step cancelled with processes still running; moving on", output)


class TestRunBackupProfile(unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Managed-pool scope: profile gates see the fixture pools as managed.
        patcher = patch.object(
            profile_runner, "_managed_pools", return_value=set(MANAGED_FIXTURE_POOLS)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_builds_steps_correctly(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": "remote:/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [
                        {"source": "tank/src", "dest": "tank/dst", "active": True},
                    ],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                # Patch subprocess.Popen so no real commands execute
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
                self.assertEqual(rc, 0)
                # Should have logged snapshot name and steps
                self.assertTrue(any("Backup snapshot:" in msg for msg in logs))

    def test_fenced_destination_skips_step_and_fails_run(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        # Local destination behind a shadowed ZFS mount chain.
                        {
                            "source": "/etc/",
                            "dest": "/missing-pool/proxmox/host/etc/",
                            "active": True,
                        },
                    ],
                    "send_receive_steps": [
                        {"source": "tank/src", "dest": "tank/dst", "active": True},
                    ],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                rows = "tank\t/missing-pool\tyes\ntank/proxmox\t/missing-pool/proxmox\tyes"
                m.set_command_handler(
                    r"zfs list -H -o name,mountpoint,mounted",
                    lambda cmd, **kwargs: m._completed(rows),
                )
                rsync_calls = []
                m.set_command_handler(
                    r"rsync",
                    lambda cmd, **kwargs: rsync_calls.append(cmd) or m._completed("", rc=0),
                )
                m.set_command_handler(
                    r"send-receive",
                    lambda cmd, **kwargs: m._completed("", rc=0),
                )
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 11)
            self.assertEqual(rsync_calls, [])
            self.assertTrue(any("shadowed" in msg for msg in logs))

    def test_fenced_keys_destination_refuses_keys_step(self):
        """A fenced keys destination (encrypted-gate passed) still refuses."""
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [],
                    "send_receive_steps": [
                        {"source": "tank/src", "dest": "tank/dst", "active": True},
                    ],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                    "zfs_keys_path": "/etc/zfs-keys/",
                    "zfs_keys_dest": "/missing-pool/keys",
                }
            }
            config = {}
            with mock_subprocess() as m:
                rows = "tank\t/missing-pool\tyes"
                m.set_command_handler(
                    r"zfs list -H -o name,mountpoint,mounted",
                    lambda cmd, **kwargs: m._completed(rows),
                )
                m.set_command_handler(
                    r"zfs list -H -o name,mountpoint$",
                    lambda cmd, **kwargs: m._completed("tank\t/missing-pool"),
                )
                m.set_command_handler(
                    r"zfs get -H -o value encryption",
                    lambda cmd, **kwargs: m._completed("aes-256-gcm"),
                )
                rsync_calls = []
                m.set_command_handler(
                    r"rsync",
                    lambda cmd, **kwargs: rsync_calls.append(cmd) or m._completed("", rc=0),
                )
                m.set_command_handler(
                    r"send-receive",
                    lambda cmd, **kwargs: m._completed("", rc=0),
                )
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 11)
            self.assertEqual(rsync_calls, [])
            self.assertTrue(any("shadowed" in msg for msg in logs))

    def test_empty_steps_aborts_fatal(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [],
                    "send_receive_steps": [],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with capture_logs() as logs:
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 1)
            self.assertTrue(any("FATAL: No active steps to run" in msg for msg in logs))

    def test_rsync_pull_failure_continues(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": "remote:/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [
                        {"source": "tank/src", "dest": "tank/dst", "active": True},
                    ],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(
                    r"rsync",
                    lambda cmd, **kwargs: m._completed("", stderr="host down", rc=255),
                )
                m.set_command_handler(
                    r"send-receive",
                    lambda cmd, **kwargs: m._completed("", rc=0),
                )
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 255)
            self.assertTrue(any("Step exited with rc=255" in msg for msg in logs))
            self.assertTrue(any("zfs send/receive" in msg for msg in logs))

    def test_rsync_failure_warn_names_the_full_output_location(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": "remote:/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(
                    r"rsync",
                    lambda cmd, **kwargs: m._completed(
                        'rsync: read errors mapping "/etc/hosts": Input/output error (5)\n'
                        "rsync error: error in file I/O (code 11) at io.c(392)",
                        rc=11,
                    ),
                )
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 11)
            # rsync ran and produced output, so the diagnosis names where the
            # complete transfer record lives instead of leaving a bare label.
            self.assertTrue(
                any(
                    "failed: Error in file I/O "
                    "(full rsync output: remote:/var/log/zfsutilities/rsync-pull.log)" in msg
                    for msg in logs
                ),
                logs,
            )

    def test_rsync_failure_without_output_omits_the_pointer(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": "remote:/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                # Empty capture: the setup ssh itself failed and the rsync
                # log on the source host received nothing worth pointing at.
                m.set_command_handler(
                    r"rsync",
                    lambda cmd, **kwargs: m._completed("", rc=255),
                )
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 255)
            self.assertTrue(any("failed:" in msg for msg in logs))
            self.assertFalse(any("full rsync output" in msg for msg in logs), logs)

    def test_fatal_send_receive_failure_aborts_profile(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [],
                    "send_receive_steps": [
                        {"source": "tank/src", "dest": "tank/dst", "active": True},
                        {"source": "tank/src2", "dest": "tank/dst2", "active": True},
                    ],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(
                    r"tank/src.*tank/dst",
                    lambda cmd, **kwargs: m._completed("", stderr="boom", rc=1),
                )
                m.set_command_handler(
                    r"tank/src2.*tank/dst2",
                    lambda cmd, **kwargs: m._completed("", rc=0),
                )
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 1)
            self.assertFalse(any("tank/src2" in msg for msg in logs))
            self.assertTrue(any("FATAL: Aborting run because step failed" in msg for msg in logs))

    def test_pull_step_uses_remote_log_path(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": "remote:/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            # Find the subprocess.Popen call for the pull step.
            pull_calls = [
                call
                for call in m.calls
                if call[0] and isinstance(call[0], list) and call[0][0] == "bash"
            ]
            self.assertEqual(len(pull_calls), 1)
            bash_script = pull_calls[0][0][2]
            self.assertIn("/var/log/zfsutilities/rsync-pull.log", bash_script)
            # The wrapper exits with rsync's own rc after the failure tail.
            self.assertIn("_rc=${PIPESTATUS[0]}", bash_script)
            self.assertIn('exit "$_rc"', bash_script)

    def test_local_pull_step_uses_remote_log_path(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": "/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            pull_calls = [
                call
                for call in m.calls
                if call[0] and isinstance(call[0], list) and call[0][0] == "bash"
            ]
            self.assertEqual(len(pull_calls), 1)
            bash_script = pull_calls[0][0][2]
            self.assertIn("/var/log/zfsutilities/rsync-pull.log", bash_script)
            self.assertIn("mkdir -p /var/log/zfsutilities", bash_script)
            self.assertIn("rsync --delete --progress -rav", bash_script)
            self.assertIn(" /src /dst", bash_script)
            self.assertIn("2>&1", bash_script)

    def test_local_host_pull_step_uses_remote_log_path(self):
        # A source like stewie:/etc/ when running on stewie is normalized to a
        # local path, but it should still get the log wrapper.
        import socket

        local_host = socket.gethostname().split(".")[0]
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": f"{local_host}:/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            pull_calls = [
                call
                for call in m.calls
                if call[0] and isinstance(call[0], list) and call[0][0] == "bash"
            ]
            self.assertEqual(len(pull_calls), 1)
            bash_script = pull_calls[0][0][2]
            self.assertIn("/var/log/zfsutilities/rsync-pull.log", bash_script)
            self.assertIn("rsync --delete --progress -rav", bash_script)
            self.assertIn(" /src /dst", bash_script)
            self.assertIn("2>&1", bash_script)

    def test_pull_steps_active_false_skips_rsync(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": "remote:/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [
                        {"source": "tank/src", "dest": "tank/dst", "active": True},
                    ],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                    "pull_steps_active": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            self.assertTrue(any("Pull steps disabled" in msg for msg in logs))
            bash_scripts = [
                call[0][2]
                for call in m.calls
                if call[0]
                and isinstance(call[0], list)
                and call[0][0] == "bash"
                and len(call[0]) > 2
            ]
            self.assertFalse(any("rsync" in s for s in bash_scripts))
            self.assertTrue(any("send-receive" in s for s in bash_scripts))

    def test_pull_step_excludes_passed_to_rsync(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {
                            "source": "remote:/src",
                            "dest": "/dst",
                            "active": True,
                            "excludes": ["*.tmp", "cache/"],
                        },
                    ],
                    "send_receive_steps": [],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            pull_calls = [
                call
                for call in m.calls
                if call[0] and isinstance(call[0], list) and call[0][0] == "bash"
            ]
            self.assertEqual(len(pull_calls), 1)
            bash_script = pull_calls[0][0][2]
            self.assertIn("--exclude=*.tmp", bash_script)
            self.assertIn("--exclude=cache/", bash_script)

    def _pull_profile(self, **variables):
        """A backup profile whose only step is one active pull from a remote host."""
        variables.setdefault("label", "dailybackup")
        return {
            "config": {
                "variables": variables,
                "pull_steps": [{"source": "remote:/src", "dest": "/dst", "active": True}],
                "send_receive_steps": [],
                "post_steps": {"run_retention": False, "remove_snapfile": False},
                "pre_backup_script_enabled": False,
                "post_backup_script_enabled": False,
            }
        }

    def _bash_scripts(self, m):
        """The scripts of every ``bash -c`` step the runner spawned."""
        return [
            call[0][2]
            for call in m.calls
            if call[0] and isinstance(call[0], list) and call[0][0] == "bash" and len(call[0]) > 2
        ]

    def _pull_scripts(self, m):
        return [s for s in self._bash_scripts(m) if "rsync --delete" in s]

    def _fixed_helper(self):
        """Pin the paced transport's helper path, so scripts assert the same."""
        return patch.object(command_builders, "paced_rsh_path", return_value="/LIB/rsync-paced-rsh")

    def test_pull_step_carries_the_rate_limit(self):
        # The profile's transfer_rate_limit reaches the pull through the
        # paced transport: rsync's remote shell is lib/rsync-paced-rsh.
        with temp_config_dir():
            profile = self._pull_profile(transfer_rate_limit="100M")
            config = {}
            with self._fixed_helper(), mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            scripts = self._pull_scripts(m)
            self.assertEqual(len(scripts), 1)
            self.assertIn("--rsh=/LIB/rsync-paced-rsh 100M", scripts[0])
            self.assertNotIn("--bwlimit", scripts[0])

    def test_pull_step_without_rate_limit_adds_no_transport(self):
        with temp_config_dir():
            profile = self._pull_profile()
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            scripts = self._pull_scripts(m)
            self.assertEqual(len(scripts), 1)
            self.assertNotIn("--bwlimit", scripts[0])
            self.assertNotIn("--rsh=", scripts[0])

    def test_pull_step_sub_minimum_rate_is_paced_as_typed(self):
        # The pacer has no floor: 600 bytes/s runs as typed, with nothing to
        # announce.
        with temp_config_dir():
            profile = self._pull_profile(transfer_rate_limit="600")
            config = {}
            with self._fixed_helper(), mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            self.assertIn("--rsh=/LIB/rsync-paced-rsh 600", self._pull_scripts(m)[0])
            self.assertFalse(any("1K minimum" in msg for msg in logs))

    def test_pull_step_enclosure_cap_tightens_the_rate(self):
        # The destination's pool is looked up locally; the shared resolver's
        # answer (the lower of limit and cap) is what the pull carries.
        with temp_config_dir():
            profile = self._pull_profile(transfer_rate_limit="100M")
            config = {}
            with (
                self._fixed_helper(),
                mock_subprocess() as m,
                patch.object(command_builders, "pool_covering_path", return_value="tank") as lookup,
                patch.object(profile_runner, "ZfsRepository") as repository_cls,
            ):
                repository_cls.return_value.effective_transfer_rate.return_value = "60M"
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            self.assertIn("--rsh=/LIB/rsync-paced-rsh 60M", self._pull_scripts(m)[0])
            # Only the local endpoint is looked up; the remote source is not.
            lookup.assert_called_once_with("/dst")
            repository_cls.return_value.effective_transfer_rate.assert_called_once_with(
                ["tank"], "100M"
            )
            self.assertTrue(
                any("Enclosure rate cap applied: 60M (remote:/src -> /dst)" in msg for msg in logs)
            )

    def test_pull_step_invalid_rate_skips_step_and_fails_run(self):
        # The rest of the profile still runs; the run reports the refused pull.
        with temp_config_dir():
            profile = self._pull_profile(transfer_rate_limit="10oM")
            profile["config"]["send_receive_steps"] = [
                {"source": "tank/src", "dest": "tank/dst", "active": True}
            ]
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 11)
            self.assertEqual(self._pull_scripts(m), [])
            self.assertTrue(any("invalid rate limit '10oM'" in msg for msg in logs))
            self.assertTrue(any("send-receive" in script for script in self._bash_scripts(m)))

    def test_pull_source_spelling_the_root_user_runs(self):
        # root@remote:/src is remote:/src: the pull runs, with one root@ on
        # the endpoint (root@root@remote dies inside ssh with a silent 255).
        with temp_config_dir():
            profile = self._pull_profile()
            profile["config"]["pull_steps"] = [
                {"source": "root@remote:/src", "dest": "/dst", "active": True}
            ]
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            scripts = self._pull_scripts(m)
            self.assertEqual(len(scripts), 1)
            self.assertIn("root@remote:/src", scripts[0])
            self.assertNotIn("root@root@", scripts[0])
            self.assertFalse(any("Skipping root@remote:/src" in msg for msg in logs))

    def test_pull_source_naming_a_user_skips_step_and_fails_run(self):
        # The step cannot connect as that user, so it is refused before
        # anything runs; the WARN names the field and the accepted form.
        with temp_config_dir():
            profile = self._pull_profile()
            profile["config"]["pull_steps"] = [
                {"source": "alice@remote:/src", "dest": "/dst", "active": True}
            ]
            profile["config"]["send_receive_steps"] = [
                {"source": "tank/src", "dest": "tank/dst", "active": True}
            ]
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 11)
            self.assertEqual(self._pull_scripts(m), [])
            self.assertTrue(any("send-receive" in script for script in self._bash_scripts(m)))
            self.assertTrue(
                any(
                    "Skipping alice@remote:/src -> /dst: the source 'alice@remote:/src' names "
                    "the user 'alice'; this product connects as root — write it as remote:/src"
                    in msg
                    for msg in logs
                )
            )

    def test_zfs_keys_path_naming_a_user_skips_keys_step_and_fails_run(self):
        with temp_config_dir():
            profile = self._pull_profile()
            cfg = profile["config"]
            cfg["zfs_keys_path"] = "alice@remote:/keys/src"
            cfg["zfs_keys_dest"] = "/tank/keys"
            config = {}
            with (
                self._fixed_helper(),
                mock_subprocess() as m,
                patch.object(profile_runner, "is_dataset_encrypted", return_value=True),
            ):
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 11)
            scripts = self._pull_scripts(m)
            self.assertEqual(len(scripts), 1)
            self.assertIn("root@remote:/src", scripts[0])
            self.assertTrue(
                any(
                    "Skipping ZFS keys alice@remote:/keys/src -> /tank/keys: the source "
                    "'alice@remote:/keys/src' names the user 'alice'" in msg
                    for msg in logs
                )
            )

    def test_zfs_keys_copy_carries_the_rate_limit(self):
        with temp_config_dir():
            profile = self._pull_profile(transfer_rate_limit="100M")
            cfg = profile["config"]
            cfg["pull_steps"] = []
            cfg["zfs_keys_path"] = "/keys/src"
            cfg["zfs_keys_dest"] = "/tank/keys"
            config = {}
            with (
                self._fixed_helper(),
                mock_subprocess() as m,
                patch.object(profile_runner, "is_dataset_encrypted", return_value=True),
            ):
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            scripts = self._pull_scripts(m)
            self.assertEqual(len(scripts), 1)
            # A local copy takes the helper's local transport, remote-style.
            self.assertIn("--rsh=/LIB/rsync-paced-rsh --local 100M", scripts[0])
            self.assertIn("/keys/src localhost:/tank/keys", scripts[0])

    def test_remote_to_remote_pull_keeps_rsync_bwlimit(self):
        # rsync runs on the source host; this host carries none of the data,
        # so only rsync's own limiter can apply, and the log says so.
        with temp_config_dir():
            profile = self._pull_profile(transfer_rate_limit="100M")
            profile["config"]["pull_steps"] = [
                {"source": "srchost:/src", "dest": "dsthost:/dst", "active": True}
            ]
            config = {}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            started = [call[0] for call in m.calls if call[0] and call[0][:1] == ["ssh"]]
            self.assertEqual(len(started), 1)
            self.assertEqual(started[0][1], "root@srchost")
            self.assertIn("--bwlimit=102400K", started[0][2])
            self.assertNotIn("--rsh=", started[0][2])
            self.assertTrue(
                any(
                    "rsync's average limiter applies the rate 100M (srchost:/src -> dsthost:/dst)"
                    in msg
                    for msg in logs
                )
            )

    def test_missing_helper_skips_the_limited_pull(self):
        # Never silently unlimited: without lib/rsync-paced-rsh the limited
        # pull is refused and the run reports it, like any other refused pull.
        with temp_config_dir():
            profile = self._pull_profile(transfer_rate_limit="100M")
            profile["config"]["send_receive_steps"] = [
                {"source": "tank/src", "dest": "tank/dst", "active": True}
            ]
            config = {}
            with (
                patch.object(command_builders, "paced_rsh_path", return_value=None),
                mock_subprocess() as m,
            ):
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 11)
            self.assertEqual(self._pull_scripts(m), [])
            self.assertTrue(
                any("rate limit set but lib/rsync-paced-rsh was not found" in msg for msg in logs)
            )

    def test_prune_step_skipped_when_no_sr_steps_active(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [],
                    "send_receive_steps": [],
                    "post_steps": {"run_retention": True, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {"pools": [{"name": "z2"}, {"name": "z1"}]}
            with mock_subprocess() as m, patch.object(profile_runner, "log_msg") as mock_log:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 1)
            bash_scripts = [
                call[0][2]
                for call in m.calls
                if call[0]
                and isinstance(call[0], list)
                and call[0][0] == "bash"
                and len(call[0]) > 2
            ]
            self.assertEqual(bash_scripts, [])
            mock_log.assert_any_call(
                "INFO: No active send/receive steps; skipping prune step "
                "(no new snapshots to prune)."
            )

    def test_prune_step_skipped_even_with_dataset_selection_criteria(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {
                        "label": "dailybackup",
                        "includes": "proxmox",
                        "excludes": "vm-100 =z2/scratch",
                        "startwith": "=z2/a",
                        "endwith": "z",
                    },
                    "pull_steps": [],
                    "send_receive_steps": [],
                    "post_steps": {"run_retention": True, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {"pools": [{"name": "z2"}]}
            with mock_subprocess() as m, patch.object(profile_runner, "log_msg") as mock_log:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 1)
            bash_scripts = [
                call[0][2]
                for call in m.calls
                if call[0]
                and isinstance(call[0], list)
                and call[0][0] == "bash"
                and len(call[0]) > 2
            ]
            self.assertEqual(bash_scripts, [])
            mock_log.assert_any_call(
                "INFO: No active send/receive steps; skipping prune step "
                "(no new snapshots to prune)."
            )

    def test_retention_step_derives_dataset_list_from_sr_steps(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup", "excludes": "vm-100"},
                    "pull_steps": [],
                    "send_receive_steps": [
                        {"active": True, "source": "threeamigos/proxmox", "dest": "fivebays"},
                        {"active": False, "source": "tank/off", "dest": "fivebays/off"},
                    ],
                    "post_steps": {"run_retention": True, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            config = {"pools": [{"name": "z2"}]}
            with mock_subprocess() as m:
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            bash_scripts = [
                call[0][2]
                for call in m.calls
                if call[0]
                and isinstance(call[0], list)
                and call[0][0] == "bash"
                and len(call[0]) > 2
            ]
            self.assertEqual(len(bash_scripts), 2)
            prune_scripts = [s for s in bash_scripts if "prune_datasets=()" in s]
            self.assertEqual(len(prune_scripts), 1)
            prune_script = prune_scripts[0]
            self.assertIn("sourcefs=threeamigos/proxmox; ", prune_script)
            self.assertIn("excludes=(vm-100); ", prune_script)
            self.assertIn('cleanup "" "" dailybackup', prune_script)
            self.assertNotIn("sourcefs=tank/off", prune_script)


class TestManagedScopeSkipWarn(unittest.TestCase):
    """Scheduled profiles skip non-managed pools with a WARN, run the rest."""

    def test_backup_profile_skips_unregistered_step(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {"label": "dailybackup"},
                    "send_receive_steps": [
                        {"source": "tank/src", "dest": "tank/dst", "active": True},
                        {"source": "bootpool/src", "dest": "tank/dst2", "active": True},
                    ],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                }
            }
            with (
                patch.object(profile_runner, "_managed_pools", return_value={"tank"}),
                mock_subprocess() as m,
            ):
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_backup_profile(profile, {}, "/bin")
            self.assertEqual(rc, 0)
            self.assertTrue(any("bootpool" in msg and "step skipped" in msg for msg in logs), logs)
            self.assertFalse(any("'tank' unregistered" in msg for msg in logs), logs)

    def test_retention_profile_skips_unmanaged_pools(self):
        with temp_config_dir():
            profile = {"config": {"prune_pools": ["tank", "bootpool"]}}
            with (
                patch.object(profile_runner, "_managed_pools", return_value={"tank"}),
                mock_subprocess() as m,
            ):
                m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
                with capture_logs() as logs:
                    rc = profile_runner.run_retention_profile(profile, {}, "/bin")
            self.assertEqual(rc, 0)
            self.assertTrue(any("bootpool" in msg and "skipped" in msg for msg in logs), logs)
            # Only the managed pool produced a prune command.
            prunes = [c for c in m.calls if c[0] and "zfscleanup" in " ".join(c[0])]
            self.assertEqual(len(prunes), 1)

    def test_scrub_profile_never_queues_unmanaged_pools(self):
        with temp_config_dir():
            profile = {"config": {"pools": ["bootpool"], "simultaneous": 1}}
            with patch.object(profile_runner, "_managed_pools", return_value={"tank"}):
                with capture_logs() as logs:
                    rc = profile_runner.run_scrub_profile(profile, {}, "/bin")
            self.assertEqual(rc, 1)
            self.assertTrue(any("bootpool" in msg and "not queued" in msg for msg in logs), logs)

    def test_managed_pools_fail_closed_when_listing_fails(self):
        """A zpool-listing failure yields no managed pools — never unverified runs."""
        with patch.object(profile_runner.subprocess, "run", side_effect=FileNotFoundError("zpool")):
            with capture_logs() as logs:
                managed = profile_runner._managed_pools({"pools": [{"name": "tank"}]})
        self.assertEqual(managed, set())
        self.assertTrue(any("Could not list pools" in msg for msg in logs), logs)


class TestRunOffsiteProfile(unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Managed-pool scope: profile gates see the fixture pools as managed.
        patcher = patch.object(
            profile_runner, "_managed_pools", return_value=set(MANAGED_FIXTURE_POOLS)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_no_pool_returns_error(self):
        with temp_config_dir():
            profile = {
                "config": {
                    "variables": {},
                    "offsite_pools": ["missing"],
                    "steps": [{"source": "src", "dest": "dst", "active": True}],
                }
            }
            config = {}
            with mock_subprocess() as m:
                m.add_zpool_list([])
                with capture_logs() as logs:
                    rc = profile_runner.run_offsite_profile(profile, config, "/bin")
            self.assertEqual(rc, 1)
            self.assertTrue(any("FATAL: No offsite pool online." in msg for msg in logs))

    def test_uses_live_config_candidates_not_profile(self):
        with temp_config_dir():
            profile = {
                "dry_run": True,
                "config": {
                    "variables": {},
                    "offsite_pools": ["z22tb"],
                    "steps": [
                        {
                            "source": "tank/src",
                            "dest": "<offsite>/dst",
                            "active": True,
                        },
                    ],
                },
            }
            config = {
                "pools": [
                    {"name": "z40tb", "offsite_candidate": True},
                    {"name": "z22tb", "offsite_candidate": True},
                ],
            }
            with mock_subprocess() as m:
                m.add_zpool_list(
                    [
                        {"name": "z40tb", "health": "ONLINE"},
                        {"name": "z22tb", "health": "OFFLINE"},
                    ]
                )
                with patch("profile_runner.subprocess.Popen") as mock_popen:
                    mock_popen.return_value = _mock_popen_process(rc=0)
                    with capture_logs() as logs:
                        rc = profile_runner.run_offsite_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            self.assertTrue(any("Offsite pool: z40tb" in msg for msg in logs))
            bash_scripts = [
                call[0][0][2]
                for call in mock_popen.call_args_list
                if call[0][0] and call[0][0][0] == "bash" and len(call[0][0]) > 2
            ]
            self.assertTrue(
                any('destfs="z40tb/dst"' in s for s in bash_scripts),
                "Expected destination to use the live-config candidate z40tb",
            )


class TestRunRestoreProfile(unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Managed-pool scope: profile gates see the fixture pools as managed.
        patcher = patch.object(
            profile_runner, "_managed_pools", return_value=set(MANAGED_FIXTURE_POOLS)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_source_dest(self):
        profile = {
            "config": {
                "source": "",
                "dest": "",
                "variables": {},
            }
        }
        config = {}
        with capture_logs() as logs:
            rc = profile_runner.run_restore_profile(profile, config, "/bin")
        self.assertEqual(rc, 1)
        self.assertTrue(
            any("FATAL: Source and destination must be specified" in msg for msg in logs)
        )

    def test_stale_part_keys_in_profile_are_ignored(self):
        """Profiles saved before the parts checkboxes were removed still run."""
        profile = {
            "config": {
                "source": "tank/vm/100",
                "dest": "backup/vm/100",
                "do_part1": True,
                "do_part2": False,
                "variables": {},
            }
        }
        config = {}
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(rc=0)
            rc = profile_runner.run_restore_profile(profile, config, "/bin")
        self.assertEqual(rc, 0)
        script = mock_popen.call_args[0][0][2]
        # The restore runs both passes regardless of the stale keys.
        self.assertIn('restore_resume="Y"', script)
        self.assertIn('doincrementals="Y"', script)

    def test_step_failure_logs_fatal_abort(self):
        """A failed restore step aborts the run with a task-level FATAL."""
        profile = {
            "config": {
                "source": "tank/vm/100",
                "dest": "backup/vm/100",
                "variables": {},
            }
        }
        config = {}
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(rc=1)
            with capture_logs() as logs:
                rc = profile_runner.run_restore_profile(profile, config, "/bin")
        self.assertEqual(rc, 1)
        self.assertTrue(any("Step exited with rc=1" in msg for msg in logs))
        self.assertTrue(any("FATAL: Aborting restore because step failed" in msg for msg in logs))

    def test_recursive_flag_forwarded_to_command(self):
        profile = {
            "config": {
                "source": "tank/vm/100",
                "dest": "backup/vm/100",
                "recursive": True,
                "variables": {},
            }
        }
        config = {}
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(rc=0)
            rc = profile_runner.run_restore_profile(profile, config, "/bin")
        self.assertEqual(rc, 0)
        script = mock_popen.call_args[0][0][2]
        # recursive=True should leave depth empty (no depth=0 assignment).
        self.assertNotIn('depth="0"', script)


class TestRunRetentionProfile(unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Managed-pool scope: profile gates see the fixture pools as managed.
        patcher = patch.object(
            profile_runner, "_managed_pools", return_value=set(MANAGED_FIXTURE_POOLS)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_no_pools_aborts_fatal(self):
        profile = {"config": {"prune_label": "dailybackup", "prune_pools": []}}
        config = {}
        with capture_logs() as logs:
            rc = profile_runner.run_retention_profile(profile, config, "/bin")
        self.assertEqual(rc, 1)
        self.assertTrue(any("FATAL: No pools selected for pruning" in msg for msg in logs))

    def test_runs_for_each_pool(self):
        profile = {"config": {"prune_label": "dailybackup", "prune_pools": ["tank"]}}
        config = {}
        with mock_subprocess() as m:
            m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
            with capture_logs() as logs:
                rc = profile_runner.run_retention_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            self.assertTrue(any("Prune tank" in msg for msg in logs))

    def test_failed_prune_logs_fatal_per_pool(self):
        """Each failed prune logs its own FATAL; other pools still run."""
        profile = {"config": {"prune_label": "dailybackup", "prune_pools": ["tank", "data"]}}
        config = {}

        def _handle(cmd, **kwargs):
            rc = 1 if 'cleanup "tank"' in cmd[2] else 0
            return m._completed("", rc=rc)

        with mock_subprocess() as m:
            m.set_command_handler(".*", _handle)
            with capture_logs() as logs:
                rc = profile_runner.run_retention_profile(profile, config, "/bin")
        self.assertEqual(rc, 1)
        self.assertTrue(any("FATAL: Prune of tank failed (rc=1)" in msg for msg in logs))
        self.assertFalse(any("FATAL: Prune of data failed" in msg for msg in logs))
        # The healthy pool still ran after the failed one.
        self.assertTrue(any("Prune data" in msg for msg in logs))

    def test_expands_offsite_to_all_online_candidates(self):
        profile = {
            "config": {
                "prune_label": "dailybackup",
                "prune_pools": ["<offsite>", "tank"],
            }
        }
        config = {
            "pools": [
                {"name": "z22tb", "offsite_candidate": True},
                {"name": "z40tb", "offsite_candidate": True},
            ]
        }
        with mock_subprocess() as m:
            m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
            with patch.object(
                profile_runner, "detect_offsite_pools", return_value=["z22tb", "z40tb"]
            ):
                with capture_logs():
                    rc = profile_runner.run_retention_profile(profile, config, "/bin")
                self.assertEqual(rc, 0)
            # Each Popen call stores (cmd_list, kwargs); the bash script is cmd_list[2].
            scripts = [c[0][2] for c in m.calls if len(c[0]) > 2 and isinstance(c[0][2], str)]
        self.assertTrue(
            any('cleanup "z22tb" "" "dailybackup"' in s for s in scripts),
            f"z22tb cleanup not found in {scripts}",
        )
        self.assertTrue(
            any('cleanup "z40tb" "" "dailybackup"' in s for s in scripts),
            f"z40tb cleanup not found in {scripts}",
        )
        self.assertTrue(
            any('cleanup "tank" "" "dailybackup"' in s for s in scripts),
            f"tank cleanup not found in {scripts}",
        )

    def test_offsite_with_none_online_aborts_fatal(self):
        profile = {
            "config": {
                "prune_label": "dailybackup",
                "prune_pools": ["<offsite>"],
            }
        }
        config = {"pools": [{"name": "z22tb", "offsite_candidate": True}]}
        with mock_subprocess() as m:
            m.set_command_handler(".*", lambda cmd, **kwargs: m._completed("", rc=0))
            with patch.object(profile_runner, "detect_offsite_pools", return_value=[]):
                with capture_logs() as logs:
                    rc = profile_runner.run_retention_profile(profile, config, "/bin")
                self.assertEqual(rc, 1)
        self.assertTrue(
            any(
                "FATAL: No pools selected for pruning after resolving <offsite>" in msg
                for msg in logs
            )
        )


class TestSessionLogFile(unittest.TestCase):
    def test_create_and_trailer(self):
        with temp_config_dir():
            path = session_log.create_session_log_file("backup", "test")
            self.assertIsNotNone(path)
            self.assertTrue(os.path.exists(path))
            session_log.write_session_trailer(path, time.time(), rc=0)
            with open(path) as f:
                content = f.read()
        self.assertIn("rc=0", content)

    def test_trailer_persists_done_to_log_index(self):
        with temp_config_dir():
            path = session_log.create_session_log_file("backup", "test")
            session_log.write_session_trailer(path, time.time(), rc=0, bytes_transferred=5678)

            index = log_index.LogIndex.load()
            entry = index.get(path)

        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "Done")
        self.assertEqual(entry["bytes_transferred"], 5678)
        self.assertIsNotNone(entry["duration"])

    def test_trailer_persists_failed_to_log_index(self):
        with temp_config_dir():
            path = session_log.create_session_log_file("backup", "test")
            session_log.write_session_trailer(path, time.time(), rc=2)

            index = log_index.LogIndex.load()
            entry = index.get(path)

        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "Failed")

    def test_maybe_truncate_resets_index(self):
        with temp_config_dir():
            path = session_log.create_session_log_file("backup", "test")
            index = log_index.LogIndex.load()
            index.update(path)
            index.save()

            with patch("session_log.truncate_session_log", return_value=True) as mock_truncate:
                session_log.maybe_truncate_session_log(path, 0)

            mock_truncate.assert_called_once_with(path)
            index2 = log_index.LogIndex.load()
            self.assertIsNone(index2.get(path))


class TestWriteRawLine(unittest.TestCase):
    def test_appends_with_timestamp(self):
        import tempfile

        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            path = f.name
        try:
            session_log.write_raw_line(path, "INFO: test line")
            with open(path) as fh:
                content = fh.read()
            self.assertIn("INFO: test line", content)
            # Should have a timestamp prefix
            self.assertRegex(content, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
        finally:
            os.unlink(path)

    def test_noop_when_no_file(self):
        # Should not raise
        session_log.write_raw_line(None, "INFO: test")
        session_log.write_raw_line("", "INFO: test")


class TestRunScrubProfile(unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Managed-pool scope: profile gates see the fixture pools as managed.
        patcher = patch.object(
            profile_runner, "_managed_pools", return_value=set(MANAGED_FIXTURE_POOLS)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_no_pools_aborts_fatal(self):
        profile = {"config": {"pools": [], "simultaneous": 1}}
        config = {}
        with capture_logs() as logs:
            rc = profile_runner.run_scrub_profile(profile, config, "/bin")
        self.assertEqual(rc, 1)
        self.assertTrue(any("FATAL: No pools specified for scrub profile" in msg for msg in logs))

    def test_runs_and_polls(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            orig_path = feature_config.SCRUB_STATE_PATH
            feature_config.SCRUB_STATE_PATH = os.path.join(tmpdir, "scrub_state.json")
            try:
                profile = {"config": {"pools": ["tank"], "simultaneous": 1}}
                config = {}
                # Simulate: old finished scrub, then scrub starts, then completes.
                state_sequence = [
                    {"tank": sm.ScrubInfo(state=sm.ScrubState.FINISHED)},
                    {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)},
                    {"tank": sm.ScrubInfo(state=sm.ScrubState.FINISHED)},
                ]
                states_iter = iter(state_sequence)
                with patch("profile_runner.get_all_pool_scrub_states") as mock_states:
                    mock_states.side_effect = lambda: next(states_iter)
                    with patch.object(sm, "start_scrub", return_value=True):
                        with patch("profile_runner.time.sleep"):
                            with capture_logs() as logs:
                                rc = profile_runner.run_scrub_profile(profile, config, "/bin")
                            self.assertEqual(rc, 0)
                            self.assertTrue(any("Scrub profile started" in msg for msg in logs))
                            # A drained queue closes with "complete".
                            self.assertTrue(any("Scrub profile complete" in msg for msg in logs))
            finally:
                feature_config.SCRUB_STATE_PATH = orig_path

    def test_queue_summary_logged_once_per_change(self):
        """The 'Scrub queue — …' message must appear per summary change, not per tick."""
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_path = feature_config.SCRUB_STATE_PATH
            feature_config.SCRUB_STATE_PATH = os.path.join(tmpdir, "scrub_state.json")
            try:
                profile = {"config": {"pools": ["tank", "data"], "simultaneous": 1}}
                config = {}
                none = sm.ScrubInfo(state=sm.ScrubState.NONE)
                scanning = sm.ScrubInfo(state=sm.ScrubState.SCANNING)
                finished = sm.ScrubInfo(state=sm.ScrubState.FINISHED)
                state_sequence = [
                    {"tank": none, "data": none},  # first scrub starts; 1 pending
                    {"tank": none, "data": scanning},  # unchanged summary
                    {"tank": none, "data": scanning},  # unchanged summary
                    {"tank": none, "data": finished},  # first done; second starts
                    {"tank": scanning, "data": finished},  # unchanged summary
                    {"tank": finished, "data": finished},  # all done
                ]
                states_iter = iter(state_sequence)
                with patch("profile_runner.get_all_pool_scrub_states") as mock_states:
                    mock_states.side_effect = lambda: next(states_iter)
                    with patch.object(sm, "start_scrub", return_value=True):
                        with patch("profile_runner.time.sleep"):
                            with capture_logs() as logs:
                                rc = profile_runner.run_scrub_profile(profile, config, "/bin")
                self.assertEqual(rc, 0)
                queue_msgs = [msg for msg in logs if "Scrub queue —" in msg]
                self.assertEqual(len(queue_msgs), 3, msg=f"Unexpected messages: {queue_msgs}")
                # While a pool was still waiting, finished must not be inflated.
                self.assertIn("pending=1", queue_msgs[0])
                self.assertIn("finished=0", queue_msgs[0])
                self.assertIn("finished=2", queue_msgs[-1])
            finally:
                feature_config.SCRUB_STATE_PATH = orig_path

    def test_reload_picks_up_external_removal_mid_run(self):
        """The polling loop must reload state, so a pool removed from the
        queue by another process mid-run is not started from a stale copy."""
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_path = feature_config.SCRUB_STATE_PATH
            feature_config.SCRUB_STATE_PATH = os.path.join(tmpdir, "scrub_state.json")
            try:
                profile = {"config": {"pools": ["tank", "data"], "simultaneous": 1}}
                config = {}
                none = sm.ScrubInfo(state=sm.ScrubState.NONE)
                scanning = sm.ScrubInfo(state=sm.ScrubState.SCANNING)
                finished = sm.ScrubInfo(state=sm.ScrubState.FINISHED)
                state_sequence = [
                    {"tank": none, "data": none},  # data starts (alphabetical); tank pending
                    {"tank": none, "data": scanning},  # tank removed externally before this tick
                    {"tank": none, "data": scanning},
                    {"tank": none, "data": finished},  # all done; tank was never started
                ]
                states_iter = iter(state_sequence)
                sleeps = {"n": 0}

                def fake_sleep(_seconds):
                    sleeps["n"] += 1
                    if sleeps["n"] == 1:
                        # Between ticks (outside the transaction lock), another
                        # process (e.g. the GUI) drops "tank" from the queue.
                        external = sm.ScrubQueue()
                        external.remove_pools(["tank"])

                with patch("profile_runner.get_all_pool_scrub_states") as mock_states:
                    mock_states.side_effect = lambda: next(states_iter)
                    with patch.object(sm, "start_scrub", return_value=True) as mock_start:
                        with patch("profile_runner.time.sleep", side_effect=fake_sleep):
                            with capture_logs():
                                rc = profile_runner.run_scrub_profile(profile, config, "/bin")
                self.assertEqual(rc, 0)
                started = [call.args[0] for call in mock_start.call_args_list]
                self.assertEqual(started, ["data"])
            finally:
                feature_config.SCRUB_STATE_PATH = orig_path

    def test_give_up_on_start_failure_returns_rc1(self):
        """A pool that can never start is given up (not retried forever) and rc=1."""
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_path = feature_config.SCRUB_STATE_PATH
            feature_config.SCRUB_STATE_PATH = os.path.join(tmpdir, "scrub_state.json")
            try:
                profile = {"config": {"pools": ["tank"], "simultaneous": 1}}
                config = {}
                none = sm.ScrubInfo(state=sm.ScrubState.NONE)
                state_sequence = [{"tank": none}] * (sm.MAX_SCRUB_START_FAILURES + 2)
                states_iter = iter(state_sequence)
                with patch("profile_runner.get_all_pool_scrub_states") as mock_states:
                    mock_states.side_effect = lambda: next(states_iter)
                    with patch.object(sm, "start_scrub", return_value=False):
                        with patch("profile_runner.time.sleep"):
                            with capture_logs() as logs:
                                rc = profile_runner.run_scrub_profile(profile, config, "/bin")
                self.assertEqual(rc, 1)
                self.assertTrue(any("Giving up on scrub" in msg for msg in logs))
                self.assertTrue(
                    any("FATAL: Scrub profile gave up on" in msg and "tank" in msg for msg in logs)
                )
            finally:
                feature_config.SCRUB_STATE_PATH = orig_path

    def test_unowned_paused_scrubs_time_out_rc1(self):
        """A paused bucket nobody owns still trips the idle timeout, rc=1.

        Decided behavior (2026-10-04, amended 2026-12-13): every pause the
        real queue records is owned — another profile's scrub-pause window
        or an operator pause (Pools tab, external zpool scrub -p) — and the
        profile waits those out without limit; production 2026-12-13
        showed the manager exiting ten minutes into an operator pause and
        the Dashboard losing its task. Only the residual shape of a paused
        entry nobody marks still spends the idle clock, and that exit is
        now a failed run (rc=1), not a successful one: the manager stopped
        with scrubs unmanaged, and history/notifications must not label it
        "success". The real queue cannot hold this shape (its tick
        migrates seeded non-user paused entries to pending), so the loop
        is driven through a queue stand-in.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_path = feature_config.SCRUB_STATE_PATH
            feature_config.SCRUB_STATE_PATH = os.path.join(tmpdir, "scrub_state.json")
            lock_dir = os.path.join(tmpdir, "profile_locks")
            try:
                profile = {"config": {"pools": ["tank"], "simultaneous": 1}}
                config = {}

                class UnownedPauseQueue:
                    """Queue stand-in whose paused bucket nobody owns."""

                    def __init__(self, target=None):
                        self.pending = set()
                        self.active = set()
                        self.paused = {"tank"}
                        self.paused_by_user = set()
                        self.given_up = set()

                    def add_pending(self, pools):
                        pass

                    def tick_locked(self, states_factory, timeout_s=5.0):
                        return {}

                    def summary(self):
                        return {"pending": 0, "active": 0, "paused": 1, "finished": 0, "target": 1}

                with patch.object(profile_runner, "ScrubQueue", UnownedPauseQueue):
                    with patch("profile_runner.time.sleep"):
                        with patch.object(profile_runner, "PROFILE_LOCK_DIR", lock_dir):
                            with capture_logs() as logs:
                                rc = profile_runner.run_scrub_profile(profile, config, "/bin")
                self.assertEqual(rc, 1)
                self.assertTrue(
                    any("WARN: Scrub profile timed out; still paused: tank" in msg for msg in logs)
                )
                self.assertFalse(any("FATAL:" in msg for msg in logs))
                # The timeout WARN is the closer: a "complete" line right
                # after it would contradict itself (scrubs remain paused).
                self.assertFalse(any("Scrub profile complete" in msg for msg in logs))
            finally:
                feature_config.SCRUB_STATE_PATH = orig_path

    def test_paused_wait_deferred_while_other_profile_runs(self):
        """A held profile lock defers the paused-only wait; the handoff logs.

        The 06:00 backup pauses scrubs for its own step window and resumes
        them afterwards; while its profile lock is held the scrub profile
        must NOT spend its idle budget (production 2026-11-15: the WARN
        fired mid-window). Once the lock is released, a pause the queue
        marks user-owned takes over the deferral and the new wait reason
        is logged — the operator learns the profile is now waiting on
        them (production 2026-12-13 shape).
        """
        import fcntl
        import json as json_mod

        with tempfile.TemporaryDirectory() as tmpdir:
            orig_path = feature_config.SCRUB_STATE_PATH
            feature_config.SCRUB_STATE_PATH = os.path.join(tmpdir, "scrub_state.json")
            lock_dir = os.path.join(tmpdir, "profile_locks")
            os.makedirs(lock_dir)
            lock_path = os.path.join(lock_dir, "root_backup_daily.lock")
            with open(lock_path, "w") as fh:
                fh.write(json_mod.dumps({"profile": "root-backup-daily", "pid": 999999}) + "\n")
            holder = os.open(lock_path, os.O_RDWR)
            try:
                fcntl.flock(holder, fcntl.LOCK_EX)
            except OSError:
                os.close(holder)
                holder = None
            try:
                profile = {"config": {"pools": ["tank"], "simultaneous": 1}}
                config = {}
                none = sm.ScrubInfo(state=sm.ScrubState.NONE)
                scanning = sm.ScrubInfo(state=sm.ScrubState.SCANNING)
                paused = sm.ScrubInfo(state=sm.ScrubState.PAUSED)
                finished = sm.ScrubInfo(state=sm.ScrubState.FINISHED)
                calls = {"n": 0}

                def fake_states():
                    calls["n"] += 1
                    if calls["n"] == 1:
                        return {"tank": none}
                    if calls["n"] == 2:
                        return {"tank": scanning}
                    if calls["n"] == 74:
                        # The operator resumes the paused scrub.
                        return {"tank": scanning}
                    if calls["n"] >= 75:
                        return {"tank": finished}
                    return {"tank": paused}

                sleeps = {"n": 0}

                def fake_sleep(_seconds):
                    sleeps["n"] += 1
                    # Release the backup's lock well past the 60-tick budget;
                    # only the deferral keeps the loop alive to see it.
                    if sleeps["n"] == 70 and holder is not None:
                        fcntl.flock(holder, fcntl.LOCK_UN)

                with patch("profile_runner.get_all_pool_scrub_states") as mock_states:
                    mock_states.side_effect = fake_states
                    with patch.object(sm, "start_scrub", return_value=True):
                        with patch("profile_runner.time.sleep", side_effect=fake_sleep):
                            with patch.object(profile_runner, "PROFILE_LOCK_DIR", lock_dir):
                                with capture_logs() as logs:
                                    rc = profile_runner.run_scrub_profile(profile, config, "/bin")
                self.assertEqual(rc, 0)
                profile_waits = [msg for msg in logs if "another profile running" in msg]
                user_waits = [msg for msg in logs if "Waiting on user-paused scrubs" in msg]
                self.assertEqual(len(profile_waits), 1)
                self.assertEqual(len(user_waits), 1)
                # The lock handoff happened: the profile wait precedes the
                # user wait in the log.
                self.assertLess(logs.index(profile_waits[0]), logs.index(user_waits[0]))
                self.assertFalse(any("WARN: Scrub profile timed out" in msg for msg in logs))
                self.assertTrue(any("Scrub profile complete" in msg for msg in logs))
                # The lock was held for 70 ticks — a counting loop would
                # have bailed at 60 — and the run drained after the resume.
                self.assertGreaterEqual(sleeps["n"], 74)
            finally:
                if holder is not None:
                    try:
                        fcntl.flock(holder, fcntl.LOCK_UN)
                    except OSError:
                        pass
                    os.close(holder)
                feature_config.SCRUB_STATE_PATH = orig_path

    def test_user_paused_scrubs_wait_not_timeout(self):
        """An operator pause never spends the idle budget; the profile stays.

        Production 2026-12-13: scrubs paused from the Pools tab (no profile
        lock involved) tripped the ~ten-minute timeout, the profile exited,
        and the Dashboard lost its Scrub Manager task mid-cycle. The queue
        marks such pauses user-owned, so the profile must wait them out and
        complete normally once the operator resumes and the scrubs finish.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_path = feature_config.SCRUB_STATE_PATH
            feature_config.SCRUB_STATE_PATH = os.path.join(tmpdir, "scrub_state.json")
            lock_dir = os.path.join(tmpdir, "profile_locks")
            try:
                profile = {"config": {"pools": ["tank"], "simultaneous": 1}}
                config = {}
                none = sm.ScrubInfo(state=sm.ScrubState.NONE)
                scanning = sm.ScrubInfo(state=sm.ScrubState.SCANNING)
                paused = sm.ScrubInfo(state=sm.ScrubState.PAUSED)
                finished = sm.ScrubInfo(state=sm.ScrubState.FINISHED)
                calls = {"n": 0}

                def fake_states():
                    calls["n"] += 1
                    if calls["n"] == 1:
                        return {"tank": none}
                    if calls["n"] == 2:
                        return {"tank": scanning}
                    if calls["n"] == 83:
                        # The operator resumes 80 paused ticks in — well
                        # past the old 60-tick idle budget.
                        return {"tank": scanning}
                    if calls["n"] >= 84:
                        return {"tank": finished}
                    return {"tank": paused}

                sleeps = {"n": 0}

                def fake_sleep(_seconds):
                    sleeps["n"] += 1

                with patch("profile_runner.get_all_pool_scrub_states") as mock_states:
                    mock_states.side_effect = fake_states
                    with patch.object(sm, "start_scrub", return_value=True):
                        with patch("profile_runner.time.sleep", side_effect=fake_sleep):
                            with patch.object(profile_runner, "PROFILE_LOCK_DIR", lock_dir):
                                with capture_logs() as logs:
                                    rc = profile_runner.run_scrub_profile(profile, config, "/bin")
                self.assertEqual(rc, 0)
                waits = [msg for msg in logs if "Waiting on user-paused scrubs" in msg]
                self.assertEqual(len(waits), 1)
                self.assertFalse(any("WARN: Scrub profile timed out" in msg for msg in logs))
                self.assertTrue(any("Scrub profile complete" in msg for msg in logs))
                # The wait outlasted the old idle budget before the resume.
                self.assertGreaterEqual(sleeps["n"], 83)
            finally:
                feature_config.SCRUB_STATE_PATH = orig_path

    def test_scrub_messages_written_once_to_session_log(self):
        """Scrub-profile messages land in the session log exactly once.

        Regression: _scrub_log used to add a second raw line (no file:line
        prefix) on top of log_msg's context-managed write, so every
        message appeared twice in the session log.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_path = feature_config.SCRUB_STATE_PATH
            feature_config.SCRUB_STATE_PATH = os.path.join(tmpdir, "scrub_state.json")
            log_path = os.path.join(tmpdir, "session.log")
            try:
                profile = {"config": {"pools": ["tank"], "simultaneous": 1}}
                config = {}
                none = sm.ScrubInfo(state=sm.ScrubState.NONE)
                finished = sm.ScrubInfo(state=sm.ScrubState.FINISHED)
                calls = {"n": 0}

                def fake_states():
                    calls["n"] += 1
                    if calls["n"] == 1:
                        return {"tank": none}
                    if calls["n"] == 2:
                        return {"tank": sm.ScrubInfo(state=sm.ScrubState.SCANNING)}
                    return {"tank": finished}

                env = {
                    "ZFSUTILITIES_LOG_FILE": log_path,
                }
                with patch("profile_runner.get_all_pool_scrub_states") as mock_states:
                    mock_states.side_effect = fake_states
                    with patch.object(sm, "start_scrub", return_value=True):
                        with patch("profile_runner.time.sleep"):
                            with patch.dict(os.environ, env):
                                with capture_logs():
                                    rc = profile_runner.run_scrub_profile(
                                        profile, config, "/bin", session_log_file=log_path
                                    )
                self.assertEqual(rc, 0)
                with open(log_path) as fh:
                    lines = fh.read().splitlines()
                for needle in ("Scrub profile started on", "Scrub profile complete"):
                    hits = [line for line in lines if needle in line]
                    self.assertEqual(len(hits), 1, f"{needle!r} written {len(hits)}x: {hits}")
                    self.assertIn("profile_runner.py:", hits[0])
            finally:
                feature_config.SCRUB_STATE_PATH = orig_path

    def test_other_profile_locks_held_truth_table(self):
        """_other_profile_locks_held: held / free / stale / self."""
        import fcntl
        import json as json_mod

        with tempfile.TemporaryDirectory() as lock_dir:
            with patch.object(profile_runner, "PROFILE_LOCK_DIR", lock_dir):
                # Empty (or missing) directory: nothing held.
                self.assertFalse(profile_runner._other_profile_locks_held())

                # Foreign lock file, unlocked: not held.
                free_path = os.path.join(lock_dir, "free.lock")
                with open(free_path, "w") as fh:
                    fh.write(json_mod.dumps({"pid": 999999}) + "\n")
                self.assertFalse(profile_runner._other_profile_locks_held())

                # Held by a foreign holder (this test process holds the lock
                # on its own fd; the probe's fresh fd must fail against it).
                held_path = os.path.join(lock_dir, "held.lock")
                with open(held_path, "w") as fh:
                    fh.write(json_mod.dumps({"pid": 999999}) + "\n")
                fd = os.open(held_path, os.O_RDWR)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    self.assertTrue(profile_runner._other_profile_locks_held())
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                    os.close(fd)

                # Metadata naming THIS pid is skipped even when locked.
                self_path = os.path.join(lock_dir, "self.lock")
                with open(self_path, "w") as fh:
                    fh.write(json_mod.dumps({"pid": os.getpid()}) + "\n")
                fd = os.open(self_path, os.O_RDWR)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    self.assertFalse(profile_runner._other_profile_locks_held())
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                    os.close(fd)

                # Unparseable metadata, unlocked: not held.
                stale_path = os.path.join(lock_dir, "stale.lock")
                with open(stale_path, "w") as fh:
                    fh.write("not json\n")
                self.assertFalse(profile_runner._other_profile_locks_held())


class TestRunStepList(unittest.TestCase):
    def test_stops_on_abort_code_nine(self):
        """A step returning 9 (user/lock abort) halts the step list."""
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.side_effect = [
                _mock_popen_process(rc=9),
                _mock_popen_process(rc=0),
            ]
            with capture_logs() as logs:
                rc = profile_runner._run_step_list(
                    [
                        BashStep(["false"], "Step 1", fatal=False),
                        BashStep(["true"], "Step 2", fatal=False),
                    ]
                )
        self.assertEqual(rc, 9)
        self.assertEqual(mock_popen.call_count, 1)
        self.assertTrue(any("FATAL: Operation aborted due to lock conflict" in msg for msg in logs))

    def test_run_command_sets_headless_env(self):
        """A headless run stamps ZFSUTILITIES_HEADLESS=Y on its subprocesses."""
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(rc=0)
            profile_runner._run_command(BashStep(["echo", "hello"], "Say hello"))
        call_kwargs = mock_popen.call_args[1]
        self.assertEqual(call_kwargs["env"]["ZFSUTILITIES_HEADLESS"], "Y")
        # Nothing can answer a headless step, so it gets no stdin to wait on.
        self.assertIs(call_kwargs["stdin"], subprocess.DEVNULL)

    def test_run_command_sets_headless_lock_wait_env(self):
        """profile_runner exports ZFSLOCK_HEADLESS_WAIT_SECONDS for bash steps."""
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(rc=0)
            profile_runner._run_command(BashStep(["echo", "hello"], "Say hello"))
        call_kwargs = mock_popen.call_args[1]
        self.assertEqual(
            call_kwargs["env"]["ZFSLOCK_HEADLESS_WAIT_SECONDS"],
            str(profile_runner.HEADLESS_LOCK_WAIT_SECONDS),
        )

    def test_run_command_headless_lock_wait_env_overridable(self):
        """ZFSUTILITIES_HEADLESS_LOCK_WAIT_SECONDS overrides the default wait."""
        with patch.object(profile_runner, "HEADLESS_LOCK_WAIT_SECONDS", 123):
            with patch("profile_runner.subprocess.Popen") as mock_popen:
                mock_popen.return_value = _mock_popen_process(rc=0)
                profile_runner._run_command(BashStep(["echo", "hello"], "Say hello"))
        call_kwargs = mock_popen.call_args[1]
        self.assertEqual(call_kwargs["env"]["ZFSLOCK_HEADLESS_WAIT_SECONDS"], "123")

    def test_run_command_names_the_profile_as_the_lock_caller(self):
        """Steps take their dataset locks in the profile's name."""
        with patch.object(profile_runner, "_lock_caller", "root-backup-dailybackup"):
            with patch("profile_runner.subprocess.Popen") as mock_popen:
                mock_popen.return_value = _mock_popen_process(rc=0)
                profile_runner._run_command(BashStep(["echo", "hello"], "Say hello"))
        call_kwargs = mock_popen.call_args[1]
        self.assertEqual(call_kwargs["env"]["ZFSLOCK_CALLER"], "root-backup-dailybackup")

    def test_run_command_sends_no_caller_outside_a_profile_run(self):
        """Without a run in progress no caller reaches the step environment."""
        with (
            patch.object(profile_runner, "_lock_caller", None),
            patch.dict(os.environ),
            patch("profile_runner.subprocess.Popen") as mock_popen,
        ):
            os.environ.pop("ZFSLOCK_CALLER", None)
            mock_popen.return_value = _mock_popen_process(rc=0)
            profile_runner._run_command(BashStep(["echo", "hello"], "Say hello"))
        call_kwargs = mock_popen.call_args[1]
        self.assertNotIn("ZFSLOCK_CALLER", call_kwargs["env"])

    def test_run_command_streams_merged_stdout_stderr(self):
        """_run_command merges stdout/stderr and writes each line in order."""
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(stdout="stdout-line\nstderr-line\n", rc=0)
            with patch("session_log.write_raw_line") as mock_write:
                rc = profile_runner._run_command(
                    BashStep(["echo", "hello"], "Say hello"),
                    session_log_file="/tmp/test.log",
                )
        self.assertEqual(rc, 0)
        self.assertEqual(mock_popen.call_args[1]["stderr"], subprocess.STDOUT)
        self.assertEqual(mock_write.call_count, 2)
        self.assertEqual(mock_write.call_args_list[0][0][1], "stdout-line")
        self.assertEqual(mock_write.call_args_list[1][0][1], "stderr-line")

    def test_run_command_suppresses_pv_lines_from_session_log(self):
        """pv progress lines are emitted on stderr but not written to the log."""
        pv_line = (
            " 253MiB 0:00:05 [47.2MiB/s] [=========>                           ] 21% ETA 0:00:18"
        )
        normal_line = "INFO: Step finished"
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(
                stdout=f"{pv_line}\n{normal_line}\n", rc=0
            )
            with (
                patch("session_log.write_raw_line") as mock_write,
                patch("sys.stderr", new_callable=io.StringIO) as mock_stderr,
            ):
                rc = profile_runner._run_command(
                    BashStep(["bash", "-c", "send-receive"], "zfs send/receive"),
                    session_log_file="/tmp/test.log",
                )
        self.assertEqual(rc, 0)
        self.assertEqual(mock_write.call_count, 1)
        self.assertEqual(mock_write.call_args[0][1], normal_line)
        stderr_output = mock_stderr.getvalue()
        self.assertIn(pv_line, stderr_output)
        self.assertIn(normal_line, stderr_output)

    def test_passes_command_list_not_description(self):
        """Ensure _run_step_list passes the command list to subprocess.Popen,
        not the description string (regression test for the swapped-tuple bug)."""
        steps = [
            BashStep(["echo", "hello"], "Say hello", fatal=True),
            BashStep(["ssh", "root@host", "true"], "[host] run true", fatal=False),
        ]
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.side_effect = [
                _mock_popen_process(rc=0),
                _mock_popen_process(rc=0),
            ]
            rc = profile_runner._run_step_list(steps)
        self.assertEqual(rc, 0)
        self.assertEqual(mock_popen.call_count, 2)
        # First call: command must be the list, not the description
        first_cmd = mock_popen.call_args_list[0][0][0]
        self.assertEqual(first_cmd, ["echo", "hello"])
        # Second call: command must be the list
        second_cmd = mock_popen.call_args_list[1][0][0]
        self.assertEqual(second_cmd, ["ssh", "root@host", "true"])

    def test_non_fatal_step_continues(self):
        """A non-fatal step failure logs a warning and continues."""
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.side_effect = [
                _mock_popen_process(stdout="host down", rc=255),
                _mock_popen_process(rc=0),
            ]
            with capture_logs() as logs:
                rc = profile_runner._run_step_list(
                    [
                        BashStep(["rsync", "a", "b"], "rsync a -> b", fatal=False),
                        BashStep(["true"], "Step 2", fatal=True),
                    ]
                )
        self.assertEqual(rc, 255)
        self.assertEqual(mock_popen.call_count, 2)
        self.assertTrue(any("Step exited with rc=255" in msg for msg in logs))

    def test_fatal_step_stops_list(self):
        """A fatal step failure aborts the remaining step list."""
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.side_effect = [
                _mock_popen_process(stdout="boom", rc=1),
                _mock_popen_process(rc=0),
            ]
            with capture_logs() as logs:
                rc = profile_runner._run_step_list(
                    [
                        BashStep(["bash", "-c", "send-receive"], "zfs send/receive", fatal=True),
                        BashStep(["true"], "Step 2", fatal=True),
                    ]
                )
        self.assertEqual(rc, 1)
        self.assertEqual(mock_popen.call_count, 1)
        self.assertTrue(any("Step exited with rc=1" in msg for msg in logs))
        self.assertTrue(any("FATAL: Aborting run because step failed" in msg for msg in logs))


class TestRunModes(unittest.TestCase):
    """One rule: a run is interactive when it has an answer channel, headless
    otherwise, and a headless step gets no stdin to wait on."""

    def _popen_kwargs(self):
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(rc=0)
            profile_runner._run_command(BashStep(["echo", "hello"], "Say hello"))
        return mock_popen.call_args[1]

    def test_headless_run_stamps_headless_and_denies_stdin(self):
        with patch.object(profile_runner, "_run_is_interactive", return_value=False):
            kwargs = self._popen_kwargs()
        self.assertEqual(kwargs["env"]["ZFSUTILITIES_HEADLESS"], "Y")
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(
            kwargs["env"]["ZFSLOCK_HEADLESS_WAIT_SECONDS"],
            str(profile_runner.HEADLESS_LOCK_WAIT_SECONDS),
        )
        self.assertNotIn("ZFSUTILITIES_UNATTENDED_MARKER", kwargs["env"])
        self.assertNotIn("ZFSUTILITIES_INPUT_HOLD_TIMEOUT", kwargs["env"])

    def test_attached_run_passes_the_channel_and_the_bound(self):
        """Run Now: the step inherits the answer channel and carries the bound."""
        marker = "/run/x/profile.unattended"
        with (
            patch.dict(os.environ, {"ZFSUTILITIES_INPUT_HOLD": "Y"}),
            patch.object(profile_runner, "_unattended_marker", marker),
        ):
            kwargs = self._popen_kwargs()
        self.assertNotIn("ZFSUTILITIES_HEADLESS", kwargs["env"])
        self.assertIsNone(kwargs["stdin"])
        self.assertEqual(kwargs["env"]["ZFSUTILITIES_UNATTENDED_MARKER"], marker)
        self.assertEqual(
            kwargs["env"]["ZFSUTILITIES_INPUT_HOLD_TIMEOUT"],
            str(profile_runner.INPUT_HOLD_TIMEOUT),
        )
        self.assertEqual(
            kwargs["env"]["ZFSLOCK_HEADLESS_WAIT_SECONDS"],
            str(profile_runner.HEADLESS_LOCK_WAIT_SECONDS),
        )

    def test_terminal_run_passes_the_channel_without_the_bound(self):
        """A real terminal is an answer channel; only Run Now carries a bound."""
        with patch.object(profile_runner, "_run_is_interactive", return_value=True):
            kwargs = self._popen_kwargs()
        self.assertNotIn("ZFSUTILITIES_HEADLESS", kwargs["env"])
        self.assertIsNone(kwargs["stdin"])
        self.assertNotIn("ZFSUTILITIES_UNATTENDED_MARKER", kwargs["env"])
        self.assertNotIn("ZFSUTILITIES_INPUT_HOLD_TIMEOUT", kwargs["env"])

    def test_run_is_interactive_follows_the_answer_channel(self):
        closed = MagicMock()
        closed.isatty.side_effect = ValueError("I/O operation on closed file")

        def rule(hold, stdin):
            with patch.dict(os.environ):
                os.environ.pop("ZFSUTILITIES_INPUT_HOLD", None)
                if hold is not None:
                    os.environ["ZFSUTILITIES_INPUT_HOLD"] = hold
                with patch("sys.stdin", stdin):
                    return profile_runner._run_is_interactive()

        cases = [
            ("Y", SimpleNamespace(isatty=lambda: False), True),
            ("", SimpleNamespace(isatty=lambda: True), True),
            (None, SimpleNamespace(isatty=lambda: True), True),
            (None, SimpleNamespace(isatty=lambda: False), False),
            ("", SimpleNamespace(isatty=lambda: False), False),
            (None, None, False),
            (None, closed, False),
        ]
        for hold, stdin, expected in cases:
            with self.subTest(hold=hold, expected=expected):
                self.assertEqual(rule(hold, stdin), expected)

    def test_input_hold_timeout_env_parsing(self):
        cases = [(None, 600), ("30", 30), ("0", 0), ("-5", 0), ("soon", 0)]
        for raw, expected in cases:
            with self.subTest(raw=raw), patch.dict(os.environ):
                os.environ.pop("ZFSUTILITIES_INPUT_HOLD_TIMEOUT", None)
                if raw is not None:
                    os.environ["ZFSUTILITIES_INPUT_HOLD_TIMEOUT"] = raw
                self.assertEqual(profile_runner._input_hold_timeout_from_env(), expected)

    def test_abort_code_nine_message_names_the_interactive_causes(self):
        with (
            patch.object(profile_runner, "_run_is_interactive", return_value=True),
            patch("profile_runner.subprocess.Popen") as mock_popen,
        ):
            mock_popen.return_value = _mock_popen_process(rc=9)
            with capture_logs() as logs:
                rc = profile_runner._run_step_list([BashStep(["true"], "Step 1", fatal=False)])
        self.assertEqual(rc, 9)
        self.assertTrue(any("closed input channel" in msg for msg in logs))
        self.assertFalse(any("in headless mode" in msg for msg in logs))


class TestInputMarkerRelay(unittest.TestCase):
    """Held-question markers reach the launcher's stderr and never the log."""

    def _run(self, stdout):
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(stdout=stdout, rc=0)
            with (
                patch("session_log.write_raw_line") as mock_write,
                patch("sys.stderr", new_callable=io.StringIO) as mock_stderr,
                capture_logs() as logs,
            ):
                rc = profile_runner._run_command(
                    BashStep(["bash", "-c", "send-receive"], "zfs send/receive"),
                    session_log_file="/tmp/test.log",
                )
        written = [call[0][1] for call in mock_write.call_args_list]
        return rc, written, mock_stderr.getvalue(), logs

    def test_markers_are_relayed_and_explained_in_plain_lines(self):
        rc, written, stderr_output, logs = self._run(
            "ZFSU-INPUT-REQ|u1|Choice [W/R/S/A/F]: \nZFSU-INPUT-ACK|u1\nINFO: plain line\n"
        )
        self.assertEqual(rc, 0)
        # The launcher gets the markers on stderr; the session log gets one
        # plain line per event instead.
        self.assertIn("ZFSU-INPUT-REQ|u1|Choice [W/R/S/A/F]: ", stderr_output)
        self.assertIn("ZFSU-INPUT-ACK|u1", stderr_output)
        self.assertEqual(
            written,
            ["INFO: Waiting on the operator: Choice [W/R/S/A/F]: ", "INFO: plain line"],
        )
        self.assertTrue(any("VERB: Operator answered" in msg for msg in logs))

    def test_unanswered_release_adds_no_answer_line(self):
        """The step's own WARN reports an unanswered question; nothing else does."""
        rc, written, _, logs = self._run(
            "ZFSU-INPUT-REQ|u1|Press enter to continue.\nZFSU-INPUT-ACK|u1|unanswered\n"
        )
        self.assertEqual(rc, 0)
        self.assertEqual(written, ["INFO: Waiting on the operator: Press enter to continue."])
        self.assertFalse(any("Operator answered" in msg for msg in logs))

    def test_markers_stay_out_of_the_rsync_diagnosis(self):
        vanished = 'file has vanished: "/src/foo"'
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(
                stdout=f"ZFSU-INPUT-REQ|u1|Q\n{vanished}\n", rc=24
            )
            with patch("profile_runner._diagnose_rsync_failure", return_value="") as diagnosis:
                rc = profile_runner._run_command(
                    BashStep(["rsync", "a", "b"], "rsync", is_rsync=True)
                )
        self.assertEqual(rc, 24)
        captured = diagnosis.call_args[0][1]
        self.assertIn(vanished, captured)
        self.assertNotIn("ZFSU-INPUT-REQ|u1|Q", captured)


class TestUnattendedMarkerLifecycle(unittest.TestCase):
    def test_marker_is_the_lock_s_sibling(self):
        self.assertEqual(
            profile_runner._unattended_marker_path("/run/locks/p.lock"),
            "/run/locks/p.unattended",
        )

    def test_reset_clears_a_stale_marker_and_tolerates_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = os.path.join(tmp, "p.lock")
            marker = profile_runner._unattended_marker_path(lock_path)
            Path(marker).touch()
            self.assertEqual(profile_runner._reset_unattended_marker(lock_path), marker)
            self.assertFalse(os.path.exists(marker))
            self.assertEqual(profile_runner._reset_unattended_marker(lock_path), marker)

    def test_release_removes_the_marker_with_the_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = os.path.join(tmp, "p.lock")
            marker = profile_runner._unattended_marker_path(lock_path)
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
            Path(marker).touch()
            profile_runner.release_profile_lock(fd, lock_path)
            self.assertFalse(os.path.exists(lock_path))
            self.assertFalse(os.path.exists(marker))


class TestAnswerChannelProof(unittest.TestCase):
    """The real _run_command under a real pseudo-terminal, in a child process.

    The child imports profile_runner and runs one bash step through
    _run_command, so the step's stdin is whatever the answer-channel rule
    gives it.  Attached: the step holds a question and the answer written to
    the terminal reaches it.  Headless: there is nothing to wait on.
    """

    _BOUND = 60

    _STEP = """\
source "$REPO/bin/bashinit"
[[ -t 0 ]] && echo "STDIN-IS-TTY" || echo "STDIN-NOT-TTY"
[[ -n "${ZFSUTILITIES_HEADLESS:-}" ]] && echo "HEADLESS-SET" || echo "HEADLESS-UNSET"
echo "BOUND=${ZFSUTILITIES_INPUT_HOLD_TIMEOUT:-unset} \
MARKER=${ZFSUTILITIES_UNATTENDED_MARKER:-unset}"
ask_line "Pick one: " choice
echo "ANSWER=$choice"
"""

    def _run(self, attached):
        tmp = tempfile.TemporaryDirectory()
        marker = os.path.join(tmp.name, "profile.unattended")
        repo = os.path.dirname(os.path.dirname(os.path.abspath(profile_runner.__file__)))
        sandbox = {
            "REPO": repo,
            "ZFSUTILITIES_LOG_DIR": os.path.join(tmp.name, "logs"),
            "ZFSUTILITIES_STATE_DIR": os.path.join(tmp.name, "state"),
            "ZFSUTILITIES_LOCK_DIR": os.path.join(tmp.name, "locks"),
            "ZFSUTILITIES_PROFILE_LOCK_DIR": os.path.join(tmp.name, "plocks"),
        }
        driver = textwrap.dedent(
            f"""\
            import os
            import sys
            sys.path.insert(0, {os.path.join(repo, "python")!r})
            import profile_runner
            from command_builders import BashStep
            if {attached!r}:
                os.environ["ZFSUTILITIES_INPUT_HOLD"] = "Y"
                profile_runner._unattended_marker = {marker!r}
            rc = profile_runner._run_command(
                BashStep(["bash", "-c", {self._STEP!r}], "prompt step")
            )
            sys.exit(rc)
            """
        )
        env = os.environ.copy()
        env.update(sandbox)
        if attached:
            env["ZFSUTILITIES_INPUT_HOLD_TIMEOUT"] = "30"
        deadline = time.monotonic() + self._BOUND
        master_fd = None
        proc = None
        try:
            if attached:
                master_fd, slave_fd = input_channel.open_silent_pty()
                stdin = slave_fd
            else:
                stdin = subprocess.DEVNULL
            try:
                proc = subprocess.Popen(
                    [sys.executable, "-c", driver],
                    stdin=stdin,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=env,
                )
            finally:
                if attached:
                    os.close(slave_fd)
            output = self._read_until(proc, b"|Pick one: ", deadline)
            if attached:
                os.write(master_fd, b"S\n")
            output += self._read_until(proc, None, deadline)
            rc = proc.wait(timeout=max(1, deadline - time.monotonic()))
            return output, rc, marker
        finally:
            # A child that outlived its bound is a hang: never leave it behind.
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
            if master_fd is not None:
                os.close(master_fd)
            tmp.cleanup()

    @staticmethod
    def _read_until(proc, needle, deadline):
        """Read the child's merged output until *needle*, EOF, or *deadline*.

        A None *needle* reads to EOF.  Every wait is bounded.
        """
        fd = proc.stdout.fileno()
        os.set_blocking(fd, False)
        chunks = []
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.2)
            if not ready:
                continue
            data = os.read(fd, 4096)
            if not data:
                break
            chunks.append(data)
            if needle is not None and needle in b"".join(chunks):
                break
        return b"".join(chunks).decode("utf-8", errors="replace")

    def test_attached_step_holds_a_question_and_gets_the_typed_answer(self):
        output, rc, marker = self._run(attached=True)
        self.assertEqual(rc, 0, output)
        for needle in (
            "STDIN-IS-TTY",
            "HEADLESS-UNSET",
            "BOUND=30",
            f"MARKER={marker}",
            "ZFSU-INPUT-REQ|",
            "ANSWER=S",
        ):
            self.assertIn(needle, output)

    def test_headless_step_has_nothing_to_wait_on(self):
        output, rc, _ = self._run(attached=False)
        self.assertEqual(rc, 0, output)
        for needle in ("STDIN-NOT-TTY", "HEADLESS-SET", "BOUND=unset", "MARKER=unset"):
            self.assertIn(needle, output)
        # EOF answers the question at once, so the run cannot stall on it.
        self.assertIn("ANSWER=", output)
        self.assertNotIn("ZFSU-INPUT-", output)


class TestLauncherGone(unittest.TestCase):
    """The run's record survives a launcher that goes away, in a child process.

    The GUI reads a Run Now run through the runner's stderr. When the GUI
    dies that pipe breaks, and the terminal the step's question waits on
    goes with it. The runner must then write nothing more to its streams,
    keep draining the step into the session log, and return the step's
    status, so the run ends with a record instead of vanishing.
    """

    _BOUND = 60

    _PREAMBLE = """\
import json
import os
import sys
sys.path.insert(0, {python!r})
import profile_runner
from command_builders import BashStep
os.environ["ZFSUTILITIES_INPUT_HOLD"] = "Y"
os.environ["ZFSUTILITIES_LOG_FILE"] = {log!r}
"""

    _LINES = "echo one; echo two >&2; echo three"

    _QUESTION_STEP = """\
source "$REPO/bin/bashinit"
ask_line "Pick one: " choice
echo "ANSWER=$choice"
"""

    def _sandbox(self, tmp):
        repo = os.path.dirname(os.path.dirname(os.path.abspath(profile_runner.__file__)))
        env = os.environ.copy()
        env.pop("ZFSUTILITIES_MSG_LEVEL", None)
        env.update(
            {
                "REPO": repo,
                "ZFSUTILITIES_LOG_DIR": os.path.join(tmp, "logs"),
                "ZFSUTILITIES_STATE_DIR": os.path.join(tmp, "state"),
                "ZFSUTILITIES_LOCK_DIR": os.path.join(tmp, "locks"),
                "ZFSUTILITIES_PROFILE_LOCK_DIR": os.path.join(tmp, "plocks"),
            }
        )
        return repo, env

    def test_relay_keeps_logging_when_stderr_is_a_dead_pipe(self):
        """Nobody reads the runner's stderr from the start: nothing is lost."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo, env = self._sandbox(tmp.name)
        log = os.path.join(tmp.name, "session.log")
        result = os.path.join(tmp.name, "result.json")
        driver = self._PREAMBLE.format(python=os.path.join(repo, "python"), log=log)
        driver += f"LINES = {self._LINES!r}\nRESULT = {result!r}\n" + textwrap.dedent(
            """
            rcs = [
                profile_runner._run_command(
                    BashStep(["bash", "-c", LINES], "lines step"),
                    session_log_file=LOG,
                ),
                profile_runner._run_command(
                    BashStep(["bash", "-c", "echo four"], "second step"),
                    session_log_file=LOG,
                ),
            ]
            with open(RESULT, "w") as fh:
                json.dump(
                    {
                        "rcs": rcs,
                        "fd1": os.readlink("/proc/self/fd/1"),
                        "fd2": os.readlink("/proc/self/fd/2"),
                    },
                    fh,
                )
            """
        )
        driver = f"LOG = {log!r}\n" + driver
        # The child's stderr is a pipe with no reader, as it is once the
        # GUI that started the run is gone.
        read_end, write_end = os.pipe()
        os.close(read_end)
        try:
            proc = subprocess.run(
                [sys.executable, "-c", driver],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=write_end,
                env=env,
                timeout=self._BOUND,
                check=False,
            )
        finally:
            os.close(write_end)
        self.assertEqual(proc.returncode, 0)
        with open(result) as fh:
            outcome = json.load(fh)
        self.assertEqual(outcome["rcs"], [0, 0])
        self.assertEqual(outcome["fd1"], os.devnull)
        self.assertEqual(outcome["fd2"], os.devnull)
        with open(log) as fh:
            content = fh.read()
        for needle in (
            "INFO: lines step",
            "one",
            "two",
            "three",
            "INFO: second step",
            "four",
        ):
            self.assertIn(needle, content)
        self.assertEqual(content.count("WARN: The GUI that launched this run is gone"), 1)

    def test_gone_gui_mid_question_leaves_a_complete_record(self):
        """The shape of a GUI killed while a question is held.

        Every step is a session leader, so the kernel hangs it up with its
        terminal before any read can fail. The runner names that, and the
        run ends as a closed answer channel with the record complete.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo, env = self._sandbox(tmp.name)
        log = os.path.join(tmp.name, "session.log")
        driver = (
            f"LOG = {log!r}\n"
            + self._PREAMBLE.format(python=os.path.join(repo, "python"), log=log)
            + textwrap.dedent(
                f"""
            rc = profile_runner._run_command(
                BashStep(["bash", "-c", {self._QUESTION_STEP!r}], "prompt step"),
                session_log_file=LOG,
            )
            sys.exit(rc)
            """
            )
        )
        deadline = time.monotonic() + self._BOUND
        master_fd = slave_fd = read_end = write_end = None
        proc = None
        try:
            master_fd, slave_fd = input_channel.open_silent_pty()
            read_end, write_end = os.pipe()
            try:
                proc = subprocess.Popen(
                    [sys.executable, "-c", driver],
                    stdin=slave_fd,
                    stdout=subprocess.DEVNULL,
                    stderr=write_end,
                    env=env,
                )
            finally:
                os.close(slave_fd)
            self._read_until(read_end, b"|Pick one: ", deadline)
            # The GUI dies: its end of the runner's stderr, and its end of
            # the step's terminal, close together.
            os.close(read_end)
            read_end = None
            os.close(master_fd)
            master_fd = None
            rc = proc.wait(timeout=max(1, deadline - time.monotonic()))
        finally:
            if proc is not None and proc.poll() is None:
                # A child that outlived its bound is a hang: never leave it behind.
                proc.kill()
                proc.wait()
            for fd in (master_fd, read_end, write_end):
                if fd is not None:
                    os.close(fd)
        with open(log) as fh:
            content = fh.read()
        self.assertEqual(rc, 9, content)
        for needle in (
            "INFO: prompt step",
            "INFO: Waiting on the operator: Pick one: ",
            "WARN: The GUI that launched this run is gone",
            "FATAL: Step ended on hangup; its terminal is gone",
            "WARN: Step exited with rc=9",
        ):
            self.assertIn(needle, content)

    def test_gone_gui_is_noticed_when_a_quiet_step_ends(self):
        """The step prints nothing after the GUI dies: its end still notices."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo, env = self._sandbox(tmp.name)
        log = os.path.join(tmp.name, "session.log")
        result = os.path.join(tmp.name, "result.json")
        driver = (
            f"LOG = {log!r}\nRESULT = {result!r}\n"
            + self._PREAMBLE.format(python=os.path.join(repo, "python"), log=log)
            + textwrap.dedent(
                """
            rc = profile_runner._run_command(
                BashStep(["bash", "-c", "cat"], "quiet step"),
                session_log_file=LOG,
            )
            with open(RESULT, "w") as fh:
                json.dump({"rc": rc, "fd2": os.readlink("/proc/self/fd/2")}, fh)
            """
            )
        )
        deadline = time.monotonic() + self._BOUND
        read_end, write_end = os.pipe()
        # The step's stdin: the test holds the write end, so the step (cat)
        # ends exactly when the test closes it. Nothing waits on a clock.
        step_read, step_write = os.pipe()
        proc = subprocess.Popen(
            [sys.executable, "-c", driver],
            stdin=step_read,
            stdout=subprocess.DEVNULL,
            stderr=write_end,
            env=env,
        )
        os.close(write_end)
        os.close(step_read)
        try:
            # The runner has started its step and said so; now the GUI dies.
            self._read_until(read_end, b"DEBUG: bash -c cat", deadline)
            os.close(read_end)
            read_end = None
            # The quiet step ends with nothing more to relay.
            os.close(step_write)
            step_write = None
            rc = proc.wait(timeout=max(1, deadline - time.monotonic()))
        finally:
            if proc.poll() is None:
                # A child that outlived its bound is a hang: never leave it behind.
                proc.kill()
                proc.wait()
            for fd in (read_end, step_write):
                if fd is not None:
                    os.close(fd)
        self.assertEqual(rc, 0)
        with open(result) as fh:
            outcome = json.load(fh)
        self.assertEqual((outcome["rc"], outcome["fd2"]), (0, os.devnull))
        with open(log) as fh:
            content = fh.read()
        self.assertIn("INFO: quiet step", content)
        self.assertEqual(content.count("WARN: The GUI that launched this run is gone"), 1)

    @staticmethod
    def _read_until(fd, needle, deadline):
        """Read *fd* until *needle* appears, EOF, or *deadline*."""
        os.set_blocking(fd, False)
        seen = b""
        while needle not in seen:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"no {needle!r} within the bound; got {seen!r}")
            ready, _, _ = select.select([fd], [], [], min(0.5, remaining))
            if not ready:
                continue
            data = os.read(fd, 4096)
            if not data:
                raise AssertionError(f"EOF before {needle!r}; got {seen!r}")
            seen += data


class TestRsyncFailureDiagnosisInProfileRunner(unittest.TestCase):
    """profile_runner logs human-readable explanations for failed rsync steps."""

    def test_vanished_source_files_rc_24(self):
        """rc=24 is described as vanished source files."""
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(
                stdout='file has vanished: "/src/foo"\n',
                rc=24,
            )
            with capture_logs() as logs:
                rc = profile_runner._run_command(
                    BashStep(["rsync", "a", "b"], "rsync a -> b", is_rsync=True)
                )
        self.assertEqual(rc, 24)
        self.assertTrue(any("Step exited with rc=24" in msg for msg in logs))
        self.assertTrue(
            any("vanished" in msg.lower() or "partial transfer" in msg.lower() for msg in logs)
        )

    def test_connection_refused_diagnosis(self):
        """SSH connection failures are diagnosed from stderr content."""
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(
                stdout="ssh: connect to host tweety port 22: Connection refused\n",
                rc=255,
            )
            with capture_logs() as logs:
                rc = profile_runner._run_command(
                    BashStep(["rsync", "a", "b"], "rsync a -> b", is_rsync=True)
                )
        self.assertEqual(rc, 255)
        self.assertTrue(any("connection refused" in msg.lower() for msg in logs))

    def test_non_rsync_step_does_not_diagnose(self):
        """Non-rsync steps only log the raw return code."""
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(stdout="boom", rc=24)
            with capture_logs() as logs:
                rc = profile_runner._run_command(
                    BashStep(["bash", "-c", "exit 24"], "non-rsync step", is_rsync=False)
                )
        self.assertEqual(rc, 24)
        self.assertTrue(any("Step exited with rc=24" in msg for msg in logs))
        self.assertFalse(any("vanished" in msg.lower() for msg in logs))
        self.assertFalse(any("partial transfer" in msg.lower() for msg in logs))


class TestDryRunProfiles(unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Managed-pool scope: profile gates see the fixture pools as managed.
        patcher = patch.object(
            profile_runner, "_managed_pools", return_value=set(MANAGED_FIXTURE_POOLS)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_backup_dry_run_skips_rsync_and_scripts(self):
        with temp_config_dir():
            profile = {
                "dry_run": True,
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": "remote:/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [
                        {"source": "tank/src", "dest": "tank/dst", "active": True},
                    ],
                    "post_steps": {"run_retention": True, "remove_snapfile": True},
                    "pre_backup_script_enabled": True,
                    "pre_backup_script": "echo pre",
                    "post_backup_script_enabled": True,
                    "post_backup_script": "echo post",
                    "zfs_keys_path": "",
                    "zfs_keys_dest": "",
                },
            }
            config = {}
            with mock_subprocess():
                with patch("profile_runner.subprocess.Popen") as mock_popen:
                    mock_popen.side_effect = lambda *a, **kw: _mock_popen_process(rc=0)
                    with capture_logs() as logs:
                        rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            self.assertTrue(any("Dry run mode enabled" in msg for msg in logs))
            self.assertTrue(any("Would rsync remote:/src -> /dst" in msg for msg in logs))
            self.assertTrue(any("Would run pre-backup command" in msg for msg in logs))
            self.assertTrue(any("Would run post-backup command" in msg for msg in logs))
            self.assertTrue(any("Skipping snapfile cleanup" in msg for msg in logs))
            bash_scripts = [
                call[0][0][2]
                for call in mock_popen.call_args_list
                if call[0][0] and call[0][0][0] == "bash" and len(call[0][0]) > 2
            ]
            self.assertTrue(
                any("dryrun='Y'" in s for s in bash_scripts),
                "Expected at least one bash script with dryrun='Y'",
            )
            self.assertFalse(
                any("rsync" in s for s in bash_scripts),
                "Did not expect any rsync commands in dry-run mode",
            )

    def test_backup_dry_run_refuses_a_source_naming_a_user(self):
        # A dry run shows the refusal the real run would make, and does not
        # announce the pull as one it would make.
        with temp_config_dir():
            profile = {
                "dry_run": True,
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [
                        {"source": "alice@remote:/src", "dest": "/dst", "active": True},
                    ],
                    "send_receive_steps": [
                        {"source": "tank/src", "dest": "tank/dst", "active": True}
                    ],
                    "post_steps": {"run_retention": False, "remove_snapfile": False},
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                },
            }
            config = {}
            with mock_subprocess():
                with patch("profile_runner.subprocess.Popen") as mock_popen:
                    mock_popen.side_effect = lambda *a, **kw: _mock_popen_process(rc=0)
                    with capture_logs() as logs:
                        rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 11)
            self.assertTrue(any("names the user 'alice'" in msg for msg in logs))
            self.assertFalse(any("Would rsync alice@remote:/src" in msg for msg in logs))

    def test_offsite_dry_run_passed_to_command(self):
        with temp_config_dir():
            profile = {
                "dry_run": True,
                "config": {
                    "variables": {},
                    "offsite_pools": ["z40tb"],
                    "steps": [
                        {
                            "source": "tank/src",
                            "dest": "<offsite>/dst",
                            "active": True,
                        },
                    ],
                },
            }
            config = {
                "pools": [
                    {"name": "z40tb", "offsite_candidate": True},
                ],
            }
            with mock_subprocess() as m:
                m.add_zpool_list([{"name": "z40tb", "health": "ONLINE"}])
                with patch("profile_runner.subprocess.Popen") as mock_popen:
                    mock_popen.return_value = _mock_popen_process(rc=0)
                    with capture_logs() as logs:
                        rc = profile_runner.run_offsite_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            self.assertTrue(any("Dry run mode enabled" in msg for msg in logs))
            bash_scripts = [
                call[0][0][2]
                for call in mock_popen.call_args_list
                if call[0][0] and call[0][0][0] == "bash" and len(call[0][0]) > 2
            ]
            self.assertTrue(any("dryrun='Y'" in s for s in bash_scripts))

    def test_restore_dry_run_passed_to_command(self):
        profile = {
            "dry_run": True,
            "config": {
                "source": "tank/vm/100",
                "dest": "backup/vm/100",
                "variables": {},
            },
        }
        config = {}
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(rc=0)
            with capture_logs() as logs:
                rc = profile_runner.run_restore_profile(profile, config, "/bin")
        self.assertEqual(rc, 0)
        self.assertTrue(any("Dry run mode enabled" in msg for msg in logs))
        script = mock_popen.call_args[0][0][2]
        self.assertIn("dryrun='Y'", script)

    def test_retention_dry_run_passed_to_command(self):
        profile = {
            "dry_run": True,
            "config": {
                "prune_label": "dailybackup",
                "prune_pools": ["tank"],
            },
        }
        config = {}
        with patch("profile_runner.subprocess.Popen") as mock_popen:
            mock_popen.return_value = _mock_popen_process(rc=0)
            with capture_logs() as logs:
                rc = profile_runner.run_retention_profile(profile, config, "/bin")
        self.assertEqual(rc, 0)
        self.assertTrue(any("Dry run mode enabled" in msg for msg in logs))
        script = mock_popen.call_args[0][0][2]
        self.assertIn("dryrun='Y'", script)


class TestMainHistoryEntry(unittest.TestCase):
    """main() records the session log path in the history entry."""

    def _run_main(self, session_log_dir, runner_patch):
        profile = {
            "tab_type": "backup",
            "config": {"variables": {"label": "dailybackup"}},
        }
        with tempfile.TemporaryDirectory() as lock_dir:
            orig_lock_dir = profile_runner.PROFILE_LOCK_DIR
            profile_runner.PROFILE_LOCK_DIR = lock_dir
            try:
                with ExitStack() as stack:
                    stack.enter_context(
                        patch.object(sys, "argv", ["profile_runner.py", "run", "Daily"])
                    )
                    stack.enter_context(patch("profile_runner.load_profile", return_value=profile))
                    stack.enter_context(patch("profile_runner.load_config", return_value={}))
                    stack.enter_context(patch("profile_runner.prune_old_logs"))
                    mock_add = stack.enter_context(patch("profile_runner.add_history_entry"))
                    stack.enter_context(patch("session_log.write_session_trailer"))
                    stack.enter_context(patch("profile_runner.sys.exit"))
                    stack.enter_context(patch("session_log.SESSION_LOG_DIR", session_log_dir))
                    stack.enter_context(runner_patch)
                    profile_runner.main()
                return mock_add
            finally:
                profile_runner.PROFILE_LOCK_DIR = orig_lock_dir

    def test_main_records_log_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_add = self._run_main(
                tmpdir,
                patch("profile_runner.run_backup_profile", return_value=0),
            )
        mock_add.assert_called_once()
        entry = mock_add.call_args[0][0]
        self.assertIn("log_file", entry)
        self.assertTrue(entry["log_file"].startswith(tmpdir))

    def test_main_omits_log_file_when_creation_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            session_dir = os.path.join(tmpdir, "sessions")
            with patch("session_log.create_session_log_file", return_value=None):
                mock_add = self._run_main(
                    session_dir,
                    patch("profile_runner.run_backup_profile", return_value=0),
                )
        mock_add.assert_called_once()
        entry = mock_add.call_args[0][0]
        self.assertNotIn("log_file", entry)

    def test_main_names_the_profile_as_the_lock_caller_of_its_steps(self):
        """Every step a profile run spawns takes its locks in the profile's name."""
        self.addCleanup(setattr, profile_runner, "_lock_caller", None)
        seen_env = {}

        def run_steps(profile, config, parent_dir, session_log_file=None):
            with patch("profile_runner.subprocess.Popen") as mock_popen:
                mock_popen.return_value = _mock_popen_process(rc=0)
                profile_runner._run_command(BashStep(["echo", "hello"], "Say hello"))
            seen_env.update(mock_popen.call_args[1]["env"])
            return 0

        with tempfile.TemporaryDirectory() as tmpdir:
            self._run_main(
                tmpdir,
                patch("profile_runner.run_backup_profile", side_effect=run_steps),
            )
        self.assertEqual(seen_env.get("ZFSLOCK_CALLER"), "Daily")


class TestMainEarlyLogging(unittest.TestCase):
    """main() creates a session log before acquiring the lock so that early
    failures (missing profile, duplicate invocation) are recorded.
    """

    def _run_main_early_exit(self, session_log_dir, **patches):
        with tempfile.TemporaryDirectory() as lock_dir:
            orig_lock_dir = profile_runner.PROFILE_LOCK_DIR
            profile_runner.PROFILE_LOCK_DIR = lock_dir
            try:
                with ExitStack() as stack:
                    stack.enter_context(
                        patch.object(sys, "argv", ["profile_runner.py", "run", "Daily"])
                    )
                    stack.enter_context(patch("session_log.SESSION_LOG_DIR", session_log_dir))
                    stack.enter_context(patch("profile_runner.load_config", return_value={}))
                    stack.enter_context(patch("profile_runner.prune_old_logs"))
                    stack.enter_context(patch("profile_runner.add_history_entry"))
                    for target, kwargs in patches.items():
                        stack.enter_context(patch(target, **kwargs))
                    try:
                        profile_runner.main()
                    except SystemExit:
                        pass
            finally:
                profile_runner.PROFILE_LOCK_DIR = orig_lock_dir

    def test_missing_profile_creates_session_log(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("session_log.write_session_trailer") as mock_trailer:
                self._run_main_early_exit(
                    tmpdir,
                    **{
                        "profile_runner.load_profile": {"return_value": None},
                    },
                )
            log_files = [n for n in os.listdir(tmpdir) if n.endswith(".log")]
            self.assertEqual(len(log_files), 1)
            path = os.path.join(tmpdir, log_files[0])
            with open(path) as f:
                content = f.read()
            self.assertIn("FATAL: Profile not found: Daily", content)
            mock_trailer.assert_called_once()
            self.assertEqual(mock_trailer.call_args.kwargs.get("rc"), 1)

    def test_unknown_tab_type_logs_fatal(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            self._run_main_early_exit(
                tmpdir,
                **{
                    "profile_runner.load_profile": {
                        "return_value": {"tab_type": "bogus", "config": {}}
                    },
                },
            )
            log_files = [n for n in os.listdir(tmpdir) if n.endswith(".log")]
            self.assertEqual(len(log_files), 1)
            path = os.path.join(tmpdir, log_files[0])
            with open(path) as f:
                content = f.read()
            self.assertIn("FATAL: Unknown tab type: bogus", content)

    def test_lock_held_creates_session_log(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            profile = {
                "tab_type": "backup",
                "config": {"variables": {"label": "dailybackup"}},
            }

            def held_lock(*args, **kwargs):
                return None, os.path.join(tmpdir, "daily.lock")

            with patch("session_log.write_session_trailer") as mock_trailer:
                self._run_main_early_exit(
                    tmpdir,
                    **{
                        "profile_runner.load_profile": {"return_value": profile},
                        "profile_runner.acquire_profile_lock": {"side_effect": held_lock},
                    },
                )
            log_files = [n for n in os.listdir(tmpdir) if n.endswith(".log")]
            self.assertEqual(len(log_files), 1)
            path = os.path.join(tmpdir, log_files[0])
            with open(path) as f:
                content = f.read()
            self.assertIn("already running", content)
            self.assertIn("skipping duplicate invocation", content)
            mock_trailer.assert_called_once()
            self.assertEqual(mock_trailer.call_args.kwargs.get("rc"), 0)


class TestMainNotifications(unittest.TestCase):
    """main() reports run outcomes through notify_run_finished.

    Completed runs (success, failure, cancellation) and early failures
    (missing profile) notify; no-op skips (duplicate invocation, weekday
    ordinal) never do.
    """

    def _run_main(
        self,
        session_log_dir,
        patches=(),
        argv=None,
        profile=None,
        cancel_requested=False,
        patch_exit=True,
    ):
        """Run main() once with notify_run_finished patched; return the mock."""
        profile = profile or {
            "tab_type": "backup",
            "config": {"variables": {"label": "dailybackup"}},
        }
        argv = argv or ["profile_runner.py", "run", "Daily"]
        with tempfile.TemporaryDirectory() as lock_dir:
            orig_lock_dir = profile_runner.PROFILE_LOCK_DIR
            profile_runner.PROFILE_LOCK_DIR = lock_dir
            try:
                with ExitStack() as stack:
                    stack.enter_context(patch.object(sys, "argv", argv))
                    stack.enter_context(patch("profile_runner.load_profile", return_value=profile))
                    stack.enter_context(patch("profile_runner.load_config", return_value={}))
                    stack.enter_context(patch("profile_runner.prune_old_logs"))
                    stack.enter_context(patch("profile_runner.add_history_entry"))
                    stack.enter_context(patch("session_log.write_session_trailer"))
                    if patch_exit:
                        stack.enter_context(patch("profile_runner.sys.exit"))
                    stack.enter_context(patch("session_log.SESSION_LOG_DIR", session_log_dir))
                    stack.enter_context(patch("profile_runner.run_backup_profile", return_value=0))
                    stack.enter_context(patch("profile_runner._cancel_requested", cancel_requested))
                    mock_notify = stack.enter_context(patch("profile_runner.notify_run_finished"))
                    for target, kwargs in dict(patches).items():
                        stack.enter_context(patch(target, **kwargs))
                    try:
                        profile_runner.main()
                    except SystemExit:
                        pass
                return mock_notify
            finally:
                profile_runner.PROFILE_LOCK_DIR = orig_lock_dir

    def test_completed_success_notifies(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_notify = self._run_main(tmpdir)
        mock_notify.assert_called_once()
        kwargs = mock_notify.call_args.kwargs
        self.assertEqual(kwargs.get("result"), "success")
        self.assertEqual(kwargs.get("name"), "Daily")
        self.assertEqual(kwargs.get("run_type"), "backup")
        self.assertEqual(kwargs.get("rc"), 0)

    def test_failed_run_notifies(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_notify = self._run_main(
                tmpdir,
                patches={"profile_runner.run_backup_profile": {"return_value": 1}},
            )
        kwargs = mock_notify.call_args.kwargs
        self.assertEqual(kwargs.get("result"), "failed")
        self.assertEqual(kwargs.get("rc"), 1)

    def test_cancelled_run_notifies_as_cancelled(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_notify = self._run_main(tmpdir, cancel_requested=True)
        kwargs = mock_notify.call_args.kwargs
        self.assertEqual(kwargs.get("result"), "cancelled")
        self.assertEqual(kwargs.get("rc"), profile_runner.PROFILE_CANCELLED_RC)

    def test_missing_profile_notifies_failure(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_notify = self._run_main(
                tmpdir,
                patches={"profile_runner.load_profile": {"return_value": None}},
                patch_exit=False,
            )
        mock_notify.assert_called_once()
        kwargs = mock_notify.call_args.kwargs
        self.assertEqual(kwargs.get("result"), "failed")
        self.assertEqual(kwargs.get("rc"), 1)
        self.assertEqual(kwargs.get("name"), "Daily")

    def test_duplicate_invocation_skip_does_not_notify(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_notify = self._run_main(
                tmpdir,
                patches={
                    "profile_runner.acquire_profile_lock": {
                        "return_value": (None, os.path.join(tmpdir, "daily.lock"))
                    }
                },
                patch_exit=False,
            )
        mock_notify.assert_not_called()

    def test_lock_wait_cancel_notifies_cancelled(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_notify = self._run_main(
                tmpdir,
                patches={
                    "profile_runner.acquire_profile_lock": {
                        "return_value": (None, os.path.join(tmpdir, "daily.lock"))
                    }
                },
                cancel_requested=True,
                patch_exit=False,
            )
        mock_notify.assert_called_once()
        kwargs = mock_notify.call_args.kwargs
        self.assertEqual(kwargs.get("result"), "cancelled")
        self.assertEqual(kwargs.get("rc"), profile_runner.PROFILE_CANCELLED_RC)

    def test_unhandled_exception_notifies_failure(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_notify = self._run_main(
                tmpdir,
                patches={
                    "profile_runner.run_backup_profile": {"side_effect": RuntimeError("boom")}
                },
                patch_exit=False,
            )
        mock_notify.assert_called_once()
        kwargs = mock_notify.call_args.kwargs
        self.assertEqual(kwargs.get("result"), "failed")
        self.assertEqual(kwargs.get("rc"), 1)

    def test_weekday_ordinal_skip_does_not_notify(self):
        profile = {
            "tab_type": "backup",
            "cron": {"weekday": "2#2"},
            "config": {"variables": {"label": "dailybackup"}},
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_notify = self._run_main(
                tmpdir,
                patches={"profile_runner._check_weekday_ordinal": {"return_value": False}},
                argv=["profile_runner.py", "run", "Daily"],
                profile=profile,
                patch_exit=False,
            )
        mock_notify.assert_not_called()


class TestMainWeekdayOrdinalGate(unittest.TestCase):
    """main() applies the cron weekday-ordinal guard to scheduled runs only.

    --ignore-schedule (GUI Run Now, immediate CLI runs) bypasses the guard so
    the profile executes regardless of the day.
    """

    def _patch_now(self, year, month, day):
        dt = datetime(year, month, day)
        mock_datetime = MagicMock()
        mock_datetime.now.return_value = dt
        return patch.object(profile_runner, "datetime", mock_datetime)

    def _run_main(self, session_log_dir, argv, weekday):
        """Run main() once; return (runner mock, exit code, session log text)."""
        profile = {
            "tab_type": "backup",
            "cron": {"weekday": weekday},
            "config": {"variables": {"label": "dailybackup"}},
        }
        with tempfile.TemporaryDirectory() as lock_dir:
            orig_lock_dir = profile_runner.PROFILE_LOCK_DIR
            profile_runner.PROFILE_LOCK_DIR = lock_dir
            try:
                with ExitStack() as stack:
                    stack.enter_context(patch.object(sys, "argv", argv))
                    stack.enter_context(patch("profile_runner.load_profile", return_value=profile))
                    stack.enter_context(patch("profile_runner.load_config", return_value={}))
                    stack.enter_context(patch("profile_runner.prune_old_logs"))
                    stack.enter_context(patch("profile_runner.add_history_entry"))
                    stack.enter_context(patch("session_log.write_session_trailer"))
                    stack.enter_context(patch("session_log.SESSION_LOG_DIR", session_log_dir))
                    mock_runner = stack.enter_context(
                        patch("profile_runner.run_backup_profile", return_value=0)
                    )
                    try:
                        profile_runner.main()
                        code = None
                    except SystemExit as exc:
                        code = exc.code
            finally:
                profile_runner.PROFILE_LOCK_DIR = orig_lock_dir
        log_files = [n for n in os.listdir(session_log_dir) if n.endswith(".log")]
        self.assertEqual(len(log_files), 1)
        with open(os.path.join(session_log_dir, log_files[0])) as f:
            content = f.read()
        return mock_runner, code, content

    def test_ordinal_mismatch_without_flag_skips_profile(self):
        # 2025-01-04 is the first Saturday; "6#2" matches only the second.
        with tempfile.TemporaryDirectory() as tmpdir, self._patch_now(2025, 1, 4):
            mock_runner, code, content = self._run_main(
                tmpdir, ["profile_runner.py", "run", "Daily"], "6#2"
            )
        mock_runner.assert_not_called()
        self.assertEqual(code, 0)
        self.assertIn(
            "INFO: Skipping profile Daily: today does not match weekday ordinal '6#2'",
            content,
        )

    def test_ordinal_mismatch_with_ignore_schedule_runs_profile(self):
        with tempfile.TemporaryDirectory() as tmpdir, self._patch_now(2025, 1, 4):
            mock_runner, code, content = self._run_main(
                tmpdir, ["profile_runner.py", "run", "Daily", "--ignore-schedule"], "6#2"
            )
        mock_runner.assert_called_once()
        self.assertEqual(code, 0)
        self.assertIn(
            "VERB: Ignoring weekday ordinal '6#2' for profile Daily (--ignore-schedule)",
            content,
        )

    def test_ignore_schedule_plain_weekday_omits_bypass_message(self):
        # No ordinal in the weekday field: nothing to ignore, no VERB line.
        with tempfile.TemporaryDirectory() as tmpdir, self._patch_now(2025, 1, 4):
            mock_runner, code, content = self._run_main(
                tmpdir, ["profile_runner.py", "run", "Daily", "--ignore-schedule"], "*"
            )
        mock_runner.assert_called_once()
        self.assertEqual(code, 0)
        self.assertNotIn("Ignoring weekday ordinal", content)

    def test_bad_arguments_print_usage_and_exit_1(self):
        bad_argv = [
            ["profile_runner.py", "run", "Daily", "--bogus"],
            ["profile_runner.py", "run", "Daily", "extra"],
            ["profile_runner.py", "run"],
            ["profile_runner.py"],
        ]
        for argv in bad_argv:
            with self.subTest(argv=argv):
                with patch.object(sys, "argv", argv):
                    with redirect_stderr(io.StringIO()) as err:
                        with self.assertRaises(SystemExit) as cm:
                            profile_runner.main()
                self.assertEqual(cm.exception.code, 1)
                self.assertIn(
                    "Usage: profile_runner.py run <profile_name> [--ignore-schedule]",
                    err.getvalue(),
                )


class TestCheckWeekdayOrdinal(unittest.TestCase):
    def _patch_now(self, year, month, day):
        dt = datetime(year, month, day)
        mock_datetime = MagicMock()
        mock_datetime.now.return_value = dt
        return patch.object(profile_runner, "datetime", mock_datetime)

    def test_plain_weekday_always_matches(self):
        with self._patch_now(2025, 1, 18):
            self.assertTrue(profile_runner._check_weekday_ordinal("6"))

    def test_first_saturday_on_first_saturday(self):
        # 2025-01-04 is the first Saturday of January 2025.
        with self._patch_now(2025, 1, 4):
            self.assertTrue(profile_runner._check_weekday_ordinal("6#1"))

    def test_first_saturday_on_second_saturday(self):
        # 2025-01-11 is the second Saturday.
        with self._patch_now(2025, 1, 11):
            self.assertFalse(profile_runner._check_weekday_ordinal("6#1"))

    def test_last_saturday_on_last_saturday(self):
        # 2025-01-25 is the last Saturday of January 2025.
        with self._patch_now(2025, 1, 25):
            self.assertTrue(profile_runner._check_weekday_ordinal("6#L"))

    def test_last_saturday_on_non_last_saturday(self):
        # 2025-01-18 is not the last Saturday.
        with self._patch_now(2025, 1, 18):
            self.assertFalse(profile_runner._check_weekday_ordinal("6#L"))

    def test_list_of_ordinals(self):
        # 2025-01-11 is the second Saturday.
        with self._patch_now(2025, 1, 11):
            self.assertTrue(profile_runner._check_weekday_ordinal("6#2,4"))
            self.assertFalse(profile_runner._check_weekday_ordinal("6#1,3"))

    def test_invalid_ordinal_returns_false(self):
        with self._patch_now(2025, 1, 4):
            self.assertFalse(profile_runner._check_weekday_ordinal("*#1"))


class TestPauseScrubsInProfiles(unittest.TestCase):
    """pause_scrubs option issues zpool scrub -p / scrub around steps."""

    def setUp(self):
        super().setUp()
        # Managed-pool scope: profile gates see the fixture pools as managed.
        patcher = patch.object(
            profile_runner, "_managed_pools", return_value=set(MANAGED_FIXTURE_POOLS)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _zpool_status_text(self, state):
        if state == "scanning":
            return "  scan: scrub in progress since Mon Jun 29 12:00:00 2026\n    50% done\n"
        if state == "paused":
            return "  scan: scrub paused since Mon Jun 29 12:00:00 2026\n"
        return "  scan: none requested\n"

    def _status_handler(self, m, initial):
        status = dict(initial)

        def handler(cmd, **kwargs):
            if not cmd or cmd[0] != "zpool":
                return m._completed("")
            if len(cmd) >= 3 and cmd[1] == "status":
                pool = cmd[-1]
                return m._completed(self._zpool_status_text(status.get(pool, "none")))
            if len(cmd) >= 2 and cmd[1] == "scrub":
                if "-p" in cmd:
                    pool = cmd[-1]
                    status[pool] = "paused"
                else:
                    pool = cmd[-1]
                    status[pool] = "scanning"
                return m._completed("")
            return m._completed("")

        return handler

    def _scrub_commands(self, m):
        return [list(c[0]) for c in m.calls if c[0] and c[0][0] == "zpool" and "scrub" in c[0]]

    def test_backup_profile_pauses_and_resumes_scrubs(self):
        with temp_config_dir() as tmpdir:
            state_path = os.path.join(tmpdir, "scrub_state.json")
            with open(state_path, "w") as fh:
                fh.write("{}")
            profile = {
                "dry_run": False,
                "config": {
                    "pause_scrubs": True,
                    "variables": {"label": "dailybackup"},
                    "send_receive_steps": [
                        {"source": "src/a", "dest": "dst/b", "active": True},
                    ],
                    "pull_steps": [],
                    "post_steps": {
                        "run_retention": False,
                        "remove_snapfile": False,
                    },
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                    "zfs_keys_path": "",
                    "zfs_keys_dest": "",
                },
            }
            config = {}
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with mock_subprocess() as m:
                    m.add_zpool_list([{"name": "src"}, {"name": "dst"}])
                    m.set_command_handler(
                        r"^zpool (status|scrub) ",
                        self._status_handler(m, {"src": "scanning", "dst": "scanning"}),
                    )
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            scrub_cmds = self._scrub_commands(m)
            self.assertIn(["zpool", "scrub", "-p", "src"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "-p", "dst"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "src"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "dst"], scrub_cmds)

    def test_backup_profile_does_not_pause_when_disabled(self):
        with temp_config_dir() as tmpdir:
            state_path = os.path.join(tmpdir, "scrub_state.json")
            with open(state_path, "w") as fh:
                fh.write("{}")
            profile = {
                "dry_run": False,
                "config": {
                    "pause_scrubs": False,
                    "variables": {"label": "dailybackup"},
                    "send_receive_steps": [
                        {"source": "src/a", "dest": "dst/b", "active": True},
                    ],
                    "pull_steps": [],
                    "post_steps": {
                        "run_retention": False,
                        "remove_snapfile": False,
                    },
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                    "zfs_keys_path": "",
                    "zfs_keys_dest": "",
                },
            }
            config = {}
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with mock_subprocess() as m:
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            scrub_cmds = self._scrub_commands(m)
            self.assertEqual(scrub_cmds, [])

    def test_offsite_profile_pauses_and_resumes_scrubs(self):
        with temp_config_dir() as tmpdir:
            state_path = os.path.join(tmpdir, "scrub_state.json")
            with open(state_path, "w") as fh:
                fh.write("{}")
            profile = {
                "dry_run": False,
                "config": {
                    "pause_scrubs": True,
                    "variables": {},
                    "offsite_pools": ["offsite"],
                    "steps": [
                        {
                            "source": "src/a",
                            "dest": "<offsite>/b",
                            "active": True,
                        },
                    ],
                },
            }
            config = {
                "pools": [
                    {"name": "offsite", "offsite_candidate": True},
                ],
            }
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with mock_subprocess() as m:
                    m.add_zpool_list([{"name": "src"}, {"name": "offsite"}])
                    m.set_command_handler(
                        r"^zpool (status|scrub) ",
                        self._status_handler(m, {"src": "scanning", "offsite": "scanning"}),
                    )
                    rc = profile_runner.run_offsite_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            scrub_cmds = self._scrub_commands(m)
            self.assertIn(["zpool", "scrub", "-p", "src"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "-p", "offsite"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "src"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "offsite"], scrub_cmds)

    def test_restore_profile_pauses_and_resumes_scrubs(self):
        with temp_config_dir() as tmpdir:
            state_path = os.path.join(tmpdir, "scrub_state.json")
            with open(state_path, "w") as fh:
                fh.write("{}")
            profile = {
                "dry_run": False,
                "config": {
                    "pause_scrubs": True,
                    "source": "backup/a",
                    "dest": "tank/a",
                    "do_part1": True,
                    "do_part2": False,
                    "variables": {},
                },
            }
            config = {}
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with mock_subprocess() as m:
                    m.add_zpool_list([{"name": "backup"}, {"name": "tank"}])
                    m.set_command_handler(
                        r"^zpool (status|scrub) ",
                        self._status_handler(m, {"backup": "scanning", "tank": "scanning"}),
                    )
                    rc = profile_runner.run_restore_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            scrub_cmds = self._scrub_commands(m)
            self.assertIn(["zpool", "scrub", "-p", "backup"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "-p", "tank"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "backup"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "tank"], scrub_cmds)

    def test_already_paused_pool_is_not_resumed(self):
        with temp_config_dir() as tmpdir:
            state_path = os.path.join(tmpdir, "scrub_state.json")
            with open(state_path, "w") as fh:
                fh.write("{}")
            profile = {
                "dry_run": False,
                "config": {
                    "pause_scrubs": True,
                    "variables": {"label": "dailybackup"},
                    "send_receive_steps": [
                        {"source": "src/a", "dest": "dst/b", "active": True},
                    ],
                    "pull_steps": [],
                    "post_steps": {
                        "run_retention": False,
                        "remove_snapfile": False,
                    },
                    "pre_backup_script_enabled": False,
                    "post_backup_script_enabled": False,
                    "zfs_keys_path": "",
                    "zfs_keys_dest": "",
                },
            }
            config = {}
            with patch.object(feature_config, "SCRUB_STATE_PATH", state_path):
                with mock_subprocess() as m:
                    m.add_zpool_list([{"name": "src"}, {"name": "dst"}])
                    m.set_command_handler(
                        r"^zpool (status|scrub) ",
                        self._status_handler(m, {"src": "scanning", "dst": "paused"}),
                    )
                    rc = profile_runner.run_backup_profile(profile, config, "/bin")
            self.assertEqual(rc, 0)
            scrub_cmds = self._scrub_commands(m)
            self.assertIn(["zpool", "scrub", "-p", "src"], scrub_cmds)
            self.assertIn(["zpool", "scrub", "src"], scrub_cmds)
            self.assertNotIn(["zpool", "scrub", "-p", "dst"], scrub_cmds)
            self.assertNotIn(["zpool", "scrub", "dst"], scrub_cmds)


class TestLogScopeWarnings(unittest.TestCase):
    """_log_scope_warnings logs scope-alignment warnings for the profile."""

    def test_logs_matching_warning(self):
        profile = {"profile_name": "root-backup-daily", "tab_type": "backup"}
        with (
            patch.object(profile_runner, "list_profiles", return_value=[]),
            patch.object(
                profile_runner,
                "validate_profiles",
                return_value=["root-backup-daily scope mismatch"],
            ),
            capture_logs() as logs,
        ):
            profile_runner._log_scope_warnings(profile)

        self.assertTrue(any("scope mismatch" in msg and "root-backup-daily" in msg for msg in logs))

    def test_skips_unrelated_warnings(self):
        profile = {"profile_name": "root-backup-daily", "tab_type": "backup"}
        with (
            patch.object(profile_runner, "list_profiles", return_value=[]),
            patch.object(
                profile_runner,
                "validate_profiles",
                return_value=["root-offsite-offsite scope mismatch"],
            ),
            capture_logs() as logs,
        ):
            profile_runner._log_scope_warnings(profile)

        self.assertFalse(any("scope mismatch" in msg for msg in logs))

    def test_list_profiles_failure_is_silent(self):
        profile = {"profile_name": "root-backup-daily", "tab_type": "backup"}
        with (
            patch.object(profile_runner, "list_profiles", side_effect=OSError("no profile dir")),
            capture_logs() as logs,
        ):
            profile_runner._log_scope_warnings(profile)

        self.assertFalse(any("scope mismatch" in msg for msg in logs))


class TestCronOutputSilencing(unittest.TestCase):
    """ZFSUTILITIES_FROM_CRON=Y silences the runner once its session log exists.

    The cron job line pipes the runner's whole stdout/stderr into the
    persistent cron log. That log's purpose is failures from before the
    session log exists, so a from-cron run must stop writing to its output
    streams after creating the session log. These tests run the real
    main() in a subprocess because the fence rewrites fds 1 and 2.
    """

    _RUNNER = os.path.join(
        os.path.dirname(os.path.abspath(profile_runner.__file__)), "profile_runner.py"
    )

    def _seed_daily_backup_off(self, tmp):
        """Seed the temp state with a config that opts out of the daily
        settings backup.

        The default config enables it, and startup convergence would then
        create the cron drop-in (one VERB line before the session log
        exists) on every fresh tmp tree. These tests pin the cron OUTPUT
        SILENCING, not the settings-backup policy, so the harness opts out
        to stay hermetic to it. config_version must match the build or the
        newer-config WARN would also pollute the stream.
        """
        from config_migrations import CONFIG_VERSION

        state_dir = os.path.join(tmp, "state")
        os.makedirs(state_dir, exist_ok=True)
        with open(os.path.join(state_dir, "config.json"), "w") as f:
            json.dump(
                {
                    "config_version": CONFIG_VERSION,
                    "settings_backup": {"daily": False},
                },
                f,
            )

    def _run_main_subprocess(self, tmp, from_cron):
        self._seed_daily_backup_off(tmp)
        env = os.environ.copy()
        env.update(
            {
                "ZFSUTILITIES_LOG_DIR": os.path.join(tmp, "logs"),
                "ZFSUTILITIES_STATE_DIR": os.path.join(tmp, "state"),
                "ZFSUTILITIES_LOCK_DIR": os.path.join(tmp, "locks"),
                "ZFSUTILITIES_PROFILE_LOCK_DIR": os.path.join(tmp, "plocks"),
                # Pin the drop-in targets so startup convergence never probes
                # the host's real /etc/cron.d (a dev host can carry one).
                "ZFSUTILITIES_CRON_FILE": os.path.join(tmp, "cron.d", "zfsutilities"),
                "ZFSUTILITIES_LOGROTATE_FILE": os.path.join(tmp, "logrotate.d", "zfsutilities"),
                "XDG_CONFIG_HOME": os.path.join(tmp, "xdg-config"),
            }
        )
        if from_cron:
            env["ZFSUTILITIES_FROM_CRON"] = "Y"
        else:
            env.pop("ZFSUTILITIES_FROM_CRON", None)
        return subprocess.run(
            [sys.executable, self._RUNNER, "run", "NoSuchProfile"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def _session_log_content(self, tmp):
        log_dir = os.path.join(tmp, "logs", "sessions")
        files = [n for n in os.listdir(log_dir) if n.endswith(".log")]
        self.assertEqual(len(files), 1, files)
        with open(os.path.join(log_dir, files[0])) as f:
            return f.read()

    def test_from_cron_run_is_silent_after_session_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run_main_subprocess(tmp, from_cron=True)
            self.assertEqual(proc.returncode, 1)
            combined = proc.stdout + proc.stderr
            # Post-session-log output (the not-found failure lands after the
            # log is created) must not reach the cron-log stream.
            self.assertNotIn("Profile not found", combined)
            self.assertEqual(combined.strip(), "")
            # The session log is the record from that point on.
            content = self._session_log_content(tmp)
            self.assertIn("FATAL: Profile not found", content)
            self.assertIn("# END: rc=1", content)

    def test_manual_run_output_still_flows(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run_main_subprocess(tmp, from_cron=False)
            self.assertEqual(proc.returncode, 1)
            combined = proc.stdout + proc.stderr
            self.assertIn("FATAL: Profile not found", combined)
            # The session log still records the run either way.
            content = self._session_log_content(tmp)
            self.assertIn("FATAL: Profile not found", content)

    def _run_main_with_fd1_at(self, tmp, path):
        """Run main() with stdout+stderr redirected into *path*, no marker.

        This is the pre-fence cron line's launch shape: a plain file
        redirect with no ZFSUTILITIES_FROM_CRON in the environment.  The
        drop-in targets are pinned into the tmp tree so startup convergence
        never looks at the real /etc.
        """
        env = os.environ.copy()
        env.update(
            {
                "ZFSUTILITIES_LOG_DIR": os.path.join(tmp, "logs"),
                "ZFSUTILITIES_STATE_DIR": os.path.join(tmp, "state"),
                "ZFSUTILITIES_LOCK_DIR": os.path.join(tmp, "locks"),
                "ZFSUTILITIES_PROFILE_LOCK_DIR": os.path.join(tmp, "plocks"),
                "ZFSUTILITIES_CRON_FILE": os.path.join(tmp, "cron.d", "zfsutilities"),
                "ZFSUTILITIES_LOGROTATE_FILE": os.path.join(tmp, "logrotate.d", "zfsutilities"),
                "XDG_CONFIG_HOME": os.path.join(tmp, "xdg-config"),
            }
        )
        env.pop("ZFSUTILITIES_FROM_CRON", None)
        self._seed_daily_backup_off(tmp)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # A host with a log directory gains the logrotate drop-in at the first
        # convergence (and logs that); pre-seed it so this run's output is
        # only what the fence under test lets through.
        subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from config_core import get_paths_config; "
                    "from logrotate_manager import write_logrotate_file; "
                    "write_logrotate_file(get_paths_config({}, persist=False))"
                ),
            ],
            env={**env, "PYTHONPATH": os.path.dirname(self._RUNNER)},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=True,
        )
        with open(path, "ab") as sink:
            return subprocess.run(
                [sys.executable, self._RUNNER, "run", "NoSuchProfile"],
                env=env,
                stdout=sink,
                stderr=subprocess.STDOUT,
                timeout=120,
                check=False,
            )

    def test_stale_cron_line_redirect_is_silenced(self):
        # A pre-fence cron line redirects fd 1 straight into the cron log
        # with no FROM_CRON marker; the redirect itself must trigger the
        # fence so a stale drop-in cannot keep flooding the log.
        with tempfile.TemporaryDirectory() as tmp:
            cron_log = os.path.join(tmp, "logs", "cron.log")
            proc = self._run_main_with_fd1_at(tmp, cron_log)
            self.assertEqual(proc.returncode, 1)
            with open(cron_log) as f:
                content = f.read()
            self.assertNotIn("Profile not found", content)
            self.assertEqual(content.strip(), "")
            # The session log is still the run's record.
            session = self._session_log_content(tmp)
            self.assertIn("FATAL: Profile not found", session)
            self.assertIn("# END: rc=1", session)

    def test_redirect_to_other_file_still_flows(self):
        # Silencing keys on the cron log specifically: a manual run writing
        # to some other file keeps its output.
        with tempfile.TemporaryDirectory() as tmp:
            other = os.path.join(tmp, "manual-capture.log")
            proc = self._run_main_with_fd1_at(tmp, other)
            self.assertEqual(proc.returncode, 1)
            with open(other) as f:
                content = f.read()
            self.assertIn("FATAL: Profile not found", content)


class TestCronBreadcrumbs(unittest.TestCase):
    """Cron-launched runs leave a two-line audit trail in the cron log.

    The from-cron output fence leaves the cron log empty for healthy runs,
    so the runner appends a stamped "started" / "finished rc=N" pair
    directly to the configured cron log.  A schedule that stops firing then
    shows up as missing breadcrumb lines instead of an innocent-looking
    empty log.  Real main() in a subprocess, matching the fence tests above.
    """

    _RUNNER = os.path.join(
        os.path.dirname(os.path.abspath(profile_runner.__file__)), "profile_runner.py"
    )

    # A breadcrumb is a stamped INFO line: the format the log viewers'
    # timestamp and level parsing already understand. The bracketed host tag
    # names the host that wrote the breadcrumb.
    _BREADCRUMB_RE = re.compile(
        r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[\S+\] "
        r"INFO: Scheduled run (started|finished) \(cron\): "
    )

    def _run_main_subprocess(self, tmp, from_cron):
        env = os.environ.copy()
        env.update(
            {
                "ZFSUTILITIES_LOG_DIR": os.path.join(tmp, "logs"),
                "ZFSUTILITIES_STATE_DIR": os.path.join(tmp, "state"),
                "ZFSUTILITIES_LOCK_DIR": os.path.join(tmp, "locks"),
                "ZFSUTILITIES_PROFILE_LOCK_DIR": os.path.join(tmp, "plocks"),
                "ZFSUTILITIES_CRON_FILE": os.path.join(tmp, "cron.d", "zfsutilities"),
                "ZFSUTILITIES_LOGROTATE_FILE": os.path.join(tmp, "logrotate.d", "zfsutilities"),
                "XDG_CONFIG_HOME": os.path.join(tmp, "xdg-config"),
            }
        )
        if from_cron:
            env["ZFSUTILITIES_FROM_CRON"] = "Y"
        else:
            env.pop("ZFSUTILITIES_FROM_CRON", None)
        return subprocess.run(
            [sys.executable, self._RUNNER, "run", "NoSuchProfile"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def _cron_log(self, tmp):
        return os.path.join(tmp, "logs", "cron.log")

    def test_from_cron_run_writes_stamped_breadcrumbs(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run_main_subprocess(tmp, from_cron=True)
            self.assertEqual(proc.returncode, 1)
            with open(self._cron_log(tmp)) as f:
                lines = [ln.rstrip("\n") for ln in f if ln.strip()]
            self.assertEqual(len(lines), 2, lines)
            self.assertRegex(lines[0], r"\(cron\): NoSuchProfile$")
            self.assertIn("started", lines[0])
            self.assertRegex(lines[1], r"\(cron\): NoSuchProfile rc=1$")
            self.assertIn("finished", lines[1])
            for line in lines:
                self.assertTrue(self._BREADCRUMB_RE.match(line), line)

    def test_manual_run_writes_no_breadcrumbs(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run_main_subprocess(tmp, from_cron=False)
            self.assertEqual(proc.returncode, 1)
            self.assertFalse(os.path.exists(self._cron_log(tmp)))

    def test_unwritable_cron_log_does_not_fail_the_run(self):
        # Best-effort breadcrumbs: with the cron log path unusable (here: a
        # directory sits where the file would be) the run must proceed and
        # fail for its real reason, not for the audit trail.
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(self._cron_log(tmp))
            proc = self._run_main_subprocess(tmp, from_cron=True)
            self.assertEqual(proc.returncode, 1)
            log_dir = os.path.join(tmp, "logs", "sessions")
            files = [n for n in os.listdir(log_dir) if n.endswith(".log")]
            self.assertEqual(len(files), 1, files)
            with open(os.path.join(log_dir, files[0])) as f:
                content = f.read()
            self.assertIn("FATAL: Profile not found", content)
            self.assertNotIn("Unhandled exception", content)


class TestCrashRecording(unittest.TestCase):
    def test_unhandled_exception_recorded_in_session_log(self):
        profile = {
            "tab_type": "backup",
            "config": {"variables": {"label": "dailybackup"}},
        }
        with temp_config_dir():
            with patch.object(profile_runner.sys, "argv", ["profile_runner.py", "run", "Daily"]):
                with patch("profile_runner.load_profile", return_value=profile):
                    with patch("profile_runner.load_config", return_value={}):
                        with patch("profile_runner.prune_old_logs"):
                            with patch(
                                "profile_runner.run_backup_profile",
                                side_effect=RuntimeError("synthetic crash"),
                            ):
                                with patch("profile_runner.add_history_entry"):
                                    with capture_logs() as logs:
                                        with self.assertRaises(SystemExit) as cm:
                                            profile_runner.main()
            self.assertEqual(cm.exception.code, 1)
            self.assertTrue(
                any("FATAL:" in msg and "synthetic crash" in msg for msg in logs),
                logs,
            )
            # The crash traceback and the rc=1 trailer land in the session
            # log created by this main() call (temp_config_dir redirects
            # the log dir, so read it before the context exits).
            files = [n for n in os.listdir(session_log.SESSION_LOG_DIR) if n.endswith(".log")]
            self.assertEqual(len(files), 1, files)
            with open(os.path.join(session_log.SESSION_LOG_DIR, files[0])) as f:
                content = f.read()
            self.assertIn("synthetic crash", content)
            self.assertIn("# END: rc=1", content)


class TestGracefulCancellation(unittest.TestCase):
    """SIGTERM/SIGINT cancellation: no further steps, distinct rc."""

    def setUp(self):
        self._orig_cancel = profile_runner._cancel_requested
        profile_runner._cancel_requested = False

    def tearDown(self):
        profile_runner._cancel_requested = self._orig_cancel

    def test_cancel_breaks_lock_wait_immediately(self):
        """A waiting acquire returns None at once when cancel is requested."""
        import fcntl

        with temp_config_dir():
            fd, _lock_path = profile_runner.acquire_profile_lock("waitcancel", timeout=0.1)
            self.assertIsNotNone(fd)
            profile_runner._cancel_requested = True
            try:
                start = time.time()
                with capture_logs() as logs:
                    result = profile_runner.acquire_profile_lock("waitcancel", timeout=60)
                elapsed = time.time() - start
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
        self.assertIsNone(result[0])
        self.assertLess(elapsed, 10)
        self.assertFalse(any("already running" in msg for msg in logs))

    def test_cancel_flag_aborts_before_first_step(self):
        profile_runner._cancel_requested = True
        step = BashStep(["true"], "a step")
        with patch.object(profile_runner, "_run_command") as mock_run:
            with capture_logs() as logs:
                rc = profile_runner._run_step_list([step])
        self.assertEqual(rc, profile_runner.PROFILE_CANCELLED_RC)
        mock_run.assert_not_called()
        self.assertTrue(any("cancelled by operator" in msg for msg in logs))

    def test_cancel_between_steps_stops_the_run(self):
        steps = [BashStep(["true"], "first"), BashStep(["true"], "second")]

        def fake_run(step, session_log_file=None):
            profile_runner._cancel_requested = True
            return 0

        with patch.object(profile_runner, "_run_command", side_effect=fake_run):
            rc = profile_runner._run_step_list(steps)
        self.assertEqual(rc, profile_runner.PROFILE_CANCELLED_RC)

    def test_cancelled_step_not_diagnosed_as_rsync_failure(self):
        step = BashStep(["bash", "-c", "true"], "an rsync step", is_rsync=True)
        with mock_subprocess() as m:
            m.set_command_handler(r".*", lambda cmd, **kwargs: m._completed("", rc=-15))
            profile_runner._cancel_requested = True
            with capture_logs() as logs:
                rc = profile_runner._run_command(step)
        self.assertEqual(rc, -15)
        self.assertTrue(any("terminated by cancellation" in msg for msg in logs))
        self.assertFalse(any("failed:" in msg for msg in logs))

    def test_cancelled_run_records_cancelled_history_and_trailer(self):
        """main() marks a cancelled run as cancelled, not failed."""
        profile = {
            "tab_type": "backup",
            "config": {"variables": {"label": "dailybackup"}},
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            lock_dir = os.path.join(tmpdir, "locks")
            os.makedirs(lock_dir)
            orig_lock_dir = profile_runner.PROFILE_LOCK_DIR
            profile_runner.PROFILE_LOCK_DIR = lock_dir
            try:

                def runner_cancelled(profile, config, parent_dir, session_log_file=None):
                    profile_runner._cancel_requested = True
                    return 0

                with ExitStack() as stack:
                    stack.enter_context(
                        patch.object(sys, "argv", ["profile_runner.py", "run", "Daily"])
                    )
                    stack.enter_context(patch("profile_runner.load_profile", return_value=profile))
                    stack.enter_context(patch("profile_runner.load_config", return_value={}))
                    stack.enter_context(patch("profile_runner.prune_old_logs"))
                    mock_add = stack.enter_context(patch("profile_runner.add_history_entry"))
                    mock_trailer = stack.enter_context(patch("session_log.write_session_trailer"))
                    mock_exit = stack.enter_context(patch("profile_runner.sys.exit"))
                    stack.enter_context(
                        patch("session_log.create_session_log_file", return_value=None)
                    )
                    stack.enter_context(
                        patch("profile_runner.run_backup_profile", side_effect=runner_cancelled)
                    )
                    profile_runner.main()
            finally:
                profile_runner.PROFILE_LOCK_DIR = orig_lock_dir
        entry = mock_add.call_args[0][0]
        self.assertEqual(entry["result"], "cancelled")
        self.assertTrue(mock_trailer.call_args.kwargs.get("cancelled"))
        mock_exit.assert_called_once_with(profile_runner.PROFILE_CANCELLED_RC)


class TestCancelSubprocess(unittest.TestCase):
    """A SIGTERM to the real runner cancels it gracefully end-to-end."""

    _RUNNER = os.path.abspath(profile_runner.__file__)

    @staticmethod
    def _session_log_paths(tmpdir):
        sessions = os.path.join(tmpdir, "logs", "sessions")
        if not os.path.isdir(sessions):
            return []
        return [os.path.join(sessions, n) for n in sorted(os.listdir(sessions))]

    def test_sigterm_cancels_running_profile(self):
        import profile_manager

        with temp_config_dir() as tmpdir:
            profile_manager.save_profile(
                {
                    "profile_name": "cancelfixture",
                    "tab_type": "backup",
                    "cron": {"weekday": "*"},
                    "config": {
                        "variables": {"label": "dailybackup"},
                        "pre_backup_script_enabled": True,
                        "pre_backup_script": "sleep 30",
                        "pull_steps": [],
                        "send_receive_steps": [],
                        "post_steps": {"run_retention": False, "remove_snapfile": True},
                        "post_backup_script_enabled": False,
                    },
                }
            )
            env = os.environ.copy()
            with subprocess.Popen(
                [sys.executable, self._RUNNER, "run", "cancelfixture"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            ) as proc:
                try:
                    # Wait until the pre-backup sleep step is actually running
                    # (its description lands in the session log), then cancel.
                    deadline = time.time() + 15
                    started = False
                    while time.time() < deadline:
                        if proc.poll() is not None:
                            self.fail("runner exited before it could be cancelled")
                        for path in self._session_log_paths(tmpdir):
                            try:
                                with open(path, errors="replace") as fh:
                                    if "Pre-backup command" in fh.read():
                                        started = True
                            except OSError:
                                continue
                        if started:
                            break
                        time.sleep(0.05)
                    self.assertTrue(started, "pre-backup step never appeared in the log")
                    os.kill(proc.pid, signal.SIGTERM)
                    # Generous on purpose: under a loaded full gate the
                    # runner's SIGTERM teardown (child reaping, session
                    # log trailer) can outrun a tight budget — a 15 s
                    # wait once SIGKILLed a healthy cancellation
                    # (standing standalone at 4 s).
                    rc = proc.wait(timeout=60)
                except Exception:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    raise
            self.assertEqual(rc, profile_runner.PROFILE_CANCELLED_RC)
            trailers = []
            for path in self._session_log_paths(tmpdir):
                with open(path, errors="replace") as fh:
                    content = fh.read()
                if "# END:" in content:
                    trailers.append(content)
            self.assertTrue(trailers)
            self.assertIn("# END: cancelled", trailers[-1])
            # The lock file must be gone: the finally block released it. The
            # child locked under the env override, not the patched constant.
            child_lock_dir = os.environ.get(
                "ZFSUTILITIES_PROFILE_LOCK_DIR", os.path.join(tmpdir, "profiles", "locks")
            )
            self.assertEqual(os.listdir(child_lock_dir), [])

    def test_sigterm_cancels_waiting_profile(self):
        """A SIGTERM to a lock-waiting runner cancels it with rc=125."""
        import profile_manager

        with temp_config_dir() as tmpdir:
            profile_manager.save_profile(
                {
                    "profile_name": "cancelfixture",
                    "tab_type": "backup",
                    "cron": {"weekday": "*"},
                    "config": {
                        "variables": {"label": "dailybackup"},
                        "pre_backup_script_enabled": True,
                        "pre_backup_script": "sleep 30",
                        "pull_steps": [],
                        "send_receive_steps": [],
                        "post_steps": {"run_retention": False, "remove_snapfile": True},
                        "post_backup_script_enabled": False,
                    },
                }
            )
            env = os.environ.copy()
            # The second runner must still be waiting when the SIGTERM lands.
            env["ZFSUTILITIES_PROFILE_LOCK_TIMEOUT"] = "60"
            runner_cmd = [sys.executable, self._RUNNER, "run", "cancelfixture"]
            with subprocess.Popen(
                runner_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env
            ) as first:
                try:
                    deadline = time.time() + 15
                    started = False
                    while time.time() < deadline:
                        if first.poll() is not None:
                            self.fail("first runner exited before holding the lock")
                        for path in self._session_log_paths(tmpdir):
                            try:
                                with open(path, errors="replace") as fh:
                                    if "Pre-backup command" in fh.read():
                                        started = True
                            except OSError:
                                continue
                        if started:
                            break
                        time.sleep(0.05)
                    self.assertTrue(started, "first runner never started its step")

                    with subprocess.Popen(
                        runner_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env
                    ) as second:
                        try:
                            deadline = time.time() + 15
                            waiting_log = None
                            while time.time() < deadline:
                                if second.poll() is not None:
                                    self.fail("waiting runner exited before the SIGTERM")
                                for path in self._session_log_paths(tmpdir):
                                    try:
                                        with open(path, errors="replace") as fh:
                                            content = fh.read()
                                    except OSError:
                                        continue
                                    if "already running" in content:
                                        waiting_log = path
                                if waiting_log:
                                    break
                                time.sleep(0.05)
                            self.assertIsNotNone(waiting_log, "runner never entered lock wait")
                            os.kill(second.pid, signal.SIGTERM)
                            rc = second.wait(timeout=15)
                        except Exception:
                            if second.poll() is None:
                                second.kill()
                                second.wait()
                            raise
                    self.assertEqual(rc, profile_runner.PROFILE_CANCELLED_RC)
                    with open(waiting_log, errors="replace") as fh:
                        self.assertIn("# END: cancelled", fh.read())
                finally:
                    if first.poll() is None:
                        first.terminate()
                        try:
                            first.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            first.kill()
                            first.wait()


if __name__ == "__main__":
    unittest.main()
