"""Tests for restore_page.py — Restore tab UI construction and behavior."""

import os
import sys
import unittest
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock, patch
from unittest.mock import call as mock_call

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from test_support import mock_gtk

with mock_gtk(fresh=True):
    import restore_page as rp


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
    """Entry-like fake that records its text value."""

    def __init__(self, text=""):
        self._text = text

    def set_text(self, text):
        self._text = text

    def get_text(self):
        return self._text

    def set_sensitive(self, sensitive):
        self._sensitive = sensitive

    def get_sensitive(self):
        return getattr(self, "_sensitive", True)

    def connect(self, signal, callback, *args):
        self._callbacks = getattr(self, "_callbacks", {})
        self._callbacks[signal] = callback

    def set_hexpand(self, *args):
        pass

    def set_width_chars(self, *args):
        pass

    def set_tooltip_text(self, *args):
        pass

    def set_halign(self, *args):
        pass

    def get_style_context(self):
        return _recording_style_context(self)


class _FakeCheckButton:
    """CheckButton-like fake that records its active state."""

    def __init__(self, active=False, *args, **kwargs):
        self._active = active

    def set_active(self, active):
        self._active = active

    def get_active(self):
        return self._active

    def connect(self, signal, callback, *args):
        self._callbacks = getattr(self, "_callbacks", {})
        self._callbacks[signal] = callback

    def set_tooltip_text(self, *args):
        pass

    def set_hexpand(self, *args):
        pass

    def get_style_context(self):
        return _recording_style_context(self)


class _FakeComboBoxText:
    """ComboBoxText-like fake for Y/N advanced variables."""

    def __init__(self, value="Y"):
        self._items = []
        if value is None:
            self._active = -1
        else:
            self._active = 0 if value == "Y" else 1

    def append_text(self, text):
        self._items.append(text)

    def set_active(self, active):
        self._active = active

    def get_active(self):
        return self._active

    def get_active_text(self):
        if self._active < 0:
            return None
        if self._items and 0 <= self._active < len(self._items):
            return self._items[self._active]
        return "Y" if self._active == 0 else "N"

    def connect(self, *args):
        pass

    def get_style_context(self):
        return _recording_style_context(self)


class _FakeApp:
    config: ClassVar[dict] = {}
    ctx = MagicMock()
    ctx.config: ClassVar[dict] = {"pools": [{"name": "threeamigos"}, {"name": "fivebays"}]}


def _restore_app(source="", dest="", auto_dest=False, recursive=False):
    """Return an app mock with the widgets required by restore_page helpers."""
    app = _FakeApp()
    # Managed-pool scope: the fixture pools are registered and imported so
    # auto-destination and the run gate pass; the repository is a mock.
    app.ctx = MagicMock()
    app.ctx.config = {
        "pools": [{"name": "backuppool"}, {"name": "threeamigos"}, {"name": "fivebays"}]
    }
    app.ctx.zfs_repository = MagicMock()
    app.ctx.zfs_repository.list_pools.return_value = [
        SimpleNamespace(name=name, health="ONLINE")
        for name in ("backuppool", "threeamigos", "fivebays")
    ]
    app.restore_source_entry = _FakeEntry(source)
    app.restore_dest_entry = _FakeEntry(dest)
    app.restore_auto_dest_check = _FakeCheckButton(auto_dest)
    app.restore_recursive_check = _FakeCheckButton(recursive)
    app.restore_var_widgets = {}
    app.restore_pause_scrubs = _FakeCheckButton()
    app.restore_receive_encrypted_check = _FakeCheckButton()
    app.restore_keylocation_entry = _FakeEntry()
    app._restore_saved_state = None
    return app


