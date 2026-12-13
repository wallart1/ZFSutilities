"""Tests for command_builders.py — rsync, send/receive, retention commands.

Command-line construction is asserted via golden files (see golden.py);
branching, gating, metadata, ordering, and negative assertions stay here.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
TEST_DIR = os.path.dirname(os.path.abspath(__file__))
for _path in (PYTHON_SRC, TEST_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import command_builders
import golden
from command_builders import BashStep
from test_support import capture_logs, mock_subprocess


class TestDryrunAssignments(unittest.TestCase):
    def test_no_dryrun_empty(self):
        result = command_builders._dryrun_assignments(dryrun=False)
        self.assertEqual(result, "")

    def test_dryrun_sets_dryrun(self):
        result = command_builders._dryrun_assignments(dryrun=True)
        self.assertIn("dryrun='Y'", result)


class TestLocalHostname(unittest.TestCase):
    def test_get_local_hostname_no_domain(self):
        hn = command_builders._get_local_hostname()
        self.assertNotIn(".", hn)

    def test_is_local_host_empty(self):
        self.assertTrue(command_builders._is_local_host(""))

    def test_is_local_host_matches_hostname(self):
        hn = command_builders._get_local_hostname()
        self.assertTrue(command_builders._is_local_host(hn))


class TestParseRsyncEndpoint(unittest.TestCase):
    def test_local_absolute_path(self):
        host, path = command_builders.parse_rsync_endpoint("/mnt/backup")
        self.assertIsNone(host)
        self.assertEqual(path, "/mnt/backup")

    def test_remote_path(self):
        host, path = command_builders.parse_rsync_endpoint("server:/mnt/backup")
        self.assertEqual(host, "server")
        self.assertEqual(path, "/mnt/backup")

    def test_local_host_normalization(self):
        hn = command_builders._get_local_hostname()
        host, path = command_builders.parse_rsync_endpoint(f"{hn}:/mnt/backup")
        self.assertIsNone(host)
        self.assertEqual(path, "/mnt/backup")

    def test_root_user_is_dropped(self):
        # The product connects as root and adds root@ itself: an endpoint
        # that spells that user out is the same endpoint, never a second
        # root@ (ssh answers root@root@host with a silent exit 255).
        host, path = command_builders.parse_rsync_endpoint("root@server:/mnt/backup")
        self.assertEqual(host, "server")
        self.assertEqual(path, "/mnt/backup")

    def test_root_user_on_the_local_host_normalizes_to_a_local_path(self):
        hn = command_builders._get_local_hostname()
        host, path = command_builders.parse_rsync_endpoint(f"root@{hn}:/mnt/backup")
        self.assertIsNone(host)
        self.assertEqual(path, "/mnt/backup")

    def test_any_other_user_is_refused(self):
        with self.assertRaises(command_builders.RsyncEndpointError) as caught:
            command_builders.parse_rsync_endpoint("alice@server:/mnt/backup")
        self.assertEqual(caught.exception.user, "alice")
        self.assertEqual(caught.exception.accepted_form, "server:/mnt/backup")

    def test_refusal_offers_the_local_form_for_the_local_host(self):
        hn = command_builders._get_local_hostname()
        with self.assertRaises(command_builders.RsyncEndpointError) as caught:
            command_builders.parse_rsync_endpoint(f"alice@{hn}:/mnt/backup")
        self.assertEqual(caught.exception.accepted_form, "/mnt/backup")

    def test_lone_at_sign_is_refused(self):
        # Neither side of the '@' may be empty; the form is not guessed at.
        for endpoint in ("root@:/mnt/backup", "@remotehost:/mnt/backup"):
            with (
                self.subTest(endpoint=endpoint),
                self.assertRaises(command_builders.RsyncEndpointError) as caught,
            ):
                command_builders.parse_rsync_endpoint(endpoint)
            self.assertIn("without a user or a host", str(caught.exception))

    def test_at_sign_in_the_path_is_not_a_user(self):
        # Only the part before the colon can name a user.
        for endpoint, host in (("server:/data/user@host/", "server"), ("/data/user@host/", None)):
            with self.subTest(endpoint=endpoint):
                parsed_host, path = command_builders.parse_rsync_endpoint(endpoint)
                self.assertEqual(parsed_host, host)
                self.assertEqual(path, "/data/user@host/")


class TestRsyncEndpointProblem(unittest.TestCase):
    """rsync_endpoint_problem: the WARN text for an endpoint a step cannot serve."""

    def test_servable_endpoints_report_nothing(self):
        for source, dest in (
            ("remote:/src", "/dst"),
            ("/src", "/dst"),
            ("root@remote:/src", "/dst"),
            ("", ""),
        ):
            with self.subTest(source=source, dest=dest):
                self.assertEqual(command_builders.rsync_endpoint_problem(source, dest), "")

    def test_source_naming_a_user_names_the_field_and_the_accepted_form(self):
        problem = command_builders.rsync_endpoint_problem("alice@remote:/src", "/dst")
        self.assertEqual(
            problem,
            "the source 'alice@remote:/src' names the user 'alice'; this product connects "
            "as root — write it as remote:/src",
        )

    def test_destination_naming_a_user_names_the_field(self):
        problem = command_builders.rsync_endpoint_problem("/src", "bob@remote:/dst")
        self.assertEqual(
            problem,
            "the destination 'bob@remote:/dst' names the user 'bob'; this product connects "
            "as root — write it as remote:/dst",
        )


class TestRsyncBwlimit(unittest.TestCase):
    """rsync_bwlimit: the pacer grammar translated into rsync's --bwlimit."""

    def test_empty_rate_adds_no_limit(self):
        for text in ("", "   ", None):
            with self.subTest(text=text):
                self.assertEqual(command_builders.rsync_bwlimit(text), "")

    def test_rates_are_re_emitted_in_whole_kib(self):
        # rsync forwards --bwlimit to the remote side as a whole KiB/s count,
        # so the translation speaks that unit too; suffix rates keep size.
        cases = {
            "1K": "--bwlimit=1K",
            "500KiB": "--bwlimit=500K",
            "100M": "--bwlimit=102400K",
            "150M": "--bwlimit=153600K",
            "1G": "--bwlimit=1048576K",
            "1T": "--bwlimit=1073741824K",
        }
        for rate, argument in cases.items():
            with self.subTest(rate=rate):
                self.assertEqual(command_builders.rsync_bwlimit(rate), argument)

    def test_bare_digits_stay_bytes_per_second(self):
        # Bare digits are bytes/s in the pacer grammar; handed to rsync raw
        # they would be read as KiB/s (4096 -> 4 MiB/s instead of 4 KiB/s).
        self.assertEqual(command_builders.rsync_bwlimit("4096"), "--bwlimit=4K")
        self.assertEqual(command_builders.rsync_bwlimit("1024"), "--bwlimit=1K")

    def test_b_suffix_stays_1024_based(self):
        # "100MB" is 1024-based here; rsync would read the raw string as
        # 1000-based (97656 KiB/s), ~5% slower than the configured rate.
        self.assertEqual(command_builders.rsync_bwlimit("100MB"), "--bwlimit=102400K")
        self.assertEqual(command_builders.rsync_bwlimit("100MiB"), "--bwlimit=102400K")

    def test_surrounding_space_and_case_are_tolerated(self):
        self.assertEqual(command_builders.rsync_bwlimit("  200m  "), "--bwlimit=204800K")

    def test_sub_kib_rates_are_floored_never_rounded_up(self):
        # 1500 B/s -> 1 KiB/s: a pull never runs above the configured rate.
        self.assertEqual(command_builders.rsync_bwlimit("1500"), "--bwlimit=1K")

    def test_below_rsync_minimum_runs_at_the_minimum(self):
        for rate in ("1", "511", "512", "600", "1023"):
            with self.subTest(rate=rate):
                self.assertEqual(command_builders.rsync_bwlimit(rate), "--bwlimit=1K")

    def test_above_rsync_ceiling_is_clamped_to_it(self):
        # rsync forwards a KiB count above 2^31-1 as a negative limit or
        # drops the option; the ceiling itself is ~2 TiB/s.
        for rate in ("2T", "2E", "1P"):
            with self.subTest(rate=rate):
                self.assertEqual(command_builders.rsync_bwlimit(rate), "--bwlimit=2147483647K")

    def test_invalid_grammar_is_refused(self):
        # Zero included: rsync reads 0 as "no limit".
        for rate in ("0", "00", "10oM", "MB", "1.5m", "abc", "-5", "1EiB/s"):
            with self.subTest(rate=rate):
                with self.assertRaises(ValueError):
                    command_builders.rsync_bwlimit(rate)


