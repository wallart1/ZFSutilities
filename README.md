# ZFS Utilities

A task-oriented toolkit for managing ZFS backups, snapshots, retention, and
storage operations on small and medium-sized Debian Linux-based installations.

ZFS Utilities provides both a GTK3 graphical interface and a comprehensive set
of command-line scripts. It is designed for system administrators who want
the power of ZFS backups without memorizing every `zfs` and `zpool`
option, and also for Proxmox VE users who need safe VM disk lifecycle management.

---

![ZFS Utilities GUI — Dashboard](<docs/images/Screenshot from 2026-11-02 18-19-31.png>)

## What is ZFS Utilities?

ZFS Utilities wraps common ZFS workflows in safety-checked scripts and a
guided GUI:

- **Daily backups** — Pull files with rsync (even remote systems), snapshot
  source datasets, and incrementally copy them to local backup pools.
- **Offsite rotation** — Copy snapshots to removable pools, manage offsite
  holds, and detect the currently attached offsite pool automatically.
- **Restore** — Recover datasets from backups with a two-part full +
  incremental workflow.
- **Retention policies** — Prune snapshots by daily, weekly, monthly, and
  offsite buckets with per-pool policies.
- **Pool health and scrubbing** — Monitor pool status, start/pause/resume
  scrubs, and manage a scrub queue from the GUI.
- **VM disk lifecycle** *(Proxmox VE / two-node)* — Create, resize, move,
  attach, detach, clone, sever, archive, unarchive, and remove VM disks
  backed by iSCSI zvols, plus repair missing iSCSI LUN exports.
- **Schedule** — Jobs can be scheduled to run in the background even when you
  are not logged in or when the GUI is not running.

All operations run as `root` and are coordinated by a file-based lock manager
so concurrent jobs do not collide on the same datasets.

## Highlights

- **GTK3 GUI** — twelve tabs covering Dashboard, Backup, Offsite, Restore,
  Schedule, Retention, Checkagainst, Logs, Disks, Pools, Datasets, and
  Performance. The GUI includes an embedded documentation viewer, live log
  panel, and session log browser.
- **Profiles and scheduling** — Save many tab configurations as reusable
  profiles, schedule them with cron syntax, and/or run them on demand from the
  Schedule tab or the command line.
- **Dry-run mode** — Preview what Backup, Offsite, Restore, and Retention
  operations would do before making changes.
- **Versioned deployment** — Multiple installed versions coexist under
  `/usr/local/lib/zfsutilities/versions/`; switch or roll back instantly with
  `switch-version`.
- **Clean uninstall** — `uninstall-zfsutilities` removes deployed software and
  production wiring interactively, with optional `--purge` and `--all-nodes`
  modes.
- **Single-node and two-node** — Run everything on one host, or split compute
  and storage across two hosts connected by iSCSI.
- **Session logging** — Every run creates a timestamped log file; the Logs tab
  browses, searches, and prunes them.
- **Test harness** — Bash and Python test suites help verify changes before
  deployment.

### Scheduling Profiles

Save a tab configuration as a reusable profile and schedule it with standard
cron syntax:

![Schedule tab](<docs/images/Screenshot from 2026-11-02 18-20-40.png>)

## Requirements

- Debian-based Linux (Linux Mint, Ubuntu, Proxmox VE, etc.)

- Bash 4.0 or later

- Python 3 (for the GTK GUI)

- ZFS userland utilities (`zfsutils-linux`) — on Debian this package is in the
  `contrib` archive; enable `contrib` in `/etc/apt/sources.list` (or the
  equivalent `.sources` file) if `apt` reports no installation candidate.
  Debian also builds the ZFS kernel module via `zfs-dkms`, which needs the
  matching kernel headers — the prerequisite checker remediates this with
  `linux-headers-<architecture>` meta package, which tracks every new kernel

- `pv` (progress visualization)

- Python 3 (runs the GTK GUI and the transfer-rate pacer
  `lib/pace_stream.py`)

- `rsync`

- `smartmontools` (SMART disk health, SSD/NVMe wear, and surface self-tests)

- A GTK3-capable desktop environment or window manager (X11 or Wayland)

- WebKit2 for the embedded documentation viewer:

  ```bash
  apt install gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0
  ```

- Root privileges for all ZFS operations

- ZFS pools already created and online (may be imported on the Pools tab, or
  created afterward from the Disks page wizard on the storage host)

- Proxmox VE is **required** only on two-node compute hosts and on single-node
  hosts that run VMs. It is **optional** on single-node hosts that only use ZFS
  backup/retention and on two-node storage hosts.

- Non-Proxmox hypervisors are **not supported**.

- MkDocs and the Material theme (required; the installer builds the HTML
  documentation site from `docs/docs/`):

  ```bash
  pip install "mkdocs<2" mkdocs-material
  ```

The installers will check for prerequisites and will offer to install them for you.

For a **two-node** setup you also need passwordless SSH root access in both
directions between the storage host and the compute host.

## Download and Install

1. Clone the repository:

   ```bash
   git clone https://github.com/wallart1/ZFSutilities.git
   cd ZFSutilities
   ```

