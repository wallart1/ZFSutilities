"""
Cron file management and human-readable interpreter.

Manages /etc/cron.d/zfsutilities as a drop-in file exclusively for zfsutilities.
"""

import os
import re
import shlex
from datetime import datetime, timedelta

from backup_config import log_msg
from config_core import get_paths_config, get_settings_backup_config
from logrotate_manager import build_logrotate_content, write_logrotate_file
from path_utils import find_script, get_profile_runner_path
from paths import get_cron_file_path, get_log_dir, get_profile_lock_dir
from profile_manager import list_profiles

CRON_FILE = get_cron_file_path()

# Cron stdout/stderr are piped through this stamper into the configured cron
# log (config_core.get_paths_config), so failures before the runner creates
# its own session log are still visible, each line carrying the time it was
# written. stdbuf keeps awk line-buffered so lines appear in the log promptly.
# The job line also exports ZFSUTILITIES_FROM_CRON=Y so the runner can
# silence its own output once its session log exists (cron_manager's job
# lines are the only launchers that set it); without that, the stamper would
# capture the whole run — every message and one pv progress line per second —
# duplicating the session log and flooding the weekly-rotated cron log.
# Every % below must reach the file backslash-escaped: cron terminates the
# command at the first unescaped % and feeds the remainder to its stdin
# (crontab(5)), which kills the job with an unterminated-quote shell error.
_TIMESTAMP_STAMPER = "stdbuf -oL awk '{ print strftime(\"\\%Y-\\%m-\\%d \\%H:\\%M:\\%S\"), $0 }'"

# Directory for per-profile advisory locks. Override for testing.
PROFILE_LOCK_DIR = os.environ.get("ZFSUTILITIES_PROFILE_LOCK_DIR", get_profile_lock_dir())

_HEADER = (
    "# /etc/cron.d/zfsutilities\n"
    "# Drop-in crontab for ZFS Utilities scheduled profiles.\n"
    "# DO NOT EDIT MANUALLY — this file is managed by zfsutilities_gui.py\n"
    'MAILTO=""\n'
    "SHELL=/bin/sh\n"
    "PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin\n"
    "\n"
)


def build_cron_content(profiles, runner_path, cron_log, settings_line=None):
    """Build the full cron drop-in content for the given profiles.

    Inactive profiles are skipped, matching write_cron_file's output.  The
    optional *settings_line* (from build_settings_backup_line) is appended
    after the profile lines so the daily settings backup rides the same
    drop-in.
    """
    lines = [_HEADER]
    for profile in profiles:
        if not profile.get("active", False):
            continue
        line = generate_cron_line(profile, runner_path, cron_log)
        if line:
            lines.append(line + "\n")
    if settings_line:
        lines.append(settings_line + "\n")
    return "".join(lines)


def build_settings_backup_line(config, cron_log):
    """Build the daily backup-settings crontab line, or None when disabled.

    The line runs the backup-settings script once a night at the
    configured time (settings_backup.daily_hour/daily_minute, default
    00:17 — off the top of the hour so profile schedules never collide
    with it) through the same timestamp stamper into the cron log.  The
    script path is absolute: the drop-in's PATH does not include the
    deployment bin directory.  The command portion is % escaped like
    every generated line (crontab(5)).
    """
    section = get_settings_backup_config(config, persist=False)
    if not section.get("daily", False):
        return None
    try:
        minute = int(section.get("daily_minute", 17))
        hour = int(section.get("daily_hour", 0))
    except (TypeError, ValueError):
        log_msg("WARN: settings_backup schedule is not numeric; using default 00:17")
        minute, hour = 17, 0
    if not 0 <= minute <= 59 or not 0 <= hour <= 23:
        log_msg(f"WARN: settings_backup schedule {hour}:{minute:02d} out of range; using 00:17")
        minute, hour = 17, 0
    script = find_script("backup-settings")
    if not script:
        log_msg("WARN: backup-settings not found; daily settings backup line skipped")
        return None
    log_dir = shlex_quote(os.path.dirname(cron_log))
    quoted_log = shlex_quote(cron_log)
    command = (
        f"mkdir -p {log_dir} && {shlex_quote(script)} 2>&1 | {_TIMESTAMP_STAMPER} >> {quoted_log}"
    )
    return f"{minute} {hour} * * * root {_escape_cron_percent(command)}"


