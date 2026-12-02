#!/usr/bin/env python3
"""Build a GitHub dependency-graph snapshot of the installer prerequisites.

GitHub's dependency graph reads pip manifests and workflow files by itself,
but it reads OS packages from no manifest file. The one route it offers for
them is the dependency-submission API, which takes a JSON "snapshot". This
script builds that snapshot from the checker's own listing:

    bin/check-prerequisites --list-prerequisites --two-node \\
        | python3 share/dev/dependency-graph-snapshot.py > snapshot.json

Input lines are the checker's ``category|kind|name|package`` records. Every
OS-package kind becomes a version-less Debian package URL — the installers
take whatever version the host's apt provides — in one of two manifests: the
single-node set and the two-node set. ``pip-package`` lines are not emitted:
GitHub reads those from requirements-dev.txt, and
tests/python/test_dependency_graph.py keeps the two in agreement.

The listing must carry two-node lines unless --single-node is given, so a
workflow that drops ``--two-node`` fails here instead of silently replacing
the graph's two-node packages with nothing.

Run identity (commit, ref, run) comes from the GitHub Actions environment.
Nothing is submitted here; .github/workflows/dependency-graph.yml posts the
JSON to POST /repos/{owner}/{repo}/dependency-graph/snapshots.

The script is stdlib-only and runs on a CI runner, outside the product's
import path: it reports with print() instead of the product's log_msg.
"""

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone

DEFAULT_VENDOR = "debian"
CHECKER = "bin/check-prerequisites"
GENERATOR = "share/dev/dependency-graph-snapshot.py"
TWO_NODE_CATEGORY = "two-node"
SINGLE_NODE_MANIFEST = "check-prerequisites"
TWO_NODE_MANIFEST = "check-prerequisites-two-node"
DETECTOR_NAME = "zfsutilities-check-prerequisites"
DETECTOR_VERSION = "1"
SNAPSHOT_VERSION = 0
REQUIRED_ENV = (
    "GITHUB_SHA",
    "GITHUB_REF",
    "GITHUB_RUN_ID",
    "GITHUB_WORKFLOW",
    "GITHUB_JOB",
    "GITHUB_REPOSITORY",
)

# Kinds that name an OS package the installers install, and the one kind
# another manifest already declares.
OS_PACKAGE_KINDS = frozenset(
    {"command", "apt-package", "python-module", "systemd-service", "kernel-module"}
)
DELEGATED_KINDS = frozenset({"pip-package"})

# Regex: ^[a-z0-9][a-z0-9.+-]*$
# Purpose: Match a legal Debian binary-package name (a letter or digit, then
# letters, digits, dot, plus, hyphen). Matches: zfsutils-linux, qemu-utils,
# linux-headers-amd64. Rejects descriptions, versions, and paths, none of
# which may become a pkg:deb URL.
DEB_PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9.+-]*$")


class SnapshotError(ValueError):
    """Input the generator refuses; the message names the offending line."""


@dataclass(frozen=True)
class Prerequisite:
    """One line of the checker's listing."""

    category: str
    kind: str
    name: str
    package: str


@dataclass(frozen=True)
class RunContext:
    """The workflow run a snapshot is attributed to, plus the chosen vendor."""

    sha: str
    ref: str
    run_id: str
    run_attempt: str
    workflow: str
    job: str
    repository: str
    server_url: str
    vendor: str
    scanned_at: str


def parse_listing(text):
    """Return the Prerequisite records in the checker's listing text."""
    rows = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        fields = line.split("|")
        if len(fields) != 4:
            raise SnapshotError(
                f"line {lineno}: expected 4 '|'-separated fields, got {len(fields)}: {raw!r}"
            )
        category, kind, name, package = fields
        for label, value in (
            ("category", category),
            ("kind", kind),
            ("name", name),
            ("package", package),
        ):
            if not value.strip():
                raise SnapshotError(f"line {lineno}: empty {label}: {raw!r}")
        if kind not in OS_PACKAGE_KINDS and kind not in DELEGATED_KINDS:
            raise SnapshotError(f"line {lineno}: unknown prerequisite kind {kind!r}")
        rows.append(Prerequisite(category, kind, name, package))
    if not rows:
        raise SnapshotError(
            "no prerequisite lines: expected check-prerequisites "
            "--list-prerequisites output on stdin"
        )
    return rows


