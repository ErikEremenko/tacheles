# Changelog

## 0.3.12 (2026-12-16)

- **The control token's privacy on Windows is now measured rather than inferred.** The claim that
  only the user could read it rested on reasoning — `%TEMP%` is `%LOCALAPPDATA%\Temp`, inside the
  profile, whose inherited ACL is correct — which is almost certainly true and was not checked. The
  POSIX mode bits Python reports on Windows are fiction (`stat()` says 0666 for a file no other
  account can touch), so nothing was being verified at all. The file's DACL is now read through
  `GetNamedSecurityInfo` and must grant nobody but this user, SYSTEM and Administrators.
- Through the Win32 API rather than by parsing `icacls`, whose output is localised: on a German
  Windows the account names come back in German, and a grep for "Everyone" finds nothing while
  everyone has access. SIDs are the same in every language.
- **A measurement that cannot be taken is reported as a failure, never as a pass** — an unreadable
  ACL, a missing file and an empty DACL all answer "not verified" rather than "fine".

- **Fixed: the Recent transcripts submenu showed nothing on macOS.** "Copy last" worked and the
  History window showed everything, because both read the history file when clicked. The submenu was
  built **once, while the menu was being constructed** — at startup, when a new install has no
  transcripts — and never rebuilt. Its own docstring said the contents were "built each time the menu
  opens"; that described the intention and was never true of the code.
- The submenu is now a callable, so the backend regenerates it when the menu is shown, **and** the
  agents tell the tray when a transcript arrives. Both are needed: pystray's documentation is
  explicit that where a dynamic value changes because of an outside event, `update_menu()` must be
  called, because not every platform regenerates a menu when it is displayed — and macOS is such a
  platform. A transcript finishing is exactly that kind of event, whether it came from the hotkey,
  the menu or `tacheles stop` in a terminal.
- Linux never had this: the GNOME extension rebuilds its lists on `open-state-changed`. A test now
  holds that true rather than lucky.
- The parity test asks a harder question about this item. "Recent transcripts exists" was true on
  all three platforms while it was broken on one, so it now checks that the entry is declared as a
  rebuilt submenu and that something tells the tray when the history changes.

- **Fixed: `tacheles config show` printed credentials stored in the config file, in every release
  up to 0.3.10.** It dumped the configuration verbatim, so anything kept there appeared in full.
  `docs/NETWORK.md` promises a proxy password is never printed back; this printed it.
  - **A proxy password is affected in every version.** `[network] proxy` has no keychain path —
    credentials live in the URL in `config.toml` — so `http://user:password@proxy:8080` has always
    been shown complete.
  - **A relay token is affected only where it is in the config file**, which happens when the OS
    keychain was unavailable. `tacheles network --set-relay-token` says which of the two it did at
    the time: "stored the relay token in the OS keychain" means it was never in the file and was
    never printed. Where it fell back to the file, `config show` printed it.
  - **If you have shared `config show` output, rotate whatever appeared in it** — the proxy
    credentials with whoever issued them, and the relay token by setting a new one.
- The network guide (`tacheles network --guide`) had the same defect, but it was written for 0.3.11
  and **0.3.11 was never released**, so no published version printed the proxy there.
- There is now one `redact_url`, called by every display path, and `redact_config` for whole-config
  output. Credentials are matched **by the shape of their name** rather than by a list, so a
  setting added later is covered by default. The host and port survive, because "proxy \*\*\*" tells
  nobody whether the address is the one their IT department gave them.
- A test walks every display path with a proxy that has a password and a token that looks like one
  and fails if either appears, including in the file the **Network setup** menu item writes to disk.
## 0.3.11 (never released; its changes ship in 0.3.12)

- **Fixed: setting a Windows certificate path destroyed the config file.**
  `tacheles network --set-ca C:\Users\alex\certs\corp-root.pem` is the documented remedy for
  a corporate proxy that inspects HTTPS — the single reason `[network] ca_bundle` exists — on the
  one platform where paths contain backslashes. Three separate defects:
  - The value went into a TOML basic string unescaped, where `\U` begins a unicode escape, so the
    **whole file stopped parsing**. Not only the new setting: the API key's location, the hotkeys
    and every profile stopped loading too, after a command that printed success.
  - `C:\temp\ca.pem` was worse than a parse error where it parsed at all, because `\t` is a valid
    escape — a path with a tab in it, whose only symptom is a certificate that cannot be found.
  - When the key was already present the rendered value was handed to `re.sub` as a replacement
    *template*, so the command died with `PatternError: bad escape \U` before writing anything.