# Every command shape build_rsync_command can produce: (source, dest,
# remote log path). A rate reaches whichever command line this host builds.
RSYNC_SHAPES = (
    ("remote:/src", "/dst", None),  # plain pull
    ("remote:/src", "/dst", "/var/log/zfsutilities/rsync-pull.log"),  # log-wrapped pull
    ("/src", "/dst", None),  # plain local copy
    ("/src", "/dst", "/var/log/zfsutilities/rsync-pull.log"),  # log-wrapped local
    ("/src", "remote:/dst", None),  # push
    ("srchost:/src", "dsthost:/dst", None),  # rsync run on the source host
)

# A machine-independent stand-in for lib/rsync-paced-rsh (tests patch it).
HELPER = "/LIB/rsync-paced-rsh"
PACED = f"--rsh={HELPER} 100M"
PACED_LOCAL = f"--rsh={HELPER} --local 100M"


def _log_message(line):
    """Strip the ``file:line: `` location prefix log_msg puts on each line."""
    return line.split(": ", 1)[-1]


class TestBuildRsyncCommand(unittest.TestCase):
    def setUp(self):
        # The paced transport's helper, pinned to a fixed path so command
        # assertions stay machine-independent.
        patcher = patch.object(command_builders, "paced_rsh_path", return_value=HELPER)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_local_rsync(self):
        step = command_builders.build_rsync_command("/src", "/dst")
        self.assertIsInstance(step, BashStep)
        self.assertTrue(step.is_rsync)
        self.assertFalse(step.fatal)
        golden.check(self, step.command)

    def test_pull_rsync(self):
        step = command_builders.build_rsync_command("remote:/src", "/dst")
        self.assertIn("pull", step.description)
        golden.check(self, step.command)

    def test_pull_source_spelling_the_root_user_builds_the_same_command(self):
        # root@remote:/src is remote:/src to the builder: one user on the
        # endpoint, never root@root@remote.
        step = command_builders.build_rsync_command("root@remote:/src", "/dst")
        plain = command_builders.build_rsync_command("remote:/src", "/dst")
        self.assertEqual(step.command, plain.command)

    def test_push_rsync(self):
        step = command_builders.build_rsync_command("/src", "remote:/dst")
        self.assertIn("push", step.description)
        golden.check(self, step.command)

    def test_pull_rsync_without_remote_log_uses_plain_command(self):
        step = command_builders.build_rsync_command("remote:/src", "/dst")
        golden.check(self, step.command)

    def test_pull_rsync_with_remote_log_uses_bash_wrapper(self):
        step = command_builders.build_rsync_command(
            "remote:/src",
            "/dst",
            remote_log_path="/var/log/zfsutilities/rsync-pull.log",
        )
        golden.check(self, step.command)

    def test_local_rsync_with_remote_log_uses_bash_wrapper(self):
        step = command_builders.build_rsync_command(
            "/src",
            "/dst",
            remote_log_path="/var/log/zfsutilities/rsync-pull.log",
        )
        golden.check(self, step.command)

    def test_local_rsync_without_remote_log_uses_plain_command(self):
        step = command_builders.build_rsync_command("/src", "/dst")
        golden.check(self, step.command)

    def test_local_rsync_log_setup_script(self):
        script = command_builders._rsync_log_setup_script("/var/log/zfsutilities/rsync-pull.log")
        golden.check(self, script)

    def test_local_host_pull_with_remote_log_uses_bash_wrapper(self):
        # Source host matching the local hostname is normalized to a local path,
        # but with remote_log_path set it should still use the log wrapper.
        # The hostname is machine-dependent, so normalize it to a placeholder
        # to keep the golden machine-independent.
        hn = command_builders._get_local_hostname()
        step = command_builders.build_rsync_command(
            f"{hn}:/src",
            "/dst",
            remote_log_path="/var/log/zfsutilities/rsync-pull.log",
        )
        command = list(step.command)
        command[2] = command[2].replace(hn, "LOCALHOST")
        golden.check(self, command)

    def test_local_rsync_with_remote_log_preserves_exit_code(self):
        step = command_builders.build_rsync_command(
            "/src",
            "/dst",
            remote_log_path="/var/log/zfsutilities/rsync-pull.log",
        )
        script = step.command[2]
        golden.check(self, step.command)
        # The wrapper captures rsync's rc from the tee pipeline and re-exits
        # with it after the failure tail, so the script exits with rsync's rc.
        self.assertIn("_rc=${PIPESTATUS[0]}", script)
        self.assertIn('exit "$_rc"', script)
        self.assertNotIn("exit 0", script)

    def test_pull_rsync_with_remote_log_preserves_exit_code(self):
        step = command_builders.build_rsync_command(
            "remote:/src",
            "/dst",
            remote_log_path="/var/log/zfsutilities/rsync-pull.log",
        )
        script = step.command[2]
        golden.check(self, step.command)
        self.assertIn("_rc=${PIPESTATUS[0]}", script)
        self.assertIn('exit "$_rc"', script)

    def test_log_wrapped_steps_carry_the_output_location(self):
        pull = command_builders.build_rsync_command(
            "remote:/src",
            "/dst",
            remote_log_path="/var/log/zfsutilities/rsync-pull.log",
        )
        self.assertEqual(
            pull.metadata,
            {"rsync_output_location": "remote:/var/log/zfsutilities/rsync-pull.log"},
        )
        local = command_builders.build_rsync_command(
            "/src",
            "/dst",
            remote_log_path="/var/log/zfsutilities/rsync-pull.log",
        )
        self.assertEqual(
            local.metadata, {"rsync_output_location": "/var/log/zfsutilities/rsync-pull.log"}
        )
        # Unwrapped variants have no log to point at.
        self.assertIsNone(command_builders.build_rsync_command("/src", "/dst").metadata)
        self.assertIsNone(command_builders.build_rsync_command("remote:/src", "/dst").metadata)
        self.assertIsNone(command_builders.build_rsync_command("/src", "remote:/dst").metadata)

    def test_rsync_log_setup_script_used_in_ssh_command(self):
        host = "remote"
        log_path = "/var/log/zfsutilities/rsync-pull.log"
        cmd = [
            "ssh",
            "-q",
            f"root@{host}",
            command_builders._rsync_log_setup_script(log_path),
        ]
        golden.check(self, cmd)

    def test_local_rsync_with_excludes(self):
        step = command_builders.build_rsync_command("/src", "/dst", excludes=["*.tmp", "cache/"])
        golden.check(self, step.command)

    def test_pull_rsync_with_excludes(self):
        step = command_builders.build_rsync_command("remote:/src", "/dst", excludes=["*.log"])
        golden.check(self, step.command)

    def test_push_rsync_with_excludes(self):
        step = command_builders.build_rsync_command("/src", "remote:/dst", excludes=["temp"])
        golden.check(self, step.command)

    def test_local_rsync_with_remote_log_and_excludes(self):
        step = command_builders.build_rsync_command(
            "/src",
            "/dst",
            remote_log_path="/var/log/zfsutilities/rsync-pull.log",
            excludes=["*.tmp"],
        )
        golden.check(self, step.command)

    def test_pull_rsync_with_remote_log_and_excludes(self):
        step = command_builders.build_rsync_command(
            "remote:/src",
            "/dst",
            remote_log_path="/var/log/zfsutilities/rsync-pull.log",
            excludes=["*.tmp"],
        )
        golden.check(self, step.command)

    def test_default_excludes_are_included(self):
        step = command_builders.build_rsync_command("/src", "/dst")
        golden.check(self, step.command)

    def test_default_excludes_are_included_with_empty_caller_excludes(self):
        step = command_builders.build_rsync_command("/src", "/dst", excludes=[])
        golden.check(self, step.command)

    def test_user_excludes_follow_defaults(self):
        step = command_builders.build_rsync_command("/src", "/dst", excludes=["*.tmp"])
        golden.check(self, step.command)
        gvfs_idx = step.command.index("--exclude=**/.gvfs/")
        cache_idx = step.command.index("--exclude=**/.cache/doc/")
        user_idx = step.command.index("--exclude=*.tmp")
        self.assertLess(gvfs_idx, user_idx)
        self.assertLess(cache_idx, user_idx)

    def test_rate_limit_puts_the_pacer_in_the_transport(self):
        step = command_builders.build_rsync_command("remote:/src", "/dst", rate_limit="100M")
        self.assertEqual(step.command[:5], ["rsync", "--delete", "--progress", "-rav", PACED])
        self.assertEqual(step.command[5], "--exclude=**/.gvfs/")

    def test_rate_limit_reaches_every_command_shape(self):
        # Every shape this host streams carries the paced transport; only the
        # remote-to-remote shape (rsync runs on the source host) keeps rsync's
        # own limiter.
        for source, dest, remote_log_path in RSYNC_SHAPES:
            label = f"{source} -> {dest} log={bool(remote_log_path)}"
            with self.subTest(shape=label):
                step = command_builders.build_rsync_command(
                    source, dest, remote_log_path=remote_log_path, rate_limit="100M"
                )
                text = " ".join(step.command)
                if ":" in source and ":" in dest:
                    self.assertEqual(text.count("--bwlimit=102400K"), 1)
                    self.assertNotIn("--rsh=", text)
                else:
                    # A local copy takes the helper's --local transport.
                    option = PACED_LOCAL if ":" not in source and ":" not in dest else PACED
                    self.assertEqual(text.count(option), 1)
                    self.assertNotIn("--bwlimit", text)
                    self.assertLess(text.index(option), text.index("--exclude="))

    def test_local_copy_goes_through_the_local_transport(self):
        # rsync has no transport hook for a local copy, so the step is
        # presented remote-style: a localhost destination, and --whole-file,
        # which keeps the copy rsync makes between local paths.
        log = "/var/log/zfsutilities/rsync-pull.log"
        plain = command_builders.build_rsync_command("/src", "/dst", rate_limit="100M")
        wrapped = command_builders.build_rsync_command(
            "/src", "/dst", remote_log_path=log, rate_limit="100M"
        )
        self.assertEqual(plain.command[-2:], ["/src", "localhost:/dst"])
        self.assertIn("--whole-file", plain.command)
        self.assertIn(PACED_LOCAL, plain.command)
        self.assertIn("'" + PACED_LOCAL + "'", wrapped.command[2])
        self.assertIn(" /src localhost:/dst ", wrapped.command[2])
        self.assertIn("--whole-file", wrapped.command[2])

    def test_no_rate_limit_adds_no_transport_or_bwlimit(self):
        # Unset, empty, and blank all mean "no limit" — and no transport.
        for source, dest, remote_log_path in RSYNC_SHAPES:
            for kwargs in ({}, {"rate_limit": ""}, {"rate_limit": "   "}):
                label = f"{source} -> {dest} {kwargs}"
                with self.subTest(shape=label):
                    step = command_builders.build_rsync_command(
                        source, dest, remote_log_path=remote_log_path, **kwargs
                    )
                    text = " ".join(step.command)
                    self.assertNotIn("--bwlimit", text)
                    self.assertNotIn("--rsh=", text)
                    self.assertNotIn("localhost:", text)
                    self.assertNotIn("--whole-file", text)

    def test_missing_helper_fails_the_build_loudly(self):
        # Never silently unlimited: a paced shape cannot be built without
        # the helper, while the shape that never uses it still builds.
        with patch.object(command_builders, "paced_rsh_path", return_value=None):
            with self.assertRaises(RuntimeError):
                command_builders.build_rsync_command("/src", "/dst", rate_limit="100M")
            step = command_builders.build_rsync_command("a:/src", "b:/dst", rate_limit="100M")
        self.assertIn("--bwlimit=102400K", step.command[2])

    def test_helper_path_needing_quotes_is_quoted_for_rsync(self):
        # rsync splits the --rsh string shell-style, so single quotes hold
        # a path with spaces or parentheses together as one word.
        helper = "/opt/lib (x)/rsync-paced-rsh"
        with patch.object(command_builders, "paced_rsh_path", return_value=helper):
            step = command_builders.build_rsync_command("/src", "/dst", rate_limit="100M")
        option = next(arg for arg in step.command if arg.startswith("--rsh="))
        self.assertEqual(option, "--rsh='/opt/lib (x)/rsync-paced-rsh' --local 100M")


