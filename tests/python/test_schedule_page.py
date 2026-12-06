"""Tests for schedule_page.py — cron regeneration and path logic."""

import json
import os
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from test_support import (
    REPO_ROOT,
    capture_logs,
    import_gui_fresh,
    mock_gtk,
    requires_gi,
    temp_config_dir,
)

pytestmark = requires_gi

SAMPLE_NEXT_RUN = datetime(2025, 6, 15, 10, 0, tzinfo=timezone(-timedelta(hours=4)))

GUI_SRC = os.path.join(REPO_ROOT, "python")
if GUI_SRC not in sys.path:
    sys.path.insert(0, GUI_SRC)

import cron_manager

# Complete paths section handed to mocked apps; consumers treat it as
# read-only, and its completeness prevents config seeding side effects.
_FAKE_PATHS = {
    "cron_log": "/tmp/zfsutilities-schedule-tests/cron.log",
    "scrub_manager_log": "/tmp/zfsutilities-schedule-tests/scrub-manager.log",
    "logrotate_file": "/tmp/zfsutilities-schedule-tests/logrotate.d/zfsutilities",
}


class _FreshSchedulePageTestCase(unittest.TestCase):
    """Base: every test imports a fresh schedule_page in its own mock context.

    A plain ``mock_gtk(): import schedule_page`` binds the FIRST context's
    mocks for the whole process (sys.modules caches the module), so any other
    suite importing schedule_page first — directly or through a handler
    module — left these tests asserting against drifted shared mocks
    (order-dependent failures in one-process runs and under xdist after
    worker grouping shifted; see PREEXISTING history). setUp imports the
    module fresh via import_gui_fresh, and unittest applies @patch
    decorators after setUp, so the suite's string-target patches keep
    resolving against the fresh module.
    """

    def setUp(self):
        with mock_gtk():
            self._schedule_page = import_gui_fresh("schedule_page")

    def _import_schedule_page(self):
        return self._schedule_page


class TestRegenerateCronPath(_FreshSchedulePageTestCase):
    """Verify _regenerate_cron picks the correct runner_path."""

    def test_uses_current_symlink_when_deployed(self):
        schedule_page = self._import_schedule_page()
        mock_profile = [
            {
                "profile_name": "test-daily",
                "active": True,
                "cron": {
                    "minute": "0",
                    "hour": "2",
                    "day": "*",
                    "month": "*",
                    "weekday": "*",
                },
            }
        ]
        with temp_config_dir():
            app = MagicMock()
            app.config = {}
            with patch("path_utils.is_deployed_layout", return_value=True):
                with patch.object(schedule_page, "list_profiles", return_value=mock_profile):
                    schedule_page._regenerate_cron(app)

            with open(cron_manager.CRON_FILE) as f:
                content = f.read()
            self.assertIn(
                "/usr/local/lib/zfsutilities/current/python/profile_runner.py",
                content,
            )
            # The logrotate drop-in is (re)written alongside the cron file.
            import paths

            logrotate_file = paths.get_logrotate_file_path()
            self.assertTrue(os.path.isfile(logrotate_file))
            with open(logrotate_file) as f:
                self.assertIn("compress", f.read())

    def test_uses_realpath_when_in_repo(self):
        schedule_page = self._import_schedule_page()
        mock_profile = [
            {
                "profile_name": "test-daily",
                "active": True,
                "cron": {
                    "minute": "0",
                    "hour": "2",
                    "day": "*",
                    "month": "*",
                    "weekday": "*",
                },
            }
        ]
        with temp_config_dir():
            app = MagicMock()
            app.config = {}
            with patch("path_utils.is_deployed_layout", return_value=False):
                with patch.object(schedule_page, "list_profiles", return_value=mock_profile):
                    schedule_page._regenerate_cron(app)

            with open(cron_manager.CRON_FILE) as f:
                content = f.read()
            expected_path = os.path.join(GUI_SRC, "profile_runner.py")
            self.assertIn(expected_path, content)
            # Must NOT contain the generic current symlink path
            self.assertNotIn("/current/", content)


class FakeScheduleRow:
    """Stand-in for a Gtk.TreeModelRow used by the schedule ListStore."""

    def __init__(self, values, iter_idx):
        self._values = values
        self.iter = iter_idx

    def __getitem__(self, col):
        return self._values[col]


class FakeTreePath:
    """Minimal stand-in for a Gtk.TreePath."""

    def __init__(self, idx):
        self._idx = idx

    def get_indices(self):
        return [self._idx]


class FakeScheduleStore:
    """Minimal ListStore fake supporting the operations schedule_page uses."""

    def __init__(self, rows):
        self._rows = rows

    def get_iter_from_string(self, path):
        return int(path)

    def get_iter(self, path):
        """Accept either an int index or a FakeTreePath."""
        if isinstance(path, int):
            return path
        return path.get_indices()[0]

    def get_value(self, iter_idx, col):
        return self._rows[iter_idx][col]

    def set_value(self, iter_idx, col, val):
        self._rows[iter_idx][col] = val

    def __iter__(self):
        for i, row in enumerate(self._rows):
            yield FakeScheduleRow(row, i)

    def clear(self):
        self._rows.clear()

    def append(self, row):
        self._rows.append(list(row))


class TestScheduleDirtyTracking(_FreshSchedulePageTestCase):
    """Verify Save/Revert reflects active toggles and cron edits across rows."""

    COL_ACTIVE = 0
    COL_NAME = 1
    COL_NEXT_RUN_SORT = 6

    def _make_app(self, rows):
        app = MagicMock()
        # Real dict config: the paths section must be complete so no test
        # triggers seed persistence against the real configuration file.
        app.config = {"paths": dict(_FAKE_PATHS)}
        app.schedule_store = FakeScheduleStore(rows)
        app.schedule_view.get_selection.return_value.get_selected_rows.return_value = (
            app.schedule_store,
            [FakeTreePath(0)],
        )
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {}
        app._schedule_ignore_changes = False
        app.schedule_cron_entries = {
            "minute": MagicMock(),
            "hour": MagicMock(),
            "day": MagicMock(),
            "month": MagicMock(),
            "weekday": MagicMock(),
            "condition": MagicMock(),
        }
        app.schedule_comment_entry = MagicMock()
        return app

    def _cron_text(self, app, cron):
        for key in app.schedule_cron_entries:
            if key == "condition":
                app.schedule_cron_entries[key].get_text.return_value = cron.get(key, "")
            else:
                app.schedule_cron_entries[key].get_text.return_value = cron.get(key, "*")

    @patch("schedule_page.set_button_markup_red")
    def test_active_toggle_marks_save_red(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {"profile_name": "p1", "active": False, "cron": {}}

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_active_toggled(None, "0", app)

        self.assertTrue(app._schedule_pending)
        self.assertEqual(app._schedule_pending["p1"]["active"], True)
        mock_red.assert_called_with(app._schedule_save_button, True)

    @patch("schedule_page.set_button_markup_red")
    def test_active_toggle_selects_only_toggled_row(self, mock_red):
        """Toggling the Active checkbox must select only that row."""
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {"profile_name": "p1", "active": False, "cron": {}}

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_active_toggled(None, "0", app)

        selection = app.schedule_view.get_selection()
        selection.unselect_all.assert_called_once()
        selection.select_path.assert_called_once()

    @patch("schedule_page.set_button_markup_red")
    def test_active_toggle_back_to_saved_clears_dirty(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows)
        # The UI shows enabled but the saved profile is disabled,
        # so the row is dirty. Toggling it back to disabled clears the dirty state.
        saved_profile = {"profile_name": "p1", "active": False, "cron": {}}

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_active_toggled(None, "0", app)

        self.assertFalse(app._schedule_pending)
        mock_red.assert_called_with(app._schedule_save_button, False)

    @patch("schedule_page.set_button_markup_red")
    def test_cron_edit_marks_save_red(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
        }
        self._cron_text(
            app,
            {
                "minute": "30",
                "hour": "4",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
        )

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_cron_entry_changed(None, app)

        self.assertIn("p1", app._schedule_pending)
        self.assertEqual(app._schedule_pending["p1"]["cron"]["minute"], "30")
        mock_red.assert_called_with(app._schedule_save_button, True)

    @patch("schedule_page.set_button_markup_red")
    def test_save_writes_all_pending_profiles(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [
            [False, "p1", "backup", "* * * * *", "", "next", ""],
            [True, "p2", "offsite", "* * * * *", "", "next", ""],
        ]
        app = self._make_app(rows)
        profiles = {
            "p1": {"profile_name": "p1", "active": True, "cron": {"minute": "0"}},
            "p2": {"profile_name": "p2", "active": False, "cron": {"minute": "0"}},
        }
        app._schedule_pending = {
            "p1": {"active": False},
            "p2": {
                "active": True,
                "cron": {"minute": "30", "hour": "*", "day": "*", "month": "*", "weekday": "*"},
            },
        }
        saved = []

        def fake_load(profile_name):
            return dict(profiles.get(profile_name, {}))

        def fake_save(profile):
            saved.append(dict(profile))

        with (
            patch("schedule_page.load_profile", side_effect=fake_load),
            patch("schedule_page.save_profile", side_effect=fake_save),
            patch("schedule_page.list_profiles", return_value=list(profiles.values())),
            patch("schedule_page.write_cron_file") as mock_write_cron,
            patch("schedule_page.write_logrotate_file") as mock_write_logrotate,
            patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN]),
        ):
            schedule_page.on_schedule_save(app)

        self.assertEqual(len(saved), 2)
        self.assertFalse(saved[0]["active"])  # p1 disabled
        self.assertEqual(saved[1]["cron"]["minute"], "30")
        self.assertTrue(saved[1]["active"])
        mock_write_cron.assert_called_once()
        mock_write_logrotate.assert_called_once()
        self.assertEqual(mock_write_logrotate.call_args[0][0]["cron_log"], _FAKE_PATHS["cron_log"])
        self.assertFalse(app._schedule_pending)
        mock_red.assert_called_with(app._schedule_save_button, False)

    @patch("schedule_page.set_button_markup_red")
    def test_revert_restores_all_pending_profiles(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [
            [False, "p1", "backup", "changed", "", "next", ""],
            [True, "p2", "offsite", "changed", "", "next", ""],
        ]
        app = self._make_app(rows)
        profiles = {
            "p1": {"profile_name": "p1", "active": True, "cron": {}},
            "p2": {"profile_name": "p2", "active": False, "cron": {}},
        }
        app._schedule_pending = {
            "p1": {"active": False},
            "p2": {"active": True},
        }

        with (
            patch("schedule_page.load_profile", side_effect=lambda n: profiles.get(n)),
            patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN]),
        ):
            schedule_page.on_schedule_revert(app)

        self.assertEqual(rows[0][self.COL_ACTIVE], True)
        self.assertEqual(rows[1][self.COL_ACTIVE], False)
        self.assertFalse(app._schedule_pending)
        mock_red.assert_called_with(app._schedule_save_button, False)


