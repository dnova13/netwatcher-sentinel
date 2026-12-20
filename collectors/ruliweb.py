"""루리웹 어댑터 (HTML). robots.txt 가 허용하는 일반 게시판·글 주소만 읽는다.

- 글 링크(…/board/{게시판}/read/{글}) → 그 글의 댓글. 글 페이지 HTML 에 담긴 첫 댓글 페이지만 읽는다
  (다음 댓글 페이지는 스크립트로만 불러오므로 읽지 않고, 그 경우 complete=False)
- 게시판 링크(…/board/{게시판}) → 최신 글 목록. 기본은 제목만, BOARD_INCLUDE_BODY 면 본문도
"""

import re
from urllib.parse import urlparse

from app.core.config import settings
from collectors.base import CollectorError, CommentRaw, FetchResult, PostRaw, ProgressFn
from collectors.htmlutil import meta, parse, parse_kst, text_of
from collectors.http import PoliteClient

_HOSTS = {"bbs.ruliweb.com", "m.ruliweb.com", "ruliweb.com", "www.ruliweb.com"}
_PATH = re.compile(r"^(?P<prefix>(?:/[\w-]+)*)/board/(?P<board>\d+)(?:/read/(?P<post>\d+))?/?$")
MAX_BOARD_PAGES = 60


class RuliwebAdapter:
    name = "ruliweb"
    platform = "ruliweb"

    def __init__(self, http: PoliteClient | None = None) -> None:
        self._http = http
        self.last_units = 0

    # ---- URL ----------------------------------------------------------------------
    def _parts(self, url: str) -> re.Match[str]:
        u = urlparse(url if "://" in url else f"https://{url}")
        if (u.hostname or "").lower() not in _HOSTS:
            raise ValueError("루리웹 주소가 아닙니다.")
        m = _PATH.match(u.path)
        if not m:
            raise ValueError("루리웹 게시판 또는 글 주소가 아닙니다.")
        return m

    def match(self, url: str) -> bool:
        try:
            self._parts(url)
            return True
        except ValueError:
            return False

    def is_board(self, url: str) -> bool:
        return self._parts(url)["post"] is None

    def normalize_url(self, url: str) -> str:
        m = self._parts(url)
        base = f"https://bbs.ruliweb.com{m['prefix']}/board/{m['board']}"
        return f"{base}/read/{m['post']}" if m["post"] else base

    def external_id(self, url: str) -> str:
        m = self._parts(url)
        return m["post"] or f"board-{m['board']}"

    # ---- 수집 ---------------------------------------------------------------------
    async def fetch(
        self, url: str, limit: int | None = None, on_progress: ProgressFn | None = None
    ) -> FetchResult:
        limit = limit or settings.MAX_ITEMS_PER_ANALYSIS
        http = self._http or PoliteClient()
        start = http.requests
        try:
            if self.is_board(url):
                return await self._fetch_board(
                    http, self.normalize_url(url), limit, on_progress, start
                )
            return await self._fetch_post(http, self.normalize_url(url), limit, on_progress, start)
        finally:
            self.last_units = http.requests - start
            if self._http is None:
                await http.aclose()

    async def _fetch_post(
        self, http: PoliteClient, url: str, limit: int, on_progress, start: int = 0
    ) -> FetchResult:
        tree = parse((await http.get(url)).text)
        if tree.css_first(".board_main_view") is None:
            raise CollectorError(
                "글을 찾을 수 없습니다 (삭제되었거나 권한이 필요한 글).", "not_found"
            )
        regdate = tree.css_first(".regdate")
        post = PostRaw(
            external_id=self.external_id(url),
            url=url,
            title=(meta(tree, "og:title") or "").strip() or None,
            description=text_of(tree.css_first(".view_content"))[:500] or None,
            posted_at=parse_kst(regdate.text()) if regdate else None,
        )
        comments: list[CommentRaw] = []
        parent_id: str | None = None
        for row in tree.css("tr.comment_element"):
            classes = (row.attributes.get("class") or "").split()
            if "best" in classes:  # 베스트 댓글은 위쪽에 한 번 더 보여주는 중복
                continue
            cid = (row.attributes.get("id") or "").removeprefix("ct_")
            if not cid:
                continue
            is_child = "child" in classes
            if not is_child:
                parent_id = cid
            body_node = row.css_first(".text_wrapper .text")
            nick = (
                row.css_first(".nick strong") or row.css_first(".nick a") or row.css_first(".nick")
            )
            member = row.css_first("input.member_srl")
            time_node = row.css_first(".time")
            body = text_of(body_node)
            if not body:
                continue  # 삭제·이미지 전용 댓글
            comments.append(
                CommentRaw(
                    external_id=cid,
                    parent_external_id=parent_id if is_child else None,
                    body=body,
                    author_display=text_of(nick) or None,
                    author_platform_id=(member.attributes.get("value") if member else None) or None,
                    posted_at=parse_kst(time_node.text()) if time_node else None,
                    url=f"{url}#ct_{cid}",
                )
            )
        # 댓글 페이지 버튼은 위·아래에 같은 번호로 두 번 나온다
        pages = {
            b.attributes.get("data-page") for b in tree.css(".paging_wrapper .btn_num[data-page]")
        }
        more_pages = len(pages) > 1
        comments.sort(key=lambda c: c.posted_at.timestamp() if c.posted_at else 0, reverse=True)
        limit_reached = len(comments) > limit
        comments = comments[:limit]
        if on_progress:
            on_progress(len(comments))
        return FetchResult(
            post=post,
            comments=comments,
            complete=not more_pages and not limit_reached,
            limit_reached=limit_reached,
            cost_units=http.requests - start,
        )

    async def _fetch_board(
        self, http: PoliteClient, url: str, limit: int, on_progress, start: int = 0
    ) -> FetchResult:
        items: list[CommentRaw] = []
        seen: set[str] = set()
        title: str | None = None
        reached_end = False
        for page in range(1, MAX_BOARD_PAGES + 1):
            tree = parse((await http.get(f"{url}?page={page}")).text)
            if title is None:
                title = (
                    meta(tree, "og:title") or text_of(tree.css_first("title")) or ""
                ).strip() or None
            rows = tree.css("tr.table_body")
            if page == 1 and not rows:
                raise CollectorError(
                    "루리웹 글 목록을 찾지 못했습니다. 게시판이 없거나 화면 구조가 바뀌었을 수 "
                    "있습니다.",
                    "layout",
                )
            new = 0
            for row in rows:
                classes = (row.attributes.get("class") or "").split()
                if "notice" in classes or "best" in classes:
                    continue
                pid = text_of(row.css_first("td.id"))
                link = row.css_first("a.subject_link")
                if not pid.isdigit() or link is None or pid in seen:
                    continue
                seen.add(pid)
                new += 1
                time_node = row.css_first("td.time")
                items.append(
                    CommentRaw(
                        external_id=pid,
                        kind="post",
                        body=text_of(link),
                        url=f"{url}/read/{pid}",
                        author_display=text_of(row.css_first("td.writer")) or None,
                        posted_at=parse_kst(time_node.text()) if time_node else None,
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
                body = text_of(tree.css_first(".view_content"))
                if body:
                    it.body = f"{it.body}\n\n{body[:2000]}"
                if on_progress and i % 20 == 0:
                    on_progress(len(items))
        return FetchResult(
            post=PostRaw(external_id=self.external_id(url), url=url, title=title),
            comments=items,
            complete=reached_end,
            limit_reached=len(items) >= limit,
            cost_units=http.requests - start,
            kind="post",
        )
