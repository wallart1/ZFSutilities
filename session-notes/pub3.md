# Session notes: pub3 lane

Session notes, progress notes, and notes to myself for the pub3 lane. Per
the root `AGENTS.md` Hard Rules, notes never go in AGENTS.md, which is
user-owned. Each lane keeps its working notes in its own file under
`session-notes/`, and only the pub3 lane writes this file.

The publication pass reads every lane's working file after the lane
merges. The pass moves undocumented gotchas and open threads into
`SESSION_NOTES.md`, then clears the working files. Cleared notes remain
recoverable from git. Durable knowledge belongs in `docs/` or
PREEXISTING.md, not here.

## Working notes

(Moved from `SESSION_NOTES.md` at the 0.146.0 lane merge; config migration
34→35 for `expect_absent` was renumbered 35→36 at the merge so pub's
34→35 `autoproceed` migration kept 35.)

### 2026-12-13 — Cron log: short-prefix viewer glued blank lines

User cue: a raw cron log and its short-prefix rendering were compared;
the short-prefix rendering showed jammed stamps like `00:17:0100:17:01  INFO:`.

- The cron log's awk stamper writes a blank separator line (backup-settings
  emits them after its header and final summary) as `date time ` + newline.
  In `format_log_text_short` (python/logging_config.py), the shared
  `_TIMESTAMP_RE` ends in `\s+`, which on those timestamp-only lines swallows
  the trailing space AND the newline; the emitted short line then carried no
  newline and the next line glued onto it. All three viewer paths (live
  tail, gzip load, chunk read) and the search refresh route through this one
  function — single fix point.
- Fix: the line's own ending decides the newline (`eol` from `line`, body
  via `rest.removesuffix("\n")`), never from `rest`, whose newline the regex
  may have eaten. A timestamp-only line now renders as its own `HH:MM:SS`
  line, matching the long-format file. The shared regex and
  `parse_msg_level`/`format_log_line_short` are untouched.
- Tests: three cases in TestFormatLogTextShort (blank-before-script-line,
  blank-before-breadcrumb, newline-less tail). Ruff clean. Affected suites
  then the full Python suite green. Docs re-checked — the Short prefix
  passages stay accurate, no edits.
- The investigation's production-log samples were deleted after the fix,
  along with every reference to them.

### 2026-12-13 — Temporary mounts after backups: stale node state + two silent leak paths

User cue: "temporary mounts are not getting unmounted" after backups run.

- Node forensics (stewie, read-only): the 0.145.3 state-dataset close works —
  the 00:17 backup-settings mounted threeamigos/NVME1/fivebays `zfsutilities`
  temporarily and unmounted all three (VERB lines prove it). The one leftover
  is `temp/zfsutilities`: mounted since before Dec 9 (predates the feature),
  so every run uses it as-is and nothing will ever unmount it. The other
  three were unmounted externally on Dec 12 (no zfsutilities log lines —
  manual node work); temp was missed. One manual unmount (user's; agent is
  read-only on nodes) ends the symptom permanently.
- Do not re-investigate: no snapshot automounts existed on either node; the
  rc=11 cron failures (Dec 12 12:00, Dec 13 06:00) were the destination
  fence refusing unmounted `threeamigos/proxmox/{Stewie,Tweety}` — operator
  mounted them back on Dec 13 morning; runs then green.
- Real gap fixed: `propmanifest_finish` (lib/property-manifest-lib.sh) had
  two SILENT leak paths — `zfs unmount ... 2>/dev/null || true` and the
  lock-refusal early return. Both now WARN in the `_state_ds_unmount`
  wording family (`Left ... mounted — unmount failed (...)` /
  `— could not lock it to unmount (locked by ...)`); `not currently
  mounted` stays quiet; success VERBs like the state-dataset close.
- Harness law rediscovered the hard way: capture stderr via a temp file,
  never `uerr=$(zfs unmount ... 2>&1)` — the command substitution runs the
  stateful zfs test double in a subshell and its `mounted=no` side effect
  evaporates (broke the two-store and prune-state tests until reworked).
- Tests: three in test-property-manifest-lib (failing unmount WARNs and
  clears the record; not-currently-mounted quiet; refused lock WARNs naming
  the holder) — two red on the pristine lib, all green after. Mock gained
  `_pmock_unmount_rc`/`_pmock_unmount_err`. Shellcheck clean; docs
  messages/index.md gained VERB + two WARN rows; PREEXISTING.md gained the
  zfs-migrate-dataset silent-unmount entry (Migrate flow, out of thread).

### 2026-12-13 — checkagainst: by-design store absence logs at VERB, not INFO

