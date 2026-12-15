"""Rewrite Data hand-off to the Migrate copy-and-swap.

``zfs rewrite`` rewrites the blocks of a mounted filesystem in place. It
cannot run on a volume, on an OpenZFS older than 2.3.4, or on a pool
without the ``physical_rewrite`` feature. In those cases Rewrite Data
(``profile_dialogs.on_rewrite_data``) hands the selection to this module,
which does the same job with the Migrate engine and answers every option
itself:

- profile: Match origin dataset (the copy keeps the dataset's own settings);
- method: Rewrite data (repack at the current block size);
- pre-migrate copy: discarded after the verified swap;
- bandwidth limit: none.

The one question left is where the copy is built — in the dataset's own
pool, or on a holding pool — and it is asked only when more than one of
those has room. The user is told what will happen and can cancel before
anything is touched. The run itself is ``on_dataset_migrate``: the same
locks, in-use refusals, verification, swap gate, and recovery state as
Migrate….

Decision logic is ``dataset_migrate`` (pure); this module gathers the
pool facts, asks, and builds the request.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")

from dataset_migrate import (
    MATCH_ORIGIN_DATASET,
    METHOD_REWRITE,
    OLD_DISCARD,
    ROUTE_HOLDING,
    ROUTE_IN_PLACE,
    DatasetMigrationPlan,
    DatasetMigrationRequest,
    plan_dataset_migrations,
)
from dataset_migrate_dialogs import (
    _wrapped_label,
    load_dataset_facts,
    on_dataset_migrate,
    run_recovery,
    show_recovery_dialog,
)
from disks_page import managed_display_pool_names
from gi.repository import Gtk
from gui_helpers import create_dialog, run_dialog
from logging_config import log_msg
from pool_migrate import migration_snapshot_bare_name, migration_snapshot_name
from pool_migrate_dialogs import _root_pool_name, pending_migrations_for
from zfs_repository import parse_zfs_bytes

# Custom response id, distinct from the Gtk.ResponseType values.
_RESPONSE_CONTINUE = 41


def route_options(
    *,
    pool: str,
    facts: list,
    selected: list[str],
    holding_pools: list[str],
    pool_free: dict[str, int],
    root_pool: str,
) -> tuple[list[tuple[str, str, DatasetMigrationPlan]], list[str]]:
    """Return the routes that can run, and why none can when the list is empty.

    Each entry is ``(route, holding_pool, plan)`` for a route whose plan has
    no problems: in the dataset's own pool first, then each holding pool
    (sorted). The plan carries the preset options — no profile, method
    Rewrite data, pre-migrate copy discarded. When no route can run the
    second item lists the distinct problems of every route, in order.
    """
    # A dataset with children cannot be copied on its own, whichever route:
    # say so once, rather than let every plan repeat it with its own noise.
    parents = [entry for entry in facts if entry.name in selected and entry.has_children]
    if parents:
        return [], [
            f"{entry.name} has child datasets ({', '.join(entry.children)}) — "
            "copy them first, deepest first"
            for entry in parents
        ]
    candidates = [(ROUTE_IN_PLACE, "")] + [(ROUTE_HOLDING, name) for name in sorted(holding_pools)]
    viable: list[tuple[str, str, DatasetMigrationPlan]] = []
    problems: list[str] = []
    for route, holding in candidates:
        plan = plan_dataset_migrations(
            pool=pool,
            candidates=facts,
            selected=selected,
            profile_name=MATCH_ORIGIN_DATASET,
            profile=None,
            method=METHOD_REWRITE,
            route=route,
            old_policy=OLD_DISCARD,
            pool_free=pool_free,
            holding_pool=holding,
            root_pool=root_pool,
        )
        if not plan.problems:
            viable.append((route, holding, plan))
        for problem in plan.problems:
            if problem not in problems:
                problems.append(problem)
    return viable, ([] if viable else problems)


def _route_text(route: str, holding: str, pool: str) -> str:
    """Describe where the copy goes; the pool names keep their case."""
    if route == ROUTE_IN_PLACE:
        return f"In this pool ({pool}), beside the original"
    return f"On holding pool {holding}; the original's space is reused"


def _lower_first(text: str) -> str:
    """Lower-case only the first letter, so names such as pool names keep their case."""
    return text[:1].lower() + text[1:]


def confirm_handoff(app, pool: str, names: list[str], reasons: list[str], options: list):
    """Tell the user what will happen; return the chosen option, or None on cancel.

    *options* is the viable list from ``route_options``. A route picker is
    shown only when it holds more than one entry. The Continue button stays
    off until the source pool's name is typed, as Migrate… requires when it
    replaces datasets.
    """
    dialog = create_dialog(
        "Rewrite Data: copy instead",
        app,
        [("Cancel", Gtk.ResponseType.CANCEL)],
        default_response=Gtk.ResponseType.CANCEL,
        size=(580, -1),
    )
    content = dialog.get_content_area()
    continue_btn = dialog.add_button("Copy with Migrate", _RESPONSE_CONTINUE)
    continue_btn.set_tooltip_text(
        "Copy, verify, and swap each dataset in; type the pool name to enable"
    )
    dialog.set_response_sensitive(_RESPONSE_CONTINUE, False)

    content.pack_start(
        _wrapped_label("zfs rewrite cannot be used here:\n• " + "\n• ".join(reasons)),
        False,
        False,
        0,
    )
    content.pack_start(
        _wrapped_label(
            "Instead, Rewrite Data can do the same job with Migrate: it snapshots each "
            "dataset, builds a copy with the dataset's current settings, verifies it, "
            "swaps it in under the original name, and discards the old data."
        ),
        False,
        False,
        0,
    )
    content.pack_start(
        _wrapped_label(
            "The datasets must stay out of use from the snapshot until the swap. Their "
            "snapshots are discarded with the old data, and the next backup of each is "
            "a full copy. You can still decline the swap after the copy is verified."
        ),
        False,
        False,
        0,
    )
    shown = names if len(names) <= 8 else names[:8] + [f"… and {len(names) - 8} more"]
    content.pack_start(_wrapped_label("Datasets:\n" + "\n".join(shown)), False, False, 0)

    combo = None
    if len(options) > 1:
        caption = Gtk.Label(label="Build the copy:")
        caption.set_halign(Gtk.Align.START)
        content.pack_start(caption, False, False, 0)
        combo = Gtk.ComboBoxText()
        for route, holding, _plan in options:
            combo.append_text(_route_text(route, holding, pool))
        combo.set_active(0)
        combo.set_tooltip_text(
            "Both fit: in this pool the copy sits beside the original; through a "
            "holding pool it is built there and sent back into the freed space"
        )
        content.pack_start(combo, False, False, 0)
    else:
        route, holding, _plan = options[0]
        content.pack_start(
            _wrapped_label(
                f"The copy is built: {_lower_first(_route_text(route, holding, pool))}."
            ),
            False,
            False,
            0,
        )

    content.pack_start(
        _wrapped_label(f"Type the pool name '{pool}' exactly to enable the copy."),
        False,
        False,
        0,
    )
    entry = Gtk.Entry()
    entry.set_hexpand(True)
    entry.set_tooltip_text("Safety confirmation: the source pool's name, typed exactly")
    entry.connect(
        "changed",
        lambda widget: dialog.set_response_sensitive(_RESPONSE_CONTINUE, widget.get_text() == pool),
    )
    content.pack_start(entry, False, False, 0)

    dialog.show_all()
    try:
        response = run_dialog(dialog)
        if response != _RESPONSE_CONTINUE:
            return None
        return options[combo.get_active() if combo is not None else 0]
    finally:
        dialog.destroy()


def on_rewrite_migrate_handoff(app, datasets: list[dict], reasons: list[str]) -> None:
    """Offer the Migrate copy-and-swap for datasets ``zfs rewrite`` cannot act on.

    *datasets* are the ``{"name", "type"}`` dicts of the Rewrite Data
    selection and *reasons* the plain-language causes. Everything is
    refused with a WARN, or confirmed with the user, before any dataset is
    touched; the run itself is ``on_dataset_migrate``.
    """
    names = [ds["name"] for ds in datasets]
    pools = sorted({name.split("/", 1)[0] for name in names})
    if len(pools) > 1:
        log_msg(
            "WARN: Rewrite Data copies datasets of one pool at a time — pools selected: "
            + ", ".join(pools)
        )
        return
    pool = pools[0]
    roots = [name for name in names if "/" not in name]
    if roots:
        log_msg(
            f"WARN: Rewrite Data cannot copy a pool root ({', '.join(roots)}) — select its "
            "datasets instead, children first"
        )
        return

    repository = app.ctx.zfs_repository
    managed = sorted(managed_display_pool_names(app, app._disks_inventory_cache.get()))
    root_pool = _root_pool_name(repository) or ""
    if pool == root_pool:
        log_msg(
            f"WARN: Pool {pool} hosts the root filesystem — its datasets cannot be copied "
            "with Migrate"
        )
        return
    if pool not in managed:
        log_msg(f"WARN: Pool {pool} is not a managed pool — its datasets cannot be copied")
        return
    holding_pools = [name for name in managed if name not in (pool, root_pool)]

    pool_free: dict[str, int] = {}
    for row in repository.list_pools_full():
        name = row.get("name")
        free_text = row.get("free")
        if not name or not isinstance(free_text, str):
            continue
        free_bytes = parse_zfs_bytes(free_text)
        if free_bytes is not None:
            pool_free[name] = free_bytes

    # A migration of one of these datasets that did not finish gets its way
    # out first, as in Migrate…; unfinished ones of other datasets just stay
    # out of the plan.
    findings = pending_migrations_for(repository, pool, managed, holding_pools)
    ours = [finding for finding in findings if finding.dataset in names]
    if ours:
        choice = show_recovery_dialog(app, ours[0], len(ours) - 1)
        if choice is not None:
            run_recovery(app, ours[0], choice[0], choice[1])
            return
    held_back = {finding.dataset for finding in findings}
    selected = [name for name in names if name not in held_back]
    if not selected:
        blocked = ", ".join(finding.dataset for finding in ours)
        log_msg(
            f"WARN: Rewrite Data cannot copy the selection: resolve the interrupted "
            f"migration of {blocked} first"
        )
        return

    facts, _all_names = load_dataset_facts(repository, pool)
    facts = [entry for entry in facts if entry.name not in held_back]
    options, problems = route_options(
        pool=pool,
        facts=facts,
        selected=selected,
        holding_pools=holding_pools,
        pool_free=pool_free,
        root_pool=root_pool,
    )
    if not options:
        log_msg("WARN: Rewrite Data cannot copy the selection with Migrate: " + "; ".join(problems))
        return

    chosen = confirm_handoff(app, pool, selected, reasons, options)
    if chosen is None:
        log_msg("INFO: Rewrite Data cancelled; nothing was changed")
        return
    route, holding, plan = chosen
    request = DatasetMigrationRequest(
        pool=pool,
        entries=plan.entries,
        route=route,
        holding_pool=holding,
        old_policy=OLD_DISCARD,
        profile_name=MATCH_ORIGIN_DATASET,
        profile=None,
        snap_bare=migration_snapshot_bare_name(migration_snapshot_name()),
    )
    log_msg(
        f"INFO: Rewrite Data: zfs rewrite is not available ({'; '.join(reasons)}) — copying "
        f"{len(plan.entries)} dataset(s) of {pool} with Migrate"
    )
    on_dataset_migrate(app, request)
