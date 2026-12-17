import asyncio
import hashlib
import plistlib
import socket
import stat
import sys
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from tacheles import cli, config, local
from tacheles.macos import local_server

requires_launch_agent_lock = pytest.mark.skipif(
    sys.platform == "win32", reason="the mlx-audio LaunchAgent lock requires POSIX fcntl"
)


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
    monkeypatch.setattr(local.shutil, "which", lambda name: None)
    for key in ("PIP_INDEX_URL", "PIP_PYPI_URL", "PIP_EXTRA_INDEX_URL"):
        monkeypatch.delenv(key, raising=False)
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
        "Model source: auto",
        "https://huggingface.co",
        "https://modelscope.ai",
        "4.70 GB",
        "convert to 8-bit MLX in the managed venv",
        "pypi.org (default)",
        "LaunchAgent",
        "8000",
        "tone",
        "restart",
    ):
        assert part in out
    install.assert_not_called()
    assert not managed.exists()
    assert not local_server.plist_path().exists()


@pytest.mark.parametrize("uv", [False, True])
def test_install_plan_lists_all_package_index_hosts(managed, monkeypatch, capsys, uv):
    monkeypatch.setattr(local.shutil, "which", lambda name: "/mock/uv" if uv else None)
    monkeypatch.delenv("PIP_PYPI_URL", raising=False)
    monkeypatch.setenv("PIP_INDEX_URL", "https://test-user:test-pass@pip.example/private-path")
    monkeypatch.setenv(
        "PIP_EXTRA_INDEX_URL", "https://test-user:test-pass@pip-extra.example https://pip2.example"
    )
    monkeypatch.setenv(
        "UV_INDEX", "mirror=https://test-user:test-pass@uv.example/private-path https://uv2.example"
    )
    monkeypatch.setenv("UV_DEFAULT_INDEX", "https://uv-default.example")
    monkeypatch.setenv("UV_INDEX_URL", "https://uv-legacy.example")
    monkeypatch.setenv("UV_EXTRA_INDEX_URL", "https://uv-extra.example https://uv2.example")
    assert cli.main(["local", "install", "--dry-run"]) == 0
    out = capsys.readouterr().out
    indexes = (
        "uv-default.example, uv-legacy.example, uv.example, uv2.example, uv-extra.example"
        if uv
        else "pip.example, pip-extra.example, pip2.example"
    )
    assert f"using {indexes}." in out
    for private in ("test-user", "test-pass", "private-path"):
        assert private not in out


@pytest.mark.parametrize(
    ("configured", "flags", "expected", "host"),
    [
        ("modelscope", [], "modelscope", "modelscope.ai"),
        ("modelscope", ["--source", "huggingface"], "huggingface", "huggingface.co"),
        ("huggingface", ["--source", "modelscope"], "modelscope", "modelscope.ai"),
    ],
)
def test_install_source_config_and_cli_override(
    managed, capsys, tmp_path, configured, flags, expected, host
):
    settings = tmp_path / "source.toml"
    settings.write_text(f'[local]\nmodel_source = "{configured}"\n')
    assert cli.main(["--config", str(settings), "local", "install", "--dry-run", *flags]) == 0
    (line,) = [
        line for line in capsys.readouterr().out.splitlines() if line.startswith("Model source")
    ]
    assert line == f"Model source: {expected} (https://{host})."
    assert not managed.exists()


def test_install_rejects_an_invalid_configured_source(managed, capsys, tmp_path):
    settings = tmp_path / "source.toml"
    settings.write_text('[local]\nmodel_source = ["modelscope"]\n')
    assert cli.main(["--config", str(settings), "local", "install", "--dry-run"]) == 1
    assert (
        "[local] model_source must be auto, huggingface, or modelscope" in capsys.readouterr().err
    )
    assert not managed.exists()


@pytest.mark.parametrize("choice", ["parakeet", "both"])
@pytest.mark.parametrize("action", ["--yes", "--dry-run"])
def test_modelscope_refuses_parakeet(managed, monkeypatch, capsys, choice, action):
    install = Mock(side_effect=AssertionError)
    monkeypatch.setattr(local, "_install_packages", install)
    assert cli.main(["local", "install", "--source", "modelscope", "--model", choice, action]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "tacheles local: Parakeet v3 for mlx-audio is not on modelscope.ai; "
        "use --source huggingface for parakeet, or --model qwen3\n"
    )
    install.assert_not_called()
    assert not managed.exists()


