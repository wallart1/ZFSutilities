# Integrated Testing Findings

Product issues discovered by itf journeys run against real installs
(GitHub release or dev tarball) in the disposable nested guests.  One row
per finding; repair plans live in `repair-plans/NNN-slug.md` and are
executed in the dev repository only after explicit user approval.

Published rows are pruned at each release (recoverable via
`git log`); rows remain here only while their outcome is not yet
shipped.  Pruned at the 0.144.0 release (2026-11-25): F-053 and F-054 —
F-053, the two-node `compute_host` resolution gap (`zfsdailybackup` and
the `rsync-dailybackup` template defined the storage/compute host pair
only in single-node mode, so a stock run degraded to a failed-pull WARN
and a strict-mode site copy died "unbound variable"), and F-054, the
prune chain's strict-caller fragility (the shipped rsync template turns
strict mode on when sourced, and the prune leg's unguarded reads
aborted "unbound variable" before deleting anything).  Both were found
by the j22 full-function legs, fixed in-session under the approved
2026-11-24 plan, and verified by the green runs
run-20261124-010402-j22-function-survey and
run-20261124-052832-j22-function-survey (the site pair ran snapshot,
pulls, send, and prune end to end); the 0.144.0 wrap-up closed the
reads the first fix had missed.  Shipped in 0.144.0.  Pruned at the
0.143.0 release (2026-11-23): F-052 — the zfsresume silent-verdict
defect (`zfs send -nP -t` for a valid token exits 0 with the decoded
contents on zfs 2.2.2, but both report branches sat inside the failure
path, and an unrecognized probe failure printed "seems valid").  Fixed
under the approved 2026-11-23 survey plan: decoded contents are the
validity signal, and unexpected failures WARN with wording reused from
zfs-migrate-send; verified by the green replay
run-20261123-202938-j22-function-survey (the real-path item passed with
the live "seems valid" verdict) and shipped in 0.143.0.  Earlier
closures stay recoverable via `git log` (F-051 in 0.142.0; F-047 and
F-050 in 0.141.0; F-048 and F-049 in 0.140.0; F-034 in 0.137.0; F-045
and F-046 in 0.138.0, along with plan 026's F-037 verification — the
user-cued j15/j16 reruns of 2026-11-04).

