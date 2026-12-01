#!/usr/bin/env python3
"""Realized-window check for the log-search resync.

Run directly (``python3 log_search_realized_check.py``) or via
tests/python/test_log_search_realized.py.  With a real ``Gtk.TextBuffer``
it locks the property the 2026-11-24 log-search fix restored: after the
viewed text is rebuilt in place — the main window's info panel re-rendered
under the Short Prefix toggle and the level filter, and the Logs-tab
viewer's buffer trimmed by the live tail — an active search's highlights,
its stored match offsets, and its match counter all agree with the text
that is actually in the buffer.

The truth is read from the buffer, never from the search object: every
character offset is tested with ``has_tag``, each highlighted range must
read back as the query, the number of highlighted ranges must equal the
number of occurrences in the buffer text, and the current-match tag must
sit on exactly one of them. Stale offsets cannot pass that read: on a real
buffer a stale range reads as the wrong text or covers no occurrence at
all.

It runs as a child process on purpose: binding the GUI layer to real GTK
inside the pytest process would poison the mock-bound module caches the
other suites rely on.

Needs a display, and it must be one this script made itself: it starts a
private Xvfb and never opens the ambient display — a realized window
flashing on the operator's desktop mid-suite is exactly the leak this
guards against.  When no private display can be produced the check skips
rather than fall back.  Exit codes: 0 pass, 3 skip (no private display
available), anything else failure with a traceback on stderr.
"""

import os
import re
import shutil
import sys
import tempfile
import types
from unittest.mock import patch

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
TESTS_SRC = os.path.join(REPO_ROOT, "tests", "python")
for path in (PYTHON_SRC, TESTS_SRC):
    if path not in sys.path:
        sys.path.insert(0, path)

# Reuse the alignment check's display plumbing (private Xvfb, GTK env
# scrub, rebind dance) — importing it is side-effect free (main is guarded).
from alignment_realized_check import _ensure_display, _release_display

QUERY = "tank"
# A small viewer limit so the trim path runs on a few hundred lines
# instead of two megabytes of text.
_TRIM_LIMIT_CHARS = 3000
_LINES_BEFORE_TRIM = 120
_LINES_APPENDED = 80


def _pump(Gtk, rounds=5):
    for _ in range(rounds):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)


def _tagged_ranges(buf, tag):
    """Return every (start, end, text) run of characters carrying *tag*."""
    ranges = []
    start = None
    for offset in range(buf.get_char_count() + 1):
        tagged = offset < buf.get_char_count() and buf.get_iter_at_offset(offset).has_tag(tag)
        if tagged and start is None:
            start = offset
        elif not tagged and start is not None:
            ranges.append(
                (
                    start,
                    offset,
                    buf.get_text(
                        buf.get_iter_at_offset(start), buf.get_iter_at_offset(offset), True
                    ),
                )
            )
            start = None
    return ranges


def _assert_search_is_truthful(search, label):
    """The highlights, the stored offsets, and the counter must match the buffer."""
    buf = search.text_view.get_buffer()
    query = search.entry.get_text()
    text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
    expected = len(re.findall(re.escape(query), text, re.IGNORECASE))

    highlighted = _tagged_ranges(buf, search.tag_highlight)
    assert len(highlighted) == expected, (
        f"{label}: {len(highlighted)} highlighted ranges, buffer holds {expected} "
        f"occurrences of {query!r}; ranges={highlighted!r}"
    )
    for start, end, found in highlighted:
        assert found.lower() == query.lower(), (
            f"{label}: highlighted range [{start}:{end}] reads {found!r}, not {query!r}"
        )
    assert [(start, end) for start, end, _ in highlighted] == list(search.matches), (
        f"{label}: stored offsets {search.matches} differ from the highlighted ranges "
        f"{[(s, e) for s, e, _ in highlighted]}"
    )

    current = _tagged_ranges(buf, search.tag_current)
    assert len(current) == 1, f"{label}: {len(current)} current-match ranges, expected 1"
    current_range = (current[0][0], current[0][1])
    assert current_range in [(start, end) for start, end, _ in highlighted], (
        f"{label}: current match {current_range} does not sit on a highlighted range"
    )
    assert search.counter.get_text() == f"{search.current + 1} / {len(search.matches)}", (
        f"{label}: counter reads {search.counter.get_text()!r}, "
        f"state is {search.current + 1} / {len(search.matches)}"
    )


