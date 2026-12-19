# netwatcher-sentinel

댓글·글 감정 모니터링 및 증거 수집 시스템. 설계는 [docs/DESIGN.md](docs/DESIGN.md) (v3), 처음 쓰는 기술 설명은 [docs/TECH_NOTES.md](docs/TECH_NOTES.md).

## 현재 상태: 5단계 (증거 파이프라인·분류 모델 폴백)

| 단계 | 내용 | 상태 |
|---|---|---|
| 1 | DB 스키마, 링크 등록 API, YouTube 수집, Groq 배치 분류, 조회·통계 API, RQ 워커, 스케줄러, Metabase | ✅ |
| 2 | 저장 모드(db/local), JWT 로그인, 사용자별 분리, 분석 1회 1,000건 상한, local 모드 SSE 분석, 법적 검토 API | ✅ |
| 3 | React 프론트: 로그인, 사이트별 대시보드·차트, IndexedDB 저장, 법적 검토 목록·내보내기 | ✅ |
| 4 | 루리웹(게시판 글·글 댓글), DC(갤러리 글) 어댑터, robots.txt 준수·요청 간격·차단 감지 | ✅ (네이버·다음·에펨은 보류) |
| 5 | 고소 증거 파이프라인(캡처·해시·시점 증명·잠금 저장·검토 화면), Claude·Ollama 어댑터, 폴백 체인, 유료 비용 상한, 법적 재검증 | ✅ |
| 6 | parallel 모드, 합의 엔진, 범용 사이트 분석, 골드셋 평가 | 다음 |

지원하는 링크:

| 링크 | 분석 대상 |
|---|---|
| 유튜브 영상 | 댓글(답글 포함), 공식 API |
| 루리웹 글 (`bbs.ruliweb.com/…/board/{게시판}/read/{글}`) | 댓글 (글 페이지에 보이는 첫 댓글 페이지) |
| 루리웹 게시판 (`…/board/{게시판}`) | 최신 글 제목 (옵션: 본문) |
| DC 갤러리 목록 (`gall.dcinside.com/…/board/lists/?id=…`) | 최신 글 제목 (옵션: 본문) |

- 네이버·다음 뉴스, 에펨코리아는 robots.txt 가 자동 수집을 막고 있어 지원하지 않는다 (링크를 넣으면 이유를 알려준다).
- DC 글의 댓글은 DC 가 내부 API 로만 보여줘서 지원하지 않는다.
- HTML 사이트는 요청 전에 robots.txt 를 확인하고, 같은 사이트에 `HTTP_REQUEST_INTERVAL`(기본 1초) 간격을 두며, 차단(403·429·캡차)을 만나면 우회하지 않고 멈춘다.

분류 모델 (`config/classifier.yaml`):
- 기본은 Groq. 한도·장애로 실패하면 `fallback_chain`(기본 Z.ai GLM-Flash) 순서로 넘어가고, 키가 없는 모델은 건너뛴다.
- 법적 플래그가 붙은 건만 `legal_reverify`(기본 Claude Opus 5.5)로 다시 판정한다. `ANTHROPIC_API_KEY` 가 없으면 재검증 없이 사람 검토로 간다.
- 유료 모델(Claude·OpenAI)은 `budget.pricing` 단가표와 `daily_paid_usd`(기본 $1/일) 안에서만 부른다.
- Ollama(로컬 모델)는 구현만 되어 있고 기본 경로에서는 쓰지 않는다.

법적 검토와 증거 (db 모드):
1. 최종 판정에 법적 플래그가 붙은 댓글·글은 법적 검토로 복사된다. 작성자 표기와 본문 스냅샷은 여기에 영구 보관돼서, 원문이 지워지거나 30일 보관 테이블이 비워져도 남는다.
2. 워커가 Playwright 로 해당 페이지를 열어 전체 화면, 해당 댓글 영역, HTML, MHTML 을 확보한다. robots.txt 가 막은 주소는 열지 않는다.
3. 파일마다 SHA-256 해시를 계산하고, RFC 3161 시점 증명 토큰(DigiCert, 해시만 전송)을 받는다. 파일은 MinIO 에 오브젝트 잠금(governance, 5년)으로 저장한다.
4. 프론트의 법적 검토 → 상세 화면에서 검토 상태·메모를 바꾸고, 증거를 열람(몇 분짜리 서명 링크)하거나 직접 찍은 캡처를 올린다. 열람·변경은 모두 감사 로그에 남는다.

시점 증명 검증 (증거 파일 `x.png` 와 상세 화면에서 받은 토큰 `x.tst`):

```bash
openssl ts -verify -data x.png -in x.tst -token_in -CAfile /etc/ssl/cert.pem
```

현재 제한 사항:
- 분류는 single 모드 + 폴백만 (parallel 합의는 6단계).
- local 모드 서버에는 접근 제한이 없다. 이 PC 에서만 띄워 쓸 것 (허용 IP·접근 키는 "언젠가 할 일").
- 증거 자동 확보는 로그인·캡차가 필요한 페이지에서는 실패한다 (직접 올리기로 보완).
- 실제 Groq·Z.ai·Claude 키로는 아직 돌려보지 않았다 (모두 가짜 응답으로 테스트).

