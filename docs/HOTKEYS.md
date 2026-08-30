# Binding hotkeys outside GNOME

`dictospeak install-hotkeys` only automates GNOME. Everywhere else, bind these commands
yourself. Use the absolute path — a compositor does not run your login shell, so `dictospeak`
may not be on its `PATH`:

```
~/.local/share/dictospeak/venv/bin/dictospeak toggle
~/.local/share/dictospeak/venv/bin/dictospeak toggle --profile coding
~/.local/share/dictospeak/venv/bin/dictospeak cancel
```

The same command starts and stops — press once to record, again to transcribe.

## sway / i3

```
set $dictospeak ~/.local/share/dictospeak/venv/bin/dictospeak
bindsym $mod+space exec $dictospeak toggle
bindsym $mod+Mod1+c exec $dictospeak toggle --profile coding
bindsym $mod+Mod1+Escape exec $dictospeak cancel
```

## Hyprland

```
$dictospeak = ~/.local/share/dictospeak/venv/bin/dictospeak
bind = SUPER, SPACE, exec, $dictospeak toggle
bind = SUPER ALT, C, exec, $dictospeak toggle --profile coding
bind = SUPER ALT, ESCAPE, exec, $dictospeak cancel
```

## KDE Plasma 6

System Settings → Keyboard → Shortcuts → Add Command. Or from the CLI:

```bash
kwriteconfig6 --file khotkeysrc --group Data_1 --key Comment "dictospeak"
# Easier to do it in the GUI; khotkeys' config format is awkward to script.
```

## Anything else (keyd, input-remapper)

If your environment has no shortcut system, [`keyd`](https://github.com/rvaiya/keyd) can bind at
the evdev layer, which works regardless of compositor:

```ini
[ids]
*

[main]
meta+space = command(~/.local/share/dictospeak/venv/bin/dictospeak toggle)
```

## Why Super+Space needs freeing on GNOME

GNOME ships `<Super>space` bound to `switch-input-source`. Two actions cannot share an
accelerator, so `install-hotkeys` moves that binding to the Windows-style `Shift+Alt`
(`<Shift>Alt_L`) and records the original in `~/.config/dictospeak/hotkey-backup.json`.
`dictospeak uninstall-hotkeys` restores it exactly.

Pass `--keep-input-switch` to leave GNOME's binding alone — but then `Super+Space` will not
reach dictospeak.

## Hold-to-talk instead of press-twice

GNOME shortcuts only fire on key *press*, so true hold-to-talk is not possible through them.
`dictospeak start` and `dictospeak stop` are separate commands, so a tool that can bind press
and release independently (`keyd`, a sway `--release` binding) can do it:

```
bindsym $mod+space exec $dictospeak start
bindsym --release $mod+space exec $dictospeak stop
```
