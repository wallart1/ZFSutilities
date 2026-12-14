#!/usr/bin/bash
# property-manifest-lib.sh
# Property-manifest capture for backup fidelity: after a dataset's backup
# transfer verifies, record its locally-set properties next to the backup
# copy so a restore can replay them later. The transfer streams stay
# property-less (-cw) by design — the manifest is the only property
# carrier.
#
# Store shape: <destfs>/<source-pool>/zfsutilities-manifests — one small
# dedicated filesystem per backup root, created once (zfs create -p,
# canmount=on), inheriting the backup root's efficiency settings but
# never its protection flags: readonly=off is pinned at create time and
# re-asserted at capture time, so a guarded backup root (pool root
# readonly=on) cannot block the tool-owned store. It must stay
# unencrypted; a refusal to create it (e.g. under an encrypted parent)
# WARNs once and skips manifests for the rest of the run — fail open,
# the data still flows.
#
# One file per dataset per generation, named <dataset with / → %2F>@<snap>:
# a header (format version, dataset, snapshot, body sha256) followed by
# the sorted property=value lines of `zfs get -s local all` minus the
# exclusion set (properties the raw stream already carries or that cannot
# be set post-create; keylocation is deliberately kept). Files are written
# tmp+rename while the manifest dataset is temporarily mounted — mounted
# at first use, unmounted at propmanifest_finish and on EXIT, each only
# when this library did the mounting. Every use of the mount, and every
# unmount of it, happens under the store's write lock: a mount one job
# made is used by every job that finds the store mounted, so only that
# lock keeps an unmount from taking it away mid-write or mid-read.
#
# The replay half restores captured settings: propmanifest_replay finds a
# backup copy's manifest (exact generation first, newest available as the
# fallback), verifies the header and body checksum, and re-applies the
# properties with `zfs set` — keylocation additionally triggers a
# best-effort non-interactive `zfs load-key`. A restore received as
# encrypted sets propmanifest_skip_keylocation='Y' first: those datasets
# are encrypted with the restore key, and replaying the source's captured
# keylocation would repoint load-key at the wrong key file. The store is
# looked up at two backup-root depths, deepest first: a direct backup
# root, and the offsite hop, where an onward leg copied a whole backup
# root under another pool. Used by bin/zfsreplayprops, which zfsrestore,
# the GUI restore payload, and zfsrestoresendstream (.props siblings)
# share.
#
# The manifest dataset itself is snapshotted once per generation under
# the same generation snapname as the data, so ordinary snapshot
# retention prunes it in lockstep: pool-mode cleanup and zfsoffsiteretain
# enumerate it like any dataset, and the GUI backup prune step names the
# store explicitly. The manifest FILES are pruned by
# propmanifest_prune_files, invoked from retain(): a file lives exactly as
# long as its generation snapshot on the store.
#
# Contract: every failure is a WARN and rc 0. A manifest problem never
# fails a backup. Writes and the generation snapshot run under a write
# lock on the manifest dataset (zfslockmanager, like every mutation).

if [[ $(type -t log_msg 2>/dev/null) != "function" ]]; then
    source ~/bashinit
    bashinit
fi

# Run latches (plain assignments on purpose: this file is sourced at
# function scope, and plain assignments land in globals — a declare here
# would create source_helper-local variables that vanish on return).
_propmanifest_ok=""      # manifest dataset verified/created this process
_propmanifest_skip=""    # manifest dataset that failed — skipped since
_propmanifest_mounted="" # manifest dataset this library mounted (one per process)
_propmanifest_mnt=""     # mountpoint of the current manifest dataset

# Derive the manifest dataset that stores <fs>'s manifests when it is
# backed up under <destfs>. Pure string work — no zfs calls, safe in
# dry-run.
# Usage: propmanifest_dataset <destfs> <fs>
# Output: <destfs>/<first component of fs>/zfsutilities-manifests
function propmanifest_dataset {
    printf '%s/%s/zfsutilities-manifests\n' "$1" "${2%%/*}"
}

# True when a property name is excluded from manifests: the raw stream
# already carries it (encryption family, volblocksize), it is run state
# (keystatus), or it cannot be set post-create (encryptionroot).
# keylocation is deliberately NOT excluded — replay sets it and then
# best-effort loads the key.
# Usage: propmanifest_excluded <property-name>
# Returns: 0 excluded, 1 kept.
function propmanifest_excluded {
    case "$1" in
        encryption|keyformat|pbkdf2iters|keystatus|encryptionroot|volblocksize)
            return 0
            ;;
    esac
    return 1
}

