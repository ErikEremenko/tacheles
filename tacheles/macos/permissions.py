"""The three permissions macOS requires before tacheles can do anything at all.

This is the real difference between the macOS port and the Windows one. On Windows a keyboard
hook installs and a microphone opens without anyone being asked. On macOS each of these is
guarded by TCC, the privacy database, and none of them can be granted programmatically — an app
may only ask, and the answer is given in System Settings:

  Microphone        Privacy & Security > Microphone            recording at all
  Input Monitoring  Privacy & Security > Input Monitoring      seeing the hotkey
  Accessibility     Privacy & Security > Accessibility         sending Cmd+V to paste

What makes this worth checking rather than discovering is the failure mode. A denied microphone
does not raise: Core Audio hands over a stream that delivers digital silence, exactly like the
Bluetooth headset in A2DP that this tool already fails over from. Without this module, "macOS is
not letting tacheles record" and "this microphone is dead" look identical, and the wrong one gets
debugged.

The checks go through the frameworks' C entry points with ctypes rather than pyobjc, which would
be a 30 MB dependency for three function calls. Everything is written so that an unexpected
answer, a framework that will not load, or running on another OS entirely reports UNKNOWN rather
than raising: a permission check must never be the thing that stops a dictation.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
from dataclasses import dataclass

GRANTED, DENIED, UNKNOWN, NOT_ASKED = "granted", "denied", "unknown", "not asked"

#: Where to go in System Settings, per permission.
SETTINGS = {
    "microphone": "Privacy & Security > Microphone",
    "input_monitoring": "Privacy & Security > Input Monitoring",
    "accessibility": "Privacy & Security > Accessibility",
}
#: What stops working without each one.
NEEDED_FOR = {
    "microphone": "recording anything at all",
    "input_monitoring": "seeing the hotkey",
    "accessibility": "pasting at the cursor (clipboard still works)",
}

#: Microphone is the only one tacheles cannot work without. The other two are improvements with a
#: working path behind each: a registered hotkey needs no Input Monitoring, and clipboard delivery
#: needs no Accessibility. Both are asked for because the tool is nicer with them, and on a managed
#: Mac neither can be granted without an administrator, which is a fact worth stating rather than
#: reporting as a fault of the installation.
REQUIRED = frozenset({"microphone"})

#: What still happens when a permission is refused. Written in terms of what the user will see.
WITHOUT = {
    "microphone": "nothing can be recorded",
    "input_monitoring": "the hotkey is registered with the window server instead, which covers "
    "every chord tacheles ships; a chord it cannot register needs this permission",
    "accessibility": "the transcript is left on the clipboard for you to paste with Cmd+V",
}


def optional(name: str) -> bool:
    return name not in REQUIRED


# IOHIDCheckAccess request types and returns.
_LISTEN_EVENT = 1
_IOHID = {0: GRANTED, 1: DENIED, 2: NOT_ASKED}
# AVAuthorizationStatus.
_AV = {0: NOT_ASKED, 1: DENIED, 2: DENIED, 3: GRANTED}


@dataclass(frozen=True)
class Permission:
    name: str
    status: str

    @property
    def ok(self) -> bool:
        return self.status == GRANTED

    @property
    def settings(self) -> str:
        return SETTINGS.get(self.name, "Privacy & Security")

    def how_to_fix(self) -> str:
        """One line telling someone what to do about it."""
        if self.ok:
            return ""
        where = f"System Settings > {self.settings}"
        if self.status == NOT_ASKED:
            return f"not asked yet; it will be requested on first use, or allow it in {where}"
        if self.status == DENIED:
            return f"denied; switch tacheles on in {where}, then start it again"
        return f"could not be checked; if dictation does not work, look in {where}"


def _framework(name: str, path: str):
    """Load a system framework, or None. Never raises."""
    with contextlib.suppress(Exception):
        return ctypes.CDLL(path)
    with contextlib.suppress(Exception):
        found = ctypes.util.find_library(name)
        if found:
            return ctypes.CDLL(found)
    return None


def input_monitoring() -> Permission:
    """Whether the keyboard hook may see key events, via IOHIDCheckAccess."""
    status = UNKNOWN
    iokit = _framework("IOKit", "/System/Library/Frameworks/IOKit.framework/IOKit")
    if iokit is not None:
        # Inside the suppression, not guarded by hasattr outside it: looking a symbol up on a
        # CDLL runs dlsym, and a library that answers with anything but AttributeError would
        # otherwise escape through hasattr itself.
        with contextlib.suppress(Exception):
            check = iokit.IOHIDCheckAccess
            check.argtypes = (ctypes.c_uint32,)
            check.restype = ctypes.c_int
            status = _IOHID.get(int(check(_LISTEN_EVENT)), UNKNOWN)
    return Permission("input_monitoring", status)


def accessibility() -> Permission:
    """Whether synthesised key events (the Cmd+V that pastes) will be delivered."""
    status = UNKNOWN
    app_services = _framework(
        "ApplicationServices",
        "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices",
    )
    if app_services is not None:
        with contextlib.suppress(Exception):
            trusted = app_services.AXIsProcessTrusted
            trusted.restype = ctypes.c_bool
            status = GRANTED if trusted() else DENIED
    return Permission("accessibility", status)


def microphone() -> Permission:
    """Whether recording is allowed, via AVCaptureDevice's authorisation status.

    Called through the Objective-C runtime: there is no C function for this, only a class method,
    and objc_msgSend is how one is sent without pyobjc. The media type is the four-character code
    AVMediaTypeAudio stands for, passed as an NSString built from a C string.
    """
    status = UNKNOWN
    objc = _framework("objc", "/usr/lib/libobjc.A.dylib")
    av = _framework(
        "AVFoundation", "/System/Library/Frameworks/AVFoundation.framework/AVFoundation"
    )
    foundation = _framework(
        "Foundation", "/System/Library/Frameworks/Foundation.framework/Foundation"
    )
    if objc is None or av is None or foundation is None:
        return Permission("microphone", status)
    with contextlib.suppress(Exception):
        objc.objc_getClass.argtypes = (ctypes.c_char_p,)
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = (ctypes.c_char_p,)
        objc.sel_registerName.restype = ctypes.c_void_p
        # objc_msgSend is variadic; its argtypes must be set per call site or the ABI is wrong
        # on arm64, where variadic arguments are passed differently from fixed ones.
        send = objc.objc_msgSend

        nsstring = objc.objc_getClass(b"NSString")
        send.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)
        send.restype = ctypes.c_void_p
        media_type = send(nsstring, objc.sel_registerName(b"stringWithUTF8String:"), b"soun")

        capture_device = objc.objc_getClass(b"AVCaptureDevice")
        send.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        send.restype = ctypes.c_long
        raw = send(
            capture_device,
            objc.sel_registerName(b"authorizationStatusForMediaType:"),
            media_type,
        )
        status = _AV.get(int(raw), UNKNOWN)
    return Permission("microphone", status)


def check() -> list[Permission]:
    """All three, in the order they stop working in."""
    return [microphone(), input_monitoring(), accessibility()]


def missing() -> list[Permission]:
    """The ones that are not granted, worst first: denied before merely unasked."""
    order = {DENIED: 0, NOT_ASKED: 1, UNKNOWN: 2}
    return sorted((p for p in check() if not p.ok), key=lambda p: order.get(p.status, 3))
