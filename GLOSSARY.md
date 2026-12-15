# Glossary

**Items to be added by Zcode:**


Plain-language definitions of terms as they are actually used in this
repository — in agent work reports, the session notes, CI output, and the
docs. Entries are added alphabetically as jargon comes to light, without
waiting for a request; a term belongs here the moment a report has to
pause to explain it.

## ACL

Access Control List. In this repository the word almost always means
the iSCSI kind, not filesystem permissions: inside each target's TPG,
LIO keeps a per-initiator ACL that admits one compute node — identified
by its IQN — and says which LUNs it may see, the "mapped LUN" grants
(reports say "ACL MappedLUN" for the grant and "TPG LUN mapping" for
the export itself). The distinction is load-bearing in the
boot-incident work: `iscsi-recover-encrypted-luns` originally rebuilt
TPG LUN mappings but never ACL MappedLUNs, so a recovered node could
come up with LUNs mapped yet no initiator granted; recovery now
rebuilds both, the pool state map (version 2) records every grant —
initiator, mapped LUN, LUN — so reconcile and the boot verifier can
restore and check them exactly, losing a still-expected grant is
refused (FATAL) never silently remapped, and `safe-iscsi-save`'s
authoritative gate compares every old mapping and grant before any
write. ZFS filesystem ACLs exist too (`acltype` and friends — a
locally-set one simply rides the property manifests like any other
dataset property), but nothing in the repository manages them directly.

## answer channel

The way a run's questions reach a person who can reply. A run has one when
the GUI launched it with the input hold channel (a tab Run job, a dataset
action, or a Schedule-tab Run Now profile) or when it was started from a
terminal; such a run is *interactive* and may ask. A run without one — from
cron, or with input redirected — is *headless*: it never asks, a lock
conflict waits a bounded time and then aborts, and a yes/no question takes
its default answer. One rule covers every launcher: a step may wait for an
answer only when its run has an answer channel.

## ashift

The power-of-two exponent behind a ZFS pool's on-disk block size:
ashift 9 means 512-byte blocks, ashift 12 means 4096-byte blocks. It
is fixed at pool creation and can never change afterwards, which is
why the create-pool wizard and the Alignment view treat it as the
foundation of the blocksize stack. The Disks tab's Pool Topology pane
shows it on each pool row as the ashift-based blocksize — `4096 bytes
(ashift 12)` — so the number can never be mistaken for a disk's
sector size.

## autoinstall

Ubuntu's unattended-installer format: a `#cloud-config` file (plus a
companion `meta-data` file) that answers every installer question in
advance. The itf ubuntu template profile uses one instead of a Debian
preseed — the seed pair is served over the same dev-side HTTP server and
the boot ISO points the installer at it (`ds=nocloud-net`). The Debian
equivalent is a preseed; Proxmox uses its own answer TOML.

## autoproceed

A setting (`Y` or `N`) that decides whether a script stops to ask "Press
enter to continue" before a step. In `zfs-send-receive` it covers one
confirmation only: the one after the list of datasets about to be copied.
After that the script behaves as if it were `Y`. The Backup, Offsite and
Restore tabs show it under **Advanced**. Backup and Offsite default to `Y`;
Restore defaults to `N`, so a restore asks once before it starts copying. A
run with nobody at the keyboard (a scheduled run) continues either way.

## backstore

LIO's named handle for a block device it serves over iSCSI — the
`/backstores/block/<name>` entry pointing at a zvol's `/dev/zvol/...`
device. The VM-disk tooling here creates them named `vm-<id>-disk-<n>`,
but the name is only a birth label: which device a backstore serves is
the truth. The busy resolver matches exports by device and never by
name, so a renamed or reused backstore cannot drag the wrong dataset
into a diagnosis.

## bandwidth limit (`--bwlimit`)

rsync's own transfer-rate limit: `--bwlimit=RATE` keeps an average rate
by writing a block and then sleeping, so short bursts can exceed it. rsync
understands RATE in its own way — a bare number is KiB/s, `MB` means
1000-based units, and the slowest pace is 1 KiB/s — so ZFSutilities never
hands it a typed rate: `command_builders.rsync_bwlimit` first parses the
rate with the one parser every transfer uses and then emits whole KiB
(`100M` becomes `--bwlimit=102400K`). ZFSutilities relies on it in one
place only: an rsync step whose both endpoints sit on other hosts, where
the pacer cannot sit in the stream.

## blocker

