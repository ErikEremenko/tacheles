"""Sounds on macOS, and the notifier that drives the menu-bar icon.

The cues are the shared tones from desktop/tones.py, played with afplay. afplay reads a file
rather than memory, so each tone is written once into the cache directory and played from there:
generating a few kilobytes of sine wave is cheaper than shipping four audio files, and a frozen
build cannot lose them.

A [notify] sound_* setting may instead name a .wav or .aiff file, or one of macOS's own sounds by
name — Ping, Glass, Submarine, anything in /System/Library/Sounds — and an empty string silences
that cue.
"""

from __future__ import annotations

import contextlib
import shutil
import subprocess
from pathlib import Path

from ..desktop.notify import TrayNotifier as _TrayNotifier
from ..desktop.tones import EVENT_TONE, RATE, TONES, tone_wav

__all__ = ["RATE", "TONES", "TrayNotifier", "banner", "play", "tone_path", "tone_wav"]

SYSTEM_SOUNDS = Path("/System/Library/Sounds")


def _cache_dir() -> Path:
    from ..config import data_dir

    path = data_dir() / "tones"
    path.mkdir(parents=True, exist_ok=True)
    return path


def tone_path(name: str) -> Path | None:
    """The tone as a file afplay can read, written on first use. None if it cannot be written."""
    try:
        path = _cache_dir() / f"{name}.wav"
        data = tone_wav(name)
        if not path.exists() or path.stat().st_size != len(data):
            path.write_bytes(data)
        return path
    except OSError:
        return None


def _resolve(event: str) -> Path | None:
    """What to hand afplay for a configured cue."""
    name = EVENT_TONE.get(event, event)
    if name in TONES:
        return tone_path(name)
    candidate = Path(event).expanduser()
    if candidate.suffix and candidate.exists():
        return candidate
    for suffix in (".aiff", ".wav", ".m4a"):
        system = SYSTEM_SOUNDS / f"{event}{suffix}"
        if system.exists():
            return system
    return None


def play(event: str, wait: bool = False) -> None:
    """Play a cue: a built-in tone, a sound file, or a macOS system sound. Never raises."""
    if not event or not shutil.which("afplay"):
        return
    path = _resolve(event)
    if path is None:
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        if wait:
            subprocess.run(["afplay", str(path)], capture_output=True, timeout=10, check=False)
        else:
            subprocess.Popen(
                ["afplay", str(path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )


def banner(title: str, message: str) -> None:
    """A Notification Centre banner, through osascript.

    NSUserNotification, which pystray's darwin backend uses, was removed in macOS 11, so its
    notify() does nothing on any Mac this would run on. osascript still works, with one catch
    worth knowing: the banner is attributed to Script Editor, not to tacheles, because an
    unsigned tool has no bundle identifier of its own to post under.
    """
    if not shutil.which("osascript"):
        return

    # Quotes and backslashes in a transcript would otherwise end the AppleScript string early.
    def quote(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    script = f'display notification "{quote(message[:250])}" with title "{quote(title[:60])}"'
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.Popen(
            ["osascript", "-e", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


class TrayNotifier(_TrayNotifier):
    """The Notifier `Session` talks to, pointed at the menu-bar icon and afplay."""

    def __init__(self, cfg, tray, hint: str = "") -> None:
        super().__init__(cfg, tray, play=play, hint=hint)
