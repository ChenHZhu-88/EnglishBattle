from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..auth.routes import validate_nickname
from ..extensions import db
from ..models import THEMES
from ..services.room_manager import manager

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("main.lobby"))
    return render_template("index.html")


@bp.route("/lobby")
@login_required
def lobby():
    current_room = manager.current_room_of(current_user.id)
    return render_template("lobby.html", current_room=current_room)


@bp.route("/titles")
@login_required
def titles():
    from ..services import leveling
    lv = current_user.level or 1
    exp = current_user.exp or 0
    nxt = leveling.next_title(lv)
    to_next = None
    if nxt:
        to_next = {"title": nxt, "levels": nxt["min"] - lv,
                   "exp": max(0, leveling.exp_to_reach(nxt["min"]) - exp)}
    from ..services.content_store import DIFFICULTIES
    cfg = current_app.config
    return render_template("titles.html", diffs=DIFFICULTIES, book=leveling.title_book(lv, exp), to_next=to_next,
                           max_level=leveling.MAX_LEVEL, single_exp=cfg["EXP_SINGLE_FIRST"],
                           repeat_pct=int(cfg["EXP_SINGLE_REPEAT_RATIO"] * 100), cfg=cfg)


@bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "theme":
            theme = request.form.get("theme")
            if theme in THEMES:
                current_user.theme = theme
                db.session.commit()
                flash(f"已切換為「{THEMES[theme]}」主題", "ok")
        elif action == "translator":
            current_user.translator = "1" in request.form.getlist("translator")
            db.session.commit()
            flash("翻譯蒟蒻已開啟：單人模式會顯示對手的中文翻譯，破關 EXP 打六折" if current_user.translator
                  else "翻譯蒟蒻已關閉", "ok")
        elif action == "nickname":
            nick = request.form.get("nickname", "").strip()
            err = validate_nickname(nick)
            if err:
                flash(err, "error")
            else:
                current_user.nickname = nick
                db.session.commit()
                flash("暱稱已更新", "ok")
        elif action == "password":
            old, new, new2 = (request.form.get(k, "") for k in ("old", "new", "new2"))
            if not current_user.check_password(old):
                flash("目前密碼錯誤", "error")
            elif len(new) < 8:
                flash("新密碼至少 8 碼", "error")
            elif new != new2:
                flash("兩次新密碼不一致", "error")
            else:
                current_user.set_password(new)
                db.session.commit()
                flash("密碼已更新", "ok")
        return redirect(url_for("main.settings"))
    return render_template("settings.html", themes=THEMES,
                           translator_pct=int(current_app.config["TRANSLATOR_EXP_RATIO"] * 100))