def write_cron_file(profiles, runner_path, cron_log, settings_line=None):
    """Regenerate the cron drop-in file from scratch.

    Args:
        profiles: list of profile dicts
        runner_path: absolute path to profile_runner.py
        cron_log: absolute path to the cron output log
        settings_line: optional daily backup-settings line (see
            build_settings_backup_line)
    """
    content = build_cron_content(profiles, runner_path, cron_log, settings_line)
    try:
        os.makedirs(PROFILE_LOCK_DIR, exist_ok=True)
        # The drop-in's parent (normally /etc/cron.d) exists on any host
        # with cron installed, but an isolated/redirected layout may point
        # CRON_FILE at a directory tree that does not exist yet — and the
        # daily settings line means a host with no active profiles still
        # converges a drop-in, so the writer must be able to create it.
        os.makedirs(os.path.dirname(CRON_FILE) or ".", exist_ok=True)
        with open(CRON_FILE, "w") as f:
            f.write(content)
        os.chmod(CRON_FILE, 0o644)
        log_msg(f"VERB: Cron file updated: {CRON_FILE}")
    except OSError as e:
        log_msg(f"FATAL: Could not write cron file {CRON_FILE}: {e}")
        raise


def _content_differs(path, expected, create_when_missing):
    """Return True when the drop-in at *path* must be (re)written.

    A missing file only counts as differing when *create_when_missing* is
    set, so a host with no active profiles never gains a drop-in.  A file
    that cannot be read is left alone rather than blindly overwritten.
    """
    try:
        with open(path, "r") as f:
            current = f.read()
    except FileNotFoundError:
        return create_when_missing
    except OSError as e:
        log_msg(f"WARN: Could not read drop-in {path}: {e}")
        return False
    return current != expected


def converge_scheduler_files(config):
    """Converge the cron and logrotate drop-ins to this version's format.

    The drop-ins are persisted /etc state that only a Schedule-page save
    refreshes, so a deployed upgrade can outrun them: a pre-fence cron line
    (plain ``>> cron.log 2>&1``, no FROM_CRON marker) keeps pouring whole
    runs into the cron log, and a missing logrotate drop-in leaves it
    unrotated.  GUI startup and every scheduled-runner start call this to
    re-derive the expected content and rewrite a drop-in only when it
    differs; healthy files are left byte- and mtime-identical.  A missing
    cron drop-in is created only when active profiles exist; a missing
    logrotate drop-in is also created when the log directory exists.

    Best-effort: an unwritable target is logged and skipped so a manual
    non-root run cannot fail because of it.  Returns the list of
    (drop-in, action) pairs actually performed.
    """
    profiles = list_profiles()
    paths_cfg = get_paths_config(config, persist=False)
    runner_path = get_profile_runner_path()
    has_active = any(profile.get("active", False) for profile in profiles)
    settings_line = build_settings_backup_line(config, paths_cfg["cron_log"])
    actions = []

    expected_cron = build_cron_content(profiles, runner_path, paths_cfg["cron_log"], settings_line)
    # A daily-enabled settings backup needs the drop-in even when no
    # profile is active yet.
    create_cron = has_active or settings_line is not None
    if _content_differs(CRON_FILE, expected_cron, create_cron):
        try:
            write_cron_file(profiles, runner_path, paths_cfg["cron_log"], settings_line)
            actions.append(("cron", "rewritten"))
        except OSError as e:
            log_msg(f"WARN: Cron drop-in not converged: {e}")
    expected_logrotate = build_logrotate_content(paths_cfg)
    # Rotation is needed wherever the persistent logs are written, not only
    # where profiles are scheduled: a host with a log directory gets the
    # drop-in even with no active profile.
    create_logrotate = has_active or os.path.isdir(get_log_dir())
    if _content_differs(paths_cfg["logrotate_file"], expected_logrotate, create_logrotate):
        try:
            write_logrotate_file(paths_cfg)
            actions.append(("logrotate", "rewritten"))
        except OSError as e:
            log_msg(f"WARN: Logrotate drop-in not converged: {e}")
    return actions


