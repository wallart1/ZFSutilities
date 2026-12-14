"""
Pools tab UI — the pool registry and live status are edited in a single table.

The pool list is stored in the JSON config (see backup_config.get_pools).
Rows represent either a registered pool (from app.known_pools) or an
unregistered pool (online but not in the registry). Only registered rows are
editable and removable.
"""

import re
import subprocess

import gi

gi.require_version("Gtk", "3.0")
from feature_config import (
    get_managed_pool_names,
    get_offsite_candidate_names,
    get_pool_names,
    get_pools,
    get_scrub_manager_config,
    save_scrub_manager_config,
)
from gi.repository import GLib, Gtk, Pango
from gui_helpers import (
    append_treeview_copy_items,
    attach_cell_tooltips,
    capped_treeview_scroll,
    configure_treeview_column,
    enable_ctrl_click_deselect,
    set_button_markup_red,
    set_column_header_tooltip,
    set_monospace_font,
    set_page_tab_attention,
    setup_row_scroll,
)
from logging_config import log_msg
from scrub_manager import (
    ScrubQueue,
    ScrubState,
    get_all_pool_scrub_states,
    sync_system_scrub_for_pools,
)
from zfs_repository import ImportablePoolCache

# ListStore columns:
#   0 name, 1 health, 2 size, 3 alloc, 4 free, 5 freeing,
#   6 ckpoint, 7 frag, 8 cap, 9 status_flag ("registered" / "unregistered"),
#  10 offsite_candidate (bool), 11 errors_summary (str)
(
    COL_NAME,
    COL_HEALTH,
    COL_SIZE,
    COL_ALLOC,
    COL_FREE,
    COL_FREEING,
    COL_CKPOINT,
    COL_FRAG,
    COL_CAP,
    COL_FLAG,
    COL_OFFSITE,
    COL_ERRORS,
) = range(12)

FLAG_REGISTERED = "registered"
FLAG_UNREGISTERED = "unregistered"


# ---------------------------------------------------------------------------
# Sort helpers
# ---------------------------------------------------------------------------

# Regex: ^([\d.]+)\s*([TGMKB]?)
# Purpose: Parse zpool size strings (e.g. "1.5T", "500G", "-") into numeric + unit parts.
# Group 1: numeric value   e.g. "1.5", "500"
# Group 2: unit suffix     e.g. "T", "G", "M", "K", "B", or "" (bytes)
# Examples:
#   "1.5T"  -> match (1.5, T)
#   "500G"  -> match (500, G)
#   "-"     -> no match (handled separately)
_SIZE_RE = re.compile(r"^([\d.]+)\s*([TGMKB]?)", re.IGNORECASE)


def _parse_size(val):
    """Convert zpool list size strings to a comparable integer."""
    if val == "-":
        return -1
    m = _SIZE_RE.match(str(val).strip())
    if not m:
        return 0
    num = float(m.group(1))
    suffix = m.group(2).upper()
    multipliers = {
        "T": 1024**4,
        "G": 1024**3,
        "M": 1024**2,
        "K": 1024,
        "B": 1,
        "": 1,
    }
    return int(num * multipliers.get(suffix, 1))


def _parse_percent(val):
    """Convert percentage strings like '15%' to a comparable float."""
    if val == "-" or val == "":
        return -1
    try:
        return float(str(val).rstrip("%"))
    except ValueError:
        return -1


def _numeric_sort_func(model, iter1, iter2, col_idx):
    """GtkTreeIterCompareFunc for size columns."""
    a = _parse_size(model.get_value(iter1, col_idx))
    b = _parse_size(model.get_value(iter2, col_idx))
    return (a > b) - (a < b)


def _percent_sort_func(model, iter1, iter2, col_idx):
    """GtkTreeIterCompareFunc for percentage columns."""
    a = _parse_percent(model.get_value(iter1, col_idx))
    b = _parse_percent(model.get_value(iter2, col_idx))
    return (a > b) - (a < b)


# ---------------------------------------------------------------------------
# Page builder
# ---------------------------------------------------------------------------


