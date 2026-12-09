.PHONY: up down build seed logs test-frontend test-backend lint

up: ## Start all services
	docker compose up --build -d

down: ## Stop all services
	docker compose down

build: ## Build all images
	docker compose build

seed: ## Seed OSM road network (synthetic grid)
	docker compose exec backend python seed_osm.py --synthetic --dist-m 800

logs: ## Follow backend logs
	docker compose logs -f backend

test-backend: ## Run backend unit tests
	docker compose exec backend pip install -q pytest pytest-asyncio >/dev/null 2>&1 || true
	docker compose exec backend pytest tests/ -v

lint: ## Lint backend and frontend
	@echo "Backend lint (compile check):"
	python -m py_compile backend/app/main.py backend/app/models/schemas.py backend/app/services/*.py backend/app/api/*.py backend/tests/*.py backend/seed_osm.py
	@echo "Frontend type check:"
	cd frontend && npx tsc --noEmit

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-22s\033[0m %s\n", $$1, $$2}'
