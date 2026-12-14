"""
Restore tab UI — builds the Restore page widget and handles interaction.

Implements the zfsrestore workflow: a two-step process (full copy from oldest
snapshot, then incremental copy of remaining snapshots) driven from the GUI.
"""

import subprocess

import gi

gi.require_version("Gtk", "3.0")
from feature_config import (
    RESTORE_DEFAULTS,
    get_managed_pool_names,
    get_restore_config,
    save_restore_config,
)
from gi.repository import Gtk
from gui_helpers import (
    bold_label,
    refuse_non_managed_pool_endpoints,
    run_dialog,
    set_button_markup_red,
    set_page_tab_attention,
    style_expander_label,
    style_var_widgets_nondefault,
    style_widget_value_nondefault,
)
from logging_config import log_msg
from restore_runner import (
    build_restore_command,
    compute_auto_destination,
    compute_restore_params,
)
from scrub_manager import attach_step_scrub_callbacks

# Advanced variables (entry widgets; Y/N combos for RESTORE_YN_VARIABLES)
RESTORE_YN_VARIABLES = {"autoproceed", "verify_after_transfer", "replay_properties"}
RESTORE_ADVANCED_VARIABLES = [
    "depth",
    "label",
    "includes",
    "excludes",
    "startwith",
    "endwith",
    "autoproceed",
    "verify_after_transfer",
    "replay_properties",
    "transfer_rate_limit",
]


def _restore_yn_default(key):
    """Default answer of a Y/N variable (autoproceed defaults to N here)."""
    return RESTORE_DEFAULTS["variables"].get(key, "Y")


# ---------------------------------------------------------------------------
# Page builder
# ---------------------------------------------------------------------------


