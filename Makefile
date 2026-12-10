.PHONY: install web run dev test lint format

install:
	uv sync
	cd web && npm install

web:
	cd web && npm run build

run: web
	uv run finanz

dev:
	@echo "Backend: http://127.0.0.1:8765  |  Frontend (Hot Reload): http://127.0.0.1:5173"
	uv run uvicorn finanz.main:app --host 127.0.0.1 --port 8765 --reload & \
	cd web && npm run dev; kill %1

test: web
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .
	cd web && npm run typecheck

format:
	uv run ruff format .
	uv run ruff check --fix .
