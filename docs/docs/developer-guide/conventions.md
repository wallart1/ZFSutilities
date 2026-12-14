# Conventions

## Script Initialization Order

Every script must follow this pattern at the top level (before functions):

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

`bashinit` must come first because it sets `$mydir` and provides `source_helper`.
Prefer the `bashinit` next to this script so the current checkout or deployed
version bootstraps itself; fall back to `~/bashinit` for test layouts that only
provide a fake `bashinit` in `$HOME`. All subsequent helper loading should use
`source_helper <name>`. `find_zfsutility_script` is reserved for runtime path
resolution (for example, locating a script to execute via SSH) and for the
`NODE_LIB` exception documented below.

### Node-aware scripts

Scripts in `bin/` that interact with the
storage or compute hosts add `node-lib.sh` to the standard header:

```bash
source ~/bashinit
bashinit
NODE_LIB="${NODE_LIB:-$(find_zfsutility_script node-lib.sh)}"
source "$NODE_LIB"
source_helper rootcheck
rootcheck
```

`NODE_LIB` is optional; it lets tests (and unusual layouts) point at the
library explicitly while production deployments fall back to
`find_zfsutility_script node-lib.sh`. `find_zfsutility_script` also honors
`ZFSUTILITIES_BIN_DIR`, `ZFSUTILITIES_CURRENT_BIN_DIR`, and
`ZFSUTILITIES_SYSTEM_LIB_DIR` for non-standard layouts. Use
`remote_zfsutility_script` when delegating work to a peer node over SSH so the
remote side resolves its own active deployed version.

## Dual-Mode Script Pattern

Scripts should work both when run directly from the shell and when sourced by
other scripts. The standard pattern:

```bash
_local_bashinit=$(dirname "$(realpath "${BASH_SOURCE[0]}")")/bashinit
if [[ -f "$_local_bashinit" ]]; then
    source "$_local_bashinit"
else
    source ~/bashinit
fi
bashinit
unset _local_bashinit

source_helper somemodule

function myfunc {
    ...
}

if calledbybash; then myfunc "$@"; fi
```

- `calledbybash` returns 0 (true) if the script is being executed from the bash command line.
- Functions are defined at global scope and persist when sourced.
- Scripts with multiple functions may omit the `calledbybash` guard at developer
  discretion

## Exit and Return Handling

