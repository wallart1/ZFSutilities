"""Pure-logic helpers for the Migrate dialog's Datasets scope.

The Datasets scope rewrites datasets with a dataset profile applied to the
data itself. ``zfs set`` governs future writes only, ``zfs send`` /
``zfs receive`` carries existing blocks unchanged, and ``zfs rewrite``
cannot change a block size — so the only way to put existing data into new
blocks is a freshly created dataset plus a copy. ``bin/zfs-migrate-dataset``
does that work; this module decides what has to happen to each dataset and
how the copy fits on the pools.

No GTK and no subprocess calls: the dialog reads the live values and hands
them in, and the engine is the only component that touches ZFS.

Vocabulary (see GLOSSARY.md): the *replacement* is the copy built beside the
original (``<dataset>-migrating``); through a holding pool the *staging
copy* is that replacement on the holding pool and the *replica* is the
original replicated there; the *pre-migrate copy* is the original once the
copy is swapped in — kept under the kept name (``<dataset>-replaced``) or
discarded.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from alignment_stats import parse_zfs_size
from disk_repository import format_bytes
from paths import get_state_dir
from workload_profiles import build_apply_plan
from zfs_repository import DATASET_MIGRATE_ACTIONS, DATASET_MIGRATE_OLD_POLICIES

# Dialog scopes: the pool wizard as it was, and the dataset scope.
SCOPE_POOL = "pool"
SCOPE_DATASETS = "datasets"
MIGRATE_SCOPES = (SCOPE_POOL, SCOPE_DATASETS)

# Transfer methods. Automatic rewrites only when the profile changes the
# block size of that dataset kind; Properties only is a plain zfs set.
METHOD_AUTO = "auto"
METHOD_REWRITE = "rewrite"
METHOD_PROPERTIES = "properties"
DATASET_MIGRATE_METHODS = (METHOD_AUTO, METHOD_REWRITE, METHOD_PROPERTIES)

# Where the copy is built: beside the original, or on a holding pool.
ROUTE_IN_PLACE = "in_place"
ROUTE_HOLDING = "holding"
DATASET_MIGRATE_ROUTES = (ROUTE_IN_PLACE, ROUTE_HOLDING)

# What happens to the pre-migrate copy once the copy is verified, and the
# engine actions (bin/zfs-migrate-dataset's migrate_action values). Both
# belong to the engine's protocol, defined in zfs_repository beside its argv
# builder.
OLD_DISCARD, OLD_KEEP = DATASET_MIGRATE_OLD_POLICIES
OLD_POLICIES = DATASET_MIGRATE_OLD_POLICIES

# The pseudo-profile that keeps every property and only repacks.
MATCH_ORIGIN_DATASET = "Match origin dataset"

(
    ENGINE_ACTION_BUILD,
    ENGINE_ACTION_SWAP,
    ENGINE_ACTION_REBUILD,
    ENGINE_ACTION_DISCARD,
    ENGINE_ACTION_ROLLBACK,
) = DATASET_MIGRATE_ACTIONS

# The engine's state-file phases, in the order a migration goes through them.
# A copy is verified from ``staged`` on, and only then can the finish actions
# (swap, rebuild) put it in place.
PHASE_BUILDING = "building"
PHASE_STAGED = "staged"
PHASE_TEARING_DOWN = "tearing_down"
PHASE_SOURCE_REMOVED = "source_removed"
PHASE_SWAPPED = "swapped"
FINISHABLE_PHASES = (PHASE_STAGED, PHASE_TEARING_DOWN, PHASE_SOURCE_REMOVED, PHASE_SWAPPED)

# The engine keeps one state file per dataset here, under the FHS state
# directory, written before any teardown.
STATE_DIR_NAME = "migrate-dataset"

# What the recovery dialog can do with an interrupted migration.
RECOVERY_FINISH = "finish"
RECOVERY_DISCARD = "discard"
RECOVERY_ROLLBACK = "rollback"
RECOVERY_CHOICES = (RECOVERY_FINISH, RECOVERY_DISCARD, RECOVERY_ROLLBACK)

# The snapshot name a recovery step passes when the build's snapshot name is
# unknown (no state file): no real snapshot carries it, so a discard naming
# it removes no snapshot.
NO_SNAPSHOT_NAME = "migrate-none"

_REPLACEMENT_SUFFIX = "-migrating"
_KEPT_SUFFIX = "-replaced"
_HEADROOM_FRACTION = 1.1


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def replacement_name(dataset: str) -> str:
    """Return the in-place replacement's name: ``<dataset>-migrating``."""
    return f"{dataset}{_REPLACEMENT_SUFFIX}"


