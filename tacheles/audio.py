"""Microphone capture, WAV inspection and upload encoding.

Everything here shells out to system tools (pw-record / parecord / arecord / ffmpeg) so that
tacheles has no compiled dependencies. Nothing in this module imports the OpenAI SDK.

Design notes grounded in measurements on Fedora 44 / PipeWire:
  * pw-record writes its first bytes ~40 ms after exec, but an ALSA capture node emits exact
    zeros for roughly its first 190 ms before real room tone appears. The warm-up covers that,
    otherwise the opening word lands in digital silence.
  * A capture device that is present but dead — a Bluetooth headset in A2DP, whose microphone
    only carries audio in HFP — records zeros forever without erroring. That is indistinguishable
    from a working mic during warm-up and is why `Recorder` verifies signal and fails over.
  * pw-record finalises a correct RIFF header on both SIGINT and SIGTERM, but we repair the header
    anyway because a killed or crashed recorder leaves the size fields at zero.
  * `audioop` was removed in Python 3.13, so RMS is computed here with `array` + arithmetic.

Neither Windows nor macOS has a recording tool to shell out to, so the device and recorder
functions below hand over to that platform's audio module, which records through PortAudio inside
`tacheles run`. The WAV analysis, the silence guard and the device-choice rules in resolve_sources
are shared by all three.
"""

from __future__ import annotations

import array
import contextlib
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import wave
from dataclasses import dataclass
from pathlib import Path

from . import host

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


# --------------------------------------------------------------------------- input devices


@dataclass(frozen=True)
class Source:
    """One capture device, as the recording backends address it."""

    name: str  # node.name — what goes after --target / --device / -D
    description: str
    kind: str  # builtin | usb | bluetooth | other
    is_default: bool = False

    @property
    def label(self) -> str:
        return self.description or self.name


def _classify(props: dict) -> str:
    """Which physical class of microphone this is.

    Bluetooth headsets are the reason this exists. Their microphone only carries audio in the
    HFP/HSP profile; while the earbuds are playing music over A2DP the input node still exists,
    still enumerates, and still accepts a recording — it simply returns digital silence. A
    dictation tool must not follow the system default onto a device that behaves like that.
    """
    name = str(props.get("node.name") or "")
    if name.startswith("bluez") or any(k.startswith("api.bluez5") for k in props):
        return "bluetooth"
    if props.get("bluez5.loopback"):
        return "bluetooth"
    bus = str(props.get("device.bus") or "")
    if props.get("device.api") == "alsa":
        return "usb" if bus == "usb" else "builtin"
    return "other"


def list_sources() -> list[Source]:
    """Every capture device PipeWire knows about, built-in microphones first.

    Falls back to `pactl` where pw-dump is unavailable, and returns [] rather than raising: a
    machine with neither still records fine against the system default.
    """
    if (plat := host.module("audio")) is not None:
        return plat.list_sources()
    sources = _sources_from_pw_dump()
    if not sources:
        sources = _sources_from_pactl()
    default = default_source_name()
    ordering = {"builtin": 0, "usb": 1, "other": 2, "bluetooth": 3}
    sources = [Source(s.name, s.description, s.kind, s.name == default) for s in sources if s.name]
    return sorted(sources, key=lambda s: (ordering.get(s.kind, 9), s.description.lower()))


def _sources_from_pw_dump() -> list[Source]:
    out = _run(["pw-dump"])
    if not out:
        return []
    try:
        nodes = json.loads(out)
    except (json.JSONDecodeError, ValueError):
        return []
    found = []
    for obj in nodes:
        if not isinstance(obj, dict):
            continue
        props = ((obj.get("info") or {}).get("props")) or {}
        if props.get("media.class") != "Audio/Source":
            continue
        found.append(
            Source(
                str(props.get("node.name") or ""),
                str(props.get("node.description") or props.get("node.nick") or ""),
                _classify(props),
            )
        )
    return found