def _assert_search_is_empty(search, label):
    """A query with no occurrence highlights nothing and says so."""
    buf = search.text_view.get_buffer()
    highlighted = _tagged_ranges(buf, search.tag_highlight)
    assert not highlighted, f"{label}: {len(highlighted)} ranges still highlighted: {highlighted!r}"
    assert not _tagged_ranges(buf, search.tag_current), f"{label}: a current match is still tagged"
    assert search.counter.get_text() == "0 matches", (
        f"{label}: counter reads {search.counter.get_text()!r}"
    )


# The info panel's stored lines, as the window's message sink records them:
# session-log shape with the host tag and the file:line location that the
# Short Prefix toggle removes. Prefix lengths differ per line, so a re-render
# under the toggle moves every occurrence by a different amount.
_PANEL_LINES = [
    (
        "2026-11-24 10:00:01",
        "INFO",
        "[stewie] /opt/zfsutilities/bin/bashinit:412: INFO: Scrub tank started",
    ),
    (
        "2026-11-24 10:00:02",
        "WARN",
        "[stewie] /opt/zfsutilities/bin/zfsretain:88: WARN: tank/hold is held",
    ),
    (
        "2026-11-24 10:00:03",
        "INFO",
        "[stewie] python/gui.py:9: INFO: Snapshots on tank/vm-100 listed",
    ),
    ("2026-11-24 10:00:04", "FATAL", "[tweety] python/gui.py:10: FATAL: tank lookup failed"),
    ("2026-11-24 10:00:05", "INFO", "[tweety] python/gui.py:11: INFO: Backup finished"),
    ("2026-11-24 10:00:06", "INFO", "[tweety] python/gui.py:12: INFO: tank exported"),
]


def _check_info_panel_rerender(Gtk):
    """The real ``_render_info_panel`` keeps an active search truthful."""
    from gui_helpers import TextViewSearch
    from test_support import import_gui_fresh

    gui = import_gui_fresh("zfsutilities_gui")
    render = gui.ZFSUtilitiesWindow._render_info_panel

    window = Gtk.Window()
    info_text = Gtk.TextView()
    log_scrolled = Gtk.ScrolledWindow()
    log_scrolled.add(info_text)
    window.add(log_scrolled)
    window.set_default_size(700, 300)

    panel = types.SimpleNamespace(
        info_text=info_text,
        log_scrolled=log_scrolled,
        _info_panel_lines=list(_PANEL_LINES),
        _info_panel_level="INFO",
        _info_panel_short_prefix=True,
    )
    # The stub stands in for the window: bind the real line inserter the
    # re-render calls, exactly as a bound method would resolve it.
    panel._insert_info_line = gui.ZFSUtilitiesWindow._insert_info_line.__get__(panel)
    panel.info_search = TextViewSearch(info_text)
    panel.info_search.entry.set_text(QUERY)
    search = panel.info_search
    try:
        window.show_all()
        _pump(Gtk)

        render(panel)
        search.search()
        _assert_search_is_truthful(search, "info panel, short prefix")
        short_text = info_text.get_buffer().get_text(
            info_text.get_buffer().get_start_iter(), info_text.get_buffer().get_end_iter(), True
        )
        assert "[stewie]" not in short_text, "short prefix kept the host tag"
        print("PASS info panel: search highlights the short-prefix render")

        # Short Prefix off: the date, host tag, and file:line location come
        # back, so every occurrence moves and the line count stays.
        panel._info_panel_short_prefix = False
        render(panel)
        _assert_search_is_truthful(search, "info panel, full prefix")
        full_text = info_text.get_buffer().get_text(
            info_text.get_buffer().get_start_iter(), info_text.get_buffer().get_end_iter(), True
        )
        assert "[stewie]" in full_text and "2026-11-24" in full_text, "full prefix not restored"
        assert len(full_text) > len(short_text), "full prefix did not lengthen the text"
        print("PASS info panel: search follows the full-prefix re-render")

        # Level filter to WARN: the INFO lines leave the panel, so the
        # remaining occurrences shift down and the count drops.
        panel._info_panel_level = "WARN"
        render(panel)
        _assert_search_is_truthful(search, "info panel, WARN filter")
        assert "listed" not in info_text.get_buffer().get_text(
            info_text.get_buffer().get_start_iter(), info_text.get_buffer().get_end_iter(), True
        ), "INFO line survived the WARN filter"
        print("PASS info panel: search follows the WARN-level re-render")

        # Back to short prefix at WARN: two changes at once.
        panel._info_panel_short_prefix = True
        render(panel)
        _assert_search_is_truthful(search, "info panel, short prefix at WARN")
        print("PASS info panel: search follows a combined toggle and filter re-render")

        # The re-render that leaves no occurrence: the stored lines change
        # to ones without the query (a new run's messages arriving), so
        # every old offset is now wrong and nothing may stay highlighted.
        panel._info_panel_lines = [
            ("2026-11-24 10:01:00", "WARN", "[stewie] python/gui.py:20: WARN: Hold kept"),
            ("2026-11-24 10:01:01", "INFO", "[tweety] python/gui.py:21: INFO: Backup finished"),
        ]
        render(panel)
        _assert_search_is_empty(search, "info panel, no occurrence left")
        print(
            "PASS info panel: a re-render with no occurrence clears highlights and reads 0 matches"
        )
    finally:
        window.destroy()