- User reported the absent-counterpart INFO pair as alarming recurring
  noise (stewie, 0.145.2). Verdict from code + live node state: normal by
  design — the derived store row's counterpart (`<pool>/zfsutilities-manifests`
  on the source side) never exists; the INFO pair was the audit trail of the
  rc-4 auto-delete verdict, once per dataset per run. Nothing was wrong.
- The same two lines are the only audit when a counterpart is GONE for real
  (archived VM, destroyed dataset), so global removal or WARN would both be
  wrong. Fix: derived store rows carry `expect_absent`; their absence (and an
  all-expect-absent rc-4) logs at VERB; genuine absences keep INFO; verdicts
  unchanged.
- Plumbing: flag emitted in `derive_checkagainst_entries`; `merge_checkagainst_entries`
  stamps it onto any merged row whose exact (source_root, dest_root, label)
  triple matches a flagged derived row — stewie's manual duplicate user
  entries (added in the 0.143.0 era) shadow the derived row by precedence,
  so without the stamp they would keep logging INFO. `zfsconfig_get_checkagainst`
  prints it as a 4th field; `zfscheckagainst` parses it and splits genuine
  vs expect absents. Migration 35→36 refreshes stored rows (bash reads
  STORED rows — derivation change always needs a migration). Verified
  end-to-end with the exact embedded-python emission on a stewie-shaped
  config: the user-won row still prints `expect_absent`.
- Dedupe law holds: the flagged store row (emitted with the first sub-pool
  step) survives over the unflagged reverse row of an explicit
  `threeamigos/zfsutilities-manifests -> fivebays` step — pinned by a test.
- Node deployment note: nodes keep printing the pair until the version
  carrying this ships; after deploy it appears only for genuine absences.
  The config load runs migration 35→36 on its own.
- Docs: messages/index.md rows split expected-vs-genuine; retention.md
  absent paragraph; modules.md field table (field 4 expect_absent, comment
  moved to a JSON-only row), store-row example, merge step 4, absent
  section, zfsconfig_get_checkagainst output shape.
- PREEXISTING.md: +1 — the PPID-keyed print-once markers can be seeded by
  an unrelated recycled-PID process and demote a later run's INFO to VERB
  (observed 2026-12-13: threeamigos store silent, NVME1 store logged, same
  run). Cosmetic; verdicts unaffected.

### 2026-12-13 — Disks tab: action bar follows the Disk Inventory selection

- Defect (user report): selecting a non-ZFS disk (/dev/sda on stewie, bare
  SSD, no pool) left the six pool-action buttons enabled — Add Data Vdev,
  Expand Vdev, Replace, Detach, Add Infra Vdev, Migrate — while Enroll in
  Proxmox correctly greyed out (the pool selector clears for a no-pool row).
  Selecting a pool-member partition likewise left Create Pool enabled
  (already a member) and SMART Details enabled (partition rows never carry
  SMART data, the page's own column law).
- Design (user picked from three options): pool-context gating — the six
  pool-action buttons follow the pool selector exactly like Enroll. Enabled
  when a pool is in context (member row selected, pool picked by hand,
  nothing selected → selector defaults to first pool); disabled with family
  tooltips ("Select a pool to grow/maintain/migrate") when the selected disk
  belongs to no pool. Create Pool refuses a member row ("The selected device
  already belongs to a pool"); SMART Details refuses a partition row
  ("SMART data never pertains to a partition — select the physical disk") and
  gained the missing no-selection tooltip. Detach: host → no-pool → mirror
  reason precedence. Handlers untouched — dialogs stay the real fences.
- `_on_pool_selector_changed` now re-runs `update_disks_button_sensitivity`
  (a hand-picked pool re-enables the family). `_selected_disk_is_partition`
  and `_selected_disk_is_pool_member` helpers read the store, same shape as
  `_selected_disk_is_hdd`. Member check is display-scope (managed pools) by
  design: the wizard's eligibility stays the fence.
- Four static tooltips reworded in action_dispatch.py — they promised
  "the selected disks" as material the dialogs never consumed; now they name
  the selected pool (pinned strings updated in test_action_dispatch.py).
- Docs: gtk-gui.md Actions section — new paragraph on the action bar
  following the selection; per-bullet "needs a pool in context"; Create Pool
  and SMART Details bullets; Detach section notes the pool-context gate.
- PREEXISTING.md: +1 — five TestOfferDialog tests in test_proxmox_enroll
  fail when invoked outside the harness as non-root (zlm.acquire writes a
  real lock under /run/lock/zfsutilities, root-owned; verified identical on
  HEAD code; the pytest conftest isolates lock dirs, so `tests/run-tests`
  is green — entry scope corrected after the full run).
