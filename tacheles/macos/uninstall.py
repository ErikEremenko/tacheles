"""`tacheles uninstall` on macOS: undo what install.sh did.

The same job as the Windows half, and for the same reason — a LaunchAgent from an earlier install
keeps starting that copy at every login, and nothing about "already running" says so. launchd.py
already knows how to boot the agent out and remove its plist; this removes the binary and the
symlink alongside it.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from ..config import config_dir, data_dir, state_dir
from . import launchd, local_server


def app_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "tacheles" / "app"


def link_path() -> Path:
    return Path.home() / ".local" / "bin" / "tacheles"


def stop_running() -> None:
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["pkill", "-x", "tacheles"], capture_output=True, timeout=10, check=False)


def run(keep_data: bool = True, dry_run: bool = False) -> int:
    if dry_run:
        return _remove(keep_data, dry_run=True)
    try:
        with local_server.operation():
            return _remove(keep_data, dry_run=False)
    except (OSError, local_server.ServerError) as exc:
        print(f"  ! {exc}", file=sys.stderr)
        return 1


def _remove(keep_data: bool, dry_run: bool) -> int:
    removed: list[str] = []
    problems: list[str] = []
    verb = "would remove" if dry_run else "removed"

    if not dry_run:
        stop_running()

    if launchd.installed():
        if dry_run:
            removed.append(f"{verb} the login item at {launchd.plist_path()}")
        elif launchd.uninstall():
            removed.append(f"removed the login item at {launchd.plist_path()}")

    server_failed = False
    server_plist = local_server.plist_path()
    if server_plist.exists() or local_server.job_state()[0]:
        try:
            if not dry_run:
                local_server.uninstall()
            removed.append(f"{verb} the mlx-audio LaunchAgent at {server_plist}")
        except (OSError, local_server.ServerError) as exc:
            server_failed = True
            problems.append(f"could not remove the mlx-audio LaunchAgent: {exc}")

    target = app_dir()
    if target.is_dir():
        if dry_run:
            removed.append(f"{verb} {target}")
        else:
            try:
                shutil.rmtree(target)
                removed.append(f"{verb} {target}")
            except OSError as exc:
                problems.append(f"could not remove {target}: {exc}")

    link = link_path()
    # Only our own symlink; a real binary there belongs to some other install method.
    if link.is_symlink():
        if dry_run:
            removed.append(f"{verb} {link}")
        else:
            try:
                link.unlink()
                removed.append(f"{verb} {link}")
            except OSError as exc:
                problems.append(f"could not remove {link}: {exc}")
    elif link.exists():
        problems.append(f"{link} is not a symlink this installer made; left alone")

    if not keep_data and not server_failed:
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

    if keep_data and not dry_run:
        print("")
        print("Settings, history and saved recordings are kept. To remove those too:")
        print("    tacheles uninstall --all")
        print("Your API key stays in the Keychain; remove it with: tacheles auth logout")
        print("The PATH line the installer added to your shell profile is left for you to remove.")
    return 1 if problems else 0