- A Windows path is now written as a TOML literal string (`ca_bundle = 'C:\Users\…'`), which is the
  idiomatic form and stays readable to whoever opens the file next. Values a literal string cannot
  hold — an apostrophe, a control character — fall back to a properly escaped basic string.
- **A config that does not parse now explains itself.** It takes down every command, `doctor`
  included, so there is no later place to explain it: the message shows the offending line and, for
  the usual cause, the exact corrected line to paste.

- **`tacheles toggle`, `start`, `stop` and `cancel` now work on Windows and macOS.** They used to
  refuse: the recording lives inside the one `tacheles run` process that owns the keyboard hook,
  the microphone and the icon, and a second process had no way to reach it. That made four
  commands platform-specific for a reason no user has any interest in — a script, a Stream Deck
  button or an `ssh` one-liner that worked on Linux failed on the other two. They now forward the
  instruction to the running app and print what it says, transcript included, exactly as on Linux.
- **Local transports only**: a unix socket on macOS, a named pipe on Windows. Deliberately not a
  loopback TCP port: nothing here needs a network. A listening port would be reachable by every
  other process on the machine, would need its own authentication against that, and could collide
  with whatever else wanted the number.
- **Authenticated with a token** read from a file only the user can read, compared with
  `compare_digest`. A named pipe is reachable by other accounts on a machine unless its ACL says
  otherwise, and the answer to "could another user on this laptop start a recording" should be no
  rather than probably not.
- **Four verbs and nothing else.** No instruction can name a file, a command or a path; the agent
  runs exactly what a hotkey press runs, auto-stop included, so a recording started this way is not
  a second-class recording.

- **Added `PARITY.md`**: what each of Linux, Windows and macOS can actually do, feature by feature,
  read from the code rather than remembered. It separates real gaps from deliberate differences —
  one process per hotkey press on Linux, GNOME's keybindings and extension, Wayland refusing
  synthetic keystrokes — so nobody spends a week "fixing" a design decision.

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

- **One table now decides what every platform's menu offers.** "Start dictation" existed on macOS
  and not on Windows; "Network setup" existed on neither. The fix is not a checklist in a test —
  that would be a second list to forget — but a single table in `tacheles/menu.py` that the parity
  test walks and the GNOME extension is *generated* from. `scripts/generate_menu_json.py` writes
  `menu.json`, and a test fails when the committed file and the table disagree, so the extension
  cannot drift.
- **Linux gains Open history…, Transcribe the failed recording and Network setup…**, each one a
  call to a command that already existed. The GNOME indicator now builds those entries from the
  generated table rather than listing them in JavaScript.
- `tacheles network --guide --show` writes the guide out and opens it, which is what the menu item
  on all three platforms now calls — one implementation rather than three that drift.
- Where an item is deliberately absent, the table records **why**: Linux needs no *Reload settings*
  because every hotkey press is a new process that reads the config, so an edit is already in
  effect, and it has no *Quit* because there is no process to quit. Windows and macOS need no
  *Choose profile* or *Test microphones* because each profile has its own hotkey and `tacheles
  mics` covers the other. A test asserts that an item missing from a platform has a reason
  recorded, so nobody "fixes" a decision later.
## 0.3.10 (2026-12-15)

- **macOS now works with only the Microphone permission.** Input Monitoring and Accessibility both
  ask for an administrator password, which a company-managed Mac will not give you, and until now
  a locked-down Mac got a menu-bar icon that could not hear its own shortcut.
  - **Hotkeys are registered with the window server** (Carbon `RegisterEventHotKey`) instead of
    watched for with a keyboard tap. The window server delivers only the one chord, so there is
    nothing to observe and nothing to permit. Every shortcut tacheles ships registers this way; a
    chord that cannot be registered still falls back to the tap, which still needs Input
    Monitoring.
  - **Without Accessibility the transcript is left on the clipboard** and the banner says to paste
    it. This was already the behaviour — the permission is checked before anything is synthesised,
    because a denied Accessibility makes `CGEventPost` succeed and macOS silently drop the event.
  - **The menu-bar icon has Start dictation / Stop and transcribe**, so dictation works with no
    hotkey at all. It is the first item, because on a managed Mac it may be the only way in.
  - **`tacheles doctor` calls both permissions optional** and says what happens without them,
    rather than reporting two errors the user has no way to fix. It also says plainly that
    granting them needs an administrator, which on a managed Mac means asking IT.
