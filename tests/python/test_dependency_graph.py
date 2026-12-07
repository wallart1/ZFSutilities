"""Tests for the dependency graph contract: the snapshot generator, and the
repository fences that keep GitHub's view of the dependencies true.

Three sources feed GitHub's dependency graph for this repository:

  * requirements-dev.txt — the pip manifest, which GitHub reads directly;
  * bin/check-prerequisites --list-prerequisites — the OS packages the
    installers require, which .github/workflows/dependency-graph.yml submits
    through share/dev/dependency-graph-snapshot.py;
  * the workflow files — GitHub Actions, which GitHub reads directly.

.github/dependabot.yml schedules version updates for the first and the third.
"""

import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_support import REPO_ROOT, check_pyyaml

GENERATOR_PATH = os.path.join(REPO_ROOT, "share", "dev", "dependency-graph-snapshot.py")
CHECKER_PATH = os.path.join(REPO_ROOT, "bin", "check-prerequisites")
REQUIREMENTS_PATH = os.path.join(REPO_ROOT, "requirements-dev.txt")
INSTALL_SCRIPT_PATH = os.path.join(REPO_ROOT, "share", "dev", "install-test-deps.sh")
WORKFLOW_PATH = os.path.join(REPO_ROOT, ".github", "workflows", "dependency-graph.yml")
DEPENDABOT_PATH = os.path.join(REPO_ROOT, ".github", "dependabot.yml")

# Every prerequisite the installers look for, as check-prerequisites
# --list-prerequisites --two-node reports it: (category, kind, name,
# package). A change to the checker's prerequisite set must be mirrored here,
# because this inventory is what the dependency graph receives. The
# kernel-module remediation is pinned to its fallback name: the contract test
# runs the checker with no tool reachable, so the listing cannot vary by host.
EXPECTED_LISTING = (
    ("core", "command", "bash", "bash"),
    ("core", "command", "zfs", "zfsutils-linux"),
    ("core", "command", "zpool", "zfsutils-linux"),
    ("core", "command", "pv", "pv"),
    ("core", "command", "python3", "python3"),
    ("core", "command", "rsync", "rsync"),
    ("core", "command", "smartctl", "smartmontools"),
    ("core", "kernel-module", "zfs-kernel-module", "linux-headers-amd64"),
    ("gui", "python-module", "python3 module: gi", "python3-gi"),
    ("gui", "apt-package", "gir1.2-gtk-3.0", "gir1.2-gtk-3.0"),
    ("gui", "apt-package", "gir1.2-webkit2-4.1", "gir1.2-webkit2-4.1"),
    ("gui", "apt-package", "libwebkit2gtk-4.1-0", "libwebkit2gtk-4.1-0"),
    ("gui", "python-module", "python3 module: matplotlib", "python3-matplotlib"),
    ("gui", "python-module", "python3 module: cairo", "python3-cairo"),
    ("gui", "apt-package", "python3-gi-cairo", "python3-gi-cairo"),
    ("two-node", "command", "ssh", "openssh-client"),
    ("two-node", "command", "scp", "openssh-client"),
    ("two-node", "command", "targetcli", "targetcli-fb"),
    ("two-node", "systemd-service", "rtslib-fb-targetctl", "python3-rtslib-fb"),
    ("two-node", "command", "iscsiadm", "open-iscsi"),
    ("docs", "command", "pip3", "python3-pip"),
    ("docs", "pip-package", "mkdocs", "mkdocs<2"),
    ("docs", "pip-package", "mkdocs-material", "mkdocs-material"),
)

# Every package requirements-dev.txt declares: the project's complete pip
# list. A package added to or removed from the manifest must be mirrored
# here, because the manifest is what CI installs and what GitHub lists.
EXPECTED_PIP_PACKAGES = (
    "pytest",
    "pytest-xdist",
    "matplotlib",
    "pyyaml",
    "mkdocs",
    "mkdocs-material",
    "ruff",
)

# A pip manifest line is a name and an optional version specifier, nothing
# GitHub's reader cannot resolve: no -r includes, URLs, extras, or markers.
PLAIN_REQUIREMENT_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
    r"(?:\s*(?:[<>=!~]=?|===)\s*[0-9][A-Za-z0-9.*+!-]*)?$"
)


