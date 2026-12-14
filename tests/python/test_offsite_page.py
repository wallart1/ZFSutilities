"""Tests for offsite_page.py — offsite pool detection and config helpers."""

import os
import sys
import unittest
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from test_support import mock_gtk, mock_subprocess, requires_gi

pytestmark = requires_gi


class _FakeComboBoxText:
    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


class _RecordingComboBoxText:
    """ComboBoxText stand-in that records each instance's tooltip calls."""

    instances: ClassVar[list] = []

    def __init__(self, *args, **kwargs):
        self.tooltip_calls = []
        type(self).instances.append(self)

    def set_tooltip_text(self, text):
        self.tooltip_calls.append(text)

    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


def _import_offsite_page():
    """Import offsite_page under a fresh mocked GTK context."""
    sys.modules.pop("offsite_page", None)
    with mock_gtk(fresh=True):
        import offsite_page

        return offsite_page


class TestDoDetectOffsitePool(unittest.TestCase):
    """do_detect_offsite_pool reads candidates from the pool registry."""

    def _make_app(self, pools):
        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": pools}
        app.offsite_detected_label = MagicMock()
        return app

    def test_no_candidates_configured(self):
        op = _import_offsite_page()
        app = self._make_app([])

        result = op.do_detect_offsite_pool(app)

        self.assertIsNone(result)
        app.offsite_detected_label.set_text.assert_called_once_with("(no candidates configured)")

    def test_detects_online_candidate(self):
        op = _import_offsite_page()
        app = self._make_app(
            [
                {"name": "z40tb", "offsite_candidate": True},
                {"name": "z22tb", "offsite_candidate": True},
            ]
        )
        with mock_subprocess() as m:
            m.add_zpool_list(
                [
                    {"name": "z40tb", "health": "ONLINE"},
                    {"name": "z22tb", "health": "OFFLINE"},
                ]
            )
            result = op.do_detect_offsite_pool(app)

        self.assertEqual(result, "z40tb")
        app.offsite_detected_label.set_markup.assert_called_once()
        args = app.offsite_detected_label.set_markup.call_args[0]
        self.assertIn("z40tb", args[0])

    def test_all_candidates_offline(self):
        op = _import_offsite_page()
        app = self._make_app(
            [
                {"name": "z40tb", "offsite_candidate": True},
            ]
        )
        with mock_subprocess() as m:
            m.add_zpool_list(
                [
                    {"name": "z40tb", "health": "OFFLINE"},
                ]
            )
            result = op.do_detect_offsite_pool(app)

        self.assertIsNone(result)
        app.offsite_detected_label.set_text.assert_called_once()
        args = app.offsite_detected_label.set_text.call_args[0]
        self.assertIn("none online", args[0])
        self.assertIn("z40tb", args[0])

    def test_refreshes_after_config_changes(self):
        """Detection reflects a pool registry that changed after page creation."""
        op = _import_offsite_page()
        app = self._make_app([])

        result = op.do_detect_offsite_pool(app)
        self.assertIsNone(result)
        app.offsite_detected_label.set_text.assert_called_once_with("(no candidates configured)")

        app.offsite_detected_label.reset_mock()
        app.ctx.config["pools"] = [
            {"name": "z40tb", "offsite_candidate": True},
        ]

        with mock_subprocess() as m:
            m.add_zpool_list([{"name": "z40tb", "health": "ONLINE"}])
            result = op.do_detect_offsite_pool(app)

        self.assertEqual(result, "z40tb")
        app.offsite_detected_label.set_markup.assert_called_once()
        args = app.offsite_detected_label.set_markup.call_args[0]
        self.assertIn("z40tb", args[0])


