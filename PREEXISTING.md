# This file is maintained by AI coding agents. It contains open pre-existing (out-of-scope) items that it discovers in the course of other development activies.

---

## CI: the test and soak jobs follow a runner image that changes on its own

- Where: `.github/workflows/tests.yml`, jobs `test` and `soak`
  (`runs-on: ubuntu-latest`). The `lint` job is pinned to `ubuntu-24.04`.
  Seen 2026-12-09, in the CI runs of the 0.145.3 release.
- Cause: `ubuntu-latest` now resolves to the ubuntu-26.04 image (runner
  image 20261129.15). It carries Python 3.14 and a newer coreutils than
  Ubuntu 24.04, which the dev container builds and which the development
  host matches. Two tests of `tests/python/test_process_control.py`
  behaved differently there: `tail -f /dev/zero` wrote its input out
  instead of keeping it in memory, and a `tail -f` that follows standard
  input at its end did not stay alive. Both tests were made independent
  of that difference on 2026-12-09.
- What is fine today: the suite runs on either system.
- Why it matters: a run can turn red or green with no change in the
  repository, and a failure that appears only on the newer image cannot
  be reproduced on the development host or in the dev container.
- Decision for the owner: pin both jobs to `ubuntu-24.04`, as `lint` is,
  so that CI judges every change on the system the change was written on,
  and move the three pins together when the dev container moves. Or keep
  following the newest image on purpose; then say so in a comment and in
  `developer-guide/testing.md`, and add an Ubuntu 26.04 leg to the dev
  container.
- 2026-12-13: checked `.github/workflows/tests.yml`; `test` and `soak`
  remain on `ubuntu-latest`. Still awaiting the owner's decision.
- 2026-12-14: checked again; unchanged (`test` and `soak` on
  `ubuntu-latest`, `lint` on `ubuntu-24.04`). Still awaiting the owner's
  decision.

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
- 2026-12-09: the dry run on the node, with the corrected task, names exactly the four devices above (two `itfvg`, two guest `pve`) as what the filter would hide, proposes admitting only the local NVMe partition, and passed its three LVM proofs. Not applied yet: the apply and the reboot that proves the boot path are the operator's. The entry stays until then.
- 0.145.3 ships the repair: `node-fixups-0.145.3` (task `lvm-filter`, installation guide, "Node follow-up tasks after activating 0.145.3") builds the allow-list from the devices that back the active volumes of the root's group, proves it with LVM before the file is written (the filtered scan lists exactly those devices, the root's group stays whole, no duplicate-name warning remains), refreshes every initramfs image and reads its copy back, and restores the previous file when any step fails. The task refuses while a hidden group is active on the host, and on a node where the root's disk carries a name the kernel gives in the order it finds the disks (the storage node's boot disk is named that way, so the task will refuse there if that node's LVM sees another group); it has nothing to do on a node whose root filesystem is not on a logical volume. The entry stays here until the node has been checked after the run (the reboot that proves the boot path is the operator's).
- Acceptable to leave in place: nothing fails today, and the warnings alone are not a reason to edit a boot-critical file by hand.
- 2026-12-13: re-verified read-only on tweety — `/etc/lvm/lvm.conf` still carries only the `zd*`/`rbd*` `global_filter` (unchanged since 2026-01-13), the host has been up since 2026-11-26, and it runs 0.145.3. Still awaiting the operator's apply and reboot.
- 2026-12-14: re-verified read-only on tweety — `/etc/lvm/lvm.conf` is unchanged since 2026-01-13 (so it still carries only the `zd*`/`rbd*` filter), the host has been up since 2026-11-26, and it runs 0.145.3. Still awaiting the operator's apply and reboot.

---

## The installer flows still ship raw `ssh … bash -s` payloads

- Where: `bin/uninstall-zfsutilities`, the fallback that runs the local copy of the uninstaller on a peer that has no deployed copy (`ssh -o ConnectTimeout=5 "root@$peer" "bash -s$remote_flags" < "$0"`); and the three pre-deployment legs `bin/upgrade-zfsutilities` runs on a remote host over its own connection master (`remote_ssh "$host" bash -s -- __scan`, `__baseline` and `__salvage`).
- Seen 2026-12-14, while routing the worker payloads of the VM-disk and iSCSI scripts through `node_ssh_bash_s` (`lib/node-lib.sh`). That closed the rest of the class the earlier entry described: those payloads now carry a run tag, and an interrupt of the script stops them on the node.
- Why these were left as they are: none of them is a worker. The uninstaller is a sequence of its own stages, and each upgrade leg is bookkeeping that runs right before a deployment is allowed to start (a scan manifest, a baseline manifest, a copy of locally modified files); a leg that fails aborts the upgrade. Each is short, and each is better finished than stopped half-written.
- Decision for the owner: leave them as they are (then remove this entry), or have an interrupt stop them too. Stopping them means an interrupted upgrade can also lose the half-written manifest or salvage it stopped.
- 2026-12-14: awaiting the owner's decision.
