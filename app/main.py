"""flow-clone 서버 — 조사노트.md의 추정 구조 3가지를 실제로 돌려 검증하는 실험체.
① POST 단일 테이블 + type  ② COLUMN_DEF/COLUMN_DATA EAV  ③ REMARK 분리 + 대댓글

P0 라운드에서 main.py는 이 파일 하나가 전부 소유한다(A~D는 템플릿·CSS만 만짐) — 그래서
뒤에 투입되는 에이전트가 화면만 채울 수 있도록, 새 화면이 필요로 하는 실제 쿼리도 여기서 미리 준비해 둔다.
"""
import calendar as calmod
import json
import secrets
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, push
from .seed import seed_if_empty

BASE = Path(__file__).resolve().parent

POST_TYPES = {"post": "글", "task": "업무", "schedule": "일정", "todo": "할 일", "vote": "투표"}  # 표시 라벨 — 실물 flow 표기("할 일")
TYPE_COLORS = {"post": "#5b6b8c", "task": "#3366ff", "schedule": "#00b383",
               "todo": "#f2a600", "vote": "#a855f7"}

# 아바타 8색 팔레트 — style.css :root의 --avatar-1~8과 반드시 같은 값(초대 참여자 색 자동 배정용).
AVATAR_PALETTE = ["#3366ff", "#12b886", "#f2a600", "#e5484d", "#a855f7", "#0ea5e9", "#ec4899", "#b45309"]
INVITE_TTL_DAYS = 7
NAME_MAX_LEN = 20

