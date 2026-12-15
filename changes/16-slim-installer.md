- **`tacheles selftest`** answers one question: does this build work on this machine? It checks
  what a packaged build can get wrong — that its modules import, that PortAudio loads, that the
  bundled vocabulary came along, that the configured chords parse — and nothing that needs a
  network, a microphone, an API key or a desktop session. So it gives the same answer on a CI
  runner as on a work laptop. It deliberately does not check whether tacheles is *configured*:
  `doctor` does that, and conflating "this build is broken" with "you have not set it up yet" is
  what made the original failure invisible. The exe installed, the hotkey registered, the icon
  appeared, and every dictation failed because PortAudio could not load the DLL the build had
  extracted into `%TEMP%`.
- **The Windows installer now chooses between two routes and checks its work.** It installs the
  self-contained build, runs `selftest`, and falls back to `py -m pip install --user` when the
  build will not run here — a blocked executable, or a DLL it cannot load. `$env:TACHELES_MODE =
  'python'` asks for the Python route outright; it installs no new executable of ours at all,
  which is the route for a managed machine.
- **`install.ps1` decides and nothing else.** Download, expand, find an interpreter, hand over to
  `tacheles setup`. The shims, the Start-menu entry, the login item and the PATH question are all
  subcommands now, so they are tested, and so `tacheles uninstall` removes exactly what was
  created rather than a second list that drifts.
- **CI parses `install.ps1` on the Windows runner.** It is fetched from `main` and piped into
  `iex`, so a syntax error in it reaches everyone who runs the one-line install — and until now
  nothing parsed it at all: not the Linux jobs, and not the machine it is usually written on,
  which has no PowerShell. The exe smoke test also runs `selftest`, which is the same check the
  installer makes, so a build that fails on a real machine but passes in CI tells us the
  difference is the machine.
