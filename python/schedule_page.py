"""
Schedule tab UI — lists profiles, manages cron parameters, and keeps
/etc/cron.d/zfsutilities synchronized.
"""

import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone

import gi

gi.require_version("Gtk", "3.0")
import cron_manager
from command_builders import _PV_RATE_RE
from config_core import get_paths_config
from cron_manager import (
    build_settings_backup_line,
    format_next_runs,
    generate_cron_line,
    interpret_cron,
    next_run_times,
    write_cron_file,
)
from gi.repository import GLib, Gtk, Pango
from gui_helpers import (
    ACTIVE_COLUMN_WIDTH,
    attach_cell_tooltips,
    bold_label,
    capped_treeview_scroll,
    configure_treeview_column,
    enable_ctrl_click_deselect,
    enable_textview_copy,
    run_dialog,
    set_button_markup_red,
    set_column_header_tooltip,
    set_monospace_font,
    set_page_tab_attention,
    show_error_dialog,
)
from input_channel import open_silent_pty
from logging_config import log_msg
from logrotate_manager import write_logrotate_file
from path_utils import get_profile_runner_path
from profile_manager import (
    delete_profile,
    list_profiles,
    load_profile,
    save_profile,
)
from profile_run import ProfileRun

COL_ACTIVE = 0
COL_NAME = 1
COL_TYPE = 2
COL_SCHEDULE = 3
COL_COMMENT = 4
COL_NEXT_RUN = 5
COL_NEXT_RUN_SORT = 6

# Cache for expensive next-run computations keyed by the cron dict, the
# current minute, and the snapshot label (the bucket/edge decoration depends
# on it).  The result only changes once per minute, so caching by minute
# avoids stale values while still skipping redundant work.
_NEXT_RUN_CACHE: dict[tuple[frozenset, datetime, str | None], tuple[str, str]] = {}


def _interactive_runner_active(app):
    """Return True if any interactive GUI runner is currently running."""
    for name in (
        "backup_runner",
        "offsite_runner",
        "restore_runner",
        "retention_runner",
    ):
        runner = getattr(app, name, None)
        if runner is not None and getattr(runner, "running", False) is True:
            return True
    tracker = getattr(app, "dataset_actions", None)
    return tracker is not None and bool(tracker.any_running())


def _update_profile_status(app, profile_name, line):
    """Update the global status label with a pv progress line.

    Only lines that contain a pv rate field (e.g. ``[28.1MiB/s]``) update
    the status label.  A percentage value is extracted when present so the
    progress fraction reflects actual completion.
    """
    if not _PV_RATE_RE.search(line):
        return
    match = re.search(r"(\d+)%", line)
    fraction = int(match.group(1)) / 100.0 if match else 0.0
    app._update_progress(fraction, f"[{profile_name}] {line}")


