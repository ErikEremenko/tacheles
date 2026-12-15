"""Which copy of tacheles is holding the hotkey.

One instance per user is enforced with a named mutex on Windows and an flock on macOS, and both
answer only yes or no. That is not enough to debug the situation this module was written for: an
exe installed months ago, still started by its Startup shortcut, holding the hotkey, while a newly
installed copy says "already running" and leaves the user to guess which one.

So the running agent also records who it is — its pid, the executable it was started from, and
when. The lock stays the authority on whether one is running; this only answers *which*.

The file is advisory. A missing or unreadable one means "something holds the lock and did not say
what", which is still better than silence, and no code path depends on it.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Instance:
    pid: int
    executable: str
    started_at: float
    frozen: bool

    @property
    def age_seconds(self) -> float:
        return max(0.0, time.time() - self.started_at)

    @property
    def is_me(self) -> bool:
        return self.pid == os.getpid()

    @property
    def kind(self) -> str:
        return "an installed build" if self.frozen else "a Python install"

    def describe(self) -> str:
        """One line naming the copy, for `doctor` and for `run`'s refusal."""
        return f"{self.kind}, pid {self.pid}: {self.executable}"


def record_path(data_dir: Path) -> Path:
    return data_dir / "agent.json"


def claim(data_dir: Path) -> None:
    """Record this process as the running agent. Called after the lock is taken."""
    with contextlib.suppress(OSError, TypeError, ValueError):
        record_path(data_dir).write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "executable": sys.executable,
                    "started_at": time.time(),
                    "frozen": bool(getattr(sys, "frozen", False)),
                }
            ),
            encoding="utf-8",
        )


def release(data_dir: Path) -> None:
    """Remove this process's record, if it is still ours to remove."""
    current = read(data_dir)
    if current is not None and not current.is_me:
        return  # somebody else took over; leave their record alone
    with contextlib.suppress(OSError):
        record_path(data_dir).unlink()


def read(data_dir: Path) -> Instance | None:
    """Who the last agent to start said it was, or None."""
    try:
        raw = json.loads(record_path(data_dir).read_text(encoding="utf-8"))
        return Instance(
            pid=int(raw["pid"]),
            executable=str(raw.get("executable") or "unknown"),
            started_at=float(raw.get("started_at") or 0.0),
            frozen=bool(raw.get("frozen")),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def other(data_dir: Path) -> Instance | None:
    """A running agent that is not this process, if the record names one."""
    found = read(data_dir)
    return None if found is None or found.is_me else found


def stale_shortcut_hint(running: Instance | None, data_dir: Path) -> str:
    """What to say when something else holds the hotkey.

    The case worth naming out loud: a frozen build from an earlier install, still started by its
    Startup shortcut at every login, taking the hotkey before anything else can. Nothing about
    "already running" tells you that, and the newly installed copy looks broken instead.
    """
    if running is None:
        return (
            "Another copy holds the hotkey but did not record which. Close it from its tray or "
            "menu-bar icon, or end the process, then start this one."
        )
    return (
        f"The hotkey is held by {running.describe()}. "
        "If that is an older install you no longer want, `tacheles uninstall` removes it, its "
        "Start-menu and Startup shortcuts and its PATH entry."
    )
