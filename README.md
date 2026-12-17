# tacheles

Dictation that knows your technical vocabulary. Press a shortcut, speak, press it again, and the
text appears where your cursor is. It corrects the words transcription usually mangles — library names,
identifiers, your colleagues' names — and learns the ones you correct by hand.

Needs an OpenAI API key, or a local transcription server
([docs/LOCAL.md](docs/LOCAL.md), experimental).
On Apple Silicon Macs, [`tacheles local install`](docs/LOCAL.md#one-step-install-macos) sets up on-device dictation.
Model downloads default to `--source auto`, which tries `huggingface.co` first. For Qwen3,
`auto` falls back to `modelscope.ai` on connection failures. ModelScope supplies the official
4.70 GB Qwen3 checkpoint, which the installer converts to 8-bit MLX on your Mac. Parakeet v3
uses Hugging Face. Choose a host with `--source huggingface` or `--source modelscope`, or
set `model_source` under `[local]` in your config. Add `--dry-run` to preview the hosts
and any conversion.

**Linux** — Python 3.11+. GNOME shortcuts are registered for you; other desktops need them set by
hand ([docs/HOTKEYS.md](docs/HOTKEYS.md)).

```bash
git clone https://github.com/ErikEremenko/tacheles && cd tacheles && ./install.sh
tacheles auth login
```

**Windows 10/11** — unsigned build, so SmartScreen may warn. No administrator rights needed.

```powershell
irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex
```

**macOS** — unsigned build for Apple silicon. On Intel, install from source (see the table below).

```bash
curl -fsSL https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.sh | bash
```

## Your first dictation

Three shortcuts are set up for you:

| | Linux | Windows | macOS |
|---|---|---|---|
| start, then stop and transcribe | Super+Space | Ctrl+Alt+Space | Ctrl+Shift+Space |
| the same, with the coding vocabulary | Super+Alt+C | Ctrl+Alt+C | Ctrl+Option+C |
| cancel (the recording is kept) | Super+Alt+Esc | Ctrl+Alt+Esc | Ctrl+Option+Esc |

Press once and speak. Press again and the text is pasted at your cursor a second or two later.

Where paste is not possible the transcript is left on the clipboard and a banner tells you to press
Ctrl+V, or Cmd+V on a Mac. That happens on Wayland without a portal, and on macOS without the
Accessibility permission.

If a shortcut is already taken, the tray or menu-bar icon has **Start dictation**, which needs no
shortcut at all. `tacheles hotkeys` prints what is registered and `tacheles doctor` says what is
wrong.

## Your technical vocabulary

A profile is a list of words you say and a short prompt. Two ship: `general`, and `coding` with
127 technical keywords. Your own go in `~/.config/tacheles/profiles/`, one file each, and shadow the
bundled ones:

```toml
# ~/.config/tacheles/profiles/work.toml
name = "work"
inherits = "coding"                       # keeps coding's keywords and adds to them
keywords = ["Dokploy", "Tailscale", "Grafana", "idempotent"]
prompt = "Technical dictation. Keep identifiers exact."
```

When something still comes out wrong, teach it once:

```bash
tacheles fix "coobernetties" Kubernetes     # applied from now on
tacheles aliases --check                    # finds corrections that look risky
tacheles review                             # confirm what it was unsure about
```

`fix` checks its own work. If the misheard form is ordinary English, or already a word in your
vocabulary, it says so rather than correcting your sentences everywhere.

## What is tested, and where

Linux, Windows and macOS are each tested in CI on every change. The Windows and macOS builds have
also been installed and used on real machines of those kinds.

| | Status |
|---|---|
| Linux, GNOME on Wayland or X11 | shortcuts and a top-bar indicator installed for you |
| Linux, other desktops | works; register the shortcuts yourself |
| Windows 10/11 | tray app, key in Windows Credential Manager, unsigned build |
| macOS, Apple silicon | menu-bar app, key in the login Keychain, unsigned build |
| macOS, Intel | no binary; `uv tool install git+https://github.com/ErikEremenko/tacheles` |

On macOS **only the Microphone permission is required**. Input Monitoring and Accessibility both
want an administrator password, so tacheles works without them: the shortcut is registered with the
window server instead of watched for, and without Accessibility the transcript waits on your
clipboard.

## Where your audio and text go

Your audio, your profile's vocabulary and its prompt go to `api.openai.com` on each dictation, or to
a local server or relay you configure instead. `tacheles update` asks `github.com` for the newest
version number and sends nothing of yours.

Transcripts are kept in `~/.local/share/tacheles/history.jsonl`, mode `0600`. Once that file passes
2 MB it is trimmed to the newest 5000 entries. **Every recording is saved** to `~/.local/share/tacheles/recordings`, successful ones
included, and deleted after 14 days. Set `[audio] keep_days = 0` to keep them indefinitely, or a
smaller number to clear them sooner. There is no account, no telemetry and no server operated by
this project.

[docs/CREDENTIALS.md](docs/CREDENTIALS.md) lists what each request carries and gives you the
commands to check it. [docs/NETWORK.md](docs/NETWORK.md) covers proxies and inspected HTTPS.

## When something goes wrong

```bash
tacheles doctor           # recorder, key, model, delivery, shortcuts, in one screen
tacheles last -c          # put the last transcript back on the clipboard
tacheles retry            # transcribe the recording that failed
tacheles network --guide  # proxy, certificate and relay settings, and what is set
```

More: [FAQ](docs/FAQ.md) · [security](SECURITY.md) · [platform differences](PARITY.md) ·
[every command and setting](docs/REFERENCE.md)

## License and credit

MIT. Written by [Erik Eremenko](https://github.com/ErikEremenko), largely with
[Claude Code](https://claude.com/claude-code) driving the keyboard. Stated plainly because it is
true and visible in the commit history. Where something here is unverified, it says so; if you find
something that was clearly never exercised, that is the failure mode worth reporting.

Security issues: [SECURITY.md](SECURITY.md). Bugs and requests: GitHub issues. Patches:
[CONTRIBUTING.md](CONTRIBUTING.md).

*Tacheles reden* is German for talking plainly, from the Yiddish תכלית (*takhlis*), "purpose".
Pronounced **TAH-khe-les**.