# Escape a dataset name for use as a manifest file name ('/' → '%2F').
# Usage: propmanifest_escape <dataset>
# Output: the escaped name.
function propmanifest_escape {
    local name="$1"
    name="${name//\//%2F}"
    printf '%s\n' "$name"
}

# Ensure the manifest dataset exists. Idempotent per process and latched
# per manifest dataset: one refusal (e.g. an encrypted parent rejects the
# unencrypted child) WARNs once and every later capture on that store is
# a no-op. Fail open by contract — returns 0 either way.
# Usage: propmanifest_ensure_dataset <manifest-ds>
function propmanifest_ensure_dataset {
    local mds="$1"
    [[ "$_propmanifest_skip" = "$mds" ]] && return 0
    [[ "$_propmanifest_ok" = "$mds" ]] && return 0
    if zfs list -H -o name "$mds" >/dev/null 2>&1; then
        _propmanifest_ok="$mds"
        return 0
    fi
    local err
    # Created unmounted on purpose: propmanifest_mount is the single owner
    # of the store's mounted life (it records the mount only when THIS
    # library did it), so a create-time auto-mount would leak past
    # propmanifest_finish. -u keeps the bookkeeping honest. readonly=off
    # is explicit: without it a guarded backup root (pool root
    # readonly=on) is inherited, the store mounts read-only, and every
    # manifest write fails EROFS.
    if err=$(zfs create -pu -o readonly=off "$mds" 2>&1); then
        log_verb "Created property-manifest dataset $mds"
        _propmanifest_ok="$mds"
    else
        log_msg "WARN: Could not create property-manifest dataset $mds —" \
            "skipping property manifests for this run ($err)"
        _propmanifest_skip="$mds"
    fi
    return 0
}

# Collect a dataset's manifest body: the sorted property=value lines of
# its locally-set properties, exclusion set removed. User properties ride
# free (`zfs get -s local all` includes them). Empty output is valid —
# nothing is set locally; the header-only manifest still says so.
# Usage: propmanifest_props <fs>
# Output: sorted property=value lines (possibly empty).
# Returns: 1 when the zfs get itself fails (dataset gone mid-run).
function propmanifest_props {
    local fs="$1" raw line prop rest body=""
    if ! raw=$(zfs get -Hpo property,value,source -s local all "$fs" 2>/dev/null); then
        return 1
    fi
    while IFS= read -r line; do
        [[ -n "$line" ]] || continue
        prop="${line%%$'\t'*}"
        propmanifest_excluded "$prop" && continue
        rest="${line#*$'\t'}"
        body+="$prop=${rest%%$'\t'*}"$'\n'
    done <<< "$raw"
    printf '%s' "$body" | LC_ALL=C sort
}

# Ensure the manifest dataset is mounted and usable; the mountpoint
# directory lands in $_propmanifest_mnt (empty on failure). Must be
# called directly, never inside a command substitution — the failure
# latches and the EXIT trap it arms belong to the caller's shell, and a
# subshell would discard them. Failure (legacy/none mountpoint, mount
# refusal) latches a run-level skip. Mounts at most one manifest dataset
# per process; the unmount is guaranteed by propmanifest_finish (normal
# end) and an EXIT trap armed here (abnormal end), both only when this
# function mounted it. The caller holds the store's write lock, and keeps
# it for as long as it reads or writes through the mount.
# Usage: propmanifest_mount <manifest-ds>
# Sets: $_propmanifest_mnt (mountpoint directory, empty on failure).
function propmanifest_mount {
    local mds="$1" mp mounted
    _propmanifest_mnt=""
    mp=$(zfs get -H -o value mountpoint "$mds" 2>/dev/null) || mp=""
    if [[ -z "$mp" || "$mp" == "legacy" || "$mp" == "none" || "$mp" == "-" ]]; then
        log_msg "WARN: Property-manifest dataset $mds has no usable mountpoint" \
            "('${mp:-none}') — skipping property manifests for this run."
        _propmanifest_skip="$mds"
        return 0
    fi
    mounted=$(zfs get -H -o value mounted "$mds" 2>/dev/null) || mounted=""
    if [[ "$mounted" != "yes" ]]; then
        if ! zfs mount "$mds" 2>/dev/null; then
            log_msg "WARN: Could not mount $mds — skipping property" \
                "manifests for this run."
            _propmanifest_skip="$mds"
            return 0
        fi
        if [[ -z "$_propmanifest_mounted" ]]; then
            _propmanifest_mounted="$mds"
            # An abnormal end puts the mount away without waiting for a
            # lock: propmanifest_finish's own form for a dying process.
            if declare -f append_exit_trap >/dev/null 2>&1; then
                append_exit_trap "propmanifest_finish nowait"
            fi
        fi
    fi
    _propmanifest_mnt="$mp"
}

