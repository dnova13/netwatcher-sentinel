"""처음 보는 사이트 자동 분석과 범용 추출기 (가짜 HTML, 가짜 응답만 사용)."""

import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.core import netguard
from app.models import Comment, SiteProfile, WatchTarget
from collectors import registry
from collectors.base import CollectorError
from collectors.generic import ExtractRules, GenericAdapter, extract, normalize_url
from collectors.htmlutil import parse
from collectors.http import PoliteClient
from site_learner.dom import find_candidates
from site_learner.learn import learn
from site_learner.llm import ask_rules, skeleton
from tests.conftest import login, make_user

FIX = Path(__file__).parent / "fixtures"
LIST = (FIX / "generic_list.html").read_text(encoding="utf-8")
TABLE = (FIX / "generic_table.html").read_text(encoding="utf-8")
URL = "https://board.example.com/read/1"


@pytest.fixture
def public(monkeypatch):
    """example.com 은 공개 주소, 나머지 이름은 내부 주소로 해석한다."""

    async def resolve(host: str) -> list[str]:
        return ["93.184.216.34"] if host.endswith("example.com") else ["10.0.0.5"]

    monkeypatch.setattr(netguard, "_resolve", resolve)
    netguard._cache.clear()
    yield
    netguard._cache.clear()


def _client(pages: dict[str, str], robots: str = "") -> PoliteClient:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        return httpx.Response(200, html=pages[req.url.path])

    return PoliteClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), interval=0)


# ---- 댓글 위치 찾기 --------------------------------------------------------------
def test_dom_finds_comment_list_not_menu_or_related() -> None:
    found = find_candidates(parse(LIST))
    assert len(found) == 1  # 닉네임·시각만 있는 안쪽 요소는 후보가 아니다
    best = found[0]
    assert best.count == 3 and best.rules.id_attr == "data-reply-id"
    rows = extract(parse(LIST), best.rules)
    assert [r.author_display for r in rows] == ["가짜닉1", "가짜닉2", "가짜닉1"]
    assert [r.external_id for r in rows] == ["101", "102", "103"]
    assert rows[1].body == "두 번째\n줄바꿈 댓글"
    assert rows[0].posted_at.isoformat() == "2026-12-19T15:20:00+09:00"
    assert not any("신고" in r.body for r in rows)


def test_dom_finds_table_without_row_class_and_relative_time() -> None:
    best = find_candidates(parse(TABLE))[0]
    rows = extract(parse(TABLE), best.rules)
    assert [r.author_display for r in rows] == ["가짜A", "가짜B"]
    assert rows[0].body == "표로 된 댓글 하나" and all(r.posted_at for r in rows)
    # 상대 시각은 볼 때마다 달라지므로 식별값에 영향을 주지 않는다
    later = extract(parse(TABLE.replace("3시간 전", "4시간 전")), best.rules)
    assert [r.external_id for r in later] == [r.external_id for r in rows]


def test_dom_reads_english_time_and_author_without_class() -> None:
    html = (FIX / "generic_english.html").read_text(encoding="utf-8")
    rows = extract(parse(html), find_candidates(parse(html))[0].rules)
    assert [(r.external_id, r.author_display, r.body) for r in rows] == [
        ("501", "fake_a", "First fake comment"),
        ("502", "fake_b", "Second fake comment"),
    ]
    assert all(r.posted_at for r in rows)


def test_post_list_alone_is_not_offered_as_comments() -> None:
    row = '<div class="list_item"><a class="list_title" href="/{0}">글 제목 {0}</a>'
    row += '<span class="timestamp">12-{0}</span></div>'
    html = "<div class='board'>" + "".join(row.format(i) for i in range(10, 16)) + "</div>"
    assert find_candidates(parse(html)) == []


def test_same_text_twice_gets_separate_ids() -> None:
    html = "<ul>" + '<li class="c"><b class="nick">가</b><p class="t">ㅋㅋ</p></li>' * 2 + "</ul>"
    ids = [r.external_id for r in extract(parse(html), ExtractRules(item="li.c", author="b.nick"))]
    assert len(set(ids)) == 2


def test_skeleton_never_contains_page_text() -> None:
    sk = skeleton(parse(LIST))
    for secret in ("가짜닉", "댓글입니다", "101", "관련 글", "/1"):
        assert secret not in sk
    assert "[TIME]" in sk and "reply-item" in sk


async def test_llm_rules_are_checked_before_use() -> None:
    async def good(system: str, user: str) -> str:
        return json.dumps({"item": "li.reply-item", "author": "span.writer", "body": "div.txt"})

    async def bad(system: str, user: str) -> str:
        return '{"item": "li[[["}'

    rules = await ask_rules(parse(LIST), good, False)
    assert rules and len(extract(parse(LIST), rules)) == 3
    assert await ask_rules(parse(LIST), bad, False) is None


async def test_learn_reports_when_nothing_found(public) -> None:
    http = _client({"/read/1": "<html><body><p>댓글 없음</p></body></html>"})
    with pytest.raises(CollectorError, match="직접 붙여넣기"):
        await learn(URL, http=http, render=False)


# ---- 접속 안전장치 ----------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/", "http://127.0.0.1/", "http://169.254.169.254/latest",
        "http://[::1]/", "https://intranet.corp/", "ftp://example.com/",
        "https://example.com:6379/", "https://user@example.com/",
    ],
)  # fmt: skip
async def test_private_addresses_are_refused(url: str, public, monkeypatch) -> None:
    async def literal(host: str) -> list[str]:
        table = {"localhost": "127.0.0.1", "intranet.corp": "10.0.0.5"}
        return [table.get(host, "93.184.216.34" if "example" in host else host)]

    monkeypatch.setattr(netguard, "_resolve", literal)
    with pytest.raises(netguard.PrivateAddressError):
        await netguard.assert_public_url(url)


