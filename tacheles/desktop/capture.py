"""Recording through PortAudio (the `sounddevice` package), for Windows and macOS.

Linux records with a child process (pw-record) that a second hotkey press, a different process,
stops by PID. Here the capture runs inside `tacheles run`, which owns the hotkey, so a recording
is a PortAudio stream in this process. It is registered under a token that stands in for the PID:
`Session` writes that token to the state and pid files exactly as on Linux, and `stop_pid` /
`is_running` look it up, so the shared state machine in session.py is unchanged.

The device rules are the Linux ones, because the choice itself is made by audio.resolve_sources:
built-in microphones first, the system default only as a fallback (a Bluetooth headset that
connects takes over the default and may deliver nothing but zeros), every candidate checked for a
non-zero sample and abandoned for the next if it has none, and the last candidate kept whatever it
reports, because a wrong liveness verdict must never lose a recording.

What a `Policy` supplies is the part that is really per-platform: which host API to record
through, how to read a device name, how the system default is found, and how to ask whether
another process is still alive.
"""

from __future__ import annotations

import contextlib
import os
import queue
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .. import audio as core

BACKEND = "sounddevice"

# A stream that has delivered nothing for this long has lost its device (unplugged, or a
# Bluetooth headset that switched profile). PortAudio hands over a buffer every few tens of ms.
STALL_S = 2.0

# PortAudio enumerates once, when it initialises. Re-scanning closes every stream, so it is done
# at most this often and never while a recording is open.
REFRESH_EVERY_S = 2.0

_ACTIVE: dict[int, _Capture] = {}
#: A write error found by whichever closer got there first, kept for the recorder that reports.
_LOST_ERRORS: dict[Path, str] = {}
_LOCK = threading.Lock()
# Guards PortAudio re-initialisation against a query running on another thread.
_PA_LOCK = threading.RLock()
_last_refresh = 0.0


class Policy(Protocol):
    """What capture.py needs to know about one platform's audio stack."""

    #: Lower-case name fragments of input devices that are not microphones.
    pseudo: tuple[str, ...]

    def host_apis(self, sd) -> tuple[int | None, int | None]:
        """(the host API to record through, the one that knows full device names or None)."""

    def classify(self, name: str) -> str:
        """builtin | usb | bluetooth | loopback | other, from the device name."""

    def match_name(self, full: str, names: list[str]) -> str | None:
        """The recording API's name for a device named `full` on the naming API."""

    def process_alive(self, pid: int) -> bool:
        """Whether another process exists, asked without disturbing it."""


def sounddevice():
    """Import sounddevice, or raise AudioError saying why it cannot be used."""
    try:
        import sounddevice
    except (ImportError, OSError) as exc:
        raise core.AudioError(f"PortAudio could not be loaded: {exc}") from exc
    return sounddevice


def available() -> bool:
    try:
        sounddevice()
    except core.AudioError:
        return False
    return True


def pick_backend(preference: str, platform_name: str) -> str:
    if preference not in ("auto", BACKEND):
        raise core.AudioError(
            f"Audio backend {preference!r} does not exist on {platform_name}; "
            f'use "auto" or "{BACKEND}".'
        )
    sounddevice()
    return BACKEND


# --------------------------------------------------------------------------- devices


def _inputs(sd, policy: Policy) -> list[dict]:
    """Input devices of the recording host API, without the pseudo-devices."""
    api, _ = policy.host_apis(sd)
    found = []
    for d in sd.query_devices():
        if int(d.get("max_input_channels") or 0) < 1:
            continue
        if api is not None and d.get("hostapi") != api:
            continue
        name = str(d.get("name") or "")
        if not name or name.lower().startswith(policy.pseudo):
            continue
        found.append(d)
    return found


