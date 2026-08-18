"""[TEST] 시드 데이터 — 빈 DB일 때 1회만 주입.
목적: ① 첫 실행 즉시 만져볼 수 있는 상태 ② EAV 검증 화면에 희소값(빈칸) 포함 데이터 제공
     ③ 업무 있는 프로젝트 2개 이상(모아보기 "전체 업무" 심기 검사 대비)
     ④ 일정·할일·투표의 새 전용 값(시작~종료·종일·장소·미리알림 / 항목·마감일·복수선택·익명)까지 채운 표본.
"""
from . import db


def seed_if_empty() -> None:
    con = db.connect()
    if con.execute("SELECT COUNT(*) AS c FROM USER").fetchone()["c"]:
        con.close()
        return

    users = [
        ("김실험", "kim@test.local", "#3366ff"),
        ("이검증", "lee@test.local", "#00b383"),
        ("박관찰", "park@test.local", "#f2a600"),
        ("최점검", "choi@test.local", "#a855f7"),  # 4번째 색 — 아바타 "4색 이상" 관찰 가능하게 (라운드1 캐비아트 반영)
    ]
    uid = {}
    for name, email, color in users:
        cur = con.execute(
            "INSERT INTO USER (name, email, profile_color) VALUES (?,?,?)", (name, email, color))
        uid[name] = cur.lastrowid

    def new_project(title, descr, admin):
        pid = con.execute(
            "INSERT INTO PROJECT (title, descr) VALUES (?,?)", (title, descr)).lastrowid
        for name in uid:
            con.execute(
                "INSERT INTO PROJECT_MEMBER (project_id, user_id, role) VALUES (?,?,?)",
                (pid, uid[name], "admin" if name == admin else "member"))
        db.create_default_columns(con, pid)
        return pid

    def defs_of(pid):
        return {r["name"]: r["id"] for r in con.execute(
            "SELECT id, name FROM COLUMN_DEF WHERE project_id=?", (pid,))}

    def post(pid, author, ptype, title, body="", seq=None, start_date=None):
        return con.execute(
            "INSERT INTO POST (project_id, author_id, type, title, body, seq_no, start_date) "
            "VALUES (?,?,?,?,?,?,?)",
            (pid, uid[author], ptype, title, body, seq, start_date)).lastrowid

    def setcol(pid, post_id, def_name, value):
        con.execute(
            "INSERT INTO COLUMN_DATA (post_id, column_def_id, value) VALUES (?,?,?)",
            (post_id, defs_of(pid)[def_name], value))

    def assign(post_id, *names):
        for n in names:
            con.execute("INSERT INTO POST_ASSIGNEE (post_id, user_id) VALUES (?,?)", (post_id, uid[n]))

    def add_schedule(post_id, start_at, end_at, all_day=0, location="", remind_min=10, attendees=()):
        con.execute(
            "INSERT INTO SCHEDULE_DETAIL (post_id, start_at, end_at, all_day, location, remind_min) "
            "VALUES (?,?,?,?,?,?)",
            (post_id, start_at, end_at, all_day, location, remind_min))
        assign(post_id, *attendees)

    def add_vote(post_id, items, close_at=None, multi_select=0, anonymous=0):
        con.execute(
            "INSERT INTO VOTE_DETAIL (post_id, close_at, multi_select, anonymous) VALUES (?,?,?,?)",
            (post_id, close_at, multi_select, anonymous))
        for i, label in enumerate(items):
            con.execute("INSERT INTO VOTE_ITEM (post_id, label, sort_order) VALUES (?,?,?)",
                        (post_id, label, i))

    def react(post_id, kind, *names):
        for n in names:
            con.execute("INSERT INTO POST_REACTION (post_id, user_id, kind) VALUES (?,?,?)",
                        (post_id, uid[n], kind))

    # ---------------- 프로젝트 1: [TEST] 신제품 런칭 준비 ----------------
    p1 = new_project("[TEST] 신제품 런칭 준비",
                     "flow-clone 검증용 시드 프로젝트 — 추정 ERD가 실제로 도는지 확인한다.", "김실험")

    notice = post(p1, "김실험", "post", "[TEST] 킥오프 공지 — 8월 런칭 목표",
                  "런칭까지 남은 업무를 이 프로젝트에서 관리합니다. 업무는 업무 탭에서 상태를 옮겨주세요.")
    react(notice, "like", "이검증", "박관찰")
    react(notice, "read", "이검증", "박관찰", "김실험")

    # 업무 5건 — 상태·시작일·마감일·우선순위·진척도를 일부러 "듬성듬성" 채움(EAV 희소성 검증용)
    t1 = post(p1, "김실험", "task", "[TEST] 런칭 페이지 문구 시안", "A/B 두 가지 시안 작성", seq=1,
              start_date="2026-07-20")
    setcol(p1, t1, "상태", "피드백"); setcol(p1, t1, "마감일", "2026-07-25"); setcol(p1, t1, "우선순위", "높음"); setcol(p1, t1, "진척도", "80")
    assign(t1, "이검증")

    t2 = post(p1, "이검증", "task", "[TEST] 가격표 검토", "", seq=2)
    setcol(p1, t2, "상태", "진행"); setcol(p1, t2, "우선순위", "긴급")  # 시작일·마감일·진척도 없음(희소)
    assign(t2, "김실험", "박관찰")

    t3 = post(p1, "김실험", "task", "[TEST] 홍보 이미지 제작", "인스타 3종", seq=3, start_date="2026-07-22")
    setcol(p1, t3, "상태", "진행"); setcol(p1, t3, "마감일", "2026-07-29"); setcol(p1, t3, "진척도", "30")
    assign(t3, "박관찰")

    t4 = post(p1, "박관찰", "task", "[TEST] 배송 정책 확정", "", seq=4)
    setcol(p1, t4, "상태", "대기")  # 나머지 전부 없음(희소)

    t5 = post(p1, "이검증", "task", "[TEST] 베타 테스터 모집", "10명 목표", seq=5, start_date="2026-07-10")
    setcol(p1, t5, "상태", "완료"); setcol(p1, t5, "마감일", "2026-07-18"); setcol(p1, t5, "진척도", "100")
    assign(t5, "이검증")

    # 일정 — flowcap_15 관찰: 시작~종료·종일·장소·참석자(작성자 기본 포함)·미리 알림
    sch1 = post(p1, "김실험", "schedule", "[TEST] 주간 회의", "런칭 준비 진행 상황 공유")
    add_schedule(sch1, "2026-07-29 10:00", "2026-07-29 11:00", all_day=0,
                location="회의실 B", remind_min=10, attendees=("김실험", "이검증", "박관찰"))

    # 할일 — flowcap_16 관찰: 한 창에서 여러 개 이어서 추가하면 각각 별도 POST 행이 된다
    post(p1, "박관찰", "todo", "[TEST] 문구 시안 리뷰")
    post(p1, "박관찰", "todo", "[TEST] 가격표 코멘트 남기기")

    # 투표 — flowcap_17 관찰: 항목 여러 개 + 마감일 + 복수선택/익명 토글
    vote1 = post(p1, "이검증", "vote", "[TEST] 런칭일 투표", "댓글 대신 투표로 정합니다.")
    add_vote(vote1, ["8/1", "8/8"], close_at="2026-07-27", multi_select=0, anonymous=0)

    r1 = con.execute(
        "INSERT INTO REMARK (post_id, author_id, body) VALUES (?,?,?)",
        (notice, uid["이검증"], "일정 확인했습니다. 수요일 회의 때 상세 공유할게요.")).lastrowid
    con.execute(  # 대댓글(self-FK) 검증용
        "INSERT INTO REMARK (post_id, parent_remark_id, author_id, body) VALUES (?,?,?,?)",
        (notice, r1, uid["김실험"], "네, 그때 뵙겠습니다."))
    con.execute(
        "INSERT INTO REMARK (post_id, author_id, body) VALUES (?,?,?)",
        (t1, uid["박관찰"], "시안 A가 더 나아 보입니다."))

    # ---------------- 프로젝트 2: [TEST] 여름 프로모션 캠페인 ----------------
    # "업무 있는 프로젝트 2개 이상"(계획.md P0 시드 조건 + 기준표 "전체 업무" 심기 검사 대비)용 두 번째 프로젝트.
    p2 = new_project("[TEST] 여름 프로모션 캠페인",
                     "8월 여름 세일 프로모션 준비 — 전체 업무/전체 간트가 프로젝트를 넘나드는지 보는 두 번째 표본.",
                     "이검증")

    u1 = post(p2, "이검증", "task", "[TEST] SNS 광고 소재 3종", "카드뉴스·릴스·배너", seq=1, start_date="2026-07-24")
    setcol(p2, u1, "상태", "진행"); setcol(p2, u1, "마감일", "2026-08-01"); setcol(p2, u1, "우선순위", "높음"); setcol(p2, u1, "진척도", "40")
    assign(u1, "박관찰")

    u2 = post(p2, "박관찰", "task", "[TEST] 할인 쿠폰 정책", "", seq=2)
    setcol(p2, u2, "상태", "대기"); setcol(p2, u2, "우선순위", "보통")  # 나머지 희소

    u3 = post(p2, "이검증", "task", "[TEST] 이벤트 페이지 QA", "모바일 우선 확인", seq=3, start_date="2026-07-30")
    setcol(p2, u3, "상태", "피드백"); setcol(p2, u3, "마감일", "2026-08-03"); setcol(p2, u3, "진척도", "60")
    assign(u3, "김실험", "이검증")

    sch2 = post(p2, "박관찰", "schedule", "[TEST] 캠페인 오픈 리허설", "라이브 전 최종 점검")
    add_schedule(sch2, "2026-07-31 09:30", "2026-07-31 12:30", all_day=0,
                location="온라인(화상)", remind_min=30, attendees=("박관찰", "이검증"))

    post(p2, "김실험", "todo", "[TEST] 쿠폰 코드 발급 요청")

    vote2 = post(p2, "박관찰", "vote", "[TEST] 프로모션 배너 색상", "둘 중 어느 색이 더 눈에 띄나요?")
    add_vote(vote2, ["보라 계열", "주황 계열", "둘 다 별로"], close_at="2026-07-28",
             multi_select=1, anonymous=1)

    con.commit()
    con.close()
