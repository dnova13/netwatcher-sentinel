# netwatcher-sentinel — 기술 학습 노트

> 작성일: 2026-12-18 / 관련 문서: [DESIGN.md](DESIGN.md) 4장(기술 스택)

---

## 0. 이 문서의 용도

설계서 v2 기술 스택 중 처음 쓰는 기술을 정리한 노트다. 각 기술은 아래 순서로 설명한다.

1. 무엇인가 (한 줄 요약)
2. 이 프로젝트에서 어디에 쓰나
3. 예시 코드

---

## 1. Pydantic v2

### 1.1 무엇인가
"이 데이터는 이런 모양이어야 한다"를 클래스로 적어두면, 들어온 데이터가 그 모양에 맞는지 자동으로 검사해 주는 라이브러리다. 타입이 맞지 않거나 허용 범위를 벗어나면, 어느 필드가 왜 틀렸는지 알려주는 에러를 낸다.

### 1.2 이 프로젝트에서 쓰는 곳
| 쓰는 곳 | 내용 |
|---|---|
| **LLM 응답 검사** (가장 중요) | LLM은 가끔 엉뚱한 값을 낸다 (태그 오타, 강도 5, 필드 누락). 검사에 걸리면 DB에 넣지 않고 재요청 |
| LLM용 JSON 스키마 생성 | 같은 클래스에서 구조화 출력용 스키마를 자동 생성. 스키마를 손으로 따로 관리하지 않음 |
| API 요청/응답 검사 | FastAPI는 Pydantic 기반이라 요청 본문과 응답 형식을 자동 검사 |
| 설정 로드 | `pydantic-settings`로 `.env`와 환경변수를 타입이 있는 설정 객체로 읽음 |

### 1.3 예시
```python
from typing import Literal
from pydantic import BaseModel, Field, ValidationError

Emotion = Literal["기쁨", "감동", "감사", "응원", "칭찬", "기대", "공감", "안도",
                  "분노", "혐오", "실망", "슬픔", "불안", "불신", "조롱", "불만", "피로", "위협"]
LegalFlag = Literal["모욕", "명예훼손_의심", "협박", "성적_비하", "개인정보_노출"]


class Result(BaseModel):
    idx: int
    polarity: Literal["긍정", "부정", "중립"]  # 이 셋 중 하나만 허용
    emotions: list[Emotion]
    primary: Emotion | None
    intensity: int = Field(ge=1, le=3)  # 1~3만 허용
    legal_flag: LegalFlag | None
    legal_reason: str | None = None
    confidence: float = Field(ge=0, le=1)


class BatchResult(BaseModel):
    results: list[Result]


# LLM 응답 검사
try:
    batch = BatchResult.model_validate_json(llm_response_text)
except ValidationError as e:
    ...  # 어느 필드가 틀렸는지 e.errors()에 들어 있음 → 재요청

# LLM에게 줄 JSON 스키마 자동 생성
schema = BatchResult.model_json_schema()
```

---

## 2. SQLAlchemy 2.0 (async)

### 2.1 무엇인가
SQL을 문자열로 쓰는 대신 파이썬 클래스와 메서드로 DB를 다루는 도구(ORM, Object Relational Mapper)다. 테이블 하나가 클래스 하나, 행 하나가 객체 하나에 대응한다. 필요하면 SQL을 직접 쓰는 것도 섞어 쓸 수 있다.

### 2.2 이 프로젝트에서 쓰는 곳
- 모든 테이블(댓글, 판정 이력, 법적 후보 등)의 정의와 조회·저장.
- **async를 쓰는 이유**: 이 프로젝트의 작업은 대부분 "기다리는 일"이다 (DB 응답, 사이트 응답, LLM 응답). async는 기다리는 동안 다른 작업을 진행하므로, 같은 서버로 더 많은 일을 처리한다.
- 장점: 편집기가 오타를 잡아주고, 테이블 간 관계(댓글 → 게시글)를 객체로 다룰 수 있다.
- 복잡한 집계(감정 통계 등)는 SQL을 직접 써도 된다.

