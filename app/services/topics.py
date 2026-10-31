import random

from flask import current_app

FALLBACK_TOPICS = ["誰的鼻子比較大", "誰比較會賴床", "誰的品味比較差"]


def resolve(custom, pfilter):
    """回傳 (topic, source, error)。custom 空白 → 從 topics.txt 隨機。"""
    custom = (custom or "").strip()
    limit = current_app.config["TOPIC_MAX_CHARS"]
    if custom:
        if len(custom) > limit:
            return None, None, f"主題最多 {limit} 個字"
        if pfilter.has_profanity(custom):
            return None, None, "主題含有不當字詞"
        return custom, "custom", None
    pool = current_app.extensions["content"].topics() or FALLBACK_TOPICS
    return random.choice(pool), "random", None
