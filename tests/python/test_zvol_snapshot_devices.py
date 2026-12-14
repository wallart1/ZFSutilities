"""Tests for zvol_snapshot_devices.py — temporary exposure of a volume's snapshot devices."""

import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import zvol_snapshot_devices as zsd
from test_support import capture_logs

_VOL = "tank/vm-100-disk-0"
_SNAP_DEV = f"/dev/zvol/{_VOL}@snap1"
_SNAP2_DEV = f"/dev/zvol/{_VOL}@snap2"
_DEFAULT = {"value": "hidden", "source": "default"}
# Every snapshot device a test attaches, and the device id it carries. The
# loop listing answers with these ids, never with names: for a backing file
# attached through a /dev/zvol path, util-linux 2.40 and later lists the
# resolved /dev/zd device (measured on a live host by the j31 journey).
_DEVICE_IDS = {
    _SNAP_DEV: 230 * 256 + 16,
    _SNAP2_DEV: 230 * 256 + 17,
    "/dev/zvol/tank/a@s1": 230 * 256 + 20,
}


def _repo(value="hidden", source="default", attached=()):
    """A repository whose volume's snapdev is (value, source) and loops are *attached*."""
    repo = MagicMock()
    repo.get_property_source.return_value = (value, source)
    repo.loop_attached_backing_ids.return_value = {_DEVICE_IDS[dev] for dev in attached}
    repo.list_snapshots.return_value = [
        SimpleNamespace(name=dev.removeprefix("/dev/zvol/")) for dev in attached
    ]
    repo.set_property.return_value = True
    repo.inherit_property.return_value = True
    return repo


class _StateFileCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="zsd-test-")
        self.addCleanup(self._tmp.cleanup)
        self.state_path = os.path.join(self._tmp.name, "state", "snapshot_device_exposures.json")
        patcher = patch.object(zsd, "block_device_id", side_effect=_DEVICE_IDS.get)
        patcher.start()
        self.addCleanup(patcher.stop)


class TestRecordFile(_StateFileCase):
    def test_a_missing_file_is_an_empty_record(self):
        self.assertEqual(zsd.load_exposures(self.state_path), {})

    def test_round_trip(self):
        record = {"tank/a": {"value": "hidden", "source": "local"}}
        self.assertTrue(zsd.save_exposures(record, self.state_path))
        self.assertEqual(zsd.load_exposures(self.state_path), record)
        # Written whole and renamed: no temporary file is left behind.
        self.assertEqual(
            os.listdir(os.path.dirname(self.state_path)), ["snapshot_device_exposures.json"]
        )

    def test_a_malformed_file_is_empty_with_a_warning_naming_it(self):
        os.makedirs(os.path.dirname(self.state_path))
        with open(self.state_path, "w") as handle:
            handle.write("{not json")
        with capture_logs() as logs:
            self.assertEqual(zsd.load_exposures(self.state_path), {})
        self.assertTrue(any(self.state_path in line for line in logs), logs)

    def test_entries_without_a_value_or_source_are_dropped(self):
        os.makedirs(os.path.dirname(self.state_path))
        with open(self.state_path, "w") as handle:
            handle.write(
                '{"volumes": {"tank/a": {"value": "hidden", "source": "default"},'
                ' "tank/b": {"value": 3}, "tank/c": "hidden"}}'
            )
        self.assertEqual(
            zsd.load_exposures(self.state_path),
            {"tank/a": {"value": "hidden", "source": "default"}},
        )

    def test_an_unwritable_file_is_reported_not_raised(self):
        blocker = os.path.join(self._tmp.name, "blocker")
        with open(blocker, "w") as handle:
            handle.write("a file where the directory should be")
        with capture_logs() as logs:
            self.assertFalse(
                zsd.save_exposures({"tank/a": _DEFAULT}, os.path.join(blocker, "s.json"))
            )
        self.assertTrue(any("Could not write the snapshot-device record" in line for line in logs))

    def test_failed_replace_cleans_up_temp_file(self):
        with (
            patch.object(zsd.os, "replace", side_effect=OSError("disk full")),
            capture_logs() as logs,
        ):
            self.assertFalse(zsd.save_exposures({"tank/a": _DEFAULT}, self.state_path))
        self.assertTrue(any("Could not write the snapshot-device record" in line for line in logs))
        self.assertEqual(os.listdir(os.path.dirname(self.state_path)), [])


