"""Starting the background app and confirming that it actually started.

`tacheles run` detaches a copy of itself with no console and returns. Launching a process
succeeds long before that process has done anything, so reporting "tacheles is running" at that
point is a guess — and when the guess is wrong the result is the worst kind of failure report:
the terminal says it is running, no icon appears, the hotkey does nothing, and nothing anywhere
says why.

So the launch is confirmed against the same one-instance lock the app itself takes, and a launch
that never arrives says where to look instead of claiming success.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path

CONFIRM_TIMEOUT_S = 8.0


def confirm_started(is_running: Callable[[], bool], timeout: float = CONFIRM_TIMEOUT_S) -> bool:
    """Wait for the detached app to take its lock. False if it never does."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_running():
            return True
        time.sleep(0.1)
    return False


def report_failure(log_path: Path, config_hint: str = "") -> int:
    """Say what to do about an app that was launched and is not there. Returns an exit code."""
    print("tacheles: the background app was started but is not running.", file=sys.stderr)
    print("", file=sys.stderr)
    print("Run it in this terminal to see what it says:", file=sys.stderr)
    print("    tacheles run --foreground", file=sys.stderr)
    if log_path.exists():
        print(f"\nOr read the last run's log:\n    {log_path}", file=sys.stderr)
    if config_hint:
        print(f"\n{config_hint}", file=sys.stderr)
    return 1
