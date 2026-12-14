"""Tests for the j22 GUI probe's ensure-precondition + resource sampling.

The probe runs inside the ITF guest against a real window; these unit
tests exercise the NEW logic — role-target emptiness classification,
the Add-control click, the max_create bound, and the /proc sampler —
against hand-rolled fakes bound to a bare GuiProbe instance
(``__new__`` + instance attributes).  mock_gtk patches product modules
through sys.modules and does not fit the probe, which binds ``self.Gtk``
directly; the fakes below mirror only the pieces the ensure path walks.
"""

from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SURVEY_DIR = os.path.realpath(os.path.join(TESTS_DIR, "..", "integrated", "survey"))
if SURVEY_DIR not in sys.path:
    sys.path.insert(0, SURVEY_DIR)

import gui_probe

# ---------------------------------------------------------------------------
# Fakes: just enough widget surface for walk/treeviews/_button_by_label
# ---------------------------------------------------------------------------


class FakeWidget:
    """Anything walk() can descend into (the Gtk.Container stand-in)."""

    def __init__(self, *children):
        self._children = list(children)

    def foreach(self, cb):
        for child in self._children:
            cb(child)


class FakeStore:
    def __init__(self, rows=0, values=None):
        self.n = rows
        self._values = values

    def iter_n_children(self, _parent):
        return self.n

    def iter_nth_child(self, _parent, index):
        return ("iter", index) if index < self.n else None

    def get_path(self, it):
        return SimpleNamespace(to_string=lambda: str(it[1]))

    def get_n_columns(self):
        if self._values:
            return len(self._values[0])
        return 1

    def get_value(self, it, col_idx):
        if self._values is not None:
            return self._values[it[1]][col_idx]
        return ""

    def get_column_type(self, _n):
        return SimpleNamespace(name="gchararray")


class FakeSelection:
    def __init__(self):
        self.count = 0

    def unselect_all(self):
        self.count = 0

    def select_path(self, _path):
        self.count += 1

    def count_selected_rows(self):
        return self.count


class FakeTreeView(FakeWidget):
    def __init__(self, store):
        super().__init__()
        self._store = store
        self._selection = FakeSelection()

    def get_model(self):
        return self._store

    def get_selection(self):
        return self._selection

    def get_columns(self):
        return []

    def queue_draw(self):
        pass


class FakeButton(FakeWidget):
    def __init__(self, label, on_click=None, sensitive=True):
        super().__init__()
        self.label = label
        self.clicks = 0
        self._on_click = on_click
        self._sensitive = sensitive

    def get_label(self):
        return self.label

    def get_sensitive(self):
        return self._sensitive

    def clicked(self):
        self.clicks += 1
        if self._on_click is not None:
            self._on_click()


class FakeRadio:
    def __init__(self, active=False, on_activate=None):
        self._active = active
        self._on_activate = on_activate

    def get_active(self):
        return self._active

    def set_active(self, value):
        self._active = bool(value)
        if self._active and self._on_activate is not None:
            self._on_activate()


class FakeCellRendererToggle:
    def __init__(self, activatable=True):
        self._activatable = activatable
        self.emitted = []

    def get_activatable(self):
        return self._activatable

    def emit(self, signal, path):
        self.emitted.append((signal, path))


class FakeCellRendererText:
    pass


class FakeColumn:
    def __init__(self, *cells):
        self._cells = list(cells)

    def get_cells(self):
        return self._cells


class ToggleTreeView(FakeTreeView):
    """A view whose single column holds one toggle renderer."""

    def __init__(self, store, *renderers):
        super().__init__(store)
        self._renderers = renderers

    def get_columns(self):
        return [FakeColumn(*self._renderers)]


class FakeWindow(FakeWidget):
    @staticmethod
    def list_toplevels():
        return []


