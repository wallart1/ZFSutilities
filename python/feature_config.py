"""Per-feature configuration getters/setters and snapshot name helpers."""

import fcntl
import json
import os
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime

from config_core import BACKUP_DEFAULTS, _deep_copy, save_config
from file_locking import scrub_state_lock_read, scrub_state_lock_write
from logging_config import log_msg
from migration import run_migration
from paths import (
    get_lock_dir,
    get_offsite_snapfile_path,
    get_scrub_state_path,
    get_snapfile_path,
)
from snapshot_naming import bucket_for, snapshot_timestamp


def get_backup_config(config):
    defaults = _deep_copy(BACKUP_DEFAULTS)
    backup = config.get("backup", {})
    merged_vars = dict(defaults["variables"])
    merged_vars.update(backup.get("variables", {}))
    backup["variables"] = merged_vars
    for key in ("pull_steps_active", "pull_steps", "send_receive_steps"):
        if key not in backup:
            backup[key] = defaults[key]
    pull_steps = backup.get("pull_steps", [])
    if isinstance(pull_steps, list):
        normalized = []
        for step in pull_steps:
            if isinstance(step, dict):
                step = dict(step)
                if "excludes" not in step:
                    step["excludes"] = []
            normalized.append(step)
        backup["pull_steps"] = normalized
    if "post_steps" not in backup:
        backup["post_steps"] = defaults["post_steps"]
    else:
        merged_post = dict(defaults["post_steps"])
        merged_post.update(backup["post_steps"])
        backup["post_steps"] = merged_post
    for key in (
        "pre_backup_script_enabled",
        "pre_backup_script",
        "post_backup_script_enabled",
        "post_backup_script",
        "zfs_keys_path",
        "zfs_keys_dest",
        "pause_scrubs",
    ):
        if key not in backup:
            backup[key] = defaults[key]
    config["backup"] = backup
    return backup


def save_backup_config(config, backup_data):
    config["backup"] = backup_data
    save_config(config)


OFFSITE_DEFAULTS = {
    "variables": {
        "applyholds": "Y",
        "autoproceed": "Y",
        "doincrementals": "Y",
        "dointermediates": "N",
        "allow_destructive": "N",
        "receive_F_option": "F",
        "verify_after_transfer": "Y",
        "property_manifest": "Y",
        "includes": "",
        "excludes": "",
        "startwith": "",
        "endwith": "",
    },
    "steps": [],
    "pause_scrubs": False,
}


def get_offsite_config(config):
    defaults = _deep_copy(OFFSITE_DEFAULTS)
    offsite = config.get("offsite", {})
    merged_vars = dict(defaults["variables"])
    merged_vars.update(offsite.get("variables", {}))
    offsite["variables"] = merged_vars
    for key in ("steps", "pause_scrubs"):
        if key not in offsite:
            offsite[key] = defaults[key]
    config["offsite"] = offsite
    return offsite


def save_offsite_config(config, offsite_data):
    config["offsite"] = offsite_data
    save_config(config)


RESTORE_DEFAULTS = {
    "source": "",
    "dest": "",
    "auto_dest": False,
    "recursive": False,
    "variables": {
        "depth": "",
        "label": "",
        "includes": "",
        "excludes": "",
        "startwith": "",
        "endwith": "",
        "autoproceed": "N",
        "verify_after_transfer": "Y",
        "replay_properties": "Y",
        "receive_encryption": "N",
        "receive_keylocation": "",
        "transfer_rate_limit": "",
    },
    "pause_scrubs": False,
}


def get_restore_config(config):
    defaults = _deep_copy(RESTORE_DEFAULTS)
    restore = config.get("restore", {})
    for key in (
        "source",
        "dest",
        "auto_dest",
        "recursive",
        "pause_scrubs",
    ):
        if key not in restore:
            restore[key] = defaults[key]
    merged_vars = dict(defaults["variables"])
    merged_vars.update(restore.get("variables", {}))
    restore["variables"] = merged_vars
    config["restore"] = restore
    return restore


def save_restore_config(config, restore_data):
    config["restore"] = restore_data
    save_config(config)


def _normalize_pool_entry(pool):
    """Convert a legacy string pool entry to a dict."""
    if isinstance(pool, dict):
        return pool
    return {"name": str(pool), "offsite_candidate": False}


def get_pools(config):
    pools = config.get("pools")
    if pools is None:
        pools = []
        config["pools"] = pools
    else:
        # Normalize legacy string entries in-place on first access.
        pools = [_normalize_pool_entry(p) for p in pools]
        config["pools"] = pools
    return pools


def get_pool_names(config):
    """Return a list of known pool names."""
    return [p["name"] for p in get_pools(config)]


def get_offsite_candidate_names(config):
    """Return names of pools marked as offsite candidates."""
    return [p["name"] for p in get_pools(config) if p.get("offsite_candidate", False)]


# Placeholder tokens that can appear where a pool name is expected but are
# not pools: the "<offsite>" step endpoint and the "default" retention policy.
POOL_NAME_PLACEHOLDERS = frozenset({"<offsite>", "default"})


def get_managed_pool_names(config, online_pool_names):
    """Return registered pool names that are currently online.

    "Online" matches the Pools tab: the pool is imported and reported by
    `zpool list`, whatever its health (ONLINE, DEGRADED, ...). Registry
    rows shown as IMPORTABLE or OFFLINE are not online. Registry order is
    preserved. Everywhere in the GUI except the Pool Registry table, only
    managed pools may be listed or touched.
    """
    online = set(online_pool_names)
    return [name for name in get_pool_names(config) if name in online]


