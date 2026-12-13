"""Core configuration — JSON load/save, generic UI state, and path helpers."""

import json
import os
from datetime import datetime, timezone

from config_migrations import CONFIG_VERSION, run_migrations
from file_locking import config_lock_read, config_lock_write
from logging_config import MSG_LEVELS, log_msg
from migration import run_migration
from paths import (
    get_config_path,
    get_log_dir,
    get_logrotate_file_path,
    get_rewrite_data_log_path,
    get_rsync_pull_log_path,
    get_scrub_manager_log_path,
    get_session_log_dir,
)
from paths import get_profiles_dir as _paths_get_profiles_dir

CONFIG_PATH = os.environ.get("ZFSUTILITIES_CONFIG_PATH", get_config_path())


BACKUP_DEFAULTS = {
    "variables": {
        "autoresume": "Y",
        "autoproceed": "Y",
        "includes": "",
        "excludes": "",
        "startwith": "",
        "endwith": "",
        "receive_F_option": "F",
        "releaseholds": "N",
        "releaseholds_tags": "offsite-*",
        "doincrementals": "Y",
        "dointermediates": "Y",
        "allow_destructive": "N",
        "verify_after_transfer": "Y",
        "label": "dailybackup",
    },
    "pull_steps": [],
    "send_receive_steps": [],
    "post_steps": {
        "remove_snapfile": True,
        "run_retention": True,
    },
    "pre_backup_script_enabled": False,
    "pre_backup_script": "",
    "post_backup_script_enabled": False,
    "post_backup_script": "",
    "zfs_keys_path": "",
    "zfs_keys_dest": "",
    "pull_steps_active": True,
    "pause_scrubs": False,
}


DASHBOARD_DEFAULTS = {
    "low_space_threshold": 80,
    "refresh_seconds": 30,
    # Completed Tasks rows the user removed; keyed by log file (or
    # timestamp|name) so they stay hidden across dashboard refreshes.
    "dismissed_tasks": [],
}


MEMORY_DEFAULTS = {
    "refresh_seconds": 5,
}


SETTINGS_BACKUP_DEFAULTS = {
    # Days a pool-resident settings backup (and a pre-restore staging copy)
    # is kept before the prune sweeps it. 35 by design: a full week past a
    # monthly offsite-rotation cycle.
    "retention_days": 35,
    # The daily automatic backup: a backup-settings line in the cron
    # drop-in, converged by cron_manager like the profile lines. The
    # default time sits off the top of the hour so it never collides with
    # profile schedules (which almost always run on the hour).
    "daily": True,
    "daily_hour": 0,
    "daily_minute": 17,
}


def get_profiles_dir():
    """Return the directory where profile JSON files are stored."""
    return _paths_get_profiles_dir()


def _deep_copy(obj):
    return json.loads(json.dumps(obj))


def _archive_config(config, generation):
    """Archive the exact dict just loaded, keyed by its generation.

    One file per generation under config-archive/ beside CONFIG_PATH,
    freshest state winning. switch-version restores these when rolling
    back to a release of an older generation, so the pre-migration state
    of every generation must survive the forward migrations. Archiving
    must never block a load: failures log WARN and move on.
    """
    archive_dir = os.path.join(os.path.dirname(CONFIG_PATH), "config-archive")
    archive_path = os.path.join(archive_dir, f"config.v{generation}.json")
    try:
        os.makedirs(archive_dir, exist_ok=True)
        with config_lock_write(), open(archive_path, "w") as f:
            json.dump(config, f, indent=2)
    except OSError as exc:
        log_msg(f"WARN: Could not archive generation-{generation} config to {archive_path}: {exc}")


def load_config():
    """Load JSON config from CONFIG_PATH. Returns defaults on any error."""
    run_migration()
    config = None
    if os.path.exists(CONFIG_PATH):
        try:
            with config_lock_read(), open(CONFIG_PATH) as f:
                config = json.load(f)
        except (json.JSONDecodeError, OSError):
            config = None

    if config is not None:
        current_ver = config.get("config_version")
        if current_ver is None:
            config["config_version"] = CONFIG_VERSION
            try:
                save_config(config)
            except OSError:
                pass
        elif current_ver < CONFIG_VERSION:
            # The pre-migration state of this generation must survive the
            # forward migrations so a later version downgrade can restore it.
            _archive_config(config, current_ver)
            config = run_migrations(config, save_config)
        elif current_ver > CONFIG_VERSION:
            # A newer release saved this config (e.g. after a version
            # rollback). Archive the pristine newer state before this older
            # build can rewrite it, then warn with the remedy.
            _archive_config(config, current_ver)
            log_msg(
                f"WARN: Config version {current_ver} is newer than this "
                f"build expects ({CONFIG_VERSION}); it was saved by a "
                f"newer release. Switch to a release at generation "
                f"{current_ver} or newer, or use switch-version to "
                f"restore the matching archived config. Loading "
                f"continues; some features may not work correctly."
            )
        return config

    config = {
        "backup": _deep_copy(BACKUP_DEFAULTS),
        "dashboard": _deep_copy(DASHBOARD_DEFAULTS),
        "memory": _deep_copy(MEMORY_DEFAULTS),
        "settings_backup": _deep_copy(SETTINGS_BACKUP_DEFAULTS),
        "config_version": CONFIG_VERSION,
    }
    try:
        save_config(config)
    except OSError:
        pass
    return config


