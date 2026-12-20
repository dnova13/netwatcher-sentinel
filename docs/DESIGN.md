# netwatcher-sentinel — 댓글·글 감정 모니터링 및 증거 수집 시스템 설계서 v3

> 용도: 구현의 기준 문서. 1~2장은 기획, 3장 이후는 기술 설계.
> 작성일: 2026-12-18 / 수정일: 2026-12-19 / 상태: v3 (저장 모드·로그인·분석 단위 반영, 4단계 수집 범위 조사, 5·6단계 구현 메모 반영, 미결정 사항은 17장)

---

## 0. 변경 이력

| 버전 | 날짜 | 내용 |
|---|---|---|
| v1 | 2026-12-18 | 초안 |
| v2 | 2026-12-18 | 수집 대상 확정(블라인드 제외), 무료 클라우드 API 중심 모델 풀, 배치 분류, 작성자 원본 처리·HMAC·본문 스냅샷, 테이블 추가, 구현 순서 조정 |
| v3 | 2026-12-19 | 저장 모드 2가지(db/local), JWT 로그인과 사용자별 완전 분리, 분석 단위 재정의(댓글/게시판 글), 분석 1회 최대 1,000건, React 화면 앞당김, local 모드 법적 검토 목록, 구현 순서 재조정 |
| v3 보완 | 2026-12-19 | 6단계 구현 반영: 직접 붙여넣기(9.5), 합의 흐름과 무료 모델 교체, 정답 세트 테이블 |
| v3 보완 | 2026-12-19 | 관리자 페이지(12.1): 로컬 AI 선택, 클라우드 키 암호화 저장, 순서, 유료 비용 한도. `app_settings` 테이블 |
| v3 보완 | 2026-12-20 | 링크를 기본으로, 링크로 안 되면 상세한 이유와 붙여넣기 안내(5.5), local 모드 붙여넣기(9.6), DC 글 댓글 |

---

## 1. 목적과 범위

### 1.1 목적
- 유튜브, 네이버 뉴스, 다음 뉴스, 커뮤니티(DC, 루리웹, 에펨코리아) 댓글과 게시판 글의 감정(긍정/부정 + 세부 감정)을 측정하고 추이를 분석한다.
- 분석 결과는 사용자별 화면에서 사이트별 차트와 목록으로 보여준다.
- 도를 넘는 댓글(모욕, 명예훼손 의심, 협박 등)을 선별해 고소 검토용 증거로 보존한다.
- 링크로 읽을 수 없는 사이트는 사용자가 복사해 붙여넣은 글을 분석한다.

### 1.2 수집 대상

사용자가 링크를 넣고 누를 때 한 번만 읽는다. 링크로 읽을 수 없는 사이트는 이유를 보여주고 붙여넣기(5.5, 9.5, 9.6)로 분석한다.

| 구분 | 대상 | 방식 |
|---|---|---|
| 동영상 | YouTube | 공식 Data API v3 |
| 뉴스 | 네이버 뉴스, 다음 뉴스 | **붙여넣기** (robots.txt 가 자동 접속을 금지, 5.3) |
| 커뮤니티 | 루리웹 | HTML 어댑터 (게시판 글, 글 댓글) |
| 커뮤니티 | DC인사이드 | 갤러리 글은 HTML 어댑터, 글 댓글은 헤드리스 브라우저로 화면을 읽음. 이용약관 제16조가 동의 없는 크롤링을 금지하지만 사용자가 알고 쓰기로 함(2026-12-20) |
| 커뮤니티 | 에펨코리아 | **붙여넣기** (robots.txt 가 자동 접속을 금지) |
| 기타 | 그 밖의 사이트 | 붙여넣기 |

### 1.3 분석 단위 (v3)

| 입력 링크 | 분석 대상 | 상한 |
|---|---|---|
| 유튜브 영상 | 그 영상의 댓글(답글 포함) | 최신 1,000개 |
| 커뮤니티 게시글, 뉴스 기사 | 그 글의 댓글 | 최신 1,000개 |
| 게시판 (예: DC 갤러리 목록) | 게시판의 글. 기본은 **제목만**, 댓글은 보지 않음 | 최신 1,000개 |

- 상한은 `.env`의 `MAX_ITEMS_PER_ANALYSIS`(기본 1000), 게시판 글 본문 포함 여부는 `BOARD_INCLUDE_BODY`(기본 false)로 제어한다. 본문이 길면 수집·분류가 그만큼 느려지기 때문이다.
- 상한에 걸려 끝까지 읽지 못한 수집은 삭제 감지에 쓰지 않는다.

### 1.4 저장 모드 (v3)

`.env`의 `STORAGE_MODE`로 정한다.

| | `db` | `local` |
|---|---|---|
| 결과 저장 | 서버 PostgreSQL | 사용자 브라우저(IndexedDB) |
| 사용자 구분 | JWT 로그인 계정별, **완전 분리**(같은 링크라도 사용자마다 따로 수집, 공유 안 함) | 브라우저(PC)별 |
| 글을 넣는 방법 | 직접 붙여넣기(9.5) | 링크 또는 붙여넣기. [분석]을 누를 때마다 1회, 결과는 스냅샷으로 쌓임 |
| 법적 검토 | 목록 + 증거 보존(캡처, 해시, 시점 증명, 변조 방지 저장) | 목록만 (원문, 닉네임, 링크, 수집 시각, 사유를 브라우저에 저장하고 내보내기) |
| Metabase | 관리자용으로 사용 가능 | 사용 안 함 |

### 1.5 규모 기준
- 하루 신규 댓글: 평균 500건, 보통 1,000건, 최대 3,000건.
- 이 규모를 기준으로 큐, 배치 크기, API 한도를 산정한다 (7.6).

### 1.6 비목표
- 작성자 신원 추적(실명, 거주지 특정), 아이디별 타 커뮤니티 활동 이력 조합
- 법적 판단의 자동 확정 (모델 판정은 항상 "후보")
- 로그인이 필요한 영역, 캡차, 약관·차단 정책을 우회하는 수집

---

## 2. 핵심 원칙

1. **두 트랙 분리**
   - 트랙 A(감정 집계): 작성자는 HMAC 키만 저장. 원본 표기는 별도 테이블에 30일만 보관.
   - 트랙 B(법적 후보): 화면에 보인 아이디/닉네임, 플랫폼 작성자 ID, 출처, 본문 스냅샷을 증거로 보존.
2. 신원 특정은 하지 않는다. 고소 시 닉네임, ID, URL로 특정하고 신원 확인은 수사기관이 한다.
3. 모델 판정은 사람과 변호사가 확정하기 전까지 "후보"다.
4. **클라우드 모델로 보내는 payload에는 익명화된 본문과 최소 맥락만 넣는다.** 아이디, 닉네임, URL, 댓글 ID는 넣지 않는다. 무료 API와 해외(중국 포함) 서버 API도 같은 조건이다.
5. 사이트 구조 분석을 외부 모델에 맡길 때는 닉네임, IP, 본문 텍스트를 가린 **HTML 구조만** 보낸다.
6. 모든 판정에는 공급자, 모델, 버전, 프롬프트 버전, 실행 모드를 기록해 재현 가능하게 한다.
7. **local 모드에서 서버는 저장하지 않는다.** 분석은 서버가 뒤에서 돌리고, 결과는 브라우저가 받아 갈 때까지만 메모리에 둔다(끝난 뒤 최대 24시간). 파일이나 DB 에는 쓰지 않는다. 보관은 브라우저가 한다. 작성자 표기는 법적 플래그가 붙은 항목만 내려준다.
8. db 모드에서 사용자는 자기 데이터만 볼 수 있다. 모든 조회는 소유자 검사를 거친다.

---

## 3. 시스템 아키텍처

```
[링크] → [Collector: youtube, dc, ruliweb] ─┐
[붙여넣기] ─────────────────────────────────┤   (db 모드는 지금 붙여넣기만)
                                  ↓
                        raw 저장 (Postgres)
                                  ↓ 신규·수정 댓글 이벤트
                            [Redis Queue (RQ)]
                                  ↓
            [Classifier Worker] ── Groq / OpenRouter / Z.ai / OpenAI / Claude / Ollama
                                  ↓
                          [Consensus Engine]
                                  ↓
          classification_final ── legal_flag? ──→ [Evidence Worker]
                                                     (Playwright → MinIO)

[FastAPI] ←→ Postgres / MinIO ←→ [Metabase (대시보드)] / [React (검토·설정 UI)]
```

### 3.1 모드별 흐름 (v3)

**db 모드**: 위 구조 + 로그인 + 사용자별 데이터
```
로그인 → 직접 붙여넣기 → 분류(RQ) → PostgreSQL → React 대시보드
```