@pytest.mark.parametrize(
    ("source", "model", "download", "conversion"),
    [
        ("modelscope", "qwen3", "4.70 GB", True),
        ("huggingface", "qwen3", "2.47 GB", False),
        ("auto", "parakeet", "2.51 GB", False),
    ],
)
def test_install_plan_matches_selected_model_and_source(
    managed, capsys, source, model, download, conversion
):
    assert cli.main(["local", "install", "--dry-run", "--source", source, "--model", model]) == 0
    out = capsys.readouterr().out
    assert f"Approximate model download: {download}." in out
    assert ("convert to 8-bit MLX in the managed venv" in out) == conversion
    assert ("https://modelscope.ai" in out) == conversion
    assert not managed.exists()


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
    assert args[:2] == [str(managed / "venv/bin/python"), "-c"]
    assert args[args.index("--host") + 1] == "127.0.0.1"
    assert args[args.index("--port") + 1] == "8001"
    assert plist["RunAtLoad"] and plist["KeepAlive"]
    assert plist["Umask"] == 0o077
    assert plist["EnvironmentVariables"]["HF_HUB_OFFLINE"] == "1"
    assert plist["EnvironmentVariables"]["TMPDIR"] == str(managed / "tmp")
    assert plist["EnvironmentVariables"]["MLX_AUDIO_ALLOWED_ORIGINS"] == "http://127.0.0.1:8001"
    for key in ("StandardOutPath", "StandardErrorPath"):
        assert Path(plist[key]).is_relative_to(managed)


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX directory modes")
@pytest.mark.parametrize("existing", [False, True])
def test_install_makes_the_temporary_directory_private_before_start(managed, monkeypatch, existing):
    tmp = managed / "tmp"
    managed.mkdir(parents=True)
    if existing:
        tmp.mkdir()
        tmp.chmod(0o755)
    monkeypatch.setattr(local_server, "job_state", lambda: (False, None))
    monkeypatch.setattr(local_server, "_verify_origins", Mock())

    def start(port):
        job = plistlib.loads(local_server.plist_path().read_bytes())
        assert port == 8001
        assert job["EnvironmentVariables"]["TMPDIR"] == str(tmp)
        assert stat.S_IMODE(tmp.stat().st_mode) == 0o700
        return 123

    monkeypatch.setattr(local_server, "start", Mock(side_effect=start))
    with local_server.install(managed, 8001):
        local_server.start.assert_called_once_with(8001)


@pytest.mark.parametrize("permissive", [None, "OPTIONS", "POST"])
def test_origin_check_probes_the_running_app(monkeypatch, permissive):
    allowed_origin = "http://127.0.0.1:8001"
    peer = ("127.0.0.1", 49152)
    conn = Mock()
    conn.sock.getsockname.return_value = peer
    verify = Mock()
    monkeypatch.setattr(local_server, "verify_connection", verify)
    monkeypatch.setattr(local_server.http.client, "HTTPConnection", Mock(return_value=conn))

    def request(method, path, headers):
        assert path == "/v1/audio/transcriptions"
        assert verify.call_count == conn.request.call_count
        origin = headers["Origin"]
        if method == "OPTIONS":
            assert headers["Access-Control-Request-Method"] == "POST"
            allowed = origin == allowed_origin or permissive == method
            conn.getresponse.return_value.status = 200 if allowed else 400
            conn.getresponse.return_value.getheader.return_value = origin if allowed else None
        else:
            assert method == "POST" and headers == {"Origin": "https://example.invalid"}
            conn.getresponse.return_value.status = 422 if permissive == method else 403
            conn.getresponse.return_value.getheader.return_value = None

    conn.request.side_effect = request
    if permissive:
        with pytest.raises(local_server.ServerError, match="configured origins"):
            local_server._verify_origins(8001, 123)
    else:
        local_server._verify_origins(8001, 123)
    expected = [("OPTIONS", allowed_origin), ("OPTIONS", "https://example.invalid")]
    if permissive != "OPTIONS":
        expected.append(("POST", "https://example.invalid"))
    assert [
        (call.args[0], call.kwargs["headers"]["Origin"]) for call in conn.request.call_args_list
    ] == expected
    assert verify.call_count == conn.close.call_count == len(expected)
    verify.assert_called_with(123, 8001, peer)


@pytest.mark.parametrize(
    ("kind", "host", "extra_headers", "allowed"),
    [
        ("http", b"127.0.0.1:8001", [], True),
        ("http", b"127.0.0.1:8001", [(b"origin", b"http://127.0.0.1:8001")], True),
        ("http", b"127.0.0.1:8001", [(b"origin", b"https://example.invalid")], False),
        ("http", b"127.0.0.1:8001", [(b"origin", b"null")], False),
        ("http", b"127.0.0.1:8001", [(b"sec-fetch-site", b"cross-site")], False),
        ("http", b"example.invalid:8001", [], False),
        ("websocket", b"127.0.0.1:8001", [(b"origin", b"https://example.invalid")], False),
    ],
)
def test_launch_agent_rejects_untrusted_requests_before_mlx_audio(
    managed, monkeypatch, kind, host, extra_headers, allowed
):
    server = Mock()
    monkeypatch.setitem(sys.modules, "mlx_audio", SimpleNamespace(server=server))
    plist = local_server.plist(managed, 8001)
    monkeypatch.setenv(
        "MLX_AUDIO_ALLOWED_ORIGINS", plist["EnvironmentVariables"]["MLX_AUDIO_ALLOWED_ORIGINS"]
    )
    exec(plist["ProgramArguments"][2], {})
    assert [call[0] for call in server.mock_calls] == ["app.add_middleware", "main"]
    (guard,) = server.app.add_middleware.call_args.args
    scope = {
        "type": kind,
        "method": "POST",
        "path": "/v1/audio/transcriptions",
        "headers": [(b"host", host), *extra_headers],
    }
    handler = AsyncMock()
    receive = AsyncMock()
    send = AsyncMock()
    asyncio.run(guard(handler)(scope, receive, send))
    if allowed:
        handler.assert_awaited_once_with(scope, receive, send)
        send.assert_not_awaited()
    else:
        handler.assert_not_called()
        receive.assert_not_called()
        response = send.await_args_list[0].args[0]
        if kind == "http":
            assert response["status"] == 403
        else:
            assert response["type"] == "websocket.close"


