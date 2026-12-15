"""`tacheles run` on macOS: the lock, the event tap and the auto-stop."""

import sys

import pytest

from tacheles import session
from tacheles.config import MACOS_DEFAULTS, load_config
from tacheles.desktop import capture
from tacheles.macos import agent as mac_agent
from tacheles.macos import hotkeys

SPACE, KEY_C, ESC = 0x31, 0x08, 0x35
F_CTRL, F_OPTION, F_SHIFT = 0x00040000, 0x00080000, 0x00020000
KEY_DOWN, KEY_UP, FLAGS_CHANGED = 10, 11, 12


@pytest.fixture
def lock_in_tmp(tmp_path, monkeypatch, on_macos):
    monkeypatch.setattr(mac_agent, "lock_path", lambda: tmp_path / "agent.lock")
    yield tmp_path
    mac_agent._release()


@pytest.fixture
def quartz(monkeypatch):
    from macfakes import FakeQuartz

    fake = FakeQuartz()
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    return fake


def event(keycode, flags=0):
    return {"keycode": keycode, "flags": flags}


# --------------------------------------------------------------------------- one per user


def test_the_lock_keeps_it_to_one_agent(lock_in_tmp):
    assert mac_agent.is_running() is False
    assert mac_agent._claim() is True
    assert mac_agent.is_running() is True
    mac_agent._release()
    assert mac_agent.is_running() is False


def test_a_second_claim_is_refused_while_the_first_holds_it(lock_in_tmp):
    assert mac_agent._claim() is True
    assert mac_agent._claim() is False


def test_a_lock_file_left_behind_by_a_dead_agent_does_not_block(lock_in_tmp):
    """A pid file can go stale; a flock cannot outlive the process that took it."""
    (lock_in_tmp / "agent.lock").write_text("999999\n")
    assert mac_agent.is_running() is False
    assert mac_agent._claim() is True


def test_the_lock_records_the_pid_for_a_human_reading_it(lock_in_tmp):
    import os

    mac_agent._claim()
    assert (lock_in_tmp / "agent.lock").read_text().strip() == str(os.getpid())
    assert mac_agent._read_pid() == os.getpid()


# --------------------------------------------------------------------------- the tap


def _agent(cfg=None, **kw):
    from tacheles.desktop.tray import NullTray

    return mac_agent.Agent(cfg or load_config(), tray_factory=lambda menu: NullTray(), **kw)


def test_a_matching_chord_is_queued_and_swallowed(quartz, on_macos):
    a = _agent()
    assert a.on_key(KEY_DOWN, event(SPACE, F_CTRL | F_SHIFT)) is None  # swallowed
    assert a._actions.get_nowait() == "toggle"


def test_an_unmatched_key_passes_through_untouched(quartz, on_macos):
    a = _agent()
    passed = event(SPACE, 0)
    assert a.on_key(KEY_DOWN, passed) is passed
    assert a._actions.empty()


def test_each_binding_fires_its_own_action(quartz, on_macos):
    a = _agent()
    a.on_key(KEY_DOWN, event(KEY_C, F_CTRL | F_OPTION))
    assert a._actions.get_nowait() == "coding"
    a.on_key(KEY_UP, event(KEY_C, F_CTRL | F_OPTION))
    a.on_key(KEY_DOWN, event(ESC, F_CTRL | F_OPTION))
    assert a._actions.get_nowait() == "cancel"


def test_flags_changed_events_are_passed_on_and_queue_nothing(quartz, on_macos):
    a = _agent()
    flags = event(0x3B, F_CTRL)
    assert a.on_key(FLAGS_CHANGED, flags) is flags
    assert a._actions.empty()


def test_a_broken_handler_never_kills_the_tap(quartz, on_macos, monkeypatch):
    """macOS disables a tap whose callback raises, and does not always switch it back on."""
    a = _agent()
    monkeypatch.setattr(
        a.matcher, "feed", lambda *args, **kw: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    passed = event(SPACE, F_CTRL | F_SHIFT)
    assert a.on_key(KEY_DOWN, passed) is passed  # passed on, not swallowed, not raised


def test_without_quartz_the_key_is_passed_on(on_macos, monkeypatch):
    monkeypatch.setitem(sys.modules, "Quartz", None)
    a = _agent()
    passed = event(SPACE, F_CTRL | F_SHIFT)
    assert a.on_key(KEY_DOWN, passed) is passed
    assert a._actions.empty()


# --------------------------------------------------------------------------- auto-stop


def test_the_autostop_transcribes_a_forgotten_recording(quartz, on_macos, monkeypatch):
    cfg = load_config()
    cfg.data["audio"] = {**cfg.audio, "max_seconds": 1, "max_seconds_action": "transcribe"}
    a = _agent(cfg)
    stopped = []
    monkeypatch.setattr(
        session, "read_state", lambda: session.State(state=session.RECORDING, started_at=1.0)
    )
    monkeypatch.setattr(a, "_session", lambda cfg=None: _Fake(stopped))
    a._autostop(1.0, 1)
    assert stopped == ["stop"]


def test_the_autostop_can_discard_instead(quartz, on_macos, monkeypatch):
    cfg = load_config()
    cfg.data["audio"] = {**cfg.audio, "max_seconds": 1, "max_seconds_action": "discard"}
    a = _agent(cfg)
    stopped = []
    monkeypatch.setattr(
        session, "read_state", lambda: session.State(state=session.RECORDING, started_at=1.0)
    )
    monkeypatch.setattr(a, "_session", lambda cfg=None: _Fake(stopped))
    a._autostop(1.0, 1)
    assert stopped == ["cancel"]


def test_the_autostop_leaves_a_later_recording_alone(quartz, on_macos, monkeypatch):
    a = _agent()
    stopped = []
    monkeypatch.setattr(
        session, "read_state", lambda: session.State(state=session.RECORDING, started_at=99.0)
    )
    monkeypatch.setattr(a, "_session", lambda cfg=None: _Fake(stopped))
    a._autostop(1.0, 1)
    assert stopped == []


class _Fake:
    def __init__(self, log):
        self.log = log

    def stop(self):
        self.log.append("stop")

    def cancel(self):
        self.log.append("cancel")
        return True


# --------------------------------------------------------------------------- wiring


def test_the_hotkey_hint_is_shown_in_the_menu_bar_tooltip(quartz, on_macos):
    a = _agent()
    assert hotkeys.describe(MACOS_DEFAULTS["hotkeys"]["toggle"]) in a.tray.idle_text


def test_capture_registry_is_empty_after_these_tests():
    assert capture._ACTIVE == {}
