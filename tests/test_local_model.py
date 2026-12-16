"""`[local] model` has to reach the request, or it is a setting that lies.

`docs/LOCAL.md` has documented `[local] model` since the local backend existed, and
`transcribe.local_model()` read it — but nothing called that function, so the name sent to a local
server was `[openai] model`. A server particular about the name would refuse every request while
the user looked at a config file that appeared to set it.

These drive a fake client, so no transcription server is needed to prove which model name goes out.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tacheles import transcribe
from tacheles.config import Config


class FakeTranscriptions:
    def __init__(self, seen: list[dict]) -> None:
        self._seen = seen

    def create(self, **kwargs):
        self._seen.append(kwargs)
        return type("R", (), {"text": "what was said"})()


class FakeClient:
    """Enough of the OpenAI client to record what a request asked for."""

    def __init__(self) -> None:
        self.seen: list[dict] = []
        self.audio = type("Audio", (), {"transcriptions": FakeTranscriptions(self.seen)})()


@pytest.fixture
def wav(tmp_path) -> Path:
    path = tmp_path / "clip.wav"
    # A real RIFF header, so nothing in the upload path has to pretend.
    path.write_bytes(b"RIFF$\x00\x00\x00WAVEfmt " + b"\x00" * 24)
    return path


def profile():
    from tacheles.config import Profile

    return Profile(name="general", keywords=(), prompt="", languages=("en",))


def cfg_for(backend: str, openai_model: str, local_model: str | None) -> Config:
    data = {
        "transcription": {"backend": backend},
        "openai": {"model": openai_model},
    }
    if local_model is not None:
        data["local"] = {"model": local_model, "base_url": "http://127.0.0.1:8000/v1"}
    return Config(data, None)


# --------------------------------------------------------------------------- the setting works


def test_the_local_model_setting_reaches_the_request(wav):
    """The point. Without this the server is told `[openai] model` whatever the user configured."""
    client = FakeClient()
    cfg = cfg_for(
        "local", openai_model="gpt-transcribe", local_model="Systran/faster-whisper-small"
    )
    transcribe.transcribe_file(client, wav, cfg, profile())
    assert client.seen, "no request was made"
    assert client.seen[0]["model"] == "Systran/faster-whisper-small"


def test_the_openai_model_is_used_when_the_backend_is_openai(wav):
    """The setting must not leak the other way: a local model name sent to OpenAI would be
    rejected, and the user never asked for that."""
    client = FakeClient()
    cfg = cfg_for("openai", openai_model="gpt-transcribe", local_model="faster-whisper-small")
    transcribe.transcribe_file(client, wav, cfg, profile())
    assert client.seen[0]["model"] == "gpt-transcribe"


def test_an_explicit_model_still_wins(wav):
    """`tacheles transcribe --model X` is the caller's business, on either backend."""
    client = FakeClient()
    cfg = cfg_for("local", openai_model="gpt-transcribe", local_model="faster-whisper-small")
    transcribe.transcribe_file(client, wav, cfg, profile(), model="chosen-by-hand")
    assert client.seen[0]["model"] == "chosen-by-hand"


def test_the_local_backend_falls_back_to_whisper_1(wav):
    """What a local server is likeliest to accept, and what the documentation has always said the
    default is."""
    client = FakeClient()
    cfg = cfg_for("local", openai_model="gpt-transcribe", local_model=None)
    transcribe.transcribe_file(client, wav, cfg, profile())
    assert client.seen[0]["model"] == "whisper-1"


def test_local_model_reads_the_setting():
    assert transcribe.local_model(cfg_for("local", "gpt-transcribe", "tiny.en")) == "tiny.en"
    assert transcribe.local_model(cfg_for("local", "gpt-transcribe", None)) == "whisper-1"


def test_the_helper_is_actually_called():
    """It existed and was read by nothing for the life of the local backend. A test that the
    setting arrives is the real guard; this one names the regression directly."""
    import inspect

    source = inspect.getsource(transcribe.transcribe_file)
    assert "local_model" in source, "transcribe_file does not consult local_model"
