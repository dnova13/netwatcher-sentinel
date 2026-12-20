"""수집 어댑터 인터페이스 (설계서 5.1)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

ItemKind = Literal["comment", "post"]
# 수집 진행 알림: 지금까지 모은 건수
ProgressFn = Callable[[int], None]


@dataclass(slots=True)
class PostRaw:
    external_id: str
    url: str
    title: str | None = None
    description: str | None = None
    posted_at: datetime | None = None

    def context(self, limit: int = 200) -> str:
        """분류 맥락: 원글 제목 + 설명 앞 200자 (설계서 6.4)."""
        desc = (self.description or "").strip()
        if len(desc) > limit:
            desc = desc[:limit] + "…"
        return "\n".join(p for p in [(self.title or "").strip(), desc] if p)


@dataclass(slots=True)
class CommentRaw:
    """수집 항목 1건. 댓글(comment) 또는 게시판 글(post, 기본은 제목만)."""

    external_id: str
    body: str
    author_display: str | None = None
    author_platform_id: str | None = None
    parent_external_id: str | None = None
    posted_at: datetime | None = None
    updated_at: datetime | None = None
    kind: ItemKind = "comment"
    url: str | None = None  # 게시판 글이면 그 글의 주소


@dataclass(slots=True)
class FetchResult:
    post: PostRaw
    comments: list[CommentRaw] = field(default_factory=list)
    complete: bool = True  # 페이지 제한·상한으로 끝까지 못 읽었으면 False (삭제 감지에 사용 금지)
    limit_reached: bool = False  # 분석 상한(기본 1,000건)에 걸렸는지
    cost_units: int = 0  # 플랫폼 쿼터 사용량 (YouTube units 등)
    kind: ItemKind = "comment"  # 이 수집의 항목 종류


# 링크로 읽지 못한 이유의 종류. 화면이 안내문을 고르는 데 쓴다 (web/src/local/linkFailure.ts)
FailReason = Literal[
    "robots_site",  # robots.txt 가 사이트 전체를 막음
    "robots_page",  # robots.txt 가 이 주소만 막음
    "blocked",  # 사이트가 요청을 거절함 (403·429)
    "captcha",  # 사람인지 확인을 요구함
    "unknown_site",  # 읽는 방법을 아직 만들지 않은 사이트
    "unsupported_page",  # 아는 사이트지만 읽을 수 없는 종류의 주소
    "layout",  # 화면 구조를 알아보지 못함
    "not_found",  # 삭제되었거나 주소가 틀림
    "comments_off",  # 댓글을 막아 둔 글
    "network",  # 연결하지 못함
    "site_error",  # 사이트 쪽 오류
    "api_key",  # API 키가 없거나 잘못됨
    "quota",  # API 하루 한도
    "other",
]


class CollectorError(Exception):
    """재시도해도 소용없는 수집 실패 (영상 없음, 댓글 비활성화 등)."""

    reason: FailReason = "other"

    def __init__(self, message: str = "", reason: FailReason | None = None) -> None:
        super().__init__(message)
        if reason is not None:
            self.reason = reason


class QuotaExceededError(CollectorError):
    """플랫폼 쿼터 소진. 다음 날로 미룬다."""

    reason = "quota"


class Adapter(Protocol):
    name: str  # sources.adapter 값
    platform: str

    def match(self, url: str) -> bool: ...

    def normalize_url(self, url: str) -> str: ...

    def external_id(self, url: str) -> str: ...

    async def fetch(
        self, url: str, limit: int | None = None, on_progress: ProgressFn | None = None
    ) -> FetchResult:
        """댓글 링크면 댓글을, 게시판 링크면 글 목록을 최신순으로 최대 limit 개 가져온다."""
        ...
