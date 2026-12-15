import struct
import wave

from tacheles import audio


def _make_wav(path, frames, rate=16000, amplitude=0):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{frames}h", *([amplitude] * frames)))
    return path


def test_analyse_wav_reports_duration_and_silence(tmp_path):
    p = _make_wav(tmp_path / "s.wav", 16000, amplitude=0)
    duration, rms, peak, rate = audio.analyse_wav(p)
    assert abs(duration - 1.0) < 0.01
    assert rate == 16000
    assert rms == 0 and peak == 0


def test_analyse_wav_detects_loud_audio(tmp_path):
    p = _make_wav(tmp_path / "l.wav", 16000, amplitude=5000)
    _, rms, peak, _ = audio.analyse_wav(p)
    assert rms > audio.DEFAULT_SILENCE_RMS
    assert peak == 5000


def test_repair_wav_header_fixes_zeroed_sizes(tmp_path):
    p = _make_wav(tmp_path / "b.wav", 8000, amplitude=100)
    size = p.stat().st_size
    with p.open("r+b") as fh:  # simulate a killed recorder
        fh.seek(4)
        fh.write(struct.pack("<I", 0))
        fh.seek(40)
        fh.write(struct.pack("<I", 0))

    assert audio.repair_wav_header(p) is True
    with p.open("rb") as fh:
        head = fh.read(44)
    assert struct.unpack_from("<I", head, 4)[0] == size - 8
    assert struct.unpack_from("<I", head, 40)[0] == size - 44
    # readable again, and repairing twice is a no-op
    audio.analyse_wav(p)
    assert audio.repair_wav_header(p) is False


def test_repair_ignores_non_wav(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"\x00" * 100)
    assert audio.repair_wav_header(p) is False


def test_encode_for_upload_skips_small_files_in_auto_mode(tmp_path):
    p = _make_wav(tmp_path / "small.wav", 1000)
    out, encoded = audio.encode_for_upload(p, "auto")
    assert out == p and encoded is False


def test_encode_for_upload_never_encodes_in_wav_mode(tmp_path):
    p = _make_wav(tmp_path / "any.wav", 1000)
    out, encoded = audio.encode_for_upload(p, "wav")
    assert out == p and encoded is False


def test_pick_backend_rejects_unknown(monkeypatch):
    monkeypatch.setattr(audio, "available_backends", lambda: ["pw-record"])
    try:
        audio.pick_backend("nope")
    except audio.AudioError:
        return
    raise AssertionError("expected AudioError")


# --------------------------------------------------------------------------- input devices


def _props(name, **extra):
    return {"node.name": name, "media.class": "Audio/Source", **extra}


def test_classify_separates_builtin_usb_and_bluetooth():
    assert audio._classify(_props("bluez_input.AA:BB", bluez5={})) == "bluetooth"
    assert (
        audio._classify(_props("x", **{"api.bluez5.profile": "headset-head-unit"})) == "bluetooth"
    )
    assert (
        audio._classify(
            _props("alsa_input.usb-Blue_Yeti", **{"device.api": "alsa", "device.bus": "usb"})
        )
        == "usb"
    )
    assert (
        audio._classify(
            _props("alsa_input.pci-0000", **{"device.api": "alsa", "device.bus": "pci"})
        )
        == "builtin"
    )


def test_builtin_is_preferred_over_the_bluetooth_default(monkeypatch):
    """The bug this whole layer exists for: connecting earbuds moves the system default onto a
    microphone that returns digital silence while they are playing audio over A2DP."""
    devices = [
        audio.Source("alsa_input.pci-0000.Mic1", "Digital Microphone", "builtin"),
        audio.Source("bluez_input.AA:BB", "FreeBuds", "bluetooth", is_default=True),
    ]
    monkeypatch.setattr(audio, "list_sources", lambda: devices)
    monkeypatch.setattr(audio, "default_source_name", lambda: "bluez_input.AA:BB")

    assert audio.resolve_sources("builtin")[0] == "alsa_input.pci-0000.Mic1"
    # Even following the system default, the built-in mic stays in the list as a fallback.
    assert audio.resolve_sources("default") == ["bluez_input.AA:BB", "alsa_input.pci-0000.Mic1"]


def test_resolve_sources_never_repeats_a_device(monkeypatch):
    devices = [audio.Source("mic", "Mic", "builtin", is_default=True)]
    monkeypatch.setattr(audio, "list_sources", lambda: devices)
    monkeypatch.setattr(audio, "default_source_name", lambda: "mic")
    assert audio.resolve_sources("builtin") == ["mic"]


