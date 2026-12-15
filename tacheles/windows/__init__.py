"""Windows support.

Linux shells out to pw-record, wl-copy and notify-send, and binds its hotkeys through GNOME, so
every hotkey press is a fresh process. None of that exists on Windows. There, one background
process, `tacheles run`, owns the keyboard hook, the microphone and a tray icon, and the modules
in this package supply the Windows halves behind the seams the Linux code already has:

  audio        microphones and recording through PortAudio (the sounddevice package)
  clipboard    the clipboard, the paste chord and typing, through the Win32 API
  hotkeys      parsing the configured chords and matching them against key events
  notify       short tones (winsound) and the notifier that drives the tray icon
  tray         the notification-area icon (pystray)
  credentials  the API key in Windows Credential Manager (keyring)
  agent        `tacheles run`: hook, tray and the shared state machine together
  setup        `tacheles setup`: ask for the key once, check it, store it, start
  doctor       the Windows half of `tacheles doctor`

Every third-party import is done lazily, inside the function that needs it, so this package
imports on Linux and its tests run anywhere with the devices faked. The rest of tacheles asks
``windows.ACTIVE`` at call time, which is also what the tests switch.
"""

from __future__ import annotations

import sys

ACTIVE = sys.platform == "win32"
