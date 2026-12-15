"""Stand-ins for the Windows-only packages, so the Windows seams are tested on any OS.

FakePortAudio replaces the `sounddevice` module: a fixed set of devices, each delivering a constant
sample level from a background thread, the way a real PortAudio stream calls back. A level of 0
is the dead Bluetooth microphone that returns digital silence; None is a device that stops
delivering anything at all (unplugged mid-recording).
"""

from __future__ import annotations

import struct
import threading
import time
import types


class FakeStream:
    def __init__(self, pa, samplerate, channels, dtype, device, callback, finished_callback=None):
        self.pa = pa
        self.device = device
        self.callback = callback
        self.finished_callback = finished_callback
        self.active = False
        self._thread = None
        name = pa.name_of(device)
        if name in pa.refuse:
            raise RuntimeError(f"Error opening RawInputStream: {name} is busy")
        self.name = name
        pa.opened.append(name)

    def start(self):
        self.active = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        frames = 160  # 10 ms at 16 kHz
        while self.active:
            level = self.pa.levels.get(self.name, 0)
            if level is not None:
                self.callback(struct.pack(f"<{frames}h", *([level] * frames)), frames, None, None)
            time.sleep(0.005)

    def stop(self):
        self.active = False
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self.finished_callback:
            self.finished_callback()

    abort = stop

    def close(self):
        self.active = False


class FakePortAudio(types.ModuleType):
    """`sounddevice`, with an MME and a WASAPI host API like a real Windows machine."""

    def __init__(self, mme_inputs, wasapi_inputs=(), wasapi_default=None, levels=None):
        super().__init__("sounddevice")
        self.levels = dict(levels or {})
        self.refuse: set[str] = set()
        self.opened: list[str] = []
        self.devices: list[dict] = []
        mapper = self._add("Microsoft Sound Mapper - Input", 0, inputs=1)
        for name in mme_inputs:
            self._add(name, 0)
        self._add("Speakers (Realtek(R) Audio)", 0, inputs=0)
        wasapi_indexes = {name: self._add(name, 1) for name in wasapi_inputs}
        self.hostapis = [
            {"name": "MME", "default_input_device": mapper, "default_output_device": -1},
            {
                "name": "Windows WASAPI",
                "default_input_device": wasapi_indexes.get(wasapi_default, -1),
                "default_output_device": -1,
            },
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
                "default_samplerate": 44100.0,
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


class FakeVault:
    """keyring's WinVaultKeyring, in memory."""

    store: dict = {}
    priority = 5

    def __init__(self):
        self.persist = None

    def get_password(self, service, username):
        return FakeVault.store.get((service, username))

    def set_password(self, service, username, password):
        FakeVault.store[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in FakeVault.store:
            raise KeyError("not found")
        del FakeVault.store[(service, username)]


def keyring_modules() -> dict[str, types.ModuleType]:
    keyring = types.ModuleType("keyring")
    backends = types.ModuleType("keyring.backends")
    win = types.ModuleType("keyring.backends.Windows")
    win.WinVaultKeyring = FakeVault
    keyring.backends = backends
    backends.Windows = win
    return {"keyring": keyring, "keyring.backends": backends, "keyring.backends.Windows": win}


class FakeListener:
    """pynput.keyboard.Listener: records what the agent asks of it."""

    def __init__(self, win32_event_filter=None, **kwargs):
        self.filter = win32_event_filter
        self.running = False
        self.suppressed = 0

    def start(self):
        self.running = True

    def wait(self):
        pass

    def stop(self):
        self.running = False

    def suppress_event(self):
        self.suppressed += 1


def pynput_modules() -> dict[str, types.ModuleType]:
    pynput = types.ModuleType("pynput")
    keyboard = types.ModuleType("pynput.keyboard")
    keyboard.Listener = FakeListener
    pynput.keyboard = keyboard
    return {"pynput": pynput, "pynput.keyboard": keyboard}


class RecordingTray:
    """A tray that remembers every state it was shown, and every menu refresh it was asked for.

    Hand-written rather than inheriting NullTray, which is the usual trade -- and it drifted: adding
    `refresh_menu` to the real trays broke two agent tests here, because a double that lists its
    methods by hand only has the ones somebody remembered. The refreshes are counted rather than
    ignored, since "the menu was told a transcript arrived" is now something worth asserting.
    """

    def __init__(self, menu=None):
        self.menu = menu
        self.refreshes = 0
        self.states: list[tuple[str, str]] = []
        self.toasts: list[tuple[str, str]] = []
        self.idle_text = ""
        self.stopped = False

    @property
    def state(self):
        return self.states[-1][0] if self.states else "idle"

    def show(self, state, text=""):
        self.states.append((state, text))

    def refresh_menu(self):
        self.refreshes += 1

    def toast(self, title, message):
        self.toasts.append((title, message))

    def run(self, on_ready):
        on_ready()

    def stop(self):
        self.stopped = True


class KeyEvent:
    """The KBDLLHOOKSTRUCT fields the agent reads."""

    def __init__(self, vk, flags=0):
        self.vkCode = vk
        self.flags = flags
