"""Configuration, vocabulary profiles and XDG paths.

Config is TOML, read from ``$XDG_CONFIG_HOME/tacheles/config.toml`` and deep-merged over DEFAULTS,
so a user file only needs the keys it actually overrides and new keys in future versions pick up
sane defaults without migration.

Profiles are separate TOML files that carry the language, the free-form ``prompt`` and the
``keywords`` list handed to the transcription API. A profile may ``inherits`` another, which
concatenates keyword lists — that is how ``projects`` extends ``coding``.
"""

from __future__ import annotations

import copy
import os
import re
import stat
import tempfile
import tomllib
from dataclasses import dataclass, field
from itertools import takewhile
from pathlib import Path
from typing import Any

from . import macos, windows

APP = "tacheles"

DEFAULTS: dict[str, Any] = {
    "general": {
        "profile": "general",
        "output_mode": "auto",  # auto | clipboard | paste | type
        "history": True,
    },
    "openai": {
        "model": "gpt-transcribe",
        # Tried in order if the preferred model is not available to this key.
        "fallback_models": ["gpt-4o-transcribe", "gpt-4o-mini-transcribe", "whisper-1"],
        "language": "",  # empty means auto-detect
        "timeout": 120.0,
        "max_retries": 3,
        "temperature": 0.0,
        "base_url": "",
        # Fetch the key from a secret manager instead of storing it. The command runs through
        # your shell and its stdout is the key. Examples:
        #   bws:        bws secret get <secret-id> -o json | jq -r .value
        #   pass:       pass show openai/api-key
        #   1Password:  op read op://Private/OpenAI/credential
        #   gopass:     gopass show -o openai/api-key
        "api_key_command": "",
    },
    "transcription": {
        # "openai" sends audio to api.openai.com. "local" sends it to a server on your own
        # machine that speaks the same API — mlx-audio, faster-whisper-server,
        # Speaches and LocalAI all do. Nothing else in tacheles changes: the vocabulary and
        # correction layers work identically either way.
        "backend": "openai",
    },
    "network": {
        # Almost every machine needs nothing here.
        #
        # proxy: the HTTP proxy this network requires, e.g. "http://proxy.company.com:8080".
        # Set it here rather than exporting HTTPS_PROXY: the background app is started by the
        # Startup shortcut or a LaunchAgent, which do not inherit a shell's environment, so a
        # variable that makes `tacheles setup` work would leave every hotkey press failing.
        # HTTPS_PROXY is still honoured when this is empty.
        "proxy": "",
        # ca_bundle: the root certificate of a proxy that inspects HTTPS. Without it every
        # request fails with a certificate error. Your IT department can tell you the path; it is
        # usually already installed on the machine.
        "ca_bundle": "",
        # Last resort, and a bad one: it makes the connection unauthenticated. Prefer ca_bundle.
        "verify_tls": True,
        # "byok" uses the caller's OpenAI key. "managed" uses the relay owner's key.
        "relay_mode": "byok",
        # The self-hosted relay's X-Relay-Token. TACHELES_RELAY_TOKEN overrides it.
        "relay_token": "",
    },
    "local": {
        # Where your local transcription server listens. whisper.cpp's `whisper-server`
        # defaults to :8080, faster-whisper-server and Speaches to :8000.
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "",  # an unset local model inherits [openai] model for older configs
        "model_source": "auto",  # auto | huggingface | modelscope for local install
        # Most local servers ignore auth entirely, but the OpenAI SDK insists on something.
        "api_key": "local",
        "timeout": 300.0,
    },
    "audio": {
        "backend": "auto",  # auto | pw-record | parecord | arecord
        "rate": 16000,
        "channels": 1,
        # "builtin" records from the laptop's own microphone; "default" follows the system
        # default; anything else is a PipeWire node name (see `tacheles mics`). The default is
        # deliberately NOT the system default: connecting Bluetooth earbuds moves that to a
        # headset mic which returns silence while the earbuds are playing audio over A2DP.
        "source": "builtin",
        # Whether a device that produces no signal is abandoned for the next candidate.
        "fallback": True,
        # An ALSA capture node emits zeros for ~190 ms before real audio; announcing "recording"
        # earlier clips the first word.
        "warmup_ms": 250,
        # How long a candidate device gets to produce a non-zero sample before it is judged dead.
        "liveness_ms": 400,
        # Cost/runaway safety: a forgotten recording is stopped automatically.
        "max_seconds": 300,
        # What to do when max_seconds is hit: "transcribe" keeps the audio captured so far,
        # "discard" throws it away without spending anything.
        "max_seconds_action": "transcribe",
        # Every recording is saved to ~/.local/share/tacheles/recordings, failed ones included, and
        # `tacheles retry` transcribes one again. Recordings older than this many days are deleted;
        # 0 keeps them forever.
        "keep_days": 14,
        # Amplify a quiet take (a low input volume) before uploading it. The saved file is unchanged.
        "boost_quiet": True,
        "encode": "auto",  # auto | wav | opus
        "opus_bitrate": 32,
        "silence_rms": 30,
    },
    "notify": {
        "enabled": True,
        "sound": True,
        "show_text": True,
        # freedesktop sound-theme event ids; `tacheles sounds` previews them.
        # Empty string disables that individual cue.
        "sound_start": "message-new-instant",
        "sound_done": "complete",
        "sound_error": "dialog-error",
        "sound_cancel": "device-removed",
    },
    "output": {
        "paste_chord": "ctrl+v",
        "terminal_paste_chord": "ctrl+shift+v",
        # Extra window classes to treat as terminals, if yours is not recognised.
        # `tacheles paste-target` shows what the focused window reports.
        "terminal_wm_classes": [],
        "trailing_space": True,
        "type_delay_ms": 4,
        "restore_clipboard": False,
    },
    "correct": {
        # Post-transcription correction against the profile vocabulary.
        "enabled": True,
        # Apply high-confidence fixes to words that are not real English (Dockploy -> Dokploy).
        "auto_apply": True,
        # Collect lower-confidence fixes that collide with real English words for `review`.
        "suggest": True,
        # Corrections shipped with tacheles for manglings that no vocabulary hint fixes
        # ("P and PM" for pnpm). Your own learned aliases always take precedence.
        "default_aliases": True,
    },
    "postprocess": {
        "enabled": False,
        "model": "gpt-4o-mini",
        "instructions": "",
    },
}

