# web (React 프론트)

netwatcher-sentinel 의 사용자 화면. 서버의 `GET /api/v1/config` 를 읽어 저장 모드에 맞게 동작한다.

- db 모드: 로그인 후 서버 API 에서 내 데이터만 읽는다
- local 모드: 분석은 서버가 뒤에서 돌리고, 끝나면 결과를 받아 이 브라우저 IndexedDB 에 저장하고 거기서 읽는다

```bash
npm install
```

```bash
VITE_API_TARGET=http://localhost:8010 npm run dev
```

개발 서버(5173)는 `/api` 를 `VITE_API_TARGET` 백엔드로 넘긴다. 파일 변경이 반영되지 않으면 `VITE_USE_POLLING=1` 을 같이 준다.

```bash
npm test && npm run lint && npm run build
```

구조: `src/data/source.ts`(화면이 쓰는 데이터 인터페이스) → `dbSource.ts`(API) / `localSource.ts`(IndexedDB), `src/local/`(Dexie 저장소, 분석 작업 따라가기 `analyze.ts`, 붙여넣은 댓글 나누기 `paste.ts`), `src/components/ModelCompare.tsx`(AI 비교 표, local 모드), `src/components/charts.tsx`(Recharts 차트), `src/pages/`(로그인, 사이트 목록, 대시보드, 직접 붙여넣기, 사람 검토, 법적 검토, 모델 품질).
