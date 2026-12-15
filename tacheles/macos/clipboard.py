"""The clipboard, the paste chord and typing, on macOS.

Text goes through pbcopy and pbpaste rather than NSPasteboard. They ship with every macOS, speak
UTF-8, and need no framework binding — and the alternative, driving NSPasteboard through
objc_msgSend, is a lot of untested pointer juggling for the same result.

One honest consequence of that choice: a snapshot of the clipboard is its *text*. If what was on
it was an image, a file or styled text from Pages, tacheles cannot put that back after pasting,
and `restore_clipboard` is skipped rather than silently replacing it with nothing. The Windows
half, which goes through the Win32 API, does keep every plain-memory format.

Keys are synthesised with pynput, which uses CGEventPost underneath. Two macOS-specific
constraints:

* Synthesised events need Accessibility permission. Without it CGEventPost **succeeds** and the
  event is dropped on the floor — nothing raises and nothing reports a failure. So the permission
  is checked before the paste rather than inferred from it. Getting that wrong is not a cosmetic
  bug: delivery would report a successful paste, and the restore scheduled behind it would then
  take the transcript off the clipboard a second later, leaving it nowhere at all.
* The paste must not go out while the hotkey's own modifiers are still down. Cmd+V with Ctrl and
  Shift also held is not Cmd+V, and in most apps it is nothing at all.
"""

from __future__ import annotations

import contextlib
import ctypes
import subprocess
import threading
import time

# kCGEventFlagMaskControl, Alternate, Shift, Command: the bits a paste must not go out under.
_MODIFIER_MASK = 0x00040000 | 0x00080000 | 0x00020000 | 0x00100000
# kCGEventSourceStateCombinedSessionState.
_COMBINED_SESSION = 0

_CHORD_KEYS = {
    "cmd": "cmd",
    "command": "cmd",
    "super": "cmd",
    "meta": "cmd",
    "win": "cmd",
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "option": "alt",
    "opt": "alt",
    "shift": "shift",
}


# --------------------------------------------------------------------------- clipboard


