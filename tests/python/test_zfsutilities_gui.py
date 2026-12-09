"""Tests for zfsutilities_gui.py window behavior."""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from test_support import (
    capture_logs,
    import_or_skip_gi,
    mock_subprocess,
    reaped_pid,
    requires_gi,
)

pytestmark = requires_gi


@pytest.fixture(autouse=True)
def _ensure_real_gui_module():
    """Bind the real zfsutilities_gui before @patch resolves its targets.

    Under pytest-xdist a worker interleaves suites, and a mock_gtk()-bound
    copy of zfsutilities_gui can be left cached in sys.modules by another
    suite. The @patch decorators on the tests below resolve and patch
    whatever module object is cached at test start; if that object differs
    from the one the test body runs against, the patches and the code under
    test refer to different objects and a test fails intermittently. This
    fixture runs before each test — hence before patch resolution — and
    evicts any mock-bound copy so both sides always use the same real
    module. The suite is skipped wholesale via pytestmark when gi is
    unavailable, so the import below never runs without real bindings.
    """
    cached = sys.modules.get("zfsutilities_gui")
    if cached is not None and isinstance(getattr(cached, "Gtk", None), MagicMock):
        sys.modules.pop("zfsutilities_gui", None)
    import zfsutilities_gui  # noqa: F401


# Module-level via the suite's gi guard: in-function imports of GUI modules
# must sit inside a mock_gtk context (TestGiImportGuards), and
# set_action_tooltip needs none at all.
gui_helpers = import_or_skip_gi("gui_helpers")


def _gui_module():
    """Return the zfsutilities_gui module the @patch decorators patched.

    The autouse fixture above guarantees the cached module is the real
    GObject-bound import before every test starts, so this is always the
    same object the decorators patched. Looked up rather than imported:
    a fresh import here could bind a different module object than the one
    the decorators patched (the flake this fixture exists to prevent), and
    the static import guard in test_gui_infrastructure requires in-function
    GUI imports to carry their own pop.
    """
    return sys.modules["zfsutilities_gui"]


class TestCheckPeerVersionAsync(unittest.TestCase):
    """Unit tests for ZFSUtilitiesWindow._check_peer_version_async."""

    def _make_window(self, version="1.2.3"):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._version = version
            return window, gui

    @patch("zfsutilities_gui._get_peer_host", return_value=None)
    @patch("zfsutilities_gui.threading.Thread")
    def test_single_node_does_not_spawn_thread(self, mock_thread, _mock_peer):
        window, _gui = self._make_window()
        window._check_peer_version_async()
        mock_thread.assert_not_called()

    @patch("zfsutilities_gui._get_peer_host", return_value="compute1")
    @patch("zfsutilities_gui._get_host_version", return_value="1.2.3")
    @patch("zfsutilities_gui.GLib.idle_add")
    @patch("zfsutilities_gui.threading.Thread")
    def test_two_node_spawns_daemon_thread(self, mock_thread, mock_idle, _mock_host, _mock_peer):
        window, gui = self._make_window("1.2.3")
        window._check_peer_version_async()

        mock_thread.assert_called_once()
        self.assertTrue(mock_thread.call_args.kwargs.get("daemon"))

        # Run the thread target synchronously to verify the idle callback.
        target = mock_thread.call_args.kwargs["target"]
        target()
        mock_idle.assert_called_once_with(
            gui._log_peer_version_result, "1.2.3", "compute1", "1.2.3"
        )

    @patch("zfsutilities_gui._get_peer_host", return_value="compute1")
    @patch("zfsutilities_gui._get_host_version", return_value="1.2.4")
    @patch("zfsutilities_gui.GLib.idle_add")
    @patch("zfsutilities_gui.threading.Thread")
    def test_two_node_mismatch_passed_to_idle(self, mock_thread, mock_idle, _mock_host, _mock_peer):
        window, gui = self._make_window("1.2.3")
        window._check_peer_version_async()

        target = mock_thread.call_args.kwargs["target"]
        target()
        mock_idle.assert_called_once_with(
            gui._log_peer_version_result, "1.2.3", "compute1", "1.2.4"
        )

    @patch("zfsutilities_gui._get_peer_host", return_value="compute1")
    @patch("zfsutilities_gui._get_host_version", return_value="unknown")
    @patch("zfsutilities_gui.GLib.idle_add")
    @patch("zfsutilities_gui.threading.Thread")
    def test_two_node_unreachable_passed_to_idle(
        self, mock_thread, mock_idle, _mock_host, _mock_peer
    ):
        window, gui = self._make_window("1.2.3")
        window._check_peer_version_async()

        target = mock_thread.call_args.kwargs["target"]
        target()
        mock_idle.assert_called_once_with(
            gui._log_peer_version_result, "1.2.3", "compute1", "unknown"
        )


class TestStartupSchedulerConvergence(unittest.TestCase):
    """_check_startup_config converges the scheduler drop-ins first."""

    def _make_window(self):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window.config = {"backup": {"pull_steps": [], "send_receive_steps": []}}
            return window

    @patch("zfsutilities_gui._get_peer_host", return_value=None)
    @patch("zfsutilities_gui.get_checkagainst", return_value=[])
    @patch("zfsutilities_gui.get_pools", return_value=[])
    @patch("zfsutilities_gui.converge_scheduler_files")
    def test_startup_converges_scheduler_drop_ins(self, mock_converge, _pools, _check, _peer):
        window = self._make_window()
        window._check_startup_config()
        mock_converge.assert_called_once_with(window.config)


class TestLogMessageDisplayFilter(unittest.TestCase):
    """Tests for ZFSUtilitiesWindow.log_message display filtering."""

    def _make_window(self):
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            buffer_mock = MagicMock()
            buffer_mock.get_tag_table.return_value = MagicMock()
            text_view = MagicMock()
            text_view.get_buffer.return_value = buffer_mock
            window.info_text = text_view
            window.log_scrolled = MagicMock()
            window._info_panel_level = "INFO"
            window._info_panel_short_prefix = True
            window._info_panel_lines = []
            window._log_status_level = None
            return window, buffer_mock

    def _prefix(self, msg):
        return f"/path/file:10: {msg}"

    def test_stores_all_lines(self):
        window, _buf = self._make_window()
        window.log_message(self._prefix("INFO: one"))
        window.log_message(self._prefix("DEBUG: two"))
        self.assertEqual(len(window._info_panel_lines), 2)

    def test_inserts_visible_lines(self):
        window, buf = self._make_window()
        window.log_message(self._prefix("INFO: one"))
        window.log_message(self._prefix("DEBUG: two"))
        self.assertEqual(buf.insert.call_count, 1)
        self.assertIn("INFO: one", buf.insert.call_args[0][1])

    def test_hides_filtered_lines(self):
        window, buf = self._make_window()
        window._info_panel_level = "WARN"
        window.log_message(self._prefix("INFO: one"))
        window.log_message(self._prefix("WARN: two"))
        self.assertEqual(buf.insert.call_count, 1)
        self.assertIn("WARN: two", buf.insert.call_args[0][1])

    def test_raw_lines_are_always_visible(self):
        window, buf = self._make_window()
        window._info_panel_level = "FATAL"
        window.log_message("raw subprocess output")
        self.assertEqual(buf.insert.call_count, 1)
        self.assertIn("raw subprocess output", buf.insert.call_args[0][1])

    def test_updates_status_for_hidden_warnings(self):
        window, _buf = self._make_window()
        window._info_panel_level = "FATAL"
        window.log_message(self._prefix("WARN: hidden"))
        self.assertEqual(window._log_status_level, "WARN")

    def test_render_info_panel_re_filters(self):
        window, buf = self._make_window()
        window.log_message(self._prefix("DEBUG: one"))
        window.log_message(self._prefix("INFO: two"))
        window._info_panel_level = "DEBUG"
        buf.insert.reset_mock()
        buf.set_text.reset_mock()
        with patch("zfsutilities_gui.GLib.idle_add"):
            window._render_info_panel()
        self.assertEqual(buf.set_text.call_count, 1)
        self.assertEqual(buf.insert.call_count, 2)

    def test_render_info_panel_reruns_active_search(self):
        """The re-render replaces every line, so the search must resync.

        Without the refresh, highlights die with the deleted text while
        the counter and stored offsets keep describing the old layout:
        the counter claims matches that are no longer marked, and the
        next Previous/Next paints the current-match highlight at offsets
        belonging to the previous prefix mode.
        """
        window, _buf = self._make_window()
        window.log_message(self._prefix("INFO: one"))
        window.info_search = MagicMock()
        window.info_search.entry.get_text.return_value = "one"
        with patch("zfsutilities_gui.GLib.idle_add"):
            window._render_info_panel()
        window.info_search.refresh.assert_called_once_with()

    def test_render_info_panel_leaves_empty_search_alone(self):
        window, _buf = self._make_window()
        window.log_message(self._prefix("INFO: one"))
        window.info_search = MagicMock()
        window.info_search.entry.get_text.return_value = ""
        with patch("zfsutilities_gui.GLib.idle_add"):
            window._render_info_panel()
        window.info_search.refresh.assert_not_called()

    def test_default_short_prefix_strips_file_line(self):
        window, buf = self._make_window()
        window.log_message(self._prefix("INFO: one"))
        inserted = buf.insert.call_args[0][1]
        # Short prefix shows time only — no date, no host tag, no location.
        self.assertRegex(inserted, r"^\d{2}:\d{2}:\d{2}  INFO: one")
        self.assertNotIn("/path/file:10:", inserted)

    def test_long_prefix_shows_file_line(self):
        window, buf = self._make_window()
        window._info_panel_short_prefix = False
        window.log_message(self._prefix("INFO: one"))
        inserted = buf.insert.call_args[0][1]
        self.assertIn("/path/file:10:", inserted)
        self.assertIn("INFO: one", inserted)

    def test_short_prefix_toggle_re_renders(self):
        window, buf = self._make_window()
        window.log_message(self._prefix("INFO: one"))
        buf.set_text.reset_mock()
        buf.insert.reset_mock()
        button = MagicMock()
        button.get_active.return_value = False
        with patch("zfsutilities_gui.GLib.idle_add"):
            window._on_info_short_prefix_toggled(button)
        self.assertFalse(window._info_panel_short_prefix)
        self.assertEqual(buf.set_text.call_count, 1)
        inserted = "".join(call[0][1] for call in buf.insert.call_args_list)
        self.assertIn("/path/file:10:", inserted)


