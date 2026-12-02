"""Tests for gui_helpers.diagnose_dataset_busy."""

import os
import sys
import unittest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from test_support import capture_logs, import_or_skip_gi, mock_subprocess, requires_gi

pytestmark = requires_gi

gui_helpers = import_or_skip_gi("gui_helpers")


class TestDiagnoseDatasetBusy(unittest.TestCase):
    """Verify diagnose_dataset_busy detects each known cause."""

    def _make_completed(self, stdout="", stderr="", rc=0):
        import subprocess

        return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)

    def _zfs_get_handler(self, cmd, **kwargs):
        """Custom handler for 'zfs get -H -o value <prop> <target>'."""
        # cmd is like ["zfs", "get", "-H", "-o", "value", "mounted", "pool/fs"]
        prop = cmd[-2]
        target = cmd[-1]
        key = f"{target}:{prop}"
        value = self._mock_props.get(key, "-")
        return self._make_completed(value)

    def test_clone_dependents_snapshot(self):
        with capture_logs() as logs, mock_subprocess() as ms:
            self._mock_props = {
                "pool/fs@snap1:mounted": "no",
                "pool/fs@snap1:receive_resume_token": "-",
                "pool/fs@snap1:clones": "pool/fs/clone1",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            gui_helpers.diagnose_dataset_busy("pool/fs@snap1")
        self.assertTrue(any("clone dependents" in m for m in logs))

    def test_holds(self):
        with capture_logs() as logs, mock_subprocess() as ms:
            self._mock_props = {
                "pool/fs@snap1:mounted": "no",
                "pool/fs@snap1:receive_resume_token": "-",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            ms.set_command_handler(
                r"zfs holds -H pool/fs@snap1",
                lambda _cmd, **_kw: self._make_completed("pool/fs@snap1\toffsite\t2025-01-01"),
            )
            gui_helpers.diagnose_dataset_busy("pool/fs@snap1")
        self.assertTrue(any("has holds" in m and "offsite" in m for m in logs))

    def test_mounted_open_files(self):
        with capture_logs() as logs, mock_subprocess() as ms:
            self._mock_props = {
                "pool/fs:mounted": "yes",
                "pool/fs:mountpoint": "/mnt/pool/fs",
                "pool/fs:receive_resume_token": "-",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            ms.set_command_handler(
                r"fuser -m /mnt/pool/fs",
                lambda _cmd, **_kw: self._make_completed("/mnt/pool/fs: 1234"),
            )
            ms.set_command_handler(
                r"ps -p 1234 -o comm=",
                lambda _cmd, **_kw: self._make_completed("bash"),
            )
            gui_helpers.diagnose_dataset_busy("pool/fs")
        self.assertTrue(any("mounted at /mnt/pool/fs" in m for m in logs))
        self.assertTrue(any("Open processes" in m for m in logs))

    def test_resume_token(self):
        with capture_logs() as logs, mock_subprocess() as ms:
            self._mock_props = {
                "pool/fs:mounted": "no",
                "pool/fs:receive_resume_token": "1-8e3b9c1e2-100",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            gui_helpers.diagnose_dataset_busy("pool/fs")
        self.assertTrue(any("resume token" in m for m in logs))

    def test_iscsi_lun(self):
        with capture_logs() as logs, mock_subprocess() as ms:
            self._mock_props = {
                "pool/proxmox/vm-105-disk-0:mounted": "no",
                "pool/proxmox/vm-105-disk-0:receive_resume_token": "-",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            ms.set_command_handler(
                r"targetcli /backstores/block ls",
                lambda _cmd, **_kw: self._make_completed(
                    "  | o- vm-105-disk-0 .......... "
                    "[/dev/zvol/pool/proxmox/vm-105-disk-0 (1.0GiB) write-thru activated]"
                ),
            )
            ms.set_command_handler(
                r"targetcli /iscsi ls",
                lambda _cmd, **_kw: self._make_completed("iqn.2025-01.local.storage"),
            )
            ms.set_command_handler(
                r"targetcli /iscsi/iqn.2025-01.local.storage/tpg1/luns ls",
                lambda _cmd, **_kw: self._make_completed("  | o- lun0  [block/vm-105-disk-0]"),
            )
            gui_helpers.diagnose_dataset_busy("pool/proxmox/vm-105-disk-0")
        self.assertTrue(any("iSCSI LUN" in m for m in logs))

    def test_backup_zvol_does_not_match_live_iscsi_lun(self):
        """A backup zvol sharing a VM-disk basename must not match a live LUN on another pool."""
        with mock_subprocess() as ms:
            self._mock_props = {
                "z40tb/fivebays/threeamigos/proxmox/vm-206-disk-0:type": "volume",
                "z40tb/fivebays/threeamigos/proxmox/vm-206-disk-0:mounted": "no",
                "z40tb/fivebays/threeamigos/proxmox/vm-206-disk-0:receive_resume_token": "-",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            ms.set_command_handler(
                r"targetcli /backstores/block ls",
                lambda _cmd, **_kw: self._make_completed(
                    "  | o- vm-206-disk-0 .......... "
                    "[/dev/zvol/threeamigos/proxmox/vm-206-disk-0 (32.0GiB) write-thru activated]"
                ),
            )
            reasons = gui_helpers.collect_dataset_busy_reasons(
                "z40tb/fivebays/threeamigos/proxmox/vm-206-disk-0"
            )
        self.assertFalse(any(r.category == "iscsi" for r in reasons), reasons)

    def test_non_vm_zvol_matches_iscsi_lun_by_device_path(self):
        """A non-Proxmox zvol exposed as a LIO block backstore is detected by device path."""
        tree_output = (
            "o- iscsi ....................................................... [Targets: 1]\n"
            "  o- iqn.2025-01.local:storage ................................. [TPGs: 1]\n"
            "    o- tpg1 ................................................. [no-gen-acls]\n"
            "      o- acls .................................................... [ACLs: 1]\n"
            "      | o- iqn.2025-01.local:compute ..................... [Mapped LUNs: 1]\n"
            "      |   o- mapped_lun0 ...................... [lun3 block/custom-lun (rw)]\n"
            "      o- luns .................................................... [LUNs: 1]\n"
            "        o- lun3 ........ [block/custom-lun (/dev/zvol/tank/custom-lun) (default_tg_pt_gp)]\n"
        )
        with mock_subprocess() as ms:
            self._mock_props = {
                "tank/custom-lun:type": "volume",
                "tank/custom-lun:mounted": "no",
                "tank/custom-lun:receive_resume_token": "-",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            ms.set_command_handler(
                r"targetcli /backstores/block ls",
                lambda _cmd, **_kw: self._make_completed(
                    "  | o- custom-lun .......... "
                    "[/dev/zvol/tank/custom-lun (4.0GiB) write-thru activated]"
                ),
            )
            ms.set_command_handler(
                r"targetcli /iscsi ls",
                lambda _cmd, **_kw: self._make_completed(tree_output),
            )
            reasons = gui_helpers.collect_dataset_busy_reasons("tank/custom-lun")
        iscsi = [r for r in reasons if r.category == "iscsi"]
        self.assertEqual(len(iscsi), 1)
        self.assertEqual(iscsi[0].data["bsname"], "custom-lun")
        self.assertEqual(iscsi[0].data["lun_info"], "iqn.2025-01.local:storage (LUN 3)")

    def test_backup_zvol_does_not_match_running_vm_via_qm_config(self):
        """A backup zvol with a matching basename is ignored when qm config points elsewhere."""
        import tempfile
        from unittest.mock import patch

        with tempfile.NamedTemporaryFile("w", delete=False) as cfg:
            cfg.write("zfspool: live-zfs\n\tpool threeamigos/proxmox\n")
            cfg_path = cfg.name
        self.addCleanup(os.unlink, cfg_path)

        qm_cfg = "scsi0: live-zfs:vm-105-disk-0,size=32G\nmemory: 4096\n"
        with (
            mock_subprocess() as ms,
            patch.object(
                gui_helpers,
                "_load_pve_zfspool_map",
                return_value=gui_helpers._load_pve_zfspool_map(cfg_path),
            ),
        ):
            self._mock_props = {
                "z40tb/threeamigos/proxmox/vm-105-disk-0:type": "volume",
                "z40tb/threeamigos/proxmox/vm-105-disk-0:mounted": "no",
                "threeamigos/proxmox/vm-105-disk-0:type": "volume",
                "threeamigos/proxmox/vm-105-disk-0:mounted": "no",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            ms.set_command_handler(
                r"qm status 105", lambda _cmd, **_kw: self._make_completed("status: running")
            )
            ms.set_command_handler(
                r"qm config 105", lambda _cmd, **_kw: self._make_completed(qm_cfg)
            )

            backup_reasons = gui_helpers.collect_dataset_busy_reasons(
                "z40tb/threeamigos/proxmox/vm-105-disk-0", for_export=True
            )
            live_reasons = gui_helpers.collect_dataset_busy_reasons(
                "threeamigos/proxmox/vm-105-disk-0", for_export=True
            )

        self.assertFalse(any(r.category == "vm" for r in backup_reasons))
        self.assertTrue(any(r.category == "vm" for r in live_reasons))

    def test_for_export_skips_clones_and_dormant_resume_token_but_catches_active_receive(self):
        """Export mode skips destroy-only clone/resume-token checks but flags active receives."""
        from unittest.mock import MagicMock

        repo = MagicMock()
        repo.list_export_dataset_props.return_value = [
            {
                "name": "tank/data",
                "ds_type": "filesystem",
                "mounted": "no",
                "mountpoint": "/tank/data",
                "sharenfs": "off",
                "sharesmb": "off",
            }
        ]
        repo.get_recursive_snapshot_clones.return_value = ["tank/clone"]
        repo.get_property.side_effect = lambda _ds, prop: (
            "1-resume-token" if prop == "receive_resume_token" else "-"
        )
        with mock_subprocess() as ms:
            ms.set_command_handler(
                r"ps -eo args=",
                lambda _cmd, **_kw: self._make_completed("zfs receive -uF tank/data\n"),
            )
            cache = gui_helpers.build_export_scan_cache(repo, "tank")
            reasons = gui_helpers.collect_dataset_busy_reasons(
                "tank/data", repo=repo, for_export=True, scan_cache=cache
            )
        categories = {r.category for r in reasons}
        self.assertEqual(categories, {"receive"})
        repo.get_recursive_snapshot_clones.assert_not_called()

    def test_build_export_scan_cache_batches_targetcli_once_for_many_backup_zvols(self):
        """Scanning a backup pool with many zvols invokes targetcli only once and finds zero blockers."""
        from unittest.mock import MagicMock

        rows = [
            {
                "name": f"z40tb/fivebays/threeamigos/proxmox/vm-{200 + i}-disk-0",
                "ds_type": "volume",
                "mounted": "-",
                "mountpoint": "-",
                "sharenfs": "-",
                "sharesmb": "-",
            }
            for i in range(15)
        ]
        repo = MagicMock()
        repo.list_export_dataset_props.return_value = rows
        targetcli_calls = []

        def handle_targetcli(cmd, **_kw):
            targetcli_calls.append(cmd)
            return self._make_completed(
                "\n".join(
                    f"  | o- vm-{200 + i}-disk-0 .... "
                    f"[/dev/zvol/threeamigos/proxmox/vm-{200 + i}-disk-0 (10G) activated]"
                    for i in range(15)
                )
            )

        with mock_subprocess() as ms:
            ms.set_command_handler(r"targetcli", handle_targetcli)
            ms.set_command_handler(r"ps -eo args=", lambda _cmd, **_kw: self._make_completed(""))
            cache = gui_helpers.build_export_scan_cache(repo, "z40tb")
            blockers = []
            for ds in cache.datasets:
                blockers.extend(
                    gui_helpers.collect_dataset_busy_reasons(
                        ds, repo=repo, for_export=True, scan_cache=cache
                    )
                )

        self.assertEqual(blockers, [])
        self.assertEqual(len(targetcli_calls), 1)
        self.assertEqual(targetcli_calls[0], ["targetcli", "/backstores/block", "ls"])
        repo.get_property.assert_not_called()

    def test_scan_cache_keeps_each_vms_answer_under_its_own_vmid(self):
        """A running VM's zvol is a holder through the cache; a same-named copy is not."""
        import tempfile
        from unittest.mock import MagicMock, patch

        with tempfile.NamedTemporaryFile("w", delete=False) as cfg:
            cfg.write("zfspool: live-zfs\n\tpool tank/proxmox\n")
            cfg_path = cfg.name
        self.addCleanup(os.unlink, cfg_path)

        live = "tank/proxmox/vm-105-disk-0"
        copy = "tank/backups/vm-105-disk-0"
        rows = [
            {
                "name": name,
                "ds_type": "volume",
                "mounted": "-",
                "mountpoint": "-",
                "sharenfs": "-",
                "sharesmb": "-",
            }
            for name in (copy, live)
        ]
        repo = MagicMock()
        repo.list_export_dataset_props.return_value = rows
        qm_calls = []

        def handle_qm(cmd, _kw, text):
            qm_calls.append(cmd)
            return self._make_completed(text)

        with (
            mock_subprocess() as ms,
            patch.object(
                gui_helpers,
                "_load_pve_zfspool_map",
                return_value=gui_helpers._load_pve_zfspool_map(cfg_path),
            ),
            # A Proxmox host: the cache asks for qm before any VM check runs.
            patch.object(gui_helpers.shutil, "which", return_value="/usr/bin/qm"),
        ):
            ms.set_command_handler(
                r"qm status 105", lambda c, **k: handle_qm(c, k, "status: running")
            )
            ms.set_command_handler(
                r"qm config 105",
                lambda c, **k: handle_qm(c, k, "scsi0: live-zfs:vm-105-disk-0,size=32G\n"),
            )
            ms.set_command_handler(r"targetcli", lambda _c, **_k: self._make_completed(""))
            ms.set_command_handler(r"ps -eo args=", lambda _c, **_k: self._make_completed(""))
            cache = gui_helpers.build_export_scan_cache(repo, "tank")
            holder = {}
            for _pass in range(2):
                for ds in (copy, live):
                    reasons = gui_helpers.collect_dataset_busy_reasons(
                        ds, repo=repo, for_export=True, scan_cache=cache
                    )
                    holder[ds] = any(r.category == "vm" for r in reasons)

        self.assertEqual(holder, {copy: False, live: True})
        # One status and one config probe: every later lookup is served by the cache.
        self.assertEqual(len(qm_calls), 2)

    def test_running_vm(self):
        with capture_logs() as logs, mock_subprocess() as ms:
            self._mock_props = {
                "pool/proxmox/vm-105-disk-0:mounted": "no",
                "pool/proxmox/vm-105-disk-0:receive_resume_token": "-",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            ms.set_command_handler(
                r"qm status 105",
                lambda _cmd, **_kw: self._make_completed("status: running"),
            )
            gui_helpers.diagnose_dataset_busy("pool/proxmox/vm-105-disk-0")
        self.assertTrue(any("VM 105 is RUNNING" in m for m in logs))

    def test_nfs_share(self):
        with capture_logs() as logs, mock_subprocess() as ms:
            self._mock_props = {
                "pool/fs:mounted": "no",
                "pool/fs:receive_resume_token": "-",
                "pool/fs:sharenfs": "rw=@192.168.1.0/24",
                "pool/fs:sharesmb": "off",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            gui_helpers.diagnose_dataset_busy("pool/fs")
        self.assertTrue(any("shared via NFS" in m for m in logs))

    def test_fallback(self):
        with capture_logs() as logs, mock_subprocess() as ms:
            self._mock_props = {
                "pool/fs:mounted": "no",
                "pool/fs:receive_resume_token": "-",
            }
            ms.set_command_handler(r"zfs get -H -o value", self._zfs_get_handler)
            gui_helpers.diagnose_dataset_busy("pool/fs")
        self.assertTrue(any("No specific cause identified" in m for m in logs))


class TestLioParsers(unittest.TestCase):
    """Direct unit coverage for the targetcli output parsers behind iSCSI matching."""

    def test_backstore_parser_keys_on_full_device_path(self):
        raw = (
            "Storage Object: /backstores/block\n"
            "  o- vm-206-disk-0 .......... "
            "[/dev/zvol/threeamigos/proxmox/vm-206-disk-0 (32.0GiB) write-thru activated]\n"
            "  o- custom-lun ............ [/dev/zvol/tank/custom-lun (4.0GiB)]\n"
        )
        self.assertEqual(
            gui_helpers._parse_lio_backstores(raw),
            {
                "/dev/zvol/threeamigos/proxmox/vm-206-disk-0": "vm-206-disk-0",
                "/dev/zvol/tank/custom-lun": "custom-lun",
            },
        )

    def test_backstore_parser_ignores_lines_without_a_device(self):
        raw = "Storage Object: /backstores/block\n  o- header-only .... (no device)\n"
        self.assertEqual(gui_helpers._parse_lio_backstores(raw), {})
        self.assertEqual(gui_helpers._parse_lio_backstores(""), {})

    def test_lun_entry_parser_skips_mapped_lun_acl_lines(self):
        """ACL 'mapped_lun' rows mirror TPG luns and must not be mistaken for them."""
        self.assertIsNone(
            gui_helpers._extract_lun_entry("  o- mapped_lun0 ... [lun3 block/x (rw)]")
        )
        self.assertEqual(
            gui_helpers._extract_lun_entry("  o- lun3 ... [block/vm-105-disk-0 (/dev/zvol/x)]"),
            ("vm-105-disk-0", "3"),
        )

    def test_lun_map_reads_nested_tree_without_per_target_queries(self):
        """A full /iscsi tree yields the LUN map from one call (no fallback per-target ls)."""
        tree = (
            "o- iscsi .... [Targets: 1]\n"
            "  o- iqn.2025-01.local:storage .... [TPGs: 1]\n"
            "    o- tpg1 ....\n"
            "      o- acls .... [ACLs: 1]\n"
            "      | o- iqn.2025-01.local:compute .... [Mapped LUNs: 1]\n"
            "      |   o- mapped_lun0 ... [lun3 block/custom-lun (rw)]\n"
            "      o- luns .... [LUNs: 1]\n"
            "        o- lun3 ... [block/custom-lun (/dev/zvol/tank/custom-lun)]\n"
        )
        with mock_subprocess() as ms:
            ms.set_command_handler(
                r"targetcli /iscsi ls", lambda _cmd, **_kw: self._completed(tree)
            )
            lun_map = gui_helpers._collect_lio_lun_map()
        self.assertEqual(lun_map, {"custom-lun": "iqn.2025-01.local:storage (LUN 3)"})

    def test_lun_map_falls_back_to_per_target_listing(self):
        """A bare IQN listing falls back to the per-target luns ls, as older output shapes need."""
        with mock_subprocess() as ms:
            ms.set_command_handler(
                r"targetcli /iscsi ls",
                lambda _cmd, **_kw: self._completed("iqn.2025-01.local.storage\n"),
            )
            ms.set_command_handler(
                r"targetcli /iscsi/iqn.2025-01.local.storage/tpg1/luns ls",
                lambda _cmd, **_kw: self._completed("  | o- lun0  [block/vm-105-disk-0]"),
            )
            lun_map = gui_helpers._collect_lio_lun_map()
        self.assertEqual(lun_map, {"vm-105-disk-0": "iqn.2025-01.local.storage (LUN 0)"})

    @staticmethod
    def _completed(stdout):
        import subprocess

        return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")

    def test_storage_cfg_zfspool_map_and_config_reference(self):
        import tempfile

        cfg = (
            "dir: local\n\tpath /var/lib/vz\n\n"
            "zfspool: live-zfs\n\tpool threeamigos/proxmox\n\tcontent images,rootdir\n"
        )
        with tempfile.NamedTemporaryFile("w", delete=False) as handle:
            handle.write(cfg)
            path = handle.name
        self.addCleanup(os.unlink, path)
        mapping = gui_helpers._load_pve_zfspool_map(path)
        self.assertEqual(mapping, {"live-zfs": "threeamigos/proxmox"})

        live = "scsi0: live-zfs:vm-100-disk-0,size=32G\n"
        self.assertTrue(
            gui_helpers._vm_config_references_dataset(
                live, "threeamigos/proxmox/vm-100-disk-0", mapping
            )
        )
        self.assertFalse(
            gui_helpers._vm_config_references_dataset(
                live, "z40tb/threeamigos/proxmox/vm-100-disk-0", mapping
            )
        )

    def test_transfer_matcher_distinguishes_send_receive_and_unrelated(self):
        target = "tank/data"
        cmds = [
            "zfs send -Rw tank/data@s1",
            "/usr/sbin/zfs receive -uF tank/data",
            "zfs send -Rw tank/data/child@s1",
            "vim tank/data",
        ]
        self.assertEqual(gui_helpers._dataset_active_transfers(target, cmds), (True, True))
        self.assertEqual(gui_helpers._dataset_active_transfers("other/fs", cmds), (False, False))


if __name__ == "__main__":
    unittest.main()
