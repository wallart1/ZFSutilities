"""Profile dialogs shared by multiple tab pages.

Two families live here:

- Workload-profile dialogs and execution (Apply Profile, Rewrite Data, and
  the workload profile manager/editor), used by the Datasets page actions
  that operate on a caller-supplied dataset list. Selection collection and
  page refresh live with the calling page; pool topology facts the dialogs
  need (such as whether the pool has a special vdev) are passed in by the
  caller.
- Schedule profile dialogs (Add Profile to Schedule / Recall Profile) for
  the backup, offsite, restore, prune, and schedule tabs.
"""

import glob
import os
import shlex
import subprocess
import tempfile

import gi
import node_config
import paths
import zfs_lock_manager as zlm

gi.require_version("Gtk", "3.0")

from command_builders import BashStep
from config_core import get_paths_config
from feature_config import (
    DEFAULT_WORKLOAD_PROFILES,
    delete_workload_profile,
    get_workload_profiles,
    is_builtin_workload_profile,
    reset_workload_profiles,
    save_workload_profiles,
)
from gi.repository import Gtk, Pango
from gui_helpers import (
    _ensure_treeview_scrolling,
    attach_cell_tooltips,
    capped_treeview_scroll,
    configure_treeview_column,
    create_dialog,
    enable_ctrl_click_deselect,
    refuse_non_managed_pool_endpoints,
    run_dialog,
    set_action_tooltip,
    set_column_header_tooltip,
    show_error_dialog,
    show_warning_dialog,
)
from logging_config import log_msg
from profile_manager import (
    create_profile,
    get_user,
    list_profiles,
    load_profile,
    profile_exists,
    update_profile,
)
from profile_validation import validate_profiles
from runner_factory import new_dataset_action_runner
from workload_profiles import (
    LIVE_PROPERTIES,
    ZFS_GET_PROPERTIES,
    build_apply_plan,
    build_zfs_set_commands,
    profile_has_warning,
    warning_text,
    zfs_set_commands_with_entries,
)
from zfs_repository import TopologyNode, describe_mounted_children, mounted_beneath


def _user_friendly_property_error(dataset: str, exc: Exception) -> str:
    """Return a user-friendly explanation for a failed property read on *dataset*.

    Common ZFS failures are mapped to plain-language messages with actionable
    recommendations. Raw ZFS stderr/usage text is never returned.
    """
    if isinstance(exc, subprocess.CalledProcessError):
        stderr = (exc.stderr or "").strip()
        first_line = stderr.splitlines()[0] if stderr else ""
        lower = first_line.lower()

        if "invalid property" in lower:
            return (
                "the ZFS command requested an unsupported property. "
                "This usually indicates a bug in the requested property list; "
                "please report it if the problem persists."
            )
        if "dataset does not exist" in lower:
            return (
                "the dataset was not found. It may have been deleted or the pool "
                "may not be imported."
            )
        if "permission denied" in lower or "not authorized" in lower:
            return (
                "permission was denied. Run ZFS Utilities as root or ensure "
                "passwordless sudo is configured for zfs/zpool commands."
            )

        return (
            "the ZFS command failed. Check that the pool is imported, the "
            "dataset exists, and ZFS is healthy."
        )

    return f"an unexpected error occurred: {exc}"


def _topology_has_special_vdev(topology: TopologyNode | None) -> bool:
    """Return True if the topology tree contains a 'special' vdev node."""
    if topology is None:
        return False
    if topology.vdev_type == "special":
        return True
    return any(_topology_has_special_vdev(child) for child in topology.children)


# ---------------------------------------------------------------------------
# Rewrite Data action
# ---------------------------------------------------------------------------


def _build_rewrite_command(
    ds_name: str, mountpoint: str, capture_path: str, results_path: str, rewrite_log: str
) -> str:
    """Build the bash script that rewrites *ds_name* in place via its mountpoint.

    ``zfs rewrite`` operates on file/directory paths inside a mounted
    filesystem, not on dataset names, so the script:

    1. Records whether the dataset is already mounted.
    2. Mounts it (non-recursively) only if it is not mounted; the mount must
       succeed or the script exits non-zero. Before mounting, the script
       lists the filesystems mounted beneath the mountpoint and exits
       non-zero when there are any: the mount would cover them, and the
       unmount in step 4 would take them down with it. The check runs here,
       at mount time, because the confirmation dialog can stay open while a
       background run mounts a state dataset beneath the target.
    3. Appends a header block (time, dataset, mountpoint, session log) to
       the persistent Rewrite Data log *rewrite_log* and logs a pointer to
       it, then runs ``zfs rewrite -P -r -x -v <mountpoint>`` — physical
       rewrite (so rewritten blocks do not inflate later incremental send
       streams), recursive, never crossing filesystem mount points (so child
       datasets mounted beneath this one are not rewritten), verbose.
       ``-v`` prints one line per successfully rewritten file on stdout.
       That file list is far too large for the session log (a single run
       can list tens of thousands of files, and the capped session log
       would drop its middle), so it is appended live to *rewrite_log*
       through ``tee -a`` and captured: the captured line count is this
       dataset's rewritten-file total, appended as ``count<TAB>dataset`` to
       *results_path* for the completion summary — an rc of 0 alone cannot
       tell "rewrote data" from "nothing to rewrite", and the summary must
       not claim work that did not happen.  stderr is not merged into the
       list: real errors stay in the session log and are never counted.
    4. Unmounts the dataset only if this script mounted it, restoring the
       prior state. An unmount failure is reported but does not mask the
       rewrite's exit code.

    The script sources bashinit and uses log_msg so its messages land in the
    same session log as every other BashStep (see command_builders.py).
    """
    q_ds = shlex.quote(ds_name)
    q_mp = shlex.quote(mountpoint)
    q_cap = shlex.quote(capture_path)
    q_res = shlex.quote(results_path)
    q_log = shlex.quote(rewrite_log)
    q_title = shlex.quote(f"Rewrite Data: {ds_name} ({mountpoint})")
    return (
        "source ~/bashinit; bashinit\n"
        f"mounted_before=$(zfs get -H -o value mounted {q_ds})\n"
        "mounted_by_us=0\n"
        'if [[ "$mounted_before" != "yes" ]]; then\n'
        # Children already mounted beneath it would be covered by the
        # mount, and the unmount below takes them down with it.
        "    if ! beneath_rows=$(zfs list -H -t filesystem -o name,mountpoint,mounted "
        "2>/dev/null); then\n"
        f'        log_msg "FATAL: could not mount {ds_name} to rewrite data: '
        'could not list mounted filesystems"\n'
        "        exit 1\n"
        "    fi\n"
        "    beneath=$(printf '%s\\n' \"$beneath_rows\" | awk -F'\\t' -v mp="
        + q_mp
        + ' \'$3 == "yes" && index($2, mp "/") == 1 { print $1 }\')\n'
        '    if [[ -n "$beneath" ]]; then\n'
        f'        log_msg "FATAL: could not mount {ds_name} to rewrite data: '
        "mounted beneath it: $(printf '%s ' $beneath)"
        '— mounting it would cover them; use Repair Mount Order on the Dashboard"\n'
        "        exit 1\n"
        "    fi\n"
        f"    if ! zfs mount {q_ds}; then\n"
        f'        log_msg "FATAL: could not mount {ds_name} to rewrite data"\n'
        "        exit 1\n"
        "    fi\n"
        "    mounted_by_us=1\n"
        "fi\n"
        f"rewrite_log={q_log}\n"
        'mkdir -p -- "$(dirname -- "$rewrite_log")" 2>/dev/null || true\n'
        "rule='============================================================'\n"
        f'if ! printf \'%s\\n\' "" "$rule" "$(date \'+%Y-%m-%d %H:%M:%S\') "{q_title} \\\n'
        '        "Session log: ${ZFSUTILITIES_LOG_FILE:-none}" "$rule" >> "$rewrite_log"; then\n'
        '    log_msg "WARN: Rewrite Data: cannot write the file-list log $rewrite_log"\n'
        "fi\n"
        f'log_msg "INFO: Rewrite Data: file list for {ds_name} → $rewrite_log"\n'
        f'zfs rewrite -P -r -x -v {q_mp} | tee -a -- "$rewrite_log" > {q_cap}\n'
        "rewrite_rc=${PIPESTATUS[0]}\n"
        # Count the captured -v lines: one per successfully rewritten file.
        # A missing/unreadable capture or a non-numeric answer degrades to
        # -1 ("count unavailable") without masking the rewrite's own rc.
        "rewritten=-1\n"
        f"if [[ -f {q_cap} ]]; then\n"
        f"    rewritten=$(grep -c . < {q_cap} 2>/dev/null || true)\n"
        '    [[ "$rewritten" =~ ^[0-9]+$ ]] || rewritten=-1\n'
        "fi\n"
        f"rm -f {q_cap}\n"
        f"printf '%s\\t%s\\n' \"$rewritten\" {q_ds} >> {q_res}\n"
        'if [[ "$rewritten" -gt 0 ]]; then\n'
        f'    log_msg "INFO: Rewrite Data: $rewritten files rewritten on {ds_name}"\n'
        'elif [[ "$rewritten" -eq 0 ]]; then\n'
        f'    log_msg "INFO: Rewrite Data: nothing to rewrite on {ds_name} '
        f'(zfs rewrite rewrote 0 files)"\n'
        "else\n"
        f'    log_msg "WARN: Rewrite Data: could not count rewritten files on {ds_name}"\n'
        "fi\n"
        'if [[ "$mounted_by_us" == "1" ]]; then\n'
        f"    if ! zfs unmount {q_ds}; then\n"
        f'        log_msg "WARN: could not unmount {ds_name} after rewrite"\n'
        "    fi\n"
        "fi\n"
        "exit $rewrite_rc\n"
    )


