"""
Logs tab UI — browse, view, and prune session log files.

Log files live in /var/log/zfsutilities/sessions/ and are named:
    YYYY-MM-DD_HH-MM-SS_<type>_<name>.log

The main list shows the core runner types (backup, offsite, restore, prune,
dataset, gui) plus the persistent cron log and its logrotate copies (plain or
compressed), listed with type "cron".

A second, collapsed "Miscellaneous Logs" list holds everything else: session
logs from directly-executed CLI scripts (type "cli", created by bashinit) and
any future writer type, plus the persistent scrub-manager and rsync-pull logs
with their rotations (types "scrub" and "rsync").
"""

import gzip
import os
import re
from datetime import datetime

import gi

gi.require_version("Gdk", "3.0")  # Gdk 4.0 also exists; pin before any import
gi.require_version("Gtk", "3.0")
from backup_history import format_duration, get_success_rate, load_history
from command_builders import _PV_RATE_RE
from config_core import (
    SESSION_LOG_DIR,
    get_history_retention_days,
    get_log_retention_days,
    get_paths_config,
    get_ui_state,
    prune_old_logs,
    save_log_retention_days,
)
from gi.repository import Gdk, Gio, GLib, Gtk, Pango
from gui_helpers import (
    LOG_FONT_STATE_LOGS,
    LogPopoutWindow,
    TextViewSearch,
    attach_cell_tooltips,
    bold_label,
    capped_treeview_scroll,
    configure_treeview_column,
    enable_ctrl_click_deselect,
    restore_log_font_scale,
    run_dialog,
    set_column_header_tooltip,
    set_monospace_font,
)
from log_index import LogIndex
from logging_config import (
    DEFAULT_MSG_LEVEL,
    MSG_LEVELS,
    format_log_text_short,
    log_msg,
    parse_msg_level,
    viewer_should_show,
)

# Column indices
COL_DATETIME = 0
COL_TYPE = 1
COL_NAME = 2
COL_STATUS = 3
COL_SIZE = 4
COL_DURATION = 5
COL_BYTES = 6
COL_PATH = 7

# Maximum log file size the viewer will load from the beginning.  Larger files
# are shown tail-only to avoid hanging the GUI on a multi-gigabyte session log.
MAX_VIEWER_FULL_READ_BYTES = 1024 * 1024  # 1 MB

# Maximum characters the live log viewer will keep in its TextBuffer while
# tailing a running log.  Older text is dropped to prevent unbounded memory
# growth when a subprocess logs continuously.
MAX_VIEWER_BUFFER_CHARS = 2 * 1024 * 1024  # 2 MB

# Hard cap on decompressed size when loading a gzip-compressed log rotation.
# Generous for a rotated weekly log, but a corrupt or hostile archive cannot
# exhaust GUI memory.
MAX_GZIP_DECOMPRESSED_BYTES = 256 * 1024 * 1024  # 256 MB

# Base title of the Log Viewer pop-out window; the loaded log's file name is
# appended while a log is selected so the window is identifiable on its own.
_LOGS_POPOUT_BASE_TITLE = "ZFS Utilities — Log Viewer"


def _last_pv_line(text):
    """Return the last line in *text* that looks like pv progress, or None."""
    last = None
    for line in text.splitlines():
        if _PV_RATE_RE.search(line):
            last = line
    return last


def _update_logs_status_label(app, text):
    """Show or hide the log viewer status label with a pv progress line."""
    label = app.logs_status_label
    if text:
        label.set_text(text)
        label.show()
    else:
        label.set_text("")
        label.hide()


def _update_logs_path_label(app, path):
    """Show or hide the log viewer path line and sync the pop-out title.

    The pop-out window carries the loaded log's file name in its title so it
    stays identifiable while detached from the Logs tab (where the list with
    the file names remains).
    """
    label = app.logs_path_label
    if path:
        label.set_text(path)
        label.set_tooltip_text(path)
        label.show()
        app.logs_popout_window.set_title(f"{_LOGS_POPOUT_BASE_TITLE} — {os.path.basename(path)}")
    else:
        label.set_text("")
        label.set_tooltip_text("")
        label.hide()
        app.logs_popout_window.set_title(_LOGS_POPOUT_BASE_TITLE)


# Regex: ^(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2})_(\w+)_(.+)\.log$
# Purpose: Parse session log filenames into (date, time, type, name).
# Supports both new format (type first) and legacy format (gui first).
# Group 1: ISO date   e.g. "2026-05-11"
# Group 2: Time       e.g. "16-42-30"
# Group 3: Log type   e.g. "backup", "offsite", "gui", "scrub"
# Group 4: Base name  e.g. "gui", "profile-Daily", "offsite_backup"
# Examples:
#   "2026-05-11_16-42-30_backup_gui.log"              -> type=backup, name=gui
#   "2026-05-11_16-42-30_offsite_profile-Weekly.log"  -> type=offsite, name=profile-Weekly
#   "2026-05-11_16-42-30_gui_offsite_backup.log"      -> type=gui, name=offsite_backup (legacy)
#   "2026-11-14_00-00-01_scrub_profile-monthly.log"   -> type=scrub, name=profile-monthly
# Every profile tab type is core: the scheduled runners produce backup,
# offsite, restore, retention, and scrub logs, and the GUI/BackupRunner
# paths produce backup/offsite/restore/prune/dataset/gui logs.  A missing
# type here would bury that tab's run logs in the Miscellaneous list, where
# Dashboard "View Log" (main-list lookup only) cannot find them.
_LOG_FILENAME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2})_"
    r"(backup|offsite|restore|prune|retention|scrub|dataset|gui)_(.+)\.log$"
)

