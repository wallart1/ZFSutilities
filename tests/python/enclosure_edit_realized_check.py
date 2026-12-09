#!/usr/bin/env python3
"""Realized-window check for the Enclosures pane's in-place editing.

Run directly (``python3 enclosure_edit_realized_check.py``) or via
tests/python/test_enclosure_edit_realized.py.  Builds the real Disks page
in a realized Gtk.Window — three seeded enclosures, a stubbed inventory
cache, and the config write and error dialog captured instead of run — and
drives the Name and Max I/O Rate cells with synthesized clicks and keys
(``Gdk.EventButton``/``Gdk.EventKey`` put on the widgets' own windows; the
edit rules live in GTK widget code, so a synthesized event reaches the
exact decision path a real click or key reaches).

What it locks, all on the real page:

- The click rule: a click on a row that is not keyboard-current only
  selects it; the next click on the Name or Max I/O Rate cell opens the
  editor.  After a save the cursor is restored with the selection, so one
  click reopens the editor on the selected row.
- The editor holds the SAVED value (blank with a placeholder for an
  unnamed or uncapped enclosure), with the field's tooltip.
- Enter saves; Tab saves and moves to the next editable cell; Shift+Tab
  moves back; a click elsewhere in the table saves; Esc and a focus loss
  discard (GTK's own rule for in-place edits).
- A refused rate is not saved and raises the error dialog from an idle,
  after the editor is gone.
- A page refresh during an edit leaves the editor alone and its rebuild
  runs when the edit ends — with the control that proves GTK cancels the
  edit when the table is rebuilt without that guard.
- The right-click Copy menu reads the visible cells (the id column is not
  rendered), and the cells are read-only on a two-node compute host.

It runs as a child process on purpose: binding the GUI layer to real GTK
inside the pytest process would poison the mock-bound module caches the
other suites rely on.  Nothing here touches the host: the page build's
inventory refresh is stubbed (no device scan), the config write is
captured, and the error dialog is recorded.

Needs a display, and it must be one this script made itself: it starts a
private Xvfb and never opens the ambient display — a realized window
flashing on the operator's desktop mid-suite is exactly the leak this
guards against.  When no private display can be produced the check skips
rather than fall back.  Exit codes: 0 pass, 3 skip (no private display
available), anything else failure with a traceback on stderr.
"""

import os
import shutil
import sys
import tempfile
import time
import types
from unittest.mock import MagicMock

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

NAME = 0
KIND = 1
RATE = 4

# Seeded world: three enclosures in table order.  Two carry a saved name;
# the middle one is unnamed with a cap, the last one named with no cap.
FIVEBAYS = "enc0000001"
UNNAMED = "enc0000002"
Z22TB = "enc0000003"


def _enclosures():
    from enclosure_inventory import EnclosureInfo

    return [
        EnclosureInfo(
            id=FIVEBAYS, kind="usb", location="usb2/2-2", members=["sdb", "sdc"], pools=["tank"]
        ),
        EnclosureInfo(
            id=UNNAMED, kind="usb", location="usb3/3-1", members=["sdd", "sde"], pools=["tank"]
        ),
        EnclosureInfo(
            id=Z22TB, kind="esata", location="0000:03:00.0", members=["sdg", "sdh"], pools=[]
        ),
    ]


