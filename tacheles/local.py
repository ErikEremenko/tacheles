"""Opt-in installation and selection of local speech models on Apple Silicon."""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import shutil
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import wave
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from . import network, transcribe, update
from .config import Config, Profile, config_path, data_dir, load_config, secure_dir, set_values
from .macos import launchd, local_server

PACKAGE = "mlx-audio[server,stt]==0.6.12"
LANGID = "py3langid==0.4.0"
DEFAULT_MODEL = "qwen3"
RATE = 16000
SOURCE_HOSTS = {"huggingface": "huggingface.co", "modelscope": "modelscope.ai"}
SOURCES = ("auto", *SOURCE_HOSTS)
PARAKEET_MODELSCOPE_ERROR = (
    "Parakeet v3 for mlx-audio is not on modelscope.ai; "
    "use --source huggingface for parakeet, or --model qwen3"
)
QWEN3_QUANTIZATION = {"bits": 8, "group_size": 64, "mode": "affine"}
CONVERSION_MANIFEST = ".tacheles-conversion.json"
DOWNLOAD_SOURCE = ".tacheles-download-source"
CONVERTED_FILES = ("config.json", "model.safetensors", "model.safetensors.index.json")


@dataclass(frozen=True)
class ModelFile:
    size: int
    sha256: str


@dataclass(frozen=True)
class Snapshot:
    repo: str
    revision: str
    files: dict[str, ModelFile]

    @property
    def download_gb(self) -> float:
        return sum(pin.size for pin in self.files.values()) / 1e9


@dataclass(frozen=True)
class Model(Snapshot):
    size_gb: float
    ram_gb: int
    description: str


MODELS = {
    "qwen3": Model(
        "mlx-community/Qwen3-ASR-1.7B-8bit",
        "a8379a2e2f9e313c9292cdf1af4055ab56d50d55",
        {
            "chat_template.json": ModelFile(
                1_161, "75a8cfca24f00de72d796fbfed6858fc9614ef3dabd8696684cc3bc03a9c58ff"
            ),
            "config.json": ModelFile(
                7_188, "1b76b3b6c655fc54595da025f7a96474ad9fa86363303fbdd61a7d8483ccfaf7"
            ),
            "generation_config.json": ModelFile(
                142, "1da527824d81e07118facff437e03f2e24a23311e3bdeb2368973fe77e5f275c"
            ),
            "merges.txt": ModelFile(
                1_671_853, "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5"
            ),
            "model.safetensors": ModelFile(
                2_463_307_541, "bf304b009cc7eca79283056f787b44c952d24ac22cec787b39732bba3c23c13c"
            ),
            "model.safetensors.index.json": ModelFile(
                78_968, "0a5d0ec11188602242ff81a9969883d0fdeb98cd5d85cd1413089d897c201af5"
            ),
            "preprocessor_config.json": ModelFile(
                330, "45e120a4eda2c20c5d7f2ea9354e63536bf35e27aa573fb7cdf78017b378770d"
            ),
            "tokenizer_config.json": ModelFile(
                12_487, "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c"
            ),
            "vocab.json": ModelFile(
                2_776_833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"
            ),
        },
        2.47,
        4,
        "recommended for multilingual dictation",
    ),
    "parakeet": Model(
        "mlx-community/parakeet-tdt-0.6b-v3",
        "ed2b7e8c15f9aaa0b5772e2efb986255eaef7e15",
        {
            "config.json": ModelFile(
                244_093, "f320f1292511f34ec47f513755fe20fd01dbfc09a925d42730e66059a6e1ef4c"
            ),
            "model.safetensors": ModelFile(
                2_508_288_736, "05e01c7f396c298cf7d23f61da7b504adeab698f0aaeafd9c82d198625464592"
            ),
            "tokenizer.model": ModelFile(
                360_916, "eacec2b0a77f336d4a2ca4a25a7047575d3c2b74de47e997f4c205126ed3135e"
            ),
            "tokenizer.vocab": ModelFile(
                101_024, "41130ff456706304a1adec782ccc9e003c4d417e8e324353d281be958cac4e17"
            ),
            "vocab.txt": ModelFile(
                46_772, "3cde1409fd78783a79b29ed4d32da57c746993856f7c8263bcb905d2e5839db7"
            ),
        },
        2.51,
        5,
        "faster, smaller architecture with automatic language detection",
    ),
}

