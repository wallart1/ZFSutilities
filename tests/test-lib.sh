#!/usr/bin/bash
# shellcheck disable=SC2034,SC2221,SC2222
# test-lib.sh — Shared utilities and mock infrastructure for ZFS Utilities tests.
# Source this file at the top of every test-* script.

# =============================================================================
# Bootstrap: resolve repo root and load bashinit BEFORE defining mocks.
# =============================================================================

mydir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export mydir

# Point helper resolution at the repo copy instead of any deployed version.
# Individual tests can still override ZFSUTILITIES_BIN_DIR to inject mocks.
: "${ZFSUTILITIES_BIN_DIR:=$mydir/bin}"
: "${ZFSUTILITIES_CURRENT_BIN_DIR:=$mydir/bin}"
export ZFSUTILITIES_BIN_DIR ZFSUTILITIES_CURRENT_BIN_DIR

# Point bashinit's optional paths.sh bootstrap at the repo copy. Tests that
# re-source bashinit from mock helper dirs would otherwise trigger a spurious
# "Could not find sibling script: paths.sh" WARN because the mock dirs do not
# contain lib/paths.sh.
: "${PATHS_LIB:=$mydir/lib/paths.sh}"
export PATHS_LIB

# Disable the automatic Step-5 migration so tests do not touch production paths.
export ZFSUTILITIES_DISABLE_MIGRATION=1

# Keep every advisory-lock path off the host lock directory
# (/run/lock/zfsutilities) regardless of its ownership — test runs must
# never create or touch it. One per-suite location covers the python-side
# env chain (ZFSUTILITIES_LOCK_DIR, also read by lib/paths.sh and
# bin/zfsconfig), the bash lock manager (ZFSLOCK_DIR), and zfssnapbuild's
# snapshot-name lock. Suites that need their own locations still export
# these variables to override the defaults; $$ stays stable in subshells
# that re-source test-lib.sh, so no duplicate locations are created.
: "${ZFSUTILITIES_LOCK_DIR:=/tmp/zfsutilities-test-lockdir-$$}"
: "${ZFSLOCK_DIR:=$ZFSUTILITIES_LOCK_DIR}"
: "${SNAPNAME_LOCK:=$ZFSUTILITIES_LOCK_DIR/.snapname.lock}"
: "${SNAPNAME_RESERVED:=$ZFSUTILITIES_LOCK_DIR/.snapname.reserved}"
export ZFSUTILITIES_LOCK_DIR ZFSLOCK_DIR SNAPNAME_LOCK SNAPNAME_RESERVED

# Keep checkagainst's print-once markers off the production run dir
# (/run/zfsutilities/checkagainst, root-owned) — test runs must never write
# there. Suites that need their own location still export the variable.
: "${ZFSUTILITIES_CHECKAGAINST_MARKER_DIR:=/tmp/zfsutilities-test-camarkers-$$}"
export ZFSUTILITIES_CHECKAGAINST_MARKER_DIR
mkdir -p "$ZFSUTILITIES_CHECKAGAINST_MARKER_DIR"

source "$mydir/bin/bashinit"
bashinit
# shellcheck disable=SC2016
append_exit_trap 'rm -rf "$ZFSUTILITIES_CHECKAGAINST_MARKER_DIR"'

source "$mydir/bin/rootcheck"
rootcheck() { true; }   # Tests do not require root.

# Redirect log_msg output to a per-test log file so tests stay quiet without
# reintroducing message-level filtering. Tests that need the real log_msg
# behavior can save/restore the original function or source bashinit directly.
_TEST_LOG_FILE="/tmp/zfsutilities-test-$$.log"
# Only the suite's top-level shell owns the log. A re-source inside a
# $(...) subshell shares $$ with its parent (only $BASHPID differs), and
# truncating here would wipe the parent's in-flight log mid-run — a
# failed suite then retains a 0-byte log, which the source-time sweep
# below reaps. Subshell re-sources keep appending to the parent's log.
if [[ "$BASHPID" = "$$" ]]; then
    : > "${_TEST_LOG_FILE}"
fi

# Remove this suite's /tmp artifacts when the suite process exits. Some
# suites re-source test-lib.sh inside $(...) subshells for fresh mocks;
# $BASHPID = $$ only in the suite's top-level shell, so the registration
# (and with it the cleanup) stays scoped to the process that owns the
# artifacts. Failed or crashed suites keep their log for post-mortem;
# green runs delete both artifacts instead of littering /tmp.
_test_lib_cleanup() {
    # Defense in depth: only the suite's own top-level shell owns the state
    # directory, lock dir, and test log. A subshell must never remove them.
    [[ "$BASHPID" = "$$" ]] || return 0
    if [[ -n "${_mock_zfs_state_dir:-}" ]]; then
        if [[ -n "${_test_lib_state_lock:-}" ]]; then
            # The lock file goes with the directory it kept live.
            rm -rf -- "$_mock_zfs_state_dir" "$_test_lib_state_lock"
        else
            rm -rf -- "$_mock_zfs_state_dir"
        fi
    fi
    rm -rf "${ZFSUTILITIES_LOCK_DIR:-}"
    if [[ "${TESTS_FAILED:-0}" -gt 0 || "${_TEST_SUMMARY_RC:-1}" -ne 0 ]]; then
        # Stamp the retained log non-empty: a run that produced no
        # log_msg output would otherwise leave a 0-byte log that the
        # next suite's source-time empty-log sweep reaps, taking the
        # post-mortem with it. The script and pid say whose log it is.
        echo "=== suite failed ($0, pid $$);" \
            "log retained for post-mortem $(date '+%Y-%m-%d %H:%M:%S') ===" \
            >> "${_TEST_LOG_FILE}"
        echo "Test log retained for post-mortem: ${_TEST_LOG_FILE}" >&2
    else
        rm -f "${_TEST_LOG_FILE}"
    fi
}
if [[ "$BASHPID" = "$$" && -z "${_TEST_LIB_CLEANUP_ARMED:-}" ]]; then
    _TEST_LIB_CLEANUP_ARMED=1
    append_exit_trap _test_lib_cleanup
fi

# Output-reduction flags set by the outer harness.
_ZFSUTILITIES_TESTS_QUIET="${ZFSUTILITIES_TESTS_QUIET:-}"
_ZFSUTILITIES_TESTS_FAILURES_ONLY="${ZFSUTILITIES_TESTS_FAILURES_ONLY:-}"

# Track the current test name so failures can still be reported with context
# when per-test output is suppressed.
_CURRENT_TEST_NAME=""
function log_msg {
    # Strip the optional --long-prefix flag so it does not appear in captured
    # test logs. Tests run with stderr redirected, so the harness keeps the
    # long file:line prefix form.
    if [[ "${1:-}" == "--long-prefix" ]]; then
        shift
    fi
    local caller_file="${BASH_SOURCE[1]}"
    local caller_line="${BASH_LINENO[0]}"
    local prefix
    if [[ -n "$caller_file" ]]; then
        prefix="$(realpath "$caller_file"):$caller_line:"
    else
        prefix="zfsutilities:"
    fi
    local _ts
    _ts=$(date '+%Y-%m-%d %H:%M:%S')
    echo -e "${_ts}  ${prefix} $*" >> "${_TEST_LOG_FILE}" 2>/dev/null || true
}

# Harness stand-in for bashinit's log_verb, so a suite that skips sourcing
# bashinit (to keep the log_msg mock above) can still exercise a product
# script that routes its VERB lines through log_verb. It simply forwards to
# the mock log_msg: the harness log carries every message and applies no
# message-level gate, so assertions on "VERB:" text keep working. A suite
# that does source bashinit replaces this with the real helper.
function log_verb {
    log_msg "VERB: $*"
}