# Regex: ^(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2})_([A-Za-z0-9-]+)_(.+)\.log$
# Purpose: Parse any session-log filename whose type is outside the core set,
#          for the Miscellaneous list (bashinit's "cli" logs today, plus any
#          future writer type).  Core-typed files match _LOG_FILENAME_RE
#          first, so they never land here.  The type class excludes "_" so
#          the type/name split always falls on the first underscore after
#          the timestamp.
# Group 1: ISO date   e.g. "2026-10-21"
# Group 2: Time       e.g. "08-48-17"
# Group 3: Log type   e.g. "cli"
# Group 4: Base name  e.g. "switch-version"
# Examples:
#   "2026-10-21_08-48-17_cli_switch-version.log"     -> type=cli, name=switch-version
#   "2026-10-21_08-48-17_cli_iscsi-add-luns.log"     -> type=cli, name=iscsi-add-luns
#   "2026-10-21_06-00-01_backup_profile-daily.log"  -> routed to the main list instead
_MISC_LOG_FILENAME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2})_([A-Za-z0-9-]+)_(.+)\.log$"
)

_CHUNK_READ_BYTES = 256 * 1024  # 256 KB per "Show More" click

# Regex: # END: (?:rc=(\d+)|cancelled), duration=([\d.]+)s(?:, bytes=(\d+))?
# Purpose: Parse the structured trailer written by BackupRunner and profile_runner
#          to extract result code, duration, and optional bytes transferred.
# Group 1: Return code integer (only present for rc=N form)
# Group 2: Duration in seconds as float  e.g. "123.4"
# Group 3: Bytes transferred (optional)  e.g. "1073741824"
# Examples:
#   "# END: rc=0, duration=123.4s, bytes=1073741824" -> match
#   "# END: cancelled, duration=45.0s" -> match
#   "# END: rc=1, duration=9.0s" -> match
#   "2026-05-20 21:55:15  INFO: done" -> no match
_TRAILER_RE = re.compile(r"# END: (?:rc=(\d+)|cancelled), duration=([\d.]+)s(?:, bytes=(\d+))?")


def _filter_log_text(text, min_level):
    """Return only lines from *text* visible at *min_level*.

    Lines without a recognized level (e.g., raw subprocess output, END
    trailers) use the implied "(none)" level and are always displayed.
    """
    lines = text.splitlines(keepends=True)
    out = []
    for line in lines:
        level = parse_msg_level(line)
        if viewer_should_show(level, min_level):
            out.append(line)
    return "".join(out)


def _parse_log_filename(name):
    """Parse a log filename into (datetime_str, type, name) or None."""
    m = _LOG_FILENAME_RE.match(name)
    if not m:
        return None
    date_part, time_part, log_type, log_name = m.groups()
    dt = f"{date_part} {time_part.replace('-', ':')}"
    return dt, log_type, log_name


def _format_size(size):
    """Format byte size human-readably."""
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _scan_session_dir(app):
    """Scan SESSION_LOG_DIR once, splitting files into main-list and misc rows.

    Uses and updates the persistent log index so historical logs are not
    re-read on every refresh.  Every session-shaped file participates in the
    index pass regardless of which list shows it, so index entries are never
    dropped for files owned by the other list.
    """
    core_rows, misc_rows = [], []
    if not os.path.isdir(SESSION_LOG_DIR):
        return core_rows, misc_rows

    index = getattr(app, "_log_index", None)
    if index is None:
        index = LogIndex.load()
        app._log_index = index

    current_paths = set()
    index_file_name = ".log_index.json"
    for name in sorted(os.listdir(SESSION_LOG_DIR), reverse=True):
        if name.startswith(".") or name == index_file_name:
            continue
        path = os.path.join(SESSION_LOG_DIR, name)
        if not os.path.isfile(path):
            continue
        core_match = _LOG_FILENAME_RE.match(name)
        misc_match = None if core_match else _MISC_LOG_FILENAME_RE.match(name)
        if not core_match and not misc_match:
            continue
        date_part, time_part, log_type, log_name = (core_match or misc_match).groups()
        dt = f"{date_part} {time_part.replace('-', ':')}"

        current_paths.add(path)
        entry = index.update(path)

        size = entry.get("size", 0)
        status = entry.get("status", "Done")
        duration_str = ""
        bytes_str = ""
        if entry.get("duration") is not None:
            duration_str = format_duration(entry["duration"])
        if entry.get("bytes_transferred") is not None:
            bytes_str = _format_size(entry["bytes_transferred"])

        # Surface WARN/FATAL in the Status column for finished logs.
        if status not in ("Running", "Cancelled"):
            highest = entry.get("highest_level")
            if highest in ("WARN", "FATAL"):
                status = highest.title()

        row = (dt, log_type, log_name, status, _format_size(size), duration_str, bytes_str, path)
        if core_match:
            core_rows.append(row)
        else:
            misc_rows.append(row)

    index.remove_missing(current_paths)
    index.save()

    return core_rows, misc_rows


def _scan_logs(app):
    """Return rows for the main log list (core session types plus cron)."""
    rows, _misc_rows = _scan_session_dir(app)
    rows.extend(_scan_cron_log_rows(app))
    return rows


def _scan_misc_logs(app):
    """Return rows for the Miscellaneous list.

    Everything session-shaped that is not a core type — bashinit's "cli"
    logs and any future writer type — plus the persistent scrub-manager and
    rsync-pull logs with their rotations.  Persistent rows bypass the
    session-log index on purpose, exactly like the cron rows.
    """
    _core_rows, rows = _scan_session_dir(app)
    rows.extend(_scan_persistent_log_rows(app))
    return rows


def _scan_log_and_rotations(log_path, type_label):
    """Return rows for a persistent log and its logrotate copies.

    Unlike session logs these have no filename-encoded start time and no
    structured trailer, so Date/Time is the file's last-write time and
    Status is blank.  Each rotation (foo.log.1, foo.log.1.gz, ...) is a row
    of its own.
    """
    rows = []
    directory, base = os.path.split(log_path)
    if not os.path.isdir(directory):
        return rows
    prefix = base + "."
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if name != base and not name.startswith(prefix):
            continue
        if not os.path.isfile(path):
            continue
        try:
            dt = datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M:%S")
            size = os.path.getsize(path)
        except OSError:
            continue
        rows.append((dt, type_label, name, "—", _format_size(size), "", "", path))
    return rows


def _scan_cron_log_rows(app):
    """Return main-list rows for the cron log and its logrotate copies."""
    cron_log = get_paths_config(app.config, persist=False)["cron_log"]
    return _scan_log_and_rotations(cron_log, "cron")


