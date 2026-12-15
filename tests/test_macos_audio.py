"""Microphone choice and recording on macOS, with PortAudio faked."""

import pytest

from tacheles import audio, session
from tacheles.config import load_config
from tacheles.desktop import capture
from tacheles.macos import audio as mac_audio


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("MacBook Pro Microphone", "builtin"),
        ("MacBook Air Microphone", "builtin"),
        ("Built-in Microphone", "builtin"),
        ("iMac Microphone", "builtin"),
        ("AirPods Pro", "bluetooth"),
        ("Beats Studio Buds", "bluetooth"),
        ("Bose QuietComfort 45", "bluetooth"),
        ("Logitech BRIO", "usb"),
        ("Yeti Stereo Microphone", "usb"),
        ("Scarlett Solo USB", "usb"),
        ("BlackHole 2ch", "loopback"),
        ("Soundflower (2ch)", "loopback"),
        ("Aggregate Device", "loopback"),
        ("Studio Display Microphone", "other"),
    ],
)
def test_classify_reads_a_macs_device_names(name, kind):
    assert mac_audio.classify(name) == kind


def test_an_iphone_offered_by_continuity_is_not_the_builtin_microphone():
    """It works, but "record from the built-in microphone" does not mean "use my phone"."""
    assert mac_audio.classify("iPhone Microphone") == "other"
    assert mac_audio.classify("Jamie's iPhone Microphone") == "other"


def test_builtin_is_preferred_over_the_airpods_that_hold_the_default(fake_coreaudio):
    """The whole point of source = "builtin": AirPods take the default and record silence."""
    assert audio.default_source_name() == fake_coreaudio.airpods
    assert audio.resolve_sources("builtin")[0] == fake_coreaudio.builtin
    # The default is still kept as a last resort, and the loopback is never reached for.
    candidates = audio.resolve_sources("builtin")
    assert fake_coreaudio.airpods in candidates
    assert "BlackHole 2ch" not in candidates


def test_devices_are_listed_builtin_first_and_virtual_last(fake_coreaudio):
    kinds = [s.kind for s in audio.list_sources()]
    assert kinds[0] == "builtin"
    assert kinds[-1] == "loopback"


def test_probe_reports_the_dead_default_and_the_live_builtin(fake_coreaudio):
    assert audio.probe_source(fake_coreaudio.airpods, ms=60) == (False, 0)
    live, peak = audio.probe_source(fake_coreaudio.builtin, ms=60)
    assert live and peak > 0


def test_the_recorder_abandons_a_silent_device_for_the_next(fake_coreaudio, tmp_path):
    """Exactly the Linux behaviour, which is the point of sharing resolve_sources."""
    rec = audio.Recorder(
        tmp_path / "take.wav",
        tmp_path / "take.pid",
        candidates=[fake_coreaudio.airpods, fake_coreaudio.builtin],
        liveness_ms=150,
        warmup_ms=50,
    )
    assert isinstance(rec, mac_audio.MacRecorder)
    try:
        rec.start()
        assert rec.chosen == fake_coreaudio.builtin
        assert rec.rejected == [fake_coreaudio.airpods]
    finally:
        capture.close_all(rec.wav_path)


def test_the_last_candidate_is_kept_even_when_it_looks_dead(fake_coreaudio, tmp_path):
    """A wrong liveness verdict must never be what loses a recording."""
    rec = audio.Recorder(
        tmp_path / "take.wav",
        tmp_path / "take.pid",
        candidates=[fake_coreaudio.airpods],
        liveness_ms=100,
        warmup_ms=50,
    )
    try:
        rec.start()
        assert rec.chosen == fake_coreaudio.airpods
    finally:
        capture.close_all(rec.wav_path)


def test_process_alive_uses_signal_zero_not_a_kill():
    import os

    assert mac_audio.process_alive(os.getpid()) is True
    assert mac_audio.process_alive(0) is False
    assert mac_audio.process_alive(-1) is False


