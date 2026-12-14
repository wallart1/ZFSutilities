"""Config schema migrations. Bump CONFIG_VERSION when JSON structure changes."""

import copy

CONFIG_VERSION = 36


def _migrate_1_to_2(config):
    if "archive_path" not in config:
        config["archive_path"] = ""
    config["config_version"] = 2
    return config


def _migrate_2_to_3(config):
    config.pop("project_dir", None)
    config.pop("home_dir", None)
    config["config_version"] = 3
    return config


def _migrate_3_to_4(config):
    if "pre_backup_script_enabled" not in config:
        config["pre_backup_script_enabled"] = False
    if "pre_backup_script" not in config:
        config["pre_backup_script"] = ""
    if "run_installed_programs" not in config:
        config["run_installed_programs"] = True
    config["config_version"] = 4
    return config


def _migrate_4_to_5(config):
    if "log_retention_days" not in config:
        config["log_retention_days"] = 30
    config["config_version"] = 5
    return config


def _migrate_5_to_6(config):
    if "post_backup_script_enabled" not in config:
        config["post_backup_script_enabled"] = False
    if "post_backup_script" not in config:
        config["post_backup_script"] = ""
    config["config_version"] = 6
    return config


def _migrate_6_to_7(config):
    for section in ("backup", "offsite"):
        if (
            section in config
            and "variables" in config[section]
            and "verify_after_transfer" not in config[section]["variables"]
        ):
            config[section]["variables"]["verify_after_transfer"] = "Y"
    config["config_version"] = 7
    return config


def _migrate_7_to_8(config):
    if "history_retention_days" not in config:
        config["history_retention_days"] = 90
    config["config_version"] = 8
    return config


def _migrate_8_to_9(config):
    if "dashboard" not in config:
        config["dashboard"] = {"low_space_threshold": 80}
    config["config_version"] = 9
    return config


def _migrate_9_to_10(config):
    if "scrub_manager" not in config:
        config["scrub_manager"] = {
            "simultaneous": 1,
            "refresh_seconds": 10,
            "system_scrub_weekly": False,
            "system_scrub_monthly": False,
        }
    config["config_version"] = 10
    return config


def _migrate_10_to_11(config):
    backup = config.get("backup", {})
    backup.pop("run_installed_programs", None)
    config["backup"] = backup
    config["config_version"] = 11
    return config


def _migrate_11_to_12(config):
    backup = config.get("backup", {})
    if "pull_steps_active" not in backup:
        backup["pull_steps_active"] = True
    config["backup"] = backup
    config["config_version"] = 12
    return config


def _migrate_12_to_13(config):
    if "prune_label" not in config:
        config["prune_label"] = "dailybackup"
    config["config_version"] = 13
    return config


def _migrate_13_to_14(config):
    pools = config.get("pools")
    if isinstance(pools, list):
        migrated = []
        for pool in pools:
            if isinstance(pool, dict):
                migrated.append(pool)
            else:
                migrated.append({"name": str(pool), "offsite_candidate": False})
        config["pools"] = migrated
    config["config_version"] = 14
    return config


def _migrate_14_to_15(config):
    entries = config.get("checkagainst")
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and "comment" not in entry:
                entry["comment"] = ""
    config["config_version"] = 15
    return config


def _migrate_15_to_16(config):
    if "prune_pools_order" not in config:
        config["prune_pools_order"] = []
    config["config_version"] = 16
    return config


def _migrate_16_to_17(config):
    for section in ("backup", "offsite", "restore"):
        if section not in config:
            config[section] = {}
        if "pause_scrubs" not in config[section]:
            config[section]["pause_scrubs"] = False
    config["config_version"] = 17
    return config


def _migrate_17_to_18(config):
    existing = config.get("checkagainst")
    if isinstance(existing, dict):
        nested = existing
    else:
        nested = {}

    defaults = {
        "backup_derived_active": True,
        "offsite_derived_active": True,
        "backup_derived": [],
        "offsite_derived": [],
        "user_entries": [],
    }
    for key, value in defaults.items():
        if key not in nested:
            nested[key] = value

    if isinstance(existing, list):
        for entry in existing:
            if isinstance(entry, dict):
                nested["user_entries"].append(entry)

    config["checkagainst"] = nested
    config["config_version"] = 18
    return config


