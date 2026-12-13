"""Migrate Pool dialog — GTK UI and execution handler for the Disks page.

Migration is the copy-based expansion path for changes ZFS cannot perform
in place (stripe to raidz, mirror to raidz, width or ashift changes). The
dialog collects a source pool and a destination (a new pool built on
selected disks, or an existing holding pool), shows the full step plan, and
gates the run behind typed confirmation of the source pool name. Execution
is three runner phases: the copy phase (recursive migration snapshot, one
resumable ``zfs-migrate-send`` step — ``zfs send -Rw`` received with
``zfs receive -u -F -s``, with ``pv`` in the pipeline and an optional
bandwidth limit — per top-level dataset, then a dataset-tree verification
step), the catch-up phase (a snapshot of the still-imported source pool
plus one short ``zfs send -Rw -I`` incremental per dataset so writes made
during the copy are not lost), and the destructive phase (export the
source pool, then — for new disks — re-import the migrated pool under the
source pool's name, or — for holding pool — destroy the source, rebuild it
from the user-selected disks (the freed source data members plus any
eligible unused disks; former infra-vdev members start unchecked so they
cannot silently join the data vdevs) with the chosen topology, copy back,
and swap; the holding pool itself is never exported — it stays online for
the whole cutover). The catch-up phase starts only after a second typed
confirmation, since the source layout is re-validated before it. The
destructive phase starts only after the enforced quiesce gate (no dataset
written since the cutover snapshot — verified, not assumed), the
running-VM warning, an explicit disruptive-steps confirmation, and a
proactive export preparation (mounted filesystems unmounted, remaining
blockers refused — busy processes, iSCSI LUNs, shares). The source pool's
non-default properties (SOURCE=local, outside the curated profile set) are
captured when the dialog opens, offered as checkboxes, and replayed with
non-fatal ``zpool set`` steps right after the migrated pool is imported
under the source pool's name.

All decision logic lives in the pure helpers below or in ``pool_migrate``;
ZFS I/O is delegated to ``ZfsRepository`` via the app context.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
from dataclasses import dataclass, field, replace

import gi

gi.require_version("Gtk", "3.0")

import node_config
import zfs_lock_manager as zlm
from command_builders import BashStep
from dataset_migrate import (
    MATCH_ORIGIN_DATASET,
    METHOD_AUTO,
    OLD_DISCARD,
    ROUTE_IN_PLACE,
    SCOPE_DATASETS,
    SCOPE_POOL,
    DatasetFacts,
    DatasetMigrationRequest,
    InterruptedMigration,
    find_interrupted_migrations,
    is_transient_copy_name,
)
from dataset_migrate_dialogs import (
    build_dataset_scope,
    on_combo_changed,
    on_dataset_migrate,
    pool_dataset_names,
    run_recovery,
    show_recovery_dialog,
)
from disk_repository import DiskInfo, format_bytes
from disks_page import (
    managed_display_pool_names,
    refresh_disks_page,
    update_disks_button_sensitivity,
)
from feature_config import get_pool_profiles, get_workload_profiles
from gi.repository import Gtk
from gui_helpers import (
    _collect_lio_backstores,
    _load_pve_zfspool_map,
    _vm_config_references_dataset,
    combo_text,
    create_dialog,
    create_scrolled_dialog,
    get_tree_selection_items,
    run_dialog,
    set_action_tooltip,
)
from iscsi_enroll import is_iscsi_managed_pool, log_manual_enrollment_steps
from logging_config import log_msg
from path_utils import resolve_local_bin
from pool_actions import (
    _collect_export_blockers,
    _show_export_blockers_dialog,
    _unmount_pool_filesystems,
)
from pool_create import (
    _BY_ID_DIR,
    TOPOLOGIES,
    EligibilityResult,
    disk_eligibility,
    estimate_effective_capacity,
    recommend_ashift,
    validate_vdev_selection,
)
from pool_create_wizard import _TOPOLOGY_RADIO_TOOLTIPS, _leaf_paths_by_pool
from pool_growth import (
    _find_disk,
    mixed_size_warning,
    resolve_member_by_id,
    scrub_blocks_pool_op,
)
from pool_growth_dialogs import (
    _build_disk_picker,
    _on_topology_toggled,
    _on_typed_changed,
    _show_info_dialog,
)
from pool_migrate import (
    MIGRATE_HOLDING_POOL,
    MIGRATE_NEW_DISKS,
    MIGRATION_MODES,
    check_destination_capacity,
    cutover_snapshot_name,
    generate_temp_pool_name,
    holding_migration_namespace,
    migration_snapshot_bare_name,
    migration_snapshot_name,
    plan_migration_steps,
    vmids_from_zvols,
)
from pool_profiles import (
    ASHIFT_BY_LABEL,
    MATCH_ORIGIN_PROFILE,
    blocksize_below_recommendation,
    blocksize_label_for_ashift,
    data_vdev_leaves,
    filesystem_options_for_profile,
    infra_vdev_classes,
    origin_profile,
    pool_options_for_profile,
    replayable_pool_properties,
    resolve_blocksize,
    validate_profile,
)
from pools_page import on_pools_refresh
from proxmox_enroll import offer_proxmox_enrollment
from runner_factory import new_dataset_action_runner
from workload_profiles import LIVE_PROPERTIES
from zfs_repository import (
    TopologyNode,
    build_apply_holds_command,
    build_capture_holds_command,
    build_create_pool_command,
    build_destroy_dataset_command,
    build_migration_send_receive_command,
    build_pool_destroy_command,
    build_pool_export_command,
    build_pool_import_rename_command,
    build_pool_set_command,
    build_recursive_snapshot_command,
    build_release_holds_command,
    parse_zfs_bytes,
    valid_rate_limit,
)

# Custom dialog response id for the Migrate/Cut Over buttons. Distinct from
# Gtk.ResponseType values (which are negative) and from the other dialogs.
_RESPONSE_MIGRATE = 14

# Recordsize used for the effective-capacity estimate of a candidate pool
# (the GUI default; the estimate is advisory, zfs is the final arbiter).
_ESTIMATE_BLOCK_BYTES = 128 * 1024

# Blocksize combo offered for the new/rebuilt pool: the GUI speaks in bytes
# (auto = the -o ashift flag is omitted and ZFS decides).
_BLOCKSIZE_AUTO_LABEL = "auto (let ZFS decide)"
_MIGRATE_BLOCKSIZE_LABELS = [_BLOCKSIZE_AUTO_LABEL] + [label for label in ASHIFT_BY_LABEL]


@dataclass
class _MigrateState:
    """Mutable Migrate-Pool dialog state."""

    pools: list[str]  # migratable source pools (sorted)
    holding_pools: list[str]  # imported non-root pools eligible as holding pools (sorted)
    pool_name: str  # "" until a pool is picked
    mode: str  # MIGRATE_NEW_DISKS or MIGRATE_HOLDING_POOL
    datasets_by_pool: dict[str, list[str]]  # top-level datasets per pool, pool-relative
    pool_alloc: dict[str, int]  # allocated bytes per imported pool
    pool_free: dict[str, int]  # free bytes per imported pool
    eligibility: list[EligibilityResult]
    disks: list[DiskInfo]  # full inventory (by-id resolution of members)
    topologies: dict[str, TopologyNode]  # imported pool topology trees
    existing_names: set[str]  # imported + importable pool names
    snap_name: str  # full @migrate-… name, fixed when the dialog opens
    holding_pool: str = ""
    topology: str = "mirror"
    selected: list[DiskInfo] = field(default_factory=list)
    holding_selected: list[DiskInfo] = field(
        default_factory=list
    )  # checked rows of the holding-mode rebuild picker (source members + unused disks)
    typed: str = ""  # review typed confirmation (source pool name)
    rate_limit: str = ""  # optional pacer rate; empty = unlimited
    # --- New-pool settings (pool-profile driven, Match-origin default) ---
    pool_profiles: dict = field(default_factory=dict)  # saved pool profiles
    profile_name: str = MATCH_ORIGIN_PROFILE
    origin_profile: dict = field(default_factory=dict)  # derived from source pool
    ashift: int | None = None  # None = auto (flag omitted from the command)
    blocksize_user_set: bool = False  # user overrode the profile blocksize
    blocksize_syncing: bool = False  # programmatic combo update in progress
    label_ashifts: dict = field(default_factory=dict)  # disk path -> prior-pool ashift
    # Non-default pool properties captured from the source pool (SOURCE=local,
    # outside the curated profile set) and the subset the user kept checked;
    # both reset whenever the source pool changes.
    origin_pool_props: dict[str, str] = field(default_factory=dict)
    replay_selection: set[str] = field(default_factory=set)
    # --- Datasets scope (dataset_migrate / dataset_migrate_dialogs) ---
    scope: str = SCOPE_POOL
    root_pool: str = ""
    workload_profiles: dict = field(default_factory=dict)  # saved workload profiles
    dataset_facts: dict[str, list[DatasetFacts]] = field(default_factory=dict)  # per pool
    selected_datasets: list[str] = field(default_factory=list)
    pending_migrations: set[str] = field(default_factory=set)  # unfinished copies
    dataset_profile: str = MATCH_ORIGIN_DATASET
    dataset_method: str = METHOD_AUTO
    dataset_route: str = ROUTE_IN_PLACE
    dataset_holding_pool: str = ""
    dataset_old_policy: str = OLD_DISCARD
    dataset_rate_limit: str = ""
    dataset_typed: str = ""


@dataclass
class _HoldingPickerState:
    """Duck-typed picker state for the holding-mode rebuild disk picker.

    Mirrors the ``.eligibility``/``.selected`` attributes the shared disk
    picker reads and writes, so the combined row model (unused disks plus
    synthetic source-member rows) can live outside ``_MigrateState``.
    """

    eligibility: list[EligibilityResult]
    selected: list[DiskInfo] = field(default_factory=list)


@dataclass(frozen=True)
class MigrationRequest:
    """Confirmed migration inputs handed from the dialog to the executor.

    ``temp_pool`` is the destination pool for new-disks mode and the
    rebuilt pool's temporary name for holding mode; ``holding_pool`` is
    holding mode only; ``new_pool_topology`` and ``new_pool_by_id`` describe
    the pool to create in both modes (the temp pool on the selected disks,
    or the rebuilt pool on the selected rebuild disks).
    ``snap_bare`` is the migration snapshot name without the leading ``@``;
    ``cutover_snap_bare`` is the matching ``…-cutover`` catch-up snapshot
    name taken on the still-imported source pool at the start of the
    cutover phase.
    ``rate_limit`` is an optional pv ``-L`` rate for the copy steps; empty
    means unlimited bandwidth. ``holds_file`` is the TSV path where the
    source pool's snapshot holds are captured for reapplication; the
    executor creates it before the run and removes it once the holds are
    reapplied (it is kept, with its path logged, when cutover fails after
    the holds were released from the source). ``replay_pool_props`` are the
    source pool's non-default properties the user kept checked; each is
    reapplied with one ``zpool set`` right after the migrated pool is
    imported under the source pool's name (non-fatal: the data is already
    migrated when they run, so a failed set is logged, not fatal).
    """

    source_pool: str
    mode: str
    datasets: tuple[str, ...]
    snap_bare: str
    cutover_snap_bare: str
    temp_pool: str
    holding_pool: str = ""
    new_pool_topology: str = "mirror"
    new_pool_by_id: tuple[str, ...] = ()
    new_pool_ashift: int | None = None  # None = auto (flag omitted)
    new_pool_options: tuple[tuple[str, str], ...] = ()  # pool -o pairs
    new_pool_fs_options: tuple[tuple[str, str], ...] = ()  # root -O pairs
    replay_pool_props: tuple[tuple[str, str], ...] = ()  # zpool set pairs
    rate_limit: str = ""
    holds_file: str = ""


# ---------------------------------------------------------------------------
# Pure helpers (no GTK, no subprocess) — unit-tested directly
# ---------------------------------------------------------------------------


def _temp_pool_name(state: _MigrateState) -> str:
    """Deterministic temporary pool name for the current source selection."""
    return generate_temp_pool_name(state.pool_name, set(state.existing_names))


def _dest_label(state: _MigrateState) -> str:
    """Destination name used in the plan: temp pool or holding pool."""
    if state.mode == MIGRATE_HOLDING_POOL:
        return state.holding_pool
    return _temp_pool_name(state)


def _holding_candidates(state: _MigrateState) -> list[str]:
    """Holding pools: every other imported non-root pool, even an empty one.

    An empty pool cannot be a migration *source* (nothing to copy), but it is
    often the ideal *holding* pool, so candidates come from ``holding_pools``
    rather than the dataset-bearing ``pools`` (source) list.
    """
    return [pool for pool in state.holding_pools if pool != state.pool_name]


def _candidate_pool_capacity_bytes(topology: str, disks: list[DiskInfo]) -> int | None:
    """Effective-capacity estimate for a candidate pool, or None if unknown."""
    sizes = [disk.size_bytes for disk in disks if disk.size_bytes > 0]
    if not sizes or topology not in TOPOLOGIES:
        return None
    try:
        estimate = estimate_effective_capacity(
            topology, len(disks), min(sizes), _ESTIMATE_BLOCK_BYTES
        )
    except ValueError:
        return None
    return estimate.effective_bytes


def _source_pool_member_disks(state: _MigrateState) -> list[DiskInfo]:
    """Inventory rows for the source pool's leaf members (holding mode)."""
    root = state.topologies.get(state.pool_name)
    if root is None:
        return []
    leaves = _leaf_paths_by_pool({state.pool_name: root}).get(state.pool_name, [])
    members: list[DiskInfo] = []
    for leaf in leaves:
        disk = _find_disk(leaf, state.disks)
        if disk is not None:
            members.append(disk)
    return members


