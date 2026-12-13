"""Tests for pool_migrate_dialogs — Migrate Pool dialog and handler."""

import contextlib
import os
import shlex
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from disk_repository import DiskInfo
from pool_create import disk_eligibility
from test_support import capture_logs, mock_gtk, mock_subprocess, normalize_repo_root, requires_gi

pytestmark = requires_gi
import golden
from zfs_repository import DatasetRow, TopologyNode

TB = 10**12

SNAP = "@migrate-2026-09-10T14:30-04:00"


def _import_dialogs():
    """Import pool_migrate_dialogs under a fresh mocked GTK context."""
    sys.modules.pop("pool_migrate_dialogs", None)
    with mock_gtk(fresh=True):
        import pool_migrate_dialogs

        return pool_migrate_dialogs


def _disk(path, **kwargs):
    defaults = {
        "name": os.path.basename(path),
        "path": path,
        "by_id": "ata-TEST" + os.path.basename(path),
        "size_bytes": TB,
        "size_human": "1.0 TB",
        "disk_type": "HDD",
        "physical_sector": 4096,
        "transport": "sata",
    }
    defaults.update(kwargs)
    return DiskInfo(**defaults)


def _node(name, vdev_type, children=(), state="ONLINE"):
    return TopologyNode(name, vdev_type, state, 0, 0, 0, None, list(children))


def _topology(pool, leaf_paths):
    return _node(
        pool,
        "pool",
        [_node(path, "disk") for path in leaf_paths],
    )


def _topology_with_infra(pool, data_paths, infra_specs):
    """Pool topology with bare data disks plus ``(class, paths)`` infra classes."""
    children = [_node(path, "disk") for path in data_paths]
    for cls, paths in infra_specs:
        children.append(_node(cls, cls, [_node(path, "disk") for path in paths]))
    return _node(pool, "pool", children)


def _default_topologies():
    return {
        "pool1": _topology("pool1", ["/dev/sda", "/dev/sdb"]),
        "pool2": _topology("pool2", ["/dev/sdz"]),
    }


def _default_datasets():
    return {"pool1": ["data", "vm-100-disk-0"], "pool2": ["stuff"]}


def _state(pmd, pools=None, datasets=None, disks=None, **overrides):
    """Build a Migrate-Pool dialog state with sane defaults."""
    disks = (
        disks if disks is not None else [_disk("/dev/sda"), _disk("/dev/sdb"), _disk("/dev/sdz")]
    )
    results = disk_eligibility(disks, {}, {})
    pools = pools if pools is not None else ["pool1", "pool2"]
    alloc = {pool: 10**9 for pool in pools}
    free = {pool: 40 * TB for pool in pools}
    topologies = _default_topologies()
    pool_name = pools[0] if pools else ""
    # Mirror the wizard: holding mode pre-selects the source pool's data
    # members (the default fixtures have no infra vdevs, so that is every
    # member).
    member_paths = set(pmd._leaf_paths_by_pool(topologies).get(pool_name, []))
    state = pmd._MigrateState(
        pools=pools,
        holding_pools=list(pools),
        pool_name=pool_name,
        mode=pmd.MIGRATE_NEW_DISKS,
        datasets_by_pool=datasets if datasets is not None else _default_datasets(),
        pool_alloc=alloc,
        pool_free=free,
        eligibility=results,
        disks=disks,
        topologies=topologies,
        existing_names=set(pools),
        snap_name=SNAP,
        selected=[r.disk for r in results if r.eligible and r.disk.path != "/dev/sdz"],
        holding_selected=[d for d in disks if d.path in member_paths],
    )
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


def _request(pmd, mode=None, **overrides):
    mode = mode or pmd.MIGRATE_NEW_DISKS
    defaults = {"holds_file": "/tmp/migrate-holds-pool1-test.tsv"}
    if mode == pmd.MIGRATE_NEW_DISKS:
        defaults["new_pool_by_id"] = (
            "/dev/disk/by-id/ata-TESTsda",
            "/dev/disk/by-id/ata-TESTsdb",
        )
    request = pmd.MigrationRequest(
        source_pool="pool1",
        mode=mode,
        datasets=("data", "vm-100-disk-0"),
        snap_bare="migrate-2026-09-10T14:30-04:00",
        cutover_snap_bare="migrate-2026-09-10T14:30-04:00-cutover",
        temp_pool="pool1_mig",
        **defaults,
        **overrides,
    )
    return request


def _norm_command(cmd):
    # Send-step scripts resolve the zfs-migrate-send wrapper from this
    # checkout's absolute location; normalize it (and its quoting) so
    # goldens stay machine-independent.
    return [normalize_repo_root(c) for c in cmd]


def _plan_text(steps):
    # One step per line, argv shell-quoted (verify scripts contain spaces
    # and quotes), for readable per-step diffs.
    return "\n".join(shlex.join(_norm_command(s.command)) for s in steps)


class TestPureHelpers(unittest.TestCase):
    """Dialog decision helpers, no dialogs required."""

    def test_problems_require_a_pool(self):
        pmd = _import_dialogs()
        state = _state(pmd, pools=[], pool_name="")
        self.assertEqual(pmd._migrate_problems(state), ["Select a source pool"])

    def test_problems_refuse_pool_without_datasets(self):
        pmd = _import_dialogs()
        state = _state(pmd, datasets={"pool1": [], "pool2": ["stuff"]})
        self.assertEqual(
            pmd._migrate_problems(state),
            ["Pool 'pool1' has no datasets to migrate"],
        )

    def test_problems_require_disk_selection(self):
        pmd = _import_dialogs()
        state = _state(pmd, selected=[])
        self.assertEqual(pmd._migrate_problems(state), ["Select at least one eligible disk"])

    def test_problems_enforce_topology_minimum(self):
        pmd = _import_dialogs()
        state = _state(pmd, topology="raidz2")
        self.assertEqual(
            pmd._migrate_problems(state),
            ["raidz2 requires at least 4 disks"],
        )

    def test_problems_refuse_insufficient_new_pool_capacity(self):
        pmd = _import_dialogs()
        state = _state(pmd, pool_alloc={"pool1": 100 * TB, "pool2": 10**9})
        problems = pmd._migrate_problems(state)
        self.assertTrue(any("less than" in p for p in problems), problems)

    def test_problems_require_holding_pool(self):
        pmd = _import_dialogs()
        state = _state(pmd, mode=pmd.MIGRATE_HOLDING_POOL, holding_pool="")
        self.assertEqual(
            pmd._migrate_problems(state),
            ["Select a holding pool (a pool other than the source)"],
        )

    def test_problems_reject_source_as_holding_pool(self):
        pmd = _import_dialogs()
        state = _state(pmd, mode=pmd.MIGRATE_HOLDING_POOL, holding_pool="pool1")
        self.assertEqual(
            pmd._migrate_problems(state),
            ["Select a holding pool (a pool other than the source)"],
        )

    def test_problems_refuse_insufficient_holding_space(self):
        pmd = _import_dialogs()
        free = {"pool1": 40 * TB, "pool2": 10**6}
        state = _state(pmd, mode=pmd.MIGRATE_HOLDING_POOL, holding_pool="pool2", pool_free=free)
        problems = pmd._migrate_problems(state)
        self.assertTrue(any("insufficient" in p for p in problems), problems)

    def test_problems_require_typed_confirmation(self):
        pmd = _import_dialogs()
        state = _state(pmd, typed="")
        self.assertEqual(
            pmd._migrate_problems(state),
            ["Type the pool name 'pool1' to confirm"],
        )

    def test_no_problems_on_valid_new_disks_selection(self):
        pmd = _import_dialogs()
        state = _state(pmd, typed="pool1")
        self.assertEqual(pmd._migrate_problems(state), [])

    def test_no_problems_on_valid_holding_selection(self):
        pmd = _import_dialogs()
        state = _state(
            pmd,
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            typed="pool1",
        )
        self.assertEqual(pmd._migrate_problems(state), [])

    def test_rate_limit_problem_accepts_empty_and_valid_rates(self):
        pmd = _import_dialogs()
        # The accepted grammar mirrors lib/pace_stream.py: k/m/g/t/p/e
        # multipliers with optional i and b, case-insensitive.
        for text in ("", "100", "100k", "25M", "2g", "1T", "64KiB", "100mib", "1P"):
            self.assertIsNone(pmd._rate_limit_problem(text), text)

    def test_rate_limit_problem_rejects_garbage(self):
        pmd = _import_dialogs()
        for text in ("abc", "10x", "1.5m", "-5m", "100 mb", "100KiBx"):
            problem = pmd._rate_limit_problem(text)
            self.assertIsNotNone(problem, text)
            self.assertIn("bandwidth limit", problem)

    def test_problems_reject_invalid_rate_limit(self):
        pmd = _import_dialogs()
        state = _state(pmd, typed="pool1", rate_limit="fast")
        problems = pmd._migrate_problems(state)
        self.assertEqual(len(problems), 1)
        self.assertIn("bandwidth limit", problems[0])

    def test_valid_rate_limit_does_not_block_migration(self):
        pmd = _import_dialogs()
        state = _state(pmd, typed="pool1", rate_limit="100m")
        self.assertEqual(pmd._migrate_problems(state), [])

    def test_on_rate_limit_changed_updates_state(self):
        pmd = _import_dialogs()
        state = _state(pmd)
        calls = []
        entry = MagicMock()
        entry.get_text.return_value = "100m"
        pmd._on_rate_limit_changed(entry, state, lambda: calls.append(1))
        self.assertEqual(state.rate_limit, "100m")
        self.assertEqual(calls, [1])

    def test_warnings_mention_quiesce_window_and_path_preservation(self):
        pmd = _import_dialogs()
        warnings = " ".join(pmd._migrate_warnings(_state(pmd)))
        self.assertIn("quiesced from the cutover snapshot onward", warnings)
        # The wizard verifies quiescence itself — the warning says so.
        self.assertIn("verifies no dataset has been written since", warnings)
        self.assertIn("refuses to continue", warnings)
        self.assertIn("writes after that snapshot are lost", warnings)
        self.assertIn("the window is only seconds", warnings)
        self.assertIn("dataset path survives", warnings)

    def test_holding_warnings_mention_holding_pool_uptime(self):
        pmd = _import_dialogs()
        state = _state(pmd, mode=pmd.MIGRATE_HOLDING_POOL, holding_pool="pool2")
        warnings = " ".join(pmd._migrate_warnings(state))
        self.assertIn("holding pool must stay online", warnings)

    def test_holding_infra_warning_mentions_unchecked_picker_rows(self):
        pmd = _import_dialogs()
        topology = _topology_with_infra(
            "pool1", ["/dev/sda"], [("special", ["/dev/sdb"]), ("cache", ["/dev/sdq"])]
        )
        state = _state(
            pmd,
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            topologies={"pool1": topology, "pool2": _topology("pool2", ["/dev/sdz"])},
        )
        warnings = " ".join(pmd._migrate_warnings(state))
        self.assertIn("infrastructure vdevs are not recreated", warnings)
        self.assertIn("special", warnings)
        self.assertIn("listed unchecked in the rebuild picker", warnings)

    def test_new_disks_infra_warning_has_no_picker_note(self):
        pmd = _import_dialogs()
        topology = _topology_with_infra(
            "pool1", ["/dev/sda"], [("special", ["/dev/sdb"]), ("cache", ["/dev/sdq"])]
        )
        state = _state(
            pmd,
            topologies={"pool1": topology, "pool2": _topology("pool2", ["/dev/sdz"])},
        )
        warnings = " ".join(pmd._migrate_warnings(state))
        self.assertIn("infrastructure vdevs are not recreated", warnings)
        self.assertNotIn("rebuild picker", warnings)

    def test_on_replay_prop_toggled_tracks_selection(self):
        pmd = _import_dialogs()
        state = _state(
            pmd,
            origin_pool_props={"comment": "x", "compatibility": "off"},
            replay_selection={"comment"},
        )
        calls = []
        check = MagicMock()
        check.get_active.return_value = False
        pmd._on_replay_prop_toggled(check, "comment", state, lambda: calls.append(1))
        self.assertEqual(state.replay_selection, set())
        check.get_active.return_value = True
        pmd._on_replay_prop_toggled(check, "compatibility", state, lambda: calls.append(1))
        self.assertEqual(state.replay_selection, {"compatibility"})
        self.assertEqual(calls, [1, 1])

    def test_on_replay_prop_toggled_ignores_non_bool_active(self):
        pmd = _import_dialogs()
        state = _state(pmd, replay_selection={"comment"})
        calls = []
        check = MagicMock()
        check.get_active.return_value = MagicMock()
        pmd._on_replay_prop_toggled(check, "comment", state, lambda: calls.append(1))
        self.assertEqual(state.replay_selection, {"comment"})
        self.assertEqual(calls, [])

    def test_plan_lines_include_replay_props_step(self):
        pmd = _import_dialogs()
        state = _state(
            pmd,
            typed="pool1",
            origin_pool_props={"comment": "x", "compatibility": "off"},
            replay_selection={"comment"},
        )
        lines = pmd._plan_lines(state)
        self.assertTrue(
            any(
                "Reapply 1 non-default pool property" in line and "comment" in line
                for line in lines
            ),
            lines,
        )

    def test_plan_lines_use_temp_pool_for_new_disks(self):
        pmd = _import_dialogs()
        lines = pmd._plan_lines(_state(pmd))
        self.assertTrue(any("'pool1_mig'" in line for line in lines), lines)

    def test_plan_lines_use_holding_pool_for_holding_mode(self):
        pmd = _import_dialogs()
        state = _state(pmd, mode=pmd.MIGRATE_HOLDING_POOL, holding_pool="pool2")
        lines = pmd._plan_lines(state)
        self.assertTrue(any("'pool2/migrate_pool1'" in line for line in lines), lines)
        self.assertTrue(any("'pool2'" in line for line in lines), lines)

    def test_build_request_new_disks(self):
        pmd = _import_dialogs()
        request = pmd.build_request(_state(pmd, typed="pool1"))
        self.assertEqual(request.source_pool, "pool1")
        self.assertEqual(request.mode, pmd.MIGRATE_NEW_DISKS)
        self.assertEqual(request.temp_pool, "pool1_mig")
        self.assertEqual(request.datasets, ("data", "vm-100-disk-0"))
        self.assertEqual(request.snap_bare, "migrate-2026-09-10T14:30-04:00")
        self.assertEqual(request.cutover_snap_bare, "migrate-2026-09-10T14:30-04:00-cutover")
        self.assertEqual(request.holding_pool, "")
        self.assertEqual(
            request.new_pool_by_id,
            ("/dev/disk/by-id/ata-TESTsda", "/dev/disk/by-id/ata-TESTsdb"),
        )

    def test_build_request_holding_mode(self):
        pmd = _import_dialogs()
        state = _state(pmd, mode=pmd.MIGRATE_HOLDING_POOL, holding_pool="pool2", typed="pool1")
        request = pmd.build_request(state)
        self.assertEqual(request.holding_pool, "pool2")
        self.assertEqual(request.new_pool_topology, "mirror")
        self.assertEqual(
            request.new_pool_by_id,
            ("/dev/disk/by-id/ata-TESTsda", "/dev/disk/by-id/ata-TESTsdb"),
        )

    def test_build_request_carries_rate_limit(self):
        pmd = _import_dialogs()
        state = _state(pmd, typed="pool1", rate_limit="100m")
        self.assertEqual(pmd.build_request(state).rate_limit, "100m")
        state = _state(pmd, typed="pool1")
        self.assertEqual(pmd.build_request(state).rate_limit, "")

    def test_build_request_replay_pool_props_checked_sorted_only(self):
        pmd = _import_dialogs()
        state = _state(
            pmd,
            typed="pool1",
            origin_pool_props={
                "comment": "offsite",
                "compatibility": "off",
                "dedup_table_quota": "25%",
            },
            replay_selection={"dedup_table_quota", "comment"},
        )
        self.assertEqual(
            pmd.build_request(state).replay_pool_props,
            (("comment", "offsite"), ("dedup_table_quota", "25%")),
        )
        # With nothing checked (or nothing captured) nothing is replayed.
        state = _state(pmd, typed="pool1", origin_pool_props={"comment": "offsite"})
        self.assertEqual(pmd.build_request(state).replay_pool_props, ())
        state = _state(pmd, typed="pool1")
        self.assertEqual(pmd.build_request(state).replay_pool_props, ())