# Merged over DEFAULTS on Windows only. Linux binds its hotkeys through GNOME (`tacheles
# install-hotkeys`) and never reads [hotkeys].
WINDOWS_DEFAULTS: dict[str, Any] = {
    "hotkeys": {
        # Listened for by `tacheles run`: ctrl, alt, shift or win, then one key. Press once to
        # record and again to transcribe, as on Linux. Any name other than toggle and cancel
        # dictates with the profile of that name; an empty string switches one off.
        "toggle": "ctrl+alt+space",
        "coding": "ctrl+alt+c",
        "cancel": "ctrl+alt+esc",
    },
    "output": {
        # Pasting goes through the clipboard, and the transcript is left there afterwards so it
        # can be pasted again by hand. Set restore_clipboard = true to have whatever was on the
        # clipboard before put back instead — it is only ever restored once something has taken
        # the transcript, never while the transcript is still the only copy.
        "restore_clipboard": False,
        "restore_delay_ms": 1000,
    },
}


# Merged over DEFAULTS on macOS only.
MACOS_DEFAULTS: dict[str, Any] = {
    "hotkeys": {
        # Listened for by `tacheles run`: ctrl, option, shift or cmd, then one key.
        #
        # Not ctrl+alt+space, which is Windows' default: on macOS Ctrl+Option+Space already
        # switches to the next input source, Ctrl+Space to the previous one, Cmd+Space is
        # Spotlight and Ctrl+Cmd+Space opens Emoji & Symbols. A global hook swallows the key it
        # matches, so binding one of those would break it system-wide.
        "toggle": "ctrl+shift+space",
        "coding": "ctrl+alt+c",
        "cancel": "ctrl+alt+esc",
    },
    "output": {
        # As on Windows: the transcript stays on the clipboard so it can be pasted again by hand.
        "restore_clipboard": False,
        "restore_delay_ms": 1000,
        # Cmd+V, not Ctrl+V. Kept under its own name so a config shared between a Mac and a PC
        # (a dotfiles repo, say) does not have to choose one paste chord for both.
        "paste_chord_macos": "cmd+v",
    },
}

