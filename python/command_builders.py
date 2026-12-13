"""Shared command builders for backup, offsite, restore, and retention operations."""

import os
import re
import shlex
import socket
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from logging_config import log_msg
from path_utils import find_script
from zfs_repository import (
    ZfsRepository,
    parse_rate_limit,
    pool_covering_path,
    validate_dest_mount_chain,
)

# Regex: \[\s*[\d.]+\s*[kKMGTP]?i?B/s\]
# Purpose: Match pv progress output rate fields like [28.1MiB/s] or [ 148MiB/s].
# Matches: [28.1MiB/s], [0.00  B/s], [1.5GiB/s]
_PV_RATE_RE = re.compile(r"\[\s*[\d.]+\s*[kKMGTP]?i?B/s\]")

# Common rsync exit-code meanings used to explain a failed step.
# Rsync man page / `rsync --help` exit codes:
#   0  Success
#   1  Syntax or usage error
#   2  Protocol incompatibility
#   3  Errors selecting input/output files, dirs
#   4  Requested action not supported
#   5  Error starting client-server protocol
#   6  Daemon unable to append to log-file
#  10  Error in socket I/O
#  11  Error in file I/O
#  12  Error in rsync protocol data stream
#  13  Errors with program diagnostics
#  14  Error in IPC code
#  20  Received SIGUSR1 or SIGINT
#  21  Some error returned by waitpid()
#  22  Error allocating core memory buffers
#  23  Partial transfer due to error
#  24  Partial transfer due to vanished source files
#  25  The --max-delete limit stopped deletions
#  30  Timeout in data send/receive
#  35  Timeout waiting for daemon connection
_RSYNC_EXIT_CODES = {
    1: "syntax or usage error",
    2: "protocol incompatibility",
    3: "errors selecting input/output files or directories",
    4: "requested action not supported",
    5: "error starting client-server protocol",
    6: "daemon unable to append to log-file",
    10: "error in socket I/O",
    11: "error in file I/O",
    12: "error in rsync protocol data stream",
    13: "errors with program diagnostics",
    14: "error in IPC code",
    20: "received SIGUSR1 or SIGINT",
    21: "error returned by waitpid()",
    22: "error allocating core memory buffers",
    23: "partial transfer due to error",
    24: "partial transfer due to vanished source files",
    25: "the --max-delete limit stopped deletions",
    30: "timeout in data send/receive",
    35: "timeout waiting for daemon connection",
}

# How the paced transport's processes (lib/pace_stream.py,
# lib/rsync-paced-rsh) speak: a line starting with their name and a colon,
# and only when they fail. They speak once, right before rsync's own error
# lines pile up after them — a stalled pull buried the cause under 70 lines
# of fallout (2026-12-01) — so a failed step always carries their lines,
# from wherever they sit in the captured stream.
_RSYNC_TRANSPORT_SPEAKERS = ("pace_stream", "rsync-paced-rsh")
_RSYNC_TRANSPORT_PATTERN = "|".join(f"{speaker}: " for speaker in _RSYNC_TRANSPORT_SPEAKERS)
_RSYNC_TRANSPORT_LINES = 10


def _rsync_transport_lines(stderr_lines):
    """The transport's own lines from a failed step's captured output."""
    return [
        line
        for line in stderr_lines
        if any(f"{speaker}: " in line.lower() for speaker in _RSYNC_TRANSPORT_SPEAKERS)
    ]


