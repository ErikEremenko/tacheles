"""`tacheles run` end to end with the devices faked, plus the CLI, doctor and paths on Windows."""

import os
import sys
import time
from pathlib import Path

import pytest

from tacheles import cli, config, keep, output, session, transcribe
from tacheles.config import WINDOWS_DEFAULTS, load_config
from tacheles.desktop import capture
from tacheles.windows import agent as win_agent

WM_KEYDOWN, WM_KEYUP = 0x0100, 0x0101
CTRL_L, ALT_L, SPACE = 0xA2, 0xA4, 0x20


@pytest.fixture
def cfg():
    c = load_config()
    for section, values in WINDOWS_DEFAULTS.items():
        c.data.setdefault(section, {}).update(values)
    c.audio["max_seconds"] = 0
    c.notify["sound"] = False
    return c


@pytest.fixture
def agent(cfg, fake_portaudio, monkeypatch):
    from winfakes import FakeListener, RecordingTray

    a = win_agent.Agent(cfg, tray_factory=RecordingTray)
    a.matcher._key_state = None  # the fake key events are not physically pressed
    a.listener = FakeListener(win32_event_filter=a.on_key)
    return a


def _press(agent, *vks, flags=0):
    from winfakes import KeyEvent

    for vk in vks:
        assert agent.on_key(WM_KEYDOWN, KeyEvent(vk, flags)) is False
    for vk in reversed(vks):
        agent.on_key(WM_KEYUP, KeyEvent(vk, flags))


def test_the_chord_is_queued_and_swallowed(agent):
    _press(agent, CTRL_L, ALT_L, SPACE)
    assert agent._actions.get_nowait() == "toggle"
    assert agent.listener.suppressed == 2  # the space, down and up; never the modifiers
    assert agent._actions.empty()


def test_injected_keys_are_ignored(agent):
    """Our own Ctrl+V, and any other program's synthetic input, never trigger anything."""
    _press(agent, CTRL_L, ALT_L, SPACE, flags=win_agent.LLKHF_INJECTED)
    assert agent._actions.empty() and agent.listener.suppressed == 0


def test_a_broken_handler_does_not_stop_the_hook(agent, monkeypatch):
    def boom(vk, down):
        raise RuntimeError("bug")

    monkeypatch.setattr(agent.matcher, "feed", boom)
    from winfakes import KeyEvent

    assert agent.on_key(WM_KEYDOWN, KeyEvent(SPACE)) is False


def _fake_transcribe(calls):
    def fn(self, path, duration_s, profile_name):
        calls.append((path, profile_name))
        self.notifier.transcribing(duration_s)
        res = transcribe.TranscriptResult(
            text="hello", model="m", audio_seconds=duration_s, latency_s=0.1
        )
        self.notifier.done(res.text, duration_s, "paste")
        return res, output.DeliveryResult("paste", True, "pasted")

    return fn


def test_two_presses_record_and_transcribe(agent, monkeypatch):
    calls = []
    monkeypatch.setattr(session.Session, "_transcribe", _fake_transcribe(calls))
    agent.handle("toggle")
    assert session.read_state().state == session.RECORDING
    time.sleep(0.3)
    agent.handle("toggle")
    assert calls and calls[0][1] == "general"  # the default profile, resolved at start
    assert [s for s, _ in agent.tray.states] == ["recording", "transcribing", "done"]
    assert keep.read_meta(calls[0][0])["status"] == "done"


def test_the_coding_chord_uses_the_coding_profile(agent, monkeypatch):
    calls = []
    monkeypatch.setattr(session.Session, "_transcribe", _fake_transcribe(calls))
    agent.handle("coding")
    time.sleep(0.2)
    agent.handle("coding")
    assert calls[0][1] == "coding"


def test_a_failure_is_shown_and_the_audio_offered_again(agent, monkeypatch):
    def offline(self, *a):
        raise transcribe.TranscribeError("Could not reach api.openai.com")

    monkeypatch.setattr(session.Session, "_transcribe", offline)
    agent.handle("toggle")
    time.sleep(0.2)
    agent.handle("toggle")
    assert agent.tray.state == "error"
    assert agent.notifier.failed_path is not None and agent.notifier.failed_path.exists()
    assert agent._has_failed()


