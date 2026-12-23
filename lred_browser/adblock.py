# -*- coding: utf-8 -*-
"""Блокировщик рекламы LRed Browser — списки uBlock Origin в базе.

«Расширение» uBlock Origin в WebView2/WebKit2GTK поставить нельзя (движки
не подгружают браузерные расширения), поэтому блокировщик встроен в ядро
и работает на ТЕХ ЖЕ списках, что и uBlock: EasyList, EasyPrivacy,
списки uAssets (uBlockOrigin/uAssets) и русскоязычный фильтр AdGuard в
uBlock-совместимом экспорте. База вшита в пакет (assets/filters/) и
обновляется в фоне в каталог данных (раз в 7 дней, без сети — живёт на
вшитой базе).

Движок: библиотека `adblock` (Rust, движок Brave — pip install adblock).
Если её нет (экзотическая система) — чистопитонный фолбэк PyEngine:
якорные правила ||домен^, исключения @@, $third-party, важные $important,
косметика ## — покрывает большинство правил списков.

Платформенная интеграция:
  Windows (WebView2) — перехват запросов WebResourceRequested + косметика
    через скрипт, создаваемый на каждом документе (нет «вспышки» рекламы);
  Linux (WebKit2GTK) — нативные контент-фильтры WebKitUserContentFilterStore:
    наши правила конвертируются в JSON-формат WebKit (block/css-display-none/
    ignore-previous-rules), косметика применяется движком WebKit без JS.
"""
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

try:
    from adblock import Engine, FilterSet   # Rust-движок (pip install adblock)
    _RUST_OK = True
except ImportError:                          # фолбэк, см. PyEngine
    _RUST_OK = False

# --------------------------------------------------------------- база списков
# Порядок = приоритет при чтении. Файлы качает scripts/fetch_filters.py
# (seed коммитится в репозиторий, release.yml обновляет перед сборкой exe).
FILTER_LISTS = [
    ("easylist.txt", "EasyList",
     "https://easylist.to/easylist/easylist.txt"),
    ("easyprivacy.txt", "EasyPrivacy",
     "https://easylist.to/easylist/easyprivacy.txt"),
    ("ublock-filters.txt", "uBlock filters",
     "https://raw.githubusercontent.com/uBlockOrigin/uAssets/master/filters/filters.txt"),
    ("ublock-privacy.txt", "uBlock Privacy",
     "https://raw.githubusercontent.com/uBlockOrigin/uAssets/master/filters/privacy.txt"),
    ("ublock-quickfixes.txt", "uBlock Quick fixes",
     "https://raw.githubusercontent.com/uBlockOrigin/uAssets/master/filters/quick-fixes.txt"),
    ("ublock-badware.txt", "uBlock Badware",
     "https://raw.githubusercontent.com/uBlockOrigin/uAssets/master/filters/badware.txt"),
    ("adguard-ru.txt", "AdGuard RU",
     "https://filters.adtidy.org/extension/ublock/filters/1.txt"),
]

REFRESH_DAYS = 7

# типы ресурсов: наши имена (совместимы с adblock-rust) -> имена WebKit JSON
_WEBKIT_TYPE = {
    "script": "script",
    "image": "image",
    "stylesheet": "style-sheet",
    "subdocument": "document",
    "document": "document",
    "xmlhttprequest": "raw",
    "other": "raw",
    "object": "raw",
    "media": "media",
    "font": "font",
}
# опции uBO -> наши типы (неизвестные/неприступные опции игнорируются)
_OPT_TYPE = {
    "script": "script", "image": "image", "stylesheet": "stylesheet",
    "style": "stylesheet", "subdocument": "subdocument", "doc": "document",
    "document": "document", "xmlhttprequest": "xmlhttprequest", "xhr": "xmlhttprequest",
    "media": "media", "font": "font", "object": "object", "other": "other",
    "ping": "other", "websocket": None, "popup": None, "all": None,
}
# процедурные/небезопасные косметические операторы — пропускаем
_COSMETIC_SKIP = (":has-text(", ":style(", ":matches-attr(", ":matches-path(",
                  ":watch-attr(", ":upward(", ":remove(", ":remove-attr(",
                  ":remove-class(", ":nth-ancestor(", ":others(", ":shadow(",
                  "shadow(", "+js(", "##^")


