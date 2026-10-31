"""單人模式遊戲引擎：抽腳本、出題、判分、殺氣值、結算。"""
import random
import time

from flask import current_app
from sqlalchemy.orm.attributes import flag_modified

from ..extensions import db
from ..models import ScriptClear, SingleRun, utcnow
from . import leveling
from .script_parser import normalize_answer


def cfg(k):
    return current_app.config[k]


def cleared_set(user_id, difficulty):
    return {c.script_file for c in ScriptClear.query.filter_by(user_id=user_id, difficulty=difficulty)}


def pick_script(user_id, difficulty):
    """優先抽未破過的腳本；全破則回傳 None（讓玩家自選）。"""
    store = current_app.extensions["content"]
    files = [s["file"] for s in store.list_scripts(difficulty)]
    remaining = [f for f in files if f not in cleared_set(user_id, difficulty)]
    return random.choice(remaining) if remaining else None


def all_cleared(user_id, difficulty):
    store = current_app.extensions["content"]
    files = [s["file"] for s in store.list_scripts(difficulty)]
    return bool(files) and set(files) <= cleared_set(user_id, difficulty)


def new_run(user, difficulty, script_file):
    lines = current_app.extensions["content"].get_script(difficulty, script_file)
    if not lines:
        return None
    state = {"lines": lines, "idx": 0, "aura": cfg("AURA_START"), "combo": 0, "max_combo": 0,
             "translator": bool(getattr(user, "translator", False)),  # 開局時鎖定，中途切換不影響這一局
             "pending": None, "log": [], "started": time.time()}
    run = SingleRun(user_id=user.id, difficulty=difficulty, script_file=script_file, state=state)
    db.session.add(run)
    db.session.commit()
    return run


def blank_seconds(blanks):
    """每個空格 5 秒；超過 4 個字母的單字，每多一個字母再加 0.5 秒。"""
    total = 0.0
    for word in blanks:
        letters = len(word.replace(" ", ""))
        extra = max(0, letters - cfg("LONG_WORD_LETTERS"))
        total += cfg("SECONDS_PER_BLANK") + extra * cfg("SECONDS_PER_EXTRA_LETTER")
    return round(total, 2)


def _save(run, state):
    run.state = dict(state)
    flag_modified(run, "state")
    db.session.commit()


def _hinted_parts(line):
    """在每個空格附上首字母與尾字母提示（3 個字母以上給頭尾，2 個字母只給頭）。"""
    out = []
    for part in line["parts"]:
        if "blank" in part:
            ans = line["blanks"][part["blank"]]
            part = dict(part)
            if len(ans) >= 3:
                part["head"], part["tail"] = ans[0], ans[-1]
            elif len(ans) == 2:
                part["head"] = ans[0]
        out.append(part)
    return out


def _prompt_payload(state, line_idx):
    line = state["lines"][line_idx]
    p = state["pending"]
    now = time.time()
    preview = max(0.0, p["issued"] - now)  # issued 會設在未來：先給玩家看中文，之後才開始計時
    remaining = min(p["seconds"], max(0.0, p["seconds"] - (now - p["issued"])))
    return {"type": "prompt", "parts": _hinted_parts(line), "zh": line["zh"], "blanks": len(line["blanks"]),
            "seconds": p["seconds"], "remaining": round(remaining, 2), "preview": round(preview, 2), "aura": state["aura"],
            "progress": [line_idx + 1, len(state["lines"])]}


def next_step(run):
    state = dict(run.state)
    if run.result != "playing":
        return end_payload(run)
    if state["pending"]:
        return _prompt_payload(state, state["pending"]["line"])
    if state["idx"] >= len(state["lines"]):
        _finish(run, state, "win")
        return end_payload(run)
    i = state["idx"]
    line = state["lines"][i]
    state["idx"] = i + 1
    prog = [i + 1, len(state["lines"])]
    if line["speaker"] == "OPP":
        state["log"].append({"line": i})
        _save(run, state)
        out = {"type": "opp", "en": line["en"], "progress": prog}
        if state.get("translator"):
            out["zh"] = line["zh"]  # 翻譯蒟蒻
        return out
    if not line["blanks"]:
        state["log"].append({"line": i})
        _save(run, state)
        return {"type": "me_auto", "en": line["en"], "progress": prog}
    secs = blank_seconds(line["blanks"])
    state["pending"] = {"line": i, "issued": time.time() + cfg("PROMPT_PREVIEW_SECONDS"), "seconds": secs}
    _save(run, state)
    return _prompt_payload(state, i)


