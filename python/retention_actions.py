"""
Retention tab action handlers — extracted from retention_page.py.
"""

import shlex

import gi

gi.require_version("Gtk", "3.0")
import zfs_lock_manager as zlm
from backup_config import (
    DEFAULT_RETENTION,
    get_all_retention,
    log_msg,
    save_config,
    save_retention,
)
from command_builders import BashStep, _dryrun_assignments
from feature_config import get_managed_pool_names, non_managed_pool_names
from gi.repository import Gtk
from gui_helpers import run_dialog, show_error
from retention_page import (
    BUCKET_LABELS,
    _imported_pool_rows,
    _on_ret_revert,
    _on_ret_save,
    _style_retention_buttons,
    _update_ret_status,
    refresh_prune_pools,
)


def _managed_retention_pool_names(ctx):
    """Managed pool names (registered AND online) for retention surfaces."""
    imported = [row.name for row in _imported_pool_rows(ctx)]
    return get_managed_pool_names(ctx.config, imported)


def on_retention_add_policy(app, ctx):
    """Create a new retention policy for a pool, seeded from `default`."""
    retention = get_all_retention(ctx.config)
    managed = _managed_retention_pool_names(ctx)
    candidates = [p for p in managed if p not in retention]
    # The <offsite> placeholder is always available if not already present.
    if "<offsite>" not in retention:
        candidates.append("<offsite>")

    valid_names = set(managed) | {"<offsite>"}

    dlg = Gtk.Dialog(
        title="Add Retention Policy",
        transient_for=app,
        modal=True,
        destroy_with_parent=True,
    )
    dlg.add_buttons(
        "Cancel",
        Gtk.ResponseType.CANCEL,
        "Add",
        Gtk.ResponseType.OK,
    )
    dlg.set_default_response(Gtk.ResponseType.OK)

    content = dlg.get_content_area()
    content.set_spacing(8)
    content.set_margin_start(10)
    content.set_margin_end(10)
    content.set_margin_top(10)

    label = Gtk.Label(label="Pool name:")
    label.set_halign(Gtk.Align.START)
    content.add(label)

    if candidates:
        combo = Gtk.ComboBoxText.new_with_entry()
        for p in candidates:
            combo.append_text(p)
        combo.set_active(0)
        entry = combo.get_child()
        combo.set_tooltip_text(
            "Pool the new policy belongs to — pick a candidate or type a "
            "known/online pool name; <offsite> covers offsite copies"
        )
        content.add(combo)
    else:
        entry = Gtk.Entry()
        entry.set_width_chars(1)
        entry.set_tooltip_text(
            "Pool the new policy belongs to — a known pool, an online pool, or <offsite>"
        )
        content.add(entry)
    if entry is None:
        # A combo box built with new_with_entry() always carries its entry;
        # the binding types the combo box's child as optional.
        log_msg("WARN: Add Retention Policy: the pool-name entry is missing")
        dlg.destroy()
        return
    entry.set_activates_default(True)

    note = Gtk.Label()
    note.set_markup("<small>Will be seeded from the current 'default' policy.</small>")
    note.set_halign(Gtk.Align.START)
    content.add(note)

    dlg.show_all()
    response = run_dialog(dlg)
    pool = entry.get_text().strip()
    dlg.destroy()

    if response != Gtk.ResponseType.OK or not pool:
        return
    if pool in retention:
        log_msg(f"WARN: Retention policy for '{pool}' already exists")
        return
    if pool not in valid_names:
        show_error(app, f"'{pool}' is not a known pool, an online pool, or '<offsite>'.")
        return

    default_buckets = retention.get("default") or DEFAULT_RETENTION
    try:
        save_retention(ctx.config, pool, [dict(b) for b in default_buckets])
    except OSError as e:
        show_error(app, f"Failed to create policy for '{pool}':\n{e}")
        return

    if pool not in app._ret_pool_list:
        app._ret_pool_list.append(pool)
        app._ret_combo.append_text(pool)
    idx = app._ret_pool_list.index(pool)
    app._ret_combo.set_active(idx)
    log_msg(f"VERB: Created retention policy for pool: {pool}")

    refresh_prune_pools(app)