def create_schedule_page(app):
    """Build and return the Schedule tab widget."""
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    outer.set_margin_start(10)
    outer.set_margin_end(10)
    outer.set_margin_top(10)
    outer.set_margin_bottom(10)

    title = Gtk.Label()
    title.set_markup("<big><b>Schedule</b></big>")
    title.set_halign(Gtk.Align.START)
    outer.pack_start(title, False, False, 0)
    outer.pack_start(Gtk.Separator(), False, False, 0)

    desc = Gtk.Label(
        label="Manage scheduled profiles. Profiles are created from the Backup, "
        "Offsite, Restore, or Retention tabs. Enable a profile and set its "
        "cron schedule below."
    )
    desc.set_halign(Gtk.Align.START)
    desc.set_line_wrap(True)
    outer.pack_start(desc, False, False, 0)

    app.schedule_store = Gtk.ListStore(bool, str, str, str, str, str, str)
    app.schedule_view = Gtk.TreeView(model=app.schedule_store)
    app.schedule_view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    app.schedule_view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
    enable_ctrl_click_deselect(app.schedule_view)

    toggle_r = Gtk.CellRendererToggle()
    toggle_r.connect("toggled", _on_active_toggled, app)
    col_active = Gtk.TreeViewColumn("Active", toggle_r, active=COL_ACTIVE)
    configure_treeview_column(col_active, width=ACTIVE_COLUMN_WIDTH, min_width=ACTIVE_COLUMN_WIDTH)
    set_column_header_tooltip(col_active, "Active", "Turn this schedule entry on or off.")
    app.schedule_view.append_column(col_active)

    for col_idx, title_text, width, header_tip in [
        (COL_NAME, "Profile Name", 140, "The profile this row schedules. Click to sort."),
        (
            COL_TYPE,
            "Type",
            70,
            "The tab this profile runs (backup, offsite, and so on). Click to sort.",
        ),
        (COL_SCHEDULE, "Schedule", 90, "The cron fields that decide when it fires."),
        (
            COL_COMMENT,
            "Comment",
            180,
            "Free-text note; click a cell to edit. Click to sort.",
        ),
        (COL_NEXT_RUN, "Next Run", 230, "Next time the cron fields will fire. Click to sort."),
    ]:
        r = Gtk.CellRendererText()
        # Cells ellipsize so the Next Run decoration (and any long profile
        # name or comment) keeps every row at a uniform height; the shared
        # clipped-cell handler connected below restores the full text.
        r.set_property("ellipsize", Pango.EllipsizeMode.END)
        if col_idx == COL_COMMENT:
            r.set_property("editable", True)
            r.connect("edited", _on_comment_edited, app)
        else:
            r.set_property("editable", False)
        if col_idx == COL_NEXT_RUN:
            set_monospace_font(r)
        col = Gtk.TreeViewColumn(title_text, r, text=col_idx)
        configure_treeview_column(col, width=width)
        set_column_header_tooltip(col, title_text, header_tip)
        if col_idx in (COL_NAME, COL_TYPE, COL_COMMENT):
            col.set_sort_column_id(col_idx)
            col.set_clickable(True)
        elif col_idx == COL_NEXT_RUN:
            col.set_sort_column_id(COL_NEXT_RUN_SORT)
            col.set_clickable(True)
        app.schedule_view.append_column(col)
    app._ui_state.bind_treeview(app.schedule_view, "schedule_view")

    # Cells ellipsize; the shared handler shows the full text on hover. The
    # visible columns follow the store layout directly (the Active toggle's
    # bool and the hidden sort key fall through the handler's checks).
    attach_cell_tooltips(app.schedule_view, app.schedule_store)

    scroll = capped_treeview_scroll(app.schedule_view)
    outer.pack_start(scroll, False, False, 0)

    app.schedule_view.get_selection().connect("changed", _on_selection_changed, app)

    app.schedule_detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    app.schedule_detail_box.set_no_show_all(True)
    outer.pack_start(app.schedule_detail_box, False, False, 0)

    app.schedule_detail_box.pack_start(Gtk.Separator(), False, False, 0)

    info_grid = Gtk.Grid()
    info_grid.set_row_spacing(4)
    info_grid.set_column_spacing(10)
    app.schedule_name_label = Gtk.Label()
    app.schedule_name_label.set_halign(Gtk.Align.START)
    app.schedule_name_label.set_selectable(True)
    info_grid.attach(Gtk.Label(label="Profile:"), 0, 0, 1, 1)
    info_grid.attach(app.schedule_name_label, 1, 0, 1, 1)

    app.schedule_type_label = Gtk.Label()
    app.schedule_type_label.set_halign(Gtk.Align.START)
    info_grid.attach(Gtk.Label(label="Type:"), 0, 1, 1, 1)
    info_grid.attach(app.schedule_type_label, 1, 1, 1, 1)

    comment_lbl = Gtk.Label(label="Comment:")
    comment_lbl.set_halign(Gtk.Align.END)
    info_grid.attach(comment_lbl, 0, 2, 1, 1)
    app.schedule_comment_entry = Gtk.Entry()
    app.schedule_comment_entry.set_hexpand(True)
    app.schedule_comment_entry.set_tooltip_text("Optional description for this profile")
    app.schedule_comment_entry.connect("changed", _on_comment_entry_changed, app)
    info_grid.attach(app.schedule_comment_entry, 1, 2, 1, 1)

    app.schedule_detail_box.pack_start(info_grid, False, False, 0)

    cron_frame = Gtk.Frame()
    cron_frame.set_label_widget(bold_label("Cron Parameters"))
    cron_grid = Gtk.Grid()
    cron_grid.set_row_spacing(5)
    cron_grid.set_column_spacing(10)
    cron_grid.set_margin_start(10)
    cron_grid.set_margin_end(10)
    cron_grid.set_margin_top(5)
    cron_grid.set_margin_bottom(5)
    cron_frame.add(cron_grid)
    app.schedule_detail_box.pack_start(cron_frame, False, False, 0)

    cron_fields = [
        ("minute", "Minute (0-59 or *)", "0-59, *, lists (1,15,30), ranges (9-17), steps (*/5)", 0),
        ("hour", "Hour (0-23 or *)", "0-23, *, lists, ranges, steps", 1),
        ("day", "Day of Month (1-31 or *)", "1-31, *, lists, ranges, steps", 2),
        ("month", "Month (1-12 or *)", "1-12, *, lists, ranges, steps", 3),
        (
            "weekday",
            "Day of Week (0-7 or *)",
            (
                "0=Sun, 1=Mon, ..., 7=Sun; lists, ranges, steps; "
                "ordinals 6#1 (first Sat) through 6#5, 6#L (last)"
            ),
            4,
        ),
        (
            "condition",
            "Condition (optional)",
            (
                "Optional shell command prepended with &&. The profile runs only "
                "if this command exits 0. Example: [ $(date +%d) -ge 28 ]"
            ),
            5,
        ),
    ]
    app.schedule_cron_entries = {}
    for key, label_text, tooltip, row in cron_fields:
        lbl = Gtk.Label(label=label_text)
        lbl.set_halign(Gtk.Align.END)
        cron_grid.attach(lbl, 0, row, 1, 1)

        entry = Gtk.Entry()
        if key == "condition":
            entry.set_width_chars(40)
            entry.set_hexpand(True)
        else:
            entry.set_width_chars(15)
        entry.set_tooltip_text(tooltip)
        entry.connect("changed", _on_cron_entry_changed, app)
        cron_grid.attach(entry, 1, row, 1, 1)
        app.schedule_cron_entries[key] = entry

    app._schedule_pending = {}
    # Sentinel used by action_dispatch.py to know the Schedule tab is
    # initialized and its Save button should be restyled on tab switches.
    app._schedule_saved_state = True
    app._schedule_ignore_changes = False

    app.schedule_interpret_label = Gtk.Label()
    app.schedule_interpret_label.set_halign(Gtk.Align.START)
    app.schedule_interpret_label.set_line_wrap(True)
    app.schedule_interpret_label.set_selectable(True)
    app.schedule_detail_box.pack_start(app.schedule_interpret_label, False, False, 0)

    app.schedule_examples_label = Gtk.Label()
    app.schedule_examples_label.set_halign(Gtk.Align.START)
    app.schedule_examples_label.set_line_wrap(True)
    app.schedule_examples_label.set_selectable(True)
    app.schedule_detail_box.pack_start(app.schedule_examples_label, False, False, 0)

    sum_exp = Gtk.Expander()
    sum_exp.set_label_widget(bold_label("Config Summary"))
    sum_exp.set_tooltip_text(
        "JSON dump of the selected profile's full config; right-click "
        "the text for Copy and Select All."
    )
    app.schedule_summary_textview = Gtk.TextView()
    app.schedule_summary_textview.set_editable(False)
    app.schedule_summary_textview.set_cursor_visible(False)
    app.schedule_summary_textview.set_monospace(True)
    app.schedule_summary_textview.set_left_margin(5)
    app.schedule_summary_textview.set_right_margin(5)
    app.schedule_summary_textview.set_top_margin(5)
    app.schedule_summary_textview.set_bottom_margin(5)
    enable_textview_copy(app.schedule_summary_textview)

    app.schedule_summary_scrolled = Gtk.ScrolledWindow()
    app.schedule_summary_scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    app.schedule_summary_scrolled.set_min_content_height(180)
    app.schedule_summary_scrolled.add(app.schedule_summary_textview)
    sum_exp.add(app.schedule_summary_scrolled)
    app.schedule_detail_box.pack_start(sum_exp, False, False, 0)

    _refresh_profile_list(app)

    scrolled = Gtk.ScrolledWindow()
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scrolled.add(outer)
    # NATURAL vscroll policy: the profile table's capped window has a
    # tiny minimum, and the default MINIMUM policy would crush it at
    # short window heights (dashboard-page idiom).
    viewport = scrolled.get_child()
    if viewport is not None and hasattr(viewport, "set_vscroll_policy"):
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
    return scrolled


