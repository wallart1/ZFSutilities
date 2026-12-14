"""Tests for dataset_actions.py — dataset destruction via BackupRunner."""

import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import zfs_lock_manager as zlm
from command_builders import BashStep
from test_support import capture_logs, import_gui_fresh, mock_gtk

# Every import helper below uses import_gui_fresh: under pytest-xdist a
# worker can co-host a suite that imports the real GTK module chain
# (test_main, test_datasets_tree), leaving this module cached with real
# Gtk bound — the mock-internals assertions here (Gtk.Entry.return_value,
# ...) then fail with AttributeError in full-suite runs only.

_MISSING_RUNNER = object()


def _make_show_big_stuff_app(runner=_MISSING_RUNNER, parent_dir="/repo/bin"):
    """Return a minimal app mock for testing Show Big Stuff."""
    app = MagicMock()
    app.parent_dir = parent_dir
    if runner is _MISSING_RUNNER:
        app.dataset_runner = MagicMock()
        app.dataset_runner.running = False
    else:
        app.dataset_runner = runner
    app.dataset_actions = SimpleNamespace(new_runner=lambda: app.dataset_runner)
    return app


class TestShowBigStuff(unittest.TestCase):
    """on_datasets_show_big_stuff delegates to app.dataset_runner via BashStep."""

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def test_warns_when_not_exactly_one_pool(self):
        da = self._import_under_mock()
        app = _make_show_big_stuff_app()
        app.datasets_view = MagicMock()

        with (
            patch.object(da, "get_tree_selection_items", return_value=[]),
            patch.object(da, "log_msg") as mock_log,
        ):
            da.on_datasets_show_big_stuff(app)

        mock_log.assert_called_once_with("WARN: Select exactly one pool to show big stuff")
        app.dataset_runner.set_steps.assert_not_called()

    def test_builds_bash_step_for_selected_pool(self):
        da = self._import_under_mock()
        app = _make_show_big_stuff_app(parent_dir="/repo/bin")
        app.datasets_view = MagicMock()

        with patch.object(
            da, "get_tree_selection_items", return_value=[{"type": "pool", "name": "tank"}]
        ):
            da.on_datasets_show_big_stuff(app)

        app.dataset_runner.set_steps.assert_called_once()
        steps = app.dataset_runner.set_steps.call_args[0][0]
        self.assertEqual(len(steps), 1)
        step = steps[0]
        self.assertIsInstance(step, BashStep)
        self.assertEqual(step.description, "Show big stuff for tank")
        self.assertFalse(step.is_rsync)
        self.assertFalse(step.fatal)
        self.assertEqual(step.command[0], "bash")
        self.assertEqual(step.command[1], "-c")
        self.assertIn('"$mydir/zfsshowbigstuff"', step.command[2])
        self.assertIn("tank", step.command[2])
        self.assertIn('mydir="/repo/bin"', step.command[2])

    def test_starts_runner(self):
        da = self._import_under_mock()
        app = _make_show_big_stuff_app()
        app.datasets_view = MagicMock()

        with patch.object(
            da, "get_tree_selection_items", return_value=[{"type": "pool", "name": "tank"}]
        ):
            da.on_datasets_show_big_stuff(app)

        app.dataset_runner.start.assert_called_once()

    def test_warns_when_tracker_missing(self):
        da = self._import_under_mock()
        app = _make_show_big_stuff_app()
        app.dataset_actions = None
        app.datasets_view = MagicMock()

        with (
            patch.object(
                da, "get_tree_selection_items", return_value=[{"type": "pool", "name": "tank"}]
            ),
            capture_logs() as logs,
        ):
            da.on_datasets_show_big_stuff(app)

        self.assertTrue(any("WARN: Dataset runner not available" in line for line in logs), logs)
        app.dataset_runner.set_steps.assert_not_called()

    def test_runs_while_another_dataset_action_is_active(self):
        """No global gate: Show Big Stuff starts even with a runner busy."""
        da = self._import_under_mock()
        busy_runner = MagicMock()
        busy_runner.running = True
        app = _make_show_big_stuff_app(runner=busy_runner)
        app.datasets_view = MagicMock()

        with patch.object(
            da, "get_tree_selection_items", return_value=[{"type": "pool", "name": "tank"}]
        ):
            da.on_datasets_show_big_stuff(app)

        app.dataset_runner.set_steps.assert_called_once()
        app.dataset_runner.start.assert_called_once()


def _make_app(runner=_MISSING_RUNNER, parent_dir="/repo/bin"):
    """Return a minimal app mock with a dataset runner and repository."""
    app = MagicMock()
    app.parent_dir = parent_dir
    if runner is _MISSING_RUNNER:
        app.dataset_runner = MagicMock()
        app.dataset_runner.running = False
    else:
        app.dataset_runner = runner
    app.dataset_actions = SimpleNamespace(new_runner=lambda: app.dataset_runner)
    app.ctx.zfs_repository.list_all_snapshot_names.return_value = []
    app.ctx.zfs_repository.list_holds.return_value = []
    app.ctx.zfs_repository.get_recursive_snapshot_clones.return_value = []
    return app


def _patch_module():
    """Patch the external dependencies of dataset_actions._delete_datasets."""
    zlm_mock = MagicMock()
    zlm_mock.check.return_value = True
    zlm_mock.lock.return_value.__enter__ = MagicMock(return_value="lock-id")
    zlm_mock.lock.return_value.__exit__ = MagicMock(return_value=False)
    zlm_mock.locks.return_value.__enter__ = MagicMock(return_value=["lock-id"])
    zlm_mock.locks.return_value.__exit__ = MagicMock(return_value=False)
    return patch.multiple(
        "dataset_actions",
        create_dialog=MagicMock(),
        add_scrolled_text_view=MagicMock(),
        refresh_datasets_page=MagicMock(),
        log_msg=MagicMock(),
        zlm=zlm_mock,
    )


def _configure_dialog_ok(module):
    """Make the module's create_dialog return OK."""
    dialog = MagicMock()
    dialog.return_value.run.return_value = module.Gtk.ResponseType.OK
    module.create_dialog = dialog


def _configure_dialog_cancel(module):
    """Make the module's create_dialog return CANCEL."""
    dialog = MagicMock()
    dialog.return_value.run.return_value = module.Gtk.ResponseType.CANCEL
    module.create_dialog = dialog


