"""5단계 증거 파이프라인: 시점 증명, 저장소, 재검증, 후보 생성, 증거 작업, 후보 API.

페이지 캡처(Playwright)와 시점 증명 서버는 가짜로 바꾼다. 저장소는 임시 폴더(FilesystemStore).
"""

import asyncio
import hashlib
import stat
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from asn1crypto import tsp
from sqlalchemy import func, select, text

from app.models import (
    AuditLog,
    ClassificationFinal,
    ClassificationRun,
    EvidenceFile,
    LegalCandidate,
    ReviewQueue,
)
from app.services import legal
from app.services.classification import pending_items, save_outcomes
from app.services.evidence import capture as cap
from app.services.evidence import store as evidence_store
from app.services.evidence import tsa
from app.services.evidence.store import FilesystemStore, StoreError, set_store
from app.services.ingest import ingest
from classifiers.base import CallResult, Context, Result, Usage
from classifiers.batch import Outcome
from collectors.base import CommentRaw, FetchResult, PostRaw
from tests.conftest import login, make_target, make_user

FIX = Path(__file__).parent / "fixtures"
VID = "dQw4w9WgXcQ"
TSA_DIGEST = hashlib.sha256(b"netwatcher-sentinel test fixture").digest()
TSA_NONCE = 1234567


# ---- 시점 증명 ---------------------------------------------------------------------
def test_tsa_response_is_checked_against_hash_and_nonce() -> None:
    body = (FIX / "tsa_response.der").read_bytes()  # 실제 TSA 응답 (고정 문자열의 해시)
    r = tsa.parse_response(body, TSA_DIGEST, TSA_NONCE)
    assert r.gen_time.year >= 2026 and len(r.token) > 1000
    with pytest.raises(tsa.TsaError, match="해시"):
        tsa.parse_response(body, hashlib.sha256(b"other").digest(), TSA_NONCE)
    with pytest.raises(tsa.TsaError, match="nonce"):
        tsa.parse_response(body, TSA_DIGEST, 1)
    # TimeStampResp { status { status = 2 (rejection) } } 를 DER 로 직접 쓴다
    rejected = bytes.fromhex("3005300302 0102".replace(" ", ""))
    with pytest.raises(tsa.TsaError, match="거절"):
        tsa.parse_response(rejected, TSA_DIGEST, TSA_NONCE)
    req = tsp.TimeStampReq.load(tsa.build_request(TSA_DIGEST, TSA_NONCE))
    assert req["message_imprint"]["hashed_message"].native == TSA_DIGEST


async def test_filesystem_store_never_overwrites_and_is_read_only(tmp_path) -> None:
    st = FilesystemStore(tmp_path)
    p = await st.put("1/2/a.png", b"png", "image/png")
    assert await st.read(p) == b"png"
    assert not (tmp_path / "1/2/a.png").stat().st_mode & stat.S_IWUSR
    with pytest.raises(FileExistsError):
        await st.put("1/2/a.png", b"other", "image/png")
    with pytest.raises(StoreError):
        await st.read("file://../../etc/passwd")


# ---- 데이터 준비 -------------------------------------------------------------------
def _fetch(comments: list[tuple[str, str]]) -> FetchResult:
    return FetchResult(
        post=PostRaw(external_id=VID, url=f"https://www.youtube.com/watch?v={VID}", title="영상"),
        comments=[
            CommentRaw(
                external_id=cid,
                body=body,
                author_display=f"닉-{cid}",
                author_platform_id=f"UC{cid:0>22}",
            )
            for cid, body in comments
        ],  # fmt: skip
        complete=True,
    )


def _result(idx: int, flag: str | None) -> Result:
    return Result(
        idx=idx, polarity="부정", emotions=["혐오"], intensity=3, legal_flag=flag,
        legal_reason="경멸 표현" if flag else None, confidence=0.9,
    )  # fmt: skip


async def _seed(session, username: str = "alice") -> tuple[int, int]:
    """댓글 2개 모두 모욕 플래그. (user_id, post_id)"""
    user = await make_user(session, username)
    target, src = await make_target(session, user.id)
    st = await ingest(session, src, _fetch([("a", "꺼져라"), ("b", "멍청이")]), target.id)
    items = {i.text: i.key for i in await pending_items(session, st.post_id)}
    bid = uuid.uuid4()
    await save_outcomes(
        session,
        [Outcome(items["꺼져라"], "ok", _result(0, "모욕"), bid, Usage()),
         Outcome(items["멍청이"], "ok", _result(1, "모욕"), bid, Usage())],
        "groq", "m", "v3",
    )  # fmt: skip
    await session.commit()
    return user.id, st.post_id


