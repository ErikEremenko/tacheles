"""Stand-ins for the macOS-only packages, so the macOS seams are tested on any OS.

FakeStream comes from winfakes: what it imitates is PortAudio's callback behaviour, which is the
same library on Core Audio as on MME, and duplicating it would mean two fakes drifting apart.
"""

from __future__ import annotations

import types

from winfakes import FakeStream


class FakeCoreAudio(types.ModuleType):
    """`sounddevice` on a Mac: one Core Audio host API, full device names, no sound mapper."""

    def __init__(self, inputs, default=None, levels=None):
        super().__init__("sounddevice")
        self.levels = dict(levels or {})
        self.refuse: set[str] = set()
        self.opened: list[str] = []
        self.devices: list[dict] = []
        indexes = {name: self._add(name, 0) for name in inputs}
        self._add("MacBook Pro Speakers", 0, inputs=0)
        self.hostapis = [
            {
                "name": "Core Audio",
                "default_input_device": indexes.get(default, -1),
                "default_output_device": -1,
            }
        ]
        self.default = types.SimpleNamespace(hostapi=0)
        self._initialized = 1
        self.default_level = self.levels.get("default", 500)

    def _add(self, name, hostapi, inputs=1):
        index = len(self.devices)
        self.devices.append(
            {
                "name": name,
                "index": index,
                "hostapi": hostapi,
                "max_input_channels": inputs,
                "max_output_channels": 0 if inputs else 2,
                "default_samplerate": 48000.0,
            }
        )
        return index

    def name_of(self, device):
        if device is None:
            return "default"
        return self.devices[device]["name"]

    def query_hostapis(self, index=None):
        if index is None:
            return tuple(self.hostapis)
        return self.hostapis[index]

    def query_devices(self, device=None):
        if device is None:
            return list(self.devices)
        return self.devices[device]

    def _terminate(self):
        self._initialized -= 1

    def _initialize(self):
        self._initialized += 1

    def get_portaudio_version(self):
        return 1907, "PortAudio V19.7.0-devel (fake)"

    def RawInputStream(self, **kwargs):  # noqa: N802 - mirrors the real class name
        return FakeStream(self, **kwargs)


class FakeKeychain:
    """keyring's macOS Keyring, in memory."""

    store: dict = {}
    priority = 5

    def get_password(self, service, username):
        return FakeKeychain.store.get((service, username))

    def set_password(self, service, username, password):
        FakeKeychain.store[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in FakeKeychain.store:
            raise RuntimeError("no such password")
        del FakeKeychain.store[(service, username)]


def keyring_modules():
    """The keyring package tree macos/credentials.py imports from."""
    keyring = types.ModuleType("keyring")
    backends = types.ModuleType("keyring.backends")
    macos = types.ModuleType("keyring.backends.macOS")
    macos.Keyring = FakeKeychain
    backends.macOS = macos
    keyring.backends = backends
    return {
        "keyring": keyring,
        "keyring.backends": backends,
        "keyring.backends.macOS": macos,
    }


class FakeQuartz(types.ModuleType):
    """Just enough Quartz for agent.on_key: the two accessors it calls on a CGEvent."""

    kCGKeyboardEventKeycode = 9  # noqa: N815 - Apple's own name for the field

    def __init__(self):
        super().__init__("Quartz")

    def CGEventGetIntegerValueField(self, event, field):  # noqa: N802
        return event["keycode"]

    def CGEventGetFlags(self, event):  # noqa: N802
        return event["flags"]