def _viewer_app(Gtk):
    """A real Logs-tab viewer: text view, search group, scroll, status label."""
    from gui_helpers import TextViewSearch

    logs_text = Gtk.TextView()
    logs_text_scroll = Gtk.ScrolledWindow()
    logs_text_scroll.add(logs_text)
    logs_status_label = Gtk.Label()
    window = Gtk.Window()
    window.add(logs_text_scroll)
    window.set_default_size(700, 300)
    window.show_all()
    _pump(Gtk)
    app = types.SimpleNamespace(
        logs_text=logs_text,
        logs_text_scroll=logs_text_scroll,
        logs_status_label=logs_status_label,
        logs_search=TextViewSearch(logs_text),
        logs_viewer_level=None,
        logs_short_prefix=False,
        _log_index=None,
        _logs_tail_timer=None,
    )
    app._window = window
    return app


def _check_tail_trim_resync(Gtk):
    """The live tail's buffer trim keeps an active search truthful."""
    import logs_page

    app = _viewer_app(Gtk)
    search = app.logs_search
    log_dir = tempfile.mkdtemp(prefix="log-search-realized-")
    log_path = os.path.join(log_dir, "session.log")
    try:
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.writelines(f"line {n:04d} tank step {n}\n" for n in range(_LINES_BEFORE_TRIM))

        # The initial load the viewer performs when a log is opened.
        with open(log_path, "rb") as fh:
            buf = app.logs_text.get_buffer()
            buf.set_text(fh.read().decode("utf-8"))
        app._logs_current_path = log_path
        app._logs_file_size = os.path.getsize(log_path)
        app._logs_read_offset = app._logs_file_size

        search.entry.set_text(QUERY)
        search.search()
        _assert_search_is_truthful(search, "viewer, before the trim")
        matches_before = len(search.matches)
        print(f"PASS viewer: search highlights the loaded log ({matches_before} matches)")

        with open(log_path, "a", encoding="utf-8") as fh:
            # The appended lines carry NO occurrence: the only reason the
            # search must resync is the trim shifting every stored offset,
            # which is exactly the case the forced refresh exists for.
            fh.writelines(
                f"line {n:04d} plain step {n}\n"
                for n in range(_LINES_BEFORE_TRIM, _LINES_BEFORE_TRIM + _LINES_APPENDED)
            )
        # A live-tail tick that must trim: the buffer plus the new text
        # exceeds the (reduced) viewer limit.
        with patch.object(logs_page, "MAX_VIEWER_BUFFER_CHARS", _TRIM_LIMIT_CHARS):
            assert logs_page._tail_log_file(app) is True, "tail stopped"

        text = app.logs_text.get_buffer().get_text(
            app.logs_text.get_buffer().get_start_iter(),
            app.logs_text.get_buffer().get_end_iter(),
            True,
        )
        assert "line 0000" not in text, "the trim did not drop the head of the buffer"
        assert "line 0199" in text, "the appended tail is missing"
        _assert_search_is_truthful(search, "viewer, after the trim")
        assert len(search.matches) < matches_before, (
            f"trim kept every match ({len(search.matches)}); the head was not dropped"
        )
        print(f"PASS viewer: search follows the buffer trim ({len(search.matches)} matches left)")
    finally:
        app._window.destroy()
        shutil.rmtree(log_dir, ignore_errors=True)


def _run_checks():
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    _check_info_panel_rerender(Gtk)
    _check_tail_trim_resync(Gtk)


def main():
    # The GUI layer writes session logs; keep them out of /var and out of
    # the repo before anything imports the logging module.
    scratch_root = tempfile.mkdtemp(prefix="log-search-realized-logs-")
    os.environ.setdefault("ZFSUTILITIES_LOG_DIR", scratch_root)
    xvfb = None
    try:
        xvfb = _ensure_display()
        _run_checks()
    finally:
        _release_display(xvfb)
        shutil.rmtree(scratch_root, ignore_errors=True)
    print("LOG-SEARCH-REALIZED-OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