class TestConfigSummary(_FreshSchedulePageTestCase):
    """Verify the Config Summary text view shows the full profile config."""

    def _make_app(self, rows):
        app = MagicMock()
        # Real dict config: the paths section must be complete so no test
        # triggers seed persistence against the real configuration file.
        app.config = {"paths": dict(_FAKE_PATHS)}
        app.schedule_store = FakeScheduleStore(rows)
        app.schedule_view.get_selection.return_value.get_selected_rows.return_value = (
            app.schedule_store,
            [FakeTreePath(0)],
        )
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {}
        app._schedule_ignore_changes = False
        app.schedule_cron_entries = {
            "minute": MagicMock(),
            "hour": MagicMock(),
            "day": MagicMock(),
            "month": MagicMock(),
            "weekday": MagicMock(),
            "condition": MagicMock(),
        }
        app.schedule_comment_entry = MagicMock()
        return app

    @patch("schedule_page.set_button_markup_red")
    def test_long_config_not_truncated(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows)

        long_config = {
            "source": "threeamigos/proxmox",
            "dest": "fivebays/proxmox",
            "entries": [{"id": i, "data": "x" * 50} for i in range(50)],
        }
        full_summary = json.dumps(long_config, indent=2)
        self.assertGreater(len(full_summary), 2000)

        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "cron": {},
            "config": long_config,
        }

        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_selection_changed(selection, app)

        actual = app.schedule_summary_textview.get_buffer().set_text.call_args[0][0]
        expected = f"Dry run: No\n\n{full_summary}"
        self.assertEqual(actual, expected)
        self.assertNotIn("truncated", actual)

    @patch("schedule_page.set_button_markup_red")
    def test_dry_run_shown_in_summary(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows)

        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "cron": {},
            "config": {"source": "tank/src"},
            "dry_run": True,
        }
        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_selection_changed(selection, app)

        actual = app.schedule_summary_textview.get_buffer().set_text.call_args[0][0]
        self.assertTrue(actual.startswith("Dry run: Yes\n\n"))

    @patch("schedule_page.set_button_markup_red")
    def test_crontab_entry_shown_for_active_profile(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)

        saved_profile = {
            "profile_name": "p1",
            "active": True,
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
            "config": {"source": "tank/src"},
        }
        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with (
            patch("schedule_page.load_profile", return_value=saved_profile),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
        ):
            schedule_page._on_selection_changed(selection, app)

        actual = app.schedule_summary_textview.get_buffer().set_text.call_args[0][0]
        expected_cron_line = schedule_page.generate_cron_line(
            saved_profile, "/fake/profile_runner.py", _FAKE_PATHS["cron_log"]
        )
        self.assertTrue(actual.startswith("Crontab entry:\n"))
        self.assertIn(expected_cron_line, actual)
        self.assertIn("Dry run: No\n\n", actual)

    @patch("schedule_page.set_button_markup_red")
    def test_no_crontab_entry_for_inactive_profile(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)

        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
            "config": {"source": "tank/src"},
        }
        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_selection_changed(selection, app)

        actual = app.schedule_summary_textview.get_buffer().set_text.call_args[0][0]
        self.assertTrue(actual.startswith("Dry run: No\n\n"))
        self.assertNotIn("Crontab entry", actual)

    @patch("schedule_page.set_button_markup_red")
    def test_offsite_summary_does_not_show_offsite_pools(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "root-offsite-daily", "offsite", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)

        saved_profile = {
            "profile_name": "root-offsite-daily",
            "active": False,
            "tab_type": "offsite",
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
            "config": {
                "variables": {},
                "steps": [
                    {"source": "tank/src", "dest": "<offsite>/dst", "active": True},
                ],
            },
        }
        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_selection_changed(selection, app)

        actual = app.schedule_summary_textview.get_buffer().set_text.call_args[0][0]
        self.assertNotIn("offsite_pools", actual)

    @patch("schedule_page.Gtk")
    @patch("schedule_page.enable_textview_copy")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_config_summary_uses_textview_with_copy_menu(self, _lst, mock_enable_copy, _mock_gtk):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        schedule_page.create_schedule_page(app)

        self.assertTrue(hasattr(app, "schedule_summary_textview"))
        self.assertTrue(hasattr(app, "schedule_summary_scrolled"))
        mock_enable_copy.assert_called_once_with(app.schedule_summary_textview)


class TestConfigSummaryScroll(_FreshSchedulePageTestCase):
    """Verify the Config Summary scroll position is preserved on refresh."""

    def _make_app(self, rows, existing_summary="", scroll_pos=0.0):
        app = MagicMock()
        app.schedule_store = FakeScheduleStore(rows)
        app.schedule_view.get_selection.return_value.get_selected_rows.return_value = (
            app.schedule_store,
            [FakeTreePath(0)],
        )
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {}
        app._schedule_ignore_changes = False
        app.schedule_cron_entries = {
            "minute": MagicMock(),
            "hour": MagicMock(),
            "day": MagicMock(),
            "month": MagicMock(),
            "weekday": MagicMock(),
            "condition": MagicMock(),
        }
        app.schedule_comment_entry = MagicMock()

        buffer = MagicMock()
        buffer.get_text.return_value = existing_summary
        app.schedule_summary_textview.get_buffer.return_value = buffer

        vadj = MagicMock()
        vadj.get_value.return_value = scroll_pos
        scrolled = MagicMock()
        scrolled.get_vadjustment.return_value = vadj
        app.schedule_summary_scrolled = scrolled

        return app

    def _profile(self, name, active=False, config=None, dry_run=False):
        return {
            "profile_name": name,
            "active": active,
            "tab_type": "backup",
            "cron": {},
            "config": config if config is not None else {"source": "tank/src"},
            "dry_run": dry_run,
        }

    @patch("schedule_page.set_button_markup_red")
    def test_refresh_preserves_summary_scroll_position(self, _mock_red):
        """Reselecting the same profile must keep the prior scroll offset."""
        schedule_page = self._import_schedule_page()
        saved_profile = self._profile("p1")
        full_summary = f"Dry run: No\n\n{json.dumps(saved_profile['config'], indent=2)}"
        app = self._make_app(
            rows=[[True, "p1", "backup", "* * * * *", "next", ""]],
            existing_summary=full_summary,
            scroll_pos=75.0,
        )
        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_selection_changed(selection, app)

        vadj = app.schedule_summary_scrolled.get_vadjustment()
        vadj.get_value.assert_called_once()
        vadj.set_value.assert_called_once_with(75.0)

    @patch("schedule_page.set_button_markup_red")
    def test_profile_change_resets_summary_scroll_position(self, _mock_red):
        """Switching to a different profile must not restore the old offset."""
        schedule_page = self._import_schedule_page()
        old_summary = "Dry run: No\n\n{}"
        new_profile = self._profile("p2", config={"source": "other/src"})
        app = self._make_app(
            rows=[[True, "p2", "backup", "* * * * *", "next", ""]],
            existing_summary=old_summary,
            scroll_pos=75.0,
        )
        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with patch("schedule_page.load_profile", return_value=new_profile):
            schedule_page._on_selection_changed(selection, app)

        vadj = app.schedule_summary_scrolled.get_vadjustment()
        vadj.get_value.assert_not_called()
        vadj.set_value.assert_not_called()