def create_pools_page(app):
    """Build and return the full Pools tab widget."""
    app.known_pools = list(get_pools(app.config))
    app._pools_saved_state = list(app.known_pools)
    app.pools_dirty = False

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.set_margin_start(10)
    box.set_margin_end(10)
    box.set_margin_top(10)
    box.set_margin_bottom(10)

    # Title
    title_label = Gtk.Label()
    title_label.set_markup("<big><b>Pool Registry</b></big>")
    title_label.set_halign(Gtk.Align.START)
    # --- Top section: Pool Registry ---
    top_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

    top_box.pack_start(title_label, False, False, 0)

    desc_label = Gtk.Label(
        label="Authoritative list of known pools, compared with live status. "
        "Pools in red are online but not added."
    )
    desc_label.set_halign(Gtk.Align.START)
    desc_label.set_line_wrap(True)
    desc_label.set_selectable(True)
    top_box.pack_start(desc_label, False, False, 0)

    top_box.pack_start(Gtk.Separator(), False, False, 0)

    # Pool table
    app.pool_store = Gtk.ListStore(str, str, str, str, str, str, str, str, str, str, bool, str)
    app.pool_view = Gtk.TreeView(model=app.pool_store)
    app.pool_view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    app.pool_view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
    enable_ctrl_click_deselect(app.pool_view)

    # Pool name — colored by registration state
    name_renderer = Gtk.CellRendererText()
    name_renderer.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    name_col = Gtk.TreeViewColumn("Pool", name_renderer, text=COL_NAME)
    name_col.set_cell_data_func(name_renderer, _pool_name_cell_func)
    configure_treeview_column(name_col, width=120)
    set_column_header_tooltip(
        name_col,
        "Pool",
        "Pool name; registered pools are compared with live status. Click to sort.",
    )
    name_col.set_clickable(True)
    name_col.connect("clicked", _on_pool_column_clicked, app, COL_NAME)
    app.pool_view.append_column(name_col)

    # Offsite candidate checkbox (registered pools only)
    offsite_renderer = Gtk.CellRendererToggle()
    offsite_renderer.connect("toggled", _on_offsite_toggled, app)
    offsite_col = Gtk.TreeViewColumn("Offsite", offsite_renderer, active=COL_OFFSITE)
    offsite_col.set_cell_data_func(offsite_renderer, _pool_offsite_cell_func)
    configure_treeview_column(offsite_col, width=55)
    set_column_header_tooltip(
        offsite_col,
        "Offsite",
        "Mark this registered pool as an offsite candidate; <offsite> "
        "tokens in offsite steps and the retention prune expand to it.",
    )
    app.pool_view.append_column(offsite_col)

    # Health — replaces the removed Status column at position 1
    health_renderer = Gtk.CellRendererText()
    health_renderer.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    health_col = Gtk.TreeViewColumn("Health", health_renderer, text=COL_HEALTH)
    health_col.set_cell_data_func(health_renderer, _pool_health_cell_func)
    configure_treeview_column(health_col, width=80)
    set_column_header_tooltip(
        health_col,
        "Health",
        "Live health from zpool list (ONLINE, DEGRADED, IMPORTABLE, OFFLINE). Click to sort.",
    )
    health_col.set_clickable(True)
    health_col.connect("clicked", _on_pool_column_clicked, app, COL_HEALTH)
    app.pool_view.append_column(health_col)

    # Errors summary from zpool status
    errors_renderer = Gtk.CellRendererText()
    errors_renderer.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    errors_col = Gtk.TreeViewColumn("Errors", errors_renderer, text=COL_ERRORS)
    errors_col.set_cell_data_func(errors_renderer, _pool_errors_cell_func)
    configure_treeview_column(errors_col, width=120)
    set_column_header_tooltip(
        errors_col,
        "Errors",
        "Error summary from zpool status: 'No errors' or the read/write/cksum errors found.",
    )
    app.pool_view.append_column(errors_col)

    # Numeric columns — narrower, right-aligned headings and cells
    numeric_cols = [
        ("Size", COL_SIZE, 55, "Total pool capacity. Click to sort."),
        ("Alloc", COL_ALLOC, 55, "Allocated space. Click to sort."),
        ("Free", COL_FREE, 55, "Free space. Click to sort."),
        ("Freeing", COL_FREEING, 50, "Space being freed by destroyed datasets. Click to sort."),
        ("Ckpoint", COL_CKPOINT, 50, "Space held by a pool checkpoint. Click to sort."),
        ("Frag", COL_FRAG, 45, "Fragmentation percentage. Click to sort."),
        ("Cap", COL_CAP, 45, "Capacity used, in percent. Click to sort."),
    ]
    for title, col_idx, width, header_tip in numeric_cols:
        renderer = Gtk.CellRendererText()
        renderer.set_property("xalign", 1.0)
        renderer.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
        col = Gtk.TreeViewColumn(title, renderer, text=col_idx)
        col.set_alignment(1.0)  # right-align the header
        configure_treeview_column(col, width=width)
        # The custom header label replaces the column-button text, so the
        # right alignment is mirrored on it.
        set_column_header_tooltip(col, title, header_tip, xalign=1.0)
        col.set_clickable(True)
        col.connect("clicked", _on_pool_column_clicked, app, col_idx)
        if col_idx in (COL_FRAG, COL_CAP):
            app.pool_store.set_sort_func(col_idx, _percent_sort_func, col_idx)
        else:
            app.pool_store.set_sort_func(col_idx, _numeric_sort_func, col_idx)
        app.pool_view.append_column(col)

    # Cells ellipsize; the shared handler shows the full text on hover. The
    # registry's visible order (Name, Offsite, Health, Errors, numeric) does
    # not follow the store layout, so a column_map routes each visible
    # position to its store column; the Offsite toggle's bool falls through.
    attach_cell_tooltips(
        app.pool_view,
        app.pool_store,
        column_map=[
            COL_NAME,
            COL_OFFSITE,
            COL_HEALTH,
            COL_ERRORS,
            COL_SIZE,
            COL_ALLOC,
            COL_FREE,
            COL_FREEING,
            COL_CKPOINT,
            COL_FRAG,
            COL_CAP,
        ],
    )

    # Right-click context menu (Copy + Send details to log)
    app.pool_view.connect("button-press-event", _on_pool_button_press, app)
    app._ui_state.bind_treeview(app.pool_view, "pools_pool_view")

    # Enable drag-and-drop reordering; disable while sorted
    app.pool_view.set_reorderable(True)
    app.pool_store.connect("sort-column-changed", _on_pools_sort_column_changed, app)
    app.pool_view.connect("drag-end", _on_pools_drag_end, app)
    app.pool_view.get_selection().connect("changed", _on_pool_selection_changed, app)

    # Paned child: expand stays on (the divider governs), the window's
    # natural request sizes the initial divider.
    scrolled = capped_treeview_scroll(app.pool_view)
    setup_row_scroll(scrolled, app.pool_view)
    # Non-expanding: the table is only as tall as its rows (up to the
    # 20-row cap); taller panes keep the blank below instead of stretching
    # the window past the cap.
    top_box.pack_start(scrolled, False, False, 0)

    # Summary + dirty indicator
    app.pool_summary_label = Gtk.Label()
    app.pool_summary_label.set_halign(Gtk.Align.START)
    top_box.pack_start(app.pool_summary_label, False, False, 0)

    app.pools_dirty_label = Gtk.Label()
    app.pools_dirty_label.set_halign(Gtk.Align.START)
    top_box.pack_start(app.pools_dirty_label, False, False, 0)

    # Track offsite candidates for comparison during refresh
    app._offsite_candidates = set(get_offsite_candidate_names(app.config))

    # Cache importable-pool scan results so the table stays responsive
    app._importable_pool_cache = ImportablePoolCache(app.ctx.zfs_repository)

    # Load status data
    refresh_pools_page(app)

    # --- Bottom section: Scrub Manager ---
    bottom_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

    scrub_title = Gtk.Label()
    scrub_title.set_markup("<big><b>Scrub Manager</b></big>")
    scrub_title.set_halign(Gtk.Align.START)
    bottom_box.pack_start(scrub_title, False, False, 0)

    # Controls — stacked vertically so the window can shrink narrow
    controls_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    controls_box.set_halign(Gtk.Align.START)

    scrub_cfg = get_scrub_manager_config(app.config)

    # Row 1: Simultaneous scrubs
    sim_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    sim_box.pack_start(Gtk.Label(label="Simultaneous scrubs:"), False, False, 0)
    app._scrub_sim_spin = Gtk.SpinButton()
    app._scrub_sim_spin.set_range(1, 10)
    app._scrub_sim_spin.set_increments(1, 1)
    app._scrub_sim_spin.set_value(scrub_cfg.get("simultaneous", 1))
    app._scrub_sim_spin.connect("value-changed", _on_scrub_sim_changed, app)
    app._scrub_sim_spin.set_tooltip_text(
        "How many scrubs may run at once across pools (1-10); pending pools wait for a free slot."
    )
    sim_box.pack_start(app._scrub_sim_spin, False, False, 0)
    controls_box.pack_start(sim_box, False, False, 0)

    # Row 2: Refresh interval
    ref_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    ref_box.pack_start(Gtk.Label(label="Refresh every (s):"), False, False, 0)
    app._scrub_ref_spin = Gtk.SpinButton()
    app._scrub_ref_spin.set_range(1, 300)
    app._scrub_ref_spin.set_increments(1, 10)
    app._scrub_ref_spin.set_value(scrub_cfg.get("refresh_seconds", 10))
    app._scrub_ref_spin.connect("value-changed", _on_scrub_ref_changed, app)
    app._scrub_ref_spin.set_tooltip_text("Seconds between scrub-table refreshes (1-300).")
    ref_box.pack_start(app._scrub_ref_spin, False, False, 0)
    controls_box.pack_start(ref_box, False, False, 0)

    # Row 3: Checkbuttons
    check_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    app._scrub_weekly_check = Gtk.CheckButton(label="System weekly scrub")
    app._scrub_weekly_check.set_active(scrub_cfg.get("system_scrub_weekly", False))
    app._scrub_weekly_check.set_tooltip_text(
        "Install the system-level weekly scrub schedule for every known pool."
    )
    app._scrub_weekly_check.connect("toggled", _on_scrub_weekly_toggled, app)
    check_box.pack_start(app._scrub_weekly_check, False, False, 0)

    app._scrub_monthly_check = Gtk.CheckButton(label="System monthly scrub")
    app._scrub_monthly_check.set_active(scrub_cfg.get("system_scrub_monthly", False))
    app._scrub_monthly_check.set_tooltip_text(
        "Install the system-level monthly scrub schedule for every known pool."
    )
    app._scrub_monthly_check.connect("toggled", _on_scrub_monthly_toggled, app)
    check_box.pack_start(app._scrub_monthly_check, False, False, 0)
    controls_box.pack_start(check_box, False, False, 0)

    bottom_box.pack_start(controls_box, False, False, 0)

    # Scrub summary label
    app.scrub_summary_label = Gtk.Label()
    app.scrub_summary_label.set_halign(Gtk.Align.START)
    bottom_box.pack_start(app.scrub_summary_label, False, False, 0)

    # Scrub table
    app.scrub_store = Gtk.ListStore(str, str, str, str, str)
    app.scrub_view = Gtk.TreeView(model=app.scrub_store)
    app.scrub_view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    app.scrub_view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
    enable_ctrl_click_deselect(app.scrub_view)

    for col_idx, title_text, width, header_tip in [
        (0, "Pool", 90, "Pool this row tracks, in scrub priority order (drag rows to reorder)."),
        (1, "Status", 70, "Scrub state: none, pending, scrubbing, paused, or finished."),
        (2, "Progress", 65, "Percent of the scrub completed; '-' when not scanning."),
        (3, "As Of", 130, "When this scrub status was last observed."),
        (4, "Scan Line", 150, "Additional information ZFS reports about the scan."),
    ]:
        r = Gtk.CellRendererText()
        r.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
        if col_idx == 3:
            set_monospace_font(r)
        col = Gtk.TreeViewColumn(title_text, r, text=col_idx)
        configure_treeview_column(col, width=width)
        set_column_header_tooltip(col, title_text, header_tip)
        app.scrub_view.append_column(col)

    app.enable_treeview_copy(app.scrub_view)
    # Cells ellipsize; the shared handler shows the full text on hover.
    attach_cell_tooltips(app.scrub_view, app.scrub_store)
    app._ui_state.bind_treeview(app.scrub_view, "pools_scrub_view")
    app.scrub_view.get_selection().connect("changed", _on_scrub_selection_changed, app)

    # Enable drag-and-drop reordering for scrub priority; disable while sorted
    app.scrub_view.set_reorderable(True)
    app.scrub_store.connect("sort-column-changed", _on_scrub_sort_column_changed, app)
    app.scrub_view.connect("drag-end", _on_scrub_drag_end, app)

    # Paned child: expand stays on (the divider governs), the window's
    # natural request sizes the initial divider.
    scrub_scrolled = capped_treeview_scroll(app.scrub_view)
    setup_row_scroll(scrub_scrolled, app.scrub_view)
    # Non-expanding: the queue window is only as tall as the queue (up to
    # the 20-row cap) and never stretches past it — longer queues scroll
    # inside the window.
    bottom_box.pack_start(scrub_scrolled, False, False, 0)

    # Initialize scrub queue. The registry callable keeps external-scrub
    # adoption gated to registered pools (managed-pool scope).
    app.scrub_queue = ScrubQueue(
        target=int(scrub_cfg.get("simultaneous", 1)),
        registered_names=lambda: get_pool_names(app.config),
    )

    # --- Paned divider ---
    paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
    paned.pack1(top_box, True, False)
    paned.pack2(bottom_box, True, False)
    app._ui_state.bind_paned(paned, "pools_paned")

    # GTK's unset-position default hands pane 1 over half the window,
    # stretching the pool table's window far beyond its rows (probed under
    # Xvfb: divider 400 of 700 for a 3-row top pane). Default the divider
    # to the top pane's natural height once — after bind_paned's idle has
    # had its chance to restore a saved position, which wins when present.
    def _default_divider_position():
        if not paned.get_property("position-set"):
            _min_height, top_natural = top_box.get_preferred_height()
            paned.set_position(top_natural)
        return False

    GLib.idle_add(_default_divider_position)
    box.pack_start(paned, True, True, 0)

    # Wrap the page so the whole tab scrolls vertically on short windows:
    # the paned's panes keep their natural heights instead of crushing the
    # tables to their minimums.
    scrolled = Gtk.ScrolledWindow()
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scrolled.add(box)
    # NATURAL vscroll policy: both tables' capped windows have tiny
    # minimums, and the default MINIMUM policy would clamp the page to the
    # window height and shrink-crush them (dashboard-page idiom).
    viewport = scrolled.get_child()
    if viewport is not None and hasattr(viewport, "set_vscroll_policy"):
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
    return scrolled


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------


