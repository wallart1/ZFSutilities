"""Migrate dialog, Datasets scope — GTK controls, execution, and recovery.

The scope lives inside the Migrate dialog (``pool_migrate_dialogs``) beside
the pool wizard. This module owns everything dataset-specific:

- the dataset list and the profile / method / route / pre-migrate-copy
  controls, with a review of what will happen to each ticked dataset;
- the execution chain: the ``zfs set`` work first, then one build step per
  rewritten dataset, a gate after each verified build (swap it in, keep the
  copy for later, or discard it), and the swap itself;
- the recovery of an interrupted migration (finish, discard, or roll back).

Decision logic lives in ``dataset_migrate`` (pure); ZFS I/O goes through
``ZfsRepository`` on the app context and through the engine
(``bin/zfs-migrate-dataset``), which does the safety checking.
"""

from __future__ import annotations

import shlex
from collections import defaultdict

import gi

gi.require_version("Gtk", "3.0")

import node_config
import zfs_lock_manager as zlm
from alignment_stats import parse_zfs_size
from command_builders import BashStep
from dataset_migrate import (
    ENGINE_ACTION_BUILD,
    ENGINE_ACTION_DISCARD,
    ENGINE_ACTION_REBUILD,
    ENGINE_ACTION_SWAP,
    MATCH_ORIGIN_DATASET,
    METHOD_AUTO,
    METHOD_PROPERTIES,
    METHOD_REWRITE,
    NO_SNAPSHOT_NAME,
    OLD_DISCARD,
    OLD_KEEP,
    RECOVERY_CHOICES,
    RECOVERY_DISCARD,
    RECOVERY_FINISH,
    RECOVERY_ROLLBACK,
    ROUTE_HOLDING,
    ROUTE_IN_PLACE,
    DatasetFacts,
    DatasetMigrationPlan,
    DatasetMigrationRequest,
    InterruptedMigration,
    blocksize_property,
    copy_names,
    is_transient_copy_name,
    plan_dataset_migrations,
    recovery_action,
)
from datasets_page import refresh_datasets_page, update_ds_button_sensitivity
from disk_repository import format_bytes
from gi.repository import Gtk
from gui_helpers import (
    attach_cell_tooltips,
    capped_treeview_scroll,
    combo_text,
    configure_treeview_column,
    create_dialog,
    run_dialog,
    set_action_tooltip,
    set_column_header_tooltip,
)
from logging_config import log_msg
from pool_migrate import migration_snapshot_bare_name
from runner_factory import new_dataset_action_runner
from workload_profiles import ZFS_GET_PROPERTIES
from zfs_repository import build_dataset_migrate_command, valid_rate_limit

# A wrapping label alone never narrows a dialog (a Gtk.Dialog sizes to its
# children's natural widths): every wrapped label here carries this cap.
_DIALOG_MAX_WIDTH_CHARS = 56

# Custom dialog response ids, distinct from Gtk.ResponseType values.
_RESPONSE_SWAP = 21
_RESPONSE_LATER = 22
_RESPONSE_DISCARD = 23
_RESPONSE_FINISH = 31
_RESPONSE_DISCARD_COPY = 32
_RESPONSE_ROLLBACK = 33

# The dataset list's store columns, in visible order (attach_cell_tooltips
# maps them by position); the eligibility flag is never shown.
(
    _COL_CHECKED,
    _COL_NAME,
    _COL_KIND,
    _COL_BLOCKSIZE,
    _COL_USED,
    _COL_NOTE,
    _COL_ELIGIBLE,
) = range(7)

_HEADER_TOOLTIPS = {
    "Migrate": "Tick the datasets to migrate with the dataset profile",
    "Dataset": "Dataset name on the source pool",
    "Kind": "volume (zvol) or filesystem",
    "Block size": (
        "volblocksize of a volume or recordsize of a filesystem — fixed at "
        "creation; a rewrite puts the data into the profile's block size"
    ),
    "Used": "Allocated bytes a copy of the dataset needs at least",
    "Note": "Why a dataset cannot be migrated (for example child datasets)",
}

_METHOD_LABELS = (
    (METHOD_AUTO, "Automatic"),
    (METHOD_REWRITE, "Rewrite data"),
    (METHOD_PROPERTIES, "Properties only"),
)
_METHOD_TOOLTIP = (
    "Automatic rewrites only the datasets whose block size the profile changes; "
    "Rewrite data also repacks at the same block size; Properties only leaves "
    "the data untouched"
)
_ROUTE_LABELS = (
    (ROUTE_IN_PLACE, "In this pool — needs room for the copy beside the original"),
    (
        ROUTE_HOLDING,
        "Via holding pool — the copy is built there and the original's space is reused",
    ),
)
_ROUTE_TOOLTIP = (
    "Through a holding pool the copy is built there, the original is removed "
    "once that copy is verified, and the copy is sent back into the freed space"
)
_OLD_POLICY_LABELS = (
    (OLD_DISCARD, "Discard it — frees its space (its snapshots go with it)"),
    (OLD_KEEP, "Keep it — renamed beside the original, or replicated on the holding pool"),
)
_OLD_POLICY_TOOLTIP = (
    "Snapshots survive only on a kept pre-migrate copy; a discarded one frees "
    "its space, and the dataset's next backup is a full copy"
)