MODELSCOPE_QWEN3 = Snapshot(
    "Qwen/Qwen3-ASR-1.7B",
    "9bc8e030bd3b2aa345dea555a43ca6f2224feac1",
    {
        ".gitattributes": ModelFile(
            2_260, "ca286dae04002f75b4e7a2b4c0782406adc57fd542b929a0092c2a6956cc217b"
        ),
        "README.md": ModelFile(
            57_456, "5058416891bc47a2051557765997e8c42f8eb78a0e33c3e775bd17d4b0ba4d50"
        ),
        "chat_template.json": ModelFile(
            1_161, "75a8cfca24f00de72d796fbfed6858fc9614ef3dabd8696684cc3bc03a9c58ff"
        ),
        "config.json": ModelFile(
            6_194, "2e74a751548b8ad7d7526d29365ad8144c345d8b412b1152d25dc6698452712f"
        ),
        "configuration.json": ModelFile(
            56, "c57f6a580d63f7465c6a22ba95847aee05a1ae1181f5abddffb943d9febda061"
        ),
        "generation_config.json": ModelFile(
            142, "1da527824d81e07118facff437e03f2e24a23311e3bdeb2368973fe77e5f275c"
        ),
        "merges.txt": ModelFile(
            1_671_853, "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5"
        ),
        "model-00001-of-00002.safetensors": ModelFile(
            4_220_320_824, "a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6"
        ),
        "model-00002-of-00002.safetensors": ModelFile(
            478_200_688, "6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc"
        ),
        "model.safetensors.index.json": ModelFile(
            64_821, "f994739fe38e5210b9e3e8ce6c6307315e2ceac3cb630e7b7414d69dce520f60"
        ),
        "preprocessor_config.json": ModelFile(
            330, "45e120a4eda2c20c5d7f2ea9354e63536bf35e27aa573fb7cdf78017b378770d"
        ),
        "tokenizer_config.json": ModelFile(
            12_487, "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c"
        ),
        "vocab.json": ModelFile(
            2_776_833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"
        ),
    },
)


class LocalError(RuntimeError):
    pass


class ModelConnectionError(LocalError):
    pass


def supported() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def model_path(root: Path, name: str) -> Path:
    return root / "models" / name


def _complete(folder: Path, model: Model) -> bool:
    return all((folder / name).is_file() for name in model.files)


def installed_models(root: Path) -> list[str]:
    return [name for name, model in MODELS.items() if _complete(model_path(root, name), model)]


def managed_root(cfg: Config) -> Path | None:
    settings = cfg.data.get("local", {})
    if "managed" not in settings:
        return None
    root = Path(str(settings.get("server_root", "")))
    if (
        settings["managed"] is not True
        or settings.get("launch_agent") != local_server.LABEL
        or not root.is_absolute()
        or settings.get("model") not in {str(model_path(root, name)) for name in MODELS}
    ):
        raise local_server.ServerError(
            "Invalid managed mlx-audio settings. Run `tacheles local install` to repair them."
        )
    return root


def add_commands(parser) -> None:
    def nonnegative(value: str) -> int:
        from argparse import ArgumentTypeError

        number = int(value)
        if number < 0:
            raise ArgumentTypeError("must be zero or more")
        return number

    commands = parser.add_subparsers(dest="local_command", required=True)
    install = commands.add_parser("install", help="install mlx-audio and selected speech models")
    install.add_argument("--model", choices=(*MODELS, "both"))
    install.add_argument(
        "--source",
        choices=SOURCES,
        help=(
            "override [local] model_source. The huggingface and modelscope options use "
            "huggingface.co and modelscope.ai, respectively. Auto (default) falls back "
            "to ModelScope on a Hugging Face connection failure for Qwen3 only."
        ),
    )
    install.add_argument("--yes", action="store_true", help="approve package and model downloads")
    install.add_argument(
        "--dry-run", action="store_true", help="show the install plan without changes"
    )
    choose = commands.add_parser("use", help="activate an installed model")
    choose.add_argument("model", choices=MODELS)
    commands.add_parser("start", help="load the local server")
    commands.add_parser("stop", help="unload the local server for this login session")
    commands.add_parser("status", help="show server and model status")
    uninstall = commands.add_parser("uninstall", help="remove the server and optionally its models")
    uninstall.add_argument("--yes", action="store_true", help="also delete the downloaded models")
    bench = commands.add_parser(
        "bench", help="compare installed models on saved and synthetic audio"
    )
    bench.add_argument("--recordings", type=nonnegative, default=30)
    bench.add_argument("--models", nargs="+", choices=MODELS, help="default: all installed models")
    bench.add_argument(
        "--reference", choices=("openai",), help="also send clips to the OpenAI backend"
    )


def _ask(prompt: str) -> str:
    try:
        return input(prompt).strip().lower()
    except EOFError:
        return ""


