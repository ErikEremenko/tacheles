"""How tacheles reaches the transcription API: proxies, and the certificates it will trust.

Most machines need nothing here. Two do not:

* **A machine whose internet goes through a proxy.** httpx reads HTTPS_PROXY from the
  environment by itself, which is why `tacheles setup` works in a terminal where that variable is
  exported. The background app is started by the Startup shortcut on Windows or a LaunchAgent on
  macOS, neither of which inherits a variable exported in a shell profile, so the hotkey then
  fails while the terminal keeps saying everything is fine. `[network] proxy` is read by whatever
  process makes the request, so it works in both.

* **A machine whose TLS is inspected.** A proxy that opens HTTPS presents its own root
  certificate, which is not in the bundle Python trusts, so every request fails with a
  certificate error no amount of proxy configuration fixes. `[network] ca_bundle` points at the
  certificate the machine's own administrators installed.

This is about working *with* what a network requires, not around it. If api.openai.com is blocked
outright rather than proxied, no setting here changes that: see docs/NETWORK.md.
"""

from __future__ import annotations

import os
import re
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse, urlsplit

from .config import Config, ConfigError

#: The environment variables httpx honours by itself, in the order it prefers them.
PROXY_VARS = ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy")
#: Where Python and OpenSSL look for a certificate bundle, if told to.
CA_VARS = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")

#: Hosts a proxy is never used for, however it was configured. A proxy that is handed a request
#: for localhost either fails or, worse, succeeds — and the local backend exists precisely so
#: that audio does not leave the machine.
ALWAYS_DIRECT = ("localhost", "127.0.0.1", "::1", "0.0.0.0")

#: The header a self-hosted relay uses to gate access in either mode.
RELAY_HEADER = "X-Relay-Token"
MANAGED_RELAY_NOTICE = "managed relay: the relay owner's key is used"
MANAGED_TOKEN_SECTION = "managed_relay_tokens"
OPENAI_HOST = "api.openai.com"
_PROXY_DEFAULT_PORTS = {"http": 80, "https": 443, "socks5": 1080, "socks5h": 1080}


@dataclass(frozen=True)
class Settings:
    proxy: str = ""
    proxy_origin: str = ""  # "config", an environment variable's name, or "" for none
    ca_bundle: str = ""
    ca_origin: str = ""
    verify: bool = True
    relay_token: str = ""
    relay_origin: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.proxy or self.ca_bundle) or not self.verify

    def summary(self) -> list[str]:
        """One line per setting that is actually doing something, for `doctor`."""
        lines = []
        if self.proxy:
            lines.append(f"proxy {redact_url(self.proxy)} (from {self.proxy_origin})")
        if self.ca_bundle:
            lines.append(f"CA bundle {self.ca_bundle} (from {self.ca_origin})")
        if not self.verify:
            lines.append("certificate checks are OFF")
        if self.relay_token:
            lines.append(f"relay token set (from {self.relay_origin})")
        return lines


def redact_url(url: str) -> str:
    """Mask the password in a URL, keeping everything a person needs to recognise it.

    Public, and named for what it does, because the private version of this existed and the paths
    written after it did not use it: `Settings.summary()` masked the proxy password correctly while
    `guide_lines` printed it verbatim, and the menu wrote that to a file on disk. A redaction only
    helps where it is reached, so this is the one function every display path calls.

    The host and port survive deliberately. "proxy ***" tells somebody nothing about whether the
    address is the one their IT department gave them.
    """
    if not url or "@" not in url:
        return url
    scheme, separator, rest = url.partition("://")
    if not separator:
        scheme, rest = "", url
    userinfo, at, host = rest.rpartition("@")
    if not at or not userinfo:
        return url
    name, colon, _password = userinfo.partition(":")
    if not colon:
        return url  # a username with no password is not a secret
    masked = f"{name}:***@{host}"
    return f"{scheme}://{masked}" if separator else masked


