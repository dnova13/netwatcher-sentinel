"""감시 대상(링크) 등록·조회·변경. 모든 동작은 소유자(owner_id) 범위 안에서만 한다."""

from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.netguard import assert_public_url
from app.models import Source, WatchTarget
from app.schemas.target import TargetCreate, TargetUpdate
from app.services.ingest import get_or_create_source
from app.services.site import verified_profile
from collectors import registry
from collectors.base import CollectorError
from collectors.generic import ExtractRules, GenericAdapter, domain_of, normalize_url


class UnsupportedSiteError(AppError):
    status_code = 422
    code = "UNSUPPORTED_SITE"


class NeedsAnalysisError(AppError):
    """프론트는 이 코드를 받으면 사이트 분석 화면으로 이어간다."""

    status_code = 422
    code = "NEEDS_ANALYSIS"


class TargetService:
    def __init__(self, session: AsyncSession, owner_id: int) -> None:
        self.session = session
        self.owner_id = owner_id

    async def create(self, data: TargetCreate) -> tuple[WatchTarget, Source]:
        if not settings.AUTO_COLLECT:
            raise UnsupportedSiteError(registry.AUTO_COLLECT_OFF)
        domain = None
        try:
            adapter = registry.resolve(data.url.strip())
        except registry.UnknownSiteError as e:
            adapter, domain = await self._generic(data.url, e)
        except registry.UnsupportedSiteError as e:
            raise UnsupportedSiteError(str(e)) from e
        # 꺼져 있을 때 자동 수집 모듈을 불러오지 않도록 여기서 가져온다
        from autocollect.policy import clamp, refusal

        if reason := refusal(adapter.platform):
            raise UnsupportedSiteError(reason)
        normalized = adapter.normalize_url(data.url.strip())

        # 같은 사용자 안에서만 중복 검사 (사용자끼리는 같은 링크를 따로 등록할 수 있음)
        dup = (
            await self.session.execute(
                select(WatchTarget).where(
                    WatchTarget.owner_id == self.owner_id,
                    WatchTarget.normalized_url == normalized,
                )
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictError(f"이미 등록된 링크입니다. (id={dup.id})")

        source = await get_or_create_source(
            self.session, adapter.name, adapter.platform, domain,
            name=f"{adapter.name}:{domain}" if domain else None,
        )  # fmt: skip
        minutes = data.poll_minutes or settings.DEFAULT_POLL_MINUTES
        target = WatchTarget(
            owner_id=self.owner_id,
            created_by=self.owner_id,
            source_id=source.id,
            kind=registry.link_kind(adapter, normalized),
            url=data.url.strip(),
            normalized_url=normalized,
            poll_interval=clamp(timedelta(minutes=minutes)),
        )
        self.session.add(target)
        await self.session.commit()
        await self.session.refresh(target)
        return target, source

    async def _generic(self, raw_url: str, cause: Exception) -> tuple[GenericAdapter, str]:
        """사람이 확인해 둔 규칙이 있는 사이트면 그 규칙으로 읽는다."""
        try:
            url = normalize_url(raw_url)
            await assert_public_url(url)
        except (ValueError, CollectorError) as e:
            raise UnsupportedSiteError(str(e)) from e
        profile = await verified_profile(self.session, self.owner_id, domain_of(url))
        if profile is None:
            raise NeedsAnalysisError(
                "처음 보는 사이트입니다. 댓글 위치를 먼저 분석해야 합니다."
            ) from cause
        return GenericAdapter(ExtractRules.model_validate(profile.rules)), profile.domain

    async def get(self, target_id: int) -> tuple[WatchTarget, Source]:
        row = (
            await self.session.execute(
                select(WatchTarget, Source)
                .join(Source, Source.id == WatchTarget.source_id)
                .where(WatchTarget.id == target_id, WatchTarget.owner_id == self.owner_id)
            )
        ).one_or_none()
        if row is None:
            # 남의 대상도 "없음"으로 답한다 (존재 여부를 알려주지 않음)
            raise NotFoundError(f"감시 대상을 찾을 수 없습니다. (id={target_id})")
        return row[0], row[1]

    async def list(self, offset: int, limit: int) -> Sequence[tuple[WatchTarget, Source]]:
        rows = await self.session.execute(
            select(WatchTarget, Source)
            .join(Source, Source.id == WatchTarget.source_id)
            .where(WatchTarget.owner_id == self.owner_id)
            .order_by(WatchTarget.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return [(t, s) for t, s in rows]

    async def update(self, target_id: int, data: TargetUpdate) -> tuple[WatchTarget, Source]:
        target, source = await self.get(target_id)
        if data.active and source.adapter == registry.MANUAL:
            raise ConflictError("직접 붙여넣은 글은 자동으로 수집하지 않습니다.")
        if data.active is not None:
            target.active = data.active
        if data.poll_minutes is not None:
            target.poll_interval = timedelta(minutes=data.poll_minutes)
        await self.session.commit()
        await self.session.refresh(target)
        return target, source