def kept_name(dataset: str) -> str:
    """Return the in-place kept copy's name: ``<dataset>-replaced``."""
    return f"{dataset}{_KEPT_SUFFIX}"


def dataset_holding_namespace(pool: str) -> str:
    """Return the holding-pool namespace of *pool*'s dataset migrations.

    ``migrate_<pool>_datasets`` sits beside the pool scope's
    ``migrate_<pool>`` namespace without sharing it, so a whole-pool
    migration can never destroy a dataset scope's staging copy or replica.
    """
    return f"migrate_{pool}_datasets"


def _holding_child(holding_pool: str, dataset: str, suffix: str) -> str:
    pool, _, relative = dataset.partition("/")
    return f"{holding_pool}/{dataset_holding_namespace(pool)}/{relative}{suffix}"


def staging_name(holding_pool: str, dataset: str) -> str:
    """Return the staging copy's name on *holding_pool* for *dataset*."""
    return _holding_child(holding_pool, dataset, _REPLACEMENT_SUFFIX)


def replica_name(holding_pool: str, dataset: str) -> str:
    """Return the kept replica's name on *holding_pool* for *dataset*."""
    return _holding_child(holding_pool, dataset, _KEPT_SUFFIX)


def copy_names(dataset: str, route: str, holding_pool: str = "") -> tuple[str, str]:
    """Return ``(copy, kept)`` names for *dataset* on *route*.

    In place the copy is the replacement beside the original and the kept
    copy is its renamed original; through a holding pool the copy is the
    staging copy and the kept copy is the replica there.
    """
    if route == ROUTE_HOLDING:
        return staging_name(holding_pool, dataset), replica_name(holding_pool, dataset)
    return replacement_name(dataset), kept_name(dataset)


def dataset_migrate_state_path(dataset: str, state_dir: str | None = None) -> str:
    """Return the engine's state-file path for *dataset*.

    The name encodes ``/`` as ``%2F`` (the lock manager's and the property
    manifest store's convention); *state_dir* overrides the directory for
    tests.
    """
    base = state_dir if state_dir is not None else os.path.join(get_state_dir(), STATE_DIR_NAME)
    return os.path.join(base, dataset.replace("/", "%2F") + ".state")


def is_transient_copy_name(dataset: str) -> bool:
    """True for a replacement/staging copy's name (never offered to migrate)."""
    return dataset.endswith(_REPLACEMENT_SUFFIX)


# ---------------------------------------------------------------------------
# Facts, plan, request
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DatasetFacts:
    """What the dialog read about one dataset offered for migration."""

    name: str
    kind: str  # "volume" | "filesystem"
    blocksize: str  # zfs-get text of the kind's block size ("16K", "128K")
    used: int | None  # bytes
    live_props: dict = field(default_factory=dict)  # effective ZFS_GET_PROPERTIES values
    has_children: bool = False
    children: tuple[str, ...] = ()


