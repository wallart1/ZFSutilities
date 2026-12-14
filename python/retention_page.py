"""
Retention Policies page — read and write the shared JSON config
(/var/lib/zfsutilities/config.json, under the `retention` key).
"""

import copy
import subprocess

import gi

gi.require_version("Gtk", "3.0")
from config_core import save_config
from feature_config import (
    DEFAULT_RETENTION,
    MASS_DELETE_DEFAULTS,
    get_all_retention,
    get_managed_pool_names,
    get_prune_label,
    get_prune_pools_order,
    get_retention,
    get_retention_mass_delete_config,
    get_retention_verb_messages,
    import_legacy_retention,
    non_managed_pool_names,
    save_prune_label,
    save_prune_pools_order,
    save_retention,
    save_retention_mass_delete_config,
    save_retention_verb_messages,
)
from gi.repository import Gtk
from gui_helpers import (
    add_var_row,
    attach_cell_tooltips,
    bold_label,
    capped_treeview_scroll,
    configure_treeview_column,
    enable_ctrl_click_deselect,
    handle_editing_key_press,
    run_dialog,
    set_button_markup_red,
    set_column_header_tooltip,
    set_page_tab_attention,
    show_error,
    style_expander_label,
    style_var_widgets_nondefault,
    style_widget_value_nondefault,
)
from logging_config import log_msg

# Advanced prune dataset criteria shown in the Advanced expander
MASS_DELETE_VARIABLES = ["includes", "excludes", "startwith", "endwith"]

# One-line tooltips for the mass-delete variable rows, set on both the
# label and the input widget (gui_helpers.add_var_row).
_RETENTION_MASS_DELETE_TOOLTIPS = {
    "includes": "Mass-delete only datasets matching at least one of these patterns; "
    "empty matches all.",
    "excludes": "Never mass-delete datasets matching any of these patterns.",
    "startwith": "Skip everything before the first dataset matching this pattern "
    "(the match is kept).",
    "endwith": "Skip everything after the first dataset matching this pattern (the match is kept).",
    "snapshot_has": "Only snapshots whose full name contains this substring are matched.",
    "releaseholds": (
        "When enabled, only system offsite-* holds are released; "
        "user-added holds are left in place and block deletion. "
        "Applies to both normal prune and ignore-retention prune."
    ),
    "allow_offline_counterpart": (
        "Y = override refusal in ignore-retention mode when deleting a snapshot "
        "whose offsite-* hold counterpart pool is offline (normal prune relies "
        "on Checkagainst receipts and allows deletion). Default N."
    ),
}

# Human-readable bucket labels
BUCKET_LABELS = {
    "d": "Daily",
    "w": "Weekly",
    "m": "Monthly",
    "s": "Offsite",
}


def collect_retention_profile_config(app):
    """Collect prune-relevant settings for a retention profile."""
    label = app._ret_prune_label_entry.get_text().strip() or "dailybackup"
    pools = []
    if hasattr(app, "_ret_prune_view"):
        selection = app._ret_prune_view.get_selection()
        model, paths = selection.get_selected_rows()
        for p in paths:
            pools.append(model[p][0])
    return {"prune_label": label, "prune_pools": pools}


def load_retention_profile_config(app, config):
    """Load a retention profile config into the prune UI."""
    label = config.get("prune_label", "dailybackup")
    app._ret_prune_label_entry.set_text(label)
    app._ret_original_prune_label = label
    if hasattr(app, "_ret_prune_view") and hasattr(app, "_ret_prune_store"):
        selection = app._ret_prune_view.get_selection()
        selection.unselect_all()
        prune_pools = config.get("prune_pools", [])
        for i, row in enumerate(app._ret_prune_store):
            if row[0] in prune_pools:
                selection.select_path(Gtk.TreePath.new_from_indices([i]))
        listed = {row[0] for row in app._ret_prune_store}
        missing = [p for p in prune_pools if p not in listed]
        if missing:
            log_msg(f"WARN: profile pools missing from prune list: {', '.join(missing)}")


