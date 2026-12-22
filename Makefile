# Common tasks. Everything except up, down, and prod-up needs the stack running (make up).
COMPOSE ?= docker compose
BACKEND = $(COMPOSE) exec backend
FRONTEND = $(COMPOSE) exec frontend

.DEFAULT_GOAL := help
.PHONY: help up down logs test lint format migrate revision seed prod-up

help: ## Show this help
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  %-10s %s\n", $$1, $$2}'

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