def generate_cron_line(profile, runner_path, cron_log):
    """Build a single crontab line for an active profile."""
    cron = profile.get("cron", {})
    minute = cron.get("minute", "*")
    hour = cron.get("hour", "*")
    day = cron.get("day", "*")
    month = cron.get("month", "*")
    weekday = cron.get("weekday", "*")
    # Standard cron does not understand weekday ordinals (e.g. 6#1). Strip
    # the ordinal suffix; profile_runner.py applies the guard at runtime.
    if "#" in weekday:
        weekday = weekday.split("#", 1)[0].strip()
    name = profile["profile_name"]
    quoted_runner = shlex_quote(runner_path)
    # The FROM_CRON env assignment marks this as a cron launch: the runner
    # silences its own stdout/stderr once it has created its session log, so
    # only pre-log failures reach the stamper below. GUI "Run Now" and manual
    # terminal launches never set the marker and keep streaming normally.
    inner = f"ZFSUTILITIES_FROM_CRON=Y python3 {quoted_runner} run {shlex_quote(name)}"
    log_dir = shlex_quote(os.path.dirname(cron_log))
    lock_dir = shlex_quote(PROFILE_LOCK_DIR)
    quoted_log = shlex_quote(cron_log)
    condition = cron.get("condition", "").strip().replace("\n", " ")
    # The runner acquires its own advisory lock and exits 0 when the profile is
    # already running, so a cron-level flock wrapper is not needed. Pipe
    # stdout/stderr through the timestamp stamper into the persistent cron log
    # so pre-log errors are visible with the time they were written. The
    # command portion is % escaped because cron stops the command at the first
    # bare % (crontab(5)).
    if condition:
        command = (
            f"{condition} && mkdir -p {log_dir} {lock_dir} && "
            f"{inner} 2>&1 | {_TIMESTAMP_STAMPER} >> {quoted_log}"
        )
    else:
        command = (
            f"mkdir -p {log_dir} {lock_dir} && {inner} 2>&1 | {_TIMESTAMP_STAMPER} >> {quoted_log}"
        )
    return f"{minute} {hour} {day} {month} {weekday} root {_escape_cron_percent(command)}"


def shlex_quote(s):
    """Minimal shlex.quote equivalent (Python 3.3+ has shlex.quote)."""
    return shlex.quote(s)


# Any % not already preceded by a backslash. Cron terminates the command at
# the first unescaped % and passes everything after it to the job's stdin
# (crontab(5)), so a bare % — from this module's stamper, a profile name, a
# path, or a user-entered condition such as `date +%d` — silently kills the
# job with a shell syntax error that MAILTO="" then discards.
_BARE_PERCENT_RE = re.compile(r"(?<!\\)%")


def _escape_cron_percent(command):
    """Backslash-escape every bare % in *command* for the cron command field.

    An already-escaped ``\\%`` is left untouched so cron-aware input is not
    double-escaped.
    """
    return _BARE_PERCENT_RE.sub(r"\\%", command)


# ---------------------------------------------------------------------------
# Human-readable cron interpreter
# ---------------------------------------------------------------------------

_WEEKDAYS = {
    0: "Sunday",
    1: "Monday",
    2: "Tuesday",
    3: "Wednesday",
    4: "Thursday",
    5: "Friday",
    6: "Saturday",
    7: "Sunday",
}

_MONTHS = {
    1: "January",
    2: "February",
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
    11: "November",
    12: "December",
}


_ORDINAL_NAMES = {
    1: "first",
    2: "second",
    3: "third",
    4: "fourth",
    5: "fifth",
    6: "sixth",
}


def _parse_weekday(value):
    """Parse a weekday field that may include an ordinal suffix.

    Returns (base, ordinal_specs) where base is the weekday part before '#'
    and ordinal_specs is a list of specs. Each spec is either an integer
    tuple (start, end) or the string 'L' for "last".

    Examples:
        "6"      -> ("6", [])
        "6#1"    -> ("6", [(1, 1)])
        "6#1,3"  -> ("6", [(1, 1), (3, 3)])
        "6#3-5"  -> ("6", [(3, 5)])
        "6#L"    -> ("6", ['L'])
        "6#1,L"  -> ("6", [(1, 1), 'L'])

    Raises ValueError for invalid syntax.
    """
    if "#" not in value:
        return value, []
    base, suffix = value.split("#", 1)
    base = base.strip()
    if not base.isdigit() or not 0 <= int(base) <= 7:
        raise ValueError(f"Weekday ordinal requires a single weekday digit before '#': {value}")

    specs = []
    for part in suffix.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Empty ordinal in weekday expression: {value}")
        if part == "L":
            specs.append("L")
        elif "-" in part:
            start, end = part.split("-", 1)
            start = int(start.strip())
            end = int(end.strip())
            if start > end or start < 1:
                raise ValueError(f"Invalid ordinal range in weekday expression: {value}")
            specs.append((start, end))
        elif part.lstrip("-").isdigit():
            n = int(part)
            if n < 1:
                raise ValueError(f"Invalid ordinal in weekday expression: {value}")
            specs.append((n, n))
        else:
            raise ValueError(f"Invalid ordinal '{part}' in weekday expression: {value}")
    return base, specs


