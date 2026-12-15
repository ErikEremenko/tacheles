"""Parsing and matching the Windows hotkeys. Pure logic: runs the same on every OS."""

import pytest

from tacheles.config import WINDOWS_DEFAULTS
from tacheles.windows import hotkeys

CTRL_L, CTRL_R, ALT_L, ALT_GR, SHIFT_L, WIN_L = 0xA2, 0xA3, 0xA4, 0xA5, 0xA0, 0x5B
SPACE, KEY_C, ESC = 0x20, 0x43, 0x1B


def test_every_default_chord_parses():
    for text in WINDOWS_DEFAULTS["hotkeys"].values():
        hotkeys.parse(text)


def test_parse_maps_names_to_virtual_keys():
    chord = hotkeys.parse("Ctrl + Alt + Space")
    assert chord.mods == {"ctrl", "alt"} and chord.code == SPACE
    assert hotkeys.parse("ctrl+alt+c").code == KEY_C  # the upper-case code, as Windows reports it
    assert hotkeys.parse("win+f9").code == 0x78
    assert hotkeys.parse("shift+insert").code == 0x2D
    assert hotkeys.parse("f8").mods == frozenset()


@pytest.mark.parametrize("bad", ["", "ctrl+alt", "hyper+space", "ctrl+banana"])
def test_parse_rejects_what_cannot_be_matched(bad):
    with pytest.raises(hotkeys.HotkeyError):
        hotkeys.parse(bad)


def test_describe_is_readable():
    assert hotkeys.describe("ctrl+alt+space") == "Ctrl+Alt+Space"
    assert hotkeys.describe("alt+ctrl+esc") == "Ctrl+Alt+Esc"
    assert hotkeys.describe("ctrl+alt+c") == "Ctrl+Alt+C"


def _matcher(**bindings):
    return hotkeys.ChordMatcher(bindings or dict(WINDOWS_DEFAULTS["hotkeys"]))


def test_chord_fires_once_and_its_key_is_swallowed():
    m = _matcher()
    assert m.feed(CTRL_L, True) == (None, False)
    assert m.feed(ALT_L, True) == (None, False)
    assert m.feed(SPACE, True) == ("toggle", True)
    # Holding it auto-repeats the key-down: swallowed, but it must not toggle again.
    assert m.feed(SPACE, True) == (None, True)
    assert m.feed(SPACE, False) == (None, True)
    # The modifiers are never swallowed, so Windows does not think Ctrl is still down.
    assert m.feed(ALT_L, False) == (None, False)
    assert m.feed(CTRL_L, False) == (None, False)


def test_plain_space_passes_through():
    m = _matcher()
    assert m.feed(SPACE, True) == (None, False)
    assert m.feed(SPACE, False) == (None, False)


def test_an_extra_modifier_means_a_different_chord():
    m = _matcher()
    for vk in (CTRL_L, SHIFT_L, ALT_L):
        m.feed(vk, True)
    assert m.feed(SPACE, True) == (None, False)


def test_left_and_right_modifiers_and_altgr_count_alike():
    m = _matcher()
    m.feed(CTRL_R, True)
    m.feed(ALT_GR, True)
    assert m.feed(KEY_C, True) == ("coding", True)
    m.feed(KEY_C, False)
    assert m.feed(ESC, True) == ("cancel", True)


def test_a_missed_key_up_does_not_leave_a_modifier_stuck():
    """The lock screen and UAC prompts swallow key-ups; the physical state is checked."""
    physically_down: set[int] = set()
    m = hotkeys.ChordMatcher(
        dict(WINDOWS_DEFAULTS["hotkeys"]), key_state=lambda vk: vk in physically_down
    )
    m.feed(WIN_L, True)  # pressed Win+L, the key-up never reached the hook
    physically_down |= {CTRL_L, ALT_L}
    m.feed(CTRL_L, True)
    m.feed(ALT_L, True)
    assert m.feed(SPACE, True) == ("toggle", True)


def test_bad_bindings_are_reported_not_fatal():
    m = hotkeys.ChordMatcher({"toggle": "ctrl+alt+space", "legal": "ctrl+alt+banana", "off": ""})
    assert set(m.chords) == {"toggle"}
    assert "banana" in m.errors["legal"]


def test_configured_falls_back_to_the_windows_defaults():
    from tacheles.config import load_config

    cfg = load_config()
    cfg.data.pop("hotkeys", None)
    assert hotkeys.configured(cfg) == WINDOWS_DEFAULTS["hotkeys"]
    cfg.data["hotkeys"] = {"toggle": "f8", "coding": ""}
    assert hotkeys.configured(cfg) == {"toggle": "f8"}