class Reverifier:
    """'멍청이' 는 플래그를 빼고, 나머지는 유지한다."""

    provider, model = "anthropic", "claude-opus-5-5"

    async def classify_batch(self, items, context) -> CallResult:
        out = {i: _result(i, None if "멍청이" in t else "모욕") for i, t in enumerate(items)}
        return CallResult(results=out, usage=Usage(model_version="claude-opus-5-5"))


async def test_reverify_clears_flag_and_candidates_copy_author(session) -> None:
    uid, post_id = await _seed(session)
    rv = await legal.reverify_flagged(session, post_id, Reverifier(), Context("youtube", ""), "v3")
    await session.commit()
    assert rv == {"kept": 1, "cleared": 1, "changed": 0, "failed": 0}
    flags = (await session.execute(select(ClassificationFinal.legal_flag))).scalars().all()
    assert sorted(flags, key=lambda f: f or "") == [None, "모욕"]
    statuses = (await session.execute(select(ReviewQueue.status))).scalars().all()
    assert sorted(statuses) == ["auto_cleared", "open"]
    runs = (await session.execute(select(ClassificationRun.mode))).scalars().all()
    assert runs.count("reverify") == 2
    # 다시 돌려도 이미 재검증한 건은 부르지 않는다
    again = await legal.reverify_flagged(session, post_id, Reverifier(), Context("yt", ""), "v3")
    assert again == {"kept": 0, "cleared": 0, "changed": 0, "failed": 0}

    created = await legal.create_candidates(session, post_id)
    await session.commit()
    assert len(created) == 1
    cand = await session.get(LegalCandidate, created[0])
    assert cand.owner_id == uid and cand.body_snapshot == "꺼져라"
    assert cand.body_hash == hashlib.sha256("꺼져라".encode()).hexdigest()
    assert cand.author_display == "닉-a" and cand.judged_by == "anthropic:claude-opus-5-5"
    assert cand.reason == "경멸 표현"
    assert await legal.create_candidates(session, post_id) == []  # 중복 생성 없음


# ---- 증거 작업 ---------------------------------------------------------------------
@pytest.fixture
def fake_evidence(tmp_path, monkeypatch):
    """저장소는 임시 폴더, 시점 증명·캡처·robots 는 가짜."""
    set_store(FilesystemStore(tmp_path))
    state = {"allowed": True, "fail": None, "found": True, "urls": []}

    async def fake_ts(digest, client=None):
        return tsa.TsaResult(token=b"TOKEN-" + digest[:4], gen_time=datetime.now(UTC))

    async def fake_capture(url, selector, platform=None):
        state["urls"].append((url, selector))
        if state["fail"]:
            raise cap.CaptureError(state["fail"])
        files = [
            cap.CapturedFile("screenshot_full", b"PNG-full", "image/png", "png"),
            cap.CapturedFile("html", b"<html>x</html>", "text/html; charset=utf-8", "html"),
        ]
        if state["found"]:
            files.append(cap.CapturedFile("screenshot_item", b"PNG-item", "image/png", "png"))
        return cap.Capture(url=url, final_url=url, http_status=200, item_found=state["found"],
                           captured_at=datetime.now(UTC), files=files)  # fmt: skip

    async def fake_allowed(self, url):
        return state["allowed"]

    from collectors.http import PoliteClient
    from workers import evidence

    monkeypatch.setattr(tsa, "timestamp", fake_ts)
    monkeypatch.setattr(evidence.cap, "capture_page", fake_capture)
    monkeypatch.setattr(PoliteClient, "allowed", fake_allowed)
    yield state
    set_store(None)


