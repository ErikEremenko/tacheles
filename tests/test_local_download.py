import hashlib
import os
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace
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
    model = replace(local.MODELS["qwen3"], repo="mlx-community/a repo", modelscope_revision="abc")
    url = local._modelscope_url(model, "dir/model + tokenizer.json")
    assert url == (
        "https://modelscope.cn/api/v1/models/mlx-community/a%20repo/repo"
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


@pytest.mark.parametrize("source", ["huggingface", "modelscope"])
@pytest.mark.parametrize("reply", ["partial_206", "partial_200", "full_200", "wrong_206"])
def test_download_resumes_a_partial_file(snapshot, tmp_path, mock_downloads, reply, source):
    weights = snapshot.files["model.safetensors"]
    partial = snapshot.staging / ".cache" / source / "model.safetensors"

    class InterruptedStream(httpx2.SyncByteStream):
        def __iter__(self):
            yield weights[:5]
            raise httpx2.ReadError("connection closed")

    mock_downloads(lambda request: httpx2.Response(200, stream=InterruptedStream()))
    with pytest.raises(local.ModelConnectionError):
        local._download_model(tmp_path, "qwen3", {}, source)
    assert partial.read_bytes() == weights[:5]
    assert not snapshot.folder.exists()

    def response(request):
        path = _requested_file(request, source)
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

    requests = mock_downloads(response)
    assert local._download_model(tmp_path, "qwen3", {}, source) == source
    assert requests.call_count == len(snapshot.files) + (reply == "wrong_206")
    weight_requests = [
        call.args[0].headers.get("Range")
        for call in requests.call_args_list
        if _requested_file(call.args[0], source) == "model.safetensors"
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
    monkeypatch.setattr(local, "_download_file", Mock(side_effect=AssertionError))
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
def test_download_refuses_mismatches(snapshot, tmp_path, mock_downloads, source, bad_data, message):
    data = {**snapshot.files, "model.safetensors": bad_data}
    chosen = "huggingface" if source == "auto" else source
    mock_downloads(
        lambda request: httpx2.Response(
            200, stream=httpx2.ByteStream(data[_requested_file(request, chosen)])
        )
    )
    with pytest.raises(local.LocalError, match=message):
        local._download_model(tmp_path, "qwen3", {}, source)
    assert not snapshot.folder.exists()
    assert not (snapshot.staging / "model.safetensors").exists()


def test_download_requires_the_preprocessor_file(snapshot, tmp_path, monkeypatch):
    def download(model, staging, env, source):
        assert source == "huggingface"
        staging.mkdir()
        (staging / "model.safetensors").write_bytes(snapshot.files["model.safetensors"])

    monkeypatch.setattr(local, "_download_snapshot", download)
    with pytest.raises(local.LocalError, match="preprocessor_config.json is missing"):
        local._download_model(tmp_path, "qwen3", {}, "auto")
    assert not snapshot.folder.exists()


def test_download_promotes_only_verified_pins(snapshot, tmp_path, mock_downloads):
    snapshot.folder.mkdir()
    (snapshot.folder / "model.safetensors").write_bytes(b"corrupt weights")
    snapshot.staging.mkdir()
    for path, data in snapshot.files.items():
        (snapshot.staging / path).write_bytes(data)
    (snapshot.staging / "unexpected.safetensors").write_bytes(b"unverified weights")
    requests = mock_downloads(AssertionError("all pinned files are staged"))

    assert local._download_model(tmp_path, "qwen3", {}, "huggingface") == "huggingface"

    requests.assert_not_called()
    assert {path.name: path.read_bytes() for path in snapshot.folder.iterdir()} == snapshot.files
    assert not snapshot.staging.exists()


@pytest.mark.parametrize("source", ["auto", "huggingface"])
def test_huggingface_read_timeout_fallback(snapshot, tmp_path, mock_downloads, capsys, source):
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
        path = _requested_file(request, "modelscope")
        assert request.url.params["Revision"] == model.modelscope_revision
        assert "Range" not in request.headers
        return httpx2.Response(200, stream=httpx2.ByteStream(snapshot.files[path]))

    requests = mock_downloads(respond)
    expected_hosts = ["huggingface.co", cdn]
    if source == "auto":
        assert local._download_model(tmp_path, "qwen3", {}, source) == "modelscope"
        expected_hosts.extend(["modelscope.cn"] * len(snapshot.files))
        for path, data in snapshot.files.items():
            assert (snapshot.folder / path).read_bytes() == data
        out = capsys.readouterr().out
        assert "Model download from huggingface.co failed" in out
        assert "Downloaded qwen3 from modelscope.cn" in out
    else:
        with pytest.raises(
            local.ModelConnectionError, match=r"huggingface\.co.*--source modelscope"
        ):
            local._download_model(tmp_path, "qwen3", {}, source)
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
def test_download_classifies_host_errors(snapshot, tmp_path, mock_downloads, source, status, error):
    mock_downloads(lambda request: httpx2.Response(status))
    alternate = "huggingface" if source == "modelscope" else "modelscope"
    with pytest.raises(
        error, match=rf"{local.SOURCE_HOSTS[source]}.*HTTP {status}.*--source {alternate}"
    ) as raised:
        local._download_model(tmp_path, "qwen3", {}, source)
    assert type(raised.value) is error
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