class TestRestorePageFrames(unittest.TestCase):
    """Tests for Restore page layout helpers."""

    @patch.object(rp, "_on_auto_dest_toggled")
    @patch.object(rp, "_style_restore_save_button")
    def test_frames_use_bold_label_widgets(self, _mock_style, _mock_auto):
        frames = [MagicMock() for _ in range(1)]
        expanders = [MagicMock() for _ in range(1)]
        rp.Gtk.Frame.side_effect = frames
        rp.Gtk.Expander.side_effect = expanders

        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {}
        app.config = {}

        rp.create_restore_page(app, app.ctx)

        for frame in frames:
            frame.set_label.assert_not_called()
            frame.set_label_widget.assert_called_once()

        for expander in expanders:
            expander.set_label.assert_not_called()
            expander.set_label_widget.assert_called_once()

    @patch.object(rp, "_on_auto_dest_toggled")
    @patch.object(rp, "_style_restore_save_button")
    def test_page_viewport_uses_natural_vscroll_policy(self, _mock_style, _mock_auto):
        """The page viewport sizes the page by its natural height.

        The default MINIMUM policy would clamp the page box to the window
        height instead of growing the page-level scrollbar.
        """
        app = MagicMock()
        app.ctx = MagicMock()
        app.ctx.config = {}
        app.config = {}

        # The frames test above leaves exhausted side_effect iterators on
        # the shared Frame/Expander mocks; restore the default shared
        # instances this build relies on.
        rp.Gtk.Frame.side_effect = None
        rp.Gtk.Expander.side_effect = None
        # Its page build also recorded calls on the shared ScrolledWindow
        # mock's viewport; count only this build's calls.
        rp.Gtk.ScrolledWindow.return_value.get_child.return_value.set_vscroll_policy.reset_mock()

        page = rp.create_restore_page(app, app.ctx)

        page.set_policy.assert_any_call(
            rp.Gtk.PolicyType.NEVER,
            rp.Gtk.PolicyType.AUTOMATIC,
        )
        page.get_child.return_value.set_vscroll_policy.assert_called_once_with(
            rp.Gtk.ScrollablePolicy.NATURAL
        )


class TestRefreshRestoreDestination(unittest.TestCase):
    """Tests for refresh_restore_destination."""

    def test_computes_and_installs_destination_when_auto_active(self):
        app = _restore_app(
            source="backuppool/threeamigos/proxmox/vm-209-disk-0",
            auto_dest=True,
        )
        result = rp.refresh_restore_destination(app)
        self.assertEqual(result, "threeamigos/proxmox/vm-209-disk-0")
        self.assertEqual(
            app.restore_dest_entry.get_text(),
            "threeamigos/proxmox/vm-209-disk-0",
        )

    def test_returns_none_when_auto_inactive(self):
        app = _restore_app(
            source="backuppool/threeamigos/data",
            dest="manual-dest",
            auto_dest=False,
        )
        result = rp.refresh_restore_destination(app)
        self.assertIsNone(result)
        self.assertEqual(app.restore_dest_entry.get_text(), "manual-dest")

    def test_clears_destination_when_source_empty(self):
        app = _restore_app(source="", dest="old-dest", auto_dest=True)
        result = rp.refresh_restore_destination(app)
        self.assertIsNone(result)
        self.assertEqual(app.restore_dest_entry.get_text(), "")

    @patch.object(rp, "log_msg")
    def test_clears_destination_when_no_pool_matches(self, mock_log):
        app = _restore_app(
            source="backuppool/unknownpool/data",
            dest="old-dest",
            auto_dest=True,
        )
        result = rp.refresh_restore_destination(app)
        self.assertIsNone(result)
        self.assertEqual(app.restore_dest_entry.get_text(), "")
        mock_log.assert_called_once()
        self.assertIn("Cannot auto-determine destination", mock_log.call_args[0][0])