**local 모드**: 서버는 저장하지 않고, 요청할 때만 분석 (워커·PostgreSQL 불필요)
```
React [분석] → POST /analyze/jobs → 작업 번호 → 서버가 뒤에서 수집·분류 (결과는 메모리)
→ 브라우저가 1초마다 물어봄 → 끝나면 IndexedDB 저장, 서버에서 삭제 → 대시보드
```

### 3.2 워커

- 워커 종류: `classify`, `evidence`(우선순위 큐). db 모드에서만 쓴다.
- Playwright를 쓰는 워커(`evidence`)는 동시 실행 2~3개로 제한한다.

---

## 4. 기술 스택

| 영역 | 선택 | 이유 |
|---|---|---|
| 언어 | Python 3.12 | 크롤링·LLM 생태계 |
| 패키지 관리 | uv | 빠른 설치, 잠금 파일 |
| API | FastAPI + Pydantic v2 | 비동기, 스키마 검증 |
| 설정 | pydantic-settings + YAML | 환경변수와 파일 설정 통합 |
| DB | PostgreSQL 16 | jsonb, 배열, materialized view |
| ORM/마이그레이션 | SQLAlchemy 2.0 (async) + Alembic | 마이그레이션 이력 관리 |
| 큐 | Redis + RQ | 규모상 충분, 단순함, 재시도 지원 |
| 예약 작업 | APScheduler (별도 프로세스) | 실패한 분류·증거 재시도, 집계 뷰 갱신, 만료 데이터 정리 |
| HTTP 수집 | httpx (async) | API형 엔드포인트 |
| 브라우저 | Playwright (Chromium, headless) | 렌더링, 네트워크 감청, 캡처 |
| HTML 파싱 | selectolax | 빠른 CSS 선택자 파싱 |
| 재시도 | tenacity | 지수 백오프 |
| LLM (OpenAI 호환) | openai SDK | Groq, OpenRouter, Z.ai, OpenAI를 base_url만 바꿔 공용 사용 |
| LLM (Claude) | anthropic SDK | 구조화 출력(`output_config.format` JSON 스키마), 거부 시 서버 폴백(`fallbacks: "default"`) |
| LLM (로컬) | Ollama (httpx 직접 호출) | `format`으로 JSON 스키마 강제 |
| 증거 저장 | MinIO (S3 호환) + boto3 | 오브젝트 잠금(WORM), 버전관리. 이미지는 Chainguard 재빌드판 (MinIO 가 2025-10 부터 Docker Hub 무료 이미지 중단) |
| 타임스탬프 | asn1crypto + httpx | RFC 3161 요청·응답 직접 처리 (기본 TSA: DigiCert, 해시만 전송) |
| 로그 | structlog (JSON) | 구조화 로그 |
| 대시보드 | Metabase | 빠른 시작 |
| 검토 UI | React + Vite + TypeScript + TanStack Table/Query | 직접 제어 |
| 인증 (v3) | PyJWT + argon2-cffi | 액세스 토큰(짧게) + httpOnly 쿠키 갱신 토큰, 비밀번호 argon2 해시 |
| 진행 상황 (v3) | 작업 번호로 1초마다 조회 | local 모드. 새로고침이나 연결 끊김 뒤에도 같은 방법으로 이어진다 |
| 브라우저 저장 (v3) | IndexedDB (Dexie.js) | localStorage(약 5MB)보다 용량이 커서 1,000건 분석을 여러 번 쌓을 수 있음 |
| 차트 (v3) | Recharts | 감정 비율, 일별 추이, 세부 감정 분포 |
| 테스트 | pytest, pytest-asyncio, respx | httpx 모킹, 픽스처 기반 |
| 품질 | ruff, mypy | 린트, 타입 검사 |
| 실행 환경 | Docker Compose | postgres, redis, minio, metabase, api, workers |

---

## 5. 수집 모듈

### 5.1 어댑터 인터페이스
```python
class Adapter(Protocol):
    name: str
    def match(self, url: str) -> bool: ...                     # 이 어댑터가 처리할 URL인지
    def normalize_url(self, url: str) -> str: ...              # 모바일/PC 통일, 추적 파라미터 제거
    async def fetch_post(self, url: str) -> PostRaw: ...
    async def fetch_comments(self, post: PostRaw) -> AsyncIterator[CommentRaw]: ...
    async def check_exists(self, comment_ref: CommentRef) -> bool: ...   # 삭제 감지
    async def list_posts(self, board: BoardRef, since) -> AsyncIterator[PostRaw]: ...  # 게시판 단위 (6단계)
```

- v3: 어댑터는 링크 종류에 따라 두 가지 결과를 낸다. 수집 결과의 각 항목은 `kind = comment | post`를 가진다.
  - 댓글 수집: 영상·게시글·뉴스 링크 → 그 글의 댓글 (`kind=comment`)
  - 게시판 수집: 게시판 링크 → 글 목록 (`kind=post`, 기본은 제목만)
- 모든 수집은 `limit`(기본 1,000)을 받아 최신순으로 그만큼만 가져온다.

### 5.2 URL 처리 흐름
```
링크 입력 (POST /analyze/jobs)
  → 전용 어댑터가 있으면: robots.txt 확인 → 한 번 읽기 → 분류
  → 없거나 막혔으면: 이유를 돌려주고 붙여넣기 안내 (5.5)
```

### 5.3 플랫폼별 방식과 주의점
- **YouTube**: Data API v3 `commentThreads.list`, `comments.list`. 일 10,000 units 쿼터를 `budget_counters`로 관리. 작성자는 `authorChannelId`를 플랫폼 작성자 ID로 저장.
**4단계 조사 결과 (2026-12-19)**: 일반 방문자가 보는 페이지(HTML)를 이 프로그램 이름의 User-Agent 로 읽고, robots.txt 를 지키는 범위만 구현했다. 사이트 내부 API 를 SDK 헤더·토큰으로 흉내 내는 방식, 브라우저로 위장하는 방식은 쓰지 않는다.

| 사이트 | robots.txt (일반 수집기) | 댓글 위치 | 결정 |
|---|---|---|---|
| 네이버 뉴스 | `n.news.naver.com`, `apis.naver.com` 모두 `Disallow: /` | commentBox JSON API | 보류 |
| 다음 뉴스 | `v.daum.net`, `news.daum.net` `Disallow: /` | 익명 토큰 + 내부 API | 보류 |
| 에펨코리아 | `Disallow: /` | - | 보류 |
| DC인사이드 | 허용, 일부 갤러리만 금지 | 스크립트가 실행돼야 나옴 | 갤러리 목록(HTML) + 글 댓글(헤드리스 브라우저로 화면의 쪽 번호를 눌러 읽음, 최대 10쪽) |
| 루리웹 | 허용, 일부 검색·정렬 파라미터만 금지 | 글 페이지 HTML (첫 댓글 페이지) | 게시판 글 + 글 댓글 구현 |

- **공통 HTTP 계층** (`collectors/http.py`): 요청 전 robots.txt 확인(`*`·`$` 와일드카드, 가장 긴 규칙 우선, 6시간 캐시, 서버 오류면 전부 금지로 간주), 사이트별 최소 간격 `HTTP_REQUEST_INTERVAL`(기본 1초, Crawl-delay 가 더 길면 그것), 403·429·작은 캡차 화면은 **우회하지 않고 멈춤**. robots.txt 를 읽지 못한 경우(연결 실패, 5xx)도 접속하지 않지만, 금지와 구분해서 알린다.
- **DC인사이드**: 갤러리 목록(일반·마이너·미니) 행의 `data-no`, 제목, `data-nick`/`data-uid`(고닉 ID)/`data-ip`(유동 IP 앞자리, 화면 표기 그대로), 작성 시각(`title`). 공지·설문·광고 행 제외, 페이지당 50개. 글 댓글은 이모티콘만 있는 댓글·삭제된 댓글·광고를 뺀다.
- **루리웹**: 글 페이지의 `tr.comment_element`(베스트 중복 제외, 답글은 바로 앞 원댓글에 연결), 닉네임, 회원번호(`member_srl`), 시각. 다음 댓글 페이지는 스크립트로만 불러오므로 첫 페이지만 읽고 `complete=False`. 게시판은 `?page=N` 목록.
- **게시판 본문** (`BOARD_INCLUDE_BODY=true`): 글마다 요청이 1번 더 든다 (1,000개면 1초 간격으로 약 17분).
- 모든 어댑터는 실제 구조를 본뜬 가짜 HTML 픽스처로 테스트한다 (실제 이용자 글은 저장하지 않음).