class TestRsyncLogWrapperBehavior(unittest.TestCase):
    """Executing the built log wrappers end to end with fake rsync/ssh.

    The wrapper's contract: the full rsync stream still reaches the rsync
    log (on the "remote" host for pulls — the fake ssh executes the shipped
    command string locally), the process exits with rsync's rc, and the
    session-visible tail (header + last lines on stdout) appears only when
    rsync fails. Before the tee fix the runner captured nothing at all from
    log-wrapped steps, so a failure left only the bare exit-code label.
    """

    _LINE_COUNT = 20

    def _run_wrapper(self, rc, source, extra_lines=""):
        """Build the wrapper against fakes; return (proc, log_text)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bindir = os.path.join(tmpdir, "bin")
            os.mkdir(bindir)
            lines = "\n".join(f"echo line-{i}" for i in range(self._LINE_COUNT))
            self._write_executable(
                os.path.join(bindir, "rsync"),
                f"#!/bin/bash\n{extra_lines}\n{lines}\nexit {rc}\n",
            )
            # The fake ssh executes its last argument (the remote command
            # string) in a local shell, so the log-ship "cat >> $_rl" appends
            # stdin to the tmpdir log and the setup script runs for real.
            self._write_executable(
                os.path.join(bindir, "ssh"),
                '#!/bin/bash\nexec bash -c "${*: -1}"\n',
            )
            log_path = os.path.join(tmpdir, "rsync-pull.log")
            step = command_builders.build_rsync_command(
                source, os.path.join(tmpdir, "dst"), remote_log_path=log_path
            )
            env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"])
            proc = subprocess.run(
                step.command,
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
                check=False,
            )
            with open(log_path) as f:
                log_text = f.read()
            return proc, log_text

    @staticmethod
    def _write_executable(path, content):
        with open(path, "w") as f:
            f.write(content)
        os.chmod(path, 0o755)

    def test_pull_failure_exits_with_rc_and_prints_the_tail(self):
        proc, log_text = self._run_wrapper(11, "remote:/src")
        self.assertEqual(proc.returncode, 11)
        self.assertIn("rsync exited rc=11; last output lines:", proc.stdout)
        tail_lines = command_builders._RSYNC_FAILURE_TAIL_LINES
        self.assertIn(f"line-{self._LINE_COUNT - 1}", proc.stdout)
        self.assertIn(f"line-{self._LINE_COUNT - tail_lines}", proc.stdout)
        self.assertNotIn(f"line-{self._LINE_COUNT - tail_lines - 1}\n", proc.stdout)
        # The full stream still reached the rsync log.
        self.assertEqual(log_text.count("line-"), self._LINE_COUNT)

    def test_pull_success_prints_nothing_and_logs_everything(self):
        proc, log_text = self._run_wrapper(0, "remote:/src")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(log_text.count("line-"), self._LINE_COUNT)

    def test_local_failure_exits_with_rc_and_prints_the_tail(self):
        proc, log_text = self._run_wrapper(23, "/src")
        self.assertEqual(proc.returncode, 23)
        self.assertIn("rsync exited rc=23; last output lines:", proc.stdout)
        self.assertEqual(log_text.count("line-"), self._LINE_COUNT)

    def test_failure_also_echoes_the_transports_own_lines(self):
        # The paced transport's processes speak once, right before rsync's
        # fallout buries the line under progress output (2026-12-01: the
        # pacer's would-block message sat 70 lines above the tail). Their
        # lines are echoed from wherever they sit in the captured stream,
        # with their position in it; the tail itself is unchanged.
        speaker = "pace_stream: [Errno 11] write could not complete without blocking"
        proc, _ = self._run_wrapper(12, "remote:/src", extra_lines=f'echo "{speaker}"')
        self.assertEqual(proc.returncode, 12)
        self.assertIn("rsync exited rc=12; last output lines:", proc.stdout)
        self.assertIn(
            "paced transport diagnostics (pace_stream / rsync-paced-rsh; "
            "line: text, from the complete rsync output):",
            proc.stdout,
        )
        # Line 1 of the capture: the speaker ran before the 20 numbered lines.
        self.assertIn(f"1:{speaker}", proc.stdout)
        tail_lines = command_builders._RSYNC_FAILURE_TAIL_LINES
        self.assertNotIn(f"line-{self._LINE_COUNT - tail_lines - 1}\n", proc.stdout)

    def test_transport_lines_are_echoed_for_a_local_copy_too(self):
        speaker = "rsync-paced-rsh: pace_stream.py not found beside it"
        proc, _ = self._run_wrapper(2, "/src", extra_lines=f'echo "{speaker}"')
        self.assertEqual(proc.returncode, 2)
        self.assertIn(f"1:{speaker}", proc.stdout)


class TestSendReceiveMetadata(unittest.TestCase):
    """build_send_receive_command attaches source/dest/label metadata."""

    def test_send_receive_step_has_metadata(self):
        variables = {"label": "dailybackup"}
        step = command_builders.build_send_receive_command(
            "threeamigos/proxmox",
            "fivebays/threeamigos/proxmox",
            variables,
            "/usr/local/lib/zfsutilities/current/bin",
            "@dailybackup-2026-06-11T12:00-d",
            dryrun=False,
        )
        self.assertIsNotNone(step.metadata)
        self.assertEqual(step.metadata["source"], "threeamigos/proxmox")
        self.assertEqual(step.metadata["dest"], "fivebays/threeamigos/proxmox")
        self.assertEqual(step.metadata["label"], "dailybackup")

    def test_send_receive_step_metadata_defaults_label(self):
        step = command_builders.build_send_receive_command(
            "tank/src",
            "backup/tank/src",
            {},
            "/usr/local/lib/zfsutilities/current/bin",
            "@dailybackup-2026-06-11T12:00-d",
            dryrun=False,
        )
        self.assertEqual(step.metadata["label"], "dailybackup")


class TestBuildSendReceiveCommand(unittest.TestCase):
    def test_includes_basic_variables(self):
        variables = {
            "doincrementals": "Y",
            "dointermediates": "N",
            "allow_destructive": "N",
            "receive_F_option": "F",
            "releaseholds": "N",
            "autoresume": "Y",
            "verify_after_transfer": "Y",
        }
        step = command_builders.build_send_receive_command(
            "tank/src", "tank/dst", variables, "/opt/bin", "@snap", dryrun=False
        )
        self.assertIsInstance(step, BashStep)
        self.assertFalse(step.is_rsync)
        self.assertTrue(step.fatal)
        golden.check(self, step.command)

    def test_autoproceed_defaults_to_y(self):
        step = command_builders.build_send_receive_command("src", "dst", {}, "/bin", "@snap")
        self.assertIn('autoproceed="Y"', step.command[2])

    def test_autoproceed_follows_the_variable(self):
        step = command_builders.build_send_receive_command(
            "src", "dst", {"autoproceed": "N"}, "/bin", "@snap"
        )
        self.assertIn('autoproceed="N"', step.command[2])
        self.assertNotIn('autoproceed="Y"', step.command[2])

    def test_autoproceed_normalizes_blank_none_and_whitespace(self):
        for raw, expected in ((None, "Y"), ("", "Y"), ("   ", "Y"), (" N ", "N"), (" Y ", "Y")):
            with self.subTest(raw=raw):
                step = command_builders.build_send_receive_command(
                    "src", "dst", {"autoproceed": raw}, "/bin", "@snap"
                )
                self.assertIn(f'autoproceed="{expected}"', step.command[2])

    def test_includes_array(self):
        variables = {"includes": "foo bar"}
        step = command_builders.build_send_receive_command("src", "dst", variables, "/bin", "@snap")
        golden.check(self, step.command)

    def test_excludes_array(self):
        variables = {"excludes": "temp cache"}
        step = command_builders.build_send_receive_command("src", "dst", variables, "/bin", "@snap")
        golden.check(self, step.command)

    def test_dryrun_prefix(self):
        variables = {}
        step = command_builders.build_send_receive_command(
            "src", "dst", variables, "/bin", "@snap", dryrun=True
        )
        golden.check(self, step.command)
        self.assertNotIn("msg_level", step.command[2])

    def test_releaseholds_tags_default(self):
        variables = {"releaseholds": "Y"}
        step = command_builders.build_send_receive_command("src", "dst", variables, "/bin", "@snap")
        golden.check(self, step.command)

    def test_releaseholds_tags_custom(self):
        variables = {"releaseholds": "Y", "releaseholds_tags": "custom-*"}
        step = command_builders.build_send_receive_command("src", "dst", variables, "/bin", "@snap")
        golden.check(self, step.command)


class TestBuildPrePostBackupCommands(unittest.TestCase):
    def test_pre_backup(self):
        step = command_builders.build_pre_backup_command("echo hello")
        self.assertTrue(step.fatal)
        self.assertEqual(step.description, "Pre-backup command")
        golden.check(self, step.command)

    def test_post_backup(self):
        step = command_builders.build_post_backup_command("echo done")
        self.assertFalse(step.fatal)
        self.assertEqual(step.description, "Post-backup command")
        golden.check(self, step.command)


class TestBuildBackupPruneCommand(unittest.TestCase):
    def test_basic(self):
        step = command_builders.build_backup_prune_command(
            "/bin",
            "dailybackup",
            [("threeamigos/proxmox", "fivebays"), ("NVME1", "fivebays")],
            {},
        )
        self.assertFalse(step.fatal)
        self.assertIn("Prune snapshots (2 backup steps)", step.description)
        golden.check(self, step.command)

    def test_source_entry_precedes_destination_mapping(self):
        """Each source dataset is added before its destination mapping."""
        step = command_builders.build_backup_prune_command(
            "/bin",
            "dailybackup",
            [("threeamigos/proxmox", "fivebays")],
            {},
        )
        golden.check(self, step.command)
        bash_script = step.command[2]
        source_pos = bash_script.index('prune_datasets+=("$_fs"); ')
        dest_pos = bash_script.index('prune_datasets+=("${destfs}${_restorefs}"); ')
        self.assertLess(source_pos, dest_pos)

    def test_selection_criteria_forwarded(self):
        step = command_builders.build_backup_prune_command(
            "/bin",
            "dailybackup",
            [("tank", "fivebays")],
            {
                "includes": "proxmox",
                "excludes": "vm-100 =tank/scratch",
                "startwith": "=tank/a",
                "endwith": "z",
            },
        )
        golden.check(self, step.command)

    def test_empty_result_exits_zero(self):
        step = command_builders.build_backup_prune_command(
            "/bin", "dailybackup", [("tank", "fivebays")], {}
        )
        golden.check(self, step.command)

    def test_removequalifiers_variable(self):
        step = command_builders.build_backup_prune_command(
            "/bin",
            "dailybackup",
            [("tank", "fivebays")],
            {"sourcefsremovequalifiers": "1"},
        )
        golden.check(self, step.command)

    def test_dedup_and_dryrun(self):
        step = command_builders.build_backup_prune_command(
            "/bin",
            "dailybackup",
            [("tank", "fivebays"), ("tank", "fivebays")],
            {},
            dryrun=True,
        )
        golden.check(self, step.command)

    def test_manifest_store_sourced_and_derived_per_step(self):
        """Each step derives its manifest store via propmanifest_dataset."""
        step = command_builders.build_backup_prune_command(
            "/bin",
            "dailybackup",
            [("threeamigos/proxmox", "fivebays"), ("NVME1", "fivebays")],
            {},
        )
        bash_script = step.command[2]
        self.assertIn('source "$mydir/../lib/property-manifest-lib.sh"', bash_script)
        self.assertEqual(bash_script.count('_mds=$(propmanifest_dataset "$destfs" "$sourcefs")'), 2)

    def test_manifest_store_added_after_destination_mappings(self):
        """The store joins prune_datasets after the step's dataset mappings."""
        step = command_builders.build_backup_prune_command(
            "/bin", "dailybackup", [("threeamigos/proxmox", "fivebays")], {}
        )
        bash_script = step.command[2]
        dest_pos = bash_script.index('prune_datasets+=("${destfs}${_restorefs}");')
        store_pos = bash_script.index('prune_datasets+=("$_mds");')
        self.assertLess(dest_pos, store_pos)
        # Existence-guarded and deduplicated like every other entry.
        self.assertIn('if zfs list -H -o name "$_mds" >/dev/null 2>&1; then', bash_script)
        self.assertIn('if [[ -z ${_prune_seen["$_mds"]+x} ]]; then', bash_script)