def _clear_non_default_policies_on_new_install(app, ctx):
    """On a fresh install, ask before clearing pool-specific policies.

    Pool-specific policies imported from legacy sample files are normally
    unwanted on a fresh install, but they may also be user-created policies
    that should not be destroyed silently.  Present a confirmation dialog
    listing the affected pools and log the bucket details so they can be
    recreated if needed.
    """
    if not getattr(ctx, "is_new_install", False):
        return
    retention = get_all_retention(ctx.config)
    pools_to_clear = [p for p in retention if p != "default"]
    if not pools_to_clear:
        ctx.is_new_install = False
        return

    dlg = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.NONE,
        text="New install — clear pool-specific retention policies?",
    )
    dlg.format_secondary_text(
        "The following pool-specific policies were found. They may have been "
        "imported from legacy sample files.\n\n"
        f"{', '.join(pools_to_clear)}\n\n"
        "Keep them, or clear them and keep only the 'default' policy?"
    )
    dlg.add_button("Keep", Gtk.ResponseType.CANCEL)
    dlg.add_button("Clear", Gtk.ResponseType.YES)
    dlg.set_default_response(Gtk.ResponseType.CANCEL)
    response = run_dialog(dlg)
    dlg.destroy()

    if response != Gtk.ResponseType.YES:
        log_msg(
            "INFO: New install — kept pool-specific retention policies: "
            f"{', '.join(pools_to_clear)}"
        )
        ctx.is_new_install = False
        return

    for pool in pools_to_clear:
        buckets = retention.get(pool, [])
        log_msg(f"INFO: New install — clearing retention policy for '{pool}': {buckets}")
        del retention[pool]

    try:
        save_config(ctx.config)
        log_msg(
            "INFO: New install — cleared pool-specific retention policies: "
            f"{', '.join(pools_to_clear)}"
        )
    except OSError as e:
        log_msg(f"WARN: Could not save cleared retention policies: {e}")
    ctx.is_new_install = False


# ── Page factory ──────────────────────────


