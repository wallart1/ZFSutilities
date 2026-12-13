#!/usr/bin/bash
# transfer-lib.sh
# Shared ZFS send/receive transfer helpers used by zfs-send-receive and
# zfs-migrate-send.
#
# This library is sourced at the file level by both scripts so that:
#   - zfs-send-receive can do resumable, rate-limited, pv-instrumented
#     replication for backup/restore.
#   - zfs-migrate-send can do the same for one-shot Migrate Pool copy steps.
#
# Rate limiting and progress display are separate pipeline stages: pv only
# instruments progress (-pterb/-fpterb); the python pacer lib/pace_stream.py
# (flat deadline pacing — a stall forfeits its budget rather than buying a
# later burst, which is all pv -L ever guaranteed) enforces the effective
# rate: the minimum of the optional $transfer_rate_limit and every
# per-enclosure cap (lib/enclosure_rate.py — the shared resolver) of every
# enclosure touched by the transfer's source and destination pools. An
# enclosure cap applies on its own, so transfers without an activity limit
# (sever-vm-clone's engine copies) are capped too. Resolver failures fail
# open: a loud WARN and the activity limit as before caps existed, never a
# blocked transfer.
#
# A resumed transfer can be refused because a receive is still writing the
# destination. The helpers that classify that refusal and wait for the
# receive are shared by both engines; the wait is bounded by two caller
# tunables with defaults: $resume_live_receive_wait_seconds (120; 0 = do
# not wait) and $resume_live_receive_poll_seconds (5).
#
# The library loads its own dependency (bashinit) — but only when the
# harness functions are actually missing: every consumer sources bashinit
# first, a re-run would clobber the session log, and strictly remote
# contexts (clone-vm's storage-side heredoc) may have no ~/bashinit at all.

if [[ $(type -t log_msg 2>/dev/null) != "function" ]]; then
    source ~/bashinit
    bashinit
fi

# Abort (discard) a receive resume token on a destination dataset.
# Dry-run aware: honors the caller's $dryrun ('N' = really abort).
# Usage: transfer_abort_resume_token <dest>
# Returns: 0 after the dry-run line or a discarded token; otherwise the exit
#          status of `zfs receive -A`, whose error text is on stderr. The
#          dataset then keeps its partial receive and its token: the caller
#          decides what a failed discard means for its run.
function transfer_abort_resume_token {
    local dest="$1"
    if [[ ${dryrun:-N} != 'N' ]]; then
        log_msg "INFO: Dry-run: Would abort resume token on $dest"
    else
        zfs receive -A "$dest"
    fi
}

# Classify the error text of a failed `zfs send -nP -t <token>` dry-run, or
# of a resumed receive that refused to start.
# Usage: transfer_resume_token_stale <errtext>
# Returns: 0 when the token is known-stale/invalid, 1 otherwise.
function transfer_resume_token_stale {
    local errtext="$1"
    [[ "$errtext" == *"no longer exists"* \
        || "$errtext" == *"@--head--"* \
        || "$errtext" == *"Invalid argument"* \
        || "$errtext" == *"does not match"* \
        || "$errtext" == *"destination has been modified"* \
        || "$errtext" == *"resume token is corrupt"* ]]
}

# Classify the error text of a resumed transfer that failed to start.
# Usage: transfer_refused_by_live_receive <errtext>
# Returns: 0 when ZFS refused the resume because a receive is still running
#          on the destination, 1 otherwise.
# `zfs receive` prints this text for the kernel's EBUSY from the resume
# begin check (dmu_recv_resume_begin_check), returned in one case only:
# "Check if the receive is still running. If so, it will be owned." The
# token property is also present while that receive runs (the state is saved
# when it begins), so the property alone cannot tell a running receive from
# an interrupted one.
function transfer_refused_by_live_receive {
    local errtext="$1"
    [[ "$errtext" == *"cannot receive resume stream"* \
        && "$errtext" == *"partially-complete state"* ]]
}

# Classify the error text of a resumed transfer that failed to start.
# Usage: transfer_refused_unusable_token <errtext>
# Returns: 0 when ZFS refused to start the resumed receive and its text says
#          the saved partial state cannot be resumed from (a stale pattern on
#          the receive side), 1 otherwise. A transfer that broke mid-stream
#          is never classified here: its token must be kept.
function transfer_refused_unusable_token {
    local errtext="$1"
    [[ "$errtext" == *"cannot receive resume stream"* ]] \
        && transfer_resume_token_stale "$errtext"
}

