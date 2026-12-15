"""`tacheles doctor` on macOS: permissions first, then microphone, hotkey, key and delivery.

Same shape and marks as the Linux doctor. The permissions come first because on macOS they are
the most common reason nothing works, and the least obvious: a denied microphone records silence
without an error, and a missing Input Monitoring grant means the hotkey is simply never seen.
Both look like broken hardware from anywhere else in the tool.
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
from . import agent, clipboard, credentials, hotkeys, launchd, permissions

_MARK = {
    permissions.GRANTED: OK,
    permissions.DENIED: BAD,
    permissions.NOT_ASKED: WARN,
    permissions.UNKNOWN: WARN,
}


def _probe_tap() -> tuple[bool, str]:
    """Install the CGEvent tap for a moment, as `tacheles run` does.

    A tap that Input Monitoring has not been granted still "starts": pynput creates it and it
    never delivers an event. So this reports that the tap was created, which is necessary and not
    sufficient — the permission check above it is what actually answers the question.
    """
    try:
        from pynput import keyboard

        listener = keyboard.Listener(darwin_intercept=lambda event_type, event: event)
        listener.start()
        listener.wait()
        time.sleep(0.2)
        alive = bool(listener.running)
        listener.stop()
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return alive, "" if alive else "the tap stopped straight away"


def run(cfg: Config) -> int:
    out: list[str] = []
    problems = 0
    warnings = 0

    out.append("System")
    out.append(
        _line(OK, f"macOS {platform.mac_ver()[0] or platform.release()}", platform.machine())
    )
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
    if launchd.installed():
        out.append(_line(OK, "starts at login", str(launchd.plist_path())))
    else:
        warnings += 1
        out.append(_line(WARN, "does not start at login", "run: tacheles setup"))
    out.append(_line(OK, f"data {data_dir()}"))

    out.append("")
    out.append("Permissions")
    managed = False
    for perm in permissions.check():
        label = perm.name.replace("_", " ")
        if perm.status == permissions.GRANTED or permissions.optional(perm.name) is False:
            detail = perm.how_to_fix() or f"needed for {permissions.NEEDED_FOR[perm.name]}"
        else:
            # Denied and optional: say what tacheles does instead, not how to fix something the
            # user may have no way to fix. A dictation tool that reports two red lines and works
            # perfectly teaches its user to ignore the report.
            detail = f"optional — {permissions.WITHOUT[perm.name]}"
        mark = _MARK[perm.status]
        if perm.status != permissions.GRANTED and permissions.optional(perm.name):
            mark = WARN
            managed = True
        out.append(_line(mark, f"{label}: {perm.status}", detail))
        if perm.status == permissions.DENIED and not permissions.optional(perm.name):
            problems += 1
        elif perm.status != permissions.GRANTED:
            warnings += 1
    if managed:
        out.append(
            _line(
                WARN,
                "some permissions are not granted",
                "tacheles works without them, as above. Granting them needs an administrator, "
                "which on a company-managed Mac means asking IT.",
            )
        )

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
    mic_hint = "System Settings > Privacy & Security > Microphone, and check the mic is not muted"
    if portaudio and not devices:
        problems += 1
        out.append(_line(BAD, "no microphone found", "is one connected?"))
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
                    f"{spare} fallback(s) will be tried; {mic_hint}" if spare else mic_hint,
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
    tapped, why = _probe_tap()
    if tapped:
        out.append(_line(OK, "event tap installs", "no administrator rights needed"))
    else:
        problems += 1
        out.append(_line(BAD, "event tap failed", why))
    for name, text in hotkeys.configured(cfg).items():
        try:
            hotkeys.parse(text)
            out.append(_line(OK, hotkeys.describe(text), hotkeys.meaning(name)))
        except hotkeys.HotkeyError as exc:
            problems += 1
            out.append(_line(BAD, f"{name} = {text!r}", str(exc)))
    out.append(
        _line(OK, "not in secure input", "password fields take the keyboard while they are open")
    )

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
        out.append(_line(OK, "clipboard", "pbcopy and pbpaste"))
    else:
        problems += 1
        out.append(_line(BAD, "clipboard", "pbcopy or pbpaste is missing"))
    if mode == "clipboard":
        out.append(_line(OK, "mode clipboard", "press Cmd+V yourself"))
    elif mode == "type":
        out.append(_line(OK, "mode type", "typed as Unicode, any keyboard layout"))
    else:
        chord = cfg.output.get("paste_chord_macos", "cmd+v")
        restore = cfg.output.get("restore_clipboard", True)
        delay = int(cfg.output.get("restore_delay_ms", 1000)) / 1000
        what = (
            f"previous clipboard text back after {delay:.1f}s" if restore else "clipboard keeps it"
        )
        out.append(_line(OK, f"mode {mode} → paste with {hotkeys.describe(chord)}", what))
        if restore:
            out.append(
                _line(
                    OK,
                    "restore keeps text only",
                    "an image or file on the clipboard is left alone, not replaced",
                )
            )

    out.append("")
    out.append("Notifications")
    import shutil

    sounds = "on" if cfg.notify.get("sound", True) else "off ([notify] sound)"
    if shutil.which("afplay"):
        out.append(_line(OK, f"tones {sounds}", "played with afplay"))
    else:
        warnings += 1
        out.append(_line(WARN, "no afplay", "the recording cues will be silent"))
    if shutil.which("osascript"):
        out.append(_line(OK, "banners", "shown by osascript, attributed to Script Editor"))
    else:
        warnings += 1
        out.append(_line(WARN, "no osascript", "failures will only show on the menu-bar icon"))
    try:
        import PIL  # noqa: F401
        import pystray  # noqa: F401

        out.append(_line(OK, "menu-bar icon available"))
    except Exception as exc:  # noqa: BLE001
        warnings += 1
        out.append(_line(WARN, "no menu-bar icon", f"{type(exc).__name__}: {exc}"[:100]))

    lines, p, w = shared.profiles_section(cfg)
    out += lines
    problems += p
    warnings += w

    lines, p, w = shared.correction_section(
        cfg,
        bool(correct.available_dictionaries()),
        "fuzzy corrections are suggested for `tacheles review`, never applied unasked. "
        "`brew install hunspell` and a dictionary turns them on.",
    )
    out += lines
    problems += p
    warnings += w

    out += shared.footer()
    return shared.report(out, problems, warnings)
