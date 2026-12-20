"""URL → 어댑터 판별 (설계서 5.2).

현재: YouTube(공식 API), 루리웹(게시판·글 댓글), DC인사이드(게시판 글·글 댓글).
네이버·다음 뉴스, 에펨코리아는 robots.txt 가 자동 수집을 막고 있어 넣지 않았다 (설계서 5.3).
"""

from urllib.parse import urlparse

from collectors.base import Adapter, FailReason
from collectors.dcinside import DCInsideAdapter
from collectors.ruliweb import RuliwebAdapter
from collectors.youtube import YouTubeAdapter

# robots.txt 가 일반 수집기를 전부 막는 사이트: 링크를 넣으면 이유를 알려준다
ROBOTS_BLOCKED = {
    "news.naver.com": "네이버 뉴스",
    "n.news.naver.com": "네이버 뉴스",
    "m.news.naver.com": "네이버 뉴스",
    "v.daum.net": "다음 뉴스",
    "news.daum.net": "다음 뉴스",
    "m.daum.net": "다음 뉴스",
    "www.fmkorea.com": "에펨코리아",
    "fmkorea.com": "에펨코리아",
    "m.fmkorea.com": "에펨코리아",
}


MANUAL = "manual"  # 직접 붙여넣기. 수집 어댑터가 없고 서버가 접속하지 않는다
GENERIC = "generic"  # 사용자가 확인한 규칙으로 읽는 사이트 (collectors/generic.py)
KNOWN_DOMAINS = ("youtube.com", "youtu.be", "ruliweb.com", "dcinside.com", "fmkorea.com")


AUTO_COLLECT_OFF = "자동 수집을 꺼 두었습니다. 댓글을 복사해 붙여넣어 주세요."

# 붙여넣은 링크가 어느 사이트인지 (표시용. 접속하지 않는다)
_PLATFORMS = {
    "fmkorea.com": "fmkorea",
    "naver.com": "naver",
    "daum.net": "daum",
    "dcinside.com": "dc",
    "ruliweb.com": "ruliweb",
    "youtube.com": "youtube",
    "youtu.be": "youtube",
}


def platform_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    for domain, name in _PLATFORMS.items():
        if host == domain or host.endswith(f".{domain}"):
            return name
    return MANUAL


class UnsupportedSiteError(ValueError):
    reason: FailReason = "unsupported_page"

    def __init__(self, message: str, reason: FailReason | None = None) -> None:
        super().__init__(message)
        if reason is not None:
            self.reason = reason


class UnknownSiteError(UnsupportedSiteError):
    """전용 어댑터도 막는 이유도 없는 처음 보는 사이트. 자동 분석을 해 볼 수 있다."""

    reason = "unknown_site"


def default_adapters() -> list[Adapter]:
    return [YouTubeAdapter(), RuliwebAdapter(), DCInsideAdapter()]


_adapters: list[Adapter] | None = None


def get_adapters() -> list[Adapter]:
    global _adapters
    if _adapters is None:
        _adapters = default_adapters()
    return _adapters


def set_adapters(adapters: list[Adapter] | None) -> None:
    """테스트에서 가짜 어댑터로 바꿀 때 사용."""
    global _adapters
    _adapters = adapters


def resolve(url: str) -> Adapter:
    for adapter in get_adapters():
        if adapter.match(url):
            reason = getattr(adapter, "unsupported_reason", lambda _u: None)(url)
            if reason:
                raise UnsupportedSiteError(reason)
            return adapter
    host = (urlparse(url if "://" in url else f"https://{url}").hostname or "").lower()
    if host in ROBOTS_BLOCKED:
        raise UnsupportedSiteError(
            f"{ROBOTS_BLOCKED[host]}는 robots.txt(프로그램 접속 규칙)에서 "
            "사이트 전체의 자동 접속을 금지합니다. 그래서 이 프로그램은 접속하지 않습니다.",
            "robots_site",
        )
    if any(host == d or host.endswith(f".{d}") for d in KNOWN_DOMAINS):
        # 전용 어댑터가 있거나 막힌 사이트의 다른 주소. 자동 분석으로 우회하지 않는다
        raise UnsupportedSiteError(
            "이 주소는 링크로 읽을 수 없는 종류입니다. "
            "(유튜브는 영상, 루리웹·DC 는 게시판과 글만 읽습니다)"
        )
    raise UnknownSiteError(
        "사이트가 막은 것이 아니라, 이 사이트를 읽는 방법을 아직 만들지 않았습니다. "
        "(지금은 유튜브 영상, 루리웹·DC 게시판과 글을 링크로 읽습니다)"
    )


def link_kind(adapter: Adapter, url: str) -> str:
    """감시 대상 종류: 댓글을 볼 링크(post) 또는 글 목록을 볼 게시판(board).

    게시판을 지원하는 어댑터(4단계)는 is_board(url) 를 구현한다.
    """
    is_board = getattr(adapter, "is_board", None)
    return "board" if is_board is not None and is_board(url) else "post"


def by_name(name: str) -> Adapter:
    for adapter in get_adapters():
        if adapter.name == name:
            return adapter
    raise UnsupportedSiteError(f"등록되지 않은 어댑터: {name}")