class TestSnapshot(unittest.TestCase):
    """on_datasets_snapshot creates one snapshot per selected dataset."""

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def _run(self, da, items, name="manual-test", response=None, snapshot_results=None):
        """Run the handler with the name dialog patched; return the mocks."""
        app = _make_app()
        app.datasets_view = MagicMock()
        repo = app.ctx.zfs_repository
        if snapshot_results is not None:
            repo.snapshot.side_effect = snapshot_results
        else:
            repo.snapshot.return_value = True
        if response is None:
            response = da.Gtk.ResponseType.OK
        with (
            patch.object(da, "get_tree_selection_items", return_value=items),
            patch.object(da, "_input_dialog") as mock_dialog,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "refresh_datasets_page") as mock_refresh,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_dialog.return_value = (response, name)
            da.on_datasets_snapshot(app)
        return app, mock_dialog, mock_log, mock_refresh, mock_zlm

    def test_single_dataset_snapshots_under_lock(self):
        da = self._import_under_mock()
        app, _dlg, mock_log, mock_refresh, mock_zlm = self._run(
            da, [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem"}]
        )

        mock_zlm.lock.assert_called_once_with("tank/a", "w", "snapshot tank/a@manual-test")
        app.ctx.zfs_repository.snapshot.assert_called_once_with("tank/a@manual-test")
        mock_log.assert_any_call("INFO: Snapshot created: tank/a@manual-test")
        mock_refresh.assert_called_once_with(app)

    def test_snapshot_dialog_entry_carries_tooltip(self):
        """The name dialog passes a non-empty tooltip; _input_dialog applies it."""
        da = self._import_under_mock()
        app = _make_app()
        app.datasets_view = MagicMock()
        app.ctx.zfs_repository.snapshot.return_value = True

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem"}],
            ),
            patch.object(da, "_input_dialog") as mock_dialog,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "refresh_datasets_page"),
            patch.object(da, "zlm"),
        ):
            mock_dialog.return_value = (da.Gtk.ResponseType.OK, "manual-test")
            da.on_datasets_snapshot(app)

        # Name the bail path if the handler never reaches the dialog: the
        # only silent way out logs a WARN first.
        self.assertIsNotNone(
            mock_dialog.call_args,
            f"snapshot handler never reached the name dialog; log calls: {mock_log.call_args_list}",
        )
        tooltip = mock_dialog.call_args.kwargs.get("tooltip")
        self.assertTrue(tooltip and tooltip.strip(), "snapshot name entry lacks a tooltip")
        self.assertIn("snapshot", tooltip.lower())

        dialog = MagicMock()
        dialog.run.return_value = da.Gtk.ResponseType.OK
        da.Gtk.Entry.return_value.get_text.return_value = "manual-test"
        with patch.object(da, "create_dialog", return_value=dialog):
            _response, text = da._input_dialog(None, "Create Snapshot", [], "x", tooltip=tooltip)
        self.assertEqual(text, "manual-test")
        da.Gtk.Entry.return_value.set_tooltip_text.assert_called_once_with(tooltip)

    def test_multiple_filesystems_and_volumes_snapshot_together(self):
        da = self._import_under_mock()
        items = [
            {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem"},
            {"type": "dataset", "name": "tank/vol", "zfs_type": "volume"},
            {"type": "pool", "name": "backup", "zfs_type": "filesystem"},
        ]
        app, _dlg, mock_log, mock_refresh, mock_zlm = self._run(da, items)

        mock_zlm.locks.assert_called_once_with("w", ["tank/a", "tank/vol", "backup"])
        self.assertEqual(
            app.ctx.zfs_repository.snapshot.call_args_list,
            [
                call("tank/a@manual-test"),
                call("tank/vol@manual-test"),
                call("backup@manual-test"),
            ],
        )
        mock_log.assert_any_call("INFO: Snapshot created: tank/vol@manual-test")
        mock_log.assert_any_call("INFO: Snapshot created: backup@manual-test")
        self.assertNotIn(call("WARN: Created snapshot on 2 of 3 datasets"), mock_log.call_args_list)
        mock_refresh.assert_called_once_with(app)

    def test_multi_dialog_lists_dataset_count(self):
        da = self._import_under_mock()
        items = [
            {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem"},
            {"type": "dataset", "name": "tank/b", "zfs_type": "filesystem"},
        ]
        _app, mock_dialog, _log, _refresh, _zlm = self._run(da, items)

        self.assertEqual(mock_dialog.call_args.args[1], "Create Snapshots")

    def test_single_dialog_title_unchanged(self):
        da = self._import_under_mock()
        _app, mock_dialog, _log, _refresh, _zlm = self._run(
            da, [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem"}]
        )

        self.assertEqual(mock_dialog.call_args.args[1], "Create Snapshot")

    def test_partial_failure_continues_and_summarizes(self):
        da = self._import_under_mock()
        items = [
            {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem"},
            {"type": "dataset", "name": "tank/b", "zfs_type": "filesystem"},
            {"type": "dataset", "name": "tank/c", "zfs_type": "filesystem"},
        ]
        app, _dlg, mock_log, mock_refresh, _zlm = self._run(
            da, items, snapshot_results=[True, False, True]
        )

        self.assertEqual(app.ctx.zfs_repository.snapshot.call_count, 3)
        mock_log.assert_any_call("WARN: Error creating snapshot: tank/b@manual-test")
        mock_log.assert_any_call("INFO: Snapshot created: tank/c@manual-test")
        mock_log.assert_any_call("WARN: Created snapshot on 2 of 3 datasets")
        mock_refresh.assert_called_once_with(app)

    def test_all_failures_skip_refresh(self):
        da = self._import_under_mock()
        items = [
            {"type": "dataset", "name": "tank/a", "zfs_type": "filesystem"},
            {"type": "dataset", "name": "tank/b", "zfs_type": "filesystem"},
        ]
        _app, _dlg, mock_log, mock_refresh, _zlm = self._run(
            da, items, snapshot_results=[False, False]
        )

        mock_log.assert_any_call("WARN: Created snapshot on 0 of 2 datasets")
        mock_refresh.assert_not_called()

    def test_dialog_cancel_does_nothing(self):
        da = self._import_under_mock()
        app, _dlg, _log, mock_refresh, mock_zlm = self._run(
            da,
            [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem"}],
            response=da.Gtk.ResponseType.CANCEL,
        )

        app.ctx.zfs_repository.snapshot.assert_not_called()
        mock_zlm.lock.assert_not_called()
        mock_zlm.locks.assert_not_called()
        mock_refresh.assert_not_called()

    def test_invalid_name_aborts(self):
        da = self._import_under_mock()
        app, _dlg, mock_log, mock_refresh, _zlm = self._run(
            da,
            [{"type": "dataset", "name": "tank/a", "zfs_type": "filesystem"}],
            name="bad name",
        )

        mock_log.assert_called_once_with("WARN: Snapshot name cannot contain spaces or slashes")
        app.ctx.zfs_repository.snapshot.assert_not_called()
        mock_refresh.assert_not_called()

    def test_no_snapshot_capable_rows_warns(self):
        da = self._import_under_mock()
        items = [
            {"type": "snapshot", "name": "snap", "dataset": "tank/a"},
            {"type": "hold", "tag": "keep", "snapshot": "snap", "dataset": "tank/a"},
        ]
        app, mock_dialog, mock_log, mock_refresh, _zlm = self._run(da, items)

        mock_log.assert_called_once_with("WARN: Select one or more datasets to snapshot")
        mock_dialog.assert_not_called()
        app.ctx.zfs_repository.snapshot.assert_not_called()
        mock_refresh.assert_not_called()


class TestDeleteDatasetsRunner(unittest.TestCase):
    """_delete_datasets delegates to app.dataset_runner via BashStep."""

    def setUp(self):
        zlm._lock_refcounts.clear()

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def test_builds_bash_steps_per_dataset(self):
        da = self._import_under_mock()

        app = _make_app()
        datasets = [
            {"name": "tank/vm-100", "type": "dataset"},
            {"name": "tank/vm-200", "type": "dataset"},
        ]

        with _patch_module():
            _configure_dialog_ok(da)
            da._delete_datasets(app, datasets)

        steps = app.dataset_runner.set_steps.call_args[0][0]
        self.assertEqual(len(steps), 2)
        for step, expected_name in zip(steps, ["tank/vm-100", "tank/vm-200"]):
            self.assertIsInstance(step, BashStep)
            self.assertEqual(step.description, f"Destroy {expected_name}")
            self.assertFalse(step.is_rsync)
            self.assertFalse(step.fatal)
            self.assertEqual(step.command[0], "bash")
            self.assertEqual(step.command[1], "-c")
            self.assertIn(f'delfs "{expected_name}"', step.command[2])

    def test_starts_runner_with_on_complete_callback(self):
        da = self._import_under_mock()

        app = _make_app()
        datasets = [{"name": "tank/vm-100", "type": "dataset"}]

        with _patch_module():
            _configure_dialog_ok(da)
            da._delete_datasets(app, datasets)

        app.dataset_runner.set_steps.assert_called_once()
        runner_start_call = app.dataset_runner.start.call_args
        self.assertIn("on_complete", runner_start_call.kwargs)

    def test_refreshes_page_on_complete(self):
        da = self._import_under_mock()

        app = _make_app()
        datasets = [{"name": "tank/vm-100", "type": "dataset"}]

        with _patch_module():
            _configure_dialog_ok(da)
            da._delete_datasets(app, datasets)
            on_complete = app.dataset_runner.start.call_args.kwargs["on_complete"]
            on_complete(cancelled=False)
            patched_refresh = da.refresh_datasets_page

        patched_refresh.assert_called_once_with(app)

    def test_warns_when_tracker_missing(self):
        da = self._import_under_mock()

        app = _make_app()
        app.dataset_actions = None
        datasets = [{"name": "tank/vm-100", "type": "dataset"}]

        with _patch_module(), capture_logs() as logs:
            _configure_dialog_ok(da)
            da._delete_datasets(app, datasets)

        self.assertTrue(any("WARN: Dataset runner not available" in line for line in logs), logs)

    def test_warns_with_holder_detail_when_dataset_locked(self):
        da = self._import_under_mock()

        app = _make_app()
        datasets = [{"name": "tank/vm-100", "type": "dataset"}]
        holder = {
            "dataset": "tank/vm-100",
            "type": "write",
            "pid": 4321,
            "script": "zfsdailybackup",
            "acquired": "",
            "description": "daily backup",
        }

        with _patch_module():
            _configure_dialog_ok(da)
            da.zlm.check.return_value = False
            da.zlm.conflicting_lock_holders.return_value = [holder]
            da.zlm.format_lock_holders.return_value = (
                "held by dataset='tank/vm-100' type=write pid=4321 "
                "script='zfsdailybackup' description='daily backup'"
            )
            da._delete_datasets(app, datasets)
            patched_log_msg = da.log_msg

        patched_log_msg.assert_called_with(
            "WARN: cannot destroy tank/vm-100: dataset is locked by another operation "
            "(held by dataset='tank/vm-100' type=write pid=4321 "
            "script='zfsdailybackup' description='daily backup')"
        )
        app.dataset_runner.set_steps.assert_not_called()

    def test_runs_while_another_dataset_action_is_active(self):
        """No global gate: destroy starts even with another runner busy."""
        da = self._import_under_mock()

        busy_runner = MagicMock()
        busy_runner.running = True
        app = _make_app(runner=busy_runner)
        datasets = [{"name": "tank/vm-100", "type": "dataset"}]

        with _patch_module():
            _configure_dialog_ok(da)
            da._delete_datasets(app, datasets)

        app.dataset_runner.set_steps.assert_called_once()
        app.dataset_runner.start.assert_called_once()

    def test_does_nothing_when_dialog_cancelled(self):
        da = self._import_under_mock()

        app = _make_app()
        datasets = [{"name": "tank/vm-100", "type": "dataset"}]

        with _patch_module():
            _configure_dialog_cancel(da)
            da._delete_datasets(app, datasets)
            patched_refresh = da.refresh_datasets_page

        app.dataset_runner.set_steps.assert_not_called()
        app.dataset_runner.start.assert_not_called()
        patched_refresh.assert_not_called()

    def test_checks_lock_before_destroying(self):
        da = self._import_under_mock()

        app = _make_app()
        datasets = [
            {"name": "tank/vm-100", "type": "dataset"},
            {"name": "tank/vm-200", "type": "dataset"},
        ]

        with _patch_module():
            _configure_dialog_ok(da)
            da._delete_datasets(app, datasets)
            zlm_mock = da.zlm

        zlm_mock.check.assert_has_calls(
            [
                call("tank/vm-100", "x"),
                call("tank/vm-200", "x"),
            ]
        )

    def test_aborts_when_dataset_locked(self):
        da = self._import_under_mock()

        app = _make_app()
        datasets = [{"name": "tank/vm-100", "type": "dataset"}]

        with _patch_module():
            _configure_dialog_ok(da)
            da.zlm.check.return_value = False
            da.zlm.conflicting_lock_holders.return_value = []
            da._delete_datasets(app, datasets)
            patched_log_msg = da.log_msg

        patched_log_msg.assert_called_with(
            "WARN: cannot destroy tank/vm-100: dataset is locked by another operation"
        )
        app.dataset_runner.set_steps.assert_not_called()
        app.dataset_runner.start.assert_not_called()


class TestUnmount(unittest.TestCase):
    """on_datasets_unmount acquires a write lock before umount."""

    def setUp(self):
        zlm._lock_refcounts.clear()

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        return app

    def test_acquires_lock_before_umount(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "manual-2025-01-01",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tmp/mnt/tank_vm-100@manual-2025-01-01",
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

            mock_zlm.lock.assert_called_once_with(
                "tank/vm-100",
                "w",
                "umount snapshot tank/vm-100@manual-2025-01-01",
            )
            mock_subprocess.run.assert_called_once_with(
                ["sudo", "umount", "/tmp/mnt/tank_vm-100@manual-2025-01-01"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            mock_log.assert_any_call("VERB: Unmounted snapshot tank/vm-100@manual-2025-01-01")
            mock_refresh.assert_called_once_with(app)

    def test_logs_fatal_when_locked(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "manual-2025-01-01",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tmp/mnt/tank_vm-100@manual-2025-01-01",
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_zlm.lock.side_effect = RuntimeError(
                "conflict: cannot acquire w lock on tank/vm-100"
            )
            da.on_datasets_unmount(app)

            mock_zlm.lock.assert_called_once()
            mock_subprocess.run.assert_not_called()
            mock_log.assert_called_once_with(
                "FATAL: cannot unmount tank/vm-100@manual-2025-01-01: "
                "conflict: cannot acquire w lock on tank/vm-100"
            )

    def test_logs_fatal_when_umount_reports_busy(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "manual-2025-01-01",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tmp/mnt/tank_vm-100@manual-2025-01-01",
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=1, stderr="umount: target is busy"
            )
            da.on_datasets_unmount(app)

            mock_subprocess.run.assert_called_once()
            mock_log.assert_any_call(
                "FATAL: Snapshot tank/vm-100@manual-2025-01-01 is busy. "
                "Please close any file manager windows and try again."
            )

    def test_logs_fatal_when_umount_stderr_unrecognized(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "manual-2025-01-01",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tmp/mnt/tank_vm-100@manual-2025-01-01",
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=1, stderr="umount: /tmp/mnt/tank_vm-100@manual-2025-01-01: no such file"
            )
            da.on_datasets_unmount(app)

            mock_log.assert_any_call(
                "FATAL: Error unmounting tank/vm-100@manual-2025-01-01: "
                "umount: /tmp/mnt/tank_vm-100@manual-2025-01-01: no such file"
            )

    def test_unmounts_multiple_snapshots(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "manual-2025-01-01",
                        "mounted": True,
                    },
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "manual-2025-01-02",
                        "mounted": True,
                    },
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                side_effect=lambda ds, snap, repo=None: f"/tmp/mnt/{ds}@{snap}",
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

            self.assertEqual(mock_zlm.lock.call_count, 2)
            mock_log.assert_any_call("VERB: Unmounted snapshot tank/vm-100@manual-2025-01-01")
            mock_log.assert_any_call("VERB: Unmounted snapshot tank/vm-100@manual-2025-01-02")
            mock_refresh.assert_called_once_with(app)

    def test_skips_already_unmounted_items_when_unmounting(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "manual-2025-01-01",
                        "mounted": True,
                    },
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "manual-2025-01-02",
                        "mounted": False,
                    },
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                side_effect=lambda ds, snap, repo=None: f"/tmp/mnt/{ds}@{snap}",
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

            mock_zlm.lock.assert_called_once_with(
                "tank/vm-100",
                "w",
                "umount snapshot tank/vm-100@manual-2025-01-01",
            )
            mock_log.assert_any_call("VERB: Unmounted snapshot tank/vm-100@manual-2025-01-01")
            mock_refresh.assert_called_once_with(app)


class TestUnmountDataset(unittest.TestCase):
    """on_datasets_unmount handles filesystem datasets."""

    def setUp(self):
        zlm._lock_refcounts.clear()

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.get_property.return_value = "/tank/vm-100"
        return app

    def test_unmounts_filesystem_dataset(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

            mock_zlm.locks.assert_called_once_with("w", ["tank/vm-100"])
            mock_subprocess.run.assert_called_once_with(
                ["sudo", "zfs", "unmount", "tank/vm-100"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            mock_log.assert_any_call("VERB: Unmounted tank/vm-100")
            mock_refresh.assert_called_once_with(app)

    def test_fatal_when_unmount_stderr_unrecognized(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=False),
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=1,
                stderr="cannot unmount 'tank/vm-100': permission denied",
            )
            da.on_datasets_unmount(app)

            mock_log.assert_any_call(
                "FATAL: Error unmounting tank/vm-100: "
                "cannot unmount 'tank/vm-100': permission denied"
            )
            mock_refresh.assert_not_called()

    def test_stale_mounted_row_skips_unmount_when_live_listing_disagrees(self):
        # The page row said mounted, but the live listing (e.g. after a
        # failed pool export unmounted everything) says otherwise — the
        # requested state already holds, so no zfs unmount is attempted.
        da = self._import_under_mock()
        app = self._make_app()

        class _FakeRow:
            def __init__(self, name, mounted="yes", ds_type="filesystem"):
                self.name = name
                self.mounted = mounted
                self.ds_type = ds_type

        app.ctx.zfs_repository.list_datasets.return_value = [
            _FakeRow("tank/vm-100", mounted="no"),
        ]

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
        ):
            da.on_datasets_unmount(app)

            mock_subprocess.run.assert_not_called()
            mock_log.assert_any_call("VERB: tank/vm-100 was already unmounted")
            self.assertFalse(any("FATAL" in str(call) for call in mock_log.call_args_list))
            mock_refresh.assert_called_once_with(app)

    def test_not_currently_mounted_stderr_is_idempotent_success(self):
        # The live listing said mounted, but the kernel reports the target
        # as not currently mounted — goal state, not an error.
        da = self._import_under_mock()
        app = self._make_app()

        class _FakeRow:
            def __init__(self, name, mounted="yes", ds_type="filesystem"):
                self.name = name
                self.mounted = mounted
                self.ds_type = ds_type

        app.ctx.zfs_repository.list_datasets.return_value = [
            _FakeRow("tank/vm-100", mounted="yes"),
        ]

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=1,
                stderr="cannot unmount 'tank/vm-100': not currently mounted",
            )
            da.on_datasets_unmount(app)

            mock_log.assert_any_call("VERB: tank/vm-100 was already unmounted")
            self.assertFalse(any("FATAL" in str(call) for call in mock_log.call_args_list))
            mock_refresh.assert_called_once_with(app)

    def test_unmounts_descendants_before_parent(self):
        da = self._import_under_mock()
        app = self._make_app()

        class _FakeRow:
            def __init__(self, name, mounted="yes", ds_type="filesystem"):
                self.name = name
                self.mounted = mounted
                self.ds_type = ds_type

        app.ctx.zfs_repository.list_datasets.return_value = [
            _FakeRow("tank/vm-100"),
            _FakeRow("tank/vm-100/sub1"),
            _FakeRow("tank/vm-100/sub1/deep"),
        ]

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

            mock_zlm.locks.assert_called_once_with(
                "w",
                ["tank/vm-100/sub1/deep", "tank/vm-100/sub1", "tank/vm-100"],
            )
            self.assertEqual(mock_subprocess.run.call_count, 3)
            calls = [c.args[0] for c in mock_subprocess.run.call_args_list]
            self.assertEqual(
                calls,
                [
                    ["sudo", "zfs", "unmount", "tank/vm-100/sub1/deep"],
                    ["sudo", "zfs", "unmount", "tank/vm-100/sub1"],
                    ["sudo", "zfs", "unmount", "tank/vm-100"],
                ],
            )
            mock_log.assert_any_call("VERB: Unmounted tank/vm-100/sub1/deep")
            mock_log.assert_any_call("VERB: Unmounted tank/vm-100/sub1")
            mock_log.assert_any_call("VERB: Unmounted tank/vm-100")
            mock_refresh.assert_called_once_with(app)

    def test_unmount_recovers_orphaned_child_by_remounting_parents(self):
        da = self._import_under_mock()
        app = self._make_app()

        class _FakeRow:
            def __init__(self, name, mounted="yes", ds_type="filesystem"):
                self.name = name
                self.mounted = mounted
                self.ds_type = ds_type

        app.ctx.zfs_repository.list_datasets.return_value = [
            _FakeRow("tank/vm-100"),
            _FakeRow("tank/vm-100/sub1"),
            _FakeRow("tank/vm-100/sub1/deep"),
        ]

        def _prop(ds, prop):
            if prop == "mountpoint":
                return "/tank/vm-100"
            if prop == "mounted":
                # Only the pool root is unmounted; recovery remounts it.
                return "no" if ds == "tank" else "yes"
            return "on"  # canmount

        app.ctx.zfs_repository.get_property.side_effect = _prop

        def _result(returncode, stderr=""):
            return MagicMock(returncode=returncode, stderr=stderr)

        orphan_error = "cannot unmount '/tank/vm-100/sub1/deep': no such pool or dataset"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "mountpoint_unreachable", return_value=True),
        ):
            mock_subprocess.run.side_effect = [
                _result(1, orphan_error),  # orphaned child unmount fails
                _result(0),  # recovery remounts the pool root
                _result(0),  # orphaned child unmount retry succeeds
                _result(0),  # sub1 unmounts
                _result(0),  # vm-100 unmounts
            ]
            da.on_datasets_unmount(app)

            calls = [c.args[0] for c in mock_subprocess.run.call_args_list]
            self.assertEqual(
                calls,
                [
                    ["sudo", "zfs", "unmount", "tank/vm-100/sub1/deep"],
                    ["sudo", "zfs", "mount", "tank"],
                    ["sudo", "zfs", "unmount", "tank/vm-100/sub1/deep"],
                    ["sudo", "zfs", "unmount", "tank/vm-100/sub1"],
                    ["sudo", "zfs", "unmount", "tank/vm-100"],
                ],
            )
            mock_zlm.locks.assert_any_call(
                "w", ["tank/vm-100/sub1/deep", "tank/vm-100/sub1", "tank/vm-100"]
            )
            mock_zlm.locks.assert_any_call("w", ["tank", "tank/vm-100/sub1/deep"])
            mock_log.assert_any_call("INFO: Remounted tank to recover orphaned mount")
            mock_log.assert_any_call("VERB: Unmounted tank/vm-100/sub1/deep")
            mock_log.assert_any_call("VERB: Unmounted tank/vm-100/sub1")
            mock_log.assert_any_call("VERB: Unmounted tank/vm-100")
            mock_refresh.assert_called_once_with(app)

    def test_unmount_fatal_when_orphan_recovery_fails(self):
        da = self._import_under_mock()
        app = self._make_app()

        class _FakeRow:
            def __init__(self, name, mounted="yes", ds_type="filesystem"):
                self.name = name
                self.mounted = mounted
                self.ds_type = ds_type

        app.ctx.zfs_repository.list_datasets.return_value = [
            _FakeRow("tank/vm-100"),
            _FakeRow("tank/vm-100/sub1"),
            _FakeRow("tank/vm-100/sub1/deep"),
        ]

        def _prop(ds, prop):
            if prop == "mountpoint":
                return "/" + ds
            if prop == "mounted":
                return "no" if ds == "tank" else "yes"
            return "on"  # canmount

        app.ctx.zfs_repository.get_property.side_effect = _prop

        def _result(returncode, stderr=""):
            return MagicMock(returncode=returncode, stderr=stderr)

        orphan_error = "cannot unmount '/tank/vm-100/sub1/deep': no such pool or dataset"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=True),
        ):
            mock_subprocess.run.side_effect = [
                _result(1, orphan_error),  # orphaned child unmount fails
                _result(0),  # recovery remounts the pool root
                _result(1, orphan_error),  # retry still fails
                _result(0),  # restore: pool root layer detached again
            ]
            da.on_datasets_unmount(app)

            calls = [c.args[0] for c in mock_subprocess.run.call_args_list]
            self.assertEqual(
                calls,
                [
                    ["sudo", "zfs", "unmount", "tank/vm-100/sub1/deep"],
                    ["sudo", "zfs", "mount", "tank"],
                    ["sudo", "zfs", "unmount", "tank/vm-100/sub1/deep"],
                    ["sudo", "umount", "/tank"],
                ],
            )
            fatal_orphan = [
                c.args[0]
                for c in mock_log.call_args_list
                if c.args and "is unreachable" in c.args[0]
            ]
            self.assertTrue(fatal_orphan, "expected an unreachable-mount message")
            self.assertTrue(
                all(msg.startswith("FATAL:") for msg in fatal_orphan),
                f"unreachable-mount message must be FATAL: {fatal_orphan}",
            )
            # Actionable: names the path, carries ZFS's error, points at the repair.
            self.assertIn("/tank/vm-100/sub1/deep", fatal_orphan[0])
            self.assertIn(orphan_error, fatal_orphan[0])
            self.assertIn("Repair Mount Order", fatal_orphan[0])
            self.assertFalse(
                any("Unmounted tank/vm-100/sub1" in str(c) for c in mock_log.call_args_list)
            )
            mock_refresh.assert_not_called()

    def test_unmounts_pool_root_dataset(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.return_value = "/tank"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "pool",
                        "name": "tank",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

            mock_zlm.locks.assert_called_once_with("w", ["tank"])
            mock_subprocess.run.assert_called_once_with(
                ["sudo", "zfs", "unmount", "tank"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            mock_log.assert_any_call("VERB: Unmounted tank")
            mock_refresh.assert_called_once_with(app)

    def test_fatal_when_dataset_unmount_busy(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[(123, "bash")]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
            patch.object(da, "Gtk") as mock_gtk,
        ):
            da.on_datasets_unmount(app)

            mock_gtk.MessageDialog.assert_called_once()
            mock_subprocess.run.assert_not_called()
            mock_log.assert_any_call("FATAL: Dataset tank/vm-100 is busy; unmount aborted")
            mock_refresh.assert_not_called()


class TestMount(unittest.TestCase):
    """on_datasets_mount handles filesystems and snapshots."""

    def setUp(self):
        zlm._lock_refcounts.clear()

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        return app

    def test_mounts_filesystem_dataset(self):
        da = self._import_under_mock()
        app = self._make_app()

        def _mounted(ds, prop):
            return "yes" if ds == "tank" else "no"

        app.ctx.zfs_repository.get_property.side_effect = _mounted

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)

            mock_zlm.locks.assert_called_once_with("w", ["tank/vm-100"])
            mock_subprocess.run.assert_called_once_with(
                ["sudo", "zfs", "mount", "tank/vm-100"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            mock_log.assert_any_call("VERB: Mounted tank/vm-100")
            mock_refresh.assert_called_once_with(app)

    def test_mounts_pool_root_dataset(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.return_value = "no"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "pool",
                        "name": "tank",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)

            mock_zlm.locks.assert_called_once_with("w", ["tank"])
            mock_subprocess.run.assert_called_once_with(
                ["sudo", "zfs", "mount", "tank"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            mock_log.assert_any_call("VERB: Mounted tank")
            mock_refresh.assert_called_once_with(app)

    def test_mounts_unmounted_ancestors_before_target(self):
        da = self._import_under_mock()
        app = self._make_app()

        def _prop(ds, prop):
            if prop == "mounted":
                return "no"
            return "on"  # canmount

        app.ctx.zfs_repository.get_property.side_effect = _prop

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100/sub",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)

            mock_zlm.locks.assert_called_once_with("w", ["tank", "tank/vm-100", "tank/vm-100/sub"])
            calls = [c.args[0] for c in mock_subprocess.run.call_args_list]
            self.assertEqual(
                calls,
                [
                    ["sudo", "zfs", "mount", "tank"],
                    ["sudo", "zfs", "mount", "tank/vm-100"],
                    ["sudo", "zfs", "mount", "tank/vm-100/sub"],
                ],
            )
            mock_log.assert_any_call("VERB: Mounted tank")
            mock_log.assert_any_call("VERB: Mounted tank/vm-100")
            mock_log.assert_any_call("VERB: Mounted tank/vm-100/sub")
            mock_refresh.assert_called_once_with(app)

    def test_mount_skips_ancestor_with_canmount_off(self):
        da = self._import_under_mock()
        app = self._make_app()

        def _prop(ds, prop):
            if prop == "mounted":
                return "no"
            return "off" if ds == "tank/vm-100" else "on"  # canmount

        app.ctx.zfs_repository.get_property.side_effect = _prop

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100/sub",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)

            mock_zlm.locks.assert_called_once_with("w", ["tank", "tank/vm-100/sub"])
            calls = [c.args[0] for c in mock_subprocess.run.call_args_list]
            self.assertEqual(
                calls,
                [
                    ["sudo", "zfs", "mount", "tank"],
                    ["sudo", "zfs", "mount", "tank/vm-100/sub"],
                ],
            )
            mock_log.assert_any_call("INFO: Skipping tank/vm-100 (canmount=off)")
            mock_log.assert_any_call("VERB: Mounted tank")
            mock_log.assert_any_call("VERB: Mounted tank/vm-100/sub")
            mock_refresh.assert_called_once_with(app)

    # --- Mounting over mounted children (the stewie shape, 2026-12-06) ---

    @staticmethod
    def _gap_state(mountpoints=None):
        """get_property answers: every dataset unmounted, canmount=noauto, path mountpoints."""

        def _prop(ds, prop):
            if prop == "mountpoint":
                return (mountpoints or {}).get(ds, "/" + ds)
            if prop == "mounted":
                return "no"
            return "noauto"

        return _prop

    def _mount_pool_root(self, da, app, beneath, items=None, on_lock=None):
        """Run Mount with the children-beneath lookup answering *beneath*.

        *on_lock* runs when the write lock is acquired — the moment another
        operation's mounts become visible to this one.
        """
        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=items or [{"type": "pool", "name": "tank", "zfs_type": "filesystem"}],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "_warn_busy") as mock_warn,
            patch.object(da, "mounted_beneath", side_effect=beneath) as mock_beneath,
        ):
            if on_lock is not None:
                mock_zlm.locks.return_value.__enter__.side_effect = on_lock
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)
        return SimpleNamespace(
            refresh=mock_refresh,
            log=mock_log,
            run=mock_subprocess.run,
            locks=mock_zlm.locks,
            warn=mock_warn,
            beneath=mock_beneath,
        )

    def test_mount_refuses_over_reachable_children(self):
        # The pool root is canmount=noauto and unmounted, its children
        # mounted. Mounting the root would cover them, so Mount refuses and
        # names the Dashboard repair, which brings the children down first.
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = self._gap_state()
        children = [("tank/a", "/tank/a"), ("tank/b", "/tank/b")]
        seen = self._mount_pool_root(da, app, lambda mountpoint, **kwargs: children)
        seen.run.assert_not_called()
        seen.locks.assert_not_called()
        seen.refresh.assert_not_called()
        seen.beneath.assert_called_once_with("/tank", reachable_only=True)
        seen.log.assert_any_call(
            "WARN: Cannot mount tank: tank/a and tank/b are mounted beneath /tank; "
            "mounting it would cover them — use Repair Mount Order on the Dashboard"
        )
        seen.warn.assert_called_once_with(
            app,
            "Could not mount 1 selected item",
            "• tank: tank/a and tank/b are mounted beneath it; mounting it would cover "
            "them — use Repair Mount Order on the Dashboard",
        )

    def test_mount_rechecks_the_children_under_the_lock(self):
        # The write lock can wait for another operation. One that mounts a
        # child of the target meanwhile is caught by the check made under
        # the lock: the first check saw nothing, the mount is still refused.
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = self._gap_state()
        mounted = {"child": False}

        def beneath(mountpoint, **kwargs):
            return [("tank/a", "/tank/a")] if mounted["child"] else []

        seen = self._mount_pool_root(
            da, app, beneath, on_lock=lambda *args: mounted.update(child=True)
        )
        seen.run.assert_not_called()
        seen.locks.assert_called_once_with("w", ["tank"])
        self.assertEqual(seen.beneath.call_count, 2)
        seen.refresh.assert_not_called()
        seen.warn.assert_called_once_with(
            app,
            "Could not mount 1 selected item",
            "• tank: tank/a is mounted beneath it; mounting it would cover it — use "
            "Repair Mount Order on the Dashboard",
        )

    def test_mount_refuses_when_children_cannot_be_listed(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = self._gap_state()
        seen = self._mount_pool_root(da, app, lambda mountpoint, **kwargs: None)
        seen.run.assert_not_called()
        seen.warn.assert_called_once_with(
            app,
            "Could not mount 1 selected item",
            "• tank: could not verify that nothing is mounted beneath /tank",
        )

    def test_mount_proceeds_when_no_child_is_mounted(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = self._gap_state()
        seen = self._mount_pool_root(da, app, lambda mountpoint, **kwargs: [])
        seen.run.assert_called_once_with(
            ["sudo", "zfs", "mount", "tank"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        seen.warn.assert_not_called()
        seen.refresh.assert_called_once_with(app)

    def test_mount_guard_covers_the_ancestors_it_would_mount(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = self._gap_state()
        item = {"type": "dataset", "name": "tank/a/b", "zfs_type": "filesystem"}

        def beneath(mountpoint, **kwargs):
            return [("tank/x", "/tank/x")] if mountpoint == "/tank" else []

        seen = self._mount_pool_root(da, app, beneath, items=[item])
        seen.run.assert_not_called()
        reason = seen.warn.call_args.args[2]
        self.assertTrue(reason.startswith("• tank: tank/x is mounted beneath it"), reason)

    def test_mount_skips_guard_without_a_path_mountpoint(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.return_value = "no"  # not a path: legacy/none
        seen = self._mount_pool_root(da, app, lambda mountpoint, **kwargs: [])
        seen.beneath.assert_not_called()
        seen.run.assert_called_once()
        seen.warn.assert_not_called()

    def test_mount_skips_selected_dataset_with_canmount_off(self):
        da = self._import_under_mock()
        app = self._make_app()

        def _prop(ds, prop):
            if prop == "mounted":
                return "no"
            return "off"  # canmount

        app.ctx.zfs_repository.get_property.side_effect = _prop

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/nomount",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)

            mock_log.assert_any_call("INFO: Skipping tank/nomount (canmount=off)")
            mock_subprocess.run.assert_not_called()
            mock_zlm.locks.assert_not_called()
            mock_refresh.assert_not_called()

    def test_warns_when_filesystem_mount_fails(self):
        da = self._import_under_mock()
        app = self._make_app()

        def _mounted(ds, prop):
            return "yes" if ds == "tank" else "no"

        app.ctx.zfs_repository.get_property.side_effect = _mounted

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=1, stderr="cannot mount 'tank/vm-100': mountpoint or dataset is busy"
            )
            da.on_datasets_mount(app)

            mock_log.assert_any_call(
                "WARN: Error mounting tank/vm-100: cannot mount 'tank/vm-100': "
                "mountpoint or dataset is busy"
            )
            mock_refresh.assert_not_called()

    def test_warns_when_filesystem_mount_lock_conflicts(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.return_value = "no"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_zlm.locks.side_effect = RuntimeError(
                "conflict: cannot acquire w lock on tank/vm-100"
            )
            da.on_datasets_mount(app)

            mock_zlm.locks.assert_called_once_with("w", ["tank", "tank/vm-100"])
            mock_subprocess.run.assert_not_called()
            mock_log.assert_called_once_with(
                "WARN: cannot mount tank/vm-100: conflict: cannot acquire w lock on tank/vm-100"
            )
            mock_refresh.assert_not_called()

    def test_lock_conflict_shows_warning_dialog_naming_holder(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.return_value = "no"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da.Gtk, "MessageDialog") as mock_dialog,
        ):
            mock_zlm.locks.side_effect = RuntimeError(
                "conflict: cannot acquire w lock on tank/vm-100"
            )
            mock_zlm.conflicting_lock_holders.return_value = [
                {
                    "dataset": "tank",
                    "type": "write",
                    "pid": 4242,
                    "script": "bash",
                    "acquired": "2026-10-29T13:41:52-04:00",
                    "description": "send-receive dest: temp -> tank",
                }
            ]
            da.on_datasets_mount(app)

            mock_subprocess.run.assert_not_called()
            mock_refresh.assert_not_called()
            mock_dialog.assert_called_once()
            title = mock_dialog.call_args.kwargs["text"]
            self.assertEqual(title, "Could not mount 1 selected item")
            detail = mock_dialog.return_value.format_secondary_text.call_args.args[0]
            self.assertIn("blocked by a write lock on tank", detail)
            self.assertIn("send-receive dest: temp -> tank", detail)
            # pid/script noise stays in the WARN log line, not the dialog.
            self.assertNotIn("pid=4242", detail)

    def test_lock_conflict_dialog_falls_back_to_exception_text(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.return_value = "no"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da.Gtk, "MessageDialog") as mock_dialog,
        ):
            mock_zlm.locks.side_effect = RuntimeError(
                "conflict: cannot acquire w lock on tank/vm-100"
            )
            mock_zlm.conflicting_lock_holders.return_value = []
            da.on_datasets_mount(app)

            mock_dialog.assert_called_once()
            detail = mock_dialog.return_value.format_secondary_text.call_args.args[0]
            self.assertIn("conflict: cannot acquire w lock on tank/vm-100", detail)

    def test_already_mounted_live_state_refreshes_without_dialog(self):
        """A stale unmounted row that is really mounted refreshes silently."""
        da = self._import_under_mock()
        app = self._make_app()

        def _prop(ds, prop):
            return "yes" if prop == "mounted" else "on"

        app.ctx.zfs_repository.get_property.side_effect = _prop

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da.Gtk, "MessageDialog") as mock_dialog,
        ):
            da.on_datasets_mount(app)

            mock_subprocess.run.assert_not_called()
            mock_zlm.locks.assert_not_called()
            mock_refresh.assert_called_once_with(app)
            mock_dialog.assert_not_called()

    def test_mixed_selection_mounts_free_and_reports_fenced(self):
        da = self._import_under_mock()
        app = self._make_app()

        def _prop(ds, prop):
            if prop == "mounted":
                return "yes" if ds == "tank" else "no"
            return "on"

        app.ctx.zfs_repository.get_property.side_effect = _prop

        def _locks(lock_type, targets):
            if any("busy" in t for t in targets):
                raise RuntimeError(f"conflict: cannot acquire w lock on {targets[-1]}")
            return MagicMock()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/free",
                        "zfs_type": "filesystem",
                        "mounted": False,
                    },
                    {
                        "type": "dataset",
                        "name": "tank/busy",
                        "zfs_type": "filesystem",
                        "mounted": False,
                    },
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da.Gtk, "MessageDialog") as mock_dialog,
        ):
            mock_zlm.locks.side_effect = _locks
            mock_zlm.conflicting_lock_holders.return_value = []
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)

            mock_subprocess.run.assert_called_once_with(
                ["sudo", "zfs", "mount", "tank/free"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            mock_refresh.assert_called_once_with(app)
            mock_dialog.assert_called_once()
            title = mock_dialog.call_args.kwargs["text"]
            self.assertEqual(title, "Could not mount 1 selected item")
            detail = mock_dialog.return_value.format_secondary_text.call_args.args[0]
            self.assertIn("tank/busy", detail)
            self.assertNotIn("tank/free", detail)

    def test_canmount_off_in_batch_is_reported_in_dialog(self):
        da = self._import_under_mock()
        app = self._make_app()

        def _prop(ds, prop):
            return "off" if prop == "canmount" and ds == "tank/nomount" else "no"

        app.ctx.zfs_repository.get_property.side_effect = _prop

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/nomount",
                        "zfs_type": "filesystem",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da.Gtk, "MessageDialog") as mock_dialog,
        ):
            da.on_datasets_mount(app)

            mock_subprocess.run.assert_not_called()
            mock_zlm.locks.assert_not_called()
            mock_refresh.assert_not_called()
            mock_dialog.assert_called_once()
            detail = mock_dialog.return_value.format_secondary_text.call_args.args[0]
            self.assertIn("tank/nomount: canmount=off", detail)

    def test_mounts_snapshot_by_auto_mount_path(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[{"type": "snapshot", "dataset": "tank/vm-100", "name": "snap1"}],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess"),
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "get_mounted_snapshots", return_value={"tank/vm-100@snap1"}),
            patch.object(da.os.path, "isdir", return_value=True),
            patch.object(da.os, "listdir", return_value=[]) as mock_listdir,
        ):
            app.ctx.zfs_repository.get_property.side_effect = ["yes", "yes"]
            da.on_datasets_mount(app)

            mock_create_dialog.assert_not_called()
            mock_zlm.lock.assert_called_once_with(
                "tank/vm-100", "r", "mount snapshot tank/vm-100@snap1"
            )
            mock_listdir.assert_called_once_with("/tank/vm-100/.zfs/snapshot/snap1")
            mock_log.assert_any_call("VERB: Mounted snapshot tank/vm-100@snap1")
            mock_refresh.assert_called_once_with(app)

    def test_mount_volume_snapshot_attaches_through_a_loop_device(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = None
        repo.wait_for_device.return_value = True
        repo.loop_attach.return_value = "/dev/loop1"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100-disk-0",
                        "name": "snap1",
                        "parent_type": "volume",
                        "zfs_type": "snapshot",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(da, "get_snapshot_mountpoint") as mock_mountpoint,
            # A MagicMock store walked by the real lookup never ends.
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()) as mock_find,
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "expose_volume_snapshots", return_value=None) as mock_expose,
            patch.object(da, "zlm") as mock_zlm,
        ):
            da.on_datasets_mount(app)

        mock_zlm.lock.assert_called_once_with(
            "tank/vm-100-disk-0", "w", "loop-mount tank/vm-100-disk-0@snap1"
        )
        mock_expose.assert_called_once_with(repo, "tank/vm-100-disk-0")
        repo.wait_for_device.assert_called_once_with(
            "/dev/zvol/tank/vm-100-disk-0@snap1", 10.0, 0.1
        )
        repo.loop_attach.assert_called_once_with("/dev/zvol/tank/vm-100-disk-0@snap1")
        mock_find.assert_called_once_with(app.datasets_store, "tank/vm-100-disk-0@snap1")
        mock_reload.assert_called_once()
        mock_log.assert_any_call(
            "INFO: Attached tank/vm-100-disk-0@snap1 to read-only loop device /dev/loop1"
        )
        # A volume-parent snapshot has no .zfs path and needs no parent-mount
        # offer, so the dialog must never appear for it.
        mock_mountpoint.assert_not_called()
        mock_create_dialog.assert_not_called()
        mock_refresh.assert_called_once_with(app)

    def test_mounts_multiple_snapshots(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    },
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap2",
                        "mounted": False,
                    },
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                side_effect=lambda ds, snap, repo=None: f"/{ds}/.zfs/snapshot/{snap}",
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess"),
            patch.object(da, "zlm") as mock_zlm,
            patch.object(
                da,
                "get_mounted_snapshots",
                return_value={"tank/vm-100@snap1", "tank/vm-100@snap2"},
            ),
            patch.object(da.os.path, "isdir", return_value=True),
            patch.object(da.os, "listdir", return_value=[]),
        ):
            app.ctx.zfs_repository.get_property.return_value = "yes"
            da.on_datasets_mount(app)

            self.assertEqual(mock_zlm.lock.call_count, 2)
            mock_log.assert_any_call("VERB: Mounted snapshot tank/vm-100@snap1")
            mock_log.assert_any_call("VERB: Mounted snapshot tank/vm-100@snap2")
            mock_refresh.assert_called_once_with(app)

    def test_skips_already_mounted_items_when_mounting(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": True,
                    },
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap2",
                        "mounted": False,
                    },
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                side_effect=lambda ds, snap, repo=None: f"/{ds}/.zfs/snapshot/{snap}",
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess"),
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "get_mounted_snapshots", return_value={"tank/vm-100@snap2"}),
            patch.object(da.os.path, "isdir", return_value=True),
            patch.object(da.os, "listdir", return_value=[]),
        ):
            app.ctx.zfs_repository.get_property.return_value = "yes"
            da.on_datasets_mount(app)

            mock_zlm.lock.assert_called_once_with(
                "tank/vm-100", "r", "mount snapshot tank/vm-100@snap2"
            )
            mock_log.assert_any_call("VERB: Mounted snapshot tank/vm-100@snap2")
            mock_refresh.assert_called_once_with(app)

    def test_warns_when_snapshot_parent_not_mounted(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "add_scrolled_text_view"),
            patch.object(da.os, "listdir") as mock_listdir,
        ):
            app.ctx.zfs_repository.get_property.return_value = "no"
            mock_create_dialog.return_value.run.return_value = da.Gtk.ResponseType.CANCEL
            da.on_datasets_mount(app)

            mock_log.assert_any_call(
                "WARN: Cannot mount tank/vm-100@snap1: parent dataset "
                "tank/vm-100 is not mounted. Mount the parent first."
            )
            mock_zlm.lock.assert_called_once_with(
                "tank/vm-100", "r", "mount snapshot tank/vm-100@snap1"
            )
            mock_zlm.locks.assert_not_called()
            mock_subprocess.run.assert_not_called()
            mock_listdir.assert_not_called()

    def test_warns_when_snapshot_does_not_mount(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[{"type": "snapshot", "dataset": "tank/vm-100", "name": "snap1"}],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_mounted_states") as mock_update,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess"),
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "get_mounted_snapshots", return_value=set()),
            patch.object(da.os.path, "isdir", return_value=True),
            patch.object(da.os, "listdir", return_value=[]),
        ):
            app.ctx.zfs_repository.get_property.return_value = "yes"
            da.on_datasets_mount(app)

            mock_zlm.lock.assert_called_once_with(
                "tank/vm-100", "r", "mount snapshot tank/vm-100@snap1"
            )
            mock_log.assert_any_call(
                "WARN: Cannot mount tank/vm-100@snap1: snapshot did not automount. "
                "Verify the parent dataset is healthy and try again."
            )
            self.assertNotIn(
                call("VERB: Mounted snapshot tank/vm-100@snap1"), mock_log.call_args_list
            )
            mock_update.assert_not_called()

    def test_warns_when_snapshot_parent_mountpoint_missing(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da.os.path, "isdir", return_value=False),
        ):
            app.ctx.zfs_repository.get_property.return_value = "yes"
            da.on_datasets_mount(app)

            mock_log.assert_any_call(
                "WARN: Cannot mount tank/vm-100@snap1: parent mountpoint "
                "/tank/vm-100 is missing. A child dataset was "
                "mounted before its parent; remount the parent dataset "
                "to restore access."
            )
            mock_zlm.lock.assert_called_once()

    def test_warns_when_snapshot_automount_fails(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "get_mounted_snapshots", return_value=set()),
            patch.object(da.os.path, "isdir", return_value=True),
            patch.object(da.os, "listdir", return_value=[]),
        ):
            app.ctx.zfs_repository.get_property.return_value = "yes"
            da.on_datasets_mount(app)

            mock_log.assert_any_call(
                "WARN: Cannot mount tank/vm-100@snap1: snapshot did not automount. "
                "Verify the parent dataset is healthy and try again."
            )
            mock_zlm.lock.assert_called_once()

    def test_warns_when_snapshot_mountpoint_resolution_fails(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[{"type": "snapshot", "dataset": "tank/vm-100", "name": "snap1"}],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                side_effect=FileNotFoundError("no such snapshot path"),
            ),
            patch.object(da, "update_ds_button_sensitivity"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "add_scrolled_text_view"),
        ):
            mock_create_dialog.return_value.run.return_value = da.Gtk.ResponseType.CANCEL
            da.on_datasets_mount(app)

            mock_log.assert_called_once_with(
                "WARN: Error mounting snapshot tank/vm-100@snap1: no such snapshot path"
            )

    def test_warns_when_snapshot_path_not_accessible(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[{"type": "snapshot", "dataset": "tank/vm-100", "name": "snap1"}],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_mounted_states") as mock_update,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da.os.path, "isdir", return_value=True),
            patch.object(da.os, "listdir", side_effect=FileNotFoundError("no such file")),
        ):
            app.ctx.zfs_repository.get_property.return_value = "yes"
            da.on_datasets_mount(app)

            mock_log.assert_any_call(
                "WARN: Cannot mount tank/vm-100@snap1: snapshot path "
                "/tank/vm-100/.zfs/snapshot/snap1 is not accessible."
            )
            mock_update.assert_not_called()

    def test_offer_mounts_unmounted_parents_then_snapshot(self):
        da = self._import_under_mock()
        app = self._make_app()

        mounted = {"tank": "no", "tank/vm-100": "no"}

        def _prop(ds, prop):
            if prop == "canmount":
                return "on"
            return mounted[ds]

        app.ctx.zfs_repository.get_property.side_effect = _prop

        def _mount_zfs(cmd, **kwargs):
            mounted[cmd[-1]] = "yes"
            return MagicMock(returncode=0, stderr="")

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "add_scrolled_text_view"),
            patch.object(da, "get_mounted_snapshots", return_value={"tank/vm-100@snap1"}),
            patch.object(da.os.path, "isdir", return_value=True),
            patch.object(da.os, "listdir", return_value=[]) as mock_listdir,
        ):
            mock_subprocess.run.side_effect = _mount_zfs
            mock_create_dialog.return_value.run.return_value = da.Gtk.ResponseType.OK
            da.on_datasets_mount(app)

            mock_zlm.locks.assert_called_once_with("w", ["tank", "tank/vm-100"])
            calls = [c.args[0] for c in mock_subprocess.run.call_args_list]
            self.assertEqual(
                calls,
                [
                    ["sudo", "zfs", "mount", "tank"],
                    ["sudo", "zfs", "mount", "tank/vm-100"],
                ],
            )
            mock_log.assert_any_call("VERB: Mounted tank")
            mock_log.assert_any_call("VERB: Mounted tank/vm-100")
            mock_listdir.assert_called_once_with("/tank/vm-100/.zfs/snapshot/snap1")
            mock_log.assert_any_call("VERB: Mounted snapshot tank/vm-100@snap1")
            mock_refresh.assert_called_once_with(app)

    def test_parent_mount_refuses_over_reachable_children(self):
        # The snapshot's parent chain holds an unmounted dataset with a
        # mounted child beneath it. Mounting the chain would cover that
        # child, so the offer's mount is refused and the snapshot then
        # reports its parent as unmounted.
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = lambda ds, prop: (
            "/" + ds if prop == "mountpoint" else "no"
        )
        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "add_scrolled_text_view"),
            patch.object(da, "_warn_busy") as mock_warn,
            patch.object(da, "mounted_beneath", return_value=[("tank/x", "/tank/x")]),
        ):
            mock_create_dialog.return_value.run.return_value = da.Gtk.ResponseType.OK
            da.on_datasets_mount(app)

        mock_subprocess.run.assert_not_called()
        titles = [c.args[1] for c in mock_warn.call_args_list]
        self.assertEqual(
            titles, ["Could not mount parent dataset(s)", "Could not mount 1 selected item"]
        )
        parents_detail = mock_warn.call_args_list[0].args[2]
        self.assertIn(
            "tank: tank/x is mounted beneath it; mounting it would cover it", parents_detail
        )
        mock_log.assert_any_call(
            "WARN: Not all parent datasets mounted; selected snapshots "
            "that remain blocked will report warnings below."
        )

    def test_parent_mount_dialog_lists_datasets_and_snapshots(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(da, "get_snapshot_mountpoint"),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "add_scrolled_text_view") as mock_text_view,
        ):

            def _prop(ds, prop):
                return "on" if prop == "canmount" else "no"

            app.ctx.zfs_repository.get_property.side_effect = _prop
            mock_create_dialog.return_value.run.return_value = da.Gtk.ResponseType.CANCEL
            da.on_datasets_mount(app)

            mock_create_dialog.assert_called_once_with(
                "Mount Snapshot(s)",
                app,
                [
                    ("Cancel", da.Gtk.ResponseType.CANCEL),
                    ("Mount All", da.Gtk.ResponseType.OK),
                ],
            )
            body = mock_text_view.call_args[0][1]
            self.assertEqual(
                body,
                "Parent datasets to mount:\n"
                "\n"
                "  tank\n"
                "  tank/vm-100\n"
                "\n"
                "Snapshot(s) to mount after:\n"
                "\n"
                "  tank/vm-100@snap1",
            )
            self.assertEqual(mock_text_view.call_args[1]["min_height"], 150)

    def test_parent_mount_failure_shows_warning_dialog(self):
        """A refused parent-mount batch is reported, not silently dropped."""
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(da, "get_snapshot_mountpoint"),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess"),
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "add_scrolled_text_view"),
            patch.object(da.Gtk, "MessageDialog") as mock_dialog,
        ):

            def _prop(ds, prop):
                return "on" if prop == "canmount" else "no"

            app.ctx.zfs_repository.get_property.side_effect = _prop
            mock_create_dialog.return_value.run.return_value = da.Gtk.ResponseType.OK
            mock_zlm.locks.side_effect = RuntimeError("conflict: cannot acquire w lock on tank")
            mock_zlm.conflicting_lock_holders.return_value = []
            da.on_datasets_mount(app)

            # The refused parent batch warns first; the still-blocked snapshot
            # then reports its own refusal in the batch dialog.
            self.assertEqual(mock_dialog.call_count, 2)
            titles = [c.kwargs["text"] for c in mock_dialog.call_args_list]
            self.assertEqual(titles[0], "Could not mount parent dataset(s)")
            self.assertEqual(titles[1], "Could not mount 1 selected item")
            parent_detail = mock_dialog.return_value.format_secondary_text.call_args_list[0].args[0]
            self.assertIn("conflict: cannot acquire w lock on tank", parent_detail)
            mock_log.assert_any_call(
                "WARN: Not all parent datasets mounted; selected snapshots "
                "that remain blocked will report warnings below."
            )

    def test_mounts_shared_parent_once_for_multiple_snapshots(self):
        da = self._import_under_mock()
        app = self._make_app()

        mounted = {"tank": "no", "tank/vm-100": "no"}

        def _prop(ds, prop):
            if prop == "canmount":
                return "on"
            return mounted[ds]

        app.ctx.zfs_repository.get_property.side_effect = _prop

        def _mount_zfs(cmd, **kwargs):
            mounted[cmd[-1]] = "yes"
            return MagicMock(returncode=0, stderr="")

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    },
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap2",
                        "mounted": False,
                    },
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                side_effect=lambda ds, snap, repo=None: f"/{ds}/.zfs/snapshot/{snap}",
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "add_scrolled_text_view"),
            patch.object(
                da,
                "get_mounted_snapshots",
                return_value={"tank/vm-100@snap1", "tank/vm-100@snap2"},
            ),
            patch.object(da.os.path, "isdir", return_value=True),
            patch.object(da.os, "listdir", return_value=[]) as mock_listdir,
        ):
            mock_subprocess.run.side_effect = _mount_zfs
            mock_create_dialog.return_value.run.return_value = da.Gtk.ResponseType.OK
            da.on_datasets_mount(app)

            mock_create_dialog.assert_called_once()
            mock_zlm.locks.assert_called_once_with("w", ["tank", "tank/vm-100"])
            calls = [c.args[0] for c in mock_subprocess.run.call_args_list]
            self.assertEqual(
                calls,
                [
                    ["sudo", "zfs", "mount", "tank"],
                    ["sudo", "zfs", "mount", "tank/vm-100"],
                ],
            )
            mock_log.assert_any_call("VERB: Mounted snapshot tank/vm-100@snap1")
            mock_log.assert_any_call("VERB: Mounted snapshot tank/vm-100@snap2")
            self.assertEqual(mock_listdir.call_count, 2)
            mock_refresh.assert_called_once_with(app)

    def test_no_offer_when_parent_canmount_off(self):
        da = self._import_under_mock()
        app = self._make_app()

        def _prop(ds, prop):
            return "off" if prop == "canmount" else "no"

        app.ctx.zfs_repository.get_property.side_effect = _prop

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da.os, "listdir") as mock_listdir,
        ):
            da.on_datasets_mount(app)

            mock_create_dialog.assert_not_called()
            mock_log.assert_any_call(
                "WARN: Cannot mount tank/vm-100@snap1: parent dataset "
                "tank/vm-100 is not mounted. Mount the parent first."
            )
            mock_listdir.assert_not_called()

    def test_parent_mount_failure_warns_per_snapshot(self):
        da = self._import_under_mock()
        app = self._make_app()

        def _prop(ds, prop):
            return "on" if prop == "canmount" else "no"

        app.ctx.zfs_repository.get_property.side_effect = _prop

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "snapshot",
                        "dataset": "tank/vm-100",
                        "name": "snap1",
                        "mounted": False,
                    }
                ],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
            patch.object(da, "create_dialog") as mock_create_dialog,
            patch.object(da, "add_scrolled_text_view"),
            patch.object(da.os, "listdir") as mock_listdir,
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=1, stderr="cannot mount 'tank': mountpoint or dataset is busy"
            )
            mock_create_dialog.return_value.run.return_value = da.Gtk.ResponseType.OK
            da.on_datasets_mount(app)

            mock_subprocess.run.assert_called_once_with(
                ["sudo", "zfs", "mount", "tank"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            mock_log.assert_any_call(
                "WARN: Error mounting tank: cannot mount 'tank': mountpoint or dataset is busy"
            )
            mock_log.assert_any_call(
                "WARN: Not all parent datasets mounted; selected snapshots "
                "that remain blocked will report warnings below."
            )
            mock_log.assert_any_call(
                "WARN: Cannot mount tank/vm-100@snap1: parent dataset "
                "tank/vm-100 is not mounted. Mount the parent first."
            )
            mock_listdir.assert_not_called()
            mock_refresh.assert_not_called()


class TestBrowse(unittest.TestCase):
    """on_datasets_browse opens filesystems and snapshots."""

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        return app

    def test_opens_filesystem_mountpoint(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da.os.path, "isdir", return_value=True),
        ):
            app.ctx.zfs_repository.get_property.side_effect = lambda dataset, prop: {
                "mountpoint": "/tank/vm-100",
                "mounted": "yes",
            }[prop]
            da.on_datasets_browse(app)

            mock_subprocess.Popen.assert_called_once_with(["xdg-open", "/tank/vm-100"])
            mock_log.assert_any_call("VERB: Opened /tank/vm-100")

    def test_opens_pool_root_mountpoint(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "pool",
                        "name": "tank",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da.os.path, "isdir", return_value=True),
        ):
            app.ctx.zfs_repository.get_property.side_effect = lambda dataset, prop: {
                "mountpoint": "/tank",
                "mounted": "yes",
            }[prop]
            da.on_datasets_browse(app)

            mock_subprocess.Popen.assert_called_once_with(["xdg-open", "/tank"])
            mock_log.assert_any_call("VERB: Opened /tank")

    def test_browses_snapshot_via_zfs_path(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[{"type": "snapshot", "dataset": "tank/vm-100", "name": "snap1"}],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "update_ds_button_sensitivity") as mock_update,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da.os.path, "isdir", return_value=True),
        ):
            app.ctx.zfs_repository.get_property.return_value = "yes"
            da.on_datasets_browse(app)

            mock_subprocess.Popen.assert_called_once_with(
                ["xdg-open", "/tank/vm-100/.zfs/snapshot/snap1"]
            )
            mock_log.assert_any_call("VERB: Browsing snapshot tank/vm-100@snap1")
            mock_update.assert_called_once_with(app)

    def test_refuses_unmounted_filesystem(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da.os.path, "isdir", return_value=True),
        ):
            app.ctx.zfs_repository.get_property.side_effect = lambda dataset, prop: {
                "mountpoint": "/tank/vm-100",
                "mounted": "no",
            }[prop]
            da.on_datasets_browse(app)

            mock_subprocess.Popen.assert_not_called()
            mock_log.assert_any_call(
                "WARN: Cannot browse tank/vm-100: it is not mounted. Mount it first, then browse."
            )

    def test_refuses_unreachable_mountpoint(self):
        """mounted=yes but the path is missing: the orphaned-mount browse bug."""
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/vm-100",
                        "zfs_type": "filesystem",
                    }
                ],
            ),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da.os.path, "isdir", return_value=False),
        ):
            app.ctx.zfs_repository.get_property.side_effect = lambda dataset, prop: {
                "mountpoint": "/tank/vm-100",
                "mounted": "yes",
            }[prop]
            da.on_datasets_browse(app)

            mock_subprocess.Popen.assert_not_called()
            warning = "".join(str(c) for c in mock_log.call_args_list if "WARN" in str(c))
            self.assertIn("Cannot browse tank/vm-100: /tank/vm-100 is not reachable", warning)
            self.assertIn("orphaned or shadowed mount", warning)
            self.assertIn("Run Repair Mount Order from the Dashboard", warning)

    def test_refuses_snapshot_with_unmounted_parent(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[{"type": "snapshot", "dataset": "tank/vm-100", "name": "snap1"}],
            ),
            patch.object(da, "get_snapshot_mountpoint") as mock_snap_path,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            app.ctx.zfs_repository.get_property.return_value = "no"
            da.on_datasets_browse(app)

            mock_snap_path.assert_not_called()
            mock_subprocess.Popen.assert_not_called()
            mock_log.assert_any_call(
                "WARN: Cannot browse tank/vm-100@snap1: parent dataset "
                "tank/vm-100 is not mounted. Mount the parent first."
            )

    def test_refuses_snapshot_unreachable_path(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[{"type": "snapshot", "dataset": "tank/vm-100", "name": "snap1"}],
            ),
            patch.object(
                da,
                "get_snapshot_mountpoint",
                return_value="/tank/vm-100/.zfs/snapshot/snap1",
            ),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da.os.path, "isdir", return_value=False),
        ):
            app.ctx.zfs_repository.get_property.return_value = "yes"
            da.on_datasets_browse(app)

            mock_subprocess.Popen.assert_not_called()
            warning = "".join(str(c) for c in mock_log.call_args_list if "WARN" in str(c))
            self.assertIn("Cannot browse tank/vm-100@snap1", warning)
            self.assertIn("Run Repair Mount Order from the Dashboard", warning)


