"""Пути и каталоги LRed Browser.

Философия та же, что у LRed Music Player: портативность первым классом.
Данные (закладки, история, сессия, настройки) живут в data/ рядом с
приложением — браузер на флешке несёт свои закладки с собой. Если каталог
приложения не записуем (установка в Program Files / read-only), молча
падаем в ~/.config/lred-browser — плеер не должен требовать прав администратора.
"""
import os
import sys
from pathlib import Path

APP_NAME = "LRed-browser"


def app_dir():
    """Каталог приложения: рядом с exe (замороженная сборка) или с исходниками."""
    if getattr(sys, "frozen", False):          # PyInstaller
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def _portable_dir():
    return app_dir() / "data"


def data_dir():
    """Каталог данных: портативный (data/ рядом с приложением), если записуем,
    иначе пользовательский (~/.config/lred-browser). Никогда не бросает."""
    portable = _portable_dir()
    try:
        portable.mkdir(parents=True, exist_ok=True)
        probe = portable / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return portable
    except Exception:
        cfg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "lred-browser"
        try:
            cfg.mkdir(parents=True, exist_ok=True)
        except Exception:
            cfg = Path.home() / ".lred-browser"
            cfg.mkdir(parents=True, exist_ok=True)
        return cfg


def download_dir():
    """Каталог загрузок: ~/Downloads, если существует, иначе домашний каталог."""
    dl = Path.home() / "Downloads"
    return dl if dl.is_dir() else Path.home()


def start_page():
    """Локальная стартовая страница start.html: рядом с модулем пакета —
    и в исходниках, и в zip-сборках, и внутри exe (sys._MEIPASS/lred_browser/).
    Не найдена — None: оболочки тогда используют about:blank, не падают."""
    for cand in (Path(__file__).resolve().parent / "start.html",
                 getattr(sys, "_MEIPASS", None) and
                 (Path(sys._MEIPASS) / "lred_browser" / "start.html")):
        if cand and cand.is_file():
            return cand
    return None


def start_page_uri():
    """file:// URI стартовой страницы или None."""
    p = start_page()
    return p.as_uri() if p else None
