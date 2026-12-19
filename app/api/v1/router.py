"""저장 모드에 따라 등록할 API 를 나눈다 (설계서 v3 11장).

- 공통: /health, /config
- db 모드: /auth, /targets, /posts, /stats, /legal  (로그인 필요, 자기 데이터만)
- local 모드: /analyze/stream  (서버는 저장하지 않음)
"""

from fastapi import APIRouter

from app.api.v1.endpoints import health, meta
from app.core.config import Settings


def build_router(cfg: Settings) -> APIRouter:
    router = APIRouter()
    router.include_router(health.router, prefix="/health", tags=["health"])
    router.include_router(meta.router, tags=["config"])
    if cfg.is_db_mode:
        from app.api.v1.endpoints import auth, legal, posts, stats, targets

        router.include_router(auth.router, prefix="/auth", tags=["auth"])
        router.include_router(targets.router, prefix="/targets", tags=["targets"])
        router.include_router(posts.router, prefix="/posts", tags=["posts"])
        router.include_router(stats.router, prefix="/stats", tags=["stats"])
        router.include_router(legal.router, prefix="/legal", tags=["legal"])
    else:
        from app.api.v1.endpoints import analyze

        router.include_router(analyze.router, prefix="/analyze", tags=["analyze"])
    return router
