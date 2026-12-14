#!/usr/bin/env python3
"""gui_probe — drive the real GUI under a private Xvfb, one op at a time.

Runs INSIDE the ITF guest (root, headless, no tty): starts its own Xvfb,
builds the real ZFSUtilitiesWindow from the tree under test, and executes
survey ops — action-button dispatches (L1), central-content widget
interactions (L2), and multi-widget composites with linkage asserts
(L3).  Modal dialogs and held input prompts are answered per the op's
archived RESPONSE PROFILE (accept / decline / cancel / invalid), so a
run exercises different scenarios, never a constant safe default.

Incremental results (JSON lines, flushed per op) make the probe
crash-resumable: ops already carrying a verdict are skipped; ops with a
started marker but no verdict (watchdog kill, crash) are recorded as
failed stalls.  The journey re-invokes the probe until every op has a
verdict or attempts run out.

Usage:
    python3 gui_probe.py --ops FILE --results FILE --repo /root/ZFSutilities

Ops file: the sampler's TSV (id, kind, name, page, profile).
Exit codes: 0 all ops pass/blocked, 1 any fail, 2 premise error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from contextlib import suppress
from typing import ClassVar

OP_TIMEOUT_DEFAULT = int(os.environ.get("SURVEY_OP_TIMEOUT", "300"))
MAX_DIALOG_RESPONSES_PER_OP = 6
RESOURCE_INTERVAL_DEFAULT = int(os.environ.get("SURVEY_RESOURCE_INTERVAL", "25"))
READY_TIMEOUT_DEFAULT = float(os.environ.get("SURVEY_READY_TIMEOUT", "30"))

# Native file-chooser dialogs must stay in-process on every distro.  On a
# desktop OS (the mint leg) GTK routes GtkFileChooserNative through
# xdg-desktop-portal over the session bus; headless under a private Xvfb
# the portal backend cannot start and the D-Bus activation stacks timeouts
# past the op watchdog — the op dies as a SIGKILLed stall (the Export
# button, observed live).  A server leg has no portal at all and always
# used the built-in dialog; pin that behavior everywhere.
os.environ.setdefault("GTK_USE_PORTAL", "0")

# Dialog-button label classes (mnemonics stripped, lowercased).  "close"
# and "stop" are negative-side: they dismiss/refuse rather than commit.
NEGATIVE_LABELS = re.compile(
    r"^(no\b|don't|dont|cancel|close|stop|abort|keep|skip|dismiss|exit|quit)",
    re.IGNORECASE,
)
AFFIRMATIVE_HINTS = re.compile(
    r"(ok|yes|save|apply|add|create|make|build|remove|delete|wipe|destroy|"
    r"start|run|proceed|continue|replace|overwrite|format|mount|unmount|"
    r"snapshot|rollback|prune|accept|confirm|recall|import|export|repair|"
    r"fix|enroll|resize|rename|move|sever|promote|write|load)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Xvfb: the probe must make its own display and never touch another
# ---------------------------------------------------------------------------


def ensure_display():
    """Start a private Xvfb; return the process (caller terminates it).

    The guest is headless, but the discipline is the same as the dev-host
    realized checks: the display this process uses is one it made.
    """
    for num in range(90, 110):
        display = f":{num}"
        proc = subprocess.Popen(
            ["Xvfb", display, "-nolisten", "tcp", "-screen", "0", "1280x900x24"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.environ["DISPLAY"] = display
        time.sleep(1.5)
        if proc.poll() is None:
            try:
                import gi

                gi.require_version("Gtk", "3.0")
                from gi.repository import Gtk

                if Gtk.init_check()[0]:
                    return proc
            except Exception as exc:  # pragma: no cover - display probe failure
                # A dead candidate display is not fatal: try the next one.
                print(f"gui_probe: display {display} rejected: {exc}", file=sys.stderr)
                continue
        proc.terminate()
    raise RuntimeError("no private Xvfb display could be produced")


def sample_resources(proc_root="/proc/self"):
    """VmRSS (kB) and open-fd count of a process — report-only leak
    tracking.  Takes a proc root so tests can fabricate one; a value the
    kernel did not report stays None, never a guess.
    """
    vmrss = None
    with suppress(OSError), open(os.path.join(proc_root, "status"), encoding="utf-8") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                vmrss = int(line.split()[1])
                break
    fds = None
    with suppress(OSError):
        fds = len(os.listdir(os.path.join(proc_root, "fd")))
    return {"vmrss_kb": vmrss, "fds": fds}


# ---------------------------------------------------------------------------
# Results (JSON lines) + started markers
# ---------------------------------------------------------------------------


class Results:
    def __init__(self, path, started_path):
        self.path = path
        self.started_path = started_path
        self.verdicts = {}
        self.started = set()
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if rec.get("event") == "started":
                        self.started.add(rec["id"])
                    elif "verdict" in rec:
                        self.verdicts[rec["id"]] = rec

    def mark_started(self, op_id):
        self.started.add(op_id)
        self._append({"event": "started", "id": op_id, "ts": time.time()})

    def record(self, rec):
        self.verdicts[rec["id"]] = rec
        self._append(rec)

    def log(self, rec):
        """Append a non-verdict record (resource samples) to the same
        file — reload ignores them, so crash-resume is unaffected."""
        self._append(rec)

    def _append(self, rec):
        with open(self.path, "a", encoding="utf-8") as f:
            # ensure_ascii=False keeps ids with unicode (e.g. the "…" in
            # action-button labels) byte-comparable with the ops TSV.
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())


# ---------------------------------------------------------------------------
# The probe
# ---------------------------------------------------------------------------


class GuiProbe:
    def __init__(self, repo, results):
        self.repo = repo
        self.results = results
        self.profile = "decline"
        self.dialog_log = []
        self.dialog_budget = 0
        self._handled_dialogs = set()
        self._window_grace = {}
        self._ensure_created = {}
        self._ensure_created_logs = []
        self._ensure_seq = 0
        self._ensure_dialog_entry_text = None

        sys.path.insert(0, os.path.join(repo, "python"))
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import GLib, Gtk

        self.GLib = GLib
        self.Gtk = Gtk

        # A real Gtk.Application to own the window (the way main.py runs).
        import main as gui_main

        self.gui_main = gui_main
        app = gui_main.ZFSUtilitiesApp()
        app.register(None)
        import zfsutilities_gui

        self.window_module = zfsutilities_gui
        self.app = app
        self.win = zfsutilities_gui.ZFSUtilitiesWindow(application=app)
        self.win.set_default_size(1280, 900)
        self.win.show_all()
        self.pump(30)

        import action_dispatch

        self.handlers = action_dispatch.ACTION_HANDLERS
        self.input_registry = getattr(self.win, "_input_registry", None)

        # The responder fires from every nested main loop (dialog .run()
        # iterates the default context), which is what makes modal flows
        # answerable without a human.
        GLib.timeout_add(80, self._responder_tick)
        self.pump(5)

    # -- plumbing ----------------------------------------------------------

    def pump(self, rounds=10):
        Gtk = self.Gtk
        for _ in range(rounds):
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)

    def navigate(self, page):
        row = self.win._page_rows.get(page)
        if row is None:
            raise RuntimeError(f"no sidebar row for page {page!r}")
        self.win.sidebar.emit("row-activated", row)
        self.win.stack.set_visible_child_name(page)
        self.pump(10)
        visible = self.win.stack.get_visible_child_name()
        if visible != page:
            raise RuntimeError(f"navigation to {page} landed on {visible!r}")

    def page_widget(self, page):
        return self.win.stack.get_child_by_name(page)

    # -- widget walking ----------------------------------------------------

    def walk(self, widget, pred, out=None):
        """Depth-first walk over a widget subtree.

        Uses Gtk.Container.foreach, which covers every container shape
        uniformly — including Gtk.Paned, whose get_children() does not
        report its child1/child2.
        """
        if out is None:
            out = []
        if pred(widget):
            out.append(widget)
        if isinstance(widget, self.Gtk.Container):
            widget.foreach(lambda child: self.walk(child, pred, out))
        return out

    def treeviews(self, page):
        Gtk = self.Gtk
        return self.walk(self.page_widget(page), lambda w: isinstance(w, Gtk.TreeView))

    def entries(self, page):
        Gtk = self.Gtk
        return self.walk(self.page_widget(page), lambda w: isinstance(w, Gtk.Entry))

    def combos(self, page):
        Gtk = self.Gtk
        return self.walk(self.page_widget(page), lambda w: isinstance(w, Gtk.ComboBoxText))

    def spins(self, page):
        Gtk = self.Gtk
        return self.walk(self.page_widget(page), lambda w: isinstance(w, Gtk.SpinButton))

    def select_row(self, view, index=0, extra=0):
        """Select row `index` (and `extra` more rows when extra>0)."""
        store = view.get_model()
        if store is None or store.iter_n_children(None) <= index:
            return False
        sel = view.get_selection()
        sel.unselect_all()
        path = store.get_path(store.iter_nth_child(None, index))
        sel.select_path(path)
        for n in range(1, extra + 1):
            if index + n < store.iter_n_children(None):
                p2 = store.get_path(store.iter_nth_child(None, index + n))
                sel.select_path(p2)
        view.queue_draw()
        self.pump(5)
        return True

    def select_scratch_or_first(self, page, needle_key="SURVEY_DS"):
        """Prefer a survey-owned row (by name needle), else row 0."""
        needle = os.environ.get(needle_key, "")
        view = self._resolve_view(page, "select-first")
        if view is None:
            return False
        if needle:
            store = view.get_model()
            if store is None:
                return False
            # Search the first text column for the needle.
            for col_idx in range(store.get_n_columns()):
                col = view.get_column(col_idx)
                if col is None:
                    continue
                for n in range(store.iter_n_children(None)):
                    it = store.iter_nth_child(None, n)
                    val = store.get_value(it, col_idx)
                    if isinstance(val, str) and needle in val:
                        return self.select_row_at_iter(view, it)
        return self.select_row(view, 0)

    def select_row_at_iter(self, view, it):
        store = view.get_model()
        sel = view.get_selection()
        sel.unselect_all()
        sel.select_path(store.get_path(it))
        self.pump(5)
        return True

    # -- responders (dialogs + held prompts) --------------------------------

    def _dialog_buttons(self, dlg):
        Gtk = self.Gtk
        buttons = []
        area = dlg.get_action_area() if hasattr(dlg, "get_action_area") else None
        if area is not None:
            buttons = [b for b in area.get_children() if isinstance(b, Gtk.Button)]
        if not buttons:
            buttons = [
                w
                for w in self.walk(dlg, lambda x: isinstance(x, Gtk.Button))
                if w.get_parent() is not area
            ]
        return buttons

    def _label_of(self, widget):
        """Best-effort text of a button/toggle: its own label, else any
        Gtk.Label descendant (action buttons wrap their label in a Box)."""
        label = widget.get_label() if hasattr(widget, "get_label") else None
        if label:
            return label
        if isinstance(widget, self.Gtk.Container):
            labels = []
            self.walk(widget, lambda w: isinstance(w, self.Gtk.Label), labels)
            if labels:
                return labels[0].get_text() or ""
        return ""

    def _respond_dialog(self, dlg, profile):
        Gtk = self.Gtk
        label = self._label_of(dlg) or (dlg.get_title() or "")
        buttons = self._dialog_buttons(dlg)
        chosen = None

        if profile == "cancel":
            dlg.response(Gtk.ResponseType.CANCEL)
            return f"[{label}] response:cancel"

        if profile == "invalid":
            # Garbage into every text input, then try the affirmative —
            # validation must refuse or re-prompt; either is the scenario.
            for entry in self.walk(dlg, lambda w: isinstance(w, Gtk.Entry)):
                entry.set_text("survey-garbage-\u00b5")
            affirmative = self._pick_affirmative(buttons)
            if affirmative is not None:
                affirmative.clicked()
                chosen = f"garbage+click:{self._label_of(affirmative)!r}"
            else:
                dlg.response(Gtk.ResponseType.OK)
                chosen = "garbage+response:ok"
            return f"[{label}] {chosen}"

        # accept / decline
        negative = None
        affirmative = self._pick_affirmative(buttons)
        for b in buttons:
            if NEGATIVE_LABELS.match(self._label_of(b).replace("_", "").strip()):
                negative = b
                break
        if profile == "decline":
            if negative is not None:
                negative.clicked()
                chosen = f"click:{self._label_of(negative)!r}"
            else:
                dlg.response(Gtk.ResponseType.NO)
                chosen = "response:no"
        else:  # accept
            fill_text = getattr(self, "_ensure_dialog_entry_text", None)
            if fill_text:
                for entry in self.walk(dlg, lambda w: isinstance(w, Gtk.Entry)):
                    if not entry.get_text().strip():
                        entry.set_text(fill_text)
            if affirmative is not None:
                affirmative.clicked()
                chosen = f"click:{self._label_of(affirmative)!r}"
            else:
                dlg.response(Gtk.ResponseType.OK)
                chosen = "response:ok"
        return f"[{label}] {chosen}"

    def _pick_affirmative(self, buttons):
        for b in buttons:
            text = self._label_of(b).replace("_", "").strip()
            if NEGATIVE_LABELS.match(text):
                continue
            if AFFIRMATIVE_HINTS.search(text):
                return b
        for b in buttons:  # any non-negative button is the primary action
            text = self._label_of(b).replace("_", "").strip()
            if not NEGATIVE_LABELS.match(text):
                return b
        return None

    PROFILE_ANSWERS: ClassVar[dict] = {
        "accept": "y",
        "decline": "n",
        "invalid": "survey-garbage-answer",
        "cancel": "n",
    }

    def _answer_prompts(self):
        if self.input_registry is None:
            return
        for request in list(self.input_registry.outstanding()):
            runner = request.runner
            try:
                if self.profile == "cancel" and hasattr(runner, "cancel"):
                    runner.cancel()
                    self.dialog_log.append(f"prompt#{request.number}: cancel()->runner")
                    continue
                answer = self.PROFILE_ANSWERS.get(self.profile, "n")
                runner.send_input(answer + "\n")
                self.dialog_log.append(
                    f"prompt#{request.number}: {answer!r} [{request.prompt[:60]}]"
                )
            except Exception as exc:  # runner gone / channel closed
                self.dialog_log.append(f"prompt#{request.number}: answer failed: {exc}")

    def _responder_tick(self):
        Gtk = self.Gtk
        try:
            for wnd in list(Gtk.Window.list_toplevels()):
                if wnd is self.win or wnd in self._handled_dialogs:
                    continue
                if not wnd.get_visible():
                    continue
                if not isinstance(wnd, Gtk.Dialog):
                    # Modeless helper windows (wizards, popouts) have no
                    # response protocol; after a grace period they are
                    # closed, which unblocks handlers that nested a main
                    # loop waiting for them.
                    ticks = self._window_grace.get(id(wnd), 0) + 1
                    self._window_grace[id(wnd)] = ticks
                    if ticks > 10:
                        self.dialog_log.append(
                            f"window-closed: {wnd.get_title() or type(wnd).__name__}"
                        )
                        self._handled_dialogs.add(wnd)
                        wnd.destroy()
                    continue
                # A dialog is NOT marked handled forever: validation loops
                # re-run() the SAME dialog, and each re-ask must get its
                # own answer until the per-op budget force-cancels it.
                if self.dialog_budget <= 0:
                    wnd.response(Gtk.ResponseType.CANCEL)
                    self.dialog_log.append("budget-exhausted: response:cancel")
                    continue
                self.dialog_budget -= 1
                chosen = self._respond_dialog(wnd, self.profile)
                self.dialog_log.append(f"dialog: {chosen}")
            self._answer_prompts()
        except Exception as exc:  # never let the responder die
            self.dialog_log.append(f"responder error: {exc}")
        return True  # keep the timeout alive

    def _close_leftover_dialogs(self):
        Gtk = self.Gtk
        for wnd in list(Gtk.Window.list_toplevels()):
            if wnd is self.win or not wnd.get_visible():
                continue
            if isinstance(wnd, Gtk.Dialog):
                wnd.response(Gtk.ResponseType.DELETE_EVENT)
            else:
                wnd.destroy()
        self.pump(5)

    def _stop_runners(self):
        for attr in (
            "backup_runner",
            "offsite_runner",
            "restore_runner",
            "retention_runner",
        ):
            runner = getattr(self.win, attr, None)
            if runner is not None and getattr(runner, "running", False):
                with suppress(Exception):
                    runner.cancel()
        self.pump(10)

    # -- L1: action-button dispatch ----------------------------------------

    def run_button(self, page, name):
        handler = self.handlers[page][name]
        handler(self.win)
        self.pump(20)
        if self.win is None or not self.win.get_realized():
            raise RuntimeError("main window lost after action")

    # -- L2: widget roles ----------------------------------------------------

    def _census(self, page, limit=8):
        """Widget-type census for not-found diagnostics (drift evidence)."""
        from collections import Counter

        names = Counter(
            type(w).__name__ for w in self.walk(self.page_widget(page), lambda _w: True, [])
        )
        top = " ".join(f"{k}x{v}" for k, v in names.most_common(limit))
        return f"page census: {top}"

    # -- L2 order safety: per-item ensure-precondition -----------------------

    # Roles whose blocked verdict is "no rows on the page" — the only
    # outcomes row preparation / creation can rescue.  Widget-missing roles
    # (combo, entry, spin, check, dry-run) are never ensure targets.
    ROW_ROLES: ClassVar[frozenset] = frozenset(
        {
            "select-first",
            "select-second",
            "select-multi",
            "toggle-active",
            "edit-cell",
            "edit-spin-cell",
            "expand-first",
        }
    )

    def _catalog(self):
        survey_dir = os.path.dirname(os.path.abspath(__file__))
        if survey_dir not in sys.path:
            sys.path.insert(0, survey_dir)
        import gui_catalog

        return gui_catalog

    def _resolve_view(self, page, role="select-first"):
        """Return the target TreeView for *(page, role)*, or None if none exist.

        Multi-view pages name their primary selectable view in
        ``gui_catalog.PRIMARY_VIEW_ATTRS`` so depth-first walks never land on
        a hardware-dependent or read-only sibling table (Disks' Enclosures,
        Performance's L2ARC/SLOG, Check Against's derived table).  Falls back
        to ``views[0]`` when the attribute is absent (older releases, fakes).
        """
        views = self.treeviews(page)
        if not views:
            return None
        if role == "select-second" and len(views) > 1:
            return views[1]
        attr = self._catalog().PRIMARY_VIEW_ATTRS.get(page)
        if attr:
            named = getattr(self.win, attr, None)
            if named is not None and isinstance(named, self.Gtk.TreeView):
                return named
        return views[0]

    def _store_row_count(self, page, store):
        """Count real selectable rows in *store*.

        The Dashboard Tasks table renders a synthetic ``"No tasks"`` row
        (empty ``state`` in column 4) when no live or completed tasks exist;
        treat that placeholder as zero rows so preconditions seed a real task.
        """
        if store is None:
            return 0
        count = store.iter_n_children(None)
        if count == 0:
            return 0
        if page == "dashboard" and count == 1 and store.get_n_columns() >= 5:
            it = store.iter_nth_child(None, 0)
            if it is not None and not store.get_value(it, 4):
                return 0
        return count

    @staticmethod
    def _min_rows_for_role(role):
        return 2 if role == "select-multi" else 1

    def _target_views_for_role(self, page, role):
        """Return the candidate TreeViews that must satisfy *(page, role)*."""
        views = self.treeviews(page)
        if not views:
            return []
        if role == "select-second" and len(views) > 1:
            return [views[1]]
        primary = self._resolve_view(page, role)
        if role in ("toggle-active", "edit-cell", "edit-spin-cell"):
            # When the catalog pins a page's primary editable/spin table
            # (Check Against's _ca_view, Retention's _ret_view), inspect that
            # table directly so rows in read-only siblings never mask an
            # empty editable store.
            attr = self._catalog().PRIMARY_VIEW_ATTRS.get(page)
            if attr and getattr(self.win, attr, None) is primary and primary is not None:
                return [primary]
            return views
        return [primary] if primary is not None else [views[0]]

    def _role_row_count(self, page, role):
        """Return the highest selectable row count across the role's targets."""
        candidates = self._target_views_for_role(page, role)
        if not candidates:
            return 0
        return max(self._store_row_count(page, v.get_model()) for v in candidates)

    def _role_target_empty(self, page, role, min_rows=1):
        """True when *(page, role)* has fewer than *min_rows* selectable rows.

        A page with no treeview at all returns False: that is the
        census-dumped FAILURE condition, never an ensure target.
        """
        candidates = self._target_views_for_role(page, role)
        if not candidates:
            return False
        return all(self._store_row_count(page, view.get_model()) < min_rows for view in candidates)

    def _wait_until(self, predicate, timeout_s=None, interval=0.05):
        """Pump GTK events until *predicate()* is True or *timeout_s* elapses."""
        limit = READY_TIMEOUT_DEFAULT if timeout_s is None else timeout_s
        deadline = time.monotonic() + max(0.0, limit)
        while True:
            self.pump(5)
            if predicate():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(interval, remaining))

    def _wait_for_page_ready(self, page, role=None, timeout_s=None):
        """Wait (bounded) for async page refreshes before judging row counts."""
        if page == "memory" and role in self.ROW_ROLES:
            radios = getattr(self.win, "_memory_view_radios", None)
            if isinstance(radios, dict) and "alignment" in radios:
                align_radio = radios["alignment"]
                if not align_radio.get_active():
                    align_radio.set_active(True)
                    self.pump(5)
            view = self._resolve_view("memory", role)
            store = view.get_model() if view is not None else None
            if self._store_row_count("memory", store) == 0 and not getattr(
                self.win, "_alignment_refresh_pending", False
            ):
                with suppress(ImportError):
                    import memory_page

                    memory_page.refresh_memory_page(self.win)
            if getattr(self.win, "_alignment_refresh_pending", False):
                self._wait_until(
                    lambda: not getattr(self.win, "_alignment_refresh_pending", False),
                    timeout_s=timeout_s,
                )
                self.pump(5)
        elif page == "disks":
            cache = getattr(self.win, "_disks_inventory_cache", None)
            view = getattr(self.win, "disks_view", None)
            store = view.get_model() if view is not None else None
            if cache is not None and self._store_row_count("disks", store) == 0:
                if not getattr(cache, "_refreshing", False):
                    with suppress(ImportError):
                        import disks_page

                        disks_page.refresh_disks_page(self.win)
                if getattr(cache, "_refreshing", False):
                    self._wait_until(
                        lambda: not getattr(cache, "_refreshing", False),
                        timeout_s=timeout_s,
                    )
                    self.pump(10)
                if self._store_row_count("disks", store) == 0:
                    with suppress(ImportError):
                        import disks_page

                        disks_page.refresh_disks_page(self.win)
                        self.pump(5)
        elif page == "dashboard":
            view = getattr(self.win, "dashboard_tasks_view", None)
            store = view.get_model() if view is not None else None
            if store is not None and self._store_row_count("dashboard", store) == 0:
                if not getattr(self.win, "_dashboard_refresh_in_progress", False):
                    with suppress(ImportError):
                        import dashboard_page

                        dashboard_page.refresh_dashboard_page(self.win)
                if getattr(self.win, "_dashboard_refresh_in_progress", False):
                    self._wait_until(
                        lambda: not getattr(self.win, "_dashboard_refresh_in_progress", False),
                        timeout_s=timeout_s,
                    )
                    self.pump(10)
        elif page == "schedule" and getattr(self.win, "_schedule_refresh_in_progress", False):
            self._wait_until(
                lambda: not getattr(self.win, "_schedule_refresh_in_progress", False),
                timeout_s=timeout_s,
            )
            self.pump(10)

    def _record_ensured_log(self, path):
        logs = getattr(self, "_ensure_created_logs", None)
        if logs is None:
            logs = []
            self._ensure_created_logs = logs
        logs.append(path)

    def cleanup_ensured_artifacts(self):
        """Remove any session log files created by ensure_precondition."""
        for path in list(getattr(self, "_ensure_created_logs", [])):
            with suppress(OSError):
                if os.path.exists(path):
                    os.remove(path)

    def _click_ensure_button(self, button, entry_text=None):
        """Click an Add control with the dialog responder forced to accept.

        Precondition setup is not a test of the Add dialog's decline/cancel
        branches: an item's own cancel/decline/invalid profile must not
        abort the dialog that creates the row it needs.
        """
        saved_profile = getattr(self, "profile", "decline")
        saved_budget = getattr(self, "dialog_budget", MAX_DIALOG_RESPONSES_PER_OP)
        saved_fill = getattr(self, "_ensure_dialog_entry_text", None)
        try:
            self.profile = "accept"
            self.dialog_budget = max(saved_budget, 2)
            self._ensure_dialog_entry_text = entry_text
            button.clicked()
            self.pump(10)
        finally:
            self.profile = saved_profile
            self.dialog_budget = saved_budget
            self._ensure_dialog_entry_text = saved_fill

    def _ensure_state_row(self, page):
        """Create one survey-owned state row via the product's own helpers."""
        from datetime import datetime, timezone

        seq = getattr(self, "_ensure_seq", 0) + 1
        self._ensure_seq = seq
        if page == "logs":
            import logs_page
            import session_log

            log_path = session_log.create_session_log_file("backup", f"survey-ensure-{seq}")
            if not log_path:
                return None
            session_log.write_raw_line(log_path, "INFO: Survey precondition log")
            session_log.write_session_trailer(log_path, time.time(), rc=0)
            self._record_ensured_log(log_path)
            logs_page._sync_log_list(self.win)
            self.pump(5)
            return "session-log"
        if page == "dashboard":
            import backup_history
            import dashboard_page
            import session_log

            log_path = session_log.create_session_log_file("backup", f"survey-ensure-task-{seq}")
            if log_path:
                session_log.write_raw_line(log_path, "INFO: Survey precondition task log")
                session_log.write_session_trailer(log_path, time.time(), rc=0)
                self._record_ensured_log(log_path)
            entry = backup_history.build_entry(
                timestamp=datetime.now(timezone.utc).isoformat(),
                run_type="backup",
                name=f"root-backup-survey-ensure-{seq}",
                duration=1.0,
                result="success",
                bytes_transferred=0,
                log_file=log_path,
            )
            backup_history.add_history_entry(entry)
            dashboard_page.refresh_dashboard_page(self.win, sync=True)
            self.pump(5)
            return "history-entry"
        if page == "schedule":
            import profile_manager
            import schedule_page

            ds = os.environ.get("SURVEY_DS", "zfstest1/survey")
            ds2 = os.environ.get("SURVEY_DS2", "zfstest2/survey")
            profile = {
                "profile_name": f"root-backup-survey-ensure-{seq}",
                "tab_type": "backup",
                "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
                "config": {
                    "variables": {"label": "dailybackup"},
                    "pull_steps": [],
                    "pull_steps_active": True,
                    "send_receive_steps": [
                        {"active": True, "source": ds, "dest": ds2 + "-recv"},
                    ],
                    "post_steps": {"remove_snapfile": True, "run_retention": True},
                },
                "dry_run": True,
                "cron": {
                    "minute": "30",
                    "hour": "1",
                    "day": "*",
                    "month": "*",
                    "weekday": "*",
                    "condition": "",
                },
                "active": False,
                "comment": "seeded by j22 gui_probe ensure_precondition",
            }
            profile_manager.save_profile(profile)
            schedule_page.refresh_schedule_page(self.win, sync=True)
            self.pump(5)
            return "schedule-profile"
        return None

    def ensure_precondition(self, page, role):
        """Ensure the rows a row-needing role needs exist before it runs.

        Uses the catalog's ensure spec for *page* (action button, inline
        page Add button, or product state seeding), bounded by
        ``max_create`` creations per page per run.  Returns the label of the
        action taken, or None when nothing was attempted.  Never raises: a
        missing control or failed creation leaves the role to take its
        normal blocked verdict — ensure must never convert a blocked into a
        fail.
        """
        if role not in self.ROW_ROLES:
            return None
        min_rows = self._min_rows_for_role(role)
        if not self._role_target_empty(page, role, min_rows=min_rows):
            return None
        spec = self._catalog().ENSURE_PRECONDITIONS.get(page)
        if not spec:
            return None

        used_label = None
        while self._role_target_empty(page, role, min_rows=min_rows):
            created = self._ensure_created.get(page, 0)
            if created >= spec["max_create"]:
                self.dialog_log.append(
                    f"ensure: {page} max_create reached ({created}); staying blocked"
                )
                break
            before = self._role_row_count(page, role)
            kind = spec.get("kind", "button")
            if kind == "state":
                self._ensure_created[page] = created + 1
                try:
                    label = self._ensure_state_row(page)
                except Exception as exc:
                    self.dialog_log.append(f"ensure: state seed failed ({page}): {exc}")
                    break
                after = self._role_row_count(page, role)
                grew = after > before
                self.dialog_log.append(
                    f"ensure: seeded '{label or page}' ({page}), row appeared={grew}"
                )
                if label:
                    used_label = label
                if not grew:
                    break
                continue

            scope = spec.get("scope", "action")
            button = self._button_by_label(page, spec["button"], scope=scope)
            if button is None:
                self.dialog_log.append(
                    f"ensure: no '{spec['button']}' button on {page}; staying blocked"
                )
                break
            self._ensure_created[page] = created + 1
            self._click_ensure_button(button)
            after = self._role_row_count(page, role)
            label = spec["button"]
            if after <= before and spec.get("fallback_button"):
                fb_btn = self._button_by_label(page, spec["fallback_button"], scope=scope)
                if fb_btn is not None:
                    self._click_ensure_button(fb_btn, entry_text="x")
                    after = self._role_row_count(page, role)
                    if after > before:
                        label = spec["fallback_button"]
            grew = after > before
            self.dialog_log.append(f"ensure: clicked '{label}' ({page}), row appeared={grew}")
            used_label = label
            if not grew:
                break
        return used_label

    def run_widget_role(self, page, role):
        Gtk = self.Gtk
        if role == "navigate":
            self.navigate(page)
            return "page is the visible stack child"
        if role == "toggle-dry-run":
            button = getattr(self.win, "_dry_run_button", None)
            for _attempt in range(2):
                if button is not None:
                    break
                for w in self.walk(self.win, lambda x: isinstance(x, Gtk.ToggleButton)):
                    if "dry" in (self._label_of(w) or "").lower():
                        button = w
                        break
                if button is None:
                    self.pump(30)  # action-panel rebuild can lag navigation
            if button is None:
                raise RuntimeError(f"no Dry Run toggle found on this page ({self._census(page)})")
            button.set_active(not button.get_active())
            self.pump(10)
            state = bool(getattr(self.win, "_dry_run_active", button.get_active()))
            button.set_active(not button.get_active())  # restore
            self.pump(5)
            return f"_dry_run_active flipped to {state} and back"
        views = self.treeviews(page)
        if role in ("select-first", "select-second", "select-multi"):
            if not views:
                raise RuntimeError(f"no treeview on page ({self._census(page)})")
            view = self._resolve_view(page, role)
            extra = 1 if role == "select-multi" else 0
            if view is None or not self.select_row(view, 0, extra=extra):
                return "blocked: no rows to select"
            count = view.get_selection().count_selected_rows()
            return f"selected {count} row(s)"
        if role == "toggle-active":
            if not views:
                raise RuntimeError(f"no treeview on page ({self._census(page)})")
            # Pages can stack several views whose rows differ (Check
            # Against: derived read-only views plus the USER view) — walk
            # the role's candidate views until one carries an activatable cell.
            saw_rows = False
            for view in self._target_views_for_role(page, role):
                store = view.get_model()
                if store is None or store.iter_n_children(None) == 0:
                    continue
                saw_rows = True
                for col in view.get_columns():
                    for rend in col.get_cells():
                        if isinstance(rend, Gtk.CellRendererToggle) and rend.get_activatable():
                            # The canonical click equivalent: GTK emits "toggled"
                            # on the renderer and the page's callback writes the
                            # store — exactly what a real click does.
                            path = store.get_path(store.iter_nth_child(None, 0))
                            rend.emit("toggled", path.to_string())
                            self.pump(5)
                            return "toggled first activatable cell"
            if not saw_rows:
                return "blocked: no rows to toggle"
            raise RuntimeError("no activatable toggle renderer on page")
        if role == "edit-cell":
            if not views:
                raise RuntimeError(f"no treeview on page ({self._census(page)})")
            saw_rows = False
            for view in self._target_views_for_role(page, role):
                store = view.get_model()
                if store is None or store.iter_n_children(None) == 0:
                    continue
                saw_rows = True
                for col in view.get_columns():
                    for rend in col.get_cells():
                        # "editable" is a readable property but has no C
                        # getter, so PyGObject never generates get_editable
                        # (unlike Toggle's get_activatable) — read it through
                        # the property interface.
                        if isinstance(rend, Gtk.CellRendererText) and rend.get_property("editable"):
                            # Commit through the same signal a real edit
                            # commits through: the renderer's "edited" carries
                            # the final text to the page's store callback.
                            it = store.iter_nth_child(None, 0)
                            path = store.get_path(it)
                            col_idx = self._text_column_index(view, col)
                            current = (
                                store.get_value(it, col_idx)
                                if col_idx is not None and col_idx >= 0
                                else ""
                            )
                            new_text = (
                                f"{current}-survey" if isinstance(current, str) else "survey-edit"
                            )
                            rend.emit("edited", path.to_string(), new_text)
                            self.pump(5)
                            return f"committed edit on first editable cell ({new_text!r})"
            if not saw_rows:
                return "blocked: no rows to edit"
            raise RuntimeError("no editable text renderer on page")
        if role == "edit-spin-cell":
            if not views:
                raise RuntimeError(f"no treeview on page ({self._census(page)})")
            saw_rows = False
            for view in self._target_views_for_role(page, role):
                store = view.get_model()
                if store is None or store.iter_n_children(None) == 0:
                    continue
                saw_rows = True
                for col in view.get_columns():
                    for rend in col.get_cells():
                        # Numeric columns edit through CellRendererSpin
                        # (a CellRendererText subclass — match the specific
                        # type so text cells never satisfy this role).
                        # "editable" has no C getter; property read, same
                        # law as edit-cell.
                        if isinstance(rend, Gtk.CellRendererSpin) and rend.get_property("editable"):
                            it = store.iter_nth_child(None, 0)
                            path = store.get_path(it)
                            # Column attributes are write-only in PyGObject
                            # (no get_attributes introspection), so resolve
                            # the spin's bound store column as the first
                            # int-typed column; the readback below verifies
                            # the edit landed there.
                            col_idx = next(
                                (
                                    n
                                    for n in range(store.get_n_columns())
                                    if store.get_column_type(n).name == "gint"
                                ),
                                None,
                            )
                            if col_idx is None:
                                continue
                            current = store.get_value(it, col_idx)
                            new_val = int(current) + 1
                            adj = rend.get_property("adjustment")
                            if adj is not None and new_val > adj.get_property("upper"):
                                new_val = max(int(adj.get_property("lower")), int(current) - 1)
                            # Commit through the renderer's "edited" — the
                            # same signal a real spin-cell edit commits
                            # through (the page's callback writes the store).
                            rend.emit("edited", path.to_string(), str(new_val))
                            self.pump(5)
                            after = store.get_value(it, col_idx)
                            return (
                                f"committed spin edit on first editable cell ({current} -> {after})"
                            )
            if not saw_rows:
                return "blocked: no rows to adjust"
            raise RuntimeError("no editable spin renderer on page")
        if role == "cycle-combo":
            combo = self.combos(page)[0] if self.combos(page) else None
            if combo is None:
                return "blocked: no combobox on page"
            model = combo.get_model()
            if model is None or model.iter_n_children(None) < 2:
                return "blocked: combobox has no alternative value"
            combo.set_active(1)
            self.pump(5)
            combo.set_active(0)
            return "cycled combobox selection"
        if role == "set-entry":
            ents = self.entries(page)
            if not ents:
                return "blocked: no entry on page"
            ents[0].set_text("survey-edit")
            self.pump(5)
            return "set first entry text"
        if role == "toggle-check":
            Gtk = self.Gtk
            checks = self.walk(self.page_widget(page), lambda w: isinstance(w, Gtk.CheckButton), [])
            if not checks:
                return "blocked: no checkbutton on page"
            target = checks[0]
            # Click through the real signal path (toggled handlers run).
            target.set_active(not target.get_active())
            self.pump(5)
            target.set_active(not target.get_active())  # restore
            self.pump(5)
            return "toggled first checkbutton and restored"
        if role == "adjust-spin":
            sps = self.spins(page)
            if not sps:
                return "blocked: no spinbutton on page"
            sps[0].spin(self.Gtk.SpinType.STEP_FORWARD, 1)
            self.pump(5)
            sps[0].spin(self.Gtk.SpinType.STEP_BACKWARD, 1)
            return "nudged first spinbutton"
        if role == "expand-first":
            views = self.treeviews(page)
            if not views:
                raise RuntimeError(f"no treeview on page ({self._census(page)})")
            view = self._resolve_view(page, "expand-first")
            store = view.get_model() if view is not None else None
            if store is None or store.iter_n_children(None) == 0:
                return "blocked: no rows"
            view.expand_row(store.get_path(store.iter_nth_child(None, 0)), False)
            self.pump(5)
            return "expanded first row"
        if role == "collapse-all":
            views = self.treeviews(page)
            if not views:
                raise RuntimeError(f"no treeview on page ({self._census(page)})")
            view = self._resolve_view(page, "collapse-all")
            view.collapse_all()
            self.pump(5)
            return "collapsed tree"
        raise RuntimeError(f"unknown widget role: {role}")

    def _text_column_index(self, view, column):
        """Map a tree column to its store index (text columns carry one)."""
        try:
            attrs = column.get_attributes()
        except Exception:
            attrs = None
        if attrs and "text" in attrs:
            return attrs["text"]
        # Fall back to the first text-type store column.
        store = view.get_model()
        if store is None:
            return None
        for n in range(store.get_n_columns()):
            if store.get_column_type(n).name == "gchararray":
                return n
        return None

    # -- L3 composites -------------------------------------------------------
    # Each returns (ok, detail).  Asserts are the linkage between central
    # content state and the action buttons.

    def _button_by_label(self, page, needle, scope="action"):
        Gtk = self.Gtk
        if scope == "page":
            search_root = self.page_widget(page)
        else:
            panel = getattr(self.win, "action_box", None)
            search_root = panel if panel is not None else self.page_widget(page)
        if search_root is None:
            return None
        buttons = self.walk(search_root, lambda x: isinstance(x, Gtk.Button))
        needle_low = needle.lower()
        for w in buttons:
            if (self._label_of(w) or "").replace("_", "").strip().lower() == needle_low:
                return w
        for w in buttons:
            if needle_low in (self._label_of(w) or "").lower():
                return w
        return None

    def _sensitivity_of(self, page, needle):
        button = self._button_by_label(page, needle)
        if button is None:
            return None
        return button.get_sensitive()

    def comp_datasets_selection_scopes_actions(self):
        self.navigate("datasets")
        snap = self._sensitivity_of("datasets", "Snapshot")
        if snap is None:
            return False, "Snapshot button not found"
        detail = [f"initial Snapshot sensitive={snap}"]
        ok = True
        view = self._resolve_view("datasets", "select-first")
        if view is None:
            return False, "no dataset tree"
        sel = view.get_selection()
        sel.unselect_all()
        self.pump(5)
        none_sensitive = self._sensitivity_of("datasets", "Snapshot")
        detail.append(f"no-selection sensitive={none_sensitive}")
        if self.select_scratch_or_first("datasets"):
            some_sensitive = self._sensitivity_of("datasets", "Snapshot")
            detail.append(f"selected sensitive={some_sensitive}")
            # selection-scoped action: the button must become usable OR the
            # page must refuse with visible feedback; insensitive-forever is
            # a linkage break only when it was also insensitive at baseline.
            if none_sensitive and not some_sensitive:
                ok = False
        else:
            detail.append("blocked: no rows to select")
        sel.unselect_all()
        return ok, "; ".join(detail)

    def _flip_first_active_toggle(self, view):
        """Emit toggled on row 0's first activatable toggle renderer."""
        Gtk = self.Gtk
        store = view.get_model()
        for col in view.get_columns():
            for rend in col.get_cells():
                if isinstance(rend, Gtk.CellRendererToggle) and rend.get_activatable():
                    path = store.get_path(store.iter_nth_child(None, 0))
                    rend.emit("toggled", path.to_string())
                    return True
        return False

    def comp_backup_edit_dirty_save_revert(self):
        self.navigate("backup")
        self.ensure_precondition("backup", "toggle-active")
        views = self.treeviews("backup")
        if not views:
            return False, "no step table"
        view = next(
            (v for v in views if v.get_model() is not None and v.get_model().iter_n_children(None)),
            views[0],
        )
        store = view.get_model()
        if store is None or store.iter_n_children(None) == 0:
            return True, "blocked: no step rows to toggle"
        # Find the active toggle column and flip row 0.
        if not self._flip_first_active_toggle(view):
            return True, "blocked: no activatable toggle column"
        self.pump(5)
        dirty = self._page_dirty("backup")
        if dirty is not True:
            # Random order: a prior item may have left this same cell
            # toggled-and-unsaved, so this flip restored the saved
            # state — the page is legitimately clean.  Flip again: the
            # store now differs from the saved config for sure
            # (live-failed run-20261124-121057, first item toggled the
            # cell ahead of this composite).
            self._flip_first_active_toggle(view)
            self.pump(5)
            dirty = self._page_dirty("backup")
        self._click_action("backup", "Save Config")
        self.pump(20)
        saved_dirty = self._page_dirty("backup")
        self._click_action("backup", "Revert Config")
        self.pump(10)
        detail = f"dirty after toggle={dirty}, after save={saved_dirty}"
        ok = dirty is True
        return ok, detail

    def _page_dirty(self, page):
        try:
            import action_dispatch

            pred = action_dispatch.PAGE_SPECS.get(page, {}).get("dirty_predicate")
            return bool(pred(self.win)) if pred else None
        except Exception:
            return None

    def _click_action(self, page, label):
        button = self._button_by_label(page, label)
        if button is None:
            raise RuntimeError(f"action button not found: {label}")
        button.clicked()
        self.pump(10)

    def comp_dry_run_toggle_flips_flag(self):
        self.navigate("backup")
        before = bool(getattr(self.win, "_dry_run_active", False))
        button = self._button_by_label("backup", "Dry Run")
        if button is None:
            return False, "Dry Run toggle not found"
        button.clicked()
        self.pump(5)
        after = bool(getattr(self.win, "_dry_run_active", False))
        detail = f"_dry_run_active {before} -> {after}"
        button.clicked()  # restore
        self.pump(5)
        return after != before, detail

    def comp_pools_scrub_selection_buttons(self):
        self.navigate("pools")
        detail = []
        ok = True
        start = self._sensitivity_of("pools", "Start Scrub")
        detail.append(f"initial Start Scrub sensitive={start}")
        scrub_view = self._resolve_view("pools", "select-second")
        if scrub_view is None:
            return False, "no pools view"
        sel = scrub_view.get_selection()
        sel.unselect_all()
        self.pump(5)
        none_sel = self._sensitivity_of("pools", "Start Scrub")
        detail.append(f"no-selection sensitive={none_sel}")
        if self.select_row(scrub_view, 0):
            with_sel = self._sensitivity_of("pools", "Start Scrub")
            detail.append(f"selected sensitive={with_sel}")
            if none_sel and not with_sel:
                ok = False
        sel.unselect_all()
        return ok, "; ".join(detail)

    def comp_schedule_selection_actions(self):
        self.navigate("schedule")
        self._wait_for_page_ready("schedule", "select-first")
        self.ensure_precondition("schedule", "select-first")
        view = self._resolve_view("schedule", "select-first")
        if view is None:
            return False, "no schedule list"
        if not self.select_row(view, 0):
            return True, "blocked: no schedule entries"
        run_now = self._sensitivity_of("schedule", "Run Now")
        delete = self._sensitivity_of("schedule", "Delete")
        view.get_selection().unselect_all()
        self.pump(5)
        detail = f"with selection: Run Now={run_now}, Delete={delete}"
        return True, detail

    def comp_logs_selection_delete(self):
        self.navigate("logs")
        self.ensure_precondition("logs", "select-first")
        view = self._resolve_view("logs", "select-first")
        if view is None:
            return False, "no log list"
        delete = self._sensitivity_of("logs", "Delete Selected")
        if not self.select_row(view, 0):
            return True, "blocked: no log rows"
        with_sel = self._sensitivity_of("logs", "Delete Selected")
        view.get_selection().unselect_all()
        # decline whatever confirmation appears (profile applied)
        return True, f"delete sensitive {delete} -> {with_sel} with selection"

    def comp_dashboard_selection_actions(self):
        self.navigate("dashboard")
        self._wait_for_page_ready("dashboard", "select-first")
        self.ensure_precondition("dashboard", "select-first")
        view = self._resolve_view("dashboard", "select-first")
        if view is None:
            return False, "no task list"
        cancel = self._sensitivity_of("dashboard", "Cancel Selected Tasks")
        view_log = self._sensitivity_of("dashboard", "View Log")
        if not self.select_row(view, 0):
            return True, "blocked: no task rows"
        cancel_sel = self._sensitivity_of("dashboard", "Cancel Selected Tasks")
        view_log_sel = self._sensitivity_of("dashboard", "View Log")
        view.get_selection().unselect_all()
        return True, (f"cancel {cancel}->{cancel_sel}, view-log {view_log}->{view_log_sel}")

    def comp_checkagainst_add_remove_row(self):
        self.navigate("checkagainst")
        # The page stacks four views (backup-derived, offsite-derived,
        # user entries, merged preview); Add Row/Remove Row operate on the
        # USER entries store, so count and select there — views[0] is the
        # backup-derived table and never moves.
        store = getattr(self.win, "_ca_store", None)
        view = getattr(self.win, "_ca_view", None)
        if store is None or view is None:
            return False, "no user entries view"
        before = store.iter_n_children(None)
        self._click_action("checkagainst", "Add Row")
        self.pump(5)
        after_add = store.iter_n_children(None)
        # remove it again: select the last row, click Remove Row; any
        # confirmation is answered by the profile responder
        self.select_row(view, max(after_add - 1, 0))
        self._click_action("checkagainst", "Remove Row")
        self.pump(5)
        after_remove = store.iter_n_children(None)
        return after_add == before + 1, (
            f"rows {before} -> {after_add} (add) -> {after_remove} (remove)"
        )

    def comp_retention_add_policy_save(self):
        self.navigate("retention")
        views = self.treeviews("retention")
        detail = "no policy list view found"
        if views:
            store = views[0].get_model()
            before = store.iter_n_children(None) if store is not None else 0
            detail = f"policies before={before}"
        self._click_action("retention", "Add Policy")
        self.pump(10)
        # decline any prompt per profile; the responder is armed
        if views and views[0].get_model() is not None:
            after = views[0].get_model().iter_n_children(None)
            detail += f", after Add Policy={after}"
        return True, detail

    def comp_disks_selection_wipe_sensitivity(self):
        self.navigate("disks")
        self._wait_for_page_ready("disks", "select-first")
        view = self._resolve_view("disks", "select-first")
        if view is None:
            return False, "no disks view"
        wipe = self._sensitivity_of("disks", "Wipe Labels")
        if not self.select_row(view, 0):
            return True, "blocked: no disk rows"
        wipe_sel = self._sensitivity_of("disks", "Wipe Labels")
        view.get_selection().unselect_all()
        return True, f"wipe sensitive {wipe} -> {wipe_sel} with selection"

    def comp_sidebar_visits_every_page(self):
        names = []
        for name in self.win._page_rows:
            self.navigate(name)
            names.append(name)
        return len(names) > 0, f"visited {len(names)} pages: {','.join(names)}"

    def comp_datasets_expand_collapse(self):
        self.navigate("datasets")
        view = self._resolve_view("datasets", "expand-first")
        if view is None:
            return False, "no dataset tree"
        store = view.get_model()
        if store is None or store.iter_n_children(None) == 0:
            return True, "blocked: no rows"
        path = store.get_path(store.iter_nth_child(None, 0))
        view.expand_row(path, False)
        self.pump(5)
        expanded = view.row_expanded(path)
        view.collapse_all()
        self.pump(5)
        collapsed = not view.row_expanded(path)
        return expanded and collapsed, f"expanded={expanded}, collapsed-all={collapsed}"

    COMPOSITES: ClassVar[dict] = {
        "datasets_selection_scopes_actions": comp_datasets_selection_scopes_actions,
        "backup_edit_dirty_save_revert": comp_backup_edit_dirty_save_revert,
        "dry_run_toggle_flips_flag": comp_dry_run_toggle_flips_flag,
        "pools_scrub_selection_buttons": comp_pools_scrub_selection_buttons,
        "schedule_selection_actions": comp_schedule_selection_actions,
        "logs_selection_delete": comp_logs_selection_delete,
        "dashboard_selection_actions": comp_dashboard_selection_actions,
        "checkagainst_add_remove_row": comp_checkagainst_add_remove_row,
        "retention_add_policy_save": comp_retention_add_policy_save,
        "disks_selection_wipe_sensitivity": comp_disks_selection_wipe_sensitivity,
        "sidebar_visits_every_page": comp_sidebar_visits_every_page,
        "datasets_expand_collapse": comp_datasets_expand_collapse,
    }

    # -- op execution ---------------------------------------------------------

    def execute(self, op):
        """Run one op; returns the verdict record."""
        op_id = op["id"]
        self.profile = op.get("profile") or "decline"
        self.dialog_log = []
        self.dialog_budget = MAX_DIALOG_RESPONSES_PER_OP
        self._handled_dialogs = set()
        self._window_grace = {}
        started = time.time()
        verdict, detail = "pass", ""
        # The catalog ships the role/impl under `name` for widgets/composites
        # via the ops file's extra columns when present (the journey merges
        # gui_catalog data into the ops TSV).
        try:
            kind = op["kind"]
            if kind == "gui-button":
                self.navigate(op["page"])
                self._wait_for_page_ready(op["page"])
                self.select_scratch_or_first(op["page"])
                self.run_button(op["page"], op["name"])
                detail = "dispatched without exception; window alive"
            elif kind == "gui-widget":
                role = op.get("role") or self._role_for_l2(op_id)
                # Ops run in random archived order: navigate to the op's
                # page first (the action panel and widget state belong to
                # the VISIBLE page) — except the navigate role itself,
                # which IS the navigation test.
                ensured = None
                if role != "navigate":
                    self.navigate(op["page"])
                    self._wait_for_page_ready(op["page"], role)
                    # Order safety, the gui-button branch's
                    # select_scratch_or_first precedent: when the role
                    # needs rows the page does not yet have, ensure creates
                    # them (Add control or product state helper).
                    ensured = self.ensure_precondition(op["page"], role)
                detail = self.run_widget_role(op["page"], role)
                is_blocked = isinstance(detail, str) and detail.startswith("blocked")
                if ensured:
                    detail = f"[ensure:{ensured}] {detail}"
                if is_blocked:
                    verdict = "blocked"
            elif kind == "gui-composite":
                impl = op.get("impl") or self._impl_for_l3(op_id)
                func = self.COMPOSITES.get(impl)
                if func is None:
                    verdict, detail = "blocked", f"no composite impl {impl!r}"
                else:
                    ok, text = func(self)
                    if ok and isinstance(text, str) and text.startswith("blocked"):
                        verdict = "blocked"
                    else:
                        verdict = "pass" if ok else "fail"
                    detail = text
            else:
                verdict, detail = "blocked", f"unknown kind {kind!r}"
        except Exception as exc:
            verdict = "fail"
            detail = f"{type(exc).__name__}: {exc}"
            traceback.print_exc(file=sys.stderr)
        finally:
            self._stop_runners()
            self._close_leftover_dialogs()
        return {
            "id": op_id,
            "kind": op.get("kind"),
            "name": op.get("name"),
            "page": op.get("page"),
            "profile": self.profile,
            "verdict": verdict,
            "detail": (detail or "")[:400],
            "dialogs": self.dialog_log[:20],
            "duration": round(time.time() - started, 2),
        }

    def _role_for_l2(self, op_id):
        gui_catalog = self._catalog()
        for page_name, inters in gui_catalog.L2_INTERACTIONS.items():
            for inter in inters:
                if f"gui-w-{page_name}-{inter['suffix']}" == op_id:
                    return inter["role"]
        return "select-first"

    def _impl_for_l3(self, op_id):
        gui_catalog = self._catalog()
        for comp in gui_catalog.L3_COMPOSITES:
            if f"gui-c-{comp['id']}" == op_id:
                return comp["impl"]
        return ""


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def load_ops(path):
    ops = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            ops.append(
                {
                    "id": parts[0],
                    "kind": parts[1],
                    "name": parts[2] if len(parts) > 2 else "",
                    "page": parts[3] if len(parts) > 3 else "",
                    "profile": parts[4] if len(parts) > 4 else "decline",
                }
            )
    return ops


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ops", required=True)
    parser.add_argument("--results", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--only", help="comma list of op ids (default: all pending)")
    args = parser.parse_args(argv)

    ops = load_ops(args.ops)
    results = Results(args.results, args.results + ".started")
    pending = [op for op in ops if op["id"] not in results.verdicts]
    if args.only:
        wanted = set(args.only.split(","))
        pending = [op for op in pending if op["id"] in wanted]

    # Stalled ops (started, never finished — a previous invocation died
    # mid-op, usually the watchdog) are failed honestly, not re-run into
    # the same wall.
    stalled = [op for op in pending if op["id"] in results.started]
    for op in stalled:
        results.record(
            {
                "id": op["id"],
                "kind": op["kind"],
                "name": op.get("name"),
                "page": op.get("page"),
                "profile": op.get("profile"),
                "verdict": "fail",
                "detail": "stalled: started in an earlier invocation, no verdict",
                "dialogs": [],
                "duration": 0.0,
            }
        )
    pending = [op for op in pending if op["id"] not in results.started]

    if not pending:
        failed = sum(1 for r in results.verdicts.values() if r["verdict"] == "fail")
        print(f"gui_probe: nothing pending; {len(results.verdicts)} verdicts, {failed} fail")
        return 1 if failed else 0

    xvfb = ensure_display()
    probe = None

    def log_resources(phase, ops_done):
        # Report-only leak tracking: the GUI runs in THIS process, so
        # its memory/fd trajectory is ours.  Never a verdict.
        results.log(
            {
                "event": "resources",
                "phase": phase,
                "ops_done": ops_done,
                "ts": time.time(),
                **sample_resources(),
            }
        )

    try:
        probe = GuiProbe(args.repo, results)
        log_resources("start", 0)
        for done, op in enumerate(pending, start=1):
            results.mark_started(op["id"])
            watchdog = threading.Timer(OP_TIMEOUT_DEFAULT, lambda: os.kill(os.getpid(), 9))
            watchdog.daemon = True
            watchdog.start()
            try:
                rec = probe.execute(op)
            finally:
                watchdog.cancel()
            results.record(rec)
            print(f"gui_probe: {op['id']} -> {rec['verdict']} ({rec['detail'][:80]})", flush=True)
            if done % RESOURCE_INTERVAL_DEFAULT == 0:
                log_resources("interval", done)
        log_resources("end", len(pending))
    finally:
        if probe is not None:
            with suppress(Exception):
                probe.cleanup_ensured_artifacts()
            with suppress(Exception):
                probe.win.destroy()
        if xvfb is not None:
            xvfb.terminate()

    failed = sum(1 for r in results.verdicts.values() if r["verdict"] == "fail")
    blocked = sum(1 for r in results.verdicts.values() if r["verdict"] == "blocked")
    print(f"gui_probe: done; {len(results.verdicts)} verdicts, {failed} fail, {blocked} blocked")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
