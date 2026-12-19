"""비밀번호 해시(argon2)와 JWT 발급·검증 (설계서 v3 13장).

- 액세스 토큰: 짧게(기본 15분), Authorization: Bearer 헤더로 보낸다
- 갱신 토큰: 길게(기본 14일), httpOnly 쿠키로만 주고받는다 (JS 에서 읽을 수 없음)
"""

from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import settings

ALGORITHM = "HS256"
TokenType = Literal["access", "refresh"]

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


class TokenError(Exception):
    pass


def create_token(user_id: int, token_type: TokenType, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    ttl = (
        timedelta(minutes=settings.JWT_ACCESS_MINUTES)
        if token_type == "access"
        else timedelta(days=settings.JWT_REFRESH_DAYS)
    )
    payload = {"sub": str(user_id), "type": token_type, "iat": now, "exp": now + ttl}
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


def decode_token(token: str, expected: TokenType) -> int:
    """유효하면 user_id 를 돌려준다. 종류가 다르면(갱신 토큰을 액세스로 쓰는 등) 거부한다."""
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError as e:
        raise TokenError("토큰이 만료되었습니다.") from e
    except jwt.PyJWTError as e:
        raise TokenError("유효하지 않은 토큰입니다.") from e
    if payload.get("type") != expected:
        raise TokenError("토큰 종류가 맞지 않습니다.")
    try:
        return int(payload["sub"])
    except (KeyError, ValueError) as e:
        raise TokenError("유효하지 않은 토큰입니다.") from e
