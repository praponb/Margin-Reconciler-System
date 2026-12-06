from __future__ import annotations

import contextlib

import pytest

from reconciler_app import cli
from reconciler_app.db.connection import make_session_factory
from reconciler_app.tests.conftest import FIXTURES
from reconciler_app.tests.test_persistence import MARKETPLACE_FILES, _load_master_data

MID = "00000000-0000-0000-0000-000000000001"


@pytest.fixture
def patch_cli_db(db_engine, monkeypatch):
    factory = make_session_factory(db_engine)

    @contextlib.contextmanager
    def _test_session_scope():
        session = factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    monkeypatch.setattr(cli, "get_engine", lambda *_: db_engine)
    monkeypatch.setattr(cli, "session_scope", _test_session_scope)


def test_cli_health(capsys, patch_cli_db):
    cli.main(["health"])
    captured = capsys.readouterr()
    assert "Database connection: OK" in captured.out


def test_cli_status(capsys, patch_cli_db):
    cli.main(["status", "-m", MID])
    captured = capsys.readouterr()
    assert f"Pipeline Status for Merchant {MID}" in captured.out
    assert "Stages:" in captured.out
    assert "Coverage:" in captured.out


def test_cli_ingest_and_reconcile(capsys, db_engine, patch_cli_db):
    factory = make_session_factory(db_engine)
    with factory() as session:
        _load_master_data(session)

    # Ingest single file
    sample_file = str(FIXTURES / "shopee_orders_th.csv")
    cli.main(["ingest", sample_file, "-m", MID])
    captured = capsys.readouterr()
    assert "✓ shopee_orders_th.csv: SHOPEE_ORDER" in captured.out

    # Duplicate ingestion skips
    cli.main(["ingest", sample_file, "-m", MID])
    captured = capsys.readouterr()
    assert "skipped duplicate" in captured.out

    # Ingest remaining files
    all_files = [str(FIXTURES / f) for f in MARKETPLACE_FILES if f != "shopee_orders_th.csv"]
    cli.main(["ingest", *all_files, "-m", MID])
    capsys.readouterr()

    # Reconcile
    cli.main(["reconcile", "-m", MID])
    captured = capsys.readouterr()
    assert "Successfully reconciled 11 order line(s)." in captured.out
    assert "SHIPPING_OVERCHARGE" in captured.out


def test_cli_reconcile_with_date_filter(capsys, patch_cli_db):
    cli.main(["reconcile", "-m", MID, "--from", "2024-01-01", "--to", "2024-12-31"])
    captured = capsys.readouterr()
    assert "2024-01-01 to 2024-12-31" in captured.out


def test_cli_invalid_date_format():
    with pytest.raises(SystemExit):
        cli.main(["reconcile", "-m", MID, "--from", "invalid-date"])


def test_cli_invalid_date_range():
    with pytest.raises(SystemExit):
        cli.main(["reconcile", "-m", MID, "--from", "2026-05-10", "--to", "2026-05-01"])


def test_cli_invalid_merchant():
    with pytest.raises(SystemExit):
        cli.main(["status", "-m", "not-a-uuid"])


def test_cli_ingest_missing_file():
    with pytest.raises(SystemExit):
        cli.main(["ingest", "non_existent_file.csv", "-m", MID])


def test_cli_auto_migrates_fresh_file_database(tmp_path, monkeypatch, capsys):
    from reconciler_app.core.config import Settings
    from reconciler_app.db.connection import make_engine

    db_url = f"sqlite:///{tmp_path / 'fresh_cli.db'}"
    engine = make_engine(db_url)
    try:
        monkeypatch.setattr(cli, "get_settings", lambda: Settings(database_url=db_url, auto_migrate=True))
        monkeypatch.setattr(cli, "get_engine", lambda *_: engine)
        cli.main(["status", "-m", MID])
        captured = capsys.readouterr()
        assert f"Pipeline Status for Merchant {MID}" in captured.out
    finally:
        engine.dispose()
