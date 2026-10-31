"""多人房間狀態機（記憶體）＋ 資料庫紀錄。

狀態：waiting_opponent → waiting_judges → battle → voting → result
      任一等待狀態下房主離開（或邀請房的對手離開）→ cancelled
所有對外廣播都經由 Socket.IO 的 room:<code> 頻道；個人通知走 user:<id> 頻道。
"""
import random
import string
import threading
import time
import uuid
from collections import deque

from flask import current_app

from ..extensions import db, socketio
from ..models import Message, Room, RoomMember, User, Vote, utcnow
from . import leveling
from .profanity import get_filter

ACTIVE = ("waiting_opponent", "waiting_judges", "battle", "voting")
STATUS_NAMES = {
    "waiting_opponent": "等待對手", "waiting_judges": "等待評審", "battle": "對戰中",
    "voting": "投票中", "result": "結算", "cancelled": "已解散",
}
AUTO_LINE = "（嗆不出來…）"


def cfg(key):
    return current_app.config[key]


def _brief(uid):
    if uid is None:
        return None
    u = db.session.get(User, uid)
    return u.to_brief() if u else None


class RoomState:
    def __init__(self, code, room_id, host_id, topic, is_invite=False):
        self.code = code
        self.room_id = room_id
        self.host_id = host_id
        self.challenger_id = None
        self.topic = topic
        self.is_invite = is_invite
        self.status = "waiting_opponent"
        self.judges = []           # user ids，依加入順序
        self.turn_user = None
        self.seq = 0
        self.turn_deadline = None
        self.vote_deadline = None
        self.votes = {}            # judge_id -> voted_for_id
        self.lines = []            # {id, sender_id, text, seq, auto}
        self.result = None
        self.ended_at = None
        self.created_at = time.time()
        self.danmaku_log = {}      # user_id -> deque[timestamps]
        self.rev = 0               # 狀態版本號：每次廣播 +1，前端用來發現自己漏收了更新
        self.sent_cids = {}        # user_id -> 最後一次成功送出的 client_id（重送時不會重複發言）

    def players(self):
        return [u for u in (self.host_id, self.challenger_id) if u]

    def role_of(self, uid):
        if uid == self.host_id:
            return "host"
        if uid == self.challenger_id:
            return "challenger"
        if uid in self.judges:
            return "judge"
        return None