def _endpoint_address(url: str) -> str:
    """Display the endpoint address without any URL credentials."""
    try:
        parsed = urlparse(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return "invalid endpoint address"
    if not parsed.scheme or not host:
        return "invalid endpoint address"
    if ":" in host:
        host = f"[{host}]"
    address = f"{parsed.scheme}://{host}"
    return address if port is None else f"{address}:{port}"


#: Settings whose value is a credential, matched by shape rather than by a list. A list has to be
#: remembered when a setting is added, and this whole bug is what forgetting looks like.
SECRET_NAME_PARTS = ("token", "password", "secret", "api_key", "apikey", "passwd")

#: Settings that are URLs and may carry userinfo.
URL_NAMES = ("proxy", "base_url", "url", "endpoint")


def looks_secret(name: str) -> bool:
    return any(part in name.lower() for part in SECRET_NAME_PARTS)


def redact_config(data: dict) -> dict:
    """A copy of the configuration safe to show somebody, with everything else intact.

    A copy, not an edit: the same dictionary is handed to the rest of the program, and masking it in
    place would send a redacted proxy to the proxy.
    """
    out: dict = {}
    for key, value in data.items():
        if key == MANAGED_TOKEN_SECTION and value:
            out[key] = "***"
        elif isinstance(value, dict):
            out[key] = redact_config(value)
        elif isinstance(value, str) and value and looks_secret(str(key)):
            out[key] = "***"
        elif isinstance(value, str) and any(part in str(key).lower() for part in URL_NAMES):
            out[key] = redact_url(value)
        else:
            out[key] = value
    return out


def settings(cfg: Config) -> Settings:
    """What this machine should use, config first and the environment as a fallback.

    The config wins because it is the only one the background app can rely on seeing. The
    environment is still read so that a machine already set up for a proxy needs no new config.
    """
    from .transcribe import using_local

    network = cfg.data.get("network", {})

    proxy = str(network.get("proxy") or "").strip()
    proxy_origin = "[network] proxy" if proxy else ""
    if not proxy:
        for var in PROXY_VARS:
            if value := os.environ.get(var, "").strip():
                proxy, proxy_origin = value, f"${var}"
                break

    ca = str(network.get("ca_bundle") or "").strip()
    ca_origin = "[network] ca_bundle" if ca else ""
    if not ca:
        for var in CA_VARS:
            if value := os.environ.get(var, "").strip():
                ca, ca_origin = value, f"${var}"
                break
    if ca and not Path(ca).expanduser().is_file():
        ca, ca_origin = "", ""  # a path that is not there would fail every request

    relay, relay_origin = "", ""
    if using_managed_relay(cfg):
        if not using_local(cfg):
            relay, relay_origin = _managed_token(cfg)
    elif env_relay := os.environ.get("TACHELES_RELAY_TOKEN", "").strip():
        relay, relay_origin = env_relay, "$TACHELES_RELAY_TOKEN"
    elif stored := relay_token_from_keyring():
        relay, relay_origin = stored, "the OS keychain"
    elif from_config := str(network.get("relay_token") or "").strip():
        relay, relay_origin = from_config, "[network] relay_token"

    return Settings(
        proxy=proxy,
        proxy_origin=proxy_origin,
        ca_bundle=str(Path(ca).expanduser()) if ca else "",
        ca_origin=ca_origin,
        verify=bool(network.get("verify_tls", True)),
        relay_token=relay,
        relay_origin=relay_origin,
    )


#: secret-tool attributes for the relay token on Linux, parallel to transcribe's for the API key.
_RELAY_KEYRING_ATTRS = ("service", "tacheles", "key", "relay")


def _managed_token(cfg: Config) -> tuple[str, str]:
    try:
        origin = managed_relay_origin(str(cfg.openai.get("base_url") or ""))
    except ConfigError:
        return "", ""
    tokens = cfg.data.get(MANAGED_TOKEN_SECTION, {})
    if origin in tokens:
        # An empty entry masks an inaccessible keychain token after a clear.
        token = str(tokens[origin] or "").strip()
        return (token, f"[{MANAGED_TOKEN_SECTION}]") if token else ("", "")
    section = cfg.data["network"]
    if section.get("managed_relay_token_origin") == origin:
        # Older configs stored a single origin alongside its token or clear marker.
        token = str(section.get("managed_relay_token") or "").strip()
        return (token, "[network] managed_relay_token") if token else ("", "")
    token = relay_token_from_keyring(origin=origin)
    return (token, "the OS keychain") if token else ("", "")


def _relay_keyring_attrs(origin: str) -> tuple[str, ...]:
    if origin:
        # Secret Service lookups match a subset of attributes. Use a distinct key so a BYOK
        # lookup cannot match a managed entry.
        return ("service", "tacheles", "key", "managed-relay", "origin", origin)
    return _RELAY_KEYRING_ATTRS


def relay_token_from_keyring(*, origin: str = "") -> str | None:
    """Read the BYOK slot or the managed slot for the supplied origin."""
    from . import host

    if (credentials := host.module("credentials")) is not None:
        account = f"managed-relay:{origin}" if origin else credentials.RELAY_USERNAME
        return credentials.STORE.get_key(account=account)

    import shutil
    import subprocess

    if not shutil.which("secret-tool"):
        return None
    try:
        out = subprocess.run(
            ["secret-tool", "lookup", *_relay_keyring_attrs(origin)],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.decode("utf-8", "replace").strip() or None


def store_relay_token(token: str, *, origin: str = "") -> bool:
    """Store a relay token in the keychain, or delete a managed token when empty."""
    from . import host

    if (credentials := host.module("credentials")) is not None:
        account = f"managed-relay:{origin}" if origin else credentials.RELAY_USERNAME
        if origin and not token:
            return credentials.STORE.delete_key(account=account)
        try:
            credentials.STORE.store_key(token, account=account)
        except credentials.CredentialError:
            return False
        return True

    import shutil
    import subprocess

    if not shutil.which("secret-tool"):
        return False
    attrs = _relay_keyring_attrs(origin)
    cmd = (
        ["secret-tool", "clear", *attrs]
        if origin and not token
        else ["secret-tool", "store", "--label=tacheles relay token", *attrs]
    )
    try:
        done = subprocess.run(
            cmd,
            input=token.encode("utf-8"),
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def no_proxy_hosts() -> list[str]:
    """What NO_PROXY excludes, lower-cased, with any leading dot removed."""
    raw = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    return [h.strip().lstrip(".").lower() for h in raw.split(",") if h.strip()]


def bypasses_proxy(host: str) -> bool:
    """Whether this host must be reached directly.

    Loopback always is. Beyond that it follows NO_PROXY, including the "*" that means everything
    and the leading-dot form that means a domain and its subdomains.
    """
    host = (host or "").strip().lower().strip("[]")
    if not host:
        return False
    if host in ALWAYS_DIRECT or host.startswith("127."):
        return True
    for entry in no_proxy_hosts():
        if entry == "*":
            return True
        if host == entry or host.endswith("." + entry):
            return True
    return False


def relay_headers(cfg: Config) -> dict[str, str]:
    """The access header a self-hosted relay needs, or an empty dict."""
    token = settings(cfg).relay_token
    return {RELAY_HEADER: token} if token else {}


def http_client(cfg: Config, timeout: float):
    """An HTTP client for the OpenAI SDK, or None when the defaults will do.

    None rather than a client configured with nothing: the SDK's own default has connection
    pooling and retry behaviour tuned for it, and there is no reason to replace that on the great
    majority of machines that need none of this.

    Two things this has to get right, because getting them wrong sends audio somewhere it should
    not go:

    * A proxy that came from the environment is left to httpx, which applies NO_PROXY itself.
      Turning it into an explicit `proxy=` argument overrides those exclusions, so a machine with
      HTTPS_PROXY and NO_PROXY=127.0.0.1 would have sent its local-backend audio to the proxy.
    * A proxy that came from the config is applied here, but never to a host that must be reached
      directly — loopback always, plus whatever NO_PROXY lists.
    """
    resolved = settings(cfg)
    host, _port = api_host(cfg)
    direct = bypasses_proxy(host)
    # Only a config proxy is ours to apply; an environment one is httpx's to resolve.
    proxy = resolved.proxy if resolved.proxy_origin == "[network] proxy" and not direct else ""
    if not proxy and not resolved.ca_bundle and resolved.verify and not using_managed_relay(cfg):
        return None
    try:
        import httpx2 as httpx
    except ImportError:  # pragma: no cover - httpx ships with the openai package
        try:
            import httpx
        except ImportError:
            return None

    # trust_env so httpx still reads HTTPS_PROXY and NO_PROXY for itself when we set no proxy.
    kwargs = {"timeout": timeout, "trust_env": not direct}
    if proxy:
        kwargs["proxy"] = proxy
    if not resolved.verify:
        kwargs["verify"] = False
    elif resolved.ca_bundle:
        kwargs["verify"] = resolved.ca_bundle
    return httpx.Client(**kwargs)


def guide_lines(cfg: Config, brief: bool = False) -> list[str]:
    """What can be set, what each one is for, and what is set right now.

    Three settings that sound alike and are not, which is why somebody who configured this once
    cannot remember which they need the second time. Each one leads with the symptom it answers,
    because that is what the user actually has: not "I need a CA bundle" but "it says certificate
    verify failed".

    Never prints the relay token. Whether one is stored is useful; the value is not, and a token on
    a terminal ends up in a scrollback buffer and a screen recording.
    """
    resolved = settings(cfg)
    base_url = openai_base_url(cfg)
    out: list[str] = ["How tacheles reaches the transcription API", ""]

    out.append("  A company proxy - everything goes through a proxy server on this network.")
    out.append("      tacheles network --set-proxy http://proxy.example.com:8080")
    if resolved.proxy:
        out.append(f"      now: {redact_url(resolved.proxy)} (from {resolved.proxy_origin})")
        if resolved.proxy_origin == "[network] proxy":
            with suppress(ValueError):
                relay, proxy = urlparse(base_url), urlparse(resolved.proxy)
                if relay.hostname not in (None, OPENAI_HOST) and proxy.hostname == relay.hostname:
                    relay_port = relay.port or (80 if relay.scheme == "http" else 443)
                    proxy_port = proxy.port or _PROXY_DEFAULT_PORTS.get(proxy.scheme)
                    if proxy_port == relay_port:
                        out.append(
                            "      Warning: possible misconfiguration. Proxy and relay share a host and port."
                        )
                        out.append(
                            "      If you used the relay address as the proxy, clear it with:"
                        )
                        out.append('      tacheles network --set-proxy ""')
    else:
        out.append("      now: not set")
    out.append("")

    out.append("  A proxy that inspects HTTPS - it signs connections with its own certificate, so")
    out.append("  every request fails with a certificate error until tacheles is told to trust it.")
    out.append("      tacheles network --set-ca /path/to/corporate-root.pem")
    if resolved.ca_bundle:
        out.append(f"      now: {resolved.ca_bundle} (from {resolved.ca_origin})")
    else:
        out.append("      now: not set")
    out.append("")

    out.append("  A relay - a self-hosted endpoint that forwards transcription requests to OpenAI.")
    out.append("  In BYOK mode it holds no key of its own and forwards yours, so the account and")
    out.append("  billing stay yours.")
    out.append("  In managed mode the operator invites users and pays for their requests.")
    out.append("  On a managed network, check that this is something you are allowed to use.")
    out.append("      tacheles network --set-relay https://relay.example.com/v1")
    out.append("      tacheles network --set-relay https://relay.example.com/v2 --managed")
    if using_managed_relay(cfg):
        out.append(f"      {MANAGED_RELAY_NOTICE}")
    if base_url:
        token = "a token is stored" if resolved.relay_token else "no token stored"
        out.append(f"      now: {_endpoint_address(base_url)} ({token})")
    elif using_managed_relay(cfg):
        out.append("      now: no managed relay URL set")
    else:
        out.append("      now: not set - talking to api.openai.com directly")

    if not brief:
        out += [
            "",
            "  Which one you need is usually decided by the error:",
            "    name does not resolve        -> DNS, often a VPN not using the VPN's DNS",
            "    connection refused/timed out -> a proxy is needed, or the API is blocked",
            "    certificate verify failed    -> the inspecting proxy's certificate: --set-ca",
            "    403 from something other    -> something between you and the API is answering;",
            "      than OpenAI                   ask whoever runs the network what it allows",
            "",
            "  `tacheles network` with no options runs the checks and says which it found.",
            "  Full write-up, including how to run a relay: docs/NETWORK.md",
        ]
    out.append("")
    return out


def guide_path(cfg: Config) -> Path:
    from .config import data_dir, secure_dir

    return secure_dir(data_dir()) / "network-setup.txt"


def show_guide(cfg: Config) -> tuple[bool, str]:
    """Write the guide out and open it with whatever handles plain text.

    A file rather than a terminal: the commands are still there to copy, it needs no shell, and on
    a managed machine a dictation tool opening a terminal window is one more thing somebody has to
    explain. One implementation, used by `network --guide --show` and by both tray menus, so the
    three cannot drift apart.
    """

    path = guide_path(cfg)
    try:
        path.write_text("\n".join(guide_lines(cfg)) + "\n", encoding="utf-8")
    except OSError as exc:
        return False, f"could not write {path}: {exc}"

    try:
        open_with_text_handler(path)
    except OSError as exc:
        return False, f"written to {path}, but it could not be opened: {exc}"
    return True, str(path)


def open_with_text_handler(path: Path) -> None:
    """Open a file with whatever the desktop uses for plain text.

    Its own function so a test can replace this one step without patching subprocess for the whole
    process -- which breaks anything else that happens to spawn something.
    """
    import subprocess
    import sys

    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 - a text file this process just wrote
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-t", str(path)])  # noqa: S603, S607
    else:
        subprocess.Popen(["xdg-open", str(path)])  # noqa: S603, S607


def export(cfg: Config) -> dict[str, str]:
    """The settings as environment variables, for the subprocesses that are not the SDK.

    `tacheles run` puts these into its own environment at startup. Not because the SDK needs them
    — it is given the client above — but because anything else that makes a request inherits them,
    and because a proxy only the config knows about would otherwise be invisible to a local
    transcription server or a key-fetching command.
    """
    resolved = settings(cfg)
    out: dict[str, str] = {}
    if resolved.proxy and resolved.proxy_origin == "[network] proxy":
        out["HTTPS_PROXY"] = resolved.proxy
        out["https_proxy"] = resolved.proxy
        # Whatever else is excluded, loopback is: a local backend started by the agent inherits
        # these, and must not send its audio through a proxy.
        existing = [h for h in no_proxy_hosts() if h not in ALWAYS_DIRECT]
        out["NO_PROXY"] = ",".join([*ALWAYS_DIRECT, *existing])
        out["no_proxy"] = out["NO_PROXY"]
    if resolved.ca_bundle and resolved.ca_origin == "[network] ca_bundle":
        out["SSL_CERT_FILE"] = resolved.ca_bundle
        out["REQUESTS_CA_BUNDLE"] = resolved.ca_bundle
    return out


def apply(cfg: Config) -> dict[str, str]:
    """Put `export` into os.environ. Returns what was set, for logging."""
    values = export(cfg)
    os.environ.update(values)
    return values


def using_relay(cfg: Config) -> bool:
    """Whether requests go somewhere other than OpenAI's own API."""
    return urlparse(openai_base_url(cfg)).hostname not in (None, OPENAI_HOST)


def openai_base_url(cfg: Config) -> str:
    """The configured endpoint, with the SDK's environment fallback in BYOK mode."""
    base = cfg.get("openai", "base_url")
    if not base and not using_managed_relay(cfg):
        base = os.environ.get("OPENAI_BASE_URL")
    return str(base or "").strip()


def using_managed_relay(cfg: Config) -> bool:
    return cfg.get("network", "relay_mode") == "managed"


def managed_base_url(url: str, *, verify_tls: bool = True) -> str:
    """Resolve the managed endpoint from an explicit relay URL."""
    hint = "Set a managed relay URL with `tacheles network --set-relay URL --managed`."
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ConfigError(hint) from exc
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
        or port == 0
    ):
        raise ConfigError(hint)
    if parts.hostname not in ("localhost", "127.0.0.1"):
        if parts.scheme == "http":
            raise ConfigError(
                "Managed relays require HTTPS. HTTP is allowed for localhost and 127.0.0.1."
            )
        if not verify_tls:
            raise ConfigError(
                "Remote managed relays require certificate verification. "
                "Set [network] verify_tls = true and use ca_bundle for a private CA."
            )
    path = parts.path.rstrip("/")
    if path.endswith(("/v1", "/v2")):
        path = path[:-3]
    return parts._replace(path=f"{path}/v2").geturl()


def managed_relay_origin(url: str) -> str:
    """Normalize the origin the HTTP client will actually connect to."""
    from httpx2 import URL, InvalidURL

    try:
        return str(URL(managed_base_url(url)).copy_with(raw_path=b""))
    except InvalidURL as exc:
        raise ConfigError(
            "Invalid managed relay URL. Set it with `tacheles network --set-relay`."
        ) from exc


def endpoint_line(cfg: Config) -> str:
    """One line naming where requests go, for `doctor`."""
    from .transcribe import using_local

    host, port = api_host(cfg)
    if using_local(cfg):
        return f"{host}:{port} (local backend)"
    managed = using_managed_relay(cfg)
    if managed and not port:
        return "managed relay (set its URL with `tacheles network --set-relay URL --managed`)"
    if not managed and host == OPENAI_HOST:
        return f"{host} (OpenAI directly)"
    resolved = settings(cfg)
    gate = "with an access token" if resolved.relay_token else "with no access token set"
    kind = "managed relay" if managed else "self-hosted endpoint"
    return f"{host}:{port} ({kind}, {gate})"


def diagnose(exc: BaseException, cfg: Config) -> str:
    """Turn a connection failure into the next thing to try.

    `tacheles doctor` and every failed dictation go through this, because "Connection error" on a
    machine behind a corporate proxy is a dead end and "a proxy is configured but refused the
    connection" is not.
    """
    if detail := http_error(exc, cfg):
        return detail
    text = f"{exc} {exc.__cause__ or ''}".lower()
    resolved = settings(cfg)
    host, _ = api_host(cfg)
    # A 401 means two different things depending on who answered it, and the difference is the
    # whole of the fix: a relay rejects its own access token, OpenAI rejects your API key.
    if (
        not using_managed_relay(cfg)
        and using_relay(cfg)
        and ("401" in text or "unauthorized" in text or "relay token" in text)
    ):
        if "relay token" in text or not resolved.relay_token:
            return (
                "the endpoint refused the access token. Set it with "
                "`tacheles network --set-relay-token`, or ask whoever runs it for one."
            )
        return (
            "the endpoint accepted the access token and something refused the OpenAI key behind "
            "it. Check the key with `tacheles auth status`; a relay forwards yours rather than "
            "holding one of its own."
        )
    if "certificate" in text or "ssl" in text or "tlsv1" in text:
        if resolved.ca_bundle:
            return (
                f"the certificate was rejected even with {resolved.ca_bundle}; "
                "is that the right root certificate for this network?"
            )
        return (
            "the certificate was rejected, which usually means this network inspects HTTPS. "
            "Point [network] ca_bundle at your organisation's root certificate "
            "(`tacheles config edit`)."
        )
    if resolved.proxy:
        return (
            f"could not get through the proxy at {redact_url(resolved.proxy)} "
            f"(set in {resolved.proxy_origin}); check the address, and whether it needs "
            "credentials."
        )
    endpoint = "the API" if host == OPENAI_HOST else host
    return (
        f"could not reach {endpoint}. If this network uses a proxy, set [network] proxy with "
        "`tacheles config edit` — exporting HTTPS_PROXY in a shell does not reach the background "
        "app. See docs/NETWORK.md."
    )


# --------------------------------------------------------------------------- checking


def api_host(cfg: Config) -> tuple[str, int]:
    """The host and port tacheles will actually talk to, following base_url if one is set."""
    if str(cfg.get("transcription", "backend")).lower() == "local":
        url = str(cfg.get("local", "base_url") or "http://127.0.0.1:8080/v1")
    else:
        url = openai_base_url(cfg)
        if using_managed_relay(cfg):
            try:
                url = managed_base_url(url)
            except ConfigError:
                return "managed relay", 0
    parsed = urlparse(url)
    port = parsed.port or (80 if parsed.scheme == "http" else 443)
    return parsed.hostname or OPENAI_HOST, port


def redact_request_values(
    text: str, request, client=None, *, resolved: Settings | None = None
) -> str:
    """Keep credentials echoed by the server out of displayed errors."""
    headers = getattr(request, "headers", {})
    authorization = headers.get("Authorization", "")
    _, _, key = authorization.partition(" ")
    # The SDK can strip Authorization from the failed response's request.
    credentials = (authorization, key, headers.get(RELAY_HEADER), getattr(client, "api_key", None))
    if resolved is not None:
        credentials += (resolved.relay_token,)
        with suppress(ValueError):
            password = urlparse(resolved.proxy).password or ""
            credentials += (password, unquote(password))
    for secret in sorted(
        {s for s in credentials if isinstance(s, str) and s}, key=len, reverse=True
    ):
        text = text.replace(secret, "***")
    return "".join(char for char in text if char.isprintable() or char in "\n\t")


_OPENAI_REQUEST_ID = re.compile(r"req_[0-9a-f]{32}", re.I)


def _http_error_message(body: dict, error, response) -> str:
    detail = body.get("detail")
    if isinstance(detail, list):
        detail = "; ".join(
            item["msg"]
            for item in detail
            if isinstance(item, dict) and isinstance(item.get("msg"), str)
        )
    message = error.get("message") if isinstance(error, dict) else error
    for candidate in (message, body.get("message"), detail):
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    return response.text


def _managed_http_advice(status: int, origin: str, message: str) -> str:
    """Use the same response evidence for managed advice as for naming the origin."""
    if origin == "OpenAI" and status in (401, 403, 429):
        return "Ask the relay operator to check the owner's OpenAI key and limits."
    if origin != "your relay":
        return ""
    text = message.lower()
    if (status == 401 and "relay token" in text) or (
        status == 403 and "not enabled for managed mode" in text
    ):
        return "Ask the relay operator for a managed token, then set it with `tacheles network --set-relay-token`."
    if status == 503 and ("no managed key" in text or "could not check its request limits" in text):
        return "Managed mode is unavailable. Ask the relay operator to check its configuration."
    if status == 429 and "allowance" in text:
        return "Wait for the managed relay's request allowance to reset."
    if status in (401, 403) and "rejected the managed key" in text:
        return "Ask the relay operator to check the owner's OpenAI key."
    return ""


def http_error(exc: BaseException, cfg: Config, client=None) -> str | None:
    """Describe the origin indicated by the API error envelope and response headers."""
    from .transcribe import using_local

    response = getattr(exc, "response", None)
    if response is None and exc.__cause__ is not None:
        response = getattr(exc.__cause__, "response", None)
    if response is None:
        return None

    try:
        body = response.json()
    except ValueError:
        body = None
    fields = body if isinstance(body, dict) else {}
    error = fields.get("error")
    error_type = error.get("type") if isinstance(error, dict) else None

    headers = response.headers
    detail = f"HTTP {response.status_code}"
    origin = ""
    if error_type == "relay_error":
        origin = "your relay"
    elif (
        isinstance(error_type, str)
        and error_type
        and isinstance(error.get("message"), str)
        and (
            _OPENAI_REQUEST_ID.fullmatch(headers.get("x-request-id", ""))
            or any(name.lower().startswith("openai-") and value for name, value in headers.items())
        )
    ):
        origin = "OpenAI"
    if origin:
        detail += f" from {origin}"
    else:
        host, _ = api_host(cfg)
        detail += (
            f" — something between this machine and {host} answered "
            "(could be a company proxy or filter, or the endpoint itself)."
        )
    resolved = settings(cfg)
    message = _http_error_message(fields, error, response)
    safe_message = redact_request_values(message, response.request, client, resolved=resolved)
    safe_message = " ".join(safe_message.split())
    if safe_message:
        excerpt = safe_message[:240] + ("…" if len(safe_message) > 240 else "")
        detail = f'{detail.rstrip(".")}. Response said "{excerpt}".'
    if server := headers.get("server"):
        safe_server = redact_request_values(server, response.request, client, resolved=resolved)
        detail += f' (server "{safe_server}")'
    if (
        using_managed_relay(cfg)
        and not using_local(cfg)
        and (advice := _managed_http_advice(response.status_code, origin, message))
    ):
        detail = f"{detail} {advice}"
    return detail


def resolve_host(host: str) -> tuple[bool, str]:
    """Does this name resolve? A failure here is DNS, not a firewall."""
    import socket

    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as exc:
        return False, str(exc)
    addresses = sorted({info[4][0] for info in infos})
    return True, ", ".join(addresses[:3])


def connect(host: str, port: int, timeout: float = 5.0) -> tuple[bool, str]:
    """Can a TCP connection be opened? This is what a firewall stops, and how it tells you.

    A refusal is immediate and a drop times out, which is worth distinguishing: a network that
    refuses is usually a proxy expecting to be used, and one that silently drops is usually a
    filter deciding you may not go there.
    """
    import socket
    import time

    started = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"{(time.monotonic() - started) * 1000:.0f} ms"
    except TimeoutError:
        return False, f"no answer within {timeout:.0f}s — the connection is being dropped"
    except OSError as exc:
        return False, f"{exc.strerror or exc}"
