"""`tacheles doctor` on Windows: microphone, keyboard hook, key, connection, delivery.

The same shape and marks as the Linux doctor, checking the Windows parts instead: PortAudio and a
real probe of the microphone that will be used, whether the low-level keyboard hook installs
without administrator rights, the hotkeys as configured, the key and where it came from, one call
to the API, and the clipboard.
"""

from __future__ import annotations

import platform
import sys
import time

from .. import __version__, audio, correct, transcribe
from ..config import Config, config_path, data_dir, list_profiles, resolve_profile
from ..doctor import BAD, OK, WARN, _line, _probe_local
from . import agent, clipboard, credentials, hotkeys
from . import audio as win_audio

PRIVACY_HINT = (
    "check Settings > Privacy & security > Microphone > Let desktop apps access your "
    "microphone, and that it is not muted"
)


def _probe_hook() -> tuple[bool, str]:
    """Install a low-level keyboard hook for a moment, as `tacheles run` does."""
    try:
        from pynput import keyboard

        listener = keyboard.Listener(win32_event_filter=lambda msg, data: False)
        listener.start()
        listener.wait()
        time.sleep(0.2)
        alive = bool(listener.running)
        listener.stop()
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return alive, "" if alive else "the listener stopped straight away"


def run(cfg: Config) -> int:
    out: list[str] = []
    problems = 0
    warnings = 0

    out.append("System")
    out.append(_line(OK, f"Windows {platform.release()} ({platform.version()})"))
    frozen = getattr(sys, "frozen", False)
    out.append(_line(OK, f"tacheles {__version__}", sys.executable if frozen else "from source"))
    if agent.is_running():
        out.append(_line(OK, "background app running", "the hotkeys are live"))
    else:
        warnings += 1
        out.append(_line(WARN, "background app not running", "start it with: tacheles run"))
    out.append(_line(OK, f"data {data_dir()}"))

    out.append("")
    out.append("Microphone")
    try:
        sd = win_audio._sd()  # noqa: SLF001
        out.append(_line(OK, "PortAudio", sd.get_portaudio_version()[1]))
        portaudio = True
    except audio.AudioError as exc:
        problems += 1
        portaudio = False
        out.append(_line(BAD, "PortAudio", str(exc)))
    configured = str(cfg.audio.get("source") or "builtin")
    devices = {d.name: d for d in audio.list_sources()}
    candidates = audio.resolve_sources(configured)
    if portaudio and not devices:
        problems += 1
        out.append(_line(BAD, "no microphone found", "is one connected and enabled?"))
    elif portaudio:
        first = candidates[0] if candidates else None
        label = devices[first].label if first in devices else (first or "system default")
        live, peak = audio.probe_source(first)
        if live:
            out.append(
                _line(OK, f"microphone: {label}", f"{cfg.audio.get('rate')} Hz mono, peak {peak}")
            )
        else:
            problems += 1
            spare = len(candidates) - 1
            out.append(
                _line(
                    WARN if spare else BAD,
                    f"microphone silent: {label}",
                    f"{spare} fallback(s) will be tried; {PRIVACY_HINT}" if spare else PRIVACY_HINT,
                )
            )
        for name, d in devices.items():
            if name != first:
                out.append(_line(OK, f"also: {d.label}", d.kind))
    out.append(_line(OK, f"source setting: {configured}", f"{len(candidates)} candidate(s)"))
    limit = int(cfg.audio.get("max_seconds", 300) or 0)
    if limit:
        act = cfg.audio.get("max_seconds_action", "transcribe")
        out.append(_line(OK, f"auto-stop after {limit // 60}m {limit % 60}s", f"then {act}"))
    else:
        warnings += 1
        out.append(_line(WARN, "auto-stop disabled", "a forgotten recording runs until cancelled"))

    out.append("")
    out.append("Hotkeys")
    hooked, why = _probe_hook()
    if hooked:
        out.append(_line(OK, "keyboard hook installs", "no administrator rights needed"))
    else:
        problems += 1
        out.append(_line(BAD, "keyboard hook failed", why))
    for name, text in hotkeys.configured(cfg).items():
        try:
            hotkeys.parse(text)
            out.append(_line(OK, hotkeys.describe(text), hotkeys.meaning(name)))
        except hotkeys.HotkeyError as exc:
            problems += 1
            out.append(_line(BAD, f"{name} = {text!r}", str(exc)))
    out.append(_line(OK, "not in admin windows", "apps run as administrator do not see them"))

    out.append("")
    out.append("Credentials")
    if transcribe.using_local(cfg):
        out.append(_line(OK, "not needed", "the local backend does not use an API key"))
        key = "local"
    else:
        key, origin = transcribe.find_api_key(cfg)
        if key:
            out.append(_line(OK, f"API key from {origin}", f"…{key[-4:]}"))
        else:
            problems += 1
            out.append(_line(BAD, "no API key", "run: tacheles setup"))
        if not credentials.available():
            warnings += 1
            out.append(_line(WARN, f"{credentials.LABEL} unavailable", "keys cannot be stored"))

    out.append("")
    out.append("Transcription")
    if transcribe.using_local(cfg):
        url = cfg.data.get("local", {}).get("base_url", "")
        out.append(_line(OK, "local", f"{url} — audio never leaves this machine"))
        reachable, why = _probe_local(url)
        if reachable:
            out.append(_line(OK, "server reachable"))
        else:
            problems += 1
            out.append(_line(BAD, "server unreachable", why))
    elif key:
        out.append(_line(OK, "OpenAI", "audio is uploaded to api.openai.com"))
        try:
            client = transcribe.get_client(cfg)
            models = transcribe.transcription_models(client)
            chosen = transcribe.resolve_model(
                client, cfg.openai.get("model"), list(cfg.openai.get("fallback_models", []))
            )
            out.append(_line(OK, "api.openai.com reachable", f"will use {chosen}"))
            out.append(_line(OK, f"{len(models)} transcription models visible"))
        except Exception as exc:  # noqa: BLE001
            problems += 1
            detail = str(exc)[:120]
            if "reach" in detail or "Connection" in detail:
                detail += " (behind a proxy? set HTTPS_PROXY)"
            out.append(_line(BAD, "could not reach the API", detail))
    else:
        out.append(_line(WARN, "skipped", "no API key to check with"))

    out.append("")
    out.append("Text delivery")
    mode = cfg.general.get("output_mode", "auto")
    if clipboard.can_open():
        out.append(_line(OK, "clipboard", "opens"))
    else:
        problems += 1
        out.append(_line(BAD, "clipboard", "could not be opened"))
    if mode == "clipboard":
        out.append(_line(OK, "mode clipboard", "press Ctrl+V yourself"))
    elif mode == "type":
        out.append(_line(OK, "mode type", "typed as Unicode, any keyboard layout"))
    else:
        chord = cfg.output.get("paste_chord", "ctrl+v")
        restore = cfg.output.get("restore_clipboard", True)
        delay = int(cfg.output.get("restore_delay_ms", 1000)) / 1000
        what = f"previous clipboard back after {delay:.1f}s" if restore else "clipboard keeps it"
        out.append(_line(OK, f"mode {mode} → paste with {hotkeys.describe(chord)}", what))

    out.append("")
    out.append("Notifications")
    sounds = "on" if cfg.notify.get("sound", True) else "off ([notify] sound)"
    out.append(_line(OK, f"tones {sounds}", "tacheles sounds plays them"))
    try:
        import PIL  # noqa: F401
        import pystray  # noqa: F401

        out.append(_line(OK, "tray icon available", "it may sit behind the ^ in the taskbar"))
    except Exception as exc:  # noqa: BLE001
        warnings += 1
        out.append(_line(WARN, "no tray icon", f"{type(exc).__name__}: {exc}"[:100]))

    out.append("")
    out.append("Profiles")
    for name in sorted(list_profiles()):
        try:
            p = resolve_profile(cfg, name)
            marker = " (default)" if name == cfg.general.get("profile") else ""
            out.append(_line(OK, f"{name}{marker}", f"{len(p.keywords)} keywords"))
        except Exception as exc:  # noqa: BLE001
            problems += 1
            out.append(_line(BAD, name, str(exc)[:80]))

    out.append("")
    out.append("Vocabulary correction")
    learned = correct.load_aliases(include_defaults=False)
    shipped = correct.default_aliases() if cfg.data["correct"].get("default_aliases", True) else {}
    out.append(_line(OK, f"{len(learned)} learned, {len(shipped)} built-in correction(s)"))
    warnings += 1
    out.append(
        _line(
            WARN,
            "no spell checker on Windows",
            "fuzzy corrections are suggested for `tacheles review`, never applied unasked",
        )
    )

    out.append("")
    out.append(
        f"Config: {config_path()}" + ("" if config_path().exists() else "  (using defaults)")
    )
    print("\n".join(out))
    print()
    if problems:
        print(f"{problems} problem(s) will stop dictation from working.")
        return 1
    if warnings:
        print(f"Ready. {warnings} warning(s) — dictation works, see above for what is degraded.")
        return 0
    print("Ready.")
    return 0
