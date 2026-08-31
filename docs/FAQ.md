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

Yes. Set `backend = "local"` and point tacheles at whisper.cpp, faster-whisper-server, Speaches or
LocalAI. They all speak the same API. No audio leaves your machine. The vocabulary and correction
layers work identically, and matter more locally, because smaller models make more of exactly the
errors those layers fix.

Worth knowing before you rely on it: the client and config are done and tested, but no transcript
in this project has yet been produced by a local server, so treat the path as unproven rather than
broken. [LOCAL.md](LOCAL.md#status-built-not-yet-proven) says exactly how far it has been taken.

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

Nobody but you. There is no account, no server operated by this project, and no telemetry. The
[credentials doc](CREDENTIALS.md) gives you three commands that verify that rather than asking you
to take it on trust. Your key is stored in the GNOME keyring, or fetched from your own secret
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

No, and there is no plan for one. Both are well served already; Linux was not.

## What is a "tacheles"?

*Tacheles reden* is the German idiom for talking plainly and getting to the point, from the Yiddish
תכלית (*takhlis*), "purpose". Pronounced **TAH-khe-les**.
