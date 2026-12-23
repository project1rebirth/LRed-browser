# -*- coding: utf-8 -*-
"""LRed Browser — оболочка Windows: WinForms + WebView2 (Chromium evergreen).

WebView2 — системный движок от Microsoft: ставится/обновляется через
Windows Update, поэтому JS-движок всегда свежий и сайты НЕ ломаются от
устаревшего рантайма между релизами браузера (главная болезнь браузеров
со вшитым Chromium). Хост тонкий: никакого своего движка.

DLL движка лежат в libs/ (MIT, Microsoft.Web.WebView2 SDK) — репозиторий
самодостаточен, NuGet на машине пользователя не нужен.

Потоковая модель: WinForms требует STA-поток, а главный поток Python — MTA.
Поэтому run() поднимает отдельный STA-поток, и ВЕСЬ UI (включая таймеры)
создаётся уже в нём; главный поток ждёт Join и возвращает код выхода.

Возможности и горячие клавиши — зеркально Linux-оболочке: вкладки
(Ctrl+T/W/Tab, средний клик по корешку = закрыть, Ctrl+Shift+T — вернуть
закрытую, Ctrl+1..9 — по номеру, F11 — полный экран), омнибокс (Ctrl+L,
подсказки: закладки + история + поиск), Alt+←/→, F5, Esc, Ctrl+D закладка,
Ctrl+±/0 зум (Ctrl+колесо обрабатывает сам WebView2), загрузки — штатная
панель WebView2, сессия (ленивое восстановление + автосохранение каждые
30с)/история/закладки — общее ядро lred_browser (портативно, data/ рядом
с приложением).

--smoke для CI: грузим URL, сверяем заголовок с маркером, exit 0/1/2.
"""
import json
import os
import sys
import threading
from datetime import datetime

# --- .NET: DLL из libs/ (SDK WebView2 + нативный загрузчик) ---
# В замороженном exe (PyInstaller) бандл-корень лежит в sys._MEIPASS,
# рядом с ним же — libs/ и assets/ из datas спеки packaging/lred_browser.spec.
_HERE = os.path.dirname(os.path.abspath(__file__))
_BUNDLE = getattr(sys, "_MEIPASS", None) or os.path.dirname(_HERE)
_LIBS = os.path.join(_BUNDLE, "libs")
_ASSETS = os.path.join(_BUNDLE, "assets")
if os.path.isdir(_LIBS):
    if _LIBS not in sys.path:
        sys.path.append(_LIBS)              # управляемые DLL обёрток
    # нативный WebView2Loader.dll ищется загрузчиком Windows в PATH —
    # добавляем libs/ ДО первого обращения к движку
    if _LIBS not in os.environ.get("PATH", ""):
        os.environ["PATH"] = _LIBS + os.pathsep + os.environ.get("PATH", "")
    try:
        os.add_dll_directory(_LIBS)         # Python 3.8+: надёжнее PATH
    except (AttributeError, OSError):
        pass

try:
    import clr
except ImportError as e:
    raise SystemExit(
        "LRed Browser (Windows) требует pythonnet: pip install pythonnet\n"
        f"подробности: {e}"
    )

clr.AddReference("System")
clr.AddReference("System.Windows.Forms")
clr.AddReference("System.Drawing")
try:
    clr.AddReference("Microsoft.Web.WebView2.Core")
    clr.AddReference("Microsoft.Web.WebView2.WinForms")
except Exception as e:
    raise SystemExit(
        f"DLL WebView2 не найдены в {_LIBS}: {e}\n"
        "Они лежат в репозитории (libs/) — запустите из корня проекта."
    )

import System.Drawing                                   # noqa: E402
import System.Threading                                 # noqa: E402
import System.Windows.Forms as WF                       # noqa: E402
from System import Uri                                  # noqa: E402
from System.Drawing import Icon, Point, Size            # noqa: E402
from System.IO import MemoryStream                       # noqa: E402
from Microsoft.Web.WebView2.WinForms import WebView2    # noqa: E402
from Microsoft.Web.WebView2.Core import (                # noqa: E402
    CoreWebView2Environment, CoreWebView2WebResourceContext)

from . import adblock as adblock_mod                    # noqa: E402
from . import bookmarks as bookmarks_mod                # noqa: E402
from . import history as history_mod                    # noqa: E402
from . import omnibox as omnibox_mod                    # noqa: E402
from . import paths                                      # noqa: E402
from . import session as session_mod                    # noqa: E402
from . import settings as settings_mod                  # noqa: E402

ZOOM_STEP = 0.1
ZOOM_MIN, ZOOM_MAX = 0.3, 3.0

# Per-Monitor DPI: без этого на масштабах 125–200% exe выглядит мыльным,
# а клиенты-координаты не совпадают с физическими пикселями. Вызов ДО
# создания любых окон/контролов.
if sys.platform == "win32":
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

# тип ресурса CoreWebView2 -> имя движка блокировщика (безопасно: сбор
# getattr-ом не падает на отсутствии члена в старых SDK)
_RTYPE = {}
for _k, _v in (("Script", "script"), ("StyleSheet", "stylesheet"),
               ("Image", "image"), ("Media", "media"), ("Font", "font"),
               ("Xhr", "xmlhttprequest"), ("Fetch", "xmlhttprequest"),
               ("Other", "other"), ("WebResource", "other"),
               ("Document", "document")):
    try:
        _RTYPE[getattr(CoreWebView2WebResourceContext, _k)] = _v
    except AttributeError:
        pass