class RoomManager:
    def __init__(self):
        self.lock = threading.RLock()
        self.rooms = {}
        self.user_room = {}        # 玩家或評審目前所在房間
        self.sids = {}             # user_id -> set(sid)
        self.sid_user = {}
        self.sid_room = {}         # sid -> code
        self.pending_leave = {}    # (uid, code) -> 時間戳
        self.invites = {}
        self._ticker_started = False

    # ================= 連線 / 在線 =================
    def connect(self, uid, sid):
        with self.lock:
            self.sids.setdefault(uid, set()).add(sid)
            self.sid_user[sid] = uid

    def disconnect(self, sid):
        with self.lock:
            uid = self.sid_user.pop(sid, None)
            code = self.sid_room.pop(sid, None)
            if uid is not None:
                s = self.sids.get(uid)
                if s:
                    s.discard(sid)
                    if not s:
                        self.sids.pop(uid, None)
            if uid is not None and code and not self._in_room_socket(uid, code):
                self.pending_leave[(uid, code)] = time.time()
            return uid

    def _in_room_socket(self, uid, code):
        return any(self.sid_room.get(s) == code for s in self.sids.get(uid, ()))

    def is_online(self, uid):
        return uid in self.sids

    def online_count(self):
        return len(self.sids)

    def attach(self, uid, sid, code):
        with self.lock:
            st = self.rooms.get(code)
            if not st or st.role_of(uid) is None:
                return None
            self.sid_room[sid] = code
            self.pending_leave.pop((uid, code), None)
            return st

    # ================= 查詢 =================
    def get(self, code):
        return self.rooms.get(code)

    def current_room_of(self, uid):
        code = self.user_room.get(uid)
        st = self.rooms.get(code) if code else None
        if st and st.status in ACTIVE:
            return st
        self.user_room.pop(uid, None)
        return None

    def public_rooms(self):
        with self.lock:
            out = []
            for st in self.rooms.values():
                if st.status not in ACTIVE:
                    continue
                out.append({
                    "code": st.code, "topic": st.topic, "status": st.status,
                    "status_name": STATUS_NAMES[st.status], "judges": len(st.judges),
                    "open_seat": st.status == "waiting_opponent" and not st.is_invite,
                    "host": _brief(st.host_id), "challenger": _brief(st.challenger_id),
                })
            out.sort(key=lambda r: (not r["open_seat"], r["judges"]))
            return out

    def active_count(self):
        return sum(1 for st in self.rooms.values() if st.status in ACTIVE)

    def snapshot(self, st):
        now = time.time()
        return {
            "code": st.code, "rev": st.rev, "status": st.status, "status_name": STATUS_NAMES[st.status],
            "topic": st.topic, "is_invite": st.is_invite,
            "host": _brief(st.host_id), "challenger": _brief(st.challenger_id),
            "judges": [_brief(j) for j in st.judges],
            "judges_min": cfg("JUDGES_MIN"), "judges_max": cfg("JUDGES_MAX"),
            "turn_user": st.turn_user, "seq": st.seq,
            "total_lines": cfg("MULTI_LINES_PER_SIDE") * 2,
            "deadline_in": max(0.0, st.turn_deadline - now) if st.turn_deadline else None,
            "vote_deadline_in": max(0.0, st.vote_deadline - now) if st.vote_deadline else None,
            "voted_ids": list(st.votes.keys()),
            "online": [u for u in st.players() + st.judges if self.is_online(u)],
            "lines": st.lines, "result": st.result,
            "max_chars": cfg("MULTI_MAX_CHARS"),
        }

    def broadcast(self, st):
        st.rev += 1
        socketio.emit("room_state", self.snapshot(st), to=f"room:{st.code}")

    def sync(self, uid, code):
        """前端定期來對時：回傳最新狀態（只有房間成員可以拿）。"""
        with self.lock:
            st = self.rooms.get(code)
            if not st or st.role_of(uid) is None:
                return None
            return self.snapshot(st)

    # ================= 建房 / 加入 =================
    def _new_code(self):
        while True:
            code = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
            if code not in self.rooms and not Room.query.filter_by(code=code).first():
                return code

    def busy_error(self, uid):
        st = self.current_room_of(uid)
        if st:
            return f"你已經在房間 {st.code}（{STATUS_NAMES[st.status]}），請先離開", st.code
        return None, None

    def create_room(self, host, topic, topic_source, challenger=None):
        with self.lock:
            code = self._new_code()
            room = Room(code=code, host_id=host.id, topic=topic, topic_source=topic_source,
                        is_invite=challenger is not None, status="waiting_opponent")
            db.session.add(room)
            db.session.flush()
            db.session.add(RoomMember(room_id=room.id, user_id=host.id, role="host"))
            st = RoomState(code, room.id, host.id, topic, is_invite=challenger is not None)
            if challenger is not None:
                room.challenger_id = challenger.id
                room.status = "waiting_judges"
                db.session.add(RoomMember(room_id=room.id, user_id=challenger.id, role="challenger"))
                st.challenger_id = challenger.id
                st.status = "waiting_judges"
                self.user_room[challenger.id] = code
            db.session.commit()
            self.rooms[code] = st
            self.user_room[host.id] = code
            return st

    def join_challenger(self, user, code):
        with self.lock:
            st = self.rooms.get(code)
            if not st or st.status != "waiting_opponent":
                return None, "這個房間已經有對手或已結束"
            if st.is_invite:
                return None, "這是好友邀請房"
            if user.id == st.host_id:
                return st, None
            msg, _ = self.busy_error(user.id)
            if msg:
                return None, msg
            st.challenger_id = user.id
            st.status = "waiting_judges"
            self.user_room[user.id] = code
            room = db.session.get(Room, st.room_id)
            room.challenger_id = user.id
            room.status = st.status
            self._add_member(st.room_id, user.id, "challenger")
            db.session.commit()
            self.broadcast(st)
            return st, None

    def join_random_judge(self, user):
        with self.lock:
            msg, code = self.busy_error(user.id)
            if msg:
                st = self.rooms.get(code)
                if st and st.role_of(user.id) == "judge":
                    return st, None
                return None, msg
            jmin, jmax = cfg("JUDGES_MIN"), cfg("JUDGES_MAX")
            pool = [st for st in self.rooms.values()
                    if st.status in ("waiting_opponent", "waiting_judges", "battle")
                    and len(st.judges) < jmax and user.id not in st.players()]
            if not pool:
                return None, "目前沒有需要評審的房間，等等再試試"
            tiers = [
                [s for s in pool if s.status == "waiting_judges" and len(s.judges) < jmin],
                [s for s in pool if s.status in ("waiting_judges", "waiting_opponent")],
                pool,
            ]
            for tier in tiers:
                if tier:
                    fewest = min(len(s.judges) for s in tier)
                    st = random.choice([s for s in tier if len(s.judges) == fewest])
                    break
            st.judges.append(user.id)
            self.user_room[user.id] = st.code
            self._add_member(st.room_id, user.id, "judge")
            db.session.commit()
            self.broadcast(st)
            return st, None

    def join_judge(self, user, code):
        """用邀請連結指定加入某一間房當評審。"""
        with self.lock:
            st = self.rooms.get(code)
            if not st or st.status not in ("waiting_opponent", "waiting_judges", "battle"):
                return None, "這個房間已經結束或不存在"
            if st.role_of(user.id):
                return st, None
            if user.id in st.players():
                return st, None
            msg, _ = self.busy_error(user.id)
            if msg:
                return None, msg
            if len(st.judges) >= cfg("JUDGES_MAX"):
                return None, "評審席已經滿了"
            st.judges.append(user.id)
            self.user_room[user.id] = st.code
            self._add_member(st.room_id, user.id, "judge")
            db.session.commit()
            self.broadcast(st)
            return st, None

    @staticmethod
    def _add_member(room_id, uid, role):
        m = RoomMember.query.filter_by(room_id=room_id, user_id=uid).first()
        if m:
            m.role = role
        else:
            db.session.add(RoomMember(room_id=room_id, user_id=uid, role=role))

    # ================= 對戰流程 =================
    def start(self, uid, code):
        with self.lock:
            st = self.rooms.get(code)
            if not st or st.host_id != uid:
                return "只有房主可以開始"
            if st.status != "waiting_judges" or not st.challenger_id:
                return "還沒有對手"
            if len(st.judges) < cfg("JUDGES_MIN"):
                return f"評審至少要 {cfg('JUDGES_MIN')} 人才能開始"
            if not self.is_online(st.challenger_id):
                return "對手目前不在線上"
            st.status = "battle"
            st.seq = 0
            st.turn_user = st.host_id
            st.turn_deadline = time.time() + cfg("MULTI_TURN_SECONDS")
            self._db_status(st)
            self.broadcast(st)
            return None

    def send_line(self, uid, code, text, auto=False, cid=None):
        with self.lock:
            st = self.rooms.get(code)
            if cid and st and st.sent_cids.get(uid) == cid:
                return None  # 同一句話因為網路重送了第二次：當作成功，不重複發言
            if not st or st.status != "battle":
                return "現在不能發言"
            if st.turn_user != uid:
                return "還沒輪到你"
            if not auto:
                text = (text or "").strip()
                err = validate_english(text, cfg("MULTI_MAX_CHARS"))
                if err:
                    return err
                filtered = get_filter().clean(text)
            else:
                text = filtered = AUTO_LINE
            st.seq += 1
            msg = Message(room_id=st.room_id, sender_id=uid, seq=st.seq, raw_text=text, filtered_text=filtered)
            db.session.add(msg)
            db.session.commit()
            line = {"id": msg.id, "sender_id": uid, "text": filtered, "seq": st.seq, "auto": auto,
                    "masked": filtered != text}
            st.lines.append(line)
            if cid:
                st.sent_cids[uid] = cid
            socketio.emit("new_line", line, to=f"room:{st.code}")
            if st.seq >= cfg("MULTI_LINES_PER_SIDE") * 2:
                st.status = "voting"
                st.turn_user = None
                st.turn_deadline = None
                st.vote_deadline = time.time() + cfg("VOTE_SECONDS")
                self._db_status(st)
                if not st.judges:
                    self._finalize(st)
            else:
                st.turn_user = st.challenger_id if uid == st.host_id else st.host_id
                st.turn_deadline = time.time() + cfg("MULTI_TURN_SECONDS")
            self.broadcast(st)
            return None

    def danmaku(self, uid, code, idx):
        with self.lock:
            st = self.rooms.get(code)
            if not st or uid not in st.judges or st.status not in ("battle", "voting", "waiting_judges"):
                return
            presets = current_app.extensions["content"].danmaku()
            if not isinstance(idx, int) or not 0 <= idx < len(presets):
                return
            q = st.danmaku_log.setdefault(uid, deque())
            now = time.time()
            while q and now - q[0] > 1.0:
                q.popleft()
            if len(q) >= cfg("DANMAKU_PER_SECOND"):
                return
            q.append(now)
            u = db.session.get(User, uid)
            socketio.emit("danmaku_fx", {"text": presets[idx], "by": u.nickname if u else ""},
                          to=f"room:{st.code}")

    def vote(self, uid, code, voted_for):
        with self.lock:
            st = self.rooms.get(code)
            if not st or st.status != "voting":
                return "現在不是投票時間"
            if uid not in st.judges:
                return "只有評審可以投票"
            if uid in st.votes:
                return "你已經投過票了"
            if voted_for not in st.players():
                return "投票對象錯誤"
            st.votes[uid] = voted_for
            db.session.add(Vote(room_id=st.room_id, judge_id=uid, voted_for_id=voted_for))
            db.session.commit()
            if all(j in st.votes for j in st.judges):
                self._finalize(st)
            self.broadcast(st)
            return None

    def _finalize(self, st, forfeit_by=None):
        vh = sum(1 for v in st.votes.values() if v == st.host_id)
        vc = sum(1 for v in st.votes.values() if v == st.challenger_id)
        if forfeit_by:
            winner = st.challenger_id if forfeit_by == st.host_id else st.host_id
        else:
            winner = st.host_id if vh > vc else st.challenger_id if vc > vh else None
        exp = {}
        host, chal = db.session.get(User, st.host_id), db.session.get(User, st.challenger_id)
        if winner:
            loser = chal if winner == st.host_id else host
            win_user = host if winner == st.host_id else chal
            amount = min(cfg("EXP_MULTI_WIN_CAP"),
                         cfg("EXP_MULTI_WIN_BASE") + cfg("EXP_MULTI_WIN_PER_VOTE") * abs(vh - vc))
            exp[win_user.id] = leveling.add_exp(win_user, amount)
            if loser and not forfeit_by:
                exp[loser.id] = leveling.add_exp(loser, cfg("EXP_MULTI_LOSE"))
        else:
            for u in (host, chal):
                if u:
                    exp[u.id] = leveling.add_exp(u, cfg("EXP_MULTI_DRAW"))
        for j in st.votes:
            ju = db.session.get(User, j)
            if ju:
                exp[ju.id] = leveling.add_exp(ju, cfg("EXP_JUDGE_VOTE"))
        st.status = "result"
        st.turn_user = st.turn_deadline = st.vote_deadline = None
        st.result = {"votes_host": vh, "votes_challenger": vc, "winner_id": winner,
                     "forfeit_by": forfeit_by, "exp": {str(k): v for k, v in exp.items()}}
        room = db.session.get(Room, st.room_id)
        room.winner_id = winner
        self._end(st, "result")
        db.session.commit()
        socketio.emit("vote_result", st.result, to=f"room:{st.code}")

    def _cancel(self, st, reason):
        st.status = "cancelled"
        st.turn_user = st.turn_deadline = st.vote_deadline = None
        st.result = {"cancel_reason": reason}
        self._end(st, "cancelled")
        db.session.commit()
        self.broadcast(st)

    def _end(self, st, status):
        room = db.session.get(Room, st.room_id)
        room.status = status
        room.ended_at = utcnow()
        st.ended_at = time.time()
        for uid in st.players() + st.judges:
            if self.user_room.get(uid) == st.code:
                self.user_room.pop(uid, None)

    def _db_status(self, st):
        room = db.session.get(Room, st.room_id)
        room.status = st.status
        room.challenger_id = st.challenger_id
        db.session.commit()

    # ================= 離開 =================
    def leave(self, uid, code, explicit=True):
        with self.lock:
            st = self.rooms.get(code)
            if not st:
                return
            role = st.role_of(uid)
            if self.user_room.get(uid) == code:
                self.user_room.pop(uid, None)
            if role is None or st.status in ("result", "cancelled"):
                return
            if role == "judge":
                st.judges.remove(uid)
                if st.status == "voting" and st.judges and all(j in st.votes for j in st.judges):
                    self._finalize(st)
                elif st.status == "voting" and not st.judges:
                    self._finalize(st)
                self.broadcast(st)
                return
            if st.status in ("waiting_opponent", "waiting_judges"):
                if role == "host" or st.is_invite:
                    self._cancel(st, "房主離開了" if role == "host" else "對手離開了邀請房")
                else:
                    st.challenger_id = None
                    st.status = "waiting_opponent"
                    self._db_status(st)
                    self.broadcast(st)
            elif st.status == "battle" and explicit:
                self._finalize(st, forfeit_by=uid)
                self.broadcast(st)
            # 投票中玩家離開不影響；對戰中斷線則由計時器自動送出「嗆不出來」

    def kick_user(self, uid, reason="帳號已被封禁"):
        with self.lock:
            st = self.current_room_of(uid)
            if st:
                role = st.role_of(uid)
                if role == "judge":
                    self.leave(uid, st.code)
                elif st.status in ("battle", "voting"):
                    self._cancel(st, "有玩家被服主封禁，本場不計")
                else:
                    self.leave(uid, st.code)
            socketio.emit("kicked", {"reason": reason}, to=f"user:{uid}")
            for sid in list(self.sids.get(uid, ())):
                try:
                    socketio.server.disconnect(sid, namespace="/")
                except Exception:  # noqa: BLE001
                    pass

    # ================= 好友戰鬥邀請 =================
    def create_invite(self, from_user, to_user, topic, topic_source):
        with self.lock:
            msg, _ = self.busy_error(from_user.id)
            if msg:
                return None, msg
            if not self.is_online(to_user.id):
                return None, "好友目前不在線上"
            if self.current_room_of(to_user.id):
                return None, "好友正在其他房間"
            iid = uuid.uuid4().hex[:12]
            self.invites[iid] = {"from": from_user.id, "to": to_user.id, "topic": topic,
                                 "topic_source": topic_source,
                                 "expires": time.time() + cfg("INVITE_SECONDS")}
            socketio.emit("battle_invite", {"invite_id": iid, "from": from_user.to_brief(), "topic": topic,
                                            "seconds": cfg("INVITE_SECONDS")}, to=f"user:{to_user.id}")
            return iid, None

    def reply_invite(self, user, iid, accept):
        with self.lock:
            inv = self.invites.pop(iid, None)
            if not inv or inv["to"] != user.id or inv["expires"] < time.time():
                return None, "邀請已失效"
            if not accept:
                socketio.emit("invite_declined", {"by": user.nickname}, to=f"user:{inv['from']}")
                return None, None
            host = db.session.get(User, inv["from"])
            if not host or host.is_banned:
                return None, "邀請已失效"
            for uid in (host.id, user.id):
                msg, _ = self.busy_error(uid)
                if msg:
                    return None, "有人已經在其他房間了"
            st = self.create_room(host, inv["topic"], inv["topic_source"], challenger=user)
            for uid in (host.id, user.id):
                socketio.emit("invite_accepted", {"code": st.code}, to=f"user:{uid}")
            return st, None

    # ================= 計時器 =================
    def _safe(self, what, fn, *args):
        try:
            fn(*args)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            current_app.logger.exception("ticker: %s 失敗", what)

    def tick(self):
        now = time.time()
        self.last_tick = now
        with self.lock:
            for (uid, code), t in list(self.pending_leave.items()):
                if now - t >= cfg("DISCONNECT_GRACE"):
                    self.pending_leave.pop((uid, code), None)
                    if not self._in_room_socket(uid, code):
                        self._safe(f"離線處理 {code}", self.leave, uid, code, False)
            for st in list(self.rooms.values()):
                if st.status == "battle" and st.turn_deadline and now >= st.turn_deadline:
                    self._safe(f"逾時自動發言 {st.code}", self.send_line, st.turn_user, st.code, None, True)
                elif st.status == "voting" and st.vote_deadline and now >= st.vote_deadline:
                    self._safe(f"投票結算 {st.code}", self._finalize_and_broadcast, st)
                elif st.status in ("waiting_opponent", "waiting_judges") and now - st.created_at > 3600:
                    self._safe(f"自動解散 {st.code}", self._cancel, st, "等待太久，房間自動解散")
                elif st.ended_at and now - st.ended_at > 900:
                    self.rooms.pop(st.code, None)
            for iid, inv in list(self.invites.items()):
                if inv["expires"] < now:
                    self.invites.pop(iid, None)

    def _finalize_and_broadcast(self, st):
        self._finalize(st)
        self.broadcast(st)

    last_tick = 0.0

    def start_ticker(self, app):
        """啟動每秒計時器；如果計時器執行緒掛了（超過 10 秒沒心跳），下次有人連線時會自動重啟。"""
        with self.lock:
            if self._ticker_started and time.time() - self.last_tick < 10:
                return
            if self._ticker_started:
                app.logger.warning("ticker 超過 10 秒沒有心跳，重新啟動")
            self._ticker_started = True
            self.last_tick = time.time()

        def loop():
            while True:
                socketio.sleep(1)
                try:
                    with app.app_context():
                        self.tick()
                        db.session.remove()
                except Exception as e:  # noqa: BLE001
                    app.logger.exception("ticker error: %s", e)

        socketio.start_background_task(loop)


import re  # noqa: E402

CJK_OR_FULLWIDTH = re.compile(r"[　-〿぀-ヿ㐀-鿿가-힯豈-﫿＀-￯]")


def validate_english(text, max_chars):
    if not text:
        return "請輸入內容"
    if len(text) > max_chars:
        return f"最多 {max_chars} 個字元"
    if CJK_OR_FULLWIDTH.search(text):
        return "English only! 只能用英文嗆"
    if not re.search(r"[A-Za-z]", text):
        return "至少要有一個英文字"
    return None


manager = RoomManager()
