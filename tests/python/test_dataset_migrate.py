"""Tests for dataset_migrate — the Migrate dialog's Datasets-scope logic."""

import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from dataset_migrate import (
    METHOD_AUTO,
    METHOD_PROPERTIES,
    METHOD_REWRITE,
    OLD_DISCARD,
    OLD_KEEP,
    RECOVERY_DISCARD,
    RECOVERY_FINISH,
    RECOVERY_ROLLBACK,
    ROUTE_HOLDING,
    ROUTE_IN_PLACE,
    DatasetFacts,
    blocksize_bytes,
    copy_names,
    dataset_holding_namespace,
    dataset_migrate_state_path,
    decide_method,
    find_interrupted_migrations,
    is_transient_copy_name,
    kept_name,
    plan_dataset_migrations,
    read_migrate_state,
    recovery_action,
    replacement_name,
    replica_name,
    staging_name,
    target_blocksize,
)
from test_support import normalize_repo_root
from zfs_repository import build_dataset_migrate_command

_NOTHING_TO_CHANGE = (
    "Nothing to change on the ticked datasets: pick a dataset profile, or choose "
    "Rewrite data to repack the data at its current block size"
)

TB = 10**12
GB = 10**9
SRC = "tank/proxmox/vm-100-disk-0"
FS = "tank/data/fs"
CHILD = "tank/data/fs/child"


def _volume(name=SRC, blocksize="16K", used=10 * GB, children=()):
    return DatasetFacts(
        name,
        "volume",
        blocksize,
        used,
        {"compression": "lz4", "atime": "-"},
        bool(children),
        children,
    )


def _filesystem(name=FS, blocksize="128K", used=GB, children=()):
    return DatasetFacts(
        name,
        "filesystem",
        blocksize,
        used,
        {"compression": "lz4", "recordsize": blocksize},
        bool(children),
        children,
    )


def _big_profile():
    """A volume profile: 64K blocks, zstd."""
    return {
        "description": "big",
        "applies_to": ["volume"],
        "properties": {"volblocksize": "64K", "compression": "zstd"},
    }


def _plan(facts, selected, **overrides):
    kwargs = {
        "pool": "tank",
        "candidates": facts,
        "selected": selected,
        "profile_name": "big",
        "profile": _big_profile(),
        "method": METHOD_AUTO,
        "route": ROUTE_IN_PLACE,
        "old_policy": OLD_DISCARD,
        "pool_free": {"tank": 40 * TB},
        "holding_pool": "",
        "root_pool": "",
    }
    kwargs.update(overrides)
    return plan_dataset_migrations(**kwargs)


class TestNames(unittest.TestCase):
    def test_in_place_names(self):
        self.assertEqual(replacement_name(SRC), SRC + "-migrating")
        self.assertEqual(kept_name(SRC), SRC + "-replaced")
        self.assertEqual(copy_names(SRC, ROUTE_IN_PLACE), (SRC + "-migrating", SRC + "-replaced"))

    def test_holding_names(self):
        self.assertEqual(dataset_holding_namespace("tank"), "migrate_tank_datasets")
        self.assertEqual(
            staging_name("hold", SRC), "hold/migrate_tank_datasets/proxmox/vm-100-disk-0-migrating"
        )
        self.assertEqual(
            replica_name("hold", SRC), "hold/migrate_tank_datasets/proxmox/vm-100-disk-0-replaced"
        )
        self.assertEqual(
            copy_names(SRC, ROUTE_HOLDING, "hold"),
            (staging_name("hold", SRC), replica_name("hold", SRC)),
        )

    def test_state_path(self):
        path = dataset_migrate_state_path(SRC, "/state")
        self.assertEqual(path, "/state/tank%2Fproxmox%2Fvm-100-disk-0.state")
        # The default directory is the engine's under the FHS state directory.
        self.assertTrue(
            dataset_migrate_state_path(SRC).endswith(
                os.path.join("migrate-dataset", "tank%2Fproxmox%2Fvm-100-disk-0.state")
            )
        )

    def test_transient_copy_names(self):
        self.assertTrue(is_transient_copy_name(SRC + "-migrating"))
        self.assertFalse(is_transient_copy_name(SRC + "-replaced"))
        self.assertFalse(is_transient_copy_name(SRC))


