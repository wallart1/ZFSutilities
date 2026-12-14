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

---

## `test_disks_dialogs_realized` fails once under full-suite xdist load (dataset-list sizing in the private Xvfb)

- Where: `tests/python/test_disks_dialogs_realized.py` → `disks_dialogs_realized_check.py`, `_check_real_migrate_dialog`. Seen 2026-12-09 in one full-suite run: the dataset list measured 75px of rows in 35px, then a `KeyError: 'dataset_rows'` hid the cause.
- Passes alone (both tests, 4 seconds), so it is load-sensitive (a layout measured before the window settled), not a product failure.
- Fix direction: make the check wait for the window to settle (an idle-drain loop, as the other realized checks do) before measuring, and report the measured values instead of raising `KeyError` when the outcome is incomplete.

---

## `runlock-lib.sh`: ShellCheck SC2012 (info) on the orphan fence's run listing

- Where: `tests/integrated/lib/runlock-lib.sh`, `itf_runlock_orphan_fence`: `ls -1d "$runs_dir"/run-* | sort -r` feeding the candidate loop. ShellCheck reports SC2012 (info level, "use find instead of ls"). Seen 2026-12-09; the warning-level gate passes.
- Not a defect today: run directory names are generated (`run-<timestamp>-<name>`) and contain no unusual characters.
- Fix direction: replace the `ls | sort -r` with a glob-sorted loop (the glob already expands in name order; iterate it in reverse) or `find -print0 | sort -zr`, and keep the newest-first order the fence relies on.

---

## Raw `ssh root@host bash -s` payloads outside `on_storage` / `on_compute` are not stopped by an interrupt

- Where: bin/ scripts that call `ssh … bash -s` directly (for example `remove-vm`, `attach-vm-disk`, `move-vm-disk`, `sever-vm-clone`, `repair-iscsi-luns`, `clone-vm`, `zfsclone-vm`, `rename-vm-disk`, and `run_on_storage` in `ensure-restored-vm-iscsi`). Seen 2026-12-09 while fixing the archive-vm interrupt.
- Cause: a killed local ssh client leaves the remote payload running (no terminal to hang up). `on_storage` / `on_compute` now tag each run and stop its tree on the node when the local script is interrupted (`_node_ssh_payload`); these direct sites bypass that path.
- Fix direction: route them through `_node_ssh_payload` (or `on_storage` / `on_compute`) one script at a time, keeping each script's tests' ssh stand-ins working.

---

## `archive-vm` line 282: ShellCheck SC2295 (info)

- Where: `bin/archive-vm`, `vol_tail="${vol_base#vm-${vmid}-disk-}"`. Info level; the warning-level gate passes.
- Fix direction: quote the inner expansion: `${vol_base#vm-"${vmid}"-disk-}`.

---

## `test_stale_cron_line_redirect_is_silenced` fails once under full-suite load (cron log not empty)

- Where: `tests/python/test_profile_runner.py`, `test_stale_cron_line_redirect_is_silenced` (line ~3686). Seen 2026-12-09 in one full-suite run: the fenced cron log held a one-line message that named a library path under another checkout's `python/` directory instead of being empty.
- Passes alone (all 152 tests in the file), so it is load- or environment-sensitive, not caused by the archive-vm changes of the same day.
- Fix direction: find which module prints that path at import (likely a path-resolution warning that depends on the working directory or an inherited environment variable) and either silence it under the fence or make the test hermetic.

---

## `j22` `survey_recipe_zfssend` fails when an earlier item leaves a `nextsnap_*` file

- Where: `tests/integrated/journeys/survey-lib.sh`, `survey_recipe_zfssend`. Observed 2026-12-13 in `run-20261213-154233-j22-function-survey` (`items/cli-zfssend.log`): `cli-zfssendoffsite` ran three seconds earlier and left `/run/zfsutilities/nextsnap_zfssnapbuild_`; `zfssnapbuild` then prompted to reuse that prior snapshot name, consuming `survey_recipe_zfssend`'s single newline feed so `zfssend` hit EOF before copying.
- Fix direction: clear `/run/zfsutilities/nextsnap_*` before invoking `./bin/zfssend` (matching `survey_recipe_zfsdailybackup`), and wire `_survey_busy_lock_refusal` into `survey_recipe_zfssend` for busy worlds where `zfssend` contends with the background backup on `$SURVEY_DS`.

---

## `j22` CLI item loop drops the archived response profile (`IFS=$'\t'` collapses adjacent tabs)

- Where: `tests/integrated/journeys/j22-function-survey.journey`, Stage I `while IFS=$'\t' read -r id kind _name _page profile`. Observed 2026-12-13 in `run-20261213-154233-j22-function-survey`: CLI rows in `survey-items.tsv` carry an empty `page` column (`id\tcli\tname\t\tprofile`), and bash treats tab as IFS whitespace and collapses consecutive tabs, shifting `profile` into `_page` and leaving `profile` empty for every CLI item.
- Fix direction: parse `survey-items.tsv` lines without IFS whitespace collapsing (for example, `awk` or a non-whitespace delimiter / sentinel `-` for empty `page` in `sample.py`) and add a regression test in `tests/test-itf-survey-journey` proving CLI items receive their archived profile.
