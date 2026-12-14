#!/usr/bin/bash
# shellcheck disable=SC2034
# /usr/local/lib/node-lib.sh
#
# Helper library for scripts that may run in single-node or two-node mode.
# Replaces two-node-lib.sh with mode-aware behavior.
#
# Sourced as the very first non-comment line in every VM disk management
# and ZFS clone script.
#
# Sourcing this file:
#   1. Loads /etc/zfsutilities-node.conf (or falls back to /etc/two-node.conf
#      for backward compatibility), failing clearly if neither exists.
#   2. In single-node mode: sets STORAGE_HOST=COMPUTE_HOST=THIS_HOST,
#      leaves iSCSI vars empty.
#   3. In two-node mode: validates all required vars as before.
#   4. Defines mode-check and pool helper functions.
#
# After this file has been sourced, the following are available to the caller:
#
#   node_mode         "single-node" or "two-node" (copied from NODE_MODE)
#   storage_host      short hostname of the storage host (= this_host in single-node)
#   compute_host      short hostname of the compute host (= this_host in single-node)
#   this_host         short hostname of this machine (always set)
#
#   Two-node only:
#   storage_ip        iSCSI portal IP on the storage network
#   iqn_prefix        iSCSI target IQN prefix
#   pool_target       associative array: pool name -> target short name
#                     (copied from POOL_TARGET)
#   expected_iscsi_devices
#                     optional minimum iSCSI device (LUN) count used by
#                     rescan-storage's low-device warning (copied from
#                     EXPECTED_ISCSI_DEVICES; empty disables the warning)
#
#   The node config file itself uses the uppercase names NODE_MODE,
#   STORAGE_HOST, COMPUTE_HOST, STORAGE_IP, IQN_PREFIX, POOL_TARGET,
#   EXPECTED_ISCSI_DEVICES (optional). Those are externally set (config file /
#   tests) and stay uppercase; this library exposes lowercase copies for
#   internal use.
#
#   is_single_node          returns 0 in single-node mode
#   is_two_node             returns 0 in two-node mode
#   pool_to_target <pool>   echoes the full IQN (two-node only), returns 1 if unknown or single-node
#   pool_list               echoes valid pool names from pool_target (two-node only)
#   is_known_pool <pool>    two-node: returns 0 if pool is in pool_target; else 1
#   lio_refresh_target_list populates the live LIO target-list cache (storage host)
#   target_in_live_tree <iqn>   0 when the IQN exists in the live LIO tree
#   find_live_short_targets <short>  live targets matching a target short name
#   live_converged_prefix   prints the unambiguous live prefix when the conf drifted
#   converge_iqn_prefix <p> rewrites node.conf IQN_PREFIX (backup kept) + runtime copy
#   gen_mac                 generates a Proxmox-compatible random MAC address
#   get_json_archive_path   reads archive_path from the JSON config file

# Co-operate with bashinit: ensure $mydir is set when this library is sourced
# before bashinit runs.  bashinit itself will overwrite nothing if $mydir is
# already set, so this is safe to call first.
if [[ -z "${mydir:-}" && -n "${BASH_SOURCE[1]:-}" ]]; then
    mydir=$(cd "$(dirname "$(realpath "${BASH_SOURCE[1]}")")" && pwd)
fi

# Minimal log_msg fallback for the rare case this library is sourced before
# bashinit.  The real bashinit log_msg will replace this once it is loaded.
if [[ $(type -t log_msg 2>/dev/null) != "function" ]]; then
    function log_msg {
        local caller_file="${BASH_SOURCE[1]:-node-lib.sh}"
        local caller_line="${BASH_LINENO[0]}"
        echo "$(realpath "$caller_file"):$caller_line: $*" >&2
    }
fi

# Load centralized paths if not already inherited from bashinit.
if [[ -z "${ZFSUTILITIES_SYSTEM_CONFIG_DIR:-}" ]]; then
    PATHS_LIB="${PATHS_LIB:-$(find_zfsutility_script paths.sh)}"
    if [[ -n "$PATHS_LIB" ]]; then
        # shellcheck source=/dev/null
        source "$PATHS_LIB"
    fi
fi

: "${NODE_CONF:=${ZFSUTILITIES_SYSTEM_CONFIG_DIR:-/etc/zfsutilities}/node.conf}"

# Backward compatibility: fall back to legacy /etc/zfsutilities-node.conf and
# /etc/two-node.conf if the new conf doesn't exist.
if [[ ! -r "$NODE_CONF" ]]; then
    if [[ -r "${ZFSUTILITIES_LEGACY_NODE_CONF:-/etc/zfsutilities-node.conf}" ]]; then
        NODE_CONF="${ZFSUTILITIES_LEGACY_NODE_CONF:-/etc/zfsutilities-node.conf}"
    elif [[ -r "${ZFSUTILITIES_LEGACY_TWO_NODE_CONF:-/etc/two-node.conf}" ]]; then
        NODE_CONF="${ZFSUTILITIES_LEGACY_TWO_NODE_CONF:-/etc/two-node.conf}"
    else
        log_msg "FATAL: Missing $NODE_CONF"
        log_msg "FATAL:   Install via: bin/install-single-node or install-two-node"
        exit 1
    fi