def load_dataset_facts(repository, pool: str) -> tuple[list[DatasetFacts], set[str]]:
    """Read *pool*'s datasets for the Datasets scope.

    Returns the migratable datasets (filesystems and volumes below the pool
    root, transient ``-migrating`` copy names excluded) with their live
    properties, and the names of every dataset on the pool. A failed read
    logs a WARN and returns nothing.
    """
    try:
        rows = repository.list_datasets(pool)
    except Exception as exc:  # pragma: no cover - defensive
        log_msg(f"WARN: Could not list the datasets of pool '{pool}': {exc}")
        return [], set()
    children: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        parent, _, _leaf = row.name.rpartition("/")
        if parent:
            children[parent].append(row.name)
    candidates = [
        row
        for row in rows
        if row.name != pool
        and row.ds_type in ("volume", "filesystem")
        and not is_transient_copy_name(row.name)
    ]
    # Every candidate's properties in one read where the repository offers
    # it: a pool with hundreds of datasets would otherwise cost a subprocess
    # each, on the GUI thread while the dialog opens. A dataset the batched
    # read does not answer for falls back to its own read.
    props = list(ZFS_GET_PROPERTIES)
    batched: dict[str, dict[str, str]] = {}
    batch = getattr(repository, "get_properties_recursive", None)
    if callable(batch) and candidates:
        try:
            answered = batch(pool, props)
            if isinstance(answered, dict):
                batched = answered
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(f"WARN: Could not read the properties under pool '{pool}' in one pass: {exc}")
    facts: list[DatasetFacts] = []
    for row in candidates:
        try:
            if row.name in batched:
                live_props = dict(batched[row.name])
            else:
                live_props = dict(repository.get_properties(row.name, props))
        except Exception as exc:
            log_msg(f"WARN: Could not read the properties of {row.name}: {exc}")
            continue
        blocksize = live_props.get(blocksize_property(row.ds_type)) or "-"
        facts.append(
            DatasetFacts(
                name=row.name,
                kind=row.ds_type,
                blocksize=blocksize,
                used=parse_zfs_size(row.used),
                live_props=live_props,
                has_children=bool(children.get(row.name)),
                children=tuple(sorted(children.get(row.name, ()))),
            )
        )
    facts.sort(key=lambda entry: entry.name)
    return facts, {row.name for row in rows}


def pool_dataset_names(repository, pool: str) -> set[str]:
    """Return every dataset name on *pool* (an empty set when unreadable)."""
    try:
        return {row.name for row in repository.list_datasets(pool)}
    except Exception as exc:  # pragma: no cover - defensive
        log_msg(f"WARN: Could not list the datasets of pool '{pool}': {exc}")
        return set()


# ---------------------------------------------------------------------------
# Change handlers (module level, so the state transitions are testable)
# ---------------------------------------------------------------------------


def _on_dataset_toggled(_toggle, path, store, state, on_change) -> None:
    tree_iter = store.get_iter(path)
    if not store.get_value(tree_iter, _COL_ELIGIBLE):
        return
    use = not store.get_value(tree_iter, _COL_CHECKED)
    store.set_value(tree_iter, _COL_CHECKED, use)
    name = store.get_value(tree_iter, _COL_NAME)
    selected = list(state.selected_datasets)
    if use and name not in selected:
        selected.append(name)
    if not use and name in selected:
        selected.remove(name)
    state.selected_datasets = selected
    on_change()


def on_combo_changed(combo, attr: str, state, on_change) -> None:
    """Store the combo's active text as *state.attr* (an empty text changes nothing)."""
    text = combo_text(combo)
    if text:
        setattr(state, attr, text)
    on_change()


def _on_choice_toggled(radio, value, attr, state, on_change) -> None:
    if radio.get_active():
        setattr(state, attr, value)
        on_change()


def _on_entry_changed(entry, attr, state, on_change) -> None:
    text = entry.get_text()
    setattr(state, attr, text if isinstance(text, str) else "")
    on_change()


# ---------------------------------------------------------------------------
# The scope's widgets
# ---------------------------------------------------------------------------


def _wrapped_label(text: str = ""):
    label = Gtk.Label(label=text)
    label.set_halign(Gtk.Align.START)
    label.set_line_wrap(True)
    label.set_max_width_chars(_DIALOG_MAX_WIDTH_CHARS)
    return label


