"""DB 에 넣는 비밀값(API 키) 암호화. 열쇠는 .env 의 JWT_SECRET 에서 만든다.

JWT_SECRET 을 바꾸면 이전에 저장한 값은 풀 수 없으므로 다시 넣어야 한다.
"""

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import settings


def secret_is_safe() -> bool:
    """예시 값이나 짧은 값이면 누구나 토큰을 위조하거나 키를 풀 수 있다."""
    s = settings.JWT_SECRET
    return len(s) >= 32 and not s.startswith("change-me")


def _box() -> Fernet:
    raw = HKDF(algorithm=SHA256(), length=32, salt=None, info=b"sentinel-api-keys").derive(
        settings.JWT_SECRET.encode()
    )
    return Fernet(base64.urlsafe_b64encode(raw))


def seal(value: str) -> str:
    return _box().encrypt(value.encode()).decode()


def unseal(token: str) -> str | None:
    """풀 수 없으면 None (JWT_SECRET 이 바뀐 경우)."""
    try:
        return _box().decrypt(token.encode()).decode()
    except InvalidToken:
        return None
