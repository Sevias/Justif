.PHONY: up down check check-backend check-frontend user

up:  ## Start the whole stack on http://localhost:8080
	docker compose up -d --build

down:
	docker compose down

user:  ## Create the owner account: make user EMAIL=you@example.com ORG="Ma société"
	docker compose exec api justif-api create-user --email "$(EMAIL)" --org "$(ORG)"

check: check-backend check-frontend  ## Same checks as CI (needs `docker compose up -d db storage`)

check-backend:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest -q

check-frontend:
	cd frontend && npm run lint && npm test && npm run build