def _diagnose_rsync_failure(rc, stderr_lines):
    """Return a human-readable diagnosis for a failed rsync step.

    Args:
        rc: The rsync process return code.
        stderr_lines: Iterable of stripped stderr lines emitted by rsync.

    Returns:
        A short explanatory string, or an empty string if rc is 0.
    """
    if rc == 0:
        return ""

    text = "\n".join(stderr_lines).lower()

    # The paced transport failed. Its own line is the cause; rsync's
    # broken-pipe and end-of-stream lines that follow are fallout.
    for line in _rsync_transport_lines(stderr_lines):
        for speaker in _RSYNC_TRANSPORT_SPEAKERS:
            marker = f"{speaker}: "
            position = line.lower().find(marker)
            if position >= 0:
                return f"The paced transport failed: {line[position + len(marker) :].strip()}"

    # Network/transport-level failures (SSH failed to connect or talk to rsync).
    if rc in (5, 10, 255) or "ssh:" in text:
        if "connection refused" in text or "no route to host" in text:
            return (
                "SSH connection refused — check that the remote host is "
                "reachable, sshd is running, and the address is correct"
            )
        if "permission denied" in text or "authentication" in text:
            return (
                "Permission denied — verify SSH key access, root login "
                "permissions, and filesystem permissions on the "
                "source/destination"
            )
        if "timeout" in text:
            return "Timeout waiting for data from the remote host"
        if rc == 255:
            return "SSH failed to start — check host reachability and SSH configuration"

    # Destination disk full.
    if "no space left" in text or "disk full" in text:
        return "No space left on destination — free disk space and retry"

    # Rsync-specific transfer outcomes.
    if rc == 24 or "vanished" in text:
        return "Source files vanished during transfer"
    if rc == 23:
        return "Partial transfer due to error"

    # Generic timeout and disk I/O errors.
    if rc == 30:
        return "Timeout in data send/receive"
    if rc == 35:
        return "Timeout waiting for daemon connection"
    if rc == 11:
        if "mkdir" in text and "no such file or directory" in text:
            return (
                "Destination directory is missing or unreachable — the "
                "destination pool or dataset may be unmounted or shadowed by "
                "another mount"
            )
        return "Error in file I/O"

    return f"rsync exit code {rc}: {_RSYNC_EXIT_CODES.get(rc, 'unknown error')}"


@dataclass
class BashStep:
    """A single bash command step for backup/offsite/restore/retention runners.

    Attributes:
        command: List of command arguments to pass to subprocess.
        description: Human-readable step description for logging and UI.
        is_rsync: True if the step is an rsync transfer (uses rsync log).
        fatal: True if a non-zero return code should abort the run.
        pre_callback: Optional callable to run before the step starts.
        post_callback: Optional callable to run after the step finishes.
        metadata: Optional dict carrying source/dest/label for successful
            send/receive steps (used to auto-seed checkagainst entries).
    """

    command: list[str]
    description: str
    is_rsync: bool = False
    fatal: bool = False
    pre_callback: Callable[[], None] | None = None
    post_callback: Callable[[], None] | None = None
    metadata: dict | None = None


def _dryrun_assignments(dryrun=False):
    """Return bash variable assignments for dry-run overrides."""
    if dryrun:
        return "dryrun='Y'; "
    return ""


def _get_local_hostname():
    return socket.gethostname().split(".")[0]


def _is_local_host(host):
    if not host:
        return True
    return host == _get_local_hostname()


class RsyncEndpointError(ValueError):
    """An rsync endpoint that names a user the step cannot connect as."""

    def __init__(self, user, accepted_form):
        if user:
            detail = f"names the user {user!r}; this product connects as root"
        else:
            detail = "has an '@' without a user or a host"
        super().__init__(f"{detail} — write it as {accepted_form}")
        self.user = user
        self.accepted_form = accepted_form


def parse_rsync_endpoint(endpoint):
    """Parse an rsync endpoint into (host_or_None, path).

    ``host:path`` names another host; anything else is a local path. The
    product connects as root and adds ``root@`` itself, so a leading
    ``root@`` on the host is dropped: ``root@host:path`` and ``host:path``
    are one endpoint. Any other user, or an ``@`` with nothing on either
    side of it, raises RsyncEndpointError — every connection a step makes
    runs as root, so the step cannot honor one and must not guess at the
    other.
    """
    if ":" in endpoint and not endpoint.startswith("/"):
        host, path = endpoint.split(":", 1)
        user, at, host_only = host.rpartition("@")
        if at:
            accepted = path if _is_local_host(host_only) else f"{host_only}:{path}"
            if user != "root" or not host_only:
                raise RsyncEndpointError(user if user != "root" else "", accepted)
            host = host_only
        if _is_local_host(host):
            return None, path
        return host, path
    return None, endpoint