def create_restore_page(app, ctx):
    """Build and return the full Restore tab widget."""
    restore_cfg = get_restore_config(ctx.config)
    variables = restore_cfg["variables"]

    scrolled = Gtk.ScrolledWindow()
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.set_margin_start(10)
    box.set_margin_end(10)
    box.set_margin_top(10)
    box.set_margin_bottom(10)
    scrolled.add(box)
    # NATURAL vscroll policy: the viewport sizes the page by its natural
    # height, matching the other tabs' page-level scrollbar (MINIMUM would
    # clamp the page to the window height).
    viewport = scrolled.get_child()
    if viewport is not None and hasattr(viewport, "set_vscroll_policy"):
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)

    # Title
    title = Gtk.Label()
    title.set_markup("<big><b>Restore</b></big>")
    title.set_halign(Gtk.Align.START)
    box.pack_start(title, False, False, 0)
    box.pack_start(Gtk.Separator(), False, False, 0)

    # Store widget references on app
    app.restore_var_widgets = {}

    # --- Source and Destination ---
    sd_frame = Gtk.Frame()
    sd_frame.set_label_widget(bold_label("Source and Destination"))
    sd_grid = Gtk.Grid()
    sd_grid.set_row_spacing(5)
    sd_grid.set_column_spacing(10)
    sd_grid.set_margin_start(10)
    sd_grid.set_margin_end(10)
    sd_grid.set_margin_top(5)
    sd_grid.set_margin_bottom(5)

    src_label = Gtk.Label(label="Source Dataset")
    src_label.set_halign(Gtk.Align.END)
    sd_grid.attach(src_label, 0, 0, 1, 1)

    app.restore_source_entry = Gtk.Entry()
    app.restore_source_entry.set_text(restore_cfg.get("source", ""))
    app.restore_source_entry.set_hexpand(True)
    app.restore_source_entry.set_width_chars(1)
    app.restore_source_entry.set_tooltip_text(
        "Fully qualified source dataset, e.g. backuppool/sourcepool/data"
    )
    sd_grid.attach(app.restore_source_entry, 1, 0, 1, 1)

    dst_label = Gtk.Label(label="Dest Dataset")
    dst_label.set_halign(Gtk.Align.END)
    sd_grid.attach(dst_label, 0, 1, 1, 1)

    app.restore_dest_entry = Gtk.Entry()
    app.restore_dest_entry.set_text(restore_cfg.get("dest", ""))
    app.restore_dest_entry.set_hexpand(True)
    app.restore_dest_entry.set_width_chars(1)
    app.restore_dest_entry.set_tooltip_text(
        "Fully qualified destination dataset, e.g. sourcepool/data"
    )
    sd_grid.attach(app.restore_dest_entry, 1, 1, 1, 1)

    app.restore_auto_dest_check = Gtk.CheckButton(label="Auto-determine destination")
    app.restore_auto_dest_check.set_active(restore_cfg.get("auto_dest", False))
    app.restore_auto_dest_check.set_tooltip_text(
        "Leave Destination blank and derive it from the source by stripping "
        "leading qualifiers until the first remaining qualifier is a known pool"
    )
    sd_grid.attach(app.restore_auto_dest_check, 1, 2, 1, 1)

    app.restore_recursive_check = Gtk.CheckButton(label="Restore entire subtree (recursive)")
    app.restore_recursive_check.set_active(restore_cfg.get("recursive", False))
    app.restore_recursive_check.set_tooltip_text(
        "Restore the named dataset and all of its descendants. "
        "When unchecked, only the named dataset is restored. "
        "The Advanced depth field overrides this setting if set."
    )
    sd_grid.attach(app.restore_recursive_check, 1, 3, 1, 1)

    sd_frame.add(sd_grid)
    box.pack_start(sd_frame, False, False, 0)

    # --- Advanced (collapsed) ---
    adv_expander = Gtk.Expander()
    adv_expander.set_label_widget(bold_label("Advanced"))
    adv_expander.set_expanded(False)

    adv_grid = Gtk.Grid()
    adv_grid.set_row_spacing(5)
    adv_grid.set_column_spacing(10)
    adv_grid.set_margin_start(10)
    adv_grid.set_margin_end(10)
    adv_grid.set_margin_top(5)
    adv_grid.set_margin_bottom(5)

    for row, key in enumerate(RESTORE_ADVANCED_VARIABLES):
        lbl = Gtk.Label(label=key)
        lbl.set_halign(Gtk.Align.END)
        adv_grid.attach(lbl, 0, row, 1, 1)

        if key in RESTORE_YN_VARIABLES:
            widget = Gtk.ComboBoxText()
            widget.append_text("Y")
            widget.append_text("N")
            widget.set_active(0 if variables.get(key, _restore_yn_default(key)) == "Y" else 1)
            if key == "autoproceed":
                widget.set_tooltip_text(
                    "Y = copy without the 'Press enter to continue' confirmation after "
                    "the list of datasets to restore; N = ask once before the full copy "
                    "(unattended runs continue). Other questions are not affected."
                )
            elif key == "verify_after_transfer":
                widget.set_tooltip_text(
                    "Re-read the received ZFS stream to detect corruption after each transfer step"
                )
            else:
                widget.set_tooltip_text(
                    "Replay the property manifest captured with the backup onto "
                    "each restored dataset (compression, recordsize, keylocation, "
                    "user properties); missing manifests only warn and the "
                    "dataset keeps its inherited defaults"
                )

            def _on_scroll_event(w, _event):
                w.stop_emission_by_name("scroll-event")
                return False

            widget.connect("scroll-event", _on_scroll_event)
        else:
            widget = Gtk.Entry()
            widget.set_text(variables.get(key, ""))
            widget.set_hexpand(True)
            widget.set_width_chars(1)
            if key in ("includes", "excludes"):
                widget.set_tooltip_text(
                    "Space-separated list of substrings; prefix with = for exact match"
                )
            elif key == "transfer_rate_limit":
                widget.set_tooltip_text(
                    "Optional transfer rate limit, e.g. 100M (leave blank for no limit)"
                )
        adv_grid.attach(widget, 1, row, 1, 1)
        app.restore_var_widgets[key] = widget

    app.restore_pause_scrubs = Gtk.CheckButton(
        label="Pause scrubs on source/destination pools during each step"
    )
    app.restore_pause_scrubs.set_active(restore_cfg.get("pause_scrubs", False))
    app.restore_pause_scrubs.set_tooltip_text(
        "Pause ZFS scrubs on the source and destination pools while the restore step is running."
    )
    adv_grid.attach(app.restore_pause_scrubs, 0, len(RESTORE_ADVANCED_VARIABLES), 2, 1)

    # Receive-as-encrypted pair: the checkbox opts the restore's initial
    # (full-copy step-1) receives into encryption; the key-location entry
    # names the 32-byte raw key file and is only editable while checked.
    app.restore_receive_encrypted_check = Gtk.CheckButton(label="Receive as encrypted")
    app.restore_receive_encrypted_check.set_active(variables.get("receive_encryption", "N") == "Y")
    app.restore_receive_encrypted_check.set_tooltip_text(
        "Receive the restore's initial full-copy streams as encrypted "
        "(keyformat=raw). Every restored dataset becomes its own encryption "
        "root wearing the given key; already-encrypted (raw) sources keep "
        "their own encryption. Uncheck to restore plainly, as before."
    )
    adv_grid.attach(
        app.restore_receive_encrypted_check,
        0,
        len(RESTORE_ADVANCED_VARIABLES) + 1,
        2,
        1,
    )

    keyloc_lbl = Gtk.Label(label="receive_keylocation")
    keyloc_lbl.set_halign(Gtk.Align.END)
    adv_grid.attach(keyloc_lbl, 0, len(RESTORE_ADVANCED_VARIABLES) + 2, 1, 1)
    app.restore_keylocation_entry = Gtk.Entry()
    app.restore_keylocation_entry.set_text(variables.get("receive_keylocation", ""))
    app.restore_keylocation_entry.set_hexpand(True)
    app.restore_keylocation_entry.set_width_chars(1)
    app.restore_keylocation_entry.set_tooltip_text(
        "file:// path to the 32-byte raw key file used when Receive as "
        "encrypted is checked, e.g. file:///mnt/ZFSkeys/restore.key. The "
        "same key encrypts every dataset in the restore."
    )
    adv_grid.attach(app.restore_keylocation_entry, 1, len(RESTORE_ADVANCED_VARIABLES) + 2, 1, 1)

    adv_expander.add(adv_grid)
    box.pack_start(adv_expander, False, False, 0)

    # Connect signals for dirty tracking
    app.restore_source_entry.connect("changed", lambda w, a=app: _on_restore_source_changed(a))
    app.restore_dest_entry.connect("changed", lambda w, a=app: check_restore_dirty(a))
    app.restore_auto_dest_check.connect("toggled", lambda w, a=app: _on_auto_dest_toggled(a))
    for widget in app.restore_var_widgets.values():
        widget.connect("changed", lambda w, a=app: check_restore_dirty(a))
    app.restore_recursive_check.connect("toggled", lambda w, a=app: check_restore_dirty(a))
    app.restore_pause_scrubs.connect("toggled", lambda w, a=app: check_restore_dirty(a))
    app.restore_receive_encrypted_check.connect(
        "toggled", lambda w, a=app: _on_receive_encrypted_toggled(a)
    )
    app.restore_keylocation_entry.connect("changed", lambda w, a=app: check_restore_dirty(a))

    def _update_advanced_label(*_args):
        non_default = style_var_widgets_nondefault(
            app.restore_var_widgets, RESTORE_DEFAULTS["variables"]
        )
        pause_scrubs = app.restore_pause_scrubs.get_active()
        style_widget_value_nondefault(app.restore_pause_scrubs, pause_scrubs)
        if pause_scrubs:
            non_default = True
        enc_on = app.restore_receive_encrypted_check.get_active()
        keyloc = app.restore_keylocation_entry.get_text().strip()
        style_widget_value_nondefault(app.restore_receive_encrypted_check, enc_on)
        style_widget_value_nondefault(
            app.restore_keylocation_entry,
            keyloc != RESTORE_DEFAULTS["variables"]["receive_keylocation"],
        )
        if enc_on or keyloc:
            non_default = True
        style_expander_label(adv_expander, "Advanced", non_default)

    app._restore_update_advanced_label = _update_advanced_label
    for _widget in app.restore_var_widgets.values():
        _widget.connect("changed", _update_advanced_label)
    app.restore_pause_scrubs.connect("toggled", _update_advanced_label)
    app.restore_receive_encrypted_check.connect("toggled", _update_advanced_label)
    app.restore_keylocation_entry.connect("changed", _update_advanced_label)
    _update_advanced_label()

    # Apply the initial key-location sensitivity for the checkbox state.
    _on_receive_encrypted_toggled(app)

    # Apply initial sensitivity state and auto-computed destination.
    _on_auto_dest_toggled(app)

    # --- Dirty tracking ---
    app._restore_saved_state = collect_restore_config(app)

    return scrolled


