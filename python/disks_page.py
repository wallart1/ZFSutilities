"""Disks tab UI — disk inventory and pool topology.

Slow block-device and ZFS calls run in a background thread so the GTK
main thread stays responsive.
"""

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace

import gi
import node_config

gi.require_version("Gtk", "3.0")

from disk_repository import DiskInfo, DiskRepository
from enclosure_inventory import EnclosureInfo, EnclosureInventory
from feature_config import (
    get_enclosures_config,
    get_managed_pool_names,
    save_enclosures_config,
)
from gi.repository import GLib, Gtk, Pango
from gui_helpers import (
    attach_cell_tooltips,
    bold_label,
    capped_treeview_scroll,
    configure_treeview_column,
    create_dialog,
    enable_ctrl_click_deselect,
    handle_editing_key_press,
    run_dialog,
    set_action_tooltip,
    set_column_header_tooltip,
    setup_row_scroll,
    show_error,
)
from logging_config import log_msg
from zfs_repository import TopologyNode, ZfsRepository, valid_rate_limit

# Foreground color used to tint the rows in one pane that correlate with the
# current selection in another: the physical disks backing the selected
# pool or topology node in the Disk Inventory, the devices of the selected
# inventory disk in the Pool Topology, and the member disks plus their
# devices of a selected enclosure in both panes.
POOL_MEMBER_HIGHLIGHT_FG = "#00797A"

# Minimum height of the page content. Keeps the panes usable
# on short windows and drives the page-level vertical scrollbar instead of
# letting the view be squashed by its neighbors.
DISKS_TOPOLOGY_MIN_HEIGHT = 260

# Minimum height of the Enclosures pane. The section holds a handful of rows
# (one per multi-bay enclosure); taller lists scroll inside the pane rather
# than stretching the page.
ENCLOSURES_MIN_HEIGHT = 90

# Disk pane ListStore columns:
#   0 name, 1 by-id, 2 model, 3 serial, 4 size, 5 type,
#   6 logical_sector, 7 physical_sector, 8 transport, 9 enclosure,
#   10 pools, 11 smart_health, 12 health (SSD/NVMe wear %, HDD surface-test
#   status), 13 highlight
(
    COL_D_NAME,
    COL_D_BYID,
    COL_D_MODEL,
    COL_D_SERIAL,
    COL_D_SIZE,
    COL_D_TYPE,
    COL_D_LSEC,
    COL_D_PSEC,
    COL_D_TRANSPORT,
    COL_D_ENCLOSURE,
    COL_D_POOLS,
    COL_D_SMART,
    COL_D_HEALTH,
    COL_D_HIGHLIGHT,
) = range(14)

# Enclosure pane ListStore columns:
#   0 id (not rendered — identifies the config entry), 1 name,
#   2 kind/location, 3 disk count, 4 pools, 5 max rate
(
    COL_E_ID,
    COL_E_NAME,
    COL_E_KIND,
    COL_E_DISKS,
    COL_E_POOLS,
    COL_E_RATE,
) = range(6)

# Enclosure cells edited in place: the name and the rate cap.
_ENCLOSURE_EDITED_COLS = (COL_E_NAME, COL_E_RATE)

# Visible-column positions of those two cells — Name, then Max I/O Rate —
# in Tab order. handle_editing_key_press addresses columns by visible
# position, which differs from the store column here because the id column
# is not rendered.
_ENCLOSURE_EDITABLE_COLUMNS = (0, 4)

# Topology pane TreeStore columns:
#   0 name, 1 type, 2 state, 3 read, 4 write, 5 cksum, 6 ashift,
#   7 highlight
(
    COL_T_NAME,
    COL_T_TYPE,
    COL_T_STATE,
    COL_T_READ,
    COL_T_WRITE,
    COL_T_CKSUM,
    COL_T_ASHIFT,
    COL_T_HIGHLIGHT,
) = range(8)


@dataclass
class DiskInventoryData:
    """Snapshot returned by DiskInventoryCache."""

    disks: list[DiskInfo]
    topologies: dict[str, TopologyNode]
    enclosures: list[EnclosureInfo] = field(default_factory=list)


def enclosure_display_name(enclosure: EnclosureInfo, name: str) -> str:
    """Return the user-assigned enclosure name or a self-describing fallback.

    Unnamed enclosures show their kind and location (e.g. ``usb usb2/2-2``)
    so every surface that names an enclosure stays identifiable without a
    configured name.
    """
    return name.strip() or f"{enclosure.kind} {enclosure.location}"


def _set_combo_active_text(combo: Gtk.ComboBoxText, text: str) -> bool:
    """Select the item whose text matches *text*.

    Returns True if the text was found and selected, False otherwise.
    """
    model = combo.get_model()
    for i, row in enumerate(model):
        if row[0] == text:
            combo.set_active(i)
            return True
    return False


class DiskInventoryCache:
    """Async TTL cache for disk inventory + pool topology.

    `lsblk`, `smartctl`, `zpool status`, and `zdb` can all be slow. This cache
    returns the last known result immediately and refreshes it in a daemon
    thread so the page never blocks on device scans.
    """

    def __init__(
        self,
        disk_repository: DiskRepository,
        zfs_repository: ZfsRepository,
        enclosure_inventory: EnclosureInventory | None = None,
        ttl_seconds: float = 30.0,
    ):
        self.disk_repository = disk_repository
        self.zfs_repository = zfs_repository
        # None means enclosure wiring is absent (tests embed the cache without
        # the Phase 1 module): no discovery, no enclosure fields, empty list.
        self.enclosure_inventory = enclosure_inventory
        self.ttl = ttl_seconds
        self._data = DiskInventoryData(disks=[], topologies={})
        self._last_update = 0.0
        self._lock = threading.Lock()
        self._refreshing = False

    def get(self, callback: Callable[[], None] | None = None) -> DiskInventoryData:
        """Return cached data immediately, refreshing in the background if stale."""
        with self._lock:
            now = time.monotonic()
            fresh = now - self._last_update < self.ttl
            if fresh and not self._refreshing:
                return self._data
            if not self._refreshing:
                self._refreshing = True
                thread = threading.Thread(target=self._refresh, args=(callback,), daemon=True)
                thread.start()
            return self._data

    def invalidate(self) -> None:
        """Force a fresh load on the next get() call."""
        with self._lock:
            self._last_update = 0.0

    def _refresh(self, callback: Callable[[], None] | None) -> None:
        try:
            data = self._load()
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(f"WARN: Error refreshing disk inventory: {exc}")
            with self._lock:
                self._refreshing = False
            if callback is not None:
                callback()
            return

        with self._lock:
            self._data = data
            self._last_update = time.monotonic()
            self._refreshing = False
        if callback is not None:
            callback()

    def _load(self) -> DiskInventoryData:
        inventory = self.disk_repository.disk_inventory()
        disks = list(inventory.disks)

        try:
            pools = self.zfs_repository.list_pools_full()
        except Exception:
            pools = []

        topologies: dict[str, TopologyNode] = {}
        path_to_pools: dict[str, list[str]] = {}

        for pool_row in pools:
            pool_name = pool_row.get("name")
            if not pool_name:
                continue
            try:
                topology = self.zfs_repository.pool_topology(pool_name)
            except Exception:
                topology = None
            if topology is None:
                continue
            try:
                ashift_info = self.zfs_repository.get_ashift(pool_name)
            except Exception:
                ashift_info = None
            topology.ashift = ashift_info.effective if ashift_info else None
            topologies[pool_name] = topology
            self._collect_disk_paths(topology, pool_name, path_to_pools)

        # Pool names sit on the row that is the member: partition rows for
        # pools built on partitions, the disk row only when the disk itself
        # is the member. A partitioned disk is never itself a member, so its
        # row stays pool-less.
        for disk in disks:
            disk.pools = self._pools_for_disk(disk.path, path_to_pools)

        enclosures = self._discover_enclosures()
        if enclosures:
            enclosure_by_member = {
                member: enclosure.id for enclosure in enclosures for member in enclosure.members
            }
            for disk in disks:
                # Partitions follow their parent disk's enclosure; whole disks
                # carry their own membership directly.
                base = (
                    os.path.basename(disk.parent_path)
                    if disk.parent_path is not None
                    else disk.name
                )
                disk.enclosure_id = enclosure_by_member.get(base, "")

        return DiskInventoryData(disks=disks, topologies=topologies, enclosures=enclosures)

    def _discover_enclosures(self) -> list[EnclosureInfo]:
        """Return discovered enclosures, failing open to an empty list.

        A scan hiccup must never blank the disk list: the enclosure section
        empties and the disks lose their enclosure tags until the next
        refresh, matching the fail-open policy of the transfer-time resolver.
        """
        if self.enclosure_inventory is None:
            return []
        try:
            return self.enclosure_inventory.discover()
        except Exception as exc:  # pragma: no cover - defensive
            log_msg(f"WARN: enclosure discovery failed: {exc}")
            return []

    @staticmethod
    def _collect_disk_paths(
        node: TopologyNode,
        pool_name: str,
        path_to_pools: dict[str, list[str]],
    ) -> None:
        """Record leaf disk paths for pool membership lookups."""
        if node.vdev_type == "disk" and node.name:
            path_to_pools.setdefault(node.name, []).append(pool_name)
            try:
                real = os.path.realpath(node.name)
            except OSError:
                real = node.name
            if real != node.name:
                path_to_pools.setdefault(real, []).append(pool_name)
        for child in node.children:
            DiskInventoryCache._collect_disk_paths(child, pool_name, path_to_pools)

    @staticmethod
    def _pools_for_disk(
        path: str,
        path_to_pools: dict[str, list[str]],
    ) -> list[str]:
        """Return sorted pool names for *path* using realpath and basename fallback."""
        try:
            real = os.path.realpath(path)
        except OSError:
            real = path
        pools = set(path_to_pools.get(real, []))
        if not pools:
            base = os.path.basename(path)
            for disk_path, pool_names in path_to_pools.items():
                if os.path.basename(disk_path) == base:
                    pools.update(pool_names)
        return sorted(pools)