FAKE_GTK = SimpleNamespace(
    Container=FakeWidget,
    TreeView=FakeTreeView,
    Button=FakeButton,
    Window=FakeWindow,
    CellRendererToggle=FakeCellRendererToggle,
    CellRendererText=FakeCellRendererText,
)


def make_probe(page_widget, action_box=None):
    """A bare probe wired to fakes — no GTK, no display, no product import."""
    probe = gui_probe.GuiProbe.__new__(gui_probe.GuiProbe)
    probe.Gtk = FAKE_GTK
    probe.win = SimpleNamespace(
        stack=SimpleNamespace(
            get_child_by_name=lambda _name: page_widget,
            set_visible_child_name=lambda _name: None,
            get_visible_child_name=lambda: "retention",
        ),
        sidebar=SimpleNamespace(emit=lambda *_a: None),
        _page_rows={"retention": object()},
        action_box=action_box,
    )
    probe.pump = lambda rounds=10: None
    probe.dialog_log = []
    probe._ensure_created = {}
    return probe


# ---------------------------------------------------------------------------
# Role-target emptiness classification
# ---------------------------------------------------------------------------


def test_role_target_empty_first_view_and_walk_semantics():
    filled = FakeTreeView(FakeStore(rows=2))
    empty = FakeTreeView(FakeStore(rows=0))
    probe = make_probe(FakeWidget(filled, empty))
    # views[0] has rows: select-family satisfied; the second view being
    # empty blocks only select-second.
    assert probe._role_target_empty("retention", "select-first") is False
    assert probe._role_target_empty("retention", "select-second") is True
    # Walk roles look at ANY view with rows.
    assert probe._role_target_empty("retention", "edit-cell") is False
    assert probe._role_target_empty("retention", "toggle-active") is False


def test_role_target_empty_when_all_views_empty():
    probe = make_probe(FakeWidget(FakeTreeView(FakeStore(0))))
    for role in (
        "select-first",
        "select-second",
        "select-multi",
        "toggle-active",
        "edit-cell",
        "edit-spin-cell",
        "expand-first",
    ):
        assert probe._role_target_empty("retention", role) is True, role


def test_role_target_empty_no_treeview_is_not_ensure_target():
    # A page with no treeview is the census-dumped FAILURE condition —
    # never an ensure target (False, so ensure declines to act).
    probe = make_probe(FakeWidget())
    assert probe._role_target_empty("backup", "select-first") is False


# ---------------------------------------------------------------------------
# ensure_precondition
# ---------------------------------------------------------------------------


def test_ensure_clicks_add_and_unblocks_the_role():
    store = FakeStore(0)
    view = FakeTreeView(store)

    def add_policy():
        store.n += 1

    button = FakeButton("Add Policy", on_click=add_policy)
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(button))

    ensured = probe.ensure_precondition("retention", "select-first")
    assert ensured == "Add Policy"
    assert button.clicks == 1
    assert store.n == 1
    assert probe._role_target_empty("retention", "select-first") is False
    assert any("ensure:" in entry for entry in probe.dialog_log)
    # The role now completes instead of blocking.
    detail = probe.run_widget_role("retention", "select-first")
    assert not detail.startswith("blocked")
    assert detail == "selected 1 row(s)"


def test_ensure_click_without_row_creation_keeps_blocked():
    # A decline-profile dialog answer, simulated: the click happens but
    # no row appears — the role must keep its normal blocked verdict.
    button = FakeButton("Add Policy")  # no on_click -> nothing created
    view = FakeTreeView(FakeStore(0))
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(button))

    ensured = probe.ensure_precondition("retention", "select-first")
    assert ensured == "Add Policy"
    assert probe.run_widget_role("retention", "select-first") == "blocked: no rows to select"


