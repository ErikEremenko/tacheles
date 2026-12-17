import hashlib
import json
import os
import plistlib
import subprocess
import sys
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import httpx2
import pytest

from tacheles import cli, config, local
from tacheles.data.verify_qwen3_weights import verify, weights_agree
from tacheles.macos import launchd, local_server


@pytest.fixture
def snapshot(monkeypatch, tmp_path):
    shared = {"preprocessor_config.json": b'{"ok": true}'}
    files = {
        "model.safetensors": b"model weights",
        "config.json": b"{}",
        "model.safetensors.index.json": b"hf index",
        **shared,
    }
    official = {
        "model-00001-of-00002.safetensors": b"official shard 1",
        "model-00002-of-00002.safetensors": b"official shard 2",
        "config.json": b'{"model_type":"qwen3_asr"}',
        "model.safetensors.index.json": b"official index",
        **shared,
    }

    def pins(contents):
        return {
            path: local.ModelFile(len(data), hashlib.sha256(data).hexdigest())
            for path, data in contents.items()
        }

    monkeypatch.setitem(local.MODELS, "qwen3", replace(local.MODELS["qwen3"], files=pins(files)))
    monkeypatch.setattr(
        local, "MODELSCOPE_QWEN3", replace(local.MODELSCOPE_QWEN3, files=pins(official))
    )
    root = tmp_path / "tokenizer-data" / "local"
    folder = local.model_path(root, "qwen3")
    folder.parent.mkdir(parents=True)
    return SimpleNamespace(
        files=files,
        official=official,
        shared=shared,
        folder=folder,
        root=root,
        staging=folder.with_name(".qwen3.partial"),
        ms_staging=folder.with_name(".qwen3.modelscope.partial"),
    )


@pytest.fixture
def converter(snapshot, monkeypatch):
    def convert(argv, *, env, cwd, **kwargs):
        assert env["HF_HUB_OFFLINE"] == "1"
        if argv[1].endswith("verify_qwen3_weights.py"):
            assert Path(argv[1]).is_file()
            source, output = map(Path, argv[2:])
            assert source.name == "verified" and output.name == "converted"
            assert source.parent == output.parent
            assert (source / "model-00001-of-00002.safetensors").is_file()
            assert (output / "model.safetensors").is_file()
            assert not (output / local.CONVERSION_MANIFEST).exists()
            return SimpleNamespace(returncode=0)

        assert "tokenizer" in str(cwd)
        assert argv[argv.index("--hf-path") + 1] == "verified"
        source = cwd / "verified"
        output = Path(argv[argv.index("--mlx-path") + 1])
        assert argv == [
            str(local_server.python(snapshot.root)),
            "-m",
            "mlx_audio.convert",
            "--model-domain",
            "stt",
            "--hf-path",
            "verified",
            "--mlx-path",
            str(output),
            "--quantize",
            "--q-bits",
            "8",
            "--q-group-size",
            "64",
            "--q-mode",
            "affine",
        ]
        assert source.parent == output.parent
        assert {file.name: file.read_bytes() for file in source.iterdir()} == snapshot.official
        output.mkdir()
        files = {
            **snapshot.shared,
            "config.json": b'{"quantization":{"bits":8,"group_size":64,"mode":"affine"}}',
            "model.safetensors": b"converted MLX weights",
            "model.safetensors.index.json": b"converted index",
        }
        for path, data in files.items():
            (output / path).write_bytes(data)
        return SimpleNamespace(returncode=0)

    run = Mock(side_effect=convert)
    monkeypatch.setattr(local.subprocess, "run", run)
    return run


@pytest.mark.parametrize(
    ("converted", "expected"),
    [
        ([0.249, -0.5, 0.756, -0.997], True),
        ([-0.06, 0.82, -0.41, 0.35], False),
        ([0.0, 0.0, 0.0, 0.0], False),
        ([0.25, -0.5, 0.75, float("nan")], False),
        ([0.25, -0.5, 0.75], False),
    ],
)
def test_converted_weights_agree_within_quantization_tolerance(converted, expected):
    assert weights_agree([0.25, -0.5, 0.75, -1.0], converted) is expected