def _source_pool_by_ids(state: _MigrateState) -> list[str]:
    """By-id paths of the source pool's leaf members (holding-mode rebuild)."""
    root = state.topologies.get(state.pool_name)
    if root is None:
        return []
    leaves = _leaf_paths_by_pool({state.pool_name: root}).get(state.pool_name, [])
    by_ids: list[str] = []
    for leaf in leaves:
        by_id = resolve_member_by_id(leaf, state.disks)
        if by_id is None:
            return []
        by_ids.append(by_id)
    return by_ids


# Status text for the synthetic picker rows representing the source pool's
# leaf members: they are in use now but become free when the cutover destroys
# the source pool.
_MEMBER_ROW_WARNING = "source pool member — freed by the cutover destroy"

# Status text for synthetic rows of former infra-vdev members: freed by the
# cutover destroy like data members, but deliberately NOT preselected.
_INFRA_MEMBER_ROW_WARNING = (
    "former {cls} vdev member — freed by the cutover destroy; tick only to add it to the data vdevs"
)


def _source_pool_data_member_disks(state: _MigrateState) -> list[DiskInfo]:
    """Inventory rows for the source pool's *data* vdev leaf members.

    Complements ``_source_pool_member_disks`` (all leaves): infrastructure
    vdev disks are excluded so the holding-mode picker preselects only true
    data members — a former special/log/cache/spare disk must not silently
    join the rebuilt pool's data vdevs.
    """
    root = state.topologies.get(state.pool_name)
    if root is None:
        return []
    members: list[DiskInfo] = []
    for leaf in data_vdev_leaves(root):
        disk = _find_disk(leaf, state.disks)
        if disk is not None:
            members.append(disk)
    return members


def _holding_member_rows(state: _MigrateState) -> list[EligibilityResult]:
    """Synthetic eligible picker rows for the source pool's leaf members.

    Data members keep the plain member warning; former infra-vdev members
    name the class they served, so moving one into the data vdevs is a
    deliberate checkbox tick rather than a silent default.
    """
    root = state.topologies.get(state.pool_name)
    if root is None:
        return []
    infra_by_leaf = {leaf: cls for cls, leaves in infra_vdev_classes(root) for leaf in leaves}
    rows: list[EligibilityResult] = []
    for leaf in _leaf_paths_by_pool({state.pool_name: root}).get(state.pool_name, []):
        disk = _find_disk(leaf, state.disks)
        if disk is None:
            continue
        cls = infra_by_leaf.get(leaf)
        warning = _INFRA_MEMBER_ROW_WARNING.format(cls=cls) if cls else _MEMBER_ROW_WARNING
        rows.append(EligibilityResult(disk=disk, eligible=True, reasons=[], warnings=[warning]))
    return rows


def _holding_picker_rows(state: _MigrateState) -> list[EligibilityResult]:
    """Holding-mode rebuild picker rows: eligible unused disks (source
    members filtered out so they never appear twice) plus the member rows."""
    members = _source_pool_member_disks(state)
    rows = [result for result in state.eligibility if result.disk not in members]
    return rows + _holding_member_rows(state)


def _holding_rebuild_disks(state: _MigrateState) -> list[DiskInfo]:
    """Checked rebuild disks: source members (in leaf order) then additional
    unused disks, mirroring the order fed to ``zpool create``."""
    members = _source_pool_member_disks(state)
    checked_members = [disk for disk in members if disk in state.holding_selected]
    extras = [disk for disk in state.holding_selected if disk not in members]
    return checked_members + extras


def _holding_rebuild_by_ids(state: _MigrateState) -> list[str] | None:
    """By-id paths for the checked rebuild set (source members first, then
    additional unused disks).

    Returns None when a checked disk has no by-id identity — fail closed,
    matching ``_source_pool_by_ids``.
    """
    root = state.topologies.get(state.pool_name)
    if root is None:
        return []
    leaves = _leaf_paths_by_pool({state.pool_name: root}).get(state.pool_name, [])
    members = _source_pool_member_disks(state)
    by_ids: list[str] = []
    for leaf in leaves:
        disk = _find_disk(leaf, state.disks)
        if disk is None or disk not in state.holding_selected:
            continue
        by_id = resolve_member_by_id(leaf, state.disks)
        if by_id is None:
            return None
        by_ids.append(by_id)
    for disk in state.holding_selected:
        if disk in members:
            continue
        if not disk.by_id:
            return None
        by_ids.append(os.path.join(_BY_ID_DIR, disk.by_id))
    return by_ids


def _candidate_disks(state: _MigrateState) -> list[DiskInfo]:
    """Disks the new/rebuilt pool would be built from, per mode."""
    if state.mode == MIGRATE_HOLDING_POOL:
        return _holding_rebuild_disks(state)
    return list(state.selected)


def _origin_data_shape(topology) -> str:
    """Topology keyword matching the source pool's data vdevs.

    Used as the default topology radio when the source pool is picked: the
    migration starts from the origin's shape and the user changes it only to
    change the layout. Infra vdev classes (special/log/cache/spare) are
    skipped; a pool of bare disks is a stripe; anything unrecognized (e.g.
    striped mirrors, which Migrate Pool does not offer as a single keyword)
    falls back to mirror.
    """
    for child in getattr(topology, "children", None) or []:
        vdev_type = getattr(child, "vdev_type", "")
        if vdev_type in TOPOLOGIES:
            return vdev_type
        if vdev_type == "disk":
            return "stripe"
    return "mirror"


def _resolve_pool_profile(state: _MigrateState) -> dict:
    """The profile dict the new pool's settings come from right now."""
    if state.profile_name == MATCH_ORIGIN_PROFILE:
        return state.origin_profile
    return state.pool_profiles.get(state.profile_name, {})


def _recommended_blocksize(state: _MigrateState) -> int | None:
    """Recommendation for the candidate disks (None without a selection)."""
    disks = _candidate_disks(state)
    if not disks:
        return None
    return recommend_ashift(disks, state.label_ashifts)


def _target_blocksize(state: _MigrateState) -> int | None:
    """The blocksize the profile choice resolves to right now."""
    profile = _resolve_pool_profile(state)
    return resolve_blocksize(profile.get("blocksize", "recommended"), _recommended_blocksize(state))


def _probe_label_ashift(repository, device_path: str):
    """Prior-pool ashift recorded on *device_path*, or None.

    Defensive wrapper around the repository probe: any failure or unexpected
    return type means "no evidence", never a dialog error.
    """
    try:
        value = repository.get_device_label_ashift(device_path)
    except (OSError, subprocess.SubprocessError):
        return None
    return value if isinstance(value, int) else None


def _apply_origin_defaults(state: _MigrateState, repository) -> None:
    """Reset the new-pool settings to values derived from the source pool.

    Called when the source pool changes (and before the dialog opens): the
    topology radio follows the origin's data-vdev shape and the "Match origin
    pool" pseudo-profile is rebuilt from the origin's live blocksize, pool
    properties, and root-filesystem properties. The origin's non-default
    pool properties (SOURCE=local, outside the curated set) are captured for
    the replay checkboxes, all checked by default. A fresh pool also clears
    any explicit blocksize override and prior disk probes.
    """
    pool = state.pool_name
    root = state.topologies.get(pool)
    origin_ashift = getattr(root, "ashift", None) if root is not None else None
    pool_props: dict[str, str] = {}
    fs_props: dict[str, str] = {}
    origin_pool_props: dict[str, str] = {}
    if pool:
        try:
            pool_props = repository.curated_pool_properties(pool)
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(f"WARN: Could not read pool properties of '{pool}': {exc}")
        try:
            raw = repository.get_properties(pool, list(LIVE_PROPERTIES))
            fs_props = {prop: value for prop, value in raw.items() if value not in ("-", "")}
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(f"WARN: Could not read root dataset properties of '{pool}': {exc}")
        try:
            origin_pool_props = replayable_pool_properties(
                repository.pool_properties_with_source(pool)
            )
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(f"WARN: Could not read the non-default pool properties of '{pool}': {exc}")
    state.origin_profile = origin_profile(origin_ashift, pool_props, fs_props)
    state.origin_pool_props = origin_pool_props
    state.replay_selection = set(origin_pool_props)
    state.topology = _origin_data_shape(root)
    state.profile_name = MATCH_ORIGIN_PROFILE
    state.blocksize_user_set = False
    state.label_ashifts = {}


def _capacity_problem(
    capacity_bytes: int | None,
    alloc_bytes: int,
    what: str,
) -> str | None:
    """Refusal line when a candidate pool cannot hold the source data."""
    if capacity_bytes is None:
        return f"could not estimate the capacity of {what}"
    if capacity_bytes < alloc_bytes:
        return (
            f"{what} yields about {format_bytes(capacity_bytes)} effective "
            f"capacity, less than the source pool's allocated data "
            f"({format_bytes(alloc_bytes)})"
        )
    return None


def _rate_limit_problem(text: str) -> str | None:
    """Refusal line when the bandwidth limit is not a valid pacer rate.

    Accepts exactly the grammar lib/pace_stream.py enforces (digits plus
    an optional k/m/g/t/p/e multiplier with optional i and b,
    case-insensitive, 1024-based) so the dialog never refuses a value the
    transfer would happily pace.
    """
    if not text:
        return None
    if not valid_rate_limit(text):
        return (
            f"invalid bandwidth limit '{text}' — use digits with an "
            "optional k/m/g/t/p/e suffix (i and b also accepted, for "
            "example 100m or 64KiB), or leave it blank"
        )
    return None


