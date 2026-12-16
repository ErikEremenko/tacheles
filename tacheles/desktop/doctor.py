"""The parts of `tacheles doctor` that read the same on Windows and macOS.

Credentials, transcription, profiles and the correction layer are checked identically: the key
comes from the same seam, the API call is the same call, and a profile is a profile. What differs
is the hardware and the permissions around it, which each platform's own doctor reports.

Each function returns (lines, problems, warnings) so a caller can accumulate all three without
these knowing anything about the report they land in.
"""

from __future__ import annotations

from .. import correct, history, network, timing, transcribe
from ..config import Config, config_path, list_profiles, resolve_profile
from ..doctor import BAD, OK, WARN, _line, _probe_local

Section = tuple[list[str], int, int]


def credentials_section(cfg: Config, store, store_label: str) -> tuple[list[str], int, int, str]:
    """Also returns the BYOK key if available so the caller need not look it up twice."""
    out = ["", "Credentials"]
    problems = warnings = 0
    if transcribe.using_local(cfg):
        out.append(_line(OK, "not needed", "the local backend does not use an API key"))
        return out, problems, warnings, "local"
    if network.using_managed_relay(cfg):
        out.append(_line(OK, network.MANAGED_RELAY_NOTICE))
        return out, problems, warnings, ""
    key, origin = transcribe.find_api_key(cfg)
    if key:
        out.append(_line(OK, f"API key from {origin}", f"…{key[-4:]}"))
    else:
        problems += 1
        out.append(_line(BAD, "no API key", "run: tacheles setup"))
    if not store.available():
        warnings += 1
        out.append(_line(WARN, f"{store_label} unavailable", "keys cannot be stored"))
    return out, problems, warnings, key or ""


def last_dictation_section() -> Section:
    """Where the time went in the most recent dictation.

    Here rather than behind a flag because the complaint it answers — "that took ten seconds" —
    arrives as a feeling, and the breakdown is what turns it into something to fix.
    """
    out = ["", "Last dictation"]
    rows = history.tail(1)
    if not rows:
        return out + [_line(OK, "none yet")], 0, 0
    row = rows[0]
    line = timing.describe(row.get("timings"), row.get("audio_seconds"))
    if not line:
        return (
            out + [_line(OK, "recorded before timings existed", "the next one will have them)")],
            0,
            0,
        )
    warnings = 0
    out.append(_line(OK, line))
    slow = timing.slowest(row.get("timings"))
    audio = float(row.get("audio_seconds") or 0)
    total = float((row.get("timings") or {}).get("total") or 0)
    # Four times the audio length, and at least five seconds, is where it stops feeling instant.
    if total > max(5.0, audio * 4) and slow:
        warnings += 1
        out.append(
            _line(
                WARN,
                f"that was slow, and {slow[0]} took most of it ({slow[1]:.1f}s)",
                "api: the network or the model; encode: ffmpeg; correct: the spell checker",
            )
        )
    return out, 0, warnings


def network_section(cfg: Config) -> Section:
    """What this machine needs to reach the internet, and where each setting came from."""
    out = ["", "Network"]
    resolved = network.settings(cfg)
    out.append(_line(OK, f"endpoint: {network.endpoint_line(cfg)}"))
    if not resolved.configured:
        return out + [_line(OK, "direct connection", "no proxy or custom certificate needed")], 0, 0
    warnings = 0
    for line in resolved.summary():
        out.append(_line(OK, line))
    if not resolved.verify:
        warnings += 1
        out.append(
            _line(
                WARN,
                "certificate checks are off",
                "the connection is encrypted but unauthenticated; prefer [network] ca_bundle",
            )
        )
    return out, 0, warnings


def transcription_section(cfg: Config, key: str) -> Section:
    out = ["", "Transcription"]
    problems = warnings = 0
    if transcribe.using_local(cfg):
        url = cfg.data.get("local", {}).get("base_url", "")
        out.append(_line(OK, "local", f"{url} — audio never leaves this machine"))
        reachable, why = _probe_local(url)
        if reachable:
            out.append(_line(OK, "server reachable"))
        else:
            problems += 1
            out.append(_line(BAD, "server unreachable", why))
    elif key or network.using_managed_relay(cfg):
        out.append(_line(OK, "OpenAI", "audio is uploaded to api.openai.com"))
        try:
            client = transcribe.get_client(cfg)
            available = transcribe.list_available_models(client)
            models = transcribe.filter_transcription_models(available)
            chosen = transcribe.choose_model(
                available, cfg.openai.get("model"), list(cfg.openai.get("fallback_models", []))
            )
            endpoint = "managed relay" if network.using_managed_relay(cfg) else "api.openai.com"
            out.append(_line(OK, f"{endpoint} reachable", f"will use {chosen}"))
            out.append(_line(OK, f"{len(models)} transcription models visible"))
        except Exception as exc:  # noqa: BLE001
            problems += 1
            out.append(_line(BAD, "could not reach the API", str(exc)[:120]))
            out.append(_line(BAD, "next step", network.diagnose(exc, cfg)))
    else:
        warnings += 1
        out.append(_line(WARN, "skipped", "no API key to check with"))
    return out, problems, warnings


def profiles_section(cfg: Config) -> Section:
    out = ["", "Profiles"]
    problems = 0
    for name in sorted(list_profiles()):
        try:
            p = resolve_profile(cfg, name)
            marker = " (default)" if name == cfg.general.get("profile") else ""
            out.append(_line(OK, f"{name}{marker}", f"{len(p.keywords)} keywords"))
        except Exception as exc:  # noqa: BLE001
            problems += 1
            out.append(_line(BAD, name, str(exc)[:80]))
    return out, problems, 0


def correction_section(cfg: Config, has_spell_checker: bool, no_checker_detail: str) -> Section:
    out = ["", "Vocabulary correction"]
    warnings = 0
    learned = correct.load_aliases(include_defaults=False)
    shipped = correct.default_aliases() if cfg.data["correct"].get("default_aliases", True) else {}
    out.append(_line(OK, f"{len(learned)} learned, {len(shipped)} built-in correction(s)"))
    if not has_spell_checker:
        warnings += 1
        out.append(_line(WARN, "no spell checker", no_checker_detail))
    return out, 0, warnings


def footer() -> list[str]:
    return [
        "",
        f"Config: {config_path()}" + ("" if config_path().exists() else "  (using defaults)"),
    ]


def report(out: list[str], problems: int, warnings: int) -> int:
    """Print the report and return doctor's exit code."""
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
