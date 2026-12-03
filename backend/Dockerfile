FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True

WORKDIR /app/backend

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend /app/backend
COPY data /app/data

EXPOSE 8000

CMD ["sh", "-c", "python -c \"from app.backtest.generate_data import DEFAULT_OUTPUT_PATH, write_synthetic_csv; DEFAULT_OUTPUT_PATH.exists() or write_synthetic_csv()\" && uvicorn app.api.main:app --host 0.0.0.0 --port 8000"]
