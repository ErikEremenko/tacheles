"""Global hotkeys through Carbon's RegisterEventHotKey, which needs no TCC permission.

Why this exists. The CGEvent tap in agent.py sees *every* key the user types, which is why macOS
puts it behind Input Monitoring, and granting that on a managed Mac asks for an administrator
password the user does not have. A registered hotkey is the opposite arrangement: the application
tells the window server which chord it wants, and the window server delivers only that chord. There
is nothing to observe, so there is nothing to permit -- this is the mechanism behind every
launcher-style app that works on a locked-down Mac.

What it costs, stated plainly because the fallback is not free:

* Only a plain `modifiers + one key` chord can be registered. Everything tacheles ships is of that
  shape, so in practice this covers all of it, but a chord Carbon cannot express still needs the
  tap.
* Registration does not conflict-check. macOS will happily accept a chord another application or
  the system already owns, and the one that registered first keeps it -- so a hotkey can be
  "registered" and still never fire. `register()` reports the OSStatus, which is all the API gives.
* A frontmost application that draws its own text handling can consume the key before the hotkey
  fires. Nothing can be done about that from here.
* The key cannot be swallowed. A tap can return None and stop the keystroke; a registered hotkey
  is a notification, so the chord also reaches the focused application. Chords built from
  modifiers plus Space, C or Escape are mostly inert, but this is a real difference in behaviour.

No Apple documentation states the permission behaviour outright; it is consistent across every
independent implementation that relies on it, and the macOS CI job registers and unregisters a
real hotkey so the API itself is exercised on every build rather than assumed.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import threading
from dataclasses import dataclass, field

from ..desktop.hotkeys import Chord

log = logging.getLogger("tacheles.macos.carbonkeys")

#: Carbon's modifier masks, which are not the CGEvent flags the tap reads.
CARBON_MODIFIERS = {
    "cmd": 0x0100,
    "shift": 0x0200,
    "alt": 0x0800,
    "ctrl": 0x1000,
}

#: 'keyb', the keyboard event class, and kEventHotKeyPressed.
K_EVENT_CLASS_KEYBOARD = 0x6B657962
K_EVENT_HOTKEY_PRESSED = 5
#: 'htk1', an arbitrary signature identifying hotkeys as ours.
SIGNATURE = 0x68746B31
#: kEventParamDirectObject ('----') and typeEventHotKeyID ('hkid').
K_EVENT_PARAM_DIRECT_OBJECT = 0x2D2D2D2D
TYPE_EVENT_HOTKEY_ID = 0x686B6964


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


def _carbon():
    """The Carbon framework, or None where it cannot be loaded."""
    path = "/System/Library/Frameworks/Carbon.framework/Carbon"
    try:
        return ctypes.cdll.LoadLibrary(path)
    except OSError as exc:
        log.debug("Carbon could not be loaded: %s", exc)
        return None


def available() -> bool:
    """Whether registered hotkeys can be used at all on this machine."""
    return _carbon() is not None


def expressible(chord: Chord) -> bool:
    """Whether Carbon can register this chord.

    A registered hotkey is modifiers plus exactly one key. A chord with no modifier at all is
    refused deliberately: registering a bare key globally would swallow nothing and fire
    constantly, which is worse than not binding it.
    """
    if not chord.mods:
        return False
    return all(m in CARBON_MODIFIERS for m in chord.mods)


def carbon_mask(chord: Chord) -> int:
    return sum(CARBON_MODIFIERS[m] for m in chord.mods)


@dataclass
class Registrar:
    """Holds the registered hotkeys and the one handler they all arrive through.

    The handler is called on the main thread by the run loop pystray is already running, and does
    nothing but put a name on a queue, for the same reason the tap callback does: work done here
    blocks the window server's delivery of the key.
    """

    on_fire: object
    _carbon: object = None
    _handler_ref: object = None
    _handler_cb: object = None
    _refs: dict = field(default_factory=dict)
    _names: dict = field(default_factory=dict)
    _lock: object = field(default_factory=threading.Lock)
    errors: dict = field(default_factory=dict)

    def start(self) -> bool:
        """Install the one event handler. False when Carbon is unavailable."""
        self._carbon = _carbon()
        if self._carbon is None:
            return False

        self._carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
        target = self._carbon.GetApplicationEventTarget()

        spec = _EventTypeSpec(K_EVENT_CLASS_KEYBOARD, K_EVENT_HOTKEY_PRESSED)
        # Kept on the instance: ctypes does not retain the callback, and a garbage-collected
        # trampoline is a crash inside the window server's callback, not an exception.
        self._handler_cb = _HANDLER(self._dispatch)
        handler_ref = ctypes.c_void_p()
        status = self._carbon.InstallEventHandler(
            ctypes.c_void_p(target),
            self._handler_cb,
            ctypes.c_uint32(1),
            ctypes.byref(spec),
            None,
            ctypes.byref(handler_ref),
        )
        if status != 0:
            self.errors["handler"] = f"InstallEventHandler returned {status}"
            return False
        self._handler_ref = handler_ref
        return True

    def _dispatch(self, _call_ref, event, _user_data) -> int:
        """Carbon's callback. Must not raise: it is running inside the window server's delivery."""
        try:
            hotkey_id = _EventHotKeyID()
            self._carbon.GetEventParameter(
                ctypes.c_void_p(event),
                ctypes.c_uint32(K_EVENT_PARAM_DIRECT_OBJECT),
                ctypes.c_uint32(TYPE_EVENT_HOTKEY_ID),
                None,
                ctypes.c_uint32(ctypes.sizeof(hotkey_id)),
                None,
                ctypes.byref(hotkey_id),
            )
            with self._lock:
                name = self._names.get(int(hotkey_id.id))
            if name is not None:
                self.on_fire(name)
        except Exception:  # noqa: BLE001 - an exception here would take down the run loop
            log.exception("a registered hotkey could not be dispatched")
        return 0

    def register(self, name: str, chord: Chord) -> bool:
        """Register one chord. False, with a reason in `errors`, when it cannot be."""
        if self._carbon is None or self._handler_ref is None:
            self.errors[name] = "the hotkey handler is not installed"
            return False
        if not expressible(chord):
            self.errors[name] = f"{chord.text!r} cannot be registered; it needs the keyboard tap"
            return False

        with self._lock:
            identifier = len(self._names) + 1
            self._names[identifier] = name

        ref = ctypes.c_void_p()
        status = self._carbon.RegisterEventHotKey(
            ctypes.c_uint32(chord.code),
            ctypes.c_uint32(carbon_mask(chord)),
            _EventHotKeyID(SIGNATURE, identifier),
            ctypes.c_void_p(self._carbon.GetApplicationEventTarget()),
            ctypes.c_uint32(0),
            ctypes.byref(ref),
        )
        if status != 0:
            with self._lock:
                self._names.pop(identifier, None)
            # -9868 is eventHotKeyExistsErr: somebody else already owns the chord. Worth naming,
            # because the user's own answer to it is to choose a different one.
            detail = "another application already owns it" if status == -9868 else f"error {status}"
            self.errors[name] = f"{chord.text!r} could not be registered: {detail}"
            return False
        with self._lock:
            self._refs[name] = ref
        return True

    def stop(self) -> None:
        with self._lock:
            refs, self._refs = dict(self._refs), {}
            self._names.clear()
        if self._carbon is None:
            return
        for ref in refs.values():
            try:
                self._carbon.UnregisterEventHotKey(ref)
            except Exception:  # noqa: BLE001 - teardown must not raise
                log.exception("a hotkey could not be unregistered")
        if self._handler_ref is not None:
            try:
                self._carbon.RemoveEventHandler(self._handler_ref)
            except Exception:  # noqa: BLE001
                log.exception("the hotkey handler could not be removed")
            self._handler_ref = None
        self._handler_cb = None
