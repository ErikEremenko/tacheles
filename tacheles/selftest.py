"""`tacheles selftest`: can this build do its job at all?

Written for the installer, which has to answer one question before it can decide anything: does
the build it just unpacked actually work on this machine? Erik's did not. The exe installed, the
hotkey was registered, the tray icon appeared, and then every dictation failed with

    PortAudio could not be loaded: cannot load library
    '...\\Temp\\_MEI000018442\\...\\libportaudio64bit.dll': error 0x7e

Nothing before the first dictation revealed that. `--version` printed, `doctor` would have exited
non-zero for a missing API key and said nothing about the DLL, and the installer reported success.

So this checks the things a packaged build can get wrong and nothing else: that the modules it
needs import, that PortAudio loads, that the keychain backend is reachable, that the bundled
vocabulary came along. No network, no microphone, no API key, no desktop session — so it gives
the same answer on a CI runner as on a work laptop, and an installer can branch on it.

It deliberately does not check whether tacheles is *configured*. `doctor` does that, and conflating
"this build is broken" with "you have not set it up yet" is what made the first failure invisible.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from . import host


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    required: bool = True

    @property
    def mark(self) -> str:
        return "ok  " if self.ok else ("FAIL" if self.required else "warn")


def _audio() -> Check:
    """The one that failed on Erik's machine, and the reason this command exists."""
    from . import audio

    if host.active() is None:
        found = audio.available_backends()
        return Check(
            "recorder",
            bool(found),
            ", ".join(found)
            if found
            else "no recording tool on PATH (pw-record, parecord, arecord)",
        )
    from .desktop import capture

    try:
        sounddevice = capture.sounddevice()
    except audio.AudioError as exc:
        return Check("PortAudio", False, str(exc))
    try:
        version = sounddevice.get_portaudio_version()[1]
    except Exception as exc:  # noqa: BLE001 - a loaded library that will not answer is still broken
        return Check("PortAudio", False, f"loaded but would not answer: {exc}")
    return Check("PortAudio", True, str(version))


def _keychain() -> Check:
    credentials = host.module("credentials")
    if credentials is None:
        import shutil

        found = bool(shutil.which("secret-tool"))
        return Check(
            "keychain", found, "secret-tool" if found else "no secret-tool", required=False
        )
    available = credentials.available()
    return Check(
        "keychain",
        available,
        credentials.LABEL if available else f"{credentials.LABEL} is not reachable",
        required=False,
    )


def _vocabulary() -> Check:
    """The bundled profiles and corrections, which a frozen build can be missing entirely."""
    from . import correct
    from .config import list_profiles

    profiles = sorted(list_profiles())
    aliases = correct.default_aliases()
    ok = bool(profiles) and bool(aliases)
    return Check(
        "vocabulary",
        ok,
        f"{len(profiles)} profile(s), {len(aliases)} built-in correction(s)"
        if ok
        else "the bundled profiles or corrections did not come along",
    )


def _hotkeys() -> Check:
    """That the chords in the config parse. Not that a hook can be installed: that needs a
    desktop session, which a runner does not have and an installer cannot wait for."""
    hotkeys = host.module("hotkeys")
    if hotkeys is None:
        return Check("hotkeys", True, "bound through GNOME on Linux", required=False)
    from .config import load_config

    bad = []
    for name, text in hotkeys.configured(load_config()).items():
        try:
            hotkeys.parse(text)
        except hotkeys.HotkeyError as exc:
            bad.append(f"{name}: {exc}")
    return Check("hotkeys", not bad, "; ".join(bad) if bad else "all chords parse")


def _client() -> Check:
    """That the OpenAI package imports. A frozen build can ship without it and look fine."""
    try:
        import openai  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return Check("openai package", False, f"{type(exc).__name__}: {exc}")
    return Check("openai package", True, getattr(openai, "__version__", "present"))


def checks() -> list[Check]:
    return [_client(), _audio(), _vocabulary(), _hotkeys(), _keychain()]


def run(quiet: bool = False) -> int:
    """Print the checks and return 0 only when every required one passed."""
    from . import __version__

    results = checks()
    failed = [c for c in results if c.required and not c.ok]
    if not quiet:
        print(
            f"tacheles {__version__} — {'a frozen build' if getattr(sys, 'frozen', False) else 'from source'}"
        )
        for check in results:
            print(f"  {check.mark}  {check.name}: {check.detail}")
        print()
        if failed:
            print(f"{len(failed)} part(s) of this build do not work. This is not a configuration")
            print("problem: `tacheles doctor` checks that separately, once this passes.")
        else:
            print("This build works. `tacheles doctor` checks the setup around it.")
    return 1 if failed else 0