def non_managed_pool_names(pool_names, config, online_pool_names):
    """Return referenced pool names that are unregistered or offline.

    Powers the GUI save/run gates: a non-empty result refuses the save or
    run. Placeholder tokens ("<offsite>", "default") are not pools and are
    ignored. Order of first reference is preserved, duplicates dropped.
    """
    managed = set(get_managed_pool_names(config, online_pool_names))
    offending = []
    for name in pool_names:
        if not name or name in POOL_NAME_PLACEHOLDERS or name in managed:
            continue
        if name not in offending:
            offending.append(name)
    return offending


def pool_name_from_endpoint(endpoint):
    """Return the local pool name a step endpoint refers to, or None.

    Remote endpoints ("host:path"), non-dataset paths, and placeholder tokens
    are not local pools — including placeholder-prefixed endpoints like
    "<offsite>/dst". Mirrors scrub_manager._pool_from_dataset.
    """
    if not endpoint:
        return None
    if ":" in endpoint and not endpoint.startswith("/"):
        return None
    name = str(endpoint).split("/", 1)[0].strip()
    if not name or name in POOL_NAME_PLACEHOLDERS:
        return None
    return name


def non_managed_endpoint_pools(endpoints, config, online_pool_names):
    """Return non-managed pool names referenced by step endpoints.

    Same contract as non_managed_pool_names, for dataset-path endpoints
    ("pool/dataset", "pool", "<offsite>", "host:path" — the last is remote
    and ignored).
    """
    pools = []
    for endpoint in endpoints:
        name = pool_name_from_endpoint(endpoint)
        if name and name not in pools:
            pools.append(name)
    return non_managed_pool_names(pools, config, online_pool_names)


def save_pools(config, pools):
    config["pools"] = [_normalize_pool_entry(p) for p in pools]
    save_config(config)


CHECKAGAINST_DEFAULTS = {
    "backup_derived_active": True,
    "offsite_derived_active": True,
    "backup_derived": [],
    "offsite_derived": [],
    "user_entries": [],
}


def get_checkagainst(config):
    """Return the nested checkagainst dict, creating defaults if absent.

    Backward-compatible: if the config still holds a flat list, wrap it in
    the nested schema under user_entries.
    """
    data = config.get("checkagainst")
    if isinstance(data, list):
        data = {"user_entries": [dict(e) for e in data if isinstance(e, dict)]}
        config["checkagainst"] = data
    elif not isinstance(data, dict):
        data = {}
        config["checkagainst"] = data

    for key, value in CHECKAGAINST_DEFAULTS.items():
        if key not in data:
            data[key] = _deep_copy(value)

    return data


def save_checkagainst(config, data):
    """Persist the nested checkagainst dict under config lock."""
    config["checkagainst"] = _deep_copy(data)
    save_config(config)


def _normalize_checkagainst_row(row):
    """Return a source_root/dest_root row, converting legacy fields if needed.

    Legacy rows used dataset/quals/counterpart; the new schema uses
    source_root/dest_root.  This helper can be used by migrations and by
    consumers that may still encounter old-format rows.
    """
    if "source_root" in row and "dest_root" in row:
        return dict(row)

    source_root = str(row.get("dataset", "")).strip()
    quals = int(row.get("quals", "0") or "0")
    counterpart = str(row.get("counterpart", "-") or "-").strip()
    if counterpart == "-":
        counterpart = ""

    parts = [p for p in source_root.split("/") if p]
    if quals < len(parts):
        stripped = "/".join(parts[quals:])
    else:
        stripped = ""

    if counterpart and stripped:
        dest_root = f"{counterpart}/{stripped}"
    elif counterpart:
        dest_root = counterpart
    else:
        dest_root = stripped

    new_row = dict(row)
    new_row.pop("dataset", None)
    new_row.pop("quals", None)
    new_row.pop("counterpart", None)
    new_row["source_root"] = source_root
    new_row["dest_root"] = dest_root
    return new_row


def _compute_destination_root(source, destination):
    """Compute the actual destination root for a source/dest send/receive pair.

    zfs-send-receive appends the source path to the destination prefix unless
    the destination is already a suffix of the source path.  The placeholder
    <offsite> is treated as a wildcard single-segment pool name for this
    comparison.
    """
    src_parts = [p for p in str(source).split("/") if p]
    dst_parts = [p for p in str(destination).split("/") if p]

    if not src_parts:
        return destination

    # Find the longest common suffix, treating <offsite> as a wildcard.
    max_suffix = 0
    max_possible = min(len(src_parts), len(dst_parts))
    for length in range(1, max_possible + 1):
        if src_parts[-length] == dst_parts[-length] or dst_parts[-length] == "<offsite>":
            max_suffix = length
        else:
            break

    # A match made only of <offsite> wildcard segments is not a real common
    # suffix; it just means the destination is a pool placeholder. In that
    # case zfs-send-receive will append the full source path.
    wildcard_only_match = max_suffix > 0 and all(
        dst_parts[-i] == "<offsite>" for i in range(1, max_suffix + 1)
    )

    # If the destination ends with the full source path, or the destination is
    # entirely a suffix of the source path, the destination root is the
    # destination itself; otherwise zfs-send-receive appends the source.
    if (max_suffix == len(src_parts) or max_suffix == len(dst_parts)) and not wildcard_only_match:
        return destination

    return f"{destination}/{source}" if destination else source


def _checkagainst_row_key(row):
    return (row.get("source_root", ""), row.get("label", ""))