def _radio(group, text: str, tooltip: str):
    if group is None:
        radio = Gtk.RadioButton(label=text)
    else:
        radio = Gtk.RadioButton.new_from_widget(group)
        radio.set_label(text)
    radio.set_halign(Gtk.Align.START)
    radio.set_tooltip_text(tooltip)
    return radio


def _caption(text: str):
    label = Gtk.Label(label=text)
    label.set_halign(Gtk.Align.START)
    return label


class DatasetScope:
    """The Datasets scope's widgets, bound to the Migrate dialog's state."""

    def __init__(self, app, state, migrate_btn, on_change):
        self.app = app
        self.state = state
        self.migrate_btn = migrate_btn
        self.on_change = on_change
        self.plan = DatasetMigrationPlan()
        self.problems: tuple[str, ...] = ()
        self._shown_pool: str | None = None

        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.box.pack_start(
            _wrapped_label(
                "Rewrite the ticked datasets with the dataset profile applied to the "
                "data itself: a block size or compression change then goes into every "
                "block, not only into future writes."
            ),
            False,
            False,
            0,
        )

        # The dataset list: a checkbox picker, like the growth dialogs' list.
        self._store = Gtk.ListStore(bool, str, str, str, str, str, bool)
        view = Gtk.TreeView(model=self._store)
        view.get_selection().set_mode(Gtk.SelectionMode.NONE)
        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", _on_dataset_toggled, self._store, state, on_change)
        use_column = Gtk.TreeViewColumn("Migrate", toggle, active=_COL_CHECKED)
        set_column_header_tooltip(use_column, "Migrate", _HEADER_TOOLTIPS["Migrate"])
        configure_treeview_column(use_column, width=70, resizable=False)
        view.append_column(use_column)
        for title, column_index, width, expand in (
            ("Dataset", _COL_NAME, 360, True),
            ("Kind", _COL_KIND, 90, False),
            ("Block size", _COL_BLOCKSIZE, 100, False),
            ("Used", _COL_USED, 90, False),
            ("Note", _COL_NOTE, 240, False),
        ):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
            column = Gtk.TreeViewColumn(title, renderer, text=column_index)
            set_column_header_tooltip(column, title, _HEADER_TOOLTIPS[title])
            configure_treeview_column(column, width=width)
            if expand:
                column.set_expand(True)
            view.append_column(column)
        # Clipped cells show their full text on hover, like every GUI table.
        attach_cell_tooltips(view, self._store)
        self.box.pack_start(capped_treeview_scroll(view), False, False, 0)

        profile_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        profile_label = Gtk.Label(label="Dataset profile:")
        profile_label.set_halign(Gtk.Align.END)
        profile_row.pack_start(profile_label, False, False, 0)
        self._profile_combo = Gtk.ComboBoxText()
        self._profile_combo.append_text(MATCH_ORIGIN_DATASET)
        for profile_name in state.workload_profiles:
            self._profile_combo.append_text(profile_name)
        self._profile_combo.set_active(0)
        self._profile_combo.set_hexpand(True)
        self._profile_combo.set_tooltip_text(
            "A saved workload profile: its block size is written into the data and "
            "its other properties are set on the copy. Match origin keeps everything"
        )
        self._profile_combo.connect(
            "changed", on_combo_changed, "dataset_profile", state, on_change
        )
        profile_row.pack_start(self._profile_combo, True, True, 0)
        self.box.pack_start(profile_row, False, False, 0)

        self.box.pack_start(_caption("Method:"), False, False, 0)
        group = None
        for value, text in _METHOD_LABELS:
            radio = _radio(group, text, _METHOD_TOOLTIP)
            group = group or radio
            if value == state.dataset_method:
                radio.set_active(True)
            radio.connect("toggled", _on_choice_toggled, value, "dataset_method", state, on_change)
            self.box.pack_start(radio, False, False, 0)
        self._method_label = _wrapped_label()
        self.box.pack_start(self._method_label, False, False, 0)

        self.box.pack_start(_caption("Where to build the copy:"), False, False, 0)
        group = None
        self._route_radios = {}
        for value, text in _ROUTE_LABELS:
            radio = _radio(group, text, _ROUTE_TOOLTIP)
            group = group or radio
            self._route_radios[value] = radio
            if value == state.dataset_route:
                radio.set_active(True)
            radio.connect("toggled", _on_choice_toggled, value, "dataset_route", state, on_change)
            self.box.pack_start(radio, False, False, 0)
        self._holding_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        holding_label = Gtk.Label(label="Holding pool:")
        holding_label.set_halign(Gtk.Align.END)
        self._holding_row.pack_start(holding_label, False, False, 0)
        self._holding_combo = Gtk.ComboBoxText()
        self._holding_combo.set_hexpand(True)
        self._holding_combo.set_tooltip_text(
            "An imported pool with room for the copy; it keeps its own name and datasets"
        )
        self._holding_combo.connect(
            "changed", on_combo_changed, "dataset_holding_pool", state, on_change
        )
        self._holding_row.pack_start(self._holding_combo, True, True, 0)
        self.box.pack_start(self._holding_row, False, False, 0)

        self.box.pack_start(_caption("Pre-migrate copy after verification:"), False, False, 0)
        group = None
        for value, text in _OLD_POLICY_LABELS:
            radio = _radio(group, text, _OLD_POLICY_TOOLTIP)
            group = group or radio
            if value == state.dataset_old_policy:
                radio.set_active(True)
            radio.connect(
                "toggled", _on_choice_toggled, value, "dataset_old_policy", state, on_change
            )
            self.box.pack_start(radio, False, False, 0)

        rate_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        rate_label = Gtk.Label(label="Bandwidth limit (optional):")
        rate_label.set_halign(Gtk.Align.END)
        rate_row.pack_start(rate_label, False, False, 0)
        self._rate_entry = Gtk.Entry()
        self._rate_entry.set_hexpand(True)
        self._rate_entry.set_tooltip_text(
            "Optional cap on copy bandwidth, e.g. 100m — the effective cap is the "
            "minimum of this limit and the limits of any involved disk enclosures"
        )
        self._rate_entry.connect(
            "changed", _on_entry_changed, "dataset_rate_limit", state, on_change
        )
        rate_row.pack_start(self._rate_entry, True, True, 0)
        self.box.pack_start(rate_row, False, False, 0)

        self.box.pack_start(_caption("Steps that will run:"), False, False, 0)
        self._plan_buf = Gtk.TextBuffer()
        plan_view = Gtk.TextView(buffer=self._plan_buf)
        plan_view.set_editable(False)
        plan_view.set_cursor_visible(False)
        plan_view.set_monospace(True)
        plan_scroll = Gtk.ScrolledWindow()
        plan_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        plan_scroll.set_min_content_height(120)
        plan_scroll.add(plan_view)
        self.box.pack_start(plan_scroll, False, False, 0)

        self._warnings_label = _wrapped_label()
        self.box.pack_start(self._warnings_label, False, False, 0)

        self._typed_hint = _wrapped_label()
        self.box.pack_start(self._typed_hint, False, False, 0)
        self._typed_entry = Gtk.Entry()
        self._typed_entry.set_hexpand(True)
        self._typed_entry.set_tooltip_text(
            "Safety confirmation: type the source pool's name exactly — Migrate "
            "stays disabled until it matches"
        )
        self._typed_entry.connect("changed", _on_entry_changed, "dataset_typed", state, on_change)
        self.box.pack_start(self._typed_entry, False, False, 0)

    # -- state helpers ----------------------------------------------------

    def profile(self) -> dict | None:
        """Return the chosen profile, or None for Match origin dataset."""
        if self.state.dataset_profile == MATCH_ORIGIN_DATASET:
            return None
        return self.state.workload_profiles.get(self.state.dataset_profile)

    def holding_candidates(self) -> list[str]:
        """Return the pools that can hold the copies (never the source pool)."""
        return [pool for pool in self.state.holding_pools if pool != self.state.pool_name]

    # -- population -------------------------------------------------------

    def _rebuild_store(self, facts: list[DatasetFacts]) -> None:
        self._store.clear()
        selected = set(self.state.selected_datasets)
        for entry in facts:
            note = ""
            if entry.has_children:
                note = f"has {len(entry.children)} child dataset(s) — migrate them first"
            used = format_bytes(entry.used) if entry.used is not None else "unknown"
            self._store.append(
                [
                    entry.name in selected,
                    entry.name,
                    entry.kind,
                    entry.blocksize,
                    used,
                    note,
                    not entry.has_children,
                ]
            )
        self._shown_pool = self.state.pool_name

    def _rebuild_holding_combo(self) -> None:
        self._holding_combo.remove_all()
        candidates = self.holding_candidates()
        for pool in candidates:
            self._holding_combo.append_text(pool)
        if self.state.dataset_holding_pool in candidates:
            self._holding_combo.set_active(candidates.index(self.state.dataset_holding_pool))
        elif candidates:
            self.state.dataset_holding_pool = candidates[0]
            self._holding_combo.set_active(0)
        else:
            self.state.dataset_holding_pool = ""

    def _sync_checks(self) -> None:
        selected = set(self.state.selected_datasets)
        tree_iter = self._store.get_iter_first()
        while tree_iter:
            self._store.set_value(
                tree_iter, _COL_CHECKED, self._store.get_value(tree_iter, _COL_NAME) in selected
            )
            tree_iter = self._store.iter_next(tree_iter)

    # -- the review -------------------------------------------------------

    def refresh(self) -> DatasetMigrationPlan:
        """Re-read the state into the list and the review; gate the button."""
        state = self.state
        facts = state.dataset_facts.get(state.pool_name)
        if facts is None:
            facts, _names = load_dataset_facts(self.app.ctx.zfs_repository, state.pool_name)
            state.dataset_facts[state.pool_name] = facts
        # Datasets with an unfinished migration are not offered until it is
        # finished, discarded, or rolled back (the recovery dialog).
        facts = [entry for entry in facts if entry.name not in state.pending_migrations]
        if self._shown_pool != state.pool_name:
            self._rebuild_store(facts)
            self._rebuild_holding_combo()
        self._sync_checks()
        self._holding_row.set_visible(state.dataset_route == ROUTE_HOLDING)
        by_name = {entry.name: entry for entry in facts}
        plan = plan_dataset_migrations(
            pool=state.pool_name,
            candidates=facts,
            selected=[name for name in state.selected_datasets if name in by_name],
            profile_name=state.dataset_profile,
            profile=self.profile(),
            method=state.dataset_method,
            route=state.dataset_route,
            old_policy=state.dataset_old_policy,
            pool_free=state.pool_free,
            holding_pool=state.dataset_holding_pool,
            root_pool=state.root_pool,
        )
        self.plan = plan
        rewrites = [entry for entry in plan.entries if entry.method == METHOD_REWRITE]
        properties = [entry for entry in plan.entries if entry.property_sets]
        lines = [f"Take one migration snapshot ({state.snap_name}) per rewritten dataset"]
        if properties:
            lines.append(
                f"Set the profile's properties on {len(properties)} dataset(s) with zfs set"
            )
        lines.extend(plan.lines)
        self._plan_buf.set_text(
            "\n".join(f"{index + 1}. {line}" for index, line in enumerate(lines))
        )
        warnings = list(plan.warnings)
        if state.pending_migrations:
            warnings.append(
                f"{len(state.pending_migrations)} dataset(s) with an unfinished migration "
                "are not listed — open Migrate again to finish, discard, or roll back"
            )
        if warnings:
            self._warnings_label.set_text(
                "Warnings:\n" + "\n".join(f"• {warning}" for warning in warnings)
            )
        else:
            self._warnings_label.set_text("")
        self._method_label.set_text(_method_summary(plan))
        problems = list(plan.problems)
        if rewrites and state.dataset_typed != state.pool_name:
            self._typed_hint.set_text(
                f"Type the pool name '{state.pool_name}' exactly to enable Migrate."
            )
            problems.insert(0, "Type the pool name to confirm")
        else:
            self._typed_hint.set_text("")
        rate_limit = state.dataset_rate_limit.strip()
        if rate_limit and not valid_rate_limit(rate_limit):
            problems.append(f"Invalid bandwidth limit: {rate_limit!r}")
        self.problems = tuple(problems)
        self.migrate_btn.set_sensitive(not problems)
        set_action_tooltip(self.migrate_btn, problems[0] if problems else None)
        return plan

    def build_request(self) -> DatasetMigrationRequest:
        """Return the confirmed request for the current plan."""
        state = self.state
        return DatasetMigrationRequest(
            pool=state.pool_name,
            entries=self.plan.entries,
            route=state.dataset_route,
            holding_pool=state.dataset_holding_pool,
            old_policy=state.dataset_old_policy,
            profile_name=state.dataset_profile,
            profile=self.profile(),
            snap_bare=migration_snapshot_bare_name(state.snap_name),
            rate_limit=state.dataset_rate_limit.strip(),
        )


