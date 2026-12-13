"""Tests for the Backup tab UI.

Every GUI context below uses ``mock_gtk(fresh=True)``: these tests import
``backup_page`` (and with it the whole GUI layer) inside the mock, and a
GUI module that an earlier file in the SAME pytest process imported under
the real gi must not stay bound to its real bindings — constructing a real
widget while ``sys.modules["gi.repository.Gtk"]`` is a mock leaves pygi's
C marshalling with a swallowed TypeError that then breaks every later
real-gi call in the process (the 2026-10-26 cross-file pytest pollution).
"""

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

from app_context import AppContext
from test_support import mock_gtk, temp_config_dir


class _NoOpDirtyTracker:
    def __init__(self, *args, **kwargs):
        pass

    def check(self, *args, **kwargs):
        pass


class _FakeListStore:
    """Minimal ListStore stand-in supporting append/clear/iteration."""

    def __init__(self):
        self._rows = []

    def clear(self):
        self._rows.clear()

    def append(self, row):
        self._rows.append(list(row))

    def __iter__(self):
        return iter(self._rows)


class _FakeStyleContext:
    """Records style classes added to / removed from a widget."""

    def __init__(self):
        self.classes = set()

    def add_class(self, name):
        self.classes.add(name)

    def remove_class(self, name):
        self.classes.discard(name)


class _FakeWidgetBase:
    """Minimal widget stand-in for the backup page unit tests."""

    def __init__(self, *args, **kwargs):
        pass

    def set_hexpand(self, *args):
        pass

    def set_halign(self, *args):
        pass

    def set_width_chars(self, *args):
        pass

    def set_tooltip_text(self, text):
        """Record tooltips so var-row tests can assert them."""
        self.tooltip = text

    def set_placeholder_text(self, *args):
        pass

    def connect(self, signal, callback, *args):
        self._callbacks = getattr(self, "_callbacks", {})
        self._callbacks[signal] = callback

    def get_style_context(self):
        context = getattr(self, "_style_context", None)
        if context is None:
            context = _FakeStyleContext()
            self._style_context = context
        return context


class _FakeEntry(_FakeWidgetBase):
    """Entry-like fake that records its text value."""

    def __init__(self, *args, **kwargs):
        self._text = ""

    def set_text(self, text):
        self._text = text

    def get_text(self):
        return self._text


class _FakeLabel(_FakeWidgetBase):
    """Label-like fake that records markup, text, and tooltip."""

    def __init__(self, label=None):
        self.label = label
        self.markup = None

    def set_markup(self, markup):
        self.markup = markup

    def show_all(self):
        pass

    def set_text(self, text):
        self.label = text

    def get_text(self):
        return self.label


class _FakeCheckButton(_FakeWidgetBase):
    """CheckButton-like fake that records its label and active state."""

    def __init__(self, label=None):
        self.label = label
        self._active = False

    def set_active(self, active):
        self._active = active

    def get_active(self):
        return self._active


class _FakeApp:
    config: ClassVar[dict] = {}
    _ui_state = MagicMock()
    _save_config_button = MagicMock()
    ctx = AppContext(
        config=config,
        script_dir="",
        parent_dir="",
        version="dev",
    )

    def log_message(self, *args):
        pass


def _backup_app():
    """Return an app mock with the widgets required by backup config helpers."""
    app = _FakeApp()
    app.backup_var_widgets = {}
    app.backup_pull_store = MagicMock()
    app.backup_sr_store = MagicMock()
    app.backup_post_snapfile = _FakeCheckButton()
    app.backup_post_retention = _FakeCheckButton()
    app.backup_pre_script_enabled = _FakeCheckButton()
    app.backup_pre_script_text = _FakeEntry()
    app.backup_post_script_enabled = _FakeCheckButton()
    app.backup_post_script_text = _FakeEntry()
    app.backup_zfs_keys_path = _FakeEntry()
    app.backup_zfs_keys_dest = _FakeEntry()
    app.backup_pull_steps_active = _FakeCheckButton()
    app.backup_pause_scrubs = _FakeCheckButton()
    return app


class TestBackupPageLabels(unittest.TestCase):
    """Verify user-visible labels on the Backup tab."""

    def test_post_step_labels_use_clear_language(self):
        with temp_config_dir(), mock_gtk(fresh=True):
            import backup_page
            import gui_helpers

            # Provide concrete widget classes so isinstance() checks pass.
            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            backup_page.DirtyTracker = _NoOpDirtyTracker

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)

            self.assertEqual(
                app.backup_post_snapfile.label,
                "Clear snapshot name memory",
            )
            self.assertEqual(
                app.backup_post_retention.label,
                "Prune snapshots",
            )
            self.assertEqual(
                app.backup_pull_steps_active.label,
                "Active",
            )


class TestBackupPageScriptLabels(unittest.TestCase):
    """Verify pre/post backup labels use 'command' instead of 'script'."""

    def test_pre_backup_label_says_command(self):
        with temp_config_dir(), mock_gtk(fresh=True):
            import backup_page
            import gui_helpers

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            backup_page.DirtyTracker = _NoOpDirtyTracker

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)

            self.assertEqual(
                app.backup_pre_script_enabled.label,
                "Run pre-backup command",
            )

    def test_post_backup_label_says_command(self):
        with temp_config_dir(), mock_gtk(fresh=True):
            import backup_page
            import gui_helpers

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            backup_page.DirtyTracker = _NoOpDirtyTracker

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)

            self.assertEqual(
                app.backup_post_script_enabled.label,
                "Run post-backup command",
            )