class TestHoldingCandidates(unittest.TestCase):
    """Holding-pool eligibility: empty imported pools are valid holding
    pools even though they are never migration sources (a source needs
    datasets to copy)."""

    def test_empty_pool_is_offered_as_holding_candidate(self):
        pmd = _import_dialogs()
        state = _state(pmd, pools=["pool1"], holding_pools=["pool1", "empty2"])
        self.assertEqual(pmd._holding_candidates(state), ["empty2"])

    def test_empty_pool_is_accepted_as_holding_pool(self):
        pmd = _import_dialogs()
        free = {"pool1": 10**9, "empty2": 40 * TB}
        state = _state(
            pmd,
            pools=["pool1"],
            holding_pools=["pool1", "empty2"],
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="empty2",
            pool_free=free,
            typed="pool1",
        )
        self.assertEqual(pmd._migrate_problems(state), [])

    def test_only_source_imported_reports_no_holding_pool(self):
        pmd = _import_dialogs()
        state = _state(
            pmd,
            pools=["pool1"],
            holding_pools=["pool1"],
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="",
        )
        self.assertEqual(
            pmd._migrate_problems(state),
            ["No other imported pool is available as a holding pool"],
        )


class TestSourcePoolMemberHelpers(unittest.TestCase):
    """Direct tests for the holding-mode source-pool member helpers."""

    def test_member_disks_returns_source_pool_leaf_disks(self):
        pmd = _import_dialogs()
        state = _state(pmd)
        members = pmd._source_pool_member_disks(state)
        self.assertEqual([d.path for d in members], ["/dev/sda", "/dev/sdb"])

    def test_member_disks_empty_when_pool_topology_missing(self):
        pmd = _import_dialogs()
        state = _state(pmd, pool_name="nope")
        self.assertEqual(pmd._source_pool_member_disks(state), [])

    def test_member_disks_skips_leaves_without_matching_disk(self):
        pmd = _import_dialogs()
        state = _state(pmd, disks=[_disk("/dev/sda"), _disk("/dev/sdz")])
        members = pmd._source_pool_member_disks(state)
        self.assertEqual([d.path for d in members], ["/dev/sda"])

    def test_by_ids_resolves_every_leaf(self):
        pmd = _import_dialogs()
        state = _state(pmd)
        self.assertEqual(
            pmd._source_pool_by_ids(state),
            ["/dev/disk/by-id/ata-TESTsda", "/dev/disk/by-id/ata-TESTsdb"],
        )

    def test_by_ids_empty_when_any_leaf_unresolved(self):
        pmd = _import_dialogs()
        state = _state(pmd, disks=[_disk("/dev/sda"), _disk("/dev/sdz")])
        self.assertEqual(pmd._source_pool_by_ids(state), [])

    def test_data_member_disks_exclude_infra_leaves(self):
        pmd = _import_dialogs()
        topology = _topology_with_infra(
            "pool1",
            ["/dev/sda", "/dev/sdb"],
            [("special", ["/dev/sdq", "/dev/sqr"]), ("cache", ["/dev/sds"])],
        )
        state = _state(
            pmd,
            disks=[
                _disk("/dev/sda"),
                _disk("/dev/sdb"),
                _disk("/dev/sdq"),
                _disk("/dev/sqr"),
                _disk("/dev/sds"),
                _disk("/dev/sdz"),
            ],
            topologies={"pool1": topology, "pool2": _topology("pool2", ["/dev/sdz"])},
        )
        # All leaves are members, but only data leaves are data members.
        self.assertEqual(
            [d.path for d in pmd._source_pool_member_disks(state)],
            ["/dev/sda", "/dev/sdb", "/dev/sdq", "/dev/sqr", "/dev/sds"],
        )
        self.assertEqual(
            [d.path for d in pmd._source_pool_data_member_disks(state)],
            ["/dev/sda", "/dev/sdb"],
        )

    def test_data_member_disks_empty_when_pool_topology_missing(self):
        pmd = _import_dialogs()
        state = _state(pmd, pool_name="nope")
        self.assertEqual(pmd._source_pool_data_member_disks(state), [])

    def test_member_rows_name_infra_class(self):
        pmd = _import_dialogs()
        topology = _topology_with_infra(
            "pool1",
            ["/dev/sda"],
            [("special", ["/dev/sdb"]), ("log", ["/dev/sdl"]), ("spare", ["/dev/sdsp"])],
        )
        state = _state(
            pmd,
            disks=[
                _disk("/dev/sda"),
                _disk("/dev/sdb"),
                _disk("/dev/sdl"),
                _disk("/dev/sdsp"),
                _disk("/dev/sdz"),
            ],
            topologies={"pool1": topology, "pool2": _topology("pool2", ["/dev/sdz"])},
        )
        warnings_by_path = {
            row.disk.path: row.warnings[0] for row in pmd._holding_member_rows(state)
        }
        self.assertIn("freed by the cutover destroy", warnings_by_path["/dev/sda"])
        self.assertNotIn("former", warnings_by_path["/dev/sda"])
        self.assertIn("former special vdev member", warnings_by_path["/dev/sdb"])
        self.assertIn("former log vdev member", warnings_by_path["/dev/sdl"])
        self.assertIn("former spare vdev member", warnings_by_path["/dev/sdsp"])
        # Every member row is still eligible: checking one (deliberately)
        # adds it to the rebuilt pool's data vdevs.
        self.assertTrue(all(row.eligible for row in pmd._holding_member_rows(state)))


class TestHoldingRebuildSelection(unittest.TestCase):
    """Holding-mode rebuild disk selection: source members plus optional
    additional unused disks."""

    def test_picker_rows_exclude_members_from_unused_and_append_member_rows(self):
        pmd = _import_dialogs()
        rows = pmd._holding_picker_rows(_state(pmd))
        self.assertEqual(
            [row.disk.path for row in rows],
            ["/dev/sdz", "/dev/sda", "/dev/sdb"],
        )
        member_rows = [row for row in rows if row.disk.path in ("/dev/sda", "/dev/sdb")]
        self.assertTrue(all(row.eligible for row in member_rows))
        self.assertTrue(
            all("freed by the cutover destroy" in row.warnings[0] for row in member_rows)
        )

    def test_rebuild_disks_order_members_first_then_extras(self):
        pmd = _import_dialogs()
        sdc = _disk("/dev/sdc")
        state = _state(
            pmd,
            disks=[_disk("/dev/sda"), _disk("/dev/sdb"), sdc],
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            holding_selected=[_disk("/dev/sda"), _disk("/dev/sdb"), sdc],
        )
        self.assertEqual(
            [d.path for d in pmd._holding_rebuild_disks(state)],
            ["/dev/sda", "/dev/sdb", "/dev/sdc"],
        )

    def test_rebuild_by_ids_returns_union_members_first(self):
        pmd = _import_dialogs()
        sdc = _disk("/dev/sdc")
        state = _state(
            pmd,
            disks=[_disk("/dev/sda"), _disk("/dev/sdb"), sdc],
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            holding_selected=[_disk("/dev/sda"), _disk("/dev/sdb"), sdc],
        )
        self.assertEqual(
            pmd._holding_rebuild_by_ids(state),
            [
                "/dev/disk/by-id/ata-TESTsda",
                "/dev/disk/by-id/ata-TESTsdb",
                "/dev/disk/by-id/ata-TESTsdc",
            ],
        )

    def test_rebuild_by_ids_fails_closed_without_by_id(self):
        pmd = _import_dialogs()
        state = _state(
            pmd,
            disks=[_disk("/dev/sda", by_id=""), _disk("/dev/sdb")],
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
        )
        self.assertIsNone(pmd._holding_rebuild_by_ids(state))

    def test_problems_require_a_rebuild_disk(self):
        pmd = _import_dialogs()
        state = _state(
            pmd,
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            holding_selected=[],
            typed="pool1",
        )
        self.assertEqual(
            pmd._migrate_problems(state),
            ["Select at least one disk for the rebuilt pool"],
        )

    def test_problems_enforce_topology_minimum_on_union(self):
        pmd = _import_dialogs()
        state = _state(
            pmd,
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            topology="raidz2",
            typed="pool1",
        )
        self.assertEqual(
            pmd._migrate_problems(state),
            ["raidz2 requires at least 4 disks"],
        )

    def test_problems_fail_closed_when_member_has_no_by_id(self):
        pmd = _import_dialogs()
        state = _state(
            pmd,
            disks=[_disk("/dev/sda", by_id=""), _disk("/dev/sdb")],
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            typed="pool1",
        )
        self.assertEqual(
            pmd._migrate_problems(state),
            ["a selected rebuild disk has no by-id identity"],
        )

    def test_build_request_includes_additional_unused_disks(self):
        pmd = _import_dialogs()
        sdc = _disk("/dev/sdc")
        state = _state(
            pmd,
            disks=[_disk("/dev/sda"), _disk("/dev/sdb"), sdc],
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            holding_selected=[_disk("/dev/sda"), _disk("/dev/sdb"), sdc],
            typed="pool1",
        )
        request = pmd.build_request(state)
        self.assertEqual(
            request.new_pool_by_id,
            (
                "/dev/disk/by-id/ata-TESTsda",
                "/dev/disk/by-id/ata-TESTsdb",
                "/dev/disk/by-id/ata-TESTsdc",
            ),
        )