class TestRsyncFailureDiagnosis(unittest.TestCase):
    """_diagnose_rsync_failure explains common rsync failure modes."""

    def test_success_returns_empty(self):
        self.assertEqual(command_builders._diagnose_rsync_failure(0, []), "")

    def test_paced_transport_failure_is_named_before_rsyncs_fallout(self):
        # The transport's own message is the cause; rsync's broken-pipe and
        # end-of-stream lines that follow are fallout (2026-12-01).
        diagnosis = command_builders._diagnose_rsync_failure(
            12,
            [
                "pace_stream: [Errno 11] write could not complete without blocking",
                "rsync: [sender] write error: Broken pipe (32)",
                "rsync error: error in socket IO (code 10) at io.c(883) [sender=3.2.8]",
                "rsync: connection unexpectedly closed (35927758 bytes received so far) [receiver]",
            ],
        )
        self.assertIn("paced transport failed", diagnosis.lower())
        self.assertIn("[Errno 11] write could not complete without blocking", diagnosis)

    def test_transport_helper_failure_is_named_too(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            10, ["rsync-paced-rsh: pace_stream.py not found beside it"]
        )
        self.assertIn("paced transport failed", diagnosis.lower())
        self.assertIn("not found beside it", diagnosis)

    def test_partial_transfer(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            23,
            [
                'rsync: send_files failed to open "foo": Permission denied (13)',
            ],
        )
        self.assertIn("Partial transfer due to error", diagnosis)

    def test_vanished_source_files(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            24,
            [
                'file has vanished: "/src/foo"',
            ],
        )
        self.assertIn("vanished", diagnosis.lower())

    def test_connection_refused(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            255,
            [
                "ssh: connect to host tweety port 22: Connection refused",
            ],
        )
        self.assertIn("connection refused", diagnosis.lower())

    def test_no_route_to_host(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            255,
            [
                "ssh: connect to host tweety port 22: No route to host",
            ],
        )
        self.assertIn("reachable", diagnosis.lower())

    def test_permission_denied(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            255,
            [
                "root@tweety: Permission denied (publickey).",
            ],
        )
        self.assertIn("permission denied", diagnosis.lower())

    def test_timeout(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            30,
            [
                "rsync error: timeout in data send/receive (code 30)",
            ],
        )
        self.assertIn("timeout", diagnosis.lower())

    def test_no_space_left(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            11,
            [
                'rsync: write failed on "/dst/foo": No space left on device (28)',
            ],
        )
        self.assertIn("no space left", diagnosis.lower())

    def test_unknown_exit_code(self):
        diagnosis = command_builders._diagnose_rsync_failure(99, ["rsync: unexplained failure"])
        self.assertIn("exit code 99", diagnosis)
        self.assertIn("unknown error", diagnosis)

    def test_rc11_mkdir_enoent_names_destination(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            11,
            [
                (
                    'rsync: [Receiver] mkdir "/threeamigos/proxmox/Stewie/etc" failed: '
                    "No such file or directory (2)"
                ),
            ],
        )
        self.assertIn("unreachable", diagnosis)
        self.assertIn("shadowed", diagnosis)

    def test_rc11_without_mkdir_stays_file_io(self):
        diagnosis = command_builders._diagnose_rsync_failure(
            11,
            ["rsync: write error: Broken pipe (32)"],
        )
        self.assertEqual(diagnosis, "Error in file I/O")


