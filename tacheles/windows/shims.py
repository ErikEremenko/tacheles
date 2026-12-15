"""The `.cmd` shims and shortcuts that make `tacheles` work from any terminal on Windows.

A pip install puts its console script in `%APPDATA%\\Python\\PythonXYZ\\Scripts`, which is not on
PATH — pip itself warns about it — so `tacheles` is not a command anywhere until something is done
about that. The usual answers are to edit PATH, which does not take effect until the next terminal
is opened, or to hand somebody a `.cmd` file, which is what happened here three times in one day.

`%LOCALAPPDATA%\\Microsoft\\WindowsApps` is already on PATH for every Windows user, put there by
Windows itself for the Store app aliases. A shim written there answers immediately, in the
terminal that is already open, with no PATH edit and no logout.

This lives in Python rather than in install.ps1 on purpose. Everything the installer decides is
something that has to be undone by `uninstall` and redone by `update`, and three copies of that
knowledge in two languages is how they drift. install.ps1 downloads and expands; this writes what
an install consists of, and `uninstall` removes exactly the same list.
"""

from __future__ import annotations

import contextlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path

#: Already on PATH for every Windows user. The shims go here.
SHIM_DIR = "Microsoft\\WindowsApps"

#: Startup and Start-menu entries, relative to %APPDATA%.
START_MENU = "Microsoft\\Windows\\Start Menu\\Programs"
STARTUP = "Microsoft\\Windows\\Start Menu\\Programs\\Startup"
SHORTCUT = "Tacheles.lnk"


@dataclass(frozen=True)
class Shim:
    name: str
    args: str
    what: str


#: One per thing somebody types. `restart` and `update` are shims rather than only subcommands
#: because a terminal that already has `tacheles` on PATH gets them for free, and because a shim
#: keeps working when the console script does not.
SHIMS = (
    Shim("tacheles.cmd", "%*", "tacheles itself"),
    Shim("tacheles-restart.cmd", "restart", "stop the background app and start it again"),
    Shim("tacheles-update.cmd", "update %*", "update to the newest release"),
)


def local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def appdata() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")


def shim_dir() -> Path:
    return local_appdata() / SHIM_DIR


def shim_paths() -> list[Path]:
    return [shim_dir() / shim.name for shim in SHIMS]


def launcher() -> tuple[str, str]:
    """(what runs tacheles in a console, what runs it without one).

    A frozen build is its own executable. A Python install is run through `py` where the launcher
    exists, because `py` keeps working when the interpreter is upgraded or moved, and through this
    interpreter's own path where it does not.
    """
    if getattr(sys, "frozen", False):
        return sys.executable, sys.executable
    launcher_exe = Path(os.environ.get("SYSTEMROOT", "C:\\Windows")) / "py.exe"
    if launcher_exe.exists():
        return "py -m tacheles", "pyw -m tacheles"
    quiet = Path(sys.executable).with_name("pythonw.exe")
    runner = f'"{sys.executable}" -m tacheles'
    return runner, f'"{quiet}" -m tacheles' if quiet.exists() else runner


def shim_text(shim: Shim, console: str) -> str:
    """The contents of one `.cmd`.

    @echo off so the shim itself is invisible, and the command is called rather than started, so
    the exit code reaches whatever ran it — a shim that always succeeds is worse than no shim.
    """
    return (
        "@echo off\r\n"
        "rem Written by tacheles install-shims. Removed by tacheles uninstall.\r\n"
        f"rem {shim.what}\r\n"
        f"{console} {shim.args}\r\n"
    )


def write_shims() -> tuple[list[Path], list[str]]:
    """Write every shim. Returns (written, problems)."""
    console, _quiet = launcher()
    written: list[Path] = []
    problems: list[str] = []
    directory = shim_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return [], [f"could not create {directory}: {exc}"]
    for shim in SHIMS:
        path = directory / shim.name
        try:
            path.write_text(shim_text(shim, console), encoding="ascii", newline="")
            written.append(path)
        except OSError as exc:
            problems.append(f"could not write {path}: {exc}")
    return written, problems


def remove_shims() -> list[Path]:
    removed = []
    for path in shim_paths():
        if path.exists():
            with contextlib.suppress(OSError):
                path.unlink()
                removed.append(path)
    return removed


# --------------------------------------------------------------------------- shortcuts


def shortcut_paths() -> dict[str, Path]:
    return {
        "start menu": appdata() / START_MENU / SHORTCUT,
        "startup": appdata() / STARTUP / SHORTCUT,
    }


def write_shortcut(path: Path, target: str, arguments: str = "") -> str | None:
    """Create one .lnk through WScript.Shell. Returns a problem, or None.

    COM rather than a .cmd in Startup: a batch file there flashes a console window at every login,
    and a shortcut can be marked minimised. It is also what Windows itself expects to find.
    """
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
        "$s.TargetPath = '{target}';"
        "$s.Arguments = '{args}';"
        "$s.WorkingDirectory = '{home}';"
        "$s.Description = 'tacheles: push-to-talk dictation';"
        "$s.WindowStyle = 7;"
        "$s.Save()"
    ).format(
        lnk=str(path).replace("'", "''"),
        target=target.replace("'", "''"),
        args=arguments.replace("'", "''"),
        home=str(Path.home()).replace("'", "''"),
    )
    import subprocess

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"could not create {path.name}: {exc}"
    if done.returncode != 0 or not path.exists():
        detail = (done.stderr or done.stdout).decode("utf-8", "replace").strip()[:200]
        return f"could not create {path.name}: {detail or 'powershell returned nothing'}"
    return None


def autostart_on() -> str | None:
    """Start tacheles at login. Returns a problem, or None."""
    _console, quiet = launcher()
    target, _, arguments = quiet.partition(" ")
    return write_shortcut(
        shortcut_paths()["startup"], target.strip('"'), f"{arguments} run".strip()
    )


def autostart_off() -> bool:
    path = shortcut_paths()["startup"]
    if not path.exists():
        return False
    with contextlib.suppress(OSError):
        path.unlink()
        return True
    return False


def autostart_is_on() -> bool:
    return shortcut_paths()["startup"].exists()