def _sources_from_pactl() -> list[Source]:
    out = _run(["pactl", "list", "sources", "short"])
    found = []
    for line in (out or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name = parts[1]
        kind = "bluetooth" if name.startswith("bluez") else "builtin" if "alsa" in name else "other"
        found.append(Source(name, name, kind))
    return found


def default_source_name() -> str | None:
    """The system default source, as `@DEFAULT_SOURCE@` would resolve it."""
    if (plat := host.module("audio")) is not None:
        return plat.default_source_name()
    out = _run(["pactl", "get-default-source"])
    return (out or "").strip() or None


def _run(cmd: list[str], timeout: float = 4.0) -> str | None:
    if not shutil.which(cmd[0]):
        return None
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout if res.returncode == 0 else None


def probe_source(name: str | None, ms: int = 500, backend: str = "auto") -> tuple[bool, int]:
    """Record briefly from one device and report (produced_signal, peak_amplitude).

    Used by `tacheles mics` to answer the only question that matters about a microphone you are
    about to trust: does anything at all come out of it?
    """
    if (plat := host.module("audio")) is not None:
        return plat.probe_source(name, ms)
    try:
        chosen = pick_backend(backend)
    except AudioError:
        return False, 0
    with tempfile.TemporaryDirectory(prefix="tacheles-probe-") as tmp:
        path = Path(tmp) / "probe.wav"
        cmd = BACKENDS[chosen](path, 16000, 1, name)
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
            )
        except OSError:
            return False, 0
        deadline = time.monotonic() + ms / 1000
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.01)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(proc.pid, signal.SIGINT)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=1.0)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(proc.pid, signal.SIGKILL)
        repair_wav_header(path)
        try:
            _, _, peak, _ = analyse_wav(path)
        except (wave.Error, EOFError, OSError):
            return False, 0
        return peak > 0, peak


def resolve_sources(value: str | None) -> list[str]:
    """Turn the configured `audio.source` into an ordered list of candidates to try.

      ""/"default"  the system default, then anything built in as a safety net
      "builtin"     built-in microphones, then the system default
      "<node.name>" that device, then built-ins, then the default

    Returning a list rather than one name is the whole point: the first candidate is only a
    preference, and the recorder falls through to the next if it produces no signal.
    """
    # Stripped only for the keyword comparison below. A device name is used exactly as given:
    # MME truncates names to 31 characters and the 31st is often a space, so stripping the value
    # produces a name that matches no device at all.
    value = value or ""
    keyword = value.strip().lower()
    devices = list_sources()
    builtin = [s.name for s in devices if s.kind == "builtin"]
    default = default_source_name()

    if keyword in ("", "default", "auto"):
        head = [default] if default else []
    elif keyword == "builtin":
        head = builtin
    else:
        # An explicit device may be unplugged; keep it first but do not depend on it.
        head = [value]

    ordered = [*head, *builtin, *([default] if default else [])]
    seen: set[str] = set()
    out = []
    for name in ordered:
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    # An empty list means "let the backend pick", which is the old behaviour.
    return out


def recording_candidates(audio_cfg: dict) -> list[str]:
    """The devices to try, from `audio.source` and `audio.fallback`.

    One place, because getting it wrong is silent and total: `source` holds a *selector* —
    "builtin", "default", or a device name — and handing "builtin" straight to a recorder asks
    for a device of that name, which nothing is called. With fallback off, every caller that
    skipped resolution recorded from nothing at all, and `tacheles calibrate` did so even with
    fallback on, because it never asked for candidates.

    Fallback decides how many of the resolved devices to keep, not whether to resolve at all.
    """
    resolved = resolve_sources(audio_cfg.get("source"))
    if audio_cfg.get("fallback", True):
        return resolved
    return resolved[:1]


def available_backends() -> list[str]:
    if (plat := host.module("audio")) is not None:
        return [plat.BACKEND] if plat.available() else []
    return [b for b in BACKEND_ORDER if shutil.which(b)]


def pick_backend(preference: str = "auto") -> str:
    """Return the name of the recording backend to use, honouring an explicit preference."""
    if (plat := host.module("audio")) is not None:
        return plat.pick_backend(preference)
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