# /notready/{name} 안내 화면용 한글 라벨. 목록에 없는 name이 와도 그 이름 그대로 보여주고 절대 죽지 않는다
# — B~D가 새 버튼을 추가하며 새 name을 쓰더라도(예: 필터·그룹화) 이 파일을 다시 고칠 필요가 없게.
NOTREADY_LABELS = {
    "wiki": "위키", "calendar": "캘린더", "drive": "드라이브", "okr": "OKR", "insight": "인사이트",
    "bookmark": "북마크", "remind": "다시 알림", "repattern": "Repattern AI",
    "format": "서식", "attach": "첨부", "location": "위치", "draft": "임시저장",
    "filter": "필터", "group": "그룹화", "hide": "숨김", "settings": "설정",
    "chat": "채팅", "video": "화상회의", "org": "조직도",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init()
    seed_if_empty()
    yield


app = FastAPI(title="flow-clone", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")
templates.env.globals.update(POST_TYPES=POST_TYPES, TYPE_COLORS=TYPE_COLORS, INVITE_TTL_DAYS=INVITE_TTL_DAYS)


@app.get("/sw.js")
def service_worker():
    """서비스 워커는 루트 경로(/sw.js)로 내줘야 스코프가 사이트 전체가 된다 —
    /static/sw.js로 마운트된 경로로 등록하면 스코프가 /static/ 밑으로 좁아져 push 이벤트를 못 받는 화면이 생긴다."""
    return FileResponse(BASE / "static" / "sw.js", media_type="application/javascript")


def current_user(request: Request, con):
    uid = request.cookies.get("uid")
    me = None
    if uid and uid.isdigit():
        me = con.execute("SELECT * FROM USER WHERE id=?", (int(uid),)).fetchone()
    if me is None:
        me = con.execute("SELECT * FROM USER ORDER BY id LIMIT 1").fetchone()
    users = con.execute("SELECT * FROM USER ORDER BY id").fetchall()
    return me, users


def base_ctx(request: Request, con):
    """전 페이지 공통 컨텍스트 — 좌측 사이드바(프로젝트 내비)·상단바 알림 뱃지용."""
    me, users = current_user(request, con)
    nav_projects = con.execute("SELECT id, title FROM PROJECT ORDER BY id").fetchall()
    unread_count = unread_notification_count(con, me["id"]) if me else 0
    return {"me": me, "users": users, "nav_projects": nav_projects, "unread_count": unread_count}


def project_members(con, pid: int):
    return con.execute(
        "SELECT u.* FROM PROJECT_MEMBER m JOIN USER u ON u.id = m.user_id WHERE m.project_id=?",
        (pid,)).fetchall()


def get_project(con, pid: int):
    p = con.execute("SELECT * FROM PROJECT WHERE id=?", (pid,)).fetchone()
    if p is None:
        raise HTTPException(404, "프로젝트 없음")
    return p


def status_def(con, pid: int):
    """프로젝트의 status형 동적 컬럼 정의( + 선택지 파싱)."""
    d = con.execute(
        "SELECT * FROM COLUMN_DEF WHERE project_id=? AND type='status' ORDER BY sort_order LIMIT 1",
        (pid,)).fetchone()
    options = json.loads(d["options"]) if d and d["options"] else []
    return d, options


def touch_post(con, post_id: int) -> None:
    """업무 속성(EAV)·담당자 변경 때 POST.updated_at을 갱신 — 업무 표의 "수정일" 컬럼용."""
    con.execute("UPDATE POST SET updated_at=datetime('now','localtime') WHERE id=?", (post_id,))


# ---------- 알림(NOTIFICATION)·활동 기록(POST_ACTIVITY) 공용 도우미 ----------
# 담당자 지정·댓글이 일어나는 모든 경로(레거시 폼 라우트 + /api/*)가 이 함수들을 공통으로 쓴다.

def create_notification(con, user_id: int, actor_id: int, type_: str, post_id: int, body: str) -> None:
    con.execute(
        "INSERT INTO NOTIFICATION (user_id, actor_id, type, post_id, body) VALUES (?,?,?,?,?)",
        (user_id, actor_id, type_, post_id, body))
    # 알림 행을 만든 직후 실제 폰 푸시까지 시도 — 실패해도 이 요청(담당자 지정·댓글 등)은 절대 안 깨진다.
    try:
        push.notify_user(con, user_id, "flow-clone", body, f"/posts/{post_id}")
    except Exception:
        pass


def assign_user_to_post(con, post_id: int, actor_id: int, actor_name: str, user_id: int) -> bool:
    """POST_ASSIGNEE에 담당자(일정이면 참석자)를 추가 — 이미 담당 중이면 조용히 무시(INSERT OR IGNORE).
    "새로" 추가됐고 자기 자신을 지정한 게 아니면 그 사람에게 알림 1건을 만든다."""
    cur = con.execute("INSERT OR IGNORE INTO POST_ASSIGNEE (post_id, user_id) VALUES (?,?)", (post_id, user_id))
    newly_assigned = cur.rowcount > 0
    if newly_assigned and user_id != actor_id:
        create_notification(con, user_id, actor_id, "assign", post_id,
                            f"{actor_name}님이 회원님을 담당자로 지정했습니다")
    return newly_assigned


def notify_assignees_for_remark(con, post_id: int, actor_id: int, actor_name: str) -> None:
    """내가 담당자인 업무에 댓글·답글이 달리면 담당자 전원에게 알림(댓글 쓴 본인 제외)."""
    assignees = con.execute("SELECT user_id FROM POST_ASSIGNEE WHERE post_id=?", (post_id,)).fetchall()
    for a in assignees:
        if a["user_id"] == actor_id:
            continue
        create_notification(con, a["user_id"], actor_id, "remark", post_id,
                            f"{actor_name}님이 담당 업무에 댓글을 남겼습니다")


def unread_notification_count(con, user_id: int) -> int:
    return con.execute(
        "SELECT COUNT(*) c FROM NOTIFICATION WHERE user_id=? AND is_read=0", (user_id,)).fetchone()["c"]


def set_column_value(con, post_id: int, def_id: int, value: str, actor_id: int = None) -> None:
    """flow 추정 대응: ACT_COLUMN_DATA_U001 — 상태 등 동적 컬럼 값 변경(EAV upsert).
    레거시 폼 라우트(/posts/{id}/columns/{def_id})와 JSON API 라우트가 공통으로 쓰는 검증+반영 로직.
    빈 값 = 해당 EAV 행 삭제(보드의 '미지정'으로 이동). 커밋은 호출부 책임.
    actor_id를 주고 이 컬럼이 '상태'형이며 값이 실제로 바뀌면 POST_ACTIVITY(활동 기록) 1건을 남긴다."""
    row = con.execute(
        """SELECT p.project_id AS p_pid, d.project_id AS d_pid, d.type, d.options
           FROM POST p, COLUMN_DEF d WHERE p.id=? AND d.id=?""", (post_id, def_id)).fetchone()
    if row is None or row["p_pid"] != row["d_pid"]:
        raise HTTPException(400, "게시물과 컬럼 정의의 프로젝트가 다름")
    value = (value or "").strip()
    if row["type"] in ("status", "priority") and value:
        allowed = {o["name"] for o in json.loads(row["options"] or "[]")}
        if value not in allowed:
            raise HTTPException(400, "선택지에 없는 값")
    if row["type"] == "progress" and value:
        if not value.isdigit() or not (0 <= int(value) <= 100):
            raise HTTPException(400, "진척도는 0~100 정수")
    old = con.execute(
        "SELECT value FROM COLUMN_DATA WHERE post_id=? AND column_def_id=?", (post_id, def_id)).fetchone()
    old_value = old["value"] if old else None
    if value == "":
        con.execute("DELETE FROM COLUMN_DATA WHERE post_id=? AND column_def_id=?", (post_id, def_id))
    else:
        con.execute(
            """INSERT INTO COLUMN_DATA (post_id, column_def_id, value) VALUES (?,?,?)
               ON CONFLICT (post_id, column_def_id) DO UPDATE SET value=excluded.value""",
            (post_id, def_id, value))
    touch_post(con, post_id)
    if actor_id is not None and row["type"] == "status" and old_value != value:
        # 유니코드 화살표 문자는 기준표.md [자동] 검사가 "글자로 그린 아이콘"으로 오탐하므로 ASCII 표기로 대체.
        body = f"'{old_value or '미지정'}' -> '{value or '미지정'}' 상태를 변경하였습니다"
        con.execute("INSERT INTO POST_ACTIVITY (post_id, actor_id, body) VALUES (?,?,?)",
                    (post_id, actor_id, body))


def parse_date(s):
    """'YYYY-MM-DD...' 접두만 보고 date로. 못 읽으면 None — 간트 바 계산에서 그 업무는 그냥 제외."""
    if not s:
        return None
    try:
        return date(int(s[0:4]), int(s[5:7]), int(s[8:10]))
    except (ValueError, IndexError, TypeError):
        return None


def with_gantt_bars(tasks, today: date):
    """간트차트 "기간 자리의 띠" 간단판 — 전체 구간(오늘 기준 -7 ~ +30일과 실제 업무 날짜 중 더 넓은 쪽)을
    0~100%로 놓고 각 업무의 시작~마감을 백분율로 미리 계산해 둔다.
    거기에 더해 실물(월 헤더 + 일 단위 눈금)을 그릴 수 있도록 날짜 눈금(day_ticks)·월 구간(month_ticks)과
    창의 시작·끝 날짜도 같이 계산해 넘긴다 — 템플릿은 그 눈금 위에 막대를 얹기만 하면 된다."""
    window_start, window_end = today - timedelta(days=7), today + timedelta(days=30)
    parsed = []
    for t in tasks:
        s = parse_date(t["start_date"]) if "start_date" in t.keys() else None
        e = parse_date(t["due"]) if "due" in t.keys() else None
        if s and e and e < s:
            s, e = e, s
        s = s or e
        e = e or s
        parsed.append((t, s, e))
    real_dates = [d for _, s, e in parsed for d in (s, e) if d]
    lo = min([window_start] + real_dates)
    hi = max([window_end] + real_dates)
    span_days = max((hi - lo).days, 1)
    out = []
    for t, s, e in parsed:
        row = dict(t)
        if s and e:
            left = max((s - lo).days, 0) / span_days * 100
            width = max(((e - s).days + 1) / span_days * 100, 100 / span_days)
            row["bar_left_pct"] = round(left, 2)
            row["bar_width_pct"] = round(min(width, 100 - left), 2)
        else:
            row["bar_left_pct"] = None
            row["bar_width_pct"] = None
        out.append(row)
    today_pct = round((today - lo).days / span_days * 100, 2)

    # 일 단위 눈금 — lo~hi 구간의 매일을 bar_left_pct와 같은 식(= (날짜-lo).days/span_days*100)으로 배치.
    # 이렇게 해야 위 막대 계산과 눈금이 정확히 같은 좌표계를 쓰게 되어, 막대가 항상 그 날짜의 눈금 아래 놓인다.
    day_ticks = []
    for d in range(span_days + 1):
        day = lo + timedelta(days=d)
        day_ticks.append({
            "iso": day.isoformat(),
            "label": f"{day.day:02d}",
            "pct": round(d / span_days * 100, 3),
            "is_weekend": day.weekday() >= 5,
            "is_sunday": day.weekday() == 6,
            "is_saturday": day.weekday() == 5,
            "is_today": day == today,
            "_ym": (day.year, day.month),
        })

    month_ticks = []
    for tk in day_ticks:
        if month_ticks and month_ticks[-1]["_ym"] == tk["_ym"]:
            month_ticks[-1]["_right"] = tk["pct"]
        else:
            y, m = tk["_ym"]
            month_ticks.append({"_ym": tk["_ym"], "label": f"{y}-{m:02d}", "left": tk["pct"], "_right": tk["pct"]})
    day_width_pct = round(100 / span_days, 3)
    for mt in month_ticks:
        mt["width"] = round(min(mt["_right"] + day_width_pct - mt["left"], 100 - mt["left"]), 3)
        del mt["_right"], mt["_ym"]
    for tk in day_ticks:
        del tk["_ym"]

    gantt_meta = {
        "window_start": lo.isoformat(), "window_end": hi.isoformat(),
        "day_ticks": day_ticks, "month_ticks": month_ticks, "day_width_pct": day_width_pct,
    }
    return out, today_pct, gantt_meta


def to_int_list(v) -> list:
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            pass
    return out


@app.get("/")
def index(request: Request):
    con = db.connect()
    ctx = base_ctx(request, con)
    projects = con.execute(
        """SELECT P.*, (SELECT COUNT(*) FROM POST WHERE project_id = P.id) AS n_posts,
                  (SELECT COUNT(*) FROM PROJECT_MEMBER WHERE project_id = P.id) AS n_members
           FROM PROJECT P ORDER BY P.id""").fetchall()
    today_iso = date.today().isoformat()
    # "오늘 할 일" 위젯 — 실물 flow 모바일 홈의 중심 위젯 재현(계획.md C절 근거).
    # 담당(POST_ASSIGNEE)인 업무 중 마감일(EAV "마감일")이 오늘이거나 지난 것만.
    today_rows = con.execute(
        """SELECT p.id, p.title, pr.id AS project_id, pr.title AS project_title,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.type='status') AS status,
                  (SELECT d.options FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.type='status') AS status_options,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.name='마감일') AS due
           FROM POST p JOIN PROJECT pr ON pr.id = p.project_id
                       JOIN POST_ASSIGNEE a ON a.post_id = p.id
           WHERE p.type='task' AND a.user_id = ?
             AND EXISTS (SELECT 1 FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                         WHERE cd.post_id=p.id AND d.name='마감일' AND cd.value <= ?)
           ORDER BY due ASC""", (ctx["me"]["id"], today_iso)).fetchall()
    con.close()
    today_tasks = []
    for t in today_rows:
        opts = json.loads(t["status_options"]) if t["status_options"] else []
        color = next((o["color"] for o in opts if o["name"] == t["status"]), "#8f9bb3")
        today_tasks.append({**dict(t), "status_color": color, "overdue": t["due"] < today_iso})
    return templates.TemplateResponse(request, "index.html", {
        **ctx, "projects": projects, "today_tasks": today_tasks, "today_iso": today_iso})


@app.post("/projects")
def create_project(request: Request, title: str = Form(...), descr: str = Form("")):
    con = db.connect()
    me, _ = current_user(request, con)
    pid = con.execute("INSERT INTO PROJECT (title, descr) VALUES (?,?)",
                      (title.strip(), descr.strip())).lastrowid
    con.execute("INSERT INTO PROJECT_MEMBER (project_id, user_id, role) VALUES (?,?, 'admin')",
                (pid, me["id"]))
    db.create_default_columns(con, pid)  # flow처럼 기본 업무항목(상태 등) 자동 세팅
    con.commit()
    con.close()
    return RedirectResponse(f"/projects/{pid}", status_code=303)


@app.get("/projects/{pid}")
def feed(request: Request, pid: int):
    con = db.connect()
    ctx = base_ctx(request, con)
    project = get_project(con, pid)
    sdef, soptions = status_def(con, pid)
    members = project_members(con, pid)
    posts = con.execute(
        """SELECT p.*, u.name AS author, u.profile_color AS author_color,
                  (SELECT COUNT(*) FROM REMARK r WHERE r.post_id = p.id) AS n_remarks,
                  (SELECT cd.value FROM COLUMN_DATA cd
                    WHERE cd.post_id = p.id AND cd.column_def_id = ?) AS status,
                  (SELECT COUNT(*) FROM POST_REACTION WHERE post_id=p.id AND kind='like') AS like_count,
                  (SELECT COUNT(*) FROM POST_REACTION WHERE post_id=p.id AND kind='read') AS read_count,
                  (SELECT COUNT(*) FROM POST_REACTION rr WHERE rr.post_id=p.id AND rr.kind='like'
                    AND rr.user_id = ?) AS liked_by_me,
                  sd.start_at AS sched_start, sd.end_at AS sched_end, sd.all_day AS sched_all_day,
                  sd.location AS sched_location, sd.remind_min AS sched_remind_min,
                  vd.close_at AS vote_close_at, vd.multi_select AS vote_multi_select,
                  vd.anonymous AS vote_anonymous
           FROM POST p JOIN USER u ON u.id = p.author_id
           LEFT JOIN SCHEDULE_DETAIL sd ON sd.post_id = p.id
           LEFT JOIN VOTE_DETAIL vd ON vd.post_id = p.id
           WHERE p.project_id = ? ORDER BY p.id DESC""",
        (sdef["id"] if sdef else -1, ctx["me"]["id"], pid)).fetchall()
    activity_rows = con.execute(
        """SELECT a.*, u.name AS actor, u.profile_color AS actor_color
           FROM POST_ACTIVITY a JOIN POST p ON p.id = a.post_id JOIN USER u ON u.id = a.actor_id
           WHERE p.project_id=? ORDER BY a.id""", (pid,)).fetchall()
    activities_by_post = {}
    for a in activity_rows:
        activities_by_post.setdefault(a["post_id"], []).append(a)
    con.close()
    status_colors = {o["name"]: o["color"] for o in soptions}
    return templates.TemplateResponse(request, "feed.html", {
        **ctx, "project": project, "posts": posts, "members": members,
        "status_colors": status_colors, "status_def": sdef, "status_options": soptions,
        "activities_by_post": activities_by_post, "tab": "feed"})


@app.post("/projects/{pid}/posts")
def create_post(request: Request, pid: int, type: str = Form(...),
                title: str = Form(...), body: str = Form(""),
                status: str = Form(""), back: str = Form(""),
                parent_post_id: str = Form("")):
    if type not in POST_TYPES:
        raise HTTPException(400, "알 수 없는 게시물 유형")
    con = db.connect()
    me, _ = current_user(request, con)
    get_project(con, pid)
    parent = int(parent_post_id) if parent_post_id.strip().isdigit() else None
    if parent is not None:  # 하위업무(self-FK)는 같은 프로젝트의 업무 밑에만
        ok = con.execute("SELECT id FROM POST WHERE id=? AND project_id=? AND type='task'",
                         (parent, pid)).fetchone()
        if ok is None:
            con.close()
            raise HTTPException(400, "부모 업무가 이 프로젝트에 없음")
    seq = None
    if type == "task":
        seq = con.execute(
            "SELECT COALESCE(MAX(seq_no), 0) + 1 AS n FROM POST WHERE project_id=? AND type='task'",
            (pid,)).fetchone()["n"]
    post_id = con.execute(
        "INSERT INTO POST (project_id, author_id, type, title, body, seq_no, parent_post_id) "
        "VALUES (?,?,?,?,?,?,?)",
        (pid, me["id"], type, title.strip(), body.strip(), seq, parent)).lastrowid
    if type == "task":  # flow 관찰: 새 업무는 기본 상태로 시작 (보드 빠른추가는 해당 컬럼 상태로)
        sdef, soptions = status_def(con, pid)
        if sdef and soptions:
            names = {o["name"] for o in soptions}
            init_status = status if status in names else soptions[0]["name"]
            con.execute(
                "INSERT INTO COLUMN_DATA (post_id, column_def_id, value) VALUES (?,?,?)",
                (post_id, sdef["id"], init_status))
    con.commit()
    con.close()
    dest = f"/projects/{pid}/board" if back == "board" else f"/projects/{pid}"
    if back == "post" and parent is not None:
        dest = f"/posts/{parent}"
    return RedirectResponse(dest, status_code=303)


@app.get("/posts/{post_id}")
def post_detail(request: Request, post_id: int):
    con = db.connect()
    ctx = base_ctx(request, con)
    post = con.execute(
        "SELECT p.*, u.name AS author, u.profile_color AS author_color "
        "FROM POST p JOIN USER u ON u.id = p.author_id WHERE p.id = ?", (post_id,)).fetchone()
    if post is None:
        con.close()
        raise HTTPException(404, "게시물 없음")
    project = get_project(con, post["project_id"])

    remarks = con.execute(
        "SELECT r.*, u.name AS author, u.profile_color AS author_color "
        "FROM REMARK r JOIN USER u ON u.id = r.author_id WHERE r.post_id=? ORDER BY r.id",
        (post_id,)).fetchall()
    roots = [r for r in remarks if r["parent_remark_id"] is None]
    children = {}
    for r in remarks:
        if r["parent_remark_id"] is not None:
            children.setdefault(r["parent_remark_id"], []).append(r)

    activities = con.execute(
        """SELECT a.*, u.name AS actor, u.profile_color AS actor_color
           FROM POST_ACTIVITY a JOIN USER u ON u.id = a.actor_id WHERE a.post_id=? ORDER BY a.id""",
        (post_id,)).fetchall()
    # 댓글(REMARK)과 활동 기록(POST_ACTIVITY)을 시간순으로 한 타임라인에 섞는다 — 댓글 수 집계(total_remarks)엔
    # roots/children만 쓰이므로(아래) 활동 기록은 카운트에 안 섞인다.
    timeline = sorted(
        [{"kind": "remark", "row": r} for r in roots] + [{"kind": "activity", "row": a} for a in activities],
        key=lambda x: (x["row"]["created_at"], x["row"]["id"]))

    defs = con.execute(
        "SELECT * FROM COLUMN_DEF WHERE project_id=? ORDER BY sort_order", (project["id"],)).fetchall()
    values = {r["column_def_id"]: r["value"] for r in con.execute(
        "SELECT column_def_id, value FROM COLUMN_DATA WHERE post_id=?", (post_id,))}
    defs_view = [{"id": d["id"], "name": d["name"], "type": d["type"],
                  "options": json.loads(d["options"]) if d["options"] else [],
                  "value": values.get(d["id"])} for d in defs]

    assignees = con.execute(
        "SELECT u.* FROM POST_ASSIGNEE a JOIN USER u ON u.id = a.user_id WHERE a.post_id=?",
        (post_id,)).fetchall()
    subtasks = con.execute(  # 하위업무(self-FK) — flow 상세 화면의 하위업무 섹션 재현용
        "SELECT id, title, seq_no FROM POST WHERE parent_post_id=? ORDER BY seq_no",
        (post_id,)).fetchall()
    parent = con.execute("SELECT id, title FROM POST WHERE id=?",
                         (post["parent_post_id"],)).fetchone() if post["parent_post_id"] else None

    # 일정/투표 전용 값 — flowcap_15·17 모달에서 저장한 값을 새로고침 후에도 보여주기 위한 컨텍스트.
    schedule = None
    if post["type"] == "schedule":
        sd = con.execute("SELECT * FROM SCHEDULE_DETAIL WHERE post_id=?", (post_id,)).fetchone()
        if sd:
            schedule = dict(sd)
    vote = None
    if post["type"] == "vote":
        vd = con.execute("SELECT * FROM VOTE_DETAIL WHERE post_id=?", (post_id,)).fetchone()
        items = con.execute(
            "SELECT * FROM VOTE_ITEM WHERE post_id=? ORDER BY sort_order", (post_id,)).fetchall()
        vote = {**(dict(vd) if vd else {}), "items": items}

    me, _ = current_user(request, con)
    con.execute("INSERT OR IGNORE INTO POST_REACTION (post_id, user_id, kind) VALUES (?,?,'read')",
                (post_id, me["id"]))  # 상세를 열면 "읽음" 처리 — 액션바 "읽음 N"의 근거
    like_count = con.execute(
        "SELECT COUNT(*) c FROM POST_REACTION WHERE post_id=? AND kind='like'", (post_id,)).fetchone()["c"]
    liked_by_me = con.execute(
        "SELECT 1 FROM POST_REACTION WHERE post_id=? AND user_id=? AND kind='like'",
        (post_id, me["id"])).fetchone() is not None
    read_count = con.execute(
        "SELECT COUNT(*) c FROM POST_REACTION WHERE post_id=? AND kind='read'", (post_id,)).fetchone()["c"]
    con.commit()
    con.close()
    return templates.TemplateResponse(request, "post_detail.html", {
        **ctx, "project": project, "post": post,
        "roots": roots, "children": children, "timeline": timeline, "defs": defs_view, "assignees": assignees,
        "subtasks": subtasks, "parent": parent, "schedule": schedule, "vote": vote,
        "like_count": like_count, "liked_by_me": liked_by_me, "read_count": read_count})


@app.post("/posts/{post_id}/remarks")
def add_remark(request: Request, post_id: int, body: str = Form(...),
               parent_remark_id: str = Form("")):
    con = db.connect()
    me, _ = current_user(request, con)
    post = con.execute("SELECT id FROM POST WHERE id=?", (post_id,)).fetchone()
    if post is None:
        con.close()
        raise HTTPException(404, "게시물 없음")
    parent = int(parent_remark_id) if parent_remark_id.strip().isdigit() else None
    if parent is not None:
        ok = con.execute("SELECT id FROM REMARK WHERE id=? AND post_id=?",
                         (parent, post_id)).fetchone()
        if ok is None:
            con.close()
            raise HTTPException(400, "부모 댓글이 이 게시물에 없음")
    con.execute("INSERT INTO REMARK (post_id, parent_remark_id, author_id, body) VALUES (?,?,?,?)",
                (post_id, parent, me["id"], body.strip()))
    notify_assignees_for_remark(con, post_id, me["id"], me["name"])
    con.commit()
    con.close()
    return RedirectResponse(f"/posts/{post_id}", status_code=303)


@app.post("/posts/{post_id}/columns/{def_id}")
def set_column(request: Request, post_id: int, def_id: int, value: str = Form("")):
    """flow 추정 대응: ACT_COLUMN_DATA_U001 — 상태 등 동적 컬럼 값 변경(EAV upsert).
    빈 값 = 해당 EAV 행 삭제(보드의 '미지정'으로 이동)."""
    con = db.connect()
    me, _ = current_user(request, con)
    try:
        set_column_value(con, post_id, def_id, value, actor_id=me["id"])
    except HTTPException:
        con.close()
        raise
    con.commit()
    con.close()
    return Response(status_code=204)


@app.post("/posts/{post_id}/assignees")
def add_assignee(request: Request, post_id: int, user_id: int = Form(...)):
    con = db.connect()
    me, _ = current_user(request, con)
    assign_user_to_post(con, post_id, me["id"], me["name"], user_id)
    touch_post(con, post_id)
    con.commit()
    con.close()
    return RedirectResponse(f"/posts/{post_id}", status_code=303)


@app.post("/posts/{post_id}/assignees/{user_id}/delete")
def remove_assignee(post_id: int, user_id: int):
    con = db.connect()
    con.execute("DELETE FROM POST_ASSIGNEE WHERE post_id=? AND user_id=?", (post_id, user_id))
    touch_post(con, post_id)
    con.commit()
    con.close()
    return RedirectResponse(f"/posts/{post_id}", status_code=303)


@app.get("/projects/{pid}/board")
def board(request: Request, pid: int):
    con = db.connect()
    ctx = base_ctx(request, con)
    project = get_project(con, pid)
    sdef, soptions = status_def(con, pid)
    members = project_members(con, pid)
    pdef = con.execute(
        "SELECT options FROM COLUMN_DEF WHERE project_id=? AND type='priority' LIMIT 1",
        (pid,)).fetchone()
    pri_colors = {o["name"]: o["color"]
                  for o in (json.loads(pdef["options"]) if pdef and pdef["options"] else [])}
    tasks = con.execute(
        """SELECT p.id, p.title, p.seq_no, p.start_date, p.created_at, p.updated_at,
                  u.name AS author, u.profile_color AS author_color,
                  (SELECT value FROM COLUMN_DATA WHERE post_id=p.id AND column_def_id=?) AS status,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.name='마감일') AS due,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.type='priority') AS priority,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.type='progress') AS progress,
                  (SELECT GROUP_CONCAT(u2.name, ', ') FROM POST_ASSIGNEE a
                    JOIN USER u2 ON u2.id=a.user_id WHERE a.post_id=p.id) AS assignees
           FROM POST p JOIN USER u ON u.id = p.author_id
           WHERE p.project_id=? AND p.type='task' ORDER BY p.seq_no""",
        (sdef["id"] if sdef else -1, pid)).fetchall()
    columns = [{"name": o["name"], "color": o["color"],
                "tasks": [t for t in tasks if t["status"] == o["name"]]} for o in soptions]
    unset = [t for t in tasks if t["status"] is None or
             t["status"] not in {o["name"] for o in soptions}]
    con.close()
    return templates.TemplateResponse(request, "board.html", {
        **ctx, "project": project, "columns": columns, "members": members,
        "unset": unset, "status_def": sdef, "total_tasks": len(tasks),
        "pri_colors": pri_colors, "tab": "board"})


@app.get("/projects/{pid}/eav")
def eav_inspect(request: Request, pid: int):
    """EAV 검증 화면 — 레드팀 지적('돌려보기로는 EAV 버그가 안 잡힌다') 대응.
    동적 컬럼을 표로 피벗해서, 실제 실행한 SQL과 함께 눈으로 검증하게 한다."""
    con = db.connect()
    ctx = base_ctx(request, con)
    project = get_project(con, pid)
    members = project_members(con, pid)
    defs = con.execute(
        "SELECT * FROM COLUMN_DEF WHERE project_id=? ORDER BY sort_order", (pid,)).fetchall()
    # 피벗 SQL을 컬럼 정의로부터 동적 생성 — def id는 DB가 준 정수라 f-string 안전
    pivot_cols = ", ".join(
        f"MAX(CASE WHEN cd.column_def_id = {d['id']} THEN cd.value END) AS 'c{d['id']}'"
        for d in defs) or "NULL AS none"
    pivot_sql = (
        f"SELECT p.id, p.seq_no, p.title, {pivot_cols}\n"
        "FROM POST p LEFT JOIN COLUMN_DATA cd ON cd.post_id = p.id\n"
        "WHERE p.project_id = ? AND p.type = 'task'\n"
        "GROUP BY p.id ORDER BY p.seq_no")
    rows = con.execute(pivot_sql, (pid,)).fetchall()
    raw = con.execute(
        """SELECT cd.id, p.seq_no, p.title, d.name AS col_name, d.type AS col_type, cd.value
           FROM COLUMN_DATA cd JOIN POST p ON p.id = cd.post_id
           JOIN COLUMN_DEF d ON d.id = cd.column_def_id
           WHERE p.project_id = ? ORDER BY p.seq_no, d.sort_order""", (pid,)).fetchall()
    con.close()
    return templates.TemplateResponse(request, "eav.html", {
        **ctx, "project": project, "defs": defs, "members": members,
        "rows": rows, "raw": raw, "pivot_sql": pivot_sql, "tab": "eav"})


# =====================================================================================
# 여기부터 P0 신규 — 계획.md "P0 상세" 2절. 새 페이지 라우트(빈 껍데기 이상, 실 데이터 연결) +
# 무새로고침용 JSON API 6종. main.py는 P0 단독 소유라 A~D가 쓸 백엔드 훅을 미리 다 준비해 둔다.
# =====================================================================================

# ---------- 전역(프로젝트 무관) 화면 3개 — 사이드바 "모아보기" 확정 범위 ----------

@app.get("/all-tasks")
def all_tasks_page(request: Request):
    """전체 업무 — 모든 프로젝트의 업무를 한 표로. 심기 검사(서로 다른 두 프로젝트의 [TEST] 업무가
    둘 다 여기 나오는지) 대상 화면이라, 프로젝트 필터 없이 전부 UNION으로 보여준다."""
    con = db.connect()
    ctx = base_ctx(request, con)
    rows = con.execute(
        """SELECT p.id, p.title, p.seq_no, p.start_date, pr.id AS project_id, pr.title AS project_title,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.type='status') AS status,
                  (SELECT d.options FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.type='status') AS status_options,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.name='마감일') AS due,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.type='priority') AS priority,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.type='progress') AS progress,
                  (SELECT GROUP_CONCAT(u.name, ', ') FROM POST_ASSIGNEE a JOIN USER u ON u.id=a.user_id
                    WHERE a.post_id=p.id) AS assignees
           FROM POST p JOIN PROJECT pr ON pr.id = p.project_id
           WHERE p.type='task' ORDER BY pr.id, p.seq_no""").fetchall()
    con.close()
    tasks = []
    for t in rows:
        opts = json.loads(t["status_options"]) if t["status_options"] else []
        color = next((o["color"] for o in opts if o["name"] == t["status"]), "#8f9bb3")
        tasks.append({**dict(t), "status_color": color})
    return templates.TemplateResponse(request, "all_tasks.html", {**ctx, "tasks": tasks})


@app.get("/gantt")
def gantt_all_page(request: Request):
    """전체 간트 — 모든 프로젝트 업무를 시작~마감 기준 시간대에 늘어놓는 간단판."""
    con = db.connect()
    ctx = base_ctx(request, con)
    tasks = con.execute(
        """SELECT p.id, p.title, p.seq_no, p.start_date, pr.id AS project_id, pr.title AS project_title,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.name='마감일') AS due,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.type='status') AS status,
                  (SELECT GROUP_CONCAT(u.name, ', ') FROM POST_ASSIGNEE a JOIN USER u ON u.id=a.user_id
                    WHERE a.post_id=p.id) AS assignees
           FROM POST p JOIN PROJECT pr ON pr.id = p.project_id
           WHERE p.type='task' ORDER BY pr.id, p.seq_no""").fetchall()
    con.close()
    today = date.today()
    bars, today_pct, gantt_meta = with_gantt_bars(tasks, today)
    return templates.TemplateResponse(request, "gantt_all.html", {
        **ctx, "tasks": bars, "today": today.isoformat(), "today_pct": today_pct, **gantt_meta})


@app.get("/recent")
def recent_page(request: Request):
    """최근 업데이트 — 전 프로젝트 게시물을 수정 시각 역순으로."""
    con = db.connect()
    ctx = base_ctx(request, con)
    posts = con.execute(
        """SELECT p.id, p.type, p.title, p.created_at, p.updated_at,
                  pr.id AS project_id, pr.title AS project_title,
                  u.name AS author, u.profile_color AS author_color
           FROM POST p JOIN PROJECT pr ON pr.id = p.project_id JOIN USER u ON u.id = p.author_id
           ORDER BY p.updated_at DESC, p.id DESC LIMIT 50""").fetchall()
    con.close()
    return templates.TemplateResponse(request, "recent.html", {**ctx, "posts": posts})


@app.get("/members")
def members_page(request: Request):
    """워크스페이스 멤버 — 전체 사용자(이름·아바타 색·참여 프로젝트 수) 한 화면.
    참여 프로젝트 수는 사용자마다 따로 SELECT 돌리지 않고 상관 서브쿼리 하나로 한 번에 계산한다(N+1 회피)."""
    con = db.connect()
    ctx = base_ctx(request, con)
    members = con.execute(
        """SELECT u.id, u.name, u.profile_color,
                  (SELECT COUNT(*) FROM PROJECT_MEMBER m WHERE m.user_id = u.id) AS n_projects
           FROM USER u ORDER BY u.id""").fetchall()
    con.close()
    return templates.TemplateResponse(request, "members.html", {**ctx, "members": members})


# ---------- 앱 아이콘 줄 5개(위키·캘린더·드라이브·OKR·인사이트) + 그 외 "이번엔 안 만듦" 버튼들 ----------

@app.get("/notready/{name}")
def notready(request: Request, name: str):
    con = db.connect()
    ctx = base_ctx(request, con)
    con.close()
    label = NOTREADY_LABELS.get(name, name)
    return templates.TemplateResponse(request, "notready.html", {**ctx, "name": name, "label": label})


# ---------- 프로젝트 안 나머지 탭 — 간트·캘린더는 실동작, 파일·알림·인사이트는 안내 화면 ----------

@app.get("/projects/{pid}/gantt")
def project_gantt(request: Request, pid: int):
    con = db.connect()
    ctx = base_ctx(request, con)
    project = get_project(con, pid)
    sdef, soptions = status_def(con, pid)
    status_colors = {o["name"]: o["color"] for o in soptions}
    tasks = con.execute(
        """SELECT p.id, p.title, p.seq_no, p.start_date, p.created_at,
                  (SELECT cd.value FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id=cd.column_def_id
                    WHERE cd.post_id=p.id AND d.name='마감일') AS due,
                  (SELECT value FROM COLUMN_DATA WHERE post_id=p.id AND column_def_id=?) AS status,
                  (SELECT GROUP_CONCAT(u.name, ', ') FROM POST_ASSIGNEE a JOIN USER u ON u.id=a.user_id
                    WHERE a.post_id=p.id) AS assignees
           FROM POST p WHERE p.project_id=? AND p.type='task' ORDER BY p.seq_no""",
        (sdef["id"] if sdef else -1, pid)).fetchall()
    con.close()
    today = date.today()
    bars, today_pct, gantt_meta = with_gantt_bars(tasks, today)
    return templates.TemplateResponse(request, "project_gantt.html", {
        **ctx, "project": project, "tasks": bars, "status_colors": status_colors,
        "today": today.isoformat(), "today_pct": today_pct, "tab": "gantt", **gantt_meta})


@app.get("/projects/{pid}/calendar")
def project_calendar(request: Request, pid: int, month: str = ""):
    """캘린더 — 그 달의 일정(SCHEDULE_DETAIL)과 업무 마감일을 날짜별로 묶어서 넘긴다.
    ?month=YYYY-MM 으로 달을 바꾸면 그림도 바뀌게(심기 검사) prev/next 링크용 문자열도 같이 계산."""
    con = db.connect()
    ctx = base_ctx(request, con)
    project = get_project(con, pid)
    today = date.today()
    try:
        y, m = (int(x) for x in month.split("-", 1))
        cur = date(y, m, 1)
    except (ValueError, TypeError):
        cur = date(today.year, today.month, 1)
    ym = cur.strftime("%Y-%m")
    days_in_month = calmod.monthrange(cur.year, cur.month)[1]
    day_items = {d: {"schedules": [], "tasks": []} for d in range(1, days_in_month + 1)}

    schedules = con.execute(
        """SELECT p.id, p.title, sd.start_at, sd.end_at, sd.all_day, sd.location
           FROM SCHEDULE_DETAIL sd JOIN POST p ON p.id = sd.post_id
           WHERE p.project_id=? AND substr(sd.start_at,1,7)=?
           ORDER BY sd.start_at""", (pid, ym)).fetchall()
    for s in schedules:
        try:
            d = int(s["start_at"][8:10])
            if d in day_items:
                day_items[d]["schedules"].append(s)
        except (ValueError, IndexError):
            pass

    due_tasks = con.execute(
        """SELECT p.id, p.title, cd.value AS due
           FROM COLUMN_DATA cd JOIN COLUMN_DEF d ON d.id = cd.column_def_id JOIN POST p ON p.id = cd.post_id
           WHERE p.project_id=? AND d.name='마감일' AND substr(cd.value,1,7)=?
           ORDER BY cd.value""", (pid, ym)).fetchall()
    for t in due_tasks:
        try:
            d = int(t["due"][8:10])
            if d in day_items:
                day_items[d]["tasks"].append(t)
        except (ValueError, IndexError, TypeError):
            pass
    con.close()

    prev_month = date(cur.year - 1, 12, 1) if cur.month == 1 else date(cur.year, cur.month - 1, 1)
    next_month = date(cur.year + 1, 1, 1) if cur.month == 12 else date(cur.year, cur.month + 1, 1)
    weeks = []
    week = [None] * cur.weekday()
    for d in range(1, days_in_month + 1):
        week.append(d)
        if len(week) == 7:
            weeks.append(week)
            week = []
    if week:
        weeks.append(week + [None] * (7 - len(week)))

    return templates.TemplateResponse(request, "project_calendar.html", {
        **ctx, "project": project, "cur_month": ym, "cur_label": f"{cur.year}년 {cur.month}월",
        "weeks": weeks, "day_items": day_items,
        "today_day": today.day if (today.year, today.month) == (cur.year, cur.month) else None,
        "is_cur_month": (today.year, today.month) == (cur.year, cur.month),
        "prev_month": prev_month.strftime("%Y-%m"), "next_month": next_month.strftime("%Y-%m"),
        "tab": "calendar"})


@app.get("/projects/{pid}/files")
def project_files(request: Request, pid: int):
    con = db.connect()
    ctx = base_ctx(request, con)
    project = get_project(con, pid)
    con.close()
    return templates.TemplateResponse(request, "project_files.html", {
        **ctx, "project": project, "tab": "files"})


@app.get("/projects/{pid}/noti")
def project_noti(request: Request, pid: int):
    """이 프로젝트에서 생긴 내 알림만 — 전역 /noti와 달리 열어도 읽음 처리는 하지 않는다
    (읽음 처리는 전역 알림함 한 곳에서만 일어나게 해 "몇 군데서 읽었는지" 헷갈리지 않게)."""
    con = db.connect()
    ctx = base_ctx(request, con)
    project = get_project(con, pid)
    notes = con.execute(
        """SELECT n.*, p.title AS post_title, u.name AS actor, u.profile_color AS actor_color
           FROM NOTIFICATION n JOIN POST p ON p.id = n.post_id JOIN USER u ON u.id = n.actor_id
           WHERE n.user_id=? AND p.project_id=?
           ORDER BY n.id DESC""", (ctx["me"]["id"], pid)).fetchall()
    con.close()
    return templates.TemplateResponse(request, "project_noti.html", {
        **ctx, "project": project, "notes": notes, "tab": "noti"})


@app.get("/noti")
def noti_page(request: Request):
    """전역 알림함 — 열면 안 읽은 알림을 전부 읽음 처리한다."""
    con = db.connect()
    me, _ = current_user(request, con)
    notes = con.execute(
        """SELECT n.*, p.title AS post_title, u.name AS actor, u.profile_color AS actor_color
           FROM NOTIFICATION n JOIN POST p ON p.id = n.post_id JOIN USER u ON u.id = n.actor_id
           WHERE n.user_id=? ORDER BY n.id DESC""", (me["id"],)).fetchall()
    con.execute("UPDATE NOTIFICATION SET is_read=1 WHERE user_id=? AND is_read=0", (me["id"],))
    con.commit()
    ctx = base_ctx(request, con)  # 읽음 처리 이후에 컨텍스트를 만들어야 종 뱃지가 곧바로 0으로 반영된다
    con.close()
    return templates.TemplateResponse(request, "noti.html", {
        **ctx, "notes": notes, "vapid_public_key": push.public_key_b64url()})


@app.get("/projects/{pid}/insight")
def project_insight(request: Request, pid: int):
    con = db.connect()
    ctx = base_ctx(request, con)
    project = get_project(con, pid)
    con.close()
    return templates.TemplateResponse(request, "project_insight.html", {
        **ctx, "project": project, "tab": "insight"})


# ---------- 무새로고침 JSON API 6종 (계획.md "P0 상세" 2절) ----------
# 기존 폼 POST(/projects/{pid}/posts, /posts/{id}/columns/{def_id}, /posts/{id}/remarks)는
# smoke.py 회귀 보호 대상이라 그대로 두고, 아래는 전부 새 경로(/api/...)의 JSON 버전이다.

@app.post("/api/posts/{post_id}/status")
async def api_set_status(post_id: int, request: Request):
    """카드 안 상태 드롭다운 전용 — def_id를 몰라도 프로젝트의 상태 컬럼을 알아서 찾아 바꾼다."""
    payload = await request.json()
    value = str(payload.get("value", "") or "").strip()
    con = db.connect()
    me, _ = current_user(request, con)
    post = con.execute("SELECT project_id FROM POST WHERE id=?", (post_id,)).fetchone()
    if post is None:
        con.close()
        raise HTTPException(404, "게시물 없음")
    sdef, soptions = status_def(con, post["project_id"])
    if sdef is None:
        con.close()
        raise HTTPException(400, "이 프로젝트에 상태 컬럼이 없음")
    try:
        set_column_value(con, post_id, sdef["id"], value, actor_id=me["id"])
    except HTTPException:
        con.close()
        raise
    con.commit()
    color = next((o["color"] for o in soptions if o["name"] == value), None)
    con.close()
    return {"ok": True, "post_id": post_id, "value": value or None, "color": color}


@app.post("/api/posts/{post_id}/remarks")
async def api_add_remark(post_id: int, request: Request):
    """댓글·답글 — 새로고침 없이 붙일 수 있도록 만든 방금 만든 댓글을 그대로 돌려준다."""
    payload = await request.json()
    body = str(payload.get("body", "") or "").strip()
    if not body:
        raise HTTPException(400, "댓글 내용이 비어 있음")
    parent_raw = payload.get("parent_remark_id")
    parent = int(parent_raw) if parent_raw not in (None, "") else None
    con = db.connect()
    me, _ = current_user(request, con)
    post = con.execute("SELECT id FROM POST WHERE id=?", (post_id,)).fetchone()
    if post is None:
        con.close()
        raise HTTPException(404, "게시물 없음")
    if parent is not None:
        ok = con.execute("SELECT id FROM REMARK WHERE id=? AND post_id=?", (parent, post_id)).fetchone()
        if ok is None:
            con.close()
            raise HTTPException(400, "부모 댓글이 이 게시물에 없음")
    rid = con.execute(
        "INSERT INTO REMARK (post_id, parent_remark_id, author_id, body) VALUES (?,?,?,?)",
        (post_id, parent, me["id"], body)).lastrowid
    notify_assignees_for_remark(con, post_id, me["id"], me["name"])
    con.commit()
    row = con.execute(
        """SELECT r.*, u.name AS author, u.profile_color AS author_color
           FROM REMARK r JOIN USER u ON u.id = r.author_id WHERE r.id=?""", (rid,)).fetchone()
    con.close()
    return dict(row)


@app.post("/api/posts/{post_id}/like")
def api_toggle_like(post_id: int, request: Request):
    """좋아요 토글 — 눌려 있으면 끄고, 꺼져 있으면 켠다."""
    con = db.connect()
    me, _ = current_user(request, con)
    post = con.execute("SELECT id FROM POST WHERE id=?", (post_id,)).fetchone()
    if post is None:
        con.close()
        raise HTTPException(404, "게시물 없음")
    existing = con.execute(
        "SELECT 1 FROM POST_REACTION WHERE post_id=? AND user_id=? AND kind='like'",
        (post_id, me["id"])).fetchone()
    if existing:
        con.execute("DELETE FROM POST_REACTION WHERE post_id=? AND user_id=? AND kind='like'",
                    (post_id, me["id"]))
        liked = False
    else:
        con.execute("INSERT INTO POST_REACTION (post_id, user_id, kind) VALUES (?,?,'like')",
                    (post_id, me["id"]))
        liked = True
    con.commit()
    count = con.execute(
        "SELECT COUNT(*) c FROM POST_REACTION WHERE post_id=? AND kind='like'", (post_id,)).fetchone()["c"]
    con.close()
    return {"ok": True, "post_id": post_id, "liked": liked, "like_count": count}


@app.post("/api/posts/{post_id}/columns/{def_id}")
async def api_set_column(post_id: int, def_id: int, request: Request):
    """/posts/{id}/columns/{def_id}의 JSON 버전 — 폼 대신 fetch로 쓰고 싶은 화면(보드 등)용.
    레거시 라우트는 204만 주지만, 이건 바뀐 값을 그대로 돌려줘서 화면 갱신이 쉽다."""
    payload = await request.json()
    value = str(payload.get("value", "") or "")
    con = db.connect()
    me, _ = current_user(request, con)
    try:
        set_column_value(con, post_id, def_id, value, actor_id=me["id"])
    except HTTPException:
        con.close()
        raise
    con.commit()
    row = con.execute(
        "SELECT value FROM COLUMN_DATA WHERE post_id=? AND column_def_id=?", (post_id, def_id)).fetchone()
    con.close()
    return {"ok": True, "post_id": post_id, "column_def_id": def_id, "value": row["value"] if row else None}


@app.post("/api/projects/{pid}/columns")
async def api_add_column(pid: int, request: Request):
    """업무 표 끝 '+'로 컬럼 추가 — 글자형(text)·날짜형(date) 최소 지원, status/priority/progress도 허용."""
    payload = await request.json()
    name = str(payload.get("name", "") or "").strip()
    ctype = str(payload.get("type", "text") or "text").strip()
    if not name:
        raise HTTPException(400, "컬럼 이름이 비어 있음")
    if ctype not in ("text", "date", "status", "priority", "progress"):
        raise HTTPException(400, "알 수 없는 컬럼 유형")
    con = db.connect()
    get_project(con, pid)
    n = con.execute(
        "SELECT COALESCE(MAX(sort_order), -1) + 1 AS n FROM COLUMN_DEF WHERE project_id=?", (pid,)
    ).fetchone()["n"]
    cid = con.execute(
        "INSERT INTO COLUMN_DEF (project_id, name, type, options, sort_order) VALUES (?,?,?,?,?)",
        (pid, name, ctype, None, n)).lastrowid
    con.commit()
    row = con.execute("SELECT * FROM COLUMN_DEF WHERE id=?", (cid,)).fetchone()
    con.close()
    return {"ok": True, "id": row["id"], "name": row["name"], "type": row["type"],
            "sort_order": row["sort_order"]}


@app.post("/api/projects/{pid}/posts")
async def api_create_post(pid: int, request: Request):
    """글쓰기 모달 저장 전용 — 5유형(글/업무/일정/할일/투표) 전부 이 한 경로로 받는다.
    업무 표/보드의 인라인 빠른추가도 type='task'로 이 경로를 쓰면 된다."""
    payload = await request.json()
    ptype = payload.get("type", "")
    if ptype not in POST_TYPES:
        raise HTTPException(400, "알 수 없는 게시물 유형")
    con = db.connect()
    me, _ = current_user(request, con)
    get_project(con, pid)

    if ptype == "todo":  # 할일: 한 창에서 여러 개 이어서 추가 — items 배열이면 한 번에 여러 행 생성
        items = payload.get("items")
        titles = [str(t).strip() for t in items] if isinstance(items, list) else []
        if not titles:
            single = str(payload.get("title", "") or "").strip()
            titles = [single] if single else []
        titles = [t for t in titles if t]
        if not titles:
            con.close()
            raise HTTPException(400, "할 일 내용이 비어 있음")
        created_ids = []
        for t in titles:
            created_ids.append(con.execute(
                "INSERT INTO POST (project_id, author_id, type, title, body) VALUES (?,?,?,?,?)",
                (pid, me["id"], "todo", t, "")).lastrowid)
        con.commit()
        placeholders = ",".join("?" * len(created_ids))
        rows = con.execute(
            f"SELECT id, title, created_at, updated_at FROM POST WHERE id IN ({placeholders}) ORDER BY id",
            created_ids).fetchall()
        con.close()
        return {"ok": True, "type": "todo", "posts": [dict(r) for r in rows]}

    title = str(payload.get("title", "") or "").strip()
    body = str(payload.get("body", "") or "").strip()
    if not title:
        con.close()
        raise HTTPException(400, "제목이 비어 있음")

    parent_raw = payload.get("parent_post_id")
    parent = int(parent_raw) if parent_raw not in (None, "") else None
    if parent is not None:
        ok = con.execute("SELECT id FROM POST WHERE id=? AND project_id=? AND type='task'",
                         (parent, pid)).fetchone()
        if ok is None:
            con.close()
            raise HTTPException(400, "부모 업무가 이 프로젝트에 없음")

    seq = None
    start_date = None
    if ptype == "task":
        seq = con.execute(
            "SELECT COALESCE(MAX(seq_no), 0) + 1 AS n FROM POST WHERE project_id=? AND type='task'", (pid,)
        ).fetchone()["n"]
        start_date = str(payload.get("start_date") or "").strip() or None

    post_id = con.execute(
        "INSERT INTO POST (project_id, author_id, type, title, body, seq_no, parent_post_id, start_date) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (pid, me["id"], ptype, title, body, seq, parent, start_date)).lastrowid
    result = {"ok": True, "id": post_id, "type": ptype, "title": title, "body": body, "seq_no": seq}

    if ptype == "task":
        sdef, soptions = status_def(con, pid)
        status_val = str(payload.get("status") or "").strip()
        if sdef and soptions:
            names = {o["name"] for o in soptions}
            init_status = status_val if status_val in names else soptions[0]["name"]
            con.execute("INSERT INTO COLUMN_DATA (post_id, column_def_id, value) VALUES (?,?,?)",
                        (post_id, sdef["id"], init_status))
            result["status"] = init_status
        defs = {r["name"]: r for r in con.execute(
            "SELECT * FROM COLUMN_DEF WHERE project_id=?", (pid,))}
        due = str(payload.get("due_date") or "").strip()
        if due and "마감일" in defs:
            set_column_value(con, post_id, defs["마감일"]["id"], due)
            result["due_date"] = due
        priority = str(payload.get("priority") or "").strip()
        if priority and "우선순위" in defs:
            opts = {o["name"] for o in json.loads(defs["우선순위"]["options"] or "[]")}
            if priority in opts:
                set_column_value(con, post_id, defs["우선순위"]["id"], priority)
                result["priority"] = priority
        progress = payload.get("progress")
        if progress not in (None, "") and "진척도" in defs:
            set_column_value(con, post_id, defs["진척도"]["id"], str(progress))
            result["progress"] = progress
        for uid in to_int_list(payload.get("assignee_ids")):
            assign_user_to_post(con, post_id, me["id"], me["name"], uid)
        result["start_date"] = start_date

    elif ptype == "schedule":
        now = con.execute("SELECT datetime('now','localtime') AS n").fetchone()["n"]
        start_at = str(payload.get("start_at") or "").strip() or now
        end_at = str(payload.get("end_at") or "").strip() or start_at
        all_day = 1 if payload.get("all_day") else 0
        location = str(payload.get("location") or "").strip()
        remind_raw = payload.get("remind_min")
        remind_min = int(remind_raw) if str(remind_raw).isdigit() else 10
        con.execute(
            "INSERT INTO SCHEDULE_DETAIL (post_id, start_at, end_at, all_day, location, remind_min) "
            "VALUES (?,?,?,?,?,?)",
            (post_id, start_at, end_at, all_day, location, remind_min))
        attendees = set(to_int_list(payload.get("attendee_ids")))
        attendees.add(me["id"])  # 작성자는 참석자로 기본 포함
        for uid in attendees:
            assign_user_to_post(con, post_id, me["id"], me["name"], uid)
        result.update({"start_at": start_at, "end_at": end_at, "all_day": bool(all_day),
                       "location": location, "remind_min": remind_min,
                       "attendee_ids": sorted(attendees)})

    elif ptype == "vote":
        raw_items = payload.get("items") or []
        items = [str(i).strip() for i in raw_items if str(i).strip()]
        if not items:
            con.close()
            raise HTTPException(400, "투표 항목이 최소 1개 필요")
        close_at = str(payload.get("close_at") or "").strip() or None
        multi_select = 1 if payload.get("multi_select") else 0
        anonymous = 1 if payload.get("anonymous") else 0
        con.execute(
            "INSERT INTO VOTE_DETAIL (post_id, close_at, multi_select, anonymous) VALUES (?,?,?,?)",
            (post_id, close_at, multi_select, anonymous))
        for idx, label in enumerate(items):
            con.execute("INSERT INTO VOTE_ITEM (post_id, label, sort_order) VALUES (?,?,?)",
                        (post_id, label, idx))
        result.update({"close_at": close_at, "multi_select": bool(multi_select),
                       "anonymous": bool(anonymous), "items": items})

    con.commit()
    row = con.execute("SELECT created_at, updated_at FROM POST WHERE id=?", (post_id,)).fetchone()
    result["created_at"] = row["created_at"]
    result["updated_at"] = row["updated_at"]
    con.close()
    return result


# ---------- 폰 알림(웹 푸시) 구독 저장/해제 ----------

@app.post("/api/push/subscribe")
async def api_push_subscribe(request: Request):
    """브라우저 PushSubscription.toJSON()을 그대로 받아 저장한다.
    같은 endpoint(=같은 기기·브라우저)가 다시 등록되면 그 사람으로 user_id만 갱신(중복 행 없음)."""
    payload = await request.json()
    endpoint = str(payload.get("endpoint") or "").strip()
    keys = payload.get("keys") or {}
    p256dh = str(keys.get("p256dh") or "").strip()
    auth = str(keys.get("auth") or "").strip()
    if not endpoint or not p256dh or not auth:
        raise HTTPException(400, "구독 정보가 올바르지 않음")
    con = db.connect()
    me, _ = current_user(request, con)
    con.execute(
        """INSERT INTO PUSH_SUBSCRIPTION (user_id, endpoint, p256dh, auth) VALUES (?,?,?,?)
           ON CONFLICT (endpoint) DO UPDATE SET user_id=excluded.user_id,
               p256dh=excluded.p256dh, auth=excluded.auth""",
        (me["id"], endpoint, p256dh, auth))
    con.commit()
    con.close()
    return {"ok": True}


@app.post("/api/push/unsubscribe")
async def api_push_unsubscribe(request: Request):
    """이 기기의 구독을 지운다(브라우저 쪽 subscription.unsubscribe()는 프런트에서 별도로 호출)."""
    payload = await request.json()
    endpoint = str(payload.get("endpoint") or "").strip()
    con = db.connect()
    if endpoint:
        con.execute("DELETE FROM PUSH_SUBSCRIPTION WHERE endpoint=?", (endpoint,))
        con.commit()
    con.close()
    return {"ok": True}


# ---------- 초대 링크 — 지인 1인이 이름만 입력하고 실사용해 보는 참여 데모(MVP) ----------

def invite_state(con, invite) -> str:
    """토큰 상태 판정: invalid(그런 토큰 없음) · used(이미 참여에 씀) · expired(7일 지남) · valid.
    만료 판정은 파이썬 시계가 아니라 DB(sqlite)의 'now'로 비교 — expires_at도 같은 방식(datetime('now','localtime'))으로
    만들었으니 형식이 항상 같은 자리에서 비교돼야 어긋나지 않는다."""
    if invite is None:
        return "invalid"
    if invite["used_at"]:
        return "used"
    now = con.execute("SELECT datetime('now','localtime') AS n").fetchone()["n"]
    if invite["expires_at"] < now:
        return "expired"
    return "valid"


def pick_unused_avatar_color(con) -> str:
    """기존 사용자 전원이 안 쓰는 색을 팔레트에서 고른다 — 다 쓰였으면(9번째 참여자부터) 처음 색으로 순환."""
    used = {r["profile_color"] for r in con.execute("SELECT DISTINCT profile_color FROM USER")}
    for c in AVATAR_PALETTE:
        if c not in used:
            return c
    return AVATAR_PALETTE[0]


def get_invite_by_token(con, token: str):
    return con.execute(
        """SELECT i.*, p.title AS project_title, u.name AS inviter_name
           FROM INVITE i JOIN PROJECT p ON p.id = i.project_id JOIN USER u ON u.id = i.created_by
           WHERE i.token=?""", (token,)).fetchone()


@app.post("/api/projects/{pid}/invites")
def create_invite(request: Request, pid: int):
    """지금 로그인한 사람(me) 명의로 초대 토큰 발급. URL은 요청이 실제로 들어온 Host로 조립해서,
    공개 주소로 접속해 눌렀으면 공개 링크가, localhost로 눌렀으면 localhost 링크가 나오게 한다."""
    con = db.connect()
    me, _ = current_user(request, con)
    get_project(con, pid)
    token = secrets.token_urlsafe(16)
    expires_at = con.execute(
        f"SELECT datetime('now','localtime','+{INVITE_TTL_DAYS} days') AS e").fetchone()["e"]
    con.execute(
        "INSERT INTO INVITE (token, project_id, created_by, expires_at) VALUES (?,?,?,?)",
        (token, pid, me["id"], expires_at))
    con.commit()
    con.close()
    host = request.headers.get("host", "localhost")
    scheme = "http" if host.startswith("localhost") or host.startswith("127.") else "https"
    url = f"{scheme}://{host}/join/{token}"
    return {"ok": True, "token": token, "url": url, "expires_at": expires_at}


@app.get("/join/{token}")
def join_page(request: Request, token: str):
    con = db.connect()
    invite = get_invite_by_token(con, token)
    state = invite_state(con, invite)
    con.close()
    return templates.TemplateResponse(request, "join.html", {"invite": invite, "state": state, "error": None})


@app.post("/join/{token}")
def join_submit(request: Request, token: str, name: str = Form(...)):
    con = db.connect()
    invite = get_invite_by_token(con, token)
    state = invite_state(con, invite)
    if state != "valid":
        con.close()
        return templates.TemplateResponse(request, "join.html", {"invite": invite, "state": state, "error": None})
    name = name.strip()[:NAME_MAX_LEN]
    if not name:
        con.close()
        return templates.TemplateResponse(request, "join.html", {
            "invite": invite, "state": "valid", "error": "이름을 입력해 주세요"})
    color = pick_unused_avatar_color(con)
    user_id = con.execute(
        "INSERT INTO USER (name, email, profile_color) VALUES (?, NULL, ?)", (name, color)).lastrowid
    con.execute(
        "INSERT INTO PROJECT_MEMBER (project_id, user_id, role) VALUES (?,?, 'member')",
        (invite["project_id"], user_id))
    con.execute(
        "UPDATE INVITE SET used_at=datetime('now','localtime'), used_by=? WHERE id=?",
        (user_id, invite["id"]))
    con.commit()
    project_id = invite["project_id"]
    con.close()
    resp = RedirectResponse(f"/projects/{project_id}", status_code=303)
    resp.set_cookie("uid", str(user_id), max_age=60 * 60 * 24 * 365, path="/")  # 1년 — 지인 1인 시범 데모용 장기 유지
    return resp
