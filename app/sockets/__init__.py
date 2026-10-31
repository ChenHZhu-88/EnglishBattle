"""Socket.IO 事件。"""
import functools

from flask import current_app, request
from flask_login import current_user
from flask_socketio import emit, join_room, leave_room

from ..extensions import db, socketio
from ..models import Friendship, User
from ..services.room_manager import manager
from ..services.profanity import get_filter
from ..services import topics as topic_svc


def safe(fn):
    """事件處理出錯時：回滾資料庫、記 log，並回覆錯誤給前端（不會讓前端一直等不到回應而卡住）。"""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            current_app.logger.exception("socket 事件 %s 失敗", fn.__name__)
            return {"ok": False, "error": "伺服器忙碌，請再試一次"}
    return wrapper


def _uid():
    if not current_user.is_authenticated or current_user.is_banned:
        return None
    return current_user.id


@socketio.on("connect")
def on_connect(auth=None):
    uid = _uid()
    if uid is None:
        # 記下被拒絕的原因（Render logs 上看得到）
        why = "帳號已封禁" if current_user.is_authenticated else "這條連線沒有登入狀態（沒帶到登入 cookie）"
        current_app.logger.warning("socket 連線被拒：%s ua=%s", why, request.headers.get("User-Agent", "")[:80])
        return False
    manager.start_ticker(current_app._get_current_object())
    manager.connect(uid, request.sid)
    join_room(f"user:{uid}")


@socketio.on("disconnect")
def on_disconnect(*args):
    manager.disconnect(request.sid)


@socketio.on("join_room")
@safe
def on_join_room(data):
    uid = _uid()
    code = (data or {}).get("code", "")
    if uid is None:
        return {"ok": False, "error": "請先登入"}
    st = manager.attach(uid, request.sid, code)
    if st is None:
        return {"ok": False, "error": "你不在這個房間"}
    join_room(f"room:{code}")
    emit("room_state", manager.snapshot(st))
    manager.broadcast(st)
    return {"ok": True, "role": st.role_of(uid), "danmaku": current_app.extensions["content"].danmaku()}


@socketio.on("sync")
@safe
def on_sync(data):
    """前端定期對時；如果這條連線還沒加入房間頻道（例如重連時漏掉），順便補加入。"""
    uid = _uid()
    code = (data or {}).get("code", "")
    if uid is None:
        return {"ok": False, "error": "請先登入"}
    manager.start_ticker(current_app._get_current_object())  # 計時器如果掛了，順便重啟
    snap = manager.sync(uid, code)
    if snap is None:
        return {"ok": False, "error": "你不在這個房間"}
    if manager.sid_room.get(request.sid) != code:
        manager.attach(uid, request.sid, code)
        join_room(f"room:{code}")
    return {"ok": True, "state": snap}


@socketio.on("leave_room")
@safe
def on_leave_room(data):
    uid = _uid()
    code = (data or {}).get("code", "")
    if uid is None:
        return
    leave_room(f"room:{code}")
    manager.sid_room.pop(request.sid, None)
    manager.leave(uid, code, explicit=True)
    return {"ok": True}


@socketio.on("start_battle")
@safe
def on_start(data):
    uid = _uid()
    err = manager.start(uid, (data or {}).get("code", "")) if uid else "請先登入"
    return {"ok": err is None, "error": err}


@socketio.on("send_line")
@safe
def on_send_line(data):
    uid = _uid()
    data = data or {}
    cid = str(data.get("cid") or "")[:40] or None
    err = manager.send_line(uid, data.get("code", ""), data.get("text", ""), cid=cid) if uid else "請先登入"
    return {"ok": err is None, "error": err}


@socketio.on("danmaku")
@safe
def on_danmaku(data):
    uid = _uid()
    data = data or {}
    if uid:
        manager.danmaku(uid, data.get("code", ""), data.get("preset"))


@socketio.on("cast_vote")
@safe
def on_vote(data):
    uid = _uid()
    data = data or {}
    try:
        target = int(data.get("voted_for"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "投票對象錯誤"}
    err = manager.vote(uid, data.get("code", ""), target) if uid else "請先登入"
    return {"ok": err is None, "error": err}


@socketio.on("invite_friend")
@safe
def on_invite(data):
    uid = _uid()
    data = data or {}
    if uid is None:
        return {"ok": False, "error": "請先登入"}
    try:
        friend = User.query.filter_by(public_no=int(data.get("friend_no"))).first()
    except (TypeError, ValueError):
        friend = None
    if not friend or not Friendship.are_friends(uid, friend.id):
        return {"ok": False, "error": "只能邀請好友"}
    if friend.is_banned:
        return {"ok": False, "error": "對方無法接受邀請"}
    topic, source, err = topic_svc.resolve(data.get("topic", ""), get_filter())
    if err:
        return {"ok": False, "error": err}
    me = db.session.get(User, uid)
    iid, err = manager.create_invite(me, friend, topic, source)
    return {"ok": err is None, "error": err, "invite_id": iid}


@socketio.on("invite_reply")
@safe
def on_invite_reply(data):
    uid = _uid()
    data = data or {}
    if uid is None:
        return {"ok": False, "error": "請先登入"}
    me = db.session.get(User, uid)
    st, err = manager.reply_invite(me, data.get("invite_id", ""), bool(data.get("accept")))
    return {"ok": err is None, "error": err, "code": st.code if st else None}