class TestAutoDestToggle(unittest.TestCase):
    """Tests for _on_auto_dest_toggled."""

    def test_toggled_on_computes_and_installs_destination(self):
        app = _restore_app(
            source="backuppool/threeamigos/data",
            dest="manual-dest",
            auto_dest=True,
        )
        rp._on_auto_dest_toggled(app)
        self.assertEqual(app.restore_dest_entry.get_text(), "threeamigos/data")
        self.assertEqual(app._restore_manual_dest, "manual-dest")
        self.assertFalse(app.restore_dest_entry.get_sensitive())

    def test_toggled_off_restores_manual_destination(self):
        app = _restore_app(
            source="backuppool/threeamigos/data",
            dest="computed-dest",
            auto_dest=False,
        )
        app._restore_manual_dest = "my-manual-dest"
        rp._on_auto_dest_toggled(app)
        self.assertEqual(app.restore_dest_entry.get_text(), "my-manual-dest")
        self.assertTrue(app.restore_dest_entry.get_sensitive())


class TestSourceChanged(unittest.TestCase):
    """Tests for _on_restore_source_changed."""

    def test_recomputes_destination_when_auto_active(self):
        app = _restore_app(
            source="backuppool/threeamigos/data",
            auto_dest=True,
        )
        rp._on_restore_source_changed(app)
        self.assertEqual(app.restore_dest_entry.get_text(), "threeamigos/data")

    def test_leaves_manual_destination_when_auto_inactive(self):
        app = _restore_app(
            source="backuppool/threeamigos/data",
            dest="manual-dest",
            auto_dest=False,
        )
        rp._on_restore_source_changed(app)
        self.assertEqual(app.restore_dest_entry.get_text(), "manual-dest")


class TestCollectRestoreConfig(unittest.TestCase):
    """Tests for collect_restore_config."""

    def test_collects_recursive_flag(self):
        app = _restore_app(recursive=True)
        cfg = rp.collect_restore_config(app)
        self.assertTrue(cfg["recursive"])

    def test_default_recursive_flag_is_false(self):
        app = _restore_app()
        cfg = rp.collect_restore_config(app)
        self.assertFalse(cfg["recursive"])

    def test_collects_verify_after_transfer_and_transfer_rate_limit(self):
        app = _restore_app()
        app.restore_var_widgets = {
            "verify_after_transfer": _FakeComboBoxText("N"),
            "transfer_rate_limit": _FakeEntry("50M"),
        }
        cfg = rp.collect_restore_config(app)
        self.assertEqual(cfg["variables"]["verify_after_transfer"], "N")
        self.assertEqual(cfg["variables"]["transfer_rate_limit"], "50M")

    def test_collects_replay_properties_combo(self):
        app = _restore_app()
        app.restore_var_widgets = {
            "replay_properties": _FakeComboBoxText("N"),
        }
        cfg = rp.collect_restore_config(app)
        self.assertEqual(cfg["variables"]["replay_properties"], "N")

    def test_replay_properties_is_an_advanced_variable(self):
        # The Advanced rows (and therefore collect/load coverage) derive
        # from this list; the combo branch renders it as a Y/N pair.
        self.assertIn("replay_properties", rp.RESTORE_ADVANCED_VARIABLES)

    def test_autoproceed_is_a_y_n_advanced_variable_defaulting_to_n(self):
        # Part one of the restore has always asked once before copying.
        self.assertIn("autoproceed", rp.RESTORE_ADVANCED_VARIABLES)
        self.assertIn("autoproceed", rp.RESTORE_YN_VARIABLES)
        self.assertEqual(rp.RESTORE_DEFAULTS["variables"]["autoproceed"], "N")

    def test_collects_autoproceed_combo(self):
        app = _restore_app()
        app.restore_var_widgets = {"autoproceed": _FakeComboBoxText("Y")}
        cfg = rp.collect_restore_config(app)
        self.assertEqual(cfg["variables"]["autoproceed"], "Y")

    def test_an_unanswered_autoproceed_combo_collects_the_default(self):
        app = _restore_app()
        app.restore_var_widgets = {
            "autoproceed": _FakeComboBoxText(None),
            "verify_after_transfer": _FakeComboBoxText(None),
        }
        self.assertIsNone(app.restore_var_widgets["autoproceed"].get_active_text())
        cfg = rp.collect_restore_config(app)
        self.assertEqual(cfg["variables"]["autoproceed"], "N")
        self.assertEqual(cfg["variables"]["verify_after_transfer"], "Y")


