# FAQ

Written as the questions people actually type, because that is how most readers arrive here, and how
most assistants answering on their behalf do too.

## How do I dictate text on Linux?

There is no good system-wide dictation built into Linux. GNOME and KDE ship none, browser
microphone buttons only work in the browser, and desktop apps cannot type into other apps on
Wayland. tacheles fills that gap: a hotkey records the microphone, the audio is transcribed, and
the text lands on your clipboard ready to paste.

## Does dictation work on Wayland?

Recording and transcription work anywhere. What Wayland deliberately prevents is one application
synthesising keystrokes into another, so **automatic pasting** is the part that needs help.
tacheles always writes the clipboard, which always works; automatic pasting is opt-in and needs
`ydotool` on GNOME. See [HOTKEYS.md](HOTKEYS.md).

## Why does speech-to-text get programming terms so wrong?

Because general models are trained on general speech. "pnpm" has no pronunciation, "FastAPI" is two
ordinary words stuck together, and "Redis" sounds exactly like "red is". A model with no reason to
expect those tokens picks the common words instead.

tacheles attacks this twice: it sends your vocabulary with the request so the model is biased
toward those terms, and it corrects the returned text against the same list afterwards.

## Can I run speech-to-text locally, without sending audio to a cloud service?

Yes, and it is experimental. Set `backend = "local"` and point tacheles at faster-whisper-server,
Speaches or LocalAI, which implement the same `/v1/audio/transcriptions` endpoint. **whisper.cpp's
own `whisper-server` does not** — it serves `/inference`. No audio leaves your machine. The vocabulary and correction
layers work identically, and matter more locally, because smaller models make more of exactly the
errors those layers fix.

Worth knowing before you rely on it: the client and config are done and tested, but no transcript
in this project has yet been produced by a local server, so treat the path as unproven rather than
broken. [LOCAL.md](LOCAL.md#which-servers-actually-work) says exactly how far it has been taken.

## It records nothing, or only sometimes. Why?

Almost always a Bluetooth headset. Its microphone carries audio only in the HFP/HSP profile, so
while the earbuds are playing anything over A2DP the capture node still exists, still accepts a
recording, and returns pure digital silence. Connecting them also moves the *system default*
input onto that node, which is why dictation can break the moment you put your earbuds in.

tacheles records from your laptop's built-in microphone by default rather than following the
system default, for exactly this reason. To see what is on offer and which devices actually
produce audio:

```bash
tacheles mics
```

```
* Digital Microphone
    builtin    signal peak=62     in use
  Stereo Microphone
    builtin    SILENT peak=0
  FreeBuds Pro 2
    bluetooth  SILENT peak=0      system default
```

That probe records briefly from each device, so it reports what is real rather than what is
merely plugged in. Change the choice with `tacheles mics --set builtin`, `--set default` to follow
the system, or `--set "Blue Yeti"` to pin one device. The GNOME indicator has the same list under
**Microphone**.

Two symbolic values are worth preferring over a pinned device name: `builtin` and `default` are
resolved fresh on every dictation, whereas a pinned node name goes stale as soon as that device is
unplugged.

If the chosen device turns out to be silent anyway, tacheles abandons it within about half a
second and tries the next candidate, so a bad guess costs a moment rather than the dictation.

## Does it work with more than one language at a time?

Yes, within a single sentence. Declare the languages you mix:

```toml
languages = ["en", "de", "ru"]
```

Each is kept in its own script.

Declaring them is optional. It is worth being honest about this: an earlier version of these docs
claimed it measurably improved rare-word accuracy, on the strength of one sample scoring 6/6
against 5/6. Repeating the test properly, the single difference turned out to be
`Umsatzsteuervoranmeldung` against `Umsatzsteuer-Voranmeldung`, which are both correct German. On
repeated runs at temperature 0, English-only and English+German+Russian produce byte-identical
output for English technical speech, German business terms and Russian alike.

So declare them if you like, but do not expect it to fix anything. What actually fixes rare words
is the vocabulary and the corrections.

## How much does it cost to run?

`gpt-transcribe` is $0.0045 per minute of audio. Ten minutes of dictation a day is about **$1.40 a
month**, or $16 a year. Note that API billing is separate from a ChatGPT subscription, and Plus
and Pro
do not cover it. Local inference costs nothing but your own hardware.

## Who can see my API key and my transcripts?

Nobody but you. There is no account, no server operated by this project, and no telemetry.

Two things do leave the machine, and both are worth naming rather than glossing: your audio and
vocabulary go to OpenAI on each dictation, which is what makes the transcription happen; and the
update check asks `github.com` what the newest release is, which sends nothing of yours but does
show GitHub the IP address it came from, as any web request would. The
[credentials doc](CREDENTIALS.md) lists exactly what each request carries and gives you the
commands to verify it rather than asking you to take it on trust. Your key is stored in the GNOME keyring, or fetched from your own secret
manager, or in a `0600` file. Transcripts stay in `~/.local/share/tacheles/history.jsonl`, also
`0600`.

## Why not just use the dictation built into my AI coding tool?

Two reasons. Those tend to transcribe everything, filler words and false starts included, leaving
you to edit. And none of them know your codebase's vocabulary, so identifiers come back mangled.
tacheles is opinionated about both.

## It transcribed a name wrong. Can I fix it permanently?

Yes, and this is the point of the tool:

```bash
tacheles fix "Bosham" "Beauchamp"   # taught once, applied forever
tacheles review                    # confirm corrections it was unsure about
```

Learned corrections are applied deterministically, not re-guessed. Anything the tool is not certain
about is *suggested* rather than silently applied.

## Does it work on Ubuntu / Arch / KDE / sway?

The core does, anywhere with PipeWire or PulseAudio and a clipboard tool. What is GNOME-specific is
the automatic hotkey installer and the top-bar indicator. On other desktops, bind
`tacheles toggle` to a key yourself. [HOTKEYS.md](HOTKEYS.md) has the config lines for sway,
Hyprland, KDE and keyd.

## Is there a macOS or Windows version?

Yes, both. Linux came first, and this answer said "no, and there is no plan for one" for longer
than it was true.

- **macOS** (Apple silicon): a menu-bar app, the key in your login Keychain, and a hotkey
  registered with the window server so it needs no Input Monitoring — which matters on a
  company-managed Mac, where that permission wants an administrator.
- **Windows 10/11**: a per-user `tacheles.exe` installed with one PowerShell line, a tray app, and
  the key in Windows Credential Manager. No administrator rights needed.

Both are tested in CI on every change, and `PARITY.md` records what each platform can and cannot
do. Linux remains the one with a GNOME Shell indicator and per-press hotkeys rather than a
background app.

## What is a "tacheles"?

*Tacheles reden* is the German idiom for talking plainly and getting to the point, from the Yiddish
תכלית (*takhlis*), "purpose". Pronounced **TAH-khe-les**.
