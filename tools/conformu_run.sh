#!/bin/bash
# ConformU (linux-arm64) proti simulátoru nebo RPi. Spouští se na vývojovém stroji (Pi 400).
#   tools/conformu_run.sh alpacaprotocol|conformance <jméno> [sim|rpi]
#   RPI_HOST=10.43.0.1 tools/conformu_run.sh conformance hotspot rpi     # jiná adresa RPi
# sim: spustí lokálně server se simulátorem na portu 18111 a po testu ho ukončí (přes PID, ne pkill).
# Výstup: out/conformu/<jméno>.log/.json/.out (+ .server.log); ConformU potřebuje existující HOME.
set -u
MODE=$1; NAME=$2; TARGET=${3:-sim}
REPO=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
CU=${CONFORMU_DIR:-$REPO/../conformu-4.5.3}
T=$REPO/out/conformu; mkdir -p "$T/home" "$T/srvhome"
SP=""
if [ "$TARGET" = sim ]; then
  cd "$REPO"
  HOME=$T/srvhome .venv/bin/python -m server.app --backend sim --port 18111 --no-discovery --log-level DEBUG \
    > "$T/$NAME.server.log" 2>&1 < /dev/null &
  SP=$!; sleep 2; URL=http://127.0.0.1:18111/api/v1/camera/0
else
  URL=http://${RPI_HOST:-$(getent hosts Pi4-HQCam.local | awk '{print $1}')}:11111/api/v1/camera/0
fi
EXTRA=""
# Limity ConformU 10 s nestačí na plný snímek přes pomalou WiFi (~3 MB/s → 8–10 s) → 60 s.
[ -f "$T/cu.settings.json" ] || sed -e 's/"CameraWaitTimeout": 10/"CameraWaitTimeout": 60/' \
  -e 's/"StandardResponseTimeout": 10/"StandardResponseTimeout": 60/' \
  "$CU/conform/conform.settings" > "$T/cu.settings.json"
# CU_SETTINGS=<soubor>: vlastní nastavení pro oba režimy (Zero W: připojení ~10 s > výchozí limit 5 s)
[ "$MODE" = conformance ] && [ -f "$T/cu.settings.json" ] && EXTRA="-s $T/cu.settings.json"
[ -n "${CU_SETTINGS:-}" ] && EXTRA="-s $CU_SETTINGS"
cd "$CU"
HOME=$T/home timeout 2400 ./conformu "$MODE" "$URL" -n "$T/$NAME.log" -r "$T/$NAME.json" $EXTRA > "$T/$NAME.out" 2>&1
echo "conformu $MODE $TARGET ($URL) rc=$?"
[ -n "$SP" ] && { kill "$SP"; wait "$SP" 2>/dev/null; }
grep -hE "Found .* errors|Congratulations, no errors" "$T/$NAME.log" | head -1
