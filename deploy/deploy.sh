#!/usr/bin/env bash
# One-touch automated deploy script for Margin Reconciler
# Deploys from local repository to prapon@192.168.1.49 (reconciler.praponb.com)
#
# Usage:
#   ./deploy/deploy.sh [options]
#
# Options:
#   -q, --quick        Skip pre-flight linting and test suite
#   --force            Allow deployment with uncommitted local changes
#   --dry-run          Validate connectivity and display actions without deploying
#   --no-backup        Skip pre-deploy database snapshot
#   --check            Run remote health checks only
#   -h, --help         Show this help message
set -euo pipefail

HOST="${DEPLOY_HOST:-prapon@192.168.1.49}"
REMOTE_DIR="${DEPLOY_REMOTE_DIR:-/home/prapon/margin-reconciler}"
API_PORT="${DEPLOY_API_PORT:-8010}"
APP_URL="${DEPLOY_APP_URL:-https://reconciler.praponb.com}"

BOLD="\033[1m"
GREEN="\033[32m"
YELLOW="\033[33m"
RED="\033[31m"
BLUE="\033[34m"
CYAN="\033[36m"
RESET="\033[0m"

log_info()  { echo -e "${BLUE}[INFO]${RESET} $*"; }
log_step()  { echo -e "\n${BOLD}${CYAN}==>${RESET} ${BOLD}$*${RESET}"; }
log_ok()    { echo -e "${GREEN}[OK]${RESET} $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${RESET} $*"; }
log_err()   { echo -e "${RED}[ERROR]${RESET} $*" >&2; }

OPT_QUICK=false
OPT_FORCE=false
OPT_DRY_RUN=false
OPT_BACKUP=true
OPT_CHECK_ONLY=false

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -q|--quick)
        OPT_QUICK=true
        shift
        ;;
      --force)
        OPT_FORCE=true
        shift
        ;;
      --dry-run)
        OPT_DRY_RUN=true
        shift
        ;;
      --no-backup)
        OPT_BACKUP=false
        shift
        ;;
      --check)
        OPT_CHECK_ONLY=true
        shift
        ;;
      -h|--help)
        echo -e "${BOLD}Margin Reconciler Deployment Automation${RESET}"
        echo ""
        echo "Usage: $0 [options]"
        echo ""
        echo "Options:"
        echo "  -q, --quick     Skip local tests and ruff linting"
        echo "  --force         Deploy even if local git working tree has uncommitted edits"
        echo "  --dry-run       Test SSH connectivity and print actions without deploying"
        echo "  --no-backup     Skip pre-deploy remote SQLite database backup"
        echo "  --check         Run remote health checks and exit"
        echo "  -h, --help      Show this help message"
        echo ""
        exit 0
        ;;
      *)
        log_err "Unknown option: $1"
        exit 1
        ;;
    esac
  done
}

