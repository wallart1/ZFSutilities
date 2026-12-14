"""Tests for action_dispatch.py — action handlers and profile helpers."""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from test_support import mock_gtk

with mock_gtk():
    import action_dispatch


class TestDisksPageSpec(unittest.TestCase):
    """Disks page exposes Create Pool, SMART Details and Refresh buttons."""

    def test_create_pool_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["disks"]["buttons"]
        self.assertIn(
            (
                "Create Pool…",
                "list-add",
                "_disks_create_pool_btn",
                "Open the pool-creation wizard for the selected unused disks.",
            ),
            buttons,
        )

    def test_smart_details_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["disks"]["buttons"]
        self.assertIn(
            (
                "SMART Details",
                "dialog-information",
                "_disks_smart_details_btn",
                "Write the selected disk's SMART health details to the log.",
            ),
            buttons,
        )

    def test_refresh_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["disks"]["buttons"]
        self.assertIn(
            (
                "Refresh",
                "view-refresh",
                "_disks_refresh_btn",
                "Rescan disks, enclosures, and pool topology.",
            ),
            buttons,
        )

    def test_enroll_proxmox_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["disks"]["buttons"]
        self.assertIn(
            (
                "Enroll in Proxmox…",
                "network-server",
                "_disks_proxmox_enroll_btn",
                "Register the selected pool's datasets as Proxmox storage.",
            ),
            buttons,
        )

    def test_enclosure_rate_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["disks"]["buttons"]
        self.assertIn(
            (
                "Set Max I/O Rate…",
                "utilities-system-monitor",
                "_disks_enclosure_rate_btn",
                "Set the USB/eSATA I/O rate cap for the selected enclosure.",
            ),
            buttons,
        )

    def test_post_setup_is_update_sensitivity(self):
        post_setup = action_dispatch.PAGE_SPECS["disks"].get("post_setup")
        self.assertIs(post_setup, action_dispatch.update_disks_button_sensitivity)


class TestDisksHandlers(unittest.TestCase):
    """Disks action handlers are wired correctly."""

    def test_create_pool_handler_registered(self):
        handler = action_dispatch.ACTION_HANDLERS["disks"]["Create Pool…"]
        self.assertIs(handler, action_dispatch.on_disks_create_pool)

    def test_smart_details_handler_registered(self):
        handler = action_dispatch.ACTION_HANDLERS["disks"]["SMART Details"]
        self.assertIs(handler, action_dispatch.on_disks_smart_details)

    def test_refresh_handler_registered(self):
        handler = action_dispatch.ACTION_HANDLERS["disks"]["Refresh"]
        self.assertIs(handler, action_dispatch.on_disks_refresh)

    def test_enroll_proxmox_handler_registered(self):
        handler = action_dispatch.ACTION_HANDLERS["disks"]["Enroll in Proxmox…"]
        self.assertIs(handler, action_dispatch.on_disks_enroll_proxmox)

    def test_enclosure_rate_handler_registered(self):
        handler = action_dispatch.ACTION_HANDLERS["disks"]["Set Max I/O Rate…"]
        self.assertIs(handler, action_dispatch.on_disks_set_enclosure_rate)


