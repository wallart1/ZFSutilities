"""Tests for disks_page.py — Disks tab UI."""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from disk_repository import DiskInfo
from enclosure_inventory import EnclosureInfo
from test_support import capture_logs, mock_gtk
from zfs_repository import TopologyNode


def _import_disks_page():
    """Import disks_page under a fresh mocked GTK context."""
    sys.modules.pop("disks_page", None)
    with mock_gtk(fresh=True):
        import disks_page

        return disks_page


def _assert_log_contains(logs, needle):
    """Assert that *needle* appears as a substring in one captured log line."""
    assert any(needle in line for line in logs), f"{needle!r} not found in {logs}"


class _Iter:
    """Truth-y iterator stand-in for FakeListStore."""

    def __init__(self, index):
        self.index = index


class FakeListStore:
    """Minimal ListStore stand-in that supports iteration and value lookups."""

    def __init__(self, rows=None):
        self.rows = rows or []

    def clear(self):
        self.rows = []

    def append(self, row):
        self.rows.append(list(row))
        return _Iter(len(self.rows) - 1)

    def get_iter_first(self):
        return _Iter(0) if self.rows else None

    def iter_next(self, it):
        nxt = it.index + 1
        return _Iter(nxt) if nxt < len(self.rows) else None

    def get_iter(self, path):
        return _Iter(path if isinstance(path, int) else 0)

    def get_iter_from_string(self, path):
        index = int(str(path))
        return _Iter(index) if 0 <= index < len(self.rows) else None

    def get_value(self, it, col):
        return self.rows[it.index][col]

    def get_path(self, it):
        return it.index

    def set_value(self, it, col, value):
        self.rows[it.index][col] = value


def _disk_row(path, pools="", highlight=False, disk_type=""):
    """Return a disk ListStore row with *path*, *pools*, and *highlight* filled in."""
    row = [""] * 14
    row[0] = path
    row[5] = disk_type
    row[10] = pools
    row[13] = highlight
    return row


class _TreeIter:
    """Path-based iterator stand-in for FakeTreeStore."""

    def __init__(self, path):
        self.path = path


class FakeTreeStore:
    """Minimal TreeStore stand-in that supports nested iteration."""

    def __init__(self):
        self.root = []

    def clear(self):
        self.root = []

    def _node(self, parent_path):
        node = self.root
        for idx in parent_path:
            node = node[idx]["children"]
        return node

    def _row_node(self, path):
        node = self.root
        for idx in path[:-1]:
            node = node[idx]["children"]
        return node[path[-1]]

    def append(self, parent_iter, row):
        parent_path = parent_iter.path if parent_iter else ()
        children = self._node(parent_path)
        children.append({"row": list(row), "children": []})
        new_path = parent_path + (len(children) - 1,)
        return _TreeIter(new_path)

    def get_iter_first(self):
        return _TreeIter((0,)) if self.root else None

    def iter_children(self, parent_iter):
        parent_path = parent_iter.path if parent_iter else ()
        children = self._node(parent_path)
        if children:
            return _TreeIter(parent_path + (0,))
        return None

    def iter_next(self, it):
        path = it.path
        parent_path = path[:-1]
        idx = path[-1]
        children = self._node(parent_path)
        if idx + 1 < len(children):
            return _TreeIter(parent_path + (idx + 1,))
        return None

    def get_value(self, it, col):
        return self._row_node(it.path)["row"][col]

    def iter_parent(self, it):
        parent_path = it.path[:-1]
        return _TreeIter(parent_path) if parent_path else None

    def get_path(self, it):
        return it.path

    def get_iter(self, path):
        return _TreeIter(path)

    def set_value(self, it, col, value):
        self._row_node(it.path)["row"][col] = value


class FakeTreeSelection:
    """TreeSelection stand-in with configurable selected paths."""

    def __init__(self, store, paths=None):
        self.store = store
        self.paths = paths or []
        self.selected_paths = []
        self.unselect_all_calls = 0

    def get_selected_rows(self):
        return (self.store, self.paths)

    def select_path(self, path):
        self.selected_paths.append(path)

    def unselect_all(self):
        self.unselect_all_calls += 1
        self.paths = []


class FakeTreeView:
    """TreeView stand-in backed by a FakeTreeStore and FakeTreeSelection."""

    def __init__(self, store, paths=None):
        self.store = store
        self._selection = FakeTreeSelection(store, paths)
        self.scrolled_to = []
        self.expanded = []
        self.collapsed = []
        self.cursor = None

    def get_selection(self):
        return self._selection

    def set_cursor(self, path, column, start_editing):
        """Move the keyboard cursor; in SINGLE mode GTK selects the row too."""
        self.cursor = (path, column, start_editing)
        self._selection.select_path(path)

    def get_cursor(self):
        """The keyboard cursor's (path, column); both None until it is set."""
        if self.cursor is None:
            return (None, None)
        path, column, _start_editing = self.cursor
        return (path, column)

    def expand_row(self, path, open_all):
        self.expanded.append((path, open_all))

    def collapse_row(self, path):
        self.collapsed.append(path)

    def scroll_to_cell(self, path, *args, **_kwargs):
        self.scrolled_to.append(path)


def _make_app(disks=None, topologies=None, enclosures=None):
    """Return a mocked app object ready for disks_page tests."""
    app = MagicMock()
    # Managed-pool scope: fixture pools (topologies and enclosure members)
    # are registered so the display filter keeps them visible.
    registered = set(topologies or {})
    for enclosure in enclosures or []:
        registered.update(enclosure.pools)
    app.config = {
        "pools": [{"name": name, "offsite_candidate": False} for name in sorted(registered)]
    }
    app.stack.get_visible_child_name.return_value = "disks"
    app.enable_treeview_copy = MagicMock()

    cache = MagicMock()
    cache.get.return_value = MagicMock(
        disks=disks or [], topologies=topologies or {}, enclosures=enclosures or []
    )
    app._disks_inventory_cache = cache
    app._disks_syncing_selection = False

    # Default to an empty fake store so selection-restore loops terminate.
    app.disks_store = FakeListStore()

    # Topology store helpers.
    app.disks_topology_store = FakeTreeStore()
    app.disks_topology_view = FakeTreeView(app.disks_topology_store)

    # Dataset tuning store helpers.
    app.disks_dataset_store = FakeListStore()

    # Enclosures section helpers.
    app.enclosures_store = FakeListStore()
    app.enclosures_view = FakeTreeView(app.enclosures_store)
    app._disks_enclosure_rate_btn = MagicMock()
    # No in-place enclosure edit is open and none is waiting on one.
    app._disks_enclosure_editing = False
    app._disks_enclosure_repopulate_pending = False

    # Selection helpers.
    app.disks_view.get_selection.return_value.get_selected_rows.return_value = (
        app.disks_store,
        [],
    )
    app.disks_dataset_view = MagicMock()
    app.disks_dataset_view.get_selection.return_value.get_selected_rows.return_value = (
        app.disks_dataset_store,
        [],
    )

    # Pool selector helpers.
    app._disks_pool_selector.get_active_text.return_value = None
    app._disks_pool_selector.get_active.return_value = -1
    app._disks_pool_selector.get_model.return_value = []

    app.ctx = MagicMock()
    return app


def _disk(**kwargs):
    """Build a DiskInfo with sensible defaults."""
    defaults = {
        "name": "sda",
        "path": "/dev/sda",
        "by_id": "ata-SSD-1234",
        "model": "Test SSD",
        "serial": "ABC123",
        "size_bytes": 1000204886016,
        "size_human": "931.51 GiB",
        "disk_type": "SSD",
        "logical_sector": 512,
        "physical_sector": 512,
        "transport": "sata",
        "pools": [],
        "smart_health": "PASSED",
    }
    defaults.update(kwargs)
    return DiskInfo(**defaults)


def _selector_with_model(app, entries):
    """Give the mocked pool selector a list model and a working set_active().

    *entries* is the ordered list of pool names the selector offers. The
    side effect mirrors Gtk.ComboBoxText: activating index -1 clears the
    active text.
    """
    model = [[name] for name in entries]
    app._disks_pool_selector.get_model.return_value = model

    def _set_active(index):
        app._disks_pool_selector.get_active_text.return_value = (
            model[index][0] if 0 <= index < len(model) else None
        )

    app._disks_pool_selector.set_active.side_effect = _set_active


def _topology(pool_name="pool1", children=None):
    """Build a TopologyNode for a pool."""
    return TopologyNode(
        name=pool_name,
        vdev_type="pool",
        state="ONLINE",
        read=0,
        write=0,
        cksum=0,
        ashift=12,
        children=children or [],
    )


class TestCreateDisksPage(unittest.TestCase):
    """create_disks_page() builds the tab widgets and cache."""

    def test_create_disks_page_builds_widgets_and_cache(self):
        dp = _import_disks_page()
        app = MagicMock()
        app.config = {"pools": []}
        app.enable_treeview_copy = MagicMock()
        app.ctx = MagicMock()

        with patch.object(dp, "refresh_disks_page"):
            page = dp.create_disks_page(app)

        self.assertIsNotNone(page)
        self.assertIsInstance(app._disks_inventory_cache, dp.DiskInventoryCache)
        self.assertIsNotNone(app.disks_store)
        self.assertIsNotNone(app.disks_view)
        self.assertIsNotNone(app.disks_topology_store)
        self.assertIsNotNone(app.disks_topology_view)
        self.assertIsNotNone(app._disks_pool_selector)

    def test_inventory_enclosure_and_topology_headers_carry_tooltips(self):
        """Every column header on all three tables explains its column."""
        dp = _import_disks_page()
        app = MagicMock()
        app.config = {"pools": []}
        app.enable_treeview_copy = MagicMock()
        app.ctx = MagicMock()

        with patch.object(dp, "set_column_header_tooltip") as recorder:
            with patch.object(dp, "refresh_disks_page"):
                dp.create_disks_page(app)

        recorded = [(c.args[1], c.args[2]) for c in recorder.call_args_list]
        self.assertEqual(
            [title for title, _tip in recorded],
            [
                # Enclosures (5) — the first section of the page
                "Name",
                "Kind/Location",
                "Disks",
                "Pools",
                "Max I/O Rate",
                # Disk inventory (13)
                "Name",
                "by-id",
                "Model",
                "Serial",
                "Size",
                "Type",
                "Log-sec",
                "Phy-sec",
                "Transport",
                "Enclosure",
                "Pools",
                "SMART",
                "Wear/Test",
                # Pool topology (7)
                "Name",
                "Type",
                "State",
                "Read",
                "Write",
                "Cksum",
                "Blocksize",
            ],
        )
        for title, tip in recorded:
            self.assertTrue(tip and tip.strip(), f"{title} header tooltip is empty")

    def test_all_three_panes_ellipsize_cells_and_attach_cell_tooltips(self):
        """Every pane's cells ellipsize and show their full text on hover.

        The shared handler behind ``attach_cell_tooltips`` is unit-tested in
        test_gui_helpers; here the recorder pins that all three panes wire
        it, in page order: the Enclosures pane first, passing offset 1 (its
        unrendered id column precedes the visible ones), then the Disk
        Inventory and Pool Topology panes with no offset.
        """
        dp = _import_disks_page()
        app = MagicMock()
        app.config = {"pools": []}
        app.enable_treeview_copy = MagicMock()
        app.ctx = MagicMock()

        with patch.object(dp, "attach_cell_tooltips") as recorder:
            with patch.object(dp, "refresh_disks_page"):
                dp.create_disks_page(app)

        calls = recorder.call_args_list
        self.assertEqual(len(calls), 3)
        self.assertEqual(
            [c.args[2] if len(c.args) > 2 else c.kwargs.get("offset", 0) for c in calls],
            [1, 0, 0],
        )
        views = [c.args[0] for c in calls]
        self.assertEqual(
            views,
            [app.enclosures_view, app.disks_view, app.disks_topology_view],
        )
        self.assertEqual(
            [c.args[1] for c in calls],
            [app.enclosures_store, app.disks_store, app.disks_topology_store],
        )

        # Every pane renderer is an END-ellipsizing CellRendererText: under
        # mock_gtk all renderers share one instance, so the 13+5+7 column
        # loops must account for the ellipsize calls on it (the Enclosures
        # loop also sets "editable", asserted on its own below).
        renderer = dp.Gtk.CellRendererText.return_value
        ellipsize = dp.Pango.EllipsizeMode.END
        properties = [c.args for c in renderer.set_property.call_args_list]
        self.assertEqual(
            [args for args in properties if args[0] == "ellipsize"],
            [("ellipsize", ellipsize)] * 25,
        )
        # Only the Enclosures pane's Name and Max I/O Rate cells are
        # editable; the other three panes set no "editable" property at all.
        self.assertEqual(
            [args for args in properties if args[0] == "editable"],
            [
                ("editable", True),
                ("editable", False),
                ("editable", False),
                ("editable", False),
                ("editable", True),
            ],
        )

    def test_pool_selector_combo_carries_tooltip(self):
        dp = _import_disks_page()
        app = MagicMock()
        app.config = {"pools": []}
        app.enable_treeview_copy = MagicMock()
        app.ctx = MagicMock()

        with patch.object(dp, "refresh_disks_page"):
            dp.create_disks_page(app)

        tip = app._disks_pool_selector.set_tooltip_text.call_args.args[0]
        self.assertTrue(tip.strip())
        self.assertIn("Pick the pool", tip)

    def test_create_disks_page_is_vertically_scrollable(self):
        """The tab is wrapped in a vertical-only ScrolledWindow like other tabs."""
        dp = _import_disks_page()
        app = MagicMock()
        app.config = {"pools": []}
        app.enable_treeview_copy = MagicMock()
        app.ctx = MagicMock()

        with patch.object(dp, "refresh_disks_page"):
            page = dp.create_disks_page(app)

        page.set_policy.assert_any_call(
            dp.Gtk.PolicyType.NEVER,
            dp.Gtk.PolicyType.AUTOMATIC,
        )
        page.add.assert_called()
        # The page viewport sizes its content by NATURAL height: the
        # section tables sit in capped scrolled windows whose minimums are
        # tiny, and the default MINIMUM policy would crush them at short
        # window heights.
        page.get_child.return_value.set_vscroll_policy.assert_called_once_with(
            dp.Gtk.ScrollablePolicy.NATURAL
        )
        # The page content enforces a minimum height so the page-level
        # scrollbar engages instead of squashing it.
        dp.Gtk.Box.return_value.set_size_request.assert_any_call(
            -1,
            dp.DISKS_TOPOLOGY_MIN_HEIGHT,
        )

    def test_create_disks_page_has_no_view_switcher(self):
        """The page shows its sections directly, with no radio/stack switcher."""
        dp = _import_disks_page()
        app = MagicMock()
        app.config = {"pools": []}
        app.enable_treeview_copy = MagicMock()
        app.ctx = MagicMock()

        with patch.object(dp, "refresh_disks_page"):
            dp.create_disks_page(app)

        dp.Gtk.RadioButton.assert_not_called()
        dp.Gtk.Stack.assert_not_called()

    def test_pool_selector_lives_in_topology_section(self):
        """The pool selector row is packed inside the Pool Topology section."""
        dp = _import_disks_page()
        app = MagicMock()
        app.config = {"pools": []}
        app.enable_treeview_copy = MagicMock()
        app.ctx = MagicMock()

        boxes = []

        def _distinct_box(*_args, **_kwargs):
            box = MagicMock()
            boxes.append(box)
            return box

        with (
            patch.object(dp.Gtk, "Box", side_effect=_distinct_box),
            patch.object(dp, "refresh_disks_page"),
        ):
            dp.create_disks_page(app)

        selector = app._disks_pool_selector
        controls = next(
            box
            for box in boxes
            if any(call.args and call.args[0] is selector for call in box.pack_start.call_args_list)
        )
        # The selector row is hosted by the page-content box (the same box
        # that packs the panes' ScrolledWindow), not by the page-level box.
        hosts = [
            box
            for box in boxes
            if any(call.args and call.args[0] is controls for call in box.pack_start.call_args_list)
        ]
        self.assertEqual(len(hosts), 1)
        self.assertTrue(
            any(
                call.args and call.args[0] is dp.Gtk.ScrolledWindow.return_value
                for call in hosts[0].pack_start.call_args_list
            )
        )
        page_box = next(
            box
            for box in boxes
            if any(call.args and call.args[0] is hosts[0] for call in box.pack_start.call_args_list)
        )
        self.assertFalse(
            any(
                call.args and call.args[0] is controls
                for call in page_box.pack_start.call_args_list
            )
        )
        # The hint describes the repurposed selector, not topology switching.
        labels = [c.kwargs.get("label") for c in dp.Gtk.Label.call_args_list]
        self.assertIn("Selected pool — pool actions and disk highlights follow it", labels)
        self.assertNotIn("Select a pool for its vdev topology", labels)

    def test_enclosures_section_is_packed_first(self):
        """The Enclosures section is the first section of the page.

        The page reads top to bottom: Enclosures, Disk Inventory, Pool
        Topology. A GtkBox places its children in pack order, so the page
        content box packs the Enclosures box before the Disk Inventory
        title, and that title before the Pool Topology title.
        """
        dp = _import_disks_page()
        app = MagicMock()
        app.config = {"pools": []}
        app.enable_treeview_copy = MagicMock()
        app.ctx = MagicMock()

        boxes = []
        titles = {}
        scrollers = {}

        def _distinct_box(*_args, **_kwargs):
            box = MagicMock()
            boxes.append(box)
            return box

        def _distinct_title(text):
            title = MagicMock()
            titles[title] = text
            return title

        def _distinct_scroll(view, *_args, **_kwargs):
            scroll = MagicMock()
            scrollers[scroll] = view
            return scroll

        # Distinct TreeViews too: the mock hands out one shared instance per
        # class, which would make the per-section table checks below
        # meaningless (every pane would be the same object).
        with (
            patch.object(dp.Gtk, "Box", side_effect=_distinct_box),
            patch.object(dp.Gtk, "TreeView", side_effect=lambda *_a, **_k: MagicMock()),
            patch.object(dp, "bold_label", side_effect=_distinct_title),
            patch.object(dp, "capped_treeview_scroll", side_effect=_distinct_scroll),
            patch.object(dp, "refresh_disks_page"),
        ):
            dp.create_disks_page(app)

        def _packs(box, widget):
            """Return True when *box* packs *widget* with pack_start."""
            return any(
                call.args and call.args[0] is widget for call in box.pack_start.call_args_list
            )

        title_of = {text: title for title, text in titles.items()}
        enclosures_box = next(box for box in boxes if _packs(box, title_of["Enclosures"]))
        content_box = next(box for box in boxes if _packs(box, enclosures_box))

        # The Disk Inventory and Pool Topology titles sit directly in the
        # content box; the Enclosures section is one box of its own.
        self.assertTrue(_packs(content_box, title_of["Disk Inventory"]))
        self.assertTrue(_packs(content_box, title_of["Pool Topology"]))

        packed = [call.args[0] for call in content_box.pack_start.call_args_list]
        self.assertIs(packed[0], enclosures_box)
        self.assertLess(
            packed.index(title_of["Disk Inventory"]), packed.index(title_of["Pool Topology"])
        )

        # Each table's scrolled window lives in its own section: the
        # Enclosures table inside the Enclosures box, the Disk Inventory
        # table in the content box below it.
        def _scroll_wrapping(view):
            return next(scroll for scroll, wrapped in scrollers.items() if wrapped is view)

        self.assertTrue(_packs(enclosures_box, _scroll_wrapping(app.enclosures_view)))
        self.assertFalse(_packs(enclosures_box, _scroll_wrapping(app.disks_view)))
        self.assertTrue(_packs(content_box, _scroll_wrapping(app.disks_view)))


