"""Delivery on Windows: clipboard first and read back, then Ctrl+V, then the old clipboard back.

The Win32 calls are replaced by recorders here; the tests marked for Windows use the real ones.
"""

import ctypes
import io
import sys
import types
import wave

import pytest

from tacheles import output
from tacheles.config import WINDOWS_DEFAULTS, load_config
from tacheles.windows import clipboard, hotkeys
from tacheles.windows import notify as win_notify


@pytest.fixture
def cfg():
    c = load_config()
    for section, values in WINDOWS_DEFAULTS.items():
        c.data.setdefault(section, {}).update(values)
    return c


@pytest.fixture
def desk(monkeypatch, on_windows):
    """A Windows desktop as the clipboard module sees it."""
    state = types.SimpleNamespace(
        clipboard="what you copied earlier",
        seq=41,
        chords=[],
        typed=[],
        restores=[],
        modifiers_released=True,
    )

    def set_text(text):
        state.clipboard = text
        state.seq += 1
        return True

    monkeypatch.setattr(clipboard, "snapshot", lambda: [(13, state.clipboard.encode())])
    monkeypatch.setattr(clipboard, "set_text", set_text)
    monkeypatch.setattr(clipboard, "get_text", lambda: state.clipboard)
    monkeypatch.setattr(clipboard, "sequence", lambda: state.seq)
    monkeypatch.setattr(clipboard, "wait_for_modifiers", lambda: state.modifiers_released)
    monkeypatch.setattr(clipboard, "send_chord", lambda c: state.chords.append(c) or True)
    monkeypatch.setattr(clipboard, "type_text", lambda t, d: state.typed.append(t) or True)
    monkeypatch.setattr(
        clipboard,
        "_schedule_restore",
        lambda saved, seq, delay, ours="": state.restores.append((seq, delay)),
    )
    # An ordinary editable window. Without this the chord depends on whatever has focus where
    # the tests run, and on a Windows runner that is a console, which wants ctrl+shift+v.
    state.window_class = "Notepad"
    state.exe = "C:\\Windows\\notepad.exe"
    monkeypatch.setattr(clipboard, "foreground_target", lambda: (state.window_class, state.exe))
    return state


def test_restore_is_scheduled_when_it_is_asked_for(cfg, desk):
    cfg.data["output"] = {**cfg.output, "restore_clipboard": True, "restore_delay_ms": 1000}
    cfg.data["general"] = {**cfg.general, "output_mode": "paste"}
    result = output.deliver("hello", cfg)
    assert result.injected is True
    # Recorded against the sequence number as it stood after the transcript was written.
    assert desk.restores == [(desk.seq, 1.0)]


def test_paste_writes_the_clipboard_sends_ctrl_v_and_keeps_it_there(cfg, desk):
    r = output.deliver("hello", cfg)
    assert (r.mode, r.injected) == ("paste", True)
    assert desk.clipboard == "hello "  # trailing space, as on Linux
    assert desk.chords == ["ctrl+v"]
    # No restore by default: the transcript stays on the clipboard so it can be pasted again.
    assert desk.restores == []


def test_delivery_into_a_console_uses_the_terminal_chord(cfg, desk):
    """What the CI runner itself is, and what caught this: Ctrl+V does nothing in conhost."""
    desk.window_class = "ConsoleWindowClass"
    desk.exe = "C:\\Windows\\System32\\cmd.exe"
    result = output.deliver("hello", cfg)
    assert result.injected is True
    assert desk.chords == [cfg.output["terminal_paste_chord"]]


def test_restore_can_be_switched_on(cfg, desk):
    cfg.output["restore_clipboard"] = True
    output.deliver("hello", cfg)
    assert desk.restores == [(desk.seq, 1.0)]


def test_clipboard_mode_never_sends_keys(cfg, desk):
    cfg.general["output_mode"] = "clipboard"
    r = output.deliver("hello", cfg)
    assert r.mode == "clipboard" and desk.chords == [] and desk.restores == []


