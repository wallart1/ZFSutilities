"""
Dataset action handlers — snapshot, delete, hold, rollback, browse, etc.

Called exclusively through the action dispatch table in action_dispatch.py.
"""

import os
import shlex
import subprocess
from datetime import datetime

import gi

gi.require_version("Gtk", "3.0")
import paths
import zfs_lock_manager as zlm
from backup_config import log_msg
from command_builders import BashStep
from datasets_page import (
    loop_mounted_key,
    refresh_datasets_page,
    update_ds_button_sensitivity,
    update_mounted_states,
)
from feature_config import (
    fallback_offsite_hold_dataset,
    resolve_offsite_hold_counterparts,
)
from gi.repository import GLib, Gtk
from gui_helpers import (
    add_scrolled_text_view,
    create_dialog,
    diagnose_dataset_busy,
    find_tree_iter_by_full_name,
    get_busy_processes,
    get_mounted_snapshots,
    get_snapshot_mountpoint,
    get_tree_selection_items,
    reload_row_children,
    run_dialog,
)
from mount_diagnostics import (
    explain_mount_failure,
    kernel_error_review,
    readonly_mount_options,
    unmountable_signature,
)
from runner_factory import new_dataset_action_runner
from zfs_repository import (
    describe_mounted_children,
    find_mount_order_problems,
    lies_beneath,
    mount_order_property_fixes,
    mounted_beneath,
    mountpoint_unreachable,
    mounts_stacked_on,
    zvol_device_path,
)
from zvol_snapshot_devices import expose_volume_snapshots, release_volume_snapshots

# ---------------------------------------------------------------------------
# Local helpers
# ---------------------------------------------------------------------------


def _repo(app):
    """Return the ZFS repository from the application context."""
    return app.ctx.zfs_repository


def _unique_parent_datasets(snapshot_items: list) -> list:
    """Return the unique parent datasets for a list of snapshot items."""
    seen = set()
    parents = []
    for s in snapshot_items:
        parent = s["dataset"]
        if parent not in seen:
            seen.add(parent)
            parents.append(parent)
    return parents


def _input_dialog(parent, title, widgets, default="", tooltip=None):
    """Show a dialog with extra *widgets* and a single text entry."""
    dialog = create_dialog(
        title,
        parent,
        [
            ("Cancel", Gtk.ResponseType.CANCEL),
            ("OK", Gtk.ResponseType.OK),
        ],
        default_response=Gtk.ResponseType.OK,
    )
    content = dialog.get_content_area()
    for w in widgets:
        content.add(w)
    entry = Gtk.Entry()
    entry.set_width_chars(1)
    entry.set_text(default)
    entry.set_activates_default(True)
    if tooltip:
        entry.set_tooltip_text(tooltip)
    content.add(entry)
    dialog.show_all()
    response = run_dialog(dialog)
    text = entry.get_text().strip()
    dialog.destroy()
    return response, text


def _confirm_yes_no(parent, primary, secondary):
    """Show a YES/NO warning dialog; return True if YES was clicked."""
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.YES_NO,
        text=primary,
    )
    dialog.format_secondary_text(secondary)
    response = run_dialog(dialog)
    dialog.destroy()
    return response == Gtk.ResponseType.YES


# ---------------------------------------------------------------------------
# Action handlers
# ---------------------------------------------------------------------------


def _snapshot_target_datasets(items):
    """Return the pool/dataset rows in *items* that can be snapshotted.

    Filesystems and volumes (including pool roots, which are filesystems)
    qualify; snapshots, holds, and volume partitions are skipped. This
    mirrors the Snapshot button's sensitivity predicate.
    """
    return [
        i
        for i in items
        if i["type"] in ("pool", "dataset")
        and (i.get("zfs_type") or "filesystem") in ("filesystem", "volume")
    ]


def _snapshot_one(app, dataset, snap_name):
    """Create a single snapshot under a dataset lock; return True when it exists."""
    full_snap = f"{dataset}@{snap_name}"
    log_msg(f"INFO: Creating snapshot: {full_snap}")
    try:
        with zlm.lock(dataset, "w", f"snapshot {full_snap}"):
            created = _repo(app).snapshot(full_snap)
    except RuntimeError as exc:
        log_msg(f"WARN: cannot snapshot {dataset}: {exc}")
        return False
    except FileNotFoundError:
        log_msg("WARN: Error: zfs command not found")
        return False
    if not created:
        log_msg("WARN: Error creating snapshot")
        return False
    log_msg(f"INFO: Snapshot created: {full_snap}")
    refresh_datasets_page(app)
    return True


def _snapshot_many(app, datasets, snap_name):
    """Create *snap_name* on every dataset in *datasets* under one lock set.

    Each dataset is snapshotted independently: a failure on one (e.g. the
    name already exists there) is logged and the remaining datasets are
    still attempted. The page refreshes once if anything was created.
    """
    log_msg(f"INFO: Creating snapshot '{snap_name}' on {len(datasets)} datasets")
    created = 0
    try:
        with zlm.locks("w", datasets):
            repo = _repo(app)
            for dataset in datasets:
                full_snap = f"{dataset}@{snap_name}"
                if repo.snapshot(full_snap):
                    created += 1
                    log_msg(f"INFO: Snapshot created: {full_snap}")
                else:
                    log_msg(f"WARN: Error creating snapshot: {full_snap}")
    except RuntimeError as exc:
        log_msg(f"WARN: cannot snapshot {', '.join(datasets)}: {exc}")
    except FileNotFoundError:
        log_msg("WARN: Error: zfs command not found")
    if created < len(datasets):
        log_msg(f"WARN: Created snapshot on {created} of {len(datasets)} datasets")
    if created:
        refresh_datasets_page(app)


def on_datasets_snapshot(app):
    """Create a snapshot on each selected filesystem/volume dataset."""
    items = get_tree_selection_items(app.datasets_view)
    ds_items = _snapshot_target_datasets(items)
    if not ds_items:
        log_msg("WARN: Select one or more datasets to snapshot")
        return
    datasets = [i["name"] for i in ds_items]

    now = datetime.now()
    suggested = now.strftime("manual-%Y-%m-%dT%H:%M")
    widgets = []
    if len(datasets) == 1:
        ds_label = Gtk.Label()
        ds_label.set_markup(f"<b>Dataset:</b> {datasets[0]}")
        ds_label.set_halign(Gtk.Align.START)
        ds_label.set_selectable(True)
        widgets.append(ds_label)
    else:
        count_label = Gtk.Label()
        count_label.set_markup(f"<b>Datasets ({len(datasets)}):</b>")
        count_label.set_halign(Gtk.Align.START)
        widgets.append(count_label)
        list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        add_scrolled_text_view(list_box, "\n".join(datasets), min_height=150)
        widgets.append(list_box)
    response, snap_name = _input_dialog(
        app,
        "Create Snapshots" if len(datasets) > 1 else "Create Snapshot",
        widgets + [Gtk.Label(label="Snapshot name (without @):")],
        suggested,
        tooltip=(
            "Name for the new snapshot, without the leading @ — no spaces or "
            "slashes; taken on every selected dataset"
        ),
    )
    if response != Gtk.ResponseType.OK or not snap_name:
        return
    if " " in snap_name or "/" in snap_name:
        log_msg("WARN: Snapshot name cannot contain spaces or slashes")
        return

    if len(datasets) == 1:
        _snapshot_one(app, datasets[0], snap_name)
    else:
        _snapshot_many(app, datasets, snap_name)


def on_datasets_delete(app):
    """Delete selected datasets, snapshots, or release holds."""
    items = get_tree_selection_items(app.datasets_view)
    if not items:
        log_msg("WARN: Select something to delete")
        return

    datasets = [i for i in items if i["type"] == "dataset"]
    snaps = [i for i in items if i["type"] == "snapshot"]
    holds = [i for i in items if i["type"] == "hold"]

    if datasets:
        _delete_datasets(app, datasets)
    elif snaps:
        _delete_snapshots(app, snaps, selected_holds=holds)
    elif holds:
        _release_holds(app, holds)


def _delete_datasets(app, datasets):
    """Run zfsdelfs on selected datasets with pre-flight checks."""
    repo = _repo(app)
    details = []
    warnings = []
    for ds in datasets:
        ds_name = ds["name"]
        ds_info = {"name": ds_name, "snapshots": [], "holds": []}

        try:
            ds_info["snapshots"] = repo.list_all_snapshot_names(pool=ds_name)
        except subprocess.CalledProcessError:
            pass

        for snap in ds_info["snapshots"]:
            try:
                ds_info["holds"].extend(f"{hold.tag} on {snap}" for hold in repo.list_holds(snap))
            except subprocess.CalledProcessError:
                pass

        try:
            if repo.get_recursive_snapshot_clones(ds_name):
                warnings.append(f"{ds_name} has ZFS clone dependents")
        except subprocess.CalledProcessError:
            pass

        details.append(ds_info)

    lines = []
    total_snaps = total_holds = 0
    for ds_info in details:
        lines.append(f"Dataset: {ds_info['name']}")
        snaps = ds_info["snapshots"]
        if snaps:
            lines.append(f"  Snapshots ({len(snaps)}):")
            for s in snaps[:20]:
                lines.append(f"    @{s.split('@')[1]}")
            if len(snaps) > 20:
                lines.append(f"    ... and {len(snaps) - 20} more")
            total_snaps += len(snaps)
        else:
            lines.append("  (no snapshots)")
        holds = ds_info["holds"]
        if holds:
            lines.append(f"  Holds ({len(holds)}):")
            for h in holds[:10]:
                lines.append(f"    {h}")
            if len(holds) > 10:
                lines.append(f"    ... and {len(holds) - 10} more")
            total_holds += len(holds)
        lines.append("")

    if warnings:
        lines.extend(["WARNINGS:"] + [f"  ⚠ {w}" for w in warnings] + [""])

    for ds_info in details:
        ds_name = ds_info["name"]
        if not zlm.check(ds_name, "x"):
            holders = zlm.conflicting_lock_holders(ds_name, "x")
            detail = f" ({zlm.format_lock_holders(holders)})" if holders else ""
            log_msg(
                f"WARN: cannot destroy {ds_name}: dataset is locked by another operation{detail}"
            )
            return

    body = "\n".join(lines)

    dialog = create_dialog(
        "Destroy Dataset(s)",
        app,
        [
            ("Cancel", Gtk.ResponseType.CANCEL),
            ("Destroy", Gtk.ResponseType.OK),
        ],
    )
    content = dialog.get_content_area()
    header = Gtk.Label()
    header.set_markup(
        f"<b>About to destroy {len(details)} dataset(s), {total_snaps} "
        f"snapshot(s), and release {total_holds} hold(s).</b>"
    )
    header.set_halign(Gtk.Align.START)
    content.add(header)
    add_scrolled_text_view(content, body, min_height=250)

    dialog.show_all()
    response = run_dialog(dialog)
    dialog.destroy()
    if response != Gtk.ResponseType.OK:
        return

    runner = new_dataset_action_runner(app)
    if runner is None:
        return

    parent_dir = app.parent_dir
    steps = []
    for ds_info in details:
        ds_name = ds_info["name"]
        bash_cmd = (
            f'autoproceed="Y"; source ~/bashinit; bashinit; '
            f'mydir="{parent_dir}"; source "$mydir/zfsdelfs"; '
            f'delfs "{ds_name}"'
        )
        steps.append(
            BashStep(
                ["bash", "-c", bash_cmd],
                f"Destroy {ds_name}",
                is_rsync=False,
                fatal=False,
            )
        )

    def _on_delete_complete(cancelled=False, rc=None):
        refresh_datasets_page(app)

    runner.operation_detail = (
        f"Destroy Dataset: {details[0]['name']}"
        if len(details) == 1
        else f"Destroy Datasets: {len(details)} selected"
    )
    runner.set_steps(steps)
    runner.start(on_complete=_on_delete_complete)


