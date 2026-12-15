"""The parts of tacheles that Windows and macOS share.

Linux is the odd one out. There, every hotkey press is a fresh `tacheles toggle` process that a
GNOME shortcut starts, recording shells out to pw-record, the clipboard to wl-copy and banners to
notify-send, and the state machine in session.py hands a recording from one process to the next
through files.

Neither Windows nor macOS has a shortcut runner or those tools, so both run one background
process, `tacheles run`, that owns a keyboard hook, the microphone and a status icon. That shape
was written for Windows first; this package holds the parts of it that turned out not to be about
Windows at all, so that the macOS port is an adapter rather than a second copy:

  capture      recording through PortAudio (the `sounddevice` package), and the registry that
               lets `stop_pid` / `is_running` find a stream instead of a process
  hotkeys      parsing chords and matching key events against them, over a per-platform keymap
  tones        the recording cues, generated as WAV bytes with nothing but the standard library
  tray         the status icon and its menu (pystray), with a no-op stand-in when it will not load
  notify       the Notifier that Session talks to, pointed at a tray and a sound player
  credentials  the API key in the OS keychain, through `keyring`

What is genuinely per-platform stays in `tacheles/windows/` and `tacheles/macos/`: which host API
PortAudio should use and how device names read, the virtual-key numbers, how a key event is
intercepted and swallowed, how a tone is played, which keyring backend, how a detached process is
started, and how one instance per user is enforced.

Every third-party import in here is done lazily, inside the function that needs it, so this
package imports on a machine that has none of them and its tests run anywhere with the devices
faked.
"""

from __future__ import annotations