def test_weight_guard_reads_the_source_shard_and_checks_the_last_rows(monkeypatch, tmp_path):
    source = tmp_path / "verified"
    output = tmp_path / "converted"
    source.mkdir()
    output.mkdir()
    layer = "model.layers.0.self_attn.q_proj"
    source_key = f"thinker.{layer}.weight"
    shard = "model-00001-of-00002.safetensors"
    (source / "model.safetensors.index.json").write_text(
        json.dumps({"weight_map": {source_key: shard}})
    )
    (output / "config.json").write_text(json.dumps({"quantization": local.QWEN3_QUANTIZATION}))

    def tensor(last_row):
        array = MagicMock(shape=(65, 2), size=130)
        array.astype.return_value = array

        def batch(rows):
            chunk = Mock()
            chunk.reshape.return_value.tolist.return_value = (
                [0.25, -0.5] * 64 if rows.start == 0 else last_row
            )
            return chunk

        array.__getitem__.side_effect = batch
        return array

    packed, scales, biases = object(), object(), object()
    mx = Mock()
    mx.load.side_effect = [
        {source_key: tensor([0.75, -1.0])},
        {f"{layer}.weight": packed, f"{layer}.scales": scales, f"{layer}.biases": biases},
    ]
    mx.dequantize.return_value = tensor([-0.5, 0.25])
    monkeypatch.setitem(sys.modules, "mlx", SimpleNamespace(core=mx))
    monkeypatch.setitem(sys.modules, "mlx.core", mx)

    assert not verify(source, output)
    assert mx.load.call_args_list == [
        call(str(source / shard)),
        call(str(output / "model.safetensors")),
    ]
    mx.dequantize.assert_called_once_with(packed, scales, biases, **local.QWEN3_QUANTIZATION)


@pytest.fixture
def mock_downloads(monkeypatch):
    client = httpx2.Client

    def install_handler(handler):
        requests = Mock(side_effect=handler)
        monkeypatch.setattr(
            httpx2,
            "Client",
            lambda **kwargs: client(
                **{**kwargs, "transport": httpx2.MockTransport(requests), "trust_env": False}
            ),
        )
        return requests

    return install_handler


@pytest.fixture
def clean_proxy_env(monkeypatch):
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(key, raising=False)
        monkeypatch.delenv(key.lower(), raising=False)


def test_cli_import_and_parser_leave_http_client_unloaded():
    code = """\
import sys
from tacheles import cli

cli.build_parser()
assert 'httpx' not in sys.modules
assert 'httpx2' not in sys.modules
"""
    subprocess.run([sys.executable, "-c", code], check=True)


def test_modelscope_url_uses_encoded_file_path():
    model = replace(local.MODELSCOPE_QWEN3, repo="Qwen/a repo", revision="abc")
    url = local._modelscope_url(model, "dir/model + tokenizer.json")
    assert url == (
        "https://modelscope.ai/api/v1/models/Qwen/a%20repo/repo"
        "?Revision=abc&FilePath=dir%2Fmodel+%2B+tokenizer.json"
    )


def test_huggingface_url_uses_pinned_revision_and_encoded_file_path():
    model = replace(local.MODELS["qwen3"], repo="mlx-community/a repo", revision="abc")
    assert local._huggingface_url(model, "dir/model + tokenizer.json") == (
        "https://huggingface.co/mlx-community/a%20repo/resolve/abc/dir/model%20%2B%20tokenizer.json"
    )


def _requested_file(request, source):
    assert request.url.host == local.SOURCE_HOSTS[source]
    if source == "modelscope":
        return request.url.params["FilePath"]
    return request.url.path.rsplit("/", 1)[-1]


def _download_and_promote(root, name, env, source):
    with local._download_model(root, name, env, source) as candidate, ExitStack() as rollback:
        assert candidate is not None
        local._promote_model(candidate, local.model_path(root, name), rollback)
        rollback.pop_all()