### 2.3 예시
```python
from datetime import datetime
from sqlalchemy import ForeignKey, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Post(Base):
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str]
    title: Mapped[str | None]
    comments: Mapped[list["Comment"]] = relationship(back_populates="post")


class Comment(Base):
    __tablename__ = "comments"
    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"))
    body: Mapped[str | None]
    body_hash: Mapped[str] = mapped_column(String(64))
    deleted_at: Mapped[datetime | None]
    post: Mapped[Post] = relationship(back_populates="comments")


# 조회 (async 세션)
async def list_alive_comments(session, post_id: int) -> list[Comment]:
    stmt = (
        select(Comment)
        .where(Comment.post_id == post_id, Comment.deleted_at.is_(None))
        .order_by(Comment.id)
    )
    return list((await session.execute(stmt)).scalars())


# 저장
async def add_comment(session, comment: Comment) -> None:
    session.add(comment)
    await session.commit()
```

### 2.4 FastAPI에서 쓰는 DB 접근 방식 비교
| 방식 | 사용 빈도 | 특징 |
|---|---|---|
| **SQLAlchemy 2.0 ORM** | 가장 많음 | 사실상 표준. 기능이 가장 많고 자료가 풍부 |
| SQLModel | 많음 | FastAPI 제작자가 만든 도구. SQLAlchemy 위에 Pydantic을 합침. 단순 CRUD엔 편하지만 복잡한 쿼리는 결국 SQLAlchemy 문법을 씀 |
| Raw SQL (SQLAlchemy Core `text()`) | 보통 | SQL을 직접 작성. 쿼리를 완전히 통제하고 싶을 때 |
| Tortoise ORM | 적음 | Django ORM과 비슷한 문법 |

### 2.5 fast-api-template과의 관계
- `../fast-api-template/orm/`이 이미 이 조합이다: SQLAlchemy 2.0 async, Alembic, pydantic-settings, 레이어 구조(models / schemas / repositories / services / api).
- netwatcher-sentinel은 이 템플릿을 뼈대로 복사해서 시작한다. DB는 PostgreSQL(`asyncpg` 드라이버)로 바꾼다. 템플릿 원본은 수정하지 않는다.

---

## 3. Alembic

### 3.1 무엇인가
DB 테이블 구조 변경을 git처럼 **버전으로 기록**하는 도구다. SQLAlchemy와 같은 팀이 만든다.

### 3.2 왜 필요한가
- 개발 중에는 컬럼 추가, 테이블 추가가 계속 생긴다 (설계서 v1 → v2만 해도 테이블 6개 추가).
- 손으로 `ALTER TABLE`을 치면 "내 PC DB와 서버 DB 구조가 다르다" 같은 문제가 생긴다.
- Alembic을 쓰면 변경 파일이 `migrations/`에 쌓이고 git에 같이 커밋된다. 어느 환경이든 `upgrade head` 한 번이면 같은 구조가 된다.

### 3.3 주요 명령
```bash
# 모델 클래스와 현재 DB를 비교해서 변경 파일 자동 생성
alembic revision --autogenerate -m "add site_profiles"

# 최신 구조로 적용
alembic upgrade head

# 한 단계 되돌리기
alembic downgrade -1

# 현재 DB가 어느 버전인지 확인
alembic current
```

### 3.4 변경 파일 예시
```python
def upgrade() -> None:
    op.create_table(
        "site_profiles",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("domain", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="draft"),
    )


def downgrade() -> None:
    op.drop_table("site_profiles")
```

### 3.5 주의점
- `--autogenerate` 결과는 **항상 눈으로 검토**한다. 컬럼 이름 변경을 "삭제 + 추가"로 인식해서 데이터를 날릴 수 있다.
- materialized view, 트리거처럼 자동 감지가 안 되는 것은 `op.execute("...")`로 직접 쓴다.

---

## 4. MinIO + boto3

### 4.1 무엇인가
- **MinIO**: 내 서버에 설치하는 **파일(오브젝트) 저장소**. AWS S3와 같은 방식(API)으로 동작한다.
- **boto3**: AWS S3를 다루는 파이썬 라이브러리. MinIO가 S3와 호환되므로 그대로 쓴다.

### 4.2 일반 폴더에 저장하면 안 되는 이유
일반 폴더의 파일은 누구든(실수든 고의든) 덮어쓰거나 지울 수 있다. 법정에서 "이 캡처가 조작되지 않았다"를 보여야 할 때 이게 약점이 된다. MinIO는 이를 저장소 차원에서 막는다.

| 기능 | 의미 |
|---|---|
| **오브젝트 잠금 (WORM)** | Write Once Read Many. 한 번 쓰면 정한 기간 동안 수정·삭제 불가 |
| 버전 관리 | 같은 이름으로 다시 올려도 이전 파일이 남음 |
| 서명된 단기 URL | "10분만 열리는 링크"를 발급해 검토 화면에서 보여줌. 링크가 새도 곧 만료 |