def create_disks_page(app):
    """Build and return the full Disks tab widget."""
    app._disks_inventory_cache = DiskInventoryCache(
        app.ctx.disk_repository,
        app.ctx.zfs_repository,
        enclosure_inventory=EnclosureInventory(
            disk_repository=app.ctx.disk_repository,
            zfs_repository=app.ctx.zfs_repository,
        ),
    )
    app._disks_syncing_selection = False
    # An in-place edit of an Enclosures Name or Max I/O Rate cell is open.
    # GTK cancels such an edit when its row changes or is rebuilt, so the
    # pane's repopulation waits for it (see _repopulate_enclosures); the
    # second mark records the rebuild that waited.
    app._disks_enclosure_editing = False
    app._disks_enclosure_repopulate_pending = False

    page_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    page_box.set_margin_start(10)
    page_box.set_margin_end(10)
    page_box.set_margin_top(10)
    page_box.set_margin_bottom(10)

    # --- Page content, top to bottom: Enclosures, Disk Inventory, Pool Topology ---
    inventory_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    # Minimum height keeps the panes usable on short windows and drives the
    # page-level vertical scrollbar instead of letting the content be squashed.
    inventory_box.set_size_request(-1, DISKS_TOPOLOGY_MIN_HEIGHT)
    page_box.pack_start(inventory_box, True, True, 0)

    # --- Enclosures section: USB/eSATA enclosures and their rate caps ---
    enclosures_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    enclosures_box.set_size_request(-1, ENCLOSURES_MIN_HEIGHT)
    inventory_box.pack_start(enclosures_box, False, False, 0)

    enc_title = bold_label("Enclosures")
    enclosures_box.pack_start(enc_title, False, False, 0)

    # Names and rate caps are edited in place, except on a two-node compute
    # host: the settings are made on the storage host, the rule that keeps
    # the Set Max I/O Rate… button disabled there.
    cells_editable = not (node_config.is_two_node() and not node_config.is_storage_host())
    if cells_editable:
        edit_hint = (
            " Click a Name or Max I/O Rate cell to edit it; Enter or Tab "
            "saves the edit and Esc discards it."
        )
        cell_tip = "Click the cell to edit (a second click on a row that is not selected yet)."
    else:
        edit_hint = " Enclosure names and rates are set on the storage host."
        cell_tip = "Enclosure names and rates are set on the storage host."

    enc_desc = Gtk.Label(
        label=(
            "Multi-bay USB and eSATA enclosures discovered on this system. "
            "A max I/O rate caps every paced transfer that touches the "
            "enclosure's disks (backups, archives, clones, restores); when an "
            "activity limit also applies, the lower one wins. Blank means "
            "unlimited. ZFSutilities does not have a way to control the "
            "absolute I/O rate to any device. This section controls only the "
            "rate at which ZFSutilities scripts issue I/Os at the program level." + edit_hint
        )
    )
    enc_desc.set_halign(Gtk.Align.START)
    enc_desc.set_line_wrap(True)
    enclosures_box.pack_start(enc_desc, False, False, 0)

    app.enclosures_store = Gtk.ListStore(str, str, str, str, str, str)
    app.enclosures_view = Gtk.TreeView(model=app.enclosures_store)
    app.enclosures_view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    app.enclosures_view.get_selection().set_mode(Gtk.SelectionMode.SINGLE)
    enable_ctrl_click_deselect(app.enclosures_view)
    app.enclosures_view.get_selection().connect("changed", _on_enclosure_selection_changed, app)

    enclosure_cols = [
        (
            COL_E_NAME,
            "Name",
            190,
            "Enclosure display name (config name or kind/location). " + cell_tip,
        ),
        (COL_E_KIND, "Kind/Location", 150, "Connection kind and where the enclosure sits."),
        (COL_E_DISKS, "Disks", 60, "Number of disks inside."),
        (COL_E_POOLS, "Pools", 170, "Pools with disks inside this enclosure."),
        (
            COL_E_RATE,
            "Max I/O Rate",
            110,
            "Per-enclosure transfer cap for paced operations; 'unlimited' when no cap is set. "
            + cell_tip,
        ),
    ]
    for visible_idx, (col_idx, title_text, width, header_tip) in enumerate(enclosure_cols):
        renderer = Gtk.CellRendererText()
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        editable = cells_editable and col_idx in _ENCLOSURE_EDITED_COLS
        renderer.set_property("editable", editable)
        col = Gtk.TreeViewColumn(title_text, renderer, text=col_idx)
        configure_treeview_column(col, width=width)
        set_column_header_tooltip(col, title_text, header_tip)
        app.enclosures_view.append_column(col)
        if editable:
            renderer.connect(
                "editing-started", _on_enclosure_editing_started, app, col_idx, visible_idx
            )
            renderer.connect("edited", _on_enclosure_edited, app, col_idx)
            renderer.connect("editing-canceled", _on_enclosure_editing_canceled, app)

    # The Copy menu skips the unrendered id column too.
    app.enable_treeview_copy(app.enclosures_view, offset=1)
    # Cells ellipsize; the shared handler shows the full text on hover.
    # Offset 1: the unrendered id column precedes the visible ones.
    attach_cell_tooltips(app.enclosures_view, app.enclosures_store, 1)

    enclosures_scrolled = capped_treeview_scroll(app.enclosures_view)
    setup_row_scroll(enclosures_scrolled, app.enclosures_view)
    enclosures_box.pack_start(enclosures_scrolled, False, False, 0)

    inventory_box.pack_start(Gtk.Separator(), False, False, 0)

    title = bold_label("Disk Inventory")
    inventory_box.pack_start(title, False, False, 0)

    desc = Gtk.Label(
        label="Physical block devices and partitions detected on this system "
        "and their pool membership."
    )
    desc.set_halign(Gtk.Align.START)
    desc.set_line_wrap(True)
    inventory_box.pack_start(desc, False, False, 0)

    inventory_box.pack_start(Gtk.Separator(), False, False, 0)

    app.disks_store = Gtk.ListStore(
        str, str, str, str, str, str, str, str, str, str, str, str, str, bool
    )
    app.disks_view = Gtk.TreeView(model=app.disks_store)
    app.disks_view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    app.disks_view.get_selection().set_mode(Gtk.SelectionMode.SINGLE)
    enable_ctrl_click_deselect(app.disks_view)
    app.disks_view.get_selection().connect("changed", _on_disk_selection_changed, app)

    disk_cols = [
        (COL_D_NAME, "Name", 160, "Device name the OS assigned the disk (sdX, nvmeXnY)."),
        (COL_D_BYID, "by-id", 160, "Stable by-id name; the identity ZFS and the tools key on."),
        (COL_D_MODEL, "Model", 130, "Vendor model string."),
        (COL_D_SERIAL, "Serial", 130, "Serial number."),
        (COL_D_SIZE, "Size", 70, "Capacity."),
        (
            COL_D_TYPE,
            "Type",
            60,
            "HDD, SSD, NVMe, or part (a partition of another disk).",
        ),
        (COL_D_LSEC, "Log-sec", 60, "Logical sector size in bytes."),
        (COL_D_PSEC, "Phy-sec", 60, "Physical sector size in bytes."),
        (COL_D_TRANSPORT, "Transport", 80, "How the disk is attached (sata, usb, nvme, ...)."),
        (
            COL_D_ENCLOSURE,
            "Enclosure",
            130,
            (
                "Enclosure the disk sits in, when one was discovered; "
                "internal disks show a blank cell."
            ),
        ),
        (
            COL_D_POOLS,
            "Pools",
            100,
            (
                "Pool(s) this row itself belongs to. A disk with partitions "
                "is never itself a member — its partition rows carry the "
                "pool names."
            ),
        ),
        (
            COL_D_SMART,
            "SMART",
            60,
            (
                "SMART overall-health verdict, or '-' when unavailable. Physical devices only — "
                "partitions show a blank cell."
            ),
        ),
        (
            COL_D_HEALTH,
            "Wear/Test",
            110,
            (
                "SSD/NVMe: wear percentage from SMART data. HDD: surface "
                "self-test status (percent and ETA while running, then "
                "Passed/Failed/Aborted/Canceled). Select an HDD and use "
                "Surface Test… to start one. Physical devices only — "
                "partitions show a blank cell."
            ),
        ),
    ]
    for col_idx, title_text, width, header_tip in disk_cols:
        renderer = Gtk.CellRendererText()
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        col = Gtk.TreeViewColumn(title_text, renderer, text=col_idx)
        col.set_cell_data_func(renderer, _disk_cell_highlight_func)
        configure_treeview_column(col, width=width)
        set_column_header_tooltip(col, title_text, header_tip)
        app.disks_view.append_column(col)

    app.enable_treeview_copy(app.disks_view)
    # Cells ellipsize; the shared handler shows the full text on hover.
    attach_cell_tooltips(app.disks_view, app.disks_store)

    disks_scrolled = capped_treeview_scroll(app.disks_view)
    setup_row_scroll(disks_scrolled, app.disks_view)
    # Non-expanding: the table is only as tall as its rows (up to the
    # 20-row cap).
    inventory_box.pack_start(disks_scrolled, False, False, 0)

    inventory_box.pack_start(Gtk.Separator(), False, False, 0)

    topo_title = bold_label("Pool Topology")
    inventory_box.pack_start(topo_title, False, False, 0)

    # --- Pool selector: marks the selected pool inside the topology section ---
    controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    controls.set_halign(Gtk.Align.START)
    app._disks_pool_selector = Gtk.ComboBoxText()
    app._disks_pool_selector.set_tooltip_text(
        "Pick the pool this pane shows; its members highlight in the table above."
    )
    app._disks_pool_selector.connect("changed", _on_pool_selector_changed, app)
    controls.pack_start(app._disks_pool_selector, False, False, 0)

    hint = Gtk.Label(label="Selected pool — pool actions and disk highlights follow it")
    hint.set_halign(Gtk.Align.START)
    controls.pack_start(hint, False, False, 0)
    inventory_box.pack_start(controls, False, False, 0)

    app.disks_topology_store = Gtk.TreeStore(str, str, str, str, str, str, str, bool)
    app.disks_topology_view = Gtk.TreeView(model=app.disks_topology_store)
    app.disks_topology_view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    app.disks_topology_view.get_selection().set_mode(Gtk.SelectionMode.SINGLE)
    enable_ctrl_click_deselect(app.disks_topology_view)
    app.disks_topology_view.get_selection().connect("changed", _on_topology_selection_changed, app)

    topo_cols = [
        (COL_T_NAME, "Name", 250, "Pool, vdev, or member name; children indent under parents."),
        (COL_T_TYPE, "Type", 80, "Vdev type (mirror, raidz1, raidz2, disk, ...)."),
        (COL_T_STATE, "State", 80, "Vdev state (ONLINE, DEGRADED, OFFLINE, ...)."),
        (COL_T_READ, "Read", 60, "Read I/O errors reported by zpool status."),
        (COL_T_WRITE, "Write", 60, "Write I/O errors reported by zpool status."),
        (COL_T_CKSUM, "Cksum", 60, "Checksum errors reported by zpool status."),
        (
            COL_T_ASHIFT,
            "Blocksize",
            150,
            (
                "Pool row: the pool's ashift-based blocksize, e.g. 4096 bytes "
                "(ashift 12); device rows: that disk's physical sector size; "
                "'-' otherwise."
            ),
        ),
    ]
    for col_idx, title_text, width, header_tip in topo_cols:
        renderer = Gtk.CellRendererText()
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        col = Gtk.TreeViewColumn(title_text, renderer, text=col_idx)
        col.set_cell_data_func(renderer, _topology_cell_highlight_func)
        configure_treeview_column(col, width=width)
        set_column_header_tooltip(col, title_text, header_tip)
        app.disks_topology_view.append_column(col)

    app.enable_treeview_copy(app.disks_topology_view)
    # Cells ellipsize; the shared handler shows the full text on hover.
    attach_cell_tooltips(app.disks_topology_view, app.disks_topology_store)

    topo_scrolled = capped_treeview_scroll(app.disks_topology_view)
    setup_row_scroll(topo_scrolled, app.disks_topology_view)
    inventory_box.pack_start(topo_scrolled, False, False, 0)

    refresh_disks_page(app)

    # Wrap the page so the whole tab scrolls vertically on short windows
    # instead of squashing the stacked panes.
    scrolled = Gtk.ScrolledWindow()
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scrolled.add(page_box)
    # NATURAL vscroll policy: the section tables' capped windows have
    # tiny minimums, and the default MINIMUM policy would crush them at
    # short window heights (the dashboard page's pattern).
    viewport = scrolled.get_child()
    if viewport is not None and hasattr(viewport, "set_vscroll_policy"):
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
    return scrolled