class TestDryRunToggle(unittest.TestCase):
    """Tests for the Dry Run toggle button."""

    def _make_window(self):
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window.action_box = MagicMock()
            return window, gui

    def test_add_dry_run_toggle_creates_button_with_image_and_label(self):
        window, gui = self._make_window()
        mock_gtk = MagicMock()
        with patch.object(gui, "Gtk", mock_gtk):
            button = window.add_dry_run_toggle()

        self.assertIs(button, mock_gtk.ToggleButton.return_value)
        box = mock_gtk.Box.return_value
        box.pack_start.assert_any_call(
            mock_gtk.Image.new_from_icon_name.return_value, False, False, 0
        )
        box.pack_start.assert_any_call(mock_gtk.Label.return_value, False, False, 0)
        window.action_box.pack_start.assert_called_once_with(button, False, False, 0)

    def test_toggling_dry_run_persists_state_and_updates_label(self):
        window, gui = self._make_window()
        mock_gtk = MagicMock()
        with patch.object(gui, "Gtk", mock_gtk):
            button = window.add_dry_run_toggle()
        label = mock_gtk.Label.return_value
        button.get_active.return_value = True

        window._on_dry_run_toggled(button, label)

        self.assertTrue(window._dry_run_active)
        label.set_markup.assert_called_with("<span color='red'>Dry Run</span>")


class TestDatasetActionRunnersIntegration(unittest.TestCase):
    """Dataset actions get one runner each from the tracker; stdin routes to it."""

    def test_tracker_created_and_lazy(self):
        gui = _gui_module()
        with (
            patch.object(gui.ZFSUtilitiesWindow, "create_sidebar_and_stack"),
            patch.object(gui.ZFSUtilitiesWindow, "create_action_panel"),
            patch("zfsutilities_gui.create_menu_bar"),
            patch("zfsutilities_gui.create_info_panel"),
            patch("zfsutilities_gui.UIStateManager"),
            patch("zfsutilities_gui.RunnerFactory") as mock_factory,
        ):
            mock_factory_instance = MagicMock()
            mock_factory.return_value = mock_factory_instance

            def _make_runner(label, on_start=None):
                runner = MagicMock()
                runner.label = label
                return runner

            mock_factory_instance.create.side_effect = _make_runner

            window = gui.ZFSUtilitiesWindow(application=None)

        # Only the four transfer runners exist at window init; dataset
        # action runners are created on demand by the tracker.
        labels = [c.args[0] for c in mock_factory_instance.create.call_args_list]
        self.assertEqual(labels, ["Backup", "Offsite backup", "Restore", "Prune"])
        self.assertIsInstance(window.dataset_actions, gui.DatasetActionRunners)
        self.assertEqual(
            window._runners,
            [
                window.backup_runner,
                window.offsite_runner,
                window.restore_runner,
                window.retention_runner,
            ],
        )

        runner = window.dataset_actions.new_runner()
        self.assertEqual(mock_factory_instance.create.call_args.args[0], "Dataset action")
        self.assertEqual(runner.label, "Dataset action")
        self.assertEqual(window.dataset_actions.live_runners(), [])
        runner.start(on_complete=None)
        self.assertEqual(window.dataset_actions.live_runners(), [runner])

    def test_input_forwarded_to_dataset_action_runner(self):
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._input_registry = gui.InputRequestRegistry()
            runner = MagicMock()
            runner.label = "Dataset action"
            runner.running = True
            runner.step_active = True
            window._runners = []
            window.dataset_actions = SimpleNamespace(live_runners=lambda: [runner])
            window.stdin_entry = MagicMock()
            window.stdin_entry.get_text.return_value = "yes"

            with patch("zfsutilities_gui.log_msg"):
                window._send_stdin_text()

            runner.send_input.assert_called_once_with("yes")


class TestDashboardTimer(unittest.TestCase):
    """Tests for ZFSUtilitiesWindow dashboard/scrub timer lifecycle."""

    def _make_window(self):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._dashboard_timer = None
            window._scrub_timer = None
            window.stack = MagicMock()
            window.config = {"dashboard": {"refresh_seconds": 30}}
            return window

    @patch("zfsutilities_gui.GLib")
    def test_dashboard_page_starts_timer(self, mock_glib):
        """Switching to Dashboard starts a refresh timer from config."""
        window = self._make_window()
        mock_glib.timeout_add_seconds.return_value = 42
        window._start_stop_dashboard_timer("dashboard")
        mock_glib.timeout_add_seconds.assert_called_once_with(30, window._on_dashboard_timer_tick)
        self.assertEqual(window._dashboard_timer, 42)

    @patch("zfsutilities_gui.GLib")
    def test_non_dashboard_page_stops_timer(self, mock_glib):
        """Switching away from Dashboard removes the timer."""
        window = self._make_window()
        window._dashboard_timer = 7
        window._start_stop_dashboard_timer("backup")
        mock_glib.source_remove.assert_called_once_with(7)
        self.assertIsNone(window._dashboard_timer)

    @patch("zfsutilities_gui.GLib")
    def test_dashboard_timer_replaces_existing_timer(self, mock_glib):
        """Re-entering Dashboard cancels the old timer before starting a new one."""
        window = self._make_window()
        window._dashboard_timer = 7
        mock_glib.timeout_add_seconds.return_value = 42
        window._start_stop_dashboard_timer("dashboard")
        mock_glib.source_remove.assert_called_once_with(7)
        mock_glib.timeout_add_seconds.assert_called_once_with(30, window._on_dashboard_timer_tick)
        self.assertEqual(window._dashboard_timer, 42)

    @patch("zfsutilities_gui.GLib")
    def test_dashboard_timer_uses_configured_interval(self, mock_glib):
        """Dashboard timer interval honors dashboard.refresh_seconds."""
        window = self._make_window()
        window.config = {"dashboard": {"refresh_seconds": 45}}
        mock_glib.timeout_add_seconds.return_value = 42
        window._start_stop_dashboard_timer("dashboard")
        mock_glib.timeout_add_seconds.assert_called_once_with(45, window._on_dashboard_timer_tick)

    @patch("zfsutilities_gui.GLib")
    def test_dashboard_timer_defaults_to_30_seconds(self, mock_glib):
        """Dashboard timer defaults to 30 s when config lacks refresh_seconds."""
        window = self._make_window()
        window.config = {}
        mock_glib.timeout_add_seconds.return_value = 42
        window._start_stop_dashboard_timer("dashboard")
        mock_glib.timeout_add_seconds.assert_called_once_with(30, window._on_dashboard_timer_tick)

    @patch("zfsutilities_gui.GLib")
    def test_dashboard_timer_clamps_to_minimum_one_second(self, mock_glib):
        """Dashboard timer interval is clamped to at least 1 second."""
        window = self._make_window()
        window.config = {"dashboard": {"refresh_seconds": 0}}
        mock_glib.timeout_add_seconds.return_value = 42
        window._start_stop_dashboard_timer("dashboard")
        mock_glib.timeout_add_seconds.assert_called_once_with(1, window._on_dashboard_timer_tick)


class TestScheduleTimer(unittest.TestCase):
    """Tests for ZFSUtilitiesWindow schedule refresh timer lifecycle."""

    def _make_window(self):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._schedule_timer = None
            window.stack = MagicMock()
            return window

    @patch("zfsutilities_gui.GLib")
    def test_schedule_page_starts_timer(self, mock_glib):
        """Switching to Schedule starts a 60-second refresh timer."""
        window = self._make_window()
        mock_glib.timeout_add_seconds.return_value = 42
        window._start_stop_schedule_timer("schedule")
        mock_glib.timeout_add_seconds.assert_called_once_with(60, window._on_schedule_timer_tick)
        self.assertEqual(window._schedule_timer, 42)

    @patch("zfsutilities_gui.GLib")
    def test_non_schedule_page_stops_timer(self, mock_glib):
        """Switching away from Schedule removes the timer."""
        window = self._make_window()
        window._schedule_timer = 7
        window._start_stop_schedule_timer("backup")
        mock_glib.source_remove.assert_called_once_with(7)
        self.assertIsNone(window._schedule_timer)

    @patch("zfsutilities_gui.GLib")
    @patch("zfsutilities_gui.refresh_schedule_page")
    def test_schedule_timer_tick_refreshes_when_visible(self, mock_refresh, mock_glib):
        """The timer callback refreshes Schedule only while it is visible."""
        window = self._make_window()
        window.stack.get_visible_child_name.return_value = "schedule"
        result = window._on_schedule_timer_tick()
        mock_refresh.assert_called_once_with(window)
        self.assertTrue(result)

    @patch("zfsutilities_gui.GLib")
    @patch("zfsutilities_gui.refresh_schedule_page")
    def test_schedule_timer_tick_skips_when_hidden(self, mock_refresh, mock_glib):
        """The timer callback does nothing when another tab is visible."""
        window = self._make_window()
        window.stack.get_visible_child_name.return_value = "backup"
        result = window._on_schedule_timer_tick()
        mock_refresh.assert_not_called()
        self.assertTrue(result)


