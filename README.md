# netwatcher-sentinel

링크 하나로 댓글과 게시글의 감정을 분석하고, 법적 문제가 될 수 있는 심한 표현을 찾아 증거로 보존하는 시스템입니다.

게시글 목록 링크는 게시글을, 글 하나의 링크는 그 댓글을 읽어 AI 로 분류하고, 결과를 차트와 목록으로 보여 줍니다.

## 주요 기능

- **링크 분석**: 링크가 게시글 목록인지 글 하나인지 구별해 최신순 최대 1,000건을 분석
- **붙여넣기 분석**: 링크로 읽을 수 없는 사이트는 복사한 글을 붙여넣어 분석
- **감정 분류**: 긍정·중립·부정, 세부 감정, 강도(1~3), 법적 플래그(모욕, 협박 등)
- **대시보드**: 감정 비율, 날짜별 감정, 세부 감정, 글 목록. 모든 차트는 표로도 볼 수 있음
- **법적 검토**: 심한 표현만 모아 보고 CSV·JSON 으로 내보내기
- **증거 보존**: 화면 캡처, SHA-256 해시, RFC 3161 시점 증명, 잠금 저장
- **AI 비교**: 같은 글을 다른 AI 로 다시 판정해 속도와 판정 차이를 비교

## 사용 기술

| 구분 | 기술 |
|---|---|
| 백엔드 | Python 3.12, FastAPI, SQLAlchemy(async), Alembic, Pydantic |
| 비동기 작업 | Redis, RQ, APScheduler |
| 저장소 | PostgreSQL 16, MinIO(S3 호환, 오브젝트 잠금), IndexedDB |
| 수집 | YouTube Data API, httpx, selectolax, Playwright |
| AI | Groq, Z.ai, OpenRouter, OpenAI, Claude, Ollama |
| 프론트 | React 19, TypeScript, Vite, TanStack Query, Dexie, Recharts |
| 인증·보안 | JWT, argon2, Fernet |
| 테스트·검사 | pytest, Vitest, Ruff, Oxlint |

## 구조

```mermaid
flowchart LR
    U[React 프론트] --> A[FastAPI]
    A --> C[collectors<br/>사이트별 수집]
    A --> L[classifiers<br/>AI 분류]
    L --> M[(클라우드 AI / Ollama)]
    A --> R[(Redis)]
    A -. db 모드 .-> P[(PostgreSQL)]
    R -. db 모드 .-> W[RQ 워커]
    W --> L
    W --> P
    W --> S[(MinIO<br/>증거 파일)]
    U -. local 모드 .-> I[(IndexedDB)]
```

### 저장 모드

`local` 과 `db` 는 **분석 결과를 어디에 저장할지** 정하는 설정입니다. 서버를 어디에서 실행하는지와는 관계가 없으며, 두 모드 모두 내 PC 와 원격 서버에서 실행할 수 있습니다.

- `local`: 서버는 분석만 하고 결과를 저장하지 않습니다. 결과는 사용자의 브라우저에 저장되므로 다른 브라우저에서는 보이지 않습니다.
- `db`: 결과를 서버의 PostgreSQL 에 저장합니다. 로그인하면 어느 기기에서나 자기 결과를 볼 수 있습니다.

`.env` 의 `STORAGE_MODE` 로 고르고, 모드에 따라 쓸 수 있는 기능이 다릅니다.

| | `local` | `db` |
|---|---|---|
| 결과 저장 | 브라우저(IndexedDB) | 서버(PostgreSQL) |
| 사용자 | 브라우저별 | JWT 로그인, 사용자별 분리 |
| 글을 넣는 방법 | 링크, 붙여넣기 | 직접 붙여넣기 |
| 필요한 것 | API, Redis | API, Redis, PostgreSQL, MinIO, 워커, 스케줄러 |
| 전용 기능 | AI 비교 | 증거 보존, 여러 AI 의 합의, 사람 검토, 모델 품질 측정 |

### 폴더

```
app/          API, 설정, 인증, DB 모델, 서비스
collectors/   사이트별 수집기, robots.txt 해석, 요청 간격, 차단 감지
classifiers/  AI 공급자별 분류기, 폴백 체인, 예산 관리, 배치 처리
consensus/    여러 AI 의 판정을 합치는 규칙
workers/      RQ 작업과 스케줄러 (db 모드)
prompts/      분류 프롬프트 (버전별)
config/       분류 모델 설정
migrations/   Alembic 마이그레이션
docker/       PostgreSQL 초기화
scripts/      데모 데이터
tests/        백엔드 테스트
web/          React 프론트
```

## 핵심 기술

### 사이트별 수집

