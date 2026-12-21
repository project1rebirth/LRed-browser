"""Сессия LRed Browser: какие вкладки были открыты при закрытии.

Восстановление сессии — выключаемая настройка (privacy-режим «запускаться
чистым»). Сохранение на delete-event окна: список URL/заголовков + активная
вкладка. Пустые/служебные вкладки не сохраняются.
"""
import json
import os
import time
from pathlib import Path

SKIP_URLS = ("", "about:blank")


class Session:
    def __init__(self, tabs=None, active=0, saved_ts=0):
        self.tabs = [t for t in (tabs or [])
                     if isinstance(t, dict) and t.get("url") not in SKIP_URLS]
        self.active = int(active or 0)
        self.saved_ts = int(saved_ts or 0)

    @property
    def empty(self):
        return not self.tabs

    # ---------- персистентность ----------
    @staticmethod
    def _path(data_dir):
        return Path(data_dir) / "session.json"

    @classmethod
    def load(cls, data_dir):
        try:
            raw = json.loads(cls._path(data_dir).read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
            return cls(raw.get("tabs"), raw.get("active"), raw.get("saved_ts"))
        except Exception:
            return cls()

    def save(self, data_dir, tabs, active=0):
        """tabs: список {url, title}; атомарно, как везде."""
        self.tabs = [t for t in (tabs or [])
                     if isinstance(t, dict) and t.get("url") not in SKIP_URLS]
        self.active = int(active or 0)
        self.saved_ts = int(time.time())
        try:
            p = self._path(data_dir)
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps({
                "tabs": self.tabs, "active": self.active, "saved_ts": self.saved_ts,
            }, ensure_ascii=False), encoding="utf-8")
            os.replace(str(tmp), str(p))
            return True
        except Exception as e:
            import sys
            print(f"[session] не сохранено: {e}", file=sys.stderr)
            return False

    @staticmethod
    def clear(data_dir):
        try:
            Session._path(data_dir).unlink(missing_ok=True)
        except Exception:
            pass