def test_ensure_respects_max_create_bound():
    button = FakeButton("Add Policy")
    view = FakeTreeView(FakeStore(0))
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(button))

    for _ in range(3):  # the catalog's retention max_create
        assert probe.ensure_precondition("retention", "select-first") == "Add Policy"
    assert button.clicks == 3
    # The fourth attempt declines with a logged reason, not a click.
    assert probe.ensure_precondition("retention", "select-first") is None
    assert button.clicks == 3
    assert any("max_create reached" in entry for entry in probe.dialog_log)


def test_ensure_no_ops_when_target_not_empty():
    store = FakeStore(1)
    button = FakeButton("Add Policy")
    probe = make_probe(FakeWidget(FakeTreeView(store)), action_box=FakeWidget(button))
    assert probe.ensure_precondition("retention", "select-first") is None
    assert button.clicks == 0


def test_ensure_skips_pages_without_a_spec():
    # An Add button present on a page with no ensure spec (pools — whose rows
    # come from live ZFS pools): the page lookup fails before any button is
    # considered.
    button = FakeButton("Add")
    view = FakeTreeView(FakeStore(0))
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(button))
    assert probe.ensure_precondition("pools", "select-first") is None
    assert button.clicks == 0


def test_ensure_skips_non_row_roles():
    button = FakeButton("Add Policy")
    view = FakeTreeView(FakeStore(0))
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(button))
    for role in ("set-entry", "cycle-combo", "toggle-check", "navigate", "toggle-dry-run"):
        assert probe.ensure_precondition("retention", role) is None, role
    assert button.clicks == 0


def test_ensure_missing_button_stays_blocked_not_failed():
    view = FakeTreeView(FakeStore(0))
    probe = make_probe(FakeWidget(view), action_box=FakeWidget())  # no button
    assert probe.ensure_precondition("retention", "select-first") is None
    assert any("no 'Add Policy' button" in entry for entry in probe.dialog_log)
    assert probe.run_widget_role("retention", "select-first") == "blocked: no rows to select"


def test_execute_prepends_ensure_marker_to_detail():
    store = FakeStore(0)
    view = FakeTreeView(store)
    button = FakeButton("Add Policy", on_click=lambda: setattr(store, "n", store.n + 1))
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(button))
    rec = probe.execute(
        {
            "id": "gui-w-retention-select-policy",
            "kind": "gui-widget",
            "name": "select a retention policy row",
            "page": "retention",
            "profile": "accept",
        }
    )
    assert rec["verdict"] == "pass"
    assert rec["detail"] == "[ensure:Add Policy] selected 1 row(s)"
    assert any("ensure:" in entry for entry in rec["dialogs"])


# ---------------------------------------------------------------------------
# Resource sampling (report-only leak tracking)
# ---------------------------------------------------------------------------


def test_sample_resources_reads_a_fabricated_proc(tmp_path):
    (tmp_path / "status").write_text("Name:\tpython3\nVmSize:\t   99999 kB\nVmRSS:\t   12345 kB\n")
    fd_dir = tmp_path / "fd"
    fd_dir.mkdir()
    for n in range(3):
        (fd_dir / str(n)).touch()
    sample = gui_probe.sample_resources(str(tmp_path))
    assert sample == {"vmrss_kb": 12345, "fds": 3}


def test_sample_resources_unreadable_proc_yields_nones(tmp_path):
    assert gui_probe.sample_resources(str(tmp_path / "nope")) == {
        "vmrss_kb": None,
        "fds": None,
    }


def test_results_log_leaves_crash_resume_neutral(tmp_path):
    path = str(tmp_path / "results.jsonl")
    results = gui_probe.Results(path, path + ".started")
    results.log({"event": "resources", "phase": "start", "vmrss_kb": 1, "fds": 2})
    results.mark_started("op-1")
    results.record({"id": "op-1", "verdict": "pass", "detail": ""})
    # A fresh reader (the crash-resume path) sees only the verdict.
    reloaded = gui_probe.Results(path, path + ".started")
    assert set(reloaded.verdicts) == {"op-1"}
    assert reloaded.started == {"op-1"}
    with open(path, encoding="utf-8") as f:
        assert json.loads(f.readline())["event"] == "resources"