# --------------------------------------------------------------------------- XDG paths


def secure_dir(path: Path) -> Path:
    """Create a directory only the user can read, and tighten it if it already exists.

    Everything tacheles stores is private: transcripts of whatever was dictated, a vocabulary
    that may name real people, and possibly the API key. A default-umask 0755 directory leaks
    all of that to every other account on the machine.
    """
    path.mkdir(parents=True, exist_ok=True)
    try:
        if stat.S_IMODE(path.stat().st_mode) != 0o700:
            path.chmod(0o700)
    except OSError:
        pass
    return path


def write_private(path: Path, text: str) -> Path:
    """Write a file that is 0600 from the instant it exists.

    Writing then chmod-ing leaves a window in which the contents are world-readable — which for
    an API key is a real leak, not a theoretical one. os.open with the mode set avoids it.
    """
    secure_dir(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:  # fdopen takes ownership of fd
        fh.write(text)
    # O_CREAT does not change the mode of a file that already exists, so enforce it.
    try:
        if stat.S_IMODE(path.stat().st_mode) != 0o600:
            path.chmod(0o600)
    except OSError:
        pass
    return path


def _xdg(env: str, default: Path, windows_env: str | None = None) -> Path:
    raw = os.environ.get(env)
    if raw:
        return Path(raw)
    if windows_env and windows.ACTIVE:
        return _windows_folder(windows_env)
    return default


def _windows_folder(env: str) -> Path:
    """%APPDATA% (roams with the profile: settings) or %LOCALAPPDATA% (this machine: data)."""
    raw = os.environ.get(env)
    if raw:
        return Path(raw)
    return Path.home() / "AppData" / ("Roaming" if env == "APPDATA" else "Local")


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", Path.home() / ".config", "APPDATA") / APP


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", Path.home() / ".local/share", "LOCALAPPDATA") / APP


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", Path.home() / ".local/state", "LOCALAPPDATA") / APP


def runtime_dir() -> Path:
    """Short-lived per-session files: state, pid, socket, the in-flight WAV.

    Falls back to a private directory under /tmp when XDG_RUNTIME_DIR is unset (ssh, cron). On
    Windows it is the user's own %TEMP%, which no other account can read.
    """
    raw = os.environ.get("XDG_RUNTIME_DIR")
    if raw:
        base = Path(raw)
    elif windows.ACTIVE:
        base = Path(tempfile.gettempdir())
    else:
        base = Path(f"/tmp/{APP}-{os.getuid()}")
    return secure_dir(base / APP)


def config_path() -> Path:
    return config_dir() / "config.toml"


def user_profile_dir() -> Path:
    return config_dir() / "profiles"


def bundled_profile_dir() -> Path:
    """Profiles shipped inside the package (installed alongside the module)."""
    return Path(__file__).resolve().parent / "profiles"


# --------------------------------------------------------------------------- config


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


if windows.ACTIVE:
    DEFAULTS = _deep_merge(DEFAULTS, WINDOWS_DEFAULTS)
elif macos.ACTIVE:
    DEFAULTS = _deep_merge(DEFAULTS, MACOS_DEFAULTS)


class ConfigError(RuntimeError):
    pass


@dataclass
class Config:
    data: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULTS))
    source_path: Path | None = None

    def __getitem__(self, section: str) -> dict[str, Any]:
        return self.data[section]

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.data.get(section, {}).get(key, default)

    # Convenience accessors used all over the codebase.
    @property
    def general(self) -> dict[str, Any]:
        return self.data["general"]

    @property
    def openai(self) -> dict[str, Any]:
        return self.data["openai"]

    @property
    def audio(self) -> dict[str, Any]:
        return self.data["audio"]

    @property
    def notify(self) -> dict[str, Any]:
        return self.data["notify"]

    @property
    def output(self) -> dict[str, Any]:
        return self.data["output"]

    @property
    def postprocess(self) -> dict[str, Any]:
        return self.data["postprocess"]