# Return the path to the current test's redirected log file.
get_test_log_file() {
    echo "${_TEST_LOG_FILE}"
}

# Clear the current test's redirected log file.
clear_test_log_file() {
    : > "${_TEST_LOG_FILE}"
}

# =============================================================================
# Test Counters and Colors
# =============================================================================

# Space-padded list of the test_* names this library defines; filled in by
# the last line of the library.
_TESTLIB_HELPER_FUNCS=""

TESTS_RUN=0
# Names passed to test_start, in call order. test_summary compares them with
# the suite's defined test_* functions: a name in the bootstrap list that has
# no function prints "command not found" and otherwise drops one test
# silently from a passing suite.
_TEST_STARTED=()
# Each test started so far, as "<function or label>|<tests finished when it
# started>". test_summary reads the tallies between one start and the next:
# a test that added to none of them was abandoned before its end (see there).
_TEST_OPENED=()
TESTS_PASSED=0
TESTS_FAILED=0
TESTS_SKIPPED=0
TESTS_UPDATED=0

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
NC='\033[0m'

# =============================================================================
# Test Reporting Helpers
# =============================================================================

test_start() {
    ((TESTS_RUN++))
    _CURRENT_TEST_NAME="$1"
    # Keyed by the calling test function's name, not the label.
    [[ -n "${FUNCNAME[1]:-}" ]] && _TEST_STARTED+=("${FUNCNAME[1]}")
    local _test_finished=$(( TESTS_PASSED + TESTS_FAILED + TESTS_SKIPPED + TESTS_UPDATED ))
    _TEST_OPENED+=("${FUNCNAME[1]:-$1}|$_test_finished")
    _CURRENT_TEST_COUNTED=0
    _CURRENT_TEST_FAILED=0
    _CURRENT_TEST_GOLDEN_UPDATED=""
    if [[ -z "$_ZFSUTILITIES_TESTS_QUIET" && -z "$_ZFSUTILITIES_TESTS_FAILURES_ONLY" ]]; then
        echo -n "  Test $TESTS_RUN: $1... "
    fi
}

test_pass() {
    if [[ "$_CURRENT_TEST_COUNTED" -eq 0 && "${_CURRENT_TEST_FAILED:-0}" -eq 0 ]]; then
        ((TESTS_PASSED++))
        _CURRENT_TEST_COUNTED=1
    fi
    if [[ -z "$_ZFSUTILITIES_TESTS_QUIET" && -z "$_ZFSUTILITIES_TESTS_FAILURES_ONLY" ]]; then
        echo -e "${GREEN}PASS${NC}"
    fi
}

test_fail() {
    if [[ "${_CURRENT_TEST_FAILED:-0}" -eq 0 ]]; then
        # A golden update already un-counted a previously passed test; do not
        # decrement again here.
        if [[ "$_CURRENT_TEST_COUNTED" -ne 0 \
            && -z "${_CURRENT_TEST_GOLDEN_UPDATED:-}" ]]; then
            # A previous assertion already counted this test as passed; correct
            # the tally because the final result is a failure.
            ((TESTS_PASSED--))
        fi
        ((TESTS_FAILED++))
        _CURRENT_TEST_FAILED=1
        _CURRENT_TEST_COUNTED=1
    fi
    local reason="$1"
    # Failures must always be visible, even when other per-test output is
    # suppressed. Emit the full test label when the harness did not already
    # print it via test_start().
    if [[ -n "$_ZFSUTILITIES_TESTS_QUIET" || -n "$_ZFSUTILITIES_TESTS_FAILURES_ONLY" ]]; then
        echo -n "  Test $TESTS_RUN: $_CURRENT_TEST_NAME... "
    fi
    echo -e "${RED}FAIL${NC}"
    [[ -n "$reason" ]] && echo "    Reason: $reason"
}

test_skip() {
    if [[ "$_CURRENT_TEST_COUNTED" -eq 0 ]]; then
        ((TESTS_SKIPPED++))
        _CURRENT_TEST_COUNTED=1
    fi
    if [[ -z "$_ZFSUTILITIES_TESTS_QUIET" && -z "$_ZFSUTILITIES_TESTS_FAILURES_ONLY" ]]; then
        echo -e "${YELLOW}SKIP${NC}"
        [[ -n "$1" ]] && echo "    Reason: $1"
    fi
}

# =============================================================================
# Assertion Helpers
# =============================================================================

assert_equals() {
    local expected="$1" actual="$2"
    if [[ "$expected" == "$actual" ]]; then
        test_pass
    else
        test_fail "Expected '$expected', got '$actual'"
    fi
}

assert_contains() {
    local haystack="$1" needle="$2"
    if [[ "$haystack" == *"$needle"* ]]; then
        test_pass
    else
        test_fail "Expected string to contain '$needle'"
    fi
}

assert_rc() {
    local expected="$1" actual="$2"
    if [[ "$expected" -eq "$actual" ]]; then
        test_pass
    else
        test_fail "Expected rc=$expected, got rc=$actual"
    fi
}

assert_array_len() {
    local expected="$1"; shift
    local actual=("$@")
    if [[ "${#actual[@]}" -eq "$expected" ]]; then
        test_pass
    else
        test_fail "Expected array length $expected, got ${#actual[@]}"
    fi
}

assert_golden() {
    local name="$1" actual_text="$2"
    local suite_dir golden_file
    suite_dir="$mydir/tests/golden/$(basename "$0")"
    golden_file="$suite_dir/$name.golden"
    # Canonical form: exactly one trailing newline, so command substitution
    # and file-round-trip differences never cause spurious mismatches.
    while [[ "$actual_text" == *$'\n' ]]; do
        actual_text="${actual_text%$'\n'}"
    done
    actual_text+=$'\n'
    if [[ "${UPDATE_GOLDEN:-}" == "1" ]]; then
        local existing=""
        if [[ -f "$golden_file" ]]; then
            existing=$(cat "$golden_file")
            while [[ "$existing" == *$'\n' ]]; do
                existing="${existing%$'\n'}"
            done
            existing+=$'\n'
        fi
        if [[ "$existing" != "$actual_text" ]]; then
            mkdir -p "$suite_dir"
            printf '%s' "$actual_text" > "$golden_file"
            if [[ -z "${_CURRENT_TEST_GOLDEN_UPDATED:-}" ]]; then
                # Correct the tally if an earlier assertion in this test
                # already counted it as passed: the test's final state is
                # "updated", not "passed".
                _CURRENT_TEST_GOLDEN_UPDATED=1
                if [[ "$_CURRENT_TEST_COUNTED" -ne 0 ]]; then
                    ((TESTS_PASSED--))
                fi
                _CURRENT_TEST_COUNTED=1
                ((TESTS_UPDATED++))
            fi
            echo "  golden updated: $name"
        else
            test_pass
        fi
        return 0
    fi
    if [[ ! -f "$golden_file" ]]; then
        test_fail "golden $golden_file missing — run with UPDATE_GOLDEN=1 to create it"
        return 1
    fi
    local expected_text
    expected_text=$(cat "$golden_file")
    while [[ "$expected_text" == *$'\n' ]]; do
        expected_text="${expected_text%$'\n'}"
    done
    expected_text+=$'\n'
    if [[ "$expected_text" == "$actual_text" ]]; then
        test_pass
    else
        local diff_hint
        diff_hint=$(diff <(printf '%s' "$expected_text") <(printf '%s' "$actual_text") | head -n 10)
        test_fail "golden mismatch for '$name' (expected vs actual):
$diff_hint"
    fi
}

# =============================================================================
# Test Environment Setup / Teardown
# =============================================================================

