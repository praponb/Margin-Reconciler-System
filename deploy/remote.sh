#!/usr/bin/env bash
# Remote operations CLI for Margin Reconciler on Ubuntu
# Usage: ./deploy/remote.sh <command> [options]
#
# Commands:
#   status                  Check status of API, Web, and Tunnel services + API /health
#   logs [api|web|tunnel|cron] View recent logs (use -f to follow, -n <lines> for count)
#   backup [download]       Snapshot reconciler.db to ~/margin-reconciler/backups/ (optional download to ./backups/)
#   restart [all|api|web]   Restart service(s) and verify health
#   cli <args...>           Run reconciler-cli command remotely on server
#   shell                   Open an interactive SSH session in ~/margin-reconciler
set -euo pipefail

HOST="${DEPLOY_HOST:-prapon@192.168.1.49}"
REMOTE_DIR="${DEPLOY_REMOTE_DIR:-/home/prapon/margin-reconciler}"
API_PORT="${DEPLOY_API_PORT:-8010}"

BOLD="\033[1m"
GREEN="\033[32m"
YELLOW="\033[33m"
RED="\033[31m"
BLUE="\033[34m"
RESET="\033[0m"

log_info() { echo -e "${BLUE}[INFO]${RESET} $*"; }
log_ok()   { echo -e "${GREEN}[OK]${RESET} $*"; }
log_warn() { echo -e "${YELLOW}[WARN]${RESET} $*"; }
log_err()  { echo -e "${RED}[ERROR]${RESET} $*" >&2; }

cmd_status() {
  log_info "Querying services on ${HOST}..."
  echo ""
  ssh "$HOST" bash -c "'
    echo -e \"${BOLD}Systemd Services:${RESET}\"
    for unit in reconciler-api reconciler-web cloudflared-reconciler; do
      state=\$(systemctl is-active \"\$unit\" 2>/dev/null || echo \"inactive\")
      if [ \"\$state\" = \"active\" ]; then
        echo -e \"  ✓ \$unit: \033[32m\$state\033[0m\"
      else
        echo -e \"  ✗ \$unit: \033[31m\$state\033[0m\"
      fi
    done
    echo \"\"
    echo -e \"${BOLD}Local API Health (http://127.0.0.1:${API_PORT}/health):${RESET}\"
    curl -s --max-time 3 \"http://127.0.0.1:${API_PORT}/health\" || echo \"API not responding\"
    echo \"\"
    echo -e \"${BOLD}Database Size & Recent Backups:${RESET}\"
    ls -lh \"${REMOTE_DIR}/reconciler.db\" 2>/dev/null || echo \"No reconciler.db found\"
    if [ -d \"${REMOTE_DIR}/backups\" ]; then
      echo -e \"Recent backups:\"
      ls -lht \"${REMOTE_DIR}/backups\" | head -n 4
    fi
  '"
}

cmd_logs() {
  local target="${1:-api}"
  shift || true
  local unit=""
  case "$target" in
    api|reconciler-api)
      unit="reconciler-api"
      ;;
    web|reconciler-web)
      unit="reconciler-web"
      ;;
    tunnel|cloudflared)
      unit="cloudflared-reconciler"
      ;;
    cron|reconciler-cron)
      log_info "Showing cron logs on $HOST..."
      ssh -t "$HOST" bash -c "'
        if systemctl is-active --quiet reconciler-cron.timer 2>/dev/null; then
          journalctl -u reconciler-cron $* --no-pager
        elif [ -f \"${REMOTE_DIR}/logs/cron.log\" ]; then
          tail -n 50 \"${REMOTE_DIR}/logs/cron.log\"
        else
          echo \"No cron logs found (neither systemd timer nor ${REMOTE_DIR}/logs/cron.log).\"
        fi
      '"
      return 0
      ;;
    *)
      log_err "Unknown target '$target'. Choose from: api, web, tunnel, cron."
      exit 1
      ;;
  esac

  log_info "Showing logs for $unit on $HOST..."
  ssh -t "$HOST" "journalctl -u $unit $* --no-pager"
}