def load_config(path: Path | None = None) -> Config:
    p = path or config_path()
    if not p.exists():
        return Config(copy.deepcopy(DEFAULTS), None)
    try:
        user = tomllib.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Could not read config {p}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(_unparseable(p, exc)) from exc
    return Config(_deep_merge(DEFAULTS, user), p)


def _unparseable(path: Path, exc: tomllib.TOMLDecodeError) -> str:
    """Say what is wrong, show the line, and give the fix.

    A config that does not parse takes down every command, `doctor` included, so there is no later
    place to explain it and this message is the only thing the user gets. It already named the file
    and the line number; what it did not do was show the line or say what to do with it, which for
    the usual cause is one specific edit.
    """
    import re as _re

    report = f"Could not read config {path}: {exc}"
    number = getattr(exc, "lineno", None)
    if not isinstance(number, int):
        match = _re.search(r"at line (\d+)", str(exc))
        number = int(match.group(1)) if match else None
    if number is None:
        return report
    try:
        line = path.read_text(encoding="utf-8").splitlines()[number - 1]
    except (OSError, IndexError):
        return report
    report += f"\n\n  line {number}: {line.strip()}"

    # The overwhelmingly likely cause, and the one tacheles itself used to write: a Windows path in
    # a double-quoted string, where every backslash is read as the start of an escape.
    key, _, value = line.partition("=")
    raw = value.strip()
    if "\\" in raw and raw.startswith('"') and raw.endswith('"'):
        literal = raw[1:-1]
        if "'" not in literal:
            report += (
                "\n\n  A backslash starts an escape inside double quotes. Use single quotes, which"
                " take the text exactly as written:"
                f"\n    {key.strip()} = '{literal}'"
            )
    return report


# --------------------------------------------------------------------------- profiles


@dataclass(frozen=True)
class Profile:
    name: str
    description: str = ""
    language: str = ""
    # gpt-transcribe accepts a `languages` array; listing the languages you actually mix
    # measurably improves rare-word accuracy (6/6 vs 5/6 German legal terms in testing).
    languages: tuple[str, ...] = ()
    prompt: str = ""
    keywords: tuple[str, ...] = ()
    postprocess: dict[str, Any] = field(default_factory=dict)
    path: Path | None = None


def profile_search_paths() -> list[Path]:
    """User profiles shadow bundled ones of the same name."""
    return [user_profile_dir(), bundled_profile_dir()]


def list_profiles() -> dict[str, Path]:
    found: dict[str, Path] = {}
    # Iterate lowest-priority first so user profiles overwrite bundled entries.
    for d in reversed(profile_search_paths()):
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.toml")):
            found[f.stem] = f
    return found


