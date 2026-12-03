.PHONY: demo live test down demo-local live-local data

demo:
	DEMO_MODE=cached INJECT_FAULT=true docker compose up --build

live:
	DEMO_MODE= INJECT_FAULT=false docker compose up --build

down:
	docker compose down

test:
	pytest -v
	cd frontend && npm run build

data:
	python backend/app/backtest/generate_data.py
	cd backend && python -m app.ingest.generate_injection_pdf

demo-local:
	cd backend && DEMO_MODE=cached INJECT_FAULT=true uvicorn app.api.main:app --host 127.0.0.1 --port 8000 &
	cd frontend && npm run dev

live-local:
	cd backend && DEMO_MODE= INJECT_FAULT=false uvicorn app.api.main:app --host 127.0.0.1 --port 8000 &
	cd frontend && npm run dev