fi

# shellcheck source=/etc/zfsutilities-node.conf
source "$NODE_CONF"

# Persistent lowercase copy of the resolved conf path: callers (and tests)
# often source this library via a temporary `NODE_CONF=... source ...`
# assignment, which reverts once source returns — runtime helpers must not
# re-read $NODE_CONF at call time.
node_conf="$NODE_CONF"

# Backward compat: configs without NODE_MODE are legacy two-node configs
node_mode="${NODE_MODE:-two-node}"
this_host=$(hostname -s)

is_single_node() { [[ "$node_mode" == "single-node" ]]; }
is_two_node()    { [[ "$node_mode" == "two-node" ]]; }

if is_single_node; then
    storage_host="${STORAGE_HOST:-$this_host}"
    compute_host="${COMPUTE_HOST:-$this_host}"
    storage_ip="${STORAGE_IP:-}"
    iqn_prefix="${IQN_PREFIX:-}"
    # -g is required: libraries are loaded through bashinit's source_helper
    # function (e.g. unarchive-vm's ssh payloads), and a bare declare here
    # would create a function-local that vanishes when source_helper returns,
    # emptying the map under pool_to_target/pool_list/is_known_pool.
    declare -gA pool_target=() 2>/dev/null || true
else
    # Two-node mode: copy the externally set config vars to lowercase and
    # validate the copies.
    storage_host="${STORAGE_HOST:-}"
    compute_host="${COMPUTE_HOST:-}"
    storage_ip="${STORAGE_IP:-}"
    iqn_prefix="${IQN_PREFIX:-}"
    for _v in storage_host compute_host storage_ip iqn_prefix; do
        if [[ -z "${!_v:-}" ]]; then
            log_msg "FATAL: $NODE_CONF: $_v is empty or unset"
            exit 1
        fi
    done
    unset _v

    # POOL_TARGET is declared by the sourced node.conf, not in this file.
    # shellcheck disable=SC2153
    if ! declare -p POOL_TARGET >/dev/null 2>&1; then
        log_msg "FATAL: $NODE_CONF: POOL_TARGET associative array is not declared"
        exit 1
    fi
    # -g is required: libraries are loaded through bashinit's source_helper
    # function, and a bare declare here would create a function-local that
    # vanishes when source_helper returns, emptying the map under
    # pool_to_target/pool_list/is_known_pool.
    declare -gA pool_target=()
    for _pool in "${!POOL_TARGET[@]}"; do
        pool_target["$_pool"]="${POOL_TARGET[$_pool]}"
    done
    unset _pool
fi

# Optional in either mode (consumed only by two-node iSCSI scripts): the
# operator-declared minimum iSCSI device count for rescan-storage's
# low-device warning.  Empty means "no expectation declared" and disables it.
expected_iscsi_devices="${EXPECTED_ISCSI_DEVICES:-}"

# One-shot per-process cache of the local LIO target list. Empty string
# means "not probed yet"; after a probe the variable is always set
# (possibly to an empty list). lio_refresh_target_list populates it in the
# CURRENT shell; command substitution of the printers below only reads it
# (a subshell copy cannot write back), so looping callers refresh once
# before looping.
_lio_target_list=""
declare -gA _lio_warned_targets=() 2>/dev/null || true

# Populate the target-list cache from the live LIO tree. Storage host with
# targetcli installed only; returns 1 (printing nothing) otherwise.
lio_refresh_target_list() {
    [[ "$(hostname -s)" == "$storage_host" ]] || return 1
    command -v targetcli >/dev/null 2>&1 || return 1
    _lio_target_list=$(targetcli /iscsi ls 2>/dev/null || true)
    return 0
}

# Print the cached target list, probing first when the cache is empty.
# Always succeeds (an unprobeable tree prints as an empty list).
lio_target_list_cached() {
    if [[ -z "$_lio_target_list" ]]; then
        lio_refresh_target_list || true
    fi
    printf '%s\n' "$_lio_target_list"
}

# Print the unique iqn.* target names from the live tree, one per line.
# The token filter is the RFC 3720 iSCSI-name grammar regex also used by
# probe_target_usage. Always succeeds (empty output = no live targets).
lio_target_iqns() {
    lio_target_list_cached | grep -o 'iqn\.[A-Za-z0-9.:_-]*' | sort -u
    return 0
}

# target_in_live_tree <full-iqn>: 0 when the target exists in the live LIO
# tree, 1 when it does not (or the tree cannot be probed).
target_in_live_tree() {
    local iqns
    iqns=$(lio_target_iqns)
    printf '%s\n' "$iqns" | grep -qxF -- "$1" || return 1
    return 0
}

# find_live_short_targets <short-name>: print every live target whose short
# name matches, regardless of IQN prefix (the drift scan setup-iscsi-targets
# uses to find orphan targets). Always succeeds.
find_live_short_targets() {
    local short="$1" iqn
    while IFS= read -r iqn; do
        [[ "$iqn" == *":${short}" ]] || continue
        printf '%s\n' "$iqn"
    done < <(lio_target_iqns)
    return 0
}