@requires_launch_agent_lock
@pytest.mark.parametrize(
    "listener",
    ["other process", "replaced after health check", "managed", "server changing models"],
)
@pytest.mark.parametrize("change_data_home", [False, True])
def test_dictation_upload_requires_managed_connection(
    managed, monkeypatch, tmp_path, listener, change_data_home
):
    try:
        import httpcore2 as httpcore
    except ImportError:
        import httpcore

    from tacheles import output, session, transcribe

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "installer-share"))
    root = config.data_dir() / "local"
    port, pid = 8001, 123
    agent = local_server.plist_path()
    agent.parent.mkdir()
    agent.write_bytes(plistlib.dumps(local_server.plist(root, port)))
    local._save_activation(root, config.config_path(), "qwen3", port)
    if change_data_home:
        monkeypatch.delenv("XDG_DATA_HOME")
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    cfg = config.load_config()
    cfg.data["network"]["relay_mode"] = "managed"
    cfg.openai["base_url"] = "https://relay.example.com/v2"
    monkeypatch.setattr(transcribe, "find_api_key", Mock(side_effect=AssertionError))
    cfg.data["audio"]["boost_quiet"] = False
    cfg.data["general"]["history"] = False
    recording = tmp_path / "dictation.wav"
    local.write_clip(recording, [1] * 100)

    monkeypatch.setattr(local_server, "job_state", lambda: (True, pid))
    health = Mock()
    health.getresponse.return_value.status = 200
    monkeypatch.setattr(local_server.http.client, "HTTPConnection", Mock(return_value=health))

    def socket_info(pid, port, state, fields):
        if state == "LISTEN":
            return [] if listener == "other process" else [str(pid)]
        endpoint = "127.0.0.1:49152" if listener == "managed" else "127.0.0.1:49153"
        return [f"n127.0.0.1:{port}->{endpoint}"]

    monkeypatch.setattr(local_server, "_socket_info", socket_info)
    stream = Mock()
    stream.get_extra_info.side_effect = {"client_addr": ("127.0.0.1", 49152)}.get
    stream.read.return_value = (
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 16\r\n\r\n"
        b'{"text":"hello"}'
    )
    connect = Mock(return_value=stream)
    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", connect)
    deliver = Mock()
    monkeypatch.setattr(output, "deliver", deliver)

    dictation = session.Session(cfg, Mock())
    if listener == "server changing models":
        with (
            local_server.operation(),
            pytest.raises(transcribe.TranscribeError, match="Retry once it finishes"),
        ):
            dictation._transcribe(recording, 1, None)
        stream.write.assert_not_called()
    elif listener == "managed":
        result, _ = dictation._transcribe(recording, 1, None)
        assert result.text == "hello"
        assert b"RIFF" in b"".join(call.args[0] for call in stream.write.call_args_list)
    else:
        with pytest.raises(transcribe.TranscribeError, match="tacheles local start"):
            dictation._transcribe(recording, 1, None)
        stream.write.assert_not_called()
        deliver.assert_not_called()
    if listener in {"other process", "server changing models"}:
        health.request.assert_not_called()
        connect.assert_not_called()
    else:
        health.request.assert_called_once_with("GET", "/v1/models")
        stream.close.assert_called_once()


def test_only_unmarked_config_uses_plain_client(managed, monkeypatch):
    from tacheles import transcribe

    local._save_activation(managed, config.config_path(), "qwen3", 8001)
    cfg = config.load_config()
    cfg.data["local"].pop("managed")
    loopback = Mock(side_effect=[object(), object()])
    monkeypatch.setattr(transcribe, "loopback_client", loopback)
    transcribe.reset_client()
    try:
        plain = transcribe.get_client(cfg)
        loopback.assert_called_once_with(local_server.base_url(8001), 300, "local", max_retries=3)
        cfg.data["local"]["managed"] = True
        assert transcribe.get_client(cfg) is not plain
        assert loopback.call_args.kwargs["managed_root"] == managed
        cfg.data["local"].pop("server_root")
        with pytest.raises(transcribe.TranscribeError, match="Invalid managed"):
            transcribe.get_client(cfg)
        assert loopback.call_count == 2
    finally:
        transcribe.reset_client()


