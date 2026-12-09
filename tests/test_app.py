"""整合測試：python -m pytest -q"""
import re
import time

import pytest

from app import create_app, socketio
from app.extensions import db
from app.models import Message, Report, Room, ScriptClear, SingleRun, User
from app.services.room_manager import manager
from config import TestConfig


@pytest.fixture(scope="module")
def app():
    app = create_app(TestConfig)
    yield app


def register_and_login(app, email, nick, pw="password123"):
    c = app.test_client()
    r = c.post("/register", data={"email": email, "nickname": nick, "password": pw, "password2": pw})
    assert r.status_code == 200 and "去收信吧" in r.get_data(as_text=True)
    link = re.search(r'href="(http[^"]+/verify/[^"]+)"', r.get_data(as_text=True)).group(1)
    r = c.get(link.split("localhost", 1)[1])
    assert r.status_code == 302
    r = c.post("/login", data={"email": email, "password": pw})
    assert r.status_code == 302 and "/lobby" in r.headers["Location"]
    return c


def test_unverified_cannot_login(app):
    c = app.test_client()
    c.post("/register", data={"email": "nv@x.com", "nickname": "未驗證", "password": "password123",
                              "password2": "password123"})
    r = c.post("/login", data={"email": "nv@x.com", "password": "password123"})
    assert "尚未完成 Email 驗證" in r.get_data(as_text=True)


def test_pages(app):
    c = register_and_login(app, "a@x.com", "阿嗆")
    with app.app_context():
        no = User.query.filter_by(email="a@x.com").first().public_no
    for url in ["/lobby", "/single", "/single/progress", "/multi", "/friends", "/settings",
                f"/profile/{no}", "/multi/history"]:
        assert c.get(url).status_code == 200, url
    assert c.get("/admin/").status_code == 403
    r = c.post("/settings", data={"action": "theme", "theme": "line"}, follow_redirects=True)
    assert "themes/line.css" in r.get_data(as_text=True)
    r = c.post("/settings", data={"action": "theme", "theme": "neon"}, follow_redirects=True)
    assert "themes/neon.css" not in r.get_data(as_text=True)


def _play(app, c, difficulty, correct=True):
    r = c.post("/single/start", data={"difficulty": difficulty})
    assert r.status_code == 302
    run_id = int(r.headers["Location"].rstrip("/").split("/")[-1])
    assert c.get(f"/single/play/{run_id}").status_code == 200
    end = None
    for _ in range(100):
        step = c.post(f"/api/single/{run_id}/next").get_json()
        if step["type"] == "end":
            end = step
            break
        if step["type"] == "prompt":
            assert "blanks" in step and "zh" in step
            with app.app_context():
                run = db.session.get(SingleRun, run_id)
                line = run.state["lines"][run.state["pending"]["line"]]
            answers = [b.upper() + "." for b in line["blanks"]] if correct else ["zzz"] * len(line["blanks"])
            res = c.post(f"/api/single/{run_id}/answer", json={"answers": answers}).get_json()
            assert res["correct"] is correct
            if res.get("end"):
                end = res["end"]
                break
    return run_id, end


