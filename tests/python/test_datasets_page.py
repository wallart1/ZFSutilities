"""Tests for datasets_page.py — Datasets tab UI."""

import os
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock, call, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import zvol_snapshot_devices as zsd
from test_support import import_gui_fresh, mock_gtk

# gui_helpers may already be bound to the real gi by an earlier suite in
# the same process (test_dashboard_page imports it under real gi), and
# datasets_page itself may already be bound by any earlier suite; evict
# both so datasets_page and gui_helpers share this suite's mock GTK and
# one consistent gui_helpers binding.
for _module in ("gui_helpers", "datasets_page"):
    sys.modules.pop(_module, None)
with mock_gtk():
    dp = import_gui_fresh("datasets_page")

_DEFAULT_RECORD = {"value": "hidden", "source": "default"}


class _FakePoolRow:
    def __init__(self, name):
        self.name = name


class _FakeDatasetRow:
    def __init__(
        self,
        name,
        creation="",
        ds_type="filesystem",
        used="",
        avail="",
        refer="",
        origin="-",
        clones="-",
        mounted="yes",
    ):
        self.name = name
        self.creation = creation
        self.ds_type = ds_type
        self.used = used
        self.avail = avail
        self.refer = refer
        self.origin = origin
        self.clones = clones
        self.mounted = mounted


class _FakeStore:
    """Minimal TreeStore stand-in."""

    def __init__(self):
        self._rows = []
        self._counter = 0

    def clear(self):
        self._rows = []

    def append(self, parent, values):
        node = {"id": self._counter, "parent": parent, "values": list(values), "children": []}
        self._counter += 1
        self._rows.append(node)
        if parent is not None:
            parent["children"].append(node)
        return node

    def get_value(self, node, col):
        return node["values"][col]

    def get_iter_first(self):
        return self._rows[0] if self._rows else None

    def iter_next(self, node):
        return None

    def iter_children(self, node):
        return node["children"][0] if node["children"] else None

    def get_path(self, node):
        return node["id"]


class TestCreateDatasetsPage(unittest.TestCase):
    """create_datasets_page builds the page and stores app references."""

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        app.enable_treeview_copy = MagicMock()
        app._ui_state.bind_treeview = MagicMock()
        return app

    def test_creates_expected_widgets(self):
        app = self._make_app()
        with patch.object(dp, "refresh_datasets_page"):
            page = dp.create_datasets_page(app)

        # The page is wrapped in a vertical-only ScrolledWindow like the
        # other tabs, with the viewport sizing content by NATURAL height
        # (the tree's capped window has a tiny minimum).
        self.assertIs(page, dp.Gtk.ScrolledWindow.return_value)
        page.set_policy.assert_any_call(
            dp.Gtk.PolicyType.NEVER,
            dp.Gtk.PolicyType.AUTOMATIC,
        )
        page.get_child.return_value.set_vscroll_policy.assert_called_once_with(
            dp.Gtk.ScrollablePolicy.NATURAL
        )
        self.assertTrue(hasattr(app, "datasets_store"))
        self.assertTrue(hasattr(app, "datasets_view"))
        self.assertTrue(hasattr(app, "datasets_search"))
        self.assertTrue(hasattr(app, "datasets_legend_label"))
        self.assertIs(app.datasets_scrolled, dp.Gtk.ScrolledWindow.return_value)
        # The Datasets tab builds its own unified context menu, so it does not
        # use the generic copy helper.
        app.enable_treeview_copy.assert_not_called()
        app._ui_state.bind_treeview.assert_called_once_with(app.datasets_view, "datasets_view")

    def test_legend_label_explains_teal_tint(self):
        app = self._make_app()
        with patch.object(dp, "refresh_datasets_page"):
            dp.create_datasets_page(app)

        # mock_gtk shares one Label mock across widgets and tests, so scan
        # for the exact legend markup rather than asserting on call counts.
        markups = [args[0] for args, _kwargs in app.datasets_legend_label.set_markup.call_args_list]
        expected = (
            f"<small><i><span foreground='{dp.UNMOUNTED_FG}'>Teal text</span>"
            " — unmounted filesystem/snapshot or unattached volume</i></small>"
        )
        self.assertIn(expected, markups)

    def test_tree_headers_carry_tooltips(self):
        """Every dataset-tree column header explains its column."""
        app = self._make_app()
        with patch.object(dp, "refresh_datasets_page"):
            with patch.object(dp, "set_column_header_tooltip") as recorder:
                dp.create_datasets_page(app)

        recorded = [(c.args[1], c.args[2], c.kwargs.get("xalign")) for c in recorder.call_args_list]
        self.assertEqual(
            [title for title, _tip, _x in recorded],
            ["Name", "Created", "Type", "Used", "Avail", "Refer", "Origin / Clones"],
        )
        for title, tip, xalign in recorded:
            self.assertTrue(tip and tip.strip(), f"{title} header tooltip is empty")
            if title in ("Used", "Avail", "Refer"):
                self.assertEqual(xalign, 1.0, f"{title} heading should stay right-aligned")

    def test_search_controls_carry_tooltips(self):
        """The search entry and its navigation buttons explain themselves."""
        app = self._make_app()
        with patch.object(dp, "refresh_datasets_page"):
            dp.create_datasets_page(app)

        widgets = {
            "search entry": app.datasets_search_entry,
            "clear button": app.datasets_search_clear_btn,
            "previous button": app.datasets_search_prev_btn,
            "next button": app.datasets_search_next_btn,
        }
        for name, widget in widgets.items():
            tips = widget.set_tooltip_text.call_args_list
            self.assertTrue(tips, f"{name} tooltip missing")
            self.assertTrue(all(t.args[0].strip() for t in tips))

    def test_view_attaches_cell_tooltips_and_ellipsizes(self):
        """Ellipsized cells show their full text on hover."""
        app = self._make_app()
        with patch.object(dp, "refresh_datasets_page"):
            with patch.object(dp, "attach_cell_tooltips") as recorder:
                dp.create_datasets_page(app)

        recorder.assert_called_once_with(app.datasets_view, app.datasets_store)

        # Every text renderer ellipsizes (mock_gtk shares one instance);
        # the tree has seven columns. Reset first: earlier tests in this
        # module accumulated calls on the same shared renderer mock.
        dp.Gtk.CellRendererText.reset_mock()
        with patch.object(dp, "refresh_datasets_page"):
            dp.create_datasets_page(self._make_app())
        renderer = dp.Gtk.CellRendererText.return_value
        ellipsize_calls = [
            c for c in renderer.set_property.call_args_list if c.args == ("ellipsize", 3)
        ]
        self.assertEqual(len(ellipsize_calls), 7)


class TestRefreshDatasetsPage(unittest.TestCase):
    """refresh_datasets_page loads online pools into the tree."""

    def setUp(self):
        # Prevent refresh_datasets_page from reading the host's live exposure
        # file or flipping the module-level one-shot flag across tests.
        patcher = patch.object(dp, "_release_stale_snapshot_devices")
        self._mock_release_stale = patcher.start()
        self.addCleanup(patcher.stop)

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.list_pools.return_value = [
            _FakePoolRow("tank"),
            _FakePoolRow("backup"),
        ]
        # Managed-pool scope: both fixture pools are registered.
        app.ctx.config = {
            "pools": [
                {"name": "tank", "offsite_candidate": False},
                {"name": "backup", "offsite_candidate": False},
            ]
        }
        app.ctx.zfs_repository.list_datasets.side_effect = self._fake_list_datasets
        app.datasets_store = _FakeStore()
        app.datasets_view = MagicMock()
        app.datasets_view.get_selection.return_value.get_selected_rows.return_value = (None, [])
        app.datasets_search = MagicMock()
        app.datasets_search._text = ""
        app.datasets_scrolled = MagicMock()
        app.datasets_scrolled.get_vadjustment.return_value.get_value.return_value = 0.0
        return app

    @staticmethod
    def _fake_list_datasets(pool, depth=None):
        return [
            _FakeDatasetRow(
                pool, creation="Mon Jan 1 00:00 2024", used="100G", avail="500G", refer="50G"
            )
        ]

    def test_loads_online_pools(self):
        app = self._make_app()
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
        ):
            dp.refresh_datasets_page(app)

        self._mock_release_stale.assert_called_once_with(app)
        app.ctx.zfs_repository.list_pools.assert_called_once()
        app.ctx.zfs_repository.list_datasets.assert_any_call(pool="tank", depth=0)
        app.ctx.zfs_repository.list_datasets.assert_any_call(pool="backup", depth=0)
        self.assertEqual(len(app.datasets_store._rows), 4)  # 2 root datasets + 2 dummy children
        self.assertEqual(app.datasets_store._rows[0]["values"][0], "tank")
        self.assertEqual(app.datasets_store._rows[0]["values"][2], "filesystem")
        self.assertEqual(app.datasets_store._rows[2]["values"][0], "backup")

    def test_root_rows_are_creation_first(self):
        # The Creation column leads the row: snapshot names embed UTC
        # instants, but the GUI stays a local-clock human surface, and the
        # leading creation column is where the eye lands first.
        app = self._make_app()
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
        ):
            dp.refresh_datasets_page(app)

        root_row = app.datasets_store._rows[0]["values"]
        self.assertEqual(root_row[0], "tank")
        self.assertEqual(root_row[1], "Mon Jan 1 00:00 2024")
        self.assertEqual(root_row[2], "filesystem")

    def test_pool_filter_restricts_list(self):
        app = self._make_app()
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
        ):
            dp.refresh_datasets_page(app, pool_filter="backup")

        self.assertEqual(len(app.datasets_store._rows), 2)  # backup root + dummy child
        self.assertEqual(app.datasets_store._rows[0]["values"][0], "backup")

    def test_handles_pool_list_error(self):
        app = self._make_app()
        app.ctx.zfs_repository.list_pools.side_effect = FileNotFoundError("zfs not found")
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
        ):
            dp.refresh_datasets_page(app)

        self.assertEqual(len(app.datasets_store._rows), 0)

    def test_unregistered_pool_hidden(self):
        """Managed-pool scope: an online-but-unregistered pool gets no root row."""
        app = self._make_app()
        app.ctx.zfs_repository.list_pools.return_value = [
            _FakePoolRow("tank"),
            _FakePoolRow("backup"),
            _FakePoolRow("bootpool"),  # online but not in the registry
        ]
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
        ):
            dp.refresh_datasets_page(app)

        roots = [row["values"][0] for row in app.datasets_store._rows if row["parent"] is None]
        self.assertEqual(roots, ["tank", "backup"])
        app.ctx.zfs_repository.list_datasets.assert_any_call(pool="tank", depth=0)
        with self.assertRaises(AssertionError):
            app.ctx.zfs_repository.list_datasets.assert_any_call(pool="bootpool", depth=0)

    def test_falls_back_when_root_dataset_unavailable(self):
        app = self._make_app()
        app.ctx.zfs_repository.list_datasets.side_effect = FileNotFoundError("zfs not found")
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
        ):
            dp.refresh_datasets_page(app)

        self.assertEqual(len(app.datasets_store._rows), 4)  # 2 fallback rows + 2 dummy children
        self.assertEqual(app.datasets_store._rows[0]["values"][0], "tank")
        self.assertEqual(app.datasets_store._rows[0]["values"][2], "filesystem")
        self.assertEqual(app.datasets_store._rows[2]["values"][0], "backup")

    def test_preserves_scroll_position(self):
        app = self._make_app()
        app.datasets_scrolled.get_vadjustment.return_value.get_value.return_value = 150.0
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
            patch.object(dp.GLib, "idle_add") as mock_idle,
        ):
            dp.refresh_datasets_page(app)

        app.datasets_scrolled.get_vadjustment.assert_called_once()
        mock_idle.assert_called_once()
        callback, scrolled, value = mock_idle.call_args[0]
        self.assertIs(scrolled, app.datasets_scrolled)
        self.assertEqual(value, 150.0)
        self.assertEqual(callback.__name__, "_restore_scroll")

    def test_no_scroll_restore_when_scrolled_missing(self):
        app = self._make_app()
        del app.datasets_scrolled
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
            patch.object(dp.GLib, "idle_add") as mock_idle,
        ):
            dp.refresh_datasets_page(app)

        mock_idle.assert_not_called()

    def test_restore_scroll_clamps_to_valid_range(self):
        scrolled = MagicMock()
        vadj = MagicMock()
        vadj.get_upper.return_value = 500.0
        vadj.get_page_size.return_value = 100.0
        scrolled.get_vadjustment.return_value = vadj
        dp._restore_scroll(scrolled, 450.0)
        vadj.set_value.assert_called_once_with(400.0)

    def test_restore_scroll_uses_exact_value_when_in_range(self):
        scrolled = MagicMock()
        vadj = MagicMock()
        vadj.get_upper.return_value = 500.0
        vadj.get_page_size.return_value = 100.0
        scrolled.get_vadjustment.return_value = vadj
        dp._restore_scroll(scrolled, 250.0)
        vadj.set_value.assert_called_once_with(250.0)

    def test_restore_scroll_returns_false_when_no_adjustment(self):
        scrolled = MagicMock()
        scrolled.get_vadjustment.return_value = None
        result = dp._restore_scroll(scrolled, 100.0)
        self.assertIs(result, False)
        scrolled.get_vadjustment.assert_called_once()

    def test_no_scroll_restore_when_adjustment_missing(self):
        app = self._make_app()
        app.datasets_scrolled.get_vadjustment.return_value = None
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
            patch.object(dp.GLib, "idle_add") as mock_idle,
        ):
            dp.refresh_datasets_page(app)
        mock_idle.assert_not_called()

    def test_restore_scroll_clamps_negative_to_zero(self):
        scrolled = MagicMock()
        vadj = MagicMock()
        vadj.get_upper.return_value = 500.0
        vadj.get_page_size.return_value = 100.0
        scrolled.get_vadjustment.return_value = vadj
        dp._restore_scroll(scrolled, -50.0)
        vadj.set_value.assert_called_once_with(0.0)

    def test_restore_scroll_zero_max_when_page_exceeds_upper(self):
        scrolled = MagicMock()
        vadj = MagicMock()
        vadj.get_upper.return_value = 50.0
        vadj.get_page_size.return_value = 100.0
        scrolled.get_vadjustment.return_value = vadj
        dp._restore_scroll(scrolled, 25.0)
        vadj.set_value.assert_called_once_with(0.0)


