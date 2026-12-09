"""Tests for pool_create_wizard — create-pool wizard UI and handler."""

import contextlib
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

from disk_repository import DiskInfo
from pool_create import disk_eligibility
from pool_profiles import filesystem_options_for_profile, pool_options_for_profile
from test_support import capture_logs, mock_gtk, requires_gi, temp_lock_dir

pytestmark = requires_gi
from zfs_repository import TopologyNode

TB = 10**12


def _import_disks_page():
    """Import disks_page under a fresh mocked GTK context."""
    sys.modules.pop("disks_page", None)
    with mock_gtk(fresh=True):
        import disks_page

        return disks_page


def _import_wizard():
    """Import pool_create_wizard under a fresh mocked GTK context."""
    sys.modules.pop("pool_create_wizard", None)
    with mock_gtk(fresh=True):
        import pool_create_wizard

        return pool_create_wizard


def _disk(path, **kwargs):
    defaults = {
        "name": os.path.basename(path),
        "path": path,
        "by_id": "ata-TEST" + os.path.basename(path),
        "size_bytes": TB,
        "size_human": "10T",
        "disk_type": "HDD",
        "physical_sector": 4096,
        "transport": "sata",
    }
    defaults.update(kwargs)
    return DiskInfo(**defaults)


def _eligible(disks, imported=None, importable=None):
    return disk_eligibility(disks, imported or {}, importable or {})


GENERAL_PROFILE = {
    "description": "General-purpose pool: trim on, balanced defaults.",
    "blocksize": "recommended",
    "pool_properties": {
        "autotrim": "on",
        "autoexpand": "off",
        "autoreplace": "off",
        "failmode": "wait",
        "multihost": "off",
        "listsnapshots": "off",
        "delegation": "on",
    },
    "filesystem_properties": {
        "recordsize": "128K",
        "compression": "lz4",
        "atime": "off",
        "logbias": "latency",
        "sync": "standard",
        "primarycache": "all",
        "special_small_blocks": "0",
    },
    "notes": "",
}


def _state(pcw, disks=None, **overrides):
    """Build a wizard state with all eligible disks selected."""
    disks = disks if disks is not None else [_disk("/dev/sda"), _disk("/dev/sdb")]
    results = _eligible(disks)
    state = pcw._WizardState(
        eligibility=results,
        selected=[r.disk for r in results if r.eligible],
    )
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


class _Iter:
    """Truth-y iterator stand-in for FakeListStoreIterable."""

    def __init__(self, index):
        self.index = index


class FakeListStoreIterable:
    """Minimal ListStore stand-in supporting get_iter_first/iter_next."""

    def __init__(self, rows=None):
        self.rows = rows or []

    def clear(self):
        self.rows = []

    def append(self, row):
        self.rows.append(list(row))
        return _Iter(len(self.rows) - 1)

    def get_iter_first(self):
        return _Iter(0) if self.rows else None

    def iter_next(self, it):
        nxt = it.index + 1
        return _Iter(nxt) if nxt < len(self.rows) else None

    def get_iter(self, path):
        return _Iter(path if isinstance(path, int) else 0)

    def get_value(self, it, col):
        return self.rows[it.index][col]

    def get_path(self, it):
        return it.index

    def set_value(self, it, col, value):
        self.rows[it.index][col] = value


class FakeTreeSelection:
    """TreeSelection stand-in that reports a configurable path list."""

    def __init__(self, model, paths=None):
        self.model = model
        self.paths = paths or []

    def get_selected_rows(self):
        return (self.model, self.paths)

    def select_path(self, path):
        pass


class _TreeIter:
    """Path-based iterator stand-in for _NestedTreeStore."""

    def __init__(self, path):
        self.path = path


class _NestedTreeStore:
    """Nested TreeStore stand-in with full iteration.

    refresh_disks_page (reached via the wizard-finish callback) populates
    and walks the topology store, so this fake supports
    append/iter_children/iter_next/get_value/get_path.
    """

    def __init__(self):
        self.root = []

    def clear(self):
        self.root = []

    def _node(self, parent_path):
        node = self.root
        for idx in parent_path:
            node = node[idx]["children"]
        return node

    def _row_node(self, path):
        return self._node(path[:-1])[path[-1]]

    def append(self, parent_iter, row):
        parent_path = parent_iter.path if parent_iter else ()
        children = self._node(parent_path)
        children.append({"row": list(row), "children": []})
        return _TreeIter(parent_path + (len(children) - 1,))

    def get_iter_first(self):
        return _TreeIter((0,)) if self.root else None

    def iter_children(self, parent_iter):
        parent_path = parent_iter.path if parent_iter else ()
        children = self._node(parent_path)
        return _TreeIter(parent_path + (0,)) if children else None

    def iter_next(self, it):
        parent_path, idx = it.path[:-1], it.path[-1]
        children = self._node(parent_path)
        return _TreeIter(parent_path + (idx + 1,)) if idx + 1 < len(children) else None

    def get_value(self, it, col):
        return self._row_node(it.path)["row"][col]

    def get_path(self, it):
        return it.path

    def get_iter(self, path):
        return _TreeIter(tuple(path))

    def set_value(self, it, col, value):
        self._row_node(it.path)["row"][col] = value


class FakeTreeView:
    """TreeView stand-in with a FakeTreeSelection."""

    def __init__(self, model=None, paths=None):
        self.model = model
        self._selection = FakeTreeSelection(model, paths)

    def get_selection(self):
        return self._selection

    def expand_row(self, path, open_all):
        pass

    def collapse_row(self, path):
        pass


class FakeDatasetRunner:
    """BackupRunner stand-in for dataset action tests."""

    def __init__(self):
        self.running = False
        self.steps = []
        self.operation_detail = None
        self._on_complete = None

    def set_steps(self, steps):
        self.steps = steps

    def start(self, on_complete=None):
        self.running = True
        self._on_complete = on_complete

    def finish(self, cancelled=False, rc=0):
        self.running = False
        if self._on_complete:
            self._on_complete(cancelled=cancelled, rc=rc)


def _make_app(disks=None, topologies=None):
    """Return a mocked app object ready for create-pool handler tests."""
    app = MagicMock()
    app.config = {"pools": []}
    app.parent_dir = "/tmp/bin"
    app.stack.get_visible_child_name.return_value = "disks"
    app.enable_treeview_copy = MagicMock()

    data = MagicMock()
    data.disks = disks if disks is not None else [_disk("/dev/sda"), _disk("/dev/sdb")]
    data.topologies = topologies or {}
    app._disks_inventory_cache = MagicMock()
    app._disks_inventory_cache.get.return_value = data
    app._disks_syncing_selection = False

    app._disks_pool_selector = MagicMock()
    app._disks_pool_selector.get_active_text.return_value = None
    app._disks_pool_selector.get_model.return_value = []
    app.disks_store = FakeListStoreIterable()
    app.disks_view = FakeTreeView(app.disks_store, [])
    app.disks_topology_store = _NestedTreeStore()
    app.disks_topology_view = FakeTreeView(app.disks_topology_store, [])
    app.disks_dataset_store = FakeListStoreIterable()
    app.disks_dataset_view = FakeTreeView(app.disks_dataset_store, [])
    app.dataset_runner = FakeDatasetRunner()
    app.dataset_actions = SimpleNamespace(new_runner=lambda: app.dataset_runner)

    app.known_pools = []
    app._pools_saved_state = []
    app._pools_save_btn = None  # avoid MagicMock in set_button_markup_red
    app.pool_store = FakeListStoreIterable()
    app.pool_view = FakeTreeView(app.pool_store, [])
    app._importable_pool_cache = MagicMock()
    app._importable_pool_cache.get.return_value = set()

    repo = MagicMock()
    repo.list_importable_pool_devices.return_value = {}
    repo.list_importable_pool_names.return_value = set()
    repo.list_pools_full.return_value = []
    repo.create_pool_dry_run.return_value = (0, "would create 'newpool'")

    app.ctx = MagicMock()
    app.ctx.zfs_repository = repo
    app.ctx.zfs_caps = MagicMock()
    return app