def test_single_win_and_lose(app):
    c = register_and_login(app, "s@x.com", "單人王")
    run_id, end = _play(app, c, "elementary", correct=True)
    first_exp = app.config["EXP_SINGLE_FIRST"]["elementary"]
    if end["exp"]["full_aura"]:
        first_exp = round(first_exp * app.config["FULL_AURA_EXP_RATIO"])
    assert end["result"] == "win" and end["exp"]["gained"] == first_exp and end["exp"]["first_clear"]
    with app.app_context():
        u = User.query.filter_by(email="s@x.com").first()
        assert ScriptClear.query.filter_by(user_id=u.id).count() == 1
        assert u.exp == first_exp
    assert "復盤" in c.get(f"/single/review/{run_id}").get_data(as_text=True)
    # 第二次一定抽到另一個未破腳本
    run2, end2 = _play(app, c, "elementary", correct=True)
    with app.app_context():
        assert db.session.get(SingleRun, run2).script_file != db.session.get(SingleRun, run_id).script_file
    # 把剩下的腳本也破完（腳本數量會隨內容增加）
    import os
    with app.app_context():
        total = len([f for f in os.listdir(os.path.join(app.config["CONTENT_DIR"], "scripts", "elementary")) if f.endswith(".txt")])
    for _ in range(total - 2):
        _play(app, c, "elementary", correct=True)
    # 全破後自動導到自選頁
    r = c.post("/single/start", data={"difficulty": "elementary"})
    assert "/pick" in r.headers["Location"]
    assert c.get("/single/elementary/pick").status_code == 200
    # 輸
    run3, end3 = _play(app, c, "hell", correct=False)
    assert end3["result"] == "lose"
    html = c.get(f"/single/review/{run3}").get_data(as_text=True)
    assert "正解" in html


def test_single_timeout(app):
    c = register_and_login(app, "t@x.com", "慢郎中")
    r = c.post("/single/start", data={"difficulty": "junior"})
    run_id = int(r.headers["Location"].split("/")[-1])
    while True:
        step = c.post(f"/api/single/{run_id}/next").get_json()
        if step["type"] == "prompt":
            break
    with app.app_context():
        run = db.session.get(SingleRun, run_id)
        st = dict(run.state)
        st["pending"] = dict(st["pending"], issued=time.time() - 100)
        run.state = st
        db.session.commit()
        line = run.state["lines"][run.state["pending"]["line"]]
    res = c.post(f"/api/single/{run_id}/answer", json={"answers": line["blanks"]}).get_json()
    assert res["timeout"] and not res["correct"] and res["delta"] == -app.config["AURA_WRONG"]


def test_friends(app):
    c1 = register_and_login(app, "f1@x.com", "好友一")
    c2 = register_and_login(app, "f2@x.com", "好友二")
    with app.app_context():
        n2 = User.query.filter_by(email="f2@x.com").first().public_no
        n1 = User.query.filter_by(email="f1@x.com").first().public_no
    c1.post("/friends/add", data={"public_no": str(n2)})
    c2.post("/friends/add", data={"public_no": str(n1)})  # 對方也加 → 自動成為好友
    assert "好友一" in c2.get("/friends").get_data(as_text=True)
    from app.models import Friendship
    with app.app_context():
        u1 = User.query.filter_by(email="f1@x.com").first()
        u2 = User.query.filter_by(email="f2@x.com").first()
        assert Friendship.are_friends(u1.id, u2.id)


