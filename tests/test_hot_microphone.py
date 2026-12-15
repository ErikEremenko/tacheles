"""A failure while starting a recording must never leave the microphone open.

Both recorders opened the microphone, registered it, and only then wrote the small file that says
which process owns the capture. A failure on that write -- a full disk, a read-only data directory,
a path the sandbox refuses -- propagated out of `start()` with the stream still live:

* The caller saw start() fail, so it never called stop().
* stop() could not have helped anyway: it reads the owning pid from the file that just failed to
  be written.
* On Linux the capture is a separate process, so the microphone stayed open for the rest of the
  session, owned by a pid that nothing -- not the next hotkey press, not `tacheles stop` -- could
  look up.

A hot microphone nobody can switch off is the worst outcome available on a work machine, and it
arrived without a tray icon, a notification or a line of output.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tacheles import audio
from tacheles.desktop import capture


class _ReadOnly(type(Path())):
    """A pid_path whose write fails the way a full disk or a read-only directory fails.

    Subclasses the concrete flavour rather than Path itself: Path became subclassable in 3.12 and
    CI still runs 3.11, where `class X(Path)` cannot be instantiated at all.
    """

    def write_text(self, *args, **kwargs):  # noqa: ARG002
        raise OSError(28, "No space left on device")


def _unwritable(tmp_path: Path) -> Path:
    return _ReadOnly(tmp_path / "recording.pid")


# --------------------------------------------------------------------------- PortAudio


class _FakeCapture:
    """Stands in for _Capture: records whether it was closed, and never touches a microphone."""

    def __init__(self, path, *_args):
        self.path = path
        self.closed = False
        self.aborted = False
        self.error = None

    def open(self):
        return None

    def wait_for_signal(self, _timeout):
        return True

    def close(self, abort: bool = False):
        self.closed = True
        self.aborted = abort


@pytest.fixture
def fake_capture(monkeypatch):
    made: list[_FakeCapture] = []

    def _make(path, candidate, rate, channels, policy):  # noqa: ARG001
        cap = _FakeCapture(path)
        made.append(cap)
        return cap

    monkeypatch.setattr(capture, "_Capture", _make)
    # PaRecorder resolves the backend in __post_init__, which imports sounddevice. Neither this
    # test nor the bug it covers has anything to do with whether PortAudio is installed.
    monkeypatch.setattr(capture, "pick_backend", lambda preference, platform_name: "sounddevice")
    capture._ACTIVE.clear()
    yield made
    capture._ACTIVE.clear()


def _recorder(tmp_path: Path, pid_path: Path) -> capture.PaRecorder:
    return capture.PaRecorder(
        wav_path=tmp_path / "out.wav",
        pid_path=pid_path,
        rate=16000,
        channels=1,
        candidates=[None],
        policy=None,
        backend="auto",
    )


def test_a_failed_pid_write_closes_the_microphone(tmp_path, fake_capture):
    recorder = _recorder(tmp_path, _unwritable(tmp_path))
    with pytest.raises(audio.AudioError):
        recorder.start()
    assert fake_capture, "the capture was never opened, so this proves nothing"
    assert fake_capture[0].closed, "the microphone was left open"


def test_a_failed_pid_write_leaves_nothing_registered(tmp_path, fake_capture):
    """Anything left in _ACTIVE is a stream with no owner: close_all would find it on some later
    unrelated recording to the same path, which is a worse surprise than the failure."""
    recorder = _recorder(tmp_path, _unwritable(tmp_path))
    with pytest.raises(audio.AudioError):
        recorder.start()
    assert capture._ACTIVE == {}


def test_the_error_says_the_microphone_was_closed(tmp_path, fake_capture):
    """The user is being told a recording failed. Whether the microphone is still live is the one
    thing they cannot check for themselves."""
    recorder = _recorder(tmp_path, _unwritable(tmp_path))
    with pytest.raises(audio.AudioError, match="microphone has been closed"):
        recorder.start()


def test_a_normal_start_still_registers_and_writes(tmp_path, fake_capture):
    """The guard must not be the reason recording stops working."""
    pid_path = tmp_path / "recording.pid"
    token = _recorder(tmp_path, pid_path).start()
    assert token == os.getpid()
    assert pid_path.read_text().splitlines()[0] == str(os.getpid())
    assert capture._ACTIVE[token] is fake_capture[0]
    assert not fake_capture[0].closed


# --------------------------------------------------------------------------- Linux


def test_a_failed_pid_write_kills_the_capture_process(tmp_path, monkeypatch):
    """The Linux capture is a separate process, so this is the case where the microphone stayed
    open for the rest of the session with nothing able to name its pid."""
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(audio.os, "kill", lambda pid, sig: killed.append((pid, sig)))

    recorder = audio.Recorder(
        wav_path=tmp_path / "out.wav",
        pid_path=_unwritable(tmp_path),
        rate=16000,
        channels=1,
        candidates=[None],
        backend="parecord",
    )
    monkeypatch.setattr(recorder, "_spawn", lambda candidate: 4242)  # noqa: ARG005
    monkeypatch.setattr(recorder, "_wait_for_signal", lambda: True)

    with pytest.raises(audio.AudioError, match="microphone has been closed"):
        recorder.start()
    assert killed == [(4242, audio.signal.SIGKILL)], "the capture process was left recording"


def test_the_killed_capture_is_not_still_held(tmp_path, monkeypatch):
    """A `_proc` left behind makes a later stop() believe there is something to finish, and report
    a recording that does not exist."""
    monkeypatch.setattr(audio.os, "kill", lambda pid, sig: None)
    recorder = audio.Recorder(
        wav_path=tmp_path / "out.wav",
        pid_path=_unwritable(tmp_path),
        rate=16000,
        channels=1,
        candidates=[None],
        backend="parecord",
    )
    monkeypatch.setattr(recorder, "_spawn", lambda candidate: 4242)  # noqa: ARG005
    monkeypatch.setattr(recorder, "_wait_for_signal", lambda: True)
    with pytest.raises(audio.AudioError):
        recorder.start()
    assert recorder._proc is None
