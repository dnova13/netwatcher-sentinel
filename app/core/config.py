"""애플리케이션 설정 (.env 파일 → 환경 변수 → 기본값 순으로 로드)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # 앱
    APP_NAME: str = "netwatcher-sentinel"
    APP_ENV: Literal["local", "dev", "staging", "prod"] = "local"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"
    CORS_ORIGINS: list[str] = []

    # 저장 모드 (설계서 v3 1.4)
    #   db    : PostgreSQL 저장, JWT 로그인, 사용자별 완전 분리, 주기 감시
    #   local : 서버는 수집·분류만 하고 저장 안 함, 결과는 브라우저(IndexedDB)에 저장
    STORAGE_MODE: Literal["db", "local"] = "db"

    # 분석 1회 상한 (최신순). 게시판 글은 기본 제목만 분석한다 (본문이 길면 느려짐)
    MAX_ITEMS_PER_ANALYSIS: int = 1000
    BOARD_INCLUDE_BODY: bool = False

    # 인증 (db 모드)
    JWT_SECRET: str = "change-me-jwt"
    JWT_ACCESS_MINUTES: int = 15
    JWT_REFRESH_DAYS: int = 14
    ALLOW_SIGNUP: bool = True
    # 갱신 토큰 쿠키의 Secure 속성 (HTTPS 로 서비스할 때 true)
    COOKIE_SECURE: bool = False

    # 데이터베이스 / Redis
    DATABASE_URL: str = "postgresql+asyncpg://sentinel:sentinel@localhost:5452/sentinel"
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    REDIS_URL: str = "redis://localhost:6389/0"

    # 작성자 키 (HMAC-SHA256). 바꾸면 기존 author_key 와 연결이 끊긴다
    AUTHOR_HMAC_SECRET: str = "change-me"
    # 작성자 원본 표기 보관 일수 (설계서 5.4)
    AUTHOR_RAW_TTL_DAYS: int = 30

    # db 모드의 주기적인 자동 수집(autocollect/). 켜지 않으면 그 폴더를 불러오지 않는다.
    # local 모드에서 사용자가 [분석]을 눌러 링크를 한 번 읽는 것은 이 값과 관계없이 된다
    AUTO_COLLECT: bool = False

    # 수집
    YOUTUBE_API_KEY: str = ""
    YOUTUBE_DAILY_UNITS: int = 10_000
    HTTP_USER_AGENT: str = "netwatcher-sentinel/0.1 (+comment sentiment research)"
    DEFAULT_POLL_MINUTES: int = 60
    # HTML 수집: 같은 사이트에 보내는 요청 사이 최소 간격(초).
    # robots.txt 의 Crawl-delay 가 더 길면 그것을 따른다
    HTTP_REQUEST_INTERVAL: float = 1.0

    # LLM 공급자 키 (없으면 해당 공급자는 사용 불가)
    GROQ_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""
    ZAI_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    # Ollama 서버. 주소를 비우면 classifier.yaml 의 값(이 PC)을 쓴다. 키는 인증을 건 서버만
    OLLAMA_BASE_URL: str = ""
    OLLAMA_API_KEY: str = ""
    # 로컬 AI 로 쓸 Ollama 모델. 비우면 classifier.yaml 의 값. 관리자 페이지에서 고르면 그 값이 우선
    LOCAL_AI_MODEL: str = ""

    # 관리자 페이지(/admin) 암호. 비우면 열 수 없다. 운영(APP_ENV=prod)에서는 8자 이상
    ADMIN_PASSWORD: str = ""
    ADMIN_SESSION_MINUTES: int = 120
    # 관리자 페이지를 열 수 있는 IP. 쉼표로 여러 개, 대역(192.168.0.0/24)도 된다. 기본은 이 PC 만
    ADMIN_ALLOWED_IPS: str = "127.0.0.1,::1"

    # 증거 보존 (db 모드, 설계서 9장)
    #   s3         : MinIO(S3 호환)에 오브젝트 잠금(governance)으로 저장. docker compose 의 minio
    #   filesystem : EVIDENCE_DIR 에 읽기 전용 파일로 저장 (테스트·간이용, 변조 방지가 약함)
    EVIDENCE_STORAGE: Literal["s3", "filesystem"] = "s3"
    EVIDENCE_DIR: Path = ROOT_DIR / "data" / "evidence"
    EVIDENCE_RETENTION_DAYS: int = 1825  # 오브젝트 잠금 보관 기간 (5년)
    EVIDENCE_URL_TTL_SECONDS: int = 300  # 증거 열람 링크 유효 시간
    EVIDENCE_MAX_UPLOAD_MB: int = 30
    S3_ENDPOINT_URL: str = "http://localhost:9010"
    S3_ACCESS_KEY: str = "sentinel"
    S3_SECRET_KEY: str = "sentinel-minio-secret"
    S3_BUCKET: str = "sentinel-evidence"
    S3_REGION: str = "us-east-1"
    # RFC 3161 시점 증명 서버 (해시만 보낸다). 비우면 시점 증명을 하지 않는다
    TSA_URL: str = "http://timestamp.digicert.com"
    # 페이지 캡처 제한 시간(초)
    CAPTURE_TIMEOUT_SECONDS: int = 45

    # 분류 설정 파일 (모드, 모델, 배치 크기, 공급자 주소, 예산)
    CLASSIFIER_CONFIG: Path = ROOT_DIR / "config" / "classifier.yaml"
    PROMPTS_DIR: Path = ROOT_DIR / "prompts"

    @property
    def is_db_mode(self) -> bool:
        return self.STORAGE_MODE == "db"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
