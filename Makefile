.PHONY: up down build seed logs test-frontend test-backend lint prod-up prod-down prod-logs security help

# ============================================================================
# SRP - Makefile
# Development and production shortcuts
# ============================================================================

# --- Development ---

up: ## Start all services (development)
	docker compose up --build -d

down: ## Stop all services (development)
	docker compose down

build: ## Build all images (development)
	docker compose build

seed: ## Seed OSM road network (synthetic grid)
	docker compose exec backend python seed_osm.py --synthetic --dist-m 800

logs: ## Follow backend logs (development)
	docker compose logs -f backend

test-backend: ## Run backend unit tests
	docker compose exec backend pip install -q pytest pytest-asyncio >/dev/null 2>&1 || true
	docker compose exec backend pytest tests/ -v

lint: ## Lint backend and frontend
	@echo "Backend lint (compile check):"
	python -m py_compile backend/app/main.py backend/app/models/schemas.py backend/app/services/*.py backend/app/api/*.py backend/tests/*.py backend/seed_osm.py
	@echo "Frontend type check:"
	cd frontend && npx tsc --noEmit

# --- Production ---

prod-up: ## Start all services (production)
	docker compose -f docker-compose.prod.yml up -d --build

prod-down: ## Stop all services (production)
	docker compose -f docker-compose.prod.yml down

prod-logs: ## Follow backend logs (production)
	docker compose -f docker-compose.prod.yml logs -f backend

prod-status: ## Check production service status
	docker compose -f docker-compose.prod.yml ps

prod-seed: ## Seed OSM road network (production)
	docker compose -f docker-compose.prod.yml exec backend python seed_osm.py --synthetic --dist-m 800

# --- Security ---

security: ## Run security scans
	@echo "Python dependency scan:"
	pip install safety >/dev/null 2>&1 && safety check || true
	@echo "Frontend dependency scan:"
	cd frontend && npm audit --production || true

# --- Help ---

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-22s\033[0m %s\n", $$1, $$2}'