def bundled_filters_dir():
    """Вшитая база: assets/filters рядом с бандлом (или корнем репо)."""
    root = getattr(sys, "_MEIPASS", None) \
        or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return Path(root) / "assets" / "filters"


# ------------------------------------------------------------------- парсер

def _eval_env(cond):
    """Мини-оценка условий !#if списков uAssets: мы Chromium-подобные
    (WebView2) / WebKit — «мобильные» и «firefox»-правила пропускаем."""
    cond = cond.strip().lower()
    if not cond:
        return True
    if "||" in cond:
        return any(_eval_env(c) for c in cond.split("||"))
    if "&&" in cond:
        return all(_eval_env(c) for c in cond.split("&&"))
    val = cond.strip("() ")
    if val.startswith("!"):
        return not _eval_env(val[1:])
    truth = {"env_chromium": True, "env_webkit": True, "ext_ublock": True,
             "ext_ublock_all": True, "env_legacy": False, "env_firefox": False,
             "env_mobile": False, "env_safari": False, "ext_abp": False,
             "ext_adguard": False, "adguard": False, "cap_html_filtering": False,
             "cap_user_stylesheet": True, "false": False, "true": True}
    return truth.get(val, True)


def iter_effective_lines(text):
    """Строки списков с учётом !#if/!#endif (условия uAssets)."""
    stack = []                       # True = блок включён
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("!") or line.startswith("[Adblock"):
            if line.startswith("!#if"):
                cond = line[4:].strip("() \t")
                stack.append(_eval_env(cond))
            elif line.startswith("!#endif"):
                if stack:
                    stack.pop()
            elif line.startswith("!#else"):
                if stack:
                    stack[-1] = not stack[-1]
            continue
        if stack and not all(stack):
            continue
        yield line


def _split_options(rule):
    """Правило$опции -> (pattern, [options]). '$' в uBO-паттернах не бывает."""
    if "$" not in rule:
        return rule, []
    pat, opts = rule.split("$", 1)
    return pat, [o.strip().lower() for o in opts.split(",") if o.strip()]


def parse_network_rule(line):
    """Блокирующее/исключающее сетевое правило -> dict | None.

    dict: exception, hosts (из ||host), pattern, types (None = все),
    third (True=3rd-party, False=1st-party, None=любой), important.
    Правила с $domain=/$redirect/$csp/$removeparam/$popup-only не
    конвертируются (WebKit их не умеет; Rust-движок получает их как есть)."""
    exception = line.startswith("@@")
    body = line[2:] if exception else line
    if body.startswith("/") and body.endswith("/") and len(body) > 2:
        return None                       # regex-правила не поддерживаем
    pat, opts = _split_options(body)
    if not pat:
        return None

    types, third, important, hard = set(), None, False, False
    for o in opts:
        if o == "important":
            important = True
        elif o in ("third-party", "3p"):
            third = True
        elif o in ("first-party", "1p", "~third-party"):
            third = False
        elif o.startswith("domain=") or o.startswith("from="):
            hard = True                   # условие по странице — WebKit не умеет
        elif o.startswith(("redirect", "csp", "removeparam", "replace=", "ghide",
                           "urlskip", "priv", "uritr", "css", "js")):
            hard = True
        elif o in _OPT_TYPE:
            t = _OPT_TYPE[o]
            if t:
                types.add(t)
    if "popup" in opts or "websocket" in opts:
        hard = True                       # эти ресурсы перехватить нельзя
    if hard:
        return None

    hosts = []
    pattern = pat
    if pat.startswith("||"):
        rest = pat[2:]
        m = re.match(r"[A-Za-z0-9._\-]+", rest)
        if not m:
            return None
        hosts.append(m.group(0).lower().strip("."))
        tail = rest[m.end():]
        pattern = tail if tail else ".*"
    if pattern.startswith("|"):
        pattern = "^" + pattern[1:]
    if pattern.endswith("|"):
        pattern = pattern[:-1] + "$"
    if pattern == "" or pattern == "^":
        pattern = ".*"
    return {"exception": exception, "hosts": hosts, "pattern": pattern,
            "types": types or None, "third": third, "important": important}


