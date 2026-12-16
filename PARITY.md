# Feature parity across Linux, Windows and macOS

The same command and the same menu item should do the same thing on every platform. Where a
platform genuinely cannot do something, the item stays visible and says why — never silently
missing.

Read from the code on 15.12.2026 and corrected on 16.12.2026, the second time after testing each
command rather than reading its registration. Items marked with a pull request
number arrive with it; everything else is in 0.3.10.

**Linux** means a GNOME session with the bundled Shell extension; **Windows** and **macOS** mean the
`tacheles run` background app with its tray or menu-bar icon.

Legend: **yes** works · **differs** deliberately not the same thing, with the reason given

## The architectural difference everything else follows from

On Linux there is no background app. A GNOME shortcut runs `tacheles toggle` once per press, so
each press is its own process and the recording lives in a state file between them. On Windows and
macOS one `tacheles run` process owns the keyboard hook, the microphone and the icon, and a second
process cannot reach into it.

That is why the four commands below used to refuse on two platforms out of three — the one real
gap, as against the menu entries that were simply never added twice. #23 closes it: the running app
now accepts a local instruction, so the commands mean the same thing everywhere while the
architecture underneath stays different, which it should, because it is different for a good reason
on each side.

## Commands

| | Linux | Windows | macOS | note |
|---|---|---|---|---|
| `toggle` | yes | yes (#23) | yes (#23) | forwarded to the running app over a local socket or pipe |
| `start` | yes | yes (#23) | yes (#23) | same |
| `stop` | yes | yes (#23) | yes (#23) | same, transcript included |
| `cancel` | yes | yes (#23) | yes (#23) | same |
| `status` | yes | yes | yes | |
| `last` | yes | yes | yes | including `--timings` |
| `history` | yes | yes | yes | |
| `transcribe` | yes | yes | yes | |
| `run` | **differs** | yes | yes | does not exist on Linux: there is no background app |
| `restart` | **differs** | yes | yes | nothing to restart on Linux |
| `doctor` / `selftest` | yes | yes | yes | |
| `network` | yes | yes | yes | |
| `update` | yes | yes | yes | frozen builds fixed in #20 |
| `setup` | **differs** | yes | yes | not on Linux; the installer runs `auth login` and `install-hotkeys` |
| `uninstall` | yes | yes | yes | |
| `autostart` | yes | yes | yes | systemd / Startup / LaunchAgent |
| `install-hotkeys` | yes | **differs** | **differs** | GNOME only; elsewhere `run` owns the keys |
| `install-indicator` | yes | **differs** | **differs** | GNOME extension; elsewhere the icon is built in |
| `install-shims` | **differs** | yes | yes | not needed; pip puts `tacheles` on PATH |
| `profiles` / `aliases` / `fix` | yes | yes | yes | |
| `mics` / `calibrate` / `sounds` | yes | yes | yes | |
| `recordings` | yes | yes | yes | |

## The menu

Linux reads the GNOME extension; Windows and macOS read `_menu()` in each agent.

Every item is declared once, in `tacheles/menu.py`. The parity test walks that table and the GNOME
extension's `menu.json` is generated from it, so a platform cannot quietly lose an entry — which is
exactly how *Start dictation* came to exist on macOS and not on Windows.

| item | Linux | Windows | macOS |
|---|---|---|---|
| Start dictation / Stop and transcribe | yes | yes (#24) | yes (#20) |
| Cancel recording | yes | yes | yes |
| Recent transcripts (last 10, click copies) | yes | yes | yes |
| Copy last transcript | yes | yes | yes |
| Open history window | yes (#25) | yes | yes |
| Transcribe the failed recording | yes (#25) | yes | yes |
| Open saved recordings | yes | yes | yes |
| Test microphones | yes | **differs** | **differs** |
| Choose profile | yes | **differs** | **differs** |
| Edit settings | yes | yes | yes |
| Network setup | yes (#25) | yes (#24) | yes (#24) |
| Reload settings | **differs** | yes | yes |
| Quit | **differs** | yes | yes |

Four of those are deliberate differences rather than gaps, and `tacheles/menu.py` records the
reason beside each so nobody "fixes" one later:

- **Reload settings** is not needed on Linux. Every hotkey press starts a new process that reads
  the config, so an edit is already in effect — there is nothing to reload. *(This table said
  "missing" until #25; it was wrong.)*
- **Quit** on Linux disables the extension rather than ending a process, because there is no
  process.
- **Test microphones** and **Choose profile** are GNOME-only: on Windows and macOS each profile has
  its own hotkey, and `tacheles mics` covers the other.

## What was done about it

1. **`toggle` / `start` / `stop` / `cancel` on Windows and macOS** — #23. The only gap a user met
   as a broken feature rather than a missing menu line: a script or a Stream Deck button that
   worked on Linux failed on the other two. The running agent now accepts a local instruction over
   a unix socket or a named pipe, with no network involved and nothing it can be asked but four
   verbs.
2. **Start dictation on the Windows tray, and Network setup everywhere** — #24.
3. **Open history, Transcribe the failed recording and Network setup on Linux** — #25, along with
   the single table that all three menus are now checked against.
4. **Test microphones and Choose profile** turned out to be deliberate differences, not gaps. See
   the menu table above.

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
