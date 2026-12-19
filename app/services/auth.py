"""가입·로그인 (db 모드)."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import AppError, ConflictError
from app.core.security import hash_password, verify_password
from app.models import User
from app.schemas.auth import Credentials


class AuthError(AppError):
    status_code = 401
    code = "UNAUTHORIZED"


class SignupClosedError(AppError):
    status_code = 403
    code = "SIGNUP_CLOSED"


class AuthService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def signup(self, data: Credentials) -> User:
        if not settings.ALLOW_SIGNUP:
            raise SignupClosedError("가입이 닫혀 있습니다.")
        exists = await self.session.execute(select(User.id).where(User.username == data.username))
        if exists.scalar_one_or_none() is not None:
            raise ConflictError("이미 사용 중인 아이디입니다.")
        # 첫 가입자는 관리자
        count = (await self.session.execute(select(func.count()).select_from(User))).scalar_one()
        user = User(
            username=data.username,
            password_hash=hash_password(data.password),
            role="admin" if count == 0 else "viewer",
        )
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def authenticate(self, data: Credentials) -> User:
        user = (
            await self.session.execute(select(User).where(User.username == data.username))
        ).scalar_one_or_none()
        # 아이디가 없을 때와 비밀번호가 틀릴 때 같은 메시지 (아이디 존재 여부를 알려주지 않음)
        if user is None or not verify_password(data.password, user.password_hash):
            raise AuthError("아이디 또는 비밀번호가 맞지 않습니다.")
        return user

    async def get(self, user_id: int) -> User:
        user = await self.session.get(User, user_id)
        if user is None:
            raise AuthError("사용자를 찾을 수 없습니다.")
        return user
