from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Message, Report, Room, RoomMember, User
from ..services import topics as topic_svc
from ..services.profanity import get_filter
from ..services.room_manager import STATUS_NAMES, manager

bp = Blueprint("multi", __name__)


@bp.route("/multi")
@login_required
def lobby():
    return render_template("multi/lobby.html", rooms=manager.public_rooms(),
                           current_room=manager.current_room_of(current_user.id))


@bp.route("/api/multi/rooms")
@login_required
def api_rooms():
    return jsonify(manager.public_rooms())


@bp.route("/multi/create", methods=["POST"])
@login_required
def create():
    msg, code = manager.busy_error(current_user.id)
    if msg:
        flash(msg, "error")
        return redirect(url_for("multi.room", code=code))
    topic, source, err = topic_svc.resolve(request.form.get("topic", ""), get_filter())
    if err:
        flash(err, "error")
        return redirect(url_for("multi.lobby"))
    st = manager.create_room(current_user, topic, source)
    return redirect(url_for("multi.room", code=st.code))


@bp.route("/multi/join/<code>", methods=["POST"])
@login_required
def join(code):
    st, err = manager.join_challenger(current_user, code.upper())
    if err:
        flash(err, "error")
        return redirect(url_for("multi.lobby"))
    return redirect(url_for("multi.room", code=st.code))


@bp.route("/multi/judge", methods=["POST"])
@login_required
def judge():
    st, err = manager.join_random_judge(current_user)
    if err:
        flash(err, "error")
        return redirect(url_for("multi.lobby"))
    return redirect(url_for("multi.room", code=st.code))


@bp.route("/multi/r/<code>")
@login_required
def invite(code):
    """邀請連結：房主複製給朋友。沒登入會先到登入頁，登入後回到這裡選擇當挑戰者或評審。"""
    code = code.upper()
    st = manager.get(code)
    if st and st.role_of(current_user.id):
        return redirect(url_for("multi.room", code=code))
    if st is None or st.status not in ("waiting_opponent", "waiting_judges", "battle"):
        r = Room.query.filter_by(code=code).first()
        if r and RoomMember.query.filter_by(room_id=r.id, user_id=current_user.id).first():
            return redirect(url_for("multi.result", code=code))
        flash("這個邀請連結的房間已經結束或不存在", "error")
        return redirect(url_for("multi.lobby"))
    busy_msg, busy_code = manager.busy_error(current_user.id)
    snap = manager.snapshot(st)
    can_challenge = st.status == "waiting_opponent" and not st.is_invite
    can_judge = st.status in ("waiting_opponent", "waiting_judges", "battle") and len(st.judges) < snap["judges_max"]
    return render_template("multi/invite.html", room=snap, code=code, can_challenge=can_challenge,
                           can_judge=can_judge, busy_msg=busy_msg, busy_code=busy_code)


@bp.route("/multi/r/<code>/judge", methods=["POST"])
@login_required
def judge_room(code):
    st, err = manager.join_judge(current_user, code.upper())
    if err:
        flash(err, "error")
        return redirect(url_for("multi.lobby"))
    return redirect(url_for("multi.room", code=st.code))


@bp.route("/multi/room/<code>")
@login_required
def room(code):
    st = manager.get(code)
    if st is None or st.role_of(current_user.id) is None:
        r = Room.query.filter_by(code=code).first()
        if r and RoomMember.query.filter_by(room_id=r.id, user_id=current_user.id).first():
            return redirect(url_for("multi.result", code=code))
        if st is not None:  # 房間還在：導到邀請頁讓他選擇加入方式
            return redirect(url_for("multi.invite", code=code))
        flash("你不在這個房間", "error")
        return redirect(url_for("multi.lobby"))
    return render_template("multi/room.html", code=code, role=st.role_of(current_user.id),
                           invite_path=url_for("multi.invite", code=code))


@bp.route("/multi/result/<code>")
@login_required
def result(code):
    r = Room.query.filter_by(code=code).first_or_404()
    if not RoomMember.query.filter_by(room_id=r.id, user_id=current_user.id).first() and not current_user.is_admin:
        abort(404)
    msgs = Message.query.filter_by(room_id=r.id).order_by(Message.seq).all()
    from ..models import Vote
    votes = Vote.query.filter_by(room_id=r.id).all()
    vh = sum(1 for v in votes if v.voted_for_id == r.host_id)
    vc = sum(1 for v in votes if v.voted_for_id == r.challenger_id)
    return render_template("multi/result.html", room=r, msgs=msgs, vh=vh, vc=vc,
                           status_name=STATUS_NAMES.get(r.status, r.status))


@bp.route("/report", methods=["POST"])
@login_required
def report():
    data = request.get_json(silent=True) or request.form
    try:
        mid = int(data.get("message_id"))
    except (TypeError, ValueError):
        return jsonify(ok=False, error="參數錯誤"), 400
    msg = db.session.get(Message, mid)
    if not msg:
        return jsonify(ok=False, error="找不到訊息"), 404
    if not RoomMember.query.filter_by(room_id=msg.room_id, user_id=current_user.id).first():
        return jsonify(ok=False, error="你不在這個房間"), 403
    if msg.sender_id == current_user.id:
        return jsonify(ok=False, error="不能檢舉自己"), 400
    if Report.query.filter_by(reporter_id=current_user.id, message_id=mid).first():
        return jsonify(ok=True, already=True)
    reason = (data.get("reason") or "").strip()[:200]
    db.session.add(Report(reporter_id=current_user.id, target_user_id=msg.sender_id, message_id=mid,
                          room_id=msg.room_id, reason=reason))
    db.session.commit()
    return jsonify(ok=True)


@bp.route("/multi/history")
@login_required
def history():
    rows = (db.session.query(Room, RoomMember.role)
            .join(RoomMember, RoomMember.room_id == Room.id)
            .filter(RoomMember.user_id == current_user.id)
            .order_by(Room.created_at.desc()).limit(50).all())
    return render_template("multi/history.html", rows=rows, status_names=STATUS_NAMES, User=User)
