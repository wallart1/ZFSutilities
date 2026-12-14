"""ZFS command repository — isolates zfs/zpool subprocess calls.

All direct zfs/zpool invocations from the GUI layer live here. Methods return
typed dataclasses for reads and booleans for mutating operations. Read methods
raise subprocess.CalledProcessError on failure so callers can decide how to
handle errors; write methods swallow the exception and return success/failure.
"""

import json
import os
import re
import shlex
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

import path_utils
from logging_config import log_msg
from pool_create import TOPOLOGIES, validate_raid10_count
from pool_profiles import POOL_PROPERTIES, POOL_PROPERTY_VALUES

if TYPE_CHECKING:
    from enclosure_inventory import EnclosureInventory


def is_dataset_encrypted(path):
    """Return True if *path* resides on an encrypted ZFS dataset."""
    if not path:
        return False
    abs_path = os.path.abspath(path)
    try:
        result = subprocess.run(
            ["zfs", "list", "-H", "-o", "name,mountpoint"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            return False
        datasets = []
        for line in result.stdout.strip().splitlines():
            parts = line.split("\t", 1)
            if len(parts) == 2:
                datasets.append((parts[0], parts[1]))
        candidate = None
        for ds, mp in datasets:
            mp = mp.rstrip("/")
            if (abs_path.startswith(mp + "/") or abs_path == mp) and (
                candidate is None or len(mp) > len(candidate[1])
            ):
                candidate = (ds, mp)
        if candidate is None:
            return False
        ds_name = candidate[0]
        result = subprocess.run(
            ["zfs", "get", "-H", "-o", "value", "encryption", ds_name],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            return False
        enc = result.stdout.strip()
        return enc not in ("", "-", "off")
    except Exception:
        return False


def _list_fs_mount_state():
    """Return filesystem ``(name, mountpoint, mounted)`` rows, or None on failure.

    Rows whose mountpoint is legacy/none/empty are skipped: they have no
    path to validate. On any query failure None is returned so callers can
    refuse to act on an unverifiable mount state.
    """
    try:
        result = subprocess.run(
            ["zfs", "list", "-H", "-o", "name,mountpoint,mounted", "-t", "filesystem"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    rows = []
    for line in result.stdout.strip().splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        name, mountpoint, mounted = (p.strip() for p in parts)
        if not name or mountpoint in ("", "-", "none", "legacy"):
            continue
        mountpoint = mountpoint.rstrip("/")
        if not mountpoint:
            mountpoint = "/"
        rows.append((name, mountpoint, mounted))
    return rows


def validate_dest_mount_chain(dest):
    """Validate that *dest* is reachable through its ZFS mount chain.

    Every filesystem dataset whose mountpoint is a path prefix of *dest*
    must be mounted and its mountpoint must resolve to a real mountpoint.
    The reachability check catches shadowed mounts: a dataset can report
    ``mounted=yes`` while a later mount over an ancestor (e.g. a pool root
    with ``canmount=noauto`` mounted after its children) makes its path
    unreachable, which would otherwise send backups into the covering
    filesystem or fail with a bare rsync mkdir error. A dataset on the path
    that is not mounted while children are mounted beneath it gets a
    message pointing at Repair Mount Order instead of "mount it": mounting
    it would be what covers the children. That message names a repair the
    Dashboard offers only for a dataset ZFS can mount; one whose
    ``canmount`` cannot be read is refused without asking for the mount.
    A dataset with ``canmount=off`` is never mounted and never refused: it
    can cover nothing, so the destination lands on the dataset mounted
    beneath it or on the one above it.

    Returns a tuple ``(ok, message, base_mountpoint)``. When *ok* is False,
    *message* names the offending dataset and the reason. *base_mountpoint*
    is the mountpoint of the deepest MOUNTED dataset lying on the path
    (None when the destination is not on any ZFS filesystem, in which case
    the chain is unfenced and *ok* is True). A failing ``zfs list`` refuses
    the chain: an unverifiable destination must not be written to.
    """
    if not dest or not dest.strip():
        return False, "destination path is empty", None
    abs_path = os.path.normpath(os.path.abspath(dest))
    rows = _list_fs_mount_state()
    if rows is None:
        return False, "could not verify the destination mount chain: zfs list failed", None

    chain = _covering_datasets(abs_path, rows)

    base = None
    for name, mountpoint, mounted in chain:
        if mounted != "yes":
            # Children already mounted beneath it rule out mounting it here:
            # the mount would cover them (see find_unmounted_parents). The
            # Dashboard repairs that only for a dataset ZFS can mount, so
            # the pointer is given only then.
            children = mounted_beneath(mountpoint, rows=rows, reachable_only=True)
            # ZFS never mounts a dataset with canmount=off, so it covers
            # nothing: a destination under its mountpoint lands on the
            # dataset mounted beneath it, or on the one above it. "" is a
            # canmount that could not be read: whether ZFS can mount the
            # dataset is then unknown, so the message says what was seen
            # and what to check — never "mount it".
            canmount = _zfs_get_property(name, "canmount")
            if canmount == "off":
                continue
            if children:
                described = describe_mounted_children(children)
                message = (
                    f"dataset {name} is not mounted while {described.subject} "
                    f"mounted beneath {mountpoint} — mounting it would cover "
                    f"{described.pronoun}; "
                )
                if canmount == "":
                    message += (
                        f"its canmount could not be read; check it with "
                        f"zfs get canmount {name} before writing to {abs_path}"
                    )
                else:
                    message += (
                        f"use Repair Mount Order on the Dashboard before writing to {abs_path}"
                    )
                return False, message, None
            return (
                False,
                (
                    f"dataset {name} covers {mountpoint} but is not mounted; "
                    f"mount it before writing to {abs_path}"
                ),
                None,
            )
        if mountpoint_unreachable(mountpoint):
            return (
                False,
                (
                    f"dataset {name} reports itself mounted at {mountpoint} but the "
                    "path is unreachable — it is shadowed by a later mount over an "
                    "ancestor (e.g. a pool root mounted after its children); fix the "
                    f"mount order before writing to {abs_path}"
                ),
                None,
            )
        if base is None:
            base = mountpoint
    return True, "", base


def _covering_datasets(abs_path, rows):
    """Datasets whose mountpoint lies on *abs_path*, deepest mountpoint first.

    A filesystem mounted at ``/`` lies on every path: the ``mountpoint + "/"``
    test below cannot see it (``"//"`` prefixes nothing).
    """
    chain = [
        (name, mountpoint, mounted)
        for name, mountpoint, mounted in rows
        if abs_path == mountpoint or abs_path.startswith(mountpoint + "/") or mountpoint == "/"
    ]
    chain.sort(key=lambda item: len(item[1]), reverse=True)
    return chain


def pool_covering_path(path):
    """Return the pool of the deepest mounted ZFS filesystem on *path*.

    The transfer-rate resolver caps a transfer by the pools it touches, and
    an rsync step touches the pool of the dataset its local endpoint sits
    on — the deepest mounted one when datasets nest, since that is where
    the files land (an unmounted dataset's mountpoint is just a directory
    on the next dataset up).

    Returns None when *path* is not on a ZFS filesystem or the mount state
    cannot be listed: an endpoint off ZFS touches no pool, and an
    unlistable state is no reason to name one.
    """
    if not path or not path.strip():
        return None
    rows = _list_fs_mount_state()
    if rows is None:
        return None
    abs_path = os.path.normpath(os.path.abspath(path))
    for name, _mountpoint, mounted in _covering_datasets(abs_path, rows):
        if mounted == "yes":
            return name.split("/", 1)[0]
    return None


def find_unreachable_mounts(rows=None):
    """Return mounted filesystems whose mountpoint path is unreachable.

    Each row is a dict with ``name``, ``mountpoint``, and ``kind``
    ("unreachable"). A dataset that the kernel lists as mounted while its
    mountpoint path is missing or not an actual mountpoint is erroneous
    regardless of cause (a later mount over an ancestor — a shadowed mount
    — or an unmounted parent — an orphan): data written through the path
    lands in the wrong filesystem, and ``zfs unmount`` cannot address it by
    path. Returns [] when the mount state cannot be queried. *rows* reuses
    a listing from ``_list_fs_mount_state()``.
    """
    if rows is None:
        rows = _list_fs_mount_state()
    if rows is None:
        return []
    unreachable = []
    for name, mountpoint, mounted in rows:
        if mounted != "yes":
            continue
        if mountpoint_unreachable(mountpoint):
            unreachable.append({"name": name, "mountpoint": mountpoint, "kind": "unreachable"})
    return unreachable


def lies_beneath(path, mountpoint):
    """Return True when *path* sits strictly beneath *mountpoint*.

    Both are normalized mountpoints (no trailing slash). Nothing lies
    beneath ``/``: every mount does by name only, and the repair must never
    treat the root filesystem as a parent to reorder.
    """
    if mountpoint == "/":
        return False
    return path.startswith(mountpoint + "/")


def mounted_beneath(mountpoint, rows=None, reachable_only=False):
    """Return the mounted filesystems beneath *mountpoint*.

    Each entry is a ``(name, mountpoint)`` pair, shallowest path first.
    With *reachable_only*, a mounted filesystem whose path is not a real
    mountpoint is left out: it is already an unreachable mount, and
    remounting the dataset above it is that mount's recovery rather than a
    hazard. Returns None when the mount state cannot be queried — a caller
    about to mount *mountpoint* must refuse on None, since the mount would
    cover everything mounted beneath it. *rows* reuses a listing from
    ``_list_fs_mount_state()``.
    """
    if rows is None:
        rows = _list_fs_mount_state()
    if rows is None:
        return None
    target = mountpoint.rstrip("/") or "/"
    beneath = [
        (name, child_point)
        for name, child_point, mounted in rows
        if mounted == "yes" and lies_beneath(child_point, target)
    ]
    if reachable_only:
        # A second pass: the reachability test touches the filesystem, so it
        # runs on the candidates only, never on every mounted filesystem.
        beneath = [
            (name, child_point)
            for name, child_point in beneath
            if not mountpoint_unreachable(child_point)
        ]
    beneath.sort(key=lambda entry: (entry[1].count("/"), entry[0]))
    return beneath


class ChildrenText(NamedTuple):
    """How a message names the children mounted beneath a dataset."""

    subject: str  # "tank/a is" or "tank/a, tank/b and 2 more are"
    pronoun: str  # "it" or "them"


def describe_mounted_children(children):
    """Return the ``ChildrenText`` naming *children* for a message.

    *children* holds finding rows (dicts with ``name``) or the
    ``(name, mountpoint)`` pairs ``mounted_beneath`` returns. At most three
    are named; the rest fold into a count.
    """
    names = [child["name"] if isinstance(child, dict) else child[0] for child in children]
    if len(names) == 1:
        return ChildrenText(f"{names[0]} is", "it")
    if len(names) > 3:
        return ChildrenText(f"{', '.join(names[:3])} and {len(names) - 3} more are", "them")
    return ChildrenText(f"{', '.join(names[:-1])} and {names[-1]} are", "them")


def find_unmounted_parents(rows=None):
    """Return datasets that are not mounted while children are mounted beneath them.

    A dataset ZFS can mount (``canmount`` is not ``off``) that is not
    mounted, yet has a reachable mounted dataset beneath its mountpoint,
    sits below its children: they were mounted onto a directory of the
    filesystem above it, as happens at boot under a pool root with
    ``canmount=noauto``. Nothing is out of reach yet, but mounting the
    dataset covers every child beneath it — the shadowed-mount fault — so
    the Dashboard reports it and Repair Mount Order mounts it first.

    Each row is a dict with ``name``, ``mountpoint``, ``kind``
    ("unmounted_parent"), and ``children`` (the reachable mounted datasets
    beneath it, as ``name``/``mountpoint`` dicts). A mounted child that is
    itself unreachable is not a reason: ``find_unreachable_mounts`` already
    reports it, and remounting the dataset above it is its recovery.
    Returns [] when the mount state cannot be queried. *rows* reuses a
    listing from ``_list_fs_mount_state()``.
    """
    if rows is None:
        rows = _list_fs_mount_state()
    if rows is None:
        return []
    found = []
    for name, mountpoint, mounted in rows:
        if mounted == "yes":
            continue
        children = mounted_beneath(mountpoint, rows=rows, reachable_only=True)
        if not children:
            continue
        # "" is a failed read: mountability unverified, so not a finding.
        if _zfs_get_property(name, "canmount") in ("off", ""):
            continue
        found.append(
            {
                "name": name,
                "mountpoint": mountpoint,
                "kind": "unmounted_parent",
                "children": [{"name": child, "mountpoint": point} for child, point in children],
            }
        )
    return found


def find_mount_order_problems(rows=None):
    """Return every mount-order finding: unreachable mounts, then unmounted parents.

    One listing feeds both detectors. *rows* reuses a listing from
    ``_list_fs_mount_state()``. A listing that fails is answered here once,
    as no finding — the detectors would otherwise each ask for it again.
    """
    if rows is None:
        rows = _list_fs_mount_state()
    if rows is None:
        return []
    return find_unreachable_mounts(rows=rows) + find_unmounted_parents(rows=rows)


def mountpoint_unreachable(mountpoint):
    """Return True when *mountpoint* does not lead to a mount of its own.

    For a dataset ZFS reports as mounted, a missing path or a path that is
    not a mountpoint means its mount is shadowed (a later mount over an
    ancestor sits on top) or orphaned (its parent mount is gone). Under a
    cover the path may still resolve — to a leftover empty directory of the
    same name inside the covering filesystem — so the mountpoint test, not
    existence alone, decides.
    """
    return not os.path.isdir(mountpoint) or not os.path.ismount(mountpoint)


@dataclass
class StackedMount:
    """A mount attached on top of another mount (a /proc mountinfo row)."""

    mountpoint: str
    fstype: str
    source: str


# Regex: \\([0-7]{3})
# Matches one octal escape as the kernel writes it in /proc/self/mountinfo
# path fields, e.g. "\040" for a space in "/tank/my data". Group 1 is the
# three octal digits. Used with re.sub to restore the real path.
_MOUNTINFO_ESCAPE_RE = re.compile(r"\\([0-7]{3})")


def _mountinfo_unescape(field):
    """Decode the kernel's octal escapes in a mountinfo path field."""
    return _MOUNTINFO_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 8)), field)


def mounts_stacked_on(mountpoint, mountinfo_path="/proc/self/mountinfo"):
    """Return the mounts attached on top of the topmost mount at *mountpoint*.

    These are what keep umount(8) from detaching that layer ("target is
    busy" even with no process using it). Mounts made BEFORE a cover was
    mounted attach to the layer underneath and do not hold the cover.
    Returns a list of ``StackedMount`` (empty when nothing is stacked), or
    None when the mount table cannot be read.
    """
    try:
        with open(mountinfo_path, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None
    target = os.path.normpath(mountpoint)
    entries = []
    for line in lines:
        fields = line.split()
        if len(fields) < 7 or "-" not in fields[6:]:
            continue
        sep = fields.index("-", 6)
        if len(fields) < sep + 3:
            continue
        entries.append(
            (
                fields[0],
                fields[1],
                _mountinfo_unescape(fields[4]),
                fields[sep + 1],
                _mountinfo_unescape(fields[sep + 2]),
            )
        )
    top_id = None
    for mount_id, _parent, path, _fstype, _source in entries:
        if path == target:
            top_id = mount_id  # later rows stack on earlier ones
    if top_id is None:
        return []
    return [
        StackedMount(mountpoint=path, fstype=fstype, source=source)
        for mount_id, parent, path, fstype, source in entries
        if parent == top_id and mount_id != top_id
    ]


def mount_order_property_fixes(rows):
    """Return canmount fixes that make correct mount order survive reboots.

    For every finding in *rows* (as returned by
    ``find_mount_order_problems``), any ancestor dataset with
    ``canmount=noauto`` is returned as a fix setting ``canmount=on``. The
    boot-time ``zfs mount -a`` mounts in parent-first order only when
    parents auto-mount, so a noauto ancestor with auto-mounting children is
    what allows shadowing to recur at every boot. An ancestor of a finding
    by definition has a mounted (hence mountable) descendant, so the noauto
    value is erroneous for it. An unmounted parent is itself among the
    datasets the repair mounts, so its own noauto is a fix too. Leaf
    datasets with noauto are never returned — they cannot be ancestors and
    mounting them on demand is a legitimate choice that does not endanger
    ordering.

    Returns a list of dicts: ``dataset``, ``property`` ("canmount"),
    ``value`` ("on"), ``was`` (the previous value). Duplicates across rows
    are collapsed.
    """
    if not rows:
        return []
    all_rows = _list_fs_mount_state()
    if all_rows is None:
        return []
    fixes = []
    seen = set()
    for row in rows:
        mountpoint = row["mountpoint"].rstrip("/") or "/"
        names = [name for name, mp, _mounted in all_rows if lies_beneath(mountpoint, mp)]
        if row.get("kind") == "unmounted_parent":
            names.append(row["name"])
        for name in names:
            if name in seen:
                continue
            value = _zfs_get_property(name, "canmount")
            if value != "noauto":
                continue
            seen.add(name)
            fixes.append(
                {
                    "dataset": name,
                    "property": "canmount",
                    "value": "on",
                    "was": value,
                }
            )
    return fixes


def _zfs_get_property(dataset, prop):
    """Return the raw value of a dataset property, or "" on failure."""
    try:
        result = subprocess.run(
            ["zfs", "get", "-H", "-o", "value", prop, dataset],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
    except OSError:
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


# Regex: ^[\s]*errors:\s*(.+?)\s*$
# Purpose: Extract the summary text from the "errors:" line in zpool status.
# Group 1: Error summary text, e.g. "No known data errors".
_ERRORS_LINE_RE = re.compile(r"^[\s]*errors:\s*(.+?)\s*$", re.MULTILINE)

# Regex: ^\s*(\S+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$
# Purpose: Parse a vdev/device line from the zpool status config table.
# Groups: 1 name, 2 state, 3 read errors, 4 write errors, 5 checksum errors.
_VDEV_ERRORS_RE = re.compile(
    r"^\s*(\S+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$",
    re.MULTILINE,
)


@dataclass
class PoolRow:
    """One line from `zpool list -H -o name,health,size,alloc,free,cap,ckpoint,guid`."""

    name: str
    health: str
    size: str
    alloc: str
    free: str
    cap: str
    ckpoint: str
    guid: str


@dataclass
class DatasetRow:
    """One line from `zfs list -H -o name,creation,type,used,avail,refer,origin,clones,mounted`."""

    name: str
    creation: str
    ds_type: str
    used: str
    avail: str
    refer: str
    origin: str
    clones: str
    mounted: str = "-"


@dataclass
class SnapshotRow:
    """One line from
    `zfs list -t snapshot -H -o name,creation,type,used,avail,refer,origin,clones`.
    """

    name: str
    creation: str
    ds_type: str
    used: str
    avail: str
    refer: str
    origin: str
    clones: str


@dataclass
class HoldRow:
    """One line from `zfs holds -H <snapshot>`."""

    snapshot: str
    tag: str
    date: str


@dataclass
class DatasetBlockRow:
    """One line from
    `zfs get -H -r -o name,property,value,source -t filesystem,volume
    recordsize,volblocksize,volsize <pool>`.
    """

    name: str
    prop: str  # "recordsize" | "volblocksize" | "volsize"
    value: str
    source: str


@dataclass
class LoopPartition:
    """One mountable entry on a loop device backing a zvol.

    When the loop device has a partition table, one entry per partition; when
    it does not, a single entry for the loop device itself. `has_filesystem`
    is False for partitions with no detectable filesystem (or a bare loop
    device with no filesystem).
    """

    device: str
    fstype: str
    mountpoint: str
    has_filesystem: bool


def zvol_device_path(dataset: str) -> str:
    """Return the /dev/zvol block-device path for a ZFS volume dataset."""
    return f"/dev/zvol/{dataset}"


# journalctl's kernel-journal read. The short form is the only one journalctl
# knows for it (its long form is --dmesg); an unknown option fails every read
# with rc 1. TestKernelJournalOptions runs the installed journalctl with it.
_KERNEL_JOURNAL_OPTIONS = ("-k", "--boot=0", "--no-pager", "--quiet", "--output=json")


@dataclass
class AshiftInfo:
    """Configured and effective pool ashift values."""

    configured: str | None
    effective: int | None


@dataclass
class TopologyNode:
    """One node in a `zpool status -P` vdev topology tree."""

    name: str
    vdev_type: str
    state: str
    read: int
    write: int
    cksum: int
    ashift: int | None
    children: list["TopologyNode"]


# Regex: ^(\s*)(\S+)(?:\s+(\S+)(?:\s+(\d+)\s+(\d+)\s+(\d+))?)?\s*$
# Purpose: Parse a vdev/device row from `zpool status -P` config output.
# Group 1: leading whitespace (indentation).
# Group 2: name (vdev label or full device path).
# Groups 3-6: optional state plus read/write/checksum error counters; the
#   counters are themselves optional because spare rows print a bare state
#   with no counters at all (`/dev/sdX  AVAIL`), and such rows must parse
#   (zero counters) rather than be silently dropped from the tree.
_TOPOLOGY_LINE_RE = re.compile(
    r"^(\s*)(\S+)(?:\s+(\S+)(?:\s+(\d+)\s+(\d+)\s+(\d+))?)?\s*$",
    re.MULTILINE,
)

# Regex: ^\s*ashift:\s*(\d+)\s*$
# Purpose: Extract the effective ashift value from `zdb -C` output.
# Group 1: the ashift value as a decimal integer.
_ASHIFT_RE = re.compile(r"^\s*ashift:\s*(\d+)\s*$", re.MULTILINE)

_BY_ID_PREFIX = "/dev/disk/by-id/"

# Infrastructure vdev kinds accepted by build_add_vdev_command's `kind`.
_INFRA_VDEV_KINDS = ("special", "log", "cache")

# Vdev group-name prefixes build_attach_command accepts as an attach target
# (per zpool-attach(8): mirror or raidz group names such as "raidz2-0").
_ATTACHABLE_VDEV_PREFIXES = ("mirror", "raidz1", "raidz2", "raidz3")

# Subcommands executed by ZfsRepository.run_pool_command; `zpool create`
# remains exclusive to create_pool.
_POOL_GROWTH_SUBCOMMANDS = ("add", "attach", "replace", "detach")

# First tokens of vdev group header lines in a `zpool import` config section.
# Leaf device lines are everything else (paths or short kernel names).
_IMPORT_VDEV_KEYWORDS = (
    "mirror",
    "raidz",
    "draid",
    "spare",
    "spares",
    "log",
    "logs",
    "cache",
    "special",
    "replacing",
)


def _parse_importable_pools_config(raw: str) -> dict[str, list[str]]:
    """Parse `zpool import` output into {pool_name: [leaf device paths]}.

    Pools whose config names any zvol-backed device (first token starting
    with 'zd') are excluded entirely. The pool root line (first config line,
    whose name equals the pool name) and vdev group headers (mirror-N,
    raidzN-M, spare/log/cache/special section headings) are not leaves; every
    other config line's first token is a leaf device path. Pools with no
    config section appear with an empty path list.
    """
    pools: dict[str, list[str]] = {}
    current_name: str | None = None
    in_config = False
    root_seen = False
    is_zvol_backed = False
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("pool:"):
            if current_name is not None and not is_zvol_backed:
                pools.setdefault(current_name, [])
            current_name = stripped.split(":", 1)[1].strip()
            in_config = False
            root_seen = False
            is_zvol_backed = False
        elif stripped == "config:":
            in_config = True
        elif in_config and stripped:
            token = stripped.split()[0]
            if token.startswith("zd"):
                is_zvol_backed = True
            elif not root_seen:
                # First config line is the pool root itself.
                root_seen = True
            elif token != current_name and not token.startswith(_IMPORT_VDEV_KEYWORDS):
                pools.setdefault(current_name, []).append(token)
    if current_name is not None and not is_zvol_backed:
        pools.setdefault(current_name, [])
    return pools


def _parse_lsblk_partitions(raw: str, loop_dev: str) -> list[LoopPartition]:
    """Parse `lsblk --json` output for *loop_dev* into LoopPartition entries.

    If the device has child partitions (type "part"), one entry per child is
    returned; otherwise a single entry describes the loop device itself.
    """
    data = json.loads(raw)
    devices = data.get("blockdevices", [])
    base_name = os.path.basename(loop_dev)
    row = next((blk for blk in devices if blk.get("name") == base_name), None)
    if row is None and devices:
        row = devices[0]
    if row is None:
        return []
    children = row.get("children") or []
    entries = children if children else [row]
    partitions = []
    for entry in entries:
        fstype = entry.get("fstype") or ""
        partitions.append(
            LoopPartition(
                device=f"/dev/{entry.get('name', '')}",
                fstype=fstype,
                mountpoint=entry.get("mountpoint") or "",
                has_filesystem=bool(fstype),
            )
        )
    return partitions


def _parse_loop_attach_output(raw: str) -> str:
    """Return the /dev/loopN path from `losetup --show` output."""
    return raw.strip().splitlines()[0].strip() if raw.strip() else ""


def _parse_loop_find_output(raw: str) -> str | None:
    """Return the /dev/loopN path from `losetup -j` output, or None."""
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("/dev/"):
            return line.split(":", 1)[0].strip()
    return None


def block_device_id(path: str) -> int | None:
    """Return a block device's id (what `os.stat` reports as `st_rdev`), or None.

    None for anything missing or not a block device, so a loop device backed
    by a plain file never matches a volume.
    """
    try:
        status = os.stat(path)
    except OSError:
        return None
    return status.st_rdev if stat.S_ISBLK(status.st_mode) else None


def _validate_by_id_path(path: str) -> None:
    """Raise ValueError unless *path* is an absolute /dev/disk/by-id path."""
    if not path.startswith(_BY_ID_PREFIX) or ".." in path or any(c.isspace() for c in path):
        raise ValueError(f"path must be an absolute /dev/disk/by-id path: {path!r}")


def _is_vdev_group_name(name: str) -> bool:
    """Return True for a `zpool status` vdev group name (mirror-0, raidz2-0, …).

    Validated without a regex: the part before the last '-' must be an
    attachable vdev keyword and the part after it a numeric index, so
    "stripe-0", "raidz2", "mirror-x", and "replacing-0" are all rejected.
    """
    prefix, sep, index = name.rpartition("-")
    return bool(sep) and prefix in _ATTACHABLE_VDEV_PREFIXES and index.isdigit()


def build_create_pool_command(
    pool_name: str,
    topology: str,
    by_id_paths: list[str],
    ashift: int | None = None,
    options: list[tuple[str, str]] | None = None,
    pool_options: list[tuple[str, str]] | None = None,
) -> list[str]:
    """Build the exact `zpool create` argv for a new pool.

    Pure function: no subprocess. Argument order:
    ``zpool create [-o ashift=N] [-o prop=value ...] [-O prop=value ...]
    <pool> <mirror|raidzN> <paths…>`` (stripe emits no topology keyword).
    *pool_options* are pool-scope properties (``-o``, validated against the
    curated set in ``pool_profiles``); *options* are dataset-scope properties
    for the pool root (``-O``). The special topology
    "raid10" requires an even count of at least 4 disks and emits striped
    mirrors: ``<pool> mirror d1 d2 mirror d3 d4 …``. All paths must live under
    /dev/disk/by-id/ (mandatory for stable naming, and the command destroys
    data on the named devices). Raises ValueError on unknown topology,
    membership below the topology minimum (or an odd/below-minimum raid10
    count), non-by-id paths, or invalid
    ashift/options; full pool-name rules live in
    ``pool_create.validate_pool_name``.
    """
    if topology == "raid10":
        problems = validate_raid10_count(len(by_id_paths))
        if problems:
            raise ValueError("; ".join(problems))
    else:
        spec = TOPOLOGIES.get(topology)
        if spec is None:
            raise ValueError(f"unknown topology: {topology!r}")
        if len(by_id_paths) < spec.min_disks:
            raise ValueError(f"{topology} requires at least {spec.min_disks} disks")
    if not pool_name:
        raise ValueError("pool name must not be empty")
    for path in by_id_paths:
        _validate_by_id_path(path)
    if ashift is not None and not 9 <= ashift <= 16:
        raise ValueError(
            f"pool blocksize must be between 512 bytes (ashift 9) and "
            f"65536 bytes (ashift 16), got {ashift}"
        )
    for prop, value in pool_options or []:
        if prop not in POOL_PROPERTIES:
            raise ValueError(f"unknown pool property: {prop!r}")
        if value not in POOL_PROPERTY_VALUES[prop]:
            raise ValueError(
                f"pool property {prop!r} must be one of "
                f"{'/'.join(POOL_PROPERTY_VALUES[prop])}, got {value!r}"
            )

    cmd = ["zpool", "create"]
    if ashift is not None:
        cmd += ["-o", f"ashift={ashift}"]
    for prop, value in pool_options or []:
        cmd += ["-o", f"{prop}={value}"]
    for prop, value in options or []:
        if not prop or "=" in prop or any(c.isspace() for c in prop):
            raise ValueError(f"invalid property name: {prop!r}")
        cmd += ["-O", f"{prop}={value}"]
    cmd.append(pool_name)
    if topology == "raid10":
        # ZFS has no raid10 keyword: striped mirrors are emitted as
        # consecutive "mirror d1 d2 mirror d3 d4 …" vdev groups.
        paths = list(by_id_paths)
        for i in range(0, len(paths), 2):
            cmd.append("mirror")
            cmd += paths[i : i + 2]
    else:
        if topology != "stripe":
            cmd.append(topology)
        cmd += list(by_id_paths)
    return cmd


def build_add_vdev_command(
    pool_name: str,
    topology: str,
    by_id_paths: list[str],
    kind: str | None = None,
) -> list[str]:
    """Build the exact `zpool add` argv for a new vdev on an existing pool.

    Pure function: no subprocess. Without *kind* this builds a data vdev:
    ``zpool add <pool> <mirror|raidzN> <paths…>`` (stripe emits no keyword),
    reusing ``pool_create.TOPOLOGIES`` for the minimum member counts. With
    *kind* one of "special", "log", or "cache" it builds an infrastructure
    vdev: ``zpool add <pool> <kind> [mirror] <paths…>`` accepting only the
    "stripe" (single device, no keyword) and "mirror" topologies —
    zpoolconcepts(7) states cache vdevs cannot be mirrored, so "cache" with
    "mirror" is rejected here. All paths must live under /dev/disk/by-id/.
    Raises ValueError on unknown topology/kind, membership below the
    minimum, or non-by-id paths. Policy-level rules (e.g. a special vdev
    should be mirrored) live in ``pool_growth.validate_infra_vdev``.
    """
    if not pool_name:
        raise ValueError("pool name must not be empty")
    spec = TOPOLOGIES.get(topology)
    if spec is None:
        raise ValueError(f"unknown topology: {topology!r}")
    for path in by_id_paths:
        _validate_by_id_path(path)
    if len(by_id_paths) < spec.min_disks:
        raise ValueError(f"{topology} requires at least {spec.min_disks} disks")

    cmd = ["zpool", "add", pool_name]
    if kind is not None:
        if kind not in _INFRA_VDEV_KINDS:
            raise ValueError(f"unknown infrastructure vdev kind: {kind!r}")
        if topology not in ("stripe", "mirror"):
            raise ValueError(
                f"infrastructure vdev kind {kind!r} only supports "
                f"stripe or mirror, not {topology!r}"
            )
        if kind == "cache" and topology == "mirror":
            raise ValueError("cache vdevs cannot be mirrored")
        cmd.append(kind)
        if topology == "mirror":
            cmd.append("mirror")
    elif topology != "stripe":
        cmd.append(topology)
    cmd += list(by_id_paths)
    return cmd


def build_attach_command(pool_name: str, target: str, new_path: str) -> list[str]:
    """Build the exact `zpool attach` argv.

    Pure function: no subprocess. *target* is either the by-id path of an
    existing leaf member (converting a stripe/plain vdev into a mirror) or a
    vdev group name from ``zpool status`` such as "raidz2-0" (RAIDZ
    expansion, per zpool-attach(8)). *new_path* must be a disk under
    /dev/disk/by-id/. Raises ValueError on invalid input; capability gating
    for RAIDZ expansion (``zfs_capabilities.supports("raidz_expansion")``)
    is the caller's responsibility.
    """
    if not pool_name:
        raise ValueError("pool name must not be empty")
    if not target.startswith(_BY_ID_PREFIX) and not _is_vdev_group_name(target):
        raise ValueError(
            f"target must be a /dev/disk/by-id path or a vdev name (mirror-N, raidzN-N): {target!r}"
        )
    _validate_by_id_path(new_path)
    return ["zpool", "attach", pool_name, target, new_path]


def build_replace_command(pool_name: str, source_path: str, new_path: str) -> list[str]:
    """Build the exact `zpool replace` argv.

    Pure function: no subprocess. Both devices must be absolute
    /dev/disk/by-id paths. zpool itself requires the replacement to be at
    least as large as the source; ``pool_growth.validate_replace_pair``
    flags a smaller replacement in advance.
    """
    if not pool_name:
        raise ValueError("pool name must not be empty")
    _validate_by_id_path(source_path)
    _validate_by_id_path(new_path)
    return ["zpool", "replace", pool_name, source_path, new_path]


def build_detach_command(pool_name: str, member_path: str) -> list[str]:
    """Build the exact `zpool detach` argv.

    Pure function: no subprocess. *member_path* must be an absolute
    /dev/disk/by-id path. Per zpool-detach(8), detach applies to mirror
    members (and spare/replacing leaves) only; that policy is enforced by
    ``pool_growth.assess_detach`` before this builder is called.
    """
    if not pool_name:
        raise ValueError("pool name must not be empty")
    _validate_by_id_path(member_path)
    return ["zpool", "detach", pool_name, member_path]


def build_recursive_snapshot_command(target: str, snap_name: str) -> list[str]:
    """Build the exact `zfs snapshot -r` argv for a migration snapshot.

    Pure function: no subprocess. *target* is a pool name or dataset whose
    whole subtree is snapshotted (pool root or one top-level dataset).
    *snap_name* is the part after ``@`` (no ``@``, no ``/``); it must not be
    empty. Migration snapshots use a bucket-less name (label ``migrate``) so
    retention policies, which prune only their own label's d/w/m/s buckets,
    never touch them.
    """
    if not target:
        raise ValueError("snapshot target must not be empty")
    if not snap_name or "@" in snap_name or "/" in snap_name:
        raise ValueError(f"invalid snapshot name: {snap_name!r}")
    return ["zfs", "snapshot", "-r", f"{target}@{snap_name}"]


_RATE_MULTIPLIERS = ("", "k", "m", "g", "t", "p", "e")


def valid_rate_limit(text: str) -> bool:
    """Return True when *text* is a valid transfer-rate value.

    Grammar identical to lib/pace_stream.py (and archive_valid_rate in
    lib/archive-engine.sh): digits plus an optional case-insensitive
    multiplier suffix — k/m/g/t/p/e with an optional ``i`` and an optional
    ``b`` (1024-based, e.g. ``100M`` = 100 MiB/s, ``500KiB`` = 500 KiB/s,
    ``4096`` = 4096 bytes/s), and the value must be greater than zero —
    the pacer divides by the rate, so zero cannot be paced. Implemented
    with string operations rather than a regular expression, mirroring
    archive_valid_rate, so the accepted set cannot drift from the grammar
    the pacer documents.
    """
    if not text:
        return True
    lowered = text.lower()
    i = 0
    while i < len(lowered) and lowered[i].isdigit():
        i += 1
    digits, suffix = lowered[:i], lowered[i:]
    if not digits:
        return False
    if int(digits) == 0:
        return False
    if suffix.endswith("ib"):
        suffix = suffix[:-2]
    elif suffix.endswith(("i", "b")):
        suffix = suffix[:-1]
    return suffix in _RATE_MULTIPLIERS


def parse_rate_limit(text: str) -> int | None:
    """Parse a pacer-grammar rate string into bytes/second.

    None for an empty string (unlimited) or a value outside the grammar.
    Parsing goes through the resolver module's ``pace_stream`` — the one
    parser the pipelines use — so a numeric view of a saved rate (the
    Performance tab's % of cap) can never drift from what the pacer
    enforces; ``valid_rate_limit`` stays the boolean validator.
    """
    if not text:
        return None
    try:
        return _enclosure_rate_module().pace_stream.parse_rate(text)
    except ValueError:
        return None


# Regex: ^(\d+(?:\.\d+)?)\s*([BKMGTP])?B?$
# Purpose: parse a zfs human-size field as printed by `zfs list` (e.g.
# "0B", "72K", "1.50M") into bytes. Group 1 is the magnitude; group 2 is
# the optional power-of-1024 suffix letter. A bare number or a "B" suffix
# both mean plain bytes; anything else (e.g. "-" for "no such snapshot")
# does not match and parses to None.
_ZFS_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([BKMGTP])?B?$")

_ZFS_SIZE_MULTIPLIERS = {
    None: 1,
    "B": 1,
    "K": 1024,
    "M": 1024**2,
    "G": 1024**3,
    "T": 1024**4,
    "P": 1024**5,
}


def parse_zfs_bytes(text: str) -> int | None:
    """Parse a zfs human-size field ("0B", "72K", "1.50M") to bytes, else None."""
    match = _ZFS_SIZE_RE.match(text.strip())
    if match is None:
        return None
    return int(float(match.group(1)) * _ZFS_SIZE_MULTIPLIERS[match.group(2)])


_ENCLOSURE_RATE_CACHE = {}


def _enclosure_rate_module():
    """Import lib/enclosure_rate.py — the shared per-enclosure rate resolver.

    The resolver lives beside the pacer in lib/ so bash pipelines (the
    enclosure_rate.py CLI) and the GUI resolve rates through one
    implementation; lib/ is not a package, so it is loaded from its resolved
    path and cached. The module bootstraps its own imports (pace_stream and
    the python/ layer) from the tree it lives in.
    """
    if "module" not in _ENCLOSURE_RATE_CACHE:
        import importlib.util

        path = path_utils.find_script(
            "enclosure_rate.py",
            script_dir=os.path.dirname(os.path.realpath(__file__)),
        )
        if path is None:
            raise RuntimeError("enclosure_rate.py could not be located beside python/")
        spec = importlib.util.spec_from_file_location("enclosure_rate", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _ENCLOSURE_RATE_CACHE["module"] = module
    return _ENCLOSURE_RATE_CACHE["module"]


def build_migration_send_receive_command(
    source_fs: str,
    dest_fs: str,
    snap_name: str,
    rate_limit: str = "",
    from_snap: str = "",
) -> list[str]:
    """Build the argv for one migration copy step.

    Pure function: no subprocess. Returns a ``bash -c`` argv that sources
    ``zfs-migrate-send`` (the shared transfer library wrapper) and runs
    ``zfs_migrate_send`` with ``sourcefs``/``destfs``/``snapname`` (and
    ``fromsnap`` when given) assigned, so the transfer is resumable (an
    interrupted copy leaves a receive resume token on the destination;
    re-running resumes from it) and carries ``pv`` in the pipeline for live
    progress, optionally rate-limited via *rate_limit* (a rate value such
    as ``100m``; empty = unlimited, enforced by lib/pace_stream.py). Without *from_snap* the wrapper
    sends ``zfs send -Rw <source>@<snap>`` and receives with
    ``zfs receive -u -F -s -v <dest>``: ``-R`` makes a replication stream
    (descendants, snapshots, properties); ``-w`` sends raw so encrypted
    datasets survive; ``-u`` keeps received datasets unmounted so their
    (preserved) mountpoints do not collide with the still-mounted source;
    ``-F`` lets a re-run roll the destination back to the stream; ``-s``
    keeps the receive resumable; ``-v`` logs each dataset as it is received
    so progress through the tree is visible in the session log. With
    *from_snap* (a bare snapshot name, validated like *snap_name*) the
    wrapper sends ``zfs send -Rw -I <source>@<from> <source>@<snap>`` instead:
    the short cutover catch-up incremental that carries every write made
    since the migration snapshot, intermediary snapshots included (``-I``).
    Raises ValueError on empty/invalid names or an invalid *rate_limit*;
    callers enforce policy (locks, capacity, cutover ordering).
    """
    if not source_fs:
        raise ValueError("source dataset must not be empty")
    if not dest_fs:
        raise ValueError("destination dataset must not be empty")
    if not snap_name or "@" in snap_name or "/" in snap_name:
        raise ValueError(f"invalid snapshot name: {snap_name!r}")
    if from_snap and ("@" in from_snap or "/" in from_snap):
        raise ValueError(f"invalid from snapshot name: {from_snap!r}")
    if rate_limit and not valid_rate_limit(rate_limit):
        raise ValueError(f"invalid rate limit: {rate_limit!r}")
    script = path_utils.resolve_local_bin(
        "zfs-migrate-send", script_dir=os.path.dirname(os.path.realpath(__file__))
    )
    if not script:
        raise ValueError("zfs-migrate-send script could not be located")
    # zfs-migrate-send bootstraps bashinit itself (and transfer-lib.sh, which
    # it sources, loads ~/bashinit), so no pre-source is needed here.
    parts = [
        f"source {shlex.quote(script)}",
        f"sourcefs={shlex.quote(source_fs)}",
        f"destfs={shlex.quote(dest_fs)}",
        f"snapname={shlex.quote(snap_name)}",
    ]
    if from_snap:
        parts.append(f"fromsnap={shlex.quote(from_snap)}")
    if rate_limit:
        parts.append(f"transfer_rate_limit={shlex.quote(rate_limit)}")
    parts.append("zfs_migrate_send")
    return ["bash", "-c", "; ".join(parts)]


# The protocol of bin/zfs-migrate-dataset: its ``migrate_action`` and
# ``old_policy`` values, defined beside the argv builder that validates them.
# python/dataset_migrate.py imports them from here — it already imports this
# module (through alignment_stats), so this module cannot import it back.
DATASET_MIGRATE_ACTIONS = ("build", "swap", "rebuild", "discard", "rollback")
DATASET_MIGRATE_OLD_POLICIES = ("discard", "keep")


def _require_dataset_engine_name(value: str, label: str) -> None:
    if not value or any(character.isspace() for character in value) or "@" in value:
        raise ValueError(f"invalid {label}: {value!r}")


def build_dataset_migrate_command(
    action: str,
    sourcefs: str,
    destfs: str,
    snap_name: str,
    keptfs: str = "",
    blocksize: str = "",
    old_policy: str = "discard",
    holding_pool: str = "",
    property_sets: Iterable[tuple[str, str]] = (),
    rate_limit: str = "",
    discard_kept: bool = False,
) -> list[str]:
    """Build the argv for one dataset-migration engine step.

    Pure function: no subprocess. Returns a ``bash -c`` argv that sources
    ``zfs-migrate-dataset`` (the Migrate dialog's dataset-scope engine) and
    runs ``zfs_migrate_dataset`` with the engine's variables assigned:
    *sourcefs* is the dataset to migrate, *destfs* the replacement or
    staging copy, *keptfs* where the pre-migrate copy ends under
    ``old_policy="keep"``, *snap_name* the bare migration snapshot name,
    *blocksize* the target volblocksize/recordsize a build writes,
    *property_sets* the ``zfs set`` pairs applied to the copy before its
    data is written, *holding_pool* the holding pool of the holding route
    (empty = in place), and *rate_limit* an optional pace value such as
    ``100m``. *action* is one of ``DATASET_MIGRATE_ACTIONS``; ``swap`` and
    ``rebuild`` are the in-place and holding-pool ways of putting the
    verified copy under the original name, ``discard`` removes the copy
    (with the kept copy too when *discard_kept*), and ``rollback`` puts a
    kept pre-migrate copy back. Raises ValueError on invalid inputs;
    callers enforce policy (locks, capacity, ordering).
    """
    if action not in DATASET_MIGRATE_ACTIONS:
        raise ValueError(f"unknown dataset migration action: {action!r}")
    _require_dataset_engine_name(sourcefs, "sourcefs")
    _require_dataset_engine_name(destfs, "destfs")
    if not snap_name or "@" in snap_name or "/" in snap_name:
        raise ValueError(f"invalid snapshot name: {snap_name!r}")
    if old_policy not in DATASET_MIGRATE_OLD_POLICIES:
        raise ValueError(f"invalid old_policy: {old_policy!r}")
    if action == "build" and not blocksize:
        raise ValueError("blocksize is required for a build")
    if rate_limit and not valid_rate_limit(rate_limit):
        raise ValueError(f"invalid rate limit: {rate_limit!r}")
    for prop, value in property_sets:
        if not prop or not value or any(part.isspace() for part in f"{prop}={value}"):
            raise ValueError(f"invalid property setting: {prop}={value!r}")

    script = path_utils.resolve_local_bin(
        "zfs-migrate-dataset", script_dir=os.path.dirname(os.path.realpath(__file__))
    )
    if not script:
        raise ValueError("zfs-migrate-dataset script could not be located")
    # The engine bootstraps bashinit itself, so no pre-source is needed here.
    parts = [f"source {shlex.quote(script)}"]
    for var, value in (
        ("sourcefs", sourcefs),
        ("destfs", destfs),
        ("snapname", snap_name),
        ("migrate_action", action),
        ("old_policy", old_policy),
        ("discard_kept", "Y" if discard_kept else "N"),
    ):
        parts.append(f"{var}={shlex.quote(value)}")
    for var, value in (
        ("keptfs", keptfs),
        ("blocksize", blocksize),
        ("holding_pool", holding_pool),
        ("transfer_rate_limit", rate_limit),
    ):
        if value:
            parts.append(f"{var}={shlex.quote(value)}")
    if property_sets:
        words = " ".join(f"{prop}={value}" for prop, value in property_sets)
        parts.append(f"profile_props={shlex.quote(words)}")
    parts.append("zfs_migrate_dataset")
    return ["bash", "-c", "; ".join(parts)]


def build_pool_export_command(pool_name: str) -> list[str]:
    """Build the exact `zpool export` argv.

    Pure function: no subprocess. Export refuses while datasets are busy
    (mounted shares, running VMs on zvols); that is the cutover gate.
    """
    if not pool_name:
        raise ValueError("pool name must not be empty")
    return ["zpool", "export", pool_name]


def build_pool_import_rename_command(temp_name: str, new_name: str) -> list[str]:
    """Build the exact `zpool import` argv that renames a pool at import.

    Pure function: no subprocess. Importing the migrated pool under the
    source pool's old name restores every dataset path (`pool/dataset`), so
    consumers that reference datasets by name survive the migration.
    Raises ValueError on empty names or when both names are identical.
    Full pool-name validation lives in ``pool_create.validate_pool_name``.
    """
    if not temp_name:
        raise ValueError("current pool name must not be empty")
    if not new_name:
        raise ValueError("new pool name must not be empty")
    if temp_name == new_name:
        raise ValueError("new pool name must differ from the current name")
    return ["zpool", "import", temp_name, new_name]


def build_pool_set_command(pool_name: str, prop: str, value: str) -> list[str]:
    """Build the exact `zpool set` argv for one pool property.

    Pure function: no subprocess. Used by Migrate Pool to reapply the source
    pool's non-default pool properties (captured with their SOURCE column and
    filtered by ``pool_profiles.replayable_pool_properties``) once the
    migrated pool has been imported under the source pool's name — properties
    outside the curated profile set cannot travel through the profile's
    ``zpool create -o`` options. Raises ValueError on an empty pool, an
    invalid *prop* (empty, containing ``=`` or whitespace), or an empty
    *value*.
    """
    if not pool_name:
        raise ValueError("pool name must not be empty")
    if not prop or "=" in prop or any(c.isspace() for c in prop):
        raise ValueError(f"invalid property name: {prop!r}")
    if not value:
        raise ValueError("property value must not be empty")
    return ["zpool", "set", f"{prop}={value}", pool_name]


def build_pool_destroy_command(pool_name: str) -> list[str]:
    """Build the exact `zpool destroy` argv.

    Pure function: no subprocess. Destroys a pool and all its data — the
    migration wizard gates this behind typed confirmation (holding-pool
    mode only, after the copy to the holding pool has been verified).
    """
    if not pool_name:
        raise ValueError("pool name must not be empty")
    return ["zpool", "destroy", pool_name]


def build_destroy_dataset_command(dataset: str, recursive: bool = True) -> list[str]:
    """Build the exact `zfs destroy` argv for one dataset tree.

    Pure function: no subprocess. With *recursive* True (the default) the
    command is `zfs destroy -r <dataset>`, removing the dataset and its
    descendants — used to drop migration copies from a holding pool.
    """
    if not dataset:
        raise ValueError("dataset must not be empty")
    cmd = ["zfs", "destroy"]
    if recursive:
        cmd.append("-r")
    cmd.append(dataset)
    return cmd


def _build_holds_command(script_args: list[str]) -> list[str]:
    """Compose a ``bash -c`` argv that sources zfsreapplyholds and runs one
    of its library functions with locking skipped.

    Pure function: no subprocess. The migration executor holds a pool write
    lock for the whole run, so the holds helpers must not take their own
    zfs locks (a headless subprocess would abort on the conflict).
    """
    script = path_utils.resolve_local_bin(
        "zfsreapplyholds", script_dir=os.path.dirname(os.path.realpath(__file__))
    )
    if not script:
        raise ValueError("zfsreapplyholds script could not be located")
    return ["bash", "-c", "; ".join([f"source {shlex.quote(script)}"] + script_args)]


def build_capture_holds_command(dataset: str, output_file: str) -> list[str]:
    """Build the argv that captures all snapshot holds under *dataset*.

    Pure function: no subprocess. Sources ``zfsreapplyholds`` and runs
    ``reapplyholds_capture <dataset> <output-file> Y`` (no_lock: the caller
    must already hold the dataset locks). Each output line is
    ``<snapshot><tab><hold-tag>``. Raises ValueError on empty names.
    """
    if not dataset:
        raise ValueError("dataset must not be empty")
    if not output_file:
        raise ValueError("output file must not be empty")
    return _build_holds_command(
        [f"reapplyholds_capture {shlex.quote(dataset)} {shlex.quote(output_file)} Y"]
    )


def build_release_holds_command(dataset: str) -> list[str]:
    """Build the argv that releases all snapshot holds under *dataset*.

    Pure function: no subprocess. Sources ``zfsreapplyholds`` and runs
    ``reapplyholds_release <dataset> N Y`` (dry-run off, no_lock: the caller
    must already hold the dataset locks). Used by Migrate Pool immediately
    before the source pool is destroyed — held snapshots cannot be
    destroyed, so ``zpool destroy`` would fail while any hold remains. The
    holds are expected to have been captured first so they can be reapplied
    onto the rebuilt pool. Raises ValueError on an empty name.
    """
    if not dataset:
        raise ValueError("dataset must not be empty")
    return _build_holds_command([f"reapplyholds_release {shlex.quote(dataset)} N Y"])


def build_apply_holds_command(dataset: str, input_file: str) -> list[str]:
    """Build the argv that reapplies captured holds (TSV) under *dataset*.

    Pure function: no subprocess. Sources ``zfsreapplyholds`` and runs
    ``reapplyholds_apply <dataset> <input-file> N Y`` (dry-run off, no_lock:
    the caller must already hold the dataset locks). Raises ValueError on
    empty names.
    """
    if not dataset:
        raise ValueError("dataset must not be empty")
    if not input_file:
        raise ValueError("input file must not be empty")
    return _build_holds_command(
        [f"reapplyholds_apply {shlex.quote(dataset)} {shlex.quote(input_file)} N Y"]
    )


class ZfsRepository:
    """Wrap zfs/zpool subprocess calls for testability and isolation."""

    def __init__(self, sudo: bool = False, enclosure_inventory: "EnclosureInventory | None" = None):
        self.sudo = sudo
        # Injectable so rate resolution (and its tests) can supply a fake
        # inventory; constructed lazily on first use otherwise.
        self.enclosure_inventory = enclosure_inventory

    def _zfs(self, *args: str) -> list[str]:
        return (["sudo", "zfs"] if self.sudo else ["zfs"]) + list(args)

    def _zpool(self, *args: str) -> list[str]:
        return (["sudo", "zpool"] if self.sudo else ["zpool"]) + list(args)

    def _run(self, cmd: list[str], check: bool = True, timeout: int | None = None):
        # errors="replace": zfs error text can carry raw bytes (rejected
        # names echo the offending byte), and one bad byte in tool output
        # must never crash the calling action with UnicodeDecodeError.
        return subprocess.run(
            cmd, capture_output=True, text=True, errors="replace", check=check, timeout=timeout
        )

    # ------------------------------------------------------------------
    # Pool reads
    # ------------------------------------------------------------------

    def list_pools(self) -> list[PoolRow]:
        """Return all pools with health, size, alloc, free, capacity, checkpoint, and GUID."""
        result = self._run(
            self._zpool("list", "-H", "-o", "name,health,size,alloc,free,cap,ckpoint,guid")
        )
        rows = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 8:
                continue
            rows.append(PoolRow(*parts[:8]))
        return rows

    def list_pools_full(self) -> list[dict]:
        """Return all pools with the extended 9-column field set."""
        result = self._run(
            self._zpool("list", "-H", "-o", "name,size,alloc,free,freeing,ckpoint,frag,cap,health")
        )
        rows = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 9:
                continue
            rows.append(
                {
                    "name": parts[0],
                    "size": parts[1],
                    "alloc": parts[2],
                    "free": parts[3],
                    "freeing": parts[4],
                    "ckpoint": parts[5],
                    "frag": parts[6],
                    "cap": parts[7],
                    "health": parts[8],
                }
            )
        return rows

    def pool_status(self, pool: str, timeout: int | None = None) -> str:
        """Return raw `zpool status` text (empty on failure)."""
        result = self._run(self._zpool("status", pool), check=False, timeout=timeout)
        return result.stdout

    def all_pool_status_text(self, timeout: int | None = 15) -> str:
        """Return raw `zpool status` text for all pools in one call (empty on failure)."""
        try:
            result = self._run(self._zpool("status"), check=False, timeout=timeout)
        except (subprocess.CalledProcessError, FileNotFoundError, OSError):
            return ""
        if result.returncode != 0:
            return ""
        return result.stdout

    def pool_get_all(self, pool: str, timeout: int | None = None) -> str:
        """Return raw `zpool get all` text for *pool* (empty on failure)."""
        result = self._run(self._zpool("get", "all", pool), check=False, timeout=timeout)
        return result.stdout

    def curated_pool_properties(self, pool: str, timeout: int | None = None) -> dict[str, str]:
        """Return the curated live-settable pool properties for *pool*.

        Runs ``zpool get -H -o property,value`` for exactly the properties a
        pool profile can carry (``pool_profiles.POOL_PROPERTIES``), so Create
        Pool and Migrate Pool can derive settings from an existing pool.
        Raises ``subprocess.CalledProcessError`` on command failure, matching
        ``get_properties``.
        """
        props = ",".join(POOL_PROPERTIES)
        result = self._run(
            self._zpool("get", "-H", "-o", "property,value", props, pool),
            timeout=timeout,
        )
        values: dict[str, str] = {}
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t", 1)
            if len(parts) == 2:
                values[parts[0]] = parts[1]
        return values

    def pool_properties_with_source(
        self, pool: str, timeout: int | None = None
    ) -> dict[str, tuple[str, str]]:
        """Return every pool property of *pool* as ``{property: (value, source)}``.

        Runs ``zpool get -H -o property,value,source all`` so callers can
        filter by provenance: Migrate Pool keeps only the locally-set
        (SOURCE=local) properties to reapply on the migrated pool with
        ``zpool set`` (see ``pool_profiles.replayable_pool_properties``).
        Raises ``subprocess.CalledProcessError`` on command failure, matching
        ``curated_pool_properties``.
        """
        result = self._run(
            self._zpool("get", "-H", "-o", "property,value,source", "all", pool),
            timeout=timeout,
        )
        props: dict[str, tuple[str, str]] = {}
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) == 3:
                props[parts[0]] = (parts[1], parts[2])
        return props

    def pool_status_errors(self, pool: str, timeout: int | None = None) -> dict:
        """Parse `zpool status` and return a structured error report.

        Returns a dict with keys:
            has_errors (bool): True if any data or vdev errors are present.
            errors_summary (str): Short human-readable summary.
            data_errors (List[str]): Lines/files listed under the errors block.
            vdev_errors (List[Dict[str, int]]): Vdevs with non-zero error
                counters. Each dict has keys: name, state, read, write, cksum.

        On failure or missing output, returns has_errors=False and empty
        collections.
        """
        raw = self.pool_status(pool, timeout=timeout)
        result: dict[str, object] = {
            "has_errors": False,
            "errors_summary": "",
            "data_errors": [],
            "vdev_errors": [],
        }
        if not raw:
            result["errors_summary"] = "status unavailable"
            return result

        # Extract the "errors:" summary line.
        m = _ERRORS_LINE_RE.search(raw)
        if m:
            summary = m.group(1).strip()
            result["errors_summary"] = summary
            if summary.lower() != "no known data errors":
                result["has_errors"] = True
                # Capture any subsequent lines/files listed under errors.
                data_errors: list[str] = []
                capture = False
                for line in raw.splitlines():
                    stripped = line.strip()
                    if stripped.lower().startswith("errors:"):
                        capture = True
                        continue
                    if capture:
                        if not stripped:
                            break
                        if stripped.lower() in (
                            "config:",
                            "pool:",
                            "state:",
                            "scan:",
                            "logs:",
                            "cache:",
                        ):
                            break
                        data_errors.append(stripped)
                result["data_errors"] = data_errors
        else:
            result["errors_summary"] = "status unavailable"

        # Look for vdevs with non-zero READ/WRITE/CKSUM counters.
        vdev_errors = []
        for vm in _VDEV_ERRORS_RE.finditer(raw):
            name, state, read_s, write_s, cksum_s = vm.groups()
            read = int(read_s)
            write = int(write_s)
            cksum = int(cksum_s)
            if read > 0 or write > 0 or cksum > 0:
                vdev_errors.append(
                    {
                        "name": name,
                        "state": state,
                        "read": read,
                        "write": write,
                        "cksum": cksum,
                    }
                )
        if vdev_errors:
            result["has_errors"] = True
            result["vdev_errors"] = vdev_errors
            # Upgrade the summary if it was the generic no-errors line.
            parts = []
            for vdev in vdev_errors:
                counters = []
                if vdev["read"] > 0:
                    counters.append(f"read={vdev['read']}")
                if vdev["write"] > 0:
                    counters.append(f"write={vdev['write']}")
                if vdev["cksum"] > 0:
                    counters.append(f"cksum={vdev['cksum']}")
                parts.append(f"{vdev['name']} ({', '.join(counters)})")
            result["errors_summary"] = "vdev errors: " + "; ".join(parts)

        return result

    # ------------------------------------------------------------------
    # Pool writes
    # ------------------------------------------------------------------

    def importable_pools_raw(self) -> str:
        """Return raw `zpool import` output."""
        result = self._run(self._zpool("import"), check=False)
        return result.stdout

    def list_importable_pool_names(self) -> set[str]:
        """Return names of pools that can be imported.

        Parses `zpool import` output and filters out pools whose vdevs are
        zvol-backed (device names starting with `zd`). These are normally
        VM-attached pools that should not be touched by this tool.
        """
        return set(_parse_importable_pools_config(self.importable_pools_raw()))

    def list_importable_pool_devices(self) -> dict[str, list[str]]:
        """Return importable pool names mapped to their leaf vdev device paths.

        Same parsing and zvol-backed filtering as `list_importable_pool_names`.
        Feeds `pool_create.disk_eligibility`'s importable_member_paths so
        member disks of not-yet-imported pools are ineligible for pool creation.
        """
        return _parse_importable_pools_config(self.importable_pools_raw())

    def import_pool(self, pool: str) -> bool:
        """Import one pool by name."""
        result = self._run(self._zpool("import", pool), check=False)
        return result.returncode == 0

    def export_pool(self, pool: str) -> bool:
        """Export one pool by name."""
        success, _stderr = self.export_pool_detailed(pool)
        return success

    def export_pool_detailed(self, pool: str) -> tuple[bool, str]:
        """Export one pool by name, returning success and stderr."""
        result = self._run(self._zpool("export", pool), check=False)
        return result.returncode == 0, result.stderr

    def unmount_filesystem(self, dataset: str) -> tuple[bool, str]:
        """Unmount one filesystem dataset, returning success and stderr.

        ``not currently mounted`` counts as success: the goal state already
        holds (e.g. a failed pool export already unmounted the dataset as
        part of its attempt).
        """
        result = self._run(self._zfs("unmount", dataset), check=False)
        if result.returncode != 0 and "not currently mounted" in result.stderr:
            return True, result.stderr
        return result.returncode == 0, result.stderr

    def create_pool_dry_run(self, cmd: list[str]) -> tuple[int, str]:
        """Run a `zpool create` argv as a dry run, injecting `-n` after `create`.

        Returns (returncode, output) where output is stdout when non-empty,
        else stderr, so failures surface zpool's error text.
        """
        if len(cmd) < 2 or cmd[0] != "zpool" or cmd[1] != "create":
            raise ValueError(f"not a zpool create command: {cmd!r}")
        result = self._run(self._zpool("create", "-n", *cmd[2:]), check=False)
        output = result.stdout if result.stdout.strip() else result.stderr
        return result.returncode, output

    def create_pool(self, cmd: list[str]) -> bool:
        """Execute a `zpool create` argv. Returns True on success."""
        if len(cmd) < 2 or cmd[0] != "zpool" or cmd[1] != "create":
            raise ValueError(f"not a zpool create command: {cmd!r}")
        log_msg(f"INFO: creating pool: {shlex.join(cmd)}")
        result = self._run(self._zpool(*cmd[1:]), check=False)
        if result.returncode != 0:
            log_msg(f"WARN: zpool create failed (rc={result.returncode}): {result.stderr.strip()}")
            return False
        return True

    def run_pool_command(self, cmd: list[str]) -> bool:
        """Execute a pre-built pool-growth argv. Returns True on success.

        Accepts only ``zpool add/attach/replace/detach`` argv produced by the
        build_* helpers; ``zpool create`` remains exclusive to
        ``create_pool``.
        """
        if len(cmd) < 2 or cmd[0] != "zpool" or cmd[1] not in _POOL_GROWTH_SUBCOMMANDS:
            raise ValueError(f"not a zpool add/attach/replace/detach command: {cmd!r}")
        log_msg(f"INFO: pool operation: {shlex.join(cmd)}")
        result = self._run(self._zpool(*cmd[1:]), check=False)
        if result.returncode != 0:
            log_msg(
                f"WARN: zpool {cmd[1]} failed (rc={result.returncode}): {result.stderr.strip()}"
            )
            return False
        return True

    def start_scrub(self, pool: str, timeout: int | None = None) -> bool:
        """Start a scrub on *pool*."""
        cmd = self._zpool("scrub", pool)
        log_msg(f"DEBUG: issuing zpool scrub command: {shlex.join(cmd)}")
        result = self._run(cmd, check=False, timeout=timeout)
        return result.returncode == 0

    def pause_scrub(self, pool: str, timeout: int | None = None) -> bool:
        """Pause a scrub on *pool*."""
        cmd = self._zpool("scrub", "-p", pool)
        log_msg(f"DEBUG: issuing zpool scrub command: {shlex.join(cmd)}")
        result = self._run(cmd, check=False, timeout=timeout)
        if result.returncode != 0:
            log_msg(f"DEBUG: zpool scrub -p {pool} failed: rc={result.returncode}")
            if result.stderr.strip():
                log_msg(f"DEBUG: stderr: {result.stderr.strip()}")
            if result.stdout.strip():
                log_msg(f"DEBUG: stdout: {result.stdout.strip()}")
        else:
            log_msg(f"VERB: zpool scrub -p {pool} completed")
            if result.stderr.strip():
                log_msg(f"VERB: stderr: {result.stderr.strip()}")
            if result.stdout.strip():
                log_msg(f"VERB: stdout: {result.stdout.strip()}")
        return result.returncode == 0

    def resume_scrub(self, pool: str, timeout: int | None = None) -> bool:
        """Resume a scrub on *pool*."""
        cmd = self._zpool("scrub", pool)
        log_msg(f"DEBUG: issuing zpool scrub command: {shlex.join(cmd)}")
        result = self._run(cmd, check=False, timeout=timeout)
        if result.returncode != 0:
            log_msg(f"DEBUG: zpool scrub {pool} failed: rc={result.returncode}")
            if result.stderr.strip():
                log_msg(f"DEBUG: stderr: {result.stderr.strip()}")
            if result.stdout.strip():
                log_msg(f"DEBUG: stdout: {result.stdout.strip()}")
        else:
            log_msg(f"VERB: zpool scrub {pool} completed")
            if result.stderr.strip():
                log_msg(f"VERB: stderr: {result.stderr.strip()}")
            if result.stdout.strip():
                log_msg(f"VERB: stdout: {result.stdout.strip()}")
        return result.returncode == 0

    def stop_scrub(self, pool: str, timeout: int | None = None) -> bool:
        """Stop a scrub on *pool*."""
        cmd = self._zpool("scrub", "-s", pool)
        log_msg(f"DEBUG: issuing zpool scrub command: {shlex.join(cmd)}")
        result = self._run(cmd, check=False, timeout=timeout)
        return result.returncode == 0

    # ------------------------------------------------------------------
    # Dataset / snapshot reads
    # ------------------------------------------------------------------

    def list_datasets(self, pool: str | None = None, depth: int | None = None) -> list[DatasetRow]:
        """List datasets with the full 8-column field set.

        If *pool* is given, the listing is recursive under that pool/dataset.
        If *depth* is also given, recursion is limited to that depth.
        """
        cmd = self._zfs(
            "list", "-H", "-o", "name,creation,type,used,avail,refer,origin,clones,mounted"
        )
        if pool is not None:
            cmd.extend(["-r"])
            if depth is not None:
                cmd.extend(["-d", str(depth)])
            cmd.append(pool)
        result = self._run(cmd)
        rows = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 9:
                continue
            rows.append(DatasetRow(*parts[:9]))
        return rows

    def list_dataset_info(self, pool: str | None = None) -> list[dict]:
        """Return datasets as dicts with name, used, avail, refer, mountpoint."""
        cmd = self._zfs(
            "list", "-H", "-o", "name,used,avail,refer,mountpoint", "-t", "filesystem,volume"
        )
        if pool is not None:
            cmd.extend(["-r", pool])
        result = self._run(cmd)
        rows = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 5:
                continue
            rows.append(
                {
                    "name": parts[0],
                    "used": parts[1],
                    "avail": parts[2],
                    "refer": parts[3],
                    "mountpoint": parts[4],
                }
            )
        return rows

    def list_volume_names(self, pool: str) -> list[str]:
        """Return the names of every zvol below *pool* (recursive).

        Used by the Migrate Pool cutover check to map the pool's zvols to
        Proxmox VMs before any destructive step runs.
        """
        result = self._run(self._zfs("list", "-rH", "-t", "volume", "-o", "name", pool))
        return [line for line in result.stdout.strip().split("\n") if line]

    def list_export_dataset_props(
        self, pool: str, timeout: int | None = 30
    ) -> list[dict[str, str]]:
        """Return export-relevant properties for every dataset in *pool* in one call.

        Runs ``zfs list -H -r -t filesystem,volume -o
        name,type,mounted,mountpoint,sharenfs,sharesmb <pool>`` so export
        blocker collection avoids per-dataset ``zfs get`` subprocesses.
        """
        cmd = self._zfs(
            "list",
            "-H",
            "-r",
            "-t",
            "filesystem,volume",
            "-o",
            "name,type,mounted,mountpoint,sharenfs,sharesmb",
            pool,
        )
        result = self._run(cmd, timeout=timeout)
        rows: list[dict[str, str]] = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 6:
                continue
            rows.append(
                {
                    "name": parts[0],
                    "ds_type": parts[1],
                    "mounted": parts[2],
                    "mountpoint": parts[3],
                    "sharenfs": parts[4],
                    "sharesmb": parts[5],
                }
            )
        return rows

    def datasets_written_since(self, pool: str, snapshot_bare: str) -> dict[str, int | None]:
        """Return bytes written per dataset since *snapshot_bare* (recursive).

        One ``zfs list -H -r -o name,written@<snap> <pool>`` query backs the
        Migrate Pool quiesce gate: the cutover is refused while any dataset
        reports a nonzero value. A dataset without the snapshot (or an
        unparseable field) maps to None. A failed query raises, and the
        caller defers — an unreadable answer is not a quiesced pool.
        """
        result = self._run(
            self._zfs("list", "-H", "-r", "-o", f"name,written@{snapshot_bare}", pool)
        )
        written: dict[str, int | None] = {}
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            written[parts[0]] = parse_zfs_bytes(parts[1])
        return written

    def list_snapshots(
        self,
        dataset: str,
        depth: int | None = None,
        sort_creation: bool = False,
    ) -> list[SnapshotRow]:
        """List snapshots of *dataset* (recursively if depth is None)."""
        cmd = self._zfs(
            "list",
            "-t",
            "snapshot",
            "-H",
            "-o",
            "name,creation,type,used,avail,refer,origin,clones",
        )
        if depth is not None:
            cmd.extend(["-d", str(depth)])
        if sort_creation:
            cmd.extend(["-S", "creation"])
        cmd.append(dataset)
        result = self._run(cmd)
        rows = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 8:
                continue
            rows.append(SnapshotRow(*parts[:8]))
        return rows

    def newest_snapshot(self, dataset: str) -> str | None:
        """Return the short name of *dataset*'s newest snapshot, or None when it has none.

        Raises subprocess.CalledProcessError on failure.
        """
        prefix = f"{dataset}@"
        for row in self.list_snapshots(dataset, depth=1, sort_creation=True):
            if row.name.startswith(prefix):
                return row.name[len(prefix) :]
        return None

    def list_all_snapshot_names(self, pool: str | None = None) -> list[str]:
        """Return full snapshot names, optionally filtered under *pool*."""
        cmd = self._zfs("list", "-t", "snapshot", "-H", "-o", "name")
        if pool is not None:
            cmd.extend(["-r", pool])
        result = self._run(cmd)
        return [line.strip() for line in result.stdout.strip().split("\n") if line.strip()]

    def list_holds(self, snapshot: str) -> list[HoldRow]:
        """Return holds for a single snapshot."""
        result = self._run(self._zfs("holds", "-H", snapshot))
        rows = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) >= 3:
                rows.append(HoldRow(snapshot, parts[1], parts[2]))
        return rows

    def get_property(self, dataset: str, prop: str) -> str:
        """Return the value of a ZFS property."""
        result = self._run(self._zfs("get", "-H", "-o", "value", prop, dataset))
        return result.stdout.strip()

    def get_all_properties(self, dataset: str) -> dict[str, str]:
        """Return all ZFS properties for *dataset* as a property->value dict."""
        result = self._run(self._zfs("get", "-H", "-o", "property,value", "all", dataset))
        props = {}
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t", 1)
            if len(parts) == 2:
                props[parts[0]] = parts[1]
        return props

    def get_properties(self, dataset: str, props: list[str]) -> dict[str, str]:
        """Return a property->value dict for the requested properties on *dataset*.

        Missing properties are included with value ``"-"`` so callers always
        receive a complete mapping. Raises ``subprocess.CalledProcessError`` on
        command failure.
        """
        result = self._run(self._zfs("get", "-H", "-o", "property,value", ",".join(props), dataset))
        values: dict[str, str] = {}
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t", 1)
            if len(parts) == 2:
                values[parts[0]] = parts[1]
        for prop in props:
            if prop not in values:
                values[prop] = "-"
        return values

    def get_properties_recursive(
        self, pool: str, props: list[str], timeout: int | None = 30
    ) -> dict[str, dict[str, str]]:
        """Return property->value maps for every dataset under *pool* in one call.

        Runs ``zfs get -H -r -o name,property,value <props> <pool>`` so a
        caller that needs the same properties on many datasets (the Migrate
        dialog's scope list) does not start one subprocess per dataset.
        Datasets are keyed by name; a dataset missing from the output (one
        created in between, or a property that does not apply) simply has
        no entry, and ``-`` marks a property without a value.
        """
        cmd = self._zfs("get", "-H", "-r", "-o", "name,property,value", ",".join(props), pool)
        result = self._run(cmd, timeout=timeout)
        by_dataset: dict[str, dict[str, str]] = {}
        for line in result.stdout.split("\n"):
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            by_dataset.setdefault(parts[0], {})[parts[1]] = parts[2]
        return by_dataset

    def dataset_block_properties(
        self, pool: str, timeout: int | None = None
    ) -> list[DatasetBlockRow]:
        """Return per-dataset recordsize/volblocksize/volsize rows for *pool*.

        Runs ``zfs get -H -r -o name,property,value,source -t
        filesystem,volume recordsize,volblocksize,volsize <pool>`` — one row
        per dataset per property, including the pool root dataset. Properties
        that do not apply to a dataset report value ``"-"`` (recordsize on
        volumes, volblocksize/volsize on filesystems). Raises
        ``subprocess.CalledProcessError`` on command failure, matching
        ``get_properties``.
        """
        result = self._run(
            self._zfs(
                "get",
                "-H",
                "-r",
                "-o",
                "name,property,value,source",
                "-t",
                "filesystem,volume",
                "recordsize,volblocksize,volsize",
                pool,
            ),
            timeout=timeout,
        )
        rows = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) != 4:
                continue
            rows.append(
                DatasetBlockRow(name=parts[0], prop=parts[1], value=parts[2], source=parts[3])
            )
        return rows

    def get_recursive_snapshot_clones(self, dataset: str) -> list[str]:
        """Return non-empty clones values for all snapshots under *dataset*."""
        result = self._run(self._zfs("list", "-H", "-t", "snapshot", "-o", "clones", "-r", dataset))
        return [
            line.strip()
            for line in result.stdout.strip().split("\n")
            if line.strip() and line.strip() != "-"
        ]

    # ------------------------------------------------------------------
    # Dataset / snapshot writes
    # ------------------------------------------------------------------

    def snapshot(self, name: str, recursive: bool = False) -> bool:
        """Create a snapshot."""
        cmd = self._zfs("snapshot")
        if recursive:
            cmd.append("-r")
        cmd.append(name)
        result = self._run(cmd, check=False)
        return result.returncode == 0

    def destroy(self, target: str, recursive: bool = False) -> bool:
        """Destroy a dataset or snapshot."""
        cmd = self._zfs("destroy")
        if recursive:
            cmd.append("-r")
        cmd.append(target)
        result = self._run(cmd, check=False)
        return result.returncode == 0

    def hold(self, tag: str, snapshot: str) -> bool:
        """Place a hold on a snapshot."""
        result = self._run(self._zfs("hold", tag, snapshot), check=False)
        return result.returncode == 0

    def release(self, tag: str, snapshot: str) -> bool:
        """Release a hold on a snapshot."""
        result = self._run(self._zfs("release", tag, snapshot), check=False)
        return result.returncode == 0

    def rollback(self, snapshot: str) -> bool:
        """Rollback a dataset to a snapshot (-r)."""
        result = self._run(self._zfs("rollback", "-r", snapshot), check=False)
        return result.returncode == 0

    def set_property(self, dataset: str, prop: str, value: str) -> bool:
        """Set a ZFS property. Returns True on success, False on failure."""
        result = self._run(self._zfs("set", f"{prop}={value}", dataset), check=False)
        if result.returncode != 0:
            log_msg(f"WARN: Failed to set {prop}={value} on {dataset}: {result.stderr.strip()}")
            return False
        return True

    def get_property_source(self, dataset: str, prop: str) -> tuple[str, str]:
        """Return (value, source) of a ZFS property.

        The source is ZFS's own text: ``local``, ``default``, or
        ``inherited from <parent>``. Raises subprocess.CalledProcessError on
        failure.
        """
        result = self._run(self._zfs("get", "-H", "-o", "value,source", prop, dataset))
        # Only the line end goes: an empty value is nothing before the tab,
        # and stripping whitespace would take that tab and swap the two.
        value, _, source = result.stdout.rstrip("\r\n").partition("\t")
        return value, source

    def inherit_property(self, dataset: str, prop: str) -> bool:
        """Clear a local ZFS property, so it follows its parent again.

        Returns True on success, False on failure.
        """
        result = self._run(self._zfs("inherit", prop, dataset), check=False)
        if result.returncode != 0:
            log_msg(f"WARN: Failed to inherit {prop} on {dataset}: {result.stderr.strip()}")
            return False
        return True

    # ------------------------------------------------------------------
    # Loop device operations (zvol mounting)
    # ------------------------------------------------------------------

    def _cmd(self, *args: str) -> list[str]:
        """Prefix *args* with sudo when the repository was built with sudo=True."""
        return (["sudo"] if self.sudo else []) + list(args)

    def loop_attach(self, zvol_dev: str) -> str:
        """Attach *zvol_dev* to a new read-only loop device with partition scan.

        Returns the /dev/loopN path. Read-only on purpose: these volumes are
        often live VM disks or backup targets. Waits for udev to finish
        probing the new partition nodes so an immediate loop_partitions()
        listing reports filesystem types instead of none. Raises
        subprocess.CalledProcessError on failure.
        """
        result = self._run(
            self._cmd("losetup", "--find", "--show", "--partscan", "--read-only", zvol_dev)
        )
        self._run(self._cmd("udevadm", "settle", "--timeout=10"), check=False)
        return _parse_loop_attach_output(result.stdout)

    def loop_find(self, zvol_dev: str) -> str | None:
        """Return the /dev/loopN device attached to *zvol_dev*, or None."""
        result = self._run(self._cmd("losetup", "-j", zvol_dev), check=False)
        if result.returncode != 0:
            return None
        return _parse_loop_find_output(result.stdout)

    def loop_attached_backing_ids(self) -> set[int] | None:
        """Return the device ids (see block_device_id) behind all attached loop devices.

        One losetup listing answers "is this zvol loop-attached?" for many
        volumes at once; per-volume lookups should use loop_find() instead.
        A volume is matched by device id, never by the listed name: for a
        backing file named through a /dev/zvol symlink, util-linux 2.40 and
        later list the resolved device (/dev/zd16). Returns None when losetup
        fails (no loop support, unreadable /dev), so callers that guard a
        destructive action can tell a failed read apart from "nothing attached".
        """
        result = self._run(self._cmd("losetup", "--noheadings", "-O", "BACK-FILE"), check=False)
        if result.returncode != 0:
            return None
        ids = set()
        for name in result.stdout.splitlines():
            device_id = block_device_id(name.strip())
            if device_id is not None:
                ids.add(device_id)
        return ids

    def loop_detach(self, loop_dev: str) -> bool:
        """Detach *loop_dev*. Returns True on success."""
        result = self._run(self._cmd("losetup", "-d", loop_dev), check=False)
        return result.returncode == 0

    def loop_partitions(self, loop_dev: str) -> list[LoopPartition]:
        """List partitions (or the bare device) on *loop_dev*.

        Raises subprocess.CalledProcessError if *loop_dev* is not available.
        """
        result = self._run(
            self._cmd("lsblk", "--json", "--output", "NAME,TYPE,FSTYPE,MOUNTPOINT,SIZE", loop_dev)
        )
        return _parse_lsblk_partitions(result.stdout, loop_dev)

    def wait_for_device(self, path: str, timeout_s: float = 30.0, interval_s: float = 0.5) -> bool:
        """Wait until *path* exists, or *timeout_s* passes. Returns True when it exists.

        A property change that creates devices (snapdev=visible) returns before
        the kernel has finished creating them.
        """
        deadline = time.monotonic() + timeout_s
        while True:
            if os.path.exists(path):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(interval_s)

    def kernel_messages(self, since: str | None = None) -> list[str]:
        """Return the current boot's kernel messages, oldest first.

        *since* (a timestamp journalctl accepts) bounds the read to messages at
        or after it. Returns an empty list when the kernel journal cannot be
        read: a diagnosis must never be the reason an action fails.
        """
        # The option list is shared with the test that runs the installed
        # journalctl: a misspelled option fails every read with rc 1, which
        # the GUI would only notice as "nothing to explain".
        cmd = self._cmd("journalctl", *_KERNEL_JOURNAL_OPTIONS)
        if since:
            cmd += ["--since", since]
        try:
            result = self._run(cmd, check=False, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return []
        if result.returncode != 0:
            return []
        messages = []
        for line in result.stdout.splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            message = entry.get("MESSAGE") if isinstance(entry, dict) else None
            if isinstance(message, str) and message:
                messages.append(message)
        return messages

    def device_mountpoint(self, device: str) -> str | None:
        """Return the mountpoint *device* is mounted at, or None if unmounted."""
        result = self._run(
            self._cmd("findmnt", "--noheadings", "--output", "TARGET", device), check=False
        )
        if result.returncode != 0:
            return None
        target = result.stdout.strip().splitlines()
        return target[0].strip() if target else None

    def dataset_for_mountpoint(self, mountpoint: str, pool: str | None = None) -> str | None:
        """Return the ZFS dataset mounted at *mountpoint*, or None if not found."""
        result = self._run(
            self._cmd("findmnt", "--noheadings", "--output", "SOURCE", mountpoint),
            check=False,
        )
        if result.returncode == 0:
            source = result.stdout.strip().splitlines()
            if source and source[0].strip() and "/" in source[0].strip():
                return source[0].strip()

        cmd = self._zfs("list", "-H", "-o", "name,mountpoint", "-t", "filesystem")
        if pool is not None:
            cmd.extend(["-r", pool])
        result = self._run(cmd, check=False)
        if result.returncode != 0:
            return None
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            if parts[1].strip() == mountpoint:
                return parts[0].strip()
        return None

    # ------------------------------------------------------------------
    # Version / topology reads
    # ------------------------------------------------------------------

    def version_output(self) -> str:
        """Return raw `zfs version` text (empty on failure)."""
        result = self._run(self._zfs("version"), check=False)
        return result.stdout

    def zdb_pool_config(self, pool: str) -> str:
        """Return raw `zdb -C <pool>` text (empty on failure)."""
        cmd = (["sudo"] if self.sudo else []) + ["zdb", "-C", pool]
        result = self._run(cmd, check=False)
        return result.stdout

    def get_ashift(self, pool: str) -> AshiftInfo:
        """Return configured and effective ashift for *pool*.

        The configured value comes from `zpool get ashift`. When that value is
        unset or auto-detected (0, -, default), the effective value is parsed
        from `zdb -C <pool>`.
        """
        configured: str | None = None
        effective: int | None = None

        result = self._run(self._zpool("get", "-H", "-o", "value", "ashift", pool), check=False)
        if result.returncode == 0:
            configured = result.stdout.strip()

        missing = ("0", "-", "default", "")
        if configured and configured not in missing:
            try:
                effective = int(configured)
            except ValueError:
                effective = None
        else:
            raw = self.zdb_pool_config(pool)
            if raw:
                match = _ASHIFT_RE.search(raw)
                if match:
                    effective = int(match.group(1))

        return AshiftInfo(configured, effective)

    def get_device_label_ashift(self, device_path: str) -> int | None:
        """Max ashift recorded in any ZFS label on *device_path*, or None.

        Evidence of how the device was previously used; None when the device
        has no ZFS labels, is unreadable, or records no ashift.
        """
        cmd = (["sudo"] if self.sudo else []) + ["zdb", "-l", device_path]
        result = self._run(cmd, check=False)
        if result.returncode != 0 or not result.stdout:
            return None
        values = [int(m.group(1)) for m in _ASHIFT_RE.finditer(result.stdout)]
        return max(values) if values else None

    def pool_topology(self, pool: str) -> TopologyNode | None:
        """Parse `zpool status -P <pool>` into a typed vdev topology tree."""
        result = self._run(self._zpool("status", "-P", pool), check=False)
        if not result.stdout:
            return None
        return self._parse_topology(result.stdout)

    def effective_transfer_rate(self, pools: Iterable[str], activity_rate: str = "") -> str:
        """Return min(activity_rate, enclosure caps) for *pools* ("" = unlimited).

        The Python seam of per-enclosure rate governance: delegates to
        lib/enclosure_rate.py — the same resolver the enclosure_rate.py CLI
        serves bash pipelines — so GUI and CLI can never disagree. *pools*
        are pool names; callers reduce datasets to their first path
        component. Resolver failure fails open: a loud WARN is logged and
        *activity_rate* is returned unchanged, never blocking a transfer on
        an enclosure-scan hiccup.
        """
        if self.enclosure_inventory is None:
            from enclosure_inventory import EnclosureInventory

            self.enclosure_inventory = EnclosureInventory(zfs_repository=self)
        return _enclosure_rate_module().effective_rate(
            pools, activity_rate, inventory=self.enclosure_inventory
        )

    @staticmethod
    def _classify_vdev(name: str, state: str | None, is_root: bool = False) -> str:
        """Map a `zpool status -P` row name to a vdev type."""
        if is_root:
            return "pool"
        if name.startswith("mirror"):
            return "mirror"
        if name.startswith("raidz1"):
            return "raidz1"
        if name.startswith("raidz2"):
            return "raidz2"
        if name.startswith("raidz3"):
            return "raidz3"
        if name.startswith("stripe"):
            return "stripe"
        # zpool status prints plural section headings; normalise them here.
        if name == "logs":
            return "log"
        if name == "spares":
            return "spare"
        if name in ("special", "log", "cache", "spare"):
            return name
        if state is not None and "/" in name:
            return "disk"
        return "unknown"

    @staticmethod
    def _parse_topology(raw: str) -> TopologyNode | None:
        """Build a TopologyNode tree from the config section of `zpool status`."""
        if "config:" not in raw:
            return None
        section = raw.split("config:", 1)[1]
        if "errors:" in section:
            section = section.split("errors:", 1)[0]

        root = TopologyNode("", "pool", "", 0, 0, 0, None, [])
        stack: list[tuple[int, TopologyNode]] = [(-1, root)]
        header_seen = False

        for line in section.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if not header_seen:
                if stripped.startswith("NAME"):
                    header_seen = True
                continue

            match = _TOPOLOGY_LINE_RE.match(line)
            if not match:
                continue

            indent_s, name, state, read_s, write_s, cksum_s = match.groups()
            indent = len(indent_s)

            while stack and stack[-1][0] >= indent:
                stack.pop()
            parent = stack[-1][1] if stack else root

            is_root = not root.children
            vdev_type = ZfsRepository._classify_vdev(name, state, is_root=is_root)
            node = TopologyNode(
                name=name,
                vdev_type=vdev_type,
                state=state or "-",
                read=int(read_s) if read_s else 0,
                write=int(write_s) if write_s else 0,
                cksum=int(cksum_s) if cksum_s else 0,
                ashift=None,
                children=[],
            )
            parent.children.append(node)
            stack.append((indent, node))

        if not root.children:
            return None
        # Top-level headings such as `logs`, `cache`, and `spare` appear as
        # siblings of the pool root in `zpool status` output. Attach them to
        # the pool root so the returned tree reflects the pool topology.
        if len(root.children) > 1:
            pool_root = root.children[0]
            pool_root.children.extend(root.children[1:])
            root.children = [pool_root]
        return root.children[0]


class ImportablePoolCache:
    """Async TTL cache for the set of pools available to import.

    `zpool import` can be slow because it scans block devices. This cache
    returns the last known result immediately and refreshes it in a daemon
    thread so callers never block on the scan.
    """

    def __init__(self, repository: ZfsRepository, ttl_seconds: float = 30.0):
        self.repository = repository
        self.ttl = ttl_seconds
        self._names: set[str] = set()
        self._last_update = 0.0
        self._lock = threading.Lock()
        self._refreshing = False

    def get(self, callback: Callable[[], None] | None = None) -> set[str]:
        """Return cached importable pool names, refreshing in background if stale.

        The returned set is a copy so callers can safely iterate while the
        cache is being refreshed.
        """
        with self._lock:
            now = time.monotonic()
            fresh = now - self._last_update < self.ttl
            if fresh and not self._refreshing:
                return set(self._names)
            if not self._refreshing:
                self._refreshing = True
                thread = threading.Thread(target=self._refresh, args=(callback,), daemon=True)
                thread.start()
            return set(self._names)

    def invalidate(self) -> None:
        """Force a fresh scan on the next `get()` call."""
        with self._lock:
            self._last_update = 0.0

    def _refresh(self, callback: Callable[[], None] | None) -> None:
        try:
            names = self.repository.list_importable_pool_names()
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(f"WARN: Error scanning importable pools: {exc}")
            names = set()
        with self._lock:
            self._names = names
            self._last_update = time.monotonic()
            self._refreshing = False
        if callback is not None:
            callback()


_default_repo = None


def get_default_repository(sudo: bool = False) -> ZfsRepository:
    """Return a module-level default repository instance.

    The instance is cached; callers that need a fresh instance should
    construct ZfsRepository directly.
    """
    global _default_repo
    if _default_repo is None or _default_repo.sudo != sudo:
        _default_repo = ZfsRepository(sudo=sudo)
    return _default_repo
