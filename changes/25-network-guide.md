- **`tacheles network --guide` explains the three network settings and shows what is set.**
  `--set-proxy`, `--set-ca` and `--set-relay` sound alike and do entirely different things, and
  nothing in the tool said which was which — so somebody who configured a relay once had no way to
  remember how the second time. Each is now listed with the symptom it answers (a company proxy, a
  proxy that signs HTTPS with its own certificate, an API blocked outright), the command to paste,
  and its current value. The relay token is never printed: whether one is stored is useful, the
  value is not.
- The short form of the guide is printed above `tacheles network`'s live checks, so one command
  answers both "how do I set this?" and "does it work?".
- **"Start dictation / Stop and transcribe" on the Windows tray**, which macOS gained in 0.3.10.
  It is the first item on both, because where a hotkey is taken by another application it may be
  the only way in.
- **"Network setup…" in the tray and the menu bar**, which writes the guide out and opens it with
  whatever handles plain text — no terminal, because on a managed machine a dictation tool opening
  a terminal window is one more thing somebody has to explain.
- A parity test now walks one table of required menu items across both desktop agents, so a
  platform cannot quietly lose one again — which is exactly how "Start dictation" came to exist on
  macOS and not on Windows. It also catches a menu label pointing at a method nobody wrote, since
  pystray swallows the traceback from one.
