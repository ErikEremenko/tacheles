# Why tacheles exists

Moved out of the README on 16.12.2026, which had grown to 4,900 words with installation
starting a third of the way down. None of this is needed to use the tool.

## Why this exists

The bottleneck in working with coding agents is not typing speed. It is the small, constant
reluctance to explain something properly.

You know the shape of what you want. Writing it out means four paragraphs of context: what the
code does now, what it should do instead, which edge case bit you last time, what not to touch.
Every one of those paragraphs has a cost, and when you are tired or in the middle of something
else you pay it by writing less. You send three lines instead of thirty, the agent guesses at the
rest, and you spend the afternoon correcting work that would have been right if you had just said
the whole thing.

Speaking it costs almost nothing. So you say the whole thing, first time.

That is the actual win, and it is not about words per minute. Building
[PolySimulator](https://polysimulator.com), a paper-trading platform for Polymarket prediction
markets, we run a lot of agents at once. The scarce resource is not keystrokes, it is attention:
holding the architecture in your head, reading what came back, judging whether it is right,
deciding what happens next. Composing precise English is a tax on exactly that attention. Paying
it ten times a day leaves less of you for the parts that actually need a person.

Which is what the name is about. *Tacheles reden* means saying the thing plainly and getting on
with it, with no throat-clearing and no working up to it. Say what you want; let the work start.

There was one thing standing in the way on Linux. Dictation here is bad. Browser microphone
buttons are flaky, desktop apps cannot type into other apps on Wayland, and local models either
want a GPU or mangle every technical term. Every tool that got this right turned out to be
macOS-only, which I discovered the hard way while looking for a name: the good ones were already
taken by macOS dictation apps.

And general transcription mangles developer speech specifically. It writes "P and PM" for `pnpm`,
"fast API" for `FastAPI`, "red is" for `Redis`, and turns a colleague's name into something
unrecognisable. When half your sentences carry identifiers, that is not a small annoyance, because
fixing the transcript costs more than typing it would have. The friction comes straight back, just
somewhere else.

So tacheles sends your vocabulary with every request, corrects what comes back against that same
vocabulary, and permanently learns whatever you tell it once. The point is that dictating stays
cheaper than typing all the way through, including the proofreading.

It is ~3,700 lines of Python that shells out to tools you already have (`pw-record`, `wl-copy`,
`notify-send`) and uses OpenAI, or a local Whisper server, for the hard part.

*Tacheles*, from the Yiddish **תכלית** *takhlis*, "purpose", is the German idiom for talking
plainly and getting to the point. *Tacheles reden.* Pronounced **TAH-khe-les**.

## Why not just use the dictation built into your editor?

Because it was not built for this. Dictation bundled into AI tools tends to transcribe
*everything*: every "um", every false start, every repeated word. You get a wall of text and then
have to edit it. And none of it knows what `pnpm` is.

tacheles takes the opposite position on both counts:

| | Built-in dictation | tacheles |
|---|---|---|
| Filler words | Transcribed verbatim | Dropped, while keeping how you actually talk |
| Your jargon | Guessed phonetically | Sent as vocabulary, then corrected against it |
| Getting it wrong twice | Every time | Teach it once, never again |
| Mixed languages | Usually one language wins | Each kept in its own script |
| Where your audio goes | Their servers | OpenAI, or nowhere but your own machine |

## How this was built

Written by [Erik Eremenko](https://github.com/ErikEremenko), largely with
[Claude Code](https://claude.com/claude-code) driving the keyboard. I am stating that plainly
because it is true and because you can see it in the commit history anyway. A project about
dictating to AI agents that hid its own use of them would be a bit ridiculous.

What that means for you as a user or contributor: every design decision here was tested against
this machine rather than assumed, and the awkward findings are documented rather than smoothed
over: the ~100 ms clipboard wait, the refusal to type on non-US layouts, the German compound word
that silently inverted meaning. Where something is unverified, it says so.

If you find something that was clearly never exercised, open an issue. That is the failure mode
worth watching for, and I would rather hear about it.
