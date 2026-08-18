# flow-clone

협업툴 **flow(플로우, flow.team)** 를 정밀 조사하고, 그 핵심 구조를 AI 주도로 재현한 최소 클론 실험.
**수익화하지 않음 — 개인 포트폴리오.** 조사 노트와 원 서비스 화면 캡처는 제3자 서비스 내용이라 이 저장소에 넣지 않았습니다.

## 실행 (Windows)

```
run.bat
```

첫 실행이 가상환경 생성 + 의존성 설치까지 합니다. 이후 브라우저에서 http://localhost:8010
(중지: Ctrl+C. 데이터는 `flow.db` 파일 하나 — 지우면 초기 시드로 리셋)

## 무엇을 검증하나 — 조사 발견 ↔ 구현 대응

flow를 네트워크 탭으로 관찰해 얻은 **추정** 구조 3가지를 실제 돌아가는 코드로 재현한다:

| 조사 발견 (네트워크 탭 관찰) | 구현 위치 | 눈으로 확인 |
|---|---|---|
| ① 글·업무·일정·할일·투표 = **단일 COMMT 테이블 + type** (관찰: 모두 `COLABO2_COMMT_C101`) | `app/schema.sql` POST | 피드에서 5유형 작성 → 한 테이블에 쌓임 |
| ② 업무 속성(상태 등) = **동적 컬럼 EAV** (관찰: 상태 변경 = `ACT_COLUMN_DATA_U001`) | `COLUMN_DEF`/`COLUMN_DATA` | 보드 드래그 → **EAV 검증 탭**에서 원본 행 변화 확인 |
| ③ 댓글 = **별도 REMARK 테이블 + self-FK 대댓글** | `app/schema.sql` REMARK | 게시물 상세에서 댓글·답글 |

프론트는 서버 렌더(Jinja2) + SortableJS 드래그만 사용 — 검증 대상이 화면이 아니라 데이터 구조이기 때문.

## 화면

![EAV 검증 탭: 업무 속성이 별도 표(COLUMN_DATA)에서 피벗되어 나온다](docs/flow-eav.png)

![업무 보드: 드래그하면 COLUMN_DATA 행이 바뀐다](docs/flow-board.png)

## 구조

```
app/
  schema.sql   추정 ERD를 그대로 옮긴 스키마 (flow 추정 명칭 주석 포함)
  db.py        SQLite 연결·기본 업무항목 세팅 (ORM 없이 날 SQL)
  seed.py      [TEST] 시드 — 첫 실행 시 자동 주입 (EAV 희소값 포함)
  main.py      FastAPI 서버 (API 문서 = /docs)
  templates/   피드 · 업무 보드 · EAV 검증 · 게시물 상세
flow.db        데이터 (SQLite 파일 하나)
```

## 제작 방식

조사·설계·구현을 AI(Claude Code)가 주도하고, 소유자가 방향 결정·검증을 담당.
기술 스택은 다중 에이전트 + 타사 모델(Gemini) 블라인드 토론으로 편향 점검 후 확정
(평결: 부분 수정 — 드래그 보드·EAV 검증 화면 보강이 그 결과물).
