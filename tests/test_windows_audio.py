"""The Windows recorder, against a fake PortAudio, through the shared state machine.

The device rules are the Linux ones and are tested the same way: the system default is never
followed onto a silent microphone, and no outcome of a dictation deletes its audio.
"""

import os
import sys
import time

import pytest

from tacheles import audio, keep, output, session, transcribe
from tacheles.config import load_config
from tacheles.desktop import capture
from tacheles.windows import audio as win_audio


def test_devices_are_listed_built_in_first_without_pseudo_devices(fake_portaudio):
    sources = audio.list_sources()
    names = [s.name for s in sources]
    assert names[0] == fake_portaudio.builtin
    assert "Microsoft Sound Mapper - Input" not in names
    assert "Speakers (Realtek(R) Audio)" not in names  # an output
    kinds = {s.name: s.kind for s in sources}
    assert kinds[fake_portaudio.earbuds] == "bluetooth"
    assert kinds["Stereo Mix (Realtek(R) Audio)"] == "loopback"


def test_the_default_is_found_by_its_full_wasapi_name(fake_portaudio):
    assert audio.default_source_name() == fake_portaudio.earbuds
    builtin = next(s for s in audio.list_sources() if s.kind == "builtin")
    assert builtin.is_default is False


def test_builtin_is_preferred_over_the_bluetooth_default(fake_portaudio):
    """The rule from Linux: earbuds that connect take the default, and may deliver zeros."""
    assert audio.resolve_sources("builtin") == [fake_portaudio.builtin, fake_portaudio.earbuds]
    assert audio.resolve_sources("default") == [fake_portaudio.earbuds, fake_portaudio.builtin]
    # Playback loopback is never a candidate unless asked for by name.
    assert "Stereo Mix (Realtek(R) Audio)" not in audio.resolve_sources("builtin")


def test_a_truncated_mme_name_matches_its_full_name():
    full = "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)"
    names = ["Microphone (USB Audio Device)", full[:31]]
    assert win_audio.match_name(full, names) == full[:31]
    assert win_audio.match_name("Something else", names) is None


def test_recorder_falls_over_from_a_silent_device(tmp_path, fake_portaudio):
    rec = audio.Recorder(
        tmp_path / "r.wav",
        tmp_path / "r.pid",
        warmup_ms=60,
        liveness_ms=250,
        candidates=[fake_portaudio.earbuds, fake_portaudio.builtin],
    )
    assert isinstance(rec, win_audio.WinRecorder)
    token = rec.start()
    assert rec.rejected == [fake_portaudio.earbuds]
    assert rec.chosen == fake_portaudio.builtin
    assert audio.is_running(token)
    time.sleep(0.2)
    recording = rec.stop()
    assert recording.backend == "sounddevice"
    assert recording.duration_s > 0.05 and recording.peak == 1200
    assert not audio.is_running(token)
    assert not (tmp_path / "r.pid").exists()


def test_recorder_keeps_the_last_device_even_if_it_looks_dead(tmp_path, fake_portaudio):
    rec = audio.Recorder(
        tmp_path / "r.wav",
        tmp_path / "r.pid",
        warmup_ms=60,
        liveness_ms=120,
        candidates=[fake_portaudio.earbuds],
    )
    rec.start()
    assert rec.chosen == fake_portaudio.earbuds and rec.rejected == []
    assert rec.stop().peak == 0


def test_a_device_that_cannot_be_opened_is_skipped(tmp_path, fake_portaudio):
    fake_portaudio.refuse.add(fake_portaudio.builtin)
    rec = audio.Recorder(
        tmp_path / "r.wav",
        tmp_path / "r.pid",
        warmup_ms=60,
        liveness_ms=120,
        candidates=[fake_portaudio.builtin, "Not plugged in", None],
    )
    rec.start()
    assert rec.chosen is None  # the system default, last in line
    rec.stop()


