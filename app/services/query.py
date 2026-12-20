"""조회·통계 쿼리 (db 모드). 모든 쿼리는 소유자(owner_id) 범위로 제한한다.

작성자 정보는 법적 검토 조회(legal_flagged)에서만 반환한다.
"""

from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.schemas.post import (
    Classification,
    CommentRead,
    DailyCount,
    LegalFlaggedRead,
    PostRead,
    SentimentStats,
)
from app.services.legal import HUMAN

# 현재 버전의 최종 판정과 이어 붙인 댓글·글. 소유자 조건(t.owner_id)은 쿼리마다 붙인다
_CURRENT = """
    FROM comments c
    JOIN posts p ON p.id = c.post_id
    JOIN watch_targets t ON t.id = p.target_id
    LEFT JOIN classification_final f
      ON f.comment_id = c.id AND f.version = c.current_version
"""


def _classification(r) -> Classification | None:
    if r.polarity is None:
        return None
    return Classification(
        polarity=r.polarity,
        primary_emotion=r.primary_emotion,
        emotions=list(r.emotions or []),
        intensity=r.intensity,
        legal_flag=r.legal_flag,
        confidence=r.confidence,
        method=r.method,
    )


async def list_posts(
    session: AsyncSession, owner_id: int, offset: int, limit: int, target_id: int | None = None
) -> list[PostRead]:
    rows = await session.execute(
        text("""
        SELECT p.id, p.target_id, t.kind AS target_kind, s.platform, p.url, p.title,
               p.posted_at, p.last_seen_at,
               count(c.id) AS comment_count,
               count(f.comment_id) AS classified_count,
               count(*) FILTER (WHERE f.polarity = '긍정') AS pos,
               count(*) FILTER (WHERE f.polarity = '부정') AS neg,
               count(*) FILTER (WHERE f.polarity = '중립') AS neu
        FROM posts p
        JOIN watch_targets t ON t.id = p.target_id
        JOIN sources s ON s.id = p.source_id
        LEFT JOIN comments c ON c.post_id = p.id AND c.deleted_at IS NULL
        LEFT JOIN classification_final f
          ON f.comment_id = c.id AND f.version = c.current_version
        WHERE t.owner_id = :owner_id
          AND (CAST(:target_id AS int) IS NULL OR p.target_id = :target_id)
        GROUP BY p.id, t.kind, s.platform
        ORDER BY p.id DESC
        OFFSET :offset LIMIT :limit
        """),
        {"owner_id": owner_id, "target_id": target_id, "offset": offset, "limit": limit},
    )
    return [
        PostRead(
            id=r.id,
            target_id=r.target_id,
            target_kind=r.target_kind,
            platform=r.platform,
            url=r.url,
            title=r.title,
            posted_at=r.posted_at,
            last_seen_at=r.last_seen_at,
            comment_count=r.comment_count,
            classified_count=r.classified_count,
            polarity={"긍정": r.pos, "부정": r.neg, "중립": r.neu},
        )
        for r in rows
    ]


async def list_comments(
    session: AsyncSession,
    owner_id: int,
    post_id: int,
    offset: int,
    limit: int,
    polarity: str | None = None,
    include_deleted: bool = False,
) -> list[CommentRead]:
    owned = await session.execute(
        text(
            "SELECT 1 FROM posts p JOIN watch_targets t ON t.id = p.target_id "
            "WHERE p.id = :id AND t.owner_id = :owner_id"
        ),
        {"id": post_id, "owner_id": owner_id},
    )
    if owned.scalar_one_or_none() is None:
        raise NotFoundError(f"게시글을 찾을 수 없습니다. (id={post_id})")
    where = ["c.post_id = :post_id"]
    if not include_deleted:
        where.append("c.deleted_at IS NULL")
    if polarity:
        where.append("f.polarity = :polarity")
    rows = await session.execute(
        text(f"""
        SELECT c.id, c.kind, c.url, c.external_id, c.parent_external_id, c.body,
               c.current_version, c.posted_at, c.deleted_at,
               f.polarity, f.primary_emotion, f.emotions, f.intensity, f.legal_flag,
               f.confidence, f.method
        {_CURRENT}
        WHERE {" AND ".join(where)}
        ORDER BY c.posted_at DESC NULLS LAST, c.id DESC
        OFFSET :offset LIMIT :limit
        """),
        {"post_id": post_id, "polarity": polarity, "offset": offset, "limit": limit},
    )
    return [
        CommentRead(
            id=r.id,
            kind=r.kind,
            url=r.url,
            external_id=r.external_id,
            parent_external_id=r.parent_external_id,
            body=r.body,
            version=r.current_version,
            posted_at=r.posted_at,
            deleted_at=r.deleted_at,
            classification=_classification(r),
        )
        for r in rows
    ]


