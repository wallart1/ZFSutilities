# Coding Policies

These policies apply to all new and modified code in the ZFS Utilities project.
They complement the project-specific [Conventions](conventions.md) with general
style and safety rules for Bash and Python.

---

## Bash

### Core Principles

A good Bash coding style emphasizes **readability, maintainability, and
reliability**.  The goal is to write scripts that are easy to understand, debug,
and extend — both for yourself and others.

Key foundational practices:

- **Orchestrator exemption**: User-invoked top-level orchestrator scripts
  (for example `zfsdailybackup`) may contain installation-specific hostnames,
  pool names, and paths — they are configured by editing the script's own
  variables (or via the `zfsoverrides` mechanism) for a specific deployment.
  Reusable helpers, sourced libraries, and any code invoked by the GUI must
  not hard-code installation-specific data. User-customizable orchestrator
  templates like `zfsdailybackup` also set **no** `set -euo pipefail` line:
  sites are expected to edit them, and site edits must not be subjected to
  bash strictness.
- **Use `set -euo pipefail`** at the start of scripts to enable strict error
  handling:
    - `set -e`: Exit immediately on any command failure.
    - `set -u`: Treat unset variables as errors.
    - `set -o pipefail`: Ensure pipelines fail if any component fails.
- **Sourced libraries carry no `set` line.** Files that only define
  functions for other scripts to source (`zfslockmanager`,
  `zfs-diagnose-busy`, `zfssnapbuild`, `zfsbuildfsarray`, the `lib/`
  libraries) must not set `set -euo pipefail` themselves: the line would
  leak strict mode into every sourcing shell, including non-strict
  callers and the test harness. Strictness belongs to the orchestrator;
  library functions must tolerate strict callers instead — default unset
  reads with `${var:-}`, guard unset-array length checks, and fence
  post-decrement counters (`((i--)) || true`). Global arrays declared in
  libraries must use `declare -gA name=()` — the initializer is not
  optional: a declare executed in `source_helper`'s function frame
  leaves an element-less array that `set -u` callers cannot length-check
  (`${#name[@]}` aborts with "unbound variable").
- **Default every field of an array filled by `read -a`.** `read -a` drops a
  trailing empty field, so a record whose last column is empty arrives one
  field short, and a bare `${fields[6]}` of that column aborts a strict
  script "unbound variable". Read each field as `${fields[N]:-}`;
  `tests/test-strict-mode` enforces it. A suite that sources a strict
  script and then relaxes strict mode cannot see such an abort: run the
  function under test in a subshell with `set -euo pipefail` to.
- **Default every read behind a terminal check.** A branch gated on
  `[[ -t 0 ]]` runs in terminal and GUI sessions only; the test suites
  feed stdin from a pipe, so they never execute it. An unset read there
  (`[[ -t 0 && "$VAR" != "Y" ]]`) therefore passes every suite and aborts
  a strict caller in production. Two fences cover the case:
    - `tests/pty_run.py` runs a test child with a pseudo-terminal on stdin,
      so a suite can exercise the branch.
    - `test-strict-mode` rejects any bare read of a `ZFSUTILITIES_*` or
      `ZFSLOCK_*` variable that no bash file assigns. Read such a variable
      as `${VAR:-}`.
- **Prefer `[[ ]]` over `[ ]`** for conditionals — more reliable and supports
  pattern matching.
- **Use `$(...)` for command substitution**, never backticks, for better nesting
  and readability.
- **Quote variables** using `"${var}"` to prevent word splitting and globbing
  issues.

Start each script file with:

```bash
#!/usr/bin/bash
set -euo pipefail

source ~/bashinit
bashinit
```

This initializes basic runtime variables and sources commonly-used functions.

### File and Naming Conventions

- **Shebang**: Use `#!/usr/bin/bash` unless portability across systems is
  required, in which case `#!/usr/bin/env bash` is acceptable.
- **File extensions**: Do not use an extension.
- **Variable naming**: Use lowercase for local and global variables (`my_var`),
  uppercase for environment/exported variables (`PATH`, `LOG_LEVEL`), and avoid
  all-caps for user-defined non-exported variables.
- **Function naming**: Use lowercase with underscores: `start_server`,
  `cleanup_temp_files`.

### Error Handling, Safety, and Messaging

