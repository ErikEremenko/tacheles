"""`tacheles uninstall` on Windows: undo exactly what install.ps1 did.

It exists because the alternative is a paragraph of PowerShell, and because the thing it removes
is the thing that caused the most confusing failure this project has had: an exe from an earlier
install, still started by its Startup shortcut at every login, holding the global hotkey and
failing on every press while a newly installed copy reported itself healthy.

It removes the install directory, the Start-menu and Startup shortcuts and the PATH entry — the
four things install.ps1 creates — and stops the running copy first, since Windows will not delete
a file that is open. Settings, history, saved recordings and the stored API key are left alone
unless asked for: uninstalling a program is not the same as throwing away what it produced.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from ..config import config_dir, data_dir, state_dir

#: Where install.ps1 puts the build.
INSTALL_DIR = "Programs\\Tacheles"
SHORTCUT = "Tacheles.lnk"
#: Already on PATH for every Windows user, so a shim there works in the terminal you are in
#: rather than the next one you open. That is where the installer puts them.
SHIM_DIR = "Microsoft\\WindowsApps"
SHIMS = ("tacheles.cmd", "tacheles-restart.cmd", "tacheles-update.cmd")


def install_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / INSTALL_DIR


def shim_paths() -> list[Path]:
    """The .cmd shims, wherever LOCALAPPDATA is."""
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return [Path(local) / SHIM_DIR / name for name in SHIMS]


def shortcut_paths() -> list[Path]:
    """The Start-menu and Startup shortcuts, by the folders Windows itself names."""
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    base = Path(appdata) / "Microsoft" / "Windows"
    return [
        base / "Start Menu" / "Programs" / SHORTCUT,
        base / "Start Menu" / "Programs" / "Startup" / SHORTCUT,
    ]


def stop_running(timeout: float = 5.0) -> bool:
    """Stop any running tacheles.exe. False if one is still there afterwards."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            ["taskkill", "/IM", "tacheles.exe", "/F"],
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            done = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq tacheles.exe"],
                capture_output=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return True  # cannot ask; the deletion below will say if it mattered
        if b"tacheles.exe" not in done.stdout:
            return True
        time.sleep(0.2)
    return False


def remove_from_path() -> bool:
    """Take the install directory out of the user's PATH. False if it was not there."""
    target = str(install_dir())
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ) as key:
            current, kind = winreg.QueryValueEx(key, "Path")
    except (ImportError, OSError, FileNotFoundError):
        return False
    parts = [p for p in str(current).split(";") if p]
    kept = [p for p in parts if p.rstrip("\\").lower() != target.rstrip("\\").lower()]
    if len(kept) == len(parts):
        return False
    with contextlib.suppress(OSError):
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Path", 0, kind, ";".join(kept))
        return True
    return False


def run(keep_data: bool = True, dry_run: bool = False) -> int:
    """Remove the installed build. Returns an exit code."""
    removed: list[str] = []
    problems: list[str] = []
    verb = "would remove" if dry_run else "removed"

    if not dry_run and not stop_running():
        problems.append(
            "tacheles.exe is still running and could not be stopped; quit it from its tray icon"
        )

    target = install_dir()
    if target.is_dir():
        if dry_run:
            removed.append(f"{verb} {target}")
        else:
            try:
                shutil.rmtree(target)
                removed.append(f"{verb} {target}")
            except OSError as exc:
                problems.append(f"could not remove {target}: {exc}")

    for link in [*shortcut_paths(), *shim_paths()]:
        if link.exists():
            if dry_run:
                removed.append(f"{verb} {link}")
            else:
                try:
                    link.unlink()
                    removed.append(f"{verb} {link}")
                except OSError as exc:
                    problems.append(f"could not remove {link}: {exc}")

    if dry_run:
        removed.append(f"{verb} {install_dir()} from your PATH, if it is there")
    elif remove_from_path():
        removed.append("removed it from your PATH (open a new terminal to see that)")

    if not keep_data:
        for folder in (config_dir(), data_dir(), state_dir()):
            if folder.is_dir():
                if dry_run:
                    removed.append(f"{verb} {folder}")
                else:
                    try:
                        shutil.rmtree(folder)
                        removed.append(f"{verb} {folder}")
                    except OSError as exc:
                        problems.append(f"could not remove {folder}: {exc}")

    for line in removed:
        print(f"  {line}")
    if not removed:
        print("  nothing to remove: no installed build was found")
    for line in problems:
        print(f"  ! {line}", file=sys.stderr)

    # A Python install's package files are the ones this process is running from, and Windows
    # will not let a process delete those. So say the one command that finishes the job rather
    # than half-removing it and leaving no trace of what is left.
    from .. import update

    install = update.detect()
    if install.kind != update.FROZEN:
        print("")
        print(f"This is {install.describes}, so the package itself is still installed.")
        print("To remove it, in a terminal that is not running tacheles:")
        if install.kind == update.PIPX:
            print("    pipx uninstall tacheles")
        else:
            print(f"    {sys.executable} -m pip uninstall tacheles")

    if keep_data and not dry_run:
        print("")
        print("Settings, history and saved recordings are kept. To remove those too:")
        print("    tacheles uninstall --all")
        print("Your API key stays in Credential Manager; remove it with: tacheles auth logout")
    return 1 if problems else 0