class TestBackupVariables(unittest.TestCase):
    """Backup tab exposes the releaseholds_tags setting."""

    def test_autoproceed_is_a_y_n_advanced_variable_defaulting_to_y(self):
        with mock_gtk(fresh=True):
            import backup_page

            self.assertIn("autoproceed", backup_page.ADVANCED_VARIABLES)
            self.assertIn("autoproceed", backup_page.YN_VARIABLES)
            self.assertEqual(backup_page.BACKUP_DEFAULTS["variables"]["autoproceed"], "Y")

    def test_releaseholds_tags_in_advanced_variables(self):
        with mock_gtk(fresh=True):
            import backup_page

            self.assertIn("releaseholds_tags", backup_page.ADVANCED_VARIABLES)
            self.assertIn("releaseholds_tags", backup_page._BACKUP_TOPIC_MAP)
            self.assertEqual(
                backup_page._BACKUP_TOPIC_MAP["releaseholds_tags"],
                "backup_releaseholds_tags",
            )


class TestBackupVarTooltips(unittest.TestCase):
    """Every Backup variable row's input widget carries a tooltip."""

    def test_dict_covers_every_variable(self):
        with mock_gtk(fresh=True):
            import backup_page

            expected = set(backup_page.DATASET_VARIABLES) | set(backup_page.ADVANCED_VARIABLES)
            self.assertEqual(set(backup_page._BACKUP_VAR_TOOLTIPS), expected)
            for key, tooltip in backup_page._BACKUP_VAR_TOOLTIPS.items():
                self.assertTrue(tooltip.strip(), f"{key} tooltip is empty")

    def test_entry_widget_receives_dict_tooltip(self):
        with temp_config_dir(), mock_gtk(fresh=True):
            import backup_page
            import gui_helpers

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            backup_page.DirtyTracker = _NoOpDirtyTracker

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)

            widget = app.backup_var_widgets["label"]
            self.assertEqual(
                getattr(widget, "tooltip", None),
                backup_page._BACKUP_VAR_TOOLTIPS["label"],
            )

    def test_prune_filter_tooltip_still_overrides(self):
        """The richer post-hoc prune-filter tooltip keeps winning."""
        with temp_config_dir(), mock_gtk(fresh=True):
            import backup_page
            import gui_helpers

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            backup_page.DirtyTracker = _NoOpDirtyTracker

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)

            widget = app.backup_var_widgets["includes"]
            self.assertIn("post-backup prune step", getattr(widget, "tooltip", ""))


class TestBackupStaticTooltips(unittest.TestCase):
    """Static tooltips on the Backup page's non-var-row widgets and tables."""

    def _build_page(self):
        with temp_config_dir(), mock_gtk(fresh=True):
            import backup_page
            import gui_helpers

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            backup_page.Gtk.Label = _FakeLabel
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            backup_page.DirtyTracker = _NoOpDirtyTracker

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)
        return app

    def test_script_snapshot_keys_and_check_widgets_carry_tooltips(self):
        app = self._build_page()

        widgets = {
            "pre command check": app.backup_pre_script_enabled,
            "pre command entry": app.backup_pre_script_text,
            "pull steps active": app.backup_pull_steps_active,
            "nextsnap entry": app.backup_nextsnap_entry,
            "zfs keys path": app.backup_zfs_keys_path,
            "zfs keys dest": app.backup_zfs_keys_dest,
            "pause scrubs": app.backup_pause_scrubs,
            "clear snapshot memory": app.backup_post_snapfile,
            "post prune": app.backup_post_retention,
            "post command check": app.backup_post_script_enabled,
            "post command entry": app.backup_post_script_text,
        }
        for name, widget in widgets.items():
            tooltip = getattr(widget, "tooltip", None)
            self.assertTrue(tooltip and tooltip.strip(), f"{name} widget lacks a tooltip")

        self.assertIn("before all backup steps", app.backup_pre_script_text.tooltip)
        self.assertIn("Snapshot name", app.backup_nextsnap_entry.tooltip)
        self.assertIn("forget the remembered nextsnap", app.backup_post_snapfile.tooltip)
        self.assertIn("retention policies", app.backup_post_retention.tooltip)

    def test_generate_button_and_advanced_expander_carry_tooltips(self):
        buttons = []

        class _RecordingButton:
            def __init__(self, *args, **kwargs):
                self.label = kwargs.get("label") or (args[0] if args else None)
                self.tooltip = None
                buttons.append(self)

            def connect(self, *_args, **_kwargs):
                pass

            def set_tooltip_text(self, text):
                self.tooltip = text

        with temp_config_dir(), mock_gtk(fresh=True) as gtk_mock:
            import backup_page
            import gui_helpers

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            backup_page.Gtk.Button = _RecordingButton
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            backup_page.DirtyTracker = _NoOpDirtyTracker

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)

            expander_tips = gtk_mock.Expander.return_value.set_tooltip_text.call_args_list

        generate = [b for b in buttons if b.label == "Generate"]
        self.assertEqual(len(generate), 1, "expected exactly one Generate button")
        self.assertTrue(generate[0].tooltip and generate[0].tooltip.strip())
        self.assertIn("snapshot name", generate[0].tooltip)

        self.assertEqual(len(expander_tips), 1, "Advanced expander tooltip missing")
        self.assertTrue(expander_tips[0].args[0].strip())

    def test_editable_list_views_pass_header_tooltips(self):
        created = []

        class _RecordingELV:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.view = MagicMock()
                created.append(self)

            def get_store(self):
                return MagicMock()

            def get_widget(self):
                return MagicMock()

            def set_data(self, _rows):
                pass

            def set_on_changed(self, _cb):
                pass

        with temp_config_dir(), mock_gtk(fresh=True):
            import backup_page
            import gui_helpers

            backup_page.EditableListView = _RecordingELV
            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            backup_page.DirtyTracker = _NoOpDirtyTracker

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)

        self.assertEqual(len(created), 2, "expected pull and send/receive tables")
        for elv in created:
            tips = elv.kwargs.get("header_tooltips")
            self.assertTrue(tips, "EditableListView built without header_tooltips")
            self.assertEqual(
                len(tips), len(elv.kwargs["columns"]), "header_tooltips/columns mismatch"
            )
            for tip in tips:
                self.assertTrue(tip and tip.strip())

    def test_zfs_keys_labels_carry_entry_tooltips(self):
        """The ZFS keys labels explain the fields, not the expander.

        A label without its own tooltip falls through to the Advanced
        expander's generic tooltip, which does not describe the field.
        """
        app = self._build_page()

        for label, entry, hint in (
            (app.backup_zfs_keys_source_lbl, app.backup_zfs_keys_path, "key files"),
            (app.backup_zfs_keys_dest_lbl, app.backup_zfs_keys_dest, "encrypted"),
        ):
            self.assertTrue(isinstance(label, _FakeLabel), "label fixture not applied")
            self.assertTrue(
                label.tooltip and label.tooltip.strip(),
                "ZFS keys label lacks a tooltip",
            )
            self.assertEqual(label.tooltip, entry.tooltip)
            self.assertIn(hint, label.tooltip)