def _make_disks_refresh_callback(app):
    """Return a cache callback that refreshes the page only when it is visible."""

    def _callback():
        GLib.idle_add(_refresh_disks_page_if_visible, app)

    return _callback


def _refresh_disks_page_if_visible(app):
    """Refresh the Disks tab if it is the currently visible stack child."""
    if getattr(app.stack, "get_visible_child_name", lambda: None)() == "disks":
        refresh_disks_page(app)
    return False


def managed_display_pool_names(app, data):
    """Managed pool names for Disks-page display and pickers (registered AND online).

    The inventory cache keeps FULL pool membership — wipe safety and the
    importable checks depend on it — so the registry scope applies only to
    what is displayed and offered, never to the underlying data. Shared by
    the growth/migration dialogs for their pool pickers.
    """
    return set(get_managed_pool_names(app.config, data.topologies.keys()))


def refresh_disks_page(app):
    """Clear and repopulate the disk inventory, topology, and dataset views."""
    disks_view = app.disks_view
    selector = app._disks_pool_selector

    # Remember current selection
    selection = disks_view.get_selection()
    model, pathlist = selection.get_selected_rows()
    selected_path = None
    if pathlist:
        tree_iter = model.get_iter(pathlist[0])
        selected_path = model.get_value(tree_iter, COL_D_NAME)

    selected_pool = selector.get_active_text()
    had_choices = len(selector.get_model()) > 0

    data = app._disks_inventory_cache.get(callback=_make_disks_refresh_callback(app))

    from disk_surface_test import load_surface_test_state, surface_cell_text

    surface_state = load_surface_test_state()

    # Enclosure column: the display name (config name or kind/location
    # fallback); internal disks show a blank cell.
    enclosure_entries = get_enclosures_config(app.config)
    enclosure_names = {
        enclosure.id: enclosure_display_name(
            enclosure, enclosure_entries.get(enclosure.id, {}).get("name", "")
        )
        for enclosure in data.enclosures
    }

    # Repopulate disk inventory. The Pools cell lists managed pools only —
    # membership in unregistered pools stays in the inventory data (wipe
    # safety) but never on screen; the Pool Registry shows those pools.
    display_pools = managed_display_pool_names(app, data)
    app.disks_store.clear()
    for disk in data.disks:
        if disk.parent_path is not None:
            # Wear and surface-test progress pertain to the physical device,
            # never to a partition: partition rows show a blank cell.
            health_text = ""
        elif disk.wear_percent is not None:
            health_text = f"{disk.wear_percent}%"
        else:
            health_text = surface_cell_text(surface_state["tests"].get(disk.path))
        app.disks_store.append(
            [
                disk.path,
                disk.by_id,
                disk.model,
                disk.serial,
                disk.size_human,
                disk.disk_type,
                str(disk.logical_sector) if disk.logical_sector is not None else "-",
                str(disk.physical_sector) if disk.physical_sector is not None else "-",
                disk.transport,
                enclosure_names.get(disk.enclosure_id, ""),
                ", ".join(p for p in disk.pools if p in display_pools),
                disk.smart_health,
                health_text,
                False,
            ]
        )

    # Rebuild pool selector (managed pools only)
    pool_names = sorted(display_pools)
    selector.remove_all()
    for pool_name in pool_names:
        selector.append_text(pool_name)
    if selected_pool in pool_names:
        _set_combo_active_text(selector, selected_pool)
    elif selected_pool is None and had_choices:
        # The selector was deliberately cleared (a disk outside every pool is
        # selected); keep it cleared instead of snapping back to the first
        # pool on every background refresh.
        pass
    elif pool_names:
        selector.set_active(0)

    # Repopulate the all-pools topology view
    _repopulate_topology(app)

    # Restore disk selection
    if selected_path:
        it = app.disks_store.get_iter_first()
        while it:
            if app.disks_store.get_value(it, COL_D_NAME) == selected_path:
                path = app.disks_store.get_path(it)
                disks_view.get_selection().select_path(path)
                break
            it = app.disks_store.iter_next(it)

    # Repopulate the enclosures section
    _repopulate_enclosures(app)

    update_disks_button_sensitivity(app)