Something that holds a dataset or pool and stops it from being exported
or destroyed: a running VM, an iSCSI [backstore](#backstore) serving one
of its zvols, an NFS or SMB share, a busy process on a mountpoint, or an
active `zfs send`/`receive`. The Pools page collects a pool's blockers
before any export and offers to remove each one with approval. A holder
is matched by what it really serves, never by name: an iSCSI backstore
counts only when its device is this dataset's own `/dev/zvol/...` path,
and a running VM counts only when its configuration names this dataset.
A backup pool that holds replicated copies of VM disks therefore reports
no blockers for the live VMs and LUNs those copies are named after. Only
conditions that block an export are collected — a clone or a dormant
receive-resume token blocks a destroy, not an export.

## campaign (campaign plan)

A campaign is one phase of the integrated-testing roadmap that groups
related journeys under a single goal. The recovery-scenario campaign
(phase 3.9) is the model: journeys j15–j18 share one lab and one
scenario catalog. The **campaign plan** is the owner-approved plan that
scopes the campaign before any of it is built. The plan gives every
scenario a stable ID: `S` for a full scenario, `M` for a small
wrong-input case such as a mistyped identifier or a wrong passphrase.
It names the journey that tests each scenario and orders the work into
gates (G0, G1, and so on). It also names the **wrap criteria**, the
conditions that close the campaign: every finding in a terminal state,
the [requirements register](#requirements-register) seeded, the
coverage map updated, fresh runs green. A campaign starts only when the
owner names the need. The plan is not a repository file; the roadmap
row, the journeys, and the coverage map are what remain of it. The
full account is `docs/docs/developer-guide/itf-coverage.md`.

## capped table window

Every treeview table in the GUI sits in its own scrolled window that
sizes to its rows: the window grows with the data up to 20 visible rows,
then stops growing and scrolls inside instead, while an empty table
keeps a small header-only floor. The shared helper is
`gui_helpers.capped_treeview_scroll`; the one-row allowance past the
target absorbs a classic horizontal scrollbar so the 20th row stays
visible. A caller can instead pin a constant window
(`fixed_rows=True`), but every shipped table uses the natural-sizing
default.

## casper

The live-boot layer inside Ubuntu-based installer media (Ubuntu Server,
Linux Mint). It unpacks the live system from the ISO, and it decides how
a preseed reaches the installer: casper loads a `/preseed.cfg` found in
the initrd unconditionally, but fetches one from a `url=` boot parameter
only in netboot mode — which is why the itf mint template bakes its
ubiquity preseed into a patched initrd instead of serving it over HTTP
like the Debian and Ubuntu profiles do.

## CI

Continuous Integration: the GitHub Actions pipelines that automatically
build and test every push. For this project, CI runs the lint checks and
the test suites on GitHub's pinned `ubuntu-24.04` runner image, as the
unprivileged `runner` user. CI differs from the development desktop in
ways that matter: it installs a newer pytest, and it lacks the desktop's
root-owned leftover files — so some failures appear only on CI ("CI-only
failures"), and CI flakes can resist being reproduced locally (the
2026-10-31 dashboard TTL-cache flake was fixed green without a local
failure ever being produced). A "CI run" is one execution of the pipeline.
Rerunning a failed job is normal triage, but the run recorded at a release
tag is never redone or moved — "the tag run stays red by rule," because
tags are history.

## clock walk

The survey's aging technique: ZFS records a snapshot's `creation` from
the system clock at the moment it is taken, and that timestamp cannot
be backdated — so to stage snapshots that are genuinely months old, the
world staging walks the guest clock backward once (after freezing NTP)
and then forward through each planned moment, creating snapshots with
the product's own naming as it goes, and finally restores the clock
from the dev host (the guests' time authority). A forward-only fence
(the `itf_guest_time_*` helpers in `guest-lib.sh`) refuses any backward
or lateral jump after that first deliberate rewind, so a walk can only
age forward. Related: world variant.

## common snapshot

A snapshot that exists on two datasets under the same GUID — usually a
source dataset and a copy made from it. The matching GUID proves the two
are the same snapshot. An incremental send starts from the most recent
common snapshot: the destination already has it, so only the changes since
then travel. With no common snapshot there is nothing to start from, and
the copy must be a [full copy](#full-copy). `zfscommsnap` finds the common
snapshot.

## compositing

A desktop feature that lets windows be drawn with transparency. The
GUI's modal-dialog dimming paints a translucent black sheet over every
other window's contents while a dialog is open; on a composited desktop
the sheet blends with what is under it, and without compositing it
renders as a flat dark tint. Either way the sheet is only a visual cue:
the dialog blocks input on its own. See modal sheet, window manager.

## config version

The saved configuration file (`/var/lib/zfsutilities/config.json`)
carries a `config_version` number: the generation of its JSON schema.
Every release that changes the saved-config structure ships a migration
in `python/config_migrations.py` and bumps `CONFIG_VERSION`. Migrations
run automatically, forward only — an older file is upgraded on load; a
newer one is never downgraded. The warning

    WARN: Config version 31 is newer than software expects (30).
    Some features may not work correctly.

means the saved config is newer than the running software: something
newer already ran on this host and saved the config, and older software
is now reading it — classically after a rollback (here: the config was
migrated to generation 31 by 0.136.0-era software, then the host ran a
generation-30 release again, so every GUI start warned). It is a
warning, not a failure: the software still starts, and keys it does not
know ride along in the file unharmed (the 30→31 migration only dropped
two dead restore-page keys, which older releases tolerate). It stops
appearing once the software is again at least as new as the config.
Since the archive mechanism landed, the config loader preserves the
pre-migration state of every generation under `config-archive/`, and
`switch-version` restores the matching archive on a rollback instead of
letting the mismatch happen.

## controlled reboot

The planned, one-time reboot of stewie (the storage node) that closes out
the 2026-10-27 iSCSI boot-incident hardening campaign. The label is the
campaign's own — it appears nowhere in the code; the authoritative step
list is the "Corrected exercise sequence" file. In brief: deploy the
current release to both hosts first (the precondition); refresh the
recovery authorities with `sudo safe-iscsi-save`; reboot once; expect the
boot journal to log "post-restore verification PENDING" with DRIFT lines
naming vm-101-disk-1 and vm-202-disk-5 (normal until the encryption keys
load; the encrypted-aware verdict since repair plan 027 — an every-boot
expected FAILED trained operators to ignore the verifier, so keys-pending
drift now journals PENDING and FAILED is reserved for unexpected drift);
converge within the same boot (load keys →
`sudo iscsi-recover-encrypted-luns` → `sudo export-iscsi-state --check`
returning success); Dashboard shortfall rows clear. The exercise proves
the 2026-10-27 incident class — the node silently coming up with 3 of 33
LUNs mapped while every gate passed — is dead: nothing silent, nothing
destroyed, one clean recovery.

## conveyance self-test

A SMART self-test mode (`smartctl -t conveyance`) that checks for damage
incurred while a drive was being transported — meant for newly received
or recently moved drives, and typically minutes long. A drive supports
it only when its firmware implements the test: `smartctl -c` prints the
conveyance recommended polling time only for supporting drives, so the
Disk Inventory's Surface Test dialog offers the option only then.

## counterpart dataset

The "other side" of a backup relationship. For every snapshot slated for
deletion, the retention safety check (`zfscheckagainst`) computes the
dataset that holds the matching copy — the source's backup on the
destination pool, or the destination copy's origin — and refuses to delete
the last snapshot the two still share, so incremental backups can continue.
A counterpart can be absent while its pool is online: the property-manifest
store exists only on the destination, and an archived VM's live datasets
are gone while their backups remain. An absent counterpart protects
nothing, so it never blocks deletion on its own.

## critical script

One of a short list of commands that `deploy-version` looks for in a
freshly deployed version — `zfs-send-receive`, `zfsdelsnap`,
`zfsauditholds` and a few others. Scheduled runs and other scripts
depend on them, so a version without one is incomplete: `deploy-version`
warns and names each script it misses.

## D-state

A process sleeping so deeply that nothing can interrupt it — the state
letter `D` in `ps` output (`uninterruptible sleep`). It happens when a
process waits on the kernel itself, most famously on a ZFS ioctl that
cannot complete: `zpool export` on a pool whose zvol backs a live iSCSI
LUN session sits in D-state until the holder goes away, and no kill —
not even SIGKILL, not even a subprocess timeout — can reclaim it. This
is why the GUI's export fence is a bounded *wait* (stop waiting, keep
the window alive) rather than a kill, and why the recovery removes the
holder instead of disciplining the command.

## dataset action

A GUI operation that mutates pools or datasets — destroy, sever clone,
rewrite data, apply profile, create/grow/maintain/migrate a pool, wipe
labels, enroll a pool. Each one runs on its own runner, and more than one
may be in flight at a time; what serializes them is the
[dataset lock](#dataset-lock) each one takes, not a shared queue. When a
dataset action collides with another operation, its confirmation is
refused with a warning that names the lock's holder.

## dataset lock

A reservation on a pool, dataset, or snapshot that serializes ZFS
operations across everything the project runs — GUI actions, backups,
offsite transfers, scrubs. Locks live as small JSON files under
`/run/lock/zfsutilities/`, shared between the Python GUI and the bash
tools, with three types: read (`r`), write (`w`), and destroy (`x`). They
are hierarchical: a write lock on a pool root blocks write actions on
every dataset below it, so an offsite transfer receiving into a pool
fences mounting inside that pool until it finishes. When an action is
refused because another operation holds the lock, the Datasets page
names the holder in a warning dialog instead of failing silently.

## dataset lock conversion

A same process that already holds a dataset lock and asks for a stronger
one (read → write → destroy) gets its lock upgraded in place: the lock
file is rewritten with the new type instead of being released and
re-acquired. That matters because a release-and-reacquire gap is exactly
where a second job could slip in — a restore destroying the destination
another restore is preparing. A weaker request never weakens the held
lock.

## deferred destruction

`zfs destroy -d`: marks a held snapshot for deletion instead of
destroying it now — it disappears by itself once the last hold on it is
released. The busy resolver offers this as its safe default for
deliberate hold tags: no hold is released by the tool, and the hold's
owner keeps control until they let go.

## DEL

One of the three change classifications `upgrade-zfsutilities` prints
when comparing the deployed tree against the baseline manifest
(`upgrade_lib_classify` in the upgrade library): **MOD** — the file
exists in both but differs; **ADD** — new in this version; **DEL** —
the new version deletes it, so the upgrade removes it from the deployed
tree (behind the usual safety checks). The baseline is *captured* on
the first upgrade over an unmanaged tree (trust-on-first-upgrade,
FINDINGS F-025: pre-existing local modifications are absorbed, not
flagged); later upgrades scan against it and offer to salvage local
content. The rule the j19-baseline-capture journey taught: a DEL anchor
must be a file inside a deployed tree — deploy-version copies `bin/
lib/ python/ docs/ share/ VERSION` only, so a repo-root file
(README.md) can never be the deleted file, while a docs/ file can. The
upgrade ITF journeys exercise the classification live.

## dependency graph

GitHub's list of everything a repository depends on, shown under
**Insights → Dependency graph**. GitHub reads package manifests by itself
(here: `requirements-dev.txt` and the workflow files). Anything else, such
as the OS packages the installers require, reaches the graph only through
GitHub's dependency-submission API. See `docs/docs/developer-guide/dependency-graph.md`.

## dependency snapshot

The JSON document the dependency-submission API accepts: one named group of
packages per manifest, each with a package URL. `.github/workflows/dependency-graph.yml`
builds one from `check-prerequisites --list-prerequisites` on every push to
`main` and submits it, so the newest snapshot replaces the previous one.

## device filter

The setting `global_filter` in LVM's configuration file
(`/etc/lvm/lvm.conf`). It tells LVM which disk devices it may read, so it
never scans the others. On a compute node the VM disks arrive as block
devices too, and each VM holds volume groups of its own; without a
filter the host's LVM reads those as well and warns about groups that
carry the same name as the host's. An allow-list filter (the kind the
`lvm-filter` task of `node-fixups-0.145.3` writes) names the few
devices that back the host's own root volume group and rejects every
other device.

## dp module identity

A debugging phrase from the 2026-10-31 CI flake investigation. `dp` is
the shorthand variable name the Python test suites use for a page module:
`dashboard_page` in test_dashboard_page.py (and the same shorthand names
`disks_page` in that page's own suite). A module's "identity" is which
in-memory module object the name resolves to. If the same module ends up
imported twice in different states — once with the real GTK, once under
the mocked GTK context — there are two separate module objects, each with
its own module-level caches, and a cache-related test can pass or fail
depending on which object it sees. The diagnostic in
`test_failure_is_not_cached` prints the dp module identity alongside the
cache contents precisely so that a dual-module-instance cause would be
visible there.

## drift

Divergence between two things that are supposed to match. The boot
verifier prints DRIFT lines when the live iSCSI LUN mappings differ
from the pool-resident state map; the pool-identity fence warns when a
pool's GUID changed under the same name; config drift is a saved config
whose shape no longer matches what its version stamp promises. Drift is
an observation, not itself an error — each fence decides which drift is
fatal, which warns, and which is by design (a one-sided pool name is
deliberately not drift).

## ensure-precondition

The function survey's order-safety rule for GUI items: when a
row-needing interaction (select, toggle, edit) meets an empty store,
the probe clicks the page's own Add control to create the row before
running the interaction — bounded to three creations per page per run,
with any Add dialog answered per the item's response profile. Only
Retention ("Add Policy") and Check Against ("Add Row") own row-creating
controls; pages whose rows come from config or system state keep their
blocked verdict when empty, because cold-start emptiness is coverage,
not starvation. A failed ensure keeps the blocked verdict too — it
never fails an item. Related: response profile, world variant.

## exit trap

A command bash runs when a script ends, whether it finishes or calls
`exit`. A signal that kills the script outright skips the trap. The
scripts in this repository never assign `trap … EXIT` themselves: each
adds its cleanup to one list with `append_exit_trap` (from `bashinit`),
so every part's cleanup keeps its place beside the others. A cleanup
armed inside a subshell runs only in that subshell, and a test suite
that sources such a script puts the list back at each test reset.

## exit-status bits (smartctl)

smartctl's exit status is a bitmask, not a single error code: each bit
names one finding (8 = the disk is failing, 32 = the error log holds
entries, 64 = self-test errors, and so on). A nonzero exit therefore
often *accompanies* a full report rather than replacing it, so the
project gates on whether smartctl printed output and uses the exit
status only to explain it — the SMART Details warning names the set
bits ("error-log entries (rc=32)") instead of hiding the report behind
the nonzero code.

## Feeder

A small side process on the compute node that holds the writing end of
the pipe behind a [hold session](#hold-session). Nothing is ever written
into that pipe; it only stays open. When the process that took the lock
ends, for whatever reason, its feeder ends with it, the pipe closes, and
the storage node's agent releases the lock. Until 0.145.3 the hold ran
with `ssh -n`, which closed the pipe at once, so a forwarded lock was
released the moment it was taken.

## fence

In the iSCSI two-node setup, the fence is the systemd service and timer
(`zfsutilities-iscsi-fence.service`, a 5-minute tick on the compute
host) that watches the storage link: when the node cannot reach its
iSCSI storage, the fence isolates it so a half-connected compute node
cannot corrupt shared state. The Dashboard reports a failed fence as a
warning row. More generally, reports use "fence" for any structural
barrier that keeps an unsafe condition from causing harm unattended — a
private Xvfb display fencing tests off the real desktop, a gate fencing
a degraded write. The house rule: fences rank above protocols; safety
must hold when nobody is watching.

## finding

A product defect that a journey observed through the end-user surface,
recorded as one row of `tests/integrated/FINDINGS.md` with an F-number
(F-052, for example). The row carries the date, the journey, the
symptom, the journey's results directory (the raw evidence), and a
status. A test-harness bug is not a finding: it is fixed directly in
`tests/integrated/` and never gets a row. Each row ends in exactly one
**terminal state**: `verified`, `accepted` (the owner waives it),
`documented`, or `superseded`. A finding marked `verified` was closed
through a [repair plan](#repair-plan); a UX gap it revealed moves to
the [requirements register](#requirements-register). **Triage** is the
act of deciding which state each open finding ends in.

## floor

The lowest version a requirement accepts. `pytest>=7.4` in
`requirements-dev.txt` has the floor 7.4: pip may install 7.4 or anything
newer, and on a fresh install it takes the newest release available. A
raised floor therefore changes nothing on a fresh install. It changes one
thing on a machine that already holds an older copy — pip must replace
it, and a distro package sets a trap there (see
[RECORD file](#record-file)). In this repository Dependabot's pip pull
requests raise floors (`versioning-strategy: increase` in
`.github/dependabot.yml`); they do not pin versions.

## full copy

A copy that sends a snapshot whole, instead of the difference from a
[common snapshot](#common-snapshot). ZFSutilities' full copy takes one of
two forms, chosen by the `dointermediates` setting. With `'Y'` it is two
steps: the oldest source snapshot as a full stream, then every later
snapshot up to the target. With `'N'` it is one full stream of the target
snapshot alone. A restore uses the two-step form to rebuild the complete
history. The Offsite page defaults to `'N'`, so an offsite pool receives
only the snapshot the run asked for. See
[intermediate snapshot](#intermediate-snapshot).

## full gate

Short form of [full unit gate](#full-unit-gate), the phrase reports use
("the full gate is green") for the complete unit-tier run — every suite
via `tests/run-tests`, soak suites excluded unless `--with-soak`. When a
report says full gate, nothing was cherry-picked: the whole unit tier
ran, at the end, before reporting, per the house rules in
tests/AGENTS.md.

## full unit gate

Running the complete unit-tier test gate — every suite, not just the
ones affected by the current change — via `tests/run-tests`: all bash
suites (`tests/test-*`) plus the whole Python pytest leg
(`tests/python/`), with the long-running `*-soak` timing suites skipped
by default and included only with `--with-soak`. The phrase compresses
three house rules (tests/AGENTS.md): iterate on affected suites only,
never debug against a full run, and run the full gate once, at the end,
before reporting. A "gate" generally is any check that must pass before
work counts as done — lint (ruff, shellcheck), docs integrity, and the
test suites; the release gate is the full run plus `--with-soak`. The
unit tier is distinct from the integration tiers: `tests/integration/`
(root-gated, real pools) and `tests/integrated/` (journey guests), which
run for their own reasons, not as part of the unit gate.

## function survey

The j22 journey: a randomized sweep over the end-user-visible
functions. Each run draws a fresh random sample of at least half the
sampling universe, shuffles the order, archives the list, and executes
every item with full logging — CLI commands from the tree under test
and GUI operations driven through the real window. Repeated runs
explore different corners of the surface; the sample archive makes any
single run exactly repeatable.

## gate

A check that must pass before something is allowed to happen. Gates
refuse rather than warn: safe-iscsi-save compares live iSCSI mappings
against the expected-backstores manifest and refuses to write on a loss;
switch-version's config-generation gate refuses a downgrade it cannot
do safely; lint, docs integrity, and the test suites gate a release.
The 2026-10-27 boot incident happened because every gate passed while
counting the wrong thing (backstores instead of LUN mappings) — which is
why gates are red-proofed (temporarily disabled to prove their tests
actually fail) and authority-keyed (compared against the manifest/map,
not raw counts).

## green

Passing. A suite, run, or CI check is green when every test in it passes
(zero failures); the opposite is red. Typical usage: "full suite green,"
"CI fixed green." One caution travels with the word: in the bash suites a
failed test can display a misleading verdict line, so the failure count —
not the displayed verdict — is the truth.

## guest agent (QEMU guest agent, qga)

The small service (`qemu-guest-agent`) inside a VM that lets the
hypervisor ask the guest questions — for this project, the guest
filesystem block sizes behind the Blocksize Alignment view
(`alignment_guestfs.py` asks through `qm guest cmd <vmid> ping` /
`qm guest exec`).
Three separate conditions get confused under one label: the VM's PVE
config lacking the `agent:` line ("not configured"), the service not
answering ("not running"), and the VM being stopped — the classifier
names them separately, and a failed probe logs PVE's raw stderr so the
real cause survives. On the compute node the channel shows up as a
`<vmid>.qga` socket plus a `virtio-serial` bus on each VM's `kvm`
command line.

## GUI

The GTK3 graphical application for managing backups, snapshots,
retention, disks, iSCSI, and their dashboards:
`python/zfsutilities_gui.py` plus the page modules in `python/`. It
always runs as root (`sudo`), because every operation targets live ZFS
pools. In the test suites the GTK layer is faked with the `mock_gtk`
context so GUI code can be tested headless, and the one realized-window
check runs under a private Xvfb display.

## hangup

What the kernel does to a job whose terminal goes away: it sends the job
the hangup signal (SIGHUP), which ends it. A job started as its own
session with a terminal on stdin has that terminal as its controlling
terminal, so it is hung up the moment the other end closes — which is
what happens to a Run Now step when the GUI is killed: before the step
can notice that its answer channel closed, it is hung up. The step's
exit cleanup still runs, and the profile runner records the hangup as a
closed answer channel (rc 9).

## Hold session

The SSH connection through which the compute node keeps a dataset lock
on the storage node. The lock agent there holds the lock until the
connection's input closes, so the connection is the lock's lifetime: a
release ends the session, and so does the end of the process that took
the lock. See [Feeder](#feeder) for what keeps it open.

## hold tag

A named bookmark placed on a snapshot (`zfs hold`) that refuses its
destruction until someone releases it by name (`zfs release`). The
backup rules here place product holds (`offsite-*` and friends) through
zfshold so retention stays honest. The busy resolver classifies the
tags it finds into deliberate holds (never released by the tooling) and
`.send-*` cancelled-transfer leftovers (safe to release on
confirmation).

## holding pool

An imported pool that lends space to a migration without becoming the
destination. Pool migration copies a pool into a reserved namespace on the
holding pool, destroys and rebuilds the source pool, then copies back and
removes the namespace. Dataset migration uses one when the source pool
cannot hold a copy beside the original: the reblocking copy is built on
the holding pool, and once verified it is sent back after the original is
removed. The holding pool keeps its own name and datasets throughout.

## idiom

A recurring, recognized code pattern that other work reuses by
reference: "the datasets-page idiom," "the scroll save/restore
idiom," "the workload-profile dialog idiom" each mean "build it the
way that existing surface does" — the named page is the reference
implementation. House style now uses the word sparingly in agent
reports (name the pattern plainly instead), but the developer docs
still use it freely.

## idle bound

The longest the transfer pacer waits for a peer that is connected but
sends nothing. Waiting itself is normal: the other side may be busy with
its disks. Waiting forever is not. After an hour without a single byte
(`PACE_STREAM_MAX_IDLE_SECONDS`), the pacer stops with a reason instead of
hanging the step; the bound can be raised for a source known to pause long.

## in-place edit

A table cell edited where it stands, without opening a dialog. Click the
cell and an editor opens inside it, holding the saved value. Enter or Tab
saves, and Tab moves on to the next editable cell; Esc, or a click outside
the table, discards. On the Disks tab, the Enclosures table's Name and Max
I/O Rate cells work this way. A save is written at once, and the table is
never rebuilt while an editor is open, because a rebuild cancels the edit.
An edit that changes nothing saves nothing.

## incomplete dataset

The dataset a resumable `zfs receive` (`-s`) leaves behind when its
stream stops: it exists under the destination's name, holds the data
received so far, and carries a [resume token](#resume-token). A dataset
migration's re-run resumes an interrupted copy-back from it. While the
original is gone, the [staging copy](#staging-copy) is the only complete
data, so the migration can then be finished or rolled back, but not
discarded.

## initramfs

The small file system Linux loads at boot, before the real root
filesystem is mounted. It holds the drivers and tools the boot needs to
find and mount the root. When the root filesystem is on an LVM
logical volume, the initramfs carries its own copy of LVM's
configuration file, so a change to `/etc/lvm/lvm.conf` takes effect at
boot only after the initramfs images are rebuilt
(`update-initramfs -u -k all`).

## input hold

The GUI's channel for a script question. A job the GUI launches gets a
pseudo-terminal (PTY) on stdin, so its terminal checks pass and it can
prompt; the ask helpers (`ask_yn`/`ask_line`, `input_hold`) also print
`ZFSU-INPUT-REQ` marker lines that the job runner intercepts and turns
into an answering panel in the GUI (`ZFSUTILITIES_INPUT_HOLD=Y` arms the
helpers). The typed answer flows back through the PTY as if it were
keyed into a terminal window. A Schedule-tab Run Now profile gets the
same channel, with a time limit on each question (see unattended run).
Without the GUI the helpers ask on the terminal directly. The mechanics
live with BackupRunner (tab jobs), profile_run (Run Now), and
input_channel in the python-modules reference.

## intermediate snapshot

A snapshot on the source that sits between a copy's starting point and the
snapshot the run is sending. It was created by an earlier run and is not
the target. `zfs send -i` skips these snapshots, so only the target
arrives. `zfs send -I` carries them, and the destination ends with an
unbroken history. The `dointermediates` setting chooses: `'Y'` for `-I`,
`'N'` for `-i`. See [full copy](#full-copy).

## invariant sweep

The checks the function survey makes of the whole lab at the end of a
run, after every item and before the scratch world is torn down: all
pools healthy, the pinned config still valid JSON, the lock directory
empty, no stray `.send-` or unplanned holds on the scratch datasets,
no `/tmp` litter, and a recorded verdict for every drawn GUI item.
Per-item verdicts say whether each action worked; the sweep says
whether the actions together left the system intact — cross-item
damage is what it exists to catch. It runs in every world variant and
its findings fail the run. Related: world variant, function survey.

## IQN

iSCSI Qualified Name — the unique permanent name every iSCSI
participant answers by: each initiator (the compute node logging in)
carries one from `/etc/iscsi/initiatorname.iscsi`, and each target
carries one built from the site's `IQN_PREFIX`
(`iqn.<year>-<month>.<domain>:<label>`). The two-node installer
derives both from node.conf, and the pool state map records ACL
initiators by IQN name — which is why a rebuild must re-grant by that
exact name (the grant dimension, map schema version 2) and why a
renamed initiator shows up as drift rather than silently losing its
LUNs. Report phrases: "the initiator IQN," "IQN prefix mismatch."

## journey

A script that plays one realistic end-user scenario end to end against
a disposable test guest — a temporary virtual machine created for the
run. A journey installs and drives ZFSutilities the way a first-time
user would, then checks the results in the guest: ZFS state, wiring
files, exit codes, GUI rendering. A journey is not a test suite: it
proves a workflow, not a function. Journeys live in
`tests/integrated/journeys/` and run with `itf journey run <name>`.
Reports call them by short names: j15 is `j15-iscsi-boot-keys`. The
[function survey](#function-survey) is the journey that draws a random
sample instead of following one fixed path.

## Keepalive

A short line (a single dot) that the storage node's lock agent writes at
a fixed interval, 30 seconds by default, while it holds a lock for the
compute node through a [hold session](#hold-session). Nothing reads the
line for content. It proves the session is still there: once the write
fails, the session is gone, and the agent ends the hold instead of
waiting forever. `ZFSLOCK_REMOTE_HOLD_KEEPALIVE` sets the interval.

## keys pending

The posture of an encrypted LUN whose key is not loaded — on this
project, specifically after a storage host reboots without its key
device: the plain LUNs keep serving, the encrypted LUN's backstore is
not restored (the boot journal records PENDING), and the pool state
map classifies it keys-pending. Nothing may read the encrypted device
while pending (the read stalls for hours against the dead target), and
the upgrade path must not write iSCSI state — the pool map stays the
recovery authority until the key ceremony. j25 exercises the whole
posture.

## Lane

One of the parallel development repositories this project is worked in
(pub, pub2, pub3). Each lane is a full checkout of the same project with
its own history; finished work is merged from a lane into the main
repository, and the lanes are then fast-forwarded to match. Lanes let
several sessions work at the same time without stepping on each other.

## lane working file

The file where one lane keeps its working notes while it develops:
`session-notes/<lane>.md` at the repository root. Only that lane writes
the file, so a lane merge never has to combine two versions of it.

The [publication pass](#publication-pass) reads every lane's working file,
moves undocumented gotchas and open threads into `SESSION_NOTES.md`, and
clears the file. Cleared notes remain recoverable from git. Compare
`SESSION_NOTES.md`, which holds only the notes that outlive one
development cycle. See [Lane](#lane).

## linked clone

A Proxmox clone that shares the template's disk blocks instead of
copying them: `qm clone` (without `--full`) creates an LVM-thin snapshot
of the template's `base-` volume, so the clone is metadata-only and
instant, and writes go to new thin blocks while reads fall through to
the shared blocks. The itf harness uses linked clones for journey
guests (`ITF_CLONE_MODE=full` in the site config opts back into copies
for storages without linked-clone support). On LVM-thin the link is not
recorded in volume IDs, and a thin snapshot keeps its blocks even after
the origin volume is destroyed — so rebuilding a template never breaks
guests already cloned from it. Compare a full clone, which copies every
allocated block (minutes for a large template).

## LIO

Linux-I/O target: the Linux kernel's built-in iSCSI target subsystem —
the thing that actually serves this project's zvols to the compute
node over the storage network (on this site, stewie serves the
zvol-backed LUNs through LIO and tweety's VMs log into them).
`targetcli` is its management shell over rtslib-fb,
`/etc/rtslib-fb-target/` holds its saved configuration (saveconfig,
refreshed only under `safe-iscsi-save`'s loss-refusing gate), and the
"LIO tree" is its live configuration of targets, TPGs, backstores,
and LUN mappings. Nearly every iSCSI feature here — the state map,
reconcile, the boot verifier, the safe-save gate — reads or rebuilds
the LIO tree; the test journeys' "LIO total loss" scenarios exercise
losing it entirely. Report phrases anchored here: "LIO holds the
zvol" — while a zvol is exported, ZFS destroy answers `dataset is
busy` (holds before destroy); "concurrent LIO mutators" — anything
else editing the target config while repo tooling runs; "LIO portals
are host-level sockets" — the `0.0.0.0:3260` wildcard binds
`INADDR_ANY:3260`, and while any TPG rides it, no specific `:3260`
portal can be created.

## load-bearing

Report adjective for a thing other things silently depend on: remove
or break it and nothing complains immediately — the failure surfaces
much later, somewhere else. "Load-bearing comment" (the comment a
future edit must read to keep a subtle invariant), "load-bearing
record" (the run-tagged guest records: the invariant that a run dir
with guest records is a lab that may still exist is exactly what
`--rerun` sourcing and the orphan fence rely on — the verdict-time
teardown deletes records only together with their guests), "the
distinction is load-bearing" (ACL entry: mapped-LUN grants vs TPG
mappings). Spotting one is a wrap-up finding in itself.

## Lock authority

The node that holds the lock for a dataset. In a two-node install it is
the storage node for every pool in the [pool map](#pool-map); every
other dataset, and every dataset on a single-node host, is locked on the
local host. A job on the compute node asks the lock authority instead of
taking the lock locally, so a job on either node meets the other's lock.

## lock caller

The job a [dataset lock](#dataset-lock) was taken for: a profile run, a
GUI job, or nothing. Every lock file names the code that holds it in its
`script` field. That name is often the same helper for every job — the
backups all run `zfs-send-receive` — so a lock also records a `caller`
when the program that started the holder names the job. The Dashboard's
**Held by** column shows the caller, and shows the script when the lock
has none. A script run on its own records its script alone.

## loginctl

The `loginctl` command queries systemd-logind, the part of the system
that tracks who is logged in where. The desktop-notification resolver
uses it as a fallback: when the process carrying a notification has no
launch hints about the desktop user (a scheduled root run, or a GUI
elevated through pkexec), `loginctl list-sessions` / `show-session`
report the active graphical session (X11 or Wayland) and thereby the
user whose notification daemon should receive the bubble.

## loop device

A pseudo block device the kernel binds to a file or another block
device (`losetup`). The Datasets page uses one to make a ZFS volume
mountable: **Mount** on a volume attaches its `/dev/zvol/...` device to
a read-only loop device with partition scanning, and the volume's
partitions then mount read-only under `/mnt/zfsutilities/...`. **Mount**
on a volume snapshot attaches the volume's
[snapshot device](#snapshot-device) the same way. The
attach is read-only on purpose — these volumes are often live VM disks
served over iSCSI. **Unmount** on the volume row unmounts every
partition by device (an exact-layer `umount`, so a foreign mount stacked
on a partition's mountpoint is never touched) and then detaches the
loop device.

## LUN

Logical Unit Number — a numbered export slot inside an iSCSI target.
In this project every LUN is a zvol: the storage node serves
`vm-<vmid>-disk-<n>` zvols through LIO, and the compute node's VMs
see them as SCSI disks after logging in. Two numbers ride the word:
the **TPG LUN** (the mapping inside the target — export slot N is
backstore X) and the **mapped LUN** (the ACL grant — initiator Y may
see target LUN N as its local LUN M); they differ whenever a grant is
non-identity (mapped 8 → TPG 0, the case that made the map's grants
dimension necessary). The safe-save gate compares LUN mappings, not
backstore counts, precisely because the 2026-10-27 incident passed
every count gate with 33 backstores defined and only 3 LUNs mapped.

## managed pool

A pool that is both registered and online. Managed pools are the only
pools the GUI may list or act on outside the Pool Registry table on
the Pools page. The scope helper `get_managed_pool_names`
(`feature_config.py`) intersects the saved registry with the imported
pool names, preserving registry order. See **registered** and
**online** for the two halves.

## marker

A small signal whose presence carries a meaning: a fixed line of text,
a variable, or a tiny file that says "this happened", "wait here", or
"say this only once". Reports use the word for six different things:

- **Cron launch marker.** Every scheduled line starts the runner with
  `ZFSUTILITIES_FROM_CRON=Y`. When the runner sees it, it stops writing
  to the cron log once its own session log exists, so that log holds
  only failures from before the log was created.
- **Input-hold markers.** The `ZFSU-INPUT-REQ` and `ZFSU-INPUT-ACK`
  lines a prompt prints, which the GUI's job runner turns into a
  question dialog (see [input hold](#input-hold)).
- **Print-once markers.** A tiny file in the [run dir](#run-dir) (the
  `checkagainst` subfolder) that a script drops after logging a note, so
  a message that would repeat for every snapshot is logged once per run.
  An exit trap removes the file. They live there, not in `/tmp`, because
  the scripts run as root and must not read a file another user could
  plant.
- **Snapshot-name markers.** The reservation files in the
  [run dir](#run-dir) (`nextsnap_*`) that record the snapshot name an
  interrupted run can reuse.
- **Step markers.** In an integrated test, a fixed line in a guest's
  install or serial transcript that a [journey](#journey) waits for
  before its next step, or uses as the exact place to inject a fault.
- **LUN markers.** A known byte pattern written through an iSCSI LUN
  and read back later, proving the same data is still being served.

A [hold tag](#hold-tag) is not a marker: it protects a snapshot instead
of signalling something.

## message-level gate

A filter on what a script prints to the terminal, set with the
`ZFSUTILITIES_MSG_LEVEL` environment variable (`DEBUG`, `VERB`, `INFO`,
`WARN`, or `FATAL`). Messages below the chosen level stay off the
terminal; the session log still records every message. `archive-vm` runs
its helper scripts under a `WARN` gate, so an archive run prints its own
step-by-step narrative and the helpers speak only when something is
wrong. Unset (the default), every message prints.

## meta package

A package whose only job is to depend on the current version of
something, so installing it always pulls the latest matching piece. The
prerequisite checker remediates a missing ZFS kernel module with
`linux-headers-amd64` (the headers meta package) rather than one
kernel's headers: the meta tracks every future kernel, so a routine
`apt full-upgrade` lands the new kernel's headers automatically and
`zfs-dkms` rebuilds the module on its own.

## migration phase

The step a dataset migration has reached, as its state file records it:
`building`, `staged`, `tearing_down`, `source_removed`, `swapped`. The
recovery choices follow from it: the copy can be finished once it is
verified (`staged` onward), and discarded only while the original dataset
is intact.

## migration snapshot

The snapshot a Migrate action takes on a dataset before copying it. A
rewritten copy must match this snapshot exactly, so the engine refuses to
swap in a copy when the dataset was written since the snapshot. Pool
migration takes a second one, named with a `-cutover` suffix, to catch up
writes made during the copy. Migration snapshots are never pruned by
retention.

## mock

A stand-in that imitates a real dependency during tests, so suites can
run without root, real pools, real iSCSI, or a display. The project's
principal mocks: `mock_gtk` (fake GTK widgets), `MockSubprocess`
(scripted `zfs`/`zpool`/`targetcli` responses), and the node-lib mocks in
the bash suites. The standing rule is mock fidelity: a mock must model
the real tool's actual behavior, because an unfaithful mock lets tests
pass vacuously — green while proving nothing.

## modal sheet

The translucent black layer the GUI lays over the contents of each of
its other windows while a modal dialog is open — the "darkened, as if
under a black sheet" look that replaced the older see-through fade. The
sheet is a layer INSIDE the window (the window's own contents are wrapped
in an overlay), not a window of its own: the desktop never places it, so
it cannot cover the dialog, follow the user to another workspace, or
outlive the GUI, and it takes no input — the dialog blocks input on its
own. The window's title bar is drawn by the desktop and stays normal.
Related: compositing, window manager.

## mount namespace

Each process on Linux sees mounts through a namespace: containers
(Docker, LXC, systemd units with `PrivateMounts`) get their own, so a
dataset can be mounted inside a container while the main namespace —
and every "who has this file open" tool run from it (`fuser`, `lsof`)
— reports nothing. That is the classic shape behind a "dataset is
busy" refusal with an empty `lsof`: the busy-resolver's report names
the holding pid and its mountpoint (found by scanning
`/proc/*/mounts`), and never touches the container itself.

## offsite candidate

A pool the Pool Registry (Pools page) marks for offsite rotation — the
backup pools that alternate between being attached to the storage node
and sitting off-site. The mark is the authority the pool-identity
detectors consult: a pool flagged this way is exempt from the
"not imported" and "not configured" warnings (detached is its normal
state; attached is still a known pool), while the GUID check still
applies — an attached rotation pool's GUID is recorded in the state map
so a pool reused under its name is caught.

## online

Imported and reported by `zpool list`, whatever the health value
(ONLINE, DEGRADED, …) — exactly the Pools page status. The word is
deliberately wider than a strict `health == ONLINE` check: a degraded
pool is still online. A registry row shown as IMPORTABLE or OFFLINE is
not online. See **managed pool** and **registered**.

## oracle

The authoritative source a check or exercise is judged against — the
answer key. When reports say "the oracle is the user's Corrected
exercise sequence file," they mean the controlled-reboot exercise is
verified against that file's steps, not against a summary or memory.
Distinguished from a mock (which fakes a dependency for testing): an
oracle defines truth for a verification.

## paced transport

The chain that carries a rate-limited rsync step: the helper
`lib/rsync-paced-rsh` stands in for `ssh` as rsync's remote shell, with a
[pacer](#pacer) on each side of the connection. The transport's parts
speak only when they fail, each with a line that starts with its own name
(`pace_stream:` or `rsync-paced-rsh:`). A failed step lists those lines in
the session log, and its warning names the cause with `The paced
transport failed: ...`.

## pacer

The flat rate limiter, `lib/pace_stream.py`: a small filter that reads
bytes on standard input, sleeps as needed, and writes them on standard
output, so a stream never exceeds the configured rate by more than two
chunks — including right after a stall. It replaced `pv -L`, which
enforces only a long-run average and bursts after every stall. The ZFS
send/receive, migrate, archive, restore, and read-through pipelines put
it between the data source and the writer. It is a transparent relay —
each read forwards what has arrived, as soon as it arrives — so
`lib/rsync-paced-rsh` can place it inside rsync's connection, in both
directions, and give limited rsync steps the same hard cap.

The pacer also waits instead of failing when its output is a
non-blocking descriptor — one where a write that cannot finish at once
reports "would block" instead of waiting. rsync starts its remote shell
with such a stdout, and a receiver busy with the filesystem stops
reading for moments at a time. The pacer waits for room and resumes
where it stopped; only a real end of stream ends the copy.

## package URL (purl)

A standard way to name a package from any ecosystem in one string:
`pkg:<type>/<name>`. `pkg:deb/debian/pv` is the Debian package `pv`;
`pkg:pypi/pytest` is the PyPI package `pytest`. A version after `@` is
optional. The dependency snapshot carries package URLs.

## Phase-4 precedent

Report shorthand for citing an earlier campaign phase that already
settled a question, as the established way to do it now. The phrase is
campaign-relative (several campaigns had their own Phase 4), but the
one usually meant is the concurrency campaign's Phase 4, shared-state
file locking: every shared JSON/state file got one advisory `flock`
lock file, with Python's `fcntl.flock` and the bash `zfsconfig`
helper interoperating on the same locks ("Resolved by Phase 4" in
`concurrency-collisions.md`). Following the Phase-4 precedent for a
new shared file means giving it its own lock file on that pattern
rather than inventing a new scheme.

## physical sector size

The size a disk actually writes in one operation — 4096 bytes on
modern HDDs even when they report 512-byte logical sectors to the
operating system (`lsblk`'s Log-sec vs Phy-sec columns). The Disks tab
shows it in the inventory's Phy-sec column and, for pool members, in
the Pool Topology's Blocksize column. A pool whose ashift-based
blocksize falls below a member's physical sector size pays a
read-modify-write for every large block, which the Alignment view
flags.

## pickling

Python's `pickle` serialization, which `multiprocessing` uses to hand
worker closures and bound methods from the test process to its child
processes. The word appears in reports almost always in the failure
"cannot pickle": a worker target defined as a nested closure or a
bound method serializes fine under the classic **fork** start method
(children inherit memory; nothing is pickled at all) but not under
**spawn**/**forkserver** (children are fresh interpreters, so the
target must pickle). Python 3.14 made forkserver the default, which is
why several suites now pin the fork start context explicitly — the
pickling constraint is about the process model, not the test logic.

## Pool map

The `POOL_TARGET` table in `node.conf`: which pools of a two-node install
live on the storage node, and under which iSCSI target each appears.
More than the iSCSI side reads it: the [dataset lock](#dataset-lock)
manager uses the same table to decide that a dataset of a mapped pool is
locked on the [lock authority](#lock-authority), the storage node. The
installer writes the table as a `declare -A` block; a legacy
one-line-per-pool form is still read. Until 0.145.3 the lock manager
could not read the block form, so no lock taken on a compute node was
ever forwarded.

## pre-migrate copy

The original dataset after a dataset migration's copy is swapped in. It is
discarded by default, which frees its space; its snapshots go with it.
When kept, it is renamed `<dataset>-replaced` beside the rewritten dataset
(in place) or kept as a replica on the holding pool, snapshots included.
The rewritten dataset itself carries no snapshots, so keeping the
pre-migrate copy is the only way a dataset migration preserves snapshot
history.

## print-once marker

A tiny file that lets a script log a message only once per run. The
retention safety check (`zfscheckagainst`) writes one in the
[run dir](#run-dir)'s `checkagainst` folder for each message it would
otherwise repeat for every snapshot. The file is keyed by the calling
process's PID and start time, and the callers remove it when they
exit. The keyed message then appears once at its normal level and again
only when verbose logging is on. A marker that survives its run — after
a crash, or when a caller forgets the cleanup — cannot silence that
message for a later process: a reused PID never carries the earlier
process's start time.

## probe

A small scripted live check of one ZFS behavior, run inside a test guest
and judged against a version-keyed expectation — pass/fail, never
best-effort. The j21-zfs-probes journey runs seven of them (the "probe
matrix") across the three baseline templates to measure the OpenZFS
behaviors the backup engine's design rests on; `probes.tsv` in the run
report is the recorded outcome. Unrelated to the GUI's guest-filesystem
probe (the Alignment view's validator, journey j06).

## Process group

A set of processes the kernel treats as one for signalling: a signal sent
to the group reaches every member. Each GUI step shell starts in a session
of its own, so the shell and every process it starts — a `zfs send`, pacer,
`zfs receive` pipeline included — share one group. That is what lets Cancel
stop a whole transfer with one signal; before steps had their own group, a
cancel reached the shell alone and the pipeline ran on with no owner. The
headless profile runner's step works the same way.

## Product

ZFSutilities itself — the scripts, libraries, and GUI that make up a
release — as opposed to the operating system underneath, the ZFS pools
being managed, or the documentation. "The product is installed on the
guest" names the ZFSutilities release; "product version" is the release
number in the VERSION file.

## property manifest

A small file recording one dataset's locally-set ZFS properties, captured
next to the backup after the transfer verifies (`lib/property-manifest-lib.sh`).
Backups send property-less `-cw` streams, so compression, recordsize,
`keylocation`, user properties and friends would otherwise never reach the
backup; the manifest is the sidecar that carries them for replay at
restore. One file per dataset per generation, named
`<dataset with / → %2F>@<snapname>`, stored on a dedicated filesystem
(`<destfs>/<source pool>/zfsutilities-manifests`) that is snapshotted
under the same generation snapname as the data — so ordinary retention
prunes it in lockstep. When a Backup step sends part of a pool to another
pool, the store sits beside the mapped dataset, outside the reverse row, so
it gets its own derived `zfscheckagainst` row; without that row a scheduled
or GUI prune would keep the store's snapshots forever. The
store also travels: offsite onward legs carry it to the offsite pool
as an ordinary dataset (capture stays off — copies hold no local
properties), and replay finds it by probing the deeper
offsite-hop shape before the direct backup root. Excludes what the raw
stream already carries (the encryption family, `volblocksize`);
`keylocation` is deliberately kept.

**Replay** is the restore-time half: after the transfer, `zfsreplayprops`
(shared by `zfsrestore`, the GUI restore payload, and `zfsrestoresendstream`'s
`.props` siblings) verifies the manifest (header, dataset, sha256) and
re-applies each property with `zfs set` — a `file://` keylocation
additionally gets a best-effort non-interactive `zfs load-key`. Everything
about replay is WARN-only: a missing, stale, or corrupt manifest never
fails a restore; the dataset simply keeps its inherited defaults.

## PTY (pseudo-terminal)

A software stand-in for a terminal. It is a pair of connected endpoints:
the program on one side sees an ordinary terminal, and a program on the
other side plays the keyboard and screen. The GUI's job runner gives each
step a PTY as its input, so a step can ask a question and read the typed
answer as it would in a terminal window. Scripts test for a terminal with
`[[ -t 0 ]]`, which is true on a PTY and false on a pipe. Code behind that
test therefore runs in GUI and terminal sessions but not under the test
suites, whose input is a pipe. `tests/pty_run.py` gives a test child a PTY
so such code can be exercised.

## publication pass

The steps that publish a release on GitHub and then tidy the repository.
After the push, the tag and the release, the pass cleans up the session
notes and prunes published entries from the records under
`tests/integrated/`. The pass also refreshes the base VMs that the
integrated tests use, lists the unresolved work, and verifies CI. For
the session notes, the pass folds every lane's working file into
`SESSION_NOTES.md` and then prunes that file.

## pv

A standard terminal tool (`pv`, "pipe viewer") that shows transfer
progress — bar, percent, elapsed time, ETA, rate, bytes — for whatever
flows through it. This repository uses it as a display-only pipeline
stage: `zfs-send-receive` (via `lib/transfer-lib.sh`) and the archive
engine (`lib/archive-engine.sh`) put `pv` between the data source and the
writer so a long transfer shows a live, single updating line. Two house
laws govern it. Display only: `pv` never rate-limits here — pacing is
`lib/pace_stream.py`'s job (`pv -L` bursts after stalls and was removed).
Terminal only: `pv` writes to stderr, never through `log_msg`, so
progress never grows the session log; a run without a terminal shows no
progress line at all.

## quiesce

To bring a pool to a full stop: no VMs running on its zvols, no shares
served, no jobs writing. Migrate Pool needs the source pool quiesced
from its cutover snapshot onward, because anything written after that
snapshot is lost when the pool is exported. The wizard verifies this
itself — it reads each dataset's `written@<cutover snapshot>` value and
refuses to continue while any dataset reports bytes written since the
snapshot — so quiescence is a checked fact, not an assumption.

## receive as encrypted

Receiving an UNencrypted backup stream into a dataset created encrypted by
the receive itself — `zfs receive -o encryption=on -o keyformat=raw -o
keylocation=file://…` on the initial receive only (the Restore tab's
*Receive as encrypted* option). The restored dataset becomes its own
encryption root wearing the given raw key; already-encrypted sources are
skipped automatically because raw streams refuse encryption-family `-o`
overrides. Works on every OpenZFS release in the fleet, so no capability
entry is needed. See "Receiving a Restore as Encrypted" in the user guide.

## receive family

The capability-table entries that describe `zfs receive` behavior
(`recv_o_volblocksize` is the first). They are gated on the SMALLER of
the userland and kernel-module versions, because `zfs receive` runs in
userland while the effect lands in the kernel module — a split stack
(one half old, one half new) must clear the bar on both sides. See
`RECEIVE_FAMILY` in `python/zfs_capabilities.py`.

## reciprocal hold

The matching `offsite-<local_pool>` [hold tag](#hold-tag) placed on the
other pool's copy of an offsite snapshot. Each side wears a tag naming
the peer pool so `zfscheckagainst` can verify an incremental chain while
the peer is offline. Deleting a snapshot with an `offsite-*` hold
releases the reciprocal hold on any online peer once destruction
succeeds; if the peer is offline and `zfscheckagainst` was bypassed,
deletion is refused by default so the offline pool is not left with a
stale hold. `zfsauditholds` (and the Offsite tab's **Audit Holds**
button) reconciles missing or stale holds across online pools.

## RECORD file

The list pip writes into a package's `.dist-info` directory, naming every
file it installed. pip needs it to uninstall or upgrade a package.
Debian's packaged Python modules ship without one, so pip cannot replace
them: when a requirement demands a newer version than the distro copy,
pip reports "RECORD file not found — installed by debian" and aborts the
whole install. `share/dev/install-test-deps.sh` therefore never asks pip
to uninstall a distro package: it first reads pip's dry-run report of what
the manifest would install, lays in pip's own copy of exactly those that
sit on disk as distro copies, and then installs the manifest. A distro
copy that already satisfies the manifest stays in use.

## recurrence fence

The installer guard that keeps a site's iSCSI target namespace from
forking on a reinstall: when `install-two-node` runs on a host that
already has live LIO targets, the IQN-prefix prompt defaults to the
prefix those targets already use (read live from `targetcli /iscsi
ls`), not to a fresh date-derived one. Without it a recovery install
could default to a new prefix and silently strand the old targets —
LUN tooling would look under the new prefix while Proxmox keeps
logging into the old ones. Born from the 2026-10 production incident;
first exercised on the reinstall path by the j24 journey (uninstall,
then reinstall over the untouched live targets).

## registered

Present in the saved JSON config's `pools` key — the Pool Registry on
the Pools page. Registration is what includes a pool in backups and
retention, and it is the on-ramp for every other GUI page: an
unregistered pool appears only in the Pool Registry table (red row),
no matter its import state. Unsaved Pools-page edits are not yet
registration; the Save button commits them. See **managed pool** and
**online**.

## relabel mode

The itf upgrade-staging mode (`itf_journey_stage_upgrade_env
--relabel`) for a lab installed from the tree under test: the served
"latest release" is that same tree re-labeled one patch newer, so an
interrupted deploy targets a `versions/<v>` directory that exists on
no host and the partial-dir checks stay deterministic. Dev-tarball
source only — real GitHub cannot be re-labeled. j25 runs on it; j23's
pass 2 uses the same re-label stage.

## repair plan

The numbered proposal that turns a [finding](#finding) into a change in
the development repository: `tests/integrated/repair-plans/NNN-slug.md`.
Numbers run in sequence and are never reused. The agent drafts the plan
after filing the finding. The plan records the finding, the root cause
reproduced on the development tree, the proposed change, the blast
radius (what else the change can affect), and the verification — which
journeys rerun and what they must show. Nothing is executed until the
owner approves the plan. The change then lands in the repository, ships
to the test guest as a dev tarball (a tarball of the development tree),
and a green rerun closes the plan and the finding. A product bug is
never fixed inside a test guest.

## requirements register

`tests/integrated/REQUIREMENTS.md`: the list of UX (usability) gaps
and design directions that journeys proved live but that are not
defects to fix now. Each entry has an R-number (R-10, for example), a
date, its source, and a status. A source is a journey outcome, a
[finding](#finding) judged "not a defect to fix now", or direct owner
direction — never speculation. An entry moves from `open` to
`promoted` (a [repair plan](#repair-plan), approved by the owner) to
`addressed`, or it is `declined` with a date and reason. The register
is the durable input for future coding; promoting an entry to a plan is
the owner's call.

## resource envelope

The memory-and-descriptors trajectory a function-survey run records for
its GUI leg: the probe hosts the GUI in its own process, so it samples
its resident-memory size (VmRSS) and open file-descriptor count at
start, every 25 operations, and at end, and the wrap-up reports the
first-to-last trajectory in one informational step. Report-only by
design — growth never changes a verdict; a suspected leak becomes a
FINDINGS.md row verified separately. Related: ensure-precondition.

## response profile

The per-item answer style a function-survey run applies to every prompt
it meets: **accept** (yes/OK — the mutation really happens, then is
asserted), **decline** (explicit no), **cancel** (dismiss the dialog or
cancel the runner), or **invalid** (garbage input that must be refused
without effect). Profiles are drawn from the seeded random stream and
stored in the sample archive, so a replay reproduces the same scenario
choices. The wrap-up reports the distribution as evidence that runs
exercise varied scenarios instead of one constant safe default.

## resume token

The handle OpenZFS leaves on a dataset after an interrupted
`zfs receive` — a token that lets the receive continue where it stopped
instead of restarting from scratch. While one is outstanding the
dataset cannot be destroyed ("dataset is busy"); `zfs receive -A`
discards the token together with the partial data. The busy resolver
offers exactly that, as a destructive choice with a safe default.
The token is also present the whole time a receive is still running,
so the property alone cannot tell a running receive from an interrupted
one. ZFS tells them apart itself: a second receive on that dataset is
refused with `cannot receive resume stream`, and the discard is refused
too while the receive runs.

## RID-suffixed datasets

The function survey names its scratch state after the run. Every run
dir carries a timestamp, and its time-of-day digits become the run id
(RID) — run-20261111-203336-… gives RID 203336. The playground
datasets, snapshots, and clone VM wear that id as a suffix
(`zfstest1/survey-203336`, `@survey-203336`), so one run's scratch is
distinguishable from every other run's and teardown can find exactly
its own. Report lines like "survey playground staged (rid 203336)"
refer to this naming.

## run dir

The product's runtime-state directory, `/run/zfsutilities` by default
(override with `ZFSUTILITIES_RUN_DIR`). It lives on tmpfs, so its
contents vanish at reboot: snapshot-name markers, the scrub state
file, the GUI's pid file, and sever-vm-clone's transfer scratch all
belong there precisely because a crash-leaked leftover disappears at
the next boot instead of littering disk. Tools re-create the directory
on demand; it is not configuration and never survives a reboot.

## run lock

A machine-wide fence that lets only one run of a kind use the dev host
at a time. The first run takes the lock, and a later run waits for it;
its waiting lines name the holder. The lock ends when the holding
process ends, so a crash or reboot never leaves it stuck. Two run locks
exist because they guard different resources. The itf run lock
serializes journeys and template builds, which share the lab's ports,
guests and RAM. The full-suite run lock serializes full
`tests/run-tests` runs, which take the whole dev host's cores and
memory; a run that names suites takes no lock.

## run tag

A marker that `lib/node-lib.sh` puts in the environment of each payload
a script ships to the other node (`ZFSU_RUN_ID=<random id>`). When the
sending script is interrupted, or its ssh client is killed, a second
connection stops every process on the node that carries the tag. A raw
`ssh … bash -s` here-document carries no tag, so nothing stops its
payload; `node_ssh_bash_s` ships the same here-document with one.

## salvage

The upgrade's safety copy of local content: before replacing a
version directory, upgrade-zfsutilities archives every modified,
added, or removed file it is about to overwrite into
`salvaged-changes/<version>/<timestamp>/` (with a combined diff) on
each deployment target, so the operator can re-apply anything still
wanted. Salvage always precedes the deploy — an interrupted first
run leaves the archive behind (j10, j23, j25).

## sample archive

The JSON file a function-survey run writes (under
`tests/integrated/survey/archives/` and the run dir): the seed, the
fraction, the software target, a digest of the universe it was drawn
from, and the ordered item list with each item's response profile.
Replaying an archive (`ITF_SURVEY_ARCHIVE=<file>`) reproduces the exact
run; a universe that has since changed is reported as drift, never
silently dropped. This is also the repair-verification artifact: the
same list re-run against a fixed tree proves the fix.

## sampling universe

The complete list of end-user-visible functions a function survey draws
from: every documented CLI command (minus the two recorded exclusion
tables) plus the GUI surface of the tree under test — action buttons,
central-content widget interactions, and multi-widget composites. The
GUI half is enumerated at run time from the product code, so it can
never drift from what the user actually sees; the CLI half is a
manifest whose sync with the docs is enforced by a test.

## schedule profile

A saved, schedulable copy of one task page's settings (Backup, Offsite,
Restore, Retention, or Scrub): a JSON file in the state dir's `profiles/`
folder holding the task's variables plus the cron fields that decide when
it runs. Active profiles are written into `/etc/cron.d/zfsutilities` by
the GUI; inactive ones only render as rows on the Schedule page. The
function survey seeds inactive ones so the page has real rows without
anything firing.

## settings backup

A dated copy of every settings file (the main config, the profiles, and
the administrator files in `/etc/zfsutilities`), written by
`backup-settings` into the [state dataset](#state-dataset) of every online
pool (under `settings-backups/`) so an OS-disk loss cannot lose them. A
pool whose dataset is not mounted still gets its copy, through a
[temporary mount](#temporary-mount). The copy carries each file's content
and ordinary permissions (timestamps travel when the pool accepts them;
ownership, POSIX ACLs, and extended attributes are not carried). Copies
are kept for a configurable number of days (35 by default) and pruned
automatically. The name covers the whole mechanism: the nightly cron run,
the GUI's **Settings → Backup Settings...** menu item, and the restore
that stages the current settings aside before overwriting them.

## shadowed mount

A dataset the kernel lists as mounted whose mountpoint path cannot be
reached, because a later mount over an ancestor (typically a pool root
mounted after its children) covers the path. Data written through the
path lands in the covering filesystem instead, and `zfs unmount` fails
with a misleading error: `no such pool or dataset` when nothing is left
at the path, or `unmount failed` when an empty leftover directory of the
same name sits inside the cover. The GUI therefore tests the path (is it
a real mountpoint?) rather than the error text. The covering layer is
called the *cover*; the GUI repairs the order by unmounting the affected
set (detaching covers with an exact-layer `umount` so unrelated mounted
children are not cascaded) and remounting parents-first. Contrast an
*orphaned* mount, where an ancestor is unmounted and the path is simply
missing. An [unmounted parent](#unmounted-parent) is the state that
precedes a shadowed mount: the children are mounted, the dataset above
them is not, and mounting it is what covers them.

## shape

Report shorthand for the exact pattern or structure of a thing. An output
line's shape is its columns and format. A failure's shape is which
symptoms appear in which combination — "the 3/33 incident shape" means 33
backstores defined, only 3 LUNs mapped, and every count gate green. A
config's or a systemd unit's shape is its fields and their structure.
Claims about a shape are usually pinned by a fixture or a regex, so the
pattern cannot drift silently.

## snapshot device

The block device of a ZFS volume's snapshot (`/dev/zvol/<volume>@<snapshot>`).
It exists only while the volume's `snapdev` property is `visible`, and the
kernel makes it read-only. The Datasets page sets that property for as long as
one of the volume's snapshots is attached to a [loop device](#loop-device) and
restores the volume's own setting afterwards. A snapshot device gives a
point-in-time copy of the volume, safe to browse while the volume is in use.

## spike

A small throwaway script that answers one technical question before a
design is chosen, such as "does this chart library embed in the GUI, and
what does a redraw cost?" A spike is neither product code nor a test.
Once the docs record the decision and the tests cover the behaviour, the
spike is retired. The developer guide's GUI Charting page records the
spikes behind the GUI charts; their scripts were removed on 2026-12-09.

## SSH connection reuse (ControlMaster)

OpenSSH's connection multiplexing: the first `ssh` to a host starts a
background "master" connection, and later `ssh` commands to the same
user@host reuse it through a control socket instead of logging in again.
Configured with `-o ControlMaster=auto -o ControlPath=… -o
ControlPersist=<seconds>`; the master closes itself after the persist
window of inactivity, and a dead socket is replaced automatically. In this
project `path_utils.ssh_command()` builds every Python-side remote command
this way (600 s persist), matching the Bash side's `deploy-version` and
`upgrade-zfsutilities`. Why it matters here: each fresh root login writes
roughly two dozen journal lines plus a systemd user-session cycle on the
target node — the Dashboard's automatic refresh once logged in three times
per tick, which flooded the compute node's journal (~14,000 lines/hour at
the 30 s default). With reuse plus the batched probe
(`dashboard_page._probe_remote_host`), a refresh rides one existing
connection and the poll becomes invisible in the remote journal.

## staging copy

The copy a dataset migration builds on a holding pool. It already holds
the data in the profile's block size. After the original is removed from
the source pool, the staging copy is sent back by `zfs send | zfs receive`
and becomes the rewritten dataset; the staging copy itself is removed.

## started but never finished

The line a bash suite's summary prints when a test began but reached none
of `test_pass`, `test_fail` or `test_skip`: its function was abandoned on
the way, by an expansion error, a stray `return`, or an exit path in a
helper. The summary names the test and fails the suite, so the test cannot
drop out of a passing [full gate](#full-gate) unnoticed.

## state dataset

The dataset `<pool>/zfsutilities` on each pool. It holds the product's own
pool-resident files: the iSCSI state map (`iscsi-state.json`), a copy of
`node.conf`, and the [settings backups](#settings-backup). The scripts
`export-iscsi-state` and `backup-settings` create it on first use. A script
that reads or writes it takes the dataset's [dataset lock](#dataset-lock)
first. A state dataset that is not mounted gets a
[temporary mount](#temporary-mount) for the run.

## state dir

The product's persistent runtime-state directory (`/var/lib/zfsutilities`
by default; `ZFSUTILITIES_STATE_DIR` overrides it everywhere the product
reads or writes state). It holds things that must survive a reboot but
are not user configuration — schedule profiles, snapshot bookkeeping,
scrub state. The function survey pins it to a survey-owned directory so
probed state never touches an operator's.

## sticky binding

The way Python's module cache interacts with the GUI test mocks: the
first `mock_gtk()` context that imports a GUI module fixes ("sticks")
which Gtk that module uses for the rest of the process. The binding can
also stick to the *real* GTK when another suite in the same pytest-xdist
worker imported the module outside any mock — the root cause of
full-suite-only test flakes. The antidotes are `mock_gtk(fresh=True)`
(evict the whole GUI module set for the context) and
`test_support.import_gui_fresh("name")` (evict for one import, restore
the rest) — see the developer guide's testing page.

## strict mode

Bash's `set -euo pipefail` trio at the top of a script: exit on any
command failure, treat unset variables as errors, and fail a pipeline
when any segment fails. Orchestrator scripts in this project set it;
sourced libraries never do (the line would leak into every sourcing
shell), so library code is written to *tolerate* strict callers —
defaulting optional reads with `${var:-}` and the like. The one
deliberate exception: user-customizable template scripts such as
`zfsdailybackup` carry no set line, because sites edit them and those
edits must not be subjected to bash strictness.

## suite

One named group of tests. Bash suites are `tests/test-*`; Python suites
are `tests/python/test_*.py`; the special gates (docs integrity, the soak
leg, the integrated journeys) are suites too. The "affected suites" of a
change are the ones covering the files it touched. House rule (root
AGENTS.md): during iteration run only the affected suites; run the full
suite once, at the end — the full gate is `tests/run-tests`.

## TCG

Tiny Code Generator: QEMU's software CPU emulator — the fallback that
runs a virtual machine entirely in code when hardware virtualization
(KVM) is unavailable. The integration-test lab nests Proxmox inside its
guests with no /dev/kvm passthrough, so every lab VM boots under TCG
("a TCG boot", `kvm=0`): much slower than KVM but faithful, which is
why lab boot proofs are timed generously and judged by behavior, not
speed.

## temporary mount

A mount a script makes for the length of one run and removes at the end. A
[state dataset](#state-dataset) that is not mounted when a run starts is
mounted this way, used, and unmounted again, so a pool that is kept
unmounted still receives its state map and settings backups. A dataset
that is already mounted is used as it is and is never unmounted by the
run. The script first checks that the mountpoint path really leads to the
mounted dataset: a leftover directory or a [shadowed mount](#shadowed-mount)
would take the write instead.

## test lock directory

The temporary directory the Python test batch binds its advisory and
dataset locks to, so no test touches the host's real lock directory or a
lock held by a live instance. Each pytest-xdist worker gets one of its
own: workers sharing a directory contend on the fixture names of tests
that take a real lock.

## TPG

Target Portal Group: the container inside an iSCSI target (LIO/
targetcli) that holds the LUN mappings and the ACL initiator grants.
In practice every target in this setup has exactly one (TPG 1), so
"the TPG's mappings" means the target's complete LUN map — the thing
the safe-iscsi-save gate compares against the expected-backstores
manifest, and the thing the 2026-10-27 incident silently lost (33
backstores defined, only 3 mapped, because the gates counted
backstores instead of TPG mappings).

## Tree

A checked-out copy of the repository — the folder of files you can read
and edit (what git calls the working tree). "The dev tree" is the
checkout on the development host; "the deployed tree" is the installed
copy under `/usr/local/lib/zfsutilities`. The itf journeys install the
product from a tarball of the dev tree. See also
[worktree](#worktree) for the several-checkouts-of-one-repository case.

## trust-on-first-upgrade

How upgrade-zfsutilities handles an active version that has neither a
`MANIFEST.sha256` nor an obtainable release tarball (every deployment
older than 0.125.0, and versions never tagged on GitHub): it captures
a baseline manifest from the current tree, so every future upgrade
scans against it — modifications older than that moment are
indistinguishable from pristine content, and the report says so
(F-025; j19 proves the capture, j23 proves it over ssh on the remote
host).

## TTL

Time-to-live: how many seconds a cached result stays valid. The GUI wraps
expensive scans in TTL caches — Dashboard's disk-wear, iSCSI LUN, fence,
and pool-identity checks at 300 s; the disk inventory; guest filesystem
probes at 600 s — so the periodic auto-refresh does not rescan everything
each tick, and ssh-based checks stay within their churn budgets. Failures
are never cached, and repair paths reset or bypass the cache so the UI
shows fresh state. "The TTL flake" is the CI-only failure class where a
leaked real refresh thread outlived a test and wrote a stale entry into
a cache the next test read.

## ubiquity

The graphical installer inside Linux Mint's live media (a Mint-kept fork
of Ubuntu's old desktop installer). It answers to debconf preseed keys
(`passwd/*`, `partman-auto/*`, `ubiquity/*`) and, when booted with the
`automatic-ubiquity` kernel parameter, installs unattended — the itf
mint template profile's install path. Its post-install hook
(`ubiquity/success_command`) is where the profile lands the ssh key,
packages, hostname, serial grub, and the finishing poweroff.

## unattended run

A run with no one at the console to answer it. A scheduled (cron) run is
unattended from the start. An interactive run becomes unattended when one
of its questions runs out of time (`ZFSUTILITIES_INPUT_HOLD_TIMEOUT`, set
by the launcher; ten minutes for a Run Now run): the question is released
with a WARN, the job takes its non-interactive answer, and every later
question of that run is answered the same way without being asked — the
switch is sticky for the run. The run records this in a small marker file
(`<profile>.unattended`, beside the profile lock) that the prompt helpers
check. Distinct from a closed answer channel, which nobody can answer ever
again: that ends the job (exit 9) instead of carrying on.

## unmounted parent

A dataset that is not mounted while datasets beneath its mountpoint are
mounted. ZFS mounted the children without their parent, so each child
sits on a directory of the filesystem above it. A pool root with
`canmount=noauto` is the usual cause: boot mounts the children and skips
the root. Nothing is out of reach in this state. The danger is one step
away: mounting the dataset covers every child beneath it, which is the
[shadowed mount](#shadowed-mount) fault. The GUI treats it as a
mount-order problem. The Dashboard lists it and enables Repair Mount
Order, which unmounts the children, mounts the dataset, and remounts the
children on top. A dataset that should stay unmounted carries
`canmount=off` instead. ZFS can never mount such a dataset, so it covers
nothing, and the GUI does not report it.

## Wayland

The display-server protocol modern Linux desktops use to put windows
on screen — the successor to X11, with XWayland as the compatibility
layer that lets X11-only programs keep working inside a Wayland
session. The GUI is a GTK3 application, so it can draw under either
protocol, and the prerequisites advertise "X11 or Wayland". The gap is
the plumbing around the GUI: finding the logged-in desktop user for
run-completion notifications works by asking who owns the X11 display
socket, and there is no Wayland equivalent of X11's ask-every-window
query. Wayland-session support is a parked thread in SESSION_NOTES.md.

## window manager

The desktop program that places windows on screen, draws their title bars
and decides which one is on top and which workspace it belongs to
(Cinnamon's is called Muffin). A window the GUI creates for itself is at
the window manager's mercy — which is why the modal sheet is a layer
inside the window instead. Test displays made with Xvfb have no window
manager at all, so they cannot show stacking, workspace or focus
problems; that needs a real desktop session (the j28-gui-modal-sheet
ITF journey). See modal sheet.

## worktree

A second working directory checked out from the same repository: git
keeps branches and history in one shared store while each worktree
folder holds its own checkout, so several trees of the same project
can be open and edited at the same time. The developer guide uses
the word for the parallel repo lanes (pub, pub2, pub3), and that is
why the itf run lock is machine-wide rather than per-tree: a journey
started from ANY worktree on the dev host must serialize against
the others, because the lab — its ports, guests, and RAM — belongs
to the host, not to whichever tree launched the run. The full-suite
[run lock](#run-lock) is machine-wide for the same reason. Nothing in the
product itself uses worktrees; when another tool's changelog or UI
offers a worktree checkbox, it means "run this session or task in
its own checkout, so its edits and builds cannot collide with the
main working directory."

## world

The complete fake ZFS state a bash suite defines for the `zfs()` mock in
`tests/test-lib.sh` — every dataset row, existence flag, property, and
snapshot the mock will answer with. Reports say "mock world" for the
whole set and "world rewrite" for the fix shape where a suite's fake
tree is completed instead of working around a gap: the 2026-11-03
mock-fidelity fix made rooted `zfs list <root>` listings stay inside the
requested root, which exposed suites whose worlds modeled only part of
the tree (a destination that existed in the existence model but had no
listing rows). Related: mock (the stand-in itself) and the standing
mock-fidelity rule.

## world variant

The j22 function survey's name for the guest state a run surveys:
which variant is staged plus the seed that makes it reproducible.
`thin` (the default) is the scratch playground and pinned config;
`lived-in` adds an aged, product-named snapshot ladder built by the
clock walk, then populated config rows — per-pool retention policies,
backup and offsite steps, and inactive schedule profiles — so the GUI
pages have real rows; `busy` stages the same world as `lived-in` and
then runs one bounded real operation in the background while the
items land (a paced `zfsdailybackup` send, or a scrub as the
fallback), so items meet real locks — a clean lock refusal counts as
a pass for the rows that can contend. The survey archive records the variant,
seed, staging
anchor, and digest, so a replay rebuilds the same world — the anchor
matters because snapshot buckets follow the calendar (Sundays are
weekly days, month 1sts are monthly), so a plan is only deterministic
against the date it was planned for. An explicit `ITF_SURVEY_WORLD`
that conflicts with the archived variant is refused. Not the mock
`world` above: that is the fake ZFS state a unit-test mock answers
with, inside the bash suites — a world variant is real state built in
the ITF lab guest. Related: function survey, clock walk, and sample
archive.

## xdg-desktop-portal

A desktop service (one per login session) that applications ask to open
native file choosers and other system dialogs on their behalf. GTK
switches to it automatically on desktop distributions — with
`GTK_USE_PORTAL=0` an application keeps GTK's built-in in-process
dialog instead. The itf GUI survey probe sets that variable because a
portal cannot start inside a private Xvfb display: its D-Bus activation
stacks timeouts until the survey's op watchdog kills the operation.
