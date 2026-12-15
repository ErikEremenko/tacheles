"""Getting the transcript to the cursor on Windows: the clipboard, the paste chord, typing.

The Linux rule holds here too: the clipboard is written, and read back, before anything else
happens, so a failure further on leaves the transcript on the clipboard rather than losing it.

`paste` (the default, via output_mode "auto") then sends the paste chord, Ctrl+V, with SendInput
and, a second later, puts back whatever was on the clipboard before: every format that lives in
plain memory, which covers text, rich text, HTML, images and copied files. It does so only if the
clipboard still holds the transcript, so something copied in that second is never overwritten.
`type` sends the text as Unicode keystrokes. Unlike ydotool on Linux it is not tied to the US
layout, because SendInput can send characters rather than key codes.

Two limits Windows sets and nothing here can lift: input cannot be sent into an application
running as administrator (the paste silently does not arrive; the transcript is still in
`tacheles last`), and an application slower than restore_delay_ms to read the clipboard after
Ctrl+V would paste the previous clipboard. Raise the delay, or set restore_clipboard = false.
"""

from __future__ import annotations

import contextlib
import ctypes
import threading
import time
from types import SimpleNamespace

from . import hotkeys

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
# Formats whose handle is not plain memory (bitmaps, metafiles, palettes, owner-drawn, and the
# private and GDI-object ranges). Windows synthesises the bitmap from the DIB, which is kept.
_SKIP_FORMATS = frozenset({2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E})
# A clipboard larger than this is not snapshotted, and so not restored.
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_RETURN = 0x0D
# Keys that need the extended flag: navigation block, right-hand modifiers, the Windows keys.
_EXTENDED = frozenset({0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C})
_MOD_VK = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}
_HELD = (0x10, 0x11, 0x12, 0x5B, 0x5C)


# The structures SendInput takes, sized exactly: the union must include the mouse member, the
# largest, or SendInput rejects the whole array. Fixed-width types, so the layout is the same
# whatever platform imports this.
class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]


_API: SimpleNamespace | None = None


def _api() -> SimpleNamespace:
    """user32 and kernel32 with argument and return types declared. Without them ctypes
    truncates 64-bit handles to 32 bits, which works until the day it crashes."""
    global _API
    if _API is not None:
        return _API
    if not hasattr(ctypes, "WinDLL"):
        raise OSError("the Win32 API exists only on Windows")
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    sigs = {
        (user32, "OpenClipboard"): ((wintypes.HWND,), wintypes.BOOL),
        (user32, "CloseClipboard"): ((), wintypes.BOOL),
        (user32, "EmptyClipboard"): ((), wintypes.BOOL),
        (user32, "GetClipboardData"): ((wintypes.UINT,), wintypes.HANDLE),
        (user32, "SetClipboardData"): ((wintypes.UINT, wintypes.HANDLE), wintypes.HANDLE),
        (user32, "EnumClipboardFormats"): ((wintypes.UINT,), wintypes.UINT),
        (user32, "GetClipboardSequenceNumber"): ((), wintypes.DWORD),
        (user32, "CreateWindowExW"): (
            (
                wintypes.DWORD,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.DWORD,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.HWND,
                wintypes.HMENU,
                wintypes.HINSTANCE,
                wintypes.LPVOID,
            ),
            wintypes.HWND,
        ),
        (user32, "DestroyWindow"): ((wintypes.HWND,), wintypes.BOOL),
        (user32, "GetForegroundWindow"): ((), wintypes.HWND),
        (user32, "GetClassNameW"): ((wintypes.HWND, wintypes.LPWSTR, ctypes.c_int), ctypes.c_int),
        (user32, "GetWindowThreadProcessId"): (
            (wintypes.HWND, ctypes.POINTER(wintypes.DWORD)),
            wintypes.DWORD,
        ),
        (user32, "GetAsyncKeyState"): ((ctypes.c_int,), ctypes.c_short),
        (user32, "MapVirtualKeyW"): ((wintypes.UINT, wintypes.UINT), wintypes.UINT),
        (user32, "SendInput"): (
            (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int),
            wintypes.UINT,
        ),
        (kernel32, "GlobalAlloc"): ((wintypes.UINT, ctypes.c_size_t), wintypes.HGLOBAL),
        (kernel32, "GlobalLock"): ((wintypes.HGLOBAL,), wintypes.LPVOID),
        (kernel32, "GlobalUnlock"): ((wintypes.HGLOBAL,), wintypes.BOOL),
        (kernel32, "GlobalSize"): ((wintypes.HGLOBAL,), ctypes.c_size_t),
        (kernel32, "GlobalFree"): ((wintypes.HGLOBAL,), wintypes.HGLOBAL),
        (kernel32, "OpenProcess"): (
            (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD),
            wintypes.HANDLE,
        ),
        (kernel32, "QueryFullProcessImageNameW"): (
            (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)),
            wintypes.BOOL,
        ),
        (kernel32, "CloseHandle"): ((wintypes.HANDLE,), wintypes.BOOL),
    }
    for (lib, name), (argtypes, restype) in sigs.items():
        fn = getattr(lib, name)
        fn.argtypes = argtypes
        fn.restype = restype
    _API = SimpleNamespace(user32=user32, kernel32=kernel32)
    return _API