class TestDiskInventoryCache(unittest.TestCase):
    """DiskInventoryCache loads and maps disk inventory to pool topology."""

    def test_load_maps_disk_path_to_pool(self):
        dp = _import_disks_page()
        disk_repo = MagicMock()
        disk_repo.disk_inventory.return_value = MagicMock(
            disks=[_disk(path="/dev/sda")],
            by_path={"/dev/sda": _disk(path="/dev/sda")},
        )
        zfs_repo = MagicMock()
        zfs_repo.list_pools_full.return_value = [{"name": "pool1"}]
        zfs_repo.pool_topology.return_value = _topology(
            "pool1",
            children=[
                TopologyNode(
                    name="/dev/sda",
                    vdev_type="disk",
                    state="ONLINE",
                    read=0,
                    write=0,
                    cksum=0,
                    ashift=None,
                    children=[],
                )
            ],
        )
        zfs_repo.get_ashift.return_value = MagicMock(effective=12)

        cache = dp.DiskInventoryCache(disk_repo, zfs_repo)
        data = cache._load()

        self.assertEqual(len(data.disks), 1)
        self.assertEqual(data.disks[0].pools, ["pool1"])
        self.assertEqual(data.topologies["pool1"].ashift, 12)

    def test_load_maps_partition_path_to_pool(self):
        dp = _import_disks_page()
        partition = _disk(
            path="/dev/sda1",
            disk_type="part",
            parent_path="/dev/sda",
            pools=[],
        )
        disk_repo = MagicMock()
        disk_repo.disk_inventory.return_value = MagicMock(
            disks=[partition],
            by_path={"/dev/sda1": partition},
        )
        zfs_repo = MagicMock()
        zfs_repo.list_pools_full.return_value = [{"name": "pool1"}]
        zfs_repo.pool_topology.return_value = _topology(
            "pool1",
            children=[
                TopologyNode(
                    name="/dev/sda1",
                    vdev_type="disk",
                    state="ONLINE",
                    read=0,
                    write=0,
                    cksum=0,
                    ashift=None,
                    children=[],
                )
            ],
        )
        zfs_repo.get_ashift.return_value = MagicMock(effective=12)

        cache = dp.DiskInventoryCache(disk_repo, zfs_repo)
        data = cache._load()

        self.assertEqual(len(data.disks), 1)
        self.assertEqual(data.disks[0].pools, ["pool1"])

    def test_load_partition_member_names_partition_row_only(self):
        """A pool built on partitions names the partition row, never the disk row.

        Topology leaves for partition-member pools are by-id ``-partN``
        paths; they resolve to the partition's own row. A disk with
        partitions is never itself a member, so its Pools column stays
        blank (selecting it takes the no-pool branch).
        """
        dp = _import_disks_page()
        whole = _disk(path="/dev/sda", parent_path=None, by_id="ata-SSD-1234")
        partition = _disk(
            path="/dev/sda2",
            name="sda2",
            disk_type="part",
            parent_path="/dev/sda",
            by_id="ata-SSD-1234-part2",
            pools=[],
        )
        disk_repo = MagicMock()
        disk_repo.disk_inventory.return_value = MagicMock(
            disks=[whole, partition],
            by_path={"/dev/sda": whole, "/dev/sda2": partition},
        )
        zfs_repo = MagicMock()
        zfs_repo.list_pools_full.return_value = [{"name": "pool1"}]
        zfs_repo.pool_topology.return_value = _topology(
            "pool1",
            children=[
                TopologyNode(
                    name="/dev/disk/by-id/ata-SSD-1234-part2",
                    vdev_type="disk",
                    state="ONLINE",
                    read=0,
                    write=0,
                    cksum=0,
                    ashift=None,
                    children=[],
                )
            ],
        )
        zfs_repo.get_ashift.return_value = MagicMock(effective=12)

        # On a real host the by-id leaf symlinks to the kernel partition
        # path; model that resolution so the fixture matches production
        # device layout (realpath of a nonexistent path is a no-op here).
        real_paths = {"/dev/disk/by-id/ata-SSD-1234-part2": "/dev/sda2"}
        orig_realpath = os.path.realpath
        cache = dp.DiskInventoryCache(disk_repo, zfs_repo)
        with patch.object(
            dp.os.path,
            "realpath",
            side_effect=lambda p: real_paths.get(p, orig_realpath(p)),
        ):
            data = cache._load()

        by_path = {disk.path: disk for disk in data.disks}
        self.assertEqual(by_path["/dev/sda"].pools, [])
        self.assertEqual(by_path["/dev/sda2"].pools, ["pool1"])

    def test_load_partitions_in_distinct_pools_name_their_own_rows(self):
        """Partitions of one disk in different pools each name their own pool.

        The disk row carries no pool name: partitions on one disk can be
        members of different pools, and the disk itself is a member of
        neither.
        """
        dp = _import_disks_page()
        whole = _disk(path="/dev/sda", parent_path=None, by_id="ata-SSD-1234")
        part1 = _disk(
            path="/dev/sda1",
            name="sda1",
            disk_type="part",
            parent_path="/dev/sda",
            by_id="ata-SSD-1234-part1",
            pools=[],
        )
        part2 = _disk(
            path="/dev/sda2",
            name="sda2",
            disk_type="part",
            parent_path="/dev/sda",
            by_id="ata-SSD-1234-part2",
            pools=[],
        )
        disk_repo = MagicMock()
        disk_repo.disk_inventory.return_value = MagicMock(
            disks=[whole, part1, part2],
            by_path={"/dev/sda": whole, "/dev/sda1": part1, "/dev/sda2": part2},
        )
        zfs_repo = MagicMock()
        zfs_repo.list_pools_full.return_value = [
            {"name": "pool1"},
            {"name": "pool2"},
        ]
        zfs_repo.pool_topology.side_effect = lambda name: _topology(
            name,
            children=[
                TopologyNode(
                    name=f"/dev/sda{name[-1]}",
                    vdev_type="disk",
                    state="ONLINE",
                    read=0,
                    write=0,
                    cksum=0,
                    ashift=None,
                    children=[],
                )
            ],
        )
        zfs_repo.get_ashift.return_value = MagicMock(effective=12)

        cache = dp.DiskInventoryCache(disk_repo, zfs_repo)
        data = cache._load()

        by_path = {disk.path: disk for disk in data.disks}
        self.assertEqual(by_path["/dev/sda"].pools, [])
        self.assertEqual(by_path["/dev/sda1"].pools, ["pool1"])
        self.assertEqual(by_path["/dev/sda2"].pools, ["pool2"])

    def test_load_passes_through_repository_filtering(self):
        """The cache must not re-add disks the repository filtered out.

        Boot-disk hiding lives in DiskRepository.list_disks(); the cache has
        no inventory of its own, so whatever the repository returns is what
        the Disks page shows.
        """
        dp = _import_disks_page()
        disk_repo = MagicMock()
        disk_repo.disk_inventory.return_value = MagicMock(
            disks=[_disk(path="/dev/sdb")],
            by_path={"/dev/sdb": _disk(path="/dev/sdb")},
        )
        zfs_repo = MagicMock()
        zfs_repo.list_pools_full.return_value = []

        cache = dp.DiskInventoryCache(disk_repo, zfs_repo)
        data = cache._load()

        self.assertEqual([d.path for d in data.disks], ["/dev/sdb"])


class TestRefreshDisksPage(unittest.TestCase):
    """refresh_disks_page() repopulates stores from cached inventory data."""

    def test_refresh_repopulates_disk_store(self):
        dp = _import_disks_page()
        disks = [
            _disk(path="/dev/sda", model="SSD A", smart_health="PASSED", wear_percent=85),
            _disk(path="/dev/sdb", model="SSD B", smart_health="PASSED"),
        ]
        app = _make_app(disks=disks, topologies={})

        dp.refresh_disks_page(app)

        self.assertEqual(len(app.disks_store.rows), 2)
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_NAME], "/dev/sda")
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_MODEL], "SSD A")
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_SMART], "PASSED")
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_HEALTH], "85%")
        self.assertEqual(app.disks_store.rows[1][dp.COL_D_HEALTH], "-")
        self.assertEqual(app.disks_store.rows[1][dp.COL_D_NAME], "/dev/sdb")

    def test_refresh_health_cell_shows_hdd_surface_test(self):
        """The combined Wear/Test cell shows surface-test status for HDDs."""
        dp = _import_disks_page()
        sys.modules.pop("disk_surface_test", None)
        with mock_gtk(fresh=True):
            import disk_surface_test as dst

        disks = [
            _disk(path="/dev/sdc", model="HDD C", disk_type="HDD"),
        ]
        app = _make_app(disks=disks, topologies={})
        running = {
            "status": "running",
            "mode": "long",
            "progress_percent": 60,
            "eta": None,
        }
        with patch.object(
            dst, "load_surface_test_state", return_value={"tests": {"/dev/sdc": running}}
        ):
            dp.refresh_disks_page(app)
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_HEALTH], "60%")

    def test_refresh_health_cell_blank_for_hdd_partition(self):
        """A partition row shows no surface-test status — physical rows only."""
        dp = _import_disks_page()
        sys.modules.pop("disk_surface_test", None)
        with mock_gtk(fresh=True):
            import disk_surface_test as dst

        disk = _disk(path="/dev/sdc1", model="", disk_type="part", parent_path="/dev/sdc")
        app = _make_app(disks=[disk], topologies={})
        running = {
            "status": "running",
            "mode": "short",
            "progress_percent": 20,
            "eta": None,
        }
        with patch.object(
            dst, "load_surface_test_state", return_value={"tests": {"/dev/sdc": running}}
        ):
            dp.refresh_disks_page(app)
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_HEALTH], "")

    def test_refresh_smart_columns_blank_for_partition(self):
        """Partition rows show blank SMART and Wear/Test cells; the parent
        disk's rows keep their verdict and wear percentage."""
        dp = _import_disks_page()
        sys.modules.pop("disk_surface_test", None)
        with mock_gtk(fresh=True):
            import disk_surface_test as dst

        disks = [
            _disk(path="/dev/sda", model="SSD A", smart_health="PASSED", wear_percent=85),
            _disk(
                path="/dev/sda1",
                model="",
                disk_type="part",
                parent_path="/dev/sda",
                smart_health="",
            ),
        ]
        app = _make_app(disks=disks, topologies={})
        with patch.object(dst, "load_surface_test_state", return_value={"tests": {}}):
            dp.refresh_disks_page(app)

        self.assertEqual(app.disks_store.rows[0][dp.COL_D_SMART], "PASSED")
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_HEALTH], "85%")
        self.assertEqual(app.disks_store.rows[1][dp.COL_D_SMART], "")
        self.assertEqual(app.disks_store.rows[1][dp.COL_D_HEALTH], "")

    def test_refresh_maps_pool_membership(self):
        dp = _import_disks_page()
        disks = [_disk(path="/dev/sda", pools=["pool1"])]
        topology = _topology(
            "pool1",
            children=[
                TopologyNode(
                    name="/dev/sda",
                    vdev_type="disk",
                    state="ONLINE",
                    read=0,
                    write=0,
                    cksum=0,
                    ashift=None,
                    children=[],
                )
            ],
        )
        app = _make_app(disks=disks, topologies={"pool1": topology})

        dp.refresh_disks_page(app)

        self.assertEqual(len(app.disks_store.rows), 1)
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_POOLS], "pool1")

    def test_refresh_preserves_selection(self):
        dp = _import_disks_page()
        disks = [
            _disk(path="/dev/sda"),
            _disk(path="/dev/sdb"),
        ]
        app = _make_app(disks=disks, topologies={})
        app.disks_store = FakeListStore(
            [
                _disk_row("/dev/sda"),
                _disk_row("/dev/sdb"),
            ]
        )

        # Simulate /dev/sdb being selected before refresh.
        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (
            app.disks_store,
            [1],
        )
        captured_paths = []
        selection.select_path = captured_paths.append

        dp.refresh_disks_page(app)

        self.assertEqual(len(captured_paths), 1)
        self.assertEqual(captured_paths[0], 1)

    def test_on_disks_refresh_invalidates_cache_and_logs(self):
        dp = _import_disks_page()
        app = _make_app()
        with patch.object(dp, "refresh_disks_page") as mock_refresh:
            with capture_logs() as logs:
                dp.on_disks_refresh(app)

        app._disks_inventory_cache.invalidate.assert_called_once()
        mock_refresh.assert_called_once_with(app)
        _assert_log_contains(logs, "VERB: Disks refreshed")