@pytest.mark.parametrize("source", ["huggingface", "modelscope"])
@pytest.mark.parametrize("reply", ["partial_206", "partial_200", "full_200", "wrong_206"])
def test_download_resumes_a_partial_file(snapshot, mock_downloads, converter, reply, source):
    files = snapshot.official if source == "modelscope" else snapshot.files
    staging = snapshot.ms_staging if source == "modelscope" else snapshot.staging
    weight_path, weights = next(iter(files.items()))
    partial = staging / ".cache" / source / weight_path

    class InterruptedStream(httpx2.SyncByteStream):
        def __iter__(self):
            yield weights[:5]
            raise httpx2.ReadError("connection closed")

    mock_downloads(lambda request: httpx2.Response(200, stream=InterruptedStream()))
    with pytest.raises(local.ModelConnectionError):
        _download_and_promote(snapshot.root, "qwen3", {}, source)
    assert partial.read_bytes() == weights[:5]
    assert not snapshot.folder.exists()

    def response(request):
        path = _requested_file(request, source)
        if path == weight_path and request.headers.get("Range") == "bytes=5-":
            if reply.startswith("partial"):
                return httpx2.Response(
                    206 if reply == "partial_206" else 200,
                    headers={"Content-Range": f"bytes 5-{len(weights) - 1}/{len(weights)}"},
                    stream=httpx2.ByteStream(weights[5:]),
                )
            if reply == "wrong_206":
                return httpx2.Response(
                    206,
                    headers={"Content-Range": f"bytes 0-{len(weights) - 1}/{len(weights)}"},
                    stream=httpx2.ByteStream(weights),
                )
        else:
            assert "Range" not in request.headers
        return httpx2.Response(200, stream=httpx2.ByteStream(files[path]))

    requests = mock_downloads(response)
    _download_and_promote(snapshot.root, "qwen3", {}, source)
    assert requests.call_count == len(files) + (reply == "wrong_206")
    weight_requests = [
        call.args[0].headers.get("Range")
        for call in requests.call_args_list
        if _requested_file(call.args[0], source) == weight_path
    ]
    assert weight_requests == (["bytes=5-", None] if reply == "wrong_206" else ["bytes=5-"])
    assert not partial.exists()
    assert converter.call_count == (2 if source == "modelscope" else 0)
    installed = snapshot.shared if source == "modelscope" else snapshot.files
    for path, data in installed.items():
        assert (snapshot.folder / path).read_bytes() == data


@pytest.mark.parametrize("proxy", ["proxy.example:8080", "http://proxy.example:8080"])
def test_modelscope_uses_httpx_environment_mounts_on_redirect(
    snapshot, monkeypatch, clean_proxy_env, converter, proxy
):
    cdn = "cdn-lfs.modelscope.ai"
    monkeypatch.setenv("HTTPS_PROXY", proxy)
    monkeypatch.setenv("NO_PROXY", "*.modelscope.ai")
    proxied = Mock()
    direct = Mock()

    def redirect(request):
        assert request.url.host == "modelscope.ai"
        proxied(request)
        path = request.url.params["FilePath"]
        return httpx2.Response(302, headers={"Location": f"https://{cdn}/{path}"})

    def download(request):
        assert request.url.host == cdn
        direct(request)
        data = snapshot.official[request.url.path.lstrip("/")]
        return httpx2.Response(200, stream=httpx2.ByteStream(data))

    def proxy_transport(self, proxy, **kwargs):
        if proxy.url.host == "proxy.example":
            assert proxy.url == "http://proxy.example:8080"
            return httpx2.MockTransport(redirect)
        return httpx2.MockTransport(Mock(side_effect=AssertionError("unexpected proxy")))

    # Keep HTTPX's client, proxy mounts and redirect handling while replacing network I/O.
    monkeypatch.setattr(httpx2.Client, "_init_proxy_transport", proxy_transport)
    monkeypatch.setattr(
        httpx2.Client, "_init_transport", lambda *a, **k: httpx2.MockTransport(download)
    )
    _download_and_promote(snapshot.root, "qwen3", {}, "modelscope")
    assert proxied.call_count == direct.call_count == len(snapshot.official)
    for path, data in snapshot.shared.items():
        assert (snapshot.folder / path).read_bytes() == data