def test_multiplayer_full_flow(app):
    clients = {n: register_and_login(app, f"{n}@m.com", n) for n in ["host", "chal", "j1", "j2", "j3"]}
    with app.app_context():
        ids = {n: User.query.filter_by(email=f"{n}@m.com").first().id for n in clients}
    r = clients["host"].post("/multi/create", data={"topic": "誰的鼻子比較大"})
    code = r.headers["Location"].split("/")[-1]
    assert clients["chal"].post(f"/multi/join/{code}").status_code == 302
    for j in ["j1", "j2", "j3"]:
        r = clients[j].post("/multi/judge")
        assert r.headers["Location"].endswith(code)
    socks = {n: socketio.test_client(app, flask_test_client=c) for n, c in clients.items()}
    for n, s in socks.items():
        ack = s.emit("join_room", {"code": code}, callback=True)
        assert ack["ok"], (n, ack)
    host, chal = socks["host"], socks["chal"]
    # 評審不能開始；房主可以
    assert not socks["j1"].emit("start_battle", {"code": code}, callback=True)["ok"]
    assert host.emit("start_battle", {"code": code}, callback=True)["ok"]
    # 不是自己的回合
    assert not chal.emit("send_line", {"code": code, "text": "hi"}, callback=True)["ok"]
    # 只能英文
    assert "English" in host.emit("send_line", {"code": code, "text": "你好"}, callback=True)["error"]
    # 髒話過濾
    assert host.emit("send_line", {"code": code, "text": "Your nose is so big, what the f*ck"}, callback=True)["ok"]
    with app.app_context():
        m = Message.query.filter_by(seq=1).order_by(Message.id.desc()).first()
        assert "***" in m.filtered_text and "f*ck" in m.raw_text
        first_msg_id = m.id
    socks["j1"].emit("danmaku", {"code": code, "preset": 0})
    got = socks["chal"].get_received()
    assert any(p["name"] == "danmaku_fx" for p in got)
    # 回合逾時 → 自動送出
    with app.app_context():
        st = manager.get(code)
        st.turn_deadline = time.time() - 1
        manager.tick()
        assert st.lines[-1]["auto"] and st.turn_user == ids["host"]
    turn = "host"
    while manager.get(code).status == "battle":
        assert socks[turn].emit("send_line", {"code": code, "text": f"Line from {turn}"}, callback=True)["ok"]
        turn = "chal" if turn == "host" else "host"
    assert manager.get(code).status == "voting"
    assert not host.emit("cast_vote", {"code": code, "voted_for": ids["host"]}, callback=True)["ok"]
    for j in ["j1", "j2"]:
        assert socks[j].emit("cast_vote", {"code": code, "voted_for": ids["chal"]}, callback=True)["ok"]
    assert socks["j3"].emit("cast_vote", {"code": code, "voted_for": ids["host"]}, callback=True)["ok"]
    st = manager.get(code)
    assert st.status == "result" and st.result["winner_id"] == ids["chal"]
    with app.app_context():
        cfg = app.config  # 勝方贏 1 票（2:1）
        assert db.session.get(User, ids["chal"]).exp == min(cfg["EXP_MULTI_WIN_CAP"], cfg["EXP_MULTI_WIN_BASE"] + cfg["EXP_MULTI_WIN_PER_VOTE"] * 1)
        assert db.session.get(User, ids["host"]).exp == cfg["EXP_MULTI_LOSE"]
        assert db.session.get(User, ids["j1"]).exp == cfg["EXP_JUDGE_VOTE"]
        assert Room.query.filter_by(code=code).first().status == "result"
    assert clients["j1"].get(f"/multi/result/{code}").status_code == 200
    # 檢舉 + 服主封禁
    r = clients["chal"].post("/report", json={"message_id": first_msg_id, "reason": "罵髒話"})
    assert r.get_json()["ok"]
    with app.app_context():
        admin = User(email="admin@x.com", nickname="服主", public_no=User.new_public_no(), is_verified=True, is_admin=True)
        admin.set_password("password123")
        db.session.add(admin)
        db.session.commit()
        rep = Report.query.first()
        rid = rep.id
    ac = app.test_client()
    ac.post("/login", data={"email": "admin@x.com", "password": "password123"})
    for url in ["/admin/", "/admin/users", "/admin/reports", "/admin/content", "/admin/users?q=host"]:
        assert ac.get(url).status_code == 200, url
    assert "f*ck" in ac.get("/admin/reports").get_data(as_text=True)
    ac.post(f"/admin/reports/{rid}/ban", data={"reason": "髒話"})
    with app.app_context():
        assert db.session.get(User, ids["host"]).is_banned
        assert db.session.get(Report, rid).status == "banned"
    r = clients["host"].get("/lobby")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    for s in socks.values():
        if s.is_connected():
            s.disconnect()


