"""Tests for the Retention Policies tab UI."""

import os
import sys
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from unittest.mock import call as mock_call

from app_context import AppContext
from test_support import capture_logs, mock_gtk, temp_config_dir


def _pool_rows(*names, health="ONLINE"):
    """Fake repository pool rows (imported, any health) for scope helpers."""
    return [SimpleNamespace(name=name, health=health) for name in names]


def _clear_cached_modules(*names):
    """Remove named modules from sys.modules so they re-import fresh."""
    suffixes = tuple("." + n for n in names)
    for name in list(sys.modules.keys()):
        if name in names or name.endswith(suffixes):
            sys.modules.pop(name, None)


class _FakeStyleContext:
    """Records style classes added to / removed from a widget."""

    def __init__(self):
        self.classes = set()

    def add_class(self, name):
        self.classes.add(name)

    def remove_class(self, name):
        self.classes.discard(name)


def _recording_style_context(widget):
    """Return the widget's style context, creating a recording one on demand."""
    context = getattr(widget, "_style_context", None)
    if context is None:
        context = _FakeStyleContext()
        widget._style_context = context
    return context


class _FakeEntry:
    """Entry stand-in that stores text and records connected callbacks."""

    def __init__(self, text=""):
        self._text = text
        self._callbacks = {}

    def set_text(self, text):
        self._text = text

    def get_text(self):
        return self._text

    def set_width_chars(self, *_args):
        pass

    def connect(self, signal, callback):
        self._callbacks[signal] = callback

    def emit(self, signal):
        cb = self._callbacks.get(signal)
        if cb:
            cb()

    def get_style_context(self):
        return _recording_style_context(self)


class _FakeLabel:
    """Label stand-in that records markup/text changes."""

    def __init__(self):
        self._text = ""
        self._markup = ""

    def set_text(self, text):
        self._text = text
        self._markup = ""

    def set_markup(self, markup):
        self._markup = markup
        self._text = ""


class _FakeStore:
    """Minimal ListStore stand-in for dirty comparisons."""

    def __init__(self, rows=None):
        self._rows = [list(r) for r in (rows or [])]

    def __iter__(self):
        return iter(self._rows)

    def __len__(self):
        return len(self._rows)

    def __getitem__(self, key):
        # Support both integer indices and TreePath-like objects (including
        # MagicMock stand-ins used under mock_gtk).
        if isinstance(key, int):
            return self._rows[key]
        get_indices = getattr(key, "get_indices", None)
        if get_indices is not None:
            return self._rows[get_indices()[0]]
        return self._rows[int(key)]

    def clear(self):
        self._rows = []

    def append(self, row):
        self._rows.append(list(row))


class _FakeTreePath:
    """Minimal stand-in for a Gtk.TreePath."""

    def __init__(self, idx):
        self._idx = idx

    def get_indices(self):
        return [self._idx]

    def __eq__(self, other):
        return isinstance(other, _FakeTreePath) and self._idx == other._idx

    def __repr__(self):
        return f"_FakeTreePath({self._idx})"


class TestRetentionPagePruneLabel(unittest.TestCase):
    """Verify the prune snapshot label entry sizing."""

    def test_prune_label_entry_is_twenty_chars_wide(self):
        """The snapshot label entry should be wide enough for typical labels."""
        _clear_cached_modules(
            "retention_page",
            "retention_actions",
            "action_dispatch",
            "zfsutilities_gui",
        )
        with temp_config_dir(), mock_gtk(fresh=True):
            import retention_page as rp

            # Avoid filesystem / subprocess side effects during page creation
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            app = MagicMock()
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                version="dev",
            )

            with patch.object(rp, "import_legacy_retention", return_value=False):
                rp.create_retention_page(app, app.ctx)

            # Gtk.Entry() is a shared per-class mock, so other Entry widgets
            # built during page creation also record set_width_chars calls;
            # assert the prune label's 20-char sizing happened.
            app._ret_prune_label_entry.set_width_chars.assert_any_call(20)


class TestMassDeleteVarTooltips(unittest.TestCase):
    """Every mass-delete variable row's input widget carries a tooltip."""

    def _build_page(self):
        _clear_cached_modules(
            "retention_page",
            "retention_actions",
            "action_dispatch",
            "zfsutilities_gui",
        )
        with temp_config_dir(), mock_gtk(fresh=True):
            import retention_page as rp

            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            app = MagicMock()
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                version="dev",
            )

            with patch.object(rp, "import_legacy_retention", return_value=False):
                rp.create_retention_page(app, app.ctx)

            return rp, app

    def test_dict_covers_every_mass_delete_variable(self):
        rp, _app = self._build_page()
        expected = set(rp.MASS_DELETE_VARIABLES) | {
            "snapshot_has",
            "releaseholds",
            "allow_offline_counterpart",
        }
        self.assertEqual(set(rp._RETENTION_MASS_DELETE_TOOLTIPS), expected)
        for key, tooltip in rp._RETENTION_MASS_DELETE_TOOLTIPS.items():
            self.assertTrue(tooltip.strip(), f"{key} tooltip is empty")

    def test_widgets_receive_tooltips(self):
        rp, app = self._build_page()
        # Entry widgets share one mock under mock_gtk, so the accumulated
        # call list must hold every entry-typed row's tooltip.
        widget = app._ret_mass_delete_widgets["includes"]
        texts = [c.args[0] for c in widget.set_tooltip_text.call_args_list]
        for key in ("includes", "excludes", "startwith", "endwith", "snapshot_has"):
            self.assertIn(rp._RETENTION_MASS_DELETE_TOOLTIPS[key], texts)

    def test_releaseholds_combo_receives_tooltip(self):
        """Each Y/N mass-delete combo carries its own dict tooltip."""
        _clear_cached_modules(
            "retention_page",
            "retention_actions",
            "action_dispatch",
            "zfsutilities_gui",
        )
        with temp_config_dir(), mock_gtk(fresh=True):
            import retention_page as rp

            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = MagicMock()
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                version="dev",
            )
            with (
                patch.object(rp, "import_legacy_retention", return_value=False),
                patch.object(
                    rp.add_var_row.__globals__["Gtk"],
                    "ComboBoxText",
                    side_effect=lambda *_a, **_kw: MagicMock(),
                ),
            ):
                rp.create_retention_page(app, app.ctx)

            for key in ("releaseholds", "allow_offline_counterpart"):
                widget = app._ret_mass_delete_widgets[key]
                texts = [c.args[0] for c in widget.set_tooltip_text.call_args_list]
                self.assertIn(rp._RETENTION_MASS_DELETE_TOOLTIPS[key], texts)


