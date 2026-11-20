# Project Memory & Long-Term Context

> **Last Updated:** 2026-11-16  
> **Repository:** `Margin-Reconciler-System`  
> **Active Branch:** `b_pbv_main`  
> **Status:** Production Deployed, Healthy, CI Active

---

## 1. System Overview & Live Environment

* **Target Production Host:** `prapon@192.168.1.49` (Ubuntu, LAN accessible)
* **Application Directory:** `/home/prapon/margin-reconciler`
* **Live Domain:** [https://reconciler.praponb.com](https://reconciler.praponb.com)
* **Ingress / Network:** Cloudflare Tunnel (`cloudflared-reconciler.service`) routing public traffic to Streamlit port `:8501`. Protected by Cloudflare Access zero-trust authentication.
* **Internal API:** FastAPI private service on port `:8010` (note: port 8000 was allocated to another host application).
* **Database:** SQLite at `/home/prapon/margin-reconciler/reconciler.db` (~1.6 MB, with WAL & foreign keys enabled).
* **Automated Rotating Backups:** Stored under `/home/prapon/margin-reconciler/backups/reconciler_<timestamp>.db`. Rotation keeps the latest 15 snapshots.
* **Automated Cron Schedule:** Runs daily at 02:00 BKK via user `prapon`'s crontab:
  ```bash
  0 2 * * * PATH=/usr/local/bin:/usr/bin:/bin; cd /home/prapon/margin-reconciler && .venv/bin/python -m reconciler_app.cli reconcile >> logs/cron.log 2>&1
  ```

---

## 2. Core Architecture & Pipeline

```
Files (CSV/XLSX) ──▶ SHA-256 Check ──▶ Sniffer (core/sniffer.py)
                                             │ (detects encoding, platform, header row)
                                             ▼
                                  Canonical Header Mapping (core/canonical_mapping.py)
                                             │ (normalizes multilingual TH/EN aliases)
                                             ▼
                                  Parser (core/parser.py)
                                             │ (cleans currency, dates, Buddhist Era, pivots)
                                             ▼
                                  Database (FactOrder, FactOrderItem, FactSettlement)
                                             │
                                             ▼
                          Reconciliation Engine (core/engine.py in Polars)
                                             │ (splits fees, audits shipping, evaluates margin)
                                             ▼
                                  Mart: `fact_sku_margins`
```

### Key Modules & Responsibilities
* `reconciler_app/core/sniffer.py`: Detects BOM, UTF-8, CP874/TIS-620, calamine for XLSX, metadata row skipping.
* `reconciler_app/core/canonical_mapping.py`: Single source of truth for platform header aliases (Shopee, Lazada, TikTok Shop), fee buckets, and cancelled status keywords.
* `reconciler_app/core/engine.py`: Polars reconciliation logic (proportional fee allocation, shipping overcharge detection, net profit, status evaluation).
* `reconciler_app/core/pricing.py`: Reverse margin pricing calculations and VAT computation.
* `reconciler_app/services/`: Idempotent ingestion (`ingestion.py`), pipeline run logging (`pipeline.py`), reconciliation service (`reconciliation.py`).
* `reconciler_app/cli.py`: Headless CLI supporting `health`, `status`, `reconcile`, and `ingest`.
* `deploy/deploy.sh`: Pre-flight verification (lint/tests), remote DB backup, `git archive` sync, remote `uv sync`, service restart, and health check.
* `deploy/remote.sh`: Operational wrapper for remote `status`, `logs`, `backup`, `cli`, `cron`, and `restart`.

---

## 3. Operational Cheat Sheet

| Task | Command | Description |
| :--- | :--- | :--- |
| **Deploy changes** | `make deploy` | Runs tests & lint locally, snapshots remote DB, syncs code, syncs uv, restarts services, verifies health |
| **Emergency deploy** | `make deploy-quick` | Fast release skipping local test suite |
| **Inspect status** | `make status` | Checks systemd services (`api`, `web`, `cloudflared`), API health, DB size & backups |
| **View API logs** | `make logs` | Tails `reconciler-api` journalctl logs |
| **View UI logs** | `make logs-web` | Tails `reconciler-web` journalctl logs |
| **Download backup** | `make backup` | Creates snapshot on server and downloads to `./backups/` locally |
| **Production CLI status** | `make cli-status` | Displays live pipeline stage progress, coverage, and margin mart breakdown |
| **Production reconcile** | `make cli-reconcile` | Triggers remote headless reconciliation |
| **Cron status** | `make cron-status` | Checks active user crontab and tails `logs/cron.log` |
| **Run local tests** | `make test` | Executes 103 pytest tests with Polars engine and SQLite |
| **Run linter** | `make lint` | Runs Ruff linter across the entire project |

---

## 4. Troubleshooting & Operational Context

1. **Service Restart Fallback:**
   * If `/etc/sudoers.d/reconciler` is not active on the server, `deploy/deploy.sh` and `deploy/remote.sh` automatically fall back to `pkill -u prapon -f 'margin-reconciler.*'`.
   * Since systemd services are configured with `Restart=always` and `RestartSec=5`, systemd immediately revives the services within 5 seconds with zero password prompts needed.
2. **Port Allocation:**
   * Private FastAPI port is set to `8010` (configured in `deploy/deploy.sh`, `deploy/remote.sh`, and `deploy/reconciler-api.service`) because port 8000 is occupied by another service on the host.
3. **Database Concurrency:**
   * SQLite is configured with WAL mode (`PRAGMA journal_mode=WAL`) and foreign keys (`PRAGMA foreign_keys=ON`).
   * The daily 02:00 cron runs within ~70ms for 1,500+ order lines.
4. **Git Remote & Branching:**
   * Default working branch: `b_pbv_main`.
   * GitHub remote: `https://github.com/praponb/Margin-Reconciler-System.git`.
   * Local is fully in sync with `origin/b_pbv_main`.
