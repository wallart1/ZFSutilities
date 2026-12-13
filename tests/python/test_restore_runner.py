"""Tests for restore_runner.py — restore command builders and helpers."""

import os
import sys
import unittest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import restore_runner as rr


class TestComputeAutoDestination(unittest.TestCase):
    """compute_auto_destination strips leading qualifiers until a pool matches."""

    def test_strips_single_backup_prefix(self):
        dest = rr.compute_auto_destination(
            "backuppool/threeamigos/proxmox/vm-209-disk-0",
            ["threeamigos", "fivebays"],
        )
        self.assertEqual(dest, "threeamigos/proxmox/vm-209-disk-0")

    def test_strips_multiple_prefixes_until_pool_matches(self):
        dest = rr.compute_auto_destination(
            "archive/backuppool/threeamigos/data",
            ["threeamigos", "fivebays"],
        )
        self.assertEqual(dest, "threeamigos/data")

    def test_first_qualifier_is_already_pool(self):
        # The algorithm always strips the first qualifier. Here the source
        # already begins with a known pool, but after stripping it the next
        # qualifier is not a pool, so we keep stripping until we find one.
        dest = rr.compute_auto_destination(
            "threeamigos/fivebays/proxmox/vm-209-disk-0",
            ["threeamigos", "fivebays"],
        )
        self.assertEqual(dest, "fivebays/proxmox/vm-209-disk-0")

    def test_raises_when_no_pool_matches(self):
        with self.assertRaises(ValueError) as cm:
            rr.compute_auto_destination(
                "backuppool/unknownpool/data",
                ["threeamigos", "fivebays"],
            )
        self.assertIn("Cannot auto-determine destination", str(cm.exception))

    def test_raises_when_only_one_qualifier_and_not_pool(self):
        with self.assertRaises(ValueError):
            rr.compute_auto_destination("unknownpool", ["threeamigos"])

    def test_ignores_leading_slash(self):
        dest = rr.compute_auto_destination(
            "/backuppool/threeamigos/proxmox/vm-209-disk-0",
            ["threeamigos", "fivebays"],
        )
        self.assertEqual(dest, "threeamigos/proxmox/vm-209-disk-0")

    def test_raises_when_source_is_exactly_a_known_pool(self):
        with self.assertRaises(ValueError) as cm:
            rr.compute_auto_destination("threeamigos", ["threeamigos"])
        self.assertIn("threeamigos", str(cm.exception))

    def test_raises_when_known_pools_empty(self):
        with self.assertRaises(ValueError):
            rr.compute_auto_destination("pool/data", [])

    def test_accepts_any_iterable_for_known_pools(self):
        dest = rr.compute_auto_destination(
            "backuppool/threeamigos/data",
            ("threeamigos", "fivebays"),
        )
        self.assertEqual(dest, "threeamigos/data")


class TestComputeRestoreParams(unittest.TestCase):
    """compute_restore_params maps source/dest to removequalifiers/destfs."""

    def test_simple_pool_prefix(self):
        n, destfs = rr.compute_restore_params("poolA/data", "poolB/data")
        self.assertEqual(n, 1)
        self.assertEqual(destfs, "poolB")

    def test_multi_qualifier_mapping(self):
        n, destfs = rr.compute_restore_params("poolB/poolA/data", "poolA/data")
        self.assertEqual(n, 2)
        self.assertEqual(destfs, "poolA")

    def test_renamed_destination_falls_back_to_full_strip(self):
        # The reported GUI refusal: the dest leaf differs from the source
        # leaf, so no suffix mapping exists. The source must be received
        # exactly as the typed destination.
        n, destfs = rr.compute_restore_params("z22tb/temp/machinebackup", "temp/machinebackupxxx")
        self.assertEqual(n, 3)
        self.assertEqual(destfs, "temp/machinebackupxxx")

    def test_pool_root_destination_strips_everything(self):
        n, destfs = rr.compute_restore_params("poolA/data", "poolB")
        self.assertEqual(n, 2)
        self.assertEqual(destfs, "poolB")

    def test_empty_source_or_dest_raises(self):
        with self.assertRaises(ValueError):
            rr.compute_restore_params("", "poolB/data")
        with self.assertRaises(ValueError):
            rr.compute_restore_params("poolA/data", "")