def _importable_pool_names(app):
    """Return the cached set of importable pool names, refreshing in background."""
    cache = getattr(app, "_importable_pool_cache", None)
    if cache is None:
        return set()
    return cache.get(callback=_make_importable_refresh_callback(app))


def _make_importable_refresh_callback(app):
    """Return a callback that refreshes the Pools page when the scan finishes."""

    def _callback():
        # The cache worker thread calls this; schedule UI work on the GTK main thread.
        GLib.idle_add(_refresh_pools_page_if_visible, app)

    return _callback


def _refresh_pools_page_if_visible(app):
    """Refresh the Pools page only if it is the active tab."""
    if app.stack.get_visible_child_name() == "pools":
        refresh_pools_page(app)
    return False


def on_pools_refresh(app):
    """Manual refresh: invalidate the importable cache and redraw the table."""
    cache = getattr(app, "_importable_pool_cache", None)
    if cache is not None:
        cache.invalidate()
    refresh_pools_page(app)


def refresh_pools_page(app):
    """Refresh the table from zpool list, preserving the known-pool order."""
    # Preserve multi-selection by pool name
    selection = app.pool_view.get_selection()
    model_sel, pathlist = selection.get_selected_rows()
    selected_names = set()
    if model_sel:
        for path in pathlist:
            tree_iter = model_sel.get_iter(path)
            selected_names.add(model_sel.get_value(tree_iter, COL_NAME))

    app.pool_store.clear()

    try:
        online_pools = {row["name"]: row for row in app.ctx.zfs_repository.list_pools_full()}
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Error running zpool list: {e}")
        online_pools = {}

    importable_names = _importable_pool_names(app)
    online_count = 0
    offline_count = 0
    importable_registered_count = 0

    known_names = {p["name"] for p in app.known_pools}

    for pool in app.known_pools:
        pool_name = pool["name"]
        is_candidate = pool.get("offsite_candidate", False)
        if pool_name in online_pools:
            p = online_pools[pool_name]
            errors_summary = _errors_summary_for_pool(pool_name, app)
            app.pool_store.append(
                [
                    pool_name,
                    p["health"],
                    p["size"],
                    p["alloc"],
                    p["free"],
                    p["freeing"],
                    p["ckpoint"],
                    p["frag"],
                    p["cap"],
                    FLAG_REGISTERED,
                    is_candidate,
                    errors_summary,
                ]
            )
            online_count += 1
        elif pool_name in importable_names:
            app.pool_store.append(
                [
                    pool_name,
                    "IMPORTABLE",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    FLAG_REGISTERED,
                    is_candidate,
                    "—",
                ]
            )
            importable_registered_count += 1
        else:
            app.pool_store.append(
                [
                    pool_name,
                    "OFFLINE",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    FLAG_REGISTERED,
                    is_candidate,
                    "—",
                ]
            )
            offline_count += 1

    # Unregistered pools (online but not in the registry)
    for pool_name, p in online_pools.items():
        if pool_name not in known_names:
            errors_summary = _errors_summary_for_pool(pool_name, app)
            app.pool_store.append(
                [
                    pool_name,
                    p["health"],
                    p["size"],
                    p["alloc"],
                    p["free"],
                    p["freeing"],
                    p["ckpoint"],
                    p["frag"],
                    p["cap"],
                    FLAG_UNREGISTERED,
                    False,
                    errors_summary,
                ]
            )
            log_msg(f"VERB: Pool '{pool_name}' is online but not in the pool registry")

    # Unregistered importable pools (present but not imported or registered)
    unregistered_importable = importable_names - known_names - set(online_pools.keys())
    for pool_name in sorted(unregistered_importable):
        app.pool_store.append(
            [
                pool_name,
                "IMPORTABLE",
                "-",
                "-",
                "-",
                "-",
                "-",
                "-",
                "-",
                FLAG_UNREGISTERED,
                False,
                "—",
            ]
        )
        log_msg(f"VERB: Pool '{pool_name}' is importable but not in the pool registry")

    total = len(app.known_pools)
    summary = (
        f"{total} registered pools: {online_count} online, {offline_count} offline, "
        f"{importable_registered_count} importable"
    )
    if unregistered_importable:
        summary += f"; {len(unregistered_importable)} unregistered importable"
    app.pool_summary_label.set_text(summary)
    _update_pools_dirty_indicator(app)

    # Restore multi-selection
    if selected_names:
        tree_iter = app.pool_store.get_iter_first()
        while tree_iter:
            name = app.pool_store.get_value(tree_iter, COL_NAME)
            if name in selected_names:
                path = app.pool_store.get_path(tree_iter)
                selection.select_path(path)
            tree_iter = app.pool_store.iter_next(tree_iter)

    update_pools_button_sensitivity(app)


