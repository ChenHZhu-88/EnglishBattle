"""寄驗證信 / 重設密碼信。沒設定 SMTP 時改為開發模式（連結印在終端機並回傳給頁面顯示）。"""
import threading

from flask import current_app, url_for
from flask_mail import Message
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from ..extensions import mail

VERIFY_MAX_AGE = 24 * 3600
RESET_MAX_AGE = 30 * 60


def _serializer(salt):
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=salt)


def make_verify_token(user):
    return _serializer("verify").dumps({"uid": user.id, "email": user.email})


def read_verify_token(token):
    try:
        return _serializer("verify").loads(token, max_age=VERIFY_MAX_AGE), None
    except SignatureExpired:
        return None, "驗證連結已過期，請重新寄送"
    except BadSignature:
        return None, "驗證連結無效"


def make_reset_token(user):
    # 帶入密碼雜湊片段：改過密碼後舊連結自動失效
    return _serializer("reset").dumps({"uid": user.id, "h": user.password_hash[-12:]})


def read_reset_token(token):
    try:
        return _serializer("reset").loads(token, max_age=RESET_MAX_AGE), None
    except SignatureExpired:
        return None, "重設連結已過期，請重新申請"
    except BadSignature:
        return None, "重設連結無效"


def _external(endpoint, **kw):
    base = current_app.config.get("SITE_URL")
    if base:
        return base.rstrip("/") + url_for(endpoint, **kw)
    return url_for(endpoint, _external=True, **kw)


def _send(subject, to, body, html):
    app = current_app._get_current_object()
    msg = Message(subject=subject, recipients=[to], body=body, html=html)

    def work():
        with app.app_context():
            try:
                mail.send(msg)
            except Exception as e:  # noqa: BLE001
                app.logger.error("寄信失敗 %s: %s", to, e)

    threading.Thread(target=work, daemon=True).start()


def _deliver(user, subject, intro, link, button):
    """回傳開發模式下要顯示的連結（正式模式回傳 None）。"""
    if current_app.config.get("MAIL_DEV_MODE"):
        print(f"\n[開發模式郵件] 給 {user.email}：{subject}\n  {link}\n", flush=True)
        return link
    body = f"{user.nickname} 你好：\n\n{intro}\n{link}\n\n— 嗆爆英文 Battle English"
    html = (f"<div style='font-family:sans-serif;max-width:480px'>"
            f"<h2>嗆爆英文 Battle English</h2><p>{user.nickname} 你好：</p><p>{intro}</p>"
            f"<p><a href='{link}' style='display:inline-block;padding:12px 20px;background:#ff3b2f;"
            f"color:#fff;text-decoration:none;font-weight:bold;border-radius:6px'>{button}</a></p>"
            f"<p style='color:#888;font-size:12px'>如果按鈕無法點擊，請複製這個網址：<br>{link}</p></div>")
    _send(subject, user.email, body, html)
    return None


def send_verify_mail(user):
    link = _external("auth.verify", token=make_verify_token(user))
    return _deliver(user, "【嗆爆英文】請驗證你的 Email",
                    "點下面的按鈕完成 Email 驗證（24 小時內有效）：", link, "驗證我的 Email")


def send_reset_mail(user):
    link = _external("auth.reset", token=make_reset_token(user))
    return _deliver(user, "【嗆爆英文】重設密碼",
                    "點下面的按鈕重設密碼（30 分鐘內有效）：", link, "重設密碼")