# Persistent logs listed in the Miscellaneous section: paths-config key and
# the Type label shown for the live file and each of its rotations.
_PERSISTENT_LOG_SPECS = (
    ("scrub_manager_log", "scrub"),
    ("rsync_pull_log", "rsync"),
    ("rewrite_data_log", "rewrite"),
)


def _scan_persistent_log_rows(app):
    """Return Miscellaneous-list rows for the persistent product logs."""
    paths_cfg = get_paths_config(app.config, persist=False)
    rows = []
    for key, type_label in _PERSISTENT_LOG_SPECS:
        rows.extend(_scan_log_and_rotations(paths_cfg.get(key, ""), type_label))
    return rows


def _on_logs_popout_toggled(button, app, viewer_box, viewer_frame, outer):
    """Toggle the Logs tab viewer between the tab and a pop-out window."""
    if button.get_active():
        # Remove the entire viewer pane from the Logs tab and host it in the
        # pop-out window.  viewer_box must be explicitly removed from its
        # frame before it can be reparented into the pop-out window.
        # Apply saved geometry after the window is shown so the window
        # manager honours the requested size and position, matching the
        # info-panel pop-out in gui_helpers.
        outer.remove(viewer_frame)
        viewer_frame.remove(viewer_box)
        app.logs_popout_window.box.pack_start(viewer_box, True, True, 0)
        app.logs_popout_window.show_all()
        state = get_ui_state(app.config).get("logs_log_window", {})
        if state.get("width") and state.get("height"):
            app.logs_popout_window.resize(state["width"], state["height"])
        if state.get("x") is not None and state.get("y") is not None:
            app.logs_popout_window.move(state["x"], state["y"])
    else:
        # Persist geometry before reparenting/hiding.
        if hasattr(app, "_ui_state") and app._ui_state is not None:
            app._ui_state.flush()
        app.logs_popout_window.box.remove(viewer_box)
        viewer_frame.add(viewer_box)
        outer.pack_start(viewer_frame, True, True, 0)
        viewer_frame.show_all()
        app.logs_popout_window.hide()


def _make_log_view_columns(view, type_tooltip=None, header_tooltips=True):
    """Attach the shared column set to a log-list treeview.

    Cells ellipsize on every list. Column headings carry tooltips only
    when *header_tooltips* is set (via the shared
    ``set_column_header_tooltip``, which arms the full heading); the
    Miscellaneous list runs heading-free by request, so it passes False
    and keeps the plain default headings (*type_tooltip*, the per-list
    Type text, is unused then).
    """
    cols = [
        (COL_DATETIME, "Date/Time", 160, "Session log timestamp"),
        (COL_TYPE, "Type", 70, type_tooltip),
        (COL_NAME, "Name", 140, "Name of the operation or profile"),
        (COL_STATUS, "Status", 70, "Completion status"),
        (COL_SIZE, "Log Size", 65, "Size of the log file on disk"),
        (COL_DURATION, "Duration", 65, "Elapsed run time"),
        (COL_BYTES, "Transfer", 70, "Bytes transferred during the operation"),
    ]
    for col_idx, title_text, width, tooltip in cols:
        renderer = Gtk.CellRendererText()
        renderer.set_property("editable", False)
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        if col_idx == COL_DATETIME:
            set_monospace_font(renderer)
        column = Gtk.TreeViewColumn(title_text, renderer, text=col_idx)
        configure_treeview_column(column, width=width)
        column.set_sort_column_id(col_idx)

        if header_tooltips:
            set_column_header_tooltip(column, title_text, tooltip)

        view.append_column(column)


