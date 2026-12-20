"""HTML 어댑터(루리웹·DC)와 공통 HTTP 계층 테스트.

테스트 자료(tests/fixtures)는 실제 사이트 HTML 의 구조만 본뜬 가짜 내용이다 (실제 이용자 글 없음).
"""

from datetime import datetime
from pathlib import Path

import httpx
import pytest
import respx

from collectors import registry
from collectors.base import CollectorError
from collectors.dcinside import DCInsideAdapter, _comment_time
from collectors.htmlutil import KST, parse_kst
from collectors.http import BlockedError, PoliteClient, RobotsDisallowedError
from collectors.robots import RobotsRules
from collectors.ruliweb import RuliwebAdapter

FIX = Path(__file__).parent / "fixtures"
RULI = "https://bbs.ruliweb.com/community/board/300143"
DC = "https://gall.dcinside.com/board/lists/?id=testgall"


class FakeSleep:
    def __init__(self) -> None:
        self.calls: list[float] = []
        self.now = 1000.0

    async def __call__(self, s: float) -> None:
        self.calls.append(s)
        self.now += s

    def clock(self) -> float:
        return self.now


def polite(interval: float = 1.0) -> tuple[PoliteClient, FakeSleep]:
    fs = FakeSleep()
    return PoliteClient(interval=interval, sleep=fs, clock=fs.clock), fs


def allow_all(host: str) -> None:
    respx.get(f"https://{host}/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /")
    )


# ---- robots.txt --------------------------------------------------------------------
def test_robots_wildcards_longest_match_and_agent_groups() -> None:
    r = RobotsRules(
        """
        User-agent: ClaudeBot
        User-agent: GPTBot
        Disallow: /

        User-agent: *
        Allow: /
        Disallow: /board/lists/?id=cat
        Disallow: /*cate=
        Disallow: /private$
        Allow: /board/lists/?id=cat_ok
        Crawl-delay: 3
        """
    )
    ua = "netwatcher-sentinel"
    assert r.allowed("https://x/board/lists/?id=programming&page=2", ua)
    assert not r.allowed("https://x/board/lists/?id=cat&page=1", ua)
    assert r.allowed("https://x/board/lists/?id=cat_ok", ua)  # 더 긴 Allow 가 이긴다
    assert not r.allowed("https://x/community/board/1?&cate=519", ua)  # '*' 와일드카드
    assert not r.allowed("https://x/private", ua) and r.allowed("https://x/private/x", ua)  # '$'
    assert not r.allowed("https://x/anything", "GPTBot/1.0")  # 이름이 맞는 그룹이 우선
    assert r.crawl_delay(ua) == 3
    assert RobotsRules("User-agent: *\nDisallow: /").allowed("https://x/", ua) is False
    assert RobotsRules("").allowed("https://x/", ua) is True


@respx.mock
async def test_polite_client_respects_robots_interval_and_blocks() -> None:
    respx.get("https://s.test/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /secret\nCrawl-delay: 2")
    )
    respx.get("https://s.test/a").mock(return_value=httpx.Response(200, text="ok"))
    respx.get("https://s.test/forbidden").mock(return_value=httpx.Response(403, text="no"))
    respx.get("https://s.test/captcha").mock(
        return_value=httpx.Response(200, text="<form>자동입력 방지 문자를 입력하세요</form>")
    )
    secret = respx.get("https://s.test/secret")
    http, fs = polite(interval=1.0)
    await http.get("https://s.test/a")
    await http.get("https://s.test/a")
    assert fs.calls == [2.0]  # Crawl-delay(2초)가 기본 간격(1초)보다 길면 그것을 따른다
    with pytest.raises(RobotsDisallowedError):
        await http.get("https://s.test/secret")
    assert not secret.called  # 막힌 주소는 요청 자체를 보내지 않는다
    with pytest.raises(BlockedError):
        await http.get("https://s.test/forbidden")
    with pytest.raises(BlockedError, match="캡차"):
        await http.get("https://s.test/captcha")
    # robots.txt 는 한 번만 받는다
    assert respx.routes[0].call_count == 1
    sent = respx.calls.last.request.headers["user-agent"]
    assert sent.startswith("netwatcher-sentinel")  # 브라우저로 위장하지 않는다


