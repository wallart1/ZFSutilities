"""Tests for process_control.py — stopping a step's process group."""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import process_control as pc


def _spawn_group(*command):
    """Start *command* in a session of its own; return (Popen, blocker)."""
    blocker = Path(tempfile.mkdtemp()) / "blocker"
    blocker.touch()
    process = subprocess.Popen(
        list(command) + [str(blocker)], start_new_session=True, stdin=subprocess.DEVNULL
    )
    return process, str(blocker)


def _wait_until(condition, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not condition():
        time.sleep(0.01)
    return condition()


class _GroupCase(unittest.TestCase):
    def start_group(self, *command):
        process, blocker = _spawn_group(*command)
        self.addCleanup(lambda: self._reap(process, blocker))
        members = _wait_until(lambda: pc.group_members(process.pid))
        # The exit status tells a process that ended from one the listing
        # cannot see; both have left the run red without a word.
        self.assertTrue(
            members, f"the group's members did not appear; exit status {process.poll()}"
        )
        return process

    def _reap(self, process, blocker):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
        process.wait(timeout=10)
        os.unlink(blocker)
        os.rmdir(os.path.dirname(blocker))


class TestStepGroupId(unittest.TestCase):
    def test_a_session_leader_names_its_own_group(self):
        process = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
        try:
            self.assertEqual(pc.step_group_id(process.pid), process.pid)
        finally:
            process.wait()

    def test_a_process_in_another_group_is_never_a_target(self):
        # This interpreter: alive, but it leads no group a caller may signal
        # (it shares a group, or leads the caller's own).
        self.assertIsNone(pc.step_group_id(os.getpid()))

    def test_a_vanished_pid_is_no_target(self):
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        pid = child.pid
        child.wait()
        self.assertIsNone(pc.step_group_id(pid))


class TestGroupMembers(_GroupCase):
    def test_members_carry_name_state_and_wait_channel(self):
        process = self.start_group("tail", "-n", "+1", "-f")
        members = pc.group_members(process.pid)
        self.assertEqual(
            [(pid, name) for pid, name, _state, _wait in members], [(process.pid, "tail")]
        )
        _pid, _name, state, wait_channel = members[0]
        self.assertEqual(state, "S")
        self.assertNotEqual(wait_channel, "")
        self.assertNotEqual(wait_channel, "unknown")

    def test_a_child_process_counts_as_a_member(self):
        # "$0" is the blocker, a file nothing appends to: tail waits on the
        # file. Standard input is not used — a tail that follows standard
        # input at its end does not stay alive on every system.
        process = self.start_group("bash", "-c", 'tail -n +1 -f "$0"')

        def names():
            return {name for _pid, name, _state, _wait in pc.group_members(process.pid)}

        self.assertTrue(_wait_until(lambda: "tail" in names()), "the child did not join the group")

    def test_a_group_that_ended_has_no_members(self):
        child = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
        pgid = child.pid
        child.wait()
        self.assertEqual(pc.group_members(pgid), [])


class TestSignalGroup(_GroupCase):
    def test_sigterm_ends_the_whole_group(self):
        process = self.start_group("bash", "-c", 'tail -n +1 -f "$0" | cat')
        self.assertTrue(pc.signal_group(process.pid, signal.SIGTERM))
        process.wait(timeout=10)
        self.assertTrue(_wait_until(lambda: pc.group_members(process.pid) == []))
        # The members are orphans now: a zombie counts as gone for the
        # listing, but still answers a signal until init collects it.
        self.assertTrue(_wait_until(lambda: not pc.signal_group(process.pid, signal.SIGTERM)))

    def test_a_failed_group_signal_propagates_for_the_caller_to_name(self):
        # Whatever the kernel's reason, the failure reaches the caller, which
        # names the run that could not stop. No real group stands in for an
        # unsignalable one: a host running the tests as root can signal
        # every group there is. So the syscall itself is stood in for.
        refused = PermissionError(13, "Operation not permitted")
        with (
            patch.object(pc.os, "killpg", side_effect=refused),
            self.assertRaises(OSError),
        ):
            pc.signal_group(4242, signal.SIGTERM)

    def test_a_group_that_vanished_before_the_signal_is_no_failure(self):
        # Reaped first, so no process and no group hold the pid.
        child = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
        pgid = child.pid
        child.wait()
        self.assertFalse(pc.signal_group(pgid, signal.SIGTERM))


class TestTerminatePid(unittest.TestCase):
    """terminate_pid: SIGTERM, a bounded wait, then SIGKILL."""

    def _spawn(self, script):
        process = subprocess.Popen(
            ["bash", "-c", script], start_new_session=True, stdin=subprocess.DEVNULL
        )
        self.addCleanup(lambda: self._reap(process))
        return process

    @staticmethod
    def _reap(process):
        if process.poll() is None:
            process.kill()
        process.wait()

    def test_is_pid_alive_reads_the_process_table(self):
        self.assertTrue(pc.is_pid_alive(os.getpid()))
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        pid = child.pid
        child.wait()
        self.assertFalse(pc.is_pid_alive(pid))

    def test_a_pid_already_gone_is_reported_gone_without_a_signal(self):
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        pid = child.pid
        child.wait()
        with patch.object(pc.os, "kill") as kill:
            self.assertTrue(pc.terminate_pid(pid, timeout=5.0))
        kill.assert_not_called()

    def _terminate(self, process, timeout):
        # The step is this test's own child: its exit is collected during
        # the function's waits, or it would stay in the process table as a
        # zombie. Each wait is given a third of a second, enough for the
        # exit SIGKILL brings to be collected by the one wait after it.
        def collect(_seconds):
            try:
                process.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                pass

        return pc.terminate_pid(process.pid, timeout=timeout, sleep_fn=collect)

    # The process follows /dev/null: it blocks, writes nothing, and keeps no
    # memory. A source that never ends (/dev/zero) has no line to end, so
    # tail keeps or writes everything it reads: about a gigabyte a second.
    def test_a_process_that_ends_on_sigterm_is_gone(self):
        process = self._spawn("exec tail -f /dev/null")
        time.sleep(0.2)
        self.assertTrue(self._terminate(process, timeout=5.0))
        self.assertEqual(process.returncode, -signal.SIGTERM)

    def test_a_process_ignoring_sigterm_is_killed_at_the_bound(self):
        process = self._spawn("trap '' TERM; exec tail -f /dev/null")
        time.sleep(0.2)
        started = time.monotonic()
        self.assertTrue(self._terminate(process, timeout=0.2))
        self.assertEqual(process.returncode, -signal.SIGKILL)
        # The bound and the collecting waits, not a second more.
        self.assertLess(time.monotonic() - started, 3.0)


class TestWarnings(unittest.TestCase):
    def test_kill_warning_names_host_and_bound(self):
        self.assertEqual(
            pc.kill_warning("node1"),
            "WARN: Step processes did not stop on node1 after 10s; sending SIGKILL",
        )

    def test_survivor_warnings_list_each_process_with_its_wait(self):
        members = [(4101, "zfs", "D", "arc_wait_for_evict"), (4102, "python3", "S", "pipe_read")]
        self.assertEqual(
            pc.survivor_warnings("node1", members),
            [
                "WARN: Step processes still stopping on node1 after 15s: 4101 zfs, 4102 python3",
                "WARN: node1: pid 4101 (zfs) state D, wait arc_wait_for_evict",
                "WARN: node1: pid 4102 (python3) state S, wait pipe_read",
            ],
        )


if __name__ == "__main__":
    unittest.main()