def on_retention_remove_policy(app, ctx):
    """Delete the currently-selected pool's retention policy."""
    pool = app._ret_pool
    if pool == "default":
        show_error(app, "The 'default' retention policy cannot be removed.")
        return

    dlg = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.YES_NO,
        text=f"Remove retention policy for pool '{pool}'?",
    )
    dlg.format_secondary_text(
        "The pool will be removed from the Prune list and will fall back to "
        "the default retention policy."
    )
    response = run_dialog(dlg)
    dlg.destroy()
    if response != Gtk.ResponseType.YES:
        return

    retention = get_all_retention(ctx.config)
    if pool in retention:
        del retention[pool]
        try:
            save_config(ctx.config)
        except OSError as e:
            show_error(app, f"Failed to save after removing '{pool}':\n{e}")
            return
        log_msg(f"INFO: Removed retention policy for pool: {pool}")

    if pool in app._ret_pool_list:
        idx = app._ret_pool_list.index(pool)
        app._ret_pool_list.remove(pool)
        app._ret_combo.remove(idx)
    app._ret_original.pop(pool, None)
    app._ret_combo.set_active(0)

    refresh_prune_pools(app)


def on_retention_prune(app, ctx):
    """Prune snapshots for each selected online pool.

    If "Ignore retention policies" is checked, run zfsmassdelsnaps in ignore
    mode instead of zfscleanup, deleting all matching snapshots regardless of
    retention counts.
    """
    app.clear_log_status()
    if not hasattr(app, "_ret_prune_view"):
        log_msg("WARN: Retention page not initialized")
        return
    selection = app._ret_prune_view.get_selection()
    model, paths = selection.get_selected_rows()
    if not paths:
        log_msg("WARN: Select one or more pools in the Prune list")
        return

    label = app._ret_prune_label_entry.get_text().strip()
    if not label:
        show_error(app, "Please enter a snapshot label for the prune operation.")
        return

    selected = {model[p][0] for p in paths}
    # Walk the model in visual order so execution order matches the list.
    pools = [row[0] for row in model if row[0] in selected]

    # Managed-pool scope, defense in depth: the prune list only contains
    # managed pools, but the runner refuses anything else by name too.
    imported = [row.name for row in _imported_pool_rows(ctx)]
    offenders = non_managed_pool_names(pools, ctx.config, imported)
    if offenders:
        for pool in offenders:
            log_msg(f"WARN: Pool '{pool}' is unregistered or offline — skipped")
        pools = [pool for pool in pools if pool not in set(offenders)]

    if not pools:
        log_msg("WARN: No managed pools selected for pruning")
        return

    runner = getattr(app, "retention_runner", None)
    if runner is None:
        log_msg("WARN: Retention runner not available")
        return
    if runner.running:
        log_msg("WARN: A prune operation is already running")
        return

    dryrun = getattr(app, "_dry_run_active", False)

    if dryrun:
        log_msg("INFO: Dry run mode enabled — no changes will be made")

    for pool in pools:
        if not zlm.check(pool, "w"):
            holders = zlm.conflicting_lock_holders(pool, "w")
            detail = f" ({zlm.format_lock_holders(holders)})" if holders else ""
            log_msg(f"WARN: cannot prune {pool}: pool is locked by another operation{detail}")
            return

    ignore_check = getattr(app, "_ret_ignore_retention_check", None)
    ignore = ignore_check.get_active() if ignore_check is not None else False

    steps = []
    if ignore:
        widgets = app._ret_mass_delete_widgets
        includes = widgets["includes"].get_text().strip()
        excludes = widgets["excludes"].get_text().strip()
        startwith = widgets["startwith"].get_text().strip()
        endwith = widgets["endwith"].get_text().strip()
        snapshot_has = widgets["snapshot_has"].get_text().strip()
        releaseholds = "Y" if widgets["releaseholds"].get_active() == 0 else "N"
        allow_off_widget = widgets.get("allow_offline_counterpart")
        allow_offline = (
            "Y" if allow_off_widget is not None and allow_off_widget.get_active() == 0 else "N"
        )

        var_assignments = f"{_dryrun_assignments(dryrun)}"
        var_assignments += 'ignore_retention_policies="Y"; '
        var_assignments += f'releaseholds="{releaseholds}"; '
        if releaseholds == "Y":
            var_assignments += 'releaseholds_tags=("offsite-*"); '
        var_assignments += f'allow_offline_counterpart="{allow_offline}"; '
        var_assignments += f'snapshot_label="{label}"; '
        var_assignments += f'snapshot_has="{snapshot_has}"; '
        if includes:
            items = shlex.split(includes)
            arr = " ".join(f'"{i}"' for i in items)
            var_assignments += f"includes=({arr}); "
        else:
            var_assignments += "includes=(); "
        if excludes:
            items = shlex.split(excludes)
            arr = " ".join(f'"{i}"' for i in items)
            var_assignments += f"excludes=({arr}); "
        else:
            var_assignments += "excludes=(); "
        if startwith:
            var_assignments += f'startwith="{startwith}"; '
        if endwith:
            var_assignments += f'endwith="{endwith}"; '

        pool_list = " ".join(shlex.quote(p) for p in pools)
        bash_cmd = (
            f'source ~/bashinit; bashinit; mydir="{ctx.parent_dir}"; '
            f'source "$mydir/zfsmassdelsnaps"; '
            f"{var_assignments}"
            f"mass_delete_snapshots {pool_list}"
        )
        steps.append(
            BashStep(
                ["bash", "-c", bash_cmd],
                f"Prune {', '.join(pools)} (label={label}, ignore retention)",
                is_rsync=False,
                fatal=False,
            )
        )
    else:
        verb_check = getattr(app, "_ret_verb_check", None)
        retain_verb = "Y" if verb_check is not None and verb_check.get_active() else "N"
        widgets = app._ret_mass_delete_widgets
        releaseholds = "Y" if widgets["releaseholds"].get_active() == 0 else "N"
        for pool in pools:
            bash_cmd = (
                f'source ~/bashinit; bashinit; mydir="{ctx.parent_dir}"; '
                f'source "$mydir/zfscleanup"; '
                f"{_dryrun_assignments(dryrun)}"
                f'autoproceed="Y"; '
                f'releaseholds="{releaseholds}"; '
            )
            if releaseholds == "Y":
                bash_cmd += 'releaseholds_tags=("offsite-*"); '
            bash_cmd += f'retain_verb="{retain_verb}"; cleanup "{pool}" "" "{label}"'
            steps.append(
                BashStep(
                    ["bash", "-c", bash_cmd],
                    f"Prune {pool} (label={label})",
                    is_rsync=False,
                    fatal=False,
                )
            )

    def _on_prune_complete(cancelled=False, rc=None):
        if hasattr(app, "update_action_buttons"):
            app.update_action_buttons("retention")

    runner.set_steps(steps)
    runner.start(on_complete=_on_prune_complete)
    if hasattr(app, "update_action_buttons"):
        app.update_action_buttons("retention")


