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
