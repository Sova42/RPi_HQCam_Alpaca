#!/bin/bash
# Sestaví instalační balíček z HEAD:  tools/make_package.sh [označení]
#   → dist/rpihq-alpaca-<verze>-<označení>-<datum>-<commit>.tar.gz (+ .zip, SHA256SUMS)
# Balíček je společný pro RPi 4 i Zero (W / 2 W), 32 i 64 bit – jen Python, profil se volí sám.
# Obsahuje běhový kód, install.sh, návod a čistě pythonový falcon (wheels/) pro případ bez PyPI.
set -euo pipefail
trap 'echo "CHYBA: $(basename "$0") řádek $LINENO: $BASH_COMMAND (kód $?)" >&2' ERR
ROOT=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
cd "$ROOT"
TAG=${1:-test}
git diff --quiet HEAD -- || { echo "necommitnuté změny – balíček se staví z HEAD, nejdřív commit"; exit 1; }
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
(cd "$WORK" && zip -q -r "$ROOT/dist/$NAME.zip" "$NAME") 2>/dev/null || echo "(zip není – jen tar.gz)"
(cd dist && sha256sum "$NAME".* > "$NAME.SHA256SUMS")
ls -l dist/"$NAME".*