class TestRetentionStaticTooltips(unittest.TestCase):
    """Static tooltips on the retention tables and prune controls."""

    def _build_page(self, header_recorder=None, attach_recorder=None):
        _clear_cached_modules(
            "retention_page",
            "retention_actions",
            "action_dispatch",
            "zfsutilities_gui",
        )
        with temp_config_dir(), mock_gtk(fresh=True):
            import retention_page as rp

            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            app = MagicMock()
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                version="dev",
            )

            with patch.object(rp, "import_legacy_retention", return_value=False):
                patches = []
                if header_recorder is not None:
                    patches.append(patch.object(rp, "set_column_header_tooltip", header_recorder))
                if attach_recorder is not None:
                    patches.append(patch.object(rp, "attach_cell_tooltips", attach_recorder))
                with ExitStack() as stack:
                    for p in patches:
                        stack.enter_context(p)
                    rp.create_retention_page(app, app.ctx)

            return rp, app

    def test_bucket_and_prune_table_headers_carry_tooltips(self):
        recorder = MagicMock()
        _rp, _app = self._build_page(header_recorder=recorder)

        recorded = [(c.args[1], c.args[2]) for c in recorder.call_args_list]
        self.assertEqual(
            [title for title, _tip in recorded],
            ["Bucket", "Type", "Retain Count", "Min Age (days)", "Pool", "Health"],
        )
        for title, tip in recorded:
            self.assertTrue(tip and tip.strip(), f"{title} header tooltip is empty")

    def test_both_tables_attach_cell_tooltips(self):
        """Ellipsized bucket and prune cells show their full text on hover."""
        recorder = MagicMock()
        rp, app = self._build_page(attach_recorder=recorder)

        calls = recorder.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0].args[0], app._ret_view)
        self.assertIs(calls[0].args[1], app._ret_store)
        self.assertIs(calls[1].args[0], app._ret_prune_view)
        self.assertIs(calls[1].args[1], app._ret_prune_store)

        # The text renderers ellipsize (Bucket, Type, Pool, Health); the
        # Retain Count and Min Age spin renderers are a different class.
        renderer = rp.Gtk.CellRendererText.return_value
        ellipsize_calls = [
            c for c in renderer.set_property.call_args_list if c.args == ("ellipsize", 3)
        ]
        self.assertEqual(len(ellipsize_calls), 4)

    def test_pool_combo_and_prune_controls_carry_tooltips(self):
        rp, app = self._build_page()

        combo_texts = [
            c.args[0] for c in rp.Gtk.ComboBoxText.return_value.set_tooltip_text.call_args_list
        ]
        self.assertIn("Choose the pool whose retention buckets are edited.", combo_texts)

        entry_texts = [
            c.args[0] for c in app._ret_prune_label_entry.set_tooltip_text.call_args_list
        ]
        self.assertTrue(
            any("Only snapshots carrying this label are pruned" in t for t in entry_texts)
        )

        check_texts = [c.args[0] for c in app._ret_verb_check.set_tooltip_text.call_args_list]
        self.assertTrue(any("Log why each snapshot is kept or deleted" in t for t in check_texts))
        ignore_texts = [
            c.args[0] for c in app._ret_ignore_retention_check.set_tooltip_text.call_args_list
        ]
        self.assertTrue(any("regardless of" in t for t in ignore_texts))

        expander_tips = rp.Gtk.Expander.return_value.set_tooltip_text.call_args_list
        self.assertEqual(len(expander_tips), 1)
        self.assertTrue(expander_tips[0].args[0].strip())