class TestSchedulePageWidgets(_FreshSchedulePageTestCase):
    """Verify UI widget configuration for cron entries and sortable columns."""

    @patch("schedule_page.Gtk")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_cron_entries_are_fifteen_chars_wide(self, _lst, mock_gtk):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        schedule_page.create_schedule_page(app)

        calls = mock_gtk.Entry.return_value.set_width_chars.call_args_list
        self.assertTrue(calls, "Expected set_width_chars to be called for cron entries")
        widths = [call[0][0] for call in calls]
        self.assertEqual(widths.count(15), 5, "Expected five cron fields to be 15 chars wide")
        self.assertTrue(any(w > 15 for w in widths), "Expected condition field to be wider")

    @patch("schedule_page.Gtk")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_next_run_profile_name_type_and_comment_columns_are_sortable(self, _lst, mock_gtk):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        schedule_page.create_schedule_page(app)

        sort_calls = mock_gtk.TreeViewColumn.return_value.set_sort_column_id.call_args_list
        sort_ids = {call[0][0] for call in sort_calls}
        self.assertIn(schedule_page.COL_NAME, sort_ids)
        self.assertIn(schedule_page.COL_TYPE, sort_ids)
        self.assertIn(schedule_page.COL_COMMENT, sort_ids)
        self.assertIn(schedule_page.COL_NEXT_RUN_SORT, sort_ids)

        clickable_calls = mock_gtk.TreeViewColumn.return_value.set_clickable.call_args_list
        self.assertTrue(
            any(call[0] == (True,) for call in clickable_calls),
            "Expected at least one sortable column to be marked clickable",
        )

    @patch("schedule_page.Gtk")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_next_run_renderer_is_ellipsized_not_wrapped(self, _lst, mock_gtk):
        """Next Run stays single-line so every row keeps a uniform height."""
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        schedule_page.create_schedule_page(app)

        props = mock_gtk.CellRendererText.return_value.set_property.call_args_list
        prop_names = [call[0][0] for call in props]
        self.assertIn(
            "ellipsize",
            prop_names,
            "Expected the Next Run renderer to set an ellipsize mode",
        )
        self.assertNotIn("wrap-mode", prop_names, "wrap-mode would break uniform row heights")
        self.assertNotIn("wrap-width", prop_names, "wrap-width would break uniform row heights")

    @patch("schedule_page.Gtk")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_schedule_view_attaches_cell_tooltips(self, _lst, _mock_gtk):
        """The shared clipped-cell handler offers every column's full text.

        The old bespoke Next-Run-only tooltip was superseded by the shared
        handler, which fires wherever the rendered text actually clips.
        """
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        with patch.object(schedule_page, "attach_cell_tooltips") as recorder:
            schedule_page.create_schedule_page(app)

        recorder.assert_called_once_with(app.schedule_view, app.schedule_store)

    @patch("schedule_page.Gtk")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_every_text_renderer_ellipsizes(self, _lst, mock_gtk):
        """All five text columns ellipsize, not just Next Run."""
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        schedule_page.create_schedule_page(app)

        # Under mock_gtk all renderers share one instance; the column loop
        # must account for every ellipsize set_property call on it.
        renderer = mock_gtk.CellRendererText.return_value
        ellipsize = schedule_page.Pango.EllipsizeMode.END
        ellipsize_calls = [
            c for c in renderer.set_property.call_args_list if c.args == ("ellipsize", ellipsize)
        ]
        self.assertEqual(len(ellipsize_calls), 5)

    @patch("schedule_page.Gtk")
    @patch("schedule_page.list_profiles", return_value=[])
    @patch("schedule_page.set_column_header_tooltip")
    def test_all_six_headers_carry_tooltips(self, recorder, _lst, _mock_gtk):
        """Every schedule-list column header explains its column."""
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        schedule_page.create_schedule_page(app)

        recorded = [(c.args[1], c.args[2]) for c in recorder.call_args_list]
        self.assertEqual(
            [title for title, _tip in recorded],
            ["Active", "Profile Name", "Type", "Schedule", "Comment", "Next Run"],
        )
        sortable = ("Profile Name", "Type", "Comment", "Next Run")
        for title, tip in recorded:
            self.assertTrue(tip and tip.strip(), f"{title} header tooltip is empty")
            if title in sortable:
                self.assertIn("Click to sort", tip, f"{title} should note click-to-sort")
        self.assertNotIn(
            "Click to sort", dict(recorded)["Schedule"], "Schedule column is not sortable"
        )

    @patch("schedule_page.Gtk")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_config_summary_expander_carries_tooltip(self, _lst, mock_gtk):
        """The Config Summary expander explains what the dump shows."""
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        schedule_page.create_schedule_page(app)

        tips = mock_gtk.Expander.return_value.set_tooltip_text.call_args_list
        self.assertEqual(len(tips), 1)
        self.assertIn("JSON dump", tips[0].args[0])


class TestNextRunStrings(_FreshSchedulePageTestCase):
    """Verify _next_run_strings formatting and fallback behavior."""

    @patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN])
    def test_next_run_strings_formats_datetime(self, _mock_next):
        schedule_page = self._import_schedule_page()
        # An earlier unpatched call in the same minute may have cached the
        # real-clock result under the same key; clear so the mock is used.
        schedule_page._NEXT_RUN_CACHE.clear()
        display, sort_str = schedule_page._next_run_strings({})
        self.assertEqual(display, "Sun Jun 15 2025 10:00")
        self.assertEqual(sort_str, "2025-06-15 10:00")

    @patch("schedule_page.next_run_times", return_value=[])
    def test_next_run_strings_returns_fallback_when_no_runs(self, _mock_next):
        schedule_page = self._import_schedule_page()
        schedule_page._NEXT_RUN_CACHE.clear()
        display, sort_str = schedule_page._next_run_strings({})
        self.assertEqual(
            display,
            "No upcoming runs found (schedule may be invalid or too restrictive.)",
        )
        self.assertEqual(sort_str, "")


class TestNextRunDecoration(_FreshSchedulePageTestCase):
    """Next Run display: no bucket word; UTC edge hint for snapshot profiles.

    The parenthesized retention-bucket word was removed because it read as
    a run frequency ("(weekly)" on a daily backup's Sunday run); these
    tests pin that it stays gone and that the conditional UTC-edge
    translation hint remains.
    """

    def setUp(self):
        super().setUp()
        # Pin the local zone: the decoration compares the UTC date with the
        # local date, so the assertions must not depend on the host zone.
        self._orig_tz = os.environ.get("TZ")
        os.environ["TZ"] = "America/New_York"
        time.tzset()

    def tearDown(self):
        if self._orig_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self._orig_tz
        time.tzset()

    def _strings(self, when, label=None):
        schedule_page = self._schedule_page
        schedule_page._NEXT_RUN_CACHE.clear()
        with patch("schedule_page.next_run_times", return_value=[when]):
            return schedule_page._next_run_strings({}, label)

    def test_no_bucket_word_on_utc_sunday(self):
        # 05:00 New York is 09:00 UTC, still Sunday Oct 11 2026: the run
        # lands in the weekly bucket, but the display must not say so.
        display, sort_str = self._strings(datetime(2026, 10, 11, 5, 0), "dailybackup")
        self.assertEqual(display, "Sun Oct 11 2026 05:00")
        self.assertEqual(sort_str, "2026-10-11 05:00")
        self.assertNotIn("(", display)
        self.assertNotIn("UTC", display)

    def test_no_bucket_word_on_utc_month_first(self):
        display, _ = self._strings(datetime(2026, 11, 1, 3, 0), "dailybackup")
        self.assertEqual(display, "Sun Nov 01 2026 03:00")
        self.assertNotIn("(", display)

    def test_no_bucket_word_for_offsite_label(self):
        display, _ = self._strings(datetime(2026, 10, 7, 6, 0), "offsite")
        self.assertEqual(display, "Wed Oct 07 2026 06:00")
        self.assertNotIn("(", display)

    def test_daytime_run_shows_no_decoration(self):
        display, _ = self._strings(datetime(2026, 10, 7, 6, 0), "dailybackup")
        self.assertEqual(display, "Wed Oct 07 2026 06:00")
        self.assertNotIn("(", display)
        self.assertNotIn("·", display)
        self.assertNotIn("UTC", display)

    def test_edge_run_shows_utc_translation_hint(self):
        # Local Sat 23:30 New York is 03:30 UTC Sunday: the name is dated
        # Sunday and lands in the weekly bucket.
        display, sort_str = self._strings(datetime(2026, 10, 10, 23, 30), "dailybackup")
        self.assertEqual(
            display,
            "Sat Oct 10 2026 23:30 · 23:30 Sat = 03:30 Sun UTC — names dated Sun",
        )
        self.assertNotIn("(", display)
        # The sort string stays the plain local timestamp.
        self.assertEqual(sort_str, "2026-10-10 23:30")

    def test_no_label_leaves_display_bare(self):
        # Retention/scrub/restore runs create no snapshots: no decoration.
        display, _ = self._strings(datetime(2026, 10, 10, 23, 30), None)
        self.assertEqual(display, "Sat Oct 10 2026 23:30")

    def test_build_rows_decorates_only_snapshot_profiles(self):
        schedule_page = self._schedule_page

        # An earlier test in the same minute may have cached the fallback
        # string under the retention row's key (empty cron, no label);
        # clear so the patched next_run_times is used.
        schedule_page._NEXT_RUN_CACHE.clear()
        backup = {
            "active": True,
            "profile_name": "p-backup",
            "tab_type": "backup",
            "cron": {},
            "comment": "",
            "config": {"variables": {"label": "nightly"}},
        }
        retention = {
            "active": True,
            "profile_name": "p-ret",
            "tab_type": "retention",
            "cron": {},
            "comment": "",
        }
        # A UTC-edge time: only the snapshot-creating backup row carries
        # the translation hint; the retention row stays bare.
        with patch(
            "schedule_page.next_run_times",
            return_value=[datetime(2026, 10, 10, 23, 30)],
        ):
            rows = schedule_page._build_schedule_rows([backup, retention])
        self.assertEqual(
            rows[0][schedule_page.COL_NEXT_RUN],
            "Sat Oct 10 2026 23:30 · 23:30 Sat = 03:30 Sun UTC — names dated Sun",
        )
        self.assertEqual(rows[1][schedule_page.COL_NEXT_RUN], "Sat Oct 10 2026 23:30")