def create_logs_page(app):
    """Build and return the Logs tab widget."""
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    outer.set_margin_start(10)
    outer.set_margin_end(10)
    outer.set_margin_top(10)
    outer.set_margin_bottom(10)

    # Title
    title = Gtk.Label()
    title.set_markup("<big><b>Logs</b></big>")
    title.set_halign(Gtk.Align.START)
    outer.pack_start(title, False, False, 0)
    outer.pack_start(Gtk.Separator(), False, False, 0)

    # Success-rate summary
    app.logs_success_rate_label = Gtk.Label()
    app.logs_success_rate_label.set_halign(Gtk.Align.START)
    _update_success_rate_label(app)
    outer.pack_start(app.logs_success_rate_label, False, False, 0)

    # Controls row — retention days and viewer level filter
    controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    controls.set_margin_bottom(5)

    controls.pack_start(Gtk.Label(label="Retention (days):"), False, False, 0)
    app.logs_retention_spin = Gtk.SpinButton()
    app.logs_retention_spin.set_range(0, 3650)
    app.logs_retention_spin.set_increments(1, 10)
    app.logs_retention_spin.set_value(get_log_retention_days(app.config))
    app.logs_retention_spin.connect("value-changed", _on_retention_changed, app)
    controls.pack_start(app.logs_retention_spin, False, False, 0)

    outer.pack_start(controls, False, False, 0)

    # Top pane: log list
    app.logs_store = Gtk.ListStore(str, str, str, str, str, str, str, str)
    app.logs_view = Gtk.TreeView(model=app.logs_store)
    app.logs_view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    app.logs_view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
    enable_ctrl_click_deselect(app.logs_view)

    _make_log_view_columns(
        app.logs_view,
        "Log type: backup, offsite, restore, prune, dataset, gui, or cron",
    )
    # Cells ellipsize; the shared handler shows the full text on hover. The
    # visible columns (0-6) match their store positions; the hidden path
    # column trails at the end.
    attach_cell_tooltips(app.logs_view, app.logs_store)
    app._ui_state.bind_treeview(app.logs_view, "logs_view")

    list_scroll = capped_treeview_scroll(app.logs_view)
    # Non-expanding: the list is only as tall as its rows (up to the
    # 20-row cap); the Log Viewer below absorbs the leftover page space.
    outer.pack_start(list_scroll, False, False, 0)

    # Miscellaneous logs — collapsed section between the main list and the
    # viewer.  Holds the high-volume non-runner logs (CLI script sessions,
    # scrub-manager, rsync-pull) so the main list stays focused on runner
    # output.  Either list feeds the shared Log Viewer below.
    # No tooltip anywhere in this section — not on the expander either:
    # a widget without its own tooltip shows the nearest armed ancestor's,
    # so one tooltip on the expander would surface over the whole treeview.
    app.logs_misc_expander = Gtk.Expander(label="Miscellaneous Logs (0)")
    misc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    app.logs_misc_store = Gtk.ListStore(str, str, str, str, str, str, str, str)
    app.logs_misc_view = Gtk.TreeView(model=app.logs_misc_store)
    app.logs_misc_view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    app.logs_misc_view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
    enable_ctrl_click_deselect(app.logs_misc_view)

    _make_log_view_columns(app.logs_misc_view, header_tooltips=False)
    # Clipped-cell tooltips apply here like on every other table; the
    # heading- and expander-free guarantee is unchanged (the handler shows
    # only the hovered cell's own text, and only where it clips).
    attach_cell_tooltips(app.logs_misc_view, app.logs_misc_store)
    app._ui_state.bind_treeview(app.logs_misc_view, "logs_misc_view")

    misc_scroll = capped_treeview_scroll(app.logs_misc_view)
    misc_box.pack_start(misc_scroll, False, False, 0)
    app.logs_misc_expander.add(misc_box)
    outer.pack_start(app.logs_misc_expander, False, False, 0)

    # Bottom pane: log viewer
    viewer_frame = Gtk.Frame()
    viewer_frame.set_label_widget(bold_label("Log Viewer"))
    viewer_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    viewer_box.set_margin_start(5)
    viewer_box.set_margin_end(5)
    viewer_box.set_margin_top(5)
    viewer_box.set_margin_bottom(5)
    viewer_frame.add(viewer_box)
    outer.pack_start(viewer_frame, True, True, 0)

    app.logs_text = Gtk.TextView()
    app.logs_text.set_editable(False)
    app.logs_text.set_cursor_visible(False)
    app.logs_text.set_wrap_mode(Gtk.WrapMode.CHAR)
    app.logs_text.set_monospace(True)
    app.logs_text.set_left_margin(5)
    app.logs_text.set_right_margin(5)
    app.logs_text_scroll = Gtk.ScrolledWindow()
    app.logs_text_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    app.logs_text_scroll.set_min_content_height(200)
    app.logs_text_scroll.add(app.logs_text)

    restore_log_font_scale(app, app.logs_text, LOG_FONT_STATE_LOGS)

    # Viewer toolbar: level filter + short-prefix toggle + search + pop-out.
    # Packed below the text view (bottom bar of the viewer pane).
    app.logs_viewer_level = DEFAULT_MSG_LEVEL
    app.logs_level_combo = Gtk.ComboBoxText()
    for level in MSG_LEVELS:
        app.logs_level_combo.append_text(level)
    app.logs_level_combo.set_active(MSG_LEVELS.index(app.logs_viewer_level))
    app.logs_level_combo.set_tooltip_text("Filter messages shown in the log viewer")
    app.logs_level_combo.connect("changed", _on_logs_level_changed, app)

    app.logs_short_prefix = True
    app._logs_short_prefix_toggle = Gtk.ToggleButton(label="Short prefix")
    app._logs_short_prefix_toggle.set_active(True)
    app._logs_short_prefix_toggle.set_tooltip_text("Show only the time in the log viewer")
    app._logs_short_prefix_toggle.connect("toggled", _on_logs_short_prefix_toggled, app)

    viewer_toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    viewer_toolbar.pack_start(Gtk.Label(label="Level:"), False, False, 0)
    viewer_toolbar.pack_start(app.logs_level_combo, False, False, 0)
    viewer_toolbar.pack_start(app._logs_short_prefix_toggle, False, False, 0)

    # Search bar inside viewer pane
    app.logs_search = TextViewSearch(app.logs_text)
    search_box = app.logs_search.widget
    viewer_toolbar.pack_start(search_box, True, True, 0)

    # Pop-out toggle button for log viewer
    app._logs_popout_toggle = Gtk.ToggleButton()
    app._logs_popout_toggle.set_image(
        Gtk.Image.new_from_icon_name("window-new", Gtk.IconSize.BUTTON)
    )
    app._logs_popout_toggle.set_tooltip_text("Pop out log viewer into a separate window")
    app._logs_popout_toggle.connect(
        "toggled", _on_logs_popout_toggled, app, viewer_box, viewer_frame, outer
    )
    viewer_toolbar.pack_start(app._logs_popout_toggle, False, False, 0)

    # Path line above the text view: the full path of the log in the viewer.
    # Hidden until a log is selected; ellipsized from the left so the file
    # name stays visible when the directory prefix is cut.
    app.logs_path_label = Gtk.Label()
    app.logs_path_label.set_halign(Gtk.Align.START)
    app.logs_path_label.set_selectable(True)
    app.logs_path_label.set_ellipsize(Pango.EllipsizeMode.START)
    app.logs_path_label.set_no_show_all(True)
    app.logs_path_label.get_style_context().add_class("status-bar-label")
    app.logs_path_label.set_margin_start(5)
    app.logs_path_label.set_margin_end(5)
    app.logs_path_label.set_margin_top(2)
    app.logs_path_label.set_margin_bottom(2)
    viewer_box.pack_start(app.logs_path_label, False, False, 0)

    viewer_box.pack_start(app.logs_text_scroll, True, True, 0)

    app.logs_status_label = Gtk.Label()
    app.logs_status_label.set_halign(Gtk.Align.START)
    app.logs_status_label.set_ellipsize(Pango.EllipsizeMode.END)
    app.logs_status_label.set_no_show_all(True)
    app.logs_status_label.get_style_context().add_class("status-bar-label")
    app.logs_status_label.set_margin_start(5)
    app.logs_status_label.set_margin_end(5)
    app.logs_status_label.set_margin_top(2)
    app.logs_status_label.set_margin_bottom(2)
    viewer_box.pack_start(app.logs_status_label, False, False, 0)

    # Create pop-out window for log viewer (hidden by default)
    app.logs_popout_window = LogPopoutWindow(
        app,
        title=_LOGS_POPOUT_BASE_TITLE,
        toggle_widget=app._logs_popout_toggle,
    )
    if hasattr(app, "_ui_state") and app._ui_state is not None:
        app._ui_state.bind_popout(app.logs_popout_window, "logs_log_window")

    # Show More button (hidden until needed)
    app.logs_show_more_btn = Gtk.Button(label="Show More")
    app.logs_show_more_btn.set_no_show_all(True)
    app.logs_show_more_btn.hide()
    app.logs_show_more_btn.connect("clicked", lambda _b: _load_next_chunk(app))
    viewer_box.pack_start(app.logs_show_more_btn, False, False, 0)

    # Load Full Log button for large files (hidden until needed)
    app.logs_load_full_btn = Gtk.Button(label="Load Full Log")
    app.logs_load_full_btn.set_no_show_all(True)
    app.logs_load_full_btn.hide()
    app.logs_load_full_btn.set_tooltip_text(
        "Load the entire log file (may be slow for very large files)"
    )
    app.logs_load_full_btn.connect("clicked", lambda _b: _on_load_full_log_clicked(app))
    viewer_box.pack_start(app.logs_load_full_btn, False, False, 0)

    # Toolbar last: Level, Short prefix, Search, and the pop-out/dock button
    # form the bottom bar of the viewer pane.
    viewer_box.pack_start(viewer_toolbar, False, False, 0)

    # Track current file and read offset for chunked loading
    app._logs_current_path = None
    app._logs_read_offset = 0
    app._logs_file_size = 0
    app._logs_full_mode = False
    app._logs_tail_timer = None
    app._logs_sync_debounce_id = None
    # True while one list's selection handler clears the other list's
    # selection, so the clear does not re-enter the handler.
    app._logs_clearing_other_view = False

    # Selection change loads the shared viewer and updates action button
    # sensitivity.  Selecting in either list clears the other so the viewer
    # always has a single source.
    for view in (app.logs_view, app.logs_misc_view):
        view_selection = view.get_selection()
        view_selection.connect("changed", _on_selection_changed, app, view)
        view_selection.connect("changed", _on_logs_selection_changed, app)

        # Right-click context menu
        view.connect("button-press-event", _on_log_button_press, app)

    # Initial load
    _sync_log_list(app)

    # Prune logs older than the configured retention. This is a safety net for
    # dev/GUI-only systems where profile_runner.py does not run regularly.
    days = get_log_retention_days(app.config)
    if days > 0:
        removed = prune_old_logs(days)
        if removed:
            _sync_log_list(app)

    # Default sort descending by Date/Time
    app.logs_store.set_sort_column_id(COL_DATETIME, Gtk.SortType.DESCENDING)

    # Restore the popped-out log viewer state after the main window is realized.
    logs_window_state = get_ui_state(app.config).get("logs_log_window", {})
    if logs_window_state.get("popped_out"):
        app.connect("realize", lambda _w: app._logs_popout_toggle.set_active(True))

    # Watch the sessions directory for async updates
    dir_file = Gio.File.new_for_path(SESSION_LOG_DIR)
    app._logs_file_monitor = dir_file.monitor_directory(Gio.FileMonitorFlags.NONE, None)
    app._logs_file_monitor.connect("changed", _on_dir_changed, app)

    scrolled = Gtk.ScrolledWindow()
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scrolled.add(outer)
    # The page viewport must size its content by NATURAL height: the two
    # log lists sit in their own capped scrolled windows whose minimum
    # heights are tiny, and the default MINIMUM policy would clamp the
    # page box to the window height and crush both table windows toward
    # that minimum (dashboard-page idiom).
    viewport = scrolled.get_child()
    if viewport is not None and hasattr(viewport, "set_vscroll_policy"):
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
    return scrolled