def _refresh(sd) -> None:
    """Re-scan the devices, so a headset plugged in after `tacheles run` started appears."""
    global _last_refresh
    if _ACTIVE or time.monotonic() - _last_refresh < REFRESH_EVERY_S:
        return
    with _PA_LOCK:
        with contextlib.suppress(Exception):
            sd._terminate()  # noqa: SLF001 - sounddevice documents these for re-scanning
        if getattr(sd, "_initialized", 1) == 0:
            with contextlib.suppress(Exception):
                sd._initialize()  # noqa: SLF001
        _last_refresh = time.monotonic()


def list_sources(policy: Policy) -> list[core.Source]:
    """Every microphone, built-in first, in the shape audio.list_sources returns on Linux."""
    try:
        sd = sounddevice()
        _refresh(sd)
        with _PA_LOCK:
            devices = _inputs(sd, policy)
    except Exception:  # noqa: BLE001 - no PortAudio means "use the default", as with no pw-dump
        return []
    default = default_source_name(policy)
    sources: list[core.Source] = []
    seen: set[str] = set()
    for d in devices:
        name = str(d["name"])
        if name in seen:
            continue
        seen.add(name)
        sources.append(core.Source(name, name, policy.classify(name), name == default))
    ordering = {"builtin": 0, "usb": 1, "other": 2, "bluetooth": 3}
    return sorted(sources, key=lambda s: (ordering.get(s.kind, 9), s.description.lower()))


def default_source_name(policy: Policy) -> str | None:
    """The device the system records from by default, named as the recording API names it."""
    try:
        sd = sounddevice()
        with _PA_LOCK:
            api, naming = policy.host_apis(sd)
            names = [str(d["name"]) for d in _inputs(sd, policy)]
            full = None
            for which in (naming, api):
                if which is None:
                    continue
                index = sd.query_hostapis(which).get("default_input_device")
                if index is not None and index >= 0:
                    full = str(sd.query_devices(index)["name"])
                    break
    except Exception:  # noqa: BLE001
        return None
    return policy.match_name(full, names) if full else None


def _device_index(sd, policy: Policy, name: str | None) -> int | None:
    if name is None:
        return None  # PortAudio's default input, which follows the system default
    with _PA_LOCK:
        for d in _inputs(sd, policy):
            if d["name"] == name:
                return int(d["index"])
    raise core.AudioError(f"No microphone called {name!r} (unplugged?)")


# --------------------------------------------------------------------------- capture