def test_modelscope_names_missing_socks_package(snapshot, monkeypatch, clean_proxy_env):
    monkeypatch.setitem(sys.modules, "socksio", None)
    monkeypatch.setenv("HTTPS_PROXY", "http://existing.example:8080")
    monkeypatch.setattr(local, "_download_file", Mock(side_effect=AssertionError))
    proxy = "socks5://proxy.example:1080"
    env = {"HTTPS_PROXY": proxy, "NO_PROXY": ""}
    with pytest.raises(local.LocalError, match=r"optional socksio package.*SOCKS proxy"):
        _download_and_promote(snapshot.root, "qwen3", env, "modelscope")
    assert os.environ.get("HTTPS_PROXY") == "http://existing.example:8080"
    assert "NO_PROXY" not in os.environ
    assert not snapshot.folder.exists()


@pytest.mark.parametrize("failure", [None, "exit", "incomplete", "weights"])
def test_modelscope_install(snapshot, mock_downloads, converter, monkeypatch, capsys, failure):
    def respond(request):
        assert request.url.path == "/api/v1/models/Qwen/Qwen3-ASR-1.7B/repo"
        assert request.url.params["Revision"] == "9bc8e030bd3b2aa345dea555a43ca6f2224feac1"
        path = _requested_file(request, "modelscope")
        return httpx2.Response(200, stream=httpx2.ByteStream(snapshot.official[path]))

    requests = mock_downloads(respond)
    if failure == "weights":
        convert = converter.side_effect

        def mismatched_weights(argv, **kwargs):
            result = convert(argv, **kwargs)
            if argv[1].endswith("verify_qwen3_weights.py"):
                result.returncode = 1
            return result

        converter.side_effect = mismatched_weights
    elif failure:
        converter.side_effect = None
        converter.return_value = SimpleNamespace(returncode=1 if failure == "exit" else 0)

    def smoke(root, port, models, cfg):
        assert list(models) == ["qwen3"]
        assert converter.call_count == 2
        candidate = models["qwen3"]
        assert (candidate / "model.safetensors").read_bytes() == b"converted MLX weights"
        if smoke_check.call_count == 1:
            assert candidate != snapshot.folder and not snapshot.folder.exists()
            assert cfg.get("local", "installed_model_source") is None
        else:
            assert candidate == snapshot.folder and not snapshot.ms_staging.exists()

    smoke_check = Mock(side_effect=smoke)
    monkeypatch.setattr(local, "supported", lambda: True)
    monkeypatch.setattr(local, "data_dir", lambda: snapshot.root.parent)
    monkeypatch.setattr(local, "_download_env", Mock(return_value={}))
    monkeypatch.setattr(local, "_install_packages", Mock())
    monkeypatch.setattr(local, "_restart_app", Mock())
    monkeypatch.setattr(local, "_smoke", smoke_check)
    monkeypatch.setattr(local_server, "operation", nullcontext)
    monkeypatch.setattr(local_server, "install", Mock(return_value=nullcontext()))
    monkeypatch.setattr(local_server, "choose_port", lambda: 8000)
    monkeypatch.setattr(local_server, "restart", Mock())
    args = ["local", "install", "--yes", "--model", "qwen3", "--source", "modelscope"]

    if failure:
        assert cli.main(args) == 1
        step = (
            "Verifying converted Qwen3 weights"
            if failure == "weights"
            else "Converting Qwen3 from ModelScope to 8-bit MLX"
        )
        assert step in capsys.readouterr().err
        assert not snapshot.folder.exists()
        assert not list(snapshot.folder.parent.glob("*/converted"))
        smoke_check.assert_not_called()
        assert not config.config_path().exists()
    else:
        assert cli.main(args) == 0
        assert cli.main(args) == 0
        assert converter.call_count == 2
        assert smoke_check.call_count == 2
        saved = config.load_config()
        assert saved.get("local", "model_source") == "auto"
        assert saved.get("local", "installed_model_source") == "modelscope"
        assert saved.get("local", "installed_model_format") == "mlx-8bit-converted"
        manifest = json.loads((snapshot.folder / local.CONVERSION_MANIFEST).read_text())
        assert manifest["revision"] == local.MODELSCOPE_QWEN3.revision
    assert requests.call_count == len(snapshot.official)


