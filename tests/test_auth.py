"""JWT 로그인 (db 모드, 설계서 v3 13장)."""

from datetime import UTC, datetime, timedelta

import pytest

from app.core.security import (
    TokenError,
    create_token,
    decode_token,
    hash_password,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    h = hash_password("password-123")
    assert h.startswith("$argon2") and "password-123" not in h
    assert verify_password("password-123", h)
    assert not verify_password("wrong-pass", h)
    assert not verify_password("x", "not-a-hash")


def test_token_type_and_expiry_checked() -> None:
    access = create_token(7, "access")
    assert decode_token(access, "access") == 7
    with pytest.raises(TokenError, match="종류"):
        decode_token(access, "refresh")  # 액세스 토큰을 갱신용으로 쓸 수 없음
    old = create_token(7, "access", now=datetime.now(UTC) - timedelta(days=1))
    with pytest.raises(TokenError, match="만료"):
        decode_token(old, "access")
    with pytest.raises(TokenError):
        decode_token(access + "x", "access")


def test_signup_login_refresh_me_logout(client) -> None:
    cred = {"username": "alice", "password": "password-123"}
    first = client.post("/api/v1/auth/signup", json=cred)
    assert first.status_code == 201 and first.json()["role"] == "admin"  # 첫 가입자
    second = client.post("/api/v1/auth/signup", json={**cred, "username": "bob"})
    assert second.json()["role"] == "viewer"
    assert client.post("/api/v1/auth/signup", json=cred).status_code == 409
    assert client.post("/api/v1/auth/signup", json={**cred, "password": "short"}).status_code == 422

    bad = client.post("/api/v1/auth/login", json={**cred, "password": "wrong-pass"})
    nouser = client.post("/api/v1/auth/login", json={**cred, "username": "nobody"})
    assert bad.status_code == nouser.status_code == 401
    assert bad.json()["message"] == nouser.json()["message"]  # 아이디 존재 여부를 숨김

    res = client.post("/api/v1/auth/login", json=cred)
    assert res.status_code == 200
    token = res.json()["access_token"]
    cookie = res.headers["set-cookie"]
    assert "refresh_token=" in cookie and "HttpOnly" in cookie and "Path=/api/v1/auth" in cookie

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["username"] == "alice"
    assert client.get("/api/v1/auth/me").status_code == 401
    # 갱신 토큰을 액세스 토큰 자리에 쓰면 거부
    refresh_tok = client.cookies.get("refresh_token")
    assert (
        client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {refresh_tok}"}
        ).status_code
        == 401
    )

    ref = client.post("/api/v1/auth/refresh")  # 쿠키로 자동 전송
    assert ref.status_code == 200 and ref.json()["access_token"]

    client.post("/api/v1/auth/logout")
    assert client.post("/api/v1/auth/refresh").status_code == 401


def test_signup_can_be_closed(client, monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "ALLOW_SIGNUP", False)
    res = client.post("/api/v1/auth/signup", json={"username": "x_user", "password": "password-1"})
    assert res.status_code == 403 and res.json()["code"] == "SIGNUP_CLOSED"


def test_config_endpoint_db_mode(client) -> None:
    cfg = client.get("/api/v1/config").json()
    assert cfg["storage_mode"] == "db" and cfg["auth_required"] is True
    assert cfg["max_items_per_analysis"] == 1000 and cfg["board_include_body"] is False
