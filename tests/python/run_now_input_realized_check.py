#!/usr/bin/env python3
"""Realized-window check: a Run Now question is held and answered in the window.

Run directly (``python3 run_now_input_realized_check.py``) or via
tests/python/test_run_now_input_realized.py.  On a private X display it
builds a real GTK window around the product's own bottom panel
(``gui_helpers.create_info_panel``), shown the way the main window is
shown, binds the main window's real input methods to it, and starts a
Run Now child through the real Schedule page launch
(``schedule_page._run_profile_now``): a pseudo-terminal on the child's
stdin, the input-hold protocol in its environment, and a ``ProfileRun``
registered as a runner.  A stand-in profile runner asks one question
through ``input_hold``.

What it proves, on the real widget tree and through the real GLib main loop:

- the question arrives as a held message that is drawn: one row in the
  strip reading ``1  [nightly]  Choice [W/S/A/F]:``, the row mapped at
  full height inside a shown strip frame, the Input entry made sensitive
  and given the focus;
- ``1 S`` entered in the Input box and confirmed with Enter reaches the
  child (it reports the answer), the exchange is logged under the
  profile's prefix, the held message is released, and once the child
  exits the strip is empty and the entry insensitive again;
- a question nobody answers is released when its bound runs out: the log
  says ``unanswered``, the child sees an unanswered question, and nothing
  stays held;
- the strip is a surface, not only a widget-tree fact: it grows with the
  questions it holds up to its cap and then scrolls inside it, and the
  Input row stays inside the panel throughout.

It runs as a child process on purpose: binding the GUI layer to real GTK
inside the pytest process would poison the mock-bound module caches the
other suites rely on.

Needs a display, and it must be one this script made itself: it starts a
private Xvfb and never opens the ambient display — a realized window
flashing on the operator's desktop mid-suite is exactly the leak this
guards against.  When no private display can be produced the check skips
rather than fall back.  (Xvfb runs no window manager; focus, stacking and
typing under Muffin are judged by the j29 ITF journey.)  Exit codes: 0
pass, 3 skip (no private display available), anything else failure with
the reason on stdout and a traceback on stderr.
"""

import os
import shutil
import sys
import tempfile
import textwrap
import time
import types

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
TESTS_SRC = os.path.join(REPO_ROOT, "tests", "python")
for path in (PYTHON_SRC, TESTS_SRC):
    if path not in sys.path:
        sys.path.insert(0, path)

# Reuse the alignment check's display plumbing (private Xvfb, GTK env
# scrub, rebind dance) — importing it is side-effect free (main is
# guarded).  All gi/GTK imports stay INSIDE _run_checks, after
# _ensure_display has bound GTK to the private display — a top-level GTK
# import would run before the env scrub and load the wrong Gdk version.
from alignment_realized_check import _ensure_display, _release_display

PROFILE = "nightly"
PROMPT = "Choice [W/S/A/F]: "
POLL_MS = 50
# Seconds a step may wait for its condition (a held question to arrive, a
# child to exit). Bounded on purpose: a stuck launch ends the check.
WAIT_SECONDS = 15
# The bound on an unanswered question for the second launch.
UNANSWERED_BOUND_SECONDS = "2"
# Whole-check watchdog, started with the main loop.
WATCHDOG_SECONDS = 90

# Stands in for profile_runner.py: it does what a step with a question
# does — asks through the input-hold helper — and reports what it received.
_STANDIN_RUNNER = textwrap.dedent(
    '''\
    #!/usr/bin/env python3
    """Stand-in profile runner: ask one question, report the answer, exit 0."""
    import sys

    from input_hold import ask_line

    try:
        answer = ask_line("Choice [W/S/A/F]: ")
    except EOFError:
        answer = "<none>"
    print(f"ANSWER-RECEIVED=[{answer}]", flush=True)
    sys.exit(0)
    '''
)


class _Checks:
    """Assertion recorder: every proven fact prints its own PASS line."""

    def __init__(self):
        self.failures = 0

    def that(self, condition, what):
        if condition:
            print(f"PASS {what}", flush=True)
        else:
            print(f"FAIL {what}", flush=True)
            self.failures += 1
        return bool(condition)


class _StandIn:
    """A runner that only lends its name to a question the check holds."""

    label = "stand-in"

    def log_input(self, _text):
        pass

    def running(self):
        return True

    def step_active(self):
        return True

    def send_input(self, _text):
        pass


