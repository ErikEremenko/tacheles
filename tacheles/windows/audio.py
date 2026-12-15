"""Microphones and recording on Windows: the Windows half of desktop/capture.py.

Devices are opened by name through the MME host API, which records 16 kHz mono 16-bit from any
microphone and leaves the resampling to Windows. MME cuts names to 31 characters; the default
device's full name comes from WASAPI and is matched on that prefix.

Nothing here has been run against real Windows audio hardware yet. The tests drive it with a fake
PortAudio, and windows-latest in CI has no microphone.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from .. import audio as core
from ..desktop import capture

BACKEND = capture.BACKEND
PLATFORM = "Windows"

# MME reports at most this many characters of a device name.
MME_NAME_LEN = 31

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


def match_name(full: str, names: list[str]) -> str | None:
    """The MME name for a full device name: exact, else the longest name it starts with."""
    if full in names:
        return full
    prefixed = [n for n in names if n and full.startswith(n)]
    return max(prefixed, key=len) if prefixed else None


def process_alive(pid: int) -> bool:
    """Whether a process exists, asked without touching it.

    os.kill is not an option: on Windows it terminates whatever it is pointed at, signal and all.
    """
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


class WindowsPolicy:
    """How capture.py should read a Windows audio stack."""

    pseudo = _PSEUDO
    classify = staticmethod(classify)
    match_name = staticmethod(match_name)
    process_alive = staticmethod(process_alive)

    def host_apis(self, sd) -> tuple[int | None, int | None]:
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


POLICY = WindowsPolicy()


def available() -> bool:
    return capture.available()


def pick_backend(preference: str = "auto") -> str:
    return capture.pick_backend(preference, PLATFORM)


def list_sources() -> list[core.Source]:
    return capture.list_sources(POLICY)


def default_source_name() -> str | None:
    return capture.default_source_name(POLICY)


def probe_source(name: str | None, ms: int = 500) -> tuple[bool, int]:
    return capture.probe_source(name, POLICY, ms)


def stop_pid(pid: int, timeout: float = 5.0) -> None:
    capture.stop_pid(pid, POLICY, timeout)


def is_running(pid: int) -> bool:
    return capture.is_running(pid, POLICY)


class WinRecorder(capture.PaRecorder):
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
        super().__init__(
            wav_path=wav_path,
            pid_path=pid_path,
            policy=POLICY,
            platform_name=PLATFORM,
            backend=backend,
            rate=rate,
            channels=channels,
            source=source,
            warmup_ms=warmup_ms,
            liveness_ms=liveness_ms,
            candidates=candidates,
        )