# --------------------------------------------------------------------------- clipboard


@contextlib.contextmanager
def _opened(api: SimpleNamespace, owner: bool = True):
    """Open the clipboard, retrying for a second while another program has it open.

    Writing needs an owner window: opened with none, EmptyClipboard leaves the clipboard
    ownerless and SetClipboardData may fail. A hidden STATIC window serves, as in pyperclip.
    """
    hwnd = None
    if owner:
        hwnd = api.user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)
    try:
        deadline = time.monotonic() + 1.0
        while not api.user32.OpenClipboard(hwnd):
            if time.monotonic() > deadline:
                raise OSError("another program is holding the clipboard open")
            time.sleep(0.01)
        try:
            yield
        finally:
            api.user32.CloseClipboard()
    finally:
        if hwnd:
            api.user32.DestroyWindow(hwnd)


def _put(api: SimpleNamespace, fmt: int, data: bytes) -> bool:
    handle = api.kernel32.GlobalAlloc(GMEM_MOVEABLE, max(1, len(data)))
    if not handle:
        return False
    pointer = api.kernel32.GlobalLock(handle)
    if not pointer:
        api.kernel32.GlobalFree(handle)
        return False
    ctypes.memmove(pointer, data, len(data))
    api.kernel32.GlobalUnlock(handle)
    if not api.user32.SetClipboardData(fmt, handle):
        api.kernel32.GlobalFree(handle)
        return False
    return True  # the clipboard owns the memory now


def set_text(text: str) -> bool:
    try:
        api = _api()
        with _opened(api):
            api.user32.EmptyClipboard()
            return _put(api, CF_UNICODETEXT, text.encode("utf-16-le") + b"\x00\x00")
    except OSError:
        return False


def get_text() -> str | None:
    try:
        api = _api()
        with _opened(api, owner=False):
            handle = api.user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            pointer = api.kernel32.GlobalLock(handle)
            if not pointer:
                return None
            try:
                return ctypes.wstring_at(pointer)
            finally:
                api.kernel32.GlobalUnlock(handle)
    except OSError:
        return None


def snapshot() -> list[tuple[int, bytes]] | None:
    """Everything on the clipboard that lives in plain memory; None when it cannot be taken."""
    try:
        api = _api()
        saved: list[tuple[int, bytes]] = []
        total = 0
        with _opened(api, owner=False):
            fmt = 0
            while fmt := api.user32.EnumClipboardFormats(fmt):
                if fmt in _SKIP_FORMATS or 0x200 <= fmt <= 0x3FF:
                    continue
                handle = api.user32.GetClipboardData(fmt)
                if not handle:
                    continue
                size = api.kernel32.GlobalSize(handle)
                if not size:
                    continue
                total += size
                if total > MAX_SNAPSHOT_BYTES:
                    return None
                pointer = api.kernel32.GlobalLock(handle)
                if not pointer:
                    continue
                try:
                    saved.append((fmt, ctypes.string_at(pointer, size)))
                finally:
                    api.kernel32.GlobalUnlock(handle)
        return saved
    except OSError:
        return None


def restore(saved: list[tuple[int, bytes]]) -> bool:
    try:
        api = _api()
        with _opened(api):
            api.user32.EmptyClipboard()
            for fmt, data in saved:
                _put(api, fmt, data)
        return True
    except OSError:
        return False


def can_open() -> bool:
    try:
        with _opened(_api(), owner=False):
            return True
    except OSError:
        return False


