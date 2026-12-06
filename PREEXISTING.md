# This file is maintained by AI coding agents. It contains open pre-existing (out-of-scope) items that it discovers in the course of other development activies.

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


