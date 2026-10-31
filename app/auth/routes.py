import re
from datetime import timedelta

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from ..extensions import db
from ..models import User, utcnow
from ..services import mailer
from ..services.profanity import get_filter

bp = Blueprint("auth", __name__)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RESEND_COOLDOWN = 60


def _cooldown_left(user):
    if not user.last_mail_sent:
        return 0
    left = RESEND_COOLDOWN - (utcnow() - user.last_mail_sent).total_seconds()
    return max(0, int(left))


def _mail_sent(user, link):
    user.last_mail_sent = utcnow()
    db.session.commit()
    return link


def validate_nickname(nick):
    nick = (nick or "").strip()
    if not 2 <= len(nick) <= 16:
        return "暱稱長度需 2–16 字"
    if get_filter().has_profanity(nick):
        return "暱稱含有不當字詞"
    return None


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.lobby"))
    form = {"email": "", "nickname": ""}
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        nickname = request.form.get("nickname", "").strip()
        pw, pw2 = request.form.get("password", ""), request.form.get("password2", "")
        form = {"email": email, "nickname": nickname}
        error = None
        if not EMAIL_RE.match(email):
            error = "Email 格式不正確"
        elif (err := validate_nickname(nickname)):
            error = err
        elif len(pw) < 8:
            error = "密碼至少 8 碼"
        elif pw != pw2:
            error = "兩次密碼不一致"
        elif User.query.filter_by(email=email).first():
            error = "這個 Email 已經註冊過了"
        if error:
            flash(error, "error")
        else:
            user = User(email=email, nickname=nickname, public_no=User.new_public_no())
            user.set_password(pw)
            db.session.add(user)
            db.session.commit()
            link = _mail_sent(user, mailer.send_verify_mail(user))
            return render_template("auth/check_email.html", email=email, dev_link=link)
    return render_template("auth/register.html", form=form)


@bp.route("/verify/<token>")
def verify(token):
    data, err = mailer.read_verify_token(token)
    if err:
        flash(err, "error")
        return redirect(url_for("auth.login"))
    user = db.session.get(User, data["uid"])
    if not user or user.email != data["email"]:
        flash("驗證連結無效", "error")
        return redirect(url_for("auth.login"))
    if not user.is_verified:
        user.is_verified = True
        db.session.commit()
    flash("Email 驗證成功！現在可以登入了", "ok")
    return redirect(url_for("auth.login"))


@bp.route("/resend", methods=["POST"])
def resend():
    email = request.form.get("email", "").strip().lower()
    user = User.query.filter_by(email=email).first()
    if user and not user.is_verified:
        left = _cooldown_left(user)
        if left:
            flash(f"請等 {left} 秒後再重寄", "error")
            return redirect(url_for("auth.login"))
        link = _mail_sent(user, mailer.send_verify_mail(user))
        return render_template("auth/check_email.html", email=email, dev_link=link)
    flash("如果這個 Email 有註冊且尚未驗證，我們已重新寄出驗證信", "ok")
    return redirect(url_for("auth.login"))


def _safe_next(nxt):
    return nxt if nxt and nxt.startswith("/") and not nxt.startswith("//") else None


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.lobby"))
    if _safe_next(request.args.get("next")):
        session["next_url"] = request.args["next"]  # 記住要去哪（就算先去註冊、收驗證信也不會忘）
    unverified_email = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        if not user or not user.check_password(pw):
            flash("Email 或密碼錯誤", "error")
        elif user.is_banned:
            flash(f"帳號已被封禁：{user.banned_reason or '違反使用規範'}", "error")
        elif not user.is_verified:
            unverified_email = email
            flash("帳號尚未完成 Email 驗證", "error")
        else:
            from .. import promote_admins
            promote_admins(current_app, user)  # 在 ADMIN_EMAILS 名單裡就自動成為服主
            login_user(user, remember=bool(request.form.get("remember")), duration=timedelta(days=30))
            nxt = _safe_next(request.args.get("next")) or _safe_next(session.pop("next_url", None))
            return redirect(nxt or url_for("main.lobby"))
    pending = session.get("next_url") or ""
    invite_code = pending.split("/multi/r/", 1)[1].split("/")[0] if "/multi/r/" in pending else None
    return render_template("auth/login.html", unverified_email=unverified_email, invite_code=invite_code)


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))


@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    dev_link = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = User.query.filter_by(email=email).first()
        if user and not user.is_banned:
            left = _cooldown_left(user)
            if left:
                flash(f"請等 {left} 秒後再試", "error")
                return render_template("auth/forgot.html")
            dev_link = _mail_sent(user, mailer.send_reset_mail(user))
        flash("如果這個 Email 有註冊，重設密碼信已經寄出", "ok")
    return render_template("auth/forgot.html", dev_link=dev_link)


@bp.route("/reset/<token>", methods=["GET", "POST"])
def reset(token):
    data, err = mailer.read_reset_token(token)
    user = db.session.get(User, data["uid"]) if data else None
    if err or not user or user.password_hash[-12:] != data["h"]:
        flash(err or "重設連結無效或已使用過", "error")
        return redirect(url_for("auth.forgot"))
    if request.method == "POST":
        pw, pw2 = request.form.get("password", ""), request.form.get("password2", "")
        if len(pw) < 8:
            flash("密碼至少 8 碼", "error")
        elif pw != pw2:
            flash("兩次密碼不一致", "error")
        else:
            user.set_password(pw)
            user.is_verified = True
            db.session.commit()
            flash("密碼已更新，請重新登入", "ok")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset.html")
