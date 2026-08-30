# Contributing to dictospeak

Thanks for helping out. dictospeak is a small, dependency-light tool; please keep it that way.

## Ground rules

- **Standard library first.** The only hard runtime dependency is `openai`. Anything else must be
  optional and guarded behind a try/except import.
- **Shell out, don't bind.** We call `pw-record`, `wl-copy`, `ydotool` and friends as subprocesses.
  This keeps the install trivial and avoids compiled dependencies.
- **Every external binary is optional.** If a tool is missing, degrade gracefully and say so in
  `dictospeak doctor` — never crash.
- **No network in tests.** The OpenAI client is mocked. `pytest` must pass on a headless runner
  with no audio device.

## Development setup

```bash
git clone https://github.com/ErikEremenko/dictospeak && cd dictospeak
uv sync --extra dev          # or: python -m venv .venv && .venv/bin/pip install -e '.[dev]'
uv run pytest -q
uv run ruff check dictospeak tests
```

## Adding support for another desktop

Text injection and hotkey binding are the two desktop-specific parts.

- Injection: add a class to `dictospeak/output.py` implementing the `Injector` protocol
  (`name`, `available()`, `type_text()`, `key_chord()`) and register it in `INJECTORS`.
- Hotkeys: add a backend to `dictospeak/keys.py` implementing `install()` / `uninstall()` / `available()`.

Please include what you tested it on, and add a row to the support table in the README.

## Commit style

Short imperative subject lines (`add opus encoding`, `fix wav header repair on empty capture`).