def test_cancel_keeps_the_recording(agent):
    agent.handle("toggle")
    time.sleep(0.1)
    agent.handle("cancel")
    assert keep.entries()[0]["status"] == "cancelled"
    assert session.read_state().state == session.IDLE


def test_the_safety_limit_stops_a_forgotten_recording(agent, monkeypatch):
    calls = []
    monkeypatch.setattr(session.Session, "_transcribe", _fake_transcribe(calls))
    agent.handle("toggle")
    time.sleep(0.2)
    started = session.read_state().started_at
    agent._autostop(started_at=started + 1, limit=1)  # a different recording: left alone
    assert session.read_state().state == session.RECORDING
    agent._autostop(started_at=started, limit=1)
    assert calls and agent.tray.toasts[-1][0] == "Recording auto-stopped"


def test_retry_from_the_tray_only_copies(agent, monkeypatch):
    """A click on the tray moves the focus to the taskbar, so a paste would go nowhere."""
    seen = []

    def retry(self, wav, profile_name=None):
        seen.append(self.cfg.general["output_mode"])

    monkeypatch.setattr(session.Session, "retry", retry)
    monkeypatch.setattr(keep, "latest_unfinished", lambda: {"path": "x.wav"})
    agent.retry_failed()
    assert seen == ["clipboard"]
    assert agent.cfg.general["output_mode"] == "auto"  # the agent's own config is untouched


@pytest.mark.parametrize("managed", [False, True])
def test_serve_installs_the_hook_and_stops_cleanly(agent, monkeypatch, managed):
    from winfakes import pynput_modules

    for name, module in pynput_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    if managed:
        agent.cfg.data["network"]["relay_mode"] = "managed"
    assert agent.serve() == 0
    assert agent.listener.running is False
    missing_key = ("No OpenAI API key", "Run `tacheles setup` in a terminal.")
    assert (missing_key in agent.tray.toasts) is not managed


# --------------------------------------------------------------------------- CLI


def test_recording_commands_point_at_the_background_app(on_windows, capsys):
    for command in ("toggle", "start", "stop", "cancel"):
        assert cli.main([command]) == 1
    assert "tacheles run" in capsys.readouterr().err


def test_setup_and_run_exist_only_where_there_is_a_background_app(monkeypatch):
    """Linux has neither: GNOME runs the hotkeys and `auth login` stores the key.

    Both platform flags have to be cleared to test the Linux case, because on a real Mac
    macos.ACTIVE is true and would keep the commands in the parser on its own.
    """
    from tacheles import macos, windows

    monkeypatch.setattr(windows, "ACTIVE", False)
    monkeypatch.setattr(macos, "ACTIVE", False)
    commands = cli.build_parser()._subparsers._group_actions[0].choices
    assert "setup" not in commands and "run" not in commands
    monkeypatch.setattr(windows, "ACTIVE", True)
    commands = cli.build_parser()._subparsers._group_actions[0].choices
    assert "setup" in commands and "run" in commands


def test_no_arguments_starts_the_background_app(on_windows, monkeypatch):
    started = []
    monkeypatch.setattr(win_agent, "run", lambda cfg, foreground=False: started.append(1) or 0)
    assert cli.main([]) == 0 and started == [1]


def test_hotkeys_lists_the_configured_chords(on_windows, monkeypatch, capsys):
    monkeypatch.setattr(win_agent, "is_running", lambda: False)
    assert cli.main(["hotkeys"]) == 0
    out = capsys.readouterr().out
    assert "Ctrl+Alt+Space" in out and "Ctrl+Alt+Esc" in out


def test_run_refuses_a_second_copy(on_windows, monkeypatch, capsys):
    monkeypatch.setattr(win_agent, "is_running", lambda: True)
    monkeypatch.setattr(win_agent, "launch", lambda cfg: pytest.fail("must not start another"))
    assert cli.main(["run"]) == 0
    assert "already running" in capsys.readouterr().out