class TestPoolsTimer(unittest.TestCase):
    """Tests for the Pools-tab pool registry refresh timer lifecycle."""

    def _make_window(self):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._pools_timer = None
            window.stack = MagicMock()
            return window

    @patch("zfsutilities_gui.GLib")
    def test_pools_page_starts_timer(self, mock_glib):
        """Switching to Pools refreshes the registry once and starts the interval timer."""
        gui = _gui_module()
        window = self._make_window()
        mock_glib.timeout_add_seconds.return_value = 42
        with patch("pools_page.refresh_pools_page") as mock_refresh:
            window._start_stop_pools_timer("pools")
        mock_refresh.assert_called_once_with(window)
        mock_glib.timeout_add_seconds.assert_called_once_with(
            gui.POOLS_REFRESH_SECONDS, window._on_pools_timer_tick
        )
        self.assertEqual(window._pools_timer, 42)

    @patch("zfsutilities_gui.GLib")
    def test_non_pools_page_stops_timer(self, mock_glib):
        """Switching away from Pools removes the timer."""
        window = self._make_window()
        window._pools_timer = 7
        window._start_stop_pools_timer("backup")
        mock_glib.source_remove.assert_called_once_with(7)
        self.assertIsNone(window._pools_timer)

    @patch("zfsutilities_gui.GLib")
    def test_pools_timer_replaces_existing_timer(self, mock_glib):
        """Re-entering Pools cancels the old timer before starting a new one."""
        window = self._make_window()
        window._pools_timer = 7
        mock_glib.timeout_add_seconds.return_value = 42
        with patch("pools_page.refresh_pools_page"):
            window._start_stop_pools_timer("pools")
        mock_glib.source_remove.assert_called_once_with(7)
        self.assertEqual(window._pools_timer, 42)

    def test_timer_tick_refreshes_only_on_pools_page(self):
        """The tick callback refreshes the registry on Pools and stays alive."""
        window = self._make_window()
        window.stack.get_visible_child_name.return_value = "pools"
        with patch("pools_page.refresh_pools_page") as mock_refresh:
            self.assertTrue(window._on_pools_timer_tick())
        mock_refresh.assert_called_once_with(window)

        mock_refresh.reset_mock()
        window.stack.get_visible_child_name.return_value = "backup"
        with patch("pools_page.refresh_pools_page") as mock_refresh:
            self.assertTrue(window._on_pools_timer_tick())
        mock_refresh.assert_not_called()


class TestLogFontHandlers(unittest.TestCase):
    """The View-menu font handlers dispatch to the matching log widget."""

    def _make_window(self):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window.info_text = MagicMock()
            window.logs_text = MagicMock()
            return window

    def test_info_log_larger_uses_info_widget(self):
        window = self._make_window()
        controller = MagicMock()
        with patch("zfsutilities_gui.get_log_font_controller", return_value=controller) as get:
            window.on_log_font_larger(MagicMock(), "info_log")
        get.assert_called_once_with(window, "info_log", window.info_text)
        controller.larger.assert_called_once_with()

    def test_logs_viewer_smaller_and_default_dispatch(self):
        window = self._make_window()
        controller = MagicMock()
        with patch("zfsutilities_gui.get_log_font_controller", return_value=controller) as get:
            window.on_log_font_smaller(MagicMock(), "logs_viewer")
            window.on_log_font_default(MagicMock(), "logs_viewer")
        self.assertEqual(get.call_count, 2)
        for call_args in get.call_args_list:
            self.assertEqual(call_args.args, (window, "logs_viewer", window.logs_text))
        controller.smaller.assert_called_once_with()
        controller.reset.assert_called_once_with()

    def test_unknown_state_key_is_ignored(self):
        window = self._make_window()
        with patch("zfsutilities_gui.get_log_font_controller") as get:
            window.on_log_font_larger(MagicMock(), "bogus")
        get.assert_not_called()


class TestOnPageChanged(unittest.TestCase):
    """Tests for ZFSUtilitiesWindow.on_page_changed per-tab refresh hooks."""

    def _make_window(self, config=None):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            cfg = config if config is not None else {"pools": []}
            window.config = cfg
            window.ctx = MagicMock()
            window.ctx.config = cfg
            window.offsite_detected_label = MagicMock()
            window.update_action_buttons = MagicMock()
            window._start_stop_dashboard_timer = MagicMock()
            window._start_stop_scrub_timer = MagicMock()
            window._start_stop_pools_timer = MagicMock()
            window._start_stop_schedule_timer = MagicMock()
            return window

    def test_offsite_page_refreshes_detected_pool(self):
        """Switching to the Offsite tab re-runs offsite pool detection."""
        config = {
            "pools": [{"name": "z40tb", "offsite_candidate": True}],
        }
        window = self._make_window(config)
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "offsite"

        with mock_subprocess() as m:
            m.add_zpool_list([{"name": "z40tb", "health": "ONLINE"}])
            window.on_page_changed(stack, None)

        window.update_action_buttons.assert_called_once_with("offsite")
        window.offsite_detected_label.set_markup.assert_called_once()
        args = window.offsite_detected_label.set_markup.call_args[0]
        self.assertIn("z40tb", args[0])

    def test_offsite_page_shows_no_candidates(self):
        """Switching to Offsite shows 'no candidates' when none are configured."""
        window = self._make_window({"pools": []})
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "offsite"

        window.on_page_changed(stack, None)

        window.offsite_detected_label.set_text.assert_called_once_with("(no candidates configured)")

    @patch("restore_page.refresh_restore_destination")
    def test_restore_page_refreshes_destination(self, mock_refresh):
        """Switching to the Restore tab refreshes the auto-computed destination."""
        window = self._make_window({"pools": []})
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "restore"

        window.on_page_changed(stack, None)

        window.update_action_buttons.assert_called_once_with("restore")
        mock_refresh.assert_called_once_with(window)

    @patch("zfsutilities_gui.refresh_schedule_page")
    def test_schedule_page_refreshes(self, mock_refresh):
        """Switching to the Schedule tab refreshes the profile list."""
        window = self._make_window({"pools": []})
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "schedule"

        window.on_page_changed(stack, None)

        window.update_action_buttons.assert_called_once_with("schedule")
        mock_refresh.assert_called_once_with(window)
        window._start_stop_schedule_timer.assert_called_once_with("schedule")

    @patch("zfsutilities_gui.refresh_datasets_page")
    def test_datasets_page_refreshes_on_switch(self, mock_refresh):
        """Switching to the Datasets tab re-reads dataset/mount state.

        The page has no auto-refresh timer, so externally-changed mount
        state (e.g. a failed pool export unmounting datasets) must surface
        on switch instead of lingering on a stale page.
        """
        window = self._make_window({"pools": []})
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "datasets"

        window.on_page_changed(stack, None)

        window.update_action_buttons.assert_called_once_with("datasets")
        mock_refresh.assert_called_once_with(window)

    def test_pools_page_starts_registry_timer(self):
        """Switching to the Pools tab runs the registry timer start/stop hook."""
        window = self._make_window({"pools": []})
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "pools"

        window.on_page_changed(stack, None)

        window.update_action_buttons.assert_called_once_with("pools")
        window._start_stop_pools_timer.assert_called_once_with("pools")

    @patch("zfsutilities_gui.refresh_dashboard_page")
    def test_dashboard_page_refreshes(self, mock_refresh):
        """Switching to the Dashboard tab refreshes the dashboard immediately."""
        window = self._make_window({"pools": []})
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "dashboard"

        window.on_page_changed(stack, None)

        window.update_action_buttons.assert_called_once_with("dashboard")
        window._start_stop_dashboard_timer.assert_called_once_with("dashboard")
        mock_refresh.assert_called_once_with(window)

    @patch("zfsutilities_gui.refresh_disks_page")
    def test_disks_page_refreshes(self, mock_refresh):
        """Switching to the Disks tab refreshes the disk inventory and topology."""
        window = self._make_window({"pools": []})
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "disks"

        window.on_page_changed(stack, None)

        window.update_action_buttons.assert_called_once_with("disks")
        mock_refresh.assert_called_once_with(window)


