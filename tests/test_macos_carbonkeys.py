"""Hotkeys that need no permission a managed Mac will not grant.

A CGEvent tap sees every key the user types, which is why macOS puts it behind Input Monitoring.
On a company-managed Mac, granting that asks for an administrator password the user does not have,
and a dictation tool whose shortcut cannot be seen is not a dictation tool.

A registered hotkey is the opposite arrangement: the application names the chord it wants and the
window server delivers only that chord. Nothing is observed, so nothing needs permitting.

Carbon itself cannot be exercised anywhere but a Mac, so these drive the module against a fake
framework: what matters here is that the right numbers go to the right calls, that a refusal is
reported rather than swallowed, and that the callback is kept alive. The macOS CI job registers and
unregisters a real hotkey, which is the part a fake cannot prove.
"""

from __future__ import annotations

import ctypes

import pytest

from tacheles.desktop.hotkeys import Chord
from tacheles.macos import carbonkeys


def chord(text: str, mods: set[str], code: int) -> Chord:
    return Chord(frozenset(mods), code, text)


#: Everything tacheles ships, which is the set that has to work without the tap.
SHIPPED = [
    chord("ctrl+shift+space", {"ctrl", "shift"}, 0x31),
    chord("ctrl+alt+c", {"ctrl", "alt"}, 0x08),
    chord("ctrl+alt+esc", {"ctrl", "alt"}, 0x35),
]


class _Fn:
    """A stand-in for a ctypes function: callable, and accepts restype/argtypes being set.

    A bound method will not do. ctypes function objects carry assignable `restype`, production code
    sets it, and a plain method raises AttributeError with no __dict__ -- which is a fake that
    cannot stand in for the thing it is faking.
    """

    def __init__(self, fn) -> None:
        self._fn = fn
        self.restype = None
        self.argtypes = None

    def __call__(self, *args, **kwargs):
        return self._fn(*args, **kwargs)


class FakeCarbon:
    """Enough of Carbon to see what was asked of it."""

    def __init__(self, register_status: int = 0, handler_status: int = 0) -> None:
        self.register_status = register_status
        self.handler_status = handler_status
        self.registered: list[tuple[int, int]] = []
        self.unregistered = 0
        self.handlers_removed = 0
        self.handler = None
        self.fire_id = 0
        for name in (
            "GetApplicationEventTarget",
            "InstallEventHandler",
            "RegisterEventHotKey",
            "UnregisterEventHotKey",
            "RemoveEventHandler",
            "GetEventParameter",
        ):
            setattr(self, name, _Fn(getattr(self, "_" + name)))

    def _GetApplicationEventTarget(self):  # noqa: N802
        return 0xABCD

    def _InstallEventHandler(self, _target, handler, _n, spec, _data, out_ref):  # noqa: N802
        self.handler = handler
        self.spec = (spec._obj.eventClass, spec._obj.eventKind)
        if self.handler_status == 0:
            out_ref._obj.value = 0x1234
        return self.handler_status

    def _RegisterEventHotKey(self, code, mods, _hid, _target, _opts, out_ref):  # noqa: N802
        if self.register_status == 0:
            self.registered.append((int(code.value), int(mods.value)))
            out_ref._obj.value = 0x5000 + len(self.registered)
        return self.register_status

    def _UnregisterEventHotKey(self, _ref):  # noqa: N802
        self.unregistered += 1
        return 0

    def _RemoveEventHandler(self, _ref):  # noqa: N802
        self.handlers_removed += 1
        return 0

    def _GetEventParameter(self, _ev, _name, _type, _a, _size, _b, out):  # noqa: N802
        out._obj.id = self.fire_id
        out._obj.signature = carbonkeys.SIGNATURE
        return 0


@pytest.fixture
def fake(monkeypatch) -> FakeCarbon:
    carbon = FakeCarbon()
    monkeypatch.setattr(carbonkeys, "_carbon", lambda: carbon)
    return carbon


# --------------------------------------------------------------------------- which chords fit


@pytest.mark.parametrize("c", SHIPPED, ids=lambda c: c.text)
def test_every_shipped_chord_can_be_registered(c):
    """If this ever fails, the fallback stops covering the shortcuts tacheles actually ships and
    a managed Mac is back to needing an administrator."""
    assert carbonkeys.expressible(c)


def test_a_chord_with_no_modifier_is_refused():
    """Registering a bare key globally would fire constantly and swallow nothing."""
    assert not carbonkeys.expressible(chord("f13", set(), 0x69))


def test_the_modifier_mask_is_carbons_not_the_event_flags():
    """Carbon's masks are not the CGEventFlags the tap reads, and mixing them silently registers
    the wrong chord: the call succeeds and the hotkey never fires."""
    assert carbonkeys.carbon_mask(chord("ctrl+shift+space", {"ctrl", "shift"}, 0x31)) == 0x1200
    assert carbonkeys.carbon_mask(chord("cmd+alt+x", {"cmd", "alt"}, 0x07)) == 0x0900