class _Capture:
    """One PortAudio input stream, written to a WAV file as the audio arrives.

    The PortAudio callback only queues the bytes; a writer thread does the file I/O, because a
    callback that blocks makes PortAudio drop audio. `wave` rewrites the header after every
    write, so the file on disk is readable even if the process dies mid-recording.
    """

    def __init__(self, path: Path, device: str | None, rate: int, channels: int, policy: Policy):
        self.path = path
        self.device = device
        self.rate = rate
        self.channels = channels
        self.policy = policy
        self.live = False  # a non-zero sample has arrived
        self.ended = False  # PortAudio says the stream is over
        self.error: str | None = None
        self.last_data = 0.0
        self._queue: queue.Queue[bytes | None] = queue.Queue()
        self._stream = None
        self._writer: threading.Thread | None = None
        self._wav = None
        self._closed = False
        self._close_lock = threading.Lock()

    def open(self) -> None:
        sd = sounddevice()
        index = _device_index(sd, self.policy, self.device)
        try:
            wav = wave.open(str(self.path), "wb")  # noqa: SIM115 - closed by close()
            wav.setnchannels(self.channels)
            wav.setsampwidth(2)
            wav.setframerate(self.rate)
            self._wav = wav
            with _PA_LOCK:
                self._stream = sd.RawInputStream(
                    samplerate=self.rate,
                    channels=self.channels,
                    dtype="int16",
                    device=index,
                    callback=self._callback,
                    finished_callback=self._finished,
                )
            self._writer = threading.Thread(target=self._drain, name="tacheles-wav", daemon=True)
            self._writer.start()
            self.last_data = time.monotonic()
            self._stream.start()
        except Exception as exc:  # noqa: BLE001 - PortAudioError, OSError, ValueError alike
            self.close(abort=True)
            what = self.device or "the default microphone"
            raise core.AudioError(f"Could not record from {what}: {exc}") from exc

    def _callback(self, indata, frames, time_info, status) -> None:
        data = bytes(indata)
        if not self.live and any(data):
            self.live = True
        self.last_data = time.monotonic()
        self._queue.put(data)

    def _finished(self) -> None:
        self.ended = True

    def _drain(self) -> None:
        while True:
            chunk = self._queue.get()
            if chunk is None:
                return
            try:
                self._wav.writeframes(chunk)
            except Exception as exc:  # noqa: BLE001 - disk full: keep draining, report at stop
                self.error = str(exc)

    @property
    def alive(self) -> bool:
        if self._closed or self.ended:
            return False
        return time.monotonic() - self.last_data < STALL_S

    def wait_for_signal(self, seconds: float) -> bool:
        """True once a non-zero sample arrives, False if the device stays silent that long."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.live:
                return True
            if self.ended:
                return False
            time.sleep(0.01)
        return self.live

    def close(self, abort: bool = False) -> None:
        """Stop the stream and finish the file. Safe to call more than once, from any thread
        other than PortAudio's own."""
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        if self._stream is not None:
            # abort() drops what is buffered; a capture being thrown away does not need it, and a
            # dead device can make stop() wait.
            with contextlib.suppress(Exception):
                (self._stream.abort if abort else self._stream.stop)()
            with contextlib.suppress(Exception):
                self._stream.close()
        self._queue.put(None)
        if self._writer is not None:
            self._writer.join(timeout=5.0)
        if self._wav is not None:
            with contextlib.suppress(Exception):
                self._wav.close()


def close_all(path: Path) -> str | None:
    """Finish every capture writing to `path`, and return the first write error if there was one.

    The error has to come back out of here. The writer thread records it and keeps draining, so
    without this a WAV whose later writes failed looks exactly like a short recording: readable,
    plausible, and missing the end of what was said. Session would transcribe the prefix and mark
    it done.
    """
    with _LOCK:
        mine = [(token, cap) for token, cap in _ACTIVE.items() if cap.path == path]
        for token, _cap in mine:
            _ACTIVE.pop(token, None)
    error = None
    for _token, cap in mine:
        cap.close()
        error = error or cap.error
    return error