def _repopulate_enclosures(app):
    """Refill the Enclosures section from cached discovery plus config.

    Discovery data comes from the inventory cache (same TTL refresh as the
    disk list); names and current max rates come from the enclosures config
    section, so a name or rate saved through the dialog or edited in place
    shows up on the next repopulation without waiting for a device rescan.
    The Pools column lists managed pools only; unregistered pools appear
    solely in the Pool Registry (Pools tab).

    An open in-place edit defers the refill: GTK cancels an edit whose row
    changes or goes away, so the refill runs once the edit ends (see
    _end_enclosure_edit).
    """
    store = app.enclosures_store

    # "is True": a MagicMock app answers the getattr with a truthy mock.
    if getattr(app, "_disks_enclosure_editing", False) is True:
        app._disks_enclosure_repopulate_pending = True
        return

    # Selection capture mirrors _sync_topology_highlight_from_inventory: a
    # view that answers anything other than a (model, paths) tuple simply
    # has no selection to preserve.
    selected_id = None
    focused_column = None
    view = getattr(app, "enclosures_view", None)
    if view is not None:
        selection = view.get_selection()
        rows = selection.get_selected_rows()
        if isinstance(rows, tuple) and len(rows) == 2 and rows[1]:
            model, pathlist = rows
            try:
                tree_iter = model.get_iter(pathlist[0])
                selected_id = model.get_value(tree_iter, COL_E_ID)
            except (IndexError, TypeError, ValueError):
                selected_id = None
        if hasattr(view, "get_cursor"):
            # The column the keyboard works in; the refill must not clear it.
            focused_column = view.get_cursor()[1]

    store.clear()
    data = app._disks_inventory_cache.get()
    entries = get_enclosures_config(app.config)
    display_pools = managed_display_pool_names(app, data)
    for enclosure in data.enclosures:
        entry = entries.get(enclosure.id) or {}
        store.append(
            [
                enclosure.id,
                enclosure_display_name(enclosure, entry.get("name", "")),
                f"{enclosure.kind} {enclosure.location}",
                str(len(enclosure.members)),
                ", ".join(p for p in enclosure.pools if p in display_pools),
                entry.get("max_rate", "") or "unlimited",
            ]
        )

    # Restore the enclosure selection so a background refresh does not
    # desensitize the Set Max I/O Rate… button mid-choice. The keyboard
    # cursor moves with it, column included (set_cursor selects the row
    # too): GTK opens the in-place editor on the first click only for the
    # cursor row.
    if selected_id and view is not None:
        it = store.get_iter_first()
        while it:
            if store.get_value(it, COL_E_ID) == selected_id:
                path = store.get_path(it)
                if hasattr(view, "set_cursor"):
                    view.set_cursor(path, focused_column, False)
                else:
                    view.get_selection().select_path(path)
                break
            it = store.iter_next(it)


def on_disks_refresh(app):
    """Invalidate the disk inventory cache and refresh the page."""
    app._disks_inventory_cache.invalidate()
    refresh_disks_page(app)
    log_msg("VERB: Disks refreshed")


def on_disks_manage_pool_profiles(app):
    """Open the pool profile manager."""
    from pool_profile_dialogs import show_manage_pool_profiles_dialog

    show_manage_pool_profiles_dialog(app)


def refresh_surface_test_status(app):
    """Poll running surface tests and update the inventory cells in place.

    Runs on a timer while the Disks tab is visible (and once on tab switch).
    Tests live in the drive firmware, so this also picks up tests started
    before a GUI restart and finalizes those that finished while it was down.
    """
    from datetime import datetime

    from disk_surface_test import (
        load_surface_test_state,
        save_surface_test_state,
        surface_cell_text,
        update_entries_from_polls,
    )

    store = getattr(app, "disks_store", None)
    if store is None:
        return
    state = load_surface_test_state()
    repo = app.ctx.disk_repository
    changed = update_entries_from_polls(state, repo.poll_self_test, datetime.now().astimezone())
    if changed:
        save_surface_test_state(state)
    it = store.get_iter_first()
    while it:
        path = store.get_value(it, COL_D_NAME)
        if path in state["tests"]:
            store.set_value(it, COL_D_HEALTH, surface_cell_text(state["tests"].get(path)))
        it = store.iter_next(it)


def on_disks_surface_test(app):
    """Surface Test action: start (fast/slow/conveyance) or cancel a test on the selected HDD."""
    from disk_surface_test import (
        cancel_surface_test,
        load_surface_test_state,
        show_surface_test_dialog,
        start_surface_test,
    )

    selection = app.disks_view.get_selection()
    model, pathlist = selection.get_selected_rows()
    if len(pathlist) != 1:
        return
    tree_iter = model.get_iter(pathlist[0])
    if model.get_value(tree_iter, COL_D_TYPE) != "HDD":
        return
    disk_path = model.get_value(tree_iter, COL_D_NAME)
    disk = SimpleNamespace(
        path=disk_path,
        model=model.get_value(tree_iter, COL_D_MODEL),
    )
    entry = load_surface_test_state()["tests"].get(disk_path)
    action = show_surface_test_dialog(app, disk, entry, app.ctx.disk_repository)
    if action in ("short", "long", "conveyance"):
        start_surface_test(app, disk, action)
    elif action == "abort":
        cancel_surface_test(app, disk_path)
    refresh_surface_test_status(app)


def _deselect_other_views(app, current_view) -> None:
    """Clear the selection of every Disks-page treeview except *current_view*.

    The page keeps at most one selected row: choosing a row anywhere drops
    the selections in the other two panes. The sync guard keeps the
    programmatic unselect-all from re-entering the changed handlers, so the
    deselected panes never fight the active handler's tints.
    """
    app._disks_syncing_selection = True
    try:
        for view in (app.disks_view, app.enclosures_view, app.disks_topology_view):
            if view is not current_view:
                view.get_selection().unselect_all()
    finally:
        app._disks_syncing_selection = False


def _on_enclosure_selection_changed(selection, app):
    """An Enclosures selection tints its disks across the page's other panes.

    Selecting an enclosure clears the rows selected in the Disk Inventory
    and Pool Topology, tints the enclosure's member disks in the inventory
    and every topology device residing on them, and expands the pools
    holding tinted devices. The pool selector stays where the user put it;
    an emptied selection restores the pool-selector baseline.
    """
    if getattr(app, "_disks_syncing_selection", False):
        return
    enclosure_id = _selected_enclosure_id(app)
    if enclosure_id:
        _deselect_other_views(app, app.enclosures_view)
        _highlight_enclosure_disks(app, enclosure_id)
    else:
        _clear_topology_highlights(app)
        _highlight_pool_disks(app, app._disks_pool_selector.get_active_text())
    _apply_topology_expansion(app)
    update_disks_button_sensitivity(app)


def _selected_enclosure_id(app) -> str:
    """Return the id of the single selected Enclosures row, or an empty string."""
    view = getattr(app, "enclosures_view", None)
    if view is None:
        return ""
    selection = view.get_selection()
    rows = selection.get_selected_rows()
    if not isinstance(rows, tuple) or len(rows) != 2 or not rows[1]:
        return ""
    model, pathlist = rows
    try:
        tree_iter = model.get_iter(pathlist[0])
        enclosure_id = model.get_value(tree_iter, COL_E_ID)
    except (IndexError, TypeError, ValueError):
        return ""
    return enclosure_id if isinstance(enclosure_id, str) else ""


# Rate-field syntax shown in the Set Max I/O Rate dialog (and its tooltip).
# Mirrors lib/pace_stream.py: bare digits are bytes per second; suffixes are
# 1024-based, so 100m = 100 MiB/s (not 100 million bytes/s).
_ENCLOSURE_RATE_SYNTAX = (
    "Rate syntax: digits mean bytes per second (100 = 100 bytes/s); an "
    "optional suffix k, m, g, t, p or e (case-insensitive; i and b also "
    "accepted) multiplies by 1024-based units — 100m = 100 MiB/s, "
    "64KiB = 64 KiB/s. A rate of zero is refused; leave blank for unlimited."
)

# Wrap width (characters) for the dialog's wrapping labels; keeps the dialog
# narrow whatever the text length (mirrors disk_surface_test's cap).
_RATE_DIALOG_MAX_WIDTH_CHARS = 56


def _enclosure_rate_problem(text: str) -> str | None:
    """Refusal line when *text* is not a valid pacer rate; None when valid.

    Accepts exactly the grammar lib/pace_stream.py enforces (digits plus an
    optional k/m/g/t/p/e multiplier with optional i and b, case-insensitive,
    1024-based) so the dialog never refuses a value the transfer-side
    resolver would happily pace. An empty string is valid (unlimited); a
    zero-valued rate (0, 00k, 0MiB) is refused — the pacer divides by the
    rate, so zero cannot be paced.
    """
    if not text:
        return None
    # Zero check first: valid_rate_limit refuses zero too, but zero deserves
    # its own line. Swapping the digits for 1 tests whether the value would
    # be grammar but for its zero — "0k" is a zero rate, "0x5" is garbage.
    digits = text[: len(text) - len(text.lstrip("0123456789"))]
    if digits and int(digits) == 0 and valid_rate_limit(f"1{text[len(digits) :]}"):
        return (
            f"max I/O rate '{text}' is zero — use a value greater than "
            "zero, or leave it blank for unlimited"
        )
    if not valid_rate_limit(text):
        return (
            f"invalid max I/O rate '{text}' — use digits with an optional "
            "k/m/g/t/p/e suffix (i and b also accepted, for example 100m "
            "or 64KiB), or leave it blank for unlimited"
        )
    return None


