"""Parsing and matching the macOS hotkeys. Pure logic: runs the same on every OS."""

import pytest

from tacheles.config import MACOS_DEFAULTS, WINDOWS_DEFAULTS
from tacheles.macos import hotkeys

CTRL_L, CTRL_R, OPTION_L, OPTION_R, SHIFT_L, CMD_L = 0x3B, 0x3E, 0x3A, 0x3D, 0x38, 0x37
SPACE, KEY_C, ESC = 0x31, 0x08, 0x35
F_CTRL, F_OPTION, F_SHIFT, F_CMD = 0x00040000, 0x00080000, 0x00020000, 0x00100000


def test_every_default_chord_parses():
    for text in MACOS_DEFAULTS["hotkeys"].values():
        hotkeys.parse(text)


def test_parse_maps_names_to_apple_keycodes():
    chord = hotkeys.parse("Ctrl + Shift + Space")
    assert chord.mods == {"ctrl", "shift"} and chord.code == SPACE
    # Apple's keycodes follow the physical keyboard, so C is 0x08 and not the letter's position.
    assert hotkeys.parse("ctrl+alt+c").code == KEY_C
    assert hotkeys.parse("cmd+f9").code == 0x65
    assert hotkeys.parse("f1").code == 0x7A  # F1 is 0x7A, nowhere near F2 at 0x78
    assert hotkeys.parse("f2").code == 0x78


def test_option_and_command_are_spelled_several_ways():
    for text in ("alt+c", "option+c", "opt+c"):
        assert hotkeys.parse(text).mods == {"alt"}
    for text in ("cmd+c", "command+c", "super+c", "meta+c", "win+c"):
        assert hotkeys.parse(text).mods == {"cmd"}


def test_command_is_not_folded_into_the_windows_key():
    """On Windows "cmd" means the Win key; conflating them here would bind the wrong chord."""
    assert hotkeys.parse("cmd+space").mods == {"cmd"}
    assert "cmd" in hotkeys.KEYMAP.display


@pytest.mark.parametrize("bad", ["", "ctrl+alt", "hyper+space", "ctrl+banana"])
def test_parse_rejects_what_cannot_be_matched(bad):
    with pytest.raises(hotkeys.HotkeyError):
        hotkeys.parse(bad)


def test_the_suggested_example_is_a_macos_chord():
    """The error for a half-written chord must not suggest one macOS has already taken."""
    with pytest.raises(hotkeys.HotkeyError) as caught:
        hotkeys.parse("ctrl+alt")
    assert "ctrl+shift+space" in str(caught.value)


def test_describe_uses_mac_names_and_order():
    assert hotkeys.describe("ctrl+shift+space") == "Ctrl+Shift+Space"
    assert hotkeys.describe("alt+ctrl+esc") == "Ctrl+Option+Esc"
    # Written in macOS's order, ctrl-option-shift-cmd, whatever order they were typed in.
    assert hotkeys.describe("cmd+shift+v") == "Shift+Cmd+V"
    assert hotkeys.describe("shift+ctrl+cmd+alt+space") == "Ctrl+Option+Shift+Cmd+Space"


def test_defaults_avoid_the_chords_macos_has_already_taken():
    """Ctrl+Option+Space switches input source on macOS, and the hook would swallow it."""
    taken = {"ctrl+alt+space", "ctrl+space", "cmd+space", "ctrl+cmd+space", "cmd+alt+space"}
    for text in MACOS_DEFAULTS["hotkeys"].values():
        assert text not in taken, text
    # And the toggle really is different from the Windows one, for that reason.
    assert MACOS_DEFAULTS["hotkeys"]["toggle"] != WINDOWS_DEFAULTS["hotkeys"]["toggle"]


def test_held_from_flags_reads_the_event():
    assert hotkeys.held_from_flags(F_CTRL | F_SHIFT) == {"ctrl", "shift"}
    assert hotkeys.held_from_flags(0) == frozenset()
    # kCGEventFlagMaskNonCoalesced and the keypad bit must not look like a modifier.
    assert hotkeys.held_from_flags(0x00000100 | 0x00200000) == frozenset()


def _matcher(**bindings):
    return hotkeys.ChordMatcher(bindings or dict(MACOS_DEFAULTS["hotkeys"]))


def test_chord_fires_once_and_its_key_is_swallowed():
    m = _matcher()
    held = frozenset({"ctrl", "shift"})
    assert m.feed(SPACE, True, held=held) == ("toggle", True)
    # Holding it auto-repeats the key-down: swallowed, but it must not toggle again.
    assert m.feed(SPACE, True, held=held) == (None, True)
    assert m.feed(SPACE, False, held=held) == (None, True)


def test_plain_space_passes_through():
    m = _matcher()
    assert m.feed(SPACE, True, held=frozenset()) == (None, False)
    assert m.feed(SPACE, False, held=frozenset()) == (None, False)


def test_an_extra_modifier_means_a_different_chord():
    m = _matcher()
    assert m.feed(SPACE, True, held=frozenset({"ctrl", "shift", "cmd"})) == (None, False)


def test_the_other_profiles_and_cancel_fire():
    m = _matcher()
    assert m.feed(KEY_C, True, held=frozenset({"ctrl", "alt"})) == ("coding", True)
    m.feed(KEY_C, False, held=frozenset({"ctrl", "alt"}))
    assert m.feed(ESC, True, held=frozenset({"ctrl", "alt"})) == ("cancel", True)


def test_flags_make_a_missed_key_up_impossible():
    """The Windows half needs GetAsyncKeyState for this; every CGEvent carries the truth."""
    m = _matcher()
    # A chord pressed while the screen was locked, so no key-up was ever seen for Cmd.
    assert m.feed(SPACE, True, held=frozenset({"ctrl", "shift", "cmd"})) == (None, False)
    # The next press reports only what is really held, with no state to go stale.
    assert m.feed(SPACE, True, held=frozenset({"ctrl", "shift"})) == ("toggle", True)


def test_bad_bindings_are_reported_not_fatal():
    m = hotkeys.ChordMatcher({"toggle": "ctrl+shift+space", "legal": "cmd+banana", "off": ""})
    assert set(m.chords) == {"toggle"}
    assert "banana" in m.errors["legal"]


def test_configured_falls_back_to_the_macos_defaults():
    from tacheles.config import load_config

    cfg = load_config()
    cfg.data.pop("hotkeys", None)
    assert hotkeys.configured(cfg) == MACOS_DEFAULTS["hotkeys"]
    cfg.data["hotkeys"] = {"toggle": "f8", "coding": ""}
    assert hotkeys.configured(cfg) == {"toggle": "f8"}