def _method_summary(plan: DatasetMigrationPlan) -> str:
    """Return one sentence on what the method means for the ticked datasets."""
    rewrites = sum(1 for entry in plan.entries if entry.method == METHOD_REWRITE)
    sets = sum(1 for entry in plan.entries if entry.property_sets)
    untouched = len(plan.entries) - rewrites - sets
    parts = []
    if rewrites:
        parts.append(f"{rewrites} rewritten")
    if sets:
        parts.append(f"{sets} given new properties")
    if untouched:
        parts.append(f"{untouched} unchanged")
    return "Ticked datasets: " + (", ".join(parts) if parts else "none") + "."


def build_dataset_scope(app, state, migrate_btn, on_change) -> DatasetScope:
    """Return the Datasets scope's widget tree (packed by the Migrate dialog)."""
    return DatasetScope(app, state, migrate_btn, on_change)


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def _engine_step(request: DatasetMigrationRequest, entry, action: str, description: str):
    """Build one engine step for *entry* of *request* under *action*."""
    copy, kept = copy_names(entry.dataset, entry.route, entry.holding_pool)
    return BashStep(
        build_dataset_migrate_command(
            action,
            entry.dataset,
            copy,
            request.snap_bare,
            keptfs=kept,
            blocksize=entry.target_blocksize if action == ENGINE_ACTION_BUILD else "",
            old_policy=request.old_policy,
            holding_pool=entry.holding_pool,
            property_sets=entry.property_sets if action == ENGINE_ACTION_BUILD else (),
            rate_limit=request.rate_limit,
        ),
        description,
        is_rsync=False,
        fatal=True,
    )


