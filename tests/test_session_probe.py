from fastapi.testclient import TestClient
from notice2action.api.server import app
from notice2action.auth.auth_service import auth_service


def test_session_probe_unauthenticated_returns_200_while_me_stays_401():
    client = TestClient(app)
    r_sess = client.get("/api/auth/session")
    assert r_sess.status_code == 200
    assert r_sess.json() == {"authenticated": False, "user": None}

    r_me = client.get("/api/auth/me")
    assert r_me.status_code == 401


def test_session_probe_expired_token_returns_unauthenticated_while_me_stays_401():
    client = TestClient(app)
    headers = {"Authorization": "Bearer expired-or-invalid-token-123"}
    r_sess = client.get("/api/auth/session", headers=headers)
    assert r_sess.status_code == 200
    assert r_sess.json() == {"authenticated": False, "user": None}

    r_me = client.get("/api/auth/me", headers=headers)
    assert r_me.status_code == 401


def test_session_probe_authenticated_returns_user_profile(monkeypatch):
    fake_user = {
        "id": "user-test-1",
        "email": "citizen@example.com",
        "name": "Test Citizen",
        "created_at": "2026-12-21T00:00:00Z",
    }
    monkeypatch.setattr(auth_service, "get_user_by_session_token", lambda tok: fake_user if tok == "valid-tok" else None)

    client = TestClient(app)
    r_sess = client.get("/api/auth/session", headers={"Authorization": "Bearer valid-tok"})
    assert r_sess.status_code == 200
    body = r_sess.json()
    assert body["authenticated"] is True
    assert body["user"]["id"] == "user-test-1"
    assert body["user"]["email"] == "citizen@example.com"
    assert body["user"]["is_guest"] is False
