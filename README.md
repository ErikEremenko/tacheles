# tacheles

**Dictation that speaks your stack.** Push a key, talk, push again. The text lands where you were
typing. For developers who would explain the whole thing to their coding agent if writing it out
were not such an effort, and who are tired of transcription that mangles every identifier.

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

It also ships with corrections for manglings that no vocabulary hint fixes, because what the model
heard is nothing like the right word: `P and PM` for `pnpm`, `Griffana` for `Grafana`, `item
potent` for `idempotent`, `cloud code` for `Claude Code`. Those work on a fresh install, and your
own always take precedence.

Every automatic correction is inspectable, and anything it is not certain about is *suggested*
rather than silently applied. It never rewrites a real word behind your back.

### It speaks more than one language, mid-sentence

![Three languages in one sentence](docs/media/multilingual.gif)

English, German and Russian in a single breath, each kept in its own script, with no setting
required. Declaring the languages you mix is supported and harmless, but in testing here it made
no measurable difference: Russian came back in correct Cyrillic even when only English was
declared.

### It can run entirely on your machine

Point it at a local whisper.cpp, faster-whisper or Speaches server and **no audio leaves your
computer at all**. The vocabulary and learning layers work exactly the same, and they matter
more, because small local models are worse at rare terms rather than better.

The wiring is a config change and the endpoint is a standard four servers implement, but this
path has not yet been run end to end by anyone. See [LOCAL.md](docs/LOCAL.md#status-built-not-yet-proven).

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

The bottleneck in working with coding agents is not typing speed. It is the small, constant
reluctance to explain something properly.

You know the shape of what you want. Writing it out means four paragraphs of context: what the
code does now, what it should do instead, which edge case bit you last time, what not to touch.
Every one of those paragraphs has a cost, and when you are tired or in the middle of something
else you pay it by writing less. You send three lines instead of thirty, the agent guesses at the
rest, and you spend the afternoon correcting work that would have been right if you had just said
the whole thing.

Speaking it costs almost nothing. So you say the whole thing, first time.

That is the actual win, and it is not about words per minute. Building
[PolySimulator](https://polysimulator.com), a paper-trading platform for Polymarket prediction
markets, we run a lot of agents at once. The scarce resource is not keystrokes, it is attention:
holding the architecture in your head, reading what came back, judging whether it is right,
deciding what happens next. Composing precise English is a tax on exactly that attention. Paying
it ten times a day leaves less of you for the parts that actually need a person.

Which is what the name is about. *Tacheles reden* means saying the thing plainly and getting on
with it, with no throat-clearing and no working up to it. Say what you want; let the work start.

There was one thing standing in the way on Linux. Dictation here is bad. Browser microphone
buttons are flaky, desktop apps cannot type into other apps on Wayland, and local models either
want a GPU or mangle every technical term. Every tool that got this right turned out to be
macOS-only, which I discovered the hard way while looking for a name: the good ones were already
taken by macOS dictation apps.

And general transcription mangles developer speech specifically. It writes "P and PM" for `pnpm`,
"fast API" for `FastAPI`, "red is" for `Redis`, and turns a colleague's name into something
unrecognisable. When half your sentences carry identifiers, that is not a small annoyance, because
fixing the transcript costs more than typing it would have. The friction comes straight back, just
somewhere else.

So tacheles sends your vocabulary with every request, corrects what comes back against that same
vocabulary, and permanently learns whatever you tell it once. The point is that dictating stays
cheaper than typing all the way through, including the proofreading.

It is ~3,700 lines of Python that shells out to tools you already have (`pw-record`, `wl-copy`,
`notify-send`) and uses OpenAI, or a local Whisper server, for the hard part.

*Tacheles*, from the Yiddish **תכלית** *takhlis*, "purpose", is the German idiom for talking
plainly and getting to the point. *Tacheles reden.* Pronounced **TAH-khe-les**.

## Install

On Linux (Windows is one line of PowerShell, see [Windows](#windows); macOS one line of bash, see [macOS](#macos)):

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

## Installing where binaries are blocked

### The pure-Python route

If your machine blocks unknown executables — a work laptop usually does — install tacheles as
ordinary Python instead. This ships no new binary of its own and runs under a `python.exe` the
machine already permits, which is often the only route that works:

```powershell
uv tool install git+https://github.com/ErikEremenko/tacheles@v0.3.1
# or, with pipx:
pipx install git+https://github.com/ErikEremenko/tacheles@v0.3.1
```

It needs Python 3.11 or newer. Then `tacheles setup` as usual.

Two honest caveats. The command shim that `uv` and `pipx` create is itself a small executable, so
a policy that blocks by path may still object — but it costs nothing to find out. And if your
machine blocks software by administrator policy rather than by reputation, nothing on this page
helps: the prompt to look for is *"This app has been blocked by your system administrator"* or one
asking for an administrator login, and the answer to both is to ask whoever set that policy.

## Windows

One line in PowerShell. It needs no administrator rights and no Python, because what it installs is
a single self-contained `tacheles.exe`:

```powershell
irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex
```

It installs the self-contained build, **checks that the build actually works on this machine**,
and falls back to a Python install if it does not — a blocked executable, or a DLL it cannot load.
Force the Python route with `$env:TACHELES_MODE = 'python'` first; it installs no new executable
of ours at all, which is the route to take on a managed machine.

That puts `tacheles.exe` in `%LOCALAPPDATA%\Programs\Tacheles`, adds it to your PATH, creates a
Start-menu entry and a shortcut in your Startup folder, and runs `tacheles setup`. Setup asks once
for your OpenAI API key (the input is hidden), checks it with one free API call, stores it in
Windows Credential Manager and starts tacheles. If `OPENAI_API_KEY` is set in your environment it
is used instead, and the key is never written to a file.

Then, in any application:

| Keys | |
|---|---|
| **Ctrl+Alt+Space** | start recording; press again to transcribe and paste at the cursor |
| **Ctrl+Alt+C** | the same, with the coding vocabulary |
| **Ctrl+Alt+Esc** | cancel; the recording is kept |

The text is pasted through the clipboard, and a second later whatever you had copied before is put
back. Short tones mark start, done, cancel and failure, and the tray icon turns red while
recording. Windows 11 hides a new tray icon behind the ^ arrow; drag it onto the taskbar to keep it
in sight. Its menu copies the last transcript again, transcribes a failed recording, and opens the
settings.

Change the keys under `[hotkeys]` with `tacheles config edit`, then choose *Reload settings* in the
tray menu. `tacheles doctor` checks the microphone, the keyboard hook, the key and the connection
to OpenAI. Everything else in this README (profiles, `fix`, `review`, `recordings`, `retry`,
`history`) works the same. Recording happens inside the background app, so `toggle`, `start`,
`stop` and `cancel` are the hotkeys' job on Windows rather than commands.

To uninstall:

```powershell
tacheles uninstall            # --dry-run first if you want to see what it would remove
```

That stops the running copy and removes the install directory, the Start-menu and Startup
shortcuts and the PATH entry — the four things the installer created. Settings, history and saved
recordings are kept; `tacheles uninstall --all` removes those too, and `tacheles auth logout`
removes the key from Credential Manager.

**Worth doing before installing a different copy.** The Startup shortcut keeps launching whatever
is in that directory at every login, and whichever copy starts first owns the global hotkey. An
old build left there will take Ctrl+Alt+Space and fail on every press while a newly installed one
sits idle looking healthy. `tacheles doctor` now names which copy is holding the hotkey.

Worth knowing before you use it on a work machine:

- **The exe is not code-signed, and the installer does not hide that.** The first time it runs,
  Windows says *"Windows protected your PC"*; choose *More info*, then *Run anyway* if you are
  happy to. Earlier versions of the installer cleared the downloaded-from-the-internet mark for
  you — that has been removed, because stripping that mark is itself something security software
  watches for, and the decision is yours rather than an installer's. On a managed machine, the
  right answer to that prompt is often not to; see *Installing where binaries are blocked* above.
- **Antivirus may flag it.** To see the hotkey whatever application has focus, tacheles installs a
  global keyboard hook, which is also what keyloggers do, so corporate security software may block
  or quarantine it. It only checks whether a configured chord was pressed, keeps nothing it sees,
  and swallows only the last key of a chord.
- **Your audio goes to OpenAI**, as on Linux, together with your vocabulary profile. Check your
  employer's policy on sending work conversations to a third-party API before you dictate anything
  confidential, or use the [local backend](docs/LOCAL.md).
- **Applications running as administrator** receive neither the hotkey nor the paste: Windows does
  not let an ordinary program send input to an elevated one. `tacheles last -c` puts the
  transcript back on the clipboard.
- **No spell checker.** On Linux, hunspell decides whether an unfamiliar word may be corrected
  automatically. There is none on Windows, so those corrections are only suggested for `tacheles
  review`; your own aliases and the built-in ones still apply automatically.
- **Behind a corporate proxy**, run `tacheles network` — it checks the name, the port, the proxy
  and the certificate separately and names the one that failed. Set the proxy with
  `tacheles network --set-proxy`, not by exporting `HTTPS_PROXY`: the Startup shortcut does not
  inherit a shell's environment, so that makes setup succeed and every hotkey press fail. See
  [docs/NETWORK.md](docs/NETWORK.md).

Status: built and unit-tested on GitHub's Windows runners, with the microphone and keyboard faked
because the runners have neither. It has not yet been run on a real Windows machine. If yours is
the first, an issue saying how it went is genuinely useful.

## macOS

One line, no administrator rights and no Python, because what it installs is a single
self-contained binary:

```bash
curl -fsSL https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.sh | bash
```

That puts `tacheles` in `~/.local/bin`, adds the directory to your PATH if it is not there
already, and runs `tacheles setup`. Setup asks once for
your OpenAI API key (the input is hidden), checks it with one free API call, stores it in your
login Keychain, registers a login item so tacheles comes back after a restart, and starts it. If
`OPENAI_API_KEY` is set in your environment it is used instead, and the key is never written to a
file.

Then, in any application:

| Keys | |
|---|---|
| **Ctrl+Shift+Space** | start recording; press again to transcribe and paste at the cursor |
| **Ctrl+Option+C** | the same, with the coding vocabulary |
| **Ctrl+Option+Esc** | cancel; the recording is kept |

Not Ctrl+Option+Space, which Windows uses, because macOS has already taken it for *select next
input source* — along with Ctrl+Space, Cmd+Space and Ctrl+Cmd+Space. A global hotkey swallows the
key it matches, so binding one of those would break it everywhere.

The text is pasted through the clipboard, and a second later whatever text you had copied before is
put back. Short tones mark start, done, cancel and failure, and the menu-bar icon turns red while
recording. Its menu copies the last transcript again, transcribes a failed recording, and opens the
settings.

Change the keys under `[hotkeys]` with `tacheles config edit`, then choose *Reload settings* in the
menu. `tacheles doctor` checks the permissions, the microphone, the event tap, the key and the
connection to OpenAI. Everything else in this README (profiles, `fix`, `review`, `recordings`,
`retry`, `history`) works the same. Recording happens inside the background app, so `toggle`,
`start`, `stop` and `cancel` are the hotkeys' job here rather than commands.

### Permissions: one is needed, two are improvements

**Only Microphone is required**, and macOS prompts for it the first time tacheles records. The
other two each want an administrator password, which a company-managed Mac will not give you, so
tacheles works without them and `tacheles doctor` reports them as optional rather than as errors.

| System Settings > Privacy & Security | Needed? | Without it |
|---|---|---|
| **Microphone** | **yes** | Core Audio hands over a stream of digital silence. No error, no warning |
| **Input Monitoring** | no | The hotkey is registered with the window server instead, which covers every shortcut tacheles ships. Only a chord that cannot be registered needs this |
| **Accessibility** | no | Cmd+V cannot be sent, so the transcript is left on the clipboard and the banner says to paste it |

If a hotkey is taken by another application, the menu-bar icon has **Start dictation / Stop and
transcribe**, which needs no permission at all.

To uninstall:

```bash
tacheles uninstall            # --dry-run to see what it would remove
```

That stops the running copy, removes the login item, the binary and the symlink on your PATH.
Settings, history and saved recordings are kept; `tacheles uninstall --all` removes those too, and
`tacheles auth logout` removes the key from the Keychain. The PATH line the installer added to
your shell profile is left for you to remove.

Worth knowing before you use it on a work machine:

- **The binary is not signed or notarised, and the installer never clears the quarantine flag.**
  Whether macOS blocks it depends on how it reached your Mac, so the installer checks and tells
  you which case you are in rather than assuming:
  - **Installed with the `curl` line above:** no prompt. The quarantine flag is attached by the
    application that downloads a file, and the Unix networking tools are not among them, so there
    is nothing to allow. An Apple silicon binary still has to carry at least an ad-hoc signature
    to run at all, and PyInstaller applies one at build time.
  - **Downloaded from the releases page in a browser and expanded by double-clicking:**
    quarantined, and so is every file inside the folder. Gatekeeper refuses it the first time;
    allow it under *System Settings > Privacy & Security*, which offers *Open Anyway*. That covers
    the file you launched, and you may be asked again as the bundled libraries load.
    `xattr -dr com.apple.quarantine ~/.local/share/tacheles/app` clears the whole folder at once,
    which is your call: it drops macOS's record that those files came from the internet, for every
    file in that folder. The installer will not do it for you, for the same reason as on Windows —
    that is your decision, not an installer's — and on a managed machine the right answer is often
    not to allow the binary at all.

  Either way, once macOS lets it run, finish with `tacheles setup`. Apple silicon only — on an
  Intel Mac use *Installing where binaries are blocked* above.
- **On a company-managed Mac, only the microphone permission is needed.** Input Monitoring and
  Accessibility both ask for an administrator password, which a managed Mac will not give you.
  Neither is required:
  - The hotkey is **registered with the window server** rather than watched for. The window server
    delivers only that one chord, so there is nothing to observe and nothing to permit. Every
    shortcut tacheles ships works this way. A chord that cannot be registered falls back to the
    keyboard tap, which does need Input Monitoring.
  - Without Accessibility, tacheles cannot press Cmd+V for you, so the transcript is **left on the
    clipboard** and the banner says to paste it yourself.
  - The menu-bar icon has **Start dictation / Stop and transcribe**, which works with no hotkey at
    all.

  `tacheles doctor` reports both as *optional* and says what happens without them, rather than as
  errors you cannot fix.
- **Security software may flag it.** Where the keyboard tap is used — only for a chord that cannot
  be registered — tacheles installs a CGEvent tap, which is also what keyloggers do. It only checks
  whether a configured chord was pressed, keeps nothing it sees, and swallows only the last key of
  a chord. Registered hotkeys involve no tap at all.
- **Your audio goes to OpenAI**, as on Linux, together with your vocabulary profile. Check your
  employer's policy before dictating anything confidential, or use the
  [local backend](docs/LOCAL.md).
- **Password fields take the whole keyboard.** macOS secure input blocks every tap while one is
  focused, so the hotkey will not fire there. That is the operating system protecting you.
- **Restoring the clipboard keeps text only.** pbcopy cannot put an image or a file back, so if
  that is what you had copied, tacheles leaves the clipboard alone rather than replacing it with
  nothing.
- **No spell checker by default**, as on Windows, so fuzzy corrections are only suggested for
  `tacheles review`. `brew install hunspell` plus a dictionary in `$(brew --prefix)/share/hunspell` turns
  the automatic tier on — tacheles looks there, and in `/Library/Spelling`. Your own aliases
  and the built-in ones apply either way.
- **Behind a corporate proxy**, run `tacheles network` and set it with
  `tacheles network --set-proxy`, not by exporting `HTTPS_PROXY`: a LaunchAgent inherits nothing
  from your shell. See [docs/NETWORK.md](docs/NETWORK.md).

Status: built and unit-tested on GitHub's macOS runners, Apple silicon and Intel, with the
microphone, keyboard and Keychain faked because the runners have no microphone and no desktop
session. **It has not been run on a real Mac.** If yours is the first, an issue saying how it went
is genuinely useful — particularly whether the hotkey survives a German or Russian layout, and
whether the paste lands in Electron apps.

## Your own transcription endpoint

Optional, and most people should skip it. [`relay/`](relay/README.md) is a small Cloudflare Worker
you deploy yourself: one hostname of yours that your machines reach instead of OpenAI's, useful
when a machine of yours is on an awkward network. **Every client keeps using its own OpenAI key** —
the relay holds none, and forwards yours untouched — and access needs a token per device that you
issue and can revoke.

> **No warranty, and no data kept.** A relay forwards transcription requests to OpenAI using the
> caller's own API key. It does not store audio, transcripts or keys; only status, size and timing
> are logged. Provided as is, without warranty — the operator is not responsible for content
> passed through it, or for the caller's use of OpenAI. Users are responsible for complying with
> OpenAI's terms and with the rules of the network and device they use.

There is no relay to sign up for: you run your own, or you do not use it. It is not a way around a
network policy on a machine someone else manages — see [docs/NETWORK.md](docs/NETWORK.md) for a
network that needs a proxy, and [docs/LOCAL.md](docs/LOCAL.md) for keeping the audio on the
machine entirely.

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
keywords = ["pnpm", "FastAPI", "PostgreSQL", "Grafana", "idempotent"]
```

`inherits = "coding"` merges another profile's keywords, so a profile of your own project's names
can extend the general technical vocabulary rather than repeat it.

```bash
tacheles profiles              # list them
tacheles toggle -p coding      # use one for a single dictation
```

## Safety and cost

- **Auto-stop.** A forgotten recording stops itself after `audio.max_seconds` (default 5 minutes)
  and transcribes what it captured. Set `max_seconds_action = "discard"` to spend nothing
  instead, or `max_seconds = 0` to disable.
- **Silence guard.** An all-silent recording is never uploaded, so a muted mic costs nothing.
  Quiet speech still counts: a take passes when its loud parts stand well above its own
  background, and quiet takes are amplified before upload.
- **Saved recordings.** Every recording is saved, whatever happens to it: rejected as silence,
  failed upload, cancelled, or a recorder that stopped on its own. A failed dictation's
  notification has a **Transcribe anyway** button, `tacheles recordings` lists what is saved, and
  `tacheles retry [N]` transcribes one again (default: the newest that was not transcribed). The
  top-bar menu has the same list. Files live in `~/.local/share/tacheles/recordings` and are deleted
  after `audio.keep_days` (default 14).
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

The part that does the work is plain Linux. Recording goes through `pw-record`, `parecord` or
`arecord`, so PipeWire, PulseAudio and ALSA are all covered; the clipboard through `wl-copy`,
`xclip` or `xsel`, so Wayland and X11 both are; notifications through `notify-send`, which is a
freedesktop standard. Nothing in the recording, transcription or correction path needs GNOME, and
that is checked rather than assumed: the core runs in an environment stripped of D-Bus, `DISPLAY`
and `gsettings`.

What GNOME adds is convenience, and each piece degrades on its own when it is absent.

| | Status |
|---|---|
| Recording, transcription, vocabulary, corrections, clipboard | Works anywhere. Verified with no GNOME present |
| GNOME / Wayland | Everything, including hotkey installation and the top-bar indicator. Used daily by the author |
| GNOME / X11 | Should work; `xclip` and `xdotool` cover clipboard and pasting. Not tested |
| KDE, sway, Hyprland, others | Core works; bind the commands yourself, see [docs/HOTKEYS.md](docs/HOTKEYS.md). Not tested |
| Automatic paste-chord selection | GNOME only, because the extension is what can see the focused window. Falls back to the configured chord elsewhere |
| Windows 10 and 11 | Everything above except hunspell's auto-correction tier, through a tray app; see [Windows](#windows). Tested in CI with the devices faked, not yet on real hardware |
| macOS 13 and later | Everything above, through a menu-bar app, once its three privacy permissions are granted; see [macOS](#macos). Apple silicon and Intel. Tested in CI with the devices faked, not yet on real hardware |

"Not tested" means exactly that. It is expected to work and nobody has confirmed it. If you run
one of those, an issue saying so either way is genuinely useful.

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