def test_unmanaged_local_transcribes_without_fcntl(monkeypatch, tmp_path, capsys):
    try:
        import httpx2 as httpx
    except ImportError:
        import httpx

    from tacheles import doctor, transcribe

    config.set_values(
        {
            ("transcription", "backend"): "local",
            ("local", "base_url"): "http://127.0.0.1:8080/v1",
            ("local", "model"): "local-whisper",
        },
        config.config_path(),
    )
    cfg = config.load_config()
    monkeypatch.setitem(sys.modules, "fcntl", None)
    forbidden = Mock(side_effect=AssertionError("unexpected managed mlx-audio check"))
    monkeypatch.setattr(local, "managed_root", forbidden)
    monkeypatch.setattr(local_server, "plist_path", forbidden)
    monkeypatch.setattr(local_server, "operation", forbidden)
    monkeypatch.setattr(transcribe, "_CLIENT_CACHE", {})
    requests = Mock(
        side_effect=[
            httpx.Response(200, json={"text": "hello"}),
            httpx.Response(200, json={"data": [{"id": "local-whisper"}]}),
        ]
    )
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", requests)
    connect = Mock(return_value=nullcontext())
    monkeypatch.setattr(socket, "create_connection", connect)
    recording = tmp_path / "dictation.wav"
    local.write_clip(recording, [1] * 100)

    with transcribe.get_client(cfg) as client:
        result = transcribe.transcribe_file(client, recording, cfg, config.Profile("default"))
        assert result.text == "hello"
        assert result.model == "local-whisper"
        assert doctor._probe_local(cfg) == (True, "")
        assert cli.main(["models"]) == 0
    assert "* local-whisper" in capsys.readouterr().out
    assert [call.args[0].url.path for call in requests.call_args_list] == [
        "/v1/audio/transcriptions",
        "/v1/models",
    ]
    connect.assert_called_once_with(("127.0.0.1", 8080), timeout=2)
    forbidden.assert_not_called()


@requires_launch_agent_lock
def test_doctor_and_models_refuse_an_unverified_server(managed, monkeypatch, capsys):
    from tacheles import doctor

    local._save_activation(managed, config.config_path(), "qwen3", 8001)
    agent = local_server.plist_path()
    agent.parent.mkdir()
    agent.write_bytes(plistlib.dumps(local_server.plist(managed, 8001)))
    monkeypatch.setattr(local_server, "job_state", lambda: (True, 123))
    monkeypatch.setattr(local_server, "_listens", lambda pid, port: False)
    connection = Mock(side_effect=AssertionError)
    monkeypatch.setattr(local_server.http.client, "HTTPConnection", connection)
    reachable, why = doctor._probe_local(config.load_config())
    assert not reachable and "Could not verify" in why
    assert cli.main(["models"]) == 1
    assert "Could not verify" in capsys.readouterr().err
    connection.assert_not_called()


@requires_launch_agent_lock
def test_bench_refuses_an_unverified_server_after_data_home_changes(managed, monkeypatch, tmp_path):
    from tacheles import local_bench

    local._save_activation(managed, config.config_path(), "qwen3", 8001)
    agent = local_server.plist_path()
    agent.parent.mkdir()
    agent.write_bytes(plistlib.dumps(local_server.plist(managed, 8001)))
    monkeypatch.setattr(local, "data_dir", lambda: tmp_path / "other-data")
    models = Mock(return_value=["qwen3"])
    monkeypatch.setattr(local, "installed_models", models)
    monkeypatch.setattr(local_bench, "_rss", lambda pid: None)
    monkeypatch.setattr(local_server, "job_state", lambda: (True, 123))
    monkeypatch.setattr(local_server, "restart", lambda port: 123)
    listener = Mock(return_value=False)
    monkeypatch.setattr(local_server, "_listens", listener)
    connection = Mock(side_effect=AssertionError)
    monkeypatch.setattr(local_server.http.client, "HTTPConnection", connection)
    assert cli.main(["local", "bench", "--recordings", "0"]) == 1
    models.assert_called_once_with(managed)
    assert listener.call_count == 3
    connection.assert_not_called()
    (report,) = managed.parent.glob("local-bench-*.md")
    assert report.read_text().count("request failed") == 3


@requires_launch_agent_lock
def test_use_switches_only_to_installed_models(managed, monkeypatch, tmp_path):
    settings = tmp_path / "alternate.toml"
    settings.write_text('[openai]\nmodel = "cloud"\n')
    monkeypatch.setattr(local_server, "installed_port", lambda: 8001)
    monkeypatch.setattr(local_server, "start", Mock(return_value=123))
    monkeypatch.setattr(local_server, "stop", Mock())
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


