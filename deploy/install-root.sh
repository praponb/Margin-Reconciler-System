#!/usr/bin/env bash
# One-time admin setup on the server. Run as:
#   ssh -t prapon@192.168.1.49 'sudo bash ~/margin-reconciler/deploy/install-root.sh'
# Expects the tunnel credentials JSON (from `cloudflared tunnel create`) in
# /home/prapon/margin-reconciler/deploy/.tunnel/<tunnel-id>.json
set -euo pipefail

APP_DIR=/home/prapon/margin-reconciler
DEPLOY="$APP_DIR/deploy"
CF_DIR=/etc/cloudflared-reconciler
BACKUPS_DIR="$APP_DIR/backups"

[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }

# Ensure backups directory exists
install -d -m 750 -o prapon -g prapon "$BACKUPS_DIR"

# Stage Cloudflare tunnel credentials if provided
shopt -s nullglob
creds=("$DEPLOY"/.tunnel/*.json)
if [[ ${#creds[@]} -ne 1 ]]; then
  if [[ -f "$CF_DIR/config.yml" ]]; then
    echo "No new credentials staged; keeping existing $CF_DIR."
  else
    echo "Expected exactly one credentials file in $DEPLOY/.tunnel/" >&2; exit 1
  fi
else
  tunnel_id=$(basename "${creds[0]}" .json)
  install -d -m 755 "$CF_DIR"
  install -m 600 -o root -g root "${creds[0]}" "$CF_DIR/$tunnel_id.json"
  sed "s/__TUNNEL_ID__/$tunnel_id/g" "$DEPLOY/cloudflared-config.yml.template" > "$CF_DIR/config.yml"
  chmod 644 "$CF_DIR/config.yml"
  rm -rf "$DEPLOY/.tunnel"
  echo "Tunnel $tunnel_id configured in $CF_DIR."
fi

# Install sudoers rule for passwordless restarts
if [[ -f "$DEPLOY/sudoers-reconciler" ]]; then
  install -m 440 -o root -g root "$DEPLOY/sudoers-reconciler" "/etc/sudoers.d/reconciler"
  visudo -c -f "/etc/sudoers.d/reconciler"
  echo "Passwordless sudo rule installed in /etc/sudoers.d/reconciler."
fi

# Install systemd services
for unit in reconciler-api reconciler-web cloudflared-reconciler reconciler-cron; do
  if [[ -f "$DEPLOY/$unit.service" ]]; then
    install -m 644 "$DEPLOY/$unit.service" "/etc/systemd/system/$unit.service"
  fi
done
if [[ -f "$DEPLOY/reconciler-cron.timer" ]]; then
  install -m 644 "$DEPLOY/reconciler-cron.timer" "/etc/systemd/system/reconciler-cron.timer"
fi
systemctl daemon-reload
systemctl enable --now reconciler-api reconciler-web cloudflared-reconciler
systemctl restart reconciler-api reconciler-web cloudflared-reconciler
if [[ "${1:-}" == "--enable-timer" ]]; then
  systemctl enable --now reconciler-cron.timer
  echo "Enabled reconciler-cron.timer (remove user crontab via './deploy/remote.sh cron uninstall' to avoid duplicate runs)."
fi
sleep 3
systemctl is-active reconciler-api reconciler-web cloudflared-reconciler
echo "Done."