def _migrate_18_to_19(config):
    """Convert checkagainst rows from strip/prepend to source_root/dest_root."""
    data = config.get("checkagainst")
    if not isinstance(data, dict):
        data = {}
        config["checkagainst"] = data

    sections = ("backup_derived", "offsite_derived", "user_entries")
    for section in sections:
        migrated = []
        for row in data.get(section, []):
            if not isinstance(row, dict):
                continue
            if "source_root" in row and "dest_root" in row:
                migrated.append(row)
                continue
            source_root = str(row.get("dataset", "")).strip()
            quals = int(row.get("quals", "0") or "0")
            counterpart = str(row.get("counterpart", "-") or "-").strip()
            if counterpart == "-":
                counterpart = ""

            parts = [p for p in source_root.split("/") if p]
            stripped = "/".join(parts[quals:]) if quals < len(parts) else ""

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
            migrated.append(new_row)
        data[section] = migrated

    config["config_version"] = 19
    return config


def _migrate_19_to_20(config):
    """Drop stale offsite_pools now that candidates are resolved at runtime."""
    offsite = config.get("offsite")
    if isinstance(offsite, dict):
        offsite.pop("offsite_pools", None)
    config["config_version"] = 20
    return config


def _migrate_20_to_21(config):
    """Seed the retention VERB message toggle (default off)."""
    if "retention_verb_messages" not in config:
        config["retention_verb_messages"] = False
    config["config_version"] = 21
    return config


def _migrate_21_to_22(config):
    """Add dashboard refresh interval (seconds)."""
    dashboard = config.get("dashboard")
    if not isinstance(dashboard, dict):
        dashboard = {}
        config["dashboard"] = dashboard
    if "refresh_seconds" not in dashboard:
        dashboard["refresh_seconds"] = 30
    config["config_version"] = 22
    return config


def _migrate_22_to_23(config):
    """Add per-rsync-step excludes list to backup pull_steps."""
    backup = config.get("backup")
    if isinstance(backup, dict):
        if "pull_steps" not in backup:
            backup["pull_steps"] = []
        pull_steps = backup.get("pull_steps")
        if isinstance(pull_steps, list):
            migrated = []
            for step in pull_steps:
                if isinstance(step, dict):
                    step = dict(step)
                    if "excludes" not in step:
                        step["excludes"] = []
                migrated.append(step)
            backup["pull_steps"] = migrated
    config["config_version"] = 23
    return config


def _migrate_23_to_24(config):
    """Regenerate checkagainst derived rows from current Backup/Offsite steps.

    Fixes stale rows where a destination of just <offsite> was treated as a
    full suffix match, producing incorrect counterpart paths like
    fivebays/fivebays.
    """
    from feature_config import refresh_checkagainst_derived

    refresh_checkagainst_derived(config)
    config["config_version"] = 24
    return config


def _migrate_24_to_25(config):
    """Seed default workload profiles for the Disks tab Apply Profile feature."""
    if "workload_profiles" not in config:
        from feature_config import DEFAULT_WORKLOAD_PROFILES

        config["workload_profiles"] = copy.deepcopy(DEFAULT_WORKLOAD_PROFILES)
    config["config_version"] = 25
    return config


def _migrate_25_to_26(config):
    """Seed default pool profiles for Create Pool and Migrate Pool."""
    if "pool_profiles" not in config:
        from feature_config import DEFAULT_POOL_PROFILES

        config["pool_profiles"] = copy.deepcopy(DEFAULT_POOL_PROFILES)
    config["config_version"] = 26
    return config


def _migrate_26_to_27(config):
    """Seed the file-paths section (cron log, scrub-manager log, logrotate).

    Reuses get_paths_config so the migration seeds exactly what the runtime
    lazy-seeding would; existing user-set keys are preserved and missing
    keys filled. Lazy import: config_core imports this module at load time.
    """
    from config_core import get_paths_config

    get_paths_config(config, persist=False)
    config["config_version"] = 27
    return config