@pytest.mark.parametrize("failure", [None, "smoke", "config"])
def test_modelscope_replacement_keeps_previous_model_through_health_check(
    snapshot, mock_downloads, converter, monkeypatch, failure
):
    mock_downloads(
        lambda request: httpx2.Response(
            200, stream=httpx2.ByteStream(snapshot.official[_requested_file(request, "modelscope")])
        )
    )
    root = snapshot.root
    snapshot.folder.mkdir()
    for path, data in snapshot.files.items():
        (snapshot.folder / path).write_bytes(data)
    weights = snapshot.folder / "model.safetensors"
    settings = config.config_path()
    local._save_activation(root, settings, "qwen3", 8000)
    old_settings = settings.read_bytes()
    agent = root / "server.plist"
    old_plist = plistlib.dumps(local_server.plist(root, 8000))
    agent.write_bytes(old_plist)
    loaded_port = 8000

    def launchctl(action, *args):
        nonlocal loaded_port
        if action == "print":
            return loaded_port is not None, "pid = 123" if loaded_port else ""
        if action == "bootout":
            loaded_port = None
        elif action == "bootstrap":
            loaded_port = local_server.installed_port()
            if loaded_port == 8000:
                assert weights.read_bytes() == snapshot.files[weights.name]
        else:
            pytest.fail(f"unexpected launchctl action {action}")
        return True, ""

    def transcribe(client, clip, cfg, profile, model):
        candidate = Path(model)
        assert candidate != snapshot.folder
        assert candidate.is_relative_to(snapshot.folder.parent)
        assert (candidate / weights.name).read_bytes() == b"converted MLX weights"
        assert weights.read_bytes() == snapshot.files[weights.name]
        assert settings.read_bytes() == old_settings
        if failure == "smoke" and clip.name == "tone.wav":
            raise local.transcribe.TranscribeError("transcription failed")

    monkeypatch.setattr(local, "supported", lambda: True)
    monkeypatch.setattr(local, "data_dir", lambda: root.parent)
    monkeypatch.setattr(local, "_download_env", Mock(return_value={}))
    monkeypatch.setattr(local, "_install_packages", Mock())
    monkeypatch.setattr(local, "_restart_app", Mock())
    monkeypatch.setattr(local_server, "operation", nullcontext)
    monkeypatch.setattr(local_server, "plist_path", lambda: agent)
    monkeypatch.setattr(launchd, "_domain", lambda: "gui/123")
    monkeypatch.setattr(launchd, "_launchctl", launchctl)
    monkeypatch.setattr(local_server, "choose_port", lambda: 8001)
    monkeypatch.setattr(local_server, "wait_ready", Mock(return_value=123))
    monkeypatch.setattr(local_server, "_verify_origins", Mock())
    monkeypatch.setattr(local.transcribe, "loopback_client", Mock(return_value=nullcontext()))
    transcriptions = Mock(side_effect=transcribe)
    monkeypatch.setattr(local.transcribe, "transcribe_file", transcriptions)
    if failure == "config":

        def fail_activation(*args, **kwargs):
            assert weights.read_bytes() == b"converted MLX weights"
            raise config.ConfigError("config failed")

        monkeypatch.setattr(local, "set_values", fail_activation)

    result = cli.main(["local", "install", "--yes", "--model", "qwen3", "--source", "modelscope"])

    assert converter.call_count == 2
    assert transcriptions.call_count == 2
    assert not list(snapshot.folder.parent.rglob("converted"))
    assert not list(snapshot.folder.parent.rglob("previous"))
    if failure:
        assert result == 1
        assert weights.read_bytes() == snapshot.files[weights.name]
        assert settings.read_bytes() == old_settings
        assert agent.read_bytes() == old_plist
        assert loaded_port == 8000
        assert (snapshot.ms_staging / "model-00001-of-00002.safetensors").is_file()
        local._restart_app.assert_not_called()
    else:
        assert result == 0
        assert weights.read_bytes() == b"converted MLX weights"
        assert config.load_config().get("local", "model") == str(snapshot.folder)
        assert loaded_port == local_server.installed_port() == 8001
        assert not snapshot.ms_staging.exists()
        local._restart_app.assert_called_once_with(settings)


