#!/usr/bin/env bash
# lockprobe-lib.sh — evidence trail for the itf run lock.
#
# The run lock (runlock-lib.sh) is a flock on fd 9 of the driver process:
# it must stay held for the driver's whole life, verdict-time guest
# teardown included.  When an observer reports "the lock is free but the
# run is still tearing down", this library is the record that settles it:
# every run that takes the lock writes
#
#   <run-dir>/lock-timeline.txt
#
# — timestamped snapshots taken at the run's phase boundaries and, in
# between, by a background sampler.  Each snapshot pairs the kernel's
# view of the lock (a flock probe, /proc/locks, fuser/lsof) with the
# recorded holder's view (pid alive, fd 9 pointing at the lock file) and
# the run's process tree, so "lock free while the holder lives" shows up
# as one greppable block.
#
# Everything here is observation only: every external call is bounded
# by `timeout`, every failure is swallowed, and nothing can change a
# run's verdict or return code.  The sampler is launched with fd 9
# closed, so it can never be the thing that keeps the lock held.
#
# Knobs (environment):
#   ITF_LOCKPROBE_INTERVAL  seconds between sampler snapshots (default 5;
#                           0 disables the sampler, phase snapshots stay)
#   ITF_LOCKPROBE_MAX       sampler lifetime cap in seconds (default
#                           14400); the sampler also ends when its run's
#                           process is gone

ITF_LOCKPROBE_PID="${ITF_LOCKPROBE_PID:-}"

# _itf_lockprobe_cmd <cmd...> — run one bounded probe command; its
# output is captured by the caller, a failure or timeout yields nothing.
_itf_lockprobe_cmd() {
    timeout 5 "$@" 2>&1 || true
    return 0
}

# _itf_lockprobe_indent — indent stdin two spaces; "(none)" when empty.
_itf_lockprobe_indent() {
    local text
    text="$(cat)"
    if [[ -z "$text" ]]; then
        echo "  (none)"
    else
        printf '%s\n' "$text" | sed 's/^/  /'
    fi
    return 0
}

# itf_lockprobe_snapshot <label>
#
# Appends one block to the run's lock-timeline.txt.  The block is built
# in memory and appended with a single write, so a concurrent sampler
# and a phase snapshot never interleave lines.
itf_lockprobe_snapshot() {
    local label="${1:-sample}"
    [[ -n "${ITF_RUN_DIR:-}" && -d "${ITF_RUN_DIR:-}" ]] || return 0

    local lock="${ITF_RUN_LOCK:-/tmp/itf-active-run.lock}"
    local runpid="${ITF_LOCKPROBE_RUNPID:-$$}"
    local record="" inode="" probe="n/a" hpid="" alive="no" fd9="no"
    local runstate="n/a" locks="" holders="" hproc="" tree=""

    if [[ -e "$lock" ]]; then
        record="$(head -n 1 "$lock" 2>/dev/null)" || record=""
        inode="$(stat -c %i "$lock" 2>/dev/null)" || inode=""
        # A successful probe takes the lock for an instant inside the
        # subshell; it dies with it.  A held lock refuses.
        if ( exec 8>>"$lock" && timeout 5 flock -n 8 ) 2>/dev/null; then
            probe="FREE"
        else
            probe="HELD"
        fi
        if [[ -n "$inode" ]]; then
            locks="$(grep -F ":$inode " /proc/locks 2>/dev/null)" || locks=""
        fi
    fi

    # Regex (sed): s/.*| pid \([0-9][0-9]*\) |.*/\1/p
    # Purpose: Extract the numeric PID recorded between "| pid " and " |" in
    #          the run lock's first line.
    # Example: "journey j31 | pid 4321 | started ..." -> "4321"
    hpid="$(printf '%s' "$record" | sed -n 's/.*| pid \([0-9][0-9]*\) |.*/\1/p')"
    if [[ -n "$hpid" ]] && kill -0 "$hpid" 2>/dev/null; then
        alive="yes"
        hproc="$(_itf_lockprobe_cmd ps -o pid=,ppid=,etime=,stat=,cmd= -p "$hpid")"
        local target lockreal
        target="$(readlink "/proc/$hpid/fd/9" 2>/dev/null)" || target=""
        lockreal="$(readlink -f "$lock" 2>/dev/null)" || lockreal=""
        if [[ -n "$target" && "$target" == "$lockreal" ]]; then
            fd9="yes"
        fi
    fi

    if command -v fuser > /dev/null 2>&1 && [[ -e "$lock" ]]; then
        holders="$(_itf_lockprobe_cmd fuser -v "$lock")"
    fi
    if command -v lsof > /dev/null 2>&1 && [[ -e "$lock" ]]; then
        holders+="${holders:+$'\n'}$(_itf_lockprobe_cmd lsof -w -- "$lock")"
    fi
    if command -v pstree > /dev/null 2>&1 && kill -0 "$runpid" 2>/dev/null; then
        tree="$(_itf_lockprobe_cmd pstree -ap "$runpid" | head -n 40)" || tree=""
    fi
    if [[ "$(type -t itf_run_state 2>/dev/null)" == "function" ]]; then
        runstate="$(itf_run_state "$ITF_RUN_DIR" 2>/dev/null)" || runstate="n/a"
    fi

    local blk
    blk="$(
        echo "=== $(date -u '+%Y-%m-%dT%H:%M:%SZ') label=$label"
        echo "snapshot-pid: ${BASHPID:-$$}"
        echo "run-pid: $runpid"
        echo "lock-file: $lock"
        echo "lock-inode: ${inode:-n/a}"
        echo "lock-record: ${record:-<none>}"
        echo "lock-probe: $probe"
        echo "holder-pid: ${hpid:-n/a}"
        echo "holder-pid-alive: $alive"
        echo "holder-fd9-on-lock: $fd9"
        echo "run-state: $runstate"
        echo "proc-locks:"
        printf '%s\n' "$locks" | _itf_lockprobe_indent
        echo "holders (fuser/lsof):"
        printf '%s\n' "$holders" | _itf_lockprobe_indent
        echo "holder process:"
        printf '%s\n' "$hproc" | _itf_lockprobe_indent
        echo "run process tree:"
        printf '%s\n' "$tree" | _itf_lockprobe_indent
        echo ""
    )" || return 0
    printf '%s\n\n' "$blk" >> "$ITF_RUN_DIR/lock-timeline.txt" 2>/dev/null || true
    return 0
}