def _migrate_problems(state: _MigrateState) -> list[str]:
    """Return human-readable problems blocking the Migrate action, in order."""
    if not state.pool_name or state.pool_name not in state.pools:
        return ["Select a source pool"]
    datasets = state.datasets_by_pool.get(state.pool_name, [])
    if not datasets:
        return [f"Pool '{state.pool_name}' has no datasets to migrate"]
    if state.mode not in MIGRATION_MODES:
        return [f"Unknown migration mode: {state.mode!r}"]
    alloc = state.pool_alloc.get(state.pool_name, 0)

    if state.mode == MIGRATE_NEW_DISKS:
        if not state.selected:
            return ["Select at least one eligible disk"]
        for result in state.eligibility:
            if result.disk in state.selected and not result.eligible:
                return list(result.reasons) or [f"disk {result.disk.path} is not eligible"]
        spec = TOPOLOGIES.get(state.topology)
        if spec is None:
            return [f"unknown topology: {state.topology!r}"]
        if len(state.selected) < spec.min_disks:
            return [f"{state.topology} requires at least {spec.min_disks} disks"]
        problems = validate_vdev_selection(state.selected)
        if problems:
            return problems
        capacity = _candidate_pool_capacity_bytes(state.topology, state.selected)
        problem = _capacity_problem(capacity, alloc, "the selected disks")
        if problem:
            return [problem]
    else:
        candidates = _holding_candidates(state)
        if not candidates:
            return ["No other imported pool is available as a holding pool"]
        if not state.holding_pool or state.holding_pool not in candidates:
            return ["Select a holding pool (a pool other than the source)"]
        problems, _warnings = check_destination_capacity(
            alloc, state.pool_free.get(state.holding_pool, 0)
        )
        if problems:
            return problems
        rebuild_disks = _holding_rebuild_disks(state)
        if not rebuild_disks:
            return ["Select at least one disk for the rebuilt pool"]
        members = _source_pool_member_disks(state)
        for disk in state.holding_selected:
            if disk in members:
                continue
            for result in state.eligibility:
                if result.disk == disk and not result.eligible:
                    return list(result.reasons) or [f"disk {result.disk.path} is not eligible"]
        spec = TOPOLOGIES.get(state.topology)
        if spec is None:
            return [f"unknown topology: {state.topology!r}"]
        if len(rebuild_disks) < spec.min_disks:
            return [f"{state.topology} requires at least {spec.min_disks} disks"]
        problems = validate_vdev_selection(rebuild_disks)
        if problems:
            return problems
        if _holding_rebuild_by_ids(state) is None:
            return ["a selected rebuild disk has no by-id identity"]
        capacity = _candidate_pool_capacity_bytes(state.topology, rebuild_disks)
        problem = _capacity_problem(capacity, alloc, "the rebuilt pool's disks")
        if problem:
            return [problem]

    rate_problem = _rate_limit_problem(state.rate_limit)
    if rate_problem:
        return [rate_problem]

    if state.profile_name != MATCH_ORIGIN_PROFILE:
        problems = validate_profile(state.pool_profiles.get(state.profile_name, {}))
        if problems:
            return problems

    if state.typed != state.pool_name:
        return [f"Type the pool name '{state.pool_name}' to confirm"]
    return []


def _migrate_warnings(state: _MigrateState) -> list[str]:
    """Warnings for the current migration selection."""
    warnings: list[str] = [
        (
            "the pool must be quiesced from the cutover snapshot onward: "
            "after the catch-up snapshot the wizard verifies no dataset has "
            "been written since and refuses to continue until the pool is "
            "quiet — stop VMs and unmount shares that use it before the "
            "cutover; writes after that snapshot are lost, but the window "
            "is only seconds"
        ),
        (
            "every dataset path survives the migration: the migrated pool is "
            "re-imported under the source pool's name"
        ),
    ]
    if state.mode == MIGRATE_HOLDING_POOL:
        warnings.append(
            "the holding pool must stay online and untouched until the migration finishes"
        )
        mixed = mixed_size_warning(_holding_rebuild_disks(state))
        if mixed:
            warnings.append(mixed)
    if state.mode == MIGRATE_NEW_DISKS:
        alloc = state.pool_alloc.get(state.pool_name, 0)
        capacity = _candidate_pool_capacity_bytes(state.topology, state.selected)
        if capacity is not None and alloc > 0 and capacity < alloc * 1.1:
            warnings.append(
                "the new pool has less than 10% headroom over the source pool's allocated data"
            )
        for result in state.eligibility:
            if result.disk in state.selected:
                warnings.extend(result.warnings)
        mixed = mixed_size_warning(state.selected)
        if mixed:
            warnings.append(mixed)
    # A blocksize below the disk recommendation permanently hurts modern
    # drives; warn so the choice is deliberate (Match origin can land here
    # when the origin was built small and the new disks are larger-sector).
    recommended = _recommended_blocksize(state)
    if blocksize_below_recommendation(state.ashift, recommended):
        warnings.append(
            f"the chosen pool blocksize ({blocksize_label_for_ashift(state.ashift)}) "
            f"is smaller than the recommended pool blocksize for these disks "
            f"({blocksize_label_for_ashift(recommended)}) — a too-small "
            "blocksize permanently hurts modern drives, so change it unless "
            "keeping the origin pool's smaller blocksize is intentional"
        )
    # Infra vdevs are placement/cache devices, not data: they are not
    # recreated and their contents do not travel — surface them so they are
    # re-added by hand after the cutover rather than forgotten.
    infra = infra_vdev_classes(state.topologies.get(state.pool_name))
    if infra:
        described = ", ".join(f"{cls} ({', '.join(paths)})" for cls, paths in infra)
        warning = (
            "the source pool's infrastructure vdevs are not recreated: "
            f"{described}; re-add them after the cutover with Add "
            "Infrastructure Vdev"
        )
        if state.mode == MIGRATE_HOLDING_POOL:
            warning += (
                "; their disks are listed unchecked in the rebuild picker — "
                "tick one only to use it as a data vdev"
            )
        warnings.append(warning)
    return warnings


def _plan_lines(state: _MigrateState) -> list[str]:
    """Step descriptions for the review page (empty when nothing is chosen)."""
    if not state.pool_name or state.pool_name not in state.pools:
        return []
    datasets = state.datasets_by_pool.get(state.pool_name, [])
    if not datasets:
        return []
    rebuild_disk_count = (
        len(_holding_rebuild_disks(state)) if state.mode == MIGRATE_HOLDING_POOL else None
    )
    steps = plan_migration_steps(
        state.pool_name,
        datasets,
        state.mode,
        _dest_label(state),
        rebuild_disk_count=rebuild_disk_count,
        migration_snap=state.snap_name,
        cutover_snap=cutover_snapshot_name(state.snap_name),
        new_pool_topology=state.topology,
        blocksize_label=blocksize_label_for_ashift(state.ashift),
        replay_props=tuple(sorted(state.replay_selection)),
    )
    return [step.description for step in steps]


def build_request(state: _MigrateState) -> MigrationRequest:
    """Build the execution request for a validated dialog state."""
    by_ids: tuple[str, ...] = ()
    if state.mode == MIGRATE_HOLDING_POOL:
        ids = _holding_rebuild_by_ids(state)
        by_ids = tuple(ids) if ids else ()
    else:
        by_ids = tuple(
            os.path.join(_BY_ID_DIR, disk.by_id) for disk in state.selected if disk.by_id
        )
    profile = _resolve_pool_profile(state)
    return MigrationRequest(
        source_pool=state.pool_name,
        mode=state.mode,
        datasets=tuple(state.datasets_by_pool.get(state.pool_name, [])),
        snap_bare=migration_snapshot_bare_name(state.snap_name),
        cutover_snap_bare=migration_snapshot_bare_name(cutover_snapshot_name(state.snap_name)),
        temp_pool=_temp_pool_name(state),
        holding_pool=state.holding_pool if state.mode == MIGRATE_HOLDING_POOL else "",
        new_pool_topology=state.topology,
        new_pool_by_id=by_ids,
        new_pool_ashift=state.ashift,
        new_pool_options=tuple(pool_options_for_profile(profile)),
        new_pool_fs_options=tuple(filesystem_options_for_profile(profile)),
        replay_pool_props=tuple(
            (prop, state.origin_pool_props[prop]) for prop in sorted(state.replay_selection)
        ),
        rate_limit=state.rate_limit,
    )


# ---------------------------------------------------------------------------
# Execution plan (pure: argv composition only)
# ---------------------------------------------------------------------------


def _build_verify_step(src: str, dest: str, dataset: str) -> BashStep:
    """Build the dataset-tree verification step for one copied dataset.

    Compares the filesystem/volume count below the source dataset with the
    count below the destination; a mismatch fails the step so the run aborts
    before any destructive cutover action.
    """
    src_ds = f"{src}/{dataset}"
    dest_ds = f"{dest}/{dataset}"
    script = (
        "set -o pipefail; "
        f"s=$(zfs list -rH -t filesystem,volume -o name {shlex.quote(src_ds)} | wc -l); "
        f"d=$(zfs list -rH -t filesystem,volume -o name {shlex.quote(dest_ds)} | wc -l); "
        f'echo "verify {dataset}: source datasets=$s, destination datasets=$d"; '
        'test "$s" -gt 0 && test "$d" -eq "$s"'
    )
    return BashStep(
        ["bash", "-c", script],
        f"Verify copy of {src_ds} to {dest_ds}",
        is_rsync=False,
        fatal=True,
    )


def _copy_steps(
    src_pool: str,
    dest_pool: str,
    datasets,
    snap_bare: str,
    rate_limit: str = "",
    src_namespace: str = "",
    dest_namespace: str = "",
) -> list[BashStep]:
    """Snapshot + replicate + verify steps for one copy direction.

    *src_namespace* / *dest_namespace* insert a reserved path component
    between pool and dataset so holding-mode copies land at
    ``<pool>/<namespace>/<dataset>`` and can never collide with
    backup/offsite copies of the same datasets.
    """
    src_prefix = f"{src_pool}/{src_namespace}" if src_namespace else src_pool
    dest_prefix = f"{dest_pool}/{dest_namespace}" if dest_namespace else dest_pool
    steps = [
        BashStep(
            build_recursive_snapshot_command(src_pool, snap_bare),
            f"Snapshot pool {src_pool} for migration",
            is_rsync=False,
            fatal=True,
        )
    ]
    for dataset in datasets:
        steps.append(
            BashStep(
                build_migration_send_receive_command(
                    f"{src_prefix}/{dataset}",
                    f"{dest_prefix}/{dataset}",
                    snap_bare,
                    rate_limit=rate_limit,
                ),
                f"Migrate {src_prefix}/{dataset} -> {dest_prefix}/{dataset}",
                is_rsync=False,
                fatal=True,
            )
        )
    for dataset in datasets:
        steps.append(_build_verify_step(src_prefix, dest_prefix, dataset))
    return steps


def _catchup_steps(
    request: MigrationRequest,
    dest_pool: str,
    dest_namespace: str = "",
) -> list[BashStep]:
    """Cutover snapshot + per-dataset incremental catch-up steps.

    The source pool is still imported at this point, so the recursive cutover
    snapshot captures every write made since the migration snapshot, and one
    short ``zfs send -Rw -I`` incremental per dataset (from the migration
    snapshot to the cutover snapshot) carries them — intermediary snapshots
    included — into the same destination the copy phase used, all before any
    destructive cutover step.
    """
    src = request.source_pool
    dest_prefix = f"{dest_pool}/{dest_namespace}" if dest_namespace else dest_pool
    steps = [
        BashStep(
            build_recursive_snapshot_command(src, request.cutover_snap_bare),
            f"Cutover snapshot pool {src} (catch-up changes since the copy)",
            is_rsync=False,
            fatal=True,
        )
    ]
    for dataset in request.datasets:
        steps.append(
            BashStep(
                build_migration_send_receive_command(
                    f"{src}/{dataset}",
                    f"{dest_prefix}/{dataset}",
                    request.cutover_snap_bare,
                    rate_limit=request.rate_limit,
                    from_snap=request.snap_bare,
                ),
                f"Catch-up {src}/{dataset} -> {dest_prefix}/{dataset}",
                is_rsync=False,
                fatal=True,
            )
        )
    return steps


def _replay_props_steps(request: MigrationRequest) -> list[BashStep]:
    """Build the `zpool set` steps that replay non-default pool properties.

    The steps run right after the migrated pool is imported under the source
    pool's name, so the properties land on the final pool identity. Each is
    non-fatal: by then the data is already migrated, so a property the
    running zfs build rejects (or a value it refuses) is logged and skipped
    rather than failing the cutover.
    """
    return [
        BashStep(
            build_pool_set_command(request.source_pool, prop, value),
            f"Reapply pool property {prop}={value} on {request.source_pool}",
            is_rsync=False,
            fatal=False,
        )
        for prop, value in request.replay_pool_props
    ]