class TestRetentionPagePoolLabel(unittest.TestCase):
    """Verify the current-pool label is updated when a pool is loaded."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def test_load_pool_updates_label(self):
        with temp_config_dir():
            rp = self._fresh_module()
            config = {
                "retention": {
                    "default": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                }
            }
            app = MagicMock()
            app.ctx = AppContext(
                config=config,
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_label_entry = _FakeEntry("dailybackup")
            app._ret_original_prune_label = "dailybackup"
            app._ret_status_label = _FakeLabel()
            app._ret_save_button = None
            app._ret_add_profile_btn = None
            app._ret_pool_list = ["default"]
            app._ret_pending = {}
            app._ret_original = {}
            app._ret_store = _FakeStore()

            rp._load_pool_into_store(app, app.ctx, "default")

            app._ret_pool_label.set_text.assert_called_once_with(
                "Editing retention policy for pool: default"
            )


class TestRetentionPageLabelDirtyState(unittest.TestCase):
    """Verify prune-label dirty detection, save, and revert."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def _make_app(self, rp, label="dailybackup", buckets=None):
        app = MagicMock()
        app._ret_prune_label_entry = _FakeEntry(label)
        app._ret_original_prune_label = label
        app._ret_verb_check = None
        app._ret_original_verb = None
        app._ret_store = _FakeStore(
            buckets
            or [
                ["d", "Daily", 3, 0],
                ["w", "Weekly", 2, 0],
            ]
        )
        app._ret_original = {
            "default": [
                {"name": "d", "retain": 3, "minage": 0},
                {"name": "w", "retain": 2, "minage": 0},
            ]
        }
        app._ret_pool = "default"
        app._ret_status_label = _FakeLabel()
        app._ret_save_button = MagicMock()
        app._ret_add_profile_btn = MagicMock()
        return app

    def test_label_change_marks_dirty(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._make_app(rp)
            self.assertFalse(rp._is_dirty(app))

            app._ret_prune_label_entry.set_text("weekly")
            self.assertTrue(rp._is_dirty(app))

    def test_bucket_change_still_marks_dirty(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._make_app(rp)
            self.assertFalse(rp._is_dirty(app))

            app._ret_store._rows[0][2] = 99
            self.assertTrue(rp._is_dirty(app))

    def test_min_age_on_a_zero_retain_bucket_is_no_warning(self):
        # zfsretain hands that age to delsnap whatever the retain count is,
        # so the setting delays deletion; the status line has nothing to say.
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._make_app(
                rp,
                buckets=[["d", "Daily", 0, 30]],
            )
            app._ret_original = {"default": [{"name": "d", "retain": 0, "minage": 30}]}

            with patch.object(rp, "set_button_markup_red") as mock_red:
                rp._update_ret_status(app)

            self.assertEqual(app._ret_status_label._markup, "")
            self.assertEqual(app._ret_status_label._text, "")
            # Nothing to save: the Save button is not marked.
            self.assertFalse(any(call.args[1] for call in mock_red.call_args_list))

    def test_update_status_styles_save_button_when_label_changes(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._make_app(rp)

            with patch.object(rp, "set_button_markup_red") as mock_red:
                app._ret_prune_label_entry.set_text("weekly")
                rp._update_ret_status(app)
                mock_red.assert_any_call(app._ret_save_button, True)

    def test_update_status_styles_add_profile_button_alongside_save(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._make_app(rp)

            with (
                patch.object(rp, "set_button_markup_red") as mock_red,
                patch.object(rp, "set_page_tab_attention") as mock_tab,
            ):
                app._ret_prune_label_entry.set_text("weekly")
                rp._update_ret_status(app)

            self.assertEqual(
                mock_red.call_args_list,
                [
                    mock_call(app._ret_save_button, True),
                    mock_call(app._ret_add_profile_btn, True),
                ],
            )
            mock_tab.assert_called_with(app, "retention", "dirty", True)

    def test_style_retention_buttons_skips_missing_buttons(self):
        with temp_config_dir():
            rp = self._fresh_module()

            class _PlainApp:
                pass

            app = _PlainApp()
            app._ret_save_button = MagicMock()
            with patch.object(rp, "set_button_markup_red") as mock_red:
                rp._style_retention_buttons(app, True)
            mock_red.assert_called_once_with(app._ret_save_button, True)

    def test_save_persists_label_and_clears_dirty(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._make_app(rp)
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir="",
                version="dev",
            )

            app._ret_prune_label_entry.set_text("weekly")
            self.assertTrue(rp._is_dirty(app))

            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_save(None, app, app.ctx)

            self.assertEqual(app.ctx.config["prune_label"], "weekly")
            self.assertEqual(app._ret_original_prune_label, "weekly")
            self.assertFalse(rp._is_dirty(app))

    def test_save_normalizes_empty_label_to_default(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._make_app(rp)
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir="",
                version="dev",
            )

            app._ret_prune_label_entry.set_text("   ")
            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_save(None, app, app.ctx)

            self.assertEqual(app.ctx.config["prune_label"], "dailybackup")
            self.assertEqual(app._ret_original_prune_label, "dailybackup")

    def test_revert_restores_label(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._make_app(rp)
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [
                            {"name": "d", "retain": 3, "minage": 0},
                            {"name": "w", "retain": 2, "minage": 0},
                        ]
                    }
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )

            app._ret_prune_label_entry.set_text("weekly")
            self.assertTrue(rp._is_dirty(app))

            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_revert(None, app, app.ctx)

            self.assertEqual(app._ret_prune_label_entry.get_text(), "dailybackup")


class TestRetentionPageProfileConfig(unittest.TestCase):
    """Verify profile capture/recall includes the prune label."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def test_collect_profile_config_includes_label(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = MagicMock()
            app._ret_prune_label_entry = _FakeEntry("weekly")
            selection = MagicMock()
            selection.get_selected_rows.return_value = (MagicMock(), [])
            app._ret_prune_view.get_selection.return_value = selection

            cfg = rp.collect_retention_profile_config(app)

            self.assertEqual(cfg["prune_label"], "weekly")
            self.assertEqual(cfg["prune_pools"], [])

    def test_load_profile_config_sets_label(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = MagicMock()
            app._ret_prune_label_entry = _FakeEntry("dailybackup")
            app._ret_prune_store = []
            app._ret_prune_view = MagicMock()

            rp.load_retention_profile_config(app, {"prune_label": "monthly", "prune_pools": []})

            self.assertEqual(app._ret_prune_label_entry.get_text(), "monthly")
            self.assertEqual(app._ret_original_prune_label, "monthly")

    def test_load_profile_config_warns_for_pools_missing_from_list(self):
        """Recalling a profile names prune_pools entries with no current row."""
        with temp_config_dir():
            rp = self._fresh_module()
            app = MagicMock()
            app._ret_prune_label_entry = _FakeEntry("dailybackup")
            app._ret_prune_store = _FakeStore([["tank", "ONLINE"]])
            selection = MagicMock()
            app._ret_prune_view = MagicMock()
            app._ret_prune_view.get_selection.return_value = selection

            with capture_logs() as logs:
                rp.load_retention_profile_config(
                    app,
                    {"prune_label": "monthly", "prune_pools": ["tank", "<offsite>", "gone"]},
                )

            self.assertEqual(app._ret_prune_label_entry.get_text(), "monthly")
            selection.select_path.assert_called_once()
            self.assertTrue(
                any(
                    "WARN: profile pools missing from prune list: <offsite>, gone" in log
                    for log in logs
                )
            )


class TestRetentionPageMultiPoolSave(unittest.TestCase):
    """Verify edits to multiple pools are saved together."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def _make_app(self, rp, config, current_pool="default"):
        app = MagicMock()
        # Managed-pool scope: register the fixture pool so the save gate
        # accepts policy writes for it.
        config.setdefault("pools", [{"name": "fivebays", "offsite_candidate": False}])
        app.ctx = AppContext(
            config=config,
            script_dir="",
            parent_dir="",
            version="dev",
        )
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.list_pools.return_value = _pool_rows("fivebays")
        app._ret_prune_label_entry = _FakeEntry("dailybackup")
        app._ret_original_prune_label = "dailybackup"
        app._ret_verb_check = None
        app._ret_original_verb = None
        app._ret_status_label = _FakeLabel()
        app._ret_save_button = None
        app._ret_add_profile_btn = None
        app._ret_pool_list = ["default", "fivebays"]
        app._ret_pending = {}
        app._ret_original = {}
        app._ret_store = _FakeStore()
        rp._load_pool_into_store(app, app.ctx, current_pool)
        return app

    def test_switching_pools_preserves_edits(self):
        """Edits to a pool should survive switching away and back."""
        with temp_config_dir():
            rp = self._fresh_module()
            config = {
                "retention": {
                    "default": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                    "fivebays": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                }
            }
            app = self._make_app(rp, config, current_pool="default")
            app._ret_store._rows[0][2] = 99

            combo = MagicMock()
            combo.get_active_text.return_value = "fivebays"
            rp._on_pool_changed(combo, app)

            self.assertEqual(app._ret_pool, "fivebays")
            self.assertEqual(app._ret_pending["default"][0]["retain"], 99)

            app._ret_store._rows[0][2] = 77
            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_save(None, app, app.ctx)

            self.assertEqual(config["retention"]["default"][0]["retain"], 99)
            self.assertEqual(config["retention"]["fivebays"][0]["retain"], 77)
            self.assertFalse(rp._is_dirty(app))

    def test_multi_pool_save_logs_all_pools(self):
        """Saving multiple changed pools should list each pool in the log."""
        with temp_config_dir():
            rp = self._fresh_module()
            config = {
                "retention": {
                    "default": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                    "fivebays": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                }
            }
            app = self._make_app(rp, config, current_pool="default")
            app._ret_store._rows[0][2] = 99

            combo = MagicMock()
            combo.get_active_text.return_value = "fivebays"
            rp._on_pool_changed(combo, app)
            app._ret_store._rows[0][2] = 77

            with capture_logs() as logs, patch.object(rp, "_update_ret_status"):
                rp._on_ret_save(None, app, app.ctx)

            self.assertTrue(
                any("pools:" in log and "default" in log and "fivebays" in log for log in logs)
            )

    def test_dirty_detects_pending_pool_while_current_is_clean(self):
        """The dirty flag should reflect unsaved edits in non-current pools."""
        with temp_config_dir():
            rp = self._fresh_module()
            config = {
                "retention": {
                    "default": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                    "fivebays": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                }
            }
            app = self._make_app(rp, config, current_pool="default")
            app._ret_store._rows[0][2] = 99

            combo = MagicMock()
            combo.get_active_text.return_value = "fivebays"
            rp._on_pool_changed(combo, app)

            self.assertTrue(rp._is_dirty(app))

    def test_revert_clears_pending_for_current_pool(self):
        """Reverting a pool should drop its pending edits."""
        with temp_config_dir():
            rp = self._fresh_module()
            config = {
                "retention": {
                    "default": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                    "fivebays": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                }
            }
            app = self._make_app(rp, config, current_pool="default")
            app._ret_store._rows[0][2] = 99

            combo = MagicMock()
            combo.get_active_text.return_value = "fivebays"
            rp._on_pool_changed(combo, app)
            self.assertIn("default", app._ret_pending)

            # Switch back to default so the revert targets the edited pool.
            combo.get_active_text.return_value = "default"
            rp._on_pool_changed(combo, app)

            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_revert(None, app, app.ctx)

            self.assertNotIn("default", app._ret_pending)
            self.assertEqual(app._ret_store._rows[0][2], 3)

    def test_round_trip_pool_still_saves_after_returning(self):
        """Editing a pool, switching away and back, then saving must persist it."""
        with temp_config_dir():
            rp = self._fresh_module()
            config = {
                "retention": {
                    "default": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                    "fivebays": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                }
            }
            app = self._make_app(rp, config, current_pool="fivebays")
            app._ret_store._rows[0][2] = 77

            combo = MagicMock()
            combo.get_active_text.return_value = "default"
            rp._on_pool_changed(combo, app)
            self.assertEqual(app._ret_pending["fivebays"][0]["retain"], 77)

            # Return to fivebays without further edits and save.
            combo.get_active_text.return_value = "fivebays"
            rp._on_pool_changed(combo, app)

            with capture_logs() as logs, patch.object(rp, "_update_ret_status"):
                rp._on_ret_save(None, app, app.ctx)

            self.assertEqual(config["retention"]["fivebays"][0]["retain"], 77)
            self.assertTrue(any("Retention policy saved for pool: fivebays" in log for log in logs))

    def test_revert_clears_pending_for_all_pools(self):
        """Revert should discard pending edits for every pool, matching Save."""
        with temp_config_dir():
            rp = self._fresh_module()
            config = {
                "retention": {
                    "default": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                    "fivebays": [
                        {"name": "d", "retain": 3, "minage": 0},
                    ],
                }
            }
            app = self._make_app(rp, config, current_pool="default")
            app._ret_store._rows[0][2] = 99

            combo = MagicMock()
            combo.get_active_text.return_value = "fivebays"
            rp._on_pool_changed(combo, app)
            app._ret_store._rows[0][2] = 77

            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_revert(None, app, app.ctx)

            self.assertEqual(app._ret_pending, {})
            self.assertEqual(app._ret_store._rows[0][2], 3)
            self.assertFalse(rp._is_dirty(app))


class TestRetentionPageNewInstallCleanup(unittest.TestCase):
    """Verify fresh installs keep only the default retention policy."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def _make_context(self, config, is_new_install):
        return AppContext(
            config=config,
            script_dir="",
            parent_dir="",
            version="dev",
            is_new_install=is_new_install,
        )

    def test_new_install_clears_pool_specific_policies(self):
        """Legacy-imported pool policies are cleared when the user confirms."""
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            default_buckets = [
                {"name": "d", "retain": 3, "minage": 0},
            ]
            config = {"retention": {"default": default_buckets}}
            ctx = self._make_context(config, is_new_install=True)

            def _fake_import_legacy(c, _parent_dir):
                c.setdefault("retention", {})["threeamigos"] = [dict(b) for b in default_buckets]
                c["retention"]["fivebays"] = [dict(b) for b in default_buckets]
                return ["threeamigos", "fivebays"]

            app = MagicMock()
            app.ctx = ctx
            app._ui_state = MagicMock()

            with (
                patch.object(rp, "import_legacy_retention", side_effect=_fake_import_legacy),
                patch.object(rp.Gtk, "MessageDialog") as msg_dlg,
            ):
                msg_dlg.return_value.run.return_value = rp.Gtk.ResponseType.YES
                rp.create_retention_page(app, ctx)

            self.assertIn("default", config["retention"])
            self.assertNotIn("threeamigos", config["retention"])
            self.assertNotIn("fivebays", config["retention"])
            self.assertFalse(ctx.is_new_install)

    def test_new_install_keeps_pool_specific_policies_when_cancelled(self):
        """Pool-specific policies are preserved when the user cancels cleanup."""
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            default_buckets = [{"name": "d", "retain": 3, "minage": 0}]
            config = {
                "retention": {
                    "default": default_buckets,
                    "tank": [dict(b) for b in default_buckets],
                }
            }
            ctx = self._make_context(config, is_new_install=True)

            app = MagicMock()
            app.ctx = ctx
            app._ui_state = MagicMock()

            with (
                patch.object(rp, "import_legacy_retention", return_value=[]),
                patch.object(rp.Gtk, "MessageDialog") as msg_dlg,
            ):
                msg_dlg.return_value.run.return_value = rp.Gtk.ResponseType.CANCEL
                rp.create_retention_page(app, ctx)

            self.assertIn("default", config["retention"])
            self.assertIn("tank", config["retention"])
            self.assertFalse(ctx.is_new_install)

    def test_existing_install_keeps_pool_specific_policies(self):
        """Pool policies are not cleared when this is not a new install."""
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            default_buckets = [{"name": "d", "retain": 3, "minage": 0}]
            config = {
                "retention": {
                    "default": default_buckets,
                    "tank": [{"name": "d", "retain": 7, "minage": 0}],
                }
            }
            ctx = self._make_context(config, is_new_install=False)

            app = MagicMock()
            app.ctx = ctx
            app._ui_state = MagicMock()

            with patch.object(rp, "import_legacy_retention", return_value=[]):
                rp.create_retention_page(app, ctx)

            self.assertIn("tank", config["retention"])
            self.assertEqual(config["retention"]["tank"][0]["retain"], 7)


class TestRetentionSaveManagedScopeGate(unittest.TestCase):
    """The retention save gate refuses policies for non-managed pools."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def test_save_refused_for_unregistered_pool(self):
        """A pending edit for an unregistered pool blocks the whole save."""
        with temp_config_dir():
            rp = self._fresh_module()
            config = {
                "retention": {
                    "default": [{"name": "d", "retain": 3, "minage": 0}],
                    "bootpool": [{"name": "d", "retain": 3, "minage": 0}],
                },
                "pools": [{"name": "tank", "offsite_candidate": False}],
            }
            app = MagicMock()
            app.ctx = AppContext(config=config, script_dir="", parent_dir="", version="dev")
            app.ctx.zfs_repository = MagicMock()
            # bootpool is imported but unregistered; the current pool is
            # "default" (a placeholder key), the pending edit is bootpool's.
            app._ret_pool = "default"
            app._ret_original = {"default": [{"name": "d", "retain": 3, "minage": 0}]}
            app._ret_pending = {"bootpool": [{"name": "d", "retain": 9, "minage": 0}]}
            app._ret_store = _FakeStore()

            def _buckets(_app=None):
                return [{"name": "d", "retain": 3, "minage": 0}]

            with (
                patch.object(rp, "_store_to_buckets", side_effect=_buckets),
                patch.object(rp, "show_error") as mock_error,
                patch.object(rp, "save_retention") as mock_save,
            ):
                rp._on_ret_save(None, app, app.ctx)

            mock_save.assert_not_called()
            self.assertIn("bootpool", mock_error.call_args[0][1])
            # The pending edit survives for when the pool is registered.
            self.assertIn("bootpool", app._ret_pending)


class TestRetentionPagePruneList(unittest.TestCase):
    """Verify the prune list matches zfscleanup pool selection semantics."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def test_prune_list_includes_online_configured_pools(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("tank", "archive"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                        {"name": "archive", "offsite_candidate": False},
                    ],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore()

            rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertEqual(pools, ["archive", "tank"])
            self.assertTrue(all(row[1] == "ONLINE" for row in app._ret_prune_store))

    def test_prune_list_uses_config_pools(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("tank", "nopolicy"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                        "tank": [{"name": "d", "retain": 3, "minage": 0}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                    ],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore()

            rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertIn("tank", pools)
            self.assertNotIn("nopolicy", pools)

    def test_prune_list_empty_registry_lists_nothing(self):
        """Managed-pool scope: no registration, no prune rows — the GUI never
        falls back to unregistered online pools (bin/zfscleanup keeps its
        own CLI fallback)."""
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("tank", "nopolicy"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                    }
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore()

            rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertEqual(pools, [])

    def test_prune_list_shows_real_health(self):
        """A registered DEGRADED pool is online per the Pools tab and lists
        with its live health, not a hardcoded ONLINE."""
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(
                return_value=[
                    SimpleNamespace(name="tank", health="ONLINE"),
                    SimpleNamespace(name="archive", health="DEGRADED"),
                ]
            )

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                        {"name": "archive", "offsite_candidate": False},
                    ],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore()

            rp.refresh_prune_pools(app)

            health = {row[0]: row[1] for row in app._ret_prune_store}
            self.assertEqual(health, {"archive": "DEGRADED", "tank": "ONLINE"})

    def test_prune_list_excludes_offline_configured_pool(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("tank"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                        {"name": "offline", "offsite_candidate": False},
                    ],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore()

            rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertIn("tank", pools)
            self.assertNotIn("offline", pools)

    def test_prune_list_preserves_existing_order_for_remaining_pools(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("tank", "archive"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                        {"name": "archive", "offsite_candidate": False},
                    ],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore([["tank", "ONLINE"]])

            rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertEqual(pools, ["tank", "archive"])

    def test_prune_list_uses_saved_order_on_refresh(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("tank", "archive"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                        {"name": "archive", "offsite_candidate": False},
                    ],
                    "prune_pools_order": ["archive", "tank"],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore()

            rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertEqual(pools, ["archive", "tank"])

    def test_drag_end_saves_store_order(self):
        with temp_config_dir():
            rp = self._fresh_module()

            app = MagicMock()
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore([["tank", "ONLINE"], ["archive", "ONLINE"]])

            rp._on_prune_drag_end(MagicMock(), MagicMock(), app)

            self.assertEqual(app.ctx.config["prune_pools_order"], ["tank", "archive"])

    def test_refresh_preserves_selected_pools(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("tank", "archive"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                        {"name": "archive", "offsite_candidate": False},
                    ],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            store = _FakeStore([["tank", "ONLINE"], ["archive", "ONLINE"]])
            app._ret_prune_store = store

            selection = MagicMock()
            selection.get_selected_rows.return_value = (store, [_FakeTreePath(0), _FakeTreePath(1)])
            app._ret_prune_view = MagicMock()
            app._ret_prune_view.get_selection.return_value = selection

            with patch.object(
                rp.Gtk.TreePath,
                "new_from_indices",
                side_effect=lambda idx: _FakeTreePath(idx[0]),
            ):
                rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertEqual(pools, ["tank", "archive"])
            self.assertEqual(selection.select_path.call_count, 2)
            selection.select_path.assert_any_call(_FakeTreePath(0))
            selection.select_path.assert_any_call(_FakeTreePath(1))

    def test_refresh_does_not_reselect_missing_pool(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("archive"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                        {"name": "archive", "offsite_candidate": False},
                    ],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            store = _FakeStore([["tank", "ONLINE"], ["archive", "ONLINE"]])
            app._ret_prune_store = store

            selection = MagicMock()
            selection.get_selected_rows.return_value = (
                store,
                [_FakeTreePath(0)],  # tank was selected
            )
            app._ret_prune_view = MagicMock()
            app._ret_prune_view.get_selection.return_value = selection

            rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertEqual(pools, ["archive"])
            selection.select_path.assert_not_called()

    def test_prune_list_shows_offsite_candidate_by_name(self):
        """An online offsite-candidate pool is listed by name, never as <offsite>."""
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("tank", "z22tb"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                        "<offsite>": [{"name": "s", "retain": 4, "minage": 65}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                        {"name": "z22tb", "offsite_candidate": True},
                        {"name": "z40tb", "offsite_candidate": True},
                    ],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore()

            rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertEqual(pools, ["tank", "z22tb"])
            self.assertTrue(all(row[1] == "ONLINE" for row in app._ret_prune_store))

    def test_prune_list_omits_offsite_row_when_none_online(self):
        """No <offsite> placeholder row appears when no offsite pool is online."""
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=_pool_rows("tank"))

            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {
                        "default": [{"name": "d", "retain": 3, "minage": 0}],
                        "<offsite>": [{"name": "s", "retain": 4, "minage": 65}],
                    },
                    "pools": [
                        {"name": "tank", "offsite_candidate": False},
                        {"name": "z22tb", "offsite_candidate": True},
                    ],
                },
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_store = _FakeStore()

            rp.refresh_prune_pools(app)

            pools = [row[0] for row in app._ret_prune_store]
            self.assertEqual(pools, ["tank"])


class TestTabNavigationWiring(unittest.TestCase):
    """Editable spin renderers are wired for Tab/Shift+Tab navigation."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def test_spin_renderers_connect_editing_started(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            renderers = []

            def _make_spin():
                r = MagicMock()
                r._connections = []

                def _connect(signal, callback, *args):
                    r._connections.append((signal, callback, args))

                r.connect.side_effect = _connect
                renderers.append(r)
                return r

            app = MagicMock()
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                version="dev",
            )

            with (
                patch.object(rp.Gtk, "CellRendererSpin", side_effect=_make_spin),
                patch.object(rp, "import_legacy_retention", return_value=False),
            ):
                rp.create_retention_page(app, app.ctx)

            self.assertEqual(len(renderers), 2)
            for idx, renderer in enumerate(renderers):
                editing_connections = [
                    c for c in renderer._connections if c[0] == "editing-started"
                ]
                self.assertEqual(
                    len(editing_connections),
                    1,
                    f"Renderer {idx} should have one editing-started connection",
                )
                _signal, handler, args = editing_connections[0]
                self.assertIs(handler, rp._on_editing_started)
                self.assertEqual(args[1], 2 + idx)

    def test_editing_started_handler_wires_key_press(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            renderers = []

            def _make_spin():
                r = MagicMock()
                r._connections = []

                def _connect(signal, callback, *args):
                    r._connections.append((signal, callback, args))

                r.connect.side_effect = _connect
                renderers.append(r)
                return r

            app = MagicMock()
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                version="dev",
            )

            with (
                patch.object(rp.Gtk, "CellRendererSpin", side_effect=_make_spin),
                patch.object(rp, "import_legacy_retention", return_value=False),
            ):
                rp.create_retention_page(app, app.ctx)

            renderer = renderers[0]
            editing_connections = [c for c in renderer._connections if c[0] == "editing-started"]
            self.assertEqual(len(editing_connections), 1)
            _signal, handler, args = editing_connections[0]
            editable = MagicMock()
            treeview = args[0]
            col_idx = args[1]

            with patch.object(rp, "handle_editing_key_press") as mock_handler:
                handler(renderer, editable, "0", treeview, col_idx)

            editable.connect.assert_called_once()
            conn_args = editable.connect.call_args[0]
            self.assertEqual(conn_args[0], "key-press-event")
            self.assertIs(conn_args[1], mock_handler)
            self.assertEqual(conn_args[2], treeview)
            self.assertEqual(conn_args[3], "0")
            self.assertEqual(conn_args[4], col_idx)
            self.assertEqual(conn_args[5], [2, 3])


class TestRetentionPageMassDelete(unittest.TestCase):
    """Verify the Advanced mass-delete card and its config handling."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def _make_app(self, rp, config):
        app = MagicMock()
        app.ctx = AppContext(
            config=config,
            script_dir="",
            parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            version="dev",
        )
        app._ret_verb_check = None
        app._ret_original_verb = None
        return app

    def test_mass_delete_widgets_created(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = self._make_app(rp, {"retention": {"default": []}})

            with patch.object(rp, "import_legacy_retention", return_value=False):
                rp.create_retention_page(app, app.ctx)

            self.assertIsInstance(app._ret_mass_delete_widgets, dict)
            for key in rp.MASS_DELETE_VARIABLES + ["snapshot_has", "releaseholds"]:
                self.assertIn(key, app._ret_mass_delete_widgets)
            self.assertIsNotNone(app._ret_ignore_retention_check)

    def test_danger_frame_label_uses_red_markup(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = self._make_app(rp, {"retention": {"default": []}})

            with patch.object(rp, "import_legacy_retention", return_value=False):
                rp.create_retention_page(app, app.ctx)

            label = app._ret_danger_label
            markups = [c[0][0] for c in label.set_markup.call_args_list]
            expected = "<span color='red'><b>Mass Delete Filters - Danger Zone</b></span>"
            self.assertIn(expected, markups)

    def test_ignore_checkbox_has_tooltip(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = self._make_app(rp, {"retention": {"default": []}})

            with patch.object(rp, "import_legacy_retention", return_value=False):
                rp.create_retention_page(app, app.ctx)

            tooltip = app._ret_ignore_retention_check.set_tooltip_text.call_args[0][0]
            self.assertIn("Prune deletes every matching snapshot", tooltip)
            self.assertIn("Mass Delete Filters", tooltip)

    def test_loads_saved_mass_delete_config(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = self._make_app(
                rp,
                {
                    "retention": {"default": []},
                    "retention_mass_delete": {
                        "includes": "proxmox",
                        "excludes": "temp",
                        "snapshot_has": "weekly",
                        "releaseholds": "Y",
                        "ignore_retention_policies": True,
                    },
                },
            )

            with patch.object(rp, "import_legacy_retention", return_value=False):
                rp.create_retention_page(app, app.ctx)

            self.assertEqual(app._ret_mass_delete_original["includes"], "proxmox")
            self.assertEqual(app._ret_mass_delete_original["excludes"], "temp")
            self.assertEqual(app._ret_mass_delete_original["snapshot_has"], "weekly")
            self.assertEqual(app._ret_mass_delete_original["releaseholds"], "Y")
            self.assertTrue(app._ret_mass_delete_original["ignore_retention_policies"])

    def test_mass_delete_dirty_detection(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = MagicMock()
            app._ret_prune_label_entry = _FakeEntry("dailybackup")
            app._ret_original_prune_label = "dailybackup"
            app._ret_verb_check = None
            app._ret_original_verb = None
            app._ret_store = _FakeStore(
                [
                    ["d", "Daily", 3, 0],
                ]
            )
            app._ret_original = {
                "default": [
                    {"name": "d", "retain": 3, "minage": 0},
                ]
            }
            app._ret_pool = "default"
            app._ret_status_label = _FakeLabel()
            app._ret_save_button = None
            app._ret_add_profile_btn = None
            app._ret_pending = {}
            app._ret_mass_delete_widgets = {key: _FakeEntry("") for key in rp.MASS_DELETE_VARIABLES}
            app._ret_mass_delete_widgets["snapshot_has"] = _FakeEntry("")
            app._ret_mass_delete_widgets["releaseholds"] = MagicMock()
            app._ret_mass_delete_widgets["releaseholds"].get_active.return_value = 0
            app._ret_mass_delete_original = rp.MASS_DELETE_DEFAULTS.copy()
            app._ret_ignore_retention_check = MagicMock()
            app._ret_ignore_retention_check.get_active.return_value = False

            self.assertFalse(rp._is_dirty(app))
            app._ret_mass_delete_widgets["snapshot_has"].set_text("weekly")
            self.assertTrue(rp._is_dirty(app))

    def test_save_persists_mass_delete_config(self):
        with temp_config_dir():
            rp = self._fresh_module()
            config = {"retention": {"default": []}}
            app = MagicMock()
            app.ctx = AppContext(
                config=config,
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_label_entry = _FakeEntry("dailybackup")
            app._ret_original_prune_label = "dailybackup"
            app._ret_store = _FakeStore([])
            app._ret_original = {"default": []}
            app._ret_pool = "default"
            app._ret_pending = {}
            app._ret_mass_delete_widgets = {key: _FakeEntry("") for key in rp.MASS_DELETE_VARIABLES}
            app._ret_mass_delete_widgets["snapshot_has"] = _FakeEntry("old")
            app._ret_mass_delete_widgets["releaseholds"] = MagicMock()
            app._ret_mass_delete_widgets["releaseholds"].get_active.return_value = 1
            app._ret_mass_delete_original = rp.MASS_DELETE_DEFAULTS.copy()
            app._ret_ignore_retention_check = MagicMock()
            app._ret_ignore_retention_check.get_active.return_value = False

            app._ret_mass_delete_widgets["snapshot_has"].set_text("weekly")
            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_save(None, app, app.ctx)

            self.assertEqual(config["retention_mass_delete"]["snapshot_has"], "weekly")
            self.assertEqual(config["retention_mass_delete"]["releaseholds"], "N")
            self.assertFalse(rp._is_dirty(app))

    def test_save_persists_releaseholds_in_respect_mode(self):
        with temp_config_dir():
            rp = self._fresh_module()
            config = {"retention": {"default": []}}
            app = MagicMock()
            app.ctx = AppContext(
                config=config,
                script_dir="",
                parent_dir="",
                version="dev",
            )
            app._ret_prune_label_entry = _FakeEntry("dailybackup")
            app._ret_original_prune_label = "dailybackup"
            app._ret_store = _FakeStore([])
            app._ret_original = {"default": []}
            app._ret_pool = "default"
            app._ret_pending = {}
            app._ret_mass_delete_widgets = {key: _FakeEntry("") for key in rp.MASS_DELETE_VARIABLES}
            app._ret_mass_delete_widgets["snapshot_has"] = _FakeEntry("")
            rh = MagicMock()
            rh.get_active.return_value = 0
            app._ret_mass_delete_widgets["releaseholds"] = rh
            app._ret_mass_delete_original = rp.MASS_DELETE_DEFAULTS.copy()
            app._ret_mass_delete_original["releaseholds"] = "N"
            app._ret_ignore_retention_check = MagicMock()
            app._ret_ignore_retention_check.get_active.return_value = False

            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_save(None, app, app.ctx)

            self.assertEqual(config["retention_mass_delete"]["releaseholds"], "Y")
            self.assertFalse(rp._is_dirty(app))

    def _mass_delete_dirty_app(self, rp, ignore=False, releaseholds="N"):
        app = MagicMock()
        app._ret_prune_label_entry = _FakeEntry("dailybackup")
        app._ret_original_prune_label = "dailybackup"
        app._ret_verb_check = None
        app._ret_original_verb = None
        app._ret_store = _FakeStore([])
        app._ret_original = {"default": []}
        app._ret_pool = "default"
        app._ret_pending = {}
        app._ret_mass_delete_widgets = {key: _FakeEntry("") for key in rp.MASS_DELETE_VARIABLES}
        app._ret_mass_delete_widgets["snapshot_has"] = _FakeEntry("")
        rh = MagicMock()
        rh.get_active.return_value = 0 if releaseholds == "Y" else 1
        app._ret_mass_delete_widgets["releaseholds"] = rh
        app._ret_mass_delete_original = rp.MASS_DELETE_DEFAULTS.copy()
        app._ret_mass_delete_original["releaseholds"] = releaseholds
        app._ret_mass_delete_original["ignore_retention_policies"] = ignore
        app._ret_ignore_retention_check = MagicMock()
        app._ret_ignore_retention_check.get_active.return_value = ignore
        return app

    def test_respect_mode_tracks_releaseholds_for_dirty(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._mass_delete_dirty_app(rp, ignore=False, releaseholds="N")
            self.assertFalse(rp._is_dirty(app))
            app._ret_mass_delete_widgets["releaseholds"].get_active.return_value = 0
            self.assertTrue(rp._is_dirty(app))

    def test_ignore_mode_releaseholds_tracked_for_dirty(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = self._mass_delete_dirty_app(rp, ignore=True, releaseholds="N")
            self.assertFalse(rp._is_dirty(app))
            app._ret_mass_delete_widgets["releaseholds"].get_active.return_value = 0
            self.assertTrue(rp._is_dirty(app))

    def test_releaseholds_sensitive_when_not_ignoring(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = self._make_app(rp, {"retention": {"default": []}})

            with (
                patch.object(rp, "import_legacy_retention", return_value=False),
                patch.object(
                    rp.add_var_row.__globals__["Gtk"],
                    "ComboBoxText",
                    side_effect=lambda *_a, **_kw: MagicMock(),
                ),
            ):
                rp.create_retention_page(app, app.ctx)

            rh_widget = app._ret_mass_delete_widgets["releaseholds"]
            ao_widget = app._ret_mass_delete_widgets["allow_offline_counterpart"]
            app._ret_ignore_retention_check.set_active.assert_called_with(False)
            rh_widget.set_sensitive.assert_called_with(True)
            ao_widget.set_sensitive.assert_called_with(False)

    def test_filters_desensitized_when_not_ignoring(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = self._make_app(rp, {"retention": {"default": []}})

            with patch.object(rp, "import_legacy_retention", return_value=False):
                rp.create_retention_page(app, app.ctx)

            for key in rp.MASS_DELETE_VARIABLES + ["snapshot_has"]:
                app._ret_mass_delete_widgets[key].set_sensitive.assert_called_with(False)

    def test_filters_sensitive_when_ignoring(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = self._make_app(
                rp,
                {
                    "retention": {"default": []},
                    "retention_mass_delete": {
                        "ignore_retention_policies": True,
                    },
                },
            )

            with patch.object(rp, "import_legacy_retention", return_value=False):
                rp.create_retention_page(app, app.ctx)

            for key in rp.MASS_DELETE_VARIABLES + ["snapshot_has"]:
                app._ret_mass_delete_widgets[key].set_sensitive.assert_called_with(True)

    def test_releaseholds_enabled_when_ignoring(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = self._make_app(
                rp,
                {
                    "retention": {"default": []},
                    "retention_mass_delete": {
                        "ignore_retention_policies": True,
                    },
                },
            )

            with (
                patch.object(rp, "import_legacy_retention", return_value=False),
                patch.object(
                    rp.add_var_row.__globals__["Gtk"],
                    "ComboBoxText",
                    side_effect=lambda *_a, **_kw: MagicMock(),
                ),
            ):
                rp.create_retention_page(app, app.ctx)

            rh_widget = app._ret_mass_delete_widgets["releaseholds"]
            ao_widget = app._ret_mass_delete_widgets["allow_offline_counterpart"]
            app._ret_ignore_retention_check.set_active.assert_called_with(True)
            rh_widget.set_sensitive.assert_called_with(True)
            rh_widget.set_active.assert_called_with(0)
            ao_widget.set_sensitive.assert_called_with(True)
            ao_widget.set_active.assert_called_with(1)

    def test_respect_mode_preserves_releaseholds(self):
        """If ignore is unchecked, releaseholds keeps its saved value."""
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = self._make_app(
                rp,
                {
                    "retention": {"default": []},
                    "retention_mass_delete": {
                        "releaseholds": "Y",
                        "ignore_retention_policies": False,
                    },
                },
            )

            with (
                patch.object(rp, "import_legacy_retention", return_value=False),
                patch.object(
                    rp.add_var_row.__globals__["Gtk"],
                    "ComboBoxText",
                    side_effect=lambda *_a, **_kw: MagicMock(),
                ),
            ):
                rp.create_retention_page(app, app.ctx)

            rh_widget = app._ret_mass_delete_widgets["releaseholds"]
            ao_widget = app._ret_mass_delete_widgets["allow_offline_counterpart"]
            rh_widget.set_sensitive.assert_called_with(True)
            rh_widget.set_active.assert_called_with(0)
            ao_widget.set_sensitive.assert_called_with(False)
            ao_widget.set_active.assert_called_with(1)

    def test_allow_offline_counterpart_dirty_save_and_revert(self):
        """allow_offline_counterpart participates in dirty detection, save, and revert."""
        with temp_config_dir():
            rp = self._fresh_module()
            config = {"retention": {"default": []}}
            app = self._mass_delete_dirty_app(rp, ignore=True, releaseholds="Y")
            app.ctx = AppContext(
                config=config,
                script_dir="",
                parent_dir="",
                version="dev",
            )
            ao = MagicMock()
            ao.get_active.return_value = 1  # N
            app._ret_mass_delete_widgets["allow_offline_counterpart"] = ao
            app._ret_mass_delete_original["allow_offline_counterpart"] = "N"
            self.assertFalse(rp._is_dirty(app))

            ao.get_active.return_value = 0  # Y
            self.assertTrue(rp._is_dirty(app))

            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_save(None, app, app.ctx)
            self.assertEqual(config["retention_mass_delete"]["allow_offline_counterpart"], "Y")
            self.assertFalse(rp._is_dirty(app))

            ao.get_active.return_value = 1  # N (unsaved edit)
            self.assertTrue(rp._is_dirty(app))
            # The revert path re-syncs sensitivity on every widget, so the
            # entry stand-ins used for the plain rows need the call.
            for widget in app._ret_mass_delete_widgets.values():
                widget.set_sensitive = MagicMock()
            with patch.object(rp, "_update_ret_status"):
                rp._on_ret_revert(None, app, app.ctx)
            ao.set_active.assert_called_with(0)


class TestRetentionPageLayout(unittest.TestCase):
    """Verify the Retention page can shrink vertically."""

    def _fresh_module(self):
        _clear_cached_modules("retention_page")
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def test_page_is_wrapped_in_scrolled_window(self):
        """The returned page must be a ScrolledWindow so the window can shrink."""
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            sentinels = [MagicMock() for _ in range(3)]
            call_count = [0]

            def _make_scrolled():
                sentinel = sentinels[call_count[0]]
                call_count[0] += 1
                return sentinel

            app = MagicMock()
            app.ctx = AppContext(
                config={"retention": {"default": []}},
                script_dir="",
                parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                version="dev",
            )

            with (
                patch.object(rp, "import_legacy_retention", return_value=False),
                patch.object(rp.Gtk, "ScrolledWindow", side_effect=_make_scrolled),
            ):
                page = rp.create_retention_page(app, app.ctx)

            self.assertIs(page, sentinels[0])
            # The page viewport sizes its content by NATURAL height so the
            # policy tables' capped windows are never crushed at short
            # window heights.
            sentinels[0].get_child.return_value.set_vscroll_policy.assert_called_once_with(
                rp.Gtk.ScrollablePolicy.NATURAL
            )


class TestRetentionVerbCheckbox(unittest.TestCase):
    """Verbose retention decisions toggle."""

    def _fresh_module(self):
        _clear_cached_modules(
            "retention_page",
            "retention_actions",
            "action_dispatch",
            "zfsutilities_gui",
        )
        with mock_gtk(fresh=True):
            import retention_page as rp

            return rp

    def test_checkbox_created_and_loaded_from_config(self):
        with temp_config_dir():
            rp = self._fresh_module()
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()
            app = MagicMock()
            app.ctx = AppContext(
                config={
                    "retention": {"default": []},
                    "retention_verb_messages": True,
                },
                script_dir="",
                parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                version="dev",
            )

            with (
                patch.object(rp, "import_legacy_retention", return_value=False),
                patch.object(rp, "get_retention_verb_messages", return_value=True) as mock_verb,
            ):
                rp.create_retention_page(app, app.ctx)

            self.assertIsNotNone(app._ret_verb_check)
            mock_verb.assert_called_once_with(app.ctx.config)

    def test_checkbox_dirty_detection(self):
        with temp_config_dir():
            rp = self._fresh_module()
            app = MagicMock()
            app._ret_prune_label_entry = _FakeEntry("dailybackup")
            app._ret_original_prune_label = "dailybackup"
            app._ret_verb_check = MagicMock()
            app._ret_verb_check.get_active.return_value = False
            app._ret_original_verb = False
            app._ret_store = _FakeStore(
                [
                    ["d", "Daily", 3, 0],
                ]
            )
            app._ret_original = {
                "default": [
                    {"name": "d", "retain": 3, "minage": 0},
                ]
            }
            app._ret_pool = "default"
            app._ret_status_label = _FakeLabel()
            app._ret_save_button = None
            app._ret_add_profile_btn = None
            app._ret_pending = {}
            app._ret_mass_delete_widgets = {key: _FakeEntry("") for key in rp.MASS_DELETE_VARIABLES}
            app._ret_mass_delete_widgets["snapshot_has"] = _FakeEntry("")
            app._ret_mass_delete_widgets["releaseholds"] = MagicMock()
            app._ret_mass_delete_widgets["releaseholds"].get_active.return_value = 0
            app._ret_mass_delete_original = rp.MASS_DELETE_DEFAULTS.copy()
            app._ret_ignore_retention_check = MagicMock()
            app._ret_ignore_retention_check.get_active.return_value = False

            self.assertFalse(rp._is_dirty(app))
            app._ret_verb_check.get_active.return_value = True
            self.assertTrue(rp._is_dirty(app))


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


class _AppNamespace:
    """Real attribute bag so page-assigned callbacks are retrievable."""

    _ui_state = MagicMock()

    def __init__(self, config):
        self.ctx = MagicMock()
        self.ctx.config = config
        self.config = config


class TestRetentionAdvancedLabel(unittest.TestCase):
    """The Advanced Prune Options label turns orange on non-default values."""

    def _create_page(self):
        _clear_cached_modules(
            "retention_page",
            "retention_actions",
            "action_dispatch",
            "zfsutilities_gui",
        )
        with temp_config_dir(), mock_gtk(fresh=True):
            import retention_page as rp

            # Avoid filesystem / subprocess side effects during page creation
            rp._imported_pool_rows = MagicMock(return_value=[])
            rp._load_pool_into_store = MagicMock()

            expanders = []
            rp.Gtk.Expander.side_effect = lambda *a, **k: (
                expanders.append(MagicMock()) or expanders[-1]
            )

            app = _AppNamespace({"retention": {"default": []}})
            app.ctx = AppContext(
                config=app.config,
                script_dir="",
                parent_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                version="dev",
            )

            with patch.object(rp, "import_legacy_retention", return_value=False):
                rp.create_retention_page(app, app.ctx)
            return rp, app, expanders[0]

    def _install_default_widgets(self, rp, app):
        """Replace the mass-delete widgets with fakes holding default values."""
        defaults = rp.MASS_DELETE_DEFAULTS
        widgets = {}
        for key in list(app._ret_mass_delete_widgets):
            if key == "releaseholds":
                combo = _StatefulComboBoxText()
                combo.append_text("Y")
                combo.append_text("N")
                combo.set_active(0 if defaults.get(key) == "Y" else 1)
                widgets[key] = combo
            else:
                widgets[key] = _FakeEntry(defaults.get(key, ""))
        app._ret_mass_delete_widgets = widgets
        app._ret_ignore_retention_check = _FakeCheckButton()
        return app

    def _label_markup(self, expander):
        return expander.get_label_widget.return_value.set_markup.call_args[0][0]

    def test_changed_signals_connected_to_updater(self):
        rp, app, _expander = self._create_page()
        original_widgets = dict(app._ret_mass_delete_widgets)
        self._install_default_widgets(rp, app)
        for widget in original_widgets.values():
            _assert_changed_connected(self, widget, app._ret_update_advanced_label)

    def test_default_values_give_plain_label(self):
        rp, app, expander = self._create_page()
        self._install_default_widgets(rp, app)
        app._ret_update_advanced_label()
        self.assertEqual(self._label_markup(expander), "<b>Advanced Prune Options</b>")

    def test_non_default_var_turns_label_orange(self):
        rp, app, expander = self._create_page()
        self._install_default_widgets(rp, app)
        app._ret_mass_delete_widgets["includes"].set_text("vm-")
        app._ret_update_advanced_label()
        self.assertIn('foreground="orange"', self._label_markup(expander))

    def test_reverting_var_restores_plain_label(self):
        rp, app, expander = self._create_page()
        self._install_default_widgets(rp, app)
        widget = app._ret_mass_delete_widgets["excludes"]
        widget.set_text("tmp")
        app._ret_update_advanced_label()
        widget.set_text("")
        app._ret_update_advanced_label()
        self.assertEqual(self._label_markup(expander), "<b>Advanced Prune Options</b>")

    def test_ignore_retention_policies_turns_label_orange(self):
        rp, app, expander = self._create_page()
        self._install_default_widgets(rp, app)
        app._ret_ignore_retention_check.set_active(True)
        app._ret_update_advanced_label()
        self.assertIn('foreground="orange"', self._label_markup(expander))

    def test_non_default_var_value_turns_orange(self):
        rp, app, _expander = self._create_page()
        self._install_default_widgets(rp, app)
        app._ret_mass_delete_widgets["includes"].set_text("vm-")
        app._ret_update_advanced_label()
        context = app._ret_mass_delete_widgets["includes"].get_style_context()
        self.assertIn("zfsu-nondefault", context.classes)
        other = app._ret_mass_delete_widgets["excludes"].get_style_context()
        self.assertNotIn("zfsu-nondefault", other.classes)

    def test_reverting_var_value_removes_orange(self):
        rp, app, _expander = self._create_page()
        self._install_default_widgets(rp, app)
        widget = app._ret_mass_delete_widgets["includes"]
        widget.set_text("vm-")
        app._ret_update_advanced_label()
        widget.set_text("")
        app._ret_update_advanced_label()
        self.assertNotIn("zfsu-nondefault", widget.get_style_context().classes)

    def test_ignore_retention_value_turns_orange(self):
        rp, app, _expander = self._create_page()
        self._install_default_widgets(rp, app)
        app._ret_ignore_retention_check.set_active(True)
        app._ret_update_advanced_label()
        self.assertIn(
            "zfsu-nondefault", app._ret_ignore_retention_check.get_style_context().classes
        )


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

    def get_style_context(self):
        return _recording_style_context(self)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: None


class _FakeCheckButton:
    """CheckButton stand-in that records its active state."""

    def __init__(self, active=False):
        self._active = active

    def set_active(self, active):
        self._active = active

    def get_active(self):
        return self._active

    def get_style_context(self):
        return _recording_style_context(self)


if __name__ == "__main__":
    unittest.main()