class TestUpdateButtonSensitivity(unittest.TestCase):
    """update_ds_button_sensitivity enables buttons based on selection."""

    def _make_app(self, items):
        app = MagicMock()
        app.datasets_view = MagicMock()
        with patch.object(dp, "get_tree_selection_items", return_value=items):
            dp.update_ds_button_sensitivity(app)
        return app

    def test_single_dataset_enables_snapshot(self):
        app = self._make_app(
            [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True}]
        )
        app._ds_snapshot_btn.set_sensitive.assert_called_once_with(True)
        app._ds_delete_btn.set_sensitive.assert_called_once_with(True)
        app._ds_hold_btn.set_sensitive.assert_called_once_with(False)
        app._ds_rollback_btn.set_sensitive.assert_called_once_with(False)

    def test_multiple_filesystems_and_volumes_enable_snapshot(self):
        app = self._make_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
                {"type": "dataset", "name": "tank/vol", "zfs_type": "volume", "mounted": False},
                {"type": "pool", "name": "backup", "zfs_type": "filesystem", "mounted": True},
            ]
        )
        app._ds_snapshot_btn.set_sensitive.assert_called_once_with(True)

    def test_mixed_dataset_and_snapshot_disables_snapshot(self):
        app = self._make_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
                {"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True},
            ]
        )
        app._ds_snapshot_btn.set_sensitive.assert_called_once_with(False)

    def test_snapshot_disabled_when_empty(self):
        app = self._make_app([])
        app._ds_snapshot_btn.set_sensitive.assert_called_once_with(False)

    def test_single_dataset_enables_migrate(self):
        # A filesystem and a volume are each a migration subject on their own.
        for zfs_type in ("filesystem", "volume"):
            with self.subTest(zfs_type=zfs_type):
                app = self._make_app(
                    [{"type": "dataset", "name": "tank/a", "zfs_type": zfs_type, "mounted": False}]
                )
                app._ds_migrate_btn.set_sensitive.assert_called_once_with(True)

    def test_dataset_beside_a_pool_and_a_snapshot_enables_migrate(self):
        # The page hands only the dataset rows to the dialog, so any dataset
        # row in the selection enables it.
        app = self._make_app(
            [
                {"type": "pool", "name": "tank", "zfs_type": "filesystem", "mounted": True},
                {
                    "type": "snapshot",
                    "name": "snap",
                    "dataset": "tank/a",
                    "mounted": False,
                },
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
            ]
        )
        app._ds_migrate_btn.set_sensitive.assert_called_once_with(True)

    def test_migrate_disabled_without_a_dataset_row(self):
        for items in (
            [],
            [{"type": "pool", "name": "tank", "zfs_type": "filesystem", "mounted": True}],
            [{"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": False}],
        ):
            with self.subTest(items=items):
                app = self._make_app(items)
                app._ds_migrate_btn.set_sensitive.assert_called_once_with(False)

    def test_single_snapshot_enables_rollback(self):
        app = self._make_app(
            [{"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True}]
        )
        app._ds_rollback_btn.set_sensitive.assert_called_once_with(True)

    def test_pool_disables_delete(self):
        app = self._make_app([{"type": "pool", "name": "tank", "mounted": True}])
        app._ds_delete_btn.set_sensitive.assert_called_once_with(False)

    def test_volume_partition_disables_delete(self):
        app = self._make_app(
            [
                {
                    "type": "volume-partition",
                    "name": "loop0p1",
                    "device": "/dev/loop0p1",
                    "volume": "tank/vm-100-disk-0",
                    "fstype": "ext4",
                    "has_filesystem": True,
                    "mounted": False,
                }
            ]
        )
        app._ds_delete_btn.set_sensitive.assert_called_once_with(False)

    def test_mixed_partition_and_dataset_disables_delete(self):
        app = self._make_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
                {
                    "type": "volume-partition",
                    "name": "loop0p1",
                    "device": "/dev/loop0p1",
                    "volume": "tank/vm-100-disk-0",
                    "fstype": "ext4",
                    "has_filesystem": True,
                    "mounted": False,
                },
            ]
        )
        app._ds_delete_btn.set_sensitive.assert_called_once_with(False)

    def test_expand_selected_enabled_for_pool(self):
        app = self._make_app([{"type": "pool", "name": "tank", "mounted": True}])
        app._ds_expand_selected_btn.set_sensitive.assert_called_once_with(True)

    def test_expand_selected_enabled_for_dataset(self):
        app = self._make_app([{"type": "dataset", "name": "tank/a", "mounted": True}])
        app._ds_expand_selected_btn.set_sensitive.assert_called_once_with(True)

    def test_expand_selected_enabled_for_snapshot(self):
        app = self._make_app(
            [{"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True}]
        )
        app._ds_expand_selected_btn.set_sensitive.assert_called_once_with(True)

    def test_expand_selected_disabled_when_empty(self):
        app = self._make_app([])
        app._ds_expand_selected_btn.set_sensitive.assert_called_once_with(False)

    def test_expand_selected_disabled_for_hold_only(self):
        app = self._make_app([{"type": "hold", "tag": "x", "mounted": False}])
        app._ds_expand_selected_btn.set_sensitive.assert_called_once_with(False)

    def test_mounted_filesystem_enables_browse_and_unmount(self):
        app = self._make_app(
            [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True}]
        )
        app._ds_browse_btn.set_sensitive.assert_called_once_with(True)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)

    def test_unmounted_filesystem_enables_mount(self):
        app = self._make_app(
            [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": False}]
        )
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)

    def test_mounted_snapshot_enables_browse_and_unmount(self):
        app = self._make_app(
            [{"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True}]
        )
        app._ds_browse_btn.set_sensitive.assert_called_once_with(True)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)

    def test_unmounted_snapshot_enables_mount(self):
        app = self._make_app(
            [{"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": False}]
        )
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)

    def test_mounted_pool_root_enables_browse_and_unmount(self):
        app = self._make_app(
            [{"type": "pool", "name": "tank", "zfs_type": "filesystem", "mounted": True}]
        )
        app._ds_browse_btn.set_sensitive.assert_called_once_with(True)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)

    def test_unmounted_pool_root_enables_mount(self):
        app = self._make_app(
            [{"type": "pool", "name": "tank", "zfs_type": "filesystem", "mounted": False}]
        )
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)

    def test_multiple_unmounted_items_enables_mount(self):
        app = self._make_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": False},
                {"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": False},
            ]
        )
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)

    def test_multiple_mounted_items_enables_unmount(self):
        app = self._make_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
                {"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True},
            ]
        )
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)

    def test_mixed_mounted_unmounted_enables_mount_and_unmount(self):
        app = self._make_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": False},
                {"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True},
            ]
        )
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)

    def test_non_browsable_selection_disables_mount_and_unmount(self):
        app = self._make_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": False},
                {"type": "hold", "tag": "x", "mounted": False},
            ]
        )
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)

    def test_show_big_stuff_enabled_for_single_pool(self):
        app = self._make_app([{"type": "pool", "name": "tank", "mounted": True}])
        app._ds_showbigstuff_btn.set_sensitive.assert_called_once_with(True)

    def test_show_big_stuff_disabled_for_dataset(self):
        app = self._make_app([{"type": "dataset", "name": "tank/a", "mounted": True}])
        app._ds_showbigstuff_btn.set_sensitive.assert_called_once_with(False)

    def test_show_big_stuff_disabled_for_multiple_selections(self):
        app = self._make_app(
            [
                {"type": "pool", "name": "tank", "mounted": True},
                {"type": "pool", "name": "backup", "mounted": True},
            ]
        )
        app._ds_showbigstuff_btn.set_sensitive.assert_called_once_with(False)

    def test_show_big_stuff_disabled_when_empty(self):
        app = self._make_app([])
        app._ds_showbigstuff_btn.set_sensitive.assert_called_once_with(False)

    def test_details_enabled_for_single_dataset(self):
        app = self._make_app(
            [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True}]
        )
        app._ds_details_btn.set_sensitive.assert_called_once_with(True)

    def test_details_enabled_for_single_pool(self):
        app = self._make_app([{"type": "pool", "name": "tank", "mounted": True}])
        app._ds_details_btn.set_sensitive.assert_called_once_with(True)

    def test_details_enabled_for_single_snapshot(self):
        app = self._make_app(
            [{"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True}]
        )
        app._ds_details_btn.set_sensitive.assert_called_once_with(True)

    def test_details_enabled_for_single_hold(self):
        app = self._make_app(
            [{"type": "hold", "tag": "keep", "snapshot": "snap1", "dataset": "tank/a"}]
        )
        app._ds_details_btn.set_sensitive.assert_called_once_with(True)

    def test_details_disabled_for_volume_partition(self):
        app = self._make_app(
            [
                {
                    "type": "volume-partition",
                    "name": "loop0p1",
                    "device": "/dev/loop0p1",
                    "volume": "tank/vm-100-disk-0",
                    "fstype": "ext4",
                    "has_filesystem": True,
                    "mounted": False,
                }
            ]
        )
        app._ds_details_btn.set_sensitive.assert_called_once_with(False)

    def test_details_disabled_for_multiple_selections(self):
        app = self._make_app(
            [
                {"type": "dataset", "name": "tank/a", "mounted": True},
                {"type": "dataset", "name": "tank/b", "mounted": True},
            ]
        )
        app._ds_details_btn.set_sensitive.assert_called_once_with(False)

    def test_details_disabled_when_empty(self):
        app = self._make_app([])
        app._ds_details_btn.set_sensitive.assert_called_once_with(False)


class TestExpandSelectedDatasets(unittest.TestCase):
    """expand_selected_datasets recursively expands selected tree rows."""

    def _make_app(self, rows):
        """Build an app mock with selected *rows* [(path, name, ds_type)]."""
        app = MagicMock()
        model = MagicMock()
        nodes = {}

        def _get_iter(path):
            return nodes.setdefault(path, MagicMock())

        model.get_iter.side_effect = _get_iter

        def _get_value(node, col):
            for path, name, ds_type in rows:
                if nodes.get(path) is node:
                    return name if col == 0 else ds_type
            return ""

        model.get_value.side_effect = _get_value
        paths = [r[0] for r in rows]
        app.datasets_view.get_selection.return_value.get_selected_rows.return_value = (model, paths)
        app.datasets_search = MagicMock()
        return app, model, nodes

    @patch.object(dp.Gtk, "events_pending", return_value=False)
    @patch.object(dp, "expand_tree_recursively")
    def test_expands_each_selected_row(self, mock_expand, _mock_events):
        app, model, nodes = self._make_app(
            [
                ("0", "tank", ""),
                ("1", "backup", ""),
            ]
        )
        dp.expand_selected_datasets(app)

        self.assertEqual(mock_expand.call_count, 2)
        mock_expand.assert_any_call(app.datasets_view, model, nodes["0"])
        mock_expand.assert_any_call(app.datasets_view, model, nodes["1"])
        app.datasets_search.freeze.assert_called_once()
        app.datasets_search.thaw.assert_called_once()
        app.datasets_search.handle_expand_collapse.assert_called_once()

    @patch.object(dp.Gtk, "events_pending", return_value=False)
    @patch.object(dp, "expand_tree_recursively")
    def test_skips_placeholders_and_holds(self, mock_expand, _mock_events):
        app, model, nodes = self._make_app(
            [
                ("0", "(no holds)", ""),
                ("1", "holdtag", "hold"),
                ("2", "tank", ""),
            ]
        )
        dp.expand_selected_datasets(app)

        mock_expand.assert_called_once_with(app.datasets_view, model, nodes["2"])

    @patch.object(dp.Gtk, "events_pending", return_value=False)
    @patch.object(dp, "expand_tree_recursively")
    def test_does_nothing_when_nothing_selected(self, mock_expand, _mock_events):
        app, _, _ = self._make_app([])
        dp.expand_selected_datasets(app)

        mock_expand.assert_not_called()
        app.datasets_search.freeze.assert_not_called()

    @patch.object(dp.Gtk, "MessageDialog")
    @patch.object(dp.Gtk, "events_pending", return_value=False)
    @patch.object(dp, "expand_tree_recursively")
    def test_no_dialog_when_all_selected_are_skipped(
        self,
        mock_expand,
        _mock_events,
        mock_dialog,
    ):
        app, _, _ = self._make_app(
            [
                ("0", "(no datasets)", ""),
                ("1", "holdtag", "hold"),
            ]
        )
        dp.expand_selected_datasets(app)

        mock_expand.assert_not_called()
        mock_dialog.assert_not_called()
        app.datasets_search.freeze.assert_not_called()

    @patch.object(dp.Gtk, "events_pending", return_value=False)
    @patch.object(dp, "expand_tree_recursively")
    def test_skips_stale_paths_that_raise_valueerror(self, mock_expand, _mock_events):
        app, model, nodes = self._make_app(
            [
                ("0", "tank", ""),
                ("1", "backup", ""),
            ]
        )

        def _get_iter(path):
            if path == "0":
                raise ValueError("stale path")
            return nodes.setdefault(path, MagicMock())

        model.get_iter.side_effect = _get_iter
        dp.expand_selected_datasets(app)

        mock_expand.assert_called_once_with(app.datasets_view, model, nodes["1"])


class TestUpdateMountedStates(unittest.TestCase):
    """update_mounted_states refreshes the mounted column in place."""

    def test_updates_mounted_flags_and_colors(self):
        store = MagicMock()

        def _make_iter(name, ds_type, parent):
            it = MagicMock()
            it._row = {"name": name, "type": ds_type, "parent": parent}
            return it

        root = _make_iter("tank", "pool", None)
        ds_a = _make_iter("a", "filesystem", root)
        snap = _make_iter("@snap1", "snapshot", ds_a)
        ds_b = _make_iter("b", "filesystem", root)

        children = {root: [ds_a, ds_b], ds_a: [snap], ds_b: [], snap: []}
        siblings = {ds_a: ds_b, ds_b: None, snap: None}

        def _get_value(it, col):
            if col == 0:
                return it._row["name"]
            if col == 2:
                return it._row["type"]
            return None

        def _iter_children(it):
            return children[it][0] if children[it] else None

        def _iter_next(it):
            return siblings.get(it)

        def _iter_parent(it):
            return it._row["parent"]

        store.get_value = _get_value
        store.iter_children = _iter_children
        store.iter_next = _iter_next
        store.iter_parent = _iter_parent
        store.get_iter_first.return_value = root

        set_calls = {}

        def _set(it, *args):
            cols = dict(zip(args[::2], args[1::2]))
            set_calls[it] = cols

        store.set = _set

        repo = MagicMock()
        repo.get_property = lambda ds, prop: "yes" if ds in ("tank", "tank/a") else "no"

        app = MagicMock()
        app.datasets_store = store
        app.ctx.zfs_repository = repo

        with (
            patch.object(dp, "update_ds_button_sensitivity"),
            patch.object(dp, "get_mounted_snapshots", return_value={"tank/a@snap1"}),
        ):
            dp.update_mounted_states(app)

        self.assertTrue(set_calls[root][8])
        self.assertIsNone(set_calls[root][9])
        self.assertTrue(set_calls[ds_a][8])
        self.assertIsNone(set_calls[ds_a][9])
        self.assertTrue(set_calls[snap][8])
        self.assertIsNone(set_calls[snap][9])
        self.assertFalse(set_calls[ds_b][8])
        self.assertEqual(set_calls[ds_b][9], "#00797A")


if __name__ == "__main__":
    unittest.main()


class TestRefreshDatasetsPageSearch(unittest.TestCase):
    """refresh_datasets_page re-runs an active search after repopulating."""

    def setUp(self):
        patcher = patch.object(dp, "_release_stale_snapshot_devices")
        self._mock_release_stale = patcher.start()
        self.addCleanup(patcher.stop)

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.list_pools.return_value = [
            _FakePoolRow("tank"),
        ]
        app.datasets_store = _FakeStore()
        app.datasets_view = MagicMock()
        app.datasets_view.get_selection.return_value.get_selected_rows.return_value = (None, [])
        app.datasets_search = MagicMock()
        app.datasets_search._text = ""
        app.datasets_scrolled = MagicMock()
        app.datasets_scrolled.get_vadjustment.return_value.get_value.return_value = 0.0
        return app

    def test_refresh_reruns_active_search(self):
        app = self._make_app()
        app.datasets_search._text = "foo"
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
        ):
            dp.refresh_datasets_page(app)
        app.datasets_search._run_search.assert_called_once()

    def test_refresh_skips_search_when_entry_empty(self):
        app = self._make_app()
        app.datasets_search._text = ""
        with (
            patch.object(dp, "get_expanded_rows", return_value=set()),
            patch.object(dp, "restore_expanded_rows"),
        ):
            dp.refresh_datasets_page(app)
        app.datasets_search._run_search.assert_not_called()


class TestDatasetsContextMenu(unittest.TestCase):
    """Right-click context menu on the Datasets tree."""

    def _make_event(self, button, x=10, y=20):
        event = MagicMock()
        event.button = button
        event.x = x
        event.y = y
        return event

    def _make_treeview(self, path_selected=False, path_info=None):
        treeview = MagicMock()
        selection = MagicMock()
        selection.path_is_selected.return_value = path_selected
        treeview.get_selection.return_value = selection
        treeview.get_path_at_pos.return_value = path_info
        return treeview, selection

    def test_left_click_does_not_show_menu(self):
        treeview, _selection = self._make_treeview()
        app = MagicMock()
        result = dp._on_datasets_button_press(treeview, self._make_event(1), app)
        self.assertFalse(result)
        treeview.get_path_at_pos.assert_not_called()

    def test_right_click_without_row_does_not_show_menu(self):
        treeview, _selection = self._make_treeview(path_info=None)
        app = MagicMock()
        result = dp._on_datasets_button_press(treeview, self._make_event(3), app)
        self.assertFalse(result)

    def test_right_click_shows_send_details_menu(self):
        path_info = (MagicMock(), None, 0, 0)
        treeview, selection = self._make_treeview(path_selected=False, path_info=path_info)
        app = MagicMock()

        with patch.object(dp, "append_treeview_copy_items") as mock_append:
            result = dp._on_datasets_button_press(treeview, self._make_event(3), app)

        self.assertTrue(result)
        selection.unselect_all.assert_called_once()
        selection.select_path.assert_called_once_with(path_info[0])
        treeview.set_cursor.assert_called_once_with(path_info[0], None, False)
        dp.Gtk.Menu.assert_called_once()
        mock_append.assert_called_once_with(
            dp.Gtk.Menu.return_value,
            treeview,
            path_info,
            app=app,
            datasets_view=treeview,
        )
        menu = dp.Gtk.Menu.return_value
        menu.append.assert_any_call(dp.Gtk.SeparatorMenuItem.return_value)
        dp.Gtk.MenuItem.assert_any_call(label="Send details to log")
        menu.show_all.assert_called_once()
        menu.popup_at_pointer.assert_called_once()

    def test_send_details_to_log_warns_when_no_selection(self):
        app = MagicMock()
        app.datasets_view = MagicMock()
        with (
            patch.object(dp, "get_tree_selection_items", return_value=[]),
            patch.object(dp, "log_msg") as mock_log,
        ):
            dp._send_selection_details_to_log(app)
        mock_log.assert_called_once_with("WARN: Select an item to send details to log")

    def test_send_details_to_log_warns_on_multiple_selection(self):
        app = MagicMock()
        app.datasets_view = MagicMock()
        items = [
            {"type": "dataset", "name": "tank/data"},
            {"type": "dataset", "name": "tank/other"},
        ]
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "log_msg") as mock_log,
        ):
            dp._send_selection_details_to_log(app)
        mock_log.assert_called_once_with("WARN: Send details to log requires a single selection")

    def test_send_details_to_log_logs_dataset_details(self):
        app = MagicMock()
        app.datasets_view = MagicMock()
        app.ctx.zfs_repository.get_all_properties.return_value = {
            "type": "filesystem",
            "available": "500G",
            "used": "100G",
        }
        items = [{"type": "dataset", "name": "tank/data"}]

        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "log_msg") as mock_log,
        ):
            dp._send_selection_details_to_log(app)

        app.ctx.zfs_repository.get_all_properties.assert_called_once_with("tank/data")
        self.assertEqual(mock_log.call_count, 1)
        logged = mock_log.call_args[0][0]
        self.assertIn("INFO: Details for tank/data (dataset)", logged)
        self.assertIn("available: 500G", logged)
        self.assertIn("type: filesystem", logged)
        self.assertIn("used: 100G", logged)

    def test_send_details_to_log_logs_pool_details(self):
        app = MagicMock()
        app.datasets_view = MagicMock()
        app.ctx.zfs_repository.get_all_properties.return_value = {
            "size": "10T",
            "health": "ONLINE",
            "capacity": "50%",
        }
        items = [{"type": "pool", "name": "tank"}]

        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "log_msg") as mock_log,
        ):
            dp._send_selection_details_to_log(app)

        app.ctx.zfs_repository.get_all_properties.assert_called_once_with("tank")
        logged = mock_log.call_args[0][0]
        self.assertIn("INFO: Details for tank (dataset)", logged)
        self.assertIn("health: ONLINE", logged)
        self.assertIn("size: 10T", logged)
        self.assertIn("capacity: 50%", logged)

    def test_send_details_to_log_logs_snapshot_details(self):
        app = MagicMock()
        app.datasets_view = MagicMock()
        app.ctx.zfs_repository.get_all_properties.return_value = {
            "type": "snapshot",
            "used": "0B",
            "referenced": "50G",
        }
        items = [{"type": "snapshot", "name": "snap1", "dataset": "tank/data"}]

        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "log_msg") as mock_log,
        ):
            dp._send_selection_details_to_log(app)

        app.ctx.zfs_repository.get_all_properties.assert_called_once_with("tank/data@snap1")
        logged = mock_log.call_args[0][0]
        self.assertIn("INFO: Details for tank/data@snap1 (snapshot)", logged)
        self.assertIn("type: snapshot", logged)
        self.assertIn("used: 0B", logged)
        self.assertIn("referenced: 50G", logged)

    def test_send_details_to_log_logs_hold_details(self):
        app = MagicMock()
        app.datasets_view = MagicMock()
        items = [
            {
                "type": "hold",
                "tag": "keep",
                "snapshot": "snap1",
                "dataset": "tank/data",
            }
        ]

        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "log_msg") as mock_log,
        ):
            dp._send_selection_details_to_log(app)

        app.ctx.zfs_repository.get_all_properties.assert_not_called()
        logged = mock_log.call_args[0][0]
        self.assertIn("INFO: Details for hold 'keep' on tank/data@snap1 (hold)", logged)
        self.assertIn("tag: keep", logged)