class TestLoadRestoreConfig(unittest.TestCase):
    """Tests for load_restore_config."""

    def test_loads_recursive_flag(self):
        app = _restore_app()
        rp.load_restore_config(
            app,
            {
                "source": "a/b",
                "dest": "c/b",
                "auto_dest": False,
                "recursive": True,
                "variables": {},
                "pause_scrubs": False,
            },
        )
        self.assertTrue(app.restore_recursive_check.get_active())

    def test_loads_verify_after_transfer_and_transfer_rate_limit(self):
        app = _restore_app()
        app.restore_var_widgets = {
            "verify_after_transfer": _FakeComboBoxText("Y"),
            "transfer_rate_limit": _FakeEntry(),
        }
        rp.load_restore_config(
            app,
            {
                "source": "a/b",
                "dest": "c/b",
                "auto_dest": False,
                "recursive": False,
                "variables": {
                    "verify_after_transfer": "N",
                    "transfer_rate_limit": "75M",
                },
                "pause_scrubs": False,
            },
        )
        self.assertEqual(app.restore_var_widgets["verify_after_transfer"].get_active_text(), "N")
        self.assertEqual(app.restore_var_widgets["transfer_rate_limit"].get_text(), "75M")

    def test_loads_replay_properties(self):
        app = _restore_app()
        app.restore_var_widgets = {
            "replay_properties": _FakeComboBoxText("Y"),
        }
        rp.load_restore_config(
            app,
            {
                "source": "a/b",
                "dest": "c/b",
                "auto_dest": False,
                "recursive": False,
                "variables": {"replay_properties": "N"},
                "pause_scrubs": False,
            },
        )
        self.assertEqual(app.restore_var_widgets["replay_properties"].get_active_text(), "N")

    def test_loads_autoproceed(self):
        for val in ("Y", "N"):
            with self.subTest(val=val):
                app = _restore_app()
                app.restore_var_widgets = {"autoproceed": _FakeComboBoxText(None)}
                rp.load_restore_config(
                    app,
                    {
                        "source": "a/b",
                        "dest": "c/b",
                        "auto_dest": False,
                        "recursive": False,
                        "variables": {"autoproceed": val},
                        "pause_scrubs": False,
                    },
                )
                self.assertEqual(app.restore_var_widgets["autoproceed"].get_active_text(), val)