def create_retention_page(app, ctx):
    """Build and return the Retention Policies page widget."""
    # Ensure the page can reach the context later (e.g. during refreshes) even
    # if the caller only passed it as an argument.
    app.ctx = ctx
    imported = import_legacy_retention(ctx.config, ctx.parent_dir)
    if imported:
        try:
            save_config(ctx.config)
            log_msg(f"INFO: Imported legacy retention policies into JSON: {', '.join(imported)}")
        except OSError as e:
            log_msg(f"WARN: Could not save imported retention policies: {e}")

    _clear_non_default_policies_on_new_install(app, ctx)

    retention = get_all_retention(ctx.config)
    pool_list = ["default"] + sorted(p for p in retention if p != "default")
    app._ret_pool_list = pool_list
    app._ret_pool = pool_list[0]
    app._ret_original = {}
    app._ret_pending = {}

    scrolled = Gtk.ScrolledWindow()
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    outer.set_margin_start(12)
    outer.set_margin_end(12)
    outer.set_margin_top(10)
    outer.set_margin_bottom(10)
    scrolled.add(outer)
    # NATURAL vscroll policy: both policy tables' capped windows have
    # tiny minimums, and the default MINIMUM policy would crush them at
    # short window heights (dashboard-page idiom).
    viewport = scrolled.get_child()
    if viewport is not None and hasattr(viewport, "set_vscroll_policy"):
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)

    # ── Header ──────────────────────────
    hdr = Gtk.Label()
    hdr.set_markup("<big><b>Retention Policies</b></big>")
    hdr.set_halign(Gtk.Align.START)
    outer.pack_start(hdr, False, False, 0)

    desc = Gtk.Label(
        label="Configure how many snapshots to keep per bucket for the selected pool.\n"
        "Min Age prevents deletion of snapshots younger than N days (0 = no limit)."
    )
    desc.set_halign(Gtk.Align.START)
    desc.set_line_wrap(True)
    outer.pack_start(desc, False, False, 0)

    # ── Pool selector ────────────────────────
    pool_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    pool_box.pack_start(Gtk.Label(label="Pool:"), False, False, 0)

    combo = Gtk.ComboBoxText()
    for p in pool_list:
        combo.append_text(p)
    combo.set_active(0)
    combo.set_tooltip_text("Choose the pool whose retention buckets are edited.")
    pool_box.pack_start(combo, False, False, 0)

    app._ret_pool_label = Gtk.Label()
    app._ret_pool_label.set_halign(Gtk.Align.START)
    pool_box.pack_start(app._ret_pool_label, True, True, 0)

    outer.pack_start(pool_box, False, False, 0)

    # ── Table (TreeView) ───────────────────────
    app._ret_store = Gtk.ListStore(str, str, int, int)

    tv = Gtk.TreeView(model=app._ret_store)
    tv.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    tv.set_reorderable(True)
    enable_ctrl_click_deselect(tv)
    app._ret_view = tv
    app._ui_state.bind_treeview(app._ret_view, "retention_buckets_view")

    r0 = Gtk.CellRendererText()
    r0.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    c0 = Gtk.TreeViewColumn("Bucket", r0, text=0)
    configure_treeview_column(c0, width=70)
    set_column_header_tooltip(
        c0, "Bucket", "The retention bucket's short code (d=daily, w=weekly, m=monthly, s=offsite)."
    )
    tv.append_column(c0)

    r1 = Gtk.CellRendererText()
    r1.set_property("foreground", "gray")
    r1.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    c1 = Gtk.TreeViewColumn("Type", r1, text=1)
    configure_treeview_column(c1, width=60)
    set_column_header_tooltip(
        c1, "Type", "The bucket's full name (Daily, Weekly, Monthly, Offsite)."
    )
    tv.append_column(c1)

    r2 = Gtk.CellRendererSpin()
    r2.set_property("editable", True)
    r2.set_property(
        "adjustment",
        Gtk.Adjustment(value=1, lower=0, upper=9999, step_increment=1, page_increment=10),
    )
    r2.set_property("digits", 0)
    r2.connect("edited", _on_retain_edited, app)
    r2.connect("editing-started", _on_editing_started, tv, 2)
    c2 = Gtk.TreeViewColumn("Retain Count", r2, text=2)
    configure_treeview_column(c2, width=90)
    set_column_header_tooltip(
        c2,
        "Retain Count",
        "How many snapshots in this bucket to keep; click a cell to edit.",
    )
    tv.append_column(c2)
    app._ret_retain_renderer = r2

    r3 = Gtk.CellRendererSpin()
    r3.set_property("editable", True)
    r3.set_property(
        "adjustment",
        Gtk.Adjustment(value=0, lower=0, upper=9999, step_increment=1, page_increment=10),
    )
    r3.set_property("digits", 0)
    r3.connect("edited", _on_minage_edited, app)
    r3.connect("editing-started", _on_editing_started, tv, 3)
    c3 = Gtk.TreeViewColumn("Min Age (days)", r3, text=3)
    configure_treeview_column(c3, width=110)
    set_column_header_tooltip(
        c3,
        "Min Age (days)",
        "Minimum age in days before a snapshot in this bucket may be "
        "deleted; click a cell to edit.",
    )
    tv.append_column(c3)
    app._ret_minage_renderer = r3

    # Cells ellipsize; the shared handler shows the full text on hover. The
    # spin columns' int values fall through the handler's str check.
    attach_cell_tooltips(tv, app._ret_store)

    sw = capped_treeview_scroll(tv)
    outer.pack_start(sw, False, False, 0)

    app._ret_store.connect("row-changed", lambda *_a: _update_ret_status(app))
    app._ret_store.connect("row-inserted", lambda *_a: _update_ret_status(app))
    app._ret_store.connect("row-deleted", lambda *_a: _update_ret_status(app))

    # ── Dirty / warning label ─────────────────────
    app._ret_status_label = Gtk.Label()
    app._ret_status_label.set_halign(Gtk.Align.START)
    app._ret_status_label.set_line_wrap(True)
    outer.pack_start(app._ret_status_label, False, False, 0)

    # ── Prune section ────────────────────────
    outer.pack_start(Gtk.Separator(), False, False, 8)

    prune_hdr = Gtk.Label()
    prune_hdr.set_markup("<b>Prune Snapshots</b>")
    prune_hdr.set_halign(Gtk.Align.START)
    outer.pack_start(prune_hdr, False, False, 0)

    prune_desc = Gtk.Label(
        label="Select one or more online pools that have a retention policy and click "
        "Prune. By default each row runs `zfscleanup <pool> '' <label>`. "
        "Check 'Ignore retention policies' in Advanced options to delete all "
        "matching snapshots instead."
    )
    prune_desc.set_halign(Gtk.Align.START)
    prune_desc.set_line_wrap(True)
    outer.pack_start(prune_desc, False, False, 0)

    # Online pools TreeView (multi-select)
    app._ret_prune_store = Gtk.ListStore(str, str)
    pv = Gtk.TreeView(model=app._ret_prune_store)
    pv.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
    enable_ctrl_click_deselect(pv)
    pv.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    pv.set_reorderable(True)
    app._ret_prune_view = pv
    app._ui_state.bind_treeview(app._ret_prune_view, "retention_prune_view")
    pv.connect("drag-end", _on_prune_drag_end, app)

    rp0 = Gtk.CellRendererText()
    rp0.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    cp0 = Gtk.TreeViewColumn("Pool", rp0, text=0)
    configure_treeview_column(cp0, width=140)
    set_column_header_tooltip(
        cp0,
        "Pool",
        "Online pool with a retention policy; select one or more, then click Prune.",
    )
    pv.append_column(cp0)
    rp1 = Gtk.CellRendererText()
    rp1.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    cp1 = Gtk.TreeViewColumn("Health", rp1, text=1)
    configure_treeview_column(cp1, width=90)
    set_column_header_tooltip(
        cp1,
        "Health",
        "Pool health from zpool list; unregistered and not-imported pools are "
        "omitted from the list.",
    )
    pv.append_column(cp1)

    # Cells ellipsize; the shared handler shows the full text on hover.
    attach_cell_tooltips(pv, app._ret_prune_store)

    psw = capped_treeview_scroll(pv)
    outer.pack_start(psw, False, False, 0)

    # Snapshot label entry for prune
    label_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    label_box.pack_start(Gtk.Label(label="Snapshot label:"), False, False, 0)
    app._ret_prune_label_entry = Gtk.Entry()
    prune_label = get_prune_label(ctx.config)
    app._ret_prune_label_entry.set_text(prune_label)
    app._ret_prune_label_entry.set_width_chars(20)
    app._ret_prune_label_entry.set_tooltip_text(
        "Only snapshots carrying this label are pruned (default: dailybackup)."
    )
    app._ret_prune_label_entry.connect("changed", lambda *_a: _update_ret_status(app))
    app._ret_original_prune_label = prune_label
    label_box.pack_start(app._ret_prune_label_entry, False, False, 0)
    outer.pack_start(label_box, False, False, 0)

    # Verbose retention decisions toggle
    verb_check = Gtk.CheckButton(
        label="Verbose retention decisions (logs why each snapshot is kept)"
    )
    verb_check.set_active(get_retention_verb_messages(ctx.config))
    verb_check.set_tooltip_text("Log why each snapshot is kept or deleted whenever retention runs.")
    app._ret_verb_check = verb_check
    verb_check.connect("toggled", lambda *_a: _update_ret_status(app))
    outer.pack_start(verb_check, False, False, 0)
    app._ret_original_verb = verb_check.get_active()

    # ── Advanced Prune Options ─────────────────────
    advanced_exp = Gtk.Expander()
    advanced_exp.set_label_widget(bold_label("Advanced Prune Options"))
    advanced_exp.set_tooltip_text(
        "Ignore-policies toggle and the pattern-based Mass Delete Filters the prune applies."
    )
    advanced_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    advanced_box.set_margin_start(10)
    advanced_box.set_margin_end(10)
    advanced_box.set_margin_top(5)
    advanced_box.set_margin_bottom(5)
    advanced_exp.add(advanced_box)
    outer.pack_start(advanced_exp, False, False, 0)

    mass_delete_cfg = get_retention_mass_delete_config(ctx.config)
    variables = {
        key: mass_delete_cfg.get(key, MASS_DELETE_DEFAULTS[key]) for key in MASS_DELETE_DEFAULTS
    }
    app._ret_mass_delete_widgets = {}
    app._ret_mass_delete_original = dict(variables)

    ignore_check = Gtk.CheckButton(label="Ignore retention policies")
    ignore_check.set_tooltip_text(
        "When checked, Prune deletes every matching snapshot regardless of "
        "retention counts. The filter fields in the 'Mass Delete Filters' "
        "frame below restrict which snapshots are matched."
    )
    ignore_check.set_active(variables["ignore_retention_policies"])
    app._ret_ignore_retention_check = ignore_check
    advanced_box.pack_start(ignore_check, False, False, 0)

    mode_caption = Gtk.Label()
    mode_caption.set_markup(
        "<i>When checked, Prune deletes every matching snapshot regardless of "
        "retention counts, restricted by the Mass Delete Filters below. "
        "When unchecked, Prune applies each pool's retention policy and only "
        "Release Holds below is used.</i>"
    )
    mode_caption.set_halign(Gtk.Align.START)
    mode_caption.set_line_wrap(True)
    advanced_box.pack_start(mode_caption, False, False, 0)

    danger_frame = Gtk.Frame()
    danger_label = Gtk.Label()
    danger_label.set_markup("<span color='red'><b>Mass Delete Filters - Danger Zone</b></span>")
    danger_label.set_halign(Gtk.Align.START)
    danger_frame.set_label_widget(danger_label)
    app._ret_danger_label = danger_label
    advanced_box.pack_start(danger_frame, False, False, 0)

    danger_grid = Gtk.Grid()
    danger_grid.set_row_spacing(5)
    danger_grid.set_column_spacing(10)
    danger_grid.set_margin_start(10)
    danger_grid.set_margin_end(10)
    danger_grid.set_margin_top(5)
    danger_grid.set_margin_bottom(5)
    danger_frame.add(danger_grid)

    yn_mass_delete = {"releaseholds", "allow_offline_counterpart"}
    row = 0
    for key in MASS_DELETE_VARIABLES:
        add_var_row(
            danger_grid,
            row,
            key,
            variables,
            app._ret_mass_delete_widgets,
            yn_vars=yn_mass_delete,
            tooltip=_RETENTION_MASS_DELETE_TOOLTIPS.get(key),
        )
        row += 1
    for key in ("snapshot_has", "releaseholds", "allow_offline_counterpart"):
        add_var_row(
            danger_grid,
            row,
            key,
            variables,
            app._ret_mass_delete_widgets,
            yn_vars=yn_mass_delete,
            tooltip=_RETENTION_MASS_DELETE_TOOLTIPS.get(key),
        )
        row += 1

    # Connect change handlers so dirty detection updates live.
    for key in list(MASS_DELETE_VARIABLES) + [
        "snapshot_has",
        "releaseholds",
        "allow_offline_counterpart",
    ]:
        widget = app._ret_mass_delete_widgets[key]
        widget.connect("changed", lambda *_a: _update_ret_status(app))

    ignore_check.connect(
        "toggled",
        lambda *_a: (
            _sync_mass_delete_filter_sensitivity(app, app._ret_ignore_retention_check.get_active()),
            _update_ret_status(app),
        ),
    )
    _sync_mass_delete_filter_sensitivity(app, variables["ignore_retention_policies"])

    def _update_advanced_label(*_args):
        non_default = style_var_widgets_nondefault(
            app._ret_mass_delete_widgets, MASS_DELETE_DEFAULTS
        )
        ignore_retention = app._ret_ignore_retention_check.get_active()
        style_widget_value_nondefault(app._ret_ignore_retention_check, ignore_retention)
        if ignore_retention:
            non_default = True
        style_expander_label(advanced_exp, "Advanced Prune Options", non_default)

    app._ret_update_advanced_label = _update_advanced_label
    for _widget in app._ret_mass_delete_widgets.values():
        _widget.connect("changed", _update_advanced_label)
    app._ret_ignore_retention_check.connect("toggled", _update_advanced_label)
    _update_advanced_label()

    reminder = Gtk.Label(label="Results and approval request will appear in the log area.")
    reminder.set_halign(Gtk.Align.START)
    reminder.set_line_wrap(True)
    advanced_box.pack_start(reminder, False, False, 0)

    # ── Wire up pool selector ─────────────────────
    combo.connect("changed", _on_pool_changed, app)
    app._ret_combo = combo

    # Populate online pools list and load initial editor pool
    refresh_prune_pools(app)
    _load_pool_into_store(app, ctx, app._ret_pool_list[0])

    return scrolled


