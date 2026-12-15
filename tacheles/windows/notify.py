"""Sounds on Windows, and the notifier that drives the tray icon.

The cues are short tones generated in desktop/tones.py rather than Windows system sounds: a work
machine often has its sound scheme set to "No sounds", and a dictation tool that cannot tell you
it started recording is worse than useless. A [notify] sound_* setting may instead name a .wav
file or a Windows sound alias such as SystemAsterisk; an empty string silences that cue.
"""

from __future__ import annotations

import contextlib
import threading

from ..desktop.notify import TrayNotifier as _TrayNotifier
from ..desktop.tones import EVENT_TONE, RATE, TONES, tone_wav

__all__ = ["RATE", "TONES", "TrayNotifier", "play", "tone_wav"]


def play(event: str, wait: bool = False) -> None:
    """Play a cue: a built-in tone, a .wav path or a Windows sound alias. Never raises."""
    if not event:
        return
    try:
        import winsound
    except ImportError:
        return
    name = EVENT_TONE.get(event, event)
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


class TrayNotifier(_TrayNotifier):
    """The Notifier `Session` talks to, pointed at the tray icon and winsound."""

    def __init__(self, cfg, tray, hint: str = "") -> None:
        super().__init__(cfg, tray, play=play, hint=hint)