def _show_models() -> None:
    for name, model in MODELS.items():
        print(f"  {name}: {model.repo} — {model.description}")
        print(
            f"    {model.size_gb:.2f} GB download/model disk space; "
            f"budget {model.ram_gb} GB free RAM (estimate)."
        )
    print(
        "  Allow about 2 GB of additional disk space for the shared runtime and install overhead."
    )


def _selection(choice: str) -> list[str]:
    return list(MODELS) if choice == "both" else [choice]


def _package_indexes(env: Mapping[str, str], *, uv: bool) -> str:
    primary = ("UV_DEFAULT_INDEX", "UV_INDEX_URL") if uv else ("PIP_INDEX_URL", "PIP_PYPI_URL")
    extra = ("UV_INDEX", "UV_EXTRA_INDEX_URL") if uv else ("PIP_EXTRA_INDEX_URL",)
    hosts = []
    for key in (*primary, *extra):
        for url in env.get(key, "").split():
            # uv also accepts named indexes in the form name=https://host/simple.
            name, separator, address = url.partition("=")
            if uv and separator and "://" not in name:
                url = address
            try:
                host = urlsplit(url).hostname
            except ValueError:
                host = None
            hosts.append(host or "a configured index")
    if not any(env.get(key, "").strip() for key in primary) and "pypi.org" not in hosts:
        hosts.append("pypi.org (default)")
    return ", ".join(dict.fromkeys(hosts))


def _plan(root: Path, path: Path, choice: str | None, source: str) -> None:
    names = (
        _selection(choice) if choice else (["qwen3"] if source == "modelscope" else list(MODELS))
    )
    print("Apple Silicon local transcription install plan")
    _show_models()
    if choice is None:
        if source == "modelscope":
            print("Ask whether to install Qwen3.")
        else:
            print(
                "Ask which model to install (qwen3 recommended; parakeet and both are available)."
            )
    else:
        downloads = 0.0
        for name in names:
            folder = model_path(root, name)
            installed = _complete(folder, MODELS[name])
            converted = name == "qwen3" and _converted_pins(folder) is not None
            if source == "modelscope":
                downloads += 0 if installed and converted else MODELSCOPE_QWEN3.download_gb
            elif not installed or (source == "huggingface" and converted):
                downloads += MODELS[name].size_gb
        print(f"Selected: {choice}. Approximate model download: {downloads:.2f} GB.")
    print("Ask for download approval unless --yes was supplied.")
    indexes = _package_indexes(os.environ, uv=bool(shutil.which("uv")))
    print(f"Install {PACKAGE} and {LANGID} at {root / 'venv'} using {indexes}.")
    print("Use uv if available, or native Python with venv and pip.")
    print(
        f"Download only the selected model snapshots into {root / 'models'} (reuse verified copies)."
    )
    if source == "auto":
        print("Model source: auto (https://huggingface.co).")
        if "qwen3" in names:
            print("Qwen3 falls back to https://modelscope.ai on a connection failure.")
    else:
        print(f"Model source: {source} (https://{SOURCE_HOSTS[source]}).")
    if "qwen3" in names and source in ("auto", "modelscope"):
        print(
            f"If downloading Qwen3 from ModelScope, fetch {MODELSCOPE_QWEN3.download_gb:.2f} GB "
            "of bf16 files, convert to 8-bit MLX in the managed venv, then delete the bf16 files. "
            "Allow disk space for both copies during conversion."
        )
    print("Use the configured network proxy and CA bundle for downloads.")
    print(f"Write and load the LaunchAgent at {local_server.plist_path()}.")
    print(
        "Listen on 127.0.0.1:8000 or the next free port, reusing the existing port when available."
    )
    print(f"Write server logs to {root / 'logs'}.")
    print("Time the bundled silent WAV and a synthetic tone through each selected model.")
    print(f"Set the local backend, loopback URL and active model in {path}, then restart tacheles.")


def _download_env(cfg: Config, root: Path) -> dict[str, str]:
    env = {**os.environ, **network.export(cfg)}
    if "https_proxy" in env:
        env.update(http_proxy=env["https_proxy"], HTTP_PROXY=env["https_proxy"])
    if "SSL_CERT_FILE" in env:
        env["PIP_CERT"] = env["SSL_CERT_FILE"]
    env.update(
        UV_PYTHON_INSTALL_DIR=str(root / "python"),
        UV_NO_CACHE="1",
        PIP_NO_CACHE_DIR="1",
        PIP_CONFIG_FILE=os.devnull,
        PYTHONNOUSERSITE="1",
    )
    for name in (
        "PIP_TARGET",
        "PIP_PREFIX",
        "PIP_ROOT",
        "PIP_USER",
        "PIP_LOG",
        "UV_TARGET",
        "UV_PREFIX",
        "PYTHONHOME",
        "PYTHONPATH",
    ):
        env.pop(name, None)
    return env


