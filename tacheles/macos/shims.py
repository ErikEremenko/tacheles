"""The macOS side of `tacheles autostart`, so the command means the same thing on both.

macOS needs no shims: `pip install --user` puts its console script in a directory that is
conventionally on PATH, and the one-line installer symlinks the binary into `~/.local/bin`. What
it does need is the login item, and launchd.py already knows how to write and remove one — this
presents it under the same names the Windows module uses, so `tacheles autostart on` is one
command rather than two that happen to share a spelling.
"""

from __future__ import annotations

from pathlib import Path

from . import launchd


def shim_dir() -> Path:
    """Where a shim would go. Nothing is written there; see the module docstring."""
    return Path.home() / ".local" / "bin"


def shim_paths() -> list[Path]:
    return []


def launcher() -> tuple[str, str]:
    import sys

    if getattr(sys, "frozen", False):
        return sys.executable, sys.executable
    runner = f'"{sys.executable}" -m tacheles'
    return runner, runner


def write_shims() -> tuple[list[Path], list[str]]:
    """Nothing to write. Not an error, and not silent either — the caller prints what it did."""
    return [], []


def remove_shims() -> list[Path]:
    return []


def shortcut_paths() -> dict[str, Path]:
    return {"startup": launchd.plist_path(), "start menu": launchd.plist_path()}


def write_shortcut(path: Path, target: str, arguments: str = "") -> str | None:
    """Only the login item exists here; the Start-menu entry has no counterpart."""
    if path != launchd.plist_path():
        return None
    worked, detail = launchd.install()
    return None if worked else detail


def autostart_on() -> str | None:
    worked, detail = launchd.install()
    return None if worked else detail


def autostart_off() -> bool:
    return launchd.uninstall()


def autostart_is_on() -> bool:
    return launchd.installed()
