"""腳本 TXT 解析。

格式（一行一句）：
    ME: You are so "dumb". ; 你真愚蠢;
    OPP: Is it? ; 是嗎？;
- ME 代表使用者，OPP 代表對方
- 英文中 "..." 包住的單字就是要挖空的答案
- 空行與 # 開頭的行會被略過
"""
import re

LINE_RE = re.compile(r"^(ME|OPP)\s*[:：]\s*(.+?)\s*[;；]\s*(.+?)\s*[;；]?\s*$", re.IGNORECASE)
BLANK_RE = re.compile(r'"([^"]+)"')
QUOTE_FIX = str.maketrans({"“": '"', "”": '"', "＂": '"', "’": "'", "‘": "'"})
EDGE_PUNCT = " \t.,!?;:'\"()[]{}…-–—"


def normalize_answer(s: str) -> str:
    s = (s or "").translate(QUOTE_FIX).strip().lower()
    s = s.strip(EDGE_PUNCT)
    return re.sub(r"\s+", " ", s)


def _parts(en: str):
    """把英文句子切成 [{'text':..}, {'blank':i,'len':n}, ...] 給前端用（不含答案）。"""
    parts, idx, last = [], 0, 0
    for m in BLANK_RE.finditer(en):
        if m.start() > last:
            parts.append({"text": en[last:m.start()]})
        parts.append({"blank": idx, "len": len(m.group(1))})
        idx += 1
        last = m.end()
    if last < len(en):
        parts.append({"text": en[last:]})
    return parts


def parse_script(text: str):
    """回傳 (lines, errors)。errors 為 [(行號, 訊息)]。"""
    lines, errors = [], []
    text = text.lstrip("﻿")
    for no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = line.translate(QUOTE_FIX)
        m = LINE_RE.match(line)
        if not m:
            errors.append((no, "格式錯誤，應為  ME: 英文 ; 中文 ;"))
            continue
        speaker, en, zh = m.group(1).upper(), m.group(2).strip(), m.group(3).strip()
        if en.count('"') % 2:
            errors.append((no, "雙引號沒有成對"))
            continue
        blanks = [b.strip() for b in BLANK_RE.findall(en)]
        if any(not b for b in blanks):
            errors.append((no, "挖空內容不可為空"))
            continue
        plain = BLANK_RE.sub(lambda mm: mm.group(1), en)
        if speaker == "OPP":
            blanks = []  # 對方的句子不挖空
        lines.append({
            "speaker": speaker,
            "en": plain,
            "zh": zh,
            "blanks": blanks,
            "parts": _parts(en) if blanks else [{"text": plain}],
            "src_no": no,
        })
    if not lines:
        errors.append((0, "腳本沒有任何句子"))
    elif not any(l["speaker"] == "ME" and l["blanks"] for l in lines):
        errors.append((0, "腳本至少要有一句 ME 的挖空句"))
    return lines, errors
