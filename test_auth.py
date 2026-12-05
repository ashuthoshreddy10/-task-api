from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from supabase_auth.errors import AuthApiError

from auth import set_supabase_client
from database import set_repository
from main import app
from test_api import SQLiteTestRepository


@pytest.fixture()
def auth_client(tmp_path):
    """TestClient with isolated SQLite repo and mocked Supabase client."""
    repo = SQLiteTestRepository(tmp_path / "auth_test_tasks.db")
    set_repository(repo)
    mock_supabase = MagicMock()
    set_supabase_client(mock_supabase)

    with TestClient(app) as client:
        yield client, mock_supabase

    set_supabase_client(None)
    set_repository(None)


def test_signup_missing_or_empty_fields_returns_400(auth_client):
    client, _ = auth_client

    r1 = client.post("/auth/signup", json={})
    assert r1.status_code == 400
    assert "error" in r1.json()

    r2 = client.post("/auth/signup", json={"email": "user@example.com"})
    assert r2.status_code == 400
    assert "error" in r2.json()

    r3 = client.post("/auth/signup", json={"email": "   ", "password": "secret"})
    assert r3.status_code == 400
    assert "error" in r3.json()

    r4 = client.post("/auth/signup", json={"email": "user@example.com", "password": ""})
    assert r4.status_code == 400
    assert "error" in r4.json()