def build_migration_steps(
    request: MigrationRequest,
) -> tuple[list[BashStep], list[BashStep], list[BashStep]]:
    """Build the (copy, catchup, destructive) step lists for one request.

    The copy phase ends with a fatal capture of the source pool's snapshot
    holds: holds never travel in send streams, and in holding mode the
    source pool (holds included) is destroyed, so the captured TSV is the
    only record of them. The catchup phase takes a snapshot of the still-
    imported source pool plus one short incremental per dataset (from the
    migration snapshot to the cutover snapshot), so writes made while the
    copy ran are migrated before anything destructive happens. The
    destructive phase runs only after the wizard verifies the pool is
    quiesced from the cutover snapshot onward and the user confirms the
    disruption; it exports the source pool (the only export — the holding
    pool is never exported) and swaps in the migrated pool. The holds are
    reapplied as the last destructive step, after the migrated pool has
    been imported under the source pool's name (so the captured
    ``<pool>/<dataset>@<snap>`` paths match verbatim and the copy-back
    receives never meet a held snapshot). Between the import-rename and
    the holds reapply, one non-fatal ``zpool set`` step per checked
    non-default pool property replays the origin's local settings
    (comment, compatibility, …) that the profile system cannot carry at
    create time.
    """
    datasets = list(request.datasets)
    if request.mode == MIGRATE_NEW_DISKS:
        copy = _copy_steps(
            request.source_pool,
            request.temp_pool,
            datasets,
            request.snap_bare,
            rate_limit=request.rate_limit,
        )
        # The temp pool must exist before the first receive; create it from
        # the selected disks right after the migration snapshot, carrying the
        # profile's blocksize and properties (blocksize is creation-only).
        copy.insert(
            1,
            BashStep(
                build_create_pool_command(
                    request.temp_pool,
                    request.new_pool_topology,
                    list(request.new_pool_by_id),
                    ashift=request.new_pool_ashift,
                    options=list(request.new_pool_fs_options),
                    pool_options=list(request.new_pool_options),
                ),
                f"Create new pool {request.temp_pool} "
                f"({request.new_pool_topology}) on the selected disks",
                is_rsync=False,
                fatal=True,
            ),
        )
        copy.append(
            BashStep(
                build_capture_holds_command(request.source_pool, request.holds_file),
                f"Capture snapshot holds on {request.source_pool} to {request.holds_file}",
                is_rsync=False,
                fatal=True,
            )
        )
        catchup = _catchup_steps(request, request.temp_pool)
        destructive = [
            BashStep(
                build_pool_export_command(request.source_pool),
                f"Export source pool {request.source_pool}",
                is_rsync=False,
                fatal=True,
            ),
            BashStep(
                build_pool_import_rename_command(request.temp_pool, request.source_pool),
                f"Import {request.temp_pool} as {request.source_pool}",
                is_rsync=False,
                fatal=True,
            ),
        ]
        destructive += _replay_props_steps(request)
        destructive += [
            BashStep(
                build_apply_holds_command(request.source_pool, request.holds_file),
                f"Reapply captured snapshot holds to {request.source_pool} "
                f"from {request.holds_file}",
                is_rsync=False,
                fatal=True,
            ),
            BashStep(
                ["rm", "-f", request.holds_file],
                f"Remove captured holds file {request.holds_file}",
                is_rsync=False,
                fatal=False,
            ),
        ]
        return copy, catchup, destructive

    # Holding-pool mode: copy out, then rebuild on the freed disks and swap.
    # Copies live in a reserved namespace on the holding pool so they cannot
    # collide with backup/offsite copies of the same datasets.
    namespace = holding_migration_namespace(request.source_pool)
    copy = _copy_steps(
        request.source_pool,
        request.holding_pool,
        datasets,
        request.snap_bare,
        rate_limit=request.rate_limit,
        dest_namespace=namespace,
    )
    copy.append(
        BashStep(
            build_capture_holds_command(request.source_pool, request.holds_file),
            f"Capture snapshot holds on {request.source_pool} to {request.holds_file}",
            is_rsync=False,
            fatal=True,
        )
    )
    # Held snapshots cannot be destroyed, so the source pool's holds must be
    # released after capture and before zpool destroy. The catchup phase
    # takes the snapshot + incrementals into the holding namespace, so the
    # copy phase's snapshot is not the last word on the source pool's data.
    catchup = _catchup_steps(request, request.holding_pool, namespace)
    destructive = [
        BashStep(
            build_pool_export_command(request.source_pool),
            f"Export source pool {request.source_pool}",
            is_rsync=False,
            fatal=True,
        ),
        BashStep(
            build_release_holds_command(request.source_pool),
            f"Release all snapshot holds on {request.source_pool} "
            f"(captured in {request.holds_file})",
            is_rsync=False,
            fatal=True,
        ),
        BashStep(
            build_pool_destroy_command(request.source_pool),
            f"Destroy source pool {request.source_pool}",
            is_rsync=False,
            fatal=True,
        ),
        BashStep(
            build_create_pool_command(
                request.temp_pool,
                request.new_pool_topology,
                list(request.new_pool_by_id),
                ashift=request.new_pool_ashift,
                options=list(request.new_pool_fs_options),
                pool_options=list(request.new_pool_options),
            ),
            f"Create rebuilt pool {request.temp_pool} "
            f"({request.new_pool_topology}) on the freed disks",
            is_rsync=False,
            fatal=True,
        ),
    ]
    # The cutover snapshot already exists in the holding-pool namespace
    # (received with the catch-up incremental, intermediary snapshots
    # included), so copy-back skips the snapshot step and sends the cutover
    # snapshot — a -R full send of the migration snapshot would omit it and
    # lose everything the catch-up carried.
    destructive += _copy_steps(
        request.holding_pool,
        request.temp_pool,
        datasets,
        request.cutover_snap_bare,
        rate_limit=request.rate_limit,
        src_namespace=namespace,
    )[1:]
    destructive += [
        BashStep(
            build_pool_import_rename_command(request.temp_pool, request.source_pool),
            f"Import {request.temp_pool} as {request.source_pool}",
            is_rsync=False,
            fatal=True,
        ),
    ]
    destructive += _replay_props_steps(request)
    destructive += [
        BashStep(
            build_apply_holds_command(request.source_pool, request.holds_file),
            f"Reapply captured snapshot holds to {request.source_pool} from {request.holds_file}",
            is_rsync=False,
            fatal=True,
        ),
        BashStep(
            build_destroy_dataset_command(f"{request.holding_pool}/{namespace}"),
            f"Remove migration namespace {request.holding_pool}/{namespace}",
            is_rsync=False,
            fatal=True,
        ),
        BashStep(
            ["rm", "-f", request.holds_file],
            f"Remove captured holds file {request.holds_file}",
            is_rsync=False,
            fatal=False,
        ),
    ]
    return copy, catchup, destructive


# ---------------------------------------------------------------------------
# Migrate Pool dialog
# ---------------------------------------------------------------------------


def _on_mode_toggled(radio, mode: str, state: _MigrateState, on_change) -> None:
    active = radio.get_active()
    if isinstance(active, bool) and not active:
        return  # deactivation signal from the previously selected radio
    state.mode = mode
    on_change()


def _on_scope_toggled(radio, scope: str, state: _MigrateState, on_change) -> None:
    active = radio.get_active()
    if isinstance(active, bool) and not active:
        return  # deactivation signal from the previously selected radio
    state.scope = scope
    on_change()


def _on_rate_limit_changed(entry, state: _MigrateState, on_change) -> None:
    text = entry.get_text()
    state.rate_limit = text if isinstance(text, str) else ""
    on_change()


def _on_profile_combo_changed(combo, state: _MigrateState, on_change) -> None:
    text = combo_text(combo)
    if text:
        state.profile_name = text
    # A fresh profile re-applies its own blocksize choice; only an explicit
    # blocksize edit by the user survives a profile switch.
    state.blocksize_user_set = False
    on_change()


def _on_blocksize_combo_changed(combo, state: _MigrateState, on_change) -> None:
    text = combo_text(combo)
    if not text:
        return
    if not state.blocksize_syncing:
        state.blocksize_user_set = True
    state.ashift = (
        None if text == _BLOCKSIZE_AUTO_LABEL else ASHIFT_BY_LABEL.get(text, state.ashift)
    )
    if not state.blocksize_syncing:
        on_change()


def _on_replay_prop_toggled(check, prop: str, state: _MigrateState, on_change) -> None:
    """Track one replay checkbox: checked properties travel, unchecked drop."""
    active = check.get_active()
    if not isinstance(active, bool):
        return
    if active:
        state.replay_selection.add(prop)
    else:
        state.replay_selection.discard(prop)
    on_change()


