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
from collectors.dcinside import DCInsideAdapter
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
async def test_robots_server_error_means_disallow_all() -> None:
    respx.get("https://down.test/robots.txt").mock(return_value=httpx.Response(503))
    http, _ = polite()
    with pytest.raises(RobotsDisallowedError):
        await http.get("https://down.test/page")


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
    d = registry.resolve("https://gall.dcinside.com/mgallery/board/lists/?id=abc&page=3")
    assert d.normalize_url("https://gall.dcinside.com/mgallery/board/lists/?id=abc&page=3") == (
        "https://gall.dcinside.com/mgallery/board/lists/?id=abc"
    )
    with pytest.raises(registry.UnsupportedSiteError, match="DC 글의 댓글은 지원하지 않습니다"):
        registry.resolve("https://gall.dcinside.com/board/view/?id=abc&no=1")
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


async def test_dc_view_link_is_rejected_without_request() -> None:
    with pytest.raises(CollectorError, match="DC 글의 댓글은 지원하지 않습니다"):
        await DCInsideAdapter(PoliteClient()).fetch(
            "https://gall.dcinside.com/board/view/?id=a&no=1"
        )