class TestDisksGrowthButtons(unittest.TestCase):
    """Phase 4 pool-growth buttons and handlers are wired correctly."""

    # (label, icon, attr, tooltip, handler name)
    _SPECS = (
        (
            "Add Data Vdev…",
            "list-add",
            "_disks_add_vdev_btn",
            "Add a data vdev of new disks to the selected pool.",
            "on_disks_add_vdev",
        ),
        (
            "Expand Vdev…",
            "drive-multidisk",
            "_disks_attach_btn",
            "Attach a new disk to a vdev of the selected pool to expand it.",
            "on_disks_attach_device",
        ),
        (
            "Replace…",
            "edit-find-replace",
            "_disks_replace_btn",
            "Replace a member of the selected pool with a new disk.",
            "on_disks_replace_device",
        ),
        (
            "Detach…",
            "media-eject",
            "_disks_detach_btn",
            "Detach a disk from a mirror vdev, shrinking it to its remaining member.",
            "on_disks_detach_device",
        ),
        (
            "Add Infra Vdev…",
            "drive-harddisk",
            "_disks_add_infra_vdev_btn",
            "Add a cache/log/special/spare vdev to the selected pool.",
            "on_disks_add_infra_vdev",
        ),
        (
            "Migrate…",
            "edit-copy",
            "_disks_migrate_pool_btn",
            (
                "Copy a pool to change what ZFS cannot in place, or rewrite "
                "datasets with a dataset profile."
            ),
            "on_migrate",
        ),
    )

    def test_growth_buttons_present(self):
        buttons = action_dispatch.PAGE_SPECS["disks"]["buttons"]
        for label, icon, attr, tooltip, _handler in self._SPECS:
            with self.subTest(label=label):
                self.assertIn((label, icon, attr, tooltip), buttons)

    def test_growth_handlers_registered(self):
        handlers = action_dispatch.ACTION_HANDLERS["disks"]
        for label, _icon, _attr, _tooltip, handler_name in self._SPECS:
            with self.subTest(label=label):
                self.assertIs(getattr(action_dispatch, handler_name), handlers[label])

    def test_growth_buttons_after_create_pool(self):
        buttons = action_dispatch.PAGE_SPECS["disks"]["buttons"]
        labels = [b[0] for b in buttons if b[0] is not None]
        first_growth = labels.index("Add Data Vdev…")
        last_growth = labels.index("Migrate…")
        self.assertLess(labels.index("Create Pool…"), first_growth)
        self.assertLess(first_growth, last_growth)


class TestCollectScrubConfig(unittest.TestCase):
    """_collect_scrub_config() gathers the current scrub-manager settings."""

    def _make_app(self, selected=None, pending=None, active=None, paused=None, target=2):
        app = MagicMock()
        app.config = {
            "scrub_manager": {
                "simultaneous": 2,
                "refresh_seconds": 30,
                "system_scrub_weekly": True,
                "system_scrub_monthly": False,
            }
        }
        app.scrub_view = MagicMock()
        self._selected = selected or []

        queue = MagicMock()
        queue.pending = set(pending or [])
        queue.active = set(active or [])
        queue.paused = set(paused or [])
        queue.target = target
        app.scrub_queue = queue
        return app

    def test_returns_selected_pools_when_rows_selected(self):
        app = self._make_app(selected=["tank", "backup"])
        with patch("pools_page.get_selected_pool_names", return_value=["tank", "backup"]):
            cfg = action_dispatch._collect_scrub_config(app)
        self.assertEqual(cfg["pools"], ["tank", "backup"])
        self.assertEqual(cfg["simultaneous"], 2)
        self.assertEqual(cfg["refresh_seconds"], 30)
        self.assertTrue(cfg["system_scrub_weekly"])
        self.assertFalse(cfg["system_scrub_monthly"])

    def test_falls_back_to_queue_state_when_nothing_selected(self):
        app = self._make_app(pending=["tank"], active=["backup"], paused=["archive"])
        with patch("pools_page.get_selected_pool_names", return_value=[]):
            cfg = action_dispatch._collect_scrub_config(app)
        self.assertEqual(cfg["pools"], ["archive", "backup", "tank"])

    def test_defaults_when_scrub_manager_config_partial(self):
        app = self._make_app(target=1)
        app.config = {"scrub_manager": {}}
        with patch("pools_page.get_selected_pool_names", return_value=[]):
            cfg = action_dispatch._collect_scrub_config(app)
        self.assertEqual(cfg["simultaneous"], 1)
        self.assertEqual(cfg["refresh_seconds"], 10)
        self.assertFalse(cfg["system_scrub_weekly"])
        self.assertFalse(cfg["system_scrub_monthly"])


