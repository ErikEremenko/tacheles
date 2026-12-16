"""Manage the optional mlx-audio server in the user's launchd GUI domain."""

from __future__ import annotations

import errno
import http.client
import plistlib
import re
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from . import launchd

LABEL = f"{launchd.LABEL}.mlx-audio"
HOST = "127.0.0.1"
DEFAULT_PORT = 8000

# The LaunchAgent runs in the mlx-audio venv, where tacheles may not be importable.
_SERVER_STARTUP = """\
import os

from mlx_audio import server

origin = os.environ["MLX_AUDIO_ALLOWED_ORIGINS"].encode("ascii")
host = origin.removeprefix(b"http://")


class OriginGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = scope["headers"]
            hosts = [value for name, value in headers if name == b"host"]
            origins = [value for name, value in headers if name == b"origin"]
            sites = [value for name, value in headers if name == b"sec-fetch-site"]
            if hosts != [host] or (origins and origins != [origin]) or (
                sites and sites not in ([b"same-origin"], [b"none"])
            ):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await send({"type": "http.response.start", "status": 403, "headers": []})
                    await send({"type": "http.response.body", "body": b""})
                return
        await self.app(scope, receive, send)


# The upstream entry point serves this imported app with one Uvicorn worker.
server.app.add_middleware(OriginGuard)
server.main()
"""


class ServerError(RuntimeError):
    pass


def plist_path() -> Path:
    return launchd.plist_path().with_name(f"{LABEL}.plist")


