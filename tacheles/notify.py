"""Desktop notifications and audio cues.

The two halves of a dictation run in *different processes* (the first hotkey press starts a
recording, the second press is a fresh `tacheles` invocation that stops it). So the notification id
is persisted to the runtime directory: that lets the second process replace the "Recording…"
bubble in place instead of stacking a second one below it.
"""

from __future__ import annotations

import contextlib
import shlex
import shutil
import subprocess
from pathlib import Path

from . import windows
from .config import runtime_dir

APP_NAME = "tacheles"
ICON_IDLE = "audio-input-microphone-symbolic"
ICON_BUSY = "media-record-symbolic"
ICON_ERROR = "dialog-error-symbolic"

# freedesktop sound theme event ids, present via sound-theme-freedesktop.
SOUND_START = "message-new-instant"
SOUND_DONE = "complete"
SOUND_ERROR = "dialog-error"
SOUND_CANCEL = "device-removed"


def _id_path() -> Path:
    return runtime_dir() / "notify-id"


def _read_id() -> str | None:
    with contextlib.suppress(OSError, ValueError):
        v = _id_path().read_text().strip()
        if v.isdigit():
            return v
    return None


def _write_id(value: str) -> None:
    with contextlib.suppress(OSError):
        _id_path().write_text(value)


def clear_id() -> None:
    with contextlib.suppress(OSError):
        _id_path().unlink()


def play(event: str) -> None:
    """Fire-and-forget a themed sound; silently do nothing if no player is installed."""
    if windows.ACTIVE:
        from .windows import notify as win

        win.play(event)
        return
    if shutil.which("canberra-gtk-play"):
        cmd = ["canberra-gtk-play", "-i", event]
    elif shutil.which("pw-play"):
        path = Path(f"/usr/share/sounds/freedesktop/stereo/{event}.oga")
        if not path.exists():
            return
        cmd = ["pw-play", str(path)]
    else:
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )


class Notifier:
    """Notifications that update one bubble in place across processes."""

    def __init__(
        self,
        enabled: bool = True,
        sound: bool = True,
        show_text: bool = True,
        sounds: dict[str, str] | None = None,
    ) -> None:
        self.enabled = enabled and bool(shutil.which("notify-send"))
        self.sound = sound
        self.show_text = show_text
        self.sounds = {
            "start": SOUND_START,
            "done": SOUND_DONE,
            "error": SOUND_ERROR,
            "cancel": SOUND_CANCEL,
            **(sounds or {}),
        }

    def _cue(self, key: str) -> None:
        if not self.sound:
            return
        event = self.sounds.get(key)
        if event:
            play(event)

    def _send(
        self,
        summary: str,
        body: str = "",
        *,
        icon: str = ICON_IDLE,
        urgency: str = "normal",
        transient: bool = True,
        replace: bool = True,
        timeout_ms: int | None = None,
    ) -> None:
        if not self.enabled:
            return
        cmd = ["notify-send", "-a", APP_NAME, "-p", "-u", urgency, "-i", icon]
        if transient:
            cmd.append("-e")
        if timeout_ms is not None:
            cmd += ["-t", str(timeout_ms)]
        if replace and (prev := _read_id()):
            cmd += ["-r", prev]
        cmd.append(summary)
        if body:
            cmd.append(body)
        try:
            out = subprocess.run(cmd, capture_output=True, timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            return
        nid = out.stdout.decode("utf-8", "replace").strip()
        if nid.isdigit():
            _write_id(nid)

    # ---------------------------------------------------------------- lifecycle events

    def recording(self, profile: str) -> None:
        self._send(
            "🎙 Recording…",
            f"Press the hotkey again to transcribe · {profile}",
            icon=ICON_BUSY,
            timeout_ms=0,
        )
        self._cue("start")

    def transcribing(self, seconds: float) -> None:
        self._send("⏳ Transcribing…", f"{seconds:.1f}s of audio", icon=ICON_BUSY, timeout_ms=0)

    def done(self, text: str, seconds: float, mode: str) -> None:
        body = ""
        if self.show_text and text:
            snippet = text if len(text) <= 160 else text[:157].rstrip() + "…"
            body = snippet
        summary = {
            "clipboard": "✓ Copied to clipboard",
            "paste": "✓ Pasted",
            "type": "✓ Typed",
        }.get(mode, "✓ Dictation ready")
        self._send(summary, body, icon=ICON_IDLE, timeout_ms=4000)
        self._cue("done")

    def cancelled(self) -> None:
        self._send("Dictation cancelled", "", icon=ICON_IDLE, timeout_ms=2000)
        self._cue("cancel")

    def error(self, message: str) -> None:
        self._send(
            "Dictation failed",
            message,
            icon=ICON_ERROR,
            urgency="critical",
            transient=False,
            timeout_ms=8000,
        )
        self._cue("error")

    def error_with_retry(self, message: str, retry_argv: list[str]) -> None:
        """A failure bubble with a "Transcribe anyway" button that runs `retry_argv`.

        notify-send waits for a click once it has an action, so a detached shell does the
        waiting and the hotkey process can exit at once.
        """
        if not self.enabled:
            self.error(message)
            return
        cmd = [
            "notify-send",
            "-a",
            APP_NAME,
            "-u",
            "critical",
            "-i",
            ICON_ERROR,
            "-A",
            "retry=Transcribe anyway",
        ]
        if prev := _read_id():
            cmd += ["-r", prev]
        cmd += ["Dictation failed · recording saved", message]
        script = 'a=$("$@") && [ "$a" = retry ] && exec ' + shlex.join(retry_argv)
        try:
            subprocess.Popen(
                ["sh", "-c", script, "sh", *cmd],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except (OSError, subprocess.SubprocessError):
            self.error(message)
            return
        self._cue("error")

    def info(self, summary: str, body: str = "") -> None:
        self._send(summary, body, timeout_ms=4000)
