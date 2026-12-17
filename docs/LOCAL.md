# Running without the cloud

tacheles can send your audio to OpenAI or to a transcription server on your own machine.
Both backends use the same local vocabulary corrections and learning.

## One-step install (macOS)

Run these commands from a logged-in session on an Apple Silicon Mac with macOS 14 or newer.

```bash
tacheles local install --dry-run --model both
tacheles local install
```

The installer asks which model to download and waits for approval. Use
`tacheles local install --model both` to install both, or pass `--model qwen3` or
`--model parakeet` to specify one. `--yes` approves the downloads and selects Qwen3
if you omit `--model`.

| Choice | Download and model disk space | Estimated free RAM to budget | When to pick it |
|---|---:|---:|---|
| [`qwen3`](https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-8bit/tree/a8379a2e2f9e313c9292cdf1af4055ab56d50d55) | 2.47 GB | 4 GB | Recommended for multilingual dictation, including profiles that specify a language. |
| [`parakeet`](https://huggingface.co/mlx-community/parakeet-tdt-0.6b-v3/tree/ed2b7e8c15f9aaa0b5772e2efb986255eaef7e15) | 2.51 GB | 5 GB | Try it for lower latency when automatic language detection works well for you. |

These sizes are for the MLX snapshots from Hugging Face. Allow about 2 GB of additional disk
space for the shared runtime and installation overhead. The RAM figures are planning estimates for one model.
Compare actual resource use and transcripts with the benchmark.

With `--source modelscope`, the installer downloads the verified 4.70 GB Qwen3 bf16
checkpoint from `modelscope.ai` and converts it to 8-bit MLX. Allow room for both copies
during conversion. The installer deletes the bf16 files after conversion. The default
`--source auto` uses that path for Qwen3 if the Hugging Face connection fails. Use
`--source huggingface` or `--source auto` for Parakeet v3.

The installer uses a dedicated Python environment under the tacheles data directory.
It downloads through the proxy and CA bundle in `[network]`, when configured, and
runs mlx-audio as a per-user LaunchAgent on `127.0.0.1:8000` or the next available port.
It checks each selected model with silence and a tone, writes the active model's path
and URL to your settings, and restarts the tacheles background app. Both models support
inference offline after installation. Dictation audio stays on the Mac.

Rerun `tacheles local install` with your installed model to update an existing managed
LaunchAgent with private temporary files and request origin checks.

```bash
tacheles local status
tacheles local use parakeet
tacheles local bench --recordings 30 --models qwen3 parakeet
tacheles local stop
tacheles local start
tacheles local uninstall
```

The benchmark runs the newest saved WAVs (including failed recordings) plus three
non-speech clips through the selected models. It reloads the server between models
to measure each one's memory use in a fresh process. The Markdown report in the
tacheles data directory contains timings, peak server RSS, language guesses and
transcripts side by side for your own review. `--reference openai` explicitly sends
the benchmark clips to your configured OpenAI backend if an API key is available.

`local stop` unloads the server for the current login session. To remove the
LaunchAgent, runtime and logs, run `local uninstall`. It asks whether to delete the
downloaded models too. Choose another backend explicitly in your configuration if
you want to resume dictation after uninstalling.

## Connecting to an existing server

mlx-audio, faster-whisper-server, Speaches and LocalAI implement the
`/v1/audio/transcriptions` endpoint. Point tacheles at the server's base URL.

```toml
[transcription]
backend = "local"

[local]
base_url = "http://127.0.0.1:8000/v1"
model = "your-server-model"
```

Set `[local] model` to the name your server accepts. An omitted or empty value inherits
`[openai] model`. The old generated value `whisper-1` also inherits `[openai] model`.
For a server that uses `whisper-1`, set `[openai] model` to `whisper-1`. The built-in
`[local] base_url` is `http://127.0.0.1:8080/v1`. Set the URL explicitly for a server
that listens on another port.

## Which servers actually work

| Server | OpenAI-compatible path | Works with tacheles as configured above |
|---|---|---|
| **mlx-audio** | yes | yes — use its local model path or Hugging Face model ID |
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

1. **Automatic fallback.** Cloud when reachable, local when not, chosen per dictation.
2. **Learning from the difference.** When the same audio is available to both backends, the
   corrections needed locally are exactly the aliases worth teaching. That feedback loop is the
   interesting part, and it only exists because correction is separate from transcription.

## Test status

Automated tests mock the managed server and downloads. The Apple Silicon installation,
launchd lifecycle and real model inference still need an end-to-end run on a Mac.
