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

import contextlib
import http.client
import logging
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from . import __version__

REPO = "ErikEremenko/tacheles"
LATEST_URL = f"https://github.com/{REPO}/releases/latest"
DOWNLOAD_URL = f"https://github.com/{REPO}/releases/download"
#: Long enough for a slow corporate proxy, short enough that `update` is not a hang.
TIMEOUT = 20

log = logging.getLogger("tacheles.update")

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


def tls_context(cfg=None, *, require_verification: bool = False):
    """An SSL context that trusts what the rest of tacheles trusts.

    A frozen build has no usable default certificate store. PyInstaller bundles the `ssl` module
    but not OpenSSL's compiled-in CA path, so `ssl.create_default_context()` ends up with nothing
    to verify against and every HTTPS request fails with CERTIFICATE_VERIFY_FAILED. This is the
    same gap python.org ships "Install Certificates.command" to close.

    The API path never showed it because httpx verifies against certifi, which is bundled. Only
    this updater used a bare urllib opener, so on a frozen macOS build `tacheles network` was
    entirely green while `tacheles update` could not reach github.com.

    A configured [network] ca_bundle wins: on a machine behind an HTTPS-inspecting proxy that is
    the only bundle that can verify anything, and it is already how the API client is told.
    """
    import ssl

    ca_bundle = ""
    if cfg is not None:
        with contextlib.suppress(Exception):
            from . import network as network_module

            resolved = network_module.settings(cfg)
            if not resolved.verify and not require_verification:
                unverified = ssl._create_unverified_context()  # noqa: SLF001
                return unverified
            ca_bundle = resolved.ca_bundle

    if ca_bundle:
        with contextlib.suppress(OSError, ssl.SSLError):
            return ssl.create_default_context(cafile=ca_bundle)

    context = ssl.create_default_context()
    if _has_authorities(context):
        return context

    # Nothing to verify against, which is the frozen-build case. certifi is a dependency of the
    # openai package, so it is in every install and inside every frozen build.
    bundle = _certifi_bundle()
    if bundle:
        with contextlib.suppress(OSError, ssl.SSLError):
            return ssl.create_default_context(cafile=bundle)
    # Returned anyway rather than raising: the caller reports the verification failure with the
    # remedy attached, which is more use than this function refusing to produce a context.
    log.warning("no certificate authorities are available; HTTPS verification will fail")
    return context


def _has_authorities(context) -> bool:
    """Whether this context can verify anything at all.

    Its own function so a test can replace exactly the question the code asks, rather than having
    to reproduce an SSL context convincingly enough to answer it. The first version of that test
    asked the host instead and passed on Fedora while failing on both CI runners.
    """
    with contextlib.suppress(Exception):
        return int(context.cert_store_stats().get("x509_ca", 0)) > 0
    return True  # unknowable: assume the context is fine rather than override a working store


def _certifi_bundle() -> str:
    """certifi's bundle path, or "" when certifi is not installed."""
    with contextlib.suppress(ImportError, OSError, AttributeError):
        import certifi

        return str(certifi.where())
    return ""


def _proxy_handler(cfg):
    """urllib's proxy handler for a configured proxy, or None to let urllib read the environment.

    github.com is not the API host, so the api_host-based bypass logic in network.client does not
    apply; what matters is only that a machine whose config names a proxy uses it here too.
    """
    if cfg is None:
        return None
    with contextlib.suppress(Exception):
        from . import network as network_module

        resolved = network_module.settings(cfg)
        if resolved.proxy and resolved.proxy_origin == "[network] proxy":
            return urllib.request.ProxyHandler({"http": resolved.proxy, "https": resolved.proxy})
    return None