@dataclass(frozen=True)
class DatasetMigration:
    """One dataset's part of a confirmed dataset migration."""

    dataset: str
    kind: str
    method: str  # DATASET_MIGRATE_METHODS
    route: str  # DATASET_MIGRATE_ROUTES (rewrite only)
    source_blocksize: str
    target_blocksize: str
    property_sets: tuple[tuple[str, str], ...]  # zfs set pairs the profile changes
    holding_pool: str = ""

    @property
    def copy_name(self) -> str:
        return copy_names(self.dataset, self.route, self.holding_pool)[0]

    @property
    def kept_copy_name(self) -> str:
        return copy_names(self.dataset, self.route, self.holding_pool)[1]


@dataclass(frozen=True)
class DatasetMigrationRequest:
    """Confirmed dataset-migration inputs handed from the dialog to the runner."""

    pool: str
    entries: tuple[DatasetMigration, ...]
    route: str
    holding_pool: str
    old_policy: str
    profile_name: str
    profile: dict | None  # None = Match origin dataset
    snap_bare: str  # migration snapshot name without the leading "@"
    rate_limit: str = ""

    @property
    def rewrite_entries(self) -> tuple[DatasetMigration, ...]:
        return tuple(entry for entry in self.entries if entry.method == METHOD_REWRITE)

    @property
    def property_entries(self) -> tuple[DatasetMigration, ...]:
        """Entries with zfs set work (method Properties only)."""
        return tuple(
            entry
            for entry in self.entries
            if entry.method == METHOD_PROPERTIES and entry.property_sets
        )


@dataclass(frozen=True)
class DatasetMigrationPlan:
    """The dataset scope's review: what will happen, and what blocks it."""

    entries: tuple[DatasetMigration, ...] = ()
    problems: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    lines: tuple[str, ...] = ()


def blocksize_property(kind: str) -> str:
    """Return the creation-only block-size property of a dataset *kind*."""
    return "volblocksize" if kind == "volume" else "recordsize"


def blocksize_bytes(value: str | None) -> int | None:
    """Return the byte value of a zfs block-size string, or None.

    Accepts what ``zfs get`` prints (``16K``, ``128K``, ``1M``, the OpenZFS
    2.2+ decimal ``12.0K``) and plain byte counts.
    """
    if value is None:
        return None
    return parse_zfs_size(str(value))


def target_blocksize(kind: str, source_blocksize: str, profile: dict | None) -> str:
    """Return the block size a rewrite of this dataset kind writes.

    A profile that applies to the kind and names its block-size property
    wins; otherwise the source's current value (Match origin, or a profile
    without one) — a rewrite at the same block size still repacks the data
    with the current compression.
    """
    prop = blocksize_property(kind)
    if profile and kind in profile.get("applies_to", []):
        value = profile.get("properties", {}).get(prop)
        if value not in (None, ""):
            return str(value)
    return source_blocksize


def _same_blocksize(left: str, right: str) -> bool:
    left_bytes = blocksize_bytes(left)
    right_bytes = blocksize_bytes(right)
    if left_bytes is not None and right_bytes is not None:
        return left_bytes == right_bytes
    return str(left).strip().lower() == str(right).strip().lower()


def decide_method(
    kind: str,
    source_blocksize: str,
    profile: dict | None,
    forced: str,
) -> str:
    """Return the method for one dataset under the dialog's *forced* choice.

    Automatic rewrites when the profile changes the block size of *kind*
    and otherwise only sets properties; a profile that does not apply to
    the kind never forces a rewrite.
    """
    if forced == METHOD_REWRITE:
        return METHOD_REWRITE
    if forced == METHOD_PROPERTIES:
        return METHOD_PROPERTIES
    if not _same_blocksize(target_blocksize(kind, source_blocksize, profile), source_blocksize):
        return METHOD_REWRITE
    return METHOD_PROPERTIES


def copy_space_needed(facts: DatasetFacts) -> int:
    """Return the bytes a copy of *facts* needs at least (0 when unknown)."""
    return facts.used if facts.used else 0


