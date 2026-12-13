"""Tests for MkDocs documentation integrity — nav, links, hooks, anchors,
AGENTS.md reference integrity (repo-relative paths and branch names), the
glossary's alphabetical order, and the repository-root litter guard."""

import importlib.util
import os
import re
import subprocess
import tempfile
import unittest
from unittest import mock

from test_support import (
    DOCS_DIR,
    MKDOCS_YML,
    PYTHON_SRC,
    REPO_ROOT,
    check_pyyaml,
    collect_nav_files,
    extract_command_script_names,
    extract_markdown_headers,
    extract_markdown_links,
    extract_python_module_names,
    list_all_md_files,
    resolve_relative_link,
)

# --- AGENTS.md reference validation -----------------------------------------
#
# Existence semantics: a candidate reference passes if it exists on disk under
# REPO_ROOT. A candidate that does not exist passes only when git ignores it
# (generated content such as docs/site/, which is absent on fresh clones);
# everything else is a failure reported as "source:line: token". Candidates
# starting with an AUTHOR_MACHINE_ALLOWLIST entry are reported as allowlisted,
# never failed. Placeholder tokens (containing <...>) are validated by their
# longest literal repo-relative parent directory.
#
# Candidates are extracted from inline code spans and from prose. A prose
# token qualifies as repo-relative when it starts with a known top-level
# directory prefix (bin/, lib/, python/, tests/, docs/, share/) or ends in a
# known file extension; a bare token qualifies when it names a known root
# file. This classification (not extension alone) is what keeps pool names
# (threeamigos/proxmox), host roles (storage/compute), and generic noun pairs
# (pool/dataset, zfs/zpool) from being treated as paths. MIN_ROOT_CANDIDATES
# is an extraction floor so a broken regex cannot degrade the suite to a
# vacuous pass. The floor tracks the deliberately slimmed root AGENTS.md
# (references README.md and docs/docs/ for project details); raise it if the
# file grows again.

AGENTS_MD_FILES = [
    os.path.join(REPO_ROOT, "AGENTS.md"),
    os.path.join(REPO_ROOT, "tests", "AGENTS.md"),
]

KNOWN_TOP_LEVEL_PREFIXES = ("bin/", "lib/", "python/", "tests/", "docs/", "share/")

KNOWN_ROOT_FILES = frozenset(
    {
        "AGENTS.md",
        "README.md",
        "VERSION",
        "LICENSE",
        "pyproject.toml",
        ".shellcheckrc",
        "SESSION_NOTES.md",
    }
)

KNOWN_FILE_EXTENSIONS = (".md", ".py", ".sh", ".yml", ".yaml", ".toml", ".json", ".txt")

MIN_ROOT_CANDIDATES = 6

AUTHOR_MACHINE_ALLOWLIST = ("/NFS1/",)

BRANCH_ALLOWLIST = frozenset()

BRANCH_RE = re.compile(r"Branch:\s*([A-Za-z0-9._/-]+)")

_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)

_PROSE_TOKEN_RE = re.compile(r"(?<![\w/@.~$-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.+*<>-]+)+)")

_PLACEHOLDER_RE = re.compile(r"[<*[]")

GLOSSARY_MD = os.path.join(REPO_ROOT, "GLOSSARY.md")

# A term of the glossary: a level-2 heading and its text.
_GLOSSARY_HEADING_RE = re.compile(r"^## (.+?)\s*$")

# Below this many terms the order check would prove little: a changed
# heading style could empty the list and let the check pass on nothing.
MIN_GLOSSARY_ENTRIES = 20


def _glossary_headings(text):
    """List the glossary's terms as (line number, term), in file order."""
    headings = []
    for line_no, line in enumerate(text.splitlines(), 1):
        heading = _GLOSSARY_HEADING_RE.match(line)
        if heading:
            headings.append((line_no, heading.group(1)))
    return headings


