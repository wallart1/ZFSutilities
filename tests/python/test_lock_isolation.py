"""Lock-directory isolation of the Python test bootstrap (conftest.py)."""

import os
import sys
import tempfile

import pytest

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "../.."))
PYTHON_SRC = os.path.join(REPO_ROOT, "python")
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import zfs_lock_manager as zlm

# Set by conftest when the harness made its own lock directory; absent when a
# directory was exported for manual debugging.
_MADE_BY_HARNESS = "ZFSUTILITIES_TEST_LOCK_DIR_ISOLATED"
_LOCK_PREFIX = os.path.join(tempfile.gettempdir(), "zfsutilities-test-locks-")
_REAL_LOCK_DIR = "/run/lock/zfsutilities"


def test_lock_bindings_never_sit_in_the_real_directory():
    """Whatever was exported, neither binding is the host's lock directory."""
    assert zlm.ZFSLOCK_DIR != _REAL_LOCK_DIR
    assert os.environ["ZFSUTILITIES_LOCK_DIR"] != _REAL_LOCK_DIR
    assert zlm.ZFSLOCK_DIR == os.environ["ZFSLOCK_DIR"]


def test_harness_made_a_private_lock_directory():
    """The directory the harness made carries its prefix (zfs_lock_manager's
    binding follows it, or an exported ZFSLOCK_DIR)."""
    if os.environ.get(_MADE_BY_HARNESS) != "1":
        pytest.skip("a lock directory was exported for manual debugging")
    assert os.environ["ZFSUTILITIES_LOCK_DIR"].startswith(_LOCK_PREFIX)


def test_xdist_worker_owns_a_private_lock_directory():
    """Two workers sharing one directory contend on unstubbed dataset locks."""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if not worker:
        pytest.skip("only meaningful under pytest-xdist")
    if os.environ.get(_MADE_BY_HARNESS) != "1":
        pytest.skip("a lock directory was exported for manual debugging")
    assert f"-{worker}-" in zlm.ZFSLOCK_DIR
    assert f"-{worker}-" in os.environ["ZFSUTILITIES_LOCK_DIR"]