def _imported_pool_rows(ctx):
    """Imported pool rows (any health) via the shared repository.

    Degrades to an empty list with a WARN when `zpool list` fails, matching
    the fail-soft behavior of the other pool listings.
    """
    repo = getattr(ctx, "zfs_repository", None)
    if repo is None:
        return []
    try:
        return list(repo.list_pools())
    except (subprocess.CalledProcessError, FileNotFoundError, OSError) as e:
        log_msg(f"WARN: Error listing pools: {e}")
        return []


def refresh_prune_pools(app):
    """Refresh the prune list with managed pools — registered AND online.

    "Online" is the Pools tab's meaning: imported, whatever the health.
    Unregistered pools never appear here (the Pool Registry is their only
    surface), and registered pools that are not imported are omitted. The
    empty registry lists nothing — unlike bin/zfscleanup, which falls back
    to all online pools when run without a pool argument.

    The order is driven by the persisted ``prune_pools_order`` key, then by
    any in-session reorder, and finally by sorted pool name for newcomers.
    The current multi-selection is preserved for pools that remain in the
    refreshed list.

    Only real pool names are listed. An offsite-candidate pool picks up the
    ``<offsite>`` retention policy automatically at prune time, so it never
    needs a placeholder row of its own.
    """
    if not hasattr(app, "_ret_prune_store") or not hasattr(app, "ctx"):
        return
    imported_rows = _imported_pool_rows(app.ctx)
    health_by_pool = {row.name: row.health for row in imported_rows}
    candidates = set(get_managed_pool_names(app.ctx.config, health_by_pool))

    saved_order = get_prune_pools_order(app.ctx.config)
    current_order = [row[0] for row in app._ret_prune_store if row[0] in candidates]

    # Remember the pools that are currently selected so the selection survives
    # the model clear/rebuild that happens below.
    selected_pools = set()
    if hasattr(app, "_ret_prune_view"):
        selection = app._ret_prune_view.get_selection()
        if selection is not None:
            rows = selection.get_selected_rows()
            # get_selected_rows() always returns a (model, paths) tuple in GTK,
            # but tests that have not configured the mock may receive a
            # MagicMock; treat those as no selection.
            if isinstance(rows, tuple) and len(rows) == 2:
                model, paths = rows
                for p in paths:
                    selected_pools.add(model[p][0])

    new_order = []
    seen = set()

    for pool in saved_order:
        if pool in candidates and pool not in seen:
            new_order.append(pool)
            seen.add(pool)

    for pool in current_order:
        if pool not in seen:
            new_order.append(pool)
            seen.add(pool)

    new_order.extend(sorted(candidates - seen))

    app._ret_prune_store.clear()
    for pool in new_order:
        app._ret_prune_store.append([pool, health_by_pool.get(pool, "ONLINE")])

    # Restore selection for any pools that are still present after the refresh.
    if selected_pools and hasattr(app, "_ret_prune_view"):
        selection = app._ret_prune_view.get_selection()
        if selection is not None:
            for i, pool in enumerate(new_order):
                if pool in selected_pools:
                    selection.select_path(Gtk.TreePath.new_from_indices([i]))


