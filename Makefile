.PHONY: up down build logs shell lint format test migrate seed help

# Default target
help:
	@echo ""
	@echo "FinEventa API -- Make targets"
	@echo ""
	@echo "  up        Start all services (postgres, redis, api, worker)"
	@echo "  down      Stop and remove containers"
	@echo "  build     Rebuild Docker images"
	@echo "  logs      Tail all service logs"
	@echo "  shell     Open a bash shell in the api container"
	@echo ""
	@echo "  lint      Run ruff lint check (no fix)"
	@echo "  format    Run ruff format + lint with auto-fix"
	@echo "  typecheck Run mypy strict type-check"
	@echo "  test      Run all tests (unit + integration)"
	@echo "  test-unit Run only unit tests (fast)"
	@echo "  coverage  Run tests and open HTML coverage report"
	@echo ""
	@echo "  migrate   Apply pending Alembic migrations (upgrade head)"
	@echo "  migrate-down  Roll back one migration step"
	@echo "  seed      Run seed_companies.py script (BIST 100)"
	@echo ""

# -----------------------------------------------------------------------
# Docker Compose
# -----------------------------------------------------------------------
up:
	docker-compose up -d

down:
	docker-compose down

build:
	docker-compose build --no-cache

logs:
	docker-compose logs -f

shell:
	docker-compose exec api bash

# -----------------------------------------------------------------------
# Code quality (run inside api/ so pyproject.toml is picked up)
# -----------------------------------------------------------------------
lint:
	cd api && ruff check .

format:
	cd api && ruff format . && ruff check . --fix

typecheck:
	cd api && mypy app/

# -----------------------------------------------------------------------
# Tests
# -----------------------------------------------------------------------
test:
	cd api && pytest tests/unit/ tests/integration/ -q

test-unit:
	cd api && pytest tests/unit/ -q

coverage:
	cd api && pytest tests/unit/ tests/integration/ --cov=app --cov-report=html -q
	open api/htmlcov/index.html

# -----------------------------------------------------------------------
# Database
# -----------------------------------------------------------------------
migrate:
	docker-compose exec api alembic upgrade head

migrate-down:
	docker-compose exec api alembic downgrade -1

seed:
	docker-compose exec api python scripts/seed_companies.py