def save_config(config):
    """Write config dict to CONFIG_PATH. Raises OSError on permission failure."""
    config_dir = os.path.dirname(CONFIG_PATH)
    os.makedirs(config_dir, exist_ok=True)
    with config_lock_write(), open(CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)


def save_msg_level(config, level):
    if level not in MSG_LEVELS:
        raise ValueError(f"invalid msg_level: {level!r}")
    config["msg_level"] = level
    save_config(config)


def get_docs_editor(config):
    """Return the configured markdown editor command, or empty string for default."""
    return config.get("gui", {}).get("docs_editor", "")


def save_docs_editor(config, command):
    """Store the markdown editor command string."""
    config.setdefault("gui", {})["docs_editor"] = command
    save_config(config)


UI_STATE_DEFAULTS = {
    "main_window": {
        "width": None,
        "height": None,
        "x": None,
        "y": None,
        "maximized": False,
        "vpaned_position": None,
    },
    "log_window": {
        "popped_out": False,
        "width": None,
        "height": None,
        "x": None,
        "y": None,
    },
    "logs_log_window": {
        "popped_out": False,
        "width": None,
        "height": None,
        "x": None,
        "y": None,
    },
    "docs_viewer": {
        "width": None,
        "height": None,
        "x": None,
        "y": None,
        "maximized": False,
        "zoom": 1.0,
        "theme": "default",
    },
    "performance_view": {
        "view": "charts",
    },
    "treeview_columns": {},
    "paned_positions": {},
    "font_sizes": {},
}


def get_ui_state(config):
    defaults = _deep_copy(UI_STATE_DEFAULTS)
    saved = config.get("ui_state", {})
    result = {}
    for key, default_val in defaults.items():
        result[key] = dict(default_val)
        result[key].update(saved.get(key, {}))
    return result


def _merge_ui_state_dict(target, state_dict):
    """Merge UI-state keys into target["ui_state"] (dicts merge, others set)."""
    target.setdefault("ui_state", {})
    for key, val in state_dict.items():
        if isinstance(val, dict):
            target["ui_state"].setdefault(key, {})
            target["ui_state"][key].update(val)
        else:
            target["ui_state"][key] = val


def save_ui_state(config, state_dict):
    """Persist UI-state keys without rewriting the rest of the config file.

    UI state is written automatically and often (window geometry, column
    widths, font sizes, view selections), so the write must never clobber
    data sections that were saved to disk after this session loaded its
    in-memory config.  The file is re-read under the config write lock and
    only the ``ui_state`` subtree is merged into the freshly-read dict
    before writing.  When no readable file exists (first write, or a
    corrupt file) the in-memory config becomes the write base, matching
    the previous whole-config behaviour.  The in-memory config's
    ``ui_state`` is updated to match either way.
    """
    with config_lock_write():
        base = None
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH) as f:
                    base = json.load(f)
            except (json.JSONDecodeError, OSError):
                base = None
        if not isinstance(base, dict):
            base = config
        _merge_ui_state_dict(base, state_dict)
        if base is not config:
            _merge_ui_state_dict(config, state_dict)
        # Same write shape as save_config(), which cannot be reused here
        # because it takes the config write lock this function already holds.
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w") as f:
            json.dump(base, f, indent=2)


DEFAULT_LOG_RETENTION_DAYS = 30
DEFAULT_HISTORY_RETENTION_DAYS = 90
DEFAULT_SESSION_LOG_MAX_BYTES = 10 * 1024 * 1024  # 10 MB
DEFAULT_SESSION_LOG_TAIL_BYTES = 1 * 1024 * 1024  # 1 MB
DEFAULT_SESSION_LOG_START_BYTES = 64 * 1024  # 64 KB
SESSION_LOG_DIR = get_session_log_dir()


def get_log_retention_days(config):
    days = config.get("log_retention_days")
    return days if isinstance(days, int) and days >= 0 else DEFAULT_LOG_RETENTION_DAYS


