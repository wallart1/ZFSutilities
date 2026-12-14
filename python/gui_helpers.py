"""
Shared GTK helper utilities used by multiple page modules.
"""

import os
import re
import shutil
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field

import gi

gi.require_version("Gdk", "3.0")  # Gdk 4.0 also exists; pin before any import
gi.require_version("Gtk", "3.0")
from backup_config import MSG_LEVELS, log_msg, set_log_sink
from gi.repository import Gdk, GLib, Gtk, Pango
from logging_config import DEFAULT_MSG_LEVEL
from mount_diagnostics import unmountable_signature
from zfs_repository import block_device_id, get_default_repository, zvol_device_path


def set_monospace_font(renderer):
    """Render a Gtk.CellRendererText in a fixed-pitch font.

    Use this for date/time columns so similar values align vertically.
    """
    renderer.set_property("font", "monospace")


def bold_label(text):
    """Return a Gtk.Label with bold Pango markup for section headings."""
    label = Gtk.Label()
    label.set_markup(f"<b>{text}</b>")
    label.set_halign(Gtk.Align.START)
    return label


def style_expander_label(expander, label_text, non_default):
    """Color an expander label orange when any child value is non-default."""
    label = expander.get_label_widget()
    if label is None:
        return
    if non_default:
        label.set_markup(f'<span foreground="orange"><b>{label_text}</b></span>')
    else:
        label.set_markup(f"<b>{label_text}</b>")


# CSS class marking widgets (Entry, ComboBoxText, CheckButton) whose value
# differs from the default, so non-default values are visible at a glance.
NON_DEFAULT_VALUE_CLASS = "zfsu-nondefault"
_NON_DEFAULT_CSS = f"""
.{NON_DEFAULT_VALUE_CLASS} {{
    color: orange;
}}
"""
_nondefault_css_installed = False


def ensure_nondefault_css():
    """Install the non-default-value CSS provider once per process.

    No-op when there is no default screen (headless/test environments) or
    when the provider is already installed.
    """
    global _nondefault_css_installed
    if _nondefault_css_installed:
        return
    screen = Gdk.Screen.get_default()
    if screen is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_NON_DEFAULT_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _nondefault_css_installed = True


def style_widget_value_nondefault(widget, non_default):
    """Color a widget's value orange (via CSS class) when non-default.

    Widgets without a style context (test fakes) are skipped silently.
    """
    ensure_nondefault_css()
    get_style_context = getattr(widget, "get_style_context", None)
    if not callable(get_style_context):
        return
    context = get_style_context()
    if context is None:
        return
    if non_default:
        context.add_class(NON_DEFAULT_VALUE_CLASS)
    else:
        context.remove_class(NON_DEFAULT_VALUE_CLASS)


def style_var_widgets_nondefault(widgets, defaults):
    """Style each var widget orange when its value differs from defaults.

    Returns True if any widget value differs.
    """
    non_default = False
    for key, widget in widgets.items():
        differs = _widget_value(widget) != defaults.get(key, "")
        style_widget_value_nondefault(widget, differs)
        if differs:
            non_default = True
    return non_default


# Relative font sizing for the log text widgets (View menu). Sizes move in
# steps rather than absolute values; step 0 removes the CSS override so the
# theme default returns exactly.
LOG_FONT_STEP_PT = 1.5
LOG_FONT_MIN_STEPS = -4
LOG_FONT_MAX_STEPS = 4
LOG_FONT_FALLBACK_PT = 10.0
LOG_FONT_CSS_CLASS = "zfsu-log-font"
LOG_FONT_STATE_INFO = "info_log"
LOG_FONT_STATE_LOGS = "logs_viewer"


def clamp_log_font_steps(steps):
    """Clamp a relative font step count to the supported range."""
    return max(LOG_FONT_MIN_STEPS, min(LOG_FONT_MAX_STEPS, steps))


def log_font_css(steps, base_pt):
    """Return the CSS that renders *steps* away from *base_pt* points."""
    size_pt = round(base_pt + steps * LOG_FONT_STEP_PT, 2)
    return f".{LOG_FONT_CSS_CLASS} {{ font-size: {size_pt:g}pt; }}"


def _widget_font_pt(widget):
    """Return the widget's current theme font size in points."""
    get_style_context = getattr(widget, "get_style_context", None)
    if not callable(get_style_context):
        return LOG_FONT_FALLBACK_PT
    context = get_style_context()
    if context is None:
        return LOG_FONT_FALLBACK_PT
    get_font = getattr(context, "get_font", None)
    if not callable(get_font):
        return LOG_FONT_FALLBACK_PT
    try:
        desc = get_font(Gtk.StateFlags.NORMAL)
        return desc.get_size() / Pango.SCALE
    except Exception:
        return LOG_FONT_FALLBACK_PT


class LogFontController:
    """Relative font sizing for one log Gtk.TextView, persisted in ui_state."""

    def __init__(self, widget, config=None, state_key="info_log"):
        self.widget = widget
        self.config = config
        self.state_key = state_key
        self.steps = 0
        self.base_pt = _widget_font_pt(widget)
        self._provider = None

    def larger(self):
        return self.set_steps(self.steps + 1)

    def smaller(self):
        return self.set_steps(self.steps - 1)

    def reset(self):
        return self.set_steps(0)

    def set_steps(self, steps, persist=True):
        """Apply *steps* (clamped); return the step count actually applied."""
        self.steps = clamp_log_font_steps(steps)
        self._apply()
        if persist:
            self._persist()
        return self.steps

    def css(self):
        """Return the CSS currently in effect (empty string at default)."""
        if self.steps == 0:
            return ""
        return log_font_css(self.steps, self.base_pt)

    def _apply(self):
        get_style_context = getattr(self.widget, "get_style_context", None)
        if not callable(get_style_context):
            return
        context = get_style_context()
        if context is None:
            return
        if self._provider is not None:
            context.remove_provider(self._provider)
            self._provider = None
        if self.steps == 0:
            context.remove_class(LOG_FONT_CSS_CLASS)
            return
        context.add_class(LOG_FONT_CSS_CLASS)
        provider = Gtk.CssProvider()
        provider.load_from_data(self.css().encode("utf-8"))
        context.add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._provider = provider

    def _persist(self):
        if self.config is None:
            return
        from backup_config import save_ui_state

        save_ui_state(self.config, {"font_sizes": {self.state_key: self.steps}})


def get_log_font_controller(app, state_key, widget):
    """Return the app's controller for *state_key*, creating it for *widget*."""
    controllers = getattr(app, "_log_font_controllers", None)
    if controllers is None:
        controllers = {}
        app._log_font_controllers = controllers
    controller = controllers.get(state_key)
    if controller is None or controller.widget is not widget:
        controller = LogFontController(widget, getattr(app, "config", None), state_key)
        controllers[state_key] = controller
    return controller


def restore_log_font_scale(app, widget, state_key):
    """Apply the saved relative font size for *state_key* to *widget*."""
    config = getattr(app, "config", None)
    if config is None:
        return
    from backup_config import get_ui_state

    saved = get_ui_state(config).get("font_sizes", {}).get(state_key)
    controller = get_log_font_controller(app, state_key, widget)
    if saved:
        controller.set_steps(saved, persist=False)


def _widget_value(widget):
    """Return the current string value of a var widget (Entry or ComboBoxText)."""
    get_active_text = getattr(widget, "get_active_text", None)
    if callable(get_active_text):
        value = get_active_text()
        if isinstance(value, str):
            return value
    get_text = getattr(widget, "get_text", None)
    if callable(get_text):
        value = get_text()
        if isinstance(value, str):
            return value
    return ""


ACTIVE_COLUMN_WIDTH = 60
TREEVIEW_MIN_WIDTH = 100

# Foreground color for rows that are not mounted (visible in light and dark themes).
UNMOUNTED_FG = "#00797A"

# Placeholder rows used while lazy-loading tree children.
PLACEHOLDER_NAMES = {"(loading...)", "(no datasets)", "(empty)", "(no holds)"}


def _row_fg_color(mounted, ds_type):
    """Return the foreground color for a dataset/snapshot row.

    Unmounted filesystems and snapshots are tinted so users can spot them
    immediately; volumes are tinted when no loop device is attached (their
    mounted flag holds the loop-attach state). Placeholders, holds, and pools
    keep the default color.
    """
    if not mounted and ds_type in ("filesystem", "snapshot", "volume"):
        return UNMOUNTED_FG
    return None


def configure_treeview_column(col, width=None, min_width=20, resizable=True):
    """Configure a TreeViewColumn as fixed-width and user-resizable.

    Fixed-width columns can be resized by the user and, unlike the default
    GROW_ONLY sizing, they allow the window to shrink horizontally. The
    column's minimum width is recorded so the persistence layer can later
    clamp restored widths to the intended minimum.
    """
    if width is None:
        width = min_width
    if min_width is not None:
        col.set_min_width(min_width)
    col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
    col.set_fixed_width(width)
    if resizable:
        col.set_resizable(True)


def enable_ctrl_click_deselect(view):
    """Let one Ctrl-click deselect a row even when *view* lacks focus.

    GTK3 tree views skip the ctrl-click selection toggle unless the view
    already holds keyboard focus: the toggle helper returns early when
    ``has_focus()`` is false, and the focus grab happens at the end of
    GTK's own gesture handler — one click too late. This runs on
    ``button-press-event``, which fires before the view's bubble-phase
    gesture, so grabbing focus here lets the toggle pass on the same
    click. The modifier test mirrors GTK's own: the
    MODIFIER_INTENT_MODIFY_SELECTION mask must be fully present in the
    event state. Returning False leaves all normal handling (toggle,
    plain/shift clicks, context menus, drags) to GTK.
    """

    def _grab_focus_on_ctrl_press(_view, event):
        if event.button == 1 and not _view.has_focus():
            mask = _view.get_modifier_mask(Gdk.ModifierIntent.MODIFY_SELECTION)
            if (event.state & mask) == mask:
                _view.grab_focus()
        return False

    view.connect("button-press-event", _grab_focus_on_ctrl_press)


def set_column_header_tooltip(col, title, tooltip, xalign=None):
    """Put *tooltip* on *col*'s header, titled *title*.

    TreeViewColumn is not a Gtk.Widget, so the tooltip must live on real
    widgets. The label set as the column's title widget via
    ``col.set_widget()`` carries it — but GTK seats that label inside the
    header button at its natural text width, so the label alone leaves
    most of a wide heading without a tooltip. Once realized, the label
    also arms the enclosing header button (``_on_header_label_realize``),
    which spans the full heading. *xalign*, when given, mirrors an
    explicit column heading alignment (e.g. right-aligned numeric
    headings) on the label, which the header button would otherwise
    center.
    """
    header = Gtk.Label(label=title)
    header.set_tooltip_text(tooltip)
    if xalign is not None:
        header.set_xalign(xalign)
    header.connect("realize", _on_header_label_realize)
    header.show_all()
    col.set_widget(header)


def _on_header_label_realize(label):
    """Arm the enclosing header button with the label's tooltip.

    Runs when the header label is realized inside its column's header
    ``Gtk.Button``; the button spans the full heading width, unlike the
    label, which GTK allocates only its natural text width. Without a
    button ancestor (exotic backends) there is nothing to arm.
    """
    button = label.get_ancestor(Gtk.Button)
    if button is not None:
        button.set_tooltip_text(label.get_tooltip_text())


# Slack subtracted from a column's width when deciding whether cell text
# fits: the cell's focus padding plus a pixel or two, so exactly-fitting
# text does not pop a tooltip.
_CELL_FIT_SLACK_PX = 6


def attach_cell_tooltips(view, store, offset=0, column_map=None):
    """Show hovered cells' full text on an ellipsizing treeview.

    Enables the view's tooltip window and connects the shared
    ``_on_cell_query_tooltip`` handler with *store* and *offset* (the
    number of leading store columns — typically a hidden identity key —
    that precede the visible columns). *column_map*, when given,
    overrides the offset arithmetic for views whose visible column
    order does not match the store order: one store column index (or
    None, meaning that visible column never tooltips) per visible
    column position.
    """
    view.set_has_tooltip(True)
    view.connect("query-tooltip", _on_cell_query_tooltip, store, offset, column_map)


def _on_cell_query_tooltip(view, x, y, keyboard_mode, tooltip, store, offset, column_map=None):
    """Show the full text of a hovered cell whose text does not fit.

    Cells ellipsize, so the tooltip matters only where the rendered text
    is actually clipped: the text is measured with the view's own Pango
    context against the column's allocated width (``_cell_text_fits``).
    Hovers over empty space, cells whose text fits, and empty cells
    return False so GTK falls through to the default behaviour. The
    store column is the visible column index plus *offset* (the hidden
    identity key occupies column 0 when present), unless *column_map*
    names the store column for each visible position — a None entry
    suppresses the tooltip for that column.
    """
    bin_x, bin_y = view.convert_widget_to_bin_window_coords(x, y)
    hit = view.get_path_at_pos(bin_x, bin_y)
    if not hit or hit[1] is None:
        return False
    path, column = hit[0], hit[1]
    col_index = view.get_columns().index(column)
    if column_map is not None:
        if col_index >= len(column_map) or column_map[col_index] is None:
            return False
        store_col = column_map[col_index]
    else:
        store_col = col_index + offset
    text = store[path][store_col]
    if not isinstance(text, str) or not text:
        return False
    if _cell_text_fits(view, column, text):
        return False
    tooltip.set_text(text)
    return True


def _cell_text_fits(view, column, text):
    """True when *text* renders within *column*'s width; None when unsure.

    The comparison needs real integers out of GTK (the Pango layout's
    pixel size, the column's allocated width); anything else — the
    mocked-GTK test environment, an exotic backend — answers None so the
    caller shows the tooltip rather than suppressing it on a guess.
    """
    try:
        layout = view.create_pango_layout(text)
        pixel_width, _pixel_height = layout.get_pixel_size()
        column_width = column.get_width()
    except (AttributeError, TypeError, ValueError):
        return None
    if not isinstance(pixel_width, int) or not isinstance(column_width, int):
        return None
    return pixel_width <= max(0, column_width - _CELL_FIT_SLACK_PX)


def set_action_tooltip(button, reason=None):
    """Set *button*'s tooltip to *reason*, or restore its static tooltip.

    Action-panel buttons carry a static description (stored as
    ``button._action_tooltip`` when built); sensitivity handlers overwrite
    it with the reason a button is currently unavailable. This helper is
    the single write path: a *reason* explains the disabled state, no
    reason restores the static tooltip instead of blanking it. Buttons
    without a stored static tooltip fall back to "" as before.
    """
    button.set_tooltip_text(reason or getattr(button, "_action_tooltip", None) or "")


# Fallback row height when theme metrics are unavailable (mocked tests,
# exotic backends): text plus the GTK3 treeview vertical separator.
TREEVIEW_ROW_HEIGHT_FALLBACK = 26

# Rows a capped table shows at most before it starts scrolling.
TABLE_ROW_TARGET = 20

# Pixel floor a capped table's window keeps when its rows do not reach
# the cap (short and empty tables) — the scrolled window's
# min_content_height.  Realized-geometry checks bound window slack in
# pixels, never row units: a row-unit bound drifts with the host's row
# height.
TABLE_MIN_FLOOR_PX = 60


def treeview_row_height(view):
    """One treeview row's pixel height from the theme, or the fallback.

    Text height comes from the view's Pango metrics; the vertical
    separator (the GTK3 row gap, a style property) is added on top. Any
    metrics failure (mocked GTK, unusual backend) falls back to a
    conventional row height rather than guessing with the mock objects.
    """
    try:
        context = view.get_pango_context()
        font = view.get_style_context().get_font(Gtk.StateFlags.NORMAL)
        metrics = context.get_metrics(font)
        text_height = (metrics.get_ascent() + metrics.get_descent()) // Pango.SCALE
        separator = int(view.style_get_property("vertical-separator") or 0)
        height = text_height + separator
        if height <= 0:
            return TREEVIEW_ROW_HEIGHT_FALLBACK
        return height
    except (TypeError, AttributeError, ValueError):
        return TREEVIEW_ROW_HEIGHT_FALLBACK


