#!/usr/bin/env bash
# tacheles installer. One entry point for both platforms, because the README and llms.txt have
# always pointed Linux users at `./install.sh` and the macOS instructions point a `curl | bash`
# one-liner at the same file.
#
#   Linux from a clone:  ./install.sh    (private virtualenv + GNOME shortcuts)
#   macOS and Linux:     curl -fsSL .../install.sh | bash  (self-contained build)
#
# Neither needs administrator rights.
set -euo pipefail

# TACHELES_INSTALL_DRY_RUN=1 makes each branch say which one it is and stop before touching
# anything. tests/test_install.py uses it to prove both branches are still reachable: this file
# once lost its entire Linux half to a careless overwrite, and nothing noticed.
dry_run() { [ "${TACHELES_INSTALL_DRY_RUN:-}" = "1" ]; }

system="$(uname -s)"
if [[ "$system" == Darwin || ( "$system" == Linux && -z "${BASH_SOURCE[0]:-}" ) ]]; then
  if [[ "$system" == Darwin ]] && dry_run; then
    echo "would install: macOS binary"
    exit 0
  fi
  repo="ErikEremenko/tacheles"
  bin="$HOME/.local/bin"
  app="${XDG_DATA_HOME:-$HOME/.local/share}/tacheles/app"
  exe="$bin/tacheles"

  say() { printf '%s\n' "$*"; }
  die() { printf 'tacheles: %s\n' "$*" >&2; exit 1; }

  machine="$(uname -m)"
  case "$system:$machine" in
    Darwin:arm64) asset="tacheles-macos-arm64.tar.gz" ;;
    Darwin:x86_64) die "there is no Intel build. Install without one:
    uv tool install git+https://github.com/ErikEremenko/tacheles
  (or pipx install, with Python 3.11+)" ;;
    Linux:x86_64|Linux:aarch64) asset="tacheles-linux-$machine.tar.gz" ;;
    *) die "unsupported architecture $machine on $system" ;;
  esac
  dry_run && { echo "would install: Linux binary ($asset)"; exit 0; }

  say "Installing tacheles ($asset)"

  if [[ "$system" == Darwin ]]; then
    # A running copy keeps the file busy; stop it so it can be replaced. Setup starts it again.
    pkill -x tacheles 2>/dev/null || true
    sleep 0.5
  fi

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
      [[ "$system" == Darwin ]] || die "could not download $asset from $base"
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

  if [[ "$system" == Linux ]]; then
    case ":$PATH:" in
      *":$bin:"*) ;;
      *) say "  $bin is not on your PATH — add it to your shell profile" ;;
    esac
    exit 0
  fi

  # Whether macOS will block this depends on how it arrived, so the installer checks instead of
  # guessing. The quarantine flag is attached by the application that downloads a file, and the
  # Unix networking tools are not among them: a `curl | bash` install carries no flag and
  # Gatekeeper never prompts. A browser download expanded by double-clicking does carry it, on
  # every file inside. Telling everyone to expect a prompt sent the curl users hunting through
  # System Settings for a button that was not there.
  #
  # The flag is never cleared for you either way. Clearing it on a user's behalf is the kind of
  # thing security software watches for, and on a managed machine the right answer is often not to
  # allow the binary at all.
  flagged=0
  if command -v xattr >/dev/null 2>&1; then
    flagged=$(find "$app" -type f -print0 2>/dev/null \
      | xargs -0 -n 50 xattr -p com.apple.quarantine 2>/dev/null \
      | grep -c . || true)
  fi

  say ""
  if [ "${flagged:-0}" -gt 0 ]; then
    say "  macOS has quarantined this download ($flagged file(s)), and the binary is not signed"
    say "  or notarised, so it will be blocked the first time. To allow it, open System Settings >"
    say "  Privacy & Security and choose Open Anyway. To check it before you do:"
    say "    shasum -a 256 $app/tacheles"
    if [ "${flagged:-0}" -gt 1 ]; then
      say ""
      say "  Open Anyway covers the one file you launched. The bundled libraries are quarantined"
      say "  too, so you may be asked again as they load. To clear the whole folder in one go:"
      say "    xattr -dr com.apple.quarantine $app"
      say "  That is your call to make: it drops macOS's record that these files came from the"
      say "  internet, for every file in that folder, and it is a command worth understanding"
      say "  before running. On a managed work machine, prefer the no-binary route in the README."
    fi
    say ""
    say "  Once macOS lets it run:  tacheles setup"
    say ""
  else
    # Nothing to allow: an arm64 binary still has to carry at least an ad-hoc signature to run at
    # all, but PyInstaller applies one when it builds, so this starts without a prompt.
    say "  Not signed or notarised, but nothing has quarantined it, so macOS will not prompt."
    say "  To check what you just installed:"
    say "    shasum -a 256 $app/tacheles"
    say "  On a work machine, consider the no-binary route in the README instead."
  fi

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
    if [ "${flagged:-0}" -gt 0 ]; then
      say "Setup did not finish, which is expected while macOS is still blocking the binary."
      say "Allow it as above, then run:  tacheles setup"
    else
      say "Setup did not finish. Run it again any time with:  tacheles setup"
    fi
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
