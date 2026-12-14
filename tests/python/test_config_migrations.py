"""Tests for config_migrations.py — schema migrations."""

import os
import sys
import unittest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import config_core
import config_migrations


class TestIndividualMigrations(unittest.TestCase):
    def test_migrate_1_to_2_adds_archive_path(self):
        config = {"config_version": 1}
        result = config_migrations._migrate_1_to_2(config)
        self.assertEqual(result["config_version"], 2)
        self.assertEqual(result["archive_path"], "")

    def test_migrate_2_to_3_removes_project_and_home_dir(self):
        config = {"config_version": 2, "project_dir": "/foo", "home_dir": "/bar"}
        result = config_migrations._migrate_2_to_3(config)
        self.assertNotIn("project_dir", result)
        self.assertNotIn("home_dir", result)
        self.assertEqual(result["config_version"], 3)

    def test_migrate_3_to_4_adds_pre_backup_fields(self):
        config = {"config_version": 3}
        result = config_migrations._migrate_3_to_4(config)
        self.assertIn("pre_backup_script_enabled", result)
        self.assertFalse(result["pre_backup_script_enabled"])
        self.assertEqual(result["config_version"], 4)

    def test_migrate_4_to_5_adds_log_retention(self):
        config = {"config_version": 4}
        result = config_migrations._migrate_4_to_5(config)
        self.assertEqual(result["log_retention_days"], 30)
        self.assertEqual(result["config_version"], 5)

    def test_migrate_5_to_6_adds_post_backup_fields(self):
        config = {"config_version": 5}
        result = config_migrations._migrate_5_to_6(config)
        self.assertIn("post_backup_script_enabled", result)
        self.assertFalse(result["post_backup_script_enabled"])
        self.assertEqual(result["config_version"], 6)

    def test_migrate_6_to_7_adds_verify_after_transfer(self):
        config = {"config_version": 6, "backup": {"variables": {}}, "offsite": {"variables": {}}}
        result = config_migrations._migrate_6_to_7(config)
        self.assertEqual(result["backup"]["variables"]["verify_after_transfer"], "Y")
        self.assertEqual(result["offsite"]["variables"]["verify_after_transfer"], "Y")
        self.assertEqual(result["config_version"], 7)

    def test_migrate_6_to_7_skips_missing_sections(self):
        config = {"config_version": 6}
        result = config_migrations._migrate_6_to_7(config)
        self.assertEqual(result["config_version"], 7)

    def test_migrate_7_to_8_adds_history_retention(self):
        config = {"config_version": 7}
        result = config_migrations._migrate_7_to_8(config)
        self.assertEqual(result["history_retention_days"], 90)
        self.assertEqual(result["config_version"], 8)

    def test_migrate_8_to_9_adds_dashboard(self):
        config = {"config_version": 8}
        result = config_migrations._migrate_8_to_9(config)
        self.assertEqual(result["dashboard"]["low_space_threshold"], 80)
        self.assertEqual(result["config_version"], 9)

    def test_migrate_9_to_10_adds_scrub_manager(self):
        config = {"config_version": 9}
        result = config_migrations._migrate_9_to_10(config)
        self.assertEqual(result["scrub_manager"]["simultaneous"], 1)
        self.assertEqual(result["scrub_manager"]["refresh_seconds"], 10)
        self.assertFalse(result["scrub_manager"]["system_scrub_weekly"])
        self.assertFalse(result["scrub_manager"]["system_scrub_monthly"])
        self.assertEqual(result["config_version"], 10)

    def test_migrate_11_to_12_adds_pull_steps_active(self):
        config = {"config_version": 11}
        result = config_migrations._migrate_11_to_12(config)
        self.assertTrue(result["backup"]["pull_steps_active"])
        self.assertEqual(result["config_version"], 12)

    def test_migrate_11_to_12_preserves_existing_value(self):
        config = {"config_version": 11, "backup": {"pull_steps_active": False}}
        result = config_migrations._migrate_11_to_12(config)
        self.assertFalse(result["backup"]["pull_steps_active"])

    def test_migrate_12_to_13_adds_prune_label(self):
        config = {"config_version": 12}
        result = config_migrations._migrate_12_to_13(config)
        self.assertEqual(result["prune_label"], "dailybackup")
        self.assertEqual(result["config_version"], 13)

    def test_migrate_12_to_13_preserves_existing_value(self):
        config = {"config_version": 12, "prune_label": "weekly"}
        result = config_migrations._migrate_12_to_13(config)
        self.assertEqual(result["prune_label"], "weekly")
        self.assertEqual(result["config_version"], 13)

    def test_migrate_13_to_14_converts_string_pools(self):
        config = {"config_version": 13, "pools": ["tank", "pool2"]}
        result = config_migrations._migrate_13_to_14(config)
        self.assertEqual(
            result["pools"],
            [
                {"name": "tank", "offsite_candidate": False},
                {"name": "pool2", "offsite_candidate": False},
            ],
        )
        self.assertEqual(result["config_version"], 14)

    def test_migrate_13_to_14_preserves_dict_pools(self):
        config = {
            "config_version": 13,
            "pools": [
                {"name": "tank", "offsite_candidate": True},
            ],
        }
        result = config_migrations._migrate_13_to_14(config)
        self.assertEqual(
            result["pools"],
            [{"name": "tank", "offsite_candidate": True}],
        )

    def test_migrate_13_to_14_handles_missing_pools(self):
        config = {"config_version": 13}
        result = config_migrations._migrate_13_to_14(config)
        self.assertNotIn("pools", result)
        self.assertEqual(result["config_version"], 14)

    def test_migrate_14_to_15_adds_comment_to_checkagainst(self):
        config = {
            "config_version": 14,
            "checkagainst": [
                {"dataset": "tank/a", "quals": "0", "counterpart": "backup/a", "label": "offsite"},
                {"dataset": "tank/b", "comment": "existing"},
            ],
        }
        result = config_migrations._migrate_14_to_15(config)
        self.assertEqual(result["config_version"], 15)
        self.assertEqual(result["checkagainst"][0]["comment"], "")
        self.assertEqual(result["checkagainst"][1]["comment"], "existing")

    def test_migrate_14_to_15_handles_missing_checkagainst(self):
        config = {"config_version": 14}
        result = config_migrations._migrate_14_to_15(config)
        self.assertEqual(result["config_version"], 15)
        self.assertNotIn("checkagainst", result)

    def test_migrate_14_to_15_is_idempotent(self):
        config = {
            "config_version": 14,
            "checkagainst": [
                {"dataset": "tank/a", "quals": "0", "counterpart": "backup/a", "label": "offsite"},
            ],
        }
        result1 = config_migrations._migrate_14_to_15(dict(config))
        result2 = config_migrations._migrate_14_to_15(result1)
        self.assertEqual(result1, result2)

    def test_migrate_14_to_15_skips_non_dict_entries(self):
        config = {
            "config_version": 14,
            "checkagainst": [
                {"dataset": "tank/a", "quals": "0", "counterpart": "backup/a", "label": "offsite"},
                None,
                "not-a-dict",
                {"dataset": "tank/b", "comment": "existing"},
            ],
        }
        result = config_migrations._migrate_14_to_15(config)
        self.assertEqual(result["config_version"], 15)
        self.assertEqual(result["checkagainst"][0]["comment"], "")
        self.assertIsNone(result["checkagainst"][1])
        self.assertEqual(result["checkagainst"][2], "not-a-dict")
        self.assertEqual(result["checkagainst"][3]["comment"], "existing")

    def test_config_version_is_36(self):
        self.assertEqual(config_migrations.CONFIG_VERSION, 36)

    def test_migrate_32_to_33_derives_manifest_store_rows(self):
        config = {
            "config_version": 32,
            "backup": {
                "variables": {"label": "dailybackup"},
                "send_receive_steps": [
                    {"active": True, "source": "threeamigos/proxmox", "dest": "fivebays"},
                ],
            },
            "checkagainst": {
                "backup_derived_active": True,
                "offsite_derived_active": True,
                "backup_derived": [
                    {"source_root": "stale", "dest_root": "stale", "label": "dailybackup"}
                ],
                "offsite_derived": [],
                "user_entries": [],
            },
        }
        result = config_migrations._migrate_32_to_33(config)
        self.assertEqual(result["config_version"], 33)
        store_rows = [
            row
            for row in result["checkagainst"]["backup_derived"]
            if row["source_root"].endswith("/zfsutilities-manifests")
        ]
        self.assertEqual(
            store_rows,
            [
                {
                    "source_root": "fivebays/threeamigos/zfsutilities-manifests",
                    "dest_root": "threeamigos/zfsutilities-manifests",
                    "label": "dailybackup",
                    # The refresh runs the current derivation, which marks
                    # store rows expect_absent.
                    "expect_absent": True,
                }
            ],
        )

    def test_migrate_32_to_33_is_idempotent(self):
        config = {
            "config_version": 32,
            "backup": {
                "variables": {"label": "dailybackup"},
                "send_receive_steps": [
                    {"active": True, "source": "threeamigos/proxmox", "dest": "fivebays"},
                ],
            },
        }
        result1 = config_migrations._migrate_32_to_33(dict(config))
        result2 = config_migrations._migrate_32_to_33(result1)
        self.assertEqual(result1, result2)

    def test_migrate_32_to_33_tolerates_malformed_config(self):
        """A hand-edited config must still migrate: the load path has no try/except.

        Every consumer loads the config through this migration (GUI, profile
        runner, logging), so a raise here would keep all of them from starting.
        """
        malformed = (
            None,
            [],
            {"variables": None, "send_receive_steps": ["a/b"]},
            {"variables": {}, "send_receive_steps": None},
            {"variables": {}, "send_receive_steps": [{"source": None, "dest": "x"}]},
        )
        for bad in malformed:
            with self.subTest(backup=bad):
                result = config_migrations._migrate_32_to_33(
                    {"config_version": 32, "backup": bad, "offsite": bad}
                )
                self.assertEqual(result["config_version"], 33)
                self.assertEqual(result["checkagainst"]["backup_derived"], [])
                self.assertEqual(result["checkagainst"]["offsite_derived"], [])

    def test_migrate_19_to_20_drops_offsite_pools(self):
        config = {
            "config_version": 19,
            "offsite": {
                "offsite_pools": ["z40tb", "z22tb"],
                "variables": {},
                "steps": [],
            },
        }
        result = config_migrations._migrate_19_to_20(config)
        self.assertEqual(result["config_version"], 20)
        self.assertNotIn("offsite_pools", result.get("offsite", {}))

    def test_migrate_19_to_20_handles_missing_offsite(self):
        config = {"config_version": 19}
        result = config_migrations._migrate_19_to_20(config)
        self.assertEqual(result["config_version"], 20)
        self.assertNotIn("offsite", result)

    def test_migrate_19_to_20_idempotent(self):
        config = {
            "config_version": 19,
            "offsite": {"offsite_pools": ["z40tb"]},
        }
        result1 = config_migrations._migrate_19_to_20(dict(config))
        result2 = config_migrations._migrate_19_to_20(result1)
        self.assertEqual(result1, result2)

    def test_migrate_20_to_21_adds_retention_verb_messages(self):
        config = {"config_version": 20}
        result = config_migrations._migrate_20_to_21(config)
        self.assertEqual(result["config_version"], 21)
        self.assertIs(result["retention_verb_messages"], False)

    def test_migrate_20_to_21_preserves_existing_value(self):
        config = {"config_version": 20, "retention_verb_messages": True}
        result = config_migrations._migrate_20_to_21(config)
        self.assertEqual(result["config_version"], 21)
        self.assertIs(result["retention_verb_messages"], True)

    def test_migrate_20_to_21_idempotent(self):
        config = {"config_version": 20}
        result1 = config_migrations._migrate_20_to_21(dict(config))
        result2 = config_migrations._migrate_20_to_21(result1)
        self.assertEqual(result1, result2)

    def test_migrate_21_to_22_adds_dashboard_refresh_seconds(self):
        config = {"config_version": 21}
        result = config_migrations._migrate_21_to_22(config)
        self.assertEqual(result["config_version"], 22)
        self.assertEqual(result["dashboard"]["refresh_seconds"], 30)

    def test_migrate_21_to_22_preserves_existing_refresh_seconds(self):
        config = {
            "config_version": 21,
            "dashboard": {"low_space_threshold": 75, "refresh_seconds": 120},
        }
        result = config_migrations._migrate_21_to_22(config)
        self.assertEqual(result["config_version"], 22)
        self.assertEqual(result["dashboard"]["refresh_seconds"], 120)
        self.assertEqual(result["dashboard"]["low_space_threshold"], 75)

    def test_migrate_21_to_22_idempotent(self):
        config = {"config_version": 21}
        result1 = config_migrations._migrate_21_to_22(dict(config))
        result2 = config_migrations._migrate_21_to_22(result1)
        self.assertEqual(result1, result2)

    def test_migrate_22_to_23_adds_excludes_to_pull_steps(self):
        config = {
            "config_version": 22,
            "backup": {
                "pull_steps": [
                    {"active": True, "source": "host:/src", "dest": "/dst"},
                ],
            },
        }
        result = config_migrations._migrate_22_to_23(config)
        self.assertEqual(result["config_version"], 23)
        self.assertEqual(result["backup"]["pull_steps"][0]["excludes"], [])

    def test_migrate_22_to_23_preserves_existing_excludes(self):
        config = {
            "config_version": 22,
            "backup": {
                "pull_steps": [
                    {
                        "active": True,
                        "source": "host:/src",
                        "dest": "/dst",
                        "excludes": ["*.tmp"],
                    },
                ],
            },
        }
        result = config_migrations._migrate_22_to_23(config)
        self.assertEqual(result["config_version"], 23)
        self.assertEqual(result["backup"]["pull_steps"][0]["excludes"], ["*.tmp"])

    def test_migrate_22_to_23_handles_missing_backup(self):
        config = {"config_version": 22}
        result = config_migrations._migrate_22_to_23(config)
        self.assertEqual(result["config_version"], 23)
        self.assertNotIn("backup", result)

    def test_migrate_22_to_23_idempotent(self):
        config = {
            "config_version": 22,
            "backup": {"pull_steps": [{"active": True, "source": "a", "dest": "b"}]},
        }
        result1 = config_migrations._migrate_22_to_23(dict(config))
        result2 = config_migrations._migrate_22_to_23(result1)
        self.assertEqual(result1, result2)

    def test_migrate_24_to_25_seeds_default_profiles(self):
        config = {"config_version": 24}
        result = config_migrations._migrate_24_to_25(config)
        self.assertEqual(result["config_version"], 25)
        self.assertIn("workload_profiles", result)
        self.assertIn("general", result["workload_profiles"])
        self.assertIn("scratch", result["workload_profiles"])

    def test_migrate_24_to_25_preserves_existing_profiles(self):
        config = {
            "config_version": 24,
            "workload_profiles": {
                "custom": {
                    "description": "My custom profile",
                    "applies_to": ["filesystem"],
                    "properties": {"compression": "off"},
                    "notes": "Do not overwrite",
                }
            },
        }
        result = config_migrations._migrate_24_to_25(config)
        self.assertEqual(result["config_version"], 25)
        self.assertEqual(result["workload_profiles"]["custom"]["notes"], "Do not overwrite")
        self.assertNotIn("general", result["workload_profiles"])

    def test_migrate_24_to_25_is_idempotent(self):
        config = {"config_version": 24}
        result1 = config_migrations._migrate_24_to_25(dict(config))
        result2 = config_migrations._migrate_24_to_25(result1)
        self.assertEqual(result1, result2)

    def test_migrate_25_to_26_seeds_default_pool_profiles(self):
        config = {"config_version": 25}
        result = config_migrations._migrate_25_to_26(config)
        self.assertEqual(result["config_version"], 26)
        self.assertIn("pool_profiles", result)
        self.assertIn("general", result["pool_profiles"])
        self.assertIn("archival", result["pool_profiles"])

    def test_migrate_25_to_26_preserves_existing_pool_profiles(self):
        config = {
            "config_version": 25,
            "pool_profiles": {
                "custom": {
                    "description": "My custom pool profile",
                    "blocksize": "4096 bytes",
                    "pool_properties": {"autotrim": "off"},
                    "filesystem_properties": {"compression": "off"},
                    "notes": "Do not overwrite",
                }
            },
        }
        result = config_migrations._migrate_25_to_26(config)
        self.assertEqual(result["config_version"], 26)
        self.assertEqual(result["pool_profiles"]["custom"]["notes"], "Do not overwrite")
        self.assertNotIn("general", result["pool_profiles"])

    def test_migrate_25_to_26_is_idempotent(self):
        config = {"config_version": 25}
        result1 = config_migrations._migrate_25_to_26(dict(config))
        result2 = config_migrations._migrate_25_to_26(result1)
        self.assertEqual(result1, result2)

    def test_migrate_26_to_27_seeds_paths_section(self):
        config = {"config_version": 26}
        result = config_migrations._migrate_26_to_27(config)
        self.assertEqual(result["config_version"], 27)
        self.assertEqual(
            result["paths"]["cron_log"], os.path.join(config_core.get_log_dir(), "cron.log")
        )
        self.assertEqual(
            result["paths"]["scrub_manager_log"], config_core.get_scrub_manager_log_path()
        )
        self.assertEqual(result["paths"]["logrotate_file"], config_core.get_logrotate_file_path())

    def test_migrate_26_to_27_preserves_user_values(self):
        config = {
            "config_version": 26,
            "paths": {"cron_log": "/srv/custom/cron.log"},
        }
        result = config_migrations._migrate_26_to_27(config)
        self.assertEqual(result["config_version"], 27)
        self.assertEqual(result["paths"]["cron_log"], "/srv/custom/cron.log")
        # Keys the user did not set still seed.
        self.assertIn("scrub_manager_log", result["paths"])
        self.assertIn("logrotate_file", result["paths"])

    def test_migrate_26_to_27_is_idempotent(self):
        config = {"config_version": 26}
        result1 = config_migrations._migrate_26_to_27(dict(config))
        result2 = config_migrations._migrate_26_to_27(result1)
        self.assertEqual(result1, result2)

    def test_migrate_27_to_28_seeds_archive_rate_limit(self):
        config = {"config_version": 27}
        result = config_migrations._migrate_27_to_28(config)
        self.assertEqual(result["archive_rate_limit"], "")
        self.assertEqual(result["config_version"], 28)

    def test_migrate_27_to_28_preserves_user_value(self):
        config = {"config_version": 27, "archive_rate_limit": "100M"}
        result = config_migrations._migrate_27_to_28(config)
        self.assertEqual(result["archive_rate_limit"], "100M")
        self.assertEqual(result["config_version"], 28)

    def test_migrate_27_to_28_is_idempotent(self):
        config = {"config_version": 27}
        result1 = config_migrations._migrate_27_to_28(dict(config))
        result2 = config_migrations._migrate_27_to_28(result1)
        self.assertEqual(result1, result2)

    def test_migrate_28_to_29_renames_rate_limit_in_config_sections(self):
        config = {
            "config_version": 28,
            "backup": {"variables": {"pv_rate_limit": "100M", "label": "x"}},
            "offsite": {"variables": {}},
            "restore": {"variables": {"pv_rate_limit": ""}},
        }
        result = config_migrations._migrate_28_to_29(config)
        self.assertEqual(result["backup"]["variables"]["transfer_rate_limit"], "100M")
        self.assertNotIn("pv_rate_limit", result["backup"]["variables"])
        self.assertEqual(result["backup"]["variables"]["label"], "x")
        self.assertNotIn("pv_rate_limit", result["restore"]["variables"])
        self.assertEqual(result["config_version"], 29)

    def test_migrate_28_to_29_new_value_wins_over_legacy(self):
        config = {
            "config_version": 28,
            "backup": {
                "variables": {
                    "pv_rate_limit": "100M",
                    "transfer_rate_limit": "200M",
                }
            },
        }
        result = config_migrations._migrate_28_to_29(config)
        self.assertEqual(result["backup"]["variables"]["transfer_rate_limit"], "200M")

    def test_migrate_28_to_29_rewrites_profile_files(self):
        import json
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as state_dir:
            os.environ["ZFSUTILITIES_STATE_DIR"] = state_dir
            try:
                profiles = os.path.join(state_dir, "profiles")
                os.makedirs(profiles)
                # One profile with the legacy key (single-tab shape), one
                # already migrated, one with no rate key at all.
                legacy = {
                    "profile_name": "root-backup-old",
                    "config": {"variables": {"pv_rate_limit": "75m"}},
                }
                modern = {
                    "profile_name": "root-backup-new",
                    "config": {"variables": {"transfer_rate_limit": "75m"}},
                }
                untouched = {
                    "profile_name": "root-retention-none",
                    "config": {"variables": {"label": "daily"}},
                }
                for profile in (legacy, modern, untouched):
                    with open(
                        os.path.join(profiles, profile["profile_name"] + ".json"),
                        "w",
                    ) as handle:
                        json.dump(profile, handle)

                result = config_migrations._migrate_28_to_29({"config_version": 28})

                with open(os.path.join(profiles, "root-backup-old.json")) as handle:
                    rewritten = json.load(handle)
                self.assertEqual(
                    rewritten["config"]["variables"]["transfer_rate_limit"],
                    "75m",
                )
                self.assertNotIn("pv_rate_limit", rewritten["config"]["variables"])
                with open(os.path.join(profiles, "root-backup-new.json")) as handle:
                    kept = json.load(handle)
                self.assertEqual(kept["config"]["variables"]["transfer_rate_limit"], "75m")
            finally:
                os.environ.pop("ZFSUTILITIES_STATE_DIR", None)
        self.assertEqual(result["config_version"], 29)

    def test_migrate_28_to_29_survives_unwritable_state_dir(self):
        # An unresolvable profiles directory must not break the migration.
        result = config_migrations._migrate_28_to_29({"config_version": 28})
        self.assertEqual(result["config_version"], 29)

    def test_migrate_29_to_30_seeds_empty_enclosures(self):
        config = {"config_version": 29}
        result = config_migrations._migrate_29_to_30(config)
        self.assertEqual(result["enclosures"], {})
        self.assertEqual(result["config_version"], 30)

    def test_migrate_29_to_30_preserves_existing_section(self):
        config = {
            "config_version": 29,
            "enclosures": {"a1b2c3d4e5": {"name": "fivebays", "max_rate": "100M"}},
        }
        result = config_migrations._migrate_29_to_30(config)
        self.assertEqual(
            result["enclosures"],
            {"a1b2c3d4e5": {"name": "fivebays", "max_rate": "100M"}},
        )

    def test_migrate_29_to_30_is_idempotent(self):
        config = {"config_version": 29}
        result1 = config_migrations._migrate_29_to_30(dict(config))
        result2 = config_migrations._migrate_29_to_30(result1)
        self.assertEqual(result1, result2)

    def test_migrate_30_to_31_drops_restore_part_keys(self):
        config = {
            "config_version": 30,
            "restore": {
                "source": "backup/a",
                "dest": "tank/a",
                "do_part1": True,
                "do_part2": False,
            },
        }
        result = config_migrations._migrate_30_to_31(config)
        self.assertEqual(result["config_version"], 31)
        self.assertNotIn("do_part1", result["restore"])
        self.assertNotIn("do_part2", result["restore"])
        self.assertEqual(result["restore"]["source"], "backup/a")
        self.assertEqual(result["restore"]["dest"], "tank/a")

    def test_migrate_30_to_31_tolerates_missing_restore_section(self):
        config = {"config_version": 30}
        result = config_migrations._migrate_30_to_31(config)
        self.assertEqual(result["config_version"], 31)
        self.assertNotIn("restore", result)

    def test_migrate_31_to_32_seeds_persistent_log_paths(self):
        config = {
            "config_version": 31,
            "paths": {"cron_log": "/srv/logs/cron.log"},
        }
        result = config_migrations._migrate_31_to_32(config)
        self.assertEqual(result["config_version"], 32)
        paths_cfg = result["paths"]
        # The new key and the previously lazy-only rsync pull log are seeded.
        self.assertTrue(paths_cfg["rewrite_data_log"].endswith("rewrite-data.log"))
        self.assertTrue(paths_cfg["rsync_pull_log"].endswith("rsync-pull.log"))
        # A user-set path is preserved.
        self.assertEqual(paths_cfg["cron_log"], "/srv/logs/cron.log")

    def test_migrate_31_to_32_preserves_user_rewrite_log(self):
        config = {
            "config_version": 31,
            "paths": {"rewrite_data_log": "/srv/logs/rewrite.log"},
        }
        result = config_migrations._migrate_31_to_32(config)
        self.assertEqual(result["paths"]["rewrite_data_log"], "/srv/logs/rewrite.log")

    def test_migrate_31_to_32_is_idempotent(self):
        config = {"config_version": 31}
        result1 = config_migrations._migrate_31_to_32(dict(config))
        result2 = config_migrations._migrate_31_to_32(result1)
        self.assertEqual(result1, result2)

    def test_migrate_33_to_34_seeds_settings_backup_section(self):
        config = {
            "config_version": 33,
            "settings_backup": {"retention_days": 90},
        }
        result = config_migrations._migrate_33_to_34(config)
        self.assertEqual(result["config_version"], 34)
        section = result["settings_backup"]
        # A user-set retention is preserved; the missing keys are seeded.
        self.assertEqual(section["retention_days"], 90)
        self.assertTrue(section["daily"])
        self.assertEqual(section["daily_hour"], 0)
        self.assertEqual(section["daily_minute"], 17)

    def test_migrate_33_to_34_seeds_all_keys_on_untouched_config(self):
        config = {"config_version": 33}
        result = config_migrations._migrate_33_to_34(config)
        self.assertEqual(
            result["settings_backup"],
            {
                "retention_days": 35,
                "daily": True,
                "daily_hour": 0,
                "daily_minute": 17,
            },
        )

    def test_migrate_33_to_34_is_idempotent(self):
        import copy

        config = {"config_version": 33}
        result1 = config_migrations._migrate_33_to_34(dict(config))
        snapshot = copy.deepcopy(result1)
        result2 = config_migrations._migrate_33_to_34(result1)
        self.assertEqual(result2, snapshot)

    def test_migrate_34_to_35_seeds_autoproceed_per_tab(self):
        config = {
            "config_version": 34,
            "backup": {"variables": {"label": "dailybackup"}},
            "offsite": {"variables": {}},
            "restore": {"variables": {"depth": ""}},
        }
        result = config_migrations._migrate_34_to_35(config)
        self.assertEqual(result["config_version"], 35)
        # Each tab keeps the value that used to be fixed in its command.
        self.assertEqual(result["backup"]["variables"]["autoproceed"], "Y")
        self.assertEqual(result["offsite"]["variables"]["autoproceed"], "Y")
        self.assertEqual(result["restore"]["variables"]["autoproceed"], "N")
        self.assertEqual(result["backup"]["variables"]["label"], "dailybackup")

    def test_migrate_34_to_35_preserves_user_value(self):
        config = {
            "config_version": 34,
            "backup": {"variables": {"autoproceed": "N"}},
        }
        result = config_migrations._migrate_34_to_35(config)
        self.assertEqual(result["backup"]["variables"]["autoproceed"], "N")

    def test_migrate_34_to_35_tolerates_malformed_config(self):
        for bad in (None, [], {}, {"variables": None}, {"variables": []}):
            with self.subTest(section=bad):
                result = config_migrations._migrate_34_to_35(
                    {"config_version": 34, "backup": bad, "offsite": bad, "restore": bad}
                )
                self.assertEqual(result["config_version"], 35)

    def test_migrate_34_to_35_is_idempotent(self):
        import copy

        config = {"config_version": 34, "backup": {"variables": {}}}
        result1 = config_migrations._migrate_34_to_35(copy.deepcopy(config))
        snapshot = copy.deepcopy(result1)
        result2 = config_migrations._migrate_34_to_35(result1)
        self.assertEqual(result2, snapshot)

    def test_migrate_35_to_36_flags_store_rows_expect_absent(self):
        config = {
            "config_version": 35,
            "backup": {
                "variables": {"label": "dailybackup"},
                "send_receive_steps": [
                    {"active": True, "source": "threeamigos/proxmox", "dest": "fivebays"},
                ],
            },
            "offsite": {"steps": []},
            "checkagainst": {
                "backup_derived_active": True,
                "offsite_derived_active": True,
                "backup_derived": [
                    {
                        "source_root": "fivebays/threeamigos/zfsutilities-manifests",
                        "dest_root": "threeamigos/zfsutilities-manifests",
                        "label": "dailybackup",
                    }
                ],
                "offsite_derived": [],
                "user_entries": [
                    {
                        "source_root": "fivebays/threeamigos/zfsutilities-manifests",
                        "dest_root": "threeamigos/zfsutilities-manifests",
                        "label": "dailybackup",
                        "comment": "",
                    }
                ],
            },
        }
        result = config_migrations._migrate_35_to_36(config)
        self.assertEqual(result["config_version"], 36)
        # The bash side reads STORED rows, so the refresh must persist the
        # flag on the derived store row; the user entry is preserved as-is.
        store_rows = [
            row
            for row in result["checkagainst"]["backup_derived"]
            if row["source_root"] == "fivebays/threeamigos/zfsutilities-manifests"
        ]
        self.assertEqual(len(store_rows), 1)
        self.assertTrue(store_rows[0]["expect_absent"])
        self.assertNotIn("expect_absent", result["checkagainst"]["user_entries"][0])
        self.assertEqual(len(result["checkagainst"]["user_entries"]), 1)

    def test_migrate_35_to_36_is_idempotent(self):
        config = {
            "config_version": 35,
            "backup": {
                "variables": {"label": "dailybackup"},
                "send_receive_steps": [
                    {"active": True, "source": "threeamigos/proxmox", "dest": "fivebays"},
                ],
            },
            "offsite": {"steps": []},
        }
        result1 = config_migrations._migrate_35_to_36(dict(config))
        result2 = config_migrations._migrate_35_to_36(result1)
        self.assertEqual(result1, result2)

    def test_migrate_35_to_36_survives_malformed_sections(self):
        """Migrations never raise even when sections have unexpected types."""
        config = {
            "config_version": 35,
            "backup": "not-a-dict",
            "offsite": ["not-a-dict"],
            "checkagainst": "not-a-dict",
        }
        result = config_migrations._migrate_35_to_36(config)
        self.assertEqual(result["config_version"], 36)
        self.assertEqual(result["checkagainst"]["backup_derived"], [])
        self.assertEqual(result["checkagainst"]["offsite_derived"], [])

    def test_migrate_15_to_16_adds_prune_pools_order(self):
        config = {"config_version": 15}
        result = config_migrations._migrate_15_to_16(config)
        self.assertEqual(result["prune_pools_order"], [])
        self.assertEqual(result["config_version"], 16)

    def test_migrate_15_to_16_preserves_existing_order(self):
        config = {"config_version": 15, "prune_pools_order": ["tank", "archive"]}
        result = config_migrations._migrate_15_to_16(config)
        self.assertEqual(result["prune_pools_order"], ["tank", "archive"])
        self.assertEqual(result["config_version"], 16)


