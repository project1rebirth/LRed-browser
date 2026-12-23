# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: LRed Browser — портативный exe для Windows.

onedir, а не onefile: старт мгновенный (нет распаковки во временный
каталог при каждом запуске), а нативный WebView2Loader.dll лежит рядом
с exe — загрузчик Windows находит его без трюков с PATH. pythonnet
3.x подхватывается штатными хуками pyinstaller-hooks-contrib
(hook-clr: Python.Runtime.dll; hook-clr_loader: ffi-DLLs .NET Framework).
Иконка: assets/icon.ico — на exe (установленный значок) и в datas
(иконка окна через System.Drawing.Icon в windows_shell._app_icon()).
"""
import os
from PyInstaller.utils.hooks import collect_dynamic_libs

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [
    (os.path.join(ROOT, "libs", "Microsoft.Web.WebView2.Core.dll"), "libs"),
    (os.path.join(ROOT, "libs", "Microsoft.Web.WebView2.WinForms.dll"), "libs"),
    (os.path.join(ROOT, "libs", "WebView2Loader.dll"), "libs"),
    (os.path.join(ROOT, "assets", "icon.ico"), "assets"),
    (os.path.join(ROOT, "assets", "icon.png"), "assets"),
    # локальная стартовая страница: __file__ пакета в бандле рядом с ней
    (os.path.join(ROOT, "lred_browser", "start.html"), "lred_browser"),
]

# база блокировщика (списки uBlock Origin): assets/filters/*.txt ->
# assets/filters в бандле (см. adblock.bundled_filters_dir)
_filters_dir = os.path.join(ROOT, "assets", "filters")
if os.path.isdir(_filters_dir):
    for _f in sorted(os.listdir(_filters_dir)):
        if _f.endswith(".txt"):
            datas.append((os.path.join(_filters_dir, _f), "assets/filters"))

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    datas=datas,
    binaries=collect_dynamic_libs("clr_loader"),
    hiddenimports=["clr", "clr_loader", "pythonnet"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "gi", "gobject", "curses", "pydoc_data"],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LRedBrowser",
    console=False,
    icon=os.path.join(ROOT, "assets", "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name="LRedBrowser",
)
