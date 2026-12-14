"""gui_catalog — the survey's declarative GUI interaction catalog.

Pure data, stdlib-only, no product imports: sample.py reads it to
enumerate the GUI universe, and gui_probe.py interprets it against the
real built window.  Two layers:

L2_INTERACTIONS — single-widget interactions in the central content
areas (the "more going on" beyond action buttons): row selection,
multi-select, expand/collapse, per-row active toggles, cell edits,
entries, comboboxes, spinbuttons, the Dry Run toggle, page navigation.
Each entry names a ROLE the probe resolves by walking the page's widget
tree (first/second Gtk.TreeView, its toggle renderers, entries, ...), so
the catalog tracks the product's shape without hard widget paths.

L3_COMPOSITES — curated multi-widget sequences that bind central-area
state to the action buttons and assert the LINKAGE (sensitivity wiring,
dirty-state flow, selection scoping, persistence).  `impl` names the
probe function that executes the sequence; `checks` describes what must
hold at each step (the probe asserts programmatically).

The probe additionally reports drift: catalog entries that no longer
resolve, and interactable widgets it finds that the catalog missed.
"""

# role: how the probe drives the widget
#   select-first    select the first row of the page's first TreeView
#   select-second   select the first row of the second TreeView
#   select-multi    extend the selection to the first two rows
#   toggle-active   flip the first per-row "active" toggle renderer
#   toggle-check    flip the page's first CheckButton (grid-style pages)
#   edit-cell       commit an edit into the first editable text cell
#   cycle-combo     change the first ComboBoxText
#   set-entry       replace the text of the first Entry
#   adjust-spin     nudge the first SpinButton by one step
#   edit-spin-cell  commit an edit into the first editable spin cell
#   toggle-dry-run  flip the page's Dry Run toggle button
#   navigate        switch the stack to this page (sidebar click path)
#   expand-first    expand the first row of the page's tree
#   collapse-all    collapse the page's tree

