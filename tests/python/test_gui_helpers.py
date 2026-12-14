"""Tests for gui_helpers.py."""

import re
import unittest
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock, patch
from unittest.mock import call as mock_call

from test_support import import_gui_fresh, mock_gtk


def _import_gui_helpers():
    """Import gui_helpers under a GTK mock so the suite needs no real gi.

    The functions exercised in this suite are pure logic; only the module
    import itself requires gi.
    """
    with mock_gtk():
        gui_helpers = import_gui_fresh("gui_helpers")

    return gui_helpers


class TestGetMountedSnapshots(unittest.TestCase):
    """get_mounted_snapshots parses mount(8) output for snapshot mount state."""

    def _run_with_mount_output(self, stdout, returncode=0):
        gui_helpers = _import_gui_helpers()

        with patch.object(
            gui_helpers.subprocess,
            "run",
            return_value=MagicMock(returncode=returncode, stdout=stdout),
        ):
            return gui_helpers.get_mounted_snapshots()

    def test_returns_empty_set_when_mount_fails(self):
        self.assertEqual(self._run_with_mount_output("", returncode=1), set())

    def test_parses_snapshot_syntax(self):
        stdout = "tank/a@snap1 on /tank/a/.zfs/snapshot/snap1 type zfs (ro)\n"
        self.assertEqual(self._run_with_mount_output(stdout), {"tank/a@snap1"})

    def test_parses_automount_path_syntax(self):
        stdout = "tank/a/.zfs/snapshot/snap1 on /tank/a/.zfs/snapshot/snap1 type zfs (ro)\n"
        self.assertEqual(self._run_with_mount_output(stdout), {"tank/a@snap1"})

    def test_ignores_non_snapshot_entries(self):
        stdout = (
            "tank/a on /tank/a type zfs (rw)\n"
            "tank/a@snap1 on /tank/a/.zfs/snapshot/snap1 type zfs (ro)\n"
        )
        self.assertEqual(self._run_with_mount_output(stdout), {"tank/a@snap1"})

    def test_returns_empty_set_when_command_missing(self):
        gui_helpers = _import_gui_helpers()

        with patch.object(gui_helpers.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(gui_helpers.get_mounted_snapshots(), set())


class TestLoadDatasetChildren(unittest.TestCase):
    """load_dataset_children derives each row's mounted flag the way the page does."""

    _VOLUME = "tank/vm-100-disk-0"
    _SNAP = f"{_VOLUME}@snap1"
    # Device id of each device the loop listing can name (the ids a block
    # device carries on a real host, where the listing names /dev/zdN).
    _DEVICES: ClassVar[dict[str, int]] = {
        f"/dev/zvol/{_SNAP}": 230 * 256 + 16,
        f"/dev/zvol/{_VOLUME}/child": 230 * 256 + 31,
    }

    class _Store:
        """A tree store that keeps every appended row by its name."""

        def __init__(self, parent_type):
            self.parent_type = parent_type
            self.rows = {}

        def get_value(self, _iter, column):
            assert column == 2
            return self.parent_type

        def append(self, _parent, row):
            self.rows[row[0]] = row
            return MagicMock()

    def _run(self, parent_type, attached_ids, mounted_snaps=frozenset()):
        gui_helpers = _import_gui_helpers()
        repo = MagicMock()
        repo.list_snapshots.return_value = [
            SimpleNamespace(
                name=self._SNAP,
                creation="-",
                ds_type="snapshot",
                used="-",
                avail="-",
                refer="-",
                clones="-",
            )
        ]
        repo.list_datasets.return_value = [
            SimpleNamespace(
                name=f"{self._VOLUME}/child",
                creation="-",
                ds_type="volume",
                used="-",
                avail="-",
                refer="-",
                origin="-",
                mounted="-",
            )
        ]
        repo.loop_attached_backing_ids.return_value = attached_ids
        store = self._Store(parent_type)
        with (
            patch.object(gui_helpers, "get_mounted_snapshots", return_value=set(mounted_snaps)),
            patch.object(gui_helpers, "block_device_id", side_effect=self._DEVICES.get),
        ):
            gui_helpers.load_dataset_children(store, MagicMock(), self._VOLUME, repo=repo)
        return store.rows

    def test_volume_snapshot_row_is_mounted_while_its_loop_is_attached(self):
        rows = self._run("volume", {self._DEVICES[f"/dev/zvol/{self._SNAP}"]})

        self.assertTrue(rows["@snap1"][8])
        # Another volume under the same parent is judged by its own device.
        self.assertFalse(rows["child"][8])

    def test_volume_snapshot_row_is_unmounted_with_nothing_attached(self):
        rows = self._run("volume", set())

        self.assertFalse(rows["@snap1"][8])

    def test_unreadable_loop_listing_leaves_a_volume_snapshot_unmounted(self):
        rows = self._run("volume", None)

        self.assertFalse(rows["@snap1"][8])

    def test_filesystem_snapshot_row_follows_the_mount_listing(self):
        mounted = self._run("filesystem", set(), mounted_snaps={self._SNAP})
        self.assertTrue(mounted["@snap1"][8])

        # A loop attached to that device is not what mounts a filesystem's
        # snapshot: the mount listing alone decides.
        not_mounted = self._run("filesystem", {self._DEVICES[f"/dev/zvol/{self._SNAP}"]})
        self.assertFalse(not_mounted["@snap1"][8])


class TestAddVarRow(unittest.TestCase):
    """add_var_row builds label + input rows with optional scroll blocking."""

    def test_block_scroll_true_connects_scroll_event_handler(self):
        """A ComboBox created with block_scroll=True suppresses widget scroll."""
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                grid = MagicMock()
                widgets = {}
                gui_helpers.add_var_row(
                    grid,
                    row=0,
                    key="doincrementals",
                    variables={"doincrementals": "Y"},
                    widgets_dict=widgets,
                    yn_vars={"doincrementals"},
                    block_scroll=True,
                )

        widget = widgets["doincrementals"]
        handler = None
        for call in widget.connect.call_args_list:
            if call.args[0] == "scroll-event":
                handler = call.args[1]
                break
        self.assertIsNotNone(handler)

        event = MagicMock()
        result = handler(widget, event)
        widget.stop_emission_by_name.assert_called_once_with("scroll-event")
        self.assertFalse(result)

    def test_block_scroll_false_does_not_connect_scroll_event(self):
        """A ComboBox created with block_scroll=False has no scroll guard."""
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                grid = MagicMock()
                widgets = {}
                gui_helpers.add_var_row(
                    grid,
                    row=0,
                    key="doincrementals",
                    variables={"doincrementals": "Y"},
                    widgets_dict=widgets,
                    yn_vars={"doincrementals"},
                    block_scroll=False,
                )

        widget = widgets["doincrementals"]
        for call in widget.connect.call_args_list:
            self.assertNotEqual(call.args[0], "scroll-event")

    def test_tooltip_set_on_label_and_widget(self):
        """The tooltip lands on the input widget, not just the label."""
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                grid = MagicMock()
                widgets = {}
                gui_helpers.add_var_row(
                    grid,
                    row=0,
                    key="includes",
                    variables={"includes": "tank/*"},
                    widgets_dict=widgets,
                    tooltip="Dataset pattern this step visits",
                )

        widgets["includes"].set_tooltip_text.assert_called_once_with(
            "Dataset pattern this step visits"
        )
        gtk_mock.Label.return_value.set_tooltip_text.assert_called_once_with(
            "Dataset pattern this step visits"
        )

    def test_no_tooltip_leaves_widget_untouched(self):
        """Without a tooltip, neither the label nor the widget gets one."""
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                grid = MagicMock()
                widgets = {}
                gui_helpers.add_var_row(
                    grid,
                    row=0,
                    key="includes",
                    variables={},
                    widgets_dict=widgets,
                )

        widgets["includes"].set_tooltip_text.assert_not_called()
        gtk_mock.Label.return_value.set_tooltip_text.assert_not_called()


class TestSetColumnHeaderTooltip(unittest.TestCase):
    """set_column_header_tooltip puts the tooltip on the header label."""

    def test_sets_tooltip_label_and_widget_on_column(self):
        """The header label carries the tooltip and becomes the column widget."""
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                col = MagicMock()
                gui_helpers.set_column_header_tooltip(col, "Wear/Test", "Wear or test state")

        gtk_mock.Label.assert_called_once_with(label="Wear/Test")
        header = gtk_mock.Label.return_value
        header.set_tooltip_text.assert_called_once_with("Wear or test state")
        header.show_all.assert_called_once()
        col.set_widget.assert_called_once_with(header)

    def test_label_arms_header_button_on_realize(self):
        """The label connects realize so it can arm the full-width button."""
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                col = MagicMock()
                gui_helpers.set_column_header_tooltip(col, "Wear/Test", "Wear or test state")

        header = gtk_mock.Label.return_value
        header.connect.assert_called_once_with("realize", gui_helpers._on_header_label_realize)


class TestComboText(unittest.TestCase):
    def test_str_passes_through_and_anything_else_reads_empty(self):
        gui_helpers = _import_gui_helpers()
        for answer, expected in (
            ("pool2", "pool2"),
            ("", ""),
            (None, ""),
            (MagicMock(), ""),
            (7, ""),
        ):
            with self.subTest(answer=answer):
                combo = MagicMock()
                combo.get_active_text.return_value = answer
                self.assertEqual(gui_helpers.combo_text(combo), expected)


class TestOnHeaderLabelRealize(unittest.TestCase):
    """_on_header_label_realize arms the enclosing header button."""

    def test_arms_button_with_labels_tooltip(self):
        """The button ancestor receives the label's tooltip text."""
        gui_helpers = _import_gui_helpers()
        label = MagicMock()
        label.get_tooltip_text.return_value = "Wear or test state"
        button = MagicMock()
        label.get_ancestor.return_value = button

        gui_helpers._on_header_label_realize(label)

        label.get_ancestor.assert_called_once_with(gui_helpers.Gtk.Button)
        button.set_tooltip_text.assert_called_once_with("Wear or test state")

    def test_no_button_ancestor_is_a_noop(self):
        """Without a button ancestor there is nothing to arm."""
        gui_helpers = _import_gui_helpers()
        label = MagicMock()
        label.get_tooltip_text.return_value = "Wear or test state"
        label.get_ancestor.return_value = None

        gui_helpers._on_header_label_realize(label)

        label.get_tooltip_text.assert_not_called()
        label.get_ancestor.assert_called_once_with(gui_helpers.Gtk.Button)


class TestAttachCellTooltips(unittest.TestCase):
    """attach_cell_tooltips wires the shared handler with store and offset."""

    def test_connects_handler_with_default_offset(self):
        gui_helpers = _import_gui_helpers()
        view = MagicMock()
        store = MagicMock()
        gui_helpers.attach_cell_tooltips(view, store)
        view.set_has_tooltip.assert_called_once_with(True)
        view.connect.assert_called_once_with(
            "query-tooltip", gui_helpers._on_cell_query_tooltip, store, 0, None
        )

    def test_connects_handler_with_explicit_offset(self):
        gui_helpers = _import_gui_helpers()
        view = MagicMock()
        store = MagicMock()
        gui_helpers.attach_cell_tooltips(view, store, 1)
        view.connect.assert_called_once_with(
            "query-tooltip", gui_helpers._on_cell_query_tooltip, store, 1, None
        )

    def test_connects_handler_with_column_map(self):
        """A column_map rides along in place of the offset arithmetic."""
        gui_helpers = _import_gui_helpers()
        view = MagicMock()
        store = MagicMock()
        gui_helpers.attach_cell_tooltips(view, store, column_map=[0, 10, 1])
        view.connect.assert_called_once_with(
            "query-tooltip",
            gui_helpers._on_cell_query_tooltip,
            store,
            0,
            [0, 10, 1],
        )


class TestCellQueryTooltipColumnMap(unittest.TestCase):
    """column_map routes visible positions to store columns, None skips."""

    def _make_view(self, hovered_index):
        """A view whose hover hit lands on visible column *hovered_index*."""
        view = MagicMock()
        view.convert_widget_to_bin_window_coords.return_value = (3, 4)
        hovered = MagicMock(name="hovered-column")
        view.get_path_at_pos.return_value = (
            MagicMock(name="path"),
            hovered,
            5,
            9,
        )
        columns = [MagicMock(name=f"col{i}") for i in range(hovered_index + 1)]
        columns[hovered_index] = hovered
        view.get_columns.return_value = columns
        return view

    def test_mapped_column_reads_the_named_store_column(self):
        gui_helpers = _import_gui_helpers()
        store = MagicMock(name="store")
        store.__getitem__.return_value = ["pool0", True, "ONLINE"]
        view = self._make_view(hovered_index=0)
        path = view.get_path_at_pos.return_value[0]

        with patch.object(gui_helpers, "_cell_text_fits", return_value=False):
            shown = gui_helpers._on_cell_query_tooltip(
                view, 3, 4, False, MagicMock(), store, 0, [2, None, 0]
            )

        self.assertTrue(shown)
        store.__getitem__.assert_called_once_with(path)

    def test_none_entry_never_tooltips(self):
        gui_helpers = _import_gui_helpers()
        store = MagicMock(name="store")
        view = self._make_view(hovered_index=1)

        shown = gui_helpers._on_cell_query_tooltip(
            view, 3, 4, False, MagicMock(), store, 0, [2, None, 0]
        )

        self.assertFalse(shown)
        store.__getitem__.assert_not_called()

    def test_position_beyond_the_map_never_tooltips(self):
        """A visible column without a map entry shows nothing."""
        gui_helpers = _import_gui_helpers()
        store = MagicMock(name="store")
        view = self._make_view(hovered_index=2)

        shown = gui_helpers._on_cell_query_tooltip(
            view, 3, 4, False, MagicMock(), store, 0, [2, None]
        )

        self.assertFalse(shown)
        store.__getitem__.assert_not_called()


class _FakeIter:
    """Minimal stand-in for Gtk.TextIter; records its character offset."""

    def __init__(self, offset):
        self.offset = offset


class _FakeTextBuffer:
    """String-backed stand-in for Gtk.TextBuffer recording tag operations."""

    def __init__(self, text=""):
        self.text = text
        self.applied = []  # (tag, start_offset, end_offset)
        self.removed = []  # (tag, start_offset, end_offset)
        self._next_tag = 0

    def set_text(self, text):
        self.text = text

    def append(self, text):
        self.text += text

    def create_tag(self, _name, **_props):
        self._next_tag += 1
        return self._next_tag

    def get_start_iter(self):
        return _FakeIter(0)

    def get_end_iter(self):
        return _FakeIter(len(self.text))

    def get_char_count(self):
        return len(self.text)

    def get_text(self, start, end, _include_hidden_chars):
        return self.text[start.offset : end.offset]

    def get_iter_at_offset(self, offset):
        return _FakeIter(offset)

    def apply_tag(self, tag, start, end):
        self.applied.append((tag, start.offset, end.offset))

    def remove_tag(self, tag, start, end):
        self.removed.append((tag, start.offset, end.offset))

    def create_mark(self, _name, iter_, _left_gravity):
        return _FakeIter(iter_.offset)

    def delete_mark(self, _mark):
        pass


class TestTextViewSearch(unittest.TestCase):
    """TextViewSearch finds, highlights, and navigates matches by offset.

    Matches must be stored as character offsets, not Gtk.TextIter copies:
    GTK invalidates every outstanding TextIter on any buffer mutation, which
    silently disabled Previous/Next once a running log appended new text.
    """

    TEXT = (
        "alpha needle one\n"
        + "filler line\n" * 20
        + "beta NEEDLE two\n"
        + "filler line\n" * 20
        + "gamma needle three\n"
    )

    def _make_search(self, text=None):
        buffer = _FakeTextBuffer(self.TEXT if text is None else text)
        view = MagicMock()
        view.get_buffer.return_value = buffer
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                search = gui_helpers.TextViewSearch(view)
        search.entry.get_text.return_value = "needle"
        return search, buffer, view

    def _expected_offsets(self, text):
        return [(m.start(), m.end()) for m in re.finditer("needle", text, re.IGNORECASE)]

    def test_matches_stored_as_int_offsets(self):
        search, _buffer, _view = self._make_search()
        search.search()
        self.assertEqual(search.matches, self._expected_offsets(self.TEXT))
        for match in search.matches:
            self.assertTrue(all(isinstance(o, int) for o in match))

    def test_highlights_every_match_and_marks_first_current(self):
        search, buffer, _view = self._make_search()
        search.search()
        highlighted = [tuple(span) for tag, *span in buffer.applied if tag == search.tag_highlight]
        self.assertEqual(highlighted, self._expected_offsets(self.TEXT))
        current = [tuple(span) for tag, *span in buffer.applied if tag == search.tag_current]
        self.assertEqual(current, [self._expected_offsets(self.TEXT)[0]])

    def test_navigate_next_and_previous_updates_counter(self):
        search, _buffer, view = self._make_search()
        search.search()
        search.navigate(1)
        self.assertEqual(search.current, 1)
        search.counter.set_text.assert_called_with("2 / 3")
        self.assertTrue(view.scroll_to_mark.called)
        search.navigate(-1)
        self.assertEqual(search.current, 0)
        search.counter.set_text.assert_called_with("1 / 3")

    def test_navigate_wraps_at_both_ends(self):
        search, _buffer, _view = self._make_search()
        search.search()
        search.navigate(-1)
        self.assertEqual(search.current, 2)
        search.counter.set_text.assert_called_with("3 / 3")
        search.navigate(1)
        self.assertEqual(search.current, 0)
        search.counter.set_text.assert_called_with("1 / 3")

    def test_navigate_survives_buffer_append(self):
        """Appending text (live log tail) must not break Previous/Next."""
        search, buffer, _view = self._make_search()
        search.search()
        buffer.append("delta needle four\n")
        search.navigate(1)
        self.assertEqual(search.current, 1)
        search.counter.set_text.assert_called_with("2 / 3")
        search.navigate(1)
        search.counter.set_text.assert_called_with("3 / 3")

    def test_refresh_finds_new_matches_without_scrolling(self):
        search, buffer, view = self._make_search()
        search.search()
        view.scroll_to_mark.reset_mock()
        first_offset = search.matches[0][0]
        buffer.append("delta needle four\n")
        search.refresh()
        self.assertEqual(len(search.matches), 4)
        self.assertEqual(search.matches[search.current][0], first_offset)
        search.counter.set_text.assert_called_with("1 / 4")
        view.scroll_to_mark.assert_not_called()

    def test_refresh_without_query_is_noop(self):
        search, _buffer, view = self._make_search()
        search.entry.get_text.return_value = ""
        search.refresh()
        self.assertEqual(search.matches, [])
        view.scroll_to_mark.assert_not_called()

    def test_refresh_reports_zero_matches_when_text_was_replaced(self):
        """Re-rendered viewers rely on refresh as a full resync.

        When the hosting buffer is rebuilt (short-prefix toggle, level
        filter) the old matches may be gone entirely: the counter must
        say so and no stale current match may survive.
        """
        search, buffer, view = self._make_search()
        search.search()
        view.scroll_to_mark.reset_mock()
        buffer.text = "no matches remain here"
        search.refresh()
        self.assertEqual(search.matches, [])
        self.assertEqual(search.current, -1)
        search.counter.set_text.assert_called_with("0 matches")
        view.scroll_to_mark.assert_not_called()

    def test_search_without_matches_reports_zero(self):
        search, _buffer, _view = self._make_search()
        search.entry.get_text.return_value = "zzz"
        search.search()
        self.assertEqual(search.matches, [])
        search.counter.set_text.assert_called_with("0 matches")

    def test_empty_query_clears_state(self):
        search, _buffer, _view = self._make_search()
        search.search()
        search.entry.get_text.return_value = ""
        search.search()
        self.assertEqual(search.matches, [])
        self.assertEqual(search.current, -1)
        search.counter.set_text.assert_called_with("")

    def test_navigate_without_matches_is_noop(self):
        search, _buffer, view = self._make_search()
        search.entry.get_text.return_value = "zzz"
        search.search()
        view.scroll_to_mark.reset_mock()
        search.navigate(1)
        view.scroll_to_mark.assert_not_called()

    def test_offsets_clamped_after_buffer_truncation(self):
        """Offsets beyond the buffer end (after truncation) must not error."""
        search, buffer, _view = self._make_search()
        search.search()
        buffer.set_text(buffer.text[-20:])
        search.navigate(1)
        self.assertEqual(search.current, 1)
        search.counter.set_text.assert_called_with("2 / 3")


class _FakeValueEntry:
    """Entry-like fake returning a fixed string value."""

    def __init__(self, value):
        self._value = value

    def get_text(self):
        return self._value


class _FakeValueCombo(_FakeValueEntry):
    """ComboBoxText-like fake returning a fixed string value."""

    def get_active_text(self):
        return self._value


class TestStyleExpanderLabel(unittest.TestCase):
    """style_expander_label colors the label orange for non-default state."""

    def _run(self, non_default):
        gui_helpers = _import_gui_helpers()

        expander = MagicMock()
        gui_helpers.style_expander_label(expander, "Advanced", non_default)
        return expander.get_label_widget.return_value.set_markup.call_args[0][0]

    def test_orange_markup_when_non_default(self):
        self.assertEqual(
            self._run(True),
            '<span foreground="orange"><b>Advanced</b></span>',
        )

    def test_plain_bold_markup_when_default(self):
        self.assertEqual(self._run(False), "<b>Advanced</b>")

    def test_missing_label_widget_is_noop(self):
        gui_helpers = _import_gui_helpers()

        expander = MagicMock()
        expander.get_label_widget.return_value = None
        gui_helpers.style_expander_label(expander, "Advanced", True)


class _FakeStyleContext:
    """Records style classes added to / removed from a widget."""

    def __init__(self):
        self.classes = set()

    def add_class(self, name):
        self.classes.add(name)

    def remove_class(self, name):
        self.classes.discard(name)


class _FakeStyledWidget:
    """Widget fake exposing a recording style context."""

    def __init__(self, style_context=None):
        self._style_context = style_context if style_context is not None else _FakeStyleContext()

    def get_style_context(self):
        return self._style_context


class TestStyleWidgetValueNondefault(unittest.TestCase):
    """style_widget_value_nondefault toggles the orange CSS class."""

    def _run(self, widget, non_default):
        gui_helpers = _import_gui_helpers()
        with patch.object(gui_helpers, "ensure_nondefault_css"):
            gui_helpers.style_widget_value_nondefault(widget, non_default)
        return gui_helpers, widget

    def test_adds_class_when_non_default(self):
        gui_helpers, widget = self._run(_FakeStyledWidget(), True)
        self.assertIn(gui_helpers.NON_DEFAULT_VALUE_CLASS, widget.get_style_context().classes)

    def test_removes_class_when_default(self):
        gui_helpers, widget = self._run(_FakeStyledWidget(), False)
        self.assertNotIn(gui_helpers.NON_DEFAULT_VALUE_CLASS, widget.get_style_context().classes)

    def test_toggle_back_removes_class(self):
        gui_helpers, widget = self._run(_FakeStyledWidget(), True)
        self._run(widget, False)
        self.assertNotIn(gui_helpers.NON_DEFAULT_VALUE_CLASS, widget.get_style_context().classes)

    def test_widget_without_style_context_is_noop(self):
        gui_helpers = _import_gui_helpers()
        with patch.object(gui_helpers, "ensure_nondefault_css"):
            gui_helpers.style_widget_value_nondefault(_FakeValueEntry("x"), True)

    def test_none_style_context_is_noop(self):
        gui_helpers = _import_gui_helpers()
        with patch.object(gui_helpers, "ensure_nondefault_css"):
            gui_helpers.style_widget_value_nondefault(_FakeStyledWidget(None), True)


class TestStyleVarWidgetsNondefault(unittest.TestCase):
    """style_var_widgets_nondefault styles each widget and reports any diff."""

    @staticmethod
    def _styled_value_widget(value):
        """_FakeStyledWidget that reports *value* as an Entry/Combo value."""
        widget = _FakeStyledWidget()
        widget.get_text = lambda: value
        widget.get_active_text = lambda: value
        return widget

    def test_all_default_returns_false_and_no_classes(self):
        gui_helpers = _import_gui_helpers()
        widgets = {
            "includes": self._styled_value_widget(""),
            "doincrementals": self._styled_value_widget("Y"),
        }
        defaults = {"includes": "", "doincrementals": "Y"}

        with patch.object(gui_helpers, "ensure_nondefault_css"):
            result = gui_helpers.style_var_widgets_nondefault(widgets, defaults)

        self.assertFalse(result)
        for widget in widgets.values():
            self.assertNotIn(
                gui_helpers.NON_DEFAULT_VALUE_CLASS, widget.get_style_context().classes
            )

    def test_differing_entry_styles_only_that_widget(self):
        gui_helpers = _import_gui_helpers()
        widgets = {key: _FakeStyledWidget() for key in ("includes", "doincrementals")}
        widgets["includes"].get_text = lambda: "vm-"
        widgets["includes"].get_active_text = lambda: None
        widgets["doincrementals"].get_active_text = lambda: "Y"
        widgets["doincrementals"].get_text = lambda: ""
        defaults = {"includes": "", "doincrementals": "Y"}

        with patch.object(gui_helpers, "ensure_nondefault_css"):
            result = gui_helpers.style_var_widgets_nondefault(widgets, defaults)

        self.assertTrue(result)
        self.assertIn(
            gui_helpers.NON_DEFAULT_VALUE_CLASS, widgets["includes"].get_style_context().classes
        )
        self.assertNotIn(
            gui_helpers.NON_DEFAULT_VALUE_CLASS,
            widgets["doincrementals"].get_style_context().classes,
        )

    def test_reverting_value_removes_class(self):
        gui_helpers = _import_gui_helpers()
        widgets = {"includes": _FakeStyledWidget()}
        defaults = {"includes": ""}

        with patch.object(gui_helpers, "ensure_nondefault_css"):
            widgets["includes"].get_text = lambda: "vm-"
            gui_helpers.style_var_widgets_nondefault(widgets, defaults)
            widgets["includes"].get_text = lambda: ""
            result = gui_helpers.style_var_widgets_nondefault(widgets, defaults)

        self.assertFalse(result)
        self.assertNotIn(
            gui_helpers.NON_DEFAULT_VALUE_CLASS, widgets["includes"].get_style_context().classes
        )


class _FakeFontStyleContext(_FakeStyleContext):
    """Style-context fake that also records CSS providers."""

    def __init__(self):
        super().__init__()
        self.providers = []

    def add_provider(self, provider, _priority):
        self.providers.append(provider)

    def remove_provider(self, provider):
        if provider in self.providers:
            self.providers.remove(provider)


def _font_widget():
    """Widget fake with a provider-recording style context."""
    return _FakeStyledWidget(_FakeFontStyleContext())


class TestLogFontController(unittest.TestCase):
    """LogFontController applies relative font steps and persists them."""

    def _controller(self, widget=None, config=None, state_key="info_log"):
        gui_helpers = _import_gui_helpers()
        return gui_helpers.LogFontController(
            widget if widget is not None else _font_widget(), config, state_key
        )

    def test_css_strings(self):
        gui_helpers = _import_gui_helpers()
        self.assertEqual(
            gui_helpers.log_font_css(2, 10.0),
            f".{gui_helpers.LOG_FONT_CSS_CLASS} {{ font-size: 13pt; }}",
        )
        self.assertEqual(
            gui_helpers.log_font_css(-4, 10.0),
            f".{gui_helpers.LOG_FONT_CSS_CLASS} {{ font-size: 4pt; }}",
        )
        self.assertEqual(
            gui_helpers.log_font_css(-1, 10.0),
            f".{gui_helpers.LOG_FONT_CSS_CLASS} {{ font-size: 8.5pt; }}",
        )

    def test_default_step_has_no_css(self):
        controller = self._controller()
        self.assertEqual(controller.steps, 0)
        self.assertEqual(controller.css(), "")

    def test_larger_smaller_and_reset_move_steps(self):
        controller = self._controller()
        self.assertEqual(controller.larger(), 1)
        self.assertEqual(controller.smaller(), 0)
        self.assertEqual(controller.smaller(), -1)
        self.assertEqual(controller.reset(), 0)

    def test_steps_clamped_to_range(self):
        gui_helpers = _import_gui_helpers()
        controller = self._controller()
        self.assertEqual(controller.set_steps(99), gui_helpers.LOG_FONT_MAX_STEPS)
        self.assertEqual(controller.set_steps(-99), gui_helpers.LOG_FONT_MIN_STEPS)
        self.assertEqual(controller.larger(), gui_helpers.LOG_FONT_MIN_STEPS + 1)

    def test_provider_lifecycle_on_style_context(self):
        gui_helpers = _import_gui_helpers()
        widget = _font_widget()
        controller = gui_helpers.LogFontController(widget)
        ctx = widget.get_style_context()

        # Real GTK returns a fresh CssProvider per call; make the mock do too.
        with patch.object(gui_helpers, "Gtk") as gtk_mock:
            gtk_mock.CssProvider.side_effect = MagicMock

            controller.set_steps(2, persist=False)
            self.assertIn(gui_helpers.LOG_FONT_CSS_CLASS, ctx.classes)
            self.assertEqual(len(ctx.providers), 1)
            first = ctx.providers[0]

            controller.set_steps(3, persist=False)
            self.assertEqual(len(ctx.providers), 1)
            self.assertIsNot(ctx.providers[0], first)

            controller.set_steps(0, persist=False)
            self.assertNotIn(gui_helpers.LOG_FONT_CSS_CLASS, ctx.classes)
            self.assertEqual(ctx.providers, [])

    def test_persist_writes_ui_state(self):
        gui_helpers = _import_gui_helpers()
        config = {"ui_state": {}}
        controller = gui_helpers.LogFontController(_font_widget(), config, "logs_viewer")
        with patch("backup_config.save_ui_state") as save:
            controller.set_steps(2)
        save.assert_called_once_with(config, {"font_sizes": {"logs_viewer": 2}})

    def test_no_persist_without_config(self):
        gui_helpers = _import_gui_helpers()
        controller = gui_helpers.LogFontController(_font_widget())
        with patch("backup_config.save_ui_state") as save:
            controller.set_steps(1)
        save.assert_not_called()

    def test_base_pt_read_from_theme_font(self):
        gui_helpers = _import_gui_helpers()

        class _FontContext(_FakeStyleContext):
            def get_font(self, _state):
                return type("Desc", (), {"get_size": lambda _self: 11 * 1024})()

        widget = _FakeStyledWidget(_FontContext())
        with patch.object(gui_helpers, "Pango", type("P", (), {"SCALE": 1024})):
            controller = gui_helpers.LogFontController(widget)
        self.assertEqual(controller.base_pt, 11.0)

    def test_base_pt_fallback_without_style_context(self):
        gui_helpers = _import_gui_helpers()
        controller = gui_helpers.LogFontController(object())
        self.assertEqual(controller.base_pt, gui_helpers.LOG_FONT_FALLBACK_PT)


class TestLogFontRestore(unittest.TestCase):
    """restore_log_font_scale applies saved steps without re-persisting."""

    def _app(self, font_sizes):
        return type("App", (), {"config": {"ui_state": {"font_sizes": font_sizes}}})()

    def test_restore_applies_saved_steps(self):
        gui_helpers = _import_gui_helpers()
        app = self._app({"info_log": 2})
        widget = _font_widget()
        gui_helpers.restore_log_font_scale(app, widget, "info_log")
        controller = app._log_font_controllers["info_log"]
        self.assertEqual(controller.steps, 2)
        self.assertIs(controller.widget, widget)
        # restore must not rewrite the config
        self.assertEqual(app.config["ui_state"], {"font_sizes": {"info_log": 2}})

    def test_restore_without_saved_entry_stays_default(self):
        gui_helpers = _import_gui_helpers()
        app = self._app({})
        gui_helpers.restore_log_font_scale(app, _font_widget(), "logs_viewer")
        self.assertEqual(app._log_font_controllers["logs_viewer"].steps, 0)

    def test_restore_without_config_is_noop(self):
        gui_helpers = _import_gui_helpers()
        app = type("App", (), {"config": None})()
        gui_helpers.restore_log_font_scale(app, _font_widget(), "info_log")
        self.assertFalse(hasattr(app, "_log_font_controllers"))

    def test_controller_reused_for_same_widget(self):
        gui_helpers = _import_gui_helpers()
        app = self._app({})
        widget = _font_widget()
        first = gui_helpers.get_log_font_controller(app, "info_log", widget)
        again = gui_helpers.get_log_font_controller(app, "info_log", widget)
        self.assertIs(first, again)

    def test_controller_recreated_for_new_widget(self):
        gui_helpers = _import_gui_helpers()
        app = self._app({})
        first = gui_helpers.get_log_font_controller(app, "info_log", _font_widget())
        second = gui_helpers.get_log_font_controller(app, "info_log", _font_widget())
        self.assertIsNot(first, second)


class TestCreateMenuBar(unittest.TestCase):
    """create_menu_bar wires View-menu font submenus to the app handlers."""

    def test_view_menu_contains_font_submenus(self):
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                app = MagicMock()
                gui_helpers.create_menu_bar(app)

        labels = [c.kwargs["label"] for c in gtk_mock.MenuItem.call_args_list]
        self.assertIn("GUI Log Font", labels)
        self.assertIn("Log Viewer Font", labels)
        self.assertEqual(labels.count("Larger"), 2)
        self.assertEqual(labels.count("Smaller"), 2)
        self.assertEqual(labels.count("Default"), 2)

        connects = gtk_mock.MenuItem.return_value.connect.call_args_list
        connect_args = [c.args for c in connects]
        for handler, state_key in (
            (app.on_log_font_larger, "info_log"),
            (app.on_log_font_smaller, "info_log"),
            (app.on_log_font_default, "info_log"),
            (app.on_log_font_larger, "logs_viewer"),
            (app.on_log_font_smaller, "logs_viewer"),
            (app.on_log_font_default, "logs_viewer"),
        ):
            self.assertIn(("activate", handler, state_key), connect_args)

    def test_settings_menu_holds_notifications_and_docs_editor(self):
        """Settings carries Notifications, Documentation Editor, and the
        pool-resident settings backup/restore pair; File keeps only Quit."""
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers

            # Distinct per-call instances so individual menus and items can
            # be told apart (the shared class-mock instances cannot).
            menus = []

            def fresh_menu(*_args, **_kwargs):
                menus.append(MagicMock())
                return menus[-1]

            items = {}
            separators = []

            def fresh_separator(*_args, **_kwargs):
                sep = MagicMock()
                separators.append(sep)
                return sep

            def fresh_item(*_args, **kwargs):
                item = MagicMock()
                items[kwargs.get("label")] = item
                return item

            gtk_mock.Menu.side_effect = fresh_menu
            gtk_mock.MenuItem.side_effect = fresh_item
            gtk_mock.SeparatorMenuItem.side_effect = fresh_separator

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                app = MagicMock()
                gui_helpers.create_menu_bar(app)

        labels = list(items)
        self.assertIn("Notifications…", labels)
        self.assertIn("Documentation Editor...", labels)
        self.assertNotIn("Set Documentation Editor...", labels)
        self.assertIn("Backup Settings...", labels)
        self.assertIn("Restore Settings...", labels)

        # Identify the top-level menus by their set_submenu wiring (the
        # font submenus are also Gtk.Menu instances, so construction
        # order alone cannot pick the top-level menus out).
        file_menu = items["File"].set_submenu.call_args[0][0]
        settings_menu = items["Settings"].set_submenu.call_args[0][0]
        help_menu = items["Help"].set_submenu.call_args[0][0]

        # View's separator is created first, Settings' second.
        settings_sep = separators[1]
        self.assertEqual(
            [c.args[0] for c in settings_menu.append.call_args_list],
            [
                items["Notifications…"],
                items["Documentation Editor..."],
                settings_sep,
                items["Backup Settings..."],
                items["Restore Settings..."],
            ],
        )
        self.assertEqual(
            [c.args[0] for c in file_menu.append.call_args_list],
            [items["Quit"]],
        )
        self.assertNotIn(
            items["Documentation Editor..."],
            [c.args[0] for c in help_menu.append.call_args_list],
        )

        notifications_connects = [c.args for c in items["Notifications…"].connect.call_args_list]
        self.assertIn(("activate", app.on_notifications), notifications_connects)
        editor_connects = [c.args for c in items["Documentation Editor..."].connect.call_args_list]
        self.assertIn(("activate", app.on_set_docs_editor), editor_connects)
        backup_connects = [c.args for c in items["Backup Settings..."].connect.call_args_list]
        self.assertIn(("activate", app.on_backup_settings), backup_connects)
        restore_connects = [c.args for c in items["Restore Settings..."].connect.call_args_list]
        self.assertIn(("activate", app.on_restore_settings), restore_connects)


class TestSectionHeaderAndNoteMarkup(unittest.TestCase):
    """section_header and show_note must Pango-escape caller text.

    A bare '&' in a title (e.g. "Findings & Recommendations") otherwise
    aborts markup parsing and renders an empty label — found in the
    2026-10-07 GUI smoke test.
    """

    def _fresh_gui_helpers(self):
        """Import gui_helpers with per-call Box/Label mocks (fresh GTK).

        The shared default mocks merge every widget in the suite into one
        object, so pack_start histories would accumulate across tests.
        """
        with mock_gtk(fresh=True) as gtk:
            gtk.Label = MagicMock(side_effect=lambda *a, **k: MagicMock())
            gtk.Box = MagicMock(side_effect=lambda *a, **k: MagicMock())
            import gui_helpers

        return gui_helpers

    def test_section_header_escapes_title_and_subtitle(self):
        gui_helpers = self._fresh_gui_helpers()
        with patch.object(
            gui_helpers.GLib, "markup_escape_text", side_effect=lambda s: f"[esc:{s}]"
        ):
            box = gui_helpers.section_header("Findings & Recommendations", "a < b & c")
        # pack_start(child, expand, fill, padding): the widget is args[0].
        title, sub = [c.args[0] for c in box.pack_start.call_args_list]
        self.assertEqual(
            title.set_markup.call_args[0][0], "<b>[esc:Findings & Recommendations]</b>"
        )
        self.assertEqual(sub.set_markup.call_args[0][0], "<small><i>[esc:a < b & c]</i></small>")

    def test_section_header_without_subtitle_packs_one_label(self):
        gui_helpers = self._fresh_gui_helpers()
        with patch.object(gui_helpers.GLib, "markup_escape_text", side_effect=lambda s: s):
            box = gui_helpers.section_header("Plain title")
        self.assertEqual(len(box.pack_start.call_args_list), 1)

    def test_show_note_escapes_text(self):
        gui_helpers = _import_gui_helpers()
        label = MagicMock()
        with patch.object(
            gui_helpers.GLib, "markup_escape_text", side_effect=lambda s: f"[esc:{s}]"
        ):
            gui_helpers.show_note(label, "a & b")
        label.set_markup.assert_called_once_with("<i>[esc:a & b]</i>")
        label.show.assert_called_once_with()

    def test_note_label_wraps_at_the_page_width(self):
        """A note label must wrap: an unwrapped label's minimum width is its
        full natural text width, so a long availability note pinned the
        Performance page's minimum at that width and grew a page-level
        horizontal scrollbar that shadowed every table's own scrollbar
        (measured 2026-10-25 with a ~1900px degraded-host note)."""
        gui_helpers = self._fresh_gui_helpers()
        label = gui_helpers.note_label()
        label.set_line_wrap.assert_called_once_with(True)
        label.set_line_wrap_mode.assert_called_once_with(gui_helpers.Pango.WrapMode.WORD)
        label.set_xalign.assert_called_once_with(0.0)
        label.set_no_show_all.assert_called_once_with(True)
        label.hide.assert_called_once_with()


class TestTreeviewRowHeight(unittest.TestCase):
    """treeview_row_height: theme metrics when resolvable, fallback when not.

    The capped table windows size their row budget from this answer, so
    both halves matter: the computed height (ascent + descent scaled by
    Pango, plus the GTK3 vertical separator) and the conventional
    fallback for unresolvable metrics.
    """

    def test_computes_from_pango_metrics(self):
        gui_helpers = _import_gui_helpers()
        view = MagicMock()
        metrics = view.get_pango_context.return_value.get_metrics.return_value
        metrics.get_ascent.return_value = 11000
        metrics.get_descent.return_value = 2200
        view.style_get_property.return_value = 6
        with patch.object(gui_helpers.Pango, "SCALE", 1024):
            height = gui_helpers.treeview_row_height(view)
        self.assertEqual(height, (11000 + 2200) // 1024 + 6)

    def test_falls_back_when_metrics_are_not_numeric(self):
        gui_helpers = _import_gui_helpers()
        view = MagicMock()
        # Unconfigured mocks: ascent/descent are MagicMocks, so the
        # arithmetic raises and the answer is the conventional fallback.
        view.style_get_property.return_value = 6
        self.assertEqual(
            gui_helpers.treeview_row_height(view), gui_helpers.TREEVIEW_ROW_HEIGHT_FALLBACK
        )

    def test_falls_back_when_height_is_not_positive(self):
        gui_helpers = _import_gui_helpers()
        view = MagicMock()
        metrics = view.get_pango_context.return_value.get_metrics.return_value
        metrics.get_ascent.return_value = 0
        metrics.get_descent.return_value = 0
        view.style_get_property.return_value = 0
        with patch.object(gui_helpers.Pango, "SCALE", 1024):
            height = gui_helpers.treeview_row_height(view)
        self.assertEqual(height, gui_helpers.TREEVIEW_ROW_HEIGHT_FALLBACK)


class TestCappedTreeviewScroll(unittest.TestCase):
    """capped_treeview_scroll: natural height up to the 20-row cap by
    default, a fixed *row_target*-line window when fixed_rows=True.

    The natural window (the app-wide convention) grows with the table's
    rows and stops at the cap, keeping a small 60px floor for empty
    tables; the one-row allowance over the target absorbs a classic
    horizontal scrollbar's height so the target row count stays visible.
    """

    def _scroll_for(self, gui_helpers, view=None, **kwargs):
        scroll = MagicMock()
        old_window = gui_helpers.Gtk.ScrolledWindow
        gui_helpers.Gtk.ScrolledWindow = MagicMock(return_value=scroll)
        try:
            return gui_helpers.capped_treeview_scroll(view or MagicMock(), **kwargs), scroll
        finally:
            gui_helpers.Gtk.ScrolledWindow = old_window

    def test_default_keeps_natural_height_convention(self):
        gui_helpers = _import_gui_helpers()
        _scroll, mock = self._scroll_for(gui_helpers)
        row = gui_helpers.TREEVIEW_ROW_HEIGHT_FALLBACK
        cap = (row + 2) + (gui_helpers.TABLE_ROW_TARGET + 1) * row
        mock.set_min_content_height.assert_called_once_with(60)
        mock.set_max_content_height.assert_called_once_with(cap)
        mock.set_propagate_natural_height.assert_called_once_with(True)
        mock.set_policy.assert_called_once_with(
            gui_helpers.Gtk.PolicyType.AUTOMATIC, gui_helpers.Gtk.PolicyType.AUTOMATIC
        )

    def test_fixed_rows_pins_min_to_the_cap(self):
        gui_helpers = _import_gui_helpers()
        row = gui_helpers.TREEVIEW_ROW_HEIGHT_FALLBACK
        cap = (row + 2) + (gui_helpers.TABLE_ROW_TARGET + 1) * row
        _scroll, mock = self._scroll_for(gui_helpers, fixed_rows=True)
        mock.set_min_content_height.assert_called_once_with(cap)
        mock.set_max_content_height.assert_called_once_with(cap)

    def test_row_target_scales_the_window(self):
        gui_helpers = _import_gui_helpers()
        row = gui_helpers.TREEVIEW_ROW_HEIGHT_FALLBACK
        cap = (row + 2) + (5 + 1) * row
        _scroll, mock = self._scroll_for(gui_helpers, row_target=5)
        mock.set_min_content_height.assert_called_once_with(60)
        mock.set_max_content_height.assert_called_once_with(cap)

    def test_cap_follows_the_measured_row_height(self):
        gui_helpers = _import_gui_helpers()
        with patch.object(gui_helpers, "treeview_row_height", return_value=30):
            _scroll, mock = self._scroll_for(gui_helpers)
        cap = (30 + 2) + (gui_helpers.TABLE_ROW_TARGET + 1) * 30
        mock.set_min_content_height.assert_called_once_with(60)
        mock.set_max_content_height.assert_called_once_with(cap)


class TestDirtyTrackerMirrorButton(unittest.TestCase):
    """DirtyTracker styles the mirror button with the same state as Save."""

    def _make_tracker(self, gui_helpers, mirror_attr="_mirror_btn"):
        class _App:
            pass

        app = _App()
        app._save_btn = MagicMock()
        app._mirror_btn = MagicMock()
        state = {"cfg": 1}
        tracker = gui_helpers.DirtyTracker(
            app, lambda: state["cfg"], "_save_btn", mirror_button_attr=mirror_attr
        )
        return tracker, app, state

    def test_check_styles_save_and_mirror_red_when_dirty(self):
        gui_helpers = _import_gui_helpers()
        tracker, app, state = self._make_tracker(gui_helpers)
        state["cfg"] = 2

        with patch.object(gui_helpers, "set_button_markup_red") as mock_red:
            self.assertTrue(tracker.check())

        self.assertEqual(
            mock_red.call_args_list,
            [mock_call(app._save_btn, True), mock_call(app._mirror_btn, True)],
        )

    def test_mark_clean_styles_both_clean(self):
        gui_helpers = _import_gui_helpers()
        tracker, app, _state = self._make_tracker(gui_helpers)

        with patch.object(gui_helpers, "set_button_markup_red") as mock_red:
            tracker.mark_clean()

        self.assertEqual(
            mock_red.call_args_list,
            [mock_call(app._save_btn, False), mock_call(app._mirror_btn, False)],
        )

    def test_revert_styles_both_clean(self):
        gui_helpers = _import_gui_helpers()
        tracker, app, _state = self._make_tracker(gui_helpers)

        with patch.object(gui_helpers, "set_button_markup_red") as mock_red:
            tracker.revert(lambda _cfg: None)

        self.assertEqual(
            mock_red.call_args_list,
            [mock_call(app._save_btn, False), mock_call(app._mirror_btn, False)],
        )

    def test_mirror_attr_optional(self):
        gui_helpers = _import_gui_helpers()
        tracker, app, state = self._make_tracker(gui_helpers, mirror_attr=None)
        state["cfg"] = 2

        with patch.object(gui_helpers, "set_button_markup_red") as mock_red:
            self.assertTrue(tracker.check())

        self.assertEqual(mock_red.call_args_list, [mock_call(app._save_btn, True)])

    def test_missing_mirror_button_is_tolerated(self):
        gui_helpers = _import_gui_helpers()
        tracker, app, state = self._make_tracker(gui_helpers, mirror_attr="_not_created_yet")
        state["cfg"] = 2

        with patch.object(gui_helpers, "set_button_markup_red") as mock_red:
            self.assertTrue(tracker.check())

        self.assertEqual(mock_red.call_args_list, [mock_call(app._save_btn, True)])


class TestDirtyTrackerPageAttention(unittest.TestCase):
    """DirtyTracker turns the page's tab red together with the Save button."""

    def _make_tracker(self, gui_helpers):
        class _App:
            def __init__(self):
                self.set_page_attention = MagicMock()

        app = _App()
        state = {"cfg": 1}
        tracker = gui_helpers.DirtyTracker(
            app,
            lambda: state["cfg"],
            "_save_btn",
            page_name="backup",
        )
        return tracker, app, state

    def test_check_signals_tab_attention(self):
        gui_helpers = _import_gui_helpers()
        tracker, app, state = self._make_tracker(gui_helpers)
        state["cfg"] = 2

        with patch.object(gui_helpers, "set_button_markup_red"):
            self.assertTrue(tracker.check())

        app.set_page_attention.assert_called_with("backup", "dirty", True)

    def test_mark_clean_clears_tab_attention(self):
        gui_helpers = _import_gui_helpers()
        tracker, app, _state = self._make_tracker(gui_helpers)

        with patch.object(gui_helpers, "set_button_markup_red"):
            tracker.mark_clean()

        app.set_page_attention.assert_called_with("backup", "dirty", False)

    def test_no_page_name_means_no_tab_attention(self):
        gui_helpers = _import_gui_helpers()

        class _App:
            def __init__(self):
                self.set_page_attention = MagicMock()

        app = _App()
        tracker = gui_helpers.DirtyTracker(app, lambda: 1, "_save_btn")
        with patch.object(gui_helpers, "set_button_markup_red"):
            tracker.check()
        app.set_page_attention.assert_not_called()


class TestPageAttention(unittest.TestCase):
    """PageAttention ORs per-page causes into one red/not-red verdict."""

    def _attention(self):
        gui_helpers = _import_gui_helpers()
        return gui_helpers.PageAttention()

    def test_inactive_by_default(self):
        att = self._attention()
        self.assertFalse(att.is_active("checkagainst"))
        self.assertEqual(att.label_text("checkagainst", "Checkagainst"), "Checkagainst")

    def test_active_cause_turns_label_red(self):
        att = self._attention()
        self.assertTrue(att.set("checkagainst", "stale", True))
        self.assertTrue(att.is_active("checkagainst"))
        self.assertEqual(
            att.label_text("checkagainst", "Checkagainst"),
            "<span foreground='red'>Checkagainst</span>",
        )

    def test_causes_are_ored(self):
        att = self._attention()
        self.assertTrue(att.set("checkagainst", "dirty", True))
        # A second active cause does not change the OR verdict.
        self.assertFalse(att.set("checkagainst", "stale", True))
        self.assertTrue(att.is_active("checkagainst"))
        # Clearing one cause leaves the other in charge.
        self.assertFalse(att.set("checkagainst", "dirty", False))
        self.assertTrue(att.is_active("checkagainst"))
        # Clearing the last cause deactivates the page.
        self.assertTrue(att.set("checkagainst", "stale", False))
        self.assertFalse(att.is_active("checkagainst"))
        self.assertEqual(att.label_text("checkagainst", "Checkagainst"), "Checkagainst")

    def test_pages_are_independent(self):
        att = self._attention()
        att.set("backup", "dirty", True)
        self.assertFalse(att.is_active("offsite"))
        self.assertEqual(att.label_text("offsite", "Offsite"), "Offsite")

    def test_bridge_reaches_window_styler(self):
        gui_helpers = _import_gui_helpers()
        app = MagicMock()
        gui_helpers.set_page_tab_attention(app, "pools", "dirty", True)
        app.set_page_attention.assert_called_once_with("pools", "dirty", True)

    def test_bridge_tolerates_apps_without_styler(self):
        gui_helpers = _import_gui_helpers()

        class _PlainApp:
            pass

        gui_helpers.set_page_tab_attention(_PlainApp(), "pools", "dirty", True)  # no crash


class MarkupParseError(Exception):
    """Stands in for the error GTK raises from an invalid markup string."""


class TestAppendTreeviewCopyItems(unittest.TestCase):
    """The right-click Copy menu copies the cells the table shows."""

    def _menu(self, row, titles, hit, offset, parse_markup=None):
        """Build the menu for row *row* under the clicked column; (labels, copied).

        *parse_markup* stands in for the real Pango parser (and the error GTK
        raises from it) when a cell holds markup; the mock toolkit has neither.
        """
        gui_helpers = _import_gui_helpers()
        model = MagicMock()
        model.get_iter.return_value = 0
        model.get_value.side_effect = lambda _iter, col: row[col]
        model.get_n_columns.return_value = len(row)
        columns = [MagicMock(title=title) for title in titles]
        view = MagicMock()
        view.get_columns.return_value = columns
        view.get_model.return_value = model
        menu = MagicMock()

        parser = patch.multiple(gui_helpers.Pango, parse_markup=parse_markup or MagicMock())
        error = patch.object(gui_helpers.GLib, "Error", MarkupParseError)
        # mock_gtk hands out ONE shared MenuItem: clear its history and read
        # the labels off the constructor calls, the callbacks off the instance.
        gui_helpers.Gtk.MenuItem.reset_mock()
        with parser, error:
            gui_helpers.append_treeview_copy_items(menu, view, (0, columns[hit]), offset=offset)
        labels = [c.kwargs["label"] for c in gui_helpers.Gtk.MenuItem.call_args_list]
        callbacks = [
            c.args[1] for c in gui_helpers.Gtk.MenuItem.return_value.connect.call_args_list
        ]
        clipboard = MagicMock()
        gui_helpers.Gtk.Clipboard.get_default.return_value = clipboard
        for callback in callbacks:
            callback(None)
        copied = [c.args[0] for c in clipboard.set_text.call_args_list]
        return labels, copied

    def test_leading_hidden_column_is_not_copied(self):
        """The Enclosures pane: an unrendered id precedes the visible cells."""
        #                       id          name      kind/location  disks pools  rate
        labels, copied = self._menu(
            ["deadbeef01", "fivebays", "usb usb2/2-2", "2", "tank", "175M"],
            ["Name", "Kind/Location", "Disks", "Pools", "Max I/O Rate"],
            hit=0,
            offset=1,
        )
        self.assertEqual(labels, ["Copy: fivebays", "Copy row"])
        self.assertEqual(copied, ["fivebays", "fivebays\tusb usb2/2-2\t2\ttank\t175M"])

    def test_offset_applies_to_every_visible_column(self):
        labels, copied = self._menu(
            ["deadbeef01", "fivebays", "usb usb2/2-2", "2", "tank", "175M"],
            ["Name", "Kind/Location", "Disks", "Pools", "Max I/O Rate"],
            hit=4,
            offset=1,
        )
        self.assertEqual(labels[0], "Copy: 175M")
        self.assertEqual(copied[0], "175M")

    def test_views_without_hidden_columns_keep_their_copies(self):
        labels, copied = self._menu(["tank", "ONLINE"], ["Pool", "State"], hit=0, offset=0)
        self.assertEqual(labels, ["Copy: tank", "Copy row"])
        self.assertEqual(copied, ["tank", "tank\tONLINE"])

    def test_trailing_hidden_columns_are_not_copied(self):
        """The Dashboard's Tasks table: state, key and log columns follow the shown ones."""
        #                  time    type      name         status  state       key  log  done-key
        labels, copied = self._menu(
            ["10:00", "backup", "tank/vm-101", "done", "completed", "k", "/l", "ck"],
            ["Date / Time", "Type", "Name", "Status"],
            hit=3,
            offset=0,
        )
        self.assertEqual(labels, ["Copy: done", "Copy row"])
        self.assertEqual(copied, ["done", "10:00\tbackup\ttank/vm-101\tdone"])

    def test_markup_cell_copies_as_its_text(self):
        """A cell given Pango markup displays the text between its tags."""
        parsed = (True, None, "Completed", "")
        labels, copied = self._menu(
            ["<b>Completed</b>", "<b>Completed</b>"],
            ["Status"],
            hit=0,
            offset=0,
            parse_markup=MagicMock(return_value=parsed),
        )
        self.assertEqual(labels, ["Copy: Completed", "Copy row"])
        self.assertEqual(copied, ["Completed", "Completed"])

    def test_plain_text_holding_a_bracket_is_copied_unchanged(self):
        """Text that merely contains a `<` is no markup and is left alone."""

        labels, copied = self._menu(
            ["a < b", "a < b"],
            ["Value"],
            hit=0,
            offset=0,
            parse_markup=MagicMock(side_effect=MarkupParseError("no markup")),
        )
        self.assertEqual(labels, ["Copy: a < b", "Copy row"])
        self.assertEqual(copied, ["a < b", "a < b"])

    def test_enable_treeview_copy_hands_the_offset_to_the_menu(self):
        """enable_treeview_copy(offset=...) reaches the menu builder on right-click."""
        gui_helpers = _import_gui_helpers()
        view = MagicMock()
        view.get_path_at_pos.return_value = (0, "column")
        with patch.object(gui_helpers, "append_treeview_copy_items") as append:
            gui_helpers.enable_treeview_copy(view, offset=1)
            signal, handler = view.connect.call_args.args
            handled = handler(view, MagicMock(button=3, x=5, y=7))
        self.assertEqual(signal, "button-press-event")
        self.assertTrue(handled)
        append.assert_called_once()
        self.assertEqual(append.call_args.kwargs["offset"], 1)
        # The menu is built for the row and column under the pointer.
        self.assertEqual(append.call_args.args[2], (0, "column"))


if __name__ == "__main__":
    unittest.main()