@pytest.mark.skipif(sys.platform == "win32", reason="requires permission to create symlinks")
def test_local_activation_restarts_with_the_config_symlink(managed, monkeypatch, tmp_path):
    target = tmp_path / "settings.toml"
    target.write_text('[transcription]\nbackend = "openai"\n')
    settings = tmp_path / "config.toml"
    settings.symlink_to(target.name)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(local_server, "installed_port", lambda: 8001)
    monkeypatch.setattr(local_server, "restart", Mock(return_value=123))
    monkeypatch.setattr(local, "installed_models", lambda root: ["qwen3"])

    assert cli.main(["--config", settings.name, "local", "use", "qwen3"]) == 0
    assert settings.is_symlink()
    assert config.load_config(target).get("transcription", "backend") == "local"
    local._restart_app.assert_called_once_with(settings)


@requires_launch_agent_lock
def test_use_restarts_the_server_before_activating_the_new_model(managed, monkeypatch):
    settings = config.config_path()
    url = local_server.base_url(8001)
    previous_model = str(managed / "models/qwen3")
    config.set_values(
        {
            ("transcription", "backend"): "local",
            ("local", "base_url"): url,
            ("local", "model"): previous_model,
        },
        settings,
    )
    monkeypatch.setattr(local_server, "installed_port", lambda: 8001)
    monkeypatch.setattr(local, "installed_models", lambda root: ["qwen3", "parakeet"])
    calls = Mock()

    def start(port):
        assert config.load_config(settings).get("local", "model") == previous_model
        return 123

    calls.start.side_effect = start
    monkeypatch.setattr(local_server, "stop", calls.stop)
    monkeypatch.setattr(local_server, "start", calls.start)
    monkeypatch.setattr(local, "_restart_app", calls.restart_app)

    assert cli.main(["local", "use", "parakeet"]) == 0
    assert [call[0] for call in calls.mock_calls] == ["stop", "start", "restart_app"]
    calls.start.assert_called_once_with(8001)
    assert config.load_config(settings).get("local", "model") == str(managed / "models/parakeet")


