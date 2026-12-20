import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# 앱 import 전에 테스트 전용 DB 와 고정 키로 교체 (환경 변수가 .env 보다 우선)
TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://sentinel:sentinel@localhost:5452/sentinel_test"
)
os.environ["DATABASE_URL"] = TEST_DB
os.environ["STORAGE_MODE"] = "db"
os.environ["AUTHOR_HMAC_SECRET"] = "test-secret"
os.environ["JWT_SECRET"] = "test-jwt-secret-0123456789abcdef0123"
os.environ["ALLOW_SIGNUP"] = "true"
os.environ["AUTO_COLLECT"] = "true"
os.environ["YOUTUBE_API_KEY"] = "test-key"
os.environ["GROQ_API_KEY"] = "test-key"
# .env 에 실제 키가 있어도 테스트가 외부 모델을 부르지 않게 비운다 (한도를 쓰고 느려진다)
for _name in (
    "OPENROUTER_API_KEY", "ZAI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
    "OLLAMA_API_KEY", "OLLAMA_BASE_URL", "LOCAL_AI_MODEL", "ADMIN_PASSWORD",
):  # fmt: skip
    os.environ[_name] = ""
os.environ["CLASSIFIER_CONFIG"] = str(ROOT / "config" / "classifier.yaml")

from sqlalchemy import text  # noqa: E402

from app.db.engine import engine  # noqa: E402

TABLES = (
    "app_settings, gold_evals, gold_items, "
    "site_profiles, audit_log, evidence_files, legal_candidates, "
    "analysis_runs, classification_runs, classification_final, review_queue, "
    "comment_authors_raw, comment_versions, comments, posts, watch_targets, sources, "
    "budget_counters, users"
)


async def _db_available() -> bool:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        await engine.dispose()


_DB_OK = asyncio.run(_db_available())


@pytest.fixture(scope="session")
def migrated() -> None:
    if not _DB_OK:
        pytest.skip("테스트 DB 에 연결할 수 없습니다 (docker compose up -d postgres)")
    subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"db_url={TEST_DB}", "upgrade", "head"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )


async def _truncate() -> None:
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    await engine.dispose()


@pytest.fixture
async def session(migrated):
    """서비스 계층 테스트용 세션. 테스트마다 테이블을 비운다."""
    from app.db.session import AsyncSessionLocal

    await _truncate()
    async with AsyncSessionLocal() as s:
        yield s
    await engine.dispose()


async def make_user(session, username: str = "alice"):
    from app.models import User

    user = User(username=username, password_hash="x")
    session.add(user)
    await session.flush()
    return user


async def make_target(session, owner_id: int, video_id: str = "dQw4w9WgXcQ"):
    """감시 대상 1개와 출처(youtube)를 만든다."""
    from app.models import WatchTarget
    from app.services.ingest import get_or_create_source

    src = await get_or_create_source(session, "youtube", "youtube")
    target = WatchTarget(
        owner_id=owner_id,
        source_id=src.id,
        url=f"https://youtu.be/{video_id}",
        normalized_url=f"https://www.youtube.com/watch?v={video_id}",
    )
    session.add(target)
    await session.flush()
    return target, src


@pytest.fixture
def client(migrated, monkeypatch):
    """db 모드 API 테스트용. 큐 등록은 막는다 (Redis 에 실제 작업을 넣지 않음)."""
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import manual, targets
    from app.main import create_app

    monkeypatch.setattr(targets, "_enqueue", lambda target_id: False)
    monkeypatch.setattr(manual, "_enqueue", lambda post_id: False)
    asyncio.run(_truncate())
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as c:
        yield c
    asyncio.run(engine.dispose())


def login(client, username: str = "alice", password: str = "password-123") -> dict:
    """가입 후 로그인해서 Authorization 헤더를 돌려준다."""
    client.post("/api/v1/auth/signup", json={"username": username, "password": password})
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}