setup_test_env() {
    # Clean up any stale per-caller snapfiles from prior test runs belonging to us.
    # Tests set ZFSUTILITIES_RUN_NEXTSNAP_PREFIX or fall back to the new run dir.
    local prefix="${ZFSUTILITIES_RUN_NEXTSNAP_PREFIX:-/run/zfsutilities/nextsnap_}"
    rm -f "${prefix}$(basename "$0" | tr -c 'A-Za-z0-9_' '_')"
}

teardown_test_env() {
    # Propagate test_summary's return code so a failing suite still exits
    # non-zero when teardown is the last command in the test script.
    local rc=${_TEST_SUMMARY_RC:-0}
    local prefix="${ZFSUTILITIES_RUN_NEXTSNAP_PREFIX:-/run/zfsutilities/nextsnap_}"
    rm -f "${prefix}$(basename "$0" | tr -c 'A-Za-z0-9_' '_')"
    return "$rc"
}

# =============================================================================
# Mock State Variables
# =============================================================================

_mock_zfs_fs_list=""
_mock_zfs_snap_list=""
_mock_zfs_snap_list_creation=""
declare -gA _mock_zfs_props=()
declare -gA _mock_zfs_snaps=()
declare -gA _mock_zfs_datasets=()
declare -gA _mock_zfs_snap_lists=()
declare -gA _mock_zfs_guid_lists=()
declare -gA _mock_zfs_holds=()
declare -gA _mock_zfs_hold_fail=()
declare -gA _mock_zfs_clones=()
declare -gA _mock_zpool_guid=()
declare -gA _mock_zfs_stale_tokens=()
_mock_zfs_send_size="0"

# mock_size_to_bytes — convert a suffixed size ("10G", "512MiB") to plain
# bytes, mirroring real zfs's parsable (-p) output for size properties.
# Anything without a digits+optional-suffix shape (booleans, names, plain
# numbers, decimals) is printed back unchanged, so non-size properties are
# never mangled. Pure parameter expansion — no regex.
mock_size_to_bytes() {
    local v="$1" num suf mult=1
    num="${v%%[!0-9]*}"
    suf="${v#"$num"}"
    case "${suf,,}" in
        "") ;;
        k|ki|kb|kib) mult=1024 ;;
        m|mi|mb|mib) mult=$((1024 * 1024)) ;;
        g|gi|gb|gib) mult=$((1024 * 1024 * 1024)) ;;
        t|ti|tb|tib) mult=$((1024 * 1024 * 1024 * 1024)) ;;
        p|pi|pb|pib) mult=$((1024 * 1024 * 1024 * 1024 * 1024)) ;;
        e|ei|eb|eib) mult=$((1024 * 1024 * 1024 * 1024 * 1024 * 1024)) ;;
        *) printf '%s' "$v"; return 0 ;;
    esac
    [[ -n "$num" ]] || { printf '%s' "$v"; return 0; }
    printf '%s' "$(( num * mult ))"
}

_mock_zpool_list=""
_mock_zfs_last_sequence=""  # tracks -s / -S passed to zfs list
_mock_zfs_guid_list=""
# The suite's mock state directory (_mock_zfs_state_dir): the files the
# zfs mock and the suites keep state in across subshells and child
# processes, which cannot pass an array on. Named for the owning pid;
# _test_lib_claim_state_dir creates it once per process and records the
# lock file it holds in _test_lib_state_lock (empty without one).

# Remove the mock state directories no suite uses any more. A suite killed
# through an untrapped signal (harness interrupt, session kill) cannot run
# its EXIT-trap cleanup, so its directory survives it; a dead suite's
# directory holds mock data only — no post-mortem value. A directory is
# live while a suite holds its lock file (/tmp/.<directory name>.lock), so
# liveness is read from the lock and never from the pid in the name: a
# directory goes only while this sweep holds that lock, which a live
# suite's holder forbids whatever its pid answers. A directory without a
# lock file is one from before the lock existed, or one whose creation was
# interrupted; it goes once it has stood unchanged for an hour.
function _test_lib_sweep_stale_state_dirs {
    local _dir _lock _have_flock=0
    type -P flock >/dev/null 2>&1 && _have_flock=1
    for _dir in /tmp/mock_zfs_state_*; do
        [[ -d "$_dir" && ! -L "$_dir" ]] || continue
        # Regex: ^mock_zfs_state_[0-9]+(\.[A-Za-z0-9]+)?$
        # Purpose: Match the names this library gives a state directory — a
        #          pid, or a pid and the suffix of a private name — and
        #          nothing else that happens to share the prefix.
        # Example: "mock_zfs_state_4321" -> match, then judged
        #          "mock_zfs_state_4321.aB3dEf6h" -> match, then judged
        #          "mock_zfs_state_notes" -> no match, left alone
        [[ "${_dir##*/}" =~ ^mock_zfs_state_[0-9]+(\.[A-Za-z0-9]+)?$ ]] || continue
        # This shell's own directory is kept by the lock its top-level
        # shell holds; testing it again would only cost a fork.
        [[ "$_dir" == "${_mock_zfs_state_dir:-}" ]] && continue
        _lock="/tmp/.${_dir##*/}.lock"
        if [[ -e "$_lock" ]]; then
            # flock runs its command only once it holds the lock: a live
            # suite holds it, so its directory stays.
            if (( _have_flock )); then
                flock -n "$_lock" rm -rf -- "$_dir" "$_lock" 2>/dev/null || true
            fi
        else
            find "$_dir" -maxdepth 0 -mmin +60 -exec rm -rf -- {} + 2>/dev/null || true
        fi
    done
    return 0
}

# Take, for the life of this shell, the lock file named by $1: an exclusive
# flock on a descriptor the shell keeps open, so a child that inherits the
# descriptor keeps the directory live until it ends too. Verifies that the
# locked descriptor still refers to the file at $1 (guards against a sweeper
# unlinking the file between open and flock). Returns 1, with nothing held,
# when the lock is held elsewhere, was unlinked, or cannot be opened.
# flock must be installed (the caller checks).
function _test_lib_lock_state_dir {
    local _lock="$1" _fd="" _path_id="" _fd_id=""
    if ! { exec {_fd}>"$_lock"; } 2>/dev/null; then
        return 1
    fi
    if ! flock -n "$_fd" 2>/dev/null; then
        exec {_fd}>&-
        return 1
    fi
    _path_id="$(stat -c '%d:%i' "$_lock" 2>/dev/null || true)"
    _fd_id="$(stat -Lc '%d:%i' "/dev/fd/$_fd" 2>/dev/null || true)"
    if [[ -z "$_path_id" || "$_path_id" != "$_fd_id" ]]; then
        exec {_fd}>&-
        return 1
    fi
    _test_lib_state_lock="$_lock"
    return 0
}

# Create this process's mock state directory, empty. In the suite's own
# shell the lock is taken first, so the directory never exists without the
# holder that keeps it live, and whatever is found under the name is a
# leftover of a suite that died with this pid. A name another live process
# holds gets a private directory instead: two processes never share one. A
# subshell that re-sources the library shares the claim of the shell it
# came from.
function _test_lib_claim_state_dir {
    _test_lib_state_armed=1
    _test_lib_state_lock=""
    local _primary="/tmp/mock_zfs_state_$$"
    if [[ "$BASHPID" != "$$" ]]; then
        _mock_zfs_state_dir="$_primary"
        mkdir -p -- "$_mock_zfs_state_dir"
        return 0
    fi
    if type -P flock >/dev/null 2>&1; then
        if _test_lib_lock_state_dir "/tmp/.${_primary##*/}.lock"; then
            _mock_zfs_state_dir="$_primary"
            rm -rf -- "$_mock_zfs_state_dir"
            mkdir -p -- "$_mock_zfs_state_dir"
            return 0
        fi
        # The name is taken (or raced an unlink): claim a private directory
        # without ever touching the primary path.
        local _private=""
        _private="$(mktemp -d "/tmp/mock_zfs_state_$$.XXXXXXXX")" || {
            _mock_zfs_state_dir=""
            return 1
        }
        _test_lib_lock_state_dir "/tmp/.${_private##*/}.lock" || true
        _mock_zfs_state_dir="$_private"
        return 0
    fi
    _mock_zfs_state_dir="$_primary"
    rm -rf -- "$_mock_zfs_state_dir"
    mkdir -p -- "$_mock_zfs_state_dir"
    return 0
}

