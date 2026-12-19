"""URL → 어댑터 판별 (설계서 5.2).

현재: YouTube(공식 API), 루리웹(게시판·글 댓글), DC인사이드(게시판 글).
네이버·다음 뉴스, 에펨코리아는 robots.txt 가 자동 수집을 막고 있어 넣지 않았다 (설계서 5.3).
"""

from urllib.parse import urlparse

from collectors.base import Adapter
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


class UnsupportedSiteError(ValueError):
    pass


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
            f"{ROBOTS_BLOCKED[host]}는 robots.txt 에서 자동 수집을 막고 있어 지원하지 않습니다."
        )
    raise UnsupportedSiteError(
        "아직 지원하지 않는 사이트입니다. (현재 유튜브 영상, 루리웹 게시판·글, DC 갤러리 목록 지원)"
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
