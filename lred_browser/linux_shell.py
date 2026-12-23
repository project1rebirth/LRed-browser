# -*- coding: utf-8 -*-
"""LRed Browser — оболочка Linux: GTK3 + WebKit2GTK.

Почему системный движок, а не вшитый:
  WebKit2GTK ставится и ОБНОВЛЯЕТСЯ вместе с ОС — JS-движок всегда свежий,
  сайты не ломаются от устаревшего рантайма между релизами браузера.
  Хост при этом тонкий: никакого вшитого Chromium, память экономится.

Возможности v1: вкладки (создание/закрытие/перетаскивание, Ctrl+T/W/Tab,
Ctrl+Shift+T — вернуть закрытую, Ctrl+1..9 — по номеру, F11 — полный
экран), омнибокс (URL/поиск, прогресс загрузки в поле, Ctrl+L, подсказки:
закладки + история + поиск), назад/вперёд/обновить/домой (Alt+←/→, F5,
Esc), закладки (Ctrl+D — звезда, панель с правым кликом), локальная
история с лимитом, восстановление сессии (ленивое: активная вкладка
грузится сразу, остальные — при первом показе) с автосохранением каждые
30с, загрузки в ~/Downloads, зум (Ctrl+±/0, Ctrl+колесо), статус-бар со
ссылкой под курсором.

Режим --smoke (CI): загрузить URL, дождаться окончания, сверить заголовок
с маркером, выйти 0/1; таймаут 30с → 2. Одной командой проверяются и GTK,
и WebKit, и JavaScript.
"""
import os
import sys
import threading

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
try:
    gi.require_version("WebKit2", "4.1")      # soup3 — современный Debian/Ubuntu
except ValueError:
    gi.require_version("WebKit2", "4.0")      # старые дистрибутивы

from gi.repository import Gdk, GLib, Gtk, Pango, WebKit2  # noqa: E402

from . import adblock as adblock_mod          # noqa: E402
from . import bookmarks as bookmarks_mod          # noqa: E402
from . import history as history_mod              # noqa: E402
from . import omnibox as omnibox_mod              # noqa: E402
from . import paths                                # noqa: E402
from . import session as session_mod               # noqa: E402
from . import settings as settings_mod             # noqa: E402

ZOOM_STEP = 0.1
ZOOM_MIN, ZOOM_MAX = 0.3, 3.0

# Ctrl+1..9 → вкладка по номеру (9 — последняя, как в больших браузерах)
_DIGITS = {k: i + 1 for i, k in enumerate(
    (Gdk.KEY_1, Gdk.KEY_2, Gdk.KEY_3, Gdk.KEY_4, Gdk.KEY_5,
     Gdk.KEY_6, Gdk.KEY_7, Gdk.KEY_8, Gdk.KEY_9))}
_DIGITS.update({k: i + 1 for i, k in enumerate(
    (Gdk.KEY_KP_1, Gdk.KEY_KP_2, Gdk.KEY_KP_3, Gdk.KEY_KP_4, Gdk.KEY_KP_5,
     Gdk.KEY_KP_6, Gdk.KEY_KP_7, Gdk.KEY_KP_8, Gdk.KEY_KP_9))})


def _start_url(settings):
    """about:start -> локальная стартовая страница start.html из пакета
    (paths.start_page_uri); пусто -> то же; иначе как задано в настройках."""
    hp = str(settings.get("homepage") or "").strip()
    if hp in ("", "about:start"):
        return paths.start_page_uri() or "about:blank"
    return hp


def _wp(wv, name):
    """Свойство WebKit-объекта независимо от версии GIR: в webkit2gtk 2.46+
    deprecated get_*-аксессоры выпилены из интроспекции ('WebView' object has
    no attribute 'get_is_loading'), свойства же (wv.props.*) работают и на
    новых, и на старых версиях. Порядок: метод -> свойство."""
    m = getattr(wv, "get_" + name, None)
    if m is not None:
        try:
            return m()
        except Exception:
            pass
    return getattr(wv.props, name)


