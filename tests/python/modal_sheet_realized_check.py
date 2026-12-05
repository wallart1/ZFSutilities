#!/usr/bin/env python3
"""Realized-window check: the modal darkening sheet lives INSIDE the window.

Run directly (``python3 modal_sheet_realized_check.py``) or via
tests/python/test_modal_sheet_realized.py.  Builds real GTK 3 windows — a
main window holding clickable widgets and a deliberately hidden one, a
hidden sibling, and dialogs shown on top of the main window — then drives
``gui_helpers.run_dialog`` / ``_push_modal_dim`` / ``_pop_modal_dim`` (the
state machine every dialog rides) with a timer inside the main loop, and
inspects the real widget tree and Gdk windows:

- the sheet is a layer inside the target window (its content widget is
  wrapped in a Gtk.Overlay; no window is added to the screen),
- the sheet fills the window and the window keeps its size,
- a click on the dimmed window does not reach its widgets while the modal
  runs, and reaches them again afterwards,
- the very same content widget is back as the window's direct child on
  close, with its hidden child still hidden,
- nested dialogs dim the parent dialog and restore in stack order,
- a hidden window is covered and uncovered cleanly,
- a target destroyed while dimmed cannot break the restore.

It runs as a child process on purpose: binding the GUI layer to real GTK
inside the pytest process would poison the mock-bound module caches the
other suites rely on.

Needs a display, and it must be one this script made itself: it starts a
private Xvfb and never opens the ambient display — a realized window
flashing on the operator's desktop mid-suite is exactly the leak this
guards against.  When no private display can be produced the check skips
rather than fall back.  (Xvfb runs no window manager; the
window-manager behavior — stacking, workspaces, input — is
j28-gui-modal-sheet's to judge in the ITF.)  Exit codes: 0 pass, 3 skip
(no private display available), anything else failure with a traceback on
stderr.
"""

import os
import sys
import time

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
TESTS_SRC = os.path.join(REPO_ROOT, "tests", "python")
for path in (PYTHON_SRC, TESTS_SRC):
    if path not in sys.path:
        sys.path.insert(0, path)

# Reuse the alignment check's display plumbing (private Xvfb, GTK env
# scrub, rebind dance) — importing it is side-effect free (main is
# guarded).  All gi/GTK/gui_helpers imports stay INSIDE _run_checks, after
# _ensure_display has bound GTK to the private display — a top-level GTK
# import would run before the env scrub and load the wrong Gdk version.
from alignment_realized_check import _ensure_display, _release_display

STEP_MS = 400  # main-loop time between scripted actions


