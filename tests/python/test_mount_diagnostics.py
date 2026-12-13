"""Tests for mount_diagnostics.py — read-only mount options and kernel explanations."""

import os
import sys
import unittest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from mount_diagnostics import (
    classify_kernel_line,
    explain_mount_failure,
    kernel_error_review,
    next_step_for,
    readonly_mount_options,
    unmountable_signature,
)

# A real session, trimmed to the lines that matter: a live btrfs volume was
# attached, mounted, read, and detached while the kernel logged tree errors.
_ATTACH = "loop0: detected capacity change from 0 to 104857600"
_PARTSCAN = " loop0: p1 p2 p3"
_BTREE = (
    "BTRFS error (device loop0p3): level verify failed on logical "
    "24171937792 mirror 1 wanted 2 found 1"
)
_BCLEANUP = (
    "BTRFS warning (device loop0p3): unable to release extent buffer 23740416 "
    "owner 3 gen 1087375 refs 4 flags 0x5"
)
_BINFO = (
    "BTRFS info (device loop0p3): first mount of filesystem d76c2c78-9639-49bd-a5a3-f67b1657113c"
)
_EXT_RECOVERY = "EXT4-fs (loop0): INFO: recovery required on readonly filesystem"
_EXT_REFUSED = (
    "EXT4-fs (loop0): write access unavailable, cannot proceed (try mounting with noload)"
)


class TestReadonlyMountOptions(unittest.TestCase):
    def test_journal_filesystems_skip_the_replay(self):
        self.assertEqual(readonly_mount_options("ext4"), ("ext4", ["ro", "noload"]))
        self.assertEqual(readonly_mount_options("ext3"), ("ext4", ["ro", "noload"]))
        self.assertEqual(readonly_mount_options("xfs"), ("xfs", ["ro", "norecovery"]))
        self.assertEqual(readonly_mount_options("f2fs"), ("f2fs", ["ro", "norecovery"]))

    def test_other_filesystems_mount_as_the_kernel_detects_them(self):
        # ext2's driver rejects noload; btrfs replays nothing on a read-only mount.
        for fstype in ("", "ext2", "btrfs", "ntfs", "vfat", "No filesystem"):
            self.assertEqual(readonly_mount_options(fstype), (None, ["ro"]))


class TestUnmountableSignature(unittest.TestCase):
    def test_signatures_are_named_in_plain_words(self):
        self.assertEqual(unmountable_signature("swap"), "a swap area")
        self.assertEqual(unmountable_signature("LVM2_member"), "an LVM physical volume")
        self.assertEqual(unmountable_signature("LVM1_member"), "an LVM physical volume")
        self.assertEqual(unmountable_signature("isw_raid_member"), "a RAID member")
        self.assertEqual(unmountable_signature("zfs_member"), "a ZFS pool member")
        self.assertEqual(unmountable_signature("crypto_LUKS"), "a LUKS-encrypted container")

    def test_filesystems_are_not_signatures(self):
        for fstype in ("", "ext4", "btrfs", "No filesystem"):
            self.assertIsNone(unmountable_signature(fstype))


class TestClassifyKernelLine(unittest.TestCase):
    def test_informational_lines_report_nothing(self):
        for line in (_ATTACH, _PARTSCAN, _BINFO, "EXT4-fs (loop0): mounted filesystem on 17:00"):
            self.assertIsNone(classify_kernel_line(line), line)

    def test_known_families(self):
        self.assertEqual(classify_kernel_line(_EXT_RECOVERY), "journal")
        self.assertEqual(classify_kernel_line(_EXT_REFUSED), "journal")
        self.assertEqual(classify_kernel_line(_BTREE), "tree")
        self.assertEqual(
            classify_kernel_line("Buffer I/O error on dev loop0p3, logical block 5"), "io"
        )
        self.assertEqual(
            classify_kernel_line("EXT4-fs (loop0): unable to read superblock"), "superblock"
        )
        self.assertEqual(classify_kernel_line(_BCLEANUP), "cleanup")

    def test_any_other_error_level_line_is_unclassified(self):
        line = "EXT4-fs (loop0p1): warning: mounting fs with errors, running e2fsck is recommended"
        self.assertEqual(classify_kernel_line(line), "unclassified")


class TestNextStep(unittest.TestCase):
    def test_the_cause_outranks_its_consequence(self):
        io = "Buffer I/O error on dev loop0p3, logical block 5"
        self.assertEqual(next_step_for([_BTREE, io]), "Check the pool's health on the Dashboard.")

    def test_tree_errors_point_at_a_snapshot(self):
        step = next_step_for([_BTREE])
        self.assertIn("mount a snapshot of it instead", step)

    def test_unknown_errors_offer_no_step(self):
        self.assertEqual(next_step_for(["EXT4-fs (loop0p1): warning: mounting fs with errors"]), "")
        self.assertEqual(next_step_for([]), "")


