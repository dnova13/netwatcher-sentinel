"""증거 작업: 법적 검토 1건의 페이지를 열어 캡처하고 보존한다 (설계서 9.1).

삭제되기 전에 확보하는 것이 목적이라 워커가 evidence 큐를 가장 먼저 처리한다.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.netguard import assert_public_url
from app.db.session import AsyncSessionLocal
from app.models import AuditLog, Comment, LegalCandidate
from app.services.evidence import capture as cap
from app.services.evidence.pipeline import preserve
from app.services.legal import MANUAL_EVIDENCE, is_manual
from collectors import registry
from collectors.generic import guarded_client
from collectors.http import PoliteClient
from workers.runtime import log, run_async

ROBOTS_SKIP = "robots.txt 가 자동 접근을 막는 주소라 캡처하지 않았습니다. 직접 캡처해 올려 주세요."


async def _capture(candidate_id: int) -> dict:
    async with AsyncSessionLocal() as session:
        try:
            return await _capture_candidate(session, candidate_id)
        except Exception as e:
            # 저장소 장애 등 예상 밖 오류: '확보 중'에 멈추지 않게 실패로 남기고,
            # 예외는 다시 던져 RQ 가 재시도하게 한다
            await session.rollback()
            await _mark_failed(session, candidate_id, e)
            raise


async def _mark_failed(session: AsyncSession, candidate_id: int, error: Exception) -> None:
    kind = type(error).__name__  # 자세한 내용은 RQ 실패 기록에 남는다
    cand = await session.get(LegalCandidate, candidate_id)
    if cand is None:
        return
    cand.evidence_status = "failed"
    cand.evidence_error = f"증거를 저장하는 중 오류가 났습니다 ({kind})."
    session.add(
        AuditLog(action="evidence.capture_failed", target=f"candidate:{candidate_id}",
                 detail={"error": kind})
    )  # fmt: skip
    await session.commit()
    log.warning("evidence.error", candidate_id=candidate_id, error=kind)


async def _capture_candidate(session: AsyncSession, candidate_id: int) -> dict:
    cand = await session.get(LegalCandidate, candidate_id)
    if cand is None:
        return {"skipped": "missing"}
    if cand.evidence_status == "done":
        return {"skipped": "done"}
    if await is_manual(session, cand):
        cand.evidence_status, cand.evidence_error = "skipped", MANUAL_EVIDENCE
        await session.commit()
        return {"skipped": "manual"}
    url = cand.comment_url or cand.post_url
    if not url:
        cand.evidence_status, cand.evidence_error = "skipped", "열 수 있는 주소가 없습니다."
        await session.commit()
        return {"skipped": "no_url"}
    if cand.platform == registry.GENERIC:
        await assert_public_url(url)
    http = guarded_client() if cand.platform == registry.GENERIC else PoliteClient()
    try:
        allowed = await http.allowed(url)
    finally:
        await http.client.aclose()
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
        await session.commit()  # 저장소에 들어간 파일의 기록은 뒤에서 실패해도 남긴다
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