def _make_window(Gtk, gui, gui_helpers, log_lines):
    """A real window with the product's own bottom panel and input methods.

    ``gui_helpers.create_info_panel`` builds the panel into a paned, the
    way the main window holds it, and the caller shows the window with
    ``show_all()`` as ``main.py`` does.  Nothing here rebuilds the strip by
    hand: a copy can differ from the builder in the one line that decides
    whether a question is drawn.  The stand-in carries the main window's
    real input methods, bound exactly as they would be on the window, plus
    what the Schedule page's launch asks of its app.  The panel's other
    callbacks (log scrolling, level menu, pop-out) play no part in a held
    question and do nothing.
    """
    from input_requests import InputRequestRegistry

    app = types.SimpleNamespace(
        vpaned=Gtk.Paned(orientation=Gtk.Orientation.VERTICAL),
        _input_registry=InputRequestRegistry(),
        _runners=[],
        _profile_runs=[],
        _running_profiles=set(),
        popout_window=None,
        log_message=log_lines.append,
        _update_progress=lambda *_args: None,
        update_action_buttons=lambda *_args: None,
        _on_log_size_allocate=lambda *_args: None,
        _on_log_scroll_changed=lambda *_args: None,
        _on_log_level_toggled=lambda *_args: None,
        _on_info_short_prefix_toggled=lambda *_args: None,
        clear_log_status=lambda: None,
    )
    for name in (
        "_all_runners",
        "_deliver_input",
        "_on_input_event",
        "_on_stdin_activate",
        "_on_stdin_send",
        "_recompute_stdin_enabled",
        "_refresh_input_strip",
        "_send_stdin_text",
    ):
        setattr(app, name, getattr(gui.ZFSUtilitiesWindow, name).__get__(app))

    window = Gtk.Window(title="Run Now input realized check")
    window.set_default_size(1000, 800)
    main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    window.add(main_box)
    main_box.pack_start(app.vpaned, True, True, 0)
    content = Gtk.Box()
    content.pack_start(Gtk.Label(label="content stand-in"), True, True, 0)
    app.vpaned.pack1(content, resize=True, shrink=False)
    gui_helpers.create_info_panel(app)
    # Room below the divider, so the panel is never squeezed and a held row
    # is drawn at the height the strip asks for.
    app.vpaned.set_position(400)
    return window, app


def _sequence(GLib, steps, on_done):
    """Run *steps* one after another inside the main loop.

    A step is ``(wait_for, action, what)``: *wait_for* is polled every
    POLL_MS (bounded by WAIT_SECONDS) and *action* runs once it is true.
    The sequence ends with a failure naming the step when a wait runs out
    or an action's assertion fails; otherwise *on_done* receives ``None``.
    """
    state = {"index": 0, "deadline": None}

    def tick():
        if state["index"] >= len(steps):
            on_done(None)
            return False
        wait_for, action, what = steps[state["index"]]
        if state["deadline"] is None:
            state["deadline"] = time.monotonic() + WAIT_SECONDS
        if not wait_for():
            if time.monotonic() > state["deadline"]:
                on_done(f"timed out waiting for: {what}")
                return False
            return True
        state["index"] += 1
        state["deadline"] = None
        try:
            action()
        except AssertionError as exc:
            on_done(f"{what}: {exc}")
            return False
        print(f"PASS {what}", flush=True)
        return True

    GLib.timeout_add(POLL_MS, tick)