@pytest.mark.parametrize(
    ("system", "machine"), [("win32", "AMD64"), ("linux", "arm64"), ("darwin", "x86_64")]
)
@pytest.mark.parametrize(
    "command", [("install", "--yes"), ("use", "qwen3"), ("uninstall", "--yes")]
)
def test_local_refuses_unsupported_hosts_before_downloads(
    monkeypatch, capsys, system, machine, command
):
    monkeypatch.setattr(local.platform, "machine", lambda: machine)
    forbidden = Mock(side_effect=AssertionError("unexpected local server operation"))
    monkeypatch.setattr(local, "_install_packages", forbidden)
    monkeypatch.setattr(local, "_download_model", forbidden)
    monkeypatch.setattr(local_server, "operation", forbidden)
    with monkeypatch.context() as host:
        host.setattr(sys, "platform", system)
        assert cli.main(["local", *command]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "tacheles local requires macOS and native Apple Silicon (arm64).\n"
    forbidden.assert_not_called()


def test_confirmed_install_only_downloads_selected_model(managed, monkeypatch, capsys):
    ask = Mock(side_effect=["parakeet", "yes"])
    monkeypatch.setattr("builtins.input", ask)
    monkeypatch.setattr(local, "_download_env", Mock(return_value={}))
    install = Mock()
    download = Mock(return_value=nullcontext())
    check = Mock()
    setup = Mock(return_value=nullcontext())
    monkeypatch.setattr(local_server, "operation", nullcontext)
    monkeypatch.setattr(local, "_install_packages", install)
    monkeypatch.setattr(local, "_download_model", download)
    monkeypatch.setattr(local, "_smoke", check)
    monkeypatch.setattr(local_server, "install", setup)
    assert cli.main(["local", "install"]) == 0
    assert ask.call_count == 2
    install.assert_called_once_with(managed, {})
    download.assert_called_once_with(managed, "parakeet", {}, "auto")
    setup.assert_called_once_with(managed, 8001)
    assert check.call_args.args[2] == {"parakeet": local.model_path(managed, "parakeet")}
    cfg = config.load_config()
    assert cfg.get("local", "base_url") == "http://127.0.0.1:8001/v1"
    assert cfg.get("local", "model") == str(managed / "models/parakeet")
    assert cfg.get("local", "managed") is True
    assert cfg.get("local", "launch_agent") == local_server.LABEL
    assert cfg.get("local", "server_root") == str(managed)
    assert "recommended" in capsys.readouterr().out


@pytest.mark.parametrize("qwen3_source", ["modelscope", "huggingface"])
def test_install_both_uses_huggingface_for_parakeet(managed, monkeypatch, qwen3_source):
    files = {"config.json": b"{}"}
    pins = {
        path: local.ModelFile(len(data), hashlib.sha256(data).hexdigest())
        for path, data in files.items()
    }
    for name, model in local.MODELS.items():
        monkeypatch.setitem(local.MODELS, name, replace(model, files=pins))
    monkeypatch.setattr(local, "MODELSCOPE_QWEN3", replace(local.MODELSCOPE_QWEN3, files=pins))

    attempts = []

    def download(model, staging, env, source):
        attempts.append((model.repo, source))
        if model == local.MODELS["qwen3"] and qwen3_source == "modelscope":
            raise local._model_failure(source, connection=True)
        staging.mkdir(parents=True)
        for path, data in files.items():
            (staging / path).write_bytes(data)

    monkeypatch.setattr(local, "_download_snapshot", download)
    monkeypatch.setattr(
        local, "_convert_qwen3", lambda root, source, output, env: source.rename(output)
    )
    monkeypatch.setattr(local, "_download_env", Mock(return_value={}))
    monkeypatch.setattr(local, "_install_packages", Mock())
    monkeypatch.setattr(local, "_smoke", Mock())
    monkeypatch.setattr(local_server, "operation", nullcontext)
    monkeypatch.setattr(local_server, "install", Mock(return_value=nullcontext()))
    monkeypatch.setattr(local_server, "restart", Mock())

    assert cli.main(["local", "install", "--yes", "--model", "both"]) == 0
    qwen3_attempts = [(local.MODELS["qwen3"].repo, "huggingface")]
    if qwen3_source == "modelscope":
        qwen3_attempts.append((local.MODELSCOPE_QWEN3.repo, "modelscope"))
    assert attempts == [*qwen3_attempts, (local.MODELS["parakeet"].repo, "huggingface")]
    assert local.installed_models(managed) == ["qwen3", "parakeet"]


@requires_launch_agent_lock
@pytest.mark.parametrize(
    ("failure", "previous_port", "was_loaded"),
    [
        ("smoke", None, False),
        ("smoke", 8000, True),
        ("smoke", 8001, False),
        ("config", 8001, True),
        ("origins", 8000, True),
    ],
)
def test_install_rolls_back_server_and_config_on_failure(
    managed, monkeypatch, capsys, failure, previous_port, was_loaded
):
    from tacheles.macos import launchd

    settings = config.config_path()
    path = local_server.plist_path()
    previous_plist = None
    if previous_port:
        previous_plist = plistlib.dumps(local_server.plist(managed, previous_port))
        path.parent.mkdir()
        path.write_bytes(previous_plist)
        config.set_values(
            {
                ("local", "base_url"): local_server.base_url(previous_port),
                ("local", "model"): str(managed / "models/parakeet"),
                ("transcription", "backend"): "local",
            },
            settings,
        )
    else:
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text('[transcription]\nbackend = "openai"\n')
    previous_config = settings.read_bytes()
    loaded_port = previous_port if was_loaded else None
    registrations = []

    def launchctl(action, *args):
        nonlocal loaded_port
        if action == "print":
            return loaded_port is not None, "pid = 123" if loaded_port else ""
        if action == "bootout":
            registrations.append(("stop", loaded_port))
            loaded_port = None
        elif action == "bootstrap":
            loaded_port = local_server.installed_port()
            registrations.append(("start", loaded_port))
        else:
            pytest.fail(f"unexpected launchctl action {action}")
        return True, ""

    def smoke(root, port, names, cfg):
        assert loaded_port == port == 8001
        assert settings.read_bytes() == previous_config
        if failure == "smoke":
            raise local.LocalError("smoke failed")

    monkeypatch.setattr(launchd, "_launchctl", launchctl)
    monkeypatch.setattr(local_server, "wait_ready", Mock(return_value=123))
    origin_error = local_server.ServerError("origins failed") if failure == "origins" else None
    monkeypatch.setattr(local_server, "_verify_origins", Mock(side_effect=origin_error))
    monkeypatch.setattr(local, "_download_env", Mock(return_value={}))
    monkeypatch.setattr(local, "_install_packages", Mock())
    monkeypatch.setattr(local, "_download_model", Mock(return_value=nullcontext()))
    monkeypatch.setattr(local, "_smoke", smoke)
    if failure == "config":
        monkeypatch.setattr(
            local, "set_values", Mock(side_effect=config.ConfigError("config failed"))
        )

    assert cli.main(["local", "install", "--yes", "--model", "qwen3"]) == 1
    assert f"{failure} failed" in capsys.readouterr().err
    assert settings.read_bytes() == previous_config
    assert loaded_port == (previous_port if was_loaded else None)
    assert ("start", 8001) in registrations and ("stop", 8001) in registrations
    if previous_plist is None:
        assert not path.exists()
    else:
        assert path.read_bytes() == previous_plist
    local._restart_app.assert_not_called()


@requires_launch_agent_lock
@pytest.mark.parametrize(("flag", "removed"), [([], False), (["--yes"], True)])
@pytest.mark.parametrize("legacy", [False, True])
def test_uninstall_removes_service_and_asks_about_models(
    managed, monkeypatch, flag, removed, legacy
):
    monkeypatch.setattr("builtins.input", Mock(return_value="n"))
    for name in ("models", "venv", "logs", "tmp"):
        (managed / name).mkdir(parents=True)
    plist = local_server.plist_path()
    plist.parent.mkdir()
    job = local_server.plist(managed, 8001)
    if legacy:
        job["ProgramArguments"][1:3] = ["-m", "mlx_audio.server"]
        del job["Umask"], job["EnvironmentVariables"]["TMPDIR"]
    plist.write_bytes(plistlib.dumps(job))
    stop = Mock()
    monkeypatch.setattr(local_server, "stop", stop)
    assert cli.main(["local", "uninstall", *flag]) == 0
    stop.assert_called_once()
    assert not plist.exists()
    assert not (managed / "venv").exists()
    assert not (managed / "tmp").exists()
    assert (managed / "models").exists() is not removed


@requires_launch_agent_lock
def test_uninstall_refuses_a_different_install_root(managed, monkeypatch, tmp_path, capsys):
    plist = local_server.plist_path()
    plist.parent.mkdir()
    before = plistlib.dumps(local_server.plist(managed, 8001))
    plist.write_bytes(before)
    other_data = tmp_path / "other-data"
    monkeypatch.setattr(local, "data_dir", lambda: other_data)
    stop = Mock()
    monkeypatch.setattr(local_server, "stop", stop)
    roots = (managed, other_data / "local")
    for root in roots:
        for folder in ("venv", "models"):
            (root / folder).mkdir(parents=True)

    assert cli.main(["local", "uninstall", "--yes"]) == 1
    assert "does not match the selected install root" in capsys.readouterr().err
    stop.assert_not_called()
    assert plist.read_bytes() == before
    assert all((root / folder).is_dir() for root in roots for folder in ("venv", "models"))


@requires_launch_agent_lock
def test_uninstall_refuses_a_loaded_agent_with_no_plist(managed, monkeypatch, capsys):
    venv = managed / "venv"
    venv.mkdir(parents=True)
    monkeypatch.setattr(local_server, "job_state", lambda: (True, 123))
    stop = Mock()
    monkeypatch.setattr(local_server, "stop", stop)

    assert cli.main(["local", "uninstall", "--yes"]) == 1
    assert "Could not verify the install root" in capsys.readouterr().err
    stop.assert_not_called()
    assert venv.is_dir()


@requires_launch_agent_lock
def test_legacy_managed_server_can_be_stopped_before_reinstall(managed, monkeypatch):
    local._save_activation(managed, config.config_path(), "qwen3", 8001)
    plist = local_server.plist_path()
    plist.parent.mkdir()
    job = local_server.plist(managed, 8001)
    job["ProgramArguments"][1:3] = ["-m", "mlx_audio.server"]
    plist.write_bytes(plistlib.dumps(job))
    stop = Mock()
    monkeypatch.setattr(local_server, "stop", stop)

    assert cli.main(["local", "stop"]) == 0
    stop.assert_called_once()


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
    assert Path(env["UV_PYTHON_INSTALL_DIR"]).is_relative_to(managed)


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
    monkeypatch.setattr(
        local.transcribe, "loopback_client", lambda *args, **kwargs: nullcontext(client)
    )
    monkeypatch.setattr(local.transcribe, "transcribe_file", respond)
    monkeypatch.setattr(local_server, "stop", context.stop)
    monkeypatch.setattr(local_server, "start", context.start)
    models = {name: local.model_path(managed, name) for name in ("qwen3", "parakeet")}
    local._smoke(managed, 8001, models, config.load_config())
    assert requests == [("parakeet", False), ("parakeet", True), ("qwen3", False), ("qwen3", True)]
    assert capsys.readouterr().out.count("success in") == 4


@requires_launch_agent_lock
@pytest.mark.parametrize("reference", [False, True])
def test_bench_report_with_mocked_recordings_and_server(
    managed, monkeypatch, tmp_path, capsys, reference
):
    import stat
    from types import SimpleNamespace

    from tacheles import local_bench, transcribe

    newest = tmp_path / "newest.wav"
    local.write_clip(newest, [1] * local.RATE * 2)
    entries = [
        {"path": newest, "profile": "test-profile", "status": "failed"},
        {"path": tmp_path / "older.wav", "status": "done"},
    ]
    monkeypatch.setattr(local_bench.keep, "entries", lambda: entries)
    monkeypatch.setattr(
        local_bench,
        "resolve_profile",
        lambda cfg, name=None: config.Profile(name or "default", language="de"),
    )
    monkeypatch.setattr(local_server, "installed_port", lambda: 8001)
    monkeypatch.setattr(local_server, "job_state", lambda: (True, 123))
    monkeypatch.setattr(local_server, "start", Mock(return_value=123))
    monkeypatch.setattr(local_server, "stop", Mock())
    monkeypatch.setattr(local, "installed_models", lambda root: ["qwen3", "parakeet"])
    monkeypatch.setattr(local_bench, "_rss", lambda pid: 2048)
    calls = []

    def respond(file, model, **kwargs):
        name = Path(file.name).name
        calls.append((Path(model).name, name, kwargs))
        if name == "silence.wav":
            text = ""
        elif name == "quiet-white-noise.wav":
            text = "<noise> | text"
        else:
            text = "Ein deutscher Text" if Path(model).name == "qwen3" else "An English transcript"
        return SimpleNamespace(text=text)

    client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=respond)))
    direct = Mock(side_effect=lambda *args, **kwargs: nullcontext(client))

    def open_reference(cfg):
        assert local_server.start.call_count == local_server.stop.call_count == 3
        with local_server.operation(shared=True):
            return nullcontext(client)

    openai = Mock(side_effect=open_reference)
    monkeypatch.setattr(transcribe, "loopback_client", direct)
    monkeypatch.setattr(transcribe, "_build_client", openai)

    def label(root, results):
        for result in results:
            if result.text:
                result.language = "de" if result.text.startswith("Ein") else "en"
        return True

    monkeypatch.setattr(local_bench, "_guess_languages", label)
    flags = ["--reference", "openai"] if reference else []
    assert (
        cli.main(["local", "bench", "--recordings", "1", "--models", "qwen3", "parakeet", *flags])
        == 0
    )
    assert direct.call_count == 2
    assert all(call.args[0] == "http://127.0.0.1:8001/v1" for call in direct.call_args_list)
    assert local_server.start.call_count == local_server.stop.call_count == 3
    assert openai.call_count == int(reference)
    assert [name for _, name, _ in calls[:4]] == [
        "newest.wav",
        "silence.wav",
        "quiet-white-noise.wav",
        "louder-white-noise.wav",
    ]
    assert len(calls) == (12 if reference else 8)
    assert all(params["response_format"] == "json" for _, _, params in calls)
    (report_file,) = managed.parent.glob("local-bench-*.md")
    report = report_file.read_text()
    assert str(report_file) in capsys.readouterr().out
    assert stat.S_IMODE(report_file.stat().st_mode) == 0o600
    for part in (
        "Median (s)",
        "p90 (s)",
        "Real-time factor",
        "Peak server RSS",
        "2.0 MiB",
        "Ein deutscher Text (de, matches)",
        "An English transcript (en, differs)",
        "&lt;noise&gt; &#124; text",
        "| Silence | 1.00 | non-speech | *empty* | *empty* |",
        "Saved recordings used: 1",
    ):
        assert part in report
    assert "older.wav" not in report
    assert ("OpenAI reference |" in report) is reference