@contextmanager
def operation(*, shared: bool = False):
    try:
        import fcntl
    except ImportError:
        raise ServerError("The tacheles mlx-audio LaunchAgent requires macOS.") from None

    # Lock the per-user LaunchAgent across data directories. Uninstall leaves the inode in place.
    path = plist_path().with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(lock, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ServerError(
                "A tacheles local command is changing the server. Retry once it finishes."
            ) from None
        yield


def python(root: Path) -> Path:
    return root / "venv" / "bin" / "python"


def base_url(port: int) -> str:
    return f"http://{HOST}:{port}/v1"


def plist(root: Path, port: int) -> dict:
    origin = f"http://{HOST}:{port}"
    return {
        "Label": LABEL,
        "ProgramArguments": [
            str(python(root)),
            "-c",
            _SERVER_STARTUP,
            "--host",
            HOST,
            "--port",
            str(port),
            "--log-dir",
            str(root / "logs"),
            "--allowed-origins",
            origin,
        ],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {
            "HF_HOME": str(root / "hub"),
            "HF_HUB_CACHE": str(root / "hub" / "hub"),
            "HF_HUB_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "PYTHONNOUSERSITE": "1",
            "TMPDIR": str(root / "tmp"),
            "MLX_AUDIO_ALLOWED_ORIGINS": origin,
        },
        # mlx-audio 0.6.12 also writes WAVs directly under /tmp, bypassing TMPDIR.
        "Umask": 0o077,
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": str(root / "logs" / "stdout.log"),
        "StandardErrorPath": str(root / "logs" / "stderr.log"),
    }


def installed_port(root: Path | None = None, *, allow_legacy: bool = False) -> int | None:
    try:
        job = plistlib.loads(plist_path().read_bytes())
    except FileNotFoundError:
        return None
    except plistlib.InvalidFileException:
        raise ServerError("The mlx-audio LaunchAgent plist is unreadable.") from None
    try:
        args = job["ProgramArguments"]
        port = int(args[args.index("--port") + 1])
        if job["Label"] == LABEL and args[args.index("--host") + 1] == HOST and 1 <= port <= 65535:
            if root is not None:
                current = plist(root, port)["ProgramArguments"]
                legacy = [current[0], "-m", "mlx_audio.server", *current[3:]]
                if args == legacy:
                    if not allow_legacy:
                        raise ServerError(
                            "Run `tacheles local install` to update the mlx-audio LaunchAgent."
                        )
                elif args != current:
                    raise ServerError(
                        "The mlx-audio LaunchAgent does not match the selected install root. "
                        "Check the managed config or XDG_DATA_HOME."
                    )
            return port
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        pass
    raise ServerError("The mlx-audio LaunchAgent has invalid program arguments.")


def target(label: str = LABEL) -> str:
    return f"{launchd._domain()}/{label}"


def job_state() -> tuple[bool, int | None]:
    loaded, detail = launchd._launchctl("print", target())
    match = re.search(r"^\s*pid = (\d+)\s*$", detail, re.M) if loaded else None
    return loaded, int(match[1]) if match else None


def _socket_info(pid: int, port: int, state: str, fields: str) -> list[str]:
    try:
        result = subprocess.run(
            [
                "/usr/sbin/lsof",
                "-a",
                "-nP",
                "-p",
                str(pid),
                f"-iTCP@{HOST}:{port}",
                f"-sTCP:{state}",
                fields,
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return result.stdout.splitlines() if result.returncode == 0 else []


def _listens(pid: int, port: int) -> bool:
    return str(pid) in _socket_info(pid, port, "LISTEN", "-t")


def _ready(port: int, pid: int) -> bool:
    if not _listens(pid, port):
        return False
    conn = http.client.HTTPConnection(HOST, port, timeout=1)
    try:
        conn.request("GET", "/v1/models")
        return conn.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def verify_listener(root: Path, url: str) -> int:
    try:
        port = installed_port(root)
        if port is not None and url == base_url(port):
            _, pid = job_state()
            if pid and _ready(port, pid):
                return pid
    except (OSError, ServerError) as exc:
        raise _unverified() from exc
    raise _unverified()


def verify_connection(pid: int, port: int, client: tuple[str, int]) -> None:
    # A different process can take the port after the health check. Match the
    # accepted end of this exact TCP connection before writing the request.
    endpoint = f"n{HOST}:{port}->{client[0]}:{client[1]}"
    for _ in range(3):
        if endpoint in _socket_info(pid, port, "ESTABLISHED", "-Fn"):
            return
        time.sleep(0.025)  # Give the server time to accept the socket.
    raise _unverified()


def _unverified() -> ServerError:
    return ServerError(
        "Could not verify the tacheles mlx-audio server. Run `tacheles local start` "
        "and check `tacheles local status` before retrying."
    )


def _verify_origins(port: int, pid: int) -> None:
    allowed = f"http://{HOST}:{port}"
    untrusted = "https://example.invalid"
    for method, origin, status, expected_origin in (
        ("OPTIONS", allowed, 200, allowed),
        ("OPTIONS", untrusted, 400, None),
        ("POST", untrusted, 403, None),
    ):
        conn = http.client.HTTPConnection(HOST, port, timeout=2)
        try:
            conn.connect()
            verify_connection(pid, port, conn.sock.getsockname())
            headers = {"Origin": origin}
            if method == "OPTIONS":
                headers["Access-Control-Request-Method"] = "POST"
            conn.request(method, "/v1/audio/transcriptions", headers=headers)
            response = conn.getresponse()
            if (
                response.status == status
                and response.getheader("Access-Control-Allow-Origin") == expected_origin
            ):
                continue
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        raise ServerError("The running mlx-audio server did not enforce the configured origins.")


def wait_ready(port: int, timeout: float = 30) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _, pid = job_state()
        if pid and _ready(port, pid):
            return pid
        time.sleep(0.25)
    raise ServerError(f"mlx-audio did not become ready at {base_url(port)}. Check the server logs.")


def choose_port() -> int:
    previous = installed_port()
    if previous is not None:
        _, pid = job_state()
        if pid and _listens(pid, previous):
            return previous
    port = previous or DEFAULT_PORT
    for candidate in range(port, 65536):
        with socket.socket() as sock:
            try:
                sock.bind((HOST, candidate))
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
            else:
                return candidate
    raise ServerError(f"No available loopback port at or above {port}.")


def start(port: int) -> int:
    if not job_state()[0]:
        ok, _ = launchd._launchctl("bootstrap", launchd._domain(), str(plist_path()))
        if not ok:
            raise ServerError(
                "Could not load the mlx-audio LaunchAgent. Run from a logged-in Mac session."
            )
    return wait_ready(port)


def stop() -> None:
    if job_state()[0]:
        ok, _ = launchd._launchctl("bootout", target())
        if not ok and job_state()[0]:
            raise ServerError("Could not unload the mlx-audio LaunchAgent.")


def restart(port: int) -> int:
    stop()
    return start(port)


def uninstall() -> None:
    stop()
    plist_path().unlink(missing_ok=True)


def _write_plist(path: Path, contents: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_bytes(contents)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def install(root: Path, port: int):
    """Keep the replacement provisional until its caller finishes activation checks."""
    path = plist_path()
    spec = plistlib.dumps(plist(root, port))
    path.parent.mkdir(parents=True, exist_ok=True)
    (root / "logs").mkdir(exist_ok=True)
    tmp = root / "tmp"
    if tmp.is_symlink():
        raise ServerError("The mlx-audio temporary directory must be a private directory.")
    tmp.mkdir(mode=0o700, exist_ok=True)
    tmp.chmod(0o700)
    previous = path.read_bytes() if path.exists() else None
    was_loaded, _ = job_state()
    stop()
    try:
        if previous != spec:
            _write_plist(path, spec)
        pid = start(port)
        _verify_origins(port, pid)
        yield
    except BaseException as exc:
        stop()
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            if previous != spec:
                _write_plist(path, previous)
            if was_loaded:
                ok, _ = launchd._launchctl("bootstrap", launchd._domain(), str(path))
                if not ok:
                    raise ServerError(
                        "Could not restore the previous mlx-audio LaunchAgent."
                    ) from exc
        raise