def test_has_signal_ignores_the_header_and_leading_silence(tmp_path):
    p = tmp_path / "a.wav"
    p.write_bytes(b"RIFF" + b"\x00" * 40 + b"\x00" * 2000)
    assert audio.has_signal(p) is False
    p.write_bytes(b"RIFF" + b"\x00" * 40 + b"\x00" * 2000 + b"\x11\x02")
    assert audio.has_signal(p) is True


def test_has_signal_on_a_missing_file(tmp_path):
    assert audio.has_signal(tmp_path / "nope.wav") is False


def test_recorder_falls_over_to_the_next_device(tmp_path, monkeypatch):
    """A dead device must be abandoned during start, not discovered at stop when audio is lost.

    The fake backend mimics the real failure exactly: both devices accept the recording and write
    a WAV header, but only one of them ever produces a non-zero sample.
    """
    started: list[str | None] = []

    def fake(path, rate, channels, source):
        started.append(source)
        writes = "head -c 44 /dev/zero" if source == "dead" else "head -c 44 /dev/zero; printf 'xx'"
        return ["sh", "-c", f"{{ {writes}; }} > {path}; sleep 5"]

    monkeypatch.setitem(audio.BACKENDS, "fake", fake)
    monkeypatch.setattr(audio, "pick_backend", lambda pref="auto": "fake")

    rec = audio.Recorder(
        tmp_path / "r.wav",
        tmp_path / "r.pid",
        backend="fake",
        warmup_ms=60,
        liveness_ms=250,
        candidates=["dead", "live"],
    )
    pid = rec.start()
    try:
        assert started == ["dead", "live"]
        assert rec.rejected == ["dead"]
        assert rec.chosen == "live"
    finally:
        audio.stop_pid(pid, timeout=1.0)


def test_recorder_keeps_the_last_device_even_if_it_looks_dead(tmp_path, monkeypatch):
    """Better a silent recording than none: a wrong liveness verdict must not lose a dictation."""
    monkeypatch.setitem(
        audio.BACKENDS,
        "fake",
        lambda path, rate, channels, source: [
            "sh",
            "-c",
            f"head -c 44 /dev/zero > {path}; sleep 5",
        ],
    )
    monkeypatch.setattr(audio, "pick_backend", lambda pref="auto": "fake")
    rec = audio.Recorder(
        tmp_path / "r.wav",
        tmp_path / "r.pid",
        backend="fake",
        warmup_ms=60,
        liveness_ms=120,
        candidates=["only"],
    )
    pid = rec.start()
    try:
        assert rec.chosen == "only"
        assert rec.rejected == []
    finally:
        audio.stop_pid(pid, timeout=1.0)


# --------------------------------------------------------------------- selectors and fallback


def test_a_selector_is_resolved_even_when_fallback_is_off(monkeypatch):
    """`source` holds a selector, not a device name. Handing "builtin" to a recorder asks for a
    device called that, which nothing is — so with fallback off, every recording went nowhere."""
    monkeypatch.setattr(
        audio,
        "list_sources",
        lambda: [
            audio.Source("alsa_input.pci-0000_00_1f.3", "Built-in Audio", "builtin", False),
            audio.Source("bluez_input.AA", "FreeBuds", "bluetooth", True),
        ],
    )
    monkeypatch.setattr(audio, "default_source_name", lambda: "bluez_input.AA")

    both = audio.recording_candidates({"source": "builtin", "fallback": True})
    assert both[0] == "alsa_input.pci-0000_00_1f.3"

    only = audio.recording_candidates({"source": "builtin", "fallback": False})
    assert only == ["alsa_input.pci-0000_00_1f.3"], "never the literal string 'builtin'"


def test_fallback_off_keeps_the_preference_not_the_safety_net(monkeypatch):
    monkeypatch.setattr(
        audio,
        "list_sources",
        lambda: [audio.Source("builtin-node", "Built-in", "builtin", False)],
    )
    monkeypatch.setattr(audio, "default_source_name", lambda: "some-default")
    assert audio.recording_candidates({"source": "default", "fallback": False}) == ["some-default"]
    assert len(audio.recording_candidates({"source": "default", "fallback": True})) > 1


def test_an_explicit_device_name_is_used_exactly_as_given(monkeypatch):
    """MME truncates device names to 31 characters and the 31st is often a space. Stripping the
    value produces a name that matches no device, which is silent and total."""
    monkeypatch.setattr(audio, "list_sources", lambda: [])
    monkeypatch.setattr(audio, "default_source_name", lambda: None)
    name = "Microphone Array (Intel Smart "
    assert audio.resolve_sources(name)[0] == name
    # The keywords still match around whitespace and case.
    monkeypatch.setattr(
        audio, "list_sources", lambda: [audio.Source("b", "Built-in", "builtin", False)]
    )
    assert audio.resolve_sources("  BuiltIn ".replace("BuiltIn", "builtin"))[0] == "b"