async def test_redirect_to_private_address_is_refused(public, monkeypatch) -> None:
    from collectors import generic

    asked: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.host)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "http://db.internal/admin"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        generic.httpx, "AsyncClient",
        lambda **kw: real(**kw, transport=httpx.MockTransport(handler)),
    )  # fmt: skip
    with pytest.raises(netguard.PrivateAddressError):
        await generic.load_html(URL, False)
    assert "db.internal" not in asked


async def test_generic_fetch_respects_robots(public) -> None:
    rules = ExtractRules(item="li.reply-item", author="span.writer", body="div.txt")
    ok = await GenericAdapter(rules, _client({"/read/1": LIST})).fetch(URL)
    assert ok.post.title == "가짜 글 제목" and len(ok.comments) == 3 and ok.complete is False
    blocked = _client({"/read/1": LIST}, robots="User-agent: *\nDisallow: /")
    with pytest.raises(CollectorError, match="robots"):
        await GenericAdapter(rules, blocked).fetch(URL)


def test_known_sites_never_fall_through_to_generic() -> None:
    for url in (
        "https://gall.dcinside.com/x", "https://bbs.ruliweb.com/x",
        "https://www.fmkorea.com/123", "https://n.news.naver.com/article/1/2",
    ):  # fmt: skip
        with pytest.raises(registry.UnsupportedSiteError) as e:
            registry.resolve(url)
        assert not isinstance(e.value, registry.UnknownSiteError)
    with pytest.raises(registry.UnknownSiteError):
        registry.resolve(URL)


def test_normalize_drops_tracking_and_fragment() -> None:
    assert normalize_url("board.example.com/r?utm_source=x&no=3#c1") == (
        "https://board.example.com/r?no=3"
    )


# ---- 분석 → 확인 → 등록 → 수집 -----------------------------------------------------
async def test_learn_job_verify_and_collect(session, public, monkeypatch) -> None:
    from app.services.site import SiteService
    from app.services.target import NeedsAnalysisError, TargetService
    from autocollect import collect
    from workers import site_learn

    user = await make_user(session)
    uid = user.id
    await session.commit()
    from app.schemas.target import TargetCreate

    with pytest.raises(NeedsAnalysisError):
        await TargetService(session, uid).create(TargetCreate(url=URL))

    http = _client({"/read/1": LIST, "/read/2": "<html><body>빈 글</body></html>"})

    async def fake_learn(url, ask):
        return await learn(url, http=http, render=False)

    monkeypatch.setattr(site_learn, "learn", fake_learn)
    svc = SiteService(session, uid)
    p = await svc.analyze(URL)
    assert (await site_learn._learn(p.id))["candidates"] >= 1
    await session.refresh(p)
    assert p.status == "draft" and p.candidates[0]["samples"][0]["author"] == "가짜닉1"

    # 확인 전에는 쓰지 않고, 확인하면 미리보기(남의 글)를 지운다
    with pytest.raises(NeedsAnalysisError):
        await TargetService(session, uid).create(TargetCreate(url=URL))
    p = await svc.verify(p.id, 0)
    assert p.status == "verified" and p.candidates is None

    target, source = await TargetService(session, uid).create(TargetCreate(url=URL))
    assert source.name == "generic:board.example.com" and source.adapter == "generic"
    monkeypatch.setattr(collect, "GenericAdapter", lambda rules: GenericAdapter(rules, http))
    monkeypatch.setattr("workers.queues.enqueue_classify", lambda post_id: True)
    assert (await collect._collect(target.id))["new"] == 3
    assert len((await session.execute(select(Comment.id))).all()) == 3

    # 댓글을 세 번 연달아 못 찾으면 구조가 바뀐 것으로 보고 멈춘다
    other, _ = await TargetService(session, uid).create(
        TargetCreate(url="https://board.example.com/read/2")
    )
    for _ in range(3):
        await collect._collect(other.id)
    t = await session.get(WatchTarget, other.id)
    prof = await session.get(SiteProfile, p.id)
    await session.refresh(t)
    await session.refresh(prof)
    assert prof.status == "broken" and t.active is False and "다시 분석" in t.last_error


def test_sites_api_is_per_user_and_refuses_blocked_sites(client, public, monkeypatch) -> None:
    from app.api.v1.endpoints import sites

    monkeypatch.setattr(sites, "_enqueue", lambda pid: True)
    alice, bob = login(client, "alice"), login(client, "bob")
    res = client.post("/api/v1/targets", json={"url": URL}, headers=alice)
    assert res.status_code == 422 and res.json()["code"] == "NEEDS_ANALYSIS"
    made = client.post("/api/v1/sites", json={"url": URL}, headers=alice)
    assert made.status_code == 202 and made.json()["status"] == "analyzing"
    pid = made.json()["id"]
    assert client.get(f"/api/v1/sites/{pid}", headers=bob).status_code == 404
    body = {"candidate": 0}
    assert client.post(f"/api/v1/sites/{pid}/verify", json=body, headers=alice).status_code == 409
    for url in ("https://www.fmkorea.com/1", "http://intranet.corp/x"):
        bad = client.post("/api/v1/sites", json={"url": url}, headers=alice)
        assert bad.status_code == 422, url
