# Deployment: Ubuntu server + Cloudflare

Live at **https://reconciler.praponb.com**, protected by Cloudflare Access (email one-time code).

| Piece | Where |
|---|---|
| Server | `prapon@192.168.1.49` (Ubuntu), app in `/home/prapon/margin-reconciler` |
| API | `reconciler-api.service`, uvicorn on `127.0.0.1:8010` (private; port 8000 is taken by another app) |
| Dashboard | `reconciler-web.service`, Streamlit on `127.0.0.1:8501` |
| Tunnel | `cloudflared-reconciler.service`, config in `/etc/cloudflared-reconciler/` |
| Database | SQLite at `/home/prapon/margin-reconciler/reconciler.db` |
| Settings | `/home/prapon/margin-reconciler/.env` (server only, not in git) |

The server's `.env`:

```
DATABASE_URL=sqlite:////home/prapon/margin-reconciler/reconciler.db
API_BASE_URL=http://127.0.0.1:8010
LOCAL_TIMEZONE=Asia/Bangkok
```

## Redeploy after code changes

From the repo root on the Mac, with the changes committed:

```bash
git archive HEAD | ssh prapon@192.168.1.49 'tar -x -C ~/margin-reconciler'
ssh prapon@192.168.1.49 'cd ~/margin-reconciler && ~/.local/bin/uv sync --frozen --no-dev'
ssh -t prapon@192.168.1.49 'sudo systemctl restart reconciler-api reconciler-web'
```

`git archive` doesn't touch `.env`, `.venv` or `reconciler.db` on the server. The API runs database migrations when it starts.

## Logs and status

```bash
ssh prapon@192.168.1.49 'systemctl status reconciler-api reconciler-web cloudflared-reconciler --no-pager'
ssh prapon@192.168.1.49 'journalctl -u reconciler-web -n 100 --no-pager'
```

## First-time setup (already done)

1. Copy the code (as above), copy `reconciler.db`, write `.env`, install `uv` and run `uv sync --frozen --no-dev`.
2. On the Mac: `cloudflared tunnel create reconciler`, then copy `~/.cloudflared/<id>.json` to the server's `~/margin-reconciler/deploy/.tunnel/`.
3. In Cloudflare Zero Trust, add a self-hosted Access application for `reconciler.praponb.com` that allows only your email address.
4. `ssh -t prapon@192.168.1.49 'sudo bash ~/margin-reconciler/deploy/install-root.sh'`
5. On the Mac: `cloudflared tunnel route dns <id> reconciler.praponb.com`.

On the Mac, `~/.cloudflared/config.yml` pins a different tunnel. Pass `--config` with an empty file and use the tunnel's ID, or the commands act on the wrong tunnel.
