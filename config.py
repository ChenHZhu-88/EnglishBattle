"""全站設定。大部分值可用環境變數或 .env 覆寫。"""
import os

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _bool(name, default=False):
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-change-me-please")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "instance", "battle.db")
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # 網站對外網址（寄信時組驗證連結用；留空則用目前請求的網址）
    SITE_URL = os.environ.get("SITE_URL", "")

    # ---- Email ----
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "587"))
    MAIL_USE_TLS = _bool("MAIL_USE_TLS", True)
    MAIL_USE_SSL = _bool("MAIL_USE_SSL", False)
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", MAIL_USERNAME or "noreply@battle-english.local")
    # 沒設定 MAIL_SERVER 時：信件不寄出，改把連結印在終端機並顯示在頁面上（方便開發測試）
    MAIL_DEV_MODE = not MAIL_SERVER

    # ---- 內容檔（服主維護區）----
    CONTENT_DIR = os.environ.get("CONTENT_DIR", os.path.join(BASE_DIR, "content"))

    # ---- 單人模式 ----
    SECONDS_PER_BLANK = 6          # 每個空格基本 5 秒
    LONG_WORD_LETTERS = 4          # 超過幾個字母算長單字
    SECONDS_PER_EXTRA_LETTER = 0.5 # 長單字每多一個字母多給幾秒（5 個字母 +0.5、6 個 +1…）
    TIME_GRACE = 1.0               # 網路延遲寬限秒數
    PROMPT_PREVIEW_SECONDS = 2.5     # 出題前先秀中文給玩家看幾秒（不算作答時間）
    AURA_START = 25
    AURA_MAX = 100
    AURA_CORRECT_BASE = 5
    AURA_SPEED_BONUS = 10          # 依剩餘時間比例加成，最多 +10
    AURA_WRONG = 20                # 答錯 / 逾時扣多少
    COMBO_THRESHOLD = 3            # 連續答對幾題開始有連擊加成
    COMBO_BONUS = 5

    # ---- 多人模式 ----
    MULTI_LINES_PER_SIDE = 10
    MULTI_TURN_SECONDS = 60
    MULTI_MAX_CHARS = 200
    JUDGES_MIN = 3
    JUDGES_MAX = 9
    VOTE_SECONDS = 30
    INVITE_SECONDS = 60
    TOPIC_MAX_CHARS = 30
    DISCONNECT_GRACE = 15          # 斷線幾秒後才視為離開（重新整理頁面不會被判離開）
    DANMAKU_PER_SECOND = 2
    SOCKET_PING_INTERVAL = 20      # 秒：多久確認一次連線還活著
    SOCKET_PING_TIMEOUT = 30       # 秒：多久沒回應才算斷線

    # ---- EXP ----
    EXP_MULTI_WIN_BASE = 100
    EXP_MULTI_WIN_PER_VOTE = 10
    EXP_MULTI_WIN_CAP = 150
    EXP_MULTI_LOSE = 20
    EXP_MULTI_DRAW = 30
    EXP_JUDGE_VOTE = 10
    EXP_SINGLE_FIRST = {"elementary": 50, "junior": 70, "senior": 90, "college": 120, "hell": 200}
    EXP_SINGLE_REPEAT_RATIO = 0.2
    END_REDIRECT_SECONDS = 7       # 單人結束畫面幾秒後自動跳到復盤
    TRANSLATOR_EXP_RATIO = 0.6     # 開翻譯蒟蒻破關，EXP 打六折
    FULL_AURA_EXP_RATIO = 1.5      # 殺氣值滿（AURA_MAX）通關，EXP ×1.5；首破、重玩（×0.2）都適用

    WTF_CSRF_TIME_LIMIT = None

    # ---- 服主（管理員）----
    # chris@chriszhang.net 寫死為服主；環境變數 ADMIN_EMAILS 可以再額外加人（逗號分隔）。都要完成 Email 驗證才會生效
    # 容錯：值被加上引號、分號分隔、多餘空白都沒關係
    ADMIN_EMAILS = {"chris@chriszhang.net"} | {e.strip().strip("\"'").strip().lower()
                    for e in (os.environ.get("ADMIN_EMAILS") or os.environ.get("ADMIN_EMAIL") or "").replace(";", ",").split(",")
                    if e.strip().strip("\"'").strip()}

    # ---- 結束畫面動圖 ----
    # 也可以直接把 win.gif / lose.gif 放進 app/static/img/reactions/，沒有就用內建動畫
    WIN_GIF_URL = os.environ.get("WIN_GIF_URL", "")
    # 關於頁資訊
    APP_VERSION = "1.1.0"
    APP_UPDATED = "2026-11-01"
    APP_AUTHOR = "張家銘（Chris Zhang）"
    CONTACT_EMAIL = "chris@chriszhang.net"
    LOSE_GIF_URL = os.environ.get("LOSE_GIF_URL", "https://media.tenor.com/izTNkY2BgkAAAAAe/fade-away-oooooooooooo.png")


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    WTF_CSRF_ENABLED = False
    MAIL_DEV_MODE = True
    SECRET_KEY = "test"
    DISCONNECT_GRACE = 0