class TestApplyOriginDefaults(unittest.TestCase):
    """Origin-derived defaults: pseudo-profile plus the replay-property set."""

    def _repo(self, with_source=None, error=None):
        class _Repo:
            def curated_pool_properties(self, pool):
                return {"autotrim": "on"}

            def get_properties(self, pool, props):
                return {"compression": "zstd"}

            def pool_properties_with_source(self, pool):
                if error is not None:
                    raise error
                return with_source or {}

        return _Repo()

    def test_captures_replayable_props_all_checked(self):
        pmd = _import_dialogs()
        repo = self._repo(
            with_source={
                "comment": ("offsite", "local"),
                "compatibility": ("off", "local"),
                "dedup_table_quota": ("25%", "local"),
                "autotrim": ("on", "local"),
                "ashift": ("12", "local"),
                "altroot": ("/mnt/x", "local"),
                "feature@encryption": ("enabled", "local"),
                "size": ("10T", "-"),
            }
        )
        state = _state(pmd, origin_pool_props={"stale": "x"}, replay_selection={"stale"})
        pmd._apply_origin_defaults(state, repo)
        self.assertEqual(
            state.origin_pool_props,
            {"comment": "offsite", "compatibility": "off", "dedup_table_quota": "25%"},
        )
        self.assertEqual(state.replay_selection, {"comment", "compatibility", "dedup_table_quota"})
        # The pseudo-profile side keeps working off the curated read.
        self.assertEqual(state.origin_profile["pool_properties"], {"autotrim": "on"})

    def test_read_failure_warns_and_empties(self):
        pmd = _import_dialogs()
        state = _state(pmd, origin_pool_props={"stale": "x"}, replay_selection={"stale"})
        with capture_logs() as logs:
            pmd._apply_origin_defaults(state, self._repo(error=RuntimeError("boom")))
        self.assertEqual(state.origin_pool_props, {})
        self.assertEqual(state.replay_selection, set())
        self.assertTrue(
            any("Could not read the non-default pool properties" in line for line in logs),
            logs,
        )


class TestBuildMigrationSteps(unittest.TestCase):
    """Execution plan composition for both migration modes."""

    def test_new_disks_copy_steps(self):
        pmd = _import_dialogs()
        copy, _catchup, _destructive = pmd.build_migration_steps(_request(pmd))
        # snapshot + create pool + 2 copies + 2 verifies + hold capture
        self.assertEqual(len(copy), 7)
        self.assertEqual(copy[1].command[0:2], ["zpool", "create"])
        golden.check(self, _plan_text(copy))

    def test_copy_steps_carry_rate_limit(self):
        pmd = _import_dialogs()
        request = _request(pmd, rate_limit="100m")
        copy, _catchup, _destructive = pmd.build_migration_steps(request)
        sends = [
            s
            for s in copy
            if s.command[0:2] == ["bash", "-c"] and "zfs_migrate_send" in s.command[2]
        ]
        self.assertEqual(len(sends), 2)
        for step in sends:
            self.assertIn("transfer_rate_limit=100m", step.command[2])
        # Holding mode: copy-out and copy-back both honor the limit.
        holding = _request(
            pmd,
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            new_pool_by_id=(
                "/dev/disk/by-id/ata-TESTsda",
                "/dev/disk/by-id/ata-TESTsdb",
            ),
            rate_limit="50m",
        )
        copy, _catchup, destructive = pmd.build_migration_steps(holding)
        for step in copy[1:3]:
            self.assertIn("transfer_rate_limit=50m", step.command[2])
        copyback = [
            s
            for s in destructive
            if s.command[0:2] == ["bash", "-c"] and "zfs_migrate_send" in s.command[2]
        ]
        self.assertTrue(copyback)
        for step in copyback:
            self.assertIn("transfer_rate_limit=50m", step.command[2])

    def test_new_disks_cutover_steps(self):
        pmd = _import_dialogs()
        _copy, catchup, destructive = pmd.build_migration_steps(_request(pmd))
        # Catch-up (snapshot + 2 incrementals) runs to completion before the
        # gate sequence; the destructive list starts at the source export.
        self.assertEqual(len(catchup), 3)
        self.assertEqual(destructive[0].command[0:2], ["zpool", "export"])
        golden.check(self, _plan_text(catchup + destructive))

    def test_new_disks_cutover_starts_with_catchup(self):
        """The catch-up opens with the snapshot on the still-imported source
        pool, then one incremental per dataset into the temp pool; the
        destructive export is a separate, gated list."""
        pmd = _import_dialogs()
        _copy, catchup, destructive = pmd.build_migration_steps(_request(pmd))
        self.assertEqual(
            catchup[0].command,
            ["zfs", "snapshot", "-r", "pool1@migrate-2026-09-10T14:30-04:00-cutover"],
        )
        catchups = [
            s
            for s in catchup
            if s.command[0:2] == ["bash", "-c"]
            and "zfs_migrate_send" in s.command[2]
            and "fromsnap=" in s.command[2]
        ]
        self.assertEqual(len(catchups), 2)
        for step in catchups:
            self.assertIn("sourcefs=pool1/", step.command[2])
            self.assertIn("destfs=pool1_mig/", step.command[2])
            self.assertIn("snapname=migrate-2026-09-10T14:30-04:00-cutover", step.command[2])
            self.assertIn("fromsnap=migrate-2026-09-10T14:30-04:00", step.command[2])
        # The destructive list opens with the source export.
        self.assertEqual(destructive[0].command, ["zpool", "export", "pool1"])

    def test_holding_mode_cutover_sequence(self):
        pmd = _import_dialogs()
        request = _request(
            pmd,
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            new_pool_topology="raidz1",
            new_pool_by_id=(
                "/dev/disk/by-id/ata-TESTsda",
                "/dev/disk/by-id/ata-TESTsdb",
                "/dev/disk/by-id/ata-TESTsdc",
            ),
        )
        _copy, catchup, destructive = pmd.build_migration_steps(request)
        # catch-up snapshot + 2 catch-up incrementals, then (gated): export,
        # release holds, destroy, create, 2 copy-back, 2 verify,
        # import-rename, reapply holds, namespace destroy, remove holds file
        self.assertEqual(len(catchup), 3)
        self.assertEqual(len(destructive), 12)
        golden.check(self, _plan_text(catchup + destructive))

    def test_holding_mode_never_exports_holding_pool(self):
        """The holding pool stays online for the whole cutover: exporting it
        would cut off every VM it serves (it is a production pool)."""
        pmd = _import_dialogs()
        request = _request(
            pmd,
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            new_pool_by_id=(
                "/dev/disk/by-id/ata-TESTsda",
                "/dev/disk/by-id/ata-TESTsdb",
            ),
        )
        _copy, catchup, destructive = pmd.build_migration_steps(request)
        for step in catchup + destructive:
            if step.command[0:2] == ["zpool", "export"]:
                self.assertEqual(step.command, ["zpool", "export", "pool1"])

    def test_replay_props_steps_after_import_rename(self):
        """One non-fatal zpool set per checked property, between the
        import-rename and the holds reapply, in both modes."""
        pmd = _import_dialogs()
        requests = [
            _request(
                pmd,
                replay_pool_props=(("comment", "offsite copy"), ("compatibility", "off")),
            ),
            _request(
                pmd,
                mode=pmd.MIGRATE_HOLDING_POOL,
                holding_pool="pool2",
                new_pool_by_id=(
                    "/dev/disk/by-id/ata-TESTsda",
                    "/dev/disk/by-id/ata-TESTsdb",
                ),
                replay_pool_props=(("comment", "offsite copy"),),
            ),
        ]
        for request in requests:
            _copy, _catchup, destructive = pmd.build_migration_steps(request)
            sets = [
                (index, step)
                for index, step in enumerate(destructive)
                if step.command[0:2] == ["zpool", "set"]
            ]
            self.assertEqual(len(sets), len(request.replay_pool_props), request.mode)
            imports = [
                index
                for index, step in enumerate(destructive)
                if step.command[0:2] == ["zpool", "import"]
            ]
            applies = [
                index
                for index, step in enumerate(destructive)
                if step.command[0:2] == ["bash", "-c"] and "reapplyholds_apply" in step.command[2]
            ]
            for index, step in sets:
                self.assertEqual(step.command[-1], request.source_pool)
                self.assertFalse(step.fatal)
                self.assertGreater(index, imports[-1])
                self.assertLess(index, applies[0])

    def test_replay_props_step_argv(self):
        pmd = _import_dialogs()
        _copy, _catchup, destructive = pmd.build_migration_steps(
            _request(pmd, replay_pool_props=(("comment", "offsite copy"),))
        )
        step = next(s for s in destructive if s.command[0:2] == ["zpool", "set"])
        self.assertEqual(step.command, ["zpool", "set", "comment=offsite copy", "pool1"])
        self.assertIn("Reapply pool property comment=offsite copy", step.description)

    def test_replay_props_steps_absent_without_props(self):
        pmd = _import_dialogs()
        for request in (
            _request(pmd),
            _request(
                pmd,
                mode=pmd.MIGRATE_HOLDING_POOL,
                holding_pool="pool2",
                new_pool_by_id=(
                    "/dev/disk/by-id/ata-TESTsda",
                    "/dev/disk/by-id/ata-TESTsdb",
                ),
            ),
        ):
            _copy, _catchup, destructive = pmd.build_migration_steps(request)
            self.assertFalse(any(s.command[0:2] == ["zpool", "set"] for s in destructive))

    def test_holding_copy_steps_use_reserved_namespace(self):
        """Holding-mode copies land under <holding>/migrate_<source>/ so they
        can never collide with backup/offsite copies of the same datasets."""
        pmd = _import_dialogs()
        request = _request(
            pmd,
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            new_pool_by_id=(
                "/dev/disk/by-id/ata-TESTsda",
                "/dev/disk/by-id/ata-TESTsdb",
            ),
        )
        copy, catchup, destructive = pmd.build_migration_steps(request)
        texts = [" ".join(step.command) for step in copy[1:3]]
        joined = " ".join(texts)
        self.assertIn("pool2/migrate_pool1/data", joined)
        self.assertIn("pool2/migrate_pool1/vm-100-disk-0", joined)
        for text in texts:
            self.assertNotIn("pool2/pool2/", text)
        # The catch-up incrementals run from the live source pool into
        # the same reserved namespace.
        catchups = [
            s
            for s in catchup
            if s.command[0:2] == ["bash", "-c"]
            and "zfs_migrate_send" in s.command[2]
            and "fromsnap=" in s.command[2]
        ]
        self.assertEqual(len(catchups), 2)
        for step in catchups:
            self.assertIn("sourcefs=pool1/", step.command[2])
            self.assertIn("destfs=pool2/migrate_pool1/", step.command[2])
            self.assertIn("snapname=migrate-2026-09-10T14:30-04:00-cutover", step.command[2])
        # Copy-back replays the holding namespace into the rebuilt pool using
        # the cutover snapshot: a full -R send of the migration snapshot would
        # omit it and lose everything the catch-up carried.
        copyback = [
            s
            for s in destructive
            if s.command[0:2] == ["bash", "-c"]
            and "zfs_migrate_send" in s.command[2]
            and "sourcefs=pool2/migrate_pool1/" in s.command[2]
        ]
        self.assertEqual(len(copyback), 2)
        for step in copyback:
            self.assertIn("snapname=migrate-2026-09-10T14:30-04:00-cutover", step.command[2])
            self.assertNotIn("fromsnap=", step.command[2])
            self.assertIn("destfs=pool1_mig/", step.command[2])
        destroys = [s for s in destructive if s.command[0:2] == ["zfs", "destroy"]]
        self.assertEqual(len(destroys), 1)
        self.assertEqual(destroys[0].command[3], "pool2/migrate_pool1")

    def test_copy_paths_are_single_prefixed(self):
        """Regression: captured dataset names are full zfs paths; the composed
        copy/verify paths must contain the pool prefix exactly once."""
        pmd = _import_dialogs()
        copy, _catchup, _destructive = pmd.build_migration_steps(_request(pmd))
        for step in copy:
            text = " ".join(step.command)
            self.assertNotIn("pool1/pool1/", text)
            self.assertNotIn("pool1_mig/pool1_mig/", text)


class TestRootPoolName(unittest.TestCase):
    def test_finds_pool_of_root_mount(self):
        pmd = _import_dialogs()
        repo = MagicMock()
        repo.list_dataset_info.return_value = [
            {"name": "rpool/ROOT/pve", "mountpoint": "/"},
            {"name": "rpool/var", "mountpoint": "/var"},
        ]
        self.assertEqual(pmd._root_pool_name(repo), "rpool")

    def test_no_root_mount_returns_none(self):
        pmd = _import_dialogs()
        repo = MagicMock()
        repo.list_dataset_info.return_value = [{"name": "pool1/data", "mountpoint": "/data"}]
        self.assertIsNone(pmd._root_pool_name(repo))

    def test_read_failure_returns_none(self):
        pmd = _import_dialogs()
        repo = MagicMock()
        repo.list_dataset_info.side_effect = OSError("boom")
        with capture_logs():
            self.assertIsNone(pmd._root_pool_name(repo))


