"""가입·로그인·토큰 갱신·로그아웃 (db 모드)."""

from fastapi import APIRouter, Cookie, Response, status

from app.api.deps import AuthServiceDep, CurrentUser
from app.core.config import settings
from app.core.security import TokenError, create_token, decode_token
from app.schemas.auth import Credentials, TokenResponse, UserRead
from app.services.auth import AuthError

router = APIRouter()

REFRESH_COOKIE = "refresh_token"


def _issue(response: Response, user_id: int) -> TokenResponse:
    response.set_cookie(
        REFRESH_COOKIE,
        create_token(user_id, "refresh"),
        max_age=settings.JWT_REFRESH_DAYS * 24 * 3600,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        path=f"{settings.API_V1_PREFIX}/auth",  # 인증 경로로만 전송
    )
    return TokenResponse(
        access_token=create_token(user_id, "access"),
        expires_in=settings.JWT_ACCESS_MINUTES * 60,
    )


@router.post("/signup", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def signup(data: Credentials, service: AuthServiceDep) -> UserRead:
    return UserRead.model_validate(await service.signup(data))


@router.post("/login", response_model=TokenResponse)
async def login(data: Credentials, response: Response, service: AuthServiceDep) -> TokenResponse:
    user = await service.authenticate(data)
    return _issue(response, user.id)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    response: Response,
    service: AuthServiceDep,
    refresh_token: str | None = Cookie(None),
) -> TokenResponse:
    if not refresh_token:
        raise AuthError("로그인이 필요합니다.")
    try:
        user_id = decode_token(refresh_token, "refresh")
    except TokenError as e:
        raise AuthError(str(e)) from e
    user = await service.get(user_id)
    return _issue(response, user.id)  # 갱신 토큰도 새로 발급 (만료 연장)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=f"{settings.API_V1_PREFIX}/auth")


@router.get("/me", response_model=UserRead)
async def me(user: CurrentUser) -> UserRead:
    return UserRead.model_validate(user)