class TestRunMigrations(unittest.TestCase):
    def test_run_migrations_from_version_1(self):
        config = {"config_version": 1}
        result = config_migrations.run_migrations(config)
        self.assertEqual(result["config_version"], config_migrations.CONFIG_VERSION)
        self.assertEqual(result["archive_path"], "")

    def test_run_migrations_already_current(self):
        config = {"config_version": config_migrations.CONFIG_VERSION}
        result = config_migrations.run_migrations(config)
        self.assertEqual(result["config_version"], config_migrations.CONFIG_VERSION)

    def test_run_migrations_calls_save_func(self):
        saves = []
        config = {"config_version": 1}
        config_migrations.run_migrations(
            config, save_func=lambda c: saves.append(c["config_version"])
        )
        self.assertIn(2, saves)
        self.assertEqual(saves[-1], config_migrations.CONFIG_VERSION)

    def test_run_migrations_missing_migration_raises(self):
        orig = config_migrations.MIGRATIONS[:]
        try:
            # Truncate migrations so version 1 has no defined path forward
            config_migrations.MIGRATIONS = []
            config = {"config_version": 1}
            with self.assertRaises(RuntimeError):
                config_migrations.run_migrations(config)
        finally:
            config_migrations.MIGRATIONS = orig

    def test_run_migrations_idempotency(self):
        config = {"config_version": 3}
        result1 = config_migrations.run_migrations(config)
        result2 = config_migrations.run_migrations(result1)
        self.assertEqual(result1["config_version"], result2["config_version"])

    def test_migrate_16_to_17_adds_pause_scrubs(self):
        config = {"config_version": 16}
        result = config_migrations._migrate_16_to_17(config)
        self.assertEqual(result["config_version"], 17)
        self.assertFalse(result["backup"]["pause_scrubs"])
        self.assertFalse(result["offsite"]["pause_scrubs"])
        self.assertFalse(result["restore"]["pause_scrubs"])

    def test_migrate_16_to_17_preserves_existing_value(self):
        config = {
            "config_version": 16,
            "backup": {"pause_scrubs": True},
            "offsite": {"pause_scrubs": True},
            "restore": {"pause_scrubs": True},
        }
        result = config_migrations._migrate_16_to_17(config)
        self.assertTrue(result["backup"]["pause_scrubs"])
        self.assertTrue(result["offsite"]["pause_scrubs"])
        self.assertTrue(result["restore"]["pause_scrubs"])

    def test_migrate_17_to_18_moves_flat_list(self):
        config = {
            "config_version": 17,
            "checkagainst": [
                {"dataset": "tank/a", "quals": "0", "counterpart": "backup/a", "label": "offsite"},
                {"dataset": "tank/b", "comment": "existing"},
            ],
        }
        result = config_migrations._migrate_17_to_18(config)
        self.assertEqual(result["config_version"], 18)
        self.assertEqual(len(result["checkagainst"]["user_entries"]), 2)
        self.assertEqual(result["checkagainst"]["user_entries"][0]["dataset"], "tank/a")
        self.assertEqual(result["checkagainst"]["user_entries"][1]["comment"], "existing")
        self.assertTrue(result["checkagainst"]["backup_derived_active"])
        self.assertTrue(result["checkagainst"]["offsite_derived_active"])
        self.assertEqual(result["checkagainst"]["backup_derived"], [])
        self.assertEqual(result["checkagainst"]["offsite_derived"], [])

    def test_migrate_17_to_18_idempotent_for_nested_dict(self):
        config = {
            "config_version": 17,
            "checkagainst": {
                "backup_derived_active": False,
                "offsite_derived_active": False,
                "backup_derived": [
                    {"dataset": "src", "quals": "0", "counterpart": "dst", "label": "dailybackup"}
                ],
                "offsite_derived": [],
                "user_entries": [
                    {
                        "dataset": "tank/a",
                        "quals": "0",
                        "counterpart": "backup/a",
                        "label": "offsite",
                    }
                ],
            },
        }
        result = config_migrations._migrate_17_to_18(dict(config))
        self.assertEqual(result["config_version"], 18)
        self.assertEqual(result["checkagainst"], config["checkagainst"])

    def test_migrate_17_to_18_initializes_defaults_when_missing(self):
        config = {"config_version": 17}
        result = config_migrations._migrate_17_to_18(config)
        self.assertEqual(result["config_version"], 18)
        self.assertTrue(result["checkagainst"]["backup_derived_active"])
        self.assertTrue(result["checkagainst"]["offsite_derived_active"])
        self.assertEqual(result["checkagainst"]["backup_derived"], [])
        self.assertEqual(result["checkagainst"]["offsite_derived"], [])
        self.assertEqual(result["checkagainst"]["user_entries"], [])

    def test_migrate_18_to_19_converts_legacy_checkagainst_rows(self):
        config = {
            "config_version": 18,
            "checkagainst": {
                "backup_derived": [
                    {
                        "dataset": "tank/a",
                        "quals": "0",
                        "counterpart": "backup/a",
                        "label": "daily",
                    },
                ],
                "offsite_derived": [],
                "user_entries": [
                    {
                        "dataset": "fivebays/src",
                        "quals": "1",
                        "counterpart": "-",
                        "label": "offsite",
                    },
                ],
            },
        }
        result = config_migrations._migrate_18_to_19(config)
        self.assertEqual(result["config_version"], 19)
        self.assertEqual(result["checkagainst"]["backup_derived"][0]["source_root"], "tank/a")
        self.assertEqual(
            result["checkagainst"]["backup_derived"][0]["dest_root"], "backup/a/tank/a"
        )
        self.assertEqual(result["checkagainst"]["user_entries"][0]["source_root"], "fivebays/src")
        self.assertEqual(result["checkagainst"]["user_entries"][0]["dest_root"], "src")

    def test_migrate_18_to_19_idempotent_for_new_rows(self):
        config = {
            "config_version": 18,
            "checkagainst": {
                "user_entries": [
                    {"source_root": "tank/a", "dest_root": "backup/a", "label": "daily"},
                ],
            },
        }
        result = config_migrations._migrate_18_to_19(config)
        self.assertEqual(result["config_version"], 19)
        row = result["checkagainst"]["user_entries"][0]
        self.assertEqual(row["source_root"], "tank/a")
        self.assertEqual(row["dest_root"], "backup/a")
        self.assertEqual(row["label"], "daily")

    def test_migrate_23_to_24_regenerates_checkagainst_derived_rows(self):
        config = {
            "config_version": 23,
            "backup": {
                "variables": {"label": "dailybackup"},
                "send_receive_steps": [
                    {"active": True, "source": "threeamigos/proxmox", "dest": "fivebays"},
                ],
            },
            "offsite": {
                "steps": [
                    {"active": True, "source": "fivebays", "dest": "<offsite>"},
                ],
            },
            "checkagainst": {
                "backup_derived_active": True,
                "offsite_derived_active": True,
                "backup_derived": [
                    {"source_root": "stale", "dest_root": "stale", "label": "dailybackup"}
                ],
                "offsite_derived": [
                    {"source_root": "<offsite>", "dest_root": "fivebays", "label": "offsite"}
                ],
                "user_entries": [
                    {"source_root": "user/a", "dest_root": "user/b", "label": "offsite"}
                ],
            },
        }
        result = config_migrations._migrate_23_to_24(config)
        self.assertEqual(result["config_version"], 24)
        self.assertEqual(
            result["checkagainst"]["backup_derived"],
            [
                {
                    "source_root": "threeamigos/proxmox",
                    "dest_root": "fivebays/threeamigos/proxmox",
                    "label": "dailybackup",
                },
                {
                    "source_root": "fivebays/threeamigos/proxmox",
                    "dest_root": "threeamigos/proxmox",
                    "label": "dailybackup",
                },
                {
                    "source_root": "fivebays/threeamigos/zfsutilities-manifests",
                    "dest_root": "threeamigos/zfsutilities-manifests",
                    "label": "dailybackup",
                    "expect_absent": True,
                },
            ],
        )
        self.assertEqual(
            result["checkagainst"]["offsite_derived"],
            [
                {
                    "source_root": "fivebays",
                    "dest_root": "<offsite>/fivebays",
                    "label": "offsite",
                },
                {
                    "source_root": "<offsite>/fivebays",
                    "dest_root": "fivebays",
                    "label": "offsite",
                },
            ],
        )
        self.assertEqual(
            result["checkagainst"]["user_entries"],
            [{"source_root": "user/a", "dest_root": "user/b", "label": "offsite"}],
        )
        self.assertTrue(result["checkagainst"]["backup_derived_active"])
        self.assertTrue(result["checkagainst"]["offsite_derived_active"])

    def test_run_migrations_from_version_14(self):
        config = {
            "config_version": 14,
            "checkagainst": [
                {"dataset": "tank/a", "quals": "0", "counterpart": "backup/a", "label": "offsite"},
            ],
            "offsite": {"offsite_pools": ["z40tb"]},
        }
        result = config_migrations.run_migrations(config)
        self.assertEqual(result["config_version"], config_migrations.CONFIG_VERSION)
        self.assertNotIn("offsite_pools", result.get("offsite", {}))
        self.assertEqual(result["dashboard"]["refresh_seconds"], 30)
        # The v27 migration seeds the file-paths section through the whole
        # chain, not just when starting from version 26.
        self.assertEqual(
            result["paths"]["cron_log"], os.path.join(config_core.get_log_dir(), "cron.log")
        )
        self.assertIn("scrub_manager_log", result["paths"])
        self.assertIn("logrotate_file", result["paths"])
        # The v28 migration seeds the archive rate limit through the whole
        # chain too (empty = unlimited, the pre-key behavior).
        self.assertEqual(result["archive_rate_limit"], "")
        row = result["checkagainst"]["user_entries"][0]
        self.assertEqual(row["source_root"], "tank/a")
        self.assertEqual(row["dest_root"], "backup/a/tank/a")
        self.assertEqual(row["label"], "offsite")
        self.assertEqual(row["comment"], "")
        self.assertTrue(result["checkagainst"]["backup_derived_active"])
        self.assertTrue(result["checkagainst"]["offsite_derived_active"])
        self.assertEqual(result["checkagainst"]["backup_derived"], [])
        self.assertEqual(result["checkagainst"]["offsite_derived"], [])
        self.assertEqual(result["prune_pools_order"], [])
        self.assertFalse(result["backup"]["pause_scrubs"])
        self.assertFalse(result["offsite"]["pause_scrubs"])
        self.assertFalse(result["restore"]["pause_scrubs"])
        self.assertEqual(result["backup"]["pull_steps"], [])

    def test_run_migrations_from_version_19(self):
        config = {
            "config_version": 19,
            "offsite": {
                "offsite_pools": ["z40tb", "z22tb"],
                "variables": {},
                "steps": [],
            },
        }
        result = config_migrations.run_migrations(config)
        self.assertEqual(result["config_version"], config_migrations.CONFIG_VERSION)
        self.assertIn("retention_verb_messages", result)
        self.assertIs(result["retention_verb_messages"], False)
        self.assertNotIn("offsite_pools", result.get("offsite", {}))
        self.assertEqual(result["dashboard"]["refresh_seconds"], 30)


if __name__ == "__main__":
    unittest.main()
