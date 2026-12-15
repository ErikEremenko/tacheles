"""Which platform's modules to use, asked at call time rather than at import.

Linux is the default and has no package here: it shells out to pw-record, wl-copy and
notify-send, and GNOME runs a fresh `tacheles toggle` for every hotkey press. Windows and macOS
each run one background app instead, and supply their halves of the same seams.

Every caller asks `module("clipboard")` and gets `tacheles.windows.clipboard`,
`tacheles.macos.clipboard`, or None when the Linux path should be taken. Deciding here, in one
place, keeps a third platform from adding a branch to ten different modules — and keeps the
import lazy, so a Linux machine never imports a module whose third-party packages it lacks.

`ACTIVE` on each package is read at call time on purpose: the tests flip it to walk another
platform's code path on whatever machine they are running on.
"""

from __future__ import annotations

import importlib
from types import ModuleType

#: Packages that supply a platform's halves, in the order they are asked.
PACKAGES = ("windows", "macos")


def active() -> str | None:
    """ "windows", "macos", or None on Linux and anything else."""
    for name in PACKAGES:
        package = importlib.import_module(f".{name}", __package__)
        if getattr(package, "ACTIVE", False):
            return name
    return None


def module(name: str) -> ModuleType | None:
    """The active platform's `name` module, or None where Linux should handle it."""
    package = active()
    if package is None:
        return None
    return importlib.import_module(f".{package}.{name}", __package__)


def label() -> str:
    """What to call this platform in a message."""
    return {"windows": "Windows", "macos": "macOS"}.get(active() or "", "Linux")