def show_migrate_dialog(
    app, state: _MigrateState
) -> MigrationRequest | DatasetMigrationRequest | None:
    """Run the Migrate dialog: the pool scope, or the Datasets scope.

    A scope choice at the top switches between the pool scope (the dialog
    as it was: a pool copied to new disks or via a holding pool) and the
    Datasets scope (selected datasets rewritten with a dataset profile;
    ``dataset_migrate_dialogs``). Returns a ``MigrationRequest`` or a
    ``DatasetMigrationRequest`` when the user confirms, or ``None`` when
    the dialog is cancelled.
    """
    dialog, content = create_scrolled_dialog(
        "Migrate",
        app,
        [(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL)],
        size=(860, 760),
    )
    migrate_btn = dialog.add_button("Migrate", _RESPONSE_MIGRATE)
    migrate_btn._action_tooltip = (
        "Run the copy phase of the migration — the destructive cutover asks "
        "for a second typed confirmation"
    )
    migrate_btn.set_tooltip_text(migrate_btn._action_tooltip)

    caption = Gtk.Label()
    caption.set_halign(Gtk.Align.START)
    caption.set_line_wrap(True)
    caption.set_text(
        "Copy a pool to new disks (or via a holding pool) to change its "
        "topology, then swap — or rewrite selected datasets so a dataset "
        "profile applies to their data. Use this when ZFS cannot make the "
        "change in place (a pool's layout or blocksize, a dataset's block size)."
    )
    content.pack_start(caption, False, False, 0)

    pool_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    pool_label = Gtk.Label(label="Source pool:")
    pool_label.set_halign(Gtk.Align.END)
    pool_row.pack_start(pool_label, False, False, 0)
    pool_combo = Gtk.ComboBoxText()
    for pool_name in state.pools:
        pool_combo.append_text(pool_name)
    pool_combo.set_active(
        state.pools.index(state.pool_name) if state.pool_name in state.pools else 0
    )
    pool_combo.set_hexpand(True)
    pool_combo.set_tooltip_text(
        "Pool to migrate — every dataset below it is copied, and the pool is swapped at cutover"
    )
    pool_row.pack_start(pool_combo, True, True, 0)
    content.pack_start(pool_row, False, False, 0)

    # The scope choice: the pool wizard as it was, or the Datasets scope.
    scope_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    scope_label = Gtk.Label(label="What to migrate:")
    scope_label.set_halign(Gtk.Align.END)
    scope_row.pack_start(scope_label, False, False, 0)
    pool_scope_radio = Gtk.RadioButton(label="Whole pool")
    pool_scope_radio.set_tooltip_text(
        "Every dataset on the pool, copied to new disks or via a holding pool"
    )
    dataset_scope_radio = Gtk.RadioButton.new_from_widget(pool_scope_radio)
    dataset_scope_radio.set_label("Selected datasets")
    dataset_scope_radio.set_tooltip_text(
        "Rewrite ticked datasets so a dataset profile applies to their data "
        "(a new block size or compression goes into every block)"
    )
    for radio in (pool_scope_radio, dataset_scope_radio):
        radio.set_halign(Gtk.Align.START)
        scope_row.pack_start(radio, False, False, 0)
    content.pack_start(scope_row, False, False, 0)

    # Everything of the pool scope packs into pool_box, so the scope switch
    # hides it as a unit; from here on ``content`` names that box.
    pool_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    content.pack_start(pool_box, False, False, 0)
    scope_content = content
    content = pool_box

    mode_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    mode_group = None
    mode_radios = {}
    for mode, label_text in (
        (
            MIGRATE_NEW_DISKS,
            "New disks — build a new pool from selected disks, then swap",
        ),
        (
            MIGRATE_HOLDING_POOL,
            "Holding pool — copy via another imported pool with enough space",
        ),
    ):
        if mode_group is None:
            radio = Gtk.RadioButton(label=label_text)
            mode_group = radio
        else:
            radio = Gtk.RadioButton.new_from_widget(mode_group)
            radio.set_label(label_text)
        radio.set_halign(Gtk.Align.START)
        if mode == MIGRATE_NEW_DISKS:
            radio.set_tooltip_text(
                "Build a new pool on disks you select, copy to it, then swap "
                "it in under the source pool's name"
            )
        else:
            radio.set_tooltip_text(
                "Copy to another imported pool first, destroy and rebuild the "
                "source pool on freed disks, then copy back and swap"
            )
        mode_box.pack_start(radio, False, False, 0)
        mode_radios[mode] = radio
    content.pack_start(mode_box, False, False, 0)

    new_disks_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    content.pack_start(new_disks_box, False, False, 0)

    topology_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    topology_label = Gtk.Label(label="Topology for the new / rebuilt pool:")
    topology_label.set_halign(Gtk.Align.START)
    topology_box.pack_start(topology_label, False, False, 0)
    radio_stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    topology_box.pack_start(radio_stack, False, False, 0)
    group = None
    topology_radios = []
    for name, spec in TOPOLOGIES.items():
        label_text = f"{name} (minimum {spec.min_disks} disks)"
        if group is None:
            radio = Gtk.RadioButton(label=label_text)
            group = radio
        else:
            radio = Gtk.RadioButton.new_from_widget(group)
            radio.set_label(label_text)
        radio.set_halign(Gtk.Align.START)
        radio.set_tooltip_text(_TOPOLOGY_RADIO_TOOLTIPS[name])
        radio_stack.pack_start(radio, False, False, 0)
        topology_radios.append((radio, name))
    content.pack_start(topology_box, False, False, 0)

    settings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    profile_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    profile_label = Gtk.Label(label="Pool profile:")
    profile_label.set_halign(Gtk.Align.END)
    profile_row.pack_start(profile_label, False, False, 0)
    profile_combo = Gtk.ComboBoxText()
    profile_combo.append_text(MATCH_ORIGIN_PROFILE)
    for profile_name in state.pool_profiles:
        profile_combo.append_text(profile_name)
    profile_combo.set_active(0)
    profile_combo.set_hexpand(True)
    profile_combo.set_tooltip_text(
        "Settings for the new/rebuilt pool: Match origin keeps the source "
        "pool's live blocksize and properties; a named pool profile overrides "
        "them"
    )
    profile_row.pack_start(profile_combo, True, True, 0)
    settings_box.pack_start(profile_row, False, False, 0)
    profile_desc = Gtk.Label()
    profile_desc.set_halign(Gtk.Align.START)
    profile_desc.set_line_wrap(True)
    settings_box.pack_start(profile_desc, False, False, 0)
    blocksize_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    blocksize_label = Gtk.Label(label="Pool blocksize:")
    blocksize_label.set_halign(Gtk.Align.END)
    blocksize_row.pack_start(blocksize_label, False, False, 0)
    blocksize_combo = Gtk.ComboBoxText()
    for blocksize_choice in _MIGRATE_BLOCKSIZE_LABELS:
        blocksize_combo.append_text(blocksize_choice)
    blocksize_combo.set_active(0)
    blocksize_combo.set_hexpand(True)
    blocksize_combo.set_tooltip_text(
        "Physical sector size (ashift) of the new pool — creation-only, so "
        "changing layout is one reason to migrate. Follows the profile until "
        "you edit it"
    )
    blocksize_row.pack_start(blocksize_combo, True, True, 0)
    settings_box.pack_start(blocksize_row, False, False, 0)
    blocksize_hint = Gtk.Label()
    blocksize_hint.set_halign(Gtk.Align.START)
    blocksize_hint.set_line_wrap(True)
    settings_box.pack_start(blocksize_hint, False, False, 0)
    content.pack_start(settings_box, False, False, 0)

    props_frame = Gtk.Frame(label="Non-default pool properties")
    props_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    props_frame.add(props_box)
    props_hint = Gtk.Label()
    props_hint.set_halign(Gtk.Align.START)
    props_hint.set_line_wrap(True)
    props_hint.set_text(
        "These pool properties are set away from their defaults on the "
        "source pool. A checked property is re-applied to the new pool with "
        "zpool set after it is imported under the source pool's name; "
        "uncheck any you do not want to carry over. The values are the "
        "source pool's and cannot be edited here."
    )
    props_box.pack_start(props_hint, False, False, 0)
    content.pack_start(props_frame, False, False, 0)

    def _rebuild_props_section() -> None:
        """Repaint the replay checkboxes for the current source pool."""
        for child in list(props_box.get_children())[1:]:
            props_box.remove(child)
        for prop in sorted(state.origin_pool_props):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            check = Gtk.CheckButton()
            check.set_active(prop in state.replay_selection)
            check.set_tooltip_text(
                f"Checked: {prop}={state.origin_pool_props[prop]} is reapplied "
                "with zpool set after the migrated pool is imported; uncheck "
                "to leave it at the new pool's default"
            )
            check.connect("toggled", _on_replay_prop_toggled, prop, state, _refresh)
            value_label = Gtk.Label(label=f"{prop} = {state.origin_pool_props[prop]}")
            value_label.set_halign(Gtk.Align.START)
            value_label.set_line_wrap(True)
            row.pack_start(check, False, False, 0)
            row.pack_start(value_label, True, True, 0)
            props_box.pack_start(row, False, False, 0)
        props_frame.set_visible(bool(state.origin_pool_props))
        props_box.show_all()

    holding_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    holding_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    holding_label = Gtk.Label(label="Holding pool:")
    holding_label.set_halign(Gtk.Align.END)
    holding_row.pack_start(holding_label, False, False, 0)
    holding_combo = Gtk.ComboBoxText()
    holding_combo.set_hexpand(True)
    holding_combo.set_tooltip_text(
        "Other imported pool that receives the data first — needs free space "
        "at least equal to the source pool's allocated data"
    )
    holding_row.pack_start(holding_combo, True, True, 0)
    holding_box.pack_start(holding_row, False, False, 0)
    holding_hint = Gtk.Label()
    holding_hint.set_halign(Gtk.Align.START)
    holding_hint.set_line_wrap(True)
    holding_hint.set_text(
        "All data is copied to the holding pool first; the source pool is "
        "then destroyed and rebuilt with the topology chosen above — from its "
        "own freed disks and any additional disks you select below — before "
        "the data is copied back. The holding pool needs free space at "
        "least equal to the source pool's allocated data."
    )
    holding_box.pack_start(holding_hint, False, False, 0)
    holding_picker_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    holding_box.pack_start(holding_picker_box, False, False, 0)
    content.pack_start(holding_box, False, False, 0)

    holding_picker_state = _HoldingPickerState(eligibility=[])
    holding_picker_page = None

    def _rebuild_holding_picker() -> None:
        """Repaint the rebuild-disk picker for the current source pool.

        Source *data* members are pre-checked (the user may uncheck them);
        former infra-vdev members start unchecked so they cannot silently
        join the data vdevs. Unused disks the user checked keep their state
        across source-pool changes.
        """
        nonlocal holding_picker_page

        def _on_holding_toggled():
            state.holding_selected = list(holding_picker_state.selected)
            _refresh()

        if holding_picker_page is not None:
            holding_picker_box.remove(holding_picker_page)
        rows = _holding_picker_rows(state)
        row_keys = {row.disk.by_id or row.disk.path for row in rows}
        # Drop rows that no longer exist (stale members of a previous source
        # pool) so they cannot leak into the rebuild set as extras.
        state.holding_selected = [
            disk for disk in state.holding_selected if (disk.by_id or disk.path) in row_keys
        ]
        data_member_keys = {
            disk.by_id or disk.path for disk in _source_pool_data_member_disks(state)
        }
        previous_keys = {disk.by_id or disk.path for disk in state.holding_selected}
        preselect = data_member_keys | (previous_keys - data_member_keys)
        holding_picker_state.eligibility = rows
        holding_picker_state.selected = [
            row.disk for row in rows if (row.disk.by_id or row.disk.path) in preselect
        ]
        # The displayed selection is authoritative: keep dialog state in sync
        # even when the user never touches the picker (all data members checked).
        state.holding_selected = list(holding_picker_state.selected)
        holding_picker_page = _build_disk_picker(
            holding_picker_state,
            _on_holding_toggled,
            "Disks for the rebuilt pool — source data members (freed by the "
            "cutover destroy) are pre-selected; former infra-vdev members "
            "start unchecked (tick one only to add it to the data vdevs). "
            "Add any eligible unused disks. Disks left unselected simply "
            "stay free.",
            rows=rows,
            preselect=preselect,
        )
        holding_picker_box.pack_start(holding_picker_page, False, False, 0)
        holding_picker_box.show_all()

    rate_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    rate_label = Gtk.Label(label="Bandwidth limit (optional rate e.g. 100m; blank = unlimited):")
    rate_label.set_halign(Gtk.Align.END)
    rate_row.pack_start(rate_label, False, False, 0)
    rate_entry = Gtk.Entry()
    rate_entry.set_hexpand(True)
    rate_entry.set_tooltip_text(
        "Optional cap on copy bandwidth, e.g. 100m or 64KiB — the effective cap is "
        "the minimum of this limit and the limits of any involved disk enclosures"
    )
    rate_row.pack_start(rate_entry, True, True, 0)
    content.pack_start(rate_row, False, False, 0)

    plan_label = Gtk.Label(label="Steps that will run:")
    plan_label.set_halign(Gtk.Align.START)
    content.pack_start(plan_label, False, False, 0)
    plan_buf = Gtk.TextBuffer()
    plan_tv = Gtk.TextView(buffer=plan_buf)
    plan_tv.set_editable(False)
    plan_tv.set_cursor_visible(False)
    plan_tv.set_monospace(True)
    plan_sw = Gtk.ScrolledWindow()
    plan_sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    plan_sw.set_min_content_height(120)
    plan_sw.add(plan_tv)
    content.pack_start(plan_sw, False, False, 0)

    warnings_label = Gtk.Label()
    warnings_label.set_halign(Gtk.Align.START)
    warnings_label.set_line_wrap(True)
    content.pack_start(warnings_label, False, False, 0)

    typed_hint = Gtk.Label()
    typed_hint.set_halign(Gtk.Align.START)
    typed_hint.set_line_wrap(True)
    content.pack_start(typed_hint, False, False, 0)
    typed_entry = Gtk.Entry()
    typed_entry.set_hexpand(True)
    typed_entry.set_tooltip_text(
        "Safety confirmation: type the source pool's name exactly — Migrate "
        "stays disabled until it matches"
    )
    content.pack_start(typed_entry, False, False, 0)

    def _populate_holding_combo() -> None:
        holding_combo.remove_all()
        candidates = _holding_candidates(state)
        for pool_name in candidates:
            holding_combo.append_text(pool_name)
        if state.holding_pool in candidates:
            holding_combo.set_active(candidates.index(state.holding_pool))
        elif candidates:
            state.holding_pool = candidates[0]
            holding_combo.set_active(0)
        else:
            state.holding_pool = ""

    def _refresh() -> None:
        on_datasets = state.scope == SCOPE_DATASETS
        pool_box.set_visible(not on_datasets)
        dataset_scope.box.set_visible(on_datasets)
        if on_datasets:
            # The Datasets scope owns the review and the Migrate button.
            dataset_scope.refresh()
            return
        new_disks_box.set_visible(state.mode == MIGRATE_NEW_DISKS)
        holding_box.set_visible(state.mode == MIGRATE_HOLDING_POOL)
        problems = _migrate_problems(state)
        lines = _plan_lines(state)
        if lines:
            plan_buf.set_text("\n".join(f"{index + 1}. {line}" for index, line in enumerate(lines)))
        else:
            plan_buf.set_text("(select a source pool)")
        warnings = _migrate_warnings(state)
        if warnings:
            warnings_label.set_text(
                "Warnings:\n" + "\n".join(f"• {warning}" for warning in warnings)
            )
        else:
            warnings_label.set_text("")
        # New-pool settings: probe the candidate disks once each, then follow
        # the chosen profile's blocksize (unless the user overrode it).
        repository = app.ctx.zfs_repository
        for disk in _candidate_disks(state):
            if disk.path not in state.label_ashifts:
                state.label_ashifts[disk.path] = _probe_label_ashift(repository, disk.path)
        profile = _resolve_pool_profile(state)
        recommended = _recommended_blocksize(state)
        if recommended is not None:
            blocksize_hint.set_text(
                "Recommended pool blocksize for these disks: "
                f"{blocksize_label_for_ashift(recommended)}"
            )
        else:
            blocksize_hint.set_text("Recommended pool blocksize: select the disks for the new pool")
        if not state.blocksize_user_set:
            target = _target_blocksize(state)
            if target is None:
                state.blocksize_syncing = True
                try:
                    blocksize_combo.set_active(0)
                finally:
                    state.blocksize_syncing = False
            else:
                target_label = blocksize_label_for_ashift(target)
                if target_label in _MIGRATE_BLOCKSIZE_LABELS:
                    state.blocksize_syncing = True
                    try:
                        blocksize_combo.set_active(_MIGRATE_BLOCKSIZE_LABELS.index(target_label))
                    finally:
                        state.blocksize_syncing = False
            # Adopt the resolved value even without a combo entry (ashift
            # 14+), so state.ashift cannot go stale.
            state.ashift = target
        profile_desc.set_text(profile.get("description", ""))
        typed_hint.set_text(f"Type the pool name '{state.pool_name}' exactly to enable Migrate.")
        migrate_btn.set_sensitive(not problems)
        set_action_tooltip(migrate_btn, problems[0] if problems else None)

    # GTK emits "toggled" from set_active during construction; connect only
    # after the initial state is set or the handlers run before the refresh
    # closure exists (NameError on the enclosing scope's free variable).
    new_disks_box.pack_start(
        _build_disk_picker(
            state,
            _refresh,
            "Select the disks for the new pool. Disks already in any pool or "
            "otherwise unusable are greyed out.",
        ),
        False,
        False,
        0,
    )
    for mode, radio in mode_radios.items():
        if mode == state.mode:
            radio.set_active(True)
        radio.connect("toggled", _on_mode_toggled, mode, state, _refresh)
    for radio, name in topology_radios:
        if name == state.topology:
            radio.set_active(True)
        radio.connect("toggled", _on_topology_toggled, name, state, _refresh)
    typed_entry.connect("changed", _on_typed_changed, state, _refresh)
    rate_entry.connect("changed", _on_rate_limit_changed, state, _refresh)
    profile_combo.connect("changed", _on_profile_combo_changed, state, _refresh)
    blocksize_combo.connect("changed", _on_blocksize_combo_changed, state, _refresh)

    dataset_scope = build_dataset_scope(app, state, migrate_btn, lambda: _refresh())
    scope_content.pack_start(dataset_scope.box, False, False, 0)
    for radio, scope in ((pool_scope_radio, SCOPE_POOL), (dataset_scope_radio, SCOPE_DATASETS)):
        if scope == state.scope:
            radio.set_active(True)
        radio.connect("toggled", _on_scope_toggled, scope, state, _refresh)

    def _on_source_changed(combo):
        text = combo_text(combo)
        if text:
            state.pool_name = text
        if state.holding_pool == state.pool_name:
            state.holding_pool = ""
        # A different origin pool re-derives everything the new pool defaults
        # to: the Match-origin profile, the topology radio, the blocksize,
        # and the non-default property checkboxes.
        _apply_origin_defaults(state, app.ctx.zfs_repository)
        profile_combo.set_active(0)
        for radio, name in topology_radios:
            if name == state.topology:
                radio.set_active(True)
        _rebuild_props_section()
        _rebuild_holding_picker()
        _refresh()

    _populate_holding_combo()
    pool_combo.connect("changed", _on_source_changed)
    holding_combo.connect("changed", on_combo_changed, "holding_pool", state, _refresh)

    dialog.show_all()
    _rebuild_props_section()
    _rebuild_holding_picker()
    try:
        while True:
            _refresh()
            response = run_dialog(dialog)
            if response in (
                Gtk.ResponseType.CANCEL,
                Gtk.ResponseType.DELETE_EVENT,
                Gtk.ResponseType.CLOSE,
            ):
                return None
            if response == _RESPONSE_MIGRATE:
                if state.scope == SCOPE_DATASETS:
                    dataset_scope.refresh()
                    if dataset_scope.problems:
                        continue
                    return dataset_scope.build_request()
                problems = _migrate_problems(state)
                if problems:
                    continue
                repository = app.ctx.zfs_repository
                blockers = [
                    scrub_blocks_pool_op(pool, repository)
                    for pool in {state.pool_name, _dest_label(state)}
                ]
                blockers = [blocker for blocker in blockers if blocker]
                if blockers:
                    _show_info_dialog(dialog, blockers[0])
                    continue
                return build_request(state)
    finally:
        dialog.destroy()