- **Direct errors and messages to `log_msg()`** (provided by `bashinit` for
  bash, or `logging_config.py` for Python). Each message should begin with a
  priority:

    ```
    DEBUG   VERB   INFO   WARN   FATAL
    ```

    `FATAL` has the greatest importance.  By default the `file:line:` prefix is
    omitted when output goes to a terminal; pass `--long-prefix` (or
    `long_prefix=True` in Python) if the source location must be visible.

- **Check command exit codes** and handle failures gracefully.
- **Use traps** for cleanup on exit, especially when using temporary files:

    ```bash
    cleanup() {
        rm -f /tmp/myscript.tmp
    }
    trap cleanup EXIT
    ```

- Avoid `eval` unless absolutely necessary, due to security risks.

### Code Readability and Structure

- **Indent with 4 spaces**, never tabs.
- **Limit line length to 100 characters**.  Break long commands with backslashes:

    ```bash
    command --option1 value1 \
            --option2 value2 \
            --option3 value3
    ```

- **Format pipelines clearly**:

    ```bash
    command1 | \
    command2 | \
    command3
    ```

- **Regular expressions**: Avoid regular expressions when possible. All regular
  expressions longer than 10 characters must be profusely documented in the code
  comments.

- Use **long option names** when clarity is needed:

    ```bash
    rm --recursive --force -- "${dir}"
    ```

### Functions and Modularity

- **Use functions** to group related logic and improve readability. Functions should generally have more than one calling site. Small readability helpers or functions created for direct unit testing may have a single call site; avoid splitting out a helper when it only wraps a single expression used once.
- **Declare variables as `local`** inside functions:

    ```bash
    greet() {
        local name="${1}"
        echo "Hello, ${name}"
    }
    ```

  **Exception**: output variables that callers read (like `$fsarray`) are
  intentionally global and should **not** be declared `local`.

- Apply the **Single Responsibility Principle**: each function should do one
  thing.
- For complex conditions, create named functions:

    ```bash
    is_help_requested() {
        [[ "$1" == "-h" || "$1" == "--help" ]]
    }
    ```

- **Use the control-flow primitive that matches the context:**

    1. **Inside a function** — use `return` (with an explicit code when not 0).
       Functions must not use `exit`, because `exit` inside a function kills the
       whole process and is hazardous when the function is sourced and called
       from a test or another script.

       ```bash
       do_something() {
           if [[ -z "$1" ]]; then
               log_msg "WARN: missing argument"
               return 1
           fi
           # ...
           return 0
       }
       ```

    2. **Top level of a script executed directly** — use `exit`. This is normal
       Bash and is safe because the dual-mode guard
       `if calledbybash; then main "$@"; fi` prevents top-level code from
       running when the script is sourced.

       ```bash
       if calledbybash; then
           main "$@"
       fi

       main() {
           if [[ "$1" == "--help" ]]; then
               usage
               exit 0
           fi
           # ...
       }
       ```

    3. **Top level of a dual-mode script** (designed to be sourced or executed,
       or lacking a `calledbybash` guard) — use `bashreturn` so a sourcing
       caller regains control and a direct execution exits cleanly.

       ```bash
       if [[ "$1" == "" ]]; then
           log_msg "FATAL: argument required"
           source "$(find_zfsutility_script bashreturn)" 8
       fi
       ```

    4. **Fatal termination from a sourced helper/function** where returning an
       error code is impractical — use `bashfatal` or the `die` helper. This
       terminates the entire process even when the caller is sourced, so reserve
       it for truly unrecoverable errors.

       ```bash
       source "$(find_zfsutility_script bashfatal)" 8
       ```

- `bashreturn` is not a general replacement for `return` inside functions.
  `bashfatal` is not a general replacement for `exit` at the top level of an
  executed script.

### Project Initialization and Sourcing

- Start scripts with the standard initialization, which bootstraps from the
  script's own directory and falls back to the deployed `~/bashinit`:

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

- Use `source_helper <name>` (provided by `bashinit`) to load sibling helpers
  (e.g. `rootcheck`, `zfslockmanager`) via `find_zfsutility_script`, rather than
  `source $mydir/<name>`.

- Node-aware scripts (those that interact with the storage/compute hosts) add
  `node-lib.sh` between `bashinit` and `rootcheck`, with a `NODE_LIB`
  environment override so tests can point at the library explicitly:

  ```bash
  NODE_LIB="${NODE_LIB:-$(find_zfsutility_script node-lib.sh)}"
  source "$NODE_LIB"
  ```

- Use `usage()` for argument errors, showing help and exiting.