### 5.4 동작 규칙
- 업서트: `(post_id, external_id)` 유니크. 본문 해시가 바뀌면 `comment_versions`에 새 버전 추가, `current_version` 증가, 재분류 이벤트 발행.
- 삭제 감지: **법적 후보와 최근 게시글에 한해** 목록에서 사라지면 `check_exists` 확인 후 `deleted_at` 기록.
- 작성자 처리: `author_key = HMAC-SHA256(secret, platform + ":" + author_platform_id 또는 표기)`. 원본 표기는 `comment_authors_raw`에 저장하고 30일 후 삭제.
- 예의: 도메인별 요청 간격, User-Agent, 동시성 제한. 정상 접근이 가능한 공개 페이지만 수집.

### 5.5 링크로 읽지 못할 때

링크가 기본이고 붙여넣기는 대안이다. 서버는 실패를 `reason`(`collectors/base.py` 의 `FailReason`)으로 나눠 상세 이유와 함께 보내고, 화면은 그에 맞는 안내를 보여준다(`web/src/local/linkFailure.ts`).

| reason | 상황 | 안내 |
|---|---|---|
| `robots_site`, `robots_page` | robots.txt 가 사이트 전체 또는 이 주소를 금지 | 붙여넣기 권장 |
| `blocked`, `captcha` | 사이트가 거절(403·429)하거나 사람인지 확인을 요구 | 붙여넣기 권장 |
| `unknown_site`, `unsupported_page` | 읽는 방법이 없는 사이트나 주소 | 붙여넣기 권장 |
| `layout` | 화면 구조를 알아보지 못함 | 붙여넣기 권장 |
| `not_found`, `comments_off` | 글이 없거나 댓글을 막아 둠 | 주소 확인, 다른 글 |
| `network`, `site_error` | 연결 실패, 사이트 오류 | 잠시 뒤 다시 |
| `api_key`, `quota` | API 키나 하루 한도 문제 | 설정 확인, 내일 다시 |

네이버·다음 뉴스와 에펨코리아는 서버에 묻지 않고 바로 안내한다.

---

## 6. 감정 체계와 출력 스키마

### 6.1 감정 태그
| 구분 | 태그 |
|---|---|
| 긍정 (8) | 기쁨, 감동, 감사, 응원, 칭찬, 기대, 공감, 안도 |
| 부정 (10) | 분노, 혐오, 실망, 슬픔, 불안, 불신, 조롱, 불만, 피로, 위협 |
| 중립 | 감정 없음 (정보 전달, 질문, "첫 댓글" 등) |

- 복수 감정 허용, 대표 감정(`primary`) 1개 지정.
- 강도 `intensity`: 1(약함) / 2(보통) / 3(강함: 욕설, 격앙, 과장).
- `조롱`은 긍정처럼 보이는 부정(반어)을 잡기 위한 태그.

### 6.2 법적 후보 플래그 (감정과 별개 축)
`null | 모욕 | 명예훼손_의심 | 협박 | 성적_비하 | 개인정보_노출`
- 단순 비판, 불만, 불쾌한 의견은 플래그하지 않는다.
- 애매하면 `null` + 낮은 confidence.

### 6.3 Result 스키마 (댓글 1건)
```json
{
  "idx": 0,
  "polarity": "긍정 | 부정 | 중립",
  "emotions": ["태그"],
  "primary": "태그 또는 null",
  "intensity": 1,
  "legal_flag": null,
  "legal_reason": null,
  "confidence": 0.0
}
```
- 구조화 출력에서 `polarity`, `emotions`, `primary`, `legal_flag`는 enum으로 강제한다.

### 6.4 배치 처리
- 한 번 호출에 같은 게시글의 댓글 최대 25개를 묶는다. 입력 순번 `idx`와 결과를 짝지어 반환받는다.
- 결과 수가 맞지 않거나 `idx`가 빠지면 누락분만 단건으로 재요청.
- 맥락은 게시글 단위로 한 번만 넣는다: **원글 제목 + 설명/본문 앞 200자** (LLM 요약은 하지 않음).

### 6.5 분류 프롬프트 (v2 → v3)

- v3 프롬프트(`prompts/v3/`)는 분류 대상을 "댓글"에서 "댓글 또는 글(제목)"로 넓혔다. 규칙과 출력 형식은 v2와 같다. 아래는 v2 원문이다.

```
너는 한국어 온라인 댓글의 감정을 분류하는 분석기다.
아래 규칙에 따라 [댓글 목록]의 각 댓글을 분석하고, 지정된 JSON 형식만 출력해라.

[polarity]
- 긍정 / 부정 / 중립(정보 전달, 질문, "첫 댓글" 등 감정이 없는 경우)
- 반어·비꼼은 겉 문장이 아니라 실제 의도를 기준으로 판단한다.

[감정 태그]
긍정: 기쁨, 감동, 감사, 응원, 칭찬, 기대, 공감, 안도
부정: 분노, 혐오, 실망, 슬픔, 불안, 불신, 조롱, 불만, 피로, 위협
- 여러 감정이 있으면 emotions에 모두 넣고, 가장 두드러진 것을 primary로 한다.
- 중립이면 emotions는 빈 배열, primary는 null.

[intensity]
1=약함, 2=보통, 3=강함(욕설, 격앙, 과장 표현 등)

[legal_flag]
- 단순 비판·불만·불쾌한 의견은 플래그하지 않는다.
- 아래에 명백히 해당할 때만 붙이고, 애매하면 null로 두고 confidence를 낮춰라.
  모욕: 사실 적시 없이 경멸·비하하는 표현
  명예훼손_의심: 특정 대상에 대한 구체적 사실 주장(허위일 수 있는 것)
  협박: 해악을 가하겠다는 표현
  성적_비하 / 개인정보_노출
- 플래그는 법적 판단이 아니라 사람 검토 후보라는 뜻이다.

[예시]
댓글: "와 진짜 대단하시네요 이걸 또 해내시다니ㅋㅋ" (실패를 반복한 상황)
→ polarity=부정, emotions=[조롱], primary=조롱, intensity=2, legal_flag=null
댓글: "몇 시에 시작하나요?"
→ polarity=중립, emotions=[], primary=null, intensity=1, legal_flag=null

[입력]
플랫폼: {platform}
원글: {context}
댓글 목록 (JSON 배열, 각 원소의 idx를 결과에 그대로 사용):
[{"idx": 0, "text": "..."}, {"idx": 1, "text": "..."}]
```
- 프롬프트는 `prompts/v2/`(`system.md`, `user.md`)로 관리하고 버전을 결과에 기록한다.
- 댓글 목록은 JSON 배열로 넣는다. 줄바꿈·따옴표가 섞인 댓글도 경계가 무너지지 않는다 (구현 중 변경).

---

## 7. 분류 모듈

### 7.1 Classifier 인터페이스
```python
class Classifier(Protocol):
    provider: str
    model: str
    async def classify_batch(self, items: list[Item], context: Context) -> list[Result | Blocked | Error]: ...
```
- 공급자별 구조화 출력 방식(OpenAI 호환 JSON 스키마, Claude 도구 호출, Ollama `format`)은 어댑터 내부에서 흡수.

### 7.2 모델 풀
| 구분 | 공급자 | 역할 | 비고 |
|---|---|---|---|
| 무료 | **Groq** (`gpt-oss-120b` 등) | 기본 분류 (single) | 빠름, 한도 명확 |
| 무료 | **OpenRouter** `:free` 모델 (`nvidia/nemotron-3.5-super-vl`, `prime-intellect/intellect-4`. 2026-12-19 실측으로 선정. `glm-5.3`·`gemma-4-31b-it` 무료판은 계속 거절) | parallel 비교 | 하루 50회. $10 이상 충전 계정은 1,000회 |
| 무료 | **Z.ai** GLM-4.7-Flash | 폴백 | 상시 무료. 서버가 중국이므로 익명 본문만 |
| 유료 | **OpenAI** | 선택 사용 (법적 재검증 등) | 키를 넣으면 동작 |
| 유료 | **Claude** (Anthropic) | 선택 사용 (법적 재검증 등) | 키를 넣으면 동작 |
| 로컬 | **Ollama** | 마지막 예비 | `OLLAMA_BASE_URL` 이 있을 때만. 모델은 `LOCAL_AI_MODEL` 이나 관리자 페이지에서 고름. 이것만 쓰려면 `config/classifier.ollama.yaml`. 인증을 건 원격 서버는 `OLLAMA_API_KEY`(Bearer) |