def _show_cutover_confirm(app, request: MigrationRequest) -> bool:
    """Typed-confirmation gate before the catch-up phase of the cutover."""
    dialog = create_dialog(
        "Confirm Cutover",
        app,
        [(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL)],
        size=(640, 320),
    )
    ok_btn = dialog.add_button("Cut Over", _RESPONSE_MIGRATE)
    ok_btn.set_tooltip_text(
        "Take the catch-up snapshot and send the final incrementals — the "
        "destructive steps run only after the pool is verified quiesced"
    )
    content = dialog.get_content_area()
    text = Gtk.Label()
    text.set_halign(Gtk.Align.START)
    text.set_line_wrap(True)
    text.set_text(
        f"The copy phase finished. Cutover now takes a final catch-up "
        f"snapshot of pool '{request.source_pool}' — carrying over every "
        f"change made since the copy began — and sends the short "
        f"incrementals. No disruptive step runs yet: the wizard first "
        f"verifies the pool is quiesced from that snapshot onward and then "
        f"asks again before the export.\n\n"
        f"Stop every VM and unmount every share that uses "
        f"'{request.source_pool}' now, so the verification can pass on the "
        f"first try; writes made after that snapshot are lost (the window "
        f"is seconds)."
    )
    content.pack_start(text, False, False, 0)
    entry = Gtk.Entry()
    entry.set_hexpand(True)
    entry.set_tooltip_text(
        "Safety confirmation: type the source pool's name exactly — Cut Over "
        "stays disabled until it matches"
    )
    content.pack_start(entry, False, False, 0)

    def _entry_text() -> str:
        value = entry.get_text()
        return value if isinstance(value, str) else ""

    dialog.show_all()
    try:
        while True:
            ok_btn.set_sensitive(_entry_text() == request.source_pool)
            response = run_dialog(dialog)
            if response in (
                Gtk.ResponseType.CANCEL,
                Gtk.ResponseType.DELETE_EVENT,
                Gtk.ResponseType.CLOSE,
            ):
                return False
            if response == _RESPONSE_MIGRATE and _entry_text() == request.source_pool:
                return True
    finally:
        dialog.destroy()


def _written_since(repository, request: MigrationRequest) -> dict[str, int | None]:
    """Return per-dataset bytes written since the cutover snapshot.

    The quiesce oracle: any nonzero value means a writer is still active
    and the destructive phase must not start. The cutover snapshot is
    recursive, so every dataset present at snapshot time reports a value;
    None (no such snapshot on the dataset) is not a writer.
    """
    return repository.datasets_written_since(request.source_pool, request.cutover_snap_bare)


def _quiesce_writers(written: dict[str, int | None]) -> list[tuple[str, int]]:
    """Return (dataset, bytes) pairs for datasets written since the snapshot."""
    return [(name, value) for name, value in sorted(written.items()) if value]


def _show_quiesce_refusal(app, request: MigrationRequest, writers) -> str:
    """Refuse the destructive phase while datasets are still being written.

    Returns ``"recheck"`` when the user chooses Re-check (the caller re-
    queries and re-evaluates) or ``"defer"`` when the user defers the
    cutover (state preserved, rerun Migrate Pool to finish).
    """
    dialog = create_dialog(
        "Pool is not quiesced",
        app,
        [],
        size=(640, 360),
    )
    defer_btn = dialog.add_button("Defer Cutover", Gtk.ResponseType.CANCEL)
    defer_btn.set_tooltip_text(
        "Keep the migration snapshot and copies in place; rerun Migrate Pool "
        "to finish after the writers are stopped"
    )
    recheck_btn = dialog.add_button("Re-check", _RESPONSE_MIGRATE)
    recheck_btn.set_tooltip_text("Query written@cutover again after stopping the writers")
    content = dialog.get_content_area()
    lines = "\n".join(f"• {name}: {format_bytes(amount)}" for name, amount in writers)
    text = Gtk.Label()
    text.set_halign(Gtk.Align.START)
    text.set_line_wrap(True)
    text.set_text(
        f"Pool '{request.source_pool}' is not quiesced — these datasets were "
        f"written after the cutover snapshot:\n\n{lines}\n\n"
        "The destructive steps cannot run: writes made after that snapshot "
        "would be lost. Stop every writer (VMs, shares, jobs), then re-check."
    )
    content.pack_start(text, False, False, 0)
    dialog.show_all()
    try:
        response = run_dialog(dialog)
    finally:
        dialog.destroy()
    return "recheck" if response == _RESPONSE_MIGRATE else "defer"


def _show_disruptive_confirm(
    app,
    request: MigrationRequest,
    destructive_steps: list[BashStep],
) -> bool:
    """Explicit gate before the disruptive steps (downtime begins).

    Lists the destructive steps verbatim so the user sees exactly what is
    about to run, and states that the pool is verified quiesced. Returns
    True to proceed; False defers the cutover with state preserved.
    """
    dialog = create_dialog(
        "Disruptive steps follow",
        app,
        [(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL)],
        size=(640, 420),
    )
    proceed_btn = dialog.add_button("Proceed", _RESPONSE_MIGRATE)
    proceed_btn.set_tooltip_text(
        "Run the listed steps now — the source pool goes offline until the swap completes"
    )
    content = dialog.get_content_area()
    intro = Gtk.Label()
    intro.set_halign(Gtk.Align.START)
    intro.set_line_wrap(True)
    intro.set_text(
        f"Pool '{request.source_pool}' is verified quiesced — no dataset has "
        f"been written since the cutover snapshot. Every remaining step is "
        f"disruptive: downtime begins now and lasts until the rebuilt pool "
        f"is imported under the source pool's name.\n\n"
        "Steps that will run:"
    )
    content.pack_start(intro, False, False, 0)
    steps_buf = Gtk.TextBuffer()
    steps_buf.set_text(
        "\n".join(f"{i}. {step.description}" for i, step in enumerate(destructive_steps, 1))
    )
    steps_tv = Gtk.TextView(buffer=steps_buf)
    steps_tv.set_editable(False)
    steps_tv.set_cursor_visible(False)
    steps_tv.set_monospace(True)
    steps_sw = Gtk.ScrolledWindow()
    steps_sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    steps_sw.set_min_content_height(120)
    steps_sw.add(steps_tv)
    content.pack_start(steps_sw, True, True, 0)
    dialog.show_all()
    try:
        response = run_dialog(dialog)
    finally:
        dialog.destroy()
    return response == _RESPONSE_MIGRATE


def _prepare_pool_export(app, repository, pool: str) -> bool:
    """Unmount and verify the pool so its export cannot hit a holder.

    Proactive reuse of the Pools-page export machinery: collect blockers,
    unmount every mounted filesystem that has no busy processes or active
    shares, then re-collect. Returns True when the pool is unmounted and
    blocker-free; False shows the blocker dialog (the cutover defers —
    nothing destructive has run).
    """
    blockers = _collect_export_blockers(repository, pool)
    if blockers:
        all_ok, error = _unmount_pool_filesystems(repository, pool, blockers)
        if not all_ok:
            log_msg(f"WARN: Migrate cutover could not unmount '{pool}': {error}")
            _show_export_blockers_dialog(
                app, pool, _collect_export_blockers(repository, pool), error=error
            )
            return False
        log_msg(f"INFO: Unmounted '{pool}' filesystems for the migration export")
        blockers = _collect_export_blockers(repository, pool)
    if blockers:
        log_msg(
            f"WARN: Migrate cutover deferred for '{pool}': {len(blockers)} export blocker(s) remain"
        )
        _show_export_blockers_dialog(app, pool, blockers)
        return False
    return True


