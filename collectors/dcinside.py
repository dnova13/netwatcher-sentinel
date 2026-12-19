"""DC인사이드 어댑터 (HTML). 게시판(갤러리) 글 목록만 지원한다.

- 갤러리 목록 링크(…/board/lists/?id=…, 마이너·미니 갤러리 포함) → 최신 글 목록.
  기본은 제목만, BOARD_INCLUDE_BODY 면 글 페이지의 본문도 읽는다
- 글 링크(…/board/view/?id=…&no=…)의 댓글은 지원하지 않는다.
  DC 는 댓글을 글 페이지 HTML 에 넣지 않고 내부 API 로만 내려주기 때문이다
  (내부 API 를 흉내 내는 수집은 하지 않는다)
- robots.txt 가 막은 갤러리는 PoliteClient 가 요청하지 않는다
"""

import re
from urllib.parse import parse_qs, urlparse

from app.core.config import settings
from collectors.base import CollectorError, CommentRaw, FetchResult, PostRaw, ProgressFn
from collectors.htmlutil import parse, parse_kst, text_of
from collectors.http import PoliteClient

_HOSTS = {"gall.dcinside.com", "m.dcinside.com"}
_PC = re.compile(r"^(?P<prefix>/mgallery|/mini|/person)?/board/(?P<kind>lists|view)/?$")
_MOBILE = re.compile(r"^/(?P<prefix>mini/)?board/(?P<gid>[\w-]+)(?:/(?P<no>\d+))?/?$")
_GID = re.compile(r"^[\w-]{1,60}$")
MAX_BOARD_PAGES = 60

VIEW_UNSUPPORTED = (
    "DC 글의 댓글은 지원하지 않습니다. DC 는 댓글을 페이지에 넣지 않고 내부 API 로만 보여줍니다. "
    "갤러리 목록 링크(…/board/lists/?id=갤러리)를 넣으면 최신 글을 분석합니다."
)


class DCInsideAdapter:
    name = "dcinside"
    platform = "dc"

    def __init__(self, http: PoliteClient | None = None) -> None:
        self._http = http
        self.last_units = 0

    # ---- URL ----------------------------------------------------------------------
    def _parts(self, url: str) -> tuple[str, str, str | None]:
        """(갤러리 종류 접두어, 갤러리 id, 글 번호 또는 None)"""
        u = urlparse(url if "://" in url else f"https://{url}")
        host = (u.hostname or "").lower()
        if host not in _HOSTS:
            raise ValueError("DC인사이드 주소가 아닙니다.")
        if host == "m.dcinside.com":
            m = _MOBILE.match(u.path)
            if not m:
                raise ValueError("DC 갤러리 주소가 아닙니다.")
            return ("/mini" if m["prefix"] else ""), m["gid"], m["no"]
        m = _PC.match(u.path)
        q = parse_qs(u.query)
        gid = (q.get("id") or [""])[0]
        if not m or not _GID.match(gid):
            raise ValueError("DC 갤러리 주소가 아닙니다.")
        no = (q.get("no") or [None])[0] if m["kind"] == "view" else None
        return m["prefix"] or "", gid, no

    def match(self, url: str) -> bool:
        try:
            self._parts(url)
            return True
        except ValueError:
            return False

    def unsupported_reason(self, url: str) -> str | None:
        return VIEW_UNSUPPORTED if self._parts(url)[2] else None

    def is_board(self, url: str) -> bool:
        return self._parts(url)[2] is None

    def normalize_url(self, url: str) -> str:
        prefix, gid, no = self._parts(url)
        if no:
            return f"https://gall.dcinside.com{prefix}/board/view/?id={gid}&no={no}"
        return f"https://gall.dcinside.com{prefix}/board/lists/?id={gid}"

    def external_id(self, url: str) -> str:
        prefix, gid, no = self._parts(url)
        return no or f"{prefix.strip('/') or 'board'}-{gid}"

    # ---- 수집 ---------------------------------------------------------------------
    async def fetch(
        self, url: str, limit: int | None = None, on_progress: ProgressFn | None = None
    ) -> FetchResult:
        reason = self.unsupported_reason(url)
        if reason:
            raise CollectorError(reason)
        limit = limit or settings.MAX_ITEMS_PER_ANALYSIS
        http = self._http or PoliteClient()
        start = http.requests
        try:
            return await self._fetch_board(http, url, limit, on_progress, start)
        finally:
            self.last_units = http.requests - start
            if self._http is None:
                await http.aclose()

    async def _fetch_board(
        self, http: PoliteClient, url: str, limit: int, on_progress, start: int = 0
    ) -> FetchResult:
        prefix, gid, _ = self._parts(url)
        base = f"https://gall.dcinside.com{prefix}/board"
        items: list[CommentRaw] = []
        seen: set[str] = set()
        title: str | None = None
        reached_end = False
        for page in range(1, MAX_BOARD_PAGES + 1):
            tree = parse((await http.get(f"{base}/lists/?id={gid}&page={page}")).text)
            if title is None:
                raw = text_of(tree.css_first("title"))
                title = raw.split(" - ")[0].strip() or None
            new = 0
            for row in tree.css("tr.ub-content"):
                no = row.attributes.get("data-no") or ""
                kind = row.attributes.get("data-type") or ""
                num = text_of(row.css_first("td.gall_num"))
                if not no.isdigit() or not num.isdigit() or "notice" in kind or no in seen:
                    continue  # 공지·설문·광고 제외
                link = row.css_first("td.gall_tit a")
                if link is None:
                    continue
                for em in link.css("em"):
                    em.decompose()
                seen.add(no)
                new += 1
                writer = row.css_first("td.gall_writer")
                attrs = writer.attributes if writer else {}
                nick = (attrs.get("data-nick") or "").strip()
                ip = (attrs.get("data-ip") or "").strip()
                uid = (attrs.get("data-uid") or "").strip()
                date = row.css_first("td.gall_date")
                when = (date.attributes.get("title") or date.text()) if date else ""
                items.append(
                    CommentRaw(
                        external_id=no,
                        kind="post",
                        body=text_of(link),
                        url=f"{base}/view/?id={gid}&no={no}",
                        # 화면 표기 그대로: 유동은 닉네임(IP 앞자리), 고닉은 닉네임 + 아이디
                        author_display=(f"{nick}({ip})" if ip else nick) or None,
                        author_platform_id=uid or None,
                        posted_at=parse_kst(when) if when else None,
                    )
                )
                if len(items) >= limit:
                    break
            if on_progress:
                on_progress(len(items))
            if len(items) >= limit:
                break
            if new == 0:
                reached_end = True
                break
        if settings.BOARD_INCLUDE_BODY:
            for i, it in enumerate(items):
                tree = parse((await http.get(it.url)).text)
                body = text_of(tree.css_first(".write_div"))
                if body:
                    it.body = f"{it.body}\n\n{body[:2000]}"
                if on_progress and i % 20 == 0:
                    on_progress(len(items))
        return FetchResult(
            post=PostRaw(
                external_id=self.external_id(url), url=self.normalize_url(url), title=title
            ),
            comments=items,
            complete=reached_end,
            limit_reached=len(items) >= limit,
            cost_units=http.requests - start,
            kind="post",
        )
