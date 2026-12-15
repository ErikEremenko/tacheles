"""The recording cues, generated here rather than taken from the system sound scheme.

A work machine often has its sounds switched off, and a dictation tool that cannot tell you it
started recording is worse than useless. These are short tones built from sine waves with the
standard library alone: no asset to ship, no codec, nothing to go missing from a frozen build.

Playing them is per-platform (winsound on Windows, afplay on macOS) and lives in each platform's
own notify module; what is here is only the WAV bytes.
"""

from __future__ import annotations

import array
import io
import math
import sys
import wave
from functools import lru_cache

from ..notify import SOUND_CANCEL, SOUND_DONE, SOUND_ERROR, SOUND_START

RATE = 22050

# (frequency Hz, milliseconds); 0 Hz is a pause.
TONES = {
    "start": ((660, 70), (990, 90)),  # rising: listening now
    "done": ((880, 60), (1175, 110)),  # bright: the text is there
    "cancel": ((700, 70), (470, 110)),  # falling: put away
    "error": ((330, 140), (0, 60), (250, 200)),  # low, twice
}

# The [notify] defaults are freedesktop event names; each stands for its own cue here.
EVENT_TONE = {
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
