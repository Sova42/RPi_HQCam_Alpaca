#!/bin/bash
# Nastaví heslo webového nastavení (/setup) nainstalované služby rpihq-alpaca.
#   sudo /opt/rpihq-alpaca/system/set-password.sh           # zeptá se na heslo (2×, bez výpisu)
#   echo 'heslo' | sudo /opt/rpihq-alpaca/system/set-password.sh   # neinteraktivně
# Heslo (aspoň 8 znaků) se uloží jako hash do /var/lib/rpihq-alpaca/web.toml; služba ho načte bez restartu.
set -euo pipefail
DEST=/opt/rpihq-alpaca
STATE=/var/lib/rpihq-alpaca
CONF=/etc/rpihq-alpaca/config.toml
[ "$(id -u)" = 0 ] || { echo "spusťte přes sudo: sudo $0" >&2; exit 1; }
if [ -t 0 ]; then
  read -r -s -p "Nové heslo (aspoň 8 znaků): " PW; echo
  read -r -s -p "Heslo znovu: " PW2; echo
  [ "$PW" = "$PW2" ] || { echo "hesla se neshodují" >&2; exit 1; }
else
  IFS= read -r PW
fi
[ "${#PW}" -ge 8 ] || { echo "heslo musí mít aspoň 8 znaků" >&2; exit 1; }
cd "$DEST"
printf '%s\n' "$PW" | runuser -u rpihq -- env RPIHQ_STATE_DIR="$STATE" RPIHQ_CONFIG="$CONF" \
  "$DEST/.venv/bin/python" -m server.app --set-password-stdin
echo "Hotovo – přihlašovací jméno je libovolné (např. admin), stránku /setup načtěte znovu."
