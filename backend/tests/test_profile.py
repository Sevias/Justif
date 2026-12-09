"""Profile: password change, other sessions, organization."""

from fastapi.testclient import TestClient

from justif_api.main import app
from tests.test_upload import PASSWORD, logged_in  # noqa: F401 (fixture)

NEW = "un-nouveau-mot-de-passe"


def test_change_password_signs_out_other_devices(logged_in: TestClient, owner: str) -> None:  # noqa: F811
    other = TestClient(app)
    other.post("/api/auth/login", json={"email": owner, "password": PASSWORD})
    assert logged_in.get("/api/auth/profile").json()["other_sessions"] == 1

    bad = logged_in.put(
        "/api/auth/password", json={"current_password": "faux", "new_password": NEW}
    )
    assert bad.status_code == 400 and bad.json()["detail"] == "Mot de passe actuel incorrect"
    short = logged_in.put(
        "/api/auth/password", json={"current_password": PASSWORD, "new_password": "court"}
    )
    assert short.status_code == 400

    ok = logged_in.put(
        "/api/auth/password", json={"current_password": PASSWORD, "new_password": NEW}
    )
    assert ok.status_code == 200 and ok.json()["other_sessions"] == 0
    assert logged_in.get("/api/auth/me").status_code == 200  # this browser stays signed in
    assert other.get("/api/auth/me").status_code == 401
    fresh = TestClient(app)
    assert (
        fresh.post("/api/auth/login", json={"email": owner, "password": PASSWORD}).status_code
        == 401
    )
    assert fresh.post("/api/auth/login", json={"email": owner, "password": NEW}).status_code == 200


def test_organization_settings(logged_in: TestClient) -> None:  # noqa: F811
    res = logged_in.put(
        "/api/auth/organization", json={"name": "Lalulu SARL", "vat_number": "lu 1234 5613"}
    )
    assert res.status_code == 200, res.text
    assert (res.json()["organization_name"], res.json()["organization_vat"]) == (
        "Lalulu SARL",
        "LU12345613",
    )
    assert logged_in.get("/api/auth/me").json()["organization"]["name"] == "Lalulu SARL"
    assert (
        logged_in.put(
            "/api/auth/organization", json={"name": "X", "vat_number": "LU12345678"}
        ).status_code
        == 400
    )
