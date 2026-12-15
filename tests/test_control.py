"""The local channel that lets `tacheles toggle` reach the running background app.

On Linux a GNOME shortcut runs `tacheles toggle` once per press, so each press is its own process.
On Windows and macOS one `tacheles run` owns the hook, the microphone and the icon, and these four
commands refused outright -- which made them platform-specific for a reason no user cares about: a
script or a Stream Deck button that worked on one machine failed on another.

The unix transport is exercised here for real, on a real socket, because this suite runs on Linux.
The named pipe can only be driven on Windows, so the Windows job runs the same round-trip tests.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import threading

import pytest

from tacheles.desktop import control


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(control, "runtime_dir", lambda: tmp_path)
    return tmp_path


# --------------------------------------------------------------------------- the token


def test_the_token_is_written_where_only_this_user_can_read_it(runtime):
    """A named pipe is reachable by other accounts on the machine unless its ACL says otherwise, so
    "could another user on this laptop start a recording" has to answer no.

    Asked through `token_is_private`, which knows how each OS answers. The first version of this
    test read the POSIX mode and failed on Windows with "mode 666 lets others read the token" --
    where `stat()` reports 0666 for a file no other account can touch, because those bits are
    fiction there. Skipping it on Windows would have proved nothing either; the question is real on
    both and simply has two different answers.
    """
    token = control.issue_token()
    assert len(token) > 32
    private, how = control.token_is_private()
    assert private, how


def test_a_world_readable_token_is_reported_as_such(runtime):
    """The check has to be able to fail, or it is decoration."""
    control.issue_token()
    if os.name == "nt":
        pytest.skip("POSIX modes are not what protects the file on Windows")
    control.token_path().chmod(0o644)
    private, how = control.token_is_private()
    assert not private
    assert "lets others read it" in how


def test_a_missing_token_is_not_called_private(runtime):
    control.forget_token()
    private, how = control.token_is_private()
    assert not private
    assert "no token" in how


def test_a_fresh_token_each_time(runtime):
    assert control.issue_token() != control.issue_token()


def test_no_token_means_the_app_is_not_running(runtime):
    control.forget_token()
    with pytest.raises(control.ControlError, match="not running"):
        control.request("toggle")


# --------------------------------------------------------------------------- what may be asked


def test_only_the_four_verbs_and_status_exist():
    assert set(control.ACTIONS) == {"toggle", "start", "stop", "cancel", "status"}


def test_an_unknown_action_never_leaves_the_client(runtime):
    """Refused before it is sent, so nothing can name a file, a command or a path."""
    control.issue_token()
    with pytest.raises(control.ControlError, match="not something"):
        control.request("rm -rf /")


# --------------------------------------------------------------------------- a real round trip


@pytest.fixture
def server(runtime):
    """A real unix socket with a recording handler."""
    seen: list[tuple[str, str | None]] = []

    def handler(action, profile):
        seen.append((action, profile))
        if action == "stop":
            return control.Reply(True, detail="pasted with cmd+v", text="hello there", state="idle")
        return control.Reply(True, detail=action, state="recording")

    srv = control.Server(handler)
    assert srv.start(), "the control channel did not open"
    srv.seen = seen
    yield srv
    srv.stop()


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport; Windows uses a named pipe")
def test_an_instruction_reaches_the_handler(server):
    reply = control.request("toggle")
    assert reply.ok
    assert server.seen == [("toggle", None)]


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_a_profile_is_carried_through(server):
    control.request("start", "coding")
    assert server.seen == [("start", "coding")]


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_the_transcript_comes_back(server):
    """Parity means `tacheles stop` prints the text, as it does on Linux."""
    reply = control.request("stop")
    assert reply.text == "hello there"
    assert reply.detail == "pasted with cmd+v"


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_the_socket_is_not_readable_by_others(server):
    mode = stat.S_IMODE(control.socket_path().stat().st_mode)
    assert mode & (stat.S_IRWXG | stat.S_IRWXO) == 0, f"mode {mode:o}"


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_a_wrong_token_is_refused(server, runtime):
    """The check that makes the answer to "another user" a no."""
    raw = json.dumps({"token": "not-the-token", "action": "toggle"}).encode()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(str(control.socket_path()))
        client.sendall(raw + b"\n")
        client.shutdown(socket.SHUT_WR)
        reply = control.Reply.decode(client.recv(65536))
    assert not reply.ok
    assert "not from this user" in reply.detail
    assert server.seen == [], "the handler ran on an unauthenticated instruction"


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_rubbish_is_refused_without_killing_the_channel(server):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(str(control.socket_path()))
        client.sendall(b"not json at all\n")
        client.shutdown(socket.SHUT_WR)
        assert not control.Reply.decode(client.recv(65536)).ok
    # Still serving afterwards, which is the part that matters.
    assert control.request("toggle").ok


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_an_unknown_action_is_refused_by_the_server_too(server):
    """The client refuses first, but the server cannot rely on the client."""
    raw = json.dumps({"token": control.read_token(), "action": "explode"}).encode()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(str(control.socket_path()))
        client.sendall(raw + b"\n")
        client.shutdown(socket.SHUT_WR)
        reply = control.Reply.decode(client.recv(65536))
    assert not reply.ok
    assert server.seen == []


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_a_handler_that_raises_answers_instead_of_dying(runtime):
    def explode(_action, _profile):
        raise RuntimeError("the microphone is on fire")

    srv = control.Server(explode)
    assert srv.start()
    try:
        reply = control.request("toggle")
        assert not reply.ok
        assert "on fire" in reply.detail
        assert control.request("cancel").ok is False, "still answering, which is the point"
    finally:
        srv.stop()


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_stopping_removes_the_socket_and_the_token(runtime):
    srv = control.Server(lambda a, p: control.Reply(True))
    srv.start()
    assert control.socket_path().exists()
    srv.stop()
    assert not control.socket_path().exists()
    assert not control.token_path().exists(), "a token outliving its app is a token for nothing"


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_a_socket_left_by_a_crash_does_not_block_the_next_start(runtime):
    """Safe because the instance lock is already held: no other agent of this user is running."""
    control.socket_path().write_text("stale", encoding="utf-8")
    srv = control.Server(lambda a, p: control.Reply(True))
    assert srv.start()
    srv.stop()


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_several_instructions_in_a_row(server):
    for _ in range(5):
        assert control.request("toggle").ok
    assert len(server.seen) == 5


# --------------------------------------------------------------------------- doing the work


class FakeSession:
    def __init__(self, recording: bool = False) -> None:
        self.recording = recording
        self.calls: list[str] = []

    def start(self, profile=None):
        self.calls.append(f"start:{profile}")
        self.recording = True
        return type("State", (), {"profile": profile or "default"})()

    def stop(self, profile=None):
        self.calls.append(f"stop:{profile}")
        self.recording = False
        result = type("Result", (), {"text": "what was said"})()
        delivery = type("Delivery", (), {"detail": "copied to clipboard"})()
        return result, delivery

    def toggle(self, profile=None):
        self.calls.append(f"toggle:{profile}")
        if self.recording:
            return self.stop(profile)
        self.start(profile)
        return None

    def cancel(self):
        self.calls.append("cancel")
        return True


def test_perform_start_arms_the_autostop():
    """A recording asked for this way must not be a second-class recording: the hotkey arms the
    auto-stop, so this has to as well, or a forgotten `tacheles start` records until the disk
    fills."""
    armed: list[bool] = []
    fake = FakeSession()
    reply = control.perform("start", None, lambda: fake, on_recording=lambda: armed.append(True))
    assert reply.ok
    assert armed == [True]


def test_perform_toggle_into_recording_arms_it_too():
    armed: list[bool] = []
    fake = FakeSession(recording=False)
    control.perform("toggle", None, lambda: fake, on_recording=lambda: armed.append(True))
    assert armed == [True]


def test_perform_toggle_out_of_recording_returns_the_text():
    fake = FakeSession(recording=True)
    reply = control.perform("toggle", None, lambda: fake)
    assert reply.text == "what was said"
    assert reply.state == "idle"


def test_perform_stop_returns_the_text():
    reply = control.perform("stop", None, lambda: FakeSession(recording=True))
    assert reply.text == "what was said"
    assert reply.detail == "copied to clipboard"


def test_perform_cancel_says_whether_there_was_anything():
    assert "cancelled" in control.perform("cancel", None, lambda: FakeSession()).detail


def test_perform_passes_the_profile_on():
    fake = FakeSession()
    control.perform("start", "coding", lambda: fake)
    assert fake.calls == ["start:coding"]


def test_perform_reports_a_failure_rather_than_raising():
    class Broken(FakeSession):
        def toggle(self, profile=None):
            raise RuntimeError("no microphone")

    reply = control.perform("toggle", None, lambda: Broken())
    assert not reply.ok
    assert "no microphone" in reply.detail


def test_perform_status_does_not_touch_the_session():
    """Asking what the state is must not start or stop anything."""
    fake = FakeSession()
    reply = control.perform("status", None, lambda: pytest.fail("status built a session"))
    assert reply.ok
    assert fake.calls == []


# --------------------------------------------------------------------------- a bindable path


@pytest.mark.skipif(os.name == "nt", reason="a named pipe has no path-length limit of this kind")
def test_a_long_runtime_directory_still_gets_a_bindable_socket(tmp_path, monkeypatch):
    """A unix socket path is bytes in a fixed struct -- 108 on Linux, 104 on macOS -- not a
    filesystem path with a generous limit.

    macOS has no XDG_RUNTIME_DIR and falls back to a private directory under the system temporary
    one, which on a Mac is `/var/folders/xx/<24 opaque characters>/T/...`. On the CI runner that
    overflowed and the channel never opened; a user with a long home directory or a redirected
    TMPDIR would have hit the same wall, with `tacheles toggle` refusing for no visible reason.
    """
    long_dir = tmp_path / ("d" * 60) / ("e" * 60)
    long_dir.mkdir(parents=True)
    monkeypatch.setattr(control, "runtime_dir", lambda: long_dir)
    assert len(str(long_dir)) > control.MAX_SOCKET_PATH, "this fixture is not actually long"

    path = control.socket_path()
    assert len(str(path).encode("utf-8")) <= 104, f"{path} ({len(str(path))} bytes) cannot be bound"


@pytest.mark.skipif(os.name == "nt", reason="the unix socket transport")
def test_the_channel_actually_works_from_the_short_path(tmp_path, monkeypatch):
    """Short enough to bind is not the same as working, and the first is only useful for the
    second."""
    long_dir = tmp_path / ("f" * 60) / ("g" * 60)
    long_dir.mkdir(parents=True)
    monkeypatch.setattr(control, "runtime_dir", lambda: long_dir)

    srv = control.Server(lambda action, profile: control.Reply(True, detail=action))
    assert srv.start(), srv.error
    try:
        assert control.request("toggle").detail == "toggle"
    finally:
        srv.stop()


@pytest.mark.skipif(os.name == "nt", reason="POSIX ownership")
def test_the_short_directory_is_private_and_ours(tmp_path, monkeypatch):
    """`/tmp` is shared. Binding inside a directory another account left there would hand them
    every instruction that goes through it."""
    monkeypatch.setattr(control.tempfile, "gettempdir", lambda: str(tmp_path))
    short = control._short_dir()
    info = short.stat()
    assert stat.S_IMODE(info.st_mode) == 0o700, f"mode {stat.S_IMODE(info.st_mode):o}"
    assert info.st_uid == os.getuid()


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks")
def test_a_symlink_where_the_short_directory_should_be_is_refused(tmp_path, monkeypatch):
    """The attack this guards against: another user gets there first."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    fake_tmp = tmp_path / "tmp"
    fake_tmp.mkdir()
    (fake_tmp / f"tacheles-{os.getuid()}").symlink_to(elsewhere)
    monkeypatch.setattr(control.tempfile, "gettempdir", lambda: str(fake_tmp))
    with pytest.raises(control.ControlError, match="symbolic link"):
        control._short_dir()


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_a_loose_short_directory_is_tightened(tmp_path, monkeypatch):
    """Ours but left group-readable by an older version: fixable, so fixed rather than refused."""
    fake_tmp = tmp_path / "tmp"
    fake_tmp.mkdir()
    loose = fake_tmp / f"tacheles-{os.getuid()}"
    loose.mkdir(mode=0o755)
    monkeypatch.setattr(control.tempfile, "gettempdir", lambda: str(fake_tmp))
    assert stat.S_IMODE(control._short_dir().stat().st_mode) == 0o700