# Ctrl+1..9 → вкладка по номеру (9 — последняя, как в больших браузерах)
_DIGITS = {getattr(WF.Keys, f"D{i}"): i for i in range(1, 10)}


def _app_icon():
    """Иконка окна/таскбара: assets/icon.ico из бандла (или из корня репо).
    None — файл не найден: остаётся системная иконка формы, не падаем."""
    path = os.path.join(_ASSETS, "icon.ico")
    if not os.path.isfile(path):
        return None
    try:
        return Icon(path)
    except Exception:
        return None


def _start_url(settings):
    """URL стартовой страницы: about:start -> локальный start.html из пакета
    (открывается мгновенно и без сети); пусто -> то же; иначе как задано
    в настройках (может быть http(s)/file/about:blank)."""
    hp = str(settings.get("homepage") or "").strip()
    if hp in ("", "about:start"):
        return paths.start_page_uri() or "about:blank"
    return hp


class WindowsBrowser:
    """Конструктор лёгкий (только параметры): весь WinForms-UI строится
    в run() на STA-потоке — см. docstring модуля."""

    def __init__(self, urls=None, smoke=None, screenshot=None):
        self._urls = urls
        self._smoke = smoke or (None, None)
        self._exit_code = 0
        # объекты UI (создаются в _build):
        self.form = None
        self.tabs = None
        self.omnibox = None
        self.bm_bar = self.bm_flow = None
        self.lbl_ab = None
        self.btn_back = self.btn_fwd = self.btn_reload = None
        self.btn_home = self.btn_star = self.btn_tab = self.btn_ab = None
        self._ab_menu = None
        self._adblock = None
        self._ab_blocked = 0
        self._chrome_sig = None        # кеш для early-out в _sync_chrome
        self._moving = False           # идёт перетаскивание/ресайз окна
        self._runtime_logged = False
        self.timer = None
        self._bookmarks = None
        self._history = None
        self._settings = None
        self._tt = None
        self._smoke_wv = None
        self._smoke_done = False
        # UI-состояние (наполняется в _build):
        self.closed = None
        self._deferred = {}           # TabPage → URL отложенной загрузки
        self._fullscreen = False
        self._history_dirty = False
        self._suggest_rows = []
        self._suggest_click = False
        self._autosave_timer = None

    # ================================================================ запуск

    def run(self):
        """STA-поток с UI; возврат кода выхода для --smoke."""
        t = System.Threading.Thread(
            System.Threading.ThreadStart(self._sta_main))
        t.SetApartmentState(System.Threading.ApartmentState.STA)
        t.Start()
        t.Join()
        return self._exit_code

    def _sta_main(self):
        try:
            WF.Application.EnableVisualStyles()
            self._build()
            WF.Application.Run(self.form)
        except Exception as e:
            print(f"[fatal] {e}", file=sys.stderr)
            self._exit_code = 3

    # ================================================================ сборка UI

    def _build(self):
        self._settings = settings_mod.load(paths.data_dir())
        self._bookmarks = bookmarks_mod.Bookmarks.load(paths.data_dir())
        self._history = history_mod.History.load(
            paths.data_dir(), self._settings["history_limit"])
        self.closed = session_mod.ClosedStack()

        self.form = WF.Form()
        self.form.Text = "LRed Browser"
        _ico = _app_icon()
        if _ico is not None:
            self.form.Icon = _ico
        self.form.Size = Size(1180, 800)
        self.form.StartPosition = WF.FormStartPosition.CenterScreen
        self.form.AutoScaleMode = WF.AutoScaleMode.Font
        self.form.KeyPreview = True
        self.form.KeyDown += self._on_key
        # модальный цикл перетаскивания продолжает качать WM_TIMER — на
        # время драга останавливаем таймерный синк, иначе окно лагает
        self.form.ResizeBegin += lambda *a: self._set_moving(True)
        self.form.ResizeEnd += lambda *a: self._set_moving(False)
        self.form.FormClosed += self._on_form_closed

        # --- тулбар: TableLayoutPanel — растягивается при максимизации/
        # F11 (v1.1.x держал омнибокс на фиксированных 872px, и в полном
        # экране кнопки «замерзали» посреди окна) ---
        bar = WF.TableLayoutPanel()
        bar.Dock = WF.DockStyle.Top
        bar.Height = 44
        bar.Margin = WF.Padding(0)
        bar.ColumnCount = 8
        for _ in range(4):                          # ← → ⟳ ⌂
            bar.ColumnStyles.Add(WF.ColumnStyle(WF.SizeType.Absolute, 44))
        bar.ColumnStyles.Add(WF.ColumnStyle(WF.SizeType.Percent, 100))  # омнибокс
        for _ in range(3):                          # блокировщик ★ +
            bar.ColumnStyles.Add(WF.ColumnStyle(WF.SizeType.Absolute, 44))
        bar.RowStyles.Add(WF.ColumnStyle(WF.SizeType.Percent, 100))
        self.btn_back = self._btn(bar, "←", "Назад (Alt+←)", self._on_back)
        self.btn_fwd = self._btn(bar, "→", "Вперёд (Alt+→)", self._on_fwd)
        self.btn_reload = self._btn(bar, "⟳", "Обновить (F5)", self._on_reload)
        self.btn_home = self._btn(bar, "⌂", "Домашняя страница", self._on_home)
        self.omnibox = WF.TextBox()
        self.omnibox.Dock = WF.DockStyle.Fill
        self.omnibox.MinimumSize = Size(220, 0)
        self.omnibox.Margin = WF.Padding(6, 9, 6, 9)
        self.omnibox.KeyDown += self._on_omnibox_key
        self.omnibox.TextChanged += self._on_omnibox_text_changed
        self.omnibox.Leave += self._on_omnibox_leave
        bar.Controls.Add(self.omnibox, 4, 0)
        self.btn_ab = self._btn(bar, "AB", "Блокировщик: загрузка базы…",
                                self._toggle_adblock)
        self._ab_menu = WF.ContextMenuStrip()
        mi = self._ab_menu.Items.Add("Включить/Отключить блокировщик")
        mi.Click += self._toggle_adblock
        mi2 = self._ab_menu.Items.Add("Обновить списки фильтров")
        mi2.Click += self._on_refresh_filters
        self.btn_ab.MouseDown += self._on_ab_mousedown
        self.btn_star = self._btn(bar, "☆", "Закладка (Ctrl+D)", self._on_star)
        self.btn_tab = self._btn(bar, "+", "Новая вкладка (Ctrl+T)",
                                 lambda *a: self.add_tab(_start_url(self._settings)))

        # --- подсказки омнибокса (закладки/история/поиск) ---
        # ListBox поверх контента под строкой; фокус остаётся в TextBox,
        # выделение двигаем сами (Down/Up/Enter), клик — через MouseDown-флаг
        self.suggest = WF.ListBox()
        self.suggest.Visible = False
        self.suggest.TabStop = False
        self.suggest.BorderStyle = WF.BorderStyle.FixedSingle
        self.suggest.IntegralHeight = False
        self.suggest.ItemHeight = 22
        self.suggest.MouseDown += self._on_suggest_mousedown
        self.suggest.Click += self._on_suggest_click
        self.form.Controls.Add(self.suggest)

        # --- блокировщик: движок на списках uBlock Origin (в фоне) ---
        self._adblock = adblock_mod.Adblock(paths.data_dir(),
                                            self._settings["adblock"])
        self._adblock.on_ready = self._on_adblock_ready
        self._adblock.start()

        # --- панель закладок + счётчик блокировщика справа ---
        self.bm_bar = WF.TableLayoutPanel()
        self.bm_bar.Dock = WF.DockStyle.Top
        self.bm_bar.Height = 30
        self.bm_bar.Margin = WF.Padding(0)
        self.bm_bar.BackColor = System.Drawing.Color.FromArgb(245, 245, 245)
        self.bm_bar.ColumnCount = 2
        self.bm_bar.ColumnStyles.Add(WF.ColumnStyle(WF.SizeType.Percent, 100))
        self.bm_bar.ColumnStyles.Add(WF.ColumnStyle(WF.SizeType.AutoSize))
        self.bm_bar.RowStyles.Add(WF.ColumnStyle(WF.SizeType.Percent, 100))
        self.bm_flow = WF.FlowLayoutPanel()
        self.bm_flow.Dock = WF.DockStyle.Fill
        self.bm_flow.Margin = WF.Padding(0)
        self.bm_flow.BackColor = self.bm_bar.BackColor
        self.bm_bar.Controls.Add(self.bm_flow, 0, 0)
        self.lbl_ab = WF.Label()
        self.lbl_ab.Text = ""
        self.lbl_ab.Dock = WF.DockStyle.Fill
        self.lbl_ab.TextAlign = System.Drawing.ContentAlignment.MiddleRight
        self.lbl_ab.Margin = WF.Padding(0, 5, 10, 0)
        self.bm_bar.Controls.Add(self.lbl_ab, 1, 0)

        # --- вкладки (Dock=Fill добавляем ПЕРВЫМ — порядок z-order) ---
        self.tabs = WF.TabControl()
        self.tabs.Dock = WF.DockStyle.Fill
        self.tabs.Padding = WF.Padding(10)      # Padding-структура, не Point
        self.tabs.MouseClick += self._on_tabs_mouse
        self.tabs.SelectedIndexChanged += self._on_selected_changed

        self.form.Controls.Add(self.tabs)
        self.form.Controls.Add(self.bm_bar)
        self.form.Controls.Add(bar)

        # --- начальные вкладки ---
        smoke_url, smoke_marker = self._smoke
        if smoke_url:
            # smoke-режим (CI): одна вкладка с тестовым URL, без сети
            self.add_tab(smoke_url)
            self._smoke_wv = self._active_webview()
            watchdog = WF.Timer()
            watchdog.Interval = 60000        # первый старт движка небыстрый
            watchdog.Tick += self._on_smoke_timeout
            watchdog.Start()
            self._watchdog = watchdog
        elif self._urls:
            for u in self._urls:
                self.add_tab(u)
        elif self._settings["session_restore"]:
            sess = session_mod.Session.load(paths.data_dir())
            if not sess.empty:
                # ленивое восстановление: активная вкладка грузится сразу,
                # остальные — при первом показе (быстрый старт, меньше ОЗУ)
                active = min(sess.active, len(sess.tabs) - 1)
                for i, t in enumerate(sess.tabs):
                    self.add_tab(t.get("url"), defer=i != active,
                                 title=t.get("title") or None)
                self.tabs.SelectedIndex = active
            else:
                self.add_tab(_start_url(self._settings))
        else:
            self.add_tab(_start_url(self._settings))

        self._rebuild_bookmarks_bar()

        # таймер синка хрома
        self.timer = WF.Timer()
        self.timer.Interval = 700
        self.timer.Tick += lambda *a: self._sync_chrome()
        self.timer.Start()

        # автосохранение сессии/истории: краш или kill больше не
        # теряет открытые вкладки
        self._autosave_timer = WF.Timer()
        self._autosave_timer.Interval = 30000
        self._autosave_timer.Tick += self._on_autosave
        self._autosave_timer.Start()

        self._update_ab_ui()

    # ------------------------------------------------------------ UI-хелперы

    def _btn(self, parent, text, tooltip, cb):
        b = WF.Button()
        b.Text = text
        b.Dock = WF.DockStyle.Fill
        b.Margin = WF.Padding(2, 6, 2, 6)
        b.FlatStyle = WF.FlatStyle.Flat
        b.FlatAppearance.BorderSize = 0
        b.TabStop = False
        if tooltip:
            b.MouseHover += lambda *a: self._tooltip(b, tooltip)
        b.Click += cb
        parent.Controls.Add(b)
        return b

    def _tooltip(self, ctrl, text):
        try:
            if self._tt is None:
                self._tt = WF.ToolTip()
            self._tt.SetToolTip(ctrl, text)
        except Exception:
            pass

    # ------------------------------------------------------------ вкладки

    def add_tab(self, url=None, focus=True, defer=False, title=None):
        """Новая вкладка. defer=True: URL в page.Tag, загрузка при первом
        показе вкладки (ленивое восстановление сессии)."""
        page = WF.TabPage(title or "Новая вкладка")
        wv = WebView2()
        wv.Dock = WF.DockStyle.Fill
        page.Controls.Add(wv)
        self.tabs.TabPages.Add(page)
        self._wire(wv)
        if url and defer:
            page.Tag = str(url)
        elif url:
            try:
                wv.Source = Uri(url)
            except Exception as e:
                print(f"[tab] некорректный URL {url}: {e}", file=sys.stderr)
                self._log(f"tab bad url {url}: {e}")
        if focus:
            self.tabs.SelectedIndex = self.tabs.TabPages.Count - 1
        return wv

    def _wire(self, wv):
        wv.NavigationCompleted += self._on_nav_completed
        wv.CoreWebView2InitializationCompleted += self._on_core_ready

    def _wv_of(self, page):
        """WebView2 внутри TabPage (или None)."""
        if page is None:
            return None
        for ctrl in page.Controls:
            if isinstance(ctrl, WebView2):
                return ctrl
        return None

    def _active_webview(self):
        page = self.tabs.SelectedTab
        if page is None or page.Controls.Count == 0:
            return None
        return self._wv_of(page)

    def _on_selected_changed(self, *a):
        """Смена вкладки: отложенная — стартуем загрузку; потом синк хрома."""
        try:
            page = self.tabs.SelectedTab
            url = page.Tag if page is not None else None
            if url:
                page.Tag = None
                wv = self._wv_of(page)
                if wv:
                    wv.Source = Uri(str(url))
        except Exception as ex:
            print(f"[tab] отложенная загрузка: {ex}", file=sys.stderr)
        self._sync_chrome()

    def _close_tab(self, page):
        try:
            wv = self._wv_of(page)
            url = str(page.Tag or "") or (str(wv.Source) if wv else "")
            self.closed.push(url)
        except Exception:
            pass
        self.tabs.TabPages.Remove(page)
        if self.tabs.TabPages.Count == 0:
            self.add_tab(_start_url(self._settings))

    def _reopen_closed(self):
        """Ctrl+Shift+T: вернуть последнюю закрытую вкладку."""
        url = self.closed.pop()
        if url:
            self.add_tab(url)

    def _on_tabs_mouse(self, sender, e):
        """Средний клик по корешку = закрыть вкладку."""
        if e.Button != WF.MouseButtons.Middle:
            return
        for i in range(self.tabs.TabPages.Count):
            if self.tabs.GetTabRect(i).Contains(e.Location):
                self._close_tab(self.tabs.TabPages[i])
                return

    # ------------------------------------------------------------ события WebView2

    def _on_core_ready(self, sender, e):
        """Ядро готово: window.open → новая вкладка; WebMessage → smoke-вердикт.
        Не готово — сообщаем об этом явно (заголовок + лог), а не молча
        белый экран, как это было в v1.1.1."""
        try:
            if e.IsSuccess and sender.CoreWebView2 is not None:
                core = sender.CoreWebView2
                core.NewWindowRequested += self._on_new_window
                core.WebMessageReceived += self._on_web_message
                self._wire_adblock(core)
                if not self._runtime_logged:
                    self._runtime_logged = True
                    try:
                        v = CoreWebView2Environment.GetAvailableBrowserVersionString()
                        self._log(f"core ready: webview2 runtime {v}")
                    except Exception as ex:
                        self._log(f"core ready, RUNTIME VERSION UNKNOWN: {ex}")
            else:
                err = (getattr(e, "InitializationException", None)
                       or getattr(e, "ErrorCode", "?"))
                self._log(f"CORE FAILED: IsSuccess=False ({err})")
                page = self._page_of(sender)
                if page is not None:
                    page.Text = "⚠ движок не запустился"
                self.form.Text = "Движок WebView2 не запустился — log.txt в каталоге данных"
        except Exception as ex:
            print(f"[core] init: {ex}", file=sys.stderr)
            self._log(f"core init exception: {ex}")

    def _on_web_message(self, sender, args):
        """JS сам сообщил (window.chrome.webview.postMessage) — прямой
        признак живого JS-движка; для smoke это авторитетнее заголовка.
        Скрипт блокировщика просит у хоста селекторы косметики (v1.2)."""
        try:
            try:
                obj = json.loads(str(args.WebMessageAsJson))
                if isinstance(obj, dict) and obj.get("cmd") == "lred-cosmetic":
                    css = self._adblock.css_for(
                        str(obj.get("url") or ""),
                        classes=obj.get("classes") or [],
                        ids=obj.get("ids") or [],
                    ) if self._adblock else ""
                    sender.PostWebMessageAsJson(
                        json.dumps({"cmd": "lred-cosmetic", "css": css}))
                    return
            except Exception:
                pass
            try:
                msg = str(args.TryGetWebMessageAsString())
            except Exception:
                msg = str(args.WebMessageAsJson)
            print(f"[smoke] webmessage: {msg!r}", file=sys.stderr)
            if self._smoke[0] and self._smoke[1] in msg:
                self._smoke_done = True
                try:
                    self._smoke_timer.Stop()
                    self._watchdog.Stop()
                except Exception:
                    pass
                print(f"SMOKE OK: JS-сообщение = {msg!r}")
                self._exit_code = 0
                self.form.Close()
        except Exception as ex:
            print(f"[webmessage] {ex}", file=sys.stderr)

    def _on_new_window(self, sender, args):
        try:
            args.Handled = True
            self.add_tab(str(args.Uri))
        except Exception as ex:
            print(f"[new-window] {ex}", file=sys.stderr)

    # ------------------------------------------------------------ блокировщик

    def _wire_adblock(self, core):
        """Перехват запросов + скрипт косметики для новой вкладки.
        Включённость проверяется в обработчике (кнопка работает без
        пересоздания вкладок)."""
        try:
            core.AddWebResourceRequestedFilter(
                "*", CoreWebView2WebResourceContext.All)
            core.WebResourceRequested += self._on_web_resource
            core.AddScriptToExecuteOnDocumentCreatedAsync(
                adblock_mod.INJECTED_JS)
        except Exception as ex:
            self._log(f"adblock wire fail: {ex}")

    def _on_web_resource(self, sender, args):
        try:
            ctx = _RTYPE.get(args.ResourceContext, "other")
            if ctx == "document":
                return                       # основную навигацию не трогаем
            url = str(args.Request.Uri)
            if not url.lower().startswith(("http://", "https://")):
                return                       # file:/about:/data:/blob:/devtools
            verdict = self._adblock.check(url, str(sender.Source or ""), ctx)
            if verdict is not True:
                return
            args.Handled = True
            try:
                env = sender.Environment     # SDK >= 1.0.774
                args.Response = env.CreateWebResourceResponse(
                    MemoryStream(), 200, "OK", "")
            except Exception:
                pass                         # без Response запрос просто отменяется
            self._ab_blocked += 1
            if self.lbl_ab is not None:
                self.lbl_ab.Text = "заблокировано: {}".format(self._ab_blocked)
        except Exception:
            pass

    def _on_ab_mousedown(self, sender, e):
        try:
            if e.Button == WF.MouseButtons.Right:
                self._ab_menu.Show(self.btn_ab, 0, self.btn_ab.Height)
        except Exception:
            pass

    def _toggle_adblock(self, *a):
        if not self._adblock:
            return
        self._adblock.enabled = not self._adblock.enabled
        self._settings["adblock"] = self._adblock.enabled
        settings_mod.save(self._settings, paths.data_dir())
        self._update_ab_ui()

    def _on_refresh_filters(self, *a):
        if not self._adblock:
            return
        self._tooltip(self.btn_ab, "Обновление списков фильтров…")

        def _do():
            try:
                self._adblock.refresh(force=True)
                self._adblock.rebuild()
            except Exception:
                pass
        threading.Thread(target=_do, daemon=True).start()

    def _on_adblock_ready(self):
        """Колбэк из фонового потока сборки движка: UI трогаем только
        через BeginInvoke (STA-поток WinForms)."""
        try:
            self.form.BeginInvoke(WF.MethodInvoker(self._update_ab_ui))
        except Exception:
            pass

    def _update_ab_ui(self):
        try:
            if self._adblock:
                self._tooltip(self.btn_ab, self._adblock.info())
                if self.lbl_ab is not None:
                    self.lbl_ab.Text = "заблокировано: {}".format(self._ab_blocked) \
                        if self._adblock.enabled else ""
        except Exception:
            pass

    def _on_nav_completed(self, sender, e):
        page = self._page_of(sender)
        if page is not None:
            try:
                page.Text = sender.DocumentTitle or page.Text
            except Exception:
                pass
        try:
            if e.IsSuccess:
                if self._history.add(str(sender.Source), self._doc_title(sender)):
                    self._history_dirty = True
            else:
                err = getattr(e, "WebErrorStatus", "?")
                self._log(f"nav fail: {sender.Source} err={err}")
                if page is not None:
                    page.Text = "⚠ не открылось"
                try:
                    self.form.Text = f"Не открылось ({err}) — LRed Browser"
                except Exception:
                    pass
        except Exception:
            pass
        # smoke: страница догрузилась — сверяем заголовок с ретраями
        # (заголовок может дозреть позже завершения навигации)
        if self._smoke[0] and not self._smoke_done \
                and str(sender.Source).startswith(self._smoke[0]):
            self._smoke_done = True
            self._smoke_check_wv = sender
            self._smoke_tries = 0
            try:
                status = str(getattr(e, "WebErrorStatus", "?"))
                print(f"[smoke] nav done: source={sender.Source} "
                      f"IsSuccess={e.IsSuccess} err={status} "
                      f"title={self._doc_title(sender)!r} "
                      f"core={getattr(sender, 'CoreWebView2', None) is not None}",
                      file=sys.stderr)
            except Exception:
                pass
            t = WF.Timer()
            t.Interval = 1000
            t.Tick += self._on_smoke_check
            t.Start()
            self._smoke_timer = t

    def _page_of(self, wv):
        for page in self.tabs.TabPages:
            for ctrl in page.Controls:
                if ctrl is wv:
                    return page
        return None

    @staticmethod
    def _doc_title(wv):
        try:
            return str(wv.DocumentTitle or "")
        except Exception:
            return ""

    # ------------------------------------------------------------ навигация

    def _on_back(self, *a):
        wv = self._active_webview()
        if wv and wv.CanGoBack:
            wv.GoBack()

    def _on_fwd(self, *a):
        wv = self._active_webview()
        if wv and wv.CanGoForward:
            wv.GoForward()

    def _on_reload(self, *a):
        wv = self._active_webview()
        if wv:
            wv.Reload()

    def _on_home(self, *a):
        wv = self._active_webview()
        if wv:
            wv.Source = Uri(_start_url(self._settings))

    def _go(self, text):
        wv = self._active_webview()
        url = omnibox_mod.normalize(
            text, settings_mod.ENGINES[self._settings["search_engine"]])
        if wv and url:
            self._open_url(url, wv)

    def _open_url(self, url, wv):
        """Загрузить URL, закрыть подсказки, вернуть фокус странице."""
        try:
            self._hide_suggest()
            wv.Source = Uri(url)
            self.form.ActiveControl = wv
        except Exception as ex:
            print(f"[nav] {ex}", file=sys.stderr)

    # ------------------------------------------------------------ подсказки

    def _on_omnibox_text_changed(self, sender, *a):
        """Подсказки только при наборе руками: программная установка текста
        (_sync_chrome) идёт без фокуса в поле."""
        if self.form.ActiveControl is self.omnibox:
            self._update_suggestions()
        elif self.suggest.Visible:
            self._hide_suggest()

    def _update_suggestions(self):
        engine = self._settings["search_engine"]
        rows = omnibox_mod.suggest(
            self.omnibox.Text, self._history.items, list(self._bookmarks),
            settings_mod.ENGINES[engine], settings_mod.ENGINE_NAMES[engine])
        self._suggest_rows = rows
        self.suggest.BeginUpdate()
        try:
            self.suggest.Items.Clear()
            for r in rows:
                if r["kind"] == "search":
                    item = "Искать «{}» — {}".format(
                        r["title"], settings_mod.ENGINE_NAMES[engine])
                else:
                    item = "{}   ({})".format(r["title"], r["url"])
                self.suggest.Items.Add(item)
        finally:
            self.suggest.EndUpdate()
        if rows:
            self._place_suggest()
            self.suggest.SelectedIndex = 0
            self.suggest.Visible = True
            self.suggest.BringToFront()
        else:
            self._hide_suggest()

    def _place_suggest(self):
        """Позиционировать дропдаун под омнибоксом (в координатах формы)."""
        try:
            pt = self.omnibox.Parent.PointToScreen(
                Point(self.omnibox.Left, self.omnibox.Bottom))
            loc = self.form.PointToClient(pt)
            h = min(22 * max(1, len(self._suggest_rows)) + 4, 240)
            self.suggest.SetBounds(loc.X, loc.Y, self.omnibox.Width, h)
        except Exception:
            pass

    def _hide_suggest(self, *a):
        self.suggest.Visible = False
        self._suggest_click = False

    def _on_omnibox_leave(self, *a):
        """Фокус ушёл из строки: прячем, НО клик по подсказке должен успеть
        сработать — решение через очередь сообщений (MouseDownListBox
        обрабатывается раньше отложенного вызова)."""
        try:
            self.form.BeginInvoke(WF.MethodInvoker(self._maybe_hide_suggest))
        except Exception:
            self._hide_suggest()

    def _maybe_hide_suggest(self):
        if not self._suggest_click:
            self._hide_suggest()

    def _on_suggest_mousedown(self, *a):
        self._suggest_click = True

    def _on_suggest_click(self, *a):
        idx = self.suggest.SelectedIndex
        if 0 <= idx < len(self._suggest_rows):
            wv = self._active_webview()
            if wv:
                self._open_url(self._suggest_rows[idx]["url"], wv)
                return
        self._hide_suggest()

    def _on_omnibox_key(self, sender, e):
        if e.KeyCode == WF.Keys.Enter:
            if self.suggest.Visible and self.suggest.SelectedIndex >= 0:
                idx = self.suggest.SelectedIndex
                wv = self._active_webview()
                if wv:
                    self._open_url(self._suggest_rows[idx]["url"], wv)
            else:
                self._go(self.omnibox.Text)
            e.Handled = True
            e.SuppressKeyPress = True
        elif e.KeyCode in (WF.Keys.Down, WF.Keys.Up) \
                and self.suggest.Visible and self._suggest_rows:
            n = len(self._suggest_rows)
            idx = self.suggest.SelectedIndex + (1 if e.KeyCode == WF.Keys.Down else -1)
            if 0 <= idx < n:
                self.suggest.SelectedIndex = idx
            e.Handled = True
            e.SuppressKeyPress = True
        elif e.KeyCode == WF.Keys.Escape:
            if self.suggest.Visible:
                self._hide_suggest()     # первый Esc — закрыть подсказки
                e.Handled = True
                e.SuppressKeyPress = True
            else:
                wv = self._active_webview()
                if wv:
                    self.omnibox.Text = str(wv.Source)
                    self.form.ActiveControl = wv

    # ------------------------------------------------------------ закладки

    def _on_star(self, *a):
        wv = self._active_webview()
        if not wv:
            return
        url = str(wv.Source)
        if not url or url == "about:blank":
            return
        starred = self._bookmarks.toggle(url, self._doc_title(wv) or url)
        self._bookmarks.save(paths.data_dir())
        self.btn_star.Text = "★" if starred else "☆"
        self._rebuild_bookmarks_bar()

    def _rebuild_bookmarks_bar(self):
        self.bm_flow.Controls.Clear()
        if len(self._bookmarks) == 0:
            hint = WF.Label()
            hint.Text = "Закладок нет: Ctrl+D добавит текущую страницу"
            hint.AutoSize = True
            hint.Margin = WF.Padding(6, 7, 6, 0)
            hint.ForeColor = System.Drawing.Color.Gray
            self.bm_flow.Controls.Add(hint)
            return
        for bm in self._bookmarks:
            b = WF.Button()
            b.Text = (bm.get("title") or bm.get("url"))[:28]
            b.AutoSize = True
            b.FlatStyle = WF.FlatStyle.Flat
            b.FlatAppearance.BorderSize = 0
            b.Margin = WF.Padding(2, 2, 2, 2)
            url = bm.get("url")
            b.Click += lambda *a, u=url: self._go(u)
            self.bm_flow.Controls.Add(b)

    # ------------------------------------------------------------ клавиатура

    def _on_key(self, sender, e):
        k, ctrl, alt = e.KeyCode, e.Control, e.Alt
        if ctrl and e.Shift and k == WF.Keys.T:
            self._reopen_closed()
            e.Handled = True
        elif ctrl and k == WF.Keys.T:
            self.add_tab(_start_url(self._settings))
            e.Handled = True
        elif ctrl and k == WF.Keys.W:
            page = self.tabs.SelectedTab
            if page is not None:
                self._close_tab(page)
            e.Handled = True
        elif ctrl and k == WF.Keys.L:
            self.omnibox.Focus()
            self.omnibox.SelectAll()
            e.Handled = True
        elif ctrl and k == WF.Keys.D:
            self._on_star()
            e.Handled = True
        elif ctrl and k == WF.Keys.Tab:
            n = self.tabs.TabPages.Count
            if n:
                self.tabs.SelectedIndex = (self.tabs.SelectedIndex + 1) % n
            e.Handled = True
        elif ctrl and k in self._DIGITS:
            n = self.tabs.TabPages.Count
            if n:
                d = self._DIGITS[k]
                self.tabs.SelectedIndex = n - 1 if d == 9 else d - 1
            e.Handled = True
        elif ctrl and k in (WF.Keys.Oemplus, WF.Keys.Add):
            self._zoom(self._active_webview(), ZOOM_STEP)
            e.Handled = True
        elif ctrl and k in (WF.Keys.OemMinus, WF.Keys.Subtract):
            self._zoom(self._active_webview(), -ZOOM_STEP)
            e.Handled = True
        elif ctrl and k == WF.Keys.D0:
            wv = self._active_webview()
            if wv:
                wv.ZoomFactor = 1.0
            e.Handled = True
        elif alt and k == WF.Keys.Left:
            self._on_back()
            e.Handled = True
        elif alt and k == WF.Keys.Right:
            self._on_fwd()
            e.Handled = True
        elif k == WF.Keys.F5:
            self._on_reload()
            e.Handled = True
        elif k == WF.Keys.F11:
            self._toggle_fullscreen()
            e.Handled = True
        elif k == WF.Keys.Escape and self._fullscreen:
            self._toggle_fullscreen()      # Esc тоже выходит из полного экрана
            e.Handled = True
        elif k == WF.Keys.Escape:
            wv = self._active_webview()
            if wv:
                try:
                    wv.Stop()
                except Exception:
                    pass

    def _toggle_fullscreen(self):
        """F11/Esc: рамка+максимизация <-> безрамочный полный экран.
        Тулбар на TableLayoutPanel сам растягивается на любую ширину."""
        try:
            if self._fullscreen:
                self.form.FormBorderStyle = WF.FormBorderStyle.Sizable
                self.form.WindowState = WF.FormWindowState.Normal
            else:
                # FormBorderStyle.None: None — ключевое слово Python,
                # имя члена enum достаём getattr-ом
                self.form.FormBorderStyle = getattr(WF.FormBorderStyle, "None")
                self.form.WindowState = WF.FormWindowState.Maximized
            self._fullscreen = not self._fullscreen
        except Exception:
            pass

    def _zoom(self, wv, delta):
        if not wv:
            return
        try:
            z = max(ZOOM_MIN, min(ZOOM_MAX, float(wv.ZoomFactor) + delta))
            wv.ZoomFactor = z
        except Exception:
            pass

    # ------------------------------------------------------------ синк хрома

    def _sync_chrome(self):
        if self.form is None or self.tabs is None or self._moving:
            return
        wv = self._active_webview()
        if wv is None:
            return
        try:
            title = self._doc_title(wv)
            # early-out: таймер тикает каждые 700 мс и продолжает тикать в
            # модальном цикле перетаскивания; каждый пасс с записью в дюжину
            # контролов = перерисовки = лаги при перемещении окна. Ничего не
            # изменилось — выходим, не трогая ни один контрол.
            sig = (str(wv.Source), bool(wv.CanGoBack), bool(wv.CanGoForward),
                   title, self.form.ActiveControl is self.omnibox,
                   self._bookmarks.has(str(wv.Source)))
            if sig == self._chrome_sig:
                return
            self._chrome_sig = sig
            self.btn_back.Enabled = bool(wv.CanGoBack)
            self.btn_fwd.Enabled = bool(wv.CanGoForward)
            self.btn_star.Text = "★" if self._bookmarks.has(str(wv.Source)) else "☆"
            if self.form.ActiveControl is not self.omnibox:
                self.omnibox.Text = str(wv.Source)
            self.form.Text = f"{title or 'Загрузка…'} — LRed Browser"
            page = self.tabs.SelectedTab
            if page is not None and title:
                page.Text = title
        except Exception:
            pass    # до инициализации ядра часть свойств недоступна — ок

    def _set_moving(self, on):
        """Тянем окно за заголовок или ресайзим: модальный цикл продолжает
        качать WM_TIMER, и 700-мс синк, трогающий десяток контролов, делал
        перемещение окна рывками (v1.1.1). На время драга синк спим."""
        self._moving = bool(on)
        if self._moving:
            if self.suggest is not None and self.suggest.Visible:
                self.suggest.Hide()
        else:
            self._chrome_sig = None     # после драга — принудительный пасс
            self._sync_chrome()

    def _log(self, msg):
        """Лог в data/log.txt: у exe нет консоли — stderr никто не видит.
        Ошибки движка и навигации должны быть diagnosable без IDE."""
        try:
            p = paths.data_dir() / "log.txt"
            if p.exists() and p.stat().st_size > 1_000_000:
                p.replace(p.with_name("log.old.txt"))
            with open(p, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
        except Exception:
            pass

    # ------------------------------------------------------------ сессия

    def _collect_tabs(self):
        """Вкладки {url, title} для сессии (отложенные — с их URL)."""
        tabs = []
        for page in self.tabs.TabPages:
            wv = self._wv_of(page)
            url = str(page.Tag or "") or (str(wv.Source) if wv else "")
            tabs.append({"url": url, "title": page.Text or ""})
        return tabs, self.tabs.SelectedIndex

    def _save_session(self):
        tabs, active = self._collect_tabs()
        session_mod.Session().save(paths.data_dir(), tabs, active)

    def _on_autosave(self, *a):
        """Каждые 30с: сессия всегда + история, если было что добавить."""
        self._save_session()
        if self._history_dirty:
            self._history.save(paths.data_dir())
            self._history_dirty = False

    # ------------------------------------------------------------ выход

    def _on_form_closed(self, *a):
        try:
            self._save_session()
            self._history.save(paths.data_dir())
        except Exception as e:
            print(f"[exit] сессия не сохранена: {e}", file=sys.stderr)

    # ------------------------------------------------------------ smoke (CI)

    def _on_smoke_check(self, *a):
        self._smoke_tries += 1
        title = self._doc_title(self._smoke_check_wv)
        if self._smoke[1] in title:
            self._smoke_timer.Stop()
            self._watchdog.Stop()
            print(f"SMOKE OK: заголовок = {title!r}")
            self._exit_code = 0
            self.form.Close()
            return
        if self._smoke_tries < 10:
            return                      # заголовок ещё не дозрел — ждём дальше
        try:
            self._smoke_timer.Stop()
            self._watchdog.Stop()
        except Exception:
            pass
        print(f"SMOKE FAIL: заголовок {title!r} не содержит "
              f"{self._smoke[1]!r} (попыток: {self._smoke_tries})", file=sys.stderr)
        self._exit_code = 1
        self.form.Close()

    def _on_smoke_timeout(self, *a):
        if not self._smoke_done:
            print("SMOKE FAIL: таймаут 60с", file=sys.stderr)
            self._exit_code = 2
            self.form.Close()
        try:
            self._watchdog.Stop()
        except Exception:
            pass