def _on_prune_drag_end(treeview, drag_context, app):
    """Persist the new pool order after a drag-and-drop reorder."""
    if not hasattr(app, "ctx"):
        return
    order = [row[0] for row in app._ret_prune_store]
    if order == get_prune_pools_order(app.ctx.config):
        return
    try:
        save_prune_pools_order(app.ctx.config, order)
    except OSError as e:
        log_msg(f"WARN: Could not save prune pool order: {e}")


# ── Internal helpers ────────────────────────


def _load_pool_into_store(app, ctx, pool, buckets=None):
    # _ret_original must always reflect the on-disk config, not any in-memory
    # pending edits, so that dirty detection works across pool switches.
    original_buckets = get_retention(ctx.config, pool)
    if buckets is None:
        buckets = original_buckets
    app._ret_store.clear()
    for bkt in buckets:
        label = BUCKET_LABELS.get(bkt["name"], bkt["name"])
        app._ret_store.append([bkt["name"], label, bkt["retain"], bkt["minage"]])
    app._ret_pool = pool
    app._ret_original[pool] = copy.deepcopy(original_buckets)
    if hasattr(app, "_ret_pool_label"):
        app._ret_pool_label.set_text(f"Editing retention policy for pool: {pool}")
    _update_ret_status(app)


def _store_to_buckets(app):
    buckets = []
    for row in app._ret_store:
        buckets.append({"name": row[0], "retain": row[2], "minage": row[3]})
    return buckets