class TestUpdateNextRunForIter(_FreshSchedulePageTestCase):
    """Verify _update_next_run_for_iter updates both display and sort columns."""

    @patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN])
    @patch("schedule_page.load_profile")
    def test_update_next_run_for_iter_sets_both_columns(self, mock_load, _mock_next):
        schedule_page = self._import_schedule_page()
        schedule_page._NEXT_RUN_CACHE.clear()
        mock_load.return_value = {"profile_name": "p1", "cron": {}}
        rows = [[True, "p1", "backup", "* * * * *", "", "old", ""]]
        app = MagicMock()
        app.schedule_store = FakeScheduleStore(rows)

        schedule_page._update_next_run_for_iter(app, 0)

        self.assertEqual(
            app.schedule_store.get_value(0, schedule_page.COL_NEXT_RUN),
            "Sun Jun 15 2025 10:00",
        )
        self.assertEqual(
            app.schedule_store.get_value(0, schedule_page.COL_NEXT_RUN_SORT),
            "2025-06-15 10:00",
        )


class TestSchedulePageFrames(_FreshSchedulePageTestCase):
    """Tests for Schedule page layout helpers."""

    @patch("schedule_page.Gtk")
    @patch("schedule_page._refresh_profile_list")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_cron_frame_and_summary_expander_use_bold_label(self, _lst, _refresh, mock_gtk_module):
        schedule_page = self._import_schedule_page()

        frame = MagicMock()
        expander = MagicMock()
        mock_gtk_module.Frame.side_effect = [frame]
        mock_gtk_module.Expander.side_effect = [expander]

        app = MagicMock()
        app._ui_state.bind_treeview = MagicMock()

        schedule_page.create_schedule_page(app)

        frame.set_label.assert_not_called()
        frame.set_label_widget.assert_called_once()
        expander.set_label.assert_not_called()
        expander.set_label_widget.assert_called_once()


class TestScheduleSavedState(_FreshSchedulePageTestCase):
    """Verify the Schedule tab dirty state is visible to action_dispatch."""

    @patch("schedule_page.Gtk")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_create_schedule_page_sets_saved_state(self, _lst, _mock_gtk):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state.bind_treeview = MagicMock()

        schedule_page.create_schedule_page(app)

        self.assertTrue(hasattr(app, "_schedule_saved_state"))
        self.assertTrue(app._schedule_saved_state)

    @patch("schedule_page.list_profiles", return_value=[])
    def test_page_viewport_sizes_content_by_natural_height(self, _lst):
        """The page viewport uses NATURAL height so the profile table's
        capped window is never crushed at short window heights."""
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state.bind_treeview = MagicMock()

        page = schedule_page.create_schedule_page(app)

        page.get_child.return_value.set_vscroll_policy.assert_called_once_with(
            schedule_page.Gtk.ScrollablePolicy.NATURAL
        )

    @patch("schedule_page.set_button_markup_red")
    def test_tab_switch_restyles_save_button_from_pending(self, mock_red):
        """When the Schedule tab is selected, the Save button must reflect
        any pending changes already in _schedule_pending."""
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {"p1": {"active": True}}
        app._schedule_saved_state = True

        schedule_page.check_schedule_dirty(app)

        mock_red.assert_called_once_with(app._schedule_save_button, True)

    @patch("schedule_page.set_button_markup_red")
    def test_tab_switch_styles_page_tab_red_when_dirty(self, _mock_red):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {"p1": {"active": True}}
        app._schedule_saved_state = True

        schedule_page.check_schedule_dirty(app)

        app.set_page_attention.assert_called_once_with("schedule", "dirty", True)

    @patch("schedule_page.set_button_markup_red")
    def test_tab_switch_clears_save_button_when_clean(self, mock_red):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {}
        app._schedule_saved_state = True

        schedule_page.check_schedule_dirty(app)

        mock_red.assert_called_once_with(app._schedule_save_button, False)


