"""Tests for FastAPI /health endpoint."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import app


def test_health_endpoint() -> None:
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "circular-to-live-rule",
        "version": "0.1.0",
    }
