.PHONY: help test lint check deploy deploy-quick status logs logs-web backup run-api run-web cli-status cli-reconcile cli-health cron-status cron-install cron-uninstall

help:
	@echo "Available make commands for Margin Reconciler:"
	@echo "  make test          Run pytest suite"
	@echo "  make lint          Run ruff code linter"
	@echo "  make check         Run both lint and test"
	@echo "  make deploy        Full deploy: pre-flight checks, backup, sync, restart, healthcheck"
	@echo "  make deploy-quick  Fast deploy: skip tests and linting"
	@echo "  make status        Check production systemd services and API health"
	@echo "  make logs          Tail recent API logs on server"
	@echo "  make logs-web      Tail recent Streamlit dashboard logs on server"
	@echo "  make backup        Snapshot remote SQLite database and download locally"
	@echo "  make cli-status    Show pipeline status on remote production database"
	@echo "  make cli-reconcile Re-run reconciliation on remote production database"
	@echo "  make cli-health    Verify database connection health on remote server"
	@echo "  make cron-status   Check automated daily reconciliation cron job"
	@echo "  make cron-install  Install automated daily reconciliation cron job on server"
	@echo "  make cron-uninstall Remove automated reconciliation cron job"
	@echo "  make run-api       Run local FastAPI development server on :8000"
	@echo "  make run-web       Run local Streamlit dashboard on :8501"

test:
	uv run pytest

lint:
	uv run ruff check .

check: lint test

deploy:
	./deploy/deploy.sh

deploy-quick:
	./deploy/deploy.sh --quick

status:
	./deploy/remote.sh status

logs:
	./deploy/remote.sh logs api

logs-web:
	./deploy/remote.sh logs web

backup:
	./deploy/remote.sh backup download

cli-status:
	./deploy/remote.sh cli status

cli-reconcile:
	./deploy/remote.sh cli reconcile

cli-health:
	./deploy/remote.sh cli health

cron-status:
	./deploy/remote.sh cron status

cron-install:
	./deploy/remote.sh cron install

cron-uninstall:
	./deploy/remote.sh cron uninstall

run-api:
	uv run uvicorn reconciler_app.api.main:app --reload

run-web:
	uv run streamlit run reconciler_app/app.py