def _migrate_27_to_28(config):
    """Seed the archive transfer rate limit key (archive-vm/unarchive-vm).

    Empty string means unlimited — the pre-key behavior — so an upgraded
    config changes nothing functionally; the seed only makes the key visible
    (and documented) instead of appearing after the first prompt save. A
    user-set value is preserved.
    """
    if "archive_rate_limit" not in config:
        config["archive_rate_limit"] = ""
    config["config_version"] = 28
    return config


def _rename_rate_limit_key(variables):
    """Rename pv_rate_limit to transfer_rate_limit in a variables dict.

    In place; a transfer_rate_limit already present wins, so a half-migrated
    state can never clobber a newer value.
    """
    if isinstance(variables, dict) and "pv_rate_limit" in variables:
        variables.setdefault("transfer_rate_limit", variables.pop("pv_rate_limit"))


def _migrate_28_to_29(config):
    """Rename the rate-limit variable pv_rate_limit to transfer_rate_limit.

    Transfer pacing moved off pv onto the deadline pacer lib/pace_stream.py
    (pv -L only enforced a long-run average and burst above the cap after
    every ZFS txg/throttle stall), so the variable stops promising pv. The
    key lives in the backup/offsite/restore variables of this config and in
    every saved profile file (profiles store one tab's config under
    "config", so both variables shapes are renamed). Values are preserved;
    profile files are rewritten in place, best-effort — load_profile also
    normalizes the legacy key, so an unwritable profile file still runs at
    its saved rate.
    """
    import json
    import os

    from paths import get_profiles_dir

    for section in ("backup", "offsite", "restore"):
        _rename_rate_limit_key(config.get(section, {}).get("variables", {}))

    try:
        profiles_dir = get_profiles_dir()
        names = os.listdir(profiles_dir)
    except OSError:
        names = []
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(profiles_dir, name)
        try:
            with open(path) as fh:
                profile = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        cfg = profile.get("config", {})
        before = json.dumps(cfg, sort_keys=True)
        _rename_rate_limit_key(cfg.get("variables", {}))
        for section in ("backup", "offsite", "restore"):
            _rename_rate_limit_key(cfg.get(section, {}).get("variables", {}))
        if json.dumps(cfg, sort_keys=True) == before:
            continue
        tmp_path = path + ".tmp"
        try:
            with open(tmp_path, "w") as fh:
                json.dump(profile, fh, indent=2)
            os.replace(tmp_path, path)
        except OSError:
            pass
    config["config_version"] = 29
    return config


def _migrate_29_to_30(config):
    """Seed the enclosures section for per-enclosure rate governance.

    The section maps discovery-side enclosure ids (WWN hashes) to
    {name, max_rate}; empty means no enclosures configured, which is exactly
    the pre-section behavior — discovery is independent of config and
    nothing consumes the section until a cap is set. A user-set section is
    preserved.
    """
    if "enclosures" not in config:
        from feature_config import ENCLOSURES_DEFAULTS

        config["enclosures"] = copy.deepcopy(ENCLOSURES_DEFAULTS)
    config["config_version"] = 30
    return config


def _migrate_30_to_31(config):
    """Drop the restore do_part1/do_part2 selection keys.

    The restore always runs both parts now; the per-part checkboxes are gone
    from the Restore page and nothing reads the keys. Stale keys in saved
    restore profiles are simply ignored.
    """
    restore = config.get("restore")
    if isinstance(restore, dict):
        restore.pop("do_part1", None)
        restore.pop("do_part2", None)
    config["config_version"] = 31
    return config


def _migrate_31_to_32(config):
    """Seed the persistent-log path keys added after the paths section.

    Adds ``rewrite_data_log`` (the Rewrite Data file-list log) and fills
    ``rsync_pull_log``, which configs migrated before that key existed only
    gained through lazy seeding. Reuses get_paths_config so the seeds match
    the runtime; user-set paths are preserved. Lazy import: config_core
    imports this module at load time.
    """
    from config_core import get_paths_config

    get_paths_config(config, persist=False)
    config["config_version"] = 32
    return config