def _sync_log_list(app):
    """Rescan the log directories and update both lists incrementally.

    Preserves each list's current selection and viewer state when the
    selected file still exists.  Only reloads the viewer when the selection
    actually changes.
    """
    _update_log_store(app, app.logs_view, _scan_logs(app))
    misc_rows = _scan_misc_logs(app)
    _update_log_store(app, app.logs_misc_view, misc_rows)

    expander = getattr(app, "logs_misc_expander", None)
    if expander is not None:
        expander.set_label(f"Miscellaneous Logs ({len(misc_rows)})")

    _update_success_rate_label(app)


def _update_log_store(app, view, current_rows):
    """Incrementally sync *view*'s store to *current_rows*.

    Rows for files that no longer exist are removed, existing rows are
    updated in place, and new rows are appended.  The selection is restored
    for paths that still exist.
    """
    store = view.get_model()
    selection = view.get_selection()
    model, pathlist = selection.get_selected_rows()
    selected_paths = {model.get_value(model.get_iter(p), COL_PATH) for p in pathlist}

    current_by_path = {r[COL_PATH]: r for r in current_rows}

    # Remove rows for files that no longer exist
    iters_to_remove = []
    tree_iter = store.get_iter_first()
    while tree_iter:
        path = store.get_value(tree_iter, COL_PATH)
        if path not in current_by_path:
            iters_to_remove.append(tree_iter)
        tree_iter = store.iter_next(tree_iter)
    for tree_iter in iters_to_remove:
        store.remove(tree_iter)

    # Update existing rows and add new ones
    for row_data in current_rows:
        path = row_data[COL_PATH]
        found = False
        tree_iter = store.get_iter_first()
        while tree_iter:
            if store.get_value(tree_iter, COL_PATH) == path:
                found = True
                for col, val in enumerate(row_data):
                    store.set_value(tree_iter, col, val)
                break
            tree_iter = store.iter_next(tree_iter)
        if not found:
            store.append(row_data)

    store.set_sort_column_id(COL_DATETIME, Gtk.SortType.DESCENDING)

    # Restore multi-selection for paths that still exist
    if selected_paths:
        tree_iter = store.get_iter_first()
        while tree_iter:
            path = store.get_value(tree_iter, COL_PATH)
            if path in selected_paths:
                selection.select_iter(tree_iter)
            tree_iter = store.iter_next(tree_iter)


def select_log_by_path(app, path):
    """Refresh the log list and select the row whose path matches.

    Returns True if the entry was found and selected, False otherwise.
    """
    if not path:
        return False
    _sync_log_list(app)
    tree_iter = app.logs_store.get_iter_first()
    while tree_iter:
        if app.logs_store.get_value(tree_iter, COL_PATH) == path:
            selection = app.logs_view.get_selection()
            selection.unselect_all()
            selection.select_iter(tree_iter)
            return True
        tree_iter = app.logs_store.iter_next(tree_iter)
    return False


