#!/usr/bin/env bash
# dictospeak installer — creates a private virtualenv, installs the CLI, and offers to
# register the GNOME shortcuts. Safe to re-run; it upgrades in place.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}/dictospeak"
VENV="$PREFIX/venv"
BIN="$HOME/.local/bin"

say()  { printf '\033[1m%s\033[0m\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
die()  { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }

say "Checking prerequisites"
command -v python3 >/dev/null || die "python3 is required"
PYV=$(python3 -c 'import sys;print("%d.%d"%sys.version_info[:2])')
python3 -c 'import sys;raise SystemExit(0 if sys.version_info>=(3,11) else 1)' \
  || die "Python 3.11+ required (found $PYV)"
ok "python $PYV"

MISSING=()
command -v pw-record >/dev/null || command -v parecord >/dev/null \
  || command -v arecord >/dev/null || MISSING+=("pipewire-utils")
command -v wl-copy >/dev/null || command -v xclip >/dev/null || MISSING+=("wl-clipboard")
command -v notify-send >/dev/null || MISSING+=("libnotify")
if [ ${#MISSING[@]} -gt 0 ]; then
  warn "missing: ${MISSING[*]}"
  echo "      install with: sudo dnf install -y ${MISSING[*]}"
  echo
  read -rp "  Install them now with dnf? [y/N] " a
  [[ "${a,,}" == y* ]] && sudo dnf install -y "${MISSING[@]}"
else
  ok "recording, clipboard and notification tools present"
fi

say "Installing into $VENV"
mkdir -p "$PREFIX"
[ -d "$VENV" ] || python3 -m venv "$VENV"
"$VENV/bin/python" -m pip -q install --upgrade pip
"$VENV/bin/python" -m pip -q install -e "$REPO"
ok "dictospeak $("$VENV/bin/dictospeak" --version | awk '{print $2}') installed"

mkdir -p "$BIN"
ln -sf "$VENV/bin/dictospeak" "$BIN/dictospeak"
ok "linked $BIN/dictospeak"
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) warn "$BIN is not on your PATH — add it to your shell profile" ;;
esac

say "API key"
if "$VENV/bin/dictospeak" auth status >/dev/null 2>&1; then
  ok "already configured"
else
  echo "  Get one at https://platform.openai.com/api-keys (API billing is separate"
  echo "  from a ChatGPT subscription)."
  read -rp "  Store a key now? [Y/n] " a
  [[ "${a,,}" != n* ]] && "$VENV/bin/dictospeak" auth login || warn "skipped — run 'dictospeak auth login' later"
fi

say "Keyboard shortcuts"
if [[ "${XDG_CURRENT_DESKTOP:-}" == *GNOME* ]]; then
  echo "  Super+Space dictates. GNOME currently uses that for switching input source,"
  echo "  so it will be moved to Shift+Alt (restored on uninstall)."
  read -rp "  Install shortcuts? [Y/n] " a
  [[ "${a,,}" != n* ]] && "$VENV/bin/dictospeak" install-hotkeys \
    || warn "skipped — run 'dictospeak install-hotkeys' later"
else
  warn "not GNOME — bind the commands yourself, see docs/HOTKEYS.md"
fi

echo
"$VENV/bin/dictospeak" doctor || true
