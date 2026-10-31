from functools import wraps

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Message, Report, Room, User, utcnow
from ..services import mailer
from ..services.content_store import DIFFICULTIES
from ..services.room_manager import manager

bp = Blueprint("admin", __name__, url_prefix="/admin")


def admin_required(f):
    @wraps(f)
    @login_required
    def wrapper(*a, **kw):
        if not current_user.is_admin:
            # 不是服主：顯示原因，方便自己排查 ADMIN_EMAILS 設定（只顯示自己的資訊與名單數量，不會列出名單）
            emails = current_app.config.get("ADMIN_EMAILS") or set()
            return render_template("admin/forbidden.html", email=current_user.email,
                                   verified=current_user.is_verified, list_count=len(emails),
                                   in_list=current_user.email.lower() in emails), 403
        return f(*a, **kw)
    return wrapper


@bp.route("/")
@admin_required
def dashboard():
    stats = {
        "users": User.query.count(),
        "verified": User.query.filter_by(is_verified=True).count(),
        "banned": User.query.filter_by(is_banned=True).count(),
        "online": manager.online_count(),
        "rooms": manager.active_count(),
        "reports": Report.query.filter_by(status="open").count(),
        "battles": Room.query.filter_by(status="result").count(),
    }
    return render_template("admin/dashboard.html", stats=stats)


@bp.route("/users")
@admin_required
def users():
    q = request.args.get("q", "").strip().lstrip("#")
    query = User.query
    if q:
        conds = [User.email.ilike(f"%{q}%"), User.nickname.ilike(f"%{q}%")]
        if q.isdigit():
            conds.append(User.public_no == int(q))
        query = query.filter(db.or_(*conds))
    rows = query.order_by(User.created_at.desc()).limit(200).all()
    return render_template("admin/users.html", rows=rows, q=q)


def _ban(user, reason):
    if user.is_admin:
        flash("不能封禁服主帳號", "error")
        return False
    user.is_banned = True
    user.banned_reason = reason or "違反使用規範"
    db.session.commit()
    manager.kick_user(user.id, user.banned_reason)
    return True


@bp.route("/users/<int:uid>/ban", methods=["POST"])
@admin_required
def ban(uid):
    user = db.get_or_404(User, uid)
    if _ban(user, request.form.get("reason", "").strip()):
        Report.query.filter_by(target_user_id=uid, status="open").update(
            {"status": "banned", "handled_by": current_user.id, "handled_at": utcnow()})
        db.session.commit()
        flash(f"已封禁 {user.nickname}（#{user.public_no}）", "ok")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<int:uid>/unban", methods=["POST"])
@admin_required
def unban(uid):
    user = db.get_or_404(User, uid)
    user.is_banned = False
    user.banned_reason = None
    db.session.commit()
    flash(f"已解封 {user.nickname}", "ok")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<int:uid>/verify", methods=["POST"])
@admin_required
def force_verify(uid):
    user = db.get_or_404(User, uid)
    user.is_verified = True
    db.session.commit()
    flash(f"已手動驗證 {user.email}", "ok")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<int:uid>/resend", methods=["POST"])
@admin_required
def resend(uid):
    user = db.get_or_404(User, uid)
    link = mailer.send_verify_mail(user)
    flash(f"已重寄驗證信給 {user.email}" + (f"（開發模式連結：{link}）" if link else ""), "ok")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/reports")
@admin_required
def reports():
    status = request.args.get("status", "open")
    rows = Report.query.filter_by(status=status).order_by(Report.created_at.desc()).limit(200).all()
    context = {}
    for r in rows:
        if r.message:
            context[r.id] = Message.query.filter(
                Message.room_id == r.message.room_id,
                Message.seq.between(r.message.seq - 3, r.message.seq + 3)).order_by(Message.seq).all()
    return render_template("admin/reports.html", rows=rows, status=status, context=context)


@bp.route("/reports/<int:rid>/<action>", methods=["POST"])
@admin_required
def handle_report(rid, action):
    r = db.get_or_404(Report, rid)
    if action == "dismiss":
        r.status = "dismissed"
        flash("已駁回檢舉", "ok")
    elif action == "ban":
        if _ban(r.target, request.form.get("reason", "").strip() or f"被檢舉：{r.reason or '不當言論'}"):
            Report.query.filter_by(target_user_id=r.target_user_id, status="open").update(
                {"status": "banned", "handled_by": current_user.id, "handled_at": utcnow()})
            r.status = "banned"
            flash(f"已封禁 {r.target.nickname}", "ok")
    else:
        abort(400)
    r.handled_by = current_user.id
    r.handled_at = utcnow()
    db.session.commit()
    return redirect(url_for("admin.reports"))


@bp.route("/content", methods=["GET", "POST"])
@admin_required
def content():
    store = current_app.extensions["content"]
    if request.method == "POST":
        store.clear_cache()
        flash("已重新載入所有 TXT", "ok")
        return redirect(url_for("admin.content"))
    scripts = [(k, n, store.list_scripts(k, include_broken=True)) for k, n in DIFFICULTIES]
    return render_template("admin/content.html", scripts=scripts, badwords=len(store.badwords()),
                           topics=store.topics(), danmaku=store.danmaku(), root=store.root)
