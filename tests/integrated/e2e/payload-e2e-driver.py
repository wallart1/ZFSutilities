#!/usr/bin/env python3
"""Payload e2e driver — the full GUI-payload scenario matrix, standalone.

Runs inside a privileged context (the ITF j11 guest) where dataset
mutations are permitted.  Unprivileged containers see the pools read-only
(all dataset ioctls need CAP_SYS_ADMIN), so they run only the dry-run and
mechanics layers via pytest; this driver is the full-matrix entry point.

The scenarios and their assertions live in tests/python/e2e_support.py,
shared with the pytest front ends — one matrix, three contexts (container
read-layer, dev-host sudo, ITF guest).

Usage:
    python3 tests/integrated/e2e/payload-e2e-driver.py \
        [--scenarios offsite-,backup-] [--timeout 300] [--list]

Exit status: 0 only when every selected scenario ran and passed; 1 when
one failed or could not run (a skip); 2 when this context cannot run the
matrix at all.
"""

from __future__ import annotations

import argparse
import os
import sys

_DRIVER_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.realpath(os.path.join(_DRIVER_DIR, "..", "..", ".."))
for path in (
    os.path.join(_REPO_ROOT, "tests", "python"),
    os.path.join(_REPO_ROOT, "python"),
):
    if path not in sys.path:
        sys.path.insert(0, path)

import e2e_support as e2e


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenarios",
        default="",
        help="comma-separated name prefixes to run (default: all)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="per-step watchdog timeout in seconds (default 300)",
    )
    parser.add_argument("--list", action="store_true", help="list scenarios and exit")
    args = parser.parse_args(argv)

    if args.list:
        for name, _fn, level, engine in e2e.SCENARIOS:
            print(f"{level:8s} {engine:6s} {name}")
        return 0

    prefixes = tuple(p for p in args.scenarios.split(",") if p) or None

    print(f"payload-e2e-driver: repo={_REPO_ROOT} euid={os.geteuid()}")
    if not e2e.read_capable():
        print("FATAL: needs root with zfstest1/2/3 online.", file=sys.stderr)
        return 2
    if not e2e.mutation_capable():
        print(
            "FATAL: dataset mutations are not permitted here (unprivileged "
            "context?); run the full matrix in the ITF guest.",
            file=sys.stderr,
        )
        return 2
    # The payloads open with `source ~/bashinit`: a link serving another
    # checkout's helpers would give this tree's scripts those functions.
    try:
        e2e.ensure_bashinit()
    except e2e.BashinitMismatch as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 2

    def executor_for(engine):
        # "runner": the GUI's own BackupRunner, for the cancel scenarios.
        if engine == "runner":
            return e2e.RunnerExecutor(timeout=args.timeout)
        return e2e.PtyExecutor(timeout=args.timeout, input_hold=(engine == "gui"))

    results, failed = e2e.run_matrix(executor_for, prefixes=prefixes)

    print()
    print("=" * 60)
    passed = sum(1 for _n, ok, _d in results if ok is True)
    skipped = sum(1 for _n, ok, _d in results if ok is None)
    # A skipped scenario is neither passed nor failed; the line says so
    # when there is one, so the three counts always add up to the total.
    suffix = f" ({skipped} skipped)" if skipped else ""
    print(f"payload e2e: {passed} passed, {len(failed)} failed, {len(results)} total{suffix}")
    if failed:
        print("failed scenarios: " + ", ".join(failed))
    if skipped:
        print("skipped scenarios: " + ", ".join(n for n, ok, _d in results if ok is None))
    print("=" * 60)
    # A scenario that could not run is no pass. This driver runs where
    # datasets may be mutated, the one context every scenario is written
    # for: a skip there leaves part of the matrix unexercised, and the
    # journeys that read this exit code must not go green on it.
    return 1 if failed or skipped else 0


if __name__ == "__main__":
    sys.exit(main())