@requires_launch_agent_lock
def test_bench_runs_synthetic_clips_when_store_is_empty(managed, monkeypatch, capsys):
    from tacheles import local_bench

    monkeypatch.setattr(local_bench.keep, "entries", lambda: [])
    monkeypatch.setattr(local_server, "installed_port", lambda: 8001)
    monkeypatch.setattr(local_server, "job_state", lambda: (True, 123))
    monkeypatch.setattr(local_server, "restart", Mock(return_value=123))
    monkeypatch.setattr(local, "installed_models", lambda root: ["qwen3"])

    def trial(cfg, root, port, name, clips):
        with (
            pytest.raises(local_server.ServerError, match="Retry once it finishes"),
            local_server.operation(shared=True),
        ):
            pytest.fail("the server was available during a benchmark trial")
        assert len(clips) == 3 and all(clip.synthetic for clip in clips)
        return local_bench.Trial([local_bench.Output(seconds=s) for s in (1, 2, 3)], peak_kib=1024)

    monkeypatch.setattr(local_bench, "_trial", trial)
    assert cli.main(["local", "bench"]) == 0
    assert "No saved recordings found." in capsys.readouterr().out
    (report,) = managed.parent.glob("local-bench-*.md")
    assert "| qwen3 | 3/3 | 2.000 | 3.000 | 1.500 | 1.0 MiB |" in report.read_text()


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("German", "de"),
        (" DE_at ", "de"),
        ("Portuguese", "pt-BR"),
        ("Chinese", "zh-CN"),
        ("Cantonese", "zh-yue"),
        ("Filipino", "fil-PH"),
    ],
)
def test_bench_language_comparison_accepts_names_and_codes(name, code):
    from tacheles.local_bench import Output, _output_cell

    assert _output_cell(Output(text="Text", language=code), [name], False).endswith(", matches)")
    assert _output_cell(Output(text="Text", language=code), ["se"], False).endswith(", differs)")
