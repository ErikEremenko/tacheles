# tacheles

Tacheles is a dictation tool that uses your technical vocabulary. Press a shortcut and speak. Press
it again when you're done, and the text appears at your cursor. Tacheles corrects words that often
come out wrong in transcription, such as library names, identifiers and your colleagues' names.
It learns from your manual corrections.

You'll need an OpenAI API key or a local transcription server
([docs/LOCAL.md](docs/LOCAL.md), experimental).

**Linux**

Requires Python 3.11+. On GNOME, tacheles registers the shortcuts for you. On other desktops, set
them up by hand ([docs/HOTKEYS.md](docs/HOTKEYS.md)).

```bash
git clone https://github.com/ErikEremenko/tacheles && cd tacheles && ./install.sh
tacheles auth login
```

**Windows 10/11**

The build is unsigned, so SmartScreen may warn you. No administrator rights are needed.

```powershell
irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex
```

**macOS**

The build for Apple silicon is unsigned. On Intel, install from source using the command in the
table below.

```bash
curl -fsSL https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.sh | bash
```

## Your first dictation

There are three default shortcuts.

| | Linux | Windows | macOS |
|---|---|---|---|
| start, then stop and transcribe | Super+Space | Ctrl+Alt+Space | Ctrl+Shift+Space |
| start, then stop and transcribe with the coding vocabulary | Super+Alt+C | Ctrl+Alt+C | Ctrl+Option+C |
| cancel (the recording is kept) | Super+Alt+Esc | Ctrl+Alt+Esc | Ctrl+Option+Esc |

Press the shortcut once and speak. Press it again, and the text is pasted at your cursor a second
or two later.

If tacheles can't paste the transcript, it leaves it on the clipboard. A banner tells you to press
Ctrl+V, or Cmd+V on a Mac. This happens on Wayland without a portal and on macOS without
Accessibility permission.

If a shortcut is already taken, choose **Start dictation** from the tray or menu-bar icon.
`tacheles hotkeys` shows which shortcuts are registered. `tacheles doctor` helps diagnose problems.

## Your technical vocabulary

A profile contains a list of words you use and a short prompt. Tacheles comes with `general` and
`coding`. The `coding` profile has 127 technical keywords. Put your own profiles in
`~/.config/tacheles/profiles/`, with one file per profile. Your profiles take precedence over
bundled profiles of the same name.

```toml
# ~/.config/tacheles/profiles/work.toml
name = "work"
inherits = "coding"                       # keeps coding's keywords and adds to them
keywords = ["Dokploy", "Tailscale", "Grafana", "idempotent"]
prompt = "Technical dictation. Keep identifiers exact."
```

When a word comes out wrong, you only need to teach tacheles the correction once.

```bash
tacheles fix "coobernetties" Kubernetes     # applied from now on
tacheles aliases --check                    # finds corrections that look risky
tacheles review                             # confirm what it was unsure about
```

`fix` checks the misheard form first. If it is ordinary English or already a word in your
vocabulary, `fix` tells you instead of replacing it in every dictation.

## What is tested, and where

CI tests Linux, Windows and macOS on every change. The Windows and macOS builds have also been
installed and used on real machines.

| | Status |
|---|---|
| Linux, GNOME on Wayland or X11 | shortcuts and a top-bar indicator installed for you |
| Linux, other desktops | works, with manual shortcut registration |
| Windows 10/11 | tray app, key in Windows Credential Manager, unsigned build |
| macOS, Apple silicon | menu-bar app, key in the login Keychain, unsigned build |
| macOS, Intel | no binary; `uv tool install git+https://github.com/ErikEremenko/tacheles` |

On macOS, **only the Microphone permission is required**. Input Monitoring and Accessibility both
require an administrator password. Tacheles works without Input Monitoring by registering the
shortcut with the window server. Without Accessibility, the transcript stays on your clipboard.

## Where your audio and text go

On each dictation, tacheles sends your audio along with your profile's vocabulary and prompt to
`api.openai.com`. If you've configured a local server or relay, it sends them there. `tacheles update`
asks `github.com` for the latest version number. The update request sends none of your data.

Tacheles saves transcripts in `~/.local/share/tacheles/history.jsonl` with mode `0600`. When the file
grows past 2 MB, tacheles trims it to the newest 5000 entries. **Every recording is saved** to
`~/.local/share/tacheles/recordings`, even when transcription succeeds. Recordings are deleted after
14 days. Set `[audio] keep_days = 0` to keep them indefinitely, or set a shorter retention period to
delete them sooner. Tacheles has no accounts or telemetry. The project doesn't run a server.

[docs/CREDENTIALS.md](docs/CREDENTIALS.md) lists what each request sends and shows how to check from
the command line. [docs/NETWORK.md](docs/NETWORK.md) covers proxies and inspected HTTPS.

## When something goes wrong

```bash
tacheles doctor           # recorder, key, model, delivery, shortcuts, in one screen
tacheles last -c          # put the last transcript back on the clipboard
tacheles retry            # transcribe the recording that failed
tacheles network --guide  # proxy, certificate and relay settings, and what is set
```

[FAQ](docs/FAQ.md) · [security](SECURITY.md) · [platform differences](PARITY.md) ·
[every command and setting](docs/REFERENCE.md)

## License and credit

MIT. Written by [Erik Eremenko](https://github.com/ErikEremenko), with
[Claude Code](https://claude.com/claude-code) doing most of the typing, as recorded in the commit
history. The README marks unverified details. If you find something that clearly hasn't been
tested, please report it.

Report security issues as described in [SECURITY.md](SECURITY.md). File bugs and requests in GitHub
issues. For patches, see [CONTRIBUTING.md](CONTRIBUTING.md).

*Tacheles reden* is German for talking plainly, from the Yiddish תכלית (*takhlis*), "purpose".
Pronounced **TAH-khe-les**.