def test_cancel_and_forfeit(app):
    clients = {n: register_and_login(app, f"{n}@c.com", n) for n in ["h2", "c2", "k1", "k2", "k3"]}
    r = clients["h2"].post("/multi/create", data={"topic": ""})
    code = r.headers["Location"].split("/")[-1]
    assert manager.get(code).topic  # 隨機主題
    clients["c2"].post(f"/multi/join/{code}")
    for j in ["k1", "k2", "k3"]:
        clients[j].post("/multi/judge")
    socks = {n: socketio.test_client(app, flask_test_client=c) for n, c in clients.items()}
    for s in socks.values():
        s.emit("join_room", {"code": code}, callback=True)
    socks["h2"].emit("start_battle", {"code": code}, callback=True)
    socks["c2"].emit("leave_room", {"code": code}, callback=True)  # 對戰中逃跑 → 判輸
    st = manager.get(code)
    assert st.status == "result" and st.result["forfeit_by"] is not None
    # 等待中房主離開 → 解散
    r = clients["h2"].post("/multi/create", data={"topic": "誰比較會賴床"})
    code2 = r.headers["Location"].split("/")[-1]
    socks["h2"].emit("join_room", {"code": code2}, callback=True)
    socks["h2"].emit("leave_room", {"code": code2}, callback=True)
    assert manager.get(code2).status == "cancelled"
    for s in socks.values():
        s.disconnect()


def test_invite_flow(app):
    a = register_and_login(app, "ia@x.com", "邀請者")
    b = register_and_login(app, "ib@x.com", "被邀者")
    with app.app_context():
        na = User.query.filter_by(email="ia@x.com").first().public_no
        nb = User.query.filter_by(email="ib@x.com").first().public_no
    a.post("/friends/add", data={"public_no": str(nb)})
    b.post("/friends/add", data={"public_no": str(na)})
    sa = socketio.test_client(app, flask_test_client=a)
    sb = socketio.test_client(app, flask_test_client=b)
    res = sa.emit("invite_friend", {"friend_no": nb, "topic": ""}, callback=True)
    assert res["ok"], res
    inv = [p for p in sb.get_received() if p["name"] == "battle_invite"][0]["args"][0]
    res = sb.emit("invite_reply", {"invite_id": inv["invite_id"], "accept": True}, callback=True)
    assert res["ok"] and res["code"]
    st = manager.get(res["code"])
    assert st.status == "waiting_judges" and st.is_invite
    sa.disconnect()
    sb.disconnect()


def test_titles_page_and_endings(app):
    c = register_and_login(app, "ti@x.com", "頭銜控")
    html = c.get("/titles").get_data(as_text=True)
    assert "頭銜圖鑑" in html and "撒旦親爹" in html and "還差" in html
    run_id, end = _play(app, c, "junior", correct=True)
    assert end["result"] == "win" and end.get("last_word")
    assert end["exp"]["progress"]["level"] >= 1 and end["exp"]["next_title"]["name"] == "見習生"
    r = c.post("/single/start", data={"difficulty": "senior"})
    html = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "dance-cat" in html and "confetti" in html  # 沒放 win.gif 時用內建跳舞貓