# Snapshot the manifest dataset under the same generation snapname as the
# data, so cleanup/zfsoffsiteretain retention prunes it in lockstep.
# Idempotent per generation: the first capture of a run creates it, the
# rest observe it exists. WARN-only on refusal.
# Usage: propmanifest_snapshot <manifest-ds> <snapname-with-@>
function propmanifest_snapshot {
    local mds="$1" snap="$2"
    if zfs list -t snapshot "$mds$snap" >/dev/null 2>&1; then
        return 0
    fi
    if ! zfs snapshot "$mds$snap" 2>/dev/null; then
        log_msg "WARN: Could not snapshot property-manifest dataset" \
            "$mds$snap — retention lockstep may lag this generation."
        return 0
    fi
    log_verb "Snapshot $mds$snap holds this generation's property manifests."
}

# Prune manifest files whose generation snapshot no longer exists on the
# manifest dataset. Snapshot retention prunes the store's snapshots like
# any dataset's; this sweep keeps the files in lockstep — a file
# outliving its snapshot is dead weight (replay's fallback only ever
# wants the newest file). Runs under the CALLER's write lock on the
# manifest dataset (retain holds it); mounts via propmanifest_mount and
# unmounts at the end (propmanifest_finish) when this library did the
# mounting. Dry-run aware; WARN-only, rc 0 always (the lib's contract).
# Usage: propmanifest_prune_files <manifest-ds>
function propmanifest_prune_files {
    local mds="$1"
    local mnt listing rc line fname snap removed=0
    local -A live=()

    propmanifest_mount "$mds"
    mnt="$_propmanifest_mnt"
    if [[ -z "$mnt" ]]; then
        return 0
    fi
    rc=0
    listing=$(zfs list -H -t snapshot -o name -d 1 "$mds" 2>/dev/null) || rc=$?
    if [[ $rc -ne 0 ]]; then
        log_msg "WARN: Cannot list snapshots of $mds — property-manifest" \
            "file prune skipped."
        propmanifest_finish
        return 0
    fi
    while IFS= read -r line; do
        [[ -n "$line" ]] && live["$line"]=1
    done <<< "$listing"

    for fname in "$mnt"/*@*; do
        [[ -f "$fname" ]] || continue
        fname="${fname##*/}"
        # Capture's in-flight temp files are not generation manifests.
        [[ "$fname" == .tmp.* ]] && continue
        snap="${fname##*@}"
        [[ -n "${live["$mds@$snap"]+x}" ]] && continue
        if [[ ${dryrun:-N} != 'N' ]]; then
            log_msg "INFO: Would: remove stale property manifest $fname from $mds."
            removed=$((removed + 1))
            continue
        fi
        if rm -f "$mnt/$fname"; then
            log_verb "Removed stale property manifest $fname from $mds."
            removed=$((removed + 1))
        else
            # The lib's contract: every failure WARNs (a read-only store
            # refuses the delete); the file stays for the next sweep.
            log_msg "WARN: Could not remove stale property manifest $fname from $mds."
        fi
    done
    if [[ $removed -gt 0 ]]; then
        if [[ ${dryrun:-N} != 'N' ]]; then
            log_msg "INFO: Would: prune $removed stale property manifests from $mds."
        else
            log_msg "INFO: Pruned $removed stale property manifests from $mds."
        fi
    fi
    propmanifest_finish
    return 0
}

