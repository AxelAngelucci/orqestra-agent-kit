.DEFAULT_GOAL := help
PYTEST := uv run pytest -q
RUFF := uv run ruff
MYPY := uv run mypy src
COMPOSE := docker compose -f deploy/docker-compose.yml

.PHONY: help install env test evals lint typecheck format run-api run-worker compose-up compose-down

help: ## Show the available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "%-14s %s\n", $$1, $$2}'

install: ## Install dependencies and the project (uv sync)
	uv sync

env: ## Create .env from config/env.example (never overwrites an existing .env)
	@test -f .env && echo ".env already exists, leaving it untouched" || cp config/env.example .env

test: ## Run the test suite
	$(PYTEST)

evals: ## Run the golden and red-team evaluation cases (offline)
	uv run python -m agent_kit.guardrails.evals config/evals

lint: ## Lint with ruff
	$(RUFF) check .

typecheck: ## Type-check the source tree with mypy
	$(MYPY)

format: ## Format the code with ruff
	$(RUFF) format .

run-api: ## Run the FastAPI gateway locally with reload
	uv run uvicorn agent_kit.gateway.main:app --reload --host 0.0.0.0 --port 8000

run-worker: ## Run the queue worker locally
	uv run python -m agent_kit.worker

compose-up: ## Build and start api + worker + postgres + redis
	$(COMPOSE) up --build -d

compose-down: ## Stop the compose stack
	$(COMPOSE) down