# itf_lockprobe_anomalies <timeline-file>
#
# Prints the number of snapshots that show THIS run's lock FREE while
# the run's own process was alive — the contradiction the timeline
# exists to catch.  Prints 0 when the file is absent.
itf_lockprobe_anomalies() {
    local file="${1:-}"
    [[ -n "$file" && -f "$file" ]] || { echo 0; return 0; }
    awk '
        function flush() {
            if (inblk && probe == "FREE" && alive == "yes" && hpid != "" && hpid == rpid) n++
        }
        /^=== / { flush(); inblk = 1; probe = ""; alive = ""; hpid = ""; rpid = ""; next }
        /^lock-probe: /        { probe = $2 }
        /^holder-pid-alive: /  { alive = $2 }
        /^holder-pid: /        { hpid = $2 }
        /^run-pid: /           { rpid = $2 }
        END { flush(); print n + 0 }
    ' "$file" 2>/dev/null || echo 0
    return 0
}

# itf_lockprobe_start <label>
#
# Takes the first snapshot synchronously, then launches the sampler
# (unless ITF_LOCKPROBE_INTERVAL is 0).  The sampler runs with fd 9
# closed and ends when this process is gone, when it is stopped, or at
# the ITF_LOCKPROBE_MAX cap.
itf_lockprobe_start() {
    local label="${1:-start}"
    [[ -n "${ITF_RUN_DIR:-}" ]] || return 0
    if [[ -n "${ITF_LOCKPROBE_PID:-}" ]]; then
        kill "$ITF_LOCKPROBE_PID" 2>/dev/null || true
        wait "$ITF_LOCKPROBE_PID" 2>/dev/null || true
        ITF_LOCKPROBE_PID=""
    fi
    ITF_LOCKPROBE_RUNPID="$$"
    itf_lockprobe_snapshot "$label"

    local interval="${ITF_LOCKPROBE_INTERVAL:-5}"
    local max="${ITF_LOCKPROBE_MAX:-14400}"
    # Regex: ^[0-9]+(\.[0-9]+)?$
    # Purpose: Validate a non-negative integer or decimal interval in seconds.
    # Example: "5" or "0.25" -> match; "-1" or "abc" -> fallback to 5
    [[ "$interval" =~ ^[0-9]+(\.[0-9]+)?$ ]] || interval=5
    [[ "$max" =~ ^[0-9]+$ ]] || max=14400
    max=$((10#$max))
    # Regex: ^0+(\.0+)?$
    # Purpose: Recognize any zero-valued interval ("0", "0.0", "00.00") so the
    #          background sampler is disabled while phase snapshots remain on.
    # Example: "0" or "0.0" -> disable sampler; "0.5" -> keep sampler
    if [[ "$interval" =~ ^0+(\.0+)?$ ]]; then
        return 0
    fi

    local parent="$$"
    {
        local _sp=""
        trap '[[ -n "$_sp" ]] && kill "$_sp" 2>/dev/null; exit 0' TERM
        local deadline=$(( SECONDS + max ))
        while kill -0 "$parent" 2>/dev/null && (( SECONDS < deadline )); do
            sleep "$interval" &
            _sp=$!
            wait "$_sp" 2>/dev/null || true
            _sp=""
            if kill -0 "$parent" 2>/dev/null; then
                itf_lockprobe_snapshot "sample"
            fi
        done
        itf_lockprobe_snapshot "sampler-end"
    } 9>&- > /dev/null 2>&1 &
    ITF_LOCKPROBE_PID=$!
    return 0
}

# itf_lockprobe_report
#
# Records the run's INFO steps: where the timeline lives and, only when
# it caught one, the free-while-holder-alive anomaly count.  INFO never
# moves the verdict.  Call it before itf_report_finish.
itf_lockprobe_report() {
    [[ -n "${ITF_RUN_DIR:-}" && -f "${ITF_RUN_DIR:-}/lock-timeline.txt" ]] || return 0
    itf_step info "lock timeline" "$ITF_RUN_DIR/lock-timeline.txt" || true
    local n
    n="$(itf_lockprobe_anomalies "$ITF_RUN_DIR/lock-timeline.txt")" || n=0
    if [[ "$n" =~ ^[0-9]+$ ]] && (( n > 0 )); then
        local msg="$n snapshot(s) show the run lock FREE while the run's"
        msg+=" own process was alive — see lock-timeline.txt"
        itf_step info "lock anomaly" "$msg" || true
    fi
    return 0
}

# itf_lockprobe_stop <label>
#
# Takes the closing snapshot and ends the sampler.  Safe to call when
# no sampler was started.
itf_lockprobe_stop() {
    local label="${1:-stop}"
    if [[ -n "${ITF_LOCKPROBE_PID:-}" ]]; then
        kill "$ITF_LOCKPROBE_PID" 2>/dev/null || true
        wait "$ITF_LOCKPROBE_PID" 2>/dev/null || true
        ITF_LOCKPROBE_PID=""
    fi
    itf_lockprobe_snapshot "$label"
    return 0
}
