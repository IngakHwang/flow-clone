"""웹 푸시 발송 — VAPID 키 관리 + create_notification 직후 실제 발송까지 담당.
키(app/push_keys/vapid_private.pem)는 최초 1회 생성되면 재기동에도 그대로 남는다(파일 없으면 새로 만듦).
발송 실패(만료된 구독·타임아웃 등)는 절대 원래 요청을 실패시키지 않는다 — 이 파일 안에서 전부 삼킨다.
"""
import json
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid02
from pywebpush import WebPushException, webpush

KEYS_DIR = Path(__file__).resolve().parent / "push_keys"
PRIVATE_KEY_PATH = KEYS_DIR / "vapid_private.pem"
VAPID_CLAIMS_SUB = "mailto:ghkdrnjsm@gmail.com"  # RFC8292 sub 클레임 — 애플은 가짜 도메인(.invalid)을 BadJwtToken으로 거부함(2026-07-23 실측)

_vapid = None  # 프로세스당 한 번만 로드/생성


def _b64url(raw: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def get_vapid() -> Vapid02:
    global _vapid
    if _vapid is None:
        KEYS_DIR.mkdir(parents=True, exist_ok=True)
        _vapid = Vapid02.from_file(str(PRIVATE_KEY_PATH))  # 파일 없으면 새로 만들어 저장까지 해줌
    return _vapid


def public_key_b64url() -> str:
    """브라우저 pushManager.subscribe({applicationServerKey}) 전달용 원시 공개키(base64url, 패딩 없음)."""
    vapid = get_vapid()
    raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64url(raw)


def _send_one(con, sub, title: str, body: str, url: str) -> None:
    """구독 1건에 발송 시도. 죽은 구독(404/410)은 여기서 지운다. 그 외 실패는 조용히 무시."""
    try:
        webpush(
            subscription_info={
                "endpoint": sub["endpoint"],
                "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]},
            },
            data=json.dumps({"title": title, "body": body, "url": url}, ensure_ascii=False),
            vapid_private_key=get_vapid(),
            vapid_claims={"sub": VAPID_CLAIMS_SUB},
            timeout=4,
        )
    except WebPushException as e:
        status = e.response.status_code if e.response is not None else None
        if status in (404, 410):
            con.execute("DELETE FROM PUSH_SUBSCRIPTION WHERE id=?", (sub["id"],))
    except Exception:
        pass  # 네트워크 오류 등 그 무엇이든 원래 요청은 절대 깨뜨리지 않는다


def notify_user(con, user_id: int, title: str, body: str, url: str) -> None:
    """user_id가 등록해 둔 구독 전부에 발송을 시도한다(구독이 없으면 조용히 아무 일도 안 함)."""
    try:
        subs = con.execute(
            "SELECT * FROM PUSH_SUBSCRIPTION WHERE user_id=?", (user_id,)).fetchall()
        for sub in subs:
            _send_one(con, sub, title, body, url)
    except Exception:
        pass  # 구독 테이블 조회 자체가 실패해도 알림 생성 요청은 절대 실패시키지 않는다
