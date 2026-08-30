# dictospeak

Push-to-talk dictation for Linux, powered by the OpenAI transcription API.

Press a key, talk, press it again. A second later the text is in whatever you were typing in —
your editor, a terminal, a chat box, a coding agent's prompt.

It is built for dictating *technical* text. `gpt-transcribe` accepts a `keywords` list, so dictospeak
ships editable vocabulary profiles that teach it your stack: it writes **pnpm**, **FastAPI** and
**PostgreSQL** rather than "P and PM", "fast API" and "Postgres QL".

```
Super + Space          talk, press again, text appears
Super + Alt + C        same, with coding vocabulary
Super + Alt + P        same, with your project names
Super + Alt + Esc      throw the recording away
```

At $0.0045/minute, an hour of dictation costs about 27 cents.

## Why this exists

Linux has no good system-wide dictation. Browser microphone buttons are flaky, desktop apps can't
type into other apps, and local models are either inaccurate or need a GPU. dictospeak is ~1500 lines
of Python that shells out to tools you already have (`pw-record`, `wl-copy`, `notify-send`) and
uses OpenAI for the hard part.

## Install

```bash
git clone https://github.com/ErikEremenko/dictospeak && cd dictospeak
./install.sh
```

`install.sh` creates a private virtualenv, installs dictospeak into it, and registers the GNOME
shortcuts. Then give it a key and check the setup:

```bash
dictospeak auth login      # stored in the GNOME keyring, or a 0600 file
dictospeak doctor          # explains anything that will not work, and why
```

`dictospeak doctor` is the first thing to run whenever something misbehaves. It reports your
recorder, credentials, model, delivery method, keyboard layout and hotkeys in one screen.

## How the text reaches your app

This is the genuinely hard part on Wayland, which deliberately stops one app synthesising input
into another. dictospeak has three modes, and **always writes the clipboard first** so a failure
downstream can never lose your transcript.

| Mode | What it does | Setup | Notes |
|---|---|---|---|
| `clipboard` *(default)* | Copies the text; you press Ctrl+V | none | Always works |
| `paste` | Copies, then synthesises Ctrl+V | `dictospeak setup-paste` | Needs ydotool on GNOME |
| `type` | Types the text keystroke by keystroke | `dictospeak setup-paste` | **US layout only** — see below |

**A warning about `type` mode.** ydotool emits raw US keycodes and ignores your active XKB
layout. If you have a non-US layout configured, typed text comes out mangled. dictospeak detects this
and refuses rather than producing garbage. `paste` mode is unaffected, because only the Ctrl+V
chord travels through the keyboard — the text itself goes via the clipboard.

## Seeing what it is doing

GNOME hides notification banners after a few seconds whatever expire-timeout you ask for, so a
notification cannot tell you a recording is still running. The optional top-bar indicator can:

```bash
dictospeak install-indicator     # then log out and back in
```

It shows the state in the panel — microphone when idle, a red dot and a running timer while
recording, an amber icon while transcribing, a green tick when the text is ready. Clicking it
opens your recent transcripts; clicking one copies it again, and a middle click on the icon
copies the newest without opening anything.

That list matters more than it sounds. `wl-copy` holds the clipboard in a child process, so a
session restart empties the clipboard even though the transcript was produced correctly. Nothing
is ever lost — it is in the history either way:

```bash
dictospeak last --copy       # put the most recent transcript back on the clipboard
dictospeak last -n 5         # or look at the last five
```

Audio cues are on by default. `dictospeak sounds` plays each one, and they are configurable
under `[notify]`.

## Vocabulary profiles

Profiles live in `~/.config/dictospeak/profiles/*.toml` and shadow the bundled ones.

```toml
name = "coding"
language = "en"
prompt = """
Technical software-development dictation. Keep technical terms in canonical casing.
"""
keywords = ["pnpm", "FastAPI", "PostgreSQL", "Polymarket", "CLOB"]
```

`inherits = "coding"` merges another profile's keywords, which is how the bundled `projects`
profile extends `coding` with repository names.

```bash
dictospeak profiles              # list them
dictospeak toggle -p coding      # use one for a single dictation
```

## Safety and cost

- **Auto-stop.** A forgotten recording stops itself after `audio.max_seconds` (default 5 minutes)
  and transcribes what it captured. Set `max_seconds_action = "discard"` to spend nothing
  instead, or `max_seconds = 0` to disable.
- **Silence guard.** An all-silent recording is never uploaded, so a muted mic costs nothing.
- **Spend tracking.** `dictospeak history --totals` shows minutes dictated and estimated cost.

## Commands

```
dictospeak toggle [-p PROFILE]   start, or stop and transcribe
dictospeak cancel                discard the current recording
dictospeak status                is it recording?
dictospeak transcribe FILE       transcribe an existing audio file
dictospeak doctor                check everything
dictospeak models                transcription models your key can use
dictospeak history [--totals]    recent transcripts and spend
dictospeak config edit           edit the config
dictospeak install-hotkeys       register GNOME shortcuts
dictospeak uninstall-hotkeys     remove them and restore GNOME's originals
```

## Hotkeys and your input-source switcher

GNOME ships `Super+Space` bound to *switch input source*. Rather than leaving you without a
layout switcher, `dictospeak install-hotkeys` moves that binding to the Windows-style **Shift+Alt**
and records the original. `dictospeak uninstall-hotkeys` puts it back exactly as it was.

Shortcuts are appended to your existing custom shortcuts, never overwritten.

## Support

| | |
|---|---|
| GNOME / Wayland | Fully supported, including hotkey installation |
| GNOME / X11 | Supported; `xdotool` gives auto-paste |
| KDE, sway, Hyprland | Core works; bind the commands yourself (`docs/HOTKEYS.md`) |
| Recording | `pw-record`, `parecord` or `arecord` — whichever you have |

## Configuration

`dictospeak config init` writes a fully commented file with every default. Highlights:

```toml
[general]
profile = "coding"        # default vocabulary profile
output_mode = "auto"      # auto | clipboard | paste | type

[openai]
model = "gpt-transcribe"  # $0.0045/min; falls back if unavailable to your key

[audio]
max_seconds = 300         # auto-stop safety limit
silence_rms = 30          # below this, do not bother uploading

[postprocess]
enabled = false           # optional second pass to tidy punctuation
```

## License

MIT — see [LICENSE](LICENSE). Contributions welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).