def answer(run, answers, gave_up=False):
    state = dict(run.state)
    if run.result != "playing" or not state.get("pending"):
        return {"error": "現在沒有題目"}
    p = state["pending"]
    line = state["lines"][p["line"]]
    elapsed = max(0.0, time.time() - p["issued"])
    answers = list(answers or [])[: len(line["blanks"])]
    answers += [""] * (len(line["blanks"]) - len(answers))
    timeout = gave_up or elapsed > p["seconds"] + cfg("TIME_GRACE")
    per_blank = [normalize_answer(a) == normalize_answer(b) for a, b in zip(answers, line["blanks"])]
    correct = not timeout and all(per_blank)
    if correct:
        state["combo"] += 1
        state["max_combo"] = max(state["max_combo"], state["combo"])
        ratio = max(0.0, (p["seconds"] - elapsed) / p["seconds"])
        delta = cfg("AURA_CORRECT_BASE") + round(cfg("AURA_SPEED_BONUS") * ratio)
        if state["combo"] >= cfg("COMBO_THRESHOLD"):
            delta += cfg("COMBO_BONUS")
        new_aura = min(cfg("AURA_MAX"), state["aura"] + delta)
    else:
        state["combo"] = 0
        new_aura = max(0, state["aura"] - cfg("AURA_WRONG"))
    delta = new_aura - state["aura"]
    state["aura"] = new_aura
    state["log"].append({"line": p["line"], "given": [a.strip()[:40] for a in answers], "ok": per_blank,
                         "correct": correct, "timeout": timeout, "elapsed": round(min(elapsed, p["seconds"]), 1),
                         "delta": delta})
    state["pending"] = None
    out = {"correct": correct, "timeout": timeout, "delta": delta, "aura": new_aura,
           "combo": state["combo"], "en": line["en"], "blanks": line["blanks"] if not correct else None}
    if new_aura <= 0:
        _finish(run, state, "lose")
        out["end"] = end_payload(run)
    else:
        _save(run, state)
    return out


def _finish(run, state, result):
    run.result = result
    run.final_aura = state["aura"]
    run.duration_s = int(time.time() - state["started"])
    run.finished_at = utcnow()
    state["pending"] = None
    gained = None
    if result == "win":
        first = not ScriptClear.query.filter_by(user_id=run.user_id, difficulty=run.difficulty,
                                                script_file=run.script_file).first()
        full_aura = state["aura"] >= cfg("AURA_MAX")
        # 倍率相乘後只四捨五入一次：首破 ×1 / 重玩 ×0.2 → 殺氣滿 ×1.5 → 翻譯蒟蒻 ×0.6
        amount = float(cfg("EXP_SINGLE_FIRST").get(run.difficulty, 10))
        if not first:
            amount *= cfg("EXP_SINGLE_REPEAT_RATIO")
        if full_aura:
            amount *= cfg("FULL_AURA_EXP_RATIO")
        if state.get("translator"):
            amount *= cfg("TRANSLATOR_EXP_RATIO")
        amount = max(1, round(amount))
        if first:
            db.session.add(ScriptClear(user_id=run.user_id, difficulty=run.difficulty, script_file=run.script_file))
        gained = leveling.add_exp(run.user, amount)
        gained["first_clear"] = first
        gained["translator"] = bool(state.get("translator"))
        gained["full_aura"] = full_aura
        gained["full_aura_ratio"] = cfg("FULL_AURA_EXP_RATIO")
        run.exp_gained = amount
    state["exp"] = gained
    run.state = dict(state)
    flag_modified(run, "state")
    db.session.commit()


def end_payload(run):
    state = run.state
    out = {"type": "end", "result": run.result, "aura": run.final_aura, "max_combo": state.get("max_combo", 0),
           "exp": state.get("exp"), "all_cleared": all_cleared(run.user_id, run.difficulty)}
    endings = current_app.extensions["content"].endings()
    if run.result in ("win", "lose"):
        out["last_word"] = random.choice(endings[run.result])  # 對手最後一句話
    return out


def review_rows(run):
    state = run.state
    logs = {entry["line"]: entry for entry in state["log"]}
    rows = []
    last = max(logs) if logs else -1
    for i, line in enumerate(state["lines"]):
        if i > last:
            break
        rows.append({"line": line, "log": logs.get(i)})
    return rows, len(state["lines"])
