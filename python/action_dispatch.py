"""
Action dispatch tables and page button specifications for the main GUI window.

This module separates the declarative page metadata from the window class
to keep zfsutilities_gui.py focused on UI construction and core behaviour.
"""

from alignment_dialogs import open_alignment_survey
from backup_config import get_scrub_manager_config, log_msg
from backup_page import (
    backup_set_all_active,
    check_backup_dirty,
    collect_backup_config,
    load_backup_config,
    on_backup_cancel,
    on_backup_revert,
    on_backup_run,
    on_backup_save,
)
from checkagainst_page import (
    check_checkagainst_dirty,
    is_checkagainst_dirty,
    on_checkagainst_add,
    on_checkagainst_add_pair,
    on_checkagainst_get_entries,
    on_checkagainst_remove,
    on_checkagainst_revert,
    on_checkagainst_save,
)
from dashboard_page import (
    on_dashboard_cancel_selected,
    on_dashboard_fix_locks,
    on_dashboard_refresh,
    on_dashboard_remove_selected,
    on_dashboard_repair_mount_order,
    on_dashboard_view_log,
    setup_dashboard_actions,
)
from dataset_actions import (
    on_datasets_browse,
    on_datasets_delete,
    on_datasets_hold,
    on_datasets_mount,
    on_datasets_rollback,
    on_datasets_show_big_stuff,
    on_datasets_snapshot,
    on_datasets_unmount,
)
from datasets_page import (
    _send_selection_details_to_log,
    expand_selected_datasets,
    on_datasets_apply_profile,
    on_datasets_manage_profiles,
    on_datasets_rewrite_data,
    on_datasets_sever_clone,
    refresh_datasets_page,
    update_ds_button_sensitivity,
)
from disk_actions import on_disks_smart_details, on_disks_wipe_labels
from disks_page import (
    on_disks_manage_pool_profiles,
    on_disks_refresh,
    on_disks_set_enclosure_rate,
    on_disks_surface_test,
    update_disks_button_sensitivity,
)
from logs_page import (
    _on_delete_selected,
    _on_prune_old,
    _setup_logs_actions,
    _sync_log_list,
)
from memory_page import refresh_memory_page
from offsite_page import (
    check_offsite_dirty,
    collect_offsite_config,
    load_offsite_config,
    offsite_set_all_active,
    on_offsite_audit_holds,
    on_offsite_cancel,
    on_offsite_revert,
    on_offsite_run,
    on_offsite_save,
)
from pool_actions import (
    check_pools_dirty,
    on_pools_add,
    on_pools_details,
    on_pools_export,
    on_pools_import,
    on_pools_remove,
    on_pools_revert,
    on_pools_save,
    on_pools_watch,
    on_scrub_pause,
    on_scrub_resume,
    on_scrub_start,
    on_scrub_stop,
)
from pool_create_wizard import on_disks_create_pool
from pool_growth_dialogs import (
    on_disks_add_infra_vdev,
    on_disks_add_vdev,
    on_disks_attach_device,
    on_disks_detach_device,
    on_disks_replace_device,
)
from pool_migrate_dialogs import on_datasets_migrate, on_migrate
from pools_page import on_pools_refresh, update_pools_button_sensitivity
from profile_dialogs import show_add_profile_dialog, show_recall_profile_dialog
from proxmox_enroll import on_disks_enroll_proxmox
from restore_page import (
    check_restore_dirty,
    collect_restore_config,
    load_restore_config,
    on_restore_cancel,
    on_restore_revert,
    on_restore_run,
    on_restore_save,
)
from retention_actions import (
    check_retention_dirty,
    is_retention_dirty,
    on_retention_add_bucket,
    on_retention_add_policy,
    on_retention_prune,
    on_retention_remove_bucket,
    on_retention_remove_policy,
    on_retention_revert,
    on_retention_save,
)
from retention_page import (
    collect_retention_profile_config,
    load_retention_profile_config,
)
from schedule_page import (
    check_schedule_dirty,
    on_schedule_delete,
    on_schedule_revert,
    on_schedule_run_now,
    on_schedule_save,
)


# ---------------------------------------------------------------------------
# Page action button specifications
# ---------------------------------------------------------------------------
# Dirty-state predicates: return True when a page has unsaved changes.
# Unlike dirty_check (which styles the Save button), these are pure queries
# used by the main window's quit guard.  Each is defensive about attributes
# that only exist after the page has been built.
def _backup_dirty_predicate(app):
    tracker = getattr(app, "_backup_tracker", None)
    return bool(tracker.check()) if tracker is not None else False