def _new_rewrite_results_path():
    """Create the per-run rewrite-results file; return its path.

    Each step's script appends ``count<TAB>dataset`` lines to it (see
    ``_build_rewrite_command``); the completion callback reads the totals
    and removes the file and any leftover per-dataset captures. The run
    dir (root-owned tmpfs, wiped at boot) is preferred; the system temp
    dir is the fallback for hosts where it is unusable (non-root test
    hosts).
    """
    for directory in (paths.get_run_dir(), tempfile.gettempdir()):
        try:
            fd, path = tempfile.mkstemp(prefix="rewrite-results-", suffix=".tsv", dir=directory)
        except OSError:
            continue
        os.close(fd)
        return path
    raise RuntimeError("no writable directory for the Rewrite Data results file")


def _read_rewrite_totals(path):
    """Parse the results file into ``(total, reported, unknown)``; None unreadable.

    ``total`` sums the per-dataset rewritten-file counts, ``reported``
    counts datasets that recorded a line, and ``unknown`` counts datasets
    whose count could not be determined (recorded as -1 by the script).
    """
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None
    total = 0
    reported = 0
    unknown = 0
    for line in lines:
        count = line.partition("\t")[0]
        if count.isdigit():
            reported += 1
            total += int(count)
        elif count == "-1":
            reported += 1
            unknown += 1
    return total, reported, unknown


def _cleanup_rewrite_results(path):
    """Remove the results file and any leftover per-dataset captures."""
    for leftover in (path, *glob.glob(f"{path}.*.out")):
        try:
            os.unlink(leftover)
        except OSError:
            pass


def _rewrite_success_message(results_path, dataset_count, target):
    """The rc=0 completion line, stating what the rewrite actually did.

    An rc of 0 from ``zfs rewrite`` covers both "rewrote files" and
    "nothing to rewrite" — the summary must say which, never a bare
    "complete". Datasets whose step recorded nothing (an early mount
    failure) or an uncountable result are named as such instead of being
    silently folded into success.
    """
    totals = _read_rewrite_totals(results_path)
    if totals is None:
        return f"INFO: Rewrite Data finished for {target} (rc=0; rewrite summary unavailable)"
    total, reported, unknown = totals
    if reported < dataset_count:
        missing = dataset_count - reported
        detail = f"no summary for {missing} dataset" + ("s" if missing > 1 else "") + " — see log"
        if total:
            return f"INFO: Rewrite Data finished for {target} ({total} files rewritten; {detail})"
        return f"INFO: Rewrite Data finished for {target} ({detail})"
    if unknown:
        return f"INFO: Rewrite Data finished for {target} (rewrite summary incomplete — see log)"
    if total == 0:
        return f"INFO: Rewrite Data rewrote nothing for {target} — zfs rewrite reported 0 files"
    return f"INFO: Rewrite Data complete for {target} ({total} files rewritten)"


def _rewrite_covers_children(dataset, mountpoint, repo):
    """Return True when a rewrite of *dataset* would mount it over mounted children.

    The rewrite script mounts an unmounted dataset to reach its files. With
    children already mounted beneath the mountpoint that mount covers them,
    and the script's unmount afterwards takes them down with it, so the run
    is refused here with a WARN naming the children. A mount state that
    cannot be listed refuses as well. This is the early answer before the
    confirmation dialog; the script checks again at mount time (see
    ``_build_rewrite_command``) and counts there every mounted filesystem
    beneath the mountpoint, so an unreachable one — left out here because
    remounting the dataset is its recovery — is refused by the script.
    """
    try:
        if repo.get_property(dataset, "mounted") != "no":
            return False
    except Exception:  # the script's own check answers at mount time
        return False
    children = mounted_beneath(mountpoint, reachable_only=True)
    if children is None:
        log_msg(
            f"WARN: Cannot rewrite data for {dataset}: could not list the mounted "
            f"filesystems beneath {mountpoint} to show a temporary mount would cover none"
        )
        return True
    if not children:
        return False
    described = describe_mounted_children(children)
    log_msg(
        f"WARN: Cannot rewrite data for {dataset}: {described.subject} mounted beneath "
        f"{mountpoint}; mounting it for the rewrite would cover {described.pronoun} — "
        "use Repair Mount Order on the Dashboard"
    )
    return True


# Why `zfs rewrite` cannot run on a dataset (the values of rewrite_blockers).
BLOCK_VOLUME = "volume"
BLOCK_VERSION = "version"
BLOCK_FEATURE = "feature"