class TestPrepareRsyncDestination(unittest.TestCase):
    """Local rsync destinations are fenced against bad ZFS mount chains."""

    def _fake_mount_rows(self, m, rows):
        stdout = "\n".join(f"{name}\t{mp}\t{mounted}" for name, mp, mounted in rows)
        m.set_command_handler(
            r"zfs list -H -o name,mountpoint,mounted",
            lambda cmd, **kwargs: m._completed(stdout),
        )

    def test_remote_destination_passes_unfenced(self):
        zfs_calls = []
        with mock_subprocess() as m:
            m.set_command_handler(
                r"zfs list",
                lambda cmd, **kwargs: zfs_calls.append(cmd) or m._completed(""),
            )
            ok = command_builders.prepare_rsync_destination("/src", "tweety:/dst", False)
        self.assertTrue(ok)
        self.assertEqual(zfs_calls, [])

    def test_shadowed_dataset_refuses_step(self):
        with mock_subprocess() as m:
            # Both datasets report mounted=yes, but their mountpoints do not
            # resolve to real mountpoints (the pool root covers them).
            self._fake_mount_rows(
                m,
                [
                    ("tank", "/nonexistent-pool", "yes"),
                    ("tank/proxmox", "/nonexistent-pool/proxmox", "yes"),
                ],
            )
            with capture_logs() as logs:
                ok = command_builders.prepare_rsync_destination(
                    "/etc/", "/nonexistent-pool/proxmox/host/etc/", False
                )
        self.assertFalse(ok)
        self.assertTrue(any("shadowed" in msg for msg in logs))

    def test_unmounted_dataset_refuses_step(self):
        with mock_subprocess() as m:
            self._fake_mount_rows(m, [("tank/proxmox", "/mnt/tank/proxmox", "no")])
            with capture_logs() as logs:
                ok = command_builders.prepare_rsync_destination(
                    "/etc/", "/mnt/tank/proxmox/etc", False
                )
        self.assertFalse(ok)
        self.assertTrue(any("is not mounted" in msg for msg in logs))

    def test_zfs_query_failure_refuses_step(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                r"zfs list",
                lambda cmd, **kwargs: m._completed("", stderr="permission denied", rc=1),
            )
            with capture_logs() as logs:
                ok = command_builders.prepare_rsync_destination("/etc/", "/tank/etc", False)
        self.assertFalse(ok)
        self.assertTrue(any("could not verify" in msg for msg in logs))

    def test_clean_chain_creates_missing_tail(self):
        with tempfile.TemporaryDirectory() as base:
            dest = os.path.join(base, "proxmox", "host", "etc")
            with mock_subprocess() as m:
                self._fake_mount_rows(m, [("tank", base, "yes")])
                with patch("os.path.ismount", side_effect=lambda p: p == base):
                    with capture_logs() as logs:
                        ok = command_builders.prepare_rsync_destination("/etc/", dest, False)
                self.assertTrue(ok)
                self.assertTrue(os.path.isdir(dest))
            self.assertTrue(any("Created destination directory" in msg for msg in logs))

    def test_dry_run_never_creates_destination(self):
        with tempfile.TemporaryDirectory() as base:
            dest = os.path.join(base, "proxmox", "etc")
            with mock_subprocess() as m:
                self._fake_mount_rows(m, [("tank", base, "yes")])
                with patch("os.path.ismount", side_effect=lambda p: p == base):
                    with capture_logs() as logs:
                        ok = command_builders.prepare_rsync_destination("/etc/", dest, True)
                self.assertTrue(ok)
                self.assertFalse(os.path.isdir(dest))
            self.assertTrue(any("Would create destination directory" in msg for msg in logs))

    def test_non_zfs_destination_stays_unfenced(self):
        with tempfile.TemporaryDirectory() as base:
            dest = os.path.join(base, "plain", "etc")
            with mock_subprocess() as m:
                self._fake_mount_rows(m, [("tank", "/elsewhere", "yes")])
                ok = command_builders.prepare_rsync_destination("/etc/", dest, False)
                self.assertTrue(ok)
                self.assertFalse(os.path.isdir(dest))


