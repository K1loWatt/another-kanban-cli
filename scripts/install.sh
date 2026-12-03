#!/bin/sh
# Install (or update) akc — another kanban cli — into ~/.local/bin.
#
#   curl -fsSL https://raw.githubusercontent.com/K1loWatt/another-kanban-cli/main/scripts/install.sh | sh
#   ./scripts/install.sh dist/akc-linux-x86_64      # install a locally built binary
#
# Layout:
#   ~/.local/bin/akc       the binary (replaced on every update)
#   ~/.akc/config.json     settings (created by akc, never touched here)
#   ~/.akc/tasks/          your tasks (created by akc, never touched here)
#   ~/.akc/akc.log         the log (created by akc)
#
# AKC_BIN_DIR changes ~/.local/bin; AKC_HOME changes ~/.akc.
set -eu

REPO="K1loWatt/another-kanban-cli"
AKC_HOME="${AKC_HOME:-$HOME/.akc}"
BIN_DIR="${AKC_BIN_DIR:-$HOME/.local/bin}"
BIN="$BIN_DIR/akc"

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
# Atomic replace: a running akc is never left half-written. If $BIN was the
# symlink older versions created, it's replaced by the binary itself.
mv -f "$tmp" "$BIN"
echo "==> Installed $BIN ($("$BIN" --version))"

# Older versions kept the binary in ~/.akc/bin; it's no longer used.
if [ -f "$AKC_HOME/bin/akc" ]; then
    rm -f "$AKC_HOME/bin/akc"
    rmdir "$AKC_HOME/bin" 2>/dev/null || true
    echo "==> Removed the old binary in $AKC_HOME/bin"
fi

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "Add $BIN_DIR to your PATH, e.g.:  echo 'export PATH=\"$BIN_DIR:\$PATH\"' >> ~/.bashrc" ;;
esac
echo "Done. Try: akc -h"