# ---------------------------------------------------------------------------
# Cell data functions
# ---------------------------------------------------------------------------


def _pool_offsite_cell_func(column, renderer, model, tree_iter, data=None):
    """Enable the Offsite checkbox only for registered pools."""
    flag = model.get_value(tree_iter, COL_FLAG)
    renderer.set_property("activatable", flag == FLAG_REGISTERED)


def _pool_name_cell_func(column, renderer, model, tree_iter, data=None):
    """Color the Pool column by registration state."""
    flag = model.get_value(tree_iter, COL_FLAG)
    health = model.get_value(tree_iter, COL_HEALTH)
    if flag == FLAG_UNREGISTERED:
        renderer.set_property("foreground", "#F44336")  # red
        renderer.set_property("weight", Pango.Weight.BOLD)
    elif health == "OFFLINE":
        renderer.set_property("foreground", "#FF9800")  # orange
        renderer.set_property("weight", Pango.Weight.NORMAL)
    else:
        renderer.set_property("foreground", None)
        renderer.set_property("weight", Pango.Weight.NORMAL)


def _pool_health_cell_func(column, renderer, model, tree_iter, data=None):
    """Color the Health column based on value."""
    health = model.get_value(tree_iter, COL_HEALTH)
    if health == "ONLINE":
        renderer.set_property("foreground", "#4CAF50")
        renderer.set_property("weight", Pango.Weight.BOLD)
    elif health == "DEGRADED":
        renderer.set_property("foreground", "#FF9800")
        renderer.set_property("weight", Pango.Weight.BOLD)
    elif health == "OFFLINE":
        renderer.set_property("foreground", "#FF9800")
        renderer.set_property("weight", Pango.Weight.NORMAL)
    elif health == "IMPORTABLE":
        renderer.set_property("foreground", "#2196F3")
        renderer.set_property("weight", Pango.Weight.BOLD)
    elif health != "-":
        renderer.set_property("foreground", "#F44336")
        renderer.set_property("weight", Pango.Weight.BOLD)
    else:
        renderer.set_property("foreground", None)
        renderer.set_property("weight", Pango.Weight.NORMAL)


