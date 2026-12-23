"""Настройки LRed Browser: JSON, минимум полей, честная валидация.

Все значения по умолчанию безопасны и не требуют сети. Поисковик —
DuckDuckGo (без трекинга по умолчанию), но Яндекс/Google/Bing/Startpage
выбираются одним кликом — браузер для людей, а не для принципов.
"""
import json
import copy
from pathlib import Path

# Шаблоны поисковиков: {q} — место запроса (URL-encoded)
ENGINES = {
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "google": "https://www.google.com/search?q={q}",
    "yandex": "https://yandex.ru/search/?text={q}",
    "bing": "https://www.bing.com/search?q={q}",
    "startpage": "https://www.startpage.com/sp/search?query={q}",
}
ENGINE_NAMES = {
    "duckduckgo": "DuckDuckGo",
    "google": "Google",
    "yandex": "Яндекс",
    "bing": "Bing",
    "startpage": "Startpage",
}

DEFAULTS = {
    "search_engine": "duckduckgo",
    # локальная стартовая страница (start.html в пакете): открывается
    # мгновенно и без сети; поисковая строка там отправляет в DuckDuckGo
    "homepage": "about:start",
    "session_restore": True,
    "history_limit": 500,      # записей; 0 = не помнить историю
    "downloads_ask": False,    # v1: качать сразу в Downloads без вопросов
    "adblock": True,           # v1.2: блокировщик на списках uBlock Origin
}


def settings_path(data_dir):
    return Path(data_dir) / "settings.json"


def _validate(raw):
    """Привести словарь к допустимым значениям: чужой/битый settings.json
    не должен ронять браузер или подсунуть протухший URL."""
    out = copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        return out
    if raw.get("search_engine") in ENGINES:
        out["search_engine"] = raw["search_engine"]
    hp = raw.get("homepage")
    if isinstance(hp, str) and hp.strip():
        hp = hp.strip()
        if hp.startswith(("http://", "https://", "about:", "file://")) or hp == "about:blank":
            out["homepage"] = hp
    if isinstance(raw.get("session_restore"), bool):
        out["session_restore"] = raw["session_restore"]
    if isinstance(raw.get("history_limit"), int) and 0 <= raw["history_limit"] <= 100000:
        out["history_limit"] = raw["history_limit"]
    if isinstance(raw.get("downloads_ask"), bool):
        out["downloads_ask"] = raw["downloads_ask"]
    if isinstance(raw.get("adblock"), bool):
        out["adblock"] = raw["adblock"]
    return out


def load(data_dir):
    p = settings_path(data_dir)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return _validate(None)          # нет файла / битый JSON — дефолты
    return _validate(raw)


def save(settings, data_dir):
    """Сохранить настройки. Ошибка диска не должна ронять браузер:
    тихо логируем в stderr и живём дальше (следующее сохранение повторит)."""
    import sys
    try:
        p = settings_path(data_dir)
        p.write_text(json.dumps(settings, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        return True
    except Exception as e:
        print(f"[settings] не сохранено: {e}", file=sys.stderr)
        return False


def engine_url(settings, query):
    """URL поиска для запроса по выбранному поисковику."""
    from urllib.parse import quote_plus
    tpl = ENGINES.get(settings.get("search_engine"), ENGINES["duckduckgo"])
    return tpl.format(q=quote_plus(query))