class TestBackupPageNaturalSizing(unittest.TestCase):
    """The Backup page follows the natural table sizing convention."""

    def _build_page_with_elvs(self):
        created = []

        class _RecordingELV:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.view = MagicMock()
                self.widget = MagicMock()
                created.append(self)

            def get_store(self):
                return MagicMock()

            def get_widget(self):
                return self.widget

            def set_data(self, _rows):
                pass

            def set_on_changed(self, _cb):
                pass

        with temp_config_dir(), mock_gtk(fresh=True) as gtk_mock:
            import backup_page
            import gui_helpers

            backup_page.EditableListView = _RecordingELV
            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            backup_page.Gtk.Label = _FakeLabel
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            backup_page.DirtyTracker = _NoOpDirtyTracker

            app = _FakeApp()
            page = backup_page.create_backup_page(app, app.ctx)
        return page, created, gtk_mock

    def test_page_viewport_uses_natural_vscroll_policy(self):
        """The page viewport sizes the page by its natural height.

        With the default MINIMUM policy a window shorter than the page
        clamps the page box and crushes the step tables.
        """
        page, _created, gtk_mock = self._build_page_with_elvs()

        page.get_child().set_vscroll_policy.assert_called_once_with(
            gtk_mock.ScrollablePolicy.NATURAL
        )

    def test_step_tables_pack_non_expanding(self):
        """Step tables hold their natural row height instead of stretching.

        All Gtk.Box instances share the mock's return value, so every
        pack_start call in the page is recorded on one list; each step
        table widget must be packed non-expanding.
        """
        _page, created, gtk_mock = self._build_page_with_elvs()

        self.assertEqual(len(created), 2, "expected pull and send/receive tables")
        packs = gtk_mock.Box.return_value.pack_start.call_args_list
        for elv in created:
            self.assertIn(
                (elv.widget, False, False, 0),
                [c.args for c in packs],
                "step table packed expanding",
            )


class TestBackupConfigHelpers(unittest.TestCase):
    """Tests for load_backup_config and collect_backup_config."""

    def test_load_backup_config_sets_pull_steps_active(self):
        with mock_gtk(fresh=True):
            import backup_page

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton

            app = _backup_app()
            backup_page.load_backup_config(app, {"pull_steps_active": False})
            self.assertFalse(app.backup_pull_steps_active.get_active())

    def test_load_backup_config_defaults_pull_steps_active_to_true(self):
        with mock_gtk(fresh=True):
            import backup_page

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton

            app = _backup_app()
            backup_page.load_backup_config(app, {})
            self.assertTrue(app.backup_pull_steps_active.get_active())

    def test_collect_backup_config_includes_pull_steps_active(self):
        with mock_gtk(fresh=True):
            import backup_page

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton

            app = _backup_app()
            app.backup_pull_steps_active.set_active(False)
            config = backup_page.collect_backup_config(app)
            self.assertFalse(config["pull_steps_active"])

    def test_collect_backup_config_includes_pause_scrubs(self):
        with mock_gtk(fresh=True):
            import backup_page

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton

            app = _backup_app()
            app.backup_pause_scrubs.set_active(True)
            config = backup_page.collect_backup_config(app)
            self.assertTrue(config["pause_scrubs"])

    def test_load_backup_config_sets_pause_scrubs(self):
        with mock_gtk(fresh=True):
            import backup_page

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton

            app = _backup_app()
            backup_page.load_backup_config(app, {"pause_scrubs": True})
            self.assertTrue(app.backup_pause_scrubs.get_active())

    def test_load_backup_config_defaults_pause_scrubs_to_false(self):
        with mock_gtk(fresh=True):
            import backup_page

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton

            app = _backup_app()
            backup_page.load_backup_config(app, {})
            self.assertFalse(app.backup_pause_scrubs.get_active())

    def test_load_backup_config_populates_pull_step_excludes(self):
        with mock_gtk(fresh=True):
            import backup_page

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton

            app = _backup_app()
            app.backup_pull_store = _FakeListStore()
            backup_page.load_backup_config(
                app,
                {
                    "pull_steps": [
                        {
                            "active": True,
                            "source": "host:/src",
                            "dest": "/dst",
                            "excludes": ["*.tmp", "cache/"],
                        },
                    ],
                },
            )
            rows = list(app.backup_pull_store)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][3], "'*.tmp' cache/")

    def test_collect_backup_config_round_trips_pull_step_excludes(self):
        with mock_gtk(fresh=True):
            import backup_page

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton

            app = _backup_app()
            app.backup_pull_store = _FakeListStore()
            app.backup_pull_store.append(
                [
                    True,
                    "host:/src",
                    "/dst",
                    "*.log temp/",
                ]
            )
            config = backup_page.collect_backup_config(app)
            self.assertEqual(
                config["pull_steps"],
                [
                    {
                        "active": True,
                        "source": "host:/src",
                        "dest": "/dst",
                        "excludes": ["*.log", "temp/"],
                    },
                ],
            )