def _zfs_set_steps(entries) -> list[BashStep]:
    """One non-fatal ``zfs set`` step per property the profile changes."""
    steps = []
    for entry in entries:
        for prop, value in entry.property_sets:
            command = f"zfs set {prop}={shlex.quote(value)} {shlex.quote(entry.dataset)}"
            steps.append(
                BashStep(
                    ["bash", "-c", command],
                    f"Set {prop}={value} on {entry.dataset}",
                    is_rsync=False,
                    fatal=False,
                )
            )
    return steps


def show_swap_gate(app, request: DatasetMigrationRequest, entry) -> str:
    """Ask what to do with a built, verified copy; return swap/later/discard."""
    _copy, kept = copy_names(entry.dataset, entry.route, entry.holding_pool)
    if request.route == ROUTE_HOLDING:
        kept_note = (
            f", the pre-migrate copy kept as {kept}" if request.old_policy == OLD_KEEP else ""
        )
        fate = (
            "The original is removed once that copy is verified and the copy is sent "
            f"back{kept_note}."
        )
    elif request.old_policy == OLD_KEEP:
        fate = f"The original is renamed to {kept} and keeps its snapshots."
    else:
        fate = "The original is discarded with its snapshots."
    dialog = create_dialog(
        "Swap in the rewritten copy",
        app,
        [("Not now", Gtk.ResponseType.CANCEL)],
        size=(560, -1),
    )
    content = dialog.get_content_area()
    swap_btn = dialog.add_button("Swap in", _RESPONSE_SWAP)
    swap_btn.set_tooltip_text(
        "Put the verified copy under the original name now (the dataset must be out of use)"
    )
    later_btn = dialog.add_button("Later", _RESPONSE_LATER)
    later_btn.set_tooltip_text(
        "Leave the copy in place; the next Migrate on this dataset offers to finish or discard it"
    )
    discard_btn = dialog.add_button("Discard the copy", _RESPONSE_DISCARD)
    discard_btn.set_tooltip_text(
        "Remove the copy and the migration snapshot; the original is untouched"
    )
    content.pack_start(
        _wrapped_label(
            f"The rewritten copy of {entry.dataset} is built and verified "
            f"({entry.source_blocksize} → {entry.target_blocksize}). Swap it in under "
            f"the original name? {fate} The dataset must be out of use."
        ),
        False,
        False,
        0,
    )
    dialog.show_all()
    try:
        while True:
            response = run_dialog(dialog)
            if response == _RESPONSE_SWAP:
                return "swap"
            if response == _RESPONSE_LATER:
                return "later"
            if response == _RESPONSE_DISCARD:
                return "discard"
            if response in (
                Gtk.ResponseType.CANCEL,
                Gtk.ResponseType.DELETE_EVENT,
                Gtk.ResponseType.CLOSE,
            ):
                return "later"
    finally:
        dialog.destroy()


