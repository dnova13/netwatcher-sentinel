from fastapi import APIRouter, Request

from app.core.config import Settings
from app.schemas.auth import AppConfig

router = APIRouter()


@router.get("/config", response_model=AppConfig)
async def app_config(request: Request) -> AppConfig:
    """프론트가 처음에 읽는 설정: 저장 모드, 로그인 필요 여부, 분석 상한 등."""
    cfg: Settings = request.app.state.settings  # create_app 에 넘긴 설정
    return AppConfig(
        storage_mode=cfg.STORAGE_MODE,
        auth_required=cfg.is_db_mode,
        allow_signup=cfg.is_db_mode and cfg.ALLOW_SIGNUP,
        max_items_per_analysis=cfg.MAX_ITEMS_PER_ANALYSIS,
        board_include_body=cfg.BOARD_INCLUDE_BODY,
        auto_collect=cfg.AUTO_COLLECT,
    )