def test_stopping_and_probing_never_signal_a_process(fake_portaudio, monkeypatch):
    """os.kill on Windows terminates the target whatever the signal, including signal 0."""

    def kill(*a):
        raise AssertionError("os.kill must not be used on Windows")

    monkeypatch.setattr(os, "kill", kill)
    monkeypatch.setattr(win_audio, "process_alive", lambda pid: False)
    audio.stop_pid(424242)
    assert audio.is_running(424242) is False


def test_probe_reports_signal_and_silence(fake_portaudio):
    live, peak = audio.probe_source(fake_portaudio.builtin, ms=80)
    assert live and peak == 1200
    assert audio.probe_source(fake_portaudio.earbuds, ms=80) == (False, 0)


def test_pick_backend_names_what_windows_has(fake_portaudio):
    assert audio.pick_backend("auto") == "sounddevice"
    assert audio.available_backends() == ["sounddevice"]
    with pytest.raises(audio.AudioError):
        audio.pick_backend("pw-record")


def test_no_portaudio_means_no_devices_not_a_crash(on_windows, monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import raises ImportError
    assert audio.list_sources() == []
    assert audio.available_backends() == []
    with pytest.raises(audio.AudioError, match="PortAudio"):
        audio.pick_backend()


# --------------------------------------------------------------------------- the state machine


class _Quiet:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append(name)


def _fake_transcribe(calls):
    def fn(self, path, duration_s, profile_name):
        calls.append(path)
        res = transcribe.TranscriptResult(
            text="hello", model="m", audio_seconds=duration_s, latency_s=0.1
        )
        return res, output.DeliveryResult("paste", True, "pasted")

    return fn


@pytest.fixture
def sess(fake_portaudio):
    cfg = load_config()
    cfg.audio["max_seconds"] = 0
    return session.Session(cfg, notifier=_Quiet())


def test_toggle_records_and_transcribes_in_one_process(sess, fake_portaudio, monkeypatch):
    calls = []
    monkeypatch.setattr(session.Session, "_transcribe", _fake_transcribe(calls))
    assert sess.toggle() is None
    st = session.read_state()
    assert st.state == session.RECORDING and st.pid == os.getpid()
    assert st.backend == "sounddevice"
    time.sleep(0.3)
    res, delivery = sess.toggle()
    assert res.text == "hello"
    kept = calls[0]
    assert kept.parent == keep.recordings_dir() and keep.read_meta(kept)["status"] == "done"
    assert not session.wav_path().exists()
    assert session.read_state().state == session.IDLE
    assert capture._ACTIVE == {}


def test_cancel_keeps_the_audio(sess, fake_portaudio):
    sess.start()
    time.sleep(0.1)
    assert sess.cancel()
    rows = keep.entries()
    assert len(rows) == 1 and rows[0]["status"] == "cancelled"
    assert capture._ACTIVE == {}


def test_a_device_that_vanishes_is_transcribed_on_the_next_press(sess, fake_portaudio, monkeypatch):
    """A headset disconnecting mid-dictation: the next press must stop, not start over it."""
    monkeypatch.setattr(capture, "STALL_S", 0.15)
    calls = []
    monkeypatch.setattr(session.Session, "_transcribe", _fake_transcribe(calls))
    sess.start()
    time.sleep(0.3)
    fake_portaudio.levels[fake_portaudio.builtin] = None  # stops delivering anything
    time.sleep(0.3)
    assert session.read_state().state == session.IDLE  # it noticed the device is gone
    result = sess.toggle()
    assert result is not None and calls
    assert keep.read_meta(calls[0])["status"] == "done"


def test_the_shared_silence_guard_still_applies(sess, fake_portaudio):
    fake_portaudio.levels[fake_portaudio.builtin] = 0
    sess.cfg.audio["fallback"] = False
    sess.cfg.audio["source"] = fake_portaudio.builtin
    sess.start()
    time.sleep(0.4)
    with pytest.raises(session.SessionError, match="silence") as ei:
        sess.stop()
    kept = session.kept_path(ei.value)
    assert kept is not None and kept.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="asks the real Windows kernel")
def test_process_alive_on_windows():
    assert win_audio.process_alive(os.getpid()) is True
    import subprocess

    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    assert win_audio.process_alive(done.pid) is False