class TestSelectionAndTopology(unittest.TestCase):
    """Selection changes drive the pool selector and topology view."""

    def test_selection_change_selects_pool_and_tints_topology_device(self):
        dp = _import_disks_page()
        topology = _topology(
            "pool1",
            children=[
                TopologyNode(
                    name="/dev/sda",
                    vdev_type="disk",
                    state="ONLINE",
                    read=0,
                    write=0,
                    cksum=0,
                    ashift=None,
                    children=[],
                )
            ],
        )
        app = _make_app(
            disks=[_disk(path="/dev/sda", pools=["pool1"])],
            topologies={"pool1": topology},
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sda", "pool1")])
        app._disks_pool_selector.get_active_text.return_value = None
        app._disks_pool_selector.get_model.return_value = [["pool1"]]

        def _set_active(index):
            model = app._disks_pool_selector.get_model.return_value
            app._disks_pool_selector.get_active_text.return_value = (
                model[index][0] if 0 <= index < len(model) else None
            )

        app._disks_pool_selector.set_active.side_effect = _set_active

        dp._repopulate_topology(app)

        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (
            app.disks_store,
            [0],
        )

        dp._on_disk_selection_changed(selection, app)

        app._disks_pool_selector.set_active.assert_called_with(0)
        self.assertTrue(len(app.disks_topology_store.root) > 0)
        # The topology pane shows teal text only — nothing is selected.
        self.assertEqual(app.disks_topology_view.get_selection().selected_paths, [])
        disk_row = app.disks_topology_store.root[0]["children"][0]["row"]
        self.assertTrue(disk_row[dp.COL_T_HIGHLIGHT])
        # The disk's pool is both selected in the selector and tinted, so it
        # is the one pool expanded in the all-pools tree.
        self.assertEqual(app.disks_topology_view.expanded, [((0,), True)])

    def test_topology_selection_change_does_not_select_disk_row(self):
        dp = _import_disks_page()
        topology = _topology(
            "pool1",
            children=[
                TopologyNode(
                    name="/dev/sda",
                    vdev_type="disk",
                    state="ONLINE",
                    read=0,
                    write=0,
                    cksum=0,
                    ashift=None,
                    children=[],
                )
            ],
        )
        app = _make_app(
            disks=[_disk(path="/dev/sda", pools=["pool1"])],
            topologies={"pool1": topology},
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sda", "pool1")])
        disk_selection = FakeTreeSelection(app.disks_store, paths=[0])
        app.disks_view.get_selection.return_value = disk_selection
        app._disks_pool_selector.get_active_text.return_value = "pool1"

        dp._repopulate_topology(app)

        selection = app.disks_topology_view.get_selection()
        selection.paths = [(0, 0)]
        dp._on_topology_selection_changed(selection, app)

        # Teal highlight is applied, but no inventory row is selected — the
        # prior disk selection is dropped, never replaced with another row.
        self.assertEqual(disk_selection.selected_paths, [])
        self.assertEqual(disk_selection.unselect_all_calls, 1)
        self.assertEqual(app.disks_view.scroll_to_cell.call_args_list, [])
        self.assertTrue(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])

    def test_topology_selection_clears_disk_and_enclosure_selections(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[_disk(path="/dev/sda", pools=["pool1"])],
            topologies={"pool1": _leaves_topology("pool1", ("/dev/sda",))},
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sda", "pool1")])
        disk_selection = FakeTreeSelection(app.disks_store, paths=[0])
        app.disks_view.get_selection.return_value = disk_selection
        app.enclosures_view.get_selection().paths = [0]
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        dp._repopulate_topology(app)

        selection = app.disks_topology_view.get_selection()
        selection.paths = [(0, 0, 0)]
        dp._on_topology_selection_changed(selection, app)

        self.assertEqual(disk_selection.unselect_all_calls, 1)
        self.assertEqual(disk_selection.paths, [])
        enclosure_selection = app.enclosures_view.get_selection()
        self.assertEqual(enclosure_selection.unselect_all_calls, 1)
        self.assertEqual(enclosure_selection.paths, [])

    def test_pool_selector_change_highlights_member_disks(self):
        dp = _import_disks_page()
        disks = [
            _disk(path="/dev/sda", pools=["pool1"]),
            _disk(path="/dev/sdb", pools=["pool2"]),
            _disk(path="/dev/sdc", pools=["pool1", "pool2"]),
        ]
        app = _make_app(
            disks=disks,
            topologies={
                "pool1": _topology("pool1"),
                "pool2": _topology("pool2"),
            },
        )
        app.disks_store = FakeListStore(
            [
                _disk_row("/dev/sda"),
                _disk_row("/dev/sdb"),
                _disk_row("/dev/sdc"),
            ]
        )
        app._disks_pool_selector.get_active_text.return_value = "pool1"

        dp._repopulate_topology(app)

        self.assertTrue(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])
        self.assertFalse(app.disks_store.rows[1][dp.COL_D_HIGHLIGHT])
        self.assertTrue(app.disks_store.rows[2][dp.COL_D_HIGHLIGHT])

    def test_topology_repopulate_expands_active_pool(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[_disk(path="/dev/sda", pools=["pool1"])],
            topologies={"pool1": _topology("pool1"), "pool2": _topology("pool2")},
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sda", "pool1")])
        app._disks_pool_selector.get_active_text.return_value = "pool1"

        dp._repopulate_topology(app)

        # The active pool expands fully; the unrelated pool stays collapsed.
        self.assertEqual(app.disks_topology_view.expanded, [((0,), True)])
        self.assertEqual(app.disks_topology_view.collapsed, [(1,)])

    def test_topology_repopulate_without_topology_does_not_expand(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[_disk(path="/dev/sda", pools=["pool1"])],
            topologies={},
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sda", "pool1")])
        app._disks_pool_selector.get_active_text.return_value = None

        dp._repopulate_topology(app)

        self.assertEqual(app.disks_topology_view.expanded, [])
        self.assertEqual(app.disks_topology_view.collapsed, [])

    def test_highlight_cleared_for_missing_pool(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[_disk(path="/dev/sda", pools=["pool1"])],
            topologies={},
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sda", highlight=True)])
        app._disks_pool_selector.get_active_text.return_value = None

        dp._highlight_pool_disks(app, None)

        self.assertFalse(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])

    def test_refresh_restores_highlight_for_active_pool(self):
        dp = _import_disks_page()
        disks = [
            _disk(path="/dev/sda", pools=["pool1"]),
            _disk(path="/dev/sdb", pools=["pool2"]),
        ]
        app = _make_app(
            disks=disks,
            topologies={"pool1": _topology("pool1")},
        )
        app.disks_store = FakeListStore()
        app._disks_pool_selector.get_active_text.return_value = "pool1"

        dp.refresh_disks_page(app)

        self.assertTrue(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])
        self.assertFalse(app.disks_store.rows[1][dp.COL_D_HIGHLIGHT])

    def test_disk_cell_highlight_func_sets_foreground(self):
        dp = _import_disks_page()
        renderer = MagicMock()
        model = MagicMock()
        tree_iter = MagicMock()

        model.get_value.return_value = True
        dp._disk_cell_highlight_func(MagicMock(), renderer, model, tree_iter)
        renderer.set_property.assert_called_with("foreground", dp.POOL_MEMBER_HIGHLIGHT_FG)

        renderer.reset_mock()
        model.get_value.return_value = False
        dp._disk_cell_highlight_func(MagicMock(), renderer, model, tree_iter)
        renderer.set_property.assert_called_with("foreground", None)


def _mirror_topology(disk_names=("/dev/sda", "/dev/sdb")):
    """Build a pool1 topology with a single mirror vdev of *disk_names*."""
    return _topology(
        "pool1",
        children=[
            TopologyNode(
                name="mirror-0",
                vdev_type="mirror",
                state="ONLINE",
                read=0,
                write=0,
                cksum=0,
                ashift=None,
                children=[
                    TopologyNode(
                        name=name,
                        vdev_type="disk",
                        state="ONLINE",
                        read=0,
                        write=0,
                        cksum=0,
                        ashift=None,
                        children=[],
                    )
                    for name in disk_names
                ],
            )
        ],
    )


class TestTopologyBlocksizeRendering(unittest.TestCase):
    """The Blocksize cell is row-kind specific: the ashift-based size with
    its derivation on pool rows, the member disk's physical sector size on
    device rows, and "-" on vdev-group rows."""

    def _disk_node(self, name):
        return TopologyNode(
            name=name,
            vdev_type="disk",
            state="ONLINE",
            read=0,
            write=0,
            cksum=0,
            ashift=None,
            children=[],
        )

    def test_pool_row_renders_ashift_based_blocksize_with_derivation(self):
        dp = _import_disks_page()
        store = FakeTreeStore()
        dp._populate_topology_store(store, None, _topology("pool1"), dp._member_sector_lookup([]))
        pool_row = store.root[0]["row"]
        self.assertEqual(pool_row[dp.COL_T_ASHIFT], "4096 bytes (ashift 12)")

    def test_pool_row_without_ashift_renders_dash(self):
        dp = _import_disks_page()
        store = FakeTreeStore()
        dp._populate_topology_store(
            store,
            None,
            TopologyNode(
                name="pool1",
                vdev_type="pool",
                state="ONLINE",
                read=0,
                write=0,
                cksum=0,
                ashift=None,
                children=[],
            ),
            dp._member_sector_lookup([]),
        )
        pool_row = store.root[0]["row"]
        self.assertEqual(pool_row[dp.COL_T_ASHIFT], "-")

    def test_device_row_renders_backing_disk_physical_sector(self):
        dp = _import_disks_page()
        store = FakeTreeStore()
        resolver = dp._member_sector_lookup([_disk(path="/dev/sda", physical_sector=4096)])
        dp._populate_topology_store(store, None, self._disk_node("/dev/sda"), resolver)
        disk_row = store.root[0]["row"]
        self.assertEqual(disk_row[dp.COL_T_ASHIFT], "4096 bytes")

    def test_device_row_without_inventory_entry_renders_dash(self):
        # The boot disk never appears in the inventory, so its members
        # resolve to nothing and fall back to "-".
        dp = _import_disks_page()
        store = FakeTreeStore()
        resolver = dp._member_sector_lookup([_disk(path="/dev/sdb")])
        dp._populate_topology_store(store, None, self._disk_node("/dev/sda"), resolver)
        disk_row = store.root[0]["row"]
        self.assertEqual(disk_row[dp.COL_T_ASHIFT], "-")

    def test_device_row_without_physical_sector_renders_dash(self):
        dp = _import_disks_page()
        store = FakeTreeStore()
        resolver = dp._member_sector_lookup([_disk(path="/dev/sda", physical_sector=None)])
        dp._populate_topology_store(store, None, self._disk_node("/dev/sda"), resolver)
        disk_row = store.root[0]["row"]
        self.assertEqual(disk_row[dp.COL_T_ASHIFT], "-")

    def test_mirror_row_renders_dash_but_members_show_sector(self):
        dp = _import_disks_page()
        store = FakeTreeStore()
        disks = [
            _disk(path="/dev/sda", physical_sector=4096),
            _disk(path="/dev/sdb", physical_sector=512),
        ]
        resolver = dp._member_sector_lookup(disks)
        dp._populate_topology_store(
            store, None, _mirror_topology(("/dev/sda", "/dev/sdb")), resolver
        )
        mirror_row = store.root[0]["children"][0]["row"]
        self.assertEqual(mirror_row[dp.COL_T_ASHIFT], "-")
        member_rows = store.root[0]["children"][0]["children"]
        self.assertEqual(member_rows[0]["row"][dp.COL_T_ASHIFT], "4096 bytes")
        self.assertEqual(member_rows[1]["row"][dp.COL_T_ASHIFT], "512 bytes")


class TestTopologySelectionHighlight(unittest.TestCase):
    """Topology selection highlights the matching inventory rows."""

    def _highlight_app(self, disk_names=("/dev/sda", "/dev/sdb"), extra_rows=("/dev/sdc",)):
        disks = [_disk(path=name, pools=["pool1"]) for name in disk_names]
        disks.extend(_disk(path=name, pools=[]) for name in extra_rows)
        app = _make_app(
            disks=disks,
            topologies={"pool1": _mirror_topology(disk_names)},
        )
        rows = [_disk_row(name, "pool1") for name in disk_names]
        rows.extend(_disk_row(name) for name in extra_rows)
        app.disks_store = FakeListStore(rows)
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        return app

    def _select(self, dp, app, path):
        dp._repopulate_topology(app)
        selection = app.disks_topology_view.get_selection()
        selection.paths = [path]
        dp._on_topology_selection_changed(selection, app)
        return app.disks_store.rows

    def test_pool_node_selection_highlights_all_pool_disks(self):
        dp = _import_disks_page()
        app = self._highlight_app()
        rows = self._select(dp, app, (0,))
        self.assertTrue(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])

    def test_vdev_node_selection_highlights_vdev_members(self):
        dp = _import_disks_page()
        app = self._highlight_app()
        rows = self._select(dp, app, (0, 0))
        self.assertTrue(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])

    def test_disk_node_selection_highlights_single_disk(self):
        dp = _import_disks_page()
        app = self._highlight_app()
        rows = self._select(dp, app, (0, 0, 0))
        self.assertTrue(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])

    def test_empty_topology_selection_restores_pool_highlight(self):
        dp = _import_disks_page()
        app = self._highlight_app()
        rows = self._select(dp, app, (0, 0))
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])

        selection = app.disks_topology_view.get_selection()
        selection.paths = []
        dp._on_topology_selection_changed(selection, app)

        self.assertTrue(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])

    def test_partition_leaf_highlights_partition_row_only(self):
        dp = _import_disks_page()
        disks = [
            _disk(path="/dev/sda", pools=[]),
            _disk(path="/dev/sda1", parent_path="/dev/sda", pools=["pool1"]),
            _disk(path="/dev/sdb", pools=[]),
        ]
        app = _make_app(disks=disks, topologies={"pool1": _mirror_topology(("/dev/sda1",))})
        app.disks_store = FakeListStore(
            [_disk_row("/dev/sda"), _disk_row("/dev/sda1", "pool1"), _disk_row("/dev/sdb")]
        )
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        rows = self._select(dp, app, (0, 0, 0))
        # Kind for kind: the partition member tints its own row, not the disk.
        self.assertFalse(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])

    def test_whole_disk_leaf_highlights_disk_row_only(self):
        dp = _import_disks_page()
        disks = [
            _disk(path="/dev/sda", pools=["pool1"]),
            _disk(path="/dev/sda1", parent_path="/dev/sda", pools=[]),
            _disk(path="/dev/sdb", pools=[]),
        ]
        app = _make_app(disks=disks, topologies={"pool1": _mirror_topology(("/dev/sda",))})
        app.disks_store = FakeListStore(
            [_disk_row("/dev/sda", "pool1"), _disk_row("/dev/sda1"), _disk_row("/dev/sdb")]
        )
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        rows = self._select(dp, app, (0, 0, 0))
        # Kind for kind: the whole-disk member tints its own row, and a
        # partition row on it stays untinted.
        self.assertTrue(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])