def _run_checks():
    import gi

    gi.require_version("GLib", "2.0")
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk
    from test_support import import_gui_fresh

    gui = import_gui_fresh("zfsutilities_gui")
    schedule_page = import_gui_fresh("schedule_page")
    import gui_helpers

    log_lines = []
    checks = _Checks()
    window, app = _make_window(Gtk, gui, gui_helpers, log_lines)
    strip = app.input_strip
    strip_frame = app.input_strip_frame
    entry = app.stdin_entry
    send_btn = app.stdin_send_btn

    # The Schedule page's launch writes its lines where the window's message
    # sink does, and starts the stand-in instead of profile_runner.py.
    schedule_page.log_msg = log_lines.append
    standin_dir = tempfile.mkdtemp(prefix="zfsu-run-now-check-")
    standin = os.path.join(standin_dir, "standin_runner.py")
    with open(standin, "w", encoding="utf-8") as script:
        script.write(_STANDIN_RUNNER)
    schedule_page._resolve_profile_runner_path = lambda: standin

    def has(fragment):
        return any(fragment in line for line in log_lines)

    def held_rows():
        return len(strip.get_children())

    def child_exited():
        return PROFILE not in app._running_profiles

    def launch():
        schedule_page._run_profile_now(app, PROFILE)
        assert len(app._profile_runs) == 1, "launch registered no run"
        assert app._profile_runs[0].step_active, "run has no live step"

    def first_row():
        return strip.get_children()[0]

    def assert_held(number):
        rows = strip.get_children()
        assert len(rows) == 1, f"{len(rows)} held rows, expected 1"
        shown = rows[0].get_child().get_text()
        expected = f"{number}  [{PROFILE}]  {PROMPT.strip()}"
        assert shown == expected, f"held message reads {shown!r}, expected {expected!r}"
        assert strip_frame.get_visible(), "strip frame stays hidden"
        assert strip_frame.get_mapped(), "strip frame is not drawn"
        assert entry.get_sensitive(), "Input entry is insensitive"
        assert send_btn.get_sensitive(), "Send button is insensitive"
        assert window.get_focus() is entry, "Input entry was not given the focus"

    def held_question_drawn():
        """True once exactly one question is held and its row is on screen."""
        if held_rows() != 1:
            return False
        label = first_row().get_child()
        return label.get_mapped() and label.get_allocation().height >= 1

    def assert_held_row_drawn():
        # A mapped frame proves little: an empty frame is mapped too.  The
        # row itself must be drawn, inside a strip tall enough to show it.
        row = first_row()
        assert row.get_mapped(), "the held row is not drawn"
        assert strip_frame.get_allocation().height >= row.get_allocation().height, (
            "the strip frame is too short to show the held row"
        )

    def assert_nothing_held():
        assert not strip.get_children(), "a held message stayed in the strip"
        assert not strip_frame.get_visible(), "strip frame still shown"
        assert not entry.get_sensitive(), "Input entry still sensitive"
        assert not app._profile_runs, "the finished run is still registered"

    def assert_answer_run():
        assert_nothing_held()
        assert has(f"[{PROFILE}] ANSWER-RECEIVED=[S]"), "the child did not receive the answer S"
        assert has(f"[{PROFILE}] INFO: [Input 1][{PROFILE}] {PROMPT.strip()}"), (
            "the held question is not logged under the profile's prefix"
        )
        assert has(f"[{PROFILE}] VERB: > 1 S"), "the typed reply is not logged"
        assert has(f"[{PROFILE}] VERB: [Input 1] closed"), "the release is not logged as closed"
        assert has("INFO: Profile finished: nightly"), "the run's finish is not logged"
        assert not has("ZFSU-INPUT"), "a protocol marker reached the log"

    def answer():
        entry.set_text("1 S")
        entry.activate()

    def assert_unanswered_run():
        assert_nothing_held()
        assert has(f"[{PROFILE}] VERB: [Input 2] unanswered"), (
            "the release is not logged as unanswered"
        )
        assert has(f"[{PROFILE}] ANSWER-RECEIVED=[<none>]"), (
            "the child did not see an unanswered question"
        )

    def ready():
        return bool(window.get_visible()) and window.get_mapped()

    def set_bound():
        os.environ["ZFSUTILITIES_INPUT_HOLD_TIMEOUT"] = UNANSWERED_BOUND_SECONDS

    # Stand-in questions the check holds itself, to measure the strip.
    stand_ins = []
    strip_heights = {}

    def set_held(count):
        """Hold exactly *count* stand-in questions, through the real handler."""
        while len(stand_ins) > count:
            runner, uuid = stand_ins.pop()
            app._on_input_event(runner, "ack", uuid, "")
        while len(stand_ins) < count:
            runner = _StandIn()
            uuid = f"standin-{len(stand_ins)}"
            stand_ins.append((runner, uuid))
            app._on_input_event(runner, "req", uuid, "Choice [W/S/A/F]: ")

    def strip_settled(count):
        """True once *count* rows are held and the strip has their height."""
        if held_rows() != count:
            return False
        if not count:
            return not strip_frame.get_visible()
        _, natural = strip_frame.get_preferred_height()
        return strip_frame.get_allocation().height == natural

    def bottom_edge(widget):
        alloc = widget.get_allocation()
        return alloc.y + alloc.height

    def assert_strip(count):
        """Every held row is drawn; the strip hugs its rows up to its cap."""
        rows = strip.get_children()
        assert len(rows) == count, f"{len(rows)} held rows, expected {count}"
        frame_height = strip_frame.get_allocation().height
        row_height = rows[0].get_allocation().height
        for index, row in enumerate(rows):
            label = row.get_child()
            assert label.get_mapped(), f"held row {index + 1} is not drawn"
            assert label.get_allocation().height >= 1, f"held row {index + 1} has no height"
        assert frame_height >= row_height, (
            f"strip frame is {frame_height}px tall for a {row_height}px row"
        )
        cap = app.input_strip_scroll.get_max_content_height()
        if count == 4:
            # A row taller than the cap could not grow even in a correct strip.
            assert frame_height > strip_heights[1] or row_height >= cap, (
                f"four questions did not grow the strip "
                f"({strip_heights[1]}px for one, {frame_height}px for four)"
            )
        if count * row_height > cap:
            scroll_height = app.input_strip_scroll.get_allocation().height
            assert scroll_height <= cap, f"strip is {scroll_height}px tall, past its cap of {cap}px"
            assert frame_height - strip_heights[4] <= row_height, "the strip grew past its cap"
        strip_heights[count] = frame_height
        panel = strip_frame.get_parent()
        panel_height = panel.get_allocation().height
        assert bottom_edge(strip_frame) <= panel_height, "the strip is pushed out of the panel"
        assert bottom_edge(entry.get_parent()) <= panel_height, (
            "the Input row is pushed out of the panel"
        )

    outcome = {}
    loop = GLib.MainLoop()

    def finish(error):
        if "error" in outcome:
            return
        outcome["error"] = error
        loop.quit()

    def on_watchdog():
        finish("watchdog: the check did not complete in time")
        return False

    window.show_all()
    # The last item of a step names what it proves.
    steps = [
        # First launch: the question is held and answered.
        (ready, launch, "Run Now launch registers a live run on a mapped window"),
        (
            lambda: held_rows() == 1,
            lambda: assert_held(1),
            (
                "the question is held: strip row naming the profile, shown frame, "
                "sensitive focused Input entry"
            ),
        ),
        (held_question_drawn, assert_held_row_drawn, "the held row is drawn at full height"),
        (lambda: True, answer, "answer typed as 1 S and confirmed"),
        (
            child_exited,
            assert_answer_run,
            "child got S, exchange logged, hold released, entry idle",
        ),
        # Second launch: nobody answers; the bound releases the question.
        (lambda: True, set_bound, "bound set for the unanswered launch"),
        (lambda: True, launch, "second Run Now launch"),
        (
            lambda: held_rows() == 1,
            lambda: assert_held(2),
            "the second question is held as number 2",
        ),
        (held_question_drawn, assert_held_row_drawn, "the second held row is drawn at full height"),
        (child_exited, assert_unanswered_run, "bound released it: logged unanswered, nothing held"),
        # The strip as a surface: it grows with its questions up to its cap,
        # then scrolls inside it, and the Input row stays in view.
        (lambda: True, lambda: set_held(1), "one stand-in question held"),
        (
            lambda: strip_settled(1),
            lambda: assert_strip(1),
            "one question is drawn at full height; the Input row stays inside the panel",
        ),
        (lambda: True, lambda: set_held(4), "four stand-in questions held"),
        (
            lambda: strip_settled(4),
            lambda: assert_strip(4),
            "four questions grow the strip; the Input row stays inside the panel",
        ),
        (lambda: True, lambda: set_held(8), "eight stand-in questions held"),
        (
            lambda: strip_settled(8),
            lambda: assert_strip(8),
            "eight questions stay inside the cap; the Input row stays inside the panel",
        ),
        (lambda: True, lambda: set_held(0), "stand-in questions released"),
        (lambda: strip_settled(0), assert_nothing_held, "nothing stays held"),
    ]
    watchdog = GLib.timeout_add_seconds(WATCHDOG_SECONDS, on_watchdog)
    _sequence(GLib, steps, finish)
    loop.run()
    GLib.source_remove(watchdog)

    # A failed check may leave its child alive: end it before reporting.
    for run in list(app._profile_runs):
        run.process.kill()
        run.finish()
    window.destroy()
    shutil.rmtree(standin_dir, ignore_errors=True)
    checks.that(outcome.get("error") is None, outcome.get("error") or "every step completed")
    if checks.failures:
        print("RUN-NOW-INPUT-REALIZED-FAILED", flush=True)
        return 1
    print("RUN-NOW-INPUT-REALIZED-OK", flush=True)
    return 0


def main():
    xvfb = _ensure_display()
    if xvfb is None:
        print("SKIP: no private display")
        return 3
    try:
        return _run_checks()
    finally:
        _release_display(xvfb)


if __name__ == "__main__":
    sys.exit(main())
