"""수집 결과 저장 (설계서 5.4).

- 게시글·댓글 업서트: (source_id, external_id), (post_id, external_id) 기준
- 본문 해시가 바뀌면 comment_versions 에 새 버전을 추가하고 current_version 을 올린다
- 작성자 원본 표기는 comment_authors_raw 에만 넣고(30일 TTL), comments 에는 HMAC 키만 둔다
- 목록을 끝까지 읽은 경우에만, 목록에서 사라진 댓글에 deleted_at 을 기록한다
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.hashing import author_key, body_hash
from app.models import Comment, CommentAuthorRaw, CommentVersion, Post, Source
from collectors.base import FetchResult


@dataclass(slots=True)
class IngestStats:
    post_id: int
    total: int = 0
    new: int = 0
    changed: int = 0
    deleted: int = 0
    restored: int = 0
    to_classify: list[tuple[int, int]] = field(default_factory=list)


async def get_or_create_source(
    session: AsyncSession,
    adapter_name: str,
    platform: str,
    domain: str | None = None,
    name: str | None = None,
) -> Source:
    """name 은 출처 구분용. 어댑터 하나를 여러 사이트가 같이 쓰면 따로 준다 (generic:도메인)."""
    name = name or adapter_name
    src = (await session.execute(select(Source).where(Source.name == name))).scalar_one_or_none()
    if src is None:
        src = Source(platform=platform, name=name, adapter=adapter_name, domain=domain)
        session.add(src)
        await session.flush()
    return src


async def upsert_post(
    session: AsyncSession, source: Source, result: FetchResult, target_id: int
) -> Post:
    """v3: 게시글은 감시 대상(사용자)별로 따로 저장한다."""
    raw = result.post
    now = datetime.now(UTC)
    post = (
        await session.execute(
            select(Post).where(Post.target_id == target_id, Post.external_id == raw.external_id)
        )
    ).scalar_one_or_none()
    if post is None:
        post = Post(
            source_id=source.id, target_id=target_id, external_id=raw.external_id, url=raw.url
        )
        session.add(post)
    post.url = raw.url
    post.title = raw.title
    post.context = raw.context()
    post.posted_at = raw.posted_at
    post.last_seen_at = now
    post.deleted_at = None
    await session.flush()
    return post


async def ingest(
    session: AsyncSession,
    source: Source,
    result: FetchResult,
    target_id: int,
) -> IngestStats:
    """커밋은 호출자가 한다."""
    now = datetime.now(UTC)
    expires = now + timedelta(days=settings.AUTHOR_RAW_TTL_DAYS)
    post = await upsert_post(session, source, result, target_id)
    stats = IngestStats(post_id=post.id, total=len(result.comments))

    existing = {
        c.external_id: c
        for c in (
            await session.execute(select(Comment).where(Comment.post_id == post.id))
        ).scalars()
    }
    seen: set[str] = set()

    for raw in result.comments:
        if raw.external_id in seen:
            continue
        seen.add(raw.external_id)
        h = body_hash(raw.body)
        identity = raw.author_platform_id or raw.author_display
        c = existing.get(raw.external_id)

        if c is None:
            c = Comment(
                post_id=post.id,
                kind=raw.kind,
                url=raw.url,
                external_id=raw.external_id,
                parent_external_id=raw.parent_external_id,
                author_key=author_key(source.platform, identity),
                body=raw.body,
                body_hash=h,
                current_version=1,
                posted_at=raw.posted_at,
                last_seen_at=now,
            )
            session.add(c)
            await session.flush()
            session.add(CommentVersion(comment_id=c.id, version=1, body=raw.body, body_hash=h))
            stats.new += 1
            stats.to_classify.append((c.id, 1))
        else:
            c.last_seen_at = now
            if c.deleted_at is not None:
                c.deleted_at = None
                stats.restored += 1
            if c.body_hash != h:
                c.current_version += 1
                c.body, c.body_hash = raw.body, h
                session.add(
                    CommentVersion(
                        comment_id=c.id, version=c.current_version, body=raw.body, body_hash=h
                    )
                )
                stats.changed += 1
                stats.to_classify.append((c.id, c.current_version))

        if raw.author_display or raw.author_platform_id:
            # 이미 있으면 그대로 둔다 (처음 본 표기와 만료 시각을 유지)
            await session.execute(
                insert(CommentAuthorRaw)
                .values(
                    comment_id=c.id,
                    author_display=raw.author_display,
                    author_platform_id=raw.author_platform_id,
                    expires_at=expires,
                )
                .on_conflict_do_nothing(index_elements=["comment_id"])
            )

    if result.complete:
        for ext_id, c in existing.items():
            if ext_id not in seen and c.deleted_at is None:
                c.deleted_at = now
                stats.deleted += 1

    await session.flush()
    return stats
