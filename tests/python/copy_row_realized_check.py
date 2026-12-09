#!/usr/bin/env python3
"""Realized-window check: the right-click Copy menu copies what a table shows.

Run directly (``python3 copy_row_realized_check.py``) or via
tests/python/test_copy_row_realized.py.  Builds real GTK 3 tables in a
realized Gtk.Window, each shaped like one the GUI ships, and reads the
Copy menu's clipboard text back:

- a table with hidden store columns AFTER the shown ones (the Dashboard's
  Tasks table: state, key and log columns nobody renders) whose Status
  column carries Pango markup;
- a table with a hidden store column BEFORE the shown ones (the Enclosures
  table's identity key);
- a table whose last store column is a hidden flag (the Disk Inventory).

Expected: Copy row holds exactly the shown cells in view order, a markup
cell copies as the text it displays, and Copy copies the clicked cell.

The check runs as a child process on purpose: binding the GUI layer to
real GTK inside the pytest process would poison the mock-bound module
caches the other suites rely on.  Real cells matter here: the markup cell
goes through the real Pango parser, which the shared mock stands in for
with an object that cannot answer.

Needs a display, and it must be one this script made itself: it starts a
private Xvfb and never opens the ambient display.  When no private display
can be produced the check skips rather than fall back.  Exit codes: 0
pass, 3 skip (no private display available), anything else failure with a
traceback on stderr.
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
# scrub, rebind dance); importing it is side-effect free (main is
# guarded).  The gi/GTK/gui_helpers imports stay inside _run_checks.
from alignment_realized_check import _ensure_display, _release_display

TASKS_ROW = [
    "2026-12-08 10:00",
    "backup",
    "tank/vm-101",
    "<b>Completed</b>",
    "completed",
    "task-key",
    "/var/log/task.log",
    "completed-key",
]
ENCLOSURES_ROW = ["deadbeef01", "fivebays", "usb usb2/2-2", "2", "tank", "175M"]
DISKS_ROW = ["sdb", "ST4000NM003", True]


def _run_checks():
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gtk
    from gui_helpers import append_treeview_copy_items

    def text_column(title, col_idx, markup=False):
        attribute = "markup" if markup else "text"
        return Gtk.TreeViewColumn(title, Gtk.CellRendererText(), **{attribute: col_idx})

    tasks_store = Gtk.ListStore(*([str] * 8))
    tasks_view = Gtk.TreeView(model=tasks_store)
    for col_idx, title in enumerate(["Date / Time", "Type", "Name"]):
        tasks_view.append_column(text_column(title, col_idx))
    tasks_view.append_column(text_column("Status", 3, markup=True))

    enclosures_store = Gtk.ListStore(*([str] * 6))
    enclosures_view = Gtk.TreeView(model=enclosures_store)
    for col_idx, title in enumerate(["Name", "Kind/Location", "Disks", "Pools", "Rate"]):
        enclosures_view.append_column(text_column(title, col_idx + 1))

    disks_store = Gtk.ListStore(str, str, bool)
    disks_view = Gtk.TreeView(model=disks_store)
    for col_idx, title in enumerate(["Device", "Model"]):
        disks_view.append_column(text_column(title, col_idx))

    window = Gtk.Window(title="Copy row realized check")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    window.add(box)
    for view in (tasks_view, enclosures_view, disks_view):
        box.pack_start(view, False, False, 0)
    tasks_store.append(TASKS_ROW)
    enclosures_store.append(ENCLOSURES_ROW)
    disks_store.append(DISKS_ROW)
    window.show_all()
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        while Gtk.events_pending():
            Gtk.main_iteration()
        time.sleep(0.02)

    clipboard = Gtk.Clipboard.get_default(Gdk.Display.get_default())
    results = []

    def copied_texts(view, clicked, offset=0):
        """The clipboard text of every Copy item the menu offers for *view*.

        *offset* is the number of leading store columns the table does not
        render, as the page passes it when it wires the Copy menu.
        """
        path = view.get_model().get_path(view.get_model().get_iter_first())
        menu = Gtk.Menu()
        append_treeview_copy_items(menu, view, (path, view.get_columns()[clicked]), offset=offset)
        texts = []
        for item in menu.get_children():
            item.activate()
            deadline = time.monotonic() + 5
            text = None
            while text is None and time.monotonic() < deadline:
                text = clipboard.wait_for_text()
            texts.append(text)
        return texts

    def check(label, condition, detail):
        results.append((label, condition, detail))
        state = "PASS" if condition else "FAIL"
        print(f"{state} {label}: {detail}")

    texts = copied_texts(tasks_view, 3)
    check(
        "markup cell copies as its text",
        texts[0] == "Completed",
        f"Copy: {texts[0]!r}",
    )
    check(
        "trailing hidden columns are not copied",
        texts[-1] == "\t".join(TASKS_ROW[:3] + ["Completed"]),
        f"Copy row: {texts[-1]!r}",
    )

    texts = copied_texts(enclosures_view, 0, offset=1)
    check(
        "leading hidden column is not copied",
        texts == ["fivebays", "\t".join(ENCLOSURES_ROW[1:])],
        f"menu: {texts!r}",
    )

    texts = copied_texts(disks_view, 1)
    check(
        "trailing hidden flag is not copied",
        texts == ["ST4000NM003", "sdb\tST4000NM003"],
        f"menu: {texts!r}",
    )

    if all(condition for _label, condition, _detail in results):
        print("COPY-ROW-REALIZED-OK")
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