# Capture one dataset's local properties into the manifest store under
# <destfs>, then snapshot the store in lockstep. Dry-run aware (honors
# the caller's $dryrun). Entire contract is fail-open: every failure
# WARNs and returns 0 — the backup result is never affected.
# Usage: propmanifest_capture <fs> <destfs> <snapname-with-@>
function propmanifest_capture {
    local fs="$1" destfs="$2" snap="$3"
    local mds mnt body sum fname dir tmpf count lock_rc lock_id werr
    mds=$(propmanifest_dataset "$destfs" "$fs")

    if [[ ${dryrun:-N} != 'N' ]]; then
        log_msg "INFO: Dry-run: Would capture property manifest for $fs under $mds"
        return 0
    fi

    # The lock manager is caller-provided (zfs-send-receive sources it);
    # without it there is no safe way to write — WARN and skip, fail open.
    if ! declare -f zfslock_wait_or_resolve >/dev/null 2>&1 \
            || ! declare -f zfslock_release >/dev/null 2>&1; then
        log_msg "WARN: Property manifest for $fs not written (lock manager not loaded)."
        return 0
    fi

    # Write lock on the manifest dataset — same manager and discipline as
    # every other mutation. Any lock failure WARNs and skips only this
    # dataset's manifest.
    propmanifest_release_other_store "$mds"
    lock_rc=0
    zfslock_wait_or_resolve "$mds" "w" \
        "property manifest capture: $fs -> $mds" || lock_rc=$?
    if [[ $lock_rc -ne 0 ]]; then
        log_msg "WARN: Property manifest for $fs not written (lock conflict on $mds)."
        return 0
    fi
    lock_id="$zfslock_id"

    propmanifest_ensure_dataset "$mds"
    if [[ "$_propmanifest_skip" = "$mds" ]]; then
        zfslock_release "$lock_id"
        return 0
    fi

    # Self-heal an inherited guard: a store created before the explicit
    # readonly=off (or under a readonly=on backup root) mounts read-only
    # and every write fails EROFS. The store is tool-owned, so the flag
    # is cleared here — under the write lock this capture already holds,
    # and only on the write path: replay mounts read-only and reads fine.
    # A refusal latches a run-level skip like the other store failures.
    if [[ "$(zfs get -H -o value readonly "$mds" 2>/dev/null)" == "on" ]]; then
        if ! zfs set readonly=off "$mds" 2>/dev/null; then
            log_msg "WARN: Could not clear readonly on $mds — skipping property" \
                "manifests for this run."
            _propmanifest_skip="$mds"
            zfslock_release "$lock_id"
            return 0
        fi
        log_verb "Cleared readonly on $mds for manifest writes."
    fi

    propmanifest_mount "$mds"
    mnt="$_propmanifest_mnt"
    if [[ -z "$mnt" ]]; then
        zfslock_release "$lock_id"
        return 0
    fi

    if ! body=$(propmanifest_props "$fs"); then
        log_msg "WARN: Property manifest for $fs not written (zfs get failed)."
        zfslock_release "$lock_id"
        return 0
    fi

    dir="$mnt"
    fname="$(propmanifest_escape "$fs")@${snap#@}"
    sum=$(printf '%s' "$body" | sha256sum | awk '{print $1}')
    tmpf="$dir/.tmp.${fname}.$$"
    # Probe the temp file openable first, then write and rename. The
    # redirections are ordered stderr-first so the shell's own failure
    # message lands in $werr — the WARN then names the real reason
    # (e.g. 'Read-only file system'), not just 'failed'.
    werr=""
    if ! werr=$(: 2>&1 > "$tmpf"); then :
    elif ! werr=$({
            printf '# zfsutilities property manifest v1\n'
            printf '# dataset: %s\n' "$fs"
            printf '# snapshot: %s\n' "$snap"
            printf '# sha256: %s\n' "$sum"
            printf '\n'
            printf '%s' "$body"
        } 2>&1 > "$tmpf"); then :
    elif ! werr=$(mv -f "$tmpf" "$dir/$fname" 2>&1); then :
    fi
    if [[ -n "$werr" ]]; then
        werr="${werr##*: }"
        [[ -n "$werr" ]] || werr="unknown failure"
        rm -f "$tmpf" 2>/dev/null || true
        log_msg "WARN: Property manifest for $fs not written (write to $mds" \
            "failed: $werr)."
        zfslock_release "$lock_id"
        return 0
    fi

    count=$(printf '%s' "$body" | grep -c '=' || true)
    log_verb "Wrote property manifest for $fs to $mds ($count properties)."

    propmanifest_snapshot "$mds" "$snap"
    zfslock_release "$lock_id"
    return 0
}

