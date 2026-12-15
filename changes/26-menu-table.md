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