def parse_cosmetic_rule(line):
    """домены##селектор -> ([домены], селектор) | None (несовместимые — None)."""
    m = re.search(r"(#@?#|\#@?\?#|##|#$#|#@#\$#|%#)", line)
    if not m:
        return None
    sep = m.group(0)
    if sep not in ("##", "#@#"):
        return None                       # #$# сниппеты и пр. — не для нас
    if "#" in sep and sep == "#@#":
        return None                       # #@# (unhide) WebKit не выражает
    domains_part, selector = line[:m.start()], line[m.end():]
    selector = selector.strip()
    if not selector or "{" in selector or ";" in selector:
        return None
    low = selector.lower()
    if any(t in low for t in _COSMETIC_SKIP):
        return None
    domains = [d.strip().lower() for d in domains_part.split(",") if d.strip()]
    return domains, selector


# ------------------------------------------- чистопитонный фолбэк-движок

class _Match(object):
    __slots__ = ("matched",)

    def __init__(self, matched):
        self.matched = matched


class PyEngine(object):
    """Мини-движок без Rust: якорные домены (суффикс-обход словаря),
    генерики (regex + быстрый префикс-фильтр по литеральному куску),
    исключения, $important поверх исключений, косметика по доменам.
    Фолбэк-путь: скорость не образцовая, но работа корректная."""

    def __init__(self, texts):
        self._by_host = {}      # host -> [(types, third)]
        self._generic = []      # (literal-chunk | None, regex, types, third)
        self._imp_hosts = set()  # $important ||host^ — блокируют поверх исключений
        self._ex_host = set()
        self._ex_gen = []
        self._cos_dom = {}
        self._cos_gen = []
        for text in texts:
            for line in iter_effective_lines(text):
                if "##" in line or "#@#" in line:
                    c = parse_cosmetic_rule(line)
                    if c:
                        doms, sel = c
                        if doms:
                            for d in doms:
                                self._cos_dom.setdefault(d, []).append(sel)
                        else:
                            self._cos_gen.append(sel)
                    continue
                r = parse_network_rule(line)
                if not r:
                    continue
                if r["exception"]:
                    if r["hosts"]:
                        self._ex_host.update(r["hosts"])
                    elif r["pattern"] != ".*":
                        self._ex_gen.append(r["pattern"])
                    continue
                if r["important"] and r["hosts"]:
                    self._imp_hosts.update(r["hosts"])
                item = (r["types"], r["third"])
                if r["hosts"]:
                    for h in r["hosts"]:
                        self._by_host.setdefault(h, []).append(item)
                elif r["pattern"] != ".*":
                    try:
                        rx = re.compile(_pat_regex(r["pattern"]), re.I)
                    except re.error:
                        continue
                    chunk = self._literal_chunk(r["pattern"])
                    self._generic.append((chunk, rx, item))

    @staticmethod
    def _literal_chunk(pattern):
        """Самый длинный кусок без '*' и '^' — быстрый фильтр перед regex."""
        chunks = re.split(r"[*^]", pattern)
        chunks = [c for c in chunks if len(c) >= 5]
        return min(chunks, key=len)[:24] if chunks else None

    @staticmethod
    def _type_ok(types, rtype):
        return types is None or rtype in types

    @staticmethod
    def _is_third(url, source):
        strip = lambda h: re.sub(r"^www\.", "", h or "")  # noqa: E731
        return strip(_host_of(url)) != strip(_host_of(source))

    def _host_rules(self, host):
        """Правила всех суффиксов хоста: ads.cdn.ru -> cdn.ru, ru."""
        parts = host.split(".")
        for i in range(len(parts)):
            items = self._by_host.get(".".join(parts[i:]))
            if items:
                yield items

    def _blocked(self, url, rtype, is_third, host):
        for items in self._host_rules(host):
            for types, third in items:
                if self._type_ok(types, rtype) and (third is None or third is is_third):
                    return True
        low = url.lower()
        for chunk, rx, (types, third) in self._generic:
            if chunk and chunk not in low:
                continue
            m = rx.search(url)
            if m and self._type_ok(types, rtype) \
                    and (third is None or third is is_third):
                return True
        return False

    def _excepted(self, url, host):
        if host in self._ex_host:
            return True
        low = url.lower()
        return any(p in low for p in self._ex_gen)

    def check_network_urls(self, url, source, rtype):
        try:
            host = _host_of(url)
            if not host or rtype == "document":
                return _Match(False)
            is_third = self._is_third(url, source)
            blocked = self._blocked(url, rtype, is_third, host)
            if not blocked:
                return _Match(False)
            # $important: блокирует даже при совпадении исключения
            for h in self._imp_hosts:
                if host.endswith(h):
                    return _Match(True)
            if self._excepted(url, host):
                return _Match(False)
            return _Match(True)
        except Exception:
            return _Match(False)

    def hide_selectors(self, url):
        host = _host_of(url) or ""
        out = list(self._cos_gen)
        parts = host.split(".")
        for i in range(len(parts)):
            key = ".".join(parts[i:])
            out.extend(self._cos_dom.get(key, ()))
        return out


