"""사이트 분석 요청·확인. 규칙은 사용자마다 따로 두고, 사람이 확인해야 쓴다."""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.netguard import assert_public_url
from app.models import SiteProfile
from app.schemas.site import SiteCandidate, SiteProfileRead
from collectors import registry
from collectors.base import CollectorError
from collectors.generic import ExtractRules, domain_of, normalize_url

BROKEN_AFTER = 3  # 연속으로 이만큼 댓글을 못 찾으면 구조가 바뀐 것으로 본다
MAX_ANALYZING = 3


class SiteError(AppError):
    status_code = 422
    code = "SITE_NOT_ANALYZABLE"


async def verified_profile(session: AsyncSession, owner_id: int, domain: str) -> SiteProfile | None:
    return (
        await session.execute(
            select(SiteProfile)
            .where(
                SiteProfile.owner_id == owner_id,
                SiteProfile.domain == domain,
                SiteProfile.status == "verified",
            )
            .order_by(SiteProfile.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def read(p: SiteProfile) -> SiteProfileRead:
    return SiteProfileRead(
        id=p.id,
        domain=p.domain,
        url=p.url,
        status=p.status,
        fail_reason=p.fail_reason,
        candidates=[
            SiteCandidate(count=c["count"], samples=c["samples"]) for c in p.candidates or []
        ],
        created_at=p.created_at,
    )


class SiteService:
    def __init__(self, session: AsyncSession, owner_id: int) -> None:
        self.session = session
        self.owner_id = owner_id

    async def analyze(self, raw_url: str) -> SiteProfile:
        if not settings.AUTO_COLLECT:
            raise SiteError(registry.AUTO_COLLECT_OFF)
        try:
            registry.resolve(raw_url.strip())
        except registry.UnknownSiteError:
            pass
        except registry.UnsupportedSiteError as e:
            raise SiteError(str(e)) from e  # robots.txt 로 막힌 곳 등은 분석도 하지 않는다
        else:
            raise SiteError("이미 지원하는 사이트입니다. 링크를 바로 등록하세요.")
        try:
            url = normalize_url(raw_url)
            await assert_public_url(url)
        except (ValueError, CollectorError) as e:
            raise SiteError(str(e)) from e
        running = (
            await self.session.execute(
                select(func.count()).where(
                    SiteProfile.owner_id == self.owner_id, SiteProfile.status == "analyzing"
                )
            )
        ).scalar_one()
        if running >= MAX_ANALYZING:
            raise ConflictError("분석 중인 사이트가 많습니다. 끝난 뒤 다시 해 주세요.")
        domain = domain_of(url)
        last = (
            await self.session.execute(
                select(func.max(SiteProfile.version)).where(
                    SiteProfile.owner_id == self.owner_id, SiteProfile.domain == domain
                )
            )
        ).scalar_one()
        profile = SiteProfile(
            owner_id=self.owner_id, domain=domain, url=url, extractor="dom", rules={},
            version=(last or 0) + 1, status="analyzing",
        )  # fmt: skip
        self.session.add(profile)
        await self.session.commit()
        await self.session.refresh(profile)
        return profile

    async def get(self, profile_id: int) -> SiteProfile:
        p = await self.session.get(SiteProfile, profile_id)
        if p is None or p.owner_id != self.owner_id:
            raise NotFoundError("사이트 분석 결과를 찾을 수 없습니다.")
        return p

    async def verify(self, profile_id: int, choice: int | None) -> SiteProfile:
        p = await self.get(profile_id)
        if p.status != "draft":
            raise ConflictError("확인을 기다리는 분석 결과가 아닙니다.")
        if choice is None:
            p.status, p.fail_reason = "rejected", "사용자가 맞는 후보가 없다고 표시했습니다."
        else:
            if choice >= len(p.candidates or []):
                raise SiteError("없는 후보입니다.")
            p.rules = ExtractRules.model_validate(p.candidates[choice]["rules"]).model_dump()
            p.status, p.verified_by = "verified", self.owner_id
            p.verified_at = datetime.now(UTC)
        p.candidates = None  # 미리보기에는 남의 글이 들어 있으므로 확인이 끝나면 지운다
        await self.session.commit()
        await self.session.refresh(p)
        return p
