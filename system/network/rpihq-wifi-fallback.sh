#!/bin/sh
# Fallback hotspot: when wlan0 is not connected to a known network, bring up the rpihq-hotspot profile.
# Started by rpihq-wifi-fallback.timer (after boot and then every 2 min). No parameters.
HOTSPOT=rpihq-hotspot
state=$(nmcli -t -f DEVICE,STATE dev | awk -F: '$1=="wlan0"{print $2}')
active=$(nmcli -t -f NAME con show --active | grep -qx "$HOTSPOT" && echo yes || echo no)
case "$state" in
  connected|connecting*|"connecting (configuring)") exit 0 ;;
esac
[ "$active" = yes ] && exit 0
# give known networks a chance: quick rescan and an automatic connect attempt
nmcli dev wifi rescan ifname wlan0 >/dev/null 2>&1
sleep 10
state=$(nmcli -t -f DEVICE,STATE dev | awk -F: '$1=="wlan0"{print $2}')
[ "$state" = connected ] && exit 0
logger -t rpihq-wifi "no known WiFi network available → bringing up hotspot $HOTSPOT"
nmcli con up "$HOTSPOT"
