#!/usr/bin/env bash
# Build a standalone single-file binary of akc with PyInstaller.
#
#   ./build.sh            -> dist/akc-<os>-<arch>
#
# Uses its own virtualenv (build/venv) so it doesn't touch .venv. The binary
# needs no Python on the target machine.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

PYTHON="${PYTHON:-python3}"
VENV="build/venv"

os="$(uname -s | tr '[:upper:]' '[:lower:]')"
case "$os" in
    linux) os="linux" ;;
    darwin) os="darwin" ;;
    msys*|mingw*|cygwin*) os="windows" ;;
esac
arch="$(uname -m)"
case "$arch" in
    x86_64|amd64) arch="x86_64" ;;
    aarch64|arm64) arch="arm64" ;;
esac
name="akc-${os}-${arch}"
[ "$os" = "windows" ] && name="${name}.exe"

echo "==> Build environment ($VENV)"
if [ ! -x "$VENV/bin/python" ]; then
    "$PYTHON" -m venv "$VENV"
fi
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet "pyinstaller>=6.10" .

echo "==> PyInstaller -> dist/$name"
"$VENV/bin/pyinstaller" \
    --name "$name" \
    --onefile \
    --noconfirm \
    --clean \
    --paths src \
    --distpath dist \
    --workpath build/pyinstaller \
    --specpath build \
    scripts/run_akc.py

echo "==> Smoke test"
"dist/$name" --version

echo
echo "Binary: dist/$name"
echo "Install it into ~/.akc with: ./scripts/install.sh dist/$name"