class TestPoolsAddProfileHandler(unittest.TestCase):
    """The Pools 'Add Profile to Schedule' handler creates a scrub profile."""

    def test_handler_creates_scrub_profile(self):
        app = MagicMock()
        app.config = {
            "scrub_manager": {
                "simultaneous": 1,
                "refresh_seconds": 10,
                "system_scrub_weekly": False,
                "system_scrub_monthly": False,
            }
        }
        app.scrub_view = MagicMock()
        app.scrub_view.get_selection.return_value.get_selected_rows.return_value = (MagicMock(), [])
        app.scrub_queue = MagicMock()
        app.scrub_queue.pending = {"tank"}
        app.scrub_queue.active = set()
        app.scrub_queue.paused = set()
        app.scrub_queue.target = 1

        handler = action_dispatch.ACTION_HANDLERS["pools"]["Add Profile to Schedule"]

        with patch.object(action_dispatch, "show_add_profile_dialog") as mock_dlg:
            handler(app)

        mock_dlg.assert_called_once()
        args = mock_dlg.call_args[0]
        self.assertEqual(args[0], app)
        self.assertEqual(args[1], "scrub")
        self.assertEqual(args[2]["pools"], ["tank"])


class TestCheckagainstPageSpec(unittest.TestCase):
    """Checkagainst page exposes the new Get Entries and Add pair buttons."""

    def test_get_entries_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["checkagainst"]["buttons"]
        self.assertIn(
            (
                "Get Entries",
                "view-refresh",
                "_ca_get_entries_button",
                (
                    "Rebuild the derived comparison rows from the current Backup and "
                    "Offsite configs."
                ),
            ),
            buttons,
        )

    def test_add_pair_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["checkagainst"]["buttons"]
        self.assertIn(
            (
                "Add pair...",
                "list-add",
                None,
                "Open the assistant for adding a source/destination pair to compare.",
            ),
            buttons,
        )


class TestCheckagainstHandlers(unittest.TestCase):
    """Checkagainst action handlers are wired correctly."""

    def test_get_entries_handler_registered(self):
        handler = action_dispatch.ACTION_HANDLERS["checkagainst"]["Get Entries"]
        self.assertTrue(callable(handler))

    def test_add_pair_handler_registered(self):
        handler = action_dispatch.ACTION_HANDLERS["checkagainst"]["Add pair..."]
        self.assertIs(handler, action_dispatch.on_checkagainst_add_pair)


class TestDashboardPageSpec(unittest.TestCase):
    """Dashboard page spec exposes the task row actions."""

    def test_includes_view_log_button(self):
        buttons = action_dispatch.PAGE_SPECS["dashboard"]["buttons"]
        self.assertIn(
            (
                "View Log",
                "text-x-generic",
                "_view_log_button",
                "Open the selected task's log in the Logs tab.",
            ),
            buttons,
        )

    def test_includes_remove_selected_button(self):
        buttons = action_dispatch.PAGE_SPECS["dashboard"]["buttons"]
        self.assertIn(
            (
                "Remove Selected",
                "edit-delete",
                "_remove_button",
                "Remove the selected completed tasks from the list.",
            ),
            buttons,
        )


class TestDashboardHandlers(unittest.TestCase):
    """Dashboard action handlers are wired correctly."""

    def test_view_log_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["dashboard"]["View Log"]
        self.assertIs(handler, action_dispatch.on_dashboard_view_log)

    def test_remove_selected_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["dashboard"]["Remove Selected"]
        self.assertIs(handler, action_dispatch.on_dashboard_remove_selected)


class TestLogsPageSpec(unittest.TestCase):
    """Logs page spec exposes the delete action and post-setup hook."""

    def test_delete_selected_button_has_name(self):
        buttons = action_dispatch.PAGE_SPECS["logs"]["buttons"]
        self.assertIn(
            (
                "Delete Selected",
                "edit-delete",
                "_logs_delete_button",
                "Delete the selected log files.",
            ),
            buttons,
        )

    def test_post_setup_is_logs_actions(self):
        post_setup = action_dispatch.PAGE_SPECS["logs"].get("post_setup")
        self.assertIs(post_setup, action_dispatch._setup_logs_actions)


class TestOffsitePageSpec(unittest.TestCase):
    """Offsite page spec no longer exposes removed Detect/Prune buttons."""

    def test_buttons_exclude_detect_pool(self):
        buttons = action_dispatch.PAGE_SPECS["offsite"]["buttons"]
        names = [b[0] for b in buttons]
        self.assertNotIn("Detect Pool", names)

    def test_buttons_exclude_prune_offsite(self):
        buttons = action_dispatch.PAGE_SPECS["offsite"]["buttons"]
        names = [b[0] for b in buttons]
        self.assertNotIn("Prune Offsite", names)

    def test_save_config_button_still_present(self):
        buttons = action_dispatch.PAGE_SPECS["offsite"]["buttons"]
        self.assertIn(
            (
                "Save Config",
                "document-save",
                "_offsite_save_button",
                "Save the current Offsite settings to the configuration file.",
            ),
            buttons,
        )


