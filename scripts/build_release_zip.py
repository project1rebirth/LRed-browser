#!/usr/bin/env python3
"""Сборка портативных zip для релиза LRed Browser.

  LRedBrowser_<ver>_windows.zip  — код + libs/ (WebView2 SDK DLL) + run_lred.bat
  LRedBrowser_<ver>_linux.zip    — код + run_lred.sh

Без вшитого движка: Win требует WebView2 Runtime (уже в Win10/11) и
pythonnet; Linux — gir1.2-webkit2-4.1. Лаунчеры сами ставят pip-зависимость
и подсказывают apt-строку.
Запуск: python3 scripts/build_release_zip.py (в CI и локально)
"""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VERSION = (REPO / "VERSION").read_text().strip()
OUT = REPO / "dist"
OUT.mkdir(exist_ok=True)

COMMON = ["main.py", "VERSION", "README.md", "README.ru.md",
          "LICENSE", "CHANGELOG.md",
          "assets/icon.ico", "assets/icon.png"]
# база блокировщика: вшивается в исходниковые zip тоже —
# запуск из исходников работает с блокировщиком без сети
_filters_dir = REPO / "assets" / "filters"
if _filters_dir.is_dir():
    COMMON += [str(p.relative_to(REPO))
               for p in sorted(_filters_dir.glob("*.txt"))]
PKG = "lred_browser"

BAT = """@echo off
rem LRed Browser launcher (Windows)
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.8+ is required: https://www.python.org/downloads/
  echo After install check "Add python.exe to PATH".
  pause
  exit /b 1
)
python -c "import clr" >nul 2>nul || pip install pythonnet
python main.py %*
pause
"""

SH = """#!/bin/sh
# LRed Browser launcher (Linux)
cd "$(dirname "$0")" || exit 1
if ! python3 -c 'import gi' 2>/dev/null; then
  echo "Missing GTK stack. Debian/Ubuntu:"
  echo "  sudo apt install gir1.2-webkit2-4.1 python3-gi python3-gi-cairo"
  exit 1
fi
exec python3 main.py "$@"
"""

INSTALL = f"""LRed Browser {VERSION} - portable source bundles
================================================

No bundled engine by design: the browser runs on the system's evergreen
engine (thin host). Pick the archive for your OS, unpack anywhere.

WINDOWS  ({'LRedBrowser_%s_windows.zip' % VERSION})
  1. Python 3.8+ from python.org (check "Add python.exe to PATH").
  2. WebView2 Runtime - already ships with Windows 10/11 (Edge evergreen).
     If missing: https://developer.microsoft.com/microsoft-edge/webview2/
  3. Run run_lred.bat - on first run it installs pythonnet itself,
     then starts the browser.
  Manual way:  pip install pythonnet  then  python main.py

LINUX  ({'LRedBrowser_%s_linux.zip' % VERSION})
  1. sudo apt install gir1.2-webkit2-4.1 python3-gi python3-gi-cairo
  2. chmod +x run_lred.sh && ./run_lred.sh
     (or directly: python3 main.py)

DATA
  Settings/bookmarks/history/session: ~/.lred-browser (Windows) or
  ~/.config/lred-browser (Linux, XDG). Downloads go to ~/Downloads.

READY-MADE EXE
  A portable LRedBrowser.exe (Python + WebView2 SDK inside, with the app
  icon, no install) is attached to the GitHub release:
  https://github.com/project1rebirth/LRed-browser/releases

Optional URLs on the command line: run_lred.bat example.org  /  ./run_lred.sh example.org
License: MIT (see LICENSE). Source: https://github.com/project1rebirth/LRed-browser
"""


def collect(name: str, extra_files: dict, with_libs: bool = True) -> Path:
    """extra_files: arcname -> text content."""
    dest = OUT / name
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel in COMMON:
            z.write(REPO / rel, f"LRedBrowser-{VERSION}/{rel}")
        for py in sorted((REPO / PKG).glob("*.py")):
            z.write(py, f"LRedBrowser-{VERSION}/{PKG}/{py.name}")
        start_html = REPO / PKG / "start.html"
        if start_html.is_file():
            z.write(start_html, f"LRedBrowser-{VERSION}/{PKG}/start.html")
        if with_libs and (REPO / "libs").is_dir():
            for dll in sorted((REPO / "libs").iterdir()):
                z.write(dll, f"LRedBrowser-{VERSION}/libs/{dll.name}")
        for arc, text in extra_files.items():
            z.writestr(f"LRedBrowser-{VERSION}/{arc}", text)
    return dest


def main() -> int:
    win = collect(f"LRedBrowser_{VERSION}_windows_source.zip", {
        "run_lred.bat": BAT,
        "INSTALL.txt": INSTALL,
    })
    lnux = collect(f"LRedBrowser_{VERSION}_linux_source.zip", {
        "run_lred.sh": SH,
        "INSTALL.txt": INSTALL,
    }, with_libs=False)
    for p in (win, lnux):
        subprocess.run(["chmod", "644", str(p)], check=False)
        print(f"{p.name}: {p.stat().st_size/1024:.0f} KiB")
    # листинг для самопроверки
    for p in (win, lnux):
        print(f"--- {p.name}")
        subprocess.run(["python3", "-m", "zipfile", "-l", str(p)],
                       stdout=subprocess.DEVNULL, check=False)
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