def _offsite_dirty_predicate(app):
    tracker = getattr(app, "_offsite_tracker", None)
    return bool(tracker.check()) if tracker is not None else False


def _restore_dirty_predicate(app):
    saved = getattr(app, "_restore_saved_state", None)
    return saved is not None and collect_restore_config(app) != saved


def _schedule_dirty_predicate(app):
    return bool(getattr(app, "_schedule_pending", None))


def _pools_dirty_predicate(app):
    return bool(getattr(app, "pools_dirty", False))


# ---------------------------------------------------------------------------
# Each entry defines buttons, runner info, dry-run toggle, and dirty-check
# for a single page.  Used by update_action_buttons().
#
# Button entries are (label, icon, attr_name, tooltip); spacer rows are
# (None, None, None, None).  The tooltip is static — state reasons (why a
# button is disabled) are set at runtime via gui_helpers.set_action_tooltip,
# which restores the static tooltip when the reason clears.
PAGE_SPECS = {
    "backup": {
        "runner": "backup_runner",
        "run": ("Run Backup", "media-playback-start"),
        "run_tooltip": "Start the backup with the current configuration.",
        "cancel_tooltip": "Stop the running backup.",
        "dry_run": True,
        "buttons": [
            ("Select All", "edit-select-all", None, "Check every row in the step tables."),
            ("Select None", "edit-clear", None, "Uncheck every row in the step tables."),
            (
                "Save Config",
                "document-save",
                "_save_config_button",
                "Save the current Backup settings to the configuration file.",
            ),
            (
                "Revert Config",
                "document-revert",
                None,
                "Reload the last saved Backup settings, discarding edits.",
            ),
            (
                "Add Profile to Schedule",
                "list-add",
                "_backup_add_profile_btn",
                "Save the current Backup settings as a named profile and schedule it.",
            ),
            (
                "Recall Profile",
                "document-open",
                None,
                "Load a saved profile's Backup settings into the page.",
            ),
        ],
        "dirty_check": check_backup_dirty,
        "dirty_attr": "_backup_tracker",
        "dirty_predicate": _backup_dirty_predicate,
    },
    "offsite": {
        "runner": "offsite_runner",
        "run": ("Run Offsite", "media-playback-start"),
        "run_tooltip": "Start the offsite backup with the current configuration.",
        "cancel_tooltip": "Stop the running offsite backup.",
        "dry_run": True,
        "buttons": [
            ("Select All", "edit-select-all", None, "Check every row in the step tables."),
            ("Select None", "edit-clear", None, "Uncheck every row in the step tables."),
            (
                "Save Config",
                "document-save",
                "_offsite_save_button",
                "Save the current Offsite settings to the configuration file.",
            ),
            (
                "Revert Config",
                "document-revert",
                None,
                "Reload the last saved Offsite settings, discarding edits.",
            ),
            (
                "Add Profile to Schedule",
                "list-add",
                "_offsite_add_profile_btn",
                "Save the current Offsite settings as a named profile and schedule it.",
            ),
            (
                "Recall Profile",
                "document-open",
                None,
                "Load a saved profile's Offsite settings into the page.",
            ),
            (
                "Audit Holds",
                "system-search",
                "_offsite_audit_holds_btn",
                (
                    "Audit offsite-* holds across online pools for missing or stale holds "
                    "(Dry Run reports without changes; live mode offers to repair)."
                ),
            ),
        ],
        "dirty_check": check_offsite_dirty,
        "dirty_attr": "_offsite_tracker",
        "dirty_predicate": _offsite_dirty_predicate,
    },
    "restore": {
        "runner": "restore_runner",
        "run": ("Run Restore", "media-playback-start"),
        "run_tooltip": "Restore the selected snapshots into the configured datasets.",
        "cancel_tooltip": "Stop the running restore.",
        "dry_run": True,
        "buttons": [
            (
                "Save Config",
                "document-save",
                "_restore_save_button",
                "Save the current Restore settings to the configuration file.",
            ),
            (
                "Revert Config",
                "document-revert",
                None,
                "Reload the last saved Restore settings, discarding edits.",
            ),
            (
                "Add Profile to Schedule",
                "list-add",
                "_restore_add_profile_btn",
                "Save the current Restore settings as a named profile and schedule it.",
            ),
            (
                "Recall Profile",
                "document-open",
                None,
                "Load a saved profile's Restore settings into the page.",
            ),
        ],
        "dirty_check": check_restore_dirty,
        "dirty_attr": "_restore_saved_state",
        "dirty_predicate": _restore_dirty_predicate,
    },
    "schedule": {
        "buttons": [
            (
                "Run Now",
                "media-playback-start",
                None,
                "Run the selected profiles immediately, ignoring their Active status.",
            ),
            (
                "Save",
                "document-save",
                "_schedule_save_button",
                "Save the schedule entries to the configuration.",
            ),
            (
                "Revert",
                "document-revert",
                None,
                "Reload the last saved schedule entries, discarding edits.",
            ),
            ("Delete", "edit-delete", None, "Delete the selected schedule entry."),
        ],
        "dirty_check": check_schedule_dirty,
        "dirty_attr": "_schedule_saved_state",
        "dirty_predicate": _schedule_dirty_predicate,
    },
    "disks": {
        "buttons": [
            (
                "Create Pool…",
                "list-add",
                "_disks_create_pool_btn",
                "Open the pool-creation wizard for the selected unused disks.",
            ),
            (
                "Add Data Vdev…",
                "list-add",
                "_disks_add_vdev_btn",
                "Add a data vdev of new disks to the selected pool.",
            ),
            (
                "Expand Vdev…",
                "drive-multidisk",
                "_disks_attach_btn",
                "Attach a new disk to a vdev of the selected pool to expand it.",
            ),
            (
                "Replace…",
                "edit-find-replace",
                "_disks_replace_btn",
                "Replace a member of the selected pool with a new disk.",
            ),
            (
                "Detach…",
                "media-eject",
                "_disks_detach_btn",
                "Detach a disk from a mirror vdev, shrinking it to its remaining member.",
            ),
            (
                "Add Infra Vdev…",
                "drive-harddisk",
                "_disks_add_infra_vdev_btn",
                "Add a cache/log/special/spare vdev to the selected pool.",
            ),
            (
                "Migrate…",
                "edit-copy",
                "_disks_migrate_pool_btn",
                (
                    "Copy a pool to change what ZFS cannot in place, or rewrite "
                    "datasets with a dataset profile."
                ),
            ),
            (
                "Enroll in Proxmox…",
                "network-server",
                "_disks_proxmox_enroll_btn",
                "Register the selected pool's datasets as Proxmox storage.",
            ),
            (
                "Advanced: Manage Pool Profiles…",
                "preferences-system",
                None,
                "Open the pool-profile manager.",
            ),
            (
                "Wipe Labels…",
                "edit-clear-all",
                "_disks_wipe_btn",
                "Erase ZFS and partition-table labels from the selected unused disk.",
            ),
            (None, None, None, None),  # spacer
            (
                "SMART Details",
                "dialog-information",
                "_disks_smart_details_btn",
                "Write the selected disk's SMART health details to the log.",
            ),
            (
                "Surface Test…",
                "drive-harddisk",
                "_disks_surface_test_btn",
                "Run a read surface test on the selected HDD.",
            ),
            (
                "Set Max I/O Rate…",
                "utilities-system-monitor",
                "_disks_enclosure_rate_btn",
                "Set the USB/eSATA I/O rate cap for the selected enclosure.",
            ),
            (
                "Refresh",
                "view-refresh",
                "_disks_refresh_btn",
                "Rescan disks, enclosures, and pool topology.",
            ),
        ],
        "post_setup": update_disks_button_sensitivity,
    },
    "pools": {
        "buttons": [
            (
                "Watch",
                "utilities-system-monitor",
                "_pools_watch_btn",
                "Open the live watch window for the selected pool.",
            ),
            (
                "Details",
                "dialog-information",
                "_pools_details_btn",
                "Show detailed health and status for the selected pool.",
            ),
            ("Add", "list-add", "_pools_add_btn", "Register a new pool in the pool registry."),
            (
                "Remove",
                "list-remove",
                "_pools_remove_btn",
                "Remove the selected pool from the pool registry.",
            ),
            ("Import", "document-open", "_pools_import_btn", "Import the selected pool."),
            ("Export", "media-eject", "_pools_export_btn", "Export the selected pool."),
            (
                "Save",
                "document-save",
                "_pools_save_btn",
                "Save the current pool-registry settings to the configuration file.",
            ),
            (
                "Revert",
                "document-revert",
                "_pools_revert_btn",
                "Reload the last saved pool-registry settings, discarding edits.",
            ),
            ("Refresh", "view-refresh", "_pools_refresh_btn", "Refresh pool status now."),
            (None, None, None, None),  # spacer
            (
                "Start Scrub",
                "media-playback-start",
                "_scrub_start_btn",
                "Queue a scrub of the selected pools.",
            ),
            (
                "Pause Scrub",
                "media-playback-pause",
                "_scrub_pause_btn",
                "Pause the selected pool's active scrub.",
            ),
            (
                "Resume Scrub",
                "media-seek-forward",
                "_scrub_resume_btn",
                "Resume the selected pool's paused scrub.",
            ),
            (
                "Stop Scrub",
                "media-playback-stop",
                "_scrub_stop_btn",
                "Stop the selected pool's active scrub.",
            ),
            (
                "Add Profile to Schedule",
                "list-add",
                "_pools_add_profile_btn",
                "Save the current scrub settings as a named profile and schedule it.",
            ),
        ],
        "dirty_check": check_pools_dirty,
        "dirty_attr": "_pools_saved_state",
        "dirty_predicate": _pools_dirty_predicate,
        "post_setup": update_pools_button_sensitivity,
    },
    "datasets": {
        "buttons": [
            (
                "Snapshot",
                "list-add",
                "_ds_snapshot_btn",
                "Create a snapshot of the selected dataset(s).",
            ),
            ("Delete", "edit-delete", "_ds_delete_btn", "Delete the selected dataset or snapshot."),
            (
                "Add Hold",
                "changes-prevent",
                "_ds_hold_btn",
                "Place a user hold on the selected snapshot.",
            ),
            (
                "Rollback",
                "edit-undo",
                "_ds_rollback_btn",
                "Roll the selected dataset back to the selected snapshot.",
            ),
            (
                "Browse",
                "folder-open",
                "_ds_browse_btn",
                "Open the selected dataset's mountpoint in the file manager.",
            ),
            ("Mount", "media-mount", "_ds_mount_btn", "Mount the selected dataset."),
            ("Unmount", "media-eject", "_ds_unmount_btn", "Unmount the selected dataset."),
            (
                "Apply Profile…",
                "dialog-apply",
                "_ds_apply_profile_btn",
                "Apply a saved workload profile to the selected datasets.",
            ),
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
            (
                "Sever Clone",
                "edit-cut",
                "_ds_sever_clone_btn",
                "Promote a clone so it no longer depends on its origin snapshot.",
            ),
            (
                "Migrate…",
                "edit-copy",
                "_ds_migrate_btn",
                "Rewrite the selected dataset(s) so a dataset profile applies to their data.",
            ),
            (
                "Advanced: Manage Profiles…",
                "preferences-system",
                "_ds_manage_profiles_btn",
                "Open the workload-profile manager.",
            ),
            ("Refresh", "view-refresh", None, "Reload the dataset tree."),
            (
                "Expand Selected",
                "zoom-in",
                "_ds_expand_selected_btn",
                "Expand the selected rows and all their children.",
            ),
            ("Collapse All", "list-remove", None, "Collapse every expanded row in the tree."),
            (None, None, None, None),  # spacer
            (
                "Show Big Stuff",
                "zoom-fit-best",
                "_ds_showbigstuff_btn",
                "List the largest items under the selected dataset in the log.",
            ),
            (
                "Show Details in Log",
                "dialog-information",
                "_ds_details_btn",
                "Write the selected item's properties to the log.",
            ),
        ],
        "post_setup": update_ds_button_sensitivity,
    },
    "checkagainst": {
        "buttons": [
            ("Add Row", "list-add", None, "Append a new empty comparison row."),
            ("Remove Row", "list-remove", None, "Delete the selected comparison row."),
            (
                "Get Entries",
                "view-refresh",
                "_ca_get_entries_button",
                (
                    "Rebuild the derived comparison rows from the current Backup and "
                    "Offsite configs."
                ),
            ),
            (
                "Add pair...",
                "list-add",
                None,
                "Open the assistant for adding a source/destination pair to compare.",
            ),
            (
                "Save",
                "document-save",
                "_ca_save_button",
                "Save the current comparison settings to the configuration file.",
            ),
            (
                "Revert",
                "document-revert",
                None,
                "Reload the last saved comparison settings, discarding edits.",
            ),
        ],
        "dirty_check": check_checkagainst_dirty,
        "dirty_attr": "_ca_original_full",
        "dirty_predicate": is_checkagainst_dirty,
    },
    "dashboard": {
        "buttons": [
            ("Refresh", "view-refresh", None, "Refresh pool health, tasks, locks, and warnings."),
            (
                "Fix Locks",
                "edit-clear",
                "_fix_locks_button",
                "Clear stale locks left behind by interrupted operations.",
            ),
            (
                "Repair Mount Order",
                "system-run",
                "_repair_mount_order_button",
                (
                    "Reorder legacy mounts so child datasets mount after their parents. "
                    "The repair unmounts and remounts the affected datasets and asks "
                    "for confirmation first."
                ),
            ),
            (
                "Cancel Selected Tasks",
                "process-stop",
                "_cancel_selected_button",
                "Ask the selected running tasks to stop.",
            ),
            (
                "Remove Selected",
                "edit-delete",
                "_remove_button",
                "Remove the selected completed tasks from the list.",
            ),
            (
                "View Log",
                "text-x-generic",
                "_view_log_button",
                "Open the selected task's log in the Logs tab.",
            ),
        ],
        "post_setup": setup_dashboard_actions,
    },
    "logs": {
        "buttons": [
            ("Refresh", "view-refresh", None, "Reload the session log list."),
            (
                "Delete Selected",
                "edit-delete",
                "_logs_delete_button",
                "Delete the selected log files.",
            ),
            (
                "Prune Old",
                "edit-clear",
                None,
                "Delete log files older than the configured retention.",
            ),
        ],
        "post_setup": _setup_logs_actions,
    },
    "memory": {
        "buttons": [
            ("Refresh", "view-refresh", None, "Refresh memory-tier statistics and charts."),
            (
                "Survey…",
                "document-properties",
                None,
                (
                    "Run the blocksize-alignment survey; a Dataset or VM row "
                    "selected in the Blocksize scan is preloaded."
                ),
            ),
        ],
    },
    "retention": {
        "runner": "retention_runner",
        "run": ("Prune", "media-playback-start"),
        "run_tooltip": "Apply retention policies and delete expired snapshots.",
        "cancel_tooltip": "Stop the running prune.",
        "dry_run": True,
        "buttons": [
            ("Add Policy", "list-add", None, "Add a retention policy for a pool."),
            ("Remove Policy", "list-remove", None, "Remove the selected retention policy."),
            (
                "Add Bucket",
                "list-add",
                None,
                "Add a keep-bucket to the selected policy.",
            ),
            (
                "Remove Bucket",
                "list-remove",
                None,
                "Remove the selected keep-bucket from its policy.",
            ),
            (
                "Save",
                "document-save",
                "_ret_save_button",
                "Save the current Retention settings to the configuration file.",
            ),
            (
                "Revert",
                "document-revert",
                None,
                "Reload the last saved Retention settings, discarding edits.",
            ),
            (
                "Add Profile to Schedule",
                "list-add",
                "_ret_add_profile_btn",
                "Save the current Retention settings as a named profile and schedule it.",
            ),
            (
                "Recall Profile",
                "document-open",
                None,
                "Load a saved profile's Retention settings into the page.",
            ),
        ],
        "dirty_check": check_retention_dirty,
        "dirty_attr": "_ret_original",
        "dirty_predicate": is_retention_dirty,
    },
}


