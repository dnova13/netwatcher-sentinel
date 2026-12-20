from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import build_router
from app.core.config import Settings, settings
from app.core.exceptions import register_exception_handlers
from app.db.engine import engine
from app.services.analyze_jobs import jobs


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await jobs.close()  # 돌고 있던 local 분석을 멈춘다
    # 종료 시 커넥션 풀 정리
    await engine.dispose()


def create_app(cfg: Settings | None = None) -> FastAPI:
    """cfg 를 넘기면 그 설정(저장 모드)으로 앱을 만든다 (테스트에서 두 모드를 모두 검사)."""
    cfg = cfg or settings
    app = FastAPI(
        title=settings.APP_NAME,
        debug=settings.DEBUG,
        lifespan=lifespan,
        # 운영 환경에서는 API 문서 비노출
        docs_url=None if settings.APP_ENV == "prod" else "/docs",
        redoc_url=None if settings.APP_ENV == "prod" else "/redoc",
    )

    if settings.CORS_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ORIGINS,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    register_exception_handlers(app)
    app.state.settings = cfg
    app.include_router(build_router(cfg), prefix=cfg.API_V1_PREFIX)
    return app


app = create_app()
