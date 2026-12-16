"""`tacheles doctor` — one command that explains exactly why dictation will or will not work."""

from __future__ import annotations

import os
import shutil

from . import audio, correct, history, host, keys, network, output, timing, transcribe
from .config import Config, ConfigError, config_path, list_profiles, resolve_profile, runtime_dir

OK, WARN, BAD = "✓", "!", "✗"


def _probe_local(cfg: Config) -> tuple[bool, str]:
    """Check that the configured server is reachable and verify managed connections."""
    if transcribe.managed_local(cfg):
        try:
            with transcribe._build_client(cfg) as client:
                transcribe.list_available_models(client)
        except transcribe.TranscribeError as exc:
            return False, str(exc)
        return True, ""

    import socket
    from urllib.parse import urlparse

    base_url = cfg.get("local", "base_url")
    try:
        u = urlparse(base_url)
        host = u.hostname or "127.0.0.1"
        port = u.port or (443 if u.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=2):
            return True, ""
    except OSError as exc:
        return False, f"nothing listening on {base_url} ({exc.__class__.__name__})"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:60]


def _line(mark: str, label: str, detail: str = "") -> str:
    return f"  {mark} {label}" + (f" — {detail}" if detail else "")


def _api_failure_lines(cfg: Config, exc: BaseException, client) -> list[str]:
    endpoint, _ = network.api_host(cfg)
    if detail := network.http_error(exc, cfg, client):
        return [_line(BAD, endpoint, detail)]
    detail = network.redact_request_values(
        str(exc), getattr(exc, "request", None), client, resolved=network.settings(cfg)
    )
    if isinstance(exc, (ConfigError, transcribe.MissingCredentials)):
        return [_line(BAD, endpoint, detail)]
    target = "the API" if endpoint == network.OPENAI_HOST else endpoint
    return [
        _line(BAD, f"could not reach {target}", detail[:120]),
        _line(BAD, "next step", network.diagnose(exc, cfg)),
    ]


