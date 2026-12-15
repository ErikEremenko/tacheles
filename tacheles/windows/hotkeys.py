"""The Windows keyboard: virtual-key numbers, and the chords built from them.

A low-level keyboard hook (pynput, which needs no administrator rights) reports a virtual-key
code for every key. Those numbers are what `desktop/hotkeys.py` matches on, for the reasons given
there: with Ctrl held, Windows reports a letter as a control character, and a virtual key is the
same physical key under a German, Russian or US layout.
"""

from __future__ import annotations

from collections.abc import Callable

from ..config import WINDOWS_DEFAULTS
from ..desktop.hotkeys import Chord, HotkeyError, Keymap, meaning
from ..desktop.hotkeys import ChordMatcher as _ChordMatcher
from ..desktop.hotkeys import describe as _describe
from ..desktop.hotkeys import parse as _parse

__all__ = [
    "KEYMAP",
    "KEYS",
    "MODIFIERS",
    "MODIFIER_VKS",
    "Chord",
    "ChordMatcher",
    "HotkeyError",
    "async_key_state",
    "configured",
    "describe",
    "meaning",
    "parse",
]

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

KEYMAP = Keymap(
    modifiers=MODIFIERS,
    codes=MODIFIER_VKS,
    keys=KEYS,
    display={"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win"},
    order=("ctrl", "shift", "alt", "win"),
    example="ctrl+alt+space",
)


def parse(text: str) -> Chord:
    return _parse(text, KEYMAP)


def describe(text: str) -> str:
    return _describe(text, KEYMAP)


def configured(cfg) -> dict[str, str]:
    """The [hotkeys] table, with the Windows defaults when the config has none."""
    from ..desktop.hotkeys import configured as _configured

    return _configured(cfg, WINDOWS_DEFAULTS["hotkeys"])


class ChordMatcher(_ChordMatcher):
    def __init__(
        self, bindings: dict[str, str], key_state: Callable[[int], bool] | None = None
    ) -> None:
        super().__init__(bindings, KEYMAP, key_state=key_state)


def async_key_state(vk: int) -> bool:
    """GetAsyncKeyState: is this key physically down right now? Windows only."""
    import ctypes

    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
