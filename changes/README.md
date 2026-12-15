# Changelog fragments

One file per pull request, named after it: `changes/<number>-<slug>.md`. Write the entry here
instead of in `CHANGELOG.md`, and the release commit assembles them.

```
changes/14-history-window.md
```

Content is the entry itself, as bullets, exactly as it should read in the changelog:

```markdown
- **`tacheles history --window`** opens a searchable window of past transcripts.
- The tray menu gets *Recent transcripts* and *Open history…*.
```

## Why

Every pull request used to edit the top of `CHANGELOG.md`, so every pull request conflicted with
every other one, and a release in the middle renamed the heading they had all written under. On
15.12.2026 that cost three rounds of conflict resolution across four branches and made a day's
work look slow from outside. A fragment file is named after the pull request that created it, so
two pull requests cannot collide on it.

## At release time

```
python scripts/assemble_changelog.py 0.3.4
```

That moves every fragment under a new version heading in `CHANGELOG.md`, deletes the fragments,
and leaves the result for the release commit to carry. Nothing else touches `CHANGELOG.md`.