def _confirm_offline_counterpart_override(parent, offline_holds):
    """Warn that offsite counterpart pool(s) are offline; Cancel is default.

    Returns True only if the user explicitly chooses to override the refusal.
    """
    pools = sorted({pool for _snap, _tag, pool, _recip in offline_holds})
    detail_lines = [
        "The following snapshot(s) carry offsite-* holds whose counterpart pool is offline:",
        *[f"  {snap} ({tag} -> pool '{pool}' offline)" for snap, tag, pool, _ in offline_holds],
        "",
        (
            "Deleting while the counterpart is offline leaves a stale hold on the offline pool. "
            "Deletion is refused by default."
        ),
        "",
        (
            "Bring the counterpart pool(s) online first, or override to delete anyway and run "
            "Audit Holds (zfsauditholds) once the pool(s) return online."
        ),
    ]
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.NONE,
        text=f"Offsite counterpart pool(s) offline: {', '.join(pools)}",
    )
    dialog.format_secondary_text("\n".join(detail_lines))
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    dialog.add_button("Delete Anyway (Override)", Gtk.ResponseType.YES)
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    try:
        response = run_dialog(dialog)
    finally:
        dialog.destroy()
    return response == Gtk.ResponseType.YES


def _plan_offsite_counterpart_releases(app, repo, snap_names, selected_holds):
    """Classify offsite-* holds being released on snapshots slated for deletion.

    Returns ``(offline_holds, online_counterparts)`` where:
    - *offline_holds* is a list of ``(full_snap, tag, counterpart_pool, recip_tag)``
      for holds whose counterpart pool is currently offline.
    - *online_counterparts* is a dict mapping ``full_snap`` to a list of
      ``(counterpart_snap, recip_tag)`` holds present on online counterparts.
    """
    snap_set = set(snap_names)
    offsite_holds = []
    for h in selected_holds:
        full = f"{h['dataset']}@{h['snapshot']}"
        tag = h["tag"]
        if full not in snap_set or not tag.startswith("offsite-"):
            continue
        target_pool = tag[len("offsite-") :]
        src_pool = h["dataset"].split("/", 1)[0]
        if not target_pool or target_pool == src_pool:
            continue
        offsite_holds.append((full, h["dataset"], h["snapshot"], tag, target_pool, src_pool))

    if not offsite_holds:
        return [], {}

    try:
        online_pools = {row.name for row in repo.list_pools()}
    except (subprocess.CalledProcessError, FileNotFoundError):
        online_pools = set()

    config = getattr(getattr(app, "ctx", None), "config", None) or {}
    offline_holds = []
    online_counterparts = {}
    seen_targets = set()

    for full, src_dataset, snap_only, tag, target_pool, src_pool in offsite_holds:
        recip_tag = f"offsite-{src_pool}"
        if target_pool not in online_pools:
            offline_holds.append((full, tag, target_pool, recip_tag))
            continue

        mapped = resolve_offsite_hold_counterparts(config, full, target_pool)
        if not mapped:
            mapped = [fallback_offsite_hold_dataset(src_dataset, target_pool)]

        for ds in mapped:
            csnap = f"{ds}@{snap_only}"
            key = (full, csnap, recip_tag)
            if key in seen_targets:
                continue
            try:
                cholds = repo.list_holds(csnap)
            except (subprocess.CalledProcessError, FileNotFoundError):
                continue
            if any(ch.tag == recip_tag for ch in cholds):
                seen_targets.add(key)
                online_counterparts.setdefault(full, []).append((csnap, recip_tag))

    return offline_holds, online_counterparts


def _delete_snapshots(app, snaps, selected_holds=None):
    """Delete selected snapshots, releasing any selected holds first.

    If *selected_holds* is provided and a selected snapshot still has holds
    that were not selected, the operation is aborted with a clear warning.
    When an ``offsite-*`` hold is being released, any offline counterpart pool
    refuses deletion unless explicitly overridden, and online counterpart
    reciprocal holds are released once destruction succeeds.
    Hold-only selections should be handled by :func:`_release_holds`.
    """
    repo = _repo(app)
    selected_holds = selected_holds or []

    selected_hold_keys = {(f"{h['dataset']}@{h['snapshot']}", h["tag"]) for h in selected_holds}

    # A volume snapshot that is mounted through a loop device cannot be
    # destroyed: refuse before any hold is released.
    for s in snaps:
        full = f"{s['dataset']}@{s['name']}"
        if s.get("parent_type") == "volume" and _snapshot_loop_attached(repo, full):
            log_msg(
                f"WARN: {full} is attached to a loop device — "
                "unmount it on the Datasets page first."
            )
            return

    blocked = []
    for s in snaps:
        full = f"{s['dataset']}@{s['name']}"
        try:
            existing_holds = repo.list_holds(full)
        except subprocess.CalledProcessError:
            existing_holds = []
        unselected = [h for h in existing_holds if (h.snapshot, h.tag) not in selected_hold_keys]
        if unselected:
            tags = ", ".join(h.tag for h in unselected)
            blocked.append(f"{full}: {tags}")

    if blocked:
        log_msg(
            "WARN: Cannot delete: the following snapshots have holds that were not selected:\n  "
            + "\n  ".join(blocked)
        )
        return

    snap_names = [f"{s['dataset']}@{s['name']}" for s in snaps]
    offline_holds, online_counterparts = _plan_offsite_counterpart_releases(
        app, repo, snap_names, selected_holds
    )

    if offline_holds:
        pools_str = ", ".join(sorted({pool for _s, _t, pool, _r in offline_holds}))
        if not _confirm_offline_counterpart_override(app, offline_holds):
            log_msg(
                f"WARN: Snapshot deletion refused — offsite counterpart pool(s) offline: "
                f"{pools_str}. Bring the pool(s) online first or override to delete anyway."
            )
            return
        log_msg(
            f"WARN: Override accepted — deleting snapshot(s) while offsite counterpart pool(s) "
            f"{pools_str} are offline. Run Audit Holds (zfsauditholds) once online."
        )

    all_counterpart_releases = [
        (csnap, recip_tag) for pairs in online_counterparts.values() for csnap, recip_tag in pairs
    ]

    lines = ["Snapshots to delete:"]
    lines.extend(f"  {name}" for name in snap_names)
    if selected_holds:
        lines.append("")
        lines.append("Holds to release:")
        lines.extend(f"  {h['tag']} on {h['dataset']}@{h['snapshot']}" for h in selected_holds)
    if all_counterpart_releases:
        lines.append("")
        lines.append("Counterpart holds to release:")
        lines.extend(f"  {tag} on {csnap}" for csnap, tag in all_counterpart_releases)
    display = "\n".join(lines)
    if not _confirm_yes_no(
        app,
        f"Delete {len(snap_names)} snapshot(s)"
        + (f" and release {len(selected_holds)} hold(s)?" if selected_holds else "?"),
        f"{display}\n\nThis cannot be undone.",
    ):
        return

    counterpart_parents = [
        {"dataset": csnap.split("@", 1)[0]} for csnap, _tag in all_counterpart_releases
    ]
    parents = _unique_parent_datasets(snaps + selected_holds + counterpart_parents)
    try:
        with zlm.locks("w", parents):
            for h in selected_holds:
                full = f"{h['dataset']}@{h['snapshot']}"
                if repo.release(h["tag"], full):
                    log_msg(f"INFO: Released '{h['tag']}' on {full}")
                else:
                    log_msg(f"WARN: Error releasing '{h['tag']}' on {full}")

            errors = 0
            for full in snap_names:
                if repo.destroy(full):
                    log_msg(f"INFO: Deleted: {full}")
                    for csnap, recip_tag in online_counterparts.get(full, ()):
                        if repo.release(recip_tag, csnap):
                            log_msg(f"INFO: Released counterpart hold '{recip_tag}' on {csnap}")
                        else:
                            log_msg(
                                f"WARN: Error releasing counterpart hold '{recip_tag}' on {csnap}; "
                                "run Audit Holds (zfsauditholds) to reconcile"
                            )
                else:
                    log_msg(f"WARN: Error deleting {full}")
                    diagnose_dataset_busy(full, repo=repo)
                    errors += 1
            if not errors:
                log_msg(f"INFO: Deleted {len(snap_names)} snapshot(s)")
    except RuntimeError as exc:
        log_msg(f"WARN: cannot delete snapshots: {exc}")
    refresh_datasets_page(app)


def _release_holds(app, holds):
    """Release selected holds."""
    repo = _repo(app)
    names = "\n  ".join(f"{h['tag']} on {h['dataset']}@{h['snapshot']}" for h in holds)
    if not _confirm_yes_no(app, f"Release {len(holds)} hold(s)?", f"  {names}"):
        return

    parents = _unique_parent_datasets(holds)
    try:
        with zlm.locks("w", parents):
            for h in holds:
                full = f"{h['dataset']}@{h['snapshot']}"
                if repo.release(h["tag"], full):
                    log_msg(f"INFO: Released '{h['tag']}' on {full}")
                else:
                    log_msg(f"WARN: Error releasing '{h['tag']}' on {full}")
    except RuntimeError as exc:
        log_msg(f"WARN: cannot release holds: {exc}")
    refresh_datasets_page(app)


def on_datasets_hold(app):
    """Place a hold on selected snapshots."""
    repo = _repo(app)
    items = get_tree_selection_items(app.datasets_view)
    snaps = [i for i in items if i["type"] == "snapshot"]
    if not snaps:
        log_msg("WARN: Select one or more snapshots to hold")
        return

    response, tag = _input_dialog(
        app,
        "Add Hold",
        [Gtk.Label(label="Hold tag name:")],
        "keep",
        tooltip="Tag for the hold — prevents the selected snapshot(s) from "
        "being destroyed until the hold is released",
    )
    if response != Gtk.ResponseType.OK or not tag:
        return

    parents = _unique_parent_datasets(snaps)
    try:
        with zlm.locks("w", parents):
            for s in snaps:
                full = f"{s['dataset']}@{s['name']}"
                if repo.hold(tag, full):
                    log_msg(f"INFO: Hold '{tag}' set on {full}")
                else:
                    log_msg(f"WARN: Error setting hold '{tag}' on {full}")
    except RuntimeError as exc:
        log_msg(f"WARN: cannot set holds: {exc}")
    refresh_datasets_page(app)


def on_datasets_rollback(app):
    """Rollback a dataset to the selected snapshot."""
    repo = _repo(app)
    items = get_tree_selection_items(app.datasets_view)
    snaps = [i for i in items if i["type"] == "snapshot"]
    if len(snaps) != 1:
        log_msg("WARN: Select exactly one snapshot to rollback to")
        return

    s = snaps[0]
    full = f"{s['dataset']}@{s['name']}"
    if s.get("parent_type") == "volume" and _snapshot_loop_attached(repo, full):
        log_msg(
            f"WARN: {full} is attached to a loop device — unmount it on the Datasets page first."
        )
        return
    detail = (
        f"This will revert {s['dataset']} to snapshot {s['name']}.\n\n"
        "All data written after this snapshot will be LOST.\n"
        "Newer snapshots will be destroyed."
    )
    if not _confirm_yes_no(app, f"Rollback to {s['name']}?", detail):
        return

    dataset = s["dataset"]
    try:
        with zlm.lock(dataset, "w", f"rollback {full}"):
            if repo.rollback(full):
                log_msg(f"INFO: Rolled back to {full}")
            else:
                log_msg(f"WARN: Error rolling back to {full}")
    except RuntimeError as exc:
        log_msg(f"WARN: cannot rollback {dataset}: {exc}")
    refresh_datasets_page(app)