class TestBackupPageFrames(unittest.TestCase):
    """Tests for Backup page layout helpers."""

    def test_frame_box_uses_header_widget_when_provided(self):
        with mock_gtk(fresh=True):
            import backup_page

            parent = MagicMock()
            header = MagicMock()
            frame = backup_page.Gtk.Frame.return_value
            backup_page._frame_box(parent, "Pull Steps", header_widget=header)
            self.assertIs(parent.pack_start.call_args_list[0][0][0], frame)
            frame.set_label_widget.assert_called_once()
            frame.set_label.assert_not_called()

    def test_frame_box_uses_plain_label_without_header_widget(self):
        with mock_gtk(fresh=True):
            import backup_page

            parent = MagicMock()
            frame = backup_page.Gtk.Frame.return_value
            backup_page._frame_box(parent, "Send/Receive")
            self.assertIs(parent.pack_start.call_args_list[0][0][0], frame)
            frame.set_label.assert_not_called()
            # The frame should have its label widget set (with a label)
            frame.set_label_widget.assert_called_once()
            self.assertIn("Label()", str(frame.set_label_widget.call_args))


class _FakeBackupApp:
    """Minimal app stand-in for dialog-loop tests."""

    _dry_run_active = False

    def clear_log_status(self):
        pass

    def update_action_buttons(self, *args):
        pass

    def __init__(self):
        # Managed-pool scope: the fixture pools are registered and imported
        # so run/save gates pass; the repository is a mock (no real zpool).
        fixture_pools = ("threeamigos", "fivebays", "NVME1", "tank")
        self.config = {
            "pools": [{"name": name, "offsite_candidate": False} for name in fixture_pools]
        }
        self.ctx = AppContext(config=self.config, script_dir="", parent_dir="", version="dev")
        self.ctx.zfs_repository = MagicMock()
        self.ctx.zfs_repository.list_pools.return_value = [
            SimpleNamespace(name=name, health="ONLINE") for name in fixture_pools
        ]
        self.backup_runner = MagicMock()
        self.backup_runner.running = False
        self.backup_runner._runner_log = MagicMock()
        self.offsite_runner = MagicMock()
        self.offsite_runner.running = False
        self.restore_runner = MagicMock()
        self.restore_runner.running = False
        self.backup_nextsnap_entry = _FakeEntry()
        self.backup_pre_script_enabled = _FakeCheckButton()
        self.backup_pre_script_text = _FakeEntry()
        self.backup_post_script_enabled = _FakeCheckButton()
        self.backup_post_script_text = _FakeEntry()
        self.backup_pull_steps_active = _FakeCheckButton()
        self.backup_pull_store = _FakeListStore()
        self.backup_sr_store = _FakeListStore()
        self.backup_post_snapfile = _FakeCheckButton()
        self.backup_post_retention = _FakeCheckButton()


