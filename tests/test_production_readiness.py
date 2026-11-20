import pytest
from pymongo.errors import ServerSelectionTimeoutError

from app import main
from app.config import Settings, settings


def test_configured_cors_origin_is_allowed(api_client):
    for origin in settings.CORS_ORIGINS:
        response = api_client.options(
            "/api/auth/dev",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
            },
        )

        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin


def test_unconfigured_cors_origin_is_not_allowed(api_client):
    response = api_client.options(
        "/api/auth/dev",
        headers={
            "Origin": "https://blocked.invalid",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert "access-control-allow-origin" not in response.headers


def test_health_checks_database_and_liveness_does_not(api_client):
    health = api_client.get("/api/health")
    live = api_client.get("/api/health/live")

    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert health.json()["db"] == "mongomock"
    assert live.status_code == 200
    assert live.json() == {"ok": True}


def test_readiness_returns_503_when_database_is_unavailable(api_client, monkeypatch):
    class BrokenCollection:
        async def count_documents(self, _query):
            raise ServerSelectionTimeoutError("database unavailable")

    class BrokenDatabase:
        users = BrokenCollection()

    async def broken_get_db():
        return BrokenDatabase()

    monkeypatch.setattr(main, "get_db", broken_get_db)
    response = api_client.get("/api/health")

    assert response.status_code == 503
    assert response.json()["detail"] == "Database is not ready"


def test_production_validation_rejects_demo_auth_and_database():
    candidate = Settings()
    candidate.APP_ENV = "production"
    candidate.MONGODB_URI = "mongomock://demo"
    candidate.AUTH_DEV_MODE = True
    candidate.AUTH_DISABLED = False
    candidate.JWT_SECRET = "test-secret-with-more-than-32-characters"
    candidate.GOOGLE_CLIENT_ID = "web-client-id"
    candidate.GOOGLE_CLIENT_IDS = []
    candidate.MEMBERS_WEB_GOOGLE_CLIENT_ID = ""
    candidate.MASTER_ADMIN_EMAILS = ["owner@rowdysden.in"]
    candidate.CORS_ORIGINS = ["https://app.rowdysden.in"]
    candidate.APP_PUBLIC_URL = "https://app.rowdysden.in"

    with pytest.raises(RuntimeError, match="MONGODB_URI.*AUTH_DEV_MODE"):
        candidate.validate_production()


def test_production_validation_accepts_complete_configuration():
    candidate = Settings()
    candidate.APP_ENV = "production"
    candidate.MONGODB_URI = "mongodb+srv://cluster.mongodb.net"
    candidate.AUTH_DEV_MODE = False
    candidate.AUTH_DISABLED = False
    candidate.JWT_SECRET = "a-unique-production-secret-0123456789"
    candidate.GOOGLE_CLIENT_ID = "rowdys-den-web-client"
    candidate.GOOGLE_CLIENT_IDS = []
    candidate.MEMBERS_WEB_GOOGLE_CLIENT_ID = ""
    candidate.MASTER_ADMIN_EMAILS = ["owner@rowdysden.in"]
    candidate.CORS_ORIGINS = ["https://app.rowdysden.in"]
    candidate.APP_PUBLIC_URL = "https://app.rowdysden.in"

    candidate.validate_production()