def _run(
    argv: list[str],
    env: dict[str, str],
    step: str,
    *,
    cwd: Path | None = None,
    failure_hint: str = "",
) -> None:
    # Package tooling can include authenticated proxy or index URLs in its output.
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        message = f"{step} failed to start. Check your Python installation."
        raise LocalError(f"{message} {failure_hint}".rstrip()) from None
    if result.returncode:
        hint = failure_hint or "Check Python and your network settings."
        raise LocalError(f"{step} failed (exit {result.returncode}). {hint}")


def _install_packages(root: Path, env: dict[str, str]) -> None:
    python = str(local_server.python(root))
    stamp = root / "runtime-version"
    version = f"{PACKAGE}\n{LANGID}\n"
    if Path(python).is_file() and stamp.exists() and stamp.read_text() == version:
        return
    print(f"Installing mlx-audio in {root / 'venv'}…", flush=True)
    venv = root / "venv"
    uv = shutil.which("uv")
    frozen = getattr(sys, "frozen", False)
    interpreter = shutil.which("python3") if frozen else sys.executable
    if uv:
        _run(
            [
                uv,
                "venv",
                "--allow-existing",
                "--python",
                "3.12" if frozen else sys.executable,
                str(venv),
            ],
            env,
            "Creating the uv venv",
        )
        install = [uv, "pip", "install", "--python", python]
    elif interpreter:
        _run(
            [
                interpreter,
                "-c",
                "import platform,sys; sys.exit(not (sys.version_info >= (3,11) and platform.machine() == 'arm64'))",
            ],
            env,
            "Checking for native Python 3.11 or newer",
        )
        _run([interpreter, "-m", "venv", str(venv)], env, "Creating the Python venv")
        install = [python, "-m", "pip", "--require-virtualenv", "install"]
    else:
        raise LocalError("Install uv or a native macOS Python 3.11 or newer and try again.")
    indexes = _package_indexes(env, uv=bool(uv))
    _run(
        [*install, PACKAGE, LANGID],
        env,
        "Installing the mlx-audio package",
        failure_hint=(
            f"Package index hosts are {indexes}. "
            "If one of these was not reachable, check your network settings."
        ),
    )
    stamp.write_text(version)


def _model_failure(
    source: str, *, connection: bool, detail: str = "", allow_alternate: bool = True
) -> LocalError:
    alternate = "modelscope" if source == "huggingface" else "huggingface"
    hint = f"Try --source {alternate}." if allow_alternate else "Check your network settings."
    error = ModelConnectionError if connection else LocalError
    return error(f"Model download from {SOURCE_HOSTS[source]} failed{detail}. {hint}")


def _huggingface_url(model: Snapshot, path: str) -> str:
    return (
        f"https://{SOURCE_HOSTS['huggingface']}/{quote(model.repo)}"
        f"/resolve/{quote(model.revision, safe='')}/{quote(path)}"
    )


def _modelscope_url(model: Snapshot, path: str) -> str:
    query = urlencode({"Revision": model.revision, "FilePath": path})
    return f"https://{SOURCE_HOSTS['modelscope']}/api/v1/models/{quote(model.repo)}/repo?{query}"


def _download_file(client, url: str, target: Path, pin: ModelFile, source: str) -> None:
    if target.is_file():
        return
    partial = target.parent / ".cache" / source / target.name
    size = partial.stat().st_size if partial.is_file() else 0
    while size < pin.size:
        partial.parent.mkdir(parents=True, exist_ok=True)
        headers = {"Range": f"bytes={size}-"} if size else {}
        with client.stream("GET", url, headers=headers) as response:
            response.raise_for_status()
            content_range = response.headers.get("Content-Range")
            range_end = f"-{pin.size - 1}/{pin.size}"
            if response.status_code == 200 and content_range in (None, f"bytes 0{range_end}"):
                size = 0
            elif content_range != f"bytes {size}{range_end}":
                partial.unlink(missing_ok=True)
                if size:
                    size = 0
                    continue
                raise LocalError(
                    f"{SOURCE_HOSTS[source]} returned an unexpected byte range for {target.name}."
                )
            with partial.open("ab" if size else "wb") as stream:
                for chunk in response.iter_raw():
                    size += len(chunk)
                    if size > pin.size:
                        break
                    stream.write(chunk)
        break
    if size != pin.size:
        partial.unlink(missing_ok=True)
        raise LocalError(f"{SOURCE_HOSTS[source]} returned a size mismatch for {target.name}.")
    partial.replace(target)