def _refresh_views(app) -> None:
    update_ds_button_sensitivity(app)
    refresh_datasets_page(app)


def _single_detail(request: DatasetMigrationRequest) -> str:
    datasets = [entry.dataset for entry in request.entries]
    if len(datasets) == 1:
        return f"Migrate dataset: {datasets[0]}"
    return f"Migrate dataset: {len(datasets)} datasets"


def on_dataset_migrate(app, request: DatasetMigrationRequest) -> None:
    """Run a confirmed dataset migration.

    The ``zfs set`` work runs first under one write lock per dataset; then
    each rewritten dataset takes its turn: a build step, a gate on the
    verified copy (swap in, keep for later, or discard), and the swap. The
    engine does the safety checking and reports a mid-swap interruption
    with rc 2, which leaves its state for the recovery dialog.
    """
    if node_config.is_two_node() and not node_config.is_storage_host():
        log_msg("WARN: Dataset migration is available only on the storage host")
        return
    runner = new_dataset_action_runner(app)
    if runner is None:
        return
    rewrites = list(request.rewrite_entries)
    setters = list(request.property_entries)
    lock_ids: list = []
    runner.operation_detail = _single_detail(request)
    log_msg(
        f"INFO: Dataset migration starting on {request.pool}: "
        f"{len(rewrites)} to rewrite, {len(setters)} for properties only"
    )

    def _finish() -> None:
        _refresh_views(app)
        log_msg("INFO: Dataset migration finished")

    def _stop_cancelled(dataset: str) -> None:
        # A cancel ends the whole chain: the datasets after this one are not
        # touched, exactly as a cancel while setting properties does.
        _refresh_views(app)
        log_msg(f"INFO: Dataset migration cancelled at {dataset}; later datasets were not touched")

    def _after_swap(entry, swapped: bool):
        def _done(cancelled=False, rc=None):
            verb = "Swap" if swapped else "Discard"
            if cancelled:
                log_msg(f"INFO: {verb} of {entry.dataset} cancelled")
                _stop_cancelled(entry.dataset)
                return
            elif rc == 2:
                log_msg(
                    f"WARN: The {verb.lower()} of {entry.dataset} stopped mid-way — "
                    "open Migrate on it to finish, discard, or roll back"
                )
            elif rc:
                log_msg(
                    f"WARN: The {verb.lower()} of {entry.dataset} failed (rc={rc}); the "
                    "copy is kept — open Migrate on it to retry or discard it"
                )
            elif swapped:
                log_msg(
                    f"INFO: ✓ {entry.dataset} rewritten "
                    f"({entry.source_blocksize} → {entry.target_blocksize})"
                )
            else:
                log_msg(f"INFO: Copy of {entry.dataset} discarded; the dataset is unchanged")
            _next_rewrite(_index_of(entry) + 1)

        return _done

    def _index_of(entry) -> int:
        return rewrites.index(entry)

    def _next_rewrite(index: int) -> None:
        if index >= len(rewrites):
            _finish()
            return
        entry = rewrites[index]
        build_step = _engine_step(
            request, entry, ENGINE_ACTION_BUILD, f"Build the rewritten copy of {entry.dataset}"
        )

        def _built(cancelled=False, rc=None):
            if cancelled:
                log_msg(
                    f"WARN: The build of {entry.dataset} was cancelled; the partial "
                    "copy stays until you discard it (open Migrate on the dataset)"
                )
                _stop_cancelled(entry.dataset)
                return
            if rc:
                log_msg(
                    f"WARN: The copy of {entry.dataset} could not be built (rc={rc}); "
                    "nothing was changed on the original"
                )
                _next_rewrite(index + 1)
                return
            choice = show_swap_gate(app, request, entry)
            if choice == "later":
                log_msg(
                    f"INFO: The verified copy of {entry.dataset} is left as "
                    f"{entry.copy_name}; open Migrate on the dataset to swap it in or "
                    "discard it"
                )
                _next_rewrite(index + 1)
                return
            swapped = choice == "swap"
            if swapped:
                action = (
                    ENGINE_ACTION_SWAP if entry.route == ROUTE_IN_PLACE else ENGINE_ACTION_REBUILD
                )
            else:
                action = ENGINE_ACTION_DISCARD
            description = (
                f"Swap the rewritten copy of {entry.dataset} in"
                if swapped
                else f"Discard the rewritten copy of {entry.dataset}"
            )
            runner.set_steps([_engine_step(request, entry, action, description)])
            update_ds_button_sensitivity(app)
            runner.start(on_complete=_after_swap(entry, swapped))

        runner.set_steps([build_step])
        update_ds_button_sensitivity(app)
        runner.start(on_complete=_built)

    def _after_properties(cancelled=False, rc=None):
        for lock_id in lock_ids:
            zlm.release(lock_id)
        if cancelled:
            log_msg("INFO: Dataset migration cancelled while setting properties")
            _finish()
            return
        if rc:
            log_msg(f"WARN: Setting properties failed (rc={rc}); the rewrites still run")
        _next_rewrite(0)

    if setters:
        try:
            lock_ids = zlm.acquire_multiple("w", [entry.dataset for entry in setters])
        except RuntimeError as exc:
            log_msg(f"WARN: cannot migrate the selected datasets: {exc}")
            return
        runner.set_steps(_zfs_set_steps(setters))
        update_ds_button_sensitivity(app)
        runner.start(on_complete=_after_properties)
    else:
        _next_rewrite(0)