# live_converged_prefix: decide whether node.conf's IQN_PREFIX can be
# auto-corrected to the live target tree: at least one live target uses a
# configured pool short name, ALL such targets share a single prefix, and
# that prefix differs from the configured one. Colon-bearing prefixes are
# refused (callers exchange this value inside colon-separated markers).
# Prints the live prefix and returns 0; returns 1 with no output when
# there is nothing unambiguous to correct (no live pool targets, mixed
# prefixes, or the conf prefix already matches the tree).
live_converged_prefix() {
    local -A shorts=()
    local pool iqn short prefix found=""
    for pool in "${!pool_target[@]}"; do
        shorts["${pool_target[$pool]}"]=1
    done
    while IFS= read -r iqn; do
        short="${iqn##*:}"
        [[ -n "${shorts[$short]:-}" ]] || continue
        prefix="${iqn%:*}"
        if [[ -z "$found" ]]; then
            found="$prefix"
        elif [[ "$found" != "$prefix" ]]; then
            return 1
        fi
    done < <(lio_target_iqns)
    [[ -n "$found" && "$found" != *:* && "$found" != "$iqn_prefix" ]] || return 1
    printf '%s\n' "$found"
    return 0
}

# converge_iqn_prefix <new-prefix>: rewrite IQN_PREFIX in node.conf and
# update this shell's iqn_prefix to match. Pure file operation — no LIO
# probing — so the compute host can converge its own node.conf when the
# storage host reports convergence. A timestamped backup is kept beside
# the conf. Refuses an invalid, colon-bearing, or unchanged prefix, or an
# unwritable conf; returns 0 only after a verified rewrite.
converge_iqn_prefix() {
    local new_prefix="$1" ts backup
    # RFC 3720 iSCSI-name grammar: "iqn." then date+authoritative-body
    # and naming-authority segments limited to [A-Za-z0-9.:_-] — colons
    # are allowed by the grammar but refused separately below because
    # callers exchange prefixes inside colon-separated markers.
    [[ "$new_prefix" =~ ^iqn\.[A-Za-z0-9.:_-]+$ ]] || return 1
    [[ "$new_prefix" != *:* ]] || return 1
    [[ "$new_prefix" != "$iqn_prefix" ]] || return 1
    [[ -f "$node_conf" && -w "$node_conf" ]] || return 1
    ts=$(date +%Y%m%dT%H%M%S)
    backup="${node_conf}.bak-${ts}"
    if ! sed -i".bak-${ts}" \
            "s|^IQN_PREFIX=.*|IQN_PREFIX=\"${new_prefix}\"|" "$node_conf"; then
        rm -f "$backup"
        return 1
    fi
    if ! grep -qxF "IQN_PREFIX=\"${new_prefix}\"" "$node_conf"; then
        # No IQN_PREFIX line was rewritten: restore the conf untouched.
        mv "$backup" "$node_conf"
        return 1
    fi
    iqn_prefix="$new_prefix"
    log_msg "INFO: ${node_conf}: IQN_PREFIX=${new_prefix} (prior copy: ${backup})"
    return 0
}

# Warn once per IQN when IQN-prefix drift is PROVEN: the constructed target
# is absent from the live LIO tree while a live target carries the same
# short name under a different prefix (e.g. after a reinstall in a
# different month), so LUN mapping would target a fresh/empty target while
# Proxmox still logs in to the old one. A pool with no live target under
# ANY prefix is not drift and stays silent: POOL_TARGET also names the
# pools export-iscsi-state writes its state map to, so configured pools
# routinely and deliberately run no iSCSI target. Best-effort and
# read-only: it never changes pool_to_target's result, runs only on the
# storage host (the only host with a LIO target tree), and stays silent
# when targetcli is absent or no targets exist yet (fresh install before
# setup-iscsi-targets).
_warn_when_target_missing() {
    local iqn="$1" live_iqn drifted=""
    [[ "$(hostname -s)" == "$storage_host" ]] || return 0
    command -v targetcli >/dev/null 2>&1 || return 0
    target_in_live_tree "$iqn" && return 0
    # Drift signature: a live target shares the short name under another
    # prefix. Any match counts — the constructed IQN is already absent.
    while IFS= read -r live_iqn; do
        [[ -n "$live_iqn" ]] && drifted="$live_iqn"
    done < <(find_live_short_targets "${iqn##*:}")
    [[ -n "$drifted" ]] || return 0
    if [[ -n "${_lio_warned_targets[$iqn]:-}" ]]; then
        return 0
    fi
    _lio_warned_targets["$iqn"]=1
    log_msg "WARN: pool_to_target: target $iqn does not exist in the local LIO target tree"
    log_msg "WARN:   but ${drifted} does — node.conf's IQN_PREFIX has drifted"
    log_msg "WARN:   from the live targets; LUNs would map to the wrong target."
    log_msg "WARN:   Check 'targetcli /iscsi ls' and the IQN_PREFIX in $NODE_CONF."
    return 0
}