def _expected_general_command():
    """The exact argv the happy path should produce (general pool profile)."""
    from feature_config import DEFAULT_POOL_PROFILES

    expected = ["zpool", "create", "-o", "ashift=12"]
    for prop, value in pool_options_for_profile(DEFAULT_POOL_PROFILES["general"]):
        expected += ["-o", f"{prop}={value}"]
    for prop, value in filesystem_options_for_profile(DEFAULT_POOL_PROFILES["general"]):
        expected += ["-O", f"{prop}={value}"]
    expected += [
        "newpool",
        "mirror",
        "/dev/disk/by-id/ata-TESTsda",
        "/dev/disk/by-id/ata-TESTsdb",
    ]
    return expected


def _make_spy_state(pcw):
    """Return a (spy class, states list) pair capturing wizard states."""
    states = []

    class _SpyState(pcw._WizardState):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            states.append(self)

    return _SpyState, states


NEXT = "next"
CREATE = "create"
BACK = "back"
CANCEL = "cancel"


def _select_all(state):
    state.selected = [r.disk for r in state.eligibility if r.eligible]


def _name_pool(state):
    state.pool_name = "newpool"


def _confirm(state):
    state.typed = "newpool"


class _WizardDriver:
    """Drives the wizard through a scripted response sequence.

    Each script step is a token (NEXT/CREATE/BACK/CANCEL) or a callable that
    receives the live wizard state, may mutate it (simulating the user's
    widget interactions), and returns a token. The token is resolved to a
    dialog response id inside the dialog.run() side effect.
    """

    def __init__(self, pcw, script):
        self.pcw = pcw
        self.script = list(script)
        self.pages_seen = []
        self.states = []
        self.fake_dlg = MagicMock()
        self.fake_dlg.run.side_effect = self._respond

    def _respond(self):
        state = self.states[0]
        self.pages_seen.append(state.page)
        step = self.script.pop(0)
        token = step(state) if callable(step) else step
        responses = {
            NEXT: self.pcw._RESPONSE_NEXT,
            CREATE: self.pcw._RESPONSE_CREATE,
            BACK: self.pcw._RESPONSE_BACK,
            CANCEL: self.pcw.Gtk.ResponseType.CANCEL,
        }
        return responses[token]


def _drive_wizard(pcw, app, driver, patch_zlm=True):
    """Run on_disks_create_pool with a scripted wizard dialog."""
    spy_state, driver.states = _make_spy_state(pcw)
    mock_zlm = MagicMock()
    mock_zlm.acquire.return_value = "/lock/newpool"
    nc = MagicMock()
    nc.is_two_node.return_value = False
    patches = [
        patch.object(pcw, "create_scrolled_dialog", return_value=(driver.fake_dlg, MagicMock())),
        patch.object(pcw, "_WizardState", spy_state),
        patch.object(pcw, "node_config", nc),
        patch.object(pcw.Gtk, "MessageDialog"),
    ]
    if patch_zlm:
        patches.append(patch.object(pcw, "zlm", mock_zlm))
    stack = contextlib.ExitStack()
    for p in patches:
        stack.enter_context(p)
    with capture_logs():
        pcw.on_disks_create_pool(app)
    # The runner completes asynchronously (FakeDatasetRunner.finish), so the
    # caller must keep the patch stack alive until completion; the context
    # manager closes it on exit. Returns the zlm mock (or None).
    return mock_zlm, stack


@contextlib.contextmanager
def _wizard_session(pcw, app, driver, patch_zlm=True):
    """Drive the wizard and keep its patches active for runner completion."""
    mock_zlm, stack = _drive_wizard(pcw, app, driver, patch_zlm)
    try:
        yield mock_zlm
    finally:
        stack.close()