class TestVolumeLoopButtonSensitivity(unittest.TestCase):
    """Mount/Unmount/Browse sensitivity for volumes and loop partitions."""

    # The static PAGE_SPECS tooltip set_action_tooltip restores on clear.
    _MOUNT_TOOLTIP = "Mount the selected dataset."

    def _make_app(self, items, loop_attached=None):
        app = MagicMock()
        app.datasets_view = MagicMock()
        app._ds_mount_btn._action_tooltip = self._MOUNT_TOOLTIP
        app.ctx.zfs_repository.loop_find.return_value = "/dev/loop0" if loop_attached else None
        with patch.object(dp, "get_tree_selection_items", return_value=items):
            dp.update_ds_button_sensitivity(app)
        return app

    def _volume_item(self, **kw):
        item = {
            "type": "dataset",
            "name": "tank/vm-100-disk-0",
            "zfs_type": "volume",
            "mounted": False,
        }
        item.update(kw)
        return item

    def _part_item(self, **kw):
        item = {
            "type": "volume-partition",
            "name": "loop0p1",
            "device": "/dev/loop0p1",
            "volume": "tank/vm-100-disk-0",
            "fstype": "ext4",
            "has_filesystem": True,
            "mounted": False,
        }
        item.update(kw)
        return item

    def test_unattached_volume_enables_mount(self):
        app = self._make_app([self._volume_item()], loop_attached=False)
        app.ctx.zfs_repository.loop_find.assert_called_once_with("/dev/zvol/tank/vm-100-disk-0")
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)

    def test_attached_volume_enables_unmount(self):
        app = self._make_app([self._volume_item()], loop_attached=True)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)

    def test_attached_volume_keeps_browse_disabled(self):
        """A loop-attached volume row (mounted flag set) has no browse target."""
        app = self._make_app([self._volume_item(mounted=True)], loop_attached=True)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)

    def test_unmounted_partition_with_fs_enables_mount(self):
        app = self._make_app([self._part_item()])
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)

    def test_mounted_partition_enables_browse_and_unmount(self):
        app = self._make_app([self._part_item(mounted=True)])
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_browse_btn.set_sensitive.assert_called_once_with(True)

    def test_partition_without_fs_disables_mount_and_browse(self):
        app = self._make_app([self._part_item(fstype="No filesystem", has_filesystem=False)])
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)

    def _snapshot_item(self, parent_type):
        return {
            "type": "snapshot",
            "name": "snap1",
            "dataset": "tank/vm-100-disk-0",
            "parent_type": parent_type,
            "zfs_type": "snapshot",
            "mounted": False,
        }

    def test_volume_snapshot_enables_mount(self):
        app = self._make_app([self._snapshot_item("volume")], loop_attached=False)
        app.ctx.zfs_repository.loop_find.assert_called_once_with(
            "/dev/zvol/tank/vm-100-disk-0@snap1"
        )
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(self._MOUNT_TOOLTIP)

    def test_attached_volume_snapshot_enables_unmount(self):
        app = self._make_app([self._snapshot_item("volume")], loop_attached=True)
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)

    def test_attached_volume_snapshot_keeps_browse_disabled(self):
        """A loop-attached volume snapshot row has no browse target of its own."""
        attached = self._snapshot_item("volume")
        attached["mounted"] = True
        app = self._make_app([attached], loop_attached=True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_browse_btn.set_sensitive.assert_called_once_with(False)

    def test_volume_and_its_snapshot_in_one_selection_keep_mount_enabled(self):
        app = self._make_app(
            [self._volume_item(), self._snapshot_item("volume")], loop_attached=False
        )
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(False)

    def test_filesystem_snapshot_enables_mount_and_clears_tooltip(self):
        app = self._make_app([self._snapshot_item("filesystem")])
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(self._MOUNT_TOOLTIP)

    def test_volume_plus_mixed_selection_keeps_mount_enabled(self):
        app = self._make_app(
            [
                self._volume_item(),
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
            ],
            loop_attached=False,
        )
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_unmount_btn.set_sensitive.assert_called_once_with(True)


class TestCanmountButtonSensitivity(unittest.TestCase):
    """Mount stays disabled for unmounted filesystems with canmount=off."""

    # The static PAGE_SPECS tooltip set_action_tooltip restores on clear.
    _MOUNT_TOOLTIP = "Mount the selected dataset."

    def _fs_item(self, **kw):
        item = {
            "type": "dataset",
            "name": "tank/nomount",
            "zfs_type": "filesystem",
            "mounted": False,
        }
        item.update(kw)
        return item

    def _make_app(self, items, canmount=None):
        app = MagicMock()
        app.datasets_view = MagicMock()
        app._ds_mount_btn._action_tooltip = self._MOUNT_TOOLTIP
        app.ctx.zfs_repository.loop_find.return_value = None
        values = canmount or {}
        app.ctx.zfs_repository.get_property.side_effect = lambda name, prop: values.get(name, "on")
        with patch.object(dp, "get_tree_selection_items", return_value=items):
            dp.update_ds_button_sensitivity(app)
        return app

    def test_canmount_off_disables_mount_with_tooltip(self):
        app = self._make_app([self._fs_item()], canmount={"tank/nomount": "off"})
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(
            "Datasets with canmount=off cannot be mounted"
        )

    def test_canmount_on_enables_mount(self):
        app = self._make_app([self._fs_item()], canmount={"tank/nomount": "on"})
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(self._MOUNT_TOOLTIP)

    def test_canmount_noauto_enables_mount(self):
        """noauto only blocks automatic mounts; manual Mount stays available."""
        app = self._make_app([self._fs_item()], canmount={"tank/nomount": "noauto"})
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)

    def test_pool_root_canmount_off_disables_mount(self):
        app = self._make_app(
            [{"type": "pool", "name": "tank", "zfs_type": "filesystem", "mounted": False}],
            canmount={"tank": "off"},
        )
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(
            "Datasets with canmount=off cannot be mounted"
        )

    def test_mounted_filesystem_not_queried_for_canmount(self):
        """Mounted rows cannot change the verdict, so they skip the lookup."""
        app = self._make_app([self._fs_item(mounted=True)], canmount={"tank/nomount": "off"})
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app.ctx.zfs_repository.get_property.assert_not_called()

    def test_mixed_off_and_mountable_keeps_mount_enabled(self):
        """any() semantics: Mount stays enabled for the mountable dataset."""
        app = self._make_app(
            [
                self._fs_item(),
                {"type": "dataset", "name": "tank/ok", "zfs_type": "filesystem", "mounted": False},
            ],
            canmount={"tank/nomount": "off", "tank/ok": "on"},
        )
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(self._MOUNT_TOOLTIP)

    def test_volume_not_queried_for_canmount(self):
        app = self._make_app(
            [
                {
                    "type": "dataset",
                    "name": "tank/vm-100-disk-0",
                    "zfs_type": "volume",
                    "mounted": False,
                }
            ]
        )
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app.ctx.zfs_repository.get_property.assert_not_called()


