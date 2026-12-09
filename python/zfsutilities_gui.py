#!/usr/bin/env python3
"""
ZFS Utilities GUI - Main Application

A GTK3 frontend for ZFS backup, snapshot, and retention operations.
"""

import os
import re
import signal
import subprocess
import sys
import threading
import time
from typing import ClassVar


def _redirect_root_pycache():
    """Keep root runs from writing bytecode caches into the source tree.

    On workstations the GUI runs as root over a user-owned checkout
    (sudo python3 ...), and any root import with a missing or stale .pyc
    would leave a root-owned __pycache__ file behind — unwritable and
    unrefreshable for the user, recurring after every sweep. When this
    process is root, redirect bytecode caching to a system cache dir
    instead (env-overridable; an interpreter-level PYTHONPYCACHEPREFIX is
    respected and left alone). Must run before any product import: the
    entry itself runs as __main__ and is never cached. tests/python/
    conftest.py carries the same block for sudo pytest legs.
    """
    if os.geteuid() != 0 or sys.pycache_prefix is not None:
        return
    cache_dir = os.environ.get("ZFSUTILITIES_PYCACHE_DIR", "/var/cache/zfsutilities/pycache")
    os.makedirs(cache_dir, exist_ok=True)
    sys.pycache_prefix = cache_dir


_redirect_root_pycache()

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

