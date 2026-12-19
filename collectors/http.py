"""HTML 사이트용 공통 HTTP 클라이언트 (설계서 5.3, 5.6).

- 요청마다 robots.txt 를 확인한다. 막힌 주소는 요청하지 않는다
- 같은 사이트에는 HTTP_REQUEST_INTERVAL(또는 Crawl-delay) 이상 간격을 둔다
- 차단(403, 429, 캡차 화면)을 만나면 우회하지 않고 BlockedError 로 멈춘다
- User-Agent 는 이 프로그램의 이름을 그대로 쓴다 (브라우저로 위장하지 않는다)
"""

import asyncio
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from app.core.config import settings
from collectors.base import CollectorError
from collectors.robots import RobotsRules

ROBOTS_TTL_SECONDS = 6 * 3600
_CAPTCHA_MARKERS = ("captcha", "자동입력 방지", "보안문자", "cf-challenge", "challenge-platform")


class RobotsDisallowedError(CollectorError):
    """robots.txt 가 이 주소의 수집을 막고 있다."""


class BlockedError(CollectorError):
    """사이트가 요청을 차단했다 (403·429·캡차). 우회하지 않고 수집을 멈춘다."""


def agent_token() -> str:
    """robots.txt 그룹을 고를 때 쓰는 이름 (User-Agent 의 첫 토큰)."""
    return settings.HTTP_USER_AGENT.split("/", 1)[0].split(" ", 1)[0]


@dataclass(slots=True)
class _HostState:
    robots: RobotsRules | None = None
    robots_at: float = 0.0
    last_request: float = 0.0
    lock: asyncio.Lock | None = None


class PoliteClient:
    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        interval: float | None = None,
        sleep=asyncio.sleep,
        clock=time.monotonic,
    ) -> None:
        self._client = client
        self._owns = client is None
        self.interval = settings.HTTP_REQUEST_INTERVAL if interval is None else interval
        self._hosts: dict[str, _HostState] = {}
        self._sleep = sleep
        self._clock = clock
        self.requests = 0

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=20,
                follow_redirects=True,
                headers={
                    "User-Agent": settings.HTTP_USER_AGENT,
                    "Accept-Language": "ko-KR,ko;q=0.9",
                },
            )
        return self._client

    async def aclose(self) -> None:
        if self._owns and self._client is not None:
            await self._client.aclose()

    async def __aenter__(self) -> "PoliteClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    def _state(self, host: str) -> _HostState:
        st = self._hosts.get(host)
        if st is None:
            st = self._hosts[host] = _HostState(lock=asyncio.Lock())
        return st

    async def _robots(self, scheme: str, host: str, st: _HostState) -> RobotsRules:
        now = self._clock()
        if st.robots is not None and now - st.robots_at < ROBOTS_TTL_SECONDS:
            return st.robots
        try:
            res = await self.client.get(f"{scheme}://{host}/robots.txt")
            # 4xx 면 제한 없음, 5xx·연결 실패면 안전하게 전부 막힌 것으로 본다 (RFC 9309)
            if res.status_code >= 500:
                text = "User-agent: *\nDisallow: /"
            elif res.status_code >= 400:
                text = ""
            else:
                text = res.text
        except httpx.HTTPError:
            text = "User-agent: *\nDisallow: /"
        st.robots, st.robots_at = RobotsRules(text), now
        return st.robots

    async def allowed(self, url: str) -> bool:
        """robots.txt 가 이 주소를 허용하는지만 확인한다 (증거 캡처 전 확인용)."""
        u = urlparse(url)
        host = u.netloc.lower()
        st = self._state(host)
        assert st.lock is not None
        async with st.lock:
            robots = await self._robots(u.scheme, host, st)
        return robots.allowed(url, agent_token())

    async def get(self, url: str, **kwargs) -> httpx.Response:
        u = urlparse(url)
        host = u.netloc.lower()
        st = self._state(host)
        assert st.lock is not None
        async with st.lock:
            robots = await self._robots(u.scheme, host, st)
            if not robots.allowed(url, agent_token()):
                raise RobotsDisallowedError(
                    f"robots.txt 가 이 주소의 수집을 막고 있어 요청하지 않았습니다: {host}{u.path}"
                )
            gap = max(self.interval, robots.crawl_delay(agent_token()) or 0)
            wait = st.last_request + gap - self._clock()
            if st.last_request and wait > 0:
                await self._sleep(wait)
            try:
                res = await self.client.get(url, **kwargs)
            except httpx.HTTPError as e:
                raise CollectorError(
                    f"사이트에 연결하지 못했습니다: {host} ({type(e).__name__})"
                ) from e
            finally:
                st.last_request = self._clock()
                self.requests += 1
        if res.status_code in (403, 429):
            raise BlockedError(
                f"사이트가 요청을 차단했습니다 ({host}, HTTP {res.status_code}). 수집을 멈춥니다."
            )
        if res.status_code == 404:
            raise CollectorError("페이지를 찾을 수 없습니다 (삭제되었거나 주소가 틀림).")
        if res.status_code >= 400:
            raise CollectorError(f"사이트 오류 HTTP {res.status_code} ({host})")
        # 차단 안내 화면은 작다. 일반 페이지에도 댓글 작성용 캡차 코드가 있을 수 있어
        # 크기로 거른다
        text = res.text
        if len(text) < 20_000 and any(m in text.lower() for m in _CAPTCHA_MARKERS):
            raise BlockedError(
                f"사이트가 자동 접속 확인(캡차)을 요구합니다 ({host}). 우회하지 않고 멈춥니다."
            )
        return res
