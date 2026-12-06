"""Command-line interface for the Margin Reconciler.

Run directly via:
    uv run python -m reconciler_app.cli reconcile
    uv run python -m reconciler_app.cli status
    uv run python -m reconciler_app.cli ingest <file1> <file2>...
    uv run python -m reconciler_app.cli health
"""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import date
from pathlib import Path

from reconciler_app.core.config import get_settings
from reconciler_app.db.connection import get_engine, run_migrations, session_scope
from reconciler_app.services.ingestion import ingest_file
from reconciler_app.services.pipeline import pipeline_status
from reconciler_app.services.reconciliation import reconcile


def _ensure_migrated() -> None:
    """Run Alembic migrations on file-backed/network DBs when auto_migrate is enabled."""
    settings = get_settings()
    if not settings.auto_migrate:
        return
    engine = get_engine()
    url = str(engine.url)
    if url.startswith("sqlite") and (":memory:" in url or url in ("sqlite://", "sqlite+pysqlite://")):
        return
    run_migrations(settings.database_url)


def _parse_merchant(value: str | None) -> uuid.UUID:
    raw = value or get_settings().default_merchant_id
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        print(f"Error: Invalid merchant UUID: '{raw}'", file=sys.stderr)
        sys.exit(1)


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        print(f"Error: Invalid date format '{value}'. Expected YYYY-MM-DD.", file=sys.stderr)
        sys.exit(1)


def cmd_health(_args: argparse.Namespace) -> int:
    from sqlalchemy import text

    engine = get_engine()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        print(f"Database connection: OK (dialect: {engine.dialect.name})")
        return 0
    except Exception as exc:
        print(f"Database connection: FAILED ({exc})", file=sys.stderr)
        return 1


def cmd_reconcile(args: argparse.Namespace) -> int:
    _ensure_migrated()
    merchant_id = _parse_merchant(args.merchant_id)
    date_from = _parse_date(args.date_from)
    date_to = _parse_date(args.date_to)

    if date_from and date_to and date_from > date_to:
        print("Error: --from must be on or before --to", file=sys.stderr)
        return 1

    scope_str = "all orders"
    if date_from or date_to:
        scope_str = f"{date_from or 'start'} to {date_to or 'end'}"

    print(f"Running reconciliation for merchant {merchant_id} ({scope_str})...")
    with session_scope() as session:
        result = reconcile(session, merchant_id, date_from, date_to)

    print(f"Successfully reconciled {result.rows:,} order line(s).")
    print("Status counts:")
    for status, count in result.status_counts.items():
        print(f"  {status:<22} : {count:>5}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    _ensure_migrated()
    merchant_id = _parse_merchant(args.merchant_id)
    with session_scope() as session:
        data = pipeline_status(session, merchant_id, history=args.history)

    print(f"Pipeline Status for Merchant {merchant_id}")
    print(f"Generated at: {data['generated_at']}")
    print("-" * 50)

    print("\nStages:")
    for s in data["stages"]:
        print(f"  [{s['state'].upper():<11}] {s['title']:<18} : {s['headline']} ({s['detail']})")

    rec = data["reconcile"]
    stale_txt = "NEEDS RE-RUN (stale)" if rec["stale"] else "UP TO DATE"
    print(f"\nReconciled Mart: {stale_txt}")
    if rec["last_run"]:
        last = rec["last_run"]
        print(f"  Last Run: {last['finished_at']} ({last['rows']} rows in {last['duration_ms']} ms)")
    for st_name, n in rec["status_counts"].items():
        print(f"  {st_name:<22} : {n:>5}")

    cov = data["coverage"]
    print("\nCoverage:")
    print(f"  Active Orders : {cov['active_orders']:,}")
    print(f"  Settled Orders: {cov['settled_orders']:,}")
    print(f"  Orphan Payouts: {cov['orphan_settlements']:,}")
    print(f"  Unmapped Lines: {cov['unmapped_lines']:,}")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    _ensure_migrated()
    merchant_id = _parse_merchant(args.merchant_id)
    files = [Path(f) for f in args.files]

    if not files:
        print("Error: No files specified for ingestion.", file=sys.stderr)
        return 1

    has_error = False
    with session_scope() as session:
        for file_path in files:
            if not file_path.is_file():
                print(f"Error: File not found: {file_path}", file=sys.stderr)
                has_error = True
                continue
            data = file_path.read_bytes()
            res = ingest_file(session, merchant_id, file_path.name, data)
            if res.status == "ingested":
                print(f"✓ {res.filename}: {res.report_type} ({res.rows} rows ingested)")
            elif res.status == "skipped_duplicate":
                print(f"⏭ {res.filename}: skipped duplicate (already ingested)")
            else:
                print(f"✗ {res.filename}: ERROR - {res.message}", file=sys.stderr)
                has_error = True

    return 1 if has_error else 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="reconciler-cli",
        description="Multi-Channel Fee & Margin Reconciler CLI",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Health
    p_health = subparsers.add_parser("health", help="Check database connection health")
    p_health.set_defaults(func=cmd_health)

    # Reconcile
    p_rec = subparsers.add_parser("reconcile", help="Rebuild fact_sku_margins")
    p_rec.add_argument("--merchant-id", "-m", help="Target merchant UUID (defaults to .env setting)")
    p_rec.add_argument("--from", dest="date_from", help="Start date (inclusive YYYY-MM-DD)")
    p_rec.add_argument("--to", dest="date_to", help="End date (inclusive YYYY-MM-DD)")
    p_rec.set_defaults(func=cmd_reconcile)

    # Status
    p_stat = subparsers.add_parser("status", help="Show pipeline and coverage status")
    p_stat.add_argument("--merchant-id", "-m", help="Target merchant UUID")
    p_stat.add_argument("--history", type=int, default=20, help="Number of run logs to inspect")
    p_stat.set_defaults(func=cmd_status)

    # Ingest
    p_ing = subparsers.add_parser("ingest", help="Ingest marketplace export files")
    p_ing.add_argument("files", nargs="+", help="Paths to CSV/XLSX export files")
    p_ing.add_argument("--merchant-id", "-m", help="Target merchant UUID")
    p_ing.set_defaults(func=cmd_ingest)

    args = parser.parse_args(argv)
    code = args.func(args)
    if code != 0:
        sys.exit(code)


if __name__ == "__main__":
    main()