def has_signal(path: Path, skip_bytes: int = 44) -> bool:
    """Whether the capture so far contains any non-zero sample.

    Deliberately reads raw bytes rather than going through `wave`: the header of a recording still
    in progress has zeroed size fields, so `wave` refuses it. Any non-zero byte after the header
    is enough — this answers "is this device alive", not "is anyone speaking".
    """
    try:
        with path.open("rb") as fh:
            fh.seek(skip_bytes)
            while chunk := fh.read(65536):
                if any(chunk):
                    return True
    except OSError:
        return False
    return False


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


# A take counts as speech when its loud parts stand this far above its own quiet parts, even if
# the whole clip averages below `silence_rms`. Measured 2026-12-06 on the laptop mic at a 29 %
# input volume: background level 1, speech 68-153, the clip average 40, so the average-only
# check rejected every take as silence. Room tone alone stays within about 3x of its floor.
SPEECH_WINDOW_MS = 30
SPEECH_RATIO = 6
SPEECH_MIN_LEVEL = 8  # below this the "loud" windows are still digital near-silence

# Quiet takes are amplified for upload (never the saved file) until their peak reaches this.
BOOST_TARGET_PEAK = 16000  # about -6 dBFS
BOOST_MAX_GAIN = 60.0  # about +36 dB


def _read_mono_s16(path: Path) -> tuple[array.array, int, int]:
    with contextlib.closing(wave.open(str(path), "rb")) as w:
        rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise AudioError("only 16-bit WAV can be analysed")
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples, rate, channels


