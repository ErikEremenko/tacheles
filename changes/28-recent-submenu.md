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
