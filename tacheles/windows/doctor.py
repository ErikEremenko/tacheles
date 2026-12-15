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

from .. import __version__, audio, correct
from ..config import Config, data_dir, secure_dir
from ..desktop import capture, instance
from ..desktop import doctor as shared
from ..doctor import BAD, OK, WARN, _line
from . import agent, clipboard, credentials, hotkeys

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
        running = instance.read(secure_dir(data_dir()))
        out.append(_line(OK, "background app running", "the hotkeys are live"))
        if running is not None:
            out.append(_line(OK, f"holding the hotkey: {running.describe()}"))
            # The case that cost an afternoon: an exe from an older install, started by its
            # Startup shortcut, taking the hotkey before the copy being debugged ever sees it.
            if running.frozen != bool(getattr(sys, "frozen", False)):
                warnings += 1
                out.append(
                    _line(
                        WARN,
                        "a different kind of install holds the hotkey",
                        "this is "
                        + (
                            "an installed build"
                            if getattr(sys, "frozen", False)
                            else "a Python install"
                        )
                        + f" and the running one is {running.kind}; "
                        "`tacheles uninstall` removes the installed one",
                    )
                )
    else:
        warnings += 1
        out.append(_line(WARN, "background app not running", "start it with: tacheles run"))
    out.append(_line(OK, f"data {data_dir()}"))

    out.append("")
    out.append("Microphone")
    try:
        sd = capture.sounddevice()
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

    lines, p, w, key = shared.credentials_section(cfg, credentials.STORE, credentials.LABEL)
    out += lines
    problems += p
    warnings += w

    lines, p, w = shared.last_dictation_section()
    out += lines
    problems += p
    warnings += w

    lines, p, w = shared.network_section(cfg)
    out += lines
    problems += p
    warnings += w

    lines, p, w = shared.transcription_section(cfg, key)
    out += lines
    problems += p
    warnings += w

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
        chord = clipboard.chord_for_target(cfg)
        restore = cfg.output.get("restore_clipboard", False)
        delay = int(cfg.output.get("restore_delay_ms", 1000)) / 1000
        what = (
            f"previous clipboard back after {delay:.1f}s, once something takes the transcript"
            if restore
            else "the transcript stays on the clipboard"
        )
        out.append(_line(OK, f"mode {mode} → paste with {hotkeys.describe(chord)}", what))
        if target := clipboard.foreground_target():
            out.append(_line(OK, f"focused window: {target[0] or 'unknown'}", target[1] or ""))
        if unreachable := clipboard.target_is_unreachable():
            warnings += 1
            out.append(_line(WARN, "this window cannot be pasted into", unreachable))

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

    lines, p, w = shared.profiles_section(cfg)
    out += lines
    problems += p
    warnings += w

    lines, p, w = shared.correction_section(
        cfg,
        bool(correct.available_dictionaries()),
        "fuzzy corrections are suggested for `tacheles review`, never applied unasked",
    )
    out += lines
    problems += p
    warnings += w

    out += shared.footer()
    return shared.report(out, problems, warnings)