- Registered hotkeys cannot swallow the keystroke, so the chord also reaches the focused
  application — a real difference from the tap, and the reason the shipped chords are
  modifier+Space, C and Escape.

- **Fixed: `tacheles update` could not reach GitHub from a frozen build.** PyInstaller bundles the
  `ssl` module but not OpenSSL's compiled-in certificate path, so `create_default_context()` came
  back with an empty store and every HTTPS request failed with `CERTIFICATE_VERIFY_FAILED` — the
  same gap python.org ships *Install Certificates.command* to close. The API path never showed it
  because httpx verifies against certifi; only the updater used a bare urllib opener. The result
  was a machine where `tacheles network` was entirely green and `tacheles update` could not fetch
  the version number from a site the user had downloaded the binary from an hour earlier.
- The updater now verifies against the same certificates as the API client — a configured
  `[network] ca_bundle` first, then the system store, then certifi — and uses a configured
  `[network] proxy`, which it previously ignored.
- **It also says what actually failed.** "That is usually the network" is equally true of a blocked
  port, an expired certificate and a typo, and tells nobody which to go and fix. A certificate
  failure now names itself and prints the `--set-ca` line; a name that does not resolve is called
  DNS; a timeout suggests `--set-proxy`; an HTTP error reports its status.
## 0.3.9 (2026-12-15)

- **Fixed: a failure while starting a recording could leave the microphone open.** Both recorders
  opened the microphone, registered it, and only then wrote the small file that records which
  process owns the capture. If that write failed — a full disk, a read-only data directory, a path
  a sandbox refuses — the error propagated with the stream still live. The caller saw the start
  fail and never called stop, and stop could not have helped anyway, because it reads the owning
  pid from the file that had just failed to be written. On Linux, where the capture is a separate
  process, the microphone stayed open for the rest of the session owned by a pid that nothing —
  not the next hotkey press, not `tacheles stop` — could look up. There was no tray icon, no
  notification and no output to say so.
- The microphone is now closed before the failure is reported, and the message says so explicitly,
  because whether it is still live is the one thing the user cannot check for themselves.

- **Fixed: the macOS instructions described a prompt most people will never see.** The README said
  the installer "clears the quarantine flag the download carries"; the installer deliberately
  leaves it in place, and the same README said so correctly sixty lines further down. Whether
  macOS blocks the binary depends on how it arrived, so the installer now checks and says which
  case you are in:
  - Installed with the `curl` line: **no prompt**. The quarantine flag is attached by the
    application that downloads a file, and the Unix networking tools are not among them, so there
    is nothing to allow. An Apple silicon binary still needs at least an ad-hoc signature to run
    at all, and PyInstaller applies one at build time.
  - Downloaded in a browser and expanded by double-clicking: quarantined, **and so is every file
    in the folder**. *Open Anyway* covers the file you launched, and you may be asked again as the
    bundled libraries load. The installer names the one command that clears the folder, states
    plainly what it gives up, and still will not run it for you.
- The installer now says **`tacheles setup`** as the next step whenever macOS blocked the binary,
  because setup has already failed inside the installer by that point.
## 0.3.8 (2026-12-15)

- **Fixed: a learned correction could silently corrupt what you actually said.** Aliases are
  applied before every other tier with no spell check in front of them, which is right for
  "coobernetties" and wrong for "air france". Three corrections in one real alias file were
  verified to be rewriting ordinary text: `we flew Air France to Berlin` became `we flew Erfurt
  to Berlin`, `Pyotr Tchaikovsky said` became `Pjotr Tschaikowsky said`, and `the VX metric` became
  `the Vexley metric`.
- **An alias can now be `careful`**: applied only where the words around it show a
  mistranscription. `tacheles fix --careful` sets it, and a correction held back is *offered* for
  `tacheles review` rather than dropped, so one that was right this time is a confirmation away.
- **No alias of any tier corrects away a term that is in your vocabulary.** No dictionary contains
  VX, pnpm or Dokploy, so the spell check cannot defend them; the profile is the list of words
  you say on purpose. Teaching a correction whose misheard form is already a vocabulary entry
  makes it careful automatically — that is the one automatic downgrade, because a vocabulary
  entry is an explicit statement of intent rather than a guess.
- **Ordinary language is reported, not downgraded.** The shipped aliases include `cloud code` for
  `Claude Code`, which is made entirely of ordinary words and is nonetheless always a mishearing;
  downgrading it would stop it firing at all and nobody would notice until the corrections quietly
  stopped working. Whether a phrase is wrong in *every* context is judgement, and judgement stays
  with the person.
