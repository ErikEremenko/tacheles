- **Documentation that had stopped being true.**
  - `docs/FAQ.md` answered "Is there a macOS or Windows version?" with *"No, and there is no plan
    for one"*, which it had been saying for longer than it was true. Both exist and both are tested
    in CI on every change.
  - `llms.txt` and the GitHub description said **Linux**, which is the summary a model retrieves —
    so a stale platform line there is the most-repeated error the project can have.
  - The README described **three required macOS permissions**. Only Microphone is required; the
    other two each want an administrator password that a managed Mac will not give you, and
    tacheles works without them.
  - `PARITY.md` claimed Linux has `setup` and `run`. It has neither — both are registered only
    where there is a background app, and the Linux installer uses `auth login` and
    `install-hotkeys` instead. That is the fourth error found in that table since it was written,
    this time by testing each command rather than reading its registration.
  - The 0.3.11 changelog told users to run `tacheles config --set-ca-bundle`, which does not exist.
    It is `tacheles network --set-ca`.
- **Every outbound destination is now named.** `SECURITY.md` said the network was used *"only to
  `api.openai.com`"* and `docs/CREDENTIALS.md` offered a `grep` to prove it — a grep that now
  returns `github.com` as well, because the update check exists. Both documents list what each
  request carries, and the FAQ says plainly that GitHub sees the IP address an update check comes
  from, as any web request would.
- **Wording that implied working around an employer.** The justification for using a unix socket
  rather than a loopback port talked about being *"unremarkable to endpoint monitoring"*. The real
  reason needs no such framing: nothing here needs a network, a listening port would be reachable
  by every other process on the machine, and it could collide with whatever else wanted the number.
  The network guide no longer calls a relay *"the usual answer"* to a filtered request; it says to
  check first whether a relay is something you are allowed to use.
- **`docs/LOCAL.md` was wrong about whisper.cpp.** Its `whisper-server` serves `/inference`, not
  `/v1/audio/transcriptions`, so the configuration this page gave could never have worked with it.
  The page now says which servers do implement that endpoint, is marked experimental, and records
  that **`[local] model` is read by a helper nothing calls** and therefore has no effect.
- `docs/LAUNCH.md`, a promotion checklist, is no longer in the public repository.
- The **LICENSE now travels inside the Windows and macOS archives**, so somebody who downloads a
  build and never sees the repository still has the terms it is offered under.