def rewrite_blockers(app, datasets):
    """Return ``{dataset name: BLOCK_*}`` for the datasets `zfs rewrite` cannot act on.

    A volume has no files to rewrite; an OpenZFS older than 2.3.4 has no
    ``zfs rewrite``; and a pool without the ``physical_rewrite`` feature
    refuses the physical (``-P``) form the action runs. The pool feature is
    read once per pool, and only when the version is recent enough for it
    to matter. An empty result means every dataset can be rewritten in place.
    """
    caps = app.ctx.zfs_caps
    version_ok = caps.supports("zfs_rewrite")
    feature_by_pool = {}
    blockers = {}
    for ds in datasets:
        name = ds["name"]
        if ds["type"] != "filesystem":
            blockers[name] = BLOCK_VOLUME
        elif not version_ok:
            blockers[name] = BLOCK_VERSION
        else:
            pool = name.split("/", 1)[0]
            if pool not in feature_by_pool:
                feature_by_pool[pool] = caps.supports_pool_feature(pool, "physical_rewrite")
            if not feature_by_pool[pool]:
                blockers[name] = BLOCK_FEATURE
    return blockers


def rewrite_blocker_reasons(app, blockers):
    """Return plain-language reasons, one per distinct cause in *blockers*."""
    reasons = []
    volumes = [name for name, kind in blockers.items() if kind == BLOCK_VOLUME]
    if volumes:
        reasons.append(
            f"a volume's block device has no files for zfs rewrite to act on ({', '.join(volumes)})"
        )
    if BLOCK_VERSION in blockers.values():
        reasons.append(f"zfs rewrite {app.ctx.zfs_caps.requires('zfs_rewrite')}")
    feature_pools = sorted(
        {name.split("/", 1)[0] for name, kind in blockers.items() if kind == BLOCK_FEATURE}
    )
    for pool in feature_pools:
        reasons.append(
            f"pool {pool} lacks the physical_rewrite feature "
            f"(zpool set feature@physical_rewrite=enabled {pool})"
        )
    return reasons


def _log_rewrite_refusal(app, blockers):
    """Log the WARN for the first cause in *blockers* (no fallback available)."""
    kinds = set(blockers.values())
    if BLOCK_VOLUME in kinds:
        volumes = [name for name, kind in blockers.items() if kind == BLOCK_VOLUME]
        log_msg(
            "WARN: Rewrite Data supports filesystem datasets only; "
            "zfs rewrite cannot act on a volume's block device "
            f"({', '.join(volumes)})"
        )
    elif BLOCK_VERSION in kinds:
        log_msg(f"WARN: Rewrite Data {app.ctx.zfs_caps.requires('zfs_rewrite')}")
    else:
        pool = next(
            name.split("/", 1)[0] for name, kind in blockers.items() if kind == BLOCK_FEATURE
        )
        log_msg(
            f"WARN: Rewrite Data requires the physical_rewrite pool feature on {pool} "
            f"(zpool set feature@physical_rewrite=enabled {pool})"
        )


def on_rewrite_data(app, datasets, refresh=None, fallback=None):
    """Rewrite data on *datasets* (all filesystems) using ``zfs rewrite -P``.

    Requires at least one filesystem dataset, OpenZFS 2.3.4+ (per
    ``zfs_capabilities.FEATURE_MIN_VERSION``), and the pool's
    physical_rewrite feature. Unmounted
    datasets are mounted temporarily and returned to their prior state
    afterwards. Acquires one write lock per dataset (refusing with a
    holder-naming WARN on conflict), runs one BashStep per
    dataset sequentially, and invokes *refresh* on completion.

    When ``zfs rewrite`` cannot act on every selected dataset (see
    ``rewrite_blockers``) and *fallback* is given, ``fallback(datasets,
    reasons)`` takes over with the plain-language *reasons* — the caller
    offers the Migrate copy-and-swap instead. A selection where only some
    datasets are blocked is refused: it names them so they can be run on
    their own. Without *fallback* the first cause is logged as a WARN.
    """
    if node_config.is_two_node() and not node_config.is_storage_host():
        log_msg("WARN: Rewrite Data is available only on the storage host")
        return
    if not datasets:
        log_msg("WARN: Select at least one dataset to rewrite data")
        return

    blockers = rewrite_blockers(app, datasets)
    if blockers:
        if fallback is None:
            _log_rewrite_refusal(app, blockers)
            return
        if len(blockers) < len(datasets):
            log_msg(
                f"WARN: Rewrite Data: zfs rewrite cannot act on {', '.join(blockers)} while the "
                "other selected datasets can use it; run them separately — "
                + "; ".join(rewrite_blocker_reasons(app, blockers))
            )
            return
        fallback(datasets, rewrite_blocker_reasons(app, blockers))
        return

    runner = new_dataset_action_runner(app)
    if runner is None:
        return

    repo = app.ctx.zfs_repository
    mountpoints = {}
    for ds in datasets:
        ds_name = ds["name"]
        try:
            props = repo.get_properties(ds_name, ["mountpoint"])
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(
                f"WARN: Could not read properties for {ds_name}: "
                f"{_user_friendly_property_error(ds_name, exc)}"
            )
            return
        mountpoint = props.get("mountpoint", "-")
        if mountpoint in ("none", "legacy", "-"):
            log_msg(f"WARN: Cannot rewrite data for {ds_name}: mountpoint is '{mountpoint}'")
            return
        if _rewrite_covers_children(ds_name, mountpoint, repo):
            return
        mountpoints[ds_name] = mountpoint

    if len(datasets) == 1:
        dialog_text = f"Rewrite data on {datasets[0]['name']}?"
    else:
        dialog_text = f"Rewrite data on {len(datasets)} datasets?"
    dialog = Gtk.MessageDialog(
        transient_for=app,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.YES_NO,
        text=dialog_text,
    )
    secondary = (
        "zfs rewrite -P rewrites existing blocks in place (physical rewrite, "
        "preserving snapshot and incremental-send boundaries) so they match "
        "the current dataset properties. Datasets are mounted temporarily "
        "if they are not currently mounted and returned to their prior state "
        "afterwards. Requires the pool's physical_rewrite feature. This may "
        "take a long time and cannot be undone."
    )
    if len(datasets) > 1:
        secondary += "\n\n" + "\n".join(ds["name"] for ds in datasets)
    dialog.format_secondary_text(secondary)
    response = run_dialog(dialog)
    dialog.destroy()
    if response != Gtk.ResponseType.YES:
        return

    dataset_names = [ds["name"] for ds in datasets]
    try:
        lock_ids = zlm.acquire_multiple("w", dataset_names)
    except RuntimeError as exc:
        log_msg(f"WARN: cannot rewrite data on {', '.join(dataset_names)}: {exc}")
        return

    results_path = _new_rewrite_results_path()
    rewrite_log = get_paths_config(app.config, persist=False)["rewrite_data_log"]
    steps = [
        BashStep(
            [
                "bash",
                "-c",
                _build_rewrite_command(
                    ds_name,
                    mountpoints[ds_name],
                    f"{results_path}.{index}.out",
                    results_path,
                    rewrite_log,
                ),
            ],
            f"Rewrite data on {ds_name}",
            is_rsync=False,
            fatal=False,
        )
        for index, ds_name in enumerate(dataset_names)
    ]

    def _on_complete(cancelled=False, rc=None):
        for lock_id in lock_ids:
            zlm.release(lock_id)
        target = dataset_names[0] if len(dataset_names) == 1 else f"{len(dataset_names)} datasets"
        if cancelled:
            log_msg(f"INFO: Rewrite Data cancelled for {target}")
        elif rc:
            log_msg(f"WARN: Rewrite Data failed for {target} (rc={rc})")
        else:
            log_msg(_rewrite_success_message(results_path, len(dataset_names), target))
        _cleanup_rewrite_results(results_path)
        if refresh is not None:
            refresh()

    runner.operation_detail = (
        f"Rewrite Data: {dataset_names[0]}"
        if len(dataset_names) == 1
        else f"Rewrite Data: {len(dataset_names)} datasets"
    )
    runner.set_steps(steps)
    if refresh is not None:
        refresh()
    runner.start(on_complete=_on_complete)