### 4.3 governance 모드와 compliance 모드
| | governance | compliance |
|---|---|---|
| 잠금 해제 | 특별 권한이 있는 관리자는 해제·삭제 가능 | **누구도 불가** (루트 계정 포함), 기간이 끝나야 삭제 가능 |
| 용도 | 운영 초기, 정책이 아직 바뀔 수 있을 때 | 보관 기간이 확정된 뒤 |
| 이 프로젝트 | 1~3단계와 보관 기간 확정 전 | 보관 기간 확정 후 전환 |

- 오브젝트 잠금은 **버킷을 만들 때 켜야** 한다. 나중에 켤 수 없으므로 증거 버킷은 처음부터 잠금을 켠 채로 만든다.

### 4.4 예시
```python
import boto3
from datetime import datetime, timedelta, timezone

s3 = boto3.client(
    "s3",
    endpoint_url="http://minio:9000",  # AWS로 옮기면 이 줄만 바꾸면 됨
    aws_access_key_id=settings.minio_access_key,
    aws_secret_access_key=settings.minio_secret_key,
)

# 잠금을 건 업로드
s3.put_object(
    Bucket="evidence",
    Key=f"cases/{case_id}/{sha256}.png",
    Body=png_bytes,
    ContentType="image/png",
    ObjectLockMode="GOVERNANCE",
    ObjectLockRetainUntilDate=datetime.now(timezone.utc) + timedelta(days=365),
)

# 10분짜리 서명 URL 발급
url = s3.generate_presigned_url(
    "get_object",
    Params={"Bucket": "evidence", "Key": f"cases/{case_id}/{sha256}.png"},
    ExpiresIn=600,
)
```

---

## 5. Redis + RQ

### 5.1 무엇인가
- Redis는 보통 **캐시**(자주 쓰는 값 임시 저장)로 쓰지만, 여기서는 **작업 대기열(큐)** 로도 쓴다.
- **RQ** (Redis Queue): Redis를 작업 큐로 쉽게 쓰게 해주는 파이썬 라이브러리. "이 함수를 나중에 실행해 줘"를 큐에 넣으면, 별도로 떠 있는 워커 프로세스가 꺼내서 실행한다.

### 5.2 큐가 없을 때의 문제
```
수집 → 바로 분류(LLM 호출) → 바로 증거 캡처 → 다음 댓글 수집
```
- Groq가 429(한도 초과)를 내면 **수집까지 멈춘다**.
- 프로그램이 중간에 죽으면 **어디까지 했는지 잃어버린다**.
- 에펨 수집이 느리면 유튜브 수집도 같이 느려진다.

### 5.3 큐를 쓰면
```
[수집기] ─작업 넣기→ [Redis: classify 큐]   ←꺼내 처리─ [분류 워커]
                    [Redis: evidence 큐]   ←꺼내 처리─ [증거 워커]
                    [Redis: site_learn 큐] ←꺼내 처리─ [사이트 분석 워커]
```

| 문제 | 큐로 해결되는 방식 |
|---|---|
| LLM 한도 초과, 장애 | 분류만 잠시 밀리고 수집은 계속됨. 작업은 큐에 쌓였다가 나중에 처리 |
| 프로그램이 죽음 | 작업이 Redis에 남아 있어서 재시작하면 이어서 처리 |
| 실패 재시도 | "3번까지, 간격을 늘려가며" 자동 재시도. 끝까지 실패한 작업은 실패 목록에 보관 |
| 증거는 급함 | 증거 큐를 따로 두고 우선 처리 → 댓글이 삭제되기 전에 캡처 |
| Playwright는 무거움 | 증거·사이트 분석 워커 수를 2개로 제한해서 메모리 폭주 방지 |
| 배치 25개 묶기 | 쌓인 분류 대상을 25개씩 묶어 한 번에 LLM 호출 |

### 5.4 RQ가 Redis 안에 만드는 구조
RQ는 **Redis List 기반**이다 (Redis Streams가 아님).

| Redis 자료구조 | 키 예시 | 용도 |
|---|---|---|
| List | `rq:queue:classify` | 대기 중인 작업 ID 목록. 워커가 하나씩 꺼냄 |
| Hash | `rq:job:<id>` | 작업 내용 (실행할 함수, 인자, 상태, 결과, 에러) |
| Sorted Set | `rq:wip:…`, `rq:failed:…`, `rq:scheduled:…` | 처리 중, 실패, 예약(재시도 대기) 목록 |