L2_INTERACTIONS = {
    "backup": [
        {"suffix": "select-step", "label": "select a backup step row", "role": "select-first"},
        {
            "suffix": "toggle-step-active",
            "label": "toggle a step row active",
            "role": "toggle-active",
        },
        {"suffix": "edit-step-cell", "label": "edit a step cell", "role": "edit-cell"},
        {"suffix": "dry-run", "label": "toggle Dry Run", "role": "toggle-dry-run"},
        {"suffix": "navigate", "label": "open the Backup page", "role": "navigate"},
    ],
    "offsite": [
        {"suffix": "select-step", "label": "select an offsite step row", "role": "select-first"},
        {
            "suffix": "toggle-step-active",
            "label": "toggle a step row active",
            "role": "toggle-active",
        },
        {"suffix": "edit-step-cell", "label": "edit a step cell", "role": "edit-cell"},
        {"suffix": "dry-run", "label": "toggle Dry Run", "role": "toggle-dry-run"},
        {"suffix": "navigate", "label": "open the Offsite page", "role": "navigate"},
    ],
    "restore": [
        # The restore page's central area is an Entry/CheckButton grid
        # (no step treeview, unlike Backup/Offsite) — the widget census
        # from the first live survey run proved it.
        {"suffix": "select-step", "label": "edit a restore step field", "role": "set-entry"},
        {
            "suffix": "toggle-step-active",
            "label": "toggle a restore option",
            "role": "toggle-check",
        },
        {"suffix": "dry-run", "label": "toggle Dry Run", "role": "toggle-dry-run"},
        {"suffix": "navigate", "label": "open the Restore page", "role": "navigate"},
    ],
    "schedule": [
        {"suffix": "select-entry", "label": "select a schedule entry", "role": "select-first"},
        {
            "suffix": "select-multi",
            "label": "multi-select schedule entries",
            "role": "select-multi",
        },
        {"suffix": "set-entry", "label": "edit a schedule field", "role": "set-entry"},
        # No adjust-spin here: the schedule rows carry a toggle and text
        # renderers only — the page has no spin widget of any kind, so the
        # entry could only ever block (same class as the old pools combo).
        {"suffix": "navigate", "label": "open the Schedule page", "role": "navigate"},
    ],
    "disks": [
        {"suffix": "select-disk", "label": "select a disk row", "role": "select-first"},
        {"suffix": "select-multi", "label": "multi-select disk rows", "role": "select-multi"},
        {"suffix": "navigate", "label": "open the Disks page", "role": "navigate"},
    ],
    "pools": [
        {"suffix": "select-pool", "label": "select a pool row", "role": "select-first"},
        {"suffix": "select-scrub", "label": "select a scrub-queue row", "role": "select-second"},
        # No cycle-combo here: the Pools page carries no combobox (the
        # scrub controls moved to the Scrub Manager); the entry surveyed
        # a widget that no longer exists and could only block.
        {"suffix": "navigate", "label": "open the Pools page", "role": "navigate"},
    ],
    "datasets": [
        {"suffix": "select-dataset", "label": "select a dataset row", "role": "select-first"},
        {"suffix": "select-multi", "label": "multi-select dataset rows", "role": "select-multi"},
        {"suffix": "expand-first", "label": "expand a dataset row", "role": "expand-first"},
        {"suffix": "collapse-all", "label": "collapse the dataset tree", "role": "collapse-all"},
        {"suffix": "navigate", "label": "open the Datasets page", "role": "navigate"},
    ],
    "checkagainst": [
        {"suffix": "select-row", "label": "select a comparison row", "role": "select-first"},
        {"suffix": "edit-cell", "label": "edit a comparison cell", "role": "edit-cell"},
        {"suffix": "navigate", "label": "open the Check Against page", "role": "navigate"},
    ],
    "dashboard": [
        {"suffix": "select-task", "label": "select a task row", "role": "select-first"},
        {"suffix": "navigate", "label": "open the Dashboard page", "role": "navigate"},
    ],
    "logs": [
        {"suffix": "select-log", "label": "select a log row", "role": "select-first"},
        {"suffix": "select-multi", "label": "multi-select log rows", "role": "select-multi"},
        {"suffix": "navigate", "label": "open the Logs page", "role": "navigate"},
    ],
    "memory": [
        {"suffix": "select-row", "label": "select a blocksize-scan row", "role": "select-first"},
        {"suffix": "navigate", "label": "open the Memory page", "role": "navigate"},
    ],
    "retention": [
        {
            "suffix": "select-policy",
            "label": "select a retention policy row",
            "role": "select-first",
        },
        # The bucket counts/min-age are editable CellRendererSpin columns,
        # not standalone SpinButtons — the cell role drives the real thing.
        {"suffix": "adjust-spin", "label": "adjust a bucket spin cell", "role": "edit-spin-cell"},
        {"suffix": "navigate", "label": "open the Retention page", "role": "navigate"},
    ],
}

# Primary selectable TreeView attribute on the main window for multi-view
# pages.  Depth-first widget walks hit secondary or hardware-dependent
# tables first on several pages (Disks' Enclosures before Disk Inventory,
# Performance's L2ARC/SLOG/Enclosures before the Alignment Blocksize scan,
# Check Against's read-only backup-derived table before User entries).
# Naming the window attribute keeps the probe on the table the catalog
# entry actually describes, while falling back to views[0] when absent
# (older release trees and minimal unit fakes).
PRIMARY_VIEW_ATTRS = {
    "disks": "disks_view",
    "memory": "_alignment_chain_view",
    "checkagainst": "_ca_view",
    "logs": "logs_view",
    "dashboard": "dashboard_tasks_view",
    "schedule": "schedule_view",
    "retention": "_ret_view",
}

# Per-page ensure specs: when a row-needing role or composite meets a
# target store with too few selectable rows, the probe creates the needed
# rows before running the item, bounded by max_create creations per page
# per run:
#   kind="button", scope="action" — click an action-panel button
#   kind="button", scope="page"   — click an inline Add button inside the
#                                   page widget (Backup / Offsite step tables)
#   kind="state"                  — seed through the product's own state
#                                   helpers (session logs, history, profiles)
#                                   and resync the page's store
# Pages whose rows come from live pools/disks/datasets (Pools, Datasets,
# Disks, Performance Alignment) are populated by real guest state and
# async-refresh waiting rather than row creation.
ENSURE_PRECONDITIONS = {
    "retention": {
        "kind": "button",
        "scope": "action",
        "button": "Add Policy",
        "fallback_button": "Add Bucket",
        "max_create": 3,
    },
    "checkagainst": {
        "kind": "button",
        "scope": "action",
        "button": "Add Row",
        "max_create": 3,
    },
    "backup": {"kind": "button", "scope": "page", "button": "Add", "max_create": 3},
    "offsite": {"kind": "button", "scope": "page", "button": "Add", "max_create": 3},
    "logs": {"kind": "state", "max_create": 4},
    "dashboard": {"kind": "state", "max_create": 4},
    "schedule": {"kind": "state", "max_create": 4},
}