def load_generator():
    spec = importlib.util.spec_from_file_location("dependency_graph_snapshot", GENERATOR_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def listing_text(rows=EXPECTED_LISTING):
    return "".join("|".join(row) + "\n" for row in rows)


def run_context(generator, **overrides):
    fields = {
        "sha": "0" * 40,
        "ref": "refs/heads/main",
        "run_id": "123",
        "run_attempt": "1",
        "workflow": "dependency graph",
        "job": "submit",
        "repository": "wallart1/ZFSutilities",
        "server_url": "https://github.com",
        "vendor": generator.DEFAULT_VENDOR,
        "scanned_at": "2026-11-29T20:00:00Z",
    }
    fields.update(overrides)
    return generator.RunContext(**fields)


def expected_packages(category_filter):
    """Unique OS packages the expected inventory names, by category filter."""
    packages = set()
    for category, kind, _name, package in EXPECTED_LISTING:
        if category_filter(category) and kind != "pip-package":
            packages.add(package)
    return packages


def pip_install_commands(script_text):
    """Arguments of every `pip install` line in install-test-deps.sh.

    Backslash continuations are joined first; each entry is the shlex-split
    remainder of one invocation.
    """
    joined = script_text.replace("\\\n", " ")
    return [
        shlex.split(match.group(1))
        for match in re.finditer(r"^\s*python3 -m pip install (.*)$", joined, re.MULTILINE)
    ]


class TestParseListing(unittest.TestCase):
    def setUp(self):
        self.generator = load_generator()

    def test_parses_four_fields_and_skips_blank_lines(self):
        rows = self.generator.parse_listing(
            "core|command|zfs|zfsutils-linux\n\n\ndocs|command|pip3|python3-pip\n"
        )
        self.assertEqual(
            [(row.category, row.kind, row.name, row.package) for row in rows],
            [
                ("core", "command", "zfs", "zfsutils-linux"),
                ("docs", "command", "pip3", "python3-pip"),
            ],
        )

    def test_rejects_a_line_with_the_wrong_field_count(self):
        with self.assertRaises(self.generator.SnapshotError) as caught:
            self.generator.parse_listing("core|command|zfs\n")
        self.assertIn("line 1", str(caught.exception))
        self.assertIn("4", str(caught.exception))

    def test_rejects_an_empty_field(self):
        with self.assertRaises(self.generator.SnapshotError) as caught:
            self.generator.parse_listing("core|command||zfsutils-linux\n")
        self.assertIn("empty name", str(caught.exception))

    def test_rejects_an_unknown_kind(self):
        with self.assertRaises(self.generator.SnapshotError) as caught:
            self.generator.parse_listing("core|mystery|zfs|zfsutils-linux\n")
        self.assertIn("unknown prerequisite kind", str(caught.exception))

    def test_rejects_an_empty_listing(self):
        # An empty listing would replace the graph's OS packages with nothing.
        with self.assertRaises(self.generator.SnapshotError):
            self.generator.parse_listing("\n \n")


class TestBuildSnapshot(unittest.TestCase):
    def setUp(self):
        self.generator = load_generator()
        self.context = run_context(self.generator)

    def resolved(self, snapshot, manifest):
        return snapshot["manifests"][manifest]["resolved"]

    def test_every_os_package_kind_becomes_a_versionless_debian_url(self):
        text = listing_text(
            (
                ("core", "command", "zfs", "zfsutils-linux"),
                ("gui", "apt-package", "gir1.2-gtk-3.0", "gir1.2-gtk-3.0"),
                ("gui", "python-module", "python3 module: gi", "python3-gi"),
                ("core", "kernel-module", "zfs-kernel-module", "linux-headers-amd64"),
                ("two-node", "systemd-service", "rtslib-fb-targetctl", "python3-rtslib-fb"),
            )
        )
        snapshot = self.generator.build_snapshot(text, self.context)
        entries = {
            **self.resolved(snapshot, self.generator.SINGLE_NODE_MANIFEST),
            **self.resolved(snapshot, self.generator.TWO_NODE_MANIFEST),
        }
        self.assertEqual(
            {entry["package_url"] for entry in entries.values()},
            {
                "pkg:deb/debian/zfsutils-linux",
                "pkg:deb/debian/gir1.2-gtk-3.0",
                "pkg:deb/debian/python3-gi",
                "pkg:deb/debian/linux-headers-amd64",
                "pkg:deb/debian/python3-rtslib-fb",
            },
        )
        for entry in entries.values():
            self.assertEqual(entry["relationship"], "direct")
            self.assertEqual(entry["scope"], "runtime")

    def test_the_vendor_is_named_in_every_url(self):
        snapshot = self.generator.build_snapshot(
            listing_text(), run_context(self.generator, vendor="ubuntu")
        )
        urls = [
            entry["package_url"]
            for entry in self.resolved(snapshot, self.generator.SINGLE_NODE_MANIFEST).values()
        ]
        self.assertTrue(urls)
        self.assertTrue(all(url.startswith("pkg:deb/ubuntu/") for url in urls))

    def test_checks_that_name_one_package_collapse_to_one_entry(self):
        snapshot = self.generator.build_snapshot(listing_text(), self.context)
        resolved = self.resolved(snapshot, self.generator.SINGLE_NODE_MANIFEST)
        self.assertEqual(resolved["zfsutils-linux"]["package_url"], "pkg:deb/debian/zfsutils-linux")
        checks = snapshot["manifests"][self.generator.SINGLE_NODE_MANIFEST]["metadata"]["checks"]
        self.assertIn("zfs", checks.split(", "))
        self.assertIn("zpool", checks.split(", "))

    def test_pip_lines_produce_no_entry(self):
        # GitHub reads pip packages from requirements-dev.txt; a second copy
        # would list them twice.
        snapshot = self.generator.build_snapshot(listing_text(), self.context)
        urls = [
            entry["package_url"]
            for entry in self.resolved(snapshot, self.generator.SINGLE_NODE_MANIFEST).values()
        ]
        self.assertFalse([url for url in urls if url.startswith("pkg:pypi/")])
        self.assertNotIn("mkdocs", self.resolved(snapshot, self.generator.SINGLE_NODE_MANIFEST))

    def test_two_node_lines_form_their_own_manifest(self):
        snapshot = self.generator.build_snapshot(listing_text(), self.context)
        manifests = snapshot["manifests"]
        self.assertEqual(
            set(manifests),
            {self.generator.SINGLE_NODE_MANIFEST, self.generator.TWO_NODE_MANIFEST},
        )
        self.assertEqual(
            set(self.resolved(snapshot, self.generator.SINGLE_NODE_MANIFEST)),
            expected_packages(lambda category: category != "two-node"),
        )
        self.assertEqual(
            set(self.resolved(snapshot, self.generator.TWO_NODE_MANIFEST)),
            expected_packages(lambda category: category == "two-node"),
        )
        for manifest in manifests.values():
            self.assertEqual(manifest["file"]["source_location"], self.generator.CHECKER)

    def test_a_listing_without_two_node_lines_is_refused(self):
        single = [row for row in EXPECTED_LISTING if row[0] != "two-node"]
        with self.assertRaises(self.generator.SnapshotError) as caught:
            self.generator.build_snapshot(listing_text(single), self.context)
        self.assertIn("--two-node", str(caught.exception))

    def test_single_node_omits_the_two_node_manifest(self):
        single = [row for row in EXPECTED_LISTING if row[0] != "two-node"]
        snapshot = self.generator.build_snapshot(
            listing_text(single), self.context, single_node_only=True
        )
        self.assertEqual(set(snapshot["manifests"]), {self.generator.SINGLE_NODE_MANIFEST})

    def test_single_node_refuses_a_listing_that_carries_two_node_lines(self):
        with self.assertRaises(self.generator.SnapshotError):
            self.generator.build_snapshot(listing_text(), self.context, single_node_only=True)

    def test_a_listing_without_single_node_lines_is_refused(self):
        two = [row for row in EXPECTED_LISTING if row[0] == "two-node"]
        with self.assertRaises(self.generator.SnapshotError):
            self.generator.build_snapshot(listing_text(two), self.context)

    def test_a_package_name_that_is_not_a_debian_name_is_refused(self):
        with self.assertRaises(self.generator.SnapshotError):
            self.generator.build_snapshot(
                "core|command|zfs|Not A Package\n", self.context, single_node_only=True
            )

    def test_run_identity_comes_from_the_context(self):
        context = run_context(
            self.generator, run_id="987", run_attempt="3", sha="ab" * 20, ref="refs/heads/main"
        )
        snapshot = self.generator.build_snapshot(listing_text(), context)
        self.assertEqual(snapshot["version"], self.generator.SNAPSHOT_VERSION)
        self.assertEqual(snapshot["job"]["id"], "987.3")
        self.assertEqual(snapshot["job"]["correlator"], "dependency graph_submit")
        self.assertEqual(
            snapshot["job"]["html_url"],
            "https://github.com/wallart1/ZFSutilities/actions/runs/987",
        )
        self.assertEqual(snapshot["sha"], "ab" * 20)
        self.assertEqual(snapshot["ref"], "refs/heads/main")
        self.assertEqual(snapshot["scanned"], "2026-11-29T20:00:00Z")
        detector = snapshot["detector"]
        self.assertEqual(
            {key: detector[key] for key in ("name", "version", "url")},
            {
                "name": self.generator.DETECTOR_NAME,
                "version": self.generator.DETECTOR_VERSION,
                "url": "https://github.com/wallart1/ZFSutilities/blob/"
                + "ab" * 20
                + "/"
                + self.generator.GENERATOR,
            },
        )

    def test_required_top_level_fields_are_present(self):
        # The submission API requires each of these.
        snapshot = self.generator.build_snapshot(listing_text(), self.context)
        for key in ("version", "job", "sha", "ref", "detector", "scanned", "manifests"):
            self.assertIn(key, snapshot, key)
        self.assertEqual(set(snapshot["detector"]), {"name", "version", "url"})
        self.assertTrue({"id", "correlator"} <= set(snapshot["job"]))
        self.assertLessEqual(len(snapshot["metadata"]), 8)

    def test_output_is_deterministic(self):
        first = json.dumps(
            self.generator.build_snapshot(listing_text(), self.context), sort_keys=True
        )
        second = json.dumps(
            self.generator.build_snapshot(listing_text(reversed(EXPECTED_LISTING)), self.context),
            sort_keys=True,
        )
        self.assertEqual(first, second)


class TestContextFromEnv(unittest.TestCase):
    def setUp(self):
        self.generator = load_generator()
        self.environ = {
            "GITHUB_SHA": "c" * 40,
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_RUN_ID": "42",
            "GITHUB_WORKFLOW": "dependency graph",
            "GITHUB_JOB": "submit",
            "GITHUB_REPOSITORY": "wallart1/ZFSutilities",
        }

    def test_reads_the_workflow_environment(self):
        environ = dict(
            self.environ, GITHUB_RUN_ATTEMPT="2", GITHUB_SERVER_URL="https://github.example/"
        )
        context = self.generator.context_from_env(environ, "debian", "2026-11-29T20:00:00Z")
        self.assertEqual(
            (context.sha, context.ref, context.run_id, context.run_attempt),
            ("c" * 40, "refs/heads/main", "42", "2"),
        )
        self.assertEqual((context.workflow, context.job), ("dependency graph", "submit"))
        self.assertEqual(context.server_url, "https://github.example")

    def test_run_attempt_and_server_url_have_defaults(self):
        context = self.generator.context_from_env(self.environ, "debian", "2026-11-29T20:00:00Z")
        self.assertEqual((context.run_attempt, context.server_url), ("1", "https://github.com"))

    def test_missing_variables_are_named(self):
        environ = {key: value for key, value in self.environ.items() if key != "GITHUB_REF"}
        with self.assertRaises(self.generator.SnapshotError) as caught:
            self.generator.context_from_env(environ, "debian", "2026-11-29T20:00:00Z")
        self.assertIn("GITHUB_REF", str(caught.exception))


class TestCommandLine(unittest.TestCase):
    def setUp(self):
        self.generator = load_generator()
        self.environ = {
            "GITHUB_SHA": "c" * 40,
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_RUN_ID": "42",
            "GITHUB_WORKFLOW": "dependency graph",
            "GITHUB_JOB": "submit",
            "GITHUB_REPOSITORY": "wallart1/ZFSutilities",
        }

    def test_writes_the_snapshot_as_json(self):
        stdout = io.StringIO()
        with (
            patch.dict(os.environ, self.environ, clear=True),
            patch.object(sys, "stdin", io.StringIO(listing_text())),
            patch.object(sys, "stdout", stdout),
        ):
            rc = self.generator.main([])
        self.assertEqual(rc, 0)
        snapshot = json.loads(stdout.getvalue())
        self.assertEqual(
            set(snapshot["manifests"]),
            {self.generator.SINGLE_NODE_MANIFEST, self.generator.TWO_NODE_MANIFEST},
        )

    def test_a_refused_listing_exits_1_with_the_reason_on_stderr(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, self.environ, clear=True),
            patch.object(sys, "stdin", io.StringIO("")),
            patch.object(sys, "stdout", stdout),
            patch.object(sys, "stderr", stderr),
        ):
            rc = self.generator.main([])
        self.assertEqual(rc, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("no prerequisite lines", stderr.getvalue())


class TestRepositoryContracts(unittest.TestCase):
    """The real tree, checked against the inventory the graph receives."""

    @classmethod
    def setUpClass(cls):
        cls.generator = load_generator()
        # No host tool is reachable on PATH except a dpkg stub: the listing
        # must not depend on the host, and the kernel-headers package carries
        # the architecture dpkg names.
        cls.bin_dir = tempfile.mkdtemp(prefix="dependency-graph-dpkg-")
        dpkg = os.path.join(cls.bin_dir, "dpkg")
        with open(dpkg, "w", encoding="utf-8") as handle:
            handle.write(
                '#!/bin/bash\n[[ "$1" == "--print-architecture" ]] && echo amd64\nexit 0\n'
            )
        os.chmod(dpkg, 0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.bin_dir, ignore_errors=True)

    def run_checker(self, *args):
        return subprocess.run(
            ["/bin/bash", CHECKER_PATH, *args],
            capture_output=True,
            text=True,
            env={"PATH": self.bin_dir},
            check=False,
            timeout=60,
        )

    def checker_rows(self, *args):
        result = self.run_checker(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return [tuple(line.split("|")) for line in result.stdout.splitlines()]

    def test_checker_listing_matches_the_expected_inventory(self):
        # A prerequisite added to or removed from bin/check-prerequisites
        # changes what the graph receives: update EXPECTED_LISTING with it.
        self.assertCountEqual(
            self.checker_rows("--list-prerequisites", "--two-node"), EXPECTED_LISTING
        )
        single = [row for row in EXPECTED_LISTING if row[0] != "two-node"]
        self.assertCountEqual(self.checker_rows("--list-prerequisites"), single)

    def test_real_listing_builds_the_expected_package_sets(self):
        result = self.run_checker("--list-prerequisites", "--two-node")
        snapshot = self.generator.build_snapshot(result.stdout, run_context(self.generator))
        manifests = snapshot["manifests"]
        self.assertEqual(
            set(manifests[self.generator.SINGLE_NODE_MANIFEST]["resolved"]),
            expected_packages(lambda category: category != "two-node"),
        )
        self.assertEqual(
            set(manifests[self.generator.TWO_NODE_MANIFEST]["resolved"]),
            expected_packages(lambda category: category == "two-node"),
        )

    @staticmethod
    def read(path):
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    @classmethod
    def requirement_names(cls):
        names = []
        for line in cls.read(REQUIREMENTS_PATH).splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            names.append(re.match(r"^[A-Za-z0-9._-]+", line).group(0).lower())
        return names

    def test_every_pip_manifest_line_is_a_plain_requirement(self):
        # GitHub's reader resolves nothing: an include, URL, or marker would
        # silently drop the package from the graph.
        lines = [
            line.strip()
            for line in self.read(REQUIREMENTS_PATH).splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertTrue(lines)
        bad = [line for line in lines if not PLAIN_REQUIREMENT_RE.match(line)]
        self.assertEqual(bad, [], f"Unresolvable requirement lines: {bad}")

    def test_pip_manifest_names_the_expected_packages(self):
        # requirements-dev.txt is the complete list of what the project
        # installs with pip. A package dropped from it (pyyaml, for example,
        # would turn the docs-integrity suite into a silent skip) must fail
        # here: update EXPECTED_PIP_PACKAGES together with the manifest.
        self.assertCountEqual(self.requirement_names(), EXPECTED_PIP_PACKAGES)

    def test_checker_pip_prerequisites_are_declared_in_the_pip_manifest(self):
        # The snapshot delegates pip packages to requirements-dev.txt; each
        # one the installers ensure must therefore be declared there.
        checker_pip = {
            row[2] for row in self.checker_rows("--list-prerequisites") if row[1] == "pip-package"
        }
        self.assertTrue(checker_pip, "the checker names no pip package")
        declared = set(self.requirement_names())
        self.assertTrue(checker_pip <= declared, checker_pip - declared)

    def test_mkdocs_stays_below_2_everywhere(self):
        # User rule: MkDocs must stay at version <2. Three fences: the
        # manifest pin, the checker's own package for mkdocs, and Dependabot's
        # refusal to propose 2.x.
        manifest = [
            line
            for line in self.read(REQUIREMENTS_PATH).splitlines()
            if re.match(r"^mkdocs(?![A-Za-z0-9._-])", line)
        ]
        self.assertEqual(len(manifest), 1, manifest)
        self.assertRegex(manifest[0], r"^mkdocs\s*<\s*2\s*(#.*)?$")
        checker_rows = self.checker_rows("--list-prerequisites")
        mkdocs = [row for row in checker_rows if row[1:3] == ("pip-package", "mkdocs")]
        self.assertEqual(len(mkdocs), 1, mkdocs)
        self.assertRegex(mkdocs[0][3], r"^mkdocs\s*<\s*2\s*$")
        config = self.dependabot_config()
        rules = [
            (entry["ignore"] or [])
            for entry in config["updates"]
            if entry["package-ecosystem"] == "pip"
        ]
        mkdocs_rules = [
            rule for group in rules for rule in group if rule["dependency-name"] == "mkdocs"
        ]
        self.assertTrue(
            any(">=2" in rule.get("versions", []) for rule in mkdocs_rules), mkdocs_rules
        )

    def test_install_script_installs_pip_packages_only_through_the_manifest(self):
        # A package named on a pip command line is invisible to the graph, so
        # every pip install in the script reads the manifest — except the one
        # that replaces distro copies pip could not uninstall (no RECORD
        # file); its names come from pip's own dry-run report, held in a
        # variable, never spelled out.
        commands = pip_install_commands(self.read(INSTALL_SCRIPT_PATH))
        self.assertTrue(commands, "no pip install line found in install-test-deps.sh")
        for argv in commands:
            options = [arg for arg in argv if arg.startswith("-")]
            names = [arg for arg in argv if not arg.startswith("-")]
            if "--ignore-installed" in options:
                self.assertEqual(names, ["$distro_copies"], argv)
                continue
            self.assertIn("-r", options, argv)
            self.assertEqual(names, ["$repo_root/requirements-dev.txt"], argv)

    def workflow_config(self):
        check_pyyaml()
        import yaml

        return yaml.safe_load(self.read(WORKFLOW_PATH))

    def dependabot_config(self):
        check_pyyaml()
        import yaml

        return yaml.safe_load(self.read(DEPENDABOT_PATH))

    def test_submission_workflow_matches_the_contract(self):
        config = self.workflow_config()
        # PyYAML reads the `on:` key as the boolean True.
        triggers = config.get(True, config.get("on"))
        self.assertEqual(set(triggers), {"push", "workflow_dispatch"})
        self.assertEqual(triggers["push"]["branches"], ["main"])
        self.assertEqual(config["permissions"], {"contents": "write"})
        steps = config["jobs"]["submit"]["steps"]
        # The workflow runs first-party actions only, at their version tags.
        uses = [step["uses"].split("@")[0] for step in steps if "uses" in step]
        self.assertEqual(uses, ["actions/checkout"])
        checkout = next(step for step in steps if "uses" in step)
        self.assertIs(checkout["with"]["persist-credentials"], False)
        run_steps = [step.get("run", "") for step in steps if "run" in step]
        self.assertTrue(
            any("check-prerequisites --list-prerequisites --two-node" in run for run in run_steps),
            run_steps,
        )
        self.assertTrue(any("dependency-graph-snapshot.py" in run for run in run_steps), run_steps)
        submit = next(step for step in steps if "dependency-graph/snapshots" in step.get("run", ""))
        self.assertIn("gh api --method POST", submit["run"])
        self.assertEqual(submit["env"]["GH_TOKEN"], "${{ github.token }}")

    def test_dependabot_updates_the_pip_manifest_and_the_actions(self):
        config = self.dependabot_config()
        self.assertEqual(config["version"], 2)
        ecosystems = {entry["package-ecosystem"]: entry for entry in config["updates"]}
        self.assertEqual(set(ecosystems), {"pip", "github-actions"})
        for entry in ecosystems.values():
            self.assertEqual(entry["directory"], "/")
            self.assertIn("interval", entry["schedule"])
        # Floors must be raised, or a check could find a new release and open
        # no pull request.
        self.assertEqual(ecosystems["pip"]["versioning-strategy"], "increase")


if __name__ == "__main__":
    unittest.main()