| ID | Date | Journey | Symptom | Suspected area | Status | Repair plan |
|----|------|---------|---------|----------------|--------|-------------|
| F-055 | 2026-12-05 | j11-payload-e2e | A **resumed** offsite transfer that is interrupted loses its partial receive: about two seconds after a SIGTERM to the `zfs receive -t <token>` process group, ZFS destroys the partial dataset (no resume token left), so the next run starts that dataset from zero. A **first** transfer keeps its token (it advances). Reproduced by hand in the guest on OpenZFS 2.3.9 with the payload's exact flag sets: resume with `-s` keeps the dataset, resume without `-s` destroys it. `results/run-20261205-170637-j11-payload-e2e` (`offsite-gui-cancel-stops-transfer`). | `bin/zfs-send-receive`: the resume branch sets `receiveoptions=""`, dropping the resumable flag ordinary receives carry | verified — the resumed receive always carries `-u -s`, so an interrupted resume keeps its partial dataset and its token; proven again on the 0.145.3 tree by `results/run-20261208-220238-j11-payload-e2e` (`offsite-gui-cancel-stops-resumed-transfer`) | `repair-plans/055-resumed-receive-not-resumable.md` |
| F-056 | 2026-12-05 | none — found in the 0.145.3 release review, by measuring the transport on the ITF base host and reading the code | A dataset lock the compute node **forwards** to the storage node is released the moment it is taken. The agent holds it with `cat >/dev/null`, "until stdin closes", but the lock manager starts it through `ssh -n`, which closes the remote stdin at once: the agent prints `LOCKED`, exits, and its exit trap releases the lock. Present since the two-node forwarding arrived in v0.87.0, and both production nodes run `NODE_MODE="two-node"`. Measured 2026-12-05: through `ssh -n` the remote command's stdin ends within half a second; the same command with an open stdin waits for it. Locks local to a node are not affected. | `bin/zfslockmanager` (`_zfslock_remote_spawn`, `_zfslock_remote_exec`, the release paths) and `bin/zfslockmanager-remote` (`cmd_hold`) | verified — the hold session now reads a pipe whose write end belongs to a feeder that exits with the holder, so a forwarded lock never outlives the process that took it; a release stops the feeder and the ssh process (bounded, escalating); the agent keeps its hold across keepalive writes and releases through its trap when stdin closes or the session can no longer be written to. Proven by `tests/test-zfslockmanager-remote`: the transport tests run the lock manager's own transport against a stand-in for the ssh client, and fail against the released lock manager. Verified between two real guests by `j30-two-node-forwarded-lock` (`results/run-20261206-093229-j30-two-node-forwarded-lock`, 2026-12-06): the journey's negative control takes the lock through the same agent with the released transport's `ssh -n` and reads it free at once, while the repaired transport's lock is read held on the storage guest, still held eight seconds later, refused to a second ask with the holder named, and free after a release that leaves no holder, feeder or session on the compute guest. | fixed in the 0.145.3 working tree; no separate plan file |
| F-057 | 2026-12-06 | j30-two-node-forwarded-lock (first run, `results/run-20261206-001719-j30-two-node-forwarded-lock`) | A dataset lock the compute node should forward never leaves it. The lock manager reads the pool map from `node.conf` one line at a time and understands only a legacy `POOL_TARGET[pool]=target` line, while `install-two-node` and `enroll-iscsi-pool` write the map as a `declare -A POOL_TARGET=( ... )` block: the map stays empty and every lock is taken locally, so no job on one node ever saw a job's lock on the other. Both forms go back at least to the 0.96.0 release, and both production nodes carry the block. The GUI's Python lock wrapper reads the file with bash (`python/node_config.py`) and was never affected. It stayed hidden because F-056 released a forwarded lock the moment it was taken, so forwarding made no difference either way. | `bin/zfslockmanager` (`_zfslock_load_node_config`) | verified — bash now reads the declared map in a child shell, the way `python/node_config.py` and `enroll-iscsi-pool` read the same file, and the line scan keeps serving the legacy per-line form. Proven by the config-reading tests in `tests/test-zfslockmanager`, which fail against the released lock manager for both declared forms, and by `results/run-20261206-093229-j30-two-node-forwarded-lock` (2026-12-06): the lock is taken through the installed product on the compute guest, read held on the storage guest, refused to a second ask, free after a release, and free by itself one second after its holder is killed with no release, with nothing left on either guest. | fixed in the 0.145.3 working tree; no separate plan file |
| F-058 | 2026-12-06 | j27-test-gate-in-guest (gate leg, `results/run-20261206-094558-j27-test-gate-in-guest`) | A backup skips one dataset's property manifest: `WARN: Property manifest for ... not written (write to <store> failed: No such file or directory)`. The manifest store (one small dataset per backup root) is mounted by the first job that needs it and stays mounted for that job, and every job that finds it mounted uses it. But the job that mounted it unmounted the store at its end, or at its exit, with no lock — so a second job that had found the store mounted lost it between its own check and its write, and the same unmount could take the store away from a restore reading it. The gate's parallel workers hit the window on the first offsite scenario (`offsite-chain-step1-full-copy`); two overlapping scheduled jobs on the same pools can hit it in production, and the dataset then restores with an older generation's properties, or none. Measured in the lab guest: a mount costs about 20 ms and an unmount 60–230 ms, so the repair keeps one mount per job. | `lib/property-manifest-lib.sh` (`propmanifest_finish`, the EXIT trap it armed, `propmanifest_switch_mount`, and replay's unprotected read) | verified — every use of the store's mount and every unmount of it now happens under the store's write lock: `propmanifest_finish` takes that lock before it unmounts (the EXIT trap asks for it once and never waits; a refused lock leaves the mount for a later finish), replay reads each store under the store's lock, and a run that touches a second store puts the first away under its own lock before the second is locked. Proven by the lock-order tests in `tests/test-property-manifest-lib` and `tests/test-zfsreplayprops`, which fail against the released library, and by the root gate that found it: `results/run-20261206-110706-j27-test-gate-in-guest` (2026-12-06) is green, with the parallel workers running the same offsite scenario that failed. | fixed in the 0.145.3 working tree; no separate plan file |

Status values: `open` → `planned` (repair plan approved) → `fixed`
(dev change landed) → `verified` (rerun green) → `accepted` (user waives).
Two further terminal states close a row without a code change:
`documented` (product-truth rows → repo docs; UX/future-direction rows →
`REQUIREMENTS.md`, the row links its destination) and `superseded`
(folds into another row). Every finding ends in exactly ONE terminal
state — no row stays open past a campaign wrap (G5 triage rule,
2026-10-31; the user adjudicates the non-obvious calls via phase/repair
plans).

Guidelines:

- A finding is a *product* behavior gap observed through the end-user
  surface (installer, CLI, GUI, docs-as-shipped).  Harness bugs are fixed
  directly in `tests/integrated/` and never appear here.
- Record the failing journey run directory (`results/run-*-<tag>/`) in the
  symptom cell so raw evidence is traceable.
- Never fix a product bug inside a guest; guests are disposable.  See
  `repair-plans/README.md` for the loop.