def on_datasets_show_big_stuff(app):
    """Run zfsshowbigstuff on the selected pool and log the output."""
    items = get_tree_selection_items(app.datasets_view)
    pool_items = [i for i in items if i["type"] == "pool"]
    if len(pool_items) != 1:
        log_msg("WARN: Select exactly one pool to show big stuff")
        return

    pool = pool_items[0]["name"]

    runner = new_dataset_action_runner(app)
    if runner is None:
        return

    parent_dir = app.parent_dir
    pool_quoted = shlex.quote(pool)
    bash_cmd = (
        f'source ~/bashinit; bashinit; mydir="{parent_dir}"; "$mydir/zfsshowbigstuff" {pool_quoted}'
    )
    step = BashStep(
        ["bash", "-c", bash_cmd],
        f"Show big stuff for {pool}",
        is_rsync=False,
        fatal=False,
    )
    runner.operation_detail = f"Show Big Stuff: {pool}"
    runner.set_steps([step])
    runner.start()


def _warn_browse_unreachable(target, path):
    """Refuse a browse whose *path* does not exist despite mounted=yes.

    The kernel still lists the dataset as mounted, but its mountpoint cannot
    be reached — an orphaned or shadowed mount. Launching the file manager
    would open nothing while logging success, so point at the Dashboard's
    repair action.
    """
    log_msg(
        f"WARN: Cannot browse {target}: {path} is not reachable even though "
        "the dataset is mounted (an orphaned or shadowed mount). "
        "Run Repair Mount Order from the Dashboard, then browse."
    )


def on_datasets_browse(app):
    """Open the selected filesystem or snapshot in the default file manager."""
    repo = _repo(app)
    items = get_tree_selection_items(app.datasets_view)
    if len(items) != 1:
        log_msg("WARN: Select exactly one item to browse")
        return

    item = items[0]
    item_type = item["type"]
    if item_type in ("pool", "dataset") and item.get("zfs_type") == "filesystem":
        dataset = item["name"]
        try:
            mountpoint = repo.get_property(dataset, "mountpoint")
            if not mountpoint.startswith("/"):
                log_msg(f"WARN: Cannot open {dataset}: mountpoint is {mountpoint}")
                return
            if repo.get_property(dataset, "mounted") != "yes":
                log_msg(
                    f"WARN: Cannot browse {dataset}: it is not mounted. "
                    "Mount it first, then browse."
                )
                return
            if not os.path.isdir(mountpoint):
                _warn_browse_unreachable(dataset, mountpoint)
                return
            subprocess.Popen(["xdg-open", mountpoint])
            log_msg(f"VERB: Opened {mountpoint}")
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"WARN: Error opening file manager: {e}")
        return

    if item_type == "snapshot":
        full_snap = f"{item['dataset']}@{item['name']}"
        if item.get("parent_type") == "volume":
            # Browse is offered on the snapshot's partition rows, never here.
            log_msg(f"WARN: Cannot browse {full_snap}: browse one of its partitions")
            return
        try:
            if repo.get_property(item["dataset"], "mounted") != "yes":
                log_msg(
                    f"WARN: Cannot browse {full_snap}: parent dataset "
                    f"{item['dataset']} is not mounted. Mount the parent first."
                )
                return
            path = get_snapshot_mountpoint(item["dataset"], item["name"], repo=repo)
            if not os.path.isdir(path):
                _warn_browse_unreachable(full_snap, path)
                return
            subprocess.Popen(["xdg-open", path])
            log_msg(f"VERB: Browsing snapshot {full_snap}")
            update_ds_button_sensitivity(app)
            GLib.timeout_add_seconds(1, lambda a: update_ds_button_sensitivity(a) or False, app)
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"WARN: Error browsing snapshot {full_snap}: {e}")
        return

    if item_type == "volume-partition":
        device = item["device"]
        try:
            mountpoint = repo.device_mountpoint(device)
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"WARN: Error resolving mountpoint for {device}: {e}")
            return
        if not mountpoint:
            log_msg(f"WARN: {device} is not mounted; mount the partition first")
            return
        try:
            subprocess.Popen(["xdg-open", mountpoint])
            log_msg(f"VERB: Opened {mountpoint}")
        except FileNotFoundError as e:
            log_msg(f"WARN: Error opening file manager: {e}")
        return

    log_msg("WARN: Select a filesystem, snapshot, or mounted volume partition to browse")


def _unmounted_mountable_ancestors(dataset, repo):
    """Return *dataset*'s unmounted ancestors, root-first, that can be mounted.

    Ancestors with canmount=off are skipped: they can never be mounted, and
    ZFS auto-creates their mountpoint directory when a descendant mounts, so
    the target's path is not lost.
    """
    parts = dataset.split("/")
    ancestors = []
    for i in range(1, len(parts)):
        candidate = "/".join(parts[:i])
        if repo.get_property(candidate, "mounted") == "yes":
            continue
        if repo.get_property(candidate, "canmount") == "off":
            log_msg(f"INFO: Skipping {candidate} (canmount=off)")
            continue
        ancestors.append(candidate)
    return ancestors


def _lock_conflict_reason(targets, exc):
    """Return a one-line, dialog-friendly reason for a lock conflict.

    Builds the line from the structured holder list when local holders can be
    read (holder dataset, lock type, description — pid/script noise stays in
    the WARN log); falls back to the exception text when they cannot, e.g.
    for locks held on the remote lock authority.
    """
    parts = []
    for target in targets:
        for holder in zlm.conflicting_lock_holders(target, "w"):
            part = f"{target}: blocked by a {holder['type']} lock on {holder['dataset']}"
            if holder["description"]:
                part += f" ({holder['description']})"
            parts.append(part)
    return "; ".join(parts) if parts else str(exc)


def _covered_children_reason(target, repo):
    """Return why mounting *target* is refused, or None when no mounted child is beneath it.

    Mounting a dataset over children that are already mounted covers them
    — the shadowed-mount fault — so Mount refuses and sends the operator to
    Repair Mount Order, which brings the children down first. Only
    reachable children count: an unreachable one is an orphan whose
    recovery is remounting this dataset. A mount state that cannot be
    listed refuses as well, since the mount cannot be shown to cover
    nothing.
    """
    try:
        mountpoint = repo.get_property(target, "mountpoint")
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Error resolving mountpoint for {target}: {e}")
        return f"{target}: could not read its mountpoint ({e})"
    if not mountpoint or not mountpoint.startswith("/"):
        return None  # legacy/none: zfs mount answers for itself
    children = mounted_beneath(mountpoint, reachable_only=True)
    if children is None:
        log_msg(
            f"WARN: Cannot mount {target}: could not list the mounted filesystems "
            f"beneath {mountpoint} to show the mount would cover none"
        )
        return f"{target}: could not verify that nothing is mounted beneath {mountpoint}"
    if not children:
        return None
    described = describe_mounted_children(children)
    log_msg(
        f"WARN: Cannot mount {target}: {described.subject} mounted beneath "
        f"{mountpoint}; mounting it would cover {described.pronoun} — use Repair "
        "Mount Order on the Dashboard"
    )
    return (
        f"{target}: {described.subject} mounted beneath it; mounting it would "
        f"cover {described.pronoun} — use Repair Mount Order on the Dashboard"
    )


def _mount_dataset_targets(targets, repo, dataset=None):
    """Mount *targets* root-first under write locks; return None if all mounted.

    The write locks are held only for the duration of the mount commands and
    are released on any exit path. *dataset* only labels the lock-conflict
    warning; it defaults to the deepest target. Before any lock or mount,
    a target with reachable mounted children beneath it is refused (see
    ``_covered_children_reason``): mounting it would cover them. The same
    check runs again under the lock, because the lock can wait for another
    operation that mounts a child of a target meanwhile. On failure (that
    refusal, a lock conflict, or a failed zfs mount) the WARN is logged and
    a one-line reason string is returned for the caller to surface to the
    user.
    """

    def _refused():
        """Return the first target's reason to refuse, or None."""
        for target in targets:
            reason = _covered_children_reason(target, repo)
            if reason is not None:
                return reason
        return None

    reason = _refused()
    if reason is not None:
        return reason
    try:
        with zlm.locks("w", targets):
            reason = _refused()
            if reason is not None:
                return reason
            for target in targets:
                result = subprocess.run(
                    ["sudo", "zfs", "mount", target],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    check=False,
                )
                if result.returncode != 0:
                    log_msg(f"WARN: Error mounting {target}: {result.stderr.strip()}")
                    return f"{target}: {result.stderr.strip()}"
                log_msg(f"VERB: Mounted {target}")
            return None
    except RuntimeError as exc:
        log_msg(f"WARN: cannot mount {dataset or targets[-1]}: {exc}")
        return _lock_conflict_reason(targets, exc)


def _mount_one_dataset(item, repo, app):
    """Mount a single filesystem/pool dataset; return None if processed.

    Any unmounted ancestor datasets are mounted first so the target's
    mountpoint is not hidden by a later parent mount. Ancestors with
    canmount=off are skipped; they cannot be mounted and ZFS auto-creates
    their mountpoint directory when a descendant mounts. A target with
    canmount=off is skipped the same way — zfs mount can only fail on it.
    Returns None on success — including a target found already mounted, so
    the caller refreshes the stale row — or a one-line reason string when
    the dataset was not mounted.
    """
    dataset = item["name"]

    try:
        if repo.get_property(dataset, "canmount") == "off":
            log_msg(f"INFO: Skipping {dataset} (canmount=off)")
            return f"{dataset}: canmount=off — ZFS never mounts it"
        targets_to_mount = _unmounted_mountable_ancestors(dataset, repo)
        if repo.get_property(dataset, "mounted") != "yes":
            targets_to_mount.append(dataset)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Error checking mount state for {dataset}: {e}")
        return f"{dataset}: could not check mount state ({e})"

    if not targets_to_mount:
        return None

    return _mount_dataset_targets(targets_to_mount, repo, dataset)


def _mount_one_snapshot(item, repo, app):
    """Mount a single snapshot; return None if processed.

    A snapshot of a filesystem is mounted by accessing its .zfs path. A
    snapshot of a volume has no .zfs path: it is attached to a read-only loop
    device instead (_mount_one_volume_snapshot).
    """
    full_snap = f"{item['dataset']}@{item['name']}"
    if item.get("parent_type") == "volume":
        return _mount_one_volume_snapshot(item, repo, app)
    try:
        path = get_snapshot_mountpoint(item["dataset"], item["name"], repo=repo)
        parent_mountpoint = path.rsplit("/.zfs/snapshot/", 1)[0]
        with zlm.lock(item["dataset"], "r", f"mount snapshot {full_snap}"):
            parent_mounted = repo.get_property(item["dataset"], "mounted") == "yes"
            if not parent_mounted:
                log_msg(
                    f"WARN: Cannot mount {full_snap}: parent dataset "
                    f"{item['dataset']} is not mounted. Mount the parent first."
                )
                return f"{full_snap}: parent dataset {item['dataset']} is not mounted"

            if not os.path.isdir(parent_mountpoint):
                log_msg(
                    f"WARN: Cannot mount {full_snap}: parent mountpoint "
                    f"{parent_mountpoint} is missing. A child dataset was "
                    "mounted before its parent; remount the parent dataset "
                    "to restore access."
                )
                return f"{full_snap}: parent mountpoint {parent_mountpoint} is missing"

            # The .zfs/snapshot stub may exist even when the snapshot is not
            # mounted, so always list it to trigger automount and then verify
            # the mount actually appeared.
            try:
                os.listdir(path)
            except FileNotFoundError:
                log_msg(f"WARN: Cannot mount {full_snap}: snapshot path {path} is not accessible.")
                return f"{full_snap}: snapshot path {path} is not accessible"

            if full_snap in get_mounted_snapshots():
                log_msg(f"VERB: Mounted snapshot {full_snap}")
                return None

            log_msg(
                f"WARN: Cannot mount {full_snap}: snapshot did not automount. "
                f"Verify the parent dataset is healthy and try again."
            )
            return f"{full_snap}: snapshot did not automount"
    except RuntimeError as exc:
        log_msg(f"WARN: cannot mount {full_snap}: {exc}")
        return f"{full_snap}: {exc}"
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Error mounting snapshot {full_snap}: {e}")
        return f"{full_snap}: {e}"


