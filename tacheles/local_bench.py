"""Measure installed models against saved audio and deterministic non-speech clips."""

from __future__ import annotations

import html
import json
import math
import random
import statistics
import subprocess
import threading
import wave
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import keep, local, transcribe
from .config import Config, ConfigError, Profile, resolve_profile, write_private
from .macos import local_server

# Names accepted by Qwen3-ASR, mapped to the codes used in benchmark comparisons.
LANGUAGE_CODES = {
    "arabic": "ar",
    "cantonese": "yue",
    "chinese": "zh",
    "czech": "cs",
    "danish": "da",
    "dutch": "nl",
    "english": "en",
    "filipino": "tl",
    "finnish": "fi",
    "french": "fr",
    "german": "de",
    "greek": "el",
    "hindi": "hi",
    "hungarian": "hu",
    "indonesian": "id",
    "italian": "it",
    "japanese": "ja",
    "korean": "ko",
    "macedonian": "mk",
    "malay": "ms",
    "persian": "fa",
    "polish": "pl",
    "portuguese": "pt",
    "romanian": "ro",
    "russian": "ru",
    "spanish": "es",
    "swedish": "sv",
    "thai": "th",
    "turkish": "tr",
    "vietnamese": "vi",
}


@dataclass(frozen=True)
class Clip:
    path: Path
    label: str
    seconds: float
    profile: Profile
    synthetic: bool = False


@dataclass
class Output:
    text: str = ""
    seconds: float | None = None
    language: str = ""
    failed: bool = False


@dataclass
class Trial:
    outputs: list[Output]
    peak_kib: int | None = None


def _clips(cfg: Config, directory: Path, limit: int) -> tuple[list[Clip], list[str], int]:
    default = resolve_profile(cfg)
    entries = keep.entries() if limit else []
    clips, skipped = [], []
    for entry in entries[:limit]:
        path = entry["path"]
        try:
            seconds = _duration(path)
        except (OSError, EOFError, wave.Error):
            skipped.append(path.name)
            continue
        profile = default
        if entry.get("profile"):
            # Retained audio can outlive the profile it was made with.
            with suppress(ConfigError):
                profile = resolve_profile(cfg, entry["profile"])
        clips.append(Clip(path, path.name, seconds, profile))

    rng = random.Random(0)
    for label, samples in (
        ("Silence", (0 for _ in range(local.RATE))),
        ("Quiet white noise", (rng.randint(-200, 200) for _ in range(local.RATE))),
        ("Louder white noise", (rng.randint(-3000, 3000) for _ in range(local.RATE * 2))),
    ):
        path = directory / (label.lower().replace(" ", "-") + ".wav")
        local.write_clip(path, samples)
        clips.append(Clip(path, label, _duration(path), default, synthetic=True))
    return clips, skipped, len(entries)


def _duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def _rss(pid: int) -> int | None:
    try:
        result = subprocess.run(
            ["/bin/ps", "-o", "rss=", "-p", str(pid)],
            capture_output=True,
            timeout=2,
            check=False,
        )
        return int(result.stdout.strip()) if result.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


