#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Загрузка списков фильтров (база uBlock Origin / EasyList) для LRed Browser.

Ассеты блокировщика: python3 scripts/fetch_filters.py
  - без аргументов: скачать в assets/filters/ (seed вшивается в exe и в zip);
  - --refresh: обновить (в CI перед сборкой exe — свежая база на каждый релиз).

Списки, качающиеся с ошибкой/сбоем сети, НЕ роняют сборку: seed уже лежит
в репозитории, CI просто не обновит конкретный файл (предупреждение в логе).
"""
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

# импорт перечня списков из самого модуля блокировщика (без циклов):
from lred_browser.adblock import FILTER_LISTS  # noqa: E402


def fetch(dest_dir: Path, force: bool = False) -> int:
    import time
    import urllib.request

    dest_dir.mkdir(parents=True, exist_ok=True)
    ok = 0
    for name, title, url in FILTER_LISTS:
        dest = dest_dir / name
        if not force and dest.is_file() and dest.stat().st_size > 0:
            print(f"  есть: {name} ({dest.stat().st_size // 1024} KiB)")
            ok += 1
            continue
        try:
            t0 = time.time()
            req = urllib.request.Request(url, headers={"User-Agent": "LRed-Browser/1.2"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
            if len(data) < 1024:
                raise IOError(f"подозрительно короткий ответ: {len(data)} байт")
            dest.write_bytes(data)
            ok += 1
            print(f"  ок: {name} {len(data) // 1024} KiB "
                  f"({time.time() - t0:.1f}s) — {title}")
        except Exception as e:
            print(f"  FAIL: {name}: {e}", file=sys.stderr)
    total = sum(f.stat().st_size for f in dest_dir.glob("*.txt")) // 1024
    print(f"итого: {ok}/{len(FILTER_LISTS)} списков, {total} KiB в {dest_dir}")
    return 0 if ok == len(FILTER_LISTS) else 1


def main() -> int:
    force = "--refresh" in sys.argv
    dest = REPO / "assets" / "filters"
    print("Списки фильтров (база uBlock Origin):")
    return fetch(dest, force=force)


if __name__ == "__main__":
    sys.exit(main())
