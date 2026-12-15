"""Tests for rewrite_handoff — Rewrite Data's hand-off to the Migrate copy-and-swap."""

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

pytestmark = requires_gi

TB = 10**12
GB = 10**9
VOL = "tank/vm/vm-100-disk-0"
FS = "tank/data/fs"


def _import():
    with mock_gtk(fresh=True):
        import dataset_migrate as dm
        import rewrite_handoff

        return rewrite_handoff, dm


def _facts(dm, name=VOL, kind="volume", used=10 * GB, children=()):
    return dm.DatasetFacts(
        name,
        kind,
        "16K" if kind == "volume" else "128K",
        used,
        {"compression": "lz4"},
        bool(children),
        tuple(children),
    )


def _app(managed=("tank", "hold", "spare"), free=None):
    app = MagicMock()
    pools_free = free if free is not None else {"tank": "40T", "hold": "40T", "spare": "40T"}
    app.ctx.zfs_repository.list_pools_full.return_value = [
        {"name": name, "free": str(size)} for name, size in pools_free.items()
    ]
    app._disks_inventory_cache.get.return_value = SimpleNamespace(topologies={})
    return app, list(managed)


class TestRouteOptions(unittest.TestCase):
    def setUp(self):
        self.rh, self.dm = _import()

    def _options(self, facts, selected, **overrides):
        kwargs = {
            "pool": "tank",
            "facts": facts,
            "selected": selected,
            "holding_pools": ["hold"],
            "pool_free": {"tank": 40 * TB, "hold": 40 * TB},
            "root_pool": "rpool",
        }
        kwargs.update(overrides)
        return self.rh.route_options(**kwargs)

    def test_both_routes_listed_in_place_first(self):
        options, problems = self._options([_facts(self.dm)], [VOL])
        self.assertEqual(problems, [])
        self.assertEqual(
            [(route, holding) for route, holding, _plan in options],
            [("in_place", ""), ("holding", "hold")],
        )

    def test_plans_carry_the_preset_options(self):
        options, _problems = self._options([_facts(self.dm)], [VOL])
        plan = options[0][2]
        entry = plan.entries[0]
        self.assertEqual(entry.method, "rewrite")
        # Match origin dataset: no profile, so the block size is unchanged.
        self.assertEqual(entry.source_blocksize, entry.target_blocksize)
        self.assertEqual(entry.property_sets, ())

    def test_only_the_holding_pool_when_the_copy_does_not_fit_beside_the_original(self):
        options, problems = self._options(
            [_facts(self.dm, used=30 * TB)],
            [VOL],
            pool_free={"tank": 10 * TB, "hold": 40 * TB},
        )
        self.assertEqual(problems, [])
        self.assertEqual(
            [(route, holding) for route, holding, _p in options], [("holding", "hold")]
        )

    def test_only_in_place_without_a_holding_pool(self):
        options, _problems = self._options([_facts(self.dm)], [VOL], holding_pools=[])
        self.assertEqual([route for route, _h, _p in options], ["in_place"])

    def test_no_route_reports_every_distinct_problem(self):
        options, problems = self._options(
            [_facts(self.dm, used=30 * TB)],
            [VOL],
            pool_free={"tank": 10 * TB, "hold": 20 * TB},
        )
        self.assertEqual(options, [])
        self.assertEqual(len(problems), 2)
        self.assertTrue(any("free space on tank" in p for p in problems))
        self.assertTrue(any("holding pool hold" in p for p in problems))

    def test_a_parent_dataset_blocks_every_route_once(self):
        options, problems = self._options(
            [_facts(self.dm, FS, "filesystem", children=(FS + "/kid",))], [FS]
        )
        self.assertEqual(options, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("copy them first", problems[0])


class TestConfirmHandoff(unittest.TestCase):
    def setUp(self):
        self.rh, self.dm = _import()
        options, _problems = self.rh.route_options(
            pool="tank",
            facts=[_facts(self.dm)],
            selected=[VOL],
            holding_pools=["hold", "spare"],
            pool_free={"tank": 40 * TB, "hold": 40 * TB, "spare": 40 * TB},
            root_pool="rpool",
        )
        self.options = options

    def _confirm(self, options, response, combo_active=0):
        dialog = MagicMock()
        combo = MagicMock()
        combo.get_active.return_value = combo_active
        entry = MagicMock()
        labels = []

        def fake_label(label=""):
            widget = MagicMock()
            widget.created_text = label
            labels.append(widget)
            return widget

        with (
            patch.object(self.rh, "create_dialog", return_value=dialog) as create,
            patch.object(self.rh, "run_dialog", return_value=response),
            patch.object(self.rh.Gtk, "Label", side_effect=fake_label),
            patch.object(self.rh.Gtk, "ComboBoxText", return_value=combo),
            patch.object(self.rh.Gtk, "Entry", return_value=entry),
            patch.object(self.rh, "_wrapped_label", side_effect=fake_label),
        ):
            chosen = self.rh.confirm_handoff(
                MagicMock(), "tank", [VOL], ["a volume cannot be rewritten"], options
            )
        return chosen, dialog, combo, entry, labels, create

    def test_cancel_returns_none_and_defaults_to_cancel(self):
        chosen, dialog, _combo, _entry, _labels, create = self._confirm(
            self.options, self.rh.Gtk.ResponseType.CANCEL
        )
        self.assertIsNone(chosen)
        dialog.destroy.assert_called_once()
        self.assertEqual(
            create.call_args.kwargs.get("default_response"), self.rh.Gtk.ResponseType.CANCEL
        )

    def test_dialog_says_why_and_what_instead_and_lists_the_datasets(self):
        _chosen, _dialog, _combo, _entry, labels, _create = self._confirm(
            self.options, self.rh._RESPONSE_CONTINUE
        )
        text = "\n".join(label.created_text for label in labels)
        self.assertIn("zfs rewrite cannot be used here", text)
        self.assertIn("a volume cannot be rewritten", text)
        self.assertIn("builds a copy", text)
        self.assertIn("full copy", text)
        self.assertIn(VOL, text)

    def test_continue_is_off_until_the_pool_name_is_typed(self):
        _chosen, dialog, _combo, entry, _labels, _create = self._confirm(
            self.options, self.rh._RESPONSE_CONTINUE
        )
        dialog.set_response_sensitive.assert_called_with(self.rh._RESPONSE_CONTINUE, False)
        handler = entry.connect.call_args.args[1]
        dialog.set_response_sensitive.reset_mock()
        handler(SimpleNamespace(get_text=lambda: "tan"))
        dialog.set_response_sensitive.assert_called_with(self.rh._RESPONSE_CONTINUE, False)
        handler(SimpleNamespace(get_text=lambda: "tank"))
        dialog.set_response_sensitive.assert_called_with(self.rh._RESPONSE_CONTINUE, True)

    def test_picker_chooses_among_several_routes(self):
        self.assertEqual(len(self.options), 3)
        chosen, _dialog, combo, _entry, _labels, _create = self._confirm(
            self.options, self.rh._RESPONSE_CONTINUE, combo_active=2
        )
        self.assertEqual(chosen[:2], ("holding", "spare"))
        self.assertEqual(
            [c.args[0] for c in combo.append_text.call_args_list],
            [
                "In this pool (tank), beside the original",
                "On holding pool hold; the original's space is reused",
                "On holding pool spare; the original's space is reused",
            ],
        )

    def test_no_picker_when_there_is_one_route(self):
        chosen, _dialog, combo, _entry, labels, _create = self._confirm(
            self.options[:1], self.rh._RESPONSE_CONTINUE
        )
        self.assertEqual(chosen[:2], ("in_place", ""))
        combo.append_text.assert_not_called()
        self.assertTrue(any("The copy is built: in this pool" in l.created_text for l in labels))

    def test_lower_first_keeps_the_rest_of_the_text_case(self):
        self.assertEqual(self.rh._lower_first("In this pool (Tank)"), "in this pool (Tank)")
        self.assertEqual(self.rh._lower_first(""), "")


class TestHandoff(unittest.TestCase):
    def setUp(self):
        self.rh, self.dm = _import()

    def _run(self, datasets, *, root_pool="rpool", facts=None, managed=None, confirm=None, **kw):
        app, default_managed = _app()
        patches = {
            "managed": patch.object(
                self.rh,
                "managed_display_pool_names",
                return_value=set(managed if managed is not None else default_managed),
            ),
            "root": patch.object(self.rh, "_root_pool_name", return_value=root_pool),
            "pending": patch.object(
                self.rh, "pending_migrations_for", return_value=kw.get("pending", [])
            ),
            "facts": patch.object(
                self.rh,
                "load_dataset_facts",
                return_value=(facts if facts is not None else [_facts(self.dm)], set()),
            ),
            "confirm": patch.object(self.rh, "confirm_handoff", side_effect=confirm),
            "run": patch.object(self.rh, "on_dataset_migrate"),
            "recovery": patch.object(
                self.rh, "show_recovery_dialog", return_value=kw.get("choice")
            ),
            "run_recovery": patch.object(self.rh, "run_recovery"),
        }
        with capture_logs() as logs:
            started = {name: p.start() for name, p in patches.items()}
            try:
                self.rh.on_rewrite_migrate_handoff(app, datasets, ["a volume"])
            finally:
                for p in patches.values():
                    p.stop()
        return started, logs

    def test_refuses_a_selection_spanning_pools(self):
        started, logs = self._run(
            [{"name": "tank/a", "type": "volume"}, {"name": "hold/b", "type": "volume"}]
        )
        started["confirm"].assert_not_called()
        started["run"].assert_not_called()
        self.assertTrue(any("one pool at a time" in line for line in logs), logs)

    def test_refuses_a_pool_root(self):
        started, logs = self._run([{"name": "tank", "type": "filesystem"}])
        started["run"].assert_not_called()
        self.assertTrue(any("cannot copy a pool root (tank)" in line for line in logs), logs)

    def test_refuses_the_root_filesystem_pool(self):
        started, logs = self._run([{"name": "tank/a", "type": "volume"}], root_pool="tank")
        started["confirm"].assert_not_called()
        self.assertTrue(any("hosts the root filesystem" in line for line in logs), logs)

    def test_refuses_an_unmanaged_pool(self):
        started, logs = self._run([{"name": "tank/a", "type": "volume"}], managed=["hold"])
        started["confirm"].assert_not_called()
        self.assertTrue(any("not a managed pool" in line for line in logs), logs)

    def test_cancel_changes_nothing(self):
        started, logs = self._run([{"name": VOL, "type": "volume"}], confirm=lambda *a, **k: None)
        started["confirm"].assert_called_once()
        started["run"].assert_not_called()
        self.assertTrue(any("cancelled; nothing was changed" in line for line in logs), logs)

    def test_warns_and_does_not_ask_when_no_route_can_run(self):
        started, logs = self._run(
            [{"name": FS, "type": "filesystem"}],
            facts=[_facts(self.dm, FS, "filesystem", children=(FS + "/kid",))],
        )
        started["confirm"].assert_not_called()
        started["run"].assert_not_called()
        self.assertTrue(
            any("cannot copy the selection with Migrate" in line for line in logs), logs
        )

    def test_confirmed_run_hands_the_preset_request_to_the_migrate_engine(self):
        def choose(app, pool, names, reasons, options):
            self.assertEqual(pool, "tank")
            self.assertEqual(names, [VOL])
            self.assertEqual(reasons, ["a volume"])
            return options[-1]

        started, logs = self._run([{"name": VOL, "type": "volume"}], confirm=choose)
        started["run"].assert_called_once()
        request = started["run"].call_args.args[1]
        self.assertEqual(request.pool, "tank")
        self.assertEqual(request.route, "holding")
        self.assertEqual(request.holding_pool, "spare")
        self.assertEqual(request.old_policy, "discard")
        self.assertIsNone(request.profile)
        self.assertEqual(request.profile_name, self.dm.MATCH_ORIGIN_DATASET)
        self.assertEqual(request.rate_limit, "")
        self.assertTrue(request.snap_bare.startswith("migrate-"), request.snap_bare)
        self.assertEqual([e.dataset for e in request.entries], [VOL])
        self.assertEqual(request.entries[0].method, "rewrite")
        self.assertEqual(request.entries[0].holding_pool, "spare")
        self.assertTrue(any("copying 1 dataset(s) of tank with Migrate" in l for l in logs), logs)

    def test_holding_pools_exclude_the_source_and_the_root_pool(self):
        seen = {}

        def choose(app, pool, names, reasons, options):
            seen["routes"] = [(route, holding) for route, holding, _plan in options]

        self._run(
            [{"name": VOL, "type": "volume"}],
            managed=["tank", "hold", "rpool"],
            confirm=choose,
        )
        self.assertEqual(seen["routes"], [("in_place", ""), ("holding", "hold")])

    def test_an_unfinished_migration_of_a_selected_dataset_gets_its_way_out_first(self):
        finding = SimpleNamespace(dataset=VOL)
        started, _logs = self._run(
            [{"name": VOL, "type": "volume"}],
            pending=[finding],
            choice=("finish", False),
        )
        started["recovery"].assert_called_once()
        started["run_recovery"].assert_called_once()
        started["confirm"].assert_not_called()
        started["run"].assert_not_called()

    def test_an_unfinished_migration_of_another_dataset_is_only_held_back(self):
        other = SimpleNamespace(dataset="tank/other")
        started, _logs = self._run(
            [{"name": VOL, "type": "volume"}],
            pending=[other],
            confirm=lambda *a, **k: None,
        )
        started["recovery"].assert_not_called()
        started["confirm"].assert_called_once()

    def test_deferring_recovery_of_only_selected_dataset_warns_clearly(self):
        finding = SimpleNamespace(dataset=VOL)
        started, logs = self._run(
            [{"name": VOL, "type": "volume"}],
            pending=[finding],
            choice=None,
        )
        started["recovery"].assert_called_once()
        self.assertEqual(started["recovery"].call_args.args[1:], (finding, 0))
        started["run_recovery"].assert_not_called()
        started["confirm"].assert_not_called()
        started["run"].assert_not_called()
        self.assertTrue(
            any(f"resolve the interrupted migration of {VOL} first" in line for line in logs),
            logs,
        )
        self.assertFalse(any("No longer found" in line for line in logs), logs)

    def test_deferring_recovery_keeps_unblocked_datasets_in_selection(self):
        finding = SimpleNamespace(dataset=VOL)
        seen = {}

        def choose(_app_arg, _pool, names, _reasons, options):
            seen["names"] = list(names)
            return options[0]

        started, _logs = self._run(
            [{"name": VOL, "type": "volume"}, {"name": FS, "type": "filesystem"}],
            facts=[_facts(self.dm, VOL), _facts(self.dm, FS, kind="filesystem")],
            pending=[finding],
            choice=None,
            confirm=choose,
        )
        started["recovery"].assert_called_once()
        started["run_recovery"].assert_not_called()
        self.assertEqual(seen["names"], [FS])
        request = started["run"].call_args.args[1]
        self.assertEqual([e.dataset for e in request.entries], [FS])

    def test_deferring_recovery_of_multiple_interrupted_datasets_lists_all(self):
        f1 = SimpleNamespace(dataset=VOL)
        f2 = SimpleNamespace(dataset=FS)
        started, logs = self._run(
            [{"name": VOL, "type": "volume"}, {"name": FS, "type": "filesystem"}],
            facts=[_facts(self.dm, VOL), _facts(self.dm, FS, kind="filesystem")],
            pending=[f1, f2],
            choice=None,
        )
        self.assertEqual(started["recovery"].call_args.args[1:], (f1, 1))
        started["confirm"].assert_not_called()
        self.assertTrue(
            any(f"{VOL}, {FS}" in line and "interrupted migration" in line for line in logs),
            logs,
        )

    def test_human_scaled_pool_free_strings_and_malformed_rows_drive_routing(self):
        seen = {}

        def choose(_app_arg, _pool, _names, _reasons, options):
            seen["routes"] = [(route, holding) for route, holding, _plan in options]

        app, managed = _app(managed=("tank", "tight", "roomy"))
        app.ctx.zfs_repository.list_pools_full.return_value = [
            {"name": "tank", "free": "5G"},
            {"name": "tight", "free": "5G"},
            {"name": "roomy", "free": "39.5T"},
            {"name": "dash", "free": "-"},
            {"name": "bad", "free": None},
            {"free": "10T"},
        ]
        facts = [_facts(self.dm, VOL, used=10 * GB)]
        with (
            patch.object(self.rh, "managed_display_pool_names", return_value=managed),
            patch.object(self.rh, "_root_pool_name", return_value="rpool"),
            patch.object(self.rh, "pending_migrations_for", return_value=[]),
            patch.object(self.rh, "load_dataset_facts", return_value=(facts, [VOL])),
            patch.object(self.rh, "confirm_handoff", side_effect=choose),
            patch.object(self.rh, "on_dataset_migrate"),
        ):
            self.rh.on_rewrite_migrate_handoff(
                app, [{"name": VOL, "type": "volume"}], ["volumes cannot use zfs rewrite"]
            )
        # tank and tight (5G free) cannot hold a 10G dataset; only roomy (39.5T) fits.
        self.assertEqual(seen["routes"], [("holding", "roomy")])


if __name__ == "__main__":
    unittest.main()