def _host_of(url):
    m = re.match(r"[a-z][a-z0-9+.-]*://([^/?#\\]+)", url or "", re.I)
    if not m:
        return ""
    h = m.group(1).split("@")[-1].split(":")[0].lower()
    return h[1:] if h.startswith("[") and h.endswith("]") else h


# --------------------------------------------- конвертер в WebKit JSON

def _pat_regex(pat):
    """uBO-паттерн -> JS-regex для url-filter WebKit."""
    p = pat
    if p.startswith("||"):
        p = p[2:]
    if p.startswith("^"):
        p = ".*" + p[1:]                  # «любой разделитель» в начале
    p = p.replace("*", "\x00")
    r = re.escape(p)
    r = r.replace("\x00", ".*").replace(r"\^", "([/:?=&%]|$)")
    return r or ".*"


def build_webkit_json(texts, max_block=60000, max_cos=30000):
    """Правила списков -> JSON для WebKitUserContentFilterStore.

    Порядок правил значим (последний совпавший побеждает): блокирующие,
    затем важные ($important), косметика, исключения последними."""
    blocks, important, cos, exceptions = [], [], [], []
    for text in texts:
        for line in iter_effective_lines(text):
            if "##" in line or "#@#" in line:
                c = parse_cosmetic_rule(line)
                if not c:
                    continue
                doms, sel = c
                trig = {"url-filter": ".*"}
                if doms:
                    trig["if-domain"] = ["*" + d for d in doms]
                cos.append({"trigger": trig,
                            "action": {"type": "css-display-none",
                                       "selector": sel}})
                continue
            r = parse_network_rule(line)
            if not r:
                continue
            trig = {}
            if r["hosts"]:
                trig["if-domain"] = ["*" + h for h in r["hosts"]]
            if r["types"]:
                wt = sorted(_WEBKIT_TYPE[t] for t in r["types"]
                            if t in _WEBKIT_TYPE)
                if wt:
                    trig["resource-type"] = wt
            if r["third"] is not None:
                trig["load-type"] = ["third-party" if r["third"] else "first-party"]
            if r["exception"]:
                exceptions.append({"trigger": trig,
                                   "action": {"type": "ignore-previous-rules"}})
            elif r["important"]:
                important.append({"trigger": trig, "action": {"type": "block"}})
            else:
                pat_regex = _pat_regex(r["pattern"])
                if not r["hosts"]:
                    trig["url-filter"] = pat_regex
                else:
                    trig["url-filter"] = \
                        ".*" if r["pattern"] == ".*" else pat_regex
                blocks.append({"trigger": trig, "action": {"type": "block"}})
    # капы: доменно-якорные ценнее — при переполнении режем генерики
    anchored = [b for b in blocks if b["trigger"].get("if-domain")]
    generic = [b for b in blocks if not b["trigger"].get("if-domain")]
    blocks = (anchored + generic)[:max_block]
    cos = cos[:max_cos]
    rules = blocks + important + cos + exceptions
    return json.dumps(rules, ensure_ascii=False, separators=(",", ":"))


