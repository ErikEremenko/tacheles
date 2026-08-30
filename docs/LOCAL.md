# Running without the cloud

tacheles can send your audio to OpenAI, or to a transcription server on your own machine. The
second option is a two-line config change, and everything that makes tacheles useful — the
vocabulary, the corrections, the learning — works identically either way.

## Why this works so cheaply

whisper.cpp's `whisper-server`, faster-whisper-server, Speaches and LocalAI all implement the same
`/v1/audio/transcriptions` endpoint that OpenAI does. So the local backend is not a second
implementation; it is the same client pointed somewhere else, with no credential.

```toml
[transcription]
backend = "local"

[local]
base_url = "http://127.0.0.1:8080/v1"
model = "whisper-1"
```

```bash
tacheles doctor      # confirms the backend and whether the server is actually listening
```

## Setting up a server

**whisper.cpp** — small, fast, CPU-friendly:

```bash
git clone https://github.com/ggerganov/whisper.cpp && cd whisper.cpp
cmake -B build && cmake --build build -j --config Release
./models/download-ggml-model.sh base.en
./build/bin/whisper-server -m models/ggml-base.en.bin --port 8080
```

**Speaches** or **faster-whisper-server** — heavier, more accurate, GPU-friendly, and both ship
Docker images. They default to port 8000, so set `base_url` accordingly.

## What changes, honestly

**Nothing leaves your machine.** That is the whole point, and it is the right choice for dictating
anything covered by a client agreement, an NDA, or a medical or legal duty.

**Accuracy drops.** A `base` or `small` Whisper model is meaningfully worse than `gpt-transcribe`
at exactly the things that matter here: rare proper nouns, acronyms, and code identifiers.

**Which makes the vocabulary layer matter more, not less.** The corrector runs on the transcript
after the fact, against your own word list, with your own learned aliases. It does not care which
model produced the text. A weaker model produces more of the errors the corrector is built to fix,
so the gap between local and cloud is narrower in tacheles than the raw model comparison suggests.

**`keywords` is not sent.** No local server implements it, and sending it earns a 400. The profile
`prompt` and `language` are still used, and the correction layer picks up the slack.

**Latency depends on your hardware, not your connection.** On CPU, `base.en` runs roughly
real-time; a 60-second dictation takes about a minute. A GPU changes that completely.

## Where this is going

The roadmap, in the order it is likely to happen:

1. **A bundled local option** — `tacheles setup-local` that fetches a model and writes the config,
   so privacy-first users are not asked to compile anything.
2. **Automatic fallback** — cloud when reachable, local when not, chosen per dictation.
3. **Learning from the difference** — when the same audio is available to both backends, the
   corrections needed locally are exactly the aliases worth teaching. That feedback loop is the
   interesting part, and it only exists because correction is separate from transcription.

If you care about the local path, that is the most useful thing to open an issue about. It is
built and it works; what it needs is people running it on hardware that is not this laptop.
