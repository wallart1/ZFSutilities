# Journeys

A journey is a script that drives one realistic end-user scenario end to
end and records every step in the run report.  Journeys are **not** test
suites: they use the product the way a first-time user would (download,
install, click/type through workflows) and assert on outcomes in the
guest (ZFS state, wiring files, session logs, exit codes, GUI rendering).

## Contract

- One journey per file: `<name>.journey` (bash, sourced by
  `itf journey run <name>`).
- It MUST define `journey_main` and return non-zero to abort the run
  (the driver records a FAIL step and finishes the report).
- The full itf helper set is preloaded: `itf_step`, `itf_artifact`,
  `itf_guest_*`, `itf_iso_*`, `itf_qm`/`itf_read` (guarded),
  `itf_guest_exec`/`itf_guest_put`, `itf_http_serve`, plus the loaded
  site configuration.
- Record **every** meaningful step with `itf_step pass|fail|skip|info
  <name> [detail]`; capture evidence with `itf_artifact <label> <file>`.
- Declare required guest state in a comment header (e.g. "needs a
  completed Debian install snapshot `installed`") and fail fast with a
  clear SKIP/PREP hint when it is missing, rather than half-running.
- Software under test comes from the configured `ITF_SW_SOURCE`
  (`release` = GitHub release tarball — the new-user experience;
  `dev-tarball` = a tarball of the current dev tree, used to verify
  repairs).  A journey must never patch product files inside the guest.

## Steps common to install journeys

1. `itf iso fetch && itf iso upload <base>` (idempotent).
2. `itf guest create <name> --iso <iso> --pooldisk <GB> --start`, then
   drive the OS install over `qm terminal` with `lib/serial_console.py`
   and the preseed from `itf_preseed_render` served via
   `itf_http_serve`.
3. `itf_guest_ip <base> <vmid>` + `itf guest wait-ssh <ip>`.
4. Snapshot the clean OS (`itf guest snapshot … installed`) so later
   journeys can skip reinstallation.

## Steps common to clone-start journeys

Scenarios that begin *after* installation skip all of the above:

1. `itf_journey_stage_from_template <gname>` linked-clones the post-install
   baseline template (`itf template build`), starts the clone, discovers
   its IP, waits for SSH, and snapshots `as-cloned` as the journey's
   rollback checkpoint.
2. Fail-fast PREP contract: a missing or unstamped template is a FAIL
   step with the exact `itf template build` command — never a half-run.
3. The template carries a current OS (updates are applied and
   boot-health-gated at build time), so clones need no per-journey
   `apt upgrade`.

## The stale template is the release-upgrade journeys' old-version carrier

The storage template's PRODUCT version is deliberately allowed to lag
the tree under test: a clone of a stale template is a genuinely
installed system running an older release, which is exactly the
starting state the release-upgrade journeys (j10, j12, j23) need —
"clone → upgrade to today's tree" with zero extra infrastructure.
j23 additionally needs the old tree to predate `MANIFEST.sha256`
(pass 1's remote baseline capture premise) and fails fast with a PREP
hint otherwise.  All of them share
the upgrade staging in `common.sh` (`itf_journey_stage_upgrade_env`:
premise gate, user download, change-scan baseline, served release).  Do not
rebuild the template just because it is stale; j10 fails fast with a
PREP hint when the premise breaks (template version no longer strictly
older than the tree under test).  Under `ITF_SW_SOURCE=dev-tarball`,
j10 serves a fake "latest release" (latest.json + a release-shaped
tarball of the dev tree) and points the guest's upgrade at it via
`ZFSUTILITIES_RELEASE_API`; under `release` the guest upgrades from
real GitHub.  When the old version's GitHub tag tarball is missing
(many historical releases were never tagged), the journey also serves
the captured as-deployed tree via `ZFSUTILITIES_TAG_TARBALL_URL` so
the change scan has a pristine baseline (the upgrade itself now
captures a baseline manifest when none is obtainable — F-025, plan 021).

j25 is the one upgrade journey that needs no staleness: its lab is
installed from the tree under test, and the shared staging's
`--relabel` mode (plus `itf_journey_stage_upgrade_relabel`, j23 pass
2's stage) serves that same tree re-labeled one patch newer — the
upgrade then deploys a `versions/<v>` that exists on no host yet.  The
per-host modification set both two-node upgrade journeys inject is
`itf_journey_stage_two_node_mods`.

## Steps common to two-node journeys

j05-style scenarios span two guests on two base hosts:

1. Two clone-starts with explicit roles: `itf_journey_stage_from_template
   <gname> --base <storage-base>` and `--base <compute-base> --template
   <compute-template> --role compute`.  Per-guest state files keep the
   VMID/IP pairs apart (`guest-storage.txt`, `guest-compute.txt`).
2. The cross-node link is admin pre-work driven from the journey: net1
   NICs on the shared bridge, static P2P addresses from the site config,
   `/etc/hosts` entries, and root SSH keys exchanged both directions —
   mirroring what the two-node installer checks.
3. The compute-side guest comes from the **compute template** (PVE
   installed from the Proxmox ISO; see the developer guide's two-node
   section), so the installer's deploy push to the compute host is part
   of what the journey exercises.
4. `j05_two_node_lab_main [--encrypted-keys]` is the reusable lab
   builder (j06/j07/j13/j14/j23 compose it bare).  The opt-in
   `--encrypted-keys` flag appends the LUKS key-device lab and the
   encrypted vm-101-disk-1 (see the developer guide's
   recovery-scenario lab layer); it requires the keystore site-config
   pair and is OFF by default so composing journeys are unaffected.

## Lab-layer stages beyond staging (campaign 3.9)

The recovery-scenario journeys add shared stages to `common.sh` that
run AFTER a lab is up: `itf_journey_stage_test_pools` (the documented
three-RAIDZ1 recipe, also used by j01/j04/j11),
`itf_single_node_lab_main`, `itf_journey_stage_reboot_guest` (reboot or
`--power` power-cycle with ssh wait and DHCP re-discovery — re-read the
guest records afterwards; `itf_reboot_guest_begin`/`_wait` are its
split halves for outage-window observation), the VM-OS image helpers
(`itf_vmos_image_zvol` writes the cached image onto a zvol; the
workload helpers boot the VM through the guest agent and drive its
timestamp writer), the keystore helpers (`itf_keystore_provision /
insert / remove / unlock_mount / lock_umount`), and the j15
boot-and-keys machinery (`itf_journey_stage_boot_workload_lab`,
`itf_key_ceremony`, `itf_storage_boot_state` +
`itf_boot_journal_verdict`, the compute-fallout/fence-tick observers —
see the developer guide's recovery-scenario lab layer).  The VM-OS
image itself is built once by `itf vmimage build` and self-verifies (a
restored copy must boot and answer `qm guest ping`) before it is
cached.

## Rerunning a journey (--rerun)

`itf journey run <name> --rerun` replays a journey on the PREVIOUS run's
guests instead of re-staging them: each recorded guest is rolled back to
its staging checkpoint (`as-cloned` for clone-start journeys,
`os-installed` for install-start ones like j01/j08/j09), restarted, and
re-discovered; the journey then replays in full.  A rolled-back
install-start guest is a clean Debian with the prerequisites genuinely
missing — the same starting state a fresh install produces.

- The source run is the newest run of the SAME journey that is not still
  active and recorded at least one guest (the `rerun source` INFO step
  names it); the new run's `rerun-guests.tsv` maps guest-record names to
  base/VMID pairs.
- Only the staging step is skipped — the template clone or the OS
  install (minutes to tens of minutes per guest); the product download
  and install stages re-run deliberately — they carry the tree under
  test, which is the point of a re-verify.
- Refusals are explicit: no prior run, a still-active source, destroyed
  guests, or a missing checkpoint snapshot each fail fast with the fix
  (run fresh, no --rerun) — never a surprise re-clone or reinstall.
- A dev-host restart kills the run but not its guests: the next
  `journey run`/`template build` refuses to start over the leftovers
  (the acquire-time orphan fence) until they are reused — `--rerun` of
  that same journey, which exempts its own takeover guests — or
  destroyed (`itf guest destroy`).
- The workflow is run → fix → `--rerun` → …; destroy the guests
  (`itf guest destroy`) when the loop is done.  Snapshots newer than
  the staging checkpoint survive a `qm rollback` but go stale — the
  rerun removes them first so the replay can re-create them under the
  same names.  The rollback also reverts hot-plugged NICs/disks, which
  the journey re-attaches, and restores the checkpoint's VM config —
  an install-start guest's config still carries the installer-time CPU
  freeze, so the rerun clears it between the rollback and the start
  (the clone path clears the same inherited flag on every clone).

## Current set

| Journey | Scenario |
|---------|----------|
| j01-fresh-install | flagship: fresh-OS install from release/dev tarball, prereq remediation, test pools; daily-workflow stages land in later cycles |
| j02-uninstall-reinstall | clone start, purge, assert clean state, reinstall, assert working |
| j03-install-over-leftovers | clone start, staged partial uninstall, installer detects/cleans/completes |
| j04-post-install-baseline | validates the template path end to end: clone, wiring, pools, product surface |
| j05-two-node-install | two guests on two base hosts: P2P link, storage-side install, compute-side deploy, first LUN round trip |
| j06-guest-probe-validator | composes the j05 lab, then the guest-probe validator over real datasets — honest degradation when guest agents are absent |
| j07-unarchive-iscsi-rebuild | composes the j05 lab, archives a VM, destroys the target and injects IQN drift, verifies unarchive-vm rebuilds targets and logs in |
| j08-prereq-decline | fresh Debian; installer aborts gracefully when the user declines prerequisite remediation — nothing deployed |
| j09-prereq-apt-failure | fresh Debian with a dead-apt proxy; installer surfaces the remediation failure cleanly — nothing deployed, apt heals when the drop-in is removed |
| j10-release-upgrade | clone start from the stale template (old-version carrier): download the new release, decline the upgrade offer (system untouched), inject local modifications, upgrade via the new tree's `./bin/upgrade-zfsutilities` — scan detects and salvages them, deploys the new version NOT activated — then `switch-version`, retention/wiring verify, up-to-date rerun |
| j11-payload-e2e | clone start + test pools (j04 recipe) + today's tree, then the GUI-payload e2e matrix via `tests/integrated/e2e/payload-e2e-driver.py`: offsite chain steps with holds, incrementals, rollback, resume tokens, scrub pause, backup/prune/rsync payloads, and the strict-mode-flipped leaf orchestrators — the full-matrix context for the payload exercises (unprivileged containers run only the dry-run layer; see the developer guide's payload e2e section); re-links `~/bashinit` to the tree under test before the matrix, then runs the real-pool integration suite (`tests/integration/test-zfs-send-receive-pools`) in the guest |
| j12-interrupted-upgrade | clone start from the stale template + the shared upgrade staging (j10's premise/baseline/serve): SIGTERM the upgrade in its early phase (EXIT trap must clean staging; nothing deployed/salvaged/activated), SIGKILL the process group mid-deploy (partial `versions/<v>` without MANIFEST, salvage kept, running system untouched), then the self-repair — re-run `upgrade-zfsutilities` re-detects and re-salvages the injected modifications and repairs the partial dir in place — `switch-version`, wiring verify, up-to-date rerun |
| j13-iscsi-storage-restore | composes the j05 lab, creates a post-backup-point LUN through the product, then regresses the storage guest's live LIO tree AND saveconfig/manifest to the backup point (mtimes preserved — the bare-metal-restore shape): the M3 detector must WARN, `reconcile-iscsi-state` must rebuild the backstore at the exact recorded LUN with LUN 0 untouched (manifest, saveconfig, pool map, compute rescan all refreshed), and PVE must start the VM again |
| j14-iscsi-fence-recover | composes the j05 lab + j13's regression staging, then verifies the compute-host fence: the units activation installed are enabled and run `check-vm-disk-paths --recover`, a manual tick detects the missing reference (exit 1, full identity), `systemctl start` on the installed unit recovers for real (local rescan → ssh reconcile on the storage guest → link back, exit 0), and the next tick is healthy |
| j15-iscsi-boot-keys | composes the j05 lab with `--encrypted-keys` plus the boot-workload staging (VM 101 on a plain OS LUN, VM 202 on an encrypted OS LUN, both running timestamp writers), then walks the boot-and-keys scenarios: storage reboots with the key device absent (journal oracle: pre-start backup, boot-config restore, verifier PENDING + DRIFT naming every pending encrypted LUN; the encrypted-root VM is unusable — start aborts or "succeeds" on a stale device node and never boots; blind recovery via `iscsi-recover-encrypted-luns` with ACL rebind), the second-reboot PENDING shape + within-boot convergence (`--check` rc 0), a storage power event with running VMs (sessions cling behind PVE's 24h replacement timeout — the fence's link-existence check is blind to the outage; links re-login automatically after return but both VMs need a stop/start, classified from writer samples), the zfs-keys.md add path, `restart-iscsi-services` (safe refusal, then the one-command path), wrong passphrase / pool-A-key-to-pool-B / mistyped key-file paths, and the `file://` keylocation pair — still PENDING at boot (availability is not loadedness), then boot-time OK via a lab-authored key-loading unit ordered before the restore |
| j16-iscsi-total-loss | composes the full j15 lab (encrypted two-node + both workload VMs; keys stay loaded — this journey never reboots the storage guest), then walks the LIO-loss scenarios: S6 every mapping+backstore destroyed live while the OS-disk files still record them (the VM-refs detector WARNs, `--check` drifts on every LUN, `reconcile-iscsi-state` rebuilds all LUNs from the pool map including the encrypted ones, running-VM fallout sampled through the outage), S9 one hand-deleted mapping — the 2026-10-27 3-of-33 incident shape (`safe-iscsi-save` refuses naming the mapping, `--check` names the LUN, the session cycle makes PVE abort VM start on the missing link, `repair-iscsi-luns` re-maps at the recorded index, boot proof), S7a/S7b the total-loss pair (targets-intact wipe → `iscsi-restore-luns` full restore including ACL grants and a staged non-identity mapped_lun 8→0 grant; targets-too wipe → the honest operator arc: `iscsi-restore-luns` refuses without targets, `setup-iscsi-targets` rebuilds targets and offers the reconcile which is declined for a direct run, the map-driven reconcile rebuilds LUNs+ACLs — and the recorded authority gap: setup's own save overwrites the saveconfig records exactly when they are needed, and the pool map carries ACL initiator names but never grant indexes), S8/S8b corrupt saveconfig (the unit restart restores from saveconfig-boot.json unaffected, the pre-start backup preserves the corrupt bytes as evidence, `safe-iscsi-save` FATALs on the unparseable authority, the FATAL's own force escape `targetcli saveconfig` heals the file; the fallback branch with the boot config gone must fail loudly), and S18 pool identity (export → identity WARNs on check-prerequisites and setup-iscsi-targets' own block with no reconcile offer while `--check` stays silent on the one-sided name — the documented offline-pool tolerance; destroy+recreate → the `pools.<name>: GUID changed` DRIFT line, converging through the operator-confirmed `safe-iscsi-save` whose map refresh records the new GUID) |
| j17-iscsi-interrupted-ops | composes the full j15 lab (encrypted two-node + both workload VMs parked; keys stay loaded — service restarts only), then walks the interrupted & contradictory-operations scenarios: M5 three mistyped passphrases at luksOpen then the correct one (clean rejections, no mapper leak), S13 `new-vm-disk` run twice for the same disk (the collision FATALs before any mutation; a SIGINT after the zvol create leaves the zvol-without-LUN half state the next run collides with, `remove-vm-disk` converges it, re-create works), M2 garbage at reconcile's apply prompt ("yes", "yup", bare Enter all abort safely with the state frozen; the explicit Y applies), M3 mistyped identifiers at `remove-vm-disk` (wrong VMID / wrong disk number / unknown pool FATAL before any mutation; "yes" at the destroy confirmations aborts — the y/N-not-type-to-confirm guard recorded as a UX-gap row), S11 `remove-vm-disk` SIGINT'd between steps (half state: zvol + manifest intact, LUN gone — `--check` names it, `safe-iscsi-save` refuses the degraded save, the re-run WARN-skips the gone pieces and converges), S10 `reconcile-iscsi-state` SIGINT'd mid-apply (partial tree, pool map preserved as the untouched recovery authority, re-run rebuilds the remainder, third run finds nothing to do), S14 the hand `zfs destroy` of an exported zvol under a live LUN is REFUSED by the zvol layer while LIO holds the device ("dataset is busy") — the campaign's stale-live-LUN premise is structurally fenced (F-041; the sweep is skipped with the state intact and the wrap expects the LUN alive), and S12 `reconcile-iscsi-state` and `iscsi-restore-luns` run concurrently over the same wiped tree (the global iscsi-lio fence from repair-plan 024 refuses the second mutator before it can mutate — its WARN names the running sibling by pid and command, and the loser exits rc 1 with zero mutations; the sequential re-run converges) |
| j18-compute-power-events | composes the full j15 lab (encrypted two-node + both workload VMs parked; keys stay loaded through S15), then walks the compute & power-event scenarios: S15 a compute-node reboot only, two legs (default posture: sessions, by-path links, and the fence tick return unaided while both VMs stay stopped — nothing restarts them without onboot, operator `qm start` is the everyday path; writer data survives the reboot — the log grows past the baseline with the pre-event prefix checksum unchanged and the outage as one gap; then `--onboot 1`: PVE's boot-time autostart asserted in both its live shapes — the unattended return, or the attempted-and-raced start (startall fires before the iSCSI links exist, fails on the by-path stat, and never retries — onboot alone does not return running VMs unattended on iSCSI disks, REQUIREMENTS row), with the contrast VM without onboot staying down), S16 both nodes power-cycle with storage slow to return (compute boots into a storage-less world with zero sessions ever established; the fence tick fires against the unreachable storage host — per-ref WARNs, rescan problems, the ssh-255 WARN `reconcile-iscsi-state did not run`, the still-missing FATAL, never the reported-problems WARN; storage's late return journals the PENDING+DRIFT boot oracle for the encrypted LUNs; post-return truth measured live: the sessions and the plain LUNs return unaided, and the return tick stays red exactly for the keys-pending encrypted LUN (reconcile skips it with the `keys not loaded?` hint and preserves the pool map as the recovery authority); F-042: that same return tick's trailing save drops the encrypted records from saveconfig.json, so the documented `iscsi-recover-encrypted-luns` FATALs on its saveconfig-only index lookup — the arc closes through a keys-loaded tick whose map-driven reconcile rebuilds both LUNs at the recorded indexes, with recover's re-run healing the ACL grants (repair-plan 023 proposed), and both VMs boot with intact writers), and S17 the orphan LUN in both shapes (a VM deleted in PVE and a hand-removed scsi line each leave a live-exported LUN no VM references: the fence, `--check`, `rescan-storage`, `show-lun-map`, and `repair-vm-disk-refs --dry-run` are all blind to it by design — each walks VM-config refs or LIO-vs-map only; `remove-vm`'s classifier is the one surface that names and spares it (`Orphaned zvols … will NOT be removed` + the `--cleanup-orphans` hint), and both documented teardown paths converge: `remove-vm --cleanup-orphans` through the LIO-aware `zfsdelfs`, and `remove-vm-disk` after the hand-removal its prompts ask about — each teardown leaving a ghost 0-GiB device row that rescan-storage cannot drop (only a session re-login clears it; REQUIREMENTS row) |
| j19-baseline-capture | clone start from the stale template + the shared upgrade staging with baseline provisioning OFF (`ITF_UPGRADE_BASELINE=none` — no pristine tag tarball, no `ZFSUTILITIES_TAG_TARBALL_URL` override): inject modifications BEFORE the first upgrade — upgrade 1 must capture a trust-on-first-upgrade baseline manifest additively into the still-active old tree (pre-capture changes absorbed as pristine: not flagged, nothing salvageable; F-025, repair plan 021); modify again (modified + added + removed — the removal classification's first journey exercise) — upgrade 2 must scan against the CAPTURED baseline, detect and salvage all three with local content, degrade diffing honestly (no pristine source exists for the untagged version), deploy without activating — `switch-version`, wiring verify |
| j20-property-manifest | clone start + test pools (j04 recipe) + today's tree, then the property-manifest fidelity chain against real ZFS: an engine backup captures per-dataset manifests (distinctive local props + user props, an encrypted child's `keylocation`, a zvol with `volblocksize` excluded) and snapshots the store under the generation snapname — rename the originals away and `zfsrestore` in place replays every setting (`zfs get -s local`), loads the key, leaves `volblocksize` stream-carried — a capture-disabled second generation exercises the exact-miss → newest-available WARN, a never-captured backup the pre-feature WARN + inherited defaults — the `zfssendoffsite` step-4 shape hops the backup pool onward with `property_manifest='N'` carrying the store as an ordinary dataset, a restore from the offsite copy replays through the traveled (deeper-candidate) store, a hidden key file WARNs with the dataset left locked, `zfsoffsiteretain` prunes the store's offsite snapshots in lockstep with the data copies' — then the consumption surfaces: a hand-made export (`zfs send` file + the store manifest as its `.props` sibling) replays through `zfsrestoresendstream` while a sibling-less file restores silently, and a `replay_properties=N` restore gets everything back through standalone `zfsreplayprops` — then receive-as-encrypted (P6): `zfsrestore` with `receive_encryption='Y'` initial-receives every plain dataset as encrypted wearing the restore key (exactly one `-o encryption` receive, step-2 catch-up plain, captured keylocation skipped with a WARN, the raw-stream child keeps its own encryption and stays locked), and a non-`file://` keylocation FATALs (rc 8) before any transfer — and the GUI-payload offsite-onward + restore e2e pairs (the mutation scenarios the unprivileged container tier cannot run) close the journey |
| j21-zfs-probes | the ZFS-semantics probe matrix, one guest cloned from a `--template`-selected baseline profile (`storage`/`compute`/`ubuntu` — Debian ≈2.3, PVE ≈2.4-pve, Ubuntu LTS ≈2.2) + the documented test pools, no product install: reads the guest's `zfs version` (userland + kmod; the p1 expectation keys on the smaller — the same min() the capability table applies to receive-family entries) and runs seven version-keyed probes, each with its own log artifact and a fail-the-journey verdict — p1 zvol `receive -o volblocksize` (measured refused through 2.4.4 on every profile — the `recv_o_volblocksize` pin at 2.5.0 in `zfs_capabilities`), p2 `volblocksize`-on-filesystem refused everywhere, p3 stream fidelity plain/`-c`/`-cw` (local props stay local on receive; `-c` blocks stay compressed into `compression=off`; the raw `-cw` copy lands locked, loads from its traveled keylocation, data matches; the plain leg's compressratio is recorded as the contrast measurement), p4 `keylocation` prompt vs `file://` (prompt sticks and blocks a no-passphrase `load-key`; `file://` loads non-interactively), p5 receive-as-encrypted (unencrypted stream + `-o encryption=on -o keyformat=raw -o keylocation=file://…`, self encryption root), p6 encrypted-raw encryption-family `-o` overrides refused everywhere (inert overrides recorded as contrast), p7 the raw copy is its own encryption root with a prompt keylocation that the manifest replay's set+load converges — `probes.tsv` is the measured-truths artifact for the capability table and its docs |
| j22-function-survey | the randomized end-user-function survey: at the start of each run a seeded sample of at least half the end-user-visible function universe is drawn in random order and archived (`survey/sample.py` + `universe.tsv`); the universe is the documented CLI command surface minus the two recorded exclusion tables, plus the GUI surface enumerated from the tree under test (L1 action buttons from `ACTION_HANDLERS`, L2 central-content widget interactions from `survey/gui_catalog.py`, L3 multi-widget composites that assert the central-area↔action-button linkage) — every item runs with a per-item response profile (accept/decline/cancel/invalid) so prompts, dialogs, and held inputs exercise varied scenarios; the lab shape follows the selection (two-node items compose the j05 lab), CLI items run from the staged tree with pinned config against survey-owned scratch state, GUI items run the real window under a private in-guest Xvfb via `survey/gui_probe.py` (crash-resume, one step per item, full transcripts); the archive lives in `survey/archives/` and replays exactly (`ITF_SURVEY_ARCHIVE=<file>`, or `--rerun` reusing the prior run's list) — the software under test is the working tree or any of the five most recent published releases (`ITF_SURVEY_SW`), enumerated and staged from the same fetched tree; the surveyed guest state is a named, seeded world variant (`ITF_SURVEY_WORLD`, default `lived-in` — the aged clock-walked ladder plus config rows, which carries the full-function legs; `thin` the cold-start choice; `busy` lived-in plus one bounded background operation), archived with a digest and refused on conflicting replay; the wrap judges an end-of-run invariant set (pools ONLINE, pinned config parses, lock dir empty, no stray `.send-`/unplanned holds or `/tmp` litter, GUI results complete) before the teardown; findings in past releases are fixed forward in the dev tree (no back-porting), verified by replaying the same archive against the fixed tree. The `zfssend` and `zfsrestore` recipes judge the snapshots that land on real pools: `zfssend` (its default `dointermediates='N'`) leaves only the snapshot the run builds, `zfsrestore` the source's whole history |
| j23-two-node-release-upgrade | composes the j05 lab, then stages the never-upgraded two-node site: the stale template's old tree is pushed to the compute host and `switch-version`'d on both hosts, so every deployment target runs old-active; a declined download offer must change nothing on either target (the deployed MANIFEST's recorded timestamps prove it); pass 1 walks trust-on-first-upgrade with NO pristine source — baseline manifests captured on the local tree AND over ssh on the compute host, deployed to every `deploy.conf` target without activation (the rewritten MANIFEST timestamp proves it), both printed switch-version commands run unmodified (absolute paths); pass 2 re-labels the served release one patch newer (the VERSION/tag mismatch WARN asserted as honest) and injects per-host modifications (storage MOD+ADD, compute MOD+ADD+DEL) — per-host scan sections, unified diffs rendered from files pulled back over rsync, per-host salvage archives carrying local content, deploy-not-activate on both, per-host activation, retention, and the up-to-date rerun; dev-tarball source only |
| j24-two-node-uninstall-reinstall | composes the j05 lab (live LUN, VM 101 referencing it, session up), then walks j02's cycle at two-node scale: interactive `--dry-run` on EACH host (the uninstall-intent report — purge actions echoed, targets promised untouched, peer named, the compute leg's PVE-patch never-reversed note, zero mutation), then `--purge --all-nodes --yes` (the peer leg runs detached and is followed; `ITF_J24_HIDE_PEER_COPY=1` sets the peer's deployed uninstaller aside so the shipped-copy leg runs, and the journey checks that no peer run directory is left) with per-host clean scans while the SITE survives byte-for-byte — pools, LIO targets, both saveconfig hashes, the pool-resident `iscsi-state.json`, the logged-in session, the by-path device, VM 101's scsi line, the PVE patch, and a 1-KiB marker written through the LUN; then the reinstall from the untouched `/root/ZFSutilities` checkout over the live tree — the recurrence fence must default the IQN prefix to the live targets' (no namespace fork), setup finds all targets existing, wiring + fence units return — closing with a healthy fence tick, `export-iscsi-state --check` finding the live tree matching the pool-resident records, `show-lun-map` listing the surviving LUN, a clean `safe-iscsi-save`, and a second disk created through the reinstalled product taking LUN 1 beside the untouched LUN 0 (marker readback still matches); both SW sources once releases carry the F-049 menu fix |
| j25-two-node-interrupted-upgrade-keys | composes the j05 lab with `--encrypted-keys`, proves the healthy baseline (1-KiB markers through BOTH LUNs, keystatus available, `--check` green, sha256 baselines over both saveconfig files + the pool-resident state map), stages the relabel upgrade premise (`itf_journey_stage_upgrade_env --relabel` — the lab runs the tree under test, the served release is the same tree one patch newer) and the shared per-host modifications, then reboots storage with the key device absent — boot journal PENDING, session re-login unaided, plain LUN serving, encrypted link classified (stale node or absent; never read while pending) — and fires j12's injections at two-node scale with the fence timer parked: X1 SIGTERM at the scan marker (EXIT trap cleans staging AND closes the SSH control masters; nothing deployed/salvaged/activated on either host), X2 SIGKILL at the local version-dir mkdir (partial dir without MANIFEST on storage, salvage already on BOTH hosts, compute untouched by the deploy), X3 SIGKILL aimed at the remote sync (storage complete, compute dir classified absent/partial/complete); the recovery re-run with keys still pending walks the full per-host scan/salvage/diff, repairs both version dirs in place (manifest verifies on both hosts), deploys NOT activated; after every stage and after activation on both hosts the keys-pending posture is asserted unchanged — `--check` rc 3 with every drift line keys-pending, the survival hashes byte-identical, the plain-LUN marker readable (activation restarts the fence timer: its immediate tick is waited out before judging, and its documented saveconfig re-save is tolerated in the absent-link shape; the pool map must stay byte-identical); one manual tick of the upgraded fence under keys pending (classified), the up-to-date rerun, then the key ceremony on the upgraded tree: `iscsi-recover-encrypted-luns` re-maps the encrypted LUN at its recorded index (saveconfig directly, or the map-recorded fallback), both markers read back, `--check` green, healthy tick, clean `safe-iscsi-save`; dev-tarball source only |
| j26-paced-pull-live-source | a rate-limited rsync pull over real ssh from a source that changes while it is read — the leg the real-rsync suite cannot reach (it runs the helper's local transport only). Clones the storage baseline and the ubuntu baseline side by side on the storage base (root key storage → source, the source's host key accepted once), stages today's tree, a pinned state dir and config, and two saved backup profiles; builds a `/home` shaped like the production one (Brave's cache trees — hex-named files of a few KB, `ITF_J26_CACHE_FILES` + `ITF_J26_CODECACHE_FILES` of them — inside an ordinary tree of `ITF_J26_HOME_FILES` files), seeds yesterday's copy with a plain pull, then: **leg 1** pulls the live `/home` through the profile at `150M` while a bounded mutator creates, deletes and overwrites cache files and a mass deletion precedes it — rc 0, or rsync's 24 when the live source deleted files mid-transfer (the product's non-fatal "Source files vanished during transfer"), the session log names the helper, the transport stayed silent, and the mutator's own operation count (>= `ITF_J26_MIN_MUTATIONS`, no traceback) proves the source changed throughout; **leg 2** pulls a `ITF_J26_PAYLOAD_MIB` payload at `20M` with the receiving rsync SIGSTOPped for `ITF_J26_PAUSE_SECONDS` mid-file — the socket between it and the pacer fills and the pacer must wait, not die — rc=0, copy sha256-identical, elapsed no faster than the rate allows; closes by destroying its destination dataset and proving it gone. rsync hands its remote shell a non-blocking stdout, so the pull-side pacer must wait out a full socket, never fail on it |
| j27-test-gate-in-guest | CI's test job replayed on the storage baseline as real root with the test pools, in two legs on one clone — the test environment itself under test (a dependency floor, the test runner's version). **Leg U (upgrade path):** the packaged `python3-pytest` goes in first, as a developer machine had it, then `share/dev/install-test-deps.sh` must raise it to the floor the staged `requirements-dev.txt` states — the one behavior a raised floor changes; a packaged pytest that already satisfies the floor leaves the upgrade a SKIP while the install still runs and must succeed. **Rollback** to `pools-created`. **Leg G (the gate):** `install-test-deps.sh`, the `bashinit` link, `mkdocs build`, `tests/run-tests` under xvfb (console output fetched back), the docs-integrity suite — the suites CI skips for want of root or pools run here; each floored requirement checked against the staged floor, which pytest copy is in use reported (pip leaves a distro copy that already satisfies the floor), every requirement of the three floored packages verified satisfied by the probe itself (a system-wide `pip check` would also judge distro packages), the GTK3-Agg backend load, pytest-removal warnings reported, `test-e2e-*` residue refused. `ITF_J27_LEGS=upgrade,gate` selects the legs (`upgrade` alone is the control shape and runs the gate there too); the gate itself runs in leg G, capped at three times CI's job timeout because the bash layer alone needs about half an hour as root in the guest; a leg U failure is recorded and the journey goes on to leg G |
| j28-gui-modal-sheet | the GUI's modal darkening under a real Cinnamon desktop: clones the mint baseline, installs the tree under test through the first-time-user installer, then (survey/j28_modal_sheet_driver.sh, in the guest) starts a private Xorg server with the dummy video driver — Xvfb publishes no monitor modes, so Muffin finds no output to manage and never starts — runs a genuine cinnamon-session on it as the desktop user (the gate: Muffin is the window manager and Cinnamon reports its rendering mode; Cinnamon 6 composites as part of its rendering and does not publish the `_NET_WM_CM_S0` selection, a real 6.6 desktop leaves it unset too), launches the installed GUI there as root, opens Help > About by mouse at the menubar's fixed offsets, and judges the modal from OUTSIDE the process: the GUI owns exactly its main window and the dialog (by `_NET_WM_PID`), Escape closes the dialog, no GUI window follows a switch to workspace 2 (sticky = no `_NET_WM_DESKTOP`), a click on Close closes the dialog, a click on the menubar opens a menu (right-edge scan), only the main window remains, and the window close request ends the GUI within 30 s; four screenshots and the guest logs are pulled into the run directory. The journey that catches the first sheet design's failure (stacked over the modal, dead mouse, on every workspace); dev-tarball source only |
| j29-gui-run-now-interactive | an interactive Run Now under a real Cinnamon desktop: the j28 lab (mint baseline, the documented test pools, the tree under test installed the first-time-user way), then (survey/j29_run_now_driver.sh, in the guest) the same private Xorg server and cinnamon-session, the user's configuration pinned to a journey-owned state directory (three registered pools, one inactive backup profile with a real send/receive step), a bounded background holder on the source dataset's lock, and the installed GUI started with short question bounds; the driver closes the desktop's own first-run screen, reaches the Schedule page and Run Now by fixed offsets, and judges each run from OUTSIDE the process through its session log: the lock conflict is held as a question (`INFO: Waiting on the operator`), `1 S` typed on the keyboard skips the dataset and the run finishes; unanswered, the question is released at the bound, the bounded headless wait follows, and the run ends rc 9 with no residue; with the GUI killed mid-question the step ends itself (closed input channel, rc 9) and no process is left; the two real-pool payload scenarios (`lock-conflict-*`) then run on the same lab by j11's staging, with j11's pool-residue check; screenshots and the runs' session logs are pulled into the run directory; dev-tarball source only |
| j30-two-node-forwarded-lock | composes the j05 lab, then drives the installed lock manager across both guests — a forwarded lock end to end over real ssh. **Negative control:** the transport shape every release from v0.87.0 to 0.145.2 used for a hold (`ssh -n`, which closes the remote stdin at once) takes the lock through the same agent and must lose it before the journey can read it. Then a compute-side holder takes a write lock on a zfstest1 dataset through the product: the storage guest's agent reads it held and reads it held again eight seconds later, a second compute-side ask is refused with the holder named, the holder's release leaves it free with no holder, feeder or session left on the compute guest, and a holder killed with SIGKILL and no release leaves it free by itself with nothing left on either guest. This is the real-sshd half of the forwarded-lock repair (F-056) that no stand-in for the ssh client can show; dev-tarball source only |
| j31-zvol-snapshot-mount | clone start + test pools (j04 recipe) + today's tree, then the Datasets page's volume and volume-snapshot mounts through the product's own code as real root (a guest driver importing `ZfsRepository`, `zvol_snapshot_devices` and `mount_diagnostics`; nothing is installed and no product file is patched): a zvol with ext4, swap and btrfs partitions is mounted read-write (the live-disk shape); a plain read-only mount of the in-use ext4 is refused and explained from the kernel's own lines, the page's options mount it, and a write through it is refused; `snapdev=visible` is set on the in-use volume through the exposure module, the snapshot device is read-only in the kernel, its partitions mount read-only with a clean kernel log, and the release restores the setting; a local setting is restored by value, and a volume with a snapshot still attached keeps its exposure across the crash reconcile; two incremental receives land in a volume while one of its snapshots is exposed and attached; `zfs-diagnose-busy` names the loop devices — unattended it only reports, attended its remedy detaches. A step that disproves a premise fails loudly; dev-tarball source only |

## The function survey (j22)

j22 is not one scenario but a **sampling harness**: each run draws its
own random ≥50% of the end-user-visible functions and shuffles the
execution order, so repeated runs explore different corners of the
surface while every run stays individually repeatable through its
archive.

- **Universe.** CLI: every command documented in
  `docs/docs/commands-and-modules/commands.md` + `two-node.md`, minus
  the misc-exempt commands (user decision 2026-10-26) and the
  lifecycle/dev commands with dedicated journeys (user decision
  2026-11-04) — both exclusion tables live as parsed comment rows in
  `survey/universe.tsv`, and `tests/python/test_survey_sample.py` fails
  on any drift in either direction. GUI: enumerated at run time from
  the tree under test — the action buttons (`ACTION_HANDLERS`), the
  central-content widget interactions, and the curated composites.
- **Selection.** `random.Random(seed)`; `sample()` of ceil(fraction ×
  universe) with fraction ≥ 0.5 (floor enforced), then `shuffle()`;
  each item gets its response profile from the same stream. `--seed`
  (`ITF_SURVEY_SEED`) pins the draw.
- **Archive.** JSON in `survey/archives/` (plus the run dir): seed,
  fraction, SW target, universe digest and counts, and the ordered
  items with their profiles. Replay (`ITF_SURVEY_ARCHIVE=…`) reproduces
  the exact run and reports universe drift honestly; `--rerun` reuses
  the previous run's guests and, absent an env pin, its archived list.
- **World variants.** The guest state a run surveys is a named, seeded
  **world variant** (`ITF_SURVEY_WORLD`). `thin` is the cold-start world:
  the scratch playground + pinned config, so every feature's cold-start
  branch stays reachable. `lived-in` (the default) is the aged world that
  carries the full-function legs. It adds to the same playground an aged,
  product-named snapshot ladder built by the guest clock walk, with
  selective offsite holds, a clone-bucket snapshot + clone, and two real
  `zfsdailybackup` runs at ladder points — planned by `survey/world.py`,
  budgets enforced
  in-plan, and verified against the plan before items run — and, after
  the walk, the config rows: per-pool retention policies (plus the
  `<offsite>` and `default` keys), an active send/receive step and an
  inactive pull step, an offsite step with string includes/excludes,
  and schedule profiles, core session logs, and matching completed backup
  history seeded into the survey-owned state dir and sessions log dir
  (`ZFSUTILITIES_STATE_DIR` pins every reader there; all profiles
  inactive, so nothing fires via cron; teardown sweeps the survey-named
  logs and state dir). The pinned payload config's
  schema version is read from the enumerated tree — never a constant.
  The config seeding is deterministic in the run's scratch names and
  deliberately outside the world digest, which pins the ladder plan, so
  pre-config-era archives stay replayable). The world
  seed defaults to the run seed (`ITF_SURVEY_WORLD_SEED` overrides),
  the archive records the variant, seed, staging anchor, and digest;
  replay rebuilds the identical world, an explicit conflicting variant
  is refused — the same rule `ITF_SURVEY_SW` follows — and an archived
  digest the current planner cannot reproduce is refused as planner
  drift. `busy` stages the identical world as `lived-in` plus one
  bounded real background operation, launched after staging and joined
  or killed before the wrap-up: a paced `zfsdailybackup` full send into
  a survey-owned receive tree (`ITF_SURVEY_BUSY_RATE` tunes the window,
  default `32k`), falling back to a scrub of `zfstest2`; rows marked
  `refuse-ok` in `universe.tsv` may pass via the clean holder-naming
  lock refusal (the acquire-or-refuse contract), only in busy runs.
  The world staging step reports its elapsed time so each variant's
  cost stays visible in the run report.
- **Recipes and depth.** CLI items run from the staged tree under a
  pinned `ZFSCONFIG_PATH` against survey-owned scratch state; bespoke
  recipes own the whole flow for commands needing setup/teardown, and
  every recipe creates its own prey: new-vm-disk/remove-vm-disk create
  the scratch disk, clone-vm removes its clone, `zfsresume` truncates a
  send stream into a `receive -s` partial, `zfsdelallsnaps` stages a
  held-and-cloned snapshot under its own label, the vm-disk rows run on
  the lab VM's scratch disks (an empty survey VM stands in where a
  second VM is required — never a full clone), `backup-settings` is a
  bespoke row running the real pool-resident settings backup — onto the
  pools this node writes to, then a temporarily mounted dataset reached
  again by `--list` and `--restore` — destroying only the state
  datasets it created and leaving the others as found, and `zfscleanup` /
  `zfsdailybackup` are bespoke rows running BOTH legs: the override
  test in the item (a retention dry-run against the ladder; a real
  send into the scratch receive tree), plus a full-function leg in a
  closing stage after the GUI probe (no overrides: real retention
  deletion over the ladder, and the site-adapted daily-backup pair —
  rendered from the staged tree's own templates, a local-pull site
  (the compute host's /etc rides the P2P link in two-node labs) —
  snapshot, pulls, send, prune with pre-fed confirmations). The
  full-function legs consume the lived-in world, which is checkpointed
  (`world-staged`, a stopped-guest qm snapshot taken after staging) and
  reverted after each leg; a failed revert restages the identical world
  deterministically. Thin worlds disclose the skip per drawn command.
  Depth is disclosed per item — `deep` (full flow), `argcheck`
  (argument-validation / graceful-refusal surface), and the wrap-up
  reports the distribution.
- **CLI items keep their drawn profile.** `survey-items.tsv` carries an
  empty `page` column on a CLI row. Stage I reads the columns without
  folding that empty field, so each CLI item runs with the response
  profile its archive drew. A recipe whose command builds its snapshot
  name through `zfssnapbuild` (`zfssend`, `zfsrestore`,
  `zfsdailybackup`) clears an earlier item's `nextsnap_*` file first:
  the reuse prompt would otherwise eat the first line of the feed. In a
  busy world, `zfssend` passes only through the clean holder-naming lock
  refusal.
- **Template profiles.** The driver's `--template` knob selects the
  storage-side baseline: `storage` (the default — the Debian + product
  template) or `mint` (the bare Cinnamon desktop; the product joins
  through the first-time-user installer — `install-two-node` when the
  draw includes two-node items, `install-single-node` otherwise — and
  the two-node lab's P2P wiring goes through NetworkManager instead of
  ifupdown). The GUI probe runs under the pinned survey config (both
  `ZFSCONFIG_PATH` and `ZFSUTILITIES_CONFIG_PATH` — the GUI's Python
  side reads the latter name) and with `GTK_USE_PORTAL=0`, so native
  dialogs stay in-process on every distro. Multi-table pages resolve
  their primary selectable view through `gui_catalog.PRIMARY_VIEW_ATTRS`,
  wait boundedly (`SURVEY_READY_TIMEOUT`, default 30 s) for async page
  refreshes (Performance Alignment, Disk Inventory, Dashboard Tasks,
  Schedule), and ensure the needed rows exist (one for single-row roles,
  two for `select-multi`, across both L2 widgets and L3 composites) via
  action buttons, inline page Add buttons, or product state helpers
  before running each item.
- **No back-porting.** A release-mode finding goes to `FINDINGS.md`,
  is fixed forward in the dev tree, and is verified by replaying the
  same archive against the fixed tree; `upgrade-zfsutilities` remains
  the only update mechanism.
