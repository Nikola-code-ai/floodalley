.DEFAULT_GOAL := help

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

dev: ## Start local backing services (Postgres/PostGIS, Redis, MinIO, MLflow)
	docker compose up -d --build
	docker compose ps

down: ## Stop local services (keeps data volumes)
	docker compose down

nuke: ## Stop local services AND delete data volumes
	docker compose down -v

logs: ## Tail service logs
	docker compose logs -f --tail=100

install: ## Install python deps (incl. dev) into .venv
	uv sync --group dev --all-extras

k8s-up: ## Create/refresh the local kind cluster and deploy everything (API: http://localhost:8088)
	bash scripts/k8s-local.sh

k8s-status: ## Show pods, cronjobs, and recent jobs in the floodalley namespace
	kubectl -n floodalley get pods,cronjobs,jobs --sort-by=.metadata.creationTimestamp

k8s-down: ## Delete the kind cluster entirely
	kind delete cluster --name floodalley

api: ## Run the API with reload (http://localhost:8010)
	uv run floodalley api

web: ## Run the web dev server (http://localhost:5173)
	cd web && npm install && npm run dev

fmt: ## Auto-format
	uv run ruff format .
	uv run ruff check --fix .

lint: ## Lint (no changes)
	uv run ruff format --check .
	uv run ruff check .

type: ## Type-check src/
	uv run mypy

test: ## Run unit tests (no live API calls, ever)
	uv run pytest

check: lint type test ## Everything CI runs

.PHONY: help dev down nuke logs install api web fmt lint type test check