def test_modelscope_retry_reuses_checkpoint_after_interrupted_conversion(
    snapshot, mock_downloads, request
):
    snapshot.ms_staging.mkdir()
    for path, data in snapshot.official.items():
        (snapshot.ms_staging / path).write_bytes(data)

    code = """\
import os
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from tacheles import local

root, staging = map(Path, sys.argv[1:])
pins = {file.name: local.ModelFile(file.stat().st_size, local._sha256(file)) for file in staging.iterdir()}
local.MODELSCOPE_QWEN3 = replace(local.MODELSCOPE_QWEN3, files=pins)
local._download_snapshot = Mock()

def interrupt(root, source, output, env):
    output.mkdir()
    (output / "model.safetensors").write_bytes(b"incomplete conversion")
    os._exit(23)

local._convert_qwen3 = interrupt
with local._download_model(root, "qwen3", {}, "modelscope"):
    raise AssertionError("conversion should have been interrupted")
"""
    stopped = subprocess.run(
        [sys.executable, "-c", code, str(snapshot.root), str(snapshot.ms_staging)]
    )
    assert stopped.returncode == 23
    assert not snapshot.folder.exists()
    for path, data in snapshot.official.items():
        assert (snapshot.ms_staging / path).read_bytes() == data

    converter = request.getfixturevalue("converter")
    requests = mock_downloads(AssertionError("all pinned files are staged"))
    _download_and_promote(snapshot.root, "qwen3", {}, "modelscope")
    requests.assert_not_called()
    assert converter.call_count == 2
    assert (snapshot.folder / "model.safetensors").read_bytes() == b"converted MLX weights"
    assert not snapshot.ms_staging.exists()


def test_qwen3_discards_alternate_staging_only_after_success(snapshot, mock_downloads):
    snapshot.ms_staging.mkdir()
    for path, data in snapshot.official.items():
        (snapshot.ms_staging / path).write_bytes(data)

    def respond(request):
        path = _requested_file(request, "huggingface")
        return httpx2.Response(200, stream=httpx2.ByteStream(snapshot.files[path]))

    mock_downloads(respond)
    with (
        pytest.raises(local.LocalError, match="health check failed"),
        local._download_model(snapshot.root, "qwen3", {}, "huggingface"),
    ):
        raise local.LocalError("health check failed")

    for path, data in snapshot.official.items():
        assert (snapshot.ms_staging / path).read_bytes() == data

    requests = mock_downloads(AssertionError("all pinned files are staged"))
    _download_and_promote(snapshot.root, "qwen3", {}, "huggingface")
    requests.assert_not_called()
    assert not snapshot.ms_staging.exists()


@pytest.mark.parametrize("fresh", [True, False])
def test_activation_records_download_source_only_for_new_snapshots(
    snapshot, mock_downloads, monkeypatch, fresh
):
    def respond(request):
        assert fresh
        path = _requested_file(request, "huggingface")
        return httpx2.Response(200, stream=httpx2.ByteStream(snapshot.files[path]))

    requests = mock_downloads(respond)
    if not fresh:
        snapshot.folder.mkdir()
        for path, data in snapshot.files.items():
            (snapshot.folder / path).write_bytes(data)
        # Older activations guessed Hugging Face even when the host was unknown.
        config.set_values({("local", "installed_model_source"): "huggingface"})

    legacy = local.model_path(snapshot.root, "parakeet")
    legacy.mkdir()
    for path in local.MODELS["parakeet"].files:
        (legacy / path).touch()
    monkeypatch.setattr(local, "supported", lambda: True)
    monkeypatch.setattr(local, "data_dir", lambda: snapshot.root.parent)
    monkeypatch.setattr(local, "_download_env", Mock(return_value={}))
    monkeypatch.setattr(local, "_install_packages", Mock())
    monkeypatch.setattr(local, "_restart_app", Mock())
    monkeypatch.setattr(local, "_smoke", Mock())
    monkeypatch.setattr(local_server, "operation", nullcontext)
    monkeypatch.setattr(local_server, "install", Mock(return_value=nullcontext()))
    monkeypatch.setattr(local_server, "choose_port", lambda: 8000)
    monkeypatch.setattr(local_server, "installed_port", Mock(return_value=8000))
    monkeypatch.setattr(local_server, "restart", Mock())

    args = ["local", "install", "--yes", "--model", "qwen3"]
    expected_source = "huggingface" if fresh else None
    assert cli.main(args) == 0
    assert requests.call_count == (len(snapshot.files) if fresh else 0)
    assert config.load_config().get("local", "installed_model_source") == expected_source
    assert cli.main(["local", "use", "parakeet"]) == 0
    assert config.load_config().get("local", "installed_model_source") is None
    assert cli.main(["local", "use", "qwen3"]) == 0
    assert config.load_config().get("local", "installed_model_source") == expected_source