# ---------------------------------------------------------------------------
# comp_backup_edit_dirty_save_revert (the double-flip order-safety fix)
# ---------------------------------------------------------------------------


def _dirty_composite_probe(toggle, dirty_states):
    view = ToggleTreeView(FakeStore(1), toggle)
    save = FakeButton("Save Config")
    revert = FakeButton("Revert Config")
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(save, revert))
    probe.win._page_rows["backup"] = object()  # navigate() needs the row
    shown = ["backup"]
    probe.win.stack.set_visible_child_name = lambda n: shown.__setitem__(0, n)
    probe.win.stack.get_visible_child_name = lambda: shown[0]
    it = iter(dirty_states)
    probe._page_dirty = lambda _page: next(it)
    return probe, save, revert


def test_backup_dirty_composite_single_flip_when_entry_clean():
    toggle = FakeCellRendererToggle()
    probe, save, revert = _dirty_composite_probe(toggle, [True, False])
    ok, detail = probe.comp_backup_edit_dirty_save_revert()
    assert ok is True, detail
    assert "dirty after toggle=True" in detail
    assert len(toggle.emitted) == 1  # one flip was enough
    assert save.clicks == 1 and revert.clicks == 1


def test_backup_dirty_composite_flips_again_when_prior_item_left_clean():
    # Order-safety regression (live run-20261124-121057): a prior item
    # toggled row 0's active cell and left it unsaved, so this
    # composite's own flip RESTORED the saved state — legitimately
    # clean.  The composite must flip once more before judging.
    toggle = FakeCellRendererToggle()
    probe, _save, _revert = _dirty_composite_probe(toggle, [False, True, False])
    ok, detail = probe.comp_backup_edit_dirty_save_revert()
    assert ok is True, detail
    assert len(toggle.emitted) == 2  # the double flip
    assert "dirty after toggle=True" in detail


def test_backup_dirty_composite_fails_when_never_dirty():
    # Two flips and still clean: the dirty predicate genuinely never
    # moved — an honest failure, not a blocked.
    toggle = FakeCellRendererToggle()
    probe, _save, _revert = _dirty_composite_probe(toggle, [False, False, False])
    ok, detail = probe.comp_backup_edit_dirty_save_revert()
    assert ok is False
    assert "dirty after toggle=False" in detail


def test_backup_dirty_composite_blocked_without_toggles():
    view = ToggleTreeView(FakeStore(1), FakeCellRendererToggle(activatable=False))
    probe, _save, _revert = _dirty_composite_probe(FakeCellRendererToggle(), [True, False])
    # Rebuild the probe's page with the non-activatable view.
    probe.win.stack.get_child_by_name = lambda _name: FakeWidget(view)
    ok, detail = probe.comp_backup_edit_dirty_save_revert()
    assert ok is True and detail.startswith("blocked: no activatable toggle")


# ---------------------------------------------------------------------------
# Multi-view targeting, async readiness, and expanded ensure preconditions
# ---------------------------------------------------------------------------


def _wire_page(probe, page_name):
    """Make navigate(page_name) succeed on a bare fake probe."""
    probe.win._page_rows[page_name] = object()
    shown = [page_name]
    probe.win.stack.set_visible_child_name = lambda n: shown.__setitem__(0, n)
    probe.win.stack.get_visible_child_name = lambda: shown[0]