def _collect_scrub_config(app):
    """Gather current scrub settings for profile creation."""
    from pools_page import get_selected_pool_names

    selected = get_selected_pool_names(app.scrub_view)
    if not selected:
        queue = app.scrub_queue
        selected = sorted(queue.pending | queue.active | queue.paused)
    cfg = get_scrub_manager_config(app.config)
    return {
        "pools": selected,
        "simultaneous": app.scrub_queue.target,
        "refresh_seconds": cfg.get("refresh_seconds", 10),
        "system_scrub_weekly": cfg.get("system_scrub_weekly", False),
        "system_scrub_monthly": cfg.get("system_scrub_monthly", False),
    }


# ---------------------------------------------------------------------------
# Context wrapper for Phase 4 handlers
# ---------------------------------------------------------------------------
def _ctx_handler(fn):
    """Wrap a handler that needs the AppContext as a second argument.

    action_dispatch handlers are called with the window (`app`) only. Phase 4
    page handlers accept `(app, ctx)`; this wrapper supplies `app.ctx`.
    """
    return lambda app: fn(app, app.ctx)


# ---------------------------------------------------------------------------
# Helper wrappers for handlers that need post-processing
# ---------------------------------------------------------------------------
def _handler_pools_save(app):
    on_pools_save(app)
    app.update_action_buttons("pools")