def _setting_pairs(dataset: str, kind: str, live_props: dict, profile: dict | None) -> tuple:
    """Return the ``(property, value)`` zfs set pairs a profile changes."""
    if not profile:
        return ()
    plan = build_apply_plan(profile, dataset, kind, live_props)
    return tuple(
        (entry["property"], str(entry["value"])) for entry in plan if entry.get("will_apply")
    )


def plan_dataset_migrations(
    *,
    pool: str,
    candidates: list[DatasetFacts],
    selected: list[str],
    profile_name: str,
    profile: dict | None,
    method: str,
    route: str,
    old_policy: str,
    pool_free: dict[str, int],
    holding_pool: str = "",
    root_pool: str = "",
) -> DatasetMigrationPlan:
    """Plan the dataset migration and judge whether it can run.

    *candidates* are the pool's datasets as the dialog read them, *selected*
    the ticked names, *profile* the chosen profile (None for Match origin
    dataset), *pool_free* the free bytes per pool, *root_pool* the pool
    hosting the root filesystem (never a holding pool).
    """
    by_name = {facts.name: facts for facts in candidates}
    problems: list[str] = []
    warnings: list[str] = []
    lines: list[str] = []
    entries: list[DatasetMigration] = []

    if not selected:
        problems.append("Select at least one dataset to migrate.")
    unknown = [name for name in selected if name not in by_name]
    if unknown:
        problems.append(f"No longer found on {pool}: {', '.join(unknown)}")

    for name in selected:
        facts = by_name.get(name)
        if facts is None:
            continue
        if facts.has_children:
            problems.append(
                f"{name} has child datasets ({', '.join(facts.children)}) — "
                "migrate them first, deepest first"
            )
            continue
        chosen = decide_method(facts.kind, facts.blocksize, profile, method)
        prop = blocksize_property(facts.kind)
        target = target_blocksize(facts.kind, facts.blocksize, profile)
        sets = _setting_pairs(name, facts.kind, facts.live_props, profile)
        entry = DatasetMigration(
            dataset=name,
            kind=facts.kind,
            method=chosen,
            route=route,
            source_blocksize=facts.blocksize,
            target_blocksize=target,
            property_sets=sets,
            holding_pool=holding_pool if route == ROUTE_HOLDING else "",
        )
        entries.append(entry)
        if chosen == METHOD_REWRITE:
            what = (
                f"{prop} {facts.blocksize} → {target}"
                if not _same_blocksize(target, facts.blocksize)
                else f"same {prop} {target} (repack)"
            )
            lines.append(f"Rewrite {name} ({facts.kind}): {what}")
        elif sets:
            joined = ", ".join(f"{key}={value}" for key, value in sets)
            lines.append(
                f"Set {joined} on {name} (properties only — existing data keeps its blocks)"
            )
        elif profile and facts.kind not in profile.get("applies_to", []):
            lines.append(f"{name}: skipped — {profile_name} does not apply to {facts.kind}s")
        else:
            lines.append(f"{name}: nothing to change")

    rewrites = [entry for entry in entries if entry.method == METHOD_REWRITE]
    if rewrites:
        for entry in rewrites:
            copy, kept = entry.copy_name, entry.kept_copy_name
            where = (
                f"copy built on holding pool {holding_pool}"
                if entry.route == ROUTE_HOLDING
                else "copy built in this pool"
            )
            lines.append(f"Build and verify {copy} ({where}) before anything is swapped")
            lines.append(f"Swap the verified copy in under {entry.dataset}")
            if old_policy == OLD_KEEP:
                lines.append(f"Keep the pre-migrate copy as {kept} (its snapshots stay with it)")
            else:
                lines.append(f"Discard the pre-migrate copy of {entry.dataset} with its snapshots")
            warnings.append(
                f"{entry.dataset} must stay out of use from its migration snapshot until the "
                "swap: the copy cannot pick up writes made after the snapshot"
            )
            if old_policy == OLD_KEEP:
                warnings.append(
                    f"The snapshots of {entry.dataset} survive only on the kept copy {kept}"
                )
            else:
                warnings.append(
                    f"The snapshots of {entry.dataset} are discarded with it; its next "
                    "backup is a full copy"
                )
        problems.extend(
            _space_problems(
                pool=pool,
                pool_free=pool_free,
                route=route,
                holding_pool=holding_pool,
                root_pool=root_pool,
                old_policy=old_policy,
                needs={
                    entry.dataset: copy_space_needed(by_name[entry.dataset]) for entry in rewrites
                },
            )
        )
    elif not any(entry.property_sets for entry in entries):
        problems.append(
            "Nothing to change on the ticked datasets: pick a dataset profile, or choose "
            "Rewrite data to repack the data at its current block size"
        )
    return DatasetMigrationPlan(
        entries=tuple(entries),
        problems=tuple(problems),
        warnings=tuple(warnings),
        lines=tuple(lines),
    )