class TestLockFenceButtonSensitivity(unittest.TestCase):
    """Mount stays disabled for unmounted filesystems fenced by a dataset lock."""

    # The static PAGE_SPECS tooltip set_action_tooltip restores on clear.
    _MOUNT_TOOLTIP = "Mount the selected dataset."

    _FENCE_TOOLTIP = (
        "Held by a running operation (backup, offsite transfer, or "
        "send/receive); Mount is blocked until it finishes"
    )

    def _fs_item(self, **kw):
        item = {
            "type": "dataset",
            "name": "tank/busy",
            "zfs_type": "filesystem",
            "mounted": False,
        }
        item.update(kw)
        return item

    def _make_app(self, items, fenced, canmount=None):
        app = MagicMock()
        app.datasets_view = MagicMock()
        app._ds_mount_btn._action_tooltip = self._MOUNT_TOOLTIP
        app.ctx.zfs_repository.loop_find.return_value = None
        values = canmount or {}
        app.ctx.zfs_repository.get_property.side_effect = lambda name, prop: values.get(name, "on")
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "zlm") as mock_zlm,
        ):
            mock_zlm.check_local.side_effect = lambda name, lock_type: name not in fenced
            dp.update_ds_button_sensitivity(app)
            app._zlm_mock = mock_zlm
        return app

    def test_fenced_dataset_disables_mount_with_tooltip(self):
        app = self._make_app([self._fs_item()], fenced={"tank/busy"})
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(self._FENCE_TOOLTIP)

    def test_unfenced_dataset_enables_mount(self):
        app = self._make_app([self._fs_item()], fenced=set())
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(self._MOUNT_TOOLTIP)
        app._zlm_mock.check_local.assert_called_once_with("tank/busy", "w")

    def test_mounted_row_not_probed_for_locks(self):
        """Mounted rows cannot be fenced into the Mount action anyway."""
        app = self._make_app([self._fs_item(mounted=True)], fenced={"tank/busy"})
        app.ctx.zfs_repository.get_property.assert_not_called()
        app._zlm_mock.check_local.assert_not_called()

    def test_mixed_fenced_and_free_keeps_mount_enabled(self):
        """any() semantics: Mount stays enabled for the unfenced dataset."""
        app = self._make_app(
            [
                self._fs_item(),
                {
                    "type": "dataset",
                    "name": "tank/free",
                    "zfs_type": "filesystem",
                    "mounted": False,
                },
            ],
            fenced={"tank/busy"},
        )
        app._ds_mount_btn.set_sensitive.assert_called_once_with(True)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(self._MOUNT_TOOLTIP)

    def test_canmount_off_tooltip_takes_precedence_over_fence(self):
        """The permanent reason explains the disabled button, not the fence."""
        app = self._make_app(
            [self._fs_item()],
            fenced={"tank/busy"},
            canmount={"tank/busy": "off"},
        )
        app._ds_mount_btn.set_sensitive.assert_called_once_with(False)
        app._ds_mount_btn.set_tooltip_text.assert_called_once_with(
            "Datasets with canmount=off cannot be mounted"
        )