# ---------------------------------------------------------------------------
# Config snapshot helpers
# ---------------------------------------------------------------------------


def collect_restore_config(app):
    """Collect current restore UI state into a config dict."""
    variables = {}
    for key, widget in app.restore_var_widgets.items():
        if hasattr(widget, "get_active_text"):
            variables[key] = widget.get_active_text() or _restore_yn_default(key)
        else:
            variables[key] = widget.get_text()

    # The receive-as-encrypted pair rides "variables" too (the payload
    # reads both from advanced_vars), but is collected explicitly — a
    # CheckButton cannot ride the generic widget loops above.
    variables["receive_encryption"] = (
        "Y" if app.restore_receive_encrypted_check.get_active() else "N"
    )
    variables["receive_keylocation"] = app.restore_keylocation_entry.get_text().strip()

    return {
        "source": app.restore_source_entry.get_text().strip(),
        "dest": app.restore_dest_entry.get_text().strip(),
        "auto_dest": app.restore_auto_dest_check.get_active(),
        "recursive": app.restore_recursive_check.get_active(),
        "variables": variables,
        "pause_scrubs": app.restore_pause_scrubs.get_active(),
    }


def check_restore_dirty(app):
    """Compare current UI state to last-saved state; style Save button."""
    current = collect_restore_config(app)
    saved = getattr(app, "_restore_saved_state", None)
    if saved is None:
        return
    dirty = current != saved
    _style_restore_save_button(app, dirty)