class TestUpdateActionButtonsGuard(unittest.TestCase):
    """update_action_buttons() only rebuilds the panel for the visible page."""

    def _make_window(self, visible_page="retention"):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window.action_box = MagicMock()
            window.action_box.get_children.return_value = [MagicMock()]
            window.stack = MagicMock()
            window.stack.get_visible_child_name.return_value = visible_page
            window._dry_run_active = False
            return window, gui

    def test_rebuilds_when_requested_page_is_visible(self):
        """A synchronous call for the current page rebuilds the action panel."""
        window, gui = self._make_window("retention")
        fake_specs = {
            "retention": {
                "buttons": [("Save", "document-save", "_ret_save_button", "Save settings.")],
            },
        }
        with patch.object(gui, "PAGE_SPECS", fake_specs):
            window.update_action_buttons("retention")

        window.action_box.remove.assert_called_once()
        window.action_box.show_all.assert_called_once()

    def test_ignores_stale_request_for_hidden_page(self):
        """An async callback for a page no longer visible must not overwrite
        the current page's action buttons."""
        window, gui = self._make_window("logs")
        fake_specs = {
            "retention": {
                "buttons": [("Save", "document-save", "_ret_save_button", "Save settings.")],
            },
        }
        with patch.object(gui, "PAGE_SPECS", fake_specs):
            window.update_action_buttons("retention")

        window.action_box.remove.assert_not_called()
        window.action_box.show_all.assert_not_called()

    def test_rebuilds_after_switching_back_to_page(self):
        """When the user returns to the original page, the panel refreshes."""
        window, gui = self._make_window("logs")
        fake_specs = {
            "retention": {
                "buttons": [("Save", "document-save", "_ret_save_button", "Save settings.")],
            },
        }
        with patch.object(gui, "PAGE_SPECS", fake_specs):
            window.update_action_buttons("retention")
            window.action_box.remove.assert_not_called()

            window.stack.get_visible_child_name.return_value = "retention"
            window.update_action_buttons("retention")

        window.action_box.remove.assert_called()
        window.action_box.show_all.assert_called_once()

    def test_spec_tooltip_applied_and_stored_on_button(self):
        """The 4-tuple tooltip is set on the button and stored for restores."""
        window, gui = self._make_window("retention")
        fake_specs = {
            "retention": {
                "buttons": [("Save", "document-save", "_ret_save_button", "Save settings.")],
            },
        }
        with patch.object(gui, "PAGE_SPECS", fake_specs):
            window.update_action_buttons("retention")

        btn = getattr(window, "_ret_save_button", None)
        self.assertIsNotNone(btn, "attr-named button should be stored on the window")
        # Real Gtk.Button: read the tooltip back through the public API.
        self.assertEqual(btn.get_tooltip_text(), "Save settings.")
        self.assertEqual(btn._action_tooltip, "Save settings.")

    def test_run_tooltip_applied_when_runner_idle(self):
        """An idle runner page shows the spec's run tooltip on its run button."""
        window, gui = self._make_window("retention")
        fake_specs = {
            "retention": {
                "runner": "retention_runner",
                "run": ("Prune", "media-playback-start"),
                "run_tooltip": "Apply retention policies.",
                "cancel_tooltip": "Stop the running prune.",
                "buttons": [],
            },
        }
        window.retention_runner = MagicMock()
        window.retention_runner.running = False
        with patch.object(gui, "PAGE_SPECS", fake_specs):
            window.update_action_buttons("retention")

        run_btn = window.action_box.pack_start.call_args_list[0].args[0]
        self.assertEqual(run_btn.get_tooltip_text(), "Apply retention policies.")

    def test_cancel_tooltip_applied_when_runner_busy(self):
        """A busy runner page shows the spec's cancel tooltip instead."""
        window, gui = self._make_window("retention")
        fake_specs = {
            "retention": {
                "runner": "retention_runner",
                "run": ("Prune", "media-playback-start"),
                "run_tooltip": "Apply retention policies.",
                "cancel_tooltip": "Stop the running prune.",
                "buttons": [],
            },
        }
        window.retention_runner = MagicMock()
        window.retention_runner.running = True
        with patch.object(gui, "PAGE_SPECS", fake_specs):
            window.update_action_buttons("retention")

        cancel_btn = window.action_box.pack_start.call_args_list[0].args[0]
        self.assertEqual(cancel_btn.get_tooltip_text(), "Stop the running prune.")

    def test_set_action_tooltip_restores_static_tooltip(self):
        """set_action_tooltip shows a reason and restores the stored static."""
        button = MagicMock()
        button._action_tooltip = "Static description."

        gui_helpers.set_action_tooltip(button, "Unavailable because X")
        button.set_tooltip_text.assert_called_once_with("Unavailable because X")

        button.set_tooltip_text.reset_mock()
        gui_helpers.set_action_tooltip(button)
        button.set_tooltip_text.assert_called_once_with("Static description.")

    def test_set_action_tooltip_without_stored_static_blanks(self):
        """Buttons with no stored tooltip keep the old blank-reset behavior."""

        class _StubButton:
            """Real attribute semantics: no _action_tooltip exists."""

            def __init__(self):
                self.calls = []

            def set_tooltip_text(self, text):
                self.calls.append(text)

        button = _StubButton()
        gui_helpers.set_action_tooltip(button)
        self.assertEqual(button.calls, [""])


class TestTerminateConfirmation(unittest.TestCase):
    """Tests for the close/quit confirmation when tasks are running."""

    def _make_window(self):
        """Create a ZFSUtilitiesWindow with __init__ bypassed.

        Each test imports the module freshly so it is independent of any
        cached mock-GTK import left by earlier tests.
        """
        import sys

        sys.modules.pop("zfsutilities_gui", None)
        import zfsutilities_gui as gui

        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window.dataset_runner = None
            return window, gui

    def _set_dialog_response(self, gui, response):
        """Configure the mocked MessageDialog to return *response*.

        Returns the patched MessageDialog class mock; the dialog instance is
        available as its return_value.
        """
        dialog_class = MagicMock()
        gui.Gtk.MessageDialog = dialog_class
        dialog = dialog_class.return_value
        dialog.run.return_value = response
        return dialog_class

    def test_delete_event_no_tasks_allows_close(self):
        """Closing with no running tasks does not show a warning."""
        window, gui = self._make_window()
        dialog_class = self._set_dialog_response(gui, gui.Gtk.ResponseType.YES)
        with patch.object(gui, "_collect_running_tasks", return_value=[]):
            result = window._on_delete_event(None, None)
        self.assertFalse(result)
        dialog_class.assert_not_called()

    def test_delete_event_with_running_task_shows_warning(self):
        """Closing with a running GUI runner shows the task in the dialog."""
        window, gui = self._make_window()
        dialog_class = self._set_dialog_response(gui, gui.Gtk.ResponseType.YES)
        with (
            patch.object(
                gui,
                "_collect_running_tasks",
                return_value=[
                    {"name": "Backup", "type": "GUI", "status": "Running"},
                ],
            ),
            patch.object(window, "_stop_abortable_tasks") as stop,
        ):
            result = window._on_delete_event(None, None)
        stop.assert_called_once_with()

        dialog_class.assert_called_once()
        dialog = dialog_class.return_value
        secondary = dialog.format_secondary_text.call_args[0][0]
        self.assertIn("Backup", secondary)
        self.assertFalse(result)

    def test_delete_event_no_cancels_close(self):
        """Clicking No in the warning dialog keeps the window open."""
        window, gui = self._make_window()
        self._set_dialog_response(gui, gui.Gtk.ResponseType.NO)
        with patch.object(
            gui,
            "_collect_running_tasks",
            return_value=[
                {"name": "Backup", "type": "GUI", "status": "Running"},
            ],
        ):
            result = window._on_delete_event(None, None)

        self.assertTrue(result)

    def test_delete_event_includes_dataset_runner(self):
        """The dataset runner is listed exactly once via the running-tasks collector."""
        window, gui = self._make_window()
        dialog_class = self._set_dialog_response(gui, gui.Gtk.ResponseType.YES)
        window.dataset_runner = MagicMock()
        window.dataset_runner.running = True
        window.dataset_runner.label = "Dataset action"
        with (
            patch.object(
                gui,
                "_collect_running_tasks",
                return_value=[
                    {"name": "Migrate Pool: tank", "type": "GUI", "status": "Step 1/4"},
                ],
            ),
            patch.object(window, "_stop_abortable_tasks"),
        ):
            window._on_delete_event(None, None)

        dialog = dialog_class.return_value
        secondary = dialog.format_secondary_text.call_args[0][0]
        self.assertEqual(secondary.count("Migrate Pool: tank"), 1)

    def test_dirty_page_titles_reports_dirty_pages(self):
        """Sidebar titles are collected for pages whose predicates are True."""
        window, gui = self._make_window()
        specs = {
            "checkagainst": {"dirty_predicate": lambda app: True},
            "backup": {"dirty_predicate": lambda app: False},
            "disks": {},
        }
        with patch.object(gui, "PAGE_SPECS", specs):
            titles = window._dirty_page_titles()
        self.assertEqual(titles, ["Checkagainst"])

    def test_confirm_terminate_warns_on_unsaved_changes(self):
        """Unsaved page changes alone trigger the quit warning."""
        window, gui = self._make_window()
        dialog_class = self._set_dialog_response(gui, gui.Gtk.ResponseType.NO)
        specs = {"checkagainst": {"dirty_predicate": lambda app: True}}
        with (
            patch.object(gui, "_collect_running_tasks", return_value=[]),
            patch.object(gui, "PAGE_SPECS", specs),
        ):
            result = window._on_delete_event(None, None)

        dialog_class.assert_called_once()
        dialog = dialog_class.return_value
        text = dialog_class.call_args.kwargs["text"]
        secondary = dialog.format_secondary_text.call_args[0][0]
        self.assertIn("Unsaved changes", text)
        self.assertIn("Checkagainst", secondary)
        self.assertTrue(result)

    def test_confirm_terminate_allows_close_when_clean(self):
        """No running tasks and no dirty pages: no dialog, close allowed."""
        window, gui = self._make_window()
        dialog_class = self._set_dialog_response(gui, gui.Gtk.ResponseType.YES)
        with (
            patch.object(gui, "_collect_running_tasks", return_value=[]),
            patch.object(gui, "PAGE_SPECS", {}),
        ):
            result = window._on_delete_event(None, None)
        dialog_class.assert_not_called()
        self.assertFalse(result)

    def test_confirm_terminate_lists_tasks_and_dirty_pages(self):
        """Both running tasks and unsaved changes appear in one dialog."""
        window, gui = self._make_window()
        dialog_class = self._set_dialog_response(gui, gui.Gtk.ResponseType.YES)
        specs = {"checkagainst": {"dirty_predicate": lambda app: True}}
        with (
            patch.object(
                gui,
                "_collect_running_tasks",
                return_value=[{"name": "Backup", "type": "GUI", "status": "Running"}],
            ),
            patch.object(gui, "_is_descendant_of_current_process", return_value=True),
            patch.object(gui, "_profile_tab_type", return_value=None),
            patch.object(gui, "PAGE_SPECS", specs),
        ):
            confirmed = window._confirm_terminate()

        dialog = dialog_class.return_value
        secondary = dialog.format_secondary_text.call_args[0][0]
        self.assertIn("Backup", secondary)
        self.assertIn("Checkagainst", secondary)
        self.assertTrue(confirmed)

    def test_collect_abortable_tasks_filters_scrubs_and_remote_profiles(self):
        """Scrubs and non-GUI profiles are excluded from the warning list."""
        window, gui = self._make_window()
        window.dataset_runner = None
        tasks_data = [
            {"name": "Backup", "type": "GUI", "status": "Running"},
            {"name": "Scrub: pool1", "type": "Scrub", "status": "10.0% complete"},
            {"name": "Resilver: pool1", "type": "ZFS", "status": "45.2% done"},
            {"name": "Daily", "type": "Profile", "status": "PID 1234"},
            {"name": "Nightly", "type": "Profile", "status": "PID 5678"},
        ]
        with (
            patch.object(gui, "_collect_running_tasks", return_value=tasks_data),
            patch.object(gui, "_is_descendant_of_current_process") as mock_descendant,
            patch.object(gui, "_profile_tab_type", return_value="backup"),
        ):
            mock_descendant.side_effect = lambda pid: pid == 1234
            tasks = window._collect_abortable_tasks()

        names = [t["name"] for t in tasks]
        self.assertEqual(names, ["Backup", "Daily"])

    def test_collect_abortable_tasks_skips_gui_started_scrub_profiles(self):
        """GUI-started scrub-profile runs are excluded: their scrubs survive."""
        window, gui = self._make_window()
        window.dataset_runner = None
        tasks_data = [
            {"name": "Weekly Scrub", "type": "Profile", "status": "PID 1234"},
            {"name": "Scheduled: Monthly Scrub", "type": "Scheduled", "status": "PID 2345"},
        ]
        tab_types = {"Weekly Scrub": "scrub", "Monthly Scrub": "scrub"}
        with (
            patch.object(gui, "_collect_running_tasks", return_value=tasks_data),
            patch.object(gui, "_is_descendant_of_current_process", return_value=True),
            patch.object(gui, "_profile_tab_type", side_effect=lambda name: tab_types.get(name)),
        ):
            tasks = window._collect_abortable_tasks()

        self.assertEqual(tasks, [])

    def test_collect_abortable_tasks_keeps_gui_started_non_scrub_profiles(self):
        """GUI-started non-scrub profiles and unknown types stay listed."""
        window, gui = self._make_window()
        window.dataset_runner = None
        tasks_data = [
            {"name": "Daily", "type": "Profile", "status": "PID 1234"},
            {"name": "Mystery", "type": "Profile", "status": "PID 3456"},
            {"name": "Scheduled: Nightly", "type": "Scheduled", "status": "PID 5678"},
        ]
        tab_types = {"Daily": "backup", "Nightly": "offsite"}
        with (
            patch.object(gui, "_collect_running_tasks", return_value=tasks_data),
            patch.object(gui, "_is_descendant_of_current_process", return_value=True),
            patch.object(gui, "_profile_tab_type", side_effect=lambda name: tab_types.get(name)),
        ):
            tasks = window._collect_abortable_tasks()

        names = [t["name"] for t in tasks]
        self.assertEqual(names, ["Daily", "Mystery", "Scheduled: Nightly"])

    def test_collect_abortable_tasks_filters_surface_tests(self):
        """Firmware-driven surface tests are excluded; they survive GUI close."""
        window, gui = self._make_window()
        window.dataset_runner = None
        tasks_data = [
            {"name": "Backup", "type": "GUI", "status": "Running"},
            {"name": "Surface Test: /dev/sda", "type": "Surface Test", "status": "30% done"},
        ]
        with patch.object(gui, "_collect_running_tasks", return_value=tasks_data):
            tasks = window._collect_abortable_tasks()

        names = [t["name"] for t in tasks]
        self.assertEqual(names, ["Backup"])

    def test_on_quit_no_tasks_quits(self):
        """Quit menu with no running tasks invokes app.quit()."""
        window, _gui = self._make_window()
        app = MagicMock()
        window.get_application = MagicMock(return_value=app)
        with patch.object(window, "_confirm_terminate", return_value=True):
            window.on_quit(None)
        app.quit.assert_called_once()

    def test_on_quit_canceled_does_not_quit(self):
        """Quit menu with a canceled confirmation does not quit."""
        window, _gui = self._make_window()
        app = MagicMock()
        window.get_application = MagicMock(return_value=app)
        with patch.object(window, "_confirm_terminate", return_value=False):
            window.on_quit(None)
        app.quit.assert_not_called()

    def test_on_quit_confirmed_quits(self):
        """Quit menu with a confirmed warning still invokes app.quit()."""
        window, _gui = self._make_window()
        app = MagicMock()
        window.get_application = MagicMock(return_value=app)
        with (
            patch.object(window, "_confirm_terminate", return_value=True),
            patch.object(window, "_stop_abortable_tasks") as stop,
        ):
            window.on_quit(None)
        stop.assert_called_once_with()
        app.quit.assert_called_once()