# ---------------------------------------------------------------------------
# Workload profile management dialog
# ---------------------------------------------------------------------------


def _profile_applies_to_text(profile: dict) -> str:
    """Return a human-readable applies-to string for a profile."""
    applies_to = profile.get("applies_to", [])
    if "filesystem" in applies_to and "volume" in applies_to:
        return "filesystem, volume"
    if "filesystem" in applies_to:
        return "filesystem"
    if "volume" in applies_to:
        return "volume"
    return ""


def show_manage_profiles_dialog(app):
    """Show the Manage Workload Profiles dialog."""
    dialog = create_dialog(
        "Manage Workload Profiles",
        app,
        [
            (Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE),
        ],
        default_response=Gtk.ResponseType.CLOSE,
        size=(700, 500),
    )
    content = dialog.get_content_area()

    store = Gtk.ListStore(str, str, str, str)
    view = Gtk.TreeView(model=store)
    view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    view.get_selection().set_mode(Gtk.SelectionMode.SINGLE)
    enable_ctrl_click_deselect(view)

    cols = [
        (0, "Name", 180, "Profile name as used by the Apply Profile and survey pickers"),
        (1, "Applies to", 120, "Dataset types the profile can be applied to"),
        (2, "Description", 350, "Free-text summary shown next to the profile name"),
        (
            3,
            "Kind",
            80,
            "built-in profiles are seeded and cannot be deleted; custom ones are yours",
        ),
    ]
    for col_idx, title_text, width, header_tip in cols:
        renderer = Gtk.CellRendererText()
        renderer.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
        col = Gtk.TreeViewColumn(title_text, renderer, text=col_idx)
        set_column_header_tooltip(col, title_text, header_tip)
        configure_treeview_column(col, width=width)
        view.append_column(col)

    # Cells ellipsize; the shared handler shows the full text on hover.
    attach_cell_tooltips(view, store)

    # Dialog table: expand stays on so an enlarged dialog grows the list;
    # the default height follows the natural row count.
    scrolled = capped_treeview_scroll(view)
    content.pack_start(scrolled, True, True, 0)

    btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    btn_box.set_halign(Gtk.Align.START)

    add_btn = Gtk.Button(label="Add")
    edit_btn = Gtk.Button(label="Edit")
    delete_btn = Gtk.Button(label="Delete")
    reset_btn = Gtk.Button(label="Reset to Defaults")

    add_btn.set_tooltip_text("Create a new workload profile from scratch")
    reset_btn.set_tooltip_text(
        "Discard all custom profiles and restore the seeded defaults (asks for confirmation)"
    )
    edit_btn._action_tooltip = (
        "Open the selected profile in the editor — built-ins must be saved under a new name"
    )
    edit_btn.set_tooltip_text(edit_btn._action_tooltip)
    delete_btn._action_tooltip = "Delete the selected custom profile (asks for confirmation)"
    delete_btn.set_tooltip_text(delete_btn._action_tooltip)

    btn_box.pack_start(add_btn, False, False, 0)
    btn_box.pack_start(edit_btn, False, False, 0)
    btn_box.pack_start(delete_btn, False, False, 0)
    btn_box.pack_start(reset_btn, False, False, 0)
    content.pack_start(btn_box, False, False, 0)

    def _refresh_list():
        store.clear()
        profiles = get_workload_profiles(app.config)
        for name, profile in profiles.items():
            store.append(
                [
                    name,
                    _profile_applies_to_text(profile),
                    profile.get("description", ""),
                    "built-in" if is_builtin_workload_profile(name) else "custom",
                ]
            )

    def _selected_name():
        selection = view.get_selection()
        model, pathlist = selection.get_selected_rows()
        if not pathlist:
            return None
        tree_iter = model.get_iter(pathlist[0])
        return model.get_value(tree_iter, 0)

    def _selected_is_builtin() -> bool:
        name = _selected_name()
        return name is not None and is_builtin_workload_profile(name)

    def _on_selection_changed(_selection):
        # Seeded profiles cannot be overwritten or deleted, but they can be
        # opened for editing and saved under a new name.
        builtin = _selected_is_builtin()
        edit_btn.set_sensitive(True)
        delete_btn.set_sensitive(not builtin)
        set_action_tooltip(
            edit_btn,
            "Built-in profiles cannot be overwritten; saving edits requires a new "
            "profile name or an existing custom profile"
            if builtin
            else None,
        )
        set_action_tooltip(
            delete_btn,
            "Built-in profiles cannot be deleted; use Reset to Defaults to restore them"
            if builtin
            else None,
        )

    def _on_add(_btn):
        show_profile_editor_dialog(app)
        _refresh_list()

    def _on_edit(_btn):
        name = _selected_name()
        if name is None:
            log_msg("WARN: Select a profile to edit")
            return
        profiles = get_workload_profiles(app.config)
        if name not in profiles and not is_builtin_workload_profile(name):
            log_msg(f"WARN: Profile {name} no longer exists")
            _refresh_list()
            return
        show_profile_editor_dialog(app, name)
        _refresh_list()

    def _on_delete(_btn):
        name = _selected_name()
        if name is None:
            log_msg("WARN: Select a profile to delete")
            return
        if is_builtin_workload_profile(name):
            log_msg(f"WARN: Workload profile {name!r} is built in and cannot be deleted")
            return
        confirm = Gtk.MessageDialog(
            transient_for=dialog,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=f"Delete profile {name}?",
        )
        confirm.format_secondary_text("This cannot be undone.")
        response = run_dialog(confirm)
        confirm.destroy()
        if response == Gtk.ResponseType.YES:
            delete_workload_profile(app.config, name)
            _refresh_list()

    def _on_reset(_btn):
        confirm = Gtk.MessageDialog(
            transient_for=dialog,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.YES_NO,
            text="Reset workload profiles to defaults?",
        )
        confirm.format_secondary_text(
            "All custom profiles will be discarded and the seeded defaults will be restored."
        )
        response = run_dialog(confirm)
        confirm.destroy()
        if response == Gtk.ResponseType.YES:
            reset_workload_profiles(app.config)
            _refresh_list()

    add_btn.connect("clicked", _on_add)
    edit_btn.connect("clicked", _on_edit)
    delete_btn.connect("clicked", _on_delete)
    reset_btn.connect("clicked", _on_reset)
    view.get_selection().connect("changed", _on_selection_changed)

    _refresh_list()
    _on_selection_changed(view.get_selection())
    dialog.show_all()
    run_dialog(dialog)
    dialog.destroy()


def _is_builtin_profile_name(name: str) -> bool:
    """Return True if *name* matches a seeded profile name (case-insensitive)."""
    lowered = name.lower()
    return any(builtin.lower() == lowered for builtin in DEFAULT_WORKLOAD_PROFILES)