def save_log_retention_days(config, days):
    if not isinstance(days, int) or days < 0:
        raise ValueError(f"invalid log_retention_days: {days!r}")
    config["log_retention_days"] = days
    save_config(config)


def get_history_retention_days(config):
    days = config.get("history_retention_days")
    return days if isinstance(days, int) and days >= 0 else DEFAULT_HISTORY_RETENTION_DAYS


def save_history_retention_days(config, days):
    if not isinstance(days, int) or days < 0:
        raise ValueError(f"invalid history_retention_days: {days!r}")
    config["history_retention_days"] = days
    save_config(config)


def get_session_log_max_bytes(config):
    """Return the configured session-log size cap in bytes."""
    value = config.get("session_log_max_bytes")
    if isinstance(value, int) and value > 0:
        return value
    return DEFAULT_SESSION_LOG_MAX_BYTES


def save_session_log_max_bytes(config, max_bytes):
    """Persist the session-log size cap in bytes."""
    if not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError(f"invalid session_log_max_bytes: {max_bytes!r}")
    config["session_log_max_bytes"] = max_bytes
    save_config(config)


def prune_old_logs(retention_days):
    """Remove session log files older than retention_days. Returns count removed."""
    if not os.path.isdir(SESSION_LOG_DIR):
        return 0
    cutoff = datetime.now(timezone.utc).timestamp() - (retention_days * 86400)
    removed = 0
    for name in os.listdir(SESSION_LOG_DIR):
        path = os.path.join(SESSION_LOG_DIR, name)
        if not os.path.isfile(path):
            continue
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
                log_msg(f"VERB: Pruned old log: {path}")
                removed += 1
        except OSError:
            pass
    if removed:
        log_msg(f"INFO: Pruned {removed} old log file(s)")
    return removed


def get_dashboard_config(config):
    """Return the dashboard config dict, creating defaults if absent."""
    dashboard = config.get("dashboard")
    if not isinstance(dashboard, dict):
        dashboard = _deep_copy(DASHBOARD_DEFAULTS)
        config["dashboard"] = dashboard
    for key, value in DASHBOARD_DEFAULTS.items():
        if key not in dashboard:
            dashboard[key] = value
    return dashboard


def save_dashboard_config(config, dashboard_data):
    """Store dashboard config and persist to disk."""
    config["dashboard"] = dict(dashboard_data)
    save_config(config)


def get_memory_config(config):
    """Return the Performance tab config dict, creating defaults if absent."""
    memory = config.get("memory")
    if not isinstance(memory, dict):
        memory = _deep_copy(MEMORY_DEFAULTS)
        config["memory"] = memory
    for key, value in MEMORY_DEFAULTS.items():
        if key not in memory:
            memory[key] = value
    return memory


def save_memory_config(config, memory_data):
    """Store Performance tab config and persist to disk."""
    config["memory"] = dict(memory_data)
    save_config(config)


def get_paths_config(config, persist=True):
    """Return the file-paths section, seeding any missing defaults.

    File paths are installation-specific data: they are configured in the
    main configuration file rather than hard-coded at usage sites.  Seed
    values are derived from the centralized path layer (and follow its
    environment overrides); user-set values always win.

    With *persist* (the default) a config that lacked the section — or a
    key — has the seeds written back so the configuration file visibly
    holds every path the runtime uses.  Headless readers pass
    ``persist=False`` to derive without writing.
    """
    paths = config.get("paths")
    if not isinstance(paths, dict):
        paths = {}
        config["paths"] = paths
    seeded = False
    defaults = {
        "cron_log": os.path.join(get_log_dir(), "cron.log"),
        "scrub_manager_log": get_scrub_manager_log_path(),
        "rsync_pull_log": get_rsync_pull_log_path(),
        "rewrite_data_log": get_rewrite_data_log_path(),
        "logrotate_file": get_logrotate_file_path(),
    }
    for key, value in defaults.items():
        if key not in paths:
            paths[key] = value
            seeded = True
    if seeded and persist:
        try:
            save_config(config)
        except OSError:
            pass
    return paths


def get_settings_backup_config(config, persist=True):
    """Return the settings-backup section, seeding any missing defaults.

    The section drives backup-settings: the pool-retention in days and the
    daily automatic cron line.  User-set values always win over the seeds.

    With *persist* (the default) a config that lacked the section — or a
    key — has the seeds written back.  Headless readers (the migration,
    cron convergence) pass ``persist=False`` to derive without writing.
    """
    section = config.get("settings_backup")
    if not isinstance(section, dict):
        section = {}
        config["settings_backup"] = section
    seeded = False
    for key, value in SETTINGS_BACKUP_DEFAULTS.items():
        if key not in section:
            section[key] = value
            seeded = True
    if seeded and persist:
        try:
            save_config(config)
        except OSError:
            pass
    return section