class TestCutoverConfirm(unittest.TestCase):
    def _run_confirm(self, pmd, typed, responses):
        fake = MagicMock()
        fake.run.side_effect = responses
        entry = MagicMock()
        entry.get_text.return_value = typed
        request = _request(pmd)
        with (
            patch.object(pmd, "create_dialog", return_value=fake),
            patch.object(pmd.Gtk, "Entry", return_value=entry),
        ):
            return pmd._show_cutover_confirm(MagicMock(), request)

    def test_confirm_with_typed_name(self):
        pmd = _import_dialogs()
        ok = self._run_confirm(pmd, "pool1", [pmd._RESPONSE_MIGRATE])
        self.assertTrue(ok)

    def test_cancel_returns_false(self):
        pmd = _import_dialogs()
        ok = self._run_confirm(pmd, "pool1", [pmd.Gtk.ResponseType.CANCEL])
        self.assertFalse(ok)

    def test_confirm_text_mentions_catchup_snapshot_and_quiesce(self):
        """The typed confirmation states the catch-up snapshot and the
        quiesce window, so the user knows what cutover now entails."""
        pmd = _import_dialogs()
        fake = MagicMock()
        fake.run.side_effect = [pmd.Gtk.ResponseType.CANCEL]
        label = MagicMock()
        with (
            patch.object(pmd, "create_dialog", return_value=fake),
            patch.object(pmd.Gtk, "Label", return_value=label),
        ):
            pmd._show_cutover_confirm(MagicMock(), _request(pmd))
        text = label.set_text.call_args.args[0]
        self.assertIn("catch-up", text)
        self.assertIn("quiesced", text)
        self.assertIn("'pool1'", text)


class TestDialogFlow(unittest.TestCase):
    def _run_dialog(self, pmd, state, response):
        fake = MagicMock()

        def respond():
            return response(pmd, state) if callable(response) else response

        fake.run.side_effect = respond
        app = MagicMock()
        with (
            patch.object(pmd, "create_scrolled_dialog", return_value=(fake, MagicMock())),
            patch.object(pmd, "scrub_blocks_pool_op", return_value=None),
        ):
            return pmd.show_migrate_dialog(app, state)

    def test_confirm_returns_request(self):
        pmd = _import_dialogs()
        state = _state(pmd)

        def fill(_pmd, st):
            st.typed = st.pool_name
            return _pmd._RESPONSE_MIGRATE

        request = self._run_dialog(pmd, state, fill)
        self.assertIsNotNone(request)
        self.assertEqual(request.source_pool, "pool1")
        self.assertEqual(request.temp_pool, "pool1_mig")

    def test_request_carries_dialog_rate_limit(self):
        pmd = _import_dialogs()
        state = _state(pmd, rate_limit="100m")

        def fill(_pmd, st):
            st.typed = st.pool_name
            return _pmd._RESPONSE_MIGRATE

        request = self._run_dialog(pmd, state, fill)
        self.assertIsNotNone(request)
        self.assertEqual(request.rate_limit, "100m")

    def test_cancel_returns_none(self):
        pmd = _import_dialogs()
        request = self._run_dialog(pmd, _state(pmd), lambda pmd_, _st: pmd_.Gtk.ResponseType.CANCEL)
        self.assertIsNone(request)

    def test_datasets_scope_returns_the_scope_request_without_a_scrub_gate(self):
        """On the Datasets scope the scope owns the review and the request:
        a confirmed dialog returns what the scope built, and the pool
        scope's scrub gate is not consulted."""
        pmd = _import_dialogs()
        state = _state(pmd)
        state.scope = pmd.SCOPE_DATASETS
        request = object()
        scope = MagicMock()
        scope.problems = ()
        scope.build_request.return_value = request
        fake = MagicMock()
        fake.run.side_effect = [pmd._RESPONSE_MIGRATE, pmd.Gtk.ResponseType.CANCEL]
        app = MagicMock()
        with (
            patch.object(pmd, "create_scrolled_dialog", return_value=(fake, MagicMock())),
            patch.object(pmd, "scrub_blocks_pool_op") as scrub,
            patch.object(pmd, "build_dataset_scope", return_value=scope),
        ):
            self.assertIs(pmd.show_migrate_dialog(app, state), request)
        scrub.assert_not_called()
        scope.refresh.assert_called()
        self.assertEqual(scope.build_request.call_count, 1)

    def test_scrub_blocked_shows_info_and_does_not_migrate(self):
        """A scrub blocker on the source/destination pool blocks Migrate.

        The dialog must show the blocker message and loop back without
        building a request; the follow-up CANCEL then cancels cleanly.
        """
        pmd = _import_dialogs()
        state = _state(pmd)
        state.typed = state.pool_name

        fake = MagicMock()
        fake.run.side_effect = [
            pmd._RESPONSE_MIGRATE,
            pmd.Gtk.ResponseType.CANCEL,
        ]
        app = MagicMock()
        with (
            patch.object(pmd, "create_scrolled_dialog", return_value=(fake, MagicMock())),
            patch.object(pmd, "scrub_blocks_pool_op", return_value="scrub is running on pool1"),
            patch.object(pmd, "_show_info_dialog") as mock_info,
        ):
            request = pmd.show_migrate_dialog(app, state)

        self.assertIsNone(request)
        mock_info.assert_called_once_with(fake, "scrub is running on pool1")
        fake.run.assert_called_with()  # second run() consumed the CANCEL

    def test_dialog_controls_carry_tooltips(self):
        """Combos, radios, entries, replay checks, and Migrate explain themselves."""
        pmd = _import_dialogs()
        state = _state(pmd)
        state.typed = state.pool_name
        # At least one replayable property so the props section builds a row.
        state.origin_pool_props = {"autotrim": "on"}

        fake = MagicMock()
        fake.run.side_effect = [pmd._RESPONSE_MIGRATE]
        app = MagicMock()
        with (
            patch.object(pmd, "create_scrolled_dialog", return_value=(fake, MagicMock())),
            patch.object(pmd, "scrub_blocks_pool_op", return_value=None),
        ):
            request = pmd.show_migrate_dialog(app, state)
        self.assertIsNotNone(request)

        combo_texts = [
            c.args[0] for c in pmd.Gtk.ComboBoxText.return_value.set_tooltip_text.call_args_list
        ]
        # Pool, profile, blocksize, and holding combos.
        self.assertGreaterEqual(len(combo_texts), 4)
        for text in combo_texts:
            self.assertTrue(text and text.strip(), "migrate combo tooltip is empty")
        self.assertTrue(any("Pool to migrate" in t for t in combo_texts))

        entry_texts = [
            c.args[0] for c in pmd.Gtk.Entry.return_value.set_tooltip_text.call_args_list
        ]
        self.assertTrue(any("rate" in t.lower() for t in entry_texts))
        # The bandwidth tooltip states the effective-cap rule: enclosure
        # limits cap the copy alongside this limit.
        self.assertTrue(
            any("the effective cap is the minimum of this limit" in t for t in entry_texts),
            entry_texts,
        )
        self.assertTrue(any("disk enclosures" in t for t in entry_texts), entry_texts)
        self.assertTrue(any("type" in t.lower() and "pool" in t.lower() for t in entry_texts))

        check_texts = [
            c.args[0] for c in pmd.Gtk.CheckButton.return_value.set_tooltip_text.call_args_list
        ]
        self.assertTrue(check_texts, "replay checkboxes carry no tooltips")
        for text in check_texts:
            self.assertTrue(text.strip())

        radio_texts = [
            c.args[0] for c in pmd.Gtk.RadioButton.return_value.set_tooltip_text.call_args_list
        ] + [
            c.args[0]
            for c in (
                pmd.Gtk.RadioButton.new_from_widget.return_value.set_tooltip_text.call_args_list
            )
        ]
        for tip in pmd._TOPOLOGY_RADIO_TOOLTIPS.values():
            self.assertIn(tip, radio_texts)
        self.assertTrue(
            all(text.strip() for text in radio_texts),
            "mode radio tooltip is empty",
        )
        # Two mode radios beyond the topology radios.
        self.assertGreaterEqual(len(radio_texts), len(pmd._TOPOLOGY_RADIO_TOOLTIPS) + 2)

        migrate_texts = [
            c.args[0] for c in fake.add_button.return_value.set_tooltip_text.call_args_list
        ]
        self.assertTrue(any("destructive cutover" in t for t in migrate_texts))


class FakeDatasetRunner:
    """BackupRunner stand-in for dataset action tests."""

    def __init__(self):
        self.running = False
        self.steps = []
        self.operation_detail = None
        self._on_complete = None

    def set_steps(self, steps):
        self.steps = steps

    def start(self, on_complete=None):
        self.running = True
        self._on_complete = on_complete

    def finish(self, cancelled=False, rc=0):
        self.running = False
        if self._on_complete:
            self._on_complete(cancelled=cancelled, rc=rc)


class _Iter:
    def __init__(self, index):
        self.index = index


class FakeListStoreIterable:
    """Minimal ListStore stand-in supporting get_iter_first/iter_next."""

    def __init__(self, rows=None):
        self.rows = rows or []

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

    def get_path(self, it):
        return it.index

    def set_value(self, it, col, value):
        self.rows[it.index][col] = value


class FakeTreeSelection:
    def __init__(self, model, paths=None):
        self.model = model
        self.paths = paths or []

    def get_selected_rows(self):
        return (self.model, self.paths)


class _TreeIter:
    """Path-based iterator stand-in for _NestedTreeStore."""

    def __init__(self, path):
        self.path = path


class _NestedTreeStore:
    """Nested TreeStore stand-in with full iteration.

    refresh_disks_page (reached via the migration completion callback)
    populates and walks the topology store, so this fake supports
    append/iter_children/iter_next/get_value/get_path.
    """

    def __init__(self):
        self.root = []

    def clear(self):
        self.root = []

    def _node(self, parent_path):
        node = self.root
        for idx in parent_path:
            node = node[idx]["children"]
        return node

    def _row_node(self, path):
        return self._node(path[:-1])[path[-1]]

    def append(self, parent_iter, row):
        parent_path = parent_iter.path if parent_iter else ()
        children = self._node(parent_path)
        children.append({"row": list(row), "children": []})
        return _TreeIter(parent_path + (len(children) - 1,))

    def get_iter_first(self):
        return _TreeIter((0,)) if self.root else None

    def iter_children(self, parent_iter):
        parent_path = parent_iter.path if parent_iter else ()
        children = self._node(parent_path)
        return _TreeIter(parent_path + (0,)) if children else None

    def iter_next(self, it):
        parent_path, idx = it.path[:-1], it.path[-1]
        children = self._node(parent_path)
        return _TreeIter(parent_path + (idx + 1,)) if idx + 1 < len(children) else None

    def get_value(self, it, col):
        return self._row_node(it.path)["row"][col]

    def get_path(self, it):
        return it.path

    def get_iter(self, path):
        return _TreeIter(tuple(path))

    def set_value(self, it, col, value):
        self._row_node(it.path)["row"][col] = value


class FakeTreeView:
    def __init__(self, model=None, paths=None):
        self.model = model
        self._selection = FakeTreeSelection(model, paths)

    def get_selection(self):
        return self._selection

    def expand_row(self, path, open_all):
        pass

    def collapse_row(self, path):
        pass


def _dataset_row(name):
    return DatasetRow(name, "-", "filesystem", "1G", "1G", "1G", "-", "-", "yes")