# Field tooltips for the workload-profile editor's editable properties.
_EDITOR_PROP_TOOLTIPS = {
    "recordsize": "Largest block written per record — 128K suits general use, "
    "smaller favors latency-sensitive workloads",
    "compression": "Compression algorithm, e.g. lz4 (fast) or zstd (denser)",
    "atime": "on updates access times on every read; off avoids that write load",
    "logbias": "latency (default, uses the ZIL) or throughput (logbias=throughput)",
    "sync": "sync write guarantee: standard, always (safest), or disabled (risky)",
    "primarycache": "What the ARC caches: all, metadata, or none",
    "special_small_blocks": "Route blocks up to this size to the special vdev "
    "(needs one); blank leaves it unset",
    "canmount": "on mounts the dataset automatically; noauto mounts only on "
    "request; off never mounts",
}


def show_profile_editor_dialog(app, name=None):
    """Show the Add/Edit Workload Profile dialog and persist on OK.

    When *name* is None a new profile is created. When *name* is provided the
    existing profile is edited (the name field is read-only). Built-in
    (seeded) profiles can be opened for editing as a starting point, but they
    cannot be overwritten: the name field stays editable and saving requires
    a new profile name or an existing custom profile (with an overwrite
    confirmation, like the Save Profile to Schedule actions).
    """
    profiles = get_workload_profiles(app.config)
    is_edit = name is not None
    editing_builtin = is_edit and is_builtin_workload_profile(name)
    if is_edit:
        existing = profiles.get(name) or DEFAULT_WORKLOAD_PROFILES.get(name, {})
    else:
        existing = {}

    dialog = create_dialog(
        "Edit Profile" if is_edit else "Add Profile",
        app,
        [
            (Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL),
            (Gtk.STOCK_OK, Gtk.ResponseType.OK),
        ],
        default_response=Gtk.ResponseType.OK,
        size=(500, 600),
    )
    content = dialog.get_content_area()

    grid = Gtk.Grid()
    grid.set_column_spacing(10)
    grid.set_row_spacing(10)
    grid.set_margin_top(10)
    grid.set_margin_bottom(10)
    grid.set_margin_start(10)
    grid.set_margin_end(10)
    content.pack_start(grid, False, False, 0)

    def _add_row(row, label_text, widget):
        label = Gtk.Label(label=label_text)
        label.set_halign(Gtk.Align.START)
        grid.attach(label, 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)
        return widget

    row = 0
    if editing_builtin:
        notice = Gtk.Label()
        notice.set_markup(
            f"Editing built-in profile <b>{name}</b>. Built-in profiles cannot be "
            "overwritten — save under a new name or overwrite an existing "
            "custom profile."
        )
        notice.set_halign(Gtk.Align.START)
        notice.set_line_wrap(True)
        grid.attach(notice, 0, row, 2, 1)
        row += 1

    name_entry = Gtk.Entry()
    name_entry.set_text(name or "")
    name_entry.set_sensitive(not is_edit or editing_builtin)
    name_entry.set_tooltip_text(
        "Profile name; when editing a built-in, saving requires a new name "
        "or an existing custom profile"
    )
    _add_row(row, "Name:", name_entry)
    row += 1

    desc_entry = Gtk.Entry()
    desc_entry.set_text(existing.get("description", ""))
    desc_entry.set_tooltip_text("Free-text summary shown in the profile pickers")
    _add_row(row, "Description:", desc_entry)
    row += 1

    fs_check = Gtk.CheckButton(label="filesystem")
    fs_check.set_active("filesystem" in existing.get("applies_to", []))
    fs_check.set_tooltip_text(
        "Offer this profile when applying to filesystem datasets; at least "
        "one of filesystem/volume is required"
    )
    vol_check = Gtk.CheckButton(label="volume")
    vol_check.set_active("volume" in existing.get("applies_to", []))
    vol_check.set_tooltip_text(
        "Offer this profile when applying to ZFS volumes (zvols); at least "
        "one of filesystem/volume is required"
    )
    applies_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    applies_box.pack_start(fs_check, False, False, 0)
    applies_box.pack_start(vol_check, False, False, 0)
    _add_row(row, "Applies to:", applies_box)
    row += 1

    prop_entries: dict[str, Gtk.Entry] = {}
    live_props = existing.get("properties", {})
    placeholders = {"canmount": "on, off, or noauto"}
    for prop in LIVE_PROPERTIES:
        entry = Gtk.Entry()
        entry.set_text(live_props.get(prop, ""))
        entry.set_placeholder_text(placeholders.get(prop, "e.g. zstd"))
        entry.set_tooltip_text(
            _EDITOR_PROP_TOOLTIPS.get(prop, f"{prop} value; blank leaves it unset")
        )
        _add_row(row, f"{prop}:", entry)
        prop_entries[prop] = entry
        row += 1

    volblock_entry = Gtk.Entry()
    volblock_entry.set_text(live_props.get("volblocksize", ""))
    volblock_entry.set_placeholder_text("creation-only, e.g. 16K")
    volblock_entry.set_tooltip_text(
        "Block size new zvols get at creation — applies only when the volume "
        "is created, never to existing ones"
    )
    _add_row(row, "volblocksize (creation-only):", volblock_entry)
    prop_entries["volblocksize"] = volblock_entry
    row += 1

    ashift_entry = Gtk.Entry()
    ashift_entry.set_text(live_props.get("ashift", ""))
    ashift_entry.set_placeholder_text("informational only, auto-detected")
    ashift_entry.set_tooltip_text(
        "Pool blocksize the profile expects — recorded for reference; the pool itself controls it"
    )
    ashift_entry.set_editable(False)
    ashift_entry.set_can_focus(False)
    _add_row(row, "pool blocksize (informational):", ashift_entry)
    row += 1

    notes_buf = Gtk.TextBuffer()
    notes_buf.set_text(existing.get("notes", ""))
    notes_tv = Gtk.TextView(buffer=notes_buf)
    notes_tv.set_editable(True)
    notes_tv.set_wrap_mode(Gtk.WrapMode.WORD)
    notes_sw = Gtk.ScrolledWindow()
    notes_sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    notes_sw.set_min_content_height(80)
    notes_sw.add(notes_tv)
    notes_tv.set_tooltip_text("Free-form notes kept with the profile; never applied to datasets")
    _add_row(row, "Notes:", notes_sw)
    row += 1

    dialog.show_all()
    while True:
        response = run_dialog(dialog)
        if response != Gtk.ResponseType.OK:
            dialog.destroy()
            return

        new_name = name_entry.get_text().strip()
        if not new_name:
            _show_validation_error(dialog, "Profile name is required.")
            continue

        overwrite_name = None
        if editing_builtin:
            if _is_builtin_profile_name(new_name):
                _show_validation_error(
                    dialog,
                    f"{new_name} is a built-in profile and cannot be overwritten.\n"
                    "Save under a new name or an existing custom profile.",
                )
                continue
            overwrite_name = next(
                (p for p in profiles if p.lower() == new_name.lower()),
                None,
            )
            if overwrite_name is not None:
                confirm = Gtk.MessageDialog(
                    transient_for=dialog,
                    modal=True,
                    message_type=Gtk.MessageType.QUESTION,
                    buttons=Gtk.ButtonsType.YES_NO,
                    text=f"Profile '{overwrite_name}' already exists.",
                )
                confirm.format_secondary_text("Overwrite it with these settings?")
                response = run_dialog(confirm)
                confirm.destroy()
                if response != Gtk.ResponseType.YES:
                    continue
        elif not is_edit and any(p.lower() == new_name.lower() for p in profiles):
            _show_validation_error(dialog, f"A profile named {new_name} already exists.")
            continue

        applies_to = []
        if fs_check.get_active():
            applies_to.append("filesystem")
        if vol_check.get_active():
            applies_to.append("volume")
        if not applies_to:
            _show_validation_error(dialog, "Select at least one of filesystem or volume.")
            continue

        properties: dict[str, str] = {}
        for prop, entry in prop_entries.items():
            value = entry.get_text().strip()
            if value:
                properties[prop] = value
        if not properties:
            _show_validation_error(dialog, "At least one property value is required.")
            continue

        notes = notes_buf.get_text(
            notes_buf.get_start_iter(),
            notes_buf.get_end_iter(),
            True,
        )

        description = desc_entry.get_text().strip()
        new_profile = {
            "description": description,
            "applies_to": applies_to,
            "properties": properties,
            "notes": notes,
        }

        if is_edit and not editing_builtin:
            profiles[name] = new_profile
        elif overwrite_name is not None:
            profiles[overwrite_name] = new_profile
        else:
            profiles[new_name] = new_profile
        save_workload_profiles(app.config, profiles)
        dialog.destroy()
        return


