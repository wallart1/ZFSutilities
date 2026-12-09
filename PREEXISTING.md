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

## Payload e2e steps load `~/bashinit`, which can name another checkout's helpers

- Discovered 2026-12-05 while adding the lock-conflict payload scenarios (interactive Run Now).
- Every GUI payload opens with `source ~/bashinit` (`python/command_builders.py`), and `PtyExecutor.ensure_bashinit()` in `tests/python/e2e_support.py` creates that link only when it is missing.
- On a host with several checkouts the link names one of them. Here `~/bashinit` resolves to `zfsutilities-pub/bin/bashinit`, so a payload e2e run in this checkout mixes this checkout's scripts (`mydir="<this checkout>/bin"`) with the other checkout's helper functions.
- The mix is silent while the two helper libraries agree. It shows only when a helper exists in one checkout alone: the new pool-free lock-menu scenario failed here with `stdin_is_interactive: command not found` until it was pointed at this checkout's `bashinit` by name.
- A passing payload e2e result therefore does not establish that this checkout's `bashinit` works, and a failing one can blame the wrong checkout.
- Established by resolving the link and by that failing run; the silent case was not reproduced (nothing fails in it).
- The ITF guest is not affected: journey j11 installs the tree under test, so the link and the scripts are the same files.
- Fix direction: make `ensure_bashinit()` a precondition — the link's target must have the same content as this checkout's `bin/bashinit`; otherwise skip (pytest) or fail (guest driver) naming both trees.

---

## Min Age is enforced on a Retain Count of 0

The Retention tab's status line warns "Bucket 'd': Min Age 30d has no effect
when Retain Count is 0." (`python/retention_page.py`,
`_update_ret_status`), and `docs/docs/user-guide/gtk-gui.md` says the same
under the editor table's Min Age bullet. The code disagrees: `bin/zfsretain`
Phase 2 hands the bucket's `minage` to `delsnap` whatever the retain count
is, and `bin/zfsdelsnap` keeps any snapshot younger than that minimum. A
zero-retention bucket with a minimum age therefore keeps its young snapshots
until they age out.

Verified 2026-12-05 against the unit harness: a `d` bucket with
`retain=0`, `minage=30` selects its snapshot and passes `30` to `delsnap`.

Decide which side is right: correct the status line and the guide to match
the code (a minimum age delays a zero-retention deletion), or make
`retain=0` bypass the age gate. Not changed here — unrelated to the task
that found it.

---

## The pools-suite full-copy scenarios have not run on real ZFS

`tests/integration/test-zfs-send-receive-pools` carries
`test_full_copy_without_intermediates` and `test_full_copy_with_intermediates`
for the `dointermediates='N'` full-copy fix. They need root and the
`zfstest` pools, so the dev-host run skips them, and no ITF journey runs
that suite. The engine change is pinned by unit tests against the mock
(`tests/test-zfs-send-receive-dryrun`), and both forms are proven on real
pools elsewhere: the payload e2e scenario
`offsite-first-copy-single-snapshot` (the `j11-payload-e2e` journey) and
the j22 `zfssend` / `zfsrestore` recipes (single snapshot; whole history).

Run them once before relying on the single-stream form on a production
pool, under sudo on the dev host:

    sudo tests/integration/test-zfs-send-receive-pools

---

## The refused-resume change has not run on real ZFS

A run now waits for a receive that is still writing the destination when
ZFS refuses to start a resume, sets that dataset aside, and keeps going
(`lib/transfer-lib.sh`, both engines); `zfshold` holds a snapshot only
when the other pool has it (its fourth argument). Unit tests pin all of
it against the mock `zfs` (`tests/test-transfer-lib`,
`tests/test-zfs-send-receive-resume`, `tests/test-zfs-migrate-send`,
`tests/test-zfshold`, `tests/python/test_offsite_runner.py`), but the
proofs that need real ZFS have not run:

- `offsite-resume-refused-while-receive-live`
  (`tests/python/e2e_support.py`): a real receive left running, the run
  waiting it out, the holds that follow the data, and the next run
  resuming from the token.
- The hold scenarios that go through `zfshold` with its fourth argument
  (`holds-roundtrip` and the offsite chain steps).

Both belong to the full scenario set of the `j11-payload-e2e` journey;
that journey has not run since the change. On the dev host the same
scenarios run under sudo:

    sudo tests/python/test_offsite_e2e.py

The unit harness refuses a resume by text, so only a real kernel EBUSY
shows whether the classification and the process-table probe see what
production saw on 2026-12-04.

---

## Copy row includes hidden trailing columns on two tables

Right-click **Copy row** copies every store column from the first rendered
one to the end of the store. Hidden columns that lead are skipped through
the `offset` argument of `append_treeview_copy_items`
(`python/gui_helpers.py`; the Enclosures table passes `offset=1`). Hidden
columns that trail are copied:

- The Dashboard's Tasks table (`python/dashboard_page.py`): the copied row
  ends with the hidden state, task key, log file, and completed key, and
  its Status cell copies the Pango markup rather than the text shown.
- The Disks tab's Disk Inventory (`python/disks_page.py`): the copied row
  ends with the hidden selection-highlight flag (`True`/`False`).

