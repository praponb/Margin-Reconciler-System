# Deployment: Ubuntu Server + Cloudflare

Live at **https://reconciler.praponb.com**, protected by Cloudflare Access (email one-time code).

| Piece | Where |
|---|---|
| Server | `prapon@192.168.1.49` (Ubuntu), app in `/home/prapon/margin-reconciler` |
| API | `reconciler-api.service`, uvicorn on `127.0.0.1:8010` (private; port 8000 is taken by another app) |
| Dashboard | `reconciler-web.service`, Streamlit on `127.0.0.1:8501` |
| Tunnel | `cloudflared-reconciler.service`, config in `/etc/cloudflared-reconciler/` |
| Database | SQLite at `/home/prapon/margin-reconciler/reconciler.db` |
| Backups | `/home/prapon/margin-reconciler/backups/reconciler_<timestamp>.db` |
| Settings | `/home/prapon/margin-reconciler/.env` (server only, not in git) |

The server's `.env`:

```ini
DATABASE_URL=sqlite:////home/prapon/margin-reconciler/reconciler.db
API_BASE_URL=http://127.0.0.1:8010
LOCAL_TIMEZONE=Asia/Bangkok
PRODUCTION_MODE=true
# Optional shared secret between Streamlit and FastAPI:
# API_KEY=<random-secret>
```

---

## Quick Deployment (Automated)

From the project root on your Mac:

```bash
make deploy
# OR:
./deploy/deploy.sh
```

### What `deploy.sh` does automatically:
1. **Pre-flight Checks**: Verifies git working tree is committed, runs `ruff check`, and runs `pytest`.
2. **Database Snapshot**: Takes a timestamped snapshot of `reconciler.db` on the server before applying code changes.
3. **Atomic Sync**: Streams the committed `git archive HEAD` to the server.
4. **Dependency Sync**: Runs `~/.local/bin/uv sync --frozen --no-dev`.
5. **Service Restart**: Restarts `reconciler-api` and `reconciler-web` (uses passwordless sudo if configured, or prompts).
6. **Health Verification**: Polls `http://127.0.0.1:8010/health` on the remote server until HTTP 200 is confirmed.

### Deployment Options:
```bash
./deploy/deploy.sh --quick        # Skip local tests/linting (or: make deploy-quick)
./deploy/deploy.sh --dry-run      # Test connectivity and preview actions without modifying server
./deploy/deploy.sh --force        # Proceed even if local git working tree has uncommitted edits
./deploy/deploy.sh --no-backup    # Skip pre-deploy database snapshot
./deploy/deploy.sh --check        # Run remote health check only
```

---

## Server Management CLI (`./deploy/remote.sh`)

Convenient management shortcuts without typing raw SSH commands:

```bash
./deploy/remote.sh status              # Check service status, API health & DB size (or: make status)
./deploy/remote.sh logs api            # Tail API logs (or: make logs)
./deploy/remote.sh logs web            # Tail Streamlit dashboard logs (or: make logs-web)
./deploy/remote.sh logs tunnel         # Tail Cloudflare tunnel logs
./deploy/remote.sh logs cron           # Tail daily reconciliation cron logs
./deploy/remote.sh backup              # Take immediate database snapshot on server
./deploy/remote.sh backup download     # Snapshot remote DB and pull to local ./backups/ (or: make backup)
./deploy/remote.sh cli status          # Run headless status check on remote database
./deploy/remote.sh cli reconcile       # Run headless reconciliation on remote database
./deploy/remote.sh cron status         # Check automated daily reconciliation cron job
./deploy/remote.sh cron install        # Install daily 02:00 reconciliation cron on server
./deploy/remote.sh cron uninstall      # Remove automated reconciliation cron job
./deploy/remote.sh restart all         # Restart API and Web services with health check
./deploy/remote.sh shell               # Open SSH shell inside app dir with .venv active
```

---

## Passwordless Service Restarts (Optional)

To allow the deploy script to restart services completely non-interactively without typing your sudo password:

```bash
# On the server (run once with sudo; pass --enable-timer to switch from user crontab to systemd timer):
sudo bash /home/prapon/margin-reconciler/deploy/install-root.sh
```
This installs `/etc/sudoers.d/reconciler` allowing `prapon` to restart only `reconciler-api`, `reconciler-web`, and `cloudflared-reconciler`.

---

## First-time Setup (Reference)

1. Copy the code, copy `reconciler.db`, write `.env`, install `uv` and run `uv sync --frozen --no-dev`.
2. On the Mac: `cloudflared tunnel create reconciler`, then copy `~/.cloudflared/<id>.json` to the server's `~/margin-reconciler/deploy/.tunnel/`.
3. In Cloudflare Zero Trust, add a self-hosted Access application for `reconciler.praponb.com` allowing your authorized emails.
4. `ssh -t prapon@192.168.1.49 'sudo bash ~/margin-reconciler/deploy/install-root.sh'`
5. On the Mac: `cloudflared tunnel route dns <id> reconciler.praponb.com`.
