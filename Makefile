# Common tasks. test, lint, format, migrate, revision, and seed need the Docker stack
# running (make up).
COMPOSE ?= docker compose
BACKEND = $(COMPOSE) exec backend
FRONTEND = $(COMPOSE) exec frontend
LOCK = uv pip compile pyproject.toml --quiet --upgrade --universal --python-version 3.12 \
	--generate-hashes --no-annotate --custom-compile-command "make lock"

.DEFAULT_GOAL := help
.PHONY: help dev vocals check lock lock-separator licenses up down logs test lint format migrate revision seed prod-up

help: ## Show this help
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  %-10s %s\n", $$1, $$2}'

dev: ## Set up and start the studio without Docker
	python3 scripts/dev.py

vocals: ## Install the optional vocal separation (asks before downloading)
	python3 scripts/setup_vocals.py

check: ## Start the studio with an empty data folder, test it, and stop
	python3 scripts/dev.py --check

lock: ## Update the backend lock files after changing pyproject.toml (needs uv)
	cd backend && $(LOCK) -o requirements.lock
	cd backend && $(LOCK) --extra dev -o requirements-dev.lock

lock-separator: ## Update the lock file of vocal separation (needs uv)
	cd backend/separator && uv pip compile requirements.in --override overrides.txt --quiet \
		--upgrade --universal --python-version 3.12 --generate-hashes --no-annotate \
		--custom-compile-command "make lock-separator" -o requirements.lock
	cd backend/separator && uv pip compile requirements.in --override overrides.txt --quiet \
		--constraint requirements.lock --torch-backend cpu \
		--universal --python-version 3.13 --generate-hashes --no-annotate \
		--custom-compile-command "make lock-separator" -o requirements-docker.lock

licenses: ## List the licenses of all installed dependencies
	backend/.venv/bin/python scripts/licenses.py

up: ## Build and start the dev stack in the background
	$(COMPOSE) up --build -d
	@echo "Frontend: http://localhost:5173  API docs: http://localhost:8000/docs"

down: ## Stop the dev stack (your data in backend/data is kept)
	$(COMPOSE) down $(if $(v),-v)

logs: ## Follow logs from all services
	$(COMPOSE) logs -f

test: ## Run the backend tests
	$(BACKEND) pytest

lint: ## Lint and type-check backend and frontend
	$(BACKEND) ruff check .
	$(BACKEND) ruff format --check .
	$(BACKEND) mypy app
	$(FRONTEND) npm run lint
	$(FRONTEND) npm run format:check
	$(FRONTEND) npm run typecheck

format: ## Auto-format backend and frontend code
	$(BACKEND) ruff check --fix .
	$(BACKEND) ruff format .
	$(FRONTEND) npm run format

migrate: ## Apply database migrations
	$(BACKEND) alembic upgrade head

revision: ## Create a migration from model changes: make revision m="add tracks"
	@test -n "$(m)" || (echo 'Usage: make revision m="describe the change"' && exit 1)
	$(BACKEND) alembic revision --autogenerate -m "$(m)"

seed: ## Create a demo project (and the starter kit demo user)
	$(BACKEND) python -m app.seed

prod-up: ## Build and start the production stack on http://localhost:8080
	$(COMPOSE) -f docker-compose.prod.yml up --build -d
