from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response

from app.api.deps import CurrentUser, SessionDep
from app.models import AuditLog, EvidenceFile
from app.schemas.legal import CandidateRead, CandidateUpdate, EvidenceFileRead, FileLink
from app.schemas.post import LegalFlaggedRead
from app.services import query
from app.services.candidates import CandidateService
from app.services.evidence.store import get_store, verify_download

router = APIRouter()
SANDBOX_CSP = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"


@router.get("/flagged", response_model=list[LegalFlaggedRead])
async def flagged(
    session: SessionDep,
    user: CurrentUser,
    target_id: int | None = Query(None, alias="target"),
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
) -> list[LegalFlaggedRead]:
    """법적 검토: 내 감시 대상 중 법적 플래그가 붙은 댓글·글 (작성자 표기·증거 상태 포함)."""
    return await query.legal_flagged(session, user.id, offset, limit, target_id)


@router.get("/candidates/{candidate_id}", response_model=CandidateRead)
async def candidate(candidate_id: int, session: SessionDep, user: CurrentUser) -> CandidateRead:
    return await CandidateService(session, user.id).detail(candidate_id)


@router.patch("/candidates/{candidate_id}", response_model=CandidateRead)
async def update_candidate(
    candidate_id: int, body: CandidateUpdate, session: SessionDep, user: CurrentUser
) -> CandidateRead:
    """검토 상태(new·reviewing·confirmed·dismissed·filed)와 메모. 바뀐 내용은 감사 로그에 남는다."""
    return await CandidateService(session, user.id).update(candidate_id, body)


@router.post("/candidates/{candidate_id}/capture", status_code=status.HTTP_202_ACCEPTED)
async def recapture(candidate_id: int, session: SessionDep, user: CurrentUser) -> dict:
    """증거를 다시 확보한다 (이전 파일은 지우지 않고 새로 추가된다)."""
    from workers import queues

    cand = await CandidateService(session, user.id).request_capture(candidate_id)
    queued = queues.try_enqueue_evidence(cand.id)
    return {"queued": queued, "evidence_status": cand.evidence_status}


@router.post(
    "/candidates/{candidate_id}/files",
    response_model=EvidenceFileRead,
    status_code=status.HTTP_201_CREATED,
)
async def upload(
    candidate_id: int,
    session: SessionDep,
    user: CurrentUser,
    file: Annotated[UploadFile, File()],
    note: Annotated[str | None, Form(max_length=2000)] = None,
) -> EvidenceFileRead:
    """사람이 직접 찍은 캡처 등 (설계서 9.4). 자동 확보와 같은 해시·시점 증명·잠금 저장을 거친다."""
    data = await file.read()
    return await CandidateService(session, user.id).upload(
        candidate_id, file.filename or "upload", data, note
    )


@router.post("/files/{file_id}/link", response_model=FileLink)
async def file_link(
    file_id: int,
    request: Request,
    session: SessionDep,
    user: CurrentUser,
    part: str = Query("file", pattern="^(file|tsr)$"),
) -> FileLink:
    """짧게 유효한 열람 링크를 만든다. 링크를 만들 때마다 감사 로그에 남는다."""
    base = str(request.base_url).rstrip("/") + request.app.state.settings.API_V1_PREFIX
    return await CandidateService(session, user.id).link(file_id, base, part)


@router.get("/files/{file_id}/content", include_in_schema=False)
async def file_content(
    file_id: int,
    session: SessionDep,
    exp: int,
    sig: str,
    part: str = Query("file", pattern="^(file|tsr)$"),
) -> Response:
    """서명 링크로만 열린다 (로그인 헤더 대신 서명으로 확인). 내려줄 때마다 감사 로그에 남긴다."""
    if not verify_download(file_id, exp, sig):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "링크가 만료되었거나 올바르지 않습니다.")
    ef = await session.get(EvidenceFile, file_id)
    if ef is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "증거 파일을 찾을 수 없습니다.")
    if part == "tsr":
        data, ctype, name = ef.tsa_token or b"", "application/octet-stream", f"{ef.sha256}.tst"
    else:
        data = await get_store().read(ef.storage_path)
        ctype, name = ef.content_type or "application/octet-stream", ef.filename or str(ef.id)
    session.add(AuditLog(action="evidence.download", target=f"evidence_file:{ef.id}",
                         detail={"part": part}))  # fmt: skip
    await session.commit()
    return Response(
        data,
        media_type=ctype,
        headers={
            "Content-Disposition": f"{disposition(ctype)}; filename*=UTF-8''{quote(name)}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            # 캡처한 HTML 의 스크립트가 이 사이트 권한으로 실행되지 않게 한다
            "Content-Security-Policy": SANDBOX_CSP,
        },
    )


def disposition(content_type: str) -> str:
    """이미지·PDF 만 브라우저에서 바로 연다. HTML·MHTML 등은 내려받기로만 준다."""
    return "inline" if content_type.startswith(("image/", "application/pdf")) else "attachment"
