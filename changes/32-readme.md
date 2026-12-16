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
