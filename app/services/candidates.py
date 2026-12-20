"""법적 검토 검토·증거 열람 (db 모드). 모든 조회는 소유자 기준이고 열람은 감사 로그에 남긴다."""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import AuditLog, EvidenceFile, LegalCandidate
from app.schemas.legal import CandidateRead, CandidateUpdate, EvidenceFileRead, FileLink
from app.services.evidence.pipeline import preserve
from app.services.evidence.store import get_store, sign_download
from app.services.legal import MANUAL_EVIDENCE, is_manual

# 수동 업로드 허용 형식 (확장자 → MIME)
UPLOAD_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "pdf": "application/pdf",
    "html": "text/html; charset=utf-8",
    "mhtml": "multipart/related",
    "mp4": "video/mp4",
}


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "법적 검토 항목을 찾을 수 없습니다.")


class CandidateService:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self.session = session
        self.user_id = user_id

    def _audit(self, action: str, target: str, **detail) -> None:
        self.session.add(
            AuditLog(user_id=self.user_id, action=action, target=target, detail=detail or None)
        )

    async def _get(self, candidate_id: int) -> LegalCandidate:
        cand = await self.session.get(LegalCandidate, candidate_id)
        if cand is None or cand.owner_id != self.user_id:
            raise _not_found()  # 다른 사용자의 후보는 있는지조차 알려주지 않는다
        return cand

    async def detail(self, candidate_id: int) -> CandidateRead:
        cand = await self._get(candidate_id)
        files = (
            await self.session.execute(
                select(EvidenceFile)
                .where(EvidenceFile.legal_candidate_id == cand.id)
                .order_by(EvidenceFile.id)
            )
        ).scalars()
        self._audit("candidate.view", f"candidate:{cand.id}")
        await self.session.commit()
        await self.session.refresh(cand)  # updated_at 등 DB 가 채운 값을 다시 읽는다
        out = CandidateRead.model_validate(cand)
        out.files = [EvidenceFileRead.model_validate(f) for f in files]
        return out

    async def update(self, candidate_id: int, body: CandidateUpdate) -> CandidateRead:
        cand = await self._get(candidate_id)
        changes = body.model_dump(exclude_unset=True)
        before = {"status": cand.status, "reviewer_note": cand.reviewer_note}
        for k, v in changes.items():
            setattr(cand, k, v)
        cand.reviewer_id = self.user_id
        self._audit("candidate.update", f"candidate:{cand.id}", before=before, after=changes)
        await self.session.commit()
        return await self.detail(cand.id)

    async def request_capture(self, candidate_id: int) -> LegalCandidate:
        cand = await self._get(candidate_id)
        if await is_manual(self.session, cand):
            raise HTTPException(status.HTTP_409_CONFLICT, MANUAL_EVIDENCE)
        if cand.evidence_status == "capturing":
            raise HTTPException(status.HTTP_409_CONFLICT, "이미 캡처 중입니다.")
        cand.evidence_status, cand.evidence_error = "pending", None
        self._audit("evidence.recapture", f"candidate:{cand.id}")
        await self.session.commit()
        return cand

    async def upload(
        self, candidate_id: int, filename: str, data: bytes, note: str | None
    ) -> EvidenceFileRead:
        cand = await self._get(candidate_id)
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in UPLOAD_TYPES:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"올릴 수 있는 형식: {', '.join(sorted(UPLOAD_TYPES))}",
            )
        if len(data) > settings.EVIDENCE_MAX_UPLOAD_MB * 1024 * 1024:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"파일은 {settings.EVIDENCE_MAX_UPLOAD_MB}MB 까지 올릴 수 있습니다.",
            )
        if not data:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "빈 파일입니다.")
        ef = await preserve(
            self.session, cand, "manual_upload", data, UPLOAD_TYPES[ext], ext,
            captured_at=datetime.now(UTC), filename=filename[:200], uploaded_by=self.user_id,
            note=note,
        )  # fmt: skip
        await self.session.commit()
        return EvidenceFileRead.model_validate(ef)

    async def _file(self, file_id: int) -> EvidenceFile:
        ef = await self.session.get(EvidenceFile, file_id)
        if ef is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "증거 파일을 찾을 수 없습니다.")
        await self._get(ef.legal_candidate_id)  # 소유자 확인
        return ef

    async def link(self, file_id: int, base_url: str, part: str = "file") -> FileLink:
        """짧게 유효한 열람 링크. part=tsr 이면 시점 증명 토큰 파일."""
        ef = await self._file(file_id)
        ttl = settings.EVIDENCE_URL_TTL_SECONDS
        expires = datetime.now(UTC) + timedelta(seconds=ttl)
        if part == "tsr" and ef.tsa_token is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "시점 증명 토큰이 없습니다.")
        url = None
        if part == "file":
            inline = (ef.content_type or "").startswith(("image/", "application/pdf"))
            url = get_store().signed_url(ef.storage_path, ef.filename or f"{ef.id}", ttl, inline)
        if url is None:
            exp, sig = sign_download(ef.id, ttl)
            url = f"{base_url}/legal/files/{ef.id}/content?part={part}&exp={exp}&sig={sig}"
        self._audit("evidence.link", f"evidence_file:{ef.id}", part=part, ttl=ttl)
        await self.session.commit()
        return FileLink(url=url, expires_at=expires)