class TestQuitStopsTasks(unittest.TestCase):
    """A confirmed quit stops the tasks it says it aborts.

    Regression (2026-12-04): the quit dialog promised "Running tasks
    will be aborted", but quitting only closed the window.  The offsite
    transfer ran on for hours with the GUI gone and the dataset lock swept.
    """

    def _make_window(self):
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
        window.get_application = MagicMock(return_value=MagicMock())
        return window, gui

    def _runner(self, **attrs):
        """A GUI runner as the collectors see it: running until cancelled."""
        runner = MagicMock()
        runner.running = True
        runner.label = "Offsite Backup"
        runner.operation_detail = None
        runner.steps = []
        runner._finally_step = None
        runner._in_lock_wait = False
        runner._stop_pgid = None
        runner.process = None
        for name, value in attrs.items():
            setattr(runner, name, value)
        return runner

    def _tasks(self, *runners):
        """Collector results: one task per runner while it runs, then none."""
        listed = list(runners)

        def collect(_app):
            tasks = [
                {"name": r.label, "type": "GUI", "status": "Running", "task_key": f"runner:{i}"}
                for i, r in enumerate(listed)
                if r.running
            ]
            listed[:] = [r for r in listed if r.running or r._stop_pgid is not None]
            return tasks

        return collect

    def test_quit_cancels_each_running_task_through_the_dashboard_path(self):
        """Every abortable task takes the Dashboard's cancel; the quit follows."""
        window, gui = self._make_window()
        window.offsite_runner = self._runner()

        def cancel(_app, task_key):
            window.offsite_runner.running = False

        confirm = MagicMock()
        confirm.run.return_value = gui.Gtk.ResponseType.YES
        with (
            patch.object(gui.Gtk, "MessageDialog", return_value=confirm),
            patch.object(
                gui, "_collect_running_tasks", side_effect=self._tasks(window.offsite_runner)
            ),
            patch.object(gui, "_cancel_task", side_effect=cancel) as cancel_task,
            capture_logs() as logs,
        ):
            window.on_quit(None)
        cancel_task.assert_called_once_with(window, "runner:0")
        window.get_application.return_value.quit.assert_called_once()
        self.assertIn("Stopping running tasks before quit", "|".join(logs))

    def test_quit_waits_while_a_cancelled_step_is_still_stopping(self):
        """A runner whose processes are still ending holds the quit, bounded."""
        window, gui = self._make_window()
        window.offsite_runner = self._runner()  # already cancelled: not running
        window.offsite_runner.running = False
        window.offsite_runner._stop_pgid = 4321
        main = import_or_skip_gi("main")

        def pump(_duration):
            window.offsite_runner._stop_pgid = None

        with (
            patch.object(gui, "_collect_running_tasks", side_effect=self._tasks()),
            patch.object(main, "_show_wait_dialog") as show,
            patch.object(main, "_pump_events_for", side_effect=pump) as pump_events,
        ):
            window._stop_abortable_tasks()
        show.assert_called_once()
        self.assertIn("stopping running tasks", show.call_args.args[0])
        pump_events.assert_called_once()
        show.return_value.destroy.assert_called_once_with()

    def test_quit_wait_ends_at_the_bound(self):
        """A step that never ends holds the quit for the bound, no longer."""
        window, gui = self._make_window()
        window.offsite_runner = self._runner()
        window.offsite_runner.running = False
        window.offsite_runner._stop_pgid = 4321
        main = import_or_skip_gi("main")

        # The deadline and the first collect slot are taken at 0; the first
        # pass reads 0 and pumps; every later reading is past the bound.
        # gui.time is the stdlib time module, repointed only while patched.
        clock = iter([0.0, 0.0, 0.0])
        with (
            patch.object(gui, "_collect_running_tasks", side_effect=self._tasks()),
            patch.object(main, "_show_wait_dialog"),
            patch.object(main, "_pump_events_for") as pump_events,
            patch.object(gui.time, "monotonic", side_effect=lambda: next(clock, 16.0)),
            patch.object(window, "_force_stop_leftovers"),
        ):
            window._stop_abortable_tasks()
        pump_events.assert_called_once_with(0.05)

    def test_quit_wait_lists_the_tasks_once_a_second_at_most(self):
        """Waiting on a GUI runner does not read the process table each pass."""
        window, gui = self._make_window()
        window.offsite_runner = self._runner(running=False, _stop_pgid=4321)
        main = import_or_skip_gi("main")

        # Deadline 0+16 and the first collect slot at 1; the passes read
        # 0.0, 0.5 and 1.2 (one pass, one pass, then a second listing), and
        # the next reading is past the bound.
        clock = iter([0.0, 0.0, 0.0, 0.5, 1.2])
        with (
            patch.object(gui, "_collect_running_tasks", side_effect=self._tasks()) as collect,
            patch.object(main, "_show_wait_dialog"),
            patch.object(main, "_pump_events_for") as pump_events,
            patch.object(gui.time, "monotonic", side_effect=lambda: next(clock, 16.0)),
            patch.object(window, "_force_stop_leftovers"),
        ):
            window._wait_for_tasks_to_stop()
        self.assertEqual(collect.call_count, 2)
        self.assertEqual(pump_events.call_count, 3)

    def test_quit_wait_dialog_dims_the_other_windows(self):
        """The wait dialog is a modal shown without run(): dimmed by hand."""
        window, gui = self._make_window()
        main = import_or_skip_gi("main")
        with (
            patch.object(gui, "_collect_running_tasks", side_effect=self._tasks()),
            patch.object(main, "_show_wait_dialog") as show,
            patch.object(gui, "dimmed_modal") as dimmed,
        ):
            window._wait_for_tasks_to_stop()
        dimmed.assert_called_once_with(show.return_value)
        dimmed.return_value.__exit__.assert_called_once()

    def test_quit_kills_by_force_what_outlived_the_wait(self):
        """A runner still holding a step group after the wait loses it hard."""
        window, _gui = self._make_window()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        blocker = os.path.join(tmp.name, "blocker")
        Path(blocker).touch()
        held = subprocess.Popen(["bash", "-c", f"exec tail -f {blocker}"], start_new_session=True)
        try:
            runner = self._runner(process=held, running=False, _stop_pgid=None)
            with capture_logs() as logs:
                window._force_stop_leftovers([runner])
            held.wait(timeout=10)  # returns once SIGKILL ended it
            self.assertEqual(held.returncode, -signal.SIGKILL)
            self.assertIn("ended by force on quit", "|".join(logs))
        finally:
            if held.poll() is None:
                held.kill()
            held.wait()

    def test_quit_force_kills_a_step_without_a_group_by_its_pid(self):
        window, _gui = self._make_window()
        process = MagicMock()
        process.pid = reaped_pid()
        process.poll.return_value = None
        window._force_stop_leftovers([self._runner(process=process)])
        process.kill.assert_called_once_with()

    def test_quit_names_a_step_it_could_not_end_and_goes_on_to_the_next(self):
        """A kill the kernel refuses is a WARN naming the runner; the next
        runner is still dealt with."""
        window, _gui = self._make_window()
        first = self._runner(label="Offsite Backup")
        first.process = MagicMock()
        first.process.pid = reaped_pid()
        first.process.poll.return_value = None
        first.process.kill.side_effect = PermissionError(13, "Operation not permitted")
        second = self._runner(label="Restore")
        second.process = MagicMock()
        second.process.pid = reaped_pid()
        second.process.poll.return_value = None
        with capture_logs() as logs:
            window._force_stop_leftovers([first, second])
        self.assertIn(
            "WARN: Could not end Offsite Backup on quit: [Errno 13] Operation not permitted",
            "|".join(logs),
        )
        second.process.kill.assert_called_once_with()
        self.assertNotIn("Offsite Backup ended by force", "|".join(logs))

    def test_quit_stops_the_dataset_actions_that_still_hold_a_step(self):
        """A dataset action's runner counts at quit like a page runner's."""
        window, gui = self._make_window()
        process = MagicMock()
        process.pid = reaped_pid()
        process.poll.return_value = None
        action_runner = self._runner(label="Dataset action", process=process)
        action_runner.running = False
        action_runner._stop_pgid = 4321
        window.dataset_actions = SimpleNamespace(running_entries=lambda: [(3, action_runner)])
        wait = MagicMock()
        with (
            patch.object(gui, "_collect_running_tasks", return_value=[]),
            patch.object(window, "_wait_for_tasks_to_stop", wait),
        ):
            window._stop_abortable_tasks()
        wait.assert_called_once_with()
        process.kill.assert_called_once_with()