class TestRestoreRunDialog(unittest.TestCase):
    """Tests for on_restore_run() confirmation and start behaviour."""

    def _make_app(self):
        app = _restore_app(
            source="backuppool/threeamigos/data",
            dest="threeamigos/data",
        )
        app.backup_runner = MagicMock()
        app.backup_runner.running = False
        app.offsite_runner = MagicMock()
        app.offsite_runner.running = False
        app.restore_runner = MagicMock()
        app.restore_runner.running = False
        app.restore_runner._runner_log = MagicMock()
        app.clear_log_status = MagicMock()
        app.update_action_buttons = MagicMock()
        app._dry_run_active = False
        return app

    def test_restore_runs_while_backup_active(self):
        """Restore should not bail out just because backup is running."""
        app = self._make_app()
        app.backup_runner.running = True

        dialog_mock = MagicMock()
        dialog_mock.run.return_value = rp.Gtk.ResponseType.OK

        with (
            patch.object(rp.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(
                rp,
                "collect_restore_config",
                return_value={
                    "source": "backuppool/threeamigos/data",
                    "dest": "threeamigos/data",
                    "auto_dest": False,
                    "recursive": False,
                    "variables": {},
                    "pause_scrubs": False,
                },
            ),
            patch.object(rp, "build_restore_command") as mock_build,
            patch.object(rp, "attach_step_scrub_callbacks"),
        ):
            mock_build.return_value = MagicMock()
            with patch.object(rp, "log_msg") as mock_log:
                rp.on_restore_run(app, app.ctx)

        app.restore_runner.prepare_session_log.assert_called_once()
        app.restore_runner.set_steps.assert_called_once()
        app.restore_runner.start.assert_called_once()
        for call in mock_log.call_args_list:
            msg = call[0][0].lower()
            self.assertNotIn("while backup", msg)
            self.assertNotIn("cannot start", msg)

    def _confirm_secondary(self, dest):
        app = self._make_app()
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = rp.Gtk.ResponseType.CANCEL
        with (
            patch.object(rp.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(
                rp,
                "collect_restore_config",
                return_value={
                    "source": "backuppool/threeamigos/data",
                    "dest": dest,
                    "auto_dest": False,
                    "recursive": False,
                    "variables": {},
                    "pause_scrubs": False,
                },
            ),
            patch.object(rp, "build_restore_command") as mock_build,
            patch.object(rp, "attach_step_scrub_callbacks"),
            patch.object(rp, "log_msg"),
        ):
            mock_build.return_value = MagicMock()
            rp.on_restore_run(app, app.ctx)
        return dialog_mock.format_secondary_text.call_args[0][0]

    def test_rename_destination_note_in_confirm_dialog(self):
        """A manual destination that shares no source-path suffix is a
        rename — the confirm dialog must say so before the transfer."""
        secondary = self._confirm_secondary("threeamigos/machinebackupxxx")
        self.assertIn("does not share the source's path", secondary)
        self.assertIn("typed destination (a rename)", secondary)

    def test_no_rename_note_for_suffix_destination(self):
        """The usual suffix mapping keeps the confirm dialog rename-free."""
        secondary = self._confirm_secondary("threeamigos/data")
        self.assertNotIn("(a rename)", secondary)


class TestReceiveEncrypted(unittest.TestCase):
    """The Receive-as-encrypted checkbox / key-location entry pair."""

    def test_collects_pair(self):
        app = _restore_app()
        app.restore_receive_encrypted_check.set_active(True)
        app.restore_keylocation_entry.set_text("file:///mnt/ZFSkeys/restore.key")
        cfg = rp.collect_restore_config(app)
        self.assertEqual(cfg["variables"]["receive_encryption"], "Y")
        self.assertEqual(
            cfg["variables"]["receive_keylocation"],
            "file:///mnt/ZFSkeys/restore.key",
        )

    def test_collects_defaults_when_unchecked(self):
        app = _restore_app()
        cfg = rp.collect_restore_config(app)
        self.assertEqual(cfg["variables"]["receive_encryption"], "N")
        self.assertEqual(cfg["variables"]["receive_keylocation"], "")

    def test_loads_pair(self):
        app = _restore_app()
        rp.load_restore_config(
            app,
            {
                "variables": {
                    "receive_encryption": "Y",
                    "receive_keylocation": "file:///mnt/ZFSkeys/restore.key",
                }
            },
        )
        self.assertTrue(app.restore_receive_encrypted_check.get_active())
        self.assertEqual(
            app.restore_keylocation_entry.get_text(),
            "file:///mnt/ZFSkeys/restore.key",
        )

    def test_keylocation_entry_sensitivity_follows_checkbox(self):
        app = _restore_app()
        rp._on_receive_encrypted_toggled(app)
        self.assertFalse(app.restore_keylocation_entry.get_sensitive())
        app.restore_receive_encrypted_check.set_active(True)
        rp._on_receive_encrypted_toggled(app)
        self.assertTrue(app.restore_keylocation_entry.get_sensitive())

    def test_page_builds_the_pair(self):
        app, _expander = TestRestoreAdvancedLabel()._create_page()
        self.assertTrue(hasattr(app, "restore_receive_encrypted_check"))
        self.assertTrue(hasattr(app, "restore_keylocation_entry"))

    def test_checkbox_turns_label_and_value_orange(self):
        label_tc = TestRestoreAdvancedLabel()
        app, expander = label_tc._create_page()
        label_tc._install_default_widgets(app)
        app.restore_receive_encrypted_check.set_active(True)
        app._restore_update_advanced_label()
        self.assertIn('foreground="orange"', label_tc._label_markup(expander))
        self.assertIn(
            "zfsu-nondefault",
            app.restore_receive_encrypted_check.get_style_context().classes,
        )

    def test_keylocation_text_alone_turns_label_orange(self):
        # A stale path with the checkbox off is still a non-default value.
        label_tc = TestRestoreAdvancedLabel()
        app, expander = label_tc._create_page()
        label_tc._install_default_widgets(app)
        app.restore_keylocation_entry.set_text("file:///old/key")
        app._restore_update_advanced_label()
        self.assertIn('foreground="orange"', label_tc._label_markup(expander))


class TestRestoreManagedScopeGate(unittest.TestCase):
    """on_restore_run refuses endpoints naming non-managed pools."""

    def test_refuses_unregistered_destination_pool(self):
        app = TestRestoreRunDialog()._make_app()
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = rp.Gtk.ResponseType.OK

        with (
            patch.object(rp.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(
                rp,
                "collect_restore_config",
                return_value={
                    "source": "backuppool/threeamigos/data",
                    "dest": "bootpool/data",
                    "auto_dest": False,
                    "recursive": False,
                    "variables": {},
                    "pause_scrubs": False,
                },
            ),
            patch.object(rp, "build_restore_command") as mock_build,
            patch.object(rp, "attach_step_scrub_callbacks"),
        ):
            # Patch the gate's own module globals: under parallel workers the
            # sys.modules gui_helpers instance can differ from the one the
            # imported gate function closed over.
            gate_log = MagicMock()
            gate_globals = rp.refuse_non_managed_pool_endpoints.__globals__
            with patch.dict(gate_globals, {"log_msg": gate_log}):
                rp.on_restore_run(app, app.ctx)

        app.restore_runner.set_steps.assert_not_called()
        mock_build.assert_not_called()
        warning = " ".join(c[0][0] for c in gate_log.call_args_list)
        self.assertIn("bootpool", warning)
        self.assertIn("not registered", warning)


class TestReceiveEncryptedValidation(unittest.TestCase):
    """on_restore_run refuses an invalid key location before starting."""

    def _make_app(self):
        return TestRestoreRunDialog()._make_app()

    def _run_with(self, variables):
        app = self._make_app()
        dialog_mock = MagicMock()
        dialog_mock.run.return_value = rp.Gtk.ResponseType.OK
        with (
            patch.object(rp.Gtk, "MessageDialog", return_value=dialog_mock),
            patch.object(
                rp,
                "collect_restore_config",
                return_value={
                    "source": "backuppool/threeamigos/data",
                    "dest": "threeamigos/data",
                    "auto_dest": False,
                    "recursive": False,
                    "variables": variables,
                    "pause_scrubs": False,
                },
            ),
            patch.object(rp, "build_restore_command") as mock_build,
            patch.object(rp, "attach_step_scrub_callbacks"),
            patch.object(rp, "log_msg") as mock_log,
        ):
            rp.on_restore_run(app, app.ctx)
        return app, mock_log, mock_build, dialog_mock

    def test_refuses_empty_keylocation(self):
        _app, mock_log, mock_build, _dialog = self._run_with(
            {"receive_encryption": "Y", "receive_keylocation": ""}
        )
        messages = [c[0][0] for c in mock_log.call_args_list]
        self.assertTrue(any("file:///path/to/raw-key" in m for m in messages), messages)
        mock_build.assert_not_called()

    def test_refuses_prompt_keylocation(self):
        _app, mock_log, mock_build, _dialog = self._run_with(
            {"receive_encryption": "Y", "receive_keylocation": "prompt"}
        )
        messages = [c[0][0] for c in mock_log.call_args_list]
        self.assertTrue(any("file:///path/to/raw-key" in m for m in messages), messages)
        mock_build.assert_not_called()

    def test_refuses_bare_file_prefix(self):
        _app, mock_log, mock_build, _dialog = self._run_with(
            {"receive_encryption": "Y", "receive_keylocation": "file:///"}
        )
        messages = [c[0][0] for c in mock_log.call_args_list]
        self.assertTrue(any("file:///path/to/raw-key" in m for m in messages), messages)
        mock_build.assert_not_called()

    def test_valid_keylocation_mentions_encryption_in_dialog(self):
        _app, _mock_log, _mock_build, dialog = self._run_with(
            {
                "receive_encryption": "Y",
                "receive_keylocation": "file:///mnt/ZFSkeys/restore.key",
            }
        )
        secondary = dialog.format_secondary_text.call_args[0][0]
        self.assertIn("received as encrypted", secondary)
        self.assertIn("file:///mnt/ZFSkeys/restore.key", secondary)

    def test_no_encryption_note_when_off(self):
        _app, _mock_log, _mock_build, dialog = self._run_with(
            {"receive_encryption": "N", "receive_keylocation": ""}
        )
        secondary = dialog.format_secondary_text.call_args[0][0]
        self.assertNotIn("received as encrypted", secondary)


class _AppNamespace:
    """Real attribute bag so page-assigned callbacks are retrievable."""

    _ui_state = MagicMock()

    def __init__(self):
        self.ctx = MagicMock()
        self.ctx.config = {}
        self.config = {}


class TestRestoreAdvancedLabel(unittest.TestCase):
    """The Advanced expander label turns orange when a child value is non-default."""

    def _create_page(self):
        expander = MagicMock()
        rp.Gtk.Expander.side_effect = [expander]
        rp.Gtk.Frame.side_effect = [MagicMock() for _ in range(1)]

        app = _AppNamespace()

        with (
            patch.object(rp, "_on_auto_dest_toggled"),
            patch.object(rp, "_style_restore_save_button"),
        ):
            rp.create_restore_page(app, app.ctx)
        return app, expander

    def _install_default_widgets(self, app):
        """Replace the advanced widgets with fakes holding default values."""
        defaults = rp.RESTORE_DEFAULTS["variables"]
        widgets = {}
        for key in list(app.restore_var_widgets):
            if key == "verify_after_transfer":
                combo = _StatefulComboBoxText()
                combo.append_text("Y")
                combo.append_text("N")
                combo.set_active(0 if defaults.get(key) == "Y" else 1)
                widgets[key] = combo
            else:
                widgets[key] = _FakeEntry()
                widgets[key].set_text(defaults.get(key, ""))
        app.restore_var_widgets = widgets
        app.restore_pause_scrubs = _FakeCheckButton()
        app.restore_receive_encrypted_check = _FakeCheckButton()
        app.restore_keylocation_entry = _FakeEntry()
        return app

    def _label_markup(self, expander):
        return expander.get_label_widget.return_value.set_markup.call_args[0][0]

    def test_changed_signals_connected_to_updater(self):
        app, _expander = self._create_page()
        original_widgets = dict(app.restore_var_widgets)
        self._install_default_widgets(app)
        for widget in original_widgets.values():
            _assert_changed_connected(self, widget, app._restore_update_advanced_label)

    def test_default_values_give_plain_label(self):
        app, expander = self._create_page()
        self._install_default_widgets(app)
        app._restore_update_advanced_label()
        self.assertEqual(self._label_markup(expander), "<b>Advanced</b>")

    def test_non_default_var_turns_label_orange(self):
        app, expander = self._create_page()
        self._install_default_widgets(app)
        app.restore_var_widgets["transfer_rate_limit"].set_text("50M")
        app._restore_update_advanced_label()
        self.assertIn('foreground="orange"', self._label_markup(expander))

    def test_reverting_var_restores_plain_label(self):
        app, expander = self._create_page()
        self._install_default_widgets(app)
        widget = app.restore_var_widgets["depth"]
        widget.set_text("2")
        app._restore_update_advanced_label()
        widget.set_text("")
        app._restore_update_advanced_label()
        self.assertEqual(self._label_markup(expander), "<b>Advanced</b>")

    def test_pause_scrubs_turns_label_orange(self):
        app, expander = self._create_page()
        self._install_default_widgets(app)
        app.restore_pause_scrubs.set_active(True)
        app._restore_update_advanced_label()
        self.assertIn('foreground="orange"', self._label_markup(expander))

    def test_non_default_var_value_turns_orange(self):
        app, _expander = self._create_page()
        self._install_default_widgets(app)
        app.restore_var_widgets["transfer_rate_limit"].set_text("50M")
        app._restore_update_advanced_label()
        context = app.restore_var_widgets["transfer_rate_limit"].get_style_context()
        self.assertIn("zfsu-nondefault", context.classes)
        other = app.restore_var_widgets["depth"].get_style_context()
        self.assertNotIn("zfsu-nondefault", other.classes)

    def test_reverting_var_value_removes_orange(self):
        app, _expander = self._create_page()
        self._install_default_widgets(app)
        widget = app.restore_var_widgets["transfer_rate_limit"]
        widget.set_text("50M")
        app._restore_update_advanced_label()
        widget.set_text("")
        app._restore_update_advanced_label()
        self.assertNotIn("zfsu-nondefault", widget.get_style_context().classes)

    def test_pause_scrubs_value_turns_orange(self):
        app, _expander = self._create_page()
        self._install_default_widgets(app)
        app.restore_pause_scrubs.set_active(True)
        app._restore_update_advanced_label()
        self.assertIn("zfsu-nondefault", app.restore_pause_scrubs.get_style_context().classes)

    def test_load_config_refreshes_label(self):
        app, expander = self._create_page()
        self._install_default_widgets(app)
        with patch.object(rp, "_on_auto_dest_toggled"):
            rp.load_restore_config(app, {"variables": {"transfer_rate_limit": "50M"}})
        self.assertIn('foreground="orange"', self._label_markup(expander))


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
        return _recording_style_context(self)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: None


class TestStyleRestoreSaveButton(unittest.TestCase):
    """The Save button and Add Profile to Schedule share dirty styling."""

    def _make_app(self):
        app = MagicMock()
        app._restore_save_button = MagicMock()
        app._restore_add_profile_btn = MagicMock()
        return app

    def test_dirty_styles_both_buttons_red(self):
        app = self._make_app()
        with patch.object(rp, "set_button_markup_red") as mock_red:
            rp._style_restore_save_button(app, True)
        self.assertEqual(
            mock_red.call_args_list,
            [
                mock_call(app._restore_save_button, True),
                mock_call(app._restore_add_profile_btn, True),
            ],
        )

    def test_clean_styles_both_buttons_normal(self):
        app = self._make_app()
        with patch.object(rp, "set_button_markup_red") as mock_red:
            rp._style_restore_save_button(app, False)
        self.assertEqual(
            mock_red.call_args_list,
            [
                mock_call(app._restore_save_button, False),
                mock_call(app._restore_add_profile_btn, False),
            ],
        )

    def test_missing_add_profile_button_is_tolerated(self):
        class _PlainApp:
            pass

        app = _PlainApp()
        app._restore_save_button = MagicMock()
        with patch.object(rp, "set_button_markup_red") as mock_red:
            rp._style_restore_save_button(app, True)
        mock_red.assert_called_once_with(app._restore_save_button, True)


if __name__ == "__main__":
    unittest.main()
