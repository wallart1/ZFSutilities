"""The captured-output cap of the Python test bootstrap (conftest.py)."""

import os
import unittest.mock

import pytest


def _bootstrap(pytestconfig):
    """Return the bootstrap pytest loaded (its module) and its report hook.

    The hook is taken from the registration, never through an import: an
    import here would make a second copy of the module.
    """
    for impl in pytestconfig.hook.pytest_runtest_logreport.get_hookimpls():
        if impl.plugin_name.endswith("conftest.py"):
            return impl.plugin, impl.function
    raise AssertionError("the bootstrap's report hook is not registered")


def _report(sections):
    """A stand-in for a test report: only its sections matter here."""

    class _Report:
        pass

    report = _Report()
    report.sections = sections
    return report


class TestCapCaptureSection:
    def test_text_that_fits_is_returned_as_it_is(self, pytestconfig):
        bootstrap, _hook = _bootstrap(pytestconfig)
        text = "x" * (bootstrap._CAPTURE_LIMIT - 1)
        assert bootstrap.cap_capture_section(text) == text

    def test_text_exactly_at_the_limit_is_returned_as_it_is(self, pytestconfig):
        bootstrap, _hook = _bootstrap(pytestconfig)
        text = "x" * bootstrap._CAPTURE_LIMIT
        assert bootstrap.cap_capture_section(text) == text

    def test_an_empty_text_stays_empty(self, pytestconfig):
        bootstrap, _hook = _bootstrap(pytestconfig)
        assert bootstrap.cap_capture_section("") == ""

    def test_long_text_keeps_its_head_and_counts_the_rest(self, pytestconfig):
        # A small limit keeps the proof cheap; the arithmetic is the limit's.
        bootstrap, _hook = _bootstrap(pytestconfig)
        with unittest.mock.patch.object(bootstrap, "_CAPTURE_LIMIT", 10):
            cut = bootstrap.cap_capture_section("abcdefghijKLMNOP")
        assert cut == "abcdefghij\n[... 6 character(s) of output left out ...]"

    def test_one_character_over_the_limit_is_cut(self, pytestconfig):
        bootstrap, _hook = _bootstrap(pytestconfig)
        with unittest.mock.patch.object(bootstrap, "_CAPTURE_LIMIT", 3):
            cut = bootstrap.cap_capture_section("abcd")
        assert cut == "abc\n[... 1 character(s) of output left out ...]"


class TestReportHook:
    def test_every_section_is_cut_and_the_names_stay(self, pytestconfig):
        bootstrap, hook = _bootstrap(pytestconfig)
        with unittest.mock.patch.object(bootstrap, "_CAPTURE_LIMIT", 8):
            report = _report(
                [
                    ("Captured stdout call", "a" * 12),
                    ("Captured stderr call", "short"),
                ]
            )
            hook(report)
        names = [name for name, _text in report.sections]
        assert names == ["Captured stdout call", "Captured stderr call"]
        expected = "a" * 8 + "\n[... 4 character(s) of output left out ...]"
        assert report.sections[0][1] == expected
        assert report.sections[1][1] == "short"

    def test_a_report_without_capture_is_left_alone(self, pytestconfig):
        _unused, hook = _bootstrap(pytestconfig)
        report = _report([])
        hook(report)
        assert report.sections == []

    def test_a_real_size_capture_stays_far_below_the_channel_limit(self, pytestconfig):
        # The real limit, against a capture several times its size: the
        # result stays far below the 2 GiB an execnet channel cannot carry.
        bootstrap, _hook = _bootstrap(pytestconfig)
        capture = "line of output\n" * 400_000  # about 6 MiB
        cut = bootstrap.cap_capture_section(capture)
        assert len(cut) < bootstrap._CAPTURE_LIMIT + 100
        assert cut.startswith("line of output\n" * 10_000)


def test_the_hook_runs_before_the_report_is_sent_away(pytestconfig):
    """On a worker, the cap is called before pytest-xdist sends the report.

    pytest calls the registrations in the reverse of the order they are
    stored in; the worker's sender is pytest-xdist's interactor.
    """
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.skip("needs a run with pytest-xdist")
    call_order = list(reversed(pytestconfig.hook.pytest_runtest_logreport.get_hookimpls()))
    is_bootstrap = [impl.plugin_name.endswith("conftest.py") for impl in call_order]
    is_sender = [type(impl.plugin).__name__ == "WorkerInteractor" for impl in call_order]
    assert True in is_bootstrap
    assert True in is_sender
    assert is_bootstrap.index(True) < is_sender.index(True)
