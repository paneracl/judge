#!/usr/bin/env bash
# Automatic restart after a freeze. Run as root; safe to run again.
# To undo:  systemctl disable --now oj-watchdog; rm /etc/sysctl.d/60-oj-restart.conf
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"

# A copy owned by root: the service runs as root, the checkout belongs to oj.
install -o root -g root -m 755 "$here/watchdog.py" /usr/local/lib/oj-watchdog.py
install -o root -g root -m 644 "$here/oj-watchdog.service" /etc/systemd/system/oj-watchdog.service

# After a kernel crash: wait 30 s, so the message can be read, then restart.
echo "kernel.panic = 30" > /etc/sysctl.d/60-oj-restart.conf
sysctl -q -p /etc/sysctl.d/60-oj-restart.conf

# Keep the log of the run before a freeze.
mkdir -p /var/log/journal
journalctl --flush || true

systemctl daemon-reload
systemctl enable -q oj-watchdog
systemctl restart oj-watchdog
sleep 4
kind="$(cat /sys/class/watchdog/watchdog0/identity 2>/dev/null || echo none)"
if ! systemctl is-active -q oj-watchdog; then
  echo "watchdog: NOT RUNNING (device: $kind)"
  journalctl -u oj-watchdog -n 5 --no-pager
elif [ "$kind" = "Software Watchdog" ]; then
  echo "watchdog: running, in software only. No chip was found, so a complete freeze will not restart the machine."
else
  echo "watchdog: running, with the chip ($kind)"
fi
