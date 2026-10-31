from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Friendship, Room, RoomMember, ScriptClear, User
from ..services.content_store import DIFFICULTIES
from ..services.room_manager import manager

bp = Blueprint("social", __name__)


def _friend_rows(uid):
    rows = Friendship.query.filter(
        db.or_(Friendship.requester_id == uid, Friendship.addressee_id == uid)).all()
    friends, incoming, outgoing = [], [], []
    for f in rows:
        other = f.addressee if f.requester_id == uid else f.requester
        item = {"f": f, "user": other, "online": manager.is_online(other.id),
                "busy": manager.current_room_of(other.id) is not None}
        if f.status == "accepted":
            friends.append(item)
        elif f.addressee_id == uid:
            incoming.append(item)
        else:
            outgoing.append(item)
    friends.sort(key=lambda i: (not i["online"], i["user"].nickname))
    return friends, incoming, outgoing


@bp.route("/friends")
@login_required
def friends():
    friends, incoming, outgoing = _friend_rows(current_user.id)
    return render_template("social/friends.html", friends=friends, incoming=incoming, outgoing=outgoing)


@bp.route("/api/friends/online")
@login_required
def api_online():
    friends, _, _ = _friend_rows(current_user.id)
    return jsonify({str(i["user"].public_no): {"online": i["online"], "busy": i["busy"]} for i in friends})


@bp.route("/friends/add", methods=["POST"])
@login_required
def add():
    raw = request.form.get("public_no", "").strip().lstrip("#")
    if not raw.isdigit():
        flash("請輸入對方的六位數編號", "error")
        return redirect(url_for("social.friends"))
    other = User.query.filter_by(public_no=int(raw)).first()
    if not other or not other.is_verified:
        flash("找不到這個編號", "error")
    elif other.id == current_user.id:
        flash("不能加自己為好友", "error")
    else:
        f = Friendship.between(current_user.id, other.id)
        if f and f.status == "accepted":
            flash("你們已經是好友了", "error")
        elif f and f.addressee_id == current_user.id:
            f.status = "accepted"
            db.session.commit()
            flash(f"已和 {other.nickname} 成為好友", "ok")
        elif f:
            flash("已經送出過邀請，等對方確認", "error")
        else:
            db.session.add(Friendship(requester_id=current_user.id, addressee_id=other.id))
            db.session.commit()
            flash(f"已送出好友邀請給 {other.nickname}", "ok")
    return redirect(request.referrer or url_for("social.friends"))


@bp.route("/friends/<int:fid>/<action>", methods=["POST"])
@login_required
def respond(fid, action):
    f = db.session.get(Friendship, fid)
    if not f or current_user.id not in (f.requester_id, f.addressee_id):
        abort(404)
    if action == "accept" and f.addressee_id == current_user.id and f.status == "pending":
        f.status = "accepted"
        flash("已成為好友", "ok")
    elif action in ("decline", "remove", "cancel"):
        db.session.delete(f)
        flash("已移除", "ok")
    db.session.commit()
    return redirect(url_for("social.friends"))


@bp.route("/profile/<int:public_no>")
@login_required
def profile(public_no):
    user = User.query.filter_by(public_no=public_no).first_or_404()
    clears = {k: ScriptClear.query.filter_by(user_id=user.id, difficulty=k).count() for k, _ in DIFFICULTIES}
    played = RoomMember.query.join(Room, Room.id == RoomMember.room_id).filter(
        RoomMember.user_id == user.id, RoomMember.role != "judge", Room.status == "result").count()
    wins = Room.query.filter_by(winner_id=user.id, status="result").count()
    judged = RoomMember.query.filter_by(user_id=user.id, role="judge").count()
    rel = Friendship.between(current_user.id, user.id) if user.id != current_user.id else None
    return render_template("social/profile.html", user=user, clears=clears, diffs=DIFFICULTIES,
                           played=played, wins=wins, judged=judged, rel=rel)
