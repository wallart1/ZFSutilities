"""Modal-dialog dimming: run_dialog/dimmed_modal state machine.

While a modal dialog is on screen every other toplevel window has its
contents covered by a translucent black sheet (``gui_helpers._ModalSheet``,
a layer inside the window; darkness ``gui_helpers.MODAL_DIM_DARKNESS``) and
is uncovered when the dialog closes (see test_modal_dim_wiring.py for the
sweep that routes every dialog display through these helpers, and
test_modal_sheet_realized.py for the sheet's real-widget behavior). These
tests drive the state machine under ``mock_gtk`` with fake toplevel
windows and a fake sheet factory, so the cover/uncover traffic is
observable without a display.
"""

import os
import sys
from contextlib import contextmanager

import pytest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from test_support import import_gui_fresh, mock_gtk


class _FakeSheet:
    """Sheet stand-in: a window is covered while ``closed`` is False."""

    def __init__(self, target):
        self.target = target
        self.closed = False
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        self.closed = True


def _broken_close(self):
    self.close_calls += 1
    raise RuntimeError("sheet gone with its window")


class _FakeWindow:
    """Toplevel/dialog stand-in recording cover traffic and run() calls.

    Real dialogs are toplevels too, so one class plays both roles; windows
    that never run() simply keep ``run_calls`` at zero. ``covered`` lists
    the sheets ever laid over the window, open ones last.
    """

    def __init__(self, response=-6):
        self.covered = []  # sheets ever laid over the window, oldest first
        self.run_calls = 0
        self.response = response

    @property
    def sheet(self):
        """The sheet currently over the window, or None."""
        for sheet in reversed(self.covered):
            if not sheet.closed:
                return sheet
        return None

    def run(self):
        self.run_calls += 1
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


@contextmanager
def _helper_with_toplevels(windows):
    """Yield gui_helpers bound to a mock_gtk listing *windows* as toplevels."""
    with mock_gtk(fresh=True) as gtk_mock:
        gtk_mock.Window.list_toplevels = staticmethod(lambda: list(windows))
        gh = import_gui_fresh("gui_helpers")
        # The real sheet needs real GTK widgets; the fakes have none, so the
        # state machine is driven through its one seam: the sheet factory.
        gh._modal_sheet_for = _fake_sheet_for
        yield gh


def _fake_sheet_for(window):
    sheet = _FakeSheet(window)
    window.covered.append(sheet)
    return sheet


def _covered(window):
    return window.sheet is not None


def test_run_dialog_dims_and_restores_sibling_windows():
    main, docs, dialog = _FakeWindow(), _FakeWindow(), _FakeWindow(response=1)
    with _helper_with_toplevels([main, docs, dialog]) as gh:
        assert gh.run_dialog(dialog) == 1
        assert dialog.run_calls == 1
        # Covered once each; uncovered: every sheet closed exactly once.
        [main_sheet], [docs_sheet] = main.covered, docs.covered
        assert main_sheet.target is main and docs_sheet.target is docs
        assert _covered(main) is False and _covered(docs) is False
        assert main_sheet.closed and docs_sheet.closed
        assert main_sheet.close_calls == 1 and docs_sheet.close_calls == 1
        assert gh._modal_dim_stack == [] and gh._dim_sheets == {}


def test_sheet_darkness_constant_is_the_sheet_alpha():
    with _helper_with_toplevels([]) as gh:
        # The sheet paints black at exactly this alpha (test_modal_sheet_realized
        # proves the painting on a real window; the constant is the contract).
        assert gh.MODAL_DIM_DARKNESS == 0.4
        assert not hasattr(gh, "MODAL_DIM_OPACITY")


def test_running_dialog_is_never_dimmed():
    dialog = _FakeWindow()
    with _helper_with_toplevels([dialog]) as gh:
        gh.run_dialog(dialog)
        assert dialog.covered == []


def test_nested_dialogs_restore_in_stack_order():
    main, d1, d2 = _FakeWindow(), _FakeWindow(), _FakeWindow()
    with _helper_with_toplevels([main, d1, d2]) as gh:
        main_sheet = None

        gh._push_modal_dim(d1)
        main_sheet = main.sheet
        assert main_sheet is not None
        assert not _covered(d1)

        gh._push_modal_dim(d2)
        # The parent dialog is just another disabled window now.
        assert _covered(d1)
        # The outer modal's sheet over main is kept, not replaced.
        assert main.covered == [main_sheet]
        gh._pop_modal_dim(d2)
        assert not _covered(d1)
        assert _covered(main)  # outer modal still open

        gh._pop_modal_dim(d1)
        assert not _covered(main)
        assert gh._modal_dim_stack == [] and gh._dim_sheets == {}


