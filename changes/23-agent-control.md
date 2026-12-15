- **`tacheles toggle`, `start`, `stop` and `cancel` now work on Windows and macOS.** They used to
  refuse: the recording lives inside the one `tacheles run` process that owns the keyboard hook,
  the microphone and the icon, and a second process had no way to reach it. That made four
  commands platform-specific for a reason no user has any interest in — a script, a Stream Deck
  button or an `ssh` one-liner that worked on Linux failed on the other two. They now forward the
  instruction to the running app and print what it says, transcript included, exactly as on Linux.
- **Local transports only**: a unix socket on macOS, a named pipe on Windows. Deliberately not a
  loopback TCP port — a dictation tool listening on a socket is the shape endpoint monitoring looks
  for, and on a work machine being unremarkable is worth more than being simple.
- **Authenticated with a token** read from a file only the user can read, compared with
  `compare_digest`. A named pipe is reachable by other accounts on a machine unless its ACL says
  otherwise, and the answer to "could another user on this laptop start a recording" should be no
  rather than probably not.
- **Four verbs and nothing else.** No instruction can name a file, a command or a path; the agent
  runs exactly what a hotkey press runs, auto-stop included, so a recording started this way is not
  a second-class recording.