# Field help shared by the Set Max I/O Rate dialog's entries and the in-place
# editors of the Enclosures pane's Name and Max I/O Rate cells.
_ENCLOSURE_NAME_FIELD_TIP = (
    "Friendly label for this enclosure shown next to its disks; blank keeps the generated name"
)
_ENCLOSURE_RATE_FIELD_TIP = (
    "Cap on this enclosure's total disk I/O: digits are bytes per second "
    "(100 = 100 bytes/s); an optional k/m/g/t/p/e suffix (i and b also "
    "accepted, 1024-based) scales it — 100m = 100 MiB/s, 64KiB = 64 KiB/s; "
    "zero is refused; blank means unlimited"
)


def _show_enclosure_rate_dialog(app, enclosure: EnclosureInfo, entry: dict):
    """Run the Set Max I/O Rate dialog for *enclosure*.

    *entry* is the enclosure's current config entry ({name, max_rate}).
    Returns (name, max_rate) when saved, None when canceled. An invalid
    rate keeps the dialog open with the refusal line shown.
    """
    parent = getattr(app, "window", None)
    dialog = create_dialog(
        f"Enclosure {enclosure_display_name(enclosure, entry.get('name', ''))}",
        parent,
        [("Cancel", Gtk.ResponseType.CANCEL), ("Save", Gtk.ResponseType.OK)],
        default_response=Gtk.ResponseType.OK,
        size=(560, -1),
    )
    save_btn = dialog.get_widget_for_response(Gtk.ResponseType.OK)
    if save_btn is not None:
        save_btn.set_tooltip_text(
            "Store this enclosure name and rate cap in the saved configuration"
        )
    content = dialog.get_content_area()

    pools_text = ", ".join(enclosure.pools) if enclosure.pools else "no pools"
    caption = Gtk.Label(
        label=(
            f"{enclosure.kind} at {enclosure.location} — "
            f"{len(enclosure.members)} disks, pools: {pools_text}"
        )
    )
    caption.set_halign(Gtk.Align.START)
    caption.set_line_wrap(True)
    caption.set_max_width_chars(_RATE_DIALOG_MAX_WIDTH_CHARS)
    content.pack_start(caption, False, False, 0)

    name_label = Gtk.Label(label="Enclosure name (shown in the disk list)")
    name_label.set_halign(Gtk.Align.START)
    content.pack_start(name_label, False, False, 0)
    name_entry = Gtk.Entry()
    name_entry.set_text(entry.get("name", ""))
    name_entry.set_placeholder_text(f"e.g. {enclosure.kind}-enclosure")
    name_entry.set_tooltip_text(_ENCLOSURE_NAME_FIELD_TIP)
    content.pack_start(name_entry, False, False, 0)

    rate_label = Gtk.Label(label="Max I/O rate (blank = unlimited)")
    rate_label.set_halign(Gtk.Align.START)
    content.pack_start(rate_label, False, False, 0)
    rate_entry = Gtk.Entry()
    rate_entry.set_text(entry.get("max_rate", ""))
    rate_entry.set_placeholder_text("e.g. 100m")
    rate_entry.set_tooltip_text(_ENCLOSURE_RATE_FIELD_TIP)
    content.pack_start(rate_entry, False, False, 0)

    syntax_label = Gtk.Label(label=_ENCLOSURE_RATE_SYNTAX)
    syntax_label.set_halign(Gtk.Align.START)
    syntax_label.set_line_wrap(True)
    syntax_label.set_max_width_chars(_RATE_DIALOG_MAX_WIDTH_CHARS)
    content.pack_start(syntax_label, False, False, 0)

    problem_label = Gtk.Label(label="")
    problem_label.set_halign(Gtk.Align.START)
    problem_label.set_line_wrap(True)
    problem_label.set_max_width_chars(_RATE_DIALOG_MAX_WIDTH_CHARS)
    content.pack_start(problem_label, False, False, 0)

    while True:
        dialog.show_all()
        response = run_dialog(dialog)
        if response != Gtk.ResponseType.OK:
            dialog.destroy()
            return None
        name = name_entry.get_text().strip()
        rate = rate_entry.get_text().strip()
        problem = _enclosure_rate_problem(rate)
        if problem is None:
            dialog.destroy()
            return name, rate
        problem_label.set_text(problem)


def on_disks_set_enclosure_rate(app):
    """Set Max I/O Rate… action: name and rate cap for the selected enclosure."""
    enclosure_id = _selected_enclosure_id(app)
    if not enclosure_id:
        return
    enclosure = next(
        (e for e in app._disks_inventory_cache.get().enclosures if e.id == enclosure_id),
        None,
    )
    if enclosure is None:
        return

    entries = get_enclosures_config(app.config)
    entry = entries.setdefault(enclosure_id, {})
    result = _show_enclosure_rate_dialog(app, enclosure, entry)
    if result is None:
        return
    name, rate = result
    entry["name"] = name
    entry["max_rate"] = rate
    save_enclosures_config(app.config, entries)
    log_msg(
        f"VERB: enclosure {enclosure_display_name(enclosure, name)} "
        f"max I/O rate set to {rate or 'unlimited'}"
    )
    refresh_disks_page(app)


def _on_enclosure_editing_started(renderer, editable, path, app, store_col, visible_col):
    """Begin an in-place edit of a Name or Max I/O Rate cell ("editing-started").

    The cells show display text — a generated name, ``unlimited`` — so the
    editor is reloaded with the SAVED value instead: committing an editor
    nobody typed in then changes nothing, and the placeholder names what a
    blank entry means. The pane is marked as editing for the whole life of
    the edit (a page refresh must not rebuild the table under the editor —
    GTK cancels an edit whose row changes or goes away), and Tab / Shift+Tab
    move on to the other editable cell through the shared key handler.
    """
    app._disks_enclosure_editing = True
    store = app.enclosures_store
    tree_iter = store.get_iter_from_string(path)
    entry = get_enclosures_config(app.config).get(store.get_value(tree_iter, COL_E_ID)) or {}
    if store_col == COL_E_NAME:
        generated_name = store.get_value(tree_iter, COL_E_KIND)
        editable.set_text(entry.get("name", ""))
        editable.set_placeholder_text(generated_name if isinstance(generated_name, str) else "")
        editable.set_tooltip_text(_ENCLOSURE_NAME_FIELD_TIP)
    else:
        editable.set_text(entry.get("max_rate", ""))
        editable.set_placeholder_text("unlimited")
        editable.set_tooltip_text(_ENCLOSURE_RATE_FIELD_TIP)
    editable.select_region(0, -1)
    editable.connect(
        "key-press-event",
        handle_editing_key_press,
        app.enclosures_view,
        path,
        visible_col,
        list(_ENCLOSURE_EDITABLE_COLUMNS),
    )


def _end_enclosure_edit(app) -> None:
    """Mark the in-place edit finished; a rebuild that waited for it follows from an idle.

    Nothing may rebuild the Enclosures table inside an edit's own end
    signal. A click elsewhere in the table commits the edit from GTK's
    button-press handler, and rows rebuilt under that handler leave the
    click's own selection dead (GTK 3.24). The idle runs after the edit's
    teardown; should another editor be open by then, _repopulate_enclosures
    defers the rebuild again.
    """
    app._disks_enclosure_editing = False
    if getattr(app, "_disks_enclosure_repopulate_pending", False) is True:
        app._disks_enclosure_repopulate_pending = False
        GLib.idle_add(_repopulate_enclosures, app)


def _on_enclosure_edited(renderer, path, new_text, app, store_col):
    """Commit an edit of a Name or Max I/O Rate cell ("edited").

    GTK emits this for every commit — Enter, Tab, a click elsewhere in the
    table — including an editor nobody typed in, and never writes the store
    itself. The setting is saved only when the value really changed; an
    edit that changes nothing leaves the configuration as it was, so no
    entry is created for an enclosure that has none. A rate the pacer
    grammar refuses is left unsaved and reported through the standard
    error dialog; the cell keeps showing its current value.
    """
    store = app.enclosures_store
    tree_iter = store.get_iter_from_string(path)
    if tree_iter is None:
        _end_enclosure_edit(app)
        return
    enclosure_id = store.get_value(tree_iter, COL_E_ID)
    kind_location = store.get_value(tree_iter, COL_E_KIND)
    display_name = store.get_value(tree_iter, COL_E_NAME)
    # First, so nothing below is taken for work that must wait for the edit.
    _end_enclosure_edit(app)

    entries = get_enclosures_config(app.config)
    entry = entries.get(enclosure_id, {})
    value = new_text.strip()

    if store_col == COL_E_RATE:
        problem = _enclosure_rate_problem(value)
        if problem is not None:
            # One idle later the editor is fully gone; the dialog then opens
            # over the page instead of inside the edit's own teardown.
            GLib.idle_add(
                show_error, app, f"Enclosure {display_name}: max I/O rate not saved.\n\n{problem}"
            )
            return
        if value == entry.get("max_rate", ""):
            return
        # The entry is created only now, by the edit that has something to
        # save; the reads above work on an enclosure without an entry.
        entries.setdefault(enclosure_id, {})["max_rate"] = value
        display = value or "unlimited"
        log_msg(f"VERB: enclosure {display_name} max I/O rate set to {display}")
    else:
        if value == entry.get("name", ""):
            return
        entries.setdefault(enclosure_id, {})["name"] = value
        display = value or kind_location
        if value:
            log_msg(f"VERB: enclosure {kind_location} named '{value}'")
        else:
            log_msg(f"VERB: enclosure {kind_location} name cleared")
    save_enclosures_config(app.config, entries)
    # The committed cell shows its new value at once — the store write every
    # in-place edit makes, which GTK's own edit teardown expects. The page
    # refresh (the disk inventory's Enclosure column follows a new name)
    # runs from an idle instead: GTK is still handling the click or key that
    # committed the edit, and a table rebuilt under its button-press handler
    # swallows the click (see _end_enclosure_edit).
    store.set_value(tree_iter, store_col, display)
    GLib.idle_add(refresh_disks_page, app)


