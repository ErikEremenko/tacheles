# tacheles

**Dictation that speaks your stack.** Push a key, talk, push again. The text lands where you were
typing. Built for developers who dictate prompts to coding agents all day and are tired of
transcription that mangles every identifier.

*Tacheles reden* is German, from the Yiddish **תכלית** *takhlis*, "purpose". It means talking
plainly and getting to the point. Pronounced **TAH-khe-les**.

---

### It knows your vocabulary

General speech models have never heard of your stack. tacheles has.

![Correcting technical vocabulary](docs/media/vocabulary.gif)

`fast API` → `FastAPI`. `red is` → `Redis`. `post gres SQL` → `PostgreSQL`. None of that is
guesswork. It sends your vocabulary with every request, then corrects what comes back against that
same list.

### It learns the rest

The jargon no model could guess, you teach once. It sticks, permanently, and it is applied
deterministically, not re-guessed each time.

```
tacheles fix 'P and PM' pnpm      # said once, corrected forever
tacheles review                   # confirm what it was unsure about
```

Every automatic correction is inspectable, and anything it is not certain about is *suggested*
rather than silently applied. It never rewrites a real word behind your back.

### It speaks more than one language, mid-sentence

![Three languages in one sentence](docs/media/multilingual.gif)

English, German and Russian in a single breath, each kept in its own script. Declare the languages
you actually mix and rare-word accuracy measurably improves.

### It can run entirely on your machine

Point it at a local whisper.cpp, faster-whisper or Speaches server and **no audio leaves your
computer at all**. The vocabulary and learning layers work exactly the same, and they matter
more, because small local models are worse at rare terms rather than better.

```toml
[transcription]
backend = "local"
```

See [docs/LOCAL.md](docs/LOCAL.md) for setup, and for an honest account of what you trade away.

---

## Why not just use the dictation built into your editor?

Because it was not built for this. Dictation bundled into AI tools tends to transcribe
*everything*: every "um", every false start, every repeated word. You get a wall of text and then
have to edit it. And none of it knows what `pnpm` is.

tacheles takes the opposite position on both counts:

| | Built-in dictation | tacheles |
|---|---|---|
| Filler words | Transcribed verbatim | Dropped, while keeping how you actually talk |
| Your jargon | Guessed phonetically | Sent as vocabulary, then corrected against it |
| Getting it wrong twice | Every time | Teach it once, never again |
| Mixed languages | Usually one language wins | Each kept in its own script |
| Where your audio goes | Their servers | OpenAI, or nowhere but your own machine |

## Why this exists