def _migrate_32_to_33(config):
    """Derive checkagainst rows for the backup steps' property-manifest stores.

    Steps that map a sub-pool source (e.g. threeamigos/proxmox) produced
    reverse rows covering only the mapped datasets; the step's manifest
    store — a sibling at the destination — matched no row, so its snapshot
    pruning stalled on the rc-5 no-entry confirm. Lazy import: config_core
    imports this module at load time.
    """
    from feature_config import refresh_checkagainst_derived

    refresh_checkagainst_derived(config)
    config["config_version"] = 33
    return config


def _migrate_33_to_34(config):
    """Seed the settings_backup section (pool-resident settings backups).

    Adds the retention (days) and the daily automatic backup's schedule
    keys consumed by backup-settings and cron_manager's settings line.
    User-set values are preserved; only missing keys are seeded. Lazy
    import: config_core imports this module at load time.
    """
    from config_core import get_settings_backup_config

    get_settings_backup_config(config, persist=False)
    config["config_version"] = 34
    return config


def _migrate_34_to_35(config):
    """Seed the ``autoproceed`` variable of the Backup, Offsite and Restore tabs.

    The tabs always ran their send/receive steps with autoproceed fixed in
    code ('Y' for Backup and Offsite, 'N' for the Restore's Part 1). The
    seeds keep that behaviour; the variable is now an Advanced option.
    User-set values and sections without a variables dict are left alone.
    """
    for section, seed in (("backup", "Y"), ("offsite", "Y"), ("restore", "N")):
        block = config.get(section)
        if not isinstance(block, dict):
            continue
        variables = block.get("variables")
        if isinstance(variables, dict) and "autoproceed" not in variables:
            variables["autoproceed"] = seed
    config["config_version"] = 35
    return config


def _migrate_35_to_36(config):
    """Flag the derived manifest-store checkagainst rows expect_absent.

    The store rows' counterparts never exist by design, but their absence
    still logged at INFO on every prune run. The refreshed rows carry
    ``expect_absent`` so checkagainst logs that absence at VERB; genuine
    counterpart absences keep the INFO audit line. Lazy import:
    config_core imports this module at load time.
    """
    from feature_config import refresh_checkagainst_derived

    refresh_checkagainst_derived(config)
    config["config_version"] = 36
    return config


MIGRATIONS = [
    _migrate_1_to_2,
    _migrate_2_to_3,
    _migrate_3_to_4,
    _migrate_4_to_5,
    _migrate_5_to_6,
    _migrate_6_to_7,
    _migrate_7_to_8,
    _migrate_8_to_9,
    _migrate_9_to_10,
    _migrate_10_to_11,
    _migrate_11_to_12,
    _migrate_12_to_13,
    _migrate_13_to_14,
    _migrate_14_to_15,
    _migrate_15_to_16,
    _migrate_16_to_17,
    _migrate_17_to_18,
    _migrate_18_to_19,
    _migrate_19_to_20,
    _migrate_20_to_21,
    _migrate_21_to_22,
    _migrate_22_to_23,
    _migrate_23_to_24,
    _migrate_24_to_25,
    _migrate_25_to_26,
    _migrate_26_to_27,
    _migrate_27_to_28,
    _migrate_28_to_29,
    _migrate_29_to_30,
    _migrate_30_to_31,
    _migrate_31_to_32,
    _migrate_32_to_33,
    _migrate_33_to_34,
    _migrate_34_to_35,
    _migrate_35_to_36,
]


def run_migrations(config, save_func=None):
    """Apply all pending migrations to bring config up to CONFIG_VERSION."""
    current = config.get("config_version", 0)
    target = CONFIG_VERSION
    while current < target:
        idx = current - 1
        if idx < 0 or idx >= len(MIGRATIONS):
            raise RuntimeError(f"No migration defined from version {current} to {current + 1}")
        config = MIGRATIONS[idx](config)
        current = config.get("config_version", 0)
        if save_func:
            try:
                save_func(config)
            except OSError:
                pass
    return config