def _show_validation_error(parent, message):
    """Show a modal error dialog and block until dismissed."""
    error = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.OK,
        text=message,
    )
    run_dialog(error)
    error.destroy()


# ---------------------------------------------------------------------------
# Apply Profile dialog and execution
# ---------------------------------------------------------------------------


def show_apply_profile_dialog(app, datasets, pool_has_special=False):
    """Show the Apply Profile dialog and return (response, profile_name, profile).

    The picker lists only profiles whose ``applies_to`` includes the first
    dataset's ZFS type. *pool_has_special* gates the small-files warning and
    is supplied by the caller (True when the dataset's pool has a special
    allocation vdev).
    """
    ds_type = datasets[0].get("type", "filesystem") if datasets else "filesystem"
    profiles = {
        name: profile
        for name, profile in get_workload_profiles(app.config).items()
        if ds_type in profile.get("applies_to", [])
    }
    profile_names = list(profiles.keys())
    if not profile_names:
        log_msg(f"WARN: No workload profiles apply to {ds_type} datasets")
        return Gtk.ResponseType.CANCEL, None, None

    first_match = datasets[0].get("profile_match", "custom") if datasets else "custom"
    default_name = None
    for name in profile_names:
        if name == first_match:
            default_name = name
            break
    if default_name is None:
        default_name = profile_names[0]

    dialog = create_dialog(
        "Apply Profile",
        app,
        [
            (Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL),
            (Gtk.STOCK_OK, Gtk.ResponseType.OK),
        ],
        default_response=Gtk.ResponseType.OK,
        size=(700, 500),
    )
    content = dialog.get_content_area()

    warning_label = Gtk.Label()
    warning_label.set_halign(Gtk.Align.START)
    warning_label.set_line_wrap(True)
    warning_label.set_no_show_all(True)
    content.pack_start(warning_label, False, False, 0)

    confirm_check = Gtk.CheckButton(label="I understand and want to apply this profile")
    confirm_check.set_no_show_all(True)
    confirm_check.set_tooltip_text(
        "Required for profiles with a warning: tick to acknowledge it and enable OK"
    )
    content.pack_start(confirm_check, False, False, 0)

    selector_label = Gtk.Label(label="Select a profile:")
    selector_label.set_halign(Gtk.Align.START)
    content.pack_start(selector_label, False, False, 0)

    picker_store = Gtk.ListStore(str, str, str)
    for name in profile_names:
        profile = profiles.get(name, {})
        picker_store.append(
            [name, _profile_applies_to_text(profile), profile.get("description", "")]
        )

    picker_view = Gtk.TreeView(model=picker_store)
    picker_view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    picker_selection = picker_view.get_selection()
    picker_selection.set_mode(Gtk.SelectionMode.SINGLE)
    enable_ctrl_click_deselect(picker_view)

    name_renderer = Gtk.CellRendererText()
    name_renderer.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    name_col = Gtk.TreeViewColumn("Profile", name_renderer, text=0)
    set_column_header_tooltip(
        name_col, "Profile", "Profiles that apply to the selected dataset type"
    )
    configure_treeview_column(name_col, width=150)
    picker_view.append_column(name_col)

    applies_renderer = Gtk.CellRendererText()
    applies_renderer.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    applies_col = Gtk.TreeViewColumn("Applies to", applies_renderer, text=1)
    set_column_header_tooltip(
        applies_col, "Applies to", "Dataset types the profile can be applied to"
    )
    configure_treeview_column(applies_col, width=100)
    picker_view.append_column(applies_col)

    desc_renderer = Gtk.CellRendererText()
    # CellRendererText's wrap-mode property is Pango.WrapMode (Gtk.WrapMode
    # is only for Gtk.TextView); the wrong enum type draws a GLib warning.
    desc_renderer.set_property("wrap-mode", Pango.WrapMode.WORD)
    desc_renderer.set_property("wrap-width", 350)
    desc_col = Gtk.TreeViewColumn("Description", desc_renderer, text=2)
    set_column_header_tooltip(desc_col, "Description", "Free-text summary of the profile")
    configure_treeview_column(desc_col, width=350)
    picker_view.append_column(desc_col)

    # Cells ellipsize and show their full text on hover — except the
    # Description column: its renderer wraps, so the full text is always
    # visible and a tooltip would only repeat it. The column_map's None
    # entry keeps that column tooltip-free.
    attach_cell_tooltips(picker_view, picker_store, column_map=[0, 1, None])

    picker_sw = capped_treeview_scroll(picker_view)
    # Expand so resizing the dialog vertically grows the profile list (and
    # the preview below it) instead of only the preview.
    content.pack_start(picker_sw, True, True, 0)

    def _select_profile_row(name):
        for i, row_name in enumerate(profile_names):
            if row_name == name:
                picker_selection.select_path(i)
                return True
        return False

    if not _select_profile_row(default_name):
        _select_profile_row(profile_names[0])

    preview_label = Gtk.Label(label="Planned commands:")
    preview_label.set_halign(Gtk.Align.START)
    content.pack_start(preview_label, False, False, 0)

    preview_sw = Gtk.ScrolledWindow()
    preview_sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    preview_sw.set_min_content_height(200)
    preview_buf = Gtk.TextBuffer()
    preview_tv = Gtk.TextView(buffer=preview_buf)
    preview_tv.set_editable(False)
    preview_tv.set_cursor_visible(False)
    preview_tv.set_monospace(True)
    preview_sw.add(preview_tv)
    content.pack_start(preview_sw, True, True, 0)

    current_name = default_name

    def _read_selected_name():
        # Gtk.TreeSelection.get_selected() returns (model, iter) in real GTK.
        # Some test mocks return MagicMocks instead; callers fall back to the
        # tracked value in that case.
        model, tree_iter = picker_selection.get_selected()
        if tree_iter is not None:
            value = model.get_value(tree_iter, 0)
            if isinstance(value, str):
                return value
        return None

    def _get_active_profile_name():
        return _read_selected_name() or current_name

    def _update_preview(*_args):
        name = _get_active_profile_name()
        profile = profiles.get(name, {})
        has_warning = profile_has_warning(name, profile, pool_has_special)
        text = warning_text(name, profile, pool_has_special)
        if has_warning and text:
            warning_label.set_text(f"Warning: {text}")
            warning_label.show()
            confirm_check.show()
        else:
            warning_label.hide()
            confirm_check.hide()
            confirm_check.set_active(False)

        lines = []
        repo = app.ctx.zfs_repository
        for ds in datasets:
            ds_name = ds["name"]
            ds_type = ds["type"]
            try:
                live_props = repo.get_properties(ds_name, list(ZFS_GET_PROPERTIES))
            except Exception as exc:  # pragma: no cover - defensive
                lines.append(
                    f"# Could not read properties for {ds_name}: "
                    f"{_user_friendly_property_error(ds_name, exc)}"
                )
                continue
            plan = build_apply_plan(profile, ds_name, ds_type, live_props)
            for entry in plan:
                lines.append(f"# {entry['explanation']}")
            commands = build_zfs_set_commands(plan)
            lines.extend(commands)
            lines.append("")
        preview_buf.set_text("\n".join(lines).rstrip("\n"))

    def _on_selection_changed(*_args):
        nonlocal current_name
        raw = _read_selected_name()
        if isinstance(raw, str):
            current_name = raw
        _update_preview()

    picker_selection.connect("changed", _on_selection_changed)
    _update_preview()

    dialog.show_all()
    while True:
        response = run_dialog(dialog)
        if response != Gtk.ResponseType.OK:
            dialog.destroy()
            return Gtk.ResponseType.CANCEL, None, None
        name = _get_active_profile_name()
        profile = profiles.get(name, {})
        if profile_has_warning(name, profile, pool_has_special) and not confirm_check.get_active():
            continue
        dialog.destroy()
        return Gtk.ResponseType.OK, name, profile


