"""A local channel so `tacheles toggle` can reach the running background app.

On Linux there is no background app: a GNOME shortcut runs `tacheles toggle` once per press, each
press is its own process, and the recording lives in a state file between them. On Windows and
macOS one `tacheles run` owns the keyboard hook, the microphone and the icon, so a second process
asking to toggle had nothing it could do and said so. That made four commands platform-specific for
a reason the user has no interest in: a script or a Stream Deck button that works on one machine
failed on another.

This is the channel that closes it. Deliberately:

* **Local transports only** -- a unix socket on macOS, a named pipe on Windows. Not a loopback TCP
  port, because nothing here needs a network: the two processes are on the same machine and the same
  account. A listening port would be reachable by every other process on the host, would need its
  own authentication against that, and could collide with something else on the number chosen. A
  socket in the user's own runtime directory and a per-user pipe have none of those properties.
* **A shared token**, read from a file only the user can read. A named pipe is reachable by other
  accounts on the machine unless its ACL says otherwise, and the answer to "could another user on
  this laptop start a recording" has to be no, not "probably not". The token makes that true on
  both transports without either having to be clever.
* **No instruction that is not one of four verbs.** The agent executes what it was already built to
  do when a hotkey fires. Nothing here can name a file, a command or a path.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import socket
import stat
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..config import runtime_dir, secure_dir, write_private

log = logging.getLogger("tacheles.control")

#: The only instructions that exist. A request naming anything else is refused unread.
ACTIONS = ("toggle", "start", "stop", "cancel", "status")

#: Long enough that guessing is not a strategy, short enough to sit on one line.
TOKEN_BYTES = 32

TIMEOUT_S = 30.0


class ControlError(Exception):
    """The agent could not be reached, or refused."""


@dataclass
class Request:
    action: str
    profile: str | None = None

    def encode(self, token: str) -> bytes:
        return json.dumps({"token": token, "action": self.action, "profile": self.profile}).encode()


@dataclass
class Reply:
    ok: bool
    detail: str = ""
    text: str = ""
    state: str = ""

    @classmethod
    def decode(cls, raw: bytes) -> Reply:
        data = json.loads(raw.decode("utf-8", "replace") or "{}")
        return cls(
            ok=bool(data.get("ok")),
            detail=str(data.get("detail") or ""),
            text=str(data.get("text") or ""),
            state=str(data.get("state") or ""),
        )

    def encode(self) -> bytes:
        return json.dumps(
            {"ok": self.ok, "detail": self.detail, "text": self.text, "state": self.state}
        ).encode()


# --------------------------------------------------------------------------- the token


def token_path() -> Path:
    return secure_dir(runtime_dir()) / "control.token"


def issue_token() -> str:
    """A fresh token for this agent, written where only this user can read it."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    write_private(token_path(), token)
    return token


def read_token() -> str:
    try:
        return token_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def token_is_private() -> tuple[bool, str]:
    r"""Whether the token file is really readable only by this user, asked the way each OS answers.

    Worth a function rather than an assumption. On Windows the POSIX mode bits Python reports are
    fiction -- `stat()` says 0666 for a file no other account can touch -- so a test asserting the
    mode there proves nothing, and skipping it proves nothing either. What protects the file on
    Windows is its location: %TEMP% is `%LOCALAPPDATA%\Temp`, inside the user's own profile, whose
    inherited ACL grants that user and the administrators and nobody else.

    Returns (private, how_it_was_established) so a caller can report which of the two it got.
    """
    path = token_path()
    if not path.exists():
        return False, "there is no token file"

    if os.name != "nt":
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            return False, f"mode {mode:o} lets others read it"
        return True, f"mode {mode:o}"

    # Asked of Windows, not inferred from the location. "It is inside the profile, whose inherited
    # ACL is correct" is almost certainly true and is still reasoning; this is the one file where
    # the difference is worth the Win32 call, because it is what stands between another account on
    # the machine and starting a recording.
    from ..windows import acl

    return acl.only_the_user_can_reach(path)


def forget_token() -> None:
    with contextlib.suppress(OSError):
        token_path().unlink()


# --------------------------------------------------------------------------- where it listens


