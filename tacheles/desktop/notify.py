"""The Notifier that `Session` talks to when tacheles runs as a background app.

Linux's Notifier shells out to notify-send for every event. Here the state goes to the status
icon instead, which is both quieter and more useful: recording, transcribing and done are a
colour and a tooltip with a tone each, so an ordinary dictation leaves nothing behind in the
notification centre, and a banner is kept for what actually needs reading — a failure, and the
auto-stop that fires when a recording was forgotten.

The sounds themselves are played by the platform (`play`), because winsound and afplay have
nothing in common but the job.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..notify import Notifier


class TrayNotifier(Notifier):
    """A Notifier pointed at a status icon and a sound player.

    `play(event)` is given the configured sound for the cue: one of the four freedesktop event
    names, a path to a .wav, or whatever else that platform accepts. It must never raise.
    """

    def __init__(self, cfg, tray, play: Callable[[str], None], hint: str = "") -> None:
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
        # The base class switches banners off when notify-send is missing, which here it always
        # is; the tray raises them instead, so honour the setting rather than the probe.
        self.enabled = bool(cfg.notify.get("enabled", True))
        self.tray = tray
        self.hint = hint
        self._play = play
        self.failed_path: Path | None = None

    def _cue(self, key: str) -> None:
        if self.sound and (event := self.sounds.get(key)):
            self._play(event)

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
        # "and copied" because the question people actually ask is whether they can paste it
        # again themselves. They can: the transcript stays on the clipboard unless something
        # takes it and restore_clipboard is on.
        label = {
            "clipboard": "Copied",
            "paste": "Pasted and copied",
            "type": "Typed and copied",
        }.get(mode, "Ready")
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
