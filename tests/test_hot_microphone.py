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

import contextlib
import os
import signal
import subprocess
import sys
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


def _linux_recorder(tmp_path: Path, pid_path: Path, monkeypatch) -> audio.Recorder:
    """A Recorder with no real recording tool behind it.

    `Recorder.__init__` resolves the backend, which checks that the tool is actually installed and
    on macOS dispatches into tacheles.macos, where a Linux backend name does not exist at all. The
    bug has nothing to do with which tools are installed, so the lookup is stubbed; leaving it real
    is what made the first version of these tests pass here and fail on every CI runner.
    """
    monkeypatch.setattr(audio, "pick_backend", lambda preference="auto": "parecord")
    return audio.Recorder(
        wav_path=tmp_path / "out.wav",
        pid_path=pid_path,
        rate=16000,
        channels=1,
        candidates=[None],
        backend="parecord",
    )


def _sleeper() -> subprocess.Popen:
    """A stand-in for the capture process: harmless, and observably alive until it is killed."""
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


#: The POSIX kill path cannot run on a Windows host even with the platform pinned to Linux:
#: `signal.SIGKILL` does not exist there at all. Nothing in production reaches it on Windows
#: either -- probe_source, stop_pid and Recorder.__new__ each dispatch through
#: host.module("audio") before any signal is named, and `on_linux` exists precisely to defeat that
#: dispatch -- so this is the test reaching code the platform does not have, not a gap in cover.
posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="signal.SIGKILL does not exist on Windows"
)


@posix_only
@pytest.mark.usefixtures("on_linux")
def test_a_failed_pid_write_kills_the_capture_process(tmp_path, monkeypatch):
    """The Linux capture is a separate process, so this is the case where the microphone stayed
    open for the rest of the session with nothing able to name its pid.

    A real child process is started and the real os.kill runs, so this checks that the capture is
    dead rather than that the code asked for it to be.
    """
    child = _sleeper()
    try:
        recorder = _linux_recorder(tmp_path, _unwritable(tmp_path), monkeypatch)
        monkeypatch.setattr(recorder, "_spawn", lambda candidate: child.pid)  # noqa: ARG005
        monkeypatch.setattr(recorder, "_wait_for_signal", lambda: True)

        assert child.poll() is None, "the stand-in capture was not running to begin with"
        with pytest.raises(audio.AudioError, match="microphone has been closed"):
            recorder.start()

        assert child.wait(timeout=5) is not None, "the capture process was left recording"
        assert child.returncode in (-signal.SIGKILL, 137), (
            f"killed, but not the way the code says: {child.returncode}"
        )
    finally:
        with contextlib.suppress(OSError):
            child.kill()
        with contextlib.suppress(Exception):
            child.wait(timeout=5)


@posix_only
@pytest.mark.usefixtures("on_linux")
def test_the_killed_capture_is_not_still_held(tmp_path, monkeypatch):
    """A `_proc` left behind makes a later stop() believe there is something to finish, and report
    a recording that does not exist."""
    monkeypatch.setattr(audio.os, "kill", lambda pid, sig: None)
    recorder = _linux_recorder(tmp_path, _unwritable(tmp_path), monkeypatch)
    monkeypatch.setattr(recorder, "_spawn", lambda candidate: 4242)  # noqa: ARG005
    monkeypatch.setattr(recorder, "_wait_for_signal", lambda: True)
    with pytest.raises(audio.AudioError):
        recorder.start()
    assert recorder._proc is None


@pytest.mark.usefixtures("on_linux")
def test_a_normal_linux_start_still_writes_the_pid(tmp_path, monkeypatch):
    """The guard must not be the reason recording stops working."""
    pid_path = tmp_path / "recording.pid"
    recorder = _linux_recorder(tmp_path, pid_path, monkeypatch)
    monkeypatch.setattr(recorder, "_spawn", lambda candidate: 4242)  # noqa: ARG005
    monkeypatch.setattr(recorder, "_wait_for_signal", lambda: True)
    assert recorder.start() == 4242
    assert pid_path.read_text().splitlines()[0] == "4242"
