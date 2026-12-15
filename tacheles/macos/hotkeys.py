"""The macOS keyboard: virtual keycodes, and the chords built from them.

The numbers are Carbon's kVK_* constants, which is what a CGEvent reports and what pynput's
darwin hook passes on. They are positional, not by character: kVK_ANSI_C is the key where C sits
on a US keyboard whatever the active layout prints on it, which is exactly what a global hotkey
should match.

Modifiers are read from each event's own flags rather than counted from key events, as
desktop/hotkeys.py explains. macOS does not send a keyDown for Shift; it sends a flagsChanged
event, and every ordinary key event already carries the flags that were held when it happened.
That is authoritative, so the stuck-modifier problem the Windows half guards against with
GetAsyncKeyState cannot arise here.
"""

from __future__ import annotations

from ..config import MACOS_DEFAULTS
from ..desktop.hotkeys import Chord, HotkeyError, Keymap, meaning
from ..desktop.hotkeys import ChordMatcher as _ChordMatcher
from ..desktop.hotkeys import describe as _describe
from ..desktop.hotkeys import parse as _parse

__all__ = [
    "FLAGS",
    "KEYMAP",
    "KEYS",
    "MODIFIERS",
    "MODIFIER_CODES",
    "Chord",
    "ChordMatcher",
    "HotkeyError",
    "configured",
    "describe",
    "held_from_flags",
    "meaning",
    "parse",
]

# Command is its own modifier here, not a stand-in for Windows' key: a Mac user writing "cmd"
# means Command, and one writing "super" or "meta" means the same key.
MODIFIERS = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "option": "alt",
    "opt": "alt",
    "shift": "shift",
    "cmd": "cmd",
    "command": "cmd",
    "super": "cmd",
    "meta": "cmd",
    "win": "cmd",
}

# kVK_Command, kVK_Shift, kVK_Option, kVK_Control and their right-hand twins.
MODIFIER_CODES = {
    0x37: "cmd",
    0x36: "cmd",
    0x38: "shift",
    0x3C: "shift",
    0x3A: "alt",
    0x3D: "alt",
    0x3B: "ctrl",
    0x3E: "ctrl",
}

# CGEventFlags -> modifier. kCGEventFlagMaskControl and friends.
FLAGS = {
    0x00040000: "ctrl",
    0x00080000: "alt",
    0x00020000: "shift",
    0x00100000: "cmd",
}

# kVK_ANSI_*: the letters are not in alphabetical order, because the numbers follow the physical
# layout of the original Apple keyboard rather than the alphabet.
_LETTERS = {
    "a": 0x00,
    "b": 0x0B,
    "c": 0x08,
    "d": 0x02,
    "e": 0x0E,
    "f": 0x03,
    "g": 0x05,
    "h": 0x04,
    "i": 0x22,
    "j": 0x26,
    "k": 0x28,
    "l": 0x25,
    "m": 0x2E,
    "n": 0x2D,
    "o": 0x1F,
    "p": 0x23,
    "q": 0x0C,
    "r": 0x0F,
    "s": 0x01,
    "t": 0x11,
    "u": 0x20,
    "v": 0x09,
    "w": 0x0D,
    "x": 0x07,
    "y": 0x10,
    "z": 0x06,
}
_DIGITS = {
    "0": 0x1D,
    "1": 0x12,
    "2": 0x13,
    "3": 0x14,
    "4": 0x15,
    "5": 0x17,
    "6": 0x16,
    "7": 0x1A,
    "8": 0x1C,
    "9": 0x19,
}
# kVK_F1..F20, which are likewise not consecutive.
_FUNCTION = {
    "f1": 0x7A,
    "f2": 0x78,
    "f3": 0x63,
    "f4": 0x76,
    "f5": 0x60,
    "f6": 0x61,
    "f7": 0x62,
    "f8": 0x64,
    "f9": 0x65,
    "f10": 0x6D,
    "f11": 0x67,
    "f12": 0x6F,
    "f13": 0x69,
    "f14": 0x6B,
    "f15": 0x71,
    "f16": 0x6A,
    "f17": 0x40,
    "f18": 0x4F,
    "f19": 0x50,
    "f20": 0x5A,
}

KEYS = {
    "space": 0x31,
    "esc": 0x35,
    "escape": 0x35,
    "enter": 0x24,
    "return": 0x24,
    "tab": 0x30,
    "backspace": 0x33,
    "delete": 0x75,  # the forward delete key; Apple calls the backspace key "delete"
    "del": 0x75,
    "insert": 0x72,  # Help on an Apple keyboard
    "ins": 0x72,
    "home": 0x73,
    "end": 0x77,
    "pageup": 0x74,
    "pagedown": 0x79,
    "up": 0x7E,
    "down": 0x7D,
    "left": 0x7B,
    "right": 0x7C,
    "capslock": 0x39,
    "grave": 0x32,
    "minus": 0x1B,
    "equal": 0x18,
    **_LETTERS,
    **_DIGITS,
    **_FUNCTION,
}

KEYMAP = Keymap(
    modifiers=MODIFIERS,
    codes=MODIFIER_CODES,
    keys=KEYS,
    display={"ctrl": "Ctrl", "alt": "Option", "shift": "Shift", "cmd": "Cmd"},
    # The order macOS writes them in: ⌃⌥⇧⌘.
    order=("ctrl", "alt", "shift", "cmd"),
    example="ctrl+shift+space",
)


def held_from_flags(flags: int) -> frozenset[str]:
    """The modifiers a CGEvent says were held when it happened."""
    return frozenset(name for mask, name in FLAGS.items() if flags & mask)


def parse(text: str) -> Chord:
    return _parse(text, KEYMAP)


def describe(text: str) -> str:
    return _describe(text, KEYMAP)


def configured(cfg) -> dict[str, str]:
    """The [hotkeys] table, with the macOS defaults when the config has none."""
    from ..desktop.hotkeys import configured as _configured

    return _configured(cfg, MACOS_DEFAULTS["hotkeys"])


class ChordMatcher(_ChordMatcher):
    def __init__(self, bindings: dict[str, str], key_state=None) -> None:
        super().__init__(bindings, KEYMAP, key_state=key_state)
