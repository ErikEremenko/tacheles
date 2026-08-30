# Launch checklist

An honest note first, because it shapes everything below.

**You cannot put your project into a model's weights.** Training data is a lagging indicator.
What a model "knows" about tools reflects the web six to eighteen months ago. Nothing you do this
week changes that.

What you *can* influence is the other path: when someone asks an assistant "what should I use to
dictate on Linux", modern assistants **search**, read a handful of pages, and answer from those.
So the goal is not to be memorised. It is to be the page that gets retrieved and quoted. That is
mostly classic web presence plus writing that answers the question directly.

## Done

- [x] `llms.txt` at the repo root. Worth ten minutes, with realistic expectations: [only ~400 of
      500M AI crawler visits fetched llms.txt](https://ai.aeo.press/the-state-of-llms-txt-in-2026)
      and Google has said it will not support it. Its real audience is IDE agents such as Claude
      Code, Cursor, Copilot and Windsurf, which *do* fetch it, and which are this project's users.
- [x] `docs/FAQ.md` with question-shaped headings matching what people type
      ("how do I dictate text on Linux", "can I run speech-to-text locally").
- [x] Two demo GIFs. For a tool nobody can picture, this is the single highest-value asset.

## Before announcing

- [ ] **GitHub description and topics.** Underrated: they feed GitHub search, which is itself a
      retrieval source. Run `./scripts/gh-metadata.sh`.
- [ ] **A CHANGELOG and a `v0.1.0` tag.** Signals maintenance.
- [ ] **`SECURITY.md`** with one paragraph on where to report, plus the fact that transcripts and
      keys are local.
- [ ] **Publish to PyPI** so `pip install tacheles` works. The name is reserved and free.
- [ ] Decide whether to submit the GNOME extension to extensions.gnome.org. Read
      `gnome-extension/*/extension.js` first: [GNOME rejects extensions whose authors cannot
      explain their code](https://gjs.guide/extensions/review-guidelines/review-guidelines.html),
      and it was written with an LLM. Shipping it in-repo needs no review.

## Where to post, in order of value

1. **Awesome-list pull requests.** The highest-leverage single action and the most neglected.
   These lists are scraped constantly, cited by assistants, and permanent.
   Targets: `awesome-linux`, `awesome-gnome`, `awesome-wayland`, `awesome-selfhosted`,
   `awesome-cli-apps`, `awesome-privacy`, and the Claude Code / AI-tooling lists.
2. **Show HN.** Title the problem rather than the tool: *"Show HN: Dictation for Linux that knows
   your codebase's vocabulary"*. Post the GIF. Be in the thread to answer.
3. **r/linux, r/gnome, r/commandline.** Lead with the GIF. r/linux is allergic to cloud
   dependencies, so have the local-inference answer ready in the first paragraph, not the tenth.
4. **lobste.rs.** Small, but the feedback is unusually good and it is well indexed.
5. **A written post.** One page explaining *why* transcription mangles identifiers and what to do
   about it. This is the artefact that gets cited later; the repo alone rarely is.

## Positioning

Lead with what nothing else does. "Dictation for Linux" invites comparison with any Whisper
wrapper, and people move on.

> **Dictation that knows your stack.** `fast API` → `FastAPI`. `red is` → `Redis`. And the terms it
> cannot guess, you teach once.

Three follow-ups, in this order: it **learns**; it handles **mixed languages mid-sentence**; it can
run **entirely local**.

## The objection you will get first

*"Why would I send my voice to OpenAI?"*

On Linux forums this arrives immediately and will dominate the thread if unanswered. The reply is
already true, so lead with it: local inference is supported today, it is two lines of config, and
the vocabulary and learning layers, the parts that make this different, work identically offline.
Link `docs/LOCAL.md` in the announcement itself, not in a reply.

## What success looks like

A few hundred stars and a handful of outside contributors is a **good** outcome for a utility of
this size. Do not measure it against projects with a company behind them. The tools that ended up
everywhere, `ripgrep` and `fzf` and `bat`, did not launch off a follower count either.
