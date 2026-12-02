"""Tests for dataset_migrate_dialogs — the Migrate dialog's Datasets scope."""

import contextlib
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from test_support import capture_logs, mock_gtk, requires_gi
from zfs_repository import DatasetRow

pytestmark = requires_gi

TB = 10**12
GB = 1024**3  # zfs -H prints binary multiples
SNAP = "@migrate-2026-09-10T14:30-04:00"
SNAP_BARE = SNAP[1:]
VOL = "pool1/proxmox/vm-100-disk-0"
FS = "pool1/data/fs"
HOLD_STAGING = "hold/migrate_pool1_datasets/proxmox/vm-100-disk-0-migrating"


def _import():
    sys.modules.pop("dataset_migrate_dialogs", None)
    with mock_gtk(fresh=True):
        import dataset_migrate as dm
        import dataset_migrate_dialogs as dmd
        import zfs_repository

        return dmd, dm, zfs_repository


class _Iter:
    def __init__(self, index):
        self.index = index


class FakeStore:
    """ListStore stand-in: rows are lists; iteration is index based."""

    def __init__(self, rows=()):
        self.rows = [list(row) for row in rows]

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

    def get_value(self, it, col):
        return self.rows[it.index][col]

    def set_value(self, it, col, value):
        self.rows[it.index][col] = value


class FakeDatasetRunner:
    def __init__(self):
        self.running = False
        self.steps = []
        self.operation_detail = None
        self._on_complete = None
        self.starts = 0

    def set_steps(self, steps):
        self.steps = steps

    def start(self, on_complete=None):
        self.running = True
        self.starts += 1
        self._on_complete = on_complete

    def finish(self, cancelled=False, rc=0):
        self.running = False
        callback, self._on_complete = self._on_complete, None
        if callback:
            callback(cancelled=cancelled, rc=rc)


def _row(name, kind="volume", used="10G"):
    return DatasetRow(name, "-", kind, used, "-", used, "-", "-", "no")


def _repo(rows_by_pool=None, blocksize="16K"):
    repo = MagicMock()
    rows_by_pool = rows_by_pool or {"pool1": [_row("pool1", "filesystem", "1K"), _row(VOL)]}
    repo.list_datasets.side_effect = lambda pool, depth=None: list(rows_by_pool.get(pool, []))
    repo.get_properties.side_effect = lambda dataset, props: {
        prop: (blocksize if prop in ("volblocksize", "recordsize") else "lz4") for prop in props
    }
    return repo


def _state(**overrides):
    state = SimpleNamespace(
        scope="datasets",
        pool_name="pool1",
        holding_pools=["pool1", "pool2"],
        pool_free={"pool1": 40 * TB, "pool2": 40 * TB},
        snap_name=SNAP,
        workload_profiles={"big": _profile()},
        dataset_facts={},
        selected_datasets=[],
        pending_migrations=set(),
        dataset_profile="big",
        dataset_method="auto",
        dataset_route="in_place",
        dataset_holding_pool="",
        dataset_old_policy="discard",
        dataset_rate_limit="",
        dataset_typed="",
        root_pool="",
    )
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


def _profile():
    return {
        "description": "big",
        "applies_to": ["volume"],
        "properties": {"volblocksize": "64K", "compression": "zstd"},
    }


def _scope(dmd, state=None, repo=None):
    state = state or _state(workload_profiles={"big": _profile()}, dataset_typed="pool1")
    app = MagicMock()
    app.ctx = SimpleNamespace(zfs_repository=repo or _repo())
    button = MagicMock()
    button._action_tooltip = "static"
    changes = []
    scope = dmd.DatasetScope(app, state, button, lambda: changes.append(1))
    scope._store = FakeStore()
    return scope, app, button, changes


def _request(dm, entries, **overrides):
    kwargs = {
        "pool": "pool1",
        "entries": tuple(entries),
        "route": "in_place",
        "holding_pool": "",
        "old_policy": "discard",
        "profile_name": "big",
        "profile": _profile(),
        "snap_bare": SNAP_BARE,
        "rate_limit": "",
    }
    kwargs.update(overrides)
    return dm.DatasetMigrationRequest(**kwargs)


def _entry(dm, dataset=VOL, method="rewrite", **overrides):
    kwargs = {
        "dataset": dataset,
        "kind": "volume",
        "method": method,
        "route": "in_place",
        "source_blocksize": "16K",
        "target_blocksize": "64K",
        "property_sets": (("compression", "zstd"),),
        "holding_pool": "",
    }
    kwargs.update(overrides)
    return dm.DatasetMigration(**kwargs)


def _script(step):
    return " ".join(step.command[2:])