워커는 List에서 작업 ID를 꺼내 Hash에 담긴 함수를 실행하고, 결과에 따라 성공 또는 실패 목록으로 옮긴다.

### 5.5 예시
```python
from redis import Redis
from rq import Queue, Retry

redis = Redis.from_url(settings.redis_url)
q_classify = Queue("classify", connection=redis)
q_evidence = Queue("evidence", connection=redis)

# 수집기 쪽: 작업만 넣고 바로 다음 일로
q_classify.enqueue(
    "workers.classify.classify_comments",
    comment_ids,
    retry=Retry(max=3, interval=[10, 60, 300]),  # 10초, 60초, 300초 간격 재시도
    job_timeout=120,
)
q_evidence.enqueue("workers.evidence.capture", candidate_id, at_front=True)  # 맨 앞에 넣기
```
```bash
# 워커 실행: 큐별로 따로 띄움 (앞에 적은 큐를 먼저 처리)
rq worker classify
rq worker evidence site_learn

# 상태 확인
rq info
```

---

## 6. httpx와 Playwright (헤드리스 브라우저)

### 6.1 무엇인가
- **httpx**: 서버에 HTTP 요청을 보내고 응답을 받는 라이브러리. `requests`의 async 지원판이라고 보면 된다.
- **Playwright**: 진짜 브라우저(Chromium)를 프로그램으로 조종하는 도구. **헤드리스**(화면 없이) 모드로 서버에서 돌린다. 사람이 크롬을 여는 것과 똑같이 페이지를 열고 JS를 실행하지만, 모니터에 띄우지 않는다.

### 6.2 차이
| | httpx (단순 요청) | Playwright (헤드리스 브라우저) |
|---|---|---|
| 받는 것 | 서버가 처음 보내준 HTML 원본 또는 JSON | 브라우저가 JS까지 실행한 뒤의 실제 화면 |
| 나중에 로딩되는 댓글 | 안 보임 (빈 칸) | 보임 |
| "더보기" 클릭, 스크롤 | 불가 | 가능 |
| 통신 감청 | 불가 | 가능 (페이지가 주고받는 JSON을 가로챔) |
| 스크린샷 | 불가 | 가능 (증거용) |
| 속도와 자원 | 빠르고 가벼움 | 느리고 무거움 (탭 하나에 수백 MB) |

대부분 커뮤니티는 본문을 먼저 보여주고 **댓글은 나중에 JS로 따로 불러온다.** 그래서 httpx로 HTML만 받으면 댓글이 비어 있는 경우가 많다.

### 6.3 이 프로젝트에서 나눠 쓰는 방식
| 작업 | 도구 |
|---|---|
| YouTube Data API, HTML 만으로 댓글이 보이는 사이트 | httpx |
| 스크립트를 실행해야 댓글이 보이는 사이트의 분석과 수집 | Playwright |
| 증거 캡처 (스크린샷, HTML 스냅샷) | Playwright |

즉 **먼저 httpx로 가볍게 읽어 보고, 댓글이 안 보일 때만 Playwright**를 쓴다.

### 6.4 사이트 분석은 무엇을 보나
| 순위 | 대상 | 예시 |
|---|---|---|
| ① | 받은 HTML 의 반복 덩어리 | `<li class="cmt"><span class="nick">…</span><p class="txt">…</p></li>` |
| ② | 스크립트를 실행한 뒤의 HTML | 처음엔 빈 `<div id="app">` 였다가 나중에 채워지는 사이트 |
| ③ | LLM | 글자를 모두 지운 태그 뼈대만 주고 선택자를 물어봄 |

통신 JSON 을 찾아 그 주소를 직접 부르는 방법은 쓰지 않는다. 사이트 내부 API 흉내를 내지 않기로 했기 때문이다. 아래 예시의 JSON 호출·감청은 기술 설명용이다.

스크린샷은 분석에 쓰지 않는다 (OCR은 느리고 오타가 생김). 증거용이다.