@respx.mock
async def test_robots_server_error_stops_but_is_not_called_a_ban() -> None:
    respx.get("https://down.test/robots.txt").mock(return_value=httpx.Response(503))
    http, _ = polite()
    page = respx.get("https://down.test/page")
    with pytest.raises(CollectorError, match="읽지 못해") as e:
        await http.get("https://down.test/page")
    assert e.value.reason == "network" and not isinstance(e.value, RobotsDisallowedError)
    assert not page.called and await http.allowed("https://down.test/page") is False


@respx.mock
async def test_failure_reasons_and_missing_board_rows() -> None:
    allow_all("gall.dcinside.com")
    allow_all("bbs.ruliweb.com")
    board = respx.get("https://gall.dcinside.com/board/lists/")
    http, _ = polite(0)
    cases = [
        (httpx.Response(403), "blocked"),
        (httpx.Response(404), "not_found"),
        (httpx.Response(500), "site_error"),
        (httpx.Response(200, text="<p>보안문자를 입력하세요</p>"), "captcha"),
        (httpx.Response(200, text="<p>새 화면</p>"), "layout"),
    ]
    for response, reason in cases:
        board.mock(return_value=response)
        with pytest.raises(CollectorError) as e:
            await DCInsideAdapter(http).fetch(DC)
        assert e.value.reason == reason
    respx.get(RULI).mock(return_value=httpx.Response(200, text="<p>새 화면</p>"))
    with pytest.raises(CollectorError) as e:
        await RuliwebAdapter(http).fetch(RULI)
    assert e.value.reason == "layout"


def test_parse_kst_formats() -> None:
    now = datetime(2026, 12, 19, 10, 0, tzinfo=KST)
    assert parse_kst("2026-12-19 08:48:12", now) == datetime(2026, 12, 19, 8, 48, 12, tzinfo=KST)
    assert parse_kst("2026.12.19 (09:07:42)", now) == datetime(2026, 12, 19, 9, 7, 42, tzinfo=KST)
    assert parse_kst("26.12.19 09:08 ", now) == datetime(2026, 12, 19, 9, 8, tzinfo=KST)
    assert parse_kst("26/12/18", now) == datetime(2026, 12, 18, tzinfo=KST)
    assert parse_kst("09:11", now) == datetime(2026, 12, 19, 9, 11, tzinfo=KST)
    assert parse_kst("23:50", now) == datetime(2026, 12, 18, 23, 50, tzinfo=KST)  # 미래면 어제
    assert parse_kst("12.31", now) == datetime(2025, 12, 31, tzinfo=KST)
    assert parse_kst("어제", now) is None


# ---- 주소 판별 ---------------------------------------------------------------------
def test_registry_routes_and_explains_unsupported() -> None:
    a = registry.resolve("https://m.ruliweb.com/community/board/300143/read/77?x=1")
    assert (
        a.name == "ruliweb"
        and registry.link_kind(a, "https://bbs.ruliweb.com/community/board/300143") == "board"
    )
    assert (
        a.normalize_url("https://m.ruliweb.com/community/board/300143/read/77?x=1")
        == f"{RULI}/read/77"
    )
    dc = "https://gall.dcinside.com"
    d = registry.resolve(f"{dc}/mgallery/board/lists/?id=abc&page=3")
    assert d.normalize_url(f"{dc}/mgallery/board/lists/?id=abc&page=3") == (
        f"{dc}/mgallery/board/lists/?id=abc"
    )
    assert registry.link_kind(d, f"{dc}/board/lists/?id=abc") == "board"
    assert registry.link_kind(d, f"{dc}/board/view/?id=abc&no=1") == "post"
    for url, name in [
        ("https://n.news.naver.com/article/469/0000972396", "네이버 뉴스"),
        ("https://v.daum.net/v/20261219090212609", "다음 뉴스"),
        ("https://www.fmkorea.com/123", "에펨코리아"),
    ]:
        with pytest.raises(registry.UnsupportedSiteError, match=f"{name}는 robots.txt"):
            registry.resolve(url)


