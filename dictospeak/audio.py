"""Microphone capture, WAV inspection and upload encoding.

Everything here shells out to system tools (pw-record / parecord / arecord / ffmpeg) so that
dictospeak has no compiled dependencies. Nothing in this module imports the OpenAI SDK.

Design notes grounded in measurements on Fedora 44 / PipeWire:
  * pw-record produces its first samples ~65 ms after exec, so a short warm-up before telling the
    user "recording" is enough to stop the first word being clipped.
  * pw-record finalises a correct RIFF header on both SIGINT and SIGTERM, but we repair the header
    anyway because a killed or crashed recorder leaves the size fields at zero.
  * `audioop` was removed in Python 3.13, so RMS is computed here with `array` + arithmetic.
"""

from __future__ import annotations

import array
import contextlib
import os
import shutil
import signal
import struct
import subprocess
import sys
import time
import wave
from dataclasses import dataclass
from pathlib import Path

# A quiet room measures RMS ~5 on this hardware; speech is in the hundreds to low thousands.
# 30 is comfortably above room tone and far below even quiet speech.
DEFAULT_SILENCE_RMS = 30

# Below this, encoding to Opus costs more latency than the smaller upload saves on a decent link.
ENCODE_THRESHOLD_BYTES = 1_000_000  # ~30 s of 16 kHz mono s16


class AudioError(RuntimeError):
    """Recording could not be started or produced nothing usable."""


