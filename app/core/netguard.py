"""사용자가 넣은 임의의 주소로 접속하기 전 검사 (SSRF 방지).

처음 보는 사이트의 링크를 받기 시작하면, 링크로 서버 내부망(DB·관리 화면·클라우드 메타데이터)에
접속하게 만드는 공격이 가능해진다. 공개 인터넷 주소의 80·443 포트만 허용한다.
"""

import asyncio
import ipaddress
import socket
import time
from urllib.parse import urlparse

from collectors.base import CollectorError

_TTL = 60.0
_cache: dict[str, tuple[float, bool]] = {}


class PrivateAddressError(CollectorError):
    pass


async def _resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [i[4][0] for i in infos]


async def is_public_host(host: str) -> bool:
    hit = _cache.get(host)
    if hit and time.monotonic() - hit[0] < _TTL:
        return hit[1]
    try:
        addrs = await _resolve(host)
        ips = [ipaddress.ip_address(a.split("%", 1)[0]) for a in addrs]
    except (OSError, ValueError, UnicodeError):
        return False
    ok = bool(ips) and all(ip.is_global and not ip.is_multicast for ip in ips)
    if len(_cache) > 2000:
        _cache.clear()
    _cache[host] = (time.monotonic(), ok)
    return ok


async def assert_public_url(url: str) -> None:
    """주소마다, 그리고 다른 주소로 넘어갈 때마다 다시 부른다."""
    u = urlparse(url)
    try:
        port = u.port
    except ValueError:
        port = -1
    if (
        u.scheme not in ("http", "https")
        or not u.hostname
        or u.username
        or port not in (None, 80, 443)
        or not await is_public_host(u.hostname)
    ):
        raise PrivateAddressError("공개된 인터넷 주소(http, https)만 사용할 수 있습니다.")