# Seconds a process has been running, as "45s", "18m", or "2h18m".
# Usage: transfer_age_label <seconds>
function transfer_age_label {
    local _taa_s="${1:-}"
    [[ "$_taa_s" =~ ^[0-9]+$ ]] || { printf '?'; return 0; }
    if (( 10#${_taa_s} < 60 )); then
        printf '%ss' "$_taa_s"
    elif (( 10#${_taa_s} < 3600 )); then
        printf '%sm' "$(( 10#${_taa_s} / 60 ))"
    else
        printf '%sh%02dm' "$(( 10#${_taa_s} / 3600 ))" \
            "$(( 10#${_taa_s} % 3600 / 60 ))"
    fi
}

# The process table: "<pid> <seconds running> <command line>" per process.
# transfer_live_receive_processes is the kernel-facing read; tests stub it.
function transfer_live_receive_processes {
    ps -eo pid=,etimes=,args= 2>/dev/null || true
}

# Receive processes currently writing <dest>. A `zfs receive` command line
# ends with the dataset it writes, so a process counts when its command IS a
# receive (the table also lists `zfs send` and every command line that
# quotes one) and its last word is exactly <dest>. Prints one
# "<pid> <seconds running> <command line>" line per process, nothing when
# none.
# Usage: transfer_live_receives <dest>
function transfer_live_receives {
    local _tlr_dest="${1:-}" _tlr_line _tlr_pid _tlr_age _tlr_cmd
    local -a _tlr_lines=()
    mapfile -t _tlr_lines < <(transfer_live_receive_processes)
    for _tlr_line in "${_tlr_lines[@]}"; do
        [[ -n "$_tlr_line" ]] || continue
        # builtin read: the suites override read() around prompts, and word
        # splitting (not a prefix strip) absorbs the padded ps columns.
        builtin read -r _tlr_pid _tlr_age _tlr_cmd <<< "$_tlr_line"
        # Regex: ^(/[^[:space:]]*/)?zfs[[:space:]]+(recv|receive)([[:space:]]|$)
        # Purpose: The command line IS a zfs receive: from its first word, an
        #          optional absolute directory, then the word "zfs", then
        #          "recv" or "receive" as a whole word.
        # Examples: "zfs receive -s -u tank/a" -> match;
        #           "/sbin/zfs recv -u tank/a" -> match;
        #           "bash -c zfs send a | zfs recv b" -> no match (starts with
        #           bash); "zfs send -t 1-2-3" -> no match.
        [[ "$_tlr_cmd" =~ ^(/[^[:space:]]*/)?zfs[[:space:]]+(recv|receive)([[:space:]]|$) ]] \
            || continue
        [[ "${_tlr_cmd##* }" == "$_tlr_dest" ]] || continue
        printf '%s %s %s\n' "$_tlr_pid" "$_tlr_age" "$_tlr_cmd"
    done
    return 0
}

# Returns 0 when a receive process is writing <dest>, 1 when none is.
# Usage: transfer_receive_is_live <dest>
function transfer_receive_is_live {
    local -a _trl_lines=()
    mapfile -t _trl_lines < <(transfer_live_receives "$1")
    [[ ${#_trl_lines[@]} -gt 0 && -n "${_trl_lines[0]}" ]]
}

# Describe the receives writing <dest> for a log line, each as its pid,
# running time, and command line:
# "pid 123 (2h18m): zfs receive -s -u tank/ds", two separated by ", ".
# Prints nothing (and still returns 0) when no receive is visible.
# Usage: transfer_live_receive_label <dest>
function transfer_live_receive_label {
    local _tll_pid _tll_age _tll_cmd _tll_line _tll_label=""
    local -a _tll_lines=()
    mapfile -t _tll_lines < <(transfer_live_receives "$1")
    for _tll_line in "${_tll_lines[@]}"; do
        [[ -n "$_tll_line" ]] || continue
        builtin read -r _tll_pid _tll_age _tll_cmd <<< "$_tll_line"
        _tll_label+="${_tll_label:+, }"
        _tll_label+="pid ${_tll_pid} ($(transfer_age_label "$_tll_age")): ${_tll_cmd}"
    done
    printf '%s' "$_tll_label"
    return 0
}

# Pause between the checks of transfer_wait_live_receive; tests stub it.
function transfer_wait_sleep {
    sleep "$1"
}

# Wait, bounded, for the receives writing <dest> to end.
# Usage: transfer_wait_live_receive <dest> [wait_seconds] [poll_seconds]
#   wait_seconds  how long to wait at most; 0 = do not wait. Fractional
#                 seconds are allowed. Default $resume_live_receive_wait_seconds.
#   poll_seconds   pause between checks, greater than 0. Default
#                 $resume_live_receive_poll_seconds.
# Returns: 0 when no receive is writing <dest>; 1 when one still is when the
# bound expires. The wait is bounded twice — a wall-clock deadline and an
# iteration cap — so a stalled clock cannot make it unbounded.
function transfer_wait_live_receive {
    local _twl_dest="$1"
    local _twl_wait="${2:-${resume_live_receive_wait_seconds:-120}}"
    local _twl_poll="${3:-${resume_live_receive_poll_seconds:-5}}"
    # Regex: ^[0-9]+([.][0-9]+)?$   (both tunables)
    # Purpose: A non-negative number of seconds, whole or fractional — no
    #          sign and no unit suffix. Anything else takes the default.
    # Examples: "120" -> match; "0.5" -> match; "090" -> match (leading zeros
    #           allowed); "1m" -> no match; "-5" -> no match; "" -> no match.
    # Regex: ^0*([.]0*)?$
    # Purpose: Zero in every spelling, for the poll only (a pause of zero
    #          would spin): together with the number test above it refuses
    #          "0", "00", "0.0", "0." and ".0".
    [[ "$_twl_wait" =~ ^[0-9]+([.][0-9]+)?$ ]] || _twl_wait=120
    [[ "$_twl_poll" =~ ^[0-9]+([.][0-9]+)?$ && ! "$_twl_poll" =~ ^0*([.]0*)?$ ]] \
        || _twl_poll=5
    # Iteration cap = ceil(wait / poll): the precise bound for small values
    # (tests run it with a stubbed sleep). The deadline is the wall-clock
    # backstop; it rounds up so the cap, not the clock, ends a normal wait.
    local _twl_cap
    _twl_cap=$(awk -v w="$_twl_wait" -v p="$_twl_poll" \
        'BEGIN { print int((w + p - 0.000001) / p) }')
    # 10#: the number test above admits leading zeros, which bash would
    # otherwise read as octal ("08" is an arithmetic error).
    local _twl_deadline=$(( SECONDS + 10#${_twl_wait%%.*} + 1 ))
    local _twl_n=0
    while true; do
        transfer_receive_is_live "$_twl_dest" || return 0
        (( _twl_n++ >= _twl_cap )) && return 1
        (( SECONDS >= _twl_deadline )) && return 1
        transfer_wait_sleep "$_twl_poll"
    done
}

# $transfer_stderr_capture_file is set by callers that classify a failed
# transfer themselves (see transfer_do); $_transfer_recv_cmd then holds the
# receive command of that run, for _transfer_receive_captured.
declare -ga _transfer_recv_cmd=()

# Last pipeline stage in caller-classifies mode (see transfer_do): the
# receive with its stderr in $transfer_stderr_capture_file. exec keeps the
# process model of the plain pipeline (the stage IS the receive process); a
# shell function — the test suites' zfs mock — cannot be exec'd and runs as
# a child instead.
function _transfer_receive_captured {
    if declare -F "${_transfer_recv_cmd[0]}" >/dev/null 2>&1; then
        "${_transfer_recv_cmd[@]}" 2>"$transfer_stderr_capture_file"
    else
        exec "${_transfer_recv_cmd[@]}" 2>"$transfer_stderr_capture_file"
    fi
}

# Validate a receive resume token and report the remaining byte count.
# Usage: transfer_validate_resume_token <token>
# Output: on success, the remaining byte count (awk '/^size/ {print $2}');
#         on failure, the captured error text.
# Returns: 0 on success, 1 on failure (caller decides stale vs. unexpected
#          using transfer_resume_token_stale).
function transfer_validate_resume_token {
    local token="$1"
    local resumedata
    if ! resumedata=$(zfs send -nP -t "$token" 2>&1); then
        printf '%s\n' "$resumedata"
        return 1
    fi
    # awk '/^size/ {print $2}' — Extract remaining byte count from resume
    # token info.
    echo "$resumedata" | awk '/^size/ {print $2}'
}

# Build the pv argument array for a transfer into the global
# transfer_pv_args array — progress display ONLY; rate limiting is a
# separate lib/pace_stream.py stage (transfer_pace_args below).
# Usage: transfer_pv_args <datatosend> <use_pv>
#   use_pv='Y' + tty on stderr          -> -pterb -s <size>
#   use_pv='Y' + ZFSUTILITIES_LOG_INHERIT=Y -> -fpterb -s <size>
#   otherwise                            -> empty array (no pv in the pipeline)
function transfer_pv_args {
    local datatosend="$1" use_pv="$2"
    transfer_pv_args=()
    # Progress display: natural in terminal, forced in GUI, suppressed otherwise
    if [[ "$use_pv" = 'Y' ]]; then
        if [[ -t 2 ]]; then
            # Terminal available — natural progress display
            transfer_pv_args=(-pterb -s "$datatosend")
        elif [[ "${ZFSUTILITIES_LOG_INHERIT:-}" = "Y" ]]; then
            # Parent runner is capturing output — force output for parser
            transfer_pv_args=(-fpterb -s "$datatosend")
        fi
    fi
}

# Resolve the python pacing helper (lib/pace_stream.py) once into
# _transfer_pacer. The helper lives beside this library in every layout, so
# BASH_SOURCE's own directory is authoritative. Returns 1 when not found so
# a paced transfer fails loudly instead of silently running unlimited.
function transfer_pacer {
    local candidate
    if [[ -z "${_transfer_pacer:-}" ]]; then
        candidate="$(dirname "${BASH_SOURCE[0]}")/pace_stream.py"
        [[ -f "$candidate" ]] && _transfer_pacer="$candidate"
    fi
    [[ -n "${_transfer_pacer:-}" ]]
}

# Resolve the per-enclosure rate resolver (lib/enclosure_rate.py) once into
# _transfer_resolver — same layout law as the pacer: the helper lives beside
# this library in every layout, so BASH_SOURCE's own directory is
# authoritative. $ZFSUTILITIES_ENCLOSURE_RATE overrides the location for
# tests and unusual deployments. Returns 1 when not found; callers fail
# open, never fatally.
function transfer_resolver {
    local candidate="${ZFSUTILITIES_ENCLOSURE_RATE:-}"
    if [[ -n "$candidate" ]]; then
        # Re-check every call: tests repoint the env at per-test fakes, and
        # a vanished override must not leave a stale resolution behind.
        _transfer_resolver=""
        [[ -x "$candidate" ]] && _transfer_resolver="$candidate"
    elif [[ -z "${_transfer_resolver:-}" ]]; then
        candidate="$(dirname "${BASH_SOURCE[0]}")/enclosure_rate.py"
        [[ -x "$candidate" ]] && _transfer_resolver="$candidate"
    fi
    [[ -n "${_transfer_resolver:-}" ]]
}

# Resolve the effective rate for one transfer: the minimum of $1 (the
# per-activity rate limit, empty = unlimited) and every enclosure cap of
# the pools named by the remaining pool-or-dataset arguments (pool = first
# path component; empty arguments contribute nothing). Prints the winning
# rate (empty = unlimited). Fails open per campaign policy: a missing
# resolver or any resolver failure logs a loud WARN and prints the activity
# limit unchanged — a transfer never blocks on an enclosure-scan hiccup.
# Logs an INFO when an enclosure cap changes the pace.
function transfer_resolve_rate {
    local rate_limit="$1"
    shift
    local -a pools=()
    local target pool dup p
    for target in "$@"; do
        pool="${target%%/*}"
        [[ -n "$pool" ]] || continue
        dup=0
        for p in "${pools[@]}"; do
            [[ "$p" == "$pool" ]] && dup=1
        done
        [[ $dup -eq 0 ]] && pools+=("$pool")
    done
    if [[ ${#pools[@]} -eq 0 ]]; then
        # No endpoints name a pool (token-only oddity) — nothing to resolve
        # against; the activity limit stands alone.
        printf '%s' "$rate_limit"
        return 0
    fi
    if ! transfer_resolver; then
        log_msg "WARN: Enclosure rate resolution failed" \
            "(enclosure_rate.py not found); ignoring enclosure caps for this transfer"
        printf '%s' "$rate_limit"
        return 0
    fi
    local combined=""
    # The resolver's stderr flows straight through to the session log (its
    # own failure text lands right above the WARN below); only its stdout
    # is the rate, so discovery warnings can never corrupt the value.
    if ! combined=$("$_transfer_resolver" --min-with "$rate_limit" "${pools[@]}"); then
        log_msg "WARN: Enclosure rate resolution failed;" \
            "ignoring enclosure caps for this transfer"
        printf '%s' "$rate_limit"
        return 0
    fi
    if [[ -n "$combined" && "$combined" != "$rate_limit" ]]; then
        log_msg "INFO: Enclosure rate cap applied: ${combined}"
    fi
    printf '%s' "$combined"
}

# Build the pacing segment for a transfer into the global transfer_pace_args
# array: `python3 <pacer> <rate>` when the effective rate — the minimum of
# $transfer_rate_limit and the enclosure caps of the pools named by the
# send/recv targets — is non-empty, and empty otherwise (no pacing stage:
# byte-identical to the pre-cap pipelines). Returns 1 when a rate is active
# but the pacer cannot be resolved.
# Usage: transfer_pace_args <send_target> <recv_target>
function transfer_pace_args {
    transfer_pace_args=()
    local send_target="${1:-}" recv_target="${2:-}"
    local rate_limit
    rate_limit=$(transfer_resolve_rate "${transfer_rate_limit:-}" \
        "$send_target" "$recv_target")
    if [[ -n "$rate_limit" ]]; then
        transfer_pacer || return 1
        transfer_pace_args=(python3 "$_transfer_pacer" "$rate_limit")
    fi
}

# Run one zfs send | [pacer] | [pv] | zfs receive pipeline under pipefail.
# Usage: transfer_do <desc> <sendopts> <recvopts> <use_pv> <datatosend> \
#                    <send_target> <recv_target> [send_target2]
#   sendopts/recvopts are space-separated option strings; send_target is
#   omitted from the send command when sendopts contains -t <token> (the
#   token already encodes the snapshot). When the optional send_target2 is
#   non-empty, transfer_do assembles the incremental form
#   `zfs send <sendopts> -I <send_target> <send_target2>` — with -I as its
#   own argv word, never inside a short-option cluster (getopt would take
#   the next cluster character as -I's option-argument, and real zfs then
#   rejects the leftover snapshot names with "too many arguments").
# Logs "FATAL: <desc> failed. RC=N" on failure; caller-specific failure
# handling (lock release, exit codes, re-run hints) stays in the callers.
# Caller-classifies mode: when $transfer_stderr_capture_file names a file,
# the receive's stderr is written there and replayed to stderr once the
# pipeline has ended (pv's progress is never captured), and no FATAL line is
# logged — the caller reads the text and decides.
# Returns: the pipeline's exit status (nonzero on any pipeline failure).
function transfer_do {
    local desc="$1" sendopts="$2" recvopts="$3" use_pv="$4" datatosend="$5"
    local send_target="$6" recv_target="$7" send_target2="${8:-}"

    transfer_pv_args "$datatosend" "$use_pv"
    if ! transfer_pace_args "$send_target" "$recv_target"; then
        log_msg "FATAL: Rate limit set but pace_stream.py not found"
        return 1
    fi

    # Build option arrays without using read, so callers that override read
    # (for example, test mocks that auto-answer prompts) cannot corrupt the
    # option parsing. Briefly disable globbing and then restore the prior
    # shell option state.
    # `shopt -p` returns 1 whenever any listed option is off (the normal
    # state), so the capture needs `|| true`: without it a caller running
    # under `set -e` exits here silently, before any FATAL line is logged.
    local _save_glob
    _save_glob=$(shopt -p nullglob extglob failglob || true)
    local _noglob_was_set=0
    [[ "$-" == *f* ]] && _noglob_was_set=1
    set -f
    # shellcheck disable=SC2206
    # Intentional word splitting: $sendopts is a space-separated option string.
    local -a _sendopts=($sendopts)
    local -a send_cmd=(zfs send "${_sendopts[@]}")
    if [[ -n "$send_target2" ]]; then
        # -I as a standalone argv word — see the usage comment above.
        send_cmd+=("-I" "$send_target" "$send_target2")
    elif [[ "$sendopts" != *"-t"* ]]; then
        send_cmd+=("$send_target")
    fi

    # shellcheck disable=SC2206
    # Intentional word splitting: $recvopts is a space-separated option string.
    local -a _recvopts=($recvopts)
    local -a recv_cmd=(zfs receive "${_recvopts[@]}" "$recv_target")
    if [[ $_noglob_was_set -eq 0 ]]; then
        set +f
    fi
    eval "$_save_glob"

    # Caller-classifies mode: with $transfer_stderr_capture_file set, the
    # receive's stderr goes to that file instead of the log (it is replayed
    # below once the pipeline has ended, so the log loses nothing) and no
    # FATAL line is logged — the caller reads the text and decides. Only the
    # receive's stderr is captured; pv's progress stays live.
    local _capture="${transfer_stderr_capture_file:-}"
    local -a _recv_stage=("${recv_cmd[@]}")
    if [[ -n "$_capture" ]]; then
        _transfer_recv_cmd=("${recv_cmd[@]}")
        _recv_stage=(_transfer_receive_captured)
    fi

    # Enable pipefail just for the pipeline so a failing zfs send, pacer,
    # or pv is detected even when zfs receive exits 0; restore the prior
    # state after.
    local _save_pipefail
    _save_pipefail=$(set -o | awk '$1 == "pipefail" {print $2}')
    set -o pipefail
    # Capture the status with `|| _rc=$?` (not a bare pipeline followed by
    # `$?`) so a failing pipeline is also handled safely if a future caller
    # invokes transfer_do outside a condition context under `set -e`.
    # Pipeline order: the pacer sits between send and pv so pv's displayed
    # rate is the paced rate the destination actually receives.
    local _rc=0
    if [[ ${#transfer_pv_args[@]} -gt 0 && ${#transfer_pace_args[@]} -gt 0 ]]; then
        "${send_cmd[@]}" | "${transfer_pace_args[@]}" | pv "${transfer_pv_args[@]}" \
            | "${_recv_stage[@]}" || _rc=$?
    elif [[ ${#transfer_pace_args[@]} -gt 0 ]]; then
        "${send_cmd[@]}" | "${transfer_pace_args[@]}" | "${_recv_stage[@]}" || _rc=$?
    elif [[ ${#transfer_pv_args[@]} -gt 0 ]]; then
        "${send_cmd[@]}" | pv "${transfer_pv_args[@]}" | "${_recv_stage[@]}" || _rc=$?
    else
        "${send_cmd[@]}" | "${_recv_stage[@]}" || _rc=$?
    fi
    [[ "$_save_pipefail" != "on" ]] && set +o pipefail
    if [[ -n "$_capture" ]]; then
        # Replay what the receive printed (nothing when it printed nothing).
        if [[ -s "$_capture" ]]; then
            cat -- "$_capture" >&2
        fi
        return "$_rc"
    fi
    if [[ $_rc -ne 0 ]]; then
        log_msg "FATAL: $desc failed. RC=$_rc"
        return "$_rc"
    fi
    return 0
}

# Check that a destination pool has room for a transfer (10% margin, minimum
# 1 GiB buffer unless $space_check_min_buffer overrides it).
# Usage: transfer_check_space <datatosend> <dest_pool>
# Returns: 0 when space is sufficient or cannot be determined; 1 when the
#          space check fails (after logging the same WARN text as
#          zfs-send-receive's check_space_available).
function transfer_check_space {
    local datatosend="$1" dest_pool="$2"
    [[ $datatosend -le 0 ]] && return 0
    local dest_avail
    dest_avail=$(zfs get -Hp -o value available "$dest_pool" 2>/dev/null)
    # Regex: ^[0-9]+$
    # Purpose: Validate that dest_avail is a non-negative integer.
    # Examples: "12345678" -> match; "-1" -> no match; "" -> no match.
    [[ -z "$dest_avail" || ! "$dest_avail" =~ ^[0-9]+$ ]] && return 0
    local safety_margin=$(( datatosend / 10 ))
    # The minimum buffer is configurable (e.g., for integration tests on
    # small pools) but defaults to 1 GiB in production.
    local min_buffer="${space_check_min_buffer:-$(( 1024 * 1024 * 1024 ))}"
    [[ $safety_margin -lt $min_buffer ]] && safety_margin=$min_buffer
    local space_needed=$(( datatosend + safety_margin ))
    [[ $dest_avail -ge $space_needed ]] && return 0
    log_msg "WARN: Insufficient space on destination pool '$dest_pool'." \
        "\n\tData to send: $(echo "$datatosend" | numfmt --to=iec-i)" \
        "\n\tSpace needed (with 10% margin): $(echo $space_needed | numfmt --to=iec-i)" \
        "\n\tSpace available: $(echo "$dest_avail" | numfmt --to=iec-i)"
    return 1
}