class TestTopologySelectionHighlightsMemberRow(unittest.TestCase):
    """A topology member tints the row that is the member, kind for kind."""

    def _select(self, dp, app, path):
        dp._repopulate_topology(app)
        selection = app.disks_topology_view.get_selection()
        selection.paths = [path]
        dp._on_topology_selection_changed(selection, app)
        return app.disks_store.rows

    def _app_with_partition_members(self, leaf_names):
        """One mirror pool whose members are partitions of sda and sdb (by-id)."""
        disks = [
            _disk(path="/dev/sda", by_id="ata-SSD-1234", pools=[]),
            _disk(
                path="/dev/sda2",
                by_id="ata-SSD-1234-part2",
                parent_path="/dev/sda",
                disk_type="part",
                pools=["pool1"],
            ),
            _disk(path="/dev/sdb", by_id="ata-HDD-5678", pools=[]),
            _disk(
                path="/dev/sdb1",
                by_id="ata-HDD-5678-part1",
                parent_path="/dev/sdb",
                disk_type="part",
                pools=["pool1"],
            ),
            _disk(path="/dev/sdc", pools=[]),
        ]
        app = _make_app(disks=disks, topologies={"pool1": _mirror_topology(leaf_names)})
        app.disks_store = FakeListStore(
            [
                _disk_row("/dev/sda"),
                _disk_row("/dev/sda2", "pool1"),
                _disk_row("/dev/sdb"),
                _disk_row("/dev/sdb1", "pool1"),
                _disk_row("/dev/sdc"),
            ]
        )
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        return app

    def test_by_id_partition_member_tints_partition_row(self):
        dp = _import_disks_page()
        app = self._app_with_partition_members(("/dev/disk/by-id/ata-SSD-1234-part2",))
        rows = self._select(dp, app, (0, 0, 0))
        self.assertFalse(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[4][dp.COL_D_HIGHLIGHT])

    def test_vdev_node_tints_all_member_rows(self):
        dp = _import_disks_page()
        app = self._app_with_partition_members(
            ("/dev/disk/by-id/ata-SSD-1234-part2", "/dev/disk/by-id/ata-HDD-5678-part1")
        )
        rows = self._select(dp, app, (0, 0))
        self.assertFalse(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[3][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[4][dp.COL_D_HIGHLIGHT])

    def test_kernel_path_partition_member_tints_partition_row(self):
        dp = _import_disks_page()
        app = self._app_with_partition_members(("/dev/sda2",))
        rows = self._select(dp, app, (0, 0, 0))
        self.assertFalse(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[1][dp.COL_D_HIGHLIGHT])

    def test_unknown_partition_leaf_tints_nothing(self):
        dp = _import_disks_page()
        # /dev/sdz9 is unknown to the inventory: kind for kind, its partition
        # row does not exist, so no row is tinted — not even the parent disk.
        disks = [_disk(path="/dev/sdz", pools=["pool1"])]
        app = _make_app(disks=disks, topologies={"pool1": _mirror_topology(("/dev/sdz9",))})
        app.disks_store = FakeListStore([_disk_row("/dev/sdz", "pool1")])
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        rows = self._select(dp, app, (0, 0, 0))
        self.assertFalse(rows[0][dp.COL_D_HIGHLIGHT])

    def test_pool_wide_tint_lands_on_member_partition_rows(self):
        dp = _import_disks_page()
        app = self._app_with_partition_members(
            ("/dev/disk/by-id/ata-SSD-1234-part2", "/dev/disk/by-id/ata-HDD-5678-part1")
        )
        dp._highlight_pool_disks(app, "pool1")
        rows = app.disks_store.rows
        self.assertFalse(rows[0][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[2][dp.COL_D_HIGHLIGHT])
        self.assertTrue(rows[3][dp.COL_D_HIGHLIGHT])
        self.assertFalse(rows[4][dp.COL_D_HIGHLIGHT])


class TestDiskSelectionTopologyHighlight(unittest.TestCase):
    """Selecting an inventory disk tints its devices teal in the topology pane."""

    def _app(
        self,
        leaves=("/dev/sdb1", "/dev/sdb2", "/dev/sdc1"),
        inventory_paths=("/dev/sdb", "/dev/sdb1", "/dev/sdb2", "/dev/sdc1"),
        topologies=None,
    ):
        disks = [_disk(path=p, pools=["pool1"]) for p in inventory_paths]
        if topologies is None:
            topologies = {"pool1": _leaves_topology("pool1", leaves)}
        app = _make_app(disks=disks, topologies=topologies)
        app.disks_store = FakeListStore([_disk_row(p, "pool1") for p in inventory_paths])
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        dp = _import_disks_page()
        dp._repopulate_topology(app)
        return dp, app

    def _select_disk(self, dp, app, row):
        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (app.disks_store, [row])
        dp._on_disk_selection_changed(selection, app)

    def _leaf_rows(self, app):
        return [c["row"] for c in app.disks_topology_store.root[0]["children"][0]["children"]]

    def test_whole_disk_selection_tints_all_its_devices(self):
        dp, app = self._app()
        self._select_disk(dp, app, 0)  # /dev/sdb
        leaf_flags = [row[dp.COL_T_HIGHLIGHT] for row in self._leaf_rows(app)]
        self.assertEqual(leaf_flags, [True, True, False])
        # Pool and vdev rows are never tinted.
        self.assertFalse(app.disks_topology_store.root[0]["row"][dp.COL_T_HIGHLIGHT])
        mirror_row = app.disks_topology_store.root[0]["children"][0]["row"]
        self.assertFalse(mirror_row[dp.COL_T_HIGHLIGHT])

    def test_partition_selection_tints_only_that_device(self):
        dp, app = self._app()
        self._select_disk(dp, app, 1)  # /dev/sdb1
        leaf_flags = [row[dp.COL_T_HIGHLIGHT] for row in self._leaf_rows(app)]
        self.assertEqual(leaf_flags, [True, False, False])

    def test_disk_selection_clears_topology_selection(self):
        dp, app = self._app()
        # A topology node and an enclosure row stand selected; choosing a
        # disk row drops both — one selection per page.
        app.disks_topology_view.get_selection().paths = [(0, 0)]
        app.enclosures_view.get_selection().paths = [0]
        self._select_disk(dp, app, 0)
        topology_selection = app.disks_topology_view.get_selection()
        enclosure_selection = app.enclosures_view.get_selection()
        self.assertEqual(topology_selection.selected_paths, [])
        self.assertEqual(topology_selection.unselect_all_calls, 1)
        self.assertEqual(topology_selection.paths, [])
        self.assertEqual(enclosure_selection.unselect_all_calls, 1)
        self.assertEqual(enclosure_selection.paths, [])

    def test_clearing_disk_selection_clears_topology_highlights(self):
        dp, app = self._app()
        self._select_disk(dp, app, 0)
        self.assertTrue(any(row[dp.COL_T_HIGHLIGHT] for row in self._leaf_rows(app)))
        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (app.disks_store, [])
        dp._on_disk_selection_changed(selection, app)
        self.assertFalse(any(row[dp.COL_T_HIGHLIGHT] for row in self._leaf_rows(app)))

    def test_pool_switch_reapplies_tint_for_selected_disk(self):
        topologies = {
            "pool1": _leaves_topology("pool1", ("/dev/sdb1",)),
            "pool2": _leaves_topology("pool2", ("/dev/sdb2",)),
        }
        dp, app = self._app(
            inventory_paths=("/dev/sdb",),
            topologies=topologies,
        )
        self._select_disk(dp, app, 0)  # /dev/sdb
        leaf = app.disks_topology_store.root[0]["children"][0]["children"][0]["row"]
        self.assertTrue(leaf[dp.COL_T_HIGHLIGHT])

        app._disks_pool_selector.get_active_text.return_value = "pool2"
        dp._repopulate_topology(app)

        # The store now holds both pools; the whole-disk selection tints its
        # partition leaves in every pool.
        pool1_leaf = app.disks_topology_store.root[0]["children"][0]["children"][0]["row"]
        pool2_leaf = app.disks_topology_store.root[1]["children"][0]["children"][0]["row"]
        self.assertEqual(pool1_leaf[dp.COL_T_NAME], "/dev/sdb1")
        self.assertTrue(pool1_leaf[dp.COL_T_HIGHLIGHT])
        self.assertEqual(pool2_leaf[dp.COL_T_NAME], "/dev/sdb2")
        self.assertTrue(pool2_leaf[dp.COL_T_HIGHLIGHT])

    def test_topology_cell_highlight_func_sets_foreground(self):
        dp = _import_disks_page()
        renderer = MagicMock()
        model = MagicMock()
        tree_iter = MagicMock()

        model.get_value.return_value = True
        dp._topology_cell_highlight_func(MagicMock(), renderer, model, tree_iter)
        renderer.set_property.assert_called_with("foreground", dp.POOL_MEMBER_HIGHLIGHT_FG)

        renderer.reset_mock()
        model.get_value.return_value = False
        dp._topology_cell_highlight_func(MagicMock(), renderer, model, tree_iter)
        renderer.set_property.assert_called_with("foreground", None)


class TestAllPoolsTopology(unittest.TestCase):
    """The topology pane shows every pool; expansion follows relevance."""

    def test_repopulate_lists_all_pools_as_top_level_rows(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[],
            topologies={"beta": _topology("beta"), "alpha": _topology("alpha")},
        )

        dp._repopulate_topology(app)

        names = [node["row"][dp.COL_T_NAME] for node in app.disks_topology_store.root]
        types = [node["row"][dp.COL_T_TYPE] for node in app.disks_topology_store.root]
        self.assertEqual(names, ["alpha", "beta"])  # sorted, like the selector
        self.assertEqual(types, ["pool", "pool"])

    def test_repopulate_collapses_pools_without_selection_or_highlight(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[_disk(path="/dev/sda", pools=["alpha"])],
            topologies={"alpha": _topology("alpha"), "beta": _topology("beta")},
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sda", "alpha")])

        dp._repopulate_topology(app)

        self.assertEqual(app.disks_topology_view.expanded, [])
        self.assertEqual(app.disks_topology_view.collapsed, [(0,), (1,)])

    def test_member_disk_selection_expands_its_pool(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[
                _disk(path="/dev/sda", pools=["pool1"]),
                _disk(path="/dev/sdb", pools=["pool2"]),
            ],
            topologies={
                "pool1": _leaves_topology("pool1", ("/dev/sda",)),
                "pool2": _leaves_topology("pool2", ("/dev/sdb",)),
            },
        )
        app.disks_store = FakeListStore(
            [_disk_row("/dev/sda", "pool1"), _disk_row("/dev/sdb", "pool2")]
        )
        _selector_with_model(app, ["pool1", "pool2"])
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        app._disks_pool_selector.get_active.return_value = 0
        dp._repopulate_topology(app)
        view = app.disks_topology_view
        view.expanded.clear()
        view.collapsed.clear()

        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (app.disks_store, [1])
        dp._on_disk_selection_changed(selection, app)

        app._disks_pool_selector.set_active.assert_called_with(1)
        # pool2 holds the tinted device and becomes the active pool; pool1
        # has neither, so it collapses.
        self.assertIn(((1,), True), view.expanded)
        self.assertIn((0,), view.collapsed)

    def test_nonmember_disk_selection_clears_topology(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[
                _disk(path="/dev/sda", pools=["pool1"]),
                _disk(path="/dev/sdd", pools=[]),
            ],
            topologies={"pool1": _leaves_topology("pool1", ("/dev/sda",))},
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sda", "pool1"), _disk_row("/dev/sdd")])
        _selector_with_model(app, ["pool1"])
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        app._disks_pool_selector.get_active.return_value = 0
        dp._repopulate_topology(app)

        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (app.disks_store, [1])
        dp._on_disk_selection_changed(selection, app)

        leaf = app.disks_topology_store.root[0]["children"][0]["children"][0]["row"]
        self.assertFalse(leaf[dp.COL_T_HIGHLIGHT])
        app._disks_pool_selector.set_active.assert_called_with(-1)
        # No tint, selection, or active pool remains: every pool collapses.
        self.assertEqual(app.disks_topology_view.collapsed, [(0,)])
        # The GTK "changed" signal (simulated here) drops the pool-wide
        # inventory tint that the cleared selector used to drive.
        dp._on_pool_selector_changed(app._disks_pool_selector, app)
        self.assertFalse(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])

    def test_selector_change_highlights_and_expands_member_disks(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[
                _disk(path="/dev/sda", pools=["pool1"]),
                _disk(path="/dev/sdb", pools=["pool2"]),
            ],
            topologies={
                "pool1": _leaves_topology("pool1", ("/dev/sda",)),
                "pool2": _leaves_topology("pool2", ("/dev/sdb",)),
            },
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sda"), _disk_row("/dev/sdb")])
        dp._repopulate_topology(app)
        view = app.disks_topology_view
        view.expanded.clear()
        view.collapsed.clear()
        app._disks_pool_selector.get_active_text.return_value = "pool2"

        dp._on_pool_selector_changed(app._disks_pool_selector, app)

        self.assertTrue(app.disks_store.rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])
        self.assertEqual(view.expanded, [((1,), True)])
        self.assertEqual(view.collapsed, [(0,)])

    def test_topology_selection_sets_selector_to_containing_pool(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[_disk(path="/dev/sdb", pools=["pool2"])],
            topologies={
                "pool1": _leaves_topology("pool1", ("/dev/sda",)),
                "pool2": _leaves_topology("pool2", ("/dev/sdb",)),
            },
        )
        app.disks_store = FakeListStore([_disk_row("/dev/sdb", "pool2")])
        _selector_with_model(app, ["pool1", "pool2"])
        dp._repopulate_topology(app)

        selection = app.disks_topology_view.get_selection()
        selection.paths = [(1, 0, 0)]  # /dev/sdb leaf inside pool2
        dp._on_topology_selection_changed(selection, app)

        app._disks_pool_selector.set_active.assert_called_with(1)
        self.assertTrue(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])
        self.assertIn(((1,), True), app.disks_topology_view.expanded)

    def test_refresh_preserves_deliberately_cleared_selector(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[],
            topologies={"pool1": _topology("pool1")},
        )
        # The selector offered pool1 but was deliberately cleared (active
        # -1) by selecting a disk outside every pool.
        app._disks_pool_selector.get_model.return_value = [["pool1"]]

        dp.refresh_disks_page(app)

        app._disks_pool_selector.set_active.assert_not_called()

    def test_refresh_defaults_to_first_pool_on_initial_build(self):
        dp = _import_disks_page()
        app = _make_app(
            disks=[],
            topologies={"pool1": _topology("pool1")},
        )

        dp.refresh_disks_page(app)

        app._disks_pool_selector.set_active.assert_called_with(0)


class TestTopologyNodeMatchesDisk(unittest.TestCase):
    """_topology_node_matches_disk() inventory-to-topology path matching."""

    def test_exact_match(self):
        dp = _import_disks_page()
        self.assertTrue(dp._topology_node_matches_disk("/dev/sda", "/dev/sda"))

    def test_partition_leaf_matches_whole_disk(self):
        dp = _import_disks_page()
        self.assertTrue(dp._topology_node_matches_disk("/dev/sda1", "/dev/sda"))

    def test_nvme_partition_leaf_matches_whole_disk(self):
        dp = _import_disks_page()
        self.assertTrue(dp._topology_node_matches_disk("/dev/nvme0n1p1", "/dev/nvme0n1"))

    def test_basename_match(self):
        dp = _import_disks_page()
        self.assertTrue(dp._topology_node_matches_disk("/dev/disk/by-id/sda", "/dev/sda"))

    def test_unrelated_disk_does_not_match(self):
        dp = _import_disks_page()
        self.assertFalse(dp._topology_node_matches_disk("/dev/sdc1", "/dev/sdb"))

    def test_similar_name_does_not_match(self):
        dp = _import_disks_page()
        self.assertFalse(dp._topology_node_matches_disk("/dev/sdaa", "/dev/sda"))

    def test_non_device_node_never_matches(self):
        dp = _import_disks_page()
        self.assertFalse(dp._topology_node_matches_disk("mirror-0", "/dev/sda"))
        self.assertFalse(dp._topology_node_matches_disk("pool1", "/dev/sda"))


def _leaves_topology(pool_name, leaves):
    """Build a topology with a single mirror vdev holding one disk leaf per name."""
    return _topology(
        pool_name,
        children=[
            TopologyNode(
                name="mirror-0",
                vdev_type="mirror",
                state="ONLINE",
                read=0,
                write=0,
                cksum=0,
                ashift=None,
                children=[
                    TopologyNode(
                        name=name,
                        vdev_type="disk",
                        state="ONLINE",
                        read=0,
                        write=0,
                        cksum=0,
                        ashift=None,
                        children=[],
                    )
                    for name in leaves
                ],
            )
        ],
    )


class TestPathMatchesAnyDevice(unittest.TestCase):
    """_path_matches_any_device() topology-to-inventory path matching."""

    def test_exact_match(self):
        dp = _import_disks_page()
        self.assertTrue(dp._path_matches_any_device("/dev/sda", {"/dev/sda"}))

    def test_basename_match(self):
        dp = _import_disks_page()
        self.assertTrue(dp._path_matches_any_device("/dev/sda", {"/other/dir/sda"}))

    def test_whole_disk_does_not_match_partition_leaf(self):
        dp = _import_disks_page()
        # Kind for kind: a disk row never matches a partition device.
        self.assertFalse(dp._path_matches_any_device("/dev/sda", {"/dev/sda1"}))

    def test_nvme_whole_disk_does_not_match_partition_leaf(self):
        dp = _import_disks_page()
        self.assertFalse(dp._path_matches_any_device("/dev/nvme0n1", {"/dev/nvme0n1p1"}))

    def test_partition_row_does_not_match_whole_disk_device(self):
        dp = _import_disks_page()
        # Kind for kind, in the other direction too.
        self.assertFalse(dp._path_matches_any_device("/dev/sda1", {"/dev/sda"}))

    def test_unrelated_disk_does_not_match(self):
        dp = _import_disks_page()
        self.assertFalse(dp._path_matches_any_device("/dev/sdb", {"/dev/sda1"}))

    def test_similar_name_does_not_match(self):
        dp = _import_disks_page()
        self.assertFalse(dp._path_matches_any_device("/dev/sda", {"/dev/sdaa"}))

    def test_realpath_match_via_symlink(self):
        import tempfile

        dp = _import_disks_page()
        with tempfile.TemporaryDirectory() as tmp:
            link = os.path.join(tmp, "ata-TEST")
            os.symlink("/dev/null", link)
            self.assertTrue(dp._path_matches_any_device(link, {"/dev/null"}))
            self.assertTrue(dp._path_matches_any_device("/dev/null", {link}))


def _enclosure(**kwargs):
    """Build an EnclosureInfo with sensible defaults."""
    defaults = {
        "id": "deadbeef01",
        "kind": "usb",
        "location": "usb2/2-2",
        "members": ["sdb", "sdc"],
        "pools": ["tank"],
    }
    defaults.update(kwargs)
    return EnclosureInfo(**defaults)


class TestUpdateButtonSensitivity(unittest.TestCase):
    """update_disks_button_sensitivity() respects the selection count."""

    def test_update_button_sensitivity_enables_smart_details_only_for_single_selection(self):
        dp = _import_disks_page()
        app = _make_app()
        btn = MagicMock()
        app._disks_smart_details_btn = btn
        selection = app.disks_view.get_selection.return_value

        for count, expected in [(0, False), (1, True), (2, False)]:
            paths = [MagicMock() for _ in range(count)]
            selection.get_selected_rows.return_value = (app.disks_store, paths)
            dp.update_disks_button_sensitivity(app)
            btn.set_sensitive.assert_called_with(expected)
            btn.reset_mock()

    def test_selected_disk_is_wipeable_refuses_disk_hosting_pool_partition(self):
        """A partitioned disk row with a blank Pools cell is still not wipeable.

        The disk row carries no pool name (partitions name their own pools),
        so the wipe fence cannot lean on the store cell: the same-disk
        sibling scan in wipe_block_reason must refuse the wipe.
        """
        dp = _import_disks_page()
        whole = _disk(path="/dev/sdb", name="sdb", by_id="ata-SSD-1234")
        partition = _disk(
            path="/dev/sdb2",
            name="sdb2",
            disk_type="part",
            parent_path="/dev/sdb",
            by_id="ata-SSD-1234-part2",
            pools=["tank"],
        )
        app = _make_app(disks=[whole, partition])
        # Store rows mirror the new display shape: disk row blank, partition
        # row names its pool.
        app.disks_store = FakeListStore(
            [
                _disk_row("/dev/sdb", pools=""),
                _disk_row("/dev/sdb2", pools="tank"),
            ]
        )
        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (app.disks_store, [0])

        self.assertFalse(dp._selected_disk_is_wipeable(app))

    def test_selected_disk_is_wipeable_allows_partitioned_disk_in_no_pool(self):
        """A partitioned disk whose partitions belong to no pool stays wipeable."""
        dp = _import_disks_page()
        whole = _disk(path="/dev/sdb", name="sdb", by_id="ata-SSD-1234")
        partition = _disk(
            path="/dev/sdb2",
            name="sdb2",
            disk_type="part",
            parent_path="/dev/sdb",
            by_id="ata-SSD-1234-part2",
            pools=[],
        )
        app = _make_app(disks=[whole, partition])
        app.disks_store = FakeListStore(
            [
                _disk_row("/dev/sdb", pools=""),
                _disk_row("/dev/sdb2", pools=""),
            ]
        )
        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (app.disks_store, [0])

        self.assertTrue(dp._selected_disk_is_wipeable(app))


class TestSelectionKindButtonGating(unittest.TestCase):
    """Create Pool and SMART Details follow what the selected row is."""

    _MEMBER_TOOLTIP = "The selected device already belongs to a pool"
    _PARTITION_TOOLTIP = "SMART data never pertains to a partition — select the physical disk"
    _NO_SELECTION_TOOLTIP = "Select a single disk to view SMART details"

    def _make(self, rows, selected=None):
        dp = _import_disks_page()
        app = _make_app()
        app.disks_store = FakeListStore(rows)
        selection = app.disks_view.get_selection.return_value
        paths = [] if selected is None else [selected]
        selection.get_selected_rows.return_value = (app.disks_store, paths)
        return dp, app

    def _create_btn(self, app):
        btn = MagicMock()
        btn._action_tooltip = "static create tooltip"
        app._disks_create_pool_btn = btn
        return btn

    def _smart_btn(self, app):
        btn = MagicMock()
        btn._action_tooltip = "static smart tooltip"
        app._disks_smart_details_btn = btn
        return btn

    def test_create_pool_disabled_for_member_row(self):
        dp, app = self._make([_disk_row("/dev/sdb2", pools="tank", disk_type="part")], selected=0)
        btn = self._create_btn(app)
        dp.update_disks_button_sensitivity(app)
        btn.set_sensitive.assert_called_with(False)
        btn.set_tooltip_text.assert_called_with(self._MEMBER_TOOLTIP)

    def test_create_pool_enabled_for_free_disk_row(self):
        dp, app = self._make([_disk_row("/dev/sda", pools="", disk_type="SSD")], selected=0)
        btn = self._create_btn(app)
        dp.update_disks_button_sensitivity(app)
        btn.set_sensitive.assert_called_with(True)
        btn.set_tooltip_text.assert_called_with("static create tooltip")

    def test_create_pool_enabled_without_selection(self):
        """The wizard keeps its cold start: no selection leaves the button on."""
        dp, app = self._make([_disk_row("/dev/sda", pools="", disk_type="SSD")], selected=None)
        btn = self._create_btn(app)
        dp.update_disks_button_sensitivity(app)
        btn.set_sensitive.assert_called_with(True)
        btn.set_tooltip_text.assert_called_with("static create tooltip")

    def test_create_pool_enabled_for_partition_in_no_pool(self):
        """SSD partitions are wizard candidates, so only membership refuses."""
        dp, app = self._make([_disk_row("/dev/sdb2", pools="", disk_type="part")], selected=0)
        btn = self._create_btn(app)
        dp.update_disks_button_sensitivity(app)
        btn.set_sensitive.assert_called_with(True)
        btn.set_tooltip_text.assert_called_with("static create tooltip")

    def test_smart_details_disabled_for_partition_row(self):
        dp, app = self._make(
            [_disk_row("/dev/nvme0n1p2", pools="tank", disk_type="part")], selected=0
        )
        btn = self._smart_btn(app)
        dp.update_disks_button_sensitivity(app)
        btn.set_sensitive.assert_called_with(False)
        btn.set_tooltip_text.assert_called_with(self._PARTITION_TOOLTIP)

    def test_smart_details_enabled_for_physical_row(self):
        dp, app = self._make([_disk_row("/dev/sda", pools="", disk_type="SSD")], selected=0)
        btn = self._smart_btn(app)
        dp.update_disks_button_sensitivity(app)
        btn.set_sensitive.assert_called_with(True)
        btn.set_tooltip_text.assert_called_with("static smart tooltip")

    def test_smart_details_disabled_without_selection(self):
        dp, app = self._make([_disk_row("/dev/sda", pools="", disk_type="SSD")], selected=None)
        btn = self._smart_btn(app)
        dp.update_disks_button_sensitivity(app)
        btn.set_sensitive.assert_called_with(False)
        btn.set_tooltip_text.assert_called_with(self._NO_SELECTION_TOOLTIP)

    def test_pool_selector_change_re_gates_growth_buttons(self):
        """A hand-picked pool re-enables the family; a cleared one greys it out."""
        dp = _import_disks_page()
        app = _make_app()
        btn = MagicMock()
        btn._action_tooltip = "static growth tooltip"
        app._disks_attach_btn = btn

        app._disks_pool_selector.get_active_text.return_value = ""
        dp._on_pool_selector_changed(app._disks_pool_selector, app)
        btn.set_sensitive.assert_called_with(False)
        btn.set_tooltip_text.assert_called_with("Select a pool to grow")

        app._disks_pool_selector.get_active_text.return_value = "tank"
        dp._on_pool_selector_changed(app._disks_pool_selector, app)
        btn.set_sensitive.assert_called_with(True)
        btn.set_tooltip_text.assert_called_with("static growth tooltip")


class TestWipeSafetyManagedScope(unittest.TestCase):
    """The wipe fence holds even when the Pools cell is filtered empty."""

    def test_unregistered_pool_membership_still_blocks_wipe(self):
        dp = _import_disks_page()
        disk = _disk(path="/dev/sda", pools=["bootpool"])
        app = _make_app(disks=[disk], topologies={"bootpool": _topology("bootpool")})
        # Only "tank" is registered: bootpool is online but unregistered, so
        # managed-pool display scope hides its name …
        app.config = {"pools": [{"name": "tank", "offsite_candidate": False}]}

        dp.refresh_disks_page(app)

        # … the Pools cell reads empty …
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_POOLS], "")
        # … but wiping is still refused: the decisive check reads FULL pool
        # membership from the inventory, never the filtered display.
        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (app.disks_store, [0])
        self.assertFalse(dp._selected_disk_is_wipeable(app))

    def test_registered_pool_membership_blocks_wipe_via_cell(self):
        dp = _import_disks_page()
        disk = _disk(path="/dev/sda", pools=["tank"])
        app = _make_app(disks=[disk], topologies={"tank": _topology("tank")})

        dp.refresh_disks_page(app)

        self.assertEqual(app.disks_store.rows[0][dp.COL_D_POOLS], "tank")
        selection = app.disks_view.get_selection.return_value
        selection.get_selected_rows.return_value = (app.disks_store, [0])
        self.assertFalse(dp._selected_disk_is_wipeable(app))