### SSRF: 남이 준 링크를 서버가 열 때의 위험
사용자가 `http://localhost:6379` 나 회사 내부망 주소를 넣으면, 서버가 대신 내부 시스템에 접속해 준다. 이것이 SSRF(서버 쪽 요청 위조)다. `app/core/netguard.py` 가 이름을 IP 로 바꿔 공개 주소인지 확인하고, 80·443 포트만 허용하며, 리다이렉트마다 다시 검사한다. Playwright 로 열 때도 페이지가 부르는 모든 요청에 같은 검사를 한다.

### 6.5 예시
```python
import httpx
from playwright.async_api import async_playwright


# httpx: 알고 있는 JSON 주소 직접 호출
async def fetch_json(url: str) -> dict:
    async with httpx.AsyncClient(timeout=10, headers={"User-Agent": UA}) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.json()


# Playwright: 페이지를 열어 통신 감청 + HTML + 스크린샷 확보
async def inspect(url: str):
    async with async_playwright() as p:
        browser = await p.chromium.launch()  # 화면 없는 크롬
        page = await browser.new_page()

        captured = []
        page.on(
            "response",
            lambda r: captured.append(r) if "json" in r.headers.get("content-type", "") else None,
        )

        await page.goto(url, wait_until="networkidle")  # 통신이 잠잠해질 때까지 대기
        await page.mouse.wheel(0, 5000)  # 스크롤 → 지연 로딩 유도
        await page.wait_for_timeout(1500)

        html = await page.content()  # JS 실행 후의 HTML
        await page.screenshot(path="shot.png", full_page=True)
        await browser.close()
        return captured, html
```

---

## 7. 비교 정리

### 7.1 RQ와 Redis Streams
| | RQ (List 기반) | Redis Streams |
|---|---|---|
| 무엇인가 | 파이썬 **작업 실행기** (함수를 큐에 넣으면 워커가 실행) | Redis의 **메시지 로그 자료구조** |
| 메시지 보관 | 꺼내서 처리하면 큐에서 빠짐 | 처리해도 로그에 남음. 과거 메시지 다시 읽기 가능 |
| 여러 소비자 | 워커끼리 작업을 나눠 가짐 | 컨슈머 그룹으로 나누기, 여러 그룹이 같은 메시지를 각자 읽기 |
| 처리 확인 | RQ가 자동 처리 | `XACK`를 직접 호출, 미확인 메시지는 `XPENDING`으로 확인 |
| 재시도, 실패 보관, 예약 실행 | **기본 제공** | 직접 구현 |
| 비슷한 것 | Celery, Sidekiq | Kafka의 작은 버전 |

- **RQ가 맞는 경우**: "이 함수를 나중에 실행해 줘, 실패하면 다시 시도해 줘" → 이 프로젝트의 분류, 증거, 사이트 분석 작업.
- **Streams가 맞는 경우**: "같은 이벤트를 여러 시스템이 각자 받아야 할 때" → 예: 새 댓글 이벤트를 분류기, 실시간 알림, 통계가 각각 받는 구조.

### 7.2 RQ와 Celery
| | RQ | Celery |
|---|---|---|
| 설정 | 거의 없음 | 많음 (브로커, 결과 백엔드, 라우팅 등) |
| 학습량 | 반나절 | 며칠 |
| 브로커 | Redis만 | Redis, RabbitMQ 등 |
| 규모 | 하루 수만 건까지 무난 | 대규모 분산 처리 |
| 이 프로젝트 | ✅ 하루 최대 3,000건이면 충분 | 과함 |

### 7.3 나중에 Streams를 추가할 만한 경우
- 법적 후보가 생기면 실시간으로 알림(텔레그램, 슬랙 등)을 보내는 기능
- 새 댓글을 실시간 대시보드에 흘려보내는 기능

이때도 작업 실행은 RQ로 유지하고, **이벤트 전달 부분만 Streams로 추가**한다.

---

## 8. 참고 링크 (공식 문서)

- Pydantic: https://docs.pydantic.dev
- pydantic-settings: https://docs.pydantic.dev/latest/concepts/pydantic_settings/
- SQLAlchemy 2.0: https://docs.sqlalchemy.org/en/20/
- SQLAlchemy asyncio: https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html
- Alembic: https://alembic.sqlalchemy.org
- MinIO: https://min.io/docs/minio/linux/index.html
- boto3 S3: https://boto3.amazonaws.com/v1/documentation/api/latest/reference/services/s3.html
- RQ: https://python-rq.org
- Redis Streams: https://redis.io/docs/latest/develop/data-types/streams/
- httpx: https://www.python-httpx.org
- Playwright (Python): https://playwright.dev/python/