# ---- 루리웹 ------------------------------------------------------------------------
@respx.mock
async def test_ruliweb_post_comments() -> None:
    allow_all("bbs.ruliweb.com")
    respx.get(f"{RULI}/read/77").mock(
        return_value=httpx.Response(
            200, text=(FIX / "ruliweb_post.html").read_text(encoding="utf-8")
        )
    )
    http, _ = polite(0)
    res = await RuliwebAdapter(http).fetch(f"{RULI}/read/77")
    assert res.post.title == "가짜 글 제목"
    assert res.post.posted_at == datetime(2026, 12, 19, 9, 7, 42, tzinfo=KST)
    assert "둘째 줄" in (res.post.description or "")
    # 베스트 중복·빈 댓글 제외, 최신순
    assert [c.external_id for c in res.comments] == ["904", "902", "901"]
    first = next(c for c in res.comments if c.external_id == "901")
    assert first.body == "첫 댓글\n두 줄" and first.author_display == "가짜닉A"
    assert first.author_platform_id == "11" and first.url == f"{RULI}/read/77#ct_901"
    assert next(c for c in res.comments if c.external_id == "902").parent_external_id == "901"
    assert res.complete is True and res.cost_units == 1  # 위·아래 같은 번호 버튼은 한 페이지


@respx.mock
async def test_ruliweb_post_with_more_comment_pages_is_incomplete_and_limited() -> None:
    allow_all("bbs.ruliweb.com")
    html = (
        (FIX / "ruliweb_post.html")
        .read_text(encoding="utf-8")
        .replace("PAGE2", '<span class="btn_num" data-page="2">2</span>')
    )
    respx.get(f"{RULI}/read/77").mock(return_value=httpx.Response(200, text=html))
    http, _ = polite(0)
    res = await RuliwebAdapter(http).fetch(f"{RULI}/read/77", limit=2)
    assert [c.external_id for c in res.comments] == ["904", "902"]
    assert res.complete is False and res.limit_reached is True


def _ruli_rows(ids: range) -> str:
    return "\n".join(
        f'<tr class="table_body blocktarget"><td class="id"> {i} </td><td class="subject">'
        f'<a class="subject_link" href="{RULI}/read/{i}?"> 제목 {i} </a></td>'
        f'<td class="writer text_over"><a>가짜{i}</a></td><td class="time"> 26.12.18 </td></tr>'
        for i in ids
    )


@respx.mock
async def test_ruliweb_board_pages_until_limit(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "BOARD_INCLUDE_BODY", False)
    allow_all("bbs.ruliweb.com")
    tpl = (FIX / "ruliweb_board.html").read_text(encoding="utf-8")
    route = respx.get(RULI)
    route.side_effect = [
        httpx.Response(200, text=tpl.replace("ROWS", _ruli_rows(range(30, 20, -1)))),
        # 다음 페이지로 넘어가는 사이 새 글이 올라와 한 칸씩 밀린 경우 (중복 제거)
        httpx.Response(200, text=tpl.replace("ROWS", _ruli_rows(range(21, 11, -1)))),
    ]
    http, _ = polite(0)
    seen: list[int] = []
    res = await RuliwebAdapter(http).fetch(RULI, limit=15, on_progress=seen.append)
    assert res.kind == "post" and res.post.title == "가짜 게시판"
    assert [c.external_id for c in res.comments] == [str(i) for i in range(30, 15, -1)]
    assert {c.kind for c in res.comments} == {"post"}
    assert res.comments[0].body == "제목 30" and res.comments[0].url == f"{RULI}/read/30"
    assert res.limit_reached is True and res.complete is False
    assert route.calls[1].request.url.params["page"] == "2" and seen == [10, 15]


