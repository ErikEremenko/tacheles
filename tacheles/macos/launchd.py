"""Starting tacheles at login, as a LaunchAgent.

A LaunchAgent is the right mechanism rather than a Login Item: it runs inside the user's GUI
session, which a menu-bar icon and a CGEvent tap both need, and it is a file this tool can write
instead of something the user has to add by hand in System Settings.

KeepAlive is deliberately conditional on an unsuccessful exit. "Quit tacheles" from the menu is a
clean exit and must stay quit until the next login; a crash is not, and comes back.

Nothing here has been run on a Mac. The plist is written and parsed by the tests, but `launchctl`
accepting it has not been seen.
"""

from __future__ import annotations

import contextlib
import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "io.github.erikeremenko.tacheles"


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def program_arguments() -> list[str]:
    """How launchd should start tacheles: the frozen binary, else this Python and the module.

    --foreground because launchd is the thing keeping it alive; the default would detach a second
    copy and leave launchd watching a process that has already exited.
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, "run", "--foreground"]
    return [sys.executable, "-m", "tacheles", "run", "--foreground"]


def plist(arguments: list[str] | None = None) -> dict:
    return {
        "Label": LABEL,
        "ProgramArguments": arguments or program_arguments(),
        "RunAtLoad": True,
        # Restart it if it dies, but not if it was asked to quit.
        "KeepAlive": {"SuccessfulExit": False},
        # Tells launchd this belongs to a logged-in person, so it is not throttled like a daemon.
        "ProcessType": "Interactive",
        "ThrottleInterval": 10,
    }


def installed() -> bool:
    return plist_path().exists()


def install(arguments: list[str] | None = None) -> tuple[bool, str]:
    """Write the plist and register it. Returns (worked, what to tell the user)."""
    path = plist_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as fh:
            plistlib.dump(plist(arguments), fh)
    except OSError as exc:
        return False, f"could not write {path}: {exc}"
    loaded, detail = _load(path)
    if not loaded:
        return False, f"written to {path}, but launchctl would not take it: {detail}"
    return True, f"starts at login ({path})"


def uninstall() -> bool:
    path = plist_path()
    if not path.exists():
        return False
    _unload(path)
    with contextlib.suppress(OSError):
        path.unlink()
    return True


def _launchctl(*args: str) -> tuple[bool, str]:
    try:
        done = subprocess.run(
            ["/bin/launchctl", *args], capture_output=True, timeout=20, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    detail = (done.stderr or done.stdout).decode("utf-8", "replace").strip()
    return done.returncode == 0, detail or f"exit {done.returncode}"


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _load(path: Path) -> tuple[bool, str]:
    """Register the agent, replacing an older copy.

    `bootstrap` is the modern verb and the only one that reports a real error; `load -w` is kept
    as a fallback for a macOS old enough not to have it. Bootstrapping an already-loaded label
    fails, so the old one is booted out first and that failure ignored.
    """
    _launchctl("bootout", f"{_domain()}/{LABEL}")
    ok, detail = _launchctl("bootstrap", _domain(), str(path))
    if ok:
        return True, detail
    legacy_ok, legacy_detail = _launchctl("load", "-w", str(path))
    return legacy_ok, legacy_detail if legacy_ok else detail


def _unload(path: Path) -> None:
    ok, _ = _launchctl("bootout", f"{_domain()}/{LABEL}")
    if not ok:
        _launchctl("unload", "-w", str(path))
