import struct
import wave

from dictospeak import audio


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