def load_restore_config(app, config):
    """Load a restore config dict into the UI widgets."""
    app.restore_source_entry.set_text(config.get("source", ""))
    app.restore_dest_entry.set_text(config.get("dest", ""))
    app.restore_auto_dest_check.set_active(config.get("auto_dest", False))
    app.restore_recursive_check.set_active(config.get("recursive", False))

    for key, widget in app.restore_var_widgets.items():
        val = config.get("variables", {}).get(key, "")
        if hasattr(widget, "set_active"):
            widget.set_active(0 if val == "Y" else 1)
        else:
            widget.set_text(val)

    app.restore_receive_encrypted_check.set_active(
        config.get("variables", {}).get("receive_encryption", "N") == "Y"
    )
    app.restore_keylocation_entry.set_text(
        config.get("variables", {}).get("receive_keylocation", "")
    )
    _on_receive_encrypted_toggled(app)

    app.restore_pause_scrubs.set_active(config.get("pause_scrubs", False))
    if hasattr(app, "_restore_update_advanced_label"):
        app._restore_update_advanced_label()

    # Ensure destination entry sensitivity matches the checkbox state.
    _on_auto_dest_toggled(app)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _style_restore_save_button(app, dirty):
    btn = getattr(app, "_restore_save_button", None)
    if btn:
        set_button_markup_red(btn, dirty)
    add_btn = getattr(app, "_restore_add_profile_btn", None)
    if add_btn:
        set_button_markup_red(add_btn, dirty)
    set_page_tab_attention(app, "restore", "dirty", dirty)


