# -*- coding: utf-8 -*-
"""Тесты ядра LRed Browser (без GUI): настройки, закладки, история, сессия,
омнибокс, пути. Стиль — как в LRed Music Player: самопроверка check(),
ненулевой exit при любом провале."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lred_browser import paths, settings as S, bookmarks as B, history as H, session as SS, omnibox as O
from lred_browser import adblock as AB

PASS = FAIL = 0


def check(name, ok, extra=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {name}")
    else:
        FAIL += 1
        print(f"FAIL {name}  {extra}")


tmp = Path(tempfile.mkdtemp(prefix="lred_core_"))
try:
    # ---------- настройки ----------
    st = S.load(tmp)
    check("settings: дефолты", st == S.DEFAULTS, str(st))
    st["search_engine"] = "yandex"
    st["homepage"] = "https://ya.ru"
    st["history_limit"] = 10
    check("settings: save", S.save(st, tmp))
    st2 = S.load(tmp)
    check("settings: раунд-трип", st2["search_engine"] == "yandex"
          and st2["homepage"] == "https://ya.ru" and st2["history_limit"] == 10, str(st2))

    (tmp / "settings.json").write_text('{"search_engine":"xakep","homepage":"javascript:alert(1)",'
                                       '"history_limit":-5,"session_restore":"да"}', encoding="utf-8")
    bad = S.load(tmp)
    check("settings: битые значения откатываются к дефолтам",
          bad["search_engine"] == "duckduckgo" and bad["homepage"] == "about:start"
          and bad["history_limit"] == 500 and bad["session_restore"] is True, str(bad))

    (tmp / "settings.json").write_text("{это не json", encoding="utf-8")
    check("settings: битый JSON -> дефолты", S.load(tmp) == S.DEFAULTS)

    check("settings: engine_url кодирует запрос",
          S.engine_url({"search_engine": "yandex"}, "котики онлайн")
          == "https://yandex.ru/search/?text=%D0%BA%D0%BE%D1%82%D0%B8%D0%BA%D0%B8+%D0%BE%D0%BD%D0%BB%D0%B0%D0%B9%D0%BD")
    check("settings: неизвестный поисковик -> DDG",
          S.engine_url({"search_engine": "????"}, "q") == "https://duckduckgo.com/?q=q")

    # ---------- закладки ----------
    bk = B.Bookmarks()
    check("bookmarks: toggle добавляет", bk.toggle("https://a.ru", "A") is True)
    check("bookmarks: has", bk.has("https://a.ru"))
    check("bookmarks: повторное toggle снимает", bk.toggle("https://a.ru", "A") is False)
    check("bookmarks: после снятия нет", not bk.has("https://a.ru"))
    bk.toggle("https://a.ru", "A")
    bk.toggle("https://b.ru", "B")
    check("bookmarks: свежая сверху", bk.items[0]["url"] == "https://b.ru")
    check("bookmarks: add без дубля", bk.add("https://a.ru", "A") and len(bk) == 2)
    check("bookmarks: about:blank не добавляется", bk.toggle("about:blank", "x") is False)
    check("bookmarks: save", bk.save(tmp))
    bk2 = B.Bookmarks.load(tmp)
    check("bookmarks: раунд-трип", len(bk2) == 2 and bk2.has("https://a.ru")
          and bk2.get("https://b.ru")["title"] == "B")
    (tmp / "bookmarks.json").write_text("[{\"url\":\"\"},{\"garbage\":1}]", encoding="utf-8")
    bk3 = B.Bookmarks.load(tmp)
    check("bookmarks: битые записи отфильтрованы", len(bk3) == 0, str(bk3.items))

    # ---------- история ----------
    hi = H.History(limit=3)
    check("history: add", hi.add("https://x.ru/1", "Один") is True)
    hi.add("https://x.ru/1", "Один (обновл.)")
    check("history: подряд одинаковый не дублируется, но обновляет заголовок",
          len(hi) == 1 and hi.items[0]["title"] == "Один (обновл.)")
    hi.add("about:blank")
    hi.add("data:text/html,x")
    check("history: служебные не пишутся", len(hi) == 1)
    hi.add("https://x.ru/2", "2")
    hi.add("https://x.ru/3", "3")
    hi.add("https://x.ru/4", "4")
    check("history: лимит режет хвост", len(hi) == 3 and hi.items[0]["url"] == "https://x.ru/4")
    check("history: recent(n)", [h["url"] for h in hi.recent(2)] == ["https://x.ru/4", "https://x.ru/3"])
    check("history: save", hi.save(tmp))
    hi2 = H.History.load(tmp, limit=3)
    check("history: раунд-трип", len(hi2) == 3 and hi2.items[0]["url"] == "https://x.ru/4")
    hi0 = H.History(limit=0)
    hi0.add("https://y.ru")
    check("history: limit=0 не запоминает", len(hi0) == 0)
    (tmp / "history.json").write_text("не json", encoding="utf-8")
    check("history: битый JSON -> пустая", len(H.History.load(tmp)) == 0)

    # ---------- сессия ----------
    se = SS.Session()
    check("session: пустая пуста", se.empty)
    check("session: save с фильтром пустых",
          se.save(tmp, [{"url": "https://a.ru", "title": "A"},
                        {"url": "about:blank", "title": ""},
                        {"url": "https://b.ru", "title": "B"}], active=1))
    se2 = SS.Session.load(tmp)
    check("session: раунд-трип без служебных", len(se2.tabs) == 2
          and se2.tabs[0]["url"] == "https://a.ru" and se2.active == 1 and se2.saved_ts > 0)
    SS.Session.clear(tmp)
    check("session: clear", SS.Session.load(tmp).empty)

    # ---------- стек закрытых вкладок ----------
    cs = SS.ClosedStack()
    check("closed: пустой pop -> None", cs.pop() is None)
    check("closed: push url", cs.push("https://a.ru") is True)
    cs.push("https://b.ru")
    check("closed: LIFO", cs.pop() == "https://b.ru" and cs.pop() == "https://a.ru")
    cs.push("https://a.ru")
    check("closed: подряд тот же не дублируется", cs.push("https://a.ru") is False)
    check("closed: about:blank не запоминается", cs.push("about:blank") is False)
    check("closed: пустой не запоминается", cs.push("") is False)
    cs2 = SS.ClosedStack(cap=3)
    for u in ("https://1.ru", "https://2.ru", "https://3.ru", "https://4.ru"):
        cs2.push(u)
    check("closed: cap вытесняет старые", len(cs2) == 3, str(cs2._items))
    check("closed: вернулась последняя", cs2.pop() == "https://4.ru")

    # ---------- омнибокс ----------
    ddg = S.ENGINES["duckduckgo"]
    SEARCH = object()   # сентинел: ожидаем поисковый URL
    cases = [
        ("python.org", "https://python.org", "голый домен"),
        ("https://ya.ru/x?y=1", "https://ya.ru/x?y=1", "полный URL как есть"),
        ("http://старый.рф", "http://старый.рф", "http-схема сохранена"),
        ("//example.com", "https://example.com", "протокол-относительный"),
        ("localhost:8000", "https://localhost:8000", "localhost с портом"),
        ("192.168.1.1/admin", "https://192.168.1.1/admin", "IPv4 с путём"),
        ("кремль.рф", "https://кремль.рф", "IDN-домен"),
        ("duckduckgo.com/?q=котики", "https://duckduckgo.com/?q=котики", "домен с query"),
        ("file:///C:/index.html", "file:///C:/index.html", "file://"),
        ("about:blank", "about:blank", "about:"),
        ("3.14", SEARCH, "число с точкой — поиск"),
        ("как приготовить борщ", SEARCH, "фраза — поиск"),
        ("what is love", SEARCH, "англ фраза — поиск"),
        ("", None, "пустая строка"),
        ("   ", None, "пробелы"),
        ("https://a.ru", "https://a.ru", "пробелы вокруг срезаются"),
    ]
    for text, expected, label in cases:
        got = O.normalize(text, ddg)
        if expected is SEARCH:
            # ожидаем ПОИСК: не None и содержит поисковый домен
            ok = got is not None and got.startswith("https://duckduckgo.com/?q=")
            check(f"omnibox: {label}", ok, f"got={got}")
        else:
            check(f"omnibox: {label}", got == expected, f"got={got}")
    # «что такое python» содержит слово с точкой? нет — фраза с пробелом -> поиск
    got = O.normalize("что такое python.org вообще", ddg)
    check("omnibox: пробел в фразе побеждает домен", got is not None and "duckduckgo.com" in got, f"got={got}")
    # запрос кодируется
    got = O.normalize("борщ рецепт", ddg)
    check("omnibox: поиск URL-кодирует кириллицу",
          got == "https://duckduckgo.com/?q=%D0%B1%D0%BE%D1%80%D1%89+%D1%80%D0%B5%D1%86%D0%B5%D0%BF%D1%82", f"got={got}")

    # ---------- подсказки омнибокса ----------
    hist = [
        {"url": "https://habr.com/ru/all/", "title": "Хабр — главное", "ts": 3},
        {"url": "https://python.org/downloads/", "title": "Download Python", "ts": 2},
        {"url": "https://habr.com/ru/hubs/", "title": "Хабы Хабра", "ts": 1},
    ]
    bms = [{"url": "https://python.org", "title": "Python официальный"}]
    rows = O.suggest("python", hist, bms, ddg, "DuckDuckGo")
    check("suggest: строка поиска всегда последняя",
          rows and rows[-1]["kind"] == "search"
          and rows[-1]["url"].startswith("https://duckduckgo.com/?q=python"))
    check("suggest: закладка выше истории",
          rows[0]["kind"] == "bookmark" and rows[0]["url"] == "https://python.org",
          str(rows[:2]))
    rows = O.suggest("хабр", hist, [], ddg, "DuckDuckGo")
    check("suggest: кириллица в заголовке находит обе статьи",
          len([r for r in rows if r["kind"] == "history"]) == 2, str(rows))
    rows = O.suggest("хабр", hist, [], ddg, "DuckDuckGo")
    check("suggest: свежая история выше", rows[0]["url"] == "https://habr.com/ru/all/",
          str(rows[:2]))
    rows = O.suggest("python.org", hist, bms, ddg, "DuckDuckGo")
    check("suggest: URL-префикс совпадение",
          any(r["url"] == "https://python.org/downloads/" for r in rows if r["kind"] == "history"))
    rows = O.suggest("download python", hist, [], ddg, "DuckDuckGo")
    check("suggest: мешок слов по двум полям",
          rows and rows[0]["kind"] == "history"
          and rows[0]["url"] == "https://python.org/downloads/", str(rows[:1]))
    check("suggest: пустой текст — ничего", O.suggest("", hist, bms, ddg, "D") == [])
    check("suggest: схема — не мешаем", O.suggest("https://ya.ru", hist, bms, ddg, "D") == [])
    rows = O.suggest("совсем не то", hist, bms, ddg, "DuckDuckGo")
    check("suggest: без совпадений только поиск",
          len(rows) == 1 and rows[0]["kind"] == "search")
    rows = O.suggest("python", hist, bms, ddg, "DuckDuckGo", max_rows=3)
    check("suggest: max_rows ограничивает", len(rows) == 3 and rows[-1]["kind"] == "search",
          str(rows))
    rows = O.suggest("хабр", hist + hist, [], ddg, "DuckDuckGo")
    check("suggest: дедуп по url", len([r for r in rows if "habr" in r["url"]]) == 2,
          str(rows))

    # ---------- пути ----------
    check("paths: download_dir существует", paths.download_dir().exists())
    d = paths.data_dir()
    check("paths: data_dir записуем", (d / ".write-probe").write_text("ok") is not None)
    (d / ".write-probe").unlink()

    # ---------- локальная стартовая страница (v1.1.2) ----------
    sp = paths.start_page()
    check("start: start.html существует в пакете", sp is not None and sp.is_file())
    check("start: URI file://", (paths.start_page_uri() or "").startswith("file://"))
    check("start: дефолтная домашняя — about:start", S.DEFAULTS["homepage"] == "about:start")

    # ---------- блокировщик на списках uBlock Origin (v1.2) ----------
    check("adblock: дефолт включён", S.DEFAULTS["adblock"] is True)
    (tmp / "settings.json").write_text('{"adblock": "да"}', encoding="utf-8")
    check("adblock: битый флаг -> включён", S.load(tmp)["adblock"] is True)

    check("adblock: !#if env_chromium", AB._eval_env("env_chromium") is True)
    check("adblock: !#if env_firefox", AB._eval_env("env_firefox") is False)
    check("adblock: !#if !env_mobile", AB._eval_env("!env_mobile") is True)
    check("adblock: !#if && / ||",
          AB._eval_env("env_chromium && env_firefox || !env_mobile") is True)

    r = AB.parse_network_rule("||doubleclick.net^$script,image,third-party")
    check("adblock: якорное правило с опциями",
          r and r["hosts"] == ["doubleclick.net"] and r["types"] == {"script", "image"}
          and r["third"] is True, str(r))
    check("adblock: $domain= не конвертируется (WebKit не умеет)",
          AB.parse_network_rule("@@||x.org^$domain=good.com") is None)
    check("adblock: $popup не конвертируется",
          AB.parse_network_rule("||x.org^$popup") is None)
    check("adblock: $important распознан",
          AB.parse_network_rule("||x.org^$important")["important"] is True)
    check("adblock: процедурная косметика отброшена",
          AB.parse_cosmetic_rule("a.ru##div:has-text(м)") is None)
    check("adblock: доменная косметика",
          AB.parse_cosmetic_rule("ya.ru##.promo") == (["ya.ru"], ".promo"))

    # PyEngine (фолбэк-движок)
    pe = AB.PyEngine(["\n".join([
        "||blocked.example^",
        "||ads.imp.example^$important",
        "@@||skip.example^",
        "/banner/*/img.png$image",
        "##.gen-banner",
        "ok.example##.site-ad",
        "!#if (env_firefox)",
        "||firefox-only.example^",
        "!#endif",
        "!#if (env_chromium)",
        "||chromium-rule.example^",
        "!#endif",
    ])])
    check("adblock/фолбэк: якорный домен",
          pe.check_network_urls("https://x.blocked.example/a.js", "https://p.ru/", "script").matched)
    check("adblock/фолбэк: генерик с типом",
          pe.check_network_urls("https://s.com/banner/x/img.png", "https://s.com/", "image").matched)
    check("adblock/фолбэк: тип не совпал — пропуск",
          not pe.check_network_urls("https://s.com/banner/x/img.png", "https://s.com/", "script").matched)
    check("adblock/фолбэк: исключение",
          not pe.check_network_urls("https://a.skip.example/x.js", "https://p.ru/", "script").matched)
    check("adblock/фолбэк: $important блокирует",
          pe.check_network_urls("https://ads.imp.example/x", "https://p.ru/", "script").matched)
    check("adblock/фолбэк: document не блокируется",
          not pe.check_network_urls("https://x.blocked.example/", "", "document").matched)
    check("adblock/фолбэк: env_firefox отсечён",
          not pe.check_network_urls("https://firefox-only.example/x", "", "script").matched)
    check("adblock/фолбэк: env_chromium включён",
          pe.check_network_urls("https://chromium-rule.example/x", "", "script").matched)
    sel = pe.hide_selectors("https://ok.example/page")
    check("adblock/фолбэк: косметика generic+домен",
          set(sel) == {".gen-banner", ".site-ad"}, str(sel))

    # WebKit JSON
    wj = json.loads(AB.build_webkit_json([
        "||doubleclick.net^\n##.banner-ad\n@@||safe.org^\nya.ru##.promo\n"]))
    kinds = [r["action"]["type"] for r in wj]
    check("adblock/WebKit: все типы действий",
          {"block", "css-display-none", "ignore-previous-rules"} <= set(kinds), str(kinds))
    check("adblock/WebKit: исключения в конце", wj[-1]["action"]["type"] == "ignore-previous-rules")
    check("adblock/WebKit: if-domain у якорного правила",
          any(r["trigger"].get("if-domain") == ["*doubleclick.net"]
              for r in wj if r["action"]["type"] == "block"))
    check("adblock/WebKit: доменная косметика с if-domain",
          any(r["action"].get("selector") == ".promo" and r["trigger"].get("if-domain") == ["*ya.ru"]
              for r in wj if r["action"]["type"] == "css-display-none"))

    # оркестратор Adblock на изолированной базе (не трогаем вшитую)
    tmp2 = Path(tempfile.mkdtemp(prefix="lred_ab_"))
    try:
        ab = AB.Adblock(tmp2, enabled=True)
        ab._cache_dir = tmp2 / "filters"
        ab._bundled = tmp2 / "bundled"
        ab._cache_dir.mkdir()
        ab._bundled.mkdir()
        (ab._cache_dir / "easylist.txt").write_text(
            "||blocked.example^\n@@||skip.example^\n##.topbanner\nok.example##.ad-here\n",
            encoding="utf-8")
        ab.rebuild()
        check("adblock: движок собран", ab.ready)
        check("adblock: якорный домен блокируется",
              ab.check("https://x.blocked.example/a.js", "https://page.ru/", "script") is True)
        check("adblock: главная навигация не блокируется",
              ab.check("https://x.blocked.example/", "", "document") is False)
        ab.enabled = False
        check("adblock: выключен — пропускает",
              ab.check("https://x.blocked.example/a.js", "", "script") is False)
        ab.enabled = True
        css = ab.css_for("https://ok.example/page",
                         classes=["topbanner", "ad-here"])
        check("adblock: косметика домена + generic",
              "topbanner" in css and "ad-here" in css, css[:120])
        css2 = ab.css_for("https://other.example/page", classes=["topbanner"])
        check("adblock: чужой домен — только generic",
              "topbanner" in css2 and "ad-here" not in css2, css2[:120])
        check("adblock: info() перечисляет правила", "правил" in ab.info(), ab.info())
    finally:
        shutil.rmtree(tmp2, ignore_errors=True)

    print(f"\nИТОГ: PASS={PASS} FAIL={FAIL}")
    sys.exit(1 if FAIL else 0)
finally:
    shutil.rmtree(tmp, ignore_errors=True)