class TestCronConsistency(_FreshSchedulePageTestCase):
    """Verify _check_cron_consistency warns when crontab is out of sync."""

    def _profile(self, name, active=True, hour="12"):
        return {
            "profile_name": name,
            "active": active,
            "tab_type": "backup",
            "cron": {
                "minute": "0",
                "hour": hour,
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
        }

    @patch("schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py")
    def test_missing_line_logged(self, _mock_runner):
        schedule_page = self._import_schedule_page()
        profiles = [self._profile("root-backup-dailybackup2")]
        with temp_config_dir():
            # Write a cron file with only a different profile
            with open(cron_manager.CRON_FILE, "w") as f:
                f.write("0 7 * * * root /fake/runner run root-backup-dailybackup\n")
            with patch("schedule_page.list_profiles", return_value=profiles):
                with capture_logs() as logs:
                    schedule_page._check_cron_consistency(MagicMock())

        self.assertTrue(
            any("out of sync" in msg for msg in logs),
            f"Expected 'out of sync' warning in logs: {logs}",
        )
        self.assertTrue(
            any("root-backup-dailybackup2" in msg for msg in logs),
            f"Expected missing profile in logs: {logs}",
        )

    @patch("schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py")
    def test_in_sync_no_warning(self, _mock_runner):
        schedule_page = self._import_schedule_page()
        profiles = [self._profile("root-backup-dailybackup2")]
        with temp_config_dir():
            import paths

            cron_log = os.path.join(paths.get_log_dir(), "cron.log")
            line = schedule_page.generate_cron_line(
                profiles[0], "/fake/profile_runner.py", cron_log
            )
            with open(cron_manager.CRON_FILE, "w") as f:
                f.write(line + "\n")
            with patch("schedule_page.list_profiles", return_value=profiles):
                with capture_logs() as logs:
                    schedule_page._check_cron_consistency(MagicMock())

        self.assertFalse(
            any("out of sync" in msg for msg in logs),
            f"Did not expect warning when cron file matches: {logs}",
        )


class TestRunNow(_FreshSchedulePageTestCase):
    """Verify the Run Now button launches selected profiles immediately."""

    def _make_app(self, rows, selected_paths):
        app = MagicMock()
        app.schedule_store = FakeScheduleStore(rows)
        app.schedule_view.get_selection.return_value.get_selected_rows.return_value = (
            app.schedule_store,
            [FakeTreePath(p) for p in selected_paths],
        )
        app._running_profiles = set()
        # Live Run Now runs; each holds a real pseudo-terminal until finished.
        app._profile_runs = []
        self.addCleanup(lambda: [run.finish() for run in app._profile_runs])
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {}
        app._schedule_ignore_changes = False
        # A MagicMock auto-attr tracker would answer any_running() with a
        # truthy mock; give the idle answer explicitly.
        app.dataset_actions = SimpleNamespace(any_running=lambda: False)
        app.schedule_cron_entries = {
            "minute": MagicMock(),
            "hour": MagicMock(),
            "day": MagicMock(),
            "month": MagicMock(),
            "weekday": MagicMock(),
            "condition": MagicMock(),
        }
        app.schedule_comment_entry = MagicMock()
        return app

    def _make_popen(self, stdout_data="", stderr_data=""):
        process = MagicMock()
        process.stdout.fileno.return_value = 10
        process.stderr.fileno.return_value = 11
        process.pid = 12345
        process.stdout.read.side_effect = [stdout_data.encode(), b""]
        process.stderr.read.side_effect = [stderr_data.encode(), b""]
        return process

    def test_treeview_uses_multiple_selection(self):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        with (
            patch.object(schedule_page, "list_profiles", return_value=[]),
            patch.object(schedule_page, "set_button_markup_red"),
            patch.object(schedule_page, "Gtk") as mock_gtk_module,
        ):
            schedule_page.create_schedule_page(app)

        selection = app.schedule_view.get_selection()
        selection.set_mode.assert_called_once_with(mock_gtk_module.SelectionMode.MULTIPLE)

    @patch("schedule_page.set_button_markup_red")
    def test_run_now_with_no_selection_warns(self, _mock_red):
        schedule_page = self._import_schedule_page()
        app = self._make_app([], [])

        with (
            patch("schedule_page.subprocess.Popen") as mock_popen,
            patch("schedule_page.log_msg") as mock_log,
        ):
            schedule_page.on_schedule_run_now(app)

        mock_popen.assert_not_called()
        mock_log.assert_called_once_with("WARN: No profile selected")

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    def test_run_now_launches_selected_profiles(
        self, mock_child_watch, mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        schedule_page = self._import_schedule_page()
        rows = [
            [False, "p1", "backup", "* * * * *", "", "next", ""],
            [False, "p2", "offsite", "* * * * *", "", "next", ""],
        ]
        app = self._make_app(rows, [0, 1])

        process1 = self._make_popen(stdout_data="out1")
        process2 = self._make_popen(stdout_data="out2")
        mock_popen = MagicMock(side_effect=[process1, process2])

        with (
            patch("schedule_page.subprocess.Popen", mock_popen),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
        ):
            schedule_page.on_schedule_run_now(app)

        self.assertEqual(mock_popen.call_count, 2)
        self.assertEqual(
            mock_popen.call_args_list[0][0][0],
            [sys.executable, "/fake/profile_runner.py", "run", "p1", "--ignore-schedule"],
        )
        self.assertEqual(
            mock_popen.call_args_list[1][0][0],
            [sys.executable, "/fake/profile_runner.py", "run", "p2", "--ignore-schedule"],
        )
        self.assertEqual(app._running_profiles, {"p1", "p2"})
        self.assertEqual(mock_io_add_watch.call_count, 4)
        mock_child_watch.assert_called()
        # Each child has its own terminal, its own run, and its own watches.
        self.assertEqual([run.label for run in app._profile_runs], ["p1", "p2"])
        for index, call in enumerate(mock_popen.call_args_list):
            self.assertIsInstance(call[1]["stdin"], int, f"child {index} has no terminal")
            self.assertEqual(call[1]["env"]["ZFSUTILITIES_INPUT_HOLD"], "Y")
        watches = mock_io_add_watch.call_args_list
        for call, profile_name in zip(watches, ["p1", "p1", "p2", "p2"]):
            self.assertIs(call[0][3], schedule_page._on_profile_output)
            self.assertEqual(call[0][4].label, profile_name)

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    def test_run_now_child_env_carries_the_package_dir(
        self, _mock_child_watch, _mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        """A Python job of the run can import input_hold, as a tab Run job can."""
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()

        with (
            patch("schedule_page.subprocess.Popen", return_value=process) as mock_popen,
            patch(
                "schedule_page._resolve_profile_runner_path",
                return_value="/fake/profile_runner.py",
            ),
            patch.dict(os.environ, {"PYTHONPATH": "/prior/entry"}),
        ):
            schedule_page.on_schedule_run_now(app)

        env = mock_popen.call_args[1]["env"]
        package_dir = os.path.dirname(os.path.abspath(schedule_page.__file__))
        self.assertEqual(env["PYTHONPATH"].split(os.pathsep), [package_dir, "/prior/entry"])

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    def test_run_now_ignores_active_flag(
        self, _mock_child_watch, _mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        schedule_page = self._import_schedule_page()
        rows = [[False, "inactive", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()

        with (
            patch("schedule_page.subprocess.Popen", return_value=process),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
        ):
            schedule_page.on_schedule_run_now(app)

        self.assertIn("inactive", app._running_profiles)

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    def test_run_now_logs_profile_output_with_prefix(self, _mock_set_blocking, _mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen(stdout_data="line1\nline2")

        captured = []
        with (
            patch("schedule_page.subprocess.Popen", return_value=process),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
            patch("schedule_page.log_msg", side_effect=captured.append),
            patch("schedule_page.os.read", return_value=b"line1\nline2\n"),
        ):
            schedule_page.on_schedule_run_now(app)
            # Simulate the io_add_watch callback directly
            callback = schedule_page._log_profile_line
            callback(process.stdout.fileno(), schedule_page.GLib.IOCondition.IN, app, "p1", "[p1] ")

        self.assertTrue(
            any("[p1] line1" in msg for msg in captured), f"Expected prefixed line1 in {captured}"
        )
        self.assertTrue(
            any("[p1] line2" in msg for msg in captured), f"Expected prefixed line2 in {captured}"
        )

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    @patch("schedule_page.log_msg")
    def test_run_now_holds_a_question_and_delivers_the_answer(
        self, mock_log, _mock_child_watch, mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        """A step's prompt marker becomes an input event; the reply reaches the step."""
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()
        real_open = schedule_page.open_silent_pty
        ends = {}

        def open_pty():
            ends["master"], ends["slave"] = real_open()
            self.addCleanup(os.close, ends["slave"])
            return ends["master"], ends["slave"]

        prompt = "Choice [W/S/A/F]: "
        with (
            patch("schedule_page.subprocess.Popen", return_value=process),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
            patch("schedule_page.open_silent_pty", side_effect=open_pty),
            # Keep the child's end open here: no real child holds it.
            patch("schedule_page._close_fd"),
        ):
            schedule_page.on_schedule_run_now(app)
            run = app._profile_runs[0]
            callback, watched = mock_io_add_watch.call_args_list[1][0][3:5]
            self.assertIs(watched, run)
            with patch(
                "schedule_page.os.read",
                return_value=f"ZFSU-INPUT-REQ|u1|{prompt}\nINFO: plain\n".encode(),
            ):
                self.assertTrue(
                    callback(process.stderr.fileno(), schedule_page.GLib.IOCondition.IN, watched)
                )
            app._on_input_event.assert_called_once_with(run, "req", "u1", prompt.strip())
            run.send_input("S")
            os.set_blocking(ends["slave"], False)
            self.assertEqual(os.read(ends["slave"], 16), b"S\n")

        logged = [c.args[0] for c in mock_log.call_args_list]
        self.assertIn("[p1] INFO: plain", logged)
        self.assertFalse(any("ZFSU-INPUT" in msg for msg in logged), logged)

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    def test_run_now_pv_line_through_the_run_updates_status_label(
        self, _mock_child_watch, mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        """A pv progress line read through the run updates the status label."""
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()
        pv_line = "0:00:05 [28.1MiB/s] [===> ] 20% ETA 0:00:20"

        with (
            patch("schedule_page.subprocess.Popen", return_value=process),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
        ):
            schedule_page.on_schedule_run_now(app)
            callback, watched = mock_io_add_watch.call_args_list[0][0][3:5]
            with patch("schedule_page.os.read", return_value=(pv_line + "\n").encode()):
                callback(process.stdout.fileno(), schedule_page.GLib.IOCondition.IN, watched)

        app._update_progress.assert_any_call(0.2, f"[p1] {pv_line}")

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    @patch("schedule_page.log_msg")
    def test_run_now_without_a_terminal_launches_headless(
        self, mock_log, _mock_child_watch, mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        """No pseudo-terminal: the run starts unattached and the operator is told."""
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()

        with (
            patch("schedule_page.subprocess.Popen", return_value=process) as mock_popen,
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
            patch("schedule_page.open_silent_pty", side_effect=OSError("no pseudo-terminal")),
        ):
            schedule_page.on_schedule_run_now(app)

        kwargs = mock_popen.call_args[1]
        self.assertIsNone(kwargs["stdin"])
        self.assertNotIn("ZFSUTILITIES_INPUT_HOLD", kwargs["env"])
        self.assertEqual(app._profile_runs, [])
        self.assertEqual(mock_io_add_watch.call_count, 2)
        for call in mock_io_add_watch.call_args_list:
            self.assertIs(call[0][3], schedule_page._log_profile_line)
            self.assertEqual(call[0][4:], (app, "p1", "[p1] "))
        warnings = [c.args[0] for c in mock_log.call_args_list if c.args[0].startswith("WARN:")]
        self.assertEqual(len(warnings), 1)
        self.assertIn(
            "No pseudo-terminal for p1 (no pseudo-terminal); running headless", warnings[0]
        )

    @patch("schedule_page.log_msg")
    def test_on_profile_finished_releases_the_run(self, mock_log):
        """The child's exit closes its terminal and withdraws its held question."""
        schedule_page = self._import_schedule_page()
        app = self._make_app([], [])
        app._running_profiles.add("p1")
        process = MagicMock()
        master_read, master_write = os.pipe()
        self.addCleanup(os.close, master_read)
        run = schedule_page.ProfileRun(
            "p1",
            process,
            master_write,
            on_line=MagicMock(),
            input_event=app._on_input_event,
            log_func=MagicMock(),
        )
        app._profile_runs.append(run)

        schedule_page._on_profile_finished(12345, 0, (app, "p1", process))

        self.assertEqual(app._profile_runs, [])
        self.assertFalse(run.running)
        with self.assertRaises(OSError):
            os.fstat(master_write)
        app._on_input_event.assert_called_once_with(run, "clear", None, None)

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    @patch("schedule_page.log_msg")
    def test_run_now_watch_failure_releases_the_run(
        self, mock_log, mock_child_watch, _mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        """A run that cannot be watched gives up its terminal at once."""
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()
        mock_child_watch.side_effect = TypeError("expected at most 4 positional arguments")

        with (
            patch("schedule_page.subprocess.Popen", return_value=process),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
        ):
            schedule_page.on_schedule_run_now(app)

        self.assertEqual(app._profile_runs, [])
        process.terminate.assert_called_once()

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    def test_run_now_child_watch_uses_new_signature(
        self, mock_child_watch, mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        """Regression: child_watch_add must use the modern GLib signature."""
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()

        with (
            patch("schedule_page.subprocess.Popen", return_value=process),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
        ):
            schedule_page.on_schedule_run_now(app)

        self.assertEqual(mock_child_watch.call_count, 1)
        args = mock_child_watch.call_args[0]
        self.assertEqual(args[0], schedule_page.GLib.PRIORITY_DEFAULT)
        self.assertEqual(args[1], process.pid)
        self.assertIs(args[2], schedule_page._on_profile_finished)
        self.assertIs(args[3][0], app)
        self.assertEqual(args[3][1], "p1")
        self.assertIs(args[3][2], process)

    @patch("schedule_page.log_msg")
    def test_on_profile_finished_reaps_and_updates_state(self, mock_log):
        """_on_profile_finished must unpack the tuple user_data correctly."""
        schedule_page = self._import_schedule_page()
        app = self._make_app([], [])
        app._running_profiles.add("p1")
        process = MagicMock()

        schedule_page._on_profile_finished(12345, 0, (app, "p1", process))

        process.wait.assert_called_once()
        self.assertNotIn("p1", app._running_profiles)
        mock_log.assert_called_once_with("INFO: Profile finished: p1")
        app.update_action_buttons.assert_called_once_with("schedule")

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    @patch("schedule_page.log_msg")
    def test_run_now_watch_failure_is_fatal(
        self, mock_log, mock_child_watch, _mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        """If GLib watch setup fails, the run aborts and a FATAL is logged."""
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()
        mock_child_watch.side_effect = TypeError("expected at most 4 positional arguments")

        with (
            patch("schedule_page.subprocess.Popen", return_value=process),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
        ):
            schedule_page.on_schedule_run_now(app)

        process.terminate.assert_called_once()
        self.assertNotIn("p1", app._running_profiles)
        app.update_action_buttons.assert_called_with("schedule")
        warn_calls = [c for c in mock_log.call_args_list if c[0] and c[0][0].startswith("WARN:")]
        self.assertEqual(len(warn_calls), 1)
        self.assertIn(
            "expected at most 4 positional arguments",
            warn_calls[0][0][0],
        )

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    @patch("schedule_page.GLib.io_add_watch")
    @patch("schedule_page.GLib.child_watch_add")
    def test_run_now_shows_status_label(
        self, _mock_child_watch, _mock_io_add_watch, _mock_set_blocking, _mock_red
    ):
        """The global status label appears when the first profile starts."""
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()

        with (
            patch("schedule_page.subprocess.Popen", return_value=process),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
        ):
            schedule_page.on_schedule_run_now(app)

        app._update_progress.assert_called_with(0.0, "Running profile: p1")

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page.os.set_blocking")
    def test_run_now_pv_line_updates_status_label(self, _mock_set_blocking, _mock_red):
        """A pv progress line from the profile updates the status label."""
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        process = self._make_popen()
        pv_line = "0:00:05 [28.1MiB/s] [===> ] 20% ETA 0:00:20"

        with (
            patch("schedule_page.subprocess.Popen", return_value=process),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
            patch("schedule_page.os.read", return_value=(pv_line + "\n").encode()),
        ):
            schedule_page.on_schedule_run_now(app)
            callback = schedule_page._log_profile_line
            callback(process.stdout.fileno(), schedule_page.GLib.IOCondition.IN, app, "p1", "[p1] ")

        app._update_progress.assert_any_call(0.2, f"[p1] {pv_line}")

    @patch("schedule_page.log_msg")
    def test_on_profile_finished_hides_status_label(self, mock_log):
        """The status label is hidden when the last profile finishes."""
        schedule_page = self._import_schedule_page()
        app = self._make_app([], [])
        app._running_profiles.add("p1")
        process = MagicMock()

        schedule_page._on_profile_finished(12345, 0, (app, "p1", process))

        self.assertNotIn("p1", app._running_profiles)
        app._update_progress.assert_called_with(None, "")

    def test_on_profile_finished_leaves_label_when_runner_active(self):
        """Do not hide the status label if an interactive runner is active."""
        schedule_page = self._import_schedule_page()
        app = self._make_app([], [])
        app._running_profiles.add("p1")
        app.backup_runner.running = True
        process = MagicMock()

        schedule_page._on_profile_finished(12345, 0, (app, "p1", process))

        app._update_progress.assert_not_called()


class TestScheduleDelete(_FreshSchedulePageTestCase):
    """Verify the Delete button works with the MULTIPLE-selection TreeView."""

    def _make_app(self, rows, selected_paths):
        app = MagicMock()
        app.schedule_store = FakeScheduleStore(rows)
        app.schedule_view.get_selection.return_value.get_selected_rows.return_value = (
            app.schedule_store,
            [FakeTreePath(p) for p in selected_paths],
        )
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {}
        app._schedule_ignore_changes = False
        app.schedule_cron_entries = {
            "minute": MagicMock(),
            "hour": MagicMock(),
            "day": MagicMock(),
            "month": MagicMock(),
            "weekday": MagicMock(),
            "condition": MagicMock(),
        }
        app.schedule_comment_entry = MagicMock()
        return app

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page._refresh_profile_list")
    @patch("schedule_page._regenerate_cron")
    @patch("schedule_page.delete_profile")
    @patch("schedule_page.Gtk.MessageDialog")
    def test_delete_removes_first_selected_profile(
        self, mock_dialog, mock_delete, mock_regenerate, mock_refresh, _mock_red
    ):
        schedule_page = self._import_schedule_page()
        rows = [
            [True, "p1", "backup", "0 2 * * *", "", "next", ""],
            [False, "p2", "offsite", "0 3 * * *", "", "next", ""],
        ]
        app = self._make_app(rows, [0, 1])
        mock_dialog.return_value.run.return_value = schedule_page.Gtk.ResponseType.YES

        schedule_page.on_schedule_delete(app)

        mock_delete.assert_called_once_with("p1")
        mock_regenerate.assert_called_once_with(app)
        mock_refresh.assert_called_once_with(app)

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page._refresh_profile_list")
    @patch("schedule_page._regenerate_cron")
    @patch("schedule_page.delete_profile")
    @patch("schedule_page.Gtk.MessageDialog")
    def test_delete_cancel_does_nothing(
        self, mock_dialog, mock_delete, mock_regenerate, mock_refresh, _mock_red
    ):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows, [0])
        mock_dialog.return_value.run.return_value = schedule_page.Gtk.ResponseType.NO

        schedule_page.on_schedule_delete(app)

        mock_delete.assert_not_called()
        mock_regenerate.assert_not_called()
        mock_refresh.assert_not_called()

    @patch("schedule_page.set_button_markup_red")
    @patch("schedule_page._refresh_profile_list")
    @patch("schedule_page._regenerate_cron")
    @patch("schedule_page.delete_profile")
    @patch("schedule_page.log_msg")
    def test_delete_with_no_selection_warns(
        self, mock_log, mock_delete, mock_regenerate, mock_refresh, _mock_red
    ):
        schedule_page = self._import_schedule_page()
        app = self._make_app([], [])

        schedule_page.on_schedule_delete(app)

        mock_log.assert_called_once_with("WARN: No profile selected")
        mock_delete.assert_not_called()
        mock_regenerate.assert_not_called()
        mock_refresh.assert_not_called()


class TestRefreshSchedulePage(_FreshSchedulePageTestCase):
    """Verify refresh_schedule_page updates Next Run and preserves state."""

    COL_ACTIVE = 0
    COL_NAME = 1
    COL_TYPE = 2
    COL_SCHEDULE = 3
    COL_COMMENT = 4
    COL_NEXT_RUN = 5
    COL_NEXT_RUN_SORT = 6

    def setUp(self):
        super().setUp()
        # Pin the local zone: the Next Run decoration compares the UTC date
        # with the local date, so exact-string assertions must not depend on
        # the host zone.
        self._orig_tz = os.environ.get("TZ")
        os.environ["TZ"] = "America/New_York"
        time.tzset()

    def tearDown(self):
        if self._orig_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self._orig_tz
        time.tzset()

    def _make_app(self, rows, selected_paths=None):
        app = MagicMock()
        app.schedule_store = FakeScheduleStore(rows)
        selection = MagicMock()
        if selected_paths is None:
            selection.get_selected_rows.return_value = (app.schedule_store, [])
        else:
            selection.get_selected_rows.return_value = (
                app.schedule_store,
                [FakeTreePath(p) for p in selected_paths],
            )
        app.schedule_view.get_selection.return_value = selection
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {}
        app._schedule_ignore_changes = False
        return app

    @patch("schedule_page.log_msg")
    @patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN])
    @patch("schedule_page.load_profile")
    @patch("schedule_page.set_button_markup_red")
    def test_refresh_updates_next_run_in_place(self, _mock_red, mock_load, _mock_next, _mock_log):
        schedule_page = self._import_schedule_page()
        # An earlier unpatched refresh in the same process/minute may have
        # cached the real-clock strings under the same key, which would
        # bypass the next_run_times mock (the 2026-10-13 full-suite
        # date-dependent failure); clear so the mock is used.
        schedule_page._NEXT_RUN_CACHE.clear()
        rows = [[True, "p1", "backup", "* * * * *", "", "old run", ""]]
        app = self._make_app(rows)
        profile = {
            "profile_name": "p1",
            "active": True,
            "tab_type": "backup",
            "cron": {"minute": "*", "hour": "*", "day": "*", "month": "*", "weekday": "*"},
        }
        mock_load.return_value = profile

        with patch("schedule_page.list_profiles", return_value=[profile]):
            schedule_page.refresh_schedule_page(app, sync=True)

        self.assertEqual(
            app.schedule_store.get_value(0, self.COL_NEXT_RUN),
            # SAMPLE_NEXT_RUN is 10:00 EDT = 14:00 UTC, same calendar day,
            # so the backup profile's display stays bare (no bucket word,
            # no UTC-edge hint).
            "Sun Jun 15 2025 10:00",
        )
        self.assertEqual(
            app.schedule_store.get_value(0, self.COL_NEXT_RUN_SORT),
            "2025-06-15 10:00",
        )

    @patch("schedule_page.log_msg")
    @patch("schedule_page._refresh_profile_list")
    @patch("schedule_page.set_button_markup_red")
    def test_refresh_rebuilds_when_profile_list_changes(self, _mock_red, mock_refresh, _mock_log):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows)
        profiles = [
            {
                "profile_name": "p1",
                "active": True,
                "tab_type": "backup",
                "cron": {"minute": "*", "hour": "*", "day": "*", "month": "*", "weekday": "*"},
            },
            {
                "profile_name": "p2",
                "active": False,
                "tab_type": "offsite",
                "cron": {"minute": "0", "hour": "2", "day": "*", "month": "*", "weekday": "*"},
            },
        ]

        with patch("schedule_page.list_profiles", return_value=profiles):
            schedule_page.refresh_schedule_page(app, sync=True)

        # The store should have been rebuilt with both profiles.
        store_names = {row[self.COL_NAME] for row in app.schedule_store}
        self.assertEqual(store_names, {"p1", "p2"})
        mock_refresh.assert_not_called()

    @patch("schedule_page.log_msg")
    @patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN])
    @patch("schedule_page.load_profile")
    @patch("schedule_page.set_button_markup_red")
    def test_refresh_preserves_pending_changes(self, _mock_red, mock_load, _mock_next, _mock_log):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "old run", ""]]
        app = self._make_app(rows)
        app._schedule_pending = {"p1": {"active": False}}
        profile = {
            "profile_name": "p1",
            "active": True,
            "tab_type": "backup",
            "cron": {"minute": "*", "hour": "*", "day": "*", "month": "*", "weekday": "*"},
        }
        mock_load.return_value = profile

        with patch("schedule_page.list_profiles", return_value=[profile]):
            schedule_page.refresh_schedule_page(app, sync=True)

        self.assertEqual(app._schedule_pending, {"p1": {"active": False}})

    @patch("schedule_page.log_msg")
    @patch("schedule_page._refresh_profile_list")
    @patch("schedule_page.set_button_markup_red")
    def test_refresh_clears_pending_for_deleted_profile(self, mock_red, mock_refresh, _mock_log):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = self._make_app(rows)
        app._schedule_pending = {"p1": {"active": False}, "p2": {"active": True}}
        profiles = [
            {
                "profile_name": "p2",
                "active": True,
                "tab_type": "offsite",
                "cron": {"minute": "0", "hour": "2", "day": "*", "month": "*", "weekday": "*"},
            },
        ]

        with patch("schedule_page.list_profiles", return_value=profiles):
            schedule_page.refresh_schedule_page(app, sync=True)

        self.assertEqual(app._schedule_pending, {"p2": {"active": True}})
        mock_red.assert_called_once_with(app._schedule_save_button, True)

    @patch("schedule_page.log_msg")
    @patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN])
    @patch("schedule_page.load_profile")
    def test_refresh_restores_selection(self, mock_load, _mock_next, _mock_log):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "old run", ""]]
        app = self._make_app(rows, selected_paths=[0])
        profile = {
            "profile_name": "p1",
            "active": True,
            "tab_type": "backup",
            "cron": {"minute": "*", "hour": "*", "day": "*", "month": "*", "weekday": "*"},
        }
        mock_load.return_value = profile

        with patch("schedule_page.list_profiles", return_value=[profile]):
            schedule_page.refresh_schedule_page(app, sync=True)

        selection = app.schedule_view.get_selection()
        selection.unselect_all.assert_called_once()
        selection.select_iter.assert_called_once()


class TestRefreshScheduleAsync(_FreshSchedulePageTestCase):
    """Verify the default async refresh path does not block the main thread."""

    def test_async_refresh_starts_background_thread(self):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = MagicMock()
        app.schedule_store = FakeScheduleStore(rows)
        app.schedule_view.get_selection.return_value.get_selected_rows.return_value = (
            app.schedule_store,
            [],
        )
        app._schedule_pending = {}
        app._schedule_refresh_in_progress = False

        with patch.object(schedule_page, "threading") as mock_threading:
            schedule_page.refresh_schedule_page(app, sync=False)

        mock_threading.Thread.assert_called_once()
        _, kwargs = mock_threading.Thread.call_args
        self.assertTrue(kwargs.get("daemon"))
        self.assertEqual(kwargs["target"], schedule_page._schedule_refresh_worker)
        # UI state is captured on the main thread and passed to the worker.
        self.assertEqual(kwargs["args"], (app, [], {"p1"}))

    def test_async_refresh_coalesces_overlapping_requests(self):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "* * * * *", "", "next", ""]]
        app = MagicMock()
        app.schedule_store = FakeScheduleStore(rows)
        app.schedule_view.get_selection.return_value.get_selected_rows.return_value = (
            app.schedule_store,
            [],
        )
        app._schedule_refresh_in_progress = True

        with patch.object(schedule_page, "threading") as mock_threading:
            schedule_page.refresh_schedule_page(app, sync=False)

        self.assertTrue(app._schedule_refresh_pending)
        mock_threading.Thread.assert_not_called()