class TestDeleteSnapshots(unittest.TestCase):
    """_delete_snapshots releases selected holds before deleting snapshots."""

    def setUp(self):
        zlm._lock_refcounts.clear()

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def test_releases_selected_holds_then_deletes(self):
        da = self._import_under_mock()
        app = _make_app()
        snap = {"dataset": "tank/vm-100", "name": "snap-1", "type": "snapshot"}
        hold = {"dataset": "tank/vm-100", "snapshot": "snap-1", "tag": "keep"}
        app.ctx.zfs_repository.list_holds.return_value = [
            MagicMock(snapshot="tank/vm-100@snap-1", tag="keep")
        ]
        app.ctx.zfs_repository.release.return_value = True
        app.ctx.zfs_repository.destroy.return_value = True

        with _patch_module(), patch.object(da, "_confirm_yes_no", return_value=True):
            da._delete_snapshots(app, [snap], selected_holds=[hold])
            patched_log = da.log_msg

        app.ctx.zfs_repository.release.assert_called_once_with("keep", "tank/vm-100@snap-1")
        app.ctx.zfs_repository.destroy.assert_called_once_with("tank/vm-100@snap-1")
        patched_log.assert_any_call("INFO: Released 'keep' on tank/vm-100@snap-1")
        patched_log.assert_any_call("INFO: Deleted: tank/vm-100@snap-1")

    def test_aborts_when_unselected_hold_exists(self):
        da = self._import_under_mock()
        app = _make_app()
        snap = {"dataset": "tank/vm-100", "name": "snap-1", "type": "snapshot"}
        hold = {"dataset": "tank/vm-100", "snapshot": "snap-1", "tag": "keep"}
        app.ctx.zfs_repository.list_holds.return_value = [
            MagicMock(snapshot="tank/vm-100@snap-1", tag="keep"),
            MagicMock(snapshot="tank/vm-100@snap-1", tag="other"),
        ]

        with _patch_module(), patch.object(da, "_confirm_yes_no", return_value=True):
            da._delete_snapshots(app, [snap], selected_holds=[hold])
            patched_log = da.log_msg

        app.ctx.zfs_repository.release.assert_not_called()
        app.ctx.zfs_repository.destroy.assert_not_called()
        warning = patched_log.call_args[0][0]
        self.assertIn("tank/vm-100@snap-1", warning)
        self.assertIn("other", warning)

    def test_aborts_when_holds_exist_and_none_selected(self):
        da = self._import_under_mock()
        app = _make_app()
        snap = {"dataset": "tank/vm-100", "name": "snap-1", "type": "snapshot"}
        app.ctx.zfs_repository.list_holds.return_value = [
            MagicMock(snapshot="tank/vm-100@snap-1", tag="keep"),
        ]

        with _patch_module():
            da._delete_snapshots(app, [snap])
            patched_log = da.log_msg

        app.ctx.zfs_repository.release.assert_not_called()
        app.ctx.zfs_repository.destroy.assert_not_called()
        warning = patched_log.call_args[0][0]
        self.assertIn("tank/vm-100@snap-1", warning)
        self.assertIn("keep", warning)

    def test_deletes_snapshot_and_releases_holds_on_other_snapshots(self):
        da = self._import_under_mock()
        app = _make_app()
        snap = {"dataset": "tank/vm-100", "name": "snap-1", "type": "snapshot"}
        hold = {"dataset": "tank/vm-100", "snapshot": "snap-2", "tag": "keep"}
        app.ctx.zfs_repository.list_holds.return_value = []
        app.ctx.zfs_repository.release.return_value = True
        app.ctx.zfs_repository.destroy.return_value = True

        with _patch_module(), patch.object(da, "_confirm_yes_no", return_value=True):
            da._delete_snapshots(app, [snap], selected_holds=[hold])

        app.ctx.zfs_repository.release.assert_called_once_with("keep", "tank/vm-100@snap-2")
        app.ctx.zfs_repository.destroy.assert_called_once_with("tank/vm-100@snap-1")

    def test_locks_include_both_snapshot_and_hold_parents(self):
        da = self._import_under_mock()
        app = _make_app()
        snap = {"dataset": "tank/vm-100", "name": "snap-1", "type": "snapshot"}
        hold = {"dataset": "tank/vm-200", "snapshot": "snap-2", "tag": "keep"}
        app.ctx.zfs_repository.list_holds.return_value = []
        app.ctx.zfs_repository.release.return_value = True
        app.ctx.zfs_repository.destroy.return_value = True

        with _patch_module(), patch.object(da, "_confirm_yes_no", return_value=True):
            da._delete_snapshots(app, [snap], selected_holds=[hold])
            zlm_mock = da.zlm

        zlm_mock.locks.assert_called_once()
        parents = zlm_mock.locks.call_args[0][1]
        self.assertIn("tank/vm-100", parents)
        self.assertIn("tank/vm-200", parents)

    _LOOP_REFUSAL = (
        "WARN: tank/vm-100-disk-0@snap-1 is attached to a loop device "
        "— unmount it on the Datasets page first."
    )

    def _volume_snapshot(self):
        return {
            "dataset": "tank/vm-100-disk-0",
            "name": "snap-1",
            "type": "snapshot",
            "parent_type": "volume",
        }

    def test_attached_volume_snapshot_is_refused_before_any_hold_is_released(self):
        da = self._import_under_mock()
        app = _make_app()
        snap = self._volume_snapshot()
        hold = {"dataset": "tank/vm-100-disk-0", "snapshot": "snap-1", "tag": "keep"}
        app.ctx.zfs_repository.loop_find.return_value = "/dev/loop1"
        app.ctx.zfs_repository.list_holds.return_value = []

        with (
            _patch_module(),
            patch.object(da, "_confirm_yes_no", return_value=True) as mock_confirm,
        ):
            da._delete_snapshots(app, [snap], selected_holds=[hold])
            patched_log = da.log_msg

        app.ctx.zfs_repository.release.assert_not_called()
        app.ctx.zfs_repository.destroy.assert_not_called()
        mock_confirm.assert_not_called()
        app.ctx.zfs_repository.loop_find.assert_called_once_with(
            "/dev/zvol/tank/vm-100-disk-0@snap-1"
        )
        patched_log.assert_called_once_with(self._LOOP_REFUSAL)

    def test_volume_snapshot_with_an_unreadable_loop_listing_is_refused(self):
        da = self._import_under_mock()
        app = _make_app()
        app.ctx.zfs_repository.loop_find.side_effect = FileNotFoundError("losetup")

        with _patch_module():
            da._delete_snapshots(app, [self._volume_snapshot()])
            patched_log = da.log_msg

        app.ctx.zfs_repository.destroy.assert_not_called()
        patched_log.assert_called_once_with(self._LOOP_REFUSAL)

    def test_unattached_volume_snapshot_deletes_like_any_other(self):
        da = self._import_under_mock()
        app = _make_app()
        app.ctx.zfs_repository.loop_find.return_value = None
        app.ctx.zfs_repository.list_holds.return_value = []
        app.ctx.zfs_repository.destroy.return_value = True

        with _patch_module(), patch.object(da, "_confirm_yes_no", return_value=True):
            da._delete_snapshots(app, [self._volume_snapshot()])

        app.ctx.zfs_repository.destroy.assert_called_once_with("tank/vm-100-disk-0@snap-1")