Read from the code 2026-12-05: both stores hold one or more columns more
than their views render, and no argument stops the row before them. The
Datasets tree alone is cut by hand (`n_cols = min(n_cols, 7)` in the same
helper).

Fix: derive the copied range in `append_treeview_copy_items` from the
columns the view renders (the first and last store column any renderer
reads), so no caller passes column bookkeeping; that also retires the
  hand-written 7 and the Enclosures table's `offset=1`. Not changed here:
  the task that found it fixed the Enclosures table only.

---

## The backup destination gate refuses paths under a never-mounted dataset

`validate_dest_mount_chain` (`python/zfs_repository.py`) refuses an rsync
destination whenever a dataset whose mountpoint lies on the destination
path reports `mounted=no`. A dataset with `canmount=off` is never mounted
by design, so every destination beneath it is skipped, and the message
says "mount it before writing", which cannot be done. The files would
have landed on the next mounted dataset up, or in the mounted child
dataset.

Reproduced 2026-12-06 on the unit harness: `tank` mounted, `tank/media`
canmount=off and unmounted, `tank/media/x` mounted. The destination
`/tank/media/x/backup` answers `(False, 'dataset tank/media covers
/tank/media but is not mounted; mount it before writing to
/tank/media/x/backup', None)`. stewie has no `canmount=off` dataset, so
nothing is affected there.

Decide: let the gate skip `canmount=off` datasets — ZFS can never mount
them, so they can never cover anything — and take the next mounted
dataset up as the base, or keep the refusal and reword the message.
Either way `docs/docs/user-guide/profiles.md` ("A dataset on the
destination path that is unmounted … refuses that step") follows. Not
changed here: the mount-order work only adds a Repair Mount Order pointer
for datasets ZFS can mount, and left this refusal as it was.

---

## Nine lines over the 100-character limit sit in files this cycle touched

The coding policies limit a line to 100 characters
(`docs/docs/developer-guide/coding-policies.md`). The lines below were
already over the limit at the last release; the 0.145.3 wrap-up found them
while checking the files this cycle changed and left them alone, since
they are not new code. All are string literals that no tool rewraps:
`ruff format` never splits a string, `ruff check` does not select the
line-length rule, and no linter measures the bash test files.

- `bin/zfssendoffsite` (1 line): the `includes=(...)` list of step 4.
- `python/backup_page.py` (3 lines): the `startwith`, `autoresume` and
  `receive_F_option` entries of `_BACKUP_VAR_TOOLTIPS`.
- `python/offsite_page.py` (2 lines): the `startwith` and `receive_F_option`
  entries of `_OFFSITE_VAR_TOOLTIPS`.
- `python/datasets_page.py` (1 line): the lock-conflict WARN in
  `on_datasets_sever_clone`.
- `python/disks_page.py` (1 line): the "SMART overall-health verdict" header
  tip of the Disk Inventory in `create_disks_page`.
- `python/profile_dialogs.py` (1 line): the "nothing to rewrite" log line
  in `_build_rewrite_command`.

The same class exists code-wide: at the last release, 142 lines in 73 files
under `bin/`, `lib/`, `python/` and `tests/` were over the limit (counted by
characters, 2026-12-06). Fix: wrap each by hand — an implicit string
concatenation in Python, a backslash continuation in bash. The
`bin/zfssendoffsite` line belongs to the site-owned orchestrator, so the
site wraps it.

---

## Two test files fail when they share one pytest process

`tests/python/test_backup_page.py` followed by `tests/python/test_datasets_page.py`
in ONE pytest process fails
`TestCreateDatasetsPage::test_search_controls_carry_tooltips` with
`AttributeError: 'function' object has no attribute 'call_args_list'`: the
Datasets page's search widgets are then built with a `Gtk` that is no
longer the shared mock, so `set_tooltip_text` is a real method. Each file
passes alone, and `tests/run-tests`, which gives each suite its own
process, is unaffected.

Reproduced 2026-12-06 on a clean export of b96d9e2 (0.145.1), so it
predates the 0.145.3 work. Same class as the ordering flakes fixed in
0.135.0: every GUI context in `test_backup_page.py` uses
`mock_gtk(fresh=True)`, and the later file imports its page under the
shared `with mock_gtk():`. The context in `test_backup_page.py` that
leaves the binding behind was not isolated.

Fix: find that context, or import `datasets_page` under
`mock_gtk(fresh=True)` as the 0.135.0 fix does; the proof is the two files
green in one process, in that order.

---

## Two style drifts in the resume-token prompt of zfs-send-receive

In the A/S/Q prompt of the resume-token block of `bin/zfs-send-receive`
(a token that fails validation with an unexpected error), two lines sit at
the wrong indentation — `zfslock_release "$lock_dest"` and `continue 2`
under the "No interactive input" WARN — and the retry line is a bare
`echo "Please enter A, S, or Q."`. Both predate 0.145.3 (present at
b96d9e2). The retry line is a message for the operator, and
`docs/docs/developer-guide/bash-logging-exceptions.md` exempts neither it
nor the script, so it belongs in `log_msg`. Fix: indent the two lines to
their block and route the retry line through `log_msg`.
