# This file is maintained by AI coding agents. It contains open pre-existing (out-of-scope) items that it discovers in the course of other development activies.

---


## stewie: a default ACL entry on the log directory denies the non-root account the logs

- Where: the storage node stewie (site state, not the repository). `/var/log/zfsutilities` carries the default ACL entry `user:dan:--x`, so every file created there inherits it as an access entry whose effective rights are none (`user:dan:--x  #effective:---`); a named-user entry outranks the file's world-readable `other::r--`. `cron.log` and `scrub-manager.log` are the two that matter: both return "Permission denied" to the non-root account (re-verified read-only 2026-12-05; the compressed rotations carry no ACL and read fine). The repository sets no ACL anywhere; `python/logrotate_manager.py` documents the opposite intent: every generation stays readable by non-root users (`create 0644 root root`).
- Symptom: an investigation as the non-root user cannot read the cron log or the scrub-manager event log, and must work from `journalctl` and code instead.
- Fix direction (root on the node; an agent may look but not change). Look first: `getfacl -p /var/log/zfsutilities /var/log/zfsutilities/sessions /var/log/zfsutilities/*.log`. The default entry goes first, or every new log and rotation inherits the blocking entry again: `setfacl -d -x u:dan /var/log/zfsutilities`. Then drop it where it already is: `setfacl -x u:dan /var/log/zfsutilities/*.log` (add the sessions directory and its files if `getfacl` shows the entry there). No `chmod` is needed: the files are already mode 0644, and the directory's access entry `user:dan:r-x` grants nothing beyond its 0755 bits.
- 0.145.3 ships the repair: `node-fixups-0.145.3` (task `log-acl`, installation guide, "Node follow-up tasks after activating 0.145.3") removes the entries as root on the node. The entry stays here until the node has been checked after the deploy.

---


## tweety: the installed VM-config mirror unit predates the documented one

- Where: the compute node tweety (site state, not the repository). The unit `/etc/systemd/system/pve-guest-config-mirror.service` on the node still has the earlier `ExecStart`, which removes the mirrored files before it copies.
- Consequence: a run that fires while `pve-cluster` is restarting (a cluster restart or an upgrade) finds `/etc/pve` unpopulated, fails, and leaves the mirror empty — and an empty mirror reads as "no VMs". Seen 2026-12-06 during the `apt full-upgrade`: readers had no configs for 46 minutes, until the hourly run refilled the mirror.
- Fixed in the documentation 2026-12-06: the unit in `docs/docs/installation/index.md` (the optional `pve-guest-config-mirror` setup block) now builds each copy in a staging directory, replaces the mirror only after every config was copied, and ends failed with the mirror untouched when the source is missing.
- Fix direction (root on the node; an agent may look but not change): install the documented unit there. Re-run the setup block from the guide with `<node>` and `<reader>` filled in, then `systemctl daemon-reload` and `systemctl start pve-guest-config-mirror.service`. The staging directory it adds is `/var/local/pve-guest-configs.staging`.
- 0.145.3 ships the repair: `node-fixups-0.145.3` (task `mirror`, installation guide, "Node follow-up tasks after activating 0.145.3") rewrites the installed `ExecStart` line as root on the node and restores the previous unit when the first run fails. The entry stays here until the node has been checked after the deploy.

---


## tweety: the host's LVM scan sees the volume groups inside the ITF base VMs (duplicate `VG name` warnings)

- Where: the compute node tweety (site state, not the repository). `update-grub` prints `WARNING: VG name pve is used by VGs …` and `WARNING: VG name itfvg is used by VGs …` after every kernel install. Seen 2026-12-06.
- Cause: zfstestvm1 and zfstestvm2, the two VMs that host the ITF, each run their own Proxmox. Their disks are iSCSI LUNs from stewie. The host logs those LUNs in before it hands them to the VMs, so the host's own LVM scan also reads the groups inside them. Verified read-only 2026-12-06 from the device database:
    - `pve` exists three times. One is the host's own group, on the local NVMe (`nvme0n1p3`). The other two sit inside the ITF VMs' Proxmox system disks: zfstestvm1 (VM 211) on threeamigos LUN 19, and zfstestvm2 (VM 212) on LUN 29 (50G each, physical volume on partition 3).
    - `itfvg` exists twice, inside the ITF VMs' second disks: zfstestvm1 on threeamigos LUN 32, and zfstestvm2 on LUN 33 (200G each: a 20G ext4 partition and a 180G physical volume).
    - The VM behind each LUN was read from the dan-readable config mirror on tweety (2026-12-06).
