"""Tests for ALPHA FastAPI HTTP Routes"""
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_healthz_endpoint():
    """Root health check should return status ok."""
    response = client.get("/healthz")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "ALPHA"


def test_api_health_endpoint():
    """API v1 health check should return healthy status."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "ALPHA"


def test_desktop_actions_endpoint():
    """Desktop actions endpoint should return available actions."""
    response = client.get("/api/v1/desktop/actions")
    assert response.status_code == 200
    data = response.json()
    assert "actions" in data
    assert isinstance(data["actions"], list)


def test_config_endpoint_sanitization():
    """Config endpoint should return config without exposing raw secrets."""
    response = client.get("/api/v1/config")
    assert response.status_code == 200
    data = response.json()
    assert "system" in data
    assert "llm" in data
    assert "primary" in data["llm"]
    # Ensure api keys are stripped from response
    assert "api_key" not in data["llm"]["primary"]
