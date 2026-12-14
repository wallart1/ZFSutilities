"""Tests for zfs_repository.py — ZFS/zpool subprocess isolation."""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import golden
from test_support import capture_logs, mock_subprocess, normalize_repo_root
from zfs_repository import (
    _KERNEL_JOURNAL_OPTIONS,
    AshiftInfo,
    DatasetBlockRow,
    HoldRow,
    ImportablePoolCache,
    LoopPartition,
    PoolRow,
    SnapshotRow,
    ZfsRepository,
    _enclosure_rate_module,
    _parse_lsblk_partitions,
    block_device_id,
    build_add_vdev_command,
    build_apply_holds_command,
    build_attach_command,
    build_capture_holds_command,
    build_create_pool_command,
    build_detach_command,
    build_migration_send_receive_command,
    build_pool_set_command,
    build_release_holds_command,
    build_replace_command,
    describe_mounted_children,
    find_mount_order_problems,
    find_unmounted_parents,
    find_unreachable_mounts,
    is_dataset_encrypted,
    lies_beneath,
    mount_order_property_fixes,
    mounted_beneath,
    mountpoint_unreachable,
    mounts_stacked_on,
    parse_rate_limit,
    parse_zfs_bytes,
    pool_covering_path,
    valid_rate_limit,
    validate_dest_mount_chain,
    zvol_device_path,
)


class TestZfsRepositoryReads(unittest.TestCase):
    """Read methods parse tab-separated zfs/zpool output."""

    def _repo(self, stdout, rc=0):
        result = subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr="")
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: result
        return repo

    def test_list_pools_parses_eight_columns(self):
        repo = self._repo("tank\tONLINE\t10T\t5T\t5T\t75%\t-\t1234567890\n")
        pools = repo.list_pools()
        self.assertEqual(len(pools), 1)
        self.assertEqual(
            pools[0],
            PoolRow("tank", "ONLINE", "10T", "5T", "5T", "75%", "-", "1234567890"),
        )

    def test_list_pools_parses_active_checkpoint(self):
        repo = self._repo("tank\tONLINE\t10T\t5T\t5T\t75%\t50G\t1234567890\n")
        pools = repo.list_pools()
        self.assertEqual(len(pools), 1)
        self.assertEqual(pools[0].ckpoint, "50G")

    def test_list_pools_parses_guid(self):
        repo = self._repo("tank\tONLINE\t10T\t5T\t5T\t75%\t-\t7701751313894531575\n")
        pools = repo.list_pools()
        self.assertEqual(pools[0].guid, "7701751313894531575")

    def test_list_pools_ignores_blank_lines(self):
        repo = self._repo("\ntank\tONLINE\t10T\t5T\t5T\t75%\t-\t1234567890\n\n")
        self.assertEqual(len(repo.list_pools()), 1)

    def test_list_pools_full_parses_nine_columns(self):
        stdout = "tank\t10T\t5T\t5T\t0B\t-\t5%\t75%\tONLINE\n"
        repo = self._repo(stdout)
        pools = repo.list_pools_full()
        self.assertEqual(len(pools), 1)
        self.assertEqual(pools[0]["name"], "tank")
        self.assertEqual(pools[0]["health"], "ONLINE")
        self.assertEqual(pools[0]["frag"], "5%")

    def test_all_pool_status_text_returns_stdout_on_success(self):
        repo = self._repo("  pool: tank\n state: ONLINE\n")
        self.assertEqual(repo.all_pool_status_text(), "  pool: tank\n state: ONLINE\n")

    def test_all_pool_status_text_returns_empty_on_failure_rc(self):
        repo = self._repo("", rc=1)
        self.assertEqual(repo.all_pool_status_text(), "")

    def test_all_pool_status_text_returns_empty_when_run_raises(self):
        repo = ZfsRepository(sudo=False)

        def _raise(*a, **k):
            raise FileNotFoundError("zpool")

        repo._run = _raise
        self.assertEqual(repo.all_pool_status_text(), "")

    def test_list_datasets_parses_nine_columns(self):
        stdout = "tank/data\t2025-01-01\tfilesystem\t100G\t500G\t50G\t-\t-\tyes\n"
        repo = self._repo(stdout)
        rows = repo.list_datasets(pool="tank")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].name, "tank/data")
        self.assertEqual(rows[0].ds_type, "filesystem")
        self.assertEqual(rows[0].mounted, "yes")

    def test_list_volume_names_parses_lines(self):
        repo = self._repo("tank/vm-100-disk-0\ntank/vm-207-disk-0\n")
        self.assertEqual(
            repo.list_volume_names("tank"),
            ["tank/vm-100-disk-0", "tank/vm-207-disk-0"],
        )

    def test_list_volume_names_empty_output_returns_empty_list(self):
        repo = self._repo("")
        self.assertEqual(repo.list_volume_names("tank"), [])

    def test_datasets_written_since_parses_quiesce_oracle(self):
        """written@snap values: 0B/None are quiesced, anything else is a writer."""
        stdout = "tank\t0B\ntank/data\t72K\ntank/vol\t-\n"
        repo = self._repo(stdout)
        self.assertEqual(
            repo.datasets_written_since("tank", "migrate-1-cutover"),
            {"tank": 0, "tank/data": 72 * 1024, "tank/vol": None},
        )

    def test_datasets_written_since_empty_output_returns_empty_map(self):
        repo = self._repo("")
        self.assertEqual(repo.datasets_written_since("tank", "migrate-1-cutover"), {})

    def test_parse_zfs_bytes_forms(self):
        for text, want in (
            ("0B", 0),
            ("512", 512),
            ("72K", 72 * 1024),
            ("1.50M", int(1.5 * 1024**2)),
            ("2.13G", int(2.13 * 1024**3)),
            ("-", None),
            ("", None),
            ("garbage", None),
        ):
            self.assertEqual(parse_zfs_bytes(text), want, text)

    def test_list_snapshots_parses_eight_columns(self):
        stdout = "tank/data@snap1\t2025-01-01\tsnapshot\t100K\t-\t50G\t-\t-\n"
        repo = self._repo(stdout)
        rows = repo.list_snapshots("tank/data", depth=1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0],
            SnapshotRow("tank/data@snap1", "2025-01-01", "snapshot", "100K", "-", "50G", "-", "-"),
        )

    def test_list_holds_parses_three_columns(self):
        stdout = "tank/data@snap1\toffsite\t2025-01-01\n"
        repo = self._repo(stdout)
        holds = repo.list_holds("tank/data@snap1")
        self.assertEqual(len(holds), 1)
        self.assertEqual(holds[0], HoldRow("tank/data@snap1", "offsite", "2025-01-01"))

    def test_get_property_returns_stripped_value(self):
        repo = self._repo("/mnt/data\n")
        self.assertEqual(repo.get_property("tank/data", "mountpoint"), "/mnt/data")

    def test_get_all_properties_parses_tab_separated_output(self):
        stdout = "type\tfilesystem\nused\t100G\navailable\t500G\ncompression\toff\n"
        repo = self._repo(stdout)
        props = repo.get_all_properties("tank/data")
        self.assertEqual(props["type"], "filesystem")
        self.assertEqual(props["used"], "100G")
        self.assertEqual(props["available"], "500G")
        self.assertEqual(props["compression"], "off")

    def test_get_all_properties_ignores_blank_lines(self):
        stdout = "type\tfilesystem\n\nused\t100G\n\n"
        repo = self._repo(stdout)
        props = repo.get_all_properties("tank/data")
        self.assertEqual(props, {"type": "filesystem", "used": "100G"})

    def test_get_properties_parses_multiple_properties(self):
        stdout = "recordsize\t128K\ncompression\tzstd\n"
        repo = self._repo(stdout)
        props = repo.get_properties("tank/data", ["recordsize", "compression"])
        self.assertEqual(props["recordsize"], "128K")
        self.assertEqual(props["compression"], "zstd")

    def test_get_properties_recursive_groups_rows_by_dataset(self):
        stdout = (
            "tank/a\trecordsize\t128K\n"
            "tank/a\tcompression\tzstd\n"
            "tank/b\trecordsize\t64K\n"
            "tank/b\tcompression\t-\n"
        )
        repo = self._repo(stdout)
        props = repo.get_properties_recursive("tank", ["recordsize", "compression"])
        self.assertEqual(
            props,
            {
                "tank/a": {"recordsize": "128K", "compression": "zstd"},
                "tank/b": {"recordsize": "64K", "compression": "-"},
            },
        )

    def test_get_properties_returns_dash_for_missing_properties(self):
        stdout = "recordsize\t128K\n"
        repo = self._repo(stdout)
        props = repo.get_properties(
            "tank/data", ["recordsize", "compression", "special_small_blocks"]
        )
        self.assertEqual(props["recordsize"], "128K")
        self.assertEqual(props["compression"], "-")
        self.assertEqual(props["special_small_blocks"], "-")

    def test_get_properties_ignores_blank_lines(self):
        stdout = "recordsize\t128K\n\ncompression\tzstd\n\n"
        repo = self._repo(stdout)
        props = repo.get_properties("tank/data", ["recordsize", "compression"])
        self.assertEqual(props, {"recordsize": "128K", "compression": "zstd"})

    def test_get_properties_raises_on_subprocess_error(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: (_ for _ in ()).throw(
            subprocess.CalledProcessError(1, "zfs get")
        )
        with self.assertRaises(subprocess.CalledProcessError):
            repo.get_properties("tank/data", ["recordsize"])

    def test_pool_get_all_returns_stdout(self):
        stdout = "NAME\tPROPERTY\tVALUE\tSOURCE\ntank\tsize\t10T\t-\n"
        repo = self._repo(stdout)
        self.assertEqual(repo.pool_get_all("tank"), stdout)

    def test_pool_get_all_returns_empty_on_failure(self):
        result = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="no such pool"
        )
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: result
        self.assertEqual(repo.pool_get_all("tank"), "")

    def test_pool_properties_with_source_parses_value_and_source(self):
        stdout = (
            "size\t10T\t-\n"
            "comment\toffsite copy\tlocal\n"
            "autotrim\toff\tdefault\n"
            "feature@encryption\tenabled\tlocal\n"
        )
        repo = self._repo(stdout)
        props = repo.pool_properties_with_source("tank")
        self.assertEqual(
            props,
            {
                "size": ("10T", "-"),
                "comment": ("offsite copy", "local"),
                "autotrim": ("off", "default"),
                "feature@encryption": ("enabled", "local"),
            },
        )

    def test_pool_properties_with_source_ignores_short_lines(self):
        stdout = "size\t10T\ncomment\toffsite\tlocal\n\n"
        repo = self._repo(stdout)
        props = repo.pool_properties_with_source("tank")
        self.assertEqual(props, {"comment": ("offsite", "local")})

    def test_pool_properties_with_source_raises_on_subprocess_error(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: (_ for _ in ()).throw(
            subprocess.CalledProcessError(1, "zpool get")
        )
        with self.assertRaises(subprocess.CalledProcessError):
            repo.pool_properties_with_source("tank")

    def test_get_clones_reads_clones_property(self):
        repo = self._repo("tank/data/clone1\n")
        self.assertEqual(repo.get_property("tank/data@snap1", "clones"), "tank/data/clone1")

    def test_get_recursive_snapshot_clones_filters_dashes(self):
        stdout = "-\n-\ntank/data/clone1\n"
        repo = self._repo(stdout)
        clones = repo.get_recursive_snapshot_clones("tank/data")
        self.assertEqual(clones, ["tank/data/clone1"])


class TestZfsRepositoryWrites(unittest.TestCase):
    """Write methods return True on success and False on failure."""

    def _repo(self, rc):
        result = subprocess.CompletedProcess(args=[], returncode=rc, stdout="", stderr="boom")
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: result
        return repo

    def test_snapshot_returns_true_on_success(self):
        self.assertTrue(self._repo(0).snapshot("tank/data@snap"))

    def test_snapshot_returns_false_on_failure(self):
        self.assertFalse(self._repo(1).snapshot("tank/data@snap"))

    def test_destroy_returns_true_on_success(self):
        self.assertTrue(self._repo(0).destroy("tank/data@snap"))

    def test_destroy_returns_false_on_failure(self):
        self.assertFalse(self._repo(1).destroy("tank/data@snap"))

    def test_hold_returns_true_on_success(self):
        self.assertTrue(self._repo(0).hold("keep", "tank/data@snap"))

    def test_release_returns_false_on_failure(self):
        self.assertFalse(self._repo(1).release("keep", "tank/data@snap"))

    def test_rollback_returns_true_on_success(self):
        self.assertTrue(self._repo(0).rollback("tank/data@snap"))

    def test_import_pool_returns_true_on_success(self):
        self.assertTrue(self._repo(0).import_pool("tank"))

    def test_export_pool_returns_false_on_failure(self):
        self.assertFalse(self._repo(1).export_pool("tank"))

    def test_export_pool_detailed_returns_success_and_stderr(self):
        success, stderr = self._repo(0).export_pool_detailed("tank")
        self.assertTrue(success)
        self.assertEqual(stderr, "boom")

    def test_export_pool_detailed_returns_failure_and_stderr(self):
        success, stderr = self._repo(1).export_pool_detailed("tank")
        self.assertFalse(success)
        self.assertEqual(stderr, "boom")

    def test_unmount_filesystem_returns_true_on_success(self):
        success, _stderr = self._repo(0).unmount_filesystem("tank/data")
        self.assertTrue(success)

    def test_unmount_filesystem_returns_false_and_stderr_on_failure(self):
        success, stderr = self._repo(1).unmount_filesystem("tank/data")
        self.assertFalse(success)
        self.assertEqual(stderr, "boom")

    def test_unmount_filesystem_invokes_zfs_unmount(self):
        repo = ZfsRepository(sudo=False)
        calls = []

        def _run(cmd, check=True, timeout=None):
            calls.append(cmd)
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

        repo._run = _run
        repo.unmount_filesystem("tank/data")
        self.assertEqual(calls, [["zfs", "unmount", "tank/data"]])

    def test_unmount_filesystem_not_currently_mounted_is_success(self):
        # The goal state already holds (e.g. a failed pool export already
        # unmounted the dataset) — rc!=0 with this stderr is success.
        result = subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout="",
            stderr="cannot unmount 'tank/data': not currently mounted",
        )
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: result
        success, stderr = repo.unmount_filesystem("tank/data")
        self.assertTrue(success)
        self.assertIn("not currently mounted", stderr)

    def test_dataset_for_mountpoint_uses_findmnt_source(self):
        repo = ZfsRepository(sudo=False)

        def _run(cmd, check=True, timeout=None):
            if cmd[0] == "findmnt":
                return subprocess.CompletedProcess(
                    args=cmd, returncode=0, stdout="tank/data\n", stderr=""
                )
            return subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="")

        repo._run = _run
        self.assertEqual(repo.dataset_for_mountpoint("/mnt/tank/data"), "tank/data")

    def test_dataset_for_mountpoint_falls_back_to_zfs_list(self):
        repo = ZfsRepository(sudo=False)

        def _run(cmd, check=True, timeout=None):
            if cmd[0] == "findmnt":
                return subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="")
            if cmd[0] == "zfs":
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout="tank/data\t/mnt/tank/data\ntank/other\t/mnt/tank/other\n",
                    stderr="",
                )
            return subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="")

        repo._run = _run
        self.assertEqual(repo.dataset_for_mountpoint("/mnt/tank/data"), "tank/data")

    def test_dataset_for_mountpoint_returns_none_when_not_found(self):
        repo = ZfsRepository(sudo=False)

        def _run(cmd, check=True, timeout=None):
            return subprocess.CompletedProcess(args=cmd, returncode=1, stdout="", stderr="")

        repo._run = _run
        self.assertIsNone(repo.dataset_for_mountpoint("/mnt/missing"))

    def test_start_scrub_returns_true_on_success(self):
        self.assertTrue(self._repo(0).start_scrub("tank"))

    def test_pause_scrub_returns_false_on_failure(self):
        self.assertFalse(self._repo(1).pause_scrub("tank"))

    def test_resume_scrub_returns_true_on_success(self):
        self.assertTrue(self._repo(0).resume_scrub("tank"))

    def test_stop_scrub_returns_false_on_failure(self):
        self.assertFalse(self._repo(1).stop_scrub("tank"))

    def test_set_property_returns_true_on_success(self):
        self.assertTrue(self._repo(0).set_property("tank/data", "compression", "zstd"))

    def test_set_property_returns_false_on_failure(self):
        repo = self._repo(1)
        self.assertFalse(repo.set_property("tank/data", "compression", "zstd"))

    def test_set_property_logs_warning_on_failure(self):
        repo = self._repo(1)
        with capture_logs() as logs:
            repo.set_property("tank/data", "compression", "zstd")
        self.assertTrue(any("Failed to set compression=zstd on tank/data" in e for e in logs))

    def test_get_property_source_returns_value_and_source(self):
        captured = []
        repo = ZfsRepository(sudo=False)

        def _run(cmd, check=True, timeout=None):
            captured.append(list(cmd))
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout="hidden\tinherited from tank\n", stderr=""
            )

        repo._run = _run
        self.assertEqual(
            repo.get_property_source("tank/vm-100-disk-0", "snapdev"),
            ("hidden", "inherited from tank"),
        )
        self.assertEqual(
            captured[0],
            ["zfs", "get", "-H", "-o", "value,source", "snapdev", "tank/vm-100-disk-0"],
        )

    def test_get_property_source_keeps_an_empty_value_empty(self):
        repo = ZfsRepository(sudo=False)

        def _run(cmd, check=True, timeout=None):
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout="\tlocal\n", stderr=""
            )

        repo._run = _run

        # zfs prints an empty value as nothing before the tab: the value is
        # empty and the source follows, never the other way round.
        self.assertEqual(repo.get_property_source("tank/data", "origin"), ("", "local"))

    def test_inherit_property_returns_true_on_success(self):
        captured = []
        repo = ZfsRepository(sudo=True)

        def _run(cmd, check=True, timeout=None):
            captured.append((list(cmd), check))
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

        repo._run = _run
        self.assertTrue(repo.inherit_property("tank/vm-100-disk-0", "snapdev"))
        self.assertEqual(
            captured[0], (["sudo", "zfs", "inherit", "snapdev", "tank/vm-100-disk-0"], False)
        )

    def test_inherit_property_returns_false_and_logs_on_failure(self):
        repo = self._repo(1)
        with capture_logs() as logs:
            self.assertFalse(repo.inherit_property("tank/vm-100-disk-0", "snapdev"))
        self.assertTrue(any("Failed to inherit snapdev on tank/vm-100-disk-0" in e for e in logs))

    @staticmethod
    def _snap_row(name):
        return SnapshotRow(name, "", "", "", "", "", "", "")

    def test_newest_snapshot_returns_the_first_of_the_creation_sorted_list(self):
        repo = ZfsRepository(sudo=False)
        rows = [
            self._snap_row("tank/vm-100-disk-0@newer"),
            self._snap_row("tank/vm-100-disk-0@older"),
        ]
        with patch.object(repo, "list_snapshots", return_value=rows) as mock_list:
            self.assertEqual(repo.newest_snapshot("tank/vm-100-disk-0"), "newer")
        mock_list.assert_called_once_with("tank/vm-100-disk-0", depth=1, sort_creation=True)

    def test_newest_snapshot_ignores_a_child_datasets_snapshots(self):
        repo = ZfsRepository(sudo=False)
        rows = [self._snap_row("tank/vm-100-disk-0/child@first")]
        with patch.object(repo, "list_snapshots", return_value=rows):
            self.assertIsNone(repo.newest_snapshot("tank/vm-100-disk-0"))

    def test_newest_snapshot_is_none_without_snapshots(self):
        repo = ZfsRepository(sudo=False)
        with patch.object(repo, "list_snapshots", return_value=[]):
            self.assertIsNone(repo.newest_snapshot("tank/vm-100-disk-0"))

    def test_pool_status_returns_stdout(self):
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout="status text", stderr="")
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: result
        self.assertEqual(repo.pool_status("tank"), "status text")