Use the control-flow primitive that fits where the code runs. The full
rule, with examples, is
[Functions and Modularity](coding-policies.md#functions-and-modularity) in
the Coding Policies:

- Inside a function, use `return`, with an explicit code when it is not
  `0`. A function never calls `exit`: that ends the whole process, also
  when a test or another script sources it.
- At the top level of a script that is executed, use `exit`.
- At the top level of a dual-mode script, which can be sourced or
  executed, source [bashreturn](../commands-and-modules/modules.md#bashreturn).
  It returns in a sourced context and exits in a direct one.
- From a sourced helper, where returning an error code is impractical,
  source [bashfatal](../commands-and-modules/modules.md#bashfatal) or the
  `die` helper. It ends the whole process, so keep it for errors nothing
  can recover from.

```bash
# Fatal error — always exits regardless of context
source "$(find_zfsutility_script bashfatal)"

# Non-fatal — returns in sourced context, exits in direct context
source "$(find_zfsutility_script bashreturn)" <code>
```

Source both **at the point of execution**, never at the top of the file.
They handle the `sourced vs. executed` context transparently.

## Error Logging

Use `log_msg` from `bashinit` for bash scripts, and `log_msg` from
`backup_config` for Python scripts. A small set of scripts and output patterns
are intentionally exempt from this requirement; see
[Bash Logging Exceptions](bash-logging-exceptions.md) for the list and rationale.

```bash
log_msg "Something went wrong with $variable."
log_msg "Multi-line message." \
    "\n\tSecond line indented."
```

```python
from backup_config import log_msg

log_msg("INFO: Something went wrong with", variable)
```

Both write to stderr with a `file:line` prefix for traceability. In the GTK GUI,
Python `log_msg` routes to the info panel instead of stderr.

When the `ZFSUTILITIES_LOG_FILE` environment variable is set, both bash and
Python `log_msg` append the formatted message to that file. All messages are
written to the file regardless of priority, and every stored line carries a
`[hostname]` tag right after its timestamp so a line read anywhere names the
host that wrote it. `ZFSUTILITIES_LOG_INHERIT` is
honored **only** by bash subprocesses so they do not create a competing log.

In the GTK GUI, `BackupRunner.prepare_session_log()` creates the session file
and exports `ZFSUTILITIES_LOG_FILE` before any pre-start messages are emitted.
`ZFSUTILITIES_LOG_INHERIT=Y` is passed via `child_env` to bash subprocesses;
`BackupRunner` reads raw stdout/stderr from the subprocess pipes and writes
every line to the session log file, making it the single writer. This prevents
duplicate lines, captures raw output (dataset lists, `zfs receive` progress,
separators, etc.), and keeps GUI infrastructure messages from leaking into
session logs.

## Interactive Prompts

Jobs launched by the GUI must ask questions through the input-hold helpers so
the question is held on screen with an action number and the operator's answer
is routed back to the exact job that asked:

- **Bash** (after `bashinit` is sourced): `ask_yn "Question?" ["Y"|"N"]` for
  yes/no (returns 0 for yes, 1 for no), and `ask_line "Prompt:" [varname]` for
  any other single-line answer (stores the answer in `varname`, default
  `REPLY`; returns `read`'s exit status). Do not write raw `read -rp` prompts
  in code the GUI can run.
- **Python** (for jobs and user scripts the GUI launches): `import input_hold`
  (the GUI puts its package on `PYTHONPATH` for child processes), then
  `input_hold.ask_yn("Question?")` or `input_hold.ask_line("Prompt:")`.

Both helpers emit two side-channel marker lines on stderr —
`ZFSU-INPUT-REQ|<uuid>|<prompt text>` before the read and
`ZFSU-INPUT-ACK|<uuid>` after it returns — but only when
`ZFSUTILITIES_INPUT_HOLD=Y`. `BackupRunner._spawn_process` sets it for every
job it launches, and the Schedule tab's Run Now passes it to the profile
runner. In any other context (terminal, cron) the helpers prompt normally
and emit nothing. `ask_yn` re-asks invalid answers under the same uuid, so a
held message keeps its action number; `ask_line` is stateless, so a call site
that re-asks in its own loop takes a new number. Prompt text must be a single
line — the runner splits the stream on newlines before parsing markers. The
runners (`BackupRunner` for tab jobs, `profile_run.ProfileRun` for Run Now)
intercept the markers before display and session-log writes and
forward them to the GUI registry; the markers themselves never appear in logs
or in the GUI. Every class that presents a job to the registry offers the
same runner face — `label`, `running`, `step_active`, `send_input()`,
`log_input()` — and ends with a `clear` event so no held message outlives
its process.

Two-node scripts that hand off with `exec ssh -t` lose the variable (ssh
does not forward it), so the delegated run would fall back to plain prompts.
Every delegation site therefore prepends `$(input_hold_env_prefix)` (a
`bashinit` helper) to the remote command — it expands to
`ZFSUTILITIES_INPUT_HOLD=Y ` under the GUI and to nothing otherwise, leaving
terminal invocations byte-identical.

### Unanswered questions and closed channels

Every "can anyone answer?" decision goes through one bash test,
`stdin_is_interactive` (in `bashinit`). It is true when stdin is a terminal
and the operator has not stopped answering the run. The prompt helpers, the
lock manager's conflict menu, and the send/receive decision gates all use it.
Do not test `[[ -t 0 ]]` directly for that decision.

Two rules guard a held question:

- **Bound.** A launcher may set `ZFSUTILITIES_INPUT_HOLD_TIMEOUT` (whole
  seconds). Only the profile runner sets it, for Run Now. A question that
  gets no answer in time is released with the reason `unanswered`: the ACK
  becomes `ZFSU-INPUT-ACK|<uuid>|unanswered`, and the helper logs
  `WARN: No answer within <N>s; continuing unattended like a scheduled run`.
  It then creates the file named by `ZFSUTILITIES_UNATTENDED_MARKER`. While
  that file exists the run asks nothing: `ask_yn` returns its default, and
  `ask_line` returns the status of an unanswered question.
- **Closed channel.** A held read that finds the launcher gone ends the job.
  The helper logs `FATAL: Input channel closed at a prompt; aborting` and
  exits with status 9, the lock-abort code; the job's exit traps release its
  locks. An end-of-file typed on a live channel is different: it is an empty
  answer. When the launcher's terminal itself closes (the GUI died), the
  kernel sends the step the hangup signal first — every profile-runner
  step is a session leader, so that terminal is its controlling terminal —
  and the step ends before the read returns. Its exit traps still run, and
  the profile runner records the hangup as a closed channel (rc 9).

A call site whose empty default would start an unbounded wait must check
`_input_unattended` right after its prompt. The lock manager's conflict menu
is the example. Its default is "wait", so an unanswered menu sends the next
pass into the bounded headless wait instead.

## Message Priorities

Messages may begin with one of the following priority tokens (lowest to
highest):

```
DEBUG:  VERB:  INFO:  WARN:  FATAL:  [none]
```

`log_msg` sends every message to the GUI sink and to the session log file. On
a terminal it also prints every message, unless a driving script sets the
`ZFSUTILITIES_MSG_LEVEL` gate (see
[Terminal message-level gate](architecture.md#terminal-message-level-gate)).
Viewing-time filtering by priority is performed by the GUI log viewers, not by
`log_msg`. The main info panel and the Logs tab viewer each have an
independent **Level** selector. A message without a recognized prefix uses the
implied "(none)" level and is always displayed.

## Variable Scoping

Bash functions share the global namespace. Use `local` for all variables that
should not leak to callers:

```bash
function myfunc {
    local myvar anothervar
    ...
}
```

**Exception**: Output variables that callers are expected to read (like
`$fsarray`) are intentionally global and should **not** be declared `local`.

## Array Parameters

Use arrays for include/exclude lists:

```bash
includes=('proxmox')
excludes=('temp/temp' 'fivebays/scratch')
```

Empty arrays: `includes=()`, `excludes=()`.

# 

## Coding Style

- Use `[[ ]]` for conditionals (not `[ ]`)
- Use `${var%%/*}` for parameter expansion instead of `awk -F'/' '{print $1}'`
  where readable
- Likewise prefer parameter expansion or a `case` glob over `grep -oP '…\K…'`
  for extracting fields from command output (e.g. `${line#*lun}` +
  `${rest%%[!0-9]*}` for a `lunN` token, or word-splitting a line and matching
  `iqn.*` for an IQN). This avoids the PCRE dependency and keeps remote
  heredocs portable. Plain `grep -F`/`grep -oE` remain fine.
- Prefer `local var1 var2` over separate `local` declarations when grouping
  related variables
- Match `if`/`fi`, `for`/`done`, `while`/`done` — never leave dangling blocks

## Documentation Changes

The rendered website under `docs/site/` is generated from the Markdown
sources in `docs/docs/` by MkDocs. Generated `docs/site/` files are not tracked
in git. After editing any documentation source file, or after changing `VERSION`,
run:

```bash
cd "docs"
mkdocs build
```

This updates `site/` (including the footer version stamp, which is injected
from `VERSION` by `hooks/version_stamp.py`). The generated files should not be
committed.

If you are still deciding the release version, you can delay the `mkdocs build`
until after `VERSION` and `changelog.md` are final, then rebuild once before
testing the embedded docs viewer or deploying.

The embedded docs viewer requires a built site. On a fresh repo checkout used
for GUI development, run `mkdocs build` in `docs/` before opening the viewer,
or run `startdocserver`, which rebuilds `docs/site/` each time it starts or
restarts the server. Production deployments do not require a manual build:
`deploy-version` (called by both installers) rebuilds `docs/site/` in the
versioned installation directory automatically.

## Committing Changes to `bashinit`

`bashinit` lives in the project root. When you modify it, two locations may need
updating:

**`/root/bashinit`** — This is **auto-managed** by `deploy-version` and
`switch-version` as a symlink pointing to `current/bin/bashinit`. You do not
need to copy it manually. Running `deploy-version` (or `switch-version`) will
update the symlink to track the active version automatically.

**`~/bashinit`** — Symlink here only for **local development** when running scripts
from the repository without `sudo`:

```bash
ln -sfn /path/to/repo/bin/bashinit ~
```

Never overwrite `/root/bashinit` with a regular file — doing so breaks the
symlink tracking and prevents version switching from working correctly.