def _on_dir_changed(_monitor, _file_obj, _other_file, event_type, app):
    """Debounced handler for directory change events."""
    if event_type not in (
        Gio.FileMonitorEvent.CHANGED,
        Gio.FileMonitorEvent.CREATED,
        Gio.FileMonitorEvent.DELETED,
        Gio.FileMonitorEvent.CHANGES_DONE_HINT,
    ):
        return
    # The log index and its atomic-rename temp files also live in this
    # directory; reacting to our own index writes would retrigger the
    # rescan continuously. Session logs never start with ".".
    if _file_obj is not None:
        basename = _file_obj.get_basename()
        if basename and basename.startswith("."):
            return
    if app._logs_sync_debounce_id is not None:
        GLib.source_remove(app._logs_sync_debounce_id)
    app._logs_sync_debounce_id = GLib.timeout_add(500, _do_sync_log_list, app)


def _do_sync_log_list(app):
    """Run the actual sync after the debounce period."""
    app._logs_sync_debounce_id = None
    _sync_log_list(app)
    return False


def _refresh_log_search(app, new_text, force=False):
    """Fold newly appended log text into the viewer search, if one is active.

    Matches are stored as character offsets, which appends do not disturb,
    but occurrences of the query in the new text are only highlighted and
    counted when the refresh is run.  *force* resynchronizes even when the
    new text lacks the query: the buffer-trim in _tail_log_file deletes
    leading text, which shifts every stored offset and would otherwise
    leave highlights and the counter pointing at the wrong places.
    """
    search = app.logs_search
    query = search.entry.get_text()
    if query and (force or query.lower() in new_text.lower()):
        search.refresh()


def _tail_log_file(app):
    """Periodic callback to append new lines from a running log file."""
    path = app._logs_current_path
    if not path or not os.path.isfile(path):
        app._logs_tail_timer = None
        _update_logs_status_label(app, "")
        return False

    try:
        size = os.path.getsize(path)
    except OSError:
        app._logs_tail_timer = None
        _update_logs_status_label(app, "")
        return False

    if size < app._logs_file_size:
        # File shrank — stop tailing
        app._logs_tail_timer = None
        _update_logs_status_label(app, "")
        return False

    if size > app._logs_file_size:
        try:
            with open(path, "rb") as fh:
                fh.seek(app._logs_read_offset)
                data = fh.read()
                app._logs_read_offset = fh.tell()
        except OSError as e:
            log_msg(f"WARN: Could not tail log file: {e}")
            return True

        if data:
            text = data.decode("utf-8", errors="replace")
            app._logs_file_size = size

            # Update the persistent index for the current file.
            index = getattr(app, "_log_index", None)
            if index is not None:
                entry = index.get(path)
                if entry is None:
                    index.update(path)
                else:
                    from log_index import update_entry_incrementally

                    old = dict(entry)
                    update_entry_incrementally(entry, path)
                    index._set(path, entry, old)
                index.save()

            filtered = _filter_log_text(text, app.logs_viewer_level)
            if filtered:
                if getattr(app, "logs_short_prefix", True):
                    filtered = format_log_text_short(filtered)
                buf = app.logs_text.get_buffer()

                # Prevent the live tail buffer from growing without bound.
                current_chars = buf.get_char_count()
                new_chars = len(filtered)
                truncated = False
                if current_chars + new_chars > MAX_VIEWER_BUFFER_CHARS:
                    drop_target = (current_chars + new_chars) // 2
                    drop_end = buf.get_iter_at_offset(drop_target)
                    buf.delete(buf.get_start_iter(), drop_end)
                    truncated = True
                    log_msg("WARN: Log viewer buffer truncated to prevent excessive memory use")

                # Only auto-scroll if the user is already near the bottom
                vadj = app.logs_text_scroll.get_vadjustment()
                at_bottom = vadj.get_value() >= vadj.get_upper() - vadj.get_page_size() - 5

                end_iter = buf.get_end_iter()
                buf.insert(end_iter, filtered)

                if at_bottom:
                    scroll_mark = buf.create_mark(None, buf.get_end_iter(), False)
                    app.logs_text.scroll_to_mark(scroll_mark, 0.0, False, 0.0, 0.0)
                    buf.delete_mark(scroll_mark)

                _refresh_log_search(app, filtered, truncated)

            _update_logs_status_label(app, _last_pv_line(text))

            if "# END:" in text:
                _update_logs_status_label(app, "")
                app._logs_tail_timer = None
                _sync_log_list(app)
                return False

    return True


def _on_log_button_press(treeview, event, app):
    """Handle right-click on the log list to show a context menu."""
    if event.button != 3:  # Right-click only
        return False

    # Get the row under the cursor
    path_info = treeview.get_path_at_pos(int(event.x), int(event.y))
    if path_info is None:
        return False
    tree_path, _column, _cell_x, _cell_y = path_info

    # Select the row that was right-clicked if it is not already selected
    selection = treeview.get_selection()
    if not selection.path_is_selected(tree_path):
        selection.unselect_all()
        selection.select_path(tree_path)

    model = treeview.get_model()
    tree_iter = model.get_iter(tree_path)
    log_path = model.get_value(tree_iter, COL_PATH)

    menu = Gtk.Menu()
    copy_item = Gtk.MenuItem(label="Copy path to clipboard")
    copy_item.connect(
        "activate",
        lambda _i: _copy_log_path_to_clipboard(log_path),
    )
    menu.append(copy_item)

    delete_item = Gtk.MenuItem(label="Delete selected log(s)")
    delete_item.connect("activate", lambda _i: _on_delete_selected(app))
    menu.append(delete_item)

    menu.show_all()
    menu.popup_at_pointer(event)
    return True


def _copy_log_path_to_clipboard(log_path):
    """Copy the given log file path to the desktop clipboard."""
    clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    clipboard.set_text(log_path, -1)
    clipboard.store()
    log_msg(f"VERB: Copied log path to clipboard: {log_path}")