class TestBlocksizes(unittest.TestCase):
    def test_blocksize_bytes(self):
        self.assertEqual(blocksize_bytes("64K"), 65536)
        self.assertEqual(blocksize_bytes("12.0K"), 12288)
        self.assertEqual(blocksize_bytes("1M"), 1048576)
        self.assertEqual(blocksize_bytes("512"), 512)
        self.assertIsNone(blocksize_bytes("-"))
        self.assertIsNone(blocksize_bytes(None))

    def test_target_blocksize_follows_the_profile_for_its_kind(self):
        self.assertEqual(target_blocksize("volume", "16K", _big_profile()), "64K")
        # A profile that does not apply to the kind changes nothing.
        self.assertEqual(target_blocksize("filesystem", "128K", _big_profile()), "128K")
        self.assertEqual(target_blocksize("volume", "16K", None), "16K")

    def test_decide_method(self):
        self.assertEqual(
            decide_method("volume", "16K", _big_profile(), METHOD_AUTO), METHOD_REWRITE
        )
        self.assertEqual(
            decide_method("volume", "64K", _big_profile(), METHOD_AUTO), METHOD_PROPERTIES
        )
        self.assertEqual(
            decide_method("filesystem", "128K", _big_profile(), METHOD_AUTO), METHOD_PROPERTIES
        )
        self.assertEqual(decide_method("volume", "16K", None, METHOD_AUTO), METHOD_PROPERTIES)
        self.assertEqual(decide_method("volume", "16K", None, METHOD_REWRITE), METHOD_REWRITE)
        self.assertEqual(
            decide_method("volume", "16K", _big_profile(), METHOD_PROPERTIES), METHOD_PROPERTIES
        )
        # zfs renders the same size differently on some releases.
        self.assertEqual(
            decide_method("volume", "65536", _big_profile(), METHOD_AUTO), METHOD_PROPERTIES
        )