class LinuxBrowser:
    """Окно браузера: тулбар + панель закладок + Notebook вкладок + статус."""

    def __init__(self, urls=None, smoke=None, screenshot=None):
        self.settings = settings_mod.load(paths.data_dir())
        self.bookmarks = bookmarks_mod.Bookmarks.load(paths.data_dir())
        self.history = history_mod.History.load(paths.data_dir(),
                                                self.settings["history_limit"])
        self.smoke_url, self.smoke_marker = smoke or (None, None)
        self.screenshot_path = screenshot
        self._omnibox_focused = False
        self.closed = session_mod.ClosedStack()   # Ctrl+Shift+T
        self._deferred = {}        # WebView → {"url","title"} отложенных
        self._fullscreen = False
        self._history_dirty = False
        self._suggest_rows = []
        # блокировщик на списках uBlock Origin: движок собирается в фоне,
        # после готовности правила конвертируются в контент-фильтр WebKit
        self._ab_filter = None
        self._adblock = adblock_mod.Adblock(paths.data_dir(),
                                            self.settings["adblock"])
        self._adblock.on_ready = self._on_adblock_ready
        self._adblock.start()

        self.win = Gtk.Window(title="LRed Browser")
        try:  # иконка окна: assets/icon.png в корне бандла/репо; нет файла — не падаем
            _assets = os.path.join(
                getattr(sys, "_MEIPASS", None)
                or os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "assets", "icon.png")
            if os.path.isfile(_assets):
                Gtk.Window.set_default_icon_from_file(_assets)
        except Exception:
            pass
        self.win.set_default_size(1150, 760)
        self.win.connect("delete-event", self._on_delete)
        self.win.connect("destroy", Gtk.main_quit)
        self.win.connect("key-press-event", self._on_key)
        self.win.connect("window-state-event", self._on_state)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # --- тулбар ---
        bar = Gtk.Box(spacing=3)
        bar.set_border_width(3)
        self.btn_back = self._btn("←", "Назад (Alt+←)", self._on_back)
        self.btn_fwd = self._btn("→", "Вперёд (Alt+→)", self._on_fwd)
        self.btn_reload = self._btn("⟳", "Обновить (F5)", self._on_reload)
        self.btn_home = self._btn("⌂", "Домашняя страница", self._on_home)
        self.btn_ab = self._btn("AB", "Блокировщик: загрузка базы…",
                                self._on_ab_toggle)
        self.btn_ab.connect("button-press-event", self._on_ab_menu)
        self.btn_star = self._btn("☆", "Закладка (Ctrl+D)", self._on_star)
        btn_tab = self._btn("+", "Новая вкладка (Ctrl+T)",
                            lambda *a: self.add_tab(_start_url(self.settings)))
        self.omnibox = Gtk.Entry()
        self.omnibox.set_placeholder_text("Адрес или поиск…")
        self.omnibox.set_hexpand(True)
        self.omnibox.connect("activate", self._on_omnibox_activate)
        self.omnibox.connect("focus-in-event", self._on_omnibox_focus_in)
        self.omnibox.connect("focus-out-event", self._on_omnibox_focus_out)
        self.omnibox.connect("key-press-event", self._on_omnibox_key)
        self.omnibox.connect("changed", self._on_omnibox_changed)
        for w in (self.btn_back, self.btn_fwd, self.btn_reload, self.btn_home,
                  self.omnibox, self.btn_ab, self.btn_star, btn_tab):
            bar.pack_start(w, False, False, 0)
        vbox.pack_start(bar, False, False, 0)

        # --- подсказки омнибокса (закладки/история/поиск) ---
        self.suggest_pop = Gtk.Popover()
        self.suggest_pop.set_relative_to(self.omnibox)
        self.suggest_pop.set_position(Gtk.PositionType.BOTTOM)
        self.suggest_pop.set_modal(False)
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        try:
            sc.set_max_content_height(300)
            sc.set_propagate_natural_height(True)
        except Exception:
            pass
        sc.set_min_content_width(560)
        self.suggest_list = Gtk.ListBox()
        self.suggest_list.set_activate_on_single_click(True)
        self.suggest_list.connect("row-activated", self._on_suggest_activated)
        sc.add(self.suggest_list)
        self.suggest_pop.add(sc)

        # --- панель закладок ---
        self.bm_bar = Gtk.Box(spacing=2)
        self.bm_bar.set_border_width(2)
        vbox.pack_start(self.bm_bar, False, False, 0)
        self._rebuild_bookmarks_bar()

        # --- вкладки ---
        self.notebook = Gtk.Notebook()
        self.notebook.set_scrollable(True)
        self.notebook.connect("switch-page", self._on_switch_page)
        self.notebook.connect("button-press-event", self._on_notebook_button)
        vbox.pack_start(self.notebook, True, True, 0)

        # --- статус-бар ---
        status = Gtk.Box(spacing=8)
        status.set_border_width(1)
        self.st_link = Gtk.Label(label="")
        self.st_link.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.st_link.set_halign(Gtk.Align.START)
        self.st_link.set_xalign(0.0)
        self.st_link.set_hexpand(True)
        self.st_dl = Gtk.Label(label="")
        self.st_dl.set_halign(Gtk.Align.END)
        status.pack_start(self.st_link, True, True, 0)
        status.pack_start(self.st_dl, False, False, 0)
        vbox.pack_start(status, False, False, 0)

        self.win.add(vbox)

        # загрузки: системный WebContext
        try:
            WebKit2.WebContext.get_default().connect("download-started",
                                                     self._on_download_started)
        except Exception as e:
            print(f"[downloads] недоступно: {e}", file=sys.stderr)

        # --- начальные вкладки ---
        opened = False
        if self.smoke_url:
            # smoke-режим (CI): одна вкладка с тестовым URL, без сети
            self.add_tab(self.smoke_url)
            GLib.timeout_add_seconds(30, self._smoke_fail, "таймаут 30с")
        elif urls:                               # явные адреса из командной строки
            for u in urls:
                self.add_tab(u)
        elif self.settings["session_restore"]:
            sess = session_mod.Session.load(paths.data_dir())
            if not sess.empty:
                # ленивое восстановление: активная вкладка грузится сразу,
                # остальные — при первом показе (быстрый старт, меньше ОЗУ)
                active = min(sess.active, len(sess.tabs) - 1)
                for i, t in enumerate(sess.tabs):
                    self.add_tab(t.get("url"), defer=i != active,
                                 title=t.get("title") or None)
                self.notebook.set_current_page(active)
                opened = True
        if not opened and not self.smoke_url:
            self.add_tab(_start_url(self.settings))

        # автосохранение сессии/истории: краш или kill больше не
        # теряет открытые вкладки
        GLib.timeout_add_seconds(30, self._autosave)

    # ------------------------------------------------------------ UI-хелперы

    @staticmethod
    def _btn(label, tooltip, cb):
        b = Gtk.Button(label=label)
        b.set_tooltip_text(tooltip)
        b.set_relief(Gtk.ReliefStyle.NONE)
        b.connect("clicked", cb)
        return b

    # ------------------------------------------------------------ вкладки

    def add_tab(self, url=None, webview=None, focus=True, defer=False, title=None):
        """Новая вкладка: WebKit2.WebView + корешок с крестиком.

        defer=True: URL запомнен, но загрузка отложена до первого показа
        вкладки; корешок сразу носит сохранённый заголовок."""
        wv = webview or self._make_webview()
        self._wire(wv)
        if url and defer:
            self._deferred[wv] = {"url": url, "title": str(title or "")}
        elif url:
            wv.load_uri(url)
        self.notebook.append_page(wv, self._tab_label(title or "Новая вкладка", wv))
        self.notebook.set_tab_reorderable(wv, True)
        if focus:
            self.notebook.set_current_page(self.notebook.page_num(wv))
        self._sync_chrome()
        return wv

    def _tab_label(self, title, wv):
        """Корешок вкладки: заголовок (с многоточием) + крестик закрытия."""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        lbl = Gtk.Label(label=title)
        lbl.set_max_width_chars(18)
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        btn = Gtk.Button(label="×")
        btn.set_relief(Gtk.ReliefStyle.NONE)
        btn.set_tooltip_text("Закрыть вкладку (Ctrl+W)")
        btn.connect("clicked", self._on_tab_close, wv)
        box.pack_start(lbl, False, False, 0)
        box.pack_start(btn, False, False, 0)
        box.show_all()
        return box

    def _tab_title_label(self, wv):
        """Gtk.Label заголовка вкладки (первый потомок корешка)."""
        try:
            box = self.notebook.get_tab_label(wv)
            if box:
                for ch in box.get_children():
                    if isinstance(ch, Gtk.Label):
                        return ch
        except Exception:
            pass
        return None

    def _make_webview(self):
        wv = WebKit2.WebView()
        try:
            st = _wp(wv, "settings")
            st.set_enable_developer_extras(False)
        except Exception:
            pass
        wv.show()
        return wv

    def _wire(self, wv):
        """Все сигналы WebKit — единый метод (прямо на созданный view,
        включая возвращённый из 'create')."""
        wv.connect("notify::title", self._on_title, wv)
        wv.connect("notify::uri", self._on_uri, wv)
        wv.connect("notify::is-loading", self._on_loading, wv)
        wv.connect("load-changed", self._on_load_changed, wv)
        wv.connect("create", self._on_create, wv)
        wv.connect("mouse-target-changed", self._on_mouse_target)
        wv.connect("close", self._on_webview_close, wv)
        wv.connect("scroll-event", self._on_scroll, wv)
        wv.connect("notify::progress", self._on_progress, wv)
        if self._ab_filter is not None:
            try:
                wv.get_user_content_manager().add_filter(self._ab_filter)
            except Exception:
                pass

    # ------------------------------------------------------------ сигналы WebKit

    def _on_title(self, _wv, _pspec, wv):
        title = _wp(wv, "title") or "Новая вкладка"
        lbl = self._tab_title_label(wv)
        if lbl:
            lbl.set_text(title)
        if self._active_webview() is wv:
            self.win.set_title(f"{title} — LRed Browser")
        self._sync_chrome()

    def _on_uri(self, _wv, _pspec, wv):
        if self._active_webview() is wv and not self._omnibox_focused:
            self.omnibox.set_text(_wp(wv, "uri") or "")

    def _on_loading(self, _wv, _pspec, wv):
        if self._active_webview() is wv:
            loading = _wp(wv, "is_loading")
            self.btn_reload.set_label("✕" if loading else "⟳")
            self.btn_reload.set_tooltip_text("Остановить (Esc)" if loading
                                             else "Обновить (F5)")

    def _on_load_changed(self, _wv, event, wv):
        if event == WebKit2.LoadEvent.COMMITTED:
            if self.history.add(_wp(wv, "uri") or "", _wp(wv, "title") or ""):
                self._history_dirty = True
        elif event == WebKit2.LoadEvent.FINISHED:
            if self._active_webview() is wv:
                self.omnibox.set_progress_fraction(0.0)
            if self.smoke_url and (_wp(wv, "uri") or "").startswith(self.smoke_url):
                GLib.idle_add(self._smoke_check, wv)

    def _on_create(self, _wv, src):
        """window.open / средний клик по ссылке → новая вкладка. WebKit сам
        грузит целевой URL в возвращённый view (после about:blank)."""
        try:
            new = WebKit2.WebView.new_with_related_view(src)
        except Exception:
            new = WebKit2.WebView()
        try:
            st = new.get_settings()
            st.set_enable_developer_extras(False)
        except Exception:
            pass
        new.show()
        self.add_tab(webview=new, focus=True)
        return new

    def _on_webview_close(self, wv):
        """Страница вызвала window.close() — закрываем вкладку."""
        self._close_tab(wv)
        return False

    def _on_mouse_target(self, _wv, hit, _mods):
        try:
            self.st_link.set_text(hit.get_link_uri() or "")
        except Exception:
            pass

    def _on_progress(self, _wv, _pspec, wv):
        """Прогресс загрузки — заливка фона омнибокса (как в Chrome)."""
        if self._active_webview() is wv:
            try:
                self.omnibox.set_progress_fraction(wv.get_progress())
            except Exception:
                pass

    def _on_scroll(self, wv, event):
        """Ctrl+колесо = зум страницы (как в больших браузерах)."""
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            ok, _dx, dy = event.get_scroll_deltas()
            if ok and dy:
                self._zoom(wv, ZOOM_STEP if dy < 0 else -ZOOM_STEP)
            return True
        return False

    # ------------------------------------------------------------ вкладки: действия

    def _active_webview(self):
        return self.notebook.get_nth_page(self.notebook.get_current_page())

    def _on_tab_close(self, _btn, wv):
        self._close_tab(wv)

    def _close_tab(self, wv):
        idx = self.notebook.page_num(wv)
        if idx < 0:
            return
        d = self._deferred.pop(wv, None) or {}
        self.closed.push(d.get("url") or _wp(wv, "uri") or "")
        self.notebook.remove_page(idx)
        if self.notebook.get_n_pages() == 0:
            self.add_tab(_start_url(self.settings))   # браузер без вкладок не живёт
        self._sync_chrome()

    def _on_notebook_button(self, _nb, event):
        """Средний клик по корешку = закрыть вкладку."""
        if event.type == Gdk.EventType.BUTTON_PRESS and event.button == 2:
            x = int(event.x)
            for i in range(self.notebook.get_n_pages()):
                tab = self.notebook.get_tab_label(self.notebook.get_nth_page(i))
                if tab:
                    alloc = tab.get_allocation()
                    if alloc.x <= x <= alloc.x + alloc.width:
                        self._close_tab(self.notebook.get_nth_page(i))
                        return True
        return False

    def _on_switch_page(self, _nb, page, _page_num):
        # сигнал приходит ДО переключения — хром обновим в следующем цикле
        GLib.idle_add(self._load_deferred, page)
        GLib.idle_add(self._sync_chrome)

    def _load_deferred(self, wv):
        """Первый показ отложенной вкладки: стартуем загрузку."""
        d = self._deferred.pop(wv, None)
        if d and wv:
            wv.load_uri(d["url"])
        return False

    def _reopen_closed(self):
        """Ctrl+Shift+T: вернуть последнюю закрытую вкладку."""
        url = self.closed.pop()
        if url:
            self.add_tab(url)

    def _on_state(self, _win, event):
        """WM тоже умеет полноэкранный режим — держим флаг честным."""
        self._fullscreen = bool(
            event.new_window_state & Gdk.WindowState.FULLSCREEN)
        return False

    # ------------------------------------------------------------ блокировщик

    def _all_webviews(self):
        nb = getattr(self, "notebook", None)
        if nb is None:
            return
        for i in range(nb.get_n_pages()):
            wv = nb.get_nth_page(i)
            if isinstance(wv, WebKit2.WebView):
                yield wv

    def _on_adblock_ready(self):
        """Движок готов (фоновый поток): обновить тултип и собрать
        контент-фильтр WebKit из наших правил."""
        GLib.idle_add(self._update_ab_tooltip)
        GLib.idle_add(self._build_webkit_filter)

    def _update_ab_tooltip(self):
        try:
            self.btn_ab.set_tooltip_text(self._adblock.info())
        except Exception:
            pass
        return False

    def _build_webkit_filter(self):
        """Правила -> JSON контент-фильтра (block / css-display-none /
        ignore-previous-rules) -> компиляция UserContentFilterStore.
        Старый WebKit без фильтров — просто пропускаем (косметика остаётся
        доступной через сам движок на других платформах)."""
        try:
            if not self._adblock.enabled:
                return False
            from gi.repository import Gio
            js = adblock_mod.webkit_json_for(self._adblock)
            p = paths.data_dir() / "webkit_filters.json"
            p.write_text(js, encoding="utf-8")
            store = WebKit2.UserContentFilterStore(str(paths.data_dir()))
            gfile = Gio.File.new_for_path(str(p))

            def _saved(_src, res, _ud):
                try:
                    flt = _src.save_from_file_finish(res)
                    self._ab_filter = flt
                    for wv in self._all_webviews():
                        try:
                            wv.get_user_content_manager().add_filter(flt)
                        except Exception:
                            pass
                except Exception as e:
                    print(f"[adblock] фильтр WebKit: {e}", file=sys.stderr)

            store.save_from_file("lred-adblock", gfile, None, _saved, None)
        except AttributeError as e:
            print(f"[adblock] WebKit без контент-фильтров: {e}", file=sys.stderr)
        except Exception as e:
            print(f"[adblock] фильтр WebKit не собран: {e}", file=sys.stderr)
        return False

    def _on_ab_toggle(self, *_):
        self._adblock.enabled = not self._adblock.enabled
        self.settings["adblock"] = self._adblock.enabled
        settings_mod.save(self.settings, paths.data_dir())
        if self._ab_filter is not None:
            try:
                for wv in self._all_webviews():
                    ucm = wv.get_user_content_manager()
                    if self._adblock.enabled:
                        ucm.add_filter(self._ab_filter)
                    else:
                        ucm.remove_filter(self._ab_filter)
            except Exception:
                pass
        self._update_ab_tooltip()

    def _on_ab_refresh(self, *_):
        self.btn_ab.set_tooltip_text("Обновление списков фильтров…")

        def _do():
            try:
                self._adblock.refresh(force=True)
                self._adblock.rebuild()      # вызовет on_ready -> фильтр заново
            except Exception:
                pass
        threading.Thread(target=_do, daemon=True).start()

    def _on_ab_menu(self, _btn, event):
        """Правый клик по кнопке блокировщика: меню."""
        if event.button != 3:
            return False
        menu = Gtk.Menu()
        it_toggle = Gtk.MenuItem(label="Включить/Отключить блокировщик")
        it_toggle.connect("activate", lambda *_: self._on_ab_toggle())
        it_refresh = Gtk.MenuItem(label="Обновить списки фильтров")
        it_refresh.connect("activate", lambda *_: self._on_ab_refresh())
        menu.append(it_toggle)
        menu.append(it_refresh)
        menu.show_all()
        menu.popup_at_pointer(None)
        return True

    # ------------------------------------------------------------ навигация

    def _on_back(self, *_):
        wv = self._active_webview()
        if wv and wv.can_go_back():
            wv.go_back()

    def _on_fwd(self, *_):
        wv = self._active_webview()
        if wv and wv.can_go_forward():
            wv.go_forward()

    def _on_reload(self, *_):
        wv = self._active_webview()
        if not wv:
            return
        if _wp(wv, "is_loading"):
            wv.stop_loading()
            return
        if wv in self._deferred:
            self._load_deferred(wv)     # отложенная вкладка: F5 = загрузить
            return
        wv.reload()

    def _on_home(self, *_):
        wv = self._active_webview()
        if wv:
            wv.load_uri(_start_url(self.settings))

    def _on_omnibox_activate(self, _entry):
        wv = self._active_webview()
        if wv and self.suggest_pop.get_visible():
            row = self.suggest_list.get_selected_row()
            if row is not None and getattr(row, "url", None):
                self._open_url(row.url, wv)
                return
        url = omnibox_mod.normalize(self.omnibox.get_text(),
                                    settings_mod.ENGINES[self.settings["search_engine"]])
        if wv and url:
            self._open_url(url, wv)

    def _open_url(self, url, wv):
        """Загрузить URL, закрыть подсказки, вернуть фокус странице."""
        self._deferred.pop(wv, None)   # отложенная вкладка получает явный URL
        wv.load_uri(url)
        self.suggest_pop.popdown()
        self.win.set_focus(wv)

    # ------------------------------------------------------------ подсказки

    def _on_omnibox_changed(self, _entry):
        self._update_suggestions()

    def _update_suggestions(self):
        """Перестроить дропдаун подсказок под текущий текст строки."""
        if not self._omnibox_focused:
            return                    # текст ставит _sync_chrome — не мешаем
        engine = self.settings["search_engine"]
        rows = omnibox_mod.suggest(
            self.omnibox.get_text(), self.history.items, list(self.bookmarks),
            settings_mod.ENGINES[engine], settings_mod.ENGINE_NAMES[engine])
        self._suggest_rows = rows
        for child in self.suggest_list.get_children():
            self.suggest_list.remove(child)
        for r in rows:
            row = Gtk.ListBoxRow()
            row.url = r["url"]
            if r["kind"] == "search":
                text = "Искать «{}» — {}".format(r["title"],
                                                 settings_mod.ENGINE_NAMES[engine])
                dim = ""
            else:
                text = r["title"]
                dim = r["url"]
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl = Gtk.Label(label=text)
            lbl.set_xalign(0.0)
            lbl.set_halign(Gtk.Align.START)
            lbl.set_hexpand(True)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            box.pack_start(lbl, True, True, 0)
            if dim:
                d = Gtk.Label(label=dim)
                d.set_xalign(0.0)
                d.set_halign(Gtk.Align.START)
                d.set_ellipsize(Pango.EllipsizeMode.END)
                d.set_max_width_chars(44)
                d.get_style_context().add_class("dim-label")
                box.pack_start(d, False, False, 0)
            row.add(box)
            self.suggest_list.insert(row, -1)
        if rows:
            first = self.suggest_list.get_row_at_index(0)
            if first:
                self.suggest_list.select_row(first)
            self.suggest_list.show_all()
            self.suggest_pop.popup()
        else:
            self.suggest_pop.popdown()

    def _on_suggest_activated(self, _list, row):
        wv = self._active_webview()
        if wv and getattr(row, "url", None):
            self._open_url(row.url, wv)

    def _on_omnibox_focus_in(self, *_):
        self._omnibox_focused = True
        self.omnibox.select_region(0, -1)
        return False

    def _on_omnibox_focus_out(self, *_):
        self._omnibox_focused = False
        self.suggest_pop.popdown()
        return False

    def _on_omnibox_key(self, _entry, event):
        if event.keyval in (Gdk.KEY_Down, Gdk.KEY_Up) \
                and self.suggest_pop.get_visible():
            lst = self.suggest_list
            n = len(self._suggest_rows)
            cur = lst.get_selected_row()
            idx = cur.get_index() if cur else -1
            idx += 1 if event.keyval == Gdk.KEY_Down else -1
            if 0 <= idx < n:
                lst.select_row(lst.get_row_at_index(idx))
            return True
        if event.keyval == Gdk.KEY_Escape:
            if self.suggest_pop.get_visible():
                self.suggest_pop.popdown()   # первый Esc — закрыть подсказки
                return True
            wv = self._active_webview()
            self.omnibox.set_text((_wp(wv, "uri") or "") if wv else "")
            if wv:
                self.win.set_focus(wv)
            return True
        return False

    def _zoom(self, wv, delta):
        if not wv:
            return
        z = max(ZOOM_MIN, min(ZOOM_MAX, wv.get_zoom_level() + delta))
        wv.set_zoom_level(z)

    # ------------------------------------------------------------ закладки

    def _on_star(self, *_):
        wv = self._active_webview()
        if not wv:
            return
        url = _wp(wv, "uri")
        if not url or url == "about:blank":
            return
        now_starred = self.bookmarks.toggle(url, _wp(wv, "title") or url)
        self.bookmarks.save(paths.data_dir())
        self.btn_star.set_label("★" if now_starred else "☆")
        self._rebuild_bookmarks_bar()

    def _rebuild_bookmarks_bar(self):
        for child in self.bm_bar.get_children():
            self.bm_bar.remove(child)
        for bm in self.bookmarks:
            b = Gtk.Button(label=bm.get("title") or bm.get("url"))
            b.set_relief(Gtk.ReliefStyle.NONE)
            b.set_tooltip_text(bm.get("url"))
            b.set_border_width(1)
            b.connect("clicked", self._on_bookmark_click, bm.get("url"))
            b.connect("button-press-event", self._on_bookmark_rmb, bm.get("url"))
            self.bm_bar.pack_start(b, False, False, 0)
        if not self.bookmarks:
            hint = Gtk.Label(label="Закладок нет: Ctrl+D добавит текущую страницу")
            hint.set_xalign(0.0)
            hint.get_style_context().add_class("dim-label")
            self.bm_bar.pack_start(hint, False, False, 2)
        self.bm_bar.show_all()

    def _on_bookmark_click(self, _btn, url):
        wv = self._active_webview()
        if wv and url:
            wv.load_uri(url)

    def _on_bookmark_rmb(self, _btn, event, url):
        if event.button != 3:
            return False
        menu = Gtk.Menu()
        item_new = Gtk.MenuItem(label="Открыть в новой вкладке")
        item_new.connect("activate", lambda *_: self.add_tab(url))
        item_del = Gtk.MenuItem(label="Удалить закладку")
        item_del.connect("activate", self._on_bookmark_delete, url)
        menu.append(item_new)
        menu.append(item_del)
        menu.show_all()
        menu.popup_at_pointer(None)
        return True

    def _on_bookmark_delete(self, _item, url):
        self.bookmarks.remove(url)
        self.bookmarks.save(paths.data_dir())
        self._rebuild_bookmarks_bar()
        self._sync_chrome()

    # ------------------------------------------------------------ загрузки

    def _on_download_started(self, _ctx, download):
        download.connect("decide-destination", self._on_dl_decide)
        download.connect("notify::estimated-progress", self._on_dl_progress)
        download.connect("finished", self._on_dl_finished)
        download.connect("failed", self._on_dl_failed)

    @staticmethod
    def _unique_path(directory, name):
        import time as _t
        from pathlib import Path
        base = Path(directory) / (name or "download")
        if not base.exists():
            return base
        stem, suf = base.stem, base.suffix
        for i in range(1, 1000):
            cand = base.with_name(f"{stem} ({i}){suf}")
            if not cand.exists():
                return cand
        return base.with_name(f"{stem} ({int(_t.time())}){suf}")

    def _on_dl_decide(self, download, suggested):
        try:
            dest = self._unique_path(paths.download_dir(), suggested or "download")
            download.set_destination(dest.resolve().as_uri())
            self.st_dl.set_text(f"Скачивание: {dest.name}")
            return True
        except Exception as e:
            print(f"[downloads] не начато: {e}", file=sys.stderr)
            return False

    def _on_dl_progress(self, download, _pspec):
        try:
            p = download.get_estimated_progress()
            self.st_dl.set_text(f"Скачивание: {int(p * 100)}%")
        except Exception:
            pass

    def _on_dl_finished(self, _download):
        self.st_dl.set_text("Загрузка завершена")

    def _on_dl_failed(self, _download, error):
        try:
            self.st_dl.set_text(f"Загрузка не удалась: {error.message}")
        except Exception:
            self.st_dl.set_text("Загрузка не удалась")

    # ------------------------------------------------------------ клавиатура

    def _on_key(self, _win, event):
        state = event.state
        ctrl = state & Gdk.ModifierType.CONTROL_MASK
        alt = state & Gdk.ModifierType.MOD1_MASK
        key = event.keyval
        shift = state & Gdk.ModifierType.SHIFT_MASK
        if ctrl and shift and key in (Gdk.KEY_T, Gdk.KEY_t):
            self._reopen_closed()
            return True
        if ctrl and key in (Gdk.KEY_T, Gdk.KEY_t):
            self.add_tab(_start_url(self.settings))
            return True
        if ctrl and key in (Gdk.KEY_W, Gdk.KEY_w):
            wv = self._active_webview()
            if wv:
                self._close_tab(wv)
            return True
        if ctrl and key in (Gdk.KEY_L, Gdk.KEY_l):
            self.omnibox.grab_focus()
            return True
        if ctrl and key in (Gdk.KEY_D, Gdk.KEY_d):
            self._on_star()
            return True
        if ctrl and key == Gdk.KEY_Tab:
            n = self.notebook.get_n_pages()
            if n:
                self.notebook.set_current_page(
                    (self.notebook.get_current_page() + 1) % n)
            return True
        if ctrl and key in self._DIGITS:
            n = self.notebook.get_n_pages()
            if n:
                d = self._DIGITS[key]
                target = n - 1 if d == 9 else d - 1
                self.notebook.set_current_page(min(target, n - 1))
            return True
        if ctrl and key in (Gdk.KEY_equal, Gdk.KEY_plus, Gdk.KEY_KP_Add):
            self._zoom(self._active_webview(), ZOOM_STEP)
            return True
        if ctrl and key in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self._zoom(self._active_webview(), -ZOOM_STEP)
            return True
        if ctrl and key in (Gdk.KEY_0, Gdk.KEY_KP_0):
            wv = self._active_webview()
            if wv:
                wv.set_zoom_level(1.0)
            return True
        if alt and key == Gdk.KEY_Left:
            self._on_back()
            return True
        if alt and key == Gdk.KEY_Right:
            self._on_fwd()
            return True
        if key == Gdk.KEY_F5:
            self._on_reload()
            return True
        if key == Gdk.KEY_F11:
            if self._fullscreen:
                self.win.unfullscreen()
            else:
                self.win.fullscreen()
            return True
        if key == Gdk.KEY_Escape:
            wv = self._active_webview()
            if wv and _wp(wv, "is_loading"):
                wv.stop_loading()
        return False

    # ------------------------------------------------------------ синк хрома

    def _sync_chrome(self):
        wv = self._active_webview()
        if not wv:
            return False
        self.btn_back.set_sensitive(wv.can_go_back())
        self.btn_fwd.set_sensitive(wv.can_go_forward())
        self.btn_star.set_label("★" if self.bookmarks.has(_wp(wv, "uri") or "") else "☆")
        if not self._omnibox_focused:
            self.omnibox.set_text(_wp(wv, "uri") or "")
        title = _wp(wv, "title")
        self.win.set_title(f"{title or 'Загрузка…'} — LRed Browser")
        return False

    # ------------------------------------------------------------ сессия

    def _collect_tabs(self):
        """Вкладки {url, title} для сессии (отложенные — с их URL)."""
        tabs = []
        for i in range(self.notebook.get_n_pages()):
            wv = self.notebook.get_nth_page(i)
            d = self._deferred.get(wv) or {}
            tabs.append({"url": d.get("url") or _wp(wv, "uri") or "",
                         "title": d.get("title") or _wp(wv, "title") or ""})
        return tabs, self.notebook.get_current_page()

    def _save_session(self):
        tabs, active = self._collect_tabs()
        session_mod.Session().save(paths.data_dir(), tabs, active)

    def _autosave(self):
        """Каждые 30с: сессия всегда + история, если было что добавить."""
        self._save_session()
        if self._history_dirty:
            self.history.save(paths.data_dir())
            self._history_dirty = False
        return True                   # таймер живёт до выхода

    # ------------------------------------------------------------ выход

    def _on_delete(self, *_):
        self._save_session()
        self.history.save(paths.data_dir())
        Gtk.main_quit()
        return False

    # ------------------------------------------------------------ smoke (CI)

    def _smoke_check(self, wv):
        title = _wp(wv, "title") or ""
        if self.smoke_marker in title:
            print(f"SMOKE OK: заголовок = {title!r}")
            if self.screenshot_path:
                GLib.timeout_add(400, self._smoke_screenshot)
                return False
            sys.exit(0)
        self._smoke_fail(f"заголовок {title!r} не содержит {self.smoke_marker!r}")
        return False

    def _smoke_screenshot(self):
        try:
            self.win.present()
            win = self.win.get_window()
            w, h = win.get_width(), win.get_height()
            pb = Gdk.pixbuf_get_from_window(win, 0, 0, w, h)
            pb.savev(self.screenshot_path, "png", [], [])
            print(f"SCREENSHOT OK: {self.screenshot_path}")
        except Exception as e:
            print(f"SCREENSHOT FAIL: {e}", file=sys.stderr)
        sys.exit(0)

    @staticmethod
    def _smoke_fail(why):
        print(f"SMOKE FAIL: {why}", file=sys.stderr)
        sys.exit(2)

    # ------------------------------------------------------------ цикл

    def run(self):
        self.win.show_all()
        self._sync_chrome()
        Gtk.main()
        return 0
