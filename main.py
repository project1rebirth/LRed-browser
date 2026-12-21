#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LRed Browser — точка входа.

Диспетчер платформ: Windows → оболочка на WebView2 (Chromium evergreen),
Linux → GTK + WebKit2GTK. macOS — в планах (WKWebView).

Режимы:
  python main.py [url ...]          обычный запуск (восстановить сессию / домашняя)
  python main.py --smoke URL МАРКЕР самопроверка для CI: загрузить URL,
                                    дождаться загрузки, убедиться что заголовок
                                    содержит МАРКЕР, выйти с кодом 0/1/2 (таймаут)
  python main.py --screenshot ПУТЬ  сделать скриншот после загрузки первой
                                    страницы (используется вместе с --smoke,
                                    только Linux/GTK)
"""
import argparse
import sys
from pathlib import Path


def build_argparser():
    p = argparse.ArgumentParser(prog="LRed Browser",
                                description="Быстрый браузер на системном движке")
    p.add_argument("urls", nargs="*", help="адреса для открытия (опционально)")
    p.add_argument("--smoke", nargs=2, metavar=("URL", "MARKER"),
                   help="режим самопроверки: URL и ожидаемый фрагмент заголовка")
    p.add_argument("--screenshot", metavar="PATH",
                   help="скриншот после загрузки (Linux, вместе с --smoke)")
    return p


def to_loadable(url_or_path):
    """Путь к файлу → file:// URI, остальное — как есть."""
    s = str(url_or_path)
    if "://" in s:
        return s
    p = Path(s)
    if p.exists():
        return p.resolve().as_uri()
    return s


def main(argv=None):
    args = build_argparser().parse_args(argv)

    if sys.platform == "win32":
        from lred_browser.windows_shell import WindowsBrowser as Shell
    else:
        from lred_browser.linux_shell import LinuxBrowser as Shell

    smoke = None
    if args.smoke:
        smoke = (to_loadable(args.smoke[0]), args.smoke[1])

    urls = [to_loadable(u) for u in args.urls] if args.urls else None
    return Shell(urls=urls, smoke=smoke,
                 screenshot=args.screenshot).run()


if __name__ == "__main__":
    sys.exit(main())
