"""No outcome of a dictation may delete its audio: every path ends with the WAV in the kept dir."""

import array
import math
import os
import subprocess
import time
import wave

import pytest

from tacheles import audio, keep, session, transcribe
from tacheles.config import load_config


def _write_wav(path, seconds=2.0, amplitude=3000, rate=16000):
    n = int(seconds * rate)
    samples = array.array("h", (int(amplitude * math.sin(i / 8)) for i in range(n)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


def _dead_pid() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


class _Quiet:
    """Notifier stand-in that records calls instead of popping bubbles."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append((name, a))


@pytest.fixture
def sess(monkeypatch):
    s = session.Session(load_config(), notifier=_Quiet())
    return s


def _recording(monkeypatch, alive=True, **wav):
    _write_wav(session.wav_path(), **wav)
    session.write_state(
        session.State(
            state=session.RECORDING, profile="default", started_at=time.time() - 3, pid=_dead_pid()
        )
    )
    monkeypatch.setattr(audio, "is_running", lambda pid: alive)


def _fake_transcribe(calls):
    def fn(self, path, duration_s, profile_name):
        calls.append(path)
        return transcribe.TranscriptResult(
            text="hello", model="m", audio_seconds=duration_s, latency_s=0.1
        ), None

    return fn


def test_silence_rejection_keeps_the_audio(sess, monkeypatch):
    _recording(monkeypatch, amplitude=5)
    with pytest.raises(session.SessionError) as ei:
        sess.stop()
    kept = session.kept_path(ei.value)
    assert kept is not None and kept.exists()
    assert not session.wav_path().exists()
    meta = keep.read_meta(kept)
    assert meta["status"] == "failed" and "silence" in meta["error"]
    assert keep.latest_unfinished()["path"] == kept


def test_upload_failure_keeps_the_audio(sess, monkeypatch):
    _recording(monkeypatch)

    def boom(self, *a):
        raise transcribe.TranscribeError("network down")

    monkeypatch.setattr(session.Session, "_transcribe", boom)
    with pytest.raises(transcribe.TranscribeError) as ei:
        sess.stop()
    kept = session.kept_path(ei.value)
    assert kept.exists() and keep.read_meta(kept)["error"] == "network down"
    assert session.read_state().state == session.IDLE


def test_success_keeps_the_audio_marked_done(sess, monkeypatch):
    _recording(monkeypatch)
    calls = []
    monkeypatch.setattr(session.Session, "_transcribe", _fake_transcribe(calls))
    res, _ = sess.stop()
    assert res.text == "hello"
    assert calls and calls[0].parent == keep.recordings_dir()
    assert keep.read_meta(calls[0])["status"] == "done"
    assert keep.latest_unfinished() is None


def test_recorder_that_died_is_transcribed_on_the_next_press(sess, monkeypatch):
    """A headset disconnecting ends the recorder; the next press must stop, not start over."""
    _recording(monkeypatch, alive=False)
    calls = []
    monkeypatch.setattr(session.Session, "_transcribe", _fake_transcribe(calls))
    started = []
    monkeypatch.setattr(session.Session, "start", lambda self, p=None: started.append(1))
    result = sess.toggle()
    assert result is not None and not started
    assert calls and keep.read_meta(calls[0])["status"] == "done"


def test_leftover_capture_is_rescued_before_a_new_recording(sess, monkeypatch):
    _write_wav(session.wav_path())
    monkeypatch.setattr(audio.Recorder, "start", lambda self: 4242)
    monkeypatch.setattr(session.Session, "_spawn_reaper", lambda self, pid: None)
    sess.start()
    rows = keep.entries()
    assert len(rows) == 1 and rows[0]["status"] == "orphaned"


def test_cancel_keeps_the_audio(sess, monkeypatch):
    _recording(monkeypatch)
    monkeypatch.setattr(audio, "stop_pid", lambda pid, timeout=5.0: None)
    assert sess.cancel()
    rows = keep.entries()
    assert len(rows) == 1 and rows[0]["status"] == "cancelled"
    assert not session.wav_path().exists()


def test_retry_transcribes_a_silent_recording_and_marks_it_done(sess, monkeypatch):
    _recording(monkeypatch, amplitude=5)
    with pytest.raises(session.SessionError) as ei:
        sess.stop()
    kept = session.kept_path(ei.value)
    calls = []
    monkeypatch.setattr(session.Session, "_transcribe", _fake_transcribe(calls))
    res, _ = sess.retry(kept)
    assert res.text == "hello" and calls == [kept]
    assert keep.read_meta(kept)["status"] == "done"


def test_retry_failure_keeps_it_unfinished(sess, monkeypatch):
    kept_dir = keep.recordings_dir()
    wav = kept_dir / "x.wav"
    _write_wav(wav)

    def boom(self, *a):
        raise transcribe.TranscribeError("still down")

    monkeypatch.setattr(session.Session, "_transcribe", boom)
    with pytest.raises(transcribe.TranscribeError):
        sess.retry(wav)
    assert wav.exists() and keep.read_meta(wav)["status"] == "failed"


def test_prune_removes_only_old_recordings():
    old = keep.recordings_dir() / "old.wav"
    new = keep.recordings_dir() / "new.wav"
    for p in (old, new):
        _write_wav(p, seconds=0.1)
        keep.mark(p, "done")
    t = time.time() - 30 * 86400
    os.utime(old, (t, t))
    assert keep.prune(14) == 1
    assert not old.exists() and not old.with_suffix(".json").exists()
    assert new.exists()
    assert keep.prune(0) == 0


def test_kept_recordings_are_private(sess, monkeypatch):
    _recording(monkeypatch, amplitude=5)
    with pytest.raises(session.SessionError) as ei:
        sess.stop()
    kept = session.kept_path(ei.value)
    assert oct(kept.stat().st_mode & 0o777) == "0o600"
    assert oct(kept.parent.stat().st_mode & 0o777) == "0o700"


def _speech_like(path, quiet_amp, loud_amp, seconds=3.0, rate=16000):
    """Alternating pause and 'speech', like a dictation at a low input volume."""
    samples = array.array("h")
    for i in range(int(seconds * rate)):
        amp = loud_amp if (i // (rate // 4)) % 2 else quiet_amp
        samples.append(int(amp * math.sin(i / 5)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


def test_quiet_speech_is_not_called_silence(sess, monkeypatch):
    """2026-12-06: background 1, speech ~100, whole-clip average 40 < 47 -> rejected as silence."""
    _recording(monkeypatch)
    _speech_like(session.wav_path(), quiet_amp=1, loud_amp=110)
    calls = []
    monkeypatch.setattr(session.Session, "_transcribe", _fake_transcribe(calls))
    res, _ = sess.stop()
    assert res.text == "hello"


def test_real_silence_is_still_rejected(sess, monkeypatch):
    _recording(monkeypatch)
    _speech_like(session.wav_path(), quiet_amp=6, loud_amp=12)  # room tone, no speech
    with pytest.raises(session.SessionError, match="silence"):
        sess.stop()
    _recording(monkeypatch, amplitude=0)  # a dead Bluetooth mic: exact zeros
    with pytest.raises(session.SessionError, match="silence"):
        sess.stop()


def test_boost_amplifies_a_copy_and_leaves_the_original(tmp_path):
    src = tmp_path / "q.wav"
    _speech_like(src, quiet_amp=1, loud_amp=200)
    before = src.read_bytes()
    out, gain = audio.boost_quiet(src)
    assert gain > 10 and out != src
    assert audio.analyse_wav(out)[2] > 8000
    assert src.read_bytes() == before
    loud = tmp_path / "l.wav"
    _write_wav(loud, amplitude=20000)
    assert audio.boost_quiet(loud) == (loud, 1.0)