def on_retention_add_bucket(app, ctx):
    """Add a new retention bucket to the current pool's policy."""
    dlg = Gtk.Dialog(
        title="Add Retention Bucket",
        transient_for=app,
        modal=True,
        destroy_with_parent=True,
    )
    dlg.add_buttons(
        "Cancel",
        Gtk.ResponseType.CANCEL,
        "OK",
        Gtk.ResponseType.OK,
    )
    dlg.set_default_response(Gtk.ResponseType.OK)

    content = dlg.get_content_area()
    content.set_spacing(10)
    content.set_margin_start(10)
    content.set_margin_end(10)
    content.set_margin_top(10)

    label = Gtk.Label(label="Bucket name (single letter, e.g. 'x'):")
    label.set_halign(Gtk.Align.START)
    content.add(label)

    entry = Gtk.Entry()
    entry.set_width_chars(1)
    entry.set_max_length(1)
    entry.set_activates_default(True)
    entry.set_tooltip_text(
        "Single letter naming the new bucket (e.g. 'x'); its row appears in "
        "the policy table, unsaved until Save"
    )
    content.add(entry)

    dlg.show_all()
    response = run_dialog(dlg)
    bucket_name = entry.get_text().strip().lower()
    dlg.destroy()

    if response != Gtk.ResponseType.OK or not bucket_name:
        return

    for row in app._ret_store:
        if row[0] == bucket_name:
            log_msg(f"WARN: Bucket '{bucket_name}' already exists")
            return

    label = BUCKET_LABELS.get(bucket_name, bucket_name.upper())
    app._ret_store.append([bucket_name, label, 0, 0])
    _update_ret_status(app)
    log_msg(f"INFO: Added bucket '{bucket_name}' (unsaved)")


def on_retention_remove_bucket(app, ctx):
    """Remove the selected retention bucket from the current pool's policy."""
    if not hasattr(app, "_ret_view"):
        log_msg("WARN: Select a bucket to remove")
        return
    selection = app._ret_view.get_selection()
    model, tree_iter = selection.get_selected()
    if tree_iter is None:
        log_msg("WARN: Select a bucket to remove")
        return

    bucket_name = model.get_value(tree_iter, 0)
    model.remove(tree_iter)
    _update_ret_status(app)
    log_msg(f"INFO: Removed bucket '{bucket_name}' (unsaved)")


def on_retention_save(app, ctx):
    """Save the current pool's retention policy."""
    _on_ret_save(None, app, ctx)


def on_retention_revert(app, ctx):
    """Revert the current pool's retention policy to last saved state."""
    _on_ret_revert(None, app, ctx)


def is_retention_dirty(app):
    """Return True if there are unsaved changes."""
    if not hasattr(app, "_ret_original"):
        return False
    from retention_page import _is_dirty

    return _is_dirty(app)


def check_retention_dirty(app):
    """Compare current UI state to last-saved state; style dirty buttons."""
    _style_retention_buttons(app, is_retention_dirty(app))
