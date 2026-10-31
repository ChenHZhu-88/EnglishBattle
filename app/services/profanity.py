"""髒話過濾。詞庫：content/badwords.txt

詞庫規則（一行一個）：
- 一般英文詞：整字比對，含常見變化（s / es / ed / ing / er / ers），避免誤殺（assassin 不會被擋 ass）
- 以 * 開頭：只要「出現在字裡」就擋，例如 *fuck 會擋 fucking、motherfucker
- 中文詞：句子去掉空白與符號後只要包含就擋
過濾前會先正規化：轉小寫、常見替換字（0→o 1→i 3→e 4→a @→a $→s 5→s 7→t）、
把 f u c k / f.u.c.k 這種拆開的單字母合併，並把 f*ck 的 * 視為萬用字元。
"""
import re
from functools import lru_cache

from flask import current_app

LEET = str.maketrans({"0": "o", "1": "i", "!": "i", "3": "e", "4": "a", "@": "a",
                      "$": "s", "5": "s", "7": "t", "+": "t", "|": "l"})
TOKEN_RE = re.compile(r"[A-Za-z0-9@$!+*|]+")
CJK_RE = re.compile(r"[㐀-鿿豈-﫿]")
SUFFIXES = ("", "s", "es", "ed", "ing", "er", "ers", "in", "y")
MASK = "***"


def _norm_token(tok: str) -> str:
    tok = tok.strip("!|+")  # 句尾驚嘆號等不是替換字
    return re.sub(r"[^a-z*]", "", tok.lower().translate(LEET))


class ProfanityFilter:
    def __init__(self, words):
        self.exact, self.substr, self.cjk = set(), set(), set()
        for w in words:
            w = w.strip()
            if not w:
                continue
            if CJK_RE.search(w):
                self.cjk.add(re.sub(r"\s+", "", w))
            elif w.startswith("*"):
                n = _norm_token(w[1:])
                if n:
                    self.substr.add(n)
            else:
                n = _norm_token(w)
                if n:
                    self.exact.add(n)

    def _bad_token(self, norm: str) -> bool:
        if not norm or not any(c.isalpha() for c in norm):
            return False
        if "*" in norm:  # f*ck → 萬用字元比對
            if norm.strip("*") == "":
                return False
            pat = re.compile("^" + re.escape(norm).replace(r"\*", "[a-z]?") + "$")
            cands = {w + s for w in self.exact for s in SUFFIXES} | self.substr
            return any(pat.match(c) for c in cands)
        for s in SUFFIXES:
            if s and norm.endswith(s) and norm[: -len(s)] in self.exact:
                return True
        if norm in self.exact:
            return True
        return any(sub in norm for sub in self.substr)

    def _spans(self, text: str):
        spans = []
        toks = [(m.start(), m.end(), m.group()) for m in TOKEN_RE.finditer(text)]
        # 1) 一般單字
        for s, e, t in toks:
            if self._bad_token(_norm_token(t)):
                spans.append((s, e))
        # 2) 拆開的單字母：f u c k、f.u.c.k
        i = 0
        while i < len(toks):
            j = i
            while j < len(toks) and len(toks[j][2]) == 1 and (j == i or toks[j][0] - toks[j - 1][1] <= 3):
                j += 1
            if j - i >= 3:
                joined = _norm_token("".join(t[2] for t in toks[i:j]))
                if self._bad_token(joined) or any(sub in joined for sub in self.substr | self.exact if len(sub) >= 3):
                    spans.append((toks[i][0], toks[j - 1][1]))
                i = j
            else:
                i += 1
        # 3) 中文
        if self.cjk:
            keep = [(i, ch) for i, ch in enumerate(text) if ch.isalnum()]
            clean = "".join(ch for _, ch in keep).lower()
            for w in self.cjk:
                start = clean.find(w)
                while start != -1:
                    spans.append((keep[start][0], keep[start + len(w) - 1][0] + 1))
                    start = clean.find(w, start + 1)
        return spans

    def has_profanity(self, text: str) -> bool:
        return bool(self._spans(text or ""))

    def clean(self, text: str) -> str:
        spans = sorted(self._spans(text or ""))
        if not spans:
            return text
        merged = [list(spans[0])]
        for s, e in spans[1:]:
            if s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        out, last = [], 0
        for s, e in merged:
            out.append(text[last:s])
            out.append(MASK)
            last = e
        out.append(text[last:])
        return "".join(out)


@lru_cache(maxsize=4)
def _build(words_tuple):
    return ProfanityFilter(words_tuple)


def get_filter() -> ProfanityFilter:
    words = current_app.extensions["content"].badwords()
    return _build(tuple(words))
