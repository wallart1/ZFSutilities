"""Read-only mounts for loop-attached volumes: options, signatures, explanations.

Pure functions only — no GTK, no subprocess. The Datasets page uses them to
mount a loop device's partitions read-only and to turn the kernel's own
messages into a cause and a next step. The kernel lines themselves come from
``ZfsRepository.kernel_messages()``.

Two rules shape every message here:

* A read-only mount never replays a journal or log. A filesystem that was not
  unmounted cleanly (a snapshot of a running VM's disk, a live disk) holds
  unreplayed transactions, and the kernel refuses a plain ``ro`` mount of it.
* A line states what was observed, on which device. A likely cause is offered
  as a condition ("this happens when..."), never as a fact.
"""

import os
import re
from dataclasses import dataclass, field

# Filesystems whose journal or log must not be replayed on a read-only mount,
# keyed by the lsblk FSTYPE. The value is the mount type and the option that
# skips the replay. ext2 is absent because its driver rejects `noload`.
_RECOVERY_FREE_MOUNTS = {
    "ext3": ("ext4", "noload"),
    "ext4": ("ext4", "noload"),
    "xfs": ("xfs", "norecovery"),
    "f2fs": ("f2fs", "norecovery"),
}

# blkid signatures that are not a filesystem, in plain words.
_NON_FILESYSTEM_SIGNATURES = {
    "swap": "a swap area",
    "crypto_LUKS": "a LUKS-encrypted container",
    "luks": "a LUKS-encrypted container",
    "BitLocker": "a BitLocker-encrypted container",
    "zfs_member": "a ZFS pool member",
}
_LVM_SIGNATURES = ("LVM1_member", "LVM2_member")
_RAID_MEMBER_SUFFIX = "_raid_member"

# Regex: \berrors?\b|warning|critical|alert|corrupt|failed|failure|unable to|
#        i/o error|shutdown|mismatch|verify failed (case-insensitive)
# Purpose: Match error-level words a kernel line carries when it reports
#          trouble on a loop device or partition. Informational mount and
#          unmount lines ("first mount of filesystem", "p1 p2 p3", "mounted
#          filesystem") carry none of them and stay out of error reviews.
# Example: "EXT4-fs error (device loop0p1): ..." -> match
#          "EXT4-fs (loop0p1): mounted filesystem" -> no match
_ERROR_WORDS = re.compile(
    r"\berrors?\b|warning|critical|alert|corrupt|failed|failure|"
    r"unable to|i/o error|shutdown|mismatch|verify failed",
    re.IGNORECASE,
)

# Kernel message -> the family it belongs to. The first matching row wins, so
# the specific signatures come before the general ones. The families drive the
# headline and the next step; "cleanup" lines are bookkeeping, not errors.
_KERNEL_SIGNATURES: tuple[tuple[re.Pattern, str], ...] = (
    # btrfs teardown noise logged during unmount/release ("unable to release
    # extent buffer"); not a mount or read failure.
    (re.compile(r"unable to release extent buffer"), "cleanup"),
    # ext3/ext4 dirty-journal refusal on plain read-only mount ("INFO: recovery
    # required on readonly filesystem", "EXT4-fs (loop0p1): mounting with
    # noload" hint printed alongside the refusal).
    (re.compile(r"recovery required on readonly filesystem|mounting with noload"), "journal"),
    # XFS / f2fs dirty-log refusal on plain read-only mount ("XFS (loop0p1):
    # Filesystem has valuable metadata changes in a log which needs to be
    # replayed" / "recovery", or "mounting with norecovery").
    (re.compile(r"XFS.*recovery|mounting with norecovery", re.IGNORECASE), "journal"),
    # Metadata/tree inconsistency across filesystems when a live disk changes
    # under a read-only reader:
    # - btrfs: "level verify failed", "bad tree block", "bad node type",
    #   "parent transid verify failed", "checksum error", "unexpected mirror",
    #   "invalid extent"
    # - ext4/jbd2: "EXT4-fs error", "aborted journal"
    # - xfs/f2fs: "corrupt", "forced shutdown" (XFS message text) and
    #   "force_shutdown" (XFS/f2fs function-name log lines)
    (
        re.compile(
            r"verify failed|bad tree block|bad node type|parent transid|checksum error|"
            r"unexpected mirror|invalid extent|corrupt|EXT4-fs error|"
            r"aborted journal|forced shutdown|force_shutdown",
            re.IGNORECASE,
        ),
        "tree",
    ),
    # Block-layer, SCSI, and device-mapper read errors ("I/O error",
    # "blk_update_request" / newer kernel "blk_print_req_error", "medium
    # error", "critical target error", "device offline").
    (
        re.compile(
            r"i/o error|blk_update_request|blk_print_req_error|medium error|"
            r"critical target error|device offline",
            re.IGNORECASE,
        ),
        "io",
    ),
    # Unreadable or missing filesystem superblock ("unable to read superblock",
    # "can't find ext4 filesystem" / "can't find <fs> filesystem", "bad
    # superblock", "unknown filesystem type", "wrong fs type").
    (
        re.compile(
            r"unable to read superblock|can't find \w+ filesystem|bad superblock|"
            r"unknown filesystem type|wrong fs type",
            re.IGNORECASE,
        ),
        "superblock",
    ),
)