@pytest.mark.parametrize("source", ["auto", "modelscope"])
@pytest.mark.parametrize(
    ("bad_data", "message"),
    [(b"wrong", "SHA-256 mismatch"), (b"x", "size mismatch")],
)
def test_download_refuses_mismatches(
    snapshot, mock_downloads, converter, source, bad_data, message
):
    files = snapshot.official if source == "modelscope" else snapshot.files
    staging = snapshot.ms_staging if source == "modelscope" else snapshot.staging
    path = next(iter(files))
    # Keep the byte count for the SHA-256 case so it reaches the verifier.
    data = {
        **files,
        path: bad_data.ljust(len(files[path])) if message == "SHA-256 mismatch" else bad_data,
    }
    chosen = "huggingface" if source == "auto" else source
    mock_downloads(
        lambda request: httpx2.Response(
            200, stream=httpx2.ByteStream(data[_requested_file(request, chosen)])
        )
    )
    with pytest.raises(local.LocalError, match=message):
        _download_and_promote(snapshot.root, "qwen3", {}, source)
    assert not snapshot.folder.exists()
    assert not (staging / path).exists()
    converter.assert_not_called()


def test_download_requires_the_preprocessor_file(snapshot, monkeypatch):
    def download(model, staging, env, source):
        assert source == "huggingface"
        staging.mkdir()
        for path, data in snapshot.files.items():
            if path != "preprocessor_config.json":
                (staging / path).write_bytes(data)

    monkeypatch.setattr(local, "_download_snapshot", download)
    with pytest.raises(local.LocalError, match="preprocessor_config.json is missing"):
        _download_and_promote(snapshot.root, "qwen3", {}, "auto")
    assert not snapshot.folder.exists()


def test_download_promotes_only_verified_pins(snapshot, mock_downloads):
    snapshot.folder.mkdir()
    (snapshot.folder / "model.safetensors").write_bytes(b"corrupt weights")
    snapshot.staging.mkdir()
    for path, data in snapshot.files.items():
        (snapshot.staging / path).write_bytes(data)
    (snapshot.staging / "unexpected.safetensors").write_bytes(b"unverified weights")
    requests = mock_downloads(AssertionError("all pinned files are staged"))

    _download_and_promote(snapshot.root, "qwen3", {}, "huggingface")

    requests.assert_not_called()
    assert {path.name for path in snapshot.folder.iterdir()} == {
        *snapshot.files,
        local.DOWNLOAD_SOURCE,
    }
    assert (snapshot.folder / local.DOWNLOAD_SOURCE).read_text(encoding="ascii") == "huggingface\n"
    for path, data in snapshot.files.items():
        assert (snapshot.folder / path).read_bytes() == data
    assert not snapshot.staging.exists()


