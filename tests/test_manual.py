"""직접 붙여넣기: 저장·중복·법적 검토, 그리고 서버가 그 사이트에 접속하지 않는지."""

import pytest
from sqlalchemy import select

from app.models import Comment, LegalCandidate, WatchTarget
from tests.conftest import login

URL = "https://www.fmkorea.com/123456?utm_source=x"


def _paste(client, headers, *items, url=URL, **kw):
    return client.post("/api/v1/manual", json={"url": url, "items": list(items), **kw},
                       headers=headers)  # fmt: skip


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """어떤 접속 시도도 실패하게 만든다."""
    from collectors.http import PoliteClient

    async def boom(*a, **kw):
        raise AssertionError("직접 붙여넣은 글의 사이트에 접속하려 했습니다")

    monkeypatch.setattr(PoliteClient, "get", boom)
    monkeypatch.setattr(PoliteClient, "allowed", boom)


def test_paste_saves_once_and_appends(client) -> None:
    h = login(client)
    a = {"body": "가짜 심한 글", "author": "가짜닉", "posted_at": "2026-12-19T10:00:00"}
    res = _paste(client, h, a, {"body": "가짜 글 2"}, title="가짜 제목")
    assert res.status_code == 201, res.text
    out = res.json()
    assert (out["added"], out["duplicated"], out["candidate_ids"]) == (2, 0, [])

    again = _paste(client, h, a, {"body": "가짜 글 3"}).json()
    assert (again["added"], again["duplicated"]) == (1, 1)
    assert again["target_id"] == out["target_id"]

    # 먼저 붙여넣은 글이 삭제된 것으로 처리되지 않고, 제목도 유지된다
    rows = client.get(f"/api/v1/posts/{out['post_id']}/comments", headers=h).json()
    assert len(rows) == 3 and not any(r["deleted_at"] for r in rows)
    assert {r["posted_at"] for r in rows if r["posted_at"]} == {"2026-12-19T01:00:00Z"}
    post = client.get("/api/v1/posts", headers=h).json()[0]
    assert post["platform"] == "fmkorea" and post["title"] == "가짜 제목"


def test_manual_target_is_never_collected(client) -> None:
    h = login(client)
    tid = _paste(client, h, {"body": "가짜"}).json()["target_id"]
    t = client.get(f"/api/v1/targets/{tid}", headers=h).json()
    assert t["active"] is False and t["adapter"] == "manual"
    assert client.post(f"/api/v1/targets/{tid}/poll", headers=h).status_code == 409
    on = client.patch(f"/api/v1/targets/{tid}", json={"active": True}, headers=h)
    assert on.status_code == 409


def test_user_flagged_item_goes_to_legal_with_upload_only(client) -> None:
    h, other = login(client), login(client, "bob")
    item = {"body": "가짜 심한 글", "author": "가짜닉", "legal_flag": "모욕", "kind": "post"}
    cid = _paste(client, h, item).json()["candidate_ids"][0]
    assert _paste(client, h, item).json()["candidate_ids"] == [cid]  # 다시 넣어도 하나

    rows = client.get("/api/v1/legal/flagged", headers=h).json()
    assert len(rows) == 1 and rows[0]["candidate_id"] == cid and rows[0]["legal_flag"] == "모욕"
    assert client.get("/api/v1/legal/flagged", headers=other).json() == []
    d = client.get(f"/api/v1/legal/candidates/{cid}", headers=h).json()
    assert d["judged_by"] == "사용자" and d["author_display"] == "가짜닉"
    assert d["evidence_status"] == "skipped" and "캡처를 올려" in d["evidence_error"]
    assert client.post(f"/api/v1/legal/candidates/{cid}/capture", headers=h).status_code == 409


def test_rejects_bad_input_and_collected_links(client) -> None:
    h = login(client)
    assert _paste(client, h, {"body": "   "}).status_code == 422
    assert _paste(client, h, {"body": "가"}, url="ftp://example.com/x").status_code == 422
    assert _paste(client, h).status_code == 422
    link = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert client.post("/api/v1/targets", json={"url": link}, headers=h).status_code == 201
    assert _paste(client, h, {"body": "가"}, url=link).status_code == 409
    assert client.get("/api/v1/targets").status_code == 401


async def test_evidence_worker_skips_manual_without_access(session) -> None:
    from app.schemas.manual import ManualCreate, ManualItem
    from app.services.manual import add_items
    from autocollect import collect
    from tests.conftest import make_user
    from workers import evidence

    user = await make_user(session)
    await session.commit()
    out = await add_items(
        session, user.id, ManualCreate(url=URL, items=[ManualItem(body="가짜", legal_flag="협박")])
    )
    cid = out.candidate_ids[0]
    cand = await session.get(LegalCandidate, cid)
    cand.evidence_status = "pending"
    target = await session.get(WatchTarget, out.target_id)
    target.active = True  # 누가 DB 에서 켜더라도 수집하지 않는다
    await session.commit()
    assert await evidence._capture(cid) == {"skipped": "manual"}
    assert await collect._collect(out.target_id) == {"skipped": "manual"}
    assert (await session.execute(select(Comment.url))).scalar_one() == (
        "https://www.fmkorea.com/123456"
    )