def capped_treeview_scroll(view, row_target=TABLE_ROW_TARGET, fixed_rows=False):
    """Wrap a TreeView in its own scrolled window sized by its rows.

    Every table in the GUI sizes to its data: the window grows with the
    rows up to *row_target* rows and stops there — taller tables scroll
    inside the window, which shows at most *row_target* rows whatever
    the row count. The vertical scrollbar sits at the window's right
    edge, and a horizontal scrollbar appears whenever the fixed-width
    columns overflow it. The one-row allowance over the target absorbs
    a classic (non-overlay) horizontal scrollbar's height, so the
    target row count stays visible with or without one; an empty table
    keeps a small header-only floor. ``propagate_natural_height`` is
    essential — without it the scrolled window's natural height is its
    ``min_content_height`` and the table collapses to a couple of rows.
    Callers wanting a constant *row_target*-line window whatever the
    row count (short and empty tables included) may pass
    ``fixed_rows=True``, which pins the window's minimum height to the
    cap.
    """
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    row_height = treeview_row_height(view)
    header = row_height + 2
    # The +1-row allowance absorbs the horizontal scrollbar's height so
    # the target row count stays visible.
    cap = header + (row_target + 1) * row_height
    scroll.set_min_content_height(cap if fixed_rows else TABLE_MIN_FLOOR_PX)
    scroll.set_max_content_height(cap)
    scroll.set_propagate_natural_height(True)
    scroll.add(view)
    return scroll


def section_header(text, subtitle=""):
    """Return a bold section title label with optional dimmed subtitle.

    *text* and *subtitle* are plain strings: both are Pango-escaped
    before being embedded in markup, so titles may carry &, <, or >
    (e.g. "Findings & Recommendations") without breaking the parser.
    Both labels ellipsize: a Gtk.Label's minimum width is its full
    natural text width, so an unellipsized header pins the page's
    minimum at its longest title and grows a page-level horizontal
    scrollbar in narrow windows even though every table on the page
    already scrolls on its own.
    """
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    title = Gtk.Label()
    title.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>")
    title.set_halign(Gtk.Align.START)
    title.set_ellipsize(Pango.EllipsizeMode.END)
    box.pack_start(title, False, False, 0)
    if subtitle:
        sub = Gtk.Label()
        sub.set_markup(f"<small><i>{GLib.markup_escape_text(subtitle)}</i></small>")
        sub.set_halign(Gtk.Align.START)
        sub.set_ellipsize(Pango.EllipsizeMode.END)
        box.pack_start(sub, False, False, 0)
    return box


def note_label():
    """Return a hidden italic note label (availability placeholders).

    The label wraps at whatever width the page grants it: an unwrapped
    label's minimum width is its full natural text width, so a long
    availability note would pin the page's minimum at that width and grow
    a page-level horizontal scrollbar that shadows every table's own
    scrollbar. Wrapping drops the label's minimum to its longest word, so
    the page minimum stays with the tables.
    """
    label = Gtk.Label()
    label.set_halign(Gtk.Align.START)
    label.set_xalign(0.0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD)
    label.set_no_show_all(True)
    label.hide()
    return label


def show_note(label, text):
    """Show *label* with italic plain *text* (the availability-note pattern).

    The text is Pango-escaped, so ampersands and angle brackets render
    literally instead of aborting markup parsing.
    """
    label.set_markup(f"<i>{GLib.markup_escape_text(text)}</i>")
    label.show()


def set_text_if_changed(label, text):
    """Update a label only when the text changed (avoids flicker)."""
    if label.get_text() != text:
        label.set_text(text)


def combo_text(combo) -> str:
    """Return a combo box's active text as a str ('' when it is not one).

    Mocked combo boxes answer get_active_text() with objects that are not
    str; every change handler reads the text through this helper.
    """
    text = combo.get_active_text()
    return text if isinstance(text, str) else ""


def reconcile_rows(store, new_rows):
    """Update a ListStore in place (flicker-free).

    Rows are keyed on their first two columns (pool, vdev) so multiple
    vdevs of one pool stay distinct.
    """
    existing = {}
    tree_iter = store.get_iter_first()
    while tree_iter:
        key = (store.get_value(tree_iter, 0), store.get_value(tree_iter, 1))
        existing[key] = tree_iter
        tree_iter = store.iter_next(tree_iter)
    for key in list(existing):
        if key not in new_rows:
            store.remove(existing.pop(key))
    for key, row in new_rows.items():
        if key in existing:
            tree_iter = existing[key]
            for col_idx, val in enumerate(row):
                if store.get_value(tree_iter, col_idx) != val:
                    store.set_value(tree_iter, col_idx, val)
        else:
            store.append(list(row))


def setup_row_scroll(scrolled_window, treeview):
    """Set the scroll step increment to match the TreeView row height.

    Connects to the treeview's size-allocate signal to update the vadjustment
    step increment once rows are rendered.
    """

    def _update_step(tv, _allocation):
        model = tv.get_model()
        if model is None:
            return
        tree_iter = model.get_iter_first()
        if tree_iter is None:
            return
        path = model.get_path(tree_iter)
        rect = tv.get_background_area(path, None)
        if rect.height > 0:
            vadj = scrolled_window.get_vadjustment()
            if vadj.get_step_increment() != rect.height:
                vadj.set_step_increment(rect.height)

    treeview.connect("size-allocate", _update_step)


# ---------------------------------------------------------------------------
# Cell data functions
# ---------------------------------------------------------------------------


def dataset_name_cell_func(column, renderer, model, tree_iter, data=None):
    """Style: bold for pools, italic for snapshots and holds, normal for datasets.
    Clone datasets get a [clone] suffix. Placeholder rows are gray italic.

    Foreground color for unmounted rows is supplied by the `foreground` column
    attribute on the Name renderer; this function only overrides it for gray
    placeholder text.
    """
    name = model.get_value(tree_iter, 0)
    if name in ("(loading...)", "(no datasets)", "(empty)", "(no holds)"):
        renderer.set_property("weight", Pango.Weight.NORMAL)
        renderer.set_property("style", Pango.Style.ITALIC)
        renderer.set_property("foreground", "gray")
        renderer.set_property("markup", None)
        renderer.set_property("text", name)
        return
    ds_type = model.get_value(tree_iter, 2)
    origin = model.get_value(tree_iter, 6)
    if model.iter_parent(tree_iter) is None:
        renderer.set_property("weight", Pango.Weight.BOLD)
        renderer.set_property("style", Pango.Style.NORMAL)
        renderer.set_property("markup", None)
        renderer.set_property("text", name)
    elif ds_type == "hold" or name.startswith("@"):
        renderer.set_property("weight", Pango.Weight.NORMAL)
        renderer.set_property("style", Pango.Style.ITALIC)
        renderer.set_property("markup", None)
        renderer.set_property("text", name)
    elif origin and ds_type in ("filesystem", "volume"):
        escaped = GLib.markup_escape_text(name)
        renderer.set_property("weight", Pango.Weight.NORMAL)
        renderer.set_property("style", Pango.Style.NORMAL)
        renderer.set_property("markup", f'{escaped} <span foreground="gray">[clone]</span>')
    else:
        renderer.set_property("weight", Pango.Weight.NORMAL)
        renderer.set_property("style", Pango.Style.NORMAL)
        renderer.set_property("markup", None)
        renderer.set_property("text", name)


# ---------------------------------------------------------------------------
# Full name builder
# ---------------------------------------------------------------------------


def build_full_dataset_name(model, tree_iter):
    """Walk up the tree to build the full ZFS name from a TreeIter.

    Stops at hold rows — for a hold, returns only up to the parent snapshot.
    """
    parts = []
    it = tree_iter
    while it is not None:
        val = model.get_value(it, 0)
        ds_type = model.get_value(it, 2)
        if ds_type == "hold":
            it = model.iter_parent(it)
            continue
        parts.append(val)
        it = model.iter_parent(it)
    parts.reverse()
    result = parts[0]
    for p in parts[1:]:
        if p.startswith("@"):
            result += p
        else:
            result += "/" + p
    return result


# ---------------------------------------------------------------------------
# Expand / collapse state helpers
# ---------------------------------------------------------------------------


def get_expanded_rows(store, view):
    """Return set of full dataset names whose rows are currently expanded."""
    expanded = set()

    def _walk(tree_iter, prefix):
        while tree_iter:
            name = store.get_value(tree_iter, 0)
            full = f"{prefix}/{name}" if prefix else name
            path = store.get_path(tree_iter)
            if view.row_expanded(path):
                expanded.add(full)
            child = store.iter_children(tree_iter)
            if child:
                _walk(child, full)
            tree_iter = store.iter_next(tree_iter)

    _walk(store.get_iter_first(), "")
    return expanded


def restore_expanded_rows(store, view, expanded):
    """Re-expand rows that were previously expanded, loading children as needed."""

    def _walk(tree_iter, prefix):
        while tree_iter:
            name = store.get_value(tree_iter, 0)
            full = f"{prefix}/{name}" if prefix else name
            next_iter = store.iter_next(tree_iter)
            if full in expanded:
                path = store.get_path(tree_iter)
                loaded = store.get_value(tree_iter, 7)
                if not loaded and name != "(loading...)":
                    on_row_expanded(view, tree_iter, path)
                view.expand_row(path, False)
                child = store.iter_children(tree_iter)
                if child:
                    _walk(child, full)
            tree_iter = next_iter

    _walk(store.get_iter_first(), "")


def expand_tree_recursively(view, store, tree_iter=None):
    """Expand *tree_iter* and all of its lazy-loaded descendants.

    If *tree_iter* is None, start from the first root row.  Placeholder rows
    such as ``(loading...)`` are skipped.
    """
    if tree_iter is None:
        tree_iter = store.get_iter_first()
    if tree_iter is None:
        return

    path = store.get_path(tree_iter)
    if not view.row_expanded(path):
        view.expand_row(path, False)

    child = store.iter_children(tree_iter)
    while child:
        name = store.get_value(child, 0)
        if name not in PLACEHOLDER_NAMES:
            expand_tree_recursively(view, store, child)
        child = store.iter_next(child)


def _tree_path_indices(path):
    """Return a list of integer indices for a Gtk.TreePath or test path."""
    if hasattr(path, "get_indices"):
        return list(path.get_indices())
    if isinstance(path, str):
        return [int(p) for p in path.split(":") if p]
    if isinstance(path, (list, tuple)):
        return [int(p) for p in path]
    return []


def expand_path_to_row(view, store, path):
    """Expand every ancestor of *path* so the target row is visible.

    Lazy-loaded ancestors are loaded before they are expanded.  The target
    row itself is not expanded.  Returns the target TreeIter, or None if the
    path cannot be reached.
    """
    indices = _tree_path_indices(path)
    if not indices:
        return None

    it = None
    for depth, idx in enumerate(indices):
        if depth == 0:
            it = store.get_iter_first()
            for _ in range(idx):
                if it is None:
                    return None
                it = store.iter_next(it)
        else:
            child = store.iter_children(it)
            it = child
            for _ in range(idx):
                if it is None:
                    return None
                it = store.iter_next(it)

        if it is None:
            return None

        subpath = Gtk.TreePath.new_from_indices(indices[: depth + 1])
        name = store.get_value(it, 0)
        loaded = store.get_value(it, 7)
        if (
            depth < len(indices) - 1
            and not view.row_expanded(subpath)
            and not loaded
            and name not in PLACEHOLDER_NAMES
        ):
            on_row_expanded(view, it, subpath)
        if depth < len(indices) - 1 and not view.row_expanded(subpath):
            view.expand_row(subpath, False)

    return it


# ---------------------------------------------------------------------------
# Lazy loaders
# ---------------------------------------------------------------------------


def on_row_expanded(view, tree_iter, path, _data=None):
    """Load children on demand when a row is expanded."""
    store = view.get_model()
    loaded = store.get_value(tree_iter, 7)
    if loaded:
        return

    # Mark as loaded to prevent re-entry
    store.set_value(tree_iter, 7, True)

    repo = getattr(view, "_zfs_repo", None) or get_default_repository()
    _load_children_for_row(store, tree_iter, repo)


def _row_child_kind(name, ds_type):
    """Classify a tree row for child loading: 'dataset', 'snapshot', or 'other'."""
    if ds_type in ("filesystem", "volume") or (not name.startswith("@") and ds_type != "hold"):
        return "dataset"
    if name.startswith("@") or ds_type == "snapshot":
        return "snapshot"
    return "other"


def _load_children_for_row(store, tree_iter, repo):
    """Populate a row's children: loop partitions, snapshots, sub-datasets, holds."""
    name = store.get_value(tree_iter, 0)
    ds_type = store.get_value(tree_iter, 2)
    kind = _row_child_kind(name, ds_type)

    if kind == "dataset":
        full_name = build_full_dataset_name(store, tree_iter)
        if ds_type == "volume":
            load_volume_loop_children(store, tree_iter, full_name, repo=repo)
        load_dataset_children(store, tree_iter, full_name, repo=repo)
    elif kind == "snapshot":
        full_name = build_full_dataset_name(store, tree_iter)
        load_snapshot_children(store, tree_iter, full_name, repo=repo)

    # If nothing loaded, add placeholder BEFORE removing dummy so GTK never
    # sees a childless row (which would auto-collapse it).
    has_real = False
    child = store.iter_children(tree_iter)
    while child:
        if store.get_value(child, 0) != "(loading...)":
            has_real = True
            break
        child = store.iter_next(child)

    if not has_real:
        label = "(no holds)" if kind == "snapshot" else "(empty)"
        store.append(tree_iter, [label, "", "", "", "", "", "", True, False, None])

    # Now safe to remove dummy — row still has at least one child
    child = store.iter_children(tree_iter)
    while child:
        next_child = store.iter_next(child)
        if store.get_value(child, 0) == "(loading...)":
            store.remove(child)
        child = next_child


def reload_row_children(store, tree_iter, repo=None):
    """Reload a row's children in place (e.g. after a loop attach/detach).

    The row is marked loaded again afterwards so a later expansion does not
    append a second set of children on top of the reloaded ones.
    """
    repo = repo or get_default_repository()
    child = store.iter_children(tree_iter)
    while child:
        nxt = store.iter_next(child)
        store.remove(child)
        child = nxt
    store.set_value(tree_iter, 7, False)
    _load_children_for_row(store, tree_iter, repo)
    store.set_value(tree_iter, 7, True)


def load_volume_loop_children(store, vol_iter, vol_name, repo=None):
    """Append loop-partition rows under a volume (or volume snapshot) row.

    *vol_name* is the full name of the zvol or of one of its snapshots
    (``pool/vol@snap``): both are attached through a ``/dev/zvol/...`` device.
    Does nothing when no loop device is attached to it. Partition rows are
    leaves: the Type column holds the filesystem type, or the literal
    "No filesystem" when no filesystem is detected.
    """
    repo = repo or get_default_repository()
    try:
        loop_dev = repo.loop_find(zvol_device_path(vol_name))
        if not loop_dev:
            return False
        for part in repo.loop_partitions(loop_dev):
            type_val = part.fstype if part.has_filesystem else "No filesystem"
            mounted = bool(part.mountpoint)
            store.append(
                vol_iter,
                [os.path.basename(part.device), "", type_val, "", "", "", "", True, mounted, None],
            )
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Could not load loop partitions for {vol_name}: {e}")
        return False
    return True


def find_tree_iter_by_full_name(store, full_name):
    """Return the tree iter whose build_full_dataset_name equals full_name, or None."""
    found = None

    def _walk(tree_iter):
        nonlocal found
        while tree_iter and found is None:
            if build_full_dataset_name(store, tree_iter) == full_name:
                found = tree_iter
                return
            child = store.iter_children(tree_iter)
            if child:
                _walk(child)
            tree_iter = store.iter_next(tree_iter)

    _walk(store.get_iter_first())
    return found


def get_mounted_snapshots():
    """Return the set of currently mounted ZFS snapshots.

    Parses ``mount -t zfs`` output because the ``.zfs/snapshot/<snap>``
    directory is an automount stub that exists (and can auto-mount on access)
    even when the snapshot is not currently mounted.  Relying on the directory
    alone therefore makes unmounted snapshots appear still mounted.
    """
    mounted = set()
    try:
        result = subprocess.run(
            ["mount", "-t", "zfs"], capture_output=True, text=True, errors="replace", check=False
        )
        if result.returncode != 0:
            return mounted
        for line in result.stdout.splitlines():
            parts = line.split()
            if not parts:
                continue
            source = parts[0]
            if "@" in source:
                mounted.add(source)
            elif "/.zfs/snapshot/" in source:
                # Automounted snapshots are sometimes listed as
                # dataset/.zfs/snapshot/snap instead of dataset@snap.
                ds, _, snap = source.partition("/.zfs/snapshot/")
                if ds and snap:
                    mounted.add(f"{ds}@{snap}")
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass
    return mounted