# --------------------------------------------------------------------------- registering


def test_registering_passes_the_keycode_and_the_carbon_mask(fake):
    registrar = carbonkeys.Registrar(on_fire=lambda name: None)
    assert registrar.start()
    assert registrar.register("toggle", SHIPPED[0])
    assert fake.registered == [(0x31, 0x1200)]
    registrar.stop()


def test_the_handler_listens_for_hotkey_presses(fake):
    registrar = carbonkeys.Registrar(on_fire=lambda name: None)
    registrar.start()
    assert fake.spec == (carbonkeys.K_EVENT_CLASS_KEYBOARD, carbonkeys.K_EVENT_HOTKEY_PRESSED)
    registrar.stop()


def test_a_fired_hotkey_reaches_the_callback_by_name(fake):
    fired: list[str] = []
    registrar = carbonkeys.Registrar(on_fire=fired.append)
    registrar.start()
    registrar.register("coding", SHIPPED[1])
    fake.fire_id = 1
    fake.handler(None, 0x9999, None)
    assert fired == ["coding"]
    registrar.stop()


def test_an_unknown_hotkey_id_is_ignored_rather_than_crashing(fake):
    """The handler runs inside the window server's delivery of the key. An exception there does
    not raise anywhere useful; it stops the run loop."""
    fired: list[str] = []
    registrar = carbonkeys.Registrar(on_fire=fired.append)
    registrar.start()
    registrar.register("toggle", SHIPPED[0])
    fake.fire_id = 99
    assert fake.handler(None, 0x9999, None) == 0
    assert fired == []
    registrar.stop()


def test_a_callback_that_raises_does_not_escape_the_handler(fake):
    def explode(_name):
        raise RuntimeError("boom")

    registrar = carbonkeys.Registrar(on_fire=explode)
    registrar.start()
    registrar.register("toggle", SHIPPED[0])
    fake.fire_id = 1
    assert fake.handler(None, 0x9999, None) == 0  # logged, not raised
    registrar.stop()


def test_the_trampoline_is_kept_alive(fake):
    """ctypes does not retain the callback. A collected trampoline is a crash inside the window
    server, not an exception, so the reference has to be held deliberately."""
    registrar = carbonkeys.Registrar(on_fire=lambda name: None)
    registrar.start()
    assert isinstance(registrar._handler_cb, ctypes._CFuncPtr)
    registrar.stop()


# --------------------------------------------------------------------------- refusals


def test_a_chord_another_application_owns_is_reported_not_swallowed(monkeypatch):
    """-9868 is eventHotKeyExistsErr. The user's own answer is to pick a different chord, so the
    message has to say which chord and why."""
    carbon = FakeCarbon(register_status=-9868)
    monkeypatch.setattr(carbonkeys, "_carbon", lambda: carbon)
    registrar = carbonkeys.Registrar(on_fire=lambda name: None)
    registrar.start()
    assert not registrar.register("toggle", SHIPPED[0])
    assert "already owns it" in registrar.errors["toggle"]
    assert "ctrl+shift+space" in registrar.errors["toggle"]


def test_a_failed_handler_install_means_no_registration(monkeypatch):
    carbon = FakeCarbon(handler_status=-50)
    monkeypatch.setattr(carbonkeys, "_carbon", lambda: carbon)
    registrar = carbonkeys.Registrar(on_fire=lambda name: None)
    assert not registrar.start()
    assert not registrar.register("toggle", SHIPPED[0])
    assert carbon.registered == []


def test_without_carbon_nothing_is_claimed_to_work(monkeypatch):
    monkeypatch.setattr(carbonkeys, "_carbon", lambda: None)
    registrar = carbonkeys.Registrar(on_fire=lambda name: None)
    assert not registrar.start()
    assert not registrar.register("toggle", SHIPPED[0])
    registrar.stop()  # must not raise


def test_an_inexpressible_chord_says_it_needs_the_tap(fake):
    registrar = carbonkeys.Registrar(on_fire=lambda name: None)
    registrar.start()
    assert not registrar.register("fancy", chord("f13", set(), 0x69))
    assert "keyboard tap" in registrar.errors["fancy"]


# --------------------------------------------------------------------------- teardown


def test_stopping_unregisters_everything_it_registered(fake):
    registrar = carbonkeys.Registrar(on_fire=lambda name: None)
    registrar.start()
    for index, c in enumerate(SHIPPED):
        registrar.register(f"binding{index}", c)
    registrar.stop()
    assert fake.unregistered == len(SHIPPED)
    assert fake.handlers_removed == 1


def test_stopping_twice_is_harmless(fake):
    """The agent stops the hook on shutdown and again from quit()."""
    registrar = carbonkeys.Registrar(on_fire=lambda name: None)
    registrar.start()
    registrar.register("toggle", SHIPPED[0])
    registrar.stop()
    registrar.stop()
    assert fake.unregistered == 1