class TestUpdateMountedStatesVolumePartitions(unittest.TestCase):
    """update_mounted_states detects mounted loop partitions under volumes."""

    def test_partition_mounted_state_from_findmnt(self):
        store = MagicMock()

        def _make_iter(name, ds_type, parent):
            it = MagicMock()
            it._row = {"name": name, "type": ds_type, "parent": parent}
            return it

        root = _make_iter("tank", "pool", None)
        vol = _make_iter("vm-100-disk-0", "volume", root)
        part_mounted = _make_iter("loop0p1", "ext4", vol)
        part_unmounted = _make_iter("loop0p2", "xfs", vol)

        children = {
            root: [vol],
            vol: [part_mounted, part_unmounted],
            part_mounted: [],
            part_unmounted: [],
        }
        siblings = {vol: None, part_mounted: part_unmounted, part_unmounted: None}

        def _get_value(it, col):
            if col == 0:
                return it._row["name"]
            if col == 2:
                return it._row["type"]
            return None

        store.get_value = _get_value
        store.iter_children = lambda it: children[it][0] if children[it] else None
        store.iter_next = lambda it: siblings.get(it)
        store.iter_parent = lambda it: it._row["parent"]
        store.get_iter_first.return_value = root

        set_calls = {}

        def _set(it, *args):
            set_calls[it] = dict(zip(args[::2], args[1::2]))

        store.set = _set

        repo = MagicMock()
        repo.device_mountpoint = lambda dev: "/mnt/x" if dev == "/dev/loop0p1" else None

        app = MagicMock()
        app.datasets_store = store
        app.ctx.zfs_repository = repo

        with patch.object(dp, "update_ds_button_sensitivity"):
            dp.update_mounted_states(app)

        self.assertTrue(set_calls[part_mounted][8])
        self.assertFalse(set_calls[part_unmounted][8])


class TestUpdateMountedStatesVolumes(unittest.TestCase):
    """update_mounted_states derives volume rows' mounted flag from loop state."""

    # Each /dev/zvol device and the id the loop listing answers with.
    _DEVICES: ClassVar[dict[str, int]] = {"/dev/zvol/tank/vm-100-disk-0": 230 * 256 + 432}

    def _run_with_loops(self, loop_paths):
        store = MagicMock()

        def _make_iter(name, ds_type, parent):
            it = MagicMock()
            it._row = {"name": name, "type": ds_type, "parent": parent}
            return it

        root = _make_iter("tank", "pool", None)
        vol = _make_iter("vm-100-disk-0", "volume", root)

        children = {root: [vol], vol: []}
        siblings = {vol: None}

        def _get_value(it, col):
            if col == 0:
                return it._row["name"]
            if col == 2:
                return it._row["type"]
            return None

        store.get_value = _get_value
        store.iter_children = lambda it: children[it][0] if children[it] else None
        store.iter_next = lambda it: siblings.get(it)
        store.iter_parent = lambda it: it._row["parent"]
        store.get_iter_first.return_value = root

        set_calls = {}

        def _set(it, *args):
            set_calls[it] = dict(zip(args[::2], args[1::2]))

        store.set = _set

        repo = MagicMock()
        # The listing answers with device ids: for a backing file attached
        # through a /dev/zvol path, losetup names the resolved /dev/zd device.
        repo.loop_attached_backing_ids.return_value = (
            None if loop_paths is None else {self._DEVICES[path] for path in loop_paths}
        )

        app = MagicMock()
        app.datasets_store = store
        app.ctx.zfs_repository = repo

        with (
            patch.object(dp, "block_device_id", side_effect=self._DEVICES.get),
            patch.object(dp, "update_ds_button_sensitivity"),
        ):
            dp.update_mounted_states(app)

        return set_calls[vol], repo

    def test_unattached_volume_row_tinted_teal(self):
        flags, repo = self._run_with_loops(set())
        self.assertFalse(flags[8])
        self.assertEqual(flags[9], dp.UNMOUNTED_FG)
        # The volume row's state came from the loop listing, not zfs get.
        self.assertNotIn(call("tank/vm-100-disk-0", "mounted"), repo.get_property.call_args_list)

    def test_loop_attached_volume_row_untinted(self):
        flags, _repo = self._run_with_loops({"/dev/zvol/tank/vm-100-disk-0"})
        self.assertTrue(flags[8])
        self.assertIsNone(flags[9])

    def test_none_loop_listing_renders_volume_unmounted(self):
        flags, _repo = self._run_with_loops(None)
        self.assertFalse(flags[8])
        self.assertEqual(flags[9], dp.UNMOUNTED_FG)


class TestUpdateMountedStatesVolumeSnapshots(unittest.TestCase):
    """update_mounted_states derives a volume snapshot's flag from loop state."""

    _SNAP_DEV = "/dev/zvol/tank/vm-100-disk-0@snap1"
    _DEVICES: ClassVar[dict[str, int]] = {
        _SNAP_DEV: 230 * 256 + 16,
        "/dev/zvol/tank/vm-100-disk-0@snap2": 230 * 256 + 17,
    }

    def _run_with_loops(self, loop_paths, mounted_partition=None):
        store = MagicMock()

        def _make_iter(name, ds_type, parent):
            it = MagicMock()
            it._row = {"name": name, "type": ds_type, "parent": parent}
            return it

        root = _make_iter("tank", "pool", None)
        vol = _make_iter("vm-100-disk-0", "volume", root)
        snap = _make_iter("@snap1", "snapshot", vol)
        part = _make_iter("loop1p1", "ext4", snap)
        hold = _make_iter("offsite-dest", "hold", snap)
        placeholder = _make_iter("(no holds)", "", snap)

        children = {
            root: [vol],
            vol: [snap],
            snap: [part, hold, placeholder],
            part: [],
            hold: [],
            placeholder: [],
        }
        siblings = {vol: None, snap: None, part: hold, hold: placeholder, placeholder: None}

        def _get_value(it, col):
            if col == 0:
                return it._row["name"]
            if col == 2:
                return it._row["type"]
            return None

        store.get_value = _get_value
        store.iter_children = lambda it: children[it][0] if children[it] else None
        store.iter_next = lambda it: siblings.get(it)
        store.iter_parent = lambda it: it._row["parent"]
        store.get_iter_first.return_value = root

        set_calls = {}

        def _set(it, *args):
            set_calls[it._row["name"]] = dict(zip(args[::2], args[1::2]))

        store.set = _set

        repo = MagicMock()
        repo.loop_attached_backing_ids.return_value = (
            None if loop_paths is None else {self._DEVICES[path] for path in loop_paths}
        )
        repo.device_mountpoint = MagicMock(
            side_effect=lambda dev: "/mnt/x" if dev == mounted_partition else None
        )

        app = MagicMock()
        app.datasets_store = store
        app.ctx.zfs_repository = repo

        with (
            patch.object(dp, "get_mounted_snapshots", return_value=set()),
            patch.object(dp, "block_device_id", side_effect=self._DEVICES.get),
            patch.object(dp, "update_ds_button_sensitivity"),
        ):
            dp.update_mounted_states(app)

        return set_calls, repo

    def test_unattached_volume_snapshot_tinted_teal(self):
        flags, repo = self._run_with_loops(set())
        self.assertFalse(flags["@snap1"][8])
        self.assertEqual(flags["@snap1"][9], dp.UNMOUNTED_FG)
        # The row's state came from the loop listing, not from zfs get or from
        # mounted snapshots (the pool root row still asks zfs for its own).
        asked = [c.args for c in repo.get_property.call_args_list]
        self.assertNotIn(("tank/vm-100-disk-0@snap1", "mounted"), asked)
        self.assertNotIn(("tank/vm-100-disk-0", "mounted"), asked)

    def test_loop_attached_volume_snapshot_untinted(self):
        flags, _repo = self._run_with_loops({self._SNAP_DEV})
        self.assertTrue(flags["@snap1"][8])
        self.assertIsNone(flags["@snap1"][9])

    def test_another_snapshot_attached_does_not_mount_this_one(self):
        flags, _repo = self._run_with_loops({"/dev/zvol/tank/vm-100-disk-0@snap2"})
        self.assertFalse(flags["@snap1"][8])

    def test_partition_under_volume_snapshot_follows_findmnt(self):
        flags, repo = self._run_with_loops({self._SNAP_DEV}, mounted_partition="/dev/loop1p1")
        self.assertTrue(flags["loop1p1"][8])
        self.assertTrue(flags["@snap1"][8])
        # Hold rows and placeholders under a volume snapshot must never be probed
        # as /dev/<name> loop devices.
        probed = [c.args[0] for c in repo.device_mountpoint.call_args_list]
        self.assertEqual(probed, ["/dev/loop1p1"])

    def test_none_loop_listing_renders_volume_snapshot_unmounted(self):
        flags, _repo = self._run_with_loops(None)
        self.assertFalse(flags["@snap1"][8])
        self.assertEqual(flags["@snap1"][9], dp.UNMOUNTED_FG)