def _run_checks():
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    import gui_helpers as gh
    from gi.repository import Gdk, GLib, Gtk

    results = []

    def check(label, condition, detail):
        results.append((label, condition, detail))
        state = "PASS" if condition else "FAIL"
        print(f"{state} {label}: {detail}")

    def pump(seconds=0.5):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            while Gtk.events_pending():
                Gtk.main_iteration()
            time.sleep(0.02)

    def gdk_rect(widget):
        window = widget.get_window()
        _same, x, y = window.get_origin()
        return (x, y, window.get_width(), window.get_height())

    def overlay_of(widget):
        """The dimming overlay that is *widget*'s direct child, or None."""
        child = widget.get_child()
        return child if isinstance(child, Gtk.Overlay) else None

    def sheet_in(widget):
        """The overlay's sheet layer over *widget*, or None."""
        overlay = overlay_of(widget)
        if overlay is None:
            return None
        for layer in overlay.get_children():
            if layer is not overlay.get_child() and not layer.get_sensitive():
                return layer
        return None

    def click_on(widget):
        """Synthesize a button press+release at *widget*'s event window centre.

        GTK finds the target widget from the event's own window, so a
        click aimed at the top-level window reaches nothing; this is the
        click a user's pointer on *widget* produces. The positive control
        below proves the method registers before the modal check relies
        on it NOT registering.
        """
        event_window = widget.get_event_window()
        _same, ox, oy = event_window.get_origin()
        w, h = event_window.get_width(), event_window.get_height()
        pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
        for event_type in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            event = Gdk.EventButton.new(event_type)
            event.window = event_window
            event.send_event = True
            event.time = Gdk.CURRENT_TIME
            event.x = w / 2
            event.y = h / 2
            event.x_root = ox + w / 2
            event.y_root = oy + h / 2
            event.button = 1
            event.device = pointer
            event.put()

    # --- the windows -----------------------------------------------------

    main = Gtk.Window(title="modal sheet check: main")
    main.set_default_size(480, 320)
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    main.add(content)
    clicks = []
    button = Gtk.Button(label="click me")
    button.connect("clicked", lambda *_: clicks.append("button"))
    secret = Gtk.Label(label="hidden on purpose")
    content.pack_start(button, False, False, 0)
    content.pack_start(secret, False, False, 0)
    main.show_all()
    secret.hide()
    hidden = Gtk.Window(title="modal sheet check: hidden sibling")
    hidden.add(Gtk.Label(label="hidden sibling"))
    hidden_content = hidden.get_child()

    dialog = Gtk.Dialog(title="modal sheet check: dialog", transient_for=main, modal=True)
    dialog.add_button("Close", Gtk.ResponseType.CLOSE)
    dialog.set_default_size(260, 120)
    pump()
    before = gdk_rect(main)
    top_levels_before = set(gh._modal_dim_toplevels())

    def new_dialog(title):
        d = Gtk.Dialog(title=title, transient_for=main, modal=True)
        d.add_button("Close", Gtk.ResponseType.CLOSE)
        return d

    # --- scripted phases inside run_dialog's main loop -------------------

    phase = {"n": 0}

    def next_phase():
        phase["n"] += 1
        n = phase["n"]
        if n == 1:
            sheet = sheet_in(main)
            phase["covered"] = overlay_of(main) is not None and sheet is not None
            phase["sheet_alloc"] = (
                (sheet.get_allocation().width, sheet.get_allocation().height) if sheet else None
            )
            phase["size"] = gdk_rect(main)
            click_on(button)
            return True
        if n == 2:
            phase["clicks_while_modal"] = list(clicks)
            dialog.response(Gtk.ResponseType.CLOSE)
            return False
        return False

    # Positive control: the synthesized click registers with no modal open
    # (otherwise the "does not reach" verdict below would be hollow).
    click_on(button)
    pump()
    check(
        "control: a click registers with no modal open", clicks == ["button"], f"clicks: {clicks}"
    )
    clicks.clear()

    # 1-3: a real run_dialog; the sheet is inside, fills, and the window
    # does not change size; the click under the modal does nothing.
    dialog.show_all()
    GLib.timeout_add(STEP_MS, next_phase)
    response = gh.run_dialog(dialog)
    dialog.destroy()  # what every caller does: run_dialog then destroy
    pump()

    check(
        "run_dialog ran and the modal closed",
        response == Gtk.ResponseType.CLOSE,
        f"response={response}",
    )
    check(
        "main window was covered by an in-window overlay",
        phase.get("covered") is True,
        f"covered: {phase.get('covered')}",
    )
    alloc = phase.get("sheet_alloc")
    size = phase.get("size")
    check(
        "sheet fills the window and the window keeps its size",
        alloc is not None and size is not None and alloc == size[2:] and size == before,
        f"sheet={alloc} window={size[2:] if size else None} before={before[2:]}",
    )
    check(
        "clicks on the dimmed window do not reach it while the modal runs",
        phase.get("clicks_while_modal") == [],
        f"clicks during modal: {phase.get('clicks_while_modal')}",
    )
    check(
        "content widget is back as the direct child, hidden child still hidden",
        main.get_child() is content and not secret.get_visible(),
        f"child is same object: {main.get_child() is content}; "
        f"secret visible: {secret.get_visible()}",
    )
    check(
        "no window was added to the screen",
        set(gh._modal_dim_toplevels()) == top_levels_before - {dialog},
        f"toplevels before={len(top_levels_before)} after={len(gh._modal_dim_toplevels())}",
    )

    click_on(button)
    pump()
    check(
        "clicks reach the window again after the modal closes",
        clicks == ["button"],
        f"clicks after modal: {clicks}",
    )

    # 4: a hidden window is covered and uncovered cleanly (the sheet lives
    #    inside it, so nothing can float anywhere).
    d1, d2 = new_dialog("modal sheet check: d1"), new_dialog("modal sheet check: d2")
    gh._push_modal_dim(d1)
    covered_hidden = hidden_content.get_parent() is not hidden
    gh._pop_modal_dim(d1)
    check(
        "hidden window covered and restored",
        covered_hidden and hidden.get_child() is hidden_content,
        f"covered: {covered_hidden}; restored: {hidden.get_child() is hidden_content}",
    )

    # 5: nested dialogs.
    d1.show_all()
    pump()
    gh._push_modal_dim(d1)
    check(
        "nested: outer modal covers main, not itself",
        overlay_of(main) is not None and overlay_of(d1) is None,
        f"main covered: {overlay_of(main) is not None}; d1 covered: {overlay_of(d1) is not None}",
    )
    gh._push_modal_dim(d2)
    check(
        "nested: inner modal covers the parent dialog",
        overlay_of(d1) is not None,
        f"d1 covered: {overlay_of(d1) is not None}",
    )
    gh._pop_modal_dim(d2)
    check(
        "nested: closing the inner dialog uncovers the parent, main stays dimmed",
        overlay_of(d1) is None and overlay_of(main) is not None,
        f"d1 covered: {overlay_of(d1) is not None}; main covered: {overlay_of(main) is not None}",
    )
    gh._pop_modal_dim(d1)
    check(
        "nested: closing the outer dialog uncovers main",
        overlay_of(main) is None and main.get_child() is content and gh._dim_sheets == {},
        f"main direct child: {main.get_child() is content}; sheets recorded: {len(gh._dim_sheets)}",
    )

    # 6: a target destroyed while dimmed cannot break the restore.
    doomed = Gtk.Window(title="modal sheet check: doomed")
    doomed.add(Gtk.Label(label="doomed"))
    doomed.show_all()
    pump()
    gh._push_modal_dim(d1)
    doomed_covered = overlay_of(doomed) is not None
    doomed.destroy()
    pump(0.2)
    gh._pop_modal_dim(d1)
    check(
        "destroyed target leaves no state behind",
        doomed_covered and gh._dim_sheets == {} and overlay_of(main) is None,
        f"doomed covered: {doomed_covered}; sheets recorded: {len(gh._dim_sheets)}",
    )

    if all(condition for _label, condition, _detail in results):
        print("MODAL-SHEET-REALIZED-OK")
        return 0
    return 1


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