# Ensure the script's own directory is on sys.path for sibling imports
_script_dir = os.path.dirname(os.path.abspath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

import process_control
from action_dispatch import ACTION_HANDLERS, PAGE_SPECS
from app_context import AppContext
from backup_page import create_backup_page
from checkagainst_page import create_checkagainst_page, style_get_entries_button
from config_core import (
    CONFIG_PATH,
    get_docs_editor,
    load_config,
    save_docs_editor,
)
from cron_manager import converge_scheduler_files
from dashboard_page import (
    _cancel_task,
    _collect_running_tasks,
    _get_host_version,
    _get_peer_host,
    _log_peer_version_result,
    create_dashboard_page,
    refresh_dashboard_page,
)
from datasets_page import create_datasets_page, refresh_datasets_page
from disks_page import create_disks_page, on_disks_refresh, refresh_disks_page
from docs_viewer import DocsViewerWindow
from feature_config import get_checkagainst, get_pools
from gui_helpers import (
    LOG_FONT_STATE_INFO,
    LOG_FONT_STATE_LOGS,
    PageAttention,
    UIStateManager,
    confirm_and_minimize_width,
    create_info_panel,
    create_menu_bar,
    dimmed_modal,
    get_log_font_controller,
    run_dialog,
)
from input_channel import ACK_REASON_UNANSWERED
from input_requests import (
    InputRequestRegistry,
    parse_user_input,
    sole_live_runner,
)
from logging_config import format_log_line_short, log_msg
from logs_page import create_logs_page
from memory_page import create_memory_page, on_memory_timer_tick, refresh_memory_page
from notifications_dialog import NotificationsDialog
from offsite_page import create_offsite_page, do_detect_offsite_pool
from path_utils import find_script, get_version
from pools_page import create_pools_page, on_pools_refresh
from profile_manager import load_profile
from restore_page import create_restore_page
from retention_page import create_retention_page, refresh_prune_pools
from runner_factory import DatasetActionRunners, RunnerFactory
from schedule_page import create_schedule_page, refresh_schedule_page

# Pool Registry refresh interval while the Pools tab is visible (seconds).
POOLS_REFRESH_SECONDS = 30

# How often the quit wait lists the running tasks again while it waits for
# them to end (seconds).  GUI runners are asked on every pass of that loop.
_QUIT_TASK_COLLECT_SECONDS = 1.0

# Numbered operator questions ("INFO: [Input 4][Prune] Remove this
# snapshot? [y/N]:") — matched anywhere in the message so the file:line
# prefixed form the info panel receives also hits. Tinted bright blue in
# the panel so the questions stand out during review.
_INPUT_PROMPT_RE = re.compile(r"\[Input \d+\]\[[^\]]+\]")

# Sidebar pages in display order: (stack name, sidebar title, page factory).
# The task-oriented pages come first, then the infrastructure tabs (Disks,
# Pools, Datasets), with Performance last at the bottom.
PAGE_BUILDERS = [
    ("dashboard", "Dashboard", create_dashboard_page),
    ("backup", "Backup", lambda app: create_backup_page(app, app.ctx)),
    ("offsite", "Offsite", lambda app: create_offsite_page(app, app.ctx)),
    ("restore", "Restore", lambda app: create_restore_page(app, app.ctx)),
    ("schedule", "Schedule", create_schedule_page),
    ("retention", "Retention", lambda app: create_retention_page(app, app.ctx)),
    ("checkagainst", "Checkagainst", create_checkagainst_page),
    ("logs", "Logs", create_logs_page),
    ("disks", "Disks", create_disks_page),
    ("pools", "Pools", create_pools_page),
    ("datasets", "Datasets", create_datasets_page),
    ("memory", "Performance", create_memory_page),
]


def _detect_parent_dir(script_dir):
    """Auto-detect the directory containing bash scripts.

    In production, scripts live in version_root/bin/.  In development,
    they live in version_root/ (the repo root, parent of python/).
    """
    version_root = os.path.dirname(script_dir)
    bin_dir = os.path.join(version_root, "bin")
    if os.path.isfile(os.path.join(bin_dir, "zfsdailybackup")):
        return bin_dir
    return version_root


def _ppid_from_proc(pid):
    """Return the parent PID from /proc/<pid>/stat, or None on error."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            data = f.read()
    except OSError:
        return None
    end = data.find(b")")
    if end == -1:
        return None
    parts = data[end + 1 :].split()
    if len(parts) < 2:
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None


def _is_descendant_of_current_process(pid):
    """Return True if *pid* is this process or one of its descendants."""
    target = os.getpid()
    seen = set()
    current = int(pid)
    while current > 1:
        if current == target:
            return True
        if current in seen:
            break
        seen.add(current)
        ppid = _ppid_from_proc(current)
        if ppid is None or ppid == current:
            break
        current = ppid
    return False


def _profile_tab_type(profile_name):
    """Return the saved tab_type for *profile_name*, or None if unknown."""
    profile = load_profile(profile_name)
    if not isinstance(profile, dict):
        return None
    return profile.get("tab_type")


class ZFSUtilitiesWindow(Gtk.ApplicationWindow):
    """Main application window."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.set_default_size(1000, 700)
        self.set_title("ZFS Utilities")

        # Load persistent config (detect fresh installs so the Retention tab
        # can clear pool-specific policies that come from legacy sample files).
        config_existed = os.path.exists(CONFIG_PATH)
        self.config = load_config()

        # Script path resolution — auto-detect production vs development layout
        # Use realpath to resolve symlinks (e.g. Desktop launcher link).
        self.script_dir = os.path.dirname(os.path.realpath(__file__))
        self.parent_dir = _detect_parent_dir(self.script_dir)

        # Cross-cutting operational state shared with pages and handlers
        self.ctx = AppContext(
            config=self.config,
            script_dir=self.script_dir,
            parent_dir=self.parent_dir,
            version="dev",
            is_new_install=not config_existed,
        )

        # Backup runner (initialized after info panel exists)
        self.backup_runner = None

        # Pop-out log window (created in create_info_panel)
        self.popout_window = None

        # Pool watch windows (pool_name -> PoolWatchWindow)
        self._watch_windows = {}

        # Documentation viewer window
        self._docs_window = None

        # Cache version at startup so About dialog reflects the code actually running.
        self.ctx.version = get_version(self.script_dir)
        self._version = self.ctx.version

        # Main vertical layout
        self.main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(self.main_box)

        # --- Menu Bar ---
        create_menu_bar(self)

        # --- Main Content Area (sidebar + content + actions) ---
        self.vpaned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        self.main_box.pack_start(self.vpaned, True, True, 0)

        self.content_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.vpaned.pack1(self.content_box, resize=True, shrink=False)

        self._ui_state = UIStateManager(self, self.config)

        # --- Bottom: Info Panel ---
        # Create the info panel before the tab pages so the GUI log sink is
        # installed when Backup/Offsite/Pools page constructors run.
        # The input-hold registry must exist before any runner can raise a
        # numbered prompt into the panel's action strip.
        self._input_registry = InputRequestRegistry()
        create_info_panel(self)

        self.create_sidebar_and_stack()
        self.create_action_panel()

        # Create runners after the info panel exists so log/stdin callbacks
        # and widgets are already available.
        runner_factory = RunnerFactory(
            self.log_message,
            self._set_stdin_enabled,
            self._update_progress,
            input_event_func=self._on_input_event,
        )
        self.backup_runner = runner_factory.create("Backup")
        self.offsite_runner = runner_factory.create("Offsite backup")
        self.restore_runner = runner_factory.create("Restore")
        self.retention_runner = runner_factory.create("Prune")
        # Dataset actions get one runner each, created on demand; the
        # dataset locks (zfs_lock_manager) serialize them, not a shared
        # runner.  The tracker keeps live ones enumerable for the quit
        # guard, stdin routing, and the Dashboard.
        self.dataset_actions = DatasetActionRunners(runner_factory)
        self._runners = [
            self.backup_runner,
            self.offsite_runner,
            self.restore_runner,
            self.retention_runner,
        ]
        # One entry per Run Now profile process (schedule_page adds and
        # removes them). They share the info panel like the runners above:
        # the input registry, the stdin entry, and shutdown see them all.
        self._profile_runs = []

        self._ui_state.restore()

        self.connect("configure-event", self._ui_state.on_configure)
        self.connect("window-state-event", self._ui_state.on_window_state_event)
        self.vpaned.connect("notify::position", self._ui_state.on_vpaned_changed)
        self.connect("destroy", self._on_main_destroy)
        self.connect("delete-event", self._on_delete_event)

    def create_sidebar_and_stack(self):
        """Create the sidebar navigation and content stack."""
        # Stack holds the different pages
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_UP_DOWN)
        self.stack.set_transition_duration(200)

        # Sidebar shows tabs for the stack. A custom ListBox instead of
        # Gtk.StackSidebar: the sidebar's row labels are ours, so a page's
        # tab text can turn red while the page needs attention (see
        # set_page_attention). StackSidebar's internal rows are not
        # reachable from outside the widget.
        self.sidebar = Gtk.ListBox()
        self.sidebar.set_size_request(150, -1)
        self._page_rows = {}
        self._page_labels = {}
        self._page_titles = {}
        self._page_attention = PageAttention()
        self.sidebar.connect("row-activated", self._on_sidebar_row_activated)

        # Add sidebar to content area
        sidebar_frame = Gtk.Frame()
        sidebar_frame.add(self.sidebar)
        self.content_box.pack_start(sidebar_frame, False, False, 0)

        # Add stack to content area (expands to fill)
        stack_frame = Gtk.Frame()
        stack_frame.set_shadow_type(Gtk.ShadowType.IN)
        stack_frame.add(self.stack)
        self.content_box.pack_start(stack_frame, True, True, 5)

        # --- Add pages to the stack ---
        for name, title, builder in PAGE_BUILDERS:
            self.add_stack_page(name, title, builder(self))

        # Connect to stack page changes to update action panel
        self.stack.connect("notify::visible-child-name", self.on_page_changed)

        # Start/stop timers for the initial visible page (the notify signal
        # does not fire for the page that is already visible when the handler
        # is connected).  The Performance sampling timer instead runs for
        # the GUI's whole lifetime — its chart history stays uninterrupted
        # on every page — and the page itself is refreshed once here when
        # it starts visible, exactly as a later switch would.
        initial_page = self.stack.get_visible_child_name()
        self._start_stop_dashboard_timer(initial_page)
        self._start_stop_scrub_timer(initial_page)
        self._start_stop_disks_timer(initial_page)
        self._ensure_memory_timer()
        if initial_page == "memory":
            refresh_memory_page(self)

    def add_stack_page(self, name, title, widget):
        """Add a page to the stack and a labeled row to the sidebar."""
        self.stack.add_titled(widget, name, title)
        self._page_titles[name] = title
        label = Gtk.Label(label=title)
        label.set_halign(Gtk.Align.START)
        label.set_margin_top(6)
        label.set_margin_bottom(6)
        label.set_margin_start(10)
        label.set_margin_end(10)
        row = Gtk.ListBoxRow()
        row.add(label)
        self.sidebar.add(row)
        self._page_rows[name] = row
        self._page_labels[name] = label

    def _on_sidebar_row_activated(self, _listbox, row):
        """Switch the stack to the activated sidebar row's page."""
        for name, page_row in self._page_rows.items():
            if page_row is row:
                self.stack.set_visible_child_name(name)
                return

    def set_page_attention(self, page, cause, active):
        """Turn a page's sidebar tab text red while the page needs attention.

        Causes are OR-ed per page (e.g. Checkagainst's unsaved changes and
        stale derived entries), so several features can share one tab.
        """
        if self._page_attention.set(page, cause, active):
            self._apply_page_attention(page)

    def _apply_page_attention(self, page):
        label = self._page_labels.get(page)
        if label is None:
            return
        text = self._page_attention.label_text(page, self._page_titles.get(page, page))
        if self._page_attention.is_active(page):
            label.set_markup(text)
        else:
            label.set_text(text)

    def create_action_panel(self):
        """Create the context action buttons panel on the right."""
        self.action_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.action_box.set_margin_top(10)
        self.action_box.set_margin_end(10)
        self.action_box.set_margin_bottom(10)
        self.action_box.set_size_request(120, -1)

        action_frame = Gtk.Frame(label="Actions")
        action_frame.add(self.action_box)
        self.content_box.pack_start(action_frame, False, False, 0)

        # Default actions (will be updated based on selected page)
        self.update_action_buttons("dashboard")

    def update_action_buttons(self, page_name):
        """Update action buttons based on the current page."""
        # Ignore stale rebuild requests from asynchronous runner/profile
        # completion callbacks when the user has already switched to another tab.
        current = self.stack.get_visible_child_name() if self.stack else None
        if current != page_name:
            return

        for child in self.action_box.get_children():
            self.action_box.remove(child)

        spec = PAGE_SPECS.get(page_name)
        if not spec:
            self.action_box.show_all()
            return

        runner_name = spec.get("runner")
        if runner_name:
            runner = getattr(self, runner_name, None)
            if runner and runner.running:
                label, icon = spec.get("cancel", ("Cancel", "process-stop"))
                tooltip = spec.get("cancel_tooltip", "Stop the running operation.")
            else:
                label, icon = spec["run"]
                tooltip = spec.get("run_tooltip")
            self.add_action_button(label, icon, self.on_action_clicked, tooltip=tooltip)

        if spec.get("dry_run"):
            self.add_dry_run_toggle()

        for label, icon, attr_name, tooltip in spec["buttons"]:
            if label is None:
                # Spacer
                self.action_box.pack_start(Gtk.Separator(), False, False, 5)
                continue
            btn = self.add_action_button(label, icon, self.on_action_clicked, tooltip=tooltip)
            if attr_name:
                setattr(self, attr_name, btn)

        dirty_check = spec.get("dirty_check")
        dirty_attr = spec.get("dirty_attr")
        if dirty_check and dirty_attr and hasattr(self, dirty_attr):
            dirty_check(self)

        post_setup = spec.get("post_setup")
        if post_setup:
            post_setup(self)

        self.action_box.show_all()

    def add_dry_run_toggle(self):
        """Add a Dry Run toggle button to the action panel.

        Returns the toggle button widget. Looks like the other action buttons
        but stays pressed when active. Label text is red when active.
        """
        button = Gtk.ToggleButton()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.set_halign(Gtk.Align.CENTER)
        image = Gtk.Image.new_from_icon_name("document-preview", Gtk.IconSize.BUTTON)
        label = Gtk.Label(label="Dry Run")
        box.pack_start(image, False, False, 0)
        box.pack_start(label, False, False, 0)
        button.add(box)
        button.set_tooltip_text("When enabled, operations are simulated without making changes.")
        # Restore previous state if set
        if hasattr(self, "_dry_run_active") and self._dry_run_active:
            button.set_active(True)
        self._update_dry_run_button_style(button, label)
        button.connect("toggled", self._on_dry_run_toggled, label)
        self.action_box.pack_start(button, False, False, 0)
        return button

    def _update_dry_run_button_style(self, button, label):
        """Set the Dry Run button label colour based on active state."""
        if button.get_active():
            label.set_markup("<span color='red'>Dry Run</span>")
        else:
            label.set_text("Dry Run")

    def _on_dry_run_toggled(self, button, label):
        """Persist the Dry Run toggle state and update label colour."""
        self._dry_run_active = button.get_active()
        self._update_dry_run_button_style(button, label)

    def add_action_button(self, label, icon_name, callback, tooltip=None):
        """Add a button to the action panel. Returns the button widget.

        The static *tooltip* is applied and stored on the button
        (``_action_tooltip``) so gui_helpers.set_action_tooltip can restore
        it after a transient disabled-state reason clears.
        """
        button = Gtk.Button(label=label)
        button.set_image(Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON))
        button.set_always_show_image(True)
        if tooltip:
            button.set_tooltip_text(tooltip)
        button._action_tooltip = tooltip or ""
        button.connect("clicked", callback)
        self.action_box.pack_start(button, False, False, 0)
        return button

    def enable_treeview_copy(self, treeview, offset=0):
        """Add right-click Copy to a TreeView.

        *offset* is the number of leading store columns the view does not
        render, so the menu copies what the table shows.
        """
        from gui_helpers import enable_treeview_copy as _etc

        _etc(
            treeview,
            app=self,
            datasets_view=getattr(self, "datasets_view", None),
            offset=offset,
        )

    def _on_log_size_allocate(self, widget, allocation):
        """Scroll to bottom after every layout if auto-scroll is active."""
        if self._log_auto_scroll:
            vadj = self.log_scrolled.get_vadjustment()
            self._log_programmatic_scroll = True
            vadj.set_value(vadj.get_upper() - vadj.get_page_size())
            self._log_programmatic_scroll = False

    def _on_log_scroll_changed(self, adj):
        """Track whether the user has scrolled away from the bottom."""
        if self._log_programmatic_scroll:
            return
        # "At bottom" means within 50px of the maximum scroll position
        at_bottom = adj.get_value() >= adj.get_upper() - adj.get_page_size() - 50
        self._log_auto_scroll = at_bottom

    def log_message(self, message):
        """Add a message to the info panel, colorizing WARN/FATAL lines.

        All messages are stored; the main level selector controls which lines
        are visible in the panel.  The Short prefix toggle shows the time and
        message only — no date, host tag, or file:line location.  Numbered
        input prompts ([Input N][label] questions) are tinted bright blue so
        operator questions stand out.
        """
        if not hasattr(self, "info_text"):
            return
        from datetime import datetime

        from logging_config import parse_msg_level

        timestamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
        level = parse_msg_level(message)

        self._info_panel_lines.append((timestamp, level, message))

        # Always update the warning/error indicator so issues are flagged
        # even when the panel is filtered to a higher level.
        if level == "FATAL":
            self._update_log_status("FATAL")
        elif level == "WARN":
            self._update_log_status("WARN")

        self._insert_info_line(timestamp, level, message)

    def _insert_info_line(self, timestamp, level, message):
        """Insert a single line into the info panel if it passes the filter."""
        from logging_config import viewer_should_show

        if not viewer_should_show(level, self._info_panel_level):
            return
        if getattr(self, "_info_panel_short_prefix", True):
            stamped = format_log_line_short(timestamp, message)
        else:
            stamped = f"{timestamp}  {message}"
        buffer = self.info_text.get_buffer()
        end_iter = buffer.get_end_iter()
        start_mark = buffer.create_mark(None, end_iter, True)
        buffer.insert(end_iter, stamped + "\n")

        tag_name = None
        if level == "FATAL":
            tag_name = "fatal"
        elif level == "WARN":
            tag_name = "warn"
        elif level == "INFO" and _INPUT_PROMPT_RE.search(message):
            tag_name = "input_prompt"

        if tag_name:
            tag_table = buffer.get_tag_table()
            if not tag_table.lookup(tag_name):
                if tag_name == "fatal":
                    buffer.create_tag("fatal", foreground="#CC0000")
                elif tag_name == "input_prompt":
                    buffer.create_tag("input_prompt", foreground="#00A3F5")
                else:
                    buffer.create_tag("warn", foreground="#FF8C00")
            end_iter = buffer.get_end_iter()
            buffer.apply_tag_by_name(
                tag_name,
                buffer.get_iter_at_mark(start_mark),
                end_iter,
            )
        buffer.delete_mark(start_mark)

    def _render_info_panel(self):
        """Re-render the info panel from stored lines at the current level."""
        from logging_config import viewer_should_show

        buffer = self.info_text.get_buffer()
        vadj = self.log_scrolled.get_vadjustment()
        old_value = vadj.get_value()
        old_upper = vadj.get_upper()

        buffer.set_text("")
        for timestamp, level, message in self._info_panel_lines:
            if viewer_should_show(level, self._info_panel_level):
                self._insert_info_line(timestamp, level, message)

        # The re-render replaced every line, so any active search's
        # highlights died with the old text and its stored offsets now
        # belong to the previous prefix/filter layout.  Re-run the query
        # against the new text so highlights, offsets, and the counter
        # stay truthful (refresh keeps the current match and does not
        # scroll, which matters in this live tail).
        search = getattr(self, "info_search", None)
        if search is not None and search.entry.get_text():
            search.refresh()

        # Preserve scroll position relative to the new content.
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

    def clear_log_status(self):
        """Reset the log warning/error indicator."""
        self._log_status_level = None
        if hasattr(self, "log_status_label"):
            self.log_status_label.set_markup("")
        if hasattr(self, "log_status_event_box"):
            self.log_status_event_box.hide()

    def _update_log_status(self, level):
        """Update the log status indicator if the new level is more severe."""
        severity = {"WARN": 1, "FATAL": 2}
        current = severity.get(getattr(self, "_log_status_level", None), 0)
        new = severity.get(level, 0)
        if new <= current:
            return
        self._log_status_level = level
        if not hasattr(self, "log_status_label"):
            return
        if level == "FATAL":
            self.log_status_label.set_markup(
                "<span foreground='#CC0000' weight='bold'>✗ Error</span>"
            )
        elif level == "WARN":
            self.log_status_label.set_markup(
                "<span foreground='#FF8C00' weight='bold'>⚠ Warning</span>"
            )
        if hasattr(self, "log_status_event_box"):
            self.log_status_event_box.show()

    def _update_progress(self, fraction, text):
        """Update or hide the status label.

        Args:
            fraction: 0.0-1.0, or None to hide the status label.
            text: status string for the status label.
        """
        if not hasattr(self, "status_label"):
            return
        if fraction is None:
            self.status_label.set_text("")
            self.status_label.hide()
            return
        if text:
            self.status_label.set_text(text)
        self.status_label.show()

    def _check_startup_config(self):
        """Log warnings for missing configuration and check peer version."""
        # Converge the scheduler drop-ins to this version's format first: a
        # deployed upgrade can leave a pre-fence cron drop-in in place, which
        # floods the cron log with whole-run output until it is regenerated.
        converge_scheduler_files(self.config)
        warnings = []
        if not get_pools(self.config):
            warnings.append("No pools registered — add pools in the Pools tab")
        backup = self.config.get("backup", {})
        if not backup.get("pull_steps") and not backup.get("send_receive_steps"):
            warnings.append("No backup steps configured — configure in the Backup tab")
        offsite = self.config.get("offsite", {})
        if not offsite.get("steps"):
            warnings.append("No offsite steps configured — configure in the Offsite tab")
        if not get_checkagainst(self.config):
            warnings.append("Checkagainst table is empty — configure in the Checkagainst tab")
        for w in warnings:
            log_msg(f"WARN: {w}")

        self._check_peer_version_async()

    def _check_peer_version_async(self):
        """In two-node mode, asynchronously verify the peer's version.

        The SSH check is run in a background thread so GUI startup is not
        delayed.  The result is logged on the main thread via GLib.idle_add.
        """
        peer_host = _get_peer_host()
        if not peer_host:
            return

        local_version = self._version

        def _fetch_and_log():
            peer_version = _get_host_version(peer_host)
            GLib.idle_add(_log_peer_version_result, local_version, peer_host, peer_version)

        threading.Thread(target=_fetch_and_log, daemon=True).start()

    # --- Page Creation Methods ---
    # These create placeholder content for each tab

    # --- Signal Handlers ---

    def on_page_changed(self, stack, param):
        """Handle page changes in the stack."""
        page_name = stack.get_visible_child_name()
        if page_name:
            # Keep the sidebar row in sync with the stack (e.g. keyboard or
            # menu-driven switches). select_row does not emit row-activated,
            # so this cannot bounce back into the stack.
            row = getattr(self, "_page_rows", {}).get(page_name)
            if row is not None:
                self.sidebar.select_row(row)
            self.update_action_buttons(page_name)
            if page_name == "retention":
                refresh_prune_pools(self)
            elif page_name == "offsite":
                do_detect_offsite_pool(self)
            elif page_name == "restore":
                from restore_page import refresh_restore_destination

                refresh_restore_destination(self)
            elif page_name == "checkagainst":
                style_get_entries_button(self)
            elif page_name == "schedule":
                refresh_schedule_page(self)
            self._start_stop_dashboard_timer(page_name)
            self._start_stop_scrub_timer(page_name)
            self._start_stop_pools_timer(page_name)
            self._start_stop_disks_timer(page_name)
            self._start_stop_schedule_timer(page_name)
            if page_name == "dashboard":
                refresh_dashboard_page(self)
            elif page_name == "memory":
                # Sampling never stops (see _ensure_memory_timer); the
                # switch still refreshes the visible view immediately.
                refresh_memory_page(self)
            elif page_name == "disks":
                refresh_disks_page(self)
            elif page_name == "datasets":
                # No datasets auto-refresh timer exists — re-read on switch so
                # externally-changed mount state (e.g. a failed pool export
                # unmounting datasets) cannot linger on a stale page.
                refresh_datasets_page(self)
            log_msg(f"VERB: Switched to: {page_name.title()}")

    def _start_stop_dashboard_timer(self, page_name):
        """Start the dashboard auto-refresh timer when on Dashboard, stop otherwise."""
        if getattr(self, "_dashboard_timer", None) is not None:
            GLib.source_remove(self._dashboard_timer)
            self._dashboard_timer = None
        if page_name == "dashboard":
            from config_core import get_dashboard_config

            seconds = get_dashboard_config(self.config).get("refresh_seconds", 30)
            self._dashboard_timer = GLib.timeout_add_seconds(
                max(1, seconds), self._on_dashboard_timer_tick
            )

    def _start_stop_scrub_timer(self, page_name):
        """Start the scrub refresh timer when on Pools, stop otherwise."""
        if getattr(self, "_scrub_timer", None) is not None:
            GLib.source_remove(self._scrub_timer)
            self._scrub_timer = None
        if page_name == "pools":
            # Do an immediate refresh
            from pools_page import refresh_scrub_table

            refresh_scrub_table(self)
            interval = getattr(self, "_scrub_ref_spin", None)
            seconds = int(interval.get_value()) if interval else 10
            self._scrub_timer = GLib.timeout_add_seconds(max(1, seconds), self._on_scrub_timer_tick)

    def _on_scrub_timer_tick(self):
        """Callback for scrub auto-refresh. Returns True to keep timer alive."""
        if self.stack.get_visible_child_name() == "pools":
            from pools_page import refresh_scrub_table

            refresh_scrub_table(self)
        return True

    def _start_stop_pools_timer(self, page_name):
        """Start the pool registry refresh timer when on Pools, stop otherwise."""
        if getattr(self, "_pools_timer", None) is not None:
            GLib.source_remove(self._pools_timer)
            self._pools_timer = None
        if page_name == "pools":
            from pools_page import refresh_pools_page

            refresh_pools_page(self)
            self._pools_timer = GLib.timeout_add_seconds(
                POOLS_REFRESH_SECONDS, self._on_pools_timer_tick
            )

    def _on_pools_timer_tick(self):
        """Callback for pool registry auto-refresh. Returns True to keep timer alive."""
        if self.stack.get_visible_child_name() == "pools":
            from pools_page import refresh_pools_page

            refresh_pools_page(self)
        return True

    def _start_stop_disks_timer(self, page_name):
        """Start the surface-test status timer when on Disks, stop otherwise."""
        if getattr(self, "_disks_timer", None) is not None:
            GLib.source_remove(self._disks_timer)
            self._disks_timer = None
        if page_name == "disks":
            from disks_page import refresh_surface_test_status

            refresh_surface_test_status(self)
            self._disks_timer = GLib.timeout_add_seconds(5, self._on_disks_timer_tick)

    def _on_disks_timer_tick(self):
        """Callback for surface-test status refresh. Returns True to stay alive."""
        if self.stack.get_visible_child_name() == "disks":
            from disks_page import refresh_surface_test_status

            refresh_surface_test_status(self)
        return True

    def _ensure_memory_timer(self):
        """(Re)arm the Performance sampling timer for the GUI's lifetime.

        The Live Charts history must stay uninterrupted whatever page is
        visible, so this timer never stops on page changes — its tick
        (``memory_page.on_memory_timer_tick``) samples the charts on
        every page and refreshes the Alignment view only while it is the
        visible view.
        """
        if getattr(self, "_memory_timer", None) is not None:
            GLib.source_remove(self._memory_timer)
            self._memory_timer = None
        from config_core import get_memory_config

        seconds = get_memory_config(self.config).get("refresh_seconds", 5)
        self._memory_timer = GLib.timeout_add_seconds(max(1, seconds), self._on_memory_timer_tick)

    def _on_memory_timer_tick(self):
        """Callback for Performance auto-refresh. Returns True to keep timer alive."""
        on_memory_timer_tick(self)
        return True

    def _on_dashboard_timer_tick(self):
        """Callback for dashboard auto-refresh. Returns True to keep timer alive."""
        if self.stack.get_visible_child_name() == "dashboard":
            refresh_dashboard_page(self)
        return True

    def _start_stop_schedule_timer(self, page_name):
        """Start the schedule auto-refresh timer when on Schedule, stop otherwise."""
        if getattr(self, "_schedule_timer", None) is not None:
            GLib.source_remove(self._schedule_timer)
            self._schedule_timer = None
        if page_name == "schedule":
            self._schedule_timer = GLib.timeout_add_seconds(60, self._on_schedule_timer_tick)

    def _on_schedule_timer_tick(self):
        """Callback for schedule auto-refresh. Returns True to keep timer alive."""
        if self.stack.get_visible_child_name() == "schedule":
            refresh_schedule_page(self)
        return True

    def _collect_abortable_tasks(self):
        """Return tasks that would be aborted if the GUI closed.

        Reuses the Dashboard running-tasks collector but excludes scrubs and
        ZFS-native operations (resilver/expand/remove), which continue
        independently of the GUI; surface tests, which run in the drive
        firmware; scrub profiles started by this GUI, whose scrubs continue
        without the runner and whose persisted queue resumes when the GUI
        restarts; and profile/scheduled tasks that were not started by this
        GUI instance.
        """
        try:
            tasks = _collect_running_tasks(self)
        except Exception as exc:
            log_msg(f"WARN: Could not collect running tasks: {exc}")
            tasks = []

        abortable = []
        for task in tasks:
            task_type = task.get("type")
            if task_type == "Scrub":
                continue
            if task_type == "ZFS":
                # ZFS-native operations (resilver/expand/remove) continue
                # independently of the GUI; closing cannot abort them.
                continue
            if task_type == "Surface Test":
                # Surface tests run in the drive firmware and continue
                # independently of the GUI; their persisted state file
                # restores the entry on the next GUI start.
                continue
            if task_type in ("Profile", "Scheduled"):
                status = task.get("status", "")
                pid_token = status.split()[-1] if status else ""
                if pid_token.isdigit() and _is_descendant_of_current_process(int(pid_token)):
                    name = task.get("name", "")
                    if task_type == "Scheduled":
                        name = name.removeprefix("Scheduled: ")
                    if _profile_tab_type(name) == "scrub":
                        # The scrubs continue in the kernel without the
                        # runner, and the persisted scrub queue resumes
                        # ticking when the GUI restarts.
                        continue
                    abortable.append(task)
                continue
            abortable.append(task)

        return abortable

    def _gui_runners(self):
        """Return every GUI runner that may hold a step: the page runners
        plus the live dataset-action runners."""
        runners = [
            getattr(self, name, None)
            for name in ("backup_runner", "offsite_runner", "restore_runner", "retention_runner")
        ]
        tracker = getattr(self, "dataset_actions", None)
        if tracker is not None:
            runners.extend(runner for _action_id, runner in tracker.running_entries())
        return [runner for runner in runners if runner is not None]

    def _abortable_tasks_active(self):
        """True while a task the quit aborts still runs or is still stopping."""
        if self._collect_abortable_tasks():
            return True
        return self._runners_stopping(self._gui_runners())

    @staticmethod
    def _runners_stopping(runners):
        """True while one of *runners* still waits for its step to end.

        A runner being stopped has cleared its running flag already, but its
        step's processes may be ending still.
        """
        return any(getattr(runner, "_stop_pgid", None) is not None for runner in runners)

    def _stop_abortable_tasks(self):
        """Stop every task a confirmed quit aborts, then wait a bounded time.

        Each task takes the Dashboard's own cancel path, so a GUI run gets
        its cancelled trailer, history row and notification.  A step slow to
        stop gets at most the shared stop bound; what outlives it is ended
        by force so the quit dialog's word holds.
        """
        runners = self._gui_runners()
        tasks = self._collect_abortable_tasks()
        if not tasks and not self._runners_stopping(runners):
            return
        log_msg("INFO: Stopping running tasks before quit")
        for task in tasks:
            _cancel_task(self, task.get("task_key", ""))
        if self._abortable_tasks_active():
            self._wait_for_tasks_to_stop()
        # A profile or scheduled task is ended by its own runner, which
        # escalates to SIGKILL on the same bounds; only a GUI runner's step
        # is killed from here, through its process handle.
        self._force_stop_leftovers(runners)

    def _wait_for_tasks_to_stop(self):
        """Keep the GUI responsive until the stopped tasks end or the bound."""
        # Imported here: main imports this module lazily the other way round.
        import main

        wait = main._show_wait_dialog("Please wait: stopping running tasks...")
        with dimmed_modal(wait):
            try:
                deadline = time.monotonic() + process_control.BOUND_SECONDS
                # The GUI runners are asked on every pass, an attribute read
                # each.  Collecting tasks reads the process table, so it
                # runs once a second at most.
                tasks_left = self._collect_abortable_tasks()
                next_collect = time.monotonic() + _QUIT_TASK_COLLECT_SECONDS
                while tasks_left or self._runners_stopping(self._gui_runners()):
                    now = time.monotonic()
                    if now >= deadline:
                        break
                    main._pump_events_for(0.05)
                    if now >= next_collect:
                        tasks_left = self._collect_abortable_tasks()
                        next_collect = now + _QUIT_TASK_COLLECT_SECONDS
            finally:
                wait.destroy()

    def _force_stop_leftovers(self, runners):
        """Kill the step of any runner still holding one after the wait."""
        for runner in runners:
            process = getattr(runner, "process", None)
            if process is None or process.poll() is not None:
                continue
            pgid = process_control.step_group_id(process.pid)
            try:
                if pgid is None:
                    process.kill()
                else:
                    process_control.signal_group(pgid, signal.SIGKILL)
            except OSError as exc:
                log_msg(f"WARN: Could not end {runner.label} on quit: {exc}")
                continue
            log_msg(f"WARN: {runner.label} ended by force on quit; its log has no ending")

    def _dirty_page_titles(self):
        """Return sidebar titles of pages that report unsaved changes."""
        title_by_name = {name: title for name, title, _builder in PAGE_BUILDERS}
        titles = []
        for page_name, spec in PAGE_SPECS.items():
            predicate = spec.get("dirty_predicate")
            if predicate is not None and predicate(self):
                titles.append(title_by_name.get(page_name, page_name.title()))
        return titles

    def _confirm_terminate(self):
        """Ask the user whether to close despite running tasks or unsaved changes.

        Returns True if the user confirms termination, False otherwise.
        """
        tasks = self._collect_abortable_tasks()
        dirty_pages = self._dirty_page_titles()
        if not tasks and not dirty_pages:
            return True

        if tasks:
            text = "Running tasks will be aborted if you close now."
            names = "\n".join(f"• {task.get('name', 'Unknown')}" for task in tasks)
            secondary = f"The following tasks are still running:\n\n{names}"
            if dirty_pages:
                secondary += "\n\nUnsaved changes on: " + ", ".join(dirty_pages)
        else:
            text = "Unsaved changes will be lost if you close now."
            secondary = "Unsaved changes on: " + ", ".join(dirty_pages)

        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=text,
        )
        dialog.format_secondary_text(secondary + "\n\nDo you really want to quit?")
        response = run_dialog(dialog)
        dialog.destroy()
        return response == Gtk.ResponseType.YES

    def _on_delete_event(self, _widget, _event):
        """Block window close if the user cancels the confirmation dialog."""
        return not self._confirm_and_stop()

    def _confirm_and_stop(self):
        """Confirm the quit; on a yes, stop the tasks it aborts first."""
        if not self._confirm_terminate():
            return False
        self._stop_abortable_tasks()
        return True

    def _on_main_destroy(self, _widget):
        """Clean up pop-out window, log timers, and held prompts on close."""
        if getattr(self, "_input_registry", None) is not None:
            self._input_registry.release_all()
            self._refresh_input_strip()
        if self.popout_window is not None:
            self.popout_window.destroy()
            self.popout_window = None
        if getattr(self, "_logs_refresh_timer", None) is not None:
            GLib.source_remove(self._logs_refresh_timer)
            self._logs_refresh_timer = None
        if getattr(self, "_logs_tail_timer", None) is not None:
            GLib.source_remove(self._logs_tail_timer)
            self._logs_tail_timer = None
        if getattr(self, "_dashboard_timer", None) is not None:
            GLib.source_remove(self._dashboard_timer)
            self._dashboard_timer = None
        if getattr(self, "_memory_timer", None) is not None:
            GLib.source_remove(self._memory_timer)
            self._memory_timer = None
        if getattr(self, "_schedule_timer", None) is not None:
            GLib.source_remove(self._schedule_timer)
            self._schedule_timer = None

    def on_quit(self, widget):
        """Handle quit menu item."""
        if self._confirm_and_stop():
            self.get_application().quit()

    def on_minimize_width(self, _widget):
        """Reset resizable columns to minimum width and shrink the window."""
        confirm_and_minimize_width(self)

    def _log_font_controller_for(self, state_key):
        """Return the font controller for a log widget, or None if absent."""
        attr = {
            LOG_FONT_STATE_INFO: "info_text",
            LOG_FONT_STATE_LOGS: "logs_text",
        }.get(state_key)
        if attr is None:
            return None
        widget = getattr(self, attr, None)
        if widget is None:
            return None
        return get_log_font_controller(self, state_key, widget)

    def on_log_font_larger(self, _widget, state_key):
        """Increase the log text widget's font one step."""
        controller = self._log_font_controller_for(state_key)
        if controller is not None:
            controller.larger()

    def on_log_font_smaller(self, _widget, state_key):
        """Decrease the log text widget's font one step."""
        controller = self._log_font_controller_for(state_key)
        if controller is not None:
            controller.smaller()

    def on_log_font_default(self, _widget, state_key):
        """Restore the log text widget's default font size."""
        controller = self._log_font_controller_for(state_key)
        if controller is not None:
            controller.reset()

    def on_about(self, widget):
        """Show about dialog."""
        dialog = Gtk.AboutDialog(transient_for=self)
        dialog.set_program_name("ZFS Utilities")
        dialog.set_version(self._version)
        dialog.set_comments("A GTK frontend for ZFS backup and snapshot management")
        dialog.set_license_type(Gtk.License.GPL_3_0)
        run_dialog(dialog)
        dialog.destroy()

    def on_notifications(self, widget):
        """Open the desktop/email notifications configuration dialog."""
        dialog = NotificationsDialog(self, self.config)
        run_dialog(dialog)

    def on_set_docs_editor(self, widget):
        """Show a dialog to configure the external markdown editor."""
        dialog = Gtk.Dialog(
            title="Set Documentation Editor",
            transient_for=self,
            flags=0,
        )
        dialog.add_button(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL)
        dialog.add_button(Gtk.STOCK_OK, Gtk.ResponseType.OK)
        dialog.set_default_size(400, -1)

        box = dialog.get_content_area()
        box.set_spacing(10)
        box.set_margin_top(10)
        box.set_margin_start(10)
        box.set_margin_end(10)
        box.set_margin_bottom(10)

        label = Gtk.Label(
            label="Command to open markdown files:\n(Leave blank to use the system default editor)"
        )
        label.set_halign(Gtk.Align.START)
        box.pack_start(label, False, False, 0)

        entry = Gtk.Entry()
        entry.set_width_chars(1)
        entry.set_text(get_docs_editor(self.config))
        entry.set_placeholder_text("e.g.  marktext  or  xdg-open")
        box.pack_start(entry, False, False, 0)

        box.show_all()
        response = run_dialog(dialog)
        if response == Gtk.ResponseType.OK:
            command = entry.get_text().strip()
            save_docs_editor(self.config, command)
            log_msg(f"INFO: Documentation editor set to: {command or '(system default)'}")
        dialog.destroy()

    def _run_settings_script(self, args):
        """Run bin/backup-settings and relay its output lines to the log pane.

        Returns the completed process, or None when the script could not be
        resolved or launched at all. Output lines already carry their
        INFO:/WARN:/FATAL: level token, so they are relayed verbatim.
        """
        script = find_script("backup-settings")
        if not script:
            log_msg("WARN: backup-settings not found on this host")
            return None
        try:
            result = subprocess.run(
                [script, *args],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
                timeout=600,
            )
        except subprocess.TimeoutExpired:
            log_msg("WARN: backup-settings did not finish within 600 seconds")
            return None
        except OSError as e:
            log_msg(f"WARN: Could not run backup-settings: {e}")
            return None
        for stream in (result.stdout, result.stderr):
            for line in stream.splitlines():
                if line.strip():
                    log_msg(line)
        return result

    def on_backup_settings(self, widget):
        """Back up the settings set onto every online pool now."""
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.OK_CANCEL,
            text="Back up settings to every online pool?",
        )
        dialog.format_secondary_text(
            "Copies config.json, the backup profiles, and the /etc/zfsutilities "
            "administrator files into <pool>/zfsutilities/settings-backups/ on "
            "every online pool. Copies are kept for the configured retention "
            "(35 days by default)."
        )
        ok_button = dialog.get_widget_for_response(Gtk.ResponseType.OK)
        if ok_button:
            ok_button.set_label("Back Up")
        response = run_dialog(dialog)
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            log_msg("VERB: Settings backup cancelled")
            return
        result = self._run_settings_script([])
        if result is None:
            return
        if result.returncode == 0:
            log_msg("INFO: Settings backup finished")
        else:
            log_msg(f"WARN: Settings backup failed (exit {result.returncode})")

    def on_restore_settings(self, widget):
        """Restore a pool-resident settings backup onto this host."""
        result = self._run_settings_script(["--list"])
        if result is None or result.returncode != 0:
            log_msg("WARN: Could not list settings backups")
            return
        # One picker entry per well-formed "timestamp|pool|file-count" row.
        # The picker index doubles as the index into this list, so anything
        # else the listing printed is dropped HERE: skipping it at append
        # time would shift the indexes and restore a different backup than
        # the one the user chose.
        backups = [
            parts
            for parts in (line.split("|", 2) for line in result.stdout.splitlines())
            if len(parts) == 3 and all(field.strip() for field in parts)
        ]
        if not backups:
            log_msg("WARN: No settings backups found on any online pool")
            return

        dialog = Gtk.Dialog(
            title="Restore Settings",
            transient_for=self,
            flags=0,
        )
        dialog.add_button(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL)
        dialog.add_button(Gtk.STOCK_OK, Gtk.ResponseType.OK)
        dialog.set_default_size(460, -1)

        box = dialog.get_content_area()
        box.set_spacing(10)
        box.set_margin_top(10)
        box.set_margin_start(10)
        box.set_margin_end(10)
        box.set_margin_bottom(10)

        label = Gtk.Label(label="Backup to restore (timestamp | pool | files):")
        label.set_halign(Gtk.Align.START)
        box.pack_start(label, False, False, 0)

        combo = Gtk.ComboBoxText()
        for backup_ts, backup_pool, file_count in backups:
            combo.append_text(f"{backup_ts}  —  {backup_pool} ({file_count} files)")
        combo.set_active(0)
        box.pack_start(combo, False, False, 0)

        box.show_all()
        response = run_dialog(dialog)
        idx = combo.get_active()
        dialog.destroy()
        if response != Gtk.ResponseType.OK or idx < 0:
            log_msg("VERB: Settings restore cancelled")
            return
        chosen_ts, chosen_pool, _chosen_count = backups[idx]

        confirm = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK_CANCEL,
            text=f"Restore settings from {chosen_ts} on {chosen_pool}?",
        )
        confirm.format_secondary_text(
            "This replaces the current config.json, matching backup profiles, "
            "and /etc/zfsutilities files with the backup's copies. The current "
            "settings are staged aside automatically under "
            "settings-pre-restore/ in the state directory."
        )
        ok_button = confirm.get_widget_for_response(Gtk.ResponseType.OK)
        if ok_button:
            ok_button.set_label("Restore")
        response = run_dialog(confirm)
        confirm.destroy()
        if response != Gtk.ResponseType.OK:
            log_msg("VERB: Settings restore cancelled")
            return

        result = self._run_settings_script(["--restore", chosen_ts])
        if result is None:
            return
        if result.returncode != 0:
            log_msg(f"WARN: Settings restore failed (exit {result.returncode})")
            return

        # The restored config.json must survive later GUI saves: reload the
        # in-memory config from disk instead of keeping the pre-restore dict.
        self.config = load_config()
        self.on_refresh(None)
        log_msg("INFO: Settings restored; restart the GUI to apply every page")

    _PAGE_ANCHORS: ClassVar[dict[str, str]] = {
        "dashboard": "dashboard-tab",
        "backup": "backup-tab",
        "offsite": "offsite-tab",
        "restore": "restore-tab",
        "schedule": "schedule-tab",
        "checkagainst": "checkagainst-tab",
        "memory": "performance-tab",
        "disks": "disks-tab",
        "pools": "pools-tab",
        "datasets": "datasets-tab",
        "retention": "retention-tab",
        "logs": "logs-tab",
    }

    def on_documentation(self, widget):
        """Open or raise the embedded documentation viewer."""
        if self._docs_window is None:
            self._docs_window = DocsViewerWindow(self.script_dir, self.config)
            self._docs_window.connect("destroy", self._on_docs_window_destroyed)
        self._docs_window.present()

    def on_help_with_page(self, widget):
        """Open the documentation viewer scrolled to the current page's section."""
        page = self.stack.get_visible_child_name()
        anchor = self._PAGE_ANCHORS.get(page)
        if not anchor:
            log_msg(f"WARN: No documentation anchor for page '{page}'")
            return
        if self._docs_window is None:
            self._docs_window = DocsViewerWindow(self.script_dir, self.config)
            self._docs_window.connect("destroy", self._on_docs_window_destroyed)
        self._docs_window.navigate_to_anchor(anchor)

    def _on_docs_window_destroyed(self, widget):
        """Reset reference when docs window is closed."""
        self._docs_window = None

    def on_refresh(self, widget):
        """Handle refresh button."""
        page = self.stack.get_visible_child_name()
        if page == "pools":
            on_pools_refresh(self)
            log_msg("INFO: Pool data refreshed")
        elif page == "datasets":
            refresh_datasets_page(self)
            log_msg("VERB: Datasets refreshed")
        elif page == "schedule":
            refresh_schedule_page(self)
            log_msg("INFO: Schedule refreshed")
        elif page == "disks":
            on_disks_refresh(self)
        elif page == "memory":
            refresh_memory_page(self)
            log_msg("INFO: Memory stats refreshed")
        else:
            log_msg("INFO: Refreshing...")

    def on_action_clicked(self, widget):
        """Handle action button clicks via two-level dispatch table."""
        label = widget.get_label()
        page = self.stack.get_visible_child_name()
        handler = ACTION_HANDLERS.get(page, {}).get(label)
        if handler:
            handler(self)
        else:
            log_msg(f"VERB: Action: {label}")

    # --- Stdin helpers ---

    def _on_log_level_toggled(self, item, level):
        """Update the main info-panel filter when the level menu changes."""
        if item.get_active():
            self.log_level_button.set_label(level)
            self._info_panel_level = level
            self._render_info_panel()

    def _on_info_short_prefix_toggled(self, button):
        """Re-render the info panel when the short-prefix toggle changes."""
        self._info_panel_short_prefix = button.get_active()
        self._render_info_panel()

    def _set_stdin_enabled(self, enabled):
        """Recompute stdin entry sensitivity (runners report state changes).

        The argument is advisory: with several runners sharing one entry a
        blind set would let one runner's step boundary grey out the entry
        while another runner still waits at a prompt, so sensitivity is
        always recomputed from the whole picture.
        """
        self._recompute_stdin_enabled()

    def _recompute_stdin_enabled(self):
        """Entry is live while any prompt is held or any runner is active."""
        runners = self._all_runners()
        enabled = bool(self._input_registry.outstanding()) or any(
            runner.running for runner in runners
        )
        was_enabled = self.stdin_entry.get_sensitive()
        self.stdin_entry.set_sensitive(enabled)
        self.stdin_send_btn.set_sensitive(enabled)
        if enabled and not was_enabled:
            self.stdin_entry.grab_focus()

    def _all_runners(self):
        """Every task runner sharing the info panel, oldest first.

        Includes every live dataset-action runner from the tracker and every
        Run Now profile process, so the quit guard, stdin sensitivity, and
        input routing see them all.
        """
        runners = [runner for runner in getattr(self, "_runners", []) if runner is not None]
        tracker = getattr(self, "dataset_actions", None)
        if tracker is not None:
            runners.extend(tracker.live_runners())
        runners.extend(getattr(self, "_profile_runs", None) or [])
        return runners

    def _on_input_event(self, runner, event, uuid, text):
        """Handle input-hold protocol events raised by a runner."""
        if event == "req":
            request = self._input_registry.register(runner, uuid, text)
            runner.log_input(f"INFO: [Input {request.number}][{request.label}] {text}")
        elif event == "ack":
            request = self._input_registry.release_uuid(uuid)
            if request is not None:
                # A question released as unanswered was not answered; say so.
                outcome = "unanswered" if text == ACK_REASON_UNANSWERED else "closed"
                runner.log_input(f"VERB: [Input {request.number}] {outcome}")
        elif event == "clear":
            for request in self._input_registry.release_runner(runner):
                runner.log_input(f"VERB: [Input {request.number}] withdrawn (task ended)")
        self._refresh_input_strip()
        self._recompute_stdin_enabled()

    def _refresh_input_strip(self):
        """Rebuild the held-message rows from the registry."""
        strip = self.input_strip
        for row in list(strip.get_children()):
            strip.remove(row)
        for request in self._input_registry.outstanding():
            row_text = request.row_text()
            label = Gtk.Label(label=row_text)
            label.set_halign(Gtk.Align.START)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_tooltip_text(row_text)
            row = Gtk.ListBoxRow()
            row.set_selectable(False)
            row.set_activatable(False)
            row.add(label)
            strip.add(row)
        strip.show_all()
        self.input_strip_frame.set_visible(bool(strip.get_children()))

    def _on_stdin_activate(self, entry):
        """Handle Enter key in the stdin entry."""
        self._send_stdin_text()

    def _on_stdin_send(self, button):
        """Handle Send button click."""
        self._send_stdin_text()

    def _send_stdin_text(self):
        """Route the entry text to the task it answers (MVS console model).

        "N response" answers held message N.  Bare text answers the sole
        held message when exactly one is outstanding, else the sole runner
        with a live step (e.g. a prompting user script that predates the
        input-hold helpers).  Anything ambiguous is rejected with a hint —
        input is never routed by a fixed priority order.
        """
        text = self.stdin_entry.get_text()
        self.stdin_entry.set_text("")
        number, answer = parse_user_input(text)
        if number is not None:
            request = self._input_registry.by_number(number)
            if request is None:
                self.log_message(f"WARN: No outstanding input message numbered {number}")
                return
            self._deliver_input(request.runner, text, answer)
            return
        request = self._input_registry.sole_outstanding()
        if request is not None:
            self._deliver_input(request.runner, text, text)
            return
        runner = sole_live_runner(self._all_runners())
        if runner is not None:
            self._deliver_input(runner, text, text)
            return
        self.log_message(
            "WARN: Input ignored - nothing is asking; "
            "reply to a held message as 'N response' (e.g. '3 y')"
        )

    def _deliver_input(self, runner, echoed_text, answer):
        """Echo the operator line and send the answer to the asking task."""
        runner.log_input(f"VERB: > {echoed_text}")
        runner.send_input(answer)


if __name__ == "__main__":
    from main import main

    main()
