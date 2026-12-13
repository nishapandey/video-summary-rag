.PHONY: up down logs api web db-only migrate

up:
	docker compose up --build

down:
	docker compose down

logs:
	docker compose logs -f

db-only:
	docker compose up db

api:
	cd backend && uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

web:
	cd frontend && npm run dev
