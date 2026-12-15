"""Sounds, and the notifier that drives the tray icon, on Windows.

The cues are short tones generated here rather than Windows system sounds: a work machine often
has its sound scheme set to "No sounds", and a dictation tool that cannot tell you it started
recording is worse than useless. A [notify] sound_* setting may instead name a .wav file or a
Windows sound alias such as SystemAsterisk; an empty string silences that cue.

Banners are kept for what needs reading: failures and the auto-stop. Recording, transcribing
and done show as the tray icon's colour and tooltip, with a tone each, so a normal dictation does
not leave a toast behind in the notification centre.
"""

from __future__ import annotations

import array
import contextlib
import io
import math
import sys
import threading
import wave
from functools import lru_cache
from pathlib import Path

from ..notify import SOUND_CANCEL, SOUND_DONE, SOUND_ERROR, SOUND_START, Notifier

RATE = 22050
# (frequency Hz, milliseconds); 0 Hz is a pause.
TONES = {
    "start": ((660, 70), (990, 90)),  # rising: listening now
    "done": ((880, 60), (1175, 110)),  # bright: the text is there
    "cancel": ((700, 70), (470, 110)),  # falling: put away
    "error": ((330, 140), (0, 60), (250, 200)),  # low, twice
}
# The [notify] defaults are freedesktop event names; each stands for its own cue here.
_EVENT_TONE = {
    SOUND_START: "start",
    SOUND_DONE: "done",
    SOUND_ERROR: "error",
    SOUND_CANCEL: "cancel",
}


@lru_cache(maxsize=8)
def tone_wav(name: str) -> bytes:
    """A short tone as WAV bytes, with 8 ms fades so it does not click."""
    samples = array.array("h")
    for freq, ms in TONES[name]:
        n = RATE * ms // 1000
        fade = max(1, min(n // 4, RATE * 8 // 1000))
        for i in range(n):
            if freq == 0:
                samples.append(0)
                continue
            envelope = min(1.0, i / fade, (n - 1 - i) / fade)
            samples.append(int(9000 * envelope * math.sin(2 * math.pi * freq * i / RATE)))
    if sys.byteorder == "big":
        samples.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.tobytes())
    return buf.getvalue()


def play(event: str, wait: bool = False) -> None:
    """Play a cue: a built-in tone, a .wav path or a Windows sound alias. Never raises."""
    if not event:
        return
    try:
        import winsound
    except ImportError:
        return
    name = _EVENT_TONE.get(event, event)
    if name in TONES:
        # PlaySound cannot play from memory asynchronously, so a thread waits for it instead.
        data = tone_wav(name)

        def blocking() -> None:
            with contextlib.suppress(RuntimeError, OSError):
                winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_NODEFAULT)

        if wait:
            blocking()
        else:
            threading.Thread(target=blocking, name="tacheles-sound", daemon=True).start()
        return
    flags = winsound.SND_NODEFAULT | (0 if wait else winsound.SND_ASYNC)
    flags |= winsound.SND_FILENAME if event.lower().endswith(".wav") else winsound.SND_ALIAS
    with contextlib.suppress(RuntimeError, OSError):
        winsound.PlaySound(event, flags)


class TrayNotifier(Notifier):
    """The Notifier `Session` talks to, pointed at the tray icon and the tones."""

    def __init__(self, cfg, tray, hint: str = "") -> None:
        super().__init__(
            enabled=cfg.notify.get("enabled", True),
            sound=cfg.notify.get("sound", True),
            show_text=cfg.notify.get("show_text", True),
            sounds={
                k: cfg.notify.get(f"sound_{k}", "")
                for k in ("start", "done", "error", "cancel")
                if f"sound_{k}" in cfg.notify
            },
        )
        # The base class switches banners off when notify-send is missing, which it always is.
        self.enabled = bool(cfg.notify.get("enabled", True))
        self.tray = tray
        self.hint = hint
        self.failed_path: Path | None = None

    def _cue(self, key: str) -> None:
        if self.sound and (event := self.sounds.get(key)):
            play(event)

    def _send(self, *args, **kwargs) -> None:
        """notify-send does not exist here; every event below goes to the tray instead."""

    def _banner(self, title: str, message: str) -> None:
        if self.enabled:
            self.tray.toast(title, message)

    def recording(self, profile: str) -> None:
        self.tray.show("recording", f"Recording ({profile}). {self.hint} again to transcribe")
        self._cue("start")

    def transcribing(self, seconds: float) -> None:
        self.tray.show("transcribing", f"Transcribing {seconds:.1f}s of audio")

    def done(self, text: str, seconds: float, mode: str) -> None:
        label = {"clipboard": "Copied", "paste": "Pasted", "type": "Typed"}.get(mode, "Ready")
        snippet = text if self.show_text else f"{len(text)} characters"
        self.tray.show("done", f"{label}: {snippet}")
        self._cue("done")

    def cancelled(self) -> None:
        self.tray.show("idle", "Cancelled; the recording is saved")
        self._cue("cancel")

    def error(self, message: str) -> None:
        self.tray.show("error", message)
        self._banner("Dictation failed", message)
        self._cue("error")

    def failed(self, message: str, kept: Path | None) -> None:
        """A failed dictation. When its audio was kept, the tray menu offers it again."""
        if kept is None:
            self.error(message)
            return
        self.failed_path = kept
        self.tray.show("error", message)
        self._banner(
            "Dictation failed · recording saved",
            f"{message}\nTray menu: Transcribe the failed recording.",
        )
        self._cue("error")

    def error_with_retry(self, message: str, retry_argv: list[str]) -> None:
        self.failed(message, Path(retry_argv[-1]) if retry_argv else None)

    def info(self, summary: str, body: str = "") -> None:
        self._banner(summary, body)