#: What a unix socket path may measure. The kernel keeps it in a fixed `sun_path` -- 108 bytes on
#: Linux, 104 on macOS -- so the shorter limit applies everywhere, less a little room for the NUL
#: and for "control.sock" itself.
MAX_SOCKET_PATH = 96


def socket_path() -> Path:
    """Where the agent listens, which has to be somewhere short enough to bind.

    A unix socket path is not a filesystem path with a generous limit; it is bytes in a fixed-size
    struct. `XDG_RUNTIME_DIR` is short, but macOS has no such thing and falls back to a private
    directory under the system temporary one -- which on a Mac is `/var/folders/xx/<24 opaque
    characters>/T/...` and on a CI runner overflowed outright. A user with a long home directory or
    a redirected TMPDIR would have hit exactly the same wall, with the channel simply never opening.

    So the usual place is used when it fits, and a short private directory when it does not.
    """
    preferred = secure_dir(runtime_dir()) / "control.sock"
    if len(str(preferred).encode("utf-8")) <= MAX_SOCKET_PATH:
        return preferred
    return _short_dir() / "c.sock"


def _short_dir() -> Path:
    """A short directory of this user's own, for when the usual one is too long to bind in.

    Checked rather than trusted. `/tmp` is shared, so another account could have left a directory
    or a symlink at this name first, and binding a socket inside somebody else's directory would
    hand them every instruction that goes through it. If it is not ours, not a real directory, or
    readable by anyone else, this raises instead of using it.
    """
    base = Path(tempfile.gettempdir()) / f"tacheles-{os.getuid()}"
    base.mkdir(mode=0o700, exist_ok=True)
    info = base.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise ControlError(f"{base} is a symbolic link; refusing to use it")
    if not stat.S_ISDIR(info.st_mode):
        raise ControlError(f"{base} is not a directory")
    if info.st_uid != os.getuid():
        raise ControlError(f"{base} belongs to another user; refusing to use it")
    if stat.S_IMODE(info.st_mode) & (stat.S_IRWXG | stat.S_IRWXO):
        # Tightened rather than refused: a stale directory from an older version is ours to fix.
        base.chmod(0o700)
    return base


def pipe_name() -> str:
    """One pipe per user, because the path is the whole namespace on Windows.

    Two accounts signed in at once would otherwise fight over the same name, and the second
    `tacheles run` would fail to listen for a reason nobody could guess from the message.
    """
    who = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    safe = "".join(ch for ch in who if ch.isalnum() or ch in "-_") or "user"
    return rf"\\.\pipe\tacheles-{safe}"


# --------------------------------------------------------------------------- client


def request(action: str, profile: str | None = None, timeout: float = TIMEOUT_S) -> Reply:
    """Ask the running agent to do one thing. Raises ControlError when it cannot be reached."""
    if action not in ACTIONS:
        raise ControlError(f"{action!r} is not something the background app can be asked to do")
    token = read_token()
    if not token:
        raise ControlError("the background app is not running (no control token)")
    payload = Request(action, profile).encode(token)

    if os.name == "nt":
        return _request_pipe(payload, timeout)
    return _request_unix(payload, timeout)


def _request_unix(payload: bytes, timeout: float) -> Reply:
    path = socket_path()
    if not path.exists():
        raise ControlError("the background app is not running (no control socket)")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect(str(path))
            client.sendall(payload + b"\n")
            # No half-close. The request is newline-terminated and the server reads a line, so
            # shutting down the write side signals nothing the framing does not -- and on macOS it
            # raises ENOTCONN when the server has already answered and closed, which made this an
            # intermittent "Socket is not connected" on the Mac runner rather than a dependable
            # failure.
            return Reply.decode(_read_all(client))
    except (OSError, json.JSONDecodeError) as exc:
        raise ControlError(f"the background app did not answer: {exc}") from exc