# Put away the store this library mounted: unmount it under the store's
# own write lock. The mount is shared — propmanifest_mount leaves a store
# another job mounted as it found it, and uses it — so only the lock that
# protects every read and write through the mount protects the unmount.
# A lock that cannot be had leaves the mount and the library's record in
# place (the EXIT trap asks again) and WARNs — a mount left behind with no
# message reads as a cleanup bug; "nowait" is that trap's own form: a
# dying process asks for the lock once and never waits for it. An unmount
# that fails WARNs the same way; "not currently mounted" is the goal state
# already reached. With no lock manager loaded nothing uses the store
# through this discipline, and the unmount is direct.
# Usage: propmanifest_finish [nowait]
# shellcheck disable=SC2120  # the EXIT trap passes "nowait" through append_exit_trap
function propmanifest_finish {
    local mds="$_propmanifest_mounted" lock_id="" uerr="" uerr_file=""
    [[ -n "$mds" ]] || return 0
    if declare -f zfslock_wait_or_resolve >/dev/null 2>&1 \
            && declare -f zfslock_release >/dev/null 2>&1; then
        local lock_rc=0
        if [[ "${1:-}" == "nowait" ]] \
                && declare -f zfslock_acquire >/dev/null 2>&1; then
            zfslock_acquire "$mds" "w" "property manifest store unmount" || lock_rc=$?
        else
            zfslock_wait_or_resolve "$mds" "w" \
                "property manifest store unmount" || lock_rc=$?
        fi
        if [[ $lock_rc -ne 0 ]]; then
            if declare -f zfslock_conflict_holder >/dev/null 2>&1; then
                log_msg "WARN: Left ${mds} mounted — could not lock it to" \
                    "unmount (locked by $(zfslock_conflict_holder))"
            else
                log_msg "WARN: Left ${mds} mounted — could not lock it to unmount"
            fi
            return 0
        fi
        lock_id="$zfslock_id"
    fi
    # stderr goes to a file, not a command substitution: the unmount must
    # run in this shell — a stateful test double of zfs could not record
    # its effects from inside one — and the error text is still captured.
    # Without a file (/dev/null stands in) the unmount runs all the same.
    uerr_file=$(mktemp "${TMPDIR:-/tmp}/propmanifest_unmount_err.XXXXXX") || uerr_file=/dev/null
    if ! zfs unmount "$mds" 2>"$uerr_file"; then
        uerr=$(<"$uerr_file")
        uerr="${uerr%%$'\n'*}"
        if [[ "$uerr" != *"not currently mounted"* ]]; then
            log_msg "WARN: Left ${mds} mounted — unmount failed${uerr:+ ($uerr)}"
        fi
    else
        log_verb "Unmounted ${mds} (temporary mount from this run)"
    fi
    [[ "$uerr_file" == /dev/null ]] || rm -f -- "$uerr_file"
    _propmanifest_mounted=""
    [[ -n "$lock_id" ]] && zfslock_release "$lock_id"
    return 0
}

# Put away the store an earlier use of this library mounted when it is
# not <mds>: one store stays mounted per process (a backup of two source
# pools or a restore spanning them touches one store per pool). Runs
# before <mds> is locked, so the earlier store is unmounted under its own
# lock and never while this process holds another store's. Internal
# helper.
# Usage: propmanifest_release_other_store <manifest-ds>
function propmanifest_release_other_store {
    if [[ -n "$_propmanifest_mounted" && "$_propmanifest_mounted" != "$1" ]]; then
        propmanifest_finish
    fi
}

# ---------------------------------------------------------------------------
# Replay (restore fidelity)
# ---------------------------------------------------------------------------

# Derive the manifest store and dataset lookup key for a backup copy at
# <fs>. The mirrored-chain shape every fleet chain uses puts the original
# source pool in the second component: <backup root>/<source pool>/...,
# so the store is the first two components plus zfsutilities-manifests
# and the key is the name minus its first component — exactly what
# propmanifest_dataset/escape wrote at capture time. This is the depth-1
# candidate; propmanifest_store_candidates adds the deeper offsite-hop
# shape. Pure string work.
# Usage: propmanifest_store_of <backup-copy-fs>
# Output: <manifest-ds> <lookup-key> (space-separated; dataset names
#         never contain spaces)
# Returns: 1 when the name has fewer than two components.
function propmanifest_store_of {
    local fs="$1" first rest
    first="${fs%%/*}"
    rest="${fs#*/}"
    if [[ "$rest" = "$fs" ]]; then
        return 1
    fi
    printf '%s/%s/zfsutilities-manifests %s\n' \
        "$first" "${rest%%/*}" "$rest"
}

# Derive the manifest-store lookup candidates for a backup copy at <fs>:
# one "<store> <key>" line per possible backup-root depth, DEEPEST FIRST.
# Depth 1 is every direct backup root (what propmanifest_store_of
# returns). Depth 2 is the offsite hop: an onward leg copies a whole
# backup root under another pool (<offsite>/<root>/<pool>/...), so the
# store sits one component deeper and the key loses a second leading
# component — exactly where the traveling store lands, since capture
# keyed those manifests by their original names. Pure string work — no
# zfs calls, safe in dry-run.
# Usage: propmanifest_store_candidates <fs>
# Output: <manifest-ds> <lookup-key> lines, deepest candidate first.
# Returns: 1 when the name has fewer than two components.
function propmanifest_store_candidates {
    local fs="$1" first rest deeper
    first="${fs%%/*}"
    rest="${fs#*/}"
    if [[ "$rest" = "$fs" ]]; then
        return 1
    fi
    deeper="${rest#*/}"
    if [[ "$deeper" != "$rest" ]]; then
        printf '%s/%s/%s/zfsutilities-manifests %s\n' \
            "$first" "${rest%%/*}" "${deeper%%/*}" "$deeper"
    fi
    printf '%s/%s/zfsutilities-manifests %s\n' \
        "$first" "${rest%%/*}" "$rest"
}

