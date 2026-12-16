- **The README is 820 words instead of 4,900, and the install commands are at the top** rather than
  a third of the way down. It covers installing, your first dictation, vocabulary, what is tested
  where, where your audio and text go, and what to run when something breaks.
- The background, the comparison with other tools and the full command and settings reference moved
  to [docs/BACKGROUND.md](docs/BACKGROUND.md) and [docs/REFERENCE.md](docs/REFERENCE.md). Nothing
  was dropped.
- Three errors found while rewriting, each by testing a claim rather than copying it:
  - The old text implied audio is deleted after a successful transcription. **Every recording is
    kept for 14 days**, successful ones included. The README now says so, with the setting that
    changes it.
  - A draft told users to add profiles as `[profiles.name]` blocks in `config.toml`. That does not
    work — profiles are separate files in `~/.config/tacheles/profiles/` — and the example shown
    now is one that was run.
  - `CONTRIBUTING.md` was cited for how the project was built with an LLM. It says nothing about
    that, so the disclosure is in the README itself.
- Changelog entries for 0.3.10 to 0.3.12 are rewritten to lead with the effect on the user: 491
  words where there were about 2,100.
- Applied from the two proofreads, after verifying each against the code:
  - **`docs/CREDENTIALS.md` documented the wrong credential precedence.** It said the sources are
    "tried in the order listed" and listed the OS keystore second; the code tries it **last**, after
    the environment, a secret-manager command and the `.env` file. The page now opens with a
    precedence table, the sections are in the real order, and the **macOS Keychain and Windows
    Credential Manager are named** — neither appeared anywhere in it before.
  - The FAQ still said whisper.cpp's own server works. It does not, and `docs/LOCAL.md` already
    said so; the two pages now agree.
  - `docs/CREDENTIALS.md` listed what leaves the machine without mentioning that **every recording
    is kept for 14 days**.
  - The README said the builds are "used daily on real hardware" while `docs/REFERENCE.md`, moved
    across unchanged, said they had never run on a real machine. Both now say what is true: tested
    in CI on every change, and installed and used on real Windows and macOS machines.
  - "Hold a shortcut" described a mode that is not the default; the defaults are press-twice.
  - "SmartScreen may warn once" promised behaviour that is not ours to promise.
  - The history cap is not a cap: the file is trimmed to 5000 entries once it passes 2 MB.
  - `docs/BACKGROUND.md` claimed ~3,700 lines of Python. It is ~15,600.
