#!/bin/bash
# rpihq-alpaca F5: síť a čas. Spustit na RPi:  sudo system/install-f5.sh [--psk HESLO] [--no-fallback]
# Idempotentní – opakované spuštění profil a soubory jen aktualizuje.
#  1. WiFi hotspot "rpihq-hotspot" (SSID RPiHQ-<hostname>, WPA2, 2,4 GHz kanál 6, 10.43.0.1/24 sdílené)
#  2. power-save vypnutý na všech WiFi profilech (nižší latence a vyšší propustnost)
#  3. nouzový hotspot, když známá síť není dostupná (systemd timer)
#  4. timesyncd: pool + hostitel USB gadgetu jako NTP
#  5. polkit: uživatel serveru smí přepínat WiFi profily z /setup
set -euo pipefail
trap 'echo "CHYBA: $(basename "$0") řádek $LINENO: $BASH_COMMAND (kód $?)" >&2' ERR
HERE=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
case " $* " in *" --with-network "*|*" -h "*|*" --help "*) ;; *)
  [ "$(id -u)" = 0 ] || { echo "spusťte přes sudo: sudo $0 $*"; exit 1; } ;; esac
PSK=""; FALLBACK=1
while [ $# -gt 0 ]; do
  case "$1" in
    --psk) PSK="$2"; shift 2 ;;
    --no-fallback) FALLBACK=0; shift ;;
    --with-network)
      echo "Volba --with-network patří hlavnímu instalátoru: sudo $(cd "$HERE/.." && pwd)/install.sh --with-network"
      echo "(ten nainstaluje službu a pak spustí tento skript). Samotná síť: sudo $0 [--psk HESLO] [--no-fallback]"
      exit 1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "neznámá volba $1 – použití: sudo $0 [--psk HESLO] [--no-fallback]"; exit 1 ;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "spusťte přes sudo: sudo $0"; exit 1; }
SSID="RPiHQ-$(hostname)"
if [ -z "$PSK" ]; then
  PSK=$(nmcli -s -g 802-11-wireless-security.psk con show rpihq-hotspot 2>/dev/null || true)
  # pozor: `tr < /dev/urandom | head` pod pipefail tiše ukončí skript (SIGPIPE, kód 141)
  [ -n "$PSK" ] || PSK=$(python3 -c 'import secrets; a="abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"; print("".join(secrets.choice(a) for _ in range(12)))')
fi
[ ${#PSK} -ge 8 ] || { echo "heslo musí mít aspoň 8 znaků"; exit 1; }

echo "== 1. hotspot $SSID"
if ! nmcli -t -f NAME con show | grep -qx rpihq-hotspot; then
  nmcli con add type wifi ifname wlan0 con-name rpihq-hotspot ssid "$SSID" >/dev/null
fi
nmcli con modify rpihq-hotspot 802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
  802-11-wireless.ssid "$SSID" 802-11-wireless.powersave 2 \
  wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.psk "$PSK" \
  ipv4.method shared ipv4.addresses 10.43.0.1/24 ipv6.method disabled \
  connection.autoconnect no

echo "== 2. WiFi power-save vypnut"
nmcli -t -f NAME,TYPE con show | awk -F: '$2=="802-11-wireless"{print $1}' | while read -r c; do
  nmcli con modify "$c" 802-11-wireless.powersave 2 && echo "   $c"
done

echo "== 3. nouzový hotspot"
if [ "$FALLBACK" = 1 ]; then
  install -m 755 "$HERE/network/rpihq-wifi-fallback.sh" /usr/local/sbin/rpihq-wifi-fallback.sh
  install -m 644 "$HERE/network/rpihq-wifi-fallback.service" "$HERE/network/rpihq-wifi-fallback.timer" /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now rpihq-wifi-fallback.timer
else
  systemctl disable --now rpihq-wifi-fallback.timer 2>/dev/null || true
  echo "   vypnuto"
fi

echo "== 4. čas (timesyncd)"
install -d /etc/systemd/timesyncd.conf.d
install -m 644 "$HERE/time/rpihq-timesyncd.conf" /etc/systemd/timesyncd.conf.d/rpihq.conf
systemctl restart systemd-timesyncd

echo "== 5. oprávnění pro webové nastavení WiFi (polkit)"
SVC_USER=${RPIHQ_USER:-${SUDO_USER:-zdenek}}   # install.sh --with-network předá rpihq
cat > /etc/polkit-1/rules.d/50-rpihq-alpaca.rules <<POLKIT
// rpihq-alpaca: uživatel serveru smí zapínat/vypínat existující profily NetworkManageru
// (stránka /setup → WiFi); měnit profily ani vytvářet nové nesmí.
polkit.addRule(function(action, subject) {
  if (action.id == "org.freedesktop.NetworkManager.network-control" && subject.user == "$SVC_USER") {
    return polkit.Result.YES;
  }
});
POLKIT
echo "   uživatel $SVC_USER"

echo
echo "Hotovo. Hotspot: SSID $SSID, heslo $PSK, RPi = 10.43.0.1 (Alpaca http://10.43.0.1:11111)"
echo "Ruční zapnutí: nmcli con up rpihq-hotspot   vypnutí: nmcli con down rpihq-hotspot"