- What is fine today: the warnings are advisory. The boot menu was generated and every kernel was found. The host has activated none of the guest groups. Its only device-mapper devices are `pve-root` and `pve-swap`. The duplicate `pve` on LUN 19 was already there when the host booted on 2026-11-26. Not established: which rule keeps the host from activating a guest group, and whether that holds on every boot.
- Why it matters: a volume group must be active on one system only. If the host ever activated a group that a VM is using, both would write its metadata. The shared names also make a host LVM command that names `pve` ambiguous.
- Fix direction (root on the node; an agent may look but not change). The clean route is a host filter, because tweety's own group lives only on the local NVMe and every VM disk arrives as an iSCSI LUN. Extend the `global_filter` line in `/etc/lvm/lvm.conf`, which today excludes only `zd*` and `rbd*` devices. Prove a candidate before editing anything, because a wrong filter can leave the host unbootable: `pvs --config '…'` lists the physical volumes LVM would still see, and the right filter silences the warning while still listing `nvme0n1p3`. Try a reject of the iSCSI device names first. If LVM still takes the disks through their `/dev/sdX` names, use an allow-list of the NVMe alone. After the edit, run `update-initramfs -u -k all` (the initramfs carries its own `lvm.conf`, and root is a logical volume), confirm the copy with `lsinitramfs`, and reboot in a window. The alternative is renaming the groups from inside each VM. It leaves the host untouched but changes each VM's boot and storage configuration. Do not rename or activate a guest group from the host: the names are ambiguous there, and the change lands under a running VM.
- 0.145.3 ships the repair: `node-fixups-0.145.3` (task `lvm-filter`, installation guide, "Node follow-up tasks after activating 0.145.3") builds the allow-list from the devices that back the active volumes of the root's group, proves it with LVM before the file is written (the filtered scan lists exactly those devices, the root's group stays whole, no duplicate-name warning remains), refreshes every initramfs image and reads its copy back, and restores the previous file when any step fails. The task refuses while a hidden group is active on the host, and has nothing to do on a node whose root filesystem is not on a logical volume. The entry stays here until the node has been checked after the run (the reboot that proves the boot path is the operator's).
- Acceptable to leave in place: nothing fails today, and the warnings alone are not a reason to edit a boot-critical file by hand.


## test-backup-settings: a passing test prints a stray `find` error

- Where: `tests/test-backup-settings`. The full test run of 2026-12-08 printed `find: '/tmp/tmp.0wOudNYJ4u/threeamigos/settings-backups': No such file or directory` in the middle of a test that passed (the one after "A refused mode step skips the pool, and the WARN carries chmod's error"). The suite was not changed in the 0.145.3 cycle.
- Why it matters: the line is noise in the test output, and it hides a search that ran before its directory existed. Either the test or the code it drives looks under `settings-backups` earlier than the directory is made.
- Fix direction: find the `find` that names `settings-backups` on a pool root the mock world has not created yet (the suite has several, around its lines 351, 640 and 892), and create the directory first or search from the pool root with `-path`.


## Code lines over 100 characters outside the 0.145.3 change set

- Where: files the 0.145.3 cycle did not touch. The coding policies limit a code line to 100 characters; these lines predate the cycle and were left alone at the 0.145.3 wrap-up, which covers the cycle's own changes.
- Files: `bin/startdocserver`; `lib/installer-lib.sh`; `python/alignment_analysis.py`, `disk_surface_test.py`, `pool_actions.py`; `share/cache-warm/cache-status.sh`, `monitor-cache.sh`, `warm-cache.sh`; `share/dev/validate-guestfs-probe.sh`; `tests/run-tests`; `tests/integrated/lib/template-lib.sh`; `tests/integrated/survey/world-stage.sh`; the Python suites `test_alignment_realized`, `test_alignment_stats` (fixed-width table fixtures), `test_gui_infrastructure`, `test_pool_actions`, `test_pool_create_wizard`, `test_pool_growth_dialogs`, `test_pool_migrate_dialogs`, `test_zfs_diagnostics`; the bash suites `test-itf-template`, `test-zfs-send-receive-encrecv`, `test-setup-iscsi-targets`, `test-reconcile-iscsi-state`, `test-zfsresume`, `test-zfsrestoresendstream`, `test-unarchive-vm`, `test-test-lib`, `test-switch-version`, `test-itf-report`, `test-iscsi-restore-luns`, `test-iscsi-recover-encrypted-luns`, `test-installer-flows`.
- Fix direction: wrap each line without changing the value it produces. In bash, an assignment is one word: the pieces must touch (`"a"\` then `"b"` at column 0), and ShellCheck SC2140 fires on adjacent quoted strings, so an array joined with `"${arr[*]}"` is the safer form for a long string.