def _space_problems(
    *,
    pool: str,
    pool_free: dict[str, int],
    route: str,
    holding_pool: str,
    root_pool: str,
    old_policy: str,
    needs: dict[str, int],
) -> list[str]:
    """Judge whether the copies fit; each returned line blocks the run."""
    if route == ROUTE_HOLDING:
        if not holding_pool:
            return ["Choose a holding pool for the copies."]
        if holding_pool == pool:
            return ["The holding pool must differ from the source pool."]
        if root_pool and holding_pool == root_pool:
            return ["The pool hosting the root filesystem cannot be a holding pool."]
        # The staging copies are built one after another, so with discard only
        # the largest has to fit; with keep every copy stays as a replica
        # beside the staging copy, so all of them do. The original's own
        # space is reused after it is removed.
        largest = max(needs.values(), default=0)
        required = int(
            (largest if old_policy == OLD_DISCARD else sum(needs.values()) + largest)
            * _HEADROOM_FRACTION
        )
        free = pool_free.get(holding_pool)
        if free is not None and required > free:
            what = "copies and replicas" if old_policy != OLD_DISCARD else "largest copy"
            return [
                (
                    f"Not enough free space on holding pool {holding_pool} for the {what} "
                    f"({format_bytes(required)} needed, {format_bytes(free)} free)"
                )
            ]
        return []
    # In place: copies are built one after another, so with discard only the
    # largest has to fit beside the originals; with keep every copy stays.
    required = int(
        (sum(needs.values()) if old_policy == OLD_KEEP else max(needs.values(), default=0))
        * _HEADROOM_FRACTION
    )
    free = pool_free.get(pool)
    if free is not None and required > free:
        what = "copies" if old_policy == OLD_KEEP else "largest copy"
        return [
            (
                f"Not enough free space on {pool} for the {what} beside the originals "
                f"({format_bytes(required)} needed, {format_bytes(free)} free) — "
                "use a holding pool or free space"
            )
        ]
    return []


# ---------------------------------------------------------------------------
# Interrupted migrations
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InterruptedMigration:
    """A dataset migration that did not finish and still has state or a copy."""

    dataset: str
    route: str
    old_policy: str
    phase: str  # the engine's last recorded PHASE_* value ("" without a state file)
    holding_pool: str
    copy_name: str
    kept_name: str
    source_exists: bool
    snap_bare: str = ""  # the migration snapshot's name ("" when unknown)
    kept_exists: bool = False

    @property
    def can_finish(self) -> bool:
        """True when the engine can still put the copy in place.

        The engine's finish actions resume only from a verified copy (phase
        ``staged`` or later). A copy still being built is not verified and
        can only be discarded, and so can a copy without a state file (or
        be rolled back when a kept copy exists).
        """
        return self.phase in FINISHABLE_PHASES

    @property
    def can_rollback(self) -> bool:
        """True when a kept pre-migrate copy exists to roll back to."""
        return self.old_policy == OLD_KEEP and self.kept_exists

    def describe(self) -> str:
        """Return one plain-language line for the recovery dialog."""
        place = (
            f"on holding pool {self.holding_pool}"
            if self.route == ROUTE_HOLDING
            else "beside the original"
        )
        if self.phase == PHASE_SOURCE_REMOVED:
            state = "the original was removed; the copy has not been swapped in"
        elif self.phase == PHASE_SWAPPED:
            state = "the copy was swapped in, but its finishing steps did not complete"
        elif self.phase == PHASE_TEARING_DOWN:
            state = "the swap had started"
        elif self.phase == PHASE_BUILDING:
            state = f"a copy was still being built {place} and is not verified"
        elif self.phase == PHASE_STAGED:
            state = f"a verified copy is built {place}"
        else:
            state = f"a copy is built {place}; with no state file it cannot be verified"
        return f"{self.dataset}: {state}"

    def recovery_snap_bare(self, fallback: str) -> str:
        """Return the snapshot name a recovery step must pass to the engine.

        The engine re-checks that the original is unchanged since this
        snapshot, so a resume has to name the one the build took. Without a
        state file the name is unknown; only a discard can run then, and it
        uses *fallback* (nothing matches it, so no snapshot is removed).
        """
        return self.snap_bare or fallback