def _snapshot_parent_mount_plan(snap_items, repo):
    """Return (mount_list, offered) for snapshots whose parent is unmounted.

    mount_list is the deduplicated, root-first list of datasets to mount:
    each offered snapshot's unmounted ancestors plus its parent. Snapshots
    whose parent is already mounted, or whose parent has canmount=off and
    can therefore never be mounted, are not offered.
    """
    mount_list = []
    offered = []
    for item in snap_items:
        dataset = item["dataset"]
        try:
            if repo.get_property(dataset, "mounted") == "yes":
                continue
            if repo.get_property(dataset, "canmount") == "off":
                continue
            ancestors = _unmounted_mountable_ancestors(dataset, repo)
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"WARN: Error checking mount state for {dataset}: {e}")
            continue
        offered.append(item)
        for candidate in ancestors + [dataset]:
            if candidate not in mount_list:
                mount_list.append(candidate)
    return mount_list, offered


def _offer_snapshot_parent_mounts(snap_items, repo, app):
    """Offer to mount the unmounted parents of selected snapshots.

    Shows a dialog listing the unmounted parent datasets and the snapshots
    they block. Confirming mounts the parents root-first; the per-snapshot
    automount then runs in the normal dispatch loop. Cancelling skips the
    parent mounts, leaving the snapshots to report the parent-not-mounted
    warning.
    """
    mount_list, offered = _snapshot_parent_mount_plan(snap_items, repo)
    if not offered:
        return

    lines = ["Parent datasets to mount:", ""]
    lines.extend(f"  {name}" for name in mount_list)
    lines.extend(["", "Snapshot(s) to mount after:", ""])
    lines.extend(f"  {item['dataset']}@{item['name']}" for item in offered)

    dialog = create_dialog(
        "Mount Snapshot(s)",
        app,
        [
            ("Cancel", Gtk.ResponseType.CANCEL),
            ("Mount All", Gtk.ResponseType.OK),
        ],
    )
    content = dialog.get_content_area()
    header = Gtk.Label()
    header.set_markup(
        f"<b>Mount {len(offered)} snapshot(s): {len(mount_list)} unmounted "
        "parent dataset(s) will be mounted first.</b>"
    )
    header.set_halign(Gtk.Align.START)
    content.add(header)
    add_scrolled_text_view(content, "\n".join(lines), min_height=150)

    dialog.show_all()
    response = run_dialog(dialog)
    dialog.destroy()
    if response != Gtk.ResponseType.OK:
        return

    reason = _mount_dataset_targets(mount_list, repo)
    if reason:
        _warn_busy(app, "Could not mount parent dataset(s)", reason)
        log_msg(
            "WARN: Not all parent datasets mounted; selected snapshots "
            "that remain blocked will report warnings below."
        )


# Kernel lines repeated in a log record and in the dialog after a failure or
# an attach with errors; the full text stays in the kernel log.
_KERNEL_LINES_SHOWN = 3


def _volume_partition_mountpoint(item):
    """Return the mountpoint path for a loop partition of a zvol or of its snapshot.

    A volume's partitions mount under ``<base>/<volume>/<partition>``; a
    volume snapshot's under ``<base>/<volume>/@<snapshot>/<partition>``, so
    everything of one volume sits under one directory.
    """
    parts = item["volume"].split("/")
    if item.get("snapshot"):
        parts.append(f"@{item['snapshot']}")
    parts.append(item["name"])
    return os.path.join(paths.get_zvol_mount_dir(), *parts)


def _mount_one_volume(item, repo, app):
    """Attach a zvol's live device to a read-only loop device; return None if processed.

    The volume row's children are reloaded afterwards so its partitions
    appear in the tree. The live disk of a running VM is never attached: it
    changes while it is read, so one of its snapshots is offered instead
    (_refuse_live_disk). Returns a reason string when the volume was not
    attached.
    """
    dataset = item["name"]
    vmid = _running_vm(dataset)
    if vmid is not None:
        return _refuse_live_disk(app, dataset, vmid)
    try:
        with zlm.lock(dataset, "w", f"loop-mount {dataset}"):
            loop_dev = repo.loop_find(zvol_device_path(dataset))
            if not loop_dev:
                loop_dev = repo.loop_attach(zvol_device_path(dataset))
                if not loop_dev:
                    log_msg(f"WARN: Error attaching {dataset} to a loop device")
                    return f"{dataset}: could not attach a loop device"
                log_msg(f"INFO: Attached {dataset} to read-only loop device {loop_dev}")
            tree_iter = find_tree_iter_by_full_name(app.datasets_store, dataset)
            if tree_iter is not None:
                reload_row_children(app.datasets_store, tree_iter, repo=repo)
            return None
    except RuntimeError as exc:
        log_msg(f"WARN: cannot attach loop device for {dataset}: {exc}")
        return f"{dataset}: {exc}"
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Error attaching loop device for {dataset}: {e}")
        return f"{dataset}: {e}"


# Response of the dialog's "mount a snapshot instead" button. It sits outside
# Gtk.ResponseType's range, so it can never collide with a stock response.
_RESPONSE_MOUNT_SNAPSHOT = 1301


def _running_vm(dataset):
    """Return the ID of the VM running on *dataset*, or None when that cannot be told.

    The check lives with the pool-migrate one that shares its evidence; it is
    imported here because that dialog module builds on the page modules. Any
    failure reads as "no VM running", and is logged: a volume whose VM cannot
    be asked about is attached as before, never refused on a guess.
    """
    try:
        from pool_migrate_dialogs import running_vm_using_volume

        return running_vm_using_volume(dataset)
    except Exception as exc:
        log_msg(f"WARN: Could not check whether a VM runs on {dataset}: {exc}")
        return None


def _refuse_live_disk(app, dataset, vmid):
    """Refuse the live disk of running VM *vmid*; mount one of its snapshots instead.

    A live disk changes while it is read, so its filesystems refuse to mount
    or read inconsistently. The dialog offers the volume's newest snapshot —
    or to take one and mount it when the volume has none — and Cancel.
    Returns None when a snapshot was mounted in its place, otherwise a
    reason string.
    """
    repo = _repo(app)
    log_msg(f"WARN: {dataset} is the live disk of running VM {vmid}")
    try:
        newest = repo.newest_snapshot(dataset)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        newest = None
        log_msg(f"WARN: Could not list the snapshots of {dataset}: {e}")
    dialog = create_dialog(
        f"Live disk of running VM {vmid}",
        app,
        [
            ("Cancel", Gtk.ResponseType.CANCEL),
            (
                "Mount newest snapshot" if newest else "Snapshot and mount",
                _RESPONSE_MOUNT_SNAPSHOT,
            ),
        ],
        default_response=_RESPONSE_MOUNT_SNAPSHOT,
    )
    message = Gtk.Label()
    message.set_line_wrap(True)
    message.set_max_width_chars(60)
    message.set_halign(Gtk.Align.START)
    message.set_text(
        f"{dataset} is the live disk of running VM {vmid}.\n\n"
        "A live disk changes while it is read, so its filesystems may refuse "
        "to mount or read inconsistently.\n\n"
        + (
            f"Mount its newest snapshot ({newest}) instead?"
            if newest
            else "It has no snapshot. Take one now and mount it?"
        )
    )
    dialog.get_content_area().add(message)
    dialog.show_all()
    try:
        response = run_dialog(dialog)
    finally:
        dialog.destroy()
    if response != _RESPONSE_MOUNT_SNAPSHOT:
        return f"{dataset}: live disk of running VM {vmid}; mount one of its snapshots"
    if newest is None:
        newest = datetime.now().strftime("manual-%Y-%m-%dT%H:%M")
        if not _snapshot_one(app, dataset, newest):
            return f"{dataset}: could not take a snapshot to mount"
    reason = _mount_one_volume_snapshot({"dataset": dataset, "name": newest}, repo, app)
    if reason is None:
        log_msg(f"INFO: Expand {dataset}@{newest} to mount its partitions")
    return reason


def _snapshot_loop_attached(repo, full_snap):
    """Return True while a loop device is attached to a volume snapshot's device.

    Also True when that cannot be read: a snapshot that cannot be verified is
    never treated as free to destroy or roll back.
    """
    try:
        return repo.loop_find(zvol_device_path(full_snap)) is not None
    except (subprocess.CalledProcessError, FileNotFoundError):
        return True


def _release_exposure(repo, volume):
    """Put the volume's own snapdev setting back once nothing of it is attached.

    The release keeps the exposure while a snapshot of the volume is still
    attached, so it is safe to call after any mount or unmount of one.
    """
    reason = release_volume_snapshots(repo, volume)
    if reason:
        log_msg(f"WARN: {reason}; the snapshot devices of {volume} stay exposed")


# How long mounting a volume snapshot waits for the snapshot's device node,
# and how often it looks. The Datasets-page actions run on the GUI's main
# thread, so the wait is kept to what the page's other device wait allows
# (the loop attach settles udev for at most 10 s): a node that has not
# appeared by then is reported rather than waited on further.
_SNAP_DEVICE_WAIT_SECONDS = 10.0
_SNAP_DEVICE_POLL_SECONDS = 0.1


def _expose_and_attach(repo, volume, full_snap, device):
    """Expose *volume*'s snapshot devices and attach *device* to a loop device.

    Returns ``(loop device, None)``, or ``(None, reason)`` after logging the
    refusal. The exposure is this function's to undo: when the device does
    not appear or the attach does not succeed, the volume's own snapdev
    setting is put back at once, so a failed mount leaves nothing exposed
    for the next GUI start.
    """
    reason = expose_volume_snapshots(repo, volume)
    if reason:
        log_msg(f"WARN: Cannot mount {full_snap}: {reason}")
        return None, reason
    try:
        if repo.wait_for_device(device, _SNAP_DEVICE_WAIT_SECONDS, _SNAP_DEVICE_POLL_SECONDS):
            loop_dev = repo.loop_attach(device)
            if loop_dev:
                return loop_dev, None
            log_msg(f"WARN: Error attaching {full_snap} to a loop device")
            reason = "could not attach a loop device"
        else:
            log_msg(f"WARN: Cannot mount {full_snap}: its device did not appear")
            reason = "its device did not appear"
    except Exception:
        _release_exposure(repo, volume)
        raise
    _release_exposure(repo, volume)
    return None, reason


