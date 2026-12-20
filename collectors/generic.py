"""범용 추출기: 사용자가 확인한 규칙(CSS 선택자)으로 처음 보는 사이트의 댓글을 읽는다.

- 화면에 보이는 HTML 만 읽는다. 사이트 내부 API 를 찾아 직접 부르지 않는다
- robots.txt 와 요청 간격은 PoliteClient 가 지키고, 내부망 주소는 netguard 가 막는다
- 다음 댓글 페이지를 알 수 없으므로 항상 complete=False (삭제 감지에 쓰지 않는다)
"""

import hashlib
import re
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from pydantic import BaseModel
from selectolax.lexbor import LexborHTMLParser, LexborNode

from app.core.config import settings
from app.core.netguard import assert_public_url
from collectors.base import CollectorError, CommentRaw, FetchResult, PostRaw, ProgressFn
from collectors.htmlutil import meta, parse, parse_loose, text_of
from collectors.http import PoliteClient

_TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid|igshid|ref_src)$", re.I)


class ExtractRules(BaseModel):
    """댓글 1개의 위치(item)와 그 안에서의 위치. author·time·body 는 없을 수 있다."""

    item: str
    author: str | None = None
    time: str | None = None
    body: str | None = None
    id_attr: str | None = None
    render: bool = False  # 스크립트가 실행돼야 댓글이 나오는 사이트


class EmptyResultError(CollectorError):
    """규칙에 맞는 댓글이 하나도 없다 (댓글이 없거나 사이트 구조가 바뀜)."""


def normalize_url(url: str) -> str:
    raw = url.strip()
    u = urlparse(raw if "://" in raw else f"https://{raw}")
    if u.scheme not in ("http", "https") or not u.hostname or "." not in u.hostname:
        raise ValueError("http 또는 https 로 시작하는 링크를 넣어 주세요.")
    try:
        port = u.port
    except ValueError as e:
        raise ValueError("링크의 포트 번호가 올바르지 않습니다.") from e
    host = u.hostname.lower() + (f":{port}" if port and port not in (80, 443) else "")
    query = urlencode(
        [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not _TRACKING.match(k)]
    )
    return urlunparse((u.scheme, host, u.path or "/", "", query, ""))


def domain_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _first(node: LexborNode, selector: str | None) -> LexborNode | None:
    """item 안의 첫 요소. item 자신이 걸리는 경우는 뺀다."""
    if not selector:
        return None
    for n in node.css(selector):
        if n.mem_id != node.mem_id:
            return n
    return None


def extract(tree: LexborHTMLParser, rules: ExtractRules, now: datetime | None = None):
    """규칙대로 댓글을 꺼낸다. 본문이 빈 항목은 버린다."""
    out: list[CommentRaw] = []
    seen: dict[str, int] = {}
    for node in tree.css(rules.item):
        author = text_of(_first(node, rules.author)).split("\n")[0].strip() or None
        time_node = _first(node, rules.time)
        when = None
        if time_node is not None:
            when = parse_loose(time_node.attributes.get("datetime") or "", now) or parse_loose(
                text_of(time_node), now
            )
        body = text_of(_first(node, rules.body) if rules.body else node)
        if not rules.body:  # 본문 자리를 따로 못 찾은 사이트: 닉네임과 시각을 뺀 나머지
            for part in (author, text_of(time_node)):
                body = body.replace(part, "", 1).strip() if part else body
        if not body:
            continue
        ext = node.attributes.get(rules.id_attr) if rules.id_attr else None
        if not ext:
            # '3분 전' 같은 표기는 볼 때마다 달라지므로 시각은 식별값에 넣지 않는다
            ext = "h" + hashlib.sha256(f"{author or ''}\n{body}".encode()).hexdigest()[:24]
        n = seen[ext] = seen.get(ext, 0) + 1
        out.append(
            CommentRaw(
                external_id=ext if n == 1 else f"{ext}-{n}",
                body=body,
                author_display=author[:200] if author else None,
                posted_at=when,
            )
        )
    return out


def page_title(tree: LexborHTMLParser) -> str | None:
    title = meta(tree, "og:title") or text_of(tree.css_first("title"))
    return title.strip()[:300] or None


async def _guard(request: httpx.Request) -> None:
    await assert_public_url(str(request.url))


def guarded_client() -> PoliteClient:
    """넘어가는 주소(리다이렉트)까지 매번 내부망인지 확인하는 클라이언트."""
    client = httpx.AsyncClient(
        timeout=20,
        follow_redirects=True,
        headers={"User-Agent": settings.HTTP_USER_AGENT, "Accept-Language": "ko-KR,ko;q=0.9"},
        event_hooks={"request": [_guard]},
    )
    return PoliteClient(client)


async def load_html(url: str, render: bool, http: PoliteClient | None = None) -> str:
    await assert_public_url(url)
    client = http or guarded_client()
    try:
        if render:
            await client.check(url)
            from site_learner.render import render_html

            return await render_html(url, client)
        res = await client.get(url)
        if str(res.url) != url:
            await client.check(str(res.url))
        if "html" not in res.headers.get("content-type", "text/html"):
            raise CollectorError("웹 페이지(HTML)가 아닌 주소입니다.")
        return res.text
    finally:
        if http is None:
            await client.client.aclose()


class GenericAdapter:
    name = "generic"
    platform = "generic"

    def __init__(self, rules: ExtractRules, http: PoliteClient | None = None) -> None:
        self.rules = rules
        self._http = http
        self.last_units = 0

    def match(self, url: str) -> bool:
        return True

    def normalize_url(self, url: str) -> str:
        return normalize_url(url)

    def external_id(self, url: str) -> str:
        return hashlib.sha256(normalize_url(url).encode()).hexdigest()[:24]

    async def fetch(
        self, url: str, limit: int | None = None, on_progress: ProgressFn | None = None
    ) -> FetchResult:
        limit = limit or settings.MAX_ITEMS_PER_ANALYSIS
        tree = parse(await load_html(url, self.rules.render, self._http))
        items = extract(tree, self.rules)
        if not items:
            raise EmptyResultError(
                "댓글을 찾지 못했습니다. 댓글이 없거나 사이트 구조가 바뀌었을 수 있습니다."
            )
        if all(i.posted_at for i in items):
            items.sort(key=lambda i: i.posted_at, reverse=True)
        over = len(items) > limit
        items = items[:limit]
        if on_progress:
            on_progress(len(items))
        return FetchResult(
            post=PostRaw(self.external_id(url), url, page_title(tree)),
            comments=items,
            complete=False,
            limit_reached=over,
        )