## 저장 모드

`.env` 의 `STORAGE_MODE` 로 고른다.

| | `db` | `local` |
|---|---|---|
| 결과 저장 | 서버 PostgreSQL | 브라우저(IndexedDB) |
| 사용자 | JWT 로그인, 사용자별 완전 분리 (같은 링크도 따로 수집) | PC(브라우저)별 |
| 수집 | 링크 등록 후 주기 감시 | [분석] 할 때마다 1회 |
| 필요한 것 | PostgreSQL, Redis, API, 워커, 스케줄러 | Redis(일일 한도 카운터), API |

분석 1회는 최신순 최대 `MAX_ITEMS_PER_ANALYSIS`(기본 1000)건. 게시판 링크는 기본 제목만 보고, 본문까지 보려면 `BOARD_INCLUDE_BODY=true`.

## 빠른 시작: db 모드

```bash
cp .env.example .env          # 키 입력: GROQ_API_KEY, YOUTUBE_API_KEY, AUTHOR_HMAC_SECRET, JWT_SECRET (선택: ZAI_API_KEY, ANTHROPIC_API_KEY)
```

```bash
docker compose up -d postgres redis minio
```

```bash
uv sync && uv run alembic upgrade head
```

증거 캡처용 브라우저 (처음 한 번):

```bash
uv run playwright install chromium
```

MinIO 는 2025년 10월부터 Docker Hub 무료 이미지를 내지 않아서, 같은 MinIO 를 다시 빌드한 Chainguard 이미지(`cgr.dev/chainguard/minio`)를 쓴다. 콘솔은 http://localhost:9011 (계정은 `.env` 의 `S3_ACCESS_KEY`/`S3_SECRET_KEY`). 증거 버킷은 처음 저장할 때 오브젝트 잠금을 켠 채로 만들어진다.

프로세스 3개를 각각 띄운다 (터미널 3개):

```bash
uv run uvicorn app.main:app --port 8010
```

```bash
uv run python -m workers.run_worker evidence collect classify
```

```bash
uv run python -m workers.scheduler
```

가입·로그인 후 링크를 등록하면 바로 수집된다 (첫 가입자는 admin). 이후 10분 간격이고, 게시글이 오래될수록 간격이 늘어나며 60일이 지나면 중단된다.

```bash
curl -X POST localhost:8010/api/v1/auth/signup -H 'Content-Type: application/json' -d '{"username":"me","password":"비밀번호8자이상"}'
```

```bash
curl -X POST localhost:8010/api/v1/auth/login -H 'Content-Type: application/json' -d '{"username":"me","password":"비밀번호8자이상"}'
```

```bash
curl -X POST localhost:8010/api/v1/targets -H 'Authorization: Bearer 액세스토큰' -H 'Content-Type: application/json' -d '{"url": "https://youtu.be/영상ID"}'
```

## 빠른 시작: local 모드

`.env` 에서 `STORAGE_MODE=local` 로 바꾸고 Redis 와 API 만 띄운다 (워커·스케줄러는 실행을 거부한다).

```bash
docker compose up -d redis
```

```bash
uv run uvicorn app.main:app --port 8010
```

```bash
curl -N -X POST localhost:8010/api/v1/analyze/stream -H 'Content-Type: application/json' -d '{"url": "https://youtu.be/영상ID"}'
```

이벤트 순서: `progress`(수집) → `meta` → `items`·`progress`(분류, 배치마다) → `done`(요약) 또는 `error`. 작성자 표기는 법적 플래그가 붙은 항목에만 들어 있다.

## 프론트 (web/)

백엔드를 띄운 상태에서 실행한다. 브라우저로 http://localhost:5173 을 연다.

```bash
cd web && npm install
```

```bash
cd web && VITE_API_TARGET=http://localhost:8010 npm run dev
```

화면: 로그인(db 모드만) → 링크 입력과 사이트 목록 → 사이트 대시보드(숫자 요약, 감정 비율, 날짜별 감정, 세부 감정, local 모드는 분석할 때마다의 부정 비율 추이, 법적 검토, 댓글·글 목록) → 법적 검토 전체 목록(CSV·JSON 내보내기). 모든 차트에 "표로 보기"가 있고, 어두운 화면 설정을 따른다.

API 키 없이 db 모드 화면을 보려면 데모 데이터를 넣는다 (계정 정보는 스크립트 안에 있다. 지우기는 `--reset`):

```bash
uv run python -m scripts.seed_demo
```

## API

API 문서: http://localhost:8010/docs (모드에 따라 보이는 API 가 다르다)

