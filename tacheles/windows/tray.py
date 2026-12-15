"""The notification-area icon on Windows.

Everything is in desktop/tray.py; pystray raises Windows' own toasts from the icon, so there is
nothing to override here. Windows 11 puts a new tray icon in the overflow behind the ^ arrow —
drag it onto the taskbar to see the recording state at a glance.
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
    make,
    submenu,
)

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