class TestRollbackVolumeSnapshot(unittest.TestCase):
    """Rollback to a volume snapshot refuses while it is attached to a loop device."""

    def _import_under_mock(self):
        with mock_gtk():
            return import_gui_fresh("dataset_actions")

    def _snap_item(self):
        return {
            "type": "snapshot",
            "dataset": "tank/vm-100-disk-0",
            "name": "snap-1",
            "parent_type": "volume",
            "zfs_type": "snapshot",
            "mounted": False,
        }

    def _rollback(self, loop_device):
        da = self._import_under_mock()
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.loop_find.return_value = loop_device
        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._snap_item()]),
            patch.object(da, "_confirm_yes_no", return_value=True) as mock_confirm,
            patch.object(da, "refresh_datasets_page"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
        ):
            da.on_datasets_rollback(app)
        return app.ctx.zfs_repository, mock_confirm, mock_log

    def test_attached_snapshot_is_refused_before_the_confirmation(self):
        repo, mock_confirm, mock_log = self._rollback("/dev/loop1")

        mock_confirm.assert_not_called()
        repo.rollback.assert_not_called()
        mock_log.assert_called_once_with(
            "WARN: tank/vm-100-disk-0@snap-1 is attached to a loop device "
            "— unmount it on the Datasets page first."
        )

    def test_unattached_snapshot_rolls_back_after_the_confirmation(self):
        repo, mock_confirm, _log = self._rollback(None)

        mock_confirm.assert_called_once()
        repo.rollback.assert_called_once_with("tank/vm-100-disk-0@snap-1")

    def test_unreadable_loop_state_refuses_rollback(self):
        da = self._import_under_mock()
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.loop_find.side_effect = FileNotFoundError("losetup")
        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._snap_item()]),
            patch.object(da, "_confirm_yes_no", return_value=True) as mock_confirm,
            patch.object(da, "refresh_datasets_page"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
        ):
            da.on_datasets_rollback(app)
        mock_confirm.assert_not_called()
        app.ctx.zfs_repository.rollback.assert_not_called()
        self.assertTrue(any("attached to a loop device" in str(c) for c in mock_log.call_args_list))


