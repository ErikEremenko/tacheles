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
    def is_same_install(self) -> bool:
        """Whether this record is the same installation as the process asking.

        Not the same process: the agent runs under pythonw.exe while the command someone typed
        runs under python.exe, from the same directory. Treating that as a different install told
        Erik to uninstall the very thing he had just started, which is worse than saying nothing.
        """
        if self.is_me:
            return True
        if self.frozen != bool(getattr(sys, "frozen", False)):
            return False
        # Not resolve(): a virtualenv's `python` is a symlink to the system interpreter while
        # the `pythonw` beside it is a real file, so resolving sends the two to different
        # directories and makes one install look like two.
        try:
            mine = str(Path(sys.executable).absolute().parent)
            theirs = str(Path(self.executable).absolute().parent)
        except (OSError, ValueError):
            return False
        if os.name == "nt":  # Windows paths differ in case without differing
            return mine.casefold() == theirs.casefold()
        return mine == theirs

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
    """What to say when something already holds the hotkey.

    Three different situations, and conflating them is how this went wrong the first time:

    * The same installation is simply already running, which is the normal case and wants no
      advice at all. The agent runs under pythonw.exe and the command someone typed runs under
      python.exe from the same directory, so "another process" is not "another install".
    * A different installation holds it — a frozen build from an earlier install, still started by
      its Startup shortcut at every login, taking the hotkey before anything else can. That is the
      case worth naming, and the one `tacheles uninstall` answers.
    * Something holds the lock and left no record, so all that can be said is how to stop it.
    """
    if running is None:
        return (
            "Another copy holds the hotkey but did not record which. Close it from its tray or "
            "menu-bar icon, or end the process, then start this one."
        )
    if running.is_same_install:
        return f"It is this same install (pid {running.pid}), so there is nothing to do."
    return (
        f"The hotkey is held by {running.describe()}, which is not this install. "
        "If it is an older one you no longer want, `tacheles uninstall` removes it, its "
        "Start-menu and Startup shortcuts and its PATH entry."
    )