| 엔드포인트 | 모드 | 설명 |
|---|---|---|
| `GET /api/v1/config` | 공통 | 저장 모드, 로그인 필요 여부, 분석 상한 |
| `POST /api/v1/auth/signup`, `/login`, `/refresh`, `/logout`, `GET /auth/me` | db | 가입, 로그인(액세스 토큰 + httpOnly 갱신 쿠키), 갱신, 로그아웃, 내 정보 |
| `POST /api/v1/targets`, `GET /targets`, `PATCH /targets/{id}`, `POST /targets/{id}/poll` | db | 내 링크 등록·목록·변경·즉시 수집 |
| `GET /api/v1/posts`, `GET /posts/{id}/comments` | db | 게시글별 감정 요약, 댓글·글과 판정 (작성자 미반환) |
| `GET /api/v1/stats/sentiment?from&to&target&post` | db | 감정 분포, 세부 감정, 강도, 법적 플래그, 일별 추이 |
| `GET /api/v1/legal/flagged?target` | db | 법적 검토 (법적 플래그 항목, 작성자 표기·사유·검토 상태·증거 상태 포함) |
| `GET /api/v1/legal/candidates/{id}`, `PATCH /legal/candidates/{id}` | db | 후보 상세(증거 파일 목록), 검토 상태·메모 변경 |
| `POST /api/v1/legal/candidates/{id}/capture` | db | 증거 다시 확보 |
| `POST /api/v1/legal/candidates/{id}/files` | db | 직접 확보한 파일 올리기 (PNG·JPG·WEBP·PDF·HTML·MHTML·MP4, 30MB) |
| `POST /api/v1/legal/files/{id}/link?part=file\|tsr` | db | 증거 파일·시점 증명 토큰의 짧은 열람 링크 (감사 로그 기록) |
| `POST /api/v1/analyze/stream` | local | 링크 1개 분석, SSE 전송, 서버 무저장 |

db 모드 API 는 모두 로그인이 필요하고 자기 데이터만 돌려준다. 남의 데이터는 404 로 보인다.

## Metabase (db 모드, 관리자용)

```bash
docker compose up -d metabase
```

1. http://localhost:3001 에서 관리자 계정 생성
2. 데이터베이스 추가: PostgreSQL, 호스트 `postgres`, 포트 `5432`, DB `sentinel`, 사용자 `dashboard_ro`, 비밀번호는 `.env` 의 `DASHBOARD_RO_PASSWORD`
3. `mv_daily_sentiment` 뷰로 질문 만들기 (이 계정은 집계 뷰만 읽을 수 있고 댓글 원문·작성자 테이블은 읽을 수 없다)

집계 뷰는 스케줄러가 10분마다 갱신한다. 전체 사용자 합계이므로 사용자별 화면은 React 프론트에서 본다.

## 설정

- `.env`: 저장 모드, 분석 상한, 키와 접속 정보 (커밋 금지)
- `config/classifier.yaml`: 모델(`공급자:모델`), 폴백 체인, 법적 재검증 모델, 배치 크기, 공급자 주소, 일일 호출 상한, 유료 단가표·하루 비용 상한
- `prompts/v3/`: 분류 프롬프트 (댓글 또는 글 제목). 버전이 결과의 `prompt_version` 에 기록된다

## 테스트

```bash
uv run pytest -q
```

DB·Redis 가 필요한 테스트는 `docker compose up -d postgres redis` 상태에서 (MinIO 는 필요 없음, 증거 테스트는 임시 폴더 저장소) 테스트 전용 DB(`sentinel_test`)를 쓴다. 연결이 안 되면 해당 테스트는 건너뛴다. YouTube·LLM·시점 증명·페이지 캡처는 가짜 응답(시점 증명 해석은 실제 TSA 응답 1개를 테스트 자료로 씀), local 모드 한도 카운터는 fakeredis 로 대체하므로 키 없이 돌아간다.

```bash
uv run ruff check . && uv run ruff format --check .
```

```bash
cd web && npm test && npm run lint && npm run build
```

## 구조

```
app/          API, 설정, 인증(security.py), DB 모델, 서비스 (수집 저장·분류 저장·예산·조회·local 분석·법적 검토·증거 evidence/)
collectors/   어댑터 (youtube.py, ruliweb.py, dcinside.py), robots.txt·요청 간격·차단 감지 (http.py, robots.py), URL 판별 (registry.py)
classifiers/  OpenAI 호환·Claude·Ollama 분류기, 폴백 체인·예산 관문(chain.py), 배치 처리, 설정 로더, 프롬프트
workers/      RQ 작업 (evidence, collect, classify), 스케줄러, 워커 실행 (db 모드 전용)
prompts/      분류 프롬프트 (v2, v3)
config/       classifier.yaml
migrations/   Alembic (0001 초기 스키마, 0002 저장 모드·소유자, 0003 증거 파이프라인)
docker/       Postgres 초기화 (대시보드 계정, 테스트 DB)
scripts/      데모 데이터 (seed_demo.py, --reset 은 데모 증거 파일도 지운다)
web/          React 프론트 (Vite, TypeScript, TanStack Query, Dexie, Recharts)
```