class TestOffsiteHandlers(unittest.TestCase):
    """Offsite action handlers no longer wire removed Detect/Prune actions."""

    def test_detect_pool_handler_not_registered(self):
        self.assertNotIn("Detect Pool", action_dispatch.ACTION_HANDLERS["offsite"])

    def test_prune_offsite_handler_not_registered(self):
        self.assertNotIn("Prune Offsite", action_dispatch.ACTION_HANDLERS["offsite"])

    def test_run_handler_still_registered(self):
        self.assertIn("Run Offsite", action_dispatch.ACTION_HANDLERS["offsite"])


class TestBackupPageSpec(unittest.TestCase):
    """Backup page spec uses the DirtyTracker object for dirty checks."""

    def test_dirty_attr_is_backup_tracker(self):
        self.assertEqual(
            action_dispatch.PAGE_SPECS["backup"]["dirty_attr"],
            "_backup_tracker",
        )

    def test_dirty_check_is_callable(self):
        self.assertTrue(callable(action_dispatch.PAGE_SPECS["backup"]["dirty_check"]))


class TestOffsiteDirtyAttr(unittest.TestCase):
    """Offsite page spec uses the DirtyTracker object for dirty checks."""

    def test_dirty_attr_is_offsite_tracker(self):
        self.assertEqual(
            action_dispatch.PAGE_SPECS["offsite"]["dirty_attr"],
            "_offsite_tracker",
        )

    def test_dirty_check_is_callable(self):
        self.assertTrue(callable(action_dispatch.PAGE_SPECS["offsite"]["dirty_check"]))


class TestDatasetsPageSpec(unittest.TestCase):
    """Datasets page exposes profile actions and tree expansion buttons."""

    def test_expand_selected_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["datasets"]["buttons"]
        self.assertIn(
            (
                "Expand Selected",
                "zoom-in",
                "_ds_expand_selected_btn",
                "Expand the selected rows and all their children.",
            ),
            buttons,
        )

    def test_collapse_all_button_still_present(self):
        buttons = action_dispatch.PAGE_SPECS["datasets"]["buttons"]
        self.assertIn(
            ("Collapse All", "list-remove", None, "Collapse every expanded row in the tree."),
            buttons,
        )

    def test_show_big_stuff_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["datasets"]["buttons"]
        self.assertIn(
            (
                "Show Big Stuff",
                "zoom-fit-best",
                "_ds_showbigstuff_btn",
                "List the largest items under the selected dataset in the log.",
            ),
            buttons,
        )

    def test_show_details_in_log_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["datasets"]["buttons"]
        self.assertIn(
            (
                "Show Details in Log",
                "dialog-information",
                "_ds_details_btn",
                "Write the selected item's properties to the log.",
            ),
            buttons,
        )

    def test_apply_profile_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["datasets"]["buttons"]
        self.assertIn(
            (
                "Apply Profile…",
                "dialog-apply",
                "_ds_apply_profile_btn",
                "Apply a saved workload profile to the selected datasets.",
            ),
            buttons,
        )

    def test_migrate_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["datasets"]["buttons"]
        self.assertIn(
            (
                "Migrate…",
                "edit-copy",
                "_ds_migrate_btn",
                "Rewrite the selected dataset(s) so a dataset profile applies to their data.",
            ),
            buttons,
        )

    def test_rewrite_data_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["datasets"]["buttons"]
        self.assertIn(
            (
                "Rewrite Data",
                "document-edit",
                "_ds_rewrite_data_btn",
                (
                    "Rewrite a filesystem's existing blocks to match its compression, "
                    "checksum, and copies settings. Where zfs rewrite cannot run, "
                    "copies the dataset with Migrate instead, after you confirm."
                ),
            ),
            buttons,
        )

    def test_manage_profiles_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["datasets"]["buttons"]
        self.assertIn(
            (
                "Advanced: Manage Profiles…",
                "preferences-system",
                "_ds_manage_profiles_btn",
                "Open the workload-profile manager.",
            ),
            buttons,
        )

    def test_profile_buttons_not_on_disks_page(self):
        buttons = action_dispatch.PAGE_SPECS["disks"]["buttons"]
        labels = [b[0] for b in buttons if b[0] is not None]
        self.assertNotIn("Apply Profile…", labels)
        self.assertNotIn("Rewrite Data", labels)
        self.assertNotIn("Advanced: Manage Profiles…", labels)


