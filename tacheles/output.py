"""Getting the transcript into the application you were typing in.

This is the genuinely hard part on Wayland, because a Wayland compositor deliberately refuses to
let an arbitrary client synthesise input into another client's window.

The strategy, in order of preference:

1. **Clipboard** (always done, zero setup, cannot fail). ``wl-copy`` puts the text on the
   clipboard; you press Ctrl+V. This is the default because it works the moment tacheles is
   installed, with no permissions, no daemon and no keyboard-layout hazards.
2. **Clipboard + a synthesised paste chord** (``paste`` mode). Needs an injector — on GNOME this
   means ydotool, which writes to /dev/uinput and therefore needs one-time setup. Only the two
   modifier keys of the chord travel through the keyboard, so the *text* is still layout-safe.
3. **Direct typing** (``type`` mode). Deliberately NOT the default: ydotool emits raw US keycodes
   and ignores the active XKB layout, so on a de/ru layout every character comes out wrong. Only
   sensible on a US-only setup, and `tacheles doctor` warns when that is not the case.

Because the clipboard is written first in every mode, a failed injection degrades to "press
Ctrl+V yourself" rather than losing the transcript.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Protocol

from . import host
from .config import Config, runtime_dir

# Linux evdev key codes (from linux/input-event-codes.h), for building ydotool chords.
EVDEV = {
    "ctrl": 29,
    "control": 29,
    "leftctrl": 29,
    "rightctrl": 97,
    "shift": 42,
    "leftshift": 42,
    "rightshift": 54,
    "alt": 56,
    "leftalt": 56,
    "rightalt": 100,
    "super": 125,
    "meta": 125,
    "win": 125,
    "insert": 110,
    "v": 47,
    "c": 46,
    "x": 45,
    "a": 30,
    "enter": 28,
    "return": 28,
    "tab": 15,
    "space": 57,
    "escape": 1,
}


# Window classes whose paste chord is Ctrl+Shift+V rather than Ctrl+V. Terminals took
# Ctrl+V for the literal-next-character reading long before it meant paste anywhere else.
TERMINAL_WM_CLASSES = frozenset(
    {
        "gnome-terminal-server",
        "org.gnome.terminal",
        "org.gnome.ptyxis",
        "ptyxis",
        "kitty",
        "foot",
        "footclient",
        "alacritty",
        "com.mitchellh.ghostty",
        "ghostty",
        "konsole",
        "terminator",
        "tilix",
        "xterm",
        "uxterm",
        "urxvt",
        "rxvt",
        "org.wezfurlong.wezterm",
        "wezterm",
        "dev.warp.warp",
        "warp",
        "st-256color",
        "hyper",
        "contour",
        "blackbox",
        "org.gnome.console",
        "kgx",
        "tabby",
        "wave",
    }
)


class OutputError(RuntimeError):
    pass


@dataclass(frozen=True)
class DeliveryResult:
    mode: str  # clipboard | paste | type
    injected: bool  # did we actually put it in the focused window?
    detail: str  # human-readable explanation, shown by `tacheles doctor` and on failure


# --------------------------------------------------------------------------- focus target


def focus_target() -> tuple[str, str] | None:
    """The window that had focus when recording started, as (wm_class, title).

    Written by the GNOME extension, because Wayland gives an ordinary process no way to ask.
    Returns None when the extension is not installed, which simply means the configured
    default chord is used.
    """
    p = runtime_dir() / "focus.json"
    try:
        d = json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    wm = str(d.get("wm_class") or "").strip()
    if not wm:
        return None
    return wm, str(d.get("title") or "")


def is_terminal(wm_class: str, extra: tuple[str, ...] = ()) -> bool:
    low = wm_class.lower()
    if low in TERMINAL_WM_CLASSES or low in {e.lower() for e in extra}:
        return True
    # Catch variants like "org.gnome.Ptyxis.Devel" and "kitty-wrapped".
    return any(low.startswith(t) or t in low for t in ("terminal", "term", "ptyxis", "kitty"))


def choose_chord(cfg: Config) -> tuple[str, str]:
    """Pick the paste chord for the app being pasted into, and say why."""
    default = cfg.output.get("paste_chord", "ctrl+v")
    terminal = cfg.output.get("terminal_paste_chord", "ctrl+shift+v")
    extra = tuple(cfg.output.get("terminal_wm_classes", []) or ())

    target = focus_target()
    if target is None:
        return default, "no focus information (install the GNOME extension for this)"
    wm, _title = target
    if is_terminal(wm, extra):
        return terminal, f"{wm} is a terminal"
    return default, f"{wm} is not a terminal"


# --------------------------------------------------------------------------- clipboard


def _wayland() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY"))


def clipboard_tool() -> list[str] | None:
    if _wayland() and shutil.which("wl-copy"):
        return ["wl-copy"]
    if shutil.which("xclip"):
        return ["xclip", "-selection", "clipboard"]
    if shutil.which("xsel"):
        return ["xsel", "--clipboard", "--input"]
    return None


def copy_to_clipboard(text: str, primary: bool = False, timeout: float = 5.0) -> bool:
    """Write text to the clipboard, and do not return until it is actually there.

    wl-copy forks an internal server to hold the selection, but its *parent* exits only once the
    selection has been claimed, so waiting on the parent is the correct synchronisation point.

    Not waiting caused a real and nasty bug: `deliver()` returned immediately, the "copied"
    notification fired, and a fast Ctrl+V pasted the PREVIOUS transcript because the new one had
    not landed yet. Silently pasting stale text is far worse than waiting a few milliseconds.
    """
    if (clipboard := host.module("clipboard")) is not None:
        # Neither Windows nor macOS has a PRIMARY selection to fill alongside the clipboard.
        return True if primary else clipboard.set_text(text)
    base = clipboard_tool()
    if not base:
        return False
    cmd = list(base)
    if primary:
        if cmd[0] == "wl-copy":
            cmd.append("--primary")
        elif cmd[0] == "xclip":
            cmd = ["xclip", "-selection", "primary"]
        else:
            cmd = ["xsel", "--primary", "--input"]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        proc.stdin.write(text.encode("utf-8"))
        proc.stdin.close()
        # xclip and xsel keep the parent alive to serve the selection, so a wait would hang;
        # only wl-copy's parent is expected to exit.
        if cmd[0] == "wl-copy":
            return proc.wait(timeout=timeout) == 0
    except subprocess.TimeoutExpired:
        return False
    except (OSError, subprocess.SubprocessError, BrokenPipeError):
        return False
    return True


def clipboard_contains(text: str, timeout: float = 2.0) -> bool:
    """Read the clipboard back and confirm it holds `text`.

    The belt to the braces above: the only way to be certain the transcript is really there
    before telling the user it is.
    """
    if (clipboard := host.module("clipboard")) is not None:
        got = clipboard.get_text()
        return got is not None and got.rstrip("\n") == text.rstrip("\n")
    tool = (
        ["wl-paste", "--no-newline"]
        if shutil.which("wl-paste")
        else (["xclip", "-selection", "clipboard", "-o"] if shutil.which("xclip") else None)
    )
    if tool is None:
        return True  # cannot check; do not claim failure
    try:
        r = subprocess.run(tool, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return True
    return r.stdout.decode("utf-8", "replace").rstrip("\n") == text.rstrip("\n")


# --------------------------------------------------------------------------- injectors


class Injector(Protocol):
    name: str

    def available(self) -> tuple[bool, str]: ...
    def key_chord(self, chord: str) -> bool: ...
    def type_text(self, text: str, delay_ms: int) -> bool: ...


def _parse_chord(chord: str) -> list[int] | None:
    codes = []
    for part in chord.lower().replace(" ", "").split("+"):
        code = EVDEV.get(part)
        if code is None:
            return None
        codes.append(code)
    return codes or None


class YdotoolInjector:
    """uinput-based injection. The only route that works in native Wayland windows on GNOME."""

    name = "ydotool"

    def available(self) -> tuple[bool, str]:
        if not shutil.which("ydotool"):
            return False, "ydotool is not installed (dnf install ydotool)"
        sock = os.environ.get("YDOTOOL_SOCKET", f"/run/user/{os.getuid()}/.ydotool_socket")
        if not os.path.exists(sock) and not os.path.exists("/tmp/.ydotool_socket"):
            return False, "ydotoold is not running (systemctl --user start ydotoold)"
        return True, f"ready (socket {sock})"

    def _run(self, args: list[str]) -> bool:
        try:
            r = subprocess.run(["ydotool", *args], capture_output=True, timeout=15, check=False)
        except (OSError, subprocess.SubprocessError):
            return False
        return r.returncode == 0

    def key_chord(self, chord: str) -> bool:
        codes = _parse_chord(chord)
        if not codes:
            return False
        # press in order, release in reverse
        seq = [f"{c}:1" for c in codes] + [f"{c}:0" for c in reversed(codes)]
        return self._run(["key", *seq])

    def type_text(self, text: str, delay_ms: int = 4) -> bool:
        return self._run(["type", "--key-delay", str(max(0, delay_ms)), "--", text])


class WtypeInjector:
    """zwp_virtual_keyboard_v1. Works on wlroots compositors; Mutter does not implement it."""

    name = "wtype"

    def available(self) -> tuple[bool, str]:
        if not shutil.which("wtype"):
            return False, "wtype is not installed"
        if not _wayland():
            return False, "not a Wayland session"
        # wtype exits non-zero with this message when the compositor lacks the protocol.
        try:
            r = subprocess.run(["wtype", ""], capture_output=True, timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            return False, "wtype could not be run"
        err = r.stderr.decode("utf-8", "replace")
        if "virtual keyboard protocol" in err or r.returncode != 0:
            return False, "compositor does not support the virtual-keyboard protocol (GNOME/Mutter)"
        return True, "ready"

    def key_chord(self, chord: str) -> bool:
        parts = chord.lower().split("+")
        mods, key = parts[:-1], parts[-1]
        args: list[str] = []
        for m in mods:
            args += ["-M", m]
        args += ["-k", key]
        for m in reversed(mods):
            args += ["-m", m]
        try:
            return subprocess.run(["wtype", *args], timeout=10, check=False).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def type_text(self, text: str, delay_ms: int = 4) -> bool:
        try:
            return (
                subprocess.run(
                    ["wtype", "-d", str(delay_ms), "--", text], timeout=60, check=False
                ).returncode
                == 0
            )
        except (OSError, subprocess.SubprocessError):
            return False


class XdotoolInjector:
    """XTEST. Under Wayland this only reaches Xwayland clients, so it is the last resort."""

    name = "xdotool"

    def available(self) -> tuple[bool, str]:
        if not shutil.which("xdotool"):
            return False, "xdotool is not installed"
        if not os.environ.get("DISPLAY"):
            return False, "no X display"
        if _wayland():
            return True, "X11/XTEST — only reaches Xwayland windows, not native Wayland ones"
        return True, "ready"

    def key_chord(self, chord: str) -> bool:
        try:
            return (
                subprocess.run(
                    ["xdotool", "key", "--clearmodifiers", chord.replace("+", "+")],
                    timeout=10,
                    check=False,
                ).returncode
                == 0
            )
        except (OSError, subprocess.SubprocessError):
            return False

    def type_text(self, text: str, delay_ms: int = 4) -> bool:
        try:
            return (
                subprocess.run(
                    ["xdotool", "type", "--clearmodifiers", "--delay", str(delay_ms), "--", text],
                    timeout=60,
                    check=False,
                ).returncode
                == 0
            )
        except (OSError, subprocess.SubprocessError):
            return False


INJECTORS: tuple[type, ...] = (YdotoolInjector, WtypeInjector, XdotoolInjector)


def detect_injector() -> tuple[Injector | None, list[tuple[str, str]]]:
    """Return the first usable injector plus the reasons the others were rejected."""
    reasons: list[tuple[str, str]] = []
    chosen: Injector | None = None
    for cls in INJECTORS:
        inj = cls()
        ok, why = inj.available()
        reasons.append((inj.name, ("ok: " if ok else "unavailable: ") + why))
        if ok and chosen is None:
            chosen = inj
    return chosen, reasons


# --------------------------------------------------------------------------- layout safety


def active_layouts() -> list[str]:
    """XKB layouts configured in GNOME. More than one makes raw-keycode typing unsafe."""
    try:
        r = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.input-sources", "sources"],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    raw = r.stdout.decode("utf-8", "replace")
    import re

    return re.findall(r"'xkb',\s*'([^']+)'", raw)


def typing_is_layout_safe() -> tuple[bool, str]:
    layouts = active_layouts()
    if not layouts:
        return True, "could not determine layout; assuming US"
    non_us = [x for x in layouts if not x.startswith("us")]
    if not non_us:
        return True, f"single US layout ({', '.join(layouts)})"
    return False, (
        f"layouts {', '.join(layouts)} are configured; ydotool types raw US keycodes and would "
        "mangle text unless the US layout is active"
    )


# --------------------------------------------------------------------------- delivery


def deliver(text: str, cfg: Config) -> DeliveryResult:
    """Put `text` where the user wants it, degrading gracefully.

    The clipboard is always written first so that no failure below can lose the transcript.
    On Windows, windows/clipboard.py does the same job with the Win32 API and SendInput; on
    macOS, macos/clipboard.py with pbcopy and a synthesised Cmd+V.
    """
    if (clipboard := host.module("clipboard")) is not None:
        return clipboard.deliver(text, cfg)
    if cfg.output.get("trailing_space", True) and text and not text.endswith((" ", "\n")):
        text = text + " "

    copied = copy_to_clipboard(text)
    copy_to_clipboard(text, primary=True)
    if not copied:
        return DeliveryResult(
            "none", False, "No clipboard tool found — install wl-clipboard (wl-copy)."
        )
    # Read it back before claiming success. Telling the user "copied" while the clipboard still
    # holds the previous transcript is the worst failure this tool has: it does not look like a
    # failure, it looks like the tool transcribed the wrong thing.
    if not clipboard_contains(text):
        return DeliveryResult(
            "none",
            False,
            "The clipboard did not accept the transcript — recover it with `tacheles last -c`.",
        )

    mode = cfg.general.get("output_mode", "auto")
    if mode == "clipboard":
        return DeliveryResult("clipboard", False, "copied to clipboard; press Ctrl+V")

    injector, reasons = detect_injector()
    if injector is None:
        detail = "; ".join(f"{n}: {w}" for n, w in reasons)
        return DeliveryResult(
            "clipboard", False, f"copied to clipboard (no injector available — {detail})"
        )

    if mode == "type":
        safe, why = typing_is_layout_safe()
        if not safe:
            return DeliveryResult(
                "clipboard", False, f"refused to type: {why}. Text is on the clipboard."
            )
        if injector.type_text(text, int(cfg.output.get("type_delay_ms", 4))):
            return DeliveryResult("type", True, f"typed with {injector.name}")
        return DeliveryResult(
            "clipboard", False, f"{injector.name} typing failed; text is on the clipboard"
        )

    # auto / paste
    chord = cfg.output.get("paste_chord", "ctrl+v")
    if injector.key_chord(chord):
        return DeliveryResult("paste", True, f"pasted with {injector.name} ({chord})")
    return DeliveryResult(
        "clipboard", False, f"{injector.name} could not send {chord}; text is on the clipboard"
    )