@respx.mock
async def test_ruliweb_board_includes_body_when_enabled(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "BOARD_INCLUDE_BODY", True)
    allow_all("bbs.ruliweb.com")
    tpl = (FIX / "ruliweb_board.html").read_text(encoding="utf-8")
    respx.get(RULI).mock(
        return_value=httpx.Response(200, text=tpl.replace("ROWS", _ruli_rows(range(2, 0, -1))))
    )
    for i in (1, 2):
        respx.get(f"{RULI}/read/{i}").mock(
            return_value=httpx.Response(200, text=f'<div class="view_content">본문 {i}</div>')
        )
    http, _ = polite(0)
    res = await RuliwebAdapter(http).fetch(RULI, limit=2)
    assert [c.body for c in res.comments] == ["제목 2\n\n본문 2", "제목 1\n\n본문 1"]


# ---- DC ----------------------------------------------------------------------------
def _dc_rows(ids: range) -> str:
    out = []
    for i in ids:
        writer = (
            f'data-nick="고닉{i}" data-uid="uid{i}" data-ip=""'
            if i % 2
            else f'data-nick="ㅇㅇ" data-uid="" data-ip="1.{i}"'
        )
        tit = (
            f'<a href="/board/view/?id=testgall&no={i}&page=1">'
            f'<em class="icon_img icon_txt"></em>글 {i}</a>'
            ' <a class="reply_numbox"><span class="reply_num">[3]</span></a>'
        )
        out.append(
            f'<tr class="ub-content us-post" data-no="{i}" data-type="icon_txt">'
            f'<td class="gall_num">{i}</td><td class="gall_tit ub-word">{tit}</td>'
            f'<td class="gall_writer ub-writer" {writer}></td>'
            f'<td class="gall_date" title="2026-12-19 08:{i % 60:02d}:00">08:{i % 60:02d}</td></tr>'
        )
    return "\n".join(out)


@respx.mock
async def test_dc_board_rows_authors_and_paging(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "BOARD_INCLUDE_BODY", False)
    allow_all("gall.dcinside.com")
    tpl = (FIX / "dc_board.html").read_text(encoding="utf-8")
    route = respx.get("https://gall.dcinside.com/board/lists/")
    route.side_effect = [
        httpx.Response(200, text=tpl.replace("ROWS", _dc_rows(range(10, 5, -1)))),
        httpx.Response(200, text=tpl.replace("ROWS", "")),  # 마지막 페이지 다음은 빈 목록
    ]
    http, _ = polite(0)
    res = await DCInsideAdapter(http).fetch(DC, limit=100)
    assert res.post.title == "가짜 갤러리" and res.kind == "post"
    assert [c.external_id for c in res.comments] == [
        "10",
        "9",
        "8",
        "7",
        "6",
    ]  # 설문·광고·공지 제외
    odd, even = res.comments[1], res.comments[0]
    assert odd.author_display == "고닉9" and odd.author_platform_id == "uid9"
    assert (
        even.author_display == "ㅇㅇ(1.10)" and even.author_platform_id is None
    )  # 유동은 IP 앞자리 그대로
    assert even.body == "글 10"  # 아이콘·댓글 수 제외
    assert even.url == "https://gall.dcinside.com/board/view/?id=testgall&no=10"
    assert even.posted_at == datetime(2026, 12, 19, 8, 10, tzinfo=KST)
    assert res.complete is True and res.limit_reached is False and res.cost_units == 2


@respx.mock
async def test_dc_gallery_blocked_by_robots_is_not_requested() -> None:
    respx.get("https://gall.dcinside.com/robots.txt").mock(
        return_value=httpx.Response(
            200, text="User-agent: *\nAllow: /\nDisallow: /board/lists/?id=testgall"
        )
    )
    lists = respx.get("https://gall.dcinside.com/board/lists/")
    http, _ = polite(0)
    with pytest.raises(RobotsDisallowedError):
        await DCInsideAdapter(http).fetch(DC)
    assert not lists.called