class TestPoolsPageSpec(unittest.TestCase):
    """Pools page buttons have attribute names and a post-setup hook."""

    def test_post_setup_is_update_pools_button_sensitivity(self):
        self.assertIs(
            action_dispatch.PAGE_SPECS["pools"].get("post_setup"),
            action_dispatch.update_pools_button_sensitivity,
        )

    def test_pool_registry_buttons_have_attr_names(self):
        buttons = action_dispatch.PAGE_SPECS["pools"]["buttons"]
        expected = [
            ("Watch", "_pools_watch_btn"),
            ("Details", "_pools_details_btn"),
            ("Add", "_pools_add_btn"),
            ("Remove", "_pools_remove_btn"),
            ("Import", "_pools_import_btn"),
            ("Export", "_pools_export_btn"),
            ("Save", "_pools_save_btn"),
            ("Revert", "_pools_revert_btn"),
            ("Refresh", "_pools_refresh_btn"),
        ]
        for label, attr in expected:
            matches = [b for b in buttons if b[0] == label]
            self.assertEqual(len(matches), 1, f"Missing unique button: {label}")
            self.assertEqual(matches[0][2], attr)

    def test_scrub_buttons_have_attr_names(self):
        buttons = action_dispatch.PAGE_SPECS["pools"]["buttons"]
        expected = [
            ("Start Scrub", "_scrub_start_btn"),
            ("Pause Scrub", "_scrub_pause_btn"),
            ("Resume Scrub", "_scrub_resume_btn"),
            ("Stop Scrub", "_scrub_stop_btn"),
        ]
        for label, attr in expected:
            matches = [b for b in buttons if b[0] == label]
            self.assertEqual(len(matches), 1, f"Missing unique button: {label}")
            self.assertEqual(matches[0][2], attr)

    def test_add_profile_button_has_attr_name(self):
        buttons = action_dispatch.PAGE_SPECS["pools"]["buttons"]
        matches = [b for b in buttons if b[0] == "Add Profile to Schedule"]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0][2], "_pools_add_profile_btn")


class TestDirtyMirrorAddProfileButtons(unittest.TestCase):
    """Add Profile to Schedule carries an attr name on the tracker-mirrored pages."""

    def test_add_profile_buttons_have_attr_names(self):
        expected = {
            "backup": "_backup_add_profile_btn",
            "offsite": "_offsite_add_profile_btn",
            "restore": "_restore_add_profile_btn",
            "retention": "_ret_add_profile_btn",
        }
        for page, attr in expected.items():
            buttons = action_dispatch.PAGE_SPECS[page]["buttons"]
            matches = [b for b in buttons if b[0] == "Add Profile to Schedule"]
            self.assertEqual(len(matches), 1, f"Missing unique button on {page}")
            self.assertEqual(matches[0][2], attr, f"Wrong attr name on {page}")


class TestSchedulePageSpec(unittest.TestCase):
    """Schedule page exposes Run Now alongside Save/Revert/Delete."""

    def test_run_now_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["schedule"]["buttons"]
        self.assertIn(
            (
                "Run Now",
                "media-playback-start",
                None,
                "Run the selected profiles immediately, ignoring their Active status.",
            ),
            buttons,
        )


class TestScheduleHandlers(unittest.TestCase):
    """Schedule action handlers are wired correctly."""

    def test_run_now_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["schedule"]["Run Now"]
        self.assertIs(handler, action_dispatch.on_schedule_run_now)