def _sync_mass_delete_filter_sensitivity(app, ignore_active):
    """Grey out mass-delete filters that do not apply in the current mode.

    The includes/excludes/startwith/endwith/snapshot_has filters and
    allow_offline_counterpart are only consulted when Ignore retention
    policies is checked, so they are desensitized in normal prune mode to
    make that explicit. Values are preserved across toggles; only editability
    changes. releaseholds applies in both modes, so it stays sensitive.
    """
    widgets = getattr(app, "_ret_mass_delete_widgets", None)
    if not isinstance(widgets, dict):
        return
    for key in list(MASS_DELETE_VARIABLES) + ["snapshot_has"]:
        widgets[key].set_sensitive(ignore_active)
    widgets["releaseholds"].set_sensitive(True)
    if "allow_offline_counterpart" in widgets:
        widgets["allow_offline_counterpart"].set_sensitive(ignore_active)


def _mass_delete_is_dirty(app):
    """Return True if any mass-delete widget differs from the saved config."""
    widgets = getattr(app, "_ret_mass_delete_widgets", None)
    orig = getattr(app, "_ret_mass_delete_original", None)
    if not isinstance(widgets, dict) or not isinstance(orig, dict):
        return False
    for key in MASS_DELETE_VARIABLES:
        if widgets[key].get_text().strip() != orig.get(key, ""):
            return True
    if widgets["snapshot_has"].get_text().strip() != orig.get("snapshot_has", ""):
        return True
    ignore_check = getattr(app, "_ret_ignore_retention_check", None)
    ignore_active = ignore_check.get_active() if ignore_check is not None else False
    if ignore_active != orig.get("ignore_retention_policies", False):
        return True
    # releaseholds applies in both prune modes; allow_offline_counterpart is
    # also persisted across mode toggles so changes are never silently dropped.
    release_val = "Y" if widgets["releaseholds"].get_active() == 0 else "N"
    if release_val != orig.get("releaseholds", "N"):
        return True
    if "allow_offline_counterpart" in widgets:
        allow_off = "Y" if widgets["allow_offline_counterpart"].get_active() == 0 else "N"
        if allow_off != orig.get("allow_offline_counterpart", "N"):
            return True
    return False


def _is_dirty(app):
    if app._ret_prune_label_entry.get_text().strip() != app._ret_original_prune_label:
        return True
    verb_check = getattr(app, "_ret_verb_check", None)
    if verb_check is not None and verb_check.get_active() != app._ret_original_verb:
        return True
    current = _store_to_buckets(app)
    if current != app._ret_original.get(app._ret_pool, []):
        return True
    for pool, pending in app._ret_pending.items():
        if pending != app._ret_original.get(pool, []):
            return True
    return bool(_mass_delete_is_dirty(app))