def _make_app(pools=("pool1", "pool2"), root_pool=None):
    """Return a mocked app object ready for Migrate-Pool handler tests."""
    app = MagicMock()
    # Managed-pool scope: the fixture pools are registered so migration
    # sources and holding pools stay pickable.
    app.config = {"pools": [{"name": pool, "offsite_candidate": False} for pool in pools]}
    app.stack.get_visible_child_name.return_value = "disks"

    data = MagicMock()
    data.disks = [_disk("/dev/sda"), _disk("/dev/sdb"), _disk("/dev/sdz")]
    leaf_map = {"pool1": ["/dev/sda", "/dev/sdb"], "pool2": ["/dev/sdz"]}
    data.topologies = {pool: _topology(pool, leaf_map.get(pool, ["/dev/sdz"])) for pool in pools}
    app._disks_inventory_cache = MagicMock()
    app._disks_inventory_cache.get.return_value = data
    app._disks_syncing_selection = False

    app._disks_pool_selector = MagicMock()
    app._disks_pool_selector.get_active_text.return_value = pools[0]
    app._disks_pool_selector.get_model.return_value = [[pools[0]]]
    app.disks_store = FakeListStoreIterable()
    app.disks_view = FakeTreeView(app.disks_store, [])
    app.disks_topology_store = _NestedTreeStore()
    app.disks_topology_view = FakeTreeView(app.disks_topology_store, [])
    app.disks_dataset_store = FakeListStoreIterable()
    app.disks_dataset_view = FakeTreeView(app.disks_dataset_store, [])
    app.dataset_runner = FakeDatasetRunner()
    app.dataset_actions = SimpleNamespace(new_runner=lambda: app.dataset_runner)

    app.known_pools = []
    app._pools_saved_state = []
    app._pools_save_btn = None  # avoid MagicMock in set_button_markup_red
    app.pool_store = FakeListStoreIterable()
    app.pool_view = FakeTreeView(app.pool_store, [])
    app._importable_pool_cache = MagicMock()
    app._importable_pool_cache.get.return_value = set()

    repo = MagicMock()
    repo.list_importable_pool_devices.return_value = {}
    repo.list_importable_pool_names.return_value = set()
    repo.list_pools_full.return_value = [
        {
            "name": pool,
            "size": str(40 * TB),
            "alloc": str(10**9),
            "free": str(40 * TB),
            "freeing": "0",
            "ckpoint": "-",
            "frag": "0%",
            "cap": "3%",
            "health": "ONLINE",
        }
        for pool in pools
    ]
    repo.list_datasets.side_effect = lambda pool, depth=None: [
        _dataset_row(pool),
        _dataset_row(f"{pool}/data"),
        _dataset_row(f"{pool}/vm-100-disk-0"),
    ]
    mount_info = []
    if root_pool:
        mount_info.append({"name": f"{root_pool}/ROOT/pve", "mountpoint": "/"})
    repo.list_dataset_info.return_value = mount_info

    app.ctx = MagicMock()
    app.ctx.zfs_repository = repo
    app.ctx.zfs_caps = MagicMock()
    return app


def _isolated_mkstemp_factory(tmpdir, created):
    """An mkstemp redirect scoped to the handler's captured-holds TSV.

    The product stages the holds file with the `migrate-holds-` prefix;
    only calls carrying that prefix are routed into *tmpdir* and recorded
    in *created*.  Everything else — zlm's `.lock-` staging included —
    keeps the real tempfile.mkstemp: redirecting those too once raced the
    holds dir's deletion against an in-flight lock write under full-suite
    load (the 2026-11-17 ENOENT flake).
    """
    real_mkstemp = tempfile.mkstemp

    def _isolated_mkstemp(*args, **kwargs):
        if not str(kwargs.get("prefix", "")).startswith("migrate-holds-"):
            return real_mkstemp(*args, **kwargs)
        kwargs["dir"] = tmpdir
        fd, path = real_mkstemp(*args, **kwargs)
        created.append(path)
        return fd, path

    return _isolated_mkstemp


def _drive_handler(
    pmd,
    app,
    request,
    confirm_cutover=True,
    zlm=None,
    written=None,
    disruptive_confirm=True,
    export_ready=True,
):
    """Run on_migrate with the dialog and cutover gates scripted.

    *written* seeds the quiesce oracle: None means quiesced (empty map);
    a mapping of dataset → bytes keeps those datasets "written since the
    cutover snapshot" for refusal-path tests.
    """
    if zlm is None:
        zlm = MagicMock()
        zlm.acquire.return_value = "/lock/pool1"
    nc = MagicMock()
    nc.is_two_node.return_value = False
    stack = contextlib.ExitStack()
    # The handler overwrites request.holds_file with a fresh mkstemp; route
    # it into a per-drive temp dir so tests that never finish (or that
    # deliberately keep) the file cannot litter the real /tmp. The created
    # paths are exposed on the stack for assertions. Only the handler's
    # own migrate-holds- staging is redirected (see the factory).
    holds_tmpdir = stack.enter_context(tempfile.TemporaryDirectory(prefix="migrate-holds-test-"))
    holds_files = []
    stack.enter_context(
        patch.object(pmd.tempfile, "mkstemp", _isolated_mkstemp_factory(holds_tmpdir, holds_files))
    )
    patches = [
        patch.object(pmd, "show_migrate_dialog", return_value=request),
        patch.object(pmd, "_show_cutover_confirm", return_value=confirm_cutover),
        patch.object(pmd, "_written_since", return_value={} if written is None else written),
        patch.object(pmd, "_show_disruptive_confirm", return_value=disruptive_confirm),
        patch.object(pmd, "_prepare_pool_export", return_value=export_ready),
        patch.object(pmd, "node_config", nc),
        patch.object(pmd, "zlm", zlm),
    ]
    for p in patches:
        stack.enter_context(p)
    stack.holds_tmpdir = holds_tmpdir
    stack.holds_files = holds_files
    try:
        with capture_logs():
            pmd.on_migrate(app)
    except BaseException:
        stack.close()
        raise
    # The runner completes asynchronously (FakeDatasetRunner.finish), so the
    # caller must keep the patch stack alive until completion.
    return zlm, stack