def _read_profile_file(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Could not read profile {path}: {exc}") from exc


def load_profile(name: str, _seen: frozenset[str] = frozenset()) -> Profile:
    """Load a profile, resolving ``inherits`` chains and merging keyword lists."""
    if name in _seen:
        raise ConfigError(f"Profile inheritance cycle involving {name!r}")
    profiles = list_profiles()
    if name not in profiles:
        known = ", ".join(sorted(profiles)) or "none found"
        raise ConfigError(f"Unknown profile {name!r}. Available: {known}")

    path = profiles[name]
    raw = _read_profile_file(path)

    parent_kw: tuple[str, ...] = ()
    parent_prompt = ""
    parent_langs: tuple[str, ...] = ()
    if parent_name := raw.get("inherits"):
        parent = load_profile(str(parent_name), _seen | {name})
        parent_kw = parent.keywords
        parent_prompt = parent.prompt
        parent_langs = parent.languages

    own_kw = [str(k) for k in raw.get("keywords", [])]
    # Parent keywords first, de-duplicated, order preserved.
    merged: list[str] = []
    for k in [*parent_kw, *own_kw]:
        if k not in merged:
            merged.append(k)

    return Profile(
        name=str(raw.get("name", name)),
        description=str(raw.get("description", "")),
        language=str(raw.get("language", "")),
        languages=tuple(str(x) for x in (raw.get("languages") or ())) or parent_langs,
        prompt=str(raw.get("prompt", "") or parent_prompt).strip(),
        keywords=tuple(merged),
        postprocess=dict(raw.get("postprocess", {})),
        path=path,
    )


def resolve_profile(cfg: Config, override: str | None = None) -> Profile:
    """Pick the profile named on the command line, else the configured default.

    Falls back to an empty in-memory profile rather than failing a dictation outright.
    """
    name = override or cfg.general.get("profile") or "general"
    try:
        return load_profile(name)
    except ConfigError:
        if override:
            raise
        return Profile(name="(none)")


def render_toml_value(value) -> str:
    """Render one value as TOML text.

    Written out because the obvious `f'"{value}"'` destroys the config file on Windows. In a TOML
    basic string a backslash begins an escape, so a certificate path from an IT department --
    `C:\\Users\\erik\\certs\\corp-root.pem`, the exact thing `[network] ca_bundle` exists for -- produced
    a file that no longer parsed at all. Not merely the new setting: the whole file, so the API
    key's location, the hotkeys and every profile stopped loading too, after a command that printed
    success.

    A literal string is used where the value allows it, which is the idiomatic TOML form for a
    Windows path and leaves the file readable to whoever opens it next. Otherwise a basic string
    with everything escaped.
    """
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list):
        return "[" + ", ".join(render_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        entries = [f"{_toml_key(key)} = {render_toml_value(item)}" for key, item in value.items()]
        return "{" + ", ".join(entries) + "}"
    if not isinstance(value, str):
        return str(value)
    # A literal string takes no escapes at all, so it can hold a path verbatim -- but it cannot
    # contain a single quote, and TOML forbids control characters in either kind of string.
    if "\\" in value and "'" not in value and not any(ch < " " or ch == "\x7f" for ch in value):
        return f"'{value}'"
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    escaped = "".join(ch if ch >= " " and ch != "\x7f" else f"\\u{ord(ch):04X}" for ch in escaped)
    return f'"{escaped}"'


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else render_toml_value(key)


def _render_toml(data: dict[str, Any], original: str) -> str:
    """Serialize parsed TOML values when the layout-preserving writer is unavailable."""
    root = []
    tables = []
    for key, value in data.items():
        name = _toml_key(key)
        if isinstance(value, dict):
            lines = [f"[{name}]"]
            lines.extend(f"{_toml_key(k)} = {render_toml_value(v)}" for k, v in value.items())
            tables.append("\n".join(lines))
        else:
            root.append(f"{name} = {render_toml_value(value)}")
    if root:
        tables.insert(0, "\n".join(root))
    header = "".join(
        takewhile(
            lambda line: not line.strip() or line.lstrip().startswith("#"),
            original.splitlines(keepends=True),
        )
    )
    if header and not header.endswith("\n"):
        header += "\n"
    return header + "\n\n".join(tables) + "\n"


def set_value(section: str, key: str, value, path: Path | None = None) -> Path:
    """Persist one setting into the user's config.toml, preserving the other settings."""
    return set_values({(section, key): value}, path)


def set_values(values: dict[tuple[str, str], Any], path: Path | None = None) -> Path:
    """Replace the config atomically, removing keys whose value is None."""
    try:
        import tomlkit
    except ImportError:
        tomlkit = None

    p = path or config_path()
    target = p.resolve() if p.is_symlink() else p
    try:
        original = target.read_text(encoding="utf-8") if target.exists() else ""
        doc = tomlkit.parse(original) if tomlkit else tomllib.loads(original)
        for (section, key), value in values.items():
            if value is None:
                if section in doc:
                    doc[section].pop(key, None)
                continue
            doc.setdefault(section, {})[key] = (
                tomlkit.value(render_toml_value(value)) if tomlkit else value
            )
        text = doc.as_string() if tomlkit else _render_toml(doc, original)
        tomllib.loads(text)
    except (OSError, ValueError, TypeError) as exc:
        raise ConfigError(f"Could not update TOML config {p}") from exc

    secure_dir(p.parent)
    if target.parent != p.parent:
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=target.parent)
    draft = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(draft, target)
    finally:
        draft.unlink(missing_ok=True)
    return p