def _on_enclosure_editing_canceled(renderer, app):
    """Discard an in-place edit ("editing-canceled").

    Esc discards it, and so does GTK itself whenever the editor loses focus
    or its row changes; nothing of the edit reaches the configuration.
    """
    _end_enclosure_edit(app)


def _on_disk_selection_changed(selection, app):
    """When a disk/partition is selected, tint its devices across all pools.

    The selection clears the rows selected in the Enclosures and Pool
    Topology panes (one selection per page), and the pool selector follows
    the disk's pool. The topology pane never selects a node: the devices
    residing on the selected disk are tinted teal instead (see
    _sync_topology_highlight_from_inventory). A disk or partition that
    belongs to no pool clears the topology pane instead — tints, pool
    selector, and expansion all reset so nothing stale from the previously
    shown state stays on screen.
    """
    if getattr(app, "_disks_syncing_selection", False):
        return
    model, pathlist = selection.get_selected_rows()
    selector = app._disks_pool_selector
    if pathlist:
        _deselect_other_views(app, app.disks_view)
        tree_iter = model.get_iter(pathlist[0])
        pools_str = model.get_value(tree_iter, COL_D_POOLS)
        if pools_str:
            first_pool = pools_str.split(", ")[0]
            if selector.get_active_text() != first_pool:
                _set_combo_active_text(selector, first_pool)
            _sync_topology_highlight_from_inventory(app)
        else:
            _clear_topology_highlights(app)
            if selector.get_active() != -1:
                selector.set_active(-1)
    else:
        _clear_topology_highlights(app)
    _apply_topology_expansion(app)
    update_disks_button_sensitivity(app)


def _on_topology_selection_changed(selection, app):
    """When a topology node is selected, highlight its devices in the inventory.

    A device node highlights that device, a vdev node highlights every device
    in the vdev, and the pool node highlights every device in the pool. Every
    member tints the row that is the member, kind for kind — a partition
    device its partition row, a whole-disk device its disk row. The selection
    clears the rows selected in the Disk Inventory and Enclosures panes (one
    selection per page), the pool selector follows the pool containing the
    selection, and an empty selection (or a node with no devices) restores
    the pool-wide highlight. No pane ever selects a row in another pane; the
    correlation is teal foreground text only.
    """
    if getattr(app, "_disks_syncing_selection", False):
        return
    model, pathlist = selection.get_selected_rows()
    selector = app._disks_pool_selector
    if pathlist:
        _deselect_other_views(app, app.disks_topology_view)
        containing_pool = _topology_selection_pool(model, pathlist[0])
        if containing_pool and selector.get_active_text() != containing_pool:
            _set_combo_active_text(selector, containing_pool)
        tree_iter = model.get_iter(pathlist[0])
        device_paths = _topology_subtree_device_paths(model, tree_iter)
        if device_paths:
            _highlight_topology_devices(app, device_paths)
        else:
            _highlight_pool_disks(app, selector.get_active_text())
    else:
        _highlight_pool_disks(app, selector.get_active_text())
    _apply_topology_expansion(app)
    update_disks_button_sensitivity(app)


def _on_pool_selector_changed(selector, app):
    """Update highlights, topology expansion, and pool-action buttons.

    The pool-scoped action buttons follow the selector (a hand-picked pool
    re-enables them, a cleared one greys them out), so a selector change
    re-runs the sensitivity pass alongside the highlights.
    """
    _highlight_pool_disks(app, selector.get_active_text())
    _apply_topology_expansion(app)
    update_disks_button_sensitivity(app)


def _repopulate_topology(app):
    """Clear and refill the topology store with every managed pool's vdev tree.

    Managed pools (registered AND online) stay visible as top-level rows;
    expansion is driven by the selected pool, the topology selection, and
    teal-tinted devices (see _apply_topology_expansion). Unregistered pools
    appear solely in the Pool Registry (Pools tab).
    """
    app.disks_topology_store.clear()
    data = app._disks_inventory_cache.get()
    display_pools = managed_display_pool_names(app, data)
    sector_for_member = _member_sector_lookup(data.disks)
    for pool_name in sorted(display_pools):
        _populate_topology_store(
            app.disks_topology_store, None, data.topologies[pool_name], sector_for_member
        )
    _highlight_pool_disks(app, app._disks_pool_selector.get_active_text())
    _sync_topology_highlight_from_inventory(app)
    _apply_topology_expansion(app)


def update_disks_button_sensitivity(app):
    """Enable action buttons based on the current selection."""
    selection = app.disks_view.get_selection()
    _model, pathlist = selection.get_selected_rows()
    single_selection = len(pathlist) == 1
    compute_host = node_config.is_two_node() and not node_config.is_storage_host()

    smart_btn = getattr(app, "_disks_smart_details_btn", None)
    if smart_btn:
        # SMART data pertains to the physical device, never to a partition
        # (the inventory's own column law), so a partition row refuses the
        # report even though smartctl itself would follow it to the parent.
        if single_selection and _selected_disk_is_partition(app):
            smart_btn.set_sensitive(False)
            set_action_tooltip(
                smart_btn, "SMART data never pertains to a partition — select the physical disk"
            )
        else:
            smart_btn.set_sensitive(single_selection)
            set_action_tooltip(
                smart_btn,
                None if single_selection else "Select a single disk to view SMART details",
            )

    # The pool context every pool-scoped action follows, the rule Enroll in
    # Proxmox already used: the selector names a pool when nothing is
    # selected (it defaults to the first pool) or a member row is selected,
    # and clears when the selected disk belongs to no pool.
    selector = getattr(app, "_disks_pool_selector", None)
    pool_name = selector.get_active_text() if selector is not None else ""

    create_btn = getattr(app, "_disks_create_pool_btn", None)
    if create_btn:
        if compute_host:
            create_btn.set_sensitive(False)
            set_action_tooltip(create_btn, "Pool creation is available only on the storage host")
        elif single_selection and _selected_disk_is_pool_member(app):
            # A member row can never become a new pool; the wizard's own
            # eligibility remains the fence for everything subtler.
            create_btn.set_sensitive(False)
            set_action_tooltip(create_btn, "The selected device already belongs to a pool")
        else:
            create_btn.set_sensitive(True)
            set_action_tooltip(create_btn)

    # Pool-growth/maintenance buttons follow the pool context above in
    # addition to the storage-host gate. Dataset locks refuse a conflicting
    # operation at confirmation time, so the buttons stay enabled while other
    # dataset actions run.
    growth_attrs = (
        (
            "_disks_add_vdev_btn",
            "Pool growth is available only on the storage host",
            "Select a pool to grow",
        ),
        (
            "_disks_attach_btn",
            "Pool growth is available only on the storage host",
            "Select a pool to grow",
        ),
        (
            "_disks_add_infra_vdev_btn",
            "Pool growth is available only on the storage host",
            "Select a pool to grow",
        ),
        (
            "_disks_migrate_pool_btn",
            "Migrate is available only on the storage host",
            "Select a pool to migrate",
        ),
        (
            "_disks_replace_btn",
            "Pool maintenance is available only on the storage host",
            "Select a pool to maintain",
        ),
    )
    for attr, host_tooltip, no_pool_tooltip in growth_attrs:
        btn = getattr(app, attr, None)
        if btn is None:
            continue
        if compute_host:
            btn.set_sensitive(False)
            set_action_tooltip(btn, host_tooltip)
        elif not pool_name:
            btn.set_sensitive(False)
            set_action_tooltip(btn, no_pool_tooltip)
        else:
            btn.set_sensitive(True)
            set_action_tooltip(btn)

    # Detach additionally follows the topology selection: mirror members are
    # the only detachable nodes, so the button greys out for anything else.
    detach_btn = getattr(app, "_disks_detach_btn", None)
    if detach_btn:
        if compute_host:
            detach_btn.set_sensitive(False)
            set_action_tooltip(detach_btn, "Pool maintenance is available only on the storage host")
        elif not pool_name:
            detach_btn.set_sensitive(False)
            set_action_tooltip(detach_btn, "Select a pool to maintain")
        else:
            detachable, reason = _topology_selection_detach_gate(app)
            detach_btn.set_sensitive(detachable)
            set_action_tooltip(detach_btn, reason)

    # Proxmox enrollment acts on the selected pool.
    proxmox_btn = getattr(app, "_disks_proxmox_enroll_btn", None)
    if proxmox_btn:
        if compute_host:
            proxmox_btn.set_sensitive(False)
            set_action_tooltip(
                proxmox_btn, "Proxmox enrollment is available only on the storage host"
            )
        else:
            proxmox_btn.set_sensitive(bool(pool_name))
            set_action_tooltip(
                proxmox_btn, None if pool_name else "Select a pool to enroll in Proxmox"
            )

    surf_btn = getattr(app, "_disks_surface_test_btn", None)
    if surf_btn:
        selected_hdd = single_selection and _selected_disk_is_hdd(app)
        if compute_host:
            surf_btn.set_sensitive(False)
            set_action_tooltip(surf_btn, "Surface tests run on the storage host")
        else:
            surf_btn.set_sensitive(bool(selected_hdd))
            set_action_tooltip(
                surf_btn, None if selected_hdd else "Select a single HDD to run a surface test"
            )

    wipe_btn = getattr(app, "_disks_wipe_btn", None)
    if wipe_btn:
        wipeable = single_selection and _selected_disk_is_wipeable(app)
        if compute_host:
            wipe_btn.set_sensitive(False)
            set_action_tooltip(wipe_btn, "Disk wipe is available only on the storage host")
        else:
            wipe_btn.set_sensitive(bool(wipeable))
            set_action_tooltip(
                wipe_btn,
                None
                if wipeable
                else "Select a single disk that belongs to no pool to wipe its labels",
            )

    # Enclosure rate setting edits configuration only — no ZFS I/O, so it is
    # gated by storage host and selection, not by the dataset runner.
    rate_btn = getattr(app, "_disks_enclosure_rate_btn", None)
    if rate_btn:
        enclosure_id = _selected_enclosure_id(app)
        if compute_host:
            rate_btn.set_sensitive(False)
            set_action_tooltip(rate_btn, "Enclosure rates are set on the storage host")
        else:
            rate_btn.set_sensitive(bool(enclosure_id))
            set_action_tooltip(
                rate_btn, None if enclosure_id else "Select an enclosure to set its max I/O rate"
            )