# Newest manifest file for one dataset: the file whose name starts with
# <prefix> that has the newest mtime (mtimes ride the send/receive
# chain); equal mtimes fall to byte order — the greater generation name
# wins a tie. Pure file work, no zfs calls.
# Usage: propmanifest_newest_file <prefix-including-trailing-@>
# Output: the newest matching file name (empty when none).
function propmanifest_newest_file {
    local LC_ALL=C
    local prefix="$1" best="" f t bt=-1
    for f in "$prefix"*; do
        [[ -f "$f" ]] || continue
        t=$(stat -c %Y -- "$f" 2>/dev/null) || t=-1
        if (( t >= bt )); then
            best="$f" bt="$t"
        fi
    done
    printf '%s\n' "$best"
}

# Parse and verify one manifest file. Pure: no logging, no state, no zfs
# calls — safe inside a command substitution. The expected dataset may be
# empty to skip the dataset check (callers that were handed the file
# directly trust its dataset field).
# Usage: body=$(propmanifest_parse <file> <expected-dataset-or-empty>)
# Output: the verified property=value body (rc 0 only).
# Returns: 0 ok; 1 unreadable; 2 unknown format version; 3 dataset
#          mismatch; 4 sha256 mismatch.
function propmanifest_parse {
    local file="$1" expect="$2"
    local line seen_blank=0 version_ok=0 ds_field="" sum_field="" body=""
    [[ -r "$file" ]] || return 1
    while IFS= read -r line || [[ -n "$line" ]]; do
        if [[ $seen_blank -eq 0 ]]; then
            case "$line" in
                '# zfsutilities property manifest v1') version_ok=1 ;;
                '# dataset: '*) ds_field="${line#\# dataset: }" ;;
                '# snapshot: '*) : ;;
                '# sha256: '*) sum_field="${line#\# sha256: }" ;;
                '') seen_blank=1 ;;
            esac
        else
            # Capture writes the body without a trailing newline (its
            # sort ran through a command substitution), so the verified
            # reconstruction joins lines with separators only.
            if [[ -n "$line" ]]; then
                [[ -n "$body" ]] && body+=$'\n'
                body+="$line"
            fi
        fi
    done < "$file"
    [[ $version_ok -eq 1 ]] || return 2
    [[ -z "$expect" || "$ds_field" = "$expect" ]] || return 3
    local sum
    sum=$(printf '%s' "$body" | sha256sum | awk '{print $1}')
    [[ "$sum" = "$sum_field" ]] || return 4
    printf '%s' "$body"
}