class TestVolumeLoopActions(unittest.TestCase):
    """Mount/Unmount/Browse for zvol loop devices and their partitions."""

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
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

    def test_mount_volume_attaches_readonly_loop_and_reloads_children(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = None
        repo.loop_attach.return_value = "/dev/loop0"

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            # No VM runs on the volume (the check would import the dialog modules).
            patch.object(da, "_running_vm", return_value=None),
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()),
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm") as mock_zlm,
        ):
            da.on_datasets_mount(app)

        repo.loop_attach.assert_called_once_with("/dev/zvol/tank/vm-100-disk-0")
        mock_zlm.lock.assert_called_once_with(
            "tank/vm-100-disk-0", "w", "loop-mount tank/vm-100-disk-0"
        )
        mock_reload.assert_called_once()
        mock_log.assert_any_call(
            "INFO: Attached tank/vm-100-disk-0 to read-only loop device /dev/loop0"
        )
        mock_refresh.assert_called_once_with(app)

    def test_mount_volume_skips_attach_when_already_attached(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "_running_vm", return_value=None),
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()),
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "zlm"),
        ):
            da.on_datasets_mount(app)

        repo.loop_attach.assert_not_called()
        mock_reload.assert_called_once()

    def test_mount_of_an_attached_volume_row_attaches_nothing(self):
        """A row flagged mounted is judged by the listing: an attached volume is left alone."""
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._volume_item(mounted=True)],
            ),
            patch.object(da, "_running_vm", return_value=None),
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()),
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg"),
            patch.object(da, "zlm") as mock_zlm,
        ):
            da.on_datasets_mount(app)

        repo.loop_attach.assert_not_called()
        mock_zlm.lock.assert_called_once_with(
            "tank/vm-100-disk-0", "w", "loop-mount tank/vm-100-disk-0"
        )
        mock_reload.assert_called_once()
        mock_refresh.assert_called_once()

    def test_mount_volume_ignores_a_stale_mounted_flag(self):
        # The row says mounted although nothing is attached to the volume (it
        # was detached outside the page): the action is its own check, so
        # Mount attaches instead of doing nothing.
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = None
        repo.loop_attach.return_value = "/dev/loop0"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._volume_item(mounted=True)],
            ),
            patch.object(da, "_running_vm", return_value=None),
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()),
            patch.object(da, "reload_row_children"),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
        ):
            da.on_datasets_mount(app)

        repo.loop_attach.assert_called_once_with("/dev/zvol/tank/vm-100-disk-0")
        mock_log.assert_any_call(
            "INFO: Attached tank/vm-100-disk-0 to read-only loop device /dev/loop0"
        )
        mock_refresh.assert_called_once()

    def test_mount_volume_warns_when_attach_fails(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = None
        repo.loop_attach.return_value = ""

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "_running_vm", return_value=None),
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
        ):
            da.on_datasets_mount(app)

        mock_log.assert_any_call("WARN: Error attaching tank/vm-100-disk-0 to a loop device")
        mock_reload.assert_not_called()
        mock_refresh.assert_not_called()

    def test_mount_partition_mounts_at_derived_mountpoint(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._part_item()]),
            patch.object(da.paths, "get_zvol_mount_dir", return_value="/tmp/zm"),
            patch.object(da.os, "makedirs") as mock_makedirs,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)

        mountpoint = "/tmp/zm/tank/vm-100-disk-0/loop0p1"
        mock_makedirs.assert_called_once_with(mountpoint, exist_ok=True)
        mock_subprocess.run.assert_called_once_with(
            ["sudo", "mount", "-t", "ext4", "-o", "ro,noload", "/dev/loop0p1", mountpoint],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        mock_log.assert_any_call(f"INFO: Mounted /dev/loop0p1 at {mountpoint} (read-only)")
        mock_refresh.assert_called_once_with(app)

    def test_mount_partition_of_untyped_filesystem_mounts_plain_ro(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da, "get_tree_selection_items", return_value=[self._part_item(fstype="btrfs")]
            ),
            patch.object(da.paths, "get_zvol_mount_dir", return_value="/tmp/zm"),
            patch.object(da.os, "makedirs"),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)

        self.assertEqual(
            mock_subprocess.run.call_args[0][0][:6],
            ["sudo", "mount", "-o", "ro", "/dev/loop0p1", "/tmp/zm/tank/vm-100-disk-0/loop0p1"],
        )

    def test_mount_partition_of_a_signature_refuses_in_plain_words(self):
        da = self._import_under_mock()
        app = self._make_app()
        item = self._part_item(fstype="swap", has_filesystem=False)

        with (
            patch.object(da, "get_tree_selection_items", return_value=[item]),
            patch.object(da, "_warn_busy") as mock_warn,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            da.on_datasets_mount(app)

        mock_subprocess.run.assert_not_called()
        mock_refresh.assert_not_called()
        mock_log.assert_any_call(
            "WARN: Cannot mount /dev/loop0p1: holds a swap area, not a filesystem"
        )
        self.assertIn("holds a swap area, not a filesystem", mock_warn.call_args[0][2])

    def test_mount_partition_failure_quotes_and_explains_the_kernel_line(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.kernel_messages.return_value = [
            "loop0: detected capacity change from 0 to 100",
            (
                "BTRFS error (device loop0p1): level verify failed on logical 5 "
                "mirror 1 wanted 2 found 1"
            ),
            "EXT4-fs (loop1): unable to read superblock",
        ]

        with (
            patch.object(
                da, "get_tree_selection_items", return_value=[self._part_item(fstype="btrfs")]
            ),
            patch.object(da.paths, "get_zvol_mount_dir", return_value="/tmp/zm"),
            patch.object(da.os, "makedirs"),
            patch.object(da, "_warn_busy") as mock_warn,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=32, stderr="mount: /mnt/x: wrong fs type, bad superblock on /dev/loop0p1"
            )
            da.on_datasets_mount(app)

        self.assertEqual(
            mock_warn.call_args[0][2],
            "• /dev/loop0p1: the filesystem reported inconsistent metadata\n"
            "  If the volume is in use, its disk changes while it is read; "
            "unmount, then mount a snapshot of it instead.\n"
            "  kernel: BTRFS error (device loop0p1): level verify failed on logical 5 "
            "mirror 1 wanted 2 found 1",
        )
        mock_log.assert_any_call(
            "WARN: Error mounting /dev/loop0p1: mount: /mnt/x: wrong fs type, "
            "bad superblock on /dev/loop0p1"
        )
        mock_log.assert_any_call(
            "WARN: kernel: BTRFS error (device loop0p1): level verify failed on logical 5 "
            "mirror 1 wanted 2 found 1"
        )
        mock_log.assert_any_call(
            "WARN: If the volume is in use, its disk changes while it is read; "
            "unmount, then mount a snapshot of it instead."
        )
        # The kernel log is read for the moment of the attempt only.
        since = app.ctx.zfs_repository.kernel_messages.call_args.kwargs["since"]
        self.assertTrue(since)
        mock_refresh.assert_not_called()

    def test_mount_partition_failure_without_kernel_evidence_quotes_mount(self):
        da = self._import_under_mock()
        app = self._make_app()
        # The repository answers [] when the kernel log cannot be read.
        app.ctx.zfs_repository.kernel_messages.return_value = []

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._part_item()]),
            patch.object(da.paths, "get_zvol_mount_dir", return_value="/tmp/zm"),
            patch.object(da.os, "makedirs"),
            patch.object(da, "_warn_busy") as mock_warn,
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=32, stderr="mount: no")
            da.on_datasets_mount(app)

        self.assertEqual(mock_warn.call_args[0][2], "• /dev/loop0p1: mount: no")

    def test_mount_partition_without_filesystem_warns(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._part_item(fstype="No filesystem", has_filesystem=False)],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            da.on_datasets_mount(app)

        mock_log.assert_any_call("WARN: Cannot mount /dev/loop0p1: no filesystem detected")
        mock_subprocess.run.assert_not_called()
        mock_refresh.assert_not_called()

    def test_mount_partition_warns_when_mount_fails(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._part_item()]),
            patch.object(da.paths, "get_zvol_mount_dir", return_value="/tmp/zm"),
            patch.object(da.os, "makedirs"),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=32, stderr="mount: /dev/loop0p1: unknown filesystem type"
            )
            app.ctx.zfs_repository.kernel_messages.return_value = []
            da.on_datasets_mount(app)

        mock_log.assert_any_call(
            "WARN: Error mounting /dev/loop0p1: mount: /dev/loop0p1: unknown filesystem type"
        )
        mock_refresh.assert_not_called()

    def test_browse_partition_opens_mountpoint(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.device_mountpoint.return_value = "/tmp/zm/tank/vm-100-disk-0/loop0p1"

        with (
            patch.object(
                da, "get_tree_selection_items", return_value=[self._part_item(mounted=True)]
            ),
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "log_msg"),
        ):
            da.on_datasets_browse(app)

        mock_subprocess.Popen.assert_called_once_with(
            ["xdg-open", "/tmp/zm/tank/vm-100-disk-0/loop0p1"]
        )

    def test_browse_unmounted_partition_warns(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.device_mountpoint.return_value = None

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._part_item()]),
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "log_msg") as mock_log,
        ):
            da.on_datasets_browse(app)

        mock_log.assert_any_call("WARN: /dev/loop0p1 is not mounted; mount the partition first")
        mock_subprocess.Popen.assert_not_called()

    def test_unmount_partition_umounts_by_device(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        # Live resolutions: pre-busy check, helper round, verify (unmounted).
        repo.device_mountpoint.side_effect = [
            "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            None,
        ]

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._part_item(mounted=True)],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

        mock_zlm.lock.assert_called_once_with(
            "tank/vm-100-disk-0", "w", "loop-unmount /dev/loop0p1"
        )
        mock_subprocess.run.assert_called_once_with(
            ["sudo", "umount", "/dev/loop0p1"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        mock_log.assert_any_call(
            "INFO: Unmounted /dev/loop0p1 from /tmp/zm/tank/vm-100-disk-0/loop0p1"
        )
        mock_refresh.assert_called_once_with(app)

    def test_unmount_partition_umounts_each_layer_of_multi_mounted_device(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        # The device reports mounted through two unmount rounds, then clear.
        repo.device_mountpoint.side_effect = [
            "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            None,
        ]

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._part_item(mounted=True)],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg"),
            patch.object(da, "zlm"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

        self.assertEqual(mock_subprocess.run.call_count, 2)
        for run_args in mock_subprocess.run.call_args_list:
            self.assertEqual(run_args.args[0], ["sudo", "umount", "/dev/loop0p1"])
        mock_refresh.assert_called_once_with(app)

    def test_unmount_partition_idempotent_when_not_mounted(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.device_mountpoint.return_value = None

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._part_item(mounted=True)],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            da.on_datasets_unmount(app)

        mock_log.assert_any_call("VERB: /dev/loop0p1 is not mounted; nothing to unmount")
        mock_subprocess.run.assert_not_called()
        mock_refresh.assert_called_once_with(app)

    def test_unmount_partition_refused_when_lock_held(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._part_item(mounted=True)],
            ),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_zlm.lock.side_effect = RuntimeError(
                "lock held by: zfsbackup tank/vm-100-disk-0 (pid 4242)"
            )
            da.on_datasets_unmount(app)

        mock_log.assert_any_call(
            "FATAL: cannot unmount /dev/loop0p1: "
            "lock held by: zfsbackup tank/vm-100-disk-0 (pid 4242)"
        )
        repo.device_mountpoint.assert_not_called()
        mock_subprocess.run.assert_not_called()
        mock_refresh.assert_not_called()

    def test_unmount_partition_shows_busy_dialog(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.device_mountpoint.return_value = "/tmp/zm/tank/vm-100-disk-0/loop0p1"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._part_item(mounted=True)],
            ),
            patch.object(da, "get_busy_processes", return_value=[(1234, "bash")]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            da.on_datasets_unmount(app)

        mock_subprocess.run.assert_not_called()
        mock_log.assert_any_call("FATAL: Partition /dev/loop0p1 is busy; unmount aborted")
        mock_refresh.assert_not_called()

    def test_unmount_volume_unmounts_partitions_then_detaches(self):
        from zfs_repository import LoopPartition

        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"
        repo.loop_partitions.return_value = [
            LoopPartition("/dev/loop0p1", "ext4", "/tmp/zm/tank/vm-100-disk-0/loop0p1", True),
            LoopPartition("/dev/loop0p2", "", "", False),
        ]
        repo.loop_detach.return_value = True
        # Per-device mount answers, in call order: busy scan, helper resolve,
        # verify after the umount. p2 is not mounted.
        mounts = {
            "/dev/loop0p1": [
                "/tmp/zm/tank/vm-100-disk-0/loop0p1",
                "/tmp/zm/tank/vm-100-disk-0/loop0p1",
                None,
            ]
        }
        repo.device_mountpoint.side_effect = lambda dev: (
            mounts[dev].pop(0) if dev in mounts else None
        )

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()),
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

        mock_zlm.lock.assert_called_once_with(
            "tank/vm-100-disk-0", "w", "loop-unmount tank/vm-100-disk-0"
        )
        mock_subprocess.run.assert_called_once_with(
            ["sudo", "umount", "/dev/loop0p1"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        repo.loop_detach.assert_called_once_with("/dev/loop0")
        mock_log.assert_any_call("INFO: Detached tank/vm-100-disk-0 from loop device /dev/loop0")
        mock_reload.assert_called_once()
        mock_refresh.assert_called_once_with(app)

    def _unmount_volume_with_kernel_log(self, kernel_lines):
        """Detach a volume whose kernel log is *kernel_lines*; return (log, repo)."""
        from zfs_repository import LoopPartition

        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"
        repo.loop_partitions.return_value = [LoopPartition("/dev/loop0p1", "ext4", "", False)]
        repo.loop_detach.return_value = True
        repo.device_mountpoint.return_value = None
        repo.kernel_messages.return_value = kernel_lines

        with (
            patch.object(
                da, "get_tree_selection_items", return_value=[self._volume_item(mounted=True)]
            ),
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()),
            patch.object(da, "reload_row_children"),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)
        return mock_log, repo

    _ATTACH_LOG = (
        "loop0: detected capacity change from 0 to 104857600",
        " loop0: p1 p2 p3",
        "BTRFS info (device loop0p3): first mount of filesystem d76c2c78",
    )
    _TREE_ERROR = (
        "BTRFS error (device loop0p3): level verify failed on logical 24171937792 "
        "mirror 1 wanted 2 found 1"
    )
    _LEAK_LINE = (
        "BTRFS warning (device loop0p3): unable to release extent buffer 23740416 "
        "owner 3 gen 1087375 refs 4 flags 0x5"
    )

    def test_unmount_volume_reports_the_kernel_errors_of_the_attach(self):
        lines = list(self._ATTACH_LOG) + [
            self._TREE_ERROR,
            self._TREE_ERROR.replace("mirror 1", "mirror 2"),
            "BTRFS info (device loop0p3): last unmount of filesystem d76c2c78",
            self._LEAK_LINE,
        ]
        mock_log, repo = self._unmount_volume_with_kernel_log(lines)

        logged = [c[0][0] for c in mock_log.call_args_list]
        self.assertIn(f"WARN: kernel: {self._TREE_ERROR}", logged)
        self.assertIn(
            "WARN: /dev/loop0: kernel logged 2 errors while attached. If the volume is in use, "
            "its disk changes while it is read; unmount, then mount a snapshot of it instead.",
            logged,
        )
        self.assertIn(
            "INFO: 1 'unable to release extent buffer' lines: the kernel freed memory those "
            "errors left behind; nothing was written.",
            logged,
        )
        # The bookkeeping lines are not counted as errors and not quoted at WARN.
        self.assertFalse(any(line == f"WARN: kernel: {self._LEAK_LINE}" for line in logged))
        self.assertIn("INFO: Detached tank/vm-100-disk-0 from loop device /dev/loop0", logged)
        # The whole boot is read: the attach time is not known to the GUI.
        repo.kernel_messages.assert_called_once_with()

    def test_unmount_volume_quotes_no_more_than_three_kernel_errors(self):
        lines = list(self._ATTACH_LOG) + [f"{self._TREE_ERROR} #{n}" for n in range(5)]
        mock_log, _repo = self._unmount_volume_with_kernel_log(lines)

        logged = [c[0][0] for c in mock_log.call_args_list]
        quoted = [line for line in logged if line.startswith("WARN: kernel:")]
        self.assertEqual(len(quoted), 3)
        self.assertIn(
            "WARN: /dev/loop0: kernel logged 5 errors while attached. If the volume is in use, "
            "its disk changes while it is read; unmount, then mount a snapshot of it instead.",
            logged,
        )
        self.assertFalse(any("'unable to release extent buffer' lines" in line for line in logged))

    def test_unmount_volume_with_a_clean_kernel_log_reports_nothing(self):
        lines = list(self._ATTACH_LOG) + [
            "EXT4-fs (loop0p1): mounted filesystem on 17:00 with ordered data mode.",
            "BTRFS info (device loop0p3): last unmount of filesystem d76c2c78",
        ]
        mock_log, _repo = self._unmount_volume_with_kernel_log(lines)

        logged = [c[0][0] for c in mock_log.call_args_list]
        self.assertFalse(any("kernel" in line for line in logged), logged)
        self.assertIn("INFO: Detached tank/vm-100-disk-0 from loop device /dev/loop0", logged)

    def test_unmount_volume_aborts_detach_when_partition_busy(self):
        from zfs_repository import LoopPartition

        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"
        repo.loop_partitions.return_value = [
            LoopPartition("/dev/loop0p1", "ext4", "/tmp/zm/tank/vm-100-disk-0/loop0p1", True),
        ]
        repo.loop_detach.return_value = True
        # Only the busy-scan resolution happens before the abort.
        mounts = {"/dev/loop0p1": ["/tmp/zm/tank/vm-100-disk-0/loop0p1"]}
        repo.device_mountpoint.side_effect = lambda dev: (
            mounts[dev].pop(0) if dev in mounts else None
        )

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "get_busy_processes", return_value=[(1234, "vi")]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            da.on_datasets_unmount(app)

        mock_subprocess.run.assert_not_called()
        repo.loop_detach.assert_not_called()
        mock_log.assert_any_call("FATAL: Partition /dev/loop0p1 is busy; unmount aborted")
        mock_refresh.assert_not_called()

    def test_unmount_volume_fatal_when_partition_umount_fails(self):
        from zfs_repository import LoopPartition

        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"
        repo.loop_partitions.return_value = [
            LoopPartition("/dev/loop0p1", "ext4", "/tmp/zm/tank/vm-100-disk-0/loop0p1", True),
        ]
        repo.loop_detach.return_value = True
        # Busy scan and helper resolve; the failed umount never verifies.
        mounts = {
            "/dev/loop0p1": [
                "/tmp/zm/tank/vm-100-disk-0/loop0p1",
                "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            ]
        }
        repo.device_mountpoint.side_effect = lambda dev: (
            mounts[dev].pop(0) if dev in mounts else None
        )

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=1, stderr="umount: /tmp/zm/tank/vm-100-disk-0/loop0p1: invalid argument"
            )
            da.on_datasets_unmount(app)

        repo.loop_detach.assert_not_called()
        mock_log.assert_any_call(
            "FATAL: Error unmounting /dev/loop0p1: "
            "umount: /tmp/zm/tank/vm-100-disk-0/loop0p1: invalid argument"
        )
        mock_refresh.assert_not_called()

    def test_unmount_volume_refused_when_lock_held(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_zlm.lock.side_effect = RuntimeError(
                "lock held by: zfsbackup tank/vm-100-disk-0 (pid 4242)"
            )
            da.on_datasets_unmount(app)

        mock_log.assert_any_call(
            "FATAL: cannot unmount tank/vm-100-disk-0: "
            "lock held by: zfsbackup tank/vm-100-disk-0 (pid 4242)"
        )
        repo.loop_find.assert_not_called()
        mock_subprocess.run.assert_not_called()
        mock_refresh.assert_not_called()

    def test_unmount_volume_without_loop_is_idempotent_success(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = None

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            da.on_datasets_unmount(app)

        mock_log.assert_any_call(
            "VERB: tank/vm-100-disk-0 is not loop-attached; nothing to unmount"
        )
        repo.loop_partitions.assert_not_called()
        mock_subprocess.run.assert_not_called()
        mock_refresh.assert_called_once_with(app)

    def test_unmount_volume_detach_failure_names_still_mounted_partition(self):
        from zfs_repository import LoopPartition

        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"
        repo.loop_partitions.return_value = [
            LoopPartition("/dev/loop0p1", "ext4", "/tmp/zm/tank/vm-100-disk-0/loop0p1", True),
        ]
        repo.loop_detach.return_value = False
        # Live resolutions: scan, helper round, verify (unmounted).
        repo.device_mountpoint.side_effect = [
            "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            None,
        ]

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_unmount(app)

        mock_log.assert_any_call(
            "FATAL: Error detaching /dev/loop0 from tank/vm-100-disk-0: "
            "still mounted: /dev/loop0p1 at /tmp/zm/tank/vm-100-disk-0/loop0p1. "
            "Close what is using them and try again."
        )
        mock_refresh.assert_not_called()

    def test_unmount_volume_detach_failure_hints_at_open_loop_device(self):
        from zfs_repository import LoopPartition

        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"
        repo.loop_partitions.return_value = [
            LoopPartition("/dev/loop0p1", "ext4", "", False),
        ]
        repo.loop_detach.return_value = False
        repo.device_mountpoint.return_value = None

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            da.on_datasets_unmount(app)

        mock_subprocess.run.assert_not_called()
        mock_log.assert_any_call(
            "FATAL: Error detaching /dev/loop0 from tank/vm-100-disk-0: "
            "no partition reports mounted, so a process is holding the loop "
            "device itself open. Close it and try again."
        )
        mock_refresh.assert_not_called()

    _SNAP = "tank/vm-100-disk-0@snap1"
    _SNAP_DEV = "/dev/zvol/tank/vm-100-disk-0@snap1"

    def _snapshot_item(self, **kw):
        item = {
            "type": "snapshot",
            "dataset": "tank/vm-100-disk-0",
            "name": "snap1",
            "parent_type": "volume",
            "zfs_type": "snapshot",
            "mounted": False,
        }
        item.update(kw)
        return item

    def _mount_snapshot(self, setup, expose=None, lock_error=None, mounted=False):
        """Run Mount on a volume snapshot; return the mocks the flow touched."""
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        setup(repo)
        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._snapshot_item(mounted=mounted)],
            ),
            # A MagicMock store walked by the real lookup never ends.
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()) as mock_find,
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "_warn_busy") as mock_warn,
            patch.object(da, "expose_volume_snapshots", return_value=expose) as mock_expose,
            patch.object(da, "release_volume_snapshots") as mock_release,
            patch.object(da, "zlm") as mock_zlm,
        ):
            if lock_error is not None:
                mock_zlm.lock.side_effect = lock_error
            da.on_datasets_mount(app)
        return SimpleNamespace(
            repo=repo,
            find=mock_find,
            reload=mock_reload,
            refresh=mock_refresh,
            log=mock_log,
            warn=mock_warn,
            expose=mock_expose,
            release=mock_release,
            lock=mock_zlm.lock,
        )

    def _unexposed(self, repo):
        repo.loop_find.return_value = None
        repo.wait_for_device.return_value = True
        repo.loop_attach.return_value = "/dev/loop1"

    def test_mount_volume_snapshot_exposes_devices_before_the_attach(self):
        run = self._mount_snapshot(self._unexposed)

        run.lock.assert_called_once_with("tank/vm-100-disk-0", "w", f"loop-mount {self._SNAP}")
        run.expose.assert_called_once_with(run.repo, "tank/vm-100-disk-0")
        # The device wait is the page's own bound (the action runs on the GUI's
        # main thread), looked for often enough not to add to the mount.
        run.repo.wait_for_device.assert_called_once_with(self._SNAP_DEV, 10.0, 0.1)
        run.repo.loop_attach.assert_called_once_with(self._SNAP_DEV)
        # The snapshot stays attached, so the volume stays exposed.
        run.release.assert_not_called()
        self.assertEqual(run.find.call_args[0][1], self._SNAP)
        run.reload.assert_called_once()
        run.refresh.assert_called_once()

    def test_mount_volume_snapshot_skips_expose_when_already_attached(self):
        run = self._mount_snapshot(
            lambda repo: setattr(repo.loop_find, "return_value", "/dev/loop1")
        )

        run.expose.assert_not_called()
        run.repo.wait_for_device.assert_not_called()
        run.repo.loop_attach.assert_not_called()
        run.reload.assert_called_once()
        run.refresh.assert_called_once()

    def test_mount_volume_snapshot_ignores_a_stale_mounted_flag(self):
        # The row says mounted although nothing is attached to the snapshot
        # (it was detached outside the page): the action is its own check, so
        # Mount exposes and attaches instead of doing nothing.
        run = self._mount_snapshot(self._unexposed, mounted=True)

        run.expose.assert_called_once_with(run.repo, "tank/vm-100-disk-0")
        run.repo.loop_attach.assert_called_once_with(self._SNAP_DEV)
        run.release.assert_not_called()
        run.reload.assert_called_once()
        run.refresh.assert_called_once()

    def test_mount_volume_snapshot_refused_when_devices_cannot_be_exposed(self):
        reason = "could not expose the snapshot devices of tank/vm-100-disk-0"
        run = self._mount_snapshot(self._unexposed, expose=reason)

        run.repo.wait_for_device.assert_not_called()
        run.repo.loop_attach.assert_not_called()
        # The exposure undoes its own refusal.
        run.release.assert_not_called()
        run.reload.assert_not_called()
        run.refresh.assert_not_called()
        run.log.assert_any_call(f"WARN: Cannot mount {self._SNAP}: {reason}")
        self.assertEqual(run.warn.call_args[0][2], f"• {self._SNAP}: {reason}")

    def test_mount_volume_snapshot_refused_when_its_device_never_appears(self):
        def _setup(repo):
            self._unexposed(repo)
            repo.wait_for_device.return_value = False

        run = self._mount_snapshot(_setup)

        run.repo.loop_attach.assert_not_called()
        # Nothing is left exposed for a failed mount: the volume's own
        # setting goes back at once.
        run.release.assert_called_once_with(run.repo, "tank/vm-100-disk-0")
        run.reload.assert_not_called()
        run.log.assert_any_call(f"WARN: Cannot mount {self._SNAP}: its device did not appear")
        self.assertEqual(run.warn.call_args[0][2], f"• {self._SNAP}: its device did not appear")

    def test_mount_volume_snapshot_warns_when_attach_fails(self):
        def _setup(repo):
            self._unexposed(repo)
            repo.loop_attach.return_value = ""

        run = self._mount_snapshot(_setup)

        run.log.assert_any_call(f"WARN: Error attaching {self._SNAP} to a loop device")
        run.release.assert_called_once_with(run.repo, "tank/vm-100-disk-0")
        run.reload.assert_not_called()
        run.refresh.assert_not_called()

    def test_mount_volume_snapshot_releases_the_exposure_when_the_attach_raises(self):
        error = subprocess.CalledProcessError(1, "losetup", stderr="losetup: cannot attach")

        def _setup(repo):
            self._unexposed(repo)
            repo.loop_attach.side_effect = error

        run = self._mount_snapshot(_setup)

        run.release.assert_called_once_with(run.repo, "tank/vm-100-disk-0")
        run.reload.assert_not_called()
        run.log.assert_any_call(f"WARN: Error attaching loop device for {self._SNAP}: {error}")

    def test_an_exposure_that_cannot_be_released_is_reported(self):
        da = self._import_under_mock()
        reason = "could not restore snapdev on tank/vm-100-disk-0"
        with (
            patch.object(da, "release_volume_snapshots", return_value=reason),
            patch.object(da, "log_msg") as mock_log,
        ):
            da._release_exposure(MagicMock(), "tank/vm-100-disk-0")

        mock_log.assert_called_once_with(
            f"WARN: {reason}; the snapshot devices of tank/vm-100-disk-0 stay exposed"
        )

    def test_mount_volume_snapshot_returns_reason_on_lock_conflict(self):
        run = self._mount_snapshot(lambda repo: None, lock_error=RuntimeError("held by a backup"))

        run.repo.loop_find.assert_not_called()
        run.log.assert_any_call(
            f"WARN: cannot attach loop device for {self._SNAP}: held by a backup"
        )
        self.assertEqual(run.warn.call_args[0][2], f"• {self._SNAP}: held by a backup")

    def _unmount_snapshot(self, hide=None, loop_attached=True, mounted=True):
        """Run Unmount on a volume snapshot; return the mocks the flow touched."""
        from zfs_repository import LoopPartition

        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop1" if loop_attached else None
        repo.loop_partitions.return_value = [LoopPartition("/dev/loop1p1", "ext4", "", False)]
        repo.loop_detach.return_value = True
        repo.device_mountpoint.return_value = None
        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._snapshot_item(mounted=mounted)],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()) as mock_find,
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "release_volume_snapshots", return_value=hide) as mock_release,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            da.on_datasets_unmount(app)
        return SimpleNamespace(
            repo=repo,
            find=mock_find,
            reload=mock_reload,
            refresh=mock_refresh,
            log=mock_log,
            release=mock_release,
            lock=mock_zlm.lock,
            run=mock_subprocess.run,
        )

    def test_unmount_volume_snapshot_detaches_then_hides_devices(self):
        run = self._unmount_snapshot()

        run.lock.assert_called_once_with("tank/vm-100-disk-0", "w", f"loop-unmount {self._SNAP}")
        run.repo.loop_find.assert_called_once_with(self._SNAP_DEV)
        run.repo.loop_detach.assert_called_once_with("/dev/loop1")
        run.log.assert_any_call(f"INFO: Detached {self._SNAP} from loop device /dev/loop1")
        run.release.assert_called_once_with(run.repo, "tank/vm-100-disk-0")
        self.assertEqual(run.find.call_args[0][1], self._SNAP)
        run.reload.assert_called_once()
        run.refresh.assert_called_once()

    def test_unmount_volume_snapshot_ignores_a_stale_unmounted_flag(self):
        # The row says unmounted although the snapshot is attached (a row
        # loaded without seeing the loop device): the action is its own
        # check, so Unmount still detaches instead of doing nothing.
        run = self._unmount_snapshot(mounted=False)

        run.repo.loop_detach.assert_called_once_with("/dev/loop1")
        run.release.assert_called_once_with(run.repo, "tank/vm-100-disk-0")
        run.refresh.assert_called_once()

    def test_unmount_volume_snapshot_keeps_devices_exposed_when_hiding_fails(self):
        reason = "could not restore snapdev on tank/vm-100-disk-0"
        run = self._unmount_snapshot(hide=reason)

        run.log.assert_any_call(
            f"WARN: {reason}; the snapshot devices of tank/vm-100-disk-0 stay exposed"
        )
        run.reload.assert_called_once()
        run.refresh.assert_called_once()

    def test_unmount_volume_snapshot_without_loop_is_idempotent_success(self):
        run = self._unmount_snapshot(loop_attached=False)

        run.repo.loop_detach.assert_not_called()
        run.release.assert_not_called()
        run.reload.assert_not_called()
        run.log.assert_any_call(f"VERB: {self._SNAP} is not loop-attached; nothing to unmount")
        run.refresh.assert_called_once()

    def test_unmount_volume_snapshot_lock_conflict_logs_fatal(self):
        da = self._import_under_mock()
        app = self._make_app()
        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._snapshot_item(mounted=True)],
            ),
            patch.object(da, "release_volume_snapshots") as mock_release,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "zlm") as mock_zlm,
        ):
            mock_zlm.lock.side_effect = RuntimeError("held by backup")
            da.on_datasets_unmount(app)
        mock_release.assert_not_called()
        mock_refresh.assert_not_called()
        mock_log.assert_any_call(f"FATAL: cannot unmount {self._SNAP}: held by backup")

    def test_unmount_volume_snapshot_failed_detach_keeps_exposure_and_row(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop1"
        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._snapshot_item(mounted=True)],
            ),
            patch.object(da, "_detach_loop_device", return_value=(False, None)),
            patch.object(da, "release_volume_snapshots") as mock_release,
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "zlm"),
        ):
            da.on_datasets_unmount(app)
        mock_release.assert_not_called()
        mock_reload.assert_not_called()

    def test_snapshot_partition_mounts_under_the_snapshot_directory(self):
        da = self._import_under_mock()
        app = self._make_app()
        item = self._part_item(name="loop1p1", device="/dev/loop1p1", snapshot="snap1")

        with (
            patch.object(da, "get_tree_selection_items", return_value=[item]),
            patch.object(da.paths, "get_zvol_mount_dir", return_value="/tmp/zm"),
            patch.object(da.os, "makedirs") as mock_makedirs,
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            da.on_datasets_mount(app)

        mountpoint = "/tmp/zm/tank/vm-100-disk-0/@snap1/loop1p1"
        mock_makedirs.assert_called_once_with(mountpoint, exist_ok=True)
        self.assertEqual(mock_subprocess.run.call_args[0][0][-2:], ["/dev/loop1p1", mountpoint])

    def test_browse_volume_snapshot_row_points_at_its_partitions(self):
        da = self._import_under_mock()
        app = self._make_app()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[self._snapshot_item(mounted=True)],
            ),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            da.on_datasets_browse(app)

        mock_subprocess.Popen.assert_not_called()
        mock_log.assert_any_call(f"WARN: Cannot browse {self._SNAP}: browse one of its partitions")


