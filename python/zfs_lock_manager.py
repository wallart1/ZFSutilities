"""Python client for the ZFS dataset lock manager.

This module reads and writes the same JSON lock files as the bash
`zfslockmanager` so that Python GUI operations can participate in the same
hierarchical locking scheme.  Locks are stored under `/run/lock/zfsutilities/` by
default; the base directory can be overridden with the `ZFSLOCK_DIR`
environment variable for testing.
"""

import atexit
import glob
import json
import os
import re
import select
import shlex
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from contextlib import contextmanager
from datetime import datetime, timezone

import node_config
from backup_config import log_msg
from path_utils import resolve_remote_bin

# ---------------------------------------------------------------------------
# Constants and module state
# ---------------------------------------------------------------------------

ZFSLOCK_DIR = os.environ.get("ZFSLOCK_DIR", "/run/lock/zfsutilities")
ZFSLOCK_LOCKS_DIR = os.path.join(ZFSLOCK_DIR, ".locks")
ZFSLOCK_PIDS_DIR = os.path.join(ZFSLOCK_DIR, ".pids")

# A lock caller is display text (the Dashboard's Held by column); one job
# name must not dominate the list.
_CALLER_MAX_BYTES = 80

# Refcounts for locks held by this process.  A lock may be acquired more than
# once (e.g. nested context managers); the file is removed only when the last
# reference is released.
_lock_refcounts: dict = {}
_refcount_lock = threading.Lock()

# Two-node state.  _remote_holds maps remote lock file paths to the live SSH
# Popen processes that keep those locks held on the storage node.
_node_config_cache: dict | None = None
_remote_holds: dict = {}
_remote_hold_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _ensure_dirs() -> None:
    """Create lock directories if they do not exist."""
    for path in (ZFSLOCK_LOCKS_DIR, ZFSLOCK_PIDS_DIR):
        os.makedirs(path, exist_ok=True)


def _encode(path: str) -> str:
    """URL-encode a dataset path for safe use as a filename."""
    path = path.replace("/", "%2F")
    path = path.replace("@", "%40")
    return path


def _lock_file(dataset: str) -> str:
    """Return the lock file path for *dataset*."""
    return os.path.join(ZFSLOCK_LOCKS_DIR, f"{_encode(dataset)}.lock")


def _pid_file(pid: int | None = None) -> str:
    """Return the PID tracking file path for this or the given process."""
    return os.path.join(ZFSLOCK_PIDS_DIR, str(pid or os.getpid()))


def _script_name() -> str | None:
    """Return the basename of the running script, mirroring bash behavior.

    When launched via ``python -m <package>``, ``sys.argv[0]`` is the
    package's ``__main__.py``, which never appears in the process cmdline;
    stale-lock detection would then treat every such lock as stale. Return
    the package name instead so it matches ``python -m <package>`` in
    /proc/<pid>/cmdline.

    Returns None when the name could never be verified against
    /proc/<pid>/cmdline (currently only the ``python -c`` launcher, whose
    cmdline a host such as a pytest-xdist worker rewrites after startup).
    Stale-lock detection treats None as "cannot verify; leave it alone".
    """
    if not sys.argv:
        return "python"
    script = os.path.basename(sys.argv[0])
    if script == "-c":
        # pytest-xdist workers and other execnet-launched processes start as
        # "python -c ..." and then rewrite their own cmdline (e.g. to
        # "[pytest-xdist running] ..."), so "-c" no longer appears in
        # /proc/<pid>/cmdline. Recording it would make stale-lock detection
        # delete live locks held by such processes.
        return None
    if script == "__main__.py":
        spec = getattr(sys.modules.get("__main__"), "__spec__", None)
        name = getattr(spec, "name", "") or ""
        if name.endswith(".__main__"):
            return name[: -len(".__main__")]
    return script