class TestDatasetBlockProperties(unittest.TestCase):
    """dataset_block_properties parses the recursive zfs get walk."""

    def _repo(self, stdout):
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: result
        return repo

    def test_parses_rows(self):
        stdout = (
            "fivebays\trecordsize\t1M\tlocal\n"
            "fivebays\tvolblocksize\t-\t-\n"
            "fivebays/proxmox\trecordsize\t128K\tinherited from fivebays\n"
            "fivebays/proxmox/vm-201-disk-0\tvolblocksize\t16K\t-\n"
        )
        rows = self._repo(stdout).dataset_block_properties("fivebays")
        self.assertEqual(
            rows,
            [
                DatasetBlockRow("fivebays", "recordsize", "1M", "local"),
                DatasetBlockRow("fivebays", "volblocksize", "-", "-"),
                DatasetBlockRow(
                    "fivebays/proxmox", "recordsize", "128K", "inherited from fivebays"
                ),
                DatasetBlockRow("fivebays/proxmox/vm-201-disk-0", "volblocksize", "16K", "-"),
            ],
        )

    def test_command_queries_recordsize_volblocksize_and_volsize(self):
        # The property list is the contract the guest-probe chain depends
        # on (volsize feeds tier-3 matching); lock the argv shape.
        argv_seen = []

        def fake_run(argv, **_kwargs):
            argv_seen.append(argv)
            return subprocess.CompletedProcess(args=argv, returncode=0, stdout="", stderr="")

        repo = ZfsRepository(sudo=False)
        repo._run = fake_run
        repo.dataset_block_properties("fivebays")
        self.assertEqual(len(argv_seen), 1)
        self.assertEqual(
            argv_seen[0],
            [
                "zfs",
                "get",
                "-H",
                "-r",
                "-o",
                "name,property,value,source",
                "-t",
                "filesystem,volume",
                "recordsize,volblocksize,volsize",
                "fivebays",
            ],
        )

    def test_ignores_blank_and_short_lines(self):
        stdout = "\nfivebays\trecordsize\t128K\nnot-enough-columns\n"
        rows = self._repo(stdout).dataset_block_properties("fivebays")
        self.assertEqual(rows, [])

    def test_raises_on_command_failure(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: (_ for _ in ()).throw(
            subprocess.CalledProcessError(1, "zfs get")
        )
        with self.assertRaises(subprocess.CalledProcessError):
            repo.dataset_block_properties("fivebays")


class TestZfsRepositorySudo(unittest.TestCase):
    """sudo=True prefixes commands with 'sudo'."""

    def test_sudo_prefix(self):
        repo = ZfsRepository(sudo=True)
        self.assertEqual(repo._zfs("list"), ["sudo", "zfs", "list"])
        self.assertEqual(repo._zpool("list"), ["sudo", "zpool", "list"])


class TestZfsRepositoryErrors(unittest.TestCase):
    """Read methods propagate subprocess errors to callers."""

    def test_list_pools_raises_on_subprocess_error(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: (_ for _ in ()).throw(
            subprocess.CalledProcessError(1, "zpool list")
        )
        with self.assertRaises(subprocess.CalledProcessError):
            repo.list_pools()


class TestPoolStatusErrors(unittest.TestCase):
    """pool_status_errors parses zpool status output."""

    def _repo(self, stdout):
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: result
        return repo

    def _status_no_errors(self):
        return (
            "  pool: tank\n"
            " state: ONLINE\n"
            "config:\n"
            "\tNAME        STATE     READ WRITE CKSUM\n"
            "\ttank        ONLINE       0     0     0\n"
            "\t  mirror-0  ONLINE       0     0     0\n"
            "\t    sda     ONLINE       0     0     0\n"
            "\t    sdb     ONLINE       0     0     0\n"
            "\n"
            "errors: No known data errors\n"
        )

    def test_no_errors(self):
        repo = self._repo(self._status_no_errors())
        errors = repo.pool_status_errors("tank")
        self.assertFalse(errors["has_errors"])
        self.assertEqual(errors["errors_summary"], "No known data errors")
        self.assertEqual(errors["data_errors"], [])
        self.assertEqual(errors["vdev_errors"], [])

    def test_permanent_data_errors(self):
        stdout = (
            "  pool: tank\n"
            " state: ONLINE\n"
            "config:\n"
            "\tNAME        STATE     READ WRITE CKSUM\n"
            "\ttank        ONLINE       0     0     0\n"
            "\n"
            "errors: Permanent errors have been detected in the following files:\n"
            "\ttank/data/file1\n"
            "\ttank/data/file2\n"
        )
        repo = self._repo(stdout)
        errors = repo.pool_status_errors("tank")
        self.assertTrue(errors["has_errors"])
        self.assertIn("Permanent errors", errors["errors_summary"])
        self.assertEqual(
            errors["data_errors"],
            ["tank/data/file1", "tank/data/file2"],
        )

    def test_vdev_errors(self):
        stdout = (
            "  pool: tank\n"
            " state: DEGRADED\n"
            "config:\n"
            "\tNAME        STATE     READ WRITE CKSUM\n"
            "\ttank        DEGRADED     0     0     0\n"
            "\t  sda       ONLINE       0     0     0\n"
            "\t  sdb       DEGRADED     0     0   123\n"
        )
        repo = self._repo(stdout)
        errors = repo.pool_status_errors("tank")
        self.assertTrue(errors["has_errors"])
        self.assertEqual(len(errors["vdev_errors"]), 1)
        self.assertEqual(errors["vdev_errors"][0]["name"], "sdb")
        self.assertEqual(errors["vdev_errors"][0]["cksum"], 123)
        self.assertIn("sdb (cksum=123)", errors["errors_summary"])

    def test_vdev_multiple_counters(self):
        stdout = (
            "  pool: tank\n"
            " state: ONLINE\n"
            "config:\n"
            "\tNAME        STATE     READ WRITE CKSUM\n"
            "\ttank        ONLINE       0     0     0\n"
            "\t  sda       ONLINE       5     3     0\n"
            "\n"
            "errors: No known data errors\n"
        )
        repo = self._repo(stdout)
        errors = repo.pool_status_errors("tank")
        self.assertTrue(errors["has_errors"])
        self.assertEqual(errors["vdev_errors"][0]["read"], 5)
        self.assertEqual(errors["vdev_errors"][0]["write"], 3)
        self.assertIn("read=5", errors["errors_summary"])
        self.assertIn("write=3", errors["errors_summary"])

    def test_empty_status(self):
        repo = self._repo("")
        errors = repo.pool_status_errors("tank")
        self.assertFalse(errors["has_errors"])
        self.assertEqual(errors["errors_summary"], "status unavailable")


class TestListImportablePoolNames(unittest.TestCase):
    """list_importable_pool_names parses `zpool import` output."""

    def _repo(self, stdout):
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: result
        return repo

    def test_parses_single_importable_pool(self):
        stdout = (
            "   pool: tank\n"
            "     id: 1234567890\n"
            "  state: ONLINE\n"
            " config:\n"
            "\ttank        ONLINE       0     0     0\n"
            "\t  sda       ONLINE       0     0     0\n"
        )
        repo = self._repo(stdout)
        self.assertEqual(repo.list_importable_pool_names(), {"tank"})

    def test_parses_multiple_importable_pools(self):
        stdout = (
            "   pool: tank\n"
            "     id: 1\n"
            "  state: ONLINE\n"
            " config:\n"
            "\ttank        ONLINE       0     0     0\n"
            "   pool: archive\n"
            "     id: 2\n"
            "  state: ONLINE\n"
            " config:\n"
            "\tarchive     ONLINE       0     0     0\n"
        )
        repo = self._repo(stdout)
        self.assertEqual(repo.list_importable_pool_names(), {"tank", "archive"})

    def test_filters_zvol_backed_pools(self):
        stdout = (
            "   pool: nested\n"
            "     id: 1\n"
            "  state: ONLINE\n"
            " config:\n"
            "\tnested      ONLINE       0     0     0\n"
            "\t  zd0       ONLINE       0     0     0\n"
            "   pool: normal\n"
            "     id: 2\n"
            "  state: ONLINE\n"
            " config:\n"
            "\tnormal      ONLINE       0     0     0\n"
            "\t  sda       ONLINE       0     0     0\n"
        )
        repo = self._repo(stdout)
        self.assertEqual(repo.list_importable_pool_names(), {"normal"})

    def test_empty_output_returns_empty_set(self):
        repo = self._repo("")
        self.assertEqual(repo.list_importable_pool_names(), set())


class TestListImportablePoolDevices(unittest.TestCase):
    """list_importable_pool_devices returns leaf device paths per pool."""

    def _repo(self, stdout):
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: result
        return repo

    def test_stripe_pool_returns_leaf_device(self):
        stdout = (
            "   pool: tank\n"
            "     id: 1\n"
            "  state: ONLINE\n"
            " config:\n"
            "\ttank        ONLINE       0     0     0\n"
            "\t  sda       ONLINE       0     0     0\n"
        )
        self.assertEqual(self._repo(stdout).list_importable_pool_devices(), {"tank": ["sda"]})

    def test_mirror_group_header_is_not_a_leaf(self):
        stdout = (
            "   pool: tank\n"
            "     id: 1\n"
            "  state: ONLINE\n"
            " config:\n"
            "\ttank        ONLINE       0     0     0\n"
            "\t  mirror-0  ONLINE       0     0     0\n"
            "\t    sda     ONLINE       0     0     0\n"
            "\t    sdb     ONLINE       0     0     0\n"
        )
        self.assertEqual(
            self._repo(stdout).list_importable_pool_devices(), {"tank": ["sda", "sdb"]}
        )

    def test_raidz_with_spares_lists_spare_leaf(self):
        stdout = (
            "   pool: rz\n"
            "     id: 2\n"
            "  state: ONLINE\n"
            " config:\n"
            "\trz          ONLINE       0     0     0\n"
            "\t  raidz2-0  ONLINE       0     0     0\n"
            "\t    sda     ONLINE       0     0     0\n"
            "\t    sdb     ONLINE       0     0     0\n"
            "\t    sdc     ONLINE       0     0     0\n"
            "\t    sdd     ONLINE       0     0     0\n"
            "\tspares\n"
            "\t  sde       AVAIL\n"
        )
        self.assertEqual(
            self._repo(stdout).list_importable_pool_devices(),
            {"rz": ["sda", "sdb", "sdc", "sdd", "sde"]},
        )

    def test_zvol_backed_pool_excluded(self):
        stdout = (
            "   pool: nested\n"
            "     id: 1\n"
            "  state: ONLINE\n"
            " config:\n"
            "\tnested      ONLINE       0     0     0\n"
            "\t  zd0       ONLINE       0     0     0\n"
            "   pool: normal\n"
            "     id: 2\n"
            "  state: ONLINE\n"
            " config:\n"
            "\tnormal      ONLINE       0     0     0\n"
            "\t  sda       ONLINE       0     0     0\n"
        )
        repo = self._repo(stdout)
        self.assertEqual(repo.list_importable_pool_devices(), {"normal": ["sda"]})
        self.assertEqual(repo.list_importable_pool_names(), {"normal"})

    def test_pool_without_config_section_has_empty_path_list(self):
        stdout = (
            "   pool: tank\n"
            "     id: 1\n"
            "  state: ONLINE\n"
            " config:\n"
            "\ttank        ONLINE       0     0     0\n"
            "   pool: archive\n"
            "     id: 2\n"
            "  state: ONLINE\n"
        )
        self.assertEqual(
            self._repo(stdout).list_importable_pool_devices(),
            {"tank": [], "archive": []},
        )

    def test_empty_output_returns_empty_dict(self):
        self.assertEqual(self._repo("").list_importable_pool_devices(), {})


class TestBuildCreatePoolCommand(unittest.TestCase):
    """build_create_pool_command produces exact, validated zpool create argv."""

    def test_stripe_has_no_topology_keyword(self):
        cmd = build_create_pool_command("tank", "stripe", ["/dev/disk/by-id/ata-X"])
        golden.check(self, cmd)

    def test_mirror_places_keyword_before_paths(self):
        paths = ["/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y"]
        cmd = build_create_pool_command("tank", "mirror", paths)
        golden.check(self, cmd)

    def test_raidz2_with_ashift_and_profile_options(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b", "c", "d")]
        options = [("recordsize", "1M"), ("compression", "zstd")]
        cmd = build_create_pool_command("backup", "raidz2", paths, ashift=12, options=options)
        golden.check(self, cmd)

    def test_pool_options_emit_curated_dash_o_flags(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b")]
        cmd = build_create_pool_command(
            "backup",
            "mirror",
            paths,
            ashift=12,
            options=[("recordsize", "1M")],
            pool_options=[("autotrim", "on"), ("failmode", "continue")],
        )
        golden.check(self, cmd)

    def test_rejects_unknown_pool_property(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b")]
        with self.assertRaises(ValueError):
            build_create_pool_command("tank", "mirror", paths, pool_options=[("dedupditto", "1")])

    def test_rejects_bad_pool_property_value(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b")]
        with self.assertRaises(ValueError):
            build_create_pool_command("tank", "mirror", paths, pool_options=[("autotrim", "1")])

    def test_defaults_emit_no_ashift_or_options(self):
        paths = ["/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y"]
        cmd = build_create_pool_command("tank", "mirror", paths, ashift=None, options=None)
        golden.check(self, cmd)

    def test_rejects_unknown_topology(self):
        with self.assertRaises(ValueError):
            build_create_pool_command("tank", "draid", ["/dev/disk/by-id/ata-X"])

    def test_raid10_emits_consecutive_mirror_pairs(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b", "c", "d")]
        cmd = build_create_pool_command("tank", "raid10", paths)
        golden.check(self, cmd)

    def test_raid10_preserves_ashift_and_profile_options(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b", "c", "d", "e", "f")]
        options = [("compression", "zstd")]
        cmd = build_create_pool_command("tank", "raid10", paths, ashift=12, options=options)
        golden.check(self, cmd)

    def test_raid10_rejects_below_minimum_and_odd_counts(self):
        for disks in (2, 3, 5):
            paths = [f"/dev/disk/by-id/ata-{d}" for d in "abcdef"[:disks]]
            with self.subTest(disks=disks):
                with self.assertRaises(ValueError):
                    build_create_pool_command("tank", "raid10", paths)

    def test_rejects_too_few_disks(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b", "c", "d")]
        with self.assertRaises(ValueError):
            build_create_pool_command("tank", "raidz3", paths)

    def test_rejects_non_by_id_path(self):
        with self.assertRaises(ValueError):
            build_create_pool_command("tank", "stripe", ["/dev/sda"])

    def test_rejects_out_of_range_ashift(self):
        for ashift in (8, 17):
            with self.assertRaisesRegex(ValueError, "pool blocksize"):
                build_create_pool_command(
                    "tank", "stripe", ["/dev/disk/by-id/ata-X"], ashift=ashift
                )

    def test_rejects_empty_pool_name(self):
        with self.assertRaises(ValueError):
            build_create_pool_command("", "stripe", ["/dev/disk/by-id/ata-X"])

    def test_rejects_invalid_option_property(self):
        with self.assertRaises(ValueError):
            build_create_pool_command(
                "tank",
                "stripe",
                ["/dev/disk/by-id/ata-X"],
                options=[("recordsize=evil", "1M")],
            )


class TestCreatePoolExecution(unittest.TestCase):
    """create_pool_dry_run and create_pool execute built argv via _run."""

    def _recording_repo(self, rc=0, stdout="", stderr="", sudo=False):
        calls = []
        result = subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)
        repo = ZfsRepository(sudo=sudo)

        def _run(cmd, **kwargs):
            calls.append((list(cmd), kwargs))
            return result

        repo._run = _run
        return repo, calls

    def test_dry_run_injects_n_after_create(self):
        repo, calls = self._recording_repo(rc=0, stdout="would create 'tank'")
        rc, output = repo.create_pool_dry_run(["zpool", "create", "tank", "/dev/disk/by-id/ata-X"])
        self.assertEqual(calls[0][0], ["zpool", "create", "-n", "tank", "/dev/disk/by-id/ata-X"])
        self.assertEqual((rc, output), (0, "would create 'tank'"))

    def test_dry_run_failure_returns_stderr_when_stdout_empty(self):
        repo, _ = self._recording_repo(rc=1, stdout="", stderr="invalid vdev specification")
        rc, output = repo.create_pool_dry_run(["zpool", "create", "tank", "/dev/disk/by-id/ata-X"])
        self.assertEqual((rc, output), (1, "invalid vdev specification"))

    def test_create_pool_returns_true_on_success(self):
        repo, calls = self._recording_repo(rc=0)
        cmd = build_create_pool_command("tank", "stripe", ["/dev/disk/by-id/ata-X"])
        self.assertTrue(repo.create_pool(cmd))
        self.assertEqual(calls[0][0], cmd)

    def test_create_pool_returns_false_and_logs_warning_on_failure(self):
        repo, _ = self._recording_repo(rc=1, stderr="device busy")
        cmd = build_create_pool_command("tank", "stripe", ["/dev/disk/by-id/ata-X"])
        with capture_logs() as logs:
            self.assertFalse(repo.create_pool(cmd))
        self.assertTrue(any("zpool create failed" in e for e in logs))

    def test_sudo_repository_prefixes_sudo(self):
        repo, calls = self._recording_repo(rc=0, sudo=True)
        repo.create_pool_dry_run(["zpool", "create", "tank", "/dev/disk/by-id/ata-X"])
        self.assertEqual(calls[0][0][:3], ["sudo", "zpool", "create"])

    def test_rejects_non_create_command(self):
        repo, _ = self._recording_repo()
        with self.assertRaises(ValueError):
            repo.create_pool_dry_run(["zpool", "list"])
        with self.assertRaises(ValueError):
            repo.create_pool(["zpool", "list"])


class TestBuildAddVdevCommand(unittest.TestCase):
    """build_add_vdev_command produces exact, validated zpool add argv."""

    def test_stripe_data_vdev_has_no_keyword(self):
        cmd = build_add_vdev_command("tank", "stripe", ["/dev/disk/by-id/ata-X"])
        golden.check(self, cmd)

    def test_mirror_data_vdev_places_keyword_before_paths(self):
        paths = ["/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y"]
        cmd = build_add_vdev_command("tank", "mirror", paths)
        golden.check(self, cmd)

    def test_raidz2_data_vdev(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b", "c", "d")]
        cmd = build_add_vdev_command("tank", "raidz2", paths)
        golden.check(self, cmd)

    def test_cache_single_disk_has_no_keyword(self):
        cmd = build_add_vdev_command("tank", "stripe", ["/dev/disk/by-id/ata-X"], kind="cache")
        golden.check(self, cmd)

    def test_cache_multiple_disks_are_not_mirrored(self):
        paths = ["/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y"]
        cmd = build_add_vdev_command("tank", "stripe", paths, kind="cache")
        golden.check(self, cmd)

    def test_log_mirror_places_keyword_after_kind(self):
        paths = ["/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y"]
        cmd = build_add_vdev_command("tank", "mirror", paths, kind="log")
        golden.check(self, cmd)

    def test_special_mirror_places_keyword_after_kind(self):
        paths = ["/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y"]
        cmd = build_add_vdev_command("tank", "mirror", paths, kind="special")
        golden.check(self, cmd)

    def test_log_single_disk_has_no_keyword(self):
        cmd = build_add_vdev_command("tank", "stripe", ["/dev/disk/by-id/ata-X"], kind="log")
        golden.check(self, cmd)

    def test_rejects_unknown_kind(self):
        with self.assertRaises(ValueError):
            build_add_vdev_command("tank", "stripe", ["/dev/disk/by-id/ata-X"], kind="dedup")

    def test_raid10_rejected_for_vdev_add(self):
        # RAID10 is create-wizard only; an existing pool grows toward it one
        # mirror vdev at a time, so `zpool add` must not accept it.
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b", "c", "d")]
        with self.assertRaises(ValueError):
            build_add_vdev_command("tank", "raid10", paths)

    def test_rejects_mirror_cache_vdev(self):
        paths = ["/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y"]
        with self.assertRaises(ValueError):
            build_add_vdev_command("tank", "mirror", paths, kind="cache")

    def test_rejects_raidz_as_infra_topology(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b", "c")]
        with self.assertRaises(ValueError):
            build_add_vdev_command("tank", "raidz1", paths, kind="log")

    def test_rejects_too_few_data_vdev_disks(self):
        paths = [f"/dev/disk/by-id/ata-{d}" for d in ("a", "b", "c", "d")]
        with self.assertRaises(ValueError):
            build_add_vdev_command("tank", "raidz3", paths)

    def test_rejects_infra_mirror_with_one_disk(self):
        with self.assertRaises(ValueError):
            build_add_vdev_command("tank", "mirror", ["/dev/disk/by-id/ata-X"], kind="special")

    def test_rejects_non_by_id_path(self):
        with self.assertRaises(ValueError):
            build_add_vdev_command("tank", "stripe", ["/dev/sda"])

    def test_rejects_empty_pool_name(self):
        with self.assertRaises(ValueError):
            build_add_vdev_command("", "stripe", ["/dev/disk/by-id/ata-X"])


class TestBuildAttachCommand(unittest.TestCase):
    """build_attach_command produces exact, validated zpool attach argv."""

    def test_stripe_to_mirror_attach(self):
        cmd = build_attach_command("tank", "/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y")
        golden.check(self, cmd)

    def test_raidz_expansion_targets_vdev_group_name(self):
        cmd = build_attach_command("tank", "raidz2-0", "/dev/disk/by-id/ata-Z")
        golden.check(self, cmd)

    def test_accepts_mirror_vdev_group_name(self):
        cmd = build_attach_command("tank", "mirror-0", "/dev/disk/by-id/ata-Z")
        golden.check(self, cmd)

    def test_rejects_stripe_vdev_group_name(self):
        with self.assertRaises(ValueError):
            build_attach_command("tank", "stripe-0", "/dev/disk/by-id/ata-Z")

    def test_rejects_vdev_name_without_index(self):
        with self.assertRaises(ValueError):
            build_attach_command("tank", "raidz2", "/dev/disk/by-id/ata-Z")

    def test_rejects_vdev_name_with_non_numeric_index(self):
        with self.assertRaises(ValueError):
            build_attach_command("tank", "mirror-x", "/dev/disk/by-id/ata-Z")

    def test_rejects_replacing_vdev_group_name(self):
        with self.assertRaises(ValueError):
            build_attach_command("tank", "replacing-0", "/dev/disk/by-id/ata-Z")

    def test_rejects_non_by_id_target(self):
        with self.assertRaises(ValueError):
            build_attach_command("tank", "sda", "/dev/disk/by-id/ata-Z")

    def test_rejects_non_by_id_new_disk(self):
        with self.assertRaises(ValueError):
            build_attach_command("tank", "/dev/disk/by-id/ata-X", "/dev/sdb")

    def test_rejects_empty_pool_name(self):
        with self.assertRaises(ValueError):
            build_attach_command("", "/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y")


class TestBuildReplaceCommand(unittest.TestCase):
    """build_replace_command produces exact, validated zpool replace argv."""

    def test_exact_argv(self):
        cmd = build_replace_command("tank", "/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y")
        golden.check(self, cmd)

    def test_rejects_non_by_id_source(self):
        with self.assertRaises(ValueError):
            build_replace_command("tank", "/dev/sda", "/dev/disk/by-id/ata-Y")

    def test_rejects_non_by_id_replacement(self):
        with self.assertRaises(ValueError):
            build_replace_command("tank", "/dev/disk/by-id/ata-X", "/dev/sdb")

    def test_rejects_empty_pool_name(self):
        with self.assertRaises(ValueError):
            build_replace_command("", "/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y")


class TestBuildDetachCommand(unittest.TestCase):
    """build_detach_command produces exact, validated zpool detach argv."""

    def test_exact_argv(self):
        cmd = build_detach_command("tank", "/dev/disk/by-id/ata-X")
        golden.check(self, cmd)

    def test_rejects_non_by_id_member(self):
        with self.assertRaises(ValueError):
            build_detach_command("tank", "/dev/sda")

    def test_rejects_empty_pool_name(self):
        with self.assertRaises(ValueError):
            build_detach_command("", "/dev/disk/by-id/ata-X")


class TestBuildPoolSetCommand(unittest.TestCase):
    """build_pool_set_command produces exact, validated zpool set argv."""

    def test_exact_argv(self):
        cmd = build_pool_set_command("tank", "comment", "offsite copy")
        golden.check(self, cmd)

    def test_argv_with_containing_spaces_value(self):
        cmd = build_pool_set_command("tank", "compatibility", "grand-legacy")
        golden.check(self, cmd)

    def test_rejects_empty_pool(self):
        with self.assertRaises(ValueError):
            build_pool_set_command("", "comment", "x")

    def test_rejects_invalid_property_name(self):
        for prop in ("", "com=ment", "com ment"):
            with self.assertRaises(ValueError):
                build_pool_set_command("tank", prop, "x")

    def test_rejects_empty_value(self):
        with self.assertRaises(ValueError):
            build_pool_set_command("tank", "comment", "")


class TestBuildHoldsCommands(unittest.TestCase):
    """The holds builders source zfsreapplyholds and run it with no_lock=Y
    (the migration executor already holds the pool write lock)."""

    def _script_body(self, cmd):
        self.assertEqual(cmd[0:2], ["bash", "-c"])
        body = cmd[2]
        self.assertIn("source", body)
        self.assertIn("zfsreapplyholds", body)
        return body

    def test_capture_command(self):
        body = self._script_body(build_capture_holds_command("tank", "/tmp/holds.tsv"))
        self.assertIn("reapplyholds_capture tank /tmp/holds.tsv Y", body)

    def test_capture_command_quotes_paths_with_spaces(self):
        body = self._script_body(build_capture_holds_command("tank", "/tmp/my holds/tank.tsv"))
        self.assertIn("reapplyholds_capture tank '/tmp/my holds/tank.tsv' Y", body)

    def test_capture_rejects_empty_args(self):
        with self.assertRaises(ValueError):
            build_capture_holds_command("", "/tmp/holds.tsv")
        with self.assertRaises(ValueError):
            build_capture_holds_command("tank", "")

    def test_release_command(self):
        body = self._script_body(build_release_holds_command("tank"))
        self.assertIn("reapplyholds_release tank N Y", body)

    def test_release_rejects_empty_pool(self):
        with self.assertRaises(ValueError):
            build_release_holds_command("")

    def test_apply_command(self):
        body = self._script_body(build_apply_holds_command("tank", "/tmp/holds.tsv"))
        self.assertIn("reapplyholds_apply tank /tmp/holds.tsv N Y", body)

    def test_apply_rejects_empty_args(self):
        with self.assertRaises(ValueError):
            build_apply_holds_command("", "/tmp/holds.tsv")
        with self.assertRaises(ValueError):
            build_apply_holds_command("tank", "")


class TestBuildMigrationSendReceiveFromSnap(unittest.TestCase):
    """from_snap turns the migration copy step into the cutover catch-up
    incremental (zfs send -Rw -I @from @to)."""

    def _normalized(self, argv):
        # The sourced script path is resolved from this checkout's absolute
        # location; normalize it (and its quoting) so the goldens stay
        # machine-independent.
        return [argv[0], argv[1], normalize_repo_root(argv[2])]

    def test_from_snap_assignment_emitted(self):
        argv = build_migration_send_receive_command(
            "temp/proxmox", "temp_mig/proxmox", "migrate-x-cutover", from_snap="migrate-x"
        )
        golden.check(self, self._normalized(argv))

    def test_from_snap_with_rate_limit(self):
        argv = build_migration_send_receive_command(
            "temp/proxmox",
            "temp_mig/proxmox",
            "migrate-x-cutover",
            rate_limit="100m",
            from_snap="migrate-x",
        )
        golden.check(
            self, self._normalized(argv), name="TestBuildMigrationSendReceiveFromSnap.rate_limit"
        )

    def test_from_snap_omitted_when_empty(self):
        argv = build_migration_send_receive_command("temp/proxmox", "temp_mig/proxmox", "migrate-x")
        self.assertNotIn("fromsnap", argv[2])

    def test_invalid_from_snap_rejected(self):
        for bad in ("a@b", "a/b"):
            with self.assertRaises(ValueError):
                build_migration_send_receive_command(
                    "temp/proxmox", "temp_mig/proxmox", "migrate-x-cutover", from_snap=bad
                )

    def test_invalid_rate_limit_rejected_by_pacer_grammar(self):
        for bad in ("fast", "10x", "1.5m", "-5m", "100 mb", "100KiBx"):
            with self.assertRaises(ValueError):
                build_migration_send_receive_command(
                    "temp/proxmox", "temp_mig/proxmox", "migrate-x-cutover", rate_limit=bad
                )


class TestValidRateLimit(unittest.TestCase):
    """valid_rate_limit mirrors the grammar lib/pace_stream.py parses."""

    def test_accepts_pacer_grammar(self):
        for text in ("", "100", "100k", "25M", "2g", "1T", "1P", "64KiB", "100mib", "3Tb"):
            self.assertTrue(valid_rate_limit(text), text)

    def test_rejects_non_grammar(self):
        for text in ("abc", "10x", "1.5m", "-5m", "100 mb", "100KiBx", "k", "i"):
            self.assertFalse(valid_rate_limit(text), text)

    def test_rejects_zero_rates(self):
        # Zero passes the shape of the grammar but cannot be paced — the
        # pacer divides by the rate — so the validator refuses it too.
        for text in ("0", "00", "0k", "0m", "0KiB", "000G"):
            self.assertFalse(valid_rate_limit(text), text)


class TestParseRateLimit(unittest.TestCase):
    """parse_rate_limit turns pacer-grammar rates into bytes/second.

    None means unlimited (empty) or outside the grammar — the Performance
    tab's % of cap renders neither."""

    def test_parses_pacer_grammar_to_bytes(self):
        for text, bps in (
            ("100", 100),
            ("100k", 100 * 1024),
            ("25M", 25 * 1024**2),
            ("64KiB", 64 * 1024),
            ("2g", 2 * 1024**3),
            ("3Tb", 3 * 1024**4),
        ):
            self.assertEqual(parse_rate_limit(text), bps, text)

    def test_empty_and_invalid_are_none(self):
        self.assertIsNone(parse_rate_limit(""))
        for text in ("abc", "10x", "1.5m", "-5m", "100 mb"):
            self.assertIsNone(parse_rate_limit(text), text)


class TestEffectiveTransferRate(unittest.TestCase):
    """effective_transfer_rate delegates to the shared lib resolver, injectably."""

    def _enclosure(self, enclosure_id, pools):
        from enclosure_inventory import EnclosureInfo

        return EnclosureInfo(
            id=enclosure_id,
            kind="usb",
            location=f"usb2/2-{enclosure_id[:1]}",
            members=[f"sd{enclosure_id[:1]}"],
            pools=list(pools),
        )

    def _inventory(self, enclosures):
        class _FakeInventory:
            def discover(self):
                return list(enclosures)

        return _FakeInventory()

    def _config(self, **by_id):
        return {"enclosures": by_id}

    def test_min_of_activity_and_touching_caps(self):
        fivebays = self._enclosure("aaa", ["fivebays"])
        offsite_box = self._enclosure("bbb", ["offsite"])
        repo = ZfsRepository(enclosure_inventory=self._inventory([fivebays, offsite_box]))
        config = self._config(aaa={"max_rate": "60M"}, bbb={"max_rate": "200M"})
        with patch("config_core.load_config", return_value=config):
            self.assertEqual(repo.effective_transfer_rate(["fivebays", "offsite"], "100M"), "60M")

    def test_untouched_and_uncapped_enclosures_leave_activity_unchanged(self):
        fivebays = self._enclosure("aaa", ["fivebays"])
        other = self._enclosure("bbb", ["offsite"])
        repo = ZfsRepository(enclosure_inventory=self._inventory([fivebays, other]))
        config = self._config(aaa={"max_rate": ""}, bbb={"max_rate": "5M"})
        with patch("config_core.load_config", return_value=config):
            self.assertEqual(repo.effective_transfer_rate(["fivebays"], "100M"), "100M")

    def test_no_constraints_is_unlimited(self):
        repo = ZfsRepository(enclosure_inventory=self._inventory([]))
        with patch("config_core.load_config", return_value=self._config()):
            self.assertEqual(repo.effective_transfer_rate(["tank"], ""), "")

    def test_resolver_failure_fails_open_to_activity_rate_with_warn(self):
        class _ExplodingInventory:
            def discover(self):
                raise RuntimeError("scan died")

        repo = ZfsRepository(enclosure_inventory=_ExplodingInventory())
        with patch("config_core.load_config", return_value=self._config()):
            with capture_logs() as logs:
                self.assertEqual(repo.effective_transfer_rate(["tank"], "100M"), "100M")
        self.assertTrue(any("enclosure rate resolution failed" in msg for msg in logs))

    def test_matches_the_shared_lib_resolver(self):
        fivebays = self._enclosure("aaa", ["fivebays"])
        inventory = self._inventory([fivebays])
        config = self._config(aaa={"max_rate": "60M"})
        repo = ZfsRepository(enclosure_inventory=inventory)
        with patch("config_core.load_config", return_value=config):
            via_repo = repo.effective_transfer_rate(["fivebays"], "100M")
        via_lib = _enclosure_rate_module().effective_rate(
            ["fivebays"], "100M", inventory=inventory, config=config
        )
        self.assertEqual(via_repo, via_lib, "60M")

    def test_lazy_inventory_construction_reuses_the_repository(self):
        constructed = []

        class _FakeInventoryClass:
            def __init__(self, zfs_repository=None):
                constructed.append(zfs_repository)

            def discover(self):
                return [fivebays]

        fivebays = self._enclosure("aaa", ["fivebays"])
        repo = ZfsRepository()
        with patch("enclosure_inventory.EnclosureInventory", _FakeInventoryClass):
            with patch(
                "config_core.load_config", return_value=self._config(aaa={"max_rate": "60M"})
            ):
                self.assertEqual(repo.effective_transfer_rate(["fivebays"], "100M"), "60M")
        self.assertEqual(constructed, [repo])
        # The inventory is cached, not rebuilt per call.
        with patch("enclosure_inventory.EnclosureInventory", _FakeInventoryClass):
            with patch(
                "config_core.load_config", return_value=self._config(aaa={"max_rate": "60M"})
            ):
                repo.effective_transfer_rate(["fivebays"], "100M")
        self.assertEqual(len(constructed), 1)


class TestRunPoolCommand(unittest.TestCase):
    """run_pool_command executes pre-built growth argv via _run."""

    def _recording_repo(self, rc=0, stdout="", stderr="", sudo=False):
        calls = []
        result = subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)
        repo = ZfsRepository(sudo=sudo)

        def _run(cmd, **kwargs):
            calls.append((list(cmd), kwargs))
            return result

        repo._run = _run
        return repo, calls

    def test_returns_true_and_passes_argv_verbatim(self):
        repo, calls = self._recording_repo(rc=0)
        cmd = build_attach_command("tank", "raidz2-0", "/dev/disk/by-id/ata-Z")
        self.assertTrue(repo.run_pool_command(cmd))
        self.assertEqual(calls[0][0], cmd)

    def test_returns_false_and_logs_warning_on_failure(self):
        repo, _ = self._recording_repo(rc=1, stderr="device busy")
        cmd = build_detach_command("tank", "/dev/disk/by-id/ata-X")
        with capture_logs() as logs:
            self.assertFalse(repo.run_pool_command(cmd))
        self.assertTrue(any("zpool detach failed" in e for e in logs))

    def test_sudo_repository_prefixes_sudo(self):
        repo, calls = self._recording_repo(rc=0, sudo=True)
        cmd = build_replace_command("tank", "/dev/disk/by-id/ata-X", "/dev/disk/by-id/ata-Y")
        self.assertTrue(repo.run_pool_command(cmd))
        self.assertEqual(calls[0][0][:3], ["sudo", "zpool", "replace"])

    def test_rejects_non_growth_commands(self):
        repo, _ = self._recording_repo()
        for cmd in (
            ["zpool", "list"],
            ["zfs", "set", "recordsize=1M", "tank/data"],
            ["zpool", "create", "tank", "/dev/disk/by-id/ata-X"],
        ):
            with self.assertRaises(ValueError):
                repo.run_pool_command(cmd)


class TestImportablePoolCache(unittest.TestCase):
    """ImportablePoolCache refreshes in the background and honours TTL."""

    def _repo(self, names):
        repo = MagicMock()
        repo.list_importable_pool_names.return_value = set(names)
        return repo

    def test_first_call_returns_empty_and_triggers_refresh(self):
        repo = self._repo(["tank"])
        cache = ImportablePoolCache(repo, ttl_seconds=60.0)
        result = cache.get()
        self.assertEqual(result, set())
        # Give the daemon thread time to finish.
        time.sleep(0.05)
        repo.list_importable_pool_names.assert_called_once()
        self.assertEqual(cache.get(), {"tank"})

    def test_second_call_within_ttl_returns_cached_value(self):
        repo = self._repo(["tank"])
        cache = ImportablePoolCache(repo, ttl_seconds=60.0)
        cache.get()
        time.sleep(0.05)
        self.assertEqual(cache.get(), {"tank"})
        repo.list_importable_pool_names.assert_called_once()

    def test_callback_invoked_after_refresh(self):
        repo = self._repo(["tank"])
        callback = MagicMock()
        cache = ImportablePoolCache(repo, ttl_seconds=60.0)
        cache.get(callback=callback)
        time.sleep(0.05)
        callback.assert_called_once()

    def test_invalidate_forces_new_refresh(self):
        repo = self._repo(["tank"])
        cache = ImportablePoolCache(repo, ttl_seconds=60.0)
        cache.get()
        time.sleep(0.05)
        repo.list_importable_pool_names.reset_mock()

        cache.invalidate()
        cache.get()
        time.sleep(0.05)
        repo.list_importable_pool_names.assert_called_once()


class TestScrubCommandsLogDebug(unittest.TestCase):
    """ZfsRepository scrub methods must log the command at DEBUG level."""

    def _mock_run(self):
        """Return a mock subprocess.run that reports success."""
        mock = MagicMock()
        mock.return_value.returncode = 0
        return mock

    def _assert_scrub_log(self, logs, expected_cmd):
        """Assert at least one captured log contains the expected DEBUG text."""
        needle = f"DEBUG: issuing zpool scrub command: {expected_cmd}"
        self.assertTrue(
            any(needle in entry for entry in logs),
            f"Expected log containing '{needle}', got: {logs}",
        )

    def test_start_scrub_logs_debug(self):
        with patch("zfs_repository.subprocess.run", self._mock_run()) as mock_run:
            with capture_logs() as logs:
                repo = ZfsRepository()
                self.assertTrue(repo.start_scrub("tank"))
        mock_run.assert_called_once_with(
            ["zpool", "scrub", "tank"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=None,
        )
        self._assert_scrub_log(logs, "zpool scrub tank")

    def test_pause_scrub_logs_debug(self):
        with patch("zfs_repository.subprocess.run", self._mock_run()) as mock_run:
            with capture_logs() as logs:
                repo = ZfsRepository()
                self.assertTrue(repo.pause_scrub("tank"))
        mock_run.assert_called_once_with(
            ["zpool", "scrub", "-p", "tank"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=None,
        )
        self._assert_scrub_log(logs, "zpool scrub -p tank")

    def test_resume_scrub_logs_debug(self):
        with patch("zfs_repository.subprocess.run", self._mock_run()) as mock_run:
            with capture_logs() as logs:
                repo = ZfsRepository()
                self.assertTrue(repo.resume_scrub("tank"))
        mock_run.assert_called_once_with(
            ["zpool", "scrub", "tank"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=None,
        )
        self._assert_scrub_log(logs, "zpool scrub tank")

    def test_stop_scrub_logs_debug(self):
        with patch("zfs_repository.subprocess.run", self._mock_run()) as mock_run:
            with capture_logs() as logs:
                repo = ZfsRepository()
                self.assertTrue(repo.stop_scrub("tank"))
        mock_run.assert_called_once_with(
            ["zpool", "scrub", "-s", "tank"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=None,
        )
        self._assert_scrub_log(logs, "zpool scrub -s tank")

    def test_sudo_scrub_logs_debug(self):
        with patch("zfs_repository.subprocess.run", self._mock_run()):
            with capture_logs() as logs:
                repo = ZfsRepository(sudo=True)
                repo.start_scrub("tank")
        self._assert_scrub_log(logs, "sudo zpool scrub tank")


class TestIsDatasetEncrypted(unittest.TestCase):
    """is_dataset_encrypted matches a path to its ZFS dataset encryption."""

    def test_encrypted_dataset(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                r"zfs list -H -o name,mountpoint",
                lambda cmd, **kwargs: m._completed("tank/data\t/backups\n"),
            )
            m.set_command_handler(
                r"zfs get -H -o value encryption tank/data",
                lambda cmd, **kwargs: m._completed("aes-256-gcm"),
            )
            self.assertTrue(is_dataset_encrypted("/backups/keys"))

    def test_unencrypted_dataset(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                r"zfs list -H -o name,mountpoint",
                lambda cmd, **kwargs: m._completed("tank/data\t/backups\n"),
            )
            m.set_command_handler(
                r"zfs get -H -o value encryption tank/data",
                lambda cmd, **kwargs: m._completed("-"),
            )
            self.assertFalse(is_dataset_encrypted("/backups/keys"))

    def test_off_encryption_value(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                r"zfs list -H -o name,mountpoint",
                lambda cmd, **kwargs: m._completed("tank/data\t/backups\n"),
            )
            m.set_command_handler(
                r"zfs get -H -o value encryption tank/data",
                lambda cmd, **kwargs: m._completed("off"),
            )
            self.assertFalse(is_dataset_encrypted("/backups/keys"))

    def test_no_dataset(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                r"zfs list -H -o name,mountpoint",
                lambda cmd, **kwargs: m._completed("tank/data\t/other\n"),
            )
            self.assertFalse(is_dataset_encrypted("/backups/keys"))

    def test_zfs_list_failure(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                r"zfs list -H -o name,mountpoint",
                lambda cmd, **kwargs: m._completed("", rc=1),
            )
            self.assertFalse(is_dataset_encrypted("/backups/keys"))

    def test_empty_path(self):
        self.assertFalse(is_dataset_encrypted(""))


class TestZfsRepositoryVersion(unittest.TestCase):
    """version_output returns raw `zfs version` text."""

    def test_version_output_returns_stdout(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout="zfs-2.3.1-1\nzfs-kmod-2.3.1-1\n", stderr=""
        )
        self.assertEqual(repo.version_output(), "zfs-2.3.1-1\nzfs-kmod-2.3.1-1\n")

    def test_version_output_returns_empty_on_failure(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="boom"
        )
        self.assertEqual(repo.version_output(), "")


class TestZfsRepositoryAshift(unittest.TestCase):
    """get_ashift combines `zpool get` and `zdb -C` fallback."""

    def test_configured_ashift_nonzero(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout="12\n", stderr=""
        )
        self.assertEqual(repo.get_ashift("tank"), AshiftInfo("12", 12))

    def test_zero_configured_falls_back_to_zdb(self):
        repo = ZfsRepository(sudo=False)
        calls = []

        def _run(cmd, *args, **kwargs):
            calls.append(" ".join(str(c) for c in cmd))
            if "zpool get" in " ".join(str(c) for c in cmd):
                return subprocess.CompletedProcess(args=[], returncode=0, stdout="0\n")
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout="vdev_tree:\n  ashift: 13\n"
            )

        repo._run = _run
        self.assertEqual(repo.get_ashift("tank"), AshiftInfo("0", 13))

    def test_missing_configured_falls_back_to_zdb(self):
        repo = ZfsRepository(sudo=False)

        def _run(cmd, *args, **kwargs):
            if "zpool get" in " ".join(str(c) for c in cmd):
                return subprocess.CompletedProcess(args=[], returncode=0, stdout="-\n")
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="ashift: 14\n")

        repo._run = _run
        self.assertEqual(repo.get_ashift("tank"), AshiftInfo("-", 14))

    def test_both_sources_fail(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="boom"
        )
        self.assertEqual(repo.get_ashift("tank"), AshiftInfo(None, None))


class TestGetDeviceLabelAshift(unittest.TestCase):
    """get_device_label_ashift parses `zdb -l` output for prior-pool evidence."""

    def _repo(self, returncode=0, stdout=""):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=returncode, stdout=stdout, stderr=""
        )
        return repo

    def test_label_ashift_found(self):
        repo = self._repo(stdout="vdev_tree:\n  ashift: 12\n")
        self.assertEqual(repo.get_device_label_ashift("/dev/sda"), 12)

    def test_max_wins_across_label_copies(self):
        stdout = "label 0\n  ashift: 9\nlabel 1\n  ashift: 13\n"
        repo = self._repo(stdout=stdout)
        self.assertEqual(repo.get_device_label_ashift("/dev/sda"), 13)

    def test_command_failure_returns_none(self):
        repo = self._repo(returncode=1, stdout="boom")
        self.assertIsNone(repo.get_device_label_ashift("/dev/sda"))

    def test_no_labels_returns_none(self):
        repo = self._repo(stdout="failed to unpack label block\n")
        self.assertIsNone(repo.get_device_label_ashift("/dev/sda"))

    def test_invokes_zdb_on_device(self):
        repo = ZfsRepository(sudo=False)
        calls = []
        repo._run = lambda cmd, *a, **k: (
            calls.append(cmd)
            or subprocess.CompletedProcess(args=[], returncode=0, stdout="ashift: 12\n")
        )
        self.assertEqual(repo.get_device_label_ashift("/dev/disk/by-id/ata-X"), 12)
        self.assertEqual(calls[0], ["zdb", "-l", "/dev/disk/by-id/ata-X"])


class TestZfsRepositoryTopology(unittest.TestCase):
    """pool_topology parses `zpool status -P` config into a typed tree."""

    _SAMPLE_STATUS = """\
  pool: fivebays
 state: ONLINE
config:

        NAME                                          STATE     READ WRITE CKSUM
        fivebays                                      ONLINE       0     0     0
          mirror-0                                    ONLINE       0     0     0
            /dev/disk/by-id/wwn-0x5000cca768cace55    ONLINE       0     0     0
            /dev/disk/by-id/wwn-0x5000cca768cace56    ONLINE       0     0     0
        logs
          mirror-1                                    ONLINE       0     0     0
            /dev/disk/by-id/wwn-0x5002538e41234567    ONLINE       0     0     0
        spares
          /dev/disk/by-id/wwn-0x5000cca768cace58      AVAIL
          /dev/disk/by-id/wwn-0x5000cca768cace59      INUSE

errors: No known data errors
"""

    def test_parse_topology_returns_pool_root(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout=self._SAMPLE_STATUS, stderr=""
        )
        topo = repo.pool_topology("fivebays")
        self.assertIsNotNone(topo)
        self.assertEqual(topo.name, "fivebays")
        self.assertEqual(topo.vdev_type, "pool")
        self.assertEqual(topo.state, "ONLINE")
        self.assertEqual(topo.read, 0)

    def test_parse_topology_vdevs_and_disks(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout=self._SAMPLE_STATUS, stderr=""
        )
        topo = repo.pool_topology("fivebays")
        self.assertIsNotNone(topo)
        self.assertEqual(len(topo.children), 3)

        mirror = topo.children[0]
        self.assertEqual(mirror.vdev_type, "mirror")
        self.assertEqual(len(mirror.children), 2)
        self.assertEqual(mirror.children[0].vdev_type, "disk")
        self.assertTrue(mirror.children[0].name.startswith("/dev/disk/by-id"))

        log_group = topo.children[1]
        self.assertEqual(log_group.vdev_type, "log")
        self.assertEqual(len(log_group.children), 1)
        self.assertEqual(log_group.children[0].vdev_type, "mirror")

    def test_parse_topology_hot_spares(self):
        """Spare rows print a bare state with no counters; they must parse.

        `zpool status -P` renders hot spares as `NAME  AVAIL` (or INUSE for
        a shared spare in use) with no READ/WRITE/CKSUM columns, so the row
        grammar has to accept a state without counters — dropping such rows
        silently removed every spare from the topology trees.
        """
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout=self._SAMPLE_STATUS, stderr=""
        )
        topo = repo.pool_topology("fivebays")
        self.assertIsNotNone(topo)
        spares_heading = topo.children[2]
        self.assertEqual(spares_heading.vdev_type, "spare")
        self.assertEqual(len(spares_heading.children), 2)
        avail, inuse = spares_heading.children
        self.assertEqual(avail.name, "/dev/disk/by-id/wwn-0x5000cca768cace58")
        self.assertEqual(avail.vdev_type, "disk")
        self.assertEqual(avail.state, "AVAIL")
        self.assertEqual((avail.read, avail.write, avail.cksum), (0, 0, 0))
        self.assertEqual(inuse.state, "INUSE")
        self.assertEqual((inuse.read, inuse.write, inuse.cksum), (0, 0, 0))

    def test_parse_topology_empty_on_missing_config(self):
        repo = ZfsRepository(sudo=False)
        repo._run = lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout="pool: tank\nstate: ONLINE\n", stderr=""
        )
        self.assertIsNone(repo.pool_topology("tank"))

    def test_parse_topology_static_helper(self):
        root = ZfsRepository._parse_topology(self._SAMPLE_STATUS)
        self.assertIsNotNone(root)
        self.assertEqual(root.name, "fivebays")


class TestLoopDeviceOperations(unittest.TestCase):
    """Loop attach/find/detach and lsblk partition parsing for zvol mounting."""

    def _repo_with(self, returncode=0, stdout="", captured=None):
        repo = ZfsRepository(sudo=True)
        calls = captured if captured is not None else []

        def _run(cmd, check=True, timeout=None):
            calls.append((list(cmd), check))
            return subprocess.CompletedProcess(
                args=cmd, returncode=returncode, stdout=stdout, stderr=""
            )

        repo._run = _run
        return repo

    def test_zvol_device_path(self):
        self.assertEqual(zvol_device_path("tank/vm-100-disk-0"), "/dev/zvol/tank/vm-100-disk-0")

    def test_loop_attach_uses_readonly_partscan(self):
        captured = []
        repo = self._repo_with(stdout="/dev/loop7\n", captured=captured)
        dev = repo.loop_attach("/dev/zvol/tank/vol1")
        self.assertEqual(dev, "/dev/loop7")
        cmd, check = captured[0]
        self.assertEqual(
            cmd,
            [
                "sudo",
                "losetup",
                "--find",
                "--show",
                "--partscan",
                "--read-only",
                "/dev/zvol/tank/vol1",
            ],
        )
        self.assertTrue(check)

    def test_loop_attach_waits_for_udev_settle(self):
        captured = []
        repo = self._repo_with(stdout="/dev/loop7\n", captured=captured)
        repo.loop_attach("/dev/zvol/tank/vol1")
        # Settle runs right after losetup and must not fail the attach.
        self.assertEqual(captured[1], (["sudo", "udevadm", "settle", "--timeout=10"], False))

    def test_loop_attach_survives_udev_settle_failure(self):
        repo = ZfsRepository(sudo=True)

        def _run(cmd, check=True, timeout=None):
            rc = 1 if cmd[1:3] == ["udevadm", "settle"] else 0
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=rc,
                stdout="" if rc else "/dev/loop7\n",
                stderr="",
            )

        repo._run = _run
        self.assertEqual(repo.loop_attach("/dev/zvol/tank/vol1"), "/dev/loop7")

    def test_loop_find_parses_attached_device(self):
        repo = self._repo_with(stdout="/dev/loop3: []: (/dev/zvol/tank/vol1)\n")
        self.assertEqual(repo.loop_find("/dev/zvol/tank/vol1"), "/dev/loop3")

    def test_loop_find_returns_none_when_not_attached(self):
        repo = self._repo_with(stdout="")
        self.assertIsNone(repo.loop_find("/dev/zvol/tank/vol1"))

    def test_loop_find_returns_none_on_error(self):
        repo = self._repo_with(returncode=1, stdout="")
        self.assertIsNone(repo.loop_find("/dev/zvol/tank/vol1"))

    @staticmethod
    def _block_device(minor, major=230):
        """A stat result shaped like block device (major, minor)."""
        return SimpleNamespace(st_mode=stat.S_IFBLK | 0o660, st_rdev=major * 256 + minor)

    def test_block_device_id_reads_a_block_devices_id(self):
        with patch("zfs_repository.os.stat", return_value=self._block_device(16)):
            self.assertEqual(block_device_id("/dev/zd16"), 230 * 256 + 16)

    def test_block_device_id_is_none_for_a_plain_file(self):
        regular = SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_rdev=0)
        with patch("zfs_repository.os.stat", return_value=regular):
            self.assertIsNone(block_device_id("/tmp/image.img"))

    def test_block_device_id_is_none_when_the_path_is_gone(self):
        self.assertIsNone(block_device_id("/dev/does-not-exist"))

    def test_loop_attached_backing_ids_match_by_device_id_not_by_name(self):
        # util-linux 2.40 and later list the RESOLVED device for a backing
        # file attached through a /dev/zvol symlink; older releases list the
        # /dev/zvol path itself. Both must answer for the same volume
        # (measured on a live host: the j31 journey).
        zd16 = self._block_device(16)
        zd432 = self._block_device(432)
        devices = {
            "/dev/zd16": zd16,
            "/dev/zvol/tank/vm-100-disk-0@s1": zd16,
            "/dev/zvol/tank/vm-100-disk-1": zd432,
            "/tmp/image.img": SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_rdev=0),
        }

        def _stat(path):
            if path not in devices:
                raise FileNotFoundError(path)
            return devices[path]

        repo = self._repo_with(
            stdout="/dev/zd16\n\n/dev/zvol/tank/vm-100-disk-1\n\n/tmp/image.img\n\n/dev/zd999\n"
        )
        with patch("zfs_repository.os.stat", side_effect=_stat):
            attached = repo.loop_attached_backing_ids()
            # The snapshot is attached, whoever names it: by zd device or by
            # its /dev/zvol path; the plain file and the vanished device
            # match nothing.
            self.assertEqual(attached, {230 * 256 + 16, 230 * 256 + 432})
            self.assertIn(block_device_id("/dev/zvol/tank/vm-100-disk-0@s1"), attached)
            self.assertIn(block_device_id("/dev/zvol/tank/vm-100-disk-1"), attached)
            self.assertNotIn(block_device_id("/dev/zvol/tank/vm-100-disk-0@s2"), attached)

    def test_loop_attached_backing_ids_empty_when_no_loops(self):
        repo = self._repo_with(stdout="")
        self.assertEqual(repo.loop_attached_backing_ids(), set())

    def test_loop_attached_backing_ids_none_on_error(self):
        repo = self._repo_with(returncode=1, stdout="")
        self.assertIsNone(repo.loop_attached_backing_ids())

    def test_loop_detach_returns_true_on_success(self):
        repo = self._repo_with()
        self.assertTrue(repo.loop_detach("/dev/loop3"))

    def test_loop_detach_returns_false_on_failure(self):
        repo = self._repo_with(returncode=1)
        self.assertFalse(repo.loop_detach("/dev/loop3"))

    def test_loop_partitions_uses_lsblk_json(self):
        captured = []
        repo = self._repo_with(stdout='{"blockdevices": []}', captured=captured)
        repo.loop_partitions("/dev/loop3")
        cmd, _check = captured[0]
        self.assertEqual(cmd[:2], ["sudo", "lsblk"])
        self.assertIn("--json", cmd)

    def test_device_mountpoint_returns_target(self):
        repo = self._repo_with(stdout="/mnt/zfsutilities/tank/vol1/loop0p1\n")
        self.assertEqual(
            repo.device_mountpoint("/dev/loop0p1"), "/mnt/zfsutilities/tank/vol1/loop0p1"
        )

    def test_device_mountpoint_returns_none_when_unmounted(self):
        repo = self._repo_with(returncode=1, stdout="")
        self.assertIsNone(repo.device_mountpoint("/dev/loop0p1"))

    def test_wait_for_device_returns_true_once_present(self):
        repo = self._repo_with()
        with (
            patch("zfs_repository.os.path.exists", side_effect=[False, True]),
            patch("zfs_repository.time.sleep") as mock_sleep,
        ):
            self.assertTrue(repo.wait_for_device("/dev/zvol/tank/vol1@s1"))
        mock_sleep.assert_called_once_with(0.5)

    def test_wait_for_device_gives_up_at_the_timeout(self):
        repo = self._repo_with()
        with (
            patch("zfs_repository.os.path.exists", return_value=False),
            patch("zfs_repository.time.monotonic", side_effect=[0.0, 31.0]),
            patch("zfs_repository.time.sleep") as mock_sleep,
        ):
            self.assertFalse(repo.wait_for_device("/dev/zvol/tank/vol1@s1", timeout_s=30))
        # The deadline passed: no sleep before giving up.
        mock_sleep.assert_not_called()

    _KERNEL_JSON_LINES = (
        '{"MESSAGE":"loop0: detected capacity change from 0 to 1024","_BOOT_ID":"b1"}\n'
        '{"MESSAGE":"BTRFS error (device loop0p3): level verify failed","_BOOT_ID":"b1"}\n'
    )
    _KERNEL_MESSAGES = (
        "loop0: detected capacity change from 0 to 1024",
        "BTRFS error (device loop0p3): level verify failed",
    )

    def test_kernel_messages_reads_the_boot_log_bounded_by_since(self):
        captured = []
        repo = self._repo_with(stdout=self._KERNEL_JSON_LINES, captured=captured)
        self.assertEqual(
            repo.kernel_messages(since="2026-12-09T21:29:00"), list(self._KERNEL_MESSAGES)
        )
        cmd, check = captured[0]
        self.assertEqual(
            cmd,
            [
                "sudo",
                "journalctl",
                "-k",
                "--boot=0",
                "--no-pager",
                "--quiet",
                "--output=json",
                "--since",
                "2026-12-09T21:29:00",
            ],
        )
        self.assertFalse(check)

    def test_kernel_messages_without_since_reads_the_whole_boot(self):
        captured = []
        repo = self._repo_with(stdout=self._KERNEL_JSON_LINES, captured=captured)
        self.assertEqual(repo.kernel_messages(), list(self._KERNEL_MESSAGES))
        self.assertEqual(captured[0][0][-1], "--output=json")

    def test_kernel_messages_skips_unparsable_and_non_string_lines(self):
        stdout = 'not json\n{"MESSAGE":42}\n{"MESSAGE":""}\n{"MESSAGE":"ok"}\n'
        repo = self._repo_with(stdout=stdout)
        self.assertEqual(repo.kernel_messages(), ["ok"])

    def test_kernel_messages_empty_on_journal_error(self):
        repo = self._repo_with(returncode=1, stdout=self._KERNEL_JSON_LINES)
        self.assertEqual(repo.kernel_messages(), [])

    def test_kernel_messages_passes_timeout_and_returns_empty_on_timeout(self):
        captured = []
        repo = ZfsRepository(sudo=False)

        def _run_ok(cmd, check=True, timeout=None):
            captured.append((list(cmd), check, timeout))
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout=self._KERNEL_JSON_LINES, stderr=""
            )

        repo._run = _run_ok
        self.assertEqual(repo.kernel_messages(), list(self._KERNEL_MESSAGES))
        self.assertEqual(captured[0][2], 15)

        def _run_timeout(cmd, check=True, timeout=None):
            raise subprocess.TimeoutExpired(cmd, timeout or 15)

        repo._run = _run_timeout
        self.assertEqual(repo.kernel_messages(), [])

    def test_kernel_messages_empty_when_journalctl_is_missing(self):
        repo = ZfsRepository(sudo=False)

        def _run(cmd, check=True, timeout=None):
            raise FileNotFoundError(cmd[0])

        repo._run = _run
        self.assertEqual(repo.kernel_messages(), [])


class TestKernelJournalOptions(unittest.TestCase):
    """The installed journalctl accepts the options kernel_messages() passes.

    The mocked tests above can only repeat the option list back; a misspelled
    option failed every real read (rc 1, no lines) until the j31 journey ran
    it on a live host. This test runs the real binary, whatever the reader's
    permissions: an unreadable journal is fine here, a rejected option is not.
    """

    def test_installed_journalctl_accepts_the_options(self):
        if shutil.which("journalctl") is None:
            self.skipTest("journalctl is not installed")
        since = datetime.now().isoformat(timespec="seconds")
        for extra in ([], ["--since", since]):
            cmd = ["journalctl", *_KERNEL_JOURNAL_OPTIONS, "-n", "1", *extra]
            result = subprocess.run(cmd, capture_output=True, text=True, check=False)
            self.assertNotIn("unrecognized option", result.stderr, cmd)
            self.assertNotIn("Failed to parse", result.stderr, cmd)
            self.assertNotRegex(result.stderr, r"(?i)invalid (option|argument)")


class TestParseLsblkPartitions(unittest.TestCase):
    """_parse_lsblk_partitions: partitions vs bare-device normalization."""

    def test_partitions_with_and_without_filesystem(self):
        raw = """
        {
          "blockdevices": [
            {
              "name": "loop0", "type": "loop", "fstype": null, "mountpoint": null,
              "children": [
                {"name": "loop0p1", "type": "part", "fstype": "ext4",
                 "mountpoint": "/mnt/x", "size": "10G"},
                {"name": "loop0p2", "type": "part", "fstype": null,
                 "mountpoint": null, "size": "2G"}
              ]
            }
          ]
        }
        """
        parts = _parse_lsblk_partitions(raw, "/dev/loop0")
        self.assertEqual(
            parts,
            [
                LoopPartition("/dev/loop0p1", "ext4", "/mnt/x", True),
                LoopPartition("/dev/loop0p2", "", "", False),
            ],
        )

    def test_bare_device_with_filesystem_becomes_single_entry(self):
        raw = """
        {
          "blockdevices": [
            {"name": "loop0", "type": "loop", "fstype": "xfs",
             "mountpoint": null, "size": "50G"}
          ]
        }
        """
        parts = _parse_lsblk_partitions(raw, "/dev/loop0")
        self.assertEqual(parts, [LoopPartition("/dev/loop0", "xfs", "", True)])

    def test_bare_device_without_filesystem_has_none(self):
        raw = """
        {
          "blockdevices": [
            {"name": "loop0", "type": "loop", "fstype": null,
             "mountpoint": null, "size": "50G"}
          ]
        }
        """
        parts = _parse_lsblk_partitions(raw, "/dev/loop0")
        self.assertEqual(parts, [LoopPartition("/dev/loop0", "", "", False)])

    def test_empty_output_returns_no_partitions(self):
        self.assertEqual(_parse_lsblk_partitions('{"blockdevices": []}', "/dev/loop0"), [])


class TestListExportDatasetProps(unittest.TestCase):
    """ZfsRepository.list_export_dataset_props batches export-relevant properties."""

    def test_parses_filesystems_and_volumes_in_single_zfs_list(self):
        repo = ZfsRepository(sudo=True)
        captured = []

        def fake_run(cmd, check=True, timeout=None):
            captured.append((list(cmd), check, timeout))
            stdout = (
                "z40tb\tfilesystem\tno\t/z40tb\toff\toff\n"
                "z40tb/proxmox/vm-206-disk-0\tvolume\t-\t-\t-\t-\n"
            )
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=stdout, stderr="")

        repo._run = fake_run
        rows = repo.list_export_dataset_props("z40tb")
        self.assertEqual(
            captured,
            [
                (
                    [
                        "sudo",
                        "zfs",
                        "list",
                        "-H",
                        "-r",
                        "-t",
                        "filesystem,volume",
                        "-o",
                        "name,type,mounted,mountpoint,sharenfs,sharesmb",
                        "z40tb",
                    ],
                    True,
                    30,
                )
            ],
        )
        self.assertEqual(
            rows,
            [
                {
                    "name": "z40tb",
                    "ds_type": "filesystem",
                    "mounted": "no",
                    "mountpoint": "/z40tb",
                    "sharenfs": "off",
                    "sharesmb": "off",
                },
                {
                    "name": "z40tb/proxmox/vm-206-disk-0",
                    "ds_type": "volume",
                    "mounted": "-",
                    "mountpoint": "-",
                    "sharenfs": "-",
                    "sharesmb": "-",
                },
            ],
        )


class TestValidateDestMountChain(unittest.TestCase):
    """validate_dest_mount_chain fences destinations behind bad mount chains."""

    def _fake_mount_rows(self, m, rows, rc=0, stderr=""):
        stdout = "\n".join(f"{name}\t{mp}\t{mounted}" for name, mp, mounted in rows)
        m.set_command_handler(
            r"zfs list -H -o name,mountpoint,mounted",
            lambda cmd, **kwargs: m._completed(stdout, stderr=stderr, rc=rc),
        )

    def test_clean_chain_ok_with_deepest_base(self):
        with tempfile.TemporaryDirectory() as base:
            child = os.path.join(base, "proxmox")
            os.makedirs(child)
            with mock_subprocess() as m:
                self._fake_mount_rows(
                    m,
                    [("tank", base, "yes"), ("tank/proxmox", child, "yes")],
                )
                with patch("os.path.ismount", side_effect=lambda p: p in (base, child)):
                    ok, message, mount_base = validate_dest_mount_chain(
                        os.path.join(child, "host", "etc")
                    )
            self.assertTrue(ok)
            self.assertEqual(message, "")
            self.assertEqual(mount_base, child)

    def test_shadowed_mount_refuses(self):
        with mock_subprocess() as m:
            self._fake_mount_rows(
                m,
                [
                    ("tank", "/missing-pool", "yes"),
                    ("tank/proxmox", "/missing-pool/proxmox", "yes"),
                ],
            )
            ok, message, _ = validate_dest_mount_chain("/missing-pool/proxmox/etc")
        self.assertFalse(ok)
        self.assertIn("shadowed", message)

    def test_unmounted_dataset_refuses(self):
        with mock_subprocess() as m:
            self._fake_mount_rows(m, [("tank/proxmox", "/mnt/tank/proxmox", "no")])
            ok, message, _ = validate_dest_mount_chain("/mnt/tank/proxmox/etc")
        self.assertFalse(ok)
        self.assertIn("is not mounted", message)

    def test_unmounted_dataset_with_mounted_children_points_at_repair(self):
        # The stewie shape: mounting the pool root here is what would cover
        # the child, so the message must not ask for it.
        with mock_subprocess() as m, _real_mountpoints("/tank/proxmox"):
            self._fake_mount_rows(
                m,
                [("tank", "/tank", "no"), ("tank/proxmox", "/tank/proxmox", "yes")],
            )
            _canmount(m, "noauto")
            ok, message, mount_base = validate_dest_mount_chain("/tank/proxmox/backup")
        self.assertFalse(ok)
        self.assertIsNone(mount_base)
        self.assertEqual(
            message,
            "dataset tank is not mounted while tank/proxmox is mounted beneath /tank — "
            "mounting it would cover it; use Repair Mount Order on the Dashboard "
            "before writing to /tank/proxmox/backup",
        )

    def test_never_mounted_dataset_with_mounted_children_is_not_in_the_way(self):
        # canmount=off: ZFS can never mount it, so it can never cover the
        # child. The destination sits on the child and nothing is refused.
        rows = [("tank", "/tank", "yes"), ("tank/media", "/tank/media", "no")]
        rows += [("tank/media/x", "/tank/media/x", "yes")]
        with mock_subprocess() as m, _real_mountpoints("/tank", "/tank/media/x"):
            self._fake_mount_rows(m, rows)
            _canmount(m, lambda dataset: "off" if dataset == "tank/media" else "on")
            ok, message, mount_base = validate_dest_mount_chain("/tank/media/x/backup")
        self.assertTrue(ok)
        self.assertEqual(message, "")
        self.assertEqual(mount_base, "/tank/media/x")

    def test_destination_on_a_never_mounted_dataset_lands_on_the_dataset_above(self):
        # No child is mounted under it: the files land on the next mounted
        # dataset up, and that is the base a missing directory hangs from.
        rows = [("tank", "/tank", "yes"), ("tank/media", "/tank/media", "no")]
        with mock_subprocess() as m, _real_mountpoints("/tank"):
            self._fake_mount_rows(m, rows)
            _canmount(m, lambda dataset: "off" if dataset == "tank/media" else "on")
            ok, message, mount_base = validate_dest_mount_chain("/tank/media/backup")
        self.assertTrue(ok)
        self.assertEqual(message, "")
        self.assertEqual(mount_base, "/tank")

    def test_unmounted_dataset_whose_canmount_is_unreadable_is_refused(self):
        # Whether ZFS can mount it is unknown, so the destination is not
        # trusted to it.
        rows = [("tank", "/tank", "yes"), ("tank/media", "/tank/media", "no")]
        with mock_subprocess() as m, _real_mountpoints("/tank"):
            self._fake_mount_rows(m, rows)
            _canmount(m, lambda dataset: "" if dataset == "tank/media" else "on")
            ok, message, mount_base = validate_dest_mount_chain("/tank/media/backup")
        self.assertFalse(ok)
        self.assertIsNone(mount_base)
        self.assertIn("dataset tank/media covers /tank/media but is not mounted", message)

    def test_unreadable_canmount_with_mounted_children_never_asks_for_the_mount(self):
        # A canmount that could not be read leaves it unknown whether ZFS can
        # mount the dataset. The children are mounted, so the message must
        # not tell the operator to mount it.
        rows = [("tank", "/tank", "yes"), ("tank/media", "/tank/media", "no")]
        rows += [("tank/media/x", "/tank/media/x", "yes")]
        with mock_subprocess() as m, _real_mountpoints("/tank", "/tank/media/x"):
            self._fake_mount_rows(m, rows)
            _canmount(m, lambda dataset: "" if dataset == "tank/media" else "on")
            ok, message, mount_base = validate_dest_mount_chain("/tank/media/x/backup")
        self.assertFalse(ok)
        self.assertIsNone(mount_base)
        self.assertEqual(
            message,
            "dataset tank/media is not mounted while tank/media/x is mounted beneath "
            "/tank/media — mounting it would cover it; its canmount could not be read; "
            "check it with zfs get canmount tank/media before writing to "
            "/tank/media/x/backup",
        )
        self.assertNotIn("mount it before writing", message)
        self.assertNotIn("Repair Mount Order", message)

    def test_zfs_list_failure_refuses(self):
        with mock_subprocess() as m:
            self._fake_mount_rows(m, [], rc=1, stderr="permission denied")
            ok, message, _ = validate_dest_mount_chain("/tank/etc")
        self.assertFalse(ok)
        self.assertIn("could not verify", message)

    def test_non_zfs_destination_ok_without_base(self):
        with tempfile.TemporaryDirectory() as base:
            with mock_subprocess() as m:
                self._fake_mount_rows(m, [("tank", "/elsewhere", "yes")])
                ok, message, mount_base = validate_dest_mount_chain(
                    os.path.join(base, "plain", "etc")
                )
        self.assertTrue(ok)
        self.assertEqual(message, "")
        self.assertIsNone(mount_base)

    def test_empty_destination_refuses(self):
        ok, message, _ = validate_dest_mount_chain("  ")
        self.assertFalse(ok)
        self.assertIn("empty", message)

    def test_dest_equal_to_mountpoint_is_validated(self):
        with mock_subprocess() as m:
            self._fake_mount_rows(m, [("tank/proxmox", "/missing-pool/proxmox", "yes")])
            ok, message, _ = validate_dest_mount_chain("/missing-pool/proxmox")
        self.assertFalse(ok)
        self.assertIn("shadowed", message)


class TestPoolCoveringPath(unittest.TestCase):
    """pool_covering_path names the pool a local endpoint's files land on."""

    def _fake_mount_rows(self, m, rows, rc=0, stderr=""):
        stdout = "\n".join(f"{name}\t{mp}\t{mounted}" for name, mp, mounted in rows)
        m.set_command_handler(
            r"zfs list -H -o name,mountpoint,mounted",
            lambda cmd, **kwargs: m._completed(stdout, stderr=stderr, rc=rc),
        )

    def test_deepest_mounted_dataset_names_the_pool(self):
        with mock_subprocess() as m:
            self._fake_mount_rows(
                m,
                [("tank", "/tank", "yes"), ("tank/proxmox", "/tank/proxmox", "yes")],
            )
            pool = pool_covering_path("/tank/proxmox/host/etc/")
        self.assertEqual(pool, "tank")

    def test_nested_pools_pick_the_deepest(self):
        # Another pool's dataset mounted below tank's: the files land there.
        with mock_subprocess() as m:
            self._fake_mount_rows(
                m,
                [("tank", "/tank", "yes"), ("fivebays/backups", "/tank/proxmox", "yes")],
            )
            pool = pool_covering_path("/tank/proxmox/etc")
        self.assertEqual(pool, "fivebays")

    def test_unmounted_deeper_dataset_does_not_count(self):
        # Its mountpoint is just a directory on the dataset above it.
        with mock_subprocess() as m:
            self._fake_mount_rows(
                m,
                [("tank", "/tank", "yes"), ("fivebays/backups", "/tank/proxmox", "no")],
            )
            pool = pool_covering_path("/tank/proxmox/etc")
        self.assertEqual(pool, "tank")

    def test_only_unmounted_datasets_name_no_pool(self):
        with mock_subprocess() as m:
            self._fake_mount_rows(m, [("tank", "/tank", "no")])
            self.assertIsNone(pool_covering_path("/tank/etc"))

    def test_path_off_zfs_has_no_pool(self):
        with mock_subprocess() as m:
            self._fake_mount_rows(m, [("tank", "/tank", "yes")])
            self.assertIsNone(pool_covering_path("/var/backups"))

    def test_root_mounted_pool_covers_every_path(self):
        # A filesystem mounted at "/" is the pool under any path not taken
        # by a deeper dataset (root-on-ZFS systems).
        with mock_subprocess() as m:
            self._fake_mount_rows(
                m,
                [("rpool", "/", "yes"), ("rpool/ROOT/default", "/root", "yes")],
            )
            self.assertEqual(pool_covering_path("/var/lib/zfsutilities/backup"), "rpool")
            self.assertEqual(pool_covering_path("/root/Downloads"), "rpool")
        with mock_subprocess() as m:
            self._fake_mount_rows(
                m,
                [("rpool", "/", "yes"), ("tank/data", "/tank/data", "yes")],
            )
            self.assertEqual(pool_covering_path("/tank/data/x"), "tank")

    def test_empty_path_has_no_pool(self):
        self.assertIsNone(pool_covering_path(""))
        self.assertIsNone(pool_covering_path("  "))

    def test_zfs_list_failure_names_no_pool(self):
        with mock_subprocess() as m:
            self._fake_mount_rows(m, [], rc=1, stderr="permission denied")
            self.assertIsNone(pool_covering_path("/tank/etc"))


class TestFindUnreachableMounts(unittest.TestCase):
    """The detector reports mounted filesystems with unreachable paths."""

    def _rows(self, m, rows):
        stdout = "\n".join(f"{name}\t{mp}\t{mounted}" for name, mp, mounted in rows)
        m.set_command_handler(
            r"zfs list -H -o name,mountpoint,mounted",
            lambda cmd, **kwargs: m._completed(stdout),
        )

    def test_reports_mounted_dataset_with_missing_path(self):
        with mock_subprocess() as m:
            self._rows(
                m,
                [
                    ("tank", "/tank", "yes"),
                    ("tank/proxmox/Stewie", "/tank/proxmox/Stewie", "yes"),
                ],
            )
            with (
                patch("os.path.isdir", side_effect=lambda p: p == "/tank"),
                patch("os.path.ismount", side_effect=lambda p: p == "/tank"),
            ):
                found = find_unreachable_mounts()
        self.assertEqual([r["name"] for r in found], ["tank/proxmox/Stewie"])
        self.assertEqual(found[0]["mountpoint"], "/tank/proxmox/Stewie")

    def test_existing_mountpoints_not_reported(self):
        with mock_subprocess() as m:
            self._rows(
                m,
                [
                    ("tank", "/tank", "yes"),
                    ("tank/proxmox/Stewie", "/tank/proxmox/Stewie", "yes"),
                ],
            )
            with (
                patch("os.path.ismount", return_value=True),
                patch("os.path.isdir", return_value=True),
            ):
                found = find_unreachable_mounts()
        self.assertEqual(found, [])

    def test_unmounted_dataset_with_missing_path_not_reported(self):
        with mock_subprocess() as m:
            self._rows(m, [("tank/proxmox/Stewie", "/tank/proxmox/Stewie", "no")])
            found = find_unreachable_mounts()
        self.assertEqual(found, [])

    def test_query_failure_returns_empty(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                r"zfs list -H -o name,mountpoint,mounted",
                lambda cmd, **kwargs: m._completed("", stderr="permission denied", rc=1),
            )
            found = find_unreachable_mounts()
        self.assertEqual(found, [])

    def test_rows_name_their_kind(self):
        with mock_subprocess() as m:
            self._rows(m, [("tank/a", "/tank/a", "yes")])
            with patch("os.path.ismount", return_value=False):
                found = find_unreachable_mounts()
        self.assertEqual([row["kind"] for row in found], ["unreachable"])


_MOUNT_STATE_LIST = r"zfs list -H -o name,mountpoint,mounted"


def _mount_state_rows(m, rows):
    """Answer the filesystem mount-state listing with *rows*."""
    stdout = "\n".join(f"{name}\t{mp}\t{mounted}" for name, mp, mounted in rows)
    m.set_command_handler(
        _MOUNT_STATE_LIST,
        lambda cmd, **kwargs: m._completed(stdout),
    )


def _canmount(m, value):
    """Answer every canmount read with *value*, or a callable of the dataset."""
    resolve = value if callable(value) else lambda dataset: value
    m.set_command_handler(
        r"zfs get -H -o value canmount",
        lambda cmd, **kwargs: m._completed(resolve(cmd[-1])),
    )


def _real_mountpoints(*paths):
    """Patch the path tests so exactly *paths* exist and are mountpoints."""

    def is_real(path):
        return path in paths

    return patch.multiple("os.path", isdir=is_real, ismount=is_real)


class TestFindUnmountedParents(unittest.TestCase):
    """The detector reports datasets left unmounted while children are mounted beneath them."""

    # The stewie shape (2026-12-06): the pool root is canmount=noauto and not
    # mounted; both children are canmount=on, mounted, and reachable.
    STEWIE = (
        ("NVME1", "/NVME1", "no"),
        ("NVME1/proxmox", "/NVME1/proxmox", "yes"),
        ("NVME1/zfsutilities", "/NVME1/zfsutilities", "yes"),
    )

    def test_reports_pool_root_left_unmounted_under_mounted_children(self):
        with (
            mock_subprocess() as m,
            _real_mountpoints("/NVME1/proxmox", "/NVME1/zfsutilities"),
        ):
            _mount_state_rows(m, self.STEWIE)
            _canmount(m, "noauto")
            found = find_unmounted_parents()
        self.assertEqual(
            found,
            [
                {
                    "name": "NVME1",
                    "mountpoint": "/NVME1",
                    "kind": "unmounted_parent",
                    "children": [
                        {"name": "NVME1/proxmox", "mountpoint": "/NVME1/proxmox"},
                        {"name": "NVME1/zfsutilities", "mountpoint": "/NVME1/zfsutilities"},
                    ],
                }
            ],
        )

    def test_never_mounted_dataset_is_not_a_finding(self):
        with (
            mock_subprocess() as m,
            _real_mountpoints("/NVME1/proxmox", "/NVME1/zfsutilities"),
        ):
            _mount_state_rows(m, self.STEWIE)
            _canmount(m, "off")
            found = find_unmounted_parents()
        self.assertEqual(found, [])

    def test_unreadable_canmount_is_not_a_finding(self):
        with (
            mock_subprocess() as m,
            _real_mountpoints("/NVME1/proxmox", "/NVME1/zfsutilities"),
        ):
            _mount_state_rows(m, self.STEWIE)
            m.set_command_handler(
                r"zfs get -H -o value canmount",
                lambda cmd, **kwargs: m._completed("", stderr="permission denied", rc=1),
            )
            found = find_unmounted_parents()
        self.assertEqual(found, [])

    def test_unmounted_dataset_without_mounted_children_is_not_a_finding(self):
        # The fivebays shape: a dataset canmount=on and simply unmounted, its
        # children unmounted with it. Boot mounts it in order; nothing is at risk.
        rows = [("fivebays/NVME1", "/fivebays/NVME1", "no")]
        rows += [(f"fivebays/NVME1/{name}", f"/fivebays/NVME1/{name}", "no") for name in ("a", "b")]
        with mock_subprocess() as m:
            _mount_state_rows(m, rows)
            found = find_unmounted_parents()
        self.assertEqual(found, [])
        # canmount is read only for a dataset that has mounted children.
        self.assertFalse(any("canmount" in " ".join(cmd) for cmd, _kwargs in m.calls))

    def test_unreachable_child_alone_is_not_a_finding(self):
        # Mounted per ZFS but not a mountpoint: an orphan, already reported by
        # find_unreachable_mounts. Remounting the parent is its recovery. The
        # parent is mountable, so only its children's reachability keeps the
        # finding away — and no path is a mountpoint here, whatever the host
        # has mounted.
        with mock_subprocess() as m, _real_mountpoints():
            _mount_state_rows(m, self.STEWIE)
            _canmount(m, "noauto")
            found = find_unmounted_parents()
        self.assertEqual(found, [])

    def test_nested_parents_are_each_reported(self):
        rows = [
            ("tank/a", "/tank/a", "no"),
            ("tank/a/b", "/tank/a/b", "no"),
            ("tank/a/b/c", "/tank/a/b/c", "yes"),
        ]
        with mock_subprocess() as m, _real_mountpoints("/tank/a/b/c"):
            _mount_state_rows(m, rows)
            _canmount(m, "noauto")
            found = find_unmounted_parents()
        self.assertEqual([row["name"] for row in found], ["tank/a", "tank/a/b"])
        self.assertTrue(all(row["children"][0]["name"] == "tank/a/b/c" for row in found))

    def test_dataset_mounted_at_root_is_never_a_finding(self):
        # rpool/ROOT on a ZFS-root host: canmount=noauto, mountpoint=/,
        # unmounted by design. Every mount sits beneath / in name only.
        rows = [("rpool/ROOT", "/", "no"), ("rpool/data", "/rpool/data", "yes")]
        with mock_subprocess() as m, _real_mountpoints("/rpool/data"):
            _mount_state_rows(m, rows)
            found = find_unmounted_parents()
        self.assertEqual(found, [])
        self.assertFalse(any("canmount" in " ".join(cmd) for cmd, _kwargs in m.calls))

    def test_query_failure_returns_empty(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                _MOUNT_STATE_LIST,
                lambda cmd, **kwargs: m._completed("", stderr="permission denied", rc=1),
            )
            found = find_unmounted_parents()
        self.assertEqual(found, [])

    def test_reuses_rows_it_is_given(self):
        with mock_subprocess() as m, _real_mountpoints("/tank/b"):
            found = find_unmounted_parents(
                rows=[("tank", "/tank", "no"), ("tank/b", "/tank/b", "yes")]
            )
        self.assertEqual([row["name"] for row in found], ["tank"])
        # Given rows mean no second listing of the mount state.
        listings = [cmd for cmd, _kwargs in m.calls if cmd[:2] == ["zfs", "list"]]
        self.assertEqual(listings, [])


class TestFindMountOrderProblems(unittest.TestCase):
    """One listing feeds both detectors; unreachable mounts come first."""

    def test_lists_both_kinds_from_one_listing(self):
        rows = [
            ("tank", "/tank", "no"),
            ("tank/a", "/tank/a", "yes"),  # mounted, not a mountpoint: unreachable
            ("tank/b", "/tank/b", "yes"),  # mounted and reachable
        ]
        with mock_subprocess() as m, _real_mountpoints("/tank/b"):
            _mount_state_rows(m, rows)
            _canmount(m, "noauto")
            found = find_mount_order_problems()
        self.assertEqual(
            [(row["name"], row["kind"]) for row in found],
            [("tank/a", "unreachable"), ("tank", "unmounted_parent")],
        )
        self.assertEqual([child["name"] for child in found[1]["children"]], ["tank/b"])
        listings = [cmd for cmd, _kwargs in m.calls if cmd[:3] == ["zfs", "list", "-H"]]
        self.assertEqual(len(listings), 1)

    def test_query_failure_returns_empty(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                _MOUNT_STATE_LIST,
                lambda cmd, **kwargs: m._completed("", stderr="permission denied", rc=1),
            )
            found = find_mount_order_problems()
        self.assertEqual(found, [])
        # The failed listing is asked for once: neither detector asks again.
        listings = [cmd for cmd, _kwargs in m.calls if cmd[:3] == ["zfs", "list", "-H"]]
        self.assertEqual(len(listings), 1)


class TestMountedBeneath(unittest.TestCase):
    """The shared list of mounted filesystems beneath a mountpoint."""

    ROWS = (
        ("tank", "/tank", "no"),
        ("tank/proxmox", "/tank/proxmox", "yes"),
        ("tank/sib", "/tank/sib", "no"),
        ("tank/zfsutilities", "/tank/zfsutilities", "yes"),
        ("tank/zfsutilities/x", "/tank/zfsutilities/x", "yes"),
        ("tankard", "/tankard", "yes"),
        ("elsewhere", "/elsewhere", "yes"),
    )

    def test_lists_mounted_children_shallowest_first(self):
        with mock_subprocess() as m:
            _mount_state_rows(m, self.ROWS)
            found = mounted_beneath("/tank")
        self.assertEqual(
            found,
            [
                ("tank/proxmox", "/tank/proxmox"),
                ("tank/zfsutilities", "/tank/zfsutilities"),
                ("tank/zfsutilities/x", "/tank/zfsutilities/x"),
            ],
        )

    def test_reachable_only_drops_unreachable_children(self):
        with mock_subprocess() as m, _real_mountpoints("/tank/proxmox"):
            _mount_state_rows(m, self.ROWS)
            found = mounted_beneath("/tank", reachable_only=True)
        self.assertEqual(found, [("tank/proxmox", "/tank/proxmox")])

    def test_trailing_slash_is_normalized(self):
        with mock_subprocess() as m:
            _mount_state_rows(m, self.ROWS)
            found = mounted_beneath("/tank/")
        self.assertEqual([name for name, _mp in found][:1], ["tank/proxmox"])

    def test_nothing_beneath_root(self):
        with mock_subprocess() as m:
            _mount_state_rows(m, self.ROWS)
            self.assertEqual(mounted_beneath("/"), [])

    def test_unlistable_state_is_none(self):
        with mock_subprocess() as m:
            m.set_command_handler(
                _MOUNT_STATE_LIST,
                lambda cmd, **kwargs: m._completed("", stderr="permission denied", rc=1),
            )
            self.assertIsNone(mounted_beneath("/tank"))

    def test_rows_are_reused(self):
        with mock_subprocess() as m:
            found = mounted_beneath("/tank", rows=self.ROWS)
        self.assertEqual(len(found), 3)
        self.assertEqual(m.calls, [])


class TestDescribeMountedChildren(unittest.TestCase):
    """Message text for the children mounted beneath a dataset."""

    def test_one_child_is_it(self):
        self.assertEqual(describe_mounted_children([("tank/a", "/tank/a")]).subject, "tank/a is")
        self.assertEqual(describe_mounted_children([("tank/a", "/tank/a")]).pronoun, "it")

    def test_two_children_are_them(self):
        children = [("tank/a", "/tank/a"), ("tank/b", "/tank/b")]
        described = describe_mounted_children(children)
        self.assertEqual(described.subject, "tank/a and tank/b are")
        self.assertEqual(described.pronoun, "them")

    def test_three_children_are_them(self):
        children = [("tank/a", "/tank/a"), ("tank/b", "/tank/b"), ("tank/c", "/tank/c")]
        described = describe_mounted_children(children)
        self.assertEqual(described.subject, "tank/a, tank/b and tank/c are")
        self.assertEqual(described.pronoun, "them")

    def test_tail_folds_into_a_count(self):
        children = [(f"tank/{name}", f"/tank/{name}") for name in "abcde"]
        described = describe_mounted_children(children)
        self.assertEqual(described.subject, "tank/a, tank/b, tank/c and 2 more are")
        self.assertEqual(described.pronoun, "them")

    def test_accepts_finding_rows(self):
        described = describe_mounted_children([{"name": "tank/a", "mountpoint": "/tank/a"}])
        self.assertEqual(described.subject, "tank/a is")


class TestLiesBeneath(unittest.TestCase):
    """Strict path containment, with nothing beneath /."""

    def test_strict_prefix_only(self):
        self.assertTrue(lies_beneath("/tank/a", "/tank"))
        self.assertFalse(lies_beneath("/tank", "/tank"))
        self.assertFalse(lies_beneath("/tankard", "/tank"))
        self.assertFalse(lies_beneath("/tank", "/tank/a"))

    def test_nothing_beneath_root(self):
        self.assertFalse(lies_beneath("/boot", "/"))


class TestMountpointUnreachable(unittest.TestCase):
    """The path test that decides a mounted dataset is shadowed/orphaned."""

    def test_missing_path_is_unreachable(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(mountpoint_unreachable(os.path.join(tmp, "gone")))

    def test_leftover_directory_under_a_cover_is_unreachable(self):
        # The stewie shape: the path resolves to an empty directory inside
        # the covering filesystem, which is not a mountpoint.
        with tempfile.TemporaryDirectory() as tmp:
            leftover = os.path.join(tmp, "NVME1")
            os.mkdir(leftover)
            self.assertTrue(mountpoint_unreachable(leftover))

    def test_real_mountpoint_is_reachable(self):
        self.assertFalse(mountpoint_unreachable("/"))


class TestMountsStackedOn(unittest.TestCase):
    """mountinfo parsing finds the mounts that hold a covering layer."""

    # Shaped like stewie's 2026-11-09 table: children mounted BEFORE the
    # cover (113, the pool root) attach to the root filesystem underneath
    # it; 200 and 201 were mounted on top of the cover afterwards, one with
    # a space in its path.
    MOUNTINFO_LINES = (
        "34 1 0:30 / / rw,relatime shared:1 - ext4 /dev/sda1 rw",
        "69 34 0:50 / /tank/zfsutilities rw,noatime shared:61 - zfs tank/zfsutilities rw",
        "115 34 0:51 / /tank/NVME1 rw,noatime shared:83 - zfs tank/NVME1 rw",
        "113 34 0:48 / /tank rw,noatime shared:141 - zfs tank rw,xattr",
        "200 113 0:90 / /tank/scratch rw shared:150 - tmpfs tmpfs rw",
        r"201 113 0:91 / /tank/my\040data rw shared:151 - zfs tank/my\040data rw",
        "202 115 0:92 / /tank/NVME1/proxmox rw shared:152 - zfs tank/NVME1/proxmox rw",
    )
    MOUNTINFO = "\n".join(MOUNTINFO_LINES)

    def _write(self, tmp, text):
        path = os.path.join(tmp, "mountinfo")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        return path

    def test_returns_only_mounts_on_the_topmost_layer(self):
        with tempfile.TemporaryDirectory() as tmp:
            stacked = mounts_stacked_on("/tank", self._write(tmp, self.MOUNTINFO))
        self.assertEqual(
            [(m.mountpoint, m.fstype, m.source) for m in stacked],
            [("/tank/scratch", "tmpfs", "tmpfs"), ("/tank/my data", "zfs", "tank/my data")],
        )

    def test_cover_with_nothing_on_top_returns_empty(self):
        text = "\n".join(self.MOUNTINFO_LINES[:4])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(mounts_stacked_on("/tank/", self._write(tmp, text)), [])

    def test_path_not_mounted_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(mounts_stacked_on("/nowhere", self._write(tmp, self.MOUNTINFO)), [])

    def test_unreadable_table_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(mounts_stacked_on("/tank", os.path.join(tmp, "missing")))


class TestMountOrderPropertyFixes(unittest.TestCase):
    """noauto ancestors of erroneous mounts are flagged for canmount=on."""

    def _rows(self, m, rows):
        stdout = "\n".join(f"{name}\t{mp}\t{mounted}" for name, mp, mounted in rows)
        m.set_command_handler(
            r"zfs list -H -o name,mountpoint,mounted",
            lambda cmd, **kwargs: m._completed(stdout),
        )

    def test_noauto_ancestor_is_fixed(self):
        erroneous = [{"name": "tank/proxmox/Stewie", "mountpoint": "/tank/proxmox/Stewie"}]
        with mock_subprocess() as m:
            self._rows(
                m,
                [
                    ("tank", "/tank", "yes"),
                    ("tank/proxmox", "/tank/proxmox", "yes"),
                    ("tank/proxmox/Stewie", "/tank/proxmox/Stewie", "yes"),
                ],
            )
            m.set_command_handler(
                r"zfs get -H -o value canmount",
                lambda cmd, **kwargs: m._completed("noauto" if cmd[-1] == "tank" else "on"),
            )
            fixes = mount_order_property_fixes(erroneous)
        self.assertEqual(
            fixes,
            [{"dataset": "tank", "property": "canmount", "value": "on", "was": "noauto"}],
        )

    def test_auto_ancestors_not_fixed(self):
        erroneous = [{"name": "tank/proxmox/Stewie", "mountpoint": "/tank/proxmox/Stewie"}]
        with mock_subprocess() as m:
            self._rows(
                m,
                [
                    ("tank", "/tank", "yes"),
                    ("tank/proxmox/Stewie", "/tank/proxmox/Stewie", "yes"),
                ],
            )
            m.set_command_handler(
                r"zfs get -H -o value canmount",
                lambda cmd, **kwargs: m._completed("on"),
            )
            fixes = mount_order_property_fixes(erroneous)
        self.assertEqual(fixes, [])

    def test_no_rows_no_fixes(self):
        with mock_subprocess() as m:
            self._rows(m, [])
            fixes = mount_order_property_fixes([])
        self.assertEqual(fixes, [])

    def test_duplicate_ancestors_collapsed(self):
        erroneous = [
            {"name": "tank/proxmox/Stewie", "mountpoint": "/tank/proxmox/Stewie"},
            {"name": "tank/proxmox/Tweety", "mountpoint": "/tank/proxmox/Tweety"},
        ]
        with mock_subprocess() as m:
            self._rows(
                m,
                [
                    ("tank", "/tank", "yes"),
                    ("tank/proxmox", "/tank/proxmox", "yes"),
                    ("tank/proxmox/Stewie", "/tank/proxmox/Stewie", "yes"),
                    ("tank/proxmox/Tweety", "/tank/proxmox/Tweety", "yes"),
                ],
            )
            m.set_command_handler(
                r"zfs get -H -o value canmount",
                lambda cmd, **kwargs: m._completed("noauto" if cmd[-1] == "tank" else "on"),
            )
            fixes = mount_order_property_fixes(erroneous)
        self.assertEqual(len(fixes), 1)
        self.assertEqual(fixes[0]["dataset"], "tank")

    def test_unmounted_parent_itself_is_fixed(self):
        # The repair mounts the parent, so its own noauto is what would
        # bring the gap back at the next boot.
        parent = {
            "name": "tank",
            "mountpoint": "/tank",
            "kind": "unmounted_parent",
            "children": [{"name": "tank/a", "mountpoint": "/tank/a"}],
        }
        with mock_subprocess() as m:
            self._rows(m, [("tank", "/tank", "no"), ("tank/a", "/tank/a", "yes")])
            _canmount(m, lambda dataset: "noauto" if dataset == "tank" else "on")
            fixes = mount_order_property_fixes([parent])
        self.assertEqual(
            fixes,
            [{"dataset": "tank", "property": "canmount", "value": "on", "was": "noauto"}],
        )

    def test_unmounted_parent_that_auto_mounts_needs_no_fix(self):
        parent = {
            "name": "tank",
            "mountpoint": "/tank",
            "kind": "unmounted_parent",
            "children": [{"name": "tank/a", "mountpoint": "/tank/a"}],
        }
        with mock_subprocess() as m:
            self._rows(m, [("tank", "/tank", "no"), ("tank/a", "/tank/a", "yes")])
            _canmount(m, "on")
            fixes = mount_order_property_fixes([parent])
        self.assertEqual(fixes, [])

    def test_nested_unmounted_parents_are_each_fixed(self):
        outer = {
            "name": "tank/a",
            "mountpoint": "/tank/a",
            "kind": "unmounted_parent",
            "children": [{"name": "tank/a/b/c", "mountpoint": "/tank/a/b/c"}],
        }
        inner = {
            "name": "tank/a/b",
            "mountpoint": "/tank/a/b",
            "kind": "unmounted_parent",
            "children": [{"name": "tank/a/b/c", "mountpoint": "/tank/a/b/c"}],
        }
        with mock_subprocess() as m:
            self._rows(
                m,
                [
                    ("tank/a", "/tank/a", "no"),
                    ("tank/a/b", "/tank/a/b", "no"),
                    ("tank/a/b/c", "/tank/a/b/c", "yes"),
                ],
            )
            _canmount(m, lambda dataset: "on" if dataset == "tank/a/b/c" else "noauto")
            fixes = mount_order_property_fixes([outer, inner])
        self.assertEqual([fix["dataset"] for fix in fixes], ["tank/a", "tank/a/b"])


class TestRunDecodesRawBytes(unittest.TestCase):
    """F-050 fence: raw non-UTF-8 bytes in tool output must never crash.

    zfs error text embeds the offending byte of a rejected dataset or
    snapshot name (e.g. `invalid character '\\302' in name`); strict
    text-mode decoding raised UnicodeDecodeError and killed the calling
    action instead of surfacing the refusal. `ZfsRepository._run` decodes
    with errors="replace" — a real subprocess proves the tolerance,
    because a mock can only ever hand back already-decoded str.
    """

    def test_run_replaces_invalid_utf8_in_captured_output(self):
        repo = ZfsRepository(sudo=False)
        # The child writes a lone 0xB5 byte through the binary buffer, so
        # the byte reaches the pipe undecoded (a bash printf escape would
        # re-encode through its locale and never produce an invalid
        # sequence).
        child = "import sys; sys.stderr.buffer.write(b'bad byte: \\xb5 in name\\n'); sys.exit(1)"
        result = repo._run([sys.executable, "-c", child], check=False)
        self.assertEqual(result.returncode, 1)
        # The surrounding text survives; the bad byte decoded to a
        # replacement character instead of raising.
        self.assertIn("bad byte:", result.stderr)
        self.assertIn("in name", result.stderr)


if __name__ == "__main__":
    unittest.main()