def _errors_summary_for_pool(pool_name, app):
    """Return a short error summary string for *pool_name* from zpool status.

    Returns "No errors" when there are no errors, an error summary when there
    are, and "—" when status cannot be fetched.
    """
    try:
        errors = app.ctx.zfs_repository.pool_status_errors(pool_name)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "—"
    if errors.get("has_errors"):
        return errors.get("errors_summary", "unknown error")
    return "No errors"


def _pool_errors_cell_func(column, renderer, model, tree_iter, data=None):
    """Color the Errors column based on value."""
    errors_summary = model.get_value(tree_iter, COL_ERRORS)
    if errors_summary in (None, "", "—"):
        renderer.set_property("foreground", None)
        renderer.set_property("weight", Pango.Weight.NORMAL)
    elif errors_summary == "No errors":
        renderer.set_property("foreground", "#4CAF50")
        renderer.set_property("weight", Pango.Weight.NORMAL)
    else:
        renderer.set_property("foreground", "#F44336")
        renderer.set_property("weight", Pango.Weight.BOLD)


# ---------------------------------------------------------------------------
# Sorting / DND handlers
# ---------------------------------------------------------------------------


def _on_pool_column_clicked(col, app, col_idx):
    """Cycle sort state: ascending → descending → unsorted."""
    current_col, current_order = app.pool_store.get_sort_column_id()

    # Clear sort indicators on all columns
    for c in app.pool_view.get_columns():
        c.set_sort_indicator(False)

    if current_col == col_idx and current_order == Gtk.SortType.ASCENDING:
        # Ascending → descending
        app.pool_store.set_sort_column_id(col_idx, Gtk.SortType.DESCENDING)
        col.set_sort_indicator(True)
        col.set_sort_order(Gtk.SortType.DESCENDING)
    elif current_col == col_idx and current_order == Gtk.SortType.DESCENDING:
        # Descending → unsorted
        app.pool_store.set_sort_column_id(
            Gtk.TREE_SORTABLE_UNSORTED_SORT_COLUMN_ID, Gtk.SortType.ASCENDING
        )
        col.set_sort_indicator(False)
    else:
        # Unsorted or different column → ascending
        app.pool_store.set_sort_column_id(col_idx, Gtk.SortType.ASCENDING)
        col.set_sort_indicator(True)
        col.set_sort_order(Gtk.SortType.ASCENDING)