def _download_snapshot(model: Snapshot, staging: Path, env: dict[str, str], source: str) -> None:
    host = SOURCE_HOSTS[source]
    allow_alternate = model is not MODELS["parakeet"]
    file_url = _huggingface_url if source == "huggingface" else _modelscope_url
    try:
        import httpx2
    except ImportError:
        raise LocalError(
            "Model downloads require HTTPX2. Reinstall tacheles and try again."
        ) from None

    def require_https(request: httpx2.Request) -> None:
        if request.url.scheme != "https":
            raise LocalError(f"{host} redirected a model file download away from HTTPS.")

    bundle = next((env[key] for key in network.CA_VARS if env.get(key)), None)
    try:
        verify = ssl.create_default_context(cafile=bundle) if bundle else True
        # HTTPX reads process environment settings when it creates its client and mounts.
        previous = {
            key: os.environ.get(key) for key, value in env.items() if os.environ.get(key) != value
        }
        try:
            os.environ.update({key: env[key] for key in previous})
            client = httpx2.Client(
                timeout=httpx2.Timeout(60, connect=15),
                trust_env=True,
                follow_redirects=True,
                event_hooks={"request": [require_https]},
                headers={"Accept-Encoding": "identity"},
                verify=verify,
            )
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        with client:
            for path, pin in model.files.items():
                _download_file(client, file_url(model, path), staging / path, pin, source)
    except ImportError as exc:
        if "socksio" not in str(exc):
            raise
        raise LocalError(
            f"{host} requires the optional socksio package to use a SOCKS proxy. "
            "Install socksio in the Python environment that runs tacheles and try again."
        ) from None
    except httpx2.HTTPStatusError as exc:
        status = exc.response.status_code
        raise _model_failure(
            source,
            connection=status == 403 or 500 <= status < 600,
            detail=f" (HTTP {status})",
            allow_alternate=allow_alternate,
        ) from None
    except (httpx2.TransportError, ssl.SSLError):
        raise _model_failure(source, connection=True, allow_alternate=allow_alternate) from None
    except (httpx2.RequestError, httpx2.InvalidURL, ValueError):
        raise _model_failure(source, connection=False, allow_alternate=allow_alternate) from None


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _file_problem(path: Path, pin: ModelFile) -> str | None:
    if not path.is_file():
        return "is missing"
    if path.stat().st_size != pin.size:
        return "has a size mismatch"
    if _sha256(path) != pin.sha256:
        return "has a SHA-256 mismatch"
    return None


def _converted_pins(folder: Path) -> dict[str, ModelFile] | None:
    try:
        manifest = json.loads((folder / CONVERSION_MANIFEST).read_text(encoding="utf-8"))
        if manifest["revision"] != MODELSCOPE_QWEN3.revision:
            return None
        generated = {name: ModelFile(*manifest["files"][name]) for name in CONVERTED_FILES}
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return {**MODELS["qwen3"].files, **generated}


def _convert_qwen3(root: Path, source: Path, output: Path, env: dict[str, str]) -> None:
    quantization = QWEN3_QUANTIZATION
    step = "Converting Qwen3 from ModelScope to 8-bit MLX"
    hint = "Allow enough free memory and disk space for conversion, or use --source huggingface."
    print(f"{step}…", flush=True)
    offline_env = {**env, "HF_HUB_OFFLINE": "1"}
    _run(
        [
            str(local_server.python(root)),
            "-m",
            "mlx_audio.convert",
            "--model-domain",
            "stt",
            "--hf-path",
            # The pinned converter looks for "tokenizer" in the entire shard path.
            source.name,
            "--mlx-path",
            str(output),
            "--quantize",
            "--q-bits",
            str(quantization["bits"]),
            "--q-group-size",
            str(quantization["group_size"]),
            "--q-mode",
            quantization["mode"],
        ],
        offline_env,
        step,
        cwd=source.parent,
        failure_hint=hint,
    )
    try:
        config = json.loads((output / "config.json").read_text(encoding="utf-8"))
        if config["quantization"] != quantization:
            raise ValueError("unexpected quantization")
        files = {
            name: ((output / name).stat().st_size, _sha256(output / name))
            for name in CONVERTED_FILES
        }
        if not all(size > 0 for size, _ in files.values()):
            raise ValueError("empty output file")
        if any(
            _file_problem(output / name, pin)
            for name, pin in MODELS["qwen3"].files.items()
            if name not in files
        ):
            raise ValueError("missing or changed supporting file")
    except (OSError, ValueError, TypeError, KeyError):
        raise LocalError(f"{step} produced an incomplete or invalid model. {hint}") from None

    guard = resources.files("tacheles").joinpath("data", "verify_qwen3_weights.py")
    with resources.as_file(guard) as script:
        _run(
            [str(local_server.python(root)), str(script), str(source), str(output)],
            offline_env,
            "Verifying converted Qwen3 weights",
            failure_hint="The converted weights could not be verified against the bf16 checkpoint.",
        )
    try:
        (output / CONVERSION_MANIFEST).write_text(
            json.dumps({"revision": MODELSCOPE_QWEN3.revision, "files": files}) + "\n",
            encoding="utf-8",
        )
    except (OSError, ValueError, TypeError, KeyError):
        raise LocalError(f"{step} produced an incomplete or invalid model. {hint}") from None


