-- flow-clone 스키마 = 조사노트.md Phase C "추정 ERD"를 그대로 옮긴 것.
-- 각 테이블 주석의 flow 이름은 네트워크 관찰 기반 "추정"이며 실제 스키마가 아니다.
-- DB는 전부 [TEST] 시드라 지우고 다시 만들어도 된다 — 마이그레이션 대신 이 파일 하나로 스키마 전체를 정의한다.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS USER (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    email         TEXT UNIQUE,
    profile_color TEXT NOT NULL DEFAULT '#8f9bb3'
);

CREATE TABLE IF NOT EXISTS PROJECT (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    descr      TEXT NOT NULL DEFAULT '',
    home_tab   TEXT NOT NULL DEFAULT 'feed',
    is_public  INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- flow 추정: SENDIENCE(참여자)
CREATE TABLE IF NOT EXISTS PROJECT_MEMBER (
    project_id INTEGER NOT NULL REFERENCES PROJECT(id),
    user_id    INTEGER NOT NULL REFERENCES USER(id),
    role       TEXT NOT NULL DEFAULT 'member',
    PRIMARY KEY (project_id, user_id)
);

-- flow 추정: COLABO2_COMMT — 핵심 발견 ①
-- 글/업무/일정/할일/투표가 전부 이 "단일 테이블 + type 구분자"에 저장된다.
-- start_date: 업무의 "시작일"만 담는 네이티브 컬럼. 마감일처럼 COLUMN_DEF/COLUMN_DATA(EAV)로도 만들 수 있었지만,
--   프로젝트 기본 업무항목 개수(4개 고정 — tests/smoke.py 회귀)를 건드리지 않기 위해 여기 네이티브 컬럼으로 뺐다.
-- updated_at: "수정일" 표시용. 게시물 자체 편집뿐 아니라 업무 속성(COLUMN_DATA)·담당자 변경 때도 갱신한다(= "이 업무 마지막으로 손댄 시각").
CREATE TABLE IF NOT EXISTS POST (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id     INTEGER NOT NULL REFERENCES PROJECT(id),
    author_id      INTEGER NOT NULL REFERENCES USER(id),
    type           TEXT NOT NULL CHECK (type IN ('post','task','schedule','todo','vote')),
    title          TEXT NOT NULL,
    body           TEXT NOT NULL DEFAULT '',
    parent_post_id INTEGER REFERENCES POST(id),   -- 하위업무(self-FK)
    seq_no         INTEGER,                        -- 업무번호(프로젝트 내 순번, task만)
    start_date     TEXT,                           -- 업무 "시작일"(task만, YYYY-MM-DD)
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- flow 추정: REMARK — 핵심 발견 ③
-- 댓글은 게시물(COMMT)과 별도 테이블이며, parent_remark_id self-FK로 대댓글.
CREATE TABLE IF NOT EXISTS REMARK (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id          INTEGER NOT NULL REFERENCES POST(id),
    parent_remark_id INTEGER REFERENCES REMARK(id),
    author_id        INTEGER NOT NULL REFERENCES USER(id),
    body             TEXT NOT NULL,
    created_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- flow 추정: 업무항목 정의("상태 편집"·"업무항목 설정" UI 관찰) — 핵심 발견 ②
-- 업무 속성은 POST의 고정 컬럼이 아니라 프로젝트별 동적 컬럼 정의.
CREATE TABLE IF NOT EXISTS COLUMN_DEF (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES PROJECT(id),
    name       TEXT NOT NULL,
    type       TEXT NOT NULL CHECK (type IN ('status','date','priority','progress','text')),
    options    TEXT,                               -- JSON: 선택지·색 (status/priority)
    sort_order INTEGER NOT NULL DEFAULT 0
);

-- flow 추정: COLUMN_DATA (상태 변경 = ACT_COLUMN_DATA_U001 관찰) — EAV의 값 쪽.
CREATE TABLE IF NOT EXISTS COLUMN_DATA (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id       INTEGER NOT NULL REFERENCES POST(id),
    column_def_id INTEGER NOT NULL REFERENCES COLUMN_DEF(id),
    value         TEXT,
    UNIQUE (post_id, column_def_id)
);

-- 담당자 M:N — 일정의 "참석자"도 이 테이블을 그대로 재사용한다(작성자는 참석자로 기본 포함).
CREATE TABLE IF NOT EXISTS POST_ASSIGNEE (
    post_id INTEGER NOT NULL REFERENCES POST(id),
    user_id INTEGER NOT NULL REFERENCES USER(id),
    PRIMARY KEY (post_id, user_id)
);

-- flow 추정: 일정(POST.type='schedule') 전용 값 1:1 확장 — 조사노트 Phase E flowcap_15 모달 관찰.
-- 시작~종료(기본값=현재 시각)·하루 종일·장소·미리 알림(기본 "10분 전"). 참석자는 POST_ASSIGNEE 재사용이라 여기 없음.
CREATE TABLE IF NOT EXISTS SCHEDULE_DETAIL (
    post_id    INTEGER PRIMARY KEY REFERENCES POST(id),
    start_at   TEXT NOT NULL,                       -- YYYY-MM-DD HH:MM(:SS)
    end_at     TEXT NOT NULL,
    all_day    INTEGER NOT NULL DEFAULT 0,           -- 0/1
    location   TEXT NOT NULL DEFAULT '',
    remind_min INTEGER NOT NULL DEFAULT 10           -- 미리 알림, 분 단위. 기본 10분 전
);

-- flow 추정: 투표(POST.type='vote') 설정 1:1 확장 — flowcap_17 모달 관찰(마감일·복수선택·익명 토글).
CREATE TABLE IF NOT EXISTS VOTE_DETAIL (
    post_id      INTEGER PRIMARY KEY REFERENCES POST(id),
    close_at     TEXT,                               -- 투표 마감일(NULL=미설정)
    multi_select INTEGER NOT NULL DEFAULT 0,          -- 복수 선택 허용
    anonymous    INTEGER NOT NULL DEFAULT 0           -- 익명 투표
);

-- flow 추정: 투표 항목 — 텍스트/날짜 타입, 프로젝트원이 여러 개 추가.
CREATE TABLE IF NOT EXISTS VOTE_ITEM (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id    INTEGER NOT NULL REFERENCES POST(id),
    label      TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0
);

-- 게시물 반응(게시물×사용자) — 좋아요·읽음. flowcap_12 액션바("좋아요·읽음 N") 대응.
-- kind로 좋아요/읽음을 한 테이블에 같이 두는 이유: 둘 다 "이 사람이 이 글에 뭘 했다" 같은 모양의 사실이라 EAV처럼 한 축(kind)만 다르다.
CREATE TABLE IF NOT EXISTS POST_REACTION (
    post_id    INTEGER NOT NULL REFERENCES POST(id),
    user_id    INTEGER NOT NULL REFERENCES USER(id),
    kind       TEXT NOT NULL CHECK (kind IN ('like','read')),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (post_id, user_id, kind)
);

-- 알림 — 담당자 지정·담당 업무 댓글 두 경로에서 생성(main.py 알림 생성 규칙 참고).
-- user_id = 받는 사람, actor_id = 유발한 사람(자기 자신 지정은 애초에 생성 안 함). body = 렌더용 완성 문장.
CREATE TABLE IF NOT EXISTS NOTIFICATION (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES USER(id),
    actor_id   INTEGER NOT NULL REFERENCES USER(id),
    type       TEXT NOT NULL CHECK (type IN ('assign','remark')),
    post_id    INTEGER NOT NULL REFERENCES POST(id),
    body       TEXT NOT NULL,
    is_read    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 게시물 활동 기록 — 실물 관찰(채점/모바일비교.md: "상태 변경이 활동 기록으로 피드에 남음") 재현.
-- 댓글(REMARK)과 별도 테이블이라 댓글 수 집계(REMARK COUNT)에 안 섞인다 — 상세·피드 카드에 회색 줄로만 얹는다.
CREATE TABLE IF NOT EXISTS POST_ACTIVITY (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id    INTEGER NOT NULL REFERENCES POST(id),
    actor_id   INTEGER NOT NULL REFERENCES USER(id),
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 폰 알림(웹 푸시) 구독 — 사용자 1인이 기기/브라우저별로 여러 행을 가질 수 있다.
-- endpoint가 그 기기·브라우저 조합을 유일하게 식별(브라우저가 주는 값) — 같은 endpoint 재등록은 user_id만 갱신.
CREATE TABLE IF NOT EXISTS PUSH_SUBSCRIPTION (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES USER(id),
    endpoint   TEXT NOT NULL UNIQUE,
    p256dh     TEXT NOT NULL,
    auth       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 초대 링크 — 지인 1인 실사용 데모(MVP)용. 토큰 1개 = 프로젝트 1개 초대, 생성+7일 만료, 1회용(used_at로 소진 표시).
CREATE TABLE IF NOT EXISTS INVITE (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    token      TEXT NOT NULL UNIQUE,
    project_id INTEGER NOT NULL REFERENCES PROJECT(id),
    created_by INTEGER NOT NULL REFERENCES USER(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    expires_at TEXT NOT NULL,
    used_at    TEXT,
    used_by    INTEGER REFERENCES USER(id)
);

-- ---------- 인덱스 — 시범 5인 동시 사용 대비. 전부 main.py가 가장 자주 필터링하는 컬럼.
-- (프로젝트별 게시물 나열/업무별 EAV·댓글 조회/사용자별 안 읽은 알림 집계/업무별 활동 기록 조회) ----------
CREATE INDEX IF NOT EXISTS idx_post_project_id ON POST(project_id);
CREATE INDEX IF NOT EXISTS idx_column_data_post_id ON COLUMN_DATA(post_id);
CREATE INDEX IF NOT EXISTS idx_remark_post_id ON REMARK(post_id);
CREATE INDEX IF NOT EXISTS idx_notification_user_id_is_read ON NOTIFICATION(user_id, is_read);
CREATE INDEX IF NOT EXISTS idx_post_activity_post_id ON POST_ACTIVITY(post_id);