def _online_pool_names(ctx):
    """Imported pool names via the shared repository; empty on failure.

    A missing repository lists nothing — auto-destination then proposes
    nothing, which is the safe direction.
    """
    repo = getattr(ctx, "zfs_repository", None)
    if repo is None:
        return []
    try:
        return [row.name for row in repo.list_pools()]
    except (subprocess.CalledProcessError, FileNotFoundError, OSError) as e:
        log_msg(f"WARN: Error listing pools: {e}")
        return []


def refresh_restore_destination(app):
    """Recompute and install the default destination when auto is active.

    The computed destination is written into the Dest Dataset entry.  This
    is called when the page is displayed, when auto-destination is enabled,
    and when the source dataset changes while auto-destination is active.

    Returns the computed destination string, or None when auto-destination
    is disabled or the destination cannot be computed.
    """
    if not app.restore_auto_dest_check.get_active():
        return None

    source = app.restore_source_entry.get_text().strip()
    if not source:
        app.restore_dest_entry.set_text("")
        return None

    # Managed-pool scope: auto-destination only proposes managed pools —
    # a registered-but-offline pool is not a valid target.
    online_pools = _online_pool_names(app.ctx)
    known_pools = get_managed_pool_names(app.ctx.config, online_pools)
    try:
        dest = compute_auto_destination(source, known_pools)
    except ValueError as exc:
        log_msg(f"WARN: {exc}")
        app.restore_dest_entry.set_text("")
        return None

    app.restore_dest_entry.set_text(dest)
    return dest


def _on_restore_source_changed(app):
    """Recompute the destination whenever the source changes."""
    refresh_restore_destination(app)


def _on_receive_encrypted_toggled(app):
    """Sync the key-location entry's sensitivity with the checkbox state.

    The key location only matters (and is only editable) while Receive as
    encrypted is checked; disabling the checkbox keeps the stored value
    but makes the entry read-only until it is re-enabled.
    """
    app.restore_keylocation_entry.set_sensitive(app.restore_receive_encrypted_check.get_active())
    check_restore_dirty(app)


def _on_auto_dest_toggled(app):
    """Handle auto-destination toggle.

    When auto-determination is enabled the destination entry is grayed out
    and populated with the computed default destination.  When disabled, the
    previously entered manual destination is restored and the entry becomes
    editable again.
    """
    auto = app.restore_auto_dest_check.get_active()
    if auto:
        app._restore_manual_dest = app.restore_dest_entry.get_text()
        refresh_restore_destination(app)
    else:
        manual = getattr(app, "_restore_manual_dest", None)
        if manual is not None:
            app.restore_dest_entry.set_text(manual)
    app.restore_dest_entry.set_sensitive(not auto)
    check_restore_dirty(app)


# ---------------------------------------------------------------------------
# Action handlers
# ---------------------------------------------------------------------------