def package_url(prereq, vendor):
    """Version-less Debian package URL for a prerequisite, or None when
    another manifest declares it (pip packages live in requirements-dev.txt)."""
    if prereq.kind in DELEGATED_KINDS:
        return None
    name = prereq.package.lower()
    if not DEB_PACKAGE_RE.match(name):
        raise SnapshotError(f"{prereq.name}: not a Debian package name: {prereq.package!r}")
    return f"pkg:deb/{vendor}/{name}"


def _manifest(rows, name, vendor):
    """One manifest: the unique OS packages a set of prerequisites names."""
    resolved = {}
    checks = set()
    for prereq in rows:
        url = package_url(prereq, vendor)
        if url is None:
            continue
        # Several checks can name one package (zfs and zpool both name
        # zfsutils-linux); the first package spelling wins.
        resolved.setdefault(
            prereq.package,
            {
                "package_url": url,
                "relationship": "direct",
                "scope": "runtime",
            },
        )
        checks.add(prereq.name)
    return {
        "name": name,
        "file": {"source_location": CHECKER},
        "metadata": {"checks": ", ".join(sorted(checks))},
        "resolved": dict(sorted(resolved.items())),
    }


def build_snapshot(text, context, single_node_only=False):
    """Return the dependency-submission snapshot for a checker listing."""
    rows = parse_listing(text)
    two_node_rows = [row for row in rows if row.category == TWO_NODE_CATEGORY]
    single_node_rows = [row for row in rows if row.category != TWO_NODE_CATEGORY]

    if not single_node_rows:
        raise SnapshotError("no single-node lines: the listing carries only two-node prerequisites")

    manifests = {SINGLE_NODE_MANIFEST: _manifest(single_node_rows, CHECKER, context.vendor)}
    if single_node_only:
        if two_node_rows:
            raise SnapshotError(
                f"--single-node given, but the listing carries {len(two_node_rows)} two-node lines"
            )
    else:
        if not two_node_rows:
            raise SnapshotError(
                "no two-node lines: run check-prerequisites with --two-node, or pass --single-node"
            )
        manifests[TWO_NODE_MANIFEST] = _manifest(
            two_node_rows, CHECKER + " --two-node", context.vendor
        )

    repository_url = f"{context.server_url}/{context.repository}"
    return {
        "version": SNAPSHOT_VERSION,
        "job": {
            "id": f"{context.run_id}.{context.run_attempt}",
            "correlator": f"{context.workflow}_{context.job}",
            "html_url": f"{repository_url}/actions/runs/{context.run_id}",
        },
        "sha": context.sha,
        "ref": context.ref,
        "detector": {
            "name": DETECTOR_NAME,
            "version": DETECTOR_VERSION,
            "url": f"{repository_url}/blob/{context.sha}/{GENERATOR}",
        },
        "metadata": {
            "vendor": context.vendor,
            "versions": "none: the installers take the version the host's apt provides",
        },
        "scanned": context.scanned_at,
        "manifests": manifests,
    }


def context_from_env(environ, vendor, scanned_at):
    """Build the RunContext from a GitHub Actions environment."""
    missing = [name for name in REQUIRED_ENV if not environ.get(name)]
    if missing:
        raise SnapshotError("missing workflow environment: " + ", ".join(missing))
    return RunContext(
        sha=environ["GITHUB_SHA"],
        ref=environ["GITHUB_REF"],
        run_id=environ["GITHUB_RUN_ID"],
        run_attempt=environ.get("GITHUB_RUN_ATTEMPT", "1"),
        workflow=environ["GITHUB_WORKFLOW"],
        job=environ["GITHUB_JOB"],
        repository=environ["GITHUB_REPOSITORY"],
        server_url=environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/"),
        vendor=vendor,
        scanned_at=scanned_at,
    )


def utc_now():
    """Current time in the ISO 8601 form the submission API documents."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build a dependency-graph snapshot from the prerequisites checker's listing."
    )
    parser.add_argument(
        "--vendor",
        default=DEFAULT_VENDOR,
        help="Debian derivative named in the package URLs (default: %(default)s)",
    )
    parser.add_argument(
        "--single-node",
        action="store_true",
        help="omit the two-node manifest (the listing must then carry no two-node lines)",
    )
    args = parser.parse_args(argv)

    try:
        context = context_from_env(os.environ, args.vendor, utc_now())
        snapshot = build_snapshot(sys.stdin.read(), context, single_node_only=args.single_node)
    except SnapshotError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    json.dump(snapshot, sys.stdout, indent=2, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
