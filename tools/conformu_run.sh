#!/bin/bash
# ConformU (linux-arm64) against the simulator or the RPi. Run on the development machine (Pi 400).
#   tools/conformu_run.sh alpacaprotocol|conformance <name> [sim|rpi]
#   RPI_HOST=10.43.0.1 tools/conformu_run.sh conformance hotspot rpi     # different RPi address
# sim: starts a local server with the simulator on port 18111 and stops it after the test (by PID, not pkill).
# Output: out/conformu/<name>.log/.json/.out (+ .server.log); ConformU needs an existing HOME.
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
# ConformU limits of 10 s are not enough for a full frame over slow WiFi (~3 MB/s → 8–10 s) → 60 s.
[ -f "$T/cu.settings.json" ] || sed -e 's/"CameraWaitTimeout": 10/"CameraWaitTimeout": 60/' \
  -e 's/"StandardResponseTimeout": 10/"StandardResponseTimeout": 60/' \
  "$CU/conform/conform.settings" > "$T/cu.settings.json"
# CU_SETTINGS=<file>: custom settings for both modes (Zero W: connect ~10 s > default limit 5 s)
[ "$MODE" = conformance ] && [ -f "$T/cu.settings.json" ] && EXTRA="-s $T/cu.settings.json"
[ -n "${CU_SETTINGS:-}" ] && EXTRA="-s $CU_SETTINGS"
cd "$CU"
HOME=$T/home timeout 2400 ./conformu "$MODE" "$URL" -n "$T/$NAME.log" -r "$T/$NAME.json" $EXTRA > "$T/$NAME.out" 2>&1
echo "conformu $MODE $TARGET ($URL) rc=$?"
[ -n "$SP" ] && { kill "$SP"; wait "$SP" 2>/dev/null; }
grep -hE "Found .* errors|Congratulations, no errors" "$T/$NAME.log" | head -1