class TestExpose(_StateFileCase):
    def test_records_the_previous_setting_before_changing_it(self):
        repo = _repo()
        seen = {}

        def _set(volume, prop, value):
            seen["record_at_set_time"] = zsd.load_exposures(self.state_path)
            return True

        repo.set_property.side_effect = _set

        with capture_logs() as logs:
            self.assertIsNone(zsd.expose_volume_snapshots(repo, _VOL, self.state_path))

        repo.set_property.assert_called_once_with(_VOL, "snapdev", "visible")
        self.assertEqual(seen["record_at_set_time"], {_VOL: _DEFAULT})
        # Captured lines carry a "file:line: " prefix, so match by substring.
        self.assertTrue(
            any(f"INFO: Exposed the snapshot devices of {_VOL}" in line for line in logs), logs
        )

    def test_a_local_setting_is_recorded_with_its_value(self):
        repo = _repo(value="hidden", source="local")

        zsd.expose_volume_snapshots(repo, _VOL, self.state_path)

        self.assertEqual(
            zsd.load_exposures(self.state_path), {_VOL: {"value": "hidden", "source": "local"}}
        )

    def test_an_inherited_setting_is_recorded_with_its_parent(self):
        repo = _repo(value="hidden", source="inherited from tank")

        zsd.expose_volume_snapshots(repo, _VOL, self.state_path)

        self.assertEqual(
            zsd.load_exposures(self.state_path),
            {_VOL: {"value": "hidden", "source": "inherited from tank"}},
        )

    def test_an_already_visible_volume_is_left_alone_and_not_recorded(self):
        repo = _repo(value="visible", source="local")

        self.assertIsNone(zsd.expose_volume_snapshots(repo, _VOL, self.state_path))

        repo.set_property.assert_not_called()
        self.assertFalse(os.path.exists(self.state_path))

    def test_a_refused_change_drops_the_record(self):
        repo = _repo()
        repo.set_property.return_value = False

        reason = zsd.expose_volume_snapshots(repo, _VOL, self.state_path)

        self.assertEqual(reason, f"could not expose the snapshot devices of {_VOL}")
        self.assertEqual(zsd.load_exposures(self.state_path), {})

    def test_an_unwritable_record_never_changes_the_property(self):
        repo = _repo()
        blocker = os.path.join(self._tmp.name, "blocker")
        with open(blocker, "w") as handle:
            handle.write("a file where the directory should be")

        reason = zsd.expose_volume_snapshots(repo, _VOL, os.path.join(blocker, "s.json"))

        self.assertEqual(reason, f"could not record the snapdev setting of {_VOL}")
        repo.set_property.assert_not_called()

    def test_an_unreadable_property_is_a_reason(self):
        repo = _repo()
        repo.get_property_source.side_effect = subprocess.CalledProcessError(1, "zfs get")

        reason = zsd.expose_volume_snapshots(repo, _VOL, self.state_path)

        self.assertTrue(reason.startswith(f"could not read snapdev on {_VOL}"))
        repo.set_property.assert_not_called()