class TestEnclosureCacheAttach(unittest.TestCase):
    """DiskInventoryCache._load attaches enclosure membership to disks."""

    def _cache(self, enclosures=None, discover_raises=False):
        dp = _import_disks_page()
        disks = [
            _disk(path="/dev/sda", name="sda"),
            _disk(path="/dev/sdb", name="sdb"),
            _disk(
                path="/dev/sdb1",
                name="sdb1",
                disk_type="part",
                parent_path="/dev/sdb",
            ),
        ]
        disk_repo = MagicMock()
        disk_repo.disk_inventory.return_value = MagicMock(disks=disks, by_path={})
        zfs_repo = MagicMock()
        zfs_repo.list_pools_full.return_value = []

        enclosure_inventory = MagicMock()
        if discover_raises:
            enclosure_inventory.discover.side_effect = RuntimeError("scan blew up")
        else:
            enclosure_inventory.discover.return_value = enclosures or []
        cache = dp.DiskInventoryCache(disk_repo, zfs_repo, enclosure_inventory)
        return dp, cache, enclosure_inventory

    def test_attach_whole_disk_and_partition(self):
        enclosure = _enclosure()
        _dp, cache, _inv = self._cache(enclosures=[enclosure])
        data = cache._load()

        by_path = {disk.path: disk for disk in data.disks}
        self.assertEqual(by_path["/dev/sda"].enclosure_id, "")
        self.assertEqual(by_path["/dev/sdb"].enclosure_id, enclosure.id)
        self.assertEqual(by_path["/dev/sdb1"].enclosure_id, enclosure.id)
        self.assertEqual(data.enclosures, [enclosure])

    def test_discovery_failure_fails_open(self):
        _dp, cache, _inv = self._cache(discover_raises=True)
        data = cache._load()

        self.assertEqual(data.enclosures, [])
        self.assertTrue(all(disk.enclosure_id == "" for disk in data.disks))

    def test_without_enclosure_inventory_no_discovery(self):
        dp = _import_disks_page()
        disk_repo = MagicMock()
        disk_repo.disk_inventory.return_value = MagicMock(disks=[_disk()], by_path={})
        zfs_repo = MagicMock()
        zfs_repo.list_pools_full.return_value = []

        cache = dp.DiskInventoryCache(disk_repo, zfs_repo)
        data = cache._load()

        self.assertEqual(data.enclosures, [])
        self.assertEqual(data.disks[0].enclosure_id, "")