- Groq, OpenRouter, Z.ai, OpenAI는 OpenAI 호환 API이므로 하나의 `OpenAICompatClassifier`에 `base_url`, `api_key`, `model`만 바꿔 사용한다.
- 모델 ID는 날짜나 버전이 포함된 고정 ID를 쓴다 (`latest` 별칭 금지). 무료 모델은 고정 ID가 없을 수 있으므로 호출 시 응답의 모델 정보를 `model_version`에 기록한다.

### 7.3 실행 모드
| 모드 | 동작 |
|---|---|
| single (기본) | 선택한 모델 1개로 배치 분류, 결과 확정 |
| parallel | 선택한 N개 모델 동시 호출 → 합의 엔진 |

- parallel은 전체 댓글이 아니라 **승격 조건에 걸린 건에만** 적용한다:
  - single 결과의 `confidence < T` (기본 0.6)
  - single 결과에 `legal_flag`가 있음
- 법적 재검증(`legal_reverify`)은 유료 어댑터로 한다. 키가 없으면 재검증을 끄고 바로 검토 큐로 보낸다.
- 모드는 전역 기본값 + 출처별 덮어쓰기.

### 7.4 설정 예시
```yaml
classifier:
  mode: single
  batch_size: 25
  single: {model: "groq:gpt-oss-120b"}
  parallel:
    models: ["groq:gpt-oss-120b", "openrouter:nvidia/nemotron-3.5-super-vl:free", "openrouter:prime-intellect/intellect-4:free"]
  promote:
    confidence_below: 0.6
    on_legal_flag: true
  fallback_chain: ["zai:glm-4.7-flash", "zai:glm-4.5-flash", "ollama:qwen3:4b-instruct"]
  legal_reverify: "anthropic:<날짜고정ID>"      # 키 없으면 비활성
  overrides:
    - match: {source: "fmkorea"}
      mode: parallel
site_learning:
  model: "groq:gpt-oss-120b"                    # 마스킹 HTML만 전송
providers:
  groq:       {base_url: "https://api.groq.com/openai/v1", api_key_env: GROQ_API_KEY}
  openrouter: {base_url: "https://openrouter.ai/api/v1",   api_key_env: OPENROUTER_API_KEY}
  zai:        {base_url: "<Z.ai OpenAI 호환 엔드포인트>",   api_key_env: ZAI_API_KEY}
  openai:     {api_key_env: OPENAI_API_KEY}
  anthropic:  {api_key_env: ANTHROPIC_API_KEY}
  ollama:     {base_url: "http://localhost:11434"}
budget:
  daily_calls: {groq: 90, openrouter: 45, zai: 5000}
  daily_paid_usd: 1.0
  on_exceed: next_in_fallback_chain
```

### 7.5 처리 규칙
- **익명화**: payload는 `{본문 목록, 원글 맥락, 플랫폼}`만.
- **캐시**: 키 = `정규화 본문 해시 + 맥락 해시 + 모델 + 프롬프트 버전`.
- **실패 처리**: 안전 필터 차단/거부는 `status=blocked`로 기록하고 합의에서 제외. 레이트리밋(429)은 지수 백오프. 연속 실패나 일일 한도 소진 시 `fallback_chain`의 다음 모델로.
- **고정**: `temperature=0`.
- 무료 API는 약관상 입력이 기록·학습에 쓰일 수 있으므로 원칙 4번(익명 본문만)을 반드시 지킨다.

**5단계 구현 메모 (2026-12-19)**
- `FallbackClassifier`(classifiers/chain.py): single → `fallback_chain` 순서. 429·일시 장애·인증 실패면 다음 모델로 넘어가고, 실패한 모델은 그 작업 안에서 다시 부르지 않는다. 실제 처리한 공급자·모델은 `classification_runs` 에 행마다 기록된다
- `BudgetGate`: 무료 공급자는 `daily_calls`, 유료(anthropic·openai)는 `daily_paid_usd` 와 `pricing` 단가표. 단가표에 없는 유료 모델은 부르지 않는다. 호출 비용은 `classification_runs.cost_usd` 에 남는다. db 모드는 `budget_counters`, local 모드는 Redis 카운터
- Claude 어댑터: 공식 anthropic SDK, `claude-opus-5-5`, 구조화 출력(엄격 JSON 스키마), `effort`(분류 기본 low, 재검증 설정은 medium), 생각은 모델 기본(적응형), temperature 미전송, 안전 거부 시 서버 폴백(`server-side-fallback-2026-07-01`, `fallbacks: "default"`), 그래도 거부면 `blocked`
- 법적 재검증: 플래그 건만 다시 판정해 최종 `legal_flag` 를 덮어쓴다. 플래그가 빠지면 `legal` 검토 항목을 `auto_cleared` 로 닫는다. 키가 없거나 실패하면 원래 판정 유지
- Ollama: `/api/chat` + `format`(엄격 스키마)

**6단계 구현 메모 (2026-12-19)**
- Ollama: 생각 과정을 끄고(`think: false`) 입력 길이 12,288, 배치 10건. 원격 서버의 `qwen3:8b` 실측은 10건 약 48초, 25건 약 124초(건당 약 5초). 하루 1,000건이면 약 80분
- 분류 작업은 6분이 지나면 새 배치를 시작하지 않고 저장 후 끝낸다(작업 제한 20분). 남은 건은 스케줄러가 3분마다 이어서 넣는다
- 폴백 순서: Groq → Z.ai `glm-4.7-flash` → Z.ai `glm-4.5-flash` → Ollama `qwen3:4b-instruct`(`OLLAMA_BASE_URL` 이 있을 때만. 10건 약 11초로 8B 의 4배 빠르고 감정 정확도는 같았다. 심한 글은 4B 가 11번 중 6번, 8B 가 8번 찾아 둘 다 믿기 어렵다). 2026-12-19 실측에서 `glm-4.7-flash` 는 서버 과부하로 계속 거절했고, `glm-4.5-flash` 는 생각 과정을 끄면 10건에 약 43초, 켜면 1분 안에 답하지 못했다. 그래서 Z.ai 는 `extra_body` 로 생각 과정을 끄고 시간 제한을 150초로 둔다

### 7.6 규모와 한도 계산 (최대 3,000건/일 기준)
| 항목 | 계산 | 판단 |
|---|---|---|
| Groq single | 3,000 ÷ 25 = 120회/일 (실측 한도 100회, 1분 8천 토큰, 2026-12-19) | 하루 1,000건 안팎까지. 그 이상은 폴백 모델 필요 |
| OpenRouter parallel | 승격 건(전체의 10~20% 가정) 300~600건 ÷ 25 × 2모델 = 24~48회 | 무료 50회로 빠듯. 충전 계정이면 여유 |
| YouTube 쿼터 | 100개당 약 1 unit → 30~60 units/일 (한도 10,000) | 여유 충분 |
| 인프라 | Postgres, Redis, RQ 워커 1~2개, Playwright 워커 1~2개 | 일반 PC 또는 소형 서버 1대 |

---

## 8. 합의 엔진 (parallel)

### 8.1 비교 기준
| 필드 | 방식 |
|---|---|
| polarity | 완전 일치 |
| primary | 완전 일치 |
| emotions | 자카드 유사도 |
| intensity | 차이 ≤ 1 허용 |
| legal_flag | 완전 일치 (가장 엄격) |

### 8.2 일치 단계
1. **full**: polarity, primary, legal_flag 일치 + 강도 차 ≤ 1 → 자동 확정
2. **soft**: polarity 같고 세부 감정/강도만 다름 → 다수결, 강도는 중앙값. 2개 모델 동점이면 검토 큐
3. **hard**: polarity 또는 legal_flag 불일치 → **심판 모델 없이** 바로 `review_queue("hard_disagree")`

### 8.3 의사코드
```
votes = [r for r in runs if r.status == "ok"]
if mode == "single":
    final = votes[0]; method = "single"
    if final.confidence < T or final.legal_flag: promote_to_parallel()
elif len(votes) < 2:
    final = votes[0]; send_review("low_votes")
elif all_same(polarity, primary, legal_flag) and intensity_gap <= 1:
    agreement = "full"; method = "majority"
elif same(polarity) and same(legal_flag):
    agreement = "soft"
    if tie: send_review("tie") else: method = "majority"
else:
    agreement = "hard"; send_review("hard_disagree")
# 법적 플래그는 비대칭: 하나라도 걸면 후보 생성 (자동 확정 금지)
if any(v.legal_flag for v in votes): create_legal_candidate(status="new")
```

**6단계 구현 메모 (2026-12-19)**
- 기본 모델의 판정을 한 표로 다시 쓰고 나머지 모델만 차례로 부른다. 쓸 수 있는 모델이 2개 미만이면 합의를 건너뛴다
- 모델이 답하지 못하면 기존 판정을 그대로 두고 다음 분류 작업 때 다시 시도한다
- 열린 검토 항목은 댓글당 1개. 사람이 정한 판정(`method='human'`)은 합의·재검증이 바꾸지 않는다