def test_type_mode_types_after_writing_the_clipboard(cfg, desk):
    cfg.general["output_mode"] = "type"
    r = output.deliver("grüße, привет", cfg)
    assert r.mode == "type" and desk.typed == ["grüße, привет "]
    assert desk.clipboard == "grüße, привет "  # written first, so typing cannot lose it


def test_nothing_is_pasted_while_the_hotkey_is_still_held(cfg, desk):
    """Ctrl+Alt still down would turn Ctrl+V into Ctrl+Alt+V, Paste Special in Word."""
    desk.modifiers_released = False
    r = output.deliver("hello", cfg)
    assert r.mode == "clipboard" and r.injected is False and desk.chords == []


def test_a_clipboard_that_did_not_take_it_is_reported(cfg, desk, monkeypatch):
    monkeypatch.setattr(clipboard, "get_text", lambda: "the previous transcript")
    r = output.deliver("hello", cfg)
    assert r.mode == "none" and "tacheles last -c" in r.detail and desk.chords == []


def test_restore_only_when_nothing_new_was_copied(monkeypatch):
    restored = []
    monkeypatch.setattr(clipboard, "restore", lambda saved: restored.append(saved) or True)
    monkeypatch.setattr(clipboard, "sequence", lambda: 7)
    # Something took the transcript, so the clipboard no longer holds it: safe to restore.
    monkeypatch.setattr(clipboard, "get_text", lambda: "whatever the app put there")
    assert clipboard._restore_if_unchanged([(13, b"x")], 7, "the transcript") is True
    assert clipboard._restore_if_unchanged([(13, b"y")], 6, "the transcript") is False
    assert restored == [[(13, b"x")]]


def test_the_restore_never_takes_the_transcript_off_the_clipboard(monkeypatch):
    """The bug Erik hit: pasting does not change the clipboard sequence number, so the sequence
    check alone was true after every paste — delivered or silently dropped — and one second later
    the transcript was replaced by whatever had been there before."""
    restored = []
    monkeypatch.setattr(clipboard, "restore", lambda saved: restored.append(saved) or True)
    monkeypatch.setattr(clipboard, "sequence", lambda: 7)
    # Nothing consumed it: the transcript is still sitting on the clipboard.
    monkeypatch.setattr(clipboard, "get_text", lambda: "the transcript")

    assert clipboard._restore_if_unchanged([(13, b"old")], 7, "the transcript") is False
    assert restored == [], "a transcript nobody has taken must stay where it can be pasted"


def test_last_copy_uses_the_windows_clipboard(cfg, desk):
    assert output.copy_to_clipboard("again") and output.copy_to_clipboard("again", primary=True)
    assert desk.clipboard == "again"
    assert output.clipboard_contains("again")


def test_sendinput_structures_have_the_windows_x64_size():
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("64-bit layout")
    assert ctypes.sizeof(clipboard.INPUT) == 40
    assert ctypes.sizeof(clipboard.KEYBDINPUT) == 24


@pytest.mark.skipif(sys.platform != "win32", reason="the real Windows clipboard")
def test_real_clipboard_round_trip_and_restore():
    before = clipboard.snapshot()
    try:
        assert clipboard.set_text("tacheles ✓ grüße привет")
        assert clipboard.get_text() == "tacheles ✓ grüße привет"
        saved = clipboard.snapshot()
        assert clipboard.set_text("something else")
        seq = clipboard.sequence()
        # "a transcript" is not what is on the clipboard, so something took it: restore allowed.
        assert clipboard._restore_if_unchanged(saved, seq, "a transcript")
        assert clipboard.get_text() == "tacheles ✓ grüße привет"
        # And the guard the other way round: the transcript itself is left alone.
        assert clipboard.set_text("a transcript")
        assert not clipboard._restore_if_unchanged(saved, clipboard.sequence(), "a transcript")
        assert clipboard.get_text() == "a transcript"
    finally:
        if before:
            clipboard.restore(before)


@pytest.mark.skipif(sys.platform != "win32", reason="the real GetAsyncKeyState")
def test_modifier_state_can_be_read():
    assert clipboard.modifiers_held() in (True, False)


# --------------------------------------------------------------------------- sounds