class TestEnclosuresSection(unittest.TestCase):
    """refresh_disks_page populates the Enclosure column and section rows."""

    def test_enclosure_column_shows_config_name(self):
        dp = _import_disks_page()
        enclosure = _enclosure()
        disks = [
            _disk(path="/dev/sda"),
            _disk(path="/dev/sdb", enclosure_id=enclosure.id),
        ]
        app = _make_app(disks=disks, enclosures=[enclosure])
        app.config = {
            "pools": [{"name": "tank", "offsite_candidate": False}],
            "enclosures": {enclosure.id: {"name": "fivebays", "max_rate": "100m"}},
        }

        dp.refresh_disks_page(app)

        rows = {row[dp.COL_D_NAME]: row for row in app.disks_store.rows}
        self.assertEqual(rows["/dev/sda"][dp.COL_D_ENCLOSURE], "")
        self.assertEqual(rows["/dev/sdb"][dp.COL_D_ENCLOSURE], "fivebays")

    def test_enclosure_column_falls_back_to_kind_and_location(self):
        dp = _import_disks_page()
        enclosure = _enclosure()
        disks = [_disk(path="/dev/sdb", enclosure_id=enclosure.id)]
        app = _make_app(disks=disks, enclosures=[enclosure])
        app.config = {}

        dp.refresh_disks_page(app)

        self.assertEqual(app.disks_store.rows[0][dp.COL_D_ENCLOSURE], "usb usb2/2-2")

    def test_section_rows_join_discovery_with_config(self):
        dp = _import_disks_page()
        usb = _enclosure()
        esata = _enclosure(
            id="cafe123456",
            kind="esata",
            location="0000:03:00.0",
            members=["sdd"],
            pools=[],
        )
        app = _make_app(enclosures=[usb, esata], topologies={"tank": _topology("tank")})
        app.config = {
            "pools": [{"name": "tank", "offsite_candidate": False}],
            "enclosures": {usb.id: {"name": "fivebays", "max_rate": "100m"}},
        }

        dp.refresh_disks_page(app)

        self.assertEqual(
            app.enclosures_store.rows,
            [
                [usb.id, "fivebays", "usb usb2/2-2", "2", "tank", "100m"],
                [esata.id, "esata 0000:03:00.0", "esata 0000:03:00.0", "1", "", "unlimited"],
            ],
        )

    def test_section_selection_survives_refresh(self):
        dp = _import_disks_page()
        usb = _enclosure()
        esata = _enclosure(id="cafe123456", kind="esata", location="0000:03:00.0", members=["sdd"])
        app = _make_app(enclosures=[usb, esata])
        app.config = {}

        dp.refresh_disks_page(app)
        app.enclosures_view._selection.paths = [1]
        dp.refresh_disks_page(app)

        self.assertIn(1, app.enclosures_view._selection.selected_paths)

    def test_section_empty_when_no_enclosures(self):
        dp = _import_disks_page()
        app = _make_app(disks=[_disk()], enclosures=[])
        app.config = {}

        dp.refresh_disks_page(app)

        self.assertEqual(app.enclosures_store.rows, [])
        self.assertEqual(app.disks_store.rows[0][dp.COL_D_ENCLOSURE], "")

    def test_refresh_survives_unconfigured_enclosure_selection(self):
        """A view whose selection answers a non-(model, paths) tuple refreshes
        without raising — the same guard the topology pane uses, so embedded
        harnesses without an enclosures view keep working."""
        dp = _import_disks_page()
        app = _make_app(enclosures=[_enclosure()])
        app.config = {}
        app.enclosures_view = MagicMock()

        dp.refresh_disks_page(app)

        self.assertEqual(len(app.enclosures_store.rows), 1)


class TestEnclosureSelection(unittest.TestCase):
    """Selecting an enclosure tints its disks across the other panes."""

    def _app(self, enclosure, disks, topologies, disk_rows):
        app = _make_app(disks=disks, topologies=topologies, enclosures=[enclosure])
        app.disks_store = FakeListStore(disk_rows)
        # The Enclosures pane holds the row the handler reads its id from.
        app.enclosures_store.append([enclosure.id, "", "", "", "", ""])
        app._disks_pool_selector.get_active_text.return_value = "tank"
        dp = _import_disks_page()
        dp._repopulate_topology(app)
        return dp, app

    def _select_enclosure(self, dp, app):
        selection = app.enclosures_view.get_selection()
        selection.paths = [0]
        dp._on_enclosure_selection_changed(selection, app)
        return selection

    def test_enclosure_selection_clears_disk_and_topology_selections(self):
        enclosure = _enclosure(members=["sdb"], pools=["tank"])
        disks = [_disk(path="/dev/sdb", enclosure_id=enclosure.id)]
        dp, app = self._app(
            enclosure,
            disks,
            {"tank": _leaves_topology("tank", ("/dev/sdb",))},
            [_disk_row("/dev/sdb")],
        )
        disk_selection = FakeTreeSelection(app.disks_store, paths=[0])
        app.disks_view.get_selection.return_value = disk_selection
        app.disks_topology_view.get_selection().paths = [(0, 0, 0)]

        self._select_enclosure(dp, app)

        self.assertEqual(disk_selection.unselect_all_calls, 1)
        self.assertEqual(disk_selection.paths, [])
        topology_selection = app.disks_topology_view.get_selection()
        self.assertEqual(topology_selection.unselect_all_calls, 1)
        self.assertEqual(topology_selection.paths, [])

    def test_enclosure_selection_tints_member_disks_not_partitions(self):
        enclosure = _enclosure(members=["sdb"], pools=["tank"])
        disks = [
            _disk(path="/dev/sda"),
            _disk(path="/dev/sdb", enclosure_id=enclosure.id),
            _disk(path="/dev/sdb1", parent_path="/dev/sdb", enclosure_id=enclosure.id),
        ]
        dp, app = self._app(
            enclosure,
            disks,
            {"tank": _leaves_topology("tank", ("/dev/sdb",))},
            [_disk_row("/dev/sda"), _disk_row("/dev/sdb"), _disk_row("/dev/sdb1")],
        )

        self._select_enclosure(dp, app)

        self.assertFalse(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])
        self.assertTrue(app.disks_store.rows[1][dp.COL_D_HIGHLIGHT])
        self.assertFalse(app.disks_store.rows[2][dp.COL_D_HIGHLIGHT])

    def test_enclosure_selection_tints_devices_and_expands_every_holding_pool(self):
        enclosure = _enclosure(members=["sdb"], pools=["alpha", "beta"])
        disks = [
            _disk(path="/dev/sda", pools=["alpha"]),
            _disk(path="/dev/sdb", pools=["alpha", "beta"], enclosure_id=enclosure.id),
        ]
        dp, app = self._app(
            enclosure,
            disks,
            {
                "alpha": _leaves_topology("alpha", ("/dev/sda", "/dev/sdb")),
                "beta": _leaves_topology("beta", ("/dev/sdb",)),
            },
            [_disk_row("/dev/sda", "alpha"), _disk_row("/dev/sdb", "alpha, beta")],
        )
        view = app.disks_topology_view
        view.expanded.clear()
        view.collapsed.clear()

        self._select_enclosure(dp, app)

        alpha_leaves = [c["row"] for c in view.store.root[0]["children"][0]["children"]]
        beta_leaves = [c["row"] for c in view.store.root[1]["children"][0]["children"]]
        self.assertEqual([r[dp.COL_T_HIGHLIGHT] for r in alpha_leaves], [False, True])
        self.assertEqual([r[dp.COL_T_HIGHLIGHT] for r in beta_leaves], [True])
        # Both holding pools expand fully, so every tinted row stays visible.
        self.assertIn(((0,), True), view.expanded)
        self.assertIn(((1,), True), view.expanded)

    def test_empty_enclosure_selection_restores_pool_baseline(self):
        enclosure = _enclosure(members=["sdb"], pools=["tank"])
        disks = [
            _disk(path="/dev/sda", pools=["tank"]),
            _disk(path="/dev/sdb", enclosure_id=enclosure.id),
        ]
        dp, app = self._app(
            enclosure,
            disks,
            {"tank": _leaves_topology("tank", ("/dev/sda",))},
            [_disk_row("/dev/sda", "tank"), _disk_row("/dev/sdb")],
        )
        self._select_enclosure(dp, app)
        self.assertTrue(app.disks_store.rows[1][dp.COL_D_HIGHLIGHT])

        selection = app.enclosures_view.get_selection()
        selection.paths = []
        dp._on_enclosure_selection_changed(selection, app)

        self.assertTrue(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])
        self.assertFalse(app.disks_store.rows[1][dp.COL_D_HIGHLIGHT])
        leaf = app.disks_topology_store.root[0]["children"][0]["children"][0]["row"]
        self.assertFalse(leaf[dp.COL_T_HIGHLIGHT])

    def test_sync_guard_suppresses_enclosure_handler(self):
        enclosure = _enclosure(members=["sdb"], pools=["tank"])
        disks = [_disk(path="/dev/sdb", enclosure_id=enclosure.id)]
        dp, app = self._app(
            enclosure,
            disks,
            {"tank": _leaves_topology("tank", ("/dev/sdb",))},
            [_disk_row("/dev/sdb")],
        )
        app._disks_syncing_selection = True

        self._select_enclosure(dp, app)

        app.disks_view.get_selection.return_value.unselect_all.assert_not_called()
        self.assertEqual(app.disks_topology_view.get_selection().unselect_all_calls, 0)
        self.assertFalse(app.disks_store.rows[0][dp.COL_D_HIGHLIGHT])

    def test_enclosure_selection_leaves_pool_selector_alone(self):
        enclosure = _enclosure(members=["sdb"], pools=["tank"])
        disks = [_disk(path="/dev/sdb", enclosure_id=enclosure.id)]
        dp, app = self._app(
            enclosure,
            disks,
            {"tank": _leaves_topology("tank", ("/dev/sdb",))},
            [_disk_row("/dev/sdb")],
        )

        self._select_enclosure(dp, app)

        app._disks_pool_selector.set_active.assert_not_called()
        self.assertEqual(app._disks_pool_selector.get_active_text.return_value, "tank")

    def test_enclosure_tints_reapplied_after_refresh_restore(self):
        """A background refresh rebuilds every store; the restored enclosure
        selection (GTK fires "changed" on the restore) re-applies its tints
        on the rebuilt rows."""
        enclosure = _enclosure(members=["sdb"], pools=["tank"])
        disks = [_disk(path="/dev/sdb", enclosure_id=enclosure.id)]
        app = _make_app(
            disks=disks,
            enclosures=[enclosure],
            topologies={"tank": _leaves_topology("tank", ("/dev/sdb",))},
        )
        app.config = {"pools": [{"name": "tank", "offsite_candidate": False}]}
        dp = _import_disks_page()
        # A populated pane stands selected, as real GTK guarantees.
        app.enclosures_store.append([enclosure.id, "", "", "", "", ""])
        app.enclosures_view.get_selection().paths = [0]

        dp.refresh_disks_page(app)

        # The restore selected the row again; the handler runs against the
        # rebuilt stores and the tint lands on the fresh /dev/sdb row.
        selection = app.enclosures_view.get_selection()
        self.assertIn(0, selection.selected_paths)
        selection.paths = [0]
        dp._on_enclosure_selection_changed(selection, app)
        rows = {row[dp.COL_D_NAME]: row for row in app.disks_store.rows}
        self.assertTrue(rows["/dev/sdb"][dp.COL_D_HIGHLIGHT])
        leaf = app.disks_topology_store.root[0]["children"][0]["children"][0]["row"]
        self.assertTrue(leaf[dp.COL_T_HIGHLIGHT])

    def test_empty_disk_path_set_clears_topology_highlights(self):
        dp = _import_disks_page()
        app = _make_app(topologies={"tank": _leaves_topology("tank", ("/dev/sda",))})
        dp._repopulate_topology(app)
        app.disks_topology_store.root[0]["children"][0]["children"][0]["row"][
            dp.COL_T_HIGHLIGHT
        ] = True

        dp._highlight_topology_nodes_for_disks(app, set())

        leaf = app.disks_topology_store.root[0]["children"][0]["children"][0]["row"]
        self.assertFalse(leaf[dp.COL_T_HIGHLIGHT])


class TestEnclosureRateProblem(unittest.TestCase):
    """_enclosure_rate_problem() accepts the pacer grammar, refuses the rest."""

    def test_blank_and_valid_rates_pass(self):
        dp = _import_disks_page()
        # "100" pins the bare-digits meaning: 100 bytes/s.
        for text in ("", "100", "100m", "64KiB", "1G", "512kib"):
            self.assertIsNone(dp._enclosure_rate_problem(text), text)

    def test_invalid_rates_refuse(self):
        dp = _import_disks_page()
        for text in ("abc", "10x", "m100", "-5m"):
            problem = dp._enclosure_rate_problem(text)
            self.assertIsNotNone(problem, text)
            self.assertIn("invalid max I/O rate", problem)
            self.assertIn(text, problem)

    def test_zero_rates_refuse_with_zero_message(self):
        dp = _import_disks_page()
        # Zero matches the grammar shape but cannot be paced; it gets its
        # own refusal line, not the generic invalid-grammar one.
        for text in ("0", "00", "0k", "0KiB"):
            problem = dp._enclosure_rate_problem(text)
            self.assertIsNotNone(problem, text)
            self.assertIn("is zero", problem)
            self.assertIn(text, problem)