def test_a_channel_that_will_not_open_says_why(monkeypatch, runtime):
    """`start()` returning a bare False is the silent kind of failure: `tacheles toggle` then
    refuses with nothing to go on.

    Broken at whichever call the running platform actually makes. The first version patched
    `_open_unix`, which Windows never calls, so the channel opened happily there and the assertion
    failed -- a test that only tested one of the two transports it claimed to cover.
    """
    broken = "_create_pipe" if os.name == "nt" else "_open_unix"

    def refuse(self, *args, **kwargs):
        raise OSError("the transport refused")

    monkeypatch.setattr(control.Server, broken, refuse)
    srv = control.Server(lambda a, p: control.Reply(True))
    assert not srv.start(), f"the channel opened despite {broken} raising"
    assert "the transport refused" in srv.error


def test_the_named_pipe_is_created_before_start_reports_success(monkeypatch, runtime):
    """It used to be created inside the serving thread, so `start()` returned True before anything
    was listening -- and a pipe name already taken by another process was reported as a working
    channel. That is the same silent success as a `False` with no reason, wearing the other face.
    """
    made: list[str] = []
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(
        control.Server, "_create_pipe", lambda self: made.append("created") or object()
    )
    monkeypatch.setattr(threading.Thread, "start", lambda self: None)

    srv = control.Server(lambda a, p: control.Reply(True))
    assert srv.start()
    assert made == ["created"], "start() reported success without creating the pipe"
