# Project Memory & Long-Term Context

> **Last Updated:** 2026-12-06  
> **Repository:** `Margin-Reconciler-System`  
> **Active Branch:** `b_pbv_main`  
> **Status:** Production Deployed, Healthy, CI Active (103/103 tests passing, Ruff clean)

---

## 1. System Overview & Live Environment

* **Target Production Host:** `prapon@192.168.1.49` (Ubuntu, LAN accessible)
* **Application Directory:** `/home/prapon/margin-reconciler`
* **Live Domain:** [https://reconciler.praponb.com](https://reconciler.praponb.com)
* **Ingress / Network:** Cloudflare Tunnel (`cloudflared-reconciler.service`) routing public traffic to Streamlit port `:8501`. Protected by Cloudflare Access zero-trust authentication.
* **Internal API:** FastAPI private service on port `:8010` (note: port 8000 was allocated to another host application).
* **Database:** SQLite at `/home/prapon/margin-reconciler/reconciler.db` (~1.6 MB; `PRAGMA foreign_keys=ON` in code; `WAL` + `busy_timeout` pending in `connection.py`).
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
   * `reconciler_app/db/connection.py` currently sets `PRAGMA foreign_keys=ON` on connect (WAL mode & `busy_timeout` still need to be added in code; backups currently use raw `cp` rather than `sqlite3 .backup`).
   * The daily 02:00 cron runs within ~70ms for 1,500+ order lines.
4. **Git Remote & Branching:**
   * Default working branch: `b_pbv_main`.
   * GitHub remote: `https://github.com/praponb/Margin-Reconciler-System.git`.
   * Local is fully in sync with `origin/b_pbv_main`.

---

## 5. Pending Items Backlog (Audited 2026-12-06)

### Bugs & Data Correctness
* [ ] **Wide-format settlement sign handling (`reconciler_app/core/parser.py`)**: Stop using `absolute=True` on all `SETTLEMENT_FEE_FIELDS` for Shopee/TikTok wide reports; preserve signed credits (`shipping_fee_paid_by_buyer`, `voucher_platform_subsidy`) and negate cost columns so fee rebates/reversals work accurately.
* [ ] **SQLite WAL & `busy_timeout` in code (`reconciler_app/db/connection.py`)**: Execute `PRAGMA journal_mode=WAL` and `PRAGMA busy_timeout=5000` on connect.
* [ ] **WAL-safe SQLite backups (`deploy/deploy.sh`, `deploy/remote.sh`)**: Replace `cp reconciler.db` with `sqlite3 reconciler.db ".backup '...'"`.
* [ ] **Product deletion in UI (`reconciler_app/views/2_products.py`, `reconciler_app/ui_client.py`)**: Add `.delete()` to `ApiClient` and reconcile deletions made in `st.data_editor` against `DELETE /products/{internal_sku}`.
* [ ] **Pipeline staleness on master-data edits (`reconciler_app/services/pipeline.py`)**: Mark margins stale when `dim_products` or `dim_channel_sku_mapping` change, not just on new `INGEST` runs.

### Real-World Export Readiness & Domain Logic
* [ ] **Validate against real Seller Center exports**: Verify `core/canonical_mapping.py` aliases & fee buckets against real Shopee, Lazada, and TikTok Shop exports (currently synthetic-only).
* [ ] **Multi-sheet XLSX support (`reconciler_app/core/sniffer.py`)**: Inspect all sheets in Excel workbooks (real Shopee/TikTok income files often place data on Sheet 2 rather than Sheet 1).
* [ ] **Returns & partial refunds**: Handle returned/refunded order statuses (`return`, `refund`, `คืนเงิน`, `คืนสินค้า`) and partial refund settlement lines.
* [ ] **Audit unused settlement fields (`reconciler_app/core/engine.py`)**: Incorporate or audit `voucher_platform_subsidy` and `net_payout_amount` variance.

### UI & Feature Gaps
* [ ] **Remove 5,000-row truncation (`views/3_margins.py`, `views/2_products.py`)**: Serve SQL-aggregated status counts/histogram from API instead of pulling `/margins?limit=5000`.
* [ ] **SKU mapping edit/delete CRUD (`api/routes/products.py`, `views/2_products.py`)**: Add `DELETE /sku-mappings/{mapping_id}` and UI edit/delete controls.
* [ ] **Exceptions page polish (`views/4_exceptions.py`)**: Avoid eager CSV download on every page render and bound `Page` input to `ceil(total / page_size)`.
* [ ] **Expose existing API filters/exports in UI**: Add full-margins CSV download button, `order_id` filter, and per-order detail table on `views/3_margins.py`.
* [ ] **Automated ingestion**: Extend beyond manual upload / `cli ingest` (e.g., watched inbox or marketplace API sync).

### Infrastructure, Security & CI
* [ ] **Install passwordless sudoers on server**: Run `sudo bash /home/prapon/margin-reconciler/deploy/install-root.sh` on `192.168.1.49` to install `/etc/sudoers.d/reconciler`.
* [ ] **Unify cron mechanism**: Decide between systemd timer (`deploy/reconciler-cron.{service,timer}`, not yet in `install-root.sh`) vs. user crontab (`deploy/remote.sh`), and add `cron` log target.
* [ ] **Fix `remote.sh restart` fallback (`deploy/remote.sh`)**: Respect the `api`/`web`/`tunnel` target instead of killing both `uvicorn` and `streamlit`.
* [ ] **Auth & sidebar hardening (`reconciler_app/app.py`)**: Add API auth/tenant enforcement beyond `merchant_id`, and hide/lock `API URL` & `Merchant ID` inputs in production mode.
* [ ] **PostgreSQL in CI & production**: Add a Postgres service job (`TEST_DATABASE_URL`) to `.github/workflows/ci.yml`; plan migration from SQLite to Postgres (and `fact_sku_margins` partitioning if needed).
* [ ] **CLI auto-migration (`reconciler_app/cli.py`)**: Run migrations or check schema version before executing CLI commands on fresh databases.

### Minor Housekeeping
* [ ] Update test count in `README.md` (`92` → `103`).
* [ ] Audit/remove unused `openpyxl>=3.1` runtime dependency in `pyproject.toml`.
