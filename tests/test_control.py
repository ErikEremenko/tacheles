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

import pytest

from tacheles.desktop import control


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(control, "runtime_dir", lambda: tmp_path)
    return tmp_path


# --------------------------------------------------------------------------- the token


def test_the_token_is_written_where_only_this_user_can_read_it(runtime):
    """A named pipe is reachable by other accounts on the machine unless its ACL says otherwise.
    "Could another user on this laptop start a recording" has to answer no."""
    token = control.issue_token()
    assert len(token) > 32
    mode = stat.S_IMODE(control.token_path().stat().st_mode)
    assert mode & (stat.S_IRWXG | stat.S_IRWXO) == 0, f"mode {mode:o} lets others read the token"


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