@pytest.mark.parametrize("source", ["auto", "huggingface"])
def test_huggingface_read_timeout_fallback(snapshot, mock_downloads, converter, capsys, source):
    cdn = "cdn.example"
    model = local.MODELS["qwen3"]
    weights = "model.safetensors"

    class StalledStream(httpx2.SyncByteStream):
        def __iter__(self):
            yield snapshot.files[weights][:5]
            raise httpx2.ReadTimeout("timed out while reading model weights")

    def respond(request):
        assert request.extensions["timeout"]["connect"] == 15
        assert request.extensions["timeout"]["read"] == 60
        if request.url.host == "huggingface.co":
            assert request.url.path == f"/{model.repo}/resolve/{model.revision}/{weights}"
            return httpx2.Response(302, headers={"Location": f"https://{cdn}/{weights}"})
        if request.url.host == cdn:
            return httpx2.Response(200, stream=StalledStream())
        assert (snapshot.staging / ".cache" / "huggingface" / weights).is_file()
        path = _requested_file(request, "modelscope")
        assert request.url.params["Revision"] == local.MODELSCOPE_QWEN3.revision
        assert "Range" not in request.headers
        return httpx2.Response(200, stream=httpx2.ByteStream(snapshot.official[path]))

    requests = mock_downloads(respond)
    expected_hosts = ["huggingface.co", cdn]
    if source == "auto":
        _download_and_promote(snapshot.root, "qwen3", {}, source)
        expected_hosts.extend(["modelscope.ai"] * len(snapshot.official))
        for path, data in snapshot.shared.items():
            assert (snapshot.folder / path).read_bytes() == data
        out = capsys.readouterr().out
        assert "Model download from huggingface.co failed" in out
        assert "Downloaded qwen3 from modelscope.ai" in out
        assert converter.call_count == 2
        assert not snapshot.staging.exists()
    else:
        with pytest.raises(
            local.ModelConnectionError, match=r"huggingface\.co.*--source modelscope"
        ):
            _download_and_promote(snapshot.root, "qwen3", {}, source)
        partial = snapshot.staging / ".cache" / source / weights
        assert partial.read_bytes() == snapshot.files[weights][:5]
        assert not snapshot.folder.exists()
    assert [call.args[0].url.host for call in requests.call_args_list] == expected_hosts


@pytest.mark.parametrize("source", ["huggingface", "modelscope"])
@pytest.mark.parametrize(
    ("status", "error"),
    [
        (403, local.ModelConnectionError),
        (502, local.ModelConnectionError),
        (404, local.LocalError),
        (429, local.LocalError),
    ],
)
def test_download_classifies_host_errors(snapshot, mock_downloads, source, status, error):
    mock_downloads(lambda request: httpx2.Response(status))
    alternate = "huggingface" if source == "modelscope" else "modelscope"
    with pytest.raises(
        error, match=rf"{local.SOURCE_HOSTS[source]}.*HTTP {status}.*--source {alternate}"
    ) as raised:
        _download_and_promote(snapshot.root, "qwen3", {}, source)
    assert type(raised.value) is error
    assert not snapshot.folder.exists()


def test_auto_parakeet_does_not_fall_back(tmp_path, mock_downloads):
    def offline(request):
        assert request.url.host == "huggingface.co"
        raise httpx2.ConnectError("offline")

    requests = mock_downloads(offline)
    with pytest.raises(local.ModelConnectionError, match=r"huggingface\.co.*Check your network"):
        _download_and_promote(tmp_path, "parakeet", {}, "auto")
    requests.assert_called_once()


@pytest.mark.parametrize(
    ("uv", "env", "expected"),
    [
        (True, {}, "pypi.org (default)"),
        (
            False,
            {"PIP_EXTRA_INDEX_URL": "https://test-user:test-pass@extra.example/private-path"},
            "extra.example, pypi.org (default)",
        ),
        (
            False,
            {
                "PIP_INDEX_URL": "https://test-user:test-pass@mirror.example/private-path",
                "PIP_EXTRA_INDEX_URL": "https://extra.example https://extra2.example",
            },
            "mirror.example, extra.example, extra2.example",
        ),
        (
            True,
            {
                "UV_INDEX": "mirror=https://test-user:test-pass@mirror.example/private-path https://mirror2.example",
                "UV_EXTRA_INDEX_URL": "https://extra.example",
                "UV_DEFAULT_INDEX": "default=https://default.example",
                "UV_INDEX_URL": "https://legacy.example",
            },
            "default.example, legacy.example, mirror.example, mirror2.example, extra.example",
        ),
    ],
)
def test_package_failure_lists_index_hosts_without_credentials(
    tmp_path, monkeypatch, uv, env, expected
):
    monkeypatch.setattr(local.shutil, "which", lambda name: "/mock/uv" if uv else None)
    monkeypatch.setattr(
        local.subprocess,
        "run",
        lambda argv, **_: SimpleNamespace(returncode=2 if "install" in argv else 0),
    )
    with pytest.raises(local.LocalError) as exc:
        local._install_packages(tmp_path, env)
    message = str(exc.value)
    assert f"Package index hosts are {expected}. If one of these was not reachable" in message
    for private in ("test-user", "test-pass", "private-path"):
        assert private not in message