def set_text(text: str) -> bool:
    """Put `text` on the clipboard. False if pbcopy could not be run."""
    try:
        done = subprocess.run(
            ["pbcopy"], input=text.encode("utf-8"), capture_output=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def get_text() -> str | None:
    """What is on the clipboard, or None when it holds no text at all."""
    try:
        done = subprocess.run(["pbpaste"], capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace")


def snapshot() -> str | None:
    """The clipboard's text, to put back after a paste; None when there is none to keep."""
    text = get_text()
    return text or None


def restore(saved: str) -> bool:
    return set_text(saved)


def can_open() -> bool:
    """Whether the clipboard can be reached at all, for `doctor`."""
    import shutil

    return bool(shutil.which("pbcopy") and shutil.which("pbpaste"))


# --------------------------------------------------------------------------- keyboard


def _core_graphics():
    with contextlib.suppress(Exception):
        return ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    return None


def modifiers_held() -> bool:
    """Whether any of Ctrl, Option, Shift or Cmd is physically down right now.

    Unknowable without CoreGraphics, and then the answer is False: refusing to paste forever on a
    machine that cannot be asked would be worse than pasting a moment too early.
    """
    cg = _core_graphics()
    if cg is None or not hasattr(cg, "CGEventSourceFlagsState"):
        return False
    with contextlib.suppress(Exception):
        cg.CGEventSourceFlagsState.argtypes = (ctypes.c_uint32,)
        cg.CGEventSourceFlagsState.restype = ctypes.c_uint64
        return bool(cg.CGEventSourceFlagsState(_COMBINED_SESSION) & _MODIFIER_MASK)
    return False


def wait_for_modifiers(timeout: float = 2.0) -> bool:
    """Wait until the hotkey's modifiers are released, so the paste chord arrives clean."""
    deadline = time.monotonic() + timeout
    while modifiers_held():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def _controller():
    from pynput import keyboard

    return keyboard, keyboard.Controller()


def can_synthesise_keys() -> tuple[bool, str]:
    """Whether a synthesised key event will actually be delivered, and why not if it will not.

    CGEventPost does not fail when Accessibility is denied; it posts the event and macOS discards
    it. The only way to know is to ask TCC beforehand.
    """
    from . import permissions

    perm = permissions.accessibility()
    if perm.ok:
        return True, ""
    if perm.status == permissions.UNKNOWN:
        # Cannot be asked. Keys may well work, but an unverifiable paste must not be reported as
        # a success, because the clipboard restore behind it would then destroy the transcript.
        return False, "whether keystrokes are allowed could not be checked"
    return False, f"Accessibility is {perm.status}: {perm.how_to_fix()}"


def send_chord(chord_text: str = "cmd+v") -> bool:
    """Press a chord such as "cmd+v". False when the keys could not be synthesised.

    Callers must not treat True as proof that the paste landed; see can_synthesise_keys.
    """
    parts = [p for p in str(chord_text).lower().replace(" ", "").split("+") if p]
    if not parts:
        return False
    *mods, key = parts
    try:
        keyboard, controller = _controller()
    except Exception:  # noqa: BLE001 - pynput missing, or no window server to talk to
        return False
    named = {
        "cmd": keyboard.Key.cmd,
        "ctrl": keyboard.Key.ctrl,
        "alt": keyboard.Key.alt,
        "shift": keyboard.Key.shift,
    }
    held = []
    for m in mods:
        canonical = _CHORD_KEYS.get(m)
        if canonical is None:
            return False
        held.append(named[canonical])
    try:
        for mod in held:
            controller.press(mod)
        try:
            controller.press(key)
            controller.release(key)
        finally:
            for mod in reversed(held):
                controller.release(mod)
    except Exception:  # noqa: BLE001 - Accessibility denied, or the key is not typeable
        return False
    return True


def type_text(text: str, delay_ms: int = 4) -> bool:
    """Type the text out, for output_mode = "type". Works on any keyboard layout."""
    try:
        _keyboard, controller = _controller()
    except Exception:  # noqa: BLE001
        return False
    try:
        for char in text:
            controller.type(char)
            if delay_ms:
                time.sleep(delay_ms / 1000)
    except Exception:  # noqa: BLE001
        return False
    return True


# --------------------------------------------------------------------------- delivery


def _schedule_restore(saved: str, ours: str, delay_s: float) -> None:
    """Put the old clipboard back, unless something else has been copied since.

    "Something else" is decided by reading the clipboard rather than by a change counter: if it
    still holds exactly what tacheles put there, nothing has copied over it, and that is the only
    case where putting the old text back cannot destroy someone's work.
    """

    def later() -> None:
        time.sleep(delay_s)
        if get_text() == ours:
            restore(saved)

    threading.Thread(target=later, name="tacheles-clipboard", daemon=True).start()


def deliver(text: str, cfg):
    """output.deliver for macOS. Returns an output.DeliveryResult."""
    from ..output import DeliveryResult

    if cfg.output.get("trailing_space", True) and text and not text.endswith((" ", "\n")):
        text = text + " "
    mode = cfg.general.get("output_mode", "auto")
    pasting = mode in ("auto", "paste")
    saved = snapshot() if pasting and cfg.output.get("restore_clipboard", True) else None

    if not set_text(text):
        return DeliveryResult(
            "none",
            False,
            "Could not write the clipboard — recover the transcript with `tacheles last -c`.",
        )
    # Read it back before claiming success, as on Linux: reporting "copied" while the clipboard
    # still holds the previous text is the worst failure this tool can have.
    if get_text() != text:
        return DeliveryResult(
            "none",
            False,
            "The clipboard did not accept the transcript — recover it with `tacheles last -c`.",
        )
    if mode == "clipboard":
        return DeliveryResult("clipboard", False, "copied to clipboard; press Cmd+V")

    # Asked before anything is synthesised, because afterwards there is nothing to ask: a denied
    # Accessibility permission makes CGEventPost succeed and macOS drop the event.
    allowed, why = can_synthesise_keys()
    if not allowed:
        return DeliveryResult(
            "clipboard", False, f"text is on the clipboard — press Cmd+V yourself. {why}"
        )

    if not wait_for_modifiers():
        return DeliveryResult(
            "clipboard", False, "a modifier key was still held; text is on the clipboard"
        )

    if mode == "type":
        if type_text(text, int(cfg.output.get("type_delay_ms", 4))):
            return DeliveryResult("type", True, "typed with CGEventPost")
        return DeliveryResult("clipboard", False, "typing failed; text is on the clipboard")

    chord = str(cfg.output.get("paste_chord_macos", "cmd+v"))
    if not send_chord(chord):
        return DeliveryResult(
            "clipboard",
            False,
            f"could not send {chord}; text is on the clipboard. "
            "Allow tacheles under System Settings > Privacy & Security > Accessibility.",
        )
    if saved:
        delay = max(0, int(cfg.output.get("restore_delay_ms", 1000))) / 1000
        _schedule_restore(saved, text, delay)
        return DeliveryResult(
            "paste", True, f"pasted with {chord}; previous clipboard back in {delay:.1f}s"
        )
    return DeliveryResult("paste", True, f"pasted with {chord}")