class TestDisksTimer(unittest.TestCase):
    """Tests for the Disks-tab surface-test status timer lifecycle."""

    def _make_window(self):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._disks_timer = None
            window.stack = MagicMock()
            return window

    @patch("zfsutilities_gui.GLib")
    def test_disks_page_starts_timer(self, mock_glib):
        """Switching to Disks refreshes status once and starts a 5 s timer."""
        window = self._make_window()
        mock_glib.timeout_add_seconds.return_value = 42
        with patch("disks_page.refresh_surface_test_status") as mock_refresh:
            window._start_stop_disks_timer("disks")
        mock_refresh.assert_called_once_with(window)
        mock_glib.timeout_add_seconds.assert_called_once_with(5, window._on_disks_timer_tick)
        self.assertEqual(window._disks_timer, 42)

    @patch("zfsutilities_gui.GLib")
    def test_non_disks_page_stops_timer(self, mock_glib):
        """Switching away from Disks removes the timer."""
        window = self._make_window()
        window._disks_timer = 7
        window._start_stop_disks_timer("backup")
        mock_glib.source_remove.assert_called_once_with(7)
        self.assertIsNone(window._disks_timer)

    @patch("zfsutilities_gui.GLib")
    def test_disks_timer_replaces_existing_timer(self, mock_glib):
        """Re-entering Disks cancels the old timer before starting a new one."""
        window = self._make_window()
        window._disks_timer = 7
        mock_glib.timeout_add_seconds.return_value = 42
        with patch("disks_page.refresh_surface_test_status"):
            window._start_stop_disks_timer("disks")
        mock_glib.source_remove.assert_called_once_with(7)
        mock_glib.timeout_add_seconds.assert_called_once_with(5, window._on_disks_timer_tick)
        self.assertEqual(window._disks_timer, 42)

    def test_timer_tick_refreshes_only_on_disks_page(self):
        """The tick callback refreshes status on Disks and stays alive."""
        window = self._make_window()
        window.stack.get_visible_child_name.return_value = "disks"
        with patch("disks_page.refresh_surface_test_status") as mock_refresh:
            self.assertTrue(window._on_disks_timer_tick())
        mock_refresh.assert_called_once_with(window)

        mock_refresh.reset_mock()
        window.stack.get_visible_child_name.return_value = "backup"
        with patch("disks_page.refresh_surface_test_status") as mock_refresh:
            self.assertTrue(window._on_disks_timer_tick())
        mock_refresh.assert_not_called()


class TestMemoryTimer(unittest.TestCase):
    """Tests for the Performance-tab refresh timer lifecycle."""

    def _make_window(self):
        """Create a ZFSUtilitiesWindow with __init__ bypassed."""
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._memory_timer = None
            window.stack = MagicMock()
            window.config = {"memory": {"refresh_seconds": 5}}
            return window

    @patch("zfsutilities_gui.GLib")
    def test_memory_timer_armed_for_gui_lifetime(self, mock_glib):
        """The sampling timer is armed with the configured interval and
        never stops on page changes — the charts keep an uninterrupted
        history whatever page is visible."""
        window = self._make_window()
        mock_glib.timeout_add_seconds.return_value = 42
        window._ensure_memory_timer()
        mock_glib.timeout_add_seconds.assert_called_once_with(5, window._on_memory_timer_tick)
        self.assertEqual(window._memory_timer, 42)

    @patch("zfsutilities_gui.GLib")
    def test_memory_timer_rearms_replacing_the_previous(self, mock_glib):
        """A re-arm (refresh-interval change) removes the previous timeout
        before arming the new one, so exactly one timer is ever live."""
        window = self._make_window()
        window._memory_timer = 7
        mock_glib.timeout_add_seconds.return_value = 8
        window._ensure_memory_timer()
        mock_glib.source_remove.assert_called_once_with(7)
        self.assertEqual(window._memory_timer, 8)

    def test_timer_tick_samples_on_every_page(self):
        """The tick callback samples the charts regardless of the visible
        page (memory_page.on_memory_timer_tick) and stays alive."""
        window = self._make_window()
        for page in ("memory", "backup"):
            window.stack.get_visible_child_name.return_value = page
            with patch("zfsutilities_gui.on_memory_timer_tick") as tick:
                self.assertTrue(window._on_memory_timer_tick())
            tick.assert_called_once_with(window)

    def test_destroy_removes_memory_timer(self):
        window = self._make_window()
        window._memory_timer = 9
        window.popout_window = None
        with patch("zfsutilities_gui.GLib") as mock_glib:
            window._on_main_destroy(None)
        mock_glib.source_remove.assert_called_once_with(9)
        self.assertIsNone(window._memory_timer)