def _show_running_vms_warning(app, source_pool: str, running: dict[str, list[str]]) -> bool:
    """Yes/No gate when VMs are still running on the source pool's zvols.

    Returns True when the user chooses to continue anyway; False (or a
    cancelled dialog) defers the cutover, exactly like declining the typed
    confirmation.
    """
    dialog = create_dialog(
        "Running VMs on source pool",
        app,
        [(Gtk.STOCK_NO, Gtk.ResponseType.NO)],
        size=(640, 360),
    )
    continue_btn = dialog.add_button("Continue", Gtk.ResponseType.YES)
    continue_btn.set_tooltip_text(
        "Proceed with the cutover even though the listed VMs are still "
        "running — writes they make after the cutover snapshot are lost"
    )
    content = dialog.get_content_area()
    lines = "\n".join(f"• VM {vmid}: {', '.join(zvols)}" for vmid, zvols in sorted(running.items()))
    text = Gtk.Label()
    text.set_halign(Gtk.Align.START)
    text.set_line_wrap(True)
    text.set_text(
        f"These VMs are still running on pool '{source_pool}':\n\n"
        f"{lines}\n\n"
        "Stop them before the cutover — the pool must be quiesced from the "
        "cutover snapshot onward, and writes after that snapshot are lost. "
        "Continue anyway?"
    )
    content.pack_start(text, False, False, 0)
    dialog.show_all()
    try:
        response = run_dialog(dialog)
    finally:
        dialog.destroy()
    return response == Gtk.ResponseType.YES


def _vm_running_check_mode() -> tuple[bool, str]:
    """Return ``(two_node, compute_host)``: where a VM's status is asked.

    An unreadable node configuration reads as single-node: the status check
    then runs locally, and its own failure is what gets reported.
    """
    try:
        two_node = node_config.is_two_node()
        compute_host = node_config.load_node_config().get("compute_host") or ""
    except Exception as exc:  # pragma: no cover - defensive
        log_msg(f"WARN: Could not read the node configuration: {exc}")
        return False, ""
    return two_node, compute_host


