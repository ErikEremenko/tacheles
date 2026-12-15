"""The configured hotkeys: parsing them, and matching key events against them.

`tacheles run` installs a keyboard hook and feeds every key event to a `ChordMatcher`. Matching is
done on the numeric key codes the hook reports, not on the characters a key would type, for two
reasons that apply to both platforms: with Ctrl held, Windows reports a letter as a control
character, so a chord parsed from "ctrl+alt+c" never equals what arrives; and a key code is the
same physical key under a German, Russian or US layout, which a character is not.

The key that completes a chord is swallowed, down and up, so the application in front never sees
it: Ctrl+Alt+Space must not type a space into the text you are about to paste into. The modifiers
pass through untouched, so nothing else on the system is disturbed.

Everything here is arithmetic on a `Keymap`. Which numbers go in one is per-platform and lives in
`windows/hotkeys.py` and `macos/hotkeys.py`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field


class HotkeyError(ValueError):
    """A hotkey in the config that cannot be used."""


@dataclass(frozen=True)
class Keymap:
    """What a platform's keyboard looks like to the hook.

    modifiers  what a user may write for a modifier -> the canonical name
    codes      a modifier's canonical name is reported under any of these key codes
    keys       the name of a non-modifier key -> its key code
    display    canonical modifier name -> how to write it in a message
    order      the order modifiers are written in, which differs by platform convention
    example    a chord to suggest when someone writes one that is not valid
    key_names  how to write a key in a message, where capitalising it is not enough
    """

    modifiers: dict[str, str]
    codes: dict[int, str]
    keys: dict[str, int]
    display: dict[str, str]
    order: tuple[str, ...]
    example: str = "ctrl+alt+space"
    key_names: dict[str, str] = field(default_factory=dict)

    def modifier_names(self) -> str:
        """ "ctrl, alt, shift or cmd", for an error message."""
        names = list(dict.fromkeys(self.modifiers.values()))
        return ", ".join(names[:-1]) + f" or {names[-1]}" if len(names) > 1 else names[0]


@dataclass(frozen=True)
class Chord:
    mods: frozenset[str]
    code: int
    text: str


def parse(text: str, keymap: Keymap) -> Chord:
    """ "ctrl+alt+space" -> Chord. Any number of modifiers, then exactly one key."""
    parts = [p for p in str(text).lower().replace(" ", "").split("+") if p]
    if not parts:
        raise HotkeyError("empty hotkey")
    *mods, key = parts
    found: set[str] = set()
    for m in mods:
        if m not in keymap.modifiers:
            raise HotkeyError(f"{m!r} in {text!r} is not {keymap.modifier_names()}")
        found.add(keymap.modifiers[m])
    if key in keymap.modifiers:
        raise HotkeyError(
            f"{text!r} ends in a modifier; finish it with a key, e.g. {keymap.example}"
        )
    code = keymap.keys.get(key)
    if code is None:
        raise HotkeyError(f"unknown key {key!r} in {text!r}")
    return Chord(frozenset(found), code, str(text))


def describe(text: str, keymap: Keymap) -> str:
    """ "ctrl+alt+space" -> "Ctrl+Alt+Space", for messages."""
    try:
        chord = parse(text, keymap)
    except HotkeyError:
        return str(text)
    key = str(text).lower().replace(" ", "").split("+")[-1]
    shown = keymap.key_names.get(key) or (key.upper() if len(key) == 1 else key.capitalize())
    shown = {"Esc": "Esc", "Pageup": "PageUp", "Pagedown": "PageDown"}.get(shown, shown)
    return "+".join([*(keymap.display[m] for m in keymap.order if m in chord.mods), shown])


def configured(cfg, defaults: dict[str, str]) -> dict[str, str]:
    """The [hotkeys] table, with this platform's defaults when the config has none."""
    table = cfg.data.get("hotkeys") or defaults
    return {str(k): str(v) for k, v in table.items() if str(v or "").strip()}


def meaning(name: str) -> str:
    if name == "toggle":
        return "dictate: press to record, again to transcribe and paste"
    if name == "cancel":
        return "cancel the current recording (it stays saved)"
    return f"dictate with the {name} profile"


class ChordMatcher:
    """Feed it every key event; it says which binding fired and whether to swallow the key.

    `key_state(code)` reports whether a key is physically down right now. When given, the
    modifiers believed held are checked against it each time a key goes down, so a key-up the
    hook never saw (a lock screen or an elevation prompt swallows them) cannot leave a modifier
    stuck down forever.
    """

    def __init__(
        self,
        bindings: dict[str, str],
        keymap: Keymap,
        key_state: Callable[[int], bool] | None = None,
    ) -> None:
        self.keymap = keymap
        self.chords: dict[str, Chord] = {}
        self.errors: dict[str, str] = {}
        for name, text in bindings.items():
            if not str(text or "").strip():
                continue
            try:
                self.chords[name] = parse(text, keymap)
            except HotkeyError as exc:
                self.errors[name] = str(exc)
        self._key_state = key_state
        self._mods_down: set[int] = set()
        self._swallowing: dict[int, str] = {}

    def held(self) -> frozenset[str]:
        return frozenset(self.keymap.codes[code] for code in self._mods_down)

    def feed(
        self, code: int, down: bool, held: frozenset[str] | None = None
    ) -> tuple[str | None, bool]:
        """One key event in; (binding that fired or None, swallow this event) out.

        `held` is the set of modifiers down right now, for a platform whose key events carry it.
        macOS does: every CGEvent has the modifier flags on it, which is authoritative, where
        Windows reports modifiers as ordinary key events that have to be counted.
        """
        if held is None and code in self.keymap.codes:
            if down:
                self._mods_down.add(code)
            else:
                self._mods_down.discard(code)
            return None, False

        if not down:
            # The key-up of a key whose key-down was swallowed is swallowed too.
            return None, self._swallowing.pop(code, None) is not None
        if code in self._swallowing:
            return None, True  # auto-repeat while the chord is held: fire once only

        if held is None:
            if self._key_state is not None:
                self._mods_down = {m for m in self._mods_down if self._key_state(m)}
            held = self.held()
        for name, chord in self.chords.items():
            if chord.code == code and chord.mods == held:
                self._swallowing[code] = name
                return name, True
        return None, False

    def texts(self) -> dict[str, str]:
        return {name: chord.text for name, chord in self.chords.items()}