cmd_backup() {
  local download="${1:-}"
  log_info "Creating database snapshot on $HOST..."
  local ts
  ts=$(date +%Y%m%d_%H%M%S)
  local remote_backup="${REMOTE_DIR}/backups/reconciler_${ts}.db"

  ssh "$HOST" bash -s -- "${REMOTE_DIR}" "$remote_backup" <<'EOF'
    set -euo pipefail
    REMOTE_DIR="$1"
    remote_backup="$2"
    mkdir -p "${REMOTE_DIR}/backups"
    if [ -f "${REMOTE_DIR}/reconciler.db" ]; then
      PY_BIN="${REMOTE_DIR}/.venv/bin/python"
      [ -x "$PY_BIN" ] || PY_BIN=python3
      "$PY_BIN" -c 'import sqlite3, sys; src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()' "${REMOTE_DIR}/reconciler.db" "$remote_backup"
      echo "Backup created (WAL-safe): $remote_backup ($(du -h "$remote_backup" | cut -f1))"
      # Prune backups keeping the last 15
      cd "${REMOTE_DIR}/backups" && ls -t reconciler_*.db | tail -n +16 | xargs -r rm -f
    else
      echo "Error: ${REMOTE_DIR}/reconciler.db does not exist." >&2
      exit 1
    fi
EOF
  log_ok "Remote backup created: reconciler_${ts}.db"

  if [ "$download" = "download" ] || [ "$download" = "--download" ]; then
    mkdir -p "./backups"
    local local_file="./backups/reconciler_${ts}.db"
    log_info "Downloading to $local_file..."
    scp "${HOST}:${remote_backup}" "$local_file"
    log_ok "Downloaded snapshot to $local_file"
  fi
}

cmd_restart() {
  local target="${1:-all}"
  local units=""
  case "$target" in
    all)
      units="reconciler-api reconciler-web"
      ;;
    api)
      units="reconciler-api"
      ;;
    web)
      units="reconciler-web"
      ;;
    tunnel)
      units="cloudflared-reconciler"
      ;;
    *)
      log_err "Unknown target '$target'. Choose from: all, api, web, tunnel."
      exit 1
      ;;
  esac

  log_info "Restarting $units on $HOST..."
  if ssh "$HOST" "sudo -n systemctl restart $units" 2>/dev/null; then
    log_ok "Restarted $units (non-interactive sudo)."
  else
    case "$target" in
      all)
        log_info "Bouncing API and Web processes to trigger systemd auto-restart..."
        ssh "$HOST" "pkill -u prapon -f 'margin-reconciler.*uvicorn' || true; pkill -u prapon -f 'margin-reconciler.*streamlit' || true" 2>/dev/null || true
        ;;
      api)
        log_info "Bouncing API process to trigger systemd auto-restart..."
        ssh "$HOST" "pkill -u prapon -f 'margin-reconciler.*uvicorn' || true" 2>/dev/null || true
        ;;
      web)
        log_info "Bouncing Web process to trigger systemd auto-restart..."
        ssh "$HOST" "pkill -u prapon -f 'margin-reconciler.*streamlit' || true" 2>/dev/null || true
        ;;
      tunnel)
        log_err "Restarting cloudflared-reconciler requires passwordless sudo (/etc/sudoers.d/reconciler). Run install-root.sh on the server."
        exit 1
        ;;
    esac
    sleep 6
    log_ok "Service(s) revived by systemd."
  fi

  sleep 2
  cmd_status
}

