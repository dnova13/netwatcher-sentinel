"""증거 파일 1개를 보존하는 공통 절차: 해시 → 시점 증명 → 잠금 저장 → DB 기록 (설계서 9.1 4~5).

자동 캡처와 수동 업로드(9.4)가 같은 절차를 쓴다.
"""

import hashlib
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import AuditLog, EvidenceFile, LegalCandidate
from app.services.evidence import tsa
from app.services.evidence.store import EvidenceStore, get_store


async def preserve(
    session: AsyncSession,
    cand: LegalCandidate,
    kind: str,
    data: bytes,
    content_type: str,
    ext: str,
    captured_at: datetime | None = None,
    filename: str | None = None,
    uploaded_by: int | None = None,
    note: str | None = None,
    store: EvidenceStore | None = None,
) -> EvidenceFile:
    store = store or get_store()
    digest = hashlib.sha256(data).digest()
    token, tsa_time, tsa_status = None, None, "disabled"
    if settings.TSA_URL:
        try:
            ts = await tsa.timestamp(digest)
            token, tsa_time, tsa_status = ts.token, ts.gen_time, "granted"
        except tsa.TsaError:
            tsa_status = "failed"  # 파일 보존이 우선이다. 시점 증명은 나중에 다시 받을 수 있다
    stamp = (captured_at or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    key = f"{cand.owner_id}/{cand.id}/{stamp}-{kind}-{digest.hex()[:12]}.{ext}"
    path = await store.put(key, data, content_type)
    ef = EvidenceFile(
        legal_candidate_id=cand.id,
        kind=kind,
        storage_path=path,
        sha256=digest.hex(),
        size_bytes=len(data),
        content_type=content_type,
        filename=filename or f"{cand.id}-{kind}.{ext}",
        tsa_token=token,
        tsa_status=tsa_status,
        tsa_time=tsa_time,
        captured_at=captured_at,
        uploaded_by=uploaded_by,
        note=note,
    )
    session.add(ef)
    await session.flush()
    session.add(
        AuditLog(
            user_id=uploaded_by,
            action="evidence.store",
            target=f"evidence_file:{ef.id}",
            detail={"candidate_id": cand.id, "kind": kind, "sha256": ef.sha256, "tsa": tsa_status},
        )
    )
    return ef