def _normalize_caller(value: str | None) -> str:
    """Return *value* as a lock-file caller label, or "" when it names nothing.

    A launcher supplies free text (a profile name, a GUI job name that may
    quote a dataset name). Control characters become spaces and whitespace
    runs collapse, so the label stays on one line; backslashes and double
    quotes are dropped or replaced because the bash lock manager writes the
    same files with printf and reads them back verbatim. The result is
    capped at 80 bytes of UTF-8 and never ends inside a multi-byte
    character, so both clients can always decode the file. Mirrors
    ``_zfslock_sanitize_caller`` in bin/zfslockmanager.
    """
    if not value:
        return ""
    value = value.replace("\\", "").replace('"', "'")
    # Regex: [\x00-\x1f\x7f]
    # Purpose: Match every ASCII control character (the C0 range and DEL),
    #          each of which becomes one space; no other character matches.
    # Example: "a\tb\nc\x7f" -> "a b c "
    value = re.sub(r"[\x00-\x1f\x7f]", " ", value)
    value = " ".join(value.split())
    encoded = value.encode("utf-8")[:_CALLER_MAX_BYTES]
    return encoded.decode("utf-8", errors="ignore")


def _read_field(lockfile: str, field: str) -> str | None:
    """Read a string field from a lock file."""
    if not os.path.isfile(lockfile):
        return None
    try:
        with open(lockfile, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    value = data.get(field)
    return str(value) if value is not None else None


def _read_pid(lockfile: str) -> int | None:
    """Read the pid field from a lock file as an integer."""
    raw = _read_field(lockfile, "pid")
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _types_conflict(type1: str, type2: str) -> bool:
    """Return True if two lock types conflict at the same dataset level."""
    if type1 == "r":
        return type2 in ("w", "x")
    if type1 in ("w", "x"):
        return type2 in ("r", "w", "x")
    return False


# Lock strength for same-PID conversion: an acquire may strengthen a held
# lock (r -> w -> x) but never weaken it.
_TYPE_RANK = {"": 0, "r": 1, "w": 2, "x": 3}


def _type_stronger(requested: str, held: str) -> bool:
    """Return True if *requested* is strictly stronger than *held*."""
    return _TYPE_RANK.get(requested, 0) > _TYPE_RANK.get(held, 0)


def _hierarchy_conflict(requested: str, existing: str, relationship: str) -> bool:
    """Return True if *existing* lock blocks *requested* via hierarchy."""
    if relationship == "same":
        return _types_conflict(requested, existing)

    if relationship == "ancestor":
        # Existing lock is on an ancestor of the requested dataset.
        if existing == "x":
            return True
        if existing == "w":
            return requested in ("w", "x")
        if existing == "r":
            return requested == "x"
        return False

    if relationship == "descendant":
        # Existing lock is on a descendant of the requested dataset.
        if requested == "x":
            return True
        if requested == "w":
            return existing in ("w", "x")
        if requested == "r":
            return existing == "x"
        return False

    return False


def _is_stale(lockfile: str) -> bool:
    """Return True if *lockfile* is stale and can be removed."""
    if not os.path.isfile(lockfile):
        return True

    pid = _read_pid(lockfile)
    if pid is None:
        return True

    try:
        os.kill(pid, 0)
    except OSError:
        return True

    script = _read_field(lockfile, "script")
    if script is None:
        return False  # Cannot verify; leave it alone.

    cmdline_path = f"/proc/{pid}/cmdline"
    if not os.path.isfile(cmdline_path):
        return False
    try:
        with open(cmdline_path, "rb") as f:
            cmdline = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return False

    # A live process may have an empty cmdline briefly after fork (before the
    # new program's argv is visible in /proc). Treat an empty/unreadable cmdline
    # as inconclusive and leave the lock alone; only mark stale when we can read
    # a non-empty cmdline and the script is definitively absent.
    if not cmdline.strip():
        return False

    return script not in cmdline


def _cleanup_stale() -> int:
    """Remove all stale lock files and return the count removed."""
    removed = 0
    if not os.path.isdir(ZFSLOCK_LOCKS_DIR):
        return removed
    for lockfile in glob.glob(os.path.join(ZFSLOCK_LOCKS_DIR, "*.lock")):
        if _is_stale(lockfile):
            try:
                os.unlink(lockfile)
                removed += 1
            except OSError:
                pass

    if os.path.isdir(ZFSLOCK_PIDS_DIR):
        for pidfile in glob.glob(os.path.join(ZFSLOCK_PIDS_DIR, "*")):
            try:
                pid = int(os.path.basename(pidfile))
                os.kill(pid, 0)
            except (ValueError, OSError):
                try:
                    os.unlink(pidfile)
                except OSError:
                    pass

    return removed


def _check_file(lockfile: str, requested_type: str, relationship: str) -> bool:
    """Return False if *lockfile* blocks *requested_type*, True otherwise."""
    if not os.path.isfile(lockfile):
        return True

    existing_type = _read_field(lockfile, "type")
    if existing_type is None:
        return True

    return not _hierarchy_conflict(requested_type, existing_type, relationship)


def _ancestors(dataset: str) -> list[str]:
    """Return ancestor dataset paths from immediate parent up to the pool."""
    ancestors = []
    parent = dataset
    while "/" in parent:
        parent = parent.rsplit("/", 1)[0]
        ancestors.append(parent)
    return ancestors


def _pool(dataset: str) -> str | None:
    """Return the pool component of a dataset, or None for a pool itself."""
    if "/" in dataset:
        return dataset.split("/", 1)[0]
    return None


def conflicting_lock_holders(dataset: str, lock_type: str) -> list[dict]:
    """Return holder details for every lock blocking *lock_type* on *dataset*.

    Mirrors the hierarchy walk in check() (same dataset, ancestors, pool,
    descendants) but without stopping at the first conflict, so a raised
    conflict error — or a user-facing refusal message — can name every
    blocking holder. Only local lock files are read; remote-authority
    holders are not listed.
    """
    type_names = {"r": "read", "w": "write", "x": "destroy"}
    candidates: list[tuple[str, str]] = [(_lock_file(dataset), "same")]
    candidates.extend((_lock_file(a), "ancestor") for a in _ancestors(dataset))
    pool = _pool(dataset)
    if pool:
        candidates.append((_lock_file(pool), "ancestor"))
    prefix = os.path.join(ZFSLOCK_LOCKS_DIR, f"{_encode(dataset)}%2F*.lock")
    candidates.extend((p, "descendant") for p in glob.glob(prefix))

    holders: list[dict] = []
    seen: set[str] = set()
    for lockfile, relationship in candidates:
        # The explicit pool candidate repeats the deepest ancestor for any
        # dataset path (it exists to match the bash walk); a lock on the pool
        # root must still be listed exactly once.
        if lockfile in seen:
            continue
        seen.add(lockfile)
        if not os.path.isfile(lockfile):
            continue
        existing_type = _read_field(lockfile, "type")
        if existing_type is None:
            continue
        if not _hierarchy_conflict(lock_type, existing_type, relationship):
            continue
        holders.append(
            {
                "dataset": _read_field(lockfile, "dataset") or lockfile,
                "type": type_names.get(existing_type, existing_type),
                "pid": _read_pid(lockfile) or 0,
                "script": _read_field(lockfile, "script") or "",
                "caller": _read_field(lockfile, "caller") or "",
                "acquired": _read_field(lockfile, "acquired") or "",
                "description": _read_field(lockfile, "description") or "",
            }
        )
    return holders


def _format_lock_holder(holder: dict) -> str:
    """Render one conflicting-lock holder dict as a log-friendly fragment."""
    part = f"held by dataset={holder['dataset']!r} type={holder['type']} pid={holder['pid']}"
    if holder.get("script"):
        part += f" script={holder['script']!r}"
    if holder.get("caller"):
        part += f" caller={holder['caller']!r}"
    if holder["acquired"]:
        part += f" acquired={holder['acquired']!r}"
    if holder["description"]:
        part += f" description={holder['description']!r}"
    return part


def format_lock_holders(holders: list[dict]) -> str:
    """Render conflicting-lock holder dicts as one log-friendly detail string."""
    return "; ".join(_format_lock_holder(holder) for holder in holders)


def _get_node_config() -> dict:
    """Return the cached node configuration."""
    global _node_config_cache
    if _node_config_cache is None:
        _node_config_cache = node_config.load_node_config()
    return _node_config_cache


def _is_remote_dataset(dataset: str) -> bool:
    """Return True if *dataset* should be locked on a remote storage node."""
    if os.environ.get("ZFSLOCK_REMOTE_DISABLED") == "1":
        return False
    host = node_config.get_lock_authority_host(dataset, _get_node_config())
    if host:
        return True
    env_host = os.environ.get("ZFSLOCK_REMOTE_HOST")
    if env_host and env_host != node_config._local_hostname():
        # Test override: treat configured pools as remote if not on the storage host.
        pool = _pool(dataset) or dataset
        if pool in (os.environ.get("ZFSLOCK_REMOTE_POOLS", "").split()):
            return True
    return False


def _get_lock_authority_host(dataset: str) -> str | None:
    """Return the remote host for *dataset*, or None if local."""
    if os.environ.get("ZFSLOCK_REMOTE_DISABLED") == "1":
        return None
    host = node_config.get_lock_authority_host(dataset, _get_node_config())
    if host:
        return host
    env_host = os.environ.get("ZFSLOCK_REMOTE_HOST")
    if env_host and env_host != node_config._local_hostname():
        pool = _pool(dataset) or dataset
        if pool in (os.environ.get("ZFSLOCK_REMOTE_POOLS", "").split()):
            return env_host
    return None


def _remote_bin(host: str) -> str:
    """Return the remote bin directory for the given host."""
    env_bin = os.environ.get("ZFSLOCK_REMOTE_BIN")
    if env_bin:
        return env_bin
    resolved = resolve_remote_bin(host)
    if resolved:
        return resolved
    return "/usr/local/lib/zfsutilities/current/bin"


def _remote_agent_cmd(host: str, *args: str) -> list[str]:
    """Build an SSH command that runs the remote lock agent with *args*."""
    remote_bin = _remote_bin(host)
    remote_args = " ".join(shlex.quote(a) for a in args)
    remote_cmd = f"{remote_bin}/zfslockmanager-remote {remote_args}"
    return [
        "ssh",
        "-n",
        "-T",
        "-o",
        "ConnectTimeout=10",
        f"root@{host}",
        remote_cmd,
    ]


def _run_remote(host: str, *args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    """Run a single-shot remote lock-agent command and return its result."""
    cmd = _remote_agent_cmd(host, *args)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _acquire_remote(dataset: str, lock_type: str, description: str = "", caller: str = "") -> str:
    """Acquire a lock on the remote storage node.

    *caller* names the job the lock is taken for. It travels as a fourth
    argument; an older agent ignores it and the lock then records the
    script alone.

    Returns a lock id of the form ``REMOTE:<remote_lockfile>``.
    """
    host = _get_lock_authority_host(dataset)
    if not host:
        raise RuntimeError(f"no remote lock authority for {dataset}")

    canonical_remote = f"{ZFSLOCK_LOCKS_DIR}/{_encode(dataset)}.lock"
    with _remote_hold_lock:
        if canonical_remote in _remote_holds:
            lock_id = f"REMOTE:{canonical_remote}"
            with _refcount_lock:
                _lock_refcounts[lock_id] = _lock_refcounts.get(lock_id, 0) + 1
            return lock_id

    hold_args = [dataset, lock_type, description]
    if caller:
        hold_args.append(caller)
    cmd = _remote_agent_cmd(host, "hold", *hold_args)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        text=True,
        errors="replace",
    )

    ready, _, _ = select.select([proc.stdout], [], [], 30)
    if not ready:
        proc.kill()
        proc.wait()
        raise RuntimeError(f"remote lock acquisition timeout for {dataset}")

    line = proc.stdout.readline()
    if line.startswith("LOCKED "):
        remote_lockfile = line[len("LOCKED ") :].strip()
        with _remote_hold_lock:
            _remote_holds[remote_lockfile] = proc
        atexit.register(_release_remote_atexit, remote_lockfile)
        return f"REMOTE:{remote_lockfile}"

    proc.kill()
    proc.wait()
    if line.startswith("CONFLICT"):
        raise RuntimeError(
            f"conflict: cannot acquire {lock_type} lock on {dataset} on {host}: {line.strip()}"
        )
    raise RuntimeError(f"remote lock acquisition failed for {dataset}: {line.strip()}")


def _check_remote(dataset: str, lock_type: str) -> bool:
    """Return True if *lock_type* can be acquired on *dataset* remotely."""
    host = _get_lock_authority_host(dataset)
    if not host:
        return False
    result = _run_remote(host, "check", dataset, lock_type, timeout=30)
    if result.returncode != 0:
        return False
    return '"available": true' in result.stdout


def _release_remote(lock_id: str) -> bool:
    """Release a remote lock by terminating its SSH holder process."""
    remote_lockfile = lock_id[len("REMOTE:") :]
    with _remote_hold_lock:
        proc = _remote_holds.pop(remote_lockfile, None)
    if proc is None:
        return True
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    return True


def _release_remote_atexit(remote_lockfile: str) -> None:
    """atexit helper that releases a single remote hold if still present."""
    lock_id = f"REMOTE:{remote_lockfile}"
    with _refcount_lock:
        refcount = _lock_refcounts.get(lock_id, 0)
        if refcount > 1:
            _lock_refcounts[lock_id] = 1
    _release_remote(lock_id)


def _list_remote_locks() -> list[dict]:
    """Return active locks from the remote storage node."""
    cfg = _get_node_config()
    host = cfg.get("storage_host")
    if not host or node_config.is_storage_host(cfg):
        return []
    result = _run_remote(host, "list", timeout=30)
    if result.returncode != 0:
        return []

    locks: list[dict] = []
    for line in result.stdout.splitlines():
        line = line.rstrip(",").strip()
        if '"dataset"' not in line:
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        pid = data.get("pid")
        try:
            pid = int(pid) if pid is not None else 0
        except ValueError:
            pid = 0
        locks.append(
            {
                "dataset": data.get("dataset", ""),
                "type": data.get("type", ""),
                "pid": pid,
                "script": data.get("script", ""),
                "caller": data.get("caller", "") or "",
                "acquired": data.get("acquired", ""),
                "description": data.get("description", ""),
                "host": host,
            }
        )
    return locks


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _check_local_walk(dataset: str, lock_type: str, skip: str | None = None) -> bool:
    """Return True if local lock files show *lock_type* acquirable on *dataset*.

    Cleans up stale locks first, then checks the target dataset, its
    ancestors, and its descendants. Never contacts a remote authority.
    *skip* names a lock file to ignore in the same-dataset slot — used by
    same-PID lock conversion, which replaces that file instead of
    conflicting with it.
    """
    _cleanup_stale()

    # Same dataset.
    same_lockfile = _lock_file(dataset)
    if same_lockfile != skip and not _check_file(same_lockfile, lock_type, "same"):
        return False

    # Ancestors.
    for ancestor in _ancestors(dataset):
        if not _check_file(_lock_file(ancestor), lock_type, "ancestor"):
            return False

    # Pool ancestor (redundant for non-dataset pools, but matches bash).
    pool = _pool(dataset)
    if pool and not _check_file(_lock_file(pool), lock_type, "ancestor"):
        return False

    # Descendants.
    prefix = os.path.join(ZFSLOCK_LOCKS_DIR, f"{_encode(dataset)}%2F*.lock")
    for lockfile in glob.glob(prefix):
        if not _check_file(lockfile, lock_type, "descendant"):
            return False

    return True


def check(dataset: str, lock_type: str) -> bool:
    """Return True if *lock_type* can be acquired on *dataset*.

    This cleans up stale locks first, then checks the target dataset, its
    ancestors, and its descendants. Datasets whose lock authority is a
    remote host are checked over ssh.
    """
    if not dataset or lock_type not in ("r", "w", "x"):
        log_msg("WARN: zfs_lock_manager.check requires dataset and valid type")
        return False

    if _is_remote_dataset(dataset):
        return _check_remote(dataset, lock_type)

    return _check_local_walk(dataset, lock_type)


def check_local(dataset: str, lock_type: str) -> bool:
    """Return True if *lock_type* is acquirable going by local lock files only.

    Same walk as check(), but never takes the remote branch, so it is safe
    to call from latency-sensitive GUI paths (button sensitivity). For
    remote-authority datasets it only sees locks recorded on this host;
    runtime lock acquisition remains the enforcing fence.
    """
    if not dataset or lock_type not in ("r", "w", "x"):
        log_msg("WARN: zfs_lock_manager.check_local requires dataset and valid type")
        return False

    return _check_local_walk(dataset, lock_type)


def list_active_locks() -> list[dict]:
    """Return all currently active ZFS dataset locks.

    Reads ``ZFSLOCK_LOCKS_DIR/*.lock``, parses each JSON lock file, and
    skips stale entries (owner PID is dead).  In two-node mode, locks from
    the storage node are also included.  Returns a list of dicts with keys:
    dataset, type, pid, script, caller, acquired, description, host.  A
    lock records ``caller`` only when its taker named the job it was taken
    for; otherwise the key is an empty string.
    """
    cfg = _get_node_config()
    this_host = cfg.get("this_host", node_config._local_hostname())

    locks: list[dict] = []
    if os.path.isdir(ZFSLOCK_LOCKS_DIR):
        for lock_path in glob.glob(os.path.join(ZFSLOCK_LOCKS_DIR, "*.lock")):
            # Skip remote-conflict markers created by the bash lock manager.
            if os.path.basename(lock_path).startswith(".remote-conflict."):
                continue
            try:
                with open(lock_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue

            pid = data.get("pid")
            if not isinstance(pid, int) or pid <= 0:
                continue

            try:
                os.kill(pid, 0)
            except OSError:
                continue

            dataset = data.get("dataset")
            if not dataset:
                encoded_name = os.path.basename(lock_path)[:-5]
                dataset = urllib.parse.unquote(encoded_name)

            locks.append(
                {
                    "dataset": dataset,
                    "type": data.get("type", ""),
                    "pid": pid,
                    "script": data.get("script", ""),
                    "caller": data.get("caller", "") or "",
                    "acquired": data.get("acquired", ""),
                    "description": data.get("description", ""),
                    "host": this_host,
                }
            )

    if node_config.is_two_node(cfg) and not node_config.is_storage_host(cfg):
        try:
            locks.extend(_list_remote_locks())
        except Exception as exc:
            log_msg(f"WARN: could not list remote locks: {exc}")

    locks.sort(key=lambda lock: (lock["dataset"], lock["type"], lock["pid"]))
    return locks


def _write_lock_file(lockfile: str, data: dict) -> None:
    """Write a lock file atomically (tmp file + rename).

    Other processes never see a partially-written (empty/truncated) lock
    file. Raises OSError on failure; the caller wraps it in RuntimeError.
    """
    lock_dir = os.path.dirname(lockfile)
    fd, tmp_path = tempfile.mkstemp(dir=lock_dir, prefix=".lock-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.write("\n")
        os.replace(tmp_path, lockfile)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _convert_lock_file(lockfile: str, lock_type: str, description: str) -> None:
    """Convert a lock this process holds to a strictly stronger type.

    Keeps the holder's pid and script (the owning process is unchanged, and
    the stale check matches on that script) and the caller (the same job
    still holds the lock); rewrites type, description, and the acquired
    timestamp. Raises OSError on failure.
    """
    dataset = _read_field(lockfile, "dataset") or ""
    pid = _read_pid(lockfile)
    script = _read_field(lockfile, "script") or _script_name()
    timestamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    data = {
        "dataset": dataset,
        "type": lock_type,
        "pid": pid if pid is not None else os.getpid(),
        "script": script,
        "acquired": timestamp,
        "description": description,
    }
    # A file written before callers existed has none; the environment then
    # names the job as it would for a fresh acquisition.
    caller = _read_field(lockfile, "caller")
    if caller:
        data["caller"] = _normalize_caller(caller)
    _write_lock_file(lockfile, data)


def acquire(
    dataset: str,
    lock_type: str,
    description: str = "",
    caller: str | None = None,
) -> str:
    """Acquire a lock on *dataset*.

    *caller* names the job the lock is taken for and is recorded in the lock
    file; None takes the ``ZFSLOCK_CALLER`` environment variable, and an
    empty result records the script alone.

    Returns the lock file path (lock_id) on success.  Raises RuntimeError on
    conflict or error.
    """
    if not dataset or lock_type not in ("r", "w", "x"):
        raise RuntimeError("zfs_lock_manager.acquire requires dataset and valid type")

    caller = _normalize_caller(os.environ.get("ZFSLOCK_CALLER") if caller is None else caller)
    _ensure_dirs()
    _cleanup_stale()

    # Two-node: storage-owned dataset locks are held on the storage node.
    if _is_remote_dataset(dataset):
        lock_id = _acquire_remote(dataset, lock_type, description, caller)
        with _refcount_lock:
            _lock_refcounts[lock_id] = _lock_refcounts.get(lock_id, 0) + 1
        return lock_id

    lockfile = _lock_file(dataset)

    # Re-entry: same PID already holds this lock.
    existing_pid = _read_pid(lockfile)
    if existing_pid == os.getpid():
        with _refcount_lock:
            if lockfile in _lock_refcounts:
                if _type_stronger(lock_type, _read_field(lockfile, "type") or ""):
                    # Same-process conversion to a stronger type. The walk
                    # skips our own lock file (it is being replaced, not
                    # conflicted with) but still honors every other holder,
                    # so a descendant read lock still blocks a w -> x
                    # conversion. Local locks only; remote re-entry keeps
                    # the held type (bash drives remote conversions).
                    if not _is_remote_dataset(dataset) and not _check_local_walk(
                        dataset, lock_type, skip=lockfile
                    ):
                        holders = [
                            h
                            for h in conflicting_lock_holders(dataset, lock_type)
                            if h.get("pid") != os.getpid()
                        ]
                        if holders:
                            details = "; ".join(_format_lock_holder(h) for h in holders)
                            raise RuntimeError(
                                f"conflict: cannot convert {lock_type} lock on {dataset}: {details}"
                            )
                        raise RuntimeError(
                            f"conflict: cannot convert {lock_type} lock on {dataset}"
                        )
                    try:
                        _convert_lock_file(lockfile, lock_type, description)
                    except OSError as exc:
                        raise RuntimeError(
                            f"failed to convert lock file {lockfile}: {exc}"
                        ) from exc
                _lock_refcounts[lockfile] += 1
                return lockfile
        # File exists but we lost the refcount; treat as fresh acquisition.

    if not check(dataset, lock_type):
        holders = conflicting_lock_holders(dataset, lock_type)
        if holders:
            details = "; ".join(_format_lock_holder(h) for h in holders)
            raise RuntimeError(f"conflict: cannot acquire {lock_type} lock on {dataset}: {details}")
        raise RuntimeError(f"conflict: cannot acquire {lock_type} lock on {dataset}")

    timestamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    data = {
        "dataset": dataset,
        "type": lock_type,
        "pid": os.getpid(),
        "script": _script_name(),
        "acquired": timestamp,
        "description": description,
    }
    if caller:
        data["caller"] = caller

    try:
        _write_lock_file(lockfile, data)
    except OSError as exc:
        raise RuntimeError(f"failed to write lock file {lockfile}: {exc}") from exc

    pidfile = _pid_file()
    try:
        with open(pidfile, "a", encoding="utf-8") as f:
            f.write(f"{lockfile}\n")
    except OSError as exc:
        # Best-effort tracking; do not fail the acquisition.
        log_msg(f"WARN: failed to update pidfile {pidfile}: {exc}")

    with _refcount_lock:
        _lock_refcounts[lockfile] = _lock_refcounts.get(lockfile, 0) + 1

    return lockfile


def acquire_multiple(lock_type: str, datasets: list[str]) -> list[str]:
    """Acquire locks on multiple datasets in a deadlock-free order.

    Datasets are sorted by path depth then lexicographically, redundant
    ancestors are removed, and all locks are acquired.  If any acquisition
    fails, all locks acquired so far are released and an exception is raised.
    """
    if not datasets:
        return []

    # Sort by depth then lexicographically.
    sorted_datasets = sorted(datasets, key=lambda ds: (ds.count("/"), ds))

    # Remove duplicates.
    unique = []
    seen = set()
    for ds in sorted_datasets:
        if ds not in seen:
            seen.add(ds)
            unique.append(ds)

    # Remove ancestor paths that have a descendant also requested, keeping
    # only the most specific (deepest) datasets.  This matches the bash
    # zfslock_acquire_multiple behavior.
    kept = []
    n = len(unique)
    for i, ds in enumerate(unique):
        redundant = False
        for j in range(i + 1, n):
            if unique[j] == ds or unique[j].startswith(ds + "/"):
                redundant = True
                break
        if not redundant:
            kept.append(ds)

    acquired: list[str] = []
    try:
        for ds in kept:
            lock_id = acquire(ds, lock_type)
            acquired.append(lock_id)
    except RuntimeError:
        for lock_id in acquired:
            release(lock_id)
        raise

    return acquired


def release(lock_id: str) -> bool:
    """Release a lock by its lock file path.

    Returns True on success or if the lock was already released.  Returns
    False if the lock is owned by another process.
    """
    if not lock_id:
        log_msg("WARN: zfs_lock_manager.release requires a lock_id")
        return False

    if lock_id.startswith("REENTRY:"):
        return True

    # Remote locks are held by an SSH session on the storage node.
    if lock_id.startswith("REMOTE:"):
        with _refcount_lock:
            refcount = _lock_refcounts.get(lock_id, 1)
            if refcount > 1:
                _lock_refcounts[lock_id] = refcount - 1
                return True
            _lock_refcounts.pop(lock_id, None)
        return _release_remote(lock_id)

    if not os.path.isfile(lock_id):
        with _refcount_lock:
            _lock_refcounts.pop(lock_id, None)
        return True

    lock_pid = _read_pid(lock_id)
    if lock_pid is not None and lock_pid != os.getpid():
        log_msg(f"WARN: cannot release lock owned by PID {lock_pid} (we are {os.getpid()})")
        return False

    with _refcount_lock:
        refcount = _lock_refcounts.get(lock_id, 1)
        if refcount > 1:
            _lock_refcounts[lock_id] = refcount - 1
            return True
        _lock_refcounts.pop(lock_id, None)

    try:
        os.unlink(lock_id)
    except OSError as exc:
        log_msg(f"WARN: failed to remove lock file {lock_id}: {exc}")
        return False

    pidfile = _pid_file()
    if os.path.isfile(pidfile):
        try:
            with open(pidfile, "r", encoding="utf-8") as f:
                lines = [line for line in f.read().splitlines() if line != lock_id]
            if lines:
                with open(pidfile, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
            else:
                os.unlink(pidfile)
        except OSError as exc:
            log_msg(f"WARN: failed to update pidfile {pidfile}: {exc}")

    return True


@contextmanager
def lock(
    dataset: str,
    lock_type: str,
    description: str = "",
    caller: str | None = None,
):
    """Context manager that acquires and releases a single lock.

    *caller* names the job the lock is taken for (see acquire()).
    """
    lock_id = acquire(dataset, lock_type, description, caller)
    try:
        yield lock_id
    finally:
        release(lock_id)


@contextmanager
def locks(lock_type: str, datasets: list[str]):
    """Context manager that acquires and releases multiple locks."""
    lock_ids = acquire_multiple(lock_type, datasets)
    try:
        yield lock_ids
    finally:
        for lock_id in lock_ids:
            release(lock_id)