def test_multiplayer_connection_resilience(app):
    """連線品質：對時、重送不重複發言、事件出錯一定有回覆、計時器掛掉會自動重啟。"""
    manager.rooms.clear()  # 前面測試留下的等待中房間會搶走評審，先清掉
    manager.user_room.clear()
    clients = {n: register_and_login(app, f"{n}@rz.com", n) for n in ["rh", "rc", "rj1", "rj2", "rj3"]}
    r = clients["rh"].post("/multi/create", data={"topic": "網路很爛怎麼辦"})
    code = r.headers["Location"].split("/")[-1]
    clients["rc"].post(f"/multi/join/{code}")
    for j in ["rj1", "rj2", "rj3"]:
        clients[j].post("/multi/judge")
    socks = {n: socketio.test_client(app, flask_test_client=c) for n, c in clients.items()}
    for s in socks.values():
        assert s.emit("join_room", {"code": code}, callback=True)["ok"]
    host, chal = socks["rh"], socks["rc"]
    assert host.emit("start_battle", {"code": code}, callback=True)["ok"]
    # 對時：拿得到最新狀態，rev 會一直往上加
    s1 = chal.emit("sync", {"code": code}, callback=True)
    assert s1["ok"] and s1["state"]["status"] == "battle"
    # 同一句話重送兩次（同一個 cid）→ 只算一句
    assert host.emit("send_line", {"code": code, "text": "Hello there", "cid": "abc1"}, callback=True)["ok"]
    assert host.emit("send_line", {"code": code, "text": "Hello there", "cid": "abc1"}, callback=True)["ok"]
    st = manager.get(code)
    assert st.seq == 1 and st.turn_user == st.challenger_id
    s2 = chal.emit("sync", {"code": code}, callback=True)
    assert s2["state"]["rev"] > s1["state"]["rev"] and len(s2["state"]["lines"]) == 1
    # 不是成員不能對時
    outsider = register_and_login(app, "out@rz.com", "路人")
    so = socketio.test_client(app, flask_test_client=outsider)
    assert not so.emit("sync", {"code": code}, callback=True)["ok"]
    # 伺服器內部出錯時，前端一定拿得到錯誤回覆（不會乾等卡住）
    orig = manager.send_line
    manager.send_line = lambda *a, **k: 1 / 0
    try:
        res = chal.emit("send_line", {"code": code, "text": "Boom", "cid": "x"}, callback=True)
        assert res["ok"] is False and res["error"]
    finally:
        manager.send_line = orig
    assert chal.emit("send_line", {"code": code, "text": "Still works", "cid": "x2"}, callback=True)["ok"]
    # 計時器：某一間房出錯不會影響其他房間；心跳停太久會重啟
    with app.app_context():
        manager.tick()
    manager.last_tick = 0
    manager.start_ticker(app)
    assert manager.last_tick > 0
    for s in list(socks.values()) + [so]:
        if s.is_connected():
            s.disconnect()


def test_translator_option(app):
    """翻譯蒟蒻：預設關閉；打開後對手的話附中文，破關 EXP 打六折。"""
    c = register_and_login(app, "tr@x.com", "看不懂")
    with app.app_context():
        assert User.query.filter_by(email="tr@x.com").first().translator is False
    c.post("/settings", data={"action": "translator", "translator": ["0", "1"]})
    with app.app_context():
        assert User.query.filter_by(email="tr@x.com").first().translator is True
    assert "翻譯蒟蒻開啟中" in c.get(c.post("/single/start", data={"difficulty": "college"}).headers["Location"]).get_data(as_text=True)
    # 新開一局，抓對手的話確認有中文
    r = c.post("/single/start", data={"difficulty": "elementary"})
    run_id = int(r.headers["Location"].split("/")[-1])
    saw_zh = False
    for _ in range(100):
        step = c.post(f"/api/single/{run_id}/next").get_json()
        if step["type"] == "opp":
            saw_zh = saw_zh or bool(step.get("zh"))
        elif step["type"] == "prompt":
            with app.app_context():
                run = db.session.get(SingleRun, run_id)
                line = run.state["lines"][run.state["pending"]["line"]]
            res = c.post(f"/api/single/{run_id}/answer", json={"answers": line["blanks"]}).get_json()
            if res.get("end"):
                step = res["end"]
        if step["type"] == "end" or step.get("result") in ("win", "lose"):
            break
    assert saw_zh
    ratio = app.config["TRANSLATOR_EXP_RATIO"] * (app.config["FULL_AURA_EXP_RATIO"] if step["exp"]["full_aura"] else 1)
    want = max(1, round(app.config["EXP_SINGLE_FIRST"]["elementary"] * ratio))
    assert step["result"] == "win" and step["exp"]["translator"] and step["exp"]["gained"] == want  # 首破 × 0.6
    # 關掉
    c.post("/settings", data={"action": "translator", "translator": "0"})
    with app.app_context():
        assert User.query.filter_by(email="tr@x.com").first().translator is False


def _finish_with_aura(app, c, run_id, aura):
    """直接把這局快轉到最後一句、設定殺氣值，再呼叫 next 結算。"""
    with app.app_context():
        run = db.session.get(SingleRun, run_id)
        st = dict(run.state)
        st.update(idx=len(st["lines"]), pending=None, aura=aura)
        run.state = st
        db.session.commit()
    end = c.post(f"/api/single/{run_id}/next").get_json()
    assert end["type"] == "end" and end["result"] == "win"
    return end["exp"]


