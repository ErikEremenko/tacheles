"""The menu-bar icon on macOS.

Everything is in desktop/tray.py except the banners. pystray's darwin backend raises them with
NSUserNotification, which macOS 11 removed, so notify() there does nothing at all; osascript is
used instead (see notify.banner).

`run()` must be called from the main thread. AppKit will not create a status item anywhere else,
and pystray's darwin backend starts an NSApplication run loop, which is main-thread only.
"""

from __future__ import annotations

from ..desktop.tray import (
    COLOURS,
    LABELS,
    SETTLE_S,
    TIP_MAX,
    NullTray,
    Tray,
    icon_image,
    submenu,
)
from ..desktop.tray import make as _make

__all__ = [
    "COLOURS",
    "LABELS",
    "SETTLE_S",
    "TIP_MAX",
    "NullTray",
    "Tray",
    "icon_image",
    "make",
    "submenu",
]


def make(menu) -> NullTray:
    from .notify import banner

    return _make(menu, toaster=banner)