def _request_pipe(payload: bytes, timeout: float) -> Reply:
    name = pipe_name()
    try:
        # A named pipe opened as a file is the documented client side; only the server needs the
        # Win32 calls. Binary, because the protocol is bytes and text mode would translate newlines.
        with open(name, "r+b", buffering=0) as pipe:
            pipe.write(payload + b"\n")
            pipe.flush()
            return Reply.decode(pipe.readline())
    except OSError as exc:
        raise ControlError(f"the background app did not answer: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ControlError(f"the background app sent something unreadable: {exc}") from exc


def _read_all(client: socket.socket) -> bytes:
    chunks = []
    while chunk := client.recv(65536):
        chunks.append(chunk)
    return b"".join(chunks)


# --------------------------------------------------------------------------- server


class Server:
    """Listens for instructions and hands each to `handler(action, profile) -> Reply`.

    Runs on its own thread. The handler does the same work a hotkey press does, which is why it is
    given the agent's own method rather than anything new.
    """

    def __init__(self, handler: Callable[[str, str | None], Reply]) -> None:
        self.handler = handler
        self.token = ""
        #: Why start() returned False, for whoever has to tell the user.
        self.error = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._listener: socket.socket | None = None
        self._first_pipe = None

    def start(self) -> bool:
        """Begin listening. False when the channel could not be opened, which is not fatal:
        hotkeys and the menu still work, so this must never stop the agent starting."""
        try:
            self.token = issue_token()
            if os.name == "nt":
                # Created here, not inside the thread. It used to be made in the loop, so start()
                # returned True before anything was listening and a name already taken by another
                # process was reported as a working channel -- the same silent success this whole
                # class of bug keeps taking. The first instance is handed to the thread, which both
                # proves the name is usable and avoids racing somebody else for it.
                self._first_pipe = self._create_pipe()
                self._thread = threading.Thread(
                    target=self._serve_pipe, name="tacheles-control", daemon=True
                )
            else:
                self._open_unix()
                self._thread = threading.Thread(
                    target=self._serve_unix, name="tacheles-control", daemon=True
                )
            self._thread.start()
            return True
        except Exception as exc:  # noqa: BLE001 - reported, never raised into the agent's startup
            # Said out loud, not merely logged at exception level: a channel that silently fails to
            # open is a `tacheles toggle` that mysteriously refuses, with nothing to go on. The
            # agent still starts -- hotkeys and the menu do not depend on this.
            self.error = f"{type(exc).__name__}: {exc}"
            log.exception("the control channel could not be opened (%s)", self.error)
            forget_token()
            return False

    def _open_unix(self) -> None:
        path = socket_path()
        # A socket left behind by a crash would refuse to bind. Removing it is safe because the
        # instance lock has already been taken: no other agent of this user is running.
        with contextlib.suppress(OSError):
            path.unlink()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(path))
        with contextlib.suppress(OSError):
            path.chmod(0o600)
        listener.listen(4)
        listener.settimeout(0.5)
        self._listener = listener

    def _serve_unix(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                if not self._stop.is_set():
                    log.exception("the control socket failed")
                return
            with conn, contextlib.suppress(Exception):
                conn.settimeout(TIMEOUT_S)
                conn.sendall(self._answer(_read_line(conn)).encode() + b"\n")

    def _create_pipe(self):
        """One instance of the named pipe, or an OSError saying why not.

        Called by start() for the first instance so a refusal is reported rather than discovered
        later by a user whose `tacheles toggle` does nothing.
        """
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.CreateNamedPipeW(
            pipe_name(),
            0x00000003,  # PIPE_ACCESS_DUPLEX
            0x00000000,  # PIPE_TYPE_BYTE | PIPE_WAIT
            4,  # a small backlog; instructions are rare and quick
            65536,
            65536,
            0,
            None,
        )
        if handle in (-1, 0xFFFFFFFFFFFFFFFF, 0):
            code = ctypes.get_last_error()
            # 231 is ERROR_PIPE_BUSY: every instance is taken, which means another agent is up.
            detail = "another tacheles already owns it" if code == 231 else f"error {code}"
            raise OSError(f"the named pipe {pipe_name()} could not be created: {detail}")
        return handle

    def _serve_pipe(self) -> None:
        import ctypes
        import ctypes.wintypes as wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        first, self._first_pipe = self._first_pipe, None
        while not self._stop.is_set():
            if first is not None:
                handle, first = first, None
            else:
                try:
                    handle = self._create_pipe()
                except OSError:
                    log.exception("the control pipe could not be recreated")
                    return
            try:
                connected = kernel32.ConnectNamedPipe(wintypes.HANDLE(handle), None)
                # ERROR_PIPE_CONNECTED means a client arrived first, which is a success.
                if not connected and ctypes.get_last_error() not in (535, 0):
                    continue
                if self._stop.is_set():
                    return
                written = wintypes.DWORD(0)
                read = wintypes.DWORD(0)
                buffer = ctypes.create_string_buffer(65536)
                kernel32.ReadFile(
                    wintypes.HANDLE(handle),
                    buffer,
                    65536,
                    ctypes.byref(read),
                    None,
                )
                answer = self._answer(buffer.raw[: read.value]).encode() + b"\n"
                kernel32.WriteFile(
                    wintypes.HANDLE(handle),
                    answer,
                    len(answer),
                    ctypes.byref(written),
                    None,
                )
                kernel32.FlushFileBuffers(wintypes.HANDLE(handle))
            except Exception:  # noqa: BLE001 - one bad instruction must not end the channel
                log.exception("a control instruction failed")
            finally:
                with contextlib.suppress(Exception):
                    kernel32.DisconnectNamedPipe(wintypes.HANDLE(handle))
                    kernel32.CloseHandle(wintypes.HANDLE(handle))

    def _answer(self, raw: bytes) -> Reply:
        """Validate, then hand to the agent. Everything that can be refused is refused here."""
        try:
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
        except json.JSONDecodeError:
            return Reply(False, "that was not a readable instruction")
        if not isinstance(data, dict):
            return Reply(False, "that was not a readable instruction")
        # compare_digest, so a wrong token cannot be found one character at a time.
        if not secrets.compare_digest(str(data.get("token") or ""), self.token):
            log.warning("a control instruction arrived with the wrong token")
            return Reply(False, "that instruction was not from this user")
        action = str(data.get("action") or "")
        if action not in ACTIONS:
            return Reply(False, f"{action!r} is not something that can be asked")
        profile = data.get("profile")
        profile = str(profile) if profile else None
        try:
            return self.handler(action, profile)
        except Exception as exc:  # noqa: BLE001 - the caller gets the message, not a dead agent
            log.exception("control instruction %s failed", action)
            return Reply(False, str(exc))

    def stop(self) -> None:
        self._stop.set()
        if self._listener is not None:
            with contextlib.suppress(OSError):
                self._listener.close()
            self._listener = None
        with contextlib.suppress(OSError):
            socket_path().unlink()
        forget_token()


def _read_line(conn: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while b"\n" not in b"".join(chunks[-1:]) and len(b"".join(chunks)) < 1_048_576:
        chunk = conn.recv(65536)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


# --------------------------------------------------------------------------- doing the work


def perform(action: str, profile: str | None, make_session, on_recording=None) -> Reply:
    """Carry out one instruction against the agent's own session.

    Shared by both agents because none of it is platform-specific: `Session` is the same class on
    every platform, and the whole point of this change is that the four commands mean the same
    thing everywhere. `on_recording` lets an agent arm its auto-stop exactly as a hotkey press
    does, so an instruction that arrives this way is not a second-class recording.
    """
    from .. import session as session_module

    if action == "status":
        state = session_module.read_state()
        return Reply(True, detail=state.state, state=state.state)

    agent_session = make_session()

    if action == "cancel":
        cancelled = agent_session.cancel()
        return Reply(True, detail="cancelled" if cancelled else "nothing to cancel")

    try:
        if action == "start":
            started = agent_session.start(profile)
            if on_recording is not None:
                on_recording()
            return Reply(True, detail=f"recording (profile: {started.profile})", state="recording")
        if action == "stop":
            result, delivery = agent_session.stop(profile)
            return Reply(True, detail=delivery.detail, text=result.text, state="idle")
        # toggle: whichever half comes next, which is what the hotkey does.
        outcome = agent_session.toggle(profile)
        if outcome is None:
            if on_recording is not None:
                on_recording()
            return Reply(True, detail="recording", state="recording")
        result, delivery = outcome
        return Reply(True, detail=delivery.detail, text=result.text, state="idle")
    except Exception as exc:  # noqa: BLE001 - the asking process is told; the agent lives on
        return Reply(False, detail=str(exc))