class TestScheduleRefreshData(_FreshSchedulePageTestCase):
    """Verify data gathering uses the UI state captured on the main thread."""

    def test_gather_uses_captured_selection_and_store_names(self):
        schedule_page = self._import_schedule_page()
        schedule_page._NEXT_RUN_CACHE.clear()
        profile = {
            "profile_name": "p1",
            "active": True,
            "tab_type": "backup",
            "cron": {"minute": "0", "hour": "2", "day": "*", "month": "*", "weekday": "*"},
        }

        with patch("schedule_page.list_profiles", return_value=[profile]):
            with patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN]):
                data = schedule_page._gather_schedule_refresh_data(MagicMock(), ["p1"], {"p1"})

        self.assertEqual(data["selected_names"], ["p1"])
        self.assertEqual(data["store_names"], {"p1"})
        self.assertEqual(data["profile_names"], {"p1"})
        self.assertEqual(len(data["rows"]), 1)


class TestLogProfileLine(_FreshSchedulePageTestCase):
    """Verify _log_profile_line updates status for pv lines but does not log them."""

    def _call_log_profile_line(self, schedule_page, app):
        """Call _log_profile_line with a numeric IOCondition mask.

        Patches GLib.IOCondition.IN locally so the bitmask test passes without
        mutating the module-level mock used by other tests.
        """
        with patch.object(schedule_page.GLib.IOCondition, "IN", 1):
            return schedule_page._log_profile_line(0, 1, app, "my-profile", "[my-profile] ")

    def test_pv_line_updates_status_but_not_logged(self):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        pv_line = (
            " 253MiB 0:00:05 [47.2MiB/s] [=========>                           ] 21% ETA 0:00:18"
        )
        with (
            patch("schedule_page.os.read", return_value=pv_line.encode()),
            patch("schedule_page.log_msg") as mock_log,
            patch("schedule_page._update_profile_status") as mock_status,
        ):
            result = self._call_log_profile_line(schedule_page, app)
        self.assertTrue(result)
        mock_status.assert_called_once_with(app, "my-profile", pv_line)
        mock_log.assert_not_called()

    def test_non_pv_line_is_logged(self):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        normal_line = "INFO: Step finished"
        with (
            patch("schedule_page.os.read", return_value=normal_line.encode()),
            patch("schedule_page.log_msg") as mock_log,
            patch("schedule_page._update_profile_status") as mock_status,
        ):
            result = self._call_log_profile_line(schedule_page, app)
        self.assertTrue(result)
        mock_status.assert_not_called()
        mock_log.assert_called_once_with("[my-profile] INFO: Step finished")