def rsync_endpoint_problem(source, dest):
    """Return why an rsync step cannot serve its endpoints, "" when it can.

    The step-level form of ``parse_rsync_endpoint``'s refusal: the message
    names the field (source or destination), the user it carries, and the
    form the product accepts. Run it before a step is parsed or built, so a
    bad endpoint is skipped with this WARN instead of reaching ssh, which
    answers ``root@user@host`` with a silent exit 255.
    """
    for role, endpoint in (("source", source), ("destination", dest)):
        try:
            parse_rsync_endpoint(endpoint)
        except RsyncEndpointError as exc:
            return f"the {role} {endpoint!r} {exc}"
    return ""


def _rsync_log_setup_script(log_path):
    """Return a bash snippet that ensures the log dir exists and truncates stale logs.

    The log file is reset when it does not exist or its mtime is not from
    today. The truncate runs under an exclusive flock on a lock file next
    to the log, and every appender to the same log holds the shared lock
    for its append window, so the daily reset can never land under a live
    appender.
    """
    log_dir = shlex.quote(str(Path(log_path).parent))
    log_path_quoted = shlex.quote(log_path)
    lock_quoted = shlex.quote(f"{log_path}.lock")
    return (
        f"mkdir -p {log_dir}; "
        f"( flock -x 9 || exit 1; "
        f"if [ ! -f {log_path_quoted} ] || "
        f'[ "$(date -r {log_path_quoted} +%Y%m%d 2>/dev/null || echo 0)" '
        f'!= "$(date +%Y%m%d)" ]; then '
        f": > {log_path_quoted}; fi "
        f") 9>>{lock_quoted}"
    )


# How many trailing rsync output lines the wrapper prints on step failure so
# the session log (and the runner's diagnosis) sees the actual error text.
_RSYNC_FAILURE_TAIL_LINES = 15


def _rsync_failure_tail_script():
    """Return the rc-capture/tail snippet shared by the log wrappers.

    The wrapper tees rsync's merged output to ``$_t`` while shipping the full
    stream to the rsync log; when rsync fails, this snippet prints a header
    plus the last few captured lines to stdout — the lines the profile runner
    writes to the session log and feeds to the rsync diagnosis — and exits
    with rsync's own rc either way. The paced transport's own lines follow
    the tail when the capture holds any, each with its line number in the
    full rsync output: they sit above the tail whenever rsync kept printing
    after the transport died.
    """
    return (
        f"_rc=${{PIPESTATUS[0]}}; "
        f'if [ "$_rc" -ne 0 ]; then '
        f'echo "rsync exited rc=$_rc; last output lines:"; '
        f'tail -n {_RSYNC_FAILURE_TAIL_LINES} "$_t"; '
        f'_td="$(grep -inE "{_RSYNC_TRANSPORT_PATTERN}" "$_t" '
        f'| tail -n {_RSYNC_TRANSPORT_LINES})"; '
        f'if [ -n "$_td" ]; then '
        f'echo "paced transport diagnostics (pace_stream / rsync-paced-rsh; '
        f'line: text, from the complete rsync output):"; '
        f'echo "$_td"; '
        f"fi; "
        f'fi; rm -f "$_t"; exit "$_rc"'
    )


# Directories that are commonly unreadable by root because they are owned by
# a user-session FUSE/portal filesystem (e.g. GNOME GVFS, xdg-document-portal).
# Excluding them prevents harmless but noisy "Permission denied" rsync errors.
DEFAULT_RSYNC_EXCLUDES = (
    "**/.gvfs/",
    "**/.cache/doc/",
)

# rsync's --bwlimit carries whole KiB per second only: rsync re-serializes
# the rate for the remote side as an integer KiB count, so nothing smaller
# than 1 KiB/s can be expressed, and a count above 2^31-1 overflows that
# integer (rsync 3.2.7 forwards a negative limit; 3.5.0 drops the option).
RSYNC_BWLIMIT_MIN_KIB = 1
RSYNC_BWLIMIT_MAX_KIB = 2**31 - 1