| 사이트 | 방법 | 비고 |
|---|---|---|
| 유튜브 영상 | 공식 API | `YOUTUBE_API_KEY` 필요 |
| 루리웹 게시판·글 | HTML 해석 | 댓글은 첫 쪽만 |
| DC 갤러리 목록·글 | HTML 해석, 댓글은 헤드리스 브라우저(최대 10쪽) | 이용약관 제16조가 동의 없는 크롤링을 금지 |
| 네이버·다음 뉴스, 에펨코리아 | 붙여넣기 | robots.txt 가 자동 접속을 금지 |
| 그 밖의 사이트 | 붙여넣기 | |

- HTML 을 읽는 사이트는 요청 전에 robots.txt 를 확인하고, 같은 사이트에는 일정한 간격을 두고 요청합니다.
- 403·429·캡차를 만나면 우회하지 않고 멈춥니다. 브라우저로 위장하거나 사이트 내부 API 를 직접 호출하지 않습니다.
- 링크로 읽지 못하면 이유를 종류별로 알려 줍니다. 붙여넣기를 쓸 때 서버는 그 사이트에 접속하지 않습니다.
- 수집 대상 사이트의 이용약관과 관련 법률을 지키는 책임은 사용자에게 있습니다.

### AI 분류와 폴백

- 글을 25개씩 묶어 한 번에 판정합니다. 외부 AI 에는 개인정보를 가린 본문만 보내고 작성자는 보내지 않습니다.
- 기본 AI 가 한도나 장애로 실패하면 다음 AI 로 넘어갑니다. 기본 순서는 Groq → Z.ai → Ollama 이고, 키가 없는 AI 는 건너뜁니다.
- 요청이 너무 크면 다음 AI 로 보내고, 보낼 AI 가 없으면 묶음을 반으로 나눕니다.
- 무료 AI 는 하루 호출 수, 유료 AI 는 하루 비용으로 사용량을 제한합니다.
- AI 하나만 쓰도록 정하면 다른 AI 로 넘어가지 않고, 분당 한도에 걸리면 기다렸다가 이어서 판정합니다.

### 합의와 사람 검토 (db 모드)

- 확신이 낮거나 법적 플래그가 붙은 글은 여러 AI 에 다시 물어 판정을 합칩니다.
- 긍정·부정이나 법적 플래그가 엇갈리면 사람 검토로 보냅니다. 사람이 정한 판정은 AI 가 덮어쓰지 않습니다.
- 정답을 붙인 문장으로 모델별 정확도를 측정합니다.

### 백그라운드 분석 (local 모드)

- 분석은 서버가 백그라운드에서 처리하므로 새로고침하거나 창을 닫아도 계속됩니다.
- 결과는 서버 메모리에만 두고, 브라우저가 IndexedDB 에 저장하면 바로 지웁니다. 가져가지 않은 결과는 24시간 뒤에 지우며, 서버를 끄면 사라집니다.
- 작업 번호를 가진 브라우저만 결과를 볼 수 있고, IP 하나에 분석 하나만 실행합니다.
- 작업을 메모리에 두므로 API 서버는 프로세스 하나로 실행해야 합니다.

### 증거 보존 (db 모드)

1. 법적 플래그가 붙은 글의 본문과 작성자 표기를 따로 복사해 둡니다.
2. Playwright 로 전체 화면, 댓글 영역, HTML, MHTML 을 확보합니다.
3. 파일마다 SHA-256 해시를 계산하고, 해시만 시점 증명 서버(RFC 3161)로 보내 그 시각에 파일이 있었다는 토큰을 받습니다.
4. MinIO 에 오브젝트 잠금으로 저장해 보관 기간(기본 5년) 동안 일반 삭제를 막습니다.
5. 파일은 짧은 시간만 유효한 서명 링크로 열고, 열람과 변경은 감사 로그에 남깁니다.

받은 토큰은 OpenSSL 로 검증할 수 있습니다.

```bash
openssl ts -verify -data evidence.png -in evidence.tst -token_in -CAfile /etc/ssl/cert.pem
```

## 실행 방법

### 준비물

