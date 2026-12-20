from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.\-]+$")
    password: str = Field(min_length=8, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # 초


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    role: str
    created_at: datetime


class AppConfig(BaseModel):
    """프론트가 처음에 읽는 서버 설정."""

    storage_mode: str
    auth_required: bool
    allow_signup: bool
    max_items_per_analysis: int
    board_include_body: bool
    auto_collect: bool
