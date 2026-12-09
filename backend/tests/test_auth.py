"""End-to-end tests for the auth router (/auth/register, /login, /google,
/refresh, /logout, /me). Tests hit the FastAPI app through an ASGI test client
backed by a throwaway PostGIS database (see tests/conftest.py)."""

from app.models.schemas import User


async def _register(client, email, password="secret123", consent=True, pseudonym="user"):
    return await client.post(
        "/auth/register",
        json={"email": email, "password": password, "consent": consent, "pseudonym": pseudonym},
    )


async def _login(client, email, password="secret123"):
    return await client.post("/auth/login", json={"email": email, "password": password})


# ---------------------------------------------------------------------------
# POST /auth/register
# ---------------------------------------------------------------------------


async def test_register_valid(client):
    resp = await _register(client, "alice@example.com", pseudonym="alice")
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["email"] == "alice@example.com"
    assert data["pseudonym"] == "alice"
    assert data["token_type"] == "bearer"
    assert "access_token" in data and data["access_token"]
    assert "refresh_token" in data and data["refresh_token"]


async def test_register_duplicate_email(client):
    await _register(client, "bob@example.com")
    # Same email, different casing -> must be rejected as a duplicate.
    resp = await _register(client, "BOB@Example.Com")
    assert resp.status_code == 409, resp.text


async def test_register_missing_consent(client):
    resp = await _register(client, "carol@example.com", consent=False)
    assert resp.status_code == 400, resp.text


async def test_register_no_consent_field(client):
    resp = await client.post(
        "/auth/register",
        json={"email": "carol2@example.com", "password": "secret123"},
    )
    assert resp.status_code == 400, resp.text


# ---------------------------------------------------------------------------
# POST /auth/login
# ---------------------------------------------------------------------------


async def test_login_valid(client):
    await _register(client, "dave@example.com")
    resp = await _login(client, "dave@example.com")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["token_type"] == "bearer"
    assert "access_token" in data and data["access_token"]
    assert "refresh_token" in data and data["refresh_token"]


async def test_login_wrong_password(client):
    await _register(client, "erin@example.com")
    resp = await _login(client, "erin@example.com", password="wrong-password")
    assert resp.status_code == 401, resp.text


async def test_login_user_not_found(client):
    resp = await _login(client, "does-not-exist@example.com")
    assert resp.status_code == 401, resp.text


async def test_login_inactive_user(client, session):
    session.add(
        User(
            email="frank@example.com",
            pseudonym="frank",
            password_hash="not-a-real-hash",
            is_active=False,
            consent=True,
        )
    )
    await session.flush()
    resp = await _login(client, "frank@example.com", password="whatever")
    assert resp.status_code == 403, resp.text


# ---------------------------------------------------------------------------
# POST /auth/google
# ---------------------------------------------------------------------------


async def test_google_auth_valid(client):
    resp = await client.post("/auth/google", json={"token": "mock-google-alice-123"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["provider"] == "google"
    assert "access_token" in data and data["access_token"]
    assert "refresh_token" in data and data["refresh_token"]


async def test_google_auth_invalid_token(client):
    resp = await client.post("/auth/google", json={"token": "not-a-google-token"})
    assert resp.status_code == 401, resp.text


async def test_google_auth_missing_token(client):
    resp = await client.post("/auth/google", json={})
    assert resp.status_code in (400, 422, 401), resp.text


# ---------------------------------------------------------------------------
# POST /auth/refresh
# ---------------------------------------------------------------------------


async def test_refresh_valid(client):
    await _register(client, "grace@example.com")
    login = await _login(client, "grace@example.com")
    refresh_token = login.json()["refresh_token"]

    resp = await client.post("/auth/refresh", json={"refresh_token": refresh_token})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "access_token" in data and data["access_token"]
    # Rotation: a new refresh token is issued.
    assert data["refresh_token"] != refresh_token


async def test_refresh_invalid(client):
    resp = await client.post("/auth/refresh", json={"refresh_token": "not-a-refresh-token"})
    assert resp.status_code == 401, resp.text


async def test_refresh_revoked_after_logout(client):
    await _register(client, "heidi@example.com")
    login = await _login(client, "heidi@example.com")
    refresh_token = login.json()["refresh_token"]

    logout_resp = await client.post("/auth/logout", json={"refresh_token": refresh_token})
    assert logout_resp.status_code == 200, logout_resp.text

    resp = await client.post("/auth/refresh", json={"refresh_token": refresh_token})
    assert resp.status_code == 401, resp.text


# ---------------------------------------------------------------------------
# POST /auth/logout
# ---------------------------------------------------------------------------


async def test_logout_valid(client):
    await _register(client, "ivan@example.com")
    login = await _login(client, "ivan@example.com")
    resp = await client.post("/auth/logout", json={"refresh_token": login.json()["refresh_token"]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["detail"] == "Logged out"


async def test_logout_invalid_token(client):
    resp = await client.post("/auth/logout", json={"refresh_token": "garbage"})
    assert resp.status_code == 401, resp.text


# ---------------------------------------------------------------------------
# GET /auth/me
# ---------------------------------------------------------------------------


async def test_me_authenticated(client):
    await _register(client, "judy@example.com", pseudonym="judy")
    login = await _login(client, "judy@example.com")
    token = login.json()["access_token"]

    resp = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["authenticated"] is True
    assert data["email"] == "judy@example.com"
    assert data["pseudonym"] == "judy"


async def test_me_unauthenticated(client):
    resp = await client.get("/auth/me")
    assert resp.status_code == 401, resp.text