@contextmanager
def _download_model(
    root: Path,
    name: str,
    env: dict[str, str],
    source: str,
) -> Iterator[Path | None]:
    """Stage a replacement and keep the verified download available for retries."""
    if source == "modelscope" and name != "qwen3":
        raise LocalError(PARAKEET_MODELSCOPE_ERROR)
    model = MODELS[name]
    folder = model_path(root, name)
    converted = _converted_pins(folder) if name == "qwen3" else None
    installed_pins = converted if source == "modelscope" else model.files
    if source == "auto" and converted:
        installed_pins = converted
    if installed_pins and not any(
        _file_problem(folder / path, pin) for path, pin in installed_pins.items()
    ):
        print(f"Using installed {name}.")
        yield None
        return
    if source == "auto":
        sources = ("huggingface", "modelscope") if name == "qwen3" else ("huggingface",)
    else:
        sources = (source,)
    hf_staging = folder.with_name(f".{name}.partial")
    ms_staging = folder.with_name(f".{name}.modelscope.partial")
    for selected in sources:
        if selected == "modelscope":
            snapshot, staging = MODELSCOPE_QWEN3, ms_staging
        else:
            snapshot, staging = model, hf_staging
        print(
            f"Downloading {name} from {SOURCE_HOSTS[selected]} ({snapshot.download_gb:.2f} GB)…",
            flush=True,
        )
        try:
            _download_snapshot(snapshot, staging, env, selected)
            break
        except ModelConnectionError:
            if selected == sources[-1]:
                raise
            print(
                f"Model download from {SOURCE_HOSTS[selected]} failed. "
                f"Falling back to {SOURCE_HOSTS[sources[-1]]}.",
                flush=True,
            )
    for path, pin in snapshot.files.items():
        target = staging / path
        if problem := _file_problem(target, pin):
            if target.is_file():
                target.unlink()
            raise LocalError(
                f"{path} {problem} in the {name} snapshot from {SOURCE_HOSTS[selected]}."
            )
    # Discard work left by an interrupted conversion before creating a fresh candidate.
    for abandoned in staging.glob(".tacheles-work-*"):
        shutil.rmtree(abandoned)
    with tempfile.TemporaryDirectory(dir=staging, prefix=".tacheles-work-") as temp:
        work = Path(temp)
        verified = work / "verified"
        for path in snapshot.files:
            staged = staging / path
            target = verified / path
            target.parent.mkdir(parents=True, exist_ok=True)
            # Older Hub downloads can leave links in staging. Install their verified contents.
            if not staged.is_symlink():
                try:
                    # Keep the checkpoint in staging without duplicating its data.
                    os.link(staged, target)
                    continue
                except OSError:
                    pass
            shutil.copyfile(staged, target)
        candidate = verified
        if selected == "modelscope":
            candidate = work / "converted"
            _convert_qwen3(root, verified, candidate, env)
        (candidate / DOWNLOAD_SOURCE).write_text(f"{selected}\n", encoding="ascii")
        print(f"Downloaded {name} from {SOURCE_HOSTS[selected]} ({selected}).")
        yield candidate
    shutil.rmtree(staging)
    if name == "qwen3":
        alternate = hf_staging if selected == "modelscope" else ms_staging
        if alternate.exists():
            shutil.rmtree(alternate)


def _promote_model(candidate: Path, folder: Path, rollback: ExitStack) -> None:
    if folder.exists():
        previous = candidate.with_name("previous")
        folder.rename(previous)
        rollback.callback(previous.rename, folder)
    candidate.rename(folder)
    rollback.callback(folder.rename, candidate)


