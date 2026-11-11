#!/bin/bash
# Optional read-only root FS (overlayfs via raspi-config) – protects the SD card on power loss.
#   sudo /opt/rpihq-alpaca/system/readonly.sh status|enable|disable   (the change takes effect after a reboot)
# Caution: with the overlay, changes from the web settings (/var/lib/rpihq-alpaca/web.toml) are lost
# after a reboot – change settings with the overlay disabled. The UUID is in /etc/rpihq-alpaca/uuid (from installation).
set -euo pipefail
cmd=${1:-status}
cur=$(raspi-config nonint get_overlay_now 2>/dev/null || echo "?")
case "$cmd" in
  status)  echo "overlay now: $([ "$cur" = 0 ] && echo enabled || echo disabled)" ;;
  enable)  [ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
           raspi-config nonint do_overlayfs 0; echo "overlay enabled – reboot (sudo reboot)" ;;
  disable) [ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
           raspi-config nonint do_overlayfs 1; echo "overlay disabled – reboot (sudo reboot)" ;;
  *) echo "usage: $0 status|enable|disable"; exit 1 ;;
esac
