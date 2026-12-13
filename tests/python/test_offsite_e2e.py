"""Offsite GUI payload end-to-end exercises — real builders, real BackupRunner.

Three layers, each self-gated so the same suite runs everywhere:

- **Mechanics** (needs GLib only): the real BackupRunner engine driven
  headless through a GLib.MainLoop — pty stdin, the input-hold REQ/ACK
  round trip, rc propagation, session-log capture.  No ZFS required.
- **Read-level scenarios** (root + zfstest1/2/3 online, e.g. the
  unprivileged dev container): dry-run payload runs; zero pool mutations.
- **Mutation-level scenarios** (privileged contexts: dev host under sudo,
  ITF guest): the full offsite matrix the GUI smoke test drives by hand —
  chain steps with holds, incrementals, rollback, resume tokens, scrub
  pause, includes/excludes.

The scenario functions themselves live in e2e_support (shared with the
ITF guest driver); this module contributes the GLib executor and the
pytest front end.
"""

import importlib.util
import os
import shlex

import e2e_support as e2e
import pytest
from command_builders import BashStep
from test_support import import_or_skip_gi, requires_gi

pytestmark = requires_gi

gi = import_or_skip_gi("gi")
gi.require_version("GLib", "2.0")

# One module object for every suite, never replaced: a copy cached under
# another suite's mock_gtk carries a mock GLib, and the real engine binds
# the real one for its own runs (e2e_support.real_glib_bound).
backup_runner = import_or_skip_gi("backup_runner")

# ---------------------------------------------------------------------------
# Mechanics: the real BackupRunner engine, no ZFS needed
# ---------------------------------------------------------------------------

# The real-engine executor is shared with the ITF guest driver.
BackupRunnerExecutor = e2e.RunnerExecutor


class _StubLogIndex:
    """LogIndex stand-in so mechanics runs never touch the real index."""

    @staticmethod
    def load():
        return _StubLogIndex()

    def set_status(self, *args, **kwargs):
        pass

    def save(self):
        pass


def isolate_runner_state(monkeypatch, tmp_path):
    """Session logs into tmp; rsync-log truncation and the log index are
    GUI conveniences outside the scope of these exercises."""
    import session_log

    def _create_session_log(runner_self):
        path = session_log.create_session_log_file(
            runner_self._get_tab_type(), session_log_dir=str(tmp_path)
        )
        runner_self._session_log_file = path
        return path

    monkeypatch.setattr(
        backup_runner.BackupRunner,
        "_create_session_log_file",
        _create_session_log,
    )
    monkeypatch.setattr(backup_runner, "_truncate_rsync_log", lambda: None)
    monkeypatch.setattr(session_log, "LogIndex", _StubLogIndex)
    e2e.pin_payload_env(monkeypatch, tmp_path)


class TestBackupRunnerMechanics:
    @pytest.fixture(autouse=True)
    def _isolate_runner_state(self, tmp_path, monkeypatch):
        isolate_runner_state(monkeypatch, tmp_path)
        yield

    def _run(self, step, timeout=60):
        return BackupRunnerExecutor().run_step(step, timeout=timeout)

    def test_benign_step_rc0(self):
        step = BashStep(["bash", "-c", "echo hello-from-payload; exit 0"], "mechanics: echo")
        result = self._run(step)
        assert result.rc == 0
        assert not result.cancelled and not result.timed_out
        assert "hello-from-payload" in result.output

    def test_rc_propagation(self):
        # GUI steps are fatal: a non-zero step rc must reach on_complete.
        step = BashStep(["bash", "-c", "exit 7"], "mechanics: rc7", is_rsync=False, fatal=True)
        result = self._run(step)
        assert result.rc == 7
        assert not result.cancelled

    def test_input_hold_roundtrip(self):
        """A GUI-style prompt must surface as a REQ, get answered, never leak."""
        payload = (
            "source ~/bashinit; bashinit; "
            'if ask_yn "Proceed with the test?"; then echo ANSWER-YES; exit 0; '
            "else echo ANSWER-NO; exit 0; fi"
        )
        step = BashStep(["bash", "-c", payload], "mechanics: ask_yn")
        result = self._run(step)
        assert result.rc == 0
        assert "ANSWER-NO" in result.output
        assert len(result.prompts) == 1
        assert "Proceed with the test?" in result.prompts[0][1]
        # The side-channel markers are intercepted, never logged as output.
        assert "ZFSU-INPUT-" not in result.output

    def test_pty_echo_off(self):
        """The auto-answer must not be echoed back into the output stream."""
        payload = 'source ~/bashinit; bashinit; ask_yn "Anybody there?"; echo "rc=$?"'
        step = BashStep(["bash", "-c", payload], "mechanics: echo-off")
        result = self._run(step)
        assert "rc=1" in result.output
        assert "\nn\n" not in result.output

    def test_msg_level_opens_the_gate_for_one_run(self):
        """msg_level reaches the step's environment and is restored after."""
        payload = (
            f"source {shlex.quote(e2e.BIN_DIR + '/bashinit')}; "
            'echo "GATE=${ZFSUTILITIES_MSG_LEVEL:-none}"'
        )
        step = BashStep(["bash", "-c", payload], "mechanics: msg_level")
        executor = BackupRunnerExecutor()
        # The gate may be set by whatever drives this suite; the runs must
        # leave it exactly as they found it, and a run that opens no gate
        # shows the driving value.
        gate_before = os.environ.get("ZFSUTILITIES_MSG_LEVEL")
        ungated = f"GATE={gate_before or 'none'}"
        plain = executor.run_step(step, timeout=60)
        opened = executor.run_step(step, timeout=60, msg_level="VERB")
        closed = executor.run_step(step, timeout=60)
        assert plain.rc == 0 and opened.rc == 0 and closed.rc == 0
        assert ungated in plain.output
        assert "GATE=VERB" in opened.output
        assert ungated in closed.output
        assert os.environ.get("ZFSUTILITIES_MSG_LEVEL") == gate_before


