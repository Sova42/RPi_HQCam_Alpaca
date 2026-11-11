#!/bin/bash
# rpihq-alpaca F5: network and time. Run on the RPi:  sudo system/install-f5.sh [--psk PASSWORD] [--no-fallback]
# Idempotent – running it again only updates the profile and files.
#  1. WiFi hotspot "rpihq-hotspot" (SSID RPiHQ-<hostname>, WPA2, 2.4 GHz channel 6, 10.43.0.1/24 shared)
#  2. power-save off on all WiFi profiles (lower latency and higher throughput)
#  3. fallback hotspot when no known network is available (systemd timer)
#  4. timesyncd: pool + the USB gadget host as NTP
#  5. polkit: the server user may switch WiFi profiles from /setup
set -euo pipefail
trap 'echo "ERROR: $(basename "$0") line $LINENO: $BASH_COMMAND (code $?)" >&2' ERR
HERE=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
case " $* " in *" --with-network "*|*" -h "*|*" --help "*) ;; *)
  [ "$(id -u)" = 0 ] || { echo "run with sudo: sudo $0 $*"; exit 1; } ;; esac
PSK=""; FALLBACK=1
while [ $# -gt 0 ]; do
  case "$1" in
    --psk) PSK="$2"; shift 2 ;;
    --no-fallback) FALLBACK=0; shift ;;
    --with-network)
      echo "The --with-network option belongs to the main installer: sudo $(cd "$HERE/.." && pwd)/install.sh --with-network"
      echo "(it installs the service and then runs this script). Network only: sudo $0 [--psk PASSWORD] [--no-fallback]"
      exit 1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "unknown option $1 – usage: sudo $0 [--psk PASSWORD] [--no-fallback]"; exit 1 ;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "run with sudo: sudo $0"; exit 1; }
SSID="RPiHQ-$(hostname)"
if [ -z "$PSK" ]; then
  PSK=$(nmcli -s -g 802-11-wireless-security.psk con show rpihq-hotspot 2>/dev/null || true)
  # caution: `tr < /dev/urandom | head` under pipefail silently terminates the script (SIGPIPE, code 141)
  [ -n "$PSK" ] || PSK=$(python3 -c 'import secrets; a="abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"; print("".join(secrets.choice(a) for _ in range(12)))')
fi
[ ${#PSK} -ge 8 ] || { echo "the password must have at least 8 characters"; exit 1; }

echo "== 1. hotspot $SSID"
if ! nmcli -t -f NAME con show | grep -qx rpihq-hotspot; then
  nmcli con add type wifi ifname wlan0 con-name rpihq-hotspot ssid "$SSID" >/dev/null
fi
nmcli con modify rpihq-hotspot 802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
  802-11-wireless.ssid "$SSID" 802-11-wireless.powersave 2 \
  wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.psk "$PSK" \
  ipv4.method shared ipv4.addresses 10.43.0.1/24 ipv6.method disabled \
  connection.autoconnect no

echo "== 2. WiFi power-save off"
nmcli -t -f NAME,TYPE con show | awk -F: '$2=="802-11-wireless"{print $1}' | while read -r c; do
  nmcli con modify "$c" 802-11-wireless.powersave 2 && echo "   $c"
done

echo "== 3. fallback hotspot"
if [ "$FALLBACK" = 1 ]; then
  install -m 755 "$HERE/network/rpihq-wifi-fallback.sh" /usr/local/sbin/rpihq-wifi-fallback.sh
  install -m 644 "$HERE/network/rpihq-wifi-fallback.service" "$HERE/network/rpihq-wifi-fallback.timer" /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now rpihq-wifi-fallback.timer
else
  systemctl disable --now rpihq-wifi-fallback.timer 2>/dev/null || true
  echo "   disabled"
fi

echo "== 4. time (timesyncd)"
install -d /etc/systemd/timesyncd.conf.d
install -m 644 "$HERE/time/rpihq-timesyncd.conf" /etc/systemd/timesyncd.conf.d/rpihq.conf
systemctl restart systemd-timesyncd

echo "== 5. permission for WiFi web settings (polkit)"
SVC_USER=${RPIHQ_USER:-${SUDO_USER:-zdenek}}   # install.sh --with-network passes rpihq
cat > /etc/polkit-1/rules.d/50-rpihq-alpaca.rules <<POLKIT
// rpihq-alpaca: the server user may bring existing NetworkManager profiles up/down
// (page /setup → WiFi); it may neither modify profiles nor create new ones.
polkit.addRule(function(action, subject) {
  if (action.id == "org.freedesktop.NetworkManager.network-control" && subject.user == "$SVC_USER") {
    return polkit.Result.YES;
  }
});
POLKIT
echo "   user $SVC_USER"

echo
echo "Done. Hotspot: SSID $SSID, password $PSK, RPi = 10.43.0.1 (Alpaca http://10.43.0.1:11111)"
echo "Manual on: nmcli con up rpihq-hotspot   off: nmcli con down rpihq-hotspot"