class TestCollectOffsiteConfig(unittest.TestCase):
    """collect_offsite_config does not persist offsite_pools."""

    def _make_app(self, pools):
        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": pools}
        app.offsite_var_widgets = {
            "applyholds": MagicMock(get_text=MagicMock(return_value="Y")),
            "doincrementals": MagicMock(get_text=MagicMock(return_value="N")),
        }
        store = MagicMock()
        store.__iter__ = lambda _s: iter(
            [
                [True, "tank/src", "<offsite>/dst", "", ""],
            ]
        )
        app.offsite_step_store = store
        return app

    def test_candidates_not_persisted(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText
        app = self._make_app(
            [
                {"name": "tank", "offsite_candidate": False},
                {"name": "z40tb", "offsite_candidate": True},
                {"name": "z22tb", "offsite_candidate": True},
            ]
        )

        cfg = op.collect_offsite_config(app)

        self.assertNotIn("offsite_pools", cfg)

    def test_no_candidates_not_persisted(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText
        app = self._make_app(
            [
                {"name": "tank", "offsite_candidate": False},
            ]
        )

        cfg = op.collect_offsite_config(app)

        self.assertNotIn("offsite_pools", cfg)

    def test_steps_collected(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText
        app = self._make_app([])

        cfg = op.collect_offsite_config(app)

        self.assertEqual(len(cfg["steps"]), 1)
        self.assertEqual(cfg["steps"][0]["source"], "tank/src")
        self.assertEqual(cfg["steps"][0]["dest"], "<offsite>/dst")


class TestLoadOffsiteConfig(unittest.TestCase):
    """load_offsite_config refreshes detection from the pool registry."""

    def _make_app(self, pools):
        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": pools}
        app.offsite_var_widgets = {
            "applyholds": MagicMock(),
        }
        store = MagicMock()
        store.__iter__ = lambda _s: iter([])
        app.offsite_step_store = store
        app.offsite_detected_label = MagicMock()
        return app

    def test_refreshes_detection_no_entry(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText
        app = self._make_app([])

        op.load_offsite_config(app, {"variables": {}, "steps": []})

        app.offsite_detected_label.set_text.assert_called_once_with("(no candidates configured)")

    def test_does_not_use_offsite_pools_entry(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText
        app = self._make_app(
            [
                {"name": "z40tb", "offsite_candidate": True},
            ]
        )

        with mock_subprocess() as m:
            m.add_zpool_list(
                [
                    {"name": "z40tb", "health": "ONLINE"},
                ]
            )
            op.load_offsite_config(
                app,
                {
                    "variables": {},
                    "offsite_pools": ["z22tb"],
                    "steps": [],
                },
            )

        app.offsite_detected_label.set_markup.assert_called_once()
        args = app.offsite_detected_label.set_markup.call_args[0]
        self.assertIn("z40tb", args[0])


class TestOffsitePageFrames(unittest.TestCase):
    """Tests for Offsite page layout helpers."""

    @patch("offsite_page._do_generate_snap")
    @patch("offsite_page.do_detect_offsite_pool")
    def test_page_viewport_sizes_content_by_natural_height(self, _mock_detect, _mock_gen):
        """The page viewport uses NATURAL height so the step table's capped
        window is never crushed at short window heights."""
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": []}
        app.config = {"pools": []}

        page = op.create_offsite_page(app, app.ctx)

        page.get_child.return_value.set_vscroll_policy.assert_called_once_with(
            op.Gtk.ScrollablePolicy.NATURAL
        )

    @patch("offsite_page._do_generate_snap")
    @patch("offsite_page.do_detect_offsite_pool")
    def test_frames_use_bold_label_widgets(self, _mock_detect, _mock_gen):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        frames = [MagicMock() for _ in range(4)]
        expanders = [MagicMock() for _ in range(1)]
        op.Gtk.Frame.side_effect = frames
        op.Gtk.Expander.side_effect = expanders

        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": []}
        app.config = {"pools": []}

        op.create_offsite_page(app, app.ctx)

        for frame in frames:
            frame.set_label.assert_not_called()
            frame.set_label_widget.assert_called_once()

        for expander in expanders:
            expander.set_label.assert_not_called()
            expander.set_label_widget.assert_called_once()

    def test_autoproceed_is_a_y_n_variable_defaulting_to_y(self):
        op = _import_offsite_page()
        self.assertIn("autoproceed", op.OFFSITE_VARIABLES)
        self.assertIn("autoproceed", op.OFFSITE_YN_VARIABLES)
        self.assertEqual(op.OFFSITE_DEFAULTS["variables"]["autoproceed"], "Y")

    @patch("offsite_page._do_generate_snap")
    @patch("offsite_page.do_detect_offsite_pool")
    def test_var_rows_carry_tooltips(self, _mock_detect, _mock_gen):
        """Every variable row's input widget carries a tooltip."""
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        expected = set(op.OFFSITE_DATASET_VARIABLES) | set(op.OFFSITE_VARIABLES)
        self.assertEqual(set(op._OFFSITE_VAR_TOOLTIPS), expected)
        for key, tooltip in op._OFFSITE_VAR_TOOLTIPS.items():
            self.assertTrue(tooltip.strip(), f"{key} tooltip is empty")

        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": []}
        app.config = {"pools": []}

        op.create_offsite_page(app, app.ctx)

        # Entry widgets share one mock under mock_gtk, so each var-row
        # tooltip must appear in that widget's accumulated call list.
        widget = app.offsite_var_widgets["includes"]
        texts = [c.args[0] for c in widget.set_tooltip_text.call_args_list]
        for key in ("includes", "excludes", "startwith", "endwith", "transfer_rate_limit"):
            self.assertIn(op._OFFSITE_VAR_TOOLTIPS[key], texts)

    @patch("offsite_page._do_generate_snap")
    @patch("offsite_page.do_detect_offsite_pool")
    def test_snapshot_frame_above_send_receive_steps(self, _mock_detect, _mock_gen):
        """Snapshot frame is before Send/Receive Steps; Advanced is after them."""
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        frames = [MagicMock() for _ in range(4)]
        expanders = [MagicMock() for _ in range(1)]
        op.Gtk.Frame.side_effect = frames
        op.Gtk.Expander.side_effect = expanders

        boxes = []
        op.Gtk.Box.side_effect = lambda *a, **k: boxes.append(MagicMock()) or boxes[-1]

        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": []}
        app.config = {"pools": []}

        op.create_offsite_page(app, app.ctx)

        # The first Box created is the outer vertical container.
        outer_box = boxes[0]

        # Frame creation order: Offsite Pool, Snapshot, Send/Receive Steps,
        # Dataset Selection (inside the Advanced expander).
        pool_frame, snap_frame, sr_frame, _ = frames
        adv_expander = expanders[0]

        packed = [call[0][0] for call in outer_box.pack_start.call_args_list]
        self.assertEqual(
            packed,
            [
                op.Gtk.Label.return_value,
                op.Gtk.Separator.return_value,
                pool_frame,
                snap_frame,
                sr_frame,
                adv_expander,
            ],
        )


class TestOffsiteStaticTooltips(unittest.TestCase):
    """Static tooltips on the Offsite page beyond the var rows."""

    def _build_page(self, combo_cls=None):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = combo_cls or _FakeComboBoxText
        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": []}
        app.config = {"pools": []}

        with patch("offsite_page._do_generate_snap"), patch("offsite_page.do_detect_offsite_pool"):
            op.create_offsite_page(app, app.ctx)
        return op, app

    def test_snapshot_entry_and_generate_button_carry_tooltips(self):
        op, _app = self._build_page()

        # Entries share one mock under mock_gtk; the nextsnap tooltip must be
        # among the accumulated calls.
        entry_texts = [c.args[0] for c in op.Gtk.Entry.return_value.set_tooltip_text.call_args_list]
        self.assertTrue(
            any("Snapshot name" in t for t in entry_texts),
            "nextsnap entry tooltip missing",
        )

    def test_step_table_headers_carry_tooltips(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText
        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": []}
        app.config = {"pools": []}

        with patch.object(op, "set_column_header_tooltip") as recorder:
            with (
                patch("offsite_page._do_generate_snap"),
                patch("offsite_page.do_detect_offsite_pool"),
            ):
                op.create_offsite_page(app, app.ctx)

        recorded = [(c.args[1], c.args[2]) for c in recorder.call_args_list]
        self.assertEqual(
            [title for title, _tip in recorded],
            ["Active", "Source", "Destination", "Includes", "Excludes"],
        )
        for title, tip in recorded:
            self.assertTrue(tip and tip.strip(), f"{title} header tooltip is empty")

    def test_step_table_attaches_cell_tooltips(self):
        """Ellipsized step cells show their full text on hover."""
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText
        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": []}
        app.config = {"pools": []}

        with patch.object(op, "attach_cell_tooltips") as recorder:
            with (
                patch("offsite_page._do_generate_snap"),
                patch("offsite_page.do_detect_offsite_pool"),
            ):
                op.create_offsite_page(app, app.ctx)

        recorder.assert_called_once_with(app.offsite_step_view, app.offsite_step_store)

        # Every step-table text renderer ellipsizes (mock_gtk shares one
        # instance); the four text columns follow the Active toggle.
        renderer = op.Gtk.CellRendererText.return_value
        ellipsize_calls = [
            c for c in renderer.set_property.call_args_list if c.args == ("ellipsize", 3)
        ]
        self.assertEqual(len(ellipsize_calls), 4)

    def test_step_add_remove_buttons_and_advanced_carry_tooltips(self):
        op, app = self._build_page()

        button_texts = [
            c.args[0] for c in op.Gtk.Button.return_value.set_tooltip_text.call_args_list
        ]
        self.assertIn("Add a step row.", button_texts)
        self.assertIn("Remove the selected step row.", button_texts)
        self.assertIn("Build a new snapshot name from the current time.", button_texts)

        expander_tips = op.Gtk.Expander.return_value.set_tooltip_text.call_args_list
        self.assertEqual(len(expander_tips), 1)
        self.assertTrue(expander_tips[0].args[0].strip())

        pause_tip = app.offsite_pause_scrubs.set_tooltip_text.call_args.args[0]
        self.assertTrue(pause_tip.strip())

    def test_every_var_row_widget_receives_its_dict_tooltip(self):
        _RecordingComboBoxText.instances = []
        op, app = self._build_page(combo_cls=_RecordingComboBoxText)

        entry_texts = [
            c.args[0] for c in app.offsite_var_widgets["includes"].set_tooltip_text.call_args_list
        ]
        yn_texts = [
            text for combo in _RecordingComboBoxText.instances for text in combo.tooltip_calls
        ]
        for key, tooltip in op._OFFSITE_VAR_TOOLTIPS.items():
            texts = yn_texts if key in op.OFFSITE_YN_VARIABLES else entry_texts
            self.assertIn(tooltip, texts, f"{key} widget missed its tooltip")


class TestOffsiteRunDialog(unittest.TestCase):
    """Tests for the offsite run confirmation dialog."""

    def _make_app(self):
        app = MagicMock()
        app.backup_runner = MagicMock()
        app.backup_runner.running = False
        app.offsite_runner = MagicMock()
        app.offsite_runner.running = False
        app.offsite_runner._runner_log = MagicMock()
        app.restore_runner = MagicMock()
        app.restore_runner.running = False
        app._dry_run_active = False
        app.offsite_nextsnap_entry.get_text.return_value = "@offsite-2026-06-11T12:00-s"
        app.offsite_step_store = MagicMock(__iter__=lambda _s: iter([]))
        return app

    def test_generate_button_regenerates_snapshot_then_runs(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        dialog_mock = MagicMock()
        dialog_mock.run.side_effect = [
            op.Gtk.ResponseType.APPLY,
            op.Gtk.ResponseType.OK,
        ]

        app = self._make_app()
        with (
            patch.object(op.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(op, "do_detect_offsite_pool", return_value="z40tb"),
            patch.object(op, "_do_generate_snap") as mock_generate,
            patch.object(
                op,
                "collect_offsite_config",
                return_value={
                    "steps": [],
                    "variables": {},
                },
            ),
        ):
            op.on_offsite_run(app, app.ctx)

        mock_generate.assert_called_once_with(app)
        app.offsite_runner.prepare_session_log.assert_called_once()

    def test_cancel_button_does_not_start_runner(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        dialog_mock = MagicMock()
        dialog_mock.run.side_effect = [
            op.Gtk.ResponseType.CANCEL,
        ]

        app = self._make_app()
        with (
            patch.object(op.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(op, "do_detect_offsite_pool", return_value="z40tb"),
            patch.object(op, "_do_generate_snap") as mock_generate,
        ):
            op.on_offsite_run(app, app.ctx)

        mock_generate.assert_not_called()
        app.offsite_runner.prepare_session_log.assert_not_called()

    def test_offsite_runs_while_backup_active(self):
        """Offsite should no longer bail out just because backup is running."""
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        dialog_mock = MagicMock()
        dialog_mock.run.return_value = op.Gtk.ResponseType.OK

        app = self._make_app()
        app.backup_runner.running = True

        with (
            patch.object(op.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(op, "do_detect_offsite_pool", return_value="z40tb"),
            patch.object(
                op,
                "collect_offsite_config",
                return_value={
                    "steps": [
                        {
                            "active": True,
                            "source": "fivebays/a",
                            "dest": "<offsite>/a",
                            "includes": "",
                            "excludes": "",
                        },
                    ],
                    "variables": {},
                },
            ),
            patch.object(op, "log_msg") as mock_log,
        ):
            op.on_offsite_run(app, app.ctx)

        app.offsite_runner.prepare_session_log.assert_called_once()
        app.offsite_runner.set_steps.assert_called_once()
        app.offsite_runner.start.assert_called_once()
        for call in mock_log.call_args_list:
            self.assertNotIn("daily backup", call[0][0].lower())

    def test_offsite_runs_while_restore_active(self):
        """Offsite should no longer bail out just because restore is running."""
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        dialog_mock = MagicMock()
        dialog_mock.run.return_value = op.Gtk.ResponseType.OK

        app = self._make_app()
        app.restore_runner.running = True

        with (
            patch.object(op.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(op, "do_detect_offsite_pool", return_value="z40tb"),
            patch.object(
                op,
                "collect_offsite_config",
                return_value={
                    "steps": [
                        {
                            "active": True,
                            "source": "fivebays/a",
                            "dest": "<offsite>/a",
                            "includes": "",
                            "excludes": "",
                        },
                    ],
                    "variables": {},
                },
            ),
            patch.object(op, "log_msg") as mock_log,
        ):
            op.on_offsite_run(app, app.ctx)

        app.offsite_runner.prepare_session_log.assert_called_once()
        app.offsite_runner.set_steps.assert_called_once()
        app.offsite_runner.start.assert_called_once()
        for call in mock_log.call_args_list:
            self.assertNotIn("restore", call[0][0].lower())

    def test_no_pool_online_logs_fatal_and_aborts(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        app = self._make_app()
        with (
            patch.object(op.Gtk, "MessageDialog") as mock_dialog,
            patch.object(op, "do_detect_offsite_pool", return_value=None),
            patch.object(op, "log_msg") as mock_log,
        ):
            op.on_offsite_run(app, app.ctx)

        mock_log.assert_any_call("FATAL: No offsite pool online.")
        mock_dialog.assert_not_called()
        app.offsite_runner.prepare_session_log.assert_not_called()

    def test_no_active_steps_logs_fatal(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        dialog_mock = MagicMock()
        dialog_mock.run.return_value = op.Gtk.ResponseType.OK

        app = self._make_app()
        with (
            patch.object(op.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(op, "do_detect_offsite_pool", return_value="z40tb"),
            patch.object(
                op,
                "collect_offsite_config",
                return_value={"steps": [], "variables": {}},
            ),
            patch.object(op, "log_msg") as mock_log,
        ):
            op.on_offsite_run(app, app.ctx)

        mock_log.assert_any_call("FATAL: No active steps to run")
        app.offsite_runner.set_steps.assert_not_called()
        app.offsite_runner.start.assert_not_called()


class _FakeDirtyTracker:
    """Minimal stand-in for gui_helpers.DirtyTracker under mock GTK."""

    def __init__(self, saved_cfg):
        self._saved = saved_cfg

    def revert(self, load_fn):
        load_fn(self._saved)


class TestOffsiteManagedScopeGates(unittest.TestCase):
    """Save/run refuse while step endpoints name non-managed pools."""

    def _make_app(self):
        app = MagicMock()
        app.backup_runner = MagicMock()
        app.backup_runner.running = False
        app.offsite_runner = MagicMock()
        app.offsite_runner.running = False
        app.offsite_runner._runner_log = MagicMock()
        app.restore_runner = MagicMock()
        app.restore_runner.running = False
        app._dry_run_active = False
        app.offsite_nextsnap_entry.get_text.return_value = "@offsite-2026-06-11T12:00-s"
        # One ACTIVE step naming an unregistered pool (bootpool).
        app.offsite_step_store = MagicMock(
            __iter__=lambda _s: iter([[True, "bootpool/src", "fivebays/dst", "", ""]])
        )
        app.ctx = MagicMock()
        app.ctx.config = {"pools": [{"name": "fivebays", "offsite_candidate": False}]}
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.list_pools.return_value = [
            SimpleNamespace(name="fivebays", health="ONLINE")
        ]
        return app

    def test_run_refuses_unregistered_pool(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _FakeComboBoxText

        dialog_mock = MagicMock()
        dialog_mock.run.return_value = op.Gtk.ResponseType.OK

        app = self._make_app()
        gate_log = MagicMock()
        with (
            patch.object(op.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(op, "do_detect_offsite_pool", return_value="z40tb"),
            patch.object(op, "collect_offsite_config", return_value={"steps": [], "variables": {}}),
            patch.object(op, "show_warning_dialog"),
            patch.dict(op.refuse_non_managed_pool_endpoints.__globals__, {"log_msg": gate_log}),
        ):
            op.on_offsite_run(app, app.ctx)

        app.offsite_runner.set_steps.assert_not_called()
        warning = " ".join(c[0][0] for c in gate_log.call_args_list)
        self.assertIn("bootpool", warning)
        self.assertIn("not registered", warning)

    def test_save_refuses_unregistered_pool(self):
        op = _import_offsite_page()
        app = self._make_app()
        gate_log = MagicMock()
        with (
            patch.object(
                op,
                "collect_offsite_config",
                return_value={
                    "steps": [
                        {
                            "active": True,
                            "source": "bootpool/src",
                            "dest": "fivebays/dst",
                            "includes": "",
                            "excludes": "",
                        }
                    ],
                    "variables": {},
                },
            ),
            patch.object(op, "show_warning_dialog"),
            patch.dict(op.refuse_non_managed_pool_endpoints.__globals__, {"log_msg": gate_log}),
            patch.object(op, "save_offsite_config") as mock_save,
        ):
            op.on_offsite_save(app, app.ctx)

        mock_save.assert_not_called()
        warning = " ".join(c[0][0] for c in gate_log.call_args_list)
        self.assertIn("bootpool", warning)
        self.assertIn("not registered", warning)


class TestOffsiteRevert(unittest.TestCase):
    """Tests for on_offsite_revert."""

    def test_revert_restores_saved_state(self):
        op = _import_offsite_page()
        saved_cfg = {"variables": {"applyholds": "Y"}, "steps": []}
        app = MagicMock()
        app.ctx = MagicMock()
        app._offsite_tracker = _FakeDirtyTracker(saved_cfg)

        with (
            patch.object(op, "load_offsite_config") as mock_load,
            patch.object(op, "log_msg") as mock_log,
        ):
            op.on_offsite_revert(app, app.ctx)

        mock_load.assert_called_once_with(app, saved_cfg)
        log_messages = [call[0][0] for call in mock_log.call_args_list]
        self.assertTrue(any("reverted" in msg for msg in log_messages))

    def test_revert_without_tracker_logs_nothing(self):
        op = _import_offsite_page()

        class _NoTrackerApp:
            pass

        app = _NoTrackerApp()
        app.ctx = MagicMock()

        with (
            patch.object(op, "load_offsite_config") as mock_load,
            patch.object(op, "log_msg") as mock_log,
        ):
            op.on_offsite_revert(app, app.ctx)

        mock_load.assert_not_called()
        log_messages = [call[0][0] for call in mock_log.call_args_list]
        self.assertTrue(any("Nothing to revert" in msg for msg in log_messages))


class TestOffsiteSaveValidation(unittest.TestCase):
    """on_offsite_save validates backup/offsite scope alignment."""

    def _make_app(self):
        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {"pools": []}
        app._offsite_tracker = MagicMock()
        return app

    def test_save_without_warnings(self):
        op = _import_offsite_page()
        app = self._make_app()
        with (
            patch.object(op, "collect_offsite_config", return_value={"steps": []}),
            patch.object(op, "get_backup_config", return_value={"steps": []}),
            patch.object(op, "validate_gui_settings", return_value=[]),
            patch.object(op, "show_warning_dialog") as mock_warn,
            patch.object(op, "save_offsite_config") as mock_save,
            patch.object(op, "refresh_checkagainst_derived") as mock_refresh,
        ):
            op.on_offsite_save(app, app.ctx)

        mock_warn.assert_not_called()
        mock_save.assert_called_once()
        mock_refresh.assert_called_once_with(app.ctx.config)

    def test_save_shows_warning_on_scope_mismatch(self):
        op = _import_offsite_page()
        app = self._make_app()
        with (
            patch.object(op, "collect_offsite_config", return_value={"steps": []}),
            patch.object(op, "get_backup_config", return_value={"steps": []}),
            patch.object(op, "validate_gui_settings", return_value=["mismatch"]),
            patch.object(op, "show_warning_dialog") as mock_warn,
            patch.object(op, "save_offsite_config") as mock_save,
            patch.object(op, "refresh_checkagainst_derived") as mock_refresh,
        ):
            op.on_offsite_save(app, app.ctx)

        mock_warn.assert_called_once()
        self.assertIn("mismatch", mock_warn.call_args[0][1])
        mock_save.assert_called_once()
        mock_refresh.assert_called_once_with(app.ctx.config)


def _assert_changed_connected(testcase, widget, updater):
    """Assert a widget's "changed" signal is wired to the updater.

    Works both when the widget is a MagicMock (records connect calls) and
    when it is a recording fake (stores the last callback per signal).
    """
    connect = widget.connect
    if hasattr(connect, "call_args_list"):
        connect.assert_any_call("changed", updater)
    else:
        testcase.assertIs(widget._callbacks.get("changed"), updater)


class _StatefulComboBoxText:
    """ComboBoxText stand-in that records items and the active index."""

    def __init__(self, *args, **kwargs):
        self._items = []
        self._active = -1

    def append_text(self, text):
        self._items.append(text)

    def set_active(self, index):
        self._active = index

    def get_active_text(self):
        if 0 <= self._active < len(self._items):
            return self._items[self._active]
        return None

    def connect(self, signal, callback, *args):
        self._callbacks = getattr(self, "_callbacks", {})
        self._callbacks[signal] = callback

    def get_style_context(self):
        context = getattr(self, "_style_context", None)
        if context is None:
            context = _FakeStyleContext()
            self._style_context = context
        return context

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: None


class _FakeStyleContext:
    """Records style classes added to / removed from a widget."""

    def __init__(self):
        self.classes = set()

    def add_class(self, name):
        self.classes.add(name)

    def remove_class(self, name):
        self.classes.discard(name)


class _NoOpWidget:
    """Absorbs incidental GTK setter calls during page construction."""

    def connect(self, signal, callback, *args):
        self._callbacks = getattr(self, "_callbacks", {})
        self._callbacks[signal] = callback

    def get_style_context(self):
        context = getattr(self, "_style_context", None)
        if context is None:
            context = _FakeStyleContext()
            self._style_context = context
        return context

    def set_tooltip_text(self, *args):
        pass

    def set_hexpand(self, *args):
        pass

    def set_width_chars(self, *args):
        pass

    def set_placeholder_text(self, *args):
        pass


class _ValueEntry(_NoOpWidget):
    """Entry stand-in returning a stored string value."""

    def __init__(self, *args, **kwargs):
        self._text = ""

    def set_text(self, text):
        self._text = text

    def get_text(self):
        return self._text


class _ValueCheckButton(_NoOpWidget):
    """CheckButton stand-in returning a stored active state."""

    def __init__(self, *args, **kwargs):
        self._active = False

    def set_active(self, active):
        self._active = active

    def get_active(self):
        return self._active


class _AppNamespace:
    """Real attribute bag so page-assigned callbacks are retrievable."""

    _ui_state = MagicMock()

    def __init__(self, config):
        self.ctx = MagicMock()
        self.ctx.config = config
        self.config = config


class TestOffsiteAdvancedLabel(unittest.TestCase):
    """The Advanced expander label turns orange when a child value is non-default."""

    def _create_page(self):
        op = _import_offsite_page()
        op.Gtk.ComboBoxText = _StatefulComboBoxText
        expander = MagicMock()
        op.Gtk.Expander.side_effect = [expander]

        app = _AppNamespace({"pools": []})

        with (
            patch.object(op, "_do_generate_snap"),
            patch.object(op, "do_detect_offsite_pool"),
        ):
            op.create_offsite_page(app, app.ctx)
        return op, app, expander

    def _install_default_widgets(self, op, app):
        """Replace the advanced widgets with fakes holding default values."""
        defaults = op.OFFSITE_DEFAULTS["variables"]
        yn_vars = op.OFFSITE_YN_VARIABLES
        widgets = {}
        for key in list(app.offsite_var_widgets):
            if key in yn_vars:
                combo = _StatefulComboBoxText()
                combo.append_text("Y")
                combo.append_text("N")
                combo.set_active(0 if defaults.get(key) == "Y" else 1)
                widgets[key] = combo
            else:
                widgets[key] = _ValueEntry()
                widgets[key].set_text(defaults.get(key, ""))
        app.offsite_var_widgets = widgets
        app.offsite_pause_scrubs = _ValueCheckButton()

    def _label_markup(self, expander):
        return expander.get_label_widget.return_value.set_markup.call_args[0][0]

    def test_changed_signals_connected_to_updater(self):
        op, app, _expander = self._create_page()
        original_widgets = dict(app.offsite_var_widgets)
        self._install_default_widgets(op, app)
        for widget in original_widgets.values():
            _assert_changed_connected(self, widget, app._offsite_update_advanced_label)

    def test_default_values_give_plain_label(self):
        op, app, expander = self._create_page()
        self._install_default_widgets(op, app)
        app._offsite_update_advanced_label()
        self.assertEqual(self._label_markup(expander), "<b>Advanced</b>")

    def test_non_default_var_turns_label_orange(self):
        op, app, expander = self._create_page()
        self._install_default_widgets(op, app)
        app.offsite_var_widgets["includes"].set_text("vm-")
        app._offsite_update_advanced_label()
        self.assertIn('foreground="orange"', self._label_markup(expander))

    def test_reverting_var_restores_plain_label(self):
        op, app, expander = self._create_page()
        self._install_default_widgets(op, app)
        widget = app.offsite_var_widgets["excludes"]
        widget.set_text("tmp")
        app._offsite_update_advanced_label()
        widget.set_text("")
        app._offsite_update_advanced_label()
        self.assertEqual(self._label_markup(expander), "<b>Advanced</b>")

    def test_pause_scrubs_turns_label_orange(self):
        op, app, expander = self._create_page()
        self._install_default_widgets(op, app)
        app.offsite_pause_scrubs.set_active(True)
        app._offsite_update_advanced_label()
        self.assertIn('foreground="orange"', self._label_markup(expander))

    def test_non_default_var_value_turns_orange(self):
        op, app, _expander = self._create_page()
        self._install_default_widgets(op, app)
        app.offsite_var_widgets["includes"].set_text("vm-")
        app._offsite_update_advanced_label()
        context = app.offsite_var_widgets["includes"].get_style_context()
        self.assertIn("zfsu-nondefault", context.classes)
        other = app.offsite_var_widgets["excludes"].get_style_context()
        self.assertNotIn("zfsu-nondefault", other.classes)

    def test_reverting_var_value_removes_orange(self):
        op, app, _expander = self._create_page()
        self._install_default_widgets(op, app)
        widget = app.offsite_var_widgets["includes"]
        widget.set_text("vm-")
        app._offsite_update_advanced_label()
        widget.set_text("")
        app._offsite_update_advanced_label()
        self.assertNotIn("zfsu-nondefault", widget.get_style_context().classes)

    def test_pause_scrubs_value_turns_orange(self):
        op, app, _expander = self._create_page()
        self._install_default_widgets(op, app)
        app.offsite_pause_scrubs.set_active(True)
        app._offsite_update_advanced_label()
        self.assertIn("zfsu-nondefault", app.offsite_pause_scrubs.get_style_context().classes)

    def test_load_config_refreshes_label(self):
        op, app, expander = self._create_page()
        self._install_default_widgets(op, app)
        op.Gtk.ComboBoxText = _StatefulComboBoxText
        op.load_offsite_config(app, {"variables": {"transfer_rate_limit": "50M"}})
        self.assertIn('foreground="orange"', self._label_markup(expander))


class TestOffsiteTrackerMirrorButton(unittest.TestCase):
    """The Offsite dirty tracker mirrors its styling onto Add Profile."""

    def test_tracker_constructed_with_mirror_attr(self):
        op = _import_offsite_page()
        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {}
        real_tracker = op.DirtyTracker
        op.DirtyTracker = MagicMock()
        self.addCleanup(setattr, op, "DirtyTracker", real_tracker)

        with (
            patch.object(op, "do_detect_offsite_pool"),
            patch.object(op, "_read_snapfile", return_value=None),
            patch.object(op, "_do_generate_snap"),
        ):
            op.create_offsite_page(app, app.ctx)

        op.DirtyTracker.assert_called_once()
        self.assertEqual(
            op.DirtyTracker.call_args.args[-1],
            "_offsite_save_button",
        )
        self.assertEqual(
            op.DirtyTracker.call_args.kwargs.get("mirror_button_attr"),
            "_offsite_add_profile_btn",
        )
        self.assertEqual(
            op.DirtyTracker.call_args.kwargs.get("page_name"),
            "offsite",
        )


class TestOnOffsiteAuditHolds(unittest.TestCase):
    """Audit Holds runs zfsauditholds via offsite_runner and respects Dry Run."""

    def _make_app(self, dry_run=False, running=False):
        app = MagicMock()
        app._dry_run_active = dry_run
        app.offsite_runner = MagicMock()
        app.offsite_runner.running = running
        app.ctx = SimpleNamespace(parent_dir="/opt/zfsutilities/bin", config={})
        return app

    def test_dry_run_passes_dry_run_flag(self):
        op = _import_offsite_page()
        app = self._make_app(dry_run=True)
        with patch.object(op, "log_msg"):
            op.on_offsite_audit_holds(app, app.ctx)
        app.offsite_runner.prepare_session_log.assert_called_once()
        steps = app.offsite_runner.set_steps.call_args[0][0]
        self.assertEqual(len(steps), 1)
        self.assertIn("audit_offsite_holds --dry-run", steps[0].command[2])
        app.offsite_runner.start.assert_called_once()

    def test_live_mode_passes_fix_flag(self):
        op = _import_offsite_page()
        app = self._make_app(dry_run=False)
        with patch.object(op, "log_msg"):
            op.on_offsite_audit_holds(app, app.ctx)
        steps = app.offsite_runner.set_steps.call_args[0][0]
        self.assertEqual(len(steps), 1)
        self.assertIn("audit_offsite_holds --fix", steps[0].command[2])

    def test_refuses_when_runner_busy(self):
        op = _import_offsite_page()
        app = self._make_app(running=True)
        with patch.object(op, "log_msg") as mock_log:
            op.on_offsite_audit_holds(app, app.ctx)
        app.offsite_runner.start.assert_not_called()
        self.assertTrue(any("already running" in c.args[0] for c in mock_log.call_args_list))

    def test_warns_when_runner_unavailable(self):
        op = _import_offsite_page()
        app = self._make_app()
        app.offsite_runner = None
        with patch.object(op, "log_msg") as mock_log:
            op.on_offsite_audit_holds(app, app.ctx)
        self.assertTrue(any("not available" in c.args[0] for c in mock_log.call_args_list))


if __name__ == "__main__":
    unittest.main()