def test_the_relaunch_command_carries_the_config(tmp_path, monkeypatch):
    p = tmp_path / "c.toml"
    p.write_text("")
    cfg = load_config(p)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert win_agent.self_command(cfg) == [sys.executable, "--config", str(p)]


# --------------------------------------------------------------------------- paths and config


def test_windows_folders_when_no_xdg_variable_is_set(on_windows, monkeypatch, tmp_path):
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setattr(config.tempfile, "tempdir", str(tmp_path / "Temp"))
    (tmp_path / "Temp").mkdir()
    assert config.config_dir() == tmp_path / "Roaming" / "tacheles"
    assert config.data_dir() == tmp_path / "Local" / "tacheles"
    assert config.runtime_dir() == tmp_path / "Temp" / "tacheles"


def test_the_config_template_reads_back_on_any_code_page(tmp_path):
    """`config init` writes an em dash; read with cp1252 that used to be a crash on Windows."""
    p = tmp_path / "config.toml"
    p.write_text(cli._default_config_toml(), encoding="utf-8")
    assert load_config(p).general["profile"] == "general"


def test_win_audio_registry_is_empty_after_the_agent_tests():
    assert capture._ACTIVE == {}


# ------------------------------------------------------- which copy is holding the hotkey


def test_the_running_agent_records_which_copy_it_is(on_windows, monkeypatch, tmp_path):
    """ "already running" sent someone chasing a healthy install for an afternoon while an exe
    from an earlier version held the hotkey and failed on every press."""
    from tacheles.config import data_dir, secure_dir
    from tacheles.desktop import instance

    monkeypatch.setattr(win_agent, "_claim", lambda: instance.claim(secure_dir(data_dir())) or True)
    win_agent._claim()
    me = instance.read(secure_dir(data_dir()))
    assert me is not None and me.is_me
    assert me.executable == sys.executable
    assert "pid" in me.describe() and sys.executable in me.describe()


def test_run_names_the_other_copy_instead_of_just_refusing(on_windows, monkeypatch, capsys):
    from tacheles.config import data_dir, secure_dir
    from tacheles.desktop import instance

    instance.claim(secure_dir(data_dir()))
    record = instance.read(secure_dir(data_dir()))
    # Pretend the record belongs to a frozen build in another process.
    import json

    instance.record_path(secure_dir(data_dir())).write_text(
        json.dumps(
            {
                "pid": record.pid + 1,
                "executable": "C:\\Users\\x\\AppData\\Local\\Programs\\Tacheles\\tacheles.exe",
                "started_at": record.started_at,
                "frozen": True,
            }
        )
    )
    monkeypatch.setattr(win_agent, "is_running", lambda: True)

    assert win_agent.run(load_config(), foreground=False) == 0
    out = capsys.readouterr().out
    assert "already running" in out
    assert "Programs\\Tacheles\\tacheles.exe" in out
    assert "tacheles uninstall" in out, "say how to get rid of it"


def test_the_same_install_running_is_not_mistaken_for_an_old_one(on_windows, monkeypatch, capsys):
    """The message Erik got right after a restart: it told him to uninstall the very copy he had
    just started. The agent runs under pythonw.exe and the command he typed under python.exe,
    from the same directory — another process, the same install."""
    import json

    from tacheles.config import data_dir, secure_dir
    from tacheles.desktop import instance

    beside = str(Path(sys.executable).parent / "pythonw.exe")
    instance.record_path(secure_dir(data_dir())).write_text(
        json.dumps(
            {
                "pid": os.getpid() + 1,
                "executable": beside,
                "started_at": 0.0,
                "frozen": bool(getattr(sys, "frozen", False)),
            }
        )
    )
    monkeypatch.setattr(win_agent, "is_running", lambda: True)

    assert win_agent.run(load_config(), foreground=False) == 0
    out = capsys.readouterr().out
    assert "is running (pid" in out
    assert "uninstall" not in out, "it is this install; there is nothing to uninstall"
