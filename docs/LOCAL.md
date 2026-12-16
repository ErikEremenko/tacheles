# Running without the cloud

tacheles can send your audio to OpenAI, or to a transcription server on your own machine. The
second option is a two-line config change, and everything that makes tacheles useful works
identically either way: the vocabulary, the corrections, the learning.

> **Experimental.** The parts below that concern tacheles are tested; the servers are not, and one
> claim here was wrong until 16.12.2026 — see *Which servers actually work* before choosing one.

## Why this works so cheaply

faster-whisper-server, Speaches and LocalAI implement the same `/v1/audio/transcriptions` endpoint
that OpenAI does. So the local backend is not a second implementation; it is the same client
pointed somewhere else, with no credential.

```toml
[transcription]
backend = "local"

[local]
base_url = "http://127.0.0.1:8000/v1"
model = "whisper-1"
```

`[local] model` is the name sent to your server. It defaults to `whisper-1`, which is what most
OpenAI-compatible servers accept; faster-whisper-server wants a Hugging Face name such as
`Systran/faster-whisper-small`. `[openai] model` is not used while the local backend is selected,
and `tacheles transcribe --model X` overrides both.

## Which servers actually work

| Server | OpenAI-compatible path | Works with tacheles as configured above |
|---|---|---|
| **faster-whisper-server** | yes | yes — defaults to port 8000 |
| **Speaches** | yes | yes |
| **LocalAI** | yes | yes |
| **whisper.cpp `whisper-server`** | **no** | **no** — it serves `/inference`, not `/v1/audio/transcriptions` |

This page previously said whisper.cpp's own server implements the OpenAI path. It does not: its
`--inference-path` defaults to `/inference`, and the request and response shapes are its own.
whisper.cpp is still the engine inside several of the servers above, which is why its model files
are worth having; it is the bare `whisper-server` that tacheles cannot talk to.

`--inference-path` can be pointed at `/v1/audio/transcriptions`, which would make the route match.
Whether the payload then matches has not been tested here, so it is not offered as a recipe.

```bash
tacheles doctor      # confirms the backend and whether the server is actually listening
```

## Setting up a server

**whisper.cpp** is small, fast and CPU-friendly:

```bash
git clone https://github.com/ggerganov/whisper.cpp && cd whisper.cpp
cmake -B build && cmake --build build -j --config Release
./models/download-ggml-model.sh base.en
./build/bin/whisper-server -m models/ggml-base.en.bin --port 8080
```

**Speaches** and **faster-whisper-server** are heavier, more accurate and GPU-friendly, and both
ship Docker images. They default to port 8000, so set `base_url` accordingly.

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

**Latency depends on your hardware, not your connection.** Whisper's own published figures put
`base` at roughly real-time on a modern desktop CPU, with a GPU far faster, but that is their
number and not one measured through tacheles. Expect to benchmark your own box.

## Where this is going

The roadmap, in the order it is likely to happen:

1. **A bundled local option.** `tacheles setup-local` fetches a model and writes the config,
   so privacy-first users are not asked to compile anything.
2. **Automatic fallback.** Cloud when reachable, local when not, chosen per dictation.
3. **Learning from the difference.** When the same audio is available to both backends, the
   corrections needed locally are exactly the aliases worth teaching. That feedback loop is the
   interesting part, and it only exists because correction is separate from transcription.

## Status: built, not yet proven

Be aware of exactly how far this has been tested. The client correctly targets a configured
`base_url` without requiring a credential, and that is covered by a test. **No transcript in this
project has yet been produced by a local server** - every dictation behind the accuracy and
latency numbers elsewhere in these docs came from `gpt-transcribe`.

So the wiring is real and the endpoint is a published standard that four separate servers
implement, but nobody has yet run the whole path end to end and reported back. If you do, an issue
saying which server, which model, which hardware and how it went is the single most valuable
contribution to this feature right now - including if it does not work.
