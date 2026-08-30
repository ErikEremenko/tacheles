# Binding hotkeys outside GNOME

`tacheles install-hotkeys` only automates GNOME. Everywhere else, bind these commands
yourself. Use the absolute path, because a compositor does not run your login shell, so `tacheles`
may not be on its `PATH`:

```
~/.local/share/tacheles/venv/bin/tacheles toggle
~/.local/share/tacheles/venv/bin/tacheles toggle --profile coding
~/.local/share/tacheles/venv/bin/tacheles cancel
```

The same command starts and stops: press once to record, again to transcribe.

## sway / i3

```
set $tacheles ~/.local/share/tacheles/venv/bin/tacheles
bindsym $mod+space exec $tacheles toggle
bindsym $mod+Mod1+c exec $tacheles toggle --profile coding
bindsym $mod+Mod1+Escape exec $tacheles cancel
```

## Hyprland

```
$tacheles = ~/.local/share/tacheles/venv/bin/tacheles
bind = SUPER, SPACE, exec, $tacheles toggle
bind = SUPER ALT, C, exec, $tacheles toggle --profile coding
bind = SUPER ALT, ESCAPE, exec, $tacheles cancel
```

## KDE Plasma 6

System Settings → Keyboard → Shortcuts → Add Command. Or from the CLI:

```bash
kwriteconfig6 --file khotkeysrc --group Data_1 --key Comment "tacheles"
# Easier to do it in the GUI; khotkeys' config format is awkward to script.
```

## Anything else (keyd, input-remapper)

If your environment has no shortcut system, [`keyd`](https://github.com/rvaiya/keyd) can bind at
the evdev layer, which works regardless of compositor:

```ini
[ids]
*

[main]
meta+space = command(~/.local/share/tacheles/venv/bin/tacheles toggle)
```

## Why Super+Space needs freeing on GNOME

GNOME ships `<Super>space` bound to `switch-input-source`. Two actions cannot share an
accelerator, so `install-hotkeys` moves that binding to the Windows-style `Shift+Alt`
(`<Shift>Alt_L`) and records the original in `~/.config/tacheles/hotkey-backup.json`.
`tacheles uninstall-hotkeys` restores it exactly.

Pass `--keep-input-switch` to leave GNOME's binding alone, but then `Super+Space` will not
reach tacheles.

## Hold-to-talk instead of press-twice

GNOME shortcuts only fire on key *press*, so true hold-to-talk is not possible through them.
`tacheles start` and `tacheles stop` are separate commands, so a tool that can bind press
and release independently (`keyd`, a sway `--release` binding) can do it:

```
bindsym $mod+space exec $tacheles start
bindsym --release $mod+space exec $tacheles stop
```
