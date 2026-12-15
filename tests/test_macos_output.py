"""The macOS clipboard, paste chord and delivery, with pbcopy/pbpaste and the keys faked."""

import subprocess

import pytest

from tacheles import output
from tacheles.config import load_config
from tacheles.macos import clipboard


class FakePasteboard:
    """pbcopy and pbpaste against one string in memory."""

    def __init__(self):
        self.text = ""
        self.writes = 0
        self.fail_on_write = False

    def run(self, argv, **kwargs):
        tool = argv[0]
        if tool == "pbcopy":
            if self.fail_on_write:
                return subprocess.CompletedProcess(argv, 1, b"", b"no pasteboard")
            self.text = kwargs.get("input", b"").decode("utf-8")
            self.writes += 1
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        if tool == "pbpaste":
            return subprocess.CompletedProcess(argv, 0, self.text.encode("utf-8"), b"")
        raise AssertionError(f"unexpected command {argv}")


@pytest.fixture
def pasteboard(monkeypatch, on_macos):
    board = FakePasteboard()
    monkeypatch.setattr(clipboard.subprocess, "run", board.run)
    monkeypatch.setattr(clipboard, "can_open", lambda: True)
    monkeypatch.setattr(clipboard, "wait_for_modifiers", lambda timeout=2.0: True)
    return board


@pytest.fixture
def keys_sent(monkeypatch):
    sent = []
    monkeypatch.setattr(clipboard, "send_chord", lambda chord="cmd+v": sent.append(chord) or True)
    return sent


def test_set_and_get_round_trip(pasteboard):
    assert clipboard.set_text("hallo") is True
    assert clipboard.get_text() == "hallo"


def test_a_pasteboard_that_refuses_is_reported_not_swallowed(pasteboard):
    pasteboard.fail_on_write = True
    assert clipboard.set_text("hallo") is False


def test_copy_to_clipboard_goes_through_the_platform(pasteboard):
    assert output.copy_to_clipboard("über") is True
    assert clipboard.get_text() == "über"
    assert output.clipboard_contains("über") is True
    # There is no PRIMARY selection on a Mac, so asking for one is a no-op rather than a failure.
    assert output.copy_to_clipboard("x", primary=True) is True


def test_deliver_pastes_and_puts_the_old_clipboard_back(pasteboard, keys_sent, monkeypatch):
    monkeypatch.setattr(clipboard.time, "sleep", lambda s: None)
    cfg = load_config()
    cfg.data["general"] = {**cfg.general, "output_mode": "paste"}
    cfg.data["output"] = {**cfg.output, "restore_clipboard": True, "restore_delay_ms": 0}
    pasteboard.text = "something I was holding"

    result = output.deliver("hello world", cfg)
    assert result.injected and keys_sent == ["cmd+v"]

    # The restore runs on a thread; give it its turn.
    for _ in range(200):
        if pasteboard.text == "something I was holding":
            break
        import time

        time.sleep(0.005)
    assert pasteboard.text == "something I was holding"


def test_the_old_clipboard_is_not_restored_over_something_newer(pasteboard, keys_sent):
    """Restoring is only safe while the clipboard still holds exactly what we put there."""
    clipboard._schedule_restore("old text", ours="our transcript", delay_s=0)
    pasteboard.text = "the user copied this a moment ago"
    import time

    time.sleep(0.1)
    assert pasteboard.text == "the user copied this a moment ago"


def test_a_failed_paste_still_leaves_the_text_on_the_clipboard(pasteboard, monkeypatch):
    """Accessibility denied: CGEventPost gets nowhere, and the transcript must not be lost."""
    monkeypatch.setattr(clipboard, "send_chord", lambda chord="cmd+v": False)
    cfg = load_config()
    cfg.data["general"] = {**cfg.general, "output_mode": "paste"}

    result = output.deliver("the words", cfg)
    assert not result.injected
    assert result.mode == "clipboard"
    assert "Accessibility" in result.detail
    assert clipboard.get_text().startswith("the words")


def test_clipboard_mode_names_the_mac_chord(pasteboard):
    cfg = load_config()
    cfg.data["general"] = {**cfg.general, "output_mode": "clipboard"}
    result = output.deliver("text", cfg)
    assert "Cmd+V" in result.detail


def test_a_held_modifier_defers_to_the_clipboard(pasteboard, monkeypatch):
    monkeypatch.setattr(clipboard, "wait_for_modifiers", lambda timeout=2.0: False)
    cfg = load_config()
    cfg.data["general"] = {**cfg.general, "output_mode": "paste"}
    result = output.deliver("text", cfg)
    assert not result.injected and "modifier" in result.detail


def test_send_chord_refuses_a_modifier_it_does_not_know(on_macos):
    assert clipboard.send_chord("hyper+v") is False


def test_modifiers_held_is_false_where_coregraphics_is_missing(on_macos):
    """A machine that cannot be asked must not block pasting for ever."""
    assert clipboard.modifiers_held() is False
    assert clipboard.wait_for_modifiers(timeout=0.01) is True