def _setup_logs_actions(app):
    """Initialise Logs tab action button states after the buttons exist."""
    _on_logs_selection_changed(app.logs_view.get_selection(), app)


def _count_selected_log_rows(app):
    """Return the number of rows selected across both log lists."""
    count = 0
    for view in (app.logs_view, getattr(app, "logs_misc_view", None)):
        if view is None:
            continue
        count += view.get_selection().count_selected_rows()
    return count


def _on_logs_selection_changed(selection, app):
    """Enable or disable the Delete Selected action button."""
    button = getattr(app, "_logs_delete_button", None)
    if button is None:
        return
    button.set_sensitive(_count_selected_log_rows(app) > 0)


def _load_gzip_into_viewer(app, path):
    """Load a gzip-compressed log rotation into the viewer.

    gzip streams cannot be seeked, so the chunked Show More / Load Full
    machinery does not apply: the file is decompressed up front (bounded by
    a hard cap) and, past the viewer threshold, only the tail is kept with
    the same note style used for plain files.
    """
    app.logs_show_more_btn.hide()
    app.logs_load_full_btn.hide()
    try:
        with gzip.open(path, "rb") as fh:
            data = fh.read(MAX_GZIP_DECOMPRESSED_BYTES + 1)
    except (OSError, EOFError) as e:
        log_msg(f"WARN: Could not read compressed log file: {e}")
        return

    buf = app.logs_text.get_buffer()
    if len(data) <= MAX_VIEWER_FULL_READ_BYTES:
        text = data.decode("utf-8", errors="replace")
        buf.set_text("")
    else:
        tail = data[-MAX_VIEWER_FULL_READ_BYTES:]
        newline = tail.find(b"\n")
        if newline != -1:
            tail = tail[newline + 1 :]  # discard the likely-partial first line
        text = tail.decode("utf-8", errors="replace")
        header = (
            f"[Log decompresses to {_format_size(len(data))}; showing last "
            f"{_format_size(MAX_VIEWER_FULL_READ_BYTES)}.]\n"
        )
        buf.set_text(header)

    filtered = _filter_log_text(text, app.logs_viewer_level)
    if filtered:
        if getattr(app, "logs_short_prefix", True):
            filtered = format_log_text_short(filtered)
        end_iter = buf.get_end_iter()
        buf.insert(end_iter, filtered)


def _load_log_into_viewer(app):
    """Load the current log file into the viewer, tail-first if it is huge."""
    path = app._logs_current_path
    if not path or not os.path.isfile(path):
        return

    if path.endswith(".gz"):
        _load_gzip_into_viewer(app, path)
        return

    size = app._logs_file_size
    buf = app.logs_text.get_buffer()
    app.logs_show_more_btn.hide()
    app.logs_load_full_btn.hide()

    if not getattr(app, "_logs_full_mode", False) and size > MAX_VIEWER_FULL_READ_BYTES:
        # Tail-only mode: show the last MAX_VIEWER_FULL_READ_BYTES plus a header.
        try:
            with open(path, "rb") as fh:
                fh.seek(max(0, size - MAX_VIEWER_FULL_READ_BYTES))
                fh.readline()  # discard the likely-partial first line
                app._logs_read_offset = fh.tell()
        except OSError as e:
            log_msg(f"WARN: Could not seek log file: {e}")
            return

        header = (
            f"[Log file is {_format_size(size)}; showing last "
            f"{_format_size(MAX_VIEWER_FULL_READ_BYTES)}. "
            f"Use 'Load Full Log' to read from the beginning.]\n"
        )
        buf.set_text(header)
        _load_next_chunk(app)
        while app.logs_show_more_btn.get_visible():
            _load_next_chunk(app)
        app.logs_load_full_btn.show()
    else:
        # Full-file mode (default for files under the threshold).
        app._logs_read_offset = 0
        _load_next_chunk(app)
        while app.logs_show_more_btn.get_visible():
            _load_next_chunk(app)


def _on_load_full_log_clicked(app):
    """Prompt and switch the viewer from tail mode to full-file mode."""
    path = app._logs_current_path
    if not path:
        return
    try:
        size = os.path.getsize(path)
    except OSError:
        return

    if size > MAX_VIEWER_FULL_READ_BYTES:
        dialog = Gtk.MessageDialog(
            transient_for=app.get_active_window(),
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=(
                f"The log file is {_format_size(size)}. Loading it fully "
                f"may be slow or use a lot of memory. Continue?"
            ),
        )
        response = run_dialog(dialog)
        dialog.destroy()
        if response != Gtk.ResponseType.YES:
            return

    app._logs_full_mode = True
    app.logs_text.get_buffer().set_text("")
    _load_log_into_viewer(app)


def _on_selection_changed(selection, app, source_view):
    """Load the selected log file into the shared viewer.

    *source_view* is the treeview whose selection changed.  The other list's
    selection is cleared first so both lists cannot claim the viewer at
    once; the re-entrancy guard stops that clear from bouncing back into
    this handler.
    """
    if getattr(app, "_logs_clearing_other_view", False):
        return

    other_view = app.logs_misc_view if source_view is app.logs_view else app.logs_view
    other_selection = other_view.get_selection()
    if other_selection.count_selected_rows():
        app._logs_clearing_other_view = True
        try:
            other_selection.unselect_all()
        finally:
            app._logs_clearing_other_view = False

    # Stop any existing tail timer
    if app._logs_tail_timer is not None:
        GLib.source_remove(app._logs_tail_timer)
        app._logs_tail_timer = None

    model, pathlist = selection.get_selected_rows()
    if not pathlist:
        app.logs_text.get_buffer().set_text("")
        app._logs_current_path = None
        app.logs_show_more_btn.hide()
        app.logs_load_full_btn.hide()
        app.logs_search.clear()
        _update_logs_status_label(app, "")
        _update_logs_path_label(app, None)
        return

    tree_iter = model.get_iter(pathlist[0])
    path = model.get_value(tree_iter, COL_PATH)
    status = model.get_value(tree_iter, COL_STATUS)

    # If the same file is already loaded, just restart tailing when running
    if path == app._logs_current_path:
        if status == "Running":
            app._logs_tail_timer = GLib.timeout_add_seconds(1, _tail_log_file, app)
        return

    app._logs_current_path = path
    _update_logs_path_label(app, path)
    app._logs_read_offset = 0
    app._logs_full_mode = False
    try:
        app._logs_file_size = os.path.getsize(path)
    except OSError:
        app._logs_file_size = 0

    query = app.logs_search.entry.get_text()
    app.logs_search.clear(keep_query=True)
    buf = app.logs_text.get_buffer()
    buf.set_text("")

    # Load all existing chunks so the viewer is at the current end
    _load_log_into_viewer(app)

    if query:
        app.logs_search.search()

    if status == "Running":
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        _update_logs_status_label(app, _last_pv_line(text))
    else:
        _update_logs_status_label(app, "")

    # Start tailing if the log is still running
    if status == "Running":
        app._logs_tail_timer = GLib.timeout_add_seconds(1, _tail_log_file, app)