_test_lib_sweep_stale_state_dirs
if [[ -z "${_test_lib_state_armed:-}" ]]; then
    _test_lib_claim_state_dir
else
    # A subshell that re-sources the library, or the suite's own shell on a
    # second source: the claim made earlier stands.
    mkdir -p -- "$_mock_zfs_state_dir"
fi

# A related sweep for per-PID test logs. The pid may answer for a log: an
# empty log of a live suite comes back with its next write, so a wrong
# answer costs nothing there — unlike a state directory, which is why that
# one is judged by lock. A suite that died through an untrapped signal —
# or a test-spawned child that sources test-lib and exits before
# test_summary — leaves an EMPTY log behind. Empty carries no post-mortem,
# so reap empty logs whose owning pid is gone; a non-empty log of a dead
# suite is a real post-mortem and always stays (a failed suite's retained
# log is stamped non-empty by _test_lib_cleanup, so retention always
# survives this sweep).
for _stale_log in /tmp/zfsutilities-test-*.log; do
    [[ -f "$_stale_log" && ! -s "$_stale_log" ]] || continue
    _stale_state_pid="${_stale_log##*/zfsutilities-test-}"
    _stale_state_pid="${_stale_state_pid%.log}"
    [[ "$_stale_state_pid" =~ ^[0-9]+$ ]] || continue
    kill -0 "$_stale_state_pid" 2>/dev/null || rm -f "$_stale_log"
done
unset _stale_state_pid _stale_log

# Hermetic default for the per-enclosure rate resolver (lib/enclosure_rate.py,
# consulted by lib/transfer-lib.sh, lib/archive-engine.sh, and the straggler
# scripts): every suite inherits this stub through ZFSUTILITIES_ENCLOSURE_RATE
# so no test ever spawns the real resolver (real lsblk/udevadm/zpool scans on
# the host). It stands in for an empty enclosures config — the --min-with
# activity limit is answered unchanged, so paced pipelines keep their
# pre-cap argv — and a suite that wants a cap exports
# ZFSUTILITIES_TEST_ENCLOSURE_RATE (the stub answers with that value,
# simulating a configured enclosure governing the transfer). Suites
# asserting the resolver's own argv or failure paths point
# ZFSUTILITIES_ENCLOSURE_RATE at their own fake.
_enclosure_rate_stub="$_mock_zfs_state_dir/enclosure_rate_stub"
cat > "$_enclosure_rate_stub" << 'EOF'
#!/usr/bin/bash
# Test stub for lib/enclosure_rate.py — see tests/test-lib.sh.
if [[ "${1:-}" == "--min-with" && -n "${ZFSUTILITIES_TEST_ENCLOSURE_RATE:-}" ]]; then
    printf '%s\n' "$ZFSUTILITIES_TEST_ENCLOSURE_RATE"
    exit 0
fi
if [[ "${1:-}" == "--min-with" ]]; then
    printf '%s\n' "${2:-}"
    exit 0
fi
printf '\n'
exit 0
EOF
chmod +x "$_enclosure_rate_stub"
export ZFSUTILITIES_ENCLOSURE_RATE="${ZFSUTILITIES_ENCLOSURE_RATE:-$_enclosure_rate_stub}"
unset _enclosure_rate_stub

# Date mocking: the canonical snapshot-name timestamp is UTC rendered with a
# literal Z (snapname_timestamp in bin/bashinit), so the mock state is the Z
# string itself.  mock_date accepts the historic local-ISO instant and
# normalizes it to the same instant in Z form; mock_date_utc takes the Z
# string directly.  Weekday/day-of-month no longer need mock state: the
# bucket rules parse the Z timestamp with the real date, which is
# deterministic for a fixed input.
_mock_date_utc="2025-06-15T14:00Z"

# ask_yn mocking
_mock_ask_yn_rc=0

# delsnap mocking
_mock_delsnap_calls=()

# =============================================================================
# Mock Setup Helpers
# =============================================================================

mock_zfs_fs_list() {
    _mock_zfs_fs_list="$1"
}

mock_zfs_snap_list() {
    _mock_zfs_snap_list="$1"
}

mock_zfs_snap_list_creation() {
    _mock_zfs_snap_list_creation="$1"
}

mock_zfs_prop() {
    local dataset="$1" prop="$2" value="$3"
    _mock_zfs_props["$dataset:$prop"]="$value"
}

mock_zfs_snap_exists() {
    local snap="$1"
    _mock_zfs_snaps["$snap"]=1
}

mock_zfs_dataset_exists() {
    local ds="$1"
    _mock_zfs_datasets["$ds"]=1
}

mock_zfs_send_size() {
    _mock_zfs_send_size="$1"
}

mock_zfs_guid_list() {
    _mock_zfs_guid_list="$1"
}

mock_zfs_snap_list_for() {
    local dataset="$1"
    _mock_zfs_snap_lists["$dataset"]="$2"
}

mock_zfs_guid_list_for() {
    local dataset="$1"
    _mock_zfs_guid_lists["$dataset"]="$2"
}

mock_zfs_holds() {
    local snapshot="$1"
    shift
    _mock_zfs_holds["$snapshot"]="$*"
}

# Was <dataset> created by a zfs receive in this mock world? Pipelined
# receives (zfs send | zfs receive) run the mock in a subshell, so the
# array registration inside the receive branch dies with the pipeline —
# the state-dir record it appends is the durable proof the dataset now
# exists (the same channel the resume-token consumption logic reads).
# Fork-free on purpose: callers run this inside `zfs list ... | grep`
# pipeline producers, where an external grep's fork can fail under
# parallel-suite load and kill the listing.
_mock_zfs_receive_created() {
    [[ -n "${_mock_zfs_state_dir:-}" ]] || return 1
    [[ -f "$_mock_zfs_state_dir/received-datasets" ]] || return 1
    local -a _rr=()
    local _r
    mapfile -t _rr < "$_mock_zfs_state_dir/received-datasets"
    for _r in "${_rr[@]}"; do
        [[ "$_r" == "$1" ]] && return 0
    done
    return 1
}

mock_zfs_hold_fail() {
    # Force `zfs hold <tag> <snapshot>` to fail regardless of state, so
    # callers' genuine-failure branches can be exercised deterministically.
    _mock_zfs_hold_fail["$1 $2"]="Y"
}

# Make the shared zfs mock refuse the next resumed `zfs receive` on
# <dataset>: it prints <text> to stderr and exits 1, as real ZFS does when
# it refuses to START a resume (default text: the EBUSY of the resume begin
# check while a receive is still running on the dataset — the wording seen
# in production on 2026-12-04). One call stages one refusal; the dataset is
# left as it was. `zfs receive -A` is never refused. State-dir file, not an
# array: the mock runs in a pipeline subshell.
mock_zfs_refuse_resume() {
    local dataset="$1"
    local text="${2:-}"
    if [[ -z "$text" ]]; then
        text="cannot receive resume stream: destination ${dataset} contains"
        text+=' partially-complete state from "zfs receive -s".'
    fi
    [[ -n "${_mock_zfs_state_dir:-}" ]] || return 1
    printf '%s\t%s\n' "$dataset" "$text" >> "$_mock_zfs_state_dir/refused-resumes"
}

