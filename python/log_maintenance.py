"""Daily log housekeeping for hosts where no scheduled runner or GUI runs.

Session-log pruning and the logrotate drop-in are otherwise driven only by the
scheduled profile runner and the GUI.  A node that runs nothing but the bash
command-line tools (for example the compute node) would never prune its
session logs and would never receive the logrotate drop-in.  bashinit calls
this helper at most once a day so every host converges.
"""

import os
import sys

PYTHON_SRC = os.path.dirname(os.path.realpath(__file__))
if PYTHON_SRC not in sys.path:
    sys.path.insert(0, PYTHON_SRC)

import path_utils
from config_core import get_log_retention_days, load_config, prune_old_logs
from cron_manager import converge_scheduler_files
from logging_config import log_msg


def run_log_maintenance(config):
    """Prune old session logs and converge the logrotate drop-in.

    A retention of zero keeps every session log, matching the Logs page.
    The drop-ins are converged only where a version is deployed: on a host
    with none (a fresh install, before the installer runs) they would be the
    only ZFSutilities files there, and the installer's remnant check reads
    a cron drop-in without a deployed version as a partial uninstall.
    Returns the number of session logs removed.
    """
    days = get_log_retention_days(config)
    removed = prune_old_logs(days) if days > 0 else 0
    if path_utils.deployed_versions_exist():
        converge_scheduler_files(config)
    return removed


def main():
    """Run the log maintenance pass; return 0 on success, 1 when it fails."""
    try:
        run_log_maintenance(load_config())
    except Exception as exc:
        log_msg(f"WARN: Log maintenance failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
