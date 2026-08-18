# -*- coding: utf-8 -*-
"""슬라이스별 스모크 테스트 — 서버가 떠 있는 상태에서 실행: .venv/Scripts/python tests/smoke.py
셸 인코딩을 타지 않도록 전 요청을 파이썬(urllib, UTF-8 고정)으로 보낸다.
"""
import sqlite3
import sys
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "http://localhost:8010"
DB = Path(__file__).resolve().parent.parent / "flow.db"
PASS, FAIL = [], []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """303을 따라가지 않고 그대로 받는다 — 앱이 실제로 뭘 응답했는지 검증하기 위함."""
    def redirect_request(self, *args, **kwargs):
        return None


urllib.request.install_opener(urllib.request.build_opener(NoRedirect))


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  OK " if cond else "  FAIL ") + name + ((" — " + detail) if detail and not cond else ""))


def req(method, path, data=None):
    """303 리다이렉트는 성공으로 간주하고 따라가지 않는다."""
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    r = urllib.request.Request(BASE + path, data=body, method=method)
    if body:
        r.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(r) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def cleanup():
    """이 스크립트가 남긴 [SMOKE] 데이터 제거(반복 실행 대비)."""
    con = db()
    ids = [r["id"] for r in con.execute("SELECT id FROM POST WHERE title LIKE '[SMOKE]%'")]
    for pid in ids:
        con.execute("DELETE FROM COLUMN_DATA WHERE post_id=?", (pid,))
        con.execute("DELETE FROM POST_ASSIGNEE WHERE post_id=?", (pid,))
        con.execute("DELETE FROM REMARK WHERE post_id=?", (pid,))
        con.execute("DELETE FROM POST WHERE id=?", (pid,))
    con.execute("DELETE FROM REMARK WHERE body LIKE '[SMOKE]%'")
    con.commit()
    con.close()


print("슬라이스 1 — 구동")
s, html = req("GET", "/")
check("메인 200", s == 200)
check("시드 프로젝트 렌더", "[TEST] 신제품 런칭 준비" in html)

print("슬라이스 2 — 피드 (단일 POST 테이블 + type)")
cleanup()
s, _ = req("POST", "/projects/1/posts",
           {"type": "task", "title": "[SMOKE] 한글 업무 확인", "body": "스모크"})
check("업무 작성 303", s == 303)
con = db()
row = con.execute("SELECT * FROM POST WHERE title='[SMOKE] 한글 업무 확인'").fetchone()
check("한글 제목 무손실 저장", row is not None)
smoke_id = row["id"] if row else None
check("seq_no 자동 부여", row is not None and row["seq_no"] is not None)
sdef = con.execute("SELECT id FROM COLUMN_DEF WHERE project_id=1 AND type='status'").fetchone()["id"]
val = con.execute("SELECT value FROM COLUMN_DATA WHERE post_id=? AND column_def_id=?",
                  (smoke_id, sdef)).fetchone() if smoke_id else None
check("새 업무 기본 상태 = 대기 (EAV 행 자동 생성)", val is not None and val["value"] == "대기")
s, _ = req("POST", "/projects/1/posts", {"type": "hack", "title": "x"})
check("잘못된 type 거부(400)", s == 400)
s, html = req("GET", "/projects/1")
check("피드에 새 업무 노출", s == 200 and "[SMOKE] 한글 업무 확인" in html)
con.close()

print("슬라이스 2b — 하위업무 (POST self-FK)")
s, _ = req("POST", "/projects/1/posts",
           {"type": "task", "title": "[SMOKE] 하위업무", "parent_post_id": str(smoke_id), "back": "post"})
check("하위업무 생성 303", s == 303)
con = db()
sub = con.execute("SELECT parent_post_id FROM POST WHERE title='[SMOKE] 하위업무'").fetchone()
check("parent_post_id self-FK 연결", sub is not None and sub["parent_post_id"] == smoke_id)
con.close()

print("슬라이스 3 — 댓글 (별도 REMARK + self-FK 대댓글)")
s, _ = req("POST", f"/posts/{smoke_id}/remarks", {"body": "[SMOKE] 첫 댓글"})
check("댓글 작성 303", s == 303)
con = db()
r1 = con.execute("SELECT id FROM REMARK WHERE body='[SMOKE] 첫 댓글'").fetchone()
check("댓글이 REMARK 테이블에 저장", r1 is not None)
s, _ = req("POST", f"/posts/{smoke_id}/remarks",
           {"body": "[SMOKE] 대댓글", "parent_remark_id": str(r1["id"])})