def test_tones_are_valid_wavs():
    for name in win_notify.TONES:
        with wave.open(io.BytesIO(win_notify.tone_wav(name))) as w:
            assert w.getframerate() == win_notify.RATE and w.getnframes() > 1000


def test_cues_map_to_tones_files_and_aliases(monkeypatch):
    calls = []
    fake = types.ModuleType("winsound")
    fake.SND_MEMORY, fake.SND_NODEFAULT, fake.SND_ASYNC = 4, 2, 1
    fake.SND_FILENAME, fake.SND_ALIAS = 0x20000, 0x10000
    fake.PlaySound = lambda sound, flags: calls.append((sound, flags))
    monkeypatch.setitem(sys.modules, "winsound", fake)

    win_notify.play("complete", wait=True)  # the [notify] default for "done"
    assert calls[-1][0] == win_notify.tone_wav("done") and calls[-1][1] & fake.SND_MEMORY
    win_notify.play(r"C:\Windows\Media\chimes.wav", wait=True)
    assert calls[-1][1] & fake.SND_FILENAME
    win_notify.play("SystemAsterisk", wait=True)
    assert calls[-1][1] & fake.SND_ALIAS
    n = len(calls)
    win_notify.play("", wait=True)
    assert len(calls) == n


@pytest.mark.skipif(sys.platform != "win32", reason="the real winsound")
def test_playing_a_tone_never_raises_even_without_a_sound_card():
    win_notify.play("complete", wait=True)


def test_tray_notifier_follows_a_dictation(cfg):
    from winfakes import RecordingTray

    tray = RecordingTray()
    n = win_notify.TrayNotifier(cfg, tray, hint="Ctrl+Alt+Space")
    n.sound = False
    n.recording("coding")
    n.transcribing(3.2)
    n.done("hello world", 3.2, "paste")
    assert [s for s, _ in tray.states] == ["recording", "transcribing", "done"]
    assert "Pasted and copied: hello world" in tray.states[-1][1]
    assert tray.toasts == []  # a normal dictation leaves nothing in the notification centre


def test_a_failure_with_saved_audio_is_offered_again(cfg, tmp_path):
    from winfakes import RecordingTray

    tray = RecordingTray()
    n = win_notify.TrayNotifier(cfg, tray)
    n.sound = False
    n.failed("Could not reach api.openai.com", tmp_path / "x.wav")
    assert n.failed_path == tmp_path / "x.wav"
    assert tray.state == "error" and "recording saved" in tray.toasts[-1][0]


# --------------------------------------------------------------------------- the real chord path


class FakeUser32:
    """Enough user32 for send_chord: it records what SendInput was handed."""

    def __init__(self):
        self.sent: list[tuple[int, bool]] = []

    def MapVirtualKeyW(self, vk, _kind):  # noqa: N802 - the Win32 name
        return vk

    def GetForegroundWindow(self):  # noqa: N802
        return 0  # no focused window, so no target checks interfere

    def SendInput(self, count, array, _size):  # noqa: N802
        for i in range(count):
            event = array[i]
            self.sent.append((event.ki.wVk, bool(event.ki.dwFlags & clipboard.KEYEVENTF_KEYUP)))
        return count


@pytest.fixture
def win32(monkeypatch, on_windows):
    """send_chord against a fake SendInput, with the real parser and the real key building.

    Every other test in this file stubs `send_chord` itself, which is why a rename of Chord.vk to
    Chord.code went unnoticed until it reached a real Windows machine: the stub never built a key
    event, so nothing read the field. This one does.
    """
    from types import SimpleNamespace

    user32 = FakeUser32()
    monkeypatch.setattr(
        clipboard, "_api", lambda: SimpleNamespace(user32=user32, kernel32=SimpleNamespace())
    )
    return user32


def test_send_chord_builds_real_key_events_for_the_default_paste(win32):
    assert clipboard.send_chord("ctrl+v") is True
    ctrl, v = 0x11, hotkeys.KEYS["v"]
    # Down in order, then up in reverse, so nothing is left held.
    assert win32.sent == [(ctrl, False), (v, False), (v, True), (ctrl, True)]


