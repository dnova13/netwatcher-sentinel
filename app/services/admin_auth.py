"""관리자 페이지 로그인 (.env 의 ADMIN_PASSWORD). 일반 사용자 계정과 별개다.

- 토큰은 httpOnly 쿠키로만 주고받고, 암호를 바꾸면 이전 토큰은 바로 무효가 된다
- .env 의 ADMIN_ALLOWED_IPS 에 적은 IP 에서만 열린다 (기본은 이 PC)
- 같은 주소에서 10분 안에 5번 틀리면 막는다 (admin_store)
"""

import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address, ip_network

import jwt
import structlog

from app.core.config import settings
from app.core.exceptions import AppError
from app.core.secretbox import secret_is_safe
from app.core.security import ALGORITHM
from app.services.admin_store import AdminStore

log = structlog.get_logger()

MIN_PASSWORD = 8  # 운영(APP_ENV=prod)에서만 요구한다. 내 PC 에서 시험할 때는 짧아도 된다
MAX_FAILS = 5
LOCK_MINUTES = 10


class AdminAuthError(AppError):
    status_code = 401
    code = "ADMIN_UNAUTHORIZED"


class AdminDisabledError(AppError):
    status_code = 403
    code = "ADMIN_DISABLED"


class AdminLockedError(AppError):
    status_code = 429
    code = "ADMIN_LOCKED"


class AdminIpError(AppError):
    status_code = 403
    code = "ADMIN_IP_BLOCKED"


def ensure_ip_allowed(ip: str) -> None:
    """ip 는 deps.client_ip 의 값 (이 PC 면 "loopback"). 목록이 비었으면 아무도 못 연다."""
    try:
        addr = ip_address("127.0.0.1" if ip == "loopback" else ip)
    except ValueError:
        raise AdminIpError("접속 IP 를 알 수 없어 열 수 없습니다.") from None
    for entry in filter(None, map(str.strip, settings.ADMIN_ALLOWED_IPS.split(","))):
        try:
            net = ip_network(entry, strict=False)
        except ValueError:
            log.warning("admin.bad_allowed_ip", entry=entry)  # 잘못 적은 것은 허용하지 않는다
            continue
        if addr in net or (ip == "loopback" and net.is_loopback):
            return
    log.warning("admin.ip_blocked", ip=ip)
    raise AdminIpError(f"이 IP 에서는 열 수 없는 페이지입니다. (접속 IP: {ip})")


def disabled_reason() -> str | None:
    """관리자 페이지를 열 수 없는 이유. 열 수 있으면 None."""
    if not settings.ADMIN_PASSWORD:
        return ".env 의 ADMIN_PASSWORD 에 암호를 정한 뒤 서버를 다시 켜세요."
    if settings.APP_ENV == "prod" and len(settings.ADMIN_PASSWORD) < MIN_PASSWORD:
        return f".env 의 ADMIN_PASSWORD 를 {MIN_PASSWORD}자 이상으로 바꾼 뒤 서버를 다시 켜세요."
    if not secret_is_safe():
        return ".env 의 JWT_SECRET 을 32자 이상의 무작위 값으로 바꾼 뒤 서버를 다시 켜세요."
    return None


def ensure_enabled() -> None:
    if reason := disabled_reason():
        raise AdminDisabledError(reason)


def _fingerprint() -> str:
    """암호가 바뀌었는지 확인하는 값. 암호 자체는 알 수 없다."""
    return hmac.new(
        settings.JWT_SECRET.encode(), settings.ADMIN_PASSWORD.encode(), hashlib.sha256
    ).hexdigest()


def create_admin_token(now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    payload = {
        "type": "admin",
        "pw": _fingerprint(),
        "iat": now,
        "exp": now + timedelta(minutes=settings.ADMIN_SESSION_MINUTES),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


def token_is_valid(token: str | None) -> bool:
    if not token or disabled_reason():
        return False
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return False
    return payload.get("type") == "admin" and hmac.compare_digest(
        str(payload.get("pw", "")), _fingerprint()
    )


async def login(store: AdminStore, password: str, ip: str) -> str:
    ensure_enabled()
    ok = hmac.compare_digest(password.encode(), settings.ADMIN_PASSWORD.encode())
    if not await store.try_login(ip, ok, MAX_FAILS, LOCK_MINUTES):
        raise AdminLockedError(
            f"여러 번 틀려서 잠시 막았습니다. {LOCK_MINUTES}분 뒤에 다시 하세요."
        )
    if not ok:
        raise AdminAuthError("암호가 맞지 않습니다.")
    return create_admin_token()