def write_clip(path: Path, samples) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(b"".join(struct.pack("<h", value) for value in samples))


def _smoke(root: Path, port: int, models: dict[str, Path], cfg: Config) -> None:
    from dataclasses import replace

    # Use the normal request builder (local capabilities, JSON and no model substitution).
    local_cfg = replace(cfg, data={**cfg.data, "transcription": {"backend": "local"}})
    silent = resources.files("tacheles").joinpath("data", "local-silence.wav")
    with resources.as_file(silent) as silence, tempfile.TemporaryDirectory() as temp:
        tone = Path(temp) / "tone.wav"
        write_clip(tone, (int(2000 * math.sin(2 * math.pi * 440 * i / RATE)) for i in range(RATE)))
        for index, (name, folder) in enumerate(reversed(models.items())):
            if index:
                local_server.restart(port)
            with transcribe.loopback_client(
                local_server.base_url(port), float(cfg.get("local", "timeout")), managed_root=root
            ) as client:
                for clip in (silence, tone):
                    started = time.monotonic()
                    try:
                        transcribe.transcribe_file(
                            client,
                            clip,
                            local_cfg,
                            Profile(name="health check"),
                            model=str(folder),
                        )
                    except transcribe.TranscribeError:
                        elapsed = time.monotonic() - started
                        raise LocalError(
                            f"Health check {name}/{clip.name}: failed in {elapsed:.2f} s. "
                            f"See {root / 'logs'}."
                        ) from None
                    print(
                        f"Health check {name}/{clip.name}: success in {time.monotonic() - started:.2f} s."
                    )


def _restart_app(path: Path) -> None:
    from .desktop import startup
    from .macos import agent

    cfg = load_config(path)
    target = local_server.target(launchd.LABEL)
    if launchd._launchctl("print", target)[0]:
        if not launchd._launchctl("bootout", target)[0]:
            raise LocalError("Settings saved, but tacheles could not unload its background app.")
        if agent.is_running() and not update.stop(agent):
            raise LocalError("Settings saved, but the previous background app did not stop.")
        ok, _ = launchd.install([*agent.self_command(cfg), "run", "--foreground"])
    else:
        ok, _ = update.restart(cfg)
    if not ok or not startup.confirm_started(agent.is_running):
        raise LocalError(
            "Settings saved, but the background app did not start. See the tacheles agent log."
        )
    print("Tacheles background app restarted.")


def _save_activation(root: Path, path: Path, name: str, port: int) -> None:
    folder = model_path(root, name)
    converted = name == "qwen3" and _converted_pins(folder) is not None
    try:
        source = (folder / DOWNLOAD_SOURCE).read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        source = None
    set_values(
        {
            ("local", "base_url"): local_server.base_url(port),
            ("local", "model"): str(folder),
            ("local", "installed_model_source"): source if source in SOURCE_HOSTS else None,
            ("local", "installed_model_format"): "mlx-8bit-converted" if converted else "mlx",
            ("local", "managed"): True,
            ("local", "launch_agent"): local_server.LABEL,
            ("local", "server_root"): str(root),
            ("transcription", "backend"): "local",
        },
        path,
    )


def _finish_activation(path: Path, name: str, port: int) -> None:
    print(f"Active local model: {name} ({local_server.base_url(port)}).")
    _restart_app(path)


def _install(args, cfg: Config, root: Path, path: Path) -> int:
    source = args.source if args.source is not None else cfg.get("local", "model_source", "auto")
    if source not in SOURCES:
        raise LocalError("[local] model_source must be auto, huggingface, or modelscope.")
    choice = args.model or (DEFAULT_MODEL if args.yes else None)
    if choice is None and not args.dry_run:
        _show_models()
        options = "qwen3 / cancel" if source == "modelscope" else "qwen3 / parakeet / both / cancel"
        choice = _ask(f"Model [{options}, default qwen3]: ") or DEFAULT_MODEL
        if choice not in (*MODELS, "both"):
            print("Installation cancelled.")
            return 1
    if source == "modelscope" and choice in ("parakeet", "both"):
        raise LocalError(PARAKEET_MODELSCOPE_ERROR)
    _plan(root, path, choice, source)
    if args.dry_run:
        return 0
    if not args.yes and _ask("Proceed with package and selected model downloads? [y/N] ") not in {
        "y",
        "yes",
    }:
        print("Installation cancelled.")
        return 1

    names = _selection(choice)
    with local_server.operation():
        secure_dir(root)
        env = _download_env(cfg, root)
        _install_packages(root, env)
        with ExitStack() as staging:
            candidates = {
                name: staging.enter_context(_download_model(root, name, env, source))
                for name in names
            }
            port = local_server.choose_port()
            with local_server.install(root, port), ExitStack() as rollback:
                models = {
                    name: candidate or model_path(root, name)
                    for name, candidate in candidates.items()
                }
                _smoke(root, port, models, cfg)
                if any(candidates.values()):
                    # The server caches models by path. Release the staged models before the swap.
                    local_server.restart(port)
                for name, candidate in candidates.items():
                    if candidate is not None:
                        _promote_model(candidate, model_path(root, name), rollback)
                _save_activation(root, path, names[0], port)
                rollback.pop_all()
        _finish_activation(path, names[0], port)
    return 0