# Apply a verified manifest body to <dest> with `zfs set`, one property at
# time: a property this host cannot set (or that the exclusion set kept
# out of manifests by design) is skipped with a WARN, never fatal.
# keylocation is special: after setting it, a file:// location triggers a
# best-effort non-interactive `zfs load-key` (a missing/unreadable key
# file WARNs — the dataset simply stays locked); any other location is
# set but never loaded (loading it would need an interactive prompt).
# A caller that received <dest> as encrypted sets
# propmanifest_skip_keylocation='Y' (the GUI restore payload does): the
# captured keylocation points at the SOURCE's key, but <dest> is encrypted
# with the restore key — setting it would repoint load-key at the wrong
# key file, so it is skipped with a WARN instead.
# Usage: propmanifest_apply_body <body> <dest>
function propmanifest_apply_body {
    local body="$1" dest="$2"
    local applied=0 skipped=0 line prop val
    while IFS= read -r line; do
        [[ -n "$line" ]] || continue
        prop="${line%%=*}"
        val="${line#*=}"
        if propmanifest_excluded "$prop"; then
            log_msg "WARN: Property $prop is excluded from replay —" \
                "skipped on $dest."
            skipped=$((skipped + 1))
            continue
        fi
        if [[ "$prop" = "keylocation" ]] \
            && [[ ${propmanifest_skip_keylocation:-N} = 'Y' ]]; then
            log_msg "WARN: keylocation on $dest skipped — the dataset was" \
                "received as encrypted and keeps its restore key's location" \
                "(manifest records $val)."
            skipped=$((skipped + 1))
            continue
        fi
        if ! zfs set "$prop=$val" "$dest" 2>/dev/null; then
            log_msg "WARN: Could not set $prop on $dest — skipped" \
                "(not settable on this host)."
            skipped=$((skipped + 1))
            continue
        fi
        applied=$((applied + 1))
        if [[ "$prop" = "keylocation" ]]; then
            if [[ "$val" = file://* ]]; then
                if zfs load-key "$dest" 2>/dev/null; then
                    log_verb "Loaded the key for $dest from its keylocation."
                else
                    log_msg "WARN: Could not load the key for $dest" \
                        "(keylocation file missing or unreadable) — the" \
                        "dataset stays locked until its key is loaded."
                fi
            else
                log_msg "WARN: keylocation on $dest set to $val; key not" \
                    "loaded (only file:// locations load non-interactively)."
            fi
        fi
    done <<< "$body"
    log_verb "Replayed $applied properties onto $dest from its" \
        "property manifest ($skipped skipped)."
    return 0
}

# Replay one manifest file handed over directly (the .props sibling of a
# .zfssendstream file) onto <dest>: verify (no dataset expectation — the
# caller chose the file), then apply. Runs under a write lock on the
# destination. WARN-only, never fatal.
# Usage: propmanifest_apply_file <file> <dest>
function propmanifest_apply_file {
    local file="$1" dest="$2"
    local lock_rc=0 lock_id body rc=0

    if [[ ${dryrun:-N} != 'N' ]]; then
        log_msg "INFO: Dry-run: Would replay property manifest $file onto $dest"
        return 0
    fi
    if ! declare -f zfslock_wait_or_resolve >/dev/null 2>&1 \
            || ! declare -f zfslock_release >/dev/null 2>&1; then
        log_msg "WARN: Property manifest $file not replayed (lock manager not loaded)."
        return 0
    fi
    zfslock_wait_or_resolve "$dest" "w" \
        "property manifest replay: $file -> $dest" || lock_rc=$?
    if [[ $lock_rc -ne 0 ]]; then
        log_msg "WARN: Property manifest $file not replayed (lock conflict on $dest)."
        return 0
    fi
    lock_id="$zfslock_id"

    body=$(propmanifest_parse "$file" "") || rc=$?
    if [[ $rc -ne 0 ]]; then
        propmanifest_parse_warn "$rc" "$file" "" "$dest"
        zfslock_release "$lock_id"
        return 0
    fi
    propmanifest_apply_body "$body" "$dest"
    zfslock_release "$lock_id"
    return 0
}

# Map a propmanifest_parse rc to its WARN line. Internal helper.
# Usage: propmanifest_parse_warn <rc> <file> <expected-ds> <dest>
function propmanifest_parse_warn {
    case "$1" in
        1) log_msg "WARN: Property manifest $2 could not be read —" \
            "replay skipped for $4." ;;
        2) log_msg "WARN: Property manifest $2 has an unknown format" \
            "version — replay skipped for $4." ;;
        3) log_msg "WARN: Property manifest $2 records a different" \
            "dataset than $3 — replay skipped for $4." ;;
        4) log_msg "WARN: Property manifest $2 failed its sha256 check —" \
            "replay skipped for $4." ;;
    esac
    return 0
}

# Replay one dataset's properties from one store <mds> under <key>. The
# caller holds the destination's write lock; this helper takes the
# store's write lock for exactly as long as it reads through the store's
# mount — the lock every unmount of the store waits for
# (propmanifest_finish) — and lets it go before the properties are
# applied. Internal helper.
# Usage: propmanifest_replay_from_store <backup-copy-fs> <dest-fs> <manifest-ds> <key>
# Returns: 0 when the lookup was decided in this store (replayed, or
#          WARNed and skipped); otherwise the lock manager's own code for the
#          store's lock — 1 when the wait was aborted on a conflict, 2 when
#          the operator chose to skip it.
function propmanifest_replay_from_store {
    local fs="$1" dest="$2" mds="$3" key="$4"
    local store_lock_rc=0 store_lock_id mnt snaps snap exact file body rc=0

    zfslock_wait_or_resolve "$mds" "w" \
        "property manifest replay: $fs -> $dest" || store_lock_rc=$?
    if [[ $store_lock_rc -ne 0 ]]; then
        return "$store_lock_rc"
    fi
    store_lock_id="$zfslock_id"

    propmanifest_mount "$mds"
    mnt="$_propmanifest_mnt"
    if [[ -z "$mnt" ]]; then
        zfslock_release "$store_lock_id"
        return 0
    fi

    # Exact generation = the newest snapshot on the backup copy by
    # creation time. A name sort would be prefix-blind across snapshot
    # families: offsite-... outranks dailybackup-... regardless of date.
    snaps=$(zfs list -t snapshot -H -o name -S creation "$fs" 2>/dev/null) || snaps=""
    snap="${snaps%%$'\n'*}"
    snap="${snap#*@}"
    if [[ -z "$snap" ]]; then
        log_msg "WARN: No snapshots on $fs — property replay skipped for $dest."
        zfslock_release "$store_lock_id"
        return 0
    fi

    exact="$mnt/$(propmanifest_escape "$key")@$snap"
    file="$exact"
    if [[ ! -f "$exact" ]]; then
        file=$(propmanifest_newest_file "$mnt/$(propmanifest_escape "$key")@")
        if [[ -z "$file" ]]; then
            log_msg "WARN: No property manifest for $key in $mds — $dest" \
                "keeps its inherited defaults."
            zfslock_release "$store_lock_id"
            return 0
        fi
        log_msg "WARN: Exact-generation manifest @$snap not found for" \
            "$key — using the newest available (${file##*/})."
    fi

    body=$(propmanifest_parse "$file" "$key") || rc=$?
    if [[ $rc -ne 0 ]]; then
        propmanifest_parse_warn "$rc" "$file" "$key" "$dest"
        zfslock_release "$store_lock_id"
        return 0
    fi

    # The store is no longer read; the properties go onto the destination.
    zfslock_release "$store_lock_id"
    propmanifest_apply_body "$body" "$dest"
    return 0
}