class TestLoadDatasetFacts(unittest.TestCase):
    def setUp(self):
        self.dmd, self.dm, self.zfs_repository = _import()

    def test_reads_kinds_children_and_names(self):
        repo = _repo(
            {
                "pool1": [
                    _row("pool1", "filesystem", "1K"),
                    _row(VOL),
                    _row(FS, "filesystem"),
                    _row(FS + "/child", "filesystem"),
                    _row(VOL + "-migrating"),
                    _row("pool1/sub@snap", "snapshot"),
                ]
            }
        )
        facts, names = self.dmd.load_dataset_facts(repo, "pool1")
        self.assertEqual([f.name for f in facts], [FS, FS + "/child", VOL])
        by_name = {f.name: f for f in facts}
        self.assertTrue(by_name[FS].has_children)
        self.assertEqual(by_name[FS].children, (FS + "/child",))
        self.assertEqual(by_name[FS].blocksize, "16K")
        self.assertEqual(by_name[VOL].blocksize, "16K")
        self.assertEqual(by_name[VOL].used, 10 * GB)
        self.assertFalse(by_name[VOL].has_children)
        self.assertEqual(
            names, {"pool1", VOL, FS, FS + "/child", VOL + "-migrating", "pool1/sub@snap"}
        )

    def test_failures_warn_and_degrade(self):
        repo = MagicMock()
        repo.list_datasets.side_effect = RuntimeError("boom")
        with capture_logs() as logs:
            self.assertEqual(self.dmd.load_dataset_facts(repo, "pool1"), ([], set()))
            self.assertEqual(self.dmd.pool_dataset_names(repo, "pool1"), set())
        self.assertTrue(any("Could not list the datasets of pool 'pool1'" in line for line in logs))
        repo = _repo({"pool1": [_row("pool1", "filesystem", "1K"), _row(VOL)]})
        repo.get_properties.side_effect = RuntimeError("denied")
        with capture_logs() as logs:
            facts, _names = self.dmd.load_dataset_facts(repo, "pool1")
        self.assertEqual(facts, [])
        self.assertTrue(any(f"Could not read the properties of {VOL}" in line for line in logs))

    def test_properties_come_from_one_batched_read(self):
        # One subprocess for the whole pool; a dataset the batch does not
        # answer for falls back to its own read.
        repo = _repo({"pool1": [_row("pool1", "filesystem", "1K"), _row(VOL), _row(FS)]})
        repo.get_properties.side_effect = lambda dataset, props: {
            "volblocksize": "8K",
            "recordsize": "8K",
        }
        repo.get_properties_recursive.return_value = {VOL: {"volblocksize": "32K"}}
        facts, _names = self.dmd.load_dataset_facts(repo, "pool1")
        by_name = {f.name: f for f in facts}
        self.assertEqual(by_name[VOL].blocksize, "32K")
        self.assertEqual(by_name[FS].blocksize, "8K")
        repo.get_properties_recursive.assert_called_once()
        repo.get_properties.assert_called_once()
        self.assertEqual(repo.get_properties.call_args.args[0], FS)


class TestChangeHandlers(unittest.TestCase):
    def setUp(self):
        self.dmd, self.dm, self.zfs_repository = _import()

    def test_toggle_adds_and_removes_only_eligible_rows(self):
        state = _state()
        store = FakeStore(
            [
                [False, VOL, "volume", "16K", "10G", "", True],
                [False, FS, "filesystem", "16K", "1G", "has children", False],
            ]
        )
        calls = []
        on_change = lambda: calls.append(1)
        self.dmd._on_dataset_toggled(None, 0, store, state, on_change)
        self.assertEqual(state.selected_datasets, [VOL])
        self.assertTrue(store.rows[0][0])
        self.dmd._on_dataset_toggled(None, 0, store, state, on_change)
        self.assertEqual(state.selected_datasets, [])
        self.assertFalse(store.rows[0][0])
        self.dmd._on_dataset_toggled(None, 1, store, state, on_change)
        self.assertEqual(state.selected_datasets, [])
        self.assertFalse(store.rows[1][0])
        self.assertEqual(len(calls), 2)

    def test_choice_and_entry_handlers(self):
        state = _state()
        calls = []
        on_change = lambda *_a: calls.append(1)
        radio = MagicMock()
        radio.get_active.return_value = True
        self.dmd._on_choice_toggled(radio, "holding", "dataset_route", state, on_change)
        self.assertEqual(state.dataset_route, "holding")
        radio.get_active.return_value = False
        self.dmd._on_choice_toggled(radio, "in_place", "dataset_route", state, on_change)
        self.assertEqual(state.dataset_route, "holding")  # deactivation signal ignored
        combo = MagicMock()
        combo.get_active_text.return_value = "pool2"
        self.dmd.on_combo_changed(combo, "dataset_holding_pool", state, on_change)
        self.assertEqual(state.dataset_holding_pool, "pool2")
        entry = MagicMock()
        entry.get_text.return_value = "100m"
        self.dmd._on_entry_changed(entry, "dataset_rate_limit", state, on_change)
        self.assertEqual(state.dataset_rate_limit, "100m")
        entry.get_text.return_value = MagicMock()
        self.dmd._on_entry_changed(entry, "dataset_typed", state, on_change)
        self.assertEqual(state.dataset_typed, "")
        combo.get_active_text.return_value = "media"
        self.dmd.on_combo_changed(combo, "dataset_profile", state, on_change)
        self.assertEqual(state.dataset_profile, "media")
        # An empty or non-text answer leaves the attribute alone.
        for answer in ("", None, MagicMock()):
            combo.get_active_text.return_value = answer
            self.dmd.on_combo_changed(combo, "dataset_profile", state, on_change)
            self.assertEqual(state.dataset_profile, "media")
        # Every handler above reported the change: one active radio (the
        # deactivation signal did not), two entry edits, and five combo answers.
        self.assertEqual(len(calls), 8)