def _topology_selection_detach_gate(app) -> tuple[bool, str | None]:
    """Whether the topology selection allows Detach, plus a refusal tooltip.

    Detach applies only to mirror-vdev members (per zpool-detach(8)), so the
    button greys out while a non-detachable node — a raidz or stripe member,
    a special/log/cache/spare/replacing device, a non-mirror vdev group, or
    the pool root — is selected. With no topology selection the button stays
    enabled: the dialog is the picker.
    """
    view = getattr(app, "disks_topology_view", None)
    if view is None:
        return True, None
    rows = view.get_selection().get_selected_rows()
    if not (isinstance(rows, tuple) and len(rows) == 2 and rows[1]):
        return True, None
    model, pathlist = rows
    tree_iter = model.get_iter(pathlist[0])
    node_type = model.get_value(tree_iter, COL_T_TYPE)
    if node_type == "mirror":
        return True, None
    if node_type == "disk":
        parent = model.iter_parent(tree_iter)
        if parent is not None and model.get_value(parent, COL_T_TYPE) == "mirror":
            return True, None
    return False, "Only mirror members can be detached"


def _selected_disk_is_hdd(app) -> bool:
    """Return True when the Disk Inventory selection is exactly one HDD row."""
    selection = app.disks_view.get_selection()
    model, pathlist = selection.get_selected_rows()
    if len(pathlist) != 1:
        return False
    try:
        tree_iter = model.get_iter(pathlist[0])
        return model.get_value(tree_iter, COL_D_TYPE) == "HDD"
    except (IndexError, ValueError):
        return False


def _selected_disk_is_partition(app) -> bool:
    """Return True when the Disk Inventory selection is exactly one partition row."""
    selection = app.disks_view.get_selection()
    model, pathlist = selection.get_selected_rows()
    if len(pathlist) != 1:
        return False
    try:
        tree_iter = model.get_iter(pathlist[0])
        return model.get_value(tree_iter, COL_D_TYPE) == "part"
    except (IndexError, ValueError):
        return False


def _selected_disk_is_pool_member(app) -> bool:
    """Return True when the selected row's Pools cell names a managed pool.

    The cell carries managed pools only — membership in an unregistered pool
    stays off screen (the Pool Registry shows it) — so this gate is button
    hygiene, not the fence: the create-pool wizard re-checks full eligibility
    (imported and importable pools, partitions, by-id presence) itself.
    """
    selection = app.disks_view.get_selection()
    model, pathlist = selection.get_selected_rows()
    if len(pathlist) != 1:
        return False
    try:
        tree_iter = model.get_iter(pathlist[0])
        return bool(model.get_value(tree_iter, COL_D_POOLS))
    except (IndexError, ValueError):
        return False


def _selected_disk_is_wipeable(app) -> bool:
    """Return True when the selection is one inactive disk eligible for wiping.

    Uses ``wipe_block_reason`` (same rule as the handler and the zfswipe
    script): neither the row nor anything else on its backing disk may belong
    to an imported pool. The Pools cell may read empty for a disk whose only
    membership is an unregistered pool (managed-pool display scope), so the
    decisive check is the FULL-membership ``wipe_block_reason`` below — the
    fence must not depend on the filtered display.
    """
    selection = app.disks_view.get_selection()
    model, pathlist = selection.get_selected_rows()
    if len(pathlist) != 1:
        return False
    try:
        tree_iter = model.get_iter(pathlist[0])
        if model.get_value(tree_iter, COL_D_POOLS):
            return False
        path = model.get_value(tree_iter, COL_D_NAME)
    except (IndexError, ValueError):
        return False

    from disk_wipe import wipe_block_reason

    data = app._disks_inventory_cache.get()
    disk = next((d for d in data.disks if d.path == path), None)
    return disk is not None and wipe_block_reason(disk, data.disks) is None


def _highlight_pool_disks(app, pool_name):
    """Set the highlight flag on every inventory row that belongs to *pool_name*.

    The tint lands on the row that is the member — a partition member tints
    its partition row, a whole-disk member its disk row — matching the row
    that carries the pool name in the Pools column. Passing *pool_name* as
    ``None`` or a pool not present in the cached data clears all highlights.
    """
    data = app._disks_inventory_cache.get()
    if pool_name:
        pool_member_paths = {disk.path for disk in data.disks if pool_name in disk.pools}
    else:
        pool_member_paths = set()

    it = app.disks_store.get_iter_first()
    while it:
        path = app.disks_store.get_value(it, COL_D_NAME)
        app.disks_store.set_value(it, COL_D_HIGHLIGHT, path in pool_member_paths)
        it = app.disks_store.iter_next(it)


def _highlight_enclosure_disks(app, enclosure_id: str) -> None:
    """Tint the enclosure's member disks and their topology devices.

    An enclosure holds physical disks, so members resolve to whole-disk rows
    even when their partitions carry pool names — unlike the pool and
    topology tints, which land kind for kind — and the topology tint marks
    every device residing on a member disk across all pools, so the pools
    that hold them expand (see _apply_topology_expansion).
    """
    data = app._disks_inventory_cache.get()
    member_paths = {
        disk.parent_path or disk.path for disk in data.disks if disk.enclosure_id == enclosure_id
    }
    it = app.disks_store.get_iter_first()
    while it:
        path = app.disks_store.get_value(it, COL_D_NAME)
        app.disks_store.set_value(it, COL_D_HIGHLIGHT, path in member_paths)
        it = app.disks_store.iter_next(it)
    _highlight_topology_nodes_for_disks(app, member_paths)


def _disk_cell_highlight_func(column, renderer, model, tree_iter, data=None):
    """Tint the foreground text of disk rows that belong to the selected pool."""
    highlighted = model.get_value(tree_iter, COL_D_HIGHLIGHT)
    if highlighted:
        renderer.set_property("foreground", POOL_MEMBER_HIGHLIGHT_FG)
    else:
        renderer.set_property("foreground", None)


def _topology_cell_highlight_func(column, renderer, model, tree_iter, data=None):
    """Tint the foreground text of topology devices residing on the selected disk."""
    highlighted = model.get_value(tree_iter, COL_T_HIGHLIGHT)
    if highlighted:
        renderer.set_property("foreground", POOL_MEMBER_HIGHLIGHT_FG)
    else:
        renderer.set_property("foreground", None)


def _topology_node_matches_disk(node_name: str, disk_path: str) -> bool:
    """Return True if topology node *node_name* is *disk_path* or resides on it.

    The inventory-to-topology direction keeps containment: a whole-disk
    inventory row matches its own leaf and any partition leaf (``/dev/sda``
    matches ``/dev/sda1``; ``/dev/nvme0n1`` matches ``/dev/nvme0n1p1``),
    while a partition row matches only its own leaf — unlike
    _path_matches_any_device, which is strictly kind for kind. Basename and
    realpath equality cover by-id leaf names. Non-device node names (pool,
    vdev) never match.
    """
    if not isinstance(node_name, str) or not node_name.startswith("/dev/"):
        return False
    if node_name == disk_path or os.path.basename(node_name) == os.path.basename(disk_path):
        return True
    if node_name.startswith(disk_path):
        rest = node_name[len(disk_path) :]
        if rest.isdigit() or (rest.startswith("p") and rest[1:].isdigit()):
            return True
    try:
        return os.path.realpath(node_name) == os.path.realpath(disk_path)
    except OSError:
        return False