def test_run_exception_still_restores_windows():
    main = _FakeWindow()
    dialog = _FakeWindow(response=RuntimeError("run exploded"))
    with _helper_with_toplevels([main, dialog]) as gh:
        with pytest.raises(RuntimeError):
            gh.run_dialog(dialog)
        assert not _covered(main)
        assert gh._modal_dim_stack == [] and gh._dim_sheets == {}


def test_dimmed_modal_context_restores_on_block_exit_and_error():
    main, dialog = _FakeWindow(), _FakeWindow()
    with _helper_with_toplevels([main, dialog]) as gh:
        with gh.dimmed_modal(dialog):
            assert _covered(main)
        assert not _covered(main)

        with pytest.raises(ValueError):
            with gh.dimmed_modal(dialog):
                raise ValueError("boom")
        assert not _covered(main)
        assert gh._modal_dim_stack == [] and gh._dim_sheets == {}


def test_unlistable_toplevels_degrade_to_passthrough():
    dialog = _FakeWindow(response=1)
    with mock_gtk(fresh=True) as gtk_mock:
        gh = import_gui_fresh("gui_helpers")
        # Stock mock: Gtk.Window has no list_toplevels class attribute, so
        # enumeration raises and the display path must pass through cleanly.
        assert not hasattr(type(gtk_mock.Window), "list_toplevels")
        assert gh.run_dialog(dialog) == 1
        assert gh._modal_dim_stack == [] and gh._dim_sheets == {}


def test_window_that_cannot_be_covered_is_skipped():
    healthy, doomed, dialog = _FakeWindow(), _FakeWindow(), _FakeWindow()
    with _helper_with_toplevels([healthy, doomed, dialog]) as gh:
        real_factory = gh._modal_sheet_for

        def factory(window):
            if window is doomed:
                return None  # the real factory's answer for a window it can't cover
            return real_factory(window)

        gh._modal_sheet_for = factory
        # Only the healthy window is recorded; the restore completes anyway.
        gh.run_dialog(dialog)
        assert len(healthy.covered) == 1 and healthy.covered[0].closed
        assert doomed.covered == [] and doomed not in gh._dim_sheets
        assert gh._dim_sheets == {}


def test_sheet_broken_at_close_cannot_strand_the_others():
    healthy, doomed, dialog = _FakeWindow(), _FakeWindow(), _FakeWindow()
    with _helper_with_toplevels([healthy, doomed, dialog]) as gh:
        gh._push_modal_dim(dialog)
        doomed.sheet.close = _broken_close.__get__(doomed.sheet)
        gh._pop_modal_dim(dialog)
        assert healthy.covered[0].closed
        assert gh._modal_dim_stack == [] and gh._dim_sheets == {}


class _RaisingWindow(_FakeWindow):
    """A window whose widget tree misbehaves the moment it is inspected."""

    def get_toplevel(self):
        raise RuntimeError("widget tree exploded")


def test_real_sheet_factory_never_raises_into_the_dialog():
    # The REAL factory (not the fake seam): whatever a window does when it
    # is inspected, the answer is "not covered" — never an exception that
    # would reach run_dialog. The sheet is a visual cue; the dialog runs.
    odd = _RaisingWindow()
    with mock_gtk(fresh=True):
        gh = import_gui_fresh("gui_helpers")  # the REAL factory, under mock GTK
        assert gh._modal_sheet_for(odd) is None
        assert gh._modal_sheet_for(object()) is None
        # Nothing was recorded for a window that could not be covered.
        assert gh._dim_sheets == {}


def test_pop_of_unknown_dialog_is_a_noop():
    main, d1 = _FakeWindow(), _FakeWindow()
    with _helper_with_toplevels([main, d1]) as gh:
        gh._push_modal_dim(d1)
        gh._pop_modal_dim(_FakeWindow())  # stray pop must not uncover early
        assert _covered(main)
        gh._pop_modal_dim(d1)
        assert not _covered(main)


def test_real_sheet_factory_degrades_without_a_gdk_window():
    main, dialog = _FakeWindow(), _FakeWindow()
    with mock_gtk(fresh=True) as gtk_mock:
        gtk_mock.Window.list_toplevels = staticmethod(lambda: [main, dialog])
        gh = import_gui_fresh("gui_helpers")  # the REAL factory, under mock GTK
        gh.run_dialog(dialog)
        # No fake is a real toplevel, so nothing can be covered; the dialog
        # still ran and no state was left behind.
        assert dialog.run_calls == 1
        assert main.covered == [] and gh._dim_sheets == {}