class TestScopeReview(unittest.TestCase):
    def setUp(self):
        self.dmd, self.dm, self.zfs_repository = _import()

    def _refreshed(self, state, repo=None):
        scope, _app, button, _changes = _scope(self.dmd, state, repo)
        plan = scope.refresh()
        return scope, button, plan

    def test_list_rows_and_the_typed_gate(self):
        state = _state(selected_datasets=[VOL], dataset_typed="")
        scope, button, plan = self._refreshed(state)
        self.assertEqual([row[1] for row in scope._store.rows], [VOL])
        self.assertEqual(scope._store.rows[0][0], True)  # ticked from the selection
        self.assertEqual(scope._store.rows[0][6], True)  # eligible
        self.assertEqual(plan.entries[0].method, "rewrite")
        self.assertFalse(button.set_sensitive.call_args.args[0])
        self.assertEqual(button.set_tooltip_text.call_args.args[0], "Type the pool name to confirm")
        state.dataset_typed = "pool1"
        scope.refresh()
        self.assertEqual(button.set_sensitive.call_args.args[0], True)
        self.assertEqual(button.set_tooltip_text.call_args.args[0], "static")
        self.assertTrue(
            any(
                "Type the pool name 'pool1' exactly" in str(c.args[0])
                for c in scope._typed_hint.set_text.call_args_list
            )
        )

    def test_nothing_ticked_names_the_missing_selection(self):
        _scope, button, plan = self._refreshed(_state(dataset_typed="pool1"))
        self.assertIn("Select at least one dataset to migrate.", plan.problems)
        self.assertEqual(
            button.set_tooltip_text.call_args.args[0], "Select at least one dataset to migrate."
        )

    def test_properties_only_needs_no_typed_confirmation(self):
        state = _state(selected_datasets=[VOL], dataset_typed="")
        repo = _repo(blocksize="64K")
        _scope, button, plan = self._refreshed(state, repo)
        self.assertEqual(plan.entries[0].method, "properties")
        self.assertTrue(button.set_sensitive.call_args.args[0])

    def test_bad_rate_limit_is_a_problem(self):
        state = _state(selected_datasets=[VOL], dataset_typed="pool1", dataset_rate_limit="fast")
        scope, button, _plan = self._refreshed(state)
        self.assertIn("Invalid bandwidth limit: 'fast'", scope.problems)
        self.assertEqual(
            button.set_tooltip_text.call_args.args[0], "Invalid bandwidth limit: 'fast'"
        )

    def test_holding_row_and_combo_follow_the_route(self):
        state = _state(selected_datasets=[VOL], dataset_typed="pool1", dataset_route="holding")
        scope, _button, _plan = self._refreshed(state)
        self.assertTrue(scope._holding_row.set_visible.call_args.args[0])
        self.assertEqual(state.dataset_holding_pool, "pool2")  # never the source pool
        # mock_gtk shares one ComboBoxText, so count only this pool's entry.
        self.assertEqual(
            [c.args[0] for c in scope._holding_combo.append_text.call_args_list].count("pool2"), 1
        )
        state.dataset_route = "in_place"
        scope.refresh()
        self.assertFalse(scope._holding_row.set_visible.call_args.args[0])

    def test_facts_load_once_per_pool_and_reload_on_change(self):
        repo = _repo()
        state = _state(dataset_typed="pool1")
        scope, _button, _plan = self._refreshed(state, repo)
        scope.refresh()
        self.assertEqual(repo.list_datasets.call_count, 1)
        self.assertEqual(list(state.dataset_facts), ["pool1"])
        state.pool_name = "pool2"
        scope.refresh()
        self.assertEqual(repo.list_datasets.call_count, 2)
        self.assertEqual(sorted(state.dataset_facts), ["pool1", "pool2"])

    def test_pending_migrations_are_left_out_and_named(self):
        state = _state(selected_datasets=[VOL], dataset_typed="pool1", pending_migrations={VOL})
        scope, _button, _plan = self._refreshed(state)
        self.assertEqual(scope._store.rows, [])
        self.assertEqual(state.selected_datasets, [VOL])  # the plan just skips it
        # mock_gtk shares one Label; the typed hint is cleared last.
        self.assertTrue(
            any(
                "1 dataset(s) with an unfinished migration are not listed" in str(c.args[0])
                for c in scope._warnings_label.set_text.call_args_list
            )
        )

    def test_children_cannot_be_ticked(self):
        repo = _repo(
            {
                "pool1": [
                    _row("pool1", "filesystem", "1K"),
                    _row(FS, "filesystem"),
                    _row(FS + "/child", "filesystem"),
                ]
            }
        )
        state = _state(dataset_typed="pool1")
        scope, _button, _plan = self._refreshed(state, repo)
        filesystem = next(row for row in scope._store.rows if row[1] == FS)
        self.assertEqual(filesystem[6], False)
        self.assertIn("migrate them first", filesystem[5])

    def test_build_request(self):
        state = _state(selected_datasets=[VOL], dataset_typed="pool1", dataset_rate_limit=" 100m ")
        scope, _button, plan = self._refreshed(state)
        request = scope.build_request()
        self.assertEqual(request.pool, "pool1")
        self.assertEqual(request.entries, plan.entries)
        self.assertEqual(request.profile, _profile())
        self.assertEqual(request.snap_bare, SNAP_BARE)
        self.assertEqual(request.rate_limit, "100m")
        self.assertEqual(request.rewrite_entries, plan.entries)
        self.assertIsNone(
            _scope(self.dmd, _state(dataset_typed="pool1", dataset_profile="Match origin dataset"))[
                0
            ].profile()
        )