def on_apply_profile(app, datasets, profile, refresh=None):
    """Apply the chosen workload *profile* to *datasets*.

    Builds a per-dataset plan from live properties, acquires one ``zlm``
    write lock per dataset, runs one ``zfs set`` BashStep per planned
    property under the dataset runner, and invokes *refresh* on completion.
    """
    if node_config.is_two_node() and not node_config.is_storage_host():
        log_msg("WARN: Applying profiles is available only on the storage host")
        return

    runner = new_dataset_action_runner(app)
    if runner is None:
        return

    repo = app.ctx.zfs_repository
    all_commands = []
    ds_commands: list[tuple[str, str, list[tuple[str, dict]]]] = []
    for ds in datasets:
        ds_name = ds["name"]
        ds_type = ds["type"]
        try:
            live_props = repo.get_properties(ds_name, list(ZFS_GET_PROPERTIES))
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(
                f"WARN: Could not read properties for {ds_name}: "
                f"{_user_friendly_property_error(ds_name, exc)}"
            )
            continue
        plan = build_apply_plan(profile, ds_name, ds_type, live_props)
        cmd_pairs = zfs_set_commands_with_entries(plan)
        if cmd_pairs:
            all_commands.extend(cmd for cmd, _entry in cmd_pairs)
            ds_commands.append((ds_name, ds_type, cmd_pairs))

    if not all_commands:
        dialog = Gtk.MessageDialog(
            transient_for=app,
            modal=True,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.OK,
            text="No changes to apply",
        )
        dialog.format_secondary_text("All selected datasets already match the chosen profile.")
        run_dialog(dialog)
        dialog.destroy()
        return

    dataset_names = [ds["name"] for ds in datasets]
    try:
        lock_ids = zlm.acquire_multiple("w", dataset_names)
    except RuntimeError as exc:
        log_msg(f"WARN: cannot apply profile to {', '.join(dataset_names)}: {exc}")
        return

    steps = []
    for ds_name, _ds_type, cmd_pairs in ds_commands:
        for cmd, entry in cmd_pairs:
            desc = f"Set {entry['property']}={entry['value']} on {ds_name}"
            steps.append(
                BashStep(
                    ["bash", "-c", cmd],
                    desc,
                    is_rsync=False,
                    fatal=False,
                )
            )

    def _on_complete(cancelled=False, rc=None):
        for lock_id in lock_ids:
            zlm.release(lock_id)
        if cancelled:
            log_msg("INFO: Apply Profile cancelled")
        elif rc:
            log_msg(f"WARN: Apply Profile failed (rc={rc})")
        elif all_commands:
            log_msg(f"INFO: Apply Profile complete: {len(all_commands)} command(s)")
        if refresh is not None:
            refresh()

    runner.operation_detail = (
        f"Apply Profile: {dataset_names[0]}"
        if len(dataset_names) == 1
        else f"Apply Profile: {len(dataset_names)} datasets"
    )
    runner.set_steps(steps)
    if refresh is not None:
        refresh()
    runner.start(on_complete=_on_complete)


# ---------------------------------------------------------------------------
# Schedule profile dialogs (backup / offsite / restore / prune profiles)
# ---------------------------------------------------------------------------


def _profile_pool_refs(tab_type, config_dict):
    """Pool-name references a captured profile config carries, by tab type.

    Pull-style steps (rsync paths) carry no local pool names and are not
    included. Bare pool lists (scrub pools, retention prune pools) work as
    endpoint strings; placeholders pass the managed gate.
    """
    if tab_type == "backup":
        steps = config_dict.get("send_receive_steps", [])
        return [ep for step in steps for ep in (step.get("source"), step.get("dest"))]
    if tab_type == "offsite":
        steps = config_dict.get("steps", [])
        return [ep for step in steps for ep in (step.get("source"), step.get("dest"))]
    if tab_type == "restore":
        return [config_dict.get("source", ""), config_dict.get("dest", "")]
    if tab_type in ("scrub", "retention"):
        key = "pools" if tab_type == "scrub" else "prune_pools"
        return list(config_dict.get(key, []))
    return []