def test_full_aura_exp_bonus(app):
    """殺氣值 100 通關 EXP ×1.5；重玩也適用（×0.2 ×1.5）。"""
    c = register_and_login(app, "fa@x.com", "殺氣滿")
    base = app.config["EXP_SINGLE_FIRST"]["senior"]
    full, rep = app.config["FULL_AURA_EXP_RATIO"], app.config["EXP_SINGLE_REPEAT_RATIO"]
    r = c.post("/single/start", data={"difficulty": "senior"})
    run_id = int(r.headers["Location"].split("/")[-1])
    e = _finish_with_aura(app, c, run_id, app.config["AURA_MAX"])
    assert e["first_clear"] and e["full_aura"] and e["gained"] == round(base * full)  # 首破 ×1.5
    # 同一個腳本重玩、殺氣滿：×0.2 ×1.5
    r = c.post("/single/start", data={"difficulty": "senior", "retry_run": str(run_id)})
    run2 = int(r.headers["Location"].split("/")[-1])
    e = _finish_with_aura(app, c, run2, app.config["AURA_MAX"])
    assert not e["first_clear"] and e["full_aura"] and e["gained"] == round(base * rep * full)
    # 重玩、殺氣沒滿：只有 ×0.2
    r = c.post("/single/start", data={"difficulty": "senior", "retry_run": str(run_id)})
    run3 = int(r.headers["Location"].split("/")[-1])
    e = _finish_with_aura(app, c, run3, app.config["AURA_MAX"] - 1)
    assert not e["first_clear"] and not e["full_aura"] and e["gained"] == round(base * rep)
    with app.app_context():
        u = User.query.filter_by(email="fa@x.com").first()
        assert u.exp == round(base * full) + round(base * rep * full) + round(base * rep)


def test_add_missing_columns_on_old_db(tmp_path):
    """舊資料庫（沒有 translator 欄位）啟動時會自動補欄位。"""
    import sqlite3
    from config import TestConfig as TC
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, public_no INTEGER NOT NULL, email VARCHAR(255) NOT NULL, "
                "password_hash VARCHAR(255) NOT NULL, nickname VARCHAR(32) NOT NULL, is_verified BOOLEAN NOT NULL, "
                "is_admin BOOLEAN NOT NULL, is_banned BOOLEAN NOT NULL, banned_reason VARCHAR(255), level INTEGER NOT NULL, "
                "exp INTEGER NOT NULL, theme VARCHAR(16) NOT NULL, last_mail_sent DATETIME, created_at DATETIME)")
    con.execute("INSERT INTO users VALUES (1, 123456, 'old@x.com', '', '老玩家', 1, 0, 0, NULL, 1, 0, 'comic', NULL, NULL)")
    con.commit(); con.close()

    class OldDB(TC):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{path}"
    a = create_app(OldDB)
    with a.app_context():
        assert db.session.get(User, 1).translator is False


