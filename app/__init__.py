import os

import click
from flask import Flask, flash, redirect, request, url_for
from flask_login import current_user, logout_user

from config import Config

from .extensions import csrf, db, login_manager, mail, socketio


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=False)
    app.config.from_object(config_class)
    os.makedirs(os.path.join(os.path.dirname(app.root_path), "instance"), exist_ok=True)

    db.init_app(app)
    mail.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "請先登入"
    async_mode = os.environ.get("SOCKETIO_ASYNC_MODE", "threading")
    # ping 間隔放寬一點：手機網路不穩、切 App 時比較不會被誤判斷線
    socketio.init_app(app, async_mode=async_mode, manage_session=False,
                      ping_interval=app.config["SOCKET_PING_INTERVAL"], ping_timeout=app.config["SOCKET_PING_TIMEOUT"])

    from .services.content_store import ContentStore
    app.extensions["content"] = ContentStore(app.config["CONTENT_DIR"])

    from .models import User

    @login_manager.user_loader
    def load_user(uid):
        return db.session.get(User, int(uid))

    from .auth.routes import bp as auth_bp
    from .main.routes import bp as main_bp
    from .single.routes import bp as single_bp
    from .multi.routes import bp as multi_bp
    from .social.routes import bp as social_bp
    from .admin.routes import bp as admin_bp

    for bp in (auth_bp, main_bp, single_bp, multi_bp, social_bp, admin_bp):
        app.register_blueprint(bp)

    from . import sockets  # noqa: F401  註冊 Socket 事件

    @app.before_request
    def kick_banned():
        # ADMIN_EMAILS 名單內的帳號：每次請求都檢查，已經登入著的人也會立刻變成服主
        if (current_user.is_authenticated and not current_user.is_admin and current_user.is_verified
                and current_user.email.lower() in app.config.get("ADMIN_EMAILS", ())):
            promote_admins(app, current_user._get_current_object())
        if current_user.is_authenticated and current_user.is_banned:
            reason = current_user.banned_reason or "違反使用規範"
            logout_user()
            flash(f"你的帳號已被封禁：{reason}", "error")
            if request.endpoint != "auth.login":
                return redirect(url_for("auth.login"))

    @app.url_defaults
    def static_version(endpoint, values):
        """靜態檔網址自動加上 ?v=修改時間，改了 JS/CSS 瀏覽器就會抓新的。"""
        if endpoint == "static" and "filename" in values and "v" not in values:
            path = os.path.join(app.static_folder, values["filename"])
            if os.path.isfile(path):  # 資料夾網址（例如 img/badges/）不能加，否則會變成 badges/?v=123rookie.svg
                values["v"] = int(os.path.getmtime(path))

    from .services import leveling

    from .models import THEMES

    def _skin():
        theme = current_user.theme if current_user.is_authenticated else None
        return theme if theme in THEMES else "comic"

    def reaction_gif(kind):
        """勝負動圖：環境變數網址 > static/img/reactions/ 裡的檔案 > None（用內建動畫）。"""
        url = app.config.get(f"{kind.upper()}_GIF_URL")
        if url:
            return url
        for ext in ("gif", "webp", "png"):
            name = f"img/reactions/{kind}.{ext}"
            if os.path.exists(os.path.join(app.static_folder, name)):
                return url_for("static", filename=name)
        return None

    @app.context_processor
    def inject_globals():
        return {
            "reaction_gif": reaction_gif,
            "title_for": leveling.title_for_level,
            "level_progress": leveling.progress,
            "skin": _skin(),
        }

    with app.app_context():
        db.create_all()
        _add_missing_columns()
        # pid：如果同一次部署出現好幾個不同 pid，代表開了多個 worker（房間狀態會亂掉，Start Command 要用 -w 1）
        app.logger.warning("啟動（pid=%s）ADMIN_EMAILS：設定了 %d 個服主信箱", os.getpid(),
                           len(app.config.get("ADMIN_EMAILS") or ()))
        promote_admins(app)
        # 已移除的主題（例如霓虹競技場）一律改回預設的漫畫主題
        User.query.filter(User.theme.notin_(list(THEMES))).update({"theme": "comic"}, synchronize_session=False)
        db.session.commit()

    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.option("--nickname", prompt=True, default="服主")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def create_admin(email, nickname, password):
        """建立（或升級）服主帳號。"""
        from .models import User as U
        email = email.strip().lower()
        user = U.query.filter_by(email=email).first()
        if user is None:
            user = U(email=email, nickname=nickname, public_no=U.new_public_no())
            db.session.add(user)
        user.set_password(password)
        user.is_admin = True
        user.is_verified = True
        db.session.commit()
        click.echo(f"服主帳號就緒：{email}（編號 #{user.public_no}）")

    @app.cli.command("init-db")
    def init_db():
        """建立資料表。"""
        db.create_all()
        click.echo("資料表已建立")

    return app


def _add_missing_columns():
    """簡易升級：舊資料庫缺少的新欄位自動補上（db.create_all 不會幫既有的表加欄位）。"""
    from sqlalchemy import inspect, text
    wanted = {"users": {"translator": "BOOLEAN NOT NULL DEFAULT FALSE"}}
    insp = inspect(db.engine)
    for table, cols in wanted.items():
        if not insp.has_table(table):
            continue
        have = {c["name"] for c in insp.get_columns(table)}
        for name, ddl in cols.items():
            if name not in have:
                with db.engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def promote_admins(app, user=None):
    """把 ADMIN_EMAILS 環境變數裡、已完成 Email 驗證的帳號設為服主。
    啟動時掃一次全部；登入時也會檢查（之後才註冊的帳號，驗證完登入就會生效）。"""
    from .models import User
    emails = app.config.get("ADMIN_EMAILS") or set()
    if not emails:
        return
    users = [user] if user is not None else User.query.filter(User.email.in_(list(emails))).all()
    changed = False
    for u in users:
        if u.email.lower() in emails and u.is_verified and not u.is_admin:
            u.is_admin = True
            changed = True
            app.logger.info("ADMIN_EMAILS：%s 已設為服主", u.email)
    if changed:
        db.session.commit()
