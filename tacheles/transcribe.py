"""OpenAI transcription: credentials, model selection, the request, and optional clean-up.

The API surface here was verified against the installed ``openai`` SDK rather than from memory.
``audio.transcriptions.create`` accepts, among others: ``file``, ``model``, ``prompt``,
``keywords``, ``language``, ``languages``, ``response_format``, ``temperature``,
``chunking_strategy``, ``include``, ``stream``.

``keywords`` is a first-class list of vocabulary hints, which is a better fit for technical
dictation than stuffing terms into ``prompt``. Not every model accepts every parameter, so
requests degrade automatically: if the API rejects a parameter, we drop it and retry rather than
failing the dictation.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from contextlib import nullcontext
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from urllib.parse import urlparse

from . import host, network
from .config import Config, Profile, config_dir, write_private

# Rough per-minute USD prices, used only for the optional cost readout in `tacheles history`.
# Wrong numbers here cost nothing but a cosmetic estimate; update as pricing changes.
PRICE_PER_MIN = {
    "gpt-transcribe": 0.0045,
    "gpt-4o-transcribe": 0.006,
    "gpt-4o-mini-transcribe": 0.003,
    "whisper-1": 0.006,
}

# Which optional parameters each model actually accepts. Sending an unsupported one is a hard 400,
# so requests are built from this table rather than sending everything and hoping.
#   * `keywords` and `languages` are exclusive to the gpt-transcribe family (new with that model).
#   * `language` (string) and `languages` (array) must NEVER both be sent.
#   * whisper-1 is the only model supporting verbose_json / srt / vtt and word timestamps.
MODEL_CAPS: dict[str, frozenset[str]] = {
    "gpt-transcribe": frozenset({"prompt", "keywords", "languages", "temperature", "stream"}),
    "gpt-4o-transcribe": frozenset({"prompt", "language", "temperature", "stream"}),
    "gpt-4o-mini-transcribe": frozenset({"prompt", "language", "temperature", "stream"}),
    "gpt-4o-mini-transcribe-2025-12-15": frozenset({"prompt", "language", "temperature", "stream"}),
    "gpt-4o-transcribe-diarize": frozenset({"language", "temperature", "stream"}),
    "whisper-1": frozenset({"prompt", "language", "temperature"}),
}
# Unknown/future models: assume the conservative universal set and let the drop-retry sort it out.
DEFAULT_CAPS = frozenset({"prompt", "language", "temperature"})

# Preference order when the configured model is not available to this key.
MODEL_PREFERENCE = ("gpt-transcribe", "gpt-4o-transcribe", "gpt-4o-mini-transcribe", "whisper-1")


# A local server implements whatever it implements. whisper.cpp accepts prompt/language and
# ignores the rest; assuming more gets a 400 and a failed dictation.
LOCAL_CAPS = frozenset({"prompt", "language", "temperature"})


def caps_for(model: str, local: bool = False) -> frozenset[str]:
    if local:
        return LOCAL_CAPS
    return MODEL_CAPS.get(model, DEFAULT_CAPS)


def sanitise_keywords(words) -> list[str]:
    """Keywords must be single-line and free of angle brackets."""
    out: list[str] = []
    for w in words:
        w = str(w).replace("\r", " ").replace("\n", " ").replace("<", "").replace(">", "").strip()
        if w and w not in out:
            out.append(w)
    return out


# Parameters we will strip and retry without, in the order we give them up.
OPTIONAL_PARAMS = ("keywords", "languages", "temperature", "language", "prompt")

_KEYRING_ATTRS = ("service", "tacheles", "key", "openai")


class TranscribeError(RuntimeError):
    pass


class MissingCredentials(TranscribeError):
    pass


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    model: str
    audio_seconds: float
    latency_s: float
    dropped_params: tuple[str, ...] = ()
    postprocessed: bool = False

    @property
    def estimated_cost_usd(self) -> float | None:
        rate = PRICE_PER_MIN.get(self.model)
        return None if rate is None else rate * self.audio_seconds / 60.0


# --------------------------------------------------------------------------- credentials


def env_file() -> Path:
    return config_dir() / "env"


def _key_from_env_file() -> str | None:
    p = env_file()
    if not p.exists():
        return None
    try:
        for line in p.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export ") :]
            k, _, v = line.partition("=")
            if k.strip() == "OPENAI_API_KEY":
                return v.strip().strip('"').strip("'") or None
    except OSError:
        return None
    return None


def _key_from_keyring() -> str | None:
    """Read the key from the GNOME keyring via secret-tool, if it is stored and unlocked.

    The same seam reads Windows Credential Manager, or the macOS login Keychain.
    """
    if (credentials := host.module("credentials")) is not None:
        return credentials.get_key()
    import shutil

    if not shutil.which("secret-tool"):
        return None
    try:
        out = subprocess.run(
            ["secret-tool", "lookup", *_KEYRING_ATTRS],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    key = out.stdout.decode("utf-8", "replace").strip()
    return key or None


def store_key_in_keyring(key: str) -> bool:
    if (credentials := host.module("credentials")) is not None:
        try:
            credentials.store_key(key)
        except credentials.CredentialError:
            return False
        return True
    import shutil

    if not shutil.which("secret-tool"):
        return False
    try:
        r = subprocess.run(
            ["secret-tool", "store", "--label=tacheles OpenAI API key", *_KEYRING_ATTRS],
            input=key.encode(),
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def store_key_in_file(key: str) -> Path:
    """Write the key to a file that is 0600 before it ever contains the key."""
    return write_private(env_file(), f"OPENAI_API_KEY={key}\n")


def _key_from_command(command: str) -> str | None:
    """Run a user-configured command and take its stdout as the key.

    This is how a secret manager is supported without tacheles knowing about any of them: bws,
    pass, 1Password and gopass all reduce to "run this, read stdout". The command comes from the
    user's own 0600 config file, so it is no more privileged than their shell profile — but it
    IS executed, which is why it can only be set by editing that file, never by a flag.
    """
    if not command.strip():
        return None
    try:
        r = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    key = r.stdout.decode("utf-8", "replace").strip()
    # Guard against a command that succeeds but prints a prompt, an error, or JSON.
    return key if key and "\n" not in key and len(key) > 20 else None


def find_api_key(cfg: Config | None = None) -> tuple[str | None, str]:
    """Return (key, where_it_came_from).

    Order matters: a hotkey-launched process inherits almost nothing, so the on-disk and keyring
    sources have to work without a login shell.
    """
    if key := os.environ.get("OPENAI_API_KEY"):
        return key, "environment"
    cmd = cfg.openai.get("api_key_command", "") if cfg is not None else ""
    if cmd and (key := _key_from_command(cmd)):
        return key, f"api_key_command ({cmd.split()[0]})"
    if key := _key_from_env_file():
        return key, str(env_file())
    if key := _key_from_keyring():
        credentials = host.module("credentials")
        return key, (credentials.LABEL if credentials is not None else "gnome-keyring")
    return None, "not found"


def using_local(cfg: Config) -> bool:
    return str(cfg.data.get("transcription", {}).get("backend", "openai")).lower() == "local"


def managed_local(cfg: Config) -> bool:
    return using_local(cfg) and "managed" in cfg.data.get("local", {})


def needs_openai_key(cfg: Config) -> bool:
    return not using_local(cfg) and not network.using_managed_relay(cfg)


def _explicit_local_model(cfg: Config) -> str | None:
    model = cfg.get("local", "model")
    # Older generated configs set whisper-1 while transcription used [openai] model.
    return str(model) if model and model != "whisper-1" else None


def local_model(cfg: Config) -> str:
    return _explicit_local_model(cfg) or str(cfg.openai.get("model", "gpt-transcribe"))


def _authorize_managed_request(request, *, origin: str, token: str) -> None:
    if str(request.url.copy_with(raw_path=b"", fragment=None)) != origin:
        raise TranscribeError("The managed relay request must stay on the configured origin.")
    # The SDK requires an API key to build the request. HTTPX can drop it before sending.
    for header in ("authorization", "openai-organization", "openai-project"):
        request.headers.pop(header, None)
    request.headers[network.RELAY_HEADER] = token


def _transport(cfg: Config, timeout: float) -> dict:
    """What to hand the OpenAI client beyond the key: a transport, a relay header, or nothing.

    Passing no `http_client` leaves the SDK's own in place, which is what nearly every machine
    wants; see network.py for why the two that do not cannot simply export HTTPS_PROXY.
    """
    managed = network.using_managed_relay(cfg) and not using_local(cfg)
    headers = network.relay_headers(cfg)
    if managed and not headers:
        raise MissingCredentials(
            "No managed relay token found. Set the token with `tacheles network --set-relay-token`."
        )
    out: dict = {}
    client = network.http_client(cfg, timeout)
    if managed:
        if client is None:
            raise TranscribeError("Could not initialise the managed relay transport.")
        origin = network.managed_relay_origin(str(cfg.openai.get("base_url") or ""))
        client.event_hooks["request"].append(
            partial(_authorize_managed_request, origin=origin, token=headers[network.RELAY_HEADER])
        )
        client.follow_redirects = False
    if client is not None:
        out["http_client"] = client
    if headers and not managed:
        out["default_headers"] = headers
    return out


#: One client per configuration, so dictations reuse its connection pool.
_CLIENT_CACHE: dict[tuple, object] = {}


def _client_identity(cfg: Config) -> tuple:
    """Everything that would make a different client. The key itself is hashed, never stored."""
    net = network.settings(cfg)
    key = find_api_key(cfg)[0] if needs_openai_key(cfg) else None
    local = cfg.data.get("local", {})
    return (
        using_local(cfg),
        managed_local(cfg),
        repr(local.get("managed")),
        repr(local.get("launch_agent")),
        repr(local.get("server_root")),
        network.using_managed_relay(cfg),
        network.openai_base_url(cfg),
        str(local.get("base_url") or ""),
        str(local.get("model") or ""),
        float(cfg.openai.get("timeout", 120)),
        float(local.get("timeout", 300)),
        int(cfg.openai.get("max_retries", 3)),
        net.proxy,
        net.ca_bundle,
        net.verify,
        net.relay_token,
        hash(key),
    )


def reset_client() -> None:
    """Drop the cached client. Called when the configuration is reloaded."""
    _CLIENT_CACHE.clear()


def get_client(cfg: Config):
    """A client for this configuration, reusing one where the configuration has not changed.

    Reuse matters more than it looks. A fresh client means a fresh TLS handshake on the next
    request, and a dictation is two round trips at most — so on a slow or inspected link the
    handshake can cost as much as the transcription. The agent holds one process across every
    dictation, so a cached client keeps the connection warm between them.
    """
    try:
        identity = _client_identity(cfg)
    except Exception:  # noqa: BLE001 - never let caching be the thing that fails a dictation
        return _build_client(cfg)
    cached = _CLIENT_CACHE.get(identity)
    if cached is not None:
        return cached
    client = _build_client(cfg)
    _CLIENT_CACHE.clear()  # one at a time; a changed config makes the old one dead weight
    _CLIENT_CACHE[identity] = client
    return client


def _build_client(cfg: Config):
    """Select the transcription backend before resolving its credentials.

    Local takes precedence over relay settings. A local managed marker requires the
    verified mlx-audio transport. Otherwise local uses its configured server.
    For cloud transcription, managed mode requires its relay URL and access token.
    BYOK uses a personal OpenAI key with the default API or the configured endpoint.
    """
    from openai import OpenAI

    if using_local(cfg):
        local = cfg.data.get("local", {})
        timeout = float(local.get("timeout", 300))
        base_url = str(local.get("base_url") or "http://127.0.0.1:8080/v1")
        if managed_local(cfg):
            from .local import managed_root
            from .macos.local_server import ServerError

            try:
                root = managed_root(cfg)
            except ServerError as exc:
                raise TranscribeError(str(exc)) from exc
            return loopback_client(
                base_url,
                timeout,
                str(local.get("api_key") or "local"),
                managed_root=root,
                guard_operations=True,
            )
        # A local dictation must bypass even an explicit proxy and redirects.
        parsed = urlparse(base_url)
        if parsed.scheme == "http" and parsed.hostname in network.ALWAYS_DIRECT:
            return loopback_client(
                base_url,
                timeout,
                str(local.get("api_key") or "local"),
                max_retries=int(cfg.openai.get("max_retries", 3)),
            )
        client = OpenAI(
            api_key=str(local.get("api_key") or "local"),
            base_url=base_url,
            timeout=timeout,
            max_retries=int(cfg.openai.get("max_retries", 3)),
            **_transport(cfg, timeout),
        )
        client._voxkey_key_origin = "local backend (no key needed)"  # noqa: SLF001
        return client

    base = network.openai_base_url(cfg)
    if network.using_managed_relay(cfg):
        base = network.managed_base_url(base, verify_tls=cfg.get("network", "verify_tls", True))
        key, origin = "managed-relay", network.MANAGED_RELAY_NOTICE
    else:
        key, origin = find_api_key(cfg)
        if not key:
            store = "tacheles setup" if host.active() else "tacheles auth login"
            raise MissingCredentials(
                f"No OpenAI API key found. Run `{store}` to store one, or set OPENAI_API_KEY."
            )
    timeout = float(cfg.openai.get("timeout", 120))
    kwargs = {
        "api_key": key,
        "timeout": timeout,
        "max_retries": int(cfg.openai.get("max_retries", 3)),
        **_transport(cfg, timeout),
    }
    if base:
        kwargs["base_url"] = base
    client = OpenAI(**kwargs)
    client._tacheles_key_origin = origin  # noqa: SLF001  (surfaced by `tacheles doctor`)
    return client


def loopback_client(
    base_url: str,
    timeout: float,
    api_key: str = "local",
    max_retries: int = 0,
    *,
    managed_root: Path | None = None,
    guard_operations: bool = False,
):
    from openai import DefaultHttpxClient, OpenAI

    client = OpenAI(
        base_url=base_url,
        api_key=api_key,
        timeout=timeout,
        max_retries=max_retries,
        http_client=DefaultHttpxClient(
            trust_env=False,
            follow_redirects=False,
            transport=_managed_transport(managed_root, base_url, guard_operations)
            if managed_root
            else None,
        ),
    )
    client._voxkey_key_origin = "local backend (no key needed)"  # noqa: SLF001
    return client


def _managed_transport(root: Path, base_url: str, guard_operations: bool):
    try:
        import httpcore2 as httpcore
        import httpx2 as httpx
    except ImportError:
        import httpcore
        import httpx

    from .macos import local_server

    class ManagedBackend(httpcore.SyncBackend):
        def connect_tcp(self, host, port, **kwargs):
            pid = local_server.verify_listener(root, base_url)
            stream = super().connect_tcp(host, port, **kwargs)
            try:
                local_server.verify_connection(pid, port, stream.get_extra_info("client_addr"))
            except BaseException:
                stream.close()
                raise
            return stream

    class ManagedTransport(httpx.BaseTransport):
        def __init__(self):
            self.pool = httpcore.ConnectionPool(
                network_backend=ManagedBackend(), max_keepalive_connections=0
            )

        def handle_request(self, request):
            if (
                request.url.scheme != "http"
                or request.url.host != local_server.HOST
                or base_url != local_server.base_url(request.url.port or 80)
            ):
                raise local_server.ServerError(
                    "Invalid tacheles mlx-audio URL. Check `tacheles local status`."
                )
            # Normal dictation must not load a model while a local command is
            # switching models or benchmarking. Those commands own the lock already.
            with local_server.operation(shared=True) if guard_operations else nullcontext():
                response = self.pool.request(
                    request.method,
                    str(request.url),
                    headers=request.headers.raw,
                    content=request.stream,
                    extensions=request.extensions,
                )
            return httpx.Response(
                response.status, headers=response.headers, content=response.content
            )

        def close(self):
            self.pool.close()

    return ManagedTransport()


# --------------------------------------------------------------------------- model choice


def list_available_models(client) -> list[str]:
    from openai import APIConnectionError

    from .macos.local_server import ServerError

    try:
        return sorted(m.id for m in client.models.list())
    except Exception as exc:  # noqa: BLE001 - surfaced to the user, never fatal
        server_error = exc if isinstance(exc, ServerError) else exc.__cause__
        if isinstance(server_error, ServerError):
            raise TranscribeError(str(server_error)) from exc
        if isinstance(exc, APIConnectionError):
            host = exc.request.url.host
            if host and host != network.OPENAI_HOST:
                raise TranscribeError(_connection_message(host)) from exc
        detail = network.redact_request_values(str(exc), getattr(exc, "request", None), client)
        raise TranscribeError(f"Could not list models: {detail}") from exc


def transcription_models(client) -> list[str]:
    """Model ids that look like transcription models and are visible to this key."""
    return filter_transcription_models(list_available_models(client))


def filter_transcription_models(models: list[str]) -> list[str]:
    pat = re.compile(r"(transcribe|whisper)", re.I)
    return [m for m in models if pat.search(m)]


#: Errors that mean "this key cannot use that model", as opposed to anything else being wrong.
_NO_SUCH_MODEL = re.compile(
    r"(model[_ ]not[_ ]found|does not exist|do not have access|no such model)", re.I
)


def model_is_missing(exc: Exception) -> bool:
    """Whether a failure was the model name rather than the request or the network."""
    return bool(_NO_SUCH_MODEL.search(f"{getattr(exc, 'message', '') or ''} {exc}"))


def resolve_model(client, preferred: str, fallbacks: list[str]) -> str:
    """Pick the first candidate the key can actually see, else trust the preferred name.

    Called only when the preferred model has actually been refused — see transcribe_file. It was
    once called before every dictation, which cost a full /v1/models round trip each time: 807 ms
    of a 1387 ms dictation measured from Linux on a warm connection, and far more over a slow link
    where it doubled the number of round trips. The answer it returns changes about once a year.

    We never hard-fail here: /v1/models can be restricted for some keys, and in that case
    optimistically trying the preferred model gives a better error than refusing to start.
    """
    try:
        models = list_available_models(client)
    except TranscribeError:
        return preferred
    return choose_model(models, preferred, fallbacks)


def choose_model(models: list[str], preferred: str, fallbacks: list[str]) -> str:
    """Choose from a model list that has already been fetched."""
    visible = set(models)
    for cand in [preferred, *fallbacks, *MODEL_PREFERENCE]:
        if cand in visible:
            return cand
    return preferred


# --------------------------------------------------------------------------- transcription


def _build_params(cfg: Config, profile: Profile, model: str) -> dict:
    """Build the request body using only parameters this model accepts."""
    caps = caps_for(model, local=using_local(cfg))
    params: dict = {"model": model, "response_format": "json"}

    langs = [x.strip() for x in profile.languages if x.strip()]
    lang = (profile.language or cfg.openai.get("language") or "").strip()
    # Exactly one of `languages` / `language`, never both.
    if "languages" in caps and (langs or lang):
        params["languages"] = langs or [lang]
    elif "language" in caps and lang:
        params["language"] = lang

    if profile.prompt and "prompt" in caps:
        params["prompt"] = profile.prompt.strip()

    if profile.keywords and "keywords" in caps:
        params["keywords"] = sanitise_keywords(profile.keywords)

    temp = cfg.openai.get("temperature")
    if temp is not None and "temperature" in caps:
        params["temperature"] = float(temp)
    return params


def _usage_seconds(resp) -> float | None:
    """Read audio duration from the response.

    `usage` is a discriminated union: gpt-transcribe returns type="duration" with `.seconds`,
    while the gpt-4o-* models return type="tokens". Branching here avoids an AttributeError
    when the model changes.
    """
    usage = getattr(resp, "usage", None)
    if usage is None:
        return None
    if getattr(usage, "type", None) == "duration":
        secs = getattr(usage, "seconds", None)
        return float(secs) if secs is not None else None
    return None


_UNSUPPORTED = re.compile(
    r"(unsupported|unknown|unrecognized|not supported|invalid).{0,40}(parameter|argument|field)"
    r"|parameter.{0,30}(is not supported|not allowed)",
    re.I,
)


def _offending_param(message: str, candidates: tuple[str, ...]) -> str | None:
    for p in candidates:
        if re.search(rf"\b{re.escape(p)}\b", message):
            return p
    return None


def transcribe_file(
    client, path: Path, cfg: Config, profile: Profile, model: str | None = None
) -> TranscriptResult:
    """Upload one audio file and return the transcript.

    Retries with progressively fewer optional parameters when the API rejects one, so a model
    that does not support ``keywords`` (or ``temperature``) still produces a transcript.
    """
    from openai import BadRequestError

    # The preferred model is tried directly. Asking /v1/models first told us nothing we could not
    # learn from the attempt itself, and cost a round trip on every single dictation.
    local = using_local(cfg)
    preferred = local_model(cfg) if local else str(cfg.openai.get("model", "gpt-transcribe"))
    chosen = model or preferred
    params = _build_params(cfg, profile, chosen)
    dropped: list[str] = []
    resolved_once = model is not None or (local and _explicit_local_model(cfg) is not None)

    started = time.monotonic()
    last_exc: Exception | None = None
    for _ in range(len(OPTIONAL_PARAMS) + 2):
        try:
            with path.open("rb") as fh:
                resp = client.audio.transcriptions.create(file=fh, **params)
        except BadRequestError as exc:
            msg = str(getattr(exc, "message", "") or exc)
            victim = _offending_param(msg, OPTIONAL_PARAMS) if _UNSUPPORTED.search(msg) else None
            if victim is None:
                victim = _offending_param(msg, OPTIONAL_PARAMS)
            if victim and victim in params:
                params.pop(victim)
                dropped.append(victim)
                last_exc = exc
                continue
            if not resolved_once and model_is_missing(exc):
                chosen, params, resolved_once = _fall_back(client, cfg, profile, chosen, dropped)
                last_exc = exc
                continue
            if network.using_managed_relay(cfg) and not using_local(cfg):
                raise TranscribeError(_friendly_error(exc, cfg, client)) from exc
            detail = network.redact_request_values(
                msg, exc.request, client, resolved=network.settings(cfg)
            )
            host, _ = network.api_host(cfg)
            endpoint = "OpenAI" if host == network.OPENAI_HOST else host
            raise TranscribeError(f"{endpoint} rejected the request: {detail}") from exc
        except Exception as exc:  # noqa: BLE001 - normalised for the caller
            # A model this key cannot use is the one failure worth a second attempt: ask which
            # models it can see, pick one, and upload again. Everything else is reported.
            if not resolved_once and model_is_missing(exc):
                chosen, params, resolved_once = _fall_back(client, cfg, profile, chosen, dropped)
                last_exc = exc
                continue
            raise TranscribeError(_friendly_error(exc, cfg, client)) from exc

        text = (getattr(resp, "text", None) or "").strip()
        return TranscriptResult(
            text=text,
            model=chosen,
            # Prefer the server's own duration accounting; the caller substitutes the locally
            # measured WAV length when the model bills in tokens instead of seconds.
            audio_seconds=_usage_seconds(resp) or 0.0,
            latency_s=time.monotonic() - started,
            dropped_params=tuple(dropped),
        )

    detail = network.redact_request_values(
        str(last_exc), getattr(last_exc, "request", None), client, resolved=network.settings(cfg)
    )
    raise TranscribeError(f"Transcription failed after dropping {dropped}: {detail}")


def _fall_back(client, cfg: Config, profile: Profile, refused: str, dropped: list[str]):
    """Choose a model the key can see, after the preferred one was refused."""
    fallbacks = [m for m in cfg.openai.get("fallback_models", []) if m != refused]
    chosen = resolve_model(client, fallbacks[0] if fallbacks else refused, fallbacks[1:])
    if chosen == refused and fallbacks:
        chosen = fallbacks[0]
    params = _build_params(cfg, profile, chosen)
    for name in dropped:  # the same parameters were already known to be unsupported
        params.pop(name, None)
    return chosen, params, True


def _connection_message(host: str) -> str:
    return f"Could not reach {host} — check your network."


def _friendly_error(exc: Exception, cfg: Config, client) -> str:
    import openai

    from .macos.local_server import ServerError

    server_error = exc if isinstance(exc, ServerError) else exc.__cause__
    if isinstance(server_error, ServerError):
        return str(server_error)
    if (
        network.using_managed_relay(cfg)
        and not using_local(cfg)
        and (detail := network.http_error(exc, cfg, client))
    ):
        return detail
    if isinstance(exc, openai.AuthenticationError):
        return "OpenAI rejected the API key. Check `tacheles auth status`."
    if isinstance(exc, openai.PermissionDeniedError):
        return "This API key is not allowed to use that model. Try `tacheles models`."
    if isinstance(exc, openai.RateLimitError):
        return "Rate limited or out of credit — check your OpenAI billing."
    if isinstance(exc, openai.APIConnectionError):
        host, _ = network.api_host(cfg)
        return _connection_message(host)
    detail = network.redact_request_values(
        str(exc), getattr(exc, "request", None), client, resolved=network.settings(cfg)
    )
    return f"{type(exc).__name__}: {detail}"


# --------------------------------------------------------------------------- post-processing

DEFAULT_POSTPROCESS = (
    "You clean up dictated text. Fix punctuation, capitalisation and obvious transcription "
    "slips in technical terms. Remove filler words and false starts. Preserve the speaker's "
    "wording and meaning otherwise — never answer, summarise or add content. "
    "Reply with the cleaned text only, no preamble and no quotes."
)


def postprocess_text(client, text: str, cfg: Config, profile: Profile) -> tuple[str, bool]:
    """Optionally run a cheap model over the transcript to tidy it. Never fatal."""
    settings = {**cfg.postprocess, **(profile.postprocess or {})}
    if not settings.get("enabled") or not text.strip():
        return text, False
    instructions = (settings.get("instructions") or DEFAULT_POSTPROCESS).strip()
    if profile.keywords:
        instructions += "\n\nPreferred spellings: " + ", ".join(profile.keywords[:120])
    try:
        resp = client.chat.completions.create(
            model=settings.get("model", "gpt-4o-mini"),
            messages=[
                {"role": "system", "content": instructions},
                {"role": "user", "content": text},
            ],
            temperature=0,
            timeout=30,
        )
        cleaned = (resp.choices[0].message.content or "").strip()
    except Exception:  # noqa: BLE001 - a failed tidy-up must not lose the transcript
        return text, False
    return (cleaned or text), bool(cleaned)