class TestRelease(_StateFileCase):
    def test_an_unrecorded_volume_is_left_alone(self):
        repo = _repo(value="visible", source="local")

        self.assertIsNone(zsd.release_volume_snapshots(repo, _VOL, self.state_path))

        repo.inherit_property.assert_not_called()
        repo.set_property.assert_not_called()

    def test_an_inherited_setting_is_restored_by_inherit(self):
        repo = _repo(value="visible", source="local")
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        with capture_logs() as logs:
            self.assertIsNone(zsd.release_volume_snapshots(repo, _VOL, self.state_path))

        repo.inherit_property.assert_called_once_with(_VOL, "snapdev")
        repo.set_property.assert_not_called()
        self.assertEqual(zsd.load_exposures(self.state_path), {})
        self.assertTrue(
            any(f"INFO: Hid the snapshot devices of {_VOL}" in line for line in logs), logs
        )

    def test_a_local_setting_is_restored_by_value(self):
        repo = _repo(value="visible", source="local")
        zsd.save_exposures({_VOL: {"value": "hidden", "source": "local"}}, self.state_path)

        self.assertIsNone(zsd.release_volume_snapshots(repo, _VOL, self.state_path))

        repo.set_property.assert_called_once_with(_VOL, "snapdev", "hidden")
        repo.inherit_property.assert_not_called()

    def test_a_volume_with_a_snapshot_still_attached_keeps_its_exposure(self):
        repo = _repo(value="visible", source="local", attached={_SNAP_DEV})
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        self.assertIsNone(zsd.release_volume_snapshots(repo, _VOL, self.state_path))

        repo.inherit_property.assert_not_called()
        self.assertEqual(zsd.load_exposures(self.state_path), {_VOL: _DEFAULT})

    def test_any_attached_snapshot_of_the_volume_keeps_its_exposure(self):
        repo = _repo(value="visible", source="local", attached={_SNAP2_DEV})
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        self.assertIsNone(zsd.release_volume_snapshots(repo, _VOL, self.state_path))

        repo.inherit_property.assert_not_called()
        self.assertEqual(zsd.load_exposures(self.state_path), {_VOL: _DEFAULT})

    def test_an_unreadable_loop_listing_is_treated_as_still_attached(self):
        repo = _repo(value="visible", source="local")
        repo.loop_attached_backing_ids.return_value = None
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        zsd.release_volume_snapshots(repo, _VOL, self.state_path)

        repo.inherit_property.assert_not_called()
        self.assertEqual(zsd.load_exposures(self.state_path), {_VOL: _DEFAULT})

    def test_a_raising_loop_listing_is_treated_as_still_attached(self):
        repo = _repo(value="visible", source="local")
        repo.loop_attached_backing_ids.side_effect = subprocess.CalledProcessError(1, "losetup")
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        zsd.release_volume_snapshots(repo, _VOL, self.state_path)

        repo.inherit_property.assert_not_called()
        self.assertEqual(zsd.load_exposures(self.state_path), {_VOL: _DEFAULT})

    def test_an_unreadable_snapshot_list_is_treated_as_still_attached(self):
        repo = _repo(value="visible", source="local", attached={_SNAP_DEV})
        repo.list_snapshots.side_effect = subprocess.CalledProcessError(1, "zfs list")
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        zsd.release_volume_snapshots(repo, _VOL, self.state_path)

        repo.inherit_property.assert_not_called()
        self.assertEqual(zsd.load_exposures(self.state_path), {_VOL: _DEFAULT})

    def test_the_snapshot_list_is_not_read_when_nothing_is_attached(self):
        repo = _repo(value="visible", source="local")
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        self.assertIsNone(zsd.release_volume_snapshots(repo, _VOL, self.state_path))

        repo.list_snapshots.assert_not_called()

    def test_a_setting_already_restored_by_hand_only_drops_the_record(self):
        repo = _repo(value="hidden", source="default")
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        with capture_logs() as logs:
            self.assertIsNone(zsd.release_volume_snapshots(repo, _VOL, self.state_path))

        repo.inherit_property.assert_not_called()
        repo.set_property.assert_not_called()
        self.assertEqual(zsd.load_exposures(self.state_path), {})
        self.assertTrue(
            any(f"INFO: Released the snapshot-device record of {_VOL}" in line for line in logs),
            logs,
        )

    def test_a_volume_that_no_longer_exists_only_drops_its_record(self):
        # Even when another loop device is attached on the host (forcing
        # snapshot_devices_attached to call list_snapshots), a missing volume's
        # "does not exist" error must let release drop the stale record.
        repo = _repo(attached={"/dev/zvol/tank/a@s1"})
        list_err = subprocess.CalledProcessError(
            1, "zfs list", stderr=f"cannot open '{_VOL}': dataset does not exist"
        )
        repo.list_snapshots.side_effect = list_err
        error = subprocess.CalledProcessError(1, "zfs get", stderr="dataset does not exist")
        repo.get_property_source.side_effect = error
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        self.assertIsNone(zsd.release_volume_snapshots(repo, _VOL, self.state_path))

        repo.inherit_property.assert_not_called()
        self.assertEqual(zsd.load_exposures(self.state_path), {})

    def test_a_failed_restore_keeps_the_record_and_returns_the_reason(self):
        repo = _repo(value="visible", source="local")
        repo.inherit_property.return_value = False
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        reason = zsd.release_volume_snapshots(repo, _VOL, self.state_path)

        self.assertEqual(reason, f"could not restore snapdev on {_VOL}")
        self.assertEqual(zsd.load_exposures(self.state_path), {_VOL: _DEFAULT})

    def test_a_transient_read_failure_keeps_the_record(self):
        repo = _repo()
        repo.get_property_source.side_effect = subprocess.CalledProcessError(
            1, "zfs get", stderr="pool is busy"
        )
        zsd.save_exposures({_VOL: _DEFAULT}, self.state_path)

        reason = zsd.release_volume_snapshots(repo, _VOL, self.state_path)

        self.assertEqual(reason, f"could not read snapdev on {_VOL}")
        self.assertEqual(zsd.load_exposures(self.state_path), {_VOL: _DEFAULT})