I spend most of my working day writing prompts for coding agents. Building
[PolySimulator](https://polysimulator.com), a paper-trading platform for Polymarket prediction
markets, my team runs a lot of agents in parallel. The thing that slows that down is not the
agents. It is me, typing. A good prompt for a coding agent is three or four paragraphs of precise
context, and typing that out ten times a day is the bottleneck.

Dictating it is five times faster. But dictation on Linux was the problem: browser microphone
buttons are flaky, desktop apps cannot type into other apps, and local models either need a GPU or
mangle every technical term. Every dictation tool that got this right turned out to be macOS-only.
I found that out the hard way while searching for a name, because the good ones were already taken
by macOS dictation apps.

The specific failure that made this worth building: general transcription writes "P and PM" for
`pnpm`, "fast API" for `FastAPI`, and turns a colleague's name into something unrecognisable. When
half your sentences contain identifiers, that is not a minor annoyance. It means retyping the
transcript. So tacheles sends a vocabulary list with every request, and then corrects what comes
back against that same vocabulary, learning the corrections you confirm.

It is ~3,700 lines of Python that shells out to tools you already have (`pw-record`, `wl-copy`,
`notify-send`) and uses OpenAI for the hard part.

*Tacheles*, from the Yiddish **תכלית** *takhlis*, "purpose", is the German idiom for talking
plainly and getting to the point. *Tacheles reden.* Pronounced **TAH-khe-les**.

## Install

```bash
git clone https://github.com/ErikEremenko/tacheles && cd tacheles
./install.sh
```

`install.sh` creates a private virtualenv, installs tacheles into it, and registers the GNOME
shortcuts. Then give it a key and check the setup:

```bash
tacheles auth login      # stored in the GNOME keyring, or a 0600 file
tacheles doctor          # explains anything that will not work, and why
```

Your key never leaves your machine except in requests to OpenAI. Nobody involved in this project
receives it, and [docs/CREDENTIALS.md](docs/CREDENTIALS.md) shows you how to verify that rather
than take it on trust. It also covers using a secret manager (Bitwarden Secrets Manager, pass,
1Password, gopass) instead of storing the key at all.

`tacheles doctor` is the first thing to run whenever something misbehaves. It reports your
recorder, credentials, model, delivery method, keyboard layout and hotkeys in one screen.

## How the text reaches your app

This is the genuinely hard part on Wayland, which deliberately stops one app synthesising input
into another. tacheles has three modes, and **always writes the clipboard first** so a failure
downstream can never lose your transcript.

| Mode | What it does | Setup | Notes |
|---|---|---|---|
| `clipboard` *(default)* | Copies the text; you press Ctrl+V | none | Always works |
| `paste` | Copies, then synthesises Ctrl+V | `tacheles setup-paste` | Needs ydotool on GNOME |
| `type` | Types the text keystroke by keystroke | `tacheles setup-paste` | **US layout only**, see below |

**A warning about `type` mode.** ydotool emits raw US keycodes and ignores your active XKB
layout. If you have a non-US layout configured, typed text comes out mangled. tacheles detects this
and refuses rather than producing garbage. `paste` mode is unaffected, because only the Ctrl+V
chord travels through the keyboard, and the text itself goes via the clipboard.

## Seeing what it is doing

GNOME hides notification banners after a few seconds whatever expire-timeout you ask for, so a
notification cannot tell you a recording is still running. The optional top-bar indicator can:

```bash
tacheles install-indicator     # then log out and back in
```

It shows the state in the panel: microphone when idle, a red dot and a running timer while
recording, an amber icon while transcribing, a green tick when the text is ready. Clicking it
opens your recent transcripts; clicking one copies it again, and a middle click on the icon
copies the newest without opening anything.

That list matters more than it sounds. `wl-copy` holds the clipboard in a child process, so a
session restart empties the clipboard even though the transcript was produced correctly. Nothing
is ever lost, because it is in the history either way:

```bash
tacheles last --copy       # put the most recent transcript back on the clipboard
tacheles last -n 5         # or look at the last five
```

Audio cues are on by default. `tacheles sounds` plays each one, and they are configurable
under `[notify]`.

## Vocabulary profiles

Profiles live in `~/.config/tacheles/profiles/*.toml` and shadow the bundled ones.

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
tacheles profiles              # list them
tacheles toggle -p coding      # use one for a single dictation
```

## Safety and cost

- **Auto-stop.** A forgotten recording stops itself after `audio.max_seconds` (default 5 minutes)
  and transcribes what it captured. Set `max_seconds_action = "discard"` to spend nothing
  instead, or `max_seconds = 0` to disable.
- **Silence guard.** An all-silent recording is never uploaded, so a muted mic costs nothing.
- **Spend tracking.** `tacheles history --totals` shows minutes dictated and estimated cost.

## Commands

```
tacheles toggle [-p PROFILE]   start, or stop and transcribe
tacheles cancel                discard the current recording
tacheles status                is it recording?
tacheles transcribe FILE       transcribe an existing audio file
tacheles doctor                check everything
tacheles models                transcription models your key can use
tacheles history [--totals]    recent transcripts and spend
tacheles config edit           edit the config
tacheles install-hotkeys       register GNOME shortcuts
tacheles uninstall-hotkeys     remove them and restore GNOME's originals
```

## Hotkeys and your input-source switcher

GNOME ships `Super+Space` bound to *switch input source*. Rather than leaving you without a
layout switcher, `tacheles install-hotkeys` moves that binding to the Windows-style **Shift+Alt**
and records the original. `tacheles uninstall-hotkeys` puts it back exactly as it was.

Shortcuts are appended to your existing custom shortcuts, never overwritten.

## Support

| | |
|---|---|
| GNOME / Wayland | Fully supported, including hotkey installation |
| GNOME / X11 | Supported; `xdotool` gives auto-paste |
| KDE, sway, Hyprland | Core works; bind the commands yourself (`docs/HOTKEYS.md`) |
| Recording | `pw-record`, `parecord` or `arecord`, whichever you have |

## Configuration

`tacheles config init` writes a fully commented file with every default. Highlights:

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

## How this was built

Written by [Erik Eremenko](https://github.com/ErikEremenko), largely with
[Claude Code](https://claude.com/claude-code) driving the keyboard. I am stating that plainly
because it is true and because you can see it in the commit history anyway. A project about
dictating to AI agents that hid its own use of them would be a bit ridiculous.

What that means for you as a user or contributor: every design decision here was tested against
this machine rather than assumed, and the awkward findings are documented rather than smoothed
over: the ~100 ms clipboard wait, the refusal to type on non-US layouts, the German compound word
that silently inverted meaning. Where something is unverified, it says so.

If you find something that was clearly never exercised, open an issue. That is the failure mode
worth watching for, and I would rather hear about it.

## License

MIT. See [LICENSE](LICENSE). Contributions welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).
