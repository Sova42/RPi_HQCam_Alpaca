#!/bin/bash
# rpihq-alpaca – instalace jako služba systemd. Spustit na RPi z kořene repozitáře nebo odkudkoli:
#   sudo ~/rpihq-alpaca/install.sh [--with-network] [--no-pip] [--uninstall]
#
#  1. balíčky (python3-picamera2, python3-numpy, python3-venv), na Zero bez doporučených
#  2. systémový uživatel rpihq (skupiny video, render)
#  3. kód do /opt/rpihq-alpaca (git archive HEAD, jinak kopie bez .venv/out), venv + falcon
#     (pip; záloha: přibalené wheels/, pak apt python3-falcon)
#  4. /etc/rpihq-alpaca/config.toml (z příkladu, existující se nemění) a trvalé UUID
#     (převezme UUID vývojové instance, aby klienti nemuseli zařízení znovu přidávat)
#  5. služba rpihq-alpaca.service (restart, watchdog), omezení journalu
#  6. --with-network: system/install-f5.sh (hotspot, power-save, čas, polkit pro uživatele rpihq)
# Idempotentní – opakované spuštění = aktualizace (konfigurace a stav zůstávají).
set -euo pipefail
trap 'echo "CHYBA: $(basename "$0") řádek $LINENO: $BASH_COMMAND (kód $?)" >&2' ERR
case " $* " in *" -h "*|*" --help "*) sed -n '2,15p' "$0"; exit 0 ;; esac
[ "$(id -u)" = 0 ] || { echo "spusťte přes sudo: sudo $0 $*"; exit 1; }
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
      echo "odinstalováno (ponecháno: $ETC, /var/lib/rpihq-alpaca, uživatel rpihq)"; exit 0 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "neznámá volba $a – použití: sudo $0 [--with-network] [--no-pip] [--uninstall]"; exit 1 ;;
  esac
done
MODEL=$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo "?")
echo "== deska: $MODEL, zdroj: $SRC"

echo "== 1. balíčky"
NOREC=""; case "$MODEL" in *Zero*) NOREC="--no-install-recommends" ;; esac
PKGS="python3-picamera2 python3-numpy python3-venv"
if dpkg -s $PKGS >/dev/null 2>&1; then
  echo "   už nainstalovány"
else
  # čistý systém: seznamy balíčků mohou chybět nebo být zastaralé; na Zero trvá instalace i 10–20 min
  echo "   apt-get update + install $PKGS (potřebuje internet, může trvat několik minut)"
  apt-get update -q >/dev/null || echo "   POZOR: apt-get update selhal (internet? čas?) – zkouším instalaci i tak"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q $NOREC $PKGS >/dev/null
  echo "   ok"
fi

echo "== 2. uživatel rpihq"
if ! id rpihq >/dev/null 2>&1; then
  useradd --system --home-dir /var/lib/rpihq-alpaca --no-create-home --shell /usr/sbin/nologin rpihq
fi
usermod -a -G video,render rpihq
id rpihq

echo "== 3. kód a venv → $DEST"
systemctl stop $SVC 2>/dev/null || true
install -d "$DEST"
if git -C "$SRC" rev-parse --git-dir >/dev/null 2>&1; then
  REV=$(git -C "$SRC" describe --always --dirty 2>/dev/null || echo "?")
  find "$DEST" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
  git -C "$SRC" archive HEAD | tar -x -C "$DEST"
  # necommitnuté změny se neinstalují – upozornit
  git -C "$SRC" diff --quiet HEAD -- || echo "   POZOR: v $SRC jsou necommitnuté změny – instaluje se HEAD"
elif [ "$SRC" = "$DEST" ]; then
  REV=$(cat "$DEST/VERSION.txt" 2>/dev/null || echo "kopie")
else
  # instalační balíček (tar.gz) nebo prostá kopie – verzi nese VERSION.txt
  REV=$(cat "$SRC/VERSION.txt" 2>/dev/null || echo "kopie")
  find "$DEST" -mindepth 1 -maxdepth 1 ! -name .venv ! -name out -exec rm -rf {} +
  (cd "$SRC" && tar --exclude=.venv --exclude=out --exclude=.git --exclude=__pycache__ -cf - .) | tar -x --no-same-owner -C "$DEST"
fi
echo "$REV" > "$DEST/VERSION.txt"
[ -x "$DEST/.venv/bin/python" ] || python3 -m venv --system-site-packages "$DEST/.venv"
if [ "$PIP" = 1 ] && "$DEST/.venv/bin/pip" install -q -r "$DEST/requirements.txt"; then
  echo "   falcon z pip ($(grep -i falcon "$DEST/requirements.txt"))"
elif [ "$PIP" = 1 ] && ls "$DEST"/wheels/falcon-*.whl >/dev/null 2>&1 && \
     "$DEST/.venv/bin/pip" install -q --no-index --find-links "$DEST/wheels" -r "$DEST/requirements.txt"; then
  echo "   falcon z přibaleného balíčku wheels/ (bez internetu)"
elif "$DEST/.venv/bin/python" -c "import falcon" 2>/dev/null; then
  echo "   falcon už nainstalován"
else
  echo "   pip nedostupný → apt python3-falcon"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-falcon >/dev/null
fi
"$DEST/.venv/bin/python" -c "import falcon, numpy, picamera2; print('   falcon', falcon.__version__, '| numpy', numpy.__version__)"
chown -R root:root "$DEST"; chmod -R go-w "$DEST"
install -d -m 755 "$DEST/out"; chown rpihq:rpihq "$DEST/out"

echo "== 4. konfigurace $ETC"
install -d -m 755 "$ETC"
[ -f "$ETC/config.toml" ] || install -m 644 "$DEST/config.example.toml" "$ETC/config.toml"
if [ ! -s "$ETC/uuid" ]; then
  DEV_UUID=""
  [ -n "${SUDO_USER:-}" ] && DEV_UUID=$(cat "$(getent passwd "$SUDO_USER" | cut -d: -f6)/.config/rpihq-alpaca/uuid" 2>/dev/null || true)
  echo "${DEV_UUID:-$(cat /proc/sys/kernel/random/uuid)}" > "$ETC/uuid"
fi
chmod 644 "$ETC/uuid"
echo "   UUID $(cat "$ETC/uuid")"

echo "== 5. služba"
install -m 644 "$DEST/system/rpihq-alpaca.service" /etc/systemd/system/$SVC.service
install -d /etc/systemd/journald.conf.d
install -m 644 "$DEST/system/journald-rpihq.conf" /etc/systemd/journald.conf.d/rpihq.conf
systemctl restart systemd-journald
systemctl daemon-reload
if pgrep -u "${SUDO_USER:-nobody}" -f "server\.app" >/dev/null 2>&1; then
  echo "   POZOR: běží ruční server ($SUDO_USER) – drží port 11111 a kameru; ukončete ho"
fi
systemctl enable --now $SVC
sleep 3
systemctl --no-pager --lines=5 status $SVC || true

if [ "$NET" = 1 ]; then
  echo "== 6. síť a čas"
  RPIHQ_USER=rpihq "$DEST/system/install-f5.sh" || { echo "síťová část selhala (viz CHYBA výše)"; exit 1; }
fi
IP=$(hostname -I | awk '{print $1}')
echo
echo "Hotovo: http://$(hostname).local:11111/setup  (http://$IP:11111/setup)"
echo "Log: journalctl -u $SVC -f   Restart: sudo systemctl restart $SVC"
echo "Heslo nastavení: sudo $DEST/system/set-password.sh"
