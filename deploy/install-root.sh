#!/usr/bin/env bash
# One-time admin setup on the server. Run as:
#   ssh -t prapon@192.168.1.49 'sudo bash ~/margin-reconciler/deploy/install-root.sh'
# Expects the tunnel credentials JSON (from `cloudflared tunnel create`) in
# /home/prapon/margin-reconciler/deploy/.tunnel/<tunnel-id>.json
set -euo pipefail

APP_DIR=/home/prapon/margin-reconciler
DEPLOY="$APP_DIR/deploy"
CF_DIR=/etc/cloudflared-reconciler

[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }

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

for unit in reconciler-api reconciler-web cloudflared-reconciler; do
  install -m 644 "$DEPLOY/$unit.service" "/etc/systemd/system/$unit.service"
done
systemctl daemon-reload
systemctl enable --now reconciler-api reconciler-web cloudflared-reconciler
systemctl restart reconciler-api reconciler-web cloudflared-reconciler
sleep 3
systemctl is-active reconciler-api reconciler-web cloudflared-reconciler
echo "Done."