def _vm_status(vmid: str, two_node: bool, compute_host: str) -> str | None:
    """Return ``qm status <vmid>`` output, or None when it could not be read.

    The status is asked on the compute host in two-node mode, locally
    otherwise. Mirrors ``iscsi_check_vm_running`` (lib/iscsi-lib.sh).
    """
    if two_node:
        if not compute_host:
            log_msg(f"WARN: No compute host configured; skipping the running check for VM {vmid}")
            return None
        argv = [
            "ssh",
            "-o",
            "ConnectTimeout=5",
            "-o",
            "BatchMode=yes",
            f"root@{compute_host}",
            "qm",
            "status",
            vmid,
        ]
    else:
        argv = ["qm", "status", vmid]
    try:
        result = subprocess.run(
            argv, capture_output=True, text=True, errors="replace", check=False, timeout=30
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log_msg(f"WARN: Could not check the status of VM {vmid}: {exc}")
        return None
    return result.stdout or ""


def _vm_config(vmid: str) -> str:
    """Return ``qm config <vmid>`` output, or "" when it could not be read."""
    try:
        cfg = subprocess.run(
            ["qm", "config", vmid],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return cfg.stdout if cfg.returncode == 0 and (cfg.stdout or "").strip() else ""


def _running_candidates(
    vms: dict[str, list[str]], two_node: bool, compute_host: str
) -> dict[str, list[str]]:
    """Return the entries of *vms* whose VM reports ``status: running``."""
    running: dict[str, list[str]] = {}
    for vmid, disks in vms.items():
        status = _vm_status(vmid, two_node, compute_host)
        if status is not None and "status: running" in status:
            running[vmid] = disks
    return running


def _confirm_running_vms(candidates: dict[str, list[str]], two_node: bool) -> dict[str, list[str]]:
    """Keep the disks each running VM really uses, dropping the rest.

    A running VM is matched to disks by what serves them, never by name: in
    two-node mode the volume must be a LIO backstore (the compute host mounts
    it over iSCSI); in single-node mode ``qm config`` must reference it. When
    neither can be read, the VM is kept for every disk, so a real holder is
    never missed.
    """
    if not candidates:
        return {}
    if two_node:
        backstores = _collect_lio_backstores()
        confirmed: dict[str, list[str]] = {}
        for vmid, disks in candidates.items():
            matched = [d for d in disks if f"/dev/zvol/{d}" in backstores] if backstores else disks
            if matched:
                confirmed[vmid] = matched
        return confirmed

    zfspool_map = _load_pve_zfspool_map()
    running: dict[str, list[str]] = {}
    for vmid, disks in candidates.items():
        config_text = _vm_config(vmid)
        if config_text:
            matched = [
                d for d in disks if _vm_config_references_dataset(config_text, d, zfspool_map)
            ]
        else:
            matched = disks
        if matched:
            running[vmid] = matched
    return running


def running_vm_using_volume(volume: str) -> str | None:
    """Return the ID of the VM running on *volume*, or None.

    The same evidence as :func:`_running_vms_on_pool`, for one volume: the
    volume's ``vm-<id>-disk-<n>`` name gives the VM, ``qm status`` says
    whether it runs, and the VM's own attachment confirms it really uses this
    dataset. A volume that is not named like a VM disk is never reported.
    """
    vms = vmids_from_zvols([volume])
    if not vms:
        return None
    two_node, compute_host = _vm_running_check_mode()
    running = _confirm_running_vms(_running_candidates(vms, two_node, compute_host), two_node)
    return next(iter(running), None)


def _running_vms_on_pool(repository, source_pool: str) -> dict[str, list[str]]:
    """Return ``{vmid: zvols}`` for VMs running on *source_pool*'s zvols.

    Mirrors ``iscsi_check_vm_running`` (lib/iscsi-lib.sh): ``qm status`` on
    the compute host in two-node mode, locally in single-node mode. Every
    failure is non-fatal — the VM is skipped with a WARN log — so a broken
    ``qm``/ssh setup never blocks the cutover on its own (the typed
    confirmation and the export itself still gate it).
    """
    try:
        zvols = repository.list_volume_names(source_pool)
    except Exception as exc:  # pragma: no cover - defensive
        log_msg(f"WARN: Could not list zvols of pool '{source_pool}': {exc}")
        return {}
    two_node, compute_host = _vm_running_check_mode()
    candidates = _running_candidates(vmids_from_zvols(zvols), two_node, compute_host)
    return _confirm_running_vms(candidates, two_node)


# ---------------------------------------------------------------------------
# Execution handler (Disks page action)
# ---------------------------------------------------------------------------


def _finish_refresh(app) -> None:
    update_disks_button_sensitivity(app)
    app._disks_inventory_cache.invalidate()
    refresh_disks_page(app)
    on_pools_refresh(app)


def _root_pool_name(repository) -> str | None:
    """Return the pool hosting the root filesystem, or None."""
    try:
        info = repository.list_dataset_info()
    except Exception as exc:  # pragma: no cover - defensive
        log_msg(f"WARN: Could not scan dataset mountpoints: {exc}")
        return None
    for row in info:
        if row.get("mountpoint") == "/":
            return row["name"].split("/")[0]
    return None


def _source_layout_changed(repository, request) -> str | None:
    """Return a reason when the source pool's dataset layout changed, else None.

    Compares the live dataset list against the reviewed plan; datasets
    renamed, added, or removed while the wizard was open invalidate the plan.
    """
    try:
        rows = repository.list_datasets(request.source_pool, depth=1)
    except Exception as exc:  # pragma: no cover - defensive
        return f"could not re-read the dataset list ({exc})"
    current = {row.name for row in rows if row.name and row.name != request.source_pool}
    planned = {f"{request.source_pool}/{name}" for name in request.datasets}
    added = sorted(current - planned)
    removed = sorted(planned - current)
    if not added and not removed:
        return None
    parts = []
    if added:
        parts.append(f"added: {', '.join(added)}")
    if removed:
        parts.append(f"removed: {', '.join(removed)}")
    return "datasets " + "; ".join(parts)


def _discard_holds_file(holds_file: str) -> None:
    """Best-effort removal of a captured-holds TSV (a missing file is fine)."""
    if not holds_file:
        return
    try:
        os.unlink(holds_file)
    except OSError:
        pass


def _log_holds_file_preservation(source_pool: str, holds_file: str) -> None:
    """Log where the captured holds survive a failed/cancelled cutover."""
    log_msg(
        f"INFO: Snapshot holds captured from '{source_pool}' are preserved in "
        f"{holds_file}; once the pool is imported, reapply them with: "
        f"zfsreapplyholds --apply {source_pool} {holds_file}"
    )


def pending_migrations_for(
    repository, pool: str, pools: list[str], holding_pools: list[str]
) -> list[InterruptedMigration]:
    """Return the migrations of source *pool* that did not finish.

    A leftover copy or state file on any pool of *pools* or *holding_pools*
    counts; the datasets concerned are held back from the Datasets scope
    until the migration is finished, discarded, or rolled back.
    """
    dataset_names = sorted(
        name
        for name in pool_dataset_names(repository, pool)
        if name != pool and not is_transient_copy_name(name)
    )
    if not dataset_names:
        return []
    existing: set[str] = set()
    pool_names = sorted(set(pools) | set(holding_pools))
    for pool_name in pool_names:
        existing |= pool_dataset_names(repository, pool_name)
    return find_interrupted_migrations(pool, dataset_names, existing, pool_names)


def _pending_migrations(app, state: _MigrateState) -> list[InterruptedMigration]:
    """Return the migrations of the dialog's source pool that did not finish."""
    return pending_migrations_for(
        app.ctx.zfs_repository, state.pool_name, state.pools, state.holding_pools
    )


def on_datasets_migrate(app) -> None:
    """Open the Migrate dialog on its Datasets scope with the selection ticked.

    Acts only on the selected dataset rows, and all of them must lie in one
    pool — the dialog's source pool. A selection that spans pools is refused,
    so no part of it is dropped silently.
    """
    selected = [
        item["name"]
        for item in get_tree_selection_items(app.datasets_view)
        if item["type"] == "dataset"
    ]
    if not selected:
        log_msg("WARN: Select one or more datasets to migrate")
        return
    pools = sorted({name.split("/", 1)[0] for name in selected})
    if len(pools) > 1:
        log_msg(
            "WARN: Select datasets of one pool; Migrate… works per pool — "
            f"pools selected: {', '.join(pools)}"
        )
        return
    on_migrate(app, preselected_datasets=selected)


def on_migrate(app, preselected_datasets: list[str] | None = None) -> None:
    """Migrate a pool, or rewrite datasets with a dataset profile.

    From the Disks page the dialog opens on its pool scope with the pool
    selected in the page's selector. *preselected_datasets* (the Datasets
    page's selection) opens it on the Datasets scope with those datasets
    ticked, on the pool of the first of them. A migration of the source
    pool that did not finish is offered for recovery before the dialog
    opens.
    """
    if node_config.is_two_node() and not node_config.is_storage_host():
        log_msg("WARN: Pool migration is available only on the storage host")
        return

    repository = app.ctx.zfs_repository
    data = app._disks_inventory_cache.get()
    # Migration sources and holding pools are managed pools (registered AND
    # online); unregistered pools appear solely in the Pool Registry. The
    # eligibility and name-collision checks below still use the FULL
    # topology data — safety must not depend on the display scope.
    pools_all = sorted(managed_display_pool_names(app, data))
    if not pools_all:
        log_msg("WARN: No managed pools to migrate")
        return

    pool_alloc: dict[str, int] = {}
    pool_free: dict[str, int] = {}
    for row in repository.list_pools_full():
        name = row.get("name")
        alloc_text = row.get("alloc")
        free_text = row.get("free")
        if not name or not isinstance(alloc_text, str) or not isinstance(free_text, str):
            continue
        alloc_bytes = parse_zfs_bytes(alloc_text)
        free_bytes = parse_zfs_bytes(free_text)
        if alloc_bytes is not None and free_bytes is not None:
            pool_alloc[name] = alloc_bytes
            pool_free[name] = free_bytes

    datasets_by_pool: dict[str, list[str]] = {}
    for pool_name in pools_all:
        try:
            rows = repository.list_datasets(pool_name, depth=1)
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(f"WARN: Could not list datasets of pool '{pool_name}': {exc}")
            rows = []
        # `zfs list -H` returns full dataset names including the pool prefix;
        # the migration plan composes "<pool>/<dataset>", so store pool-
        # relative names (row.name minus the leading "pool/").
        datasets_by_pool[pool_name] = [
            row.name[len(pool_name) + 1 :] for row in rows if row.name and row.name != pool_name
        ]

    root_pool = _root_pool_name(repository)
    holding_pools = [pool_name for pool_name in pools_all if pool_name != root_pool]
    pools = [
        pool_name
        for pool_name in pools_all
        if pool_name != root_pool and datasets_by_pool.get(pool_name)
    ]
    if not pools:
        _show_info_dialog(
            app,
            "No migratable pools",
            "Every managed pool either hosts the root filesystem (and "
            "cannot be exported) or has no datasets to copy.",
        )
        return

    imported = _leaf_paths_by_pool(data.topologies)
    try:
        importable = repository.list_importable_pool_devices()
    except Exception as exc:  # pragma: no cover - defensive
        log_msg(f"WARN: Could not scan importable pools: {exc}")
        importable = {}
    eligibility = disk_eligibility(data.disks, imported, importable)
    existing_names = set(data.topologies) | repository.list_importable_pool_names()

    # The Datasets page hands over its selection: the dialog opens on the
    # Datasets scope with those datasets ticked, on the pool of the first.
    # That pool is the user's pick, so the Disks-page selector is not consulted.
    ticked = list(preselected_datasets or [])
    if ticked:
        preselected = ticked[0].split("/", 1)[0]
        if preselected not in pools:
            if preselected == root_pool:
                # The same reason the Disks-page selector gives below.
                _show_info_dialog(
                    app,
                    "Pool cannot be migrated",
                    f"Pool '{preselected}' hosts the root filesystem and "
                    "cannot be exported or migrated.",
                )
            else:
                log_msg(f"WARN: Pool '{preselected}' has no datasets to migrate")
            return
    else:
        preselected = app._disks_pool_selector.get_active_text()
        if preselected and preselected not in pools:
            # The Disks-page selector points at a pool that cannot be a
            # migration source (it hosts the root filesystem or has no
            # datasets). Opening the wizard with a silently substituted
            # source pool would migrate a pool the user did not pick, so
            # explain and stop instead.
            if preselected == root_pool:
                reason = (
                    f"Pool '{preselected}' hosts the root filesystem and "
                    "cannot be exported or migrated."
                )
            else:
                reason = (
                    f"Pool '{preselected}' has no datasets to migrate. An empty "
                    "pool can still be used as a holding pool for another "
                    "pool's migration."
                )
            _show_info_dialog(app, "Pool cannot be migrated", reason)
            return
    state = _MigrateState(
        pools=pools,
        holding_pools=holding_pools,
        pool_name=preselected if preselected in pools else (pools[0] if pools else ""),
        mode=MIGRATE_NEW_DISKS,
        datasets_by_pool=datasets_by_pool,
        pool_alloc=pool_alloc,
        pool_free=pool_free,
        eligibility=eligibility,
        disks=data.disks,
        topologies=data.topologies,
        existing_names=existing_names,
        snap_name=migration_snapshot_name(),
        pool_profiles=get_pool_profiles(app.config),
        scope=SCOPE_DATASETS if ticked else SCOPE_POOL,
        root_pool=root_pool,
        workload_profiles=get_workload_profiles(app.config),
        selected_datasets=ticked,
    )
    # An earlier migration that did not finish gets its way out first; its
    # datasets stay out of the Datasets scope until it is resolved.
    pending = _pending_migrations(app, state)
    if pending:
        choice = show_recovery_dialog(app, pending[0], len(pending) - 1)
        if choice is not None:
            run_recovery(app, pending[0], choice[0], choice[1])
            return
        state.pending_migrations = {finding.dataset for finding in pending}
    # The new pool's defaults come from the origin pool (Match origin pool):
    # its topology shape, blocksize, pool properties, and root properties.
    _apply_origin_defaults(state, repository)
    request = show_migrate_dialog(app, state)
    if request is None:
        return
    if isinstance(request, DatasetMigrationRequest):
        on_dataset_migrate(app, request)
        return

    # The review data was captured when the wizard opened; the pool may have
    # changed in the meantime (rename, create, destroy). Running a stale plan
    # fails cryptically mid-copy, so re-validate before anything starts.
    changed = _source_layout_changed(repository, request)
    if changed:
        log_msg(
            f"WARN: Migrate Pool aborted for '{request.source_pool}': "
            f"pool changed after the review ({changed})"
        )
        _show_info_dialog(
            app,
            "Pool layout changed",
            f"The dataset layout of pool '{request.source_pool}' changed after "
            f"the Migrate Pool review ({changed}). Re-open Migrate Pool and "
            "review the plan again.",
        )
        return

    # Reserve the captured-holds TSV before the run starts; the copy phase
    # captures the source pool's holds into it so they can be reapplied once
    # the migrated pool carries the source pool's name.
    fd, holds_file = tempfile.mkstemp(prefix=f"migrate-holds-{request.source_pool}-", suffix=".tsv")
    os.close(fd)
    request = replace(request, holds_file=holds_file)

    # Infra vdevs (special/log/cache/spare) are not recreated by the plan;
    # remember which the origin had so the success path can remind the user
    # to re-add them while the information is still at hand.
    infra_before = infra_vdev_classes(data.topologies.get(request.source_pool))

    # The copy phase writes the captured holds into the TSV and the cutover
    # phase consumes it; from here the completion callbacks own the file. If
    # starting the run itself fails (step build, lock acquisition, runner
    # start), no callback will ever fire, so discard the file (and release
    # the lock if it was taken) before letting the error surface.
    lock_id = None
    try:
        runner = new_dataset_action_runner(app)
        if runner is None:
            raise RuntimeError("dataset action runner not available")
        copy_steps, catchup_steps, destructive_steps = build_migration_steps(request)
        lock_id = zlm.acquire(request.source_pool, "w", f"Migrate pool {request.source_pool}")

        def _defer_cutover(reason: str) -> None:
            """Release the migration state and log the deferral (state kept)."""
            zlm.release(lock_id)
            _discard_holds_file(request.holds_file)
            _finish_refresh(app)
            log_msg(
                f"INFO: Cutover deferred for '{request.source_pool}' ({reason}); "
                "the migration snapshot and copies remain in place — rerun "
                "Migrate Pool to finish"
            )

        def _copy_complete(cancelled=False, rc=None):
            if cancelled or rc:
                zlm.release(lock_id)
                _discard_holds_file(request.holds_file)
                _finish_refresh(app)
                if cancelled:
                    log_msg(f"INFO: Migrate pool cancelled for {request.source_pool}")
                else:
                    log_msg(
                        f"WARN: Migrate pool copy failed for '{request.source_pool}' "
                        f"(rc={rc}); no destructive step was run"
                    )
                return
            log_msg(
                f"INFO: Migrate pool copy complete for '{request.source_pool}'; "
                "waiting for cutover confirmation"
            )
            # The copy phase may have taken hours; the reviewed layout must still
            # hold before anything destructive runs (same pattern as the pre-copy
            # check — datasets renamed/added/removed since the review invalidate
            # the catch-up and copy-back steps that were composed from it).
            changed = _source_layout_changed(repository, request)
            if changed:
                log_msg(
                    f"WARN: Migrate Pool aborted for '{request.source_pool}': "
                    f"pool changed at cutover time ({changed})"
                )
                zlm.release(lock_id)
                _discard_holds_file(request.holds_file)
                _finish_refresh(app)
                _show_info_dialog(
                    app,
                    "Pool layout changed",
                    f"The dataset layout of pool '{request.source_pool}' changed "
                    f"since the Migrate Pool review ({changed}). The cutover was "
                    "not run; the migration snapshot and copies remain in place "
                    "— re-open Migrate Pool and review the plan again.",
                )
                return
            if not _show_cutover_confirm(app, request):
                _defer_cutover("typed confirmation cancelled")
                return
            runner.set_steps(catchup_steps)
            update_disks_button_sensitivity(app)
            runner.start(on_complete=_catchup_complete)

        def _catchup_complete(cancelled=False, rc=None):
            if cancelled or rc:
                zlm.release(lock_id)
                _discard_holds_file(request.holds_file)
                _finish_refresh(app)
                if cancelled:
                    log_msg(f"INFO: Migrate pool catch-up cancelled for {request.source_pool}")
                else:
                    log_msg(
                        f"WARN: Migrate pool catch-up failed for '{request.source_pool}' "
                        f"(rc={rc}); no destructive step was run"
                    )
                return
            # Quiesce gate: the destructive steps may run only when no dataset
            # has been written since the cutover snapshot. A query failure is
            # not a quiesced pool — defer like any other unknown.
            while True:
                try:
                    written = _written_since(repository, request)
                except Exception as exc:
                    log_msg(
                        f"WARN: Migrate cutover could not verify quiescence of "
                        f"'{request.source_pool}': {exc}"
                    )
                    _defer_cutover("quiescence unverifiable")
                    return
                writers = _quiesce_writers(written)
                if not writers:
                    break
                log_msg(
                    f"WARN: Migrate cutover: pool '{request.source_pool}' is not "
                    f"quiesced — {len(writers)} dataset(s) written since the "
                    "cutover snapshot"
                )
                if _show_quiesce_refusal(app, request, writers) != "recheck":
                    _defer_cutover("pool not quiesced")
                    return
            running = _running_vms_on_pool(repository, request.source_pool)
            if running and not _show_running_vms_warning(app, request.source_pool, running):
                _defer_cutover("running VMs declined")
                return
            if not _show_disruptive_confirm(app, request, destructive_steps):
                _defer_cutover("disruptive-steps confirmation declined")
                return
            if not _prepare_pool_export(app, repository, request.source_pool):
                _defer_cutover("export blockers remain")
                return
            runner.set_steps(destructive_steps)
            update_disks_button_sensitivity(app)
            runner.start(on_complete=_cutover_complete)

        def _cutover_complete(cancelled=False, rc=None):
            zlm.release(lock_id)
            _finish_refresh(app)
            if cancelled:
                log_msg(f"INFO: Migrate pool cutover cancelled for {request.source_pool}")
                _log_holds_file_preservation(request.source_pool, request.holds_file)
                return
            if rc:
                log_msg(
                    f"WARN: Migrate pool cutover failed for '{request.source_pool}' "
                    f"(rc={rc}) — the pool may be left exported; investigate before "
                    "retrying"
                )
                _log_holds_file_preservation(request.source_pool, request.holds_file)
                return
            _discard_holds_file(request.holds_file)
            log_msg(
                f"INFO: Pool '{request.source_pool}' migrated successfully (mode: {request.mode})"
            )
            if infra_before:
                classes = ", ".join(cls for cls, _paths in infra_before)
                log_msg(
                    f"INFO: Reminder: pool '{request.source_pool}' had {classes} "
                    "vdev(s) before the migration and the new pool does not; "
                    "re-add them with Add Infrastructure Vdev"
                )
            if is_iscsi_managed_pool(request.source_pool):
                repair_step = BashStep(
                    [resolve_local_bin("repair-iscsi-luns") or "repair-iscsi-luns"],
                    "Re-register migrated pool iSCSI LUNs",
                    is_rsync=False,
                    fatal=False,
                )

                def _repair_complete(cancelled=False, rc=None):
                    if cancelled:
                        log_msg(
                            f"INFO: iSCSI LUN re-registration for '{request.source_pool}' cancelled"
                        )
                    elif rc:
                        log_msg(
                            f"WARN: iSCSI LUN re-registration for "
                            f"'{request.source_pool}' failed (rc={rc})"
                        )
                    else:
                        log_msg(f"INFO: iSCSI LUNs re-registered for '{request.source_pool}'")
                    _finish_refresh(app)
                    offer_proxmox_enrollment(app, request.source_pool)

                runner.set_steps([repair_step])
                update_disks_button_sensitivity(app)
                runner.start(on_complete=_repair_complete)
            else:
                if node_config.is_two_node():
                    log_msg(
                        f"INFO: Pool '{request.source_pool}' is not enrolled in two-node "
                        "iSCSI, so VM disks on it are not available over iSCSI. "
                        "Manual enrollment steps:"
                    )
                    log_manual_enrollment_steps(request.source_pool)
                offer_proxmox_enrollment(app, request.source_pool)

        runner.operation_detail = f"Migrate Pool: {request.source_pool}"
        runner.set_steps(copy_steps)
        update_disks_button_sensitivity(app)
        runner.start(on_complete=_copy_complete)
    except Exception as exc:
        if lock_id is not None:
            zlm.release(lock_id)
        _discard_holds_file(holds_file)
        log_msg(
            f"WARN: Migrate pool start failed for '{request.source_pool}' "
            f"({exc}); captured-holds file discarded"
        )
        if isinstance(exc, RuntimeError):
            # A dataset-lock conflict (or missing runner) is an expected
            # refusal, not an error — the WARN above names the holders.
            return
        raise
