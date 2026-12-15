"""macOS support.

Like Windows, macOS has no GNOME shortcut runner and none of the tools Linux shells out to, so
`tacheles run` is one background process that owns a keyboard hook, the microphone and a menu-bar
icon. The shape, and most of the code, is shared with Windows in `tacheles/desktop/`; what lives
here is only what macOS does differently:

  audio        the Core Audio host API, and what a Mac's device names look like
  hotkeys      macOS virtual keycodes, and modifiers read from the event's own flags
  clipboard    NSPasteboard through pbcopy/pbpaste, and Cmd+V through a synthesised event
  notify       tones through afplay, banners through osascript
  tray         the menu-bar icon, with osascript raising the banners
  credentials  the API key in the login Keychain
  permissions  the three TCC permissions macOS requires before any of this works
  agent        `tacheles run`: hook, icon and the shared state machine together
  setup        `tacheles setup`: ask for the key once, check it, store it, start
  doctor       the macOS half of `tacheles doctor`

The permission model is the real difference from Windows, not the APIs. Recording needs
Microphone, the keyboard hook needs Input Monitoring, and synthesising Cmd+V needs Accessibility.
None can be granted programmatically — macOS only lets an app ask, and the user answers in System
Settings — so `permissions.py` reports what is missing and `doctor` says how to grant it.

Nothing here has been run on a Mac. The tests fake PortAudio, pynput and keyring, and CI's
macos-latest runners have no microphone, no keyboard and no logged-in desktop session.
"""

from __future__ import annotations

import sys

ACTIVE = sys.platform == "darwin"