class TestMountLiveDiskOfRunningVm(unittest.TestCase):
    """Mount on the live disk of a running VM offers one of its snapshots instead."""

    _VOL = "tank/vm-100-disk-0"
    _SNAP = "snap-2026-12-10"
    _REFUSAL = f"{_VOL}: live disk of running VM 101; mount one of its snapshots"

    def _import_under_mock(self):
        with mock_gtk():
            return import_gui_fresh("dataset_actions")

    def _volume_item(self):
        return {"type": "dataset", "name": self._VOL, "zfs_type": "volume", "mounted": False}

    def _mount_live(
        self,
        response,
        newest=_SNAP,
        newest_error=None,
        snapshot_created=True,
        mount_result=None,
    ):
        """Run Mount on a volume that VM 101 runs on; return the mocks the flow touched."""
        da = self._import_under_mock()
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        repo = app.ctx.zfs_repository
        repo.newest_snapshot.return_value = newest
        if newest_error is not None:
            repo.newest_snapshot.side_effect = newest_error
        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "_running_vm", return_value="101"),
            patch.object(da, "create_dialog") as mock_create,
            patch.object(da, "run_dialog", return_value=response) as mock_run,
            patch.object(da, "_mount_one_volume_snapshot", return_value=mount_result) as mock_mount,
            patch.object(da, "_snapshot_one", return_value=snapshot_created) as mock_snapshot,
            patch.object(da, "update_mounted_states") as mock_refresh,
            patch.object(da, "_warn_busy") as mock_warn,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm") as mock_zlm,
        ):
            da.on_datasets_mount(app)
        return SimpleNamespace(
            da=da,
            app=app,
            repo=repo,
            create=mock_create,
            run=mock_run,
            mount_snapshot=mock_mount,
            snapshot_one=mock_snapshot,
            refresh=mock_refresh,
            warn=mock_warn,
            log=mock_log,
            lock=mock_zlm.lock,
        )

    def _offer_button(self, run):
        """Return the text of the dialog's non-Cancel button."""
        return run.create.call_args[0][2][1][0]

    def test_the_live_disk_is_never_attached_when_the_offer_is_declined(self):
        run = self._mount_live(response=0)

        run.repo.loop_attach.assert_not_called()
        run.lock.assert_not_called()
        run.mount_snapshot.assert_not_called()
        run.refresh.assert_not_called()
        run.log.assert_any_call(f"WARN: {self._VOL} is the live disk of running VM 101")
        self.assertEqual(run.warn.call_args[0][2], f"• {self._REFUSAL}")
        run.create.return_value.destroy.assert_called_once()

    def test_live_disk_dialog_is_destroyed_even_if_run_dialog_raises(self):
        da = self._import_under_mock()
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.newest_snapshot.return_value = self._SNAP
        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "_running_vm", return_value="101"),
            patch.object(da, "create_dialog") as mock_create,
            patch.object(da, "run_dialog", side_effect=RuntimeError("boom")),
            patch.object(da, "log_msg"),
            self.assertRaises(RuntimeError),
        ):
            da.on_datasets_mount(app)
        mock_create.return_value.destroy.assert_called_once()

    def test_the_dialog_offers_the_newest_snapshot_as_its_default(self):
        da = self._import_under_mock()
        run = self._mount_live(response=da._RESPONSE_MOUNT_SNAPSHOT)

        title, parent, buttons = run.create.call_args[0]
        self.assertEqual(title, "Live disk of running VM 101")
        self.assertIs(parent, run.app)
        self.assertEqual(
            buttons,
            [
                ("Cancel", da.Gtk.ResponseType.CANCEL),
                ("Mount newest snapshot", da._RESPONSE_MOUNT_SNAPSHOT),
            ],
        )
        self.assertEqual(
            run.create.call_args.kwargs["default_response"], da._RESPONSE_MOUNT_SNAPSHOT
        )

    def test_accepting_mounts_the_newest_snapshot_in_its_place(self):
        da = self._import_under_mock()
        run = self._mount_live(response=da._RESPONSE_MOUNT_SNAPSHOT)

        run.repo.loop_attach.assert_not_called()
        run.snapshot_one.assert_not_called()
        run.mount_snapshot.assert_called_once_with(
            {"dataset": self._VOL, "name": self._SNAP}, run.repo, run.app
        )
        run.refresh.assert_called_once()
        run.warn.assert_not_called()
        run.log.assert_any_call(f"INFO: Expand {self._VOL}@{self._SNAP} to mount its partitions")

    def test_accepting_without_any_snapshot_takes_one_and_mounts_it(self):
        da = self._import_under_mock()
        run = self._mount_live(response=da._RESPONSE_MOUNT_SNAPSHOT, newest=None)

        _app, dataset, snap_name = run.snapshot_one.call_args[0]
        self.assertEqual(dataset, self._VOL)
        self.assertTrue(snap_name.startswith("manual-"), snap_name)
        run.mount_snapshot.assert_called_once_with(
            {"dataset": self._VOL, "name": snap_name}, run.repo, run.app
        )

    def test_a_volume_without_snapshots_offers_to_take_one(self):
        da = self._import_under_mock()
        run = self._mount_live(response=da._RESPONSE_MOUNT_SNAPSHOT, newest=None)

        self.assertEqual(self._offer_button(run), "Snapshot and mount")

    def test_a_snapshot_that_cannot_be_taken_is_reported(self):
        da = self._import_under_mock()
        run = self._mount_live(
            response=da._RESPONSE_MOUNT_SNAPSHOT, newest=None, snapshot_created=False
        )

        run.mount_snapshot.assert_not_called()
        self.assertEqual(
            run.warn.call_args[0][2], f"• {self._VOL}: could not take a snapshot to mount"
        )

    def test_a_failed_snapshot_mount_is_reported_by_its_reason(self):
        da = self._import_under_mock()
        reason = f"{self._VOL}@{self._SNAP}: could not attach a loop device"
        run = self._mount_live(response=da._RESPONSE_MOUNT_SNAPSHOT, mount_result=reason)

        self.assertEqual(run.warn.call_args[0][2], f"• {reason}")

    def test_an_unreadable_snapshot_list_offers_to_take_a_snapshot(self):
        da = self._import_under_mock()
        run = self._mount_live(
            response=da._RESPONSE_MOUNT_SNAPSHOT,
            newest_error=subprocess.CalledProcessError(1, "zfs list"),
        )

        self.assertEqual(self._offer_button(run), "Snapshot and mount")
        run.log.assert_any_call(
            f"WARN: Could not list the snapshots of {self._VOL}: "
            "Command 'zfs list' returned non-zero exit status 1."
        )

    def test_a_volume_no_vm_runs_on_is_attached_as_before(self):
        da = self._import_under_mock()
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = None
        repo.loop_attach.return_value = "/dev/loop0"

        with (
            patch.object(da, "get_tree_selection_items", return_value=[self._volume_item()]),
            patch.object(da, "_running_vm", return_value=None),
            patch.object(da, "create_dialog") as mock_create,
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()),
            patch.object(da, "reload_row_children"),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "zlm"),
        ):
            da.on_datasets_mount(app)

        repo.loop_attach.assert_called_once_with(f"/dev/zvol/{self._VOL}")
        repo.newest_snapshot.assert_not_called()
        mock_create.assert_not_called()

    def test_running_vm_returns_the_check_answer(self):
        da = self._import_under_mock()
        asked = []

        def _check(volume):
            asked.append(volume)
            return "101"

        with patch.dict(
            sys.modules, {"pool_migrate_dialogs": SimpleNamespace(running_vm_using_volume=_check)}
        ):
            self.assertEqual(da._running_vm(self._VOL), "101")
        self.assertEqual(asked, [self._VOL])

    def test_running_vm_swallows_a_failed_check(self):
        da = self._import_under_mock()

        def _boom(_volume):
            raise OSError("qm is unreachable")

        with (
            patch.dict(
                sys.modules,
                {"pool_migrate_dialogs": SimpleNamespace(running_vm_using_volume=_boom)},
            ),
            patch.object(da, "log_msg") as mock_log,
        ):
            self.assertIsNone(da._running_vm(self._VOL))
        mock_log.assert_called_once_with(
            f"WARN: Could not check whether a VM runs on {self._VOL}: qm is unreachable"
        )