- **`tacheles fix` now checks its work.** It says when the misheard form is ordinary language or
  already in your vocabulary, and when the replacement itself looks misspelled — offering the
  vocabulary's own spelling where there is a close match. The shipped alias file has stated this
  rule in a comment from the beginning — "The misheard form must not be ordinary English" — and
  nothing enforced it, so the rule bound the file the project maintains and not the path that
  writes most of the aliases.
- **`tacheles aliases --check`** audits what is already stored and **changes nothing**. These are
  corrections somebody taught on purpose, and rewriting them because a heuristic disagrees would
  be a worse betrayal than the bug. Every suggestion comes with the command that would apply it.
  On a real 40-alias file it finds 11 worth a look, including `carromeer -> Carromere`, where
  the vocabulary spells it Carrowmere and the typo had been corrupting transcripts silently since
  the day it was taught.
- Aliases taught before tiers existed keep behaving exactly as before, and an always-apply alias
  is still stored as a bare string, so the file reads the way it always has.
## 0.3.7 (2026-12-15)

- **`tacheles` is a command in every terminal on Windows.** `tacheles install-shims` writes
  `tacheles.cmd`, `tacheles-restart.cmd` and `tacheles-update.cmd` into
  `%LOCALAPPDATA%\Microsoft\WindowsApps`, which Windows already keeps on PATH — so they answer in
  the terminal that is open rather than the next one. A pip install otherwise leaves its console
  script in `%APPDATA%\Python\PythonXYZ\Scripts`, which is on nobody's PATH; pip itself warns
  about it.
- **`tacheles autostart on | off | status`** manages starting at login, and names the shortcut it
  made so it can be found and removed. A visible `.lnk` in the Startup folder, deliberately: no
  registry Run key, no scheduled task, nothing that only a tool like autoruns would reveal.
- **Behaviour change: `tacheles setup` now also writes the shims and turns autostart on.** That is
  what "install" means to the person running it, and both were previously something somebody had
  to be told to do by hand. Setup prints one line naming the Startup shortcut's full path and
  `tacheles autostart off`, because autostart that cannot be found is autostart that cannot be
  turned off.
- **`tacheles update` rewrites the shims after upgrading**, so one left pointing at an interpreter
  that has moved is repaired rather than left to fail silently — and a hand-written shim from
  before this existed is replaced by the canonical one.
- `tacheles autostart` means the same thing on macOS, where it manages the LaunchAgent. One
  command rather than two that happen to share a spelling.
- The shims, the Start-menu entry and the login item are defined in one place, which is the same
  list `tacheles uninstall` removes. Two lists in two languages is how an installer and its
  uninstaller drift apart.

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
## 0.3.6 (2026-12-15)

- **`tacheles update`, `tacheles restart` and `tacheles uninstall` are real commands now**, on
  every platform that has a background app. `update` finds the newest release, upgrades, and
  restarts the app; `--check` only reports. A self-contained build is told to re-run its installer
  rather than having pip pointed at it.
- The install kind is **worked out rather than recorded**: `sys.frozen` for a frozen build, the
  module's own path for pipx against ordinary pip. A recorded mode would be more precise and
  useless to everyone who installed before the record existed, which today is everyone.
- **The newest version comes from the redirect of `/releases/latest`, not from `api.github.com`.**
  That endpoint allows 60 unauthenticated requests an hour per IP, shared by everyone behind a
  corporate NAT, so an update check is precisely the thing that finds the limit already spent.
- **Fixed: `tacheles` reported its own install as an older one.** Right after a restart it said
  the hotkey was held by a Python install and offered to uninstall it — naming the pid of the copy
  just started. The agent runs under `pythonw.exe` and a typed command under `python.exe` from the
  same directory, so "another process" was being read as "another install". It now says
  "tacheles is running (pid N)" and only mentions uninstalling when the holder really is a
  different installation.
- `uninstall` also removes the `.cmd` shims from `%LOCALAPPDATA%\Microsoft\WindowsApps`, and for a
  Python install prints the one command it cannot run itself — Windows does not let a process
  delete the package files it is running from.
- A test about the tests: one whose name claims a platform must also force that platform. Three
  CI failures in one day were the same shape — a test that reads a platform-dependent value,
  passes on the machine it was written on, and fails on the runner it was named after. Each was
  found by CI rather than by running the suite, because locally they were all green.
## 0.3.5 (2026-12-15)