class TestBuildRestoreCommand(unittest.TestCase):
    """build_restore_command produces a BashStep with metadata."""

    def test_step_has_metadata(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={"label": "dailybackup"},
        )
        self.assertIsNotNone(step.metadata)
        self.assertEqual(step.metadata["source"], "backuppool/threeamigos/proxmox")
        self.assertEqual(step.metadata["dest"], "threeamigos")
        self.assertEqual(step.metadata["label"], "dailybackup")

    def test_empty_label_in_metadata(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        self.assertEqual(step.metadata["label"], "")

    def test_ensure_iscsi_step_present(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox/vm-215-disk-0",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        self.assertIn("ensure_restored_iscsi", script)
        self.assertIn('ensure-restored-vm-iscsi"', script)
        self.assertIn("remove_leading_qualifiers", script)

    def test_payload_always_runs_both_parts(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        self.assertIn("Part one: Full copy using the oldest available snapshot.", script)
        self.assertIn("Part two: Incremental copy of remaining snapshots.", script)

    def test_both_parts_request_intermediate_snapshots(self):
        # A full copy honors dointermediates: Part one asks for 'Y' so its
        # two-step transfer carries every snapshot, and Part two keeps 'Y'.
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        self.assertIn('doincrementals="N"; dointermediates="Y"; ', script)
        self.assertIn('doincrementals="Y"; dointermediates="Y"; ', script)
        self.assertNotIn('dointermediates="N"', script)

    def test_payload_enables_restore_resume(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        self.assertIn('restore_resume="Y"', script)

    def test_payload_opts_out_of_manifest_capture(self):
        # Restore targets must not grow manifest stores; replay is the
        # separate post-transfer step.
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        self.assertIn('property_manifest="N"', script)

    def test_payload_sources_replay_helper(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        self.assertIn('source "$mydir/zfsreplayprops"', script)

    def test_replay_step_between_part2_and_iscsi(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox/vm-215-disk-0",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        replay_call = 'replayprops_datasets "$destfs" "$sourcefsremovequalifiers" "${fsarray[@]}"'
        self.assertIn(replay_call, script)
        idx_last_rc = script.rindex("if [[ $rc -ne 0 ]]; then exit $rc; fi; ")
        idx_replay = script.index(replay_call)
        idx_iscsi_call = script.index("ensure_restored_iscsi; ")
        self.assertLess(idx_last_rc, idx_replay)
        self.assertLess(idx_replay, idx_iscsi_call)

    def test_replay_step_absent_when_disabled(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={"replay_properties": "N"},
        )
        script = " ".join(step.command)
        self.assertNotIn("replayprops_datasets", script)

    def test_dry_run_keeps_replay_step(self):
        # The lib logs a Would-replay line in dry-run, so the call stays.
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
            dryrun=True,
        )
        script = " ".join(step.command)
        self.assertIn("replayprops_datasets", script)

    def test_payload_emits_receive_encryption(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={
                "receive_encryption": "Y",
                "receive_keylocation": "file:///mnt/ZFSkeys/restore.key",
            },
        )
        script = " ".join(step.command)
        self.assertIn("receive_encryption='Y'", script)
        self.assertIn("receive_keylocation=file:///mnt/ZFSkeys/restore.key", script)
        # The manifest's captured keylocation must not be replayed onto
        # datasets encrypted with the restore key.
        self.assertIn("propmanifest_skip_keylocation='Y'", script)

    def test_payload_quotes_keylocation_with_spaces(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={
                "receive_encryption": "Y",
                "receive_keylocation": "file:///my keys/restore key",
            },
        )
        script = " ".join(step.command)
        self.assertIn("receive_keylocation='file:///my keys/restore key'", script)

    def test_receive_encryption_absent_when_off(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={
                "receive_encryption": "N",
                "receive_keylocation": "file:///mnt/ZFSkeys/restore.key",
            },
        )
        script = " ".join(step.command)
        self.assertNotIn("receive_encryption", script)
        self.assertNotIn("receive_keylocation", script)
        self.assertNotIn("propmanifest_skip_keylocation", script)

    def test_keylocation_skip_flag_needs_replay(self):
        # Replay disabled: no skip flag even when encryption is on.
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={
                "receive_encryption": "Y",
                "receive_keylocation": "file:///mnt/ZFSkeys/restore.key",
                "replay_properties": "N",
            },
        )
        script = " ".join(step.command)
        self.assertIn("receive_encryption='Y'", script)
        self.assertNotIn("propmanifest_skip_keylocation", script)

    def test_dry_run_keeps_receive_encryption(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={
                "receive_encryption": "Y",
                "receive_keylocation": "file:///mnt/ZFSkeys/restore.key",
            },
            dryrun=True,
        )
        script = " ".join(step.command)
        self.assertIn("receive_encryption='Y'", script)

    def test_payload_cleans_up_temp_file_on_every_exit(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        # The exit-trap registration covers failed exits; the TERM trap
        # routes the GUI's cancel signal into those exit traps.
        self.assertIn("append_exit_trap 'rm -f \"$fsarray_file\"'", script)
        self.assertIn("trap 'exit 143' TERM", script)

    def test_ensure_iscsi_step_skipped_in_dry_run(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox/vm-215-disk-0",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
            dryrun=True,
        )
        script = " ".join(step.command)
        self.assertIn("ensure_restored_iscsi", script)
        self.assertIn('[[ "${dryrun:-N}" == "Y" ]] && return 0', script)

    def test_non_recursive_sets_depth_zero(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
            recursive=False,
        )
        script = " ".join(step.command)
        self.assertIn('depth="0"', script)

    def test_recursive_leaves_depth_unlimited(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
            recursive=True,
        )
        script = " ".join(step.command)
        self.assertNotIn('depth="0"', script)
        self.assertNotIn('depth=""', script)

    def test_advanced_depth_overrides_recursive_toggle(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={"depth": "2"},
            recursive=False,
        )
        script = " ".join(step.command)
        self.assertIn('depth="2"', script)
        self.assertNotIn('depth="0"', script)

    def test_verify_after_transfer_defaults_to_y(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        self.assertIn('verify_after_transfer="Y"', script)

    def _part1_autoproceed_script(self, advanced_vars):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars=advanced_vars,
        )
        return " ".join(step.command)

    def test_autoproceed_defaults_to_n_for_part_one(self):
        script = self._part1_autoproceed_script({})
        self.assertIn('commsnap_mostrecent="OLDEST"; autoproceed="N"; send-receive', script)

    def test_autoproceed_setting_reaches_part_one_only(self):
        script = self._part1_autoproceed_script({"autoproceed": "Y"})
        self.assertIn('commsnap_mostrecent="OLDEST"; autoproceed="Y"; send-receive', script)
        # Part two is unchanged: its dataset list was confirmed in part one.
        self.assertIn('commsnap_mostrecent=""; autoproceed="Y"; ', script)

    def test_autoproceed_normalizes_blank_none_and_whitespace(self):
        for raw, expected in ((None, "N"), ("", "N"), ("   ", "N"), (" Y ", "Y"), (" N ", "N")):
            with self.subTest(raw=raw):
                script = self._part1_autoproceed_script({"autoproceed": raw})
                self.assertIn(
                    f'commsnap_mostrecent="OLDEST"; autoproceed="{expected}"; send-receive',
                    script,
                )

    def test_transfer_rate_limit_defaults_to_empty(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={},
        )
        script = " ".join(step.command)
        self.assertIn('transfer_rate_limit=""', script)

    def test_custom_verify_after_transfer_and_transfer_rate_limit(self):
        step = rr.build_restore_command(
            source="backuppool/threeamigos/proxmox",
            removequalifiers=1,
            destfs="threeamigos",
            parent_dir="/usr/local/lib/zfsutilities/current/bin",
            advanced_vars={
                "verify_after_transfer": "N",
                "transfer_rate_limit": "100M",
            },
        )
        script = " ".join(step.command)
        self.assertIn('verify_after_transfer="N"', script)
        self.assertIn('transfer_rate_limit="100M"', script)


if __name__ == "__main__":
    unittest.main()