# What each family means and what to do instead. The headline states what was
# observed; the next step is something the operator can do on the Datasets page.
_FAMILY_TEXT = {
    "journal": (
        "the journal holds unreplayed changes",
        "A read-only mount cannot replay them; shut down what uses the disk, then retry.",
    ),
    "tree": (
        "the filesystem reported inconsistent metadata",
        (
            "If the volume is in use, its disk changes while it is read; "
            "unmount, then mount a snapshot of it instead."
        ),
    ),
    "io": (
        "the volume returned a read error",
        "Check the pool's health on the Dashboard.",
    ),
    "superblock": (
        "no readable filesystem was found",
        "Check the row's Type; it names what the partition holds.",
    ),
}

# Family priority when more than one is present: the cause outranks its
# consequences (a read error causes tree errors, not the other way round).
_FAMILY_ORDER = ("journal", "io", "tree", "superblock")


@dataclass
class MountFailure:
    """Why a read-only mount failed: the kernel's lines and what they mean."""

    headline: str  # what was observed
    next_step: str  # what to do instead; "" when the kernel gave no known reason
    kernel_lines: list[str] = field(default_factory=list)


@dataclass
class KernelErrorReview:
    """Kernel errors logged for one loop device since it was last attached."""

    errors: list[str] = field(default_factory=list)
    cleanup: list[str] = field(default_factory=list)
    next_step: str = ""


def readonly_mount_options(fstype: str) -> tuple[str | None, list[str]]:
    """Return the mount type and options for a read-only mount of *fstype*.

    The mount type is ``None`` when the kernel should detect the filesystem
    (nothing to replay, or a type with no replay-skipping option).
    """
    typed = _RECOVERY_FREE_MOUNTS.get(fstype)
    if typed is None:
        return None, ["ro"]
    return typed[0], ["ro", typed[1]]


def unmountable_signature(fstype: str) -> str | None:
    """Return what *fstype* is when it is a signature, not a filesystem."""
    if fstype in _NON_FILESYSTEM_SIGNATURES:
        return _NON_FILESYSTEM_SIGNATURES[fstype]
    if fstype in _LVM_SIGNATURES:
        return "an LVM physical volume"
    if fstype.endswith(_RAID_MEMBER_SUFFIX):
        return "a RAID member"
    return None


def classify_kernel_line(line: str) -> str | None:
    """Return the family of a kernel message line, or None when it reports none.

    "cleanup" is returned for the unmount-time bookkeeping lines that follow
    earlier errors; "unclassified" for any other line with an error-level word.
    """
    for pattern, family in _KERNEL_SIGNATURES:
        if pattern.search(line):
            return family
    if _ERROR_WORDS.search(line):
        return "unclassified"
    return None


def next_step_for(errors: list[str]) -> str:
    """Return the next step for a list of kernel error lines; "" when unknown."""
    families = {classify_kernel_line(line) for line in errors}
    for family in _FAMILY_ORDER:
        if family in families:
            return _FAMILY_TEXT[family][1]
    return ""


def explain_mount_failure(device: str, stderr: str, kernel_lines: list[str]) -> MountFailure:
    """Explain a refused read-only mount from the kernel's own messages.

    Only lines naming *device* (or, for a whole loop device, its partitions)
    and carrying an error-level word count. When no known signature matches,
    the kernel's own first line — or else the mount command's — is the
    headline and no next step is offered.
    """
    mentions = _device_matcher(device)
    evidence = [
        line
        for line in kernel_lines
        if mentions.search(line) and classify_kernel_line(line) not in (None, "cleanup")
    ]
    families = {classify_kernel_line(line) for line in evidence}
    lead = next((family for family in _FAMILY_ORDER if family in families), None)
    if lead is not None:
        headline, next_step = _FAMILY_TEXT[lead]
    elif evidence:
        headline, next_step = evidence[0], ""
    else:
        headline = (stderr.strip().splitlines() or ["the kernel refused the mount"])[0]
        next_step = ""
    return MountFailure(headline=headline, next_step=next_step, kernel_lines=evidence)


def kernel_error_review(loop_dev: str, kernel_lines: list[str]) -> KernelErrorReview:
    """Collect the kernel errors logged for *loop_dev* since it was attached.

    The window starts after the loop device's last attach line: attaching an
    unused loop device always logs ``loopN: detected capacity change from 0
    to …``, so no timestamp is needed and the review survives a GUI restart.
    Lines about the device itself and about its partitions both count.
    """
    name = os.path.basename(loop_dev)
    attach = re.compile(rf"^{re.escape(name)}: detected capacity change from 0 to ")
    mentions = _device_matcher(loop_dev)
    start = 0
    for index, line in enumerate(kernel_lines):
        if attach.search(line):
            start = index + 1
    review = KernelErrorReview()
    for line in kernel_lines[start:]:
        if not mentions.search(line):
            continue
        family = classify_kernel_line(line)
        if family == "cleanup":
            review.cleanup.append(line)
        elif family is not None:
            review.errors.append(line)
    review.next_step = next_step_for(review.errors)
    return review


def _device_matcher(device: str) -> re.Pattern:
    """Match *device* by name, as a whole word, and its partitions.

    A partition also matches the lines that name its parent disk alone: the
    block layer logs a partition's I/O error under the disk's name. Lines
    about a sibling partition never match.
    """
    name = re.escape(os.path.basename(device))
    names = [rf"{name}(?:p\d+)?"]
    partition = re.fullmatch(r"(.+)p\d+", name)
    if partition:
        names.append(partition.group(1))
    return re.compile(r"(?<!\w)(?:" + "|".join(names) + r")(?!\w)")