class TestConditionField(_FreshSchedulePageTestCase):
    """Verify the optional shell condition field in the Schedule tab."""

    def _make_app(self, rows):
        app = MagicMock()
        # Real dict config: the paths section must be complete so no test
        # triggers seed persistence against the real configuration file.
        app.config = {"paths": dict(_FAKE_PATHS)}
        app.schedule_store = FakeScheduleStore(rows)
        app.schedule_view.get_selection.return_value.get_selected_rows.return_value = (
            app.schedule_store,
            [FakeTreePath(0)],
        )
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {}
        app._schedule_ignore_changes = False
        app.schedule_cron_entries = {
            "minute": MagicMock(),
            "hour": MagicMock(),
            "day": MagicMock(),
            "month": MagicMock(),
            "weekday": MagicMock(),
            "condition": MagicMock(),
        }
        app.schedule_comment_entry = MagicMock()
        return app

    @patch("schedule_page.Gtk")
    @patch("schedule_page.list_profiles", return_value=[])
    def test_condition_entry_is_wider_than_cron_fields(self, _lst, mock_gtk):
        schedule_page = self._import_schedule_page()
        app = MagicMock()
        app._ui_state = MagicMock()

        schedule_page.create_schedule_page(app)

        condition_entry = app.schedule_cron_entries["condition"]
        width_calls = condition_entry.set_width_chars.call_args_list
        self.assertTrue(width_calls)
        self.assertGreater(max(call[0][0] for call in width_calls), 15)

    @patch("schedule_page.set_button_markup_red")
    def test_condition_edit_marks_save_red(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
                "condition": "",
            },
        }
        for key in app.schedule_cron_entries:
            app.schedule_cron_entries[key].get_text.return_value = saved_profile["cron"].get(
                key, ""
            )
        app.schedule_cron_entries["condition"].get_text.return_value = "[ $(date +%d) -ge 28 ]"

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_cron_entry_changed(None, app)

        self.assertIn("p1", app._schedule_pending)
        self.assertEqual(
            app._schedule_pending["p1"]["cron"]["condition"],
            "[ $(date +%d) -ge 28 ]",
        )
        mock_red.assert_called_with(app._schedule_save_button, True)

    @patch("schedule_page.set_button_markup_red")
    def test_save_writes_condition(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
                "condition": "",
            },
        }
        app._schedule_pending = {
            "p1": {
                "cron": {
                    "minute": "0",
                    "hour": "2",
                    "day": "*",
                    "month": "*",
                    "weekday": "*",
                    "condition": "[ $(date +%d) -ge 28 ]",
                }
            }
        }
        saved = []

        def fake_save(profile):
            saved.append(dict(profile))

        with (
            patch("schedule_page.load_profile", return_value=dict(saved_profile)),
            patch("schedule_page.save_profile", side_effect=fake_save),
            patch("schedule_page.list_profiles", return_value=[dict(saved_profile)]),
            patch("schedule_page.write_cron_file") as mock_write_cron,
            patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN]),
        ):
            schedule_page.on_schedule_save(app)

        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["cron"]["condition"], "[ $(date +%d) -ge 28 ]")
        mock_write_cron.assert_called_once()
        self.assertFalse(app._schedule_pending)

    @patch("schedule_page.set_button_markup_red")
    def test_revert_restores_condition(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
                "condition": "[ $(date +%d) -ge 28 ]",
            },
        }
        app._schedule_pending = {
            "p1": {
                "cron": {
                    "minute": "0",
                    "hour": "2",
                    "day": "*",
                    "month": "*",
                    "weekday": "*",
                    "condition": "",
                }
            }
        }

        with (
            patch("schedule_page.load_profile", return_value=saved_profile),
            patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN]),
        ):
            schedule_page.on_schedule_revert(app)

        self.assertFalse(app._schedule_pending)
        condition_entry = app.schedule_cron_entries["condition"]
        condition_entry.set_text.assert_called_with("[ $(date +%d) -ge 28 ]")

    @patch("schedule_page.set_button_markup_red")
    def test_interpretation_mentions_condition(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        for key in app.schedule_cron_entries:
            app.schedule_cron_entries[key].get_text.return_value = "*"
        app.schedule_cron_entries["condition"].get_text.return_value = "[ $(date +%d) -ge 28 ]"

        schedule_page._update_interpretation(app)

        markup = app.schedule_interpret_label.set_markup.call_args[0][0]
        self.assertIn("only when the shell condition exits 0", markup)

    @patch("schedule_page.set_button_markup_red")
    def test_missing_condition_key_does_not_mark_dirty(self, mock_red):
        """Old profiles without a condition key should not be dirty on selection."""
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
        }
        for key in app.schedule_cron_entries:
            app.schedule_cron_entries[key].get_text.return_value = saved_profile["cron"].get(
                key, "" if key == "condition" else "*"
            )

        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_selection_changed(selection, app)

        self.assertFalse(app._schedule_pending)
        mock_red.assert_called_with(app._schedule_save_button, False)

    @patch("schedule_page.set_button_markup_red")
    def test_crontab_entry_shows_condition(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[True, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": True,
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
                "condition": "[ $(date +%d) -ge 28 ]",
            },
            "config": {"source": "tank/src"},
        }
        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with (
            patch("schedule_page.load_profile", return_value=saved_profile),
            patch(
                "schedule_page._resolve_profile_runner_path", return_value="/fake/profile_runner.py"
            ),
        ):
            schedule_page._on_selection_changed(selection, app)

        actual = app.schedule_summary_textview.get_buffer().set_text.call_args[0][0]
        expected_cron_line = schedule_page.generate_cron_line(
            saved_profile, "/fake/profile_runner.py", _FAKE_PATHS["cron_log"]
        )
        self.assertIn(expected_cron_line, actual)
        # The condition's % is backslash-escaped in the cron entry (cron
        # terminates the command at a bare %), so the preview shows the
        # escaped form — the exact text that reaches /etc/cron.d.
        self.assertIn(r"[ $(date +\%d) -ge 28 ]", actual)