class TestReconcile(_StateFileCase):
    def test_releases_every_recorded_volume_with_nothing_attached(self):
        repo = _repo(value="visible", source="local")
        zsd.save_exposures(
            {"tank/a": _DEFAULT, "tank/b": {"value": "hidden", "source": "local"}},
            self.state_path,
        )

        self.assertEqual(zsd.reconcile_volume_snapshots(repo, self.state_path), [])

        self.assertEqual(
            repo.inherit_property.call_args[0][0],
            "tank/a",
        )
        repo.set_property.assert_called_once_with("tank/b", "snapdev", "hidden")
        self.assertEqual(zsd.load_exposures(self.state_path), {})

    def test_returns_the_reasons_of_the_volumes_it_could_not_release(self):
        repo = _repo(value="visible", source="local", attached={"/dev/zvol/tank/a@s1"})
        repo.inherit_property.return_value = False
        zsd.save_exposures({"tank/a": _DEFAULT, "tank/b": _DEFAULT}, self.state_path)

        reasons = zsd.reconcile_volume_snapshots(repo, self.state_path)

        self.assertEqual(reasons, [("tank/b", "could not restore snapdev on tank/b")])
        self.assertEqual(
            zsd.load_exposures(self.state_path), {"tank/a": _DEFAULT, "tank/b": _DEFAULT}
        )

    def test_an_empty_record_touches_nothing(self):
        repo = _repo()

        self.assertEqual(zsd.reconcile_volume_snapshots(repo, self.state_path), [])

        repo.get_property_source.assert_not_called()

    def test_holds_the_given_lock_around_each_release(self):
        repo = _repo(value="visible", source="local")
        zsd.save_exposures({"tank/a": _DEFAULT, "tank/b": _DEFAULT}, self.state_path)
        events = []

        @contextmanager
        def _lock(volume):
            events.append(f"lock {volume}")
            try:
                yield
            finally:
                events.append(f"unlock {volume}")

        real_release = zsd.release_volume_snapshots

        def _release(_repo, volume, state_path=None):
            events.append(f"release {volume}")
            return real_release(_repo, volume, state_path)

        with patch.object(zsd, "release_volume_snapshots", side_effect=_release):
            reasons = zsd.reconcile_volume_snapshots(repo, self.state_path, lock=_lock)

        self.assertEqual(reasons, [])
        self.assertEqual(
            events,
            [
                "lock tank/a",
                "release tank/a",
                "unlock tank/a",
                "lock tank/b",
                "release tank/b",
                "unlock tank/b",
            ],
        )

    def test_a_volume_whose_lock_cannot_be_had_stays_recorded(self):
        repo = _repo(value="visible", source="local")
        zsd.save_exposures({"tank/a": _DEFAULT, "tank/b": _DEFAULT}, self.state_path)

        @contextmanager
        def _lock(volume):
            # The lock manager's own shape: the refusal comes when the lock
            # is entered, not when it is asked for.
            if volume == "tank/a":
                raise RuntimeError("held by a backup")
            yield

        reasons = zsd.reconcile_volume_snapshots(repo, self.state_path, lock=_lock)

        self.assertEqual(reasons, [("tank/a", "could not lock tank/a (held by a backup)")])
        # The other volume's recorded setting is the default one, so its
        # local override is removed; the locked volume is not touched.
        repo.inherit_property.assert_called_once_with("tank/b", "snapdev")
        repo.set_property.assert_not_called()
        self.assertEqual(zsd.load_exposures(self.state_path), {"tank/a": _DEFAULT})


if __name__ == "__main__":
    unittest.main()