def _mount_one_volume_snapshot(item, repo, app):
    """Attach a volume snapshot to a read-only loop device; return None if processed.

    A volume snapshot has no device of its own unless the volume's snapshot
    devices are exposed, so the volume's snapdev is made visible first and its
    own setting restored when the last attached snapshot of the volume detaches
    (zvol_snapshot_devices). The snapshot device is read-only in the kernel,
    and so is the attach: a point-in-time copy of the volume, safe to browse
    while the volume itself is in use. A mount that fails after the devices
    were exposed restores the volume's setting itself. The snapshot row's
    children are reloaded afterwards so its partitions appear in the tree.
    Returns a reason string when the snapshot was not attached.
    """
    volume = item["dataset"]
    full_snap = f"{volume}@{item['name']}"
    device = zvol_device_path(full_snap)
    try:
        with zlm.lock(volume, "w", f"loop-mount {full_snap}"):
            loop_dev = repo.loop_find(device)
            if not loop_dev:
                loop_dev, reason = _expose_and_attach(repo, volume, full_snap, device)
                if reason:
                    return f"{full_snap}: {reason}"
                log_msg(f"INFO: Attached {full_snap} to read-only loop device {loop_dev}")
            tree_iter = find_tree_iter_by_full_name(app.datasets_store, full_snap)
            if tree_iter is not None:
                reload_row_children(app.datasets_store, tree_iter, repo=repo)
            return None
    except RuntimeError as exc:
        log_msg(f"WARN: cannot attach loop device for {full_snap}: {exc}")
        return f"{full_snap}: {exc}"
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Error attaching loop device for {full_snap}: {e}")
        return f"{full_snap}: {e}"


def _mount_one_volume_partition(item, repo, app):
    """Mount a loop partition at its derived mountpoint; return None if mounted.

    The loop device is read-only, so the partition mounts read-only, and its
    journal or log is never replayed (mount_diagnostics.readonly_mount_options).
    When mount refuses, the kernel's own messages are read back and explained,
    so the operator never has to open the kernel log to learn why. Returns a
    reason string when the partition was not mounted.
    """
    device = item["device"]
    fstype = item.get("fstype") or ""
    if not item.get("has_filesystem", False):
        return _refuse_unmountable_partition(device, fstype)
    mountpoint = _volume_partition_mountpoint(item)
    try:
        os.makedirs(mountpoint, exist_ok=True)
    except OSError as e:
        log_msg(f"WARN: Error creating mountpoint {mountpoint}: {e}")
        return f"{device}: could not create mountpoint {mountpoint} ({e})"
    mount_type, options = readonly_mount_options(fstype)
    command = ["sudo", "mount"]
    if mount_type:
        command += ["-t", mount_type]
    command += ["-o", ",".join(options), device, mountpoint]
    started = datetime.now().isoformat(timespec="seconds")
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        return _explain_mount_failure(device, result.stderr, repo, started)
    log_msg(f"INFO: Mounted {device} at {mountpoint} (read-only)")
    return None


def _refuse_unmountable_partition(device, fstype):
    """Log and return the reason a loop partition holds nothing mountable."""
    signature = unmountable_signature(fstype)
    if signature:
        log_msg(f"WARN: Cannot mount {device}: holds {signature}, not a filesystem")
        return f"{device}: holds {signature}, not a filesystem"
    log_msg(f"WARN: Cannot mount {device}: no filesystem detected")
    return f"{device}: no filesystem detected"


def _explain_mount_failure(device, stderr, repo, since):
    """Log and return the reason a read-only mount was refused."""
    log_msg(f"WARN: Error mounting {device}: {stderr.strip()}")
    failure = explain_mount_failure(device, stderr, repo.kernel_messages(since=since))
    for line in failure.kernel_lines[:_KERNEL_LINES_SHOWN]:
        log_msg(f"WARN: kernel: {line}")
    if failure.next_step:
        log_msg(f"WARN: {failure.next_step}")
    reason = f"{device}: {failure.headline}"
    if failure.next_step:
        reason += f"\n  {failure.next_step}"
    for line in failure.kernel_lines[:_KERNEL_LINES_SHOWN]:
        reason += f"\n  kernel: {line}"
    return reason


def _report_kernel_errors(loop_dev, repo):
    """Report the kernel errors logged for *loop_dev* while it was attached.

    The attach is read-only, so nothing reaches the volume — but a volume in
    use changes while it is read, and the kernel logs errors for what it then
    finds. Left in the kernel log, those read like damage; read back here,
    they say what happened and what to mount instead.
    """
    review = kernel_error_review(loop_dev, repo.kernel_messages())
    if not review.errors:
        return
    for line in review.errors[:_KERNEL_LINES_SHOWN]:
        log_msg(f"WARN: kernel: {line}")
    count = len(review.errors)
    summary = (
        f"WARN: {loop_dev}: kernel logged {count} error{'s' if count != 1 else ''} while attached."
    )
    if review.next_step:
        summary += f" {review.next_step}"
    log_msg(summary)
    if review.cleanup:
        log_msg(
            f"INFO: {len(review.cleanup)} 'unable to release extent buffer' lines: "
            "the kernel freed memory those errors left behind; nothing was written."
        )


def _mounted_through_loop(item):
    """True for a row mounted through a loop device: a volume, or a snapshot of one."""
    return loop_mounted_key(item) is not None


def on_datasets_mount(app):
    """Mount all selected filesystems, snapshots, and volume loop devices.

    Items that could not be mounted (a lock conflict with a running backup
    or offsite transfer, canmount=off in a mixed selection, a failed mount
    command) are collected and reported in one warning dialog that names the
    blocking lock holders, so a refused mount is never silent.
    """
    repo = _repo(app)
    items = get_tree_selection_items(app.datasets_view)
    if not items:
        log_msg("WARN: Select an item to mount")
        return

    targets = [i for i in items if i["type"] in ("pool", "dataset", "snapshot", "volume-partition")]
    if not targets:
        log_msg("WARN: Select filesystems, snapshots, or volumes to mount")
        return

    pending_snaps = [
        i
        for i in targets
        if i["type"] == "snapshot" and not i.get("mounted", False) and not _mounted_through_loop(i)
    ]
    if pending_snaps:
        _offer_snapshot_parent_mounts(pending_snaps, repo, app)

    processed = False
    reasons = []
    for item in targets:
        # A row mounted through a loop device carries loop-attach state,
        # which its row may hold stale (a device detached outside this page):
        # the action is its own check there — one already attached is left
        # as it is and its partitions are reloaded — as Unmount's is.
        if item.get("mounted", False) and not _mounted_through_loop(item):
            continue
        if item["type"] in ("pool", "dataset") and item.get("zfs_type") == "filesystem":
            reason = _mount_one_dataset(item, repo, app)
        elif item["type"] in ("pool", "dataset") and item.get("zfs_type") == "volume":
            reason = _mount_one_volume(item, repo, app)
        elif item["type"] == "volume-partition":
            reason = _mount_one_volume_partition(item, repo, app)
        elif item["type"] == "snapshot":
            reason = _mount_one_snapshot(item, repo, app)
        else:
            continue
        if reason is None:
            processed = True
        else:
            reasons.append(reason)

    if reasons:
        count = len(reasons)
        _warn_busy(
            app,
            f"Could not mount {count} selected item{'s' if count != 1 else ''}",
            "\n".join(f"• {reason}" for reason in reasons),
        )

    if processed:
        update_mounted_states(app)
        GLib.timeout_add_seconds(1, lambda a: update_mounted_states(a) or False, app)


def _recover_orphaned_mount(target, repo):
    """Best-effort recovery for an orphaned mount of *target*; True if unmounted.

    An orphaned mount is a dataset the kernel still lists as mounted whose
    mountpoint path is no longer reachable (its parent mount is missing), so
    umount(2) fails with ENOENT — which libzfs renders as the misleading
    "no such pool or dataset". Recovery remounts the unmounted ancestors,
    root-first, and retries the unmount. If the retry still fails, every
    ancestor mounted here is unmounted again (best effort, exact-layer
    umount so their other mounted descendants stay mounted) to restore the
    original state.
    """
    try:
        ancestors = _unmounted_mountable_ancestors(target, repo)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Error checking mount state for {target}: {e}")
        return False

    if not ancestors:
        # Nothing to remount; an identical retry cannot succeed.
        return False

    try:
        with zlm.locks("w", ancestors + [target]):
            for ancestor in ancestors:
                result = subprocess.run(
                    ["sudo", "zfs", "mount", ancestor],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    check=False,
                )
                if result.returncode != 0:
                    log_msg(
                        f"WARN: Error remounting {ancestor} while recovering {target}: "
                        f"{result.stderr.strip()}"
                    )
                    return False
                log_msg(f"INFO: Remounted {ancestor} to recover orphaned mount")

            result = subprocess.run(
                ["sudo", "zfs", "unmount", target],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
            if result.returncode == 0:
                return True

            for ancestor in reversed(ancestors):
                try:
                    mountpoint = repo.get_property(ancestor, "mountpoint")
                except (subprocess.CalledProcessError, FileNotFoundError) as e:
                    log_msg(f"WARN: Error resolving mountpoint for {ancestor}: {e}")
                    continue
                if not mountpoint or not mountpoint.startswith("/"):
                    log_msg(
                        f"WARN: Could not restore unmounted state of {ancestor}: "
                        f"mountpoint {mountpoint!r} is not a usable path"
                    )
                    continue
                restore = subprocess.run(
                    ["sudo", "umount", mountpoint],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    check=False,
                )
                if restore.returncode != 0:
                    log_msg(
                        f"WARN: Could not restore unmounted state of {ancestor}: "
                        f"{restore.stderr.strip()}"
                    )
            log_msg(
                f"WARN: Could not unmount {target} after remounting its parents: "
                f"{result.stderr.strip()}"
            )
            return False
    except RuntimeError as exc:
        log_msg(f"WARN: cannot recover orphaned mount of {target}: {exc}")
        return False


def _is_name_ancestor(candidate, dataset):
    """Return True when *candidate* is a strict dataset-name ancestor."""
    return dataset.startswith(candidate + "/")


def _name_ancestors(dataset):
    """Return every dataset-name ancestor of *dataset*, shallowest first."""
    parts = dataset.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def _all_ancestors_mounted(dataset, repo):
    """Return True when every name ancestor of *dataset* reports mounted.

    The shadow path only helps when the target's path is covered by a
    MOUNTED ancestor; with an unmounted ancestor the mount is orphaned and
    remount-based recovery is the correct (already attempted) fix.
    """
    for ancestor in _name_ancestors(dataset):
        try:
            if repo.get_property(ancestor, "mounted") != "yes":
                return False
        except (subprocess.CalledProcessError, FileNotFoundError):
            return False
    return True


def _mounted_ancestors_of(dataset, repo):
    """Return *dataset*'s currently mounted ancestors, shallowest first."""
    mounted = []
    for ancestor in _name_ancestors(dataset):
        try:
            if repo.get_property(ancestor, "mounted") == "yes":
                mounted.append(ancestor)
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"WARN: Error checking mount state for {ancestor}: {e}")
    return mounted


def _path_mountpoint(dataset, repo):
    """Return *dataset*'s mountpoint when it is an absolute path, else None."""
    try:
        mountpoint = repo.get_property(dataset, "mountpoint")
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    return mountpoint if mountpoint and mountpoint.startswith("/") else None


def _mount_hidden(dataset, repo):
    """Return True when a mounted *dataset*'s mountpoint does not reach it.

    This is the shadowed/orphaned-mount test for a failed ``zfs unmount``.
    The stderr cannot be trusted to say so: with no directory left at the
    path the kernel answers ENOENT ("no such pool or dataset"), but with a
    leftover empty directory of the same name inside the covering
    filesystem it answers EINVAL ("unmount failed").
    """
    mountpoint = _path_mountpoint(dataset, repo)
    return mountpoint is not None and mountpoint_unreachable(mountpoint)


