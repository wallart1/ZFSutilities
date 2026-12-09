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

---

## GLOSSARY.md: two entries sit outside the alphabetical order

- Where: `GLOSSARY.md`. `device filter` stands before `deferred
  destruction` and `DEL`. `initramfs` stands before `idle bound` and
  `in-place edit`. Seen 2026-12-09, while two entries were added to the
  file.
- Cause: the glossary sorts its headings by lower-cased characters, and a
  hyphen sorts before the letters. The usual check compares each heading
  with the next one. That check finds the two pairs that touch. It cannot
  see that `initramfs` belongs after `in-place edit`, because `idle bound`
  stands between them.
- What is fine today: every entry is present and complete. Only the order
  is wrong, so a reader who scans by alphabet may overlook an entry.
- Why it matters: the glossary is the index that decodes reports. In
  alphabetical order, a reader finds a term without searching.
- Fix direction: move `device filter` after `DEL`. Move `initramfs` after
  `in-place edit`. Both are block moves that change no text. Check the
  result with a sort of all headings, not only of neighbouring pairs.

---

## Tests: a parallel full run can lose a live suite's mock state directory (`test-zfshold` failed that way)

- Where: `tests/test-lib.sh`, the sweep for stale mock state directories
  that runs when the library is sourced (the loop over
  `/tmp/mock_zfs_state_*`). Seen 2026-12-09, in a full run without soaks
  on the development host.
- Symptom: `test-zfshold` failed while other suites ran in parallel. From
  its second test on, the suite's mock state directory
  `/tmp/mock_zfs_state_<pid>` was gone, so the suite could not read or
  write its `holds` file. Run on its own, the suite passed. The same code
  passed in CI on 2026-12-09.
- Cause: not established. The sweep removes every mock state directory
  whose owning process no longer answers `kill -0`. A sweep that runs in
  another suite, or in a child process that sources `test-lib.sh`, is the
  likeliest way for a live suite's directory to disappear.
- What is fine today: a standalone run and CI are green. Only the parallel
  full run on the development host showed the failure.
- Why it matters: a full run can turn red with no change in the
  repository, and the report then names a suite that has no defect.
- Fix direction: run the full suite again and note which suites share a
  parallel batch with `test-zfshold`. Then make the sweep leave a live
  suite's directory alone, or give each suite a directory that no other
  process can mistake for stale.
- Side find: with the suite's clock file missing, the mocked `date`
  printed nothing. The headless-deadline comparison in `bin/zfshold` then
  stopped with a bash arithmetic syntax error instead of a log line.
