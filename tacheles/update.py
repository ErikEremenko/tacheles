"""`tacheles update` and `tacheles restart`.

Erik asked for update three times in one day, and each time the answer was a `.cmd` file somebody
wrote for him by hand. A shim works until he is on a different machine, and it cannot know how
tacheles was installed there.

So this detects the install rather than recording it. A recorded mode would be more precise and
useless to everyone who installed before the record existed — which today is everyone. `sys.frozen`
says whether this is a PyInstaller build, and the path of the running module says whether a Python
install came from pipx or an ordinary pip, so there is nothing to keep in step and nothing to
migrate.

Resolving the newest version deliberately avoids api.github.com. That endpoint allows 60
unauthenticated requests an hour per IP, which a corporate NAT shares between everyone behind it,
so an update check is exactly the thing that finds the limit already spent. The plain
`/releases/latest` URL redirects to `/releases/tag/vX.Y.Z` and is not rate-limited.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__

REPO = "ErikEremenko/tacheles"
LATEST_URL = f"https://github.com/{REPO}/releases/latest"
#: Long enough for a slow corporate proxy, short enough that `update` is not a hang.
TIMEOUT = 20

FROZEN, PIPX, PIP = "frozen", "pipx", "pip"


@dataclass(frozen=True)
class Install:
    """How this copy of tacheles got here."""

    kind: str
    executable: str

    @property
    def describes(self) -> str:
        return {
            FROZEN: "a self-contained build",
            PIPX: "a pipx install",
            PIP: "a pip install",
        }.get(self.kind, self.kind)


def detect() -> Install:
    """Which kind of install is running. Asked, not remembered."""
    if getattr(sys, "frozen", False):
        return Install(FROZEN, sys.executable)
    # pipx puts each tool in its own venv under a directory it owns; ordinary pip does not.
    here = str(Path(__file__).resolve()).replace("\\", "/").lower()
    if "/pipx/venvs/" in here or "/pipx/shared/" in here:
        return Install(PIPX, sys.executable)
    return Install(PIP, sys.executable)


def latest_version(url: str = LATEST_URL, timeout: int = TIMEOUT) -> str | None:
    """The newest released version, from the redirect rather than the API.

    Returns None when it cannot be determined — offline, behind a proxy that blocks it, or no
    release yet. `update` then says so instead of guessing.
    """

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise _Redirected(newurl)

    class _Redirected(Exception):
        def __init__(self, location: str):
            self.location = location

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(url, timeout=timeout) as response:
            final = response.geturl()
    except _Redirected as hop:
        final = hop.location
    except (urllib.error.URLError, OSError, ValueError):
        return None
    match = re.search(r"/releases/tag/v?([0-9][0-9A-Za-z.\-+]*)", final or "")
    return match.group(1) if match else None


def _as_numbers(version: str) -> tuple:
    """A comparable key. A pre-release sorts below the release it precedes."""
    head = re.match(r"(\d+(?:\.\d+)*)", version or "")
    numbers = tuple(int(x) for x in head.group(1).split(".")) if head else (0,)
    numbers = numbers + (0,) * (3 - len(numbers))
    suffix = (version or "")[head.end() :] if head else ""
    return (*numbers[:3], 1 if not suffix else 0, suffix)


def is_newer(candidate: str, current: str = __version__) -> bool:
    return _as_numbers(candidate) > _as_numbers(current)


# --------------------------------------------------------------------------- doing it


def _run(argv: list[str], timeout: int = 600) -> tuple[bool, str]:
    try:
        done = subprocess.run(argv, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    output = (done.stdout + done.stderr).decode("utf-8", "replace").strip()
    return done.returncode == 0, output


def upgrade_command(install: Install, version: str) -> list[str]:
    """What to run to get `version`, for this kind of install."""
    archive = f"git+https://github.com/{REPO}@v{version}"
    if install.kind == PIPX:
        return ["pipx", "upgrade", "tacheles"]
    # --user because that is how it is installed on Windows without administrator rights, and pip
    # refuses --user inside a virtualenv, where it is also unnecessary.
    user = [] if sys.prefix != sys.base_prefix else ["--user"]
    return [sys.executable, "-m", "pip", "install", *user, "--upgrade", archive]


def run(check_only: bool = False, restart_after: bool = True) -> int:
    """Update to the newest release. Returns an exit code."""
    install = detect()
    print(f"tacheles {__version__} — {install.describes}")

    newest = latest_version()
    if newest is None:
        print("  could not find out what the newest version is.")
        print("  That is usually the network: tacheles network checks it.")
        return 1
    if not is_newer(newest):
        print(f"  already up to date (newest release is {newest})")
        return 0

    print(f"  {newest} is available")
    if check_only:
        print("  to install it: tacheles update")
        return 0

    if install.kind == FROZEN:
        print("")
        print("  This is a self-contained build, so updating means running the installer again:")
        if os.name == "nt":
            print(f"      irm https://raw.githubusercontent.com/{REPO}/main/install.ps1 | iex")
        else:
            print(
                f"      curl -fsSL https://raw.githubusercontent.com/{REPO}/main/install.sh | bash"
            )
        print("  It keeps your settings, and replaces the build in place.")
        return 0

    argv = upgrade_command(install, newest)
    print(f"  running: {' '.join(argv)}")
    ok, output = _run(argv)
    if not ok:
        print("")
        print(output[-1500:] or "the upgrade produced no output", file=sys.stderr)
        print("", file=sys.stderr)
        print(
            f"tacheles: the upgrade failed. Try it by hand:\n    {' '.join(argv)}", file=sys.stderr
        )
        return 1
    print(f"  installed {newest}")

    # Rewritten, not only written: a shim that points at an interpreter which has moved fails
    # silently, and the hand-written one somebody was given before this command existed is
    # replaced by the canonical one.
    from . import host

    if (shims := host.module("shims")) is not None:
        written, problems = shims.write_shims()
        if written:
            print(f"  refreshed {len(written)} shim(s) in {shims.shim_dir()}")
        for line in problems:
            print(f"  ! {line}", file=sys.stderr)

    if restart_after:
        print("")
        restarted, why = restart()
        print(f"  {why}")
        if not restarted:
            return 0  # the update worked; restarting is a convenience
    return 0


def restart() -> tuple[bool, str]:
    """Stop the background app if it is running, and start it again. (worked, what happened)."""
    from . import host

    agent = host.module("agent")
    if agent is None:
        return False, (
            "there is no background app on Linux: GNOME runs the hotkeys, so nothing to restart"
        )

    from .config import load_config

    cfg = load_config()
    was_running = agent.is_running()
    if was_running and not stop(agent):
        return False, "the running copy would not stop; quit it from its icon and run: tacheles run"
    if not agent.launch(cfg):
        return False, "could not start it again; run: tacheles run"
    return True, ("restarted" if was_running else "started (it was not running)")


def stop(agent, timeout: float = 10.0) -> bool:
    """End the running agent, by its own recorded pid, and wait for the lock to come free."""
    import time

    from .config import data_dir, secure_dir
    from .desktop import instance

    record = instance.read(secure_dir(data_dir()))
    if record is not None and not record.is_me:
        # Only ever our own agent, found through the lock it recorded itself in. Never a process
        # matched by name: "python" on a work machine is a great many things.
        with __import__("contextlib").suppress(OSError, PermissionError, ProcessLookupError):
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(record.pid), "/F"],
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
            else:
                os.kill(record.pid, 15)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not agent.is_running():
            return True
        time.sleep(0.2)
    return not agent.is_running()