def _update_ret_status(app):
    # A Min Age on a bucket whose Retain Count is 0 is a setting, not a
    # warning: zfsretain hands that age to delsnap whatever the retain
    # count is, so every snapshot of the bucket is deleted only once it is
    # that old.
    dirty = _is_dirty(app)
    if dirty:
        app._ret_status_label.set_markup("<span foreground='orange'>Unsaved changes.</span>")
    else:
        app._ret_status_label.set_text("")

    # Also update Save button styling
    _style_retention_buttons(app, dirty)


def _style_retention_buttons(app, dirty):
    """Style the Save and Add Profile to Schedule buttons for dirty state."""
    for attr in ("_ret_save_button", "_ret_add_profile_btn"):
        btn = getattr(app, attr, None)
        if btn:
            set_button_markup_red(btn, dirty)
    set_page_tab_attention(app, "retention", "dirty", dirty)


def _on_pool_changed(combo, app):
    pool = combo.get_active_text()
    if not pool:
        return
    ctx = app.ctx
    # Stash the current pool's in-memory bucket values so that edits survive
    # a pool switch and can be saved together later.
    if hasattr(app, "_ret_pool") and app._ret_pool:
        app._ret_pending[app._ret_pool] = _store_to_buckets(app)
    retention = get_all_retention(ctx.config)
    if pool != "default" and pool not in retention:
        response = _ask_create_policy(app, pool)
        if response == Gtk.ResponseType.YES:
            save_retention(ctx.config, pool, DEFAULT_RETENTION)
            log_msg(f"INFO: Created new retention policy for pool: {pool}")
        else:
            idx = (
                app._ret_pool_list.index(app._ret_pool)
                if app._ret_pool in app._ret_pool_list
                else 0
            )
            combo.set_active(idx)
            return
    pending = app._ret_pending.get(pool)
    _load_pool_into_store(app, ctx, pool, buckets=pending)


def _ask_create_policy(app, pool):
    """Ask user whether to create a missing policy entry."""
    dlg = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.NONE,
        text=f"No retention policy exists for pool '{pool}'.",
    )
    dlg.format_secondary_text("Would you like to create one now with default settings?")
    dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
    dlg.add_button("Add Now", Gtk.ResponseType.YES)
    dlg.set_default_response(Gtk.ResponseType.YES)
    response = run_dialog(dlg)
    dlg.destroy()
    return response


def _on_retain_edited(renderer, path, new_text, app):
    try:
        val = int(new_text)
        if val < 0:
            return
    except ValueError:
        return
    app._ret_store[path][2] = val
    _update_ret_status(app)


def _on_minage_edited(renderer, path, new_text, app):
    try:
        val = int(new_text)
        if val < 0:
            return
    except ValueError:
        return
    app._ret_store[path][3] = val
    _update_ret_status(app)


def _on_editing_started(renderer, editable, path, treeview, col_idx):
    """Connect key-press on the editable to handle Tab/Shift+Tab."""
    editable.connect("key-press-event", handle_editing_key_press, treeview, path, col_idx, [2, 3])


