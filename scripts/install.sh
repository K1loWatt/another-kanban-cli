#!/bin/sh
# Install (or update) akc — another kanban cli — into ~/.akc.
#
#   curl -fsSL https://raw.githubusercontent.com/K1loWatt/another-kanban-cli/main/scripts/install.sh | sh
#   ./scripts/install.sh dist/akc-linux-x86_64      # install a locally built binary
#
# Layout:
#   ~/.akc/bin/akc         the binary (replaced on every update)
#   ~/.akc/config.json     settings (created by akc, never touched here)
#   ~/.akc/tasks/          your tasks (created by akc, never touched here)
#   ~/.local/bin/akc       symlink to ~/.akc/bin/akc, so it's on your PATH
#
# AKC_HOME changes ~/.akc; AKC_LINK_DIR changes ~/.local/bin.
set -eu

REPO="K1loWatt/another-kanban-cli"
AKC_HOME="${AKC_HOME:-$HOME/.akc}"
BIN_DIR="$AKC_HOME/bin"
BIN="$BIN_DIR/akc"
LINK_DIR="${AKC_LINK_DIR:-$HOME/.local/bin}"
LINK="$LINK_DIR/akc"

mkdir -p "$BIN_DIR"
tmp="$BIN_DIR/.akc.new"
trap 'rm -f "$tmp"' EXIT

if [ $# -ge 1 ]; then
    [ -f "$1" ] || { echo "No such file: $1" >&2; exit 1; }
    echo "==> Installing local binary $1"
    cp "$1" "$tmp"
else
    case "$(uname -s)-$(uname -m)" in
        Linux-x86_64|Linux-amd64) asset="akc-linux-x86_64" ;;
        *) echo "No prebuilt binary for $(uname -s) $(uname -m). Build one with ./build.sh" >&2; exit 1 ;;
    esac
    command -v curl >/dev/null 2>&1 || { echo "curl is required" >&2; exit 1; }
    url="https://github.com/$REPO/releases/latest/download/$asset"
    echo "==> Downloading $url"
    curl -fL --progress-bar -o "$tmp" "$url"
fi

chmod 755 "$tmp"
mv -f "$tmp" "$BIN"   # atomic replace: a running akc is never left half-written
echo "==> Installed $BIN ($("$BIN" --version))"

mkdir -p "$LINK_DIR"
if [ -L "$LINK" ] || [ ! -e "$LINK" ]; then
    ln -sf "$BIN" "$LINK"
    echo "==> Linked $LINK -> $BIN"
else
    echo "!! $LINK exists and is not a symlink; left it alone. Run $BIN directly," >&2
    echo "   or remove $LINK and run this again." >&2
fi

case ":$PATH:" in
    *":$LINK_DIR:"*) ;;
    *) echo "Add $LINK_DIR to your PATH, e.g.:  echo 'export PATH=\"$LINK_DIR:\$PATH\"' >> ~/.bashrc" ;;
esac
echo "Done. Try: akc -h"