class TestPlan(unittest.TestCase):
    def test_nothing_selected(self):
        plan = _plan([_volume()], [])
        self.assertEqual(plan.entries, ())
        self.assertIn("Select at least one dataset to migrate.", plan.problems)

    def test_selection_gone_from_the_pool(self):
        plan = _plan([_volume()], [SRC, "tank/gone"])
        self.assertTrue(any("No longer found on tank: tank/gone" in p for p in plan.problems))

    def test_children_block_the_dataset(self):
        plan = _plan([_filesystem(children=(CHILD,))], [FS])
        self.assertEqual(plan.entries, ())
        self.assertIn(
            f"{FS} has child datasets ({CHILD}) — migrate them first, deepest first",
            plan.problems,
        )

    def test_automatic_rewrites_a_changed_block_size(self):
        plan = _plan([_volume()], [SRC])
        entry = plan.entries[0]
        self.assertEqual(entry.method, METHOD_REWRITE)
        self.assertEqual((entry.source_blocksize, entry.target_blocksize), ("16K", "64K"))
        self.assertEqual(entry.property_sets, (("compression", "zstd"),))
        self.assertEqual(entry.copy_name, SRC + "-migrating")
        self.assertEqual(entry.kept_copy_name, SRC + "-replaced")
        self.assertEqual(plan.problems, ())
        self.assertIn(f"Rewrite {SRC} (volume): volblocksize 16K → 64K", plan.lines)
        self.assertIn(f"Swap the verified copy in under {SRC}", plan.lines)
        self.assertTrue(any("must stay out of use" in w for w in plan.warnings))
        self.assertTrue(any("next backup is a full copy" in w for w in plan.warnings))

    def test_unchanged_block_size_only_sets_properties(self):
        plan = _plan([_volume(blocksize="64K")], [SRC])
        entry = plan.entries[0]
        self.assertEqual(entry.method, METHOD_PROPERTIES)
        self.assertEqual(entry.property_sets, (("compression", "zstd"),))
        self.assertTrue(any("properties only" in line for line in plan.lines))
        self.assertEqual(plan.warnings, ())

    def test_profile_that_does_not_apply_is_skipped(self):
        plan = _plan([_filesystem()], [FS])
        self.assertEqual(plan.entries[0].method, METHOD_PROPERTIES)
        self.assertEqual(plan.entries[0].property_sets, ())
        self.assertIn(f"{FS}: skipped — big does not apply to filesystems", plan.lines)

    def test_forced_rewrite_repacks_at_the_same_block_size(self):
        plan = _plan(
            [_volume()],
            [SRC],
            profile=None,
            profile_name="Match origin dataset",
            method=METHOD_REWRITE,
        )
        entry = plan.entries[0]
        self.assertEqual(entry.method, METHOD_REWRITE)
        self.assertEqual(entry.target_blocksize, "16K")
        self.assertIn(f"Rewrite {SRC} (volume): same volblocksize 16K (repack)", plan.lines)

    def test_match_origin_with_automatic_has_nothing_to_do(self):
        plan = _plan([_volume()], [SRC], profile=None, profile_name="Match origin dataset")
        self.assertEqual(plan.problems, (_NOTHING_TO_CHANGE,))

    def test_properties_only_with_nothing_to_set_is_refused(self):
        # A run that would neither rewrite nor set anything is not offered.
        plan = _plan(
            [_volume()],
            [SRC],
            profile=None,
            profile_name="Match origin dataset",
            method=METHOD_PROPERTIES,
        )
        self.assertEqual(plan.problems, (_NOTHING_TO_CHANGE,))

    def test_holding_space_needs_the_largest_copy_not_their_sum(self):
        # Copies are built one at a time and discarded after the swap, so two
        # 10 GiB datasets fit a holding pool with 11 GiB free.
        other = _volume("pool1/proxmox/vm-101-disk-0")
        free = {"tank": 0, "hold": 11 * GB}
        plan = _plan(
            [_volume(), other], [SRC], route=ROUTE_HOLDING, holding_pool="hold", pool_free=free
        )
        self.assertEqual(plan.problems, ())
        plan = _plan(
            [_volume(), other],
            [SRC],
            route=ROUTE_HOLDING,
            holding_pool="hold",
            old_policy=OLD_KEEP,
            pool_free=free,
        )
        self.assertTrue(any("copies and replicas" in p for p in plan.problems))

    def test_keep_names_the_kept_copy(self):
        plan = _plan([_volume()], [SRC], old_policy=OLD_KEEP)
        self.assertIn(
            f"Keep the pre-migrate copy as {SRC}-replaced (its snapshots stay with it)", plan.lines
        )
        self.assertTrue(any("survive only on the kept copy" in w for w in plan.warnings))

    def test_holding_route_names_the_staging_copy(self):
        plan = _plan([_volume()], [SRC], route=ROUTE_HOLDING, holding_pool="hold")
        entry = plan.entries[0]
        self.assertEqual(entry.holding_pool, "hold")
        self.assertEqual(entry.copy_name, staging_name("hold", SRC))
        self.assertIn(
            f"Build and verify {staging_name('hold', SRC)} "
            "(copy built on holding pool hold) before anything is swapped",
            plan.lines,
        )

    # -- space -------------------------------------------------------------

    def test_in_place_discard_needs_room_for_the_largest_copy(self):
        facts = [_volume(used=10 * GB), _volume("tank/b", "16K", 50 * GB)]
        # 55G (the largest, with headroom) fits; 66G (the sum) would not.
        plan = _plan(facts, [SRC, "tank/b"], pool_free={"tank": 60 * GB})
        self.assertEqual(plan.problems, ())
        plan = _plan(facts, [SRC, "tank/b"], pool_free={"tank": 54 * GB})
        self.assertTrue(any("largest copy" in p and "tank" in p for p in plan.problems))

    def test_in_place_keep_needs_room_for_every_copy(self):
        facts = [_volume(used=10 * GB), _volume("tank/b", "16K", 50 * GB)]
        plan = _plan(facts, [SRC, "tank/b"], old_policy=OLD_KEEP, pool_free={"tank": 60 * GB})
        self.assertTrue(
            any("Not enough free space on tank for the copies" in p for p in plan.problems)
        )

    def test_holding_route_space_and_pool_rules(self):
        plan = _plan(
            [_volume()],
            [SRC],
            route=ROUTE_HOLDING,
            holding_pool="hold",
            pool_free={"tank": 0, "hold": 11 * GB},
        )
        self.assertEqual(plan.problems, ())
        # A kept copy means a replica beside the staging copy.
        plan = _plan(
            [_volume()],
            [SRC],
            route=ROUTE_HOLDING,
            holding_pool="hold",
            old_policy=OLD_KEEP,
            pool_free={"tank": 0, "hold": 11 * GB},
        )
        self.assertTrue(any("copies and replicas" in p for p in plan.problems))
        plan = _plan([_volume()], [SRC], route=ROUTE_HOLDING, holding_pool="tank")
        self.assertIn("The holding pool must differ from the source pool.", plan.problems)
        plan = _plan(
            [_volume()], [SRC], route=ROUTE_HOLDING, holding_pool="rpool", root_pool="rpool"
        )
        self.assertIn(
            "The pool hosting the root filesystem cannot be a holding pool.", plan.problems
        )
        plan = _plan([_volume()], [SRC], route=ROUTE_HOLDING, holding_pool="")
        self.assertIn("Choose a holding pool for the copies.", plan.problems)

    def test_unknown_free_space_blocks_nothing(self):
        plan = _plan([_volume()], [SRC], pool_free={})
        self.assertEqual(plan.problems, ())