async def sentiment_stats(
    session: AsyncSession,
    owner_id: int,
    date_from: date | None = None,
    date_to: date | None = None,
    target_id: int | None = None,
    post_id: int | None = None,
) -> SentimentStats:
    """날짜는 한국 시간 기준 댓글·글 작성일."""
    where = ["t.owner_id = :owner_id", "c.deleted_at IS NULL", "f.comment_id IS NOT NULL"]
    params: dict = {"owner_id": owner_id}
    day_expr = "(coalesce(c.posted_at, c.first_seen_at) AT TIME ZONE 'Asia/Seoul')::date"
    if date_from:
        where.append(f"{day_expr} >= :date_from")
        params["date_from"] = date_from
    if date_to:
        where.append(f"{day_expr} <= :date_to")
        params["date_to"] = date_to
    if target_id:
        where.append("p.target_id = :target_id")
        params["target_id"] = target_id
    if post_id:
        where.append("p.id = :post_id")
        params["post_id"] = post_id
    cond = " AND ".join(where)

    daily_rows = await session.execute(
        text(
            f"SELECT {day_expr} AS day, f.polarity, count(*) AS n {_CURRENT} "
            f"WHERE {cond} GROUP BY 1, 2 ORDER BY 1"
        ),
        params,
    )
    daily: dict[date, DailyCount] = {}
    polarity: dict[str, int] = {"긍정": 0, "부정": 0, "중립": 0}
    for r in daily_rows:
        d = daily.setdefault(r.day, DailyCount(day=r.day))
        setattr(d, r.polarity, r.n)
        polarity[r.polarity] = polarity.get(r.polarity, 0) + r.n

    emo_rows = await session.execute(
        text(
            f"SELECT e AS emotion, count(*) AS n {_CURRENT} "
            f"CROSS JOIN LATERAL unnest(f.emotions) AS e WHERE {cond} GROUP BY 1 ORDER BY 2 DESC"
        ),
        params,
    )
    intensity_rows = await session.execute(
        text(f"SELECT f.intensity, count(*) AS n {_CURRENT} WHERE {cond} GROUP BY 1 ORDER BY 1"),
        params,
    )
    flag_rows = await session.execute(
        text(
            f"SELECT f.legal_flag, count(*) AS n {_CURRENT} "
            f"WHERE {cond} AND f.legal_flag IS NOT NULL GROUP BY 1 ORDER BY 2 DESC"
        ),
        params,
    )
    return SentimentStats(
        total=sum(polarity.values()),
        polarity=polarity,
        emotions={r.emotion: r.n for r in emo_rows},
        intensity={str(r.intensity): r.n for r in intensity_rows},
        legal_flags={r.legal_flag: r.n for r in flag_rows},
        daily=list(daily.values()),
    )


async def legal_flagged(
    session: AsyncSession,
    owner_id: int,
    offset: int,
    limit: int,
    target_id: int | None = None,
) -> list[LegalFlaggedRead]:
    """법적 검토: 법적 플래그가 붙은 댓글·글. 작성자 원본 표기를 함께 돌려준다.

    법적 검토(legal_candidates)로 복사된 건은 거기 영구 보관된 작성자·본문·사유를 우선한다
    (작성자 원본 30일 보관 테이블이 비워져도 남는다).
    """
    # 사용자가 직접 법적 검토로 보낸 건(judged_by)은 모델이 플래그를 붙이지 않아도 보여준다
    where = [
        "t.owner_id = :owner_id",
        "(f.legal_flag IS NOT NULL OR lc.judged_by = :human)",
    ]
    params: dict = {"owner_id": owner_id, "offset": offset, "limit": limit, "human": HUMAN}
    if target_id:
        where.append("p.target_id = :target_id")
        params["target_id"] = target_id
    rows = await session.execute(
        text(f"""
        SELECT c.id, c.kind, c.url, c.external_id,
               COALESCE(c.body, lc.body_snapshot) AS body, c.posted_at, c.first_seen_at,
               c.deleted_at, p.id AS post_id, p.target_id, p.url AS post_url, p.title AS post_title,
               s.platform, COALESCE(f.legal_flag, lc.flag) AS legal_flag, f.confidence,
               COALESCE(f.decided_at, lc.created_at) AS decided_at,
               COALESCE(lc.reason, r.result ->> 'legal_reason') AS legal_reason,
               COALESCE(lc.author_display, a.author_display) AS author_display,
               COALESCE(lc.author_platform_id, a.author_platform_id) AS author_platform_id,
               lc.id AS candidate_id, lc.status AS review_status,
               lc.evidence_status, lc.evidence_error,
               (SELECT count(*) FROM evidence_files e WHERE e.legal_candidate_id = lc.id)
                 AS evidence_count
        {_CURRENT}
        JOIN sources s ON s.id = p.source_id
        LEFT JOIN comment_authors_raw a ON a.comment_id = c.id
        LEFT JOIN legal_candidates lc
          ON lc.comment_id = c.id AND lc.version = c.current_version
        LEFT JOIN LATERAL (
            SELECT result FROM classification_runs
            WHERE comment_id = c.id AND version = c.current_version AND status = 'ok'
            ORDER BY id DESC LIMIT 1
        ) r ON true
        WHERE {" AND ".join(where)}
        ORDER BY COALESCE(f.decided_at, lc.created_at) DESC
        OFFSET :offset LIMIT :limit
        """),
        params,
    )
    return [LegalFlaggedRead.model_validate(dict(r._mapping)) for r in rows]
