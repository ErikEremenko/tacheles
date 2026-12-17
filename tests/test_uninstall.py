"""`tacheles uninstall` removes what the installers create, and nothing else.

It exists because of the failure that cost an afternoon: an exe from an earlier install, still
started by its Startup shortcut at every login, holding the global hotkey and failing on every
press, while a freshly installed copy reported itself healthy. Removing that cleanly was a
paragraph of PowerShell nobody should have to be sent.
"""

from __future__ import annotations

import sys

import pytest

from tacheles import cli
from tacheles.config import load_config


@pytest.fixture
def fake_windows_home(tmp_path, monkeypatch, on_windows):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    from tacheles.windows import uninstall

    target = uninstall.install_dir()
    target.mkdir(parents=True)
    (target / "tacheles.exe").write_text("not really an exe")
    (target / "_internal").mkdir()
    for link in uninstall.shortcut_paths():
        link.parent.mkdir(parents=True, exist_ok=True)
        link.write_text("shortcut")
    monkeypatch.setattr(uninstall, "stop_running", lambda timeout=5.0: True)
    monkeypatch.setattr(uninstall, "remove_from_path", lambda: True)
    return uninstall


def test_it_removes_the_build_and_both_shortcuts(fake_windows_home, capsys):
    uninstall = fake_windows_home
    assert uninstall.run(keep_data=True) == 0
    assert not uninstall.install_dir().exists()
    for link in uninstall.shortcut_paths():
        assert not link.exists(), link
    out = capsys.readouterr().out
    assert "PATH" in out


def test_the_startup_shortcut_is_one_of_them(fake_windows_home):
    """The specific thing that keeps an old build coming back at every login."""
    paths = [str(p) for p in fake_windows_home.shortcut_paths()]
    assert any("Startup" in p for p in paths), paths
    assert any(p.endswith("Programs\\Tacheles.lnk") or "Programs" in p for p in paths)


def test_settings_survive_unless_asked_for(fake_windows_home, capsys):
    """Uninstalling a program is not the same as throwing away what it produced."""
    from tacheles.config import config_dir, data_dir

    config_dir().mkdir(parents=True, exist_ok=True)
    (config_dir() / "config.toml").write_text("[general]\n")
    data_dir().mkdir(parents=True, exist_ok=True)
    (data_dir() / "history.jsonl").write_text("{}\n")

    fake_windows_home.run(keep_data=True)
    assert (config_dir() / "config.toml").exists()
    assert (data_dir() / "history.jsonl").exists()
    assert "--all" in capsys.readouterr().out

    fake_windows_home.run(keep_data=False)
    assert not (config_dir() / "config.toml").exists()


def test_a_dry_run_removes_nothing(fake_windows_home, capsys):
    uninstall = fake_windows_home
    assert uninstall.run(keep_data=False, dry_run=True) == 0
    assert uninstall.install_dir().exists()
    for link in uninstall.shortcut_paths():
        assert link.exists()
    assert "would remove" in capsys.readouterr().out


