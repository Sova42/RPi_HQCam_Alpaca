#!/bin/sh
# Nouzový hotspot: když wlan0 není připojené ke známé síti, zapne profil rpihq-hotspot.
# Spouští rpihq-wifi-fallback.timer (po startu a pak každé 2 min). Bez parametrů.
HOTSPOT=rpihq-hotspot
state=$(nmcli -t -f DEVICE,STATE dev | awk -F: '$1=="wlan0"{print $2}')
active=$(nmcli -t -f NAME con show --active | grep -qx "$HOTSPOT" && echo yes || echo no)
case "$state" in
  connected|connecting*|"connecting (configuring)") exit 0 ;;
esac
[ "$active" = yes ] && exit 0
# dát známým sítím šanci: rychlé skenování a pokus o automatické připojení
nmcli dev wifi rescan ifname wlan0 >/dev/null 2>&1
sleep 10
state=$(nmcli -t -f DEVICE,STATE dev | awk -F: '$1=="wlan0"{print $2}')
[ "$state" = connected ] && exit 0
logger -t rpihq-wifi "známá WiFi síť nedostupná → zapínám hotspot $HOTSPOT"
nmcli con up "$HOTSPOT"
