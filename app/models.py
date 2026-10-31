import random
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


THEMES = {"comic": "漫畫對嗆", "line": "LINE 擬真貼圖"}


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    public_no = db.Column(db.Integer, unique=True, nullable=False, index=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False, default="")
    nickname = db.Column(db.String(32), nullable=False)
    is_verified = db.Column(db.Boolean, default=False, nullable=False)
    is_admin = db.Column(db.Boolean, default=False, nullable=False)
    is_banned = db.Column(db.Boolean, default=False, nullable=False)
    banned_reason = db.Column(db.String(255))
    level = db.Column(db.Integer, default=1, nullable=False)
    exp = db.Column(db.Integer, default=0, nullable=False)  # 累計總 EXP
    theme = db.Column(db.String(16), default="comic", nullable=False)
    translator = db.Column(db.Boolean, default=False, nullable=False)  # 翻譯蒟蒻：單人模式顯示對手中文，EXP 打折
    last_mail_sent = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow)

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return bool(self.password_hash) and check_password_hash(self.password_hash, pw)

    @staticmethod
    def new_public_no():
        while True:
            no = random.randint(100000, 999999)
            if not User.query.filter_by(public_no=no).first():
                return no

    def to_brief(self):
        from .services.leveling import title_for_level
        t = title_for_level(self.level)
        return {"id": self.id, "no": self.public_no, "name": self.nickname,
                "level": self.level, "title": t["name"], "badge": t["badge"]}


class SingleRun(db.Model):
    __tablename__ = "single_runs"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    difficulty = db.Column(db.String(16), nullable=False)
    script_file = db.Column(db.String(255), nullable=False)
    result = db.Column(db.String(8), default="playing")  # playing / win / lose
    final_aura = db.Column(db.Integer)
    duration_s = db.Column(db.Integer)
    exp_gained = db.Column(db.Integer, default=0)
    state = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime, default=utcnow)
    finished_at = db.Column(db.DateTime)

    user = db.relationship("User")


class ScriptClear(db.Model):
    __tablename__ = "script_clears"
    __table_args__ = (db.UniqueConstraint("user_id", "difficulty", "script_file"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    difficulty = db.Column(db.String(16), nullable=False)
    script_file = db.Column(db.String(255), nullable=False)
    first_cleared_at = db.Column(db.DateTime, default=utcnow)


class Friendship(db.Model):
    __tablename__ = "friendships"
    __table_args__ = (db.UniqueConstraint("requester_id", "addressee_id"),)
    id = db.Column(db.Integer, primary_key=True)
    requester_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    addressee_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    status = db.Column(db.String(12), default="pending")  # pending / accepted
    created_at = db.Column(db.DateTime, default=utcnow)

    requester = db.relationship("User", foreign_keys=[requester_id])
    addressee = db.relationship("User", foreign_keys=[addressee_id])

    @staticmethod
    def between(a_id, b_id):
        return Friendship.query.filter(
            db.or_(
                db.and_(Friendship.requester_id == a_id, Friendship.addressee_id == b_id),
                db.and_(Friendship.requester_id == b_id, Friendship.addressee_id == a_id),
            )
        ).first()

    @staticmethod
    def are_friends(a_id, b_id):
        f = Friendship.between(a_id, b_id)
        return f is not None and f.status == "accepted"


class Room(db.Model):
    __tablename__ = "rooms"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(8), unique=True, nullable=False, index=True)
    host_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    challenger_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    topic = db.Column(db.String(64), nullable=False)
    topic_source = db.Column(db.String(8), default="random")  # custom / random
    is_invite = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(20), default="waiting_opponent")
    winner_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utcnow)
    ended_at = db.Column(db.DateTime)

    host = db.relationship("User", foreign_keys=[host_id])
    challenger = db.relationship("User", foreign_keys=[challenger_id])


class RoomMember(db.Model):
    __tablename__ = "room_members"
    __table_args__ = (db.UniqueConstraint("room_id", "user_id"),)
    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey("rooms.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    role = db.Column(db.String(12), nullable=False)  # host / challenger / judge


class Message(db.Model):
    __tablename__ = "messages"
    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey("rooms.id"), nullable=False, index=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    seq = db.Column(db.Integer, nullable=False)
    raw_text = db.Column(db.String(400), nullable=False)
    filtered_text = db.Column(db.String(400), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    sender = db.relationship("User")


class Vote(db.Model):
    __tablename__ = "votes"
    __table_args__ = (db.UniqueConstraint("room_id", "judge_id"),)
    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey("rooms.id"), nullable=False)
    judge_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    voted_for_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)


class Report(db.Model):
    __tablename__ = "reports"
    id = db.Column(db.Integer, primary_key=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    target_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    message_id = db.Column(db.Integer, db.ForeignKey("messages.id"))
    room_id = db.Column(db.Integer, db.ForeignKey("rooms.id"))
    reason = db.Column(db.String(255), default="")
    status = db.Column(db.String(12), default="open")  # open / dismissed / banned
    handled_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    handled_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow)

    reporter = db.relationship("User", foreign_keys=[reporter_id])
    target = db.relationship("User", foreign_keys=[target_user_id])
    message = db.relationship("Message")
    room = db.relationship("Room")