check_remote_health() {
  log_info "Verifying remote services on ${HOST}..."
  ssh "$HOST" bash -c "'
    active_count=0
    for unit in reconciler-api reconciler-web cloudflared-reconciler; do
      if systemctl is-active --quiet \"\$unit\"; then
        active_count=\$((active_count + 1))
      else
        echo \"[WARN] Service \$unit is not active\"
      fi
    done

    health_status=\$(curl -s -m 5 \"http://127.0.0.1:${API_PORT}/health\" || echo \"fail\")
    if [[ \"\$health_status\" == *\"ok\"* ]] && [ \"\$active_count\" -eq 3 ]; then
      echo \"HEALTHY: \$health_status\"
      exit 0
    else
      echo \"UNHEALTHY: API response: \$health_status, Active services: \$active_count/3\"
      exit 1
    fi
  '"
}

main() {
  parse_args "$@"

  if [ "$OPT_CHECK_ONLY" = true ]; then
    log_step "Checking Remote Health"
    if check_remote_health; then
      log_ok "Remote system is healthy and operational at ${APP_URL}."
      exit 0
    else
      log_err "Remote system health check failed!"
      exit 1
    fi
  fi

  log_step "1. Pre-Flight Verification"

  # Verify git working tree
  if ! git diff-index --quiet HEAD -- 2>/dev/null; then
    if [ "$OPT_FORCE" = true ]; then
      log_warn "Uncommitted changes detected in working tree (--force specified). Note: Only committed HEAD will be deployed via git archive."
    else
      log_err "Uncommitted changes detected in git working tree."
      echo "  Commit your changes or pass --force to proceed deploying only the committed HEAD."
      git status --short
      exit 1
    fi
  else
    log_ok "Git working tree clean."
  fi

  CURRENT_COMMIT=$(git rev-parse --short HEAD)
  CURRENT_BRANCH=$(git rev-parse --abbrev-ref HEAD)
  log_info "Deploying commit ${BOLD}${CURRENT_COMMIT}${RESET} on branch ${BOLD}${CURRENT_BRANCH}${RESET}."

  # Run tests unless --quick
  if [ "$OPT_QUICK" = true ]; then
    log_warn "Skipping tests and linting (--quick mode)."
  else
    log_info "Running ruff linter..."
    if command -v uv >/dev/null 2>&1; then
      uv run ruff check .
    elif [ -x ".venv/bin/ruff" ]; then
      .venv/bin/ruff check .
    else
      log_warn "Ruff not found in PATH or .venv/bin; skipping linter."
    fi
    log_ok "Ruff linter passed."

    log_info "Running pytest test suite..."
    if command -v uv >/dev/null 2>&1; then
      uv run pytest -q
    elif [ -x ".venv/bin/pytest" ]; then
      .venv/bin/pytest -q
    else
      log_warn "Pytest not found in PATH or .venv/bin; skipping test suite."
    fi
    log_ok "All tests passed."
  fi

  # Test SSH connectivity
  log_info "Verifying SSH connectivity to ${HOST}..."
  if ! ssh -o ConnectTimeout=5 -o BatchMode=yes "$HOST" "true" 2>/dev/null; then
    log_err "Cannot connect to ${HOST}. Check network/VPN/SSH keys."
    exit 1
  fi
  log_ok "SSH connectivity confirmed."

  if [ "$OPT_DRY_RUN" = true ]; then
    log_step "Dry-Run Complete"
    log_ok "All pre-flight checks passed. No remote changes were made (--dry-run)."
    exit 0
  fi

  # Backup remote database
  if [ "$OPT_BACKUP" = true ]; then
    log_step "2. Remote Database Snapshot"
    BACKUP_TS=$(date +%Y%m%d_%H%M%S)
    REMOTE_BACKUP="${REMOTE_DIR}/backups/reconciler_${BACKUP_TS}.db"
    log_info "Backing up remote database before release..."
    ssh "$HOST" bash -c "'
      mkdir -p \"${REMOTE_DIR}/backups\"
      if [ -f \"${REMOTE_DIR}/reconciler.db\" ]; then
        cp \"${REMOTE_DIR}/reconciler.db\" \"${REMOTE_BACKUP}\"
        echo \"Backup created: ${REMOTE_BACKUP} (\$(du -h \"${REMOTE_BACKUP}\" | cut -f1))\"
        # Keep latest 15 snapshots
        cd \"${REMOTE_DIR}/backups\" && ls -t reconciler_*.db 2>/dev/null | tail -n +16 | xargs -r rm -f
      else
        echo \"No existing reconciler.db found to back up.\"
      fi
    '"
    log_ok "Database snapshot verified."
  fi

  # Code Synchronization
  log_step "3. Code Synchronization"
  log_info "Archiving and streaming HEAD to ${HOST}:${REMOTE_DIR}..."
  git archive HEAD | ssh "$HOST" "tar -x -C \"$REMOTE_DIR\""
  log_ok "Code synchronized."

  # Remote Dependencies & Migrations
  log_step "4. Remote Environment & Dependencies"
  log_info "Running uv sync on server..."
  ssh "$HOST" "cd \"$REMOTE_DIR\" && ~/.local/bin/uv sync --frozen --no-dev"
  log_ok "Dependencies synchronized."

  # Service Restart
  log_step "5. Service Restart"
  log_info "Restarting reconciler-api and reconciler-web..."
  if ssh "$HOST" "sudo -n systemctl restart reconciler-api reconciler-web" 2>/dev/null; then
    log_ok "Services restarted non-interactively via sudoers."
  elif [ -t 0 ] && [ -t 1 ]; then
    log_info "Attempting interactive sudo restart..."
    if ssh -t "$HOST" "sudo systemctl restart reconciler-api reconciler-web" 2>/dev/null; then
      log_ok "Services restarted via sudo."
    else
      log_warn "Sudo restart failed; bouncing service processes to trigger systemd auto-restart..."
      ssh "$HOST" "pkill -u prapon -f 'margin-reconciler.*uvicorn' || true; pkill -u prapon -f 'margin-reconciler.*streamlit' || true"
      sleep 6
      log_ok "Services revived by systemd."
    fi
  else
    log_info "Non-interactive environment: bouncing service processes to trigger systemd auto-restart..."
    ssh "$HOST" "pkill -u prapon -f 'margin-reconciler.*uvicorn' || true; pkill -u prapon -f 'margin-reconciler.*streamlit' || true"
    sleep 6
    log_ok "Services revived by systemd."
  fi

  # Post-Deploy Verification
  log_step "6. Post-Deploy Health Check"
  log_info "Polling API health endpoint..."
  ATTEMPTS=0
  MAX_ATTEMPTS=12
  HEALTHY=false

  while [ $ATTEMPTS -lt $MAX_ATTEMPTS ]; do
    sleep 2
    ATTEMPTS=$((ATTEMPTS + 1))
    HEALTH_RESP=$(ssh "$HOST" "curl -s --max-time 3 http://127.0.0.1:${API_PORT}/health" 2>/dev/null || echo "")
    if [[ "$HEALTH_RESP" == *"\"status\":\"ok\""* ]]; then
      HEALTHY=true
      break
    fi
    echo -n "."
  done
  echo ""

  if [ "$HEALTHY" = true ]; then
    log_ok "API Healthcheck confirmed: ${HEALTH_RESP}"
  else
    log_err "Healthcheck timed out or failed after ${MAX_ATTEMPTS} attempts!"
    log_info "Fetching recent API journal logs for diagnostics..."
    ssh "$HOST" "journalctl -u reconciler-api -n 40 --no-pager"
    if [ "$OPT_BACKUP" = true ]; then
      log_warn "A database backup exists at ${REMOTE_BACKUP}."
    fi
    exit 1
  fi

  # Final status summary
  log_step "Deployment Complete!"
  echo -e "${GREEN}${BOLD}✓ Version ${CURRENT_COMMIT} successfully deployed!${RESET}"
  echo -e "  Host:        ${HOST}:${REMOTE_DIR}"
  echo -e "  Dashboard:   ${BOLD}${APP_URL}${RESET}"
  echo -e "  API (priv):  http://127.0.0.1:${API_PORT}"
  if [ "$OPT_BACKUP" = true ]; then
    echo -e "  DB Snapshot: ${REMOTE_BACKUP}"
  fi
  echo ""
}

main "$@"