# ---------------------------------------------------------------------------
# Recovery of an interrupted migration
# ---------------------------------------------------------------------------


def show_recovery_dialog(app, finding: InterruptedMigration, more_count: int = 0):
    """Ask how to continue an interrupted migration.

    Returns ``(choice, discard_kept)`` with a choice from
    ``RECOVERY_CHOICES``, or None when the user defers. Only a discard can
    take the kept copy too. *more_count* names how many further
    interrupted migrations were found on the pool.
    """
    dialog = create_dialog(
        "Interrupted migration",
        app,
        [("Not now", Gtk.ResponseType.CANCEL)],
        size=(560, -1),
    )
    content = dialog.get_content_area()
    finish_btn = dialog.add_button("Finish", _RESPONSE_FINISH)
    finish_btn.set_tooltip_text(
        "Put the verified copy in place now (the dataset must be out of use)"
    )
    rollback_btn = dialog.add_button("Roll back", _RESPONSE_ROLLBACK)
    rollback_btn.set_tooltip_text(
        "Put the kept pre-migrate copy back under the original name and remove the rewrite"
    )
    discard_btn = dialog.add_button("Discard…", _RESPONSE_DISCARD_COPY)
    discard_btn.set_tooltip_text(
        "Remove the copy and the migration snapshot; the original is untouched"
    )
    finish_btn.set_sensitive(finding.can_finish)
    rollback_btn.set_sensitive(finding.can_rollback)
    more = f" {more_count} more interrupted migration(s) follow on this pool." if more_count else ""
    content.pack_start(
        _wrapped_label(
            f"An interrupted migration of {finding.dataset} was found: {finding.describe()}.{more}"
        ),
        False,
        False,
        0,
    )
    kept_check = Gtk.CheckButton(
        label=f"Also discard the kept copy {finding.kept_name} and its snapshots"
    )
    kept_check.set_tooltip_text(
        "Only with Discard: remove the kept pre-migrate copy as well (it cannot be "
        "recovered afterwards)"
    )
    # Hidden unless a kept copy exists; show_all must not bring it back.
    kept_check.set_no_show_all(True)
    kept_check.set_visible(finding.kept_exists)
    content.pack_start(kept_check, False, False, 0)
    dialog.show_all()
    try:
        while True:
            response = run_dialog(dialog)
            if response == _RESPONSE_FINISH and finding.can_finish:
                return RECOVERY_FINISH, False
            if response == _RESPONSE_ROLLBACK and finding.can_rollback:
                return RECOVERY_ROLLBACK, False
            if response == _RESPONSE_DISCARD_COPY:
                return RECOVERY_DISCARD, bool(kept_check.get_active())
            if response in (
                Gtk.ResponseType.CANCEL,
                Gtk.ResponseType.DELETE_EVENT,
                Gtk.ResponseType.CLOSE,
            ):
                return None
    finally:
        dialog.destroy()