def _format_cron(cron):
    return "{} {} {} {} {}".format(
        cron.get("minute", "*"),
        cron.get("hour", "*"),
        cron.get("day", "*"),
        cron.get("month", "*"),
        cron.get("weekday", "*"),
    )


def collect_schedule_config(app):
    """Collect current cron entry values into a dict."""
    result = {}
    for key, entry in app.schedule_cron_entries.items():
        text = entry.get_text().strip()
        if key == "condition":
            result[key] = text
        else:
            result[key] = text or "*"
    return result


def load_schedule_config(app, cron):
    """Load a cron dict into the schedule UI widgets."""
    for key, entry in app.schedule_cron_entries.items():
        if key == "condition":
            entry.set_text(cron.get(key, ""))
        else:
            entry.set_text(cron.get(key, "*"))


def _snapshot_label_for(profile):
    """Return the snapshot label a profile names its snapshots with.

    Backup profiles name snapshots with their configured label; offsite
    profiles always use ``offsite``.  Other tab types do not create
    snapshots, so they carry no label (None) and get no UTC-edge hint in
    the Next Run display.
    """
    tab_type = profile.get("tab_type", "")
    if tab_type == "offsite":
        return "offsite"
    if tab_type == "backup":
        variables = (profile.get("config") or {}).get("variables") or {}
        label = str(variables.get("label") or "dailybackup").strip()
        return label or "dailybackup"
    return None


def _next_run_strings(cron, label=None):
    """Return (display_string, sort_string) for the next cron execution.

    With *label* (the snapshot label a backup/offsite profile names its
    snapshots with), the display appends — only when the UTC date differs
    from the local date — a hint translating the local clock time to UTC,
    because the snapshot name's date and bucket follow the UTC calendar
    day.  The sort string stays the plain local timestamp either way.
    """
    cache_key = (
        frozenset(cron.items()),
        datetime.now(timezone.utc).replace(second=0, microsecond=0),
        label,
    )
    cached = _NEXT_RUN_CACHE.get(cache_key)
    if cached is not None:
        return cached

    times = next_run_times(
        cron.get("minute", "*"),
        cron.get("hour", "*"),
        cron.get("day", "*"),
        cron.get("month", "*"),
        cron.get("weekday", "*"),
        count=1,
    )
    if not times:
        result = (
            "No upcoming runs found (schedule may be invalid or too restrictive.)",
            "",
        )
    else:
        dt = times[0]
        display = dt.strftime("%a %b %d %Y %H:%M")
        if label:
            local = dt.astimezone()
            utc = dt.astimezone(timezone.utc)
            if utc.date() != local.date():
                display += (
                    f" · {local.strftime('%H:%M %a')}"
                    f" = {utc.strftime('%H:%M %a')} UTC"
                    f" — names dated {utc.strftime('%a')}"
                )
        result = display, dt.strftime("%Y-%m-%d %H:%M")
    _NEXT_RUN_CACHE[cache_key] = result
    return result