class TestDialogs(unittest.TestCase):
    def setUp(self):
        self.dmd, self.dm, self.zfs_repository = _import()

    def _labels(self):
        labels = []

        def fake_label(label=""):
            widget = MagicMock()
            widget.created_text = label
            labels.append(widget)
            return widget

        return labels, fake_label

    def test_swap_gate_answers(self):
        request = _request(self.dm, [_entry(self.dm)])
        entry = request.entries[0]
        for response, expected in (
            (self.dmd._RESPONSE_SWAP, "swap"),
            (self.dmd._RESPONSE_LATER, "later"),
            (self.dmd._RESPONSE_DISCARD, "discard"),
            (self.dmd.Gtk.ResponseType.CANCEL, "later"),
            (self.dmd.Gtk.ResponseType.DELETE_EVENT, "later"),
        ):
            with self.subTest(response=response):
                dialog = MagicMock()
                labels, fake_label = self._labels()
                with (
                    patch.object(self.dmd, "create_dialog", return_value=(dialog, MagicMock())),
                    patch.object(self.dmd, "run_dialog", return_value=response) as run,
                    patch.object(self.dmd.Gtk, "Label", side_effect=fake_label),
                ):
                    self.assertEqual(self.dmd.show_swap_gate(MagicMock(), request, entry), expected)
                run.assert_called_once_with(dialog)
                dialog.destroy.assert_called_once()
                self.assertEqual(
                    [call.args[0] for call in dialog.add_button.call_args_list],
                    ["Swap in", "Later", "Discard the copy"],
                )
                text = "".join(label.created_text for label in labels)
                self.assertIn(f"({entry.source_blocksize} → {entry.target_blocksize})", text)
                self.assertIn("The original is discarded with its snapshots.", text)

    def test_swap_gate_width_and_wrap_law(self):
        labels, fake_label = self._labels()
        dialog = MagicMock()
        with (
            patch.object(self.dmd, "create_dialog", return_value=(dialog, MagicMock())) as create,
            patch.object(self.dmd, "run_dialog", return_value=self.dmd._RESPONSE_LATER),
            patch.object(self.dmd.Gtk, "Label", side_effect=fake_label),
        ):
            self.dmd.show_swap_gate(
                MagicMock(), _request(self.dm, [_entry(self.dm)]), _entry(self.dm)
            )
        self.assertEqual(create.call_args.kwargs.get("size"), (560, -1))
        wrapping = [
            label
            for label in labels
            if label.set_line_wrap.call_args and label.set_line_wrap.call_args.args == (True,)
        ]
        self.assertTrue(wrapping)
        for label in wrapping:
            self.assertEqual(
                [c.args[0] for c in label.set_max_width_chars.call_args_list],
                [self.dmd._DIALOG_MAX_WIDTH_CHARS],
            )

    def _finding(self, **overrides):
        kwargs = {
            "dataset": VOL,
            "route": "in_place",
            "old_policy": "discard",
            "phase": "staged",
            "holding_pool": "",
            "copy_name": VOL + "-migrating",
            "kept_name": VOL + "-replaced",
            "source_exists": True,
            "snap_bare": SNAP_BARE,
            "kept_exists": False,
        }
        kwargs.update(overrides)
        return self.dm.InterruptedMigration(**kwargs)

    def test_recovery_dialog_buttons_follow_what_is_possible(self):
        finding = self._finding()
        dialog = MagicMock()
        buttons = {}

        def add_button(text, response):
            buttons[text] = MagicMock()
            return buttons[text]

        dialog.add_button.side_effect = add_button
        with (
            patch.object(self.dmd, "create_dialog", return_value=(dialog, MagicMock())) as create,
            patch.object(self.dmd, "run_dialog", return_value=self.dmd._RESPONSE_FINISH),
            patch.object(self.dmd.Gtk, "Label", side_effect=self._labels()[1]),
            patch.object(self.dmd.Gtk, "CheckButton", return_value=MagicMock()),
        ):
            self.assertEqual(
                self.dmd.show_recovery_dialog(MagicMock(), finding, 2), ("finish", False)
            )
        self.assertEqual(create.call_args.kwargs.get("size"), (560, -1))
        self.assertTrue(buttons["Finish"].set_sensitive.call_args.args[0])
        self.assertFalse(buttons["Roll back"].set_sensitive.call_args.args[0])
        # A copy without a state file cannot be finished; a kept copy allows rollback.
        dialog.add_button.reset_mock()
        buttons.clear()
        with (
            patch.object(self.dmd, "create_dialog", return_value=(dialog, MagicMock())),
            patch.object(self.dmd, "run_dialog", return_value=self.dmd._RESPONSE_ROLLBACK),
            patch.object(self.dmd.Gtk, "Label", side_effect=self._labels()[1]),
            patch.object(self.dmd.Gtk, "CheckButton", return_value=MagicMock()),
        ):
            self.assertEqual(
                self.dmd.show_recovery_dialog(
                    MagicMock(), self._finding(phase="", old_policy="keep", kept_exists=True)
                ),
                ("rollback", False),
            )
        self.assertFalse(buttons["Finish"].set_sensitive.call_args.args[0])
        self.assertTrue(buttons["Roll back"].set_sensitive.call_args.args[0])

    def test_recovery_dialog_refuses_to_finish_a_copy_still_being_built(self):
        dialog, buttons = MagicMock(), {}

        def add_button(text, response):
            buttons[text] = MagicMock()
            return buttons[text]

        dialog.add_button.side_effect = add_button
        with (
            patch.object(self.dmd, "create_dialog", return_value=(dialog, MagicMock())),
            patch.object(
                self.dmd,
                "run_dialog",
                side_effect=[self.dmd._RESPONSE_FINISH, self.dmd.Gtk.ResponseType.CANCEL],
            ) as run,
            patch.object(self.dmd.Gtk, "Label", side_effect=self._labels()[1]),
            patch.object(self.dmd.Gtk, "CheckButton", return_value=MagicMock()),
        ):
            self.assertIsNone(
                self.dmd.show_recovery_dialog(MagicMock(), self._finding(phase="building"))
            )
        self.assertFalse(buttons["Finish"].set_sensitive.call_args.args[0])
        # Finish is offered for a copy the engine can resume from.
        dialog.add_button.reset_mock()
        with (
            patch.object(self.dmd, "create_dialog", return_value=(dialog, MagicMock())),
            patch.object(self.dmd, "run_dialog", return_value=self.dmd._RESPONSE_FINISH),
            patch.object(self.dmd.Gtk, "Label", side_effect=self._labels()[1]),
            patch.object(self.dmd.Gtk, "CheckButton", return_value=MagicMock()),
        ):
            self.assertEqual(
                self.dmd.show_recovery_dialog(MagicMock(), self._finding(phase="swapped")),
                ("finish", False),
            )
        self.assertTrue(buttons["Finish"].set_sensitive.call_args.args[0])
        self.assertEqual(run.call_count, 2)

    def test_recovery_dialog_discard_can_take_the_kept_copy_and_not_now_defers(self):
        dialog = MagicMock()
        check = MagicMock()
        check.get_active.return_value = True
        common = {
            "create_dialog": patch.object(
                self.dmd, "create_dialog", return_value=(dialog, MagicMock())
            ),
            "label": patch.object(self.dmd.Gtk, "Label", side_effect=self._labels()[1]),
            "checkbutton": patch.object(self.dmd.Gtk, "CheckButton", return_value=check),
        }
        finding = self._finding(old_policy="keep", kept_exists=True)
        with (
            common["create_dialog"],
            common["label"],
            common["checkbutton"],
            patch.object(self.dmd, "run_dialog", return_value=self.dmd._RESPONSE_DISCARD_COPY),
        ):
            self.assertEqual(self.dmd.show_recovery_dialog(MagicMock(), finding), ("discard", True))
        self.assertTrue(check.set_no_show_all.call_args.args[0])
        self.assertTrue(check.set_visible.call_args.args[0])
        check.set_visible.reset_mock()
        with (
            common["create_dialog"],
            common["label"],
            common["checkbutton"],
            patch.object(self.dmd, "run_dialog", return_value=self.dmd.Gtk.ResponseType.CANCEL),
        ):
            self.assertIsNone(self.dmd.show_recovery_dialog(MagicMock(), self._finding()))
        self.assertFalse(check.set_visible.call_args.args[0])

    def test_recovery_command(self):
        finding = self._finding()
        command = self.dmd.recovery_command(finding, "finish", False)
        self.assertIn("migrate_action=swap; old_policy=discard;", _script_of(command))
        command = self.dmd.recovery_command(finding, "discard", True)
        self.assertIn(
            "migrate_action=discard; old_policy=discard; discard_kept=Y;", _script_of(command)
        )
        command = self.dmd.recovery_command(
            self._finding(phase="", snap_bare="", old_policy="keep", kept_exists=True),
            "rollback",
            False,
        )
        self.assertIn("migrate_action=rollback; old_policy=keep;", _script_of(command))
        self.assertIn("snapname=migrate-none;", _script_of(command))
        with self.assertRaises(ValueError):
            self.dmd.recovery_command(finding, "explode", False)