- Same features as 0.3.4 (transcript history window, Recent transcripts in the tray). 0.3.4 was tagged but never released: its release builds ran the new changelog-fragment check, which only applies to pull requests and failed on the release commit by design. The check now runs on pull requests only.

## 0.3.4 (2026-12-15, not released)

- **Past transcripts are now reachable from the UI.** `tacheles history --window` opens a
  searchable window: newest first, with the date and time of each dictation, a live filter, and a
  Copy button that puts the full transcript back on the clipboard. Double-click or Ctrl+C on a
  row does the same, Escape closes it.
- **The tray and menu-bar menus gained *Recent transcripts*** — the last ten, each showing its
  time and first words, with a click to copy — **and *Open history…***. The submenu is rebuilt
  every time the menu opens, so a dictation made a moment ago is in it.
- `tacheles history --find TEXT` searches from the terminal, for the same reason.
- The window is a command first and a menu item second. It works from a plain `pip install` with
  no tray at all, and it still works when the tray icon silently fails to load, which it does
  whenever pystray or Pillow cannot be imported. The menu items just launch the command, in their
  own process, because tkinter needs the main thread and the tray icon already has it.
- Copying goes through the platform clipboard rather than Tk's own. Tk discards its clipboard
  when the process exits, which for a window somebody closes straight after copying would be
  exactly the wrong moment.
- Changelog entries now live in `changes/`, one file per pull request, assembled into
  `CHANGELOG.md` only at release time. Every pull request used to edit the top of the changelog,
  so every pull request conflicted with every other one, and a release in the middle renamed the
  heading they had all written under — which on 15.12.2026 cost three rounds of conflict
  resolution across four branches and made a day's work look slow from outside.
## 0.3.3 (2026-12-15)

Changes aimed at one thing: an unsigned binary that does not look like something it is not. None
of this makes tacheles trusted — only a signature does that — but a build that identifies itself,
unpacks nothing at runtime and leaves the operating system's warnings in place gives security
software far less to object to, and gives the person running it the decision.

- **The Windows and macOS builds are now `--onedir`, not `--onefile`.** A onefile binary unpacks
  itself into a temporary directory and executes from there at every launch, which is a long-
  standing malware heuristic because it is what droppers do. A onedir build keeps its interpreter
  and libraries on disk and unpacks nothing; it also starts faster. The release assets are
  therefore `tacheles-windows.zip` and `tacheles-macos-arm64.tar.gz`, and the installers expand
  them. Both installers fall back to the old single-file asset when a release does not carry the
  new one: these scripts are fetched from `main` rather than from a tag, so they have to work
  against the release that is current at the time, not the one they shipped with.
- **The exe carries version metadata and an icon.** Company, product, version, description and
  copyright, generated from `tacheles.__version__`, plus a multi-size icon generated from the
  same drawing that makes the tray icon, so neither can drift. An unsigned binary that identifies
  itself as nothing at all scores worse than one that says what it is.
- **`install.ps1` no longer calls `Unblock-File`, and the macOS installer no longer strips the
  quarantine flag.** Both cleared the operating system's "came from the internet" mark so its
  warning would not appear. Removing that mark is itself a documented evasion technique, and on a
  managed machine doing it silently on someone's behalf is the wrong default. Both prompts now
  appear, both are documented for what they are, and answering them is the user's decision.
- **A pure-Python install route**, for machines that block unknown executables:
  `uv tool install git+https://github.com/ErikEremenko/tacheles@v0.3.1`. It ships no binary and
  runs under a Python the machine already permits. The README also says plainly which prompts
  signing would help with and which it would not: a block by administrator policy is a
  conversation with whoever set it, not a packaging problem.
- The macOS CI builds Apple silicon only. The Intel leg doubled every run, and an Intel Mac has
  the pure-Python route.

Four correctness fixes from the review of 0.2.0 and 0.3.0. Two of them lost data or sent it
somewhere it should not have gone, and none of them failed loudly.

- **Fixed: audio meant for a local backend could be sent to a proxy.** An `HTTPS_PROXY` from the
  environment was converted into an explicit proxy for the HTTP client, which overrides httpx's
  own `NO_PROXY` handling — and that client also serves the local backend. A machine with a proxy
  configured and `NO_PROXY=127.0.0.1` would have uploaded its localhost audio to the proxy anyway,
  which defeats the one thing the local backend is for. An environment proxy is now left to httpx
  to resolve, a configured one is never applied to a host that `NO_PROXY` excludes, and loopback
  is excluded always, whatever is configured.