check("대댓글 작성 303", s == 303)
child = con.execute("SELECT parent_remark_id FROM REMARK WHERE body='[SMOKE] 대댓글'").fetchone()
check("대댓글 self-FK 연결", child is not None and child["parent_remark_id"] == r1["id"])
s, _ = req("POST", f"/posts/{smoke_id}/remarks", {"body": "x", "parent_remark_id": "99999"})
check("남의/없는 부모 댓글 거부(400)", s == 400)
s, html = req("GET", f"/posts/{smoke_id}")
check("상세 화면에 댓글·대댓글 렌더", "[SMOKE] 첫 댓글" in html and "[SMOKE] 대댓글" in html)
con.close()

print("슬라이스 4 — 보드 (드래그 = EAV upsert/삭제)")
s, html = req("GET", "/projects/1/board")
check("보드 200 + 4개 상태 컬럼", s == 200 and all(c in html for c in ["대기", "진행", "피드백", "완료"]))
s, _ = req("POST", f"/posts/{smoke_id}/columns/{sdef}", {"value": "완료"})
check("상태 변경(upsert) 204", s == 204)
con = db()
v = con.execute("SELECT value FROM COLUMN_DATA WHERE post_id=? AND column_def_id=?",
                (smoke_id, sdef)).fetchone()
check("COLUMN_DATA 값 = 완료", v is not None and v["value"] == "완료")
s, _ = req("POST", f"/posts/{smoke_id}/columns/{sdef}", {"value": "없는상태"})
check("선택지에 없는 값 거부(400)", s == 400)
s, _ = req("POST", f"/posts/{smoke_id}/columns/{sdef}", {"value": ""})
v = con.execute("SELECT value FROM COLUMN_DATA WHERE post_id=? AND column_def_id=?",
                (smoke_id, sdef)).fetchone()
check("빈 값 = EAV 행 삭제(미지정)", s == 204 and v is None)
con.close()

print("슬라이스 4b — 교차 프로젝트 가드")
s, _ = req("POST", "/projects", {"title": "[SMOKE] 두번째 프로젝트", "descr": ""})
check("프로젝트 생성 303 (+기본 업무항목)", s == 303)
con = db()
p2 = con.execute("SELECT id FROM PROJECT WHERE title='[SMOKE] 두번째 프로젝트'").fetchone()["id"]
ndef = con.execute("SELECT COUNT(*) c FROM COLUMN_DEF WHERE project_id=?", (p2,)).fetchone()["c"]
check("기본 업무항목 4개 자동 세팅", ndef == 4)
s, _ = req("POST", "/projects/%d/posts" % p2, {"type": "task", "title": "[SMOKE] P2 업무"})
t2 = con.execute("SELECT id FROM POST WHERE title='[SMOKE] P2 업무'").fetchone()["id"]
s, _ = req("POST", f"/posts/{t2}/columns/{sdef}", {"value": "완료"})
check("다른 프로젝트 컬럼 정의 거부(400)", s == 400)
con.close()

print("슬라이스 4c — 보드 빠른추가 (컬럼 상태로 생성)")
s, _ = req("POST", "/projects/1/posts",
           {"type": "task", "title": "[SMOKE] 보드 빠른추가", "status": "진행", "back": "board"})
check("빠른추가 303", s == 303)
con = db()
qa = con.execute("SELECT id FROM POST WHERE title='[SMOKE] 보드 빠른추가'").fetchone()
v = con.execute("SELECT value FROM COLUMN_DATA WHERE post_id=? AND column_def_id=?",
                (qa["id"], sdef)).fetchone() if qa else None
check("생성 상태 = 해당 컬럼(진행)", v is not None and v["value"] == "진행")
con.close()

print("슬라이스 5 — EAV 검증 화면")
s, _ = req("POST", f"/posts/{smoke_id}/columns/{sdef}", {"value": "피드백"})
s, html = req("GET", "/projects/1/eav")
check("EAV 화면 200", s == 200)
check("피벗에 방금 값 반영", "[SMOKE] 한글 업무 확인" in html and "피드백" in html)
check("실행 SQL 노출", "MAX(CASE WHEN" in html)

print()
print(f"결과: PASS {len(PASS)} / FAIL {len(FAIL)}")
if FAIL:
    print("실패 항목:", ", ".join(FAIL))
sys.exit(1 if FAIL else 0)