class TestPtyExecutorMechanics:
    """The pty executor's message-level gate: pool-free, needs no display."""

    @pytest.fixture(autouse=True)
    def _isolate_runner_state(self, tmp_path, monkeypatch):
        isolate_runner_state(monkeypatch, tmp_path)
        yield

    def test_msg_level_opens_the_gate_for_one_run(self, monkeypatch):
        """A VERB line stays off the terminal under the default gate and
        reaches the output with the gate opened for that run only."""
        # The default gate is this test's premise: whatever drives the suite
        # must not have opened it already.
        monkeypatch.delenv("ZFSUTILITIES_MSG_LEVEL", raising=False)
        payload = (
            f"source {shlex.quote(e2e.BIN_DIR + '/bashinit')}; "
            'log_verb "gate-test line"; echo "GATE=${ZFSUTILITIES_MSG_LEVEL:-none}"'
        )
        step = BashStep(["bash", "-c", payload], "pty mechanics: msg_level")
        # This test sources e2e.BIN_DIR/bashinit directly, not ~/bashinit, so
        # it must not depend on which lane ~/bashinit currently points at.
        monkeypatch.setattr(e2e.PtyExecutor, "ensure_bashinit", staticmethod(lambda: None))
        executor = e2e.PtyExecutor(input_hold=False)
        plain = executor.run_step(step, timeout=60)
        opened = executor.run_step(step, timeout=60, msg_level="VERB")
        assert plain.rc == 0 and opened.rc == 0
        assert "GATE=none" in plain.output
        assert "VERB: gate-test line" not in plain.output
        assert "GATE=VERB" in opened.output
        assert "VERB: gate-test line" in opened.output

    @pytest.mark.parametrize(
        "name,fn,level,engine",
        [
            pytest.param(name, fn, level, engine, id=name)
            for name, fn, level, engine in e2e.scenarios_matching(("offsite-negative-control",))
        ],
    )
    def test_negative_controls(self, name, fn, level, engine):
        fn(e2e.Harness(BackupRunnerExecutor(), e2e.DatasetRegistry()))


# ---------------------------------------------------------------------------
# Scenario matrix: offsite GUI payloads
# ---------------------------------------------------------------------------

OFFSITE_SCENARIOS = [
    pytest.param(name, fn, level, engine, id=name)
    for name, fn, level, engine in e2e.scenarios_matching(("offsite-",))
    if level != "none"
]


# Evaluated at import: when the home-folder link serves another checkout's
# helper functions, the reason names both trees.
_PAYLOAD_SKIP_REASON = e2e.payload_skip_reason()


@pytest.mark.skipif(
    _PAYLOAD_SKIP_REASON is not None,
    reason=_PAYLOAD_SKIP_REASON or "payload scenarios can run here",
)
class TestOffsitePayloadScenarios:
    @pytest.fixture(autouse=True)
    def _pin_payload_env(self, tmp_path, monkeypatch):
        e2e.pin_payload_env(monkeypatch, tmp_path)

    @pytest.mark.parametrize("name,fn,level,engine", OFFSITE_SCENARIOS)
    def test_offsite_scenario(self, name, fn, level, engine):
        if level == "mutation" and not e2e.mutation_capable():
            pytest.skip(
                "dataset mutations unavailable (unprivileged context); "
                "run via the ITF guest driver for the full matrix"
            )
        registry = e2e.DatasetRegistry()
        try:
            fn(e2e.Harness(BackupRunnerExecutor(), registry))
        finally:
            leftovers = registry.cleanup()
        assert not leftovers, f"cleanup could not destroy: {leftovers}"
        e2e.assert_no_residuals(registry)


