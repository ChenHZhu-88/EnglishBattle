"""讀取 content/ 下的 TXT（腳本、髒話、主題、彈幕），檔案有修改就自動重新載入。"""
import os
import re
import threading

from .script_parser import parse_script

DIFFICULTIES = [
    ("elementary", "國小"),
    ("junior", "國中"),
    ("senior", "高中"),
    ("college", "大學"),
    ("hell", "地獄"),
]
DIFF_NAMES = dict(DIFFICULTIES)


def script_title(filename: str) -> str:
    name = filename[:-4] if filename.lower().endswith(".txt") else filename
    return re.sub(r"^\d+[_\-\s.]*", "", name) or name


class ContentStore:
    def __init__(self, root):
        self.root = root
        self._cache = {}
        self._lock = threading.Lock()
        for d, _ in DIFFICULTIES:
            os.makedirs(os.path.join(root, "scripts", d), exist_ok=True)

    # ---------- 基礎 ----------
    def _read(self, path, loader):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return None
        with self._lock:
            hit = self._cache.get(path)
            if hit and hit[0] == mtime:
                return hit[1]
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = loader(f.read())
        except (OSError, UnicodeDecodeError) as e:
            data = loader("") if loader is not _parse_script_loader else ([], [(0, f"無法讀取：{e}")])
        with self._lock:
            self._cache[path] = (mtime, data)
        return data

    def clear_cache(self):
        with self._lock:
            self._cache.clear()

    @staticmethod
    def _word_list(text):
        out = []
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                out.append(line)
        return out

    # ---------- 腳本 ----------
    def script_files(self, difficulty):
        if difficulty not in DIFF_NAMES:
            return []
        folder = os.path.join(self.root, "scripts", difficulty)
        try:
            names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".txt") and not n.startswith("."))
        except OSError:
            return []
        return names

    def list_scripts(self, difficulty, include_broken=False):
        out = []
        for name in self.script_files(difficulty):
            lines, errors = self.get_script_raw(difficulty, name)
            ok = not errors
            if ok or include_broken:
                out.append({"file": name, "title": script_title(name), "lines": len(lines),
                            "blanks": sum(len(l["blanks"]) for l in lines), "ok": ok, "errors": errors})
        return out

    def get_script_raw(self, difficulty, filename):
        if filename not in self.script_files(difficulty):
            return [], [(0, "找不到腳本")]
        path = os.path.join(self.root, "scripts", difficulty, filename)
        return self._read(path, _parse_script_loader) or ([], [(0, "找不到腳本")])

    def get_script(self, difficulty, filename):
        """回傳可遊玩的腳本 lines；格式有誤則回傳 None。"""
        lines, errors = self.get_script_raw(difficulty, filename)
        return None if errors else lines

    # ---------- 其他 TXT ----------
    def _list_file(self, name):
        return self._read(os.path.join(self.root, name), self._word_list) or []

    def badwords(self):
        return self._list_file("badwords.txt")

    def topics(self):
        return self._list_file("topics.txt")

    def endings(self):
        """回傳 {"win": [...], "lose": [...]}：單人模式結束時對手的最後一句話。"""
        out = {"win": [], "lose": []}
        for line in self._list_file("endings.txt"):
            key, _, text = line.partition(":")
            key, text = key.strip().lower(), text.strip()
            if key in out and text:
                out[key].append(text)
        out["win"] = out["win"] or ["Okay, okay... you win this time."]
        out["lose"] = out["lose"] or ["Practice your English first!"]
        return out

    def danmaku(self):
        items = self._list_file("danmaku.txt")
        return items or ["嗆爆了", "血流成河", "遜", "哭哭了"]


def _parse_script_loader(text):
    return parse_script(text)