class TestBackupRunDialog(unittest.TestCase):
    """Tests for on_backup_run() confirmation dialog loop."""

    def _patch_run(self, backup_page):
        return patch.multiple(
            backup_page,
            collect_backup_config=MagicMock(
                return_value={
                    "steps": [],
                    "variables": {},
                    "post_steps": {"remove_snapfile": False, "run_retention": False},
                }
            ),
            build_pre_backup_command=MagicMock(),
            build_rsync_command=MagicMock(),
            build_send_receive_command=MagicMock(),
            build_post_backup_command=MagicMock(),
            build_backup_prune_command=MagicMock(),
            prepare_rsync_destination=MagicMock(return_value=True),
            # Mocked for the same reason as the fence: the real resolver
            # reads the mount state and the enclosure inventory.
            resolve_rsync_rate=MagicMock(return_value=""),
            _do_generate_snap=MagicMock(),
        )

    def _ok_dialog(self, backup_page):
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

    def test_cancel_logs_cancellation_and_returns(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.CANCEL
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            with patch.object(backup_page, "log_msg") as mock_log:
                backup_page.on_backup_run(app, app.ctx)

        app.backup_runner.prepare_session_log.assert_not_called()
        mock_log.assert_called_once_with("INFO: Backup cancelled")

    def test_generate_reruns_snapshot_and_redisplays_dialog(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")

        def _generate_new_snap(_app):
            _app.backup_nextsnap_entry.set_text("@daily-2026-06-11T13:00-d")

        dialog_mock = MagicMock()
        dialog_mock.run.side_effect = [
            backup_page.Gtk.ResponseType.APPLY,
            backup_page.Gtk.ResponseType.OK,
        ]
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            backup_page._do_generate_snap.side_effect = _generate_new_snap
            backup_page.on_backup_run(app, app.ctx)

            backup_page._do_generate_snap.assert_called_once()
            self.assertEqual(dialog_mock.run.call_count, 2)
            app.backup_runner.prepare_session_log.assert_called_once()

    def test_ok_proceeds_without_regeneration(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            backup_page.on_backup_run(app, app.ctx)

            backup_page._do_generate_snap.assert_not_called()
            dialog_mock.run.assert_called_once()
            app.backup_runner.prepare_session_log.assert_called_once()

    def test_pull_step_excludes_passed_to_build_rsync_command(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_pull_steps_active.set_active(True)
        app.backup_pull_store.append(
            [
                True,
                "remote:/src",
                "/dst",
                "*.tmp cache/",
            ]
        )
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            backup_page.on_backup_run(app, app.ctx)

            backup_page.build_rsync_command.assert_called_once_with(
                "remote:/src", "/dst", excludes=["*.tmp", "cache/"], rate_limit=""
            )

    def test_pull_step_is_built_with_the_resolved_rate(self):
        """The resolver's answer (job limit, tightened by caps) reaches the command."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_pull_steps_active.set_active(True)
        app.backup_pull_store.append([True, "remote:/src", "/dst", ""])
        self._ok_dialog(backup_page)

        with self._patch_run(backup_page):
            backup_page.collect_backup_config.return_value["variables"] = {
                "transfer_rate_limit": "100M"
            }
            backup_page.resolve_rsync_rate.return_value = "60M"
            backup_page.on_backup_run(app, app.ctx)

            backup_page.resolve_rsync_rate.assert_called_once_with(
                "remote:/src", "/dst", "100M", app.ctx.zfs_repository
            )
            backup_page.build_rsync_command.assert_called_once_with(
                "remote:/src", "/dst", excludes=[], rate_limit="60M"
            )

    def test_invalid_rate_skips_rsync_step(self):
        """None from the resolver (it logged the WARN) builds no step."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_pull_steps_active.set_active(True)
        app.backup_pull_store.append([True, "remote:/src", "/dst", ""])
        self._ok_dialog(backup_page)

        with self._patch_run(backup_page):
            backup_page.resolve_rsync_rate.return_value = None
            backup_page.on_backup_run(app, app.ctx)

            backup_page.build_rsync_command.assert_not_called()

    def test_pull_source_spelling_the_root_user_is_built(self):
        """root@remote:/src is remote:/src: the page hands the typed source to the builder."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_pull_steps_active.set_active(True)
        app.backup_pull_store.append([True, "root@remote:/src", "/dst", ""])
        self._ok_dialog(backup_page)

        with self._patch_run(backup_page):
            backup_page.on_backup_run(app, app.ctx)

            backup_page.build_rsync_command.assert_called_once_with(
                "root@remote:/src", "/dst", excludes=[], rate_limit=""
            )

    def test_pull_source_naming_a_user_skips_rsync_step(self):
        """A source naming a user the step cannot connect as is refused before the fence."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_pull_steps_active.set_active(True)
        app.backup_pull_store.append([True, "alice@remote:/src", "/dst", ""])
        self._ok_dialog(backup_page)

        with self._patch_run(backup_page):
            with patch.object(backup_page, "log_msg") as mock_log:
                backup_page.on_backup_run(app, app.ctx)

            backup_page.build_rsync_command.assert_not_called()
            backup_page.prepare_rsync_destination.assert_not_called()
            backup_page.resolve_rsync_rate.assert_not_called()
            mock_log.assert_any_call(
                "WARN: Skipping alice@remote:/src -> /dst: the source 'alice@remote:/src' names "
                "the user 'alice'; this product connects as root — write it as remote:/src"
            )

    def test_zfs_keys_path_naming_a_user_skips_keys_step(self):
        """The keys copy is refused the same way, before the encrypted-destination gate."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        self._ok_dialog(backup_page)

        with self._patch_run(backup_page):
            collected = backup_page.collect_backup_config.return_value
            collected["zfs_keys_path"] = "alice@remote:/keys/src"
            collected["zfs_keys_dest"] = "/tank/keys"
            with (
                patch.object(backup_page, "is_dataset_encrypted", return_value=True) as gate,
                patch.object(backup_page, "log_msg") as mock_log,
            ):
                backup_page.on_backup_run(app, app.ctx)

            backup_page.build_rsync_command.assert_not_called()
            gate.assert_not_called()
            mock_log.assert_any_call(
                "WARN: Skipping ZFS keys alice@remote:/keys/src -> /tank/keys: the source "
                "'alice@remote:/keys/src' names the user 'alice'; this product connects as "
                "root — write it as remote:/keys/src"
            )

    def test_zfs_keys_copy_is_built_with_the_resolved_rate(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        self._ok_dialog(backup_page)

        with self._patch_run(backup_page):
            collected = backup_page.collect_backup_config.return_value
            collected["variables"] = {"transfer_rate_limit": "100M"}
            collected["zfs_keys_path"] = "/keys/src"
            collected["zfs_keys_dest"] = "/tank/keys"
            backup_page.resolve_rsync_rate.return_value = "60M"
            with patch.object(backup_page, "is_dataset_encrypted", return_value=True):
                backup_page.on_backup_run(app, app.ctx)

            backup_page.resolve_rsync_rate.assert_called_once_with(
                "/keys/src", "/tank/keys", "100M", app.ctx.zfs_repository
            )
            backup_page.build_rsync_command.assert_called_once_with(
                "/keys/src", "/tank/keys", rate_limit="60M"
            )

    def test_fenced_destination_skips_rsync_step(self):
        """A destination refused by the mount-chain fence builds no step."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_pull_steps_active.set_active(True)
        app.backup_pull_store.append(
            [
                True,
                "remote:/src",
                "/shadowed/dst",
                "",
            ]
        )
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with (
            self._patch_run(backup_page),
            patch.object(backup_page, "prepare_rsync_destination", return_value=False),
        ):
            backup_page.on_backup_run(app, app.ctx)

            backup_page.build_rsync_command.assert_not_called()

    def test_fenced_keys_destination_skips_keys_step(self):
        """A fenced keys destination builds no keys step (encrypted gate passed)."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            backup_page.collect_backup_config.return_value["zfs_keys_path"] = "/etc/zfs-keys/"
            backup_page.collect_backup_config.return_value["zfs_keys_dest"] = "/shadowed/keys"
            with (
                patch.object(backup_page, "prepare_rsync_destination", return_value=False),
                patch.object(backup_page, "is_dataset_encrypted", return_value=True),
            ):
                backup_page.on_backup_run(app, app.ctx)

            backup_page.build_rsync_command.assert_not_called()

    def test_prune_step_skipped_when_no_sr_steps_active(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.ctx.config = {
            "pools": [
                {"name": "z2", "offsite_candidate": False},
                {"name": "z1", "offsite_candidate": False},
            ]
        }
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            backup_page.collect_backup_config.return_value = {
                "variables": {"label": "dailybackup"},
                "post_steps": {"run_retention": True, "remove_snapfile": False},
            }
            with patch.object(backup_page, "log_msg") as mock_log:
                backup_page.on_backup_run(app, app.ctx)

        app.backup_runner.set_steps.assert_not_called()
        mock_log.assert_any_call(
            "INFO: No active send/receive steps; skipping prune step (no new snapshots to prune)."
        )

    def test_prune_step_skipped_even_with_dataset_selection_criteria(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.ctx.config = {
            "pools": [
                {"name": "z2", "offsite_candidate": False},
            ]
        }
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            backup_page.collect_backup_config.return_value = {
                "variables": {
                    "label": "dailybackup",
                    "includes": "proxmox",
                    "excludes": "vm-100 =z2/scratch",
                    "startwith": "=z2/a",
                    "endwith": "z",
                },
                "post_steps": {"run_retention": True, "remove_snapfile": False},
            }
            with patch.object(backup_page, "log_msg") as mock_log:
                backup_page.on_backup_run(app, app.ctx)

        app.backup_runner.set_steps.assert_not_called()
        mock_log.assert_any_call(
            "INFO: No active send/receive steps; skipping prune step (no new snapshots to prune)."
        )

    def test_retention_step_uses_backup_dataset_list_when_sr_steps_active(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_sr_store.append([True, "threeamigos/proxmox", "fivebays"])
        app.backup_sr_store.append([False, "tank/off", "fivebays/off"])
        app.backup_sr_store.append([True, "NVME1", "fivebays"])
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            backup_page.collect_backup_config.return_value = {
                "variables": {"label": "dailybackup", "excludes": "vm-100"},
                "post_steps": {"run_retention": True, "remove_snapfile": False},
            }
            backup_page.on_backup_run(app, app.ctx)

            backup_page.build_backup_prune_command.assert_called_once_with(
                app.ctx.parent_dir,
                "dailybackup",
                [("threeamigos/proxmox", "fivebays"), ("NVME1", "fivebays")],
                {"label": "dailybackup", "excludes": "vm-100"},
                dryrun=False,
                fatal=False,
            )

    def test_backup_runs_while_offsite_active(self):
        """Backup should no longer bail out just because offsite is running."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_sr_store.append([True, "threeamigos/proxmox", "fivebays"])
        app.offsite_runner.running = True
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            backup_page.collect_backup_config.return_value = {
                "variables": {},
                "post_steps": {"run_retention": True, "remove_snapfile": False},
            }
            with patch.object(backup_page, "log_msg") as mock_log:
                backup_page.on_backup_run(app, app.ctx)

        app.backup_runner.prepare_session_log.assert_called_once()
        app.backup_runner.set_steps.assert_called_once()
        app.backup_runner.start.assert_called_once()
        for call in mock_log.call_args_list:
            self.assertNotIn("offsite", call[0][0].lower())

    def test_backup_runs_while_restore_active(self):
        """Backup should no longer bail out just because restore is running."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_sr_store.append([True, "threeamigos/proxmox", "fivebays"])
        app.restore_runner.running = True
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with self._patch_run(backup_page):
            backup_page.collect_backup_config.return_value = {
                "variables": {},
                "post_steps": {"run_retention": True, "remove_snapfile": False},
            }
            with patch.object(backup_page, "log_msg") as mock_log:
                backup_page.on_backup_run(app, app.ctx)

        app.backup_runner.prepare_session_log.assert_called_once()
        app.backup_runner.set_steps.assert_called_once()
        app.backup_runner.start.assert_called_once()
        for call in mock_log.call_args_list:
            self.assertNotIn("restore", call[0][0].lower())


class TestManagedPoolScopeGates(unittest.TestCase):
    """Save/run refuse while send/receive endpoints name non-managed pools."""

    def _app_with_step(self, source, dest):
        app = _FakeBackupApp()
        app.backup_nextsnap_entry.set_text("@daily-2026-06-11T12:00-d")
        app.backup_sr_store.append([True, source, dest])
        return app

    def test_run_refuses_unregistered_pool(self):
        with mock_gtk(fresh=True):
            import backup_page
            import gui_helpers as gh

        app = self._app_with_step("bootpool/data", "fivebays")
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with (
            self._patch_collect(backup_page),
            patch.object(gh, "log_msg") as mock_log,
            patch.object(backup_page, "show_warning_dialog"),
        ):
            backup_page.on_backup_run(app, app.ctx)

        app.backup_runner.set_steps.assert_not_called()
        warning = " ".join(c[0][0] for c in mock_log.call_args_list)
        self.assertIn("bootpool", warning)
        self.assertIn("not registered", warning)

    def test_run_refuses_offline_pool(self):
        with mock_gtk(fresh=True):
            import backup_page
            import gui_helpers as gh

        app = self._app_with_step("tank/data", "fivebays")
        # tank is registered but not imported in the fixture's live list.
        app.ctx.zfs_repository.list_pools.return_value = [
            SimpleNamespace(name="fivebays", health="ONLINE")
        ]
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = backup_page.Gtk.ResponseType.OK
        backup_page.Gtk.MessageDialog.return_value = dialog_mock

        with (
            self._patch_collect(backup_page),
            patch.object(gh, "log_msg") as mock_log,
            patch.object(backup_page, "show_warning_dialog"),
        ):
            backup_page.on_backup_run(app, app.ctx)

        app.backup_runner.set_steps.assert_not_called()
        warning = " ".join(c[0][0] for c in mock_log.call_args_list)
        self.assertIn("tank", warning)
        self.assertIn("offline", warning)

    def test_save_refuses_unregistered_pool(self):
        with mock_gtk(fresh=True):
            import backup_page
            import gui_helpers as gh

        app = _FakeBackupApp()
        gate_log = MagicMock()
        with (
            patch.object(
                backup_page,
                "collect_backup_config",
                return_value={
                    "send_receive_steps": [
                        {"active": True, "source": "bootpool/data", "dest": "fivebays"}
                    ]
                },
            ),
            patch.dict(gh.refuse_non_managed_pool_endpoints.__globals__, {"log_msg": gate_log}),
            patch.object(backup_page, "save_backup_config") as mock_save,
        ):
            backup_page.on_backup_save(app, app.ctx)

        mock_save.assert_not_called()
        warning = " ".join(c[0][0] for c in gate_log.call_args_list)
        self.assertIn("bootpool", warning)
        self.assertIn("not registered", warning)

    def test_save_with_send_receive_steps_proceeds(self):
        """Collected steps are dicts — the save gate must read them as such."""
        with mock_gtk(fresh=True):
            import backup_page

        app = _FakeBackupApp()
        with (
            patch.object(
                backup_page,
                "collect_backup_config",
                return_value={
                    "send_receive_steps": [
                        {"active": True, "source": "tank/data", "dest": "fivebays"}
                    ]
                },
            ),
            patch.object(backup_page, "get_offsite_config", return_value={}),
            patch.object(backup_page, "validate_gui_settings", return_value=[]),
            patch.object(backup_page, "save_backup_config") as mock_save,
            patch.object(backup_page, "refresh_checkagainst_derived"),
        ):
            backup_page.on_backup_save(app, app.ctx)

        mock_save.assert_called_once()

    @staticmethod
    def _patch_collect(backup_page):
        return patch.object(
            backup_page,
            "collect_backup_config",
            MagicMock(
                return_value={
                    "variables": {},
                    "post_steps": {"remove_snapfile": False, "run_retention": False},
                }
            ),
        )


class TestBackupSaveValidation(unittest.TestCase):
    """on_backup_save validates backup/offsite scope alignment."""

    def _make_app(self):
        app = _FakeBackupApp()
        app.ctx = AppContext(
            config={"pools": []},
            script_dir="",
            parent_dir="",
            version="dev",
        )
        app._backup_tracker = MagicMock()
        return app

    def test_save_without_warnings(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = self._make_app()
        with (
            patch.object(backup_page, "collect_backup_config", return_value={"steps": []}),
            patch.object(backup_page, "get_offsite_config", return_value={"steps": []}),
            patch.object(backup_page, "validate_gui_settings", return_value=[]),
            patch.object(backup_page, "show_warning_dialog") as mock_warn,
            patch.object(backup_page, "save_backup_config") as mock_save,
            patch.object(backup_page, "refresh_checkagainst_derived") as mock_refresh,
        ):
            backup_page.on_backup_save(app, app.ctx)

        mock_warn.assert_not_called()
        mock_save.assert_called_once()
        mock_refresh.assert_called_once_with(app.ctx.config)

    def test_save_shows_warning_on_scope_mismatch(self):
        with mock_gtk(fresh=True):
            import backup_page

        app = self._make_app()
        with (
            patch.object(backup_page, "collect_backup_config", return_value={"steps": []}),
            patch.object(backup_page, "get_offsite_config", return_value={"steps": []}),
            patch.object(backup_page, "validate_gui_settings", return_value=["mismatch"]),
            patch.object(backup_page, "show_warning_dialog") as mock_warn,
            patch.object(backup_page, "save_backup_config") as mock_save,
            patch.object(backup_page, "refresh_checkagainst_derived") as mock_refresh,
        ):
            backup_page.on_backup_save(app, app.ctx)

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


class _FakeComboBoxText(_FakeWidgetBase):
    """ComboBoxText-like fake that records appended items and active index."""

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

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: None


class TestBackupAdvancedLabel(unittest.TestCase):
    """The Advanced expander label turns orange when a child value is non-default."""

    def _create_page(self):
        with temp_config_dir(), mock_gtk(fresh=True):
            import backup_page

            backup_page.DirtyTracker = _NoOpDirtyTracker
            # Real classes so the page's isinstance() checks work under mocks.
            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.ComboBoxText = _FakeComboBoxText

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)
            label = backup_page.Gtk.Expander.return_value.get_label_widget.return_value
            return backup_page, app, label

    def _install_default_widgets(self, backup_page, app):
        """Replace the advanced widgets with fakes holding default values."""
        defaults = backup_page.BACKUP_DEFAULTS["variables"]
        widgets = {}
        for key in list(app.backup_var_widgets):
            if key in backup_page.YN_VARIABLES:
                combo = _FakeComboBoxText()
                combo.append_text("Y")
                combo.append_text("N")
                combo.set_active(0 if defaults.get(key) == "Y" else 1)
                widgets[key] = combo
            else:
                widgets[key] = _FakeEntry()
                widgets[key].set_text(defaults.get(key, ""))
        app.backup_var_widgets = widgets
        app.backup_zfs_keys_path = _FakeEntry()
        app.backup_zfs_keys_dest = _FakeEntry()
        app.backup_pause_scrubs = _FakeCheckButton()

    def test_changed_signals_connected_to_updater(self):
        backup_page, app, _label = self._create_page()
        original_widgets = dict(app.backup_var_widgets)
        self._install_default_widgets(backup_page, app)
        for widget in original_widgets.values():
            _assert_changed_connected(self, widget, app._backup_update_advanced_label)

    def test_default_values_give_plain_label(self):
        backup_page, app, label = self._create_page()
        self._install_default_widgets(backup_page, app)
        app._backup_update_advanced_label()
        self.assertEqual(label.set_markup.call_args[0][0], "<b>Advanced</b>")

    def test_non_default_var_turns_label_orange(self):
        backup_page, app, label = self._create_page()
        self._install_default_widgets(backup_page, app)
        app.backup_var_widgets["includes"].set_text("vm-")
        app._backup_update_advanced_label()
        self.assertIn('foreground="orange"', label.set_markup.call_args[0][0])

    def test_reverting_var_restores_plain_label(self):
        backup_page, app, label = self._create_page()
        self._install_default_widgets(backup_page, app)
        widget = app.backup_var_widgets["includes"]
        widget.set_text("vm-")
        app._backup_update_advanced_label()
        widget.set_text("")
        app._backup_update_advanced_label()
        self.assertEqual(label.set_markup.call_args[0][0], "<b>Advanced</b>")

    def test_non_default_combo_turns_label_orange(self):
        backup_page, app, label = self._create_page()
        self._install_default_widgets(backup_page, app)
        widget = app.backup_var_widgets["doincrementals"]
        widget.set_active(1)  # "N" vs default "Y"
        app._backup_update_advanced_label()
        self.assertIn('foreground="orange"', label.set_markup.call_args[0][0])

    def test_pause_scrubs_turns_label_orange(self):
        backup_page, app, label = self._create_page()
        self._install_default_widgets(backup_page, app)
        app.backup_pause_scrubs.set_active(True)
        app._backup_update_advanced_label()
        self.assertIn('foreground="orange"', label.set_markup.call_args[0][0])

    def test_zfs_keys_path_turns_label_orange(self):
        backup_page, app, label = self._create_page()
        self._install_default_widgets(backup_page, app)
        app.backup_zfs_keys_path.set_text("host:/keys")
        app._backup_update_advanced_label()
        self.assertIn('foreground="orange"', label.set_markup.call_args[0][0])

    def test_non_default_var_value_turns_orange(self):
        backup_page, app, _label = self._create_page()
        self._install_default_widgets(backup_page, app)
        app.backup_var_widgets["includes"].set_text("vm-")
        app._backup_update_advanced_label()
        context = app.backup_var_widgets["includes"].get_style_context()
        self.assertIn("zfsu-nondefault", context.classes)
        other = app.backup_var_widgets["excludes"].get_style_context()
        self.assertNotIn("zfsu-nondefault", other.classes)

    def test_reverting_var_value_removes_orange(self):
        backup_page, app, _label = self._create_page()
        self._install_default_widgets(backup_page, app)
        widget = app.backup_var_widgets["includes"]
        widget.set_text("vm-")
        app._backup_update_advanced_label()
        widget.set_text("")
        app._backup_update_advanced_label()
        self.assertNotIn("zfsu-nondefault", widget.get_style_context().classes)

    def test_non_default_combo_value_turns_orange(self):
        backup_page, app, _label = self._create_page()
        self._install_default_widgets(backup_page, app)
        widget = app.backup_var_widgets["doincrementals"]
        widget.set_active(1)  # "N" vs default "Y"
        app._backup_update_advanced_label()
        self.assertIn("zfsu-nondefault", widget.get_style_context().classes)

    def test_pause_scrubs_value_turns_orange(self):
        backup_page, app, _label = self._create_page()
        self._install_default_widgets(backup_page, app)
        app.backup_pause_scrubs.set_active(True)
        app._backup_update_advanced_label()
        self.assertIn("zfsu-nondefault", app.backup_pause_scrubs.get_style_context().classes)

    def test_zfs_keys_value_turns_orange(self):
        backup_page, app, _label = self._create_page()
        self._install_default_widgets(backup_page, app)
        app.backup_zfs_keys_path.set_text("host:/keys")
        app._backup_update_advanced_label()
        self.assertIn("zfsu-nondefault", app.backup_zfs_keys_path.get_style_context().classes)

    def test_load_config_refreshes_label(self):
        backup_page, app, label = self._create_page()
        self._install_default_widgets(backup_page, app)
        backup_page.Gtk.ComboBoxText = _FakeComboBoxText
        backup_page.load_backup_config(
            app, {"variables": {"transfer_rate_limit": "50M"}, "pause_scrubs": False}
        )
        self.assertIn('foreground="orange"', label.set_markup.call_args[0][0])


class TestBackupTrackerMirrorButton(unittest.TestCase):
    """The Backup dirty tracker mirrors its styling onto Add Profile."""

    def test_tracker_constructed_with_mirror_attr(self):
        # Fresh: the stand-in widget classes are set on this context's own
        # toolkit mock. A shared one would hand them to every later suite.
        with temp_config_dir(), mock_gtk(fresh=True):
            import backup_page
            import gui_helpers

            backup_page.Gtk.Entry = _FakeEntry
            backup_page.Gtk.CheckButton = _FakeCheckButton
            gui_helpers.Gtk.Entry = _FakeEntry
            gui_helpers.Gtk.CheckButton = _FakeCheckButton
            real_tracker = backup_page.DirtyTracker
            backup_page.DirtyTracker = MagicMock()
            self.addCleanup(setattr, backup_page, "DirtyTracker", real_tracker)

            app = _FakeApp()
            backup_page.create_backup_page(app, app.ctx)

            backup_page.DirtyTracker.assert_called_once()
            self.assertEqual(
                backup_page.DirtyTracker.call_args.args[-1],
                "_save_config_button",
            )
            self.assertEqual(
                backup_page.DirtyTracker.call_args.kwargs.get("mirror_button_attr"),
                "_backup_add_profile_btn",
            )
            self.assertEqual(
                backup_page.DirtyTracker.call_args.kwargs.get("page_name"),
                "backup",
            )


if __name__ == "__main__":
    unittest.main()