def speech_and_floor(path: Path) -> tuple[int, int]:
    """(speech, floor): the 95th and 10th percentile of 30 ms window levels.

    The whole-clip average sinks with every pause and with a quiet microphone; the loud windows
    against the quiet ones tell speech from silence at any input volume.
    """
    samples, rate, channels = _read_mono_s16(path)
    win = max(1, rate * SPEECH_WINDOW_MS // 1000) * max(1, channels)
    step = 4  # every 4th sample is plenty for a level and keeps a 10-minute take under a second
    levels = []
    for start in range(0, len(samples) - win + 1, win):
        chunk = samples[start : start + win : step]
        if chunk:
            levels.append(int((sum(v * v for v in chunk) / len(chunk)) ** 0.5))
    if not levels:
        return 0, 0
    levels.sort()
    n = len(levels)
    return levels[min(n - 1, int(n * 0.95))], levels[int(n * 0.10)]


def has_speech(speech: int, floor: int, threshold: int) -> bool:
    if speech >= threshold:
        return True
    return speech >= SPEECH_MIN_LEVEL and speech >= SPEECH_RATIO * max(floor, 1)


def boost_quiet(path: Path) -> tuple[Path, float]:
    """Write an amplified copy of a quiet WAV next to it. Returns (path, gain); gain 1.0 = as is.

    A take at a few percent of full scale is plain to hear once amplified but marginal for the
    model as recorded. The saved recording is never changed.
    """
    samples, rate, channels = _read_mono_s16(path)
    peak = max((abs(v) for v in samples), default=0)
    if peak == 0 or peak >= BOOST_TARGET_PEAK // 2:
        return path, 1.0
    gain = min(BOOST_MAX_GAIN, BOOST_TARGET_PEAK / peak)
    if gain < 1.5:
        return path, 1.0
    out = array.array("h", (max(-32768, min(32767, int(v * gain))) for v in samples))
    if sys.byteorder == "big":
        out.byteswap()
    dest = path.with_name(path.stem + ".boosted.wav")
    with contextlib.closing(wave.open(str(dest), "wb")) as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(out.tobytes())
    return dest, gain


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

    The PID is written to `pid_path` so a separate `tacheles` invocation (the second hotkey press,
    which is a different process) can stop a recording it did not start.

    On Windows and macOS, constructing one returns that platform's recorder instead: same
    arguments, same start/stop contract, but a PortAudio stream inside this process rather than a
    child process.
    """

    #: Each platform's audio module names its recorder class here.
    _RECORDERS = {"windows": "WinRecorder", "macos": "MacRecorder"}

    def __new__(cls, *args, **kwargs):
        if cls is not Recorder:
            return super().__new__(cls)
        plat = host.active()
        if plat is not None:
            module = host.module("audio")
            return getattr(module, cls._RECORDERS[plat])(*args, **kwargs)
        return super().__new__(cls)

    def __init__(
        self,
        wav_path: Path,
        pid_path: Path,
        *,
        backend: str = "auto",
        rate: int = 16000,
        channels: int = 1,
        source: str | None = None,
        warmup_ms: int = 250,
        liveness_ms: int = 400,
        candidates: list[str] | None = None,
    ) -> None:
        self.wav_path = wav_path
        self.pid_path = pid_path
        self.backend = pick_backend(backend)
        self.rate = rate
        self.channels = channels
        self.source = source
        self.warmup_ms = warmup_ms
        self.liveness_ms = liveness_ms
        # The ordered devices to try. Falls back to the single `source` (or the backend default)
        # when the caller has not resolved a list.
        self.candidates = list(candidates) if candidates else ([source] if source else [None])
        self.chosen: str | None = None
        self.rejected: list[str] = []
        self._proc: subprocess.Popen | None = None

    def start(self) -> int:
        """Spawn the capture process, verify the device is actually live, and return its PID.

        A microphone that returns digital silence is the failure this works around: a Bluetooth
        headset in A2DP still exposes a capture node, still accepts a recording, and yields
        nothing but zeros. Detecting that at *stop* time means the dictation is already lost, so
        each candidate is checked for signal here and abandoned within half a second if dead.
        """
        self.wav_path.parent.mkdir(parents=True, exist_ok=True)
        last_error: str | None = None

        for index, candidate in enumerate(self.candidates):
            with contextlib.suppress(OSError):
                self.wav_path.unlink()
            try:
                pid = self._spawn(candidate)
            except AudioError as exc:
                last_error = str(exc)
                continue

            # Waiting for real audio doubles as the warm-up: returning the moment the first
            # non-zero sample lands is both the liveness proof and the guarantee that the opening
            # word is not spoken into the node's initial run of digital silence.
            live = self._wait_for_signal()
            # The last candidate is used whatever it reports: a wrong guess about liveness must
            # never lose a recording the user is already speaking into.
            if live or index == len(self.candidates) - 1:
                self.chosen = candidate
                try:
                    self.pid_path.parent.mkdir(parents=True, exist_ok=True)
                    self.pid_path.write_text(f"{pid}\n{self.backend}\n{candidate or ''}\n")
                except OSError as exc:
                    # The capture process is recording at this point, and this file is the only
                    # thing that would have told the next `tacheles toggle` which process to stop.
                    # Letting this propagate left a live microphone owned by a pid nothing could
                    # look up, for the rest of the session. It is killed rather than asked
                    # politely: there is no recording to salvage, only a microphone to shut.
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.kill(pid, signal.SIGKILL)
                    self._proc = None
                    raise AudioError(
                        f"Recording could not be started: {self.pid_path} could not be "
                        f"written ({exc}). The microphone has been closed."
                    ) from exc
                return pid

            self.rejected.append(candidate or "default")
            # SIGKILL, not a polite stop: this capture is being thrown away, and a dead Bluetooth
            # node can sit on SIGINT long enough to add seconds before the real microphone starts.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)

        raise AudioError(last_error or "No microphone produced any audio.")

    def _spawn(self, candidate: str | None) -> int:
        cmd = BACKENDS[self.backend](self.wav_path, self.rate, self.channels, candidate)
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
        return self._proc.pid

    def _wait_for_signal(self) -> bool:
        """True once any non-zero sample appears, False if the device stays silent.

        Measured on Fedora 44 / PipeWire: an ALSA capture node emits exact zeros for its first
        ~190 ms and only then real room tone, so a verdict before ~250 ms would reject working
        microphones. A dead node emits zeros indefinitely. The window below separates the two.
        """
        deadline = time.monotonic() + max(self.liveness_ms, self.warmup_ms) / 1000
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                return False
            if has_signal(self.wav_path):
                return True
            time.sleep(0.01)
        return False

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
    if (plat := host.module("audio")) is not None:
        # The recording is a stream in this process, not a child, so it is stopped through the
        # registry. Never os.kill on Windows: it terminates the target whatever the signal.
        plat.stop_pid(pid, timeout)
        return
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
    if (plat := host.module("audio")) is not None:
        # os.kill(pid, 0) would not test the process on Windows, it would end it.
        return plat.is_running(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
