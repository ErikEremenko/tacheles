# Recordings

Both GIFs are produced by [vhs](https://github.com/charmbracelet/vhs), which scripts a headless
terminal rather than capturing a screen. Nothing from a real desktop appears in them, and they are
reproducible:

```bash
cd /tmp && mkdir -p demo && cd demo     # the tapes expect a throwaway config here
vhs vocabulary.tape
vhs multilingual.tape
```

The `.tape` files are the source. If you change the CLI's output, re-record rather than editing
the GIF — a recording that no longer matches the tool is worse than none.
