"""Temporary exposure of a volume's snapshot devices, for mounting a snapshot.

A volume snapshot has no block device of its own while the volume's ``snapdev``
property is ``hidden`` (ZFS's default). The Datasets page sets the property to
``visible`` for as long as one of the volume's snapshots is loop-attached, and
restores the volume's own setting when the last one detaches. Setting
``snapdev`` creates and removes only the snapshot devices — the volume itself is
untouched — so this is safe while the volume is in use.

The volume's previous setting is written to the state file before anything is
changed, so a GUI crash cannot leave a volume exposed: the next GUI start
releases every recorded volume whose snapshots are no longer attached.

Callers hold the volume's dataset write lock (zlm); this module has no lock of
its own. Every function returns a one-line reason instead of raising, so a
refusal reads the same as every other refused Datasets-page action.
"""

import json
import os
import subprocess
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack, nullcontext

from logging_config import log_msg
from paths import get_snapshot_device_exposure_path
from zfs_repository import block_device_id, zvol_device_path

_PROP = "snapdev"
_VISIBLE = "visible"


def load_exposures(state_path: str | None = None) -> dict[str, dict[str, str]]:
    """Return ``{volume: {"value": ..., "source": ...}}`` from the state file.

    A missing file is an empty record. An unreadable or malformed one is empty
    too, with a WARN naming the file.
    """
    path = state_path or get_snapshot_device_exposure_path()
    try:
        with open(path) as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log_msg(f"WARN: Could not read the snapshot-device record {path}: {exc}")
        return {}
    volumes = data.get("volumes") if isinstance(data, dict) else None
    if not isinstance(volumes, dict):
        return {}
    return {
        volume: entry
        for volume, entry in volumes.items()
        if isinstance(entry, dict)
        and isinstance(entry.get("value"), str)
        and isinstance(entry.get("source"), str)
    }


def save_exposures(exposures: dict[str, dict[str, str]], state_path: str | None = None) -> bool:
    """Write *exposures* to the state file. Returns False when it could not be written.

    The file is written whole and renamed into place, so a reader never sees a
    half-written record.
    """
    path = state_path or get_snapshot_device_exposure_path()
    temporary = f"{path}.tmp"
    try:
        # A bare file name has no directory to make.
        if os.path.dirname(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(temporary, "w") as handle:
            json.dump({"volumes": exposures}, handle, indent=2)
        os.replace(temporary, path)
    except OSError as exc:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        log_msg(f"WARN: Could not write the snapshot-device record {path}: {exc}")
        return False
    return True


def snapshot_devices_attached(repo, volume: str) -> bool:
    """Return True while a loop device is attached to a snapshot of *volume*.

    The loop listing is matched by device id: losetup names the resolved
    /dev/zd device, never the /dev/zvol path. Also True when that cannot be
    read: an unverifiable volume is never treated as free to release.
    A volume that no longer exists has no snapshot devices left to protect
    and returns False so its record can be dropped.
    """
    try:
        attached = repo.loop_attached_backing_ids()
        if attached is None:
            return True
        if not attached:
            return False
        prefix = f"{volume}@"
        try:
            rows = repo.list_snapshots(volume, depth=1)
        except subprocess.CalledProcessError as exc:
            return "does not exist" not in (exc.stderr or "")
        for row in rows:
            if (
                row.name.startswith(prefix)
                and block_device_id(zvol_device_path(row.name)) in attached
            ):
                return True
        return False
    except (subprocess.CalledProcessError, FileNotFoundError):
        return True


def expose_volume_snapshots(repo, volume: str, state_path: str | None = None) -> str | None:
    """Make *volume*'s snapshot devices exist; return None, or a reason string.

    Idempotent. A volume whose ``snapdev`` is already ``visible`` is left alone
    and not recorded: that setting is the operator's.
    """
    try:
        value, source = repo.get_property_source(volume, _PROP)
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        return f"could not read snapdev on {volume} ({exc})"
    if value == _VISIBLE:
        return None
    record = {"value": value, "source": source}
    exposures = load_exposures(state_path)
    if exposures.get(volume) != record:
        exposures[volume] = record
        if not save_exposures(exposures, state_path):
            return f"could not record the snapdev setting of {volume}"
    if not repo.set_property(volume, _PROP, _VISIBLE):
        _forget(state_path, volume)
        return f"could not expose the snapshot devices of {volume}"
    log_msg(f"INFO: Exposed the snapshot devices of {volume}")
    return None


def release_volume_snapshots(repo, volume: str, state_path: str | None = None) -> str | None:
    """Restore *volume*'s own ``snapdev``; return None, or a reason string.

    Does nothing for a volume this module did not expose. A volume that still
    has a snapshot attached keeps its exposure until the last one detaches. A
    record whose volume is no longer visible has nothing to restore and is
    dropped; a failed restore keeps the record for the next attempt.
    """
    exposures = load_exposures(state_path)
    record = exposures.get(volume)
    if record is None or snapshot_devices_attached(repo, volume):
        return None
    try:
        value, _source = repo.get_property_source(volume, _PROP)
    except subprocess.CalledProcessError as exc:
        if "does not exist" not in (exc.stderr or ""):
            return f"could not read snapdev on {volume}"
        value = ""  # the volume itself is gone; its record has nothing left to restore
    except FileNotFoundError:
        return f"could not read snapdev on {volume}"
    if value == _VISIBLE:
        if not _restore(repo, volume, record):
            return f"could not restore snapdev on {volume}"
        _forget(state_path, volume)
        log_msg(f"INFO: Hid the snapshot devices of {volume}")
    else:
        _forget(state_path, volume)
        log_msg(f"INFO: Released the snapshot-device record of {volume}")
    return None


def reconcile_volume_snapshots(
    repo,
    state_path: str | None = None,
    lock: Callable[[str], AbstractContextManager] | None = None,
) -> list[tuple[str, str]]:
    """Release every recorded volume that has no snapshot attached.

    This is the GUI-crash path: the Datasets page runs it once per GUI
    start. *lock*, when given, is called with each volume's name and must
    return a context manager that holds that volume's dataset write lock
    while it is released (the page passes its lock manager's); a volume
    whose lock cannot be had stays recorded. Returns ``(volume, reason)``
    for each volume that could not be released.
    """
    reasons = []
    for volume in load_exposures(state_path):
        with ExitStack() as held:
            try:
                held.enter_context(lock(volume) if lock is not None else nullcontext())
            except RuntimeError as exc:
                reasons.append((volume, f"could not lock {volume} ({exc})"))
                continue
            reason = release_volume_snapshots(repo, volume, state_path)
        if reason:
            reasons.append((volume, reason))
    return reasons


def _restore(repo, volume: str, record: dict[str, str]) -> bool:
    """Put a volume's own snapdev setting back the way it was recorded."""
    if record["source"] == "local":
        return repo.set_property(volume, _PROP, record["value"])
    return repo.inherit_property(volume, _PROP)


def _forget(state_path: str | None, volume: str) -> None:
    """Drop *volume* from the state file."""
    exposures = load_exposures(state_path)
    if exposures.pop(volume, None) is not None:
        save_exposures(exposures, state_path)