class _Probe:
    """The realized Disks page plus synthesized input and state readers."""

    def __init__(self, dp, Gtk, Gdk, config, topology, logs, errors):
        self.dp = dp
        self.Gtk = Gtk
        self.Gdk = Gdk
        self.config = config
        self.logs = logs
        self.errors = errors

        app = types.SimpleNamespace(
            ctx=MagicMock(),
            config=config,
            enable_treeview_copy=MagicMock(),
        )
        # The page build ends with a refresh; stub it so the build never
        # starts the real inventory scan of the host's devices, then swap
        # in the seeded cache and restore the refresh.
        real_refresh = dp.refresh_disks_page
        dp.refresh_disks_page = lambda _app: None
        page = dp.create_disks_page(app)
        dp.refresh_disks_page = real_refresh
        # The seeded pool is registered AND online (it has a topology), so
        # it counts as managed and shows in the Pools cells.
        data = types.SimpleNamespace(
            disks=[], topologies={topology.name: topology}, enclosures=_enclosures()
        )
        app._disks_inventory_cache = types.SimpleNamespace(get=lambda callback=None: data)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.pack_start(page, True, True, 0)
        # An unrelated widget that can take keyboard focus from the editor.
        self.bait = Gtk.Button(label="focus bait")
        box.pack_start(self.bait, False, False, 0)
        self.window = Gtk.Window(title="enclosure in-place edit realized check")
        self.window.set_default_size(1280, 800)
        self.window.add(box)
        self.window.show_all()
        self.app = app
        self.view = app.enclosures_view
        self.store = app.enclosures_store
        self.columns = self.view.get_columns()
        self.pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
        self.keyboard = Gdk.Display.get_default().get_default_seat().get_keyboard()
        self.started = []
        for title, visible_idx in (("Name", NAME), ("Max I/O Rate", RATE)):
            self.columns[visible_idx].get_cells()[0].connect(
                "editing-started",
                lambda _r, _e, path, title=title: self.started.append((title, str(path))),
            )
        dp.refresh_disks_page(app)
        self.pump()

    def pump(self, seconds=0.25):
        """Drain events, timers, and idles for *seconds* (bounded)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def editor(self):
        """The open cell editor (a Gtk.Entry child of the view), or None."""
        for child in self.view.get_children():
            if isinstance(child, self.Gtk.Entry):
                return child
        return None

    def selected(self):
        _model, paths = self.view.get_selection().get_selected_rows()
        return [str(path) for path in paths]

    def cell(self, row, visible_idx):
        """The display text of a cell: store column = visible position + the id."""
        return self.store[row][visible_idx + 1]

    def click(self, row, visible_idx, modifiers=0, settle=0.7):
        """One synthesized primary click on a cell.

        *settle* exceeds GTK's double-click time, so consecutive calls are
        single clicks and never one double click.
        """
        Gtk, Gdk = self.Gtk, self.Gdk
        path = Gtk.TreePath.new_from_indices([row])
        area = self.view.get_cell_area(path, self.columns[visible_idx])
        bin_window = self.view.get_bin_window()
        _same, ox, oy = bin_window.get_origin()
        x = float(area.x + 12)
        y = float(area.y + area.height // 2)
        pressed = Gdk.ModifierType.BUTTON1_MASK
        for event_type, state in (
            (Gdk.EventType.BUTTON_PRESS, modifiers),
            (Gdk.EventType.BUTTON_RELEASE, modifiers | pressed),
        ):
            event = Gdk.EventButton.new(event_type)
            event.window = bin_window
            event.send_event = True
            event.time = Gdk.CURRENT_TIME
            event.x = x
            event.y = y
            event.x_root = float(ox + x)
            event.y_root = float(oy + y)
            event.state = state
            event.button = 1
            event.device = self.pointer
            event.put()
        self.pump(settle)

    def key(self, widget, keyval, state=0):
        Gdk = self.Gdk
        ok, keys = Gdk.Keymap.get_for_display(Gdk.Display.get_default()).get_entries_for_keyval(
            keyval
        )
        for event_type in (Gdk.EventType.KEY_PRESS, Gdk.EventType.KEY_RELEASE):
            event = Gdk.EventKey.new(event_type)
            event.window = widget.get_window()
            event.send_event = True
            event.time = Gdk.CURRENT_TIME
            event.keyval = keyval
            event.state = state
            event.hardware_keycode = keys[0].keycode if ok and keys else 0
            event.group = keys[0].group if ok and keys else 0
            event.device = self.keyboard
            event.put()
        self.pump()

    def open_editor(self, row, visible_idx):
        """Click until the editor is open: once on the keyboard-current row,
        twice otherwise (the click rule this check locks)."""
        self.click(row, visible_idx)
        entry = self.editor()
        if entry is None:
            self.click(row, visible_idx)
            entry = self.editor()
        assert entry is not None, f"editor did not open on row {row}, column {visible_idx}"
        return entry

    def close(self):
        self.window.destroy()
        self.pump(0.1)


def _run_checks():
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")

    # Bind this copy of gui_helpers before the page's fresh import re-imports
    # its own; either copy carries the same Copy-menu functions.
    import gui_helpers as gh
    from gi.repository import Gdk, Gtk
    from test_support import import_gui_fresh
    from zfs_repository import TopologyNode

    dp = import_gui_fresh("disks_page")

    config = {
        "pools": [{"name": "tank", "offsite_candidate": False}],
        "enclosures": {
            FIVEBAYS: {"name": "fivebays", "max_rate": "175M"},
            UNNAMED: {"name": "", "max_rate": "100M"},
            Z22TB: {"name": "z22tb", "max_rate": ""},
        },
    }
    logs = []
    errors = []
    role = {"two_node": False, "storage_host": True}
    topology = TopologyNode(
        name="tank",
        vdev_type="pool",
        state="ONLINE",
        read=0,
        write=0,
        cksum=0,
        ashift=12,
        children=[],
    )

    # Nothing here reaches the host: the config write is captured in the
    # config dict itself, the error dialog is recorded, log lines collected.
    dp.save_enclosures_config = lambda cfg, entries: cfg.__setitem__("enclosures", dict(entries))
    dp.show_error = lambda _target, message: errors.append(message)
    dp.log_msg = logs.append
    dp.node_config = types.SimpleNamespace(
        is_two_node=lambda: role["two_node"],
        is_storage_host=lambda: role["storage_host"],
    )

    results = []

    def check(label, condition, detail):
        results.append((label, condition, detail))
        print(f"{'PASS' if condition else 'FAIL'} {label}: {detail}")

    probe = _Probe(dp, Gtk, Gdk, config, topology, logs, errors)
    try:
        editable = [probe.columns[idx].get_cells()[0].get_property("editable") for idx in range(5)]
        check(
            "Name and Max I/O Rate cells are editable, the other three are not",
            editable == [True, False, False, False, True],
            f"editable={editable}",
        )
        check(
            "the Max I/O Rate header explains how to edit",
            "Click the cell to edit" in probe.columns[RATE].get_widget().get_tooltip_text(),
            repr(probe.columns[RATE].get_widget().get_tooltip_text()),
        )

        # --- the click rule and the editor's contents ---------------------
        probe.bait.grab_focus()
        probe.pump()
        probe.click(1, NAME)
        check(
            "a click on a row that is not keyboard-current only selects it",
            probe.editor() is None and probe.selected() == ["1"],
            f"selected={probe.selected()} editor={probe.editor() is not None}",
        )
        probe.click(1, NAME)
        entry = probe.editor()
        check(
            "the next click on the Name cell opens the editor",
            entry is not None and probe.app._disks_enclosure_editing is True,
            f"editor={entry is not None} editing={probe.app._disks_enclosure_editing}",
        )
        check(
            "an unnamed enclosure opens blank with its generated name as placeholder",
            entry is not None
            and entry.get_text() == ""
            and entry.get_placeholder_text() == "usb usb3/3-1",
            f"text={entry.get_text()!r} placeholder={entry.get_placeholder_text()!r}",
        )
        check(
            "the editor carries the field's tooltip",
            entry.get_tooltip_text() == dp._ENCLOSURE_NAME_FIELD_TIP,
            repr(entry.get_tooltip_text()),
        )

        # --- Enter saves ----------------------------------------------------
        entry.set_text("threeamigos")
        probe.key(entry, Gdk.KEY_Return)
        check(
            "Enter saves the name and the cell shows it",
            config["enclosures"][UNNAMED] == {"name": "threeamigos", "max_rate": "100M"}
            and probe.cell(1, NAME) == "threeamigos",
            f"config={config['enclosures'].get(UNNAMED)} cell={probe.cell(1, NAME)!r}",
        )
        check(
            "the save closed the editor, cleared the mark, and logged one line",
            probe.editor() is None
            and probe.app._disks_enclosure_editing is False
            and logs.count("VERB: enclosure usb usb3/3-1 named 'threeamigos'") == 1,
            f"editor={probe.editor() is not None} logs={logs}",
        )
        cursor_path, cursor_column = probe.view.get_cursor()
        check(
            "the save's refresh kept the keyboard cursor on the row and its column",
            cursor_path is not None
            and str(cursor_path) == "1"
            and cursor_column is probe.columns[NAME]
            and probe.selected() == ["1"],
            f"cursor={probe.view.get_cursor()}",
        )

        # --- one click reopens on the selected row; Tab walks the cells ----
        probe.click(1, RATE)
        entry = probe.editor()
        check(
            "one click reopens the editor on the selected row (cursor restored)",
            entry is not None,
            f"editor={entry is not None}",
        )
        check(
            "a capped enclosure opens with the saved rate selected",
            entry is not None
            and entry.get_text() == "100M"
            and entry.get_selection_bounds() == (0, 4)
            and entry.get_placeholder_text() == "unlimited",
            f"text={entry.get_text()!r} selection={entry.get_selection_bounds()}",
        )
        entry.set_text("150M")
        probe.key(entry, Gdk.KEY_Tab)
        entry = probe.editor()
        check(
            "Tab saves the rate and moves to the next row's Name cell",
            config["enclosures"][UNNAMED]["max_rate"] == "150M"
            and probe.cell(1, RATE) == "150M"
            and probe.started[-1] == ("Name", "2")
            and entry is not None,
            f"config={config['enclosures'].get(UNNAMED)} started={probe.started[-1]}",
        )
        probe.key(entry, Gdk.KEY_ISO_Left_Tab, state=Gdk.ModifierType.SHIFT_MASK)
        entry = probe.editor()
        check(
            "Shift+Tab moves back to the rate cell",
            probe.started[-1] == ("Max I/O Rate", "1") and entry is not None,
            f"started={probe.started[-1]}",
        )

        # --- a refused rate -------------------------------------------------
        entry.set_text("10x")
        probe.key(entry, Gdk.KEY_Return)
        check(
            "a refused rate is not saved and the cell keeps its value",
            config["enclosures"][UNNAMED]["max_rate"] == "150M"
            and probe.cell(1, RATE) == "150M"
            and probe.editor() is None
            and probe.app._disks_enclosure_editing is False,
            f"config={config['enclosures'].get(UNNAMED)} cell={probe.cell(1, RATE)!r}",
        )
        check(
            "the refused rate raised the error dialog with the reason",
            len(errors) == 1
            and errors[0].startswith("Enclosure threeamigos: max I/O rate not saved.")
            and "invalid max I/O rate '10x'" in errors[0],
            f"errors={errors}",
        )
        check(
            "the refused rate was not logged as a change",
            logs.count("VERB: enclosure threeamigos max I/O rate set to 10x") == 0,
            f"logs={logs}",
        )

        # --- Esc and a focus loss discard; a click inside the table saves --
        entry = probe.open_editor(0, NAME)
        check(
            "a named enclosure opens with the saved name selected",
            entry.get_text() == "fivebays" and entry.get_selection_bounds() == (0, 8),
            f"text={entry.get_text()!r} selection={entry.get_selection_bounds()}",
        )
        entry.set_text("zzz-discarded")
        probe.key(entry, Gdk.KEY_Escape)
        check(
            "Esc discards the edit",
            config["enclosures"][FIVEBAYS]["name"] == "fivebays"
            and probe.cell(0, NAME) == "fivebays"
            and probe.editor() is None
            and probe.app._disks_enclosure_editing is False,
            f"config={config['enclosures'].get(FIVEBAYS)}",
        )
        entry = probe.open_editor(2, NAME)
        entry.set_text("qqq-discarded")
        probe.bait.grab_focus()
        probe.pump()
        check(
            "a click outside the table discards the edit (GTK's rule)",
            config["enclosures"][Z22TB]["name"] == "z22tb"
            and probe.cell(2, NAME) == "z22tb"
            and probe.editor() is None
            and probe.app._disks_enclosure_editing is False
            and len(errors) == 1,
            f"config={config['enclosures'].get(Z22TB)} errors={len(errors)}",
        )
        entry = probe.open_editor(0, NAME)
        entry.set_text("sixbays")
        probe.click(2, KIND)
        check(
            "a click elsewhere in the table saves the edit",
            config["enclosures"][FIVEBAYS]["name"] == "sixbays"
            and probe.cell(0, NAME) == "sixbays"
            and probe.selected() == ["2"]
            and probe.editor() is None,
            f"config={config['enclosures'].get(FIVEBAYS)} selected={probe.selected()}",
        )
        check(
            "each save logged one line",
            logs.count("VERB: enclosure usb usb2/2-2 named 'sixbays'") == 1
            and logs.count("VERB: enclosure threeamigos max I/O rate set to 150M") == 1,
            f"logs={logs}",
        )
        # Clicking the other editable cell of the same row commits the open
        # edit and opens the clicked cell's editor in one go; the page
        # refresh that follows the save waits for that new editor.
        entry = probe.open_editor(0, RATE)
        entry.set_text("111M")
        probe.click(0, NAME)
        entry = probe.editor()
        check(
            "a click on the same row's other editable cell saves and opens that cell",
            config["enclosures"][FIVEBAYS]["max_rate"] == "111M"
            and probe.cell(0, RATE) == "111M"
            and probe.started[-1] == ("Name", "0")
            and entry is not None
            and entry.get_text() == "sixbays"
            and probe.app._disks_enclosure_editing is True,
            f"config={config['enclosures'].get(FIVEBAYS)} started={probe.started[-1]}",
        )
        probe.key(entry, Gdk.KEY_Escape)

        # --- a refresh during an edit ----------------------------------------
        entry = probe.open_editor(2, RATE)
        entry.set_text("50m")
        # Another enclosure's cap changes while this editor is open, and
        # the page refreshes as a background reload would make it do.
        config["enclosures"][FIVEBAYS]["max_rate"] = "200M"
        dp.refresh_disks_page(probe.app)
        probe.pump()
        check(
            "a page refresh during an edit leaves the editor and its text alone",
            probe.editor() is entry and entry.get_text() == "50m",
            f"editor={probe.editor() is entry}",
        )
        check(
            "the refresh's table rebuild waits for the edit",
            probe.app._disks_enclosure_repopulate_pending is True and probe.cell(0, RATE) == "111M",
            f"pending={probe.app._disks_enclosure_repopulate_pending} cell={probe.cell(0, RATE)!r}",
        )
        probe.key(entry, Gdk.KEY_Return)
        check(
            "Enter still saves, and the waiting rebuild ran after the edit",
            config["enclosures"][Z22TB]["max_rate"] == "50m"
            and probe.cell(2, RATE) == "50m"
            and probe.cell(0, RATE) == "200M"
            and probe.app._disks_enclosure_repopulate_pending is False
            and probe.app._disks_enclosure_editing is False,
            f"rows={[probe.cell(r, RATE) for r in range(3)]}",
        )
        # Control: the same rebuild WITHOUT the mark is what the guard
        # exists for — GTK cancels the edit and the typed value is lost.
        entry = probe.open_editor(2, RATE)
        entry.set_text("77m")
        probe.app._disks_enclosure_editing = False
        dp.refresh_disks_page(probe.app)
        probe.pump()
        check(
            "control: a rebuild without the guard cancels the edit (GTK)",
            probe.editor() is None and config["enclosures"][Z22TB]["max_rate"] == "50m",
            f"editor={probe.editor() is not None} config={config['enclosures'].get(Z22TB)}",
        )

        # --- Ctrl-click never edits ------------------------------------------
        probe.bait.grab_focus()
        probe.pump()
        probe.click(0, NAME, modifiers=Gdk.ModifierType.CONTROL_MASK)
        probe.click(0, NAME, modifiers=Gdk.ModifierType.CONTROL_MASK)
        check(
            "Ctrl-click never opens the editor",
            probe.editor() is None,
            f"editor={probe.editor() is not None}",
        )

        # --- the Copy menu --------------------------------------------------
        class _ClipboardGrab:
            def __init__(self):
                self.texts = []

            def set_text(self, text, _length):
                self.texts.append(text)

        grab = _ClipboardGrab()
        path = Gtk.TreePath.new_from_indices([0])
        area = probe.view.get_cell_area(path, probe.columns[NAME])
        hit = probe.view.get_path_at_pos(area.x + 12, area.y + area.height // 2)
        # The Copy callbacks resolve Gtk through gui_helpers' module
        # namespace at call time: hand them a clipboard that records.
        gh.Gtk, real_gtk = (
            types.SimpleNamespace(
                Clipboard=types.SimpleNamespace(get_default=lambda _display: grab),
                Menu=Gtk.Menu,
                MenuItem=Gtk.MenuItem,
                TreeStore=Gtk.TreeStore,
            ),
            gh.Gtk,
        )
        try:
            menu = Gtk.Menu()
            gh.append_treeview_copy_items(menu, probe.view, hit, offset=1)
            labels = [item.get_label() for item in menu.get_children()]
            for item in menu.get_children():
                item.activate()
        finally:
            gh.Gtk = real_gtk
        check(
            "the Copy menu copies the visible cells, not the hidden id",
            labels == ["Copy: sixbays", "Copy row"]
            and grab.texts == ["sixbays", "sixbays\tusb usb2/2-2\t2\ttank\t200M"],
            f"labels={labels} copied={grab.texts}",
        )

        # --- a two-node compute host ---------------------------------------
        role.update(two_node=True, storage_host=False)
        compute = _Probe(
            dp,
            Gtk,
            Gdk,
            dict(config, enclosures=dict(config["enclosures"])),
            topology,
            [],
            [],
        )
        try:
            editable = [
                compute.columns[idx].get_cells()[0].get_property("editable") for idx in range(5)
            ]
            compute.bait.grab_focus()
            compute.pump()
            compute.click(0, NAME)
            compute.click(0, NAME)
            check(
                "on a compute host the cells are read-only",
                editable == [False] * 5 and compute.editor() is None,
                f"editable={editable} editor={compute.editor() is not None}",
            )
        finally:
            compute.close()
        role.update(two_node=True, storage_host=True)
    finally:
        probe.close()

    if all(condition for _label, condition, _detail in results):
        print("ENCLOSURE-EDIT-REALIZED-OK")
        return 0
    return 1


def main():
    # The GUI layer writes session logs; keep them out of /var and out of
    # the repo before anything imports the logging module.
    scratch_root = tempfile.mkdtemp(prefix="enclosure-edit-realized-logs-")
    os.environ.setdefault("ZFSUTILITIES_LOG_DIR", scratch_root)
    xvfb = None
    try:
        xvfb = _ensure_display()
        if xvfb is None:
            print("SKIP: no private display")
            return 3
        return _run_checks()
    finally:
        _release_display(xvfb)
        shutil.rmtree(scratch_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