# Replay one dataset's captured local properties onto <dest> after it was
# restored from the backup copy <fs>. Lookup: the exact generation first
# (the backup copy's newest snapshot — the generation just restored),
# then the newest available manifest for that dataset with a WARN, then
# nothing but a WARN (pre-feature generations keep inherited defaults).
# The manifest store is probed at two backup-root depths, deepest first
# (propmanifest_store_candidates). Entire contract is fail-open: every
# failure WARNs and returns 0 — the restore result is never affected.
# Usage: propmanifest_replay <backup-copy-fs> <dest-fs>
function propmanifest_replay {
    local fs="$1" dest="$2"
    local candidates store mds key lock_rc=0 lock_id store_rc=0

    if [[ ${dryrun:-N} != 'N' ]]; then
        store=$(propmanifest_store_of "$fs" 2>/dev/null || true)
        log_msg "INFO: Dry-run: Would replay property manifest for $dest" \
            "from ${store%% *}"
        return 0
    fi

    candidates=$(propmanifest_store_candidates "$fs") || candidates=""
    if [[ -z "$candidates" ]]; then
        log_msg "WARN: Cannot derive a property-manifest store from $fs —" \
            "replay skipped for $dest."
        return 0
    fi

    # Write lock on the destination — the replay's `zfs set` batch is a
    # mutation like any other. Any lock failure WARNs and skips replay
    # for this dataset only.
    if ! declare -f zfslock_wait_or_resolve >/dev/null 2>&1 \
            || ! declare -f zfslock_release >/dev/null 2>&1; then
        log_msg "WARN: Property replay for $dest skipped (lock manager not loaded)."
        return 0
    fi
    zfslock_wait_or_resolve "$dest" "w" \
        "property manifest replay: $fs -> $dest" || lock_rc=$?
    if [[ $lock_rc -ne 0 ]]; then
        log_msg "WARN: Property replay for $dest skipped (lock conflict on $dest)."
        return 0
    fi
    lock_id="$zfslock_id"

    # First existing store wins, deepest candidate first: the store that
    # traveled with the copy is nested at its own depth, and a stale
    # shallow store can never shadow it. A store that exists owns the
    # lookup — a manifest miss inside it does not fall through to a
    # shallower candidate.
    while IFS= read -r store; do
        mds="${store%% *}"
        key="${store#* }"
        if [[ -z "$mds" || -z "$key" ]] \
                || ! zfs list -H -o name "$mds" >/dev/null 2>&1; then
            continue
        fi

        # One store stays mounted per process: a restore spanning several
        # source pools touches one store per pool.
        propmanifest_release_other_store "$mds"
        store_rc=0
        propmanifest_replay_from_store "$fs" "$dest" "$mds" "$key" || store_rc=$?
        if [[ $store_rc -eq 0 ]]; then
            zfslock_release "$lock_id"
            return 0
        fi
        if [[ $store_rc -eq 2 ]]; then
            # The lock manager logged the holder and the choice it put.
            log_msg "WARN: Property replay for $dest skipped (operator" \
                "skipped the store lock on $mds)."
        else
            log_msg "WARN: Property replay for $dest skipped (lock conflict on store $mds)."
        fi
        zfslock_release "$lock_id"
        return 0
    done <<< "$candidates"

    store=$(propmanifest_store_of "$fs") || store=""
    log_msg "WARN: No property-manifest store ${store%% *} — $dest keeps its" \
        "inherited defaults (backup predates property manifests)."
    zfslock_release "$lock_id"
    return 0
}