def sequence() -> int:
    """Changes every time anything is put on the clipboard, by any program."""
    try:
        return int(_api().user32.GetClipboardSequenceNumber())
    except OSError:
        return -1


# --------------------------------------------------------------------------- keyboard


def modifiers_held() -> bool:
    api = _api()
    return any(api.user32.GetAsyncKeyState(vk) & 0x8000 for vk in _HELD)


def wait_for_modifiers(timeout: float = 2.0) -> bool:
    """Wait for the user to let go of Ctrl, Alt, Shift and Win.

    The hotkey is itself a chord: still holding its Ctrl+Alt when Ctrl+V goes out would send
    Ctrl+Alt+V, which Word reads as Paste Special.
    """
    deadline = time.monotonic() + timeout
    while modifiers_held():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def _key(api: SimpleNamespace, vk: int, up: bool) -> INPUT:
    flags = KEYEVENTF_KEYUP if up else 0
    if vk in _EXTENDED:
        flags |= KEYEVENTF_EXTENDEDKEY
    event = INPUT(type=INPUT_KEYBOARD)
    event.ki = KEYBDINPUT(vk, api.user32.MapVirtualKeyW(vk, 0), flags, 0, 0)
    return event


def _send(api: SimpleNamespace, events: list[INPUT]) -> bool:
    array = (INPUT * len(events))(*events)
    sent = api.user32.SendInput(len(events), array, ctypes.sizeof(INPUT))
    return sent == len(events)


def send_chord(chord_text: str) -> bool:
    """Press and release a chord such as "ctrl+v", in one SendInput call so nothing interleaves."""
    try:
        chord = hotkeys.parse(chord_text)
        api = _api()
    except (hotkeys.HotkeyError, OSError):
        return False
    order = [m for m in ("ctrl", "shift", "alt", "win") if m in chord.mods]
    keys = [_MOD_VK[m] for m in order] + [chord.code]
    events = [_key(api, vk, up=False) for vk in keys]
    events += [_key(api, vk, up=True) for vk in reversed(keys)]
    return _send(api, events)


def type_text(text: str, delay_ms: int = 4) -> bool:
    """Type text as Unicode keystrokes, whatever keyboard layout is active."""
    try:
        api = _api()
    except OSError:
        return False
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            events = [_key(api, VK_RETURN, up=False), _key(api, VK_RETURN, up=True)]
        else:
            events = []
            raw = ch.encode("utf-16-le")
            for i in range(0, len(raw), 2):
                unit = int.from_bytes(raw[i : i + 2], "little")
                for up in (False, True):
                    event = INPUT(type=INPUT_KEYBOARD)
                    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
                    event.ki = KEYBDINPUT(0, unit, flags, 0, 0)
                    events.append(event)
        if not _send(api, events):
            return False
        if delay_ms > 0:
            time.sleep(delay_ms / 1000)
    return True


# --------------------------------------------------------------------------- the target


#: Window classes that want Ctrl+Shift+V rather than Ctrl+V. Windows Terminal takes both these
#: days, but conhost and the PuTTY family do not, and a chord that does nothing is indistinguishable
#: from a chord that was blocked.
TERMINAL_CLASSES = (
    "consolewindowclass",  # conhost: cmd.exe, powershell.exe in a classic console
    "cascadia_hosting_window_class",  # Windows Terminal
    "putty",
    "mintty",
)


def foreground_target() -> tuple[str, str] | None:
    """(window class, executable path) of the window a paste would go to, or None.

    `tacheles paste-target` and `doctor` print this. On Linux the GNOME extension supplies the
    same thing; here it comes straight from the window manager, which is simpler and always
    available.
    """
    import ctypes
    from ctypes import wintypes

    try:
        api = _api()
    except OSError:
        return None
    hwnd = api.user32.GetForegroundWindow()
    if not hwnd:
        return None
    buffer = ctypes.create_unicode_buffer(256)
    api.user32.GetClassNameW(hwnd, buffer, len(buffer))
    cls = buffer.value

    pid = wintypes.DWORD()
    api.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe = ""
    # PROCESS_QUERY_LIMITED_INFORMATION: enough for the path, and allowed against a process at a
    # higher integrity level, which PROCESS_QUERY_INFORMATION is not.
    handle = api.kernel32.OpenProcess(0x1000, False, pid.value)
    if handle:
        try:
            size = wintypes.DWORD(260)
            path = ctypes.create_unicode_buffer(size.value)
            if api.kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                exe = path.value
        finally:
            api.kernel32.CloseHandle(handle)
    return cls, exe


