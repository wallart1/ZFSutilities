"""Tests for GUI infrastructure — GTK mocking, docs viewer, and page mappings."""

import ast
import contextlib
import os
import re
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from test_support import (
    REPO_ROOT,
    capture_logs,
    import_gui_fresh,
    mock_gtk,
    temp_config_dir,
    temp_user_config_dir,
)

GUI_PY_PATH = os.path.join(REPO_ROOT, "python", "zfsutilities_gui.py")
GTK_GUI_HTML_PATH = os.path.join(REPO_ROOT, "docs", "site", "user-guide", "gtk-gui", "index.html")


def extract_page_anchors_from_source(filepath):
    """Parse zfsutilities_gui.py and return the _PAGE_ANCHORS dict."""
    with open(filepath) as f:
        tree = ast.parse(f.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "ZFSUtilitiesWindow":
            for item in node.body:
                value = None
                if isinstance(item, ast.Assign):
                    for target in item.targets:
                        if isinstance(target, ast.Name) and target.id == "_PAGE_ANCHORS":
                            value = item.value
                            break
                elif isinstance(item, ast.AnnAssign) and (
                    isinstance(item.target, ast.Name) and item.target.id == "_PAGE_ANCHORS"
                ):
                    value = item.value
                if value is not None and isinstance(value, ast.Dict):
                    return {
                        ast.literal_eval(k): ast.literal_eval(v)
                        for k, v in zip(value.keys, value.values)
                    }
    return {}


def extract_html_anchor_ids(html_path):
    """Return all id attribute values from the given HTML file."""
    with open(html_path) as f:
        content = f.read()
    return set(re.findall(r'id="([^"]+)"', content))


class TestGiImportGuards(unittest.TestCase):
    """Every suite that needs real GTK bindings must declare and guard that.

    Two guard mechanisms exist (both recorded in tests/requirements.manifest):

    - Suites importing a GUI module (see test_support.GUI_MODULES) at module
      level must import it through test_support.import_or_skip_gi, so
      collection survives without gi.
    - Suites touching GUI modules only inside test bodies — via @patch
      decorators targeting GUI modules, or runtime GUI imports outside a
      mock_gtk() context — must set ``pytestmark = requires_gi`` so the whole
      suite skips cleanly when gi is absent.

    Imports of GUI modules inside a mock_gtk() context need no guard. An
    import inside a helper *function* is acceptable when every call site of
    that helper is itself inside a mock_gtk() context (proved statically).
    """

    def _annotate_parents(self, tree):
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                child._parent = node

    def _under_mock_gtk(self, node):
        """True when *node* sits inside a ``with`` block whose context manager
        is a mock_gtk-family call (mock_gtk itself or a local wrapper such as
        _mock_gtk_with_app_window)."""
        parent = getattr(node, "_parent", None)
        while parent is not None:
            if isinstance(parent, ast.With):
                for item in parent.items:
                    call = item.context_expr
                    if isinstance(call, ast.Call):
                        func = call.func
                        name = None
                        if isinstance(func, ast.Name):
                            name = func.id
                        elif isinstance(func, ast.Attribute):
                            name = func.attr
                        if name and "mock_gtk" in name:
                            return True
            parent = getattr(parent, "_parent", None)
        return False

    def _is_marked(self, source):
        return bool(
            re.search(r"^\w+\s*=\s*import_or_skip_gi\(", source, re.MULTILINE)
            or re.search(r"^pytestmark\s*=\s*requires_gi", source, re.MULTILINE)
        )

    def _top_level_imports(self, path):
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        names = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
        return names

    def _module_level_imports_including_blocks(self, path):
        """Imports executed at module level, including inside module-level
        ``with``/``try``/``if`` blocks (e.g. a module-level mock_gtk()
        context), but not inside functions or classes.  A module-level
        ``x = import_gui_fresh("mod")`` call counts as an import of
        ``mod`` — it binds the module at collection time the same way."""
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        names = set()

        def _fresh_import_target(value):
            """mod name for `import_gui_fresh("mod")` call nodes, else None."""
            if (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id == "import_gui_fresh"
                and value.args
                and isinstance(value.args[0], ast.Constant)
                and isinstance(value.args[0].value, str)
            ):
                return value.args[0].value.split(".")[0]
            return None

        def walk(node):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                if isinstance(child, ast.Import):
                    names.update(alias.name.split(".")[0] for alias in child.names)
                elif isinstance(child, ast.ImportFrom) and child.level == 0 and child.module:
                    names.add(child.module.split(".")[0])
                elif isinstance(child, (ast.Assign, ast.Expr)):
                    target = _fresh_import_target(child.value)
                    if target:
                        names.add(target)
                walk(child)

        walk(tree)
        return names

    def _gui_patch_decorators(self, path, gui_modules):
        """Return GUI modules referenced by @patch/@patch.object decorators."""
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        hits = set()

        def visit_decorator(dec):
            call = dec if isinstance(dec, ast.Call) else None
            if call is None:
                return
            func = call.func
            is_patch = (isinstance(func, ast.Name) and func.id in ("patch", "patch_object")) or (
                isinstance(func, ast.Attribute) and func.attr in ("patch", "object")
            )
            if not is_patch or not call.args:
                return
            first = call.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                root = first.value.split(".")[0]
                if root in gui_modules:
                    hits.add(root)
            elif isinstance(first, ast.Name) and first.id in gui_modules:
                hits.add(first.id)

        for node in ast.walk(tree):
            deco_list = getattr(node, "decorator_list", None)
            if deco_list:
                for dec in deco_list:
                    visit_decorator(dec)
        return hits

    def _manifest_gi_python_suites(self):
        entries = set()
        manifest = os.path.join(REPO_ROOT, "tests", "requirements.manifest")
        with open(manifest, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("#") or not line:
                    continue
                fields = line.split()
                if fields[0] == "gi" and fields[-1].startswith("tests/python/"):
                    entries.add(os.path.basename(fields[-1]))
        return entries

    def test_module_level_gui_imports_use_import_guard(self):
        from test_support import GUI_MODULES

        tests_dir = os.path.join(REPO_ROOT, "tests", "python")
        offenders = []
        for fname in sorted(os.listdir(tests_dir)):
            if not fname.startswith("test_") or not fname.endswith(".py"):
                continue
            if fname == "test_support.py":
                continue
            path = os.path.join(tests_dir, fname)
            gui_imports = self._top_level_imports(path) & set(GUI_MODULES)
            if gui_imports:
                with open(path, encoding="utf-8") as fh:
                    source = fh.read()
                if not re.search(r"import_or_skip_gi\(", source):
                    offenders.append(f"{fname} (imports: {', '.join(sorted(gui_imports))})")
        self.assertEqual(
            offenders,
            [],
            "suites with module-level GUI imports must use import_or_skip_gi:\n  "
            + "\n  ".join(offenders),
        )

    def test_gui_patch_decorators_use_skip_marker(self):
        from test_support import GUI_MODULES

        tests_dir = os.path.join(REPO_ROOT, "tests", "python")
        offenders = []
        for fname in sorted(os.listdir(tests_dir)):
            if not fname.startswith("test_") or not fname.endswith(".py"):
                continue
            if fname == "test_support.py":
                continue
            path = os.path.join(tests_dir, fname)
            gui_targets = self._gui_patch_decorators(path, set(GUI_MODULES))
            if not gui_targets:
                continue
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
            # Already fully guarded at collection (import guard) or module
            # level (skipif marker): nothing more to prove.
            if re.search(r"import_or_skip_gi\(", source) or re.search(
                r"^pytestmark\s*=\s*requires_gi", source, re.MULTILINE
            ):
                continue
            # Otherwise the patch would import the GUI module at test-call
            # time — safe only if the module is imported at module level
            # (e.g. inside a module-level mock_gtk() block), so the patch
            # resolves from sys.modules instead of importing.
            module_imports = self._module_level_imports_including_blocks(path)
            unguarded = gui_targets - module_imports
            if unguarded:
                offenders.append(f"{fname} (patch targets: {', '.join(sorted(unguarded))})")
        self.assertEqual(
            offenders,
            [],
            "suites patching GUI modules via decorators must set "
            "pytestmark = requires_gi:\n  " + "\n  ".join(offenders),
        )

    def test_manifest_matches_guarded_suites(self):
        tests_dir = os.path.join(REPO_ROOT, "tests", "python")
        guarded = set()
        for fname in sorted(os.listdir(tests_dir)):
            if not fname.startswith("test_") or not fname.endswith(".py"):
                continue
            if fname == "test_support.py":
                continue
            path = os.path.join(tests_dir, fname)
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
            # Module-level guards only: a guard used inside a test method
            # (indented) skips that test alone and needs no manifest entry.
            if re.search(r"^\w+\s*=\s*import_or_skip_gi\(", source, re.MULTILINE) or re.search(
                r"^pytestmark\s*=\s*requires_gi", source, re.MULTILINE
            ):
                guarded.add(fname)
        self.assertEqual(
            guarded,
            self._manifest_gi_python_suites(),
            "tests/requirements.manifest gi entries must exactly match the "
            "suites guarded at module level (import_or_skip_gi or "
            "pytestmark = requires_gi)",
        )

    def test_in_function_gui_imports_are_mock_wrapped(self):
        from test_support import GUI_MODULES

        tests_dir = os.path.join(REPO_ROOT, "tests", "python")
        offenders = []
        for fname in sorted(os.listdir(tests_dir)):
            if not fname.startswith("test_") or not fname.endswith(".py"):
                continue
            if fname == "test_support.py":
                continue
            path = os.path.join(tests_dir, fname)
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
            if self._is_marked(source):
                continue  # marked suites skip wholesale in bare containers
            tree = ast.parse(source)
            self._annotate_parents(tree)
            # Functions that import a GUI module outside a mock_gtk context.
            flagged = {}
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                gui_names = set()
                for stmt in ast.walk(node):
                    if isinstance(stmt, ast.Import):
                        targets = [a.name.split(".")[0] for a in stmt.names]
                    elif isinstance(stmt, ast.ImportFrom) and stmt.level == 0 and stmt.module:
                        targets = [stmt.module.split(".")[0]]
                    else:
                        continue
                    hits = [t for t in targets if t in GUI_MODULES]
                    if hits and not self._under_mock_gtk(stmt):
                        gui_names.update(hits)
                if gui_names:
                    flagged[node.name] = gui_names
            if not flagged:
                continue
            # Every call site of a flagged function must be under mock_gtk.
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = None
                if isinstance(func, ast.Name):
                    name = func.id
                elif isinstance(func, ast.Attribute):
                    name = func.attr
                if name in flagged and not self._under_mock_gtk(node):
                    offenders.append(f"{fname}: {name}() imports {sorted(flagged[name])}")
                    del flagged[name]  # report each function once
        self.assertEqual(
            offenders,
            [],
            "helper functions importing GUI modules outside mock_gtk() must "
            "only be called inside mock_gtk() contexts:\n  " + "\n  ".join(offenders),
        )

    def test_in_function_gui_imports_are_guarded(self):
        """In-function imports of GUI modules must never bind a stale cache.

        A bare ``import <gui_module>`` inside a test or helper picks up
        whatever binding happens to be cached — real (cached by another
        suite's collection-time or decorator-driven import) or mock-bound by
        another context — which produced the xdist flakes where real Gtk
        classes were mixed with mock Gtk. Allowed forms: under a mock_gtk
        context (fresh or sticky, established by the suite's own first
        import), after an explicit sys.modules.pop of that module in the same
        function, or via test_support.import_gui_fresh. Bare imports with no
        context and no pop are rejected.
        """
        from test_support import GUI_MODULES

        tests_dir = os.path.join(REPO_ROOT, "tests", "python")
        offenders = []
        for fname in sorted(os.listdir(tests_dir)):
            if not fname.startswith("test_") or not fname.endswith(".py"):
                continue
            if fname == "test_support.py":
                continue
            path = os.path.join(tests_dir, fname)
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            self._annotate_parents(tree)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    items = [(a.name.split(".")[0], node.lineno) for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    items = [(node.module.split(".")[0], node.lineno)]
                else:
                    continue
                for name, lineno in items:
                    if name not in GUI_MODULES:
                        continue
                    # enclosing function
                    func = getattr(node, "_parent", None)
                    while func is not None and not isinstance(
                        func, (ast.FunctionDef, ast.AsyncFunctionDef)
                    ):
                        func = getattr(func, "_parent", None)
                    if func is None:
                        continue  # module-level import: R1/stickiness domain
                    if self._under_mock_gtk(node):
                        continue  # any mock context provides fake gi
                    popped = any(
                        isinstance(n, ast.Call)
                        and isinstance(n.func, ast.Attribute)
                        and n.func.attr == "pop"
                        and n.args
                        and isinstance(n.args[0], ast.Constant)
                        and n.args[0].value == name
                        for n in ast.walk(func)
                    )
                    if not popped:
                        offenders.append(f"{fname}:{lineno} imports {name} bare")
        self.assertEqual(
            offenders,
            [],
            "in-function GUI imports need a mock_gtk context, a prior "
            "sys.modules.pop, or import_gui_fresh:\n  " + "\n  ".join(offenders),
        )

    def test_multi_version_gi_namespaces_are_pinned(self):
        """Gdk/WebKit2/Gtk have several parallel-installed versions (e.g.
        Gdk 3.0 vs 4.0 on Mint), so importing them without gi.require_version
        in the same file picks whichever loads first and can crash standalone
        imports. Any python/ module importing one of these namespaces must pin
        it (convention already used by main.py and docs_viewer.py)."""
        multi_version = ("Gdk", "Gtk", "WebKit2")
        python_dir = os.path.join(REPO_ROOT, "python")
        offenders = []
        for fname in sorted(os.listdir(python_dir)):
            if not fname.endswith(".py"):
                continue
            path = os.path.join(python_dir, fname)
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
            for node in ast.walk(ast.parse(source)):
                if not (isinstance(node, ast.ImportFrom) and node.module == "gi.repository"):
                    continue
                for alias in node.names:
                    base = alias.name.split(".")[0]
                    if base in multi_version:
                        pinned = re.search(
                            rf'require_version\(\s*["\']({re.escape(base)})["\']',
                            source,
                        )
                        if not pinned:
                            offenders.append(f"{fname}: imports {alias.name} unpinned")
        self.assertEqual(
            offenders,
            [],
            "gi namespaces with multiple installed versions must be pinned "
            "with gi.require_version in the same file:\n  " + "\n  ".join(offenders),
        )


class TestPageAnchorMapping(unittest.TestCase):
    """Verify every GUI page maps to a real anchor in the built docs."""

    @classmethod
    def setUpClass(cls):
        cls.page_anchors = extract_page_anchors_from_source(GUI_PY_PATH)
        cls.html_ids = extract_html_anchor_ids(GTK_GUI_HTML_PATH)

    def test_all_pages_have_anchors(self):
        self.assertGreater(len(self.page_anchors), 0)
        expected_pages = {
            "dashboard",
            "backup",
            "offsite",
            "restore",
            "schedule",
            "checkagainst",
            "memory",
            "disks",
            "pools",
            "datasets",
            "retention",
            "logs",
        }
        self.assertEqual(set(self.page_anchors.keys()), expected_pages)

    def test_all_anchors_exist_in_html(self):
        missing = []
        for page, anchor in self.page_anchors.items():
            if anchor not in self.html_ids:
                missing.append(f"{page} -> #{anchor}")
        if missing:
            self.fail(f"Missing anchors in {GTK_GUI_HTML_PATH}:\n  " + "\n  ".join(missing))

    def test_all_tab_anchors_have_page_mapping(self):
        """Every *-tab anchor in the HTML must have a corresponding GUI page."""
        tab_anchors = {a for a in self.html_ids if a.endswith("-tab")}
        mapped_anchors = set(self.page_anchors.values())
        unmapped = tab_anchors - mapped_anchors
        if unmapped:
            self.fail(f"GUI pages missing for HTML anchors: {sorted(unmapped)}")


class TestDocsViewerNavigation(unittest.TestCase):
    """Verify DocsViewerWindow.navigate_to_anchor scrolling logic."""

    _STARTED = 0
    _FINISHED = 2

    def _make_window(self, gtk_mock):
        from unittest.mock import MagicMock

        from test_support import import_gui_fresh

        docs_viewer = import_gui_fresh("docs_viewer")

        script_dir = os.path.join(REPO_ROOT, "python")
        win = docs_viewer.DocsViewerWindow(script_dir)
        # Replace the shared webview mock with a fresh one so call counts
        # are isolated between tests.
        win._webview = MagicMock()
        win._webview.get_uri.return_value = ""
        home = "file:///fake/docs/site/index.html"
        gui = "file:///fake/docs/site/user-guide/gtk-gui/index.html"
        win._home_uri = home
        win._gui_uri = gui
        win._page_loaded = False
        win._pending_anchor = None
        return win

    def test_navigate_when_already_on_base_page_and_loaded(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._page_loaded = True
            win._webview.get_uri.return_value = win._gui_uri

            win.navigate_to_anchor("backup-tab")

            win._webview.load_uri.assert_not_called()
            win._webview.evaluate_javascript.assert_called_once()
            args, _ = win._webview.evaluate_javascript.call_args
            self.assertIn("backup-tab", args[0])
            self.assertIn("scrollIntoView", args[0])

    def test_navigate_when_not_yet_loaded(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._page_loaded = False
            win._webview.get_uri.return_value = ""

            win.navigate_to_anchor("restore-tab")

            win._webview.load_uri.assert_called_once_with(win._gui_uri)
            win._webview.evaluate_javascript.assert_not_called()
            self.assertEqual(win._pending_anchor, "restore-tab")

    def test_navigate_when_on_different_page(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._page_loaded = True
            win._webview.get_uri.return_value = "file:///fake/docs/site/other.html"

            win.navigate_to_anchor("pools-tab")

            win._webview.load_uri.assert_called_once_with(win._gui_uri)
            win._webview.evaluate_javascript.assert_not_called()
            self.assertEqual(win._pending_anchor, "pools-tab")

    def test_pending_anchor_scrolls_after_load_finished(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._pending_anchor = "retention-tab"

            # Simulate the load-changed FINISHED signal
            win._on_load_changed(win._webview, self._FINISHED)

            # Theme apply + scroll are also run on FINISHED.
            self.assertEqual(win._webview.evaluate_javascript.call_count, 2)
            args, _ = win._webview.evaluate_javascript.call_args
            self.assertIn("retention-tab", args[0])
            self.assertIn("scrollIntoView", args[0])
            self.assertIsNone(win._pending_anchor)

    def test_load_started_clears_page_loaded(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._page_loaded = True

            win._on_load_changed(win._webview, self._STARTED)

            self.assertFalse(win._page_loaded)

    def test_docs_viewer_has_zoom_buttons(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            self.assertTrue(hasattr(win, "_btn_zoom_in"))
            self.assertTrue(hasattr(win, "_btn_zoom_out"))
            self.assertTrue(hasattr(win, "_btn_zoom_reset"))

    def test_toolbar_buttons_use_symbolic_icons(self):
        with mock_gtk() as gtk_mock:
            import importlib

            import docs_viewer

            importlib.reload(docs_viewer)
            gtk_mock.Image.new_from_icon_name.reset_mock()
            script_dir = os.path.join(REPO_ROOT, "python")
            with temp_user_config_dir():
                win = docs_viewer.DocsViewerWindow(script_dir)
            try:
                calls = gtk_mock.Image.new_from_icon_name.call_args_list
                icon_names = {c.args[0] for c in calls}
                expected = {
                    "go-previous-symbolic",
                    "go-next-symbolic",
                    "view-refresh-symbolic",
                    "go-home-symbolic",
                    "list-add-symbolic",
                    "list-remove-symbolic",
                }
                self.assertTrue(expected.issubset(icon_names))
            finally:
                win._docs_server.stop()

    def test_tool_button_can_use_text_label(self):
        with mock_gtk() as gtk_mock:
            import importlib

            import docs_viewer

            importlib.reload(docs_viewer)
            win = self._make_window(gtk_mock)
            gtk_mock.Label.reset_mock()
            docs_viewer.DocsViewerWindow._make_tool_button(
                win, None, "Reset zoom", lambda _btn: None, label_text="1"
            )
            gtk_mock.Label.assert_called_once_with(label="1")
            label = gtk_mock.Label.return_value
            set_image_calls = gtk_mock.Button.return_value.set_image.call_args_list
            self.assertTrue(
                any(call.args[0] is label for call in set_image_calls),
                "Label widget was not set as button image",
            )

    def test_zoom_in(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._zoom_level = 1.0

            win._on_zoom_in(None)

            win._webview.set_zoom_level.assert_called_once()
            args, _ = win._webview.set_zoom_level.call_args
            self.assertAlmostEqual(args[0], 1.1, places=5)

    def test_zoom_out(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._zoom_level = 1.0

            win._on_zoom_out(None)

            win._webview.set_zoom_level.assert_called_once()
            args, _ = win._webview.set_zoom_level.call_args
            self.assertAlmostEqual(args[0], 1.0 / 1.1, places=5)

    def test_zoom_reset(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._zoom_level = 1.5

            win._on_zoom_reset(None)

            win._webview.set_zoom_level.assert_called_once_with(1.0)
            self.assertEqual(win._zoom_level, 1.0)

    def test_zoom_respects_limits(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._zoom_level = 3.0

            win._on_zoom_in(None)
            self.assertEqual(win._zoom_level, 3.0)

            win._zoom_level = 0.5
            win._on_zoom_out(None)
            self.assertEqual(win._zoom_level, 0.5)

    def test_back_button_navigates_back_when_possible(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._webview.can_go_back.return_value = True

            win._on_back(None)

            win._webview.go_back.assert_called_once()

    def test_back_button_does_nothing_when_cannot_go_back(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._webview.can_go_back.return_value = False

            win._on_back(None)

            win._webview.go_back.assert_not_called()

    def test_forward_button_navigates_forward_when_possible(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._webview.can_go_forward.return_value = True

            win._on_forward(None)

            win._webview.go_forward.assert_called_once()

    def test_forward_button_does_nothing_when_cannot_go_forward(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._webview.can_go_forward.return_value = False

            win._on_forward(None)

            win._webview.go_forward.assert_not_called()

    def test_update_nav_buttons_sets_sensitivity(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._btn_back = MagicMock()
            win._btn_forward = MagicMock()
            win._webview.can_go_back.return_value = True
            win._webview.can_go_forward.return_value = False

            win._update_nav_buttons()

            win._btn_back.set_sensitive.assert_called_once_with(True)
            win._btn_forward.set_sensitive.assert_called_once_with(False)

    def test_tool_button_is_configured_for_toolbar(self):
        with mock_gtk() as gtk_mock:
            import docs_viewer

            win = self._make_window(gtk_mock)
            btn = docs_viewer.DocsViewerWindow._make_tool_button(
                win, "go-previous-symbolic", "Go back", lambda _btn: None
            )
            btn.set_always_show_image.assert_called_with(True)
            btn.set_focus_on_click.assert_called_with(False)
            btn.get_style_context().add_class.assert_called_with("docs-toolbar-btn")

    def _make_decision(self, uri):
        from unittest.mock import MagicMock

        decision = MagicMock()
        request = decision.get_navigation_action.return_value.get_request.return_value
        request.get_uri.return_value = uri
        return decision

    def test_on_decide_policy_uses_navigation_action(self):
        with mock_gtk() as gtk_mock:
            from gi.repository import WebKit2

            win = self._make_window(gtk_mock)
            decision = self._make_decision("http://127.0.0.1:8000/user-guide/gtk-gui/")

            result = win._on_decide_policy(
                win._webview, decision, WebKit2.PolicyDecisionType.NAVIGATION_ACTION
            )

            decision.get_navigation_action.assert_called_once()
            self.assertFalse(result)

    def test_on_decide_policy_allows_allowed_scheme(self):
        with mock_gtk() as gtk_mock:
            from gi.repository import WebKit2

            win = self._make_window(gtk_mock)
            decision = self._make_decision("http://127.0.0.1:8000/user-guide/daily-backup/")

            result = win._on_decide_policy(
                win._webview, decision, WebKit2.PolicyDecisionType.NAVIGATION_ACTION
            )

            decision.ignore.assert_not_called()
            self.assertFalse(result)

    def test_on_decide_policy_blocks_unknown_scheme(self):
        with mock_gtk() as gtk_mock:
            from gi.repository import WebKit2

            win = self._make_window(gtk_mock)
            decision = self._make_decision("mailto:test@example.com")

            result = win._on_decide_policy(
                win._webview, decision, WebKit2.PolicyDecisionType.NAVIGATION_ACTION
            )

            decision.ignore.assert_called_once()
            self.assertTrue(result)

    def test_on_decide_policy_non_navigation_returns_false(self):
        with mock_gtk() as gtk_mock:
            from gi.repository import WebKit2

            win = self._make_window(gtk_mock)
            decision = self._make_decision("http://127.0.0.1:8000/")

            result = win._on_decide_policy(
                win._webview, decision, WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION
            )

            decision.get_navigation_action.assert_not_called()
            self.assertFalse(result)


class TestDocsViewerStatePersistence(unittest.TestCase):
    """Verify docs viewer geometry, zoom, and theme persistence."""

    def _make_window(self, gtk_mock, config=None):
        from test_support import import_gui_fresh

        docs_viewer = import_gui_fresh("docs_viewer")

        script_dir = os.path.join(REPO_ROOT, "python")
        # Construction loads saved per-user UI state; isolate it from the
        # developer's real home directory.
        with temp_user_config_dir():
            return docs_viewer.DocsViewerWindow(script_dir, config=config)

    def test_loads_default_state_when_no_config(self):
        with mock_gtk() as gtk_mock:
            with temp_config_dir():
                win = self._make_window(gtk_mock, config={})
                self.assertEqual(win._zoom_level, 1.0)
                self.assertEqual(win._theme, "default")

    def test_restores_geometry_and_zoom_from_config(self):
        with mock_gtk() as gtk_mock:
            config = {
                "ui_state": {
                    "docs_viewer": {
                        "width": 1024,
                        "height": 768,
                        "x": 40,
                        "y": 60,
                        "zoom": 1.5,
                        "theme": "slate",
                    }
                }
            }
            win = self._make_window(gtk_mock, config)
            win.resize = MagicMock()
            win.move = MagicMock()
            win.maximize = MagicMock()

            win._restore_geometry()

            self.assertEqual(win._zoom_level, 1.5)
            self.assertEqual(win._theme, "slate")
            win.resize.assert_called_once_with(1024, 768)
            win.move.assert_called_once_with(40, 60)
            win.maximize.assert_not_called()

    def test_restores_maximized_state(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._docs_state = {"maximized": True}
            win.resize = MagicMock()
            win.move = MagicMock()
            win.maximize = MagicMock()

            win._restore_geometry()

            win.maximize.assert_called_once()
            win.resize.assert_not_called()

    def test_apply_theme_checks_palette_radio(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._webview = MagicMock()

            win._apply_theme("slate")

            win._webview.evaluate_javascript.assert_called_once()
            args, _ = win._webview.evaluate_javascript.call_args
            js = args[0]
            self.assertIn('input[type=\\"radio\\"][name=\\"__palette\\"]', js)
            self.assertIn("data-md-color-scheme", js)
            self.assertIn("slate", js)
            self.assertIn("dispatchEvent", js)

    def test_capture_theme_parses_reported_scheme(self):
        with mock_gtk() as gtk_mock, temp_config_dir():
            win = self._make_window(gtk_mock)
            win._webview = MagicMock()
            win._webview.evaluate_javascript_finish.return_value = MagicMock()
            win._webview.evaluate_javascript_finish.return_value.to_string.return_value = '"slate"'
            win._config = None  # exercise the per-user state save path
            # With no saved geometry, _do_save() would consult the mocked
            # Gtk window; report maximized so the save skips geometry.
            win._maximized = True

            win._on_theme_captured(win._webview, MagicMock(), None)

            self.assertEqual(win._theme, "slate")

    def test_preload_theme_seeds_target_localstorage(self):
        with mock_gtk() as gtk_mock:
            win = self._make_window(gtk_mock)
            win._webview = MagicMock()
            win._theme = "slate"

            win._preload_theme("http://127.0.0.1:8000/user-guide/gtk-gui/index.html")

            win._webview.evaluate_javascript.assert_called_once()
            args, _ = win._webview.evaluate_javascript.call_args
            js = args[0]
            self.assertIn("localStorage.setItem", js)
            self.assertIn("/user-guide/gtk-gui/", js)
            self.assertIn("__palette", js)
            self.assertIn("slate", js)
            self.assertIn("index", js)

    def test_theme_script_message_updates_saved_theme(self):
        with mock_gtk() as gtk_mock:
            import backup_config

            with temp_config_dir():
                config = {"ui_state": {}}
                win = self._make_window(gtk_mock, config)
                win._webview = MagicMock()
                win._theme = "default"
                win.get_window = MagicMock(return_value=None)
                win.get_size = MagicMock(return_value=(900, 700))
                win.get_position = MagicMock(return_value=(10, 20))

                js_result = MagicMock()
                js_result.get_js_value.return_value.to_string.return_value = '"slate"'
                win._on_theme_script_message(None, js_result)

                self.assertEqual(win._theme, "slate")
                saved = backup_config.load_config()
                self.assertEqual(saved["ui_state"]["docs_viewer"]["theme"], "slate")

    def test_save_persists_docs_viewer_state(self):
        with mock_gtk() as gtk_mock:
            import backup_config

            with temp_config_dir():
                config = {"ui_state": {}}
                win = self._make_window(gtk_mock, config)
                win._webview = MagicMock()
                win._zoom_level = 1.25
                win._theme = "slate"
                win.get_window = MagicMock(return_value=None)
                win.get_size = MagicMock(return_value=(900, 700))
                win.get_position = MagicMock(return_value=(10, 20))

                win._do_save()

                saved = backup_config.load_config()
                dv = saved["ui_state"]["docs_viewer"]
                self.assertEqual(dv["zoom"], 1.25)
                self.assertEqual(dv["theme"], "slate")
                self.assertEqual(dv["width"], 900)
                self.assertEqual(dv["height"], 700)
                self.assertEqual(dv["x"], 10)
                self.assertEqual(dv["y"], 20)
                self.assertFalse(dv["maximized"])


class TestEnableCtrlClickDeselect(unittest.TestCase):
    """Unit tests for gui_helpers.enable_ctrl_click_deselect.

    The handler must grab focus only on a Ctrl-modified left press onto an
    unfocused view, mirroring GTK's own modifier test ((state & mask) ==
    mask with the MODIFIER_INTENT_MODIFY_SELECTION mask), and always
    return False so GTK's own gesture handling still runs.
    """

    CTRL = 0x4  # Gdk.ModifierType.CONTROL_MASK on every supported platform
    SHIFT = 0x1

    def _handler_and_view(self):
        """Wire a mock view; return (handler, view, gdk_mock)."""
        with mock_gtk():
            import gui_helpers

            view = MagicMock()
            gui_helpers.enable_ctrl_click_deselect(view)
            view.connect.assert_called_once()
            signal, handler = view.connect.call_args.args
            self.assertEqual(signal, "button-press-event")
            # The bound module's Gdk, not the Gtk mock's nested copy.
            return handler, view, gui_helpers.Gdk

    @staticmethod
    def _event(button=1, state=CTRL):
        return SimpleNamespace(button=button, state=state)

    def _invoke(self, mask=CTRL, focused=False, button=1, state=CTRL):
        handler, view, _gdk = self._handler_and_view()
        view.has_focus.return_value = focused
        view.get_modifier_mask.return_value = mask
        result = handler(view, self._event(button=button, state=state))
        return result, view

    def test_ctrl_left_press_on_unfocused_view_grabs_focus(self):
        handler, view, gdk = self._handler_and_view()
        view.has_focus.return_value = False
        view.get_modifier_mask.return_value = self.CTRL
        result = handler(view, self._event())
        self.assertFalse(result)
        view.get_modifier_mask.assert_called_once_with(gdk.ModifierIntent.MODIFY_SELECTION)
        view.grab_focus.assert_called_once_with()

    def test_plain_left_press_never_grabs(self):
        handler, view, _gdk = self._handler_and_view()
        view.has_focus.return_value = False
        view.get_modifier_mask.return_value = self.CTRL
        result = handler(view, self._event(state=0))
        self.assertFalse(result)
        # The modifier mask is queried (GTK does the same on every press);
        # only the focus grab must not happen without the modifier.
        view.grab_focus.assert_not_called()

    def test_ctrl_right_press_never_grabs(self):
        handler, view, _gdk = self._handler_and_view()
        view.has_focus.return_value = False
        result = handler(view, self._event(button=3))
        self.assertFalse(result)
        view.get_modifier_mask.assert_not_called()
        view.grab_focus.assert_not_called()

    def test_ctrl_middle_press_never_grabs(self):
        handler, view, _gdk = self._handler_and_view()
        view.has_focus.return_value = False
        result = handler(view, self._event(button=2))
        self.assertFalse(result)
        view.get_modifier_mask.assert_not_called()
        view.grab_focus.assert_not_called()

    def test_focused_view_never_grabs(self):
        result, view = self._invoke(focused=True)
        self.assertFalse(result)
        view.get_modifier_mask.assert_not_called()
        view.grab_focus.assert_not_called()

    def test_extra_modifiers_still_match_gtk_semantics(self):
        # GTK's test is (state & mask) == mask: extra modifiers in the
        # event state do not block the grab.
        result, view = self._invoke(state=self.CTRL | self.SHIFT)
        self.assertFalse(result)
        view.grab_focus.assert_called_once_with()

    def test_partial_mask_match_never_grabs(self):
        # A compound custom mask must be fully present in the state.
        result, view = self._invoke(mask=self.CTRL | self.SHIFT, state=self.CTRL)
        self.assertFalse(result)
        view.grab_focus.assert_not_called()


class TestGtkMocking(unittest.TestCase):
    def test_gi_repository_available(self):
        with mock_gtk():
            self.assertIn("gi.repository", sys.modules)
            import gi

            self.assertTrue(hasattr(gi, "require_version"))

    def test_gtk_classes_mocked(self):
        with mock_gtk() as gtk_mock:
            self.assertTrue(hasattr(gtk_mock, "Window"))
            self.assertTrue(hasattr(gtk_mock, "Box"))
            self.assertTrue(hasattr(gtk_mock, "TreeView"))

    def test_pango_mocked(self):
        with mock_gtk() as gtk_mock:
            self.assertTrue(hasattr(gtk_mock.Pango, "Style"))
            self.assertTrue(hasattr(gtk_mock.Pango, "Weight"))

    def test_webkit2_mocked(self):
        with mock_gtk():
            import gi

            self.assertTrue(hasattr(gi.repository, "WebKit2"))
            self.assertTrue(hasattr(gi.repository.WebKit2, "WebView"))

    def test_gui_helpers_imports(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            self.assertTrue(hasattr(gui_helpers, "setup_row_scroll"))

    def test_bold_label_applies_markup_and_alignment(self):
        with mock_gtk():
            import importlib

            gui_helpers = import_gui_fresh("gui_helpers")

            importlib.reload(gui_helpers)
            label = gui_helpers.bold_label("Snapshot")
            self.assertIs(label, gui_helpers.Gtk.Label.return_value)
            label.set_markup.assert_called_once_with("<b>Snapshot</b>")
            label.set_halign.assert_called_once_with(gui_helpers.Gtk.Align.START)

    def test_zfsutilities_gui_imports(self):
        """Verify zfsutilities_gui imports cleanly (catches missing page imports)."""
        with mock_gtk():
            import zfsutilities_gui

            self.assertTrue(hasattr(zfsutilities_gui, "ZFSUtilitiesWindow"))

    def test_docs_viewer_imports(self):
        with mock_gtk():
            import docs_viewer
            import path_utils

            self.assertTrue(hasattr(docs_viewer, "DocsViewerWindow"))
            self.assertTrue(hasattr(path_utils, "get_docs_path"))

    def test_docs_viewer_window_instantiates(self):
        with mock_gtk():
            import docs_viewer

            script_dir = os.path.join(REPO_ROOT, "python")
            with temp_user_config_dir():
                win = docs_viewer.DocsViewerWindow(script_dir)
            self.assertIsNotNone(win)

    def test_docs_path_resolution(self):
        with mock_gtk():
            import path_utils

            script_dir = os.path.join(REPO_ROOT, "python")
            path = path_utils.get_docs_path(script_dir)
            expected = os.path.join(REPO_ROOT, "docs", "site", "index.html")
            self.assertEqual(path, expected)
            self.assertTrue(os.path.isfile(path))


class TestDocsServer(unittest.TestCase):
    """Verify the embedded docs HTTP server starts, serves files, and stops."""

    def test_server_returns_http_uri(self):
        with mock_gtk():
            import docs_viewer
        docs_dir = os.path.dirname(GTK_GUI_HTML_PATH)
        server = docs_viewer._DocsServer(docs_dir)
        try:
            uri = server.start()
            self.assertTrue(uri.startswith("http://127.0.0.1:"))
            port = int(uri.rsplit(":", 1)[1])
            self.assertGreater(port, 0)
            self.assertLess(port, 65536)
        finally:
            server.stop()

    def test_server_serves_docs_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            index_path = os.path.join(tmpdir, "index.html")
            with open(index_path, "w") as fh:
                fh.write("<html><body>docs</body></html>")

            with mock_gtk():
                import docs_viewer
            server = docs_viewer._DocsServer(tmpdir)
            try:
                base_uri = server.start()
                url = base_uri + "/index.html"
                from urllib.request import urlopen

                with urlopen(url, timeout=5) as response:
                    body = response.read().decode("utf-8")
                self.assertIn("docs", body)
            finally:
                server.stop()

    def test_server_stops_and_releases_port(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "index.html"), "w") as fh:
                fh.write("x")

            with mock_gtk():
                import docs_viewer
            server = docs_viewer._DocsServer(tmpdir)
            base_uri = server.start()
            server.stop()

            import socket

            port = int(base_uri.rsplit(":", 1)[1])
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                result = sock.connect_ex(("127.0.0.1", port))
                self.assertNotEqual(result, 0, "Server socket should be closed after stop()")

    def test_request_handler_suppresses_logs(self):
        with mock_gtk():
            import docs_viewer
        handler = docs_viewer._DocsRequestHandler
        self.assertTrue(hasattr(handler, "log_message"))

    def test_viewer_uses_http_uris(self):
        with mock_gtk():
            import docs_viewer

            script_dir = os.path.join(REPO_ROOT, "python")
            with temp_user_config_dir():
                win = docs_viewer.DocsViewerWindow(script_dir)
            try:
                self.assertTrue(hasattr(win, "_docs_server"))
                self.assertIsNotNone(win._docs_server)
                self.assertTrue(win._home_uri.startswith("http://127.0.0.1:"))
                self.assertTrue(win._gui_uri.startswith("http://127.0.0.1:"))
                self.assertIn("/index.html", win._home_uri)
                self.assertIn("/user-guide/gtk-gui/index.html", win._gui_uri)
            finally:
                win._docs_server.stop()


class TestUIStateManagerTreeviewColumns(unittest.TestCase):
    def test_default_includes_treeview_columns(self):
        import backup_config

        defaults = backup_config.UI_STATE_DEFAULTS
        self.assertIn("treeview_columns", defaults)
        self.assertEqual(defaults["treeview_columns"], {})

    @patch("backup_config.save_ui_state")
    def test_do_save_collects_column_widths(self, mock_save):
        with mock_gtk() as gtk_mock:
            gtk_mock.TreeViewColumnSizing = MagicMock()
            gtk_mock.TreeViewColumnSizing.FIXED = 2
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col1.get_fixed_width.return_value = 123
            col1.get_title.return_value = "Name"
            col2 = MagicMock()
            col2.get_resizable.return_value = False
            col2.get_fixed_width.return_value = 456
            col2.get_title.return_value = "Fixed"
            tv = MagicMock()
            tv.get_realized.return_value = True
            tv.get_columns.return_value = [col1, col2]

            # Run the idle restoration immediately so the TreeView is registered.
            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertIn("treeview_columns", args)
            self.assertEqual(args["treeview_columns"]["test_view"], {"Name": 123})

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_restores_saved_widths(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2
            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": [150, 200]}}}
            mgr = gui_helpers.UIStateManager(win, config)

            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col2 = MagicMock()
            col2.get_resizable.return_value = True
            col2.get_min_width.return_value = 20
            tv = MagicMock()
            tv.get_columns.return_value = [col1, col2]

            # Patch GLib.idle_add to execute immediately
            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            col1.set_sizing.assert_called_once_with(gui_helpers.Gtk.TreeViewColumnSizing.FIXED)
            col1.set_fixed_width.assert_called_once_with(150)
            col2.set_sizing.assert_called_once_with(gui_helpers.Gtk.TreeViewColumnSizing.FIXED)
            col2.set_fixed_width.assert_called_once_with(200)

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_does_not_scale_saved_widths_to_window(self, mock_save):
        """Saved column widths are not scaled down to fit a stale window width."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2
            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {
                "ui_state": {
                    "main_window": {"width": 400},
                    "treeview_columns": {"test_view": [200, 300]},
                }
            }
            mgr = gui_helpers.UIStateManager(win, config)

            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col2 = MagicMock()
            col2.get_resizable.return_value = True
            col2.get_min_width.return_value = 20
            tv = MagicMock()
            tv.get_columns.return_value = [col1, col2]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            col1.set_fixed_width.assert_called_once_with(200)
            col2.set_fixed_width.assert_called_once_with(300)

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_defers_width_signal_until_after_restore(self, mock_save):
        """notify::width handlers connect only after saved widths are applied.

        This prevents GTK's initial layout notifications from overwriting saved
        column widths with default/minimum values on startup or version switch.
        """
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2
            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": [150, 200]}}}
            mgr = gui_helpers.UIStateManager(win, config)

            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col2 = MagicMock()
            col2.get_resizable.return_value = True
            col2.get_min_width.return_value = 20
            tv = MagicMock()
            tv.get_columns.return_value = [col1, col2]

            calls = []
            col1.set_fixed_width.side_effect = lambda w: calls.append(("set_fixed_width", 1, w))
            col2.set_fixed_width.side_effect = lambda w: calls.append(("set_fixed_width", 2, w))

            def _make_capture(column_idx):
                def _capture_connect(signal, handler):
                    calls.append(("connect", column_idx, signal))
                    return 1

                return _capture_connect

            col1.connect.side_effect = _make_capture(1)
            col2.connect.side_effect = _make_capture(2)

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            # Widths must be restored before any notify::width handler is attached.
            set_width_indices = [i for i, c in enumerate(calls) if c[0] == "set_fixed_width"]
            notify_indices = [
                i for i, c in enumerate(calls) if c[0] == "connect" and c[2] == "notify::width"
            ]
            self.assertTrue(set_width_indices)
            self.assertTrue(notify_indices)
            self.assertGreater(min(notify_indices), max(set_width_indices))

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_allows_scrolled_window_to_shrink(self, mock_save):
        """The parent ScrolledWindow is configured so the window can shrink."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": [150, 200]}}}
            mgr = gui_helpers.UIStateManager(win, config)

            scrolled = MagicMock()
            scrolled.set_min_content_width = MagicMock()
            scrolled.set_policy = MagicMock()

            tv = MagicMock()
            tv.get_columns.return_value = []
            tv.get_realized.return_value = True
            tv.get_parent.return_value = scrolled
            scrolled.get_parent.return_value = None

            mgr.bind_treeview(tv, "test_view")

            tv.set_size_request.assert_called_once_with(gui_helpers.TREEVIEW_MIN_WIDTH, -1)
            scrolled.set_min_content_width.assert_called_once_with(gui_helpers.TREEVIEW_MIN_WIDTH)
            scrolled.set_policy.assert_called_once_with(
                gui_helpers.Gtk.PolicyType.AUTOMATIC,
                gui_helpers.Gtk.PolicyType.AUTOMATIC,
            )

    @patch("backup_config.save_ui_state")
    def test_do_save_skips_unrealized_treeview(self, mock_save):
        """Hidden stack pages that are not yet realized must not corrupt saved widths."""
        with mock_gtk() as gtk_mock:
            gtk_mock.TreeViewColumnSizing = MagicMock()
            gtk_mock.TreeViewColumnSizing.FIXED = 2
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": [150, 200]}}}
            mgr = gui_helpers.UIStateManager(win, config)

            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col1.get_width.return_value = 150
            col1.get_fixed_width.return_value = 150
            col1.get_title.return_value = "Name"
            col2 = MagicMock()
            col2.get_resizable.return_value = True
            col2.get_min_width.return_value = 20
            col2.get_width.return_value = 200
            col2.get_fixed_width.return_value = 200
            col2.get_title.return_value = "Created"
            tv = MagicMock()
            tv.get_realized.return_value = False
            tv.get_columns.return_value = [col1, col2]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertNotIn("treeview_columns", args)

    @patch("backup_config.save_ui_state")
    def test_do_save_skips_placeholder_column_widths(self, mock_save):
        """Columns that report 0/1 px before allocation must not be persisted."""
        with mock_gtk() as gtk_mock:
            gtk_mock.TreeViewColumnSizing = MagicMock()
            gtk_mock.TreeViewColumnSizing.FIXED = 2
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": [150, 200]}}}
            mgr = gui_helpers.UIStateManager(win, config)

            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col1.get_fixed_width.return_value = 0
            col1.get_title.return_value = "Name"
            col2 = MagicMock()
            col2.get_resizable.return_value = True
            col2.get_min_width.return_value = 20
            col2.get_fixed_width.return_value = 1
            col2.get_title.return_value = "Created"
            tv = MagicMock()
            tv.get_realized.return_value = True
            tv.get_columns.return_value = [col1, col2]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertNotIn("treeview_columns", args)

    @patch("backup_config.save_ui_state")
    def test_do_save_keeps_intentionally_minimized_columns(self, mock_save):
        """Columns explicitly set to the minimum width are still persisted."""
        with mock_gtk() as gtk_mock:
            gtk_mock.TreeViewColumnSizing = MagicMock()
            gtk_mock.TreeViewColumnSizing.FIXED = 2
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col1.get_fixed_width.return_value = 20
            col1.get_title.return_value = "Name"
            col2 = MagicMock()
            col2.get_resizable.return_value = True
            col2.get_min_width.return_value = 20
            col2.get_fixed_width.return_value = 20
            col2.get_title.return_value = "Created"
            tv = MagicMock()
            tv.get_realized.return_value = True
            tv.get_columns.return_value = [col1, col2]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertIn("treeview_columns", args)
            self.assertEqual(args["treeview_columns"]["test_view"], {"Name": 20, "Created": 20})

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_not_saved_before_idle_runs(self, mock_save):
        """TreeView registration is deferred until the idle restoration runs.

        A configure event that fires before the TreeView is allocated must not
        persist placeholder widths for pages hidden in a Gtk.Stack.
        """
        with mock_gtk() as gtk_mock:
            gtk_mock.TreeViewColumnSizing = MagicMock()
            gtk_mock.TreeViewColumnSizing.FIXED = 2
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": [150, 200]}}}
            mgr = gui_helpers.UIStateManager(win, config)

            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col1.get_width.return_value = 150
            col1.get_fixed_width.return_value = 150
            col1.get_title.return_value = "Name"
            col2 = MagicMock()
            col2.get_resizable.return_value = True
            col2.get_min_width.return_value = 20
            col2.get_width.return_value = 200
            col2.get_fixed_width.return_value = 200
            col2.get_title.return_value = "Created"
            tv = MagicMock()
            tv.get_realized.return_value = True
            tv.get_columns.return_value = [col1, col2]

            idle_callbacks = []
            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: idle_callbacks.append(fn) or 1
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            # Before the idle callback runs, the TreeView is not registered,
            # so an early _do_save must not include any column widths.
            mgr._do_save()
            args = mock_save.call_args[0][1]
            self.assertNotIn("treeview_columns", args)

            # Once the idle restoration runs, the TreeView is registered and
            # its widths can be persisted.
            self.assertEqual(len(idle_callbacks), 1)
            idle_callbacks[0]()
            mgr._do_save()
            args = mock_save.call_args[0][1]
            self.assertIn("treeview_columns", args)
            self.assertEqual(args["treeview_columns"]["test_view"], {"Name": 150, "Created": 200})

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_defers_shrink_setup_until_realized(self, mock_save):
        """If the TreeView is not yet realized, configure scrolling on realize."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            scrolled = MagicMock()
            scrolled.set_min_content_width = MagicMock()
            scrolled.set_policy = MagicMock()

            tv = MagicMock()
            tv.get_columns.return_value = []
            tv.get_realized.return_value = False
            tv.get_parent.return_value = scrolled
            scrolled.get_parent.return_value = None

            handlers = {}

            def _capture_connect(signal, handler):
                handlers[signal] = handler
                return 1

            tv.connect.side_effect = _capture_connect

            mgr.bind_treeview(tv, "test_view")

            scrolled.set_min_content_width.assert_not_called()
            self.assertIn("realize", handlers)

            # Simulate GTK realizing the widget
            handlers["realize"](tv)

            tv.set_size_request.assert_called_once_with(gui_helpers.TREEVIEW_MIN_WIDTH, -1)
            scrolled.set_min_content_width.assert_called_once_with(gui_helpers.TREEVIEW_MIN_WIDTH)
            scrolled.set_policy.assert_called_once_with(
                gui_helpers.Gtk.PolicyType.AUTOMATIC,
                gui_helpers.Gtk.PolicyType.AUTOMATIC,
            )

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_no_scrolled_window_is_safe(self, mock_save):
        """If the TreeView has no ScrolledWindow ancestor, bind_treeview still works."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            tv = MagicMock()
            tv.get_columns.return_value = []
            tv.get_realized.return_value = True
            tv.get_parent.return_value = None

            # Should not raise
            mgr.bind_treeview(tv, "test_view")

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_finds_scrolled_window_through_intermediate_parent(self, mock_save):
        """The helper walks up through intermediate containers to find the ScrolledWindow."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            scrolled = MagicMock()
            scrolled.set_min_content_width = MagicMock()
            scrolled.set_policy = MagicMock()

            # Use a plain object for the intermediate container so it does not
            # accidentally satisfy the duck-typing check before we reach the
            # ScrolledWindow.
            class _IntermediateContainer:
                def __init__(self, parent):
                    self._parent = parent

                def get_parent(self):
                    return self._parent

            intermediate = _IntermediateContainer(scrolled)
            scrolled.get_parent.return_value = None

            tv = MagicMock()
            tv.get_columns.return_value = []
            tv.get_realized.return_value = True
            tv.get_parent.return_value = intermediate

            mgr.bind_treeview(tv, "test_view")

            scrolled.set_min_content_width.assert_called_once_with(100)
            scrolled.set_policy.assert_called_once_with(
                gui_helpers.Gtk.PolicyType.AUTOMATIC,
                gui_helpers.Gtk.PolicyType.AUTOMATIC,
            )

    @patch("backup_config.save_ui_state")
    def test_do_save_persists_fixed_width_not_allocated_width(self, mock_save):
        """GTK may allocate narrower than fixed_width; persist fixed_width."""
        with mock_gtk() as gtk_mock:
            gtk_mock.TreeViewColumnSizing = MagicMock()
            gtk_mock.TreeViewColumnSizing.FIXED = 2
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            col = MagicMock()
            col.get_resizable.return_value = True
            col.get_min_width.return_value = 20
            # User dragged the column to 200, but GTK allocated only 80.
            col.get_fixed_width.return_value = 200
            col.get_width.return_value = 80
            col.get_title.return_value = "Created"
            tv = MagicMock()
            tv.get_realized.return_value = True
            tv.get_columns.return_value = [col]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertIn("treeview_columns", args)
            self.assertEqual(args["treeview_columns"]["test_view"], {"Created": 200})

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_restores_saved_widths_by_title(self, mock_save):
        """Title-keyed dict format restores each column by header title."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2
            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {
                "ui_state": {"treeview_columns": {"test_view": {"Name": 150, "Created": 110}}}
            }
            mgr = gui_helpers.UIStateManager(win, config)

            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col1.get_title.return_value = "Name"
            col2 = MagicMock()
            col2.get_resizable.return_value = True
            col2.get_min_width.return_value = 20
            col2.get_title.return_value = "Created"
            tv = MagicMock()
            tv.get_columns.return_value = [col1, col2]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            col1.set_fixed_width.assert_called_once_with(150)
            col2.set_fixed_width.assert_called_once_with(110)

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_skips_renamed_or_missing_columns(self, mock_save):
        """Unmatched titles keep their default width instead of getting zero."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2
            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": {"OldName": 150}}}}
            mgr = gui_helpers.UIStateManager(win, config)

            col = MagicMock()
            col.get_resizable.return_value = True
            col.get_min_width.return_value = 20
            col.get_title.return_value = "NewName"
            tv = MagicMock()
            tv.get_columns.return_value = [col]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            col.set_fixed_width.assert_not_called()


class TestTreeviewColumnHelpers(unittest.TestCase):
    """Tests for the shared column/shrink helpers."""

    def test_configure_treeview_column_sets_fixed_width(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            col = MagicMock()
            gui_helpers.configure_treeview_column(col, width=80, min_width=40)
            col.set_min_width.assert_called_once_with(40)
            col.set_sizing.assert_called_once_with(gui_helpers.Gtk.TreeViewColumnSizing.FIXED)
            col.set_fixed_width.assert_called_once_with(80)
            col.set_resizable.assert_called_once_with(True)

    def test_configure_treeview_column_defaults_width_to_min(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            col = MagicMock()
            gui_helpers.configure_treeview_column(col, min_width=55)
            col.set_fixed_width.assert_called_once_with(55)

    def test_configure_treeview_column_can_be_non_resizable(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            col = MagicMock()
            gui_helpers.configure_treeview_column(col, width=80, resizable=False)
            col.set_resizable.assert_not_called()

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_clamps_saved_width_to_min_width(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2
            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": [10]}}}
            mgr = gui_helpers.UIStateManager(win, config)

            col = MagicMock()
            col.get_resizable.return_value = True
            col.get_min_width.return_value = 60
            tv = MagicMock()
            tv.get_columns.return_value = [col]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            col.set_fixed_width.assert_called_once_with(60)

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_aligns_widths_with_resizable_columns(self, mock_save):
        """Saved widths must apply to resizable columns, skipping fixed ones."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2
            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": [150, 200]}}}
            mgr = gui_helpers.UIStateManager(win, config)

            col0 = MagicMock()
            col0.get_resizable.return_value = False
            col0.get_min_width.return_value = 60
            col1 = MagicMock()
            col1.get_resizable.return_value = True
            col1.get_min_width.return_value = 20
            col2 = MagicMock()
            col2.get_resizable.return_value = True
            col2.get_min_width.return_value = 20
            tv = MagicMock()
            tv.get_columns.return_value = [col0, col1, col2]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            col0.set_fixed_width.assert_not_called()
            col1.set_fixed_width.assert_called_once_with(150)
            col2.set_fixed_width.assert_called_once_with(200)

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_fixed_width_signal_schedules_save(self, mock_save):
        """Resizing a fixed-width column must schedule a persisted save."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2
            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            handlers = {}
            col = MagicMock()
            col.get_resizable.return_value = True
            col.get_min_width.return_value = 20

            def _capture(signal, handler):
                handlers[signal] = handler
                return 1

            col.connect.side_effect = _capture
            tv = MagicMock()
            tv.get_columns.return_value = [col]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                with patch.object(mgr, "_schedule_save") as mock_schedule:
                    mgr.bind_treeview(tv, "test_view")
                    self.assertIn("notify::fixed-width", handlers)
                    handlers["notify::fixed-width"]()
                    mock_schedule.assert_called_once()
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

    @patch("backup_config.save_ui_state")
    def test_bind_treeview_no_resizable_columns_does_nothing(self, mock_save):
        """A treeview with only fixed columns should not crash or resize."""
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            gui_helpers.Gtk.TreeViewColumnSizing = MagicMock()
            gui_helpers.Gtk.TreeViewColumnSizing.FIXED = 2
            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"treeview_columns": {"test_view": [150]}}}
            mgr = gui_helpers.UIStateManager(win, config)

            col = MagicMock()
            col.get_resizable.return_value = False
            col.get_min_width.return_value = 60
            tv = MagicMock()
            tv.get_columns.return_value = [col]

            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_treeview(tv, "test_view")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            col.set_sizing.assert_not_called()
            col.set_fixed_width.assert_not_called()

    def test_reset_resizable_columns_to_min_width_uses_column_minimum(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            col = MagicMock()
            col.get_resizable.return_value = True
            col.get_min_width.return_value = 55
            tv = MagicMock()
            tv.get_columns.return_value = [col]

            count = gui_helpers.reset_resizable_columns_to_min_width(tv)
            self.assertEqual(count, 1)
            col.set_min_width.assert_called_once_with(55)
            col.set_fixed_width.assert_called_once_with(55)

    def test_editable_list_view_default_columns_use_widths(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            elv = gui_helpers.EditableListView()
            self.assertEqual(
                elv.columns,
                [
                    (1, "Source", 120),
                    (2, "Destination", 120),
                ],
            )

    def test_editable_list_view_accepts_custom_column_widths(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            columns = [(1, "Source Pool/Subpool", 160), (2, "Destination Pool", 120)]
            elv = gui_helpers.EditableListView(columns=columns)
            self.assertEqual(elv.columns, columns)

    def test_editable_list_view_default_column_names(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            elv = gui_helpers.EditableListView()
            self.assertEqual(elv.column_names, ["source", "dest"])

    def test_editable_list_view_accepts_custom_column_names(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            columns = [(1, "Source", 120), (2, "Destination", 120), (3, "Excludes", 120)]
            elv = gui_helpers.EditableListView(
                columns=columns, column_names=["source", "dest", "excludes"]
            )
            self.assertEqual(elv.column_names, ["source", "dest", "excludes"])

    def test_editable_list_view_rejects_mismatched_column_names(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            with self.assertRaises(ValueError):
                gui_helpers.EditableListView(
                    columns=[(1, "Source", 120)],
                    column_names=["source", "dest"],
                )

    def test_editable_list_view_ellipsizes_and_attaches_cell_tooltips(self):
        """Text cells ellipsize and show their full text on hover."""
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            elv, _created = self._elv_with_recorded_columns(
                gui_helpers,
                gtk_mock,
                columns=[(1, "Source", 120), (2, "Destination", 120)],
            )

        # Every text renderer ellipsizes (mock_gtk shares one instance).
        renderer = gtk_mock.CellRendererText.return_value
        ellipsize = gui_helpers.Pango.EllipsizeMode.END
        ellipsize_calls = [
            c for c in renderer.set_property.call_args_list if c.args == ("ellipsize", ellipsize)
        ]
        self.assertEqual(len(ellipsize_calls), 2)

        # The view arms the shared clipped-cell tooltip handler; the Active
        # toggle's bool store value falls through the handler's str check.
        elv.view.set_has_tooltip.assert_called_once_with(True)
        handler_calls = [
            c for c in elv.view.connect.call_args_list if c.args[:1] == ("query-tooltip",)
        ]
        self.assertEqual(len(handler_calls), 1)
        self.assertIs(handler_calls[0].args[1], gui_helpers._on_cell_query_tooltip)
        self.assertIs(handler_calls[0].args[2], elv.store)

    def _elv_with_recorded_columns(self, gui_helpers, gtk_mock, **kwargs):
        """Build an EditableListView whose TreeViewColumns and Labels are
        fresh, individually recorded mocks (default mock_gtk shares one
        instance across every construction, merging the call histories)."""
        created = []

        def record_column(*args, **kwargs_c):
            col = MagicMock()
            created.append((args[0], col))
            return col

        gtk_mock.TreeViewColumn = record_column
        gtk_mock.Label = lambda *a, **k: MagicMock()
        with patch.object(gui_helpers, "Gtk", gtk_mock):
            elv = gui_helpers.EditableListView(**kwargs)
        return elv, created

    def test_editable_list_view_applies_header_tooltips(self):
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            _elv, created = self._elv_with_recorded_columns(
                gui_helpers,
                gtk_mock,
                columns=[(1, "Source", 120), (2, "Destination", 120)],
                header_tooltips=["Source datasets to pull from", "Destination to send to"],
            )

        titles = [title for title, _col in created]
        self.assertEqual(titles, ["Active", "Source", "Destination"])
        expected = [
            "Include this row when the operation runs",
            "Source datasets to pull from",
            "Destination to send to",
        ]
        for (_title, col), tooltip in zip(created, expected):
            header = col.set_widget.call_args[0][0]
            header.set_tooltip_text.assert_called_once_with(tooltip)

    def test_editable_list_view_without_header_tooltips_keeps_only_active(self):
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            _elv, created = self._elv_with_recorded_columns(
                gui_helpers,
                gtk_mock,
                columns=[(1, "Source", 120), (2, "Destination", 120)],
            )

        active_title, active_col = created[0]
        self.assertEqual(active_title, "Active")
        header = active_col.set_widget.call_args[0][0]
        header.set_tooltip_text.assert_called_once_with("Include this row when the operation runs")
        for _title, col in created[1:]:
            col.set_widget.assert_not_called()

    def test_editable_list_view_rejects_mismatched_header_tooltips(self):
        with mock_gtk() as gtk_mock:
            gui_helpers = import_gui_fresh("gui_helpers")

            with self.assertRaises(ValueError):
                self._elv_with_recorded_columns(
                    gui_helpers,
                    gtk_mock,
                    columns=[(1, "Source", 120)],
                    header_tooltips=["a", "b"],
                )

    def test_editable_list_view_add_remove_buttons_carry_tooltips(self):
        with mock_gtk() as gtk_mock:
            buttons = []

            def record_button(*args, **kwargs):
                btn = MagicMock()
                buttons.append((args, kwargs, btn))
                return btn

            gtk_mock.Button = record_button
            gui_helpers = import_gui_fresh("gui_helpers")

            with patch.object(gui_helpers, "Gtk", gtk_mock):
                gui_helpers.EditableListView()

        self.assertEqual(len(buttons), 2)
        for (args, _kwargs, btn), tooltip in zip(buttons, ("Add", "Remove")):
            self.assertIn(tooltip, str(args) + str(_kwargs))
        buttons[0][2].set_tooltip_text.assert_called_once_with("Append a new empty row")
        buttons[1][2].set_tooltip_text.assert_called_once_with("Delete the selected row")

    def test_editable_list_view_get_data_uses_column_names(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            class _FakeStore:
                def __init__(self):
                    self._rows = []

                def append(self, row):
                    self._rows.append(list(row))

                def clear(self):
                    self._rows.clear()

                def __iter__(self):
                    return iter(self._rows)

            elv = gui_helpers.EditableListView(
                columns=[(1, "Source", 120), (2, "Destination", 120), (3, "Excludes", 120)],
                column_names=["source", "dest", "excludes"],
            )
            elv.store = _FakeStore()
            elv.set_data([(True, "a", "b", "c")])
            self.assertEqual(
                elv.get_data(),
                [{"active": True, "source": "a", "dest": "b", "excludes": "c"}],
            )


class TestUIStateManagerPanedPositions(unittest.TestCase):
    @patch("backup_config.save_ui_state")
    def test_bind_paned_restores_saved_position(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {"paned_positions": {"test_paned": 250}}}
            mgr = gui_helpers.UIStateManager(win, config)

            paned = MagicMock()
            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_paned(paned, "test_paned")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            paned.set_position.assert_called_once_with(250)
            self.assertIn("test_paned", mgr._paneds)
            self.assertIs(mgr._paneds["test_paned"], paned)

    @patch("backup_config.save_ui_state")
    def test_bind_paned_does_not_set_position_when_unsaved(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            paned = MagicMock()
            orig_idle_add = gui_helpers.GLib.idle_add
            gui_helpers.GLib.idle_add = lambda fn, *a, **k: fn(*a, **k) or False
            try:
                mgr.bind_paned(paned, "test_paned")
            finally:
                gui_helpers.GLib.idle_add = orig_idle_add

            paned.set_position.assert_not_called()

    @patch("backup_config.save_ui_state")
    def test_do_save_collects_paned_positions(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            paned = MagicMock()
            paned.get_position.return_value = 300
            mgr._paneds["test_paned"] = paned

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertIn("paned_positions", args)
            self.assertEqual(args["paned_positions"]["test_paned"], 300)

    @patch("backup_config.save_ui_state")
    def test_do_save_ignores_zero_paned_positions(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            paned = MagicMock()
            paned.get_position.return_value = 0
            mgr._paneds["test_paned"] = paned

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertNotIn("paned_positions", args)


class TestUIStateManagerPopouts(unittest.TestCase):
    @patch("backup_config.save_ui_state")
    def test_bind_popout_registers_window_and_wires_configure(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            popout = MagicMock()
            popout.connect.side_effect = lambda signal, handler: 1
            mgr.bind_popout(popout, "logs_log_window")

            self.assertIn("logs_log_window", mgr._popouts)
            popout.connect.assert_called_once_with("configure-event", mgr.on_configure)

    @patch("backup_config.save_ui_state")
    def test_do_save_persists_visible_popout_geometry(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            popout = MagicMock()
            popout.get_visible.return_value = True
            popout.get_size.return_value = (800, 600)
            popout.get_position.return_value = (100, 200)
            mgr._popouts["logs_log_window"] = popout

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertIn("logs_log_window", args)
            self.assertTrue(args["logs_log_window"]["popped_out"])
            self.assertEqual(args["logs_log_window"]["width"], 800)
            self.assertEqual(args["logs_log_window"]["height"], 600)
            self.assertEqual(args["logs_log_window"]["x"], 100)
            self.assertEqual(args["logs_log_window"]["y"], 200)

    @patch("backup_config.save_ui_state")
    def test_do_save_marks_hidden_popout_as_not_popped_out(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            popout = MagicMock()
            popout.get_visible.return_value = False
            mgr._popouts["logs_log_window"] = popout

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertIn("logs_log_window", args)
            self.assertFalse(args["logs_log_window"]["popped_out"])
            # Geometry keys must be omitted entirely: save_ui_state merges
            # dicts, so explicit None values would wipe previously saved
            # geometry and the pop-out would lose its remembered size and
            # position across restarts.
            for key in ("width", "height", "x", "y"):
                self.assertNotIn(key, args["logs_log_window"])

    @patch("backup_config.save_ui_state")
    def test_do_save_hidden_popout_preserves_saved_geometry_via_merge(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            saved_geometry = {"width": 800, "height": 600, "x": 100, "y": 200}
            config = {"ui_state": {"logs_log_window": dict(saved_geometry)}}
            mgr = gui_helpers.UIStateManager(win, config)

            popout = MagicMock()
            popout.get_visible.return_value = False
            mgr._popouts["logs_log_window"] = popout

            mgr._do_save()

            # The update dict carries only popped_out, so save_ui_state's
            # merge keeps the geometry already stored in the config.
            args = mock_save.call_args[0][1]
            self.assertEqual(args["logs_log_window"], {"popped_out": False})
            for key, val in saved_geometry.items():
                self.assertEqual(config["ui_state"]["logs_log_window"][key], val)

    @patch("backup_config.save_ui_state")
    def test_do_save_keeps_distinct_state_per_popout(self, mock_save):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            win = MagicMock()
            win.get_window.return_value = None
            win.get_size.return_value = (100, 100)
            win.get_position.return_value = (0, 0)
            win.vpaned.get_position.return_value = 0
            win.popout_window = None
            config = {"ui_state": {}}
            mgr = gui_helpers.UIStateManager(win, config)

            popout_a = MagicMock()
            popout_a.get_visible.return_value = True
            popout_a.get_size.return_value = (800, 600)
            popout_a.get_position.return_value = (10, 20)
            popout_b = MagicMock()
            popout_b.get_visible.return_value = True
            popout_b.get_size.return_value = (900, 700)
            popout_b.get_position.return_value = (30, 40)
            mgr._popouts["log_window"] = popout_a
            mgr._popouts["logs_log_window"] = popout_b

            mgr._do_save()

            args = mock_save.call_args[0][1]
            self.assertEqual(args["log_window"]["width"], 800)
            self.assertEqual(args["logs_log_window"]["width"], 900)


class _FakeTreeStore:
    """Minimal TreeStore for testing tree helper functions."""

    def __init__(self, rows):
        self._rows = []
        self._by_id = {}
        self._parent_of = {}
        self._add_rows(rows, None)

    def _add_rows(self, rows, parent):
        for row in rows:
            self._rows.append(row)
            self._by_id[row["id"]] = row
            self._parent_of[id(row)] = parent
            self._add_rows(row.get("children", []), row)

    def get_iter_first(self):
        return self._rows[0] if self._rows else None

    def iter_next(self, node):
        parent = self._parent_of[id(node)]
        siblings = []
        for row in self._rows:
            if self._parent_of[id(row)] == parent:
                siblings.append(row)
        idx = siblings.index(node)
        return siblings[idx + 1] if idx + 1 < len(siblings) else None

    def iter_children(self, node):
        for row in self._rows:
            if self._parent_of[id(row)] == node:
                return row
        return None

    def iter_parent(self, node):
        return self._parent_of[id(node)]

    def get_value(self, node, col):
        return node["values"][col]

    def set_value(self, node, col, value):
        node["values"][col] = value

    def get_path(self, node):
        return node["id"]

    def get_iter(self, path):
        return self._by_id.get(path)

    def append(self, parent, values):
        node = {"id": len(self._rows), "values": list(values), "children": []}
        self._rows.append(node)
        self._by_id[node["id"]] = node
        self._parent_of[id(node)] = parent
        return node


class _FakeTreeView:
    def __init__(self, expanded=None, model=None):
        self._expanded = expanded or set()
        self._model = model

    def row_expanded(self, path):
        return path in self._expanded

    def expand_row(self, path, open_all):
        self._expanded.add(path)

    def get_model(self):
        return self._model


class TestGuiHelpersMisc(unittest.TestCase):
    """Miscellaneous gui_helpers not covered elsewhere."""

    def test_set_monospace_font(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            renderer = MagicMock()
            gui_helpers.set_monospace_font(renderer)
            renderer.set_property.assert_called_once_with("font", "monospace")

    def test_create_dialog_sets_title_and_buttons(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            app = MagicMock()
            buttons = [("Cancel", 1), ("OK", 2)]
            dlg = gui_helpers.create_dialog("Test Title", app, buttons, default_response=2)
            self.assertIs(dlg, gui_helpers.Gtk.Dialog.return_value)
            dlg.set_default_response.assert_called_once_with(2)
            gui_helpers.Gtk.Dialog.assert_called_once_with(
                title="Test Title",
                transient_for=app,
                modal=True,
                destroy_with_parent=True,
            )

    def test_create_scrolled_dialog_returns_dialog_and_box(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            app = MagicMock()
            buttons = [("Cancel", 1)]
            dlg, box = gui_helpers.create_scrolled_dialog("Title", app, buttons)
            self.assertIs(dlg, gui_helpers.Gtk.Dialog.return_value)
            self.assertIs(box, gui_helpers.Gtk.Box.return_value)
            dlg.set_resizable.assert_called_once_with(True)
            content = dlg.get_content_area.return_value
            content.pack_start.assert_called_once()
            scrolled = gui_helpers.Gtk.ScrolledWindow.return_value
            scrolled.add.assert_called_once_with(box)
            # NATURAL vscroll policy keeps dialog content at its natural
            # height, so a short window scrolls instead of crushing the
            # capped tables toward their floors.
            viewport = scrolled.get_child.return_value
            viewport.set_vscroll_policy.assert_called_once_with(
                gui_helpers.Gtk.ScrollablePolicy.NATURAL
            )

    def test_create_scrolled_dialog_caps_size_to_monitor(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            app = MagicMock()
            app.get_window.return_value = MagicMock()
            screen = MagicMock()
            workarea = MagicMock()
            workarea.width = 1000
            workarea.height = 800
            screen.get_monitor_workarea.return_value = workarea
            app.get_screen.return_value = screen

            dlg, _box = gui_helpers.create_scrolled_dialog(
                "Title", app, [("Cancel", 1)], size=(2000, 2000)
            )
            # 90 % of 1000/800 capped to minimums
            dlg.set_default_size.assert_called_once_with(900, 720)

    def test_create_scrolled_dialog_uses_size_when_it_fits(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            app = MagicMock()
            app.get_window.return_value = MagicMock()
            screen = MagicMock()
            workarea = MagicMock()
            workarea.width = 2000
            workarea.height = 1500
            screen.get_monitor_workarea.return_value = workarea
            app.get_screen.return_value = screen

            dlg, _box = gui_helpers.create_scrolled_dialog(
                "Title", app, [("Cancel", 1)], size=(600, 500)
            )
            dlg.set_default_size.assert_called_once_with(600, 500)

    def _make_busy_repo(self, properties, snapshot_clones=(), holds=()):
        """Fake ZfsRepository whose get_property returns *properties* by name."""
        import types

        repo = MagicMock()
        repo.get_property.side_effect = lambda _target, prop: properties.get(prop, "-")
        repo.get_recursive_snapshot_clones.return_value = list(snapshot_clones)
        repo.list_holds.return_value = [types.SimpleNamespace(tag=tag) for tag in holds]
        return repo

    def _no_subprocess(self):
        """Patch subprocess.run so collector-only paths never shell out."""
        return patch(
            "subprocess.run",
            side_effect=FileNotFoundError("stubbed out in test"),
        )

    def test_busy_reasons_snapshot_clone_and_hold(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            repo = self._make_busy_repo(
                {"clones": "tank/clone"},
                holds=("keep",),
            )
            with self._no_subprocess():
                reasons = gui_helpers.collect_dataset_busy_reasons("tank/data@snap", repo=repo)
            categories = {r.category for r in reasons}
            self.assertEqual(categories, {"clone", "hold"})
            by_category = {r.category: r for r in reasons}
            self.assertIn("tank/clone", by_category["clone"].detail)
            self.assertIn("keep", by_category["hold"].detail)
            self.assertIn("zfs release", by_category["hold"].action)

    def test_busy_reasons_mounted_with_busy_processes(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            repo = self._make_busy_repo(
                {"mounted": "yes", "mountpoint": "/mnt/tank", "receive_resume_token": "-"}
            )
            with (
                self._no_subprocess(),
                patch.object(gui_helpers, "get_busy_processes", return_value=[(1234, "bash")]),
            ):
                reasons = gui_helpers.collect_dataset_busy_reasons("tank/data", repo=repo)
            categories = {r.category for r in reasons}
            self.assertEqual(categories, {"mounted", "busy_processes"})
            by_category = {r.category: r for r in reasons}
            self.assertTrue(by_category["mounted"].resolvable)
            self.assertIn("/mnt/tank", by_category["mounted"].detail)
            self.assertEqual(by_category["busy_processes"].data["pids"], [1234])
            self.assertIn("bash", by_category["busy_processes"].detail)
            self.assertIn("Stop the processes", by_category["busy_processes"].action)

    def test_busy_reasons_empty_when_nothing_found(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            repo = self._make_busy_repo({"mounted": "no", "receive_resume_token": "-"})
            with self._no_subprocess():
                reasons = gui_helpers.collect_dataset_busy_reasons("tank/data", repo=repo)
            self.assertEqual(reasons, [])

    def test_diagnose_dataset_busy_logs_reason_details_and_actions(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            repo = self._make_busy_repo({"clones": "tank/clone"}, holds=("keep",))
            with self._no_subprocess(), capture_logs() as logs:
                gui_helpers.diagnose_dataset_busy("tank/data@snap", stderr_text="boom", repo=repo)
            text = "\n".join(logs)
            self.assertIn("WARN: ZFS reported: boom", text)
            self.assertIn("Snapshot has clone dependents: tank/clone", text)
            self.assertIn("Snapshot has holds: keep", text)

    def test_diagnose_dataset_busy_reports_no_cause_found(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            repo = self._make_busy_repo({"mounted": "no", "receive_resume_token": "-"})
            with self._no_subprocess(), capture_logs() as logs:
                gui_helpers.diagnose_dataset_busy("tank/data", repo=repo)
            self.assertIn("No specific cause identified", "\n".join(logs))

    def test_add_scrolled_text_view(self):
        with mock_gtk():
            import importlib

            gui_helpers = import_gui_fresh("gui_helpers")

            importlib.reload(gui_helpers)
            parent = MagicMock()
            sw = gui_helpers.add_scrolled_text_view(parent, text="hello")
            self.assertIs(sw, gui_helpers.Gtk.ScrolledWindow.return_value)
            buf = gui_helpers.Gtk.TextBuffer.return_value
            tv = gui_helpers.Gtk.TextView.return_value
            tv.set_editable.assert_called_once_with(False)
            buf.set_text.assert_called_once()
            self.assertEqual(buf.set_text.call_args[0][0], "hello")
            parent.add.assert_called_once_with(sw)

    def test_get_tree_selection_items(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            store = _FakeTreeStore(
                [
                    {
                        "id": 0,
                        "values": ["tank", "", "pool", "", "", "", "", False, True, None],
                        "children": [
                            {
                                "id": 1,
                                "values": [
                                    "data",
                                    "",
                                    "dataset",
                                    "",
                                    "",
                                    "",
                                    "",
                                    False,
                                    True,
                                    None,
                                ],
                                "children": [],
                            },
                        ],
                    },
                ]
            )
            selection = MagicMock()
            selection.get_selected_rows.return_value = (store, [0, 1])
            view = MagicMock()
            view.get_selection.return_value = selection

            items = gui_helpers.get_tree_selection_items(view)

            self.assertEqual(len(items), 2)
            self.assertEqual(items[0]["type"], "pool")
            self.assertEqual(items[0]["name"], "tank")
            self.assertTrue(items[0]["mounted"])
            self.assertEqual(items[1]["type"], "dataset")
            self.assertEqual(items[1]["name"], "tank/data")
            self.assertTrue(items[1]["mounted"])

    def test_get_expanded_rows(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            store = _FakeTreeStore(
                [
                    {
                        "id": 0,
                        "values": ["tank"],
                        "children": [
                            {"id": 1, "values": ["data"], "children": []},
                        ],
                    },
                ]
            )
            view = _FakeTreeView(expanded={0})
            expanded = gui_helpers.get_expanded_rows(store, view)
            self.assertEqual(expanded, {"tank"})

    def test_restore_expanded_rows(self):
        with mock_gtk():
            gui_helpers = import_gui_fresh("gui_helpers")

            store = _FakeTreeStore(
                [
                    {
                        "id": 0,
                        "values": ["tank", "", "", "", "", "", "", False],
                        "children": [
                            {
                                "id": 1,
                                "values": ["data", "", "", "", "", "", "", False],
                                "children": [],
                            },
                        ],
                    },
                ]
            )
            view = _FakeTreeView(model=store)
            gui_helpers.restore_expanded_rows(store, view, {"tank", "tank/data"})
            self.assertIn(0, view._expanded)
            self.assertIn(1, view._expanded)


class TestRefuseNonManagedPoolEndpoints(unittest.TestCase):
    """The shared managed-pool gate: WARN wording, dialog, fail-safe direction."""

    def _ctx(self, registered=(), online=()):
        ctx = SimpleNamespace(
            config={"pools": [{"name": name, "offsite_candidate": False} for name in registered]},
            zfs_repository=MagicMock(),
        )
        ctx.zfs_repository.list_pools.return_value = [
            SimpleNamespace(name=name, health="ONLINE") for name in online
        ]
        return ctx

    def test_no_endpoints_passes_without_listing_pools(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            ctx = self._ctx(registered=("tank",), online=("tank",))
            with patch.object(gui_helpers, "show_warning_dialog") as warn:
                refused = gui_helpers.refuse_non_managed_pool_endpoints(
                    MagicMock(), ctx, [], "save"
                )
        self.assertFalse(refused)
        warn.assert_not_called()
        ctx.zfs_repository.list_pools.assert_not_called()

    def test_managed_endpoints_pass(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            ctx = self._ctx(registered=("tank",), online=("tank",))
            with patch.object(gui_helpers, "show_warning_dialog") as warn:
                refused = gui_helpers.refuse_non_managed_pool_endpoints(
                    MagicMock(), ctx, ["tank/a", "tank"], "backup run"
                )
        self.assertFalse(refused)
        warn.assert_not_called()

    def test_placeholders_and_remotes_pass(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            ctx = self._ctx()  # empty registry: nothing is managed
            with patch.object(gui_helpers, "show_warning_dialog") as warn:
                refused = gui_helpers.refuse_non_managed_pool_endpoints(
                    MagicMock(),
                    ctx,
                    ["<offsite>", "<offsite>/dst", "remote.example:/tank", "default"],
                    "offsite run",
                )
        self.assertFalse(refused)
        warn.assert_not_called()

    def test_unregistered_pool_refused(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            ctx = self._ctx(registered=("tank",), online=("tank", "bootpool"))
            with (
                patch.object(gui_helpers, "log_msg") as mock_log,
                patch.object(gui_helpers, "show_warning_dialog") as warn,
            ):
                refused = gui_helpers.refuse_non_managed_pool_endpoints(
                    MagicMock(), ctx, ["bootpool/a"], "save"
                )
        self.assertTrue(refused)
        warning = " ".join(c[0][0] for c in mock_log.call_args_list)
        self.assertIn("bootpool", warning)
        self.assertIn("not registered", warning)
        dialog_text = warn.call_args[0][1]
        self.assertIn("bootpool", dialog_text)
        self.assertIn("Register the pool(s) on the Pools tab first", dialog_text)

    def test_offline_pool_refused(self):
        with mock_gtk(fresh=True):
            import gui_helpers

            # tank is registered but missing from the live pool list.
            ctx = self._ctx(registered=("tank",))
            with (
                patch.object(gui_helpers, "log_msg") as mock_log,
                patch.object(gui_helpers, "show_warning_dialog"),
            ):
                refused = gui_helpers.refuse_non_managed_pool_endpoints(
                    MagicMock(), ctx, ["tank/a"], "backup run"
                )
        self.assertTrue(refused)
        warning = " ".join(c[0][0] for c in mock_log.call_args_list)
        self.assertIn("tank", warning)
        self.assertIn("offline", warning)

    def test_listing_failure_refuses_registered_pool(self):
        # A listing failure degrades to no online pools, so a registered
        # pool reads offline and the action is refused — never run unverified.
        with mock_gtk(fresh=True):
            import gui_helpers

            ctx = self._ctx(registered=("tank",), online=("tank",))
            ctx.zfs_repository.list_pools.side_effect = subprocess.CalledProcessError(
                1, "zpool list"
            )
            with (
                patch.object(gui_helpers, "log_msg") as mock_log,
                patch.object(gui_helpers, "show_warning_dialog"),
            ):
                refused = gui_helpers.refuse_non_managed_pool_endpoints(
                    MagicMock(), ctx, ["tank/a"], "restore"
                )
        self.assertTrue(refused)
        warning = " ".join(c[0][0] for c in mock_log.call_args_list)
        self.assertIn("tank", warning)
        self.assertIn("offline", warning)


class TestTextViewSearchIcons(unittest.TestCase):
    """Verify TextViewSearch uses icon buttons instead of text buttons."""

    def test_search_and_reset_are_icon_buttons(self):
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers

            text_view = MagicMock()
            text_view.get_buffer.return_value = MagicMock()
            gui_helpers.TextViewSearch(text_view)

            label_calls = [
                c
                for c in gtk_mock.Button.call_args_list
                if c.kwargs.get("label") in ("Search", "Reset")
            ]
            self.assertEqual(label_calls, [])

    def test_search_and_reset_buttons_get_images(self):
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers

            text_view = MagicMock()
            text_view.get_buffer.return_value = MagicMock()
            gui_helpers.TextViewSearch(text_view)

            gtk_mock.Button.return_value.set_image.assert_called()


class TestAddVarRowEntryWidth(unittest.TestCase):
    """Verify add_var_row sets a narrow minimum width on Entry widgets."""

    def test_add_var_row_sets_width_chars_on_entry(self):
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers

            grid = MagicMock()
            widgets = {}
            gui_helpers.add_var_row(grid, 0, "test_key", {"test_key": "value"}, widgets)
            gtk_mock.Entry.return_value.set_width_chars.assert_called_once_with(1)


class TestAddVarRowYNCombo(unittest.TestCase):
    """Verify Y/N combo handling in add_var_row."""

    def _run(self, variables):
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers

            grid = MagicMock()
            widgets = {}
            gui_helpers.add_var_row(grid, 0, "test_key", variables, widgets, yn_vars={"test_key"})
            return gtk_mock.ComboBoxText.return_value

    def test_y_variable_sets_active_y(self):
        widget = self._run({"test_key": "Y"})
        widget.set_active.assert_called_once_with(0)

    def test_n_variable_sets_active_n(self):
        widget = self._run({"test_key": "N"})
        widget.set_active.assert_called_once_with(1)

    def test_missing_variable_defaults_to_n(self):
        widget = self._run({})
        widget.set_active.assert_called_once_with(1)


class TestLogLevelButtonLabel(unittest.TestCase):
    """Verify log-level button uses short label format."""

    def test_source_uses_short_label(self):
        """Parse zfsutilities_gui.py to confirm set_label(level) not 'Log: {level}'."""
        with open(GUI_PY_PATH) as f:
            source = f.read()
        # The handler should call set_label(level) — not the old f-string format
        self.assertIn("self.log_level_button.set_label(level)", source)
        self.assertNotIn('self.log_level_button.set_label(f"Log: {level}")', source)


class TestPageLabelWrapping(unittest.TestCase):
    """Verify long description labels have line wrapping enabled."""

    def test_checkagainst_desc_is_wrapped(self):
        with mock_gtk(fresh=True) as gtk_mock:
            from unittest.mock import patch

            import checkagainst_page as cp

            labels = []

            def make_label(*args, **kwargs):
                m = MagicMock()
                labels.append(m)
                return m

            gtk_mock.Label.side_effect = make_label

            app = MagicMock()
            app.config = {"checkagainst": []}
            with (
                patch.object(cp, "check_checkagainst_dirty", MagicMock()),
                patch.object(cp, "style_get_entries_button", MagicMock()),
            ):
                cp.create_checkagainst_page(app)

            # desc is the second Label created (after hdr)
            desc_label = labels[1]
            desc_label.set_line_wrap.assert_called_once_with(True)


class TestPoolsControlsLayout(unittest.TestCase):
    """Verify scrub controls are stacked vertically, not in one wide row."""

    def test_controls_box_is_vertical(self):
        with mock_gtk(fresh=True) as gtk_mock:
            from unittest.mock import patch

            import pools_page as pp

            boxes = []

            def make_box(*args, **kwargs):
                m = MagicMock()
                boxes.append((m, kwargs))
                return m

            gtk_mock.Box.side_effect = make_box

            app = MagicMock()
            app.config = {}
            app._ui_state = MagicMock()
            with patch.object(pp, "refresh_pools_page", MagicMock()):
                with patch.object(pp, "ScrubQueue", MagicMock()):
                    pp.create_pools_page(app)

            # controls_box is the only VERTICAL box with spacing=5
            vertical_spacing5 = [
                b
                for b, kwargs in boxes
                if kwargs.get("orientation") == 2 and kwargs.get("spacing") == 5
            ]
            self.assertEqual(len(vertical_spacing5), 1)

    def test_controls_rows_are_horizontal(self):
        with mock_gtk(fresh=True) as gtk_mock:
            from unittest.mock import patch

            import pools_page as pp

            boxes = []

            def make_box(*args, **kwargs):
                m = MagicMock()
                boxes.append((m, kwargs))
                return m

            gtk_mock.Box.side_effect = make_box

            app = MagicMock()
            app.config = {}
            app._ui_state = MagicMock()
            with patch.object(pp, "refresh_pools_page", MagicMock()):
                with patch.object(pp, "ScrubQueue", MagicMock()):
                    pp.create_pools_page(app)

            # sim_box, ref_box, and check_box are all HORIZONTAL
            horizontal_boxes = [b for b, kwargs in boxes if kwargs.get("orientation") == 1]
            self.assertGreaterEqual(len(horizontal_boxes), 3)


class TestLogStatusClick(unittest.TestCase):
    def test_searches_latest_message_of_current_level(self):
        with mock_gtk():
            from test_support import import_gui_fresh

            gh = import_gui_fresh("gui_helpers")

        app = MagicMock()
        app._log_status_level = "WARN"
        app.info_search.matches = [1, 2]
        gh._on_log_status_clicked(app)
        app.info_search.entry.set_text.assert_called_once_with("WARN:")
        app.info_search.search.assert_called_once()
        app.info_search.navigate.assert_called_once_with(-1)

    def test_fatal_level_searches_latest_fatal_message(self):
        with mock_gtk():
            from test_support import import_gui_fresh

            gh = import_gui_fresh("gui_helpers")

        app = MagicMock()
        app._log_status_level = "FATAL"
        app.info_search.matches = [1]
        gh._on_log_status_clicked(app)
        app.info_search.entry.set_text.assert_called_once_with("FATAL:")
        app.info_search.search.assert_called_once()
        app.info_search.navigate.assert_called_once_with(-1)

    def test_does_nothing_when_no_level(self):
        with mock_gtk():
            from test_support import import_gui_fresh

            gh = import_gui_fresh("gui_helpers")

        app = MagicMock()
        app._log_status_level = None
        gh._on_log_status_clicked(app)
        app.info_search.entry.set_text.assert_not_called()
        app.info_search.search.assert_not_called()
        app.info_search.navigate.assert_not_called()

    def test_does_not_navigate_when_no_matches(self):
        with mock_gtk():
            from test_support import import_gui_fresh

            gh = import_gui_fresh("gui_helpers")

        app = MagicMock()
        app._log_status_level = "WARN"
        app.info_search.matches = []
        gh._on_log_status_clicked(app)
        app.info_search.entry.set_text.assert_called_once_with("WARN:")
        app.info_search.search.assert_called_once()
        app.info_search.navigate.assert_not_called()


class TestMinimizeWidth(unittest.TestCase):
    """Tests for View -> Minimize Width column reset and window shrink."""

    def test_reset_resizable_columns_to_min_width(self):
        """Only resizable columns are reset to their own minimum width."""
        with mock_gtk(fresh=True):
            import gui_helpers as gh

            class FakeTreeView:
                def __init__(self, columns):
                    self._columns = columns

                def get_columns(self):
                    return self._columns

            gh.Gtk.TreeView = FakeTreeView
            gh.Gtk.TreeViewColumnSizing = MagicMock()
            gh.Gtk.TreeViewColumnSizing.FIXED = 2

            resizable = MagicMock()
            resizable.get_resizable.return_value = True
            resizable.get_min_width.return_value = 42

            non_resizable = MagicMock()
            non_resizable.get_resizable.return_value = False

            tv = FakeTreeView([resizable, non_resizable])
            box = MagicMock()
            box.get_children.return_value = [tv]
            window = MagicMock()
            window.get_children.return_value = [box]

            count = gh.reset_resizable_columns_to_min_width(window)

            self.assertEqual(count, 1)
            resizable.set_min_width.assert_called_once_with(42)
            resizable.set_sizing.assert_called_once_with(2)
            resizable.set_fixed_width.assert_called_once_with(42)
            non_resizable.set_min_width.assert_not_called()
            non_resizable.set_sizing.assert_not_called()
            non_resizable.set_fixed_width.assert_not_called()

    def test_reset_uses_get_child_fallback(self):
        """Walk widgets that expose get_child() instead of get_children()."""
        with mock_gtk(fresh=True):
            import gui_helpers as gh

            class FakeTreeView:
                def __init__(self, columns):
                    self._columns = columns

                def get_columns(self):
                    return self._columns

            gh.Gtk.TreeView = FakeTreeView
            gh.Gtk.TreeViewColumnSizing = MagicMock()
            gh.Gtk.TreeViewColumnSizing.FIXED = 2

            col = MagicMock()
            col.get_resizable.return_value = True
            col.get_min_width.return_value = 20

            tv = FakeTreeView([col])

            # Plain object with only get_child() to exercise the fallback path
            frame = type("Frame", (), {"get_child": lambda _self: tv})()

            window = MagicMock()
            window.get_children.return_value = [frame]

            count = gh.reset_resizable_columns_to_min_width(window)

            self.assertEqual(count, 1)
            col.set_min_width.assert_called_once_with(20)
            col.set_fixed_width.assert_called_once_with(20)

    def test_confirm_and_minimize_width_cancel_does_nothing(self):
        """Cancel response leaves columns, config, and window unchanged."""
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers as gh

            with temp_config_dir():
                dialog = MagicMock()
                dialog.run.return_value = 0  # CANCEL
                gtk_mock.MessageDialog.return_value = dialog

                window = MagicMock()
                window.get_size.return_value = (1000, 700)
                window.config = {"ui_state": {"treeview_columns": {"x": [100]}}}
                window.get_window.return_value = None

                gh.confirm_and_minimize_width(window)

                gtk_mock.MessageDialog.assert_called_once()
                window.resize.assert_not_called()
                self.assertEqual(window.config["ui_state"]["treeview_columns"], {"x": [100]})

    def test_confirm_and_minimize_width_ok_resets_and_shrinks(self):
        """OK response resets columns, clears saved widths, and resizes."""
        with mock_gtk(fresh=True) as gtk_mock:
            import backup_config
            import gui_helpers as gh

            with temp_config_dir():
                dialog = MagicMock()
                dialog.run.return_value = 1  # OK
                gtk_mock.MessageDialog.return_value = dialog

                original_reset = gh.reset_resizable_columns_to_min_width
                mock_reset = MagicMock(return_value=7)
                gh.reset_resizable_columns_to_min_width = mock_reset

                window = MagicMock()
                window.get_size.return_value = (1000, 700)
                window.config = {"ui_state": {"treeview_columns": {"x": [100]}}}
                window.get_window.return_value = None
                window._ui_state = MagicMock()

                try:
                    with capture_logs() as logs:
                        gh.confirm_and_minimize_width(window)
                finally:
                    gh.reset_resizable_columns_to_min_width = original_reset

                gtk_mock.MessageDialog.assert_called_once()
                mock_reset.assert_called_once_with(window)
                window._ui_state.flush.assert_called_once()
                window.queue_resize.assert_called_once()
                window.resize.assert_called_once_with(1, 700)
                saved = backup_config.load_config()
                self.assertEqual(saved["ui_state"]["treeview_columns"], {})
                self.assertTrue(any("Reset 7 column" in m for m in logs))


@contextlib.contextmanager
def _mock_gtk_with_app_window(fresh=False):
    """Extend mock_gtk so Gtk.ApplicationWindow is a concrete class."""
    with mock_gtk(fresh=fresh) as gtk_mock:

        class FakeApplicationWindow:
            def __init__(self, *args, **kwargs):
                pass

            def __getattr__(self, name):
                return MagicMock()

        gtk_mock.ApplicationWindow = FakeApplicationWindow
        yield gtk_mock


class TestStatusLabel(unittest.TestCase):
    """Status label below the log view displays runner progress text."""

    def _call_update_progress(self, obj, fraction, text):
        """Call ZFSUtilitiesWindow._update_progress on *obj*."""
        with _mock_gtk_with_app_window(fresh=True):
            import zfsutilities_gui

            zfsutilities_gui.ZFSUtilitiesWindow._update_progress(obj, fraction, text)

    def test_update_progress_sets_text_and_shows_label(self):
        class Obj:
            status_label = MagicMock()

        obj = Obj()
        self._call_update_progress(obj, 0.5, "[1/2] running step")
        obj.status_label.set_text.assert_called_once_with("[1/2] running step")
        obj.status_label.show.assert_called_once()

    def test_update_progress_without_text_still_shows_label(self):
        class Obj:
            status_label = MagicMock()

        obj = Obj()
        self._call_update_progress(obj, 0.0, "")
        obj.status_label.set_text.assert_not_called()
        obj.status_label.show.assert_called_once()

    def test_update_progress_none_clears_and_hides_label(self):
        class Obj:
            status_label = MagicMock()

        obj = Obj()
        self._call_update_progress(obj, None, None)
        obj.status_label.set_text.assert_called_once_with("")
        obj.status_label.hide.assert_called_once()

    def test_update_progress_no_status_label_is_safe(self):
        class Obj:
            pass

        self._call_update_progress(Obj(), 0.5, "text")


class TestInfoPanelFont(unittest.TestCase):
    """Main-window log panel uses a monospace font, including when popped out."""

    def test_info_text_uses_monospace_font(self):
        # create_info_panel installs app.log_message as the shared
        # logging_config sink; clear it so it cannot leak into whichever
        # suite runs next in this xdist worker.
        import logging_config

        self.addCleanup(logging_config.set_log_sink, None)
        with mock_gtk(fresh=True):
            import gui_helpers as gh

            app = MagicMock()
            app.config = {}
            app._ui_state = None

            gh.create_info_panel(app)

            app.info_text.set_monospace.assert_called_once_with(True)


class TestClearButton(unittest.TestCase):
    """Clear button in the log panel also clears the bottom status bar."""

    def test_clear_button_clears_status_bar(self):
        # Same sink hygiene as TestInfoPanelFont above.
        import logging_config

        self.addCleanup(logging_config.set_log_sink, None)
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers as gh

            handlers = {}

            def fake_button(*args, **kwargs):
                btn = MagicMock()
                btn._label = kwargs.get("label")

                def fake_connect(signal, handler):
                    if signal == "clicked":
                        handlers[btn._label] = handler
                    return MagicMock()

                btn.connect.side_effect = fake_connect
                return btn

            gtk_mock.Button = fake_button
            gh.Gtk.Button = fake_button

            app = MagicMock()
            app.config = {}
            app._ui_state = None

            gh.create_info_panel(app)

            self.assertIn("Clear", handlers)
            handlers["Clear"](MagicMock())
            app._update_progress.assert_called_once_with(None, "")


if __name__ == "__main__":
    unittest.main()


class TestEnableTextviewCopy(unittest.TestCase):
    """Verify enable_textview_copy adds a right-click Copy/Select All menu."""

    def _make_textview(self):
        start_iter = MagicMock()
        end_iter = MagicMock()
        buf = MagicMock()
        buf.get_start_iter.return_value = start_iter
        buf.get_end_iter.return_value = end_iter

        tv = MagicMock()
        tv.get_buffer.return_value = buf
        handlers = {}
        tv.connect.side_effect = lambda sig, cb: handlers.setdefault(sig, cb)
        return tv, buf, start_iter, end_iter, handlers

    def test_right_click_shows_copy_and_select_all_items(self):
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers as gh

            tv, buf, _, _, handlers = self._make_textview()
            buf.get_selection_bounds.return_value = ()

            gh.enable_textview_copy(tv)

            self.assertIn("button-press-event", handlers)
            event = MagicMock()
            event.button = 3
            self.assertTrue(handlers["button-press-event"](tv, event))
            gtk_mock.Menu.assert_called_once()
            menu = gtk_mock.Menu.return_value
            self.assertEqual(menu.append.call_count, 2)
            item_labels = [call.kwargs.get("label") for call in gtk_mock.MenuItem.call_args_list]
            self.assertIn("Copy", item_labels)
            self.assertIn("Select All", item_labels)

    def test_copy_uses_selected_text_when_available(self):
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers as gh

            selected_text = "selected text"
            tv, buf, start_iter, end_iter, handlers = self._make_textview()
            buf.get_selection_bounds.return_value = (start_iter, end_iter)
            buf.get_text.side_effect = lambda s, e, _: (
                selected_text if s is start_iter and e is end_iter else "other"
            )

            gh.enable_textview_copy(tv)
            event = MagicMock()
            event.button = 3
            handlers["button-press-event"](tv, event)

            item = gtk_mock.MenuItem.return_value
            copy_cb = item.connect.call_args_list[0][0][1]
            copy_cb(None)
            gtk_mock.Clipboard.get_default.assert_called_once()
            clipboard = gtk_mock.Clipboard.get_default.return_value
            clipboard.set_text.assert_called_once_with(selected_text, -1)

    def test_copy_falls_back_to_all_text_when_nothing_selected(self):
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers as gh

            all_text = "entire buffer text"
            tv, buf, _, _, handlers = self._make_textview()
            buf.get_selection_bounds.return_value = ()
            buf.get_text.return_value = all_text

            gh.enable_textview_copy(tv)
            event = MagicMock()
            event.button = 3
            handlers["button-press-event"](tv, event)

            item = gtk_mock.MenuItem.return_value
            copy_cb = item.connect.call_args_list[0][0][1]
            copy_cb(None)
            clipboard = gtk_mock.Clipboard.get_default.return_value
            clipboard.set_text.assert_called_once_with(all_text, -1)

    def test_select_all_selects_entire_buffer(self):
        with mock_gtk(fresh=True) as gtk_mock:
            import gui_helpers as gh

            tv, buf, start_iter, end_iter, handlers = self._make_textview()
            buf.get_selection_bounds.return_value = ()

            gh.enable_textview_copy(tv)
            event = MagicMock()
            event.button = 3
            handlers["button-press-event"](tv, event)

            item = gtk_mock.MenuItem.return_value
            select_all_cb = item.connect.call_args_list[1][0][1]
            select_all_cb(None)
            buf.select_range.assert_called_once_with(start_iter, end_iter)


class TestPageTitleLabels(unittest.TestCase):
    """Page title labels should not be selectable to avoid highlight-on-switch."""

    def _is_big_bold_markup(self, node):
        """Return True if an AST Call looks like title.set_markup('<big><b>...')."""
        if not isinstance(node, ast.Call):
            return False
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "set_markup":
            return False
        if not node.args:
            return False
        arg = node.args[0]
        return isinstance(arg, ast.Constant) and "<big><b>" in str(arg.value)

    def _is_set_selectable_true(self, node):
        """Return True for title.set_selectable(True)."""
        if not isinstance(node, ast.Call):
            return False
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "set_selectable":
            return False
        if not node.args:
            return False
        arg = node.args[0]
        return isinstance(arg, ast.Constant) and arg.value is True

    def test_no_title_label_is_selectable(self):
        """Every big-bold page title must be non-selectable."""
        pages_dir = os.path.join(REPO_ROOT, "python")
        offenders = []

        for fname in os.listdir(pages_dir):
            if not fname.endswith(".py"):
                continue
            path = os.path.join(pages_dir, fname)
            with open(path) as f:
                tree = ast.parse(f.read())

            for func in ast.walk(tree):
                if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                label_vars = set()
                big_bold_vars = set()
                selectable_vars = set()

                for node in ast.walk(func):
                    if isinstance(node, ast.Assign):
                        for target in node.targets:
                            if (
                                isinstance(target, ast.Name)
                                and isinstance(node.value, ast.Call)
                                and isinstance(node.value.func, ast.Name)
                                and node.value.func.id == "Gtk"
                                and node.value.args == []
                            ):
                                # Only approximate: Gtk.Label() with no args
                                # is used for titles in this codebase.
                                label_vars.add(target.id)

                    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                        call = node.value
                        if isinstance(call.func, ast.Attribute):
                            var = call.func.value
                            if isinstance(var, ast.Name) and var.id in label_vars:
                                if self._is_big_bold_markup(call):
                                    big_bold_vars.add(var.id)
                                elif self._is_set_selectable_true(call):
                                    selectable_vars.add(var.id)

                selectable_titles = big_bold_vars & selectable_vars
                if selectable_titles:
                    offenders.append(f"{fname}: {', '.join(sorted(selectable_titles))}")

        if offenders:
            self.fail(
                "Page title labels must not be set_selectable(True):\n  " + "\n  ".join(offenders)
            )


class TestExpandTreeRecursively(unittest.TestCase):
    """expand_tree_recursively expands a node and all lazy-loaded descendants."""

    def _make_store(self):
        """Return a store mock for a root -> child -> grandchild chain."""
        store = MagicMock()
        root = "root"
        child = "child"
        grandchild = "grandchild"
        placeholder = "(loading...)"

        store.get_iter_first.return_value = root
        store.get_path.side_effect = lambda n: f"path_{n}"
        store.get_value.side_effect = lambda n, col: n if col == 0 else ""

        _children = {
            root: [placeholder, child],
            child: [grandchild],
            grandchild: [],
        }

        def _iter_children(node):
            kids = _children.get(node, [])
            return kids[0] if kids else None

        def _iter_next(node):
            for kids in _children.values():
                try:
                    idx = kids.index(node)
                    if idx + 1 < len(kids):
                        return kids[idx + 1]
                except ValueError:
                    continue
            return None

        store.iter_children.side_effect = _iter_children
        store.iter_next.side_effect = _iter_next
        return store, root, child, grandchild

    def test_expands_chain_and_skips_placeholders(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            view = MagicMock()
            view.row_expanded.return_value = False
            store, _root, _child, _grandchild = self._make_store()

            gh.expand_tree_recursively(view, store)

            view.expand_row.assert_any_call("path_root", False)
            view.expand_row.assert_any_call("path_child", False)
            view.expand_row.assert_any_call("path_grandchild", False)
            self.assertEqual(view.expand_row.call_count, 3)

    def test_does_not_re_expand_already_expanded_rows(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            view = MagicMock()
            view.row_expanded.return_value = True
            store, _, _, _ = self._make_store()

            gh.expand_tree_recursively(view, store)

            view.expand_row.assert_not_called()

    def test_returns_early_when_store_empty(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            view = MagicMock()
            store = MagicMock()
            store.get_iter_first.return_value = None

            gh.expand_tree_recursively(view, store)

            view.expand_row.assert_not_called()

    def test_expands_explicit_iter(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            view = MagicMock()
            view.row_expanded.return_value = False
            store, _root, child, _grandchild = self._make_store()

            gh.expand_tree_recursively(view, store, child)

            view.expand_row.assert_any_call("path_child", False)
            view.expand_row.assert_any_call("path_grandchild", False)
            self.assertEqual(view.expand_row.call_count, 2)


class TestTreeSearchFreeze(unittest.TestCase):
    """TreeSearch.freeze/thaw suppresses expand/collapse re-runs."""

    def test_freeze_blocks_handle_expand_collapse(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            view = MagicMock()
            entry = MagicMock()
            label = MagicMock()
            prev_btn = MagicMock()
            next_btn = MagicMock()

            ts = gh.TreeSearch(view, entry, label, prev_btn, next_btn)
            ts._text = "foo"

            with patch.object(ts, "_run_search") as mock_run:
                ts.freeze()
                ts.handle_expand_collapse()
                mock_run.assert_not_called()

                ts.thaw()
                ts.handle_expand_collapse()
                mock_run.assert_called_once()

    def test_multiple_freeze_thaw_cycles_resume_normally(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            view = MagicMock()
            entry = MagicMock()
            label = MagicMock()
            prev_btn = MagicMock()
            next_btn = MagicMock()

            ts = gh.TreeSearch(view, entry, label, prev_btn, next_btn)
            ts._text = "foo"

            with patch.object(ts, "_run_search") as mock_run:
                ts.freeze()
                ts.thaw()
                ts.freeze()
                ts.thaw()
                ts.handle_expand_collapse()
                mock_run.assert_called_once()


class TestTreeSearchMatching(unittest.TestCase):
    """TreeSearch matching behaviour, including optional full-path matching."""

    class _FakeNode:
        def __init__(self, values, children=None, path=None):
            self.values = values
            self.children = children or []
            self.path = path
            self.next_sibling = None

    class _FakeStore:
        def __init__(self, roots):
            self._roots = roots
            for i, node in enumerate(roots):
                if i + 1 < len(roots):
                    node.next_sibling = roots[i + 1]
            self._link_children(roots)

        def _link_children(self, nodes):
            for node in nodes:
                for i, child in enumerate(node.children):
                    if i + 1 < len(node.children):
                        child.next_sibling = node.children[i + 1]
                self._link_children(node.children)

        def get_iter_first(self):
            return self._roots[0] if self._roots else None

        def iter_next(self, node):
            return node.next_sibling

        def iter_children(self, node):
            return node.children[0] if node.children else None

        def get_value(self, node, column):
            return node.values[column]

        def get_path(self, node):
            return node.path

    def _make_store(self):
        """Return a fake store representing threeamigos -> proxmox -> (loading...)."""
        placeholder = self._FakeNode(
            ["(loading...)", "", "", "", "", "", "", True],
            path="0:0:0",
        )
        child = self._FakeNode(
            ["proxmox", "", "filesystem", "", "", "", "", False],
            children=[placeholder],
            path="0:0",
        )
        root = self._FakeNode(
            ["threeamigos", "", "filesystem", "", "", "", "", False],
            children=[child],
            path="0",
        )
        return self._FakeStore([root])

    def _full_name_func(self, _store, node):
        """Return reconstructed ZFS path by node path."""
        return {
            "0": "threeamigos",
            "0:0": "threeamigos/proxmox",
        }.get(node.path)

    def test_local_match_without_full_name_func(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            store = self._make_store()
            ts = gh.TreeSearch(MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock())
            self.assertEqual(ts._find_matches(store, "proxmox"), ["0:0"])
            self.assertEqual(ts._find_matches(store, "threeamigos/proxmox"), [])

    def test_slash_match_with_full_name_func(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            store = self._make_store()
            ts = gh.TreeSearch(
                MagicMock(),
                MagicMock(),
                MagicMock(),
                MagicMock(),
                MagicMock(),
                full_name_func=self._full_name_func,
            )
            self.assertEqual(ts._find_matches(store, "threeamigos/proxmox"), ["0:0"])

    def test_local_match_still_works_with_full_name_func(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            store = self._make_store()
            ts = gh.TreeSearch(
                MagicMock(),
                MagicMock(),
                MagicMock(),
                MagicMock(),
                MagicMock(),
                full_name_func=self._full_name_func,
            )
            self.assertEqual(ts._find_matches(store, "proxmox"), ["0:0"])

    def test_placeholders_are_excluded_from_matches(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            store = self._make_store()
            ts = gh.TreeSearch(
                MagicMock(),
                MagicMock(),
                MagicMock(),
                MagicMock(),
                MagicMock(),
                full_name_func=self._full_name_func,
            )
            self.assertEqual(ts._find_matches(store, "loading"), [])


class TestExpandPathToRow(unittest.TestCase):
    """expand_path_to_row reveals a row by expanding its ancestors."""

    class _Node:
        def __init__(self, values, children=None, path=None):
            self.values = values
            self.children = children or []
            self.path = path
            self.next_sibling = None

    class _Store:
        def __init__(self, roots):
            self._roots = roots
            for i, node in enumerate(roots):
                if i + 1 < len(roots):
                    node.next_sibling = roots[i + 1]
            self._link_children(roots)

        def _link_children(self, nodes):
            for node in nodes:
                for i, child in enumerate(node.children):
                    if i + 1 < len(node.children):
                        child.next_sibling = node.children[i + 1]
                self._link_children(node.children)

        def get_iter_first(self):
            return self._roots[0] if self._roots else None

        def iter_next(self, node):
            return node.next_sibling

        def iter_children(self, node):
            return node.children[0] if node.children else None

        def get_value(self, node, col):
            return node.values[col]

        def get_path(self, node):
            return node.path

    def _make_store(self):
        """Root -> child (not loaded) -> grandchild (target)."""
        grandchild = self._Node(
            ["@snap", "", "snapshot", "", "", "", "", True],
            path="0:0:0",
        )
        child = self._Node(
            ["proxmox", "", "filesystem", "", "", "", "", False],
            children=[grandchild],
            path="0:0",
        )
        root = self._Node(
            ["threeamigos", "", "filesystem", "", "", "", "", True],
            children=[child],
            path="0",
        )
        return self._Store([root]), root, child, grandchild

    def test_expands_collapsed_ancestors(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            store, _root, child, grandchild = self._make_store()
            view = MagicMock()
            view.row_expanded.return_value = False

            with patch.object(gh, "on_row_expanded") as mock_load:
                result = gh.expand_path_to_row(view, store, "0:0:0")

            self.assertIs(result, grandchild)
            mock_load.assert_called_once()
            self.assertEqual(mock_load.call_args[0][1], child)
            self.assertEqual(view.expand_row.call_count, 2)

    def test_skips_already_expanded_ancestors(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            store, _root, _child, grandchild = self._make_store()
            view = MagicMock()
            view.row_expanded.return_value = True

            with patch.object(gh, "on_row_expanded") as mock_load:
                result = gh.expand_path_to_row(view, store, "0:0:0")

            self.assertIs(result, grandchild)
            mock_load.assert_not_called()
            view.expand_row.assert_not_called()

    def test_returns_none_for_invalid_path(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            child = self._Node(
                ["proxmox", "", "filesystem", "", "", "", "", True],
                path="0:0",
            )
            root = self._Node(
                ["threeamigos", "", "filesystem", "", "", "", "", True],
                children=[child],
                path="0",
            )
            store = self._Store([root])
            view = MagicMock()

            result = gh.expand_path_to_row(view, store, "0:0:1")
            self.assertIsNone(result)


class TestTreeSearchGotoMatch(unittest.TestCase):
    """_goto_match reveals, selects, and refreshes around the current match."""

    def test_goto_match_expands_and_selects_path(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            view = MagicMock()
            store = MagicMock()
            view.get_model.return_value = store
            entry = MagicMock()
            label = MagicMock()
            prev_btn = MagicMock()
            next_btn = MagicMock()

            ts = gh.TreeSearch(view, entry, label, prev_btn, next_btn)
            ts._text = "foo"
            ts._matches = ["0:0"]
            ts._current_idx = 0

            with (
                patch.object(gh, "expand_path_to_row") as mock_expand,
                patch.object(ts, "_update_matches_from_store") as mock_update,
            ):
                ts._goto_match(0)

            mock_expand.assert_called_once_with(view, store, "0:0")
            view.get_selection().unselect_all.assert_called_once()
            view.get_selection().select_path.assert_called_once_with("0:0")
            view.scroll_to_cell.assert_called_once()
            mock_update.assert_called_once()
            self.assertFalse(ts._frozen)

    def test_update_matches_from_store_preserves_current_path(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            view = MagicMock()
            store = MagicMock()
            view.get_model.return_value = store
            ts = gh.TreeSearch(view, MagicMock(), MagicMock(), MagicMock(), MagicMock())
            ts._text = "foo"
            ts._matches = ["0:0"]
            ts._current_idx = 0

            with patch.object(ts, "_find_matches", return_value=["0:0", "0:1"]):
                ts._update_matches_from_store()

            self.assertEqual(ts._matches, ["0:0", "0:1"])
            self.assertEqual(ts._current_idx, 0)

    def test_update_matches_from_store_clamps_index_when_current_gone(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            view = MagicMock()
            store = MagicMock()
            view.get_model.return_value = store
            ts = gh.TreeSearch(view, MagicMock(), MagicMock(), MagicMock(), MagicMock())
            ts._text = "foo"
            ts._matches = ["0:0", "0:1", "0:2"]
            ts._current_idx = 2

            with patch.object(ts, "_find_matches", return_value=["0:0"]):
                ts._update_matches_from_store()

            self.assertEqual(ts._matches, ["0:0"])
            self.assertEqual(ts._current_idx, 0)


class _FakeTreePath:
    """Minimal TreePath stand-in for handle_editing_key_press tests."""

    def __init__(self, value):
        if isinstance(value, list):
            self._indices = list(value)
        elif isinstance(value, str):
            self._indices = [int(value)]
        else:
            self._indices = [value]

    @staticmethod
    def new_from_string(s):
        return _FakeTreePath([int(s)])

    @staticmethod
    def new_from_indices(indices):
        return _FakeTreePath(list(indices))

    def __getitem__(self, idx):
        return self._indices[idx]


class TestHandleEditingKeyPress(unittest.TestCase):
    """Unit tests for gui_helpers.handle_editing_key_press."""

    def _make_event(self, keyval):
        event = MagicMock()
        event.keyval = keyval
        return event

    def _setup(self, gh, keyval, path_str, col_idx, editable_cols, has_next=True):
        widget = MagicMock()
        treeview = MagicMock()
        model = MagicMock()
        treeview.get_model.return_value = model

        if has_next:
            nxt = MagicMock()
            model.iter_next.return_value = nxt
            model.get_path.return_value = _FakeTreePath([int(path_str) + 1])
        else:
            model.iter_next.return_value = None

        event = self._make_event(keyval)
        # gh.Gtk / gh.GLib are session-shared module mocks; patch via
        # addCleanup so the overrides cannot leak into other suites that
        # import the same modules in this pytest-xdist worker.
        tree_path_patcher = patch.object(gh.Gtk, "TreePath", _FakeTreePath)
        tree_path_patcher.start()
        self.addCleanup(tree_path_patcher.stop)
        idle_add_patcher = patch.object(
            gh.GLib, "idle_add", lambda fn, *a, **k: fn(*a, **k) or False
        )
        idle_add_patcher.start()
        self.addCleanup(idle_add_patcher.stop)
        return widget, treeview, model, event

    def test_tab_moves_to_next_editable_column(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            gh.Gdk.KEY_Tab = 1
            gh.Gdk.KEY_ISO_Left_Tab = 2

            widget, treeview, _model, event = self._setup(gh, 1, "0", 0, [0, 1, 2])

            result = gh.handle_editing_key_press(widget, event, treeview, "0", 0, [0, 1, 2])

            self.assertTrue(result)
            widget.editing_done.assert_called_once()
            widget.remove_widget.assert_called_once()
            treeview.set_cursor.assert_called_once()
            args = treeview.set_cursor.call_args[0]
            self.assertEqual(args[0]._indices, [0])
            self.assertEqual(args[1], treeview.get_column.return_value)
            self.assertTrue(args[2])
            treeview.get_column.assert_called_once_with(1)

    def test_tab_at_last_editable_column_moves_to_next_row_first_column(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            gh.Gdk.KEY_Tab = 1
            gh.Gdk.KEY_ISO_Left_Tab = 2

            widget, treeview, model, event = self._setup(gh, 1, "0", 2, [0, 1, 2], has_next=True)

            result = gh.handle_editing_key_press(widget, event, treeview, "0", 2, [0, 1, 2])

            self.assertTrue(result)
            model.iter_next.assert_called_once()
            treeview.set_cursor.assert_called_once()
            args = treeview.set_cursor.call_args[0]
            self.assertEqual(args[0]._indices, [1])
            treeview.get_column.assert_called_once_with(0)

    def test_tab_at_last_column_last_row_does_not_advance(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            gh.Gdk.KEY_Tab = 1
            gh.Gdk.KEY_ISO_Left_Tab = 2

            widget, treeview, _model, event = self._setup(gh, 1, "0", 2, [0, 1, 2], has_next=False)

            result = gh.handle_editing_key_press(widget, event, treeview, "0", 2, [0, 1, 2])

            self.assertTrue(result)
            widget.editing_done.assert_called_once()
            widget.remove_widget.assert_called_once()
            treeview.set_cursor.assert_not_called()

    def test_shift_tab_moves_to_previous_editable_column(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            gh.Gdk.KEY_Tab = 1
            gh.Gdk.KEY_ISO_Left_Tab = 2

            widget, treeview, _model, event = self._setup(gh, 2, "0", 1, [0, 1, 2])

            result = gh.handle_editing_key_press(widget, event, treeview, "0", 1, [0, 1, 2])

            self.assertTrue(result)
            widget.editing_done.assert_called_once()
            widget.remove_widget.assert_called_once()
            treeview.set_cursor.assert_called_once()
            args = treeview.set_cursor.call_args[0]
            self.assertEqual(args[0]._indices, [0])
            treeview.get_column.assert_called_once_with(0)

    def test_shift_tab_at_first_editable_column_moves_to_previous_row_last(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            gh.Gdk.KEY_Tab = 1
            gh.Gdk.KEY_ISO_Left_Tab = 2

            widget, treeview, _model, event = self._setup(gh, 2, "1", 0, [0, 1, 2])

            result = gh.handle_editing_key_press(widget, event, treeview, "1", 0, [0, 1, 2])

            self.assertTrue(result)
            treeview.set_cursor.assert_called_once()
            args = treeview.set_cursor.call_args[0]
            self.assertEqual(args[0]._indices, [0])
            treeview.get_column.assert_called_once_with(2)

    def test_shift_tab_at_first_row_first_column_does_not_advance(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            gh.Gdk.KEY_Tab = 1
            gh.Gdk.KEY_ISO_Left_Tab = 2

            widget, treeview, _model, event = self._setup(gh, 2, "0", 0, [0, 1, 2])

            result = gh.handle_editing_key_press(widget, event, treeview, "0", 0, [0, 1, 2])

            self.assertTrue(result)
            widget.editing_done.assert_called_once()
            widget.remove_widget.assert_called_once()
            treeview.set_cursor.assert_not_called()

    def test_unhandled_key_returns_false(self):
        with mock_gtk():
            gh = import_gui_fresh("gui_helpers")

            gh.Gdk.KEY_Tab = 1
            gh.Gdk.KEY_ISO_Left_Tab = 2

            widget = MagicMock()
            treeview = MagicMock()
            event = self._make_event(99)

            result = gh.handle_editing_key_press(widget, event, treeview, "0", 0, [0, 1, 2])

            self.assertFalse(result)
            widget.editing_done.assert_not_called()
            widget.remove_widget.assert_not_called()
