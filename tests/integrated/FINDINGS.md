# Integrated Testing Findings

Product issues discovered by itf journeys run against real installs
(GitHub release or dev tarball) in the disposable nested guests.  One row
per finding; repair plans live in `repair-plans/NNN-slug.md` and are
executed in the dev repository only after explicit user approval.

Published rows are pruned at each release (recoverable via
`git log`); rows remain here only while their outcome is not yet
shipped.  Pruned at the 0.145.3 release (2026-12-09): F-055 to F-058,
each fixed in 0.145.3.  F-055: a resumed offsite transfer that was
interrupted again lost its partial receive (repair plan 055).  F-056: a
lock one node forwards to the other was released the moment it was
taken.  F-057: a forwarded lock never left its node, because the lock
manager could not read the pool map the installer writes.  F-058: two
jobs shared the property-manifest store with no lock on its unmount.
Earlier closures stay recoverable via `git log` (F-053 and F-054 in
0.144.0; F-052 in 0.143.0; F-051 in 0.142.0; F-047 and F-050 in
0.141.0; F-048 and F-049 in 0.140.0, with plan 026's F-037
verification; F-034 in 0.137.0; F-045 and F-046 in 0.138.0).

| ID | Date | Journey | Symptom | Suspected area | Status | Repair plan |
|----|------|---------|---------|----------------|--------|-------------|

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
