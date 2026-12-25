from app.routers.auth import hash_password, verify_password


def test_passlib_bcrypt_compatibility():
    hashed = hash_password("compat-check-123")
    assert hashed != "compat-check-123"
    assert verify_password("compat-check-123", hashed) is True
    assert verify_password("wrong", hashed) is False


def test_health_check(client):
    res = client.get("/")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_register_and_duplicate_email(client):
    payload = {"email": "alice@example.com", "password": "secretpassword"}
    res1 = client.post("/auth/register", json=payload)
    assert res1.status_code == 200
    assert res1.json() == {"message": "User registered"}

    res2 = client.post("/auth/register", json=payload)
    assert res2.status_code == 400
    assert res2.json()["detail"] == "Email already exists"


def test_login_success_and_failure(client):
    client.post(
        "/auth/register",
        json={"email": "bob@example.com", "password": "mypassword"},
    )

    ok_res = client.post(
        "/auth/login",
        json={"email": "bob@example.com", "password": "mypassword"},
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert "access_token" in body
    assert body["token_type"] == "bearer"

    bad_res = client.post(
        "/auth/login",
        json={"email": "bob@example.com", "password": "wrongpassword"},
    )
    assert bad_res.status_code == 401
    assert bad_res.json()["detail"] == "Invalid credentials"


def test_protected_routes_require_valid_token(client):
    no_auth = client.get("/posts/me")
    assert no_auth.status_code in (401, 403)

    bad_auth = client.get(
        "/posts/me",
        headers={"Authorization": "Bearer not-a-valid-jwt"},
    )
    assert bad_auth.status_code == 401