- **Fixed: on macOS a paste could be reported as successful and then take the transcript away.**
  With Accessibility denied, `CGEventPost` posts the event and macOS discards it: nothing raises
  and nothing reports a failure. Delivery therefore claimed a successful paste, and the clipboard
  restore behind it replaced the transcript a second later — so the text was in no application and
  no longer on the clipboard, and the user had been told it worked. The permission is now checked
  before anything is synthesised, and a paste that cannot be delivered leaves the text on the
  clipboard and says why.
- **Fixed: a recording whose writes failed was transcribed as a short one.** The WAV writer thread
  recorded the error and kept draining, and nothing read it, so a file missing the end of a
  sentence stayed readable and plausible. It is now reported after the file is finalised, which
  keeps the partial recording for the existing failed-recording path instead of silently
  transcribing a prefix.
- **Fixed: `audio.source` was handed to the recorder as a device name.** With `fallback = false`,
  the shipped default `source = "builtin"` asked for a device literally called "builtin" and found
  none, so recording failed outright; `tacheles calibrate` did the same even with fallback on,
  because it never resolved at all. `audio.recording_candidates` now does the resolution in one
  place, and `fallback` decides how many of the resolved devices to keep rather than whether to
  resolve.
- An explicit device name is no longer stripped of surrounding whitespace. MME truncates names to
  31 characters and the 31st is frequently a space, so stripping produced a name matching no
  device — silently, and on exactly the platform where device names are hardest to type.

- **`tacheles uninstall`** removes an installed build: the binary, the Start-menu and Startup
  shortcuts and the PATH entry on Windows; the login item, the binary and the symlink on macOS.
  Settings, history and recordings are kept unless `--all`, and `--dry-run` lists what it would
  remove. On Linux it says how to uninstall whatever installed it rather than guessing.
- **`doctor` and `run` now name which copy of tacheles holds the hotkey**, not merely that one
  does. The agent records its pid and the executable it was started from, so "already running"
  becomes "an installed build at ... holds the hotkey, and `tacheles uninstall` removes it". This
  is the failure that was hardest to diagnose: an exe from an earlier install, still launched by
  its Startup shortcut at every login, owning the global hotkey and failing on every press, while
  a newly installed copy reported itself healthy and never saw a keystroke. `doctor` warns
  specifically when the copy holding the hotkey is a different kind of install from the one asking.

- **Every dictation made a wasted round trip to /v1/models before uploading anything.**
  `resolve_model` ran first to pick a model the key can see, and the answer changes about once a
  year. Measured from Linux on a warm connection it was **807 ms of a 1387 ms dictation — 58% of
  it** — and over a slow link it doubled the number of round trips rather than adding a fixed cost.
  The preferred model is now tried directly, and the model list is consulted only if the API
  actually refuses it, which also preserves the fallback behaviour. Measured again afterwards:
  **1387 ms → 511 ms**.
- **The API client is reused between dictations**, so the TLS connection stays warm. It was
  rebuilt every time, which on an inspected or distant link can cost as much as the transcription.
- **Per-stage timings are recorded for every dictation** — encode, api, correct, deliver — and
  written to the history log. `tacheles history --timings` shows them, and `doctor` prints the
  last dictation's breakdown and warns when it took more than four times the audio length. "That
  took ten seconds" is otherwise impossible to act on, especially on a machine nobody can reach.
- `latency_s` in the history was measured from after the model was resolved, so it under-reported
  what a dictation actually cost. The new `timings.total` covers the whole thing.

### On the model

`gpt-transcribe` is already the fastest of the four, measured per model on the same clips through
the same connection (median of 3, Linux, direct):

| model | 2 s clip | 10 s clip |
|---|---|---|
| **gpt-transcribe** | **0.72 s** | **0.69 s** |
| gpt-4o-mini-transcribe | 0.81 s | 0.61 s |
| gpt-4o-transcribe | 1.02 s | 0.86 s |
| whisper-1 | 0.85 s | 0.98 s |

So there is no faster model to switch to, and the default needs no change. Latency barely tracks
clip length, which is why a two-second clip taking ten seconds was never about the audio.

## 0.3.2 (2026-12-15)

- **The transcript now stays on the clipboard after a paste.** It is the question people actually
  ask — "can I paste it again myself?" — and the answer was no: the clipboard restore put the
  previous contents back a second later. `restore_clipboard` therefore defaults to off on Windows
  and macOS, and the toast says "Pasted and copied" rather than leaving it to be guessed.