class TestInterrupted(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="dataset-migrate-state-")
        self.addCleanup(self._tmp.cleanup)
        self.state_dir = self._tmp.name

    def _write_state(self, dataset, **values):
        path = dataset_migrate_state_path(dataset, self.state_dir)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("".join(f"{key}={value}\n" for key, value in values.items()))
        return path

    def test_read_migrate_state(self):
        path = self._write_state(SRC, phase="staged", holding="", snapname="migrate-1")
        self.assertEqual(
            read_migrate_state(path), {"phase": "staged", "holding": "", "snapname": "migrate-1"}
        )
        self.assertEqual(read_migrate_state(path + ".absent"), {})

    def test_state_file_reports_the_migration(self):
        self._write_state(SRC, phase="source_removed", policy="keep", snapname="migrate-1")
        found = find_interrupted_migrations(
            "tank", [SRC], {SRC}, ["tank", "hold"], state_dir=self.state_dir
        )
        self.assertEqual(len(found), 1)
        finding = found[0]
        self.assertEqual(finding.route, ROUTE_IN_PLACE)
        self.assertEqual(finding.old_policy, OLD_KEEP)
        self.assertEqual(finding.phase, "source_removed")
        self.assertTrue(finding.can_finish)
        self.assertFalse(finding.can_rollback)  # the kept copy is not there
        self.assertEqual(finding.recovery_snap_bare("fallback"), "migrate-1")
        self.assertIn("the original was removed", finding.describe())

    def _find(self, *existing):
        names = {SRC, *existing}
        return find_interrupted_migrations(
            "tank", [SRC], names, ["tank"], state_dir=self.state_dir
        )[0]

    def test_finish_needs_a_verified_copy_and_each_phase_is_described(self):
        texts = {
            "building": (
                False,
                "a copy was still being built beside the original and is not verified",
            ),
            "staged": (True, "a verified copy is built beside the original"),
            "tearing_down": (True, "the swap had started"),
            "source_removed": (True, "the original was removed; the copy has not been swapped in"),
            "swapped": (True, "the copy was swapped in, but its finishing steps did not complete"),
        }
        for phase, (finishable, text) in texts.items():
            with self.subTest(phase=phase):
                self._write_state(SRC, phase=phase)
                finding = self._find()
                self.assertEqual(
                    (finding.can_finish, finding.describe()), (finishable, f"{SRC}: {text}")
                )
        os.remove(dataset_migrate_state_path(SRC, self.state_dir))
        # No state file: the copy cannot be verified, so only a discard.
        self.assertEqual(
            self._find(replacement_name(SRC)).describe(),
            f"{SRC}: a copy is built beside the original; with no state file it cannot be verified",
        )
        self.assertFalse(self._find(replacement_name(SRC)).can_finish)
        # The holding route names its place.
        self._write_state(SRC, phase="building", holding="hold")
        finding = self._find(staging_name("hold", SRC))
        self.assertEqual(
            finding.describe(),
            f"{SRC}: a copy was still being built on holding pool hold and is not verified",
        )

    def test_copy_without_state_can_only_be_discarded(self):
        found = find_interrupted_migrations(
            "tank",
            [SRC],
            {SRC, replacement_name(SRC), kept_name(SRC)},
            ["tank", "hold"],
            state_dir=self.state_dir,
        )
        finding = found[0]
        self.assertFalse(finding.can_finish)
        self.assertTrue(finding.kept_exists)
        self.assertTrue(finding.can_rollback)
        self.assertEqual(finding.old_policy, OLD_KEEP)
        self.assertEqual(finding.recovery_snap_bare("fallback"), "fallback")

    def test_staging_copy_on_another_pool(self):
        existing = {SRC, staging_name("hold", SRC)}
        found = find_interrupted_migrations(
            "tank", [SRC], existing, ["tank", "hold"], state_dir=self.state_dir
        )
        self.assertEqual(found[0].route, ROUTE_HOLDING)
        self.assertEqual(found[0].holding_pool, "hold")

    def test_holding_state_file(self):
        self._write_state(
            SRC, phase="staged", holding="hold", policy="discard", snapname="migrate-2"
        )
        found = find_interrupted_migrations(
            "tank", [SRC], {SRC}, ["tank"], state_dir=self.state_dir
        )
        self.assertEqual(found[0].route, ROUTE_HOLDING)
        self.assertEqual(found[0].copy_name, staging_name("hold", SRC))
        self.assertEqual(found[0].old_policy, OLD_DISCARD)

    def test_finished_migration_is_not_reported(self):
        # A kept copy alone is a normal dataset; the transient copy name is
        # the caller's to leave out of the dataset list.
        found = find_interrupted_migrations(
            "tank",
            [SRC],
            {SRC, kept_name(SRC), replacement_name(SRC)},
            ["tank"],
            state_dir=self.state_dir,
        )
        # The replacement copy is still there: that one is interrupted.
        self.assertEqual(len(found), 1)
        found = find_interrupted_migrations(
            "tank", [SRC], {SRC, kept_name(SRC)}, ["tank"], state_dir=self.state_dir
        )
        self.assertEqual(found, [])

    def test_recovery_action(self):
        finding = find_interrupted_migrations(
            "tank",
            [SRC],
            {SRC, replacement_name(SRC), kept_name(SRC)},
            ["tank"],
            state_dir=self.state_dir,
        )[0]
        self.assertEqual(recovery_action(finding, RECOVERY_FINISH), "swap")
        self.assertEqual(recovery_action(finding, RECOVERY_DISCARD), "discard")
        self.assertEqual(recovery_action(finding, RECOVERY_ROLLBACK), "rollback")
        finding = find_interrupted_migrations(
            "tank",
            [SRC],
            {SRC, staging_name("hold", SRC)},
            ["tank", "hold"],
            state_dir=self.state_dir,
        )[0]
        self.assertEqual(recovery_action(finding, RECOVERY_FINISH), "rebuild")


