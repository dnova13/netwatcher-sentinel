"""DC인사이드 어댑터. 갤러리 글 목록과 글 하나의 댓글을 읽는다.

- 갤러리 목록 링크(…/board/lists/?id=…, 마이너·미니 갤러리 포함) → 최신 글 목록.
  기본은 제목만, BOARD_INCLUDE_BODY 면 글 페이지의 본문도 읽는다
- 글 링크(…/board/view/?id=…&no=…) → 댓글. 댓글은 스크립트가 실행돼야 나오므로 헤드리스
  브라우저로 글을 열고, 화면의 쪽 번호를 눌러 가며 보이는 댓글을 읽는다
  (내부 API 를 직접 부르지 않는다)
- robots.txt 가 막은 갤러리는 요청하지 않고, 차단되면 우회하지 않고 멈춘다
- DC 이용약관 제16조는 동의 없는 크롤링을 금지한다. 사용자가 알고 쓰기로 정했다 (2026-12-20)
"""

import re
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

from app.core.config import settings
from collectors.base import CollectorError, CommentRaw, FetchResult, PostRaw, ProgressFn
from collectors.htmlutil import now_kst, parse, parse_kst, text_of
from collectors.http import BlockedError, PoliteClient, is_captcha

_HOSTS = {"gall.dcinside.com", "m.dcinside.com"}
_PC = re.compile(r"^(?P<prefix>/mgallery|/mini|/person)?/board/(?P<kind>lists|view)/?$")
_MOBILE = re.compile(r"^/(?P<prefix>mini/)?board/(?P<gid>[\w-]+)(?:/(?P<no>\d+))?/?$")
_GID = re.compile(r"^[\w-]{1,60}$")
MAX_BOARD_PAGES = 60

MAX_COMMENT_PAGES = 10  # 화면에 한 번에 보이는 쪽 번호까지만 (한 쪽 100개)
_SHORT_DATE = re.compile(r"^\d{2}\.\d{2} \d")


def _comment_time(value: str, now: datetime | None = None) -> datetime | None:
    """올해 댓글은 '12.20 01:02:03' 처럼 연도 없이 나온다."""
    v = value.strip()
    if not _SHORT_DATE.match(v):
        return parse_kst(v) if v else None
    now = now or now_kst()
    when = parse_kst(f"{now.year}.{v}")
    if when and when > now + timedelta(days=1):
        when = parse_kst(f"{now.year - 1}.{v}")
    return when


def parse_comments(html: str, post_url: str) -> list[CommentRaw]:
    """글 화면 한 쪽에 보이는 댓글. 이모티콘만 있는 댓글, 삭제된 댓글, 광고는 뺀다."""
    items: list[CommentRaw] = []
    parent: str | None = None
    for li in parse(html).css('li[id^="comment_li_"], li[id^="reply_li_"]'):
        kind, _, no = (li.attributes.get("id") or "").partition("_li_")
        if kind == "comment":
            parent = no
        body = text_of(li.css_first("p.usertxt"))
        if not body or "dory" in (li.attributes.get("class") or "").split():
            continue
        writer = li.css_first(".gall_writer")
        attrs = writer.attributes if writer else {}
        nick = (attrs.get("data-nick") or "").strip()
        ip = (attrs.get("data-ip") or "").strip()
        items.append(
            CommentRaw(
                external_id=no,
                body=body,
                url=post_url,
                author_display=(f"{nick}({ip})" if ip else nick) or None,
                author_platform_id=(attrs.get("data-uid") or "").strip() or None,
                parent_external_id=parent if kind == "reply" else None,
                posted_at=_comment_time(text_of(li.css_first(".date_time"))),
            )
        )
    return items