def load_dataset_children(store, ds_iter, ds_name, repo=None):
    """Load snapshots and sub-datasets for a dataset (snapshots first)."""
    repo = repo or get_default_repository()

    # Build a set of explicitly mounted ZFS snapshots so each snapshot row can
    # show its own mount state independent of the parent dataset.
    mounted_snaps = get_mounted_snapshots()

    # A snapshot of a volume is mounted through a loop device on the
    # snapshot's own device, exactly as a volume is on its own
    # (update_mounted_states judges both that way); the mount listing knows
    # nothing of those. The loop listing is matched by device id: it names
    # the resolved /dev/zd device, not the /dev/zvol path.
    parent_is_volume = store.get_value(ds_iter, 2) == "volume"
    loop_attached = set()
    if parent_is_volume:
        try:
            loop_attached = repo.loop_attached_backing_ids() or set()
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"WARN: Could not read the attached loop devices of {ds_name}: {e}")

    # Load snapshots of this exact dataset (not descendants).
    # depth=1 is required because ZFS does not list a dataset's own snapshots
    # at depth=0; depth=1 returns the target's snapshots and direct children's.
    try:
        snaps = [
            row
            for row in repo.list_snapshots(ds_name, depth=1)
            if row.name.split("@")[0] == ds_name
        ]
        for row in snaps:
            snap_part = "@" + row.name.split("@")[1]
            row_data = [row.creation, row.ds_type, row.used, row.avail, row.refer]
            clones_val = row.clones if row.clones != "-" else ""
            if parent_is_volume:
                mounted = block_device_id(zvol_device_path(row.name)) in loop_attached
            else:
                mounted = row.name in mounted_snaps
            fg_color = _row_fg_color(mounted, "snapshot")
            child_iter = store.append(
                ds_iter,
                [snap_part] + row_data + [clones_val, False, mounted, fg_color],
            )
            store.append(
                child_iter,
                ["(loading...)", "", "", "", "", "", "", True, False, None],
            )
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Could not load snapshots for {ds_name}: {e}")

    # Load sub-datasets
    try:
        children = repo.list_datasets(pool=ds_name, depth=1)
        children = [row for row in children if row.name != ds_name and row.ds_type != "snapshot"]
        # Volumes report mounted='-' from ZFS; their mounted flag is the
        # loop-attach state, resolved with one bulk losetup listing that is
        # matched by device id (the listing names the resolved /dev/zd device).
        loop_attached = (
            (repo.loop_attached_backing_ids() or set())
            if any(row.ds_type == "volume" for row in children)
            else set()
        )
        for row in children:
            row_data = [row.creation, row.ds_type, row.used, row.avail, row.refer]
            origin_val = row.origin if row.origin != "-" else ""
            short_name = row.name.rsplit("/", 1)[-1]
            if row.ds_type == "volume":
                mounted = block_device_id(zvol_device_path(row.name)) in loop_attached
            else:
                mounted = row.mounted == "yes"
            fg_color = _row_fg_color(mounted, row.ds_type)
            child_iter = store.append(
                ds_iter,
                [short_name] + row_data + [origin_val, False, mounted, fg_color],
            )
            store.append(
                child_iter,
                ["(loading...)", "", "", "", "", "", "", True, False, None],
            )
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Could not load children for {ds_name}: {e}")


def load_snapshot_children(store, snap_iter, snap_name, repo=None):
    """Load holds for a snapshot — and its loop partitions for a mounted volume snapshot.

    *snap_name* is the full ``dataset@snapshot`` name. A snapshot of a volume
    that is loop-attached lists its partitions first, exactly as a mounted
    volume does; its holds follow.
    """
    repo = repo or get_default_repository()
    parent_iter = store.iter_parent(snap_iter)
    if parent_iter is not None and store.get_value(parent_iter, 2) == "volume":
        load_volume_loop_children(store, snap_iter, snap_name, repo=repo)
    try:
        for hold in repo.list_holds(snap_name):
            store.append(
                snap_iter,
                [hold.tag, hold.date, "hold", "", "", "", "", True, False, None],
            )
    except subprocess.CalledProcessError:
        pass


# ---------------------------------------------------------------------------
# Button styling
# ---------------------------------------------------------------------------


def set_button_markup_red(button, dirty):
    """Set a button label red if dirty, normal if clean."""

    def _find_label(widget):
        if isinstance(widget, Gtk.Label):
            return widget
        if hasattr(widget, "get_children"):
            for child in widget.get_children():
                found = _find_label(child)
                if found:
                    return found
        if hasattr(widget, "get_child"):
            child = widget.get_child()
            if child:
                return _find_label(child)
        return None

    lbl = _find_label(button)
    if lbl:
        text = lbl.get_text()
        lbl.set_markup(f'<span foreground="red">{text}</span>' if dirty else text)


def set_button_markup(widget, markup):
    """Recursively find a Gtk.Label inside *widget* and set its markup."""
    if isinstance(widget, Gtk.Label):
        widget.set_markup(markup)
        return True
    if hasattr(widget, "get_children"):
        for child in widget.get_children():
            if set_button_markup(child, markup):
                return True
    if hasattr(widget, "get_child"):
        child = widget.get_child()
        if child and set_button_markup(child, markup):
            return True
    return False


def show_error(app, msg):
    """Show a modal error dialog and wait for the user to dismiss it."""
    dlg = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.OK,
        text=msg,
    )
    run_dialog(dlg)
    dlg.destroy()


def show_error_dialog(app, message):
    """Show a modal error dialog and wait for the user to dismiss it."""
    dlg = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.OK,
        text=message,
    )
    run_dialog(dlg)
    dlg.destroy()


def show_warning_dialog(app, message):
    """Show a modal warning dialog and wait for the user to dismiss it."""
    dlg = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.OK,
        text=message,
    )
    run_dialog(dlg)
    dlg.destroy()


def refuse_non_managed_pool_endpoints(app, ctx, endpoints, action):
    """Refuse *action* while any dataset endpoint names a non-managed pool.

    Returns True when refused. Managed = registered AND online (the Pools
    tab's meaning of online: imported, any health). Unregistered pools are
    never touched and never saved into configs; the Pools tab registers
    them. Remote endpoints ("host:path") and placeholders ("<offsite>")
    are not local pools and pass.
    """
    from feature_config import get_pool_names, non_managed_endpoint_pools

    if not any(endpoints):
        return False
    repo = getattr(ctx, "zfs_repository", None)
    online = []
    if repo is not None:
        try:
            online = [row.name for row in repo.list_pools()]
        except (subprocess.CalledProcessError, FileNotFoundError, OSError) as e:
            log_msg(f"WARN: Error listing pools: {e}")
    offenders = non_managed_endpoint_pools(endpoints, ctx.config, online)
    if not offenders:
        return False
    registered = set(get_pool_names(ctx.config))
    for name in offenders:
        reason = "offline" if name in registered else "not registered"
        log_msg(f"WARN: Pool '{name}' {reason} — {action} refused")
    listing = "\n".join(
        f"Pool '{name}' is {'offline' if name in registered else 'not registered'}."
        for name in offenders
    )
    show_warning_dialog(
        app,
        f"{action[0].upper() + action[1:]} refused.\n\n{listing}\n"
        "Register the pool(s) on the Pools tab first.",
    )
    return True


# ---------------------------------------------------------------------------
# Dirty state tracker
# ---------------------------------------------------------------------------


class PageAttention:
    """Per-page "needs attention" bookkeeping for sidebar tab labels.

    Each page can have several independent causes (e.g. Checkagainst's
    unsaved changes and its stale derived entries); the page's tab label
    turns red when ANY cause is active. Pure logic — the window applies
    ``label_text`` to the real label widgets.
    """

    def __init__(self):
        self._causes = {}

    def set(self, page, cause, active):
        """Record a cause state; return True when the page's OR changed."""
        causes = self._causes.setdefault(page, {})
        was_active = any(causes.values())
        causes[cause] = bool(active)
        return any(causes.values()) != was_active

    def is_active(self, page):
        return any(self._causes.get(page, {}).values())

    def label_text(self, page, title):
        """Markup for the page's tab label: red when attention is active."""
        if self.is_active(page):
            return f"<span foreground='red'>{title}</span>"
        return title


def set_page_tab_attention(app, page, cause, active):
    """Turn a page's sidebar tab text red while the page needs attention.

    Bridge for page modules: reaches the window's attention styler when the
    app provides one ( MagicMock test apps and partially built windows just
    no-op ).
    """
    styler = getattr(app, "set_page_attention", None)
    if styler is not None:
        styler(page, cause, active)


class DirtyTracker:
    """Generic dirty-state tracker for a page.

    Usage:
        tracker = DirtyTracker(app, collect_fn, save_button_attr_name)
        tracker.mark_clean()          # call after saving
        tracker.check()               # call on any change
        tracker.revert(load_fn)       # call to revert

    *mirror_button_attr* names a second button (e.g. "Add Profile to
    Schedule") that mirrors the Save button's red dirty styling.
    *page_name* additionally turns the page's sidebar tab text red while
    dirty.
    """

    def __init__(self, app, collect_fn, save_button_attr, mirror_button_attr=None, page_name=None):
        self.app = app
        self.collect_fn = collect_fn
        self.save_button_attr = save_button_attr
        self.mirror_button_attr = mirror_button_attr
        self.page_name = page_name
        self._saved = collect_fn()

    def mark_clean(self):
        self._saved = self.collect_fn()
        self._update_button(False)

    def check(self):
        dirty = self.collect_fn() != self._saved
        self._update_button(dirty)
        return dirty

    def revert(self, load_fn):
        load_fn(self._saved)
        self._update_button(False)

    def _update_button(self, dirty):
        btn = getattr(self.app, self.save_button_attr, None)
        if btn:
            set_button_markup_red(btn, dirty)
        if self.mirror_button_attr:
            mirror = getattr(self.app, self.mirror_button_attr, None)
            if mirror:
                set_button_markup_red(mirror, dirty)
        if self.page_name:
            set_page_tab_attention(self.app, self.page_name, "dirty", dirty)


# ---------------------------------------------------------------------------
# Modal dialog dimming
# ---------------------------------------------------------------------------

# Darkness of the sheet laid over every other window's contents while a
# modal dialog is open: black at this alpha (0 = invisible, 1 = solid black).
MODAL_DIM_DARKNESS = 0.4

# Open modal dialogs, innermost last, and the sheet covering each dimmed
# window's contents (removed when the stack empties).
_modal_dim_stack = []
_dim_sheets = {}


class _ModalSheet:
    """A translucent black sheet laid over one window's contents.

    The sheet is a layer INSIDE the target window: the window's own content
    widget is wrapped in a Gtk.Overlay and the sheet becomes the overlay's
    top layer, filling the window. The window manager never sees the sheet,
    so it cannot be stacked over the modal, follow the user to another
    workspace, or outlive the GUI. It is a visual cue only: insensitive
    and passed through by the overlay, it leaves pointer behaviour exactly
    as it was — the modal grab remains the one thing that blocks input.

    Construction raises when *target* cannot take a sheet (no single
    content widget, or a mock), which _modal_sheet_for turns into "not
    covered".
    """

    def __init__(self, target):
        self.target = target
        self.overlay = None
        if target.get_toplevel() is not target:
            raise RuntimeError("target is not a toplevel")
        content = target.get_child()
        if content is None:
            raise RuntimeError("target has no content widget")
        self.content = content

        # Everything that can fail is built and wired BEFORE the target is
        # touched, so a failure here leaves the window exactly as it was.
        # The sheet needs a window of its own (EventBox): drawn as a plain
        # no-window widget it would hide under the content's own windows.
        sheet = Gtk.EventBox()
        sheet.set_app_paintable(True)
        sheet.set_halign(Gtk.Align.FILL)
        sheet.set_valign(Gtk.Align.FILL)
        sheet.set_hexpand(True)
        sheet.set_vexpand(True)
        sheet.set_can_focus(False)
        sheet.set_sensitive(False)
        sheet.connect("draw", self._on_draw)

        overlay = Gtk.Overlay()
        overlay.add_overlay(sheet)
        overlay.set_overlay_pass_through(sheet, True)

        target.remove(content)
        try:
            overlay.add(content)
        except Exception:
            target.add(content)
            raise
        target.add(overlay)
        # Only the new widgets are shown: the content widget keeps the
        # visibility its own code gave it (show_all would reveal what the
        # app hid on purpose).
        overlay.show()
        sheet.show()
        self.overlay = overlay
        self.sheet = sheet

    @staticmethod
    def _on_draw(_widget, cr):
        cr.set_source_rgba(0.0, 0.0, 0.0, MODAL_DIM_DARKNESS)
        cr.paint()
        return False

    def close(self):
        """Put the content widget back as the window's direct child."""
        overlay, self.overlay = self.overlay, None
        self.sheet = None
        try:
            if overlay is None or self.target.get_child() is not overlay:
                return  # the window went away with its sheet; nothing to restore
            overlay.remove(self.content)
            self.target.remove(overlay)
            self.target.add(self.content)
            overlay.destroy()
        except Exception:
            return  # the window went away with its sheet; nothing to restore


def _modal_sheet_for(window):
    """Return a sheet covering *window*'s contents, or None when it can't."""
    try:
        return _ModalSheet(window)
    except Exception:
        return None  # no content widget, destroyed, or mock: leave untouched


def _modal_dim_toplevels():
    """Return the process's toplevel windows, or [] when they can't be listed.

    Headless and mock-GTK contexts expose no enumerable toplevel set; dimming
    degrades to a passthrough there instead of failing the dialog.
    """
    try:
        return list(Gtk.Window.list_toplevels())
    except Exception:
        return []


def _dim_window(window):
    if window in _dim_sheets:
        return  # dimmed by an outer modal already; keep that sheet
    sheet = _modal_sheet_for(window)
    if sheet is not None:
        _dim_sheets[window] = sheet


def _undim_window(window):
    sheet = _dim_sheets.pop(window, None)
    if sheet is not None:
        try:
            sheet.close()
        except Exception:
            return  # sheet already gone with its window


def _push_modal_dim(dialog):
    """Dim every toplevel window except *dialog* (the incoming modal)."""
    for window in _modal_dim_toplevels():
        if window is not dialog:
            _dim_window(window)
    _modal_dim_stack.append(dialog)


def _pop_modal_dim(dialog):
    """Restore what *dialog*'s display dimmed; outer modals stay dimmed."""
    if dialog not in _modal_dim_stack:
        return
    _modal_dim_stack.remove(dialog)
    if _modal_dim_stack:
        # An outer modal is still open: only its own window returns to full
        # strength; the windows it dimmed stay dimmed until it closes too.
        _undim_window(_modal_dim_stack[-1])
    else:
        for window in list(_dim_sheets):
            _undim_window(window)


@contextmanager
def dimmed_modal(dialog):
    """Dim every other toplevel window while *dialog* is on screen.

    For modal windows displayed with show() instead of run(); run_dialog
    wraps this for the normal blocking display path.
    """
    _push_modal_dim(dialog)
    try:
        yield dialog
    finally:
        _pop_modal_dim(dialog)


def run_dialog(dialog):
    """Run a modal Gtk.Dialog with every other toplevel window dimmed.

    A translucent black sheet covers each window's contents for as long as
    the dialog blocks their input; every sheet is removed when the dialog
    closes. Returns the dialog's response unchanged.
    """
    with dimmed_modal(dialog):
        return dialog.run()


# ---------------------------------------------------------------------------
# Dialog builders
# ---------------------------------------------------------------------------


def create_dialog(title, parent, buttons, default_response=None, size=None):
    """Create a standard Gtk.Dialog with margins and spacing."""
    dialog = Gtk.Dialog(title=title, transient_for=parent, modal=True, destroy_with_parent=True)
    for btn_text, response in buttons:
        dialog.add_button(btn_text, response)
    if default_response is not None:
        dialog.set_default_response(default_response)
    if size:
        dialog.set_default_size(*size)
    content = dialog.get_content_area()
    content.set_spacing(10)
    content.set_margin_start(10)
    content.set_margin_end(10)
    content.set_margin_top(10)
    content.set_margin_bottom(10)
    return dialog


