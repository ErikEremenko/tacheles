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