2. Run the appropriate installer as root:

   For a **single-node** setup (compute and storage on the same host):

   ```bash
   sudo ./bin/install-single-node
   ```

   For a **two-node** setup (storage host plus a separate compute host):

   ```bash
   sudo ./bin/install-two-node
   ```

   The installer deploys a versioned installation under
   `/usr/local/lib/zfsutilities/`, configures `PATH`, and creates two links
   in the installing user's home folder: **ZFSutilities GUI** and
   **ZFSutilities Documentation**.

3. Launch the GUI from the terminal:

   ```bash
   sudo zfsutilities-gui
   ```

   Or launch the standalone documentation viewer:

   ```bash
   zfsutilities-docs
   ```

   Individual scripts are also available on `PATH` after installation. For example:

   ```bash
   sudo zfsdailybackup
   sudo zfssendoffsite
   sudo zfsrestore
   sudo zfscleanup
   sudo zfsmassdelsnaps
   ```

## Versioned Upgrades

The supported way to move an installed system to a new release is the
self-upgrade command. It checks GitHub for the latest release, scans every
host the release will be deployed to for files you changed after they were
installed, shows the changes (modified files with diffs), and asks before
touching anything. Approved changes are archived on their host before being
superseded, so an upgrade never silently discards local edits:

```bash
sudo upgrade-zfsutilities
```

The command ends by running `deploy-version` from the downloaded release, so
the new version is copied to every deployment-group host, and stops there.
Nothing is activated — the running system keeps its current version until
you run `sudo switch-version <version>` yourself; the exact activation
command is printed for every host, including the local one.

Do not install over deployed code by hand (copying files into the active
version tree, or re-running `deploy-version` over the version that is
currently active). Unrecorded edits are destroyed with no archive and no
prompt; `upgrade-zfsutilities` exists precisely to catch and preserve them.
Every deployment records a `MANIFEST.sha256` of the files it installs, which
is what the upgrade compares against.

Roll back instantly:
```bash
sudo switch-version previous
```

List deployed versions:
```bash
sudo switch-version --list
```

For development checkouts (deploying uncommitted work from a repository),
keep using the manual flow: clone or update a fresh tree, then
`sudo ./bin/deploy-version` and `sudo switch-version <version>` from it.

## Uninstalling

To completely remove ZFSutilities from a host, run the uninstall script as
`root`:

```bash
sudo uninstall-zfsutilities
```

The script will guide you interactively. By default it removes the deployed
software and production wiring but preserves your configuration, logs, and
history. To also remove those remnants, pass `--purge`:

```bash
sudo uninstall-zfsutilities --purge
```

In a two-node deployment, run the uninstall on the storage host and use
`--all-nodes` to also clean up the compute host:

```bash
sudo uninstall-zfsutilities --purge --all-nodes
```

Other useful options:

- `--yes` / `-y` — skip confirmation prompts
- `--dry-run` — preview what would be removed without making changes

The uninstaller does not destroy ZFS pools, datasets, snapshots, or iSCSI
targets, and it does not remove packages that may be shared with other
software (such as MkDocs).

## Documentation

The full documentation is built with MkDocs from `docs/docs/` and is
included with the installed system. The GUI's **Help → Documentation** menu
opens the same docs in an embedded browser.

Key sections:

- [Installation Guide](<docs/docs/installation/index.md>) — single-node and
  two-node setup details
- [User Guide](<docs/docs/user-guide/index.md>) — day-to-day operating
  procedures
- [Developer Guide](<docs/docs/developer-guide/index.md>) — architecture,
  conventions, and testing
- [Commands & Modules Reference](<docs/docs/commands-and-modules/index.md>)
  — complete script and module reference

To browse the docs directly from a clone:

```bash
./bin/startdocserver
```

Then open `http://localhost:8000` in a browser.

## Testing

ZFS Utilities includes both bash and Python test suites.

Run all tests:

```bash
./bin/run-tests
```

Run a specific suite:

```bash
./bin/run-tests test-zfsretain
```

Run the Python tests:

```bash
./tests/run-python-tests
```

See [developer-guide/testing.md](<docs/docs/developer-guide/testing.md>)
for details on writing new tests.

## Support

- Report bugs and request features via
  [GitHub Issues](https://github.com/wallart1/ZFSutilities/issues).
- Ask questions and discuss usage on
  [GitHub Discussions](https://github.com/wallart1/ZFSutilities/discussions).
- Contributions are welcome — see [Contributing](#contributing) below.

## Contributing

This project moves quickly, and not every contribution shape survives
that pace. The rules of the road — issues first, small rebased pull
requests, what to run before submitting, and how submissions are manually
reviewed — are in [CONTRIBUTING.md](CONTRIBUTING.md). In short: open an
issue for anything substantial, keep pull requests small and rebased on
the latest `main`, and expect manual review; nothing merges
automatically.

## Security

ZFS Utilities operates directly on live ZFS pools and is designed to run as
`root`. Review any script before running it in production, and ensure you have
backups of data you cannot afford to lose.

## License

This project is licensed under the MIT License. See the
[LICENSE](LICENSE) file for details.