def _cap_dialog_size(size, parent):
    """Return *size* capped to 90 % of the parent monitor workarea."""
    if not size:
        return None
    try:
        if parent is None or not parent.get_window():
            return size
        screen = parent.get_screen()
        monitor = screen.get_monitor_at_window(parent.get_window())
        workarea = screen.get_monitor_workarea(monitor)
        max_width = max(int(workarea.width * 0.9), 400)
        max_height = max(int(workarea.height * 0.9), 300)
        return (min(size[0], max_width), min(size[1], max_height))
    except Exception:
        return size


def create_scrolled_dialog(title, parent, buttons, default_response=None, size=None):
    """Create a resizable Gtk.Dialog whose content area scrolls.

    Returns a ``(dialog, content_box)`` tuple. Widgets should be packed into
    *content_box*; the action-area buttons remain fixed at the bottom. The
    default size is capped to the available monitor workarea so the dialog
    never opens off-screen.
    """
    dialog = Gtk.Dialog(title=title, transient_for=parent, modal=True, destroy_with_parent=True)
    for btn_text, response in buttons:
        dialog.add_button(btn_text, response)
    if default_response is not None:
        dialog.set_default_response(default_response)
    dialog.set_resizable(True)

    capped_size = _cap_dialog_size(size, parent)
    if capped_size:
        dialog.set_default_size(*capped_size)

    content = dialog.get_content_area()
    content.set_spacing(10)
    content.set_margin_start(10)
    content.set_margin_end(10)
    content.set_margin_top(10)
    content.set_margin_bottom(10)

    scrolled = Gtk.ScrolledWindow()
    scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scrolled.set_hexpand(True)
    scrolled.set_vexpand(True)
    content.pack_start(scrolled, True, True, 0)

    inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    inner.set_margin_start(10)
    inner.set_margin_end(10)
    inner.set_margin_top(10)
    inner.set_margin_bottom(10)
    scrolled.add(inner)

    # NATURAL vscroll policy: the section tables' capped windows have tiny
    # minimums, and the default MINIMUM policy would let a short dialog
    # crush them toward those floors instead of scrolling (dashboard-page
    # idiom) — with NATURAL the content keeps its natural height and the
    # dialog window carries the overflow.
    viewport = scrolled.get_child()
    if viewport is not None and hasattr(viewport, "set_vscroll_policy"):
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)

    return dialog, inner


def add_scrolled_text_view(
    parent, text, monospace=True, wrap_mode=Gtk.WrapMode.NONE, min_height=None
):
    """Add a non-editable scrolled TextView to a container."""
    buf = Gtk.TextBuffer()
    buf.set_text(text)
    tv = Gtk.TextView(buffer=buf)
    tv.set_editable(False)
    tv.set_cursor_visible(False)
    if monospace:
        tv.set_monospace(True)
    tv.set_wrap_mode(wrap_mode)
    sw = Gtk.ScrolledWindow()
    sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    if min_height is not None:
        sw.set_min_content_height(min_height)
    sw.add(tv)
    parent.add(sw)
    return sw


# ---------------------------------------------------------------------------
# ZFS path / process helpers
# ---------------------------------------------------------------------------


def get_snapshot_mountpoint(dataset, snap_name, repo=None):
    """Return the on-disk path where a ZFS snapshot is accessible."""
    repo = repo or get_default_repository()
    mountpoint = repo.get_property(dataset, "mountpoint")
    return f"{mountpoint}/.zfs/snapshot/{snap_name}"


_BUSY_PROBE_TIMEOUT_S = 30


def get_busy_processes(path):
    """Return a list of (pid, name) tuples for processes using *path*."""
    pids = set()
    try:
        result = subprocess.run(
            ["fuser", "-m", path],
            capture_output=True,
            text=True,
            errors="replace",
            check=True,
            timeout=_BUSY_PROBE_TIMEOUT_S,
        )
        for line in result.stdout.strip().splitlines():
            if ":" in line:
                pids.update(line.split(":", 1)[1].strip().split())
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass

    if not pids:
        try:
            result = subprocess.run(
                ["lsof", "-t", "+D", path],
                capture_output=True,
                text=True,
                errors="replace",
                check=True,
                timeout=_BUSY_PROBE_TIMEOUT_S,
            )
            pids.update(result.stdout.strip().split())
        except (
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            FileNotFoundError,
            OSError,
        ):
            pass

    processes = []
    for pid in pids:
        try:
            ps = subprocess.run(
                ["ps", "-p", pid, "-o", "comm="],
                capture_output=True,
                text=True,
                errors="replace",
                check=True,
                timeout=_BUSY_PROBE_TIMEOUT_S,
            )
            name = ps.stdout.strip()
            if name:
                processes.append((pid, name))
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
            continue
    return processes


@dataclass
class BusyReason:
    """One reason a ZFS dataset or snapshot cannot be destroyed or exported."""

    category: str
    dataset: str
    detail: str
    resolvable: bool = False
    action: str = ""
    data: dict | None = None


@dataclass
class ExportScanCache:
    """Pool-scoped snapshot of ZFS, LIO, transfer, and VM state for export scans.

    Built once per pool by :func:`build_export_scan_cache` so checking every
    dataset in a pool avoids O(N) subprocesses (per-zvol ``targetcli`` calls,
    per-dataset ``zfs get`` calls, and per-dataset ``pgrep`` calls).
    """

    datasets: list[str]
    props_by_dataset: dict[str, dict[str, str]]
    backstores_by_dev: dict[str, str]
    transfer_cmds: list[str]
    qm_available: bool
    zfspool_map: dict[str, str]
    lun_map: dict[str, str] | None = None
    vm_running: dict[str, bool] = field(default_factory=dict)
    vm_configs: dict[str, str | None] = field(default_factory=dict)


def _parse_lio_backstores(raw: str) -> dict[str, str]:
    """Map backing device paths to block backstore names from ``targetcli`` output.

    Matches leaf lines such as
    ``o- vm-101-disk-0 .... [/dev/zvol/tank/proxmox/vm-101-disk-0 (...)]``
    so callers match zvols by their full ``/dev/zvol/<dataset>`` device path
    rather than by basename — backup zvols on another pool never match live
    production iSCSI backstores.
    """
    by_dev: dict[str, str] = {}
    for line in (raw or "").splitlines():
        if "o- " not in line or " [/dev/" not in line:
            continue
        after_node = line.split("o- ", 1)[1].strip()
        if not after_node:
            continue
        bsname = after_node.split()[0]
        dev_part = line.split(" [/dev/", 1)[1]
        dev_token = dev_part.split()[0].rstrip("]")
        dev_path = f"/dev/{dev_token}"
        if bsname and dev_path.startswith("/dev/"):
            by_dev[dev_path] = bsname
    return by_dev