def _cover_holders(mountpoint):
    """Describe what keeps the covering mount at *mountpoint* attached."""
    found = []
    stacked = mounts_stacked_on(mountpoint)
    if stacked is None:
        found.append("the mount table could not be read to look for mounts on top of it")
    elif stacked:
        found.append(
            "mounted on top of it: "
            + ", ".join(f"{m.source} at {m.mountpoint} ({m.fstype})" for m in stacked)
        )
    procs = get_busy_processes(mountpoint)
    if procs:
        found.append("in use by: " + ", ".join(f"{name} (PID {pid})" for pid, name in procs))
    if not found:
        return f"No mount or process holding {mountpoint} was found; retry the action."
    return f"{mountpoint} is held — {'; '.join(found)}. Release it, then retry the action."


def _lift_and_unmount(target, candidates, lifted, app, repo):
    """Unmount *target* by lifting covering ancestors from *candidates*.

    A shadowed mount cannot be unmounted by path while a later mount covers
    it, so each mounted ancestor is lifted (shallowest first — only
    reachable covers can be detached) and the unmount retried after every
    lift. Lifted ancestors are appended to *lifted* so the caller can
    remount them afterwards. Returns True when *target* was unmounted.

    Covers are detached with plain umount(8) on the ancestor's mountpoint,
    never with ``zfs unmount``: by name or path, ``zfs unmount`` recurses
    (OpenZFS 2.4.4 ``zfs_unmountall`` → ``changelist_prefix``) into every
    mounted descendant, cascading unmounts it was never asked for and
    aborting with "no such pool or dataset" as soon as one descendant is
    itself shadowed. umount(8) detaches exactly the covering layer.
    """
    for ancestor in candidates:
        if ancestor in lifted:
            continue
        try:
            mountpoint = repo.get_property(ancestor, "mountpoint")
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"FATAL: Error resolving mountpoint for {ancestor}: {e}")
            return False
        if not mountpoint or not mountpoint.startswith("/"):
            log_msg(
                f"WARN: Skipping {ancestor} as a lift candidate: mountpoint "
                f"{mountpoint!r} is not a usable path"
            )
            continue
        procs = get_busy_processes(mountpoint)
        if procs:
            proc_list = "\n".join(f"  • {name} (PID {pid})" for pid, name in procs)
            _warn_busy(
                app,
                "Cannot lift covering mount",
                (
                    f"{ancestor} covers {target}'s mountpoint and is currently "
                    f"in use by:\n\n{proc_list}\n\n"
                    "Close the listed application(s), then try unmounting again."
                ),
            )
            log_msg(
                f"FATAL: cannot unmount {target}: its mount is covered by "
                f"{ancestor}, which is busy. Close what is using it and retry."
            )
            return False
        result = subprocess.run(
            ["sudo", "umount", mountpoint],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            log_msg(
                f"FATAL: cannot unmount {target}: its mount is covered by "
                f"{ancestor} (mounted at {mountpoint}), which could not be "
                f"detached: {result.stderr.strip()}. {_cover_holders(mountpoint)}"
            )
            return False
        lifted.append(ancestor)
        log_msg(f"VERB: Unmounted {ancestor} to expose a shadowed mount")
        retry = subprocess.run(
            ["sudo", "zfs", "unmount", target],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if retry.returncode == 0:
            return True
    if not any(ancestor in lifted for ancestor in candidates):
        log_msg(
            f"FATAL: cannot unmount {target}: none of its covering ancestors "
            f"({', '.join(candidates)}) has a mountpoint path that can be detached. "
            "Give the cover a path mountpoint or unmount it by hand, then retry."
        )
        return False
    log_msg(
        f"FATAL: {target} looks mounted but its mountpoint stayed unreachable "
        "after lifting every mounted ancestor. Check its mountpoint and its "
        "parents' mount state, then retry."
    )
    return False


def _restore_lifted(lifted, skip):
    """Remount lifted ancestors that were not themselves unmount targets."""
    for ancestor in lifted:
        if ancestor in skip:
            continue
        result = subprocess.run(
            ["sudo", "zfs", "mount", ancestor],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if result.returncode == 0:
            log_msg(f"VERB: Remounted {ancestor} after exposing a shadowed mount")
        else:
            log_msg(
                f"WARN: Could not remount {ancestor} after exposing a shadowed "
                f"mount: {result.stderr.strip()} — it is unmounted; mount it "
                "from the Datasets page"
            )


def _unmount_one_dataset(item, repo, app):
    """Unmount a single filesystem/pool dataset; return True on success.

    Descendant datasets are unmounted first (deepest first), because ZFS
    refuses to unmount a parent while any of its children are still mounted.
    A shadowed mount (unreachable path under a covering ancestor) is exposed
    by lifting the cover and remounting it afterwards. Unmounting is
    idempotent: a target the kernel reports as not currently mounted is a
    success, not an error — the page row may simply be stale.
    """
    dataset = item["name"]
    try:
        mountpoint = repo.get_property(dataset, "mountpoint")
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"FATAL: Error resolving mountpoint for {dataset}: {e}")
        return False

    procs = get_busy_processes(mountpoint)
    if procs:
        proc_list = "\n".join(f"  • {name} (PID {pid})" for pid, name in procs)
        detail = (
            f"{dataset} is currently in use by:\n\n{proc_list}\n\n"
            "Please close the listed application(s), then try unmounting again."
        )
        dialog = Gtk.MessageDialog(
            transient_for=app,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK,
            text="Dataset is busy",
        )
        dialog.format_secondary_text(detail)
        run_dialog(dialog)
        dialog.destroy()
        log_msg(f"FATAL: Dataset {dataset} is busy; unmount aborted")
        return False

    # Build the list of mounted descendants, deepest first, so children are
    # unmounted before their parents. The listing also carries the target's
    # own live mounted state — a page row can be stale long after something
    # else (e.g. a failed pool export, which unmounts datasets before it
    # fails) changed it.
    unmount_targets = [dataset]
    target_mounted = None
    try:
        rows = repo.list_datasets(pool=dataset)
        descendants = [
            row.name
            for row in rows
            if row.name != dataset and row.ds_type != "snapshot" and row.mounted == "yes"
        ]
        descendants.sort(key=lambda name: name.count("/"), reverse=True)
        unmount_targets = descendants + [dataset]
        own = next((row for row in rows if row.name == dataset), None)
        if own is not None:
            target_mounted = own.mounted == "yes"
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"WARN: Could not list descendants of {dataset}: {e}")

    # Ancestors (and the selection itself, for its descendants) may need
    # lifting to expose shadowed mounts; they join the lock set so no other
    # operation touches them mid-unmount.
    lift_candidates = _mounted_ancestors_of(dataset, repo)
    if item.get("mounted", False):
        lift_candidates.append(dataset)
    lock_names = list(dict.fromkeys(unmount_targets + lift_candidates))
    lifted = []
    any_unmounted = False
    try:
        with zlm.locks("w", lock_names):
            try:
                for target in unmount_targets:
                    if target in lifted:
                        # Already unmounted as a side effect of lifting it.
                        any_unmounted = True
                        log_msg(f"VERB: Unmounted {target}")
                        continue
                    if target == dataset and target_mounted is False:
                        # The live listing says the selection is not mounted
                        # — the page row was stale (something else already
                        # unmounted it). The requested state already holds.
                        any_unmounted = True
                        log_msg(f"VERB: {target} was already unmounted")
                        continue
                    result = subprocess.run(
                        ["sudo", "zfs", "unmount", target],
                        capture_output=True,
                        text=True,
                        errors="replace",
                        check=False,
                    )
                    if result.returncode == 0:
                        any_unmounted = True
                        if target == dataset:
                            log_msg(f"VERB: Unmounted {dataset}")
                        else:
                            log_msg(f"VERB: Unmounted {target}")
                        continue

                    stderr = result.stderr.strip()
                    if "not currently mounted" in stderr:
                        # The kernel already has the target in the requested
                        # state — the listing raced or the mount vanished
                        # between listing and unmount. Idempotent success.
                        any_unmounted = True
                        log_msg(f"VERB: {target} was already unmounted")
                        continue
                    if _mount_hidden(target, repo):
                        # Orphaned mount: the kernel still lists the dataset
                        # as mounted, but its mountpoint path is unreachable.
                        if _recover_orphaned_mount(target, repo):
                            any_unmounted = True
                            log_msg(f"VERB: Unmounted {target}")
                            continue
                        # Shadowed mount: a mounted ancestor (or the selected
                        # dataset itself) covers the path. Only viable when
                        # every ancestor is mounted — otherwise the mount is
                        # an orphan remount recovery already failed to fix.
                        candidates = (
                            [c for c in lift_candidates if c != target]
                            if _all_ancestors_mounted(target, repo)
                            else []
                        )
                        if candidates:
                            # _lift_and_unmount logs its own specific FATAL.
                            if _lift_and_unmount(target, candidates, lifted, app, repo):
                                any_unmounted = True
                                log_msg(f"VERB: Unmounted {target}")
                                continue
                        else:
                            log_msg(
                                f"FATAL: cannot unmount {target}: its mountpoint "
                                f"{_path_mountpoint(target, repo)} is unreachable "
                                f"({stderr}) and remounting its unmounted parents "
                                "did not expose it. Use Repair Mount Order on the "
                                "Dashboard to remount the whole set parents-first, "
                                "then retry."
                            )
                    elif "busy" in stderr.lower():
                        log_msg(
                            f"FATAL: Dataset {target} is busy. "
                            "Please close any file manager windows and try again."
                        )
                    else:
                        log_msg(f"FATAL: Error unmounting {target}: {stderr}")
                    # Stop at the first failure; trying to unmount a parent
                    # after a child failed would just produce the same error.
                    break
            finally:
                _restore_lifted(lifted, skip=set(unmount_targets))
    except RuntimeError as exc:
        log_msg(f"FATAL: cannot unmount {dataset}: {exc}")
        return False

    return any_unmounted


def plan_mount_repair(app, scope=None):
    """Compute a mount-order repair plan; return None when nothing is wrong.

    *scope* limits the repair to one dataset subtree (the Datasets-page
    action); None considers every finding (the Dashboard offer). The plan
    dict carries: ``rows`` (the findings), ``unmount`` (every currently
    mounted member of the affected set, deepest mountpoint first),
    ``remount`` (every mountable member — canmount != off — shallowest
    mountpoint first), and ``property_fixes`` (the canmount corrections
    that make the correct order survive reboots). The affected set is each
    finding plus all its dataset-name ancestors — and, for an unmounted
    parent, its mounted children with theirs: they have to come down
    before the parent can go up beneath them. Order follows mountpoints,
    not names: a child can be mounted anywhere, and only the mountpoint
    decides what covers what.
    """
    rows = find_mount_order_problems()
    if scope:
        rows = [r for r in rows if r["name"] == scope or r["name"].startswith(scope + "/")]
    if not rows:
        return None
    repo = _repo(app)
    members = {}

    def add(name):
        """Record *name*'s (mounted, mountable, mountpoint); False when unreadable."""
        if name in members:
            return True
        try:
            mounted = repo.get_property(name, "mounted") == "yes"
            canmount = repo.get_property(name, "canmount")
            mountpoint = _path_mountpoint(name, repo)
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"WARN: Error checking mount state for {name}: {e}")
            return False
        members[name] = (mounted, canmount != "off", mountpoint)
        return True

    def add_lineage(name):
        parts = name.split("/")
        return all(add("/".join(parts[:i])) for i in range(1, len(parts) + 1))

    for row in rows:
        if not add_lineage(row["name"]):
            return None
        for child in row.get("children", []):
            if not add_lineage(child["name"]):
                return None

    def depth(name):
        # A dataset without a path mountpoint takes no part in covering:
        # first up, last down.
        mountpoint = members[name][2]
        return -1 if mountpoint is None else mountpoint.count("/")

    # Alphabetical inside one depth: the stable sorts below then follow depth.
    unmount = sorted(name for name, state in members.items() if state[0])
    remount = sorted(name for name, state in members.items() if state[1])
    unmount.sort(key=depth, reverse=True)
    remount.sort(key=depth)
    return {
        "rows": rows,
        "unmount": unmount,
        "remount": remount,
        "property_fixes": mount_order_property_fixes(rows),
    }


