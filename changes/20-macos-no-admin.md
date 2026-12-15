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