def _highlight_topology_nodes_for_disks(app, disk_paths: set[str]) -> None:
    """Set the teal highlight on every topology device residing on any of *disk_paths*.

    An empty set clears the highlight on every row, matching the
    single-disk caller's clear-on-deselect semantics.
    """
    store = app.disks_topology_store

    def _walk(parent_iter):
        it = store.iter_children(parent_iter)
        while it:
            name = store.get_value(it, COL_T_NAME)
            store.set_value(
                it,
                COL_T_HIGHLIGHT,
                any(_topology_node_matches_disk(name, path) for path in disk_paths),
            )
            _walk(it)
            it = store.iter_next(it)

    _walk(None)


def _clear_topology_highlights(app) -> None:
    """Clear the teal highlight on every topology row."""
    store = app.disks_topology_store

    def _walk(parent_iter):
        it = store.iter_children(parent_iter)
        while it:
            store.set_value(it, COL_T_HIGHLIGHT, False)
            _walk(it)
            it = store.iter_next(it)

    _walk(None)


def _sync_topology_highlight_from_inventory(app) -> None:
    """Tint the topology devices that reside on the selected inventory disk.

    Freshly repopulated topology rows are always untinted, so with no
    inventory selection there is nothing to do; an explicit clear is only
    needed when the disk selection is removed without repopulating (see
    _on_disk_selection_changed). The topology pane only ever shows teal
    text, never a selection of its own.
    """
    selection = app.disks_view.get_selection()
    rows = selection.get_selected_rows()
    if not isinstance(rows, tuple) or len(rows) != 2 or not rows[1]:
        return
    model, pathlist = rows
    tree_iter = model.get_iter(pathlist[0])
    disk_path = model.get_value(tree_iter, COL_D_NAME)
    if not isinstance(disk_path, str):
        return
    _highlight_topology_nodes_for_disks(app, {disk_path})


def _topology_selection_pool(model, path) -> str | None:
    """Return the top-level pool-row name that contains topology *path*."""
    indices = path.get_indices() if hasattr(path, "get_indices") else list(path)
    if not indices:
        return None
    try:
        top_iter = model.get_iter((indices[0],))
    except (IndexError, TypeError, ValueError):
        return None
    if top_iter is None:
        return None
    name = model.get_value(top_iter, COL_T_NAME)
    return name if isinstance(name, str) else None


def _subtree_has_highlight(store, tree_iter) -> bool:
    """Return True if any row in the subtree at *tree_iter* is teal-tinted."""
    if store.get_value(tree_iter, COL_T_HIGHLIGHT):
        return True
    child = store.iter_children(tree_iter)
    while child is not None:
        if _subtree_has_highlight(store, child):
            return True
        child = store.iter_next(child)
    return False


def _apply_topology_expansion(app) -> None:
    """Expand pool rows that are relevant; collapse the rest.

    A pool row is expanded — fully, so tinted leaves inside mirror/raidz
    groups stay visible — when it is the pool picked in the selector,
    contains the topology selection, or contains a teal-tinted device.
    Pools with no selection or highlight stay collapsed.
    """
    store = app.disks_topology_store
    view = app.disks_topology_view
    active_pool = app._disks_pool_selector.get_active_text()

    selected_pool = None
    rows = view.get_selection().get_selected_rows()
    if isinstance(rows, tuple) and len(rows) == 2 and rows[1]:
        selected_pool = _topology_selection_pool(rows[0], rows[1][0])

    it = store.get_iter_first()
    while it:
        pool_name = store.get_value(it, COL_T_NAME)
        relevant = _subtree_has_highlight(store, it) or (
            isinstance(pool_name, str) and pool_name in (active_pool, selected_pool)
        )
        path = store.get_path(it)
        if relevant:
            view.expand_row(path, True)
        else:
            view.collapse_row(path)
        it = store.iter_next(it)


def _topology_subtree_device_paths(model, tree_iter) -> set[str]:
    """Collect ``/dev/`` device paths from the topology subtree at *tree_iter*."""
    paths = set()
    name = model.get_value(tree_iter, COL_T_NAME)
    if isinstance(name, str) and name.startswith("/dev/"):
        paths.add(name)
    child = model.iter_children(tree_iter)
    while child is not None:
        paths.update(_topology_subtree_device_paths(model, child))
        child = model.iter_next(child)
    return paths


def _path_matches_any_device(row_path: str, device_paths: set[str]) -> bool:
    """Return True if inventory *row_path* is one of the topology *device_paths*.

    Matches exact paths, basenames, and realpath-resolved paths (so a by-id
    topology leaf matches the kernel device node). Kind for kind only: a
    whole-disk row never matches a partition device and a partition row
    never matches a whole-disk device — ``/dev/sda`` does not match
    ``/dev/sda1`` in either direction.
    """
    if row_path in device_paths:
        return True
    row_base = os.path.basename(row_path)
    row_real = os.path.realpath(row_path)
    for dev in device_paths:
        if dev == row_path or os.path.basename(dev) == row_base:
            return True
        try:
            if os.path.realpath(dev) == row_real:
                return True
        except OSError:
            pass
    return False


def _inventory_entry_paths(app, device_paths) -> set[str]:
    """Resolve topology device paths to the inventory entries they are.

    Each cached inventory entry is indexed by its kernel path, that path's
    realpath, and its by-id name; a hit maps to the entry itself — a
    partition leaf to its partition row, a whole-disk leaf to its disk row.
    A device the inventory does not know (unplugged, mid-refresh) keeps its
    own path, so the highlight fails open to the raw-path matching.
    """
    index: dict[str, str] = {}
    for disk in app._disks_inventory_cache.get().disks:
        target = disk.path
        keys = [disk.path]
        if disk.by_id:
            # Inventory by-id names are bare basenames while topology leaves
            # carry the full /dev/disk/by-id/ path; index both forms.
            keys.extend((disk.by_id, f"/dev/disk/by-id/{disk.by_id}"))
        for key in keys:
            index[key] = target
            try:
                index[os.path.realpath(key)] = target
            except OSError:
                pass
    resolved = set()
    for device in device_paths:
        target = index.get(device)
        if target is None:
            try:
                target = index.get(os.path.realpath(device))
            except OSError:
                target = None
        resolved.add(target if target is not None else device)
    return resolved


def _highlight_topology_devices(app, device_paths):
    """Highlight the inventory row of each of *device_paths*, kind for kind.

    Every member resolves to its own entry (see _inventory_entry_paths), so a
    partition device tints its partition row and a whole-disk device its disk
    row — never the other kind.
    """
    disk_paths = _inventory_entry_paths(app, device_paths)
    it = app.disks_store.get_iter_first()
    while it:
        path = app.disks_store.get_value(it, COL_D_NAME)
        app.disks_store.set_value(it, COL_D_HIGHLIGHT, _path_matches_any_device(path, disk_paths))
        it = app.disks_store.iter_next(it)


def _member_sector_lookup(disks: list[DiskInfo]) -> Callable[[str], str | None]:
    """Return a member-path -> physical-sector text resolver for topology rows.

    Members arrive as ``/dev/disk/by-id`` (or by-path) links while the
    inventory lists kernel ``/dev`` nodes, so each member resolves through
    ``os.path.realpath`` — the same normalization ``_collect_disk_paths``
    records. A member whose disk is absent from the inventory (the boot
    disk is always hidden from it) resolves to None and renders "-".
    """
    by_path = {disk.path: disk for disk in disks}

    def lookup(member_path: str) -> str | None:
        try:
            real = os.path.realpath(member_path)
        except OSError:
            real = member_path
        disk = by_path.get(real)
        if disk is None or disk.physical_sector is None:
            return None
        return f"{disk.physical_sector} bytes"

    return lookup


def _populate_topology_store(
    store,
    parent_iter,
    node: TopologyNode,
    sector_for_member: Callable[[str], str | None],
) -> None:
    """Recursively append *node* and its children to *store*.

    The Blocksize cell is row-kind specific: the pool row carries the
    ashift-based blocksize with its derivation, a device row that disk's
    physical sector size, and vdev-group rows nothing.
    """
    if node.ashift is not None:
        blocksize = f"{1 << node.ashift} bytes (ashift {node.ashift})"
    elif node.vdev_type == "disk":
        blocksize = sector_for_member(node.name) or "-"
    else:
        blocksize = "-"
    row = [
        node.name,
        node.vdev_type,
        node.state,
        str(node.read),
        str(node.write),
        str(node.cksum),
        blocksize,
        False,
    ]
    it = store.append(parent_iter, row)
    for child in node.children:
        _populate_topology_store(store, it, child, sector_for_member)