def run(cfg: Config) -> int:
    if (plat := host.module("doctor")) is not None:
        return plat.run(cfg)
    out: list[str] = []
    problems = 0
    warnings = 0

    out.append("Session")
    session = os.environ.get("XDG_SESSION_TYPE", "unknown")
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "unknown")
    out.append(_line(OK, f"{desktop} on {session}"))
    out.append(_line(OK, f"runtime dir {runtime_dir()}"))

    out.append("")
    out.append("Audio capture")
    backends = audio.available_backends()
    if backends:
        out.append(
            _line(
                OK,
                f"recorder: {backends[0]}",
                f"also available: {', '.join(backends[1:]) or 'none'}",
            )
        )
    else:
        problems += 1
        out.append(_line(BAD, "no recorder", "dnf install pipewire-utils"))
    configured = str(cfg.audio.get("source") or "default")
    candidates = audio.resolve_sources(configured)
    devices = {d.name: d for d in audio.list_sources()}
    if candidates:
        first = candidates[0]
        label = devices[first].label if first in devices else first
        # A microphone that enumerates but returns silence is the failure mode worth a real probe
        # here: everything else in this section can be checked without touching the hardware.
        live, peak = audio.probe_source(first)
        detail = f"{cfg.audio.get('rate')} Hz mono, peak {peak}"
        if live:
            out.append(_line(OK, f"microphone: {label}", detail))
        else:
            problems += 1
            spare = len(candidates) - 1
            out.append(
                _line(
                    BAD if not spare else WARN,
                    f"microphone silent: {label}",
                    f"{spare} fallback(s) will be tried; run `tacheles mics`"
                    if spare
                    else "unmute it, or pick another with `tacheles mics --set`",
                )
            )
    else:
        out.append(_line(OK, "microphone: system default", f"{cfg.audio.get('rate')} Hz mono"))
    out.append(_line(OK, f"source setting: {configured}", f"{len(candidates)} candidate(s)"))
    limit = int(cfg.audio.get("max_seconds", 300) or 0)
    if limit:
        act = cfg.audio.get("max_seconds_action", "transcribe")
        out.append(_line(OK, f"auto-stop after {limit // 60}m {limit % 60}s", f"then {act}"))
    else:
        warnings += 1
        out.append(
            _line(WARN, "auto-stop disabled", "a forgotten recording will run until cancelled")
        )
    if shutil.which("ffmpeg"):
        out.append(_line(OK, "ffmpeg present", "long clips uploaded as Opus"))
    else:
        out.append(_line(WARN, "no ffmpeg", "long clips upload as raw WAV (slower)"))

    out.append("")
    out.append("Last dictation")
    rows = history.tail(1)
    if not rows:
        out.append(_line(OK, "none yet"))
    else:
        row = rows[0]
        line = timing.describe(row.get("timings"), row.get("audio_seconds"))
        out.append(_line(OK, line or "recorded before timings existed"))
        slow = timing.slowest(row.get("timings"))
        seconds = float(row.get("audio_seconds") or 0)
        total = float((row.get("timings") or {}).get("total") or 0)
        if total > max(5.0, seconds * 4) and slow:
            warnings += 1
            out.append(
                _line(WARN, f"that was slow, and {slow[0]} took most of it ({slow[1]:.1f}s)")
            )

    out.append("")
    out.append("Network")
    net = network.settings(cfg)
    out.append(_line(OK, f"endpoint: {network.endpoint_line(cfg)}"))
    if not net.configured:
        out.append(_line(OK, "direct connection", "no proxy or custom certificate needed"))
    else:
        for line in net.summary():
            out.append(_line(OK, line))
        if not net.verify:
            warnings += 1
            out.append(
                _line(
                    WARN,
                    "certificate checks are off",
                    "encrypted but unauthenticated; prefer [network] ca_bundle",
                )
            )

    out.append("")
    out.append("Transcription backend")
    endpoint, _ = network.api_host(cfg)
    if transcribe.using_local(cfg):
        url = cfg.data.get("local", {}).get("base_url", "")
        out.append(_line(OK, "local", f"{url} — audio never leaves this machine"))
        reachable, why = _probe_local(cfg)
        if reachable:
            out.append(_line(OK, "server reachable"))
        else:
            problems += 1
            out.append(_line(BAD, "server unreachable", why))
    else:
        out.append(_line(OK, "OpenAI", f"audio is uploaded to {endpoint}"))

    out.append("")
    out.append("Credentials")
    if transcribe.using_local(cfg):
        out.append(_line(OK, "not needed", "the local backend does not use an API key"))
        key = "local"
    elif network.using_managed_relay(cfg):
        out.append(_line(OK, network.MANAGED_RELAY_NOTICE))
        key = None
    else:
        key, origin = transcribe.find_api_key(cfg)
        if key:
            out.append(_line(OK, f"API key from {origin}", f"…{key[-4:]}"))
        else:
            problems += 1
            out.append(_line(BAD, "no API key", "run: tacheles auth login"))

    out.append("")
    out.append("Model")
    if transcribe.using_local(cfg):
        out.append(_line(OK, f"will use {transcribe.local_model(cfg)}"))
    elif key or network.using_managed_relay(cfg):
        client = None
        try:
            client = transcribe.get_client(cfg)
            available = transcribe.list_available_models(client)
            models = transcribe.filter_transcription_models(available)
            chosen = transcribe.choose_model(
                available, cfg.openai.get("model"), list(cfg.openai.get("fallback_models", []))
            )
            out.append(_line(OK, f"will use {chosen}"))
            caps = sorted(transcribe.caps_for(chosen))
            out.append(_line(OK, "supported params", ", ".join(caps)))
            if models:
                out.append(
                    _line(OK, f"{len(models)} transcription models visible", ", ".join(models[:6]))
                )
        except Exception as exc:  # noqa: BLE001
            problems += 1
            out.extend(_api_failure_lines(cfg, exc, client))
    else:
        out.append(_line(WARN, "skipped", "no API key to check with"))

    out.append("")
    out.append("Text delivery")
    if output.clipboard_tool():
        out.append(_line(OK, "clipboard", " ".join(output.clipboard_tool())))
    else:
        problems += 1
        out.append(_line(BAD, "no clipboard tool", "dnf install wl-clipboard"))
    injector, reasons = output.detect_injector()
    for name, why in reasons:
        out.append(_line(OK if why.startswith("ok") else WARN, name, why))
    mode = cfg.general.get("output_mode", "auto")
    if injector is None:
        warnings += 1
        out.append(
            _line(
                WARN,
                f"mode {mode} → clipboard only",
                "text is copied; press Ctrl+V yourself. Run `tacheles setup-paste` to auto-paste.",
            )
        )
    else:
        out.append(_line(OK, f"mode {mode} → auto-paste via {injector.name}"))
    safe, why = output.typing_is_layout_safe()
    out.append(_line(OK if safe else WARN, "keyboard layout", why))
    if not safe:
        warnings += 1

    out.append("")
    out.append("Profiles")
    for name in sorted(list_profiles()):
        try:
            p = resolve_profile(cfg, name)
            marker = " (default)" if name == cfg.general.get("profile") else ""
            out.append(_line(OK, f"{name}{marker}", f"{len(p.keywords)} keywords"))
        except Exception as exc:  # noqa: BLE001
            problems += 1
            out.append(_line(BAD, name, str(exc)[:80]))

    out.append("")
    out.append("Vocabulary correction")
    prof = resolve_profile(cfg)
    langs = prof.languages or ((prof.language,) if prof.language else ("en",))
    dicts, missing = correct.resolve_dictionaries(tuple(langs))
    out.append(_line(OK, f"languages declared: {', '.join(langs)}"))
    learned = correct.load_aliases(include_defaults=False)
    shipped = correct.default_aliases() if cfg.data["correct"].get("default_aliases", True) else {}
    out.append(_line(OK, f"{len(learned)} learned, {len(shipped)} built-in correction(s)"))
    if missing:
        warnings += 1
        pkgs = " ".join(f"hunspell-{m}" for m in missing)
        out.append(
            _line(
                WARN,
                f"no dictionary for: {', '.join(missing)}",
                "corrections are suggest-only; auto-apply needs these",
            )
        )
        out.append(_line(WARN, "to enable auto-correction", f"sudo dnf install {pkgs}"))
    else:
        out.append(_line(OK, f"spell-checked with {', '.join(dicts)}", "auto-correction enabled"))

    out.append("")
    out.append("Hotkeys")
    try:
        if keys.is_gnome():
            installed = keys.status()
            if installed:
                for b in installed:
                    out.append(_line(OK, b["binding"], b["command"]))
            else:
                warnings += 1
                out.append(_line(WARN, "none installed", "run: tacheles install-hotkeys"))
        else:
            out.append(_line(WARN, "not GNOME", "bind commands manually; see docs/HOTKEYS.md"))
    except Exception as exc:  # noqa: BLE001
        out.append(_line(WARN, "could not read hotkeys", str(exc)[:80]))

    out.append("")
    out.append(
        f"Config: {config_path()}" + ("" if config_path().exists() else "  (using defaults)")
    )
    print("\n".join(out))
    print()
    if problems:
        print(f"{problems} problem(s) will stop dictation from working.")
        return 1
    if warnings:
        print(f"Ready. {warnings} warning(s) — dictation works, see above for what is degraded.")
        return 0
    print("Ready.")
    return 0