def _format_repair_plan(plan):
    """Render the plan lines shown in the confirmation dialog."""
    unreachable = [row for row in plan["rows"] if row.get("kind") != "unmounted_parent"]
    parents = [row for row in plan["rows"] if row.get("kind") == "unmounted_parent"]
    lines = [
        (
            "This repair unmounts and remounts the listed filesystems. Their "
            "files are briefly inaccessible while it runs — close anything "
            "using them (file managers, VMs, backups) first; the repair "
            "refuses to start while any is in use."
        ),
        "",
    ]
    if unreachable:
        lines.append("The following mounts are unreachable and will be reordered:")
        lines.extend(f"  • {row['name']} (mountpoint {row['mountpoint']})" for row in unreachable)
        lines.append("")
    if parents:
        lines.append(
            "The following datasets are not mounted while their children are. "
            "Each is mounted first, then its children on top:"
        )
        for row in parents:
            children = ", ".join(child["name"] for child in row.get("children", []))
            lines.append(
                f"  • {row['name']} (mountpoint {row['mountpoint']}) — children: {children}"
            )
        lines.append("")
    lines.append("Unmount (shadowed covers lifted as needed):")
    lines.extend(f"  • {name}" for name in plan["unmount"])
    lines.append("Remount parents first:")
    lines.extend(f"  • {name}" for name in plan["remount"])
    if plan["property_fixes"]:
        lines.append("Dataset property changes (kept for future reboots):")
        lines.extend(
            f"  • {fix['dataset']}: canmount {fix['was']} → on "
            "(so boot mounts it before its children)"
            for fix in plan["property_fixes"]
        )
    return "\n".join(lines)


def _confirm_mount_repair(app, plan):
    """Show the approval dialog for a repair plan; True when approved.

    A disruptive operation (unmount + remount), so it follows the
    destructive-confirm convention: warning styling, Yes/No buttons, and
    No as the default response — an accidental Enter cancels, not starts.
    """
    dialog = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.YES_NO,
        text="Repair mount order?",
    )
    dialog.format_secondary_text(_format_repair_plan(plan))
    dialog.set_default_response(Gtk.ResponseType.NO)
    response = run_dialog(dialog)
    dialog.destroy()
    return response == Gtk.ResponseType.YES


def _remount_repair_set(app, plan):
    """Remount the plan's set shallowest-first; return the failed names."""
    failed = []
    for name in plan["remount"]:
        result = subprocess.run(
            ["sudo", "zfs", "mount", name],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        stderr = result.stderr.strip()
        if result.returncode == 0 or "already mounted" in stderr.lower():
            log_msg(f"VERB: Mounted {name}")
            continue
        log_msg(f"WARN: Error mounting {name}: {stderr}")
        failed.append(name)
    return failed


def _repair_leftovers(plan, repo):
    """Classify the plan's remount set after a repair attempt.

    Returns ``(unknown, unmounted, hidden)``: members whose mount state
    could not be read, members not mounted, and ``(name, mountpoint)``
    pairs mounted but unreachable at their path. All three empty means
    the order is correct. Non-path mountpoints (legacy, none) cannot be
    tested by path and are not warned about by the Dashboard either.
    """
    unknown, unmounted, hidden = [], [], []
    for name in plan["remount"]:
        try:
            mounted = repo.get_property(name, "mounted") == "yes"
        except (subprocess.CalledProcessError, FileNotFoundError):
            unknown.append(name)
            continue
        if not mounted:
            unmounted.append(name)
            continue
        mountpoint = _path_mountpoint(name, repo)
        if mountpoint is not None and mountpoint_unreachable(mountpoint):
            hidden.append((name, mountpoint))
    return unknown, unmounted, hidden


def _unmount_order(names, repo):
    """Order the repair's unmount phase over *names*.

    Deepest-first order is kept, except that members which are reachable
    and cover no hidden member move ahead of the rest. Bringing a hidden
    mount out in the open mounts its unmounted ancestors, and that would
    cover any member still mounted beneath them — so such members come
    down first. A reachable cover of a hidden member keeps its place
    behind it: it is detached only once the hidden member is down.
    """
    hidden = {name: _mount_hidden(name, repo) for name in names}
    mountpoints = {name: _path_mountpoint(name, repo) for name in names}

    def deferred(name):
        if hidden[name]:
            return True
        mountpoint = mountpoints[name]
        return mountpoint is not None and any(
            lies_beneath(mountpoints[other], mountpoint)
            for other, is_hidden in hidden.items()
            if is_hidden and mountpoints[other] is not None
        )

    return sorted(names, key=deferred)


def execute_mount_repair(app, plan):
    """Execute a mount-order repair plan; return True on verified success.

    Property fixes are applied first, so even an interrupted repair
    converges to the correct order at the next boot. The unmount phase
    lifts covering ancestors as needed (shadowed mounts cannot be unmounted
    by path while covered); on any failure everything still unmounted is
    remounted parents-first — strictly better ordered than before. The
    result is then verified with the Dashboard's own reachability test:
    success when every member is mounted and reachable (even after a
    mid-repair failure), otherwise a FATAL lists what is still wrong.
    """
    repo = _repo(app)

    # Busy gate over everything that will be unmounted.
    for name in plan["unmount"]:
        try:
            mountpoint = repo.get_property(name, "mountpoint")
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"FATAL: Error resolving mountpoint for {name}: {e}")
            return False
        procs = get_busy_processes(mountpoint)
        if procs:
            proc_list = "\n".join(f"  • {pname} (PID {pid})" for pid, pname in procs)
            _warn_busy(
                app,
                "Cannot repair mount order",
                (
                    f"{name} is currently in use by:\n\n{proc_list}\n\n"
                    "Close the listed application(s), then retry the repair."
                ),
            )
            log_msg(
                f"FATAL: Mount-order repair aborted: {name} is busy. "
                "Close what is using it and retry."
            )
            return False

    lock_names = plan["unmount"] + [n for n in plan["remount"] if n not in plan["unmount"]]
    lifted = []
    try:
        with zlm.locks("w", lock_names):
            # Property fixes first: durability even if a later phase aborts.
            for fix in plan["property_fixes"]:
                result = subprocess.run(
                    [
                        "sudo",
                        "zfs",
                        "set",
                        f"{fix['property']}={fix['value']}",
                        fix["dataset"],
                    ],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    check=False,
                )
                if result.returncode != 0:
                    log_msg(
                        f"FATAL: Mount-order repair aborted: could not set "
                        f"{fix['property']}={fix['value']} on {fix['dataset']}: "
                        f"{result.stderr.strip()}"
                    )
                    return False
                log_msg(
                    f"INFO: Set {fix['property']}={fix['value']} on "
                    f"{fix['dataset']} (was {fix['was']}) so boot mounts it "
                    "before its children"
                )

            aborted = False
            for name in _unmount_order(plan["unmount"], repo):
                if name in lifted:
                    log_msg(f"VERB: Unmounted {name}")
                    continue
                result = subprocess.run(
                    ["sudo", "zfs", "unmount", name],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    check=False,
                )
                if result.returncode == 0:
                    log_msg(f"VERB: Unmounted {name}")
                    continue
                stderr = result.stderr.strip()
                if _mount_hidden(name, repo):
                    # Expose the target: remount unmounted plan members on
                    # its path (they are remounted at the end regardless),
                    # then lift mounted covers from the plan's unmount set.
                    path_members = [a for a in plan["remount"] if _is_name_ancestor(a, name)]
                    for ancestor in path_members:
                        try:
                            already = repo.get_property(ancestor, "mounted") == "yes"
                        except (subprocess.CalledProcessError, FileNotFoundError):
                            already = False
                        if already:
                            continue
                        mount_result = subprocess.run(
                            ["sudo", "zfs", "mount", ancestor],
                            capture_output=True,
                            text=True,
                            errors="replace",
                            check=False,
                        )
                        if mount_result.returncode != 0:
                            log_msg(
                                f"WARN: Error mounting {ancestor} while "
                                f"exposing {name}: {mount_result.stderr.strip()}"
                            )
                            continue
                        log_msg(f"VERB: Mounted {ancestor}")
                    retry = subprocess.run(
                        ["sudo", "zfs", "unmount", name],
                        capture_output=True,
                        text=True,
                        errors="replace",
                        check=False,
                    )
                    if retry.returncode == 0:
                        log_msg(f"VERB: Unmounted {name}")
                        continue
                    candidates = [a for a in plan["unmount"] if _is_name_ancestor(a, name)]
                    candidates.sort(key=lambda n: n.count("/"))
                    if candidates:
                        # _lift_and_unmount logs its own specific FATAL.
                        if _lift_and_unmount(name, candidates, lifted, app, repo):
                            log_msg(f"VERB: Unmounted {name}")
                            continue
                    else:
                        log_msg(
                            f"FATAL: Mount-order repair could not unmount {name}: "
                            f"its mountpoint {_path_mountpoint(name, repo)} is "
                            f"unreachable ({retry.stderr.strip()}) and no mounted "
                            "ancestor covers it."
                        )
                else:
                    log_msg(f"FATAL: Error unmounting {name} during repair: {stderr}")
                aborted = True
                break

            _remount_repair_set(app, plan)

            # Verification: every remounted member must be mounted and
            # reachable at its mountpoint — the same test the Dashboard uses.
            unknown, unmounted, hidden = _repair_leftovers(plan, repo)
            if unknown or unmounted or hidden:
                problems = []
                if hidden:
                    problems.append(
                        "still unreachable (covered by a later mount): "
                        + ", ".join(f"{n} at {mp}" for n, mp in hidden)
                    )
                if unmounted:
                    problems.append("not mounted: " + ", ".join(unmounted))
                if unknown:
                    problems.append("mount state could not be read: " + ", ".join(unknown))
                next_step = (
                    "Resolve the failure above, then run Repair Mount Order again."
                    if aborted
                    else "Run Repair Mount Order again; mount any dataset that stays "
                    "unmounted from the Datasets page."
                )
                log_msg(
                    f"FATAL: Mount-order repair incomplete — {'; '.join(problems)}. "
                    "The Dashboard keeps warning about these until they are fixed. "
                    f"{next_step}"
                )
                return False
            if aborted:
                log_msg(
                    "INFO: Mount order is correct now: remounting parents-first "
                    "made every mount reachable despite the failure above"
                )
                return True
            log_msg(
                f"INFO: Repaired mount order: unmounted {len(plan['unmount'])} "
                f"filesystem(s), remounted {len(plan['remount'])} parents-first"
                + (
                    f", set canmount=on on {len(plan['property_fixes'])} dataset(s)"
                    if plan["property_fixes"]
                    else ""
                )
            )
            return True
    except RuntimeError as exc:
        log_msg(f"FATAL: cannot repair mount order: {exc}")
        return False


def run_mount_repair(app, scope=None):
    """Plan a mount-order repair, get approval, and execute it.

    Returns None when there is nothing to repair, False when cancelled or
    failed, True on verified success — so callers can refresh the page for
    every attempted repair.
    """
    plan = plan_mount_repair(app, scope=scope)
    if plan is None:
        log_msg("INFO: Mount order is clean; nothing to repair")
        return None
    if not _confirm_mount_repair(app, plan):
        log_msg("INFO: Mount-order repair cancelled")
        return False
    return execute_mount_repair(app, plan)


