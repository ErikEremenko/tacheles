# Feature parity across Linux, Windows and macOS

The same command and the same menu item should do the same thing on every platform. Where a
platform genuinely cannot do something, the item stays visible and says why — never silently
missing.

Read from the code on 15.12.2026, at `feat/macos-no-admin` (0.3.9 plus the pending macOS work).
**Linux** means a GNOME session with the bundled Shell extension; **Windows** and **macOS** mean the
`tacheles run` background app with its tray or menu-bar icon.

Legend: **yes** works · **no** missing · **differs** present but not the same thing

## The architectural difference everything else follows from

On Linux there is no background app. A GNOME shortcut runs `tacheles toggle` once per press, so
each press is its own process and the recording lives in a state file between them. On Windows and
macOS one `tacheles run` process owns the keyboard hook, the microphone and the icon, and a second
process cannot reach into it.

That is why the four commands below refuse on two platforms out of three. It is the one real gap,
and it is the one worth closing first: everything else in this table is a menu entry that was
simply never added twice.

## Commands

| | Linux | Windows | macOS | note |
|---|---|---|---|---|
| `toggle` | yes | **no** | **no** | refuses: "dictation runs in the background app" |
| `start` | yes | **no** | **no** | same |
| `stop` | yes | **no** | **no** | same |
| `cancel` | yes | **no** | **no** | same |
| `status` | yes | yes | yes | |
| `last` | yes | yes | yes | including `--timings` |
| `history` | yes | yes | yes | |
| `transcribe` | yes | yes | yes | |
| `run` | yes | yes | yes | on Linux foreground only, no icon |
| `restart` | **differs** | yes | yes | nothing to restart on Linux |
| `doctor` / `selftest` | yes | yes | yes | |
| `network` | yes | yes | yes | |
| `update` | yes | yes | yes | frozen builds fixed in #20 |
| `setup` / `uninstall` | yes | yes | yes | |
| `autostart` | yes | yes | yes | systemd / Startup / LaunchAgent |
| `install-hotkeys` | yes | **differs** | **differs** | GNOME only; elsewhere `run` owns the keys |
| `install-indicator` | yes | **differs** | **differs** | GNOME extension; elsewhere the icon is built in |
| `install-shims` | **differs** | yes | yes | not needed; pip puts `tacheles` on PATH |
| `profiles` / `aliases` / `fix` | yes | yes | yes | |
| `mics` / `calibrate` / `sounds` | yes | yes | yes | |
| `recordings` | yes | yes | yes | |

## The menu

Linux reads the GNOME extension; Windows and macOS read `_menu()` in each agent.

| item | Linux | Windows | macOS |
|---|---|---|---|
| Start dictation / Stop and transcribe | yes | **no** | yes (#20) |
| Cancel recording | yes | yes | yes |
| Recent transcripts (last 10, click copies) | yes | yes | yes |
| Copy last transcript | yes | yes | yes |
| Open history window | **no** | yes | yes |
| Transcribe the failed recording | **no** | yes | yes |
| Open saved recordings | yes | yes | yes |
| Test microphones | yes | **no** | **no** |
| Choose profile | yes | **no** | **no** |
| Edit settings | yes | yes | yes |
| Reload settings | **no** | yes | yes |
| Network setup | **no** | **no** | **no** |
| Quit | **differs** | yes | yes |

`Quit` on Linux disables the extension rather than ending a process, because there is no process.

## What this says to do, in order

1. **`toggle` / `start` / `stop` / `cancel` on Windows and macOS.** The only gap a user meets as a
   broken feature rather than a missing menu line: a script or a Stream Deck button that works on
   Linux fails on the other two. Needs the running agent to accept a local instruction — a unix
   socket on macOS, a named pipe on Windows — with no network involved.
2. **Start dictation on the Windows tray.** The macOS work already added it; it is the same three
   lines, and it is the item that makes the tool usable when a hotkey is taken.
3. **Network setup, everywhere.** Does not exist on any platform yet; the guide it opens is being
   written now.
4. **Open history, Transcribe the failed recording, Reload settings on Linux.** The extension talks
   to the CLI, so each is one more menu entry calling a command that already exists.
5. **Test microphones and Choose profile on Windows and macOS.** The CLI commands exist; only the
   menu entries are missing.

## Deliberate differences

Not gaps, and not to be "fixed":

- **One process versus one per press.** Linux has no background app by design: a GNOME shortcut
  starts a process per press, which is why it needs no permission to watch the keyboard.
- **`install-hotkeys` and `install-indicator`.** GNOME needs its keybindings registered and its
  extension installed; on Windows and macOS `tacheles run` owns the keys and draws its own icon.
- **Typing instead of pasting.** Wayland refuses synthetic keystrokes without a portal, so `type`
  mode is unavailable on most Linux sessions. This should be *shown and explained*, not hidden.
- **Clipboard restore.** Off everywhere by default, for the reason in `docs/`: pasting does not
  change the clipboard sequence number, so a restore cannot tell a delivered transcript from a
  dropped one.