def read_migrate_state(path: str) -> dict[str, str]:
    """Return the KEY=VALUE lines of an engine state file ({}, when absent)."""
    values: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.rstrip("\n")
                key, separator, value = line.partition("=")
                if separator and key:
                    values.setdefault(key, value)
    except OSError:
        return {}
    return values


def find_interrupted_migrations(
    pool: str,
    dataset_names: list[str],
    existing_names: set[str],
    pools: list[str],
    state_dir: str | None = None,
) -> list[InterruptedMigration]:
    """Report *pool*'s migrations that did not finish.

    A migration is interrupted when its state file still exists or its
    replacement/staging copy is still on a pool. A finished migration
    leaves neither — only a kept copy, which is a normal dataset — so kept
    copies alone are never reported. *dataset_names* are the pool's datasets
    (without transient copy names), *existing_names* every dataset name on
    every imported pool, *pools* the pool names to look for staging copies.
    """
    findings: list[InterruptedMigration] = []
    for dataset in dataset_names:
        state = read_migrate_state(dataset_migrate_state_path(dataset, state_dir))
        holding = state.get("holding", "")
        phase = state.get("phase", "")
        if not state:
            # No state: a copy left by a build whose state was lost, or by
            # an older run — find it to offer the same way out.
            if replacement_name(dataset) in existing_names:
                route = ROUTE_IN_PLACE
            else:
                route = ""
                for candidate in pools:
                    if candidate != pool and staging_name(candidate, dataset) in existing_names:
                        route = ROUTE_HOLDING
                        holding = candidate
                        break
                if not route:
                    continue
        else:
            route = ROUTE_HOLDING if holding else ROUTE_IN_PLACE
        copy, kept = copy_names(dataset, route, holding)
        kept_exists = kept in existing_names
        policy = OLD_KEEP if state.get("policy") == OLD_KEEP or kept_exists else OLD_DISCARD
        findings.append(
            InterruptedMigration(
                dataset=dataset,
                route=route,
                old_policy=policy,
                phase=phase,
                holding_pool=holding,
                copy_name=copy,
                kept_name=kept,
                source_exists=dataset in existing_names,
                snap_bare=state.get("snapname", ""),
                kept_exists=kept_exists,
            )
        )
    return sorted(findings, key=lambda finding: finding.dataset)


def recovery_action(finding: InterruptedMigration, choice: str) -> str:
    """Return the engine action that carries out *choice* for *finding*.

    *choice* is ``"finish"``, ``"discard"``, or ``"rollback"``.
    """
    if choice == "finish":
        return ENGINE_ACTION_REBUILD if finding.route == ROUTE_HOLDING else ENGINE_ACTION_SWAP
    if choice == "rollback":
        return ENGINE_ACTION_ROLLBACK
    return ENGINE_ACTION_DISCARD