def rsync_bwlimit(rate):
    """Translate a pacer-grammar rate into rsync's ``--bwlimit`` spelling.

    rsync's own RATE grammar only partly overlaps the pacer's — a bare
    number is KiB/s there and bytes/s here, ``MB`` is 1000-based there and
    1024-based here, and the ``E`` multiplier is unknown to it — so the
    rate is parsed by the one parser the pipelines use and re-emitted in
    whole KiB, the unit rsync keeps internally. Between the bounds the KiB
    are floored, so a pull never runs above the configured rate; outside
    them the rate is clamped to the nearest bound rsync can carry.

    Returns "" for an empty rate (no limit). Raises ValueError on a rate
    outside the pacer grammar — zero included, which rsync would read as
    "no limit".
    """
    text = (rate or "").strip()
    if not text:
        return ""
    bytes_per_sec = parse_rate_limit(text)
    if bytes_per_sec is None:
        raise ValueError(f"invalid rate limit {text!r}")
    kib = min(max(bytes_per_sec // 1024, RSYNC_BWLIMIT_MIN_KIB), RSYNC_BWLIMIT_MAX_KIB)
    return f"--bwlimit={kib}K"


def _rsync_rate_adjustment(rate):
    """Describe the bound rsync forces on pacer-grammar *rate*, or None.

    A step moving at a rate the operator did not type must say so in the
    session log, the same way an enclosure cap does.
    """
    text = (rate or "").strip()
    if not text:
        return None
    bytes_per_sec = parse_rate_limit(text)
    if bytes_per_sec is None:
        return None
    if bytes_per_sec < 1024:
        return f"Rate limit {text!r} is below rsync's 1K minimum; pulling at 1K"
    if bytes_per_sec // 1024 > RSYNC_BWLIMIT_MAX_KIB:
        return (
            f"Rate limit {text!r} is above rsync's 2T ceiling; pulling at {RSYNC_BWLIMIT_MAX_KIB}K"
        )
    return None


def paced_rsh_path():
    """Return the path of ``lib/rsync-paced-rsh``, or None when not installed.

    The helper puts the pacer in rsync's transport; it lives beside the
    pacer, and the lookup is the one ``zfs_repository`` uses for
    ``enclosure_rate.py``, so it resolves the same way in the repository and
    in a deployed version tree.
    """
    return find_script("rsync-paced-rsh", script_dir=os.path.dirname(os.path.realpath(__file__)))


def build_rsync_command(source, dest, remote_log_path=None, excludes=None, rate_limit=""):
    """Build an rsync command list from source and dest strings.

    Args:
        source: Source endpoint, e.g. "/src", "backuphost:/src".
        dest: Destination endpoint, e.g. "/dst", "backuphost:/dst".
        remote_log_path: If set and the step is a pull, rsync output is streamed
            to this file on the source host (locally for a local->local step).
            The file is truncated the first time it is used each day and
            appended to afterwards. The wrapper also tees the output locally
            and, on failure, prints the last few lines so the session log and
            the rsync diagnosis see the actual error text; the step's metadata
            carries ``rsync_output_location`` naming where the full log lives.
        excludes: Optional iterable of rsync exclude patterns. Each item is
            passed to rsync as ``--exclude=PATTERN``. User-supplied excludes are
            appended after the defaults so they add additional exclusions; the
            defaults are always applied first because they protect unreadable
            system paths.
        rate_limit: Optional pacer-grammar rate — the step's effective rate,
            from ``resolve_rsync_rate``. Wherever this host streams the data
            (pull, push, local copy), the command runs through
            ``lib/rsync-paced-rsh`` (``--rsh``), which puts the pacer in both
            directions of the transport. A local copy is presented to rsync
            as remote-style through the helper's ``--local`` transport, with
            ``--whole-file`` keeping the copy rsync makes between local paths.
            Only a remote→remote step — rsync runs on the source host, this
            host carries none of the data — falls back to rsync's own
            ``--bwlimit`` (``rsync_bwlimit``). Empty (the default) adds no
            limit and no transport.
    """
    src_host, src_path = parse_rsync_endpoint(source)
    dst_host, dst_path = parse_rsync_endpoint(dest)
    rsync_opts = ["rsync", "--delete", "--progress", "-rav"]
    rate = (rate_limit or "").strip()
    if rate and src_host and dst_host:
        # The helper would have to exist on the source host, which this
        # installation does not administer; rsync's average limiter is all
        # that can apply to a stream this host never carries.
        rsync_opts.append(rsync_bwlimit(rate))
    elif rate:
        helper = paced_rsh_path()
        if helper is None:
            raise RuntimeError("rsync-paced-rsh was not found beside python/")
        rsh = shlex.quote(helper)
        if src_host is None and dst_host is None:
            rsh += " --local"
            dst_path = f"localhost:{dst_path}"
            rsync_opts.append("--whole-file")
        rsync_opts.append(f"--rsh={rsh} {rate}")
    for pattern in DEFAULT_RSYNC_EXCLUDES:
        rsync_opts.append(f"--exclude={pattern}")
    if excludes:
        for pattern in excludes:
            rsync_opts.append(f"--exclude={pattern}")
    local_host = _get_local_hostname()
    output_location = None
    if src_host and dst_host:
        remote_cmd = shlex.join(rsync_opts + [src_path, f"root@{dst_host}:{dst_path}"])
        cmd = ["ssh", f"root@{src_host}", remote_cmd]
        desc = f"[{src_host}] rsync {source} -> {dest}"
    elif src_host:
        if remote_log_path:
            setup_cmd = shlex.join(
                ["ssh", "-q", f"root@{src_host}", _rsync_log_setup_script(remote_log_path)]
            )
            rsync_cmd = shlex.join(rsync_opts + [f"root@{src_host}:{src_path}", dst_path])
            host_quoted = shlex.quote(src_host)
            log_quoted = shlex.quote(remote_log_path)
            bash_script = (
                f"_rh={host_quoted}; _rl={log_quoted}; _t=$(mktemp); "
                f"{setup_cmd} && "
                f'{rsync_cmd} 2>&1 | tee "$_t" | '
                # The remote append holds the shared half of the log's file
                # lock so the remote daily truncate waits for it. sed tags
                # every line with the pull source host — the host rsync ran
                # on and the log lives on — baked in at build time because
                # quote nesting would otherwise expand $(hostname) locally.
                f'ssh -q root@$_rh "( flock -s 9 || exit 1; '
                f"sed -u 's/^/[{src_host}] /' >> $_rl )"
                f' 9>> $_rl.lock"; '
                f"{_rsync_failure_tail_script()}"
            )
            cmd = ["bash", "-c", bash_script]
            output_location = f"{src_host}:{remote_log_path}"
        else:
            cmd = rsync_opts + [f"root@{src_host}:{src_path}", dst_path]
        desc = f"[{local_host}] rsync {source} -> {dest} (pull from {src_host})"
    elif dst_host:
        cmd = rsync_opts + [src_path, f"root@{dst_host}:{dst_path}"]
        desc = f"[{local_host}] rsync {source} -> {dest} (push to {dst_host})"
    else:
        if remote_log_path:
            bash_script = (
                f"{_rsync_log_setup_script(remote_log_path)}; _t=$(mktemp); "
                # The append pipeline holds the shared half of the log's
                # file lock; the subshell keeps PIPESTATUS visible to the
                # rc-capture snippet. sed tags every line with this host
                # (double quotes so the shell expands $(hostname) at run
                # time) so rsync-pull.log lines name the host that produced
                # them.
                f"( flock -s 9 || exit 1; "
                f"{shlex.join(rsync_opts)} "
                f"{shlex.quote(src_path)} {shlex.quote(dst_path)} "
                f'2>&1 | tee "$_t" | '
                f'sed -u "s/^/[$(hostname)] /" >> {shlex.quote(remote_log_path)}; '
                f"{_rsync_failure_tail_script()} "
                f") 9>>{shlex.quote(remote_log_path + '.lock')}"
            )
            cmd = ["bash", "-c", bash_script]
            output_location = remote_log_path
        else:
            cmd = rsync_opts + [src_path, dst_path]
        desc = f"[{local_host}] rsync {source} -> {dest}"
    metadata = {"rsync_output_location": output_location} if output_location else None
    return BashStep(cmd, desc, is_rsync=True, fatal=False, metadata=metadata)


def prepare_rsync_destination(source, dest, dryrun):
    """Fence and create the local destination of an rsync step.

    Validates the destination's ZFS mount chain (see
    ``zfs_repository.validate_dest_mount_chain``): an unmounted or shadowed
    dataset on the path refuses the step instead of letting rsync fail with
    a bare mkdir error — or worse, writing into the covering filesystem.
    When the chain is clean, a missing destination directory below the
    deepest dataset mountpoint is created (never in dry-run mode).

    Returns True when the step may run.
    """
    dst_host, dst_path = parse_rsync_endpoint(dest)
    if dst_host is not None:
        # Remote destination: verifying it would need a zfs query on the
        # remote host; pull steps are local-dest by design, so pass through.
        return True
    ok, message, base = validate_dest_mount_chain(dst_path)
    if not ok:
        log_msg(f"WARN: Skipping {source} -> {dest}: {message}")
        return False
    if base is None:
        # Destination not on a ZFS filesystem: unfenced (historic behavior).
        return True
    dest_dir = os.path.normpath(dst_path)
    if not os.path.isdir(dest_dir):
        if dryrun:
            log_msg(f"INFO: Dry-run: Would create destination directory {dest_dir}")
        else:
            try:
                os.makedirs(dest_dir, exist_ok=True)
            except OSError as exc:
                log_msg(f"WARN: Skipping {source} -> {dest}: could not create {dest_dir}: {exc}")
                return False
            log_msg(f"INFO: Created destination directory {dest_dir}")
    return True


def resolve_rsync_rate(source, dest, activity_rate="", repository=None):
    """Return the effective rate for an rsync step, "" when unlimited.

    The rsync side of rate governance, and the rule the bash engines apply
    through ``transfer_resolve_rate``: the minimum of the activity limit
    (*activity_rate*, the job's ``transfer_rate_limit``) and every enclosure
    cap of the pools the step touches locally — the destination of a pull,
    the source of a push, both ends of a local copy. An endpoint on another
    host touches no local pool, so a remote-to-remote step runs at the
    activity limit alone: caps apply on the node that streams the data.
    Resolution goes through ``ZfsRepository.effective_transfer_rate``, the
    Python seam of the shared resolver, and fails open the same way — a
    resolver failure runs the step at the activity limit. *repository* is
    the repository whose seam is consulted; None builds one, so a caller
    that holds a repository (the GUI) passes it and keeps its
    enclosure-inventory cache.

    Every rate the operator did not type is announced: an enclosure cap
    that tightened the limit, and — only for a remote-to-remote step, the
    one shape left on rsync's own limiter — the bounds that limiter forces
    (see ``rsync_bwlimit``). A paced step honors its rate exactly.

    Returns None, after logging the WARN that skips the step, when the
    activity rate is outside the pacer grammar (an invalid rate must never
    reach rsync, which reads 0 as "no limit") or when the step needs the
    paced transport and ``lib/rsync-paced-rsh`` is not installed: a limited
    step never runs silently unlimited.
    """
    activity = (activity_rate or "").strip()
    try:
        rsync_bwlimit(activity)
    except ValueError as exc:
        log_msg(f"WARN: Skipping {source} -> {dest}: {exc} — use a rate value such as 100M")
        return None

    src_host, src_path = parse_rsync_endpoint(source)
    dst_host, dst_path = parse_rsync_endpoint(dest)
    pools = []
    for host, path in ((src_host, src_path), (dst_host, dst_path)):
        # A remote endpoint's path lives on another host: no local pool.
        pool = None if host else pool_covering_path(path)
        if pool and pool not in pools:
            pools.append(pool)

    if pools:
        if repository is None:
            repository = ZfsRepository()
        effective = repository.effective_transfer_rate(pools, activity)
        if effective and effective != activity:
            log_msg(f"INFO: Enclosure rate cap applied: {effective} ({source} -> {dest})")
    else:
        effective = activity
    if not effective:
        return effective

    if src_host and dst_host:
        # The pacer cannot sit in a stream this host never carries, so only
        # rsync's own limiter — an average — can apply there. Say so.
        log_msg(
            "INFO: Step streams between other hosts; rsync's average limiter "
            f"applies the rate {effective} ({source} -> {dest})"
        )
        adjustment = _rsync_rate_adjustment(effective)
        if adjustment:
            log_msg(f"INFO: {adjustment} ({source} -> {dest})")
    elif paced_rsh_path() is None:
        log_msg(
            f"WARN: Skipping {source} -> {dest}: rate limit set but "
            "lib/rsync-paced-rsh was not found"
        )
        return None
    return effective


def build_send_receive_command(source, dest, variables, parent_dir, nextsnap, dryrun=False):
    """Build the bash command string for a zfs send/receive step."""
    v = variables
    autoproceed = (str(v.get("autoproceed") or "").strip()) or "Y"
    var_assignments = (
        f"{_dryrun_assignments(dryrun)}"
        f'sourcefs="{source}"; destfs="{dest}"; nextsnap="{nextsnap}"; '
        f'doincrementals="{v.get("doincrementals", "Y")}"; '
        f'dointermediates="{v.get("dointermediates", "Y")}"; '
        f'autoproceed="{autoproceed}"; '
        f'allow_destructive="{v.get("allow_destructive", "N")}"; '
        f'receive_F_option="{v.get("receive_F_option", "F")}"; '
        f'releaseholds="{v.get("releaseholds", "N")}"; '
        f'releaseholds_tags=("{v.get("releaseholds_tags", "offsite-*")}"); '
        f'autoresume="{v.get("autoresume", "Y")}"; '
        f'verify_after_transfer="{v.get("verify_after_transfer", "Y")}"; '
        f'transfer_rate_limit="{v.get("transfer_rate_limit", "")}"; '
    )
    includes = v.get("includes", "").strip()
    excludes = v.get("excludes", "").strip()
    startwith = v.get("startwith", "").strip()
    endwith = v.get("endwith", "").strip()
    if includes:
        items = shlex.split(includes)
        arr = " ".join(f'"{i}"' for i in items)
        var_assignments += f"includes=({arr}); "
    else:
        var_assignments += "includes=(); "
    if excludes:
        items = shlex.split(excludes)
        arr = " ".join(f'"{i}"' for i in items)
        var_assignments += f"excludes=({arr}); "
    else:
        var_assignments += "excludes=(); "
    if startwith:
        var_assignments += f'startwith="{startwith}"; '
    if endwith:
        var_assignments += f'endwith="{endwith}"; '
    bash_script = (
        f'source ~/bashinit; bashinit; mydir="{parent_dir}"; '
        f'source "$mydir/zfs-send-receive"; '
        f"{var_assignments}"
        f"send-receive"
    )
    metadata = {
        "source": source,
        "dest": dest,
        "label": variables.get("label", "dailybackup"),
    }
    return BashStep(
        ["bash", "-c", bash_script],
        f"zfs send/receive: {source} -> {dest}",
        is_rsync=False,
        fatal=True,
        metadata=metadata,
    )


def build_pre_backup_command(script):
    """Build a fatal pre-backup command that runs a user-supplied command."""
    return BashStep(
        ["bash", "-c", script],
        "Pre-backup command",
        is_rsync=False,
        fatal=True,
    )


def build_post_backup_command(script):
    """Build a post-backup command that runs a user-supplied command."""
    return BashStep(
        ["bash", "-c", script],
        "Post-backup command",
        is_rsync=False,
        fatal=False,
    )


def build_backup_prune_command(
    parent_dir,
    label,
    sr_steps,
    variables,
    dryrun=False,
    fatal=False,
):
    """Build a prune command that visits only the backup's datasets.

    For each active send/receive step in *sr_steps* (``(sourcefs, destfs)``
    tuples), the generated script re-runs ``zfsbuildfsarray`` on the source
    subtree with the Advanced dataset selection criteria from *variables*
    (the same inputs the backup step uses), then prunes **both sides** of
    every step: each source dataset ``$_fs`` and its mapped destination name
    ``${destfs}${_restorefs}`` (via ``remove_leading_qualifiers``) are added
    to the deduplicated ``prune_datasets`` list consumed by ``zfscleanup``'s
    explicit ``prune_datasets`` mode. Each step's property-manifest store
    (``propmanifest_dataset`` — the store the backup's captures wrote) joins
    the list too when it exists, so the store's generation snapshots ride
    the same retention as the data they describe. When no dataset survives
    the mapping, the step logs a warning and exits successfully (pruning
    stays non-fatal).
    """
    label_quoted = shlex.quote(label)

    includes = shlex.split(variables.get("includes", "").strip())
    excludes = shlex.split(variables.get("excludes", "").strip())
    startwith = variables.get("startwith", "").strip()
    endwith = variables.get("endwith", "").strip()
    removequalifiers = variables.get("sourcefsremovequalifiers", "").strip() or "0"

    def _arr_assignment(name, items):
        if not items:
            return f"{name}=(); "
        arr = " ".join(shlex.quote(i) for i in items)
        return f"{name}=({arr}); "

    selection = (
        _arr_assignment("includes", includes)
        + _arr_assignment("excludes", excludes)
        + (f"startwith={shlex.quote(startwith)}; " if startwith else "startwith=''; ")
        + (f"endwith={shlex.quote(endwith)}; " if endwith else "endwith=''; ")
    )

    step_parts = ""
    for sourcefs, destfs in sr_steps:
        step_parts += (
            f"sourcefs={shlex.quote(sourcefs)}; "
            f"destfs={shlex.quote(destfs)}; "
            f"sourcefsremovequalifiers={shlex.quote(removequalifiers)}; "
            f"{selection}"
            "depth=''; "
            'buildfsarray "$sourcefs"; '
            "if [[ ${#fsarray[@]} -eq 0 ]]; then "
            f'log_msg "WARN: No datasets found for {shlex.quote(sourcefs)}; '
            'skipping prune mapping."; '
            "else "
            'for _fs in "${fsarray[@]}"; do '
            'if [[ -z ${_prune_seen["$_fs"]+x} ]]; then '
            '_prune_seen["$_fs"]=1; '
            'prune_datasets+=("$_fs"); '
            "fi; "
            '_restorefs=$(remove_leading_qualifiers "$sourcefsremovequalifiers" "$_fs"); '
            '[[ $_restorefs != "" && ${_restorefs:0:1} != "/" ]] && _restorefs="/$_restorefs"; '
            'if [[ -z ${_prune_seen["${destfs}${_restorefs}"]+x} ]]; then '
            '_prune_seen["${destfs}${_restorefs}"]=1; '
            'prune_datasets+=("${destfs}${_restorefs}"); '
            "fi; "
            "done; "
            "fi; "
            # The step's property-manifest store joins the prune list when
            # it exists, so its generation snapshots ride the same
            # retention as the data they describe (pool-mode cleanup always
            # covered it; the explicit list must name it).
            '_mds=$(propmanifest_dataset "$destfs" "$sourcefs"); '
            'if zfs list -H -o name "$_mds" >/dev/null 2>&1; then '
            'if [[ -z ${_prune_seen["$_mds"]+x} ]]; then '
            '_prune_seen["$_mds"]=1; '
            'prune_datasets+=("$_mds"); '
            "fi; "
            "fi; "
        )

    bash_script = (
        f'source ~/bashinit; bashinit; mydir="{parent_dir}"; '
        f'source "$mydir/zfsbuildfsarray"; '
        f'source "$mydir/zfsremoveleadingqualifiers"; '
        f'source "$mydir/../lib/property-manifest-lib.sh"; '
        f'source "$mydir/zfscleanup"; '
        f"{_dryrun_assignments(dryrun)}"
        f'autoproceed="Y"; '
        f'releaseholds="Y"; '
        f'releaseholds_tags=("offsite-*"); '
        "declare -A _prune_seen=(); "
        "prune_datasets=(); "
        f"{step_parts}"
        "if [[ ${#prune_datasets[@]} -eq 0 ]]; then "
        'log_msg "WARN: No backup datasets to prune; skipping prune step."; '
        "exit 0; "
        "fi; "
        f'cleanup "" "" {label_quoted}'
    )
    return BashStep(
        ["bash", "-c", bash_script],
        f"Prune snapshots ({len(sr_steps)} backup steps)",
        is_rsync=False,
        fatal=fatal,
    )