# L3 composites: impl = gui_probe function key; the probe asserts every
# step named in `checks` programmatically and records pass/fail per step.
L3_COMPOSITES = [
    {
        "id": "datasets-selection-scopes-snapshot",
        "page": "datasets",
        "label": "selection drives Snapshot sensitivity and scope",
        "impl": "datasets_selection_scopes_actions",
        "checks": "no selection -> Snapshot insensitive; select a row -> "
        "sensitive; the action targets exactly the selection",
    },
    {
        "id": "backup-edit-makes-dirty-save-persists",
        "page": "backup",
        "label": "step edit flips dirty, Save persists, Revert restores",
        "impl": "backup_edit_dirty_save_revert",
        "checks": "toggle a step row -> dirty predicate True -> Save Config "
        "writes the config -> Revert Config restores the saved state",
    },
    {
        "id": "backup-dry-run-affects-runner",
        "page": "backup",
        "label": "Dry Run toggle changes the runner's posture",
        "impl": "dry_run_toggle_flips_flag",
        "checks": "toggle -> _dry_run_active True and button styling marks it; "
        "run starts in dry-run posture (log records the dry run)",
    },
    {
        "id": "pools-scrub-selection-drives-buttons",
        "page": "pools",
        "label": "scrub-queue selection drives scrub buttons",
        "impl": "pools_scrub_selection_buttons",
        "checks": "no selection -> Start Scrub state reflects it; select a "
        "pool row -> scrub buttons act on exactly that pool",
    },
    {
        "id": "schedule-selection-drives-run-now",
        "page": "schedule",
        "label": "schedule selection scopes Run Now / Delete",
        "impl": "schedule_selection_actions",
        "checks": "Run Now and Delete act only on the selected entry; with no "
        "selection they refuse or disable",
    },
    {
        "id": "logs-selection-drives-delete",
        "page": "logs",
        "label": "log selection drives Delete Selected",
        "impl": "logs_selection_delete",
        "checks": "Delete Selected requires a selection; it names exactly the "
        "selected rows in its confirmation",
    },
    {
        "id": "dashboard-selection-drives-task-actions",
        "page": "dashboard",
        "label": "task selection drives View Log / Cancel / Remove",
        "impl": "dashboard_selection_actions",
        "checks": "task actions require a selection and act on exactly it",
    },
    {
        "id": "checkagainst-add-remove-row",
        "page": "checkagainst",
        "label": "Add Row then Remove Row track row count",
        "impl": "checkagainst_add_remove_row",
        "checks": "Add Row -> row count grows; Remove Row -> shrinks back; "
        "Save persists the row set",
    },
    {
        "id": "retention-add-policy-save",
        "page": "retention",
        "label": "Add Policy -> dirty -> Save persists the policy",
        "impl": "retention_add_policy_save",
        "checks": "Add Policy grows the policy list, Save writes it to the "
        "config, Remove Policy + Save takes it back out",
    },
    {
        "id": "disks-selection-drives-wipe",
        "page": "disks",
        "label": "disk selection drives Wipe Labels sensitivity",
        "impl": "disks_selection_wipe_sensitivity",
        "checks": "Wipe Labels requires an unused-disk selection; pool-member "
        "selections leave it disabled or refused",
    },
    {
        "id": "sidebar-visits-every-page",
        "page": "*",
        "label": "sidebar navigation builds and shows every page",
        "impl": "sidebar_visits_every_page",
        "checks": "each page becomes the visible stack child and its content "
        "stays mapped afterwards",
    },
    {
        "id": "datasets-expand-selected-tree",
        "page": "datasets",
        "label": "Expand Selected / Collapse All track tree state",
        "impl": "datasets_expand_collapse",
        "checks": "Expand Selected expands the selected row's children; "
        "Collapse All leaves no expanded rows",
    },
]
