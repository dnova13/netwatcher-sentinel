"""라우터에서 사용하는 공통 의존성."""

from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import TokenError, decode_token
from app.db.session import get_session
from app.models import User
from app.services.auth import AuthError, AuthService
from app.services.target import TargetService

SessionDep = Annotated[AsyncSession, Depends(get_session)]

_bearer = HTTPBearer(auto_error=False)


def get_auth_service(session: SessionDep) -> AuthService:
    return AuthService(session)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


async def get_current_user(
    service: AuthServiceDep,
    cred: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> User:
    if cred is None:
        raise AuthError("로그인이 필요합니다.")
    try:
        user_id = decode_token(cred.credentials, "access")
    except TokenError as e:
        raise AuthError(str(e)) from e
    return await service.get(user_id)


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_target_service(session: SessionDep, user: CurrentUser) -> TargetService:
    return TargetService(session, owner_id=user.id)


TargetServiceDep = Annotated[TargetService, Depends(get_target_service)]