# ------------------------------------------------------- JS косметики (Win)

INJECTED_JS = """(function(){
try{
  if (window.__lredAB) { return; } window.__lredAB = 1;
  var style = null;
  function apply(css){
    if (!css && !style) { return; }
    if (!style) {
      style = document.createElement('style');
      style.setAttribute('id','lred-adblock');
      (document.head || document.documentElement).appendChild(style);
    }
    style.textContent = css || '';
  }
  function collect(){
    var cls=[], ids=[];
    try{
      var els=document.querySelectorAll('[class],[id]');
      var lim=Math.min(els.length, 20000);
      for (var i=0;i<lim;i++){
        var el=els[i];
        if (el.id) { ids.push(el.id); }
        if (el.classList && el.classList.length) {
          for (var j=0;j<el.classList.length;j++) { cls.push(el.classList[j]); }
        }
      }
    }catch(_){}
    return {cls:cls, ids:ids};
  }
  function ask(){
    try{
      var c=collect();
      window.chrome.webview.postMessage({cmd:'lred-cosmetic',
        url:String(location.href), classes:c.cls, ids:c.ids});
    }catch(_){}
  }
  try{
    window.chrome.webview.addEventListener('message', function(e){
      try{
        if (e.data && e.data.cmd === 'lred-cosmetic') { apply(e.data.css); }
      }catch(_){}
    });
  }catch(_){}
  ask();
  document.addEventListener('DOMContentLoaded', ask);
  setTimeout(ask, 1500);
}catch(_){}
})();"""


# ------------------------------------------------------------- оркестратор