- Use the dual-mode guard for scripts that define reusable functions, so they
  can be sourced by the test harness without running:

  ```bash
  if calledbybash; then myfunc "$@"; fi
  ```

- **Do not `export -f log_msg`** into subshells (e.g. `xargs` or `parallel`).
  `log_msg` depends on internal helper functions and an associative array that
  `export -f` does not propagate. Instead, `source ~/bashinit` inside each
  subshell so `log_msg` and its dependencies are fully initialized.

- `log_msg` (and the other caller-frame helpers in `bashinit`, such as
  `msg_prefix` and `calledbybash`) is safe to call at the top level of a
  payload shipped to the other node over ssh (`ssh ... "bash -s"` with the
  payload on stdin): a stdin script's top-level frames carry no
  `BASH_SOURCE` entry, so the long prefix falls back to `zfsutilities:`
  instead of a file:line. Payload authors must not re-introduce bare
  `${BASH_SOURCE[1]}` reads — under `set -u` they abort the remote shell.

### Project-Specific Patterns

- Any code path that creates a ZFS snapshot must hold a `w` lock on the target
  dataset (via `zfslockmanager` or `zfs_lock_manager`) before calling
  `zfs snapshot`. This prevents concurrent jobs from creating out-of-sequence
  snapshots that would force an incremental receive with `-F` to roll back.

- Probe dataset existence with the command's exit status:
  `zfs list -H -o name "$ds" >/dev/null 2>&1`. Do not pipe the listing into
  `grep -qxF`. Real `zfs` already fails the listing for a missing dataset,
  so the pipeline adds nothing in production. Under the test harness the
  mock `zfs` is a shell function, and a piped call forks a producer and a
  consumer; a fork failure under parallel-suite load then reads as
  "dataset missing" (the one-per-batch flake class).

- Use arrays for include/exclude lists: `includes=('proxmox')`,
  `excludes=('temp/temp')`; empty arrays are `includes=()`.

### Commenting and Documentation

- **Start each script with a header comment**:

    ```bash
    #!/usr/bin/bash
    #
    # Script: backup_db
    # Description: Performs hot backups of Oracle databases
    # Usage: ./backup_db [target_dir]
    #     $1      First argument
    #     $2      Second argument ... etc.
    #     $var1   Global variable used by this script. List them all.
    # Returns: 0 on success, 1 on failure
    ```

    Give complete and accurate descriptions for each argument and global
    variable in the header.

- **Comment non-obvious logic**, not every line.
- **Document functions** with purpose, arguments, and outputs.

### Security and Best Practices

- **Never use `sudo` with output redirection** directly; use `tee`:

    ```bash
    # Wrong:
    # sudo echo "data" > /root/file

    # Correct:
    echo "data" | sudo tee /root/file > /dev/null
    ```

- **Avoid SUID/SGID scripts** due to inherent security flaws.
- **Prefer absolute or explicitly relative paths** (`./script.sh`,
  `${PWD}/data`).
- **Use `log_msg` instead of `echo`** (bash) or **`print()`** (Python) for
  consistent, portable output.
- **Never use absolute line numbers when editing files** Instead, use surrounding context to locate the editing target location.

---

## Python

### Core Principles