class TestSidebarPageOrder(unittest.TestCase):
    """The sidebar exposes the pages in the agreed order."""

    def test_infrastructure_tabs_are_last(self):
        """Disks/Pools/Datasets close the list, Performance is the final tab.

        The Performance page keeps the internal stack name "memory" (it is
        also the persisted config key), so only the sidebar title changed.
        """
        gui = _gui_module()
        names = [name for name, _title, _builder in gui.PAGE_BUILDERS]
        self.assertEqual(names[-4:], ["disks", "pools", "datasets", "memory"])
        titles = {name: title for name, title, _builder in gui.PAGE_BUILDERS}
        self.assertEqual(titles["memory"], "Performance")

    def test_all_pages_present_exactly_once(self):
        gui = _gui_module()
        names = [name for name, _title, _builder in gui.PAGE_BUILDERS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(
            set(names),
            {
                "dashboard",
                "backup",
                "offsite",
                "restore",
                "schedule",
                "retention",
                "checkagainst",
                "logs",
                "memory",
                "disks",
                "pools",
                "datasets",
            },
        )

    def test_memory_page_has_documentation_anchor(self):
        gui = _gui_module()
        self.assertEqual(gui.ZFSUtilitiesWindow._PAGE_ANCHORS["memory"], "performance-tab")


class TestInputRoutingLadder(unittest.TestCase):
    """Operator input routes to the task that asked (MVS console model)."""

    def _make_window(self):
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._input_registry = gui.InputRequestRegistry()
            window.stdin_entry = MagicMock()
            window.stdin_send_btn = MagicMock()
            window.log_message = MagicMock()
            window.input_strip = MagicMock()
            window.input_strip.get_children.return_value = []
            window.input_strip_frame = MagicMock()
            return window, gui

    def _runner(self, window, label, running=False, step_active=False):
        runner = MagicMock()
        runner.label = label
        runner.running = running
        runner.step_active = step_active
        return runner

    def _set_input(self, window, text):
        window.stdin_entry.get_text.return_value = text

    def test_numbered_reply_routes_to_issuing_runner(self):
        window, _ = self._make_window()
        runner_a = self._runner(window, "Backup")
        runner_b = self._runner(window, "Restore")
        window._input_registry.register(runner_a, "u1", "First?")
        request_b = window._input_registry.register(runner_b, "u2", "Second?")
        self._set_input(window, f"{request_b.number} y")
        window._send_stdin_text()
        runner_b.send_input.assert_called_once_with("y")
        runner_a.send_input.assert_not_called()

    def test_cross_routed_answers_reach_both_runners(self):
        """Two simultaneous prompts: each reply lands on its own task."""
        window, _ = self._make_window()
        runner_a = self._runner(window, "Backup")
        runner_b = self._runner(window, "Dataset action")
        first = window._input_registry.register(runner_a, "u1", "Proceed?")
        second = window._input_registry.register(runner_b, "u2", "Approve deletion?")
        for number, runner, answer in [
            (second.number, runner_b, "y"),
            (first.number, runner_a, "n"),
        ]:
            self._set_input(window, f"{number} {answer}")
            window._send_stdin_text()
        runner_b.send_input.assert_called_once_with("y")
        runner_a.send_input.assert_called_once_with("n")

    def test_unknown_number_rejected_with_warning(self):
        window, _ = self._make_window()
        runner = self._runner(window, "Backup")
        window._input_registry.register(runner, "u1", "Proceed?")
        self._set_input(window, "9 y")
        window._send_stdin_text()
        runner.send_input.assert_not_called()
        warned = [c.args[0] for c in window.log_message.call_args_list]
        self.assertTrue(any("numbered 9" in msg for msg in warned))

    def test_bare_text_answers_sole_outstanding(self):
        window, _ = self._make_window()
        runner = self._runner(window, "Prune")
        window._input_registry.register(runner, "u1", "Approve deletion?")
        self._set_input(window, "y")
        window._send_stdin_text()
        runner.send_input.assert_called_once_with("y")

    def test_bare_text_with_two_holds_rejected(self):
        window, _ = self._make_window()
        runner_a = self._runner(window, "Backup")
        runner_b = self._runner(window, "Restore")
        window._input_registry.register(runner_a, "u1", "One?")
        window._input_registry.register(runner_b, "u2", "Two?")
        self._set_input(window, "y")
        window._send_stdin_text()
        runner_a.send_input.assert_not_called()
        runner_b.send_input.assert_not_called()
        warned = [c.args[0] for c in window.log_message.call_args_list]
        self.assertTrue(any("WARN:" in msg for msg in warned))

    def test_bare_text_falls_back_to_sole_live_step(self):
        window, _ = self._make_window()
        live = self._runner(window, "Backup", running=True, step_active=True)
        idle = self._runner(window, "Restore", running=True, step_active=False)
        window._runners = [live, idle]
        self._set_input(window, "hello")
        window._send_stdin_text()
        live.send_input.assert_called_once_with("hello")
        idle.send_input.assert_not_called()

    def test_bare_text_with_two_live_steps_rejected(self):
        window, _ = self._make_window()
        live_a = self._runner(window, "Backup", running=True, step_active=True)
        live_b = self._runner(window, "Restore", running=True, step_active=True)
        window._runners = [live_a, live_b]
        self._set_input(window, "hello")
        window._send_stdin_text()
        live_a.send_input.assert_not_called()
        live_b.send_input.assert_not_called()

    def test_bare_text_with_nothing_live_rejected(self):
        window, _ = self._make_window()
        window._runners = []
        self._set_input(window, "hello")
        window._send_stdin_text()
        warned = [c.args[0] for c in window.log_message.call_args_list]
        self.assertTrue(any("Input ignored" in msg for msg in warned))

    def test_numbered_reply_echoes_via_runner_log(self):
        window, _ = self._make_window()
        runner = self._runner(window, "Restore")
        request = window._input_registry.register(runner, "u1", "Proceed?")
        self._set_input(window, f"{request.number} y")
        window._send_stdin_text()
        echoed = [c.args[0] for c in runner.log_input.call_args_list]
        self.assertEqual(echoed, [f"VERB: > {request.number} y"])

    def test_all_runners_lists_every_kind_oldest_first(self):
        window, _ = self._make_window()
        tab_run = self._runner(window, "Backup")
        action_run = self._runner(window, "Dataset action")
        profile_run = self._runner(window, "nightly")
        window._runners = [tab_run, None]
        window.dataset_actions = SimpleNamespace(live_runners=lambda: [action_run])
        window._profile_runs = [profile_run]
        self.assertEqual(window._all_runners(), [tab_run, action_run, profile_run])

    def test_numbered_reply_reaches_a_profile_run(self):
        """A Run Now profile is a runner: its held question takes `N answer`."""
        window, _ = self._make_window()
        profile_run = self._runner(window, "nightly")
        window._profile_runs = [profile_run]
        request = window._input_registry.register(profile_run, "u1", "Choice [W/S/A/F]: ")
        self._set_input(window, f"{request.number} S")
        window._send_stdin_text()
        profile_run.send_input.assert_called_once_with("S")
        echoed = [c.args[0] for c in profile_run.log_input.call_args_list]
        self.assertEqual(echoed, [f"VERB: > {request.number} S"])

    def test_bare_text_reaches_the_live_profile_run(self):
        window, _ = self._make_window()
        profile_run = self._runner(window, "nightly", running=True, step_active=True)
        window._profile_runs = [profile_run]
        self._set_input(window, "hello")
        window._send_stdin_text()
        profile_run.send_input.assert_called_once_with("hello")

    def test_profile_run_counts_when_judging_ambiguity(self):
        """A tab job and a profile both live: bare text could reach either."""
        window, _ = self._make_window()
        tab_run = self._runner(window, "Backup", running=True, step_active=True)
        profile_run = self._runner(window, "nightly", running=True, step_active=True)
        window._runners = [tab_run]
        window._profile_runs = [profile_run]
        self._set_input(window, "hello")
        window._send_stdin_text()
        tab_run.send_input.assert_not_called()
        profile_run.send_input.assert_not_called()


class TestInputEventLifecycle(unittest.TestCase):
    """Input-hold events maintain the registry and the action strip."""

    def _make_window(self):
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._input_registry = gui.InputRequestRegistry()
            window.stdin_entry = MagicMock()
            window.stdin_entry.get_sensitive.return_value = False
            window.stdin_send_btn = MagicMock()
            window._runners = []
            window.input_strip = MagicMock()
            window.input_strip.get_children.return_value = []
            window.input_strip_frame = MagicMock()
            return window, gui

    def _runner(self, label):
        runner = MagicMock()
        runner.label = label
        runner.running = False
        runner.step_active = False
        return runner

    def test_req_registers_hold_and_logs_numbered_line(self):
        window, _ = self._make_window()
        runner = self._runner("Restore")
        window._on_input_event(runner, "req", "u1", "Proceed?")
        request = window._input_registry.by_uuid("u1")
        self.assertIsNotNone(request)
        self.assertEqual(request.number, 1)
        logged = [c.args[0] for c in runner.log_input.call_args_list]
        self.assertEqual(logged, ["INFO: [Input 1][Restore] Proceed?"])

    def test_ack_releases_hold(self):
        window, _ = self._make_window()
        runner = self._runner("Restore")
        window._on_input_event(runner, "req", "u1", "Proceed?")
        window._on_input_event(runner, "ack", "u1", None)
        self.assertIsNone(window._input_registry.by_uuid("u1"))
        logged = [c.args[0] for c in runner.log_input.call_args_list]
        self.assertIn("VERB: [Input 1] closed", logged)

    def test_unanswered_release_is_logged_as_unanswered(self):
        """A question released by its time limit was not answered."""
        window, gui = self._make_window()
        runner = self._runner("nightly")
        window._on_input_event(runner, "req", "u1", "Choice [W/S/A/F]: ")
        window._on_input_event(runner, "ack", "u1", gui.ACK_REASON_UNANSWERED)
        self.assertIsNone(window._input_registry.by_uuid("u1"))
        logged = [c.args[0] for c in runner.log_input.call_args_list]
        self.assertEqual(logged[-1], "VERB: [Input 1] unanswered")

    def test_profile_run_is_named_by_its_profile(self):
        window, _ = self._make_window()
        runner = self._runner("nightly")
        window._on_input_event(runner, "req", "u1", "Choice [W/S/A/F]: ")
        logged = [c.args[0] for c in runner.log_input.call_args_list]
        self.assertEqual(logged, ["INFO: [Input 1][nightly] Choice [W/S/A/F]: "])

    def test_clear_withdraws_all_runner_holds(self):
        window, _ = self._make_window()
        runner_a = self._runner("Restore")
        runner_b = self._runner("Backup")
        window._on_input_event(runner_a, "req", "u1", "One?")
        window._on_input_event(runner_b, "req", "u2", "Two?")
        window._on_input_event(runner_a, "clear", None, None)
        self.assertIsNone(window._input_registry.by_uuid("u1"))
        self.assertIsNotNone(window._input_registry.by_uuid("u2"))

    def test_rereq_updates_prompt_keeps_number(self):
        window, _ = self._make_window()
        runner = self._runner("Restore")
        window._on_input_event(runner, "req", "u1", "Proceed?")
        window._on_input_event(runner, "req", "u1", "Proceed? (re-asked)")
        request = window._input_registry.by_uuid("u1")
        self.assertEqual(request.number, 1)
        self.assertEqual(request.prompt, "Proceed? (re-asked)")
        self.assertEqual(len(window._input_registry.outstanding()), 1)

    def test_strip_refreshed_and_framed_by_holds(self):
        window, gui = self._make_window()
        with patch.object(gui, "Gtk") as mock_gtk:
            window.input_strip.get_children.return_value = ["stale"]
            window._on_input_event(self._runner("Restore"), "req", "u1", "Proceed?")
        window.input_strip.remove.assert_called_once_with("stale")
        mock_gtk.ListBoxRow.assert_called_once()
        window.input_strip_frame.set_visible.assert_called_once_with(True)


class TestStdinEnableRecompute(unittest.TestCase):
    """Entry sensitivity is recomputed, never last-writer-wins."""

    def _make_window(self):
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window._input_registry = gui.InputRequestRegistry()
            window.stdin_entry = MagicMock()
            window.stdin_entry.get_sensitive.return_value = False
            window.stdin_send_btn = MagicMock()
            return window, gui

    def _runner(self, running):
        runner = MagicMock()
        runner.running = running
        return runner

    def test_hold_keeps_entry_live_when_no_runner_runs(self):
        window, _ = self._make_window()
        window._runners = [self._runner(False)]
        window._input_registry.register(self._runner(True), "u1", "Proceed?")
        window._set_stdin_enabled(False)
        window.stdin_entry.set_sensitive.assert_called_with(True)

    def test_all_idle_and_no_holds_disables(self):
        window, _ = self._make_window()
        window._runners = [self._runner(False), self._runner(False)]
        window._set_stdin_enabled(True)
        window.stdin_entry.set_sensitive.assert_called_with(False)

    def test_any_running_runner_enables(self):
        window, _ = self._make_window()
        window._runners = [self._runner(False), self._runner(True)]
        window._set_stdin_enabled(False)
        window.stdin_entry.set_sensitive.assert_called_with(True)

    def test_live_profile_run_enables(self):
        window, _ = self._make_window()
        window._runners = [self._runner(False)]
        window._profile_runs = [self._runner(True)]
        window._set_stdin_enabled(False)
        window.stdin_entry.set_sensitive.assert_called_with(True)


class TestPageSidebar(unittest.TestCase):
    """Custom ListBox sidebar: labeled rows plus per-page attention styling."""

    def _make_window(self):
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
            window.stack = MagicMock()
            window.sidebar = MagicMock()
            window._page_rows = {}
            window._page_labels = {}
            window._page_titles = {}
            window._page_attention = gui.PageAttention()
            return window, gui

    def test_add_stack_page_builds_labeled_sidebar_row(self):
        window, gui = self._make_window()
        mock_gtk = MagicMock()
        with patch.object(gui, "Gtk", mock_gtk):
            window.add_stack_page("checkagainst", "Checkagainst", MagicMock())

        label = mock_gtk.Label.return_value
        label.set_halign.assert_called_once_with(mock_gtk.Align.START)
        row = mock_gtk.ListBoxRow.return_value
        row.add.assert_called_once_with(label)
        window.sidebar.add.assert_called_once_with(row)
        window.stack.add_titled.assert_called_once()
        self.assertIs(window._page_rows["checkagainst"], row)
        self.assertIs(window._page_labels["checkagainst"], label)
        self.assertEqual(window._page_titles["checkagainst"], "Checkagainst")

    def test_row_activation_switches_stack_page(self):
        window, _gui = self._make_window()
        rows = {name: MagicMock() for name in ("backup", "checkagainst")}
        window._page_rows = rows

        window._on_sidebar_row_activated(None, rows["checkagainst"])

        window.stack.set_visible_child_name.assert_called_once_with("checkagainst")

    def test_row_activation_ignores_unknown_rows(self):
        window, _gui = self._make_window()
        window._page_rows = {"backup": MagicMock()}

        window._on_sidebar_row_activated(None, MagicMock())

        window.stack.set_visible_child_name.assert_not_called()

    def test_attention_turns_tab_label_red(self):
        window, _gui = self._make_window()
        window._page_titles["checkagainst"] = "Checkagainst"
        label = MagicMock()
        window._page_labels["checkagainst"] = label

        window.set_page_attention("checkagainst", "stale", True)

        label.set_markup.assert_called_once_with("<span foreground='red'>Checkagainst</span>")

    def test_attention_causes_are_ored_per_page(self):
        window, _gui = self._make_window()
        window._page_titles["checkagainst"] = "Checkagainst"
        label = MagicMock()
        window._page_labels["checkagainst"] = label

        window.set_page_attention("checkagainst", "dirty", True)
        # A second active cause does not re-style the label (OR unchanged).
        window.set_page_attention("checkagainst", "stale", True)
        self.assertEqual(label.set_markup.call_count, 1)
        # Clearing one cause leaves the other in charge: still red, no reset.
        window.set_page_attention("checkagainst", "dirty", False)
        self.assertEqual(label.set_markup.call_count, 1)
        label.set_text.assert_not_called()

        # Clearing the last cause returns the label to plain text.
        window.set_page_attention("checkagainst", "stale", False)
        label.set_text.assert_called_once_with("Checkagainst")

    def test_attention_no_ops_when_state_is_unchanged(self):
        window, _gui = self._make_window()
        window._page_titles["backup"] = "Backup"
        label = MagicMock()
        window._page_labels["backup"] = label

        window.set_page_attention("backup", "dirty", True)
        window.set_page_attention("backup", "dirty", True)

        self.assertEqual(label.set_markup.call_count, 1)

    def test_attention_tolerates_unknown_page(self):
        window, _gui = self._make_window()
        window.set_page_attention("nonexistent", "dirty", True)  # must not raise

    def test_page_change_selects_sidebar_row(self):
        window, _gui = self._make_window()
        row = MagicMock()
        window._page_rows = {"logs": row}
        window.update_action_buttons = MagicMock()
        for name in (
            "_start_stop_dashboard_timer",
            "_start_stop_scrub_timer",
            "_start_stop_pools_timer",
            "_start_stop_disks_timer",
            "_start_stop_schedule_timer",
        ):
            setattr(window, name, MagicMock())
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "logs"

        window.on_page_changed(stack, None)

        window.sidebar.select_row.assert_called_once_with(row)

    def test_page_change_to_memory_refreshes_the_visible_view(self):
        """Switching to Performance refreshes once immediately (sampling
        itself never stopped — see _ensure_memory_timer)."""
        window, _gui = self._make_window()
        window._page_rows = {}
        window.update_action_buttons = MagicMock()
        window.sidebar = MagicMock()
        stack = MagicMock()
        stack.get_visible_child_name.return_value = "memory"

        with patch("zfsutilities_gui.refresh_memory_page") as mock_refresh:
            window.on_page_changed(stack, None)
        mock_refresh.assert_called_once_with(window)


class TestRedirectRootPycache(unittest.TestCase):
    """_redirect_root_pycache() keeps root bytecode out of the checkout."""

    def setUp(self):
        # sys.pycache_prefix must be restored exactly afterwards: a value
        # leaked here would redirect the rest of the test session's own
        # bytecode.
        self._saved_prefix = sys.pycache_prefix
        self.addCleanup(self._restore)
        self._tmp = tempfile.mkdtemp(prefix="zfsutilities-pycache-test-")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        # Each test starts from a fresh interpreter's state, whatever the
        # runner: under root, conftest has already redirected this session's
        # bytecode, and that prefix is what these tests must not find. No
        # module is imported while it is cleared.
        sys.pycache_prefix = None

    def _restore(self):
        sys.pycache_prefix = self._saved_prefix

    def test_root_run_redirects_to_env_override_dir(self):
        target = os.path.join(self._tmp, "pycache")
        with (
            patch.object(os, "geteuid", return_value=0),
            patch.dict(os.environ, {"ZFSUTILITIES_PYCACHE_DIR": target}),
        ):
            _gui_module()._redirect_root_pycache()
        self.assertEqual(sys.pycache_prefix, target)
        self.assertTrue(os.path.isdir(target))

    def test_existing_interpreter_prefix_is_respected(self):
        preset = os.path.join(self._tmp, "preset")
        sys.pycache_prefix = preset
        with (
            patch.object(os, "geteuid", return_value=0),
            patch.dict(os.environ, {"ZFSUTILITIES_PYCACHE_DIR": os.path.join(self._tmp, "other")}),
        ):
            _gui_module()._redirect_root_pycache()
        self.assertEqual(sys.pycache_prefix, preset)
        self.assertFalse(os.path.exists(os.path.join(self._tmp, "other")))

    def test_non_root_run_is_noop(self):
        with patch.object(os, "geteuid", return_value=1000):
            _gui_module()._redirect_root_pycache()
        self.assertIsNone(sys.pycache_prefix)


class TestInfoPanelInputPromptTint(unittest.TestCase):
    """The info panel tints numbered input prompts bright blue."""

    def _make_window(self):
        gui = _gui_module()
        with patch.object(gui.ZFSUtilitiesWindow, "__init__", lambda self, **kwargs: None):
            window = gui.ZFSUtilitiesWindow()
        buffer = MagicMock()
        buffer.get_tag_table().lookup.return_value = None
        window.info_text = MagicMock()
        window.info_text.get_buffer.return_value = buffer
        window._info_panel_level = "VERB"
        window._info_panel_short_prefix = True
        return window, buffer

    def _applied_tags(self, buffer):
        return [c.args[0] for c in buffer.apply_tag_by_name.call_args_list]

    def test_prefixed_prompt_line_gets_blue_tag(self):
        window, buffer = self._make_window()
        msg = (
            "/usr/local/lib/zfsutilities/versions/0.136.0/python/"
            "zfsutilities_gui.py:1155: INFO: [Input 4][Prune] "
            "Do you want to remove this snapshot? [y/N]:"
        )
        window._insert_info_line("2026-10-30 18:48:14", "INFO", msg)
        self.assertIn("input_prompt", self._applied_tags(buffer))
        buffer.create_tag.assert_called_once_with("input_prompt", foreground="#00A3F5")

    def test_bare_prompt_line_gets_blue_tag(self):
        window, buffer = self._make_window()
        window._insert_info_line(
            "2026-10-31 09:00:00", "INFO", "INFO: [Input 1][Backup] Proceed with 3 steps?"
        )
        self.assertIn("input_prompt", self._applied_tags(buffer))

    def test_plain_info_line_is_untagged(self):
        window, buffer = self._make_window()
        window._insert_info_line("2026-10-31 09:00:00", "INFO", "INFO: Snapshot created")
        self.assertEqual(self._applied_tags(buffer), [])
        buffer.create_tag.assert_not_called()

    def test_input_close_line_is_untagged(self):
        # Only the questions carry the tint; the close/withdrawn bookkeeping
        # lines do not.
        window, buffer = self._make_window()
        window._insert_info_line("2026-10-31 09:00:00", "VERB", "VERB: [Input 4] closed")
        self.assertEqual(self._applied_tags(buffer), [])

    def test_warn_still_uses_warn_tag(self):
        window, buffer = self._make_window()
        window._insert_info_line("2026-10-31 09:00:00", "WARN", "WARN: something happened")
        self.assertIn("warn", self._applied_tags(buffer))
        buffer.create_tag.assert_called_once_with("warn", foreground="#FF8C00")


if __name__ == "__main__":
    unittest.main()