class TestMatrixAccounting:
    """run_matrix and the guest driver: what a skipped scenario counts as."""

    class _Registry:
        """Stands in for the dataset registry: nothing to clean, nothing left."""

        def cleanup(self):
            return []

    @staticmethod
    def _matrix(monkeypatch):
        def skips(h):
            raise e2e.SkipScenario("the GLib binding is unavailable")

        def fails(h):
            raise e2e.E2EError("boom")

        def passes(h):
            return None

        matrix = [
            ("one", skips, "none", "runner"),
            ("two", fails, "none", "pty"),
            ("three", passes, "none", "pty"),
        ]
        monkeypatch.setattr(e2e, "scenarios_matching", lambda prefixes=None: matrix)
        monkeypatch.setattr(e2e, "DatasetRegistry", TestMatrixAccounting._Registry)
        monkeypatch.setattr(e2e, "assert_no_residuals", lambda registry: None)

    def test_a_skipped_scenario_is_neither_passed_nor_failed(self, monkeypatch):
        self._matrix(monkeypatch)
        lines = []
        results, failed = e2e.run_matrix(lambda engine: object(), log=lines.append)
        assert [(name, ok) for name, ok, _detail in results] == [
            ("one", None),
            ("two", False),
            ("three", True),
        ]
        assert failed == ["two"]
        assert any(line.startswith("SKIP  one") for line in lines)

    @staticmethod
    def _drive(monkeypatch, results, failed):
        """Run the guest driver against a matrix that is already decided."""
        monkeypatch.setattr(e2e, "read_capable", lambda: True)
        monkeypatch.setattr(e2e, "mutation_capable", lambda: True)
        monkeypatch.setattr(e2e, "run_matrix", lambda factory, prefixes=None: (results, failed))
        driver_path = os.path.join(
            os.path.dirname(os.path.abspath(e2e.__file__)),
            "..",
            "integrated",
            "e2e",
            "payload-e2e-driver.py",
        )
        spec = importlib.util.spec_from_file_location("payload_e2e_driver", driver_path)
        driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(driver)
        return driver.main([])

    def test_the_driver_passes_only_a_run_with_every_scenario_run(
        self, tmp_path, monkeypatch, capsys
    ):
        self._link(tmp_path, monkeypatch, "helper_one() { :; }\n")
        rc = self._drive(monkeypatch, [("a", True, ""), ("b", True, "")], [])
        out = capsys.readouterr().out
        assert rc == 0
        # The line the journeys grep keeps its shape.
        assert "payload e2e: 2 passed, 0 failed, 2 total\n" in out

    def test_the_driver_fails_the_run_when_a_scenario_was_skipped(
        self, tmp_path, monkeypatch, capsys
    ):
        # The driver runs where every scenario can: one that could not run
        # leaves part of the matrix unexercised, which is no green run.
        self._link(tmp_path, monkeypatch, "helper_one() { :; }\n")
        rc = self._drive(monkeypatch, [("a", True, ""), ("b", None, "no binding")], [])
        out = capsys.readouterr().out
        assert rc == 1
        assert "payload e2e: 1 passed, 0 failed, 2 total (1 skipped)" in out
        assert "skipped scenarios: b" in out

    @staticmethod
    def _link(tmp_path, monkeypatch, served):
        """Point `~/bashinit` at a file holding *served*; this checkout's
        helpers are a file beside it holding one definition."""
        home = tmp_path / "home"
        checkout = tmp_path / "checkout"
        home.mkdir()
        checkout.mkdir()
        (home / "bashinit").write_text(served)
        (checkout / "bashinit").write_text("helper_one() { :; }\n")
        monkeypatch.setattr(e2e.os.path, "expanduser", lambda name: str(home / "bashinit"))
        monkeypatch.setattr(e2e, "BIN_DIR", str(checkout))
        return home / "bashinit", checkout / "bashinit"

    def test_a_link_serving_this_checkouts_helpers_is_no_problem(self, tmp_path, monkeypatch):
        link, here = self._link(tmp_path, monkeypatch, "helper_one() { :; }\n")
        assert e2e.bashinit_link_problem() is None
        e2e.ensure_bashinit()
        assert os.path.lexists(link) and os.path.exists(here)

    def test_a_link_serving_another_checkout_names_both_trees(self, tmp_path, monkeypatch):
        link, here = self._link(tmp_path, monkeypatch, "helper_two() { :; }\n")
        problem = e2e.bashinit_link_problem()
        assert str(link) in problem and str(here) in problem
        # The comparison is by content: the name it points at is not read.
        monkeypatch.setattr(e2e.os.path, "realpath", lambda path: "/elsewhere/bashinit")
        assert "/elsewhere/bashinit" in e2e.bashinit_link_problem()

    def test_a_run_through_a_foreign_link_is_refused_not_mixed(self, tmp_path, monkeypatch):
        self._link(tmp_path, monkeypatch, "helper_two() { :; }\n")
        with pytest.raises(e2e.BashinitMismatch) as raised:
            e2e.PtyExecutor().run_step(BashStep(["bash", "-c", "echo payload"], "echo"))
        assert "bin/bashinit" in str(raised.value)

    def test_the_driver_fails_the_run_when_the_link_serves_another_checkout(
        self, monkeypatch, tmp_path, capsys
    ):
        link, here = self._link(tmp_path, monkeypatch, "helper_two() { :; }\n")
        rc = self._drive(monkeypatch, [], [])
        captured = capsys.readouterr()
        assert rc == 2
        assert str(link) in captured.err and str(here) in captured.err
        assert "payload e2e:" not in captured.out