def target_is_unreachable() -> str:
    """Why a synthesised paste would not arrive at the focused window, or "".

    A window belonging to a process this one cannot even open is running at a higher integrity
    level. Windows then discards synthesised input sent to it — SendInput reports success and
    nothing happens, which is the failure this function exists to name.
    """
    target = foreground_target()
    if target is None:
        return ""
    cls, exe = target
    if not exe:
        return (
            f"the focused window ({cls or 'unknown'}) belongs to a process this one cannot open, "
            "which usually means it is running as administrator; Windows does not deliver "
            "synthesised keys to those"
        )
    return ""


def chord_for_target(cfg) -> str:
    """The paste chord for the focused window: terminals want a different one."""
    chord = str(cfg.output.get("paste_chord", "ctrl+v"))
    target = foreground_target()
    if target is None:
        return chord
    cls = (target[0] or "").lower()
    if any(name in cls for name in TERMINAL_CLASSES):
        return str(cfg.output.get("terminal_paste_chord", "ctrl+shift+v"))
    return chord


# --------------------------------------------------------------------------- delivery


def _restore_if_unchanged(saved: list[tuple[int, bytes]], seq: int, ours: str) -> bool:
    """Put the old clipboard back, if and only if the transcript is no longer needed there.

    Two conditions, and the second is the one that was missing. The sequence number must be
    unchanged, so nothing else has been copied over the transcript — and the clipboard must no
    longer hold the transcript, which means something has taken it.

    Pasting does not change the sequence number: Ctrl+V reads the clipboard, it does not write to
    it. So the first condition alone was true after every paste, successful or not, and the
    restore replaced the transcript a second later. With the paste delivered that merely made it
    unpasteable a second time; with the paste silently dropped — a terminal that wanted a
    different chord, an elevated window Windows refuses to deliver to — the transcript was in no
    application and no longer on the clipboard, and the user had been told it worked.
    """
    if sequence() != seq:
        return False
    if (get_text() or "").rstrip("\n") == ours.rstrip("\n"):
        # Still there, so nothing consumed it. Leave it: a transcript on the clipboard can be
        # pasted by hand, and one that has been replaced cannot be got back.
        return False
    return restore(saved)


def _schedule_restore(
    saved: list[tuple[int, bytes]], seq: int, delay_s: float, ours: str = ""
) -> None:
    # Not a daemon thread: `tacheles retry` exits right after delivering, and must not take the
    # restore down with it.
    def later() -> None:
        time.sleep(delay_s)
        _restore_if_unchanged(saved, seq, ours)

    threading.Thread(target=later, name="tacheles-clipboard-restore").start()


def deliver(text: str, cfg):
    """output.deliver for Windows. Returns an output.DeliveryResult."""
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
        return DeliveryResult("clipboard", False, "copied to clipboard; press Ctrl+V")

    if not wait_for_modifiers():
        return DeliveryResult(
            "clipboard", False, "a modifier key was still held; text is on the clipboard"
        )

    if mode == "type":
        if type_text(text, int(cfg.output.get("type_delay_ms", 4))):
            return DeliveryResult("type", True, "typed with SendInput")
        return DeliveryResult("clipboard", False, "typing failed; text is on the clipboard")

    # Asked before the keys go out, because afterwards SendInput reports success either way.
    if unreachable := target_is_unreachable():
        return DeliveryResult(
            "clipboard", False, f"text is on the clipboard — press Ctrl+V yourself. {unreachable}"
        )

    # Terminals want a different chord, and a chord that does nothing looks exactly like one that
    # was blocked. On Linux the GNOME extension decides this; here the window manager does.
    chord = chord_for_target(cfg)
    seq = sequence()
    if not send_chord(chord):
        return DeliveryResult(
            "clipboard", False, f"could not send {chord}; text is on the clipboard"
        )
    if saved:
        delay = max(0, int(cfg.output.get("restore_delay_ms", 1000))) / 1000
        _schedule_restore(saved, seq, delay, ours=text)
        return DeliveryResult(
            "paste",
            True,
            f"pasted with {chord}; the previous clipboard returns in {delay:.1f}s only if "
            "something took the transcript",
        )
    return DeliveryResult("paste", True, f"pasted with {chord}; transcript stays on the clipboard")
