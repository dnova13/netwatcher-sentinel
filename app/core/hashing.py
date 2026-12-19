"""본문 해시와 작성자 키(HMAC) 생성."""

import hashlib
import hmac
import re
import unicodedata

from app.core.config import settings

_WS = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """해시·캐시 키용 정규화: 유니코드 NFC, 공백 압축, 앞뒤 공백 제거."""
    return _WS.sub(" ", unicodedata.normalize("NFC", text)).strip()


def body_hash(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def author_key(platform: str, identity: str | None, secret: str | None = None) -> str | None:
    """작성자 키 = HMAC-SHA256(secret, "platform:identity").

    단순 해시는 경우의 수가 적은 채널 ID·닉네임을 대입해서 원래 값을 알아낼 수 있으므로
    비밀 키를 쓰는 HMAC 을 사용한다.
    """
    if not identity:
        return None
    key = (secret or settings.AUTHOR_HMAC_SECRET).encode("utf-8")
    msg = f"{platform}:{identity}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()