def _on_pools_sort_column_changed(model, app):
    """Disable DND while the model is sorted; re-enable when unsorted."""
    sort_col_id, _order = model.get_sort_column_id()
    app.pool_view.set_reorderable(sort_col_id is None)


def _on_scrub_sort_column_changed(model, app):
    """Disable scrub DND while the model is sorted; re-enable when unsorted."""
    sort_col_id, _order = model.get_sort_column_id()
    app.scrub_view.set_reorderable(sort_col_id is None)


def _on_scrub_drag_end(treeview, drag_context, app):
    """After a DND reorder, persist the new scrub priority order."""
    model = treeview.get_model()
    new_order = []
    tree_iter = model.get_iter_first()
    while tree_iter:
        name = model.get_value(tree_iter, 0)
        if name:
            new_order.append(name)
        tree_iter = model.iter_next(tree_iter)

    if new_order == app.scrub_queue.order:
        return

    # Preserve selection after the refresh that follows set_order
    selection = treeview.get_selection()
    selected_pools = []
    model_sel, pathlist = selection.get_selected_rows()
    for path in pathlist:
        sel_iter = model_sel.get_iter(path)
        if sel_iter:
            selected_pools.append(model_sel.get_value(sel_iter, 0))

    app.scrub_queue.set_order(new_order)
    refresh_scrub_table(app)

    for pool_name in selected_pools:
        _select_pool_by_name(treeview, pool_name)


def _select_pool_by_name(treeview, pool_name):
    """Select the row matching *pool_name* and scroll it into view."""
    model = treeview.get_model()
    tree_iter = model.get_iter_first()
    while tree_iter:
        if model.get_value(tree_iter, COL_NAME) == pool_name:
            path = model.get_path(tree_iter)
            treeview.get_selection().select_path(path)
            treeview.scroll_to_cell(path, None, False, 0.0, 0.0)
            break
        tree_iter = model.iter_next(tree_iter)


def _on_pools_drag_end(treeview, drag_context, app):
    """After a DND reorder, rebuild known_pools from the store order."""
    model = treeview.get_model()
    new_order = []
    name_to_pool = {p["name"]: p for p in app.known_pools}
    tree_iter = model.get_iter_first()
    while tree_iter:
        flag = model.get_value(tree_iter, COL_FLAG)
        if flag == FLAG_REGISTERED:
            name = model.get_value(tree_iter, COL_NAME)
            new_order.append(name_to_pool.get(name, {"name": name}))
        tree_iter = model.iter_next(tree_iter)

    if new_order == app.known_pools:
        return

    # Preserve selection (pool_view is MULTIPLE)
    selection = treeview.get_selection()
    selected_pools = []
    model_sel, pathlist = selection.get_selected_rows()
    for path in pathlist:
        sel_iter = model_sel.get_iter(path)
        if sel_iter:
            selected_pools.append(model_sel.get_value(sel_iter, COL_NAME))

    app.known_pools = new_order
    refresh_pools_page(app)

    for pool_name in selected_pools:
        _select_pool_by_name(treeview, pool_name)


def _on_offsite_toggled(renderer, path, app):
    """Toggle the offsite_candidate flag for a registered pool."""
    tree_iter = app.pool_store.get_iter(path)
    if not tree_iter:
        return
    flag = app.pool_store.get_value(tree_iter, COL_FLAG)
    if flag != FLAG_REGISTERED:
        return
    name = app.pool_store.get_value(tree_iter, COL_NAME)
    old_value = app.pool_store.get_value(tree_iter, COL_OFFSITE)
    new_value = not old_value
    app.pool_store.set_value(tree_iter, COL_OFFSITE, new_value)

    for pool in app.known_pools:
        if pool["name"] == name:
            pool["offsite_candidate"] = new_value
            break

    _update_pools_dirty_indicator(app)


# ---------------------------------------------------------------------------
# Edit + dirty state
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Scrub Manager refresh + controls
# ---------------------------------------------------------------------------


