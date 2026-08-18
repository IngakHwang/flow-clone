"""SQLite 연결·초기화. ORM 없이 표준 sqlite3 — 스키마 자체가 검증 대상이라 SQL을 날것으로 유지한다."""
import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "flow.db"
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

# flow 기본 업무항목(관찰: 새 프로젝트에 상태/담당자/마감일 등이 기본 세팅됨)의 최소 재현
DEFAULT_COLUMNS = [
    ("상태", "status", json.dumps([  # 실물 관찰(flowcap_04): 새 업무 기본 상태 = "대기"
        {"name": "대기", "color": "#5798d8"},  # 실물 관찰(채점/assets/image-20260723204027723.png): 하늘색 계열 — 기존 회색은 오정합이었음
        {"name": "진행", "color": "#2f9e44"},  # 실물 관찰(flowcap_13/flowcap_12 픽셀 대조): 초록 계열 — 기존 파랑은 오정합이었음
        {"name": "피드백", "color": "#f2a600"},
        {"name": "완료", "color": "#00b383"},
    ], ensure_ascii=False)),
    ("마감일", "date", None),
    ("우선순위", "priority", json.dumps([
        {"name": "낮음", "color": "#8f9bb3"},
        {"name": "보통", "color": "#3366ff"},
        {"name": "높음", "color": "#f2a600"},
        {"name": "긴급", "color": "#e5484d"},
    ], ensure_ascii=False)),
    ("진척도", "progress", None),
]


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    # 동시 사용자 5명(시범 사용) 대비 — 다른 연결이 쓰기 중이어도 곧바로 "database is locked"로
    # 죽지 않고 최대 3초 재시도 대기 후 실패한다.
    con.execute("PRAGMA busy_timeout = 3000")
    return con


def init() -> None:
    con = connect()
    con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    # journal_mode는 DB 파일 자체의 속성이라 매 연결마다 다시 설정할 필요는 없지만, 서버 기동 시
    # 1회 확실히 WAL로 세팅해 둔다 — 읽기(피드·보드 등)와 쓰기(댓글·상태 변경 등)가 동시 사용자 여럿에서도
    # 서로 안 막게(WAL은 리더가 라이터를 안 막고, 라이터도 리더를 안 막는다).
    con.execute("PRAGMA journal_mode = WAL")
    con.commit()
    con.close()


def create_default_columns(con: sqlite3.Connection, project_id: int) -> None:
    for order, (name, ctype, options) in enumerate(DEFAULT_COLUMNS):
        con.execute(
            "INSERT INTO COLUMN_DEF (project_id, name, type, options, sort_order) VALUES (?,?,?,?,?)",
            (project_id, name, ctype, options, order),
        )