class TestResolveRsyncRate(unittest.TestCase):
    """resolve_rsync_rate: the lower of the activity rate and enclosure caps."""

    PULL = ("remote:/src", "/tank/dst")
    BETWEEN = ("srchost:/src", "dsthost:/dst")  # rsync runs on the source host
    AVERAGE = "INFO: Step streams between other hosts; rsync's average limiter applies the rate"

    def setUp(self):
        patcher = patch.object(command_builders, "paced_rsh_path", return_value=HELPER)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _resolve(self, source, dest, activity_rate, effective, pools_on=None):
        """Resolve with a fake pool lookup and a fake resolver seam.

        *pools_on* maps a local endpoint path to its pool (a path missing
        from it is off ZFS); *effective* is what the resolver seam answers.
        Returns (rate, logged messages, repository mock).
        """
        repository = MagicMock()
        repository.effective_transfer_rate.side_effect = lambda pools, rate: effective
        pools_on = pools_on if pools_on is not None else {"/tank/dst": "tank"}
        with patch.object(
            command_builders, "pool_covering_path", side_effect=lambda p: pools_on.get(p)
        ):
            with capture_logs() as logs:
                rate = command_builders.resolve_rsync_rate(source, dest, activity_rate, repository)
        return rate, [_log_message(msg) for msg in logs], repository

    def test_pull_resolves_against_the_destination_pool(self):
        rate, logs, repository = self._resolve(*self.PULL, "100M", "100M")
        self.assertEqual(rate, "100M")
        repository.effective_transfer_rate.assert_called_once_with(["tank"], "100M")
        self.assertEqual(logs, [])

    def test_push_resolves_against_the_source_pool(self):
        _rate, _logs, repository = self._resolve(
            "/tank/src", "remote:/dst", "100M", "100M", {"/tank/src": "tank"}
        )
        repository.effective_transfer_rate.assert_called_once_with(["tank"], "100M")

    def test_local_copy_resolves_against_both_pools(self):
        pools_on = {"/tank/src": "tank", "/fivebays/dst": "fivebays"}
        _rate, _logs, repository = self._resolve(
            "/tank/src", "/fivebays/dst", "100M", "100M", pools_on
        )
        repository.effective_transfer_rate.assert_called_once_with(["tank", "fivebays"], "100M")

    def test_same_pool_on_both_ends_is_listed_once(self):
        pools_on = {"/tank/src": "tank", "/tank/dst": "tank"}
        _rate, _logs, repository = self._resolve("/tank/src", "/tank/dst", "100M", "100M", pools_on)
        repository.effective_transfer_rate.assert_called_once_with(["tank"], "100M")

    def test_remote_to_remote_touches_no_local_pool(self):
        # Caps apply on the node that streams the data; this node only
        # starts the job, so the activity rate stands alone — carried by
        # rsync's own limiter, which the session log names.
        rate, logs, repository = self._resolve(*self.BETWEEN, "100M", "60M")
        self.assertEqual(rate, "100M")
        repository.effective_transfer_rate.assert_not_called()
        self.assertEqual(logs, [f"{self.AVERAGE} 100M (srchost:/src -> dsthost:/dst)"])

    def test_endpoint_off_zfs_touches_no_pool(self):
        rate, _logs, repository = self._resolve(*self.PULL, "100M", "60M", pools_on={})
        self.assertEqual(rate, "100M")
        repository.effective_transfer_rate.assert_not_called()

    def test_enclosure_cap_tightens_the_rate_and_is_logged(self):
        rate, logs, _repository = self._resolve(*self.PULL, "100M", "60M")
        self.assertEqual(rate, "60M")
        self.assertEqual(logs, ["INFO: Enclosure rate cap applied: 60M (remote:/src -> /tank/dst)"])

    def test_cap_applies_with_no_activity_rate(self):
        rate, logs, repository = self._resolve(*self.PULL, "", "175M")
        repository.effective_transfer_rate.assert_called_once_with(["tank"], "")
        self.assertEqual(rate, "175M")
        self.assertEqual(
            logs, ["INFO: Enclosure rate cap applied: 175M (remote:/src -> /tank/dst)"]
        )

    def test_looser_cap_leaves_nothing_to_announce(self):
        rate, logs, _repository = self._resolve(*self.PULL, "100M", "100M")
        self.assertEqual(rate, "100M")
        self.assertEqual(logs, [])

    def test_resolver_failure_fails_open_to_the_activity_rate(self):
        # The real seam logs its own WARN and hands back the activity rate;
        # the step then runs at that rate with no cap line of its own.
        rate, logs, _repository = self._resolve(*self.PULL, "100M", "100M")
        self.assertEqual(rate, "100M")
        self.assertEqual(logs, [])

    def test_surrounding_space_is_stripped_before_resolving(self):
        rate, _logs, repository = self._resolve(*self.PULL, " 100M ", "60M")
        repository.effective_transfer_rate.assert_called_once_with(["tank"], "100M")
        self.assertEqual(rate, "60M")

    def test_sub_minimum_rate_is_honored_exactly_by_a_paced_step(self):
        # The pacer has no floor: 600 bytes/s is paced as typed, with nothing
        # to announce, and the command carries the paced transport.
        rate, logs, _repository = self._resolve(*self.PULL, "600", "600")
        self.assertEqual(rate, "600")
        self.assertEqual(logs, [])
        step = command_builders.build_rsync_command(*self.PULL, rate_limit=rate)
        self.assertIn("--rsh=/LIB/rsync-paced-rsh 600", step.command)
        self.assertNotIn("--bwlimit", " ".join(step.command))

    def test_paced_sub_minimum_cap_rate_gets_the_cap_line_only(self):
        _rate, logs, _repository = self._resolve(*self.PULL, "600", "500")
        self.assertEqual(
            logs,
            ["INFO: Enclosure rate cap applied: 500 (remote:/src -> /tank/dst)"],
        )

    def test_remote_to_remote_ceiling_clamp_is_logged(self):
        # rsync's own limiter, with its bounds, survives only here.
        rate, logs, _repository = self._resolve(*self.BETWEEN, "2E", "2E")
        self.assertEqual(
            logs,
            [
                f"{self.AVERAGE} 2E (srchost:/src -> dsthost:/dst)",
                (
                    "INFO: Rate limit '2E' is above rsync's 2T ceiling; pulling at 2147483647K "
                    "(srchost:/src -> dsthost:/dst)"
                ),
            ],
        )
        step = command_builders.build_rsync_command(*self.BETWEEN, rate_limit=rate)
        self.assertIn("--bwlimit=2147483647K", step.command[2])

    def test_remote_to_remote_floor_is_logged(self):
        rate, logs, _repository = self._resolve(*self.BETWEEN, "600", "600")
        self.assertEqual(
            logs,
            [
                f"{self.AVERAGE} 600 (srchost:/src -> dsthost:/dst)",
                (
                    "INFO: Rate limit '600' is below rsync's 1K minimum; pulling at 1K "
                    "(srchost:/src -> dsthost:/dst)"
                ),
            ],
        )
        step = command_builders.build_rsync_command(*self.BETWEEN, rate_limit=rate)
        self.assertIn("--bwlimit=1K", step.command[2])

    def test_missing_helper_skips_the_step_with_a_warning(self):
        # A limited step never runs silently unlimited.
        with patch.object(command_builders, "paced_rsh_path", return_value=None):
            rate, logs, _repository = self._resolve(*self.PULL, "100M", "100M")
            between_rate, _logs, _repository = self._resolve(*self.BETWEEN, "100M", "100M")
        self.assertIsNone(rate)
        self.assertEqual(
            logs,
            [
                (
                    "WARN: Skipping remote:/src -> /tank/dst: rate limit set but "
                    "lib/rsync-paced-rsh was not found"
                )
            ],
        )
        # The shape that never uses the helper is untouched.
        self.assertEqual(between_rate, "100M")

    def test_invalid_rate_skips_the_step_with_a_warning(self):
        # Never handed to rsync: an unparsable value fails the step there,
        # and 0 would mean "no limit".
        for bad in ("10oM", "0"):
            with self.subTest(rate=bad):
                rate, logs, repository = self._resolve(*self.PULL, bad, bad)
                self.assertIsNone(rate)
                self.assertEqual(
                    logs,
                    [
                        (
                            f"WARN: Skipping remote:/src -> /tank/dst: invalid rate limit {bad!r} "
                            "— use a rate value such as 100M"
                        )
                    ],
                )
                repository.effective_transfer_rate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
