from fastapi.testclient import TestClient

from tests.conftest import PASSWORD


def test_health(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"database": True, "storage": True}


def test_me_requires_login(client: TestClient) -> None:
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/documents").status_code == 401


def test_login_wrong_password(client: TestClient, owner: str) -> None:
    r = client.post("/api/auth/login", json={"email": owner, "password": "faux-mot-de-passe"})
    assert r.status_code == 401
    assert "justif_session" not in r.cookies


def test_login_unknown_user(client: TestClient) -> None:
    r = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": PASSWORD})
    assert r.status_code == 401


def test_login_me_logout(client: TestClient, owner: str) -> None:
    r = client.post("/api/auth/login", json={"email": " OWNER@example.com ", "password": PASSWORD})
    assert r.status_code == 200
    assert r.json()["organization"]["name"] == "Lalulu Test"
    assert r.json()["role"] == "owner"

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == owner

    assert client.get("/api/documents").json() == []

    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_forged_cookie_rejected(client: TestClient, owner: str) -> None:
    client.cookies.set("justif_session", "not-a-real-token")
    assert client.get("/api/auth/me").status_code == 401