def _unmount_one_snapshot(item, repo, app):
    """Unmount a single snapshot; return True on success.

    A snapshot of a filesystem is unmounted at its .zfs path. A snapshot of a
    volume has its loop device detached (_unmount_one_volume_snapshot).
    """
    full_snap = f"{item['dataset']}@{item['name']}"
    if item.get("parent_type") == "volume":
        return _unmount_one_volume_snapshot(item, repo, app)
    try:
        path = get_snapshot_mountpoint(item["dataset"], item["name"], repo=repo)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"FATAL: Error resolving mountpoint for {full_snap}: {e}")
        return False

    procs = get_busy_processes(path)
    if procs:
        proc_list = "\n".join(f"  • {name} (PID {pid})" for pid, name in procs)
        detail = (
            f"{full_snap} is currently in use by:\n\n{proc_list}\n\n"
            "Please close the listed application(s), then try unmounting again."
        )
        dialog = Gtk.MessageDialog(
            transient_for=app,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK,
            text="Snapshot is busy",
        )
        dialog.format_secondary_text(detail)
        run_dialog(dialog)
        dialog.destroy()
        log_msg(f"FATAL: Snapshot {full_snap} is busy; unmount aborted")
        return False

    try:
        with zlm.lock(item["dataset"], "w", f"umount snapshot {full_snap}"):
            result = subprocess.run(
                ["sudo", "umount", path],
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
    except RuntimeError as exc:
        log_msg(f"FATAL: cannot unmount {full_snap}: {exc}")
        return False

    if result.returncode == 0:
        log_msg(f"VERB: Unmounted snapshot {full_snap}")
        return True

    stderr = result.stderr.strip()
    if "busy" in stderr.lower():
        log_msg(
            f"FATAL: Snapshot {full_snap} is busy. "
            "Please close any file manager windows and try again."
        )
    else:
        log_msg(f"FATAL: Error unmounting {full_snap}: {stderr}")
    return False


def _warn_busy(app, title, detail):
    """Show a warning dialog listing what blocks a dataset action.

    *detail* lists the blockers: busy processes for an unmount, or lock
    holders (e.g. a running backup or offsite transfer) for a refused mount.
    """
    dialog = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.OK,
        text=title,
    )
    dialog.format_secondary_text(detail)
    run_dialog(dialog)
    dialog.destroy()


_MAX_LOOP_UMOUNT_ROUNDS = 8


def _unmount_device_layers(device, repo):
    """Unmount every mount of *device* by device name; return True when done.

    umount(8) resolves a device argument to that device's own mount, so the
    exact layer comes off even when a foreign mount is stacked on (or covers)
    the mountpoint — foreign covers are never touched. Every round verifies
    with findmnt, so a device that is mounted more than once is fully
    unmounted (each umount call removes one instance). Bounded by
    _MAX_LOOP_UMOUNT_ROUNDS so a device that keeps reporting mounted fails
    loudly instead of looping.
    """
    for _ in range(_MAX_LOOP_UMOUNT_ROUNDS):
        try:
            mountpoint = repo.device_mountpoint(device)
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"FATAL: Error resolving mountpoint for {device}: {e}")
            return False
        if not mountpoint:
            return True
        result = subprocess.run(
            ["sudo", "umount", device],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            stderr = result.stderr.strip()
            if "busy" in stderr.lower():
                log_msg(
                    f"FATAL: Partition {device} is busy. "
                    "Please close any file manager windows and try again."
                )
            else:
                log_msg(f"FATAL: Error unmounting {device}: {stderr}")
            return False
        log_msg(f"INFO: Unmounted {device} from {mountpoint}")
    log_msg(
        f"FATAL: {device} still reports mounted after "
        f"{_MAX_LOOP_UMOUNT_ROUNDS} unmount rounds; not retrying further"
    )
    return False


def _unmount_one_volume_partition(item, repo, app):
    """Unmount a mounted loop partition; return True on success.

    The unmount targets the device, so exactly this partition's layer comes
    off even when another mount covers the mountpoint. A partition that is
    already unmounted is an idempotent success — the page row may simply be
    stale, and returning True refreshes it. Holds the volume's write lock for
    the whole sequence, like every other dataset action.
    """
    device = item["device"]
    try:
        with zlm.lock(item["volume"], "w", f"loop-unmount {device}"):
            try:
                mountpoint = repo.device_mountpoint(device)
            except (subprocess.CalledProcessError, FileNotFoundError) as e:
                log_msg(f"FATAL: Error resolving mountpoint for {device}: {e}")
                return False
            if not mountpoint:
                log_msg(f"VERB: {device} is not mounted; nothing to unmount")
                return True

            procs = get_busy_processes(mountpoint)
            if procs:
                proc_list = "\n".join(f"  • {name} (PID {pid})" for pid, name in procs)
                _warn_busy(
                    app,
                    "Partition is busy",
                    f"{device} is currently in use by:\n\n{proc_list}\n\n"
                    "Please close the listed application(s), then try unmounting again.",
                )
                log_msg(f"FATAL: Partition {device} is busy; unmount aborted")
                return False

            return _unmount_device_layers(device, repo)
    except RuntimeError as exc:
        log_msg(f"FATAL: cannot unmount {device}: {exc}")
        return False


def _detach_loop_device(name, device, repo, app):
    """Unmount every mounted partition of *device*'s loop device, then detach it.

    Returns ``(True, loop device)`` when it was detached, and ``(True, None)``
    when no loop device was attached — the page row may simply be stale, and
    that is an idempotent success. Returns ``(False, None)`` after a refusal,
    whose dialog or FATAL line has already said why. Every partition is
    unmounted by device (see _unmount_device_layers), so foreign mounts
    stacked on a partition's mountpoint are never touched and every mount of
    each device comes off. Nothing is unmounted unless no partition is busy,
    so a busy partition never leaves the device half-unmounted.
    """
    try:
        loop_dev = repo.loop_find(device)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"FATAL: Error finding loop device for {name}: {e}")
        return False, None
    if not loop_dev:
        log_msg(f"VERB: {name} is not loop-attached; nothing to unmount")
        return True, None

    try:
        parts = repo.loop_partitions(loop_dev)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        log_msg(f"FATAL: Error listing partitions on {loop_dev}: {e}")
        return False, None

    # Live mount state per device — the lsblk listing may be stale.
    live_mounted = []
    for part in parts:
        try:
            mountpoint = repo.device_mountpoint(part.device)
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            log_msg(f"FATAL: Error resolving mountpoint for {part.device}: {e}")
            return False, None
        if mountpoint:
            live_mounted.append((part.device, mountpoint))

    # Refuse before unmounting anything if any partition is busy, so a
    # busy partition never leaves the device half-unmounted.
    for part_device, mountpoint in live_mounted:
        procs = get_busy_processes(mountpoint)
        if procs:
            proc_list = "\n".join(f"  • {name_} (PID {pid})" for pid, name_ in procs)
            _warn_busy(
                app,
                "Partition is busy",
                f"{part_device} is currently in use by:\n\n{proc_list}\n\n"
                "Please close the listed application(s), then try unmounting again.",
            )
            log_msg(f"FATAL: Partition {part_device} is busy; unmount aborted")
            return False, None

    for part_device, _mountpoint in live_mounted:
        if not _unmount_device_layers(part_device, repo):
            return False, None

    if not repo.loop_detach(loop_dev):
        held = []
        try:
            held = [p for p in repo.loop_partitions(loop_dev) if p.mountpoint]
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass
        if held:
            held_list = ", ".join(f"{p.device} at {p.mountpoint}" for p in held)
            log_msg(
                f"FATAL: Error detaching {loop_dev} from {name}: "
                f"still mounted: {held_list}. Close what is using them and try again."
            )
        else:
            log_msg(
                f"FATAL: Error detaching {loop_dev} from {name}: "
                "no partition reports mounted, so a process is holding the loop "
                "device itself open. Close it and try again."
            )
        return False, None
    return True, loop_dev


def _unmount_one_volume(item, repo, app):
    """Detach a volume's loop device, unmounting its partitions first.

    The sequence is _detach_loop_device, run under the volume's write lock
    like every other dataset action. A volume with no loop device attached
    is an idempotent success: the page row may simply be stale, and returning
    True refreshes it.
    """
    dataset = item["name"]
    try:
        with zlm.lock(dataset, "w", f"loop-unmount {dataset}"):
            detached, loop_dev = _detach_loop_device(dataset, zvol_device_path(dataset), repo, app)
            if not detached or loop_dev is None:
                return detached
            log_msg(f"INFO: Detached {dataset} from loop device {loop_dev}")
            _report_kernel_errors(loop_dev, repo)
            tree_iter = find_tree_iter_by_full_name(app.datasets_store, dataset)
            if tree_iter is not None:
                reload_row_children(app.datasets_store, tree_iter, repo=repo)
            return True
    except RuntimeError as exc:
        log_msg(f"FATAL: cannot unmount {dataset}: {exc}")
        return False


def _unmount_one_volume_snapshot(item, repo, app):
    """Detach a volume snapshot's loop device; return True on success.

    The sequence is _detach_loop_device. When this was the last attached
    snapshot of its volume, the volume's own snapdev setting is restored and
    its snapshot devices disappear again (zvol_snapshot_devices). A snapshot
    with no loop device attached is an idempotent success, like a volume.
    """
    volume = item["dataset"]
    full_snap = f"{volume}@{item['name']}"
    try:
        with zlm.lock(volume, "w", f"loop-unmount {full_snap}"):
            detached, loop_dev = _detach_loop_device(
                full_snap, zvol_device_path(full_snap), repo, app
            )
            if not detached or loop_dev is None:
                return detached
            log_msg(f"INFO: Detached {full_snap} from loop device {loop_dev}")
            _report_kernel_errors(loop_dev, repo)
            _release_exposure(repo, volume)
            tree_iter = find_tree_iter_by_full_name(app.datasets_store, full_snap)
            if tree_iter is not None:
                reload_row_children(app.datasets_store, tree_iter, repo=repo)
            return True
    except RuntimeError as exc:
        log_msg(f"FATAL: cannot unmount {full_snap}: {exc}")
        return False


def on_datasets_unmount(app):
    """Unmount all selected filesystems and snapshots, warning if any are busy."""
    repo = _repo(app)
    items = get_tree_selection_items(app.datasets_view)
    if not items:
        log_msg("WARN: Select an item to unmount")
        return

    targets = [i for i in items if i["type"] in ("pool", "dataset", "snapshot", "volume-partition")]
    if not targets:
        log_msg("WARN: Select filesystems, snapshots, or volumes to unmount")
        return

    changed = False
    for item in targets:
        if item["type"] in ("pool", "dataset") and item.get("zfs_type") == "filesystem":
            if not item.get("mounted", False):
                continue
            changed = _unmount_one_dataset(item, repo, app) or changed
        elif item["type"] in ("pool", "dataset") and item.get("zfs_type") == "volume":
            changed = _unmount_one_volume(item, repo, app) or changed
        elif item["type"] == "volume-partition":
            if not item.get("mounted", False):
                continue
            changed = _unmount_one_volume_partition(item, repo, app) or changed
        elif item["type"] == "snapshot":
            if item.get("parent_type") == "volume":
                # A volume snapshot's state is loop-attach state, which its
                # row may carry stale: the action is its own check (a snapshot
                # with no loop device attached is an idempotent success), as
                # it is for a volume row.
                changed = _unmount_one_volume_snapshot(item, repo, app) or changed
            else:
                if not item.get("mounted", False):
                    continue
                changed = _unmount_one_snapshot(item, repo, app) or changed

    if changed:
        update_mounted_states(app)