def test_resolve_view_uses_primary_attr_for_disks_memory_and_checkagainst():
    empty_enclosures = FakeTreeView(FakeStore(0))
    filled_disks = FakeTreeView(FakeStore(3))
    probe = make_probe(FakeWidget(empty_enclosures, filled_disks))
    probe.win.disks_view = filled_disks

    assert probe._resolve_view("disks", "select-first") is filled_disks
    assert probe._role_target_empty("disks", "select-first") is False
    assert probe.run_widget_role("disks", "select-first") == "selected 1 row(s)"
    assert probe.run_widget_role("disks", "select-multi") == "selected 2 row(s)"

    # Performance page: L2ARC/SLOG/Enclosures precede the Blocksize scan.
    empty_l2 = FakeTreeView(FakeStore(0))
    filled_chain = FakeTreeView(FakeStore(4))
    probe_mem = make_probe(FakeWidget(empty_l2, filled_chain))
    probe_mem.win._alignment_chain_view = filled_chain
    assert probe_mem._resolve_view("memory", "select-first") is filled_chain
    assert probe_mem.run_widget_role("memory", "select-first") == "selected 1 row(s)"

    # Check Against: filled read-only backup-derived view does not mask empty _ca_view.
    filled_derived = FakeTreeView(FakeStore(2))
    empty_user = FakeTreeView(FakeStore(0))
    probe_ca = make_probe(FakeWidget(filled_derived, empty_user))
    probe_ca.win._ca_view = empty_user
    assert probe_ca._role_target_empty("checkagainst", "select-first") is True
    assert probe_ca._role_target_empty("checkagainst", "edit-cell") is True
    assert probe_ca.run_widget_role("checkagainst", "edit-cell") == "blocked: no rows to edit"


def test_resolve_view_falls_back_to_first_view_when_attr_absent():
    first = FakeTreeView(FakeStore(1))
    second = FakeTreeView(FakeStore(0))
    probe = make_probe(FakeWidget(first, second))
    assert probe._resolve_view("disks", "select-first") is first
    assert probe._resolve_view("pools", "select-second") is second


def test_dashboard_placeholder_row_counts_as_empty():
    placeholder = FakeStore(1, values=[["No tasks", "", "", "", "", "", "", ""]])
    real_task = FakeStore(
        1, values=[["2026-12-13", "backup", "root-backup", "OK", "completed", "", "", ""]]
    )
    view = FakeTreeView(placeholder)
    probe = make_probe(FakeWidget(view))
    probe.win.dashboard_tasks_view = view
    assert probe._role_target_empty("dashboard", "select-first") is True

    view._store = real_task
    assert probe._role_target_empty("dashboard", "select-first") is False


def test_wait_for_page_ready_activates_alignment_radio_and_waits():
    chain_store = FakeStore(0)
    chain_view = FakeTreeView(chain_store)
    probe = make_probe(FakeWidget(FakeTreeView(FakeStore(0)), chain_view))
    probe.win._alignment_chain_view = chain_view
    probe.win._alignment_refresh_pending = False

    def on_activate():
        probe.win._alignment_refresh_pending = True

    align_radio = FakeRadio(active=False, on_activate=on_activate)
    probe.win._memory_view_radios = {"charts": FakeRadio(active=True), "alignment": align_radio}

    pumps = [0]

    def pump(_rounds=10):
        pumps[0] += 1
        if probe.win._alignment_refresh_pending and pumps[0] >= 3:
            chain_store.n = 5
            probe.win._alignment_refresh_pending = False

    probe.pump = pump
    probe._wait_for_page_ready("memory", "select-first", timeout_s=1.0)
    assert align_radio.get_active() is True
    assert probe.win._alignment_refresh_pending is False
    assert chain_store.n == 5


def test_wait_for_page_ready_waits_for_disks_dashboard_and_schedule():
    # Disks cache async wait
    disks_store = FakeStore(0)
    disks_view = FakeTreeView(disks_store)
    probe = make_probe(FakeWidget(disks_view))
    probe.win.disks_view = disks_view
    cache = SimpleNamespace(_refreshing=True)
    probe.win._disks_inventory_cache = cache

    calls = [0]

    def pump_disks(_rounds=10):
        calls[0] += 1
        if calls[0] >= 2:
            disks_store.n = 2
            cache._refreshing = False

    probe.pump = pump_disks
    probe._wait_for_page_ready("disks", "select-first", timeout_s=1.0)
    assert cache._refreshing is False
    assert disks_store.n == 2

    # Schedule async wait + bounded timeout safety
    probe.win._schedule_refresh_in_progress = True
    probe.pump = lambda rounds=10: None
    # Must return promptly at the timeout cap instead of hanging.
    probe._wait_for_page_ready("schedule", "select-first", timeout_s=0.01)
    assert probe.win._schedule_refresh_in_progress is True