def _uninstall(root: Path, yes: bool) -> int:
    if local_server.installed_port(root, allow_legacy=True) is None and local_server.job_state()[0]:
        raise LocalError("Could not verify the install root of the loaded mlx-audio LaunchAgent.")
    models = root / "models"
    remove_models = models.exists() and (
        yes or _ask(f"Also delete the downloaded models in {models}? [y/N] ") in {"y", "yes"}
    )
    local_server.uninstall()
    for folder in ("venv", "python", "hub", "logs", "tmp"):
        target = root / folder
        if target.exists():
            shutil.rmtree(target)
    (root / "runtime-version").unlink(missing_ok=True)
    if remove_models:
        shutil.rmtree(models)
    if root.exists() and not any(root.iterdir()):
        root.rmdir()
    print("mlx-audio server uninstalled." + (" Model files kept." if models.exists() else ""))
    print(
        "To resume dictation, reinstall the server or explicitly select another backend in config."
    )
    return 0


def _configured_port(
    cfg: Config, identity: Path | None, *, allow_legacy: bool = False
) -> int | None:
    port = (
        local_server.installed_port(identity, allow_legacy=allow_legacy)
        if identity
        else local_server.installed_port()
    )
    if (
        identity
        and port is not None
        and cfg.get("local", "base_url") != local_server.base_url(port)
    ):
        raise local_server.ServerError(
            "The mlx-audio LaunchAgent does not match the saved URL. "
            "Run `tacheles local install` to repair the settings."
        )
    return port


def _manage(args, cfg: Config, root: Path, path: Path) -> int:
    action = args.local_command
    identity = managed_root(cfg)
    root = identity or root
    if action == "uninstall":
        return _uninstall(root, args.yes)
    port = _configured_port(cfg, identity, allow_legacy=action in ("status", "stop"))
    names = installed_models(root)
    if action == "status":
        loaded, pid = local_server.job_state()
        state = (
            f"running (pid {pid})"
            if pid
            else "loaded, starting or failing"
            if loaded
            else "stopped"
        )
        print(
            f"Server: {state} at {local_server.base_url(port)}" if port else "Server: not installed"
        )
        print(f"Installed models: {', '.join(names) or 'none'}")
        active = Path(transcribe.local_model(cfg)).name if transcribe.managed_local(cfg) else None
        if active in names and port and cfg.get("local", "base_url") == local_server.base_url(port):
            print(f"Active model: {active}")
        if port:
            print(f"Server logs: {root / 'logs'}")
        return 0
    if action == "stop":
        local_server.stop()
        print("Local server stopped for this login session.")
        return 0
    if port is None:
        raise LocalError("The mlx-audio server is not installed. Run tacheles local install.")
    if action == "start":
        local_server.start(port)
        print(f"Local server ready at {local_server.base_url(port)}.")
        return 0
    if args.model not in names:
        raise LocalError(
            f"{args.model} is not installed. Run tacheles local install --model {args.model}."
        )
    local_server.restart(port)
    _save_activation(root, path, args.model, port)
    _finish_activation(path, args.model, port)
    return 0


def command(args, cfg: Config) -> int:
    if not supported():
        print("tacheles local requires macOS and native Apple Silicon (arm64).", file=sys.stderr)
        return 1
    root = data_dir().absolute() / "local"
    path = (args.config or config_path()).absolute()
    try:
        if args.local_command == "install":
            return _install(args, cfg, root, path)
        if args.local_command == "status":
            return _manage(args, cfg, root, path)
        if args.local_command == "bench":
            from . import local_bench

            return local_bench.run(args, cfg, root)
        with local_server.operation():
            return _manage(args, cfg, root, path)
    except (LocalError, local_server.ServerError) as exc:
        print(f"tacheles local: {exc}", file=sys.stderr)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"tacheles local: operation failed ({type(exc).__name__}).", file=sys.stderr)
    return 1