async def render_comment_pages(url: str, http: PoliteClient) -> AsyncIterator[tuple[str, bool]]:
    """글을 브라우저로 한 번 열고 댓글 쪽을 차례로 넘기며 (HTML, 다음 쪽이 있는지) 를 준다."""
    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import async_playwright

    await http.check(url)

    async def route(r) -> None:
        # 댓글을 보는 데 필요한 DC 파일만 받는다 (광고·그림은 받지 않는다)
        host = urlparse(r.request.url).hostname or ""
        own = host == "dcinside.com" or host.endswith(".dcinside.com")
        if own and r.request.resource_type not in ("image", "media", "font"):
            await r.continue_()
        else:
            await r.abort()

    timeout = settings.CAPTURE_TIMEOUT_SECONDS * 1000
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                probe = await browser.new_page()
                ua = f"{await probe.evaluate('navigator.userAgent')} {settings.HTTP_USER_AGENT}"
                await probe.close()
                context = await browser.new_context(
                    user_agent=ua, locale="ko-KR", timezone_id="Asia/Seoul",
                    viewport={"width": 1280, "height": 900}, service_workers="block",
                )  # fmt: skip
                await context.route("**/*", route)
                page = await context.new_page()
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
                http.requests += 1
                if resp is not None and resp.status in (403, 429):
                    raise BlockedError(
                        f"DC 가 요청을 차단했습니다 (HTTP {resp.status}). 수집을 멈춥니다."
                    )
                if resp is not None and resp.status >= 400:
                    raise CollectorError(
                        "글을 열 수 없습니다 (삭제되었거나 주소가 틀림).", "not_found"
                    )
                try:
                    await page.wait_for_selector('li[id^="comment_li_"]', timeout=12_000)
                except PlaywrightError:
                    html = await page.content()
                    if is_captcha(html):
                        raise BlockedError(
                            "DC 가 사람인지 확인(캡차)을 요구합니다. 우회하지 않고 멈춥니다.",
                            "captcha",
                        ) from None
                    yield html, False  # 댓글이 없거나 화면이 다르다
                    return
                for number in range(2, MAX_COMMENT_PAGES + 2):
                    link = page.locator(".cmt_paging a", has_text=re.compile(rf"^\s*{number}\s*$"))
                    more = await link.count() > 0
                    yield await page.content(), more
                    if not more:
                        return
                    await page.wait_for_timeout(max(http.interval, 1.0) * 1000)
                    await link.first.click()
                    http.requests += 1
                    await page.locator(
                        ".cmt_paging em", has_text=re.compile(rf"^\s*{number}\s*$")
                    ).first.wait_for(state="attached", timeout=12_000)
            finally:
                await browser.close()
    except PlaywrightError as e:
        raise CollectorError(
            f"DC 글을 읽지 못했습니다: {e.message.splitlines()[0]}", "site_error"
        ) from e


class DCInsideAdapter:
    name = "dcinside"
    platform = "dc"

    def __init__(self, http: PoliteClient | None = None, pages=render_comment_pages) -> None:
        self._http = http
        self._pages = pages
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
        limit = limit or settings.MAX_ITEMS_PER_ANALYSIS
        http = self._http or PoliteClient()
        start = http.requests
        try:
            if self.is_board(url):
                return await self._fetch_board(http, url, limit, on_progress, start)
            return await self._fetch_comments(http, url, limit, on_progress, start)
        finally:
            self.last_units = http.requests - start
            if self._http is None:
                await http.aclose()

    async def _fetch_comments(
        self, http: PoliteClient, url: str, limit: int, on_progress, start: int = 0
    ) -> FetchResult:
        target = self.normalize_url(url)
        found: dict[str, CommentRaw] = {}
        title: str | None = None
        more = False
        # 중간에 멈춰도 브라우저가 바로 닫히게 한다
        async with aclosing(self._pages(target, http)) as pages:
            async for html, more in pages:  # noqa: B007
                if title is None:
                    tree = parse(html)
                    title = text_of(tree.css_first(".title_subject")) or None
                page = parse_comments(html, target)
                if title is None:
                    raise CollectorError(
                        "DC 글 화면을 알아보지 못했습니다. 구조가 바뀌었을 수 있습니다.", "layout"
                    )
                found.update((c.external_id, c) for c in page)
                if on_progress:
                    on_progress(min(len(found), limit))
                if len(found) >= limit:
                    break
        items = sorted(
            found.values(),
            key=lambda c: c.posted_at.timestamp() if c.posted_at else 0,
            reverse=True,
        )
        return FetchResult(
            post=PostRaw(external_id=self.external_id(url), url=target, title=title),
            comments=items[:limit],
            complete=False,  # 이모티콘 댓글 등을 빼므로 삭제 감지에 쓰지 않는다
            limit_reached=len(items) > limit or (len(items) >= limit and more),
            cost_units=http.requests - start,
        )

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
            rows = tree.css("tr.ub-content")
            if page == 1 and not rows:
                raise CollectorError(
                    "DC 글 목록을 찾지 못했습니다. "
                    "갤러리가 없거나 화면 구조가 바뀌었을 수 있습니다.",
                    "layout",
                )
            for row in rows:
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