class TestHandlerGuards(unittest.TestCase):
    def test_compute_host_warns(self):
        pmd = _import_dialogs()
        app = _make_app()
        nc = MagicMock()
        nc.is_two_node.return_value = True
        nc.is_storage_host.return_value = False
        with (
            patch.object(pmd, "node_config", nc),
            patch.object(pmd, "show_migrate_dialog") as dialog,
            capture_logs() as logs,
        ):
            pmd.on_migrate(app)
        dialog.assert_not_called()
        self.assertTrue(any("storage host" in m for m in logs))

    def test_lock_conflict_warns_and_discards_holds_file(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        zlm = MagicMock()
        zlm.acquire.side_effect = RuntimeError(
            "conflict: cannot acquire w lock on pool1: "
            "held by dataset='pool1' type=write pid=7 script=zfsdailybackup"
        )
        mock_zlm, stack = _drive_handler(pmd, app, request, zlm=zlm)
        try:
            self.assertEqual(app.dataset_runner.steps, [])
            self.assertFalse(app.dataset_runner.running)
            mock_zlm.release.assert_not_called()
        finally:
            stack.close()

    def test_lock_conflict_message_names_holder(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        zlm = MagicMock()
        zlm.acquire.side_effect = RuntimeError(
            "conflict: cannot acquire w lock on pool1: "
            "held by dataset='pool1' type=write pid=7 script=zfsdailybackup"
        )
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with (
            patch.object(pmd, "show_migrate_dialog", return_value=request),
            patch.object(pmd, "node_config", nc),
            patch.object(pmd, "zlm", zlm),
            capture_logs() as logs,
        ):
            pmd.on_migrate(app)
        self.assertTrue(
            any(
                "Migrate pool start failed for 'pool1'" in line and "script=zfsdailybackup" in line
                for line in logs
            ),
            logs,
        )

    def test_runs_while_another_dataset_action_is_active(self):
        """No global gate: migrate starts even with another runner busy."""
        pmd = _import_dialogs()
        app = _make_app()
        app.dataset_runner.running = True
        request = _request(pmd)
        _mock_zlm, stack = _drive_handler(pmd, app, request)
        try:
            self.assertTrue(app.dataset_runner.running)
            self.assertEqual(app.dataset_runner.operation_detail, "Migrate Pool: pool1")
        finally:
            stack.close()

    def test_on_migrate_parses_human_scaled_pool_sizes_and_skips_malformed(self):
        pmd = _import_dialogs()
        app = _make_app(pools=("pool1", "pool2"))
        app.ctx.zfs_repository.list_pools_full.return_value = [
            {
                "name": "pool1",
                "size": "40T",
                "alloc": "1.20G",
                "free": "39.5T",
                "freeing": "0",
                "ckpoint": "-",
                "frag": "0%",
                "cap": "3%",
                "health": "ONLINE",
            },
            {"name": "pool2", "alloc": "-", "free": "10T"},
            {"name": "bad", "alloc": "1G", "free": None},
            {"alloc": "1G", "free": "1G"},
        ]
        captured = {}

        def _capture_dialog(_app, state, *_args, **_kwargs):
            captured["alloc"] = dict(state.pool_alloc)
            captured["free"] = dict(state.pool_free)

        with patch.object(pmd, "show_migrate_dialog", side_effect=_capture_dialog):
            pmd.on_migrate(app)

        self.assertEqual(captured["alloc"], {"pool1": pmd.parse_zfs_bytes("1.20G")})
        self.assertEqual(captured["free"], {"pool1": pmd.parse_zfs_bytes("39.5T")})

    def test_no_pools_warns(self):
        pmd = _import_dialogs()
        app = _make_app(pools=("pool1",))
        app._disks_inventory_cache.get.return_value.topologies = {}
        with (
            patch.object(pmd, "show_migrate_dialog") as dialog,
            capture_logs() as logs,
        ):
            pmd.on_migrate(app)
        dialog.assert_not_called()
        self.assertTrue(any("No managed pools" in m for m in logs))

    def test_root_pool_only_shows_info_dialog(self):
        pmd = _import_dialogs()
        app = _make_app(pools=("pool1",), root_pool="pool1")
        with (
            patch.object(pmd, "show_migrate_dialog") as dialog,
            patch.object(pmd, "_show_info_dialog") as info,
            capture_logs(),
        ):
            pmd.on_migrate(app)
        dialog.assert_not_called()
        info.assert_called_once()

    def test_unregistered_pool_not_a_source_or_holding(self):
        """Managed-pool scope: unregistered pools are neither source nor holding."""
        pmd = _import_dialogs()
        app = _make_app(pools=("pool1", "bootpool"))
        app.config = {"pools": [{"name": "pool1", "offsite_candidate": False}]}
        with patch.object(pmd, "show_migrate_dialog", return_value=None) as dialog:
            pmd.on_migrate(app)
        dialog.assert_called_once()
        state = dialog.call_args[0][1]
        self.assertEqual(state.pools, ["pool1"])
        self.assertEqual(state.holding_pools, ["pool1"])

    def test_preselected_valid_source_opens_wizard_with_that_pool(self):
        pmd = _import_dialogs()
        app = _make_app(pools=("pool1", "pool2"))
        app._disks_pool_selector.get_active_text.return_value = "pool2"
        with (
            patch.object(pmd, "show_migrate_dialog", return_value=None) as dialog,
            patch.object(pmd, "_show_info_dialog") as info,
            capture_logs(),
        ):
            pmd.on_migrate(app)
        info.assert_not_called()
        state = dialog.call_args.args[1]
        self.assertEqual(state.pool_name, "pool2")

    def test_preselected_empty_pool_explains_and_skips_wizard(self):
        pmd = _import_dialogs()
        app = _make_app(pools=("pool1", "pool2"))
        app._disks_pool_selector.get_active_text.return_value = "pool2"
        # pool2 is imported but has no datasets, so it cannot be a source.
        app.ctx.zfs_repository.list_datasets.side_effect = lambda pool, depth=None: (
            [_dataset_row(pool)]
            if pool == "pool2"
            else [_dataset_row(pool), _dataset_row(f"{pool}/data")]
        )
        with (
            patch.object(pmd, "show_migrate_dialog") as dialog,
            patch.object(pmd, "_show_info_dialog") as info,
            capture_logs(),
        ):
            pmd.on_migrate(app)
        dialog.assert_not_called()
        info.assert_called_once()
        message = info.call_args.args[2]
        self.assertIn("no datasets", message)
        self.assertIn("holding pool", message)

    def test_preselected_root_pool_explains_and_skips_wizard(self):
        pmd = _import_dialogs()
        app = _make_app(pools=("pool1", "pool2"), root_pool="pool1")
        app._disks_pool_selector.get_active_text.return_value = "pool1"
        with (
            patch.object(pmd, "show_migrate_dialog") as dialog,
            patch.object(pmd, "_show_info_dialog") as info,
            capture_logs(),
        ):
            pmd.on_migrate(app)
        dialog.assert_not_called()
        info.assert_called_once()
        self.assertIn("root filesystem", info.call_args.args[2])

    def test_dialog_cancel_starts_nothing(self):
        pmd = _import_dialogs()
        app = _make_app()
        mock_zlm, stack = _drive_handler(pmd, app, None)
        with stack:
            self.assertEqual(app.dataset_runner.steps, [])
            self.assertFalse(app.dataset_runner.running)
            mock_zlm.acquire.assert_not_called()


class TestHandlerExecution(unittest.TestCase):
    def test_full_migration_runs_copy_then_cutover(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request)
        with stack:
            # Copy phase started (snapshot, create pool, 2 copies, 2
            # verifies, hold capture).
            self.assertEqual(len(app.dataset_runner.steps), 7)
            self.assertTrue(app.dataset_runner.running)
            self.assertEqual(app.dataset_runner.operation_detail, "Migrate Pool: pool1")
            app.dataset_runner.finish(rc=0)
            # Catch-up phase started (snapshot + 2 incrementals) after the
            # typed confirmation; the detail persists across restarts.
            self.assertEqual(len(app.dataset_runner.steps), 3)
            self.assertEqual(app.dataset_runner.operation_detail, "Migrate Pool: pool1")
            app.dataset_runner.finish(rc=0)
            # Destructive phase started after the quiesce/VM/disruption/export
            # gates: export, import-rename, reapply holds, remove holds file.
            self.assertEqual(len(app.dataset_runner.steps), 4)
            self.assertEqual(app.dataset_runner.operation_detail, "Migrate Pool: pool1")
            app.dataset_runner.finish(rc=0)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            app._disks_inventory_cache.invalidate.assert_called_once()

    def test_copy_failure_skips_cutover(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request)
        with stack:
            app.dataset_runner.finish(rc=1)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            app._disks_inventory_cache.invalidate.assert_called_once()

    def test_start_failure_discards_holds_file(self):
        """A run that fails to start must not strand the captured-holds TSV.

        A lock conflict is an expected refusal: WARN (naming the holder via
        the zlm error), discard the file, return — no traceback.
        """
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        zlm = MagicMock()
        zlm.acquire.side_effect = RuntimeError("lock unavailable")
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with tempfile.TemporaryDirectory(prefix="migrate-holds-test-") as tmpdir:
            created = []
            with (
                patch.object(pmd.tempfile, "mkstemp", _isolated_mkstemp_factory(tmpdir, created)),
                patch.object(pmd, "show_migrate_dialog", return_value=request),
                patch.object(pmd, "node_config", nc),
                patch.object(pmd, "zlm", zlm),
                capture_logs() as logs,
            ):
                pmd.on_migrate(app)
            self.assertEqual(len(created), 1)
            self.assertFalse(os.path.exists(created[0]))
            self.assertTrue(any("start failed" in line for line in logs), logs)
            self.assertEqual(app.dataset_runner.steps, [])
            self.assertFalse(app.dataset_runner.running)
            zlm.release.assert_not_called()

    def test_deferred_cutover_releases_lock_without_cutover(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request, confirm_cutover=False)
        with stack:
            app.dataset_runner.finish(rc=0)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            # The runner was not started a second time.
            self.assertFalse(app.dataset_runner.running)

    def test_holding_mode_uses_holding_request(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(
            pmd,
            mode=pmd.MIGRATE_HOLDING_POOL,
            holding_pool="pool2",
            new_pool_topology="mirror",
            new_pool_by_id=("/dev/disk/by-id/ata-TESTsda", "/dev/disk/by-id/ata-TESTsdb"),
        )
        mock_zlm, stack = _drive_handler(pmd, app, request)
        with stack:
            self.assertEqual(len(app.dataset_runner.steps), 6)
            app.dataset_runner.finish(rc=0)
            # Catch-up (3), then the gated destructive list (12, no holding
            # export) in holding mode.
            self.assertEqual(len(app.dataset_runner.steps), 3)
            app.dataset_runner.finish(rc=0)
            self.assertEqual(len(app.dataset_runner.steps), 12)
            app.dataset_runner.finish(rc=0)
            mock_zlm.release.assert_called_once_with("/lock/pool1")


class TestSourceLayoutRevalidation(unittest.TestCase):
    """Execution-time re-validation of the reviewed dataset layout."""

    def _app_with_changing_layout(self):
        """App whose pool1 dataset list changes between dialog capture and
        the execution-time re-validation (vm-100-disk-0 renamed to newdata)."""
        app = _make_app()
        repo = app.ctx.zfs_repository
        calls = {"n": 0}

        def listing(pool, depth=None):
            # Only the handler's depth=1 listings advance the change; the
            # unfinished-migration probe lists without a depth and must not.
            if depth == 1:
                calls["n"] += 1
            rows = [
                _dataset_row(pool),
                _dataset_row(f"{pool}/data"),
                _dataset_row(f"{pool}/vm-100-disk-0"),
            ]
            if calls["n"] > 2 and pool == "pool1":
                rows = [
                    _dataset_row(pool),
                    _dataset_row(f"{pool}/data"),
                    _dataset_row(f"{pool}/newdata"),
                ]
            return rows

        repo.list_datasets.side_effect = listing
        return app

    def test_layout_change_aborts_before_lock(self):
        pmd = _import_dialogs()
        app = self._app_with_changing_layout()
        request = _request(pmd)
        mock_zlm = MagicMock()
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with (
            patch.object(pmd, "show_migrate_dialog", return_value=request),
            patch.object(pmd, "_show_info_dialog") as info,
            patch.object(pmd, "node_config", nc),
            patch.object(pmd, "zlm", mock_zlm),
            capture_logs() as logs,
        ):
            pmd.on_migrate(app)
        mock_zlm.acquire.assert_not_called()
        self.assertEqual(app.dataset_runner.steps, [])
        self.assertFalse(app.dataset_runner.running)
        info.assert_called_once()
        self.assertTrue(any("changed after the review" in m for m in logs))

    def test_matching_layout_proceeds(self):
        # Exercised by TestHandlerExecution (the fixture returns a stable
        # layout); this pins the helper's contract directly.
        pmd = _import_dialogs()
        repo = MagicMock()
        repo.list_datasets.return_value = [
            _dataset_row("pool1"),
            _dataset_row("pool1/data"),
            _dataset_row("pool1/vm-100-disk-0"),
        ]
        self.assertIsNone(pmd._source_layout_changed(repo, _request(pmd)))

    def test_added_and_removed_datasets_reported(self):
        pmd = _import_dialogs()
        repo = MagicMock()
        repo.list_datasets.return_value = [
            _dataset_row("pool1"),
            _dataset_row("pool1/data"),
            _dataset_row("pool1/brand-new"),
        ]
        reason = pmd._source_layout_changed(repo, _request(pmd))
        self.assertIn("added: pool1/brand-new", reason)
        self.assertIn("removed: pool1/vm-100-disk-0", reason)

    def test_listing_error_reported(self):
        pmd = _import_dialogs()
        repo = MagicMock()
        repo.list_datasets.side_effect = OSError("boom")
        reason = pmd._source_layout_changed(repo, _request(pmd))
        self.assertIn("could not re-read", reason)


class TestRunningVmsOnPool(unittest.TestCase):
    """_running_vms_on_pool maps zvols to VMs and asks qm (locally or over
    ssh on the compute host) which of them still run."""

    def _repo(self, zvols):
        repo = MagicMock()
        repo.list_volume_names.return_value = list(zvols)
        return repo

    def _node_config(self, two_node=False, compute_host=""):
        nc = MagicMock()
        nc.is_two_node.return_value = two_node
        nc.load_node_config.return_value = {"compute_host": compute_host}
        return nc

    def test_single_node_running_vm_reported(self):
        pmd = _import_dialogs()
        repo = self._repo(["pool1/vm-100-disk-0", "pool1/vm-207-disk-0", "pool1/data"])
        with (
            patch.object(pmd, "node_config", self._node_config()),
            mock_subprocess() as sub,
        ):
            sub.set_command_handler(
                r"^qm status 100$", lambda cmd, **kw: sub._completed("status: running\n")
            )
            sub.set_command_handler(
                r"^qm status 207$", lambda cmd, **kw: sub._completed("status: stopped\n")
            )
            running = pmd._running_vms_on_pool(repo, "pool1")
        self.assertEqual(running, {"100": ["pool1/vm-100-disk-0"]})
        self.assertEqual(sub.calls[0][0], ["qm", "status", "100"])
        self.assertEqual(sub.calls[1][0], ["qm", "status", "207"])

    def test_two_node_checks_compute_host_over_ssh(self):
        pmd = _import_dialogs()
        repo = self._repo(["pool1/vm-100-disk-0"])
        with (
            patch.object(
                pmd, "node_config", self._node_config(two_node=True, compute_host="tweety")
            ),
            mock_subprocess() as sub,
        ):
            sub.set_command_handler(r"^ssh ", lambda cmd, **kw: sub._completed("status: running\n"))
            running = pmd._running_vms_on_pool(repo, "pool1")
        self.assertEqual(running, {"100": ["pool1/vm-100-disk-0"]})
        argv = sub.calls[0][0]
        self.assertEqual(argv[0], "ssh")
        self.assertIn("root@tweety", argv)
        self.assertEqual(argv[-3:], ["qm", "status", "100"])

    def test_non_proxmox_zvols_are_ignored(self):
        pmd = _import_dialogs()
        repo = self._repo(["pool1/data", "pool1/subvol-5-disk-0"])
        with (
            patch.object(pmd, "node_config", self._node_config()),
            mock_subprocess() as sub,
        ):
            running = pmd._running_vms_on_pool(repo, "pool1")
        self.assertEqual(running, {})
        self.assertEqual(sub.calls, [])

    def test_subprocess_failure_skips_vm(self):
        pmd = _import_dialogs()
        repo = self._repo(["pool1/vm-100-disk-0"])

        def _boom(cmd, **kw):
            raise FileNotFoundError("qm not installed")

        with (
            patch.object(pmd, "node_config", self._node_config()),
            mock_subprocess() as sub,
            capture_logs() as logs,
        ):
            sub.set_command_handler(r"^qm status", _boom)
            running = pmd._running_vms_on_pool(repo, "pool1")
        self.assertEqual(running, {})
        self.assertTrue(any("Could not check the status of VM 100" in line for line in logs), logs)

    def test_two_node_without_compute_host_skips_check(self):
        pmd = _import_dialogs()
        repo = self._repo(["pool1/vm-100-disk-0"])
        with (
            patch.object(pmd, "node_config", self._node_config(two_node=True, compute_host="")),
            mock_subprocess() as sub,
            capture_logs() as logs,
        ):
            running = pmd._running_vms_on_pool(repo, "pool1")
        self.assertEqual(running, {})
        self.assertEqual(sub.calls, [])
        self.assertTrue(any("skipping the running check" in line for line in logs), logs)

    def test_single_node_backup_zvol_excluded_when_qm_config_points_elsewhere(self):
        pmd = _import_dialogs()
        repo = self._repo(["z40tb/threeamigos/proxmox/vm-100-disk-0"])
        with (
            patch.object(pmd, "node_config", self._node_config()),
            patch.object(
                pmd,
                "_load_pve_zfspool_map",
                return_value={"live-zfs": "threeamigos/proxmox"},
            ),
            mock_subprocess() as sub,
        ):
            sub.set_command_handler(
                r"^qm status 100$", lambda cmd, **kw: sub._completed("status: running\n")
            )
            sub.set_command_handler(
                r"^qm config 100$",
                lambda cmd, **kw: sub._completed("scsi0: live-zfs:vm-100-disk-0,size=32G\n"),
            )
            running = pmd._running_vms_on_pool(repo, "z40tb")
        self.assertEqual(running, {})

    def test_two_node_backup_zvol_excluded_when_lio_backstores_point_elsewhere(self):
        pmd = _import_dialogs()
        backup_repo = self._repo(["z40tb/threeamigos/proxmox/vm-100-disk-0"])
        live_repo = self._repo(["threeamigos/proxmox/vm-100-disk-0"])
        backstores = {"/dev/zvol/threeamigos/proxmox/vm-100-disk-0": "vm-100-disk-0"}
        with (
            patch.object(
                pmd, "node_config", self._node_config(two_node=True, compute_host="tweety")
            ),
            patch.object(pmd, "_collect_lio_backstores", return_value=backstores),
            mock_subprocess() as sub,
        ):
            sub.set_command_handler(r"^ssh ", lambda cmd, **kw: sub._completed("status: running\n"))
            self.assertEqual(pmd._running_vms_on_pool(backup_repo, "z40tb"), {})
            self.assertEqual(
                pmd._running_vms_on_pool(live_repo, "threeamigos"),
                {"100": ["threeamigos/proxmox/vm-100-disk-0"]},
            )

    def test_single_volume_reports_its_running_vm(self):
        pmd = _import_dialogs()
        with (
            patch.object(pmd, "node_config", self._node_config()),
            patch.object(pmd, "_load_pve_zfspool_map", return_value={"live": "pool1"}),
            mock_subprocess() as sub,
        ):
            sub.set_command_handler(
                r"^qm status 100$", lambda cmd, **kw: sub._completed("status: running\n")
            )
            sub.set_command_handler(
                r"^qm config 100$",
                lambda cmd, **kw: sub._completed("scsi0: live:vm-100-disk-0,size=32G\n"),
            )
            vmid = pmd.running_vm_using_volume("pool1/vm-100-disk-0")
        self.assertEqual(vmid, "100")
        self.assertEqual(
            [c[0] for c in sub.calls], [["qm", "status", "100"], ["qm", "config", "100"]]
        )

    def test_single_volume_of_a_stopped_vm_reports_nothing(self):
        pmd = _import_dialogs()
        with (
            patch.object(pmd, "node_config", self._node_config()),
            mock_subprocess() as sub,
        ):
            sub.set_command_handler(
                r"^qm status 100$", lambda cmd, **kw: sub._completed("status: stopped\n")
            )
            vmid = pmd.running_vm_using_volume("pool1/vm-100-disk-0")
        self.assertIsNone(vmid)
        self.assertEqual([c[0] for c in sub.calls], [["qm", "status", "100"]])

    def test_single_volume_not_named_like_a_vm_disk_is_never_reported(self):
        pmd = _import_dialogs()
        with mock_subprocess() as sub:
            self.assertIsNone(pmd.running_vm_using_volume("pool1/data"))
        self.assertEqual(sub.calls, [])

    def test_single_volume_backup_copy_is_not_reported(self):
        pmd = _import_dialogs()
        with (
            patch.object(pmd, "node_config", self._node_config()),
            patch.object(pmd, "_load_pve_zfspool_map", return_value={"live": "pool1"}),
            mock_subprocess() as sub,
        ):
            sub.set_command_handler(
                r"^qm status 100$", lambda cmd, **kw: sub._completed("status: running\n")
            )
            sub.set_command_handler(
                r"^qm config 100$",
                lambda cmd, **kw: sub._completed("scsi0: live:vm-100-disk-0,size=32G\n"),
            )
            vmid = pmd.running_vm_using_volume("backup/pool1/vm-100-disk-0")
        self.assertIsNone(vmid)

    def test_single_volume_live_disk_in_two_node_mode(self):
        pmd = _import_dialogs()
        backstores = {"/dev/zvol/threeamigos/proxmox/vm-100-disk-0": "vm-100-disk-0"}
        with (
            patch.object(
                pmd, "node_config", self._node_config(two_node=True, compute_host="tweety")
            ),
            patch.object(pmd, "_collect_lio_backstores", return_value=backstores),
            mock_subprocess() as sub,
        ):
            sub.set_command_handler(r"^ssh ", lambda cmd, **kw: sub._completed("status: running\n"))
            live = pmd.running_vm_using_volume("threeamigos/proxmox/vm-100-disk-0")
            copy = pmd.running_vm_using_volume("backup/threeamigos/proxmox/vm-100-disk-0")
        self.assertEqual(live, "100")
        self.assertIsNone(copy)


class TestRunningVmsWarning(unittest.TestCase):
    def _run(self, pmd, response, running):
        fake = MagicMock()
        fake.run.return_value = response
        with patch.object(pmd, "create_dialog", return_value=fake):
            return pmd._show_running_vms_warning(MagicMock(), "pool1", running)

    def test_yes_continues(self):
        pmd = _import_dialogs()
        self.assertTrue(self._run(pmd, pmd.Gtk.ResponseType.YES, {"100": ["pool1/vm-100-disk-0"]}))

    def test_no_defers(self):
        pmd = _import_dialogs()
        self.assertFalse(self._run(pmd, pmd.Gtk.ResponseType.NO, {"100": ["pool1/vm-100-disk-0"]}))

    def test_dialog_lists_vm_ids_and_zvols(self):
        pmd = _import_dialogs()
        fake = MagicMock()
        fake.run.return_value = pmd.Gtk.ResponseType.NO
        label = MagicMock()
        with (
            patch.object(pmd, "create_dialog", return_value=fake),
            patch.object(pmd.Gtk, "Label", return_value=label),
        ):
            pmd._show_running_vms_warning(MagicMock(), "pool1", {"100": ["pool1/vm-100-disk-0"]})
        text = label.set_text.call_args.args[0]
        self.assertIn("pool 'pool1'", text)
        self.assertIn("VM 100", text)
        self.assertIn("pool1/vm-100-disk-0", text)
        self.assertIn("writes after that snapshot are lost", text)


class TestCutoverGates(unittest.TestCase):
    """The cutover-time layout re-check and the post-catch-up gates."""

    def _app_with_late_layout_change(self):
        """App whose pool1 layout is stable through the pre-copy check but
        changes before the cutover-time re-check."""
        app = _make_app()
        repo = app.ctx.zfs_repository
        calls = {"n": 0}

        def listing(pool, depth=None):
            # Only the handler's depth=1 listings advance the change; the
            # unfinished-migration probe lists without a depth and must not.
            if depth == 1:
                calls["n"] += 1
            rows = [
                _dataset_row(pool),
                _dataset_row(f"{pool}/data"),
                _dataset_row(f"{pool}/vm-100-disk-0"),
            ]
            if calls["n"] > 3 and pool == "pool1":
                rows = [
                    _dataset_row(pool),
                    _dataset_row(f"{pool}/data"),
                    _dataset_row(f"{pool}/newdata"),
                ]
            return rows

        repo.list_datasets.side_effect = listing
        return app

    def test_layout_change_at_cutover_aborts_without_cutover(self):
        pmd = _import_dialogs()
        app = self._app_with_late_layout_change()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request)
        with stack:
            with (
                patch.object(pmd, "_show_info_dialog") as info,
                patch.object(pmd, "_show_cutover_confirm") as confirm,
                capture_logs() as logs,
            ):
                app.dataset_runner.finish(rc=0)  # copy phase
            confirm.assert_not_called()
            self.assertFalse(app.dataset_runner.running)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            info.assert_called_once()
            self.assertIn("changed", info.call_args.args[2])
            self.assertTrue(any("changed at cutover time" in line for line in logs), logs)

    def test_running_vms_gate_offered_after_catchup(self):
        """The running-VM warning fires after the catch-up completes (and the
        quiesce gate passes), before the disruptive-steps confirmation."""
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        _mock_zlm, stack = _drive_handler(pmd, app, request)
        with stack:
            with (
                patch.object(
                    pmd, "_running_vms_on_pool", return_value={"100": ["pool1/vm-100-disk-0"]}
                ) as vm_check,
                patch.object(pmd, "_show_running_vms_warning", return_value=True) as warn,
                patch.object(pmd, "_show_disruptive_confirm") as disruptive,
            ):
                app.dataset_runner.finish(rc=0)  # copy phase
                self.assertFalse(vm_check.called)
                app.dataset_runner.finish(rc=0)  # catch-up phase
            vm_check.assert_called_once()
            warn.assert_called_once()
            disruptive.assert_called_once()
            # Confirmed continuation starts the destructive phase.
            self.assertTrue(app.dataset_runner.running)
            self.assertEqual(len(app.dataset_runner.steps), 4)

    def test_declined_running_vm_warning_defers_cutover(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request)
        with stack:
            with (
                patch.object(
                    pmd, "_running_vms_on_pool", return_value={"100": ["pool1/vm-100-disk-0"]}
                ),
                patch.object(pmd, "_show_running_vms_warning", return_value=False),
                patch.object(pmd, "_show_disruptive_confirm") as disruptive,
                capture_logs() as logs,
            ):
                app.dataset_runner.finish(rc=0)  # copy phase
                app.dataset_runner.finish(rc=0)  # catch-up phase
            disruptive.assert_not_called()
            self.assertFalse(app.dataset_runner.running)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            self.assertTrue(any("running VMs declined" in line for line in logs), logs)


class TestQuiesceAndDisruptionGates(unittest.TestCase):
    """The enforced quiesce gate, disruptive confirmation, and export prep."""

    def test_written_dataset_refuses_until_user_defers(self):
        """A dataset written since the cutover snapshot blocks the gate;
        Re-check re-queries (still refusing while the writer lives)."""
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(
            pmd, app, request, written={"pool1": 4096, "pool1/data": 0}
        )
        with stack:
            with (
                patch.object(
                    pmd, "_show_quiesce_refusal", side_effect=["recheck", "defer"]
                ) as refusal,
                patch.object(pmd, "_show_disruptive_confirm") as disruptive,
                capture_logs() as logs,
            ):
                app.dataset_runner.finish(rc=0)  # copy phase
                app.dataset_runner.finish(rc=0)  # catch-up → refuse, recheck, refuse, defer
            self.assertEqual(refusal.call_count, 2)
            disruptive.assert_not_called()
            self.assertFalse(app.dataset_runner.running)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            self.assertTrue(any("not quiesced" in line for line in logs), logs)

    def test_quiesce_refusal_defer_path(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request, written={"pool1/data": 8192})
        with stack:
            with (
                patch.object(pmd, "_show_quiesce_refusal", return_value="defer"),
                patch.object(pmd, "_show_disruptive_confirm") as disruptive,
                capture_logs() as logs,
            ):
                app.dataset_runner.finish(rc=0)  # copy phase
                app.dataset_runner.finish(rc=0)  # catch-up phase → refusal → defer
            disruptive.assert_not_called()
            self.assertFalse(app.dataset_runner.running)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            self.assertTrue(any("not quiesced" in line for line in logs), logs)

    def test_quiesce_recheck_passes_after_writers_stop(self):
        """Re-check with a quiet oracle passes the gate in the same loop."""
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request, written={"pool1": 512})
        with stack:
            with (
                patch.object(pmd, "_show_quiesce_refusal", return_value="recheck"),
                patch.object(pmd, "_running_vms_on_pool", return_value={}),
                patch.object(pmd, "_show_disruptive_confirm", return_value=True),
                patch.object(pmd, "_prepare_pool_export", return_value=True),
            ):
                app.dataset_runner.finish(rc=0)  # copy phase
                # First refusal → recheck still sees the writer (loop repeats);
                # then the writer stops and the gate passes into destructive.
                pmd._written_since.side_effect = [
                    {"pool1": 512},  # first query (refusal)
                    {"pool1": 0},  # recheck query (passes)
                ]
                app.dataset_runner.finish(rc=0)  # catch-up phase
            self.assertTrue(app.dataset_runner.running)
            self.assertEqual(len(app.dataset_runner.steps), 4)
            mock_zlm.release.assert_not_called()

    def test_unverifiable_quiescence_defers(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request)
        with stack:
            with (
                patch.object(pmd, "_written_since", side_effect=RuntimeError("zfs list failed")),
                patch.object(pmd, "_show_disruptive_confirm") as disruptive,
                capture_logs() as logs,
            ):
                app.dataset_runner.finish(rc=0)  # copy phase
                app.dataset_runner.finish(rc=0)  # catch-up phase → unverifiable
            disruptive.assert_not_called()
            self.assertFalse(app.dataset_runner.running)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            self.assertTrue(any("quiescence unverifiable" in line for line in logs), logs)

    def test_declined_disruptive_confirm_defers(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request, disruptive_confirm=False)
        with stack:
            with capture_logs() as logs:
                app.dataset_runner.finish(rc=0)  # copy phase
                app.dataset_runner.finish(rc=0)  # catch-up phase
            self.assertFalse(app.dataset_runner.running)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            self.assertTrue(
                any("disruptive-steps confirmation declined" in line for line in logs), logs
            )

    def test_export_blockers_defer_before_destructive(self):
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        mock_zlm, stack = _drive_handler(pmd, app, request, export_ready=False)
        with stack:
            with capture_logs() as logs:
                app.dataset_runner.finish(rc=0)  # copy phase
                app.dataset_runner.finish(rc=0)  # catch-up phase
            self.assertFalse(app.dataset_runner.running)
            mock_zlm.release.assert_called_once_with("/lock/pool1")
            self.assertTrue(any("export blockers remain" in line for line in logs), logs)


class TestPreparePoolExport(unittest.TestCase):
    """_prepare_pool_export: unmount-then-verify before any export runs."""

    @staticmethod
    def _busy_reason(category, dataset, detail):
        """A SimpleNamespace that looks like a gui_helpers.BusyReason."""

        return SimpleNamespace(category=category, dataset=dataset, detail=detail)

    def test_no_blockers_passes_without_unmount(self):
        pmd = _import_dialogs()
        app = _make_app()
        repo = MagicMock()
        with (
            patch.object(pmd, "_collect_export_blockers", return_value=[]) as collect,
            patch.object(pmd, "_unmount_pool_filesystems") as unmount,
        ):
            self.assertTrue(pmd._prepare_pool_export(app, repo, "pool1"))
        collect.assert_called_once_with(repo, "pool1")
        unmount.assert_not_called()

    def test_unmountable_pool_passes_after_sweep(self):
        """Mounted filesystems are unmounted by the sweep; a clean re-collect
        clears the pool for export."""
        pmd = _import_dialogs()
        app = _make_app()
        repo = MagicMock()
        blocker = self._busy_reason("mounted", "pool1/data", "mounted")
        with (
            patch.object(pmd, "_collect_export_blockers", side_effect=[[blocker], []]),
            patch.object(pmd, "_unmount_pool_filesystems", return_value=(True, "")) as unmount,
        ):
            self.assertTrue(pmd._prepare_pool_export(app, repo, "pool1"))
        unmount.assert_called_once()

    def test_failed_unmount_refuses(self):
        pmd = _import_dialogs()
        app = _make_app()
        repo = MagicMock()
        blocker = self._busy_reason("mounted", "pool1/data", "mounted")
        with (
            patch.object(pmd, "_collect_export_blockers", side_effect=[[blocker], [blocker]]),
            patch.object(
                pmd, "_unmount_pool_filesystems", return_value=(False, "umount: target is busy")
            ),
            patch.object(pmd, "_show_export_blockers_dialog") as blockers_dialog,
            capture_logs() as logs,
        ):
            self.assertFalse(pmd._prepare_pool_export(app, repo, "pool1"))
        blockers_dialog.assert_called_once_with(
            app, "pool1", [blocker], error="umount: target is busy"
        )
        self.assertTrue(any("could not unmount" in line for line in logs), logs)

    def test_hard_blockers_surviving_sweep_refuse(self):
        """Busy processes, iSCSI LUNs, and shares survive the unmount sweep;
        the remaining blockers refuse the export."""
        pmd = _import_dialogs()
        app = _make_app()
        repo = MagicMock()
        hard = self._busy_reason("busy_processes", "pool1/data", "Open processes: smbd")
        with (
            patch.object(pmd, "_collect_export_blockers", side_effect=[[hard], [hard]]),
            patch.object(pmd, "_unmount_pool_filesystems", return_value=(True, "")),
            patch.object(pmd, "_show_export_blockers_dialog") as blockers_dialog,
            capture_logs() as logs,
        ):
            self.assertFalse(pmd._prepare_pool_export(app, repo, "pool1"))
        blockers_dialog.assert_called_once()
        self.assertTrue(any("export blocker" in line for line in logs), logs)


class TestCutoverIscsiRepair(unittest.TestCase):
    """repair-iscsi-luns chaining after a successful cutover."""

    REPAIR_BIN = "/usr/local/lib/zfsutilities/current/bin/repair-iscsi-luns"

    def _run_cutover(self, managed, final_rc=0, two_node_hint=True, cutover_rc=0):
        """Drive a migration through cutover completion; return (pmd, app, logs, offer)."""
        pmd = _import_dialogs()
        app = _make_app()
        request = _request(pmd)
        _mock_zlm, stack = _drive_handler(pmd, app, request)
        with stack:
            # The cutover-completion hint is only logged in two-node configs.
            pmd.node_config.is_two_node.return_value = two_node_hint
            app.dataset_runner.finish(rc=0)  # copy phase
            app.dataset_runner.finish(rc=0)  # catch-up phase
            with (
                patch.object(pmd, "is_iscsi_managed_pool", return_value=managed),
                patch.object(pmd, "resolve_local_bin", return_value=self.REPAIR_BIN),
                patch.object(pmd, "offer_proxmox_enrollment") as proxmox_offer,
                capture_logs() as logs,
            ):
                app.dataset_runner.finish(rc=cutover_rc)  # destructive phase → chaining decision
                if cutover_rc == 0 and managed:
                    app.dataset_runner.finish(rc=final_rc)  # chained repair phase
        return pmd, app, logs, proxmox_offer

    def test_managed_pool_chains_repair_step(self):
        _pmd, app, _logs, _offer = self._run_cutover(managed=True)
        self.assertEqual(len(app.dataset_runner.steps), 1)
        self.assertEqual(app.dataset_runner.operation_detail, "Migrate Pool: pool1")
        step = app.dataset_runner.steps[0]
        golden.check(self, step.command)
        self.assertEqual(step.description, "Re-register migrated pool iSCSI LUNs")
        self.assertFalse(step.is_rsync)
        self.assertFalse(step.fatal)

    def test_managed_pool_offers_proxmox_enrollment_after_repair(self):
        _pmd, app, _logs, offer = self._run_cutover(managed=True)
        offer.assert_called_once_with(app, "pool1")

    def test_unmanaged_pool_skips_repair_and_logs_hint(self):
        _pmd, app, logs, _offer = self._run_cutover(managed=False)
        # The destructive step list (4 steps) was not replaced by a repair step.
        self.assertEqual(len(app.dataset_runner.steps), 4)
        self.assertTrue(any("not enrolled in two-node iSCSI" in line for line in logs), logs)
        self.assertTrue(any("setup-iscsi-targets" in line for line in logs), logs)

    def test_unmanaged_pool_still_offers_proxmox_enrollment(self):
        _pmd, app, _logs, offer = self._run_cutover(managed=False)
        offer.assert_called_once_with(app, "pool1")

    def test_unmanaged_pool_single_node_finishes_silently(self):
        _pmd, app, logs, _offer = self._run_cutover(managed=False, two_node_hint=False)
        self.assertEqual(len(app.dataset_runner.steps), 4)
        self.assertFalse(any("not enrolled in two-node iSCSI" in line for line in logs), logs)
        self.assertFalse(any("setup-iscsi-targets" in line for line in logs), logs)

    def test_single_node_unmanaged_pool_still_offers_proxmox_enrollment(self):
        _pmd, app, _logs, offer = self._run_cutover(managed=False, two_node_hint=False)
        offer.assert_called_once_with(app, "pool1")

    def test_repair_failure_still_offers_proxmox_enrollment(self):
        _pmd, _app, logs, offer = self._run_cutover(managed=True, final_rc=4)
        self.assertTrue(any("WARN" in line and "failed (rc=4)" in line for line in logs), logs)
        offer.assert_called_once()

    def test_failed_cutover_skips_proxmox_enrollment(self):
        _pmd, _app, _logs, offer = self._run_cutover(managed=True, cutover_rc=2)
        offer.assert_not_called()


class TestIsolatedMkstempFactory(unittest.TestCase):
    """The holds redirect is scoped: zlm's .lock- staging never redirects."""

    def test_only_migrate_holds_prefix_is_redirected(self):
        with tempfile.TemporaryDirectory() as inside:
            with tempfile.TemporaryDirectory() as outside:
                created = []
                mkstemp = _isolated_mkstemp_factory(inside, created)

                _fd, holds_path = mkstemp(prefix="migrate-holds-pool1-", suffix=".tsv")
                os.close(_fd)
                _fd, lock_path = mkstemp(prefix=".lock-something", dir=outside)
                os.close(_fd)

                # The holds TSV landed in the redirected dir and was recorded;
                # the lock staging kept its own dir and stays unrecorded.
                self.assertEqual(os.path.dirname(holds_path), inside)
                self.assertEqual(created, [holds_path])
                self.assertEqual(os.path.dirname(lock_path), outside)


class TestDatasetScopeEntry(unittest.TestCase):
    """The Migrate handler's Datasets-scope entry: preselection and recovery."""

    def _finding(self):
        import dataset_migrate as dm

        return dm.InterruptedMigration(
            dataset="pool1/data",
            route=dm.ROUTE_IN_PLACE,
            old_policy=dm.OLD_DISCARD,
            phase="staged",
            holding_pool="",
            copy_name="pool1/data-migrating",
            kept_name="pool1/data-replaced",
            source_exists=True,
            snap_bare="migrate-1",
        )

    def _open(self, app, dialog_result, findings=(), recovery=None, **handler_kwargs):
        """Run on_migrate with its dialogs scripted; return the module and patches."""
        pmd = _import_dialogs()
        nc = MagicMock()
        nc.is_two_node.return_value = False
        stack = contextlib.ExitStack()
        patches = {
            "find": stack.enter_context(
                patch.object(pmd, "find_interrupted_migrations", return_value=list(findings))
            ),
            "recovery": stack.enter_context(
                patch.object(pmd, "show_recovery_dialog", return_value=recovery)
            ),
            "recover": stack.enter_context(patch.object(pmd, "run_recovery")),
            "show": stack.enter_context(
                patch.object(pmd, "show_migrate_dialog", return_value=dialog_result)
            ),
            "info": stack.enter_context(patch.object(pmd, "_show_info_dialog")),
        }
        stack.enter_context(patch.object(pmd, "node_config", nc))
        stack.enter_context(patch.object(pmd, "zlm", MagicMock()))
        stack.enter_context(capture_logs())
        with stack:
            pmd.on_migrate(app, **handler_kwargs)
        return pmd, SimpleNamespace(**patches)

    def test_selection_opens_the_datasets_scope(self):
        pmd, seen = self._open(_make_app(), None, preselected_datasets=["pool1/data"])
        state = seen.show.call_args.args[1]
        self.assertEqual(state.scope, pmd.SCOPE_DATASETS)
        self.assertEqual(state.pool_name, "pool1")
        self.assertEqual(state.selected_datasets, ["pool1/data"])
        self.assertEqual(state.dataset_facts, {})  # read lazily by the scope
        self.assertEqual(state.pending_migrations, set())

    def test_selection_never_reads_the_disks_page_selector(self):
        # The Disks-page selector may name the root pool or an empty one:
        # the Datasets page's pick is the user's, so nothing may veto it.
        app = _make_app(pools=("pool1", "pool2"), root_pool="pool2")
        app._disks_pool_selector.get_active_text.return_value = "pool2"
        pmd, seen = self._open(app, None, preselected_datasets=["pool1/data"])
        seen.info.assert_not_called()
        app._disks_pool_selector.get_active_text.assert_not_called()
        state = seen.show.call_args.args[1]
        self.assertEqual(
            (state.scope, state.pool_name, state.selected_datasets),
            (pmd.SCOPE_DATASETS, "pool1", ["pool1/data"]),
        )

    def test_pool_scope_still_refuses_a_selector_on_the_root_pool(self):
        app = _make_app(pools=("pool1", "pool2"), root_pool="pool2")
        app._disks_pool_selector.get_active_text.return_value = "pool2"
        _pmd, seen = self._open(app, None)
        seen.show.assert_not_called()
        self.assertIn("Pool cannot be migrated", seen.info.call_args.args[1])
        self.assertIn("hosts the root filesystem", seen.info.call_args.args[2])

    def test_without_a_selection_it_is_the_pool_scope(self):
        pmd, seen = self._open(_make_app(), None)
        state = seen.show.call_args.args[1]
        self.assertEqual(state.scope, pmd.SCOPE_POOL)
        self.assertEqual(state.selected_datasets, [])

    def test_selection_on_a_pool_that_cannot_be_migrated(self):
        _pmd, seen = self._open(_make_app(), None, preselected_datasets=["elsewhere/data"])
        seen.show.assert_not_called()

    def test_interrupted_migration_is_offered_recovery_first(self):
        finding = self._finding()
        app = _make_app()
        _pmd, seen = self._open(app, MagicMock(), findings=[finding], recovery=("finish", False))
        seen.recovery.assert_called_once()
        self.assertEqual(seen.recovery.call_args.args[1], finding)
        seen.recover.assert_called_once()
        self.assertEqual(seen.recover.call_args.args[1:], (finding, "finish", False))
        seen.show.assert_not_called()
        self.assertFalse(app.dataset_runner.running)

    def test_deferred_recovery_holds_the_dataset_back(self):
        finding = self._finding()
        _pmd, seen = self._open(_make_app(), None, findings=[finding], recovery=None)
        state = seen.show.call_args.args[1]
        self.assertEqual(state.pending_migrations, {"pool1/data"})
        seen.recover.assert_not_called()

    def test_a_dataset_request_runs_the_dataset_migration(self):
        import dataset_migrate as dm

        request = dm.DatasetMigrationRequest(
            pool="pool1",
            entries=(),
            route=dm.ROUTE_IN_PLACE,
            holding_pool="",
            old_policy=dm.OLD_DISCARD,
            profile_name=dm.MATCH_ORIGIN_DATASET,
            profile=None,
            snap_bare="migrate-1",
        )
        app = _make_app()
        pmd = _import_dialogs()
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with (
            patch.object(pmd, "node_config", nc),
            patch.object(pmd, "zlm", MagicMock()),
            patch.object(pmd, "show_migrate_dialog", return_value=request),
            patch.object(pmd, "on_dataset_migrate") as run,
        ):
            pmd.on_migrate(app)
        run.assert_called_once_with(app, request)
        self.assertFalse(app.dataset_runner.running)  # the pool flow never started

    def test_scope_toggle_handler(self):
        pmd = _import_dialogs()
        state = pmd._MigrateState(
            pools=[],
            holding_pools=[],
            pool_name="",
            mode=pmd.MIGRATE_NEW_DISKS,
            datasets_by_pool={},
            pool_alloc={},
            pool_free={},
            eligibility=[],
            disks=[],
            topologies={},
            existing_names=set(),
            snap_name="@migrate-x",
        )
        changes = []
        radio = MagicMock()
        radio.get_active.return_value = True
        pmd._on_scope_toggled(radio, pmd.SCOPE_DATASETS, state, lambda: changes.append(1))
        self.assertEqual(state.scope, pmd.SCOPE_DATASETS)
        radio.get_active.return_value = False  # the other radio's deactivation
        pmd._on_scope_toggled(radio, pmd.SCOPE_POOL, state, lambda: changes.append(1))
        self.assertEqual(state.scope, pmd.SCOPE_DATASETS)
        self.assertEqual(len(changes), 1)


if __name__ == "__main__":
    unittest.main()
