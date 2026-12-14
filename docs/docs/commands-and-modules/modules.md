# Modules

Scripts intended to be `source`d or executed by other scripts. They define functions or data used by callers. Most can still be run directly for testing thanks to the `if calledbybash` pattern at the end of the module.

Cross-references: globals mentioned per entry are documented in full on the
[Global Variables](../developer-guide/global-variables.md) page; shared
arrays and on-disk tables are on [Data Structures](../developer-guide/data-structures.md).

## Jump to

- [`bashinit`](#bashinit)
- [`bashdebug`](#bashdebug)
- [`bashfatal`](#bashfatal)
- [`bashreturn`](#bashreturn)
- [`bashsetx`](#bashsetx)
- [`paths.sh`](#pathssh)
- [`rootcheck`](#rootcheck)
- [`rsync-dailybackup`](#rsync-dailybackup)
- [`desktop-launcher-lib.sh`](#desktop-launcher-libsh)
- [`installer-lib.sh`](#installer-libsh)
- [`iscsi-lib.sh`](#iscsi-libsh)
- [`node-lib.sh`](#node-libsh)
- [`archive-engine.sh`](#archive-enginesh)
- [`transfer-lib.sh`](#transfer-libsh)
- [`property-manifest-lib.sh`](#property-manifest-libsh)
- [`pace_stream.py`](#pace_streampy)
- [`enclosure_rate.py`](#enclosure_ratepy)
- [`upgrade-lib.sh`](#upgrade-libsh)
- [`zfsconfig`](#zfsconfig)
- [`zfsauditholds`](#zfsauditholds)
- [`zfsbuildfsarray`](#zfsbuildfsarray)
- [`zfscheckagainst`](#zfscheckagainst)
- [`zfscheckrunningvms`](#zfscheckrunningvms)
- [`zfscommsnap`](#zfscommsnap)
- [`zfs-diagnose-busy`](#zfs-diagnose-busy)
- [`zfsdelallholds`](#zfsdelallholds)
- [`zfsdelallholdssubtree`](#zfsdelallholdssubtree)
- [`zfsdelsnap`](#zfsdelsnap)
- [`zfsfindoffsitepool`](#zfsfindoffsitepool)
- [`zfsfullcopy`](#zfsfullcopy)
- [`zfshold`](#zfshold)
- [`zfslockmanager`](#zfslockmanager)
- [`zfsoverrides`](#zfsoverrides)
- [`zfsremoveleadingqualifiers`](#zfsremoveleadingqualifiers)
- [`zfsretain`](#zfsretain)
- [`zfs-send-receive`](#zfs-send-receive)
- [`zfssnapbuild`](#zfssnapbuild)

---

### `bashinit`

Initialization and logging helper sourced by nearly every bash script and
module in the project. Scripts prefer the `bashinit` next to them in the directory structure and fall back
to `~/bashinit` when only a fake `bashinit` is provided in `$HOME`.

```bash
_local_bashinit=$(dirname "$(realpath "${BASH_SOURCE[0]}")")/bashinit
if [[ -f "$_local_bashinit" ]]; then
    source "$_local_bashinit"
else
    source ~/bashinit
fi
bashinit
unset _local_bashinit

source_helper rootcheck
rootcheck
```

**Functions:**

| Function                 | Purpose                                                                                                                                                                                    |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `bashinit`               | Sets `$mydir` to the caller's directory and auto-creates a session log for CLI scripts; as root, at most once a day, it also runs `log_maintenance.py` (prune old session logs, converge the logrotate drop-in), skipped when `ZFSUTILITIES_DISABLE_MIGRATION` is set |
| `log_msg`                | Logs messages with `file:line:` prefix to stderr and to the session log (stored lines carry a `[hostname]` tag after the timestamp); a set `ZFSUTILITIES_MSG_LEVEL` gate can hold a message off the terminal ([gate](../developer-guide/architecture.md#terminal-message-level-gate)) |
| `log_verb`               | Logs one `VERB:`-level message that stays off the terminal by default (the session log keeps it); an explicitly set gate always wins — the single-message mirror of `with_msg_level`        |
| `log_debug`              | Logs one `DEBUG:`-level message that stays off the terminal by default (the session log keeps it); only a `DEBUG` gate reveals it — `log_verb`'s sibling one level down |
| `msg_prefix`             | Emits the same `file:line:` prefix without the message body                                                                                                                                |
| `calledbybash`           | Returns true when the current file was executed directly (not sourced)                                                                                                                      |
| `snapname_timestamp`     | Renders the canonical snapshot-name timestamp — UTC with a literal `Z` suffix (`2026-10-07T01:46Z`); optional epoch argument selects a specific instant (deterministic across zones)       |
| `ask_yn`                 | Prompts for yes/no with an optional default answer (`Y`/`N`)                                                                                                                               |
| `ask_line`               | Prompts for a single-line answer, stores it in the named variable (default `REPLY`), and returns `read`'s exit status                                                                      |
| `stdin_is_interactive`   | The one test for "can anyone answer?": true when stdin is a terminal and the run is not marked unattended — used by the prompt helpers, the lock manager's conflict menu, and the send/receive decision gates |
| `input_hold_env_prefix`  | Expands to `ZFSUTILITIES_INPUT_HOLD=Y ` under the input-hold protocol and to nothing otherwise — prepended to `ssh -t` delegated commands ([conventions](../developer-guide/conventions.md#interactive-prompts)) |
| `with_msg_level`         | Runs a command with the terminal message-level gate set to one level and restores the caller's gate afterward; runs in the current shell, so state and exit traps stay with the caller      |
| `append_exit_trap`       | Appends an exit-cleanup handler to the current shell's `EXIT` trap without overwriting earlier handlers; `_run_exit_traps` verifies `$BASHPID` matches the arming shell so a Bash 5.2 subshell killed right after fork never fires its parent's cleanup handlers |
| `die`                    | Logs a `FATAL` message and terminates the process                                                                                                                                          |
| `warn`                   | Logs a `WARN` message                                                                                                                                                                      |
| `find_zfsutility_script` | Locates a sibling script/library across repo or deployed layouts; respects `ZFSUTILITIES_BIN_DIR`, `ZFSUTILITIES_CURRENT_BIN_DIR`, and `ZFSUTILITIES_SYSTEM_LIB_DIR`; prints absolute path |
| `source_helper`          | Resolves a sibling script/library via `find_zfsutility_script` and sources it; logs a fatal message and exits via `bashfatal` (falling back to `bashreturn`) if it cannot be found         |

**Globals / environment:**

| Variable                        | Role                                                                                                                    | Reference                                                                                                            |
| ------------------------------- | ----------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `$mydir`                        | Directory of the currently-running script                                                                               | [Infrastructure](../developer-guide/global-variables.md#infrastructure)                                              |
| `$ZFSUTILITIES_LOG_DIR`         | Directory for session log files (default `/var/log/zfsutilities/sessions`)                                              | [Infrastructure](../developer-guide/global-variables.md#infrastructure)                                              |
| `$ZFSUTILITIES_LOG_FILE`        | Path of the active session log (set by `bashinit`)                                                                      | [Session log index](../developer-guide/data-structures.md#session-log-index-varlogzfsutilitiessessionslog_indexjson) |
| `$ZFSUTILITIES_LOG_INHERIT`     | `'Y'` to reuse a parent runner's log instead of creating a new one                                                      | [Session log index](../developer-guide/data-structures.md#session-log-index-varlogzfsutilitiessessionslog_indexjson) |
| `$ZFSUTILITIES_MSG_LEVEL`       | Terminal message-level gate for driven flows: messages below the level stay off the terminal; the session log keeps everything | [Terminal message-level gate](../developer-guide/architecture.md#terminal-message-level-gate)                 |
| `$ZFSUTILITIES_FROM_CRON`       | `'Y'` on cron job lines; `profile_runner.py` silences its own output once its session log exists                         | [Single-writer session log](../developer-guide/architecture.md#single-writer-session-log)                             |
| `$ZFSUTILITIES_HEADLESS`        | When `'Y'`, suppresses interactive prompts in lock-manager code                                                         | [Execution Control](../developer-guide/global-variables.md#execution-control)                                        |
| `$ZFSUTILITIES_INPUT_HOLD`      | `'Y'` arms the numbered-prompt (input-hold) protocol; set by the GUI runner and passed through by Run Now                             | [Interactive Prompts](../developer-guide/conventions.md#interactive-prompts)                                       |
| `$ZFSUTILITIES_INPUT_HOLD_TIMEOUT` | Whole seconds a held question may wait; set by the profile runner for Run Now, so an unanswered run continues like a scheduled one  | [Unanswered questions](../developer-guide/conventions.md#unanswered-questions-and-closed-channels)              |
| `$ZFSUTILITIES_UNATTENDED_MARKER` | File whose presence marks the run unattended (a held question ran out of time); questions then take their default at once       | [Unanswered questions](../developer-guide/conventions.md#unanswered-questions-and-closed-channels)              |
| `$ZFSUTILITIES_BIN_DIR`         | Override active PATH bin directory for `find_zfsutility_script` (default `/usr/local/lib/zfsutilities/bin`)             | —                                                                                                                    |
| `$ZFSUTILITIES_CURRENT_BIN_DIR` | Override current version bin directory for `find_zfsutility_script` (default `/usr/local/lib/zfsutilities/current/bin`) | —                                                                                                                    |
| `$ZFSUTILITIES_SYSTEM_LIB_DIR`  | Override system library directory for `find_zfsutility_script` (default `/usr/local/lib`)                               | —                                                                                                                    |

**Data structures produced:**

| Structure                                                                                                            | Reference                                                                                                  |
| -------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| [Session log files](../developer-guide/data-structures.md#session-log-index-varlogzfsutilitiessessionslog_indexjson) | One log file per directly-executed script; reused by child sourced modules via `$ZFSUTILITIES_LOG_INHERIT` |

**Called modules:**

| Module         | Purpose                                                                                                |
| -------------- | ------------------------------------------------------------------------------------------------------ |
| `lib/paths.sh` | FHS-aligned path variables and one-time state migration (sourced automatically at the end of bashinit) |

**Internal flow:**

1. `bashinit` derives `$mydir` from `BASH_SOURCE[1]` only when it is not already set.
2. If the script is executed directly and log inheritance is not enabled, it creates a timestamped log file under `$ZFSUTILITIES_LOG_DIR` and exports `$ZFSUTILITIES_LOG_FILE` when the file is writable (otherwise messages go to stderr only).
3. `log_msg` builds a `realpath(file):line:` prefix (falling back to the raw caller path when `realpath` cannot resolve it, e.g. a relative script path after a `cd`), writes the message to stderr (with color when connected to a terminal) unless the message-level gate suppresses it, and appends a timestamped copy — timestamp, `[hostname]` tag, then the long prefix — to the session log when one is owned by the process.
4. `ask_yn` loops until the user enters `y`, `yes`, `n`, or `no`. An optional second argument sets the default answer used when the user presses Enter (`N` if omitted).
5. Under the input-hold protocol a held question follows two rules: it is released as unanswered when `ZFSUTILITIES_INPUT_HOLD_TIMEOUT` runs out (the run is marked unattended and asks nothing more), and it ends the job when the answer channel is closed ([conventions](../developer-guide/conventions.md#unanswered-questions-and-closed-channels)).
6. `warn` is a thin wrapper around `log_msg` that prefixes the message with `WARN:`.
7. `die` logs `FATAL:` and sources `bashfatal` to terminate with exit code `1`.

---

### `bashdebug`

Provides a debug trap (`_trap_DEBUG`) that runs before every command, enabling
single-step debugging with a pre-execution prompt showing the command, source
file, line number, and call stack. Also installs an ERR trap for post-failure
interactive debugging.

```bash
source_helper bashdebug
bashdebugon    # enable
bashdebugoff   # disable
```

**Arguments:** none.

**Globals:** none.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:** none (traps are installed; pre/post commands return the
underlying command's status).

---

### `bashfatal`

Sourced at the point of a fatal error to terminate the script unconditionally.
Always calls `exit` regardless of whether the script was sourced or executed.

```bash
source "$(find_zfsutility_script bashfatal)"     # exits with code 8
source "$(find_zfsutility_script bashfatal)" 4   # exits with specified code
```

| Argument | Default | Description |
| -------- | ------- | ----------- |
| `$1`     | `8`     | Exit code   |

Must be sourced at the point of execution, not at the top of the file.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:** does not return; terminates the process with the supplied code.

---

### `bashreturn`

Sourced at the point of a non-fatal early exit. Uses `return` if the script
was sourced, `exit` if executed directly.

```bash
source "$(find_zfsutility_script bashreturn)"    # returns/exits with code 0
source "$(find_zfsutility_script bashreturn)" 4  # returns/exits with specified code
```

| Argument | Default | Description      |
| -------- | ------- | ---------------- |
| `$1`     | `0`     | Return/exit code |

Must be sourced at the point of execution, not at the top of the file.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:** returns or exits with the supplied code.

---

### `bashsetx`

Provides the `setx` function for temporarily enabling `set -x` tracing.

```bash
source_helper bashsetx
setx       # enable tracing with custom PS4
```

Sets `PS4` to `>${BASH_SOURCE}:${LINENO}-->` for informative trace output.
Sends trace output to stderr via `BASH_XTRACEFD=2`.

**Arguments:** none.

**Globals:** none.

`setx` does not preserve or restore the previous `set -x` state; use
`bashrestorex` explicitly when tracing should stop.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:** `0` on success.

---

### `paths.sh`

Centralized FHS-aligned path layout for bash scripts. Defines all runtime,
state, log, lock, and legacy path variables, plus the one-time state-file
migration helper.

```bash
# Normally inherited automatically after sourcing bashinit.
source "$(find_zfsutility_script paths.sh)"
```

**Functions:**

| Function                           | Purpose                                                                 |
| ---------------------------------- | ----------------------------------------------------------------------- |
| `migrate_zfsutilities_state`       | One-time migration of legacy state/config files to the new layout       |
| `_zfsutilities_migration_disabled` | Returns true when migration is disabled via environment                 |
| `_zfsutilities_migration_sentinel` | Path to the migration sentinel file                                     |
| `_zfsutilities_backup_path`        | Unique timestamped backup path for conflicting legacy files             |
| `_migrate_path_item`               | Move a legacy file/dir to its new location and leave a rollback symlink |

**Globals / environment:**

| Variable                             | Default                         | Purpose                               |
| ------------------------------------ | ------------------------------- | ------------------------------------- |
| `ZFSUTILITIES_CONFIG_DIR`            | `/etc/zfsutilities`             | System/admin configuration directory  |
| `ZFSUTILITIES_STATE_DIR`             | `/var/lib/zfsutilities`         | Persistent runtime-state directory    |
| `ZFSUTILITIES_LOG_DIR`               | `/var/log/zfsutilities`         | Log directory                         |
| `ZFSUTILITIES_RUN_DIR`               | `/run/zfsutilities`             | Transient runtime-state directory     |
| `ZFSUTILITIES_LOCK_DIR`              | `/run/lock/zfsutilities`        | Advisory-lock directory               |
| `ZFSUTILITIES_SYSTEM_CONFIG_DIR`     | `/etc/zfsutilities`             | System administrator config directory |
| `ZFSUTILITIES_CONFIG_PATH`           | `${STATE_DIR}/config.json`      | Main JSON config file                 |
| `ZFSUTILITIES_HISTORY_PATH`          | `${STATE_DIR}/history.json`     | Backup-history JSON file              |
| `ZFSUTILITIES_PROFILES_DIR`          | `${STATE_DIR}/profiles`         | Profile JSON files                    |
| `ZFSUTILITIES_SCRUB_STATE_PATH`      | `${STATE_DIR}/scrub_state.json` | Scrub-manager state file              |
| `ZFSUTILITIES_NEXTSNAP_FILE`         | `${STATE_DIR}/nextsnap`         | Saved next-snapshot file              |
| `ZFSUTILITIES_OFFSITE_NEXTSNAP_FILE` | `${STATE_DIR}/nextsnap_offsite` | Saved offsite next-snapshot file      |
| `ZFSUTILITIES_RUN_NEXTSNAP_PREFIX`   | `${RUN_DIR}/nextsnap_`          | Transient next-snapshot prefix        |
| `ZFSUTILITIES_SCRUBALL_STATEFILE`    | `${RUN_DIR}/zfsscruball.state`  | `zfsscruball` pause/resume state      |
| `ZFSUTILITIES_PID_FILE`              | `${RUN_DIR}/main.pid`           | GUI PID file                          |
| `ZFSUTILITIES_SESSION_LOG_DIR`       | `${LOG_DIR}/sessions`           | Per-session log directory             |
| `ZFSUTILITIES_CRON_FILE`             | `/etc/cron.d/zfsutilities`      | Cron drop-in file                     |
| `ZFSUTILITIES_PROFILE_LOCK_DIR`      | `${LOCK_DIR}/profiles`          | Per-profile advisory locks            |

All variables can be overridden via environment variables for tests and
non-standard installs.

**Called modules:**

| Module     | Purpose                             |
| ---------- | ----------------------------------- |
| `bashinit` | `log_msg`, `find_zfsutility_script` |

**Data structures consumed / produced:**

| Structure                                               | Reference                                            |
| ------------------------------------------------------- | ---------------------------------------------------- |
| Migration sentinel (`${STATE_DIR}/.migration_complete`) | [Path layout](../index.md#path-layout-and-migration) |

**Return codes:** none (sourced module).

---

### `rootcheck`

Verifies the script is running as root. Sourced at the top of any script that
requires root privileges.

```bash
source_helper rootcheck
rootcheck
```

**Arguments:** none.

**Globals:** none (checks `id -u`).

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                                    |
| ---- | ------------------------------------------ |
| 0    | Running as root (returns normally)         |
| 1    | Not running as root (exits the process)    |

When not running as root, prints "Please run as root." and exits the process
(callers invoke the guard bare, so the exit — not a return — is what enforces
it).

---

### `rsync-dailybackup`

Site-specific rsync pull helper used by [`zfsdailybackup`](commands.md#zfsdailybackup).
It is both sourced by `zfsdailybackup` (which calls the `rsync-dailybackup`
function) and copied to remote hosts via `scp` to be executed there.

```bash
# Sourced by zfsdailybackup
source_helper rsync-dailybackup

# Executed directly on a remote host after scp
sudo /home/dan/rsync-dailybackup
```

**Arguments:** none.

**Globals:**

| Variable            | Role                                            | Reference                                                                                            |
| ------------------- | ----------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `rsync_dailybackup_jobs` | Array of `"source\|destination\|exclude"` jobs | Customize in the script                                                                              |
| `NODE_MODE`         | Single-node vs two-node mode                    | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |
| `STORAGE_HOST`, `COMPUTE_HOST` | The node pair the script copies into lowercase `storage_host` and `compute_host` in both node modes; an unset name falls back to the local hostname | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |

**Called modules:**

| Module   | Purpose                           |
| -------- | --------------------------------- |
| `bashinit` | Logging and `$mydir` initialization |

**Data structures consumed / produced:**

| Structure   | Role                                       | Reference                                                                                            |
| ----------- | ------------------------------------------ | ---------------------------------------------------------------------------------------------------- |
| Node config | Required so remote hosts know `STORAGE_HOST` | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |

**Return codes:**

| Code     | Meaning                                          |
| -------- | ------------------------------------------------ |
| `0`      | All configured jobs completed (or none configured) |
| non-zero | One or more rsync jobs failed                    |

The script is shipped as a template with an empty `rsync_dailybackup_jobs`
array. Edit the array to match your hosts and paths before using it in
production.

The script runs under `set -euo pipefail`. `zfsdailybackup` runs without
strict mode and switches strict mode off again after sourcing this template
and once more before its prune leg, so the template's strictness does not
carry into the rest of the orchestrator. Those two lines also switch off a
`set -euo pipefail` line added to `zfsdailybackup` itself: the orchestrator
stays non-strict from its first sourced helper onward.

---

### `desktop-launcher-lib.sh`

Shared helpers for creating and removing the desktop user's home-directory
launcher symlinks for the ZFSutilities GUI and documentation viewer.

```bash
source_helper desktop-launcher-lib.sh
```

**Arguments:** none (functions take the desktop username as a parameter).

**Globals:** none.

**Functions:**

| Function                | Purpose                                                                 |
| ----------------------- | ----------------------------------------------------------------------- |
| `get_desktop_user()`    | Return `SUDO_USER` or the owner of the current X11 display socket.      |
| `get_user_home(<user>)` | Return a user's home directory.                                         |
| `create_desktop_symlinks(<user>)` | Create `~/ZFSutilities GUI` and `~/ZFSutilities Documentation` symlinks. |
| `remove_desktop_symlinks(<user>)` | Remove those symlinks (and any obsolete names).                         |

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                                |
| ---- | -------------------------------------- |
| `0`  | Symlinks created/removed successfully. |
| `1`  | Could not determine user or home dir.  |

---

### `installer-lib.sh`

Shared helper functions for `install-single-node` and `install-two-node`:
interactive explanations, prerequisite-failure parsing, safe remediation,
`apt-get` wrapper, and MkDocs / documentation-server installation.

```bash
source_helper installer-lib.sh
```

**Arguments:** none.

**Globals:**

| Variable              | Role                                                            |
| --------------------- | --------------------------------------------------------------- |
| `installer_failures`  | Associative array populated by prerequisite-failure parsing.  |

**Functions:**

| Function                          | Purpose                                                        |
| --------------------------------- | -------------------------------------------------------------- |
| `explain_prerequisite()`          | Print what a missing prerequisite is and how it will be fixed. |
| `explain_doc_server()`            | Explain the MkDocs documentation server installation steps.    |
| `apt_install()`                   | Run `apt-get update` then install the given packages.          |
| `install_doc_server()`            | Install `mkdocs` + `mkdocs-material` (apt or pip fallback).    |
| `parse_check_prerequisites_failures()` | Map `check-prerequisites` output to missing apt packages. |

See also [Bash logging exceptions](../developer-guide/bash-logging-exceptions.md)
for the `installer-lib.sh` exception.

**Called modules:** none (uses `ask_yn` from bashinit).

**Data structures consumed / produced:** none.

**Return codes:** function-specific.

---

### `iscsi-lib.sh`

Shared iSCSI teardown/rebuild helpers used by `zfsdelfs`,
`zfs-send-receive`, and the `zfs-diagnose-busy` resolver. Sourced at file
level so `zfsdelfs` can tear down VM zvol LUNs before destroying them,
`zfs-send-receive` can rebuild them after a successful `zfs receive`, and
the busy resolver can unplug a leftover export and reach the VM configs.
The library also holds the pool-resident `zfsutilities` dataset helpers:
`newest_iscsi_state_map` reads the state map, and `state_dataset_mount` /
`state_dataset_finish` open and close a `<pool>/zfsutilities` dataset for
the writers (`export-iscsi-state`, `backup-settings`).

```bash
source_helper iscsi-lib.sh
```

**Arguments:** none.

**Globals:**

| Variable                    | Role                                                              |
| --------------------------- | ----------------------------------------------------------------- |
| `iscsi_teardown`            | Associative array recording torn-down LUNs for later rebuild.     |
| `ISCSI_MANIFEST`            | Path to expected-backstores manifest (default `/etc/rtslib-fb-target/expected-backstores.txt`). |
| `ISCSI_ENCRYPTED_CONF`      | Path to encrypted-LUNs config (default `/etc/zfsutilities/iscsi-encrypted-luns.conf`). |
| `_state_ds_mnt`             | Mountpoint of the dataset `state_dataset_mount` opened last (empty on refusal). |

**Functions:**

| Function                          | Purpose                                                        |
| --------------------------------- | -------------------------------------------------------------- |
| `iscsi_teardown_zvol(<dataset>)`  | Remove targetcli LUN/backstore for `vm-<N>-disk-<N>` zvols; record teardown. |
| `iscsi_rebuild_torn_down()`       | Rebuild all recorded LUNs after a `zfs receive` or a rename, at their original LUN indexes; waits on `$ZFSUTILITIES_ZVOL_DEV_PREFIX` for each device. |
| `manifest_remove_backstore()`     | Remove a backstore from the expected-backstores manifest.      |
| `manifest_add_backstore()`        | Add a backstore to the expected-backstores manifest.           |
| `encrypted_conf_remove_backstore()` | Remove a backstore from the encrypted-LUNs config.           |
| `encrypted_conf_add_backstore()`  | Add a backstore to the encrypted-LUNs config.                  |
| `iscsi_unplug_export(<target>, <lun>, <backstore>, [<dataset>])` | Remove one LUN mapping + backstore + its manifest/encrypted-conf entries (shared by `iscsi_teardown_zvol` and the busy resolver); records `iscsi_teardown` only when a dataset rides it |
| `vm_config_remove_disk_key(<vmid>, <key>)` | Remove one disk key from a VM's config on the compute host (`qm set --delete`) |
| `vm_shutdown_wait(<vmid>, [<timeout>])` | Clean-shutdown a VM over ssh and poll until stopped; never force-stops |
| `state_dataset_mount(<pool>, [nocreate])` | Open `<pool>/zfsutilities` for a pool-resident write or read and leave its mountpoint in `_state_ds_mnt`: take the dataset's write lock without waiting, create the dataset on first use (never with `nocreate`), mount it for this run when it is not mounted, and verify the mountpoint path leads to the dataset itself. Any refusal is one message naming the pool; returns 1 with `_state_ds_mnt` empty. Call it directly, never inside a command substitution. |
| `state_dataset_finish()` | Close every dataset this process opened through `state_dataset_mount`: unmount the ones it mounted (never while a mount sits beneath them) and remove a mountpoint directory the mount had to create (`zfs unmount` leaves it), then release the locks. The normal end of every pool-resident operation and the EXIT-trap backstop for an abnormal one. |
| `newest_iscsi_state_map()` | Locate the newest pool-resident state map across the online pools |

**Called modules:**

| Module       | Purpose                       |
| ------------ | ----------------------------- |
| `bashinit`   | Logging and script resolution |
| `node-lib.sh` | Host/mode resolution          |

`state_dataset_mount` also needs the lock manager in the caller's shell
(`source_helper zfslockmanager`); it refuses every pool when that is not
loaded. The caller loads it — this library does not, because it is also
sourced where no lock manager exists.

**Data structures consumed / produced:**

| Structure      | Role                                         | Reference                                                                            |
| -------------- | -------------------------------------------- | ------------------------------------------------------------------------------------ |
| `iscsi_teardown` | Records torn-down LUNs so callers can rebuild them | [iscsi_teardown](../developer-guide/data-structures.md#iscsi_teardown-associative-array) |

**Return codes:** function-specific.

---

### `node-lib.sh`

Helper library for scripts that may run in single-node or two-node mode.
Sources the node configuration file, exposes lowercase working copies of the
configuration variables, and provides mode-check, pool, remote-execution, and
clone helpers.

```bash
NODE_LIB="${NODE_LIB:-$(find_zfsutility_script node-lib.sh)}"
source "$NODE_LIB"
```

**Arguments:** none.

**Globals / variables exposed:**

| Variable        | Role                                                            |
| --------------- | --------------------------------------------------------------- |
| `node_mode`     | `"single-node"` or `"two-node"` (from `NODE_MODE`).             |
| `this_host`     | Short hostname of the current machine.                          |
| `storage_host`  | Short hostname of the storage host.                             |
| `compute_host`  | Short hostname of the compute host.                             |
| `storage_ip`    | iSCSI portal IP on the storage network (two-node only).         |
| `iqn_prefix`    | iSCSI target IQN prefix (two-node only).                        |
| `pool_target`   | Associative array copy of `POOL_TARGET` (two-node only).        |

**Functions:**

| Function                          | Purpose                                                              |
| --------------------------------- | -------------------------------------------------------------------- |
| `is_single_node()`                | Returns 0 in single-node mode.                                       |
| `is_two_node()`                   | Returns 0 in two-node mode.                                          |
| `pool_to_target(<pool>)`          | Echo the full IQN for a pool (two-node only).                        |
| `pool_list()`                     | Echo valid pool names (two-node only).                               |
| `is_known_pool(<pool>)`           | Return 0 if pool is in `POOL_TARGET` (two-node only).                |
| `remote_zfsutilities_bin(<host>)` | Resolve the active version's `bin/` directory on a remote host.      |
| `remote_zfsutility_script(<host>, <name>)` | Combine the above with `find_zfsutility_script` semantics. |
| `on_storage(<args...>)`           | Run a stdin payload on the storage host — locally in a subshell when invoked there, else over `ssh bash -s` (forwards `transfer_rate_limit`). |
| `on_compute(<args...>)`           | Mirror of `on_storage` for the compute host.                         |
| `node_ssh_bash_s([-o option]..., root@<host>, [env NAME=value...], bash, -s, [<args>...])` | Run a stdin payload on a host in the shape of a raw `ssh … bash -s` here-document, shipped with a run tag. Returns the payload's exit status, or `8` for any other command line. |
| `node_reap_remote_run(<host>, <run_id>)` | Stop every process of run `<run_id>` on `<host>`: TERM, then KILL after `ZFSU_REAP_GRACE` seconds (default 10). Prints how many processes it stopped. |
| `path_under_mount(<mount>,<path>)` | Join a path under a mountpoint without doubling the slash (absolute suffix, trailing-slash mount). |
| `gen_mac()`                       | Generate a Proxmox-compatible MAC address.                           |
| `get_json_archive_path()`         | Read `archive_path` from the JSON config file.                       |
| `get_json_archive_rate_limit()`   | Read `archive_rate_limit` (a rate value, empty = unlimited).      |
| `save_json_config_key(<key>,<val>)` | Write one JSON-config key (empty value removes it).                |

**Interrupts of shipped payloads.** `on_storage`, `on_compute` and
`node_ssh_bash_s` give each payload they ship a run tag (`ZFSU_RUN_ID`), so
an interrupt of the sending script stops the payload on the node:

- The script's exit cleanup stops the run when the script dies while the run
  is still marked active. A run whose ssh came back clears the mark.
- A payload shipped from a subshell (a command substitution or a background
  subshell) is watched by a detached process. Bash does not run a subshell's
  exit trap on every hangup, so the subshell cannot be the one to act.
- A local ssh client that was killed stops the run at once: a killed client
  leaves its payload running on the node.

`node_ssh_bash_s` spools the here-document to a file first and sends it
through the same path. Leading `-o` words go to ssh, and `NAME=value` words
(including an `env` word before them) become environment assignments in
front of the remote command.

See [Two-Node Configuration](../developer-guide/two-node-config.md#helper-library-node-libsh)
for the full configuration reference.

**Called modules:**

| Module       | Purpose                                |
| ------------ | -------------------------------------- |
| `bashinit`   | Logging, `find_zfsutility_script`      |
| `paths.sh`   | FHS-aligned path variables             |

**Data structures consumed / produced:**

| Structure     | Role                                                      | Reference                                                                                            |
| ------------- | --------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `POOL_TARGET` | Used to populate the local `pool_target` copy (two-node). | [POOL_TARGET](../developer-guide/data-structures.md#pool_target-associative-array)                   |
| Node config   | Single-node vs two-node detection and host resolution.    | [Node config](../developer-guide/data-structures.md#node-configuration-file-etczfsutilitiesnodeconf) |

**Return codes:** none (sourced module); fatal if the node configuration is missing.

---

### `archive-engine.sh`

Shared archive/restore transfer engine for
[`archive-vm`](commands.md#archive-vm) and
[`unarchive-vm`](commands.md#unarchive-vm). Sourced by both scripts on the
compute host AND by their two-node SSH helpers on the storage host, so both
node modes run literally the same transfer logic.

```bash
ARCHIVE_ENGINE_LIB="${ARCHIVE_ENGINE_LIB:-$(find_zfsutility_script archive-engine.sh)}"
source "$ARCHIVE_ENGINE_LIB"
```

**Volblocksize policy:** volblocksize is creation-only and always travels
inside a zfs send stream; overriding it at receive time is refused by current
OpenZFS userland (verified empirically on 2.2.2 and 2.4.4-pve1) and is
meaningless for raw streams. Reblocking therefore only happens by creating the
destination zvol with the target volblocksize and device-copying onto it:
unencrypted zvols are archived at `volblocksize=1M` by device copy (the
source is hashed in flight — the copy stream is teed to a background
`sha256sum` through a fifo, so the source device is read exactly once — and
the destination is read back after the copy and compared against that
digest; `snapdev=visible` for the snapshot device, rolled back on failure);
encrypted zvols use raw `send -cw` received
as-is (a device copy would read plaintext). Restores branch on the archive's
recorded `METHOD=copy|raw` marker; unmarked legacy archives restore via raw
send/receive.

**Pacing:** every data movement — device copy, hash verification, raw
send/receive — runs at the run's effective rate: the minimum of the
prompted `$transfer_rate_limit` and every per-enclosure cap of the source
and destination pools, resolved once per archived/restored zvol through
[`enclosure_rate.py`](#enclosure_ratepy) (an enclosure cap applies even
when no rate was prompted). Resolver failures fail open with a loud WARN
and the prompted rate; a rate with the pacer itself missing stays a loud
FATAL (a paced run never silently runs unlimited).

**Progress:** every data movement can draw a live one-line progress display
(bar, percent, elapsed, ETA, rate, bytes) through a display-only `pv`
stage — the same law as `transfer-lib.sh`'s `transfer_pv_args`: natural
in-place display when stderr is a terminal, forced output (`-f`) when a
capturing parent set `ZFSUTILITIES_LOG_INHERIT=Y`, and no stage otherwise.
`pv` writes to stderr only, never through `log_msg`, so progress never
grows the session log. The invoking script sets `$archive_progress_mode`
(`tty`|`force`|empty) once from its own stderr and carries it across
two-node ssh hops as an `on_storage` payload argument (the remote engine's
stderr is a pipe and cannot test the operator's terminal). A missing `pv`
binary or an unrecognized mode silently drops the display; progress never
fails a transfer.

**Functions:**

| Function                          | Purpose                                                              |
| --------------------------------- | -------------------------------------------------------------------- |
| `archive_dev_wait(<dev>)`         | Bounded wait for a `/dev/zvol` node to settle (udev).                |
| `archive_ask_rate()`              | Prompt for this run's transfer rate limit and set `$transfer_rate_limit`. Enter accepts the saved default (the `archive_rate_limit` rate, or unlimited); `none`/`unlimited` runs unlimited; every answer becomes the saved default and unlimited removes the key. Returns 1 on an invalid answer, a failed read, or a failed save (callers exit). |
| `archive_pv_args([<total>])`      | Build the display-only pv option array from `$archive_progress_mode`; empty = no stage. |
| `archive_copy_devices(<src>, <dst>, <var>, [<total>])` | Device copy that hashes the source in flight (`tee`→fifo→background `sha256sum`); stores the digest in `<var>`; pacer-read or plain-dd reader; optional `<total>` arms the progress display; failures are SIGPIPE-contained by pipefail. |
| `archive_hash_verify(<src>, <dst>, <expected>, [<total>])` | Read back the destination and compare its sha256 against the in-flight source hash; FATAL on mismatch; optional `<total>` arms the progress display. |
| `archive_create_parents(<parent>, <var>)` | Create the parent chain only if absent; sets `<var>` to the shallowest created level for exact rollback. |
| `archive_rollback_created(...)`   | Destroy exactly the datasets this run created.                       |
| `archive_one_zvol(...)`           | Archive one zvol (copy or raw per encryption); writes the `.original_volblocksize` and `METHOD=` sidecar lines. |
| `archive_resolver()`               | Resolve `lib/enclosure_rate.py` once into `_archive_resolver` (`$ZFSUTILITIES_ENCLOSURE_RATE` overrides). |
| `archive_resolve_rate(<src>, <dst>, <rate>)` | Effective rate = min(`<rate>`, enclosure caps of both pools); fail-open WARN prints `<rate>` unchanged on any resolver failure. |
| `archive_method_of(<file>)`       | Read the `METHOD=` marker (defaults to `raw` for legacy archives).   |
| `archive_size_bytes(<value>)`     | Parse a zfs human size (`10G`, `1.50M`, digits) into bytes; `-1` when unparseable. |
| `archive_size_human(<bytes>)`     | Inverse of the parser: zfs-style human size with one trimmed decimal. |
| `archive_list_vms(<base>, <mount>, <confdir>)` | Read-only `--list` listing: groups archived zvols by vmid and prints name, disks, sizes, and `RESTORED_AS` state. |
| `unarchive_one_zvol(...)`         | Restore one archived zvol per its method.                            |
| `unarchive_rollback_created(...)` | Restore-side mirror of the rollback helper.                          |

**Test hooks:** `ARCHIVE_VM_TEST_NO_ROOT` / `UNARCHIVE_VM_TEST_NO_ROOT` also
skip the device-node wait (the harnesses have no `/dev/zvol` tree).

**Called modules:**

| Module       | Purpose                       |
| ------------ | ----------------------------- |
| `bashinit`   | `log_msg` and `append_exit_trap` (snapdev kill-safety revert) |

**Return codes:** `archive_one_zvol` / `unarchive_one_zvol` return 0 on
success and 1 after logging the failure reason; callers decide the exit.

---

### `transfer-lib.sh`

Shared ZFS send/receive transfer helpers used by
[`zfs-send-receive`](modules.md#zfs-send-receive),
[`zfs-migrate-send`](commands.md#zfs-migrate-send), and
[`clone-vm`](two-node.md#clone-vm-both)'s copy steps, so the production
backup path, the Migrate Pool copy steps, and VM clones share one
implementation of resumable, rate-limited, `pv`-instrumented transfers.
Every `transfer_do` resolves its effective rate first — the minimum of the
caller's `$transfer_rate_limit` and every per-enclosure cap of the pools
named by its send/receive targets (see [`enclosure_rate.py`](#enclosure_ratepy));
an enclosure cap applies even with no activity limit, so transfers that
never prompted for a rate are capped too. Rate limiting is a separate
`lib/pace_stream.py` pipeline stage; `pv` only displays progress.

```bash
source_helper transfer-lib.sh
```

**Functions:**

| Function                                                                                     | Purpose                                                                                                  |
| -------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| `transfer_abort_resume_token <dest>`                                                         | `zfs receive -A <dest>` (dry-run aware; a failed discard returns the ZFS exit status with its error on stderr, and the token stays) |
| `transfer_resume_token_stale <errtext>`                                                      | Classify known stale resume-token errors, from the token dry-run or from a resumed receive's refusal    |
| `transfer_refused_by_live_receive <errtext>`                                                | Classify a resumed receive that refused to start because a receive still owns the destination (the kernel's busy answer from the resume begin check) |
| `transfer_refused_unusable_token <errtext>`                                                 | Classify a resumed receive that refused to start because its saved partial state is stale or corrupt     |
| `transfer_validate_resume_token <token>`                                                     | `zfs send -nP -t <token>`; prints remaining bytes, or the error text with rc 1                           |
| `transfer_pv_args <datatosend> <use_pv>`                                                     | Build the pv progress-argument array into `transfer_pv_args` (tty / `ZFSUTILITIES_LOG_INHERIT`)          |
| `transfer_resolver`                                                                           | Resolve `lib/enclosure_rate.py` once into `_transfer_resolver` (`$ZFSUTILITIES_ENCLOSURE_RATE` overrides)  |
| `transfer_resolve_rate <rate> <pool-or-dataset>...`                                           | Effective rate = min(`<rate>`, every enclosure cap of the pools named); fail-open WARN, prints the activity rate unchanged on any resolver failure |
| `transfer_pace_args <send_target> <recv_target>`                                              | Build the pacer stage into `transfer_pace_args` at the resolved effective rate (empty = no stage, byte-identical to the unpaced pipeline) |
| `transfer_live_receive_processes`                                                            | The process table read behind the live-receive probe (`ps -eo pid=,etimes=,args=`); tests stub it        |
| `transfer_live_receives <dest>`                                                              | Receive processes whose last argument is exactly `<dest>`: one `<pid> <seconds running> <command line>` line each |
| `transfer_receive_is_live <dest>`                                                            | 0 when a receive process is writing `<dest>`, 1 when none is                                           |
| `transfer_live_receive_label <dest>`                                                         | `pid 123 (2h18m): zfs receive -s -u tank/ds` for a log line, one such item per receive; empty when no receive is visible |
| `transfer_wait_live_receive <dest> [wait_s] [poll_s]`                                        | Wait for the receives writing `<dest>` to end, bounded by a deadline and an iteration cap; 0 = none left, 1 = still running |
| `transfer_do <desc> <sendopts> <recvopts> <use_pv> <datatosend> <send_target> [<recv_target> [<send_target2>]]` | Run `zfs send … \| [pacer] \| [pv] \| zfs receive …` under pipefail (pacer before pv so the displayed rate is the paced rate; optional second send target for incremental sends); logs `FATAL: <desc> failed` on failure, unless `$transfer_stderr_capture_file` is set — then the receive's stderr goes to that file, is replayed once the pipeline has ended, and the caller classifies the failure |
| `transfer_check_space <datatosend> <dest_pool>`                                              | Destination free-space check (10% margin, 1 GiB minimum buffer)                                          |

**Globals:** reads `$transfer_rate_limit` (optional activity rate; the
effective rate is the min of it and the enclosure caps, enforced by
`lib/pace_stream.py`), `$space_check_min_buffer` (optional minimum headroom),
`$resume_live_receive_wait_seconds` and `$resume_live_receive_poll_seconds`
(bound `transfer_wait_live_receive`; 120 and 5), and
`$ZFSUTILITIES_ENCLOSURE_RATE` (resolver location override); honors the
caller's `$dryrun` for token aborts. `$transfer_stderr_capture_file` is set
and cleared by the callers: while it names a file, `transfer_do` runs in
caller-classifies mode.

**Called modules:** `bashinit`.

---

### `property-manifest-lib.sh`

Property manifests for backup fidelity: after a dataset's backup transfer
completes, capture records its locally-set properties next to the backup
copy; after a restore, replay re-applies them with `zfs set` so the
restored datasets wear the source's settings instead of inherited
defaults. Capture is used by [`zfs-send-receive`](modules.md#zfs-send-receive)'s
post-transfer hook (`$property_manifest`, default `'Y'`); replay is used by
[`zfsreplayprops`](commands.md#zfsreplayprops) (shared by `zfsrestore`, the
GUI restore payload, and `zfsrestoresendstream`'s `.props` siblings). The
transfer streams stay property-less (`-cw`) by design — the manifest is the
only property carrier.

The store is one small dataset per backup root
(`<destfs>/<source pool>/zfsutilities-manifests`), mounted only while a job
reads or writes it. Its mount is shared: a job that finds the store mounted
uses it and leaves it to the job that mounted it. Every read, every write
and every unmount of the store therefore happens under the store's write
lock — the lock discipline of every other mutation — so one job's unmount
can never take the mount away from another job mid-write or mid-read.

```bash
source_helper property-manifest-lib.sh
```

**Functions:**

| Function                                                             | Purpose                                                                                                                                                                                    |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `propmanifest_dataset <destfs> <fs>`                                 | Derive the manifest dataset `<destfs>/<source pool>/zfsutilities-manifests` (pure string work, safe in dry-run)                                                                            |
| `propmanifest_excluded <property>`                                   | True for properties excluded from manifests: `encryption`, `keyformat`, `pbkdf2iters`, `keystatus`, `encryptionroot`, `volblocksize` (raw stream carries them or unsettable post-create; `keylocation` is kept) |
| `propmanifest_escape <dataset>`                                      | `/` → `%2F` escaping for manifest file names                                                                                                                                               |
| `propmanifest_ensure_dataset <manifest-ds>`                          | Create the manifest dataset once per run (`zfs create -pu -o readonly=off` — protection flags are never inherited); a refusal WARNs and latches a run-level skip (fail open)                                                                       |
| `propmanifest_props <fs>`                                            | Sorted `property=value` lines of `zfs get -s local all` minus the exclusion set (user properties ride free); rc 1 only when the `zfs get` itself fails                                     |
| `propmanifest_mount <manifest-ds>`                                   | Mount-on-demand; sets `$_propmanifest_mnt` (empty on failure); arms the EXIT-trap unmount backstop when it mounts. The caller holds the store's write lock and keeps it while it uses the mount |
| `propmanifest_snapshot <manifest-ds> <snapname>`                     | Idempotent snapshot of the manifest dataset under the same generation snapname — snapshot retention prunes it in lockstep (pool-mode cleanup enumerates the store; the GUI backup prune step names it explicitly)                                                                 |
| `propmanifest_prune_files <manifest-ds>`                             | Delete manifest files whose generation snapshot no longer exists on the store (a file outliving its snapshot is dead weight — replay's fallback only ever wants the newest file); runs under the caller's write lock, mounted/unmounted via the lib's bookkeeping. Dry-run aware; WARN-only |
| `propmanifest_capture <fs> <destfs> <snapname>`                      | The whole capture under a write lock on the manifest dataset: ensure → clear an inherited `readonly` guard → mount → write (tmp+rename, sha256 header, WARN names the reason on failure) → lockstep snapshot. Dry-run aware; every failure WARNs and returns 0     |
| `propmanifest_finish [nowait]`                                       | Put away the store this library mounted, under the store's write lock (a refused lock leaves the mount for the EXIT trap); `nowait` is that trap's form — it asks for the lock once and never waits |
| `propmanifest_store_of <backup-copy-fs>`                             | Derive `<manifest-ds> <lookup-key>` from a backup copy's first two components (the mirrored-chain shape); rc 1 when the name has fewer than two components                               |
| `propmanifest_store_candidates <backup-copy-fs>`                     | Same derivation as a candidate list, deepest backup-root depth first: the offsite-hop shape (`<offsite>/<root>/<pool>/...`) before the direct backup root; rc 1 when the name has fewer than two components |
| `propmanifest_newest_file <prefix@>`                                 | Newest manifest file for one dataset by byte order (UTC-canonical generation names sort chronologically); empty when none                                                                 |
| `propmanifest_parse <file> <expected-ds-or-empty>`                   | Pure parse + verify: header version, dataset field, body sha256. Prints the verified body; rc 0 ok / 1 unreadable / 2 unknown version / 3 dataset mismatch / 4 checksum mismatch          |
| `propmanifest_apply_body <body> <dest>`                              | `zfs set` per property with per-property skip+WARN; `keylocation=file://…` additionally triggers a best-effort non-interactive `zfs load-key` (other locations are never loaded). `$propmanifest_skip_keylocation='Y'` (set by the GUI restore payload when receiving as encrypted) skips the captured `keylocation` with a WARN — those datasets wear the restore key |
| `propmanifest_apply_file <file> <dest>`                              | Verify + apply a directly-given manifest file (`.props` siblings) under a write lock on the destination; WARN-only                                        |
| `propmanifest_release_other_store <manifest-ds>`                     | Put away the store an earlier use mounted when it is not `<manifest-ds>` (one store stays mounted per process); runs before the new store is locked, so no process holds two store locks   |
| `propmanifest_replay_from_store <backup-copy-fs> <dest-fs> <manifest-ds> <key>` | One store's lookup and verify under the store's write lock (released before the properties are applied); when that lock could not be had, the lock manager's own code: 1 (the wait was aborted on a conflict) or 2 (the operator chose to skip) |
| `propmanifest_replay <backup-copy-fs> <dest-fs>`                     | The whole replay under a write lock on the destination: store candidates (deepest existing first) → exact-generation lookup (backup copy's newest snapshot) with newest-available fallback → verify → apply, each store read under the store's own write lock. Dry-run aware; every failure WARNs and returns 0 |

**Globals:** reads the caller's `$dryrun` (dry-run logs and touches
nothing) and `$zfslock_id` set by the lock manager; latches run state in
`$_propmanifest_ok` / `$_propmanifest_skip` / `$_propmanifest_mounted` /
`$_propmanifest_mnt`.

**Called modules:** `bashinit`; requires the caller to have sourced
`zfslockmanager` (probed with `declare -f`; without it capture WARNs and
skips — fail open).

---

### `pace_stream.py`

Transfer-rate pacer used by `archive-engine.sh` and `transfer-lib.sh`
(and, through the pacer stage `bin/zfsrestoresendstream` and `bin/zfsreadthru`
insert into their pipelines) wherever an effective rate is active — the
activity limit `$transfer_rate_limit`, an enclosure cap, or their minimum.
`rsync-paced-rsh` places it in both directions of a limited rsync transport.
Copies stdin (or a file argument) to stdout on deadline arithmetic with a
pacing chunk of rate/25 (clamped to 64 KiB – 16 MiB): each read is charged
its own byte count, small overheads are absorbed by the next read's sleep,
and a deficit larger than two chunk budgets is **forfeited** — a stalled
pipeline (ZFS txg flush, dirty-data throttle, a slow consumer) extends the
transfer instead of buying a later burst, which is all `pv -L`'s long-run
average ever guaranteed. The stream never runs ahead of the rate by more
than two chunks. A dead downstream consumer kills the pacer via SIGPIPE
(exit 141) so `pipefail` pipelines fail loudly. Rate grammar: digits plus
an optional K/M/G/T/P/E suffix (optional `i`/`b`), 1024-based.

The pacer is a transparent relay. Each read asks for at most 64 KiB — one
Linux pipe buffer — and forwards what has arrived as soon as it arrives, so
a request/response stream is never held back to fill a chunk. A lead shorter
than 5 ms is carried into the next sleep rather than slept away, which keeps
the burst bound at two chunks for every rate below about 6 GiB/s.

The pacer waits out a non-blocking descriptor instead of failing. rsync
starts its remote shell with a non-blocking stdout, and `rsync-paced-rsh`
hands that stdout to the pacer that drains the transport. When the receiving
rsync pauses — it is busy with the filesystem — the pacer's next write would
block. The pacer waits for room and resumes where it stopped; only a real
end of stream ends the copy. The wait is bounded: a descriptor that stays
silent for an hour (`PACE_STREAM_MAX_IDLE_SECONDS`) fails the pacer with a
`pace_stream:` line, so a peer that neither sends nor closes never hangs
the step.

The command line is `pace_stream.py <rate> [--] [file]` and nothing else:
any further word is a usage error (exit 2). The pacer is a filter, never a
command prefix, so in a pipeline it stands as its own segment —
`send | pacer | receive`. Words of the next stage must not follow it on
the same segment.

---

### `rsync-paced-rsh`

rsync's remote shell with the pacer spliced into both directions of the
transport. A limited rsync step therefore runs at the pacer's hard cap —
never above the rate by more than two chunks, and a stall never buys a burst
— where rsync's own `--bwlimit` keeps only an average.
`command_builders.build_rsync_command` starts it through `--rsh` in place of
`ssh` (see [python-modules](python-modules.md)); nobody types it by hand.

```bash
rsync-paced-rsh [--local] <rate> <host> <remote command...>
```

`<rate>` is the pacer-grammar rate for each direction and `<host>` the `ssh`
destination. `--local` runs `<remote command>` on this host instead of over
`ssh`: a local copy has no transport hook otherwise, and rsync protects
"remote" arguments with backslashes, which a remote login shell strips, so
the command runs through a shell here too.

Two pacers run as side processes — one feeds the transport's stdin, the
other drains its stdout — and the transport then replaces the helper
(`exec`). rsync waits for its remote-shell child to exit, so a helper that
waited on the stdin-side pacer would deadlock at teardown: that pacer waits
for rsync to close the pipe. For a pull the data arrives on this host's side
of the connection, so nothing has to exist on the remote host.

rsync starts its remote shell with a non-blocking stdout, and the pacer that
drains the transport inherits it. The pacer waits out a would-block (see
[`pace_stream.py`](#pace_streampy)).

Exit codes: the transport's own (an `ssh` failure is 255; the remote rsync's
code reaches the local rsync through the protocol); 2 on misuse or when
`pace_stream.py` is not found beside the helper, before any byte moves. The
helper does not source `bashinit` — a directly executed script would open
its own session log for every rsync step — and speaks only on misuse, to
stderr, the way the pacer does. A limited step whose shape needs the helper
is skipped with a WARN when it is not installed: it never runs silently
unlimited.

---

### `enclosure_rate.py`

Per-enclosure transfer-rate resolver — the single min() of rate governance.
One transfer's effective rate is the minimum of the caller's per-activity
rate limit and every configured cap of every enclosure touched by the
source or destination pool; lower wins, because an enclosure may hold disks
of several pools and a pool may span several enclosures.

```bash
enclosure_rate.py [--min-with <rate>] <pool-or-dataset>...
```

Each argument names a pool or dataset (pool = first path component; a
snapshot suffix is ignored). Prints the effective rate — the winning
value's original string; empty output means unlimited. Exit codes: 0
success (including empty output), 2 usage error, 1 resolver failure —
bash callers fail open on any nonzero exit (loud WARN, run at their own
activity limit), never blocking a transfer on an enclosure-scan hiccup.
Python callers share the implementation through
`ZfsRepository.effective_transfer_rate` (see
[python-modules](python-modules.md)). The rate grammar and comparison are
the pacer's (`pace_stream.parse_rate`), so the grammar cannot drift; caps
live in the config's `enclosures` section (see
[data-structures](../developer-guide/data-structures.md#enclosures-object)).
`$ZFSUTILITIES_ENCLOSURE_RATE` overrides the helper's location for tests
and unusual deployments.

**Consumers:** `lib/transfer-lib.sh` (every `transfer_do` resolves from its
send/receive targets), `lib/archive-engine.sh` (once per archived/restored
zvol), `bin/zfsrestoresendstream` and `bin/zfsreadthru` (pacer stages), and
the GUI through the repository seam.

### `upgrade-lib.sh`

Shared library for [deploy-version](commands.md#deploy-version) and
[upgrade-zfsutilities](commands.md#upgrade-zfsutilities). Deliberately
bashinit-free (pure bash + coreutils + curl) so the same file can be
sourced locally or piped to a remote deployment target and executed there:

```bash
ssh root@host bash -s -- __scan /usr/local/lib/zfsutilities < lib/upgrade-lib.sh
```

Sourced by deploy-version (`source_helper upgrade-lib.sh`) for
`MANIFEST.sha256` recording, deploy-target enumeration, and ssh
control-socket resolution; sourced by upgrade-zfsutilities for the same
plus change classification, pristine-release fetching, and salvaging.
Remote driver modes (`__scan`, `__salvage`) are selected by a
`__`-prefixed first argument, which local callers never pass. Key
functions: `upgrade_lib_hash_tree` (sorted `<sha256>  <path>` listing with
the exclusion set: `docs/site/`, `__pycache__/`, `*.pyc`, `.nfs*`,
manifests), `upgrade_lib_write_manifest` / `upgrade_lib_classify`
(MOD/ADD/DEL), `upgrade_lib_resolve_deploy_conf` /
`upgrade_lib_group_lines` / `upgrade_lib_legacy_hosts` (the single
enumeration used by both deploy-version and upgrade-zfsutilities), and
`upgrade_lib_salvage_files` (archive to
`salvaged-changes/<version>/<timestamp>/` with a provenance README).

### `zfsconfig`

Sourceable helper that reads from and writes to the shared JSON config at
`/var/lib/zfsutilities/config.json`. This is the bash-side counterpart to the
GUI's Python config modules (`config_core.py` and `feature_config.py`); they
share the same file.

No `jq` dependency — the helper uses inline `python3` heredocs so it works
anywhere Python 3 is available. Results are cached in environment variables
within one bash process, so repeated calls don't re-spawn Python. Call
`zfsconfig_invalidate` to force a re-read if the config file has been
changed externally.

```bash
source_helper zfsconfig

# Pool list
poolarray                                   # fills $zfspoolarray from JSON
zfsconfig_get_pools                         # one pool name per line
# Pool entries may be plain strings or {"name": "...", "offsite_candidate": true}
# objects. String entries are accepted for backward compatibility.

# Offsite candidate pools
zfsconfig_get_offsite_candidates            # one candidate pool name per line

# Checkagainst table
zfsconfig_get_checkagainst                  # "<source_root> <dest_root> <label> [expect_absent]" per line

# Retention policy (sourceable bash fragment)
eval "$(zfsconfig_get_retention threeamigos)"
# now $bktname[i], $bktretain[i], $minage[i] are set

# Force re-read after external modification
zfsconfig_invalidate
```

**Functions and their arguments:**

| Function                           | Arguments | Description                                                                                                                         |
| ---------------------------------- | --------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `zfsconfig_get_pools`              | —         | Print one pool name per line from `config.pools`. Accepts string entries or `{"name", "offsite_candidate"}` objects                 |
| `zfsconfig_get_offsite_candidates` | —         | Print one offsite-candidate pool name per line (pools with `offsite_candidate: true`)                                               |
| `zfsconfig_get_checkagainst`       | —         | Print entries: `<source_root> <dest_root> <label> [expect_absent]` (the JSON `comment` field is not emitted)                        |
| `zfsconfig_get_retention`          | `<pool>`  | Emit `bktname[i]/bktretain[i]/minage[i]` fragment for `<pool>`. Resolution order: pool entry, then `<offsite>` when `<pool>` is an offsite candidate, then `default`, then legacy `zfsretainpol-<pool>` file |
| `zfsconfig_invalidate`             | —         | Drop the in-shell cache                                                                                                             |
| `poolarray`                        | —         | Fills `$zfspoolarray` from `config.pools`                                                                                           |

**Globals:**

| Variable                | Role                                                               | Reference                                                               |
| ----------------------- | ------------------------------------------------------------------ | ----------------------------------------------------------------------- |
| `$ZFSCONFIG_PATH`       | Override config path (default `/var/lib/zfsutilities/config.json`) | [Infrastructure](../developer-guide/global-variables.md#infrastructure) |
| `$ZFSCONFIG_LEGACY_DIR` | Directory searched for legacy `zfsretainpol-*` files               | [Infrastructure](../developer-guide/global-variables.md#infrastructure) |

**Data structures produced:**

| Structure                                                                                     | Reference                                                                                                 |
| --------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `$zfspoolarray`                                                                               | [Data Structures](../developer-guide/data-structures.md#zfspoolarray)                                     |
| Retention arrays (`$bktname`, `$bktretain`, `$minage`)                                        | [Data Structures](../developer-guide/data-structures.md#retention-policy-arrays-bktname-bktretain-minage) |
| [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson) | All reads/writes target this file                                                                         |

**Called modules:** none. `zfsconfig` uses inline `python3` heredocs rather than
sourcing other project modules.

---

### `zfsbuildfsarray`

Builds a filtered list of ZFS datasets into `$fsarray`. The primary filtering
mechanism used throughout the codebase.

```bash
source_helper zfsbuildfsarray
buildfsarray <root-dataset>
# $fsarray now contains matching datasets
```

**Arguments:**

| Argument | Description                                                                         |
| -------- | ----------------------------------------------------------------------------------- |
| `$1`     | Root dataset to list (required). Overrides `$sourcefs` if set                       |
| `$2`     | `bottomup` to sort descending (equivalent to `$bottomup='Y'`)                       |
| `$3`     | `pool` = list pools rather than datasets (equivalent to `$buildfsarraytype='pool'`) |

**Filtering variables** (set before calling):

| Variable            | Description                                                                                                                                                              | Reference                                                                          |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------- |
| `$depth`            | Limit recursion depth (`0` = root only, `1` = one level, `""` = unlimited)                                                                                               | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$buildfsarraytype` | Dataset types to list (default `filesystem,volume`)                                                                                                                      | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$sortby`           | ZFS property to sort by (default `name`; `creation` for chronological)                                                                                                   | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$bottomup`         | `'Y'` for descending sort                                                                                                                                                | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$includes`         | Bash list of substrings datasets must contain to be kept (prefix `=` for exact match) E.g., \$includes=("string1", "string2")  If not specified, everything is included. | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$excludes`         | Substrings that cause datasets to be dropped (prefix `=` for exact match). E.g., \$excludes=("string1", "string2")  If not specified, nothing is excluded.               | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$startwith`        | Trim the front until the first match. Aborts if no match                                                                                                                 | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$endwith`          | Trim the back after the first match. Aborts if no match                                                                                                                  | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |

**Filter sequence** (applied in this order):

1. Initial list from `zfs list -r` on `<root-dataset>`, constrained by
   `$depth`, typed by `$buildfsarraytype`, and sorted by `$sortby`
   (ascending unless `$bottomup='Y'`).
2. `$includes` — keep only datasets matching at least one include entry.
3. `$excludes` — drop datasets matching any exclude entry.
4. `$startwith` — trim the front until the first match (the match is kept).
5. `$endwith` — trim the back after the first match (the match is kept).

**Data structures produced:**

| Structure                                                                              | Reference                                     |
| -------------------------------------------------------------------------------------- | --------------------------------------------- |
| [`$fsarray` / `$fsarraylen`](../developer-guide/data-structures.md#fsarray-fsarraylen) | Filtered dataset list (persists after return) |

**Called modules:**

| Module       | Purpose in this entry                           |
| ------------ | ----------------------------------------------- |
| `bashinit`   | Logging and `$mydir` initialization             |
| `bashreturn` | Clean non-fatal return for the `pool` list path |

**Data structures consumed:**

| Structure                                                                                                                | Reference                                                                                  |
| ------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------ |
| `$includes`, `$excludes`, `$startwith`, `$endwith`, `$depth`, `$bottomup`, `$buildfsarraytype`, `$sortby`, `$skipclones` | [Selection globals](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |

---

### `zfscheckagainst`

Verifies a snapshot is safe to delete by confirming it is not the last common
snapshot shared with a counterpart dataset. The counterpart is derived from
the **fss table**.

```bash
source_helper zfscheckagainst
checkagainst <snapshot>
```

**Arguments:**

| Argument | Description                                               |
| -------- | --------------------------------------------------------- |
| `$1`     | Snapshot to check (e.g. `pool/dataset@label-date-bucket`) |

**Globals:** none required. Reads the fss table via `zfsconfig_get_checkagainst`.

**Called modules:**

| Module        | Purpose in this entry                           |
| ------------- | ----------------------------------------------- |
| `bashinit`    | Logging and `$mydir` initialization             |
| `zfscommsnap` | Find common snapshots with counterpart datasets |
| `zfsconfig`   | Load the fss table from JSON config             |

**Data structures consumed:**

| Structure                                                                                             | Reference                                |
| ----------------------------------------------------------------------------------------------------- | ---------------------------------------- |
| [fss table](../developer-guide/data-structures.md#fss-table-in-memory-rows-from-zfscheckagainst-json) | Rules for mapping snapshot → counterpart |
| [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson)         | `checkagainst` and `pools` keys          |

#### The fss table

The fss table tells `checkagainst` how to transform a snapshot name into the
counterpart dataset name that must still share a common snapshot with it. It
is loaded from the JSON config's `checkagainst` key via
[`zfsconfig_get_checkagainst`](#zfsconfig). Each runtime entry is a single
line of three or four whitespace-separated fields. An optional `comment` is
stored in the JSON config and shown in the GUI, but it is not emitted by
`zfsconfig_get_checkagainst`:

| Field | Name in code     | Purpose                                                                                                                                                                                                                   |
| ----- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1     | source root      | Source dataset tree this entry applies to. The snapshot being checked must belong to this dataset or one of its descendants. May contain `<offsite>`; expanded per offsite-candidate pool at run-time                     |
| 2     | destination root | Destination dataset tree where the counterpart is expected. The counterpart dataset is built by replacing the source-root prefix of the snapshot's dataset with this value. May contain `<offsite>`; expanded at run-time |
| 3     | label            | Snapshot label to match (`dailybackup`, `offsite`, etc.). Only snapshots carrying this label are checked against this entry                                                                                               |
| 4     | expect_absent    | Printed only for derived manifest-store rows: the counterpart dataset is never expected to exist, so its absence logs at `VERB` instead of `INFO`                                                                          |
| —     | comment          | Optional note stored in JSON / shown in GUI; never emitted by `zfsconfig_get_checkagainst`                                                                                                                                |

**Example fss table:**

```
# Source root          Destination root        Label
threeamigos            fivebays/threeamigos    dailybackup
NVME1                  fivebays/NVME1          dailybackup
temp                   z22tb/temp              dailybackup
temp                   z40tb/temp              offsite
fivebays/threeamigos   threeamigos             dailybackup
<offsite>/temp         temp                    offsite
```

The `<offsite>` token may appear anywhere in the Source root or Destination
root. Each row containing `<offsite>` expands at run-time to one row per
offsite-candidate pool, allowing `zfscheckagainst` to verify offsite
snapshots against their local counterpart.

#### Deriving entries from Backup/Offsite steps

The GUI can generate checkagainst rows automatically from the active
send/receive steps on the Backup and Offsite tabs.

For an active Backup step that sends `threeamigos/proxmox` to
`fivebays/threeamigos/proxmox` with label `dailybackup`, the derivation
produces two rows:

```
threeamigos/proxmox        fivebays/threeamigos/proxmox    dailybackup
fivebays/threeamigos/proxmox threeamigos/proxmox           dailybackup
```

- **Forward row**: the source root is the source dataset and the destination
  root is the actual destination dataset.
- **Reverse row**: the source and destination roots are swapped, so the
  reverse path can also be safety-checked.

A Backup step also derives a **manifest-store row** when its destination
root does not cover the step's property-manifest store. The store sits at the
destination as a sibling of the mapped datasets. When the destination names a
pool, the reverse row covers only the mapped dataset, not the store. The store
row names the source-side counterpart that never exists (the store is created
at the first hop by capture), which resolves to the decisive absent verdict
instead of the no-entry confirm. The row is flagged `expect_absent`, so its
by-design absence is recorded at `VERB` rather than logged at `INFO` on every
prune run. For a step sending `threeamigos/proxmox` to `fivebays`, the store
row is:

```
fivebays/threeamigos/zfsutilities-manifests    threeamigos/zfsutilities-manifests    dailybackup    expect_absent
```

No store row is derived when the reverse row already reaches the store. That
holds for pool-level sources (for example `NVME1` to `fivebays/NVME1`) and
for destinations that name the full mapped path, as in the two-row example
above. Duplicate rows from steps sharing a source pool are collapsed.

For an Offsite step with label `offsite`, the same forward/reverse rules
apply, with no store row (offsite legs carry stores along as ordinary
datasets). If the Destination column contains `<offsite>`, the derived row
keeps the placeholder literal; `zfscheckagainst` expands it to each
offsite-candidate pool at run time.

Derived rows are stored separately in the JSON config under
`checkagainst.backup_derived` and `checkagainst.offsite_derived`. They are
merged with `user_entries` at runtime by `zfsconfig_get_checkagainst`:

1. Active `backup_derived` rows are included if
   `backup_derived_active` is `true`.
2. Active `offsite_derived` rows overlay them by `(source_root, label)`.
3. `user_entries` overlay everything by `(source_root, label)`.
4. A merged row whose exact `(source_root, dest_root, label)` triple matches
   a derived `expect_absent` store row keeps the flag — a manual entry that
   duplicates a store row names the same never-existing counterpart.

Refresh the derived lists manually in the GUI with **Get Entries**. The
`user_entries` list is maintained manually (Add pair / Add row / Remove Row);
rows are never added or re-added automatically.

#### How an entry is used

For a snapshot like `threeamigos/proxmox/vm-101-disk-0@dailybackup-…-d` and
the first entry above:

1. The snapshot's dataset (`threeamigos/proxmox/vm-101-disk-0`) is under the
   source root (`threeamigos`) — entry matches.
2. The snapshot's label (`dailybackup`) matches the entry's label — entry
   applies.
3. Replace the source-root prefix with the destination-root prefix:
   `fivebays/threeamigos/proxmox/vm-101-disk-0`.
4. The counterpart pool is the first segment of the expanded destination
   root (`fivebays`).
5. If the counterpart pool is online, look for a common snapshot between
   the source and the counterpart dataset. If the pool is online but the
   counterpart dataset does not exist, the row counts as absent (see
   below). If offline, fall through to hold-tag verification (below).

Multiple fss entries may match one snapshot. `checkagainst` evaluates every
matching entry and only returns "safe to delete" when all counterparts can
be verified.

#### Hold-tag verification for offline pools (offsite label only)

When a counterpart pool is offline and the snapshot's label is `offsite`,
`checkagainst` scans other `@offsite` snapshots on the same source dataset
for a hold named `offsite-<counterpart_pool>`. If another snapshot carries
that hold, the counterpart received it too — a second common snapshot is
confirmed and deletion is safe (returns 0). If no other snapshot has the
hold, the current snapshot may be the only shared point; deletion is
blocked (returns 6). Non-offsite labels always block when the counterpart
is offline (no holds to check).

#### Absent counterpart datasets (pool online, dataset missing)

A counterpart pool can be online while the counterpart dataset does not
exist. Two common cases: datasets that exist only on the destination (the
property-manifest store is created at the first hop by capture, so the
source pool has no matching dataset), and backups of datasets whose source
was later removed (for example, an archived VM's disks). No incremental
chain can exist through such a row, so the row cannot block deletion. An
absence that is expected — an `expect_absent` store row — is recorded at
`VERB`; a genuine disappearance is reported once per run at `INFO` (repeats
at `VERB`). Either way, if every matched row is absent the verdict is "not
common" (return 4). An absent counterpart never overrides a different row
that is offline or locked — those still block for safety (return 6).

#### Return codes

| Code | Meaning                                                           |
| ---- | ----------------------------------------------------------------- |
| 0    | Safe to delete (includes hold-verified offline counterpart)       |
| 4    | Not common with any counterpart — includes every matched counterpart dataset being absent (missing on an online pool) |
| 5    | No entry in `fss` table matched the snapshot — no check performed; the warning logs once per dataset per run |
| 6    | Counterpart pool offline and no hold tag — blocked for safety     |
| 7    | Last remaining common snapshot — deletion blocked                 |
| 8    | Fatal error                                                       |

---

### `zfscheckrunningvms`

Checks whether any running Proxmox VMs have disks on a given ZFS dataset.
Prevents accidental restores over live VMs.

```bash
source_helper zfscheckrunningvms
checkrunningvms <dataset>
```

**Arguments:**

| Argument | Description      |
| -------- | ---------------- |
| `$1`     | Dataset to check |

**Globals:**

| Variable | Role                                                                                       | Reference |
| -------- | ------------------------------------------------------------------------------------------ | --------- |
| —        | None: `qm`/`pct` are invoked locally; Proxmox tools absence returns `2` (see Return codes) | —         |

**Return codes:**

| Code | Meaning                                            |
| ---- | -------------------------------------------------- |
| 0    | No running VMs found on this dataset               |
| 1    | Running VMs detected — operation blocked           |
| 2    | Proxmox tools not available (`qm`/`pct` not found) |

Uses `qm config` and `pct config` to confirm that running VMs actually have
disks on the target pool (avoids false positives from name-matching alone).

**Called modules:** none (uses external Proxmox tools).

**Data structures consumed / produced:** none.

---

### `zfs-diagnose-busy`

Diagnoses — and, when a human can answer, resolves — a "dataset is busy"
refusal from `zfs destroy`.

```bash
source_helper zfs-diagnose-busy
diagnose_dataset_busy <dataset_or_snapshot> [stderr_from_failed_destroy]
busy_resolve_dataset_busy <dataset_or_snapshot> [stderr_from_failed_destroy]
```

`diagnose_dataset_busy` is report-only: it prints who holds the target and
never acts or prompts. `busy_resolve_dataset_busy` collects the same evidence
and then walks a least-intrusive remedy ladder, asking plain-language
questions — but only when a human can answer (a terminal, or the GUI's
numbered input-hold panel). Unattended callers (cron backups, scheduled
retention, batch `ssh`) automatically get the report instead. Set
`busyassist=N` to force report-only everywhere.

**Evidence collected (authoritative sources; dataset names are birth labels,
never usage truth — the VM link is VM config target+LUN → live LUN map →
backstore → device):**

| Holder                          | Source of truth                                            |
| ------------------------------- | ---------------------------------------------------------- |
| Clone dependents                | `zfs list -o clones` (reported; they refuse with their own error text) |
| Hold tags                       | `zfs holds`, classified: deliberate hold vs `.send-*` cancelled-transfer leftover |
| Running zfs send/receive        | `pgrep -af` lines naming the dataset; `receive_resume_token` |
| Mounted in this namespace       | `mounted=yes`; holders listed as `PID:command` via `fuser -m` |
| Mounted in another namespace    | `/proc/*/mounts` scan (container-held mounts — invisible to `fuser`) |
| Automounted snapshots           | `findmnt` snapshot mounts under `.zfs/snapshot`             |
| Loop device                     | `losetup -j` on the zvol's device and on each snapshot's device (the Datasets page's read-only mounts) |
| iSCSI export                    | Every block backstore's device (`targetcli`, or the configfs `udev_path` tree without it); the zvol is matched by device, any backstore name |
| Referencing VMs                 | `list-vm-disks --gather-vm-info` records (VM\|target:lun\|vmid\|name\|key) plus per-VM run state |

**Remedy ladder (interactive only; every action sits behind one question):**
nothing-found retry offer → transfer wait → leftover export unplug (no VM
affected) → stopped-VM detach + unplug → running-VM menu (unplug now with the
VM running / shut the VM down first, the tool does it and waits / do nothing)
→ hold-tag release (leftovers only) or deferred `zfs destroy -d` → snapshot
automount unmount → loop-device unmount and detach (the volume and
volume-snapshot mounts of the Datasets page; matches mountpoints including
btrfs subvolume and bind mounts, and detaches each loop independently) → namespace mounts reported,
never touched → interrupted
receive abort on explicit confirmation. Product hold tags are never released
automatically; nothing is ever killed.

**Integration:**

| Caller           | When called                                                |
| ---------------- | ---------------------------------------------------------- |
| `zfsdelsnap`     | After `zfs destroy` fails; retries the destroy once on rc 0 |
| `zfsdelfs`       | After `zfs destroy` fails; retries the destroy once on rc 0 |
| `clone-vm`       | After cleanup `zfs destroy` fails; retries once on rc 0    |
| `sever-vm-clone` | After the origin destroy fails; retries once on rc 0       |

**Called modules:** `iscsi-lib.sh` helpers when present in the sourcing
context (`iscsi_unplug_export`, `iscsi_check_vm_running`, `vm_config_remove_disk_key`,
`vm_shutdown_wait`, `iscsi_detect_vm_gather`); every probe degrades quietly
when a helper is absent (for example snapshot-only contexts source no iSCSI
library).

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                                                       |
| ---- | ------------------------------------------------------------- |
| 0    | `diagnose`: completed. `busy_resolve`: resolved — retry the destroy once |
| 1    | `busy_resolve` only: not resolved / declined / remedy completed differently (e.g. deferred destroy) |
| 2    | `busy_resolve` only: report-only (no human reachable)         |

---

### `zfscommsnap`

Finds the most recent (or oldest) common snapshot between a source and
destination dataset. Only snapshots are ever considered — user bookmarks
are tolerated but never enumerated, so a bookmark can never be selected as
the common point or incremental base.

```bash
source_helper zfscommsnap
getcommonsnap <source> <destination> [OLDEST]
```

**Arguments:**

| Argument | Description                                                                                                    |
| -------- | -------------------------------------------------------------------------------------------------------------- |
| `$1`     | Source dataset                                                                                                 |
| `$2`     | Destination dataset                                                                                            |
| `$3`     | `OLDEST` to find oldest common snapshot instead of most recent (equivalent to `$commsnap_mostrecent='OLDEST'`) |

**Globals:**

| Variable                                 | Role                                                 | Reference                                                              |
| ---------------------------------------- | ---------------------------------------------------- | ---------------------------------------------------------------------- |
| `$commsnap_mostrecent`                   | `'OLDEST'` to prefer the oldest common snapshot      | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive) |
| `$label`, `$originlabel`, `$targetlabel` | Restrict the common-snapshot scan to matching labels | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive) |
| `$maxcommsnapperiod`                     | Maximum acceptable age of a common snapshot, in days | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive) |

Sets `$commsnap` to the matching snapshot suffix (without dataset prefix).
Returns non-zero if no common snapshot exists.

**Called modules:**

| Module     | Purpose in this entry               |
| ---------- | ----------------------------------- |
| `bashinit` | Logging and `$mydir` initialization |

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                                                        |
| ---- | -------------------------------------------------------------- |
| 0    | Common snapshot found and is the newest in destination         |
| 4    | No common snapshot found; most recent source snapshot returned |
| 8    | No snapshots on source dataset                                 |
| 16   | Common snapshot found but destination has newer snapshots      |
| 32   | Another common snapshot found (used by `checkagainst`)         |
| 64   | No other common snapshot found (used by `checkagainst`)        |

---

### `zfsdelallholds`

Releases selected holds on a single ZFS snapshot. When no tag patterns are
supplied, all holds are released. When one or more patterns are supplied,
only holds matching at least one pattern are released. Unmatched holds are
reported in `$zfs_delallholds_remaining_tags`.

```bash
source_helper zfsdelallholds
delallholds <snapshot> [hold-tag-pattern...]
```

**Arguments:**

| Argument | Description                                              |
| -------- | -------------------------------------------------------- |
| `$1`     | Snapshot name                                            |
| `$2+`    | Optional tag patterns (e.g. `offsite-*`). Globs allowed. |

**Globals:**

| Variable                          | Description                                              |
| --------------------------------- | -------------------------------------------------------- |
| `$zfs_delallholds_remaining_tags` | Space-separated list of hold tags that were not released |

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                          |
| ---- | -------------------------------- |
| 0    | Holds released (or none existed) |
| 8    | Fatal error releasing a hold     |

---

### `zfsdelallholdssubtree`

Releases holds across all snapshots in a subtree.

```bash
sudo ./zfsdelallholdssubtree <dataset> [hold-tag]
```

**Arguments:**

| Argument | Description                    |
| -------- | ------------------------------ |
| `$1`     | Subtree to process             |
| `$2`     | Optional hold tag to filter on |

**Globals:**

| Variable              | Role                                                                | Reference                                                                          |
| --------------------- | ------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `$depth`, `$includes` | Forwarded to `zfsbuildfsarray` (with `buildfsarraytype='snapshot'`) | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |
| `$autoproceed`        | `'Y'` to skip confirmation prompts                                  | [Execution Control](../developer-guide/global-variables.md#execution-control)      |

**Called modules:**

| Module            | Purpose in this entry                         |
| ----------------- | --------------------------------------------- |
| `bashinit`        | Logging and `$mydir` initialization           |
| `rootcheck`       | Verify root privileges                        |
| `zfsbuildfsarray` | Build the list of snapshots to process        |
| `zfsdelallholds`  | Release holds on each snapshot in the subtree |

**Data structures produced:**

| Structure                                                              | Reference                                |
| ---------------------------------------------------------------------- | ---------------------------------------- |
| [`$fsarray`](../developer-guide/data-structures.md#fsarray-fsarraylen) | Snapshot list built by `zfsbuildfsarray` |

---

### `zfsauditholds`

Sourceable helper module and standalone command
([`zfsauditholds`](commands.md#zfsauditholds)) that resolves `offsite-*` hold
counterparts, enforces counterpart hold cleanup and offline-pool refusal on
snapshot deletion, and audits/repairs `offsite-*` holds across online pools.

```bash
source_helper zfsauditholds
offsite_hold_counterparts <snapshot> <counterpart_pool>
offsite_hold_preflight <snapshot> <tag1> [<tag2> ...]
offsite_hold_release_counterparts
offsite_hold_cleanup_locks
audit_offsite_holds [--fix] [--yes] [--dry-run] [pool ...]
```

**Functions:**

| Function                            | Purpose                                                                                                                                                                  |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `offsite_hold_counterparts`         | Maps `<snapshot>` to counterpart dataset path(s) on `<counterpart_pool>` using `offsite` checkagainst rows (preferring literal rows and configured offsite candidates)  |
| `offsite_hold_reset`                | Clears the pending counterpart release queues                                                                                                                            |
| `offsite_hold_preflight`            | Resets queues and checks every `offsite-<Q>` tag slated for release on `<snapshot>`: when `Q` is offline, allows with an `INFO` reconciliation note if `$offsite_hold_checkagainst_verified='Y'` (normal `checkagainst`-verified deletion), otherwise refuses (`rc=6`) unless `$allow_offline_counterpart='Y'`; queues online reciprocal holds under non-blocking write locks (refusing `rc=6` if busy) |
| `offsite_hold_preflight_append`     | Accumulating variant for multi-snapshot batches (used by `zfs-send-receive` rollbacks)                                                                                   |
| `offsite_hold_release_counterparts` | Releases queued reciprocal `offsite-<local_pool>` holds after local snapshot destruction succeeds, then releases counterpart write locks                                  |
| `offsite_hold_cleanup_locks`        | Releases queued counterpart write locks without modifying counterpart holds (used when local destruction fails or is aborted)                                             |
| `audit_offsite_holds`               | Runs the read-only audit (or `--fix` repair) across online pools; skips offline pools without removing their holds                                                        |

**Globals:**

| Variable                            | Role                                                                                                | Reference                                                                     |
| ----------------------------------- | --------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `$dryrun`                           | `'Y'` forces report-only mode in `audit_offsite_holds`                                              | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$autoproceed`                      | `'Y'` skips interactive confirmation in `audit_offsite_holds --fix`                                 | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$allow_offline_counterpart`        | `'Y'` overrides the offline-counterpart refusal during deletion and rollbacks                       | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$offsite_hold_checkagainst_verified` | `'Y'` when `zfscheckagainst` already verified another receipt (set locally by `delsnap` on `rc=0`) | —                                                                             |

---

### `zfsdelsnap`

Deletes a single snapshot after running `zfscheckagainst` as a safety check.

```bash
source_helper zfsdelsnap
delsnap <snapshot> [minage] [releaseholds] [nocheckagainst] [allowoffline]
```

**Arguments:**

| Argument | Default | Description                                                                                             |
| -------- | ------- | ------------------------------------------------------------------------------------------------------- |
| `$1`     | —       | Snapshot to delete                                                                                      |
| `$2`     | `0`     | Minimum age in days; snapshots younger than this are skipped                                            |
| `$3`     | `N`     | `'releaseholds'` to release matching holds before destroying                                            |
| `$4`     | —       | `'nocheckagainst'` to bypass counterpart snapshot checking                                              |
| `$5`     | —       | `'allowoffline'` to override refusal when an `offsite-*` hold's counterpart pool is offline             |

The holds released are controlled by `$releaseholds_tags` (default
`offsite-*`). Any remaining holds cause the snapshot to be skipped without
releasing local or counterpart holds. Clone dependents are checked before any
holds are released.

When `$releaseholds='Y'` releases an `offsite-<counterpart_pool>` hold,
`delsnap` delegates to [`zfsauditholds`](#zfsauditholds) before destroying:

- If the counterpart pool is offline and `zfscheckagainst` ran and verified
  another common snapshot (`rc=0`), deletion proceeds and logs an `INFO` note
  that the offline pool's reciprocal hold can be reconciled with
  `zfsauditholds` after import.
- If the counterpart pool is offline and `zfscheckagainst` was bypassed
  (`$4='nocheckagainst'`, or `rc!=0`), deletion is refused (`rc=6`) unless
  `$allow_offline_counterpart='Y'` or `$5='allowoffline'`.
- If the counterpart pool is online and the counterpart snapshot carries the
  reciprocal `offsite-<local_pool>` hold, `delsnap` takes a non-blocking write
  lock on the counterpart dataset (refusing with `rc=6` if busy) and releases
  the reciprocal hold only after `zfs destroy` succeeds.

The module also exports `snapshot_age_days <snapshot>`, the shared whole-day
age helper behind the `$2` minimum-age gate. [`zfsretain`](#zfsretain)'s
dry-run preview and [`zfsmassdelsnaps`](commands.md#zfsmassdelsnaps)'s age
column call it so all three report the same ages; it prints `-1` when the
creation property cannot be read.

It also exports `_delsnap_preview_gate <snapshot> <minage> <releaseholds>
<context>`, the read-only mirror of `delsnap`'s gates that `zfsretain`'s
dry-run preview runs for every would-remove candidate. It evaluates every
gate that can be decided without mutating anything — minimum age, the
`zfscheckagainst` counterpart gates (in a subshell, so their fatal exits
cannot kill the preview), snapshot holds classified exactly like
`zfsdelallholds` without releasing anything, and clone dependents — and logs a
`Would: Keep` line naming the gate that would hold the snapshot (returning 1);
a snapshot `delsnap` would destroy returns 0. It never prompts: the
interactive confirm `delsnap` raises for snapshots with no eligible
checkagainst entries maps to the conservative keep a non-interactive real run
gets.

**Globals:**

| Variable                     | Role                                                                | Reference                                                                     |
| ---------------------------- | ------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `$dryrun`                    | `'Y'` = report only                                                 | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$autoproceed`               | `'Y'` = skip prompt before each deletion                            | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$releaseholds`              | `'Y'` = release holds even if third arg is not set                  | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$allow_offline_counterpart` | `'Y'` = allow deleting a snapshot whose `offsite-*` pool is offline | [Execution Control](../developer-guide/global-variables.md#execution-control) |

Delegates the safety check to [`zfscheckagainst`](#zfscheckagainst) — if the
snapshot is the last common snapshot with a counterpart, deletion is blocked.

If `zfs destroy` fails (e.g. "dataset is busy"), [`zfs-diagnose-busy`](#zfs-diagnose-busy)
is automatically called to report the specific cause before the script decides
whether to warn/continue (when `$skipbusy='Y'`) or exit fatally.

**Called modules:**

| Module              | Purpose in this entry                                                     |
| ------------------- | ------------------------------------------------------------------------- |
| `bashinit`          | Logging and `$mydir` initialization                                       |
| `zfscheckagainst`   | Verify the snapshot is not the last common snapshot                       |
| `zfsdelallholds`    | Release holds when `$releaseholds='Y'`                                    |
| `zfsauditholds`     | Preflight offline counterparts and release online reciprocal holds        |
| `zfslockmanager`    | Acquire/release a write lock on the parent dataset                        |
| `zfs-diagnose-busy` | Report why `zfs destroy` failed                                           |

**Data structures consumed / produced:**

| Structure                                                                                             | Reference                                                |
| ----------------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| [Lock files](../developer-guide/data-structures.md#lock-files)                                        | Write lock on parent dataset written by `zfslockmanager` |
| [fss table](../developer-guide/data-structures.md#fss-table-in-memory-rows-from-zfscheckagainst-json) | Consumed by `zfscheckagainst`                            |

**Return codes:**

| Code | Meaning                                                                             |
| ---- | ----------------------------------------------------------------------------------- |
| 0    | Snapshot deleted successfully                                                       |
| 1    | Lock aborted by user, snapshot too young, or busy/held skipped                      |
| 5    | No checkagainst entry matched (with user prompt)                                    |
| 6    | Counterpart pool offline or counterpart dataset locked — deletion blocked           |
| 7    | Last remaining common snapshot — deletion blocked                                   |
| 8    | Fatal error                                                                         |

---

### `zfsfindoffsitepool`

Finds the first online offsite pool from the pool registry.

```bash
source_helper zfsfindoffsitepool
pool=$(findoffsitepool)
```

**Arguments:** none.

**Globals:** none (candidates are read at runtime from
`zfsconfig_get_offsite_candidates`).

Returns the pool name, or empty string if none are online.

**Called modules:**

| Module                            | Purpose in this command                           |
| --------------------------------- | ------------------------------------------------- |
| [zfsconfig](modules.md#zfsconfig) | Read offsite-candidate pools from the JSON config |

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                           |
| ---- | --------------------------------- |
| 0    | Always; prints pool name or empty |

---

### `zfsfullcopy`

Performs a two-step full dataset restore. This is a sourceable helper intended
to be called by other scripts — it is not run directly (for interactive use,
see [`zfsrestore`](../commands-and-modules/commands.md#zfsrestore)). The
two-step copy (full copy of the oldest snapshot followed by an incremental
catch-up to the target) is performed internally by `zfs-send-receive`; this
wrapper makes a single `send-receive` call with the full-copy parameters set.
It sets `dointermediates='Y'`, which selects that two-step form: a full copy
with `dointermediates='N'` sends the target snapshot alone.

Result: all source snapshots are restored to the destination.

```bash
source_helper zfsfullcopy
zfsfullcopy [overrides]
```

**Arguments:**

| Argument | Description                                  |
| -------- | -------------------------------------------- |
| `$1`     | Optional overrides (`name='value'; …`)       |

**Globals:**

| Variable                            | Required | Role                                                                     | Reference                                                                     |
| ----------------------------------- | -------- | ------------------------------------------------------------------------ | ----------------------------------------------------------------------------- |
| `$restoresourcefs`                  | yes      | Dataset to restore (source)                                              | —                                                                             |
| `$destfs`                           | yes      | Destination pool/subpool                                                 | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)        |
| `$sourcefsremovequalifiers`         | no       | Leading qualifiers to strip from `$restoresourcefs` before prepending `$destfs` | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive) |
| `$nextsnap`                         | no       | If set, limits copy to this snapshot                                     | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)        |
| `$label`                            | no       | Snapshot label to match                                                  | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)        |
| `$autoproceed`, `$force`, `$dryrun` | no       | Forwarded to `zfs-send-receive`                                          | [Execution Control](../developer-guide/global-variables.md#execution-control) |

**Called modules:**

| Module                                          | Purpose in this command                    |
| ----------------------------------------------- | ------------------------------------------ |
| [zfs-send-receive](modules.md#zfs-send-receive) | Perform two-step full copy                 |
| [zfsoverrides](modules.md#zfsoverrides)         | Apply command-line parameter overrides     |

**Data structures consumed / produced:**

| Structure   | Role                          | Reference                                                           |
| ----------- | ----------------------------- | ------------------------------------------------------------------- |
| `$nextsnap` | Optional upper snapshot bound | [$nextsnap](../developer-guide/global-variables.md#zfs-sendreceive) |

**Internal flow:**

1. If `$nextsnap` is empty, default it to `'notneeded'` so `zfs-send-receive`
   uses the most recent existing source snapshot.
2. Set full-copy parameters (`doincrementals='N'`, `dointermediates='Y'`,
   `commsnap_mostrecent='OLDEST'`, `force='Y'`, `releaseholds='Y'`,
   `releaseholds_tags=('offsite-*')`).
3. Call `send-receive` once. `zfs-send-receive` performs the full copy of the
   oldest snapshot and the incremental catch-up to the target internally —
   including preservation of destination hold tags
   (`$preserve_target_holds`, default `'Y'`).

**Return codes:**

| Code     | Meaning                           |
| -------- | --------------------------------- |
| `0`      | Completed successfully.           |
| non-zero | Invalid input or command failure. |

---

### `zfshold`

Applies a named hold to a snapshot (or all snapshots matching a suffix across
a subtree).

```bash
source_helper zfshold
zfshold <hold-tag> <dataset> <snapshot-suffix> [<counterpart-subtree>]
```

**Arguments:**

| Argument | Description                                   |
| -------- | --------------------------------------------- |
| `$1`     | Hold tag to apply                             |
| `$2`     | Dataset (or subtree root)                     |
| `$3`     | Snapshot suffix to match (the part after `@`) |
| `$4`     | Optional: the subtree's counterpart on the other pool. Given, a matching snapshot is held only when the same snapshot exists under it |

**Globals:** `ZFSHOLD_RESOLVE_AFTER_SECONDS` (optional) — seconds one hold
may take before the helper handles it like a lock conflict; 60 when unset.
`ZFSLOCK_WAIT_INTERVAL` and `ZFSLOCK_HEADLESS_WAIT_SECONDS` apply as they do
to the lock manager (see [Slow holds](../developer-guide/lock-manager.md#slow-holds)).
Beyond those it reads no global, and keeps a private lookup cache (`_zfshold_counterpart`) for the shell's lifetime.

Holds every matching snapshot in the subtree individually. With a counterpart subtree, a matching snapshot is held only when the same snapshot exists there: the hold is a receipt that the counterpart has the snapshot, so a dataset the run skipped or set aside gets none. The check also covers a nested dataset reached through its parent's subtree call. A tag already
present on a snapshot is logged at VERB and treated as success — nested
datasets are matched by both their own call and their parent subtree
call, so duplicates are a designed outcome (the GUI offsite payload calls
this helper from a strict shell). Any other hold failure is logged at
WARN and fails the call; a match set with no snapshots returns 0.

A hold can wait for minutes inside the kernel, where no signal reaches
it. A fast hold costs no extra time. When one hold has not completed after
`ZFSHOLD_RESOLVE_AFTER_SECONDS`, the helper names what is loading the pool
and resolves the wait by the lock manager's own rules
([Slow holds](../developer-guide/lock-manager.md#slow-holds)):

- Interactive: a `WARN` names the stalled hold and an `INFO: Options:` block
  offers wait, skip this hold, or abort.
- Non-interactive: the helper waits up to `ZFSLOCK_HEADLESS_WAIT_SECONDS`
  and then aborts the call. Without a readable clock (`date +%s`) the wait
  cannot be bounded, so the helper aborts at once with a line that says so.

No lock is involved: the subtree's write lock is acquired, by the usual
wait-or-resolve path, before the first hold runs.

**Called modules:** none.

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                                                       |
| ---- | ------------------------------------------------------------- |
| 0    | Tag applied, already present, or no snapshots matched         |
| 1    | Missing required snapshot pattern, or a hold could not be applied |

---

### `zfslockmanager`

Core dataset lock management. Provides acquire, release, and conflict-checking
functions. Used by `zfs-send-receive`, `zfsdelsnap`, `clone-vm`, and others.
In two-node mode, storage-owned dataset locks are forwarded to
`zfslockmanager-remote` on the storage node; see
[Two-Node Operation](../developer-guide/lock-manager.md#two-node-operation).

```bash
source_helper zfslockmanager
zfslock_init
zfslock_acquire <dataset> <type> [description]   # 0=ok, 1=conflict, 2=error
zfslock_acquire_multiple <type> <dataset> ...    # acquire several locks safely
zfslock_release <lock-id>
zfslock_release_all                               # release all locks for current PID
zfslock_check <dataset> <type>                    # 0=no conflict, 1=conflict
zfslock_conflict_holder                           # describe the conflicting lock's holder
```

**Function arguments:**

| Function                   | Arguments                        | Purpose                                   |
| -------------------------- | -------------------------------- | ----------------------------------------- |
| `zfslock_init`             | —                                | Create the lock directory if missing      |
| `zfslock_acquire`          | `<dataset> <type> [description]` | Acquire a lock; prints lock-id on success |
| `zfslock_acquire_multiple` | `<type> <dataset> ...`           | Acquire several locks in sorted order     |
| `zfslock_release`          | `<lock-id>`                      | Release a specific lock                   |
| `zfslock_release_all`      | —                                | Release all locks for the current PID     |
| `zfslock_check`            | `<dataset> <type>`               | Report whether a lock would conflict      |
| `zfslock_wait_or_resolve`  | `<dataset> <type> [description]` | Acquire a lock or prompt to abort/skip    |
| `zfslock_conflict_holder`  | —                                | Print the holder of the conflicting lock as `<name> (pid <pid>, since <acquired>)`, or `unknown holder`; `<name>` is the lock's caller when it records one and its script otherwise; reads `$zfslock_conflict_info` |

A script that refuses on a conflict without prompting calls
`zfslock_acquire` and, on a `1` return, carries `zfslock_conflict_holder`
in its `WARN` so the message names the holder.

A lock's `caller` names the job the lock was taken for, supplied by the
launcher in `ZFSLOCK_CALLER`. See
[Lock Caller](../developer-guide/lock-manager.md#lock-caller).

Lock types: `r` (shared read), `w` (exclusive write), `x` (exclusive destroy).

A same-PID acquire of a **stronger** type converts the held lock in place
(`r` → `w` → `x`): the lock file is rewritten after the normal conflict check
runs against every other holder. A weaker request keeps the stronger held
type. See [Same-PID Lock Conversion](../developer-guide/lock-manager.md#same-pid-lock-conversion).

Lock files are stored in `/run/lock/zfsutilities/.locks/` (cleared on reboot).

**Globals:** none.

**Hierarchy rules:**

| Existing lock     | Conflicts with          |
| ----------------- | ----------------------- |
| `r` on ancestor   | `x` on descendants      |
| `w` on ancestor   | `w`, `x` on descendants |
| `x` on ancestor   | any lock on descendants |
| Any lock on child | `x` on ancestors        |

---

### `zfslockmanager-remote`

Remote agent for two-node lock management. Runs on the storage node and is
invoked by the compute node's `zfslockmanager` over SSH. Not intended for direct
interactive use.

```text
zfslockmanager-remote hold <dataset> <type> [description] [caller]
zfslockmanager-remote check <dataset> <type>
zfslockmanager-remote list
zfslockmanager-remote release <lockfile>
zfslockmanager-remote cleanup
zfslockmanager-remote convert <lockfile> <type> [description]
```

- `hold` acquires the lock, prints `LOCKED <lockfile>`, then holds the lock
  until stdin closes or the process is terminated. The optional `[caller]`
  names the job the lock is taken for, and the lock file records it.
- `check` returns JSON indicating whether the lock is available.
- `list` returns a JSON array of active (non-stale) locks. Each object
  carries `caller` when the lock records one.
- `release` force-removes a lock file.
- `cleanup` removes stale locks.
- `convert` rewrites a lock held by a live agent process to a strictly
  stronger type (`r` < `w` < `x`) and prints `CONVERTED <lockfile>`; it
  refuses to weaken a lock, refuses stale lock files, and accepts only lock
  files inside the lock directory.

See [Two-Node Operation](../developer-guide/lock-manager.md#two-node-operation)
for details.

**Re-entrant locking:** If the current PID already holds a lock on a dataset
(or its ancestor/descendant), subsequent acquire attempts succeed without
creating a new lock file. A request for a **stronger** type converts the held
lock in place — locally by rewriting the lock file, on a forwarded lock by
asking the agent's `convert` subcommand (an older agent keeps the held,
weaker type). A weaker request keeps the stronger held type. The lock is
released only when the original holder releases it.

**Internal flow / algorithm:**

1. `zfslock_init` creates `/run/lock/zfsutilities/.locks/` and `/run/lock/zfsutilities/.pids/`
   and installs an `EXIT` trap that calls `zfslock_release_all`.
2. Each lock is stored as a JSON file named
   `<path-encoded-dataset>.<type>.<pid>.<lock-id>.lock` under `.locks/`.
   Dataset path separators (`/`) are encoded as `%2F` and `@` as `%40`.
3. `zfslock_check` scans the target dataset, all ancestors, and all descendants
   for existing locks. It returns conflict if the requested type and the
   existing type collide per the hierarchy rules above.
4. `zfslock_acquire` first calls `zfslock_check`. If no conflict exists, it
   writes the lock file and appends its path to the per-PID tracking file under
   `.pids/`.
5. `zfslock_is_stale` considers a lock stale if the file is missing, the owning
   PID is gone, or `/proc/<pid>/cmdline` no longer contains the script named in
   the lock file. `zfslock_cleanup_stale` removes stale locks and dead PID files.
6. `zfslock_wait_or_resolve` repeatedly attempts acquisition. On conflict, it
   offers interactive choices: wait, retry now, skip, abort, or force-release.
   Interactive means `stdin_is_interactive` (bashinit) and no
   `ZFSUTILITIES_HEADLESS=Y`. In non-interactive/headless mode it aborts
   immediately by default, but waits up to `ZFSLOCK_HEADLESS_WAIT_SECONDS`
   when that variable is set to a positive number. The wait is counted from
   the first non-interactive pass. A menu nobody answers therefore leads to
   a full bounded wait, not to the menu's default of waiting without a bound
   ([conventions](../developer-guide/conventions.md#unanswered-questions-and-closed-channels)).
7. `zfslock_release` removes the lock file and the corresponding entry from the
   PID file. `zfslock_release_all` removes every lock owned by the current PID
   (used by the `EXIT` trap).

**Data structures produced:**

| Structure                                                      | Reference                                      |
| -------------------------------------------------------------- | ---------------------------------------------- |
| [Lock files](../developer-guide/data-structures.md#lock-files) | On-disk under `/run/lock/zfsutilities/.locks/` |

**Return codes:**

| Code | Meaning                            |
| ---- | ---------------------------------- |
| 0    | Lock acquired / no conflict        |
| 1    | Conflict or release denied         |
| 2    | Error (bad arguments, I/O failure) |

See also: [`zfslockctl`](commands.md#zfslockctl).

---

### `zfsoverrides`

Applies runtime parameter overrides passed as a semicolon-separated string of
bash assignments.

```bash
source_helper zfsoverrides
overrides "$1"
```

**Arguments:**

| Argument | Description                                                                                             |
| -------- | ------------------------------------------------------------------------------------------------------- |
| `$1`     | String of `name='value'` assignments separated by `;`. Parsed via `eval`, so any valid bash is accepted |

**Globals:** none directly — the caller defines which names are meaningful,
and any global listed on [Global Variables](../developer-guide/global-variables.md)
can be overridden.

```bash
sudo ./zfsdailybackup "backup_NVME1='N'; prune='N'"
```

**Called modules:** none.

**Data structures consumed / produced:** none.

**Internal flow / parse semantics:**

1. All positional arguments are joined into a single string with `$*`.
2. The joined string is logged and then evaluated with `eval` in the current
   shell context.
3. Any valid bash is accepted; the usual pattern is one or more assignments
   separated by semicolons.
4. Because the string runs as root, callers should avoid unquoted user input.
5. Last assignment wins if the same variable is set more than once.

**Return codes:**

| Code | Meaning                              |
| ---- | ------------------------------------ |
| 0    | Overrides applied (or none provided) |

---

### `zfsremoveleadingqualifiers`

Strips the first N path components from a ZFS dataset name. The pool name
counts as the first qualifier.

```bash
source_helper zfsremoveleadingqualifiers
result=$(remove_leading_qualifiers <n> <dataset>)
```

**Arguments:**

| Argument | Description                                |
| -------- | ------------------------------------------ |
| `$1`     | Number of leading path components to strip |
| `$2`     | Dataset name                               |

**Globals:** none.

| n   | Input                          | Output                |
| --- | ------------------------------ | --------------------- |
| 0   | `threeamigos/proxmox`          | `threeamigos/proxmox` |
| 1   | `threeamigos/proxmox`          | `proxmox`             |
| 2   | `fivebays/threeamigos/proxmox` | `proxmox`             |

Used by `zfs-send-receive` to construct destination paths from source paths,
and by `zfsretain` with `$leadingqualifiestodelete`.

**Called modules:**

| Module       | Purpose in this entry                            |
| ------------ | ------------------------------------------------ |
| `bashinit`   | Logging and `$mydir` initialization              |
| `bashreturn` | Non-fatal return on argument errors (via `exit`) |

**Data structures consumed / produced:** none.

**Return codes:**

| Code | Meaning                        |
| ---- | ------------------------------ |
| 0    | Success; stripped name printed |
| 1    | Fatal argument error           |

---

### `zfsretain`

Applies retention policies to a pool or dataset in three phases:

1. **Phase 0** — For `@offsite` snapshots, remove all but the most recent
   offsite snapshot per month per dataset
2. **Phase 1** — Remove same-day duplicate snapshots within each bucket. The
   pass walks the full creation-sorted snapshot list and keeps the most recent
   snapshot per (dataset, label, bucket, day); snapshots of other labels or
   buckets created between same-day duplicates do not affect the comparison.
   Same-day removals bypass `minage`
3. **Phase 2** — Prune by bucket retention count (keep N most recent). Deletes
   the oldest snapshots first until only the retain count remains. Empty
   snapshots (`written=0`) are logged as `(empty)` but are not preferred over
   older snapshots with unique data. When `retain > 0`, the most recent snapshot
   in each bucket is protected (incremental base). When `retain = 0`, the most
   recent is eligible for deletion like the rest. In dry-run mode every
   would-remove candidate in all three phases passes
   `_delsnap_preview_gate` (from `zfsdelsnap`), so the preview reports the
   same deletions a real run would make.

!!! note "Dry-run previews run the deletion-time gates read-only"
    A dry-run preview runs the same read-only gates the deletion step would:
    every would-remove candidate passes `_delsnap_preview_gate`, which
    evaluates the `zfscheckagainst` counterpart gates (last remaining common
    snapshot, counterpart pools offline, no eligible entries), snapshot
    holds, clone dependents, and the bucket's minimum age — releasing
    nothing, prompting never. A candidate the gates hold back is reported
    as `Would: Keep` with the gate's reason instead of `Would: Remove`.
    Only what cannot be probed ahead of time stays unmodeled: lock
    contention at deletion time, `zfs destroy` failures, and the interactive
    confirm `zfsdelsnap` raises for snapshots with no eligible checkagainst
    entries (the preview takes the conservative keep a non-interactive real
    run would get).

!!! note "Clone snapshots are protected"
    Snapshots with label `clone` or bucket `c` are **never touched** by retention. They are skipped in all phases because clone-origin snapshots cannot be deleted while dependent clones exist.

```bash
source_helper zfsretain
retain <pool> [label]
```

**Arguments:**

| Argument | Default       | Description                                            |
| -------- | ------------- | ------------------------------------------------------ |
| `$1`     | —             | Pool or dataset to retain                              |
| `$2`     | `dailybackup` | Snapshot label to retain against. Leading `@` optional |

**Globals:**

| Variable                       | Role                                                            | Reference                                                                     |
| ------------------------------ | --------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `$dryrun`                      | `'Y'` (or anything not `'N'`) = report only                     | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$autoproceed`                 | `'Y'` = skip per-deletion prompt                                | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$releaseholds`                | `'Y'` = release holds before `zfsdelsnap`                       | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$releaseholds_tags`           | Array of hold tag patterns to release (default `offsite-*`)     | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$retain_verb`                 | `'Y'` = emit `VERB:` messages explaining why snapshots are kept | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$skipbusy`                    | `'Y'` = warn and continue on held/busy snapshots; `'N'` = fatal | [Execution Control](../developer-guide/global-variables.md#execution-control) |
| `$originlabel`, `$targetlabel` | Override label per side                                         | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)        |

**Data structures consumed/produced:**

| Structure                                                                                                  | Reference                                                                  |
| ---------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| [Retention arrays](../developer-guide/data-structures.md#retention-policy-arrays-bktname-bktretain-minage) | `$bktname` / `$bktretain` / `$minage` filled via `zfsconfig_get_retention` |
| [`snaparray` / `bktsnaparray`](../developer-guide/data-structures.md#snaparray-bktsnaparray-zfsretain)     | Working arrays built per-run                                               |
| [JSON config](../developer-guide/data-structures.md#json-config-varlibzfsutilitiesconfigjson)              | `retention` key read; falls back to legacy `zfsretainpol-<pool>` files     |

Delegates each deletion to [`zfsdelsnap`](#zfsdelsnap), which runs
[`zfscheckagainst`](#zfscheckagainst) as a safety check before every delete.

**Internal flow / algorithm:**

1. Parse `$1` as "`<dataset> [leadingqualifiestodelete]`" and normalize `$2`
   into a leading-`@` label.
2. Load the retention policy for the target pool via
   `zfsconfig_get_retention`. Falls back to the `<offsite>` policy for
   offsite-candidate pools, then the `default` policy, then to legacy
   `zfsretainpol-<pool>` files. Returns `8` if no policy is found.
3. Build `$snaparray` from `zfs list -Ht snapshot -o name,creation -s creation`
   for the target dataset.
4. **Phase 0** (only when `$label = @offsite`). For each `@offsite` snapshot,
   keep only the newest snapshot per `dataset|Year-Month` key. Older snapshots
   in the same month are removed.
5. **Phase 1**. Walk snapshots in creation order and remove earlier snapshots
   that share the same dataset, label, bucket, and calendar day as the next
   snapshot.
6. **Phase 2**. Build per-bucket arrays (`snapbucket_d`, `snapbucket_w`, etc.)
   from the remaining snapshots. For each bucket that contains more snapshots
   than its retention count, delete the oldest snapshots first. The most recent
   snapshot in each bucket is protected when `retain > 0` so it remains
   available as an incremental base.
7. Empty snapshots (`written=0`) are flagged as `(empty)` in log messages but
   receive no deletion preference.
8. Snapshots with label `clone` or bucket `c` are skipped in all phases.

**Called modules:**

| Module           | Purpose in this entry                             |
| ---------------- | ------------------------------------------------- |
| `bashinit`       | Logging and `$mydir` initialization               |
| `zfsconfig`      | Load pool retention policy and offsite candidates |
| `zfsdelsnap`     | Delete individual snapshots safely                |
| `zfslockmanager` | Acquire a write lock on the dataset being pruned  |

**Return codes:**

| Code | Meaning                                   |
| ---- | ----------------------------------------- |
| 0    | Retention applied                         |
| 1    | Skipped (lock conflict)                   |
| 8    | Skipped (no policy, lock error, bad eval) |

---

### `zfs-send-receive`

The core ZFS send/receive engine. Handles full copies, incremental transfers,
resume tokens, space validation, VM checks, and dataset locking.  Locks are
acquired on the source and destination datasets before a snapshot is created
or selected, so concurrent jobs cannot insert a newer snapshot after the
common snapshot has been chosen.

A full copy (`$doincrementals='N'`) takes one of two forms, chosen by
`$dointermediates`. With `$dointermediates='Y'` (the default) it is a two-step
transfer: the oldest source snapshot is sent as a full stream, then an
incremental stream (`-I <oldest>`) sends every snapshot from that oldest base
up to the target snapshot. This preserves the complete snapshot history on the
destination. With `$dointermediates='N'` it is one full stream of the target
snapshot alone — no base snapshot and no intermediate snapshots, the
full-copy counterpart of an `-i` send.

Because a full copy destroys and recreates destination snapshots — and send
streams do not carry hold tags — `send-receive` preserves destination holds
itself: when `$preserve_target_holds='Y'` (the default), it captures all hold
tags under `$destfs` before the transfer and reapplies them on completion.
This applies to any caller of `send-receive` (direct calls included), runs
only for full copies (`doincrementals='N'`, or `force='Y'`) and never in
dry-run mode, and aborts before transferring anything if the capture fails.

When `$restore_resume='Y'` (set by the GUI/scheduled restore payload), a
destructive full-copy pass first checks each destination dataset for a
GUID-verified snapshot lineage with the source: a dataset that already
holds one is skipped in that pass (an interrupted restore being completed,
caught up by the caller's incremental pass) instead of destroyed and
re-copied. Resume tokens left by interrupted receives are honored on every
pass regardless of this flag.

An interrupted transfer resumes from the destination's receive resume token.
When ZFS refuses to start that resume because another receive still owns the
destination, the engine waits a bounded time and then sets the dataset aside:
the rest of the run continues, and a later run finishes the dataset. A token
the destination cannot resume from is discarded, and the dataset is restarted
through its normal path. A discard that fails ends the run with exit 8. Every
other failure of a resumed transfer still ends the run with exit 8 and keeps
the token. A dry run discards nothing: a stale token is reported once, and the
run moves on to the next dataset.

```bash
source_helper zfs-send-receive
# Set parameters, then:
send-receive
```

This module is driven entirely by global variables — it takes no positional
arguments. Callers set the variables below, then invoke `send-receive`.

**Required input variables:**

| Variable          | Description                                                                                                | Reference                                                              |
| ----------------- | ---------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| `$sourcefs`       | Source dataset                                                                                             | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive) |
| `$destfs`         | Destination pool/dataset                                                                                   | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive) |
| `$nextsnap`       | Snapshot name to create on source, or `'notneeded'` to use the most recent existing snapshot               | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive) |
| `$doincrementals` | `'Y'` = incremental from common snap; `'N'` = full copy (form chosen by `$dointermediates`)                | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive) |

**Optional tuning variables:**

| Variable                                                         | Default         | Role                                                                                                                                                                                                    | Reference                                                                          |
| ---------------------------------------------------------------- | --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `$dointermediates`                                               | `'Y'`           | `'Y'` = intermediate snapshots travel: `-I` on an incremental send, and the two-step full copy. `'N'` = they are skipped: `-i`, and a full copy is one stream of the target                             | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$commsnap_mostrecent`                                           | most-recent     | `'OLDEST'` to use the oldest common snap                                                                                                                                                                | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$sourcefsremovequalifiers`                                      | `0`             | Leading qualifiers to strip from source                                                                                                                                                                 | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$label`, `$originlabel`, `$targetlabel`                         | `dailybackup`   | Snapshot label matching                                                                                                                                                                                 | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$force`                                                         | `''`            | `'Y'` = same as `allow_destructive='Y'` (full copy destroys destination + children)                                                                                                                     | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$allow_destructive`                                             | `'N'`           | `'N'` = `delallsnaps` on destination only (child datasets preserved); `'Y'` = `delfs` the destination (destroys dataset + all children). Required for raw-mode full copies into an existing destination | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$autoproceed`                                                   | `'N'`           | `'Y'` = no interactive prompts                                                                                                                                                                          | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$dryrun`                                                        | `'N'`           | `'Y'` = report without writing                                                                                                                                                                          | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$receive_F_option`                                              | `''`            | `'F'` = roll back destination modifications newer than the target snapshot                                                                                                                              | —                                                                                  |
| `$restore_resume`                                                | `'N'`           | `'Y'` = in destructive full-copy passes, skip destinations with a GUID-verified lineage (interrupted-restore resume)                                                                                     | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)            |
| `$receive_s_option`                                              | `''`            | `'s'` = enable resumable receives                                                                                                                                                                       | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$verify_after_transfer`                                         | `'Y'`           | `'Y'` = verify destination snapshot GUID matches source after receive                                                                                                                                   | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$property_manifest`                                             | `'Y'`           | `'Y'` = capture each dataset's local properties into a manifest under `<destfs>/<source pool>/zfsutilities-manifests` after its transfer ([property-manifest-lib.sh](#property-manifest-libsh)); WARN-only, never fails the backup                                                                     | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$receive_encryption`                                            | `'N'`           | `'Y'` = receive the step-1 (initial) full-copy stream as encrypted (`-o encryption=on -o keyformat=raw -o keylocation=$receive_keylocation`); the receive creates the destination, encrypted (raw) sources keep their own encryption, and step-2/incremental/resume receives are untouched | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$receive_keylocation`                                           | `''`            | `file://` path to the 32-byte raw key file used when `$receive_encryption='Y'`; anything other than `file:///<non-empty path>` is FATAL at entry, before any transfer                                                                   | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$resumablethreshold`                                            | 50 GB           | Size above which resumable receive is used                                                                                                                                                              | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$maxcommsnapperiod`                                             | `130`           | Max age (days) of an acceptable common snapshot                                                                                                                                                         | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$transfer_rate_limit`                                           | `''`            | Max transfer rate enforced by `lib/pace_stream.py` (e.g. `200M`, `1G`). Empty = no limit                                                                                                                | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$pvthreshold`                                                   | 300 MB          | Size above which `pv` progress display is used                                                                                                                                                          | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$space_check_min_buffer`                                        | 1 GiB           | Minimum destination buffer required by the space check. Set to `0` for small test pools.                                                                                                                | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$resume_live_receive_wait_seconds`                              | `120`           | How long to wait for a receive that is already writing the destination when it refuses a resume (fractional seconds; `0` = do not wait)                                                                | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$resume_live_receive_poll_seconds`                              | `5`             | Pause between the checks of that wait                                                                                                                                                                   | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$releaseholds`                                                  | `'N'`           | `'Y'` = release matching holds before deleting destination snapshots during full copy/rollback                                                                                                          | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$releaseholds_tags`                                             | `('offsite-*')` | Hold tag patterns released when `$releaseholds='Y'`                                                                                                                                                     | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$allow_offline_counterpart`                                     | `'N'`           | `'Y'` = override rollback refusal when a rolled-back snapshot carries an `offsite-*` hold for an offline counterpart pool                                                                               | [Execution Control](../developer-guide/global-variables.md#execution-control)      |
| `$preserve_target_holds`                                         | `'Y'`           | `'Y'` = capture and reapply destination hold tags around a full copy (no-op on plain incrementals and in dry-run)                                                                                       | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive)             |
| `$includes` / `$excludes` / `$startwith` / `$endwith` / `$depth` | varies          | Dataset filters (delegated to `zfsbuildfsarray`)                                                                                                                                                        | [Selection](../developer-guide/global-variables.md#dataset-and-snapshot-selection) |

**Data structures consumed/produced:**

| Structure                                                                                  | Direction                        | Purpose                                                                                         |
| ------------------------------------------------------------------------------------------ | -------------------------------- | ----------------------------------------------------------------------------------------------- |
| [`$fsarray`](../developer-guide/data-structures.md#fsarray-fsarraylen)                     | produced (via `zfsbuildfsarray`) | Filtered source dataset list                                                                    |
| [`iscsi_teardown`](../developer-guide/data-structures.md#iscsi_teardown-associative-array) | read                             | Per-dataset teardown records that drive `iscsi_rebuild_torn_down` after each successful receive |

**Return codes:**

| Code | Meaning                                       |
| ---- | --------------------------------------------- |
| 0    | Success                                       |
| 1    | User aborted (lock conflict or prompt)        |
| 4    | No common snapshot found (full copy declined) |
| 8    | Fatal error                                   |

When the destination is newer than the common snapshot (`zfscommsnap` returns
16), `zfs-send-receive` normally prompts to roll back. With `$autoproceed='Y'` the
rollback is performed automatically and logged as a warning. In
non-interactive mode (stdin is not a TTY) the dataset is skipped with a warning
instead of waiting for input. The same rules apply when a resume token cannot
be validated and the user would otherwise be asked whether to abort the token
and retry.

`$autoproceed` governs one thing in the engine itself: the *Press enter to
continue* confirmation after the "About to copy the following datasets" list.
Once that is answered (or skipped), the engine sets `$autoproceed='Y'` for the
rest of the run, so the rollback, token-abort and other automatic choices
above apply from then on. The Backup, Offsite and Restore tabs expose the
variable under **Advanced**. In a dry run nothing is created, so a source
dataset with no snapshots is planned as the full copy the real run would
make; the full-copy question is not asked.

`$sourcefs`, `$destfs`, `$doincrementals`, and `$nextsnap` are saved on entry
and restored on exit so callers do not need to save/restore them between
steps.

**Internal flow / algorithm:**

Source all dependent modules and apply defaults for globals such as
`$doincrementals`, `$dointermediates`, `$autoproceed`, `$dryrun`, and
`$resumablethreshold`.

Apply any `$overrides` via `zfsoverrides`.

Call `buildfsarray` to produce `$fsarray`, the filtered list of source
datasets to copy.

Initialize the lock manager and acquire a write (`w`) lock on both the
source dataset and the destination dataset for each item in `$fsarray`.

1. For each source dataset:
    - a.  Resolve `$nextsnap`. If it is `'notneeded'`, use the newest existing
      snapshot; otherwise create the snapshot if it does not exist.
    - b.  Compute the destination path with `remove_leading_qualifiers`.
    - c.  Check for a `receive_resume_token` on the destination. If present and
      valid, resume the transfer (`resume_transfer`). A resume that ZFS refuses
      to start is classified by the receive's own error text. A receive still
      writing the destination is waited for (bounded, at most twice per dataset
      per run); when it keeps running, the dataset is set aside and the run
      goes on. A token the destination cannot resume from is discarded, and the
      dataset is restarted through its normal path. Any other failure exits 8
      with the token kept. If the token is invalid and `$autoproceed='Y'` or
      non-interactive, abort the token and retry the same source dataset in the
      next loop iteration. A dry run logs the would-abort line instead and
      moves on to the next dataset.
    - d.  Call `getcommonsnap` to select the incremental base. Handle return codes:
      `0` (common snap is newest on dest), `4` (no common snap → offer full
      copy), `16` (destination has newer snapshots → offer rollback), `32`
      (another common snap found for `checkagainst` logic).
    - e.  For full copies (`$doincrementals='N'`), check for running VMs on the
      destination and either delete destination snapshots (`allow_destructive`)
      or the whole destination dataset (`force`). Snapshots with non-matching
      user holds are skipped with a warning. The same preparation covers the
      whole full transfer, whichever form it takes.
    - f.  Estimate stream size with `zfs send -nP`. For the two-step full copy,
      the estimate is the sum of the full stream (oldest snapshot) and the
      incremental stream (oldest to target); for the single-stream full copy,
      it is the target snapshot's full stream alone. If the destination pool
      has insufficient space, prompt or skip (depending on `$autoproceed`).
    - g.  Build send options (`-cw`, plus `-i`/`-I` for incrementals) and receive
      options (`-uv`, plus `-F` and/or `-s` as configured). Large transfers
      automatically enable resumable receives (`-s`). The two-step full copy
      runs `do_transfer` twice: once for the oldest snapshot and once for the
      incremental catch-up. The single-stream full copy runs it once, for the
      target snapshot.
    - h.  Execute `zfs send | [pv] | zfs receive`. On failure, release locks and
      exit fatally (a resumed transfer's failures are handled in step c).
    - i.  If `$verify_after_transfer='Y'`, compare source and destination snapshot
      GUIDs.
    - j.  If this is a live (non-dry-run) full copy into an existing destination,
      call `iscsi_rebuild_torn_down` to restore any iSCSI LUNs recorded in
      `iscsi_teardown`.
    - k.  Release source and destination locks.

Restore original `$sourcefs`, `$destfs`, `$doincrementals`, and `$nextsnap`
before returning.

**Called modules:**

| Module                       | Purpose in this entry                            |
| ---------------------------- | ------------------------------------------------ |
| `bashinit`                   | Logging and `$mydir` initialization              |
| `rootcheck`                  | Verify root privileges                           |
| `bashsetx`                   | Optional tracing helper                          |
| `zfssnapbuild`               | Generate the snapshot name to send               |
| `zfsbuildfsarray`            | Build filtered source dataset list               |
| `zfsremoveleadingqualifiers` | Build destination dataset paths                  |
| `zfscommsnap`                | Find common snapshot for incremental sends       |
| `zfsdelallsnaps`             | Clear destination snapshots before full copy     |
| `zfsdelallholds`             | Release holds during rollback                    |
| `zfsauditholds`              | Preflight offline counterparts and release online reciprocal holds on rollback |
| `zfsholds`                   | List holds for diagnostic output                 |
| `iscsi-lib.sh`               | Tear down and rebuild iSCSI LUNs around VM zvols |
| `transfer-lib.sh`            | Shared resumable/pv transfer pipeline helpers    |
| `pace_stream.py`             | Transfer-rate pacer (stdin/file → stdout, flat cap) |
| `zfsoverrides`               | Apply runtime parameter overrides                |
| `zfslockmanager`             | Acquire/release per-dataset write locks          |
| `zfscheckrunningvms`         | Block restores over live VMs                     |

**Return codes:**

| Code | Meaning                                       |
| ---- | --------------------------------------------- |
| 0    | Success                                       |
| 1    | User aborted (lock conflict or prompt)        |
| 4    | No common snapshot found (full copy declined) |
| 8    | Fatal error                                   |
| 9    | Operation aborted from lock manager           |

---

### `zfssnapbuild`

Generates a snapshot name in the standard format.

```bash
source_helper zfssnapbuild
nextsnap=$(zfssnapbuild)
# Returns e.g. "@dailybackup-2026-02-24T07:00Z-d"
```

Format: `@<label>-<yyyy-mm-dd>T<hh:mm>Z-<bucket>` — the timestamp is UTC
("Zulu"). Snapshot names from earlier releases carry a local UTC offset
(`...T02:00-05:00...`) instead; both forms are valid and parsed everywhere.

**Arguments:** none.

**Globals:**

| Variable  | Default       | Role                                        | Reference                                                              |
| --------- | ------------- | ------------------------------------------- | ---------------------------------------------------------------------- |
| `$label`  | `dailybackup` | Leading label component                     | [Send/Receive](../developer-guide/global-variables.md#zfs-sendreceive) |
| `$bucket` | computed      | `d` (daily), `w` (weekly), or `m` (monthly) | [Retention](../developer-guide/global-variables.md#retention)          |

**Internal flow / algorithm:**

1. Derive a per-caller snapfile path from `BASH_SOURCE[1]`. The file is named
   `/run/zfsutilities/nextsnap_<sanitized_caller>`.
2. If the snapfile exists and contains a snapshot name, prompt the user to
   reuse it. Reusing keeps incremental chains stable across interrupted runs.
3. If reuse is declined, delete the snapfile and generate a new name.
4. Acquire the global snapshot-name lock (`/run/lock/zfsutilities/.snapname.lock`). The
   lock is held only while the name is being generated and recorded.
5. Normalize `$label`: default to `@dailybackup`, ensure it starts with `@`.
6. Render the timestamp with `snapname_timestamp` (defined in `bashinit`):
   UTC with a literal `Z` suffix, the one rendering legal in ZFS names on
   every host. When `$bucket` is unset, compute it from that same UTC
   instant (one clock):
   
    - `m` if the UTC day is the 1st of the month (takes precedence over Sunday).
   
    - `w` if the UTC day is Sunday.
   
    - `d` otherwise.
   
    - Hard-code `s` when the label is `@offsite`.
7. Build the name as `@<label>-<UTC-minutes-Z>-<bucket>`, record it in the
   one-minute reservation file (`/run/lock/zfsutilities/.snapname.reserved`), release the
   lock, write the name to the snapfile, and print it.
8. `removesnapfile` deletes the snapfile; orchestrators such as
   `zfsdailybackup` call it after a successful run.

**Called modules:** none.

**Data structures consumed / produced:**

| Structure                                                                                    | Reference                                   |
| -------------------------------------------------------------------------------------------- | ------------------------------------------- |
| [Snapshot name persistence](../developer-guide/data-structures.md#snapshot-name-persistence) | `/run/zfsutilities/nextsnap_<caller>` files |

**Return codes:**

| Code | Meaning               |
| ---- | --------------------- |
| 0    | Snapshot name printed |