def _script_of(command):
    return " ".join(command[2:])


class TestExecution(unittest.TestCase):
    def setUp(self):
        self.dmd, self.dm, self.zfs_repository = _import()

    def _run(self, request, gate="swap", nc_two_node=False):
        app = MagicMock()
        app.dataset_runner = FakeDatasetRunner()
        app.dataset_actions = SimpleNamespace(new_runner=lambda: app.dataset_runner)
        nc = MagicMock()
        nc.is_two_node.return_value = nc_two_node
        nc.is_storage_host.return_value = False
        stack = contextlib.ExitStack()
        stack.enter_context(patch.object(self.dmd, "node_config", nc))
        stack.enter_context(patch.object(self.dmd, "show_swap_gate", return_value=gate))
        stack.enter_context(patch.object(self.dmd, "update_ds_button_sensitivity"))
        stack.enter_context(patch.object(self.dmd, "refresh_datasets_page"))
        zlm = MagicMock()
        zlm.acquire_multiple.return_value = ["/lock/1"]
        stack.enter_context(patch.object(self.dmd, "zlm", zlm))
        logs = stack.enter_context(capture_logs())
        self.dmd.on_dataset_migrate(app, request)
        return app, zlm, logs, stack

    def test_storage_host_guard(self):
        app = MagicMock()
        with patch.object(self.dmd, "node_config") as nc, capture_logs() as logs:
            nc.is_two_node.return_value = True
            nc.is_storage_host.return_value = False
            self.dmd.on_dataset_migrate(app, _request(self.dm, []))
        self.assertTrue(any("only on the storage host" in line for line in logs))
        app.dataset_actions.new_runner.assert_not_called()

    def test_build_then_swap(self):
        request = _request(self.dm, [_entry(self.dm)])
        app, _zlm, logs, stack = self._run(request)
        with stack:
            runner = app.dataset_runner
            self.assertEqual(runner.operation_detail, f"Migrate dataset: {VOL}")
            self.assertEqual(len(runner.steps), 1)
            self.assertIn("migrate_action=build; old_policy=discard;", _script(runner.steps[0]))
            self.assertIn(
                f"destfs={VOL}-migrating; snapname={SNAP_BARE};", _script(runner.steps[0])
            )
            self.assertIn("blocksize=64K;", _script(runner.steps[0]))
            self.assertIn("profile_props=compression=zstd;", _script(runner.steps[0]))
            self.assertTrue(runner.steps[0].fatal)
            self.assertEqual(_script(runner.steps[0]).count("zfs set"), 0)
            runner.finish(rc=0)
            self.assertIn("migrate_action=swap;", _script(runner.steps[0]))
            self.assertNotIn("blocksize=", _script(runner.steps[0]))
            runner.finish(rc=0)
        self.assertFalse(runner.running)
        self.assertEqual(runner.starts, 2)
        self.assertTrue(any(f"✓ {VOL} rewritten (16K → 64K)" in line for line in logs))
        self.assertTrue(any("Dataset migration finished" in line for line in logs))

    def test_holding_route_rebuilds(self):
        entry = _entry(self.dm, route="holding", holding_pool="hold")
        request = _request(self.dm, [entry], route="holding", holding_pool="hold")
        app, _zlm, _logs, stack = self._run(request)
        with stack:
            runner = app.dataset_runner
            self.assertIn(f"destfs={HOLD_STAGING};", _script(runner.steps[0]))
            self.assertIn("holding_pool=hold;", _script(runner.steps[0]))
            self.assertIn(
                "keptfs=hold/migrate_pool1_datasets/proxmox/vm-100-disk-0-replaced;",
                _script(runner.steps[0]),
            )
            runner.finish(rc=0)
            self.assertIn("migrate_action=rebuild;", _script(runner.steps[0]))

    def test_midway_stop_and_failure_are_told_apart(self):
        request = _request(self.dm, [_entry(self.dm)])
        app, _zlm, logs, stack = self._run(request)
        with stack:
            app.dataset_runner.finish(rc=0)
            app.dataset_runner.finish(rc=2)
        self.assertTrue(any("stopped mid-way" in line for line in logs))
        app, _zlm, logs, stack = self._run(request)
        with stack:
            app.dataset_runner.finish(rc=0)
            app.dataset_runner.finish(rc=1)
        self.assertTrue(any("failed (rc=1); the copy is kept" in line for line in logs))

    def test_later_leaves_the_copy_and_moves_on(self):
        request = _request(
            self.dm, [_entry(self.dm), _entry(self.dm, "pool1/proxmox/vm-101-disk-0")]
        )
        app, _zlm, logs, stack = self._run(request, gate="later")
        with stack:
            app.dataset_runner.finish(rc=0)
            # The next dataset's build started right away; no swap ran.
            self.assertIn("vm-101-disk-0", _script(app.dataset_runner.steps[0]))
            self.assertIn("migrate_action=build;", _script(app.dataset_runner.steps[0]))
            app.dataset_runner.finish(rc=0)
        self.assertTrue(any(f"is left as {VOL}-migrating" in line for line in logs))
        self.assertEqual(app.dataset_runner.starts, 2)  # two builds, no swaps

    def test_discard_and_build_failures(self):
        request = _request(self.dm, [_entry(self.dm)])
        app, _zlm, logs, stack = self._run(request, gate="discard")
        with stack:
            app.dataset_runner.finish(rc=0)
            self.assertIn("migrate_action=discard;", _script(app.dataset_runner.steps[0]))
            app.dataset_runner.finish(rc=0)
        self.assertTrue(
            any(f"Copy of {VOL} discarded; the dataset is unchanged" in line for line in logs)
        )
        app, _zlm, logs, stack = self._run(request)
        with stack:
            app.dataset_runner.finish(rc=1)
        self.assertTrue(any("could not be built (rc=1)" in line for line in logs))
        self.assertEqual(app.dataset_runner.starts, 1)
        app, _zlm, logs, stack = self._run(request)
        with stack:
            app.dataset_runner.finish(cancelled=True)
        self.assertTrue(any("build of" in line and "cancelled" in line for line in logs))

    def test_a_cancel_ends_the_chain(self):
        # The datasets after the cancelled one are not touched, on a
        # cancelled build and on a cancelled swap alike.
        request = _request(
            self.dm, [_entry(self.dm), _entry(self.dm, "pool1/proxmox/vm-101-disk-0")]
        )
        app, _zlm, logs, stack = self._run(request)
        with stack:
            app.dataset_runner.finish(cancelled=True)
        self.assertEqual(app.dataset_runner.starts, 1)
        self.assertTrue(any("cancelled at" in line for line in logs))
        self.assertFalse(any("finished" in line for line in logs))
        app, _zlm, logs, stack = self._run(request)
        with stack:
            app.dataset_runner.finish(rc=0)
            app.dataset_runner.finish(cancelled=True)
        self.assertEqual(app.dataset_runner.starts, 2)
        self.assertTrue(any("cancelled at" in line for line in logs))

    def test_properties_run_first_under_locks(self):
        setter = _entry(
            self.dm,
            FS,
            method="properties",
            kind="filesystem",
            property_sets=(("compression", "zstd"), ("recordsize", "1M")),
            target_blocksize="128K",
        )
        request = _request(self.dm, [setter, _entry(self.dm)])
        app, zlm, _logs, stack = self._run(request)
        with stack:
            runner = app.dataset_runner
            self.assertEqual(zlm.acquire_multiple.call_args.args, ("w", [FS]))
            self.assertEqual(
                [s.command[2] for s in runner.steps],
                [f"zfs set compression=zstd {FS}", f"zfs set recordsize=1M {FS}"],
            )
            self.assertTrue(all(not s.fatal for s in runner.steps))
            runner.finish(rc=0)
            zlm.release.assert_called_once_with("/lock/1")
            self.assertIn("migrate_action=build;", _script(runner.steps[0]))
            self.assertIn("sourcefs=pool1/proxmox/vm-100-disk-0;", _script(runner.steps[0]))
            runner.finish(rc=0)
            runner.finish(rc=0)
        zlm.release.assert_called_once_with("/lock/1")

    def test_properties_only_and_lock_conflict(self):
        setter = _entry(
            self.dm,
            FS,
            method="properties",
            kind="filesystem",
            property_sets=(("compression", "zstd"),),
            target_blocksize="128K",
        )
        app, zlm, logs, stack = self._run(_request(self.dm, [setter]))
        with stack:
            self.assertEqual(app.dataset_runner.starts, 1)
            app.dataset_runner.finish(rc=0)
        zlm.release.assert_called_once_with("/lock/1")
        self.assertTrue(any("Dataset migration finished" in line for line in logs))
        zlm2 = MagicMock()
        zlm2.acquire_multiple.side_effect = RuntimeError("locked by backup")
        stack2 = contextlib.ExitStack()
        stack2.enter_context(patch.object(self.dmd, "zlm", zlm2))
        stack2.enter_context(patch.object(self.dmd, "node_config"))
        logs2 = stack2.enter_context(capture_logs())
        app2 = MagicMock()
        self.dmd.on_dataset_migrate(app2, _request(self.dm, [setter]))
        try:
            self.assertTrue(any("locked by backup" in line for line in logs2))
            app2.dataset_runner.start.assert_not_called()
        finally:
            stack2.close()

    def test_run_recovery(self):
        finding = self.dm.InterruptedMigration(
            dataset=VOL,
            route="in_place",
            old_policy="discard",
            phase="staged",
            holding_pool="",
            copy_name=VOL + "-migrating",
            kept_name=VOL + "-replaced",
            source_exists=True,
            snap_bare=SNAP_BARE,
            kept_exists=False,
        )
        app = MagicMock()
        app.dataset_runner = FakeDatasetRunner()
        app.dataset_actions = SimpleNamespace(new_runner=lambda: app.dataset_runner)
        with (
            patch.object(self.dmd, "node_config"),
            patch.object(self.dmd, "update_ds_button_sensitivity"),
            patch.object(self.dmd, "refresh_datasets_page"),
            capture_logs() as logs,
        ):
            self.dmd.run_recovery(app, finding, "finish", False)
            self.assertIn("migrate_action=swap;", _script(app.dataset_runner.steps[0]))
            app.dataset_runner.finish(rc=0)
            self.dmd.run_recovery(app, finding, "discard", False)
            app.dataset_runner.finish(rc=2)
        self.assertTrue(any(f"✓ {VOL} rewritten: the copy is in place" in line for line in logs))
        self.assertTrue(any("discard of" in line and "stopped mid-way" in line for line in logs))

    def test_run_recovery_refuses_an_unknown_choice_before_anything_runs(self):
        finding = self.dm.InterruptedMigration(
            dataset=VOL,
            route="in_place",
            old_policy="discard",
            phase="staged",
            holding_pool="",
            copy_name=VOL + "-migrating",
            kept_name=VOL + "-replaced",
            source_exists=True,
            snap_bare=SNAP_BARE,
            kept_exists=False,
        )
        app = MagicMock()
        app.dataset_runner = FakeDatasetRunner()
        app.dataset_actions = SimpleNamespace(new_runner=lambda: app.dataset_runner)
        with patch.object(self.dmd, "node_config"), capture_logs():
            with self.assertRaises(ValueError):
                self.dmd.run_recovery(app, finding, "explode", False)
        self.assertEqual(app.dataset_runner.starts, 0)
        self.assertEqual(app.dataset_runner.steps, [])

    def test_datasets_page_entry(self):
        app = MagicMock()
        item = {"type": "dataset", "name": VOL}
        with mock_gtk(), capture_logs() as logs:
            import pool_migrate_dialogs as pmd

            with patch.object(pmd, "get_tree_selection_items", return_value=[]):
                pmd.on_datasets_migrate(app)
            self.assertTrue(any("Select one or more datasets to migrate" in line for line in logs))
            with (
                patch.object(pmd, "get_tree_selection_items", return_value=[item]),
                patch.object(pmd, "on_migrate") as on_migrate,
            ):
                pmd.on_datasets_migrate(app)
            on_migrate.assert_called_once_with(app, preselected_datasets=[VOL])
            # Rows that are not datasets (a pool or snapshot row) are not the selection.
            with patch.object(
                pmd, "get_tree_selection_items", return_value=[{"type": "snapshot", "name": VOL}]
            ):
                pmd.on_datasets_migrate(app)
            on_migrate.assert_called_once()  # not called again

    def test_datasets_page_refuses_a_selection_across_pools(self):
        # Nothing of a selection may be dropped: two pools never fit one
        # dialog, so the handler names the pools and opens nothing.
        app = MagicMock()
        items = [
            {"type": "dataset", "name": VOL},
            {"type": "dataset", "name": f"other/{VOL.split('/', 1)[1]}"},
        ]
        with mock_gtk(), capture_logs() as logs:
            import pool_migrate_dialogs as pmd

            with (
                patch.object(pmd, "get_tree_selection_items", return_value=items),
                patch.object(pmd, "on_migrate") as on_migrate,
            ):
                pmd.on_datasets_migrate(app)
            on_migrate.assert_not_called()
        pools = sorted({item["name"].split("/", 1)[0] for item in items})
        self.assertTrue(
            any(
                "Select datasets of one pool" in line and ", ".join(pools) in line for line in logs
            ),
            logs,
        )


if __name__ == "__main__":
    unittest.main()