class TestDatasetsHandlers(unittest.TestCase):
    """Datasets action handlers are wired correctly."""

    def test_expand_selected_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["datasets"]["Expand Selected"]
        self.assertIs(handler, action_dispatch.expand_selected_datasets)

    def test_collapse_all_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["datasets"]["Collapse All"]
        self.assertTrue(callable(handler))

    def test_show_big_stuff_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["datasets"]["Show Big Stuff"]
        self.assertIs(handler, action_dispatch.on_datasets_show_big_stuff)

    def test_show_details_in_log_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["datasets"]["Show Details in Log"]
        self.assertIs(handler, action_dispatch._send_selection_details_to_log)

    def test_apply_profile_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["datasets"]["Apply Profile…"]
        self.assertIs(handler, action_dispatch.on_datasets_apply_profile)

    def test_rewrite_data_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["datasets"]["Rewrite Data"]
        self.assertIs(handler, action_dispatch.on_datasets_rewrite_data)

    def test_migrate_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["datasets"]["Migrate…"]
        self.assertIs(handler, action_dispatch.on_datasets_migrate)

    def test_manage_profiles_handler(self):
        handler = action_dispatch.ACTION_HANDLERS["datasets"]["Advanced: Manage Profiles…"]
        self.assertIs(handler, action_dispatch.on_datasets_manage_profiles)

    def test_profile_handlers_not_on_disks_page(self):
        handlers = action_dispatch.ACTION_HANDLERS["disks"]
        self.assertNotIn("Apply Profile…", handlers)
        self.assertNotIn("Rewrite Data", handlers)
        self.assertNotIn("Advanced: Manage Profiles…", handlers)


class TestRetentionPageSpec(unittest.TestCase):
    """Retention page spec no longer exposes the removed Mass Delete button."""

    def test_run_action_is_prune(self):
        self.assertEqual(
            action_dispatch.PAGE_SPECS["retention"]["run"],
            ("Prune", "media-playback-start"),
        )

    def test_buttons_exclude_mass_delete(self):
        buttons = action_dispatch.PAGE_SPECS["retention"]["buttons"]
        names = [b[0] for b in buttons]
        self.assertNotIn("Mass Delete", names)


class TestRetentionHandlers(unittest.TestCase):
    """Retention action handlers no longer wire the removed Mass Delete action."""

    def test_mass_delete_handler_not_registered(self):
        self.assertNotIn("Mass Delete", action_dispatch.ACTION_HANDLERS["retention"])

    def test_prune_handler_registered(self):
        handler = action_dispatch.ACTION_HANDLERS["retention"]["Prune"]
        self.assertTrue(callable(handler))

    def test_on_retention_mass_delete_not_imported(self):
        self.assertFalse(hasattr(action_dispatch, "on_retention_mass_delete"))


class TestMemoryPageSpec(unittest.TestCase):
    """Performance page exposes Refresh and the Alignment Survey dialog."""

    def test_survey_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["memory"]["buttons"]
        self.assertIn(
            (
                "Survey…",
                "document-properties",
                None,
                (
                    "Run the blocksize-alignment survey; a Dataset or VM row "
                    "selected in the Blocksize scan is preloaded."
                ),
            ),
            buttons,
        )

    def test_refresh_button_present(self):
        buttons = action_dispatch.PAGE_SPECS["memory"]["buttons"]
        self.assertIn(
            (
                "Refresh",
                "view-refresh",
                None,
                "Refresh memory-tier statistics and charts.",
            ),
            buttons,
        )

    def test_survey_handler_wired(self):
        handler = action_dispatch.ACTION_HANDLERS["memory"]["Survey…"]
        self.assertIs(handler, action_dispatch.open_alignment_survey)
        self.assertTrue(callable(handler))

    def test_refresh_handler_still_wired(self):
        handler = action_dispatch.ACTION_HANDLERS["memory"]["Refresh"]
        self.assertIs(handler, action_dispatch.refresh_memory_page)