def refresh_scrub_table(app):
    """Update the scrub table with current zpool status, managed pools only.

    Uses a flicker-free strategy: update existing rows in-place, and only
    add/remove rows when the pool list changes. The table lists registered
    (managed) pools — the registry table above is the only surface where
    unregistered pools appear.
    """
    queue = app.scrub_queue

    # Pick up queue changes made by other processes (e.g., a headless scrub
    # profile) and reconcile against the FULL live states as ONE
    # transaction, so a concurrent writer's state change cannot be
    # overwritten; the states are gathered inside the transaction so a
    # contending ticker's writes cannot leave this refresh reconciling
    # against a pre-lock snapshot. The display is filtered to managed
    # pools below; a contended (skipped) cycle still renders the table
    # from a plain gather.
    states = queue.tick_locked(get_all_pool_scrub_states)
    if not isinstance(states, dict):
        states = get_all_pool_scrub_states()
    managed = set(get_managed_pool_names(app.config, states.keys()))

    # Build new data map
    new_data = {}
    for pool_name, info in states.items():
        if pool_name not in managed:
            continue
        qstate = queue.state_for_pool(pool_name)
        display_state = qstate.value if qstate != ScrubState.NONE else info.state.value
        if display_state == "scanning":
            display_state = "scrubbing"
        progress = f"{info.progress_percent:.1f}%" if info.progress_percent is not None else "—"
        last = info.as_of or "—"
        # The column header already says "Scan Line"; drop zpool's `scan:`
        # field label so the cell starts with the status text itself.
        scan = info.scan_line.removeprefix("scan:").strip() or "—"
        new_data[pool_name] = [pool_name, display_state, progress, last, scan]

    # Update existing rows in place
    existing = {}
    tree_iter = app.scrub_store.get_iter_first()
    while tree_iter:
        name = app.scrub_store.get_value(tree_iter, 0)
        existing[name] = tree_iter
        tree_iter = app.scrub_store.iter_next(tree_iter)

    # Remove rows for pools that no longer exist
    for name, tree_iter in list(existing.items()):
        if name not in new_data:
            app.scrub_store.remove(tree_iter)
            del existing[name]

    # Update or add rows in the user's scrub priority order
    ordered = queue.ordered_names(set(new_data.keys()))
    for pool_name in ordered:
        row = new_data[pool_name]
        if pool_name in existing:
            tree_iter = existing[pool_name]
            for col_idx, val in enumerate(row):
                if app.scrub_store.get_value(tree_iter, col_idx) != val:
                    app.scrub_store.set_value(tree_iter, col_idx, val)
        else:
            app.scrub_store.append(row)

    # Update summary label
    summary = queue.summary()
    parts = []
    if summary["active"]:
        parts.append(f"{summary['active']} scrubbing")
    if summary["pending"]:
        parts.append(f"{summary['pending']} pending")
    if summary["paused"]:
        parts.append(f"{summary['paused']} paused")
    if parts:
        app.scrub_summary_label.set_text(f"Queue: {', '.join(parts)} (target: {summary['target']})")
    else:
        app.scrub_summary_label.set_text("Queue: idle")


def schedule_scrub_refresh_burst(app, count=3, interval=2):
    """Schedule *count* extra scrub refreshes every *interval* seconds.

    Gives quick visual feedback after scrub actions, even when the user has
    configured a long refresh interval.
    """

    def _burst_tick(remaining):
        if remaining <= 0:
            return False
        if app.stack.get_visible_child_name() == "pools":
            refresh_scrub_table(app)
        GLib.timeout_add_seconds(interval, _burst_tick, remaining - 1)
        return False

    GLib.timeout_add_seconds(interval, _burst_tick, count)


def _on_scrub_sim_changed(spin, app):
    val = int(spin.get_value())
    app.scrub_queue.set_target(val)
    cfg = get_scrub_manager_config(app.config)
    cfg["simultaneous"] = val
    save_scrub_manager_config(app.config, cfg)


def _on_scrub_ref_changed(spin, app):
    val = int(spin.get_value())
    cfg = get_scrub_manager_config(app.config)
    cfg["refresh_seconds"] = val
    save_scrub_manager_config(app.config, cfg)
    # Timer will pick up new interval on next restart


def _on_scrub_weekly_toggled(check, app):
    active = check.get_active()
    cfg = get_scrub_manager_config(app.config)
    cfg["system_scrub_weekly"] = active
    save_scrub_manager_config(app.config, cfg)
    # Apply to all known pools
    pools = get_pool_names(app.config)
    if pools:
        sync_system_scrub_for_pools(
            pools,
            active,
            cfg.get("system_scrub_monthly", False),
        )
    log_msg(f"INFO: System weekly scrub {'enabled' if active else 'disabled'}")


def _on_scrub_monthly_toggled(check, app):
    active = check.get_active()
    cfg = get_scrub_manager_config(app.config)
    cfg["system_scrub_monthly"] = active
    save_scrub_manager_config(app.config, cfg)
    pools = get_pool_names(app.config)
    if pools:
        sync_system_scrub_for_pools(
            pools,
            cfg.get("system_scrub_weekly", False),
            active,
        )
    log_msg(f"INFO: System monthly scrub {'enabled' if active else 'disabled'}")


def get_selected_pool_names(treeview, name_col_idx=0):
    """Return a list of pool names for all selected rows in a TreeView."""
    selection = treeview.get_selection()
    model, pathlist = selection.get_selected_rows()
    names = []
    for path in pathlist:
        tree_iter = model.get_iter(path)
        names.append(model.get_value(tree_iter, name_col_idx))
    return names


# ---------------------------------------------------------------------------
# Edit + dirty state
# ---------------------------------------------------------------------------


