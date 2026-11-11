#!/bin/bash
# Build the installation package from HEAD:  tools/make_package.sh [tag]
#   → dist/rpihq-alpaca-<version>-<tag>-<date>-<commit>.tar.gz (+ .zip, SHA256SUMS)
# The package is shared by RPi 4 and Zero (W / 2 W), 32 and 64 bit – Python only, the profile is chosen automatically.
# Contains the runtime code, install.sh, the guide and a pure-Python falcon (wheels/) for the case without PyPI.
set -euo pipefail
trap 'echo "ERROR: $(basename "$0") line $LINENO: $BASH_COMMAND (code $?)" >&2' ERR
ROOT=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
cd "$ROOT"
TAG=${1:-test}
git diff --quiet HEAD -- || { echo "uncommitted changes – the package is built from HEAD, commit first"; exit 1; }
VER=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' server/app.py)
REV=$(git rev-parse --short HEAD)
NAME="rpihq-alpaca-$VER-$TAG-$(git log -1 --format=%cd --date=format:%Y%m%d)-$REV"
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
mkdir -p dist "$WORK/$NAME"
git archive HEAD -- camera server modes profiles system tools/env_check.py install.sh \
  config.example.toml requirements.txt docs/INSTALL.md | tar -x -C "$WORK/$NAME"
cp docs/BALICEK.md "$WORK/$NAME/README.md"
echo "$VER-$TAG $REV" > "$WORK/$NAME/VERSION.txt"
PIPBIN=.venv/bin/pip; [ -x "$PIPBIN" ] || PIPBIN="python3 -m pip"
$PIPBIN download -q -r requirements.txt --no-deps --only-binary=:all: --platform any \
  --python-version 3.13 --implementation py --abi none -d "$WORK/$NAME/wheels"
chmod 755 "$WORK/$NAME/install.sh" "$WORK/$NAME"/system/*.sh "$WORK/$NAME"/system/network/*.sh
rm -f "dist/$NAME.tar.gz" "dist/$NAME.zip"
tar -C "$WORK" --owner=0 --group=0 --numeric-owner -czf "dist/$NAME.tar.gz" "$NAME"
(cd "$WORK" && zip -q -r "$ROOT/dist/$NAME.zip" "$NAME") 2>/dev/null || echo "(no zip – tar.gz only)"
(cd dist && sha256sum "$NAME".* > "$NAME.SHA256SUMS")
ls -l dist/"$NAME".*