class TestVolumeLoopHelpers(unittest.TestCase):
    """Direct unit tests for the single-call-site volume mount helpers."""

    def setUp(self):
        # The helpers take a real dataset write lock on their volume. Under
        # pytest-xdist every worker inherits one lock directory, so an
        # unpatched test contends with whatever worker happens to hold the
        # same fixture name — the real lock raises "conflict", the helper
        # takes its refused path, and the test fails only under parallel
        # load. The lock is the unit's boundary, not its subject: stub it.
        patcher = patch.object(zlm, "lock")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        return app

    def _volume_item(self):
        return {
            "type": "dataset",
            "name": "tank/vm-100-disk-0",
            "zfs_type": "volume",
            "mounted": False,
        }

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

    def test_mount_volume_helper_attaches_and_reloads_children(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = None
        repo.loop_attach.return_value = "/dev/loop0"

        with (
            patch.object(da, "_running_vm", return_value=None),
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()),
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm") as mock_zlm,
        ):
            result = da._mount_one_volume(self._volume_item(), repo, app)

        self.assertIsNone(result)
        repo.loop_attach.assert_called_once_with("/dev/zvol/tank/vm-100-disk-0")
        mock_zlm.lock.assert_called_once_with(
            "tank/vm-100-disk-0", "w", "loop-mount tank/vm-100-disk-0"
        )
        mock_reload.assert_called_once()
        mock_log.assert_any_call(
            "INFO: Attached tank/vm-100-disk-0 to read-only loop device /dev/loop0"
        )

    def test_mount_volume_helper_skips_attach_when_already_attached(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"

        with (
            patch.object(da, "_running_vm", return_value=None),
            patch.object(da, "find_tree_iter_by_full_name", return_value=None),
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "log_msg"),
            patch.object(da, "zlm"),
        ):
            result = da._mount_one_volume(self._volume_item(), repo, app)

        self.assertIsNone(result)
        repo.loop_attach.assert_not_called()
        mock_reload.assert_not_called()

    def test_mount_volume_helper_returns_reason_when_attach_fails(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = None
        repo.loop_attach.return_value = ""

        with (
            patch.object(da, "_running_vm", return_value=None),
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "zlm"),
        ):
            result = da._mount_one_volume(self._volume_item(), repo, app)

        self.assertEqual(result, "tank/vm-100-disk-0: could not attach a loop device")
        mock_reload.assert_not_called()
        mock_log.assert_any_call("WARN: Error attaching tank/vm-100-disk-0 to a loop device")

    def test_mount_partition_helper_mounts_at_derived_mountpoint(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository

        with (
            patch.object(da.paths, "get_zvol_mount_dir", return_value="/tmp/zm"),
            patch.object(da.os, "makedirs") as mock_makedirs,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            result = da._mount_one_volume_partition(self._part_item(), repo, app)

        self.assertIsNone(result)
        mountpoint = "/tmp/zm/tank/vm-100-disk-0/loop0p1"
        mock_makedirs.assert_called_once_with(mountpoint, exist_ok=True)
        mock_subprocess.run.assert_called_once_with(
            ["sudo", "mount", "-t", "ext4", "-o", "ro,noload", "/dev/loop0p1", mountpoint],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        mock_log.assert_any_call(f"INFO: Mounted /dev/loop0p1 at {mountpoint} (read-only)")

    def test_mount_partition_helper_refuses_partition_without_filesystem(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository

        with (
            patch.object(da.os, "makedirs") as mock_makedirs,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            result = da._mount_one_volume_partition(
                self._part_item(fstype="No filesystem", has_filesystem=False), repo, app
            )

        self.assertEqual(result, "/dev/loop0p1: no filesystem detected")
        mock_makedirs.assert_not_called()
        mock_subprocess.run.assert_not_called()
        mock_log.assert_any_call("WARN: Cannot mount /dev/loop0p1: no filesystem detected")

    def test_unmount_device_layers_fails_loudly_after_bounded_rounds(self):
        """A device that keeps reporting mounted stops at the round bound."""
        da = self._import_under_mock()
        repo = self._make_app().ctx.zfs_repository
        repo.device_mountpoint.return_value = "/tmp/zm/tank/vm-100-disk-0/loop0p1"

        with (
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            result = da._unmount_device_layers("/dev/loop0p1", repo)

        self.assertFalse(result)
        self.assertEqual(mock_subprocess.run.call_count, da._MAX_LOOP_UMOUNT_ROUNDS)
        mock_log.assert_any_call(
            f"FATAL: /dev/loop0p1 still reports mounted after "
            f"{da._MAX_LOOP_UMOUNT_ROUNDS} unmount rounds; not retrying further"
        )

    def test_mount_partition_helper_returns_reason_when_mount_fails(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository

        with (
            patch.object(da.paths, "get_zvol_mount_dir", return_value="/tmp/zm"),
            patch.object(da.os, "makedirs"),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=32, stderr="mount: unknown")
            result = da._mount_one_volume_partition(self._part_item(), repo, app)

        self.assertEqual(result, "/dev/loop0p1: mount: unknown")
        mock_log.assert_any_call("WARN: Error mounting /dev/loop0p1: mount: unknown")

    def test_unmount_partition_helper_umounts_by_device(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        # Pre-busy resolution, helper resolve, verify after the umount.
        repo.device_mountpoint.side_effect = [
            "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            "/tmp/zm/tank/vm-100-disk-0/loop0p1",
            None,
        ]

        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            result = da._unmount_one_volume_partition(self._part_item(mounted=True), repo, app)

        self.assertTrue(result)
        mock_subprocess.run.assert_called_once_with(
            ["sudo", "umount", "/dev/loop0p1"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        mock_log.assert_any_call(
            "INFO: Unmounted /dev/loop0p1 from /tmp/zm/tank/vm-100-disk-0/loop0p1"
        )

    def test_unmount_partition_helper_warns_dialog_when_busy(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.device_mountpoint.return_value = "/tmp/zm/tank/vm-100-disk-0/loop0p1"

        with (
            patch.object(da, "get_busy_processes", return_value=[(1234, "bash")]),
            patch.object(da, "_warn_busy") as mock_warn_busy,
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            result = da._unmount_one_volume_partition(self._part_item(mounted=True), repo, app)

        self.assertFalse(result)
        mock_warn_busy.assert_called_once()
        mock_log.assert_any_call("FATAL: Partition /dev/loop0p1 is busy; unmount aborted")
        mock_subprocess.run.assert_not_called()

    def test_unmount_partition_helper_fatal_on_umount_failure(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.device_mountpoint.return_value = "/tmp/zm/tank/vm-100-disk-0/loop0p1"

        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(
                returncode=1, stderr="umount: /tmp/zm/tank/vm-100-disk-0/loop0p1: not mounted"
            )
            result = da._unmount_one_volume_partition(self._part_item(mounted=True), repo, app)

        self.assertFalse(result)
        mock_log.assert_any_call(
            "FATAL: Error unmounting /dev/loop0p1: "
            "umount: /tmp/zm/tank/vm-100-disk-0/loop0p1: not mounted"
        )

    def test_unmount_partition_helper_idempotent_when_not_mounted(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.device_mountpoint.return_value = None

        with (
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            result = da._unmount_one_volume_partition(self._part_item(mounted=True), repo, app)

        self.assertTrue(result)
        mock_log.assert_any_call("VERB: /dev/loop0p1 is not mounted; nothing to unmount")
        mock_subprocess.run.assert_not_called()

    def test_unmount_volume_helper_unmounts_partitions_then_detaches(self):
        from zfs_repository import LoopPartition

        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"
        repo.loop_partitions.return_value = [
            LoopPartition("/dev/loop0p1", "ext4", "/tmp/zm/tank/vm-100-disk-0/loop0p1", True),
            LoopPartition("/dev/loop0p2", "", "", False),
        ]
        repo.loop_detach.return_value = True
        # Per-device mount answers, in call order: busy scan, helper resolve,
        # verify after the umount. p2 is not mounted.
        mounts = {
            "/dev/loop0p1": [
                "/tmp/zm/tank/vm-100-disk-0/loop0p1",
                "/tmp/zm/tank/vm-100-disk-0/loop0p1",
                None,
            ]
        }
        repo.device_mountpoint.side_effect = lambda dev: (
            mounts[dev].pop(0) if dev in mounts else None
        )

        with (
            patch.object(da, "find_tree_iter_by_full_name", return_value=MagicMock()),
            patch.object(da, "reload_row_children") as mock_reload,
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            result = da._unmount_one_volume(self._volume_item(), repo, app)

        self.assertTrue(result)
        mock_subprocess.run.assert_called_once_with(
            ["sudo", "umount", "/dev/loop0p1"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        repo.loop_detach.assert_called_once_with("/dev/loop0")
        mock_reload.assert_called_once()
        mock_log.assert_any_call("INFO: Detached tank/vm-100-disk-0 from loop device /dev/loop0")

    def test_unmount_volume_helper_aborts_when_a_partition_is_busy(self):
        from zfs_repository import LoopPartition

        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = "/dev/loop0"
        repo.loop_partitions.return_value = [
            LoopPartition("/dev/loop0p1", "ext4", "/tmp/zm/tank/vm-100-disk-0/loop0p1", True),
        ]
        # Only the busy-scan resolution happens before the abort.
        mounts = {"/dev/loop0p1": ["/tmp/zm/tank/vm-100-disk-0/loop0p1"]}
        repo.device_mountpoint.side_effect = lambda dev: (
            mounts[dev].pop(0) if dev in mounts else None
        )

        with (
            patch.object(da, "get_busy_processes", return_value=[(1234, "vi")]),
            patch.object(da, "_warn_busy") as mock_warn_busy,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            result = da._unmount_one_volume(self._volume_item(), repo, app)

        self.assertFalse(result)
        mock_warn_busy.assert_called_once()
        mock_subprocess.run.assert_not_called()
        repo.loop_detach.assert_not_called()

    def test_unmount_volume_helper_idempotent_without_loop_device(self):
        da = self._import_under_mock()
        app = self._make_app()
        repo = app.ctx.zfs_repository
        repo.loop_find.return_value = None

        with (
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
        ):
            result = da._unmount_one_volume(self._volume_item(), repo, app)

        self.assertTrue(result)
        mock_log.assert_any_call(
            "VERB: tank/vm-100-disk-0 is not loop-attached; nothing to unmount"
        )
        mock_subprocess.run.assert_not_called()
        repo.loop_partitions.assert_not_called()
        repo.loop_detach.assert_not_called()


class TestUnmountShadowedMounts(unittest.TestCase):
    """Shadowed mounts are exposed by lifting covering ancestors."""

    def setUp(self):
        zlm._lock_refcounts.clear()

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.list_datasets.return_value = []

        def _prop(ds, prop):
            if prop == "mountpoint":
                return "/" + ds
            if prop == "mounted":
                return "yes"
            return "on"

        app.ctx.zfs_repository.get_property.side_effect = _prop
        return app

    @staticmethod
    def _result(returncode, stderr=""):
        return MagicMock(returncode=returncode, stderr=stderr)

    class _Ctx:
        """Collects call/log snapshots while the patches are active."""

        def __init__(self):
            self.run_calls = []
            self.log_calls = []

        def snapshot(self, da):
            self.run_calls = [c.args[0] for c in da.subprocess.run.call_args_list]
            self.log_calls = [c.args[0] for c in da.log_msg.call_args_list]
            self.lock_calls = list(da.zlm.locks.call_args_list)

    def test_unmount_lifts_covering_ancestor_and_restores(self):
        da = self._import_under_mock()
        app = self._make_app()
        ctx = self._Ctx()
        orphan_error = "cannot unmount '/tank/proxmox/Rocky': no such pool or dataset"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/proxmox/Rocky",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=True),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, orphan_error),  # Rocky unmount fails ENOENT
                self._result(0),  # lift: detach the covering root layer
                self._result(0),  # retry Rocky unmount
                self._result(0),  # restore: remount the lifted root
            ]
            da.on_datasets_unmount(app)
            ctx.snapshot(da)
        self.assertEqual(
            ctx.run_calls,
            [
                ["sudo", "zfs", "unmount", "tank/proxmox/Rocky"],
                ["sudo", "umount", "/tank"],
                ["sudo", "zfs", "unmount", "tank/proxmox/Rocky"],
                ["sudo", "zfs", "mount", "tank"],
            ],
        )
        self.assertIn(
            call("w", ["tank/proxmox/Rocky", "tank", "tank/proxmox"]),
            ctx.lock_calls,
        )
        self.assertTrue(any("to expose a shadowed mount" in t for t in ctx.log_calls))
        self.assertTrue(any("Remounted tank after exposing" in t for t in ctx.log_calls))
        self.assertTrue(any("Unmounted tank/proxmox/Rocky" in t for t in ctx.log_calls))

    def test_unmount_selection_covers_shadowed_descendants(self):
        da = self._import_under_mock()
        app = self._make_app()
        ctx = self._Ctx()

        class _FakeRow:
            def __init__(self, name):
                self.name = name
                self.mounted = "yes"
                self.ds_type = "filesystem"

        app.ctx.zfs_repository.list_datasets.return_value = [
            _FakeRow("tank/proxmox/Rocky"),
            _FakeRow("tank/proxmox/Stewie"),
        ]
        orphan_error = "cannot unmount '/tank/proxmox/Rocky': no such pool or dataset"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/proxmox",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=True),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, orphan_error),  # Rocky unmount fails ENOENT
                self._result(0),  # lift: detach the covering root layer
                self._result(0),  # retry Rocky unmount
                self._result(0),  # Stewie unmounts (now reachable)
                self._result(0),  # proxmox unmounts
                self._result(0),  # restore: remount the lifted root
            ]
            da.on_datasets_unmount(app)
            ctx.snapshot(da)
        self.assertEqual(
            ctx.run_calls,
            [
                ["sudo", "zfs", "unmount", "tank/proxmox/Rocky"],
                ["sudo", "umount", "/tank"],
                ["sudo", "zfs", "unmount", "tank/proxmox/Rocky"],
                ["sudo", "zfs", "unmount", "tank/proxmox/Stewie"],
                ["sudo", "zfs", "unmount", "tank/proxmox"],
                ["sudo", "zfs", "mount", "tank"],
            ],
        )
        self.assertTrue(any("Remounted tank after exposing" in t for t in ctx.log_calls))

    def test_unmount_parent_selection_lifts_itself_for_children(self):
        """Unselecting the cover itself: it is lifted first, not re-unmounted."""
        da = self._import_under_mock()
        app = self._make_app()
        ctx = self._Ctx()

        class _FakeRow:
            def __init__(self, name):
                self.name = name
                self.mounted = "yes"
                self.ds_type = "filesystem"

        app.ctx.zfs_repository.list_datasets.return_value = [
            _FakeRow("tank/proxmox/Rocky"),
            _FakeRow("tank/proxmox"),
        ]
        orphan_error = "cannot unmount '/tank/proxmox/Rocky': no such pool or dataset"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "pool",
                        "name": "tank",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=True),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, orphan_error),  # Rocky unmount fails ENOENT
                self._result(0),  # lift: detach the selected root layer itself
                self._result(0),  # retry Rocky unmount
                self._result(0),  # proxmox unmounts (the selected target)
            ]
            da.on_datasets_unmount(app)
            ctx.snapshot(da)
        self.assertEqual(
            ctx.run_calls,
            [
                ["sudo", "zfs", "unmount", "tank/proxmox/Rocky"],
                ["sudo", "umount", "/tank"],
                ["sudo", "zfs", "unmount", "tank/proxmox/Rocky"],
                ["sudo", "zfs", "unmount", "tank/proxmox"],
            ],
        )
        # The lifted root is itself an unmount target: nothing is remounted.
        self.assertFalse(any(c[:3] == ["sudo", "zfs", "mount"] for c in ctx.run_calls))

    def test_unmount_fatals_when_cover_cannot_be_lifted(self):
        da = self._import_under_mock()
        app = self._make_app()
        ctx = self._Ctx()
        orphan_error = "cannot unmount '/tank/proxmox/Rocky': no such pool or dataset"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/proxmox/Rocky",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=True),
            patch.object(da, "mounts_stacked_on", return_value=[]),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, orphan_error),  # Rocky unmount fails ENOENT
                self._result(1, "umount: /tank: target is busy"),  # lift fails
            ]
            da.on_datasets_unmount(app)
            ctx.snapshot(da)
        self.assertEqual(len(ctx.run_calls), 2)
        fatal = [t for t in ctx.log_calls if "covered by tank" in t]
        self.assertTrue(fatal, f"expected a covering-ancestor FATAL: {ctx.log_calls}")
        self.assertTrue(all(t.startswith("FATAL:") for t in fatal))
        self.assertIn("mounted at /tank", fatal[0])
        self.assertIn("umount: /tank: target is busy", fatal[0])
        self.assertIn("No mount or process holding /tank was found", fatal[0])
        # The lift FATAL is the whole story: no generic follow-up FATAL.
        self.assertEqual(len([t for t in ctx.log_calls if t.startswith("FATAL:")]), 1)

    def test_lift_failure_names_what_holds_the_cover(self):
        """The cover's own holders — mounts stacked on it, processes — are named."""
        from zfs_repository import StackedMount

        da = self._import_under_mock()
        app = self._make_app()
        ctx = self._Ctx()
        stacked = [StackedMount(mountpoint="/tank/scratch", fstype="tmpfs", source="tmpfs")]

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/proxmox/Rocky",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            # selection busy gate, lift busy gate, then the post-failure probe
            patch.object(da, "get_busy_processes", side_effect=[[], [], [("77", "rsync")]]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=True),
            patch.object(da, "mounts_stacked_on", return_value=stacked),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, "cannot unmount '/tank/proxmox/Rocky': unmount failed"),
                self._result(1, "umount: /tank: target is busy"),
            ]
            da.on_datasets_unmount(app)
            ctx.snapshot(da)
        fatal = [t for t in ctx.log_calls if "covered by tank" in t]
        self.assertTrue(fatal, ctx.log_calls)
        self.assertIn("mounted on top of it: tmpfs at /tank/scratch (tmpfs)", fatal[0])
        self.assertIn("in use by: rsync (PID 77)", fatal[0])

    def test_unmount_lifts_cover_when_leftover_directory_masks_enoent(self):
        """Production regression (2026-11-08, stewie): a leftover empty
        directory of the same name inside the cover makes the by-name unmount
        fail with "unmount failed" (EINVAL), not "no such pool or dataset".
        The path test still sees the mount as hidden and lifts the cover."""
        da = self._import_under_mock()
        app = self._make_app()
        ctx = self._Ctx()
        masked = "cannot unmount '/tank/zfsutilities': unmount failed"

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/zfsutilities",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=True),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, masked),  # by-name unmount hits the leftover dir
                self._result(0),  # lift: exact-layer umount of the cover
                self._result(0),  # retry succeeds (path reaches the mount)
                self._result(0),  # restore: remount the lifted cover
            ]
            da.on_datasets_unmount(app)
            ctx.snapshot(da)
        self.assertEqual(
            ctx.run_calls,
            [
                ["sudo", "zfs", "unmount", "tank/zfsutilities"],
                ["sudo", "umount", "/tank"],
                ["sudo", "zfs", "unmount", "tank/zfsutilities"],
                ["sudo", "zfs", "mount", "tank"],
            ],
        )
        self.assertFalse(any(t.startswith("FATAL:") for t in ctx.log_calls), ctx.log_calls)

    def test_unmount_reachable_failure_does_not_lift(self):
        """A failure on a reachable mount is a plain error, never a lift."""
        da = self._import_under_mock()
        app = self._make_app()
        ctx = self._Ctx()

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/zfsutilities",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=False),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, "cannot unmount '/tank/zfsutilities': unmount failed"),
            ]
            da.on_datasets_unmount(app)
            ctx.snapshot(da)
        self.assertEqual(ctx.run_calls, [["sudo", "zfs", "unmount", "tank/zfsutilities"]])
        self.assertTrue(any(t.startswith("FATAL: Error unmounting") for t in ctx.log_calls))

    def test_lift_with_only_non_path_covers_names_them(self):
        """Every covering ancestor has a non-path mountpoint: say so, once."""
        da = self._import_under_mock()
        app = self._make_app()
        ctx = self._Ctx()

        def _prop(ds, prop):
            if prop == "mountpoint":
                return "legacy" if ds != "tank/proxmox/Rocky" else "/tank/proxmox/Rocky"
            if prop == "mounted":
                return "yes"
            return "on"

        app.ctx.zfs_repository.get_property.side_effect = _prop

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/proxmox/Rocky",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=True),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, "cannot unmount '/tank/proxmox/Rocky': unmount failed"),
            ]
            da.on_datasets_unmount(app)
            ctx.snapshot(da)
        fatals = [t for t in ctx.log_calls if t.startswith("FATAL:")]
        self.assertEqual(len(fatals), 1, ctx.log_calls)
        self.assertIn("none of its covering ancestors (tank, tank/proxmox)", fatals[0])

    def test_unmount_lift_skips_unusable_mountpoint_candidates(self):
        """A lift candidate without a usable mountpoint is skipped, not run."""
        da = self._import_under_mock()
        app = self._make_app()
        ctx = self._Ctx()
        orphan_error = "cannot unmount '/tank/proxmox/Rocky': no such pool or dataset"

        def _prop(ds, prop):
            if prop == "mountpoint":
                return "legacy" if ds == "tank" else "/" + ds
            if prop == "mounted":
                return "yes"
            return "on"

        app.ctx.zfs_repository.get_property.side_effect = _prop

        with (
            patch.object(
                da,
                "get_tree_selection_items",
                return_value=[
                    {
                        "type": "dataset",
                        "name": "tank/proxmox/Rocky",
                        "zfs_type": "filesystem",
                        "mounted": True,
                    }
                ],
            ),
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "update_mounted_states"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=True),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, orphan_error),  # Rocky unmount fails ENOENT
                self._result(0),  # lift tank/proxmox (tank skipped: legacy)
                self._result(0),  # retry Rocky unmount
                self._result(0),  # restore: remount tank/proxmox
            ]
            da.on_datasets_unmount(app)
            ctx.snapshot(da)
        self.assertEqual(
            ctx.run_calls,
            [
                ["sudo", "zfs", "unmount", "tank/proxmox/Rocky"],
                ["sudo", "umount", "/tank/proxmox"],
                ["sudo", "zfs", "unmount", "tank/proxmox/Rocky"],
                ["sudo", "zfs", "mount", "tank/proxmox"],
            ],
        )
        self.assertTrue(any("not a usable path" in t for t in ctx.log_calls))


class TestMountRepair(unittest.TestCase):
    """Plan/execute/approve the mount-order repair engine."""

    def setUp(self):
        zlm._lock_refcounts.clear()

    def _import_under_mock(self):
        with mock_gtk():
            da = import_gui_fresh("dataset_actions")

            return da

    def _make_app(self):
        app = MagicMock()
        app.ctx.zfs_repository = MagicMock()
        app.ctx.zfs_repository.list_datasets.return_value = []

        def _prop(ds, prop):
            if prop == "mountpoint":
                return "/" + ds
            if prop == "mounted":
                return "yes"
            return "on"

        app.ctx.zfs_repository.get_property.side_effect = _prop
        return app

    @staticmethod
    def _result(returncode, stderr=""):
        return MagicMock(returncode=returncode, stderr=stderr)

    def _plan(self, unmount=None, remount=None, fixes=None):
        return {
            "rows": [{"name": "tank/a/b", "mountpoint": "/tank/a/b"}],
            "unmount": unmount or ["tank/a/b", "tank/a", "tank"],
            "remount": remount or ["tank", "tank/a", "tank/a/b"],
            "property_fixes": fixes
            or [{"dataset": "tank", "property": "canmount", "value": "on", "was": "noauto"}],
        }

    def test_plan_computes_orders_and_fixes(self):
        da = self._import_under_mock()
        app = self._make_app()
        rows = [{"name": "tank/a/b", "mountpoint": "/tank/a/b"}]
        with (
            patch.object(da, "find_mount_order_problems", return_value=rows),
            patch.object(
                da,
                "mount_order_property_fixes",
                return_value=[
                    {"dataset": "tank", "property": "canmount", "value": "on", "was": "noauto"}
                ],
            ),
        ):
            plan = da.plan_mount_repair(app)
        self.assertEqual(plan["unmount"], ["tank/a/b", "tank/a", "tank"])
        self.assertEqual(plan["remount"], ["tank", "tank/a", "tank/a/b"])
        self.assertEqual(plan["property_fixes"][0]["dataset"], "tank")

    def test_plan_scope_limits_rows(self):
        da = self._import_under_mock()
        app = self._make_app()
        rows = [
            {"name": "tank/a/b", "mountpoint": "/tank/a/b"},
            {"name": "other/x", "mountpoint": "/other/x"},
        ]
        with (
            patch.object(da, "find_mount_order_problems", return_value=rows),
            patch.object(da, "mount_order_property_fixes", return_value=[]),
        ):
            plan = da.plan_mount_repair(app, scope="tank")
        self.assertEqual([r["name"] for r in plan["rows"]], ["tank/a/b"])
        self.assertNotIn("other/x", plan["unmount"])

    def test_plan_returns_none_when_clean(self):
        da = self._import_under_mock()
        app = self._make_app()
        with patch.object(da, "find_mount_order_problems", return_value=[]):
            self.assertIsNone(da.plan_mount_repair(app))

    # --- Unmounted parents (the stewie shape, 2026-12-06) ---

    @staticmethod
    def _parent_row(name="tank", mountpoint="/tank", children=("tank/a", "tank/b")):
        return {
            "name": name,
            "mountpoint": mountpoint,
            "kind": "unmounted_parent",
            "children": [
                {"name": child, "mountpoint": f"{mountpoint}/{child.rsplit('/', 1)[-1]}"}
                for child in children
            ],
        }

    @staticmethod
    def _gap_state(unmounted=("tank",), mountpoints=None, off=()):
        """get_property answers: *unmounted* datasets report mounted=no, the rest yes.

        Datasets in *off* report canmount=off, the others canmount=on.
        """

        def _prop(ds, prop):
            if prop == "mountpoint":
                return (mountpoints or {}).get(ds, "/" + ds)
            if prop == "mounted":
                return "no" if ds in unmounted else "yes"
            return "off" if ds in off else "on"

        return _prop

    def _gap_plan(self, da, app, rows):
        with (
            patch.object(da, "find_mount_order_problems", return_value=rows),
            patch.object(da, "mount_order_property_fixes", return_value=[]),
        ):
            return da.plan_mount_repair(app)

    def test_plan_for_unmounted_parent_unmounts_children_then_mounts_it_first(self):
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = self._gap_state()
        plan = self._gap_plan(da, app, [self._parent_row()])
        # The parent is not mounted, so only its children come down.
        self.assertEqual(plan["unmount"], ["tank/a", "tank/b"])
        self.assertEqual(plan["remount"], ["tank", "tank/a", "tank/b"])

    def test_plan_orders_by_mountpoint_not_by_name(self):
        # zother's name sorts before tank, but its mountpoint sits beneath
        # tank's. Mounted by name first, tank would then cover it.
        row = self._parent_row(children=("zother",))
        row["children"][0]["mountpoint"] = "/tank/z"
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = self._gap_state(
            mountpoints={"zother": "/tank/z"}
        )
        plan = self._gap_plan(da, app, [row])
        self.assertEqual(plan["unmount"], ["zother"])
        self.assertEqual(plan["remount"], ["tank", "zother"])

    def test_plan_leaves_a_canmount_off_ancestor_out_of_the_remount(self):
        row = {
            "name": "tank",
            "mountpoint": "/tank",
            "kind": "unmounted_parent",
            "children": [{"name": "tank/box/s", "mountpoint": "/tank/box/s"}],
        }
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = self._gap_state(
            unmounted=("tank", "tank/box"), off=("tank/box",)
        )
        plan = self._gap_plan(da, app, [row])
        self.assertEqual(plan["unmount"], ["tank/box/s"])
        self.assertEqual(plan["remount"], ["tank", "tank/box/s"])  # tank/box is canmount=off

    def test_plan_scope_keeps_a_child_mounted_outside_the_scope(self):
        # Scoped to the parent, its children come along whatever their names.
        row = self._parent_row(children=("zother",))
        row["children"][0]["mountpoint"] = "/tank/z"
        da = self._import_under_mock()
        app = self._make_app()
        app.ctx.zfs_repository.get_property.side_effect = self._gap_state(
            mountpoints={"zother": "/tank/z"}
        )
        with (
            patch.object(da, "find_mount_order_problems", return_value=[row]),
            patch.object(da, "mount_order_property_fixes", return_value=[]),
        ):
            plan = da.plan_mount_repair(app, scope="tank")
        self.assertEqual(plan["remount"], ["tank", "zother"])

    def test_execute_unmounts_children_then_mounts_parent_and_children(self):
        da = self._import_under_mock()
        app = self._make_app()
        plan = {
            "rows": [self._parent_row()],
            "unmount": ["tank/a", "tank/b"],
            "remount": ["tank", "tank/a", "tank/b"],
            "property_fixes": [
                {"dataset": "tank", "property": "canmount", "value": "on", "was": "noauto"}
            ],
        }
        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg") as mock_log,
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=False),
            patch.object(da, "_mount_hidden", return_value=False),
        ):
            mock_subprocess.run.return_value = MagicMock(returncode=0, stderr="")
            ok = da.execute_mount_repair(app, plan)
            run_calls = [c.args[0] for c in mock_subprocess.run.call_args_list]
            log_calls = [c.args[0] for c in mock_log.call_args_list]
        self.assertTrue(ok)
        self.assertEqual(
            run_calls,
            [
                ["sudo", "zfs", "set", "canmount=on", "tank"],
                ["sudo", "zfs", "unmount", "tank/a"],
                ["sudo", "zfs", "unmount", "tank/b"],
                ["sudo", "zfs", "mount", "tank"],
                ["sudo", "zfs", "mount", "tank/a"],
                ["sudo", "zfs", "mount", "tank/b"],
            ],
        )
        self.assertTrue(any("Set canmount=on on tank" in text for text in log_calls))
        self.assertTrue(any("Repaired mount order" in text for text in log_calls))

    def test_unmount_order_brings_a_reachable_member_down_before_exposing_a_hidden_one(self):
        # tank is unmounted: tank/orphan is mounted but hidden, tank/live is
        # mounted and reachable. Exposing the orphan mounts tank, which
        # would cover tank/live — so tank/live comes down first.
        da = self._import_under_mock()
        app = self._make_app()
        with patch.object(
            da, "_mount_hidden", side_effect=lambda name, repo: name.endswith("orphan")
        ):
            order = da._unmount_order(["tank/orphan", "tank/live"], app.ctx.zfs_repository)
        self.assertEqual(order, ["tank/live", "tank/orphan"])

    def test_unmount_order_keeps_a_cover_behind_its_hidden_members(self):
        # tank covers the hidden members and is reachable, yet it must wait:
        # it is detached only once they are down. An unrelated reachable
        # member moves ahead.
        names = ["tank/three/proxmox/Rocky", "tank/zfsutilities", "other/x", "tank"]
        hidden = ("tank/three/proxmox/Rocky", "tank/zfsutilities")
        da = self._import_under_mock()
        app = self._make_app()
        with patch.object(da, "_mount_hidden", side_effect=lambda name, repo: name in hidden):
            order = da._unmount_order(names, app.ctx.zfs_repository)
        self.assertEqual(
            order, ["other/x", "tank/three/proxmox/Rocky", "tank/zfsutilities", "tank"]
        )

    def test_execute_mixed_state_converges_in_one_run(self):
        # A hidden orphan under the unmounted tank, beside a reachable
        # sibling whose name sorts after it. The plan lists the orphan
        # first. Exposing it mounts tank, which covers the sibling if the
        # sibling is still mounted; the repair brings the sibling down
        # first, so one run repairs both.
        da = self._import_under_mock()
        app = self._make_app()
        plan = {
            "rows": [
                {"name": "tank/hidden", "mountpoint": "/tank/hidden", "kind": "unreachable"},
                self._parent_row(children=("tank/live",)),
            ],
            "unmount": ["tank/hidden", "tank/live"],
            "remount": ["tank", "tank/hidden", "tank/live"],
            "property_fixes": [],
        }
        state = {"mounted": {"tank/hidden", "tank/live"}, "live_covered": False}
        hidden_error = "cannot unmount: no such pool or dataset"

        def _unreachable(path):
            # The orphan's path resolves only once tank is mounted. The
            # sibling's path is covered from the moment tank is mounted
            # over it, until the sibling is mounted again on top.
            if path == "/tank/hidden":
                return "tank" not in state["mounted"]
            return path == "/tank/live" and state["live_covered"]

        def _prop(ds, prop):
            if prop == "mountpoint":
                return "/" + ds
            if prop == "mounted":
                return "yes" if ds in state["mounted"] else "no"
            return "on"

        def _zfs(cmd, **kwargs):
            name = cmd[3]
            if cmd[2] == "unmount":
                if _unreachable("/" + name):
                    return self._result(1, hidden_error)
                state["mounted"].discard(name)
                return self._result(0)
            if name in state["mounted"]:
                return self._result(0)  # already mounted: libzfs changes nothing
            if name == "tank" and "tank/live" in state["mounted"]:
                state["live_covered"] = True  # tank went up over an earlier mount
            state["mounted"].add(name)
            return self._result(0)

        app.ctx.zfs_repository.get_property.side_effect = _prop
        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess") as mock_subprocess,
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", side_effect=_unreachable),
        ):
            mock_subprocess.run.side_effect = _zfs
            ok = da.execute_mount_repair(app, plan)
            run_calls = [c.args[0] for c in mock_subprocess.run.call_args_list]
        self.assertTrue(ok)
        self.assertFalse(state["live_covered"])
        self.assertEqual(
            run_calls,
            [
                ["sudo", "zfs", "unmount", "tank/live"],
                ["sudo", "zfs", "unmount", "tank/hidden"],
                ["sudo", "zfs", "mount", "tank"],
                ["sudo", "zfs", "unmount", "tank/hidden"],
                ["sudo", "zfs", "mount", "tank"],
                ["sudo", "zfs", "mount", "tank/hidden"],
                ["sudo", "zfs", "mount", "tank/live"],
            ],
        )

    def test_repair_plan_text_lists_an_unmounted_parent_with_its_children(self):
        da = self._import_under_mock()
        plan = {
            "rows": [self._parent_row()],
            "unmount": ["tank/a", "tank/b"],
            "remount": ["tank", "tank/a", "tank/b"],
            "property_fixes": [],
        }
        text = da._format_repair_plan(plan)
        self.assertIn(
            "The following datasets are not mounted while their children are. "
            "Each is mounted first, then its children on top:",
            text,
        )
        self.assertIn("• tank (mountpoint /tank) — children: tank/a, tank/b", text)
        self.assertNotIn("The following mounts are unreachable", text)
        self.assertIn("Unmount (shadowed covers lifted as needed):", text)

    def test_repair_plan_text_lists_unreachable_mounts_before_unmounted_parents(self):
        da = self._import_under_mock()
        plan = {
            "rows": [
                {"name": "tank/x", "mountpoint": "/tank/x", "kind": "unreachable"},
                self._parent_row(),
            ],
            "unmount": ["tank/x", "tank/a", "tank/b"],
            "remount": ["tank", "tank/x", "tank/a", "tank/b"],
            "property_fixes": [],
        }
        text = da._format_repair_plan(plan)
        self.assertLess(
            text.index("The following mounts are unreachable"),
            text.index("The following datasets are not mounted"),
        )
        self.assertIn("• tank/x (mountpoint /tank/x)", text)

    def test_execute_happy_path(self):
        da = self._import_under_mock()
        app = self._make_app()
        plan = self._plan()
        run_calls, log_calls = [], []
        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=False),
        ):
            da.subprocess.run.side_effect = [
                self._result(0),  # zfs set canmount=on tank
                self._result(0),  # unmount deepest-first
                self._result(0),
                self._result(0),
                self._result(0),  # remount shallowest-first
                self._result(0),
                self._result(0),
            ]
            ok = da.execute_mount_repair(app, plan)
            run_calls = [c.args[0] for c in da.subprocess.run.call_args_list]
            log_calls = [c.args[0] for c in da.log_msg.call_args_list]
        self.assertTrue(ok)
        self.assertEqual(
            run_calls,
            [
                ["sudo", "zfs", "set", "canmount=on", "tank"],
                ["sudo", "zfs", "unmount", "tank/a/b"],
                ["sudo", "zfs", "unmount", "tank/a"],
                ["sudo", "zfs", "unmount", "tank"],
                ["sudo", "zfs", "mount", "tank"],
                ["sudo", "zfs", "mount", "tank/a"],
                ["sudo", "zfs", "mount", "tank/a/b"],
            ],
        )
        self.assertTrue(any("Set canmount=on on tank" in t for t in log_calls))
        self.assertTrue(any("Repaired mount order" in t for t in log_calls))

    def test_execute_lifts_cover_with_exact_layer_umount(self):
        """Production regression (2026-11-09, stewie): ``zfs unmount <pool>``
        is recursive — it walks every mounted descendant and aborts with
        "no such pool or dataset" on the first shadowed one, so the cover is
        never lifted. The lift must be an exact-layer umount on the cover's
        mountpoint."""
        da = self._import_under_mock()
        app = self._make_app()
        plan = {
            "rows": [
                {"name": "tank/three/proxmox/Rocky", "mountpoint": "/tank/three/proxmox/Rocky"},
                {"name": "tank/zfsutilities", "mountpoint": "/tank/zfsutilities"},
            ],
            "unmount": [
                "tank/three/proxmox/Rocky",
                "tank/three/proxmox",
                "tank/three",
                "tank/zfsutilities",
                "tank",
            ],
            "remount": [
                "tank",
                "tank/three",
                "tank/three/proxmox",
                "tank/three/proxmox/Rocky",
                "tank/zfsutilities",
            ],
            "property_fixes": [],
        }
        covered = "cannot unmount '/tank/three/proxmox/Rocky': no such pool or dataset"
        run_calls, log_calls = [], []
        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            # Shadowed while the cover is in place; reachable once remounted.
            patch.object(da, "_mount_hidden", return_value=True),
            patch.object(da, "mountpoint_unreachable", return_value=False),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, covered),  # Rocky by-name unmount fails (shadowed)
                self._result(1, covered),  # retry still fails (cover in place)
                self._result(0),  # exact-layer lift: umount /tank
                self._result(0),  # Rocky unmount succeeds (now reachable)
                self._result(0),  # tank/three/proxmox unmounts
                self._result(0),  # tank/three unmounts
                self._result(0),  # tank/zfsutilities unmounts
                self._result(0),  # remount tank
                self._result(0),  # remount tank/three
                self._result(0),  # remount tank/three/proxmox
                self._result(0),  # remount Rocky
                self._result(0),  # remount tank/zfsutilities
            ]
            ok = da.execute_mount_repair(app, plan)
            run_calls = [c.args[0] for c in da.subprocess.run.call_args_list]
            log_calls = [c.args[0] for c in da.log_msg.call_args_list]
        self.assertTrue(ok)
        self.assertEqual(
            run_calls,
            [
                ["sudo", "zfs", "unmount", "tank/three/proxmox/Rocky"],
                ["sudo", "zfs", "unmount", "tank/three/proxmox/Rocky"],
                ["sudo", "umount", "/tank"],
                ["sudo", "zfs", "unmount", "tank/three/proxmox/Rocky"],
                ["sudo", "zfs", "unmount", "tank/three/proxmox"],
                ["sudo", "zfs", "unmount", "tank/three"],
                ["sudo", "zfs", "unmount", "tank/zfsutilities"],
                ["sudo", "zfs", "mount", "tank"],
                ["sudo", "zfs", "mount", "tank/three"],
                ["sudo", "zfs", "mount", "tank/three/proxmox"],
                ["sudo", "zfs", "mount", "tank/three/proxmox/Rocky"],
                ["sudo", "zfs", "mount", "tank/zfsutilities"],
            ],
        )
        # The recursive cascade is gone: the pool root is never zfs-unmounted.
        self.assertNotIn(["sudo", "zfs", "unmount", "tank"], run_calls)
        self.assertTrue(any("Repaired mount order" in t for t in log_calls))

    def test_execute_busy_refusal_runs_nothing(self):
        da = self._import_under_mock()
        app = self._make_app()
        plan = self._plan()
        run_calls, log_calls = [], []
        with (
            patch.object(da, "get_busy_processes", return_value=[(42, "bash")]),
            patch.object(da, "_warn_busy"),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
        ):
            ok = da.execute_mount_repair(app, plan)
            run_calls = [c.args[0] for c in da.subprocess.run.call_args_list]
            log_calls = [c.args[0] for c in da.log_msg.call_args_list]
        self.assertFalse(ok)
        self.assertEqual(run_calls, [])
        self.assertTrue(any(t.startswith("FATAL: Mount-order repair aborted") for t in log_calls))

    def test_execute_unmount_failure_remounts_and_fails(self):
        da = self._import_under_mock()
        app = self._make_app()
        plan = self._plan()
        run_calls, log_calls = [], []
        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            # The busy target is reachable; the remounted set stays hidden.
            patch.object(da, "_mount_hidden", return_value=False),
            patch.object(da, "mountpoint_unreachable", return_value=True),
        ):
            da.subprocess.run.side_effect = [
                self._result(0),  # zfs set canmount=on tank
                self._result(1, "cannot unmount 'tank/a/b': target is busy"),
                self._result(0),  # best-effort remount phase
                self._result(0),
                self._result(0),
            ]
            ok = da.execute_mount_repair(app, plan)
            run_calls = [c.args[0] for c in da.subprocess.run.call_args_list]
            log_calls = [c.args[0] for c in da.log_msg.call_args_list]
        self.assertFalse(ok)
        self.assertEqual(
            run_calls,
            [
                ["sudo", "zfs", "set", "canmount=on", "tank"],
                ["sudo", "zfs", "unmount", "tank/a/b"],
                ["sudo", "zfs", "mount", "tank"],
                ["sudo", "zfs", "mount", "tank/a"],
                ["sudo", "zfs", "mount", "tank/a/b"],
            ],
        )
        incomplete = [t for t in log_calls if "Mount-order repair incomplete" in t]
        self.assertTrue(incomplete, log_calls)
        self.assertTrue(incomplete[0].startswith("FATAL:"))
        self.assertIn("still unreachable (covered by a later mount): tank at /tank", incomplete[0])
        self.assertIn("tank/a/b at /tank/a/b", incomplete[0])
        self.assertIn("The Dashboard keeps warning", incomplete[0])
        self.assertIn("Resolve the failure above", incomplete[0])
        self.assertNotIn("may still be wrong", " ".join(log_calls))

    def test_execute_lifts_cover_when_leftover_directory_masks_enoent(self):
        """Production regression (2026-11-08, stewie): "unmount failed"
        (a leftover directory under the cover) still triggers the lift."""
        da = self._import_under_mock()
        app = self._make_app()
        plan = {
            "rows": [{"name": "tank/zfsutilities", "mountpoint": "/tank/zfsutilities"}],
            "unmount": ["tank/zfsutilities", "tank"],
            "remount": ["tank", "tank/zfsutilities"],
            "property_fixes": [],
        }
        masked = "cannot unmount '/tank/zfsutilities': unmount failed"
        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "_mount_hidden", return_value=True),
            patch.object(da, "mountpoint_unreachable", return_value=False),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, masked),  # by-name unmount hits the leftover dir
                self._result(1, masked),  # retry after the (no-op) remount pass
                self._result(0),  # exact-layer lift: umount /tank
                self._result(0),  # target unmounts
                self._result(0),  # remount tank
                self._result(0),  # remount tank/zfsutilities
            ]
            ok = da.execute_mount_repair(app, plan)
            run_calls = [c.args[0] for c in da.subprocess.run.call_args_list]
        self.assertTrue(ok)
        self.assertIn(["sudo", "umount", "/tank"], run_calls)
        self.assertNotIn(["sudo", "zfs", "unmount", "tank"], run_calls)

    def test_execute_aborted_but_clean_end_state_succeeds(self):
        """A mid-repair failure whose parents-first remount fixed everything
        is reported as success, not as a guess that order "may" be wrong."""
        da = self._import_under_mock()
        app = self._make_app()
        plan = self._plan()
        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "_mount_hidden", return_value=False),
            patch.object(da, "mountpoint_unreachable", return_value=False),
        ):
            da.subprocess.run.side_effect = [
                self._result(0),  # zfs set canmount=on tank
                self._result(1, "cannot unmount 'tank/a/b': target is busy"),
                self._result(0),  # remount phase
                self._result(0),
                self._result(0),
            ]
            ok = da.execute_mount_repair(app, plan)
            log_calls = [c.args[0] for c in da.log_msg.call_args_list]
        self.assertTrue(ok)
        self.assertTrue(any(t.startswith("INFO: Mount order is correct now") for t in log_calls))
        self.assertFalse(any("incomplete" in t for t in log_calls))

    def test_execute_reports_unmounted_leftovers(self):
        """Members left unmounted after the remount pass are listed."""
        da = self._import_under_mock()
        app = self._make_app()
        plan = self._plan()

        def _prop(ds, prop):
            if prop == "mountpoint":
                return "/" + ds
            if prop == "mounted":
                return "no" if ds == "tank/a" else "yes"
            return "on"

        app.ctx.zfs_repository.get_property.side_effect = _prop
        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "mountpoint_unreachable", return_value=False),
        ):
            da.subprocess.run.side_effect = [
                self._result(0),  # zfs set canmount=on tank
                self._result(0),  # unmount deepest-first
                self._result(0),
                self._result(0),
                self._result(0),  # remount tank
                self._result(1, "cannot mount 'tank/a': I/O error"),
                self._result(0),
            ]
            ok = da.execute_mount_repair(app, plan)
            log_calls = [c.args[0] for c in da.log_msg.call_args_list]
        self.assertFalse(ok)
        incomplete = [t for t in log_calls if "Mount-order repair incomplete" in t]
        self.assertTrue(incomplete, log_calls)
        self.assertIn("not mounted: tank/a", incomplete[0])
        self.assertIn("Datasets page", incomplete[0])

    def test_execute_hidden_member_without_cover_names_reason(self):
        """No mounted ancestor to lift: one specific FATAL, no bare repeat."""
        da = self._import_under_mock()
        app = self._make_app()
        plan = {
            "rows": [{"name": "tank", "mountpoint": "/tank"}],
            "unmount": ["tank"],
            "remount": ["tank"],
            "property_fixes": [],
        }
        with (
            patch.object(da, "get_busy_processes", return_value=[]),
            patch.object(da, "log_msg"),
            patch.object(da, "subprocess"),
            patch.object(da, "zlm"),
            patch.object(da, "_mount_hidden", return_value=True),
            patch.object(da, "mountpoint_unreachable", return_value=False),
        ):
            da.subprocess.run.side_effect = [
                self._result(1, "cannot unmount '/tank': unmount failed"),
                self._result(1, "cannot unmount '/tank': unmount failed"),
                self._result(0),  # remount phase
            ]
            da.execute_mount_repair(app, plan)
            log_calls = [c.args[0] for c in da.log_msg.call_args_list]
        could_not = [t for t in log_calls if "could not unmount tank" in t]
        self.assertEqual(len(could_not), 1, log_calls)
        self.assertIn("no mounted ancestor covers it", could_not[0])
        self.assertIn("unmount failed", could_not[0])

    def test_run_mount_repair_gates_on_approval(self):
        da = self._import_under_mock()
        app = self._make_app()
        plan = self._plan()
        with (
            patch.object(da, "plan_mount_repair", return_value=plan),
            patch.object(da, "_confirm_mount_repair", return_value=False),
            patch.object(da, "execute_mount_repair") as mock_execute,
            patch.object(da, "log_msg"),
        ):
            result = da.run_mount_repair(app)
        self.assertFalse(result)
        mock_execute.assert_not_called()

        with (
            patch.object(da, "plan_mount_repair", return_value=plan),
            patch.object(da, "_confirm_mount_repair", return_value=True),
            patch.object(da, "execute_mount_repair") as mock_execute,
            patch.object(da, "log_msg"),
        ):
            result = da.run_mount_repair(app)
        self.assertTrue(result)
        mock_execute.assert_called_once_with(app, plan)

    def test_run_mount_repair_reports_clean_state(self):
        da = self._import_under_mock()
        app = self._make_app()
        with (
            patch.object(da, "plan_mount_repair", return_value=None),
            patch.object(da, "log_msg") as mock_log,
        ):
            result = da.run_mount_repair(app)
        self.assertIsNone(result)
        mock_log.assert_called_once_with("INFO: Mount order is clean; nothing to repair")

    def test_repair_plan_text_warns_of_disruption(self):
        da = self._import_under_mock()
        text = da._format_repair_plan(self._plan())
        self.assertIn("unmounts and remounts the listed filesystems", text)
        self.assertIn("briefly inaccessible", text)
        self.assertIn("refuses to start while any is in use", text)
        # The plan sections stay intact beneath the notice.
        self.assertIn("The following mounts are unreachable", text)
        self.assertIn("Unmount (shadowed covers lifted as needed):", text)
        self.assertIn("Remount parents first:", text)
        self.assertIn("canmount noauto → on", text)

    def test_confirm_dialog_is_disruptive_warning_with_no_default(self):
        da = self._import_under_mock()
        app = self._make_app()
        with patch.object(da.Gtk, "MessageDialog") as mock_dialog:
            dialog = mock_dialog.return_value
            dialog.run.return_value = da.Gtk.ResponseType.NO
            approved = da._confirm_mount_repair(app, self._plan())
        self.assertFalse(approved)
        kwargs = mock_dialog.call_args.kwargs
        self.assertEqual(kwargs["message_type"], da.Gtk.MessageType.WARNING)
        self.assertEqual(kwargs["buttons"], da.Gtk.ButtonsType.YES_NO)
        # Enter must cancel, not start, the disruptive repair.
        dialog.set_default_response.assert_called_once_with(da.Gtk.ResponseType.NO)
        detail = dialog.format_secondary_text.call_args.args[0]
        self.assertIn("briefly inaccessible", detail)

        with patch.object(da.Gtk, "MessageDialog") as mock_dialog:
            mock_dialog.return_value.run.return_value = da.Gtk.ResponseType.YES
            approved = da._confirm_mount_repair(app, self._plan())
        self.assertTrue(approved)


