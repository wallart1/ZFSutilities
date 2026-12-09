# ITF Coverage Map

Journey coverage of the ZFSutilities surface, by node mode. Agent-maintained:
rows are added when a journey exists to fill them, and gap rows are
candidates only — a gap is built when the user names it . The journeys themselves 
are described in [Integrated Testing](integrated-testing.md) and `tests/integrated/journeys/README.md`.

| Surface | Single-node | Two-node |
|---------|-------------|----------|
| Fresh install, prerequisite remediation, test pools | j01 | j05 (storage role; installer drives both) |
| Installer failure paths (declined remediation, dead apt) | j08, j09 | — |
| Uninstall / reinstall / install over leftovers | j02, j03 | j24 (live LUNs byte-survive the `--all-nodes` purge; recurrence-fence reinstall; both SW sources once releases carry the F-049 menu fix) |
| Post-install baseline (wiring, pools, ZFSutilities surface) | j04 | j05 verify stages |
| Release upgrade (scan/salvage/deploy/activate) | j10, j12 (interrupted: SIGTERM early, SIGKILL mid-deploy), j19 (trust-on-first-upgrade baseline capture) | j23 (remote scan/salvage/baseline over per-host SSH masters, deploy.conf group targets, per-host switch-version output; dev-tarball only), j25 (interrupted on the encrypted lab with keys pending: SIGTERM at the scan marker, SIGKILL mid-local-deploy, SIGKILL aimed at the remote sync; recovery leaves the iSCSI records byte-identical and so does activation — the fence tick the timer restart fires is waited out first, its documented saveconfig re-save tolerated in the absent-link shape; key ceremony on the upgraded tree; dev-tarball only) |
| GUI payload e2e matrix (offsite chain, backup/prune/rsync orchestrators, restore payloads incl. receive-as-encrypted), then the real-pool integration suite `test-zfs-send-receive-pools` | j11 (+dev-container/dev-host contexts) | — |
| Backup property fidelity (manifest capture, offsite travel, replay, retention lockstep, sendstream `.props` consumption, standalone replay, receive-as-encrypted restore + FATAL guard) | j20 (incl. the offsite-onward + restore payload pairs) | — |
| ZFS-semantics probe matrix (receive `-o volblocksize`, stream fidelity plain/`-c`/`-cw`, keylocation prompt vs `file://`, receive-as-encrypted, raw `-o` refusal, encryptionroot-self) | j21 (`--template storage/compute/ubuntu`, per-template version-keyed expectations; `probes.tsv` = the measured truths behind `zfs_capabilities`' receive-family entries) | — |
| First LUN round trip (new-vm-disk → iSCSI → VM config → save) | — | j05 (composed by every j06+ lab journey) |
| Guest-probe validator (pools/datasets/PVE fetch, honest degradation) | — | j06 |
| Archive / unarchive + target rebuild (IQN drift) | — | j07 |
| Bare-metal storage-restore regression (detector + map-driven rebuild at recorded LUNs) | — | j13 |
| Compute fence wiring + unit-driven unattended recover | — | j14 |
| Boot & keys: journal oracle, blind recovery, compute fallout, wrong input | — | j15 (S1, S1c, S1b, S2, S3, S4, S5a/S5b, M1, M4) |
| LIO total loss & identity: live loss, 3-of-33 shape, total-wipe pair, corrupt saveconfig, pool identity | — | j16 (S6–S9, S18) |
| Interrupted & contradictory operations: SIGINT half states, collisions, concurrent mutators (fenced), mistyped input | — | j17 (S10–S14, S12 fence, M2, M3, M5) |
| Compute & power events: compute reboot, both-node cycle with unreachable storage, orphan LUN teardown | — | j18 (S15–S17) |

## Campaign plans

Scenario IDs (S/M) in the table above are specified in a **campaign
plan** and tested by the journeys.

- A **campaign** is a roadmap phase (`tests/integrated/README.md`) that
  groups related journeys under one goal. The model is phase 3.9, the
  recovery-scenario campaign: gates G0–G5 delivered the shared lab, the
  j15–j18 scenario journeys, and the wrap.
- A **campaign plan** is the user-approved plan that scopes the campaign
  before any of it is built. It enumerates the scenario catalog with
  stable IDs — `S` for full scenarios, `M` for the small wrong-input
  cases (mistyped identifiers, garbage at prompts, wrong passphrases) —
  assigns the scenarios to journeys, orders the gates, and names the
  wrap criteria: findings triaged to terminal states, the requirements
  register seeded, the coverage map updated, fresh runs green.
- **How it comes into being.** The standard planning workflow produces
  it: the agent investigates and proposes the plan; the user approves or
  revises it. A campaign starts only when the user names the need — the
  same law as the gap rows above.
- **Where it lives on.** The plan itself is not a repository file. Its
  durable residue is the roadmap row, the journeys, the S/M IDs in
  `journeys/README.md` rows and `REQUIREMENTS.md` source cells, and this
  coverage map.

## Gap rows (future candidates — built only when a real need names them)

None open. 

## Parked (standing policy)

- **GUI automation** and the remaining **OS matrix** (template profiles
  beyond storage/compute/ubuntu/mint) — parked by standing decision;
  reopened only by an explicit user trigger (the ubuntu profile is the
  one named exception before mint: the j21 probe matrix needed a
  2.2-era OpenZFS leg; the mint profile — the Cinnamon desktop baseline
  delivered 2026-11-14 — is the second, reopened the same way for the
  desktop/GUI leg; no mint-consuming journey exists yet). The
  GUI on the two-node compute host has no journey coverage; requirement
  R-10 in `tests/integrated/REQUIREMENTS.md` records it.
- The 17 test-exempt legacy `bin/` commands are permanently excluded
  from journey scope.

## Companion registers

ZFSutilities defects found by journeys live in `tests/integrated/FINDINGS.md`
(each row ends in exactly one terminal state); UX gaps and design
directions live in `tests/integrated/REQUIREMENTS.md`. Both are linked
from `tests/integrated/README.md`.