@contextmanager
def _sample_rss(pid: int, trial: Trial):
    stop = threading.Event()

    def sample() -> None:
        if (rss := _rss(pid)) is not None:
            trial.peak_kib = max(rss, trial.peak_kib or 0)

    def poll() -> None:
        while not stop.wait(0.1):
            sample()

    sample()
    worker = threading.Thread(target=poll, daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()
        sample()


def _transcripts(client, cfg: Config, clips: list[Clip], model: str | None = None) -> list[Output]:
    outputs = []
    for clip in clips:
        try:
            result = transcribe.transcribe_file(client, clip.path, cfg, clip.profile, model=model)
        except transcribe.TranscribeError:
            outputs.append(Output(failed=True))
        else:
            outputs.append(Output(text=result.text, seconds=result.latency_s))
    return outputs


def _trial(cfg: Config, root: Path, port: int, name: str, clips: list[Clip]) -> Trial:
    # The server retains loaded models. A fresh process makes the sampled RSS
    # attributable to this model and gives every model the same cold first request.
    pid = local_server.restart(port)
    trial = Trial([])
    with (
        transcribe.loopback_client(
            local_server.base_url(port), float(cfg.get("local", "timeout")), managed_root=root
        ) as client,
        _sample_rss(pid, trial),
    ):
        trial.outputs = _transcripts(client, cfg, clips, str(local.model_path(root, name)))
    return trial


def _reference(cfg: Config, clips: list[Clip]) -> Trial | None:
    cloud = replace(cfg, data={**cfg.data, "transcription": {"backend": "openai"}})
    try:
        client = transcribe._build_client(cloud)
    except transcribe.MissingCredentials:
        return None
    print("Sending benchmark clips to the configured OpenAI backend for reference.", flush=True)
    with client as connected:
        return Trial(_transcripts(connected, cloud, clips))


def _guess_languages(root: Path, outputs: list[Output]) -> bool:
    spoken = [output for output in outputs if any(ch.isalpha() for ch in output.text)]
    if not spoken:
        return True
    # Only the dedicated venv needs the classifier. Its language model is included
    # in the package, and transcript text travels on stdin instead of the command line.
    try:
        result = subprocess.run(
            [
                str(local_server.python(root)),
                "-I",
                "-c",
                "import json,sys,py3langid; "
                "print(json.dumps([py3langid.classify(line)[0] for line in json.load(sys.stdin)]))",
            ],
            input=json.dumps([output.text for output in spoken]),
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        for output, guess in zip(spoken, json.loads(result.stdout), strict=True):
            output.language = guess
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return True


def _cell(value: str) -> str:
    # Render model output as literal text, even when it contains Markdown or HTML.
    return (
        html.escape(value)
        .replace("|", "&#124;")
        .replace("\n", " ")
        .replace("\r", " ")
        .translate(str.maketrans({ch: f"&#{ord(ch)};" for ch in "\\`*_[]~"}))
    )


def _expected(cfg: Config, profile: Profile) -> list[str]:
    langs = [lang.strip() for lang in profile.languages if lang.strip()]
    pinned = (profile.language or cfg.openai.get("language") or "").strip()
    return list(dict.fromkeys([*langs, pinned])) if pinned else langs


def _language_code(language: str) -> str:
    parts = language.strip().casefold().replace("_", "-").split("-")
    if parts[:2] == ["zh", "yue"]:
        return "yue"
    code = parts[0]
    return "tl" if code == "fil" else LANGUAGE_CODES.get(code, code)


def _output_cell(output: Output, expected: list[str], synthetic: bool) -> str:
    if output.failed:
        return "request failed"
    if not output.text:
        return "*empty*"
    language = output.language or "undetermined"
    code = _language_code(output.language)
    if expected and not synthetic and code not in ("", "und", "zxx"):
        allowed = {_language_code(lang) for lang in expected}
        language += ", matches" if code in allowed else ", differs"
    return f"{_cell(output.text)} ({language})"


def _metrics(clips: list[Clip], trial: Trial) -> str:
    values = [
        (output.seconds, clip.seconds)
        for clip, output in zip(clips, trial.outputs, strict=True)
        if output.seconds is not None
    ]
    n = len(values)
    timings = sorted(elapsed for elapsed, _ in values)
    duration = sum(seconds for _, seconds in values)
    real_time = f"{sum(timings) / duration:.3f}" if duration else "—"
    peak = f"{trial.peak_kib / 1024:.1f} MiB" if trial.peak_kib is not None else "unavailable"
    median = f"{statistics.median(timings):.3f}" if n else "—"
    p90 = f"{timings[math.ceil(0.9 * n) - 1]:.3f}" if n else "—"
    return f"{n}/{len(clips)} | {median} | {p90} | {real_time} | {peak}"


def report(
    cfg: Config,
    clips: list[Clip],
    trials: dict[str, Trial],
    skipped: list[str],
    reference_note: str,
    language_ok: bool,
) -> str:
    saved = sum(not clip.synthetic for clip in clips)
    lines = [
        "# Local transcription benchmark",
        "",
        f"Saved recordings used: {saved}. Generated non-speech clips: {len(clips) - saved}.",
        reference_note,
        "",
        "Timings include the first request with a cold model. p90 uses nearest rank. "
        "Real-time factor is total request seconds divided by total audio seconds for successful "
        "requests. Server RSS is sampled every 100 ms and includes the server runtime.",
        "",
        "| Model | Successful clips | Median (s) | p90 (s) | Real-time factor | Peak server RSS |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    if skipped:
        lines[3:3] = [f"Unreadable recordings skipped: {', '.join(map(_cell, skipped))}."]
    for name, trial in trials.items():
        if name in local.MODELS:
            lines.append(f"| {name} | {_metrics(clips, trial)} |")
    lines.extend(
        [
            "",
            "## Transcripts",
            "",
            "Language guesses come from the transcript text. Short and mixed-language outputs "
            "can be misclassified. Compare the text directly because the recordings have no ground truth.",
            "",
            "| Clip | Audio (s) | Configured languages | " + " | ".join(trials) + " |",
            "| --- | ---: | --- | " + " | ".join("---" for _ in trials) + " |",
        ]
    )
    if not language_ok:
        lines[-3:-3] = ["Language classification was unavailable for some outputs."]
    for index, clip in enumerate(clips):
        expected = _expected(cfg, clip.profile)
        cells = [
            _output_cell(trial.outputs[index], expected, clip.synthetic)
            for trial in trials.values()
        ]
        lines.append(
            f"| {_cell(clip.label)} | {clip.seconds:.2f} | "
            f"{'non-speech' if clip.synthetic else (_cell(', '.join(expected)) or 'automatic')} | "
            + " | ".join(cells)
            + " |"
        )
    return "\n".join(lines) + "\n"


def _local_trials(args, cfg: Config, root: Path, port: int, clips: list[Clip]) -> dict[str, Trial]:
    installed = local.installed_models(root)
    names = list(dict.fromkeys(args.models or installed))
    missing = [name for name in names if name not in installed]
    if not names or missing:
        detail = (
            f"Models missing: {', '.join(missing)}." if missing else "No local models installed."
        )
        raise local.LocalError(f"{detail} Use tacheles local install to download the models first.")
    local_cfg = replace(cfg, data={**cfg.data, "transcription": {"backend": "local"}})
    was_loaded, _ = local_server.job_state()
    trials = {}
    try:
        for name in names:
            print(f"Benchmarking {name} on {len(clips)} clips…", flush=True)
            try:
                trials[name] = _trial(local_cfg, root, port, name, clips)
            except local_server.ServerError as exc:
                print(f"{name}: {exc}")
                trials[name] = Trial([Output(failed=True) for _ in clips])
    finally:
        if was_loaded:
            # Discard the last benchmark model before normal dictation resumes.
            local_server.restart(port)
        else:
            local_server.stop()
    return trials


def run(args, cfg: Config, root: Path) -> int:
    identity = local.managed_root(cfg)
    root = identity or root
    reference_note = "All audio was processed locally."
    with TemporaryDirectory() as temp:
        clips, skipped, available = _clips(cfg, Path(temp), args.recordings)
        if not available:
            print(
                "No saved recordings found."
                if args.recordings
                else "Saved recordings skipped (--recordings 0)."
            )
        with local_server.operation():
            port = local._configured_port(cfg, identity)
            if port is None:
                raise local.LocalError(
                    "The mlx-audio server is not installed. Run tacheles local install."
                )
            trials = _local_trials(args, cfg, root, port, clips)
        if args.reference == "openai":
            reference = _reference(cfg, clips)
            if reference is None:
                reference_note = "OpenAI reference skipped because no API key was configured."
                print(reference_note)
            else:
                trials["OpenAI reference"] = reference
                reference_note = "Reference clips were also sent to the configured OpenAI backend."
        language_ok = _guess_languages(
            root, [output for trial in trials.values() for output in trial.outputs]
        )
        markdown = report(cfg, clips, trials, skipped, reference_note, language_ok)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = write_private(root.parent / f"local-bench-{stamp}-{uuid4().hex[:8]}.md", markdown)
    print(f"Benchmark report: {path}")
    return int(any(output.failed for trial in trials.values() for output in trial.outputs))
