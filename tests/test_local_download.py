import hashlib
import os
import subprocess
import sys
from dataclasses import replace
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import httpx2
import pytest

from tacheles import local


@pytest.fixture
def snapshot(monkeypatch, tmp_path):
    files = {"model.safetensors": b"model weights", "preprocessor_config.json": b'{"ok": true}'}
    pins = {
        path: local.ModelFile(len(data), hashlib.sha256(data).hexdigest())
        for path, data in files.items()
    }
    monkeypatch.setitem(local.MODELS, "qwen3", replace(local.MODELS["qwen3"], files=pins))
    folder = local.model_path(tmp_path, "qwen3")
    folder.parent.mkdir()
    staging = folder.with_name(".qwen3.partial")
    return SimpleNamespace(files=files, folder=folder, staging=staging)


@pytest.fixture
def mock_modelscope(monkeypatch):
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
    model = replace(local.MODELS["qwen3"], repo="mlx-community/a repo", modelscope_revision="abc")
    url = local._modelscope_url(model, "dir/model + tokenizer.json")
    assert url == (
        "https://modelscope.cn/api/v1/models/mlx-community/a%20repo/repo"
        "?Revision=abc&FilePath=dir%2Fmodel+%2B+tokenizer.json"
    )


@pytest.mark.parametrize("reply", ["partial_206", "partial_200", "full_200", "wrong_206"])
def test_modelscope_resumes_a_partial_file(snapshot, tmp_path, mock_modelscope, reply):
    weights = snapshot.files["model.safetensors"]
    partial = snapshot.staging / ".cache" / "modelscope" / "model.safetensors"

    class InterruptedStream(httpx2.SyncByteStream):
        def __iter__(self):
            yield weights[:5]
            raise httpx2.ReadError("connection closed")

    mock_modelscope(lambda request: httpx2.Response(200, stream=InterruptedStream()))
    with pytest.raises(local.ModelConnectionError, match=r"modelscope\.cn.*--source huggingface"):
        local._download_model(tmp_path, "qwen3", {}, "modelscope")
    assert partial.read_bytes() == weights[:5]
    assert not snapshot.folder.exists()

    def response(request):
        assert request.url.host == "modelscope.cn"
        path = request.url.params["FilePath"]
        if path == "model.safetensors" and request.headers.get("Range") == "bytes=5-":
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
        return httpx2.Response(200, stream=httpx2.ByteStream(snapshot.files[path]))

    requests = mock_modelscope(response)
    assert local._download_model(tmp_path, "qwen3", {}, "modelscope") == "modelscope"
    assert requests.call_count == len(snapshot.files) + (reply == "wrong_206")
    weight_requests = [
        call.args[0].headers.get("Range")
        for call in requests.call_args_list
        if call.args[0].url.params["FilePath"] == "model.safetensors"
    ]
    assert weight_requests == (["bytes=5-", None] if reply == "wrong_206" else ["bytes=5-"])
    assert not partial.exists()
    for path, data in snapshot.files.items():
        assert (snapshot.folder / path).read_bytes() == data


@pytest.mark.parametrize("proxy", ["proxy.example:8080", "http://proxy.example:8080"])
def test_modelscope_uses_httpx_environment_mounts_on_redirect(
    snapshot, tmp_path, monkeypatch, clean_proxy_env, proxy
):
    cdn = "cdn-lfs-cn-1.modelscope.cn"
    monkeypatch.setenv("HTTPS_PROXY", proxy)
    monkeypatch.setenv("NO_PROXY", "*.modelscope.cn")
    proxied = Mock()
    direct = Mock()

    def redirect(request):
        assert request.url.host == "modelscope.cn"
        proxied(request)
        path = request.url.params["FilePath"]
        return httpx2.Response(302, headers={"Location": f"https://{cdn}/{path}"})

    def download(request):
        assert request.url.host == cdn
        direct(request)
        data = snapshot.files[request.url.path.lstrip("/")]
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
    assert local._download_model(tmp_path, "qwen3", {}, "modelscope") == "modelscope"
    assert proxied.call_count == direct.call_count == len(snapshot.files)
    for path, data in snapshot.files.items():
        assert (snapshot.folder / path).read_bytes() == data


def test_modelscope_names_missing_socks_package(snapshot, tmp_path, monkeypatch, clean_proxy_env):
    monkeypatch.setitem(sys.modules, "socksio", None)
    monkeypatch.setenv("HTTPS_PROXY", "http://existing.example:8080")
    monkeypatch.setattr(local, "_modelscope_file", Mock(side_effect=AssertionError))
    proxy = "socks5://proxy.example:1080"
    env = {"HTTPS_PROXY": proxy, "NO_PROXY": ""}
    with pytest.raises(local.LocalError, match=r"optional socksio package.*SOCKS proxy"):
        local._download_model(tmp_path, "qwen3", env, "modelscope")
    assert os.environ.get("HTTPS_PROXY") == "http://existing.example:8080"
    assert "NO_PROXY" not in os.environ
    assert not snapshot.folder.exists()