def test_nothing_installed_is_not_an_error(tmp_path, monkeypatch, on_windows, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    from tacheles.windows import uninstall

    monkeypatch.setattr(uninstall, "stop_running", lambda timeout=5.0: True)
    monkeypatch.setattr(uninstall, "remove_from_path", lambda: False)
    assert uninstall.run(keep_data=True) == 0
    assert "nothing to remove" in capsys.readouterr().out


def test_a_build_that_will_not_stop_is_reported(fake_windows_home, capsys):
    uninstall = fake_windows_home
    uninstall.stop_running = lambda timeout=5.0: False
    import tacheles.windows.uninstall as module

    module.stop_running = lambda timeout=5.0: False
    assert module.run(keep_data=True) == 1
    assert "still running" in capsys.readouterr().err


def test_linux_is_told_what_to_do_instead(monkeypatch, capsys):
    """Registered on every platform, because argparse's "invalid choice" helps nobody.

    Both platform flags are cleared: on a real Windows or macOS runner there genuinely is an
    uninstaller, and this test is about the platform where there is not.
    """
    from tacheles import macos, windows

    monkeypatch.setattr(windows, "ACTIVE", False)
    monkeypatch.setattr(macos, "ACTIVE", False)
    assert cli.main(["uninstall"]) == 1
    err = capsys.readouterr().err
    assert "pipx uninstall" in err
    assert "uninstall-hotkeys" in err


@pytest.mark.skipif(sys.platform == "win32", reason="the macOS half")
def test_macos_removes_the_login_item_and_only_its_own_symlink(tmp_path, monkeypatch, on_macos):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr("pathlib.Path.home", staticmethod(lambda: tmp_path))
    from tacheles.macos import launchd, local_server, uninstall

    app = uninstall.app_dir()
    app.mkdir(parents=True)
    (app / "tacheles").write_text("binary")
    link = uninstall.link_path()
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(app / "tacheles")
    monkeypatch.setattr(uninstall, "stop_running", lambda: None)
    monkeypatch.setattr(launchd, "installed", lambda: False)
    monkeypatch.setattr(local_server, "job_state", lambda: (False, None))

    assert uninstall.run(keep_data=True) == 0
    assert not app.exists()
    assert not link.exists() and not link.is_symlink()


@pytest.mark.skipif(sys.platform == "win32", reason="the macOS half")
def test_macos_leaves_a_binary_it_did_not_put_there(tmp_path, monkeypatch, on_macos, capsys):
    """Someone's pipx shim lives at the same path; deleting it would be rude and confusing."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr("pathlib.Path.home", staticmethod(lambda: tmp_path))
    from tacheles.macos import launchd, local_server, uninstall

    real = uninstall.link_path()
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_text("somebody else's tacheles")
    monkeypatch.setattr(uninstall, "stop_running", lambda: None)
    monkeypatch.setattr(launchd, "installed", lambda: False)
    monkeypatch.setattr(local_server, "job_state", lambda: (False, None))

    assert uninstall.run(keep_data=True) == 1
    assert real.exists()
    assert "not a symlink" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="the macOS half")
@pytest.mark.parametrize("keep_data", [True, False])
def test_macos_uninstall_removes_mlx_agent_before_app_data(
    tmp_path, monkeypatch, on_macos, capsys, keep_data
):
    import plistlib

    from tacheles.macos import launchd, local_server, uninstall

    monkeypatch.setattr("pathlib.Path.home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(uninstall, "stop_running", lambda: None)
    root = uninstall.data_dir() / "local"
    model = root / "models/qwen3"
    model.mkdir(parents=True)
    runtime = local_server.python(root)
    runtime.parent.mkdir(parents=True)
    runtime.touch()
    agent = local_server.plist_path()
    agent.parent.mkdir(parents=True)
    agent.write_bytes(plistlib.dumps(local_server.plist(root, 8001)))
    loaded = True

    def launchctl(action, target):
        nonlocal loaded
        assert target == local_server.target()
        if action == "bootout":
            assert agent.exists() and runtime.exists()
            loaded = False
            return True, ""
        assert action == "print"
        return loaded, "pid = 123" if loaded else ""

    monkeypatch.setattr(launchd, "_launchctl", launchctl)
    assert uninstall.run(keep_data=keep_data, dry_run=True) == 0
    assert f"would remove the mlx-audio LaunchAgent at {agent}" in capsys.readouterr().out
    assert loaded and agent.exists() and model.exists()
    assert uninstall.run(keep_data=keep_data) == 0
    assert not loaded and not agent.exists()
    assert model.exists() is keep_data
    assert runtime.exists() is keep_data


@pytest.mark.skipif(sys.platform == "win32", reason="the macOS half")
def test_macos_uninstall_refuses_during_local_install_with_different_data_home(
    tmp_path, monkeypatch, on_macos, capsys
):
    from contextlib import nullcontext
    from unittest.mock import Mock

    from tacheles import local
    from tacheles.macos import local_server, uninstall

    monkeypatch.setattr("pathlib.Path.home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(local, "supported", lambda: True)
    monkeypatch.setattr(local, "_install_packages", Mock())
    monkeypatch.setattr(local, "_smoke", Mock())
    monkeypatch.setattr(local, "_finish_activation", Mock())
    monkeypatch.setattr(local_server, "choose_port", lambda: 8001)
    monkeypatch.setattr(local_server, "install", Mock(return_value=nullcontext()))
    stop = Mock(side_effect=AssertionError)
    monkeypatch.setattr(uninstall, "stop_running", stop)

    def download(root, name, env, source):
        assert not local_server.plist_path().exists()
        with monkeypatch.context() as settings:
            settings.setenv("XDG_DATA_HOME", str(tmp_path / "other-share"))
            assert cli.main(["uninstall", "--all"]) == 1
        assert "Retry once it finishes" in capsys.readouterr().err
        stop.assert_not_called()
        return nullcontext()

    monkeypatch.setattr(local, "_download_model", Mock(side_effect=download))
    assert cli.main(["local", "install", "--yes"]) == 0
    local._download_model.assert_called_once()
    local_server.install.assert_called_once()


def test_load_config_still_works_after_all_this():
    assert load_config() is not None


# ------------------------------------------------------- the shims, and a Python install


def test_the_cmd_shims_are_removed_too(fake_windows_home, monkeypatch):
    """They live in WindowsApps, which is already on PATH, so a left-behind one keeps answering
    `tacheles` after everything it points at has gone."""
    uninstall = fake_windows_home
    for shim in uninstall.shim_paths():
        shim.parent.mkdir(parents=True, exist_ok=True)
        shim.write_text("@py -m tacheles %*")

    uninstall.run(keep_data=True)
    for shim in uninstall.shim_paths():
        assert not shim.exists(), shim


def test_the_shims_are_where_windows_already_looks(fake_windows_home):
    paths = [str(p) for p in fake_windows_home.shim_paths()]
    assert all("WindowsApps" in p for p in paths), paths
    assert any(p.endswith("tacheles.cmd") for p in paths)


def test_a_python_install_is_told_the_command_it_must_run_itself(
    fake_windows_home, monkeypatch, capsys
):
    """Windows will not let a process delete the package files it is running from, so saying so
    beats half-removing it and leaving no trace of what is left."""
    from tacheles import update

    monkeypatch.setattr(update, "detect", lambda: update.Install(update.PIP, "C:\\py\\python.exe"))
    fake_windows_home.run(keep_data=True)
    out = capsys.readouterr().out
    assert "still installed" in out
    assert "pip uninstall tacheles" in out


def test_a_pipx_install_is_told_about_pipx(fake_windows_home, monkeypatch, capsys):
    from tacheles import update

    monkeypatch.setattr(update, "detect", lambda: update.Install(update.PIPX, "C:\\py\\python.exe"))
    fake_windows_home.run(keep_data=True)
    assert "pipx uninstall tacheles" in capsys.readouterr().out


def test_a_frozen_build_is_not_told_to_run_pip(fake_windows_home, monkeypatch, capsys):
    from tacheles import update

    monkeypatch.setattr(
        update, "detect", lambda: update.Install(update.FROZEN, "C:\\Tacheles\\tacheles.exe")
    )
    fake_windows_home.run(keep_data=True)
    assert "pip uninstall" not in capsys.readouterr().out
