"""The TCC permission checks. They must degrade to "unknown", never raise and never block."""

import ctypes

import pytest

from tacheles.macos import permissions


def test_every_check_answers_without_raising_on_any_machine():
    """Off a Mac the frameworks are absent and every answer is "unknown"; on one they are real.

    Both are correct, and which one you get says more about the runner than the code, so this
    asserts only what must hold everywhere: an answer comes back, it is one of the four, and
    nothing raises. The translation of each real answer is tested below with the frameworks faked.
    """
    import sys

    statuses = {permissions.GRANTED, permissions.DENIED, permissions.UNKNOWN, permissions.NOT_ASKED}
    for perm in permissions.check():
        assert perm.status in statuses
        assert perm.ok == (perm.status == permissions.GRANTED)
        if sys.platform != "darwin":
            assert perm.status == permissions.UNKNOWN, "no frameworks here, so nothing to report"


def test_check_covers_the_three_that_matter():
    assert [p.name for p in permissions.check()] == [
        "microphone",
        "input_monitoring",
        "accessibility",
    ]
    for perm in permissions.check():
        assert perm.name in permissions.SETTINGS
        assert perm.name in permissions.NEEDED_FOR


def test_every_status_has_advice_naming_where_to_go():
    for status in (permissions.DENIED, permissions.NOT_ASKED, permissions.UNKNOWN):
        advice = permissions.Permission("microphone", status).how_to_fix()
        assert "System Settings" in advice
        assert "Privacy & Security > Microphone" in advice
    assert permissions.Permission("microphone", permissions.GRANTED).how_to_fix() == ""


def test_denied_is_reported_before_merely_unasked(monkeypatch):
    """Someone who has said no needs telling; someone who has not been asked yet does not."""
    monkeypatch.setattr(
        permissions,
        "check",
        lambda: [
            permissions.Permission("microphone", permissions.NOT_ASKED),
            permissions.Permission("input_monitoring", permissions.DENIED),
            permissions.Permission("accessibility", permissions.GRANTED),
        ],
    )
    assert [p.name for p in permissions.missing()] == ["input_monitoring", "microphone"]


class FakeFunc:
    """A ctypes function pointer: callable, with argtypes and restype you may assign."""

    def __init__(self, result):
        self.result = result
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.result(*args) if callable(self.result) else self.result


def test_a_framework_that_misbehaves_does_not_propagate(monkeypatch):
    """A library may raise anything on a symbol lookup, including from hasattr itself."""

    class Exploding:
        def __getattr__(self, name):
            raise OSError("symbol not found")

    monkeypatch.setattr(permissions, "_framework", lambda *a: Exploding())
    for perm in permissions.check():
        assert perm.status == permissions.UNKNOWN


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(0, permissions.GRANTED), (1, permissions.DENIED), (2, permissions.NOT_ASKED)],
)
def test_iohid_answers_are_translated(monkeypatch, raw, expected):
    asked = []

    class FakeIOKit:
        IOHIDCheckAccess = FakeFunc(lambda request: asked.append(request) or raw)

    monkeypatch.setattr(
        permissions, "_framework", lambda name, path: FakeIOKit() if name == "IOKit" else None
    )
    assert permissions.input_monitoring().status == expected
    assert asked == [permissions._LISTEN_EVENT]


def test_an_unexpected_iohid_number_is_unknown_not_granted(monkeypatch):
    class FakeIOKit:
        IOHIDCheckAccess = FakeFunc(99)

    monkeypatch.setattr(
        permissions, "_framework", lambda name, path: FakeIOKit() if name == "IOKit" else None
    )
    assert permissions.input_monitoring().status == permissions.UNKNOWN


def test_accessibility_reads_the_boolean(monkeypatch):
    for trusted, expected in ((True, permissions.GRANTED), (False, permissions.DENIED)):

        class FakeAppServices:
            AXIsProcessTrusted = FakeFunc(trusted)

        monkeypatch.setattr(
            permissions,
            "_framework",
            lambda name, path, f=FakeAppServices: f() if name == "ApplicationServices" else None,
        )
        assert permissions.accessibility().status == expected


def test_the_objc_argtypes_are_set_per_call(monkeypatch):
    """objc_msgSend is variadic; a wrong argtypes is a crash on arm64, not a wrong answer.

    So the microphone check must set argtypes and restype immediately before each send. This
    records them to prove both sends were configured rather than reusing the previous one's.
    """
    configured = []

    class FakeSend:
        argtypes = None
        restype = None

        def __call__(self, obj, sel, arg=None):
            configured.append((self.argtypes, self.restype))
            return 3 if self.restype is ctypes.c_long else 1

    class FakeObjc:
        objc_msgSend = FakeSend()
        objc_getClass = FakeFunc(1)
        sel_registerName = FakeFunc(2)

    fake = FakeObjc()
    monkeypatch.setattr(permissions, "_framework", lambda name, path: fake)
    assert permissions.microphone().status == permissions.GRANTED
    assert len(configured) == 2
    assert configured[0][1] is ctypes.c_void_p  # stringWithUTF8String: returns an object
    assert configured[1][1] is ctypes.c_long  # authorizationStatusForMediaType: returns an int