def _on_logs_short_prefix_toggled(button, app):
    """Re-load the current log with the short- or full-prefix display."""
    app.logs_short_prefix = button.get_active()
    if not app._logs_current_path:
        return

    vadj = app.logs_text_scroll.get_vadjustment()
    old_value = vadj.get_value()
    old_upper = vadj.get_upper()

    app.logs_text.get_buffer().set_text("")
    _load_log_into_viewer(app)

    query = app.logs_search.entry.get_text()
    if query:
        app.logs_search.search()

    def _restore_scroll():
        new_upper = vadj.get_upper()
        new_page = vadj.get_page_size()
        if old_upper > new_page:
            ratio = old_value / (old_upper - new_page)
        else:
            ratio = 0.0
        target = ratio * max(0, new_upper - new_page)
        vadj.set_value(min(target, new_upper - new_page))
        return False

    GLib.idle_add(_restore_scroll)


def _on_logs_level_changed(combo, app):
    """Apply the selected level filter to the current log viewer contents."""
    active = combo.get_active_text()
    if active is None or active == app.logs_viewer_level:
        return
    app.logs_viewer_level = active

    vadj = app.logs_text_scroll.get_vadjustment()
    old_value = vadj.get_value()
    old_upper = vadj.get_upper()

    # Re-read the file with the new filter (respecting tail/full mode).
    app.logs_text.get_buffer().set_text("")
    _load_log_into_viewer(app)

    query = app.logs_search.entry.get_text()
    if query:
        app.logs_search.search()

    def _restore_scroll():
        new_upper = vadj.get_upper()
        new_page = vadj.get_page_size()
        if old_upper > new_page:
            ratio = old_value / (old_upper - new_page)
        else:
            ratio = 0.0
        target = ratio * max(0, new_upper - new_page)
        vadj.set_value(min(target, new_upper - new_page))
        return False

    GLib.idle_add(_restore_scroll)


def _load_next_chunk(app):
    """Read the next chunk of the current log file into the viewer."""
    path = app._logs_current_path
    if not path or not os.path.isfile(path):
        return

    try:
        with open(path, "rb") as fh:
            fh.seek(app._logs_read_offset)
            data = fh.read(_CHUNK_READ_BYTES)
            app._logs_read_offset = fh.tell()
    except OSError as e:
        log_msg(f"WARN: Could not read log file: {e}")
        return

    if not data:
        app.logs_show_more_btn.hide()
        return

    text = data.decode("utf-8", errors="replace")
    filtered = _filter_log_text(text, app.logs_viewer_level)
    if filtered:
        if getattr(app, "logs_short_prefix", True):
            filtered = format_log_text_short(filtered)
        buf = app.logs_text.get_buffer()
        end_iter = buf.get_end_iter()
        buf.insert(end_iter, filtered)

    # Show/hide Show More button
    if app._logs_read_offset < app._logs_file_size:
        app.logs_show_more_btn.show()
    else:
        app.logs_show_more_btn.hide()


def _on_delete_selected(app):
    """Delete all selected log files after confirmation."""
    paths = []
    for view in (app.logs_view, getattr(app, "logs_misc_view", None)):
        if view is None:
            continue
        selection = view.get_selection()
        model, pathlist = selection.get_selected_rows()
        for tree_path in pathlist:
            paths.append(model.get_value(model.get_iter(tree_path), COL_PATH))

    if not paths:
        log_msg("WARN: No log selected")
        return

    count = len(paths)
    names = [os.path.basename(p) for p in paths]
    preview = ", ".join(names[:3])
    if count > 3:
        preview += f" and {count - 3} more"

    dlg = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.YES_NO,
        text=f"Delete {count} selected log files?",
    )
    dlg.format_secondary_text(f"{preview}\nThis cannot be undone.")
    response = run_dialog(dlg)
    dlg.destroy()
    if response != Gtk.ResponseType.YES:
        return

    deleted = 0
    index = getattr(app, "_log_index", None)
    for path in paths:
        name = os.path.basename(path)
        try:
            os.remove(path)
            if index is not None:
                index.remove(path)
            log_msg(f"INFO: Deleted log: {name}")
            deleted += 1
        except OSError as e:
            log_msg(f"WARN: Could not delete log '{name}': {e}")

    if index is not None:
        index.save()

    if deleted:
        _sync_log_list(app)


def _on_prune_old(app):
    """Prune log files older than the configured retention."""
    days = int(app.logs_retention_spin.get_value())
    prune_old_logs(days)
    _sync_log_list(app)


def _update_success_rate_label(app):
    """Refresh the success-rate summary label from the history file."""
    try:
        days = get_history_retention_days(app.config)
        success, total, percent = get_success_rate(load_history(), days)
        if total == 0:
            text = "Success rate: no history yet"
        else:
            text = f"Success rate ({days} days): {percent} % ({success} / {total})"
    except Exception as e:
        log_msg(f"WARN: Could not compute success rate: {e}")
        text = "Success rate: unavailable"
    app.logs_success_rate_label.set_text(text)


def _on_retention_changed(spin, app):
    """Persist retention days when the spin button changes."""
    days = int(spin.get_value())
    try:
        save_log_retention_days(app.config, days)
    except ValueError as e:
        log_msg(f"WARN: {e}")