class TestEnclosureRateDialog(unittest.TestCase):
    """_show_enclosure_rate_dialog() save/cancel/validation loop."""

    def _run_dialog(self, dp, run_responses, name_texts, rate_texts):
        dialog = MagicMock()
        dialog.run.side_effect = run_responses
        entries = []

        def fake_entry(*_args, **_kwargs):
            entry = MagicMock()
            is_name = not entries
            entry.get_text.side_effect = name_texts if is_name else rate_texts
            entries.append(entry)
            return entry

        labels = []

        def fake_label(label=""):
            widget = MagicMock()
            widget.created_text = label
            labels.append(widget)
            return widget

        app = MagicMock()
        with (
            patch.object(dp, "create_dialog", return_value=dialog),
            patch.object(dp.Gtk, "Entry", side_effect=fake_entry),
            patch.object(dp.Gtk, "Label", side_effect=fake_label),
        ):
            result = dp._show_enclosure_rate_dialog(app, _enclosure(), {"name": "", "max_rate": ""})
        return result, dialog, labels

    def test_save_returns_name_and_rate(self):
        dp = _import_disks_page()
        result, dialog, _labels = self._run_dialog(
            dp, [dp.Gtk.ResponseType.OK], ["fivebays"], ["100m"]
        )
        self.assertEqual(result, ("fivebays", "100m"))
        dialog.destroy.assert_called_once()

    def test_invalid_rate_keeps_dialog_open_then_saves(self):
        dp = _import_disks_page()
        # Both entries are read once per Save attempt, so each needs a value
        # per dialog run: the first Save is refused, the second succeeds.
        result, dialog, labels = self._run_dialog(
            dp, [dp.Gtk.ResponseType.OK, dp.Gtk.ResponseType.OK], ["", ""], ["10x", "64KiB"]
        )
        self.assertEqual(result, ("", "64KiB"))
        self.assertEqual(dialog.run.call_count, 2)
        self.assertTrue(
            any(
                "invalid max I/O rate '10x'" in str(call.args)
                for label in labels
                for call in label.set_text.call_args_list
            )
        )
        dialog.destroy.assert_called_once()

    def test_zero_rate_keeps_dialog_open_then_saves(self):
        dp = _import_disks_page()
        # Zero matches the grammar but cannot be paced; it is refused with
        # the zero-specific line until a positive rate is entered.
        result, dialog, labels = self._run_dialog(
            dp, [dp.Gtk.ResponseType.OK, dp.Gtk.ResponseType.OK], ["", ""], ["0", "100m"]
        )
        self.assertEqual(result, ("", "100m"))
        self.assertEqual(dialog.run.call_count, 2)
        self.assertTrue(
            any(
                "max I/O rate '0' is zero" in str(call.args)
                for label in labels
                for call in label.set_text.call_args_list
            )
        )
        dialog.destroy.assert_called_once()

    def test_dialog_shows_rate_syntax(self):
        dp = _import_disks_page()
        # The syntax label must spell out both scales the grammar accepts:
        # bare digits are bytes/s and the suffixes are 1024-based MiB/KiB.
        _result, _dialog, labels = self._run_dialog(dp, [dp.Gtk.ResponseType.CANCEL], [""], [""])
        self.assertTrue(
            any(
                "bytes per second" in label.created_text
                and "100 MiB/s" in label.created_text
                and "64 KiB/s" in label.created_text
                for label in labels
            )
        )

    def test_dialog_width_capped_and_text_wraps(self):
        dp = _import_disks_page()
        # A wrapping label's natural width is its full unwrapped line, so the
        # long rate-syntax text would open the dialog at that width. The
        # dialog gets a fixed width and every wrapping label a char cap.
        dialog = MagicMock()
        dialog.run.return_value = dp.Gtk.ResponseType.CANCEL
        labels = []

        def fake_label(label=""):
            widget = MagicMock()
            widget.created_text = label
            labels.append(widget)
            return widget

        app = MagicMock()
        with (
            patch.object(dp, "create_dialog", return_value=dialog) as create,
            patch.object(dp.Gtk, "Entry", side_effect=lambda *_a, **_k: MagicMock()),
            patch.object(dp.Gtk, "Label", side_effect=fake_label),
        ):
            dp._show_enclosure_rate_dialog(app, _enclosure(), {"name": "", "max_rate": ""})

        self.assertEqual(create.call_args.kwargs.get("size"), (560, -1))
        syntax = next(label for label in labels if "Rate syntax" in label.created_text)
        syntax.set_line_wrap.assert_called_with(True)
        syntax.set_max_width_chars.assert_called_once_with(56)
        wrapping = [
            label
            for label in labels
            if label.set_line_wrap.call_args and label.set_line_wrap.call_args.args == (True,)
        ]
        self.assertTrue(wrapping)
        for label in wrapping:
            caps = [c.args[0] for c in label.set_max_width_chars.call_args_list if c.args]
            self.assertEqual(caps, [56])

    def test_cancel_returns_none(self):
        dp = _import_disks_page()
        result, dialog, _labels = self._run_dialog(dp, [dp.Gtk.ResponseType.CANCEL], [""], [""])
        self.assertIsNone(result)
        dialog.destroy.assert_called_once()

    def test_dialog_entries_and_save_button_carry_tooltips(self):
        dp = _import_disks_page()
        dialog = MagicMock()
        entries = []

        def fake_entry(*_args, **_kwargs):
            entry = MagicMock()
            entry.get_text.side_effect = ["fivebays"] if not entries else ["100m"]
            entries.append(entry)
            return entry

        app = MagicMock()
        with (
            patch.object(dp, "create_dialog", return_value=dialog),
            patch.object(dp.Gtk, "Entry", side_effect=fake_entry),
        ):
            dp._show_enclosure_rate_dialog(app, _enclosure(), {"name": "", "max_rate": ""})

        self.assertEqual(len(entries), 2)
        for entry in entries:
            tips = entry.set_tooltip_text.call_args_list
            self.assertEqual(len(tips), 1, "rate-dialog entry lacks a tooltip")
            self.assertTrue(tips[0].args[0].strip())
        save_tip = dialog.get_widget_for_response.return_value.set_tooltip_text.call_args
        self.assertTrue(save_tip.args[0].strip())


class TestSetEnclosureRateHandler(unittest.TestCase):
    """on_disks_set_enclosure_rate() saves config and refreshes the page."""

    def _app_with_selection(self):
        enclosure = _enclosure()
        app = _make_app(enclosures=[enclosure])
        app.config = {}
        app.enclosures_store = FakeListStore(
            [[enclosure.id, "fivebays", "usb usb2/2-2", "2", "tank", "100m"]]
        )
        app.enclosures_view = FakeTreeView(app.enclosures_store, paths=[0])
        return app, enclosure

    def test_saves_config_and_refreshes(self):
        dp = _import_disks_page()
        app, enclosure = self._app_with_selection()
        with (
            patch.object(dp, "_show_enclosure_rate_dialog", return_value=("fivebays", "100m")),
            patch.object(dp, "save_enclosures_config") as save,
            patch.object(dp, "refresh_disks_page") as refresh,
            capture_logs() as logs,
        ):
            dp.on_disks_set_enclosure_rate(app)

        config_arg, data_arg = save.call_args[0]
        self.assertIs(config_arg, app.config)
        self.assertEqual(data_arg[enclosure.id], {"name": "fivebays", "max_rate": "100m"})
        refresh.assert_called_once_with(app)
        _assert_log_contains(logs, "VERB: enclosure fivebays max I/O rate set to 100m")

    def test_dialog_cancel_keeps_config_untouched(self):
        dp = _import_disks_page()
        app, _enclosure = self._app_with_selection()
        with (
            patch.object(dp, "_show_enclosure_rate_dialog", return_value=None),
            patch.object(dp, "save_enclosures_config") as save,
            patch.object(dp, "refresh_disks_page") as refresh,
        ):
            dp.on_disks_set_enclosure_rate(app)

        save.assert_not_called()
        refresh.assert_not_called()

    def test_no_selection_returns_early(self):
        dp = _import_disks_page()
        app = _make_app(enclosures=[_enclosure()])
        app.config = {}
        with patch.object(dp, "_show_enclosure_rate_dialog") as dialog:
            dp.on_disks_set_enclosure_rate(app)
        dialog.assert_not_called()


class TestEnclosureRateButtonSensitivity(unittest.TestCase):
    """update_disks_button_sensitivity() gates the Set Max I/O Rate… button."""

    _RATE_TOOLTIP = "Set the USB/eSATA I/O rate cap for the selected enclosure."

    def _app(self, with_selection):
        app = _make_app()
        # update_disks_button_sensitivity restores each button's stored
        # static tooltip when the gating reason clears.
        app._disks_enclosure_rate_btn._action_tooltip = self._RATE_TOOLTIP
        if with_selection:
            app.enclosures_store = FakeListStore(
                [["deadbeef01", "fivebays", "usb usb2/2-2", "2", "tank", "100m"]]
            )
            app.enclosures_view = FakeTreeView(app.enclosures_store, paths=[0])
        return app

    def test_enabled_with_selection_on_storage_host(self):
        dp = _import_disks_page()
        app = self._app(with_selection=True)
        with (
            patch.object(dp.node_config, "is_two_node", return_value=True),
            patch.object(dp.node_config, "is_storage_host", return_value=True),
        ):
            dp.update_disks_button_sensitivity(app)
        app._disks_enclosure_rate_btn.set_sensitive.assert_called_once_with(True)
        app._disks_enclosure_rate_btn.set_tooltip_text.assert_called_once_with(self._RATE_TOOLTIP)

    def test_disabled_on_compute_host(self):
        dp = _import_disks_page()
        app = self._app(with_selection=True)
        with (
            patch.object(dp.node_config, "is_two_node", return_value=True),
            patch.object(dp.node_config, "is_storage_host", return_value=False),
        ):
            dp.update_disks_button_sensitivity(app)
        app._disks_enclosure_rate_btn.set_sensitive.assert_called_once_with(False)
        app._disks_enclosure_rate_btn.set_tooltip_text.assert_called_once_with(
            "Enclosure rates are set on the storage host"
        )

    def test_disabled_without_selection(self):
        dp = _import_disks_page()
        app = self._app(with_selection=False)
        with (
            patch.object(dp.node_config, "is_two_node", return_value=False),
            patch.object(dp.node_config, "is_storage_host", return_value=True),
        ):
            dp.update_disks_button_sensitivity(app)
        app._disks_enclosure_rate_btn.set_sensitive.assert_called_once_with(False)
        app._disks_enclosure_rate_btn.set_tooltip_text.assert_called_once_with(
            "Select an enclosure to set its max I/O rate"
        )

    def test_stays_enabled_while_dataset_action_runs(self):
        """Editing an enclosure cap changes configuration only — unlike the
        pool buttons, it must stay available while a dataset action runs."""
        dp = _import_disks_page()
        app = self._app(with_selection=True)
        app.dataset_runner = MagicMock()
        app.dataset_runner.running = True
        with (
            patch.object(dp.node_config, "is_two_node", return_value=False),
            patch.object(dp.node_config, "is_storage_host", return_value=True),
        ):
            dp.update_disks_button_sensitivity(app)
        app._disks_enclosure_rate_btn.set_sensitive.assert_called_once_with(True)
        app._disks_enclosure_rate_btn.set_tooltip_text.assert_called_once_with(self._RATE_TOOLTIP)


class TestEnclosureCellEditability(unittest.TestCase):
    """The Name and Max I/O Rate cells are editable on the storage host only."""

    _CELL_TIP = "Click the cell to edit (a second click on a row that is not selected yet)."
    _HOST_TIP = "Enclosure names and rates are set on the storage host."

    def _page(self, dp, two_node, storage_host):
        app = MagicMock()
        app.config = {"pools": []}
        app.enable_treeview_copy = MagicMock()
        app.ctx = MagicMock()
        with (
            patch.object(dp.node_config, "is_two_node", return_value=two_node),
            patch.object(dp.node_config, "is_storage_host", return_value=storage_host),
            patch.object(dp, "refresh_disks_page"),
            patch.object(dp, "set_column_header_tooltip") as tips,
        ):
            dp.create_disks_page(app)
        renderer = dp.Gtk.CellRendererText.return_value
        editable = [
            c.args[1] for c in renderer.set_property.call_args_list if c.args[0] == "editable"
        ]
        signals = [c.args[0] for c in renderer.connect.call_args_list]
        return app, editable, signals, tips

    def test_storage_host_and_single_node_edit_the_two_cells(self):
        for two_node in (False, True):
            dp = _import_disks_page()
            app, editable, signals, tips = self._page(dp, two_node, storage_host=True)

            self.assertEqual(editable, [True, False, False, False, True])
            # The three edit signals, on each of the two editable cells.
            self.assertEqual(signals, ["editing-started", "edited", "editing-canceled"] * 2)
            # Both headers explain that the cell is edited by clicking it.
            enclosure_tips = [c.args for c in tips.call_args_list[:5]]
            self.assertTrue(enclosure_tips[0][2].endswith(self._CELL_TIP))
            self.assertTrue(enclosure_tips[4][2].endswith(self._CELL_TIP))
            # The pane description says how an edit is saved and discarded.
            described = [c.kwargs.get("label") for c in dp.Gtk.Label.call_args_list]
            self.assertTrue(
                any(
                    label
                    and "Click a Name or Max I/O Rate cell to edit it; Enter or Tab saves the edit"
                    in label
                    for label in described
                )
            )
            # The Copy menu skips the unrendered id column.
            app.enable_treeview_copy.assert_any_call(app.enclosures_view, offset=1)

    def test_compute_host_cells_are_read_only(self):
        dp = _import_disks_page()
        _app, editable, signals, tips = self._page(dp, two_node=True, storage_host=False)

        self.assertEqual(editable, [False, False, False, False, False])
        self.assertEqual(signals, [])
        enclosure_tips = [c.args for c in tips.call_args_list[:5]]
        self.assertTrue(enclosure_tips[0][2].endswith(self._HOST_TIP))
        self.assertTrue(enclosure_tips[4][2].endswith(self._HOST_TIP))
        described = [c.kwargs.get("label") for c in dp.Gtk.Label.call_args_list]
        self.assertTrue(any(label and "set on the storage host" in label for label in described))


