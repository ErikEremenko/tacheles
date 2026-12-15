"""Microphones and recording on macOS: the macOS half of desktop/capture.py.

Devices are opened by name through Core Audio, which is PortAudio's only host API here and
records 16 kHz mono 16-bit from any microphone, resampling in CoreAudio itself. Unlike MME on
Windows it reports full device names, so there is no truncated-name matching to do.

Two Mac-specific things decide how names are read:

* A Bluetooth headset has the same flaw as on Linux. Its microphone exists only in the hands-free
  profile, and macOS will not switch into it while the headset is playing audio, so recording from
  AirPods during a call that is not using them returns silence. That is why audio.resolve_sources
  prefers the built-in microphone and never follows the system default merely because it is the
  default.
* An iPhone offered through Continuity Camera appears as "iPhone Microphone" and really does work.
  It is classified as "other" rather than "builtin" all the same: picking up a phone that happens
  to be on the desk is not what "record from the built-in microphone" means.

Virtual devices — BlackHole, Loopback, Soundflower, aggregate devices — record what the speakers
are playing, so they are classified as loopback and sorted last. resolve_sources never reaches
for one unless it is the system default or was named explicitly.

Nothing here has been run on a Mac. The tests drive it with a fake PortAudio, and macos-latest in
CI has no microphone.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

from .. import audio as core
from ..desktop import capture

BACKEND = capture.BACKEND
PLATFORM = "macOS"

# Input devices that are not a microphone in front of a person.
_PSEUDO = ()
_LOOPBACK = (
    "blackhole",
    "soundflower",
    "loopback audio",
    "aggregate",
    "multi-output",
    "existential audio",
    "ishowu",
    "background music",
    "vb-cable",
    "ladiocast",
    "soundsiphon",
)
_BLUETOOTH = (
    "airpods",
    "beats",
    "bluetooth",
    "buds",
    "quietcomfort",
    "bose",
    "wh-1000",
    "wf-1000",
    "hands-free",
    "handsfree",
)
_USB = (
    "usb",
    "webcam",
    "camera",
    "brio",
    "c920",
    "c922",
    "yeti",
    "scarlett",
    "shure",
    "rode",
    "at2020",
    "samson",
    "podmic",
    "wave:3",
)
# Apple names a Mac's own microphone after the Mac: "MacBook Pro Microphone".
_BUILTIN = (
    "macbook",
    "built-in",
    "builtin",
    "internal microphone",
    "imac",
    "mac mini",
    "mac studio",
    "mac pro",
)


def classify(name: str) -> str:
    """builtin | usb | bluetooth | loopback | other, from the device name.

    PortAudio does not say what transport a Core Audio device is on, so this reads the name, as
    the Windows half does. It is a heuristic and `tacheles mics --set` overrides it; what matters
    most is that a headset is never taken for the Mac's own microphone.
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
    """Core Audio gives full names, so this is the identity where the device is still present."""
    return full if full in names else None


def process_alive(pid: int) -> bool:
    """Whether a process exists. macOS is POSIX, so signal 0 asks without disturbing it."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # someone else's process, but it is there
    return True


class MacPolicy:
    """How capture.py should read a macOS audio stack."""

    pseudo = _PSEUDO
    classify = staticmethod(classify)
    match_name = staticmethod(match_name)
    process_alive = staticmethod(process_alive)

    def host_apis(self, sd) -> tuple[int | None, int | None]:
        """(Core Audio index, None). There is one input host API on macOS and it names devices
        in full, so there is no second API to ask for a longer name."""
        core_audio = None
        for index, api in enumerate(sd.query_hostapis()):
            if "core audio" in str(api.get("name") or "").lower():
                core_audio = index
                break
        if core_audio is None:
            with contextlib.suppress(Exception):
                core_audio = int(sd.default.hostapi)
        return core_audio, None


POLICY = MacPolicy()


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


class MacRecorder(capture.PaRecorder):
    """audio.Recorder for macOS: the same arguments and the same start/stop contract."""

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