def _on_ret_save(btn, app, ctx):
    # Commit any active cell edit so the store reflects the latest value.
    for renderer in (
        getattr(app, "_ret_retain_renderer", None),
        getattr(app, "_ret_minage_renderer", None),
    ):
        if renderer is not None:
            try:
                renderer.stop_editing(False)
            except AttributeError:
                pass

    label = app._ret_prune_label_entry.get_text().strip() or "dailybackup"
    saved_pools = []

    current_buckets = _store_to_buckets(app)

    # Managed-pool scope, save gate: refuse the save while any pool it would
    # write is unregistered or offline. Placeholders ("default",
    # "<offsite>") are config keys, not pools, and pass.
    pools_to_save = set()
    if current_buckets != app._ret_original.get(app._ret_pool, []):
        pools_to_save.add(app._ret_pool)
    for pool, pending in app._ret_pending.items():
        if pending != app._ret_original.get(pool, []):
            pools_to_save.add(pool)
    imported = [row.name for row in _imported_pool_rows(ctx)]
    offenders = non_managed_pool_names(pools_to_save, ctx.config, imported)
    if offenders:
        names = ", ".join(f"'{pool}'" for pool in offenders)
        show_error(
            app,
            f"Cannot save retention policies for {names}: the pool is "
            "unregistered or offline. Register it on the Pools tab, or "
            "remove the policy.",
        )
        return

    # Save the currently visible pool if it differs from the original.
    if current_buckets != app._ret_original.get(app._ret_pool, []):
        try:
            save_retention(ctx.config, app._ret_pool, current_buckets)
        except OSError as e:
            show_error(app, f"Failed to save retention policy for '{app._ret_pool}':\n{e}")
            return
        app._ret_original[app._ret_pool] = copy.deepcopy(current_buckets)
        app._ret_pending.pop(app._ret_pool, None)
        saved_pools.append(app._ret_pool)

    # Save any other pools whose edits are pending in memory.
    for pool, pending in list(app._ret_pending.items()):
        if pending == app._ret_original.get(pool, []):
            app._ret_pending.pop(pool, None)
            continue
        try:
            save_retention(ctx.config, pool, pending)
        except OSError as e:
            show_error(app, f"Failed to save retention policy for '{pool}':\n{e}")
            return
        app._ret_original[pool] = copy.deepcopy(pending)
        app._ret_pending.pop(pool, None)
        saved_pools.append(pool)

    try:
        save_prune_label(ctx.config, label)
    except OSError as e:
        show_error(app, f"Failed to save prune label:\n{e}")
        return
    app._ret_original_prune_label = label

    # Save the verbose retention decisions toggle if it has changed.
    verb_check = getattr(app, "_ret_verb_check", None)
    if verb_check is not None:
        verb_active = verb_check.get_active()
        if verb_active != app._ret_original_verb:
            try:
                save_retention_verb_messages(ctx.config, verb_active)
            except OSError as e:
                show_error(app, f"Failed to save verbose retention setting:\n{e}")
                return
            app._ret_original_verb = verb_active

    # Save mass-delete settings if they have changed.
    widgets = getattr(app, "_ret_mass_delete_widgets", None)
    if isinstance(widgets, dict):
        mass_delete_data = {}
        for key in MASS_DELETE_VARIABLES:
            mass_delete_data[key] = widgets[key].get_text().strip()
        mass_delete_data["snapshot_has"] = widgets["snapshot_has"].get_text().strip()
        mass_delete_data["releaseholds"] = "Y" if widgets["releaseholds"].get_active() == 0 else "N"
        if "allow_offline_counterpart" in widgets:
            mass_delete_data["allow_offline_counterpart"] = (
                "Y" if widgets["allow_offline_counterpart"].get_active() == 0 else "N"
            )
        ignore_check = getattr(app, "_ret_ignore_retention_check", None)
        mass_delete_data["ignore_retention_policies"] = (
            ignore_check.get_active() if ignore_check is not None else False
        )
        if mass_delete_data != app._ret_mass_delete_original:
            try:
                save_retention_mass_delete_config(ctx.config, mass_delete_data)
            except OSError as e:
                show_error(app, f"Failed to save mass delete settings:\n{e}")
                return
            app._ret_mass_delete_original = dict(mass_delete_data)

    if saved_pools:
        if len(saved_pools) == 1:
            log_msg(f"VERB: Retention policy saved for pool: {saved_pools[0]}")
        else:
            log_msg(f"VERB: Retention policies saved for pools: {', '.join(sorted(saved_pools))}")
    _update_ret_status(app)


def _on_ret_revert(btn, app, ctx):
    """Revert all pending retention changes, matching Save's scope."""
    app._ret_prune_label_entry.set_text(app._ret_original_prune_label)
    # Discard pending edits for every pool so Revert undoes what Save would
    # have persisted across the whole page.
    app._ret_pending.clear()
    _load_pool_into_store(app, ctx, app._ret_pool)

    # Revert the verbose retention decisions toggle.
    verb_check = getattr(app, "_ret_verb_check", None)
    if verb_check is not None:
        verb_check.set_active(app._ret_original_verb)

    # Revert mass-delete widgets to the last saved values.
    widgets = getattr(app, "_ret_mass_delete_widgets", None)
    orig = getattr(app, "_ret_mass_delete_original", None)
    if isinstance(widgets, dict) and isinstance(orig, dict):
        for key in MASS_DELETE_VARIABLES:
            widgets[key].set_text(orig.get(key, ""))
        widgets["snapshot_has"].set_text(orig.get("snapshot_has", ""))
        widgets["releaseholds"].set_active(0 if orig.get("releaseholds", "N") == "Y" else 1)
        if "allow_offline_counterpart" in widgets:
            widgets["allow_offline_counterpart"].set_active(
                0 if orig.get("allow_offline_counterpart", "N") == "Y" else 1
            )
        ignore_check = getattr(app, "_ret_ignore_retention_check", None)
        if ignore_check is not None:
            ignore_check.set_active(orig.get("ignore_retention_policies", False))
        _sync_mass_delete_filter_sensitivity(app, orig.get("ignore_retention_policies", False))