cmd_cli() {
  if [ $# -lt 1 ]; then
    log_err "Usage: $0 cli <subcommand> [options...]"
    log_err "Examples:"
    log_err "  $0 cli health"
    log_err "  $0 cli status"
    log_err "  $0 cli reconcile"
    log_err "  $0 cli reconcile --from 2024-01-01 --to 2024-12-31"
    exit 1
  fi
  log_info "Running reconciler-cli on $HOST: $*"
  ssh "$HOST" "cd \"$REMOTE_DIR\" && .venv/bin/python -m reconciler_app.cli $*"
}

cmd_cron() {
  local subcmd="${1:-status}"
  local cron_marker="# Margin-Reconciler: Daily automated reconciliation at 02:00"
  local cron_line="0 2 * * * PATH=/usr/local/bin:/usr/bin:/bin; cd $REMOTE_DIR && .venv/bin/python -m reconciler_app.cli reconcile >> logs/cron.log 2>&1  $cron_marker"

  case "$subcmd" in
    install)
      log_info "Installing daily reconciliation cron on $HOST (runs at 02:00 BKK)..."
      ssh "$HOST" bash -c "'
        mkdir -p \"$REMOTE_DIR/logs\"
        (crontab -l 2>/dev/null | grep -v \"Margin-Reconciler\" || true; echo \"$cron_line\") | crontab -
        echo \"Cron job registered successfully:\"
        crontab -l | grep \"Margin-Reconciler\"
      '"
      log_ok "Automated cron installed."
      ;;
    uninstall)
      log_info "Removing daily reconciliation cron from $HOST..."
      ssh "$HOST" bash -c "'
        (crontab -l 2>/dev/null | grep -v \"Margin-Reconciler\" || true) | crontab -
        echo \"Margin-Reconciler cron entry removed.\"
      '"
      log_ok "Cron uninstalled."
      ;;
    status)
      log_info "Checking cron job on $HOST..."
      ssh "$HOST" bash -c "'
        echo -e \"${BOLD}Active User Crontab Entry:${RESET}\"
        crontab -l 2>/dev/null | grep --color=auto \"Margin-Reconciler\" || echo \"No Margin-Reconciler cron job currently active.\"
        echo \"\"
        if [ -f \"$REMOTE_DIR/logs/cron.log\" ]; then
          echo -e \"${BOLD}Recent Cron Log Output ($REMOTE_DIR/logs/cron.log):${RESET}\"
          tail -n 15 \"$REMOTE_DIR/logs/cron.log\"
        else
          echo \"No cron log file ($REMOTE_DIR/logs/cron.log) yet.\"
        fi
      '"
      ;;
    *)
      log_err "Unknown cron subcommand '\''$subcmd'\''. Choose from: status, install, uninstall."
      exit 1
      ;;
  esac
}

cmd_shell() {
  log_info "Connecting to $HOST in $REMOTE_DIR..."
  ssh -t "$HOST" "cd \"$REMOTE_DIR\" && bash --rcfile <(echo 'source .venv/bin/activate; export PS1=\"[reconciler-server \W]\$ \"')"
}

usage() {
  echo -e "${BOLD}Usage:${RESET} $0 <command> [options]"
  echo ""
  echo -e "${BOLD}Commands:${RESET}"
  echo "  status                  Check status of API, Web, and Tunnel services"
  echo "  logs [api|web|tunnel|cron] View recent logs (supports -f, -n 50, etc.)"
  echo "  backup [download]       Snapshot reconciler.db on server (download pulls locally)"
  echo "  restart [all|api|web]   Restart service(s) on server"
  echo "  cli <args...>           Run reconciler-cli command remotely on server"
  echo "  cron [install|status|uninstall] Manage daily automated reconciliation cron"
  echo "  shell                   Open interactive shell on server with .venv active"
  echo ""
  exit 1
}

main() {
  if [ $# -lt 1 ]; then
    usage
  fi

  local action="$1"
  shift

  case "$action" in
    status)
      cmd_status "$@"
      ;;
    logs)
      cmd_logs "$@"
      ;;
    backup)
      cmd_backup "$@"
      ;;
    restart)
      cmd_restart "$@"
      ;;
    cli)
      cmd_cli "$@"
      ;;
    cron)
      cmd_cron "$@"
      ;;
    shell)
      cmd_shell "$@"
      ;;
    *)
      usage
      ;;
  esac
}

main "$@"