The standard style guide for Python is
**[PEP 8](https://pep8.org/)**, which emphasizes **readability and
consistency**.  The core principle is that code is read far more often than it is
written.

Key foundational rules:

- **Indentation**: Use **4 spaces per level**, never tabs.
- **Line length**: Limit lines to **100 characters**.
- **Whitespace**: Avoid extraneous spaces inside parentheses, brackets, or
  around `=` in keyword arguments.
- **Imports**: Each on separate lines, grouped as: standard library, third-party,
  local modules. Use absolute over relative imports.

### Naming Conventions

- **Variables and functions**: `lowercase_with_underscores`
- **Constants**: `UPPERCASE_WITH_UNDERSCORES`
- **Classes**: `CapWords` (PascalCase)
- **Modules**: `short_lowercase_names` (underscores allowed)
- **Private members**: `_single_leading_underscore`
- **"Magic" methods**: `__double_underscores__`

Avoid single-letter names like `l`, `O`, `I` due to visual ambiguity.

### Code Layout and Structure

- **Blank lines**: Two before top-level functions/classes, one between methods.
- **Line continuation**: Prefer implicit continuation inside parentheses,
  brackets, or braces over backslashes.
- **Binary operators**: Break **before** the operator for readability:

    ```python
    total = first_variable + second_variable - third_variable
    ```

### Comments and Documentation

- **Regular expressions**: Avoid regular expressions when possible. All regular expressions longer than 10 characters must be profusely documented in the code comments.
- **Block comments**: Start with `# ` and explain intent, not code.
- **Inline comments**: Use sparingly, with at least two spaces before `#`.
  Briefly explain intent and non-obvious code.
- **Docstrings**: Use triple quotes (`"""`) for modules, classes, functions.
  Follow PEP 257:

    ```python
    def add(a, b):
        """Return the sum of a and b."""
        return a + b
    ```

### Logging

All Python modules import `log_msg` and use it for all output.  It is defined
in `logging_config.py` and re-exported by `backup_config.py`; either import
path is valid:

```python
from logging_config import log_msg

log_msg("INFO: backup started")
log_msg("WARN: something unexpected")
log_msg("DEBUG: variable =", value)
```

- Priority levels: `DEBUG` < `VERB` < `INFO` < `WARN` < `FATAL` < none
- Messages without a recognized `LEVEL:` prefix use the implied "(none)" level
  and are always displayed in the log viewers
- `log_msg` records every message in the session log and the GUI sink;
  viewing-time filtering is done by the GUI log viewers. Terminal output alone
  can be gated by a driving script through `ZFSUTILITIES_MSG_LEVEL` (see
  [Terminal message-level gate](architecture.md#terminal-message-level-gate))
- Default threshold is `INFO` (controlled by the `msg_level` environment
  variable)
- When `ZFSUTILITIES_LOG_FILE` is set, both bash and Python `log_msg` append
  the formatted message to that file as
  `{timestamp} [{hostname}]  {file}:{line}: {message}` — every stored line
  names the host that wrote it
- `ZFSUTILITIES_LOG_INHERIT=Y` is passed to bash subprocesses so they do not
  create a competing session log; the Python runner remains the single writer
- In the GUI, messages route to the info panel; in CLI mode they go to `stderr`
- Each line is prefixed with `file:line:` via `inspect`

### Programming Recommendations

- **Comparisons to `None`**: Use `is None` or `is not None`, not `==`.
- **Boolean checks**: Prefer `if x:` over `if x == True:`.
- **Function design**: Prefer explicit parameters over `*args` or `**kwargs`
  unless necessary.
- **Mutable defaults**: Avoid them:

    ```python
    # Wrong
    def append_to(item, target=[]):
        target.append(item)
        return target


    # Correct
    def append_to(item, target=None):
        if target is None:
            target = []
        target.append(item)
        return target
    ```
- **Never use absolute line numbers when editing files** Instead, use surrounding context to locate the editing target location.
- **Single-call-site helpers**: Functions should generally have at least two
  calling sites. Small readability helpers or functions created for direct unit
  testing may have a single call site; avoid splitting out a helper when it
  only wraps a single expression used once.
- **Config migrations never raise**: `config_core.load_config()` calls
  `run_migrations()` with no exception handling, and the GUI, the profile
  runner, and logging all load the config through it. A migration that meets
  a section of the wrong type treats that section as empty; a raise would
  keep every consumer from starting. The 32 → 33 migration is the pattern,
  pinned in `test_config_migrations.py` and `test_config_core.py`.
- **GTK TreeView Ctrl-click toggling is focus-gated**: GTK 3 skips the
  ctrl-click selection toggle when the tree view does not already hold
  keyboard focus (the toggle helper returns early on `!has_focus`, and GTK
  grabs focus only at the end of its own gesture handler — one click too
  late), so an unfocused view needed two Ctrl-clicks to deselect a row.
  Every selectable TreeView must be wired through
  `gui_helpers.enable_ctrl_click_deselect` at creation; it grabs focus on
  the press, before the view's bubble-phase gesture, so one Ctrl-click
  toggles immediately. Views with selection mode NONE are exempt.
  `test_ctrl_click_wiring.py` enforces the wiring for new tables, and the
  unwired control view in `ctrl_click_realized_check.py` acts as a
  sentinel for GTK itself changing this behavior.
- **Modal dialogs are displayed through `gui_helpers.run_dialog`**: a modal
  dialog must never be shown by calling `.run()` at the call site.
  `run_dialog` wraps the call and dims every other toplevel window for as
  long as the dialog blocks input: `gui_helpers._ModalSheet` wraps the
  window's content widget in a `Gtk.Overlay` and lays a translucent black
  layer (alpha `gui_helpers.MODAL_DIM_DARKNESS`) over it, inside the
  window; on close the same content widget is put back as the window's
  direct child; nested dialogs dim their parent dialog the same way. The
  sheet is a visual cue only — insensitive and passed through by the
  overlay — so the modal grab stays the one thing that blocks input. `gui_helpers.dimmed_modal` covers the
  rare modal that is shown with `show()` instead of `run()` (the
  datasets-page expand-rows progress dialog). `test_modal_dim_wiring.py`
  audits `python/` so a new dialog cannot bypass the dimming: apart from
  `subprocess.run` and the application's own `app.run(None)`, the only
  `.run()` left is the single passthrough inside `run_dialog`.
  The sheet must never be a window of its own: a separate top-level
  sheet is at the window manager's mercy (the first design was stacked
  over the modal, took its mouse, and followed the user to every
  workspace — the j28-gui-modal-sheet ITF journey is the judge for that
  class of failure, because a bare Xvfb has no window manager to show
  it). Everything that can fail is built before the target window is
  touched, so a failure leaves the window exactly as it was; a window
  with no single content widget is simply not covered; never let a sheet
  failure reach the dialog.

### Linting

The Python code base is checked with **[Ruff](https://docs.astral.sh/ruff/)**.
Configuration lives in `pyproject.toml` at the repository root:

```toml
[tool.ruff]
line-length = 100
target-version = "py310"
```

Run the checker from the repository root:

```bash
ruff check .
```

A small set of rules is intentionally ignored in `pyproject.toml` because they
conflict with project conventions (for example, naive datetimes are used
deliberately throughout the GUI and tests, and broad exception handling is kept
for callbacks, cleanup, and worker threads).

The Bash code base is checked with **[ShellCheck](https://www.shellcheck.net/)**.
Configuration lives in `.shellcheckrc` at the repository root.  A few rules are
disabled project-wide because they are false positives for the project's
intentional patterns:

- `SC1090` / `SC1091` — ShellCheck cannot follow sources resolved at runtime by
  helpers such as `find_zfsutility_script` and `source_helper`.
- `SC2015` — Compact `A && B || C` constructs are used intentionally.
- `SC2029` — `echo`/`printf` strings contain intentional escape sequences and
  SSH command payloads.
- `SC2030` / `SC2031` — Variables are intentionally modified inside subshells
  and function overrides used by the test harness.
- `SC2154` — Globals such as `mydir` and `fsarray` are assigned by sourced
  libraries (`bashinit`, `node-lib.sh`, `zfsbuildfsarray`, etc.).
- `SC2317` — Functions appear unreachable when they are invoked indirectly
  (e.g. by name from a sourced helper or heredoc).

Run ShellCheck from the repository root on the bash modules and tests
(`bin/watchall`, `lib/pace_stream.py`, and the Python scripts under
`share/dev/` are not shell; the `find` commands exclude them, and
`lib/*.sh` keeps the pacer out of the glob, so the extension-less bash
helper `lib/rsync-paced-rsh` is named explicitly; `share/maintenance` is
listed through `find` as well, so a new operator script there is checked
from its first day). The guest-side staging and GUI-driver scripts under
`tests/integrated/survey/` are shell as well and lint with the rest:

```bash
shellcheck -S warning \
    $(find bin -maxdepth 1 -type f ! -name watchall) \
    lib/*.sh lib/rsync-paced-rsh tests/test-* tests/integration/* \
    tests/integrated/itf tests/integrated/lib/*.sh \
    tests/integrated/journeys/*.journey \
    tests/integrated/journeys/survey-lib.sh \
    tests/integrated/survey/*.sh \
    $(find share/dev -maxdepth 1 -type f ! -name '*.py') \
    $(find share/maintenance -maxdepth 1 -type f)
```

When a warning cannot be avoided without changing behavior (for example, a
global set intentionally for a sourced helper, or intentional word splitting of
a shell option string), suppress it with a per-line
`# shellcheck disable=SCXXXX` comment that explains why.

Continuous integration runs the two ruff checks and this ShellCheck command
on every push and pull request (`.github/workflows/tests.yml`, the `lint`
job). It installs ruff from `requirements-dev.txt`, which pins the version
exactly, so CI judges a change by the same format rules as the machine that
wrote it; a newer ruff is a reviewed change to that pin. ShellCheck is the
runner image's own package, 0.9.0.