class TestReleaseStaleSnapshotDevices(unittest.TestCase):
    """The first tree refresh of a GUI start hides snapshot devices left exposed."""

    def setUp(self):
        # The module-level "already released" flag is process state: keep it.
        self._original = dp._snapshot_devices_released
        self.addCleanup(setattr, dp, "_snapshot_devices_released", self._original)
        dp._snapshot_devices_released = False

    def _release(self, volumes=(), reasons=None):
        """Release twice; the module's reconcile stands in for the record.

        It walks *volumes* through the lock the page hands over and reports
        *reasons* (volume to reason).
        """
        app = MagicMock()
        reasons = reasons or {}

        def _reconcile(repo, lock=None):
            for volume in volumes:
                try:
                    with lock(volume):
                        pass
                except RuntimeError:
                    pass
            return list(reasons.items())

        with (
            patch.object(dp, "reconcile_volume_snapshots", side_effect=_reconcile) as mock_run,
            patch.object(dp, "zlm") as mock_zlm,
            patch.object(dp, "log_msg") as mock_log,
        ):
            dp._release_stale_snapshot_devices(app)
            dp._release_stale_snapshot_devices(app)
        return SimpleNamespace(app=app, run=mock_run, lock=mock_zlm.lock, log=mock_log)

    def test_runs_once_per_gui_start_with_the_page_repository(self):
        run = self._release()

        run.run.assert_called_once()
        self.assertIs(run.run.call_args.args[0], run.app.ctx.zfs_repository)
        self.assertEqual(list(run.run.call_args.kwargs), ["lock"])
        run.lock.assert_not_called()
        run.log.assert_not_called()

    def test_hands_over_the_lock_managers_lock_for_each_volume(self):
        run = self._release(volumes=["tank/vm-100-disk-0"])

        run.lock.assert_called_once_with(
            "tank/vm-100-disk-0", "w", "hide snapshot devices tank/vm-100-disk-0"
        )
        run.log.assert_not_called()

    def test_each_reason_is_logged_for_its_volume(self):
        run = self._release(
            volumes=["tank/a", "tank/b"],
            reasons={"tank/a": "could not restore snapdev on tank/a"},
        )

        run.lock.assert_any_call("tank/b", "w", "hide snapshot devices tank/b")
        run.log.assert_called_once_with(
            "WARN: Could not hide the snapshot devices of tank/a: "
            "could not restore snapdev on tank/a"
        )

    def _release_for_real(self, exposures, lock_error=None):
        """Run the page function over the module's real reconcile."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        state_path = os.path.join(tmp, "snapshot-devices.json")
        zsd.save_exposures(exposures, state_path)
        app = MagicMock()
        repo = app.ctx.zfs_repository
        repo.get_property_source.return_value = ("visible", "local")
        repo.loop_attached_backing_ids.return_value = set()
        with (
            patch.object(zsd, "get_snapshot_device_exposure_path", return_value=state_path),
            patch.object(dp, "zlm") as mock_zlm,
            patch.object(dp, "log_msg") as mock_log,
        ):
            if lock_error is not None:
                mock_zlm.lock.side_effect = lock_error
            dp._release_stale_snapshot_devices(app)
        return SimpleNamespace(repo=repo, lock=mock_zlm.lock, log=mock_log, state_path=state_path)

    def test_releases_every_recorded_volume_through_the_release_path(self):
        # Each recorded volume goes through the module's own release, which
        # puts the volume's recorded setting back — inherited for one, local
        # for the other — and drops both records.
        run = self._release_for_real(
            {
                "tank/a": {"value": "hidden", "source": "default"},
                "tank/b": {"value": "hidden", "source": "local"},
            }
        )

        run.repo.inherit_property.assert_called_once_with("tank/a", "snapdev")
        run.repo.set_property.assert_called_once_with("tank/b", "snapdev", "hidden")
        run.lock.assert_any_call("tank/a", "w", "hide snapshot devices tank/a")
        run.lock.assert_any_call("tank/b", "w", "hide snapshot devices tank/b")
        run.log.assert_not_called()
        self.assertEqual(zsd.load_exposures(run.state_path), {})

    def test_a_lock_conflict_is_logged_by_holder_reason_and_keeps_the_record(self):
        run = self._release_for_real(
            {"tank/a": {"value": "hidden", "source": "default"}},
            lock_error=RuntimeError("held by a backup"),
        )

        run.repo.set_property.assert_not_called()
        run.repo.inherit_property.assert_not_called()
        run.log.assert_called_once_with(
            "WARN: Could not hide the snapshot devices of tank/a: "
            "could not lock tank/a (held by a backup)"
        )
        self.assertEqual(zsd.load_exposures(run.state_path), {"tank/a": _DEFAULT_RECORD})


class TestProfileActions(unittest.TestCase):
    """Apply Profile / Rewrite Data / Manage Profiles on the Datasets page."""

    # ---- button sensitivity -------------------------------------------------

    def _sensitivity_app(self, items, rewrite_capable=True):
        app = MagicMock()
        app.datasets_view = MagicMock()
        app.ctx.zfs_caps.supports.return_value = rewrite_capable
        with patch.object(dp, "get_tree_selection_items", return_value=items):
            dp.update_ds_button_sensitivity(app)
        return app

    def test_apply_profile_enabled_for_filesystem_dataset(self):
        app = self._sensitivity_app(
            [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True}]
        )
        app._ds_apply_profile_btn.set_sensitive.assert_called_once_with(True)

    def test_apply_profile_disabled_for_multi_select(self):
        app = self._sensitivity_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
                {"type": "dataset", "name": "tank/b", "zfs_type": "filesystem", "mounted": True},
            ]
        )
        app._ds_apply_profile_btn.set_sensitive.assert_called_once_with(False)

    def test_apply_profile_disabled_for_mixed_filesystem_and_volume(self):
        app = self._sensitivity_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
                {"type": "dataset", "name": "tank/vol0", "zfs_type": "volume", "mounted": "-"},
            ]
        )
        app._ds_apply_profile_btn.set_sensitive.assert_called_once_with(False)

    def test_apply_profile_enabled_for_pool_root(self):
        app = self._sensitivity_app(
            [{"type": "pool", "name": "tank", "zfs_type": "filesystem", "mounted": True}]
        )
        app._ds_apply_profile_btn.set_sensitive.assert_called_once_with(True)

    def test_apply_profile_disabled_with_snapshot_in_selection(self):
        app = self._sensitivity_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
                {"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True},
            ]
        )
        app._ds_apply_profile_btn.set_sensitive.assert_called_once_with(False)

    def test_apply_profile_disabled_for_empty_selection(self):
        app = self._sensitivity_app([])
        app._ds_apply_profile_btn.set_sensitive.assert_called_once_with(False)

    def test_rewrite_enabled_for_all_filesystems(self):
        app = self._sensitivity_app(
            [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True}]
        )
        app._ds_rewrite_data_btn.set_sensitive.assert_called_once_with(True)

    def test_rewrite_enabled_when_volume_selected(self):
        # A volume cannot be rewritten in place; Rewrite Data offers the
        # Migrate copy-and-swap for it, so the button stays on.
        app = self._sensitivity_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
                {"type": "dataset", "name": "tank/vol0", "zfs_type": "volume", "mounted": "-"},
            ]
        )
        app._ds_rewrite_data_btn.set_sensitive.assert_called_once_with(True)

    def test_rewrite_enabled_when_capability_missing(self):
        # No zfs rewrite on this OpenZFS: the action falls back to Migrate.
        app = self._sensitivity_app(
            [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True}],
            rewrite_capable=False,
        )
        app._ds_rewrite_data_btn.set_sensitive.assert_called_once_with(True)

    def test_rewrite_disabled_when_a_snapshot_is_selected(self):
        app = self._sensitivity_app(
            [
                {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
                {"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True},
            ]
        )
        app._ds_rewrite_data_btn.set_sensitive.assert_called_once_with(False)

    def test_manage_profiles_always_sensitive(self):
        app = self._sensitivity_app([])
        app._ds_manage_profiles_btn.set_sensitive.assert_called_once_with(True)

    # ---- on_datasets_apply_profile ------------------------------------------

    def _handler_app(self, items):
        app = MagicMock()
        app.datasets_view = MagicMock()
        app.ctx.zfs_repository.get_properties.return_value = {"compression": "lz4"}
        app.ctx.zfs_repository.pool_topology.return_value = None
        return app

    def test_apply_profile_dialog_shown_for_single_tunable_dataset(self):
        items = [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True}]
        app = self._handler_app(items)
        profile = {"applies_to": ["filesystem"], "properties": {"compression": "zstd"}}
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(
                dp, "show_apply_profile_dialog", return_value=(dp.Gtk.ResponseType.OK, "p", profile)
            ) as dialog,
            patch.object(dp, "on_apply_profile") as apply,
        ):
            dp.on_datasets_apply_profile(app)
        dialog.assert_called_once()
        passed = dialog.call_args.args[1]
        self.assertEqual([d["name"] for d in passed], ["tank/a"])
        for ds in passed:
            self.assertIn("profile_match", ds)
        apply.assert_called_once()
        self.assertEqual(apply.call_args.args, (app, passed, profile))

    def test_apply_profile_multi_selection_warns_and_shows_no_dialog(self):
        items = [
            {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
            {"type": "dataset", "name": "tank/b", "zfs_type": "filesystem", "mounted": True},
        ]
        app = self._handler_app(items)
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_apply_profile_dialog") as dialog,
            patch.object(dp, "on_apply_profile") as apply,
        ):
            with patch.object(dp, "log_msg") as log:
                dp.on_datasets_apply_profile(app)
        dialog.assert_not_called()
        apply.assert_not_called()
        self.assertTrue(any("single dataset" in str(c) for c in log.call_args_list))

    def test_apply_profile_dialog_cancel_runs_nothing(self):
        items = [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True}]
        app = self._handler_app(items)
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(
                dp,
                "show_apply_profile_dialog",
                return_value=(dp.Gtk.ResponseType.CANCEL, None, None),
            ),
            patch.object(dp, "on_apply_profile") as apply,
        ):
            dp.on_datasets_apply_profile(app)
        apply.assert_not_called()

    def test_apply_profile_pool_has_special_comes_from_repository(self):
        items = [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True}]
        app = self._handler_app(items)
        special = MagicMock(vdev_type="special", children=[])
        app.ctx.zfs_repository.pool_topology.return_value = MagicMock(
            vdev_type="pool", children=[special]
        )
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(
                dp,
                "show_apply_profile_dialog",
                return_value=(dp.Gtk.ResponseType.CANCEL, None, None),
            ) as dialog,
            patch.object(dp, "on_apply_profile"),
        ):
            dp.on_datasets_apply_profile(app)
        app.ctx.zfs_repository.pool_topology.assert_called_once_with("tank")
        self.assertTrue(dialog.call_args.args[2])

    def test_apply_profile_without_tunable_selection_warns(self):
        items = [{"type": "snapshot", "name": "snap", "dataset": "tank/a", "mounted": True}]
        app = self._handler_app(items)
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_apply_profile_dialog") as dialog,
            patch.object(dp, "on_apply_profile") as apply,
        ):
            with patch.object(dp, "log_msg") as log:
                dp.on_datasets_apply_profile(app)
        dialog.assert_not_called()
        apply.assert_not_called()
        self.assertTrue(any("apply a profile" in str(c) for c in log.call_args_list))

    def test_rewrite_data_delegates_with_tunable_selection(self):
        items = [
            {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem", "mounted": True},
            {"type": "dataset", "name": "tank/vol0", "zfs_type": "volume", "mounted": "-"},
        ]
        app = self._handler_app(items)
        fake_handoff = MagicMock()
        fake_mod = SimpleNamespace(on_rewrite_migrate_handoff=fake_handoff)
        with (
            patch.dict("sys.modules", {"rewrite_handoff": fake_mod}),
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "on_rewrite_data") as rewrite,
        ):
            dp.on_datasets_rewrite_data(app)
        rewrite.assert_called_once()
        passed = rewrite.call_args.args[1]
        self.assertEqual([d["name"] for d in passed], ["tank/a", "tank/vol0"])
        # Calling the wired fallback delegates to rewrite_handoff without
        # importing real GTK in this mock-GTK suite.
        fallback = rewrite.call_args.kwargs["fallback"]
        fallback([passed[1]], ["volumes cannot use zfs rewrite"])
        fake_handoff.assert_called_once_with(app, [passed[1]], ["volumes cannot use zfs rewrite"])

    def test_manage_profiles_opens_dialog(self):
        app = self._handler_app([])
        with patch.object(dp, "show_manage_profiles_dialog") as manager:
            dp.on_datasets_manage_profiles(app)
        manager.assert_called_once_with(app)


# ---------------------------------------------------------------------------
# Sever Clone
# ---------------------------------------------------------------------------


def _clone_volume(name="tank/proxmox/vm-310-disk-0", origin="tank/proxmox/vm-310-disk-0@base"):
    """Return a selection item for a clone zvol row."""
    return {
        "type": "dataset",
        "name": name,
        "zfs_type": "volume",
        "origin": origin,
        "mounted": False,
    }


class TestSeverCloneHelpers(unittest.TestCase):
    """VM-id parsing and clone-dataset detection for Sever Clone."""

    def test_vmid_parsed_from_vm_disk_name(self):
        self.assertEqual(dp.vmid_of_dataset("tank/proxmox/vm-310-disk-0"), "310")
        self.assertEqual(dp.vmid_of_dataset("tank/vm-7-disk-12"), "7")

    def test_vmid_none_for_non_vm_disk_names(self):
        self.assertIsNone(dp.vmid_of_dataset("tank/proxmox"))
        self.assertIsNone(dp.vmid_of_dataset("tank/proxmox/vm-310-disk-0@snap"))
        self.assertIsNone(dp.vmid_of_dataset("tank/proxmox/scratch"))

    def test_clone_volume_is_clone_dataset(self):
        self.assertTrue(dp.is_clone_dataset(_clone_volume()))

    def test_volume_without_origin_is_not_clone_dataset(self):
        self.assertFalse(
            dp.is_clone_dataset(
                {
                    "type": "dataset",
                    "name": "tank/vm-310-disk-0",
                    "zfs_type": "volume",
                    "origin": "",
                    "mounted": False,
                }
            )
        )
        self.assertFalse(
            dp.is_clone_dataset(
                {
                    "type": "dataset",
                    "name": "tank/vm-310-disk-0",
                    "zfs_type": "volume",
                    "origin": "-",
                    "mounted": False,
                }
            )
        )

    def test_cloned_filesystem_is_not_severable(self):
        self.assertFalse(
            dp.is_clone_dataset(
                {
                    "type": "dataset",
                    "name": "tank/clone-fs",
                    "zfs_type": "filesystem",
                    "origin": "tank/data@base",
                    "mounted": True,
                }
            )
        )

    def test_snapshots_and_holds_are_not_clone_datasets(self):
        self.assertFalse(
            dp.is_clone_dataset(
                {
                    "type": "snapshot",
                    "name": "base",
                    "dataset": "tank/vm-310-disk-0",
                    "origin": "tank/vm-310-disk-0@base",
                    "mounted": False,
                }
            )
        )
        self.assertFalse(dp.is_clone_dataset({"type": "hold", "tag": "keep", "mounted": False}))

    def test_row_without_zfs_type_uses_vm_disk_name(self):
        item = {
            "type": "dataset",
            "name": "tank/proxmox/vm-310-disk-0",
            "origin": "tank/proxmox/vm-310-disk-0@base",
        }
        self.assertTrue(dp.is_clone_dataset(item))
        other = {"type": "dataset", "name": "tank/proxmox/other", "origin": "tank/a@base"}
        self.assertFalse(dp.is_clone_dataset(other))

    def test_sever_clone_datasets_returns_unique_clone_names_in_order(self):
        items = [
            _clone_volume("tank/proxmox/vm-310-disk-0", "tank/proxmox/vm-310-disk-0@base"),
            {
                "type": "snapshot",
                "name": "base",
                "dataset": "tank/proxmox/vm-310-disk-0",
                "mounted": False,
            },
            _clone_volume("tank/proxmox/vm-310-disk-1", "tank/proxmox/vm-310-disk-1@base"),
            _clone_volume("tank/proxmox/vm-310-disk-0", "tank/proxmox/vm-310-disk-0@base"),
            {
                "type": "dataset",
                "name": "tank/proxmox/vm-310-disk-2",
                "zfs_type": "volume",
                "origin": "",
                "mounted": False,
            },
        ]
        self.assertEqual(
            dp.sever_clone_datasets(items),
            ["tank/proxmox/vm-310-disk-0", "tank/proxmox/vm-310-disk-1"],
        )


class TestSeverCloneSensitivity(unittest.TestCase):
    """The Sever Clone button follows the clone datasets in the selection."""

    def _make_app(self, items):
        app = MagicMock()
        app.datasets_view = MagicMock()
        with patch.object(dp, "get_tree_selection_items", return_value=items):
            dp.update_ds_button_sensitivity(app)
        return app

    def test_clone_volume_enables_sever(self):
        app = self._make_app([_clone_volume()])
        app._ds_sever_clone_btn.set_sensitive.assert_called_once_with(True)

    def test_plain_volume_disables_sever(self):
        app = self._make_app(
            [
                {
                    "type": "dataset",
                    "name": "tank/vm-310-disk-0",
                    "zfs_type": "volume",
                    "origin": "",
                    "mounted": False,
                }
            ]
        )
        app._ds_sever_clone_btn.set_sensitive.assert_called_once_with(False)

    def test_clone_among_other_rows_enables_sever(self):
        items = [
            _clone_volume(),
            {
                "type": "dataset",
                "name": "tank/data",
                "zfs_type": "filesystem",
                "origin": "",
                "mounted": True,
            },
            {"type": "snapshot", "name": "base", "dataset": "tank/data", "mounted": True},
        ]
        app = self._make_app(items)
        app._ds_sever_clone_btn.set_sensitive.assert_called_once_with(True)

    def test_empty_and_non_clone_selections_disable_sever(self):
        for items in (
            [],
            [
                {
                    "type": "pool",
                    "name": "tank",
                    "zfs_type": "filesystem",
                    "origin": "",
                    "mounted": True,
                }
            ],
            [
                {
                    "type": "snapshot",
                    "name": "base",
                    "dataset": "tank/vm-310-disk-0",
                    "parent_type": "volume",
                    "mounted": False,
                }
            ],
        ):
            with self.subTest(items=items):
                app = self._make_app(items)
                app._ds_sever_clone_btn.set_sensitive.assert_called_once_with(False)


@contextmanager
def _sever_dialog(response, typed_text):
    """Patch the Sever dialog scaffolding; yield (dialog, sever_btn, entry)."""
    dialog = MagicMock()
    sever_btn = MagicMock()
    entry = MagicMock()
    entry.get_text.return_value = typed_text
    dialog.run.return_value = response
    dialog.add_button.return_value = sever_btn
    with patch.object(dp, "create_scrolled_dialog", return_value=(dialog, MagicMock())):
        with patch.object(dp.Gtk, "Entry", return_value=entry):
            yield dialog, sever_btn, entry


class TestShowSeverCloneDialog(unittest.TestCase):
    """The typed confirmation gates the Sever button."""

    def _items(self):
        return [
            _clone_volume("tank/proxmox/vm-310-disk-0", "tank/proxmox/vm-310-disk-0@base"),
            _clone_volume("tank/proxmox/vm-310-disk-1", "tank/proxmox/vm-310-disk-1@base"),
        ]

    def test_sever_response_with_typed_word_confirms(self):
        with _sever_dialog(dp._RESPONSE_SEVER, "sever") as (_dialog, _btn, _entry):
            self.assertTrue(dp.show_sever_clone_dialog(MagicMock(), self._items()))

    def test_wrong_text_returns_false_even_on_sever_response(self):
        with _sever_dialog(dp._RESPONSE_SEVER, "severance") as (_dialog, _btn, _entry):
            self.assertFalse(dp.show_sever_clone_dialog(MagicMock(), self._items()))

    def test_cancel_returns_false(self):
        with _sever_dialog(dp.Gtk.ResponseType.CANCEL, "sever") as (_dialog, _btn, _entry):
            self.assertFalse(dp.show_sever_clone_dialog(MagicMock(), self._items()))

    def test_button_starts_insensitive_and_tracks_typing(self):
        with _sever_dialog(dp.Gtk.ResponseType.CANCEL, "") as (_dialog, sever_btn, entry):
            dp.show_sever_clone_dialog(MagicMock(), self._items())
            sever_btn.set_sensitive.assert_called_once_with(False)
            entry.get_text.return_value = "sever"
            entry.connect.call_args[0][1](entry)
            sever_btn.set_sensitive.assert_called_with(True)
            entry.get_text.return_value = "sever "
            entry.connect.call_args[0][1](entry)
            sever_btn.set_sensitive.assert_called_with(True)
            entry.get_text.return_value = "SEVER"
            entry.connect.call_args[0][1](entry)
            sever_btn.set_sensitive.assert_called_with(True)
            entry.get_text.return_value = "no"
            entry.connect.call_args[0][1](entry)
            sever_btn.set_sensitive.assert_called_with(False)

    def test_dialog_names_datasets_and_owning_vm(self):
        items = self._items()
        with (
            _sever_dialog(dp.Gtk.ResponseType.CANCEL, "sever"),
            patch.object(dp, "add_scrolled_text_view") as listing,
            patch.object(dp, "resolve_local_bin", return_value="/repo/bin/sever-vm-clone"),
        ):
            dp.show_sever_clone_dialog(MagicMock(), items)
        listing_text = listing.call_args_list[0][0][1]
        self.assertIn("tank/proxmox/vm-310-disk-0", listing_text)
        self.assertIn("tank/proxmox/vm-310-disk-1", listing_text)
        self.assertIn("tank/proxmox/vm-310-disk-0@base", listing_text)
        self.assertIn("owning VM 310", listing_text)
        # Only the selected clone datasets appear — not other disks of the VM.
        self.assertNotIn("vm-310-disk-2", listing_text)

    def test_dialog_states_stopped_vm_cutover_requirement(self):
        # The header and detail markup must name the owning VM(s) and state
        # the full-copy and stopped-VM cutover requirements, so the operator
        # cannot confirm without seeing what stopping the VM is for.
        cases = {
            "one VM": (
                [
                    _clone_volume("tank/proxmox/vm-310-disk-0"),
                    _clone_volume("tank/proxmox/vm-310-disk-1"),
                ],
                "About to sever 2 clone dataset(s) (VM 310)",
                "VM 310 must be stopped for the cutover phase",
            ),
            "two VMs": (
                [
                    _clone_volume("tank/proxmox/vm-310-disk-0"),
                    _clone_volume("tank/proxmox/vm-320-disk-0"),
                ],
                "About to sever 2 clone dataset(s) (VM 310, VM 320)",
                "VM 310 and VM 320 must be stopped for the cutover phase",
            ),
        }
        for label, (items, header_snippet, stopped_snippet) in cases.items():
            with self.subTest(selection=label):
                # A fresh Label mock isolates this dialog's set_markup calls
                # from the shared mock_gtk Label history.
                with (
                    _sever_dialog(dp.Gtk.ResponseType.CANCEL, "sever"),
                    patch.object(dp.Gtk, "Label", return_value=MagicMock()) as label_cls,
                ):
                    dp.show_sever_clone_dialog(MagicMock(), items)
                markups = [
                    args[0] for args, _kwargs in label_cls.return_value.set_markup.call_args_list
                ]
                joined = "\n".join(markups)
                self.assertIn(header_snippet, joined)
                self.assertIn(stopped_snippet, joined)
                self.assertIn("full copy", joined)


class TestBuildSeverCloneCommand(unittest.TestCase):
    """The argv points the script at the selected datasets only."""

    def test_command_lists_script_then_datasets(self):
        with patch.object(dp, "resolve_local_bin", return_value="/repo/bin/sever-vm-clone"):
            cmd = dp.build_sever_clone_command(["tank/a/vm-1-disk-0", "tank/a/vm-1-disk-1"])
        self.assertEqual(
            cmd, ["/repo/bin/sever-vm-clone", "tank/a/vm-1-disk-0", "tank/a/vm-1-disk-1"]
        )

    def test_command_falls_back_to_bare_name(self):
        with patch.object(dp, "resolve_local_bin", return_value=None):
            cmd = dp.build_sever_clone_command(["tank/a/vm-1-disk-0"])
        self.assertEqual(cmd, ["sever-vm-clone", "tank/a/vm-1-disk-0"])


class TestOnDatasetsSeverClone(unittest.TestCase):
    """Handler gating and runner wiring for Sever Clone."""

    def _app(self, items):
        app = MagicMock()
        app.datasets_view = MagicMock()
        app.dataset_runner = MagicMock()
        app.dataset_runner.running = False
        app.dataset_actions = SimpleNamespace(new_runner=lambda: app.dataset_runner)
        self._items = items
        return app

    def test_warns_when_no_clone_selected(self):
        items = [
            {
                "type": "dataset",
                "name": "tank/vm-310-disk-0",
                "zfs_type": "volume",
                "origin": "",
                "mounted": False,
            }
        ]
        app = self._app(items)
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_sever_clone_dialog") as dialog,
            patch.object(dp, "log_msg") as log,
        ):
            dp.on_datasets_sever_clone(app)
        dialog.assert_not_called()
        app.dataset_runner.set_steps.assert_not_called()
        log.assert_called_once_with("WARN: Select one or more clone datasets to sever")

    def test_cancelled_dialog_starts_nothing(self):
        items = [_clone_volume()]
        app = self._app(items)
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_sever_clone_dialog", return_value=False),
            patch.object(dp, "log_msg") as log,
        ):
            dp.on_datasets_sever_clone(app)
        app.dataset_runner.set_steps.assert_not_called()
        log.assert_called_once_with("INFO: Sever clone cancelled")

    def test_missing_tracker_refuses(self):
        from test_support import capture_logs

        items = [_clone_volume()]
        app = self._app(items)
        app.dataset_actions = None
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_sever_clone_dialog", return_value=True),
            capture_logs() as logs,
        ):
            dp.on_datasets_sever_clone(app)
        self.assertTrue(any("WARN: Dataset runner not available" in line for line in logs), logs)
        app.dataset_runner.set_steps.assert_not_called()

    def test_locked_dataset_refuses(self):
        items = [_clone_volume()]
        app = self._app(items)
        zlm_mock = MagicMock()
        zlm_mock.check_local.return_value = False
        zlm_mock.conflicting_lock_holders.return_value = []
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_sever_clone_dialog", return_value=True),
            patch.object(dp, "zlm", zlm_mock),
            patch.object(dp, "log_msg") as log,
        ):
            dp.on_datasets_sever_clone(app)
        log.assert_called_once_with(
            "WARN: cannot sever clone tank/proxmox/vm-310-disk-0: "
            "dataset is locked by another operation"
        )
        app.dataset_runner.set_steps.assert_not_called()

    def test_runs_while_another_dataset_action_is_active(self):
        """No global gate: sever clone starts even with another runner busy."""
        items = [_clone_volume()]
        app = self._app(items)
        app.dataset_runner.running = True
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_sever_clone_dialog", return_value=True),
            patch.object(dp, "resolve_local_bin", return_value="/repo/bin/sever-vm-clone"),
            patch.object(dp, "log_msg"),
        ):
            dp.on_datasets_sever_clone(app)
        app.dataset_runner.set_steps.assert_called_once()
        app.dataset_runner.start.assert_called_once()

    def test_confirmed_dialog_starts_step_with_selected_datasets_only(self):
        items = [
            _clone_volume("tank/proxmox/vm-310-disk-0", "tank/proxmox/vm-310-disk-0@base"),
            {
                "type": "snapshot",
                "name": "base",
                "dataset": "tank/proxmox/vm-310-disk-0",
                "parent_type": "volume",
                "mounted": False,
            },
            _clone_volume("tank/proxmox/vm-310-disk-1", "tank/proxmox/vm-310-disk-1@base"),
            {
                "type": "dataset",
                "name": "tank/proxmox/vm-310-disk-2",
                "zfs_type": "volume",
                "origin": "",
                "mounted": False,
            },
        ]
        app = self._app(items)
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_sever_clone_dialog", return_value=True) as dialog,
            patch.object(dp, "resolve_local_bin", return_value="/repo/bin/sever-vm-clone"),
            patch.object(dp, "refresh_datasets_page") as refresh,
            patch.object(dp, "update_ds_button_sensitivity") as sens,
            patch.object(dp, "log_msg"),
        ):
            dp.on_datasets_sever_clone(app)

        dialog.assert_called_once()
        self.assertIs(dialog.call_args.args[1], items)

        app.dataset_runner.set_steps.assert_called_once()
        step = app.dataset_runner.set_steps.call_args[0][0][0]
        self.assertEqual(
            step.command,
            [
                "/repo/bin/sever-vm-clone",
                "tank/proxmox/vm-310-disk-0",
                "tank/proxmox/vm-310-disk-1",
            ],
        )
        self.assertFalse(step.is_rsync)
        self.assertTrue(step.fatal)
        self.assertEqual(step.description, "Sever 2 clones")
        app.dataset_runner.start.assert_called_once()
        self.assertEqual(app.dataset_runner.operation_detail, "Sever clone: 2 datasets")

        on_complete = app.dataset_runner.start.call_args.kwargs["on_complete"]
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "refresh_datasets_page") as complete_refresh,
        ):
            on_complete(cancelled=False, rc=0)
        sens.assert_called_with(app)
        complete_refresh.assert_called_once_with(app)
        refresh.assert_not_called()

    def test_single_dataset_detail_and_description(self):
        items = [_clone_volume("tank/proxmox/vm-310-disk-0", "tank/proxmox/vm-310-disk-0@base")]
        app = self._app(items)
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_sever_clone_dialog", return_value=True),
            patch.object(dp, "resolve_local_bin", return_value="/repo/bin/sever-vm-clone"),
            patch.object(dp, "log_msg"),
        ):
            dp.on_datasets_sever_clone(app)
        step = app.dataset_runner.set_steps.call_args[0][0][0]
        self.assertEqual(step.description, "Sever clone tank/proxmox/vm-310-disk-0")
        self.assertEqual(
            app.dataset_runner.operation_detail, "Sever clone: tank/proxmox/vm-310-disk-0"
        )

    def test_completion_logs_outcome(self):
        items = [_clone_volume()]
        app = self._app(items)
        with (
            patch.object(dp, "get_tree_selection_items", return_value=items),
            patch.object(dp, "show_sever_clone_dialog", return_value=True),
            patch.object(dp, "resolve_local_bin", return_value="/repo/bin/sever-vm-clone"),
            patch.object(dp, "refresh_datasets_page"),
            patch.object(dp, "update_ds_button_sensitivity"),
            patch.object(dp, "log_msg"),
        ):
            dp.on_datasets_sever_clone(app)
            on_complete = app.dataset_runner.start.call_args.kwargs["on_complete"]

        from test_support import capture_logs

        def _complete(cancelled, rc):
            with (
                patch.object(dp, "refresh_datasets_page"),
                patch.object(dp, "update_ds_button_sensitivity"),
                capture_logs() as logs,
            ):
                on_complete(cancelled=cancelled, rc=rc)
            return logs

        logs = _complete(cancelled=False, rc=0)
        self.assertTrue(any("INFO: Sever clone complete" in line for line in logs))

        logs = _complete(cancelled=True, rc=None)
        self.assertTrue(any("INFO: Sever clone cancelled" in line for line in logs))

        logs = _complete(cancelled=False, rc=2)
        self.assertTrue(any("WARN: Sever clone failed (rc=2)" in line for line in logs))
        self.assertTrue(any("state file" in line for line in logs))


# ---------------------------------------------------------------------------
# Mount-order warning banner
# ---------------------------------------------------------------------------


class TestMountOrderWarning(unittest.TestCase):
    """_update_ds_mount_order_warning shows the Dashboard pointer only with findings."""

    UNREACHABLE = (
        {"name": "tank/a", "mountpoint": "/tank/a", "kind": "unreachable"},
        {"name": "tank/b", "mountpoint": "/tank/b", "kind": "unreachable"},
    )

    @staticmethod
    def _parent(name="tank"):
        return {
            "name": name,
            "mountpoint": f"/{name}",
            "kind": "unmounted_parent",
            "children": [{"name": f"{name}/a", "mountpoint": f"/{name}/a"}],
        }

    def _app(self):
        return SimpleNamespace(_ds_mount_order_warning=MagicMock())

    def _markup_for(self, findings):
        app = self._app()
        with patch.object(dp, "find_mount_order_problems", return_value=findings):
            dp._update_ds_mount_order_warning(app)
        return app._ds_mount_order_warning.set_markup.call_args.args[0]

    def test_hidden_when_no_findings(self):
        app = self._app()
        with patch.object(dp, "find_mount_order_problems", return_value=[]):
            dp._update_ds_mount_order_warning(app)
        app._ds_mount_order_warning.set_markup.assert_not_called()
        app._ds_mount_order_warning.set_visible.assert_called_once_with(False)

    def test_shown_with_count_and_dashboard_pointer(self):
        app = self._app()
        # Rows without a kind are unreachable mounts, the first finding kind.
        findings = [
            {"name": "tank/a", "mountpoint": "/tank/a"},
            {"name": "tank/b", "mountpoint": "/tank/b"},
        ]
        with patch.object(dp, "find_mount_order_problems", return_value=findings):
            dp._update_ds_mount_order_warning(app)
        label = app._ds_mount_order_warning
        markup = label.set_markup.call_args.args[0]
        self.assertIn("2 mounted datasets", markup)
        self.assertIn("Dashboard", markup)
        self.assertIn("Repair Mount Order", markup)
        label.set_visible.assert_called_once_with(True)

    def test_unreachable_mounts_keep_their_wording(self):
        self.assertEqual(
            self._markup_for(list(self.UNREACHABLE)),
            "<span foreground='#CC0000'>⚠</span> <b>Mount order problem:</b> "
            "2 mounted datasets cannot be reached through their mountpoint paths. "
            "Go to the Dashboard — its Warnings list names them, and its "
            "<b>Repair Mount Order</b> action fixes them.",
        )

    def test_singular_count_wording(self):
        app = self._app()
        with patch.object(
            dp,
            "find_mount_order_problems",
            return_value=[{"name": "tank/a", "mountpoint": "/tank/a"}],
        ):
            dp._update_ds_mount_order_warning(app)
        markup = app._ds_mount_order_warning.set_markup.call_args.args[0]
        self.assertIn("1 mounted dataset cannot", markup)
        self.assertNotIn("datasets", markup)

    def test_unmounted_parent_wording(self):
        markup = self._markup_for([self._parent()])
        self.assertIn(
            "<b>Mount order problem:</b> 1 dataset is not mounted while its children "
            "are. Go to the Dashboard",
            markup,
        )
        self.assertNotIn("cannot be reached", markup)

    def test_plural_unmounted_parent_wording(self):
        markup = self._markup_for([self._parent("tank"), self._parent("other")])
        self.assertIn("2 datasets are not mounted while their children are.", markup)

    def test_singular_unreachable_mount_wording(self):
        # One unreachable mount reads in the singular: "its mountpoint path".
        markup = self._markup_for(list(self.UNREACHABLE[:1]))
        self.assertIn(
            "<b>Mount order problem:</b> 1 mounted dataset cannot be reached through "
            "its mountpoint path. ",
            markup,
        )
        self.assertNotIn("their", markup)

    def test_both_kinds_are_stated(self):
        markup = self._markup_for([self.UNREACHABLE[0], self._parent()])
        self.assertIn(
            "1 mounted dataset cannot be reached through its mountpoint path, "
            "and 1 dataset is not mounted while its children are.",
            markup,
        )

    def test_noop_without_label(self):
        app = SimpleNamespace()
        with patch.object(dp, "find_mount_order_problems") as detector:
            dp._update_ds_mount_order_warning(app)
        detector.assert_not_called()