class TestEngineCommand(unittest.TestCase):
    def _cmd(self, **overrides):
        kwargs = {
            "action": "build",
            "sourcefs": SRC,
            "destfs": SRC + "-migrating",
            "snap_name": "migrate-1",
            "keptfs": SRC + "-replaced",
            "blocksize": "64K",
            "old_policy": OLD_KEEP,
            "property_sets": (("compression", "zstd"),),
            "rate_limit": "100m",
        }
        kwargs.update(overrides)
        return build_dataset_migrate_command(**kwargs)

    def _script(self, **overrides):
        return normalize_repo_root(self._cmd(**overrides)[2])

    def test_build_step(self):
        script = self._script()
        self.assertIn("source ", script)
        self.assertTrue(script.endswith("; zfs_migrate_dataset"))
        for assignment in (
            "sourcefs=tank/proxmox/vm-100-disk-0",
            "destfs=tank/proxmox/vm-100-disk-0-migrating",
            "snapname=migrate-1",
            "migrate_action=build",
            "old_policy=keep",
            "discard_kept=N",
            "keptfs=tank/proxmox/vm-100-disk-0-replaced",
            "blocksize=64K",
            "profile_props=compression=zstd",
            "transfer_rate_limit=100m",
        ):
            self.assertIn(assignment + ";", script)
        self.assertNotIn("holding_pool=", script)

    def test_holding_rebuild_step(self):
        script = self._script(
            action="rebuild",
            destfs=staging_name("hold", SRC),
            keptfs=replica_name("hold", SRC),
            blocksize="",
            holding_pool="hold",
            property_sets=(),
        )
        self.assertIn("migrate_action=rebuild;", script)
        self.assertIn("holding_pool=hold;", script)
        self.assertNotIn("blocksize=", script)
        self.assertNotIn("profile_props=", script)

    def test_refusals(self):
        with self.assertRaises(ValueError):
            self._cmd(action="frobnicate")
        with self.assertRaises(ValueError):
            self._cmd(blocksize="")
        with self.assertRaises(ValueError):
            self._cmd(old_policy="maybe")
        with self.assertRaises(ValueError):
            self._cmd(rate_limit="fast")
        with self.assertRaises(ValueError):
            self._cmd(property_sets=(("compression", "a b"),))
        with self.assertRaises(ValueError):
            self._cmd(snap_name="a@b")

    def test_property_values_are_shell_quoted(self):
        # A semicolon cannot break out of the assignment.
        script = self._cmd(property_sets=(("compression", "zstd;rm"),))[2]
        self.assertIn("'compression=zstd;rm'", script)


if __name__ == "__main__":
    unittest.main()