class _HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise OSError("the release download redirected away from verified HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _release_opener(cfg, *handlers, require_verification: bool = False):
    context = tls_context(cfg, require_verification=require_verification)
    handlers = [*handlers, urllib.request.HTTPSHandler(context=context)]
    if require_verification and not any(
        isinstance(handler, urllib.request.HTTPRedirectHandler) for handler in handlers
    ):
        handlers.append(_HTTPSRedirect())
    if (proxy := _proxy_handler(cfg)) is not None:
        handlers.append(proxy)
    return urllib.request.build_opener(*handlers)


@dataclass(frozen=True)
class Release:
    tag: str

    @property
    def version(self) -> str:
        return self.tag.removeprefix("v")


def latest_release(
    url: str = LATEST_URL,
    timeout: int = TIMEOUT,
    cfg=None,
    reason: list | None = None,
    *,
    require_verification: bool = False,
) -> Release | None:
    """The newest release tag, from the redirect rather than the API.

    Returns None when it cannot be determined — offline, behind a proxy that blocks it, or no
    release yet. When `reason` is given, the failure is appended to it in words the user can act
    on: "could not find out, that is usually the network" is true of a blocked port, an expired
    certificate and a typo alike, and tells nobody which of those to go and fix.
    """

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise _Redirected(newurl)

    class _Redirected(Exception):
        def __init__(self, location: str):
            self.location = location

    opener = _release_opener(cfg, _NoRedirect(), require_verification=require_verification)
    try:
        with opener.open(url, timeout=timeout) as response:
            final = response.geturl()
    except _Redirected as hop:
        final = hop.location
    except Exception as exc:  # noqa: BLE001 - reported, never raised at the caller
        if reason is not None:
            reason.append(_explain(exc))
        return None
    path = unquote(urlsplit(final or "").path)
    match = re.search(r"/releases/tag/(v?[0-9][0-9A-Za-z.\-+]*)\Z", path)
    if match:
        return Release(match.group(1))
    if reason is not None:
        reason.append(f"{url} did not redirect to a release tag (it went to {final!r})")
    return None


def latest_version(
    url: str = LATEST_URL, timeout: int = TIMEOUT, cfg=None, reason: list | None = None
) -> str | None:
    """The version of the newest release, without its tag prefix."""
    release = latest_release(url, timeout, cfg, reason)
    return release.version if release is not None else None


def _explain(exc: BaseException) -> str:
    """The failure in the words the user needs, plus the command that addresses it.

    The innermost exception carries the fact; the outer ones only say a request failed. A
    certificate error in particular is unrecognisable from the outside and has a specific remedy.
    """
    innermost = exc
    while (inner := getattr(innermost, "reason", None)) is not None and isinstance(
        inner, BaseException
    ):
        innermost = inner
    text = str(innermost) or innermost.__class__.__name__
    name = innermost.__class__.__name__

    import ssl

    if isinstance(innermost, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in text:
        return (
            f"the certificate could not be verified ({text}). On a network with an "
            "HTTPS-inspecting proxy, point tacheles at its root certificate:\n"
            "      tacheles network --set-ca /path/to/corporate-root.pem"
        )
    if isinstance(innermost, socket.gaierror):
        return f"the name could not be resolved ({text}). That is DNS rather than a firewall."
    if isinstance(innermost, TimeoutError) or "timed out" in text.lower():
        return (
            "the connection timed out. If this network needs a proxy:\n"
            "      tacheles network --set-proxy http://proxy.example.com:8080"
        )
    if isinstance(innermost, urllib.error.HTTPError):
        return f"the server answered {innermost.code} {innermost.reason}"
    if isinstance(innermost, ConnectionRefusedError):
        return f"the connection was refused ({text})"
    return f"{name}: {text}"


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


def _run(argv: list[str], timeout: int = 600, env=None) -> tuple[bool, str]:
    try:
        done = subprocess.run(argv, capture_output=True, timeout=timeout, check=False, env=env)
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


def _frozen_asset(system: str) -> str:
    if system == "Windows":
        raise OSError("the running executable cannot be replaced safely on Windows")
    if system != "Darwin":
        raise OSError(
            f"in-place updates for self-contained builds are only available on macOS ({system})"
        )
    machine = platform.machine().lower()
    if machine == "arm64":
        return "tacheles-macos-arm64"
    raise OSError(f"the installer has no self-contained release for {system} {machine}")


def _download_asset(opener, tag: str, asset: str, dest: Path) -> None:
    try:
        with (
            opener.open(
                f"{DOWNLOAD_URL}/{quote(tag, safe='')}/{asset}", timeout=TIMEOUT
            ) as response,
            dest.open("wb") as file,
        ):
            shutil.copyfileobj(response, file)
            size = getattr(response, "headers", {}).get("Content-Length")
            if size and file.tell() != int(size):
                raise OSError(f"the download of {asset} ended before the complete file arrived")
    except (http.client.HTTPException, ConnectionError) as exc:
        raise OSError(f"the download of {asset} was interrupted") from exc


def _unpack_bundle(archive: Path, dest: Path) -> None:
    # PyInstaller bundles can contain relative symlinks. Keep their targets inside the bundle,
    # including on Python 3.11 builds that predate tarfile's data filter.
    dest.mkdir()
    options = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle:
            path = dest / member.name
            if Path(member.name).is_absolute() or not path.resolve().is_relative_to(dest):
                raise OSError("the release archive contains a path outside the build directory")
            if member.issym() or member.islnk():
                root = path.parent if member.issym() else dest
                target = Path(member.linkname)
                if target.is_absolute() or not (root / target).resolve().is_relative_to(dest):
                    raise OSError("the release archive contains a link outside the build directory")
            elif not member.isfile() and not member.isdir():
                raise OSError("the release archive contains an unsupported file type")
            bundle.extract(member, dest, set_attrs=False, **options)
            if member.isfile():
                path.chmod(member.mode & 0o755)


def _replace_bundle(staged: Path, app: Path) -> None:
    import ctypes

    rename_swap = 0x00000002  # RENAME_SWAP from the macOS SDK's sys/stdio.h
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(os.fsencode(staged), os.fsencode(app), rename_swap) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def _installer_app(install: Install) -> Path:
    """Find the dedicated app directory and launcher created by install.sh."""
    from .config import data_dir

    exe = Path(install.executable).resolve(strict=True)
    app = data_dir().resolve() / "app"
    launcher = Path.home() / ".local/bin/tacheles"
    if (
        app.is_symlink()
        or exe != app / "tacheles"
        or not exe.is_file()
        or not os.access(exe, os.X_OK)
        or not launcher.is_symlink()
        or launcher.resolve() != exe
    ):
        raise OSError("this build is outside the macOS installer's application layout")

    # Older installs contain only the executable. Folder builds also have the runtime and
    # optionally the bundled licence. Extra entries could be files the user wants to keep.
    extras = {entry.name for entry in app.iterdir()} - {"tacheles"}
    internal = app / "_internal"
    license_file = app / "LICENSE"
    if extras and (
        extras - {"_internal", "LICENSE"}
        or internal.is_symlink()
        or not internal.is_dir()
        or ("LICENSE" in extras and (license_file.is_symlink() or not license_file.is_file()))
    ):
        raise OSError("the application directory does not match the macOS installer layout")
    return app


def _install_frozen(
    install: Install, system: str, release: Release, cfg, restart_after: bool
) -> bool:
    asset = _frozen_asset(system)

    import fcntl

    from .macos import agent

    app = _installer_app(install)
    # Keep staging on the target filesystem, and lock a directory that survives the swap.
    parent = app.parent
    lock = os.open(parent, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        staging = Path(tempfile.mkdtemp(prefix=".tacheles-update-", dir=parent))
        try:
            candidate = _stage_frozen(asset, staging, release, cfg)
            _installer_app(install)
            if agent.is_running() and (not restart_after or not stop(agent)):
                return False
            # Keep a launch or a launchd restart from claiming the agent during the exchange.
            with agent.lock_path().open("a+") as agent_lock:
                try:
                    fcntl.flock(agent_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return False
                _replace_bundle(candidate, app)
            return True
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    finally:
        os.close(lock)


def _stage_frozen(asset: str, staging: Path, release: Release, cfg) -> Path:
    opener = _release_opener(cfg, require_verification=True)
    archive = staging / "release.tar.gz"
    candidate = staging / "app"
    try:
        _download_asset(opener, release.tag, f"{asset}.tar.gz", archive)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        # Older macOS releases used one executable under this name, as in install.sh.
        candidate.mkdir()
        _download_asset(opener, release.tag, asset, candidate / "tacheles")
    else:
        _unpack_bundle(archive, candidate)
    binary = candidate / "tacheles"
    if binary.is_symlink() or not binary.is_file() or binary.stat().st_size == 0:
        raise OSError("the release did not contain a tacheles executable")
    binary.chmod(0o755)
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    worked, reported = _run([str(binary), "--version"], timeout=TIMEOUT, env=env)
    if not worked or reported != f"tacheles {release.version}":
        raise OSError(
            f"the staged executable did not report the expected version {release.version}"
        )
    return candidate


def _update_frozen(install: Install, release: Release, restart_after: bool, cfg) -> int:
    system = platform.system()
    try:
        installed = _install_frozen(install, system, release, cfg, restart_after)
    except (OSError, tarfile.TarError, zlib.error, EOFError, RuntimeError, ValueError) as exc:
        print(f"\n  Could not replace the build in place: {_explain(exc)}")
        print("  Run the installer again to update and keep your settings:")
        if system == "Windows":
            print(f"      irm https://raw.githubusercontent.com/{REPO}/main/install.ps1 | iex")
        else:
            print(
                f"      curl -fsSL https://raw.githubusercontent.com/{REPO}/main/install.sh | bash"
            )
        return 0

    if not installed:
        print("  Update deferred. Quit tacheles from its menu-bar icon, then rerun the update.")
        return 1

    print(f"  installed {release.version}")
    if restart_after:
        argv = [install.executable]
        if cfg is not None and cfg.source_path:
            argv += ["--config", str(cfg.source_path.absolute())]
        # Start from the new runtime instead of importing from a bundle that just moved.
        env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
        worked, detail = _run([*argv, "restart"], timeout=30, env=env)
        print(
            f"\n  {detail or ('restarted' if worked else 'could not restart; run: tacheles restart')}"
        )
    return 0


def run(check_only: bool = False, restart_after: bool = True, cfg=None) -> int:
    """Update to the newest release. Returns an exit code.

    `cfg` is optional so that nothing which already calls run() has to change, but it is what
    carries the proxy and certificate settings: without it this falls back to certifi and the
    environment, which is right for an ordinary machine and not enough for a managed one.
    """
    install = detect()
    print(f"tacheles {__version__} — {install.describes}")

    why: list[str] = []
    release = latest_release(
        cfg=cfg, reason=why, require_verification=install.kind == FROZEN and not check_only
    )
    if release is None:
        print("  could not find out what the newest version is:")
        for line in why or ["no reason was reported"]:
            print(f"    {line}")
        print("  `tacheles network --guide` lists the network settings and what each is for.")
        return 1
    newest = release.version
    if not is_newer(newest):
        print(f"  already up to date (newest release is {newest})")
        return 0

    print(f"  {newest} is available")
    if check_only:
        print("  to install it: tacheles update")
        return 0

    if install.kind == FROZEN:
        return _update_frozen(install, release, restart_after, cfg)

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


def restart(cfg=None) -> tuple[bool, str]:
    """Stop the background app if it is running, and start it again. (worked, what happened)."""
    from . import host

    agent = host.module("agent")
    if agent is None:
        return False, (
            "there is no background app on Linux: GNOME runs the hotkeys, so nothing to restart"
        )

    from .config import load_config

    if cfg is None:
        cfg = load_config()
    if cfg.source_path is not None:
        cfg = replace(cfg, source_path=cfg.source_path.absolute())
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