def test_recorder_is_chosen_by_platform_not_by_import(fake_coreaudio, tmp_path):
    """audio.Recorder(...) has to return the macOS one here and the Linux one on Linux."""
    rec = audio.Recorder(tmp_path / "a.wav", tmp_path / "a.pid")
    assert type(rec).__name__ == "MacRecorder"


def test_a_device_that_stops_delivering_counts_as_gone(fake_coreaudio, tmp_path, monkeypatch):
    """AirPods switching profile mid-dictation: the next press must transcribe, not start over."""
    monkeypatch.setattr(capture, "STALL_S", 0.15)
    rec = audio.Recorder(
        tmp_path / "take.wav",
        tmp_path / "take.pid",
        candidates=[fake_coreaudio.builtin],
        liveness_ms=150,
        warmup_ms=50,
    )
    try:
        token = rec.start()
        assert audio.is_running(token) is True
        fake_coreaudio.levels[fake_coreaudio.builtin] = None  # delivers nothing at all
        import time

        time.sleep(0.3)
        assert audio.is_running(token) is False
    finally:
        capture.close_all(rec.wav_path)


def test_pick_backend_names_macos_in_its_error(fake_coreaudio):
    with pytest.raises(audio.AudioError) as caught:
        audio.pick_backend("pw-record")
    assert "macOS" in str(caught.value)


def test_the_reaper_is_not_spawned_because_the_agent_times_out_itself(on_macos, tmp_path):
    """A second process cannot stop a stream living inside `tacheles run`."""
    s = session.Session(load_config())
    assert s._spawn_reaper(1234) is None


# ------------------------------------------------------------ a write that failed is not success


def test_a_wav_whose_writes_failed_is_not_transcribed_as_a_short_one(
    fake_coreaudio, tmp_path, monkeypatch
):
    """The writer thread records the error and keeps draining, so the file stays readable. Until
    this, `stop()` ignored it and handed Session a plausible prefix of what was said, which it
    transcribed and marked done — the end of the sentence simply gone, with nothing reported."""
    rec = audio.Recorder(
        tmp_path / "take.wav",
        tmp_path / "take.pid",
        candidates=[fake_coreaudio.builtin],
        liveness_ms=120,
        warmup_ms=50,
    )
    rec.start()
    import time

    time.sleep(0.15)
    # The disk filling up, or the file going away underneath the writer.
    with capture._LOCK:
        live = next(c for c in capture._ACTIVE.values() if c.path == rec.wav_path)
    live.error = "No space left on device"

    with pytest.raises(audio.AudioError, match="could not be written in full"):
        rec.stop()
    # The partial file is still there, for Session's failed-recording path to keep.
    assert rec.wav_path.exists()


def test_an_error_found_while_closing_a_stalled_device_still_reaches_the_recorder(
    fake_coreaudio, tmp_path, monkeypatch
):
    """is_running() closes a capture whose device went away. That closer is not the one that
    reports, so the error has to survive being found by it."""
    monkeypatch.setattr(capture, "STALL_S", 0.1)
    rec = audio.Recorder(
        tmp_path / "take.wav",
        tmp_path / "take.pid",
        candidates=[fake_coreaudio.builtin],
        liveness_ms=120,
        warmup_ms=50,
    )
    token = rec.start()
    import time

    time.sleep(0.15)
    with capture._LOCK:
        live = next(c for c in capture._ACTIVE.values() if c.path == rec.wav_path)
    live.error = "Input/output error"
    fake_coreaudio.levels[fake_coreaudio.builtin] = None
    time.sleep(0.2)

    assert audio.is_running(token) is False  # this is the closer that finds the error
    with pytest.raises(audio.AudioError, match="Input/output error"):
        rec.stop()


def test_a_clean_recording_still_returns_normally(fake_coreaudio, tmp_path):
    rec = audio.Recorder(
        tmp_path / "take.wav",
        tmp_path / "take.pid",
        candidates=[fake_coreaudio.builtin],
        liveness_ms=120,
        warmup_ms=50,
    )
    rec.start()
    import time

    time.sleep(0.15)
    recording = rec.stop()
    assert recording.peak > 0 and recording.duration_s > 0