def _match_weekday_ordinal(date, weekday, specs):
    """Return True if date satisfies any of the ordinal specs for weekday.

    weekday is the cron-style weekday (0=Sunday, 6=Saturday).
    specs is the list returned by _parse_weekday.
    """
    pos = ((date.day - 1) // 7) + 1
    next_week = date + timedelta(days=7)
    is_last = next_week.month != date.month or next_week.year != date.year

    for spec in specs:
        if spec == "L":
            if is_last:
                return True
        else:
            start, end = spec
            if start <= pos <= end:
                return True
    return False


def _format_ordinal_specs(specs):
    """Convert ordinal specs into a human-readable phrase."""

    def fmt(spec):
        if spec == "L":
            return "last"
        start, end = spec
        if start == end:
            return _ORDINAL_NAMES.get(start, f"{start}th")
        return (
            f"{_ORDINAL_NAMES.get(start, f'{start}th')} through "
            f"{_ORDINAL_NAMES.get(end, f'{end}th')}"
        )

    parts = [fmt(spec) for spec in specs]
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]} and {parts[1]}"
    return ", ".join(parts[:-1]) + ", and " + parts[-1]


def interpret_cron(minute, hour, day, month, weekday):
    """Return a human-readable sentence describing a cron expression."""
    # Time phrase
    time_str = _interpret_time(minute, hour)

    # Month
    month_str = _interpret_month(month)

    # Day handling: if both day and weekday are *, only say "every day" once.
    # If one is * and the other is specific, only mention the specific one.
    # If both are specific, mention both (rare but valid).
    dom_str = _interpret_day_of_month(day)
    dow_str = _interpret_day_of_week(weekday)

    day_parts = []
    if day == "*" and weekday == "*":
        day_parts.append("every day")
    elif day != "*" and weekday == "*":
        day_parts.append(dom_str)
    elif day == "*" and weekday != "*":
        day_parts.append(dow_str)
    else:
        day_parts.append(dom_str)
        day_parts.append(dow_str)

    # Assemble
    fragments = [time_str]
    if month_str:
        fragments.append(month_str)
    fragments.extend(day_parts)

    result = " ".join(fragments)
    result = result.replace("every day every month", "every day")
    # Only uppercase the very first letter, leave the rest as-is
    if result:
        result = result[0].upper() + result[1:]
    return result


def _interpret_time(minute, hour):
    """Interpret minute + hour into a time phrase."""
    if minute == "*" and hour == "*":
        return "every minute"

    # Step in minute (e.g. */5)
    if "/" in minute:
        step = minute.split("/")[-1]
        if hour == "*":
            return f"every {step} minutes"
        else:
            h = _format_hour(hour)
            return f"every {step} minutes during hour {h}"

    if minute == "*":
        h = _interpret_field(hour, "hour", "hours")
        return f"every minute during {h}"
    if hour == "*":
        m = _format_minute(minute)
        return f"at {m} every hour"
    # Both specific (or hour is a range)
    m = _format_minute(minute)
    h = _format_hour(hour)
    if "-" in h or "," in h:
        if m == "00":
            return f"on the hour during hours {h}"
        return f"at {m} past hours {h}"
    return f"at {h}:{m}"


def _format_minute(m):
    """Format a minute value with leading zero."""
    if m.isdigit():
        return f"{int(m):02d}"
    return m


def _format_hour(h):
    """Format an hour value."""
    if h.isdigit():
        return f"{int(h):02d}"
    return h


def _interpret_month(value):
    """Interpret month field."""
    if value == "*":
        return ""
    if value.isdigit():
        name = _MONTHS.get(int(value), value)
        return f"in {name}"
    if "," in value:
        names = []
        for v in value.split(","):
            v = v.strip()
            if v.isdigit():
                names.append(_MONTHS.get(int(v), v))
            else:
                names.append(v)
        return f"in {', '.join(names)}"
    # Range or step
    return f"in month {value}"


def _interpret_day_of_month(value):
    """Interpret day-of-month field."""
    if value == "*":
        return "every day"
    if value.isdigit():
        suffix = _day_suffix(int(value))
        return f"on the {value}{suffix} of every month"
    if "," in value:
        days = []
        for v in value.split(","):
            v = v.strip()
            if v.isdigit():
                suffix = _day_suffix(int(v))
                days.append(f"{v}{suffix}")
            else:
                days.append(v)
        return f"on the {', '.join(days)} of every month"
    # Range or step
    return f"on day {value} of the month"


