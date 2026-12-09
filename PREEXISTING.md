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
- Acceptable to leave in place: nothing fails today, and the warnings alone are not a reason to edit a boot-critical file.

---

## `dimmed_modal` dims windows through GTK calls deprecated since 3.8

- Discovered 2026-12-06 (pub lane, 0.145.3 wrap-up), as two `DeprecationWarning` lines in the Python test output.
- Where: `python/gui_helpers.py`, `dimmed_modal`. It reads and sets each window's opacity with `Gtk.Window`'s own `get_opacity` and `set_opacity`, which GTK deprecated in favor of `Gtk.Widget`'s. The file is unchanged since 0.145.2.
- Consequence: none today — the calls work on GTK 3.24 — but every use logs a deprecation warning, and the coding policies rule out deprecated features. The quit-wait dialog of 0.145.3 uses the helper, so the warning now shows in the quit path's tests as well.
- Fix direction: call the widget methods (`Gtk.Widget.set_opacity(window, …)`), or dim with a layer inside the window instead of the window's opacity. Decide it at the lane merge, where the other lane's modal-dialog design lands, so the helper is not changed twice.