def test_ensure_forces_accept_profile_and_restores_item_profile():
    store = FakeStore(0)
    view = FakeTreeView(store)
    observed = []

    def on_add():
        observed.append((probe.profile, probe._ensure_dialog_entry_text))
        if probe.profile == "accept":
            store.n += 1

    button = FakeButton("Add Policy", on_click=on_add)
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(button))
    probe.profile = "cancel"
    probe.dialog_budget = 6

    ensured = probe.ensure_precondition("retention", "select-first")
    assert ensured == "Add Policy"
    assert observed == [("accept", None)]
    assert probe.profile == "cancel"
    assert probe.dialog_budget == 6
    assert store.n == 1


def test_ensure_retention_falls_back_to_add_bucket_when_policy_adds_no_rows():
    store = FakeStore(0)
    view = FakeTreeView(store)
    seen = []

    add_policy = FakeButton("Add Policy", on_click=lambda: seen.append(("policy", probe.profile)))

    def on_add_bucket():
        seen.append(("bucket", probe.profile, probe._ensure_dialog_entry_text))
        store.n += 1

    add_bucket = FakeButton("Add Bucket", on_click=on_add_bucket)
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(add_policy, add_bucket))
    probe.profile = "decline"

    ensured = probe.ensure_precondition("retention", "edit-spin-cell")
    assert ensured == "Add Bucket"
    assert seen == [("policy", "accept"), ("bucket", "accept", "x")]
    assert probe.profile == "decline"
    assert store.n == 1


def test_ensure_clicks_page_scoped_add_on_backup_and_offsite():
    store = FakeStore(0)
    view = FakeTreeView(store)
    add_btn = FakeButton("Add", on_click=lambda: setattr(store, "n", store.n + 1))
    # Action panel holds "Add Profile to Schedule" — page-scoped lookup must
    # find the exact inline "Add" inside the page widget instead.
    action_btn = FakeButton("Add Profile to Schedule")
    probe = make_probe(FakeWidget(view, add_btn), action_box=FakeWidget(action_btn))

    assert probe.ensure_precondition("backup", "select-first") == "Add"
    assert add_btn.clicks == 1
    assert action_btn.clicks == 0
    assert store.n == 1

    store.n = 0
    assert probe.ensure_precondition("offsite", "edit-cell") == "Add"
    assert add_btn.clicks == 2
    assert store.n == 1


def test_ensure_state_seeds_multiple_rows_for_select_multi_and_handles_errors():
    store = FakeStore(0)
    view = FakeTreeView(store)
    probe = make_probe(FakeWidget(view))
    probe.win.logs_view = view
    seeded = []

    def fake_seed(page):
        seeded.append(page)
        store.n += 1
        return "session-log"

    probe._ensure_state_row = fake_seed
    ensured = probe.ensure_precondition("logs", "select-multi")
    assert ensured == "session-log"
    assert seeded == ["logs", "logs"]
    assert store.n == 2
    assert probe.run_widget_role("logs", "select-multi") == "selected 2 row(s)"

    # Exceptions inside state seeding stay fail-soft (blocked, not raised).
    empty_view = FakeTreeView(FakeStore(0))
    probe2 = make_probe(FakeWidget(empty_view))
    probe2.win.logs_view = empty_view

    def boom(_page):
        raise OSError("disk full")

    probe2._ensure_state_row = boom
    assert probe2.ensure_precondition("logs", "select-first") is None
    assert any("state seed failed" in entry for entry in probe2.dialog_log)