def test_send_chord_handles_every_modifier_the_parser_accepts(win32):
    assert clipboard.send_chord("ctrl+shift+alt+win+insert") is True
    pressed = [vk for vk, up in win32.sent if not up]
    assert pressed[-1] == hotkeys.KEYS["insert"]
    assert set(pressed[:-1]) == {0x11, 0x10, 0x12, 0x5B}


def test_send_chord_refuses_a_chord_it_cannot_parse(win32):
    assert clipboard.send_chord("ctrl+banana") is False
    assert win32.sent == []


def test_deliver_pastes_through_the_real_chord_builder(win32, monkeypatch):
    """The end of the delivery path, with only the clipboard faked.

    Had this existed, the Chord.vk rename would have failed here rather than on the first
    dictation someone tried on Windows.
    """
    from tacheles.config import load_config

    held = {"text": "something else"}
    monkeypatch.setattr(clipboard, "snapshot", lambda: None)
    monkeypatch.setattr(clipboard, "set_text", lambda t: held.__setitem__("text", t) or True)
    monkeypatch.setattr(clipboard, "get_text", lambda: held["text"])
    monkeypatch.setattr(clipboard, "wait_for_modifiers", lambda timeout=2.0: True)
    monkeypatch.setattr(clipboard, "sequence", lambda: 1)

    cfg = load_config()
    cfg.data["general"] = {**cfg.general, "output_mode": "paste"}
    result = clipboard.deliver("hello", cfg)
    assert result.injected is True, result.detail
    assert win32.sent, "no key events reached SendInput"
    assert win32.sent[0][0] == 0x11  # Ctrl down first


# ----------------------------------------------------- choosing a chord, and refusing to paste


class FakeWindows:
    """A focused window, as GetForegroundWindow and friends would report it."""

    def __init__(self, window_class="Notepad", exe="C:\\Windows\\notepad.exe", openable=True):
        self.window_class = window_class
        self.exe = exe
        self.openable = openable

    def install(self, monkeypatch):
        monkeypatch.setattr(
            clipboard,
            "foreground_target",
            lambda: (self.window_class, self.exe if self.openable else ""),
        )


def test_a_terminal_gets_the_terminal_chord(cfg, desk, monkeypatch):
    """Ctrl+V does nothing in a console host, which looks exactly like being blocked."""
    FakeWindows("ConsoleWindowClass", "C:\\Windows\\System32\\cmd.exe").install(monkeypatch)
    assert clipboard.chord_for_target(cfg) == cfg.output["terminal_paste_chord"]


def test_an_ordinary_window_gets_the_ordinary_chord(cfg, desk, monkeypatch):
    FakeWindows("Notepad").install(monkeypatch)
    assert clipboard.chord_for_target(cfg) == cfg.output["paste_chord"]


def test_windows_terminal_is_recognised(cfg, desk, monkeypatch):
    FakeWindows("CASCADIA_HOSTING_WINDOW_CLASS").install(monkeypatch)
    assert clipboard.chord_for_target(cfg) == cfg.output["terminal_paste_chord"]


def test_no_focused_window_falls_back_to_the_configured_chord(cfg, desk, monkeypatch):
    monkeypatch.setattr(clipboard, "foreground_target", lambda: None)
    assert clipboard.chord_for_target(cfg) == cfg.output["paste_chord"]
    assert clipboard.target_is_unreachable() == ""


def test_a_window_that_cannot_be_opened_is_called_out(monkeypatch):
    """A process at a higher integrity level: SendInput reports success and Windows discards the
    keys, so this has to be noticed before they are sent rather than inferred afterwards."""
    FakeWindows("Notepad", openable=False).install(monkeypatch)
    why = clipboard.target_is_unreachable()
    assert "administrator" in why


def test_delivery_into_an_unreachable_window_keeps_the_transcript(cfg, desk, monkeypatch):
    FakeWindows("Notepad", openable=False).install(monkeypatch)
    cfg.data["general"] = {**cfg.general, "output_mode": "paste"}

    result = output.deliver("the words", cfg)
    assert result.injected is False
    assert result.mode == "clipboard"
    assert "Ctrl+V yourself" in result.detail
    assert desk.clipboard.startswith("the words")
    assert desk.chords == [], "no keys should have been sent at all"