class TestExplainMountFailure(unittest.TestCase):
    def test_ext4_journal_refusal_names_the_journal_and_the_step(self):
        failure = explain_mount_failure(
            "/dev/loop0",
            "mount: /mnt/x: cannot mount /dev/loop0 read-only.",
            [_ATTACH, _EXT_RECOVERY, _EXT_REFUSED],
        )
        self.assertEqual(failure.headline, "the journal holds unreplayed changes")
        self.assertEqual(
            failure.next_step,
            "A read-only mount cannot replay them; shut down what uses the disk, then retry.",
        )
        self.assertEqual(failure.kernel_lines, [_EXT_RECOVERY, _EXT_REFUSED])

    def test_only_lines_naming_the_device_count(self):
        other = "EXT4-fs (loop1): unable to read superblock"
        failure = explain_mount_failure("/dev/loop0", "mount: failed", [_ATTACH, other])
        self.assertEqual(failure.kernel_lines, [])
        self.assertEqual(failure.headline, "mount: failed")
        self.assertEqual(failure.next_step, "")

    def test_a_partition_is_matched_by_its_own_name(self):
        failure = explain_mount_failure("/dev/loop0p3", "mount: failed", [_BTREE])
        self.assertEqual(failure.kernel_lines, [_BTREE])
        self.assertIn("mount a snapshot of it instead", failure.next_step)

    def test_a_partition_is_matched_by_its_parent_disk_too(self):
        # The block layer logs a partition's I/O error under the disk's name.
        io = "print_req_error: I/O error, dev loop0, sector 24171937792"
        sibling = "Buffer I/O error on dev loop0p2, logical block 5, async page read"
        failure = explain_mount_failure("/dev/loop0p1", "mount: failed", [io, sibling])
        self.assertEqual(failure.kernel_lines, [io])
        self.assertEqual(failure.next_step, "Check the pool's health on the Dashboard.")

    def test_an_unknown_error_keeps_the_kernel_line_as_the_headline(self):
        line = "EXT4-fs (loop0p1): warning: mounting fs with errors, running e2fsck is recommended"
        failure = explain_mount_failure("/dev/loop0p1", "mount: failed", [line])
        self.assertEqual(failure.headline, line)
        self.assertEqual(failure.next_step, "")

    def test_bookkeeping_lines_are_not_evidence(self):
        failure = explain_mount_failure("/dev/loop0p3", "mount: failed", [_BCLEANUP])
        self.assertEqual(failure.kernel_lines, [])

    def test_a_refusal_without_kernel_lines_quotes_the_mount_command(self):
        failure = explain_mount_failure(
            "/dev/loop0p2", "mount: /mnt/x: wrong fs type, bad superblock\nsecond line", []
        )
        self.assertEqual(failure.headline, "mount: /mnt/x: wrong fs type, bad superblock")

    def test_a_refusal_without_any_text_still_has_a_headline(self):
        failure = explain_mount_failure("/dev/loop0p2", "", [])
        self.assertEqual(failure.headline, "the kernel refused the mount")


class TestKernelErrorReview(unittest.TestCase):
    def test_only_lines_after_the_last_attach_count(self):
        # A first attach with errors, then a detach and a clean second attach.
        lines = [
            "loop0: detected capacity change from 0 to 100",
            _BTREE,
            _ATTACH,
            _PARTSCAN,
            _BINFO,
        ]
        review = kernel_error_review("/dev/loop0", lines)
        self.assertEqual(review.errors, [])
        self.assertEqual(review.cleanup, [])
        self.assertEqual(review.next_step, "")

    def test_another_loop_device_is_not_matched(self):
        lines = [
            _ATTACH,
            "loop1: detected capacity change from 0 to 5",
            _BTREE.replace("loop0p3", "loop1p3"),
        ]
        review = kernel_error_review("/dev/loop0", lines)
        self.assertEqual(review.errors, [])

    def test_a_longer_name_does_not_match_a_shorter_device(self):
        lines = [
            "loop1: detected capacity change from 0 to 5",
            _BTREE.replace("loop0p3", "loop10p3"),
        ]
        review = kernel_error_review("/dev/loop1", lines)
        self.assertEqual(review.errors, [])

    def test_partitions_of_the_device_count_and_cleanup_is_kept_apart(self):
        lines = [
            _ATTACH,
            _PARTSCAN,
            _BINFO,
            _BTREE,
            _BTREE.replace("mirror 1", "mirror 2"),
            "BTRFS info (device loop0p3): last unmount of filesystem d76c2c78",
            _BCLEANUP,
        ]
        review = kernel_error_review("/dev/loop0", lines)
        self.assertEqual(review.errors, [_BTREE, _BTREE.replace("mirror 1", "mirror 2")])
        self.assertEqual(review.cleanup, [_BCLEANUP])
        self.assertIn("mount a snapshot of it instead", review.next_step)

    def test_no_attach_line_reviews_the_whole_log(self):
        review = kernel_error_review("/dev/loop0", [_BTREE])
        self.assertEqual(review.errors, [_BTREE])

    def test_an_empty_log_reviews_nothing(self):
        review = kernel_error_review("/dev/loop0", [])
        self.assertEqual(review.errors, [])
        self.assertEqual(review.cleanup, [])


if __name__ == "__main__":
    unittest.main()