def recovery_command(finding: InterruptedMigration, choice: str, discard_kept: bool) -> list[str]:
    """Build the engine argv that carries out *choice* for *finding*."""
    if choice not in RECOVERY_CHOICES:
        raise ValueError(f"unknown recovery choice: {choice!r}")
    return build_dataset_migrate_command(
        recovery_action(finding, choice),
        finding.dataset,
        finding.copy_name,
        finding.recovery_snap_bare(NO_SNAPSHOT_NAME),
        keptfs=finding.kept_name,
        old_policy=finding.old_policy,
        holding_pool=finding.holding_pool,
        discard_kept=discard_kept,
    )


def run_recovery(app, finding: InterruptedMigration, choice: str, discard_kept: bool) -> None:
    """Run one recovery step for *finding* and report the outcome."""
    if node_config.is_two_node() and not node_config.is_storage_host():
        log_msg("WARN: Dataset migration is available only on the storage host")
        return
    runner = new_dataset_action_runner(app)
    if runner is None:
        return
    # Builds the argv and rejects a choice outside RECOVERY_CHOICES.
    command = recovery_command(finding, choice, discard_kept)
    verb = {RECOVERY_FINISH: "Finish", RECOVERY_DISCARD: "Discard", RECOVERY_ROLLBACK: "Roll back"}[
        choice
    ]
    runner.operation_detail = f"Migrate dataset: {finding.dataset} ({verb.lower()})"
    step = BashStep(
        command,
        f"{verb} the interrupted migration of {finding.dataset}",
        is_rsync=False,
        fatal=True,
    )

    def _done(cancelled=False, rc=None):
        _refresh_views(app)
        if cancelled:
            log_msg(f"INFO: {verb} of {finding.dataset} cancelled")
        elif rc == 2:
            log_msg(
                f"WARN: The {verb.lower()} of {finding.dataset} stopped mid-way — open "
                "Migrate on it to finish, discard, or roll back"
            )
        elif rc:
            log_msg(
                f"WARN: The {verb.lower()} of {finding.dataset} failed (rc={rc}); open "
                "Migrate on it to retry"
            )
        elif choice == RECOVERY_DISCARD:
            log_msg(f"INFO: ✓ Copy of {finding.dataset} discarded; the dataset is unchanged")
        elif choice == RECOVERY_ROLLBACK:
            log_msg(f"INFO: ✓ {finding.dataset} is back to its pre-migration state")
        else:
            log_msg(f"INFO: ✓ {finding.dataset} rewritten: the copy is in place")

    runner.set_steps([step])
    update_ds_button_sensitivity(app)
    runner.start(on_complete=_done)
