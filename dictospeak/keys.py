"""Installing and removing global hotkeys.

GNOME keeps custom shortcuts in a relocatable GSettings schema, one dconf path per shortcut,
with a separate list key naming the paths that are active. Two things make naive scripts
destructive, and both are handled here:

* The list must be **appended to**. Overwriting it silently deletes the user's existing
  shortcuts. We allocate the next free ``customN`` slot instead.
* ``<Super>space`` ships bound to ``switch-input-source``. Rather than leaving the user without a
  layout switcher, we move that binding to the Windows-style ``Shift+Alt`` chord and record the
  previous value so ``dictospeak uninstall-hotkeys`` can put it back exactly as it was.

Everything is idempotent: re-running updates the existing dictospeak entries rather than adding
duplicates.
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import config_dir

SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_SCHEMA = f"{SCHEMA}.custom-keybinding"
BASE_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"
WM_SCHEMA = "org.gnome.desktop.wm.keybindings"

# Where we remember what we changed, so uninstall can restore it.
BACKUP_NAME = "hotkey-backup.json"

# The chord we move GNOME's input-source switcher to (the familiar Windows combination).
INPUT_SWITCH_FORWARD = ["<Shift>Alt_L"]
INPUT_SWITCH_BACKWARD = ["<Alt>Shift_L"]


class HotkeyError(RuntimeError):
    pass


@dataclass(frozen=True)
class Binding:
    key: str  # stable identifier used in the shortcut name
    binding: str  # GNOME accelerator, e.g. "<Super>space"
    command: str  # absolute command line
    label: str  # what the user sees in Settings > Keyboard


def backup_path() -> Path:
    return config_dir() / BACKUP_NAME


# --------------------------------------------------------------------------- gsettings helpers


def _gsettings(*args: str) -> str:
    if not shutil.which("gsettings"):
        raise HotkeyError("gsettings not found — this installer only supports GNOME.")
    try:
        r = subprocess.run(["gsettings", *args], capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise HotkeyError(f"gsettings failed: {exc}") from exc
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip()
        raise HotkeyError(f"gsettings {' '.join(args)}: {err}")
    return r.stdout.decode("utf-8", "replace").strip()


def _get(schema: str, key: str, path: str | None = None) -> str:
    target = f"{schema}:{path}" if path else schema
    return _gsettings("get", target, key)


def _set(schema: str, key: str, value: str, path: str | None = None) -> None:
    target = f"{schema}:{path}" if path else schema
    _gsettings("set", target, key, value)


def _parse_gvariant_list(raw: str) -> list[str]:
    """Parse a GVariant string array like "['a', 'b']" (also handles the empty form @as [])."""
    return re.findall(r"'((?:[^'\\]|\\.)*)'", raw)


def _to_gvariant_list(items: list[str]) -> str:
    inner = ", ".join("'" + i.replace("\\", "\\\\").replace("'", "\\'") + "'" for i in items)
    return f"[{inner}]"


def is_gnome() -> bool:
    import os

    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
    return "gnome" in desktop and bool(shutil.which("gsettings"))


# --------------------------------------------------------------------------- slot management


def _existing_paths() -> list[str]:
    return _parse_gvariant_list(_get(SCHEMA, "custom-keybindings"))


def _slot_name(path: str) -> str:
    try:
        return _get(CUSTOM_SCHEMA, "name", path).strip("'")
    except HotkeyError:
        return ""


def _dictospeak_slots() -> dict[str, str]:
    """Map our binding key -> dconf path, for slots we previously created."""
    found: dict[str, str] = {}
    for path in _existing_paths():
        name = _slot_name(path)
        if name.startswith("dictospeak:"):
            found[name.split(":", 1)[1]] = path
    return found


def _next_free_path(taken: list[str]) -> str:
    used = {int(m.group(1)) for p in taken if (m := re.search(r"custom(\d+)/?$", p))}
    n = 0
    while n in used:
        n += 1
    return f"{BASE_PATH}/custom{n}/"


# --------------------------------------------------------------------------- install


def install(bindings: list[Binding], *, rebind_input_switch: bool = True) -> list[str]:
    """Install/update the given hotkeys. Returns human-readable notes about what changed."""
    if not is_gnome():
        raise HotkeyError(
            "Not a GNOME session. Bind these commands manually in your compositor config; "
            "see docs/HOTKEYS.md."
        )

    notes: list[str] = []
    backup: dict = {}
    if backup_path().exists():
        try:
            backup = json.loads(backup_path().read_text())
        except (OSError, json.JSONDecodeError):
            backup = {}

    # 1. Free the accelerators we want by moving GNOME's own bindings aside.
    if rebind_input_switch:
        wanted = {b.binding for b in bindings}
        for key, replacement in (
            ("switch-input-source", INPUT_SWITCH_FORWARD),
            ("switch-input-source-backward", INPUT_SWITCH_BACKWARD),
        ):
            current = _parse_gvariant_list(_get(WM_SCHEMA, key))
            if not any(c in wanted for c in current):
                continue
            backup.setdefault("wm", {}).setdefault(key, current)
            _set(WM_SCHEMA, key, _to_gvariant_list(replacement))
            notes.append(
                f"moved GNOME '{key}' from {', '.join(current)} to {', '.join(replacement)}"
            )

    # 2. Create or update one custom shortcut per binding.
    mine = _dictospeak_slots()
    paths = _existing_paths()
    for b in bindings:
        path = mine.get(b.key)
        if path is None:
            path = _next_free_path(paths)
            paths.append(path)
            notes.append(f"created slot {path.rstrip('/').split('/')[-1]} for {b.binding}")
        else:
            notes.append(f"updated {b.binding}")
        _set(CUSTOM_SCHEMA, "name", f"'dictospeak:{b.key}'", path)
        _set(CUSTOM_SCHEMA, "command", f"'{b.command}'", path)
        _set(CUSTOM_SCHEMA, "binding", f"'{b.binding}'", path)

    # 3. Register the (possibly extended) path list exactly once.
    backup.setdefault(
        "custom_keybindings_before", _parse_gvariant_list(_get(SCHEMA, "custom-keybindings"))
    )
    _set(SCHEMA, "custom-keybindings", _to_gvariant_list(paths))

    backup_path().parent.mkdir(parents=True, exist_ok=True)
    backup_path().write_text(json.dumps(backup, indent=2))
    return notes


def uninstall() -> list[str]:
    """Remove dictospeak shortcuts and restore anything we moved aside."""
    if not is_gnome():
        raise HotkeyError("Not a GNOME session.")
    notes: list[str] = []

    mine = _dictospeak_slots()
    if mine:
        remaining = [p for p in _existing_paths() if p not in set(mine.values())]
        _set(SCHEMA, "custom-keybindings", _to_gvariant_list(remaining))
        for key, path in mine.items():
            # Clear the relocated schema's keys so no orphan dconf data is left behind.
            for k in ("name", "command", "binding"):
                with contextlib.suppress(HotkeyError):
                    _gsettings("reset", f"{CUSTOM_SCHEMA}:{path}", k)
            notes.append(f"removed dictospeak:{key}")

    if backup_path().exists():
        try:
            backup = json.loads(backup_path().read_text())
        except (OSError, json.JSONDecodeError):
            backup = {}
        for key, value in (backup.get("wm") or {}).items():
            _set(WM_SCHEMA, key, _to_gvariant_list(value))
            notes.append(f"restored GNOME '{key}' to {', '.join(value)}")
        with contextlib.suppress(OSError):
            backup_path().unlink()
    return notes


def status() -> list[dict]:
    """What dictospeak shortcuts are currently registered."""
    out = []
    for key, path in _dictospeak_slots().items():
        out.append(
            {
                "key": key,
                "binding": _get(CUSTOM_SCHEMA, "binding", path).strip("'"),
                "command": _get(CUSTOM_SCHEMA, "command", path).strip("'"),
                "path": path,
            }
        )
    return out


def conflicts(accelerator: str) -> list[str]:
    """Find GNOME WM/media-key actions already claiming an accelerator."""
    hits: list[str] = []
    for schema in (WM_SCHEMA, SCHEMA):
        try:
            keys = _gsettings("list-keys", schema).split()
        except HotkeyError:
            continue
        for k in keys:
            try:
                raw = _get(schema, k)
            except HotkeyError:
                continue
            if not raw.startswith("["):
                continue
            if accelerator in _parse_gvariant_list(raw):
                hits.append(f"{schema} {k}")
    return hits
