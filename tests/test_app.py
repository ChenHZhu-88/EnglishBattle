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
    assert end["result"] == "win" and end["exp"]["gained"] == 10 and end["exp"]["first_clear"]
    with app.app_context():
        u = User.query.filter_by(email="s@x.com").first()
        assert ScriptClear.query.filter_by(user_id=u.id).count() == 1
        assert u.exp == 10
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
    assert res["timeout"] and not res["correct"] and res["delta"] == -20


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
        assert db.session.get(User, ids["chal"]).exp == 110
        assert db.session.get(User, ids["host"]).exp == 20
        assert db.session.get(User, ids["j1"]).exp == 10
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