DC_VIEW = "https://gall.dcinside.com/board/view/?id=testgall&no=7"


def dc_comment(no: int, body: str, when: str, *, kind="comment", ip="", uid="", cls="") -> str:
    text = f'<p class="usertxt ub-word">{body}</p>' if body else '<div class="comment_dccon"></div>'
    return (
        f'<li id="{kind}_li_{no}" class="ub-content {cls}"><div class="cmt_info">'
        f'<span class="gall_writer" data-nick="가짜닉{no}" data-uid="{uid}" data-ip="{ip}"></span>'
        f'{text}<span class="date_time">{when}</span></div></li>'
    )


def dc_view(*rows: str) -> str:
    return f'<span class="title_subject">가짜 글</span><ul class="cmt_list">{"".join(rows)}</ul>'


def dc_pages(*htmls: str, opened: list | None = None):
    async def pages(url, http):
        for i, html in enumerate(htmls):
            if opened is not None:
                opened.append(i)
            yield html, i < len(htmls) - 1

    return pages


async def test_dc_comments_from_view_pages() -> None:
    first = dc_view(
        dc_comment(1, "첫 댓글<br>둘째 줄", "2026.01.02 03:04:05", ip="1.2"),
        dc_comment(2, "답글", "2026.01.02 04:00:00", kind="reply", uid="someone"),
        dc_comment(3, "", "2026.01.02 05:00:00"),
        dc_comment(4, "광고", "2026.01.02 06:00:00", cls="dory"),
    )
    # 1번은 2쪽에 다시 나와도 한 번만 센다
    second = dc_view(
        dc_comment(1, "첫 댓글<br>둘째 줄", "2026.01.02 03:04:05"),
        dc_comment(5, "마지막", "2026.01.03 00:00:00"),
    )
    res = await DCInsideAdapter(PoliteClient(), dc_pages(first, second)).fetch(DC_VIEW)
    assert res.kind == "comment" and res.post.title == "가짜 글" and not res.limit_reached
    assert [c.external_id for c in res.comments] == ["5", "2", "1"]  # 최신순
    last, reply, top = res.comments
    assert top.body == "첫 댓글\n둘째 줄" and reply.parent_external_id == "1"
    assert reply.author_platform_id == "someone" and last.url == DC_VIEW


async def test_dc_comments_stop_at_limit() -> None:
    opened: list[int] = []
    pages = [dc_view(dc_comment(i, f"글{i}", f"2026.01.0{i} 00:00:00")) for i in (1, 2, 3)]
    res = await DCInsideAdapter(PoliteClient(), dc_pages(*pages, opened=opened)).fetch(
        DC_VIEW, limit=2
    )
    assert len(res.comments) == 2 and res.limit_reached and opened == [0, 1]


async def test_dc_comments_empty_and_unknown_page() -> None:
    empty = await DCInsideAdapter(PoliteClient(), dc_pages(dc_view())).fetch(DC_VIEW)
    assert empty.comments == []
    with pytest.raises(CollectorError, match="알아보지 못했습니다"):
        await DCInsideAdapter(PoliteClient(), dc_pages("<p>점검 중</p>")).fetch(DC_VIEW)


@respx.mock
async def test_dc_comments_respect_robots() -> None:
    respx.get("https://gall.dcinside.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /board/view/?id=testgall")
    )
    with pytest.raises(RobotsDisallowedError):
        await DCInsideAdapter(PoliteClient()).fetch(DC_VIEW)


def test_dc_short_dates() -> None:
    now = datetime(2026, 1, 5, tzinfo=KST)
    assert _comment_time("01.04 10:20:30", now) == datetime(2026, 1, 4, 10, 20, 30, tzinfo=KST)
    assert _comment_time("12.31 10:00:00", now) == datetime(2025, 12, 31, 10, tzinfo=KST)
    assert _comment_time("", now) is None
