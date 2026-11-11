#!/bin/bash
# Set the web settings (/setup) password of the installed rpihq-alpaca service.
#   sudo /opt/rpihq-alpaca/system/set-password.sh           # asks for the password (2×, not echoed)
#   echo 'password' | sudo /opt/rpihq-alpaca/system/set-password.sh   # non-interactive
# The password (at least 8 characters) is stored as a hash in /var/lib/rpihq-alpaca/web.toml; the service picks it up without a restart.
set -euo pipefail
DEST=/opt/rpihq-alpaca
STATE=/var/lib/rpihq-alpaca
CONF=/etc/rpihq-alpaca/config.toml
[ "$(id -u)" = 0 ] || { echo "run with sudo: sudo $0" >&2; exit 1; }
if [ -t 0 ]; then
  read -r -s -p "New password (at least 8 characters): " PW; echo
  read -r -s -p "Password again: " PW2; echo
  [ "$PW" = "$PW2" ] || { echo "passwords do not match" >&2; exit 1; }
else
  IFS= read -r PW
fi
[ "${#PW}" -ge 8 ] || { echo "the password must have at least 8 characters" >&2; exit 1; }
cd "$DEST"
printf '%s\n' "$PW" | runuser -u rpihq -- env RPIHQ_STATE_DIR="$STATE" RPIHQ_CONFIG="$CONF" \
  "$DEST/.venv/bin/python" -m server.app --set-password-stdin
echo "Done – the login name can be anything (e.g. admin); reload the /setup page."
