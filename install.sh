#!/bin/bash
# rpihq-alpaca – installation as a systemd service. Run on the RPi from the repository root or from anywhere:
#   sudo ~/rpihq-alpaca/install.sh [--with-network] [--no-pip] [--uninstall]
#
#  1. packages (python3-picamera2, python3-numpy, python3-venv), on Zero without recommends
#  2. system user rpihq (groups video, render)
#  3. code to /opt/rpihq-alpaca (git archive HEAD, otherwise a copy without .venv/out), venv + falcon
#     (pip; fallback: bundled wheels/, then apt python3-falcon)
#  4. /etc/rpihq-alpaca/config.toml (from the example, an existing one is not changed) and a persistent UUID
#     (takes over the UUID of the development instance so clients need not add the device again)
#  5. service rpihq-alpaca.service (restart, watchdog), journal limits
#  6. --with-network: system/install-f5.sh (hotspot, power-save, time, polkit for user rpihq)
# Idempotent – running it again = update (configuration and state are kept).
set -euo pipefail
trap 'echo "ERROR: $(basename "$0") line $LINENO: $BASH_COMMAND (code $?)" >&2' ERR
case " $* " in *" -h "*|*" --help "*) sed -n '2,15p' "$0"; exit 0 ;; esac
[ "$(id -u)" = 0 ] || { echo "run with sudo: sudo $0 $*"; exit 1; }
SRC=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
DEST=/opt/rpihq-alpaca
ETC=/etc/rpihq-alpaca
SVC=rpihq-alpaca
NET=0; PIP=1
for a in "$@"; do
  case "$a" in
    --with-network) NET=1 ;;
    --no-pip) PIP=0 ;;
    --uninstall)
      systemctl disable --now $SVC 2>/dev/null || true
      rm -f /etc/systemd/system/$SVC.service /etc/systemd/journald.conf.d/rpihq.conf
      systemctl daemon-reload
      rm -rf "$DEST"
      echo "uninstalled (kept: $ETC, /var/lib/rpihq-alpaca, user rpihq)"; exit 0 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "unknown option $a – usage: sudo $0 [--with-network] [--no-pip] [--uninstall]"; exit 1 ;;
  esac
done
MODEL=$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo "?")
echo "== board: $MODEL, source: $SRC"

echo "== 1. packages"
NOREC=""; case "$MODEL" in *Zero*) NOREC="--no-install-recommends" ;; esac
PKGS="python3-picamera2 python3-numpy python3-venv"
if dpkg -s $PKGS >/dev/null 2>&1; then
  echo "   already installed"
else
  # clean system: package lists may be missing or outdated; on Zero the installation takes even 10–20 min
  echo "   apt-get update + install $PKGS (needs internet, may take several minutes)"
  apt-get update -q >/dev/null || echo "   WARNING: apt-get update failed (internet? time?) – trying the installation anyway"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q $NOREC $PKGS >/dev/null
  echo "   ok"
fi

echo "== 2. user rpihq"
if ! id rpihq >/dev/null 2>&1; then
  useradd --system --home-dir /var/lib/rpihq-alpaca --no-create-home --shell /usr/sbin/nologin rpihq
fi
usermod -a -G video,render rpihq
id rpihq

echo "== 3. code and venv → $DEST"
systemctl stop $SVC 2>/dev/null || true
install -d "$DEST"
if git -C "$SRC" rev-parse --git-dir >/dev/null 2>&1; then
  REV=$(git -C "$SRC" describe --always --dirty 2>/dev/null || echo "?")
  find "$DEST" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
  git -C "$SRC" archive HEAD | tar -x -C "$DEST"
  # uncommitted changes are not installed – warn
  git -C "$SRC" diff --quiet HEAD -- || echo "   WARNING: $SRC has uncommitted changes – installing HEAD"
elif [ "$SRC" = "$DEST" ]; then
  REV=$(cat "$DEST/VERSION.txt" 2>/dev/null || echo "copy")
else
  # installation package (tar.gz) or a plain copy – VERSION.txt carries the version
  REV=$(cat "$SRC/VERSION.txt" 2>/dev/null || echo "copy")
  find "$DEST" -mindepth 1 -maxdepth 1 ! -name .venv ! -name out -exec rm -rf {} +
  (cd "$SRC" && tar --exclude=.venv --exclude=out --exclude=.git --exclude=__pycache__ -cf - .) | tar -x --no-same-owner -C "$DEST"
fi
echo "$REV" > "$DEST/VERSION.txt"
[ -x "$DEST/.venv/bin/python" ] || python3 -m venv --system-site-packages "$DEST/.venv"
if [ "$PIP" = 1 ] && "$DEST/.venv/bin/pip" install -q -r "$DEST/requirements.txt"; then
  echo "   falcon from pip ($(grep -i falcon "$DEST/requirements.txt"))"
elif [ "$PIP" = 1 ] && ls "$DEST"/wheels/falcon-*.whl >/dev/null 2>&1 && \
     "$DEST/.venv/bin/pip" install -q --no-index --find-links "$DEST/wheels" -r "$DEST/requirements.txt"; then
  echo "   falcon from the bundled wheels/ package (no internet)"
elif "$DEST/.venv/bin/python" -c "import falcon" 2>/dev/null; then
  echo "   falcon already installed"
else
  echo "   pip unavailable → apt python3-falcon"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-falcon >/dev/null
fi
"$DEST/.venv/bin/python" -c "import falcon, numpy, picamera2; print('   falcon', falcon.__version__, '| numpy', numpy.__version__)"
chown -R root:root "$DEST"; chmod -R go-w "$DEST"
install -d -m 755 "$DEST/out"; chown rpihq:rpihq "$DEST/out"

echo "== 4. configuration $ETC"
install -d -m 755 "$ETC"
[ -f "$ETC/config.toml" ] || install -m 644 "$DEST/config.example.toml" "$ETC/config.toml"
if [ ! -s "$ETC/uuid" ]; then
  DEV_UUID=""
  [ -n "${SUDO_USER:-}" ] && DEV_UUID=$(cat "$(getent passwd "$SUDO_USER" | cut -d: -f6)/.config/rpihq-alpaca/uuid" 2>/dev/null || true)
  echo "${DEV_UUID:-$(cat /proc/sys/kernel/random/uuid)}" > "$ETC/uuid"
fi
chmod 644 "$ETC/uuid"
echo "   UUID $(cat "$ETC/uuid")"

echo "== 5. service"
install -m 644 "$DEST/system/rpihq-alpaca.service" /etc/systemd/system/$SVC.service
install -d /etc/systemd/journald.conf.d
install -m 644 "$DEST/system/journald-rpihq.conf" /etc/systemd/journald.conf.d/rpihq.conf
systemctl restart systemd-journald
systemctl daemon-reload
if pgrep -u "${SUDO_USER:-nobody}" -f "server\.app" >/dev/null 2>&1; then
  echo "   WARNING: a manually started server is running ($SUDO_USER) – it holds port 11111 and the camera; stop it"
fi
systemctl enable --now $SVC
sleep 3
systemctl --no-pager --lines=5 status $SVC || true

if [ "$NET" = 1 ]; then
  echo "== 6. network and time"
  RPIHQ_USER=rpihq "$DEST/system/install-f5.sh" || { echo "the network part failed (see ERROR above)"; exit 1; }
fi
IP=$(hostname -I | awk '{print $1}')
echo
echo "Done: http://$(hostname).local:11111/setup  (http://$IP:11111/setup)"
echo "Log: journalctl -u $SVC -f   Restart: sudo systemctl restart $SVC"
echo "Settings password: sudo $DEST/system/set-password.sh"