def _collect_lio_backstores() -> dict[str, str]:
    """Return ``{dev_path: bsname}`` for every active LIO block backstore."""
    try:
        result = subprocess.run(
            ["targetcli", "/backstores/block", "ls"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=_BUSY_PROBE_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return {}
    if result.returncode != 0:
        return {}
    return _parse_lio_backstores(getattr(result, "stdout", "") or "")


def _extract_lun_entry(line: str) -> tuple[str, str] | None:
    """Return ``(bsname, lun_num)`` from one ``targetcli`` LUN listing line, or None."""
    if "mapped_lun" in line or "block/" not in line or "lun" not in line:
        return None
    # Regex: \blun(\d+)\b.*block/([^\s\])]+)
    # Matches a targetcli TPG LUN line (e.g. "o- lun3 .... [block/vm-105-disk-0 (/dev/zvol/...)]").
    # Group 1 captures the numeric LUN index; group 2 captures the backstore name
    # immediately after "block/" up to the first whitespace or closing bracket/paren.
    match = re.search(r"\blun(\d+)\b.*block/([^\s\])]+)", line)
    if not match:
        return None
    return match.group(2), match.group(1)


def _collect_lio_lun_map() -> dict[str, str]:
    """Return ``{bsname: '<iqn> (LUN <n>)'}`` for every mapped LIO iSCSI LUN.

    Parses the full tree printed by ``targetcli /iscsi ls`` directly when LUN
    lines are present; falls back to per-target ``/iscsi/<iqn>/tpg1/luns ls``
    when the ``/iscsi ls`` output only lists target IQNs.
    """
    try:
        iscsi_out = subprocess.run(
            ["targetcli", "/iscsi", "ls"],
            capture_output=True,
            text=True,
            errors="replace",
            check=True,
            timeout=_BUSY_PROBE_TIMEOUT_S,
        ).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return {}

    lun_map: dict[str, str] = {}
    targets: list[str] = []
    has_tpg_markers = "[TPGs:" in iscsi_out
    current_target = ""
    for line in iscsi_out.splitlines():
        # Regex: iqn\.[^\s\[\]]+
        # Extracts an iSCSI Qualified Name (the "iqn." prefix plus the
        # run of non-whitespace, non-bracket characters that follows) from
        # a targetcli /iscsi ls line. \s and \[ are escaped inside the
        # character class because a targetcli tree renders each target as
        # "o- <iqn> ... [TPGs: n]" and each ACL initiator as
        # "o- <initiator-iqn> ... [Mapped LUNs: n]" — stopping at the
        # first bracket or whitespace keeps the IQN free of the tree
        # decoration. Group 0 is the whole IQN.
        iqn_match = re.search(r"iqn\.[^\s\[\]]+", line)
        if iqn_match:
            iqn = iqn_match.group(0)
            is_acl = "[Mapped LUNs:" in line or "mapped_lun" in line
            if not is_acl and (not has_tpg_markers or "[TPGs:" in line):
                current_target = iqn
                if iqn not in targets:
                    targets.append(iqn)
            continue
        if current_target:
            entry = _extract_lun_entry(line)
            if entry is not None:
                bsname, lun_num = entry
                lun_map.setdefault(bsname, f"{current_target} (LUN {lun_num})")

    if lun_map:
        return lun_map

    for iqn in targets:
        try:
            luns_out = subprocess.run(
                ["targetcli", f"/iscsi/{iqn}/tpg1/luns", "ls"],
                capture_output=True,
                text=True,
                errors="replace",
                check=True,
                timeout=_BUSY_PROBE_TIMEOUT_S,
            ).stdout
        except (
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            FileNotFoundError,
            OSError,
        ):
            continue
        for line in luns_out.splitlines():
            entry = _extract_lun_entry(line)
            if entry is not None:
                bsname, lun_num = entry
                lun_map.setdefault(bsname, f"{iqn} (LUN {lun_num})")
    return lun_map


def _load_pve_zfspool_map(storage_cfg_path: str = "/etc/pve/storage.cfg") -> dict[str, str]:
    """Map Proxmox ``zfspool`` storage IDs to their backing ZFS dataset paths."""
    if not os.path.isfile(storage_cfg_path):
        return {}
    mapping: dict[str, str] = {}
    current_id: str | None = None
    try:
        with open(storage_cfg_path, encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                if not raw_line[0].isspace():
                    if ":" in stripped:
                        kind, rest = stripped.split(":", 1)
                        current_id = rest.strip() if kind.strip() == "zfspool" else None
                    else:
                        current_id = None
                    continue
                if current_id is not None:
                    parts = stripped.split(None, 1)
                    if len(parts) == 2 and parts[0] == "pool":
                        mapping[current_id] = parts[1].strip().strip("/")
    except OSError:
        return {}
    return mapping


def _vm_config_references_dataset(
    config_text: str, target: str, zfspool_map: dict[str, str]
) -> bool:
    """Return True if ``qm config`` output references *target* as a VM disk."""
    bsname = target.split("/")[-1]
    parent_ds = target.rsplit("/", 1)[0] if "/" in target else ""
    pool_name = target.split("/", 1)[0]

    for line in config_text.splitlines():
        if ": " not in line:
            continue
        key, value = line.split(": ", 1)
        if not key or not key[0].islower() or ":" not in value:
            continue
        storage_id, rest = value.split(":", 1)
        storage_id = storage_id.strip()
        volname = rest.split(",", 1)[0].strip()
        if volname != bsname:
            continue
        if storage_id in zfspool_map:
            if f"{zfspool_map[storage_id]}/{bsname}" == target:
                return True
        elif not zfspool_map and storage_id in (pool_name, parent_ds):
            return True
    return False


def _vm_uses_dataset(
    vmid: str, target: str, is_iscsi_backed: bool, scan_cache: ExportScanCache | None = None
) -> bool:
    """Confirm that VM *vmid* actually references *target*, not a backup copy.

    When ``qm config`` cannot be read (non-Proxmox/test environment or transient
    error), returns True conservatively so a real holder is never missed.
    """
    if is_iscsi_backed:
        return True
    if scan_cache is not None and vmid in scan_cache.vm_configs:
        config_text = scan_cache.vm_configs[vmid]
    else:
        config_text = None
        try:
            result = subprocess.run(
                ["qm", "config", vmid],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
                timeout=_BUSY_PROBE_TIMEOUT_S,
            )
            if result.returncode == 0 and result.stdout.strip():
                config_text = result.stdout
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            config_text = None
        if scan_cache is not None:
            scan_cache.vm_configs[vmid] = config_text

    if not config_text:
        return True
    zfspool_map = scan_cache.zfspool_map if scan_cache is not None else _load_pve_zfspool_map()
    return _vm_config_references_dataset(config_text, target, zfspool_map)


def _collect_active_zfs_transfers() -> list[str]:
    """Return command lines of active ``zfs send`` or ``zfs receive`` processes."""
    try:
        result = subprocess.run(
            ["ps", "-eo", "args="],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=_BUSY_PROBE_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return []
    if result.returncode != 0:
        return []
    cmds: list[str] = []
    for line in (getattr(result, "stdout", "") or "").splitlines():
        tokens = line.split()
        if not tokens:
            continue
        has_zfs = any(os.path.basename(tok) == "zfs" for tok in tokens[:3])
        if has_zfs and any(tok in ("send", "receive", "recv") for tok in tokens):
            cmds.append(line)
    return cmds


def _dataset_active_transfers(target: str, transfer_cmds: list[str]) -> tuple[bool, bool]:
    """Return ``(has_send, has_receive)`` for *target* from active command lines."""
    has_send = False
    has_recv = False
    for cmdline in transfer_cmds:
        tokens = [tok.strip("\"'") for tok in cmdline.split()]
        mentions_target = any(
            tok == target or tok.startswith((f"{target}@", f"{target}/")) for tok in tokens
        )
        if not mentions_target:
            continue
        if "send" in tokens:
            has_send = True
        if "receive" in tokens or "recv" in tokens:
            has_recv = True
    return has_send, has_recv


def build_export_scan_cache(repo, pool: str) -> ExportScanCache:
    """Collect pool-wide ZFS, LIO, transfer, and VM facts once for an export scan.

    Raises ``subprocess.CalledProcessError`` or ``FileNotFoundError`` if the
    pool cannot be listed (for example, when the pool is no longer imported).
    """
    props_by_dataset: dict[str, dict[str, str]] = {}
    datasets: list[str] = []

    batched = None
    if callable(getattr(repo, "list_export_dataset_props", None)):
        candidate = repo.list_export_dataset_props(pool)
        if isinstance(candidate, list):
            batched = candidate

    if batched is not None:
        for row in batched:
            name = row["name"]
            datasets.append(name)
            props_by_dataset[name] = row
        has_volumes = any(row.get("ds_type") == "volume" for row in batched)
    else:
        rows = repo.list_datasets(pool=pool)
        datasets = [r.name for r in rows]
        has_volumes = any(getattr(r, "ds_type", None) != "filesystem" for r in rows)

    backstores_by_dev = _collect_lio_backstores() if has_volumes else {}
    transfer_cmds = _collect_active_zfs_transfers()
    qm_available = shutil.which("qm") is not None
    zfspool_map = _load_pve_zfspool_map() if qm_available else {}

    return ExportScanCache(
        datasets=datasets,
        props_by_dataset=props_by_dataset,
        backstores_by_dev=backstores_by_dev,
        transfer_cmds=transfer_cmds,
        qm_available=qm_available,
        zfspool_map=zfspool_map,
    )


def collect_dataset_busy_reasons(target, repo=None, *, for_export=False, scan_cache=None):
    """Return structured reasons why *target* cannot be destroyed or exported.

    This is the non-logging counterpart to ``diagnose_dataset_busy``. Callers
    that need to act on the reasons (for example, pool export recovery) can
    iterate the returned list; callers that only need human-readable output
    should call ``diagnose_dataset_busy`` instead.

    When *for_export* is True, destroy-only conditions (intra-pool clones,
    snapshot holds, dormant ``receive_resume_token`` properties) are skipped.
    When *scan_cache* (from :func:`build_export_scan_cache`) is provided,
    pool-wide queries are reused instead of spawning subprocesses per dataset.
    """
    repo = repo or get_default_repository()
    reasons = []
    is_snapshot = "@" in target
    cached_props = scan_cache.props_by_dataset.get(target) if scan_cache is not None else None
    ds_type = cached_props.get("ds_type", "") if cached_props is not None else ""
    if not is_snapshot and not ds_type:
        try:
            ds_type = repo.get_property(target, "type")
        except (subprocess.CalledProcessError, FileNotFoundError):
            ds_type = ""

    # Regex: vm-(\d+)-disk-\d+
    # Used with re.fullmatch, so it must match the ENTIRE base name, not a
    # substring. Purpose: recognize a Proxmox-style zvol base name
    # ("vm-<vmid>-disk-<disknum>", e.g. "vm-207-disk-2") so the owning VM
    # can be checked for a running state. Group 1 captures the VM ID
    # (e.g. "207"). A match means "this zvol follows the Proxmox naming
    # convention and might belong to a VM"; non-conforming base names skip
    # the VM-running check entirely (the iSCSI check is keyed on the device
    # path and no longer depends on this pattern).
    bsname = target.split("/")[-1]
    vmid_match = re.fullmatch(r"vm-(\d+)-disk-\d+", bsname)

    # 1. Clone dependents (blocks destroy, never pool export)
    if not for_export:
        if is_snapshot:
            try:
                clones = repo.get_property(target, "clones")
                if clones and clones != "-":
                    reasons.append(
                        BusyReason(
                            category="clone",
                            dataset=target,
                            detail=f"Snapshot has clone dependents: {clones}",
                            action=("Use 'sever-vm-clone' to sever the dependencies first."),
                        )
                    )
            except (subprocess.CalledProcessError, FileNotFoundError):
                pass
        else:
            try:
                clone_snaps = repo.get_recursive_snapshot_clones(target)
                if clone_snaps:
                    reasons.append(
                        BusyReason(
                            category="clone",
                            dataset=target,
                            detail=f"One or more snapshots of {target} have clone dependents.",
                            action=("Use 'sever-vm-clone' to sever the dependencies first."),
                        )
                    )
            except (subprocess.CalledProcessError, FileNotFoundError):
                pass

    # 2. ZFS holds (snapshots only; blocks destroy, never pool export)
    if not for_export and is_snapshot:
        try:
            holds = repo.list_holds(target)
            if holds:
                tags = sorted({hold.tag for hold in holds})
                reasons.append(
                    BusyReason(
                        category="hold",
                        dataset=target,
                        detail=f"Snapshot has holds: {' '.join(tags)}",
                        action="Use 'releaseholds' option or 'zfs release <tag> <snap>'.",
                    )
                )
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass

    # 3. Mounted / open files
    try:
        if cached_props is not None:
            mounted = cached_props.get("mounted", "no")
            mountpoint = cached_props.get("mountpoint", "-")
        else:
            mounted = repo.get_property(target, "mounted")
            mountpoint = repo.get_property(target, "mountpoint") if mounted == "yes" else "-"
        if mounted == "yes":
            procs = (
                get_busy_processes(mountpoint)
                if mountpoint not in ("", "-", "none", "legacy")
                else []
            )
            reasons.append(
                BusyReason(
                    category="mounted",
                    dataset=target,
                    detail=f"Dataset is mounted at {mountpoint}.",
                    resolvable=True,
                    action=(
                        "No open processes detected (try unmounting first)." if not procs else ""
                    ),
                    data={"mountpoint": mountpoint, "busy": bool(procs)},
                )
            )
            if procs:
                names = " ".join({name for _pid, name in procs})
                reasons.append(
                    BusyReason(
                        category="busy_processes",
                        dataset=target,
                        detail=f"Open processes: {names}",
                        resolvable=True,
                        action="Stop the processes or unmount before destroying.",
                        data={
                            "mountpoint": mountpoint,
                            "pids": [pid for pid, _ in procs],
                            "names": names,
                        },
                    )
                )
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass

    # 4. Active send / receive (dormant resume tokens block destroy, not export)
    if not for_export:
        try:
            token = repo.get_property(target, "receive_resume_token")
            if token and token != "-":
                reasons.append(
                    BusyReason(
                        category="receive_token",
                        dataset=target,
                        detail=(
                            "Dataset has an active or interrupted receive (resume token present)."
                        ),
                        action=("Abort with 'zfs receive -A <dataset>' or allow it to complete."),
                    )
                )
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass

    if scan_cache is not None:
        has_send, has_recv = _dataset_active_transfers(target, scan_cache.transfer_cmds)
    else:
        has_send = False
        has_recv = False
        try:
            result = subprocess.run(
                ["pgrep", "-f", f"zfs send.*{target}"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
                timeout=_BUSY_PROBE_TIMEOUT_S,
            )
            has_send = result.returncode == 0 and bool(result.stdout.strip())
        except (
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            FileNotFoundError,
            OSError,
        ):
            pass
        try:
            result = subprocess.run(
                ["pgrep", "-f", f"zfs (receive|recv).*{target}"],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
                timeout=_BUSY_PROBE_TIMEOUT_S,
            )
            has_recv = result.returncode == 0 and bool(result.stdout.strip())
        except (
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            FileNotFoundError,
            OSError,
        ):
            pass

    if has_send:
        reasons.append(
            BusyReason(
                category="send",
                dataset=target,
                detail="An active 'zfs send' involving this dataset is running.",
                action="Wait for it to complete before proceeding.",
            )
        )
    if has_recv:
        reasons.append(
            BusyReason(
                category="receive",
                dataset=target,
                detail="An active 'zfs receive' involving this dataset is running.",
                action="Wait for it to complete before proceeding.",
            )
        )

    # 5. iSCSI LUN exposure (zvols only — matched by backing device path, never basename)
    is_iscsi_backed = False
    if not is_snapshot and ds_type != "filesystem":
        backstores = (
            scan_cache.backstores_by_dev if scan_cache is not None else _collect_lio_backstores()
        )
        matched_bsname = backstores.get(zvol_device_path(target))
        if matched_bsname:
            is_iscsi_backed = True
            if scan_cache is not None:
                if scan_cache.lun_map is None:
                    scan_cache.lun_map = _collect_lio_lun_map()
                lun_info = scan_cache.lun_map.get(matched_bsname, "")
            else:
                lun_info = _collect_lio_lun_map().get(matched_bsname, "")

            if lun_info:
                detail = f"Zvol is exposed as an iSCSI LUN on {lun_info}."
            else:
                detail = f"Zvol has an iSCSI backstore ({matched_bsname}) but no LUN mapping."
            reasons.append(
                BusyReason(
                    category="iscsi",
                    dataset=target,
                    detail=detail,
                    resolvable=True,
                    action="Use 'remove-vm-disk' or targetcli to tear down iSCSI first.",
                    data={"bsname": matched_bsname, "lun_info": lun_info},
                )
            )

    # 6. Running VM using the zvol (verified against qm config when readable)
    if not is_snapshot and ds_type != "filesystem" and vmid_match:
        vmid = vmid_match.group(1)
        if scan_cache is None or scan_cache.qm_available:
            if scan_cache is not None and vmid in scan_cache.vm_running:
                vm_is_running = scan_cache.vm_running[vmid]
            else:
                vm_is_running = False
                try:
                    result = subprocess.run(
                        ["qm", "status", vmid],
                        capture_output=True,
                        text=True,
                        errors="replace",
                        check=True,
                        timeout=_BUSY_PROBE_TIMEOUT_S,
                    )
                    vm_is_running = "running" in result.stdout
                except (
                    subprocess.CalledProcessError,
                    subprocess.TimeoutExpired,
                    FileNotFoundError,
                    OSError,
                ):
                    vm_is_running = False
                if scan_cache is not None:
                    scan_cache.vm_running[vmid] = vm_is_running

            if vm_is_running and _vm_uses_dataset(vmid, target, is_iscsi_backed, scan_cache):
                reasons.append(
                    BusyReason(
                        category="vm",
                        dataset=target,
                        detail=f"VM {vmid} is RUNNING and may be using {target}.",
                        resolvable=True,
                        action="Stop the VM before destroying this zvol.",
                        data={"vmid": vmid},
                    )
                )

    # 7. NFS / SMB shares
    if not is_snapshot and ds_type != "volume":
        for prop, label in [("sharenfs", "NFS"), ("sharesmb", "SMB")]:
            if cached_props is not None:
                value = cached_props.get(prop, "-")
            else:
                try:
                    value = subprocess.run(
                        ["zfs", "get", "-H", "-o", "value", prop, target],
                        capture_output=True,
                        text=True,
                        errors="replace",
                        check=True,
                        timeout=_BUSY_PROBE_TIMEOUT_S,
                    ).stdout.strip()
                except (
                    subprocess.CalledProcessError,
                    subprocess.TimeoutExpired,
                    FileNotFoundError,
                    OSError,
                ):
                    value = "-"
            if value and value != "off" and value != "-":
                reasons.append(
                    BusyReason(
                        category=label.lower(),
                        dataset=target,
                        detail=f"Dataset is shared via {label} ({value}).",
                        resolvable=True,
                        action=(f"Unshare with 'zfs set {prop}=off {target}' before destroying."),
                        data={"prop": prop, "value": value},
                    )
                )

    return reasons


def diagnose_dataset_busy(target, stderr_text="", repo=None):
    """Diagnose why a ZFS dataset or snapshot cannot be destroyed.

    Logs specific causes via log_msg so the user knows what to fix.
    """
    if stderr_text:
        log_msg(f"WARN: ZFS reported: {stderr_text.strip()}")
    log_msg(f"WARN: Diagnosing why {target} cannot be destroyed...")

    reasons = collect_dataset_busy_reasons(target, repo=repo)
    for reason in reasons:
        log_msg(f"WARN:   → {reason.detail}")
        if reason.action:
            log_msg(f"WARN:     {reason.action}")

    if not reasons:
        log_msg("WARN:   → No specific cause identified. Common remaining reasons:")
        log_msg("WARN:       • The dataset is referenced by a child snapshot that is busy.")
        log_msg("WARN:       • A process has the dataset open through a different path.")
        log_msg("WARN:       • The pool is undergoing a scrub or resilver.")
        log_msg("WARN:     Try: fuser -m <mountpoint>  or  lsof +D <mountpoint>")


# ---------------------------------------------------------------------------
# Editable list view (toggle + two text columns + buttons)
# ---------------------------------------------------------------------------


class EditableListView:
    """Reusable ListStore(bool, str, ...) with Add/Remove/Move buttons."""

    # Tooltip on the Active toggle column's header, shared by every table.
    ACTIVE_HEADER_TOOLTIP = "Include this row when the operation runs"

    def __init__(self, on_changed=None, columns=None, column_names=None, header_tooltips=None):
        self.on_changed = on_changed
        self.columns = columns or [(1, "Source", 120), (2, "Destination", 120)]
        self.column_names = column_names or self._default_column_names()
        if len(self.column_names) != len(self.columns):
            raise ValueError(
                f"column_names length ({len(self.column_names)}) must match "
                f"columns length ({len(self.columns)})"
            )
        self.header_tooltips = header_tooltips
        if header_tooltips is not None and len(header_tooltips) != len(self.columns):
            raise ValueError(
                f"header_tooltips length ({len(header_tooltips)}) must match "
                f"columns length ({len(self.columns)})"
            )
        types = [bool] + [str] * len(self.columns)
        self.store = Gtk.ListStore(*types)
        self.view = Gtk.TreeView(model=self.store)
        self.view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
        enable_ctrl_click_deselect(self.view)

        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", self._on_toggle)
        col0 = Gtk.TreeViewColumn("Active", toggle, active=0)
        configure_treeview_column(col0, width=ACTIVE_COLUMN_WIDTH, min_width=ACTIVE_COLUMN_WIDTH)
        set_column_header_tooltip(col0, "Active", self.ACTIVE_HEADER_TOOLTIP)
        self.view.append_column(col0)

        for (idx, title, width), tooltip in zip(
            self.columns, header_tooltips or [None] * len(self.columns)
        ):
            r = Gtk.CellRendererText()
            r.set_property("editable", True)
            r.set_property("ellipsize", Pango.EllipsizeMode.END)
            r.connect("edited", self._on_edited, idx)
            r.connect("editing-started", self._on_editing_started, idx)
            col = Gtk.TreeViewColumn(title, r, text=idx)
            configure_treeview_column(col, width=width)
            if tooltip:
                set_column_header_tooltip(col, title, tooltip)
            self.view.append_column(col)

        # Cells ellipsize; the shared handler shows the full text on hover.
        # The Active toggle (store column 0) precedes the text columns, and
        # its bool value falls through the handler's str check.
        attach_cell_tooltips(self.view, self.store)

        self.view.connect("row-activated", on_row_activated, self.columns[0][0])
        self.view.set_reorderable(True)

        scroll = capped_treeview_scroll(self.view)
        setup_row_scroll(scroll, self.view)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        for label, cb, tip in (
            ("Add", self._on_add, "Append a new empty row"),
            ("Remove", self._on_remove, "Delete the selected row"),
        ):
            btn = Gtk.Button(label=label)
            btn.set_tooltip_text(tip)
            btn.connect("clicked", cb)
            btn_box.pack_start(btn, False, False, 0)

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.widget.pack_start(scroll, True, True, 0)
        self.widget.pack_start(btn_box, False, False, 0)

        self.store.connect("row-changed", self._notify)
        self.store.connect("row-inserted", self._notify)
        self.store.connect("row-deleted", self._notify)

    def _default_column_names(self):
        """Return sensible dict keys when column_names is omitted."""
        if len(self.columns) == 2:
            return ["source", "dest"]
        if len(self.columns) == 3:
            return ["source", "dest", "excludes"]
        return [f"col{i + 1}" for i in range(len(self.columns))]

    def set_on_changed(self, on_changed):
        self.on_changed = on_changed

    def _notify(self, *args):
        if self.on_changed:
            self.on_changed()

    def _on_toggle(self, renderer, path):
        tree_iter = self.store.get_iter_from_string(path)
        self.store.set_value(tree_iter, 0, not self.store.get_value(tree_iter, 0))

    def _on_edited(self, renderer, path, new_text, col_idx):
        tree_iter = self.store.get_iter_from_string(path)
        self.store.set_value(tree_iter, col_idx, new_text)

    def _on_editing_started(self, renderer, editable, path, col_idx):
        editable.connect(
            "key-press-event",
            handle_editing_key_press,
            self.view,
            path,
            col_idx,
            [c[0] for c in self.columns],
        )

    def _on_add(self, button):
        tree_iter = self.store.append([True] + [""] * len(self.columns))
        path = self.store.get_path(tree_iter)
        GLib.idle_add(self.view.set_cursor, path, self.view.get_column(1), True)

    def _on_remove(self, button):
        sel = self.view.get_selection()
        model, tree_iter = sel.get_selected()
        if tree_iter:
            model.remove(tree_iter)

    def get_store(self):
        return self.store

    def get_view(self):
        return self.view

    def get_widget(self):
        return self.widget

    def set_data(self, rows):
        """rows: iterable of tuples (active, col1, col2, ...)."""
        self.store.clear()
        for row in rows:
            self.store.append(list(row))

    def get_data(self):
        """Return list of dicts keyed by column_names."""
        result = []
        for row in self.store:
            entry = {"active": row[0]}
            for name, (idx, _, _) in zip(self.column_names, self.columns):
                entry[name] = row[idx]
            result.append(entry)
        return result


# ---------------------------------------------------------------------------
# Variable row builder (label + entry/combo + help icon)
# ---------------------------------------------------------------------------


def add_var_row(
    grid,
    row,
    key,
    variables,
    widgets_dict,
    yn_vars=None,
    topic_map=None,
    tooltip=None,
    block_scroll=False,
):
    """Add a label + widget row to a grid for the given variable key.

    If key is in yn_vars, a Y/N ComboBoxText is created.
    Otherwise a Gtk.Entry is created.
    The widget is stored in widgets_dict[key].
    When *tooltip* is given it is set on both the label and the widget.

    When *block_scroll* is True, the widget's default scroll-event handling is
    suppressed so the mouse wheel cannot change ComboBox/SpinButton values; the
    event is allowed to propagate to the parent ScrolledWindow so the page still
    scrolls.
    """
    lbl = Gtk.Label(label=key)
    lbl.set_halign(Gtk.Align.END)
    if tooltip:
        lbl.set_tooltip_text(tooltip)
    grid.attach(lbl, 0, row, 1, 1)

    yn_vars = yn_vars or set()
    if key in yn_vars:
        widget = Gtk.ComboBoxText()
        widget.append_text("Y")
        widget.append_text("N")
        widget.set_active(0 if variables.get(key, "N") == "Y" else 1)
    else:
        widget = Gtk.Entry()
        widget.set_text(variables.get(key, ""))
        widget.set_hexpand(True)
        widget.set_width_chars(1)

    if block_scroll:

        def _on_scroll_event(w, _event):
            w.stop_emission_by_name("scroll-event")
            return False

        widget.connect("scroll-event", _on_scroll_event)

    if tooltip:
        widget.set_tooltip_text(tooltip)

    grid.attach(widget, 1, row, 1, 1)
    widgets_dict[key] = widget


# ---------------------------------------------------------------------------
# TreeView search navigation
# ---------------------------------------------------------------------------


def on_row_activated(treeview, path, column, edit_col_idx):
    """When a row is clicked/activated, start editing the specified column."""
    col = treeview.get_column(edit_col_idx)
    treeview.set_cursor(path, col, True)


def on_toggle(renderer, path, store):
    """Toggle a boolean value in a ListStore."""
    tree_iter = store.get_iter_from_string(path)
    store.set_value(tree_iter, 0, not store.get_value(tree_iter, 0))


def on_cell_edited(renderer, path, new_text, store, col_idx):
    """Update a cell value in a ListStore."""
    tree_iter = store.get_iter_from_string(path)
    store.set_value(tree_iter, col_idx, new_text)


def handle_editing_key_press(widget, event, treeview, path_str, col_idx, editable_cols):
    """Handle Tab/Shift+Tab across editable columns in a TreeView."""
    if event.keyval == Gdk.KEY_Tab:
        widget.editing_done()
        widget.remove_widget()
        model = treeview.get_model()
        path = Gtk.TreePath.new_from_string(path_str)
        cur = editable_cols.index(col_idx)
        if cur < len(editable_cols) - 1:
            next_col = editable_cols[cur + 1]
            GLib.idle_add(treeview.set_cursor, path, treeview.get_column(next_col), True)
        else:
            nxt = model.iter_next(model.get_iter(path))
            if nxt:
                nxt_path = model.get_path(nxt)
                GLib.idle_add(
                    treeview.set_cursor, nxt_path, treeview.get_column(editable_cols[0]), True
                )
        return True
    elif event.keyval == Gdk.KEY_ISO_Left_Tab:
        widget.editing_done()
        widget.remove_widget()
        model = treeview.get_model()
        path = Gtk.TreePath.new_from_string(path_str)
        cur = editable_cols.index(col_idx)
        if cur > 0:
            prev_col = editable_cols[cur - 1]
            GLib.idle_add(treeview.set_cursor, path, treeview.get_column(prev_col), True)
        else:
            row_idx = path[0]
            if row_idx > 0:
                prev_path = Gtk.TreePath.new_from_indices([row_idx - 1])
                GLib.idle_add(
                    treeview.set_cursor, prev_path, treeview.get_column(editable_cols[-1]), True
                )
        return True
    return False


class TreeSearch:
    """Debounced search with prev/next navigation for a Gtk.TreeView."""

    def __init__(
        self,
        treeview,
        entry,
        results_label,
        prev_btn,
        next_btn,
        placeholder_names=None,
        full_name_func=None,
    ):
        self.view = treeview
        self.entry = entry
        self.results_label = results_label
        self.prev_btn = prev_btn
        self.next_btn = next_btn
        self.placeholder_names = placeholder_names or {
            "(loading...)",
            "(no datasets)",
            "(empty)",
            "(no holds)",
        }
        self.full_name_func = full_name_func
        self._text = ""
        self._matches = []
        self._current_idx = -1
        self._debounce_id = None
        self._frozen = False

        self.entry.connect("changed", self._on_changed)
        self.entry.connect("activate", self._on_activate)
        self.prev_btn.connect("clicked", self._on_prev)
        self.next_btn.connect("clicked", self._on_next)

    def _on_changed(self, entry):
        if self._debounce_id is not None:
            GLib.source_remove(self._debounce_id)
        self._debounce_id = GLib.timeout_add(150, self._do_search, entry.get_text().strip())

    def _do_search(self, text):
        self._debounce_id = None
        self._text = text
        self._run_search()
        return False

    def _on_activate(self, entry):
        if self._debounce_id is not None:
            GLib.source_remove(self._debounce_id)
            self._debounce_id = None
        self._text = entry.get_text().strip()
        self._run_search()

    def _find_matches(self, store, text):
        matches = []
        lower = text.lower()

        def _walk(tree_iter):
            while tree_iter:
                name = store.get_value(tree_iter, 0)
                if name not in self.placeholder_names:
                    candidates = [name]
                    if self.full_name_func:
                        full_name = self.full_name_func(store, tree_iter)
                        if full_name and full_name != name:
                            candidates.append(full_name)
                    for candidate in candidates:
                        if lower in candidate.lower():
                            matches.append(store.get_path(tree_iter))
                            break
                child = store.iter_children(tree_iter)
                if child:
                    _walk(child)
                tree_iter = store.iter_next(tree_iter)

        _walk(store.get_iter_first())
        return matches

    def _run_search(self):
        text = self._text
        if not text:
            self._matches = []
            self._current_idx = -1
            self.view.get_selection().unselect_all()
            self._update_ui()
            return

        store = self.view.get_model()
        prev_path = None
        if self._matches and self._current_idx >= 0:
            try:
                prev_path = self._matches[self._current_idx]
            except IndexError:
                prev_path = None

        self._matches = self._find_matches(store, text)

        if not self._matches:
            self._current_idx = -1
            self.view.get_selection().unselect_all()
            self._update_ui()
            return

        if prev_path is not None and prev_path in self._matches:
            self._current_idx = self._matches.index(prev_path)
        elif self._current_idx >= 0 and self._current_idx < len(self._matches):
            pass
        else:
            self._current_idx = 0

        self._goto_match(self._current_idx)

    def _goto_match(self, idx):
        if not self._matches or idx < 0 or idx >= len(self._matches):
            return
        path = self._matches[idx]
        store = self.view.get_model()
        self.freeze()
        try:
            expand_path_to_row(self.view, store, path)
            selection = self.view.get_selection()
            selection.unselect_all()
            selection.select_path(path)
            self.view.scroll_to_cell(path, None, True, 0.5, 0.5)
            self._update_ui()
        finally:
            self.thaw()
            self._update_matches_from_store()

    def _update_matches_from_store(self):
        """Recompute matches after expanding rows without changing selection."""
        if not self._text:
            return
        store = self.view.get_model()
        current_path = None
        if 0 <= self._current_idx < len(self._matches):
            current_path = self._matches[self._current_idx]
        self._matches = self._find_matches(store, self._text)
        if current_path is not None and current_path in self._matches:
            self._current_idx = self._matches.index(current_path)
        elif self._matches:
            self._current_idx = min(self._current_idx, len(self._matches) - 1)
            self._current_idx = max(self._current_idx, 0)
        else:
            self._current_idx = -1
        self._update_ui()

    def _update_ui(self):
        count = len(self._matches)
        idx = self._current_idx
        if self._text and count > 0:
            self.results_label.set_text(f"{idx + 1} of {count}")
        elif self._text:
            self.results_label.set_text("0 of 0")
        else:
            self.results_label.set_text("")
        self.prev_btn.set_sensitive(count > 0 and idx > 0)
        self.next_btn.set_sensitive(count > 0)

    def _on_prev(self, button):
        if not self._matches or self._current_idx <= 0:
            return
        self._current_idx -= 1
        self._goto_match(self._current_idx)

    def _on_next(self, button):
        if not self._matches:
            return
        if self._current_idx < len(self._matches) - 1:
            self._current_idx += 1
        else:
            self._current_idx = 0
        self._goto_match(self._current_idx)

    def freeze(self):
        """Suppress search re-runs triggered by expand/collapse signals."""
        self._frozen = True

    def thaw(self):
        """Resume search re-runs triggered by expand/collapse signals."""
        self._frozen = False

    def handle_expand_collapse(self):
        """Call this from row-expanded/row-collapsed handlers if search is active."""
        if self._text and not self._frozen:
            self._run_search()

    def clear(self):
        if self._debounce_id is not None:
            GLib.source_remove(self._debounce_id)
            self._debounce_id = None
        self.entry.set_text("")
        self._text = ""
        self._matches = []
        self._current_idx = -1
        self.view.get_selection().unselect_all()
        self._update_ui()


def _row_origin(model, tree_iter):
    """Return a dataset row's Origin column value, or "" when it has none.

    Column 6 holds the origin snapshot on dataset/pool rows ("" when the
    dataset is not a clone) and the clone list on snapshot rows; only the
    dataset/pool value is meaningful here. Missing columns (a short row in a
    test fixture) read as no origin.
    """
    try:
        origin = model.get_value(tree_iter, 6)
    except (IndexError, ValueError, TypeError):
        return ""
    return origin or ""


def _loop_owner(model, tree_iter, name):
    """Return (volume, snapshot or None) for a loop-partition row, else None.

    The row is a child of a volume row or of one of that volume's snapshot
    rows, and is named like "loop0" or "loop0p1": "loop" + device number,
    optionally followed by "p" and a partition number. The regex matches
    exactly that shape so snapshot or dataset children of a volume are never
    misclassified.
    """
    if not re.fullmatch(r"loop\d+(p\d+)?", name):
        return None
    parent_iter = model.iter_parent(tree_iter)
    if parent_iter is None:
        return None
    parent_type = model.get_value(parent_iter, 2)
    parent_name = model.get_value(parent_iter, 0)
    if parent_type == "volume":
        return build_full_dataset_name(model, parent_iter), None
    if parent_type == "snapshot" and isinstance(parent_name, str):
        volume_iter = model.iter_parent(parent_iter)
        if volume_iter is not None and model.get_value(volume_iter, 2) == "volume":
            return build_full_dataset_name(model, volume_iter), parent_name.lstrip("@")
    return None


def get_tree_selection_items(view):
    """Get structured list of selected items from the datasets tree.

    Returns list of dicts:
      {"type": "pool",     "name": pool_name, "zfs_type": ds type,
                            "origin": origin snapshot or "", "mounted": bool}
      {"type": "dataset",  "name": full_dataset_name, "zfs_type": ds type,
                            "origin": origin snapshot or "", "mounted": bool}
      {"type": "snapshot", "name": snap_short (without @),
                            "dataset": full_dataset, "parent_type": parent
                            dataset type, "mounted": bool}
      {"type": "hold",     "tag": tag, "snapshot": snap_short,
                            "dataset": full_dataset, "mounted": bool}
      {"type": "volume-partition", "name": loop partition (e.g. loop0p1),
                            "device": /dev/loop0p1, "volume": full volume,
                            "snapshot": snap_short, only under a volume snapshot,
                            "fstype": fs type or "No filesystem",
                            "has_filesystem": bool, "mounted": bool}
    """
    selection = view.get_selection()
    model, paths = selection.get_selected_rows()
    items = []
    for path in paths:
        tree_iter = model.get_iter(path)
        name = model.get_value(tree_iter, 0)
        if name in ("(loading...)", "(no datasets)", "(empty)", "(no holds)"):
            continue
        ds_type = model.get_value(tree_iter, 2)
        mounted = model.get_value(tree_iter, 8)

        loop_owner = _loop_owner(model, tree_iter, name)
        if loop_owner is not None:
            volume, snapshot = loop_owner
            item = {
                "type": "volume-partition",
                "name": name,
                "device": f"/dev/{name}",
                "volume": volume,
                "zfs_type": ds_type,
                "fstype": ds_type,
                # A blkid signature such as swap or LVM2_member is not a filesystem.
                "has_filesystem": ds_type not in ("", "No filesystem")
                and unmountable_signature(ds_type) is None,
                "mounted": mounted,
            }
            if snapshot is not None:
                item["snapshot"] = snapshot
            items.append(item)
        elif ds_type == "hold":
            parent_iter = model.iter_parent(tree_iter)
            snap_name = model.get_value(parent_iter, 0).lstrip("@")
            ds_iter = model.iter_parent(parent_iter)
            dataset = build_full_dataset_name(model, ds_iter)
            items.append(
                {
                    "type": "hold",
                    "tag": name,
                    "snapshot": snap_name,
                    "dataset": dataset,
                    "zfs_type": ds_type,
                    "mounted": mounted,
                }
            )
        elif name.startswith("@") or ds_type == "snapshot":
            parent_iter = model.iter_parent(tree_iter)
            dataset = build_full_dataset_name(model, parent_iter)
            items.append(
                {
                    "type": "snapshot",
                    "name": name.lstrip("@"),
                    "dataset": dataset,
                    "parent_type": model.get_value(parent_iter, 2),
                    "zfs_type": ds_type,
                    "mounted": mounted,
                }
            )
        elif model.iter_parent(tree_iter) is None:
            items.append(
                {
                    "type": "pool",
                    "name": name,
                    "zfs_type": ds_type,
                    "origin": _row_origin(model, tree_iter),
                    "mounted": mounted,
                }
            )
        else:
            items.append(
                {
                    "type": "dataset",
                    "name": build_full_dataset_name(model, tree_iter),
                    "zfs_type": ds_type,
                    "origin": _row_origin(model, tree_iter),
                    "mounted": mounted,
                }
            )
    return items


def _allow_scrolled_treeview_shrink(treeview):
    """Let the ScrolledWindow containing *treeview* shrink narrower than its child.

    A TreeView with fixed-width columns requests a natural width equal to the
    sum of those columns, which normally forces the parent window to remain
    wide. Setting a small min-content-width on the surrounding ScrolledWindow
    (and a small minimum size on the TreeView itself) allows the window to
    shrink and relies on horizontal scrolling for any overflow.
    """
    treeview.set_size_request(TREEVIEW_MIN_WIDTH, -1)
    parent = treeview.get_parent()
    while parent is not None:
        # Use duck-typing so the helper works both with real GTK widgets and
        # with MagicMock-based test fixtures.
        if hasattr(parent, "set_min_content_width"):
            parent.set_min_content_width(TREEVIEW_MIN_WIDTH)
            parent.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            return
        parent = parent.get_parent()


def _ensure_treeview_scrolling(treeview):
    """Apply _allow_scrolled_treeview_shrink once *treeview* is realized."""

    def _on_realize(tv):
        _allow_scrolled_treeview_shrink(tv)

    if treeview.get_realized():
        _on_realize(treeview)
    else:
        treeview.connect("realize", _on_realize)


def reset_resizable_columns_to_min_width(window):
    """Reset every resizable TreeViewColumn in *window* to a narrow width.

    Walks the widget hierarchy recursively. For each Gtk.TreeView, every
    column with get_resizable() True is reset to its own minimum width.
    Non-resizable columns are left unchanged.

    Returns the number of columns reset.
    """
    count = 0

    def _walk(widget):
        nonlocal count
        if hasattr(widget, "get_columns") and callable(widget.get_columns):
            for col in widget.get_columns():
                if col.get_resizable():
                    min_width = max(20, col.get_min_width())
                    col.set_min_width(min_width)
                    col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                    col.set_fixed_width(min_width)
                    count += 1
        if hasattr(widget, "get_children"):
            for child in widget.get_children():
                _walk(child)
        elif hasattr(widget, "get_child"):
            child = widget.get_child()
            if child:
                _walk(child)

    _walk(window)
    return count


def confirm_and_minimize_width(window):
    """Prompt the user, then reset resizable columns and shrink *window*.

    *window* must provide the methods used by ZFSUtilitiesWindow
    (get_window, unmaximize, get_size, resize, config).
    """
    dialog = Gtk.MessageDialog(
        transient_for=window,
        modal=True,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.OK_CANCEL,
        text="Reset column widths and minimize window?",
    )
    dialog.format_secondary_text(
        "This will reset all resizable table column widths across every "
        "tab to their minimum values and shrink the main window as narrow "
        "as possible."
    )
    ok_button = dialog.get_widget_for_response(Gtk.ResponseType.OK)
    if ok_button:
        ok_button.set_label("Minimize Width")

    response = run_dialog(dialog)
    dialog.destroy()

    if response != Gtk.ResponseType.OK:
        log_msg("VERB: Minimize width cancelled")
        return

    gdk_window = window.get_window()
    if gdk_window and (gdk_window.get_state() & Gdk.WindowState.MAXIMIZED):
        window.unmaximize()

    count = reset_resizable_columns_to_min_width(window)

    # Flush any pending debounced save before clearing widths, otherwise the
    # just-cleared values could be re-written.
    if hasattr(window, "_ui_state") and window._ui_state is not None:
        window._ui_state.flush()

    # Discard saved column widths so they are not restored later
    window.config.setdefault("ui_state", {}).setdefault("treeview_columns", {})
    window.config["ui_state"]["treeview_columns"] = {}
    from backup_config import save_config

    save_config(window.config)

    _width, height = window.get_size()
    # Ask GTK to re-negotiate the new minimum size before requesting the
    # narrow width, otherwise the resize may be clamped to the old minimum.
    window.queue_resize()
    window.resize(1, height)

    log_msg(f"INFO: Reset {count} column width(s) to minimum and minimized window width")


def create_menu_bar(app):
    """Create the menu bar and attach it to app.main_box."""
    menu_bar = Gtk.MenuBar()
    app.main_box.pack_start(menu_bar, False, False, 0)

    file_menu = Gtk.Menu()
    file_item = Gtk.MenuItem(label="File")
    file_item.set_submenu(file_menu)
    menu_bar.append(file_item)

    quit_item = Gtk.MenuItem(label="Quit")
    quit_item.connect("activate", app.on_quit)
    file_menu.append(quit_item)

    view_menu = Gtk.Menu()
    view_item = Gtk.MenuItem(label="View")
    view_item.set_submenu(view_menu)
    menu_bar.append(view_item)

    minimize_width_item = Gtk.MenuItem(label="Minimize Width...")
    minimize_width_item.connect("activate", app.on_minimize_width)
    view_menu.append(minimize_width_item)

    view_sep = Gtk.SeparatorMenuItem()
    view_menu.append(view_sep)

    for font_label, state_key in (
        ("GUI Log Font", LOG_FONT_STATE_INFO),
        ("Log Viewer Font", LOG_FONT_STATE_LOGS),
    ):
        font_menu = Gtk.Menu()
        font_item = Gtk.MenuItem(label=font_label)
        font_item.set_submenu(font_menu)
        view_menu.append(font_item)
        for item_label, handler in (
            ("Larger", app.on_log_font_larger),
            ("Smaller", app.on_log_font_smaller),
            ("Default", app.on_log_font_default),
        ):
            item = Gtk.MenuItem(label=item_label)
            item.connect("activate", handler, state_key)
            font_menu.append(item)

    settings_menu = Gtk.Menu()
    settings_item = Gtk.MenuItem(label="Settings")
    settings_item.set_submenu(settings_menu)
    menu_bar.append(settings_item)

    notifications_item = Gtk.MenuItem(label="Notifications…")
    notifications_item.connect("activate", app.on_notifications)
    settings_menu.append(notifications_item)

    editor_item = Gtk.MenuItem(label="Documentation Editor...")
    editor_item.connect("activate", app.on_set_docs_editor)
    settings_menu.append(editor_item)

    settings_sep = Gtk.SeparatorMenuItem()
    settings_menu.append(settings_sep)

    backup_settings_item = Gtk.MenuItem(label="Backup Settings...")
    backup_settings_item.connect("activate", app.on_backup_settings)
    settings_menu.append(backup_settings_item)

    restore_settings_item = Gtk.MenuItem(label="Restore Settings...")
    restore_settings_item.connect("activate", app.on_restore_settings)
    settings_menu.append(restore_settings_item)

    help_menu = Gtk.Menu()
    help_item = Gtk.MenuItem(label="Help")
    help_item.set_submenu(help_menu)
    menu_bar.append(help_item)

    docs_item = Gtk.MenuItem(label="Documentation")
    docs_item.connect("activate", app.on_documentation)
    help_menu.append(docs_item)

    help_page_item = Gtk.MenuItem(label="Help with this page")
    help_page_item.connect("activate", app.on_help_with_page)
    help_menu.append(help_page_item)

    sep = Gtk.SeparatorMenuItem()
    help_menu.append(sep)

    about_item = Gtk.MenuItem(label="About")
    about_item.connect("activate", app.on_about)
    help_menu.append(about_item)


class TextViewSearch:
    """Reusable search widget group for a Gtk.TextView.

    Provides a search entry, Search / Reset / Previous / Next buttons,
    and a match counter.  Highlights all matches in yellow and the
    current match in orange.  Matches are tracked as character offsets
    (not Gtk.TextIter objects, which every buffer edit invalidates) so
    navigation keeps working while the viewed text grows, e.g. when a
    running log is tailed into the buffer.
    """

    def __init__(self, text_view):
        self.text_view = text_view
        self.matches = []
        self.current = -1

        buf = text_view.get_buffer()
        self.tag_highlight = buf.create_tag(None, background="yellow")
        self.tag_current = buf.create_tag(None, background="orange")

        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text("Search...")
        self.entry.set_hexpand(True)
        self.entry.set_width_chars(1)
        self.entry.connect("activate", lambda _e: self.search())

        search_btn = Gtk.Button()
        search_btn.set_image(Gtk.Image.new_from_icon_name("system-search", Gtk.IconSize.BUTTON))
        search_btn.set_tooltip_text("Search")
        search_btn.connect("clicked", lambda _b: self.search())

        reset_btn = Gtk.Button()
        reset_btn.set_image(Gtk.Image.new_from_icon_name("edit-clear", Gtk.IconSize.BUTTON))
        reset_btn.set_tooltip_text("Reset")
        reset_btn.connect("clicked", lambda _b: self.clear())

        prev_btn = Gtk.Button()
        prev_btn.set_image(Gtk.Image.new_from_icon_name("go-previous", Gtk.IconSize.BUTTON))
        prev_btn.set_tooltip_text("Previous match")
        prev_btn.connect("clicked", lambda _b: self.navigate(-1))

        next_btn = Gtk.Button()
        next_btn.set_image(Gtk.Image.new_from_icon_name("go-next", Gtk.IconSize.BUTTON))
        next_btn.set_tooltip_text("Next match")
        next_btn.connect("clicked", lambda _b: self.navigate(1))

        self.counter = Gtk.Label()
        self.counter.set_halign(Gtk.Align.START)
        self.counter.set_margin_end(10)

        self._box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self._box.set_margin_bottom(5)
        self._box.pack_start(self.entry, True, True, 0)
        self._box.pack_start(search_btn, False, False, 0)
        self._box.pack_start(reset_btn, False, False, 0)
        self._box.pack_start(prev_btn, False, False, 0)
        self._box.pack_start(next_btn, False, False, 0)
        self._box.pack_start(self.counter, False, False, 0)

    @property
    def widget(self):
        return self._box

    def search(self):
        """Find all occurrences of the search text and highlight them."""
        if not self.entry.get_text():
            self.clear()
            return

        self._rescan()
        if self.matches:
            self.current = 0
            self._show_current()
            self._scroll_to_current()
            self._update_counter()
        else:
            self.counter.set_text("0 matches")

    def clear(self, keep_query=False):
        """Remove all search highlights and reset match state."""
        buf = self.text_view.get_buffer()
        start = buf.get_start_iter()
        end = buf.get_end_iter()
        buf.remove_tag(self.tag_highlight, start, end)
        buf.remove_tag(self.tag_current, start, end)
        self.matches = []
        self.current = -1
        self.counter.set_text("")
        if not keep_query:
            self.entry.set_text("")

    def navigate(self, direction):
        """Move to the next or previous match."""
        if not self.matches:
            return
        old_idx = self.current
        if 0 <= old_idx < len(self.matches):
            self._hide_current()

        current = old_idx + direction
        if current < 0:
            current = len(self.matches) - 1
        elif current >= len(self.matches):
            current = 0
        self.current = current

        self._show_current()
        self._scroll_to_current()
        self._update_counter()

    def refresh(self):
        """Re-run the active query against the current buffer text.

        Keeps the current match selected (the match at or after the
        previously current offset) and updates highlights and the counter
        without scrolling, so live log appends stay searchable.
        """
        if not self.entry.get_text():
            return
        old_offset = None
        if 0 <= self.current < len(self.matches):
            old_offset = self.matches[self.current][0]

        self._rescan()

        if not self.matches:
            self.current = -1
            self.counter.set_text("0 matches")
            return
        if old_offset is not None:
            self.current = len(self.matches) - 1
            for i, (match_start, _match_end) in enumerate(self.matches):
                if match_start >= old_offset:
                    self.current = i
                    break
        else:
            self.current = 0
        self._show_current()
        self._update_counter()

    def _rescan(self):
        """Recompute match offsets and highlight tags for the current query."""
        buf = self.text_view.get_buffer()
        self.clear(keep_query=True)

        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)

        matches = []
        for m in re.finditer(re.escape(self.entry.get_text()), text, re.IGNORECASE):
            match_start = buf.get_iter_at_offset(m.start())
            match_end = buf.get_iter_at_offset(m.end())
            buf.apply_tag(self.tag_highlight, match_start, match_end)
            matches.append((m.start(), m.end()))

        self.matches = matches

    def _iters_for(self, match):
        """Resolve a stored (start, end) offset pair to fresh buffer iters.

        GTK invalidates all Gtk.TextIter objects on any buffer mutation, so
        matches are stored as character offsets and converted at use time.
        Offsets past the buffer end are clamped (e.g. after a truncation).
        """
        buf = self.text_view.get_buffer()
        char_count = buf.get_char_count()
        start = buf.get_iter_at_offset(min(match[0], char_count))
        end = buf.get_iter_at_offset(min(match[1], char_count))
        return start, end

    def _hide_current(self):
        """Remove the current-match highlight from the current match."""
        if not (0 <= self.current < len(self.matches)):
            return
        start, end = self._iters_for(self.matches[self.current])
        self.text_view.get_buffer().remove_tag(self.tag_current, start, end)

    def _show_current(self):
        """Apply the current-match highlight to the current match."""
        if not (0 <= self.current < len(self.matches)):
            return
        start, end = self._iters_for(self.matches[self.current])
        self.text_view.get_buffer().apply_tag(self.tag_current, start, end)

    def _scroll_to_current(self):
        """Scroll the viewer so the current match is visible."""
        if not (0 <= self.current < len(self.matches)):
            return
        buf = self.text_view.get_buffer()
        start_iter, _ = self._iters_for(self.matches[self.current])
        mark = buf.create_mark(None, start_iter, False)
        self.text_view.scroll_to_mark(mark, 0.0, True, 0.0, 0.3)
        buf.delete_mark(mark)

    def _update_counter(self):
        """Update the match counter label (e.g. '3 / 12')."""
        total = len(self.matches)
        self.counter.set_text("" if total == 0 else f"{self.current + 1} / {total}")


class LogPopoutWindow(Gtk.Window):
    """Independent window that hosts a widget when popped out."""

    def __init__(self, app, title="ZFS Utilities — Log", toggle_widget=None):
        super().__init__(title=title)
        self.app = app
        self._toggle_widget = toggle_widget
        self.set_default_size(1000, 600)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(self.box)
        self.connect("delete-event", self._on_delete_event)

    def _on_delete_event(self, _widget, _event):
        """Reparent widget back and hide instead of destroy."""
        if self._toggle_widget and self._toggle_widget.get_active():
            self._toggle_widget.set_active(False)
        return True


def _on_popout_toggled(button, app, panel_box):
    """Toggle the info panel between main window and pop-out window."""
    if button.get_active():
        # Pop out
        app.vpaned.remove(panel_box)
        app.popout_window.box.pack_start(panel_box, True, True, 0)
        app.popout_window.show_all()
        # Restore saved geometry
        from backup_config import get_ui_state

        state = get_ui_state(app.config).get("log_window", {})
        if state.get("width") and state.get("height"):
            app.popout_window.resize(state["width"], state["height"])
        if state.get("x") is not None and state.get("y") is not None:
            app.popout_window.move(state["x"], state["y"])
        # Wire up geometry tracking
        if hasattr(app, "_ui_state") and app._ui_state is not None:
            app.popout_window.connect("configure-event", app._ui_state.on_configure)
    else:
        # Pop back in
        app.popout_window.box.remove(panel_box)
        app.vpaned.pack2(panel_box, resize=True, shrink=False)
        app.popout_window.hide()
        # Restore vpaned position
        from backup_config import get_ui_state

        vpaned_pos = get_ui_state(app.config).get("main_window", {}).get("vpaned_position")
        if vpaned_pos:
            app.vpaned.set_position(vpaned_pos)


def _on_log_status_clicked(app):
    """Jump to the latest log message matching the current status level."""
    level = getattr(app, "_log_status_level", None)
    if not level:
        return False
    app.info_search.entry.set_text(f"{level}:")
    app.info_search.search()
    if app.info_search.matches:
        app.info_search.navigate(-1)
    return False


def create_info_panel(app):
    """Create the info panel at the bottom with stdin entry.

    Sets attributes on *app*: log_scrolled, info_text, progress_bar,
    status_label, stdin_entry, stdin_send_btn, log_level_button, and the
    pop-out log window.
    """
    panel_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    panel_box.set_size_request(-1, 150)
    app.vpaned.pack2(panel_box, resize=True, shrink=False)

    app.log_scrolled = Gtk.ScrolledWindow()
    app.log_scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    app.log_scrolled.set_shadow_type(Gtk.ShadowType.IN)

    app.info_text = Gtk.TextView()
    app.info_text.set_editable(False)
    app.info_text.set_cursor_visible(False)
    app.info_text.set_wrap_mode(Gtk.WrapMode.CHAR)
    app.info_text.set_monospace(True)
    app.info_text.set_left_margin(5)
    app.info_text.set_right_margin(5)
    app.log_scrolled.add(app.info_text)

    app.info_search = TextViewSearch(app.info_text)
    panel_box.pack_start(app.info_search.widget, False, False, 0)
    panel_box.pack_start(app.log_scrolled, True, True, 0)

    # Held input requests (MVS console model): prompts that need an answer
    # stay here with stable action numbers until answered — they never
    # scroll away with the log.  Hidden entirely while nothing is held, so
    # the pop-out panel re-parents it with everything else.
    app.input_strip_frame = Gtk.Frame()
    app.input_strip_frame.set_shadow_type(Gtk.ShadowType.IN)
    app.input_strip_frame.set_no_show_all(True)
    app.input_strip_scroll = Gtk.ScrolledWindow()
    app.input_strip_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    # The strip hugs its rows up to this cap; further held prompts scroll
    # inside it.  A scrolled window passes its content's height on only
    # when asked, so without the second call the cap has nothing to cap.
    app.input_strip_scroll.set_max_content_height(96)
    app.input_strip_scroll.set_propagate_natural_height(True)
    app.input_strip = Gtk.ListBox()
    app.input_strip.set_selection_mode(Gtk.SelectionMode.NONE)
    app.input_strip_scroll.add(app.input_strip)
    app.input_strip_frame.add(app.input_strip_scroll)
    # show_all() stops at the no-show-all frame and never reaches what it
    # holds, so the strip is shown here.  The frame stays hidden: only its
    # own visibility decides whether a held question is drawn.
    app.input_strip_scroll.show_all()
    panel_box.pack_start(app.input_strip_frame, False, False, 0)

    app._log_auto_scroll = True
    app._log_programmatic_scroll = False
    app.info_text.connect("size-allocate", app._on_log_size_allocate)
    vadj = app.log_scrolled.get_vadjustment()
    vadj.connect("value-changed", app._on_log_scroll_changed)

    app.progress_bar = Gtk.ProgressBar()
    app.progress_bar.set_show_text(True)
    app.progress_bar.set_no_show_all(True)
    app.progress_bar.get_style_context().add_class("status-bar-label")
    # Progress bar is kept for backward compatibility with runners but not shown
    # in the UI per user request.

    app.status_label = Gtk.Label()
    app.status_label.set_halign(Gtk.Align.START)
    app.status_label.set_ellipsize(Pango.EllipsizeMode.END)
    app.status_label.set_no_show_all(True)
    app.status_label.get_style_context().add_class("status-bar-label")
    app.status_label.set_margin_start(5)
    app.status_label.set_margin_end(5)
    app.status_label.set_margin_top(2)
    app.status_label.set_margin_bottom(2)
    panel_box.pack_start(app.status_label, False, False, 0)

    stdin_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    stdin_box.set_margin_start(5)
    stdin_box.set_margin_end(5)
    stdin_box.set_margin_top(2)
    stdin_box.set_margin_bottom(2)
    panel_box.pack_start(stdin_box, False, False, 0)

    stdin_label = Gtk.Label(label="Input:")
    stdin_box.pack_start(stdin_label, False, False, 0)

    app.stdin_entry = Gtk.Entry()
    app.stdin_entry.set_width_chars(1)
    app.stdin_entry.set_sensitive(False)
    app.stdin_entry.connect("activate", app._on_stdin_activate)
    stdin_box.pack_start(app.stdin_entry, True, True, 0)

    app.stdin_send_btn = Gtk.Button(label="Send")
    app.stdin_send_btn.set_sensitive(False)
    app.stdin_send_btn.connect("clicked", app._on_stdin_send)
    stdin_box.pack_start(app.stdin_send_btn, False, False, 0)

    app.log_status_label = Gtk.Label()
    app.log_status_label.set_no_show_all(True)

    app.log_status_event_box = Gtk.EventBox()
    app.log_status_event_box.add(app.log_status_label)
    app.log_status_event_box.set_tooltip_text("Click to find the latest warning/error message")
    app.log_status_event_box.connect(
        "button-press-event",
        lambda _widget, _event: _on_log_status_clicked(app),
    )
    app.log_status_event_box.set_no_show_all(True)
    stdin_box.pack_start(app.log_status_event_box, False, False, 0)

    app._info_panel_level = DEFAULT_MSG_LEVEL
    app._info_panel_lines = []
    app.log_level_button = Gtk.MenuButton(label=app._info_panel_level)
    app.log_level_button.set_tooltip_text("Filter messages shown in the log panel")
    log_menu = Gtk.Menu()
    log_group = []
    for level in MSG_LEVELS:
        item = Gtk.RadioMenuItem(label=level)
        if log_group:
            item.join_group(log_group[0])
        log_group.append(item)
        if level == app._info_panel_level:
            item.set_active(True)
        item.connect("toggled", app._on_log_level_toggled, level)
        log_menu.append(item)
    log_menu.show_all()
    app.log_level_button.set_popup(log_menu)
    stdin_box.pack_start(app.log_level_button, False, False, 0)

    app._info_panel_short_prefix = True
    app._info_short_prefix_toggle = Gtk.ToggleButton(label="Short prefix")
    app._info_short_prefix_toggle.set_active(True)
    app._info_short_prefix_toggle.set_tooltip_text("Show only the time in the log panel")
    app._info_short_prefix_toggle.connect("toggled", app._on_info_short_prefix_toggled)
    stdin_box.pack_start(app._info_short_prefix_toggle, False, False, 0)

    clear_btn = Gtk.Button(label="Clear")
    clear_btn.connect(
        "clicked",
        lambda _b: (
            app.info_text.get_buffer().set_text(""),
            app._info_panel_lines.clear(),
            app.info_search.clear(),
            app.clear_log_status(),
            app._update_progress(None, ""),
        ),
    )
    stdin_box.pack_start(clear_btn, False, False, 0)

    # Pop-out toggle button
    app._popout_toggle = Gtk.ToggleButton()
    app._popout_toggle.set_image(Gtk.Image.new_from_icon_name("window-new", Gtk.IconSize.BUTTON))
    app._popout_toggle.set_tooltip_text("Pop out log panel into a separate window")
    app._popout_toggle.connect("toggled", _on_popout_toggled, app, panel_box)
    stdin_box.pack_end(app._popout_toggle, False, False, 0)

    # Create pop-out window (hidden by default)
    app.popout_window = LogPopoutWindow(app, toggle_widget=app._popout_toggle)

    restore_log_font_scale(app, app.info_text, LOG_FONT_STATE_INFO)

    set_log_sink(app.log_message)

    log_msg("INFO: Welcome to ZFS Utilities")
    log_msg("INFO: Select a category from the sidebar to get started.")


class UIStateManager:
    """Debounced save/restore of window size, position, and paned divider."""

    def __init__(self, window, config):
        self.window = window
        self.config = config
        self._timer = None
        self._treeviews = {}
        self._paneds = {}
        self._popouts = {}

    def restore(self):
        """Restore window state from config."""
        from backup_config import get_ui_state

        state = get_ui_state(self.config)
        mw = state.get("main_window", {})

        if mw.get("maximized"):
            self.window.maximize()
        else:
            width = mw.get("width")
            height = mw.get("height")
            x = mw.get("x")
            y = mw.get("y")
            if width and height:
                self.window.resize(width, height)
            if x is not None and y is not None:
                self.window.move(x, y)

        vpaned_pos = mw.get("vpaned_position")
        if vpaned_pos:
            GLib.idle_add(self._apply_vpaned, vpaned_pos)

        # Defer pop-out restore until window is realized
        log_state = state.get("log_window", {})
        if log_state.get("popped_out"):
            self.window.connect(
                "realize",
                lambda _w: self.window._popout_toggle.set_active(True),
            )

    def _apply_vpaned(self, position):
        self.window.vpaned.set_position(position)
        return False

    def bind_paned(self, paned, state_key):
        """Register a Gtk.Paned divider position for persistence.

        Restore a saved position after the paned is realized and save changes
        with the same debounce used for window geometry.
        """
        from backup_config import get_ui_state

        ui_state = get_ui_state(self.config)
        saved_pos = ui_state.get("paned_positions", {}).get(state_key)

        def _apply():
            if saved_pos is not None:
                paned.set_position(saved_pos)
            paned.connect("notify::position", lambda *_a: self._schedule_save())
            self._paneds[state_key] = paned
            return False

        GLib.idle_add(_apply)

    def bind_treeview(self, treeview, state_key):
        """Register a TreeView for persistent column widths.

        Restore saved widths via GLib.idle_add after realization, scaling them
        down if they would force the window wider than the saved size.
        Connect notify::width and notify::fixed-width on every resizable
        column to a debounced save, so both GTK allocation changes and user
        drags reliably persist.
        """
        # Defer registration until after the idle restoration has run.  This
        # prevents window configure events that fire before the TreeView is
        # allocated from saving placeholder widths for hidden stack pages.
        # state is not cached yet; read directly from config
        from backup_config import get_ui_state

        ui_state = get_ui_state(self.config)
        saved = ui_state.get("treeview_columns", {}).get(state_key)
        saved_widths = saved if saved else []

        def _apply():
            columns = treeview.get_columns()
            resizable_columns = [c for c in columns if c.get_resizable()]

            if saved_widths and resizable_columns:
                if isinstance(saved_widths, dict):
                    # Title-keyed storage: match each resizable column by its
                    # header title. Unmatched columns keep their default width.
                    for col in resizable_columns:
                        title = col.get_title()
                        width = saved_widths.get(title)
                        if width is None:
                            continue
                        width = max(width, col.get_min_width())
                        col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                        col.set_fixed_width(width)
                else:
                    # Legacy list format: apply widths by resizable-column
                    # index. This preserves existing configs until the next
                    # save rewrites them in the title-keyed dict format.
                    widths = [
                        max(w, col.get_min_width())
                        for w, col in zip(saved_widths, resizable_columns)
                    ]
                    for col, width in zip(resizable_columns, widths):
                        col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                        col.set_fixed_width(width)

            # Connect width-change handlers AFTER any restoration so that
            # initial layout notifications do not overwrite saved widths with
            # default/minimum values.
            for col in treeview.get_columns():
                if col.get_resizable():
                    col.connect("notify::width", lambda *_a: self._schedule_save())
                    col.connect(
                        "notify::fixed-width",
                        lambda *_a: self._schedule_save(),
                    )

            # Register only once restoration and handler wiring are complete.
            self._treeviews[state_key] = treeview
            return False

        GLib.idle_add(_apply)

        # Ensure the surrounding ScrolledWindow can shrink even when columns
        # are restored to wide fixed widths.
        _ensure_treeview_scrolling(treeview)

    def bind_popout(self, window, state_key):
        """Register a pop-out window for geometry persistence.

        The window's configure events are wired into the same debounced save
        path used for the main window, so size and position are saved under
        *state_key* in ``ui_state``.  Callers are responsible for restoring
        geometry when the window is first shown and for setting the saved
        ``popped_out`` flag.
        """
        window.connect("configure-event", self.on_configure)
        self._popouts[state_key] = window

    def on_configure(self, _window, _event):
        self._schedule_save()
        return False

    def on_window_state_event(self, _window, _event):
        self._schedule_save()
        return False

    def on_vpaned_changed(self, _paned, _gparam):
        self._schedule_save()

    def _schedule_save(self):
        if self._timer is not None:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(500, self._do_save)

    def _do_save(self):
        from backup_config import save_ui_state

        self._timer = None
        state = {"main_window": {}, "log_window": {}}
        mw = state["main_window"]
        mw["maximized"] = bool(
            self.window.get_window()
            and self.window.get_window().get_state() & Gdk.WindowState.MAXIMIZED
        )
        if not mw["maximized"]:
            width, height = self.window.get_size()
            x, y = self.window.get_position()
            mw["width"] = width
            mw["height"] = height
            mw["x"] = x
            mw["y"] = y
        vpaned_pos = self.window.vpaned.get_position()
        if vpaned_pos > 0:
            mw["vpaned_position"] = vpaned_pos

        paned_positions = {}
        for key, paned in self._paneds.items():
            pos = paned.get_position()
            if pos > 0:
                paned_positions[key] = pos
        if paned_positions:
            state["paned_positions"] = paned_positions

        lw = state["log_window"]
        popped = self.window.popout_window is not None and self.window.popout_window.get_visible()
        lw["popped_out"] = popped
        if popped and self.window.popout_window:
            pw = self.window.popout_window
            p_width, p_height = pw.get_size()
            p_x, p_y = pw.get_position()
            lw["width"] = p_width
            lw["height"] = p_height
            lw["x"] = p_x
            lw["y"] = p_y

        # Persist any additional registered pop-out windows.  Hidden windows
        # omit the geometry keys entirely: save_ui_state merges dicts, so
        # writing explicit None values would wipe the last-saved geometry and
        # the window would lose its remembered size and position across
        # restarts.
        for state_key, window in self._popouts.items():
            if not window.get_visible():
                state[state_key] = {"popped_out": False}
                continue
            p_width, p_height = window.get_size()
            p_x, p_y = window.get_position()
            state[state_key] = {
                "popped_out": True,
                "width": p_width,
                "height": p_height,
                "x": p_x,
                "y": p_y,
            }

        # Persist TreeView column widths.  Skip TreeViews that are not yet
        # realized.  Save the user's intended width (fixed_width) rather than
        # the allocated width, and key each width by column title so column
        # additions/removals/renames do not silently misapply old values.
        tvc = {}
        for key, tv in self._treeviews.items():
            if not tv.get_realized():
                continue
            widths = {}
            for col in tv.get_columns():
                if not col.get_resizable():
                    continue
                width = col.get_fixed_width()
                min_width = col.get_min_width()
                if width <= 0 or width < min_width:
                    continue
                title = col.get_title()
                widths[title] = width
            if widths:
                tvc[key] = widths
        if tvc:
            state["treeview_columns"] = tvc

        save_ui_state(self.config, state)
        return False

    def flush(self):
        """Flush any pending save immediately."""
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._do_save()


def _copy_text(value):
    """Return *value* as its cell shows it.

    A cell fed Pango markup displays the text between its tags, so that text
    is what a copy holds. GTK 3 does not let a caller ask which cells were
    given markup, so every string holding a ``<`` is parsed; plain text that
    merely contains one does not parse and is copied unchanged.
    """
    if not isinstance(value, str) or "<" not in value:
        return value
    try:
        parsed, _attributes, text, _accel = Pango.parse_markup(value, -1, "\x00")
    except GLib.Error:
        return value
    return text if parsed else value


def append_treeview_copy_items(menu, treeview, path_info, app=None, datasets_view=None, offset=0):
    """Append Copy / Copy full name / Copy row items to *menu*.

    *path_info* is the tuple returned by ``treeview.get_path_at_pos``.
    The copied cell and row hold what the table shows. A table renders its
    columns in store order, so the row copies the store columns the view
    has columns for, starting after the *offset* leading ones it does not
    render (a hidden identity key — the same convention as
    ``attach_cell_tooltips``). Store columns beyond the view's last column
    are bookkeeping (a state, a key, a highlight flag) and are not copied.
    If *datasets_view* is provided and matches *treeview*, additional
    "Copy full name" items are offered for dataset/snapshot rows.
    """

    def _copy_cb(text):
        if app is not None:
            display = app.get_display()
        else:
            display = Gdk.Display.get_default()
        clipboard = Gtk.Clipboard.get_default(display)
        clipboard.set_text(text, -1)
        log_msg(f"VERB: Copied: {text}")

    path, column = path_info[0], path_info[1]
    model = treeview.get_model()
    tree_iter = model.get_iter(path)

    columns = treeview.get_columns()
    col_idx = columns.index(column) + offset
    cell_value = _copy_text(model.get_value(tree_iter, col_idx))
    item_cell = Gtk.MenuItem(label=f"Copy: {cell_value}")
    item_cell.connect("activate", lambda _w, t=cell_value: _copy_cb(t))
    menu.append(item_cell)

    if treeview is datasets_view and isinstance(model, Gtk.TreeStore):
        ds_type = model.get_value(tree_iter, 2)
        if ds_type == "hold":
            parent_iter = model.iter_parent(tree_iter)
            if parent_iter:
                full_name = build_full_dataset_name(model, parent_iter)
                item_full = Gtk.MenuItem(label=f"Copy snapshot: {full_name}")
                item_full.connect("activate", lambda _w, t=full_name: _copy_cb(t))
                menu.append(item_full)
        else:
            full_name = build_full_dataset_name(model, tree_iter)
            if full_name != cell_value:
                item_full = Gtk.MenuItem(label=f"Copy full name: {full_name}")
                item_full.connect("activate", lambda _w, t=full_name: _copy_cb(t))
                menu.append(item_full)

    n_cols = min(model.get_n_columns(), offset + len(columns))
    row_values = [_copy_text(model.get_value(tree_iter, i)) for i in range(offset, n_cols)]
    row_text = "\t".join(str(value) for value in row_values)
    item_row = Gtk.MenuItem(label="Copy row")
    item_row.connect("activate", lambda _w, t=row_text: _copy_cb(t))
    menu.append(item_row)


def enable_treeview_copy(treeview, app=None, datasets_view=None, offset=0):
    """Add right-click Copy menu to a TreeView.

    If *datasets_view* is provided and matches *treeview*, additional
    "Copy full name" items are offered for dataset/snapshot rows.
    *offset* is the number of leading store columns the view does not
    render (see ``append_treeview_copy_items``).
    """

    def _on_button_press(tv, event):
        if event.button != 3:
            return False
        path_info = tv.get_path_at_pos(int(event.x), int(event.y))
        if path_info is None:
            return False
        path, column = path_info[0], path_info[1]
        tv.set_cursor(path, column, False)
        menu = Gtk.Menu()
        append_treeview_copy_items(
            menu, tv, path_info, app=app, datasets_view=datasets_view, offset=offset
        )
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    treeview.connect("button-press-event", _on_button_press)


def enable_textview_copy(textview):
    """Add right-click Copy/Select All menu to a Gtk.TextView."""
    buf = textview.get_buffer()

    def _copy_cb(_widget):
        bounds = buf.get_selection_bounds()
        if bounds:
            start, end = bounds
            text = buf.get_text(start, end, False)
        else:
            text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        clipboard = Gtk.Clipboard.get_default(Gdk.Display.get_default())
        clipboard.set_text(text, -1)

    def _select_all_cb(_widget):
        buf.select_range(buf.get_start_iter(), buf.get_end_iter())

    def _on_button_press(tv, event):
        if event.button != 3:
            return False
        menu = Gtk.Menu()
        copy_item = Gtk.MenuItem(label="Copy")
        copy_item.connect("activate", _copy_cb)
        select_all_item = Gtk.MenuItem(label="Select All")
        select_all_item.connect("activate", _select_all_cb)
        menu.append(copy_item)
        menu.append(select_all_item)
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    textview.connect("button-press-event", _on_button_press)
