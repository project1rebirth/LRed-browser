"""Омнибокс: одна строка на всё — URL и поиск.

Правила честные и предсказуемые (это главная претензия к «умным» строкам):
1. Есть схема (https:, http:, file:, about:, data:) → грузим как есть.
2. «//site» → чиним до https://site.
3. Похоже на хост (нет пробелов, есть точка/localhost/IP, валидные символы,
   допускаются порт и путь) → https:// + как есть.
4. Всё остальное → поисковик.

Специально НЕ считается хостом: «3.14» (число с точкой — это поиск),
пробельные фразы, строки без точки (одно слово — почти всегда поиск).
IDN-домены (кремль.рф) — хост.
"""
import re
from urllib.parse import quote_plus

SCHEME_RE = re.compile(r"(?i)^(https?|about|file|data|blob|javascript|mailto):")
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$",
                     re.IGNORECASE)
LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$", re.IGNORECASE)
IPv4_RE = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")



def _host_part(s):
    """Хост из «site:port/path?query» (до первого / ? или #)."""
    for sep in ("/", "?", "#"):
        s = s.split(sep, 1)[0]
    return s


def looks_like_host(s):
    """Строка похожа на имя хоста (с портом/путём или без)."""
    if " " in s or "@" in s:
        return False
    host = _host_part(s)
    port = ""
    if ":" in host:                      # site:8080 — порт, а не схема
        host, port = host.rsplit(":", 1)
        if not (port.isdigit() and 0 < int(port) < 65536):
            return False
    if not host:
        return False
    if host == "localhost":
        return True
    m = IPv4_RE.match(host)
    if m:
        # «3.14» и «1.2.3» — это поиск; полноценный IPv4 — хост
        return all(int(g) <= 255 for g in m.groups())
    if not HOST_RE.match(host):
        # IDN: не-ASCII домены валидируем посимвольно после idna-кодирования
        try:
            enc = host.encode("idna").decode("ascii")
            return bool(HOST_RE.match(enc))
        except Exception:
            return False
    # «3.14», «1.2.3» — числовые «домены»: хостом считается только полный IPv4
    labels = host.split(".")
    if labels and all(l.isdigit() for l in labels) and len(labels) != 4:
        return False
    # контрол-символы в строке — не адрес (пробелы уже отсеяны выше);
    # кириллица/IDN в query и пути браузеры пропускают как есть
    if any(ord(c) < 32 for c in s):
        return False
    return True


def normalize(text, engine_url_tpl):
    """Строка из омнибокса → URL для загрузки. Никогда не бросает.

    engine_url_tpl: шаблон поисковика с {q} (см. settings.ENGINES)."""
    s = str(text or "").strip()
    if not s:
        return None
    if SCHEME_RE.match(s):
        return s
    if s.startswith("//"):
        return "https:" + s
    if looks_like_host(s):
        return "https://" + s
    return engine_url_tpl.format(q=quote_plus(s))


# ------------------------------------------------------------ подсказки

def _match_score(low, url, title):
    """Оценка совпадения запроса (casefolded) с URL/заголовком. 0 = нет."""
    url_l = str(url or "").casefold()
    title_l = str(title or "").casefold()
    if url_l.startswith(low) or title_l.startswith(low):
        return 100                    # префикс — самое вероятное намерение
    if low in url_l:
        return 80
    if low in title_l:
        return 60
    # «котики вк» → оба слова встречаются в url или заголовке (мешок слов)
    words = [w for w in low.split() if w]
    if len(words) > 1 and all(w in url_l + " " + title_l for w in words):
        return 40
    return 0


def suggest(text, history, bookmarks, engine_url_tpl, engine_name, max_rows=8):
    """Подсказки омнибокса: закладки + история + строка поиска.

    Правила честные, как и в normalize:
    - пустой текст или текст со схемой (уже URL) → ничего, не мешаем;
    - закладка всегда весит чуть больше истории с тем же совпадением;
    - свежая история выше старой (позиция в списке);
    - дубликат по URL один (закладка вытесняет историю);
    - последняя строка — всегда поиск (даже если совпадений нет);
    возвращает list[dict] {"kind": "bookmark"|"history"|"search", "title", "url"}
    без UI-контекста — отрисовка на стороне оболочки."""
    s = str(text or "").strip()
    if not s or SCHEME_RE.match(s):
        return []
    max_rows = max(2, int(max_rows))
    best = {}                             # url → (score, kind, title)
    for b in bookmarks or []:
        url = str(b.get("url") or "")
        if not url:
            continue
        score = _match_score(s.casefold(), url, b.get("title"))
        if score:
            cand = (score + 2, "bookmark", str(b.get("title") or url))
            prev = best.get(url)
            if prev is None or prev[0] < cand[0]:
                best[url] = cand
    for i, h in enumerate(history or []):
        url = str(h.get("url") or "")
        if not url:
            continue
        score = _match_score(s.casefold(), url, h.get("title"))
        if score:
            cand = (score - i * 0.5, "history", str(h.get("title") or url))
            prev = best.get(url)
            if prev is None or (prev[1] != "bookmark" and prev[0] < cand[0]):
                best[url] = cand
    ranked = sorted(best.items(), key=lambda kv: kv[1][0], reverse=True)
    rows = [{"kind": k, "title": t, "url": u}
            for u, (sc, k, t) in ranked[:max_rows - 1]]
    rows.append({"kind": "search", "title": s,
                 "url": engine_url_tpl.format(q=quote_plus(s))})
    return rows