### 8.4 신뢰도
- single 모드: 모델이 보고한 `confidence`를 승격 판단에만 사용.
- parallel 모드: 신뢰도 = 일치 모델 수 / 유효 투표 수.
- 사람 검토 라벨이 쌓이면 모델별 혼동 행렬, 정확도 계산 → 가중 투표 검토.

---

## 9. 증거 보존 모듈

### 9.1 흐름
1. `legal_flag`가 생기면 `legal_candidates`를 만들고, 이때 아래를 복사한다.
   - `comment_authors_raw`의 작성자 원본 표기, 플랫폼 작성자 ID
   - 본문 스냅샷과 본문 해시 (트랙 A 원문이 삭제돼도 유지)
2. Evidence Worker에 우선순위 큐로 작업 발행 (삭제 전 확보가 목적).
3. Playwright로 게시글을 열어 해당 댓글 위치로 이동하고 아래를 확보한다.
   - 전체 페이지 스크린샷, 댓글 영역 스크린샷
   - HTML 스냅샷 (가능하면 MHTML)
   - 앞뒤 맥락 댓글 N개, 원글
   - YouTube는 `https://www.youtube.com/watch?v=<videoId>&lc=<commentId>`로 열면 해당 댓글이 상단에 표시된다.
4. 파일별 SHA-256 계산, RFC 3161 TSA 토큰 발급 → `tsa_token` 저장.
5. MinIO에 오브젝트 잠금으로 업로드. **처음에는 governance 모드**로 운영하고, 보관 기간이 정해지면 compliance 모드로 전환한다. DB에는 경로와 해시만 기록.
6. 접근은 서명된 단기 URL만 발급, 조회/다운로드는 `audit_log`에 기록.

**5단계 구현 메모 (2026-12-19)**
- 흐름: 분류 작업 끝 → 법적 재검증(`legal_reverify`, 키가 있으면) → `create_candidates` → `evidence` 큐 → `workers/evidence.py`
- 캡처 전 robots.txt 확인. 막힌 주소는 `evidence_status=skipped` 로 두고 수동 업로드를 안내한다
- 확보 파일: `screenshot_full`, `screenshot_item`(유튜브 `ytd-comment-thread-renderer`, 루리웹 `#ct_{id}`/`.board_main_view`, DC `.view_content_wrap`), `html`, `mhtml`(CDP `Page.captureSnapshot`), `manifest`(URL·최종 URL·HTTP 상태·시각·환경·파일별 해시 JSON)
- 상태: `pending → capturing → done | partial(댓글 위치 못 찾음) | failed | skipped`. 다시 확보하면 이전 파일은 그대로 두고 새 파일을 추가한다
- TSA 응답은 상태·해시·nonce 를 확인해 토큰(DER)만 저장한다. 인증서 체인 검증은 `openssl ts -verify -token_in` 으로 한다 (실제 DigiCert 토큰으로 검증 OK, 1바이트 변조 시 FAILED 확인)
- 시점 증명 실패는 파일 보존을 막지 않는다 (`tsa_status=failed`, 나중에 다시 받을 수 있음)
- 저장 키: `{owner_id}/{candidate_id}/{시각}-{종류}-{해시12}.{확장자}`. 업로드 시 `ChecksumSHA256` 로 저장소도 해시를 검증한다
- 열람: 서명 링크(기본 300초). S3 는 사전 서명 URL, filesystem 은 API 가 HMAC 서명으로 내려준다. HTML·MHTML 은 내려받기로만 주고 `Content-Security-Policy: sandbox` 를 건다 (캡처한 스크립트가 이 사이트 권한으로 실행되지 않게)
- 감사 로그 `audit_log.action`: `candidate.view`, `candidate.update`(전후 값), `evidence.store`, `evidence.link`, `evidence.download`, `evidence.recapture`, `evidence.capture_failed`
- 검토 상태: `new → reviewing → confirmed | dismissed`, `confirmed → filed` (사람이 고른다)

### 9.2 보존 항목
원문 스냅샷, 아이디/닉네임(화면 표기 그대로, DC 유동 IP 포함), 플랫폼 작성자 ID, 작성/수집 시각, 게시글 URL, 댓글 ID/URL, 맥락, 캡처, HTML, 해시, 타임스탬프.
중요 건은 웹페이지 공증 또는 디지털 증거 수집 서비스 병행을 검토.

### 9.3 local 모드의 법적 검토 (v3)

- 법적 플래그가 붙은 댓글·글을 "법적 검토" 목록으로 화면에 보여준다 (고소 가능성이 있을 만큼 심한 글).
- 브라우저에 저장하는 항목: 원문, 작성자 표기(닉네임), 플랫폼 작성자 ID, 게시글·댓글 링크, 작성·수집 시각, 플래그와 사유, 판정 모델.
- 작성자 표기는 **법적 플래그가 붙은 항목에만** 서버가 내려준다. 나머지 항목은 브라우저에도 작성자를 저장하지 않는다.
- CSV/JSON 내보내기를 제공한다.
- 화면에 "서버 캡처·시점 증명·변조 방지 저장은 db 모드에서만 제공"이라고 명시한다.

### 9.4 수동 보완
- 자동 캡처가 실패한 사이트(로그인 필요, 차단)는 사람이 찍은 캡처를 업로드할 수 있다. 업로드 파일도 해시와 TSA 토큰을 똑같이 처리하고 `kind=manual_upload`로 구분한다.

### 9.5 직접 붙여넣기 (6단계)
- 링크로 읽을 수 없는 사이트용. 사용자가 본 글의 링크·제목·본문·닉네임·작성 시각을 옮겨 적고 캡처를 올린다.
- 서버는 그 링크에 **접속하지 않는다**. robots 확인, 수집, 자동 캡처를 모두 하지 않는다.
- 분류는 다른 글과 똑같이 한다. 사용자가 법적 문제 종류를 고르면 모델 판정을 기다리지 않고 법적 검토에 올린다(`judged_by="사용자"`, `evidence_status=skipped`).
- 출처는 `sources.adapter='manual'`, 분석 대상은 `active=false` 로 저장한다.

### 9.6 붙여넣어 분석 (local 모드, 링크로 읽을 수 없는 사이트용)

- 링크와 제목은 선택이다. 링크는 나중에 원래 글을 찾아갈 때만 쓴다. 링크가 없으면 브라우저가 `paste:` 로 시작하는 이름표를 만들어 저장하고, 서버에는 보내지 않는다.- 주소로 대상을 정한다(`pageKind`): 게시글 목록이면 게시글 제목(`kind=post`), 글 하나면 댓글(`kind=comment`). 모르는 사이트는 사용자가 고르고, 정한 값도 바꿀 수 있다.
- 게시글 목록은 작성일을 기준으로 글을 나누고 번호·말머리·조회수·추천수·공지·광고를 뺀다. 복사한 글에 링크가 있으면 글마다 원래 주소를 붙인다.
- 사이트에서 복사한 글자를 브라우저가 댓글별로 나눈다(`web/src/local/paste.ts`). 줄 전체가 작성 시각인 곳을 기준으로 나누고, 시각이 본문 위인지 아래인지는 자동으로 정하며 사용자가 바꿀 수 있다. 시각이 없으면 빈 줄, 빈 줄도 없으면 한 줄씩 나눈다.
- 네이버·다음 뉴스와 에펨코리아는 페이지 전체를 복사해 붙여도 된다. 댓글은 작성 시각 근처에 답글·공감 버튼이 있는 것만 고르고(`commentsInPage`), 목록은 복사한 HTML 에서 기사·글로 가는 링크의 제목만 고른다(`articlesInPage`). 서버는 접속하지 않는다.
- 미리보기에서 잘못 나뉜 것을 뺀 뒤 `POST /analyze/jobs/paste` 로 보낸다. 서버는 링크에 접속하지 않고 저장하지 않는다. 작성자는 모델에 보내지 않으며, 법적 플래그가 붙은 댓글만 브라우저에 작성자를 남긴다.
- 같은 링크는 앞 결과에 더한다. 댓글 ID 는 작성자·본문·정확한 작성 시각으로 만들어 중복을 거른다("3일 전"은 붙일 때마다 달라져 쓰지 않는다). "2주 전"처럼 날짜가 부정확하면 작성일을 비운다.

---

## 10. 데이터 모델 (PostgreSQL, db 모드)

### 10.0 v3 변경 요약