# probe_target_usage <full-iqn>
# Read-only usage probe for one iSCSI target, for the IQN-prefix-drift
# guards (setup-iscsi-targets orphan deletion, install-two-node drift
# confirmation): determines whether anything still consumes the target so
# those decisions never depend on the operator knowing what an ACL is or
# where Proxmox keeps guest configs.
#
# Prints plain-language evidence lines via log_msg and returns:
#   0 — VERIFIED UNUSED: no guest config on the compute host references
#       the target and no live iSCSI session is attached to it
#   1 — IN USE or UNVERIFIABLE: a guest config references it, a live
#       session is attached, or the compute host could not be reached
#       (unreachable is treated as in use, so the unsafe action is the
#       one that gets refused)
#
# Storage-side ACL state is printed as context only: two-node targets may
# run demo-mode ACLs (generate_node_acls=1), where an empty ACL list
# means "any initiator may log in", not "nobody uses it" — the
# authoritative usage signal is the compute host. Strictly read-only.
probe_target_usage() {
    local iqn="$1"

    # An IQN's alphabet is [A-Za-z0-9.:_-]; anything else is not ours to
    # interpolate into the ssh command string below — refuse rather than
    # risk it.
    [[ "$iqn" =~ ^iqn\.[A-Za-z0-9.:_-]+$ ]] || return 1
    [[ "$(hostname -s)" == "$storage_host" ]] || return 1
    command -v targetcli >/dev/null 2>&1 || return 1

    # The two regexes in this function are character-class filters over the
    # iSCSI-name grammar (RFC 3720: "iqn." followed by date- and
    # domain-qualified names, colon-separated; the only characters legal in
    # any of its segments are letters, digits, dots, colons, underscores,
    # and hyphens):
    #   ^iqn\.[A-Za-z0-9.:_-]+$   — full-string validation of the caller's
    #                               IQN argument (safety fence above)
    #   iqn\.[A-Za-z0-9.:_-]*     — extraction of initiator IQN tokens from
    #                               targetcli's acls-ls listing
    # Both are anchored on the literal "iqn." prefix; neither needs
    # alternation or look-around.

    local acl_initiators
    acl_initiators=$(targetcli "/iscsi/${iqn}/tpg1/acls" ls 2>/dev/null \
        | grep -o 'iqn\.[A-Za-z0-9.:_-]*' | sort -u | tr '\n' ' ')
    if [[ -n "$acl_initiators" ]]; then
        log_msg "INFO: probe: ${iqn} — ACL initiators: ${acl_initiators}"
    elif targetcli "/iscsi/${iqn}/tpg1" get attribute generate_node_acls 2>/dev/null \
            | grep -q "generate_node_acls=1"; then
        log_msg "INFO: probe: ${iqn} — demo-mode ACLs (any initiator may log" \
            "in; an empty ACL list is normal)"
    fi

    # One round trip: guest configs referencing the IQN (VM and container),
    # plus the count of live initiator sessions. The trailing echo makes
    # the remote command's exit status 0 even when grep finds nothing.
    local remote_out
    # -n: read-only probe; never drain an answer feed shared with a caller.
    if ! remote_out=$(ssh -n -o ConnectTimeout=5 -o BatchMode=yes "root@${compute_host}" \
            "grep -l -- '${iqn}' /etc/pve/qemu-server/*.conf /etc/pve/lxc/*.conf 2>/dev/null; \
             echo SESSIONS:\$(iscsiadm -m session 2>/dev/null | grep -c -- '${iqn}')" \
            2>/dev/null); then
        log_msg "WARN: probe: could not verify ${iqn} — ${compute_host}" \
            "unreachable via SSH; treating as in use"
        return 1
    fi

    local session_count vm_configs conf
    session_count="${remote_out##*SESSIONS:}"
    vm_configs="${remote_out%%SESSIONS:*}"
    session_count="${session_count//[[:space:]]/}"
    vm_configs="${vm_configs//$'\n'/ }"

    if [[ -n "${vm_configs// /}" ]]; then
        log_msg "WARN: probe: ${iqn} — guest configs on ${compute_host} still" \
            "reference this target:"
        # shellcheck disable=SC2086 # word-splitting the grep -l list is intended
        for conf in $vm_configs; do
            log_msg "WARN: probe:   $(basename "$conf")"
        done
        return 1
    fi
    if [[ "$session_count" =~ ^[0-9]+$ && "$session_count" -gt 0 ]]; then
        log_msg "WARN: probe: ${iqn} — ${session_count} live iSCSI session(s) attached"
        return 1
    fi

    log_msg "INFO: probe: ${iqn} — no guest config on ${compute_host}" \
        "references this target and no live session exists (verified unused)"
    return 0
}

# pool_to_target <pool> -> echoes the full IQN, returns 1 if pool unknown or single-node
pool_to_target() {
    local pool="$1"
    if is_single_node; then
        log_msg "WARN: pool_to_target: iSCSI not available in single-node mode"
        return 1
    fi
    local short="${pool_target[$pool]:-}"
    if [[ -z "$short" ]]; then
        log_msg "WARN: Unknown pool: $pool (not in POOL_TARGET in $NODE_CONF)"
        return 1
    fi
    local iqn="${iqn_prefix}:${short}"
    _warn_when_target_missing "$iqn"
    echo "$iqn"
}