def _glossary_order_errors(text):
    """List the glossary headings that stand before a term they follow.

    Headings are compared as lower-cased text, the way a reader scanning
    the page compares them. Every term is held against every later one,
    not only against its neighbour: a misplaced term can sit several
    entries from the place it belongs. Each is reported once, with the
    last term that belongs before it, so the line also says where it goes.
    """
    headings = _glossary_headings(text)
    errors = []
    for index, (line_no, term) in enumerate(headings):
        belongs_after = None
        for later_no, later in headings[index + 1 :]:
            if later.lower() < term.lower():
                belongs_after = (later_no, later)
        if belongs_after is not None:
            errors.append(
                f"{line_no}: '{term}' must come after '{belongs_after[1]}' ({belongs_after[0]})"
            )
    return errors


def _strip_fenced_blocks(text):
    return _FENCE_RE.sub("", text)


def _clean_token(token):
    return token.strip().lstrip("@").rstrip(".,);:]}>")


def _extract_candidates(text):
    """Extract (line_no, token) repo-relative reference candidates."""
    text = _strip_fenced_blocks(text)
    candidates = []
    seen = set()
    for line_no, line in enumerate(text.splitlines(), 1):
        # Blockquoted lines are example/illustrative text (e.g. quoted agent
        # responses in AGENTS.md), not project references — skip them.
        if line.lstrip().startswith(">"):
            continue
        for span in re.findall(r"`([^`]+)`", line):
            # Command strings like `tests/run-tests test-<name>` are skipped
            # here; the prose pass below still picks up the path sub-token.
            if re.search(r"\s", span):
                continue
            token = _clean_token(span)
            if "/" in token and not token.startswith(("/", "~")):
                candidates.append((line_no, token))
        for match in _PROSE_TOKEN_RE.finditer(line):
            token = _clean_token(match.group(1))
            if token.startswith(KNOWN_TOP_LEVEL_PREFIXES) or token.endswith(KNOWN_FILE_EXTENSIONS):
                candidates.append((line_no, token))
        for fname in KNOWN_ROOT_FILES:
            if re.search(r"(?<![\w./-])" + re.escape(fname) + r"(?![\w/-])", line):
                candidates.append((line_no, fname))
    unique = []
    for line_no, token in candidates:
        if (line_no, token) not in seen:
            seen.add((line_no, token))
            unique.append((line_no, token))
    return unique


