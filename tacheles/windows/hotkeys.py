"""The configured hotkeys: parsing them, and matching key events against them.

`tacheles run` installs a low-level keyboard hook through pynput, which needs no administrator
rights, and feeds every key event to a ChordMatcher. Matching is done on virtual-key codes, the
numbers the hook reports, rather than through pynput's own HotKey class: with Ctrl held, Windows
reports a letter as a control character, so a parsed "ctrl+alt+c" never equals what arrives. A
virtual key is also the same physical key under a German, Russian or US layout.

The key that completes a chord is swallowed, down and up, so the application in front never sees
it: Ctrl+Alt+Space must not type a space into the text you are about to paste into. The
modifiers pass through untouched, so nothing else in Windows is disturbed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

MODIFIERS = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
    "win": "win",
    "super": "win",
    "meta": "win",
    "cmd": "win",
}

# The virtual keys of each modifier: generic, left and right.
MODIFIER_VKS = {
    0x10: "shift",
    0xA0: "shift",
    0xA1: "shift",
    0x11: "ctrl",
    0xA2: "ctrl",
    0xA3: "ctrl",
    0x12: "alt",
    0xA4: "alt",
    0xA5: "alt",
    0x5B: "win",
    0x5C: "win",
}

KEYS = {
    "space": 0x20,
    "esc": 0x1B,
    "escape": 0x1B,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "backspace": 0x08,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "pause": 0x13,
    "scrolllock": 0x91,
    "capslock": 0x14,
    "printscreen": 0x2C,
    # A letter's virtual key is the code of its upper-case form, a digit's the digit's code.
    **{chr(c): c - 0x20 for c in range(ord("a"), ord("z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
}

_DISPLAY = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win"}
_MOD_ORDER = ("ctrl", "shift", "alt", "win")


class HotkeyError(ValueError):
    """A hotkey in the config that cannot be used."""


@dataclass(frozen=True)
class Chord:
    mods: frozenset[str]
    vk: int
    text: str


def parse(text: str) -> Chord:
    """ "ctrl+alt+space" -> Chord. Any number of modifiers, then exactly one key."""
    parts = [p for p in str(text).lower().replace(" ", "").split("+") if p]
    if not parts:
        raise HotkeyError("empty hotkey")
    *mods, key = parts
    found: set[str] = set()
    for m in mods:
        if m not in MODIFIERS:
            raise HotkeyError(f"{m!r} in {text!r} is not ctrl, alt, shift or win")
        found.add(MODIFIERS[m])
    if key in MODIFIERS:
        raise HotkeyError(f"{text!r} ends in a modifier; finish it with a key, e.g. ctrl+alt+space")
    vk = KEYS.get(key)
    if vk is None:
        raise HotkeyError(f"unknown key {key!r} in {text!r}")
    return Chord(frozenset(found), vk, str(text))


def describe(text: str) -> str:
    """ "ctrl+alt+space" -> "Ctrl+Alt+Space", for messages."""
    try:
        chord = parse(text)
    except HotkeyError:
        return str(text)
    key = str(text).lower().replace(" ", "").split("+")[-1]
    shown = key.upper() if len(key) == 1 else key.capitalize()
    shown = {"Esc": "Esc", "Pageup": "PageUp", "Pagedown": "PageDown"}.get(shown, shown)
    return "+".join([*(_DISPLAY[m] for m in _MOD_ORDER if m in chord.mods), shown])


def configured(cfg) -> dict[str, str]:
    """The [hotkeys] table, with the Windows defaults when the config has none."""
    from ..config import WINDOWS_DEFAULTS

    table = cfg.data.get("hotkeys") or WINDOWS_DEFAULTS["hotkeys"]
    return {str(k): str(v) for k, v in table.items() if str(v or "").strip()}


def meaning(name: str) -> str:
    if name == "toggle":
        return "dictate: press to record, again to transcribe and paste"
    if name == "cancel":
        return "cancel the current recording (it stays saved)"
    return f"dictate with the {name} profile"


class ChordMatcher:
    """Feed it every key event; it says which binding fired and whether to swallow the key.

    `key_state(vk)` reports whether a key is physically down right now. When given, the
    modifiers believed held are checked against it each time a key goes down, so a key-up the
    hook never saw (the lock screen and UAC prompts swallow them) cannot leave a modifier stuck.
    """

    def __init__(
        self, bindings: dict[str, str], key_state: Callable[[int], bool] | None = None
    ) -> None:
        self.chords: dict[str, Chord] = {}
        self.errors: dict[str, str] = {}
        for name, text in bindings.items():
            if not str(text or "").strip():
                continue
            try:
                self.chords[name] = parse(text)
            except HotkeyError as exc:
                self.errors[name] = str(exc)
        self._key_state = key_state
        self._mods_down: set[int] = set()
        self._swallowing: dict[int, str] = {}

    def held(self) -> frozenset[str]:
        return frozenset(MODIFIER_VKS[vk] for vk in self._mods_down)

    def feed(self, vk: int, down: bool) -> tuple[str | None, bool]:
        """One key event in; (binding that fired or None, swallow this event) out."""
        if vk in MODIFIER_VKS:
            if down:
                self._mods_down.add(vk)
            else:
                self._mods_down.discard(vk)
            return None, False

        if not down:
            # The key-up of a key whose key-down was swallowed is swallowed too.
            return None, self._swallowing.pop(vk, None) is not None
        if vk in self._swallowing:
            return None, True  # auto-repeat while the chord is held: fire once only

        if self._key_state is not None:
            self._mods_down = {m for m in self._mods_down if self._key_state(m)}
        held = self.held()
        for name, chord in self.chords.items():
            if chord.vk == vk and chord.mods == held:
                self._swallowing[vk] = name
                return name, True
        return None, False


def async_key_state(vk: int) -> bool:
    """GetAsyncKeyState: is this key physically down right now? Windows only."""
    import ctypes

    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