- `watch_targets.owner_id`(필수) 추가. 링크 중복 검사는 `(owner_id, normalized_url)` 기준 → 사용자마다 같은 링크를 따로 등록할 수 있다.
- `posts`는 분석 대상별로 따로 저장: 유니크 키를 `(source_id, external_id)`에서 `(target_id, external_id)`로 바꾸고 `target_id`를 필수로 한다.
- `comments.kind`(`comment | post`) 추가. 게시판 글도 같은 테이블에 저장한다.
- `analysis_runs` 추가: 수집·분석 1회 기록.

**5단계 (마이그레이션 0003)**
- `legal_candidates`: `owner_id`(필수), `target_id`, `kind`, `platform`, `post_title`, `posted_at`, `collected_at`, `judged_by`, `evidence_status`(기본 pending), `evidence_error`, `updated_at`, 유니크 `(comment_id, version)`
- `evidence_files`: `size_bytes`, `content_type`, `filename`, `tsa_status`(granted | failed | disabled), `tsa_time`, `uploaded_by`, `note`, `created_at`
- `audit_log.detail`(jsonb): 변경 전후 값, 해시 등

**6단계 (마이그레이션 0004)**
- `review_queue.resolved_at`
- `gold_items`: 정답 세트. `owner_id`, `platform`, `context`, `body`, `body_hash`, `label`, `labeled_at`. 원문이 지워져도 채점할 수 있게 본문을 복사해 둔다
- `gold_evals`: 채점 1회. `owner_id`, `model`, `prompt_version`, `status`, `total`, `predictions`, `metrics`, `error`


```sql
CREATE TABLE users (
  id serial PRIMARY KEY,
  username text UNIQUE NOT NULL,
  password_hash text NOT NULL,
  role text NOT NULL DEFAULT 'viewer',     -- viewer | reviewer | admin
  created_at timestamptz DEFAULT now()
);

CREATE TABLE sources (
  id serial PRIMARY KEY,
  platform text NOT NULL,                  -- youtube / naver / daum / dc / ruliweb / fmkorea / generic
  name text NOT NULL,
  adapter text NOT NULL,                   -- 어댑터 이름 또는 'generic'
  domain text,
  enabled boolean DEFAULT true,
  mode_override text                       -- NULL | single | parallel
);

-- 분석 대상 (게시글 링크 또는 게시판)
CREATE TABLE watch_targets (              -- 일부 열 생략, 전체는 migrations/
  id serial PRIMARY KEY,
  source_id int REFERENCES sources,
  owner_id int NOT NULL REFERENCES users,  -- v3: 사용자별 완전 분리
  kind text NOT NULL,                      -- post | board
  url text NOT NULL,
  normalized_url text NOT NULL,
  active boolean DEFAULT true,
  created_by int REFERENCES users,
  created_at timestamptz DEFAULT now(),
  UNIQUE (owner_id, normalized_url)
);

-- v3: 수집·분석 1회 기록
CREATE TABLE analysis_runs (
  id bigserial PRIMARY KEY,
  target_id int NOT NULL REFERENCES watch_targets ON DELETE CASCADE,
  started_at timestamptz DEFAULT now(),
  finished_at timestamptz,
  status text,                             -- running | ok | error | skipped
  item_count int,                          -- 이번에 읽은 댓글·글 수
  new_count int, changed_count int, deleted_count int,
  limit_reached boolean,                   -- 상한(1,000건)에 걸렸는지
  error text
);

CREATE TABLE posts (
  id bigserial PRIMARY KEY,
  source_id int REFERENCES sources,
  target_id int NOT NULL REFERENCES watch_targets,   -- v3: 사용자(분석 대상)별로 따로 저장
  external_id text NOT NULL,
  url text NOT NULL,
  title text,
  context text,                            -- 제목 + 설명 앞 200자
  posted_at timestamptz,
  first_seen_at timestamptz DEFAULT now(),
  last_seen_at timestamptz,
  deleted_at timestamptz,
  UNIQUE (target_id, external_id)
);

-- 트랙 A: 작성자는 HMAC 키만
CREATE TABLE comments (
  id bigserial PRIMARY KEY,
  post_id bigint REFERENCES posts,
  kind text NOT NULL DEFAULT 'comment',    -- v3: comment | post (게시판 글)
  external_id text NOT NULL,
  parent_external_id text,
  author_key text,                         -- HMAC-SHA256
  body text,                               -- 보관 기간 후 NULL 처리
  body_hash text NOT NULL,
  current_version int DEFAULT 1,
  posted_at timestamptz,
  first_seen_at timestamptz DEFAULT now(),
  last_seen_at timestamptz,
  deleted_at timestamptz,
  UNIQUE (post_id, external_id)
);

-- 작성자 원본 표기: 30일 TTL, 법적 후보 복사용
CREATE TABLE comment_authors_raw (
  comment_id bigint PRIMARY KEY REFERENCES comments ON DELETE CASCADE,
  author_display text,                     -- 화면 표기 그대로 (DC 유동 IP 포함)
  author_platform_id text,                 -- YouTube channelId, 고닉 ID 등
  expires_at timestamptz NOT NULL
);

CREATE TABLE comment_versions (
  comment_id bigint REFERENCES comments,
  version int,
  body text,
  body_hash text,
  seen_at timestamptz DEFAULT now(),
  PRIMARY KEY (comment_id, version)
);

-- 모델별 판정 이력 (덮어쓰지 않음)
CREATE TABLE classification_runs (
  id bigserial PRIMARY KEY,
  comment_id bigint NOT NULL,
  version int NOT NULL,
  provider text, model text, model_version text,
  prompt_version text, mode text,          -- single | parallel | reverify
  batch_id uuid,
  status text,                             -- ok | blocked | error
  result jsonb,
  input_tokens int, output_tokens int, cost_usd numeric(10,6),
  latency_ms int,
  created_at timestamptz DEFAULT now(),
  FOREIGN KEY (comment_id, version) REFERENCES comment_versions
);

CREATE TABLE classification_final (
  comment_id bigint, version int,
  polarity text, primary_emotion text,
  emotions text[], intensity smallint,
  legal_flag text,
  confidence real,
  agreement text,                          -- full | soft | hard | NULL(single)
  method text,                             -- single | majority | human
  decided_at timestamptz DEFAULT now(),
  PRIMARY KEY (comment_id, version),
  FOREIGN KEY (comment_id, version) REFERENCES comment_versions
);

CREATE TABLE cases (
  id serial PRIMARY KEY,
  title text,
  created_at timestamptz DEFAULT now()
);

-- 트랙 B: 작성자 원본 표기와 본문 스냅샷 보관
CREATE TABLE legal_candidates (
  id bigserial PRIMARY KEY,
  comment_id bigint, version int,
  case_id int REFERENCES cases,
  flag text, reason text,
  body_snapshot text NOT NULL,
  body_hash text NOT NULL,
  author_display text,
  author_platform_id text,
  post_url text, comment_url text,
  status text DEFAULT 'new',               -- new | review | confirmed | dismissed
  reviewer_id int REFERENCES users,
  reviewer_note text,
  created_at timestamptz DEFAULT now()
);

CREATE TABLE evidence_files (
  id bigserial PRIMARY KEY,
  legal_candidate_id bigint REFERENCES legal_candidates,
  kind text,                               -- screenshot | screenshot_comment | html | mhtml | manual_upload
  storage_path text,
  sha256 text,
  tsa_token bytea,
  captured_at timestamptz
);

CREATE TABLE review_queue (
  id bigserial PRIMARY KEY,
  comment_id bigint, version int,
  reason text,                             -- hard_disagree | tie | low_conf | legal | low_votes
  status text DEFAULT 'open',              -- open | resolved
  resolved_by int REFERENCES users,
  created_at timestamptz DEFAULT now()
);

-- 일일 호출·쿼터·비용 카운터
CREATE TABLE budget_counters (
  day date,
  key text,                                -- groq_calls / openrouter_calls / youtube_units / paid_usd ...
  value numeric NOT NULL DEFAULT 0,
  PRIMARY KEY (day, key)
);

-- 설정 변경 이력
CREATE TABLE settings_history (
  id bigserial PRIMARY KEY,
  key text NOT NULL,                       -- classifier / sources / ...
  value jsonb NOT NULL,
  changed_by int REFERENCES users,
  changed_at timestamptz DEFAULT now()
);

CREATE TABLE audit_log (
  id bigserial PRIMARY KEY,
  user_id int REFERENCES users,
  action text,
  target text,
  at timestamptz DEFAULT now()
);
```