- **Fixed: with the restore on, it could take the transcript away entirely.** It only checked the
  clipboard sequence number, and pasting does not change that number — Ctrl+V reads the clipboard,
  it does not write to it. So the check passed after every paste, delivered or silently dropped,
  and a paste that went nowhere left the transcript in no application and no longer on the
  clipboard. It now also requires that the clipboard no longer holds the transcript, which is the
  only evidence that something took it.
- **Windows picks the paste chord from the focused window**, as the GNOME extension does on Linux.
  A console host or PuTTY wants Ctrl+Shift+V, and Ctrl+V there does nothing at all — which is
  indistinguishable from a paste that was blocked.
- **Windows refuses to paste into a window it cannot reach, and says so.** A window belonging to a
  process running at a higher integrity level gets synthesised input discarded, with SendInput
  reporting success. `tacheles paste-target` and `doctor` now name the focused window.

## 0.3.1 (2026-12-15)

- **Fixed: pasting did not work on Windows.** `windows/clipboard.py` still read `Chord.vk`, which
  the shared-hotkey refactor renamed to `Chord.code`, so every paste raised an uncaught
  `AttributeError`: the transcript reached the clipboard and the dictation was then reported as
  failed. The output tests stubbed `send_chord` rather than running it, so nothing caught this —
  there are now tests that build real key events through the real parser.
- **Fixed: `install.sh` no longer installed anything on Linux.** The macOS installer had been
  written over it, and it exited with "this installer is for macOS" while README and llms.txt
  still pointed Linux users at it. One script now serves both: `./install.sh` from a clone gives
  Linux its private virtualenv and GNOME shortcuts, and the `curl | bash` one-liner gives macOS
  its binary. `tests/test_install.py` runs both branches.

**0.3.0 was tagged but never released.** Its builds were cancelled when the two faults above were
found, no assets were published, and everything intended for it is in 0.3.1.

## 0.3.0 (2026-12-15, not released)

- New optional `relay/`: a Cloudflare Worker you deploy yourself, so a machine on an awkward
  network can reach a hostname of yours instead of OpenAI's. It serves only
  `POST /v1/audio/transcriptions` and `GET /v1/models` — everything else is a 404 — and **holds no
  OpenAI key at all**: every client sends its own, which is forwarded untouched and never read,
  stored or logged. Access needs an `X-Relay-Token` per device, stored only as a SHA-256 hash and
  revocable on its own, with a per-device rate limit so a deployed relay is not an open path to
  OpenAI. `GET /` states plainly what it does and that it comes without warranty. No hostname is
  shipped: there is no relay to sign up for, and you run your own.
- `relay/scripts/relay-keys` manages the tokens: `add`, `list` (label, created, last used,
  requests today, status — never a token), `disable`, `enable`, `delete`.
- `tacheles network --set-relay <url>` points a client at one in a single command: it stores the
  address, then asks for the access token with the input hidden and puts it in the OS keychain.
  Your OpenAI key is untouched, because a relay forwards it rather than replacing it. `doctor` and
  `tacheles network` name the endpoint in use, and a 401 from a relay is diagnosed differently from
  a 401 from OpenAI — the first means the access token, the second means your key.
- `tacheles config set` now writes the config file 0600 from the instant it exists, as the key
  file already did, since `[network] relay_token` can hold a credential.

- macOS support. `curl -fsSL https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.sh | bash`
  installs a self-contained binary into `~/.local/bin`, with no administrator rights and no Python,
  clears the download's quarantine flag, registers a LaunchAgent so it returns at login, and runs
  `tacheles setup`, which keeps the OpenAI key in the login Keychain. `tacheles run` then listens
  for Ctrl+Shift+Space (configurable under `[hotkeys]`), records through Core Audio with the Linux
  device rules, pastes with Cmd+V and puts the previous clipboard text back, and shows its state as
  tones and a menu-bar icon. `tacheles doctor` reports the three privacy permissions macOS requires
  — Microphone, Input Monitoring and Accessibility — because each of them fails silently: a denied
  microphone records digital silence with no error at all. Built and tested on GitHub's macOS
  runners, Apple silicon and Intel, with the devices faked; not yet run on real hardware.
- The default macOS hotkey is deliberately not the Windows one. Ctrl+Option+Space is already
  *select next input source* on macOS, as are Ctrl+Space, Cmd+Space and Ctrl+Cmd+Space, and a
  global hook swallows the key it matches.
