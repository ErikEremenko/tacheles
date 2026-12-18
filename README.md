# tacheles

Tacheles is a dictation app that learns from the corrections you make by hand. Press a shortcut,
speak, then press it again to put the text at your cursor. It corrects words that transcription often
gets wrong, including library names, identifiers and your colleagues' names.

You need an OpenAI API key or an experimental local transcription server ([docs/LOCAL.md](docs/LOCAL.md)).
On Apple Silicon Macs, [`tacheles local install`](docs/LOCAL.md#one-step-install-macos) sets up on-device dictation.
Model downloads default to `--source auto`, which tries `huggingface.co` first. If the connection
fails while downloading Qwen3, `auto` falls back to `modelscope.ai`. The installer converts the
official 4.70 GB Qwen3 checkpoint from ModelScope to 8-bit MLX on your Mac. Parakeet v3 uses
Hugging Face. Choose a host with `--source huggingface` or `--source modelscope`, or set `model_source`
under `[local]` in your config. Add `--dry-run` to preview the hosts and any conversion.

On **Linux**, you need Python 3.11+. Tacheles registers shortcuts on GNOME. On other desktops, set
them up yourself ([docs/HOTKEYS.md](docs/HOTKEYS.md)).

```bash
git clone https://github.com/ErikEremenko/tacheles && cd tacheles && ./install.sh
tacheles auth login
```

The **Windows 10/11** build is unsigned, so SmartScreen may warn you. You don't need administrator rights.

```powershell
irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex
```

The **macOS** build is unsigned and runs on Apple silicon. On Intel, install from source (see the table below).

```bash
curl -fsSL https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.sh | bash
```

## Your first dictation

Tacheles has three default shortcuts.

| | Linux | Windows | macOS |
|---|---|---|---|
| start, then stop and transcribe | Super+Space | Ctrl+Alt+Space | Ctrl+Shift+Space |
| the same, with the coding vocabulary | Super+Alt+C | Ctrl+Alt+C | Ctrl+Option+C |
| cancel (the recording is kept) | Super+Alt+Esc | Ctrl+Alt+Esc | Ctrl+Option+Esc |

Press the shortcut once and speak. Press it again, and Tacheles pastes the text at your cursor a
second or two later.

When Tacheles can't paste, it leaves the transcript on your clipboard and shows a banner telling
you to press Ctrl+V (Cmd+V on a Mac). This happens on Wayland without a portal and on macOS without
Accessibility permission.

If a shortcut is already taken, choose **Start dictation** from the tray or menu-bar icon.
`tacheles hotkeys` lists registered shortcuts, and `tacheles doctor` reports problems.

## Your technical vocabulary

A profile contains a vocabulary list and a short prompt. Tacheles comes with `general` and `coding`,
which has 127 technical keywords. Save your own profiles in
`~/.config/tacheles/profiles/`, one per file. They take precedence over the bundled profiles.

```toml
# ~/.config/tacheles/profiles/work.toml
name = "work"
inherits = "coding"                       # keeps coding's keywords and adds to them
keywords = ["Dokploy", "Tailscale", "Grafana", "idempotent"]
prompt = "Technical dictation. Keep identifiers exact."
```

You only need to teach Tacheles a correction once.

```bash
tacheles fix "coobernetties" Kubernetes     # applied from now on
tacheles aliases --check                    # finds corrections that look risky
tacheles review                             # confirm what it was unsure about
```

`fix` flags a misheard term if it's ordinary English or already in your vocabulary. That helps you
avoid applying a correction everywhere.

## What is tested and where

CI tests every change on Linux, Windows and macOS. The Windows and macOS builds have also been
installed and used on real machines.

| | Status |
|---|---|
| Linux, GNOME on Wayland or X11 | shortcuts and a top-bar indicator installed for you |
| Linux, other desktops | works; register the shortcuts yourself |
| Windows 10/11 | tray app, key in Windows Credential Manager, unsigned build |
| macOS, Apple silicon | menu-bar app, key in the login Keychain, unsigned build |
| macOS, Intel | no binary; `uv tool install git+https://github.com/ErikEremenko/tacheles` |

On macOS **only the Microphone permission is required**. Input Monitoring and Accessibility both
require an administrator password. Tacheles registers the shortcut with the window server, which
works without Input Monitoring. Without Accessibility, the transcript stays on your clipboard.

## Where your audio and text go

Each dictation sends your audio, your profile's vocabulary and its prompt to `api.openai.com` or a
local server or relay you configure. `tacheles update` checks `github.com` for the latest version
number without sending your data.

Tacheles stores transcripts in `~/.local/share/tacheles/history.jsonl` with mode `0600`. When the file
exceeds 2 MB, Tacheles keeps the newest 5000 entries. **Every recording is saved** to
`~/.local/share/tacheles/recordings`, including successful dictations. Tacheles deletes recordings
after 14 days. Set `[audio] keep_days = 0` to keep them indefinitely or choose a positive number below
14 to delete them sooner. The project has no accounts or telemetry and runs no server.

[docs/CREDENTIALS.md](docs/CREDENTIALS.md) lists what each request sends and the commands you can
use to check it. [docs/NETWORK.md](docs/NETWORK.md) covers proxies and inspected HTTPS.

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

MIT. [Erik Eremenko](https://github.com/ErikEremenko) wrote Tacheles, mostly with
[Claude Code](https://claude.com/claude-code), as the commit history shows. This README marks what's
unverified. If you find something that was never tested, please report it.

For security issues, see [SECURITY.md](SECURITY.md). Use GitHub issues for bugs and requests.
See [CONTRIBUTING.md](CONTRIBUTING.md) for patches.

*Tacheles reden* is German for talking plainly, from the Yiddish תכלית (*takhlis*), "purpose".
Pronounced **TAH-khe-les**.