@dataclass(frozen=True)
class Recording:
    """A finished capture, with enough analysis to decide whether it is worth uploading."""

    path: Path
    duration_s: float
    rms: int
    peak: int
    sample_rate: int
    backend: str

    @property
    def is_silent(self) -> bool:
        return self.rms < DEFAULT_SILENCE_RMS

    @property
    def size_bytes(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0


# --------------------------------------------------------------------------- backends


def _pw_record(path: Path, rate: int, channels: int, source: str | None) -> list[str]:
    cmd = ["pw-record", "--rate", str(rate), "--channels", str(channels), "--format", "s16"]
    if source:
        cmd += ["--target", source]
    return [*cmd, str(path)]


def _parecord(path: Path, rate: int, channels: int, source: str | None) -> list[str]:
    cmd = [
        "parecord",
        "--file-format=wav",
        f"--rate={rate}",
        f"--channels={channels}",
        "--format=s16le",
    ]
    if source:
        cmd.append(f"--device={source}")
    return [*cmd, str(path)]


def _arecord(path: Path, rate: int, channels: int, source: str | None) -> list[str]:
    cmd = ["arecord", "-f", "S16_LE", "-r", str(rate), "-c", str(channels), "-t", "wav"]
    if source:
        cmd += ["-D", source]
    return [*cmd, str(path)]


BACKENDS = {"pw-record": _pw_record, "parecord": _parecord, "arecord": _arecord}
BACKEND_ORDER = ("pw-record", "parecord", "arecord")


def available_backends() -> list[str]:
    return [b for b in BACKEND_ORDER if shutil.which(b)]


def pick_backend(preference: str = "auto") -> str:
    """Return the name of the recording backend to use, honouring an explicit preference."""
    found = available_backends()
    if not found:
        raise AudioError(
            "No recording tool found. Install one of: pipewire-utils (pw-record), "
            "pulseaudio-utils (parecord), alsa-utils (arecord)."
        )
    if preference != "auto":
        if preference not in BACKENDS:
            raise AudioError(f"Unknown audio backend {preference!r}; choose from {list(BACKENDS)}")
        if preference not in found:
            raise AudioError(f"Requested audio backend {preference!r} is not installed.")
        return preference
    return found[0]


# --------------------------------------------------------------------------- WAV utilities


def repair_wav_header(path: Path) -> bool:
    """Fix the RIFF/data size fields of a WAV whose writer was killed before finalising.

    pw-record normally finalises correctly, but a SIGKILL (or a crash mid-capture) leaves the two
    little-endian size fields at 0, which makes the file unreadable by `wave` and by the API.
    Returns True if the header was rewritten.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size < 44:
        return False

    with path.open("r+b") as fh:
        head = fh.read(44)
        if head[0:4] != b"RIFF" or head[8:12] != b"WAVE":
            return False
        riff_size = struct.unpack_from("<I", head, 4)[0]
        data_size = struct.unpack_from("<I", head, 40)[0]
        want_riff = size - 8
        want_data = size - 44
        # Only touch the file when the recorded values are obviously wrong.
        if riff_size == want_riff and data_size == want_data:
            return False
        if head[36:40] != b"data":
            # Non-canonical layout (extra chunks); leave it alone rather than corrupt it.
            return False
        fh.seek(4)
        fh.write(struct.pack("<I", want_riff))
        fh.seek(40)
        fh.write(struct.pack("<I", want_data))
        fh.flush()
        os.fsync(fh.fileno())
    return True


def _rms_and_peak(samples: array.array, stride: int) -> tuple[int, int]:
    """RMS and peak amplitude over a strided subsample.

    Striding keeps this at a few milliseconds even for multi-minute captures; for a
    silence check we do not need every sample.
    """
    n = len(samples)
    if n == 0:
        return 0, 0
    view = samples[::stride] if stride > 1 else samples
    if not view:
        return 0, 0
    total = 0
    peak = 0
    for v in view:
        total += v * v
        av = -v if v < 0 else v
        if av > peak:
            peak = av
    return int((total / len(view)) ** 0.5), peak


def analyse_wav(path: Path, max_samples: int = 200_000) -> tuple[float, int, int, int]:
    """Return (duration_s, rms, peak, sample_rate) for a 16-bit PCM WAV."""
    with contextlib.closing(wave.open(str(path), "rb")) as w:
        rate = w.getframerate()
        frames = w.getnframes()
        width = w.getsampwidth()
        channels = w.getnchannels()
        if width != 2:
            # We always record s16; anything else we accept but do not analyse.
            return (frames / rate if rate else 0.0), 0, 0, rate
        raw = w.readframes(frames)

    samples = array.array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    if sys.byteorder == "big":
        samples.byteswap()

    duration = frames / rate if rate else 0.0
    total = len(samples)
    stride = max(1, (total // max_samples) or 1) * max(1, channels)
    rms, peak = _rms_and_peak(samples, stride)
    return duration, rms, peak, rate


# --------------------------------------------------------------------------- encoding


def encode_for_upload(path: Path, mode: str = "auto", bitrate_kbps: int = 32) -> tuple[Path, bool]:
    """Optionally transcode a WAV to Ogg/Opus to cut upload time.

    Returns (path_to_upload, was_encoded). Falls back to the original WAV whenever ffmpeg is
    missing or the encode fails — a slower upload always beats a failed dictation.

    `auto` only encodes files above ENCODE_THRESHOLD_BYTES: below that the ~1 s ffmpeg round trip
    costs more than the bytes it saves.
    """
    if mode == "wav":
        return path, False
    if not shutil.which("ffmpeg"):
        return path, False
    try:
        size = path.stat().st_size
    except OSError:
        return path, False
    if mode == "auto" and size < ENCODE_THRESHOLD_BYTES:
        return path, False

    out = path.with_suffix(".ogg")
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(path),
        "-c:a",
        "libopus",
        "-b:a",
        f"{bitrate_kbps}k",
        "-application",
        "voip",
        str(out),
    ]
    try:
        subprocess.run(
            cmd, check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
    except (subprocess.SubprocessError, OSError):
        with contextlib.suppress(OSError):
            out.unlink()
        return path, False
    if not out.exists() or out.stat().st_size == 0:
        with contextlib.suppress(OSError):
            out.unlink()
        return path, False
    return out, True


# --------------------------------------------------------------------------- recorder


class Recorder:
    """Runs a capture subprocess and turns it into a `Recording`.

    The PID is written to `pid_path` so a separate `dictospeak` invocation (the second hotkey press,
    which is a different process) can stop a recording it did not start.
    """

    def __init__(
        self,
        wav_path: Path,
        pid_path: Path,
        *,
        backend: str = "auto",
        rate: int = 16000,
        channels: int = 1,
        source: str | None = None,
        warmup_ms: int = 150,
    ) -> None:
        self.wav_path = wav_path
        self.pid_path = pid_path
        self.backend = pick_backend(backend)
        self.rate = rate
        self.channels = channels
        self.source = source
        self.warmup_ms = warmup_ms
        self._proc: subprocess.Popen | None = None

    def start(self) -> int:
        """Spawn the capture process, wait out the mic warm-up, and return its PID."""
        self.wav_path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            self.wav_path.unlink()

        cmd = BACKENDS[self.backend](self.wav_path, self.rate, self.channels, self.source)
        try:
            self._proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True
            )
        except OSError as exc:
            raise AudioError(f"Could not start {self.backend}: {exc}") from exc

        # Wait until the backend has actually produced audio bytes, bounded by warmup_ms.
        deadline = time.monotonic() + max(self.warmup_ms, 50) / 1000
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                err = (self._proc.stderr.read() or b"").decode("utf-8", "replace").strip()
                raise AudioError(f"{self.backend} exited immediately: {err or 'no output'}")
            try:
                if self.wav_path.stat().st_size > 44:
                    break
            except OSError:
                pass
            time.sleep(0.005)

        self.pid_path.parent.mkdir(parents=True, exist_ok=True)
        self.pid_path.write_text(f"{self._proc.pid}\n{self.backend}\n")
        return self._proc.pid

    def stop(self, timeout: float = 5.0) -> Recording:
        """Stop the capture cleanly and analyse the result."""
        pid = self._proc.pid if self._proc else _read_pid(self.pid_path)
        if pid:
            stop_pid(pid, timeout=timeout)
        with contextlib.suppress(OSError):
            self.pid_path.unlink()

        if not self.wav_path.exists():
            raise AudioError("Recorder produced no file — is a microphone connected?")
        repair_wav_header(self.wav_path)
        try:
            duration, rms, peak, rate = analyse_wav(self.wav_path)
        except (wave.Error, EOFError) as exc:
            raise AudioError(f"Recording is not a readable WAV: {exc}") from exc
        return Recording(self.wav_path, duration, rms, peak, rate, self.backend)


def _read_pid(pid_path: Path) -> int | None:
    try:
        return int(pid_path.read_text().splitlines()[0].strip())
    except (OSError, ValueError, IndexError):
        return None


def stop_pid(pid: int, timeout: float = 5.0) -> None:
    """SIGINT a recorder and wait for it to finalise; escalate if it will not go."""
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        deadline = time.monotonic() + (timeout if sig is signal.SIGINT else 1.0)
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.02)


def is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