class TestEnclosureInlineEditing(unittest.TestCase):
    """The Enclosures pane's Name and Max I/O Rate cells edit in place."""

    def _app(self, saved=None):
        """An app whose one usb enclosure has the config entry *saved*."""
        enclosure = _enclosure()
        app = _make_app(enclosures=[enclosure])
        app.config = {}
        if saved is not None:
            app.config["enclosures"] = {enclosure.id: dict(saved)}
        saved = saved or {}
        app.enclosures_store = FakeListStore(
            [
                [
                    enclosure.id,
                    saved.get("name") or "usb usb2/2-2",
                    "usb usb2/2-2",
                    "2",
                    "tank",
                    saved.get("max_rate") or "unlimited",
                ]
            ]
        )
        app.enclosures_view = FakeTreeView(app.enclosures_store, paths=[0])
        return app, enclosure

    def _started(self, dp, app, store_col):
        """Open an editor as GTK's "editing-started" signal does."""
        editable = MagicMock()
        visible_col = 0 if store_col == dp.COL_E_NAME else 4
        dp._on_enclosure_editing_started(None, editable, "0", app, store_col, visible_col)
        return editable

    def _edited(self, dp, app, store_col, new_text, refresh=None):
        """Commit an editor as GTK's "edited" signal does, with GTK's side
        effects (config write, page refresh, error dialog) captured."""
        refresh = refresh if refresh is not None else MagicMock()
        with (
            patch.object(dp, "save_enclosures_config") as save,
            patch.object(dp, "refresh_disks_page", refresh),
            patch.object(dp, "show_error") as show_error,
            patch.object(dp.GLib, "idle_add") as idle_add,
            capture_logs() as logs,
        ):
            dp._on_enclosure_edited(None, "0", new_text, app, store_col)
        return SimpleNamespace(
            save=save, refresh=refresh, show_error=show_error, idle_add=idle_add, logs=logs
        )

    @staticmethod
    def _run_idles(outcome):
        """Run the callbacks the handler queued on the idle loop, in order."""
        for queued in outcome.idle_add.call_args_list:
            queued.args[0](*queued.args[1:])

    # --- editing-started -------------------------------------------------

    def test_editing_started_shows_the_saved_name_and_marks_the_pane(self):
        dp = _import_disks_page()
        app, _enclosure = self._app({"name": "fivebays", "max_rate": "175M"})
        editable = self._started(dp, app, dp.COL_E_NAME)

        self.assertTrue(app._disks_enclosure_editing)
        editable.set_text.assert_called_once_with("fivebays")
        editable.set_placeholder_text.assert_called_once_with("usb usb2/2-2")
        editable.set_tooltip_text.assert_called_once_with(dp._ENCLOSURE_NAME_FIELD_TIP)
        editable.select_region.assert_called_once_with(0, -1)
        editable.connect.assert_called_once_with(
            "key-press-event",
            dp.handle_editing_key_press,
            app.enclosures_view,
            "0",
            0,
            [0, 4],
        )

    def test_editing_started_unnamed_enclosure_opens_blank(self):
        """The cell shows the generated name; the editor holds the saved
        (empty) name, so an untouched editor commits no change."""
        dp = _import_disks_page()
        app, _enclosure = self._app({"max_rate": "175M"})
        editable = self._started(dp, app, dp.COL_E_NAME)

        editable.set_text.assert_called_once_with("")
        editable.set_placeholder_text.assert_called_once_with("usb usb2/2-2")

    def test_editing_started_rate_shows_the_saved_value_or_blank(self):
        dp = _import_disks_page()
        for saved, text in (
            ({"name": "fivebays", "max_rate": "175M"}, "175M"),
            ({"name": "fivebays"}, ""),
        ):
            app, _enclosure = self._app(saved)
            editable = self._started(dp, app, dp.COL_E_RATE)

            editable.set_text.assert_called_once_with(text)
            editable.set_placeholder_text.assert_called_once_with("unlimited")
            editable.set_tooltip_text.assert_called_once_with(dp._ENCLOSURE_RATE_FIELD_TIP)
            editable.select_region.assert_called_once_with(0, -1)
            editable.connect.assert_called_once_with(
                "key-press-event",
                dp.handle_editing_key_press,
                app.enclosures_view,
                "0",
                4,
                [0, 4],
            )

    # --- edited ----------------------------------------------------------

    def test_name_edit_saves_the_cell_in_place_then_refreshes_and_logs(self):
        dp = _import_disks_page()
        app, enclosure = self._app({"max_rate": "175M"})
        self._started(dp, app, dp.COL_E_NAME)
        row = app.enclosures_store.rows[0]

        outcome = self._edited(dp, app, dp.COL_E_NAME, "  fivebays ")

        config_arg, data_arg = outcome.save.call_args[0]
        self.assertIs(config_arg, app.config)
        # The other setting rides along untouched.
        self.assertEqual(data_arg, {enclosure.id: {"name": "fivebays", "max_rate": "175M"}})
        # The committed cell is written where it stands; the table is not
        # rebuilt inside the commit (a rebuild there swallows the click
        # that is still being processed — see the realized check).
        self.assertIs(app.enclosures_store.rows[0], row)
        self.assertEqual(row[dp.COL_E_NAME], "fivebays")
        self.assertEqual(row[dp.COL_E_RATE], "175M")
        outcome.refresh.assert_not_called()
        outcome.idle_add.assert_called_once_with(outcome.refresh, app)
        outcome.show_error.assert_not_called()
        self.assertFalse(app._disks_enclosure_editing)
        _assert_log_contains(outcome.logs, "VERB: enclosure usb usb2/2-2 named 'fivebays'")

        # The page refresh runs from the idle loop.
        self._run_idles(outcome)
        outcome.refresh.assert_called_once_with(app)

    def test_clearing_the_name_saves_a_blank_one(self):
        dp = _import_disks_page()
        app, enclosure = self._app({"name": "fivebays", "max_rate": "175M"})

        outcome = self._edited(dp, app, dp.COL_E_NAME, "")

        _config, data_arg = outcome.save.call_args[0]
        self.assertEqual(data_arg, {enclosure.id: {"name": "", "max_rate": "175M"}})
        self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_NAME], "usb usb2/2-2")
        _assert_log_contains(outcome.logs, "VERB: enclosure usb usb2/2-2 name cleared")

    def test_rate_edit_saves_and_logs_with_the_enclosure_name(self):
        dp = _import_disks_page()
        app, enclosure = self._app({"name": "fivebays"})

        outcome = self._edited(dp, app, dp.COL_E_RATE, "100m")

        _config, data_arg = outcome.save.call_args[0]
        self.assertEqual(data_arg, {enclosure.id: {"name": "fivebays", "max_rate": "100m"}})
        self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_RATE], "100m")
        outcome.refresh.assert_not_called()
        outcome.idle_add.assert_called_once_with(outcome.refresh, app)
        _assert_log_contains(outcome.logs, "VERB: enclosure fivebays max I/O rate set to 100m")

    def test_clearing_the_rate_saves_unlimited(self):
        dp = _import_disks_page()
        app, enclosure = self._app({"name": "fivebays", "max_rate": "175M"})

        outcome = self._edited(dp, app, dp.COL_E_RATE, "")

        _config, data_arg = outcome.save.call_args[0]
        self.assertEqual(data_arg, {enclosure.id: {"name": "fivebays", "max_rate": ""}})
        self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_RATE], "unlimited")
        _assert_log_contains(outcome.logs, "VERB: enclosure fivebays max I/O rate set to unlimited")

    def test_clearing_the_name_shows_the_generated_one_in_the_cell(self):
        dp = _import_disks_page()
        app, _enclosure = self._app({"name": "fivebays", "max_rate": "175M"})

        self._edited(dp, app, dp.COL_E_NAME, "")

        self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_NAME], "usb usb2/2-2")

    def test_refused_rate_is_not_saved_and_opens_the_error_dialog(self):
        """Every refusal the dialog's grammar check produces: the setting and
        the cell keep their values, and the standard error dialog explains."""
        dp = _import_disks_page()
        for text, needle in (
            ("10x", "invalid max I/O rate '10x'"),
            ("0", "max I/O rate '0' is zero"),
        ):
            app, enclosure = self._app({"name": "fivebays", "max_rate": "175M"})

            outcome = self._edited(dp, app, dp.COL_E_RATE, text)

            outcome.save.assert_not_called()
            outcome.refresh.assert_not_called()
            self.assertEqual(
                app.config["enclosures"],
                {enclosure.id: {"name": "fivebays", "max_rate": "175M"}},
            )
            self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_RATE], "175M")
            # The dialog opens from an idle callback, after GTK has finished
            # taking the editor down.
            outcome.idle_add.assert_called_once()
            func, target, message = outcome.idle_add.call_args.args
            self.assertIs(func, outcome.show_error)
            self.assertIs(target, app)
            self.assertIn("Enclosure fivebays: max I/O rate not saved.", message)
            self.assertIn(needle, message)
            self.assertFalse(app._disks_enclosure_editing)

    def test_unchanged_value_saves_nothing(self):
        """GTK commits an editor nobody typed in; nothing may be written."""
        dp = _import_disks_page()
        for store_col, text in (
            (dp.COL_E_NAME, "fivebays"),
            (dp.COL_E_RATE, "175M"),
        ):
            app, _enclosure = self._app({"name": "fivebays", "max_rate": "175M"})

            outcome = self._edited(dp, app, store_col, text)

            outcome.save.assert_not_called()
            outcome.refresh.assert_not_called()
            outcome.idle_add.assert_not_called()
            self.assertFalse(
                [line for line in outcome.logs if "enclosure" in line],
                outcome.logs,
            )

    def test_untouched_blank_editors_save_nothing(self):
        """An unnamed, uncapped enclosure opened and committed as-is."""
        dp = _import_disks_page()
        for saved in ({}, None):
            for store_col in (dp.COL_E_NAME, dp.COL_E_RATE):
                app, enclosure = self._app(saved)

                outcome = self._edited(dp, app, store_col, "")

                outcome.save.assert_not_called()
                if saved is None:
                    # No entry before the edit: none is created for it. The
                    # section itself exists only because the config was read.
                    self.assertEqual(app.config, {"enclosures": {}})
                else:
                    # Reading the config normalized the entry to its two fields.
                    self.assertEqual(
                        app.config,
                        {"enclosures": {enclosure.id: {"name": "", "max_rate": ""}}},
                    )

    def test_commit_for_a_vanished_row_only_ends_the_edit(self):
        """GTK emits "edited" for the row the editor opened on.  When that
        row is gone by then, there is nothing left to name: no setting is
        written and the pane is left not-editing."""
        dp = _import_disks_page()
        app, _enclosure = self._app({"name": "fivebays", "max_rate": "175M"})
        self._started(dp, app, dp.COL_E_NAME)
        app.enclosures_store.rows = []

        outcome = self._edited(dp, app, dp.COL_E_NAME, "sixbays")

        outcome.save.assert_not_called()
        outcome.idle_add.assert_not_called()
        outcome.refresh.assert_not_called()
        self.assertFalse(app._disks_enclosure_editing)

    # --- end of an edit / the waiting rebuild ----------------------------

    def test_committed_edit_clears_the_marks_before_its_refresh(self):
        """A rebuild that waited for the edit is queued first, the edit's own
        refresh after it — both from the idle loop, both after the marks
        clear, so neither is taken for a refresh that has to wait."""
        dp = _import_disks_page()
        app, _enclosure = self._app({"name": "fivebays"})
        app._disks_enclosure_editing = True
        app._disks_enclosure_repopulate_pending = True
        seen = []

        def _refresh(target):
            seen.append(
                (target._disks_enclosure_editing, target._disks_enclosure_repopulate_pending)
            )

        outcome = self._edited(dp, app, dp.COL_E_NAME, "sixbays", refresh=_refresh)

        self.assertEqual(
            outcome.idle_add.call_args_list,
            [call(dp._repopulate_enclosures, app), call(_refresh, app)],
        )
        self.assertFalse(app._disks_enclosure_editing)
        self.assertFalse(app._disks_enclosure_repopulate_pending)
        self._run_idles(outcome)
        self.assertEqual(seen, [(False, False)])

    def test_canceled_edit_clears_the_mark_and_runs_the_waiting_rebuild(self):
        dp = _import_disks_page()
        app, enclosure = self._app({"name": "fivebays"})
        app._disks_enclosure_editing = True
        app._disks_enclosure_repopulate_pending = True
        # Another writer changed the name while the editor was open.
        app.config["enclosures"][enclosure.id]["name"] = "other"

        with patch.object(dp.GLib, "idle_add") as idle_add:
            dp._on_enclosure_editing_canceled(None, app)

        self.assertFalse(app._disks_enclosure_editing)
        self.assertFalse(app._disks_enclosure_repopulate_pending)
        # The rebuild is queued, not run inside GTK's signal handler.
        idle_add.assert_called_once_with(dp._repopulate_enclosures, app)
        self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_NAME], "fivebays")

        idle_add.call_args.args[0](*idle_add.call_args.args[1:])

        self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_NAME], "other")

    def test_canceled_edit_without_a_waiting_rebuild_queues_nothing(self):
        dp = _import_disks_page()
        app, _enclosure = self._app({"name": "fivebays"})
        app._disks_enclosure_editing = True

        with patch.object(dp.GLib, "idle_add") as idle_add:
            dp._on_enclosure_editing_canceled(None, app)

        self.assertFalse(app._disks_enclosure_editing)
        idle_add.assert_not_called()

    def test_repopulate_waits_for_an_open_edit_then_runs(self):
        """A page refresh during an edit leaves the table alone (GTK would
        cancel the edit); the rebuild runs when the edit ends."""
        dp = _import_disks_page()
        app, enclosure = self._app({"name": "fivebays", "max_rate": "175M"})
        app._disks_enclosure_editing = True
        app.enclosures_store.rows[0][dp.COL_E_RATE] = "typed-in-the-editor"
        # The cap changed elsewhere while the editor is open.
        app.config["enclosures"][enclosure.id]["max_rate"] = "50m"

        dp._repopulate_enclosures(app)

        self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_RATE], "typed-in-the-editor")
        self.assertTrue(app._disks_enclosure_repopulate_pending)
        self.assertTrue(app._disks_enclosure_editing)

        # The edit ends as a commit of the value the config already holds:
        # nothing is saved, and the waiting rebuild is queued.
        outcome = self._edited(dp, app, dp.COL_E_RATE, "50m")

        outcome.save.assert_not_called()
        outcome.idle_add.assert_called_once_with(dp._repopulate_enclosures, app)
        self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_RATE], "typed-in-the-editor")
        self.assertFalse(app._disks_enclosure_repopulate_pending)
        self.assertFalse(app._disks_enclosure_editing)

        self._run_idles(outcome)

        self.assertEqual(app.enclosures_store.rows[0][dp.COL_E_RATE], "50m")

    def test_repopulate_is_never_deferred_for_an_unmarked_app(self):
        """Apps that never set the mark (plain MagicMocks) answer getattr
        with a truthy mock; that must not read as an open edit."""
        dp = _import_disks_page()
        app = MagicMock()
        enclosure = _enclosure()
        app._disks_inventory_cache.get.return_value = SimpleNamespace(
            disks=[], topologies={}, enclosures=[enclosure]
        )
        app.config = {"pools": []}
        app.enclosures_store = FakeListStore()

        dp._repopulate_enclosures(app)

        self.assertEqual(len(app.enclosures_store.rows), 1)

    def test_refresh_restores_the_keyboard_cursor_with_the_selection(self):
        """GTK opens the editor on the first click only for the cursor row,
        so the restored selection must bring the cursor back with it."""
        dp = _import_disks_page()
        app, _enclosure = self._app({"name": "fivebays"})
        app.enclosures_view.set_cursor(0, "rate-column", False)

        dp._repopulate_enclosures(app)

        self.assertEqual(app.enclosures_view.cursor, (0, "rate-column", False))
        self.assertIn(0, app.enclosures_view.get_selection().selected_paths)

    def test_refresh_keeps_a_cursor_column_the_table_never_had(self):
        dp = _import_disks_page()
        app, _enclosure = self._app({"name": "fivebays"})

        dp._repopulate_enclosures(app)

        self.assertEqual(app.enclosures_view.cursor, (0, None, False))
        self.assertIn(0, app.enclosures_view.get_selection().selected_paths)


if __name__ == "__main__":
    unittest.main()