- `app_settings(key PK, value jsonb, updated_at)`: 관리자 페이지 설정 (12.1). 키는 암호문만 저장.
- 인덱스: `comments(posted_at)`, `classification_runs(comment_id, version)`, `classification_final(polarity, decided_at)`, `legal_candidates(status)`, `review_queue(status)`, `comment_authors_raw(expires_at)`.
- 집계 뷰: `mv_daily_sentiment(source_id, date, polarity, emotion, intensity, count)` 주기적 refresh.
- 정리 작업: 매일 `comment_authors_raw`의 만료분 삭제. 트랙 A 원문(`comments.body`)은 N일 후 NULL 처리 (기간 미결정).

---

## 11. API (FastAPI)

| 엔드포인트 | 설명 |
|---|---|
| `GET /targets`, `GET /targets/{id}` | 내 링크 목록과 상세 |
| `POST /manual` | 직접 붙여넣기 (9.5) |
| `POST /analyze/jobs/paste` | local 모드 댓글 붙여넣기 분석 (9.6) |
| `GET /stats/sentiment?from&to&source` | 감정 추이, 분포 |
| `GET /posts`, `GET /posts/{id}/comments` | 게시글, 댓글 탐색 |
| `GET /legal/candidates` | 법적 후보 목록 |
| `PATCH /legal/candidates/{id}` | 상태, 메모 변경 |
| `GET /legal/candidates/{id}/evidence` | 증거 서명 URL |
| `POST /legal/candidates/{id}/evidence` | 수동 캡처 업로드 |
| `GET /review/queue`, `POST /review/{id}/resolve` | 검토 큐 |
| `GET /models/quality` | 모델별 일치율, 정확도, 호출량, 비용 |
| `/models/gold`, `/models/evals` | 정답 세트와 모델 채점 |
| `/admin/*` | 관리자 페이지 (12.1). 합의 모드와 기준은 `config/classifier.yaml` 로만 바꾼다 |

**v3 추가** (5단계에서 위 `/legal/candidates/*` 를 아래처럼 구현)

| 엔드포인트 | 모드 | 설명 |
|---|---|---|
| `GET /config` | 공통 | 저장 모드, 분석 상한, 게시판 본문 포함 여부, 로그인 필요 여부 (프론트가 처음에 읽음) |
| `POST /auth/signup`, `POST /auth/login` | db | 가입, 로그인 (액세스 토큰 응답 + 갱신 토큰 httpOnly 쿠키) |
| `POST /auth/refresh`, `POST /auth/logout`, `GET /auth/me` | db | 토큰 갱신, 로그아웃, 내 정보 |
| `GET /legal/flagged` | db | 내 분석 대상 중 법적 플래그가 붙은 댓글·글 (작성자 표기 포함) |
| `POST /analyze/jobs` | local | 링크 1개의 수집·분류를 뒤에서 시작하고 작업 번호를 준다 |
| `GET /analyze/jobs/{id}` | local | 진행 상황과 결과 |
| `DELETE /analyze/jobs/{id}` | local | 받아 간 결과 지우기, 돌고 있으면 취소 |
| `GET /legal/candidates/{id}`, `PATCH /legal/candidates/{id}` | db | 후보 상세(증거 파일 목록), 검토 상태·메모 변경 |
| `POST /legal/candidates/{id}/capture` | db | 증거 다시 확보 |
| `POST /legal/candidates/{id}/files` | db | 수동 업로드 (9.4) |
| `POST /legal/files/{id}/link?part=file\|tsr` | db | 증거 파일·시점 증명 토큰의 짧은 서명 링크 |
| `GET /legal/files/{id}/content?exp&sig` | db | filesystem 저장소용 다운로드 (서명으로만 열림) |

- db 모드 API(`/targets`, `/posts`, `/stats`, `/legal`)는 로그인이 필요하고 자기 데이터만 반환한다.
- local 모드에서는 db 모드 API를 등록하지 않고, db 모드에서는 `/analyze/*`를 등록하지 않는다.

`GET /analyze/jobs/{id}?after=N` 응답:
```
events:   [{event, data}]   N 번째부터. meta → items(배치마다) → done | error
  meta    {post: {url, title}, platform, kind: comment|post, total, limit}
  items   [{external_id, kind, body, posted_at, classification, author?}]  -- author는 법적 플래그 항목만
  done    {summary: 감정 분포·세부 감정·법적 플래그 집계, limit_reached, analyzed_at,
           models: {공급자:모델 → 건수}, seconds, stopped: null|budget|rate_limited|error, stop_detail}
  error   {code, message, reason?}
progress: {stage: collect|classify|waiting, done, total}   마지막 것만
next, finished
```

- 작업 번호는 추측할 수 없는 무작위 값이고, 번호를 가진 브라우저만 결과를 받을 수 있다. 브라우저는 번호를 IndexedDB(`jobs`)에 두어 새로고침 뒤에도 이어서 묻는다.
- 결과 저장과 번호 지우기를 한 트랜잭션으로 해서, 창을 여러 개 열어도 한 번만 저장한다. 저장한 뒤 `DELETE` 로 서버에서 지운다.
- IP 하나에 한 번에 하나만 돌린다(새 분석·다시 분석·붙여넣기 공통, 돌고 있으면 409 `ALREADY_RUNNING`). 127.0.0.1 과 ::1 은 같은 PC 로 본다.
- 전체로는 동시에 5개까지 돌리고, 받아 가지 않은 결과는 50개까지 둔다(넘으면 오래된 것부터 지움). 서버를 끄면 모두 사라진다.
- 메모리를 쓰므로 API 프로세스는 하나여야 한다.

인증: JWT. 권한: `viewer / reviewer / admin`. `/legal/*`는 reviewer 이상, `/settings/*`는 admin. 사이트 확인은 등록한 본인(6단계에서 변경). (v3: 2단계에서는 역할 구분 없이 로그인 사용자 모두 자기 데이터를 관리한다. 첫 가입자는 admin) 대시보드용 API는 작성자 원본 표기를 반환하지 않는다.

---

## 12. 웹 프론트

**v3**: React 화면을 3단계로 앞당긴다. 같은 화면 코드가 모드에 따라 데이터 출처만 바꾼다 (db: 서버 API / local: IndexedDB).
- 화면: 로그인(db만), 링크 입력과 분석, 사이트(링크)별 대시보드(감정 비율, 일별 추이, 세부 감정 분포, 강도), 댓글·글 목록, 법적 검토 목록
- local 모드는 어느 화면에서든 위쪽 표시줄에 분석 진행률을 보여주고, 분석이 끝나면 스냅샷으로 저장한다
- 구현 메모 (3단계): 차트 색은 긍정 파랑·부정 빨강·중립 회색(색각 검증 통과), 모든 차트에 "표로 보기", 어두운 화면 지원. local 모드는 다시 분석하면 이전 항목은 지우고 요약(추이용)과 법적 검토 항목만 남긴다


- **Metabase (먼저)**: 감정 비율, 시계열, 출처별 비교, 세부 감정 분포. 집계 뷰만 읽는 DB 계정 사용.
- **React (직접 개발)**:
  - 법적 후보 검토: 원문과 맥락, 모델별 판정 비교, 증거 미리보기, 확정/기각, 메모, 수동 업로드
  - 검토 큐
  - 모델 품질 (일치율, 혼동 행렬, 호출량/비용, 무료 한도 잔량)
  - 설정 (모드, 모델 선택, 수집 대상 on/off, 출처별 덮어쓰기)
- 화면 우선순위: 대시보드 → 법적 후보 검토 → 나머지.

### 12.1 관리자 페이지 (`/admin`, 두 모드 공통)

