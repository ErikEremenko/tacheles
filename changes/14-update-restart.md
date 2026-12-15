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