# pool_list -> echoes valid pool names, one per line (two-node only; empty in single-node)
pool_list() {
    is_single_node && return 0
    printf '%s\n' "${!pool_target[@]}"
}

# is_known_pool <pool> -> 0 if in POOL_TARGET, 1 otherwise (always 1 in single-node)
is_known_pool() {
    is_single_node && return 1
    [[ -n "${pool_target[$1]:-}" ]]
}

# remote_zfsutilities_bin <host>
# SSH to root@host and resolve the active version's bin/ directory via the
# /usr/local/lib/zfsutilities/current symlink.  Prints the resolved path and
# returns 0 on success; returns 1 if the remote path cannot be resolved.
remote_zfsutilities_bin() {
    local host="$1"
    local bin_path
    # -n keeps this query-only ssh from draining a piped-stdin answer feed
    # (an interactive script between prompts loses its queued answers).
    bin_path=$(ssh -n -o ConnectTimeout=10 "root@${host}" \
        'realpath /usr/local/lib/zfsutilities/current/bin 2>/dev/null' \
        '|| readlink -f /usr/local/lib/zfsutilities/current/bin 2>/dev/null' \
        2>/dev/null)
    if [[ -n "$bin_path" ]]; then
        printf '%s\n' "$bin_path"
        return 0
    fi
    return 1
}

# remote_zfsutility_script <host> <name>
# Combine remote_zfsutilities_bin and find_zfsutility_script semantics for
# remote execution.  Prints "<remote_bin>/<name>" when resolution succeeds,
# otherwise prints just "<name>" so the caller can fall back to the remote
# PATH.
remote_zfsutility_script() {
    local host="$1"
    local name="$2"
    local remote_bin
    remote_bin=$(remote_zfsutilities_bin "$host")
    if [[ -n "$remote_bin" ]]; then
        printf '%s/%s\n' "$remote_bin" "$name"
    else
        printf '%s\n' "$name"
    fi
}

# ------------------------------------------------------------------
# Clone helpers
# ------------------------------------------------------------------
# These are used by scripts in bin/ that manage VM clones.  They live here
# because those scripts already source node-lib.sh for single-node / two-node
# configuration.

# Generate a Proxmox-compatible random MAC address.
gen_mac() {
    printf 'BC:24:11:%02X:%02X:%02X' \
        $((RANDOM % 256)) $((RANDOM % 256)) $((RANDOM % 256))
}

# Read the archive_path value from the JSON config file.
get_json_archive_path() {
    local config_file=\
"${JSON_CONFIG:-${ZFSUTILITIES_CONFIG_PATH:-/var/lib/zfsutilities/config.json}}"
    # Legacy fallback: use the old path if the new one has not been migrated yet.
    local legacy_config="${ZFSUTILITIES_LEGACY_CONFIG_PATH:-/root/.config/zfsutilities.json}"
    if [[ ! -e "$config_file" && -f "$legacy_config" ]]; then
        config_file="$legacy_config"
    fi
    python3 -c "
import json
try:
    with open('${config_file}') as f:
        c = json.load(f)
    print(c.get('archive_path', ''), end='')
except Exception:
    pass
"
}

# Read the archive_rate_limit value from the JSON config file (a rate
# value such as 100M, or empty for unlimited).
get_json_archive_rate_limit() {
    local config_file=\
"${JSON_CONFIG:-${ZFSUTILITIES_CONFIG_PATH:-/var/lib/zfsutilities/config.json}}"
    local legacy_config="${ZFSUTILITIES_LEGACY_CONFIG_PATH:-/root/.config/zfsutilities.json}"
    if [[ ! -e "$config_file" && -f "$legacy_config" ]]; then
        config_file="$legacy_config"
    fi
    python3 -c "
import json
try:
    with open('${config_file}') as f:
        c = json.load(f)
    print(c.get('archive_rate_limit', ''), end='')
except Exception:
    pass
"
}

# Write one key into the JSON config file, creating the file when missing.
# An empty value removes the key. Usage: save_json_config_key <key> <value>
save_json_config_key() {
    local key="$1" value="$2"
    local config_file=\
"${JSON_CONFIG:-${ZFSUTILITIES_CONFIG_PATH:-/var/lib/zfsutilities/config.json}}"
    python3 - "$config_file" "$key" "$value" << 'PYEOF'
import json, os, sys
conf_file, key, value = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    with open(conf_file) as f:
        c = json.load(f)
except Exception:
    c = {}
if value == "":
    c.pop(key, None)
else:
    c[key] = value
os.makedirs(os.path.dirname(conf_file), exist_ok=True)
with open(conf_file, 'w') as f:
    json.dump(c, f, indent=2)
PYEOF
}