- Python 3.12 이상, [uv](https://docs.astral.sh/uv/)
- Node.js 22, npm
- Docker, Docker Compose
- AI 공급자 키 하나 이상 또는 Ollama 서버. 유튜브를 분석하려면 YouTube Data API 키

### 공통 설정

```bash
cp .env.example .env
```

```bash
uv sync
```

DC 댓글 분석과 증거 캡처에는 Chromium 이 필요합니다.

```bash
uv run playwright install chromium
```

`.env` 에서 `GROQ_API_KEY` 같은 AI 키를 넣고, `JWT_SECRET` 과 `AUTHOR_HMAC_SECRET` 을 각각 무작위 값으로 바꿉니다.

```bash
openssl rand -hex 32
```

### local 모드

`.env` 에서 `STORAGE_MODE=local` 로 바꾼 뒤 Redis 와 API 를 실행합니다.

```bash
docker compose up -d redis
```

```bash
uv run uvicorn app.main:app --port 8010
```

local 모드의 분석 API 에는 로그인이 없으므로 외부에 공개하지 않는 환경에서 사용합니다.

### db 모드

`.env` 에서 `STORAGE_MODE=db` 로 두고 저장소를 실행한 뒤 테이블을 만듭니다.

```bash
docker compose up -d postgres redis minio
```

```bash
uv run alembic upgrade head
```

API, 워커, 스케줄러를 각각 다른 터미널에서 실행합니다.

```bash
uv run uvicorn app.main:app --port 8010
```

```bash
uv run python -m workers.run_worker evidence classify
```

```bash
uv run python -m workers.scheduler
```

처음 가입한 사용자가 관리자 역할을 갖습니다. 컨테이너로 실행한 워커는 증거 캡처를 지원하지 않으므로 워커는 호스트에서 실행합니다.

### 프론트

```bash
cd web && npm install
```

```bash
cd web && VITE_API_TARGET=http://localhost:8010 npm run dev
```

브라우저에서 http://localhost:5173 을 엽니다.

## 설정

### 환경 변수 (`.env`)

| 이름 | 기본값 | 설명 |
|---|---|---|
| `STORAGE_MODE` | `db` | 결과를 저장하는 곳. `db` 는 서버, `local` 은 브라우저 |
| `MAX_ITEMS_PER_ANALYSIS` | `1000` | 분석 1회 최대 건수 |
| `BOARD_INCLUDE_BODY` | `false` | 게시글 목록을 분석할 때 본문도 읽을지 여부 |
| `HTTP_REQUEST_INTERVAL` | `1.0` | 같은 사이트에 요청하는 간격(초) |
| `YOUTUBE_API_KEY` | | YouTube Data API v3 키 |
| `GROQ_API_KEY`, `ZAI_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | | AI 공급자 키. 쓸 것만 입력 |
| `OLLAMA_BASE_URL`, `OLLAMA_API_KEY` | | Ollama 서버 주소와 키 |
| `LOCAL_AI_MODEL` | `qwen3:4b-instruct` | 사용할 Ollama 모델 |
| `JWT_SECRET` | | 토큰 서명과 저장한 키의 암호화에 쓰는 값. 32자 이상 |
| `AUTHOR_HMAC_SECRET` | | 작성자 식별값 해시에 쓰는 값 |
| `ADMIN_PASSWORD` | | 관리자 설정 페이지 암호. 비우면 사용 안 함 |
| `ADMIN_ALLOWED_IPS` | `127.0.0.1,::1` | 관리자 설정 페이지를 열 수 있는 IP |
| `EVIDENCE_RETENTION_DAYS` | `1825` | 증거 파일 잠금 기간(일) |
| `TSA_URL` | DigiCert | 시점 증명 서버. 비우면 사용 안 함 |

나머지 항목은 `.env.example` 에 있습니다. `.env` 는 커밋하지 않습니다.

### 분류 모델 (`config/classifier.yaml`)

| 항목 | 설명 |
|---|---|
| `classifier.single.model` | 기본 AI (`공급자:모델`) |
| `classifier.fallback_chain` | 실패했을 때 넘어갈 순서 |
| `classifier.parallel.models` | 합의에 참여할 AI |
| `classifier.promote` | 합의로 보내는 조건 |
| `classifier.legal_reverify` | 법적 플래그를 다시 확인할 AI |
| `classifier.batch_size` | 한 번에 판정할 글 수 |
| `budget.daily_calls` | 공급자별 하루 호출 상한 |
| `budget.daily_paid_usd` | 유료 AI 하루 비용 상한(달러) |

Ollama 만 사용하려면 `.env` 에 `CLASSIFIER_CONFIG=config/classifier.ollama.yaml` 을 넣습니다.

## 테스트

DB 와 Redis 가 필요한 테스트는 테스트 전용 DB 를 사용하며, 연결되지 않으면 건너뜁니다. 외부 API 는 가짜 응답으로 대체하므로 키가 필요 없습니다.

```bash
docker compose up -d postgres redis
```

```bash
uv run pytest -q
```

```bash
uv run ruff check . && uv run ruff format --check .
```

```bash
cd web && npm test && npm run lint && npm run build
```