class TestDeleteSnapshotsOffsiteCounterparts(unittest.TestCase):
    """_delete_snapshots cleans up online counterpart holds and refuses offline ones."""

    def _import_under_mock(self):
        with mock_gtk():
            return import_gui_fresh("dataset_actions")

    def _make_app(self, online_pools, holds_by_snap, config=None):
        app = MagicMock()
        repo = MagicMock()
        repo.list_pools.return_value = [SimpleNamespace(name=p) for p in online_pools]
        repo.list_holds.side_effect = lambda snap: [
            SimpleNamespace(snapshot=snap, tag=t) for t in holds_by_snap.get(snap, [])
        ]
        repo.release.return_value = True
        repo.destroy.return_value = True
        app.ctx = SimpleNamespace(
            zfs_repository=repo,
            config=config
            or {
                "checkagainst": {
                    "offsite_derived_active": True,
                    "offsite_derived": [
                        {"source_root": "poolA", "dest_root": "hub/poolA", "label": "offsite"},
                        {"source_root": "hub/poolA", "dest_root": "poolA", "label": "offsite"},
                        {"source_root": "hub", "dest_root": "<offsite>/hub", "label": "offsite"},
                    ],
                    "backup_derived": [],
                    "user_entries": [],
                }
            },
        )
        return app, repo

    def test_online_counterpart_hold_released_after_destroy(self):
        da = self._import_under_mock()
        app, repo = self._make_app(
            online_pools=["poolA", "hub"],
            holds_by_snap={
                "poolA/ds@offsite-1": ["offsite-hub"],
                "hub/poolA/ds@offsite-1": ["offsite-poolA"],
            },
        )
        snaps = [{"type": "snapshot", "dataset": "poolA/ds", "name": "offsite-1"}]
        holds = [
            {"type": "hold", "dataset": "poolA/ds", "snapshot": "offsite-1", "tag": "offsite-hub"}
        ]
        with (
            patch.object(da, "_confirm_yes_no", return_value=True) as mock_confirm,
            patch.object(da, "zlm") as mock_zlm,
            patch.object(da, "refresh_datasets_page"),
            patch.object(da, "log_msg"),
        ):
            da._delete_snapshots(app, snaps, selected_holds=holds)

        # Confirmation dialog names the reciprocal counterpart hold.
        self.assertIn("offsite-poolA on hub/poolA/ds@offsite-1", mock_confirm.call_args.args[2])
        # Both local and counterpart parent datasets are write-locked together.
        mock_zlm.locks.assert_called_once_with("w", ["poolA/ds", "hub/poolA/ds"])
        # Both local and counterpart holds released; snapshot destroyed.
        repo.release.assert_any_call("offsite-hub", "poolA/ds@offsite-1")
        repo.destroy.assert_called_once_with("poolA/ds@offsite-1")
        repo.release.assert_any_call("offsite-poolA", "hub/poolA/ds@offsite-1")

    def test_offline_counterpart_refused_on_cancel(self):
        da = self._import_under_mock()
        app, repo = self._make_app(
            online_pools=["hub"],
            holds_by_snap={"hub/ds@offsite-1": ["offsite-ext1"]},
        )
        snaps = [{"type": "snapshot", "dataset": "hub/ds", "name": "offsite-1"}]
        holds = [
            {"type": "hold", "dataset": "hub/ds", "snapshot": "offsite-1", "tag": "offsite-ext1"}
        ]
        with (
            patch.object(
                da, "_confirm_offline_counterpart_override", return_value=False
            ) as mock_ov,
            patch.object(da, "_confirm_yes_no") as mock_confirm,
            patch.object(da, "log_msg") as mock_log,
        ):
            da._delete_snapshots(app, snaps, selected_holds=holds)

        mock_ov.assert_called_once()
        mock_confirm.assert_not_called()
        repo.release.assert_not_called()
        repo.destroy.assert_not_called()
        logged = " ".join(c.args[0] for c in mock_log.call_args_list)
        self.assertIn("refused", logged)
        self.assertIn("ext1", logged)

    def test_offline_counterpart_override_allows_deletion(self):
        da = self._import_under_mock()
        app, repo = self._make_app(
            online_pools=["hub"],
            holds_by_snap={"hub/ds@offsite-1": ["offsite-ext1"]},
        )
        snaps = [{"type": "snapshot", "dataset": "hub/ds", "name": "offsite-1"}]
        holds = [
            {"type": "hold", "dataset": "hub/ds", "snapshot": "offsite-1", "tag": "offsite-ext1"}
        ]
        with (
            patch.object(da, "_confirm_offline_counterpart_override", return_value=True),
            patch.object(da, "_confirm_yes_no", return_value=True),
            patch.object(da, "zlm"),
            patch.object(da, "refresh_datasets_page"),
            patch.object(da, "log_msg") as mock_log,
        ):
            da._delete_snapshots(app, snaps, selected_holds=holds)

        repo.release.assert_called_once_with("offsite-ext1", "hub/ds@offsite-1")
        repo.destroy.assert_called_once_with("hub/ds@offsite-1")
        logged = " ".join(c.args[0] for c in mock_log.call_args_list)
        self.assertIn("Override accepted", logged)
        self.assertIn("zfsauditholds", logged)

    def test_destroy_failure_preserves_counterpart_hold(self):
        da = self._import_under_mock()
        app, repo = self._make_app(
            online_pools=["poolA", "hub"],
            holds_by_snap={
                "poolA/ds@offsite-1": ["offsite-hub"],
                "hub/poolA/ds@offsite-1": ["offsite-poolA"],
            },
        )
        repo.destroy.return_value = False
        snaps = [{"type": "snapshot", "dataset": "poolA/ds", "name": "offsite-1"}]
        holds = [
            {"type": "hold", "dataset": "poolA/ds", "snapshot": "offsite-1", "tag": "offsite-hub"}
        ]
        with (
            patch.object(da, "_confirm_yes_no", return_value=True),
            patch.object(da, "zlm"),
            patch.object(da, "diagnose_dataset_busy"),
            patch.object(da, "refresh_datasets_page"),
            patch.object(da, "log_msg"),
        ):
            da._delete_snapshots(app, snaps, selected_holds=holds)

        self.assertEqual(repo.release.call_args_list, [call("offsite-hub", "poolA/ds@offsite-1")])

    def test_online_counterpart_release_failure_warns(self):
        da = self._import_under_mock()
        app, repo = self._make_app(
            online_pools=["poolA", "hub"],
            holds_by_snap={
                "poolA/ds@offsite-1": ["offsite-hub"],
                "hub/poolA/ds@offsite-1": ["offsite-poolA"],
            },
        )
        repo.release.side_effect = [True, False]
        snaps = [{"type": "snapshot", "dataset": "poolA/ds", "name": "offsite-1"}]
        holds = [
            {"type": "hold", "dataset": "poolA/ds", "snapshot": "offsite-1", "tag": "offsite-hub"}
        ]
        with (
            patch.object(da, "_confirm_yes_no", return_value=True),
            patch.object(da, "zlm"),
            patch.object(da, "refresh_datasets_page"),
            patch.object(da, "log_msg") as mock_log,
        ):
            da._delete_snapshots(app, snaps, selected_holds=holds)

        logged = " ".join(c.args[0] for c in mock_log.call_args_list)
        self.assertIn("Error releasing counterpart hold", logged)
        self.assertIn("zfsauditholds", logged)

    def test_confirm_offline_counterpart_override_defaults_cancel_and_returns_choice(self):
        da = self._import_under_mock()
        parent = MagicMock()
        offline = [("hub/ds@offsite-1", "offsite-ext1", "ext1", "offsite-hub")]
        with (
            patch.object(da.Gtk, "MessageDialog") as mock_cls,
            patch.object(da, "run_dialog", return_value=da.Gtk.ResponseType.CANCEL) as mock_run,
        ):
            dlg = mock_cls.return_value
            self.assertFalse(da._confirm_offline_counterpart_override(parent, offline))
            dlg.set_default_response.assert_called_once_with(da.Gtk.ResponseType.CANCEL)
            mock_run.assert_called_once_with(dlg)
            dlg.destroy.assert_called_once()

        with (
            patch.object(da.Gtk, "MessageDialog") as mock_cls,
            patch.object(da, "run_dialog", return_value=da.Gtk.ResponseType.YES),
        ):
            self.assertTrue(da._confirm_offline_counterpart_override(parent, offline))

    def test_confirm_offline_counterpart_override_destroys_the_dialog_when_showing_fails(self):
        # The dimming wrapper can raise before the dialog answers: the
        # dialog goes away all the same, as every other dialog here does.
        da = self._import_under_mock()
        offline = [("hub/ds@offsite-1", "offsite-ext1", "ext1", "offsite-hub")]
        with (
            patch.object(da.Gtk, "MessageDialog") as mock_cls,
            patch.object(da, "run_dialog", side_effect=RuntimeError("sheet failed")),
            self.assertRaises(RuntimeError),
        ):
            da._confirm_offline_counterpart_override(MagicMock(), offline)
        mock_cls.return_value.destroy.assert_called_once()


if __name__ == "__main__":
    unittest.main()