class TestPageSpecTooltipUniformity(unittest.TestCase):
    """PAGE_SPECS button entries are 4-tuples; every real button has a tooltip."""

    def test_every_button_entry_is_a_four_tuple_with_tooltip(self):
        for page, spec in action_dispatch.PAGE_SPECS.items():
            for entry in spec["buttons"]:
                with self.subTest(page=page, entry=entry):
                    self.assertEqual(len(entry), 4)
                    label, _icon, _attr, tooltip = entry
                    if label is None:
                        # Spacer row.
                        self.assertIsNone(tooltip)
                    else:
                        self.assertTrue(
                            tooltip and tooltip.strip(),
                            f"{page} button {label!r} lacks a tooltip",
                        )

    def test_runner_pages_carry_run_and_cancel_tooltips(self):
        for page, spec in action_dispatch.PAGE_SPECS.items():
            if "runner" not in spec:
                continue
            with self.subTest(page=page):
                self.assertTrue(spec.get("run_tooltip", "").strip())
                self.assertTrue(spec.get("cancel_tooltip", "").strip())


class TestDirtyPredicates(unittest.TestCase):
    """Quit-guard dirty predicates: pure queries, defensive until built.

    ``dirty_check`` styles the page's Save button against built widgets;
    ``dirty_predicate`` is the pure query the main window's quit guard runs
    over every page, so it must answer False — never raise — for a page
    whose state attributes do not exist yet.
    """

    def test_every_page_with_dirty_check_has_a_predicate(self):
        for name, spec in action_dispatch.PAGE_SPECS.items():
            if "dirty_check" in spec:
                self.assertTrue(
                    callable(spec.get("dirty_predicate")),
                    f"{name} page lacks a quit-guard dirty_predicate",
                )

    def test_predicates_are_defensive_before_the_page_is_built(self):
        app = SimpleNamespace()
        for name, spec in action_dispatch.PAGE_SPECS.items():
            predicate = spec.get("dirty_predicate")
            if predicate is not None:
                self.assertFalse(predicate(app), f"{name} predicate raised or True on a bare app")

    def test_tracker_predicates_follow_tracker_state(self):
        for predicate, attr in (
            (action_dispatch._backup_dirty_predicate, "_backup_tracker"),
            (action_dispatch._offsite_dirty_predicate, "_offsite_tracker"),
        ):
            tracker = MagicMock()
            tracker.check.return_value = True
            self.assertTrue(predicate(SimpleNamespace(**{attr: tracker})))
            tracker.check.return_value = False
            self.assertFalse(predicate(SimpleNamespace(**{attr: tracker})))

    def test_restore_predicate_compares_collected_config_to_saved(self):
        saved = {"datasets": ["a"]}
        dirty_app = SimpleNamespace(_restore_saved_state=saved)
        with patch.object(
            action_dispatch, "collect_restore_config", return_value={"datasets": ["a", "b"]}
        ):
            self.assertTrue(action_dispatch._restore_dirty_predicate(dirty_app))
        clean_app = SimpleNamespace(_restore_saved_state=dict(saved))
        with patch.object(action_dispatch, "collect_restore_config", return_value=dict(saved)):
            self.assertFalse(action_dispatch._restore_dirty_predicate(clean_app))

    def test_schedule_predicate_follows_pending_flag(self):
        self.assertTrue(
            action_dispatch._schedule_dirty_predicate(SimpleNamespace(_schedule_pending=["p1"]))
        )
        self.assertFalse(
            action_dispatch._schedule_dirty_predicate(SimpleNamespace(_schedule_pending=None))
        )

    def test_pools_predicate_follows_pools_dirty(self):
        self.assertTrue(action_dispatch._pools_dirty_predicate(SimpleNamespace(pools_dirty=True)))
        self.assertFalse(action_dispatch._pools_dirty_predicate(SimpleNamespace(pools_dirty=False)))


class TestOffsiteAuditHoldsAction(unittest.TestCase):
    """Offsite page exposes and wires the Audit Holds button."""

    def test_audit_holds_button_present_and_wired(self):
        labels = [row[0] for row in action_dispatch.PAGE_SPECS["offsite"]["buttons"]]
        self.assertIn("Audit Holds", labels)
        handler = action_dispatch.ACTION_HANDLERS["offsite"]["Audit Holds"]
        app = MagicMock()
        app._dry_run_active = True
        app.offsite_runner.running = False
        app.ctx = SimpleNamespace(parent_dir="/bin", config={})
        handler(app)
        app.offsite_runner.set_steps.assert_called_once()
        steps = app.offsite_runner.set_steps.call_args[0][0]
        self.assertIn("audit_offsite_holds --dry-run", steps[0].command[2])
