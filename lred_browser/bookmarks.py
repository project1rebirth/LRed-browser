"""Закладки LRed Browser: плоский список, JSON, без папок (v1).

Кнопка «звезда»/Ctrl+D — переключатель: есть закладка → снять, нет → добавить.
Данные пользователя неприкосновенны: запись атомарная (tmp+rename), чтобы
выключение питания посреди сохранения не оставило полуфайл.
"""
import json
import os
import time
from pathlib import Path


class Bookmarks:
    """Список закладок с дедупом по URL и атомарным сохранением."""

    def __init__(self, items=None):
        self.items = [b for b in (items or [])
                      if isinstance(b, dict) and b.get("url") and b.get("title") is not None]

    # ---------- изменение ----------
    def toggle(self, url, title=""):
        """Добавить закладку; если уже есть — убрать. Возвращает True,
        если после вызова закладка СУЩЕСТВУЕТ (для индикации звезды)."""
        url = str(url or "").strip()
        if not url or url in ("about:blank",):
            return False
        if self.has(url):
            self.items = [b for b in self.items if b.get("url") != url]
            return False
        self.items.insert(0, {
            "url": url,
            "title": str(title or url),
            "added": int(time.time()),
        })
        return True

    def add(self, url, title=""):
        """Добавить безусловно (для импорта/тестов); дубликаты молча игнорируются."""
        if not self.has(url):
            self.toggle(url, title)
        return self.has(url)

    def remove(self, url):
        self.items = [b for b in self.items if b.get("url") != url]

    # ---------- чтение ----------
    def has(self, url):
        return any(b.get("url") == url for b in self.items)

    def get(self, url):
        for b in self.items:
            if b.get("url") == url:
                return b
        return None

    def __len__(self):
        return len(self.items)

    def __iter__(self):
        return iter(self.items)

    # ---------- персистентность ----------
    @staticmethod
    def _path(data_dir):
        return Path(data_dir) / "bookmarks.json"

    @classmethod
    def load(cls, data_dir):
        try:
            raw = json.loads(cls._path(data_dir).read_text(encoding="utf-8"))
            return cls(raw if isinstance(raw, list) else None)
        except Exception:
            return cls()                 # нет файла / битый — начинаем с пустого

    def save(self, data_dir):
        """Атомарно: tmp-файл + rename. Битая закладка (без url) не пишем."""
        try:
            p = self._path(data_dir)
            clean = [b for b in self.items if b.get("url")]
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            os.replace(str(tmp), str(p))   # атомарно на той же ФС
            return True
        except Exception as e:
            import sys
            print(f"[bookmarks] не сохранено: {e}", file=sys.stderr)
            return False