def _capture_schedule_ui_state(app):
    """Capture selected names and current store names on the GTK main thread.

    Returns a tuple ``(selected_names, store_names)``.  These values must be
    gathered on the GTK main thread because they access GTK widgets; the
    actual next-run computation is then safe to perform in a worker thread.
    """
    selection = app.schedule_view.get_selection()
    model, paths = selection.get_selected_rows()
    selected_names = []
    for path in paths:
        tree_iter = model.get_iter(path)
        selected_names.append(model.get_value(tree_iter, COL_NAME))

    store_names = {row[COL_NAME] for row in app.schedule_store}
    return selected_names, store_names


def _is_cron_job_line(line):
    """Return True for a crontab job line (not comments/env assignments)."""
    if not line or line.startswith("#"):
        return False
    # Environment assignments such as PATH=..., SHELL=..., MAILTO=... are not
    # job lines and should not be compared to generated profile lines.
    first = line.split(None, 1)[0] if line.split(None, 1) else ""
    return "=" not in first


def _profile_name_from_cron_line(line):
    """Extract the profile name from a generated profile_runner cron line."""
    # Line format: ... python3 '/path/profile_runner.py' run <name> >> ...
    parts = line.split()
    try:
        idx = parts.index("run")
        if idx + 1 < len(parts):
            return parts[idx + 1]
    except ValueError:
        pass
    return None


