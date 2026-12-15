"""Microphones and recording on Windows, through PortAudio (the `sounddevice` package).

Linux records with a child process (pw-record) that a second hotkey press, a different process,
stops by PID. On Windows the capture runs inside `tacheles run`, which owns the hotkey, so a
recording here is a PortAudio stream in this process. It is registered under a token that stands
in for the PID: `Session` writes that token to the state and pid files exactly as on Linux, and
`stop_pid` / `is_running` look it up, so the shared state machine in session.py is unchanged.

The device rules are the Linux ones, because the choice itself is made by audio.resolve_sources:
built-in microphones first, the system default only as a fallback (a Bluetooth headset that
connects takes over the default and may deliver nothing but zeros), every candidate checked for a
non-zero sample and abandoned for the next if it has none, and the last candidate kept whatever
it reports, because a wrong liveness verdict must never lose a recording.

Devices are opened by name through the MME host API, which records 16 kHz mono 16-bit from any
microphone and leaves the resampling to Windows. MME cuts names to 31 characters; the default
device's full name comes from WASAPI and is matched on that prefix.

Nothing here has been run against real Windows audio hardware yet. The tests drive it with a fake
PortAudio, and windows-latest in CI has no microphone.
"""

from __future__ import annotations

import contextlib
import os
import queue
import tempfile
import threading
import time
import wave
from pathlib import Path

from .. import audio as core

BACKEND = "sounddevice"

# MME reports at most this many characters of a device name.
MME_NAME_LEN = 31

# A stream that has delivered nothing for this long has lost its device (unplugged, or a
# Bluetooth headset that switched profile). MME hands over a buffer every few tens of ms.
STALL_S = 2.0

# Names that are not microphones: the sound mappers stand in for "the default", the rest play
# back whatever the speakers are playing.
_PSEUDO = ("microsoft sound mapper", "primary sound capture driver")
_LOOPBACK = ("stereo mix", "what u hear", "wave out mix", "loopback")
_BLUETOOTH = ("hands-free", "handsfree", "bluetooth", "airpods", "buds")
_USB = ("usb", "webcam", "camera", "brio", "c920", "c922", "yeti")
_BUILTIN = (
    "microphone array",
    "internal",
    "built-in",
    "realtek",
    "intel",
    "smart sound",
    "high definition audio",
    "conexant",
    "synaptics",
    "cirrus",
    "amd audio",
)

_ACTIVE: dict[int, _Capture] = {}
_LOCK = threading.Lock()
# Guards PortAudio re-initialisation against a query running on another thread.
_PA_LOCK = threading.RLock()
_last_refresh = 0.0


def _sd():
    """Import sounddevice, or raise AudioError saying why it cannot be used."""
    try:
        import sounddevice
    except (ImportError, OSError) as exc:
        raise core.AudioError(f"PortAudio could not be loaded: {exc}") from exc
    return sounddevice


def available() -> bool:
    try:
        _sd()
    except core.AudioError:
        return False
    return True


def pick_backend(preference: str = "auto") -> str:
    if preference not in ("auto", BACKEND):
        raise core.AudioError(
            f'Audio backend {preference!r} does not exist on Windows; use "auto" or "{BACKEND}".'
        )
    _sd()
    return BACKEND


# --------------------------------------------------------------------------- devices


def classify(name: str) -> str:
    """builtin | usb | bluetooth | loopback | other, from the device name.

    Windows does not say through PortAudio what bus a microphone is on, so this reads the name.
    It is a heuristic and `tacheles mics --set` overrides it; what matters most is that a
    hands-free headset is never taken for the built-in microphone.
    """
    low = name.lower()
    if any(h in low for h in _LOOPBACK):
        return "loopback"
    if any(h in low for h in _BLUETOOTH):
        return "bluetooth"
    if any(h in low for h in _USB):
        return "usb"
    if any(h in low for h in _BUILTIN):
        return "builtin"
    return "other"


def _hostapis(sd) -> tuple[int | None, int | None]:
    """(MME index, WASAPI index), either None when absent."""
    mme = wasapi = None
    for index, api in enumerate(sd.query_hostapis()):
        name = str(api.get("name") or "")
        if name == "MME":
            mme = index
        elif "WASAPI" in name:
            wasapi = index
    if mme is None:
        with contextlib.suppress(Exception):
            mme = int(sd.default.hostapi)
    return mme, wasapi


def _inputs(sd) -> list[dict]:
    """Input devices of the MME host API, without the pseudo-devices."""
    mme, _ = _hostapis(sd)
    found = []
    for d in sd.query_devices():
        if int(d.get("max_input_channels") or 0) < 1:
            continue
        if mme is not None and d.get("hostapi") != mme:
            continue
        name = str(d.get("name") or "")
        if not name or name.lower().startswith(_PSEUDO):
            continue
        found.append(d)
    return found


def _refresh(sd) -> None:
    """Re-scan the devices.

    PortAudio enumerates once, when it initialises, so a headset plugged in after `tacheles run`
    started would otherwise never appear. Re-initialising closes every stream, so it is skipped
    while a recording is open, and done at most every two seconds.
    """
    global _last_refresh
    if _ACTIVE or time.monotonic() - _last_refresh < 2.0:
        return
    with _PA_LOCK:
        with contextlib.suppress(Exception):
            sd._terminate()  # noqa: SLF001 - sounddevice documents these for re-scanning
        if getattr(sd, "_initialized", 1) == 0:
            with contextlib.suppress(Exception):
                sd._initialize()  # noqa: SLF001
        _last_refresh = time.monotonic()


