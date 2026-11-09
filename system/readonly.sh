#!/bin/bash
# Volitelný read-only kořenový FS (overlayfs přes raspi-config) – ochrana SD karty při výpadku napájení.
#   sudo /opt/rpihq-alpaca/system/readonly.sh status|enable|disable   (změna se projeví po restartu)
# Pozor: s overlayem se změny z webového nastavení (/var/lib/rpihq-alpaca/web.toml) po restartu
# ztratí – nastavení provádějte s vypnutým overlayem. UUID je v /etc/rpihq-alpaca/uuid (z instalace).
set -euo pipefail
cmd=${1:-status}
cur=$(raspi-config nonint get_overlay_now 2>/dev/null || echo "?")
case "$cmd" in
  status)  echo "overlay nyní: $([ "$cur" = 0 ] && echo zapnut || echo vypnut)" ;;
  enable)  [ "$(id -u)" = 0 ] || { echo "spusťte přes sudo"; exit 1; }
           raspi-config nonint do_overlayfs 0; echo "overlay zapnut – restartujte (sudo reboot)" ;;
  disable) [ "$(id -u)" = 0 ] || { echo "spusťte přes sudo"; exit 1; }
           raspi-config nonint do_overlayfs 1; echo "overlay vypnut – restartujte (sudo reboot)" ;;
  *) echo "použití: $0 status|enable|disable"; exit 1 ;;
esac
