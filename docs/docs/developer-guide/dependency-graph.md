# Dependency Graph

GitHub's dependency graph lists what a repository depends on. It feeds the
dependency list under **Insights → Dependency graph**, the SBOM export, and
Dependabot. This page shows where each dependency of ZFS Utilities is declared
and how GitHub learns it.

## Where each dependency is declared

GitHub reads package manifests by itself. Anything else reaches the graph only
through its dependency-submission API. The repository therefore declares its
dependencies in three places.

| Dependency | Declared in | How GitHub learns it |
| ---------- | ----------- | -------------------- |
| OS packages the installers require | `bin/check-prerequisites` | Submitted as a snapshot by `.github/workflows/dependency-graph.yml` |
| Python packages installed with pip | `requirements-dev.txt` | Read directly |
| GitHub Actions used by the workflows | `.github/workflows/*.yml` | Read directly |

### OS packages

`check-prerequisites` is the single list of what the installers look for. Its
`--list-prerequisites` mode prints that list without probing the host, and it
needs no root. One line follows the host: the kernel-headers package carries
the architecture dpkg names, and the listing refuses rather than guess when
dpkg cannot name it. Each line is `category|kind|name|package`:

```bash
bin/check-prerequisites --list-prerequisites --two-node
```

The workflow passes the listing to `share/dev/dependency-graph-snapshot.py`.
The script turns each OS package into a version-less Debian package URL, such
as `pkg:deb/debian/zfsutils-linux`. It writes two manifests: the single-node
set and the two-node set.

The installers take whatever version the host's apt provides, so the snapshot
carries no versions. Debian is the vendor named in every URL. The package
names are the same on Ubuntu, Linux Mint, and Proxmox VE.

### Python packages

`requirements-dev.txt` is the complete list of Python packages the project
installs with pip. It names the test runner, the chart renderer the CI suites
exercise, the documentation tooling, and the linter the CI lint job runs.
`share/dev/install-test-deps.sh` installs pip packages from that file and
from nowhere else.

A package named on a command line inside a script is invisible to GitHub. The
tests refuse such a line for that reason.

### GitHub Actions

Every `uses:` line in a workflow file is a dependency GitHub reads directly.

## Version updates

`.github/dependabot.yml` schedules Dependabot version updates weekly, for the
pip manifest and for the workflow actions. Each pull request runs the test
workflow, and nothing merges without review.

- **pip** — Dependabot raises each requirement's floor to the newest release.
  CI already installs the newest version a requirement allows, so a raised
  floor changes no install.
- **github-actions** — Dependabot proposes the newest release of each action.
- **MkDocs stays below 2** — MkDocs 2.x is incompatible with this project. The
  manifest pins `mkdocs<2`, and the `ignore` rule in `dependabot.yml` keeps
  Dependabot from proposing any 2.x release.
- **ruff is pinned exactly** — its format rules move between minor versions,
  and CI's `ruff format --check` must judge a change by the rules of the
  machine that wrote it. Dependabot's proposal to move the pin is where a
  newer ruff, and any reformat it asks for, is reviewed.

## What the graph does not cover

- **No versions for OS packages.** They are listed by name only.
- **No alerts for OS packages.** GitHub's advisory database covers language
  package registries and GitHub Actions. It holds no OS packages.
- **No versions for floor-style requirements.** A requirement such as
  `pytest>=9.2.0` is listed without a version.
- **Test-environment-only packages.** `share/dev/install-test-deps.sh` also
  installs `shellcheck`, `xvfb`, and `xauth` for the test suites. The
  installers do not require them, so they are not listed.
- **Maintainer tools.** `pyright` and `PyGObject-stubs` are described in
  `python/Prerequisites.md`. They belong to no manifest. (`ruff` belonged
  here until the CI lint job needed its version pinned; the pip manifest
  now declares it.)

## Adding or changing a dependency

1. **An OS package the installers require** — add the check in
   `bin/check-prerequisites`. A check helper lists the new prerequisite by
   itself. An inline check needs a `record_prereq` call.
2. **A Python package installed with pip** — declare it in
   `requirements-dev.txt`, never on a command line.
3. **An action** — reference it in the workflow file.
4. **Mirror the change in the tests** — `tests/python/test_dependency_graph.py`
   fails until `EXPECTED_LISTING` or `EXPECTED_PIP_PACKAGES` names the change.

## Refreshing the graph

- The OS-package snapshot is resubmitted on every push to `main`. The
  workflow's **Run workflow** button submits it on demand.
- GitHub rereads a manifest when a push to `main` changes it. The gear menu on
  the **Security → Dependabot** page forces a reread.
- The submission API needs write access, so the workflow requests
  `permissions: contents: write`. It runs on `main` only. It uses
  `actions/checkout` and the runner's `gh` command, nothing else. The test
  workflow needs no write access and requests `contents: read` only.
