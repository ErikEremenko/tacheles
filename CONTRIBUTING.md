# Contributing to tacheles

Thanks for helping out. tacheles is a small, dependency-light tool; please keep it that way.

## Ground rules

- **Standard library first.** The only hard runtime dependency is `openai`. Anything else must be
  optional and guarded behind a try/except import.
- **Shell out, don't bind.** We call `pw-record`, `wl-copy`, `ydotool` and friends as subprocesses.
  This keeps the install trivial and avoids compiled dependencies.
- **Every external binary is optional.** If a tool is missing, degrade gracefully and say so in
  `tacheles doctor`, and never crash.
- **Windows is the exception to shelling out**, because it has no recorder, clipboard tool or
  shortcut runner to call. `tacheles/windows/` uses sounddevice, pynput, pystray and keyring,
  which only Windows installs, imports them inside the functions that need them, and is tested on
  any OS with them faked (`tests/winfakes.py`).
- **No network in tests.** The OpenAI client is mocked. `pytest` must pass on a headless runner
  with no audio device.

## Development setup

```bash
git clone https://github.com/ErikEremenko/tacheles && cd tacheles
uv sync --extra dev          # or: python -m venv .venv && .venv/bin/pip install -e '.[dev]'
uv run pytest -q
uv run ruff check tacheles tests
```

## Adding support for another desktop

Text injection and hotkey binding are the two desktop-specific parts.

- Injection: add a class to `tacheles/output.py` implementing the `Injector` protocol
  (`name`, `available()`, `type_text()`, `key_chord()`) and register it in `INJECTORS`.
- Hotkeys: add a backend to `tacheles/keys.py` implementing `install()` / `uninstall()` /
`available()`.

Please include what you tested it on, and add a row to the support table in the README.

## Commit style

Short imperative subject lines (`add opus encoding`, `fix wav header repair on empty capture`).