async def test_evidence_job_preserves_files_with_hash_tsa_and_audit(session, fake_evidence) -> None:
    from workers import evidence

    _, post_id = await _seed(session)
    ids = await legal.create_candidates(session, post_id)
    await session.commit()
    res = await evidence._capture(ids[0])
    assert res == {"files": 4, "status": "done"}  # 화면 2 + HTML + 확보 기록
    await session.refresh(await session.get(LegalCandidate, ids[0]))
    cand = await session.get(LegalCandidate, ids[0])
    assert cand.evidence_status == "done"
    url, selector = fake_evidence["urls"][0]
    assert url.endswith("&lc=a") and selector == "ytd-comment-thread-renderer"

    files = (await session.execute(select(EvidenceFile).order_by(EvidenceFile.id))).scalars().all()
    assert [f.kind for f in files] == ["screenshot_full", "html", "screenshot_item", "manifest"]
    full = files[0]
    assert full.sha256 == hashlib.sha256(b"PNG-full").hexdigest() and full.size_bytes == 8
    assert full.tsa_status == "granted" and full.tsa_token.startswith(b"TOKEN-")
    assert full.storage_path.startswith(f"file://{cand.owner_id}/{cand.id}/")
    import json

    from app.services.evidence.store import get_store

    manifest = json.loads(await get_store().read(files[-1].storage_path))
    assert manifest["files_sha256"]["screenshot_full"] == full.sha256
    actions = (await session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("evidence.store") == 4
    assert (await evidence._capture(ids[0])) == {"skipped": "done"}


async def test_evidence_job_partial_failed_and_robots(session, fake_evidence) -> None:
    from workers import evidence

    _, post_id = await _seed(session)
    a, b = await legal.create_candidates(session, post_id)
    await session.commit()

    fake_evidence["found"] = False
    assert (await evidence._capture(a))["status"] == "partial"

    fake_evidence["fail"] = "페이지가 HTTP 404 를 돌려줬습니다 (삭제·차단 가능)."
    assert "404" in (await evidence._capture(b))["error"]
    cand = await session.get(LegalCandidate, b)
    await session.refresh(cand)
    assert cand.evidence_status == "failed" and "404" in cand.evidence_error

    fake_evidence["allowed"] = False
    fake_evidence["fail"] = None
    assert await evidence._capture(b) == {"skipped": "robots"}
    await session.refresh(cand)
    assert cand.evidence_status == "skipped" and "직접 캡처" in cand.evidence_error


async def test_evidence_storage_failure_is_failed_and_can_retry(session, fake_evidence) -> None:
    """저장소 오류로 끝나도 '확보 중'에 멈추지 않는다. 예외는 다시 던져 RQ 가 재시도한다."""
    from app.services.candidates import CandidateService
    from workers import evidence

    uid, post_id = await _seed(session)
    cid = (await legal.create_candidates(session, post_id))[0]
    await session.commit()

    class SecondPutFails:
        calls = 0

        async def put(self, key, data, content_type):
            self.calls += 1
            if self.calls > 1:
                raise StoreError("저장소 꺼짐")
            return f"file://{key}"

    good = evidence_store.get_store()
    set_store(SecondPutFails())
    with pytest.raises(StoreError):
        await evidence._capture(cid)
    cand = await session.get(LegalCandidate, cid)
    await session.refresh(cand)
    assert cand.evidence_status == "failed" and cand.evidence_error
    # 이미 저장소에 들어간 파일의 기록은 잃지 않는다
    assert (await session.execute(select(func.count()).select_from(EvidenceFile))).scalar() == 1
    actions = (await session.execute(select(AuditLog.action))).scalars().all()
    assert "evidence.capture_failed" in actions

    # 저장소가 살아나면 '다시 확보'로 끝까지 간다
    set_store(good)
    await CandidateService(session, uid).request_capture(cid)
    assert (await evidence._capture(cid))["status"] == "done"


async def test_scheduler_requeues_lost_and_stuck_evidence(session, monkeypatch) -> None:
    from workers import scheduler

    _, post_id = await _seed(session)
    a, b = await legal.create_candidates(session, post_id)
    await session.commit()
    assert sorted(await scheduler._pending_evidence()) == [a, b]  # 큐 등록이 누락된 대기 건

    async def put(status: str, minutes: int) -> None:
        await session.execute(
            text(
                "UPDATE legal_candidates SET evidence_status = :s, "
                "updated_at = now() - make_interval(mins => :m) WHERE id = :id"
            ),
            {"s": status, "m": minutes, "id": b},
        )
        await session.commit()

    await put("capturing", 1)
    assert await scheduler._pending_evidence() == [a]  # 지금 확보 중인 건은 건드리지 않는다
    await put("capturing", 60)
    assert sorted(await scheduler._pending_evidence()) == [a, b]  # 워커가 죽어 멈춘 건
    for status in ("done", "partial", "failed", "skipped"):
        await put(status, 60)
        assert await scheduler._pending_evidence() == [a]


# ---- 후보 API ----------------------------------------------------------------------
def _seed_candidate(username: str) -> int:
    from app.db.engine import engine
    from app.db.session import AsyncSessionLocal
    from app.models import User

    async def run():
        await engine.dispose(close=False)
        async with AsyncSessionLocal() as s:
            user = (await s.execute(select(User).where(User.username == username))).scalar_one()
            target, src = await make_target(s, user.id)
            st = await ingest(s, src, _fetch([("a", "꺼져라")]), target.id)
            [item] = await pending_items(s, st.post_id)
            await save_outcomes(s, [Outcome(item.key, "ok", _result(0, "모욕"), uuid.uuid4(),
                                            Usage())], "groq", "m", "v3")  # fmt: skip
            [cid] = await legal.create_candidates(s, st.post_id)
            await s.commit()
            return cid

    cid = asyncio.run(run())
    asyncio.run(engine.dispose())
    return cid


def test_candidate_api_review_upload_and_signed_download(client, tmp_path, monkeypatch) -> None:
    set_store(FilesystemStore(tmp_path))
    monkeypatch.setattr(tsa, "timestamp", _fake_ts_sync())
    from workers import queues

    monkeypatch.setattr(queues, "enqueue_evidence", lambda cid: True)
    alice, bob = login(client, "alice"), login(client, "bob")
    cid = _seed_candidate("alice")
    base = "/api/v1/legal"

    flagged = client.get(f"{base}/flagged", headers=alice).json()
    assert flagged[0]["candidate_id"] == cid and flagged[0]["evidence_status"] == "pending"
    assert client.get(f"{base}/candidates/{cid}", headers=bob).status_code == 404
    assert client.get(f"{base}/candidates/{cid}").status_code == 401

    res = client.patch(f"{base}/candidates/{cid}", headers=alice,
                       json={"status": "confirmed", "reviewer_note": "고소 진행"})  # fmt: skip
    assert res.status_code == 200 and res.json()["status"] == "confirmed"
    assert client.patch(f"{base}/candidates/{cid}", headers=alice,
                        json={"status": "nope"}).status_code == 422  # fmt: skip

    # 수동 업로드: 형식 제한, 해시·시점 증명 처리
    bad = client.post(f"{base}/candidates/{cid}/files", headers=alice,
                      files={"file": ("x.exe", b"MZ", "application/octet-stream")})  # fmt: skip
    assert bad.status_code == 422
    up = client.post(f"{base}/candidates/{cid}/files", headers=alice,
                     files={"file": ("캡처.png", b"PNGDATA", "image/png")},
                     data={"note": "직접 찍음"})  # fmt: skip
    assert up.status_code == 201, up.text
    f = up.json()
    assert f["kind"] == "manual_upload" and f["sha256"] == hashlib.sha256(b"PNGDATA").hexdigest()
    assert f["tsa_status"] == "granted" and f["note"] == "직접 찍음"

    # 서명 링크로만 열린다. 다른 사용자는 링크를 만들 수 없다
    assert client.post(f"{base}/files/{f['id']}/link", headers=bob).status_code == 404
    link = client.post(f"{base}/files/{f['id']}/link", headers=alice).json()
    path = link["url"].split("://", 1)[1].split("/", 1)[1]
    got = client.get("/" + path)
    assert got.status_code == 200 and got.content == b"PNGDATA"
    assert got.headers["content-disposition"].startswith("inline")
    assert "sandbox" in got.headers["content-security-policy"]
    assert client.get("/" + path.replace("sig=", "sig=0")).status_code == 403
    tst = client.post(f"{base}/files/{f['id']}/link?part=tsr", headers=alice).json()
    got = client.get("/" + tst["url"].split("://", 1)[1].split("/", 1)[1])
    assert got.content.startswith(b"TOKEN-") and got.headers["content-disposition"].startswith(
        "attachment"
    )

    detail = client.get(f"{base}/candidates/{cid}", headers=alice).json()
    assert [x["kind"] for x in detail["files"]] == ["manual_upload"]
    assert detail["reviewer_note"] == "고소 진행" and detail["author_display"] == "닉-a"
    assert client.post(f"{base}/candidates/{cid}/capture", headers=alice).status_code == 202

    # 큐(Redis)가 끊겨 있어도 요청은 실패하지 않는다. 스케줄러가 나중에 다시 넣는다
    def queue_down(cid):
        raise ConnectionError("redis")

    monkeypatch.setattr(queues, "enqueue_evidence", queue_down)
    res = client.post(f"{base}/candidates/{cid}/capture", headers=alice)
    assert res.status_code == 202 and res.json()["queued"] is False
    set_store(None)

    async def audit_actions():
        from app.db.engine import engine
        from app.db.session import AsyncSessionLocal

        await engine.dispose(close=False)
        async with AsyncSessionLocal() as s:
            rows = (await s.execute(select(AuditLog.action, func.count()).group_by(
                AuditLog.action))).all()  # fmt: skip
        await engine.dispose()
        return dict(rows)

    actions = asyncio.run(audit_actions())
    assert actions["evidence.link"] == 2 and actions["evidence.download"] == 2
    assert actions["candidate.update"] == 1 and actions["evidence.recapture"] == 2


def _fake_ts_sync():
    async def fake(digest, client=None):
        return tsa.TsaResult(token=b"TOKEN-" + digest[:4], gen_time=datetime.now(UTC))

    return fake


def test_html_evidence_is_download_only() -> None:
    from app.api.v1.endpoints.legal import disposition

    assert disposition("text/html; charset=utf-8") == "attachment"
    assert disposition("multipart/related") == "attachment"
    assert disposition("image/png") == "inline" and disposition("application/pdf") == "inline"