@dataclass
class PaRecorder:
    """audio.Recorder through PortAudio: the same arguments and the same start/stop contract."""

    wav_path: Path
    pid_path: Path
    policy: Policy
    platform_name: str = "this system"
    backend: str = "auto"
    rate: int = 16000
    channels: int = 1
    source: str | None = None
    warmup_ms: int = 250
    liveness_ms: int = 400
    candidates: list[str] | None = None
    chosen: str | None = field(default=None, init=False)
    rejected: list[str] = field(default_factory=list, init=False)

    @property
    def _write_error(self) -> str | None:
        return _LOST_ERRORS.pop(self.wav_path, None)

    def __post_init__(self) -> None:
        self.backend = pick_backend(self.backend, self.platform_name)
        if not self.candidates:
            self.candidates = [self.source] if self.source else [None]
        else:
            self.candidates = list(self.candidates)
        self._proc = None  # Session.stop clears this on Linux; kept so that still works

    def start(self) -> int:
        """Open each candidate in turn until one produces a non-zero sample; return the token."""
        self.wav_path.parent.mkdir(parents=True, exist_ok=True)
        close_all(self.wav_path)
        last_error: str | None = None
        for index, candidate in enumerate(self.candidates):
            with contextlib.suppress(OSError):
                self.wav_path.unlink()
            cap = _Capture(self.wav_path, candidate, self.rate, self.channels, self.policy)
            try:
                cap.open()
            except core.AudioError as exc:
                last_error = str(exc)
                continue
            live = cap.wait_for_signal(max(self.liveness_ms, self.warmup_ms) / 1000)
            if live or index == len(self.candidates) - 1:
                self.chosen = candidate
                token = os.getpid()
                with _LOCK:
                    _ACTIVE[token] = cap
                try:
                    self.pid_path.parent.mkdir(parents=True, exist_ok=True)
                    self.pid_path.write_text(f"{token}\n{self.backend}\n{candidate or ''}\n")
                except OSError as exc:
                    # The microphone is open at this point. Letting this propagate left the stream
                    # live and recording with nothing holding a reference to stop it: the caller
                    # saw start() fail and never called stop(), and stop() could not have found it
                    # anyway because it reads the token from the file that just failed to write.
                    # A hot microphone nobody can switch off is the worst outcome available here,
                    # so close it before anything else and then say what happened.
                    with _LOCK:
                        _ACTIVE.pop(token, None)
                    cap.close(abort=True)
                    raise core.AudioError(
                        f"Recording could not be started: {self.pid_path} could not be "
                        f"written ({exc}). The microphone has been closed."
                    ) from exc
                return token
            self.rejected.append(candidate or "default")
            cap.close(abort=True)
        raise core.AudioError(last_error or "No microphone produced any audio.")

    def stop(self, timeout: float = 5.0) -> core.Recording:
        """Finish the capture and analyse it, as audio.Recorder.stop does."""
        token = core._read_pid(self.pid_path)  # noqa: SLF001
        # Whichever closer got there first keeps the error; ask both.
        error = self._write_error
        if token is not None:
            error = error or stop_pid(token, self.policy, timeout)
        error = error or close_all(self.wav_path)
        with contextlib.suppress(OSError):
            self.pid_path.unlink()
        if error:
            # Raised after the file is finalised, so the partial WAV is still on disk for
            # Session to keep as a failed recording rather than silently transcribe.
            raise core.AudioError(f"Recording could not be written in full: {error}")

        if not self.wav_path.exists():
            raise core.AudioError("Recorder produced no file — is a microphone connected?")
        core.repair_wav_header(self.wav_path)
        try:
            duration, rms, peak, rate = core.analyse_wav(self.wav_path)
        except (wave.Error, EOFError) as exc:
            raise core.AudioError(f"Recording is not a readable WAV: {exc}") from exc
        return core.Recording(self.wav_path, duration, rms, peak, rate, self.backend)


def stop_pid(pid: int, policy: Policy, timeout: float = 5.0) -> str | None:
    """Stop a recording this process is making, returning its write error if it had one.

    One in another process cannot be reached through the registry and is left alone; the platform
    decides whether it can be signalled at all.
    """
    with _LOCK:
        cap = _ACTIVE.pop(pid, None)
    if cap is None:
        return None
    cap.close()
    return cap.error


def is_running(pid: int, policy: Policy) -> bool:
    if pid == os.getpid():
        with _LOCK:
            cap = _ACTIVE.get(pid)
        if cap is None:
            return False
        if cap.alive:
            return True
        # Its device went away. Finish the file now, so whoever notices can move it into the
        # kept recordings: Windows will not move a file that is still open. Keep any write error
        # where the recorder will find it, since this closer is not the one that reports.
        cap.close()
        if cap.error:
            _LOST_ERRORS[cap.path] = cap.error
        return False
    return policy.process_alive(pid)


def probe_source(name: str | None, policy: Policy, ms: int = 500) -> tuple[bool, int]:
    """Record briefly from one device: (produced_signal, peak), as audio.probe_source."""
    with tempfile.TemporaryDirectory(prefix="tacheles-probe-") as tmp:
        path = Path(tmp) / "probe.wav"
        cap = _Capture(path, name, 16000, 1, policy)
        try:
            cap.open()
        except core.AudioError:
            return False, 0
        time.sleep(ms / 1000)
        cap.close()
        try:
            _, _, peak, _ = core.analyse_wav(path)
        except (wave.Error, EOFError, OSError):
            return False, 0
        return peak > 0, peak