def show_add_profile_dialog(app, tab_type, config_dict, on_success=None, dry_run=False):
    """Show the Add Profile to Schedule dialog and save a profile if confirmed.

    Args:
        dry_run: capture the current Dry Run toggle state in the profile.
    """
    user = get_user()
    prefix = f"{user}-{tab_type}-"

    dlg = create_dialog(
        "Add Profile to Schedule",
        app,
        [(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL), (Gtk.STOCK_OK, Gtk.ResponseType.OK)],
        default_response=Gtk.ResponseType.OK,
    )
    content = dlg.get_content_area()

    prefix_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    prefix_box.pack_start(Gtk.Label(label="Prefix:"), False, False, 0)
    prefix_lbl = Gtk.Label(label=prefix)
    prefix_lbl.set_halign(Gtk.Align.START)
    prefix_lbl.set_selectable(True)
    prefix_box.pack_start(prefix_lbl, False, False, 0)
    content.add(prefix_box)

    name_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    name_box.pack_start(Gtk.Label(label="Name:"), False, False, 0)
    name_entry = Gtk.Entry()
    name_entry.set_width_chars(1)
    name_entry.set_activates_default(True)
    name_entry.set_hexpand(True)
    name_entry.set_tooltip_text(
        f"Short name appended to '{prefix}' — letters, digits, hyphens, and underscores only"
    )
    name_box.pack_start(name_entry, True, True, 0)
    content.add(name_box)

    note = Gtk.Label()
    note.set_markup("<small>Only letters, digits, hyphens, and underscores allowed.</small>")
    note.set_halign(Gtk.Align.START)
    content.add(note)

    # Optional overwrite picker: existing profiles of this tab type, so the
    # user can click a row instead of retyping (and misspelling) a name.
    existing = [p for p in list_profiles() if p.get("tab_type") == tab_type]
    if existing:
        list_label = Gtk.Label(label="Overwrite an existing profile (optional):")
        list_label.set_halign(Gtk.Align.START)
        list_label.set_selectable(True)
        list_label.set_tooltip_text(
            "Click a row to copy its name into the Name field; OK then asks "
            "whether to overwrite that profile"
        )
        content.add(list_label)

        store = Gtk.ListStore(str, str)
        for profile in existing:
            cron = profile.get("cron", {})
            sched = "{} {} {} {} {}".format(
                cron.get("minute", "*"),
                cron.get("hour", "*"),
                cron.get("day", "*"),
                cron.get("month", "*"),
                cron.get("weekday", "*"),
            )
            suffix = profile["profile_name"].removeprefix(prefix)
            store.append([suffix, sched])

        view = Gtk.TreeView(model=store)
        view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
        enable_ctrl_click_deselect(view)

        r0 = Gtk.CellRendererText()
        r0.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
        c0 = Gtk.TreeViewColumn("Profile", r0, text=0)
        set_column_header_tooltip(c0, "Profile", f"Existing {tab_type} profiles")
        configure_treeview_column(c0, width=150)
        view.append_column(c0)

        r1 = Gtk.CellRendererText()
        r1.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
        c1 = Gtk.TreeViewColumn("Schedule", r1, text=1)
        set_column_header_tooltip(c1, "Schedule", "Cron schedule the profile runs on")
        configure_treeview_column(c1, width=150)
        view.append_column(c1)

        # Cells ellipsize; the shared handler shows the full text on hover.
        attach_cell_tooltips(view, store)

        def _on_selection_changed(selection):
            model, tree_iter = selection.get_selected()
            if tree_iter:
                name_entry.set_text(model.get_value(tree_iter, 0))

        view.get_selection().connect("changed", _on_selection_changed)

        scroll = capped_treeview_scroll(view)
        _ensure_treeview_scrolling(view)
        content.add(scroll)

    dlg.show_all()
    response = run_dialog(dlg)
    custom_name = name_entry.get_text().strip()
    dlg.destroy()

    if response != Gtk.ResponseType.OK or not custom_name:
        return

    # Managed-pool scope, save gate: a profile cannot be created or updated
    # while it references a pool that is unregistered or offline.
    if refuse_non_managed_pool_endpoints(
        app, app.ctx, _profile_pool_refs(tab_type, config_dict), "profile save"
    ):
        return

    import re

    # Regex: ^[A-Za-z0-9_-]+$
    # Purpose: Validate that a custom profile name contains only safe filename characters.
    #          Only letters, digits, hyphens, and underscores are allowed.
    # Example: "my-backup_01" -> match
    #          "my backup"    -> no match (contains space)
    if not re.match(r"^[A-Za-z0-9_-]+$", custom_name):
        show_error_dialog(
            app, "Invalid profile name.\nUse only letters, digits, hyphens, and underscores."
        )
        return

    full_name = prefix + custom_name
    if profile_exists(full_name):
        dlg = Gtk.MessageDialog(
            transient_for=app,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=f"Profile '{full_name}' already exists.",
        )
        dlg.format_secondary_text("Overwrite it with the current tab settings?")
        response = run_dialog(dlg)
        dlg.destroy()
        if response != Gtk.ResponseType.YES:
            return
        try:
            profile = update_profile(tab_type, custom_name, config_dict, dry_run=dry_run)
        except ValueError as e:
            show_error_dialog(app, str(e))
            return
    else:
        try:
            profile = create_profile(tab_type, custom_name, config_dict, dry_run=dry_run)
        except ValueError as e:
            show_error_dialog(app, str(e))
            return

    _show_profile_scope_warnings(app, profile)
    if on_success:
        on_success(profile)
    if hasattr(app, "schedule_store"):
        from schedule_page import _refresh_profile_list

        _refresh_profile_list(app)


def _show_profile_scope_warnings(app, profile):
    """Validate the saved profile against others and show warnings."""
    try:
        profiles = list_profiles()
    except Exception:
        return
    names = {p.get("profile_name") for p in profiles}
    if profile.get("profile_name") not in names:
        profiles.append(profile)
    warnings = validate_profiles(profiles)
    profile_name = profile.get("profile_name", "")
    relevant = [w for w in warnings if profile_name in w]
    if relevant:
        show_warning_dialog(app, "Profile scope mismatch detected:\n\n" + "\n\n".join(relevant))


def show_recall_profile_dialog(app, tab_type, on_select):
    """Show a dialog listing profiles of the given tab type."""
    profiles = [p for p in list_profiles() if p.get("tab_type") == tab_type]
    if not profiles:
        show_error_dialog(app, f"No {tab_type} profiles found.")
        return

    dlg = create_dialog(
        "Recall Profile",
        app,
        [(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL), ("Recall", Gtk.ResponseType.OK)],
        default_response=Gtk.ResponseType.OK,
    )
    recall_btn = dlg.get_widget_for_response(Gtk.ResponseType.OK)
    if recall_btn is not None:
        recall_btn.set_tooltip_text(f"Load the selected profile's settings into the {tab_type} tab")
    content = dlg.get_content_area()

    label = Gtk.Label(label=f"Select a {tab_type} profile to load:")
    label.set_halign(Gtk.Align.START)
    content.add(label)

    store = Gtk.ListStore(str, str)
    for profile in profiles:
        cron = profile.get("cron", {})
        sched = "{} {} {} {} {}".format(
            cron.get("minute", "*"),
            cron.get("hour", "*"),
            cron.get("day", "*"),
            cron.get("month", "*"),
            cron.get("weekday", "*"),
        )
        store.append([profile["profile_name"], sched])

    view = Gtk.TreeView(model=store)
    view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    enable_ctrl_click_deselect(view)

    r0 = Gtk.CellRendererText()
    r0.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    c0 = Gtk.TreeViewColumn("Profile", r0, text=0)
    set_column_header_tooltip(c0, "Profile", f"Saved {tab_type} profiles")
    configure_treeview_column(c0, width=150)
    view.append_column(c0)

    r1 = Gtk.CellRendererText()
    r1.set_property("ellipsize", 3)  # Pango.EllipsizeMode.END
    c1 = Gtk.TreeViewColumn("Schedule", r1, text=1)
    set_column_header_tooltip(c1, "Schedule", "Cron schedule the profile runs on")
    configure_treeview_column(c1, width=150)
    view.append_column(c1)

    # Cells ellipsize; the shared handler shows the full text on hover.
    attach_cell_tooltips(view, store)

    scroll = capped_treeview_scroll(view)
    _ensure_treeview_scrolling(view)
    content.add(scroll)

    dlg.show_all()
    response = run_dialog(dlg)

    selected = None
    if response == Gtk.ResponseType.OK:
        sel = view.get_selection()
        model, tree_iter = sel.get_selected()
        if tree_iter:
            profile_name = model.get_value(tree_iter, 0)
            selected = load_profile(profile_name)

    dlg.destroy()

    if selected and on_select:
        on_select(selected)