- 로그인: `.env` 의 `ADMIN_PASSWORD`. 사용자 계정의 admin 역할과 관계없다. 비었거나 `JWT_SECRET` 이 예시 값이면 열리지 않는다. 운영(`APP_ENV=prod`)에서는 8자 이상이어야 한다
- 접근: 메뉴에 링크를 두지 않는다. `/admin` API 전체를 `ADMIN_ALLOWED_IPS`(쉼표, 대역 가능, 기본 127.0.0.1,::1)로 막고, 아니면 로그인 전이라도 403 `ADMIN_IP_BLOCKED`. 비우면 아무도 열 수 없다. `X-Forwarded-For` 는 믿는 프록시에서 온 것만, 맨 뒤의 실제 IP 로 본다
- 로그인 쿠키: httpOnly, SameSite=Strict, 경로 `/api/v1/admin`, 2시간. 암호를 바꾸면 이전 쿠키는 무효. 같은 주소에서 10분 안에 5번 틀리면 막는다
- 저장: db 모드는 `app_settings` 의 한 줄(`key='ai'`), local 모드는 PostgreSQL 을 쓰지 않으므로 Redis(`admin:ai`, 로그인 실패 횟수도 Redis, 감사 로그 없음)에 로컬 모델, 순서, 하루 비용 한도, 하나만 쓸 AI, 암호화한 키
- 우선순위: 관리자 페이지 값 → `.env` → `config/classifier.yaml`. 작업마다 새로 읽어 다음 작업부터 적용된다
- 키: `JWT_SECRET` 에서 만든 열쇠로 암호화(Fernet). 응답에는 끝 4자리만, 감사 로그에는 공급자 이름만 남긴다
- 순서에는 로컬 AI 를 모델 이름이 아니라 `ollama` 로 저장해서, 모델을 바꿔도 순서가 유지된다
- 유료 AI(`claude-haiku-5-5`, `gpt-6-luna`)는 키를 넣으면 순서 맨 뒤에 붙고, 하루 비용 한도 안에서만 쓴다
- 하나만 쓰기(성능 시험용): 고른 AI 하나로만 판정하고 예비 모델·합의·법적 재검증을 끈다. 1분 한도나 혼잡이면 묶음마다 최대 약 7분 기다리고, 하루 한도를 다 쓰거나 인증 오류면 멈춘다. 순서는 남겨 두어 되돌릴 수 있다
- AI 비교(local 모드): 저장해 둔 같은 글을 다시 판정해(`/analyze/jobs/paste`) 분석마다 실제 판정한 AI 별 건수(`models`)와 걸린 시간(`seconds`, 기다린 시간 포함)을 쌓는다. 한 건도 판정하지 못하면 저장하지 않는다

---

## 13. 보안과 프라이버시

- HTTPS와 인증 필수. 가능하면 IP 제한 또는 VPN.
- v3 JWT: 액세스 토큰 15분, 갱신 토큰 14일(httpOnly·SameSite=Lax 쿠키, 경로 `/api/v1/auth`). 비밀번호는 argon2 해시. 서명 키는 `JWT_SECRET`.
- v3 가입은 `ALLOW_SIGNUP`으로 열고 닫는다.
- 법적 후보/증거는 권한 분리, 열람/변경은 `audit_log`에 기록.
- DB 역할 분리: 대시보드 계정은 집계 뷰만 읽기.
- 시크릿(환경변수 또는 시크릿 매니저): 각 API 키, **`AUTHOR_HMAC_SECRET`**, DB/MinIO 자격 증명. HMAC 키가 바뀌면 기존 `author_key`와 연결이 끊기므로 교체 절차를 따로 둔다.
- 관리자 페이지에서 넣은 API 키는 암호화해 저장한다. 열쇠는 `JWT_SECRET` 에서 만들므로 바꾸면 키를 다시 넣어야 한다.
- 로그에 댓글 본문, 작성자를 기록하지 않는다.
- 증거 파일은 서명된 단기 URL로만 제공. 백업은 암호화.
- 계정 간 활동 이력 조합 금지. 확정된 사건 단위로만 필요한 범위를 묶는다.
- 외부 LLM 전송 전 마스킹 함수를 공통 모듈로 두고, 전송 payload에 URL·ID 패턴이 남아 있으면 차단하는 검사를 넣는다.

---

## 14. 운영

- 구조화 로그, 수집량과 0건 경보, 큐 적체 모니터링, 모델별 호출량/비용 집계.
- 무료 API 일일 한도 80% 도달 시 경보, 소진 시 폴백 체인으로 자동 전환.
- 에펨코리아 등 차단 감지 시 해당 도메인 수집 일시 중지 + 경보.
- 설정은 YAML(기본값) + DB(운영 중 변경)로 관리, 변경 이력 보존.

---

## 15. 테스트와 평가

- **골드셋**: 직접 라벨링한 200개로 시작. 모델별 정확도, 혼동 행렬, 법적 플래그 재현율 측정. 모델/프롬프트 변경 시 회귀 테스트.
- 어댑터: 저장된 HTML/JSON 픽스처로 단위 테스트 (respx로 httpx 모킹).
- 배치 분류: 결과 누락, 순번 뒤섞임, 개수 불일치 케이스 테스트.
- 합의 엔진: 불일치 케이스 표 기반 테스트.
- 마스킹: 닉네임, IP, URL, ID가 payload에 남지 않는지 테스트.
- 모델 선정은 인상이 아니라 골드셋 수치로 결정.

---

## 16. 구현 순서와 디렉터리

```
netwatcher-sentinel/
 ├ docs/
 ├ app/            (api, db, models, schemas, auth)
 ├ collectors/     (base.py, registry.py, http.py, youtube.py, dcinside.py, ruliweb.py)
 ├ classifiers/    (base.py, openai_compat.py, anthropic.py, ollama.py, batch.py)
 ├ consensus/
 ├ evidence/
 ├ workers/        (classify, evidence, scheduler)
 ├ prompts/v2/
 ├ config/
 ├ migrations/     (Alembic)
 ├ tests/          (fixtures/)
 └ docker-compose.yml
```

| 단계 | 내용 |
|---|---|
| 1 | ✅ DB 마이그레이션, 링크 등록 API, YouTube 어댑터, Groq 배치 분류, 결과 저장, Metabase |
| 2 | ✅ 저장 모드 설정, JWT 로그인, 사용자별 분리, 1,000건 상한, local 모드 분석 API |
| 3 | ✅ React 프론트: 대시보드, 차트, IndexedDB 저장, 법적 검토 목록 |
| 4 | ✅ 루리웹(게시판 글·글 댓글), DC(갤러리 글) 어댑터, robots.txt·요청 간격·차단 감지 공통 계층. 네이버·다음·에펨은 robots.txt 로 보류 |
| 5 | ✅ 고소 증거 파이프라인(db 모드: 후보 생성, Playwright 캡처, SHA-256, RFC 3161, MinIO 잠금, 서명 링크, 감사 로그, 검토 화면), Claude·Ollama 어댑터, 폴백 체인, 유료 비용 상한, 법적 재검증 |
| 6 | ✅ 직접 붙여넣기, parallel 모드, 합의 엔진, 골드셋 평가, 모델 품질 화면 |

**첫 구현 단위**: 1단계 — Docker Compose(postgres, redis, metabase), DB 스키마, `POST /targets`로 YouTube 링크 등록, 댓글 수집, Groq 배치 분류, `classification_final` 저장.

---

## 17. 리스크와 미결정 사항

### 리스크
- 네이버/다음/커뮤니티의 구조 변경, 차단 정책, 약관 리스크
- 무료 API의 한도와 데이터 정책이 예고 없이 바뀔 수 있음 → 폴백 체인과 유료 어댑터로 대응
- Z.ai는 중국 서버 → 익명 본문만 전송하는 원칙으로 대응
- 작은 로컬 모델(8B)은 같은 모욕 표현도 배치에 따라 놓칠 수 있다 → 정답 세트로 법적 문제를 찾은 비율을 먼저 잰다
- 클라우드 모델의 안전 필터 차단율, 한국어 성능은 실측 필요
- 법적 요건(공연성, 특정성, 모욕/명예훼손 구분) 해석은 변호사 검토 필요

### 미결정

- 네이버·다음 뉴스, 에펨코리아: robots.txt 가 일반 수집기를 전부 막는다. 지원하려면 사이트 정책(약관·제휴 API) 확인과 사용자 결정이 먼저 필요하다
- DC: 이용약관 제16조와 금지 행위 13번이 사전 서면 동의 없는 크롤링을 금지한다(2026-12-20 확인). 사용자가 이를 알고 링크 1회 분석에 쓰기로 했다. 사용자가 누를 때만 읽고, robots.txt 가 막은 갤러리는 열지 않으며, 위장하지 않고, 차단되면 멈춘다
- 루리웹: 이용약관(2026-07-09 시행)에 크롤링 금지 조항은 없고 robots.txt 도 게시판·글을 허용한다(2026-12-20 확인). 다만 제13조가 서비스에서 얻은 정보를 승낙 없이 복제하거나 제3자에게 주는 것을 회원에게 금지하므로 결과를 공개·배포하지 않는다
- 보관 기간 (트랙 A 원문 / 트랙 B 증거). 5단계 임시값: 증거 5년(`EVIDENCE_RETENTION_DAYS=1825`), governance 모드
- TSA 사업자 선택, 웹 공증 사용 여부. 5단계 임시값: DigiCert 공개 TSA (`TSA_URL`)
- 각 무료 API(Groq, OpenRouter, Z.ai)의 약관과 데이터 보존·학습 정책 확인
- 승격 임계값 T, 배치 크기의 최적값 (골드셋으로 조정)

### 언젠가 할 일

- local 모드 서버의 접근 제한: 허용 IP(`LOCAL_ALLOWED_IPS`, 기본 이 PC 전용) + 접근 키(`LOCAL_ACCESS_KEY`), 요청 횟수 제한. 지금은 보류.