def _interpret_day_of_week(value):
    """Interpret day-of-week field."""
    if value == "*":
        return ""
    if "#" in value:
        try:
            base, specs = _parse_weekday(value)
        except ValueError:
            return f"on weekdays {value}"
        name = _WEEKDAYS.get(int(base), base)
        ordinal_phrase = _format_ordinal_specs(specs)
        single_spec = len(specs) == 1 and (
            (isinstance(specs[0], tuple) and specs[0][0] == specs[0][1]) or specs[0] == "L"
        )
        if single_spec:
            return f"on the {ordinal_phrase} {name} of the month"
        return f"on the {ordinal_phrase} {name}s of the month"
    if value.isdigit():
        name = _WEEKDAYS.get(int(value), value)
        return f"on {name}s"
    if "," in value:
        names = []
        for v in value.split(","):
            v = v.strip()
            if v.isdigit():
                names.append(_WEEKDAYS.get(int(v), v) + "s")
            else:
                names.append(v)
        if len(names) > 1:
            joined = ", ".join(names[:-1]) + " and " + names[-1]
        else:
            joined = names[0]
        return f"on {joined}"
    # Range or step
    return f"on weekdays {value}"


def _day_suffix(n):
    if 11 <= n % 100 <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _interpret_field(value, singular, plural):
    """Generic field interpreter."""
    if value == "*":
        return f"every {singular}"
    if value.isdigit():
        return f"{singular} {value}"
    if "," in value:
        items = [v.strip() for v in value.split(",")]
        return f"{plural} {', '.join(items)}"
    return f"{plural} {value}"


# ---------------------------------------------------------------------------
# Next-run computation
# ---------------------------------------------------------------------------


def next_run_times(minute, hour, day, month, weekday, count=3):
    """Return the next `count` datetimes matching the cron expression."""
    matches = []
    current = datetime.now().replace(second=0, microsecond=0)
    # Start from next minute to avoid matching "now" if we are exactly on the minute
    current += timedelta(minutes=1)

    # Parse each field into a set of valid values or None for *
    def parse_field(value, min_val, max_val):
        if value == "*":
            return None
        result = set()
        for part in value.split(","):
            part = part.strip()
            if "/" in part:
                base, step = part.split("/", 1)
                step = int(step)
                if base == "*":
                    start = min_val
                    end = max_val
                elif "-" in base:
                    start, end = map(int, base.split("-", 1))
                else:
                    start = int(base)
                    end = max_val
                for v in range(start, end + 1, step):
                    if min_val <= v <= max_val:
                        result.add(v)
            elif "-" in part:
                start, end = map(int, part.split("-", 1))
                for v in range(start, end + 1):
                    if min_val <= v <= max_val:
                        result.add(v)
            else:
                v = int(part)
                if min_val <= v <= max_val:
                    result.add(v)
        return result

    minute_set = parse_field(minute, 0, 59)
    hour_set = parse_field(hour, 0, 23)
    day_set = parse_field(day, 1, 31)
    month_set = parse_field(month, 1, 12)
    try:
        weekday_base, ordinal_specs = _parse_weekday(weekday)
    except ValueError:
        return []
    weekday_set = parse_field(weekday_base, 0, 7)

    # Safety: don't search more than 4 years ahead
    max_search = current + timedelta(days=1461)

    while len(matches) < count and current <= max_search:
        m_match = minute_set is None or current.minute in minute_set
        h_match = hour_set is None or current.hour in hour_set
        d_match = day_set is None or current.day in day_set
        mo_match = month_set is None or current.month in month_set
        wd = current.weekday() + 1  # cron: 0=Sun, 1=Mon; python: 0=Mon
        if current.weekday() == 6:
            wd = 0
        wd_match = weekday_set is None or wd in weekday_set

        if m_match and h_match and d_match and mo_match and wd_match:
            if ordinal_specs:
                if _match_weekday_ordinal(current, wd, ordinal_specs):
                    matches.append(current)
            else:
                matches.append(current)

        current += timedelta(minutes=1)

    return matches


def format_next_runs(minute, hour, day, month, weekday, count=3):
    """Return a formatted string listing next run times."""
    times = next_run_times(minute, hour, day, month, weekday, count)
    if not times:
        return "No upcoming runs found (schedule may be invalid or too restrictive)."
    lines = ["Next runs:"]
    for t in times:
        lines.append(f"  • {t.strftime('%a %b %d %Y %H:%M')}")
    return "\n".join(lines)
