"""증거 작업: 법적 검토 1건의 페이지를 열어 캡처하고 보존한다 (설계서 9.1).

삭제되기 전에 확보하는 것이 목적이라 워커가 evidence 큐를 가장 먼저 처리한다.
"""

from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models import AuditLog, Comment, LegalCandidate
from app.services.evidence import capture as cap
from app.services.evidence.pipeline import preserve
from collectors.http import PoliteClient
from workers.runtime import log, run_async

ROBOTS_SKIP = "robots.txt 가 자동 접근을 막는 주소라 캡처하지 않았습니다. 직접 캡처해 올려 주세요."


async def _capture(candidate_id: int) -> dict:
    async with AsyncSessionLocal() as session:
        cand = await session.get(LegalCandidate, candidate_id)
        if cand is None:
            return {"skipped": "missing"}
        if cand.evidence_status == "done":
            return {"skipped": "done"}
        url = cand.comment_url or cand.post_url
        if not url:
            cand.evidence_status, cand.evidence_error = "skipped", "열 수 있는 주소가 없습니다."
            await session.commit()
            return {"skipped": "no_url"}
        async with PoliteClient() as http:
            allowed = await http.allowed(url)
        if not allowed:
            cand.evidence_status, cand.evidence_error = "skipped", ROBOTS_SKIP
            await session.commit()
            return {"skipped": "robots"}

        cand.evidence_status, cand.evidence_error = "capturing", None
        await session.commit()
        external_id = (
            await session.execute(select(Comment.external_id).where(Comment.id == cand.comment_id))
        ).scalar_one_or_none() or ""
        selector = cap.item_selector(cand.platform, cand.kind, external_id)
        try:
            result = await cap.capture_page(url, selector, cand.platform)
        except cap.CaptureError as e:
            cand.evidence_status, cand.evidence_error = "failed", str(e)
            session.add(
                AuditLog(action="evidence.capture_failed", target=f"candidate:{cand.id}",
                         detail={"url": url, "error": str(e)})
            )  # fmt: skip
            await session.commit()
            log.warning("evidence.failed", candidate_id=cand.id, error=str(e))
            return {"error": str(e)}

        hashes: dict[str, str] = {}
        for f in result.files:
            ef = await preserve(session, cand, f.kind, f.data, f.content_type, f.ext,
                                captured_at=result.captured_at)  # fmt: skip
            hashes[f.kind] = ef.sha256
        man = cap.manifest(
            result,
            {"candidate_id": cand.id, "comment_external_id": external_id, "selector": selector},
            hashes,
        )
        await preserve(session, cand, man.kind, man.data, man.content_type, man.ext,
                       captured_at=result.captured_at)  # fmt: skip
        if result.item_found or selector is None:
            cand.evidence_status = "done"
        else:
            cand.evidence_status = "partial"
            cand.evidence_error = "페이지는 확보했지만 해당 댓글 위치를 찾지 못했습니다."
        await session.commit()
        log.info("evidence.done", candidate_id=cand.id, files=len(hashes) + 1,
                 status=cand.evidence_status)  # fmt: skip
        return {"files": len(hashes) + 1, "status": cand.evidence_status}


def capture_candidate(candidate_id: int) -> dict:
    return run_async(lambda: _capture(candidate_id))
