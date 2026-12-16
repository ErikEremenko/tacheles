import plistlib
from pathlib import Path
from unittest.mock import Mock

import pytest

from tacheles import cli, config, local
from tacheles.macos import local_server


@pytest.fixture
def managed(monkeypatch, tmp_path):
    root = tmp_path / "data" / "local"
    monkeypatch.setattr(local, "supported", lambda: True)
    monkeypatch.setattr(local, "data_dir", lambda: root.parent)
    monkeypatch.setattr(
        local_server, "plist_path", lambda: tmp_path / "LaunchAgents" / "server.plist"
    )
    monkeypatch.setattr(local_server, "choose_port", lambda: 8001)
    monkeypatch.setattr(local, "_restart_app", Mock())
    return root


def test_install_plan_does_not_prompt_or_make_changes(managed, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", Mock(side_effect=AssertionError))
    install = Mock(side_effect=AssertionError)
    monkeypatch.setattr(local, "_install_packages", install)
    assert cli.main(["local", "install", "--dry-run", "--model", "both"]) == 0
    out = capsys.readouterr().out
    for part in (
        "2.47 GB",
        "2.51 GB",
        "RAM",
        "venv",
        "snapshot",
        "LaunchAgent",
        "8000",
        "tone",
        "restart",
    ):
        assert part in out
    install.assert_not_called()
    assert not managed.exists()
    assert not local_server.plist_path().exists()


@pytest.mark.parametrize("answer", ["n", "", EOFError()])
def test_confirmation_precedes_install(managed, monkeypatch, answer):
    enter = Mock(side_effect=answer) if isinstance(answer, EOFError) else Mock(return_value=answer)
    monkeypatch.setattr("builtins.input", enter)
    install = Mock(side_effect=AssertionError)
    monkeypatch.setattr(local, "_install_packages", install)
    assert cli.main(["local", "install", "--model", "both"]) != 0
    enter.assert_called_once()
    install.assert_not_called()
    assert not managed.exists()


def test_server_plist_is_loopback_only(managed):
    plist = plistlib.loads(plistlib.dumps(local_server.plist(managed, 8001)))
    args = plist["ProgramArguments"]
    assert args[:3] == [str(managed / "venv/bin/python"), "-m", "mlx_audio.server"]
    assert args[args.index("--host") + 1] == "127.0.0.1"
    assert args[args.index("--port") + 1] == "8001"
    assert plist["RunAtLoad"] and plist["KeepAlive"]
    assert plist["EnvironmentVariables"]["HF_HUB_OFFLINE"] == "1"
    for key in ("StandardOutPath", "StandardErrorPath"):
        assert Path(plist[key]).is_relative_to(managed)


def test_use_switches_only_to_installed_models(managed, monkeypatch, tmp_path):
    settings = tmp_path / "alternate.toml"
    settings.write_text('[openai]\nmodel = "cloud"\n')
    monkeypatch.setattr(local_server, "installed_port", lambda: 8001)
    monkeypatch.setattr(local_server, "start", Mock(return_value=123))
    monkeypatch.setattr(local, "installed_models", lambda root: ["qwen3"])
    assert cli.main(["--config", str(settings), "local", "use", "parakeet"]) != 0
    assert config.load_config(settings).get("transcription", "backend") == "openai"
    assert cli.main(["--config", str(settings), "local", "use", "qwen3"]) == 0
    cfg = config.load_config(settings)
    assert cfg.get("transcription", "backend") == "local"
    assert cfg.get("local", "base_url") == "http://127.0.0.1:8001/v1"
    assert cfg.get("local", "model") == str(managed / "models/qwen3")
    assert cfg.openai["model"] == "cloud"
    local._restart_app.assert_called_once_with(settings)


@pytest.mark.parametrize(("system", "machine"), [("linux", "arm64"), ("darwin", "x86_64")])
def test_local_refuses_unsupported_hosts(monkeypatch, capsys, system, machine):
    monkeypatch.setattr(local.sys, "platform", system)
    monkeypatch.setattr(local.platform, "machine", lambda: machine)
    install = Mock(side_effect=AssertionError)
    monkeypatch.setattr(local, "_install_packages", install)
    assert cli.main(["local", "install", "--model", "qwen3", "--yes"]) != 0
    assert "macOS" in capsys.readouterr().err
    install.assert_not_called()


def test_confirmed_install_only_downloads_selected_model(managed, monkeypatch, capsys):
    ask = Mock(side_effect=["parakeet", "yes"])
    monkeypatch.setattr("builtins.input", ask)
    monkeypatch.setattr(local, "_download_env", Mock(return_value={}))
    install = Mock()
    download = Mock()
    check = Mock()
    setup = Mock()
    monkeypatch.setattr(local, "_install_packages", install)
    monkeypatch.setattr(local, "_download_model", download)
    monkeypatch.setattr(local, "_smoke", check)
    monkeypatch.setattr(local_server, "install", setup)
    assert cli.main(["local", "install"]) == 0
    assert ask.call_count == 2
    install.assert_called_once_with(managed, {})
    download.assert_called_once_with(managed, "parakeet", {})
    setup.assert_called_once_with(managed, 8001)
    assert check.call_args.args[2] == ["parakeet"]
    cfg = config.load_config()
    assert cfg.get("local", "base_url") == "http://127.0.0.1:8001/v1"
    assert cfg.get("local", "model") == str(managed / "models/parakeet")
    assert "recommended" in capsys.readouterr().out


@pytest.mark.parametrize(("flag", "removed"), [([], False), (["--yes"], True)])
def test_uninstall_removes_service_and_asks_about_models(managed, monkeypatch, flag, removed):
    monkeypatch.setattr("builtins.input", Mock(return_value="n"))
    for name in ("models", "venv", "logs"):
        (managed / name).mkdir(parents=True)
    plist = local_server.plist_path()
    plist.parent.mkdir()
    plist.write_text("test")
    stop = Mock()
    monkeypatch.setattr(local_server, "stop", stop)
    assert cli.main(["local", "uninstall", *flag]) == 0
    stop.assert_called_once()
    assert not plist.exists()
    assert not (managed / "venv").exists()
    assert (managed / "models").exists() is not removed


def test_download_environment_honors_network_configuration(managed, tmp_path, monkeypatch):
    proxy = "https://user:example-proxy-password@proxy.example.org"
    bundle = tmp_path / "roots.pem"
    bundle.touch()
    cfg = config.load_config()
    cfg.data["network"].update(proxy=proxy, ca_bundle=str(bundle))
    monkeypatch.setattr(local.network, "relay_token_from_keyring", lambda: None)
    env = local._download_env(cfg, managed)
    assert env["HTTPS_PROXY"] == env["HTTP_PROXY"] == proxy
    assert env["SSL_CERT_FILE"] == env["PIP_CERT"] == str(bundle)
    assert env["HF_HUB_DISABLE_XET"] == "1"
    assert Path(env["HF_HOME"]).is_relative_to(managed)


def test_smoke_checks_use_bundled_silence_and_generated_tone(managed, monkeypatch, capsys):
    import wave

    requests = []

    def respond(client, path, cfg, profile, model):
        with wave.open(str(path), "rb") as wav:
            samples = wav.readframes(wav.getnframes())
        requests.append((Path(model).name, any(samples)))
        assert local.transcribe.using_local(cfg)

    client = Mock()
    context = Mock()
    from contextlib import nullcontext

    monkeypatch.setattr(local.transcribe, "loopback_client", lambda *args: nullcontext(client))
    monkeypatch.setattr(local.transcribe, "transcribe_file", respond)
    monkeypatch.setattr(local_server, "stop", context.stop)
    monkeypatch.setattr(local_server, "start", context.start)
    local._smoke(managed, 8001, ["qwen3", "parakeet"], config.load_config())
    assert requests == [("parakeet", False), ("parakeet", True), ("qwen3", False), ("qwen3", True)]
    assert capsys.readouterr().out.count("success in") == 4
