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


def test_cookie_auth_me_refresh_rotation_reuse_logout_and_csrf(client):
    client.post(
        "/auth/register",
        json={"email": "cookie@example.com", "password": "pw123"},
    )
    login_res = client.post(
        "/auth/login",
        json={"email": "cookie@example.com", "password": "pw123"},
    )
    assert login_res.status_code == 200
    assert login_res.json()["user"]["email"] == "cookie@example.com"

    set_cookies = login_res.headers.get_list("set-cookie")
    assert any("access_token=" in c and "HttpOnly" in c and "samesite=lax" in c.lower() for c in set_cookies)
    assert any("refresh_token=" in c and "HttpOnly" in c and "samesite=lax" in c.lower() for c in set_cookies)

    # /auth/me works via HttpOnly cookie
    me_res = client.get("/auth/me")
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "cookie@example.com"

    # CSRF Origin check rejects mismatched Origin on cookie-authenticated POST
    csrf_bad = client.post(
        "/auth/logout",
        headers={"Origin": "https://evil.example.com"},
    )
    assert csrf_bad.status_code == 403

    # Capture old refresh_token before rotation
    old_refresh = client.cookies.get("refresh_token")
    old_access = client.cookies.get("access_token")

    # Rotate refresh token
    ref_res = client.post("/auth/refresh")
    assert ref_res.status_code == 200
    new_refresh = client.cookies.get("refresh_token")
    assert new_refresh and new_refresh != old_refresh

    # Reusing the old refresh token revokes the entire family
    client.cookies.set("refresh_token", old_refresh)
    reuse_res = client.post("/auth/refresh")
    assert reuse_res.status_code == 401
    assert reuse_res.json()["detail"] == "Refresh token revoked"

    # Even the previously rotated new_refresh is now rejected
    client.cookies.set("refresh_token", new_refresh)
    revoked_res = client.post("/auth/refresh")
    assert revoked_res.status_code == 401

    # Re-login and test /auth/logout revokes access jti
    client.post("/auth/login", json={"email": "cookie@example.com", "password": "pw123"})
    bearer_tok = client.cookies.get("access_token")
    logout_res = client.post("/auth/logout")
    assert logout_res.status_code == 200

    # Revoked access token is rejected even via Authorization: Bearer fallback
    revoked_bearer = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {bearer_tok}"},
    )
    assert revoked_bearer.status_code == 401
    assert old_access is not None