def _dedupe_checkagainst_rows(rows):
    seen = set()
    result = []
    for row in rows:
        key = (
            row.get("source_root", ""),
            row.get("dest_root", ""),
            row.get("label", ""),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(dict(row))
    return result


def _reverse_checkagainst_row(source_root, dest_root, label):
    """Build the reverse checkagainst row by swapping source and dest roots."""
    return {
        "source_root": dest_root,
        "dest_root": source_root,
        "label": label,
    }


def _dataset_at_or_under(dataset, root):
    """True when *dataset* is *root* itself or a child dataset of it."""
    return dataset == root or dataset.startswith(root + "/")


def _propmanifest_store(dest, source):
    """Dest-side property-manifest store for a backup step (propmanifest_dataset math)."""
    source_pool = str(source).split("/")[0]
    return f"{dest}/{source_pool}/zfsutilities-manifests"


def _section_steps(config, section, steps_key):
    """Return the dict rows stored under ``config[section][steps_key]``.

    A section, a list, or a row that is not the expected type reads as no
    steps.  Config migrations run the derivation at load time, ahead of any
    GUI validation, so a hand-edited config must not be able to abort a load.
    """
    data = config.get(section)
    if not isinstance(data, dict):
        return []
    rows = data.get(steps_key)
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _step_endpoint(step, key):
    """Return ``step[key]`` as stripped text, or ``""`` when it is not text."""
    value = step.get(key, "")
    return value.strip() if isinstance(value, str) else ""


def derive_checkagainst_entries(config):
    """Derive checkagainst rows from active Backup and Offsite steps.

    Returns a tuple (backup_derived, offsite_derived) of flat row lists.
    Malformed sections and rows read as no steps; the derivation never raises.
    """
    backup_cfg = config.get("backup")
    variables = backup_cfg.get("variables") if isinstance(backup_cfg, dict) else None
    backup_label = (
        variables.get("label", "dailybackup") if isinstance(variables, dict) else "dailybackup"
    )

    backup_derived = []
    for step in _section_steps(config, "backup", "send_receive_steps"):
        if not step.get("active", True):
            continue
        source = _step_endpoint(step, "source")
        dest = _step_endpoint(step, "dest")
        if not source or not dest:
            continue
        dest_root = _compute_destination_root(source, dest)
        backup_derived.append(
            {
                "source_root": source,
                "dest_root": dest_root,
                "label": backup_label,
            }
        )
        backup_derived.append(_reverse_checkagainst_row(source, dest_root, backup_label))

        # The step's property-manifest store sits at the destination as a
        # sibling of the mapped datasets — created there by capture, with
        # nothing on the source side — so the reverse row above covers it
        # only for pool-level steps. Give the store its own row: the
        # counterpart never exists by design, which checkagainst resolves
        # to the decisive absent (rc 4) verdict instead of the no-entry
        # (rc 5) confirm that stalls non-interactive prunes.
        store = _propmanifest_store(dest, source)
        if not _dataset_at_or_under(store, dest_root):
            source_pool = source.split("/")[0]
            backup_derived.append(
                {
                    "source_root": store,
                    "dest_root": f"{source_pool}/zfsutilities-manifests",
                    "label": backup_label,
                    # The counterpart is never expected to exist: checkagainst
                    # resolves it silently (VERB, not INFO) so a by-design
                    # absence is not logged as if a real counterpart went away.
                    "expect_absent": True,
                }
            )

    offsite_derived = []
    for step in _section_steps(config, "offsite", "steps"):
        if not step.get("active", True):
            continue
        source = _step_endpoint(step, "source")
        dest = _step_endpoint(step, "dest")
        if not source or not dest:
            continue
        dest_root = _compute_destination_root(source, dest)
        offsite_derived.append(
            {
                "source_root": source,
                "dest_root": dest_root,
                "label": "offsite",
            }
        )
        offsite_derived.append(_reverse_checkagainst_row(source, dest_root, "offsite"))

    return (
        _dedupe_checkagainst_rows(backup_derived),
        _dedupe_checkagainst_rows(offsite_derived),
    )


def refresh_checkagainst_derived(config):
    """Recompute the stored backup- and offsite-derived checkagainst rows.

    The derived rows are regenerated from the current Backup send/receive
    steps and Offsite steps.  Active flags and user_entries are preserved.
    The config is modified in place but not persisted; callers that want the
    change saved must call save_config themselves.
    """
    backup_derived, offsite_derived = derive_checkagainst_entries(config)
    data = get_checkagainst(config)
    data["backup_derived"] = backup_derived
    data["offsite_derived"] = offsite_derived


def merge_checkagainst_entries(config):
    """Merge derived and user checkagainst rows with explicit precedence.

    Precedence for the same (source_root, label) key:
      user_entries > offsite_derived > backup_derived

    Legacy rows are normalized to source_root/dest_root on the fly. Rows
    whose exact triple matches a derived expect_absent store row keep the
    flag regardless of which side won the key.
    """
    data = get_checkagainst(config)
    merged = {}

    if data.get("backup_derived_active", True):
        for row in data.get("backup_derived", []):
            row = _normalize_checkagainst_row(row)
            merged[_checkagainst_row_key(row)] = row

    if data.get("offsite_derived_active", True):
        for row in data.get("offsite_derived", []):
            row = _normalize_checkagainst_row(row)
            merged[_checkagainst_row_key(row)] = row

    for row in data.get("user_entries", []):
        row = _normalize_checkagainst_row(row)
        merged[_checkagainst_row_key(row)] = row

    # A row whose exact (source_root, dest_root, label) triple matches a
    # derived store row has the same never-existing counterpart whether it
    # reached the merge as that derived row or as a user entry shadowing it.
    # Stamp the flag so checkagainst logs the absence at VERB either way.
    expect_absent_triples = {
        (r.get("source_root", ""), r.get("dest_root", ""), r.get("label", ""))
        for rows in (data.get("backup_derived", []), data.get("offsite_derived", []))
        if isinstance(rows, list)
        for r in rows
        if isinstance(r, dict) and r.get("expect_absent")
    }
    for row in merged.values():
        triple = (row.get("source_root", ""), row.get("dest_root", ""), row.get("label", ""))
        if triple in expect_absent_triples:
            row["expect_absent"] = True

    return list(merged.values())


def fallback_offsite_hold_dataset(src_dataset, counterpart_pool):
    """Standard zfs-send-receive fallback counterpart dataset path.

    Used only when no checkagainst row maps *src_dataset* to *counterpart_pool*.
    """
    src_pool = src_dataset.split("/", 1)[0]
    prefix = f"{src_pool}/{counterpart_pool}"
    if src_dataset == prefix or src_dataset.startswith(prefix + "/"):
        return src_dataset[len(src_pool) + 1 :]
    return f"{counterpart_pool}/{src_dataset}"


def resolve_offsite_hold_counterparts(config, snapshot, counterpart_pool):
    """Return unique counterpart dataset paths on *counterpart_pool* for *snapshot*.

    Consults merged ``offsite``-labeled checkagainst rows. Literal rows and
    ``<offsite>`` expansions matching configured offsite-candidate pools take
    precedence; when no candidate pools are configured and no literal row
    matches, ``<offsite>`` falls back to the pool named by the snapshot/hold.
    Returns an empty list if no checkagainst row maps the pair (callers may
    then fall back to :func:`fallback_offsite_hold_dataset`).
    """
    if "@" not in snapshot or not counterpart_pool:
        return []
    src_dataset = snapshot.split("@", 1)[0]
    src_pool = src_dataset.split("/", 1)[0]
    if not src_dataset or counterpart_pool == src_pool:
        return []

    candidates = set(get_offsite_candidate_names(config))
    primary = []
    primary_seen = set()
    fallback_placeholder = []
    fallback_seen = set()

    for row in merge_checkagainst_entries(config):
        if str(row.get("label", "")).strip() != "offsite":
            continue
        source_root = str(row.get("source_root", "")).strip()
        dest_root = str(row.get("dest_root", "")).strip()
        if not source_root or not dest_root:
            continue

        src_has_tok = "<offsite>" in source_root
        dst_has_tok = "<offsite>" in dest_root
        exp_source = source_root.replace("<offsite>", src_pool) if src_has_tok else source_root
        if not _dataset_at_or_under(src_dataset, exp_source):
            continue

        exp_dest = dest_root.replace("<offsite>", counterpart_pool) if dst_has_tok else dest_root
        if exp_dest.split("/", 1)[0] != counterpart_pool:
            continue

        if src_dataset == exp_source:
            candidate = exp_dest
        else:
            candidate = f"{exp_dest}/{src_dataset[len(exp_source) + 1 :]}"

        src_ok = (not src_has_tok) or (src_pool in candidates)
        dst_ok = (not dst_has_tok) or (counterpart_pool in candidates)
        if src_ok and dst_ok:
            if candidate not in primary_seen:
                primary_seen.add(candidate)
                primary.append(candidate)
        elif not candidates and candidate not in fallback_seen:
            fallback_seen.add(candidate)
            fallback_placeholder.append(candidate)

    return primary if primary else fallback_placeholder


def add_checkagainst_entry(config, row_dict, source="user"):
    """Append a row to user_entries if an equivalent row does not exist.

    Equivalence is keyed by (source_root, dest_root, label).  Returns True if
    the row was added, False if a matching entry already exists.
    """
    data = get_checkagainst(config)
    row_dict = _normalize_checkagainst_row(row_dict)
    new_source = row_dict.get("source_root", "")
    new_dest = row_dict.get("dest_root", "")
    new_label = row_dict.get("label", "")

    for row in data.get("user_entries", []):
        row = _normalize_checkagainst_row(row)
        if (
            row.get("source_root", "") == new_source
            and row.get("dest_root", "") == new_dest
            and row.get("label", "") == new_label
        ):
            return False

    data["user_entries"].append(row_dict)
    save_checkagainst(config, data)
    return True


def get_archive_path(config):
    return config.get("archive_path", "")


def save_archive_path(config, path):
    config["archive_path"] = path
    save_config(config)


DEFAULT_RETENTION = [
    {"name": "d", "retain": 3, "minage": 0},
    {"name": "w", "retain": 2, "minage": 0},
    {"name": "m", "retain": 2, "minage": 0},
    {"name": "s", "retain": 4, "minage": 65},
]


def get_all_retention(config):
    retention = config.get("retention")
    if not isinstance(retention, dict):
        retention = {}
        config["retention"] = retention
    if "default" not in retention:
        retention["default"] = [dict(b) for b in DEFAULT_RETENTION]
    return retention


def get_retention(config, pool):
    retention = get_all_retention(config)
    buckets = retention.get(pool)
    if not buckets:
        buckets = retention.get("default") or DEFAULT_RETENTION
    return [dict(b) for b in buckets]


def save_retention(config, pool, buckets):
    retention = get_all_retention(config)
    retention[pool] = [dict(b) for b in buckets]
    config["retention"] = retention
    save_config(config)


def get_prune_label(config):
    """Return the global retention prune label, defaulting to dailybackup."""
    return config.get("prune_label", "dailybackup")


def save_prune_label(config, label):
    """Persist the global retention prune label."""
    config["prune_label"] = label
    save_config(config)


def get_prune_pools_order(config):
    """Return the persisted order of pools in the Retention Prune list."""
    order = config.get("prune_pools_order")
    if not isinstance(order, list):
        return []
    return [str(p) for p in order]


def save_prune_pools_order(config, order):
    """Persist the Retention Prune list order."""
    config["prune_pools_order"] = [str(p) for p in order]
    save_config(config)


def get_retention_verb_messages(config):
    """Return whether VERB-level retention decision messages are enabled."""
    return bool(config.get("retention_verb_messages", False))


def save_retention_verb_messages(config, enabled):
    """Persist the VERB-level retention decision message toggle."""
    config["retention_verb_messages"] = bool(enabled)
    save_config(config)


MASS_DELETE_DEFAULTS = {
    "includes": "",
    "excludes": "",
    "startwith": "",
    "endwith": "",
    "snapshot_has": "",
    "releaseholds": "Y",
    "releaseholds_tags": "offsite-*",
    "allow_offline_counterpart": "N",
    "ignore_retention_policies": False,
}


def get_retention_mass_delete_config(config):
    """Return the Retention Mass Delete card settings, merged with defaults."""
    defaults = _deep_copy(MASS_DELETE_DEFAULTS)
    data = config.get("retention_mass_delete")
    if not isinstance(data, dict):
        data = {}
    merged = dict(defaults)
    merged.update(data)
    config["retention_mass_delete"] = merged
    return merged


def save_retention_mass_delete_config(config, data):
    """Persist the Retention Mass Delete card settings."""
    config["retention_mass_delete"] = dict(data)
    save_config(config)


# Enclosures section shape: {enclosure_id: {"name": str, "max_rate": str}}.
# The id is the discovery-side WWN hash (python/enclosure_inventory.py); the
# section is empty until the user names an enclosure or sets a cap, so an
# upgraded config changes nothing functionally.
ENCLOSURES_DEFAULTS = {}


def get_enclosures_config(config):
    """Return the enclosures section, normalizing entries to {name, max_rate}."""
    data = config.get("enclosures")
    if not isinstance(data, dict):
        data = {}
        config["enclosures"] = data
    for enclosure_id, entry in list(data.items()):
        if not isinstance(entry, dict):
            data[enclosure_id] = {}
            entry = data[enclosure_id]
        entry.setdefault("name", "")
        entry.setdefault("max_rate", "")
    return data


def save_enclosures_config(config, data):
    """Persist the enclosures section ({id: {name, max_rate}})."""
    config["enclosures"] = dict(data)
    save_config(config)


NOTIFICATION_MODES = ("off", "failures", "all")
NOTIFICATION_TYPES = ("backup", "offsite", "restore", "retention", "scrub", "dataset")
NOTIFICATION_SECURITY = ("starttls", "ssl", "none")
NOTIFICATION_DEFAULT_PORT = 587


def _normalize_notification_channel(data):
    """Normalize one notification channel (desktop/email) in place.

    Ensures *mode* is one of NOTIFICATION_MODES (default "off") and *types*
    carries a boolean for every run type (default True, so the modes alone
    reproduce the simple behavior and toggles only narrow it).
    """
    if not isinstance(data, dict):
        data = {}
    mode = data.get("mode")
    if mode not in NOTIFICATION_MODES:
        data["mode"] = "off"
    types = data.get("types")
    if not isinstance(types, dict):
        types = {}
    for run_type in NOTIFICATION_TYPES:
        types[run_type] = bool(types.get(run_type, True))
    data["types"] = types
    return data


def get_notifications_config(config):
    """Return the notifications section, normalized.

    Shape: {"desktop": {mode, types}, "email": {mode, types, smtp_*}}.
    Absent keys resolve to both channels off with all type toggles on.
    """
    data = config.get("notifications")
    if not isinstance(data, dict):
        data = {}
    desktop = _normalize_notification_channel(data.get("desktop"))
    email = _normalize_notification_channel(data.get("email"))
    email.setdefault("smtp_host", "")
    try:
        email["smtp_port"] = int(email.get("smtp_port") or NOTIFICATION_DEFAULT_PORT)
    except (TypeError, ValueError):
        email["smtp_port"] = NOTIFICATION_DEFAULT_PORT
    security = email.get("smtp_security")
    if security not in NOTIFICATION_SECURITY:
        email["smtp_security"] = "starttls"
    email.setdefault("smtp_username", "")
    email.setdefault("smtp_from", "")
    to_addrs = email.get("smtp_to")
    if isinstance(to_addrs, str):
        to_addrs = [addr.strip() for addr in to_addrs.split(",") if addr.strip()]
    elif not isinstance(to_addrs, list):
        to_addrs = []
    else:
        to_addrs = [str(addr).strip() for addr in to_addrs if str(addr).strip()]
    email["smtp_to"] = to_addrs
    data["desktop"] = desktop
    data["email"] = email
    config["notifications"] = data
    return data


def save_notifications_config(config, data):
    """Persist the notifications section (normalized like get_notifications_config)."""
    config["notifications"] = get_notifications_config({"notifications": data})
    save_config(config)


DEFAULT_WORKLOAD_PROFILES = {
    "general": {
        "description": "General-purpose mixed files. Baseline for most datasets.",
        "applies_to": ["filesystem"],
        "properties": {
            "recordsize": "128K",
            "compression": "lz4",
            "atime": "off",
            "logbias": "latency",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": "Good choice for pool-wide defaults (-O) at creation so children inherit it.",
    },
    "media": {
        "description": "Large sequential files: video, photos, audio, disk images stored as files.",
        "applies_to": ["filesystem"],
        "properties": {
            "recordsize": "1M",
            "compression": "lz4",
            "atime": "off",
            "logbias": "latency",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "Most media is already compressed; lz4's early-abort detects "
            "incompressible blocks cheaply. Use backup-archive (zstd) "
            "instead if the content is compressible."
        ),
    },
    "database-postgresql": {
        "description": "PostgreSQL data directory. Matches recordsize to the 8K page size.",
        "applies_to": ["filesystem"],
        "properties": {
            "recordsize": "8K",
            "compression": "lz4",
            "atime": "off",
            "logbias": "throughput",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "Put pg_wal on a sibling dataset (logbias=throughput, "
            "compression=lz4). Never sync=disabled — PostgreSQL durability "
            "depends on fsync. Consider primarycache=metadata only if ARC "
            "pressure is observed (PostgreSQL caches in shared_buffers)."
        ),
    },
    "database-innodb": {
        "description": "MySQL/MariaDB InnoDB data files. Matches recordsize to the 16K page size.",
        "applies_to": ["filesystem"],
        "properties": {
            "recordsize": "16K",
            "compression": "lz4",
            "atime": "off",
            "logbias": "throughput",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "If innodb_page_size is customized (32K/64K), set recordsize to "
            "match. Redo logs on a sibling dataset. sync=disabled is unsafe "
            "despite old blog advice."
        ),
    },
    "vm-os-btrfs": {
        "description": (
            "Linux OS system disks (BTRFS root + /home) on zvols. Mixed, latency-sensitive IO."
        ),
        "applies_to": ["volume"],
        "properties": {
            "volblocksize": "16K",
            "compression": "lz4",
            "logbias": "latency",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "volblocksize is fixed at creation. 16K balances BTRFS's "
            "metadata-heavy commit bursts; use 8K for lowest write latency "
            "on mirrored SSD/NVMe, 32K if these zvols live on wide raidz. "
            "BTRFS is CoW-on-CoW: zvol lz4 stays useful via early-abort "
            "even if the guest compresses. On OpenZFS 2.4+, "
            "special_small_blocks with a special vdev is worth considering "
            "for the small metadata writes."
        ),
    },
    "vm-chaindata-ext4": {
        "description": (
            "Crypto blockchain data disks (EXT4): chainstate-style small "
            "random IO plus large sequential block files."
        ),
        "applies_to": ["volume"],
        "properties": {
            "volblocksize": "16K",
            "compression": "lz4",
            "logbias": "latency",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "volblocksize is fixed at creation. Chainstate-type workloads "
            "do 4K random IO: do not go above 16K (read-modify-write "
            "hurts); drop to 8K if sync/validation speed is the priority. "
            "Block data barely compresses — lz4's early-abort keeps it "
            "cheap. ARC matters: hot chainstate benefits from a large ARC. "
            "Never sync=disabled where wallet/consensus state lives; keep "
            "these zvols off wide raidz if performance matters."
        ),
    },
    "vm-bigfile-ext4": {
        "description": (
            "Large-file data disks (EXT4): e.g. ~130 GB torrent files. "
            "Piece-sized writes, sequential-ish reads."
        ),
        "applies_to": ["volume"],
        "properties": {
            "volblocksize": "64K",
            "compression": "lz4",
            "logbias": "latency",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "volblocksize is fixed at creation. Torrent clients write "
            "multi-MB pieces that EXT4 writeback coalesces into large runs, "
            "so 64K cuts metadata, improves compression, and reduces raidz "
            "padding waste; 128K (the maximum) suits true large-file-only "
            "volumes. Never use 64K+ for small-random-IO guests."
        ),
    },
    "backup-archive": {
        "description": (
            "Backup targets and long-term archives: rsync trees, restic/borg repos, tarballs."
        ),
        "applies_to": ["filesystem"],
        "properties": {
            "recordsize": "1M",
            "compression": "zstd",
            "atime": "off",
            "logbias": "latency",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "zstd (= level 3) trades a little CPU for meaningfully better "
            "ratio on stored data; zstd-6 for deep-cold archives. Datasets "
            "received via zfs receive keep the sender's block layout — "
            "this profile governs file-level backup trees and new writes. "
            "Keep dedup off and copies=1; rely on pool redundancy plus "
            "snapshots."
        ),
    },
    "small-files": {
        "description": (
            "Many small files: maildirs, source trees, document stores. "
            "Best with a special (metadata) vdev."
        ),
        "applies_to": ["filesystem"],
        "properties": {
            "recordsize": "128K",
            "compression": "lz4",
            "atime": "off",
            "logbias": "latency",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "32K",
        },
        "notes": (
            "special_small_blocks only takes effect when the pool has a "
            "special allocation vdev; without one it is inert. The UI "
            "should warn when applying this profile to a pool with no "
            "special vdev."
        ),
    },
    "scratch": {
        "description": (
            "Throwaway data only: build caches, render scratch, "
            "downloads-in-progress — anything regenerable."
        ),
        "applies_to": ["filesystem"],
        "properties": {
            "recordsize": "128K",
            "compression": "lz4",
            "atime": "off",
            "logbias": "latency",
            "sync": "disabled",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "sync=disabled ignores application fsync requests: on crash or "
            "power loss you can lose the last few seconds of writes, and "
            "apps that relied on fsync ordering can be left inconsistent. "
            "ZFS itself stays intact — the risk is purely to recent "
            "application data. NEVER apply to backups, databases, or VM "
            "disks with state you care about. The UI must show a warning "
            "whenever this profile is applied."
        ),
    },
}


def get_workload_profiles(config):
    """Return the workload profile dict, seeding defaults if absent.

    The returned dict is a deep copy so callers cannot mutate the canonical
    config state.
    """
    profiles = config.get("workload_profiles")
    if not isinstance(profiles, dict):
        profiles = _deep_copy(DEFAULT_WORKLOAD_PROFILES)
        config["workload_profiles"] = profiles
    return _deep_copy(profiles)


def save_workload_profiles(config, profiles):
    """Persist a workload profile dict to the config."""
    if not isinstance(profiles, dict):
        raise TypeError("profiles must be a dict")
    config["workload_profiles"] = profiles
    save_config(config)


def is_builtin_workload_profile(name: str) -> bool:
    """Return True for seeded profiles, which cannot be replaced.

    Built-in profiles ship with the software; they can be opened for editing
    as a starting point (saving requires a new name or an existing custom
    profile), but they cannot be overwritten or deleted. Reset to Defaults
    restores them.
    """
    return name in DEFAULT_WORKLOAD_PROFILES


def delete_workload_profile(config, name):
    """Delete a workload profile by name. Returns True if it existed.

    Built-in (seeded) profiles are immutable and are never deleted.
    """
    profiles = get_workload_profiles(config)
    if name not in profiles:
        return False
    if is_builtin_workload_profile(name):
        log_msg(f"WARN: Workload profile {name!r} is built in and cannot be deleted")
        return False
    del profiles[name]
    save_workload_profiles(config, profiles)
    return True


def reset_workload_profiles(config):
    """Reset workload profiles to the seed set, discarding user additions."""
    profiles = _deep_copy(DEFAULT_WORKLOAD_PROFILES)
    save_workload_profiles(config, profiles)


def get_alignment_survey(config):
    """Return the workload survey as {dataset: profile_name}.

    The survey is the user-declared half of the Alignment view's
    recommendation basis (observed IO-size histograms are the other half).
    The returned dict is a copy so callers cannot mutate config state.
    """
    survey = config.get("alignment_survey")
    if not isinstance(survey, dict):
        return {}
    return dict(survey)


def save_alignment_survey(config, survey):
    """Persist the workload survey {dataset: profile_name} to the config."""
    if not isinstance(survey, dict):
        raise TypeError("survey must be a dict")
    config["alignment_survey"] = survey
    save_config(config)


DEFAULT_POOL_PROFILES = {
    "general": {
        "description": ("General-purpose pool: trim on, balanced defaults for most workloads."),
        "blocksize": "recommended",
        "pool_properties": {
            "autotrim": "on",
            "autoexpand": "off",
            "autoreplace": "off",
            "failmode": "wait",
            "multihost": "off",
            "listsnapshots": "off",
            "delegation": "on",
        },
        "filesystem_properties": {
            "recordsize": "128K",
            "compression": "lz4",
            "atime": "off",
            "logbias": "latency",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "Pool properties are written explicitly at creation (-o) so "
            "nothing is left to zpool create defaults, which drift between "
            "releases. Blocksize 'recommended' starts at 4096 bytes and only "
            "rises (prior-pool labels and physical sector size are probed)."
        ),
    },
    "archival": {
        "description": ("Cold storage and backup-target pool: trim off, large blocks, zstd."),
        "blocksize": "recommended",
        "pool_properties": {
            "autotrim": "off",
            "autoexpand": "off",
            "autoreplace": "off",
            "failmode": "wait",
            "multihost": "off",
            "listsnapshots": "off",
            "delegation": "on",
        },
        "filesystem_properties": {
            "recordsize": "1M",
            "compression": "zstd",
            "atime": "off",
            "logbias": "latency",
            "sync": "standard",
            "primarycache": "all",
            "special_small_blocks": "0",
        },
        "notes": (
            "autotrim stays off: archival pools are written once and read "
            "many times, and TRIM on mixed HDD layouts buys little. Matches "
            "the backup-archive workload profile for the pool root."
        ),
    },
}


def get_pool_profiles(config):
    """Return the pool profile dict, seeding defaults if absent.

    The returned dict is a deep copy so callers cannot mutate the canonical
    config state.
    """
    profiles = config.get("pool_profiles")
    if not isinstance(profiles, dict):
        profiles = _deep_copy(DEFAULT_POOL_PROFILES)
        config["pool_profiles"] = profiles
    return _deep_copy(profiles)


def save_pool_profiles(config, profiles):
    """Persist a pool profile dict to the config."""
    if not isinstance(profiles, dict):
        raise TypeError("profiles must be a dict")
    config["pool_profiles"] = profiles
    save_config(config)


def is_builtin_pool_profile(name: str) -> bool:
    """Return True for seeded pool profiles, which cannot be replaced.

    Built-in profiles ship with the software; they can be opened for editing
    as a starting point (saving requires a new name or an existing custom
    profile), but they cannot be overwritten or deleted. Reset to Defaults
    restores them.
    """
    return name in DEFAULT_POOL_PROFILES


def delete_pool_profile(config, name):
    """Delete a pool profile by name. Returns True if it existed.

    Built-in (seeded) profiles are immutable and are never deleted.
    """
    profiles = get_pool_profiles(config)
    if name not in profiles:
        return False
    if is_builtin_pool_profile(name):
        log_msg(f"WARN: Pool profile {name!r} is built in and cannot be deleted")
        return False
    del profiles[name]
    save_pool_profiles(config, profiles)
    return True


def reset_pool_profiles(config):
    """Reset pool profiles to the seed set, discarding user additions."""
    profiles = _deep_copy(DEFAULT_POOL_PROFILES)
    save_pool_profiles(config, profiles)


def import_legacy_retention(config, parent_dir):
    """One-time migration: scan parent_dir for zfsretainpol-* files and add
    missing pools to config['retention']. Returns list of imported pools."""
    from legacy_retention import scan_legacy_retention

    retention = get_all_retention(config)
    imported = scan_legacy_retention(parent_dir, retention)
    if imported:
        config["retention"] = retention
    return imported


SCRUB_MANAGER_DEFAULTS = {
    "simultaneous": 1,
    "refresh_seconds": 10,
    "system_scrub_weekly": False,
    "system_scrub_monthly": False,
}


def get_scrub_manager_config(config):
    """Return the scrub manager config dict, creating defaults if absent."""
    scrub = config.get("scrub_manager")
    if not isinstance(scrub, dict):
        scrub = _deep_copy(SCRUB_MANAGER_DEFAULTS)
        config["scrub_manager"] = scrub
    for key, default_val in SCRUB_MANAGER_DEFAULTS.items():
        if key not in scrub:
            scrub[key] = default_val
    return scrub


def save_scrub_manager_config(config, scrub_data):
    """Store scrub manager config and persist to disk."""
    config["scrub_manager"] = dict(scrub_data)
    save_config(config)


SCRUB_STATE_PATH = get_scrub_state_path()


def load_scrub_state(locked: bool = True):
    """Load scrub queue state from disk.

    Returns a dict with empty-list defaults for the bucket keys. If the file
    is missing, unreadable, or malformed, the defaults are returned.

    When *locked* is False, the caller is responsible for holding the
    scrub-state lock; this avoids deadlocks when the function is called from
    code that already holds ``scrub_state_lock_write()``.
    """
    run_migration()
    defaults = {
        "pending": [],
        "active": [],
        "paused": [],
        "finished": [],
        "target": 1,
    }
    if not os.path.exists(SCRUB_STATE_PATH):
        return dict(defaults)
    lock_ctx = scrub_state_lock_read() if locked else nullcontext()
    try:
        with lock_ctx, open(SCRUB_STATE_PATH, "r") as f:
            data = json.load(f)
        for key, value in defaults.items():
            if key not in data:
                data[key] = value
        # Ensure bucket values are lists (protect against corrupt JSON).
        for key in ("pending", "active", "paused", "finished"):
            if not isinstance(data[key], list):
                data[key] = []
        return data
    except (json.JSONDecodeError, OSError) as e:
        log_msg(f"WARN: Could not load scrub state: {e}")
        return dict(defaults)


def save_scrub_state(state, locked: bool = True):
    """Persist scrub queue state to disk.

    When *locked* is False, the caller is responsible for holding the
    scrub-state lock.
    """
    os.makedirs(os.path.dirname(SCRUB_STATE_PATH), exist_ok=True)
    lock_ctx = scrub_state_lock_write() if locked else nullcontext()
    try:
        with lock_ctx, open(SCRUB_STATE_PATH, "w") as f:
            json.dump(state, f, indent=2)
    except OSError as e:
        log_msg(f"WARN: Could not save scrub state: {e}")


SNAPFILE = get_snapfile_path()
OFFSITE_SNAPFILE = get_offsite_snapfile_path()
SNAPNAME_LOCK = os.path.join(get_lock_dir(), ".snapname.lock")
SNAPNAME_RESERVED = os.path.join(get_lock_dir(), ".snapname.reserved")
SNAPNAME_RESERVE_SECONDS = 60


def _read_snapfile(path):
    run_migration()
    try:
        if os.path.exists(path):
            with open(path) as f:
                name = f.read().strip()
            if name:
                return name
    except OSError:
        pass
    return None


def _write_snapfile(path, name):
    run_migration()
    try:
        with open(path, "w") as f:
            f.write(name)
    except OSError:
        pass


def _remove_snapfile(path):
    run_migration()
    try:
        os.remove(path)
    except OSError:
        pass


def _ensure_snapname_dirs():
    """Create the directory that holds snapshot-name lock/reservation files."""
    try:
        os.makedirs(os.path.dirname(SNAPNAME_LOCK), exist_ok=True)
    except OSError:
        pass


@contextmanager
def _snapname_lock():
    """Acquire the global snapshot-name generation lock."""
    _ensure_snapname_dirs()
    fd = -1
    try:
        fd = os.open(SNAPNAME_LOCK, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        if fd >= 0:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass


def _load_reservations():
    """Load the snapshot-name reservation file.

    Returns a dict mapping snapshot name to the epoch seconds when it was
    reserved. Stale entries are dropped.
    """
    reservations = {}
    if not os.path.exists(SNAPNAME_RESERVED):
        return reservations
    cutoff = time.time() - SNAPNAME_RESERVE_SECONDS
    try:
        with open(SNAPNAME_RESERVED, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        reserved_at = int(parts[1])
                    except ValueError:
                        continue
                    if reserved_at >= cutoff:
                        reservations[parts[0]] = reserved_at
    except OSError:
        pass
    return reservations


def _save_reservations(reservations):
    """Write the snapshot-name reservation file."""
    _ensure_snapname_dirs()
    try:
        with open(SNAPNAME_RESERVED, "w", encoding="utf-8") as f:
            f.writelines(f"{name} {reserved_at}\n" for name, reserved_at in reservations.items())
    except OSError:
        pass


def _reserve_snapshot_name_unlocked(name):
    """Record a snapshot name as reserved for one minute.

    Caller must already hold the snapshot-name lock. The reservation file is
    line-based so it can be shared with the bash zfssnapbuild implementation.
    """
    reservations = _load_reservations()
    reservations[name] = int(time.time())
    _save_reservations(reservations)


def _reserve_snapshot_name(name):
    """Record a snapshot name as reserved for one minute."""
    with _snapname_lock():
        _reserve_snapshot_name_unlocked(name)


def _is_snapshot_name_reserved(name):
    """Return True if *name* is still reserved (within the last minute)."""
    with _snapname_lock():
        reservations = _load_reservations()
        reserved_at = reservations.get(name)
        if reserved_at is None:
            return False
        if time.time() - reserved_at <= SNAPNAME_RESERVE_SECONDS:
            return True
        del reservations[name]
        _save_reservations(reservations)
        return False


def save_snapshot_name(name):
    _write_snapfile(SNAPFILE, name)


def remove_snapfile():
    _remove_snapfile(SNAPFILE)


def _build_snapshot_name(label):
    now = datetime.now().astimezone()
    datestr = snapshot_timestamp(now)
    bucket = bucket_for(now, label)
    return f"@{label}-{datestr}-{bucket}"


def generate_snapshot_name(label="dailybackup"):
    with _snapname_lock():
        name = _build_snapshot_name(label)
        _reserve_snapshot_name_unlocked(name)
    save_snapshot_name(name)
    return name


def save_offsite_snapshot_name(name):
    _write_snapfile(OFFSITE_SNAPFILE, name)


def generate_offsite_snapshot_name():
    with _snapname_lock():
        name = _build_snapshot_name("offsite")
        _reserve_snapshot_name_unlocked(name)
    save_offsite_snapshot_name(name)
    return name