# Join a path under a mountpoint without doubling the slash: an absolute
# suffix (e.g. /etc/pve/qemu-server/205.conf mirrored under an archive
# mount) or a trailing slash on the mount must not produce "//".
# Usage: path_under_mount <mount> <path>  (prints the joined path)
path_under_mount() {
    local mount="$1" suffix="$2"
    printf '%s/%s' "${mount%/}" "${suffix#/}"
}

# Stop everything a shipped payload left running on <host>. Every process
# of a shipped run carries the run's ZFSU_RUN_ID in its environment (the
# remote command sets it), so the whole tree is found by that tag — not by
# name and not by session — and signalled: TERM first, KILL after the grace
# (seconds; ZFSU_REAP_GRACE overrides the 10 s default). A killed local
# ssh client does not stop its remote payload (there is no terminal to hang
# up), so without this an interrupted run keeps copying and keeps its zvols
# open. Prints the number of processes stopped. Usage:
#   node_reap_remote_run <host> <run_id>
node_reap_remote_run() {
    local host="$1" run_id="$2" grace="${ZFSU_REAP_GRACE:-10}"
    timeout $((grace + 30)) ssh -o BatchMode=yes -o ConnectTimeout=10 \
        root@"$host" bash -s -- "$run_id" "$grace" << 'REAP'
id="$1"; grace="$2"; pids=""; alive=""
# Grep pattern (a whole line, with grep -x): ZFSU_RUN_ID=<run id>
# Purpose: Find every process of the run by its tag alone. `tr` splits the
#          process's environment on NULs, so the tag is one line of it.
# Example: "ZFSU_RUN_ID=3f2a9c1e-7b4d-4e8a-9c21-5d6f7a8b9c0d"
for d in /proc/[0-9]*; do
    p="${d#/proc/}"
    [[ "$p" == "$$" ]] && continue
    if { tr '\0' '\n' < "$d/environ" | grep -qx "ZFSU_RUN_ID=$id"; } 2>/dev/null; then
        pids="$pids $p"
    fi
done
if [[ -z "$pids" ]]; then
    echo 0
    exit 0
fi
# shellcheck disable=SC2086  # word splitting of the pid list is intended
kill -TERM $pids 2>/dev/null
for ((n = 0; n < grace * 10; n++)); do
    alive=""
    for p in $pids; do
        # Regex: ^State:[[:space:]]*[ZX]
        # Purpose: Recognize a process that is already dead: Z is a zombie
        #          (dead, waiting to be reaped) and X is dead.
        # Example: "State:  Z (zombie)" in /proc/<pid>/status
        if [[ -d "/proc/$p" ]] \
            && ! grep -q '^State:[[:space:]]*[ZX]' "/proc/$p/status" 2>/dev/null; then
            alive="$alive $p"
        fi
    done
    [[ -z "$alive" ]] && break
    sleep 0.1
done
# shellcheck disable=SC2086  # word splitting of the pid list is intended
[[ -n "$alive" ]] && kill -KILL $alive 2>/dev/null
set -- $pids
echo "$#"
REAP
}

# Exit cleanup of a run this shell shipped (see _node_ssh_payload): when
# this shell dies while run <run_id> is still marked active, stop the run
# on <host>. A run seen back clears the mark, which makes this a no-op.
_node_reap_if_active() {
    local host="$1" run_id="$2"
    [[ "${_node_remote_run_active:-}" == "$run_id" ]] || return 0
    _node_remote_run_active=""
    _node_reap_run "$host" "$run_id"
}

# Stop run <run_id> on <host> and say what became of it.
_node_reap_run() {
    local host="$1" run_id="$2" stopped
    if ! stopped=$(node_reap_remote_run "$host" "$run_id" 2>/dev/null); then
        log_msg "WARN: Could not stop the interrupted run on ${host}"
        log_msg "WARN:   Check ${host} for leftover dd and zfs processes"
    elif [[ "$stopped" -gt 0 ]]; then
        log_msg "WARN: Interrupted: stopped ${stopped} leftover process(es) on ${host}"
    else
        log_verb "Nothing of the interrupted run was left running on ${host}."
    fi
}

