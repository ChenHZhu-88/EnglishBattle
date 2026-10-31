"""等級、EXP 曲線與頭銜。

從 L 升到 L+1 需要 floor(100 x 1.04^(L-1)) EXP；最高 100 級（累計約 118,860 EXP）。
"""
import math

MAX_LEVEL = 100

TITLES = [
    # (最低等級, 頭銜, 徽章檔名)
    (1, "新手", "rookie"),
    (10, "見習生", "apprentice"),
    (20, "戰士", "warrior"),
    (35, "狂戰士", "berserker"),
    (50, "猛哥", "boss"),
    (65, "爆破專家", "demolisher"),
    (80, "地獄魔王", "hellking"),
    (95, "撒旦親爹", "satan"),
]


def need(level: int) -> int:
    """從 level 升到 level+1 需要的 EXP。"""
    if level >= MAX_LEVEL:
        return 0
    return math.floor(100 * 1.04 ** (level - 1))


_CUM = [0, 0]  # _CUM[L] = 到達 L 級所需累計 EXP
for _L in range(1, MAX_LEVEL):
    _CUM.append(_CUM[-1] + need(_L))


def level_for_exp(total: int) -> int:
    lv = 1
    while lv < MAX_LEVEL and total >= _CUM[lv + 1]:
        lv += 1
    return lv


def progress(total: int):
    lv = level_for_exp(total)
    if lv >= MAX_LEVEL:
        return {"level": lv, "into": 0, "need": 0, "pct": 100}
    into = total - _CUM[lv]
    n = need(lv)
    return {"level": lv, "into": into, "need": n, "pct": int(into * 100 / n)}


def exp_to_reach(level: int) -> int:
    """到達 level 級所需的累計 EXP。"""
    return _CUM[max(1, min(level, MAX_LEVEL))]


def next_title(level: int):
    for lv, name, badge in TITLES:
        if lv > level:
            return {"name": name, "badge": badge, "min": lv}
    return None


def title_book(level: int, total_exp: int):
    """頭銜圖鑑：每個頭銜的解鎖等級、所需累計 EXP、是否解鎖、還差多少。"""
    cur = title_for_level(level)["name"]
    rows = []
    for lv, name, badge in TITLES:
        need_total = exp_to_reach(lv)
        rows.append({"min": lv, "name": name, "badge": badge, "exp": need_total,
                     "unlocked": level >= lv, "current": name == cur,
                     "left": max(0, need_total - total_exp)})
    return rows


def title_for_level(level: int):
    cur = TITLES[0]
    for t in TITLES:
        if level >= t[0]:
            cur = t
    return {"name": cur[1], "badge": cur[2], "min": cur[0]}


def add_exp(user, amount: int):
    """加 EXP 並更新等級（呼叫端負責 commit）。"""
    amount = max(0, int(amount))
    old = user.level or 1
    user.exp = (user.exp or 0) + amount
    user.level = level_for_exp(user.exp)
    t = title_for_level(user.level)
    return {
        "gained": amount,
        "old_level": old,
        "new_level": user.level,
        "leveled_up": user.level > old,
        "title": t["name"],
        "badge": t["badge"],
        "new_title": title_for_level(old)["name"] != t["name"],
        "progress": progress(user.exp),
        "next_title": next_title(user.level),
    }