# Make the shared zfs mock fail the next `zfs receive -A` on <dataset>: it
# prints <text> to stderr and exits 1, and the dataset keeps its token, as
# when real ZFS cannot discard a partial receive (default text: a busy
# dataset). One call stages one failure. State-dir file, not an array: the
# mock runs in a pipeline subshell.
mock_zfs_fail_abort() {
    local dataset="$1"
    local text="${2:-cannot receive: dataset is busy}"
    [[ -n "${_mock_zfs_state_dir:-}" ]] || return 1
    printf '%s\t%s\n' "$dataset" "$text" >> "$_mock_zfs_state_dir/failed-aborts"
}

mock_zpool_list() {
    _mock_zpool_list="$1"
}

mock_date() {
    local ts="${1:-2025-06-15T10:00-04:00}"
    local z
    z=$(command date -u -d "$ts" -Iminutes)
    _mock_date_utc="${z%+00:00}Z"
}

mock_date_utc() {
    _mock_date_utc="$1"
}

mock_ask_yn() {
    _mock_ask_yn_rc="${1:-0}"
}

# =============================================================================
# Mock Command Overrides
# =============================================================================

zfs() {
    local args=("$@")
    local subcmd="$1"
    shift

    case "$subcmd" in
        list)
            local type="" outcols="" have_listing_opt=0 specific_arg=""
            local arg_idx=1
            while [[ $arg_idx -lt ${#args[@]} ]]; do
                local a="${args[$arg_idx]}"
                case "$a" in
                    -H*|-h*)
                        if [[ "$a" == *"t"* ]]; then
                            type="${args[$((arg_idx+1))]}"
                            have_listing_opt=1
                            ((arg_idx+=2))
                            continue
                        fi
                        ((arg_idx++))
                        continue
                        ;;
                    -d*|-r)
                        have_listing_opt=1
                        ((arg_idx++))
                        continue
                        ;;
                    -s)
                        have_listing_opt=1
                        _mock_zfs_last_sequence="s"
                        echo "s" > "$_mock_zfs_state_dir/sequence"
                        ((arg_idx++))
                        continue
                        ;;
                    -S)
                        have_listing_opt=1
                        _mock_zfs_last_sequence="S"
                        echo "S" > "$_mock_zfs_state_dir/sequence"
                        ((arg_idx++))
                        continue
                        ;;
                    -t)
                        type="${args[$((arg_idx+1))]}"
                        have_listing_opt=1
                        ((arg_idx+=2))
                        continue
                        ;;
                    -o)
                        outcols="${args[$((arg_idx+1))]}"
                        [[ "$outcols" == "name" ]] ||\
                        [[ "$outcols" == "name,creation" ]] && have_listing_opt=1
                        ((arg_idx+=2))
                        continue
                        ;;
                    -H)
                        ((arg_idx++))
                        continue
                        ;;
                    -*)
                        have_listing_opt=1
                        ((arg_idx++))
                        continue
                        ;;
                    *)
                        specific_arg="$a"
                        ((arg_idx++))
                        continue
                        ;;
                esac
                ((arg_idx++))
            done

            # Origin lookup (special case: -o origin, no listing opts)
            if [[ "$outcols" == "origin" && "$have_listing_opt" -eq 0 ]]; then
                local key="$specific_arg:origin"
                if [[ -n "${_mock_zfs_props[$key]+x}" ]]; then
                    echo "${_mock_zfs_props[$key]}"
                else
                    echo "-"
                fi
                return 0
            fi

            # Snapshot-specific checks
            if [[ "$type" == *"snapshot"* || "$type" == *"snap"* ]]; then
                # Snapshot existence check when a specific snapshot name is given
                if [[ "$specific_arg" == *"@"* ]]; then
                    if [[ -n "${_mock_zfs_snaps[$specific_arg]+x}" ]]; then
                        echo "$specific_arg"
                        return 0
                    fi
                    return 1
                fi
                if [[ "$outcols" == "name,creation" ]]; then
                    [[ -n "$_mock_zfs_snap_list_creation" ]] \
                        && echo -e "$_mock_zfs_snap_list_creation"
                elif [[ "$outcols" == "guid" ]]; then
                    if [[ -n "${_mock_zfs_guid_lists[$specific_arg]+x}" ]]; then
                        echo -e "${_mock_zfs_guid_lists[$specific_arg]}"
                    elif [[ -n "$_mock_zfs_guid_list" ]]; then
                        echo -e "$_mock_zfs_guid_list"
                    fi
                elif [[ "$outcols" == "name,clones" ]]; then
                    # Clone-dependency listings with snapshot names: one
                    # "name<TAB>clones" row per snapshot, defaulting to "-".
                    local _clones_src="" _one_snap
                    if [[ -n "${_mock_zfs_snap_lists[$specific_arg]+x}" ]]; then
                        _clones_src="${_mock_zfs_snap_lists[$specific_arg]}"
                    else
                        _clones_src="$_mock_zfs_snap_list"
                    fi
                    local -a _clones_snaps=()
                    mapfile -t _clones_snaps <<< "$_clones_src"
                    for _one_snap in "${_clones_snaps[@]}"; do
                        [[ -n "$_one_snap" ]] || continue
                        printf '%s\t%s\n' "$_one_snap" "${_mock_zfs_clones[$_one_snap]:--}"
                    done
                elif [[ "$outcols" == "clones" ]]; then
                    # Clone-dependency listings: one row per snapshot, defaulting
                    # to "-" (no clones). Suites can set _mock_zfs_clones[<snap>].
                    # mapfile (not `while read`) so suites that override read()
                    # cannot spin this loop.
                    local _clones_src="" _one_snap
                    if [[ -n "${_mock_zfs_snap_lists[$specific_arg]+x}" ]]; then
                        _clones_src="${_mock_zfs_snap_lists[$specific_arg]}"
                    else
                        _clones_src="$_mock_zfs_snap_list"
                    fi
                    local -a _clones_snaps=()
                    mapfile -t _clones_snaps <<< "$_clones_src"
                    for _one_snap in "${_clones_snaps[@]}"; do
                        [[ -n "$_one_snap" ]] || continue
                        echo "${_mock_zfs_clones[$_one_snap]:--}"
                    done
                else
                    if [[ -n "${_mock_zfs_snap_lists[$specific_arg]+x}" ]]; then
                        echo -e "${_mock_zfs_snap_lists[$specific_arg]}"
                    elif [[ -n "$_mock_zfs_snap_list" ]]; then
                        echo -e "$_mock_zfs_snap_list"
                    fi
                fi
                return 0
            fi

            # Dataset existence check (no listing options)
            if [[ "$have_listing_opt" -eq 0 && -n "$specific_arg" && "$specific_arg" != -* ]]; then
                if [[ -n "${_mock_zfs_datasets[$specific_arg]+x}" ]] \
                    || _mock_zfs_receive_created "$specific_arg"; then
                    echo "$specific_arg"
                    return 0
                fi
                return 1
            fi

            # General dataset listing
            if [[ -n "$_mock_zfs_fs_list" || -n "$specific_arg" ]]; then
                if [[ -n "$specific_arg" && "$specific_arg" != -* ]]; then
                    # Rooted enumeration (zfs list -Hrt ... <root>): emit
                    # only the root dataset itself and its descendants —
                    # real zfs never crosses the requested root, so a
                    # dataset from elsewhere in the mock world must not
                    # leak into a rooted listing. Real zfs also FAILS the
                    # listing when the requested root does not exist at
                    # all. Existence is proven four ways: the root has a
                    # row, the root is in the existence model
                    # (_mock_zfs_datasets — listed as itself, the
                    # lone-dataset shape delfs must see), the root was
                    # created by a receive this world ran (state-file
                    # record — pipelined receives run in a subshell where
                    # array writes die, so the file is the durable proof),
                    # or the root has descendants (children cannot exist
                    # without the parent; the parent row itself stays
                    # unlisted, the mock's tree convention). A root known
                    # nowhere returns failure (mapfile, not while-read, so
                    # suites that override read() cannot spin the loop).
                    local -a _fs_rows=() _rooted_rows=()
                    local _fs_entry _fs_name _root_known=0 _fs_list_expanded
                    # Suites set the list with literal \n separators; the
                    # unrooted branch decodes them with echo -e, so the
                    # rooted filter must decode the same way — in-shell,
                    # though (no $(echo -e) fork): this listing runs as the
                    # producer of a `zfs list ... | grep -q` pipeline, and a
                    # fork failure under parallel-suite load kills the
                    # pipeline element, which callers read as "dataset
                    # missing" (observed as a one-per-batch flake).
                    _fs_list_expanded="${_mock_zfs_fs_list//\\n/$'\n'}"
                    mapfile -t _fs_rows <<< "$_fs_list_expanded"
                    for _fs_entry in "${_fs_rows[@]}"; do
                        [[ -n "$_fs_entry" ]] || continue
                        _fs_name="${_fs_entry%%$'\t'*}"
                        # A row whose first field is NAME is a non -H
                        # listing's header, not a dataset: real zfs prints
                        # it above any rooted row set, so it must survive
                        # the root filter (callers like zfsshowbigstuff
                        # budget their head -n count for it).
                        if [[ "$_fs_name" == "NAME" ]]; then
                            _rooted_rows+=("$_fs_entry")
                            continue
                        fi
                        if [[ "$_fs_name" == "$specific_arg" ]]; then
                            _root_known=1
                        fi
                        if [[ "$_fs_name" == "$specific_arg" \
                            || "$_fs_name" == "$specific_arg"/* ]]; then
                            _rooted_rows+=("$_fs_entry")
                        fi
                    done
                    if [[ $_root_known -eq 0 ]] \
                        && { [[ -n "${_mock_zfs_datasets[$specific_arg]+x}" ]] \
                            || _mock_zfs_receive_created "$specific_arg"; }; then
                        # Keep a header row first (real zfs prints it above
                        # the row set); with no header the root leads.
                        if [[ ${#_rooted_rows[@]} -gt 0 \
                            && "${_rooted_rows[0]%%$'\t'*}" == "NAME" ]]; then
                            _rooted_rows=("${_rooted_rows[0]}" "$specific_arg" \
                                "${_rooted_rows[@]:1}")
                        else
                            _rooted_rows=("$specific_arg" "${_rooted_rows[@]}")
                        fi
                        _root_known=1
                    fi
                    if [[ $_root_known -eq 0 && ${#_rooted_rows[@]} -gt 0 ]]; then
                        _root_known=1
                    fi
                    if [[ $_root_known -eq 0 ]]; then
                        return 1
                    fi
                    ((${#_rooted_rows[@]})) && printf '%s\n' "${_rooted_rows[@]}"
                else
                    echo -e "$_mock_zfs_fs_list"
                fi
            fi
            return 0
            ;;

        get)
            local outcols="" output_value_only=0 parsable=0
            local -a _props=()
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    -H*|-p*)
                        # A p anywhere in a short-option cluster (-Hp, -p,
                        # -Hpo) means parsable: real zfs prints exact
                        # bytes for sizes, so suffixed stored values are
                        # converted at serve time (mock_size_to_bytes).
                        case "$1" in -*p*) parsable=1 ;; esac
                        shift ;;
                    -o)
                        outcols="$2"
                        [[ "$2" == "value" ]] && output_value_only=1
                        shift 2 ;;
                    -r) shift ;;
                    *)
                        _props+=("$1")
                        shift ;;
                esac
            done

            # Batched form: zfs get -H -o name,property,value <prop,...> -r <dataset>
            if [[ "$outcols" == "name,property,value" ]]; then
                local dataset="${_props[-1]}"
                unset '_props[-1]'
                local -A _ds=()
                local -a _propnames=()
                local _line _d _p
                for _p in "${_props[@]}"; do
                    local -a _tmp=()
                    IFS=',' read -r -a _tmp <<< "$_p"
                    _propnames+=("${_tmp[@]}")
                done
                while IFS= read -r _line; do
                    [[ -n "$_line" ]] || continue
                    if [[ "$_line" == "$dataset" || "$_line" == "$dataset"/* ]]; then
                        _ds["$_line"]=1
                    fi
                done <<< "$_mock_zfs_fs_list"
                for _d in "${!_mock_zfs_props[@]}"; do
                    _line="${_d%:*}"
                    if [[ "$_line" == "$dataset" || "$_line" == "$dataset"/* ]]; then
                        _ds["$_line"]=1
                    fi
                done
                while IFS= read -r _d; do
                    [[ -n "$_d" ]] || continue
                    for _p in "${_propnames[@]}"; do
                        printf '%s\t%s\t%s\n' \
                            "$_d" "$_p" "${_mock_zfs_props[$_d:$_p]:--}"
                    done
                done < <(printf '%s\n' "${!_ds[@]}" | sort)
                return 0
            fi

            # Legacy form: zfs get -H [-o value] <prop> <dataset>
            local prop="${_props[0]:-}" dataset="${_props[1]:-}"
            local key="$dataset:$prop"
            local value
            if [[ -n "${_mock_zfs_props[$key]+x}" ]]; then
                value="${_mock_zfs_props[$key]}"
            else
                value="-"
            fi
            # Parsable sizes come back as exact bytes (real -p semantics);
            # any other value shape passes through untouched.
            if [[ $parsable -eq 1 && "$value" != "-" ]]; then
                value=$(mock_size_to_bytes "$value")
            fi
            # A completed receive consumes the resume token (real-ZFS
            # semantics). The receive branch records completions in a
            # state-dir file because pipelined receives run it in a
            # subshell where array writes do not propagate.
            if [[ "$prop" == "receive_resume_token" && "$value" != "-" \
                && -n "${_mock_zfs_state_dir:-}" ]] \
                && grep -qxF "$dataset" "$_mock_zfs_state_dir/received-datasets" 2>/dev/null; then
                value="-"
            fi
            if [[ $output_value_only -eq 1 ]]; then
                echo "$value"
            else
                printf '%s\t%s\t%s\n' "$dataset" "$prop" "$value"
            fi
            return 0
            ;;

        send)
            local is_dryrun=0 _send_token=""
            for a in "$@"; do
                # -n may hide inside a short-option cluster (the archive
                # engine probes size with `zfs send -nPcw`).
                case "$a" in
                    -n*|-[!-]*n*) is_dryrun=1 ;;
                esac
                # Track the resume token: the argv word after -t.
                if [[ -n "$_send_token" ]]; then
                    _send_token="$a"
                    continue
                fi
                [[ "$a" == "-t" ]] && { _send_token="pending"; continue; }
                [[ "$a" == "-t"* && "$a" != "-t" ]] && _send_token="${a#-t}"
            done
            # Real ZFS rejects a stale/invalid resume token on send (both the
            # -nP validation dry-run and a real resumed send).
            if [[ -n "$_send_token" && "$_send_token" != "pending" ]] \
                && [[ -n "${_mock_zfs_stale_tokens[$_send_token]+x}" ]]; then
                echo "cannot send: resume token no longer exists" >&2
                return 1
            fi
            if [[ $is_dryrun -eq 1 ]]; then
                echo "size	$_mock_zfs_send_size"
                return 0
            fi
            return 0
            ;;

        receive)
            # Real OpenZFS userland refuses volblocksize as a receive -o
            # override (verified empirically: 2.2.2 in containers,
            # 2.4.4-pve1 in production), and raw streams cannot be
            # reblocked at all. Accepting it here once masked a production
            # archive FATAL for the entire life of the old code.
            local _recv_arg
            local _mrr_abort=0
            for _recv_arg in "$@"; do
                if [[ "$_recv_arg" == volblocksize=* ]]; then
                    echo "cannot receive: invalid property 'volblocksize'" >&2
                    return 1
                fi
                [[ "$_recv_arg" == "-A" ]] && _mrr_abort=1
            done
            # A staged refusal (mock_zfs_refuse_resume): real ZFS can refuse
            # to START a resume. Print the staged text, consume its line,
            # and leave the dataset untouched. The in-shell file test keeps
            # the common path fork-free.
            local _mrr_file="${_mock_zfs_state_dir:-}/refused-resumes"
            if [[ $_mrr_abort -eq 0 && -n "${_mock_zfs_state_dir:-}" && -f "$_mrr_file" ]]; then
                local _mrr_ds="${args[-1]}" _mrr_text="" _mrr_tmp
                _mrr_text=$(awk -F'\t' -v ds="$_mrr_ds" \
                    '$1 == ds { print $2; exit }' "$_mrr_file" || true)
                if [[ -n "$_mrr_text" ]]; then
                    _mrr_tmp="${_mrr_file}.tmp.${BASHPID}"
                    awk -F'\t' -v ds="$_mrr_ds" \
                        '!done && $1 == ds { done = 1; next } { print }' \
                        "$_mrr_file" > "$_mrr_tmp" && mv "$_mrr_tmp" "$_mrr_file"
                    echo "$_mrr_text" >&2
                    return 1
                fi
            fi
            # A staged failed discard (mock_zfs_fail_abort): `zfs receive -A`
            # refuses and the dataset keeps its token. Consumes its line.
            local _mfa_file="${_mock_zfs_state_dir:-}/failed-aborts"
            if [[ $_mrr_abort -eq 1 && -n "${_mock_zfs_state_dir:-}" && -f "$_mfa_file" ]]; then
                local _mfa_text="" _mfa_tmp
                _mfa_text=$(awk -F'\t' -v ds="${args[-1]}" \
                    '$1 == ds { print $2; exit }' "$_mfa_file" || true)
                if [[ -n "$_mfa_text" ]]; then
                    _mfa_tmp="${_mfa_file}.tmp.${BASHPID}"
                    awk -F'\t' -v ds="${args[-1]}" \
                        '!done && $1 == ds { done = 1; next } { print }' \
                        "$_mfa_file" > "$_mfa_tmp" && mv "$_mfa_tmp" "$_mfa_file"
                    echo "$_mfa_text" >&2
                    return 1
                fi
            fi
            # A successful receive creates the target dataset.
            _mock_zfs_datasets["${args[-1]}"]=1
            # Completing (or aborting with -A) a receive clears resumable
            # state on real ZFS; model that so token-retry loops terminate.
            # Pipelined receives (zfs send | zfs receive) run this mock in a
            # subshell, so the prop-unset below does not propagate — the
            # append to the state-dir file does, and the get branch below
            # consults it.
            local _rt_key="${args[-1]}:receive_resume_token"
            [[ -n "${_mock_zfs_props[$_rt_key]+x}" ]] \
                && unset "_mock_zfs_props[${_rt_key}]"
            [[ -n "${_mock_zfs_state_dir:-}" ]] \
                && printf '%s\n' "${args[-1]}" >> "$_mock_zfs_state_dir/received-datasets"
            return 0
            ;;

        snapshot|create|rollback|set)
            return 0
            ;;

        destroy)
            # Real zfs drops a destroyed dataset's snapshot holds with it
            # (its descendants' under -r); mirror that so capture →
            # destroy → reapply flows behave like production.
            local _destroy_target="${args[-1]}" _destroy_key
            for _destroy_key in "${!_mock_zfs_holds[@]}"; do
                if [[ "$_destroy_target" == *@* ]]; then
                    # Snapshot destroy: only that snapshot's holds go.
                    if [[ "$_destroy_key" == "$_destroy_target" ]]; then
                        unset "_mock_zfs_holds[${_destroy_key}]"
                    fi
                else
                    # Dataset destroy: the dataset's and any descendant
                    # datasets' snapshot holds go with it.
                    if [[ "$_destroy_key" == "$_destroy_target@"* \
                        || "$_destroy_key" == "$_destroy_target/"* ]]; then
                        unset "_mock_zfs_holds[${_destroy_key}]"
                    fi
                fi
            done
            # A destroyed dataset must not resurrect through its receive
            # record; -r takes descendant datasets with it, so drop the
            # record itself and any record under it (awk string compares,
            # not regex — dataset names are literals here). The temp name
            # is pinned in a local before the redirect: $BASHPID expands
            # post-fork in redirection words but pre-fork in command
            # arguments, so an inline $BASHPID never matches between the
            # awk and its mv.
            if [[ "$_destroy_target" != *@* \
                && -n "${_mock_zfs_state_dir:-}" \
                && -f "$_mock_zfs_state_dir/received-datasets" ]]; then
                local _rd="$_mock_zfs_state_dir/received-datasets"
                local _rdtmp="${_rd}.tmp.${BASHPID}"
                awk -v t="$_destroy_target" \
                    'index($0, t "/") != 1 && $0 != t' "$_rd" \
                    > "$_rdtmp"
                mv "$_rdtmp" "$_rd"
            fi
            return 0
            ;;

        holds)
            local snapshot="${args[-1]}"
            local tags="${_mock_zfs_holds[$snapshot]:-}"
            local tag
            for tag in $tags; do
                printf '%s\t%s\t%s\n' "$snapshot" "$tag" "2025-01-01T00:00:00"
            done
            return 0
            ;;

        hold)
            local tag="${args[1]}"
            local snapshot="${args[2]}"
            # Forced-failure marker (mock_zfs_hold_fail): exercise callers'
            # genuine-failure branches without relying on a specific state.
            if [[ "${_mock_zfs_hold_fail[$snapshot $tag]:-}" = "Y" ]]; then
                return 1
            fi
            local current="${_mock_zfs_holds[$snapshot]:-}"
            local t
            # Real zfs refuses a tag that already exists on the snapshot
            # ("tag already exists"); mirror that so idempotence is testable.
            for t in $current; do
                if [[ "$t" == "$tag" ]]; then
                    return 1
                fi
            done
            if [[ -n "$current" ]]; then
                _mock_zfs_holds["$snapshot"]="$current $tag"
            else
                _mock_zfs_holds["$snapshot"]="$tag"
            fi
            return 0
            ;;

        release)
            local tag="${args[1]}"
            local snapshot="${args[2]}"
            local current="${_mock_zfs_holds[$snapshot]:-}"
            local new_tags=""
            local t
            for t in $current; do
                if [[ "$t" != "$tag" ]]; then
                    new_tags="$new_tags $t"
                fi
            done
            new_tags="${new_tags# }"
            if [[ -n "$new_tags" ]]; then
                _mock_zfs_holds["$snapshot"]="$new_tags"
            else
                unset '_mock_zfs_holds[$snapshot]'
            fi
            return 0
            ;;

        *)
            return 0
            ;;
    esac
}

zpool() {
    if [[ "$1" == "list" ]]; then
        # Support both "-Ho name" and "-H -o name" forms.
        if [[ "$2" == "-Ho" && "$3" == "name" ]] || \
           [[ "$2" == "-H" && "$3" == "-o" && "$4" == "name" ]]; then
            echo -e "$_mock_zpool_list"
            return 0
        fi
    fi
    # Pool GUID lookup (pool-identity fence): _mock_zpool_guid[<pool>],
    # empty when the suite did not stage a GUID for that pool. Default
    # expansions keep short zpool invocations safe under set -u suites.
    if [[ "${1:-} ${2:-} ${3:-} ${4:-} ${5:-}" == "get -H -o value guid" ]]; then
        printf '%s\n' "${_mock_zpool_guid[${6:-}]:-}"
        return 0
    fi
    # Importable-candidate listing (detect_pool_identity): fixture file
    # of raw `zpool import` output, empty by default.
    if [[ "$1" == "import" ]]; then
        if [[ -n "${ZPOOL_IMPORT_FIXTURE:-}" && -f "$ZPOOL_IMPORT_FIXTURE" ]]; then
            local _line
            while IFS= read -r _line; do
                printf '%s\n' "$_line"
            done < "$ZPOOL_IMPORT_FIXTURE"
        fi
        return 0
    fi
    return 0
}

date() {
    if [[ "$1" == "-u" ]]; then
        case "$2" in
            -Iminutes)
                # Emulate the REAL `date -u -Iminutes` output (+00:00 form);
                # the Z splice is snapname_timestamp's job, not the mock's.
                echo "${_mock_date_utc%Z}+00:00"
                return 0
                ;;
            -d)
                if [[ "$3" == @* ]]; then
                    # snapname_timestamp epoch form: plain delegation is
                    # deterministic for a fixed epoch.
                    command date -u -d "$3" -Iminutes
                    return 0
                fi
                # Bucket rules parse the canonical Z name timestamp; the real
                # date answer for a fixed input is deterministic.
                case "$4" in
                    +%a|+%d) command date -u -d "$3" "$4" ;;
                    *) command date "$@" ;;
                esac
                return 0
                ;;
            *)
                command date "$@"
                return 0
                ;;
        esac
    fi
    command date "$@"
}

ask_yn() {
    return "$_mock_ask_yn_rc"
}

delsnap() {
    _mock_delsnap_calls+=("$1")
    return 0
}

# =============================================================================
# Retention Policy Mock
# =============================================================================

mock_retention_policy() {
    echo "bktname[0]='d'; bktretain[0]=3; minage[0]=0"
    echo "bktname[1]='w'; bktretain[1]=2; minage[1]=7"
    echo "bktname[2]='m'; bktretain[2]=2; minage[2]=30"
}

# =============================================================================
# Lock Manager Stubs (for scripts that source zfslockmanager)
# =============================================================================

zfslock_init() { true; }
zfslock_acquire() { zfslock_id="/tmp/mock_lock_$$"; return 0; }
zfslock_wait_or_resolve() { zfslock_id="/tmp/mock_lock_$$"; return 0; }
zfslock_release() { true; }
zfslock_release_all() { true; }
zfslock_conflict_holder() { printf 'unknown holder\n'; }

# =============================================================================
# VM Check Stubs
# =============================================================================

# Default Proxmox tool stubs so scripts that source VM lifecycle helpers do not
# fail their qm/pct guard during tests. Tests that need to simulate an absent
# Proxmox installation can unset these functions.
qm() { true; }
pct() { true; }

checkrunningvms() { return 2; }
printrunningvms() { true; }

# =============================================================================
# Summary Helper
# =============================================================================

test_summary() {
    # Every test_* function the suite defines must have run. The test_*
    # helpers this library defines are not suite tests.
    local -A _test_seen=()
    local _test_name _test_unrun=()
    for _test_name in "${_TEST_STARTED[@]}"; do
        _test_seen[$_test_name]=1
    done
    # No `while read`: a suite may leave a mocked read() behind that
    # answers success forever, and the loop would never end.
    local _test_defined
    _test_defined=$(declare -F | awk '$3 ~ /^test_/ {print $3}')
    for _test_name in $_test_defined; do
        if [[ "$_TESTLIB_HELPER_FUNCS" == *" $_test_name "* ]]; then
            continue
        fi
        if [[ -z "${_test_seen[$_test_name]:-}" ]]; then
            _test_unrun+=("$_test_name")
        fi
    done
    # Every started test ends in exactly one tally: test_pass, test_fail,
    # test_skip or a golden update. A test function abandoned in between —
    # an arithmetic or parameter-expansion error, a stray return, an exit
    # path in a helper — lands in none of them and used to drop out of a
    # passing suite unnoticed: Total counted it, nothing else did. The
    # tallies gained between one start and the next belong to the test
    # started first, so an empty interval names it; the shortfall in the
    # total decides (a nested inner test counts for its outer test).
    local -a _test_unfinished=()
    local _test_index _test_then _test_now _test_short
    local _test_last=$(( ${#_TEST_OPENED[@]} - 1 ))
    for _test_index in "${!_TEST_OPENED[@]}"; do
        _test_then="${_TEST_OPENED[_test_index]##*|}"
        if [[ $_test_index -lt $_test_last ]]; then
            _test_now="${_TEST_OPENED[_test_index + 1]##*|}"
        else
            _test_now=$(( TESTS_PASSED + TESTS_FAILED + TESTS_SKIPPED + TESTS_UPDATED ))
        fi
        if [[ "$_test_then" == "$_test_now" ]]; then
            _test_unfinished+=("${_TEST_OPENED[_test_index]%|*}")
        fi
    done
    _test_short=$(( TESTS_RUN - TESTS_PASSED - TESTS_FAILED - TESTS_SKIPPED - TESTS_UPDATED ))
    # A negative shortfall (a tally without a start) fails nothing here.
    [[ $_test_short -gt 0 ]] || _test_short=0
    TESTS_FAILED=$((TESTS_FAILED + ${#_test_unrun[@]} + _test_short))
    echo ""
    echo "  Total:   $TESTS_RUN"
    echo -e "  Passed:  ${GREEN}$TESTS_PASSED${NC}"
    [[ $TESTS_FAILED -gt 0 ]] && echo -e "  Failed:  ${RED}$TESTS_FAILED${NC}" \
        || echo "  Failed:  0"
    [[ $TESTS_SKIPPED -gt 0 ]] && echo -e "  Skipped: ${YELLOW}$TESTS_SKIPPED${NC}" || true
    [[ $TESTS_UPDATED -gt 0 ]] && echo "  Updated: $TESTS_UPDATED" || true
    echo ""
    if [[ ${#_test_unrun[@]} -gt 0 ]]; then
        echo -e "${RED}Defined but never run: ${_test_unrun[*]}${NC}"
    fi
    if [[ ${#_test_unfinished[@]} -gt 0 ]]; then
        echo -e "${RED}Started but never finished: ${_test_unfinished[*]}${NC}"
        echo "    Each ended without test_pass, test_fail or test_skip."
    fi
    local rc=0
    if [[ $TESTS_FAILED -eq 0 ]]; then
        echo -e "${GREEN}All tests passed!${NC}"
        rc=0
    else
        echo -e "${RED}Some tests failed.${NC}"
        rc=1
    fi
    # Save the result so teardown_test_env can propagate it even when it is
    # called after test_summary.
    _TEST_SUMMARY_RC=$rc
    return $rc
}

# Every test_* function defined so far is this library's own; recorded last so
# that test_summary is included. A space-padded string: a sourced library
# cannot reliably fill an array through a process substitution.
_TESTLIB_HELPER_FUNCS=" $(declare -F | awk '$3 ~ /^test_/ {print $3}' | tr '\n' ' ')"