def match_name(full: str, names: list[str]) -> str | None:
    """The MME name for a full device name: exact, else the longest name it starts with."""
    if full in names:
        return full
    prefixed = [n for n in names if n and full.startswith(n)]
    return max(prefixed, key=len) if prefixed else None


def list_sources() -> list[core.Source]:
    """Every microphone, built-in first, in the same shape audio.list_sources returns on Linux."""
    try:
        sd = _sd()
        _refresh(sd)
        with _PA_LOCK:
            devices = _inputs(sd)
    except Exception:  # noqa: BLE001 - no PortAudio means "use the default", as with no pw-dump
        return []
    default = default_source_name()
    sources: list[core.Source] = []
    seen: set[str] = set()
    for d in devices:
        name = str(d["name"])
        if name in seen:
            continue
        seen.add(name)
        sources.append(core.Source(name, name, classify(name), name == default))
    ordering = {"builtin": 0, "usb": 1, "other": 2, "bluetooth": 3}
    return sorted(sources, key=lambda s: (ordering.get(s.kind, 9), s.description.lower()))


def default_source_name() -> str | None:
    """The device Windows records from by default, by its MME name; None when unknown."""
    try:
        sd = _sd()
        with _PA_LOCK:
            mme, wasapi = _hostapis(sd)
            names = [str(d["name"]) for d in _inputs(sd)]
            full = None
            for api in (wasapi, mme):
                if api is None:
                    continue
                index = sd.query_hostapis(api).get("default_input_device")
                if index is not None and index >= 0:
                    full = str(sd.query_devices(index)["name"])
                    break
    except Exception:  # noqa: BLE001
        return None
    return match_name(full, names) if full else None


def _device_index(sd, name: str | None) -> int | None:
    if name is None:
        return None  # PortAudio's default input, which follows the Windows default
    with _PA_LOCK:
        for d in _inputs(sd):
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

    def __init__(self, path: Path, device: str | None, rate: int, channels: int) -> None:
        self.path = path
        self.device = device
        self.rate = rate
        self.channels = channels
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
        sd = _sd()
        index = _device_index(sd, self.device)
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


def _close_all(path: Path) -> None:
    """Finish every capture writing to `path`, including one whose pid file is already gone."""
    with _LOCK:
        mine = [(token, cap) for token, cap in _ACTIVE.items() if cap.path == path]
        for token, _cap in mine:
            _ACTIVE.pop(token, None)
    for _token, cap in mine:
        cap.close()


class WinRecorder:
    """audio.Recorder for Windows: the same arguments and the same start/stop contract."""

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
        self.candidates = list(candidates) if candidates else ([source] if source else [None])
        self.chosen: str | None = None
        self.rejected: list[str] = []
        self._proc = None  # Session.stop clears this on Linux; kept so that still works

    def start(self) -> int:
        """Open each candidate in turn until one produces a non-zero sample; return the token."""
        self.wav_path.parent.mkdir(parents=True, exist_ok=True)
        _close_all(self.wav_path)
        last_error: str | None = None
        for index, candidate in enumerate(self.candidates):
            with contextlib.suppress(OSError):
                self.wav_path.unlink()
            cap = _Capture(self.wav_path, candidate, self.rate, self.channels)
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
                self.pid_path.parent.mkdir(parents=True, exist_ok=True)
                self.pid_path.write_text(f"{token}\n{self.backend}\n{candidate or ''}\n")
                return token
            self.rejected.append(candidate or "default")
            cap.close(abort=True)
        raise core.AudioError(last_error or "No microphone produced any audio.")

    def stop(self, timeout: float = 5.0) -> core.Recording:
        """Finish the capture and analyse it, as audio.Recorder.stop does."""
        token = core._read_pid(self.pid_path)  # noqa: SLF001
        if token is not None:
            stop_pid(token, timeout)
        _close_all(self.wav_path)
        with contextlib.suppress(OSError):
            self.pid_path.unlink()

        if not self.wav_path.exists():
            raise core.AudioError("Recorder produced no file — is a microphone connected?")
        core.repair_wav_header(self.wav_path)
        try:
            duration, rms, peak, rate = core.analyse_wav(self.wav_path)
        except (wave.Error, EOFError) as exc:
            raise core.AudioError(f"Recording is not a readable WAV: {exc}") from exc
        return core.Recording(self.wav_path, duration, rms, peak, rate, self.backend)


def stop_pid(pid: int, timeout: float = 5.0) -> None:
    """Stop a recording this process is making. One in another process cannot be reached, and
    is left alone: os.kill on Windows terminates whatever it is pointed at."""
    with _LOCK:
        cap = _ACTIVE.pop(pid, None)
    if cap is not None:
        cap.close()


def is_running(pid: int) -> bool:
    if pid == os.getpid():
        with _LOCK:
            cap = _ACTIVE.get(pid)
        if cap is None:
            return False
        if cap.alive:
            return True
        # Its device went away. Finish the file now, so whoever notices can move it into the
        # kept recordings: Windows will not move a file that is still open.
        cap.close()
        return False
    return process_alive(pid)


def process_alive(pid: int) -> bool:
    """Whether a process exists, asked without touching it."""
    import ctypes

    if pid <= 0 or not hasattr(ctypes, "WinDLL"):
        return False
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    process_query_limited_information, still_active, access_denied = 0x1000, 259, 5
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return ctypes.get_last_error() == access_denied
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def probe_source(name: str | None, ms: int = 500) -> tuple[bool, int]:
    """Record briefly from one device: (produced_signal, peak), as audio.probe_source."""
    with tempfile.TemporaryDirectory(prefix="tacheles-probe-") as tmp:
        path = Path(tmp) / "probe.wav"
        cap = _Capture(path, name, 16000, 1)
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