class Adblock(object):
    """Общий фасад для обеих оболочек: списки, движок, косметика, обновление."""

    def __init__(self, data_dir, enabled=True):
        self.enabled = bool(enabled)
        self.on_ready = None            # UI-колбэк «движок готов»
        self._lock = threading.Lock()
        self._engine = None             # rust Engine | PyEngine | None
        self._rules = 0
        self._lists = []
        self._ready = False
        self._cache_dir = Path(data_dir) / "filters"
        self._bundled = bundled_filters_dir()
        self._css_cache = {}

    # ------------------------------------------------------------ запуск

    def start(self):
        """Фоновая сборка движка: обновить устаревшие списки, собрать."""
        threading.Thread(target=self._bootstrap, daemon=True).start()

    def _bootstrap(self):
        try:
            self.refresh(force=False)
        except Exception:
            pass
        try:
            self.rebuild()
        except Exception:
            pass

    def _resolve(self, name):
        """Свежий кеш в данных приоритетнее вшитой базы."""
        cached = self._cache_dir / name
        if cached.is_file() and cached.stat().st_size > 0:
            return cached
        seed = self._bundled / name
        if seed.is_file() and seed.stat().st_size > 0:
            return seed
        return None

    def rebuild(self):
        """(Пере)собрать движок из списков. Вызывается в фоне и после
        обновления базы из меню."""
        texts, total, lists = [], 0, []
        for name, title, _url in FILTER_LISTS:
            p = self._resolve(name)
            if p is None:
                continue
            try:
                t = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            texts.append(t)
            total += t.count("\n") + 1
            lists.append(title)
        with self._lock:
            if _RUST_OK and texts:
                fs = FilterSet()
                for t in texts:
                    try:
                        fs.add_filter_list(t)
                    except Exception:
                        pass
                try:
                    self._engine = Engine(fs)
                except Exception:
                    self._engine = None
            else:
                self._engine = PyEngine(texts) if texts else None
            self._rules = total
            self._lists = lists
            self._ready = bool(self._engine)
            self._css_cache.clear()
        if self.on_ready is not None:
            try:
                self.on_ready()
            except Exception:
                pass

    # ------------------------------------------------------------ проверка

    @property
    def ready(self):
        return self._ready

    def check(self, url, source, rtype):
        """True = блокировать, False = пропускать, None = движок не готов."""
        if not self.enabled:
            return False
        if rtype in ("document", "main_frame"):
            return False
        with self._lock:
            eng = self._engine
        if eng is None:
            return None
        try:
            return bool(eng.check_network_urls(url, source or "", rtype).matched)
        except Exception:
            return None

    def hide_selectors(self, url, classes=None, ids=None):
        """Селекторы косметики для URL страницы.

        Доменные правила кешируются по хосту; generic (##.класс) движок
        Brave выдаёт по классам/ID самой страницы (classes/ids собирает
        инъекция) — эта часть вычисляется на каждый запрос (быстро)."""
        if not self.enabled:
            return []
        with self._lock:
            eng = self._engine
        if eng is None:
            return []
        host = _host_of(url)
        if not host:
            return []
        if _RUST_OK:
            base = self._css_cache.get(host)
            if base is None:
                try:
                    res = eng.url_cosmetic_resources(url)
                    base = [str(s) for s in (res.hide_selectors or [])]
                    for sel, props in (res.style_selectors or {}).items():
                        base.append("{}{{{}}}".format(
                            sel, ";".join(str(p) for p in props)))
                except Exception:
                    base = []
                if len(self._css_cache) > 400:      # простой LRU
                    self._css_cache.clear()
                self._css_cache[host] = base
            sels = list(base)
            if classes or ids:
                try:
                    got = eng.hidden_class_id_selectors(
                        [str(c) for c in (classes or ())],
                        [str(i) for i in (ids or ())], set())
                    sels.extend(str(s) for s in got)
                except Exception:
                    pass
            return sels
        return list(eng.hide_selectors(url))

    def css_for(self, url, classes=None, ids=None):
        sels = self.hide_selectors(url, classes=classes, ids=ids)
        if not sels:
            return ""
        return "".join(s + "{display:none!important}" for s in sels[:8000])

    # ------------------------------------------------------------ обновление

    def refresh(self, force=False):
        """Скачать устаревшие (или все при force) списки в каталог данных."""
        import urllib.request
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for name, _title, url in FILTER_LISTS:
            dest = self._cache_dir / name
            need = force or not dest.is_file() or dest.stat().st_size == 0 \
                or now - dest.stat().st_mtime > REFRESH_DAYS * 86400
            if not need:
                continue
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "LRed-Browser/1.2"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                if len(data) < 1024:
                    raise IOError(f"короткий ответ: {len(data)} байт")
                dest.write_bytes(data)
            except Exception as e:
                print(f"[adblock] {name}: не обновлено ({e})", file=sys.stderr)

    # ------------------------------------------------------------ статус

    def info(self):
        """Строка для тултипа/статуса."""
        if not self.enabled:
            return "Блокировщик отключён"
        if not self._ready:
            return "Блокировщик: загрузка базы…"
        return "Блокировщик (uBlock-списки): {} — {:,} правил".format(
            ", ".join(self._lists) or "нет файлов", self._rules)


def webkit_json_for(ab, caps=(60000, 30000)):
    """JSON контент-фильтра WebKit из текущей базы (для Linux-оболочки)."""
    texts = []
    for name, _title, _url in FILTER_LISTS:
        p = ab._resolve(name)
        if p is not None:
            try:
                texts.append(p.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                pass
    return build_webkit_json(texts, max_block=caps[0], max_cos=caps[1])