def test_invite_link(app):
    """邀請連結：沒登入先去登入（註冊/驗證後也記得），登入後到邀請頁選擇當挑戰者或評審。"""
    manager.rooms.clear()
    manager.user_room.clear()
    host = register_and_login(app, "ih@x.com", "邀請人")
    r = host.post("/multi/create", data={"topic": "珍奶要不要加珍珠"})
    code = r.headers["Location"].split("/")[-1]
    assert "/multi/r/" + code in host.get(f"/multi/room/{code}").get_data(as_text=True)
    # 沒登入 → 導到登入頁，並帶著 next
    guest = app.test_client()
    r = guest.get(f"/multi/r/{code}")
    assert r.status_code == 302 and "/login" in r.headers["Location"] and code in r.headers["Location"]
    login_page = guest.get(r.headers["Location"]).get_data(as_text=True)
    assert code in login_page  # 登入頁提示「你收到房間 XXX 的對戰邀請」
    # 先去註冊、收驗證信，再登入（沒有 next 參數）→ 還是回到邀請頁
    pw = "password123"
    r = guest.post("/register", data={"email": "ig@x.com", "nickname": "被邀請", "password": pw, "password2": pw})
    link = re.search(r'href="(http[^"]+/verify/[^"]+)"', r.get_data(as_text=True)).group(1)
    guest.get(link.split("localhost", 1)[1])
    r = guest.post("/login", data={"email": "ig@x.com", "password": pw})
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/multi/r/{code}")
    page = guest.get(f"/multi/r/{code}").get_data(as_text=True)
    assert "接受挑戰（當對手）" in page and "當評審" in page
    # 接受挑戰
    r = guest.post(f"/multi/join/{code}")
    assert r.headers["Location"].endswith(f"/multi/room/{code}")
    assert manager.get(code).status == "waiting_judges"
    # 已經在房間的人點連結 → 直接進房
    assert guest.get(f"/multi/r/{code}").headers["Location"].endswith(f"/multi/room/{code}")
    # 第三個人：只能當評審（指定房間，不是隨機）
    j = register_and_login(app, "ij@x.com", "評審甲")
    page = j.get(f"/multi/r/{code}").get_data(as_text=True)
    assert "接受挑戰（當對手）" not in page and "當評審" in page
    # 不是成員直接開房間網址 → 導到邀請頁
    assert j.get(f"/multi/room/{code}").headers["Location"].endswith(f"/multi/r/{code}")
    r = j.post(f"/multi/r/{code}/judge")
    assert r.headers["Location"].endswith(f"/multi/room/{code}")
    with app.app_context():
        jid = User.query.filter_by(email="ij@x.com").first().id
    assert jid in manager.get(code).judges
    # 不存在的房間
    r = j.get("/multi/r/ZZZZZZ")
    assert r.status_code == 302 and r.headers["Location"].endswith("/multi")


def test_admin_emails_env(app):
    """ADMIN_EMAILS：名單內的帳號驗證後登入就是服主；名單外不受影響；未驗證不會升級。"""
    app.config["ADMIN_EMAILS"] = {"boss@x.com"}
    try:
        boss = register_and_login(app, "Boss@x.com", "大老闆")
        assert boss.get("/admin/").status_code == 200
        other = register_and_login(app, "nobody@x.com", "路人乙")
        assert other.get("/admin/").status_code == 403
        # 啟動時掃描：已存在的帳號也會升級
        with app.app_context():
            u = User.query.filter_by(email="nobody@x.com").first()
            app.config["ADMIN_EMAILS"] = {"nobody@x.com"}
            from app import promote_admins
            promote_admins(app)
            assert db.session.get(User, u.id).is_admin
        # 已經登入著的人：名單後來才加上 → 下一個請求就生效，不用重新登入
        late = register_and_login(app, "late@x.com", "晚到的")
        assert late.get("/admin/").status_code == 403
        app.config["ADMIN_EMAILS"] = {"late@x.com"}
        assert late.get("/admin/").status_code == 200
    finally:
        app.config["ADMIN_EMAILS"] = set()


def test_admin_emails_parsing(monkeypatch):
    import importlib
    import config as cfgmod
    monkeypatch.setenv("ADMIN_EMAILS", ' "Chris@ChrisZhang.net" ; b@x.com ,, ')
    importlib.reload(cfgmod)
    try:
        assert cfgmod.Config.ADMIN_EMAILS == {"chris@chriszhang.net", "b@x.com"}
        monkeypatch.delenv("ADMIN_EMAILS")
        importlib.reload(cfgmod)
        assert "chris@chriszhang.net" in cfgmod.Config.ADMIN_EMAILS  # 沒設環境變數也一定有（寫死）
    finally:
        monkeypatch.delenv("ADMIN_EMAILS", raising=False)
        importlib.reload(cfgmod)

