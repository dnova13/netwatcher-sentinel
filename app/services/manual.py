"""직접 붙여넣기: 자동 수집이 막힌 사이트의 글을 사용자가 옮겨 적는다 (설계서 9.5).

서버는 이 링크에 접속하지 않는다. 수집·증거 캡처·robots.txt 확인 모두 하지 않는다.
"""

import hashlib
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError, ConflictError
from app.core.hashing import normalize_text
from app.models import AuditLog, Comment, Post, Source, WatchTarget
from app.schemas.manual import ManualCreate, ManualItem, ManualResult
from app.services.ingest import get_or_create_source, ingest
from app.services.legal import create_manual_candidate
from collectors.base import CommentRaw, FetchResult, PostRaw
from collectors.generic import normalize_url
from collectors.htmlutil import KST
from collectors.registry import MANUAL, platform_of


class InvalidLinkError(AppError):
    status_code = 422
    code = "INVALID_LINK"


def item_id(item: ManualItem) -> str:
    """같은 글을 다시 붙여넣으면 같은 값이 되어 중복으로 들어가지 않는다."""
    when = item.posted_at.isoformat() if item.posted_at else ""
    key = "\n".join([item.kind, item.author or "", when, normalize_text(item.body)])
    return "m" + hashlib.sha256(key.encode()).hexdigest()[:24]


async def add_items(session: AsyncSession, user_id: int, data: ManualCreate) -> ManualResult:
    try:
        url = normalize_url(data.url)
    except ValueError as e:
        raise InvalidLinkError(str(e)) from e
    platform = platform_of(url)
    row = (
        await session.execute(
            select(WatchTarget, Source)
            .join(Source, Source.id == WatchTarget.source_id)
            .where(WatchTarget.owner_id == user_id, WatchTarget.normalized_url == url)
        )
    ).one_or_none()
    if row is not None and row[1].adapter != MANUAL:
        raise ConflictError("이미 자동으로 수집하는 링크입니다. 사이트 화면에서 확인하세요.")
    if row is None:
        source = await get_or_create_source(session, MANUAL, platform, name=f"{MANUAL}:{platform}")
        target = WatchTarget(
            owner_id=user_id,
            created_by=user_id,
            source_id=source.id,
            kind="post",
            url=data.url.strip(),
            normalized_url=url,
            poll_interval=timedelta(days=1),
            active=False,  # 스케줄러가 수집하지 않는다
        )
        session.add(target)
        await session.flush()
    else:
        target, source = row

    ext = hashlib.sha256(url.encode()).hexdigest()[:24]
    title = (data.title or "").strip() or (
        await session.execute(
            select(Post.title).where(Post.target_id == target.id, Post.external_id == ext)
        )
    ).scalar_one_or_none()
    raws = [
        CommentRaw(
            external_id=item_id(i),
            body=i.body,
            author_display=i.author,
            # 시간대 없이 온 시각은 한국 시간으로 본다
            posted_at=i.posted_at.replace(tzinfo=KST)
            if i.posted_at and i.posted_at.tzinfo is None
            else i.posted_at,
            kind=i.kind,
            url=url,
        )
        for i in data.items
    ]
    stats = await ingest(
        session,
        source,
        # complete=False: 이번에 붙여넣지 않은 글을 삭제된 것으로 보지 않는다
        FetchResult(post=PostRaw(ext, url, title), comments=raws, complete=False),
        target.id,
    )
    target.last_polled_at = (
        await session.execute(select(Post.last_seen_at).where(Post.id == stats.post_id))
    ).scalar_one()

    candidates: list[int] = []
    for i, raw in zip(data.items, raws, strict=True):
        if i.legal_flag is None:
            continue
        cid = (
            await session.execute(
                select(Comment.id).where(
                    Comment.post_id == stats.post_id, Comment.external_id == raw.external_id
                )
            )
        ).scalar_one()
        candidates.append(await create_manual_candidate(session, cid, i.legal_flag))
    session.add(
        AuditLog(user_id=user_id, action="manual.add", target=f"target:{target.id}",
                 detail={"added": stats.new})
    )  # fmt: skip
    await session.commit()
    return ManualResult(
        target_id=target.id,
        post_id=stats.post_id,
        added=stats.new,
        duplicated=len(raws) - stats.new,
        candidate_ids=list(dict.fromkeys(candidates)),
        classify_queued=False,
    )
