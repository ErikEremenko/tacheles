#!/bin/bash
# tacheles installer for macOS. Per user: no administrator rights, nothing outside your home.
#
#   curl -fsSL https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.sh | bash
#
# It downloads the latest release's tacheles binary for this Mac's architecture into
# ~/.local/bin, clears the quarantine flag the download carries, puts ~/.local/bin on your PATH
# if it is not there already, and runs `tacheles setup`, which asks for your OpenAI API key once,
# registers a login item and starts it. Run it again to update; your settings are kept.
#
# To install a binary you already have (a build from a pull request), point TACHELES_BIN at it:
#
#   TACHELES_BIN=~/Downloads/tacheles bash -c "$(curl -fsSL .../install.sh)"

set -euo pipefail

repo="ErikEremenko/tacheles"
dir="$HOME/.local/bin"
exe="$dir/tacheles"

say() { printf '%s\n' "$*"; }
die() { printf 'tacheles: %s\n' "$*" >&2; exit 1; }

[[ "$(uname -s)" == "Darwin" ]] || die "this installer is for macOS; on Linux use pipx install tacheles"

case "$(uname -m)" in
  arm64) asset="tacheles-macos-arm64" ;;
  x86_64) asset="tacheles-macos-x86_64" ;;
  *) die "unsupported architecture $(uname -m)" ;;
esac

say "Installing tacheles ($asset)"
mkdir -p "$dir"

# A running copy keeps the file busy; stop it so it can be replaced. Setup starts it again.
pkill -x tacheles 2>/dev/null || true
sleep 0.5

new="$exe.new"
if [[ -n "${TACHELES_BIN:-}" ]]; then
  cp -f "$TACHELES_BIN" "$new"
  say "  using $TACHELES_BIN"
else
  url="https://github.com/$repo/releases/latest/download/$asset"
  curl -fsSL "$url" -o "$new" || die "could not download $url
  If no release has $asset yet, download one from a build and set TACHELES_BIN, see the top of this script."
fi

# A downloaded file carries a "came from the internet" mark, and Gatekeeper refuses to open an
# unsigned one at all. Clearing that mark is said out loud rather than done quietly: it is the
# one macOS check this installer skips, and on a managed machine it is a thing worth knowing
# you have done. Nothing else about the binary is changed, and you can check it yourself with
# `shasum -a 256` against the release.
say "  clearing the download's quarantine flag (the binary is not notarised)"
xattr -d com.apple.quarantine "$new" 2>/dev/null || true
chmod +x "$new"
mv -f "$new" "$exe"
say "  installed $exe"

if ! printf '%s' ":$PATH:" | grep -q ":$dir:"; then
  for profile in "$HOME/.zshrc" "$HOME/.bash_profile"; do
    [[ -e "$profile" || "$profile" == "$HOME/.zshrc" ]] || continue
    if ! grep -qs 'tacheles installer' "$profile"; then
      printf '\n# added by the tacheles installer\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$profile"
      say "  added $dir to your PATH in $profile (for new terminals)"
    fi
  done
  export PATH="$dir:$PATH"
fi

say ""
"$exe" setup || {
  say ""
  say "Setup did not finish. Run it again any time with: tacheles setup"
}