- The Windows app's platform-neutral half moved to `tacheles/desktop/`: the PortAudio capture
  layer, chord parsing and matching, the recording tones, the status icon, the tray notifier, the
  keychain wrapper, the setup flow and the shared `doctor` sections. `tacheles/windows/` and
  `tacheles/macos/` are now adapters over it, which is what stops the same bug being fixed in one
  and missed in the other. No behaviour changed.

## 0.2.0 (15.12.2026)

- Windows support. `irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex`
  installs a self-contained `tacheles.exe` per user, with no administrator rights and no Python,
  adds Start-menu and Startup shortcuts, and runs `tacheles setup`, which asks for the OpenAI key
  once, checks it with one API call and keeps it in Windows Credential Manager. `tacheles run`
  then listens for Ctrl+Alt+Space (configurable under `[hotkeys]`), records through PortAudio
  with the Linux device rules, pastes with Ctrl+V and puts the previous clipboard back, and shows
  its state as tones and a tray icon. Built and tested on GitHub's Windows runners with the
  devices faked; not yet run on real hardware.
- Config, profiles, aliases and the review queue are read as UTF-8 whatever the locale. Windows
  defaults to cp1252, on which the em dash in the `config init` template was a crash.
- Every recording is saved to `~/.local/share/tacheles/recordings` before anything can reject it,
  and kept after a failure, a cancel, or a recorder that exited on its own. Until now the audio was
  deleted on every outcome, so a take rejected as silence, or one whose upload failed, was lost.
- `tacheles recordings` lists saved recordings; `tacheles retry [N|FILE]` transcribes one again,
  skipping the silence guard. The failure notification has a **Transcribe anyway** button, and the
  top-bar menu has a **Saved recordings** submenu.
- If the recorder has exited by itself (a headset disconnected, a crash), the next hotkey press
  transcribes what it captured instead of starting a new recording over it.
- New setting `audio.keep_days` (default 14; 0 keeps everything).
- The silence guard no longer rejects quiet speech. It averaged the whole take, so at a low input
  volume (background 1, speech around 100) a dictation averaged 40 and was called silence. A take
  now also counts as speech when its loud parts stand 6x above its own background.
- Quiet takes are amplified before upload (`audio.boost_quiet`, on by default); the saved file is
  unchanged.

## 0.1.0

First release. Everything below was tested on Fedora 44 with GNOME 50 on Wayland; other
combinations are supported but less exercised, and the README says which.

### Dictation

- Push-to-talk recording via `pw-record`, `parecord` or `arecord`, whichever is present. Capture
  starts about 65 ms after the hotkey, so the first word is not clipped.
- Transcription with OpenAI `gpt-transcribe`, falling back through `gpt-4o-transcribe`,
  `gpt-4o-mini-transcribe` and `whisper-1` depending on what the key can reach. Request parameters
  are built per model, because `keywords` and `languages` exist only on some of them.
- A local backend for whisper.cpp, faster-whisper-server, Speaches or LocalAI. No audio leaves the
  machine and no API key is needed.
- Delivery to the clipboard, with optional automatic pasting. The paste chord is chosen from the
  window that had focus when recording began, so terminals get Ctrl+Shift+V.

### Getting your words right

- Vocabulary profiles sent to the API as `keywords`, with inheritance between profiles.
- Post-transcription correction against that same vocabulary: casing, near misses, and compound
  terms the model split in two ("fast API" to FastAPI, "red is" to Redis).
- Learned aliases via `tacheles fix`, applied deterministically thereafter.
- A shipped set of corrections for manglings no vocabulary hint fixes ("P and PM" for
  pnpm, "Griffana" for Grafana, "cloud code" for Claude Code). Your own override them.
- Corrections are tiered. A word hunspell recognises in any of your declared languages is never
  rewritten unattended; it is suggested for `tacheles review` instead.
- Multilingual dictation, mixed within a sentence, each language kept in its own script.

### Around the edges

- A GNOME Shell extension showing recording, transcribing and ready in the top bar, with a
  transcript history you can copy from and a profile picker.
- Idempotent GNOME hotkey installation that appends to your existing shortcuts and moves
  `switch-input-source` to Shift+Alt, restoring it on uninstall.
- An auto-stop watchdog, five minutes by default, so a forgotten recording cannot run on.
- A silence guard, calibrated to your room by `tacheles calibrate`, so a muted microphone costs
  nothing.
- `tacheles doctor`, which explains anything that will not work and why.
- API key from the GNOME keyring, any secret manager via `api_key_command`, or a `0600` file.