def _is_git_ignored(rel_path):
    result = subprocess.run(
        ["git", "-C", REPO_ROOT, "check-ignore", "-q", "--", rel_path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def _is_git_checkout(root):
    """True when ``root`` itself is the top of a git work tree."""
    result = subprocess.run(
        ["git", "-C", root, "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0 and os.path.realpath(result.stdout.strip()) == os.path.realpath(
        root
    )


def _untracked_root_entries(repo):
    """Untracked, non-ignored entries directly under ``repo``.

    Returns ``(sorted_names, None)``, or ``(None, git_message)`` when git
    cannot enumerate the tree (a release tarball, or a repository git
    refuses to touch). Git lists a wholly untracked directory with a
    trailing slash; that slash is ignored by the depth test and kept in
    the name, so a reported directory reads as one.
    """
    result = subprocess.run(
        ["git", "-C", repo, "ls-files", "--others", "--exclude-standard", "--directory", "-z"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None, (result.stderr or "git ls-files failed").strip()
    names = [entry for entry in result.stdout.split("\0") if entry]
    return sorted(name for name in names if "/" not in name.rstrip("/")), None


def _local_branch_exists(name):
    result = subprocess.run(
        ["git", "-C", REPO_ROOT, "branch", "--list", name],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def _resolve_candidate(token):
    """Classify one candidate: ok / problem / ignored / allowlisted."""
    if token.startswith(AUTHOR_MACHINE_ALLOWLIST):
        return "allowlisted", token
    if _PLACEHOLDER_RE.search(token):
        # Validate the longest literal repo-relative parent directory:
        # tests/python/test_<name>.py requires tests/python/ to exist.
        literal = _PLACEHOLDER_RE.split(token)[0].rstrip("/")
        parent = os.path.dirname(literal) or literal
        full = os.path.join(REPO_ROOT, parent)
        if os.path.isdir(full):
            return "ok", parent + "/"
        return "problem", f"placeholder parent directory missing: {parent}/"
    full = os.path.join(REPO_ROOT, token)
    if os.path.exists(full):
        return "ok", token
    if _is_git_ignored(token):
        return "ignored", token
    return "problem", "no such file or directory (and not git-ignored)"


def _validate_agents_md_text(text, source_label):
    """Validate one AGENTS.md text. Returns (problems, ignored, allowlisted,
    candidates)."""
    problems, ignored, allowlisted = [], [], []
    candidates = _extract_candidates(text)
    for line_no, token in candidates:
        status, detail = _resolve_candidate(token)
        if status == "problem":
            problems.append(f"{source_label}:{line_no}: '{token}' -> {detail}")
        elif status == "ignored":
            ignored.append(token)
        elif status == "allowlisted":
            allowlisted.append(token)
    return problems, ignored, allowlisted, candidates


def _validate_branch_mentions(text, source_label):
    """Every 'Branch: <name>' mention must name a local branch or be allowlisted."""
    problems = []
    for line_no, line in enumerate(_strip_fenced_blocks(text).splitlines(), 1):
        for match in BRANCH_RE.finditer(line):
            name = match.group(1)
            if name not in BRANCH_ALLOWLIST and not _local_branch_exists(name):
                problems.append(
                    f"{source_label}:{line_no}: 'Branch: {name}' -> "
                    "no such local branch (and not allowlisted)"
                )
    return problems


class TestMkDocsYml(unittest.TestCase):
    def setUp(self):
        check_pyyaml()
        import yaml

        yaml.SafeLoader.add_constructor(
            "tag:yaml.org,2002:python/name:pymdownx.superfences.fence_code_format",
            lambda loader, node: "pymdownx.superfences.fence_code_format",
        )
        with open(MKDOCS_YML) as f:
            self.config = yaml.safe_load(f)

    def test_site_name_present(self):
        self.assertIn("site_name", self.config)
        self.assertTrue(self.config["site_name"])

    def test_docs_dir_exists(self):
        docs_dir = self.config.get("docs_dir", "docs")
        full_path = os.path.join(os.path.dirname(MKDOCS_YML), docs_dir)
        self.assertTrue(os.path.isdir(full_path), f"docs_dir does not exist: {full_path}")

    def test_all_nav_entries_exist(self):
        nav = self.config.get("nav", [])
        nav_files = collect_nav_files(nav)
        self.assertGreater(len(nav_files), 0)
        for rel_path in nav_files:
            with self.subTest(file=rel_path):
                full = os.path.join(DOCS_DIR, rel_path)
                self.assertTrue(os.path.isfile(full), f"Nav entry missing: {rel_path}")

    def test_no_orphan_md_files(self):
        """Every .md file under docs/ should be reachable via nav."""
        nav = self.config.get("nav", [])
        nav_files = set(collect_nav_files(nav))
        all_files = set(list_all_md_files())
        # Some files may be intentionally unlisted (e.g. messages/index.md is listed)
        orphans = all_files - nav_files
        if orphans:
            self.fail(f"Orphan markdown files not in nav: {sorted(orphans)}")


class TestMarkdownLinks(unittest.TestCase):
    def test_all_internal_links_resolve(self):
        failures = []
        for root, _dirs, files in os.walk(DOCS_DIR):
            for fname in files:
                if not fname.endswith(".md"):
                    continue
                filepath = os.path.join(root, fname)
                source_dir = os.path.dirname(filepath)
                links = extract_markdown_links(filepath)
                for link in links:
                    resolved = resolve_relative_link(source_dir, filepath, link)
                    if resolved is None:
                        continue  # external/absolute link
                    if not os.path.isfile(resolved):
                        rel_src = os.path.relpath(filepath, DOCS_DIR)
                        failures.append(f"{rel_src}: '{link}' -> missing file '{resolved}'")
        if failures:
            self.fail("Broken internal links found:\n  " + "\n  ".join(failures))

    def test_no_links_escape_docs_dir(self):
        failures = []
        for root, _dirs, files in os.walk(DOCS_DIR):
            for fname in files:
                if not fname.endswith(".md"):
                    continue
                filepath = os.path.join(root, fname)
                source_dir = os.path.dirname(filepath)
                links = extract_markdown_links(filepath)
                for link in links:
                    resolved = resolve_relative_link(source_dir, filepath, link)
                    if resolved is None:
                        continue
                    real = os.path.realpath(resolved)
                    if not real.startswith(os.path.realpath(DOCS_DIR)):
                        rel_src = os.path.relpath(filepath, DOCS_DIR)
                        failures.append(f"{rel_src}: '{link}' escapes docs dir")
        if failures:
            self.fail("Links escaping docs/ found:\n  " + "\n  ".join(failures))

    def test_all_internal_anchors_exist(self):
        failures = []
        for root, _dirs, files in os.walk(DOCS_DIR):
            for fname in files:
                if not fname.endswith(".md"):
                    continue
                filepath = os.path.join(root, fname)
                source_dir = os.path.dirname(filepath)
                links = extract_markdown_links(filepath)
                for link in links:
                    if "#" not in link:
                        continue
                    resolved = resolve_relative_link(source_dir, filepath, link)
                    if resolved is None:
                        continue
                    if not os.path.isfile(resolved):
                        continue  # already caught by file test
                    anchor = link.split("#", 1)[1]
                    headers = extract_markdown_headers(resolved)
                    if anchor.lower() not in headers:
                        rel_src = os.path.relpath(filepath, DOCS_DIR)
                        rel_tgt = os.path.relpath(resolved, DOCS_DIR)
                        failures.append(f"{rel_src}: anchor '{anchor}' not found in {rel_tgt}")
        if failures:
            self.fail("Broken anchors found:\n  " + "\n  ".join(failures))


class TestMkDocsHooks(unittest.TestCase):
    def test_hooks_exist(self):
        check_pyyaml()
        import yaml

        yaml.SafeLoader.add_constructor(
            "tag:yaml.org,2002:python/name:pymdownx.superfences.fence_code_format",
            lambda loader, node: "pymdownx.superfences.fence_code_format",
        )
        with open(MKDOCS_YML) as f:
            config = yaml.safe_load(f)
        hooks = config.get("hooks", [])
        for hook_spec in hooks:
            hook_path = os.path.join(os.path.dirname(MKDOCS_YML), hook_spec)
            with self.subTest(hook=hook_spec):
                self.assertTrue(os.path.isfile(hook_path), f"Hook missing: {hook_path}")

    def test_hooks_importable(self):
        hooks_dir = os.path.join(os.path.dirname(MKDOCS_YML), "hooks")
        for fname in os.listdir(hooks_dir):
            if not fname.endswith(".py"):
                continue
            path = os.path.join(hooks_dir, fname)
            with self.subTest(hook=fname):
                spec = importlib.util.spec_from_file_location(fname[:-3], path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                # Verify expected entry points exist
                if fname == "edit_links.py":
                    self.assertTrue(hasattr(mod, "on_page_context"))
                elif fname == "version_stamp.py":
                    self.assertTrue(hasattr(mod, "on_config"))


class TestCommandScriptsReference(unittest.TestCase):
    def test_all_documented_command_scripts_exist(self):
        """Every script listed in commands.md must exist in bin/."""
        ref_path = os.path.join(DOCS_DIR, "commands-and-modules", "commands.md")
        self.assertTrue(os.path.isfile(ref_path))
        documented = extract_command_script_names(ref_path)
        self.assertGreater(len(documented), 0)
        missing = []
        for script in documented:
            script_path = os.path.join(REPO_ROOT, "bin", script)
            if not os.path.isfile(script_path):
                missing.append(script)
        if missing:
            self.fail(f"Documented command scripts missing from bin/: {missing}")


class TestDocsDirectoryStructure(unittest.TestCase):
    def test_index_md_exists(self):
        self.assertTrue(os.path.isfile(os.path.join(DOCS_DIR, "index.md")))

    def test_no_empty_directories(self):
        """Warn if there are empty directories under docs/."""
        empty = []
        for root, dirs, files in os.walk(DOCS_DIR):
            if root == DOCS_DIR:
                continue
            if not dirs and not files:
                empty.append(os.path.relpath(root, DOCS_DIR))
        if empty:
            self.fail(f"Empty directories under docs/: {empty}")


class TestPythonModulesReference(unittest.TestCase):
    def test_all_documented_python_modules_exist(self):
        """Every module listed in python-modules.md must exist in python/."""
        ref_path = os.path.join(DOCS_DIR, "commands-and-modules", "python-modules.md")
        self.assertTrue(os.path.isfile(ref_path))
        documented = extract_python_module_names(ref_path)
        self.assertGreater(len(documented), 0)
        missing = []
        for module in documented:
            module_path = os.path.join(PYTHON_SRC, module)
            if not os.path.isfile(module_path):
                missing.append(module)
        if missing:
            self.fail(f"Documented Python modules missing from {PYTHON_SRC}: {missing}")


class TestMarkdownListIndentation(unittest.TestCase):
    def test_nested_lists_under_numbered_items_are_sufficiently_indented(self):
        """Nested list markers under numbered items must be indented by 4.

        MkDocs uses Python-Markdown with a tab length of 4. Any list item
        inside a numbered-list tree must be indented at least 4 spaces past
        its parent list item; otherwise Python-Markdown treats it as a
        continuation of the ordered list, flattening the intended nested
        structure and changing the rendered item counts.
        """
        list_marker_re = re.compile(r"^(\s*)(\d+\.\s+|[*+-]\s+)")
        numbered_marker_re = re.compile(r"^(\s*)(\d+\.\s+)")
        failures = []

        for root, _dirs, files in os.walk(DOCS_DIR):
            for fname in files:
                if not fname.endswith(".md"):
                    continue
                path = os.path.join(root, fname)
                with open(path, encoding="utf-8") as f:
                    lines = f.readlines()

                # Stack of (indent, content_indent, is_numbered, in_numbered_tree)
                stack = []
                for i, raw_line in enumerate(lines):
                    line = raw_line.rstrip("\n")
                    if not line.strip():
                        continue

                    m = list_marker_re.match(line)
                    if m:
                        indent = len(m.group(1))
                        marker_text = m.group(2)
                        marker_width = len(marker_text.rstrip())
                        spaces_after = len(marker_text) - marker_width
                        content_indent = indent + marker_width + spaces_after
                        is_numbered = numbered_marker_re.match(line) is not None

                        while stack and stack[-1][0] >= indent:
                            stack.pop()

                        in_numbered_tree = is_numbered or (bool(stack) and stack[-1][3])

                        if stack and in_numbered_tree and indent < stack[-1][0] + 4:
                            rel = os.path.relpath(path, DOCS_DIR)
                            failures.append(
                                f"{rel}:{i + 1}: nested list marker at indent "
                                f"{indent} must be at least "
                                f"{stack[-1][0] + 4} (parent item indent "
                                f"{stack[-1][0]} + 4)"
                            )

                        stack.append((indent, content_indent, is_numbered, in_numbered_tree))
                    else:
                        non_space_indent = len(line) - len(line.lstrip())
                        if non_space_indent == 0 and line.strip():
                            stack = []
                        else:
                            while stack and stack[-1][1] > non_space_indent:
                                stack.pop()

        if failures:
            self.fail(
                "Insufficiently indented nested lists found (will render as "
                "flattened ordered lists):\n  " + "\n  ".join(failures)
            )


class TestGlossary(unittest.TestCase):
    """GLOSSARY.md is the index that decodes reports.

    A reader finds a term by scanning, so the entries must stand in
    alphabetical order. The order is checked over the whole list, never
    over neighbouring pairs alone: ``initramfs`` placed before ``idle
    bound`` belongs after ``in-place edit``, with ``incomplete dataset``
    in between, and a neighbour-to-neighbour check cannot see that.
    """

    def test_entries_are_in_alphabetical_order(self):
        with open(GLOSSARY_MD, encoding="utf-8") as handle:
            text = handle.read()
        headings = _glossary_headings(text)
        self.assertGreater(
            len(headings),
            MIN_GLOSSARY_ENTRIES,
            "GLOSSARY.md lost its '## <term>' headings; the order check would pass on nothing",
        )
        errors = _glossary_order_errors(text)
        self.assertEqual(
            errors,
            [],
            "GLOSSARY.md entries out of alphabetical order:\n  " + "\n  ".join(errors),
        )

    def test_order_checker_names_the_term_and_where_it_belongs(self):
        # "device filter" follows DEL and still belongs later: de-v sorts
        # after de-p, so the two "dependency" terms come first.
        text = (
            "# Glossary\n\n"
            "## ACL\n\n"
            "## answer channel\n\n"
            "## deferred destruction\n\n"
            "## DEL\n\n"
            "## device filter\n\n"
            "## dependency graph\n"
        )
        self.assertEqual(
            _glossary_order_errors(text),
            ["11: 'device filter' must come after 'dependency graph' (13)"],
        )

    def test_order_checker_ignores_case_and_other_headings(self):
        # A term that starts with capitals sorts by its lower-cased text,
        # and only level-2 headings are terms.
        text = (
            "# Glossary\n\n"
            "### not a term\n\n"
            "## Hold session\n\n"
            "## hold tag\n\n"
            "## holding pool\n\n"
            "## spike\n\n"
            "## SSH connection reuse (ControlMaster)\n\n"
            "## staging copy\n"
        )
        self.assertEqual(_glossary_order_errors(text), [])


class TestAgentsMdReferences(unittest.TestCase):
    """Stale references in AGENTS.md files must fail this suite."""

    def _read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_root_agents_md_meets_extraction_floor(self):
        text = self._read(os.path.join(REPO_ROOT, "AGENTS.md"))
        _problems, _ignored, _allowlisted, candidates = _validate_agents_md_text(text, "AGENTS.md")
        tokens = sorted({token for _line, token in candidates})
        self.assertGreaterEqual(
            len(tokens),
            MIN_ROOT_CANDIDATES,
            f"Only {len(tokens)} reference candidates extracted from root "
            f"AGENTS.md (floor {MIN_ROOT_CANDIDATES}); the extractor is "
            f"probably broken. Found: {tokens}",
        )

    def test_all_references_exist(self):
        failures = []
        for path in AGENTS_MD_FILES:
            label = os.path.relpath(path, REPO_ROOT)
            text = self._read(path)
            problems, _ignored, _allowlisted, _candidates = _validate_agents_md_text(text, label)
            failures.extend(problems)
            failures.extend(_validate_branch_mentions(text, label))
        if failures:
            self.fail("Stale references in AGENTS.md files:\n  " + "\n  ".join(failures))

    def test_checker_flags_bogus_reference(self):
        text = "See bin/no-such-script-here and docs/no-such-guide.md for details.\n"
        problems, _ignored, _allowlisted, _candidates = _validate_agents_md_text(text, "synthetic")
        joined = "\n".join(problems)
        self.assertIn("bin/no-such-script-here", joined)
        self.assertIn("docs/no-such-guide.md", joined)
        # Clean text must produce no problems.
        problems, _ignored, _allowlisted, _candidates = _validate_agents_md_text(
            "No references here.\n", "synthetic"
        )
        self.assertEqual(problems, [])

    def test_placeholder_token_validates_parent_dir(self):
        text = "Run pytest tests/python/test_<name>.py -x --tb=short.\n"
        problems, _ignored, _allowlisted, _candidates = _validate_agents_md_text(text, "synthetic")
        self.assertEqual(problems, [])

    def test_blockquote_example_lines_are_skipped(self):
        # AGENTS.md quotes example agent responses in blockquotes; path-like
        # text there is illustrative and must not be validated as references.
        text = "> Two ruff format nits remain in foo.py/test_bar.py — example.\n"
        problems, _ignored, _allowlisted, candidates = _validate_agents_md_text(text, "synthetic")
        self.assertEqual(problems, [])
        self.assertEqual(candidates, [])

    def test_git_ignored_path_is_skipped(self):
        # A missing file git ignores (generated content under docs/site/) is
        # skipped, not failed; one git does not ignore is a problem. The
        # probe is stubbed, so the rule is judged on its own.
        missing = "docs/site/fake-generated-page.html"
        with mock.patch(f"{__name__}._is_git_ignored", return_value=True):
            self.assertEqual(_resolve_candidate(missing), ("ignored", missing))
        with mock.patch(f"{__name__}._is_git_ignored", return_value=False):
            status, detail = _resolve_candidate(missing)
        self.assertEqual(status, "problem")
        self.assertIn("not git-ignored", detail)

    def test_checkout_ignores_generated_content(self):
        # The real checkout must agree on docs/site/, which is gitignored
        # generated content. Only a git checkout can answer: a staged
        # release tarball carries no .git.
        if not _is_git_checkout(REPO_ROOT):
            self.skipTest("not a git checkout: git cannot say what it ignores")
        status, _detail = _resolve_candidate("docs/site/fake-generated-page.html")
        self.assertEqual(status, "ignored")

    def test_author_machine_path_is_allowlisted(self):
        status, _detail = _resolve_candidate("/NFS1/dan/plan/some-file.md")
        self.assertEqual(status, "allowlisted")

    def test_branch_mentions_exist(self):
        failures = []
        for path in AGENTS_MD_FILES:
            label = os.path.relpath(path, REPO_ROOT)
            failures.extend(_validate_branch_mentions(self._read(path), label))
        if failures:
            self.fail("Stale branch references in AGENTS.md files:\n  " + "\n  ".join(failures))

    def test_branch_checker_flags_unknown_branch(self):
        problems = _validate_branch_mentions("Branch: nope-xyz\n", "synthetic")
        self.assertTrue(problems)
        self.assertEqual(_validate_branch_mentions("No branch line.\n", "synthetic"), [])


class TestRepositoryRoot(unittest.TestCase):
    """Stray files at the repository root must fail this suite.

    A hand-run scratch capture lands in the working directory — the
    repository root — and a later ``git add -A`` commits it. The guard
    fires while the entry is still untracked: everything directly under
    the root must be tracked or git-ignored. Entries below the root are
    not this guard's business; new files there are untracked until
    committed.
    """

    def test_root_has_no_untracked_entries(self):
        untracked, error = _untracked_root_entries(REPO_ROOT)
        if untracked is None:
            self.skipTest(f"git cannot enumerate the tree: {error}")
        self.assertEqual(
            untracked,
            [],
            "Untracked entries at the repository root (stage, move, or "
            "git-ignore them): " + ", ".join(untracked),
        )

    def test_untracked_root_checker_on_fixture_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._git(tmp, "init", "-q")
            self._write(tmp, ".gitignore", content="*.log\n")
            self._write(tmp, "tracked")
            self._write(tmp, "sub", "keep")
            self._git(tmp, "add", ".")
            # Everything below the root, and everything git-ignored, must
            # stay out of the report.
            self._write(tmp, "ignored.log")
            self._write(tmp, "sub", "extra")
            self._write(tmp, "current")
            self._write(tmp, "scratchdir", "f")
            self.assertEqual(_untracked_root_entries(tmp), (["current", "scratchdir/"], None))

    def test_untracked_root_checker_outside_a_work_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            names, error = _untracked_root_entries(tmp)
        self.assertIsNone(names)
        self.assertIn("not a git repository", error)

    @staticmethod
    def _git(repo, *args):
        subprocess.run(
            ["git", "-C", repo, "-c", "init.defaultBranch=fixture", *args],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    @staticmethod
    def _write(root, *parts, content="x\n"):
        path = os.path.join(root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)


if __name__ == "__main__":
    unittest.main()