# Detached watcher of a run shipped from a subshell — a command
# substitution's, or a background subshell's. That subshell's exit cleanup
# is not to be relied on: on a hangup, bash now and then kills the subshell
# and the script's shell both without running either exit trap (measured
# 2026-12-14 on bash 5.2.21: five of twenty plain-bash runs, no project code
# involved), and then nothing is left that knows the run is out. The watcher
# stands outside the script for that: in a session of its own, so no signal
# to the script's group reaches it, waiting on a pipe whose write end the
# shipping subshell holds. It wakes when that subshell is gone — however it
# went — and stops the run, unless the subshell had seen the run back and
# removed its record first. Its output is not the command's: stdout is
# dropped, and what it has to say goes to the script's stderr and the
# session log. Returns 1, and starts nothing, where ssh is a shell function
# of this shell (a test's stand-in, which a separate process could not
# reach) or where the library's own directory cannot be found.
# Usage: _node_watch_run <record file> <host> <run_id>
#   (leaves the pipe's write end open on _node_watch_fd for the caller)
_node_watch_run() {
    local record="$1" host="$2" run_id="$3" lib="${BASH_SOURCE[0]}"
    [[ "$lib" == */* && "$(type -t ssh)" != "function" ]] || return 1
    exec {_node_watch_fd}> >(
        setsid bash -c '
            record="$1"; host="$2"; run_id="$3"
            # Thirty days at the most: a payload may legitimately run for
            # days, but no wait is open-ended.
            timeout 2592000 cat > /dev/null
            [[ -f "$record" ]] || exit 0
            rm -f -- "$record"
            source "$4/../bin/bashinit"
            source "$4/node-lib.sh"
            _node_reap_run "$host" "$run_id"
        ' _ "$record" "$host" "$run_id" "${lib%/*}" > /dev/null
    )
}

# True when $1 is a NAME=value word: an environment assignment for the
# remote command, not a host or a payload argument.
# Regex: ^[A-Za-z_][A-Za-z0-9_]*$
# Purpose: Accept only a shell variable name in front of the `=`, so a word
#          that merely carries one (`vm-disk-1=x`, `=x`) is not taken for
#          an assignment.
# Example: "ZFSUTILITIES_LOG_INHERIT=" and "FOO=bar baz" match (the value may
#          be empty and may hold spaces); "two", "vm-100-disk-1" and "1a=x"
#          do not.
_node_is_assignment() {
    local name="${1%%=*}"
    [[ "$1" == *=* && "$name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]
}

# Ship the payload file over `ssh bash -s` to <host>, tagged so an
# interrupt can stop it there (see node_reap_remote_run). Leading -o words
# are passed to ssh as its options, and NAME=value words after them become
# environment assignments in front of the remote command (each value
# quoted for the remote shell). Positional arguments after the file
# become the payload's "$@"; transfer_rate_limit is forwarded. Returns the
# payload's exit status.
#
# What stops the run when its ssh does not come back depends on who ships
# it. From the script's own shell, the mark and the exit cleanup above: bash
# runs that shell's exit trap for every interrupt of the script. From a
# subshell, the detached watcher: that subshell's exit trap is not run on
# every interrupt, so the run is recorded in a file and the watcher, not
# the subshell, is what acts. Where no watcher can stand, the subshell is
# treated like the script's shell. A run is seen back when its ssh returns
# with the payload's own status, or 255 for a failure of the transport; a
# client killed here (128 + the signal) leaves its payload running on the
# node, and the run is stopped at once.
# Usage: _node_ssh_payload [-o option]... [NAME=value]... <host> <payload_file> <args...>
_node_ssh_payload() {
    local host _nsp_file run_id rc=0 record="" candidate=""
    local -a ssh_opts=() remote_env=()
    while [[ "${1:-}" == "-o" ]]; do
        ssh_opts+=(-o "$2")
        shift 2
    done
    while _node_is_assignment "${1:-}"; do
        remote_env+=("${1%%=*}=$(printf '%q' "${1#*=}")")
        shift
    done
    host="$1"
    _nsp_file="$2"
    shift 2
    run_id=$(cat /proc/sys/kernel/random/uuid 2>/dev/null) \
        || run_id="$$-${RANDOM}-${SECONDS}"
    if [[ "$BASHPID" != "$$" ]]; then
        # Where no watcher can stand, no record stays behind either: the
        # mark below serves alone.
        candidate=$(mktemp "${TMPDIR:-/tmp}/zfsu-run.XXXXXX") \
            && printf '%s\n' "$host" > "$candidate" \
            && _node_watch_run "$candidate" "$host" "$run_id" && record="$candidate" \
            || { [[ -n "$candidate" ]] && rm -f -- "$candidate"; candidate=""; }
    fi
    if [[ -z "$record" ]]; then
        if declare -f append_exit_trap >/dev/null 2>&1; then
            append_exit_trap "_node_reap_if_active '$host' '$run_id'"
            _node_remote_run_active="$run_id"
        fi
    fi
    # ssh runs with the watcher's pipe closed: whatever ssh starts (a
    # connection that outlives it, a stand-in's payload) must not hold the
    # write end open and keep the watcher waiting.
    # The remote command is one word: ssh joins its arguments with spaces
    # for the remote shell, and a stand-in reads them as they arrive here.
    local -a remote_words=("ZFSU_RUN_ID='${run_id}'"
        "transfer_rate_limit='${transfer_rate_limit:-}'" "bash" "-s")
    if (( ${#remote_env[@]} > 0 )); then
        remote_words=("${remote_env[@]}" "${remote_words[@]}")
    fi
    local remote_cmd="${remote_words[*]}"
    local -a ssh_cmd=()
    if (( ${#ssh_opts[@]} > 0 )); then
        ssh_cmd=("${ssh_opts[@]}")
    fi
    ssh_cmd+=(root@"$host" "$remote_cmd")
    ssh_cmd+=("$@")
    if [[ -n "$record" ]]; then
        ( exec {_node_watch_fd}>&-; exec ssh "${ssh_cmd[@]}" ) < "$_nsp_file" || rc=$?
        rm -f -- "$record"
        exec {_node_watch_fd}>&-
    else
        ssh "${ssh_cmd[@]}" < "$_nsp_file" || rc=$?
    fi
    if (( rc > 128 && rc != 255 )); then
        # The client was killed here, and a killed client leaves its payload
        # running on the node: stop the run now. The exit cleanup and the
        # watcher remain the backstop for a shipping shell that dies before
        # it gets this far.
        _node_reap_run "$host" "$run_id"
    fi
    _node_remote_run_active=""
    return "$rc"
}

# `ssh root@<host> bash -s` with the payload on standard input — the shape
# of a raw ssh here-document — shipped so an interrupt stops it on <host>
# (see _node_ssh_payload): the payload is spooled to a file first. A raw
# ssh here-document carries no run tag, and a killed local ssh client
# leaves its remote payload running. Leading -o words go to ssh. An `env`
# word and the NAME=value words after it become environment assignments in
# front of the remote command, as `ssh host env NAME=value bash -s` would
# have made them. What follows `bash -s` is the payload's "$@" (a leading
# `--` is passed on). Returns the payload's exit status, or 8 for a command
# line that is not this shape.
# Usage: node_ssh_bash_s [-o option]... root@<host> [env NAME=value...] bash -s [--] [args...]
#        << 'EOF'
node_ssh_bash_s() {
    local dest payload rc=0
    local -a ssh_opts=() remote_env=()
    while [[ "${1:-}" == "-o" ]]; do
        ssh_opts+=(-o "$2")
        shift 2
    done
    dest="${1:-}"
    shift ${1:+1}
    [[ "${1:-}" == "env" ]] && shift
    while _node_is_assignment "${1:-}"; do
        remote_env+=("$1")
        shift
    done
    if [[ "$dest" != root@* || "${1:-}" != "bash" || "${2:-}" != "-s" ]]; then
        log_msg "FATAL: node_ssh_bash_s expects 'root@<host> [env NAME=value...] bash -s'" \
            "and then the payload's arguments (got: $dest $*)."
        return 8
    fi
    shift 2
    payload=$(mktemp "${TMPDIR:-/tmp}/zfsu-payload.XXXXXX")
    if declare -f append_exit_trap >/dev/null 2>&1; then
        append_exit_trap "rm -f '$payload'"
    fi
    cat > "$payload"
    # shellcheck disable=SC2086  # the options and assignments are separate words
    _node_ssh_payload ${ssh_opts[@]+"${ssh_opts[@]}"} ${remote_env[@]+"${remote_env[@]}"} \
        "${dest#root@}" "$payload" "$@" || rc=$?
    rm -f -- "$payload"
    return "$rc"
}

# Run a payload (read from stdin, like an ssh here-doc) on the storage
# host. When this shell already IS the storage host the payload runs
# locally in a subshell — so its `set -e` dies with it and the caller's
# shell functions (including test mocks) stay visible — with
# ZFSUTILITIES_BIN_DIR pointing at the orchestrator's helper directory;
# otherwise the payload ships over `ssh bash -s` with transfer_rate_limit
# forwarded, and an interrupt of this shell stops it on the storage host
# (_node_ssh_payload). Positional arguments after the function name become
# the payload's "$@". Usage:
#   on_storage <args...> << 'EOF' ... payload ... EOF
on_storage() {
    local payload_tmp rc
    payload_tmp=$(mktemp "${TMPDIR:-/tmp}/zfsu-payload.XXXXXX")
    # The path is baked into the handler (payload_tmp is local and gone by
    # exit time); the guard covers contexts without bashinit's trap helper.
    if declare -f append_exit_trap >/dev/null 2>&1; then
        append_exit_trap "rm -f '$payload_tmp'"
    fi
    cat > "$payload_tmp"
    if [[ "$(hostname -s)" == "$storage_host" ]]; then
        (
            export ZFSUTILITIES_BIN_DIR="${ZFSUTILITIES_BIN_DIR:-$mydir}"
            set -- "$@"
            # shellcheck disable=SC1090
            source "$payload_tmp"
        )
        rc=$?
    else
        _node_ssh_payload "$storage_host" "$payload_tmp" "$@"
        rc=$?
    fi
    rm -f "$payload_tmp"
    return $rc
}

# Mirror of on_storage for the compute host.
on_compute() {
    local payload_tmp rc
    payload_tmp=$(mktemp "${TMPDIR:-/tmp}/zfsu-payload.XXXXXX")
    if declare -f append_exit_trap >/dev/null 2>&1; then
        append_exit_trap "rm -f '$payload_tmp'"
    fi
    cat > "$payload_tmp"
    if [[ "$(hostname -s)" == "$compute_host" ]]; then
        (
            export ZFSUTILITIES_BIN_DIR="${ZFSUTILITIES_BIN_DIR:-$mydir}"
            set -- "$@"
            # shellcheck disable=SC1090
            source "$payload_tmp"
        )
        rc=$?
    else
        _node_ssh_payload "$compute_host" "$payload_tmp" "$@"
        rc=$?
    fi
    rm -f "$payload_tmp"
    return $rc
}