def test_execute_keeps_blocked_verdict_when_ensure_fails_to_add_row():
    # Regression: prepending "[ensure:...]" before checking startswith("blocked")
    # previously converted an unsuccessful ensure into a false "pass".
    view = FakeTreeView(FakeStore(0))
    button = FakeButton("Add Policy")  # no row created
    probe = make_probe(FakeWidget(view), action_box=FakeWidget(button))
    rec = probe.execute(
        {
            "id": "gui-w-retention-select-policy",
            "kind": "gui-widget",
            "name": "select a retention policy row",
            "page": "retention",
            "profile": "cancel",
        }
    )
    assert rec["verdict"] == "blocked"
    assert rec["detail"] == "[ensure:Add Policy] blocked: no rows to select"


def test_composites_use_primary_view_and_preconditions():
    # Disks composite skips empty enclosures_view and selects from disks_view.
    enclosures = FakeTreeView(FakeStore(0))
    disks = FakeTreeView(FakeStore(2))
    wipe_btn = FakeButton("Wipe Labels", sensitive=False)
    probe = make_probe(FakeWidget(enclosures, disks), action_box=FakeWidget(wipe_btn))
    probe.win.disks_view = disks
    _wire_page(probe, "disks")
    rec = probe.execute(
        {
            "id": "gui-c-disks-selection-drives-wipe",
            "kind": "gui-composite",
            "name": "disk selection drives Wipe Labels sensitivity",
            "page": "disks",
            "profile": "decline",
        }
    )
    assert rec["verdict"] == "pass"
    assert "blocked" not in rec["detail"]

    # Logs composite invokes state ensure when logs_store starts empty.
    logs_store = FakeStore(0)
    logs_view = FakeTreeView(logs_store)
    del_btn = FakeButton("Delete Selected", sensitive=True)
    probe_logs = make_probe(FakeWidget(logs_view), action_box=FakeWidget(del_btn))
    probe_logs.win.logs_view = logs_view
    _wire_page(probe_logs, "logs")
    probe_logs._ensure_state_row = lambda _p: (
        setattr(logs_store, "n", logs_store.n + 1) or "session-log"
    )
    rec_logs = probe_logs.execute(
        {
            "id": "gui-c-logs-selection-drives-delete",
            "kind": "gui-composite",
            "name": "log selection drives Delete Selected",
            "page": "logs",
            "profile": "decline",
        }
    )
    assert rec_logs["verdict"] == "pass"
    assert logs_store.n == 1
    assert "blocked" not in rec_logs["detail"]

    # A genuinely blocked composite is reported as "blocked", not "pass".
    empty_logs = FakeTreeView(FakeStore(0))
    probe_blk = make_probe(FakeWidget(empty_logs), action_box=FakeWidget(del_btn))
    probe_blk.win.logs_view = empty_logs
    _wire_page(probe_blk, "logs")
    probe_blk._ensure_state_row = lambda _p: None
    rec_blk = probe_blk.execute(
        {
            "id": "gui-c-logs-selection-drives-delete",
            "kind": "gui-composite",
            "name": "log selection drives Delete Selected",
            "page": "logs",
            "profile": "decline",
        }
    )
    assert rec_blk["verdict"] == "blocked"


def test_cleanup_ensured_artifacts_removes_probe_logs(tmp_path):
    log_a = tmp_path / "2026-12-13_00-00-01_backup_profile-survey-ensure-1.log"
    log_a.write_text("hi\n", encoding="utf-8")
    probe = make_probe(FakeWidget())
    probe._record_ensured_log(str(log_a))
    probe._record_ensured_log(str(tmp_path / "already-deleted.log"))
    probe.cleanup_ensured_artifacts()
    assert not log_a.exists()