def _update_pools_dirty_indicator(app):
    app.pools_dirty = app.known_pools != app._pools_saved_state
    if app.pools_dirty:
        app.pools_dirty_label.set_markup("<small><i>Unsaved changes</i></small>")
    else:
        app.pools_dirty_label.set_text("")
    btn = getattr(app, "_pools_save_btn", None)
    if btn:
        set_button_markup_red(btn, app.pools_dirty)
    set_page_tab_attention(app, "pools", "dirty", app.pools_dirty)


def _get_selected_pool_rows(treeview):
    """Return list of (name, flag, health) for all selected rows in pool_view."""
    try:
        selection = treeview.get_selection()
        model, pathlist = selection.get_selected_rows()
    except (ValueError, TypeError):
        return []
    rows = []
    for path in pathlist:
        tree_iter = model.get_iter(path)
        rows.append(
            (
                model.get_value(tree_iter, COL_NAME),
                model.get_value(tree_iter, COL_FLAG),
                model.get_value(tree_iter, COL_HEALTH),
            )
        )
    return rows


def _get_selected_scrub_states(treeview):
    """Return a set of displayed scrub states for selected scrub-table rows."""
    try:
        selection = treeview.get_selection()
        model, pathlist = selection.get_selected_rows()
    except (ValueError, TypeError):
        return set()
    states = set()
    for path in pathlist:
        tree_iter = model.get_iter(path)
        states.add(model.get_value(tree_iter, 1))
    return states


def _on_pool_selection_changed(selection, app):
    """Update action button sensitivity when the pool selection changes."""
    update_pools_button_sensitivity(app)


def _on_scrub_selection_changed(selection, app):
    """Update action button sensitivity when the scrub selection changes."""
    update_pools_button_sensitivity(app)


def update_pools_button_sensitivity(app):
    """Enable/disable Pools tab action buttons based on current selections."""
    pool_rows = _get_selected_pool_rows(app.pool_view)

    has_registered_online = any(
        flag == FLAG_REGISTERED and health not in ("OFFLINE", "IMPORTABLE")
        for _name, flag, health in pool_rows
    )
    has_registered = any(flag == FLAG_REGISTERED for _name, flag, _health in pool_rows)
    has_online = any(health not in ("OFFLINE", "IMPORTABLE") for _name, _flag, health in pool_rows)
    has_importable = any(health == "IMPORTABLE" for _name, _flag, health in pool_rows)
    single_pool = len(pool_rows) == 1

    scrub_view = getattr(app, "scrub_view", None)
    if scrub_view is not None:
        scrub_states = _get_selected_scrub_states(scrub_view)
    else:
        scrub_states = set()
    can_start_scrub = bool(scrub_states - {"scrubbing", "pending"})
    can_pause_scrub = bool(scrub_states & {"scrubbing", "pending"})
    can_resume_scrub = bool(scrub_states & {"paused"})
    can_stop_scrub = bool(scrub_states & {"scrubbing", "pending", "paused"})

    for attr, sensitive in [
        ("_pools_watch_btn", has_registered_online),
        ("_pools_details_btn", single_pool),
        ("_pools_add_btn", True),
        ("_pools_remove_btn", has_registered),
        ("_pools_import_btn", has_importable),
        ("_pools_export_btn", has_online),
        ("_pools_save_btn", getattr(app, "pools_dirty", False)),
        ("_pools_revert_btn", getattr(app, "pools_dirty", False)),
        ("_pools_refresh_btn", True),
        ("_scrub_start_btn", can_start_scrub),
        ("_scrub_pause_btn", can_pause_scrub),
        ("_scrub_resume_btn", can_resume_scrub),
        ("_scrub_stop_btn", can_stop_scrub),
        ("_pools_add_profile_btn", True),
    ]:
        btn = getattr(app, attr, None)
        if btn:
            btn.set_sensitive(sensitive)


# ---------------------------------------------------------------------------
# Context menu
# ---------------------------------------------------------------------------


def _on_pool_button_press(treeview, event, app):
    """Show a right-click context menu for the selected pool registry row."""
    if event.button != 3:  # Right-click only
        return False

    path_info = treeview.get_path_at_pos(int(event.x), int(event.y))
    if path_info is None:
        return False
    tree_path, column, _cell_x, _cell_y = path_info

    selection = treeview.get_selection()
    if not selection.path_is_selected(tree_path):
        selection.unselect_all()
        selection.select_path(tree_path)
    treeview.set_cursor(tree_path, column, False)

    menu = Gtk.Menu()
    append_treeview_copy_items(menu, treeview, path_info, app=app)
    menu.append(Gtk.SeparatorMenuItem())
    details_item = Gtk.MenuItem(label="Send details to log")
    details_item.connect("activate", lambda _i: _send_pool_details_to_log(app))
    menu.append(details_item)

    menu.show_all()
    menu.popup_at_pointer(event)
    return True


def _send_pool_details_to_log(app):
    """Gather detailed zpool output for the selected pool and log it."""
    selection = app.pool_view.get_selection()
    model, pathlist = selection.get_selected_rows()
    if not pathlist:
        log_msg("WARN: Select a pool to send details to log")
        return
    if len(pathlist) > 1:
        log_msg("WARN: Send details to log requires a single selection")
        return

    tree_iter = model.get_iter(pathlist[0])
    pool_name = model.get_value(tree_iter, COL_NAME)
    repo = app.ctx.zfs_repository

    props_text = repo.pool_get_all(pool_name)
    if not props_text:
        log_msg(f"WARN: Error reading details for {pool_name}")
        return

    log_msg(f"INFO: Details for {pool_name} (pool)")
    for line in props_text.splitlines():
        if line.strip():
            log_msg(f"INFO: {line}")