def _check_cron_consistency(app):
    """Warn if /etc/cron.d/zfsutilities does not match active profiles."""
    profiles = list_profiles()
    active_names = {p["profile_name"] for p in profiles if p.get("active", False)}

    cron_file = cron_manager.CRON_FILE
    if not os.path.isfile(cron_file):
        if active_names:
            log_msg("WARN: Cron file does not exist; active profiles are not scheduled")
        return

    actual_names = set()
    try:
        with open(cron_file, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not _is_cron_job_line(line):
                    continue
                name = _profile_name_from_cron_line(line)
                if name:
                    actual_names.add(name)
    except OSError as exc:
        log_msg(f"WARN: Could not read cron file {cron_file}: {exc}")
        return

    missing = active_names - actual_names
    extra = actual_names - active_names
    if missing or extra:
        log_msg(
            "WARN: Cron file is out of sync with active profiles; "
            "use the Schedule tab Save button to regenerate it"
        )
        for name in sorted(missing):
            log_msg(f"WARN: Active profile missing from crontab: {name}")
        for name in sorted(extra):
            log_msg(f"WARN: Crontab contains profile not marked active: {name}")


def _build_schedule_rows(profiles):
    """Return schedule ListStore rows for the given profile dicts.

    This performs the expensive next-run computation and is safe to call from
    a background thread.
    """
    rows = []
    for profile in profiles:
        cron = profile.get("cron", {})
        sched = _format_cron(cron)
        label = _snapshot_label_for(profile)
        next_run, next_run_sort = _next_run_strings(cron, label)
        rows.append(
            [
                profile.get("active", False),
                profile["profile_name"],
                profile.get("tab_type", ""),
                sched,
                profile.get("comment", ""),
                next_run,
                next_run_sort,
            ]
        )
    return rows


def _populate_schedule_store(app, rows):
    """Replace the schedule store contents with pre-built rows."""
    app.schedule_store.clear()
    for row in rows:
        app.schedule_store.append(row)


def _refresh_profile_list(app):
    """Rebuild the schedule list from disk (synchronous)."""
    profiles = list_profiles()
    rows = _build_schedule_rows(profiles)
    _populate_schedule_store(app, rows)
    _check_cron_consistency(app)
    app.schedule_detail_box.set_no_show_all(True)
    app.schedule_detail_box.hide()


def _gather_schedule_refresh_data(app, selected_names, store_names):
    """Collect schedule refresh data. Safe to call from a background thread."""
    profiles = list_profiles()
    profile_names = {p["profile_name"] for p in profiles}
    rows = _build_schedule_rows(profiles)

    return {
        "profiles": profiles,
        "profile_names": profile_names,
        "store_names": store_names,
        "selected_names": selected_names,
        "rows": rows,
    }


def _apply_schedule_refresh(app, data):
    """Apply gathered schedule refresh data. Must run on the GTK main thread."""
    profile_names = data["profile_names"]
    store_names = data["store_names"]
    selected_names = data["selected_names"]
    rows = data["rows"]

    if profile_names != store_names:
        _populate_schedule_store(app, rows)
        _check_cron_consistency(app)
        for name in list(app._schedule_pending.keys()):
            if name not in profile_names:
                app._schedule_pending.pop(name, None)
        _update_schedule_dirty(app)
        app.schedule_detail_box.set_no_show_all(True)
        app.schedule_detail_box.hide()
    else:
        for row in app.schedule_store:
            _update_next_run_for_iter(app, row.iter)

    if selected_names:
        selection = app.schedule_view.get_selection()
        selection.unselect_all()
        for name in selected_names:
            tree_iter = _find_iter_by_name(app, name)
            if tree_iter is not None:
                selection.select_iter(tree_iter)

    log_msg("VERB: Schedule page refreshed")


def _schedule_refresh_worker(app, selected_names, store_names):
    """Background thread target: gather schedule refresh data."""
    try:
        data = _gather_schedule_refresh_data(app, selected_names, store_names)
    except Exception as exc:
        log_msg(f"WARN: Schedule refresh failed: {exc}")
        data = None
    GLib.idle_add(_on_schedule_refresh_done, app, data)


def _on_schedule_refresh_done(app, data):
    """GLib idle callback: apply schedule data and handle pending refresh."""
    app._schedule_refresh_in_progress = False
    if data is not None:
        _apply_schedule_refresh(app, data)

    if getattr(app, "_schedule_refresh_pending", False):
        app._schedule_refresh_pending = False
        GLib.timeout_add_seconds(0, lambda: refresh_schedule_page(app) or False)
    return False


def refresh_schedule_page(app, sync=False):
    """Refresh the Schedule tab from disk.

    By default the expensive next-run computations are performed in a
    background thread so the GTK main thread stays responsive.  Pass
    ``sync=True`` to refresh synchronously (used by tests and callers that
    must wait for the result).
    """
    if not hasattr(app, "schedule_store"):
        return

    selected_names, store_names = _capture_schedule_ui_state(app)

    if sync:
        data = _gather_schedule_refresh_data(app, selected_names, store_names)
        _apply_schedule_refresh(app, data)
        return

    if getattr(app, "_schedule_refresh_in_progress", False):
        app._schedule_refresh_pending = True
        return

    app._schedule_refresh_in_progress = True
    app._schedule_refresh_pending = False
    threading.Thread(
        target=_schedule_refresh_worker,
        args=(app, selected_names, store_names),
        daemon=True,
    ).start()


def _on_active_toggled(renderer, path, app):
    # Make the toggled row selected so Delete and the detail pane work even
    # when the user clicked the checkbox column rather than the row text.
    # With multi-selection enabled, select only the toggled row.
    selection = app.schedule_view.get_selection()
    selection.unselect_all()
    selection.select_path(Gtk.TreePath.new_from_string(path))

    tree_iter = app.schedule_store.get_iter_from_string(path)
    old_val = app.schedule_store.get_value(tree_iter, COL_ACTIVE)
    new_val = not old_val
    app.schedule_store.set_value(tree_iter, COL_ACTIVE, new_val)

    profile_name = app.schedule_store.get_value(tree_iter, COL_NAME)
    profile = load_profile(profile_name)
    if profile is None:
        log_msg(f"WARN: Profile not found: {profile_name}")
        return

    saved_active = profile.get("active", False)
    pending = app._schedule_pending.setdefault(profile_name, {})
    if new_val != saved_active:
        pending["active"] = new_val
    else:
        pending.pop("active", None)
    if not pending:
        app._schedule_pending.pop(profile_name, None)

    _update_schedule_dirty(app)


def _update_next_run_for_iter(app, tree_iter):
    profile_name = app.schedule_store.get_value(tree_iter, COL_NAME)
    profile = load_profile(profile_name)
    if profile is None:
        return
    cron = profile.get("cron", {})
    next_run, next_run_sort = _next_run_strings(cron, _snapshot_label_for(profile))
    app.schedule_store.set_value(tree_iter, COL_NEXT_RUN, next_run)
    app.schedule_store.set_value(tree_iter, COL_NEXT_RUN_SORT, next_run_sort)


def _on_selection_changed(selection, app):
    model, paths = selection.get_selected_rows()
    if not paths:
        app.schedule_detail_box.hide()
        return

    tree_iter = model.get_iter(paths[0])
    profile_name = model.get_value(tree_iter, COL_NAME)
    profile = load_profile(profile_name)
    if profile is None:
        app.schedule_detail_box.hide()
        return

    app.schedule_name_label.set_text(profile_name)
    app.schedule_type_label.set_text(profile.get("tab_type", ""))

    pending = app._schedule_pending.get(profile_name, {})
    cron = pending.get("cron", profile.get("cron", {}))
    cron.setdefault("condition", "")
    saved_comment = profile.get("comment", "")
    current_comment = pending.get("comment", saved_comment)

    app._schedule_ignore_changes = True
    load_schedule_config(app, cron)
    app.schedule_comment_entry.set_text(current_comment)
    app._schedule_ignore_changes = False

    saved_active = profile.get("active", False)
    current_active = model.get_value(tree_iter, COL_ACTIVE)
    if current_active != saved_active:
        pending["active"] = current_active
    else:
        pending.pop("active", None)

    current_cron = collect_schedule_config(app)
    saved_cron = profile.get("cron", {})
    saved_cron.setdefault("condition", "")
    if current_cron != saved_cron:
        pending["cron"] = current_cron
    else:
        pending.pop("cron", None)

    if current_comment != saved_comment:
        pending["comment"] = current_comment
    else:
        pending.pop("comment", None)

    if pending:
        app._schedule_pending[profile_name] = pending
    else:
        app._schedule_pending.pop(profile_name, None)

    _update_schedule_dirty(app)
    _update_interpretation(app)

    import json

    cfg = profile.get("config", {})
    dry_run = profile.get("dry_run", False)
    summary = f"Dry run: {'Yes' if dry_run else 'No'}\n\n{json.dumps(cfg, indent=2)}"
    if profile.get("active", False):
        runner_path = _resolve_profile_runner_path()
        cron_line = generate_cron_line(profile, runner_path, _cron_log_path(app))
        if cron_line:
            summary = f"Crontab entry:\n{cron_line}\n\n{summary}"

    buffer = app.schedule_summary_textview.get_buffer()
    start_iter = buffer.get_start_iter()
    end_iter = buffer.get_end_iter()
    existing_summary = buffer.get_text(start_iter, end_iter, False)

    if existing_summary == summary:
        vadj = app.schedule_summary_scrolled.get_vadjustment()
        scroll_pos = vadj.get_value()
        buffer.set_text(summary, -1)
        vadj.set_value(scroll_pos)
    else:
        buffer.set_text(summary, -1)

    app.schedule_detail_box.set_no_show_all(False)
    app.schedule_detail_box.show_all()


def _on_cron_entry_changed(entry, app):
    if getattr(app, "_schedule_ignore_changes", False):
        return

    _update_interpretation(app)

    selection = app.schedule_view.get_selection()
    model, paths = selection.get_selected_rows()
    if not paths:
        return

    tree_iter = model.get_iter(paths[0])
    profile_name = model.get_value(tree_iter, COL_NAME)
    profile = load_profile(profile_name)
    if profile is None:
        return

    saved_cron = profile.get("cron", {})
    saved_cron.setdefault("condition", "")
    current_cron = collect_schedule_config(app)
    pending = app._schedule_pending.setdefault(profile_name, {})
    if current_cron != saved_cron:
        pending["cron"] = current_cron
    else:
        pending.pop("cron", None)
    if not pending:
        app._schedule_pending.pop(profile_name, None)

    _update_schedule_dirty(app)


def _on_comment_entry_changed(entry, app):
    if getattr(app, "_schedule_ignore_changes", False):
        return

    selection = app.schedule_view.get_selection()
    model, paths = selection.get_selected_rows()
    if not paths:
        return

    tree_iter = model.get_iter(paths[0])
    profile_name = model.get_value(tree_iter, COL_NAME)
    profile = load_profile(profile_name)
    if profile is None:
        return

    current_comment = entry.get_text().strip()
    saved_comment = profile.get("comment", "")
    pending = app._schedule_pending.setdefault(profile_name, {})
    if current_comment != saved_comment:
        pending["comment"] = current_comment
    else:
        pending.pop("comment", None)
    if not pending:
        app._schedule_pending.pop(profile_name, None)

    app.schedule_store.set_value(tree_iter, COL_COMMENT, current_comment)
    _update_schedule_dirty(app)


def _on_comment_edited(renderer, path, new_text, app):
    """Inline treeview edit for the Comment column."""
    tree_iter = app.schedule_store.get_iter_from_string(path)
    profile_name = app.schedule_store.get_value(tree_iter, COL_NAME)
    profile = load_profile(profile_name)
    if profile is None:
        return

    comment = new_text.strip()
    saved_comment = profile.get("comment", "")
    pending = app._schedule_pending.setdefault(profile_name, {})
    if comment != saved_comment:
        pending["comment"] = comment
    else:
        pending.pop("comment", None)
    if not pending:
        app._schedule_pending.pop(profile_name, None)

    app._schedule_ignore_changes = True
    app.schedule_store.set_value(tree_iter, COL_COMMENT, comment)
    app.schedule_comment_entry.set_text(comment)
    app._schedule_ignore_changes = False
    _update_schedule_dirty(app)


def _update_interpretation(app):
    minute = app.schedule_cron_entries["minute"].get_text().strip() or "*"
    hour = app.schedule_cron_entries["hour"].get_text().strip() or "*"
    day = app.schedule_cron_entries["day"].get_text().strip() or "*"
    month = app.schedule_cron_entries["month"].get_text().strip() or "*"
    weekday = app.schedule_cron_entries["weekday"].get_text().strip() or "*"
    condition = app.schedule_cron_entries["condition"].get_text().strip()

    prose = interpret_cron(minute, hour, day, month, weekday)
    if condition:
        prose = f"{prose}; only when the shell condition exits 0"
    app.schedule_interpret_label.set_markup(f"<b>Interpretation:</b> {prose}")

    examples = format_next_runs(minute, hour, day, month, weekday, count=3)
    app.schedule_examples_label.set_markup(f"<b>Examples:</b>\n{examples}")


def _cron_log_path(app):
    """Return the cron output log path from the configuration file."""
    return get_paths_config(app.config)["cron_log"]


def _regenerate_cron(app):
    profiles = list_profiles()
    runner_path = get_profile_runner_path()
    paths_cfg = get_paths_config(app.config)
    settings_line = build_settings_backup_line(app.config, paths_cfg["cron_log"])
    try:
        write_cron_file(profiles, runner_path, paths_cfg["cron_log"], settings_line)
        write_logrotate_file(paths_cfg)
    except OSError as e:
        show_error_dialog(app, f"Failed to update scheduler configuration:\n{e}")


def _resolve_profile_runner_path():
    """Return the profile_runner.py path to use for ad-hoc runs.

    Mirrors the logic in _regenerate_cron so Run Now uses the same runner
    that cron uses.
    """
    return get_profile_runner_path()


def _relay_profile_line(app, profile_name, prefix, line):
    """Show one line of a Run Now child's output.

    pv progress lines update the status bar but are not logged, so the log
    panel is not flooded with one pv update per second.
    """
    if _PV_RATE_RE.search(line):
        _update_profile_status(app, profile_name, line)
    else:
        log_msg(f"{prefix}{line}")


def _log_profile_line(fd, condition, app, profile_name, prefix):
    """GLib io_add_watch callback for an unattached run: stream its output."""
    if condition & GLib.IOCondition.IN:
        try:
            data = os.read(fd, 8192)
            if data:
                for line in data.decode("utf-8", errors="replace").splitlines():
                    _relay_profile_line(app, profile_name, prefix, line)
                return True
        except OSError:
            pass
    return False


def _on_profile_output(fd, condition, run):
    """GLib io_add_watch callback for an attached run: the ProfileRun reads it."""
    return run.read_output(fd, bool(condition & GLib.IOCondition.IN))


def _close_fd(fd):
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass


def _profile_runs(app):
    """The window's live Run Now runs, created on first use."""
    runs = getattr(app, "_profile_runs", None)
    if runs is None:
        runs = app._profile_runs = []
    return runs


def _profile_run_env(attached):
    """The child's environment: the GUI's, plus the prompt channel when attached.

    An attached child gets the input-hold protocol, and the package directory
    goes on PYTHONPATH so a Python job can ``import input_hold`` — the same
    two things ``BackupRunner._spawn_process`` gives its jobs.
    """
    env = os.environ.copy()
    if attached:
        env["ZFSUTILITIES_INPUT_HOLD"] = "Y"
        package_dir = os.path.dirname(os.path.abspath(__file__))
        prior = env.get("PYTHONPATH")
        env["PYTHONPATH"] = f"{package_dir}{os.pathsep}{prior}" if prior else package_dir
    return env


def _on_profile_finished(pid, status, user_data):
    """GLib child_watch_add callback: reap finished profile run."""
    app, profile_name, process = user_data
    try:
        process.wait()
    except (OSError, ValueError):
        pass
    runs = getattr(app, "_profile_runs", None)
    if isinstance(runs, list):
        # The run's terminal closes and any question it still holds is released.
        for run in [live for live in runs if live.process is process]:
            runs.remove(run)
            run.finish()
    running = getattr(app, "_running_profiles", None)
    if running is not None:
        running.discard(profile_name)
    if running is not None and not running and not _interactive_runner_active(app):
        app._update_progress(None, "")
    log_msg(f"INFO: Profile finished: {profile_name}")
    app.update_action_buttons("schedule")


def _run_profile_now(app, profile_name):
    """Launch profile_runner.py for *profile_name* and stream its output.

    The run passes --ignore-schedule so it executes immediately instead of
    being gated by the profile's cron weekday-ordinal check.

    The child gets the numbered-prompt channel the tab Run buttons give
    their jobs (a pseudo-terminal on stdin and ``ZFSUTILITIES_INPUT_HOLD=Y``),
    so a question it raises is held as a numbered input message. When no
    pseudo-terminal can be opened the run launches unattached and stays
    headless.
    """
    runner_path = _resolve_profile_runner_path()
    log_msg(f"INFO: Running profile now: {profile_name}")
    master_fd = slave_fd = None
    try:
        master_fd, slave_fd = open_silent_pty()
    except OSError as exc:
        log_msg(f"WARN: No pseudo-terminal for {profile_name} ({exc}); running headless")
    try:
        process = subprocess.Popen(
            [sys.executable, runner_path, "run", profile_name, "--ignore-schedule"],
            stdin=slave_fd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            env=_profile_run_env(attached=slave_fd is not None),
        )
    except OSError as exc:
        log_msg(f"WARN: Could not start profile {profile_name}: {exc}")
        _close_fd(master_fd)
        _close_fd(slave_fd)
        return
    finally:
        # The child holds its own copy of the slave end from here on.
        _close_fd(slave_fd)

    if not hasattr(app, "_running_profiles"):
        app._running_profiles = set()
    if not app._running_profiles:
        app._update_progress(0.0, f"Running profile: {profile_name}")
    app._running_profiles.add(profile_name)
    app.update_action_buttons("schedule")

    prefix = f"[{profile_name}] "
    run = None
    if master_fd is not None:
        run = ProfileRun(
            profile_name,
            process,
            master_fd,
            on_line=lambda line: _relay_profile_line(app, profile_name, prefix, line),
            input_event=app._on_input_event,
            log_func=log_msg,
            prefix=prefix,
        )
        _profile_runs(app).append(run)
    try:
        os.set_blocking(process.stdout.fileno(), False)
        os.set_blocking(process.stderr.fileno(), False)
        if run is not None:
            callback, user_data = _on_profile_output, (run,)
        else:
            callback, user_data = _log_profile_line, (app, profile_name, prefix)
        for stream in (process.stdout, process.stderr):
            GLib.io_add_watch(
                stream.fileno(),
                GLib.PRIORITY_DEFAULT,
                GLib.IOCondition.IN | GLib.IOCondition.HUP,
                callback,
                *user_data,
            )
        GLib.child_watch_add(
            GLib.PRIORITY_DEFAULT,
            process.pid,
            _on_profile_finished,
            (app, profile_name, process),
        )
    except (OSError, ValueError, TypeError) as exc:
        log_msg(f"WARN: Could not watch profile {profile_name} output: {exc}")
        try:
            process.terminate()
        except (OSError, ProcessLookupError):
            pass
        if run is not None:
            _profile_runs(app).remove(run)
            run.finish()
        app._running_profiles.discard(profile_name)
        app.update_action_buttons("schedule")


def on_schedule_run_now(app):
    """Run all selected profiles immediately, ignoring their Active status."""
    selection = app.schedule_view.get_selection()
    model, paths = selection.get_selected_rows()
    if not paths:
        log_msg("WARN: No profile selected")
        return

    for path in paths:
        tree_iter = model.get_iter(path)
        profile_name = model.get_value(tree_iter, COL_NAME)
        _run_profile_now(app, profile_name)


def on_schedule_save(app):
    if not app._schedule_pending:
        return

    for profile_name, changes in list(app._schedule_pending.items()):
        profile = load_profile(profile_name)
        if profile is None:
            log_msg(f"WARN: Profile not found: {profile_name}")
            continue

        if "active" in changes:
            profile["active"] = changes["active"]
        if "cron" in changes:
            profile["cron"] = changes["cron"]
        if "comment" in changes:
            profile["comment"] = changes["comment"]
        save_profile(profile)

        tree_iter = _find_iter_by_name(app, profile_name)
        if tree_iter is not None:
            app.schedule_store.set_value(tree_iter, COL_ACTIVE, profile.get("active", False))
            app.schedule_store.set_value(
                tree_iter, COL_SCHEDULE, _format_cron(profile.get("cron", {}))
            )
            app.schedule_store.set_value(tree_iter, COL_COMMENT, profile.get("comment", ""))
            _update_next_run_for_iter(app, tree_iter)

    _regenerate_cron(app)
    app._schedule_pending.clear()
    _update_schedule_dirty(app)
    log_msg("INFO: Updated schedule profiles")


def on_schedule_revert(app):
    """Revert pending schedule changes to last-saved state."""
    if app._schedule_pending:
        for profile_name in list(app._schedule_pending.keys()):
            profile = load_profile(profile_name)
            if profile is None:
                continue
            tree_iter = _find_iter_by_name(app, profile_name)
            if tree_iter is not None:
                app.schedule_store.set_value(tree_iter, COL_ACTIVE, profile.get("active", False))
                app.schedule_store.set_value(
                    tree_iter, COL_SCHEDULE, _format_cron(profile.get("cron", {}))
                )
                app.schedule_store.set_value(tree_iter, COL_COMMENT, profile.get("comment", ""))
                _update_next_run_for_iter(app, tree_iter)
        app._schedule_pending.clear()

    selection = app.schedule_view.get_selection()
    model, paths = selection.get_selected_rows()
    if paths:
        tree_iter = model.get_iter(paths[0])
        profile_name = model.get_value(tree_iter, COL_NAME)
        profile = load_profile(profile_name)
        if profile is not None:
            app._schedule_ignore_changes = True
            load_schedule_config(app, profile.get("cron", {}))
            app.schedule_comment_entry.set_text(profile.get("comment", ""))
            app._schedule_ignore_changes = False
            _update_interpretation(app)

    _update_schedule_dirty(app)
    log_msg("INFO: Reverted schedule changes")


def _update_schedule_dirty(app):
    """Style the Save button red whenever pending schedule changes exist."""
    dirty = bool(app._schedule_pending)
    btn = getattr(app, "_schedule_save_button", None)
    if btn:
        set_button_markup_red(btn, dirty)
    set_page_tab_attention(app, "schedule", "dirty", dirty)


def check_schedule_dirty(app):
    """Style the Save button based on pending schedule changes."""
    _update_schedule_dirty(app)


def _find_iter_by_name(app, profile_name):
    """Return the TreeIter for the given profile name, or None."""
    for row in app.schedule_store:
        if row[COL_NAME] == profile_name:
            return row.iter
    return None


def on_schedule_delete(app):
    selection = app.schedule_view.get_selection()
    model, paths = selection.get_selected_rows()
    if not paths:
        log_msg("WARN: No profile selected")
        return

    tree_iter = model.get_iter(paths[0])
    profile_name = model.get_value(tree_iter, COL_NAME)

    dlg = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.YES_NO,
        text=f"Delete profile '{profile_name}'?",
    )
    dlg.format_secondary_text(
        "This will remove the profile and its cron entry. This cannot be undone."
    )
    response = run_dialog(dlg)
    dlg.destroy()
    if response != Gtk.ResponseType.YES:
        return

    delete_profile(profile_name)
    _regenerate_cron(app)
    _refresh_profile_list(app)
    log_msg(f"VERB: Deleted profile: {profile_name}")