class TestNextRunCache(_FreshSchedulePageTestCase):
    """Verify next-run caching is time-bucketed to avoid stale values."""

    @patch("schedule_page.next_run_times")
    def test_cache_hits_within_same_minute(self, mock_next):
        schedule_page = self._import_schedule_page()
        schedule_page._NEXT_RUN_CACHE.clear()
        mock_next.return_value = [SAMPLE_NEXT_RUN]
        cron = {"minute": "0", "hour": "2", "day": "*", "month": "*", "weekday": "*"}

        fixed = datetime(2025, 6, 15, 9, 0, 0, tzinfo=timezone(-timedelta(hours=4)))
        with patch.object(schedule_page, "datetime") as mock_dt:
            mock_dt.now.return_value = fixed
            result1 = schedule_page._next_run_strings(cron)
            result2 = schedule_page._next_run_strings(cron)

        self.assertEqual(result1, result2)
        mock_next.assert_called_once()

    @patch("schedule_page.next_run_times")
    def test_cache_misses_after_minute_changes(self, mock_next):
        schedule_page = self._import_schedule_page()
        schedule_page._NEXT_RUN_CACHE.clear()
        mock_next.return_value = [SAMPLE_NEXT_RUN]
        cron = {"minute": "0", "hour": "2", "day": "*", "month": "*", "weekday": "*"}

        first = datetime(2025, 6, 15, 9, 0, 0, tzinfo=timezone(-timedelta(hours=4)))
        second = datetime(2025, 6, 15, 9, 1, 0, tzinfo=timezone(-timedelta(hours=4)))
        with patch.object(schedule_page, "datetime") as mock_dt:
            mock_dt.now.side_effect = [first, second]
            schedule_page._next_run_strings(cron)
            schedule_page._next_run_strings(cron)

        self.assertEqual(mock_next.call_count, 2)


class TestCommentColumn(_FreshSchedulePageTestCase):
    """Verify comment display and editing on the Schedule page."""

    COL_COMMENT = 4

    def _make_app(self, rows):
        app = MagicMock()
        # Real dict config: the paths section must be complete so no test
        # triggers seed persistence against the real configuration file.
        app.config = {"paths": dict(_FAKE_PATHS)}
        app.schedule_store = FakeScheduleStore(rows)
        app.schedule_view.get_selection.return_value.get_selected_rows.return_value = (
            app.schedule_store,
            [FakeTreePath(0)],
        )
        app._schedule_save_button = MagicMock()
        app._schedule_pending = {}
        app._schedule_ignore_changes = False
        app.schedule_cron_entries = {
            "minute": MagicMock(),
            "hour": MagicMock(),
            "day": MagicMock(),
            "month": MagicMock(),
            "weekday": MagicMock(),
            "condition": MagicMock(),
        }
        app.schedule_comment_entry = MagicMock()
        return app

    @patch("schedule_page.set_button_markup_red")
    def test_comment_loaded_from_profile(self, _mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "tab_type": "backup",
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
            "comment": "Daily backup",
        }

        selection = MagicMock()
        selection.get_selected_rows.return_value = (app.schedule_store, [FakeTreePath(0)])

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_selection_changed(selection, app)

        app.schedule_comment_entry.set_text.assert_called_once_with("Daily backup")

    @patch("schedule_page.set_button_markup_red")
    def test_comment_edit_marks_save_red(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "comment": "",
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
        }
        app.schedule_comment_entry.get_text.return_value = "Daily backup"

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_comment_entry_changed(app.schedule_comment_entry, app)

        self.assertIn("p1", app._schedule_pending)
        self.assertEqual(app._schedule_pending["p1"]["comment"], "Daily backup")
        mock_red.assert_called_with(app._schedule_save_button, True)

    @patch("schedule_page.set_button_markup_red")
    def test_save_writes_comment(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "comment": "",
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
        }
        app._schedule_pending = {"p1": {"comment": "Daily backup"}}
        saved = []

        def fake_save(profile):
            saved.append(dict(profile))

        with (
            patch("schedule_page.load_profile", return_value=dict(saved_profile)),
            patch("schedule_page.save_profile", side_effect=fake_save),
            patch("schedule_page.list_profiles", return_value=[dict(saved_profile)]),
            patch("schedule_page.write_cron_file") as mock_write_cron,
            patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN]),
        ):
            schedule_page.on_schedule_save(app)

        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["comment"], "Daily backup")
        self.assertEqual(
            app.schedule_store.get_value(0, self.COL_COMMENT),
            "Daily backup",
        )
        mock_write_cron.assert_called_once()
        self.assertFalse(app._schedule_pending)
        mock_red.assert_called_with(app._schedule_save_button, False)

    @patch("schedule_page.set_button_markup_red")
    def test_revert_restores_comment(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "changed", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "comment": "Saved comment",
            "cron": {
                "minute": "0",
                "hour": "2",
                "day": "*",
                "month": "*",
                "weekday": "*",
            },
        }
        app._schedule_pending = {"p1": {"comment": "changed"}}

        with (
            patch("schedule_page.load_profile", return_value=saved_profile),
            patch("schedule_page.next_run_times", return_value=[SAMPLE_NEXT_RUN]),
        ):
            schedule_page.on_schedule_revert(app)

        self.assertEqual(app.schedule_store.get_value(0, self.COL_COMMENT), "Saved comment")
        app.schedule_comment_entry.set_text.assert_called_once_with("Saved comment")
        self.assertFalse(app._schedule_pending)
        mock_red.assert_called_with(app._schedule_save_button, False)

    @patch("schedule_page.set_button_markup_red")
    def test_inline_comment_edit_updates_store(self, mock_red):
        schedule_page = self._import_schedule_page()
        rows = [[False, "p1", "backup", "0 2 * * *", "", "next", ""]]
        app = self._make_app(rows)
        saved_profile = {
            "profile_name": "p1",
            "active": False,
            "comment": "",
            "cron": {},
        }

        with patch("schedule_page.load_profile", return_value=saved_profile):
            schedule_page._on_comment_edited(None, "0", "Inline comment", app)

        self.assertEqual(
            app.schedule_store.get_value(0, self.COL_COMMENT),
            "Inline comment",
        )
        app.schedule_comment_entry.set_text.assert_called_once_with("Inline comment")
        self.assertEqual(app._schedule_pending["p1"]["comment"], "Inline comment")
        mock_red.assert_called_with(app._schedule_save_button, True)


if __name__ == "__main__":
    unittest.main()
