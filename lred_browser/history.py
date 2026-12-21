"""История LRed Browser: локальная, ограниченная, без отправки куда-либо.

Отличия от «большой» истории браузеров принципиальные:
- лимит записей настраивается (по умолчанию 500, 0 = выключить запоминание);
- о себе не переживает: выгрузка старого за пределы лимита — норма;
- служебные страницы (about:blank, data:) в историю не попадают;
- подряд одинаковые URL не дублируются (F5 не раздувает историю).
"""
import json
import os
import time
from pathlib import Path

SKIP_PREFIXES = ("about:", "data:")


def _norm(url):
    return str(url or "").strip()


class History:
    def __init__(self, items=None, limit=500):
        self.limit = int(limit or 0)
        self.items = [h for h in (items or [])
                      if isinstance(h, dict) and h.get("url")]

    # ---------- изменение ----------
    def add(self, url, title=""):
        """Записать переход. Возвращает True, если запись реально добавлена."""
        url = _norm(url)
        if not url or url.startswith(SKIP_PREFIXES):
            return False
        if self.limit <= 0:
            return False
        if self.items and self.items[0].get("url") == url:
            # тот же URL подряд: обновим заголовок (мог уточниться), не дублируя
            self.items[0]["title"] = str(title or self.items[0].get("title") or "")
            return False
        self.items.insert(0, {
            "url": url,
            "title": str(title or url),
            "ts": int(time.time()),
        })
        if len(self.items) > self.limit:
            del self.items[self.limit:]
        return True

    def clear(self):
        self.items = []

    # ---------- чтение ----------
    def recent(self, n=20):
        return self.items[:n]

    def __len__(self):
        return len(self.items)

    # ---------- персистентность ----------
    @staticmethod
    def _path(data_dir):
        return Path(data_dir) / "history.json"

    @classmethod
    def load(cls, data_dir, limit=500):
        try:
            raw = json.loads(cls._path(data_dir).read_text(encoding="utf-8"))
            return cls(raw if isinstance(raw, list) else None, limit=limit)
        except Exception:
            return cls(limit=limit)

    def save(self, data_dir):
        try:
            p = self._path(data_dir)
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.items, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(str(tmp), str(p))
            return True
        except Exception as e:
            import sys
            print(f"[history] не сохранено: {e}", file=sys.stderr)
            return False