def test_signup_success_returns_201_with_user(auth_client):
    client, mock_supabase = auth_client
    mock_supabase.auth.sign_up.return_value = SimpleNamespace(
        user={
            "id": "user-123",
            "email": "test@example.com",
            "created_at": "2026-12-05T10:00:00Z",
        }
    )

    resp = client.post(
        "/auth/signup",
        json={"email": "test@example.com", "password": "password123"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["user"]["id"] == "user-123"
    assert data["user"]["email"] == "test@example.com"
    mock_supabase.auth.sign_up.assert_called_once_with(
        {"email": "test@example.com", "password": "password123"}
    )


def test_login_missing_or_empty_fields_returns_400(auth_client):
    client, _ = auth_client

    r1 = client.post("/auth/login", json={})
    assert r1.status_code == 400
    assert "error" in r1.json()

    r2 = client.post("/auth/login", json={"email": "test@example.com", "password": ""})
    assert r2.status_code == 400
    assert "error" in r2.json()


def test_login_invalid_credentials_returns_401(auth_client):
    client, mock_supabase = auth_client
    mock_supabase.auth.sign_in_with_password.side_effect = AuthApiError(
        "Invalid login credentials", 400, "invalid_credentials"
    )

    resp = client.post(
        "/auth/login",
        json={"email": "test@example.com", "password": "wrongpassword"},
    )
    assert resp.status_code == 401
    assert resp.json() == {"error": "Invalid login credentials"}


def test_login_success_returns_200_with_tokens(auth_client):
    client, mock_supabase = auth_client
    mock_supabase.auth.sign_in_with_password.return_value = SimpleNamespace(
        session=SimpleNamespace(
            access_token="mock-access-jwt",
            refresh_token="mock-refresh-token",
        )
    )

    resp = client.post(
        "/auth/login",
        json={"email": "test@example.com", "password": "password123"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["access_token"] == "mock-access-jwt"
    assert data["refresh_token"] == "mock-refresh-token"


def test_public_info_returns_200_without_token(auth_client):
    client, _ = auth_client
    resp = client.get("/public/info")
    assert resp.status_code == 200
    assert resp.json() == {"message": "Welcome stranger! This info is public."}


def test_protected_profile_missing_or_malformed_token_returns_401(auth_client):
    client, _ = auth_client

    r_missing = client.get("/protected/profile")
    assert r_missing.status_code == 401
    assert r_missing.json() == {"error": "Access token required"}

    r_bad_scheme = client.get(
        "/protected/profile", headers={"Authorization": "Basic abc123"}
    )
    assert r_bad_scheme.status_code == 401
    assert r_bad_scheme.json() == {"error": "Access token required"}

    r_empty_token = client.get(
        "/protected/profile", headers={"Authorization": "Bearer   "}
    )
    assert r_empty_token.status_code == 401
    assert r_empty_token.json() == {"error": "Access token required"}


def test_protected_profile_invalid_or_tampered_token_returns_401(auth_client):
    client, mock_supabase = auth_client
    mock_supabase.auth.get_user.side_effect = AuthApiError(
        "invalid JWT", 401, "bad_jwt"
    )

    resp = client.get(
        "/protected/profile", headers={"Authorization": "Bearer tampered.jwt.token"}
    )
    assert resp.status_code == 401
    assert resp.json() == {"error": "Invalid or expired token"}
    mock_supabase.auth.get_user.assert_called_once_with("tampered.jwt.token")


def test_protected_profile_valid_token_returns_safe_user_metadata(auth_client):
    client, mock_supabase = auth_client
    mock_supabase.auth.get_user.return_value = SimpleNamespace(
        user={
            "id": "user-123",
            "email": "test@example.com",
            "created_at": "2026-12-05T10:00:00Z",
            "app_metadata": {"provider": "email"},
            "aud": "authenticated",
        }
    )

    resp = client.get(
        "/protected/profile", headers={"Authorization": "Bearer valid.jwt.token"}
    )
    assert resp.status_code == 200
    assert resp.json() == {
        "user": {
            "id": "user-123",
            "email": "test@example.com",
            "created_at": "2026-12-05T10:00:00Z",
        }
    }
    mock_supabase.auth.get_user.assert_called_once_with("valid.jwt.token")


def test_protected_dashboard_reuses_auth_dependency(auth_client):
    client, mock_supabase = auth_client

    r_no_token = client.get("/protected/dashboard")
    assert r_no_token.status_code == 401
    assert r_no_token.json() == {"error": "Access token required"}

    mock_supabase.auth.get_user.side_effect = AuthApiError(
        "invalid JWT", 401, "bad_jwt"
    )
    r_bad = client.get(
        "/protected/dashboard", headers={"Authorization": "Bearer bad.token"}
    )
    assert r_bad.status_code == 401
    assert r_bad.json() == {"error": "Invalid or expired token"}

    mock_supabase.auth.get_user.side_effect = None
    mock_supabase.auth.get_user.return_value = SimpleNamespace(
        user={
            "id": "user-123",
            "email": "test@example.com",
            "created_at": "2026-12-05T10:00:00Z",
        }
    )
    r_ok = client.get(
        "/protected/dashboard", headers={"Authorization": "Bearer valid.jwt.token"}
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["user"]["email"] == "test@example.com"


def test_logout_requires_auth_and_returns_204(auth_client):
    client, mock_supabase = auth_client

    r_unauth = client.post("/auth/logout")
    assert r_unauth.status_code == 401
    assert r_unauth.json() == {"error": "Access token required"}

    mock_supabase.auth.get_user.return_value = SimpleNamespace(
        user={
            "id": "user-123",
            "email": "test@example.com",
            "created_at": "2026-12-05T10:00:00Z",
        }
    )
    r_ok = client.post(
        "/auth/logout", headers={"Authorization": "Bearer valid.jwt.token"}
    )
    assert r_ok.status_code == 204
    assert r_ok.content == b""
    mock_supabase.auth.sign_out.assert_called_once()


def test_logout_failure_does_not_leak_token(auth_client):
    client, mock_supabase = auth_client
    secret_token = "super.secret.jwt.value"
    mock_supabase.auth.get_user.return_value = SimpleNamespace(
        user={"id": "user-123", "email": "test@example.com", "created_at": "2026-12-05T10:00:00Z"}
    )
    mock_supabase.auth.sign_out.side_effect = RuntimeError("sign_out failed")

    resp = client.post(
        "/auth/logout", headers={"Authorization": f"Bearer {secret_token}"}
    )
    assert resp.status_code == 503
    assert secret_token not in resp.text


def test_openapi_has_http_bearer_security_scheme(auth_client):
    client, _ = auth_client
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    schema = resp.json()

    schemes = schema.get("components", {}).get("securitySchemes", {})
    assert "HTTPBearer" in schemes
    assert schemes["HTTPBearer"]["type"] == "http"
    assert schemes["HTTPBearer"]["scheme"] == "bearer"

    assert {"HTTPBearer": []} in schema["paths"]["/protected/profile"]["get"]["security"]
    assert {"HTTPBearer": []} in schema["paths"]["/protected/dashboard"]["get"]["security"]
    assert {"HTTPBearer": []} in schema["paths"]["/auth/logout"]["post"]["security"]
    assert "security" not in schema["paths"]["/public/info"]["get"]
