.PHONY: env db test lint seed seed-local bench api web test-web

env:
	cd backend && uv run scx init-env

db:
	docker compose up -d --wait postgres

test:
	cd backend && uv run pytest

lint:
	cd backend && uv run ruff check . ../evaluation && uv run mypy supplychainx ../evaluation

# Containers: run after `docker compose up -d --build`.
seed:
	docker compose run --rm api sh -c "alembic upgrade head && scx seed && scx train"
	docker compose up -d api

# Local development, without containers for the API and web.
seed-local:
	cd backend && uv run alembic upgrade head && uv run scx seed && uv run scx train

bench:
	cd backend && PYTHONPATH=.:.. uv run python -m evaluation.run

api:
	cd backend && uv run uvicorn --factory supplychainx.api.main:create_app --port 8020

web:
	cd web && pnpm dev

test-web:
	cd web && pnpm test && pnpm typecheck && pnpm build