class TestPureHelpers(unittest.TestCase):
    """Wizard decision helpers, no dialogs required."""

    def test_leaf_paths_by_pool_collects_disk_nodes(self):
        pcw = _import_wizard()
        root = TopologyNode(
            "pool1",
            "pool",
            "ONLINE",
            0,
            0,
            0,
            None,
            [
                TopologyNode(
                    "mirror-0",
                    "mirror",
                    "ONLINE",
                    0,
                    0,
                    0,
                    None,
                    [
                        TopologyNode("/dev/sda", "disk", "ONLINE", 0, 0, 0, None, []),
                        TopologyNode("/dev/sdb", "disk", "ONLINE", 0, 0, 0, None, []),
                    ],
                )
            ],
        )
        paths = pcw._leaf_paths_by_pool({"pool1": root})
        self.assertEqual(paths, {"pool1": ["/dev/sda", "/dev/sdb"]})

    def test_leaf_paths_by_pool_ignores_missing_topologies(self):
        pcw = _import_wizard()
        self.assertEqual(pcw._leaf_paths_by_pool({}), {})
        self.assertEqual(pcw._leaf_paths_by_pool(None), {})

    def test_recordsize_bytes(self):
        pcw = _import_wizard()
        self.assertEqual(
            pcw._recordsize_bytes({"filesystem_properties": {"recordsize": "8K"}}), 8192
        )
        self.assertEqual(
            pcw._recordsize_bytes({"filesystem_properties": {"recordsize": "1M"}}), 1048576
        )
        self.assertEqual(
            pcw._recordsize_bytes({"filesystem_properties": {"recordsize": "16K"}}), 16384
        )
        self.assertEqual(pcw._recordsize_bytes({"filesystem_properties": {}}), 128 * 1024)
        self.assertEqual(
            pcw._recordsize_bytes({"filesystem_properties": {"recordsize": "junk"}}),
            128 * 1024,
        )

    def test_format_bytes(self):
        # format_bytes is shared with disk_repository (imported, not defined here).
        pcw = _import_wizard()
        self.assertEqual(pcw.format_bytes(0), "0 B")
        self.assertEqual(pcw.format_bytes(512), "512 B")
        self.assertEqual(pcw.format_bytes(1024), "1.00 KiB")
        self.assertEqual(pcw.format_bytes(1536), "1.50 KiB")
        self.assertEqual(pcw.format_bytes(10**12), "931.32 GiB")

    def test_disks_problems(self):
        pcw = _import_wizard()
        empty = pcw._WizardState(eligibility=[])
        self.assertEqual(pcw._disks_problems(empty), ["Select at least one eligible disk"])
        state = _state(pcw)
        self.assertEqual(pcw._disks_problems(state), [])

    def test_topology_problems_enforce_minimums(self):
        pcw = _import_wizard()
        two = [_disk("/dev/sda"), _disk("/dev/sdb")]
        state = _state(pcw, disks=two, topology="raidz2")
        problems = pcw._topology_problems(state)
        self.assertEqual(len(problems), 1)
        self.assertIn("at least 4 disks", problems[0])

        state = _state(pcw, disks=two, topology="mirror")
        self.assertEqual(pcw._topology_problems(state), [])

    def test_topology_problems_raid10_enforce_even_count(self):
        pcw = _import_wizard()
        four = [_disk(f"/dev/sd{c}") for c in "abcd"]
        state = _state(pcw, disks=four, topology="raid10")
        self.assertEqual(pcw._topology_problems(state), [])

        five = four + [_disk("/dev/sde")]
        state = _state(pcw, disks=five, topology="raid10")
        problems = pcw._topology_problems(state)
        self.assertEqual(len(problems), 1)
        self.assertIn("even disk count", problems[0])

        two = [_disk("/dev/sda"), _disk("/dev/sdb")]
        state = _state(pcw, disks=two, topology="raid10")
        problems = pcw._topology_problems(state)
        self.assertTrue(any("at least 4 disks" in p for p in problems))

    def test_build_wizard_command_raid10(self):
        pcw = _import_wizard()
        four = [_disk(f"/dev/sd{c}") for c in "abcd"]
        state = _state(pcw, disks=four, topology="raid10", pool_name="tank")
        cmd = pcw.build_wizard_command(state, {})
        pairs = [f"/dev/disk/by-id/ata-TESTsd{c}" for c in "abcd"]
        self.assertEqual(
            cmd,
            [
                "zpool",
                "create",
                "tank",
                "mirror",
                pairs[0],
                pairs[1],
                "mirror",
                pairs[2],
                pairs[3],
            ],
        )

    def test_topology_problems_reject_same_parent_partitions(self):
        pcw = _import_wizard()
        part1 = _disk("/dev/sda1", disk_type="part", parent_path="/dev/sda")
        part2 = _disk("/dev/sda2", disk_type="part", parent_path="/dev/sda")
        state = pcw._WizardState(eligibility=[], selected=[part1, part2], topology="mirror")
        problems = pcw._topology_problems(state)
        self.assertEqual(len(problems), 1)
        self.assertIn("same physical device", problems[0])

    def test_settings_problems(self):
        pcw = _import_wizard()
        profiles = {"general": GENERAL_PROFILE}
        state = _state(pcw, pool_name="newpool", profile_name="general")
        self.assertEqual(pcw._settings_problems(state, set(), profiles), [])
        self.assertEqual(
            pcw._settings_problems(state, {"newpool"}, profiles),
            ["pool 'newpool' already exists, is importable, or is registered"],
        )
        state.pool_name = "mirror"
        self.assertTrue(pcw._settings_problems(state, set(), profiles))

    def test_settings_problems_reject_invalid_profile(self):
        pcw = _import_wizard()
        broken = {
            "blocksize": "weird",
            "pool_properties": {"autotrim": "maybe"},
            "filesystem_properties": {"volblocksize": "16K"},
        }
        state = _state(pcw, pool_name="newpool", profile_name="broken")
        problems = pcw._settings_problems(state, set(), {"broken": broken})
        self.assertEqual(len(problems), 3)
        self.assertIn("unknown blocksize", problems[0])

    def test_review_problems_matrix(self):
        pcw = _import_wizard()
        state = _state(pcw, pool_name="newpool")
        state.command = ["zpool", "create", "newpool", "mirror"]
        self.assertEqual(pcw._review_problems(state), ["Dry run has not completed"])
        state.dry_run_rc = 1
        self.assertEqual(
            pcw._review_problems(state),
            ["Dry run failed — resolve the problem before creating"],
        )
        state.dry_run_rc = 0
        self.assertEqual(
            pcw._review_problems(state),
            ["Type the pool name 'newpool' to confirm"],
        )
        state.typed = "newpool"
        self.assertEqual(pcw._review_problems(state), [])

    def test_review_problems_without_command(self):
        pcw = _import_wizard()
        state = _state(pcw, pool_name="newpool", typed="newpool", dry_run_rc=0)
        self.assertEqual(pcw._review_problems(state), ["Command is not ready"])

    def test_build_wizard_command_exact_argv(self):
        pcw = _import_wizard()
        state = _state(
            pcw,
            pool_name="newpool",
            topology="mirror",
            ashift=12,
            profile_name="general",
        )
        cmd = pcw.build_wizard_command(state, {"general": GENERAL_PROFILE})
        self.assertEqual(
            cmd,
            [
                "zpool",
                "create",
                "-o",
                "ashift=12",
                "-o",
                "autotrim=on",
                "-o",
                "autoexpand=off",
                "-o",
                "autoreplace=off",
                "-o",
                "failmode=wait",
                "-o",
                "multihost=off",
                "-o",
                "listsnapshots=off",
                "-o",
                "delegation=on",
                "-O",
                "recordsize=128K",
                "-O",
                "compression=lz4",
                "-O",
                "atime=off",
                "-O",
                "logbias=latency",
                "-O",
                "sync=standard",
                "-O",
                "primarycache=all",
                "-O",
                "special_small_blocks=0",
                "newpool",
                "mirror",
                "/dev/disk/by-id/ata-TESTsda",
                "/dev/disk/by-id/ata-TESTsdb",
            ],
        )

    def test_build_wizard_command_propagates_value_error(self):
        pcw = _import_wizard()
        state = _state(
            pcw,
            disks=[_disk("/dev/sda")],
            pool_name="newpool",
            topology="mirror",
        )
        with self.assertRaises(ValueError):
            pcw.build_wizard_command(state, {"general": GENERAL_PROFILE})

    def test_profile_target_ashift_resolution(self):
        pcw = _import_wizard()
        resolve = pcw._profile_target_ashift
        self.assertEqual(resolve({"blocksize": "recommended"}, 13), 13)
        self.assertEqual(resolve({"blocksize": "recommended"}, None), None)
        self.assertEqual(resolve({"blocksize": "auto"}, 13), None)
        self.assertEqual(resolve({"blocksize": "4096 bytes"}, 13), 12)
        self.assertEqual(resolve({"blocksize": "8192 bytes"}, None), 13)
        self.assertEqual(resolve({}, 12), 12)  # missing key behaves as recommended
        self.assertEqual(resolve({"blocksize": "bogus"}, 12), 12)  # unknown → recommendation

    def test_estimate_text(self):
        pcw = _import_wizard()
        state = _state(pcw, topology="mirror")
        text = pcw._estimate_text(state, GENERAL_PROFILE)
        self.assertIn("100% of raw usable", text)

        mixed = [
            _disk("/dev/sda", size_bytes=TB, size_human="10T"),
            _disk("/dev/sdb", size_bytes=TB // 2, size_human="5T"),
        ]
        state = _state(pcw, disks=mixed, topology="mirror")
        text = pcw._estimate_text(state, GENERAL_PROFILE)
        self.assertIn("smallest member", text)

        empty = pcw._WizardState(eligibility=[])
        self.assertIn("Select disks", pcw._estimate_text(empty, GENERAL_PROFILE))

    def test_review_warnings_for_selected_usb_disk(self):
        pcw = _import_wizard()
        usb = _disk("/dev/sdc", transport="usb")
        results = _eligible([usb])
        state = pcw._WizardState(
            eligibility=results,
            selected=[results[0].disk],
        )
        warnings = pcw._review_warnings(state)
        self.assertEqual(len(warnings), 1)
        self.assertIn("USB", warnings[0])

    def test_signal_handlers_update_state(self):
        pcw = _import_wizard()
        state = _state(pcw)
        calls = []

        def on_change():
            calls.append(1)

        entry = MagicMock()
        entry.get_text.return_value = "newpool"
        pcw._on_name_changed(entry, state, on_change)
        self.assertEqual(state.pool_name, "newpool")

        typed = MagicMock()
        typed.get_text.return_value = "newpool"
        pcw._on_typed_changed(typed, state, on_change)
        self.assertEqual(state.typed, "newpool")

        ashift = MagicMock()
        ashift.get_active_text.return_value = "4096 bytes"
        pcw._on_ashift_changed(ashift, state, on_change)
        self.assertEqual(state.ashift, 12)
        ashift.get_active_text.return_value = "512 bytes"
        pcw._on_ashift_changed(ashift, state, on_change)
        self.assertEqual(state.ashift, 9)
        ashift.get_active_text.return_value = "8192 bytes"
        pcw._on_ashift_changed(ashift, state, on_change)
        self.assertEqual(state.ashift, 13)
        ashift.get_active_text.return_value = "auto (let ZFS decide)"
        pcw._on_ashift_changed(ashift, state, on_change)
        self.assertIsNone(state.ashift)

        profile = MagicMock()
        profile.get_active_text.return_value = "media"
        pcw._on_profile_changed(profile, state, on_change)
        self.assertEqual(state.profile_name, "media")

        radio = MagicMock()
        radio.get_active.return_value = True
        pcw._on_topology_toggled(radio, "raidz2", state, on_change)
        self.assertEqual(state.topology, "raidz2")

        radio.get_active.return_value = False
        pcw._on_topology_toggled(radio, "stripe", state, on_change)
        self.assertEqual(state.topology, "raidz2")

        self.assertEqual(len(calls), 8)

    def test_blocksize_choices_speak_bytes_not_ashift(self):
        pcw = _import_wizard()
        labels = [label for _, label in pcw._BLOCKSIZE_CHOICES]
        self.assertEqual(
            labels,
            ["auto (let ZFS decide)", "512 bytes", "4096 bytes", "8192 bytes"],
        )
        for raw in ("9", "12", "13"):
            self.assertNotIn(raw, labels)
        self.assertEqual(
            pcw._BLOCKSIZE_BY_LABEL,
            {
                "auto (let ZFS decide)": None,
                "512 bytes": 9,
                "4096 bytes": 12,
                "8192 bytes": 13,
            },
        )
        self.assertEqual(pcw._format_blocksize(9), "512 bytes")
        self.assertEqual(pcw._format_blocksize(12), "4096 bytes")
        self.assertEqual(pcw._format_blocksize(13), "8192 bytes")

    def test_disk_toggle_updates_selection(self):
        pcw = _import_wizard()
        disks = [_disk("/dev/sda"), _disk("/dev/sdb")]
        results = _eligible(disks)
        state = pcw._WizardState(eligibility=results)
        store = FakeListStoreIterable(
            [
                [False, "ata-TESTsda", "10T", "", "sata", "eligible", True, None],
                [False, "ata-TESTsdb", "10T", "", "sata", "eligible", True, None],
            ]
        )
        calls = []
        pcw._on_disk_toggled(None, 1, store, state, lambda: calls.append(1))
        self.assertEqual(state.selected, [disks[1]])
        self.assertTrue(calls)

        # Toggling an ineligible row is refused.
        store.set_value(_Iter(0), pcw._COL_ELIGIBLE, False)
        pcw._on_disk_toggled(None, 0, store, state, lambda: None)
        self.assertEqual(state.selected, [disks[1]])

    def test_disk_toggle_clears_blocksize_override(self):
        pcw = _import_wizard()
        disks = [_disk("/dev/sda"), _disk("/dev/sdb")]
        results = _eligible(disks)
        state = pcw._WizardState(eligibility=results, blocksize_user_set=True)
        store = FakeListStoreIterable(
            [
                [False, "ata-TESTsda", "10T", "", "sata", "eligible", True, None],
                [False, "ata-TESTsdb", "10T", "", "sata", "eligible", True, None],
            ]
        )
        pcw._on_disk_toggled(None, 1, store, state, lambda: None)
        self.assertFalse(state.blocksize_user_set)


class _FakeCombo:
    """Records combo contents and activation for settings-page tests."""

    def __init__(self):
        self.items = []
        self.active = -1
        self.handlers = {}

    def append_text(self, text):
        self.items.append(text)

    def set_active(self, index):
        self.active = index

    def get_active_text(self):
        if 0 <= self.active < len(self.items):
            return self.items[self.active]
        return ""

    def set_tooltip_text(self, text):
        self.tooltip = text

    def connect(self, signal, handler, *args):
        self.handlers[signal] = (handler, args)

    def fire(self, signal, *extra):
        handler, args = self.handlers[signal]
        handler(self, *extra, *args)


class TestSettingsPageBlocksizeRecommendation(unittest.TestCase):
    """_refresh_settings probes disks and defaults the combo to the recommendation."""

    def _settings(self, pcw, disks, repository=None, profile=None):
        """Build the settings page; returns (state, ashift_combo, refresh)."""
        combos = []
        factory = MagicMock(side_effect=lambda: combos.append(_FakeCombo()) or combos[-1])
        state = _state(pcw, disks=disks)
        state.profile_name = "general"
        ctx = SimpleNamespace(
            profiles={"general": profile if profile is not None else GENERAL_PROFILE},
            existing_names=set(),
            repository=repository if repository is not None else MagicMock(),
        )
        with patch.object(pcw.Gtk, "ComboBoxText", factory):
            pcw._build_settings_page(MagicMock(), state, ctx, lambda: None)
        return state, combos[0], state.page_refresh["settings"]

    def test_defaults_combo_to_recommendation(self):
        pcw = _import_wizard()
        disks = [_disk("/dev/sda"), _disk("/dev/sdb")]
        repository = MagicMock()
        repository.get_device_label_ashift.return_value = None
        state, combo, refresh = self._settings(pcw, disks, repository)

        refresh()

        self.assertEqual(combo.active, 2)  # "4096 bytes"
        self.assertEqual(state.ashift, 12)
        repository.get_device_label_ashift.assert_called()
        hinted = any(
            "recommended pool blocksize for these disks: 4096 bytes" in str(call).lower()
            for call in pcw.Gtk.Label.return_value.set_text.call_args_list
        )
        self.assertTrue(hinted)

    def test_prior_pool_label_evidence_raises_recommendation(self):
        pcw = _import_wizard()
        disks = [_disk("/dev/sda", physical_sector=512), _disk("/dev/sdb", physical_sector=512)]
        repository = MagicMock()
        repository.get_device_label_ashift.return_value = 13
        state, combo, refresh = self._settings(pcw, disks, repository)

        refresh()

        self.assertEqual(combo.active, 3)  # "8192 bytes"
        self.assertEqual(state.ashift, 13)

    def test_all_512n_defaults_to_4096_bytes(self):
        # A 512 report cannot be distinguished from a lying 4K-native drive,
        # so the wizard never pre-selects 512 bytes automatically.
        pcw = _import_wizard()
        disks = [_disk("/dev/sda", physical_sector=512), _disk("/dev/sdb", physical_sector=512)]
        repository = MagicMock()
        repository.get_device_label_ashift.return_value = None
        state, combo, refresh = self._settings(pcw, disks, repository)

        refresh()

        self.assertEqual(combo.active, 2)  # "4096 bytes"
        self.assertEqual(state.ashift, 12)

    def test_user_override_survives_refresh(self):
        pcw = _import_wizard()
        disks = [_disk("/dev/sda"), _disk("/dev/sdb")]
        repository = MagicMock()
        repository.get_device_label_ashift.return_value = None
        state, combo, refresh = self._settings(pcw, disks, repository)

        refresh()
        self.assertEqual(state.ashift, 12)

        combo.active = 1  # user picks "512 bytes"
        combo.fire("changed")
        self.assertTrue(state.blocksize_user_set)
        self.assertEqual(state.ashift, 9)

        refresh()
        self.assertEqual(combo.active, 1)
        self.assertEqual(state.ashift, 9)

    def test_explicit_profile_blocksize_wins_over_recommendation(self):
        pcw = _import_wizard()
        disks = [_disk("/dev/sda", physical_sector=512), _disk("/dev/sdb", physical_sector=512)]
        repository = MagicMock()
        repository.get_device_label_ashift.return_value = 13  # recommendation: 8192
        profile = dict(GENERAL_PROFILE, blocksize="4096 bytes")
        state, combo, refresh = self._settings(pcw, disks, repository, profile)

        refresh()

        self.assertEqual(combo.active, 2)  # "4096 bytes" from the profile
        self.assertEqual(state.ashift, 12)

    def test_auto_profile_blocksize_leaves_choice_to_zfs(self):
        pcw = _import_wizard()
        disks = [_disk("/dev/sda"), _disk("/dev/sdb")]
        repository = MagicMock()
        repository.get_device_label_ashift.return_value = None
        profile = dict(GENERAL_PROFILE, blocksize="auto")
        state, combo, refresh = self._settings(pcw, disks, repository, profile)

        refresh()

        self.assertEqual(combo.active, 0)  # "auto (let ZFS decide)"
        self.assertIsNone(state.ashift)

    def test_profile_change_reapplies_profile_blocksize(self):
        pcw = _import_wizard()
        disks = [_disk("/dev/sda"), _disk("/dev/sdb")]
        repository = MagicMock()
        repository.get_device_label_ashift.return_value = None
        state, combo, refresh = self._settings(pcw, disks, repository)

        refresh()
        combo.active = 1  # user picks "512 bytes"
        combo.fire("changed")
        self.assertTrue(state.blocksize_user_set)

        # Switching profiles clears the override: the profile's own
        # blocksize (recommended here) applies again.
        pcw._on_profile_changed(MagicMock(), state, lambda: None)
        self.assertFalse(state.blocksize_user_set)

        refresh()
        self.assertEqual(combo.active, 2)
        self.assertEqual(state.ashift, 12)


class TestWizardStaticTooltips(unittest.TestCase):
    """Static tooltips across the wizard's pages and nav buttons."""

    def test_disk_table_headers_carry_tooltips(self):
        pcw = _import_wizard()
        expected = {"Use", "by-id", "Size", "Model", "Transport", "Status"}
        self.assertEqual(set(pcw._DISK_HEADER_TOOLTIP), expected)
        for title, tip in pcw._DISK_HEADER_TOOLTIP.items():
            self.assertTrue(tip and tip.strip(), f"{title} header tooltip is empty")

        state = _state(pcw)
        ctx = SimpleNamespace(repository=MagicMock())
        with patch.object(pcw, "set_column_header_tooltip") as recorder:
            pcw._build_disks_page(MagicMock(), state, ctx, lambda: None)

        recorded = [(c.args[1], c.args[2]) for c in recorder.call_args_list]
        self.assertEqual(
            [title for title, _tip in recorded],
            ["Use", "by-id", "Size", "Model", "Transport", "Status"],
        )
        for title, tip in recorded:
            self.assertTrue(tip and tip.strip(), f"{title} header tooltip is empty")

    def test_disk_table_attaches_cell_tooltips(self):
        """Ellipsized disk-table cells show their full text on hover."""
        pcw = _import_wizard()
        state = _state(pcw)
        ctx = SimpleNamespace(repository=MagicMock())
        with patch.object(pcw, "attach_cell_tooltips") as recorder:
            pcw._build_disks_page(MagicMock(), state, ctx, lambda: None)

        recorder.assert_called_once_with(
            pcw.Gtk.TreeView.return_value, pcw.Gtk.ListStore.return_value
        )

        # The five text renderers ellipsize (Use is a toggle); mock_gtk
        # shares one renderer instance.
        renderer = pcw.Gtk.CellRendererText.return_value
        ellipsize_calls = [
            c for c in renderer.set_property.call_args_list if c.args == ("ellipsize", 3)
        ]
        self.assertEqual(len(ellipsize_calls), 5)

    def test_topology_radios_carry_tooltips(self):
        pcw = _import_wizard()
        self.assertEqual(set(pcw._TOPOLOGY_RADIO_TOOLTIPS), set(pcw.TOPOLOGIES))
        for name, tip in pcw._TOPOLOGY_RADIO_TOOLTIPS.items():
            self.assertTrue(tip and tip.strip(), f"{name} radio tooltip is empty")
        self.assertTrue(pcw._RAID10_RADIO_TOOLTIP.strip())

        state = _state(pcw)
        ctx = SimpleNamespace(repository=MagicMock())
        pcw._build_topology_page(MagicMock(), state, ctx, lambda: None)

        # The first radio is built through the constructor, the rest through
        # new_from_widget — two different mocks under mock_gtk.
        radio_texts = [
            c.args[0] for c in pcw.Gtk.RadioButton.return_value.set_tooltip_text.call_args_list
        ] + [
            c.args[0]
            for c in (
                pcw.Gtk.RadioButton.new_from_widget.return_value.set_tooltip_text.call_args_list
            )
        ]
        for tip in list(pcw._TOPOLOGY_RADIO_TOOLTIPS.values()) + [pcw._RAID10_RADIO_TOOLTIP]:
            self.assertIn(tip, radio_texts)

    def test_settings_page_name_and_combos_carry_tooltips(self):
        pcw = _import_wizard()
        combos = []
        factory = MagicMock(side_effect=lambda: combos.append(_FakeCombo()) or combos[-1])
        state = _state(pcw)
        state.profile_name = "general"
        ctx = SimpleNamespace(
            profiles={"general": GENERAL_PROFILE},
            existing_names=set(),
            repository=MagicMock(),
        )
        with patch.object(pcw.Gtk, "ComboBoxText", factory):
            pcw._build_settings_page(MagicMock(), state, ctx, lambda: None)

        entry_texts = [
            c.args[0] for c in pcw.Gtk.Entry.return_value.set_tooltip_text.call_args_list
        ]
        self.assertTrue(any("Name for the new pool" in t for t in entry_texts))
        self.assertEqual(len(combos), 2)
        for combo in combos:
            self.assertTrue(
                combo.tooltip and combo.tooltip.strip(),
                "settings combo lacks a tooltip",
            )

    def test_review_typed_entry_and_nav_buttons_carry_tooltips(self):
        pcw = _import_wizard()
        state = _state(pcw)
        ctx = SimpleNamespace(repository=MagicMock())
        pcw._build_review_page(MagicMock(), state, ctx, lambda: None)

        entry_texts = [
            c.args[0] for c in pcw.Gtk.Entry.return_value.set_tooltip_text.call_args_list
        ]
        self.assertTrue(any("Safety confirmation" in t for t in entry_texts))

        app = _make_app()
        driver = _WizardDriver(pcw, [CANCEL])
        with _wizard_session(pcw, app, driver):
            pass
        nav_texts = [
            c.args[0]
            for c in driver.fake_dlg.add_button.return_value.set_tooltip_text.call_args_list
        ]
        self.assertIn("Return to the previous step", nav_texts)
        self.assertIn("Continue to the next step", nav_texts)
        self.assertTrue(any("Create the pool" in t for t in nav_texts))


class TestHandlerGuards(unittest.TestCase):
    """Early-return guards in on_disks_create_pool."""

    def test_two_node_compute_host_bails(self):
        pcw = _import_wizard()
        app = _make_app()
        nc = MagicMock()
        nc.is_two_node.return_value = True
        nc.is_storage_host.return_value = False
        with (
            patch.object(pcw, "node_config", nc),
            patch.object(pcw, "show_create_pool_wizard") as wiz,
            capture_logs() as logs,
        ):
            pcw.on_disks_create_pool(app)
        wiz.assert_not_called()
        self.assertEqual(app.dataset_runner.steps, [])
        self.assertFalse(app.ctx.zfs_repository.list_importable_pool_devices.called)
        self.assertTrue(
            any("storage host" in line for line in logs),
            logs,
        )

    def test_existing_names_include_registered_offline_pools(self):
        """Managed-pool scope: a registered-but-offline name cannot be shadowed."""
        pcw = _import_wizard()
        app = _make_app()
        app.config = {"pools": [{"name": "ghostpool", "offsite_candidate": False}]}
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with (
            patch.object(pcw, "node_config", nc),
            patch.object(pcw, "show_create_pool_wizard", return_value=None) as wiz,
        ):
            pcw.on_disks_create_pool(app)
        wiz.assert_called_once()
        existing_names = wiz.call_args[0][3]
        self.assertIn("ghostpool", existing_names)

    def test_lock_conflict_refuses_with_holder_detail(self):
        pcw = _import_wizard()
        app = _make_app()
        nc = MagicMock()
        nc.is_two_node.return_value = False
        zlm = MagicMock()
        zlm.acquire.side_effect = RuntimeError(
            "conflict: cannot acquire w lock on newpool: "
            "held by dataset='newpool' type=write pid=7 script=zfsdailybackup"
        )
        with (
            patch.object(pcw, "node_config", nc),
            patch.object(pcw, "zlm", zlm),
            patch.object(
                pcw, "show_create_pool_wizard", return_value=("newpool", ["zpool", "create"])
            ) as wiz,
            capture_logs() as logs,
        ):
            pcw.on_disks_create_pool(app)
        wiz.assert_called_once()
        self.assertTrue(
            any("cannot create pool 'newpool'" in line for line in logs)
            and any("script=zfsdailybackup" in line for line in logs),
            logs,
        )
        self.assertEqual(app.dataset_runner.steps, [])
        self.assertFalse(app.dataset_runner.running)
        zlm.release.assert_not_called()

    def test_no_eligible_disks_shows_info_dialog(self):
        pcw = _import_wizard()
        disk = _disk("/dev/sda")
        topo = TopologyNode(
            "pool1",
            "pool",
            "ONLINE",
            0,
            0,
            0,
            None,
            [TopologyNode("/dev/sda", "disk", "ONLINE", 0, 0, 0, None, [])],
        )
        app = _make_app(disks=[disk], topologies={"pool1": topo})
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with (
            patch.object(pcw, "node_config", nc),
            patch.object(pcw, "show_create_pool_wizard") as wiz,
            patch.object(pcw.Gtk, "MessageDialog") as msg_dialog,
            capture_logs(),
        ):
            pcw.on_disks_create_pool(app)
        wiz.assert_not_called()
        msg_dialog.assert_called_once()
        self.assertEqual(app.dataset_runner.steps, [])

    def test_wizard_cancel_runs_nothing(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(pcw, [CANCEL])
        with _wizard_session(pcw, app, driver):
            pass
        self.assertEqual(app.dataset_runner.steps, [])

    def test_no_pool_profiles_bails(self):
        pcw = _import_wizard()
        app = _make_app()
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with (
            patch.object(pcw, "node_config", nc),
            patch.object(pcw, "get_pool_profiles", return_value={}),
            patch.object(pcw, "show_create_pool_wizard") as wiz,
            capture_logs() as logs,
        ):
            pcw.on_disks_create_pool(app)
        wiz.assert_not_called()
        self.assertTrue(
            any("No pool profiles" in line for line in logs),
            logs,
        )

    def test_wizard_requires_profiles(self):
        pcw = _import_wizard()
        with capture_logs() as logs:
            result = pcw.show_create_pool_wizard(
                MagicMock(), eligibility=[], profiles={}, existing_names=set()
            )
        self.assertIsNone(result)
        self.assertTrue(any("WARN" in line for line in logs), logs)


class TestCreatePoolButtonSensitivity(unittest.TestCase):
    """update_disks_button_sensitivity gates the Create Pool button."""

    # The static PAGE_SPECS tooltip set_action_tooltip restores on clear.
    _CREATE_TOOLTIP = "Open the pool-creation wizard for the selected unused disks."

    def _make(self):
        dp = _import_disks_page()
        app = _make_app()
        app._disks_create_pool_btn = MagicMock()
        app._disks_create_pool_btn._action_tooltip = self._CREATE_TOOLTIP
        return dp, app

    def test_enabled_on_single_host(self):
        dp, app = self._make()
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with patch.object(dp, "node_config", nc):
            dp.update_disks_button_sensitivity(app)
        app._disks_create_pool_btn.set_sensitive.assert_called_with(True)
        app._disks_create_pool_btn.set_tooltip_text.assert_called_with(self._CREATE_TOOLTIP)

    def test_disabled_on_two_node_compute_host(self):
        dp, app = self._make()
        nc = MagicMock()
        nc.is_two_node.return_value = True
        nc.is_storage_host.return_value = False
        with patch.object(dp, "node_config", nc):
            dp.update_disks_button_sensitivity(app)
        app._disks_create_pool_btn.set_sensitive.assert_called_with(False)
        app._disks_create_pool_btn.set_tooltip_text.assert_called_with(
            "Pool creation is available only on the storage host"
        )

    def test_enabled_on_two_node_storage_host(self):
        dp, app = self._make()
        nc = MagicMock()
        nc.is_two_node.return_value = True
        nc.is_storage_host.return_value = True
        with patch.object(dp, "node_config", nc):
            dp.update_disks_button_sensitivity(app)
        app._disks_create_pool_btn.set_sensitive.assert_called_with(True)
        app._disks_create_pool_btn.set_tooltip_text.assert_called_with(self._CREATE_TOOLTIP)

    def test_stays_enabled_while_dataset_action_runs(self):
        """No global gate: pool creation stays clickable while actions run;
        a genuine lock conflict refuses at confirmation time instead."""
        dp, app = self._make()
        app.dataset_runner.running = True
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with patch.object(dp, "node_config", nc):
            dp.update_disks_button_sensitivity(app)
        app._disks_create_pool_btn.set_sensitive.assert_called_with(True)
        app._disks_create_pool_btn.set_tooltip_text.assert_called_with(self._CREATE_TOOLTIP)

    def test_compute_host_tooltip_takes_precedence(self):
        dp, app = self._make()
        nc = MagicMock()
        nc.is_two_node.return_value = True
        nc.is_storage_host.return_value = False
        with patch.object(dp, "node_config", nc):
            dp.update_disks_button_sensitivity(app)
        app._disks_create_pool_btn.set_sensitive.assert_called_with(False)
        app._disks_create_pool_btn.set_tooltip_text.assert_called_with(
            "Pool creation is available only on the storage host"
        )

    def test_works_before_dataset_actions_exists(self):
        """Regression: page creation runs before the window builds the tracker."""
        dp = _import_disks_page()
        create_btn = MagicMock()
        create_btn._action_tooltip = self._CREATE_TOOLTIP
        app = SimpleNamespace(
            disks_view=FakeTreeView(FakeListStoreIterable(), []),
            _disks_create_pool_btn=create_btn,
        )
        nc = MagicMock()
        nc.is_two_node.return_value = False
        with patch.object(dp, "node_config", nc):
            dp.update_disks_button_sensitivity(app)
        app._disks_create_pool_btn.set_sensitive.assert_called_with(True)
        app._disks_create_pool_btn.set_tooltip_text.assert_called_with(self._CREATE_TOOLTIP)


class TestWizardFlow(unittest.TestCase):
    """End-to-end handler flow with a scripted wizard dialog."""

    def test_happy_path_creates_pool(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        with _wizard_session(pcw, app, driver) as mock_zlm:
            self.assertEqual(driver.pages_seen, ["disks", "topology", "settings", "review"])
            expected = _expected_general_command()
            self.assertEqual(len(app.dataset_runner.steps), 1)
            self.assertEqual(app.dataset_runner.operation_detail, "Create Pool: newpool")
            step = app.dataset_runner.steps[0]
            self.assertEqual(step.command, expected)
            self.assertTrue(step.fatal)
            self.assertEqual(step.description, "Create pool newpool")
            mock_zlm.acquire.assert_called_once_with("newpool", "w", "Create pool newpool")
            app.ctx.zfs_repository.create_pool_dry_run.assert_called_once_with(expected)

            app.dataset_runner.finish()
            mock_zlm.release.assert_called_once_with("/lock/newpool")
        app._disks_inventory_cache.invalidate.assert_called_once()
        self.assertTrue(app._importable_pool_cache.invalidate.called)

    def test_registration_offer_yes_appends_to_registry(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        with _wizard_session(pcw, app, driver):
            yes = pcw.Gtk.ResponseType.YES
            with patch.object(
                pcw.Gtk,
                "MessageDialog",
                return_value=MagicMock(run=MagicMock(return_value=yes)),
            ):
                app.dataset_runner.finish()

        self.assertEqual(app.known_pools, [{"name": "newpool", "offsite_candidate": False}])

    def test_registration_offer_no_leaves_registry_empty(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        with _wizard_session(pcw, app, driver):
            no = pcw.Gtk.ResponseType.NO
            with patch.object(
                pcw.Gtk,
                "MessageDialog",
                return_value=MagicMock(run=MagicMock(return_value=no)),
            ):
                app.dataset_runner.finish()

        self.assertEqual(app.known_pools, [])

    def test_failed_create_logs_failed_and_skips_registration_offer(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        with _wizard_session(pcw, app, driver), capture_logs() as logs:
            with patch.object(pcw.Gtk, "MessageDialog") as mock_dialog:
                app.dataset_runner.finish(cancelled=False, rc=1)

        self.assertTrue(
            any("Create Pool failed for 'newpool' (rc=1)" in line for line in logs),
            logs,
        )
        self.assertFalse(any("Pool 'newpool' created" in line for line in logs), logs)
        mock_dialog.assert_not_called()
        self.assertEqual(app.known_pools, [])

    def test_minimum_disk_validation_blocks_next(self):
        pcw = _import_wizard()
        app = _make_app(disks=[_disk("/dev/sda")])
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,  # topology page: mirror needs 2 disks -> rejected
                CANCEL,
            ],
        )
        with _wizard_session(pcw, app, driver):
            pass
        self.assertEqual(driver.pages_seen, ["disks", "topology", "topology"])
        self.assertEqual(app.dataset_runner.steps, [])

    def test_typed_confirmation_mismatch_blocks_create(self):
        pcw = _import_wizard()
        app = _make_app()

        def _wrong_confirm(state):
            state.typed = "wrongname"
            return CREATE

        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                _wrong_confirm,
                CANCEL,
            ],
        )
        with _wizard_session(pcw, app, driver):
            pass
        self.assertEqual(
            driver.pages_seen,
            ["disks", "topology", "settings", "review", "review"],
        )
        self.assertEqual(app.dataset_runner.steps, [])

    def test_dry_run_failure_blocks_create(self):
        pcw = _import_wizard()
        app = _make_app()
        app.ctx.zfs_repository.create_pool_dry_run.return_value = (1, "invalid vdev")
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
                CANCEL,
            ],
        )
        with _wizard_session(pcw, app, driver):
            pass
        self.assertEqual(driver.pages_seen[-1], "review")
        self.assertEqual(app.dataset_runner.steps, [])

    def test_back_navigation(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                BACK,
                BACK,
                CANCEL,
            ],
        )
        with _wizard_session(pcw, app, driver):
            pass
        self.assertEqual(driver.pages_seen, ["disks", "topology", "disks", "disks"])

    def test_cancel_mid_wizard_runs_nothing(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                CANCEL,
            ],
        )
        with _wizard_session(pcw, app, driver):
            pass
        self.assertEqual(app.dataset_runner.steps, [])

    def test_prepare_review_command_build_failure(self):
        pcw = _import_wizard()
        state = _state(pcw, pool_name="newpool", topology="bogus")
        ctx = pcw._WizardContext(
            app=MagicMock(),
            profiles={"general": GENERAL_PROFILE},
            existing_names=set(),
            repository=MagicMock(),
        )
        pcw._prepare_review(state, ctx)
        self.assertEqual(state.dry_run_rc, 1)
        self.assertIn("could not build command", state.dry_run_output)
        ctx.repository.create_pool_dry_run.assert_not_called()

    def test_registration_skipped_when_already_registered(self):
        pcw = _import_wizard()
        app = _make_app()
        app.known_pools = [{"name": "newpool", "offsite_candidate": False}]
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        with _wizard_session(pcw, app, driver):
            with patch.object(pcw.Gtk, "MessageDialog") as msg_dialog:
                app.dataset_runner.finish()
        msg_dialog.assert_not_called()
        self.assertEqual(app.known_pools, [{"name": "newpool", "offsite_candidate": False}])

    def test_real_lock_acquire_and_release(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        import zfs_lock_manager

        with temp_lock_dir() as tmpdir:
            with patch.object(zfs_lock_manager, "node_config") as zlm_nc:
                zlm_nc.is_two_node.return_value = False
                zlm_nc.get_lock_authority_host.return_value = None
                with _wizard_session(pcw, app, driver, patch_zlm=False):
                    locks_dir = os.path.join(tmpdir, ".locks")
                    self.assertTrue(os.path.isdir(locks_dir))
                    self.assertEqual(len(app.dataset_runner.steps), 1)
                    self.assertNotEqual(os.listdir(locks_dir), [])
                    app.dataset_runner.finish()
                    self.assertEqual(os.listdir(locks_dir), [])


class TestIscsiEnrollmentOffer(unittest.TestCase):
    """offer_iscsi_enrollment wiring in the create-pool completion callback."""

    def _drive_success(self, two_node=False, storage_host=True, register_response=None):
        """Drive a successful create to completion.

        Returns (app, iscsi offer mock, proxmox offer mock).
        """
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        nc = MagicMock()
        nc.is_two_node.return_value = two_node
        nc.is_storage_host.return_value = storage_host
        dialog_patcher = patch.object(pcw.Gtk, "MessageDialog")
        if register_response is not None:
            dialog_patcher = patch.object(
                pcw.Gtk,
                "MessageDialog",
                return_value=MagicMock(run=MagicMock(return_value=register_response)),
            )
        with _wizard_session(pcw, app, driver):
            with (
                patch.object(pcw, "node_config", nc),
                patch.object(pcw, "offer_iscsi_enrollment") as offer,
                patch.object(pcw, "offer_proxmox_enrollment") as proxmox_offer,
                dialog_patcher,
                capture_logs(),
            ):
                app.dataset_runner.finish(rc=0)
        return app, offer, proxmox_offer

    def test_enrollment_offer_invoked_on_success_two_node_storage_host(self):
        app, offer, _proxmox = self._drive_success(two_node=True, storage_host=True)
        offer.assert_called_once()
        self.assertEqual(offer.call_args.args, (app, "newpool"))
        # The Proxmox offer is chained via the iSCSI enrollment's on_done
        # callback, not invoked directly alongside it.
        self.assertIn("on_done", offer.call_args.kwargs)

    def test_enrollment_offer_skipped_on_failed_create(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        nc = MagicMock()
        nc.is_two_node.return_value = True
        nc.is_storage_host.return_value = True
        with _wizard_session(pcw, app, driver):
            with (
                patch.object(pcw, "node_config", nc),
                patch.object(pcw, "offer_iscsi_enrollment") as offer,
                patch.object(pcw, "offer_proxmox_enrollment") as proxmox_offer,
                patch.object(pcw.Gtk, "MessageDialog"),
                capture_logs(),
            ):
                app.dataset_runner.finish(rc=1)
        offer.assert_not_called()
        proxmox_offer.assert_not_called()

    def test_enrollment_offer_skipped_in_single_node(self):
        _app, offer, _proxmox = self._drive_success(two_node=False)
        offer.assert_not_called()

    def test_enrollment_offer_invoked_when_registration_declined(self):
        """Declining the registry offer must not suppress the iSCSI offer."""
        app, offer, _proxmox = self._drive_success(
            two_node=True,
            register_response=3,  # Gtk.ResponseType.NO
        )
        self.assertEqual(app.known_pools, [])
        offer.assert_called_once()
        self.assertEqual(offer.call_args.args, (app, "newpool"))


class TestProxmoxEnrollmentOffer(unittest.TestCase):
    """offer_proxmox_enrollment wiring in the create-pool completion callback."""

    def test_proxmox_offer_chained_after_accepted_iscsi_enrollment(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        nc = MagicMock()
        nc.is_two_node.return_value = True
        nc.is_storage_host.return_value = True
        with _wizard_session(pcw, app, driver):
            with (
                patch.object(pcw, "node_config", nc),
                patch.object(pcw, "offer_iscsi_enrollment") as offer,
                patch.object(pcw, "offer_proxmox_enrollment") as proxmox_offer,
                patch.object(pcw.Gtk, "MessageDialog"),
                capture_logs(),
            ):
                app.dataset_runner.finish(rc=0)
                # offer_iscsi_enrollment is a MagicMock (truthy return) so the
                # wizard treats it as accepted: the Proxmox offer must not run
                # directly…
                proxmox_offer.assert_not_called()
                # …but the chained on_done callback invokes it after enrollment.
                offer.call_args.kwargs["on_done"]()
        proxmox_offer.assert_called_once_with(app, "newpool")

    def test_proxmox_offer_runs_directly_when_iscsi_offer_declined(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        nc = MagicMock()
        nc.is_two_node.return_value = True
        nc.is_storage_host.return_value = True
        with _wizard_session(pcw, app, driver):
            with (
                patch.object(pcw, "node_config", nc),
                patch.object(pcw, "offer_iscsi_enrollment", return_value=False) as offer,
                patch.object(pcw, "offer_proxmox_enrollment") as proxmox_offer,
                patch.object(pcw.Gtk, "MessageDialog"),
                capture_logs(),
            ):
                app.dataset_runner.finish(rc=0)
        offer.assert_called_once()
        proxmox_offer.assert_called_once_with(app, "newpool")

    def test_proxmox_offer_invoked_in_single_node(self):
        app, offer, proxmox_offer = TestIscsiEnrollmentOffer()._drive_success(two_node=False)
        offer.assert_not_called()
        proxmox_offer.assert_called_once_with(app, "newpool")

    def test_proxmox_offer_skipped_when_iscsi_enrollment_cancelled(self):
        pcw = _import_wizard()
        app = _make_app()
        driver = _WizardDriver(
            pcw,
            [
                lambda state: (_select_all(state), NEXT)[1],
                NEXT,
                lambda state: (_name_pool(state), NEXT)[1],
                lambda state: (_confirm(state), CREATE)[1],
            ],
        )
        nc = MagicMock()
        nc.is_two_node.return_value = True
        nc.is_storage_host.return_value = True
        with _wizard_session(pcw, app, driver):
            with (
                patch.object(pcw, "node_config", nc),
                patch.object(pcw, "offer_iscsi_enrollment") as offer,
                patch.object(pcw, "offer_proxmox_enrollment") as proxmox_offer,
                patch.object(pcw.Gtk, "MessageDialog"),
                capture_logs(),
            ):
                app.dataset_runner.finish(cancelled=True)
        offer.assert_not_called()
        proxmox_offer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
