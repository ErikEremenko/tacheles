#!/usr/bin/env bash
# tacheles installer. One entry point for both platforms, because the README and llms.txt have
# always pointed Linux users at `./install.sh` and the macOS instructions point a `curl | bash`
# one-liner at the same file.
#
#   Linux:  ./install.sh                 (from a clone: private virtualenv + GNOME shortcuts)
#   macOS:  curl -fsSL .../install.sh | bash   (a self-contained binary into ~/.local/bin)
#
# Neither needs administrator rights.
set -euo pipefail

# TACHELES_INSTALL_DRY_RUN=1 makes each branch say which one it is and stop before touching
# anything. tests/test_install.py uses it to prove both branches are still reachable: this file
# once lost its entire Linux half to a careless overwrite, and nothing noticed.
dry_run() { [ "${TACHELES_INSTALL_DRY_RUN:-}" = "1" ]; }

if [ "$(uname -s)" = "Darwin" ]; then
  dry_run && { echo "would install: macOS binary"; exit 0; }
  repo="ErikEremenko/tacheles"
  bin="$HOME/.local/bin"
  app="${XDG_DATA_HOME:-$HOME/.local/share}/tacheles/app"
  exe="$bin/tacheles"

  say() { printf '%s\n' "$*"; }
  die() { printf 'tacheles: %s\n' "$*" >&2; exit 1; }

  case "$(uname -m)" in
    arm64) asset="tacheles-macos-arm64.tar.gz" ;;
    x86_64) die "there is no Intel build. Install without one:
    uv tool install git+https://github.com/ErikEremenko/tacheles
  (or pipx install, with Python 3.11+)" ;;
    *) die "unsupported architecture $(uname -m)" ;;
  esac

  say "Installing tacheles ($asset)"

  # A running copy keeps the file busy; stop it so it can be replaced. Setup starts it again.
  pkill -x tacheles 2>/dev/null || true
  sleep 0.5

  base="https://github.com/$repo/releases/latest/download"
  tarball="" single=""
  if [[ -n "${TACHELES_TGZ:-}" ]]; then
    tarball="$(mktemp -t tacheles.XXXXXX)"
    cp -f "$TACHELES_TGZ" "$tarball"
    say "  using $TACHELES_TGZ"
  elif [[ -n "${TACHELES_BIN:-}" ]]; then
    single="$TACHELES_BIN"
    say "  using $TACHELES_BIN"
  else
    # The tarball is what releases carry from 0.3.2 onwards. Older ones have a single binary, and
    # this script is fetched from main rather than from the tag, so it has to cope with a release
    # that predates it — otherwise the one-liner breaks for everybody between the build change
    # landing and the next tag.
    tarball="$(mktemp -t tacheles.XXXXXX)"
    if ! curl -fsSL "$base/$asset" -o "$tarball" 2>/dev/null; then
      rm -f "$tarball"
      tarball=""
      single="$(mktemp -t tacheles.XXXXXX)"
      curl -fsSL "$base/tacheles-macos-arm64" -o "$single" 2>/dev/null || die "could not download either $asset or tacheles-macos-arm64 from $base
    Download one from a build and set TACHELES_TGZ or TACHELES_BIN, see the top of this script."
      say "  this release predates the folder layout; installing its single binary"
    fi
  fi

  # Unpacked into place rather than unpacking itself into a temporary directory at every launch.
  rm -rf "${app:?}"
  mkdir -p "$app" "$bin"
  if [[ -n "$tarball" ]]; then
    staging="$(mktemp -d -t tacheles-install.XXXXXX)"
    tar -xzf "$tarball" -C "$staging"
    rm -f "$tarball"
    cp -Rf "$staging"/. "$app/"
    rm -rf "$staging"
  else
    cp -f "$single" "$app/tacheles"
    [[ "$single" == "${TACHELES_BIN:-}" ]] || rm -f "$single"
  fi
  chmod +x "$app/tacheles" 2>/dev/null || true
  [[ -x "$app/tacheles" ]] || die "the download did not contain a tacheles binary"
  ln -sf "$app/tacheles" "$exe"
  say "  installed $app, linked $exe"

  # The quarantine flag is deliberately left in place. This binary is not signed or notarised, so
  # Gatekeeper will refuse it the first time and offer to let you allow it in System Settings.
  # That prompt is correct and it is yours to answer; clearing the flag on your behalf is the kind
  # of thing security software watches for, and on a managed machine the right answer is often not
  # to allow it at all.
  say ""
  say "  Not signed or notarised, so macOS will block it the first time. To allow it, open"
  say "  System Settings > Privacy & Security and choose Open Anyway. To check it first:"
  say "    shasum -a 256 $app/tacheles"
  say "  On a work machine, consider the no-binary route in the README instead."

  if ! printf '%s' ":$PATH:" | grep -q ":$bin:"; then
    for profile in "$HOME/.zshrc" "$HOME/.bash_profile"; do
      [[ -e "$profile" || "$profile" == "$HOME/.zshrc" ]] || continue
      if ! grep -qs 'tacheles installer' "$profile"; then
        printf '\n# added by the tacheles installer\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$profile"
        say "  added $bin to your PATH in $profile (for new terminals)"
      fi
    done
    export PATH="$bin:$PATH"
  fi

  say ""
  "$exe" setup || {
    say ""
    say "Setup did not finish. Run it again any time with: tacheles setup"
  }
  exit 0
fi

# ---------------------------------------------------------------------------- Linux, from here

dry_run && { echo "would install: Linux virtualenv"; exit 0; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}/tacheles"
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
ok "tacheles $("$VENV/bin/tacheles" --version | awk '{print $2}') installed"

mkdir -p "$BIN"
ln -sf "$VENV/bin/tacheles" "$BIN/tacheles"
ok "linked $BIN/tacheles"
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) warn "$BIN is not on your PATH — add it to your shell profile" ;;
esac

say "API key"
if "$VENV/bin/tacheles" auth status >/dev/null 2>&1; then
  ok "already configured"
else
  echo "  Get one at https://platform.openai.com/api-keys (API billing is separate"
  echo "  from a ChatGPT subscription)."
  read -rp "  Store a key now? [Y/n] " a
  [[ "${a,,}" != n* ]] && "$VENV/bin/tacheles" auth login || warn "skipped — run 'tacheles auth login' later"
fi

say "Keyboard shortcuts"
if [[ "${XDG_CURRENT_DESKTOP:-}" == *GNOME* ]]; then
  echo "  Super+Space dictates. GNOME currently uses that for switching input source,"
  echo "  so it will be moved to Shift+Alt (restored on uninstall)."
  read -rp "  Install shortcuts? [Y/n] " a
  [[ "${a,,}" != n* ]] && "$VENV/bin/tacheles" install-hotkeys \
    || warn "skipped — run 'tacheles install-hotkeys' later"
else
  warn "not GNOME — bind the commands yourself, see docs/HOTKEYS.md"
fi

echo
"$VENV/bin/tacheles" doctor || true
