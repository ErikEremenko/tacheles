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