@pytest.mark.parametrize("source", ["auto", "modelscope"])
@pytest.mark.parametrize(
    ("bad_data", "message"),
    [(b"wrong weights", "SHA-256 mismatch"), (b"short", "size mismatch")],
)
def test_download_refuses_mismatches(
    snapshot, tmp_path, monkeypatch, mock_modelscope, source, bad_data, message
):
    data = {**snapshot.files, "model.safetensors": bad_data}
    chosen = "huggingface" if source == "auto" else source
    other = "modelscope" if chosen == "huggingface" else "huggingface"
    unused = Mock(side_effect=AssertionError)
    monkeypatch.setattr(local, f"_download_{other}", unused)

    def download(*_):
        snapshot.staging.mkdir()
        for path, contents in data.items():
            (snapshot.staging / path).write_bytes(contents)

    if chosen == "modelscope":
        mock_modelscope(
            lambda request: httpx2.Response(
                200, stream=httpx2.ByteStream(data[request.url.params["FilePath"]])
            )
        )
    else:
        monkeypatch.setattr(local, "_download_huggingface", download)
    with pytest.raises(local.LocalError, match=message):
        local._download_model(tmp_path, "qwen3", {}, source)
    assert not snapshot.folder.exists()
    assert not (snapshot.staging / "model.safetensors").exists()
    unused.assert_not_called()


def test_download_requires_the_preprocessor_file(snapshot, tmp_path, monkeypatch):
    def download(*_):
        snapshot.staging.mkdir()
        (snapshot.staging / "model.safetensors").write_bytes(snapshot.files["model.safetensors"])

    monkeypatch.setattr(local, "_download_huggingface", download)
    mirror = Mock(side_effect=AssertionError)
    monkeypatch.setattr(local, "_download_modelscope", mirror)
    with pytest.raises(local.LocalError, match="preprocessor_config.json is missing"):
        local._download_model(tmp_path, "qwen3", {}, "auto")
    assert not snapshot.folder.exists()
    mirror.assert_not_called()


@pytest.mark.parametrize(
    ("source", "exit_code", "fallback"),
    [("auto", 10, True), ("auto", 1, False), ("huggingface", 10, False)],
)
def test_huggingface_fallback_and_host_error(
    snapshot, tmp_path, monkeypatch, capsys, source, exit_code, fallback
):
    run = Mock(return_value=SimpleNamespace(returncode=exit_code))
    monkeypatch.setattr(local.subprocess, "run", run)

    def download(*_):
        snapshot.staging.mkdir()
        for path, data in snapshot.files.items():
            (snapshot.staging / path).write_bytes(data)

    mirror = Mock(side_effect=download)
    monkeypatch.setattr(local, "_download_modelscope", mirror)
    if fallback:
        assert local._download_model(tmp_path, "qwen3", {}, source) == "modelscope"
        out = capsys.readouterr().out
        assert "Model download from huggingface.co failed" in out
        assert "Downloaded qwen3 from modelscope.cn" in out
        mirror.assert_called_once()
    else:
        with pytest.raises(local.LocalError, match=r"huggingface\.co.*--source modelscope"):
            local._download_model(tmp_path, "qwen3", {}, source)
        mirror.assert_not_called()
        assert not snapshot.folder.exists()
    assert run.call_args.args[0][3:7] == [
        "https://huggingface.co",
        local.MODELS["qwen3"].repo,
        local.MODELS["qwen3"].revision,
        str(snapshot.staging),
    ]


@pytest.mark.parametrize(
    ("failure", "exit_code"),
    [
        (403, 10),
        (503, 10),
        (404, 1),
        (429, 1),
        (httpx2.ConnectError, 10),
        (httpx2.ReadTimeout, 10),
        (OSError, 1),
    ],
)
def test_hub_worker_classifies_wrapped_errors(monkeypatch, tmp_path, failure, exit_code):
    endpoint = "https://huggingface.co"
    monkeypatch.setattr(
        sys, "argv", ["worker", endpoint, "owner/repo", "revision", str(tmp_path), "config.json"]
    )
    request = httpx2.Request("GET", endpoint)
    if isinstance(failure, int):
        error = httpx2.HTTPStatusError(
            "upstream", request=request, response=httpx2.Response(failure, request=request)
        )
    else:
        error = failure("failure")

    def fetch_missing(*args, **kwargs):
        assert args == ("owner/repo", "config.json")
        assert kwargs == dict(
            revision="revision", local_dir=str(tmp_path), endpoint=endpoint, token=False
        )
        raise FileNotFoundError("missing from local cache") from error

    hub = ModuleType("huggingface_hub")
    hub.snapshot_download = Mock(return_value=str(tmp_path))
    hub.hf_hub_download = fetch_missing
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    with pytest.raises(SystemExit) as exc:
        exec(local._HUB_DOWNLOAD, {})
    assert exc.value.code == exit_code
    hub.snapshot_download.assert_called_once()


@pytest.mark.parametrize("status", [403, 502, 404])
def test_modelscope_host_error(snapshot, tmp_path, mock_modelscope, status):
    mock_modelscope(lambda request: httpx2.Response(status))
    with pytest.raises(
        local.LocalError, match=rf"modelscope\.cn.*HTTP {status}.*--source huggingface"
    ):
        local._download_model(tmp_path, "qwen3", {}, "modelscope")
    assert not snapshot.folder.exists()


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