def on_restore_run(app, ctx):
    """Build restore command and start execution."""
    app.clear_log_status()

    restore_cfg = collect_restore_config(app)
    source = restore_cfg["source"]
    dest = restore_cfg["dest"]

    if not source:
        log_msg("WARN: Source dataset must be specified")
        return
    if "@" in source:
        log_msg("WARN: Specify datasets, not snapshots (no '@' allowed)")
        return

    auto_dest = restore_cfg.get("auto_dest", False)
    if auto_dest:
        # Managed-pool scope: auto-destination only proposes managed pools.
        online_pools = _online_pool_names(ctx)
        known_pools = get_managed_pool_names(ctx.config, online_pools)
        try:
            dest = compute_auto_destination(source, known_pools)
        except ValueError as e:
            log_msg(f"WARN: Error: {e}")
            return
    elif not dest:
        log_msg("WARN: Destination dataset must be specified, or enable auto-determine destination")
        return
    elif "@" in dest:
        log_msg("WARN: Specify datasets, not snapshots (no '@' allowed)")
        return

    # Managed-pool scope: unregistered pools are never touched — register
    # the pool on the Pools tab first, then restore.
    if refuse_non_managed_pool_endpoints(app, ctx, [source, dest], "restore"):
        return

    try:
        removequalifiers, destfs = compute_restore_params(source, dest)
    except ValueError as e:
        log_msg(f"WARN: Error: {e}")
        return

    enc_on = restore_cfg["variables"].get("receive_encryption", "N") == "Y"
    keylocation = restore_cfg["variables"].get("receive_keylocation", "")
    if enc_on and not (keylocation.startswith("file:///") and keylocation != "file:///"):
        log_msg(
            "WARN: Receive as encrypted requires a key location of the form "
            "file:///path/to/raw-key (a 32-byte raw key file)"
        )
        return

    secondary = (
        "Runs in two parts: Part 1 (full copy from the oldest snapshot), "
        "then Part 2 (incremental copy of the remaining snapshots)."
    )
    secondary += f"\n\nsourcefsremovequalifiers={removequalifiers}, destfs={destfs}"
    if restore_cfg.get("recursive", False):
        secondary += "\n\nThe restore will include the named dataset and all of its descendants."
    else:
        secondary += "\n\nOnly the named dataset will be restored."
    if auto_dest:
        secondary += "\n\nDestination was auto-determined from the source."
    elif removequalifiers == len(source.strip("/").split("/")):
        secondary += (
            "\n\nThe destination does not share the source's path, so the "
            "source is received directly as the typed destination (a "
            "rename); descendants restore beneath the new name."
        )
    secondary += (
        "\n\nInterrupted restores resume: destination datasets that already "
        "hold a verified snapshot lineage are caught up incrementally, and "
        "interrupted resumable receives continue from their resume tokens. "
        "Only datasets without a verified lineage are destroyed and fully "
        "re-copied."
    )
    if enc_on:
        secondary += (
            "\n\nDatasets will be received as encrypted (keyformat=raw, "
            f"keylocation={keylocation}); each restored dataset becomes its "
            "own encryption root wearing that key."
        )

    dialog = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.OK_CANCEL,
        text=f"Restore: {source} -> {dest}",
    )
    dialog.format_secondary_text(secondary)
    response = run_dialog(dialog)
    dialog.destroy()
    if response != Gtk.ResponseType.OK:
        log_msg("INFO: Restore cancelled")
        return

    app.restore_runner.prepare_session_log()

    advanced_vars = restore_cfg["variables"]
    dryrun = getattr(app, "_dry_run_active", False)

    if dryrun:
        log_msg("INFO: Dry run mode enabled — no changes will be made")

    step = build_restore_command(
        source,
        removequalifiers,
        destfs,
        ctx.parent_dir,
        advanced_vars,
        dryrun=dryrun,
        recursive=restore_cfg.get("recursive", False),
    )
    attach_step_scrub_callbacks(
        step,
        source,
        dest,
        enabled=restore_cfg.get("pause_scrubs", False),
        dry_run=dryrun,
        log_func=app.restore_runner._runner_log,
    )
    log_msg(f"INFO: Starting restore: {source} -> {dest}")
    app.restore_runner.set_steps([step])
    app.restore_runner.start(
        on_complete=lambda cancelled=False, rc=None: _on_restore_complete(app, cancelled, rc)
    )
    app.update_action_buttons("restore")


def _on_restore_complete(app, cancelled=False, rc=None):
    """Called when restore finishes or is cancelled."""
    app.update_action_buttons("restore")


def on_restore_cancel(app, ctx):
    """Cancel the running restore."""
    if app.restore_runner:
        app.restore_runner.cancel()
    app.update_action_buttons("restore")


def on_restore_save(app, ctx):
    """Save current restore config to JSON."""
    restore_data = collect_restore_config(app)
    try:
        save_restore_config(ctx.config, restore_data)
        app._restore_saved_state = collect_restore_config(app)
        _style_restore_save_button(app, dirty=False)
        log_msg("INFO: Restore config saved")
    except OSError as e:
        log_msg(f"WARN: Error saving config: {e}")


def on_restore_revert(app, ctx):
    """Revert restore UI to last-saved state."""
    if not hasattr(app, "_restore_saved_state"):
        log_msg("INFO: Nothing to revert")
        return
    load_restore_config(app, app._restore_saved_state)
    _style_restore_save_button(app, dirty=False)
    log_msg("INFO: Restore config reverted")