def _handler_pools_revert(app):
    on_pools_revert(app)
    app.update_action_buttons("pools")


def _handler_datasets_refresh(app):
    refresh_datasets_page(app)
    log_msg("VERB: Datasets refreshed")


def _handler_checkagainst_save(app):
    on_checkagainst_save(app)
    app.update_action_buttons("checkagainst")


def _handler_checkagainst_revert(app):
    on_checkagainst_revert(app)
    app.update_action_buttons("checkagainst")


def _handler_checkagainst_get_entries(app):
    on_checkagainst_get_entries(app)
    app.update_action_buttons("checkagainst")


def _handler_retention_add_policy(app):
    on_retention_add_policy(app, app.ctx)
    app.update_action_buttons("retention")


def _handler_retention_remove_policy(app):
    on_retention_remove_policy(app, app.ctx)
    app.update_action_buttons("retention")


def _handler_retention_save(app):
    on_retention_save(app, app.ctx)
    app.update_action_buttons("retention")


def _handler_retention_revert(app):
    on_retention_revert(app, app.ctx)
    app.update_action_buttons("retention")


def _handler_retention_cancel(app):
    if app.retention_runner and app.retention_runner.running:
        app.retention_runner.cancel()


# ---------------------------------------------------------------------------
# Two-level dispatch table for action buttons
# ---------------------------------------------------------------------------
ACTION_HANDLERS = {
    "backup": {
        "Run Backup": _ctx_handler(on_backup_run),
        "Cancel": _ctx_handler(on_backup_cancel),
        "Select All": lambda app: backup_set_all_active(app, app.ctx, True),
        "Select None": lambda app: backup_set_all_active(app, app.ctx, False),
        "Save Config": _ctx_handler(on_backup_save),
        "Revert Config": _ctx_handler(on_backup_revert),
        "Add Profile to Schedule": lambda app: show_add_profile_dialog(
            app,
            "backup",
            collect_backup_config(app),
            dry_run=getattr(app, "_dry_run_active", False),
        ),
        "Recall Profile": lambda app: show_recall_profile_dialog(
            app, "backup", lambda p: load_backup_config(app, p["config"])
        ),
    },
    "offsite": {
        "Run Offsite": _ctx_handler(on_offsite_run),
        "Cancel": _ctx_handler(on_offsite_cancel),
        "Select All": lambda app: offsite_set_all_active(app, app.ctx, True),
        "Select None": lambda app: offsite_set_all_active(app, app.ctx, False),
        "Save Config": _ctx_handler(on_offsite_save),
        "Revert Config": _ctx_handler(on_offsite_revert),
        "Add Profile to Schedule": lambda app: show_add_profile_dialog(
            app,
            "offsite",
            collect_offsite_config(app),
            dry_run=getattr(app, "_dry_run_active", False),
        ),
        "Recall Profile": lambda app: show_recall_profile_dialog(
            app, "offsite", lambda p: load_offsite_config(app, p["config"])
        ),
        "Audit Holds": _ctx_handler(on_offsite_audit_holds),
    },
    "restore": {
        "Run Restore": _ctx_handler(on_restore_run),
        "Cancel": _ctx_handler(on_restore_cancel),
        "Save Config": _ctx_handler(on_restore_save),
        "Revert Config": _ctx_handler(on_restore_revert),
        "Add Profile to Schedule": lambda app: show_add_profile_dialog(
            app,
            "restore",
            collect_restore_config(app),
            dry_run=getattr(app, "_dry_run_active", False),
        ),
        "Recall Profile": lambda app: show_recall_profile_dialog(
            app, "restore", lambda p: load_restore_config(app, p["config"])
        ),
    },
    "disks": {
        "Create Pool…": on_disks_create_pool,
        "Add Data Vdev…": on_disks_add_vdev,
        "Expand Vdev…": on_disks_attach_device,
        "Replace…": on_disks_replace_device,
        "Detach…": on_disks_detach_device,
        "Add Infra Vdev…": on_disks_add_infra_vdev,
        "Migrate…": on_migrate,
        "Enroll in Proxmox…": on_disks_enroll_proxmox,
        "Advanced: Manage Pool Profiles…": on_disks_manage_pool_profiles,
        "Wipe Labels…": on_disks_wipe_labels,
        "SMART Details": on_disks_smart_details,
        "Surface Test…": on_disks_surface_test,
        "Set Max I/O Rate…": on_disks_set_enclosure_rate,
        "Refresh": on_disks_refresh,
    },
    "pools": {
        "Watch": on_pools_watch,
        "Details": on_pools_details,
        "Add": on_pools_add,
        "Remove": on_pools_remove,
        "Import": on_pools_import,
        "Export": on_pools_export,
        "Save": _handler_pools_save,
        "Revert": _handler_pools_revert,
        "Refresh": on_pools_refresh,
        "Start Scrub": on_scrub_start,
        "Pause Scrub": on_scrub_pause,
        "Resume Scrub": on_scrub_resume,
        "Stop Scrub": on_scrub_stop,
        "Add Profile to Schedule": lambda app: show_add_profile_dialog(
            app, "scrub", _collect_scrub_config(app)
        ),
    },
    "datasets": {
        "Snapshot": on_datasets_snapshot,
        "Delete": on_datasets_delete,
        "Add Hold": on_datasets_hold,
        "Rollback": on_datasets_rollback,
        "Browse": on_datasets_browse,
        "Mount": on_datasets_mount,
        "Unmount": on_datasets_unmount,
        "Apply Profile…": on_datasets_apply_profile,
        "Rewrite Data": on_datasets_rewrite_data,
        "Sever Clone": on_datasets_sever_clone,
        "Migrate…": on_datasets_migrate,
        "Advanced: Manage Profiles…": on_datasets_manage_profiles,
        "Refresh": _handler_datasets_refresh,
        "Expand Selected": expand_selected_datasets,
        "Collapse All": lambda app: app.datasets_view.collapse_all(),
        "Show Big Stuff": on_datasets_show_big_stuff,
        "Show Details in Log": _send_selection_details_to_log,
    },
    "checkagainst": {
        "Add Row": on_checkagainst_add,
        "Remove Row": on_checkagainst_remove,
        "Get Entries": _handler_checkagainst_get_entries,
        "Add pair...": on_checkagainst_add_pair,
        "Save": _handler_checkagainst_save,
        "Revert": _handler_checkagainst_revert,
    },
    "schedule": {
        "Run Now": on_schedule_run_now,
        "Save": on_schedule_save,
        "Revert": on_schedule_revert,
        "Delete": on_schedule_delete,
    },
    "logs": {
        "Refresh": _sync_log_list,
        "Delete Selected": _on_delete_selected,
        "Prune Old": _on_prune_old,
    },
    "memory": {
        "Refresh": refresh_memory_page,
        "Survey…": open_alignment_survey,
    },
    "dashboard": {
        "Refresh": on_dashboard_refresh,
        "Fix Locks": on_dashboard_fix_locks,
        "Repair Mount Order": on_dashboard_repair_mount_order,
        "Cancel Selected Tasks": on_dashboard_cancel_selected,
        "Remove Selected": on_dashboard_remove_selected,
        "View Log": on_dashboard_view_log,
    },
    "retention": {
        "Add Policy": _handler_retention_add_policy,
        "Remove Policy": _handler_retention_remove_policy,
        "Add Bucket": _ctx_handler(on_retention_add_bucket),
        "Remove Bucket": _ctx_handler(on_retention_remove_bucket),
        "Save": _handler_retention_save,
        "Revert": _handler_retention_revert,
        "Add Profile to Schedule": lambda app: show_add_profile_dialog(
            app,
            "retention",
            collect_retention_profile_config(app),
            dry_run=getattr(app, "_dry_run_active", False),
        ),
        "Recall Profile": lambda app: show_recall_profile_dialog(
            app, "retention", lambda p: load_retention_profile_config(app, p["config"])
        ),
        "Prune": _ctx_handler(on_retention_prune),
        "Cancel": _handler_retention_cancel,
    },
}
